"""Replay the frozen v3 fit on historical feature rows and resultless fixtures."""

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from math import isfinite
from pathlib import Path
from typing import ClassVar, cast

import numpy as np

from .features import EloConfig, FeatureRow, Fixture
from .modeling import (
    TOTAL_FEATURES,
    WIN_FEATURES,
    LinearModel,
    ModelSuite,
    TrainTransform,
    Vector,
)


def _number(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    try:
        numeric = float(value)
    except OverflowError as error:
        raise ValueError(f"{name} must be a finite number") from error
    if not isfinite(numeric):
        raise ValueError(f"{name} must be a finite number")
    return numeric


def _vector(value: object, size: int, name: str) -> Vector:
    if not isinstance(value, (tuple, list)) or len(value) != size:
        raise ValueError(f"{name} must contain {size} numbers")
    values = np.asarray([_number(item, name) for item in value], dtype=np.float64)
    values.setflags(write=False)
    return values


def _restore_linear(value: object, names: tuple[str, ...], name: str) -> LinearModel:
    if not isinstance(value, Mapping) or (
        value.get("input_features") != list(names)
        or value.get("design_terms") != [*names, *(f"{item}_missing" for item in names)]
    ):
        raise ValueError(f"{name} has unexpected inputs or design terms")

    size = len(names)
    medians = _vector(value.get("medians"), size, f"{name} medians")
    centers = _vector(value.get("centers"), size, f"{name} centers")
    scales = _vector(value.get("scales"), size, f"{name} scales")
    if np.any(scales <= 0):
        raise ValueError(f"{name} scales must be positive")
    return LinearModel(
        names,
        TrainTransform(medians, centers, scales),
        _number(value.get("intercept"), f"{name} intercept"),
        _vector(value.get("coefficients"), 2 * size, f"{name} coefficients"),
    )


@dataclass(frozen=True, slots=True)
class FrozenV3Forecast:
    predictors: dict[str, float | None]
    probabilities: dict[str, float]
    baseline_margin: float
    baseline_total: float
    projected_margin: float
    projected_total: float

    @property
    def home_win_probability(self) -> float:
        return self.probabilities["margin_normal"]

    @property
    def away_win_probability(self) -> float:
        return 1 - self.home_win_probability

    @property
    def projected_home_points(self) -> float:
        return (self.projected_total + self.projected_margin) / 2

    @property
    def projected_away_points(self) -> float:
        return (self.projected_total - self.projected_margin) / 2

    def excel_fields(self) -> dict[str, float | None]:
        """Return the numeric forecast and predictor fields of the v3 archive schema."""
        return {
            **{f"p_{name}": probability for name, probability in self.probabilities.items()},
            "p_selected_home": self.home_win_probability,
            "p_selected_away": self.away_win_probability,
            "baseline_margin": self.baseline_margin,
            "baseline_total": self.baseline_total,
            "projected_margin": self.projected_margin,
            "projected_total": self.projected_total,
            "projected_home_points": self.projected_home_points,
            "projected_away_points": self.projected_away_points,
            **self.predictors,
        }


@dataclass(frozen=True, slots=True)
class FrozenV3Model:
    model_version: ClassVar[str] = "v3"
    elo_config: EloConfig
    selection_sha256: str
    parameters_sha256: str
    _suite: ModelSuite

    @classmethod
    def load(cls, path: str | Path) -> "FrozenV3Model":
        """Read the parameter JSON and hash the exact file bytes for provenance."""
        payload = Path(path).read_bytes()
        return cls._restore(json.loads(payload), hashlib.sha256(payload).hexdigest())

    @classmethod
    def from_parameters(cls, parameters: Mapping[str, object]) -> "FrozenV3Model":
        """Restore in-memory parameters and hash their standard v3 JSON serialization."""
        payload = (json.dumps(dict(parameters), indent=2, sort_keys=True, allow_nan=False) + "\n").encode()
        return cls._restore(parameters, hashlib.sha256(payload).hexdigest())

    @classmethod
    def _restore(cls, parameters: object, digest: str) -> "FrozenV3Model":
        if not isinstance(parameters, Mapping) or (
            parameters.get("probability_model") != "margin_normal"
            or "sigmoid" not in parameters
            or parameters["sigmoid"] is not None
        ):
            raise ValueError("Frozen v3 requires margin_normal without sigmoid calibration")
        selection = parameters.get("selection_sha256")
        if not isinstance(selection, str) or re.fullmatch(r"[a-f0-9]{64}", selection) is None:
            raise ValueError("Frozen v3 requires a valid selection SHA-256")

        config = EloConfig()
        elo = parameters.get("elo")
        if not isinstance(elo, Mapping) or elo.keys() != asdict(config).keys() or any(
            _number(elo[key], key) != value for key, value in asdict(config).items()
        ):
            raise ValueError("Parameters do not match the v3 Elo configuration")

        home_rate = _number(parameters.get("home_rate"), "training home rate")
        sigma = _number(parameters.get("margin_residual_sigma"), "margin residual sigma")
        if not 0 < home_rate < 1 or sigma <= 0:
            raise ValueError("Frozen v3 requires a training home rate in (0, 1) and positive sigma")
        suite = ModelSuite(
            home_rate=home_rate,
            baseline_margin=_number(parameters.get("baseline_margin"), "training margin"),
            baseline_total=_number(parameters.get("baseline_total"), "training total"),
            logistic_elo=_restore_linear(parameters.get("logistic_elo"), WIN_FEATURES[:1], "logistic Elo"),
            logistic_full=_restore_linear(parameters.get("logistic_full"), WIN_FEATURES, "logistic full"),
            margin=_restore_linear(parameters.get("ridge_margin"), WIN_FEATURES, "Ridge margin"),
            total=_restore_linear(parameters.get("ridge_total"), TOTAL_FEATURES, "Ridge total"),
            margin_residual_sigma=sigma,
        )
        return cls(config, selection, digest, suite)

    def predict_many(self, rows: Sequence[FeatureRow | FeatureRow[Fixture]]) -> list[FrozenV3Forecast]:
        if not rows:
            return []
        # ModelSuite inference consumes only the pregame features and Elo probability.
        forecast = self._suite.predict(cast(Sequence[FeatureRow], rows))
        return [
            FrozenV3Forecast(
                predictors,
                {name: float(values[index]) for name, values in forecast.probabilities.items()},
                self._suite.baseline_margin,
                self._suite.baseline_total,
                float(forecast.projected_margin[index]),
                float(forecast.projected_total[index]),
            )
            for index, predictors in enumerate(forecast.values)
        ]

    def predict(self, row: FeatureRow | FeatureRow[Fixture]) -> FrozenV3Forecast:
        return self.predict_many([row])[0]
