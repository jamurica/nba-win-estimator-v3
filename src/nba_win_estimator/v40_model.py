"""Portable score regressors, simplex fusion, and paired-residual uncertainty."""

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Protocol

import numpy as np
from scipy.optimize import minimize
from scipy.special import ndtr
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.linear_model import Ridge

from .current_model import _number, _restore_linear
from .data import Game
from .features import EloConfig, FeatureRow, Fixture
from .members import BASE_MEMBERS, STRENGTH_MEMBER, StrengthError, check_members
from .modeling import (
    PREDICTOR_NAMES,
    LinearModel,
    SigmoidCalibration,
    TrainTransform,
    Vector,
    predictor_values,
)
from .strength_member import StrengthMember
from .teams import TEAM_IDS

MODEL_NAMES = BASE_MEMBERS  # The members fitted here; an artifact can add M5b (see ``members``).
STRATEGIES = ("equal", "shared", "separate")
PAIR_METRICS = ("home_points", "away_points", "margin", "total")
INTERVAL_LEVELS = (80, 95)
PROBABILITY_METHODS = ("normal", "empirical", "sigmoid")
ARTIFACT_SCHEMA = 3  # Lists its members and stores the paired home and away residuals of every calibration.
SUPPORTED_ARTIFACT_SCHEMAS = (1, 2, 3)
PROBABILITY_FLOOR = 1e-6
MARKET_TOTALS_UNAVAILABLE = "Retrain candidate for O/U"
MISSING_POSSESSIONS = "Verified recent possession inputs are unavailable"

type Pregame = FeatureRow | FeatureRow[Fixture]
type Predictors = dict[str, int | float | None]

SCORING_TERMS = (
    "points_for_season", "points_against_season", "points_for_venue", "points_against_venue",
    "sos_elo", "rolling_10_points_for", "rolling_10_points_against", "ewma_points_for",
    "ewma_points_against", "days_since_last_game", "back_to_back",
)
M2_FEATURES = ("league_points", "is_home", "neutral_site") + tuple(
    f"{side}_{term}" for side in ("team", "opponent") for term in SCORING_TERMS
) + tuple(f"{role}_{team}" for role in ("offense", "defense") for team in sorted(TEAM_IDS))

PACE_TERMS = ("pace_48_season", "pace_48_recent", "days_since_last_game", "back_to_back")
EFFICIENCY_TERMS = (
    "off_rating_season", "off_rating_recent", "def_rating_season", "def_rating_recent",
    "efg_rate_recent", "turnover_rate_recent", "offensive_rebound_rate_recent",
    "free_throw_rate_recent", "days_since_last_game", "back_to_back",
)
M3_PACE_FEATURES = ("league_pace_48",) + tuple(
    f"{side}_{term}" for side in ("home", "away") for term in PACE_TERMS
)
M3_EFFICIENCY_FEATURES = ("league_off_rating", "is_home", "neutral_site") + tuple(
    f"{side}_{term}" for side in ("team", "opponent") for term in EFFICIENCY_TERMS
)


class PossessionLabel(Protocol):
    """The validated postgame target interface kept outside the pregame feature rows."""

    @property
    def possessions(self) -> float | None: ...

    @property
    def home_efficiency(self) -> float | None: ...

    @property
    def away_efficiency(self) -> float | None: ...


def eligible(row: Pregame) -> bool:
    return row.game.stage == "regular" and not row.game.neutral_site


def advanced_ready(row: Pregame) -> bool:
    return row.features.get("advanced_ready") == 1 and all(
        row.features.get(name) is not None
        for name in ("league_pace_48", "league_off_rating", *(f"{side}_{term}"
            for side in ("home", "away") for term in ("pace_48_season", "off_rating_season", "def_rating_season")))
    )


def has_possession_target(label: PossessionLabel | None) -> bool:
    return label is not None and all(value is not None for value in
                                    (label.possessions, label.home_efficiency, label.away_efficiency))


def _perspectives(rows: Sequence[Pregame], terms: Sequence[str], *, effects: bool = False) -> list[Predictors]:
    values = []
    for row in rows:
        sides = ("home", "away")
        for side, opponent in (sides, sides[::-1]):
            team_id = getattr(row.game, f"{side}_team_id")
            opposing_id = getattr(row.game, f"{opponent}_team_id")
            features = {
                "league_points": row.features.get("league_points"),
                "league_off_rating": row.features.get("league_off_rating"),
                "is_home": int(side == "home" and not row.game.neutral_site),
                "neutral_site": int(row.game.neutral_site),
            }
            for prefix, orientation in (("team", side), ("opponent", opponent)):
                features.update({f"{prefix}_{term}": row.features.get(f"{orientation}_{term}") for term in terms})
            if effects:
                features.update({f"offense_{item}": int(item == team_id) for item in TEAM_IDS})
                features.update({f"defense_{item}": int(item == opposing_id) for item in TEAM_IDS})
            values.append(features)
    return values


def _ridge(values: Sequence[Predictors], names: tuple[str, ...], targets: Vector, alpha: float) -> LinearModel:
    return LinearModel.fit(values, names, targets, Ridge(alpha=alpha, solver="cholesky"))


def _pace_inputs(rows: Sequence[Pregame]) -> list[Predictors]:
    return [{name: row.features.get(name) for name in M3_PACE_FEATURES} for row in rows]


def score_coordinates(pairs: Vector) -> Vector:
    return np.column_stack((pairs, pairs[:, 0] - pairs[:, 1], pairs[:, 0] + pairs[:, 1]))


def _from_margin_total(margin: Vector, total: Vector) -> Vector:
    return np.maximum(np.column_stack(((total + margin) / 2, (total - margin) / 2)), 0)


@dataclass(frozen=True, slots=True)
class _Tree:
    left: tuple[int, ...]
    right: tuple[int, ...]
    feature: tuple[int, ...]
    threshold: tuple[float, ...]
    value: tuple[float, ...]

    @classmethod
    def from_sklearn(cls, tree) -> "_Tree":
        return cls(
            tuple(tree.children_left.tolist()), tuple(tree.children_right.tolist()),
            tuple(tree.feature.tolist()), tuple(tree.threshold.tolist()), tuple(tree.value[:, 0, 0].tolist()),
        )

    @classmethod
    def restore(cls, body: dict, columns: int) -> "_Tree":
        arrays = [tuple(body[name]) for name in ("left", "right", "feature", "threshold", "value")]
        size = len(arrays[0])
        if not 1 <= size <= 63 or any(len(values) != size for values in arrays):
            raise ValueError("Invalid boosting tree size")
        left, right, feature, threshold, value = arrays
        parents = [0] * size
        for index, (lower, upper, term) in enumerate(zip(left, right, feature, strict=True)):
            if not all(type(item) is int for item in (lower, upper, term)):
                raise ValueError("Boosting tree paths require integer indices")
            if (lower, upper, term) == (-1, -1, -2):
                continue
            if not (index < lower < upper < size and 0 <= term < columns):
                raise ValueError("Invalid boosting tree split")
            parents[lower] += 1
            parents[upper] += 1
        if parents != [0, *([1] * (size - 1))]:
            raise ValueError("Boosting tree nodes must have exactly one path from the root")
        return cls(left, right, feature, tuple(_number(x, "tree split") for x in threshold),
                   tuple(_number(x, "tree leaf") for x in value))

    def predict(self, matrix: Vector) -> Vector:
        feature, left, right = map(np.asarray, (self.feature, self.left, self.right))
        indices = np.zeros(len(matrix), dtype=int)
        records = np.arange(len(matrix))
        thresholds = np.asarray(self.threshold)
        while np.any(active := left[indices] != -1):
            nodes = indices[active]
            indices[active] = np.where(
                matrix[records[active], feature[nodes]] <= thresholds[nodes], left[nodes], right[nodes],
            )
        return np.asarray(self.value)[indices]

    def parameters(self) -> dict:
        return {name: list(getattr(self, name)) for name in ("left", "right", "feature", "threshold", "value")}


def _matrix(values: Sequence[Predictors], names: Sequence[str]) -> Vector:
    return np.asarray([[row.get(name) for name in names] for row in values], dtype=np.float64)


@dataclass(frozen=True, slots=True)
class Boosting:
    names: tuple[str, ...]
    medians: Vector
    intercept: float
    learning_rate: float
    trees: tuple[_Tree, ...]

    @classmethod
    def fit(cls, values: Sequence[Predictors], names: tuple[str, ...], targets: Vector, depth: int) -> "Boosting":
        raw = _matrix(values, names)
        medians = TrainTransform.fit(raw).medians
        matrix = np.column_stack((np.where(np.isnan(raw), medians, raw), np.isnan(raw)))
        fitted = GradientBoostingRegressor(
            n_estimators=96, learning_rate=0.04, max_depth=depth, min_samples_leaf=40,
            loss="squared_error", random_state=0,
        ).fit(matrix, targets)
        model = cls(names, medians, float(fitted.init_.constant_[0, 0]), fitted.learning_rate,
                    tuple(_Tree.from_sklearn(tree.tree_) for tree in fitted.estimators_[:, 0]))
        if not np.allclose(model.predict(values), fitted.predict(matrix), atol=1e-10, rtol=0):
            raise RuntimeError("Portable boosting parameters differ from the fitted regressor")
        return model

    @classmethod
    def restore(cls, body: dict) -> "Boosting":
        names = tuple(body["names"])
        if not names or len(names) != len(set(names)) or any(not isinstance(name, str) or not name for name in names):
            raise ValueError("Invalid boosting feature schema")
        medians = np.asarray([_number(x, "boosting median") for x in body["medians"]])
        rate = _number(body["learning_rate"], "boosting learning rate")
        if len(medians) != len(names) or not 0 < rate <= 1 or not 1 <= len(body["trees"]) <= 192:
            raise ValueError("Invalid boosting configuration")
        trees = tuple(_Tree.restore(item, 2 * len(names)) for item in body["trees"])
        return cls(names, medians, _number(body["intercept"], "boosting intercept"), rate, trees)

    def predict(self, values: Sequence[Predictors]) -> Vector:
        raw = _matrix(values, self.names)
        missing = np.isnan(raw)
        # scikit-learn trees compare float32 features with their stored double thresholds.
        matrix = np.column_stack((np.where(missing, self.medians, raw), missing)).astype(np.float32)
        fitted = np.full(len(values), self.intercept)
        for tree in self.trees:
            fitted += self.learning_rate * tree.predict(matrix)
        return fitted

    def parameters(self) -> dict:
        return {"names": list(self.names), "medians": self.medians.tolist(), "intercept": self.intercept,
                "learning_rate": self.learning_rate, "trees": [tree.parameters() for tree in self.trees]}


@dataclass(frozen=True, slots=True)
class BaseModel:
    name: str
    terms: tuple[LinearModel | Boosting, ...]

    @classmethod
    def fit(
        cls, name: str, rows: Sequence[FeatureRow], labels: Mapping[str, PossessionLabel],
        tuning: int, boost_features: tuple[str, ...] = (),
    ) -> "BaseModel":
        if len(rows) < 40 or not all(eligible(row) for row in rows):
            raise ValueError("Score fitting requires at least 40 eligible regular-season games")
        scores = np.asarray([(row.game.home_score, row.game.away_score) for row in rows], dtype=np.float64)
        if name == "M1":
            values = [predictor_values(row) for row in rows]
            return cls(name, tuple(_ridge(values, PREDICTOR_NAMES, target, tuning)
                                   for target in score_coordinates(scores).T[2:]))
        if name == "M2":
            values = _perspectives(rows, SCORING_TERMS, effects=True)
            return cls(name, (_ridge(values, M2_FEATURES, scores.ravel(), tuning),))
        if name == "M3":
            rows = [row for row in rows if advanced_ready(row) and has_possession_target(labels.get(row.game.game_id))]
            if len(rows) < 40:
                raise ValueError("M3 requires at least 40 earlier games with verified possession targets")
            targets = [labels[row.game.game_id] for row in rows]
            possessions = np.asarray([item.possessions for item in targets], dtype=np.float64)
            efficiencies = np.asarray([(item.home_efficiency, item.away_efficiency) for item in targets]).ravel()
            if (not np.all(np.isfinite(possessions)) or not np.all(np.isfinite(efficiencies))
                or np.any(possessions <= 0) or np.any(efficiencies <= 0)):
                raise ValueError("Possession targets and efficiencies must be positive finite observed values")
            observed = np.asarray([(row.game.home_score, row.game.away_score) for row in rows])
            if not np.allclose(possessions[:, None] * efficiencies.reshape(-1, 2), observed, rtol=0, atol=1e-6):
                raise ValueError("Possession targets do not agree with the corresponding final scores")
            return cls(name, (
                _ridge(_pace_inputs(rows), M3_PACE_FEATURES, possessions, tuning),
                _ridge(_perspectives(rows, EFFICIENCY_TERMS), M3_EFFICIENCY_FEATURES, efficiencies, tuning),
            ))
        if name == "M4":
            terms = tuple(Boosting.fit([row.features for row in rows], boost_features, target, tuning)
                          for target in score_coordinates(scores).T[2:])
            return cls(name, terms)
        raise ValueError(f"Unknown score model {name}")

    @classmethod
    def restore(cls, name: str, body: list) -> "BaseModel":
        inputs = {"M1": (PREDICTOR_NAMES, PREDICTOR_NAMES), "M2": (M2_FEATURES,),
                  "M3": (M3_PACE_FEATURES, M3_EFFICIENCY_FEATURES)}
        if name == "M4":
            if len(body) != 2:
                raise ValueError("M4 requires two regressors")
            margin, total = (Boosting.restore(item) for item in body)
            if margin.names != total.names:
                raise ValueError("M4 regressors require matching feature schemas")
            return cls(name, (margin, total))
        return cls(name, tuple(_restore_linear(item, names, name)
                               for item, names in zip(body, inputs[name], strict=True)))

    def predict(self, rows: Sequence[Pregame]) -> Vector:
        """Return aligned home/away scores, keeping unavailable M3 projections missing."""
        if not rows:
            return np.empty((0, 2), dtype=np.float64)
        if self.name == "M1":
            values = [predictor_values(row) for row in rows]
            return _from_margin_total(*(model.predict(values) for model in self.terms))
        if self.name == "M2":
            scores = self.terms[0].predict(_perspectives(rows, SCORING_TERMS, effects=True))
            return np.maximum(scores.reshape(-1, 2), 0)
        if self.name == "M3":
            result = np.full((len(rows), 2), np.nan)
            ready = [index for index, row in enumerate(rows) if advanced_ready(row)]
            if ready:
                selected = [rows[index] for index in ready]
                possessions = self.terms[0].predict(_pace_inputs(selected))
                points_per_possession = self.terms[1].predict(_perspectives(selected, EFFICIENCY_TERMS)).reshape(-1, 2)
                result[ready] = np.maximum(possessions[:, None], 0) * np.maximum(points_per_possession, 0)
            return result
        values = [row.features for row in rows]
        return _from_margin_total(*(model.predict(values) for model in self.terms))

    def parameters(self) -> list[dict]:
        return [model.parameters() for model in self.terms]

    def input_audit(self, row: Pregame) -> tuple[Predictors, dict[str, float]]:
        raw: Predictors = {}
        imputed: dict[str, float] = {}
        if self.name == "M1":
            blocks = (("", predictor_values(row), self.terms[0]),)
        elif self.name == "M2":
            home, away = _perspectives([row], SCORING_TERMS, effects=True)
            blocks = (("home.", home, self.terms[0]), ("away.", away, self.terms[0]))
        elif self.name == "M3":
            home, away = _perspectives([row], EFFICIENCY_TERMS)
            blocks = (("possessions.", row.features, self.terms[0]),
                      ("home.", home, self.terms[1]), ("away.", away, self.terms[1]))
        else:
            blocks = (("", row.features, self.terms[0]),)
        for prefix, values, term in blocks:
            medians = term.medians if isinstance(term, Boosting) else term.transform.medians
            for name, median in zip(term.names, medians, strict=True):
                value = raw[prefix + name] = values.get(name)
                if value is None:
                    imputed[prefix + name] = float(median)
        return raw, imputed


def analytical_possession_forecast(rows: Sequence[Pregame]) -> Vector:
    """Reference model using mean prior pace and opponent-adjusted scoring per 100 possessions."""
    forecasts = np.full((len(rows), 2), np.nan)
    for index, row in enumerate(rows):
        if advanced_ready(row):
            values = row.features
            pace = (values["home_pace_48_season"] + values["away_pace_48_season"]) / 2
            forecasts[index] = [pace * (values[f"{offense}_off_rating_season"]
                + values[f"{defense}_def_rating_season"]) / 200
                for offense, defense in (("home", "away"), ("away", "home"))]
    return forecasts


def _simplex(design: Vector, target: Vector) -> Vector:
    errors = design - target[:, None]
    quadratic = errors.T @ errors / len(errors)
    quadratic /= max(float(np.max(np.diag(quadratic))), 1)
    start = np.full(design.shape[1], 1 / design.shape[1])
    optimum = minimize(
        lambda w: w @ quadratic @ w, start, jac=lambda w: 2 * quadratic @ w,
        bounds=[(0, 1)] * len(start), constraints=[{"type": "eq", "fun": lambda w: w.sum() - 1,
                                                  "jac": lambda w: np.ones_like(w)}],
        method="SLSQP", options={"ftol": 1e-10, "maxiter": 200},
    )
    if not optimum.success or abs(optimum.x.sum() - 1) > 1e-8:
        raise ValueError(f"Simplex weight fit failed: {optimum.message}")
    weights = np.maximum(optimum.x, 0)
    return weights / weights.sum()


@dataclass(frozen=True, slots=True)
class Fusion:
    strategy: str
    margin: tuple[float, ...]
    total: tuple[float, ...]
    names: tuple[str, ...] = MODEL_NAMES

    @classmethod
    def fit(cls, strategy: str, forecasts: Vector, actual: Vector, names: tuple[str, ...] = MODEL_NAMES) -> "Fusion":
        validate_aligned_pairs(forecasts, actual, names)
        margin = forecasts[:, :, 0] - forecasts[:, :, 1]
        total = forecasts.sum(axis=2)
        outcomes = score_coordinates(actual)
        if strategy == "equal":
            margin_weights = total_weights = np.full(len(names), 1 / len(names))
        elif strategy == "shared":
            margin_weights = total_weights = _simplex(np.concatenate((margin, total)), outcomes[:, 2:].T.ravel())
        elif strategy == "separate":
            margin_weights, total_weights = (_simplex(values, labels)
                for values, labels in zip((margin, total), outcomes[:, 2:].T, strict=True))
        else:
            raise ValueError(f"Unknown fusion strategy {strategy}")
        return cls(strategy, tuple(margin_weights.tolist()), tuple(total_weights.tolist()), names)

    @classmethod
    def restore(cls, strategy: str, body: dict, names: tuple[str, ...] = MODEL_NAMES) -> "Fusion":
        margin, total = (tuple(_number(body[coordinate][name], "fusion weight") for name in names)
                         for coordinate in ("margin", "total"))
        if strategy not in STRATEGIES or any(
            min(weights) < 0 or abs(sum(weights) - 1) > 1e-8 for weights in (margin, total)
        ) or (strategy in ("equal", "shared") and margin != total) or (
            strategy == "equal" and margin != (1 / len(names),) * len(names)
        ):
            raise ValueError("Invalid fusion weights")
        return cls(strategy, margin, total, names)

    def combine(self, forecasts: Vector) -> Vector:
        return _from_margin_total((forecasts[:, :, 0] - forecasts[:, :, 1]) @ self.margin,
                                  forecasts.sum(axis=2) @ self.total)

    def parameters(self) -> dict[str, dict[str, float]]:
        return {"margin": dict(zip(self.names, self.margin, strict=True)),
                "total": dict(zip(self.names, self.total, strict=True))}


def validate_aligned_pairs(forecasts: Vector, actual: Vector, names: tuple[str, ...] = MODEL_NAMES) -> None:
    if (actual.ndim != 2 or actual.shape[1] != 2 or not len(actual)
        or forecasts.shape != (len(actual), len(names), 2)
        or not np.all(np.isfinite(forecasts)) or not np.all(np.isfinite(actual))):
        raise ValueError("Weight fitting requires finite, matchup-aligned home and away scores for all models")


class MarketTotalsUnavailable(ValueError):
    """The artifact predates stored total residuals and cannot price a market line."""


def validate_market_line(line: float) -> float:
    value = float(line)
    if not np.isfinite(value) or value <= 0 or not (2 * value).is_integer():
        raise ValueError("A market total line must be a positive multiple of 0.5")
    return value


def empirical_line_probabilities(
    residuals: Vector, predicted: float, line: float
) -> tuple[float, float, float]:
    """Return smoothed empirical P(over), P(under) and P(push) for one points line.

    The simulated outcome is the prediction plus each sorted residual. A whole-number line
    has a push band of plus or minus half a point. Over and under each get a half count,
    the push band none, so the three probabilities sum to one.
    """
    line = validate_market_line(line)
    if not np.isfinite(predicted):
        raise ValueError("A finite prediction is required")
    n = len(residuals)
    if n == 0:
        raise ValueError("Empirical pricing requires residuals")
    simulated = predicted + np.asarray(residuals)
    if (2 * line) % 2:
        over = int(np.count_nonzero(simulated > line))
        under = n - over
        push = 0
    else:
        over = int(np.count_nonzero(simulated > line + 0.5))
        under = int(np.count_nonzero(simulated < line - 0.5))
        push = n - over - under
    return (over + 0.5) / (n + 1), (under + 0.5) / (n + 1), push / (n + 1)


def empirical_fair_line(residuals: Vector, predicted: float) -> float:
    """Return the line at which the empirical over and under probabilities are equal."""
    return float(predicted + np.median(residuals))


@dataclass(frozen=True, slots=True)
class ScoreCalibration:
    method: str
    residual_margin: Vector
    margin_bias: float
    margin_sigma: float
    sigmoid: SigmoidCalibration | None
    offsets: tuple[tuple[tuple[float, float], ...], ...]
    home_away_residual_correlation: float | None
    residual_total: Vector | None = None
    total_bias: float | None = None
    # Home and away residual of each game, in game order. Stored from schema 3 for a later use; nothing reads them.
    residual_pairs: Vector | None = None

    @classmethod
    def fit(cls, predictions: Vector, actual: Vector, method: str) -> "ScoreCalibration":
        if predictions.shape != actual.shape or actual.shape != (len(actual), 2) or len(actual) < 20:
            raise ValueError("Score calibration requires at least 20 aligned game predictions")
        residuals = actual - predictions
        coordinates = score_coordinates(residuals)
        if not np.all(np.isfinite(coordinates)):
            raise ValueError("Score calibration requires finite paired residuals")
        margin = predictions[:, 0] - predictions[:, 1]
        residual_margin = coordinates[:, 2]
        bias, sigma = float(residual_margin.mean()), max(1e-3, float(residual_margin.std()))
        win = actual[:, 0] > actual[:, 1]
        sigmoid = None
        if np.unique(win).size == 2:
            candidate = SigmoidCalibration.fit(ndtr((margin + bias) / sigma), win)
            if candidate.slope > 0:
                sigmoid = candidate
        if method == "sigmoid" and sigmoid is None:
            raise ValueError("Sigmoid calibration has no positive fitted slope")
        correlation = None
        if np.all(residuals.std(axis=0) > 0):
            correlation = float(np.corrcoef(residuals.T)[0, 1])
        offsets = tuple(tuple(tuple(bounds) for bounds in np.quantile(
            coordinates, ((100 - level) / 200, (100 + level) / 200), axis=0, method="inverted_cdf",
        ).T.tolist()) for level in INTERVAL_LEVELS)
        residual_total = coordinates[:, 3]
        return cls(method, np.sort(residual_margin), bias, sigma, sigmoid, offsets, correlation,
                   np.sort(residual_total), float(residual_total.mean()), residuals)

    @property
    def supports_market_totals(self) -> bool:
        return self.residual_total is not None

    def _totals(self) -> Vector:
        if self.residual_total is None:
            raise MarketTotalsUnavailable(MARKET_TOTALS_UNAVAILABLE)
        return self.residual_total

    def total_probabilities(self, predicted_total: float, line: float) -> tuple[float, float, float]:
        """Return smoothed empirical P(over), P(under) and P(push) for one market total line."""
        residuals = self._totals()
        validate_market_line(line)
        if not np.isfinite(predicted_total):
            raise ValueError("A finite predicted total is required")
        return empirical_line_probabilities(residuals, predicted_total, line)

    def fair_total(self, predicted_total: float) -> float:
        """Return the line at which the empirical over and under probabilities are equal."""
        return empirical_fair_line(self._totals(), predicted_total)

    def total_pit(self, predicted_totals: Vector, actual_totals: Vector) -> Vector:
        """Probability integral transform of observed totals under the smoothed empirical distribution."""
        residuals = self._totals()
        below = np.searchsorted(residuals, np.asarray(actual_totals) - np.asarray(predicted_totals), side="right")
        return (below + 0.5) / (len(residuals) + 1)

    def probabilities(self, margins: Vector, *, method: str | None = None) -> Vector:
        method = method or self.method
        if method not in PROBABILITY_METHODS:
            raise ValueError(f"Unknown probability method {method}")
        probability = ndtr((margins + self.margin_bias) / self.margin_sigma)
        if method == "empirical":
            n = len(self.residual_margin)
            probability = (n - np.searchsorted(self.residual_margin, -margins, side="right") + 0.5) / (n + 1)
        elif method == "sigmoid":
            if self.sigmoid is None:
                raise ValueError("No sigmoid calibration is available")
            probability = self.sigmoid.apply(probability)
        return np.clip(probability, PROBABILITY_FLOOR, 1 - PROBABILITY_FLOOR)

    def intervals(self, predictions: Vector) -> Vector:
        intervals = score_coordinates(predictions)[:, None, :, None] + np.asarray(self.offsets)[None, :, :, :]
        intervals[:, :, (0, 1, 3), :] = np.maximum(intervals[:, :, (0, 1, 3), :], 0)
        return intervals

    def parameters(self) -> dict:
        body = {"method": self.method, "residual_margin": self.residual_margin.tolist(), "margin_bias": self.margin_bias,
                "margin_sigma": self.margin_sigma, "sigmoid": None if self.sigmoid is None else {
                    "intercept": self.sigmoid.intercept, "slope": self.sigmoid.slope},
                "offsets": self.offsets, "home_away_residual_correlation": self.home_away_residual_correlation}
        # Schema-1 calibrations serialize exactly as before because they omit the total residual keys.
        if self.residual_total is not None:
            body.update(residual_total=self.residual_total.tolist(), total_bias=self.total_bias)
        if self.residual_pairs is not None:
            body.update(residual_pairs=self.residual_pairs.tolist())
        return body

    @classmethod
    def restore(cls, body: dict) -> "ScoreCalibration":
        method = body["method"]
        if method not in PROBABILITY_METHODS:
            raise ValueError("Invalid probability method")
        residuals = np.asarray([_number(x, "margin residual") for x in body["residual_margin"]])
        sigma = _number(body["margin_sigma"], "residual standard deviation")
        offsets = np.asarray(body["offsets"], dtype=np.float64)
        if (len(residuals) < 20 or np.any(np.diff(residuals) < 0) or sigma <= 0
            or offsets.shape != (len(INTERVAL_LEVELS), len(PAIR_METRICS), 2)
            or np.any(~np.isfinite(offsets)) or np.any(offsets[:, :, 0] > offsets[:, :, 1])):
            raise ValueError("Invalid calibration residual summary")
        link = body["sigmoid"]
        sigmoid = None if link is None else SigmoidCalibration(_number(link["intercept"], "sigmoid intercept"),
                                                                 _number(link["slope"], "sigmoid slope"))
        if (method == "sigmoid" and sigmoid is None) or (sigmoid is not None and sigmoid.slope <= 0):
            raise ValueError("Invalid sigmoid calibration")
        stored_correlation = body["home_away_residual_correlation"]
        correlation = None if stored_correlation is None else _number(stored_correlation, "residual correlation")
        if correlation is not None and not -1.000000001 <= correlation <= 1.000000001:
            raise ValueError("Invalid residual correlation")
        totals, total_bias = None, None
        if "residual_total" in body or "total_bias" in body:
            totals = np.asarray([_number(x, "total residual") for x in body["residual_total"]])
            total_bias = _number(body["total_bias"], "total residual mean")
            if (len(totals) != len(residuals) or np.any(np.diff(totals) < 0)
                or abs(float(totals.mean()) - total_bias) > 1e-6 * max(1.0, abs(total_bias))):
                raise ValueError("Invalid total residual summary")
        pairs = None
        if "residual_pairs" in body:
            pairs = np.asarray([[_number(x, "paired residual") for x in pair] for pair in body["residual_pairs"]])
            if (totals is None or pairs.shape != (len(residuals), 2)
                or not np.allclose(np.sort(pairs[:, 0] - pairs[:, 1]), residuals, rtol=0, atol=1e-9)
                or not np.allclose(np.sort(pairs.sum(axis=1)), totals, rtol=0, atol=1e-9)):
                raise ValueError("The paired residuals disagree with the margin and total residuals")
        return cls(method, residuals, _number(body["margin_bias"], "residual bias"), sigma, sigmoid,
                   tuple(tuple(tuple(pair) for pair in level) for level in offsets.tolist()), correlation,
                   totals, total_bias, pairs)


@dataclass(frozen=True, slots=True)
class V40Prediction:
    projected_home_points: float
    projected_away_points: float
    home_win_probability: float
    intervals: dict[str, dict[str, tuple[float, float]]]
    raw_predictors: Predictors
    imputed_predictors: dict[str, float]

    @property
    def projected_margin(self) -> float:
        return self.projected_home_points - self.projected_away_points

    @property
    def projected_total(self) -> float:
        return self.projected_home_points + self.projected_away_points

    @property
    def away_win_probability(self) -> float:
        return 1 - self.home_win_probability


@dataclass(frozen=True, slots=True)
class V40Forecast:
    predictions: dict[str, V40Prediction]
    unavailable: dict[str, str]
    weights: dict[str, dict[str, float]]
    strategy: str


def _artifact_bytes(body: dict) -> bytes:
    return (json.dumps(body, sort_keys=True, allow_nan=False, separators=(",", ":")) + "\n").encode("utf-8")


type Member = BaseModel | StrengthMember


def member_points(models: Mapping[str, Member], rows: Sequence[Pregame],
                  history: Sequence[Game] | None = None) -> dict[str, Vector]:
    """Home and away points of every member. Only M5b reads ``history``, the finished games it replays."""
    return {name: model.predict(rows, history) if name == STRENGTH_MEMBER else model.predict(rows)
            for name, model in models.items()}


def make_artifact(metadata: dict, models: dict[str, Member], fusion: Fusion, calibrations: dict[str, ScoreCalibration]) -> bytes:
    if not all(value.supports_market_totals and value.residual_pairs is not None for value in calibrations.values()):
        raise ValueError("A current ensemble artifact requires total and paired residuals in every calibration")
    names = check_members(models)
    if fusion.names != names or set(calibrations) != {*names, "ensemble"}:
        raise ValueError("The fusion weights and calibrations must cover exactly the ensemble's members")
    body = {"schema": ARTIFACT_SCHEMA, "members": list(names), "metadata": metadata,
            "models": {name: model.parameters() for name, model in models.items()},
            "fusion": {"strategy": fusion.strategy, **fusion.parameters()},
            "calibrations": {name: value.parameters() for name, value in calibrations.items()}}
    fingerprint = hashlib.sha256(_artifact_bytes(body)).hexdigest()[:16]
    cutoff = date.fromisoformat(metadata["training"]["cutoff"])
    return _artifact_bytes({"model_version": f"v40-ensemble-{cutoff:%Y%m%d}-{fingerprint}", **body})


@dataclass(frozen=True, slots=True)
class V40Ensemble:
    model_version: str
    parameters_sha256: str
    training_cutoff: date
    trained_at_utc: datetime
    elo_config: EloConfig
    metadata: dict
    models: dict[str, Member]
    fusion: Fusion
    calibrations: dict[str, ScoreCalibration]
    schema: int = ARTIFACT_SCHEMA

    @property
    def members(self) -> tuple[str, ...]:
        return tuple(self.models)

    @property
    def supports_market_totals(self) -> bool:
        """Schema-1 artifacts forecast as before but cannot price over/under lines."""
        return self.schema >= 2

    @classmethod
    def load(cls, path: str | Path, *, expected_sha256: str) -> "V40Ensemble":
        return cls.from_bytes(Path(path).read_bytes(), expected_sha256=expected_sha256)

    @classmethod
    def from_bytes(cls, payload: bytes, *, expected_sha256: str) -> "V40Ensemble":
        digest = hashlib.sha256(payload).hexdigest()
        if digest != expected_sha256 or len(payload) > 16 * 1024 * 1024:
            raise ValueError("v4 ensemble artifact failed SHA-256 or size verification")
        try:
            body = json.loads(payload)
            version = body.pop("model_version")
            metadata = body["metadata"]
            cutoff = date.fromisoformat(metadata["training"]["cutoff"])
            trained = datetime.fromisoformat(metadata["trained_at_utc"])
            fingerprint = hashlib.sha256(_artifact_bytes(body)).hexdigest()[:16]
            schema = body["schema"]
            if type(schema) is not int or schema not in SUPPORTED_ARTIFACT_SCHEMAS:
                raise ValueError("Unsupported v4 ensemble artifact schema")
            # Artifacts before schema 3 have exactly M1-M4; from schema 3 the artifact names its members.
            names = check_members(body.get("members", ())) if schema >= 3 else MODEL_NAMES
            if (version != f"v40-ensemble-{cutoff:%Y%m%d}-{fingerprint}"
                or trained.utcoffset() is None or cutoff >= trained.date()
                or set(body["models"]) != set(names)
                or set(body["calibrations"]) != {*names, "ensemble"}
                or schema >= 3 and any(set(body["fusion"][part]) != set(names) for part in ("margin", "total"))):
                raise ValueError("Unsupported v4 ensemble artifact metadata")
            calibrations = {name: ScoreCalibration.restore(value) for name, value in body["calibrations"].items()}
            if any(value.supports_market_totals != (schema >= 2) for value in calibrations.values()):
                raise ValueError("Ensemble calibration residuals do not match the artifact schema")
            if any((value.residual_pairs is not None) != (schema >= 3) for value in calibrations.values()):
                raise ValueError("Paired calibration residuals do not match the artifact schema")
            return cls(version, digest, cutoff, trained, EloConfig(**metadata["elo"]), metadata,
                       {name: StrengthMember.restore(body["models"][name]) if name == STRENGTH_MEMBER
                        else BaseModel.restore(name, body["models"][name]) for name in names},
                       Fusion.restore(body["fusion"]["strategy"], body["fusion"], names), calibrations, schema)
        except (AttributeError, IndexError, KeyError, TypeError, OverflowError) as error:
            raise ValueError("Malformed v4 ensemble artifact") from error

    def member_points(self, rows: Sequence[Pregame], history: Sequence[Game] | None = None) -> dict[str, Vector]:
        return member_points(self.models, rows, history)

    def predict_many(self, rows: Sequence[Pregame], history: Sequence[Game] | None = None) -> list[V40Forecast]:
        """Forecast each row. ``history`` holds the finished games; it is required when M5b is a member.

        Without M5b's forecasts a five-member ensemble raises ``StrengthError``: it never becomes a four-member one.
        """
        weights = self.fusion.parameters()
        output = [V40Forecast({}, {}, weights, self.fusion.strategy) for _ in rows]
        ready = []
        for index, row in enumerate(rows):
            if row.game.game_date <= self.training_cutoff:
                reason = "Game date is within the fit or calibration period"
            elif not eligible(row):
                reason = "Outside the verified non-neutral regular-season cohort"
            else:
                ready.append(index)
                continue
            output[index].unavailable.update(dict.fromkeys((*self.members, "ensemble"), reason))
        if not ready:
            return output
        selected = [rows[index] for index in ready]
        audits: dict[str, Predictors] = {}
        predictions = {}
        for name, model in self.models.items():
            if name != STRENGTH_MEMBER:
                predictions[name] = model.predict(selected)
                continue
            if history is None:
                raise StrengthError("M5b needs the finished games, and none were given.")
            strength = model.forecasts(history, [row.game for row in selected])
            missing = [row.game.game_id for row in selected if row.game.game_id not in strength]
            values = [strength.get(row.game.game_id) for row in selected]
            if missing or not all(np.isfinite((value.home, value.away)).all() for value in values):
                raise StrengthError(f"M5b gave no forecast for {len(missing) or 'some'} of {len(selected)} games.")
            predictions[name] = np.asarray([(value.home, value.away) for value in values])
            audits = {row.game.game_id: model.audit(value) for row, value in zip(selected, values, strict=True)}
        predictions["ensemble"] = self.fusion.combine(np.stack(list(predictions.values()), axis=1))
        for name, points in predictions.items():
            available = np.all(np.isfinite(points), axis=1)
            if name in ("M3", "ensemble"):
                reason = MISSING_POSSESSIONS
                for position in np.flatnonzero(~available):
                    output[ready[position]].unavailable[name] = reason
            calibrated = self.calibrations[name]
            predicted = points[available]
            probabilities = calibrated.probabilities(predicted[:, 0] - predicted[:, 1])
            intervals = calibrated.intervals(predicted)
            for position, pair, probability, limits in zip(np.flatnonzero(available), predicted, probabilities, intervals, strict=True):
                forecast = output[ready[position]]
                if name == "ensemble":
                    raw = {f"{model}.{feature}": value for model, result in forecast.predictions.items()
                           for feature, value in result.raw_predictors.items()}
                    imputed = {f"{model}.{feature}": value for model, result in forecast.predictions.items()
                               for feature, value in result.imputed_predictors.items()}
                elif name == STRENGTH_MEMBER:
                    raw, imputed = audits[selected[position].game.game_id], {}
                else:
                    raw, imputed = self.models[name].input_audit(selected[position])
                forecast.predictions[name] = V40Prediction(float(pair[0]), float(pair[1]), float(probability), {
                    key: {str(level): tuple(limits[j, i].tolist()) for j, level in enumerate(INTERVAL_LEVELS)}
                    for i, key in enumerate(PAIR_METRICS)
                }, raw, imputed)
        return output
