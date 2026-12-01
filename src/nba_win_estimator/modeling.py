"""Fixed score-only models with training-window preprocessing and exportable parameters."""

from collections.abc import Sequence
from dataclasses import dataclass
from math import erfc, isfinite, sqrt

import numpy as np
from numpy.typing import NDArray
from sklearn.linear_model import LogisticRegression, Ridge

from .features import FeatureRow

type Vector = NDArray[np.float64]

WIN_FEATURES = ("elo_diff", "form_margin_diff", "rest_diff")
TOTAL_FEATURES = ("prior_scoring_total",)
PREDICTOR_NAMES = (*WIN_FEATURES, *TOTAL_FEATURES)
PROBABILITY_MODELS = ("home_rate", "elo", "logistic_elo", "logistic_full", "margin_normal")
REST_CAP_DAYS = 7
LOGISTIC_C = 1.0
RIDGE_ALPHA = 10.0
SIGMOID_C = 1e6
SIGMOID_CLIP = 1e-6


def _difference(home: float | None, away: float | None) -> float | None:
    return None if home is None or away is None else home - away


def predictor_values(row: FeatureRow) -> dict[str, float | None]:
    """Return the four input values, keeping missing pregame data explicit."""
    features = row.features
    home_rest = features.get("home_days_since_last_game")
    away_rest = features.get("away_days_since_last_game")
    score_levels = (
        features.get("home_points_for_last_5"),
        features.get("home_points_against_last_5"),
        features.get("away_points_for_last_5"),
        features.get("away_points_against_last_5"),
    )
    observed_levels = [value for value in score_levels if value is not None]
    return {
        "elo_diff": features.get("elo_diff"),
        "form_margin_diff": _difference(
            features.get("home_point_margin_last_5"), features.get("away_point_margin_last_5")
        ),
        "rest_diff": _difference(
            None if home_rest is None else min(home_rest, REST_CAP_DAYS),
            None if away_rest is None else min(away_rest, REST_CAP_DAYS),
        ),
        "prior_scoring_total": sum(observed_levels) / 2 if len(observed_levels) == 4 else None,
    }


def _matrix(values: Sequence[dict[str, float | None]], names: tuple[str, ...]) -> Vector:
    return np.asarray([[row[name] for name in names] for row in values], dtype=np.float64)


@dataclass(frozen=True, slots=True)
class TrainTransform:
    medians: Vector
    centers: Vector
    scales: Vector

    @classmethod
    def fit(cls, matrix: Vector) -> "TrainTransform":
        """Fit observed medians and imputed-column scale on training rows only."""
        if matrix.ndim != 2 or not len(matrix) or np.any(np.isinf(matrix)):
            raise ValueError("Training predictors require nonempty, finite or missing columns")
        missing = np.isnan(matrix)
        medians = np.zeros(matrix.shape[1])
        for index in range(matrix.shape[1]):
            observed = matrix[~missing[:, index], index]
            if len(observed):
                medians[index] = np.median(observed)
        imputed = np.where(missing, medians, matrix)
        scales = imputed.std(axis=0)
        return cls(medians, imputed.mean(axis=0), np.where(scales == 0, 1, scales))

    def apply(self, matrix: Vector) -> Vector:
        if matrix.ndim != 2 or matrix.shape[1] != len(self.medians) or np.any(np.isinf(matrix)):
            raise ValueError("Prediction columns must match the fitted predictors")
        missing = np.isnan(matrix)
        imputed = np.where(missing, self.medians, matrix)
        return np.column_stack(((imputed - self.centers) / self.scales, missing))


@dataclass(frozen=True, slots=True)
class LinearModel:
    names: tuple[str, ...]
    transform: TrainTransform
    intercept: float
    coefficients: Vector

    @classmethod
    def fit(
        cls,
        values: Sequence[dict[str, float | None]],
        names: tuple[str, ...],
        observed: Vector,
        estimator: LogisticRegression | Ridge,
    ) -> "LinearModel":
        matrix = _matrix(values, names)
        transform = TrainTransform.fit(matrix)
        estimator.fit(transform.apply(matrix), observed)
        return cls(
            names,
            transform,
            float(np.asarray(estimator.intercept_).item()),
            estimator.coef_.ravel(),
        )

    def predict(self, values: Sequence[dict[str, float | None]]) -> Vector:
        matrix = self.transform.apply(_matrix(values, self.names))
        return self.intercept + matrix @ self.coefficients

    def parameters(self) -> dict:
        return {
            "input_features": list(self.names),
            "design_terms": [*self.names, *(f"{name}_missing" for name in self.names)],
            "medians": self.transform.medians.tolist(),
            "centers": self.transform.centers.tolist(),
            "scales": self.transform.scales.tolist(),
            "intercept": self.intercept,
            "coefficients": self.coefficients.tolist(),
        }


def _logistic(c: float) -> LogisticRegression:
    return LogisticRegression(C=c, solver="lbfgs", max_iter=1000)


def _sigmoid(values: Vector) -> Vector:
    exponent = np.exp(-np.abs(values))
    return np.where(values >= 0, 1, exponent) / (1 + exponent)


def _logit(probabilities: Vector) -> Vector:
    clipped = np.clip(probabilities, SIGMOID_CLIP, 1 - SIGMOID_CLIP)
    return np.log(clipped / (1 - clipped))


def reliability_bins(observed, probability) -> list[dict]:
    """Return equal-width deciles and preserve empty bins in the result."""
    observed = np.asarray(observed)
    probability = np.asarray(probability, dtype=np.float64)
    if (
        probability.ndim != 1
        or probability.shape != observed.shape
        or not len(probability)
        or not np.all(np.isin(observed, (0, 1)))
        or not np.all((0 <= probability) & (probability <= 1))
    ):
        raise ValueError("Reliability requires aligned binary outcomes and probabilities in [0, 1]")
    edges = np.arange(11) / 10
    assigned = np.searchsorted(edges[1:-1], probability, side="right")
    bins = []
    for index in range(10):
        included = assigned == index
        count = int(included.sum())
        bins.append({
            "bin_lower": float(edges[index]),
            "bin_upper": float(edges[index + 1]),
            "count": count,
            "mean_prediction": float(probability[included].mean()) if count else None,
            "observed_rate": float(observed[included].mean()) if count else None,
        })
    return bins


@dataclass(frozen=True, slots=True)
class SigmoidCalibration:
    intercept: float
    slope: float

    def __post_init__(self) -> None:
        if not isfinite(self.intercept) or not isfinite(self.slope):
            raise ValueError("Sigmoid parameters must be finite")

    @classmethod
    def fit(cls, probabilities: Vector, observed: Vector) -> "SigmoidCalibration":
        estimator = _logistic(SIGMOID_C).fit(_logit(probabilities).reshape(-1, 1), observed)
        return cls(float(estimator.intercept_[0]), float(estimator.coef_[0, 0]))

    def apply(self, probabilities: Vector) -> Vector:
        return _sigmoid(self.intercept + self.slope * _logit(probabilities))


@dataclass(frozen=True, slots=True)
class Forecasts:
    values: list[dict[str, float | None]]
    probabilities: dict[str, Vector]
    projected_margin: Vector
    projected_total: Vector


@dataclass(frozen=True, slots=True)
class ModelSuite:
    home_rate: float
    baseline_margin: float
    baseline_total: float
    logistic_elo: LinearModel
    logistic_full: LinearModel
    margin: LinearModel
    total: LinearModel
    margin_residual_sigma: float

    @classmethod
    def fit(cls, rows: Sequence[FeatureRow]) -> "ModelSuite":
        """Fit fixed candidates on a caller-supplied earlier cohort."""
        values = [predictor_values(row) for row in rows]
        win = np.asarray([row.game.home_win for row in rows], dtype=np.float64)
        if len(np.unique(win)) != 2:
            raise ValueError("The training cohort must contain both home and away wins")
        margin = np.asarray([row.game.point_margin for row in rows], dtype=np.float64)
        totals = np.asarray(
            [row.game.home_score + row.game.away_score for row in rows], dtype=np.float64
        )
        fitted_margin = LinearModel.fit(values, WIN_FEATURES, margin, Ridge(alpha=RIDGE_ALPHA, solver="svd"))
        sigma = float(np.std(margin - fitted_margin.predict(values)))
        if not isfinite(sigma) or sigma <= 0:
            raise ValueError("Training margin residuals require positive population dispersion")
        return cls(
            float(win.mean()),
            float(margin.mean()),
            float(totals.mean()),
            LinearModel.fit(values, WIN_FEATURES[:1], win, _logistic(LOGISTIC_C)),
            LinearModel.fit(values, WIN_FEATURES, win, _logistic(LOGISTIC_C)),
            fitted_margin,
            LinearModel.fit(values, TOTAL_FEATURES, totals, Ridge(alpha=RIDGE_ALPHA, solver="svd")),
            sigma,
        )

    def predict(self, rows: Sequence[FeatureRow]) -> Forecasts:
        values = [predictor_values(row) for row in rows]
        margin = self.margin.predict(values)
        scale = -1 / (self.margin_residual_sigma * sqrt(2))
        margin_win = np.fromiter((0.5 * erfc(value * scale) for value in margin), dtype=np.float64)
        return Forecasts(
            values,
            {
                "home_rate": np.full(len(rows), self.home_rate),
                "elo": np.asarray([row.elo_home_win_probability for row in rows]),
                "logistic_elo": _sigmoid(self.logistic_elo.predict(values)),
                "logistic_full": _sigmoid(self.logistic_full.predict(values)),
                "margin_normal": margin_win,
            },
            margin,
            self.total.predict(values),
        )

    def parameters(self) -> dict:
        return {
            "home_rate": self.home_rate,
            "baseline_margin": self.baseline_margin,
            "baseline_total": self.baseline_total,
            "logistic_elo": self.logistic_elo.parameters(),
            "logistic_full": self.logistic_full.parameters(),
            "ridge_margin": self.margin.parameters(),
            "ridge_total": self.total.parameters(),
            "margin_residual_sigma": self.margin_residual_sigma,
        }
