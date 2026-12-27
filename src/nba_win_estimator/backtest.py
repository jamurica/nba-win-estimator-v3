"""Run pinned development folds or the separate one-time final evaluation."""

import argparse
import csv
import hashlib
import io
import json
import platform
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from math import isfinite
from pathlib import Path
from uuid import uuid4

import numpy as np
import sklearn
from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score

from .data import (
    DEFAULT_CACHE_DIR,
    SOURCE_VERSION,
    Game,
    _atomic_write,
    read_games,
    write_export,
)
from .features import EloConfig, FeatureRow, build_features
from .modeling import (
    LOGISTIC_C,
    PREDICTOR_NAMES,
    PROBABILITY_MODELS,
    REST_CAP_DAYS,
    RIDGE_ALPHA,
    SIGMOID_C,
    SIGMOID_CLIP,
    TOTAL_FEATURES,
    WIN_FEATURES,
    Forecasts,
    ModelSuite,
    SigmoidCalibration,
    Vector,
    reliability_bins,
)

SNAPSHOT_SHA256 = "46814d80064bf7f7a80eb809b04a8d182cf4c6f53ab9c09f96f14e0e44fa625f"
DEFAULT_SNAPSHOT = DEFAULT_CACHE_DIR / "snapshots" / f"{SNAPSHOT_SHA256}.csv"
DEFAULT_OUTPUT_DIR = Path("data/exports/modeling")
DEVELOPMENT_SEASONS = (2019, 2020, 2021, 2022)
DEVELOPMENT_FOLDS = (2021, 2022)
HOLDOUT_SEASON = 2023
SELECTION_FORMAT = 1
SIMPLICITY_TOLERANCE = 0.001
CALIBRATION_MINIMUM_GAIN = 0.001
ELO_CONFIG = EloConfig()
HISTORY_STAGES = ("regular", "play_in", "playoffs")


def _protocol() -> dict:
    return {
        "development_seasons": list(DEVELOPMENT_SEASONS),
        "development_fold_test_seasons": list(DEVELOPMENT_FOLDS),
        "holdout_season": HOLDOUT_SEASON,
        "evaluation_cohort": "non-neutral regular-season games",
        "history_stages": list(HISTORY_STAGES),
        "information_cutoff": "exclusive archive calendar date",
        "elo": asdict(ELO_CONFIG),
        "features": {
            "logistic_elo": list(WIN_FEATURES[:1]),
            "logistic_full_and_ridge_margin": list(WIN_FEATURES),
            "ridge_total": list(TOTAL_FEATURES),
            "rest_cap_days_per_side": REST_CAP_DAYS,
        },
        "preprocessing": "training medians and population standardization plus missing indicators",
        "logistic_l2_c": LOGISTIC_C,
        "ridge_alpha": RIDGE_ALPHA,
        "margin_sigma": "population standard deviation of training residuals",
        "probability_simplicity_order": list(PROBABILITY_MODELS),
        "selection_metric": "pooled raw walk-forward log loss",
        "simplicity_tolerance": SIMPLICITY_TOLERANCE,
        "sigmoid_logit_clip": SIGMOID_CLIP,
        "sigmoid_logistic_c": SIGMOID_C,
        "sigmoid_minimum_log_loss_gain": CALIBRATION_MINIMUM_GAIN,
        "sigmoid_trial_fit_season": DEVELOPMENT_FOLDS[0],
        "sigmoid_trial_evaluation_season": DEVELOPMENT_FOLDS[1],
        "bin_count": 10,
    }


def _runtime() -> dict[str, str]:
    return {
        "python": platform.python_version(),
        "numpy": np.__version__,
        "scikit_learn": sklearn.__version__,
    }


def select_probability_model(candidate_log_loss: Mapping[str, float]) -> str:
    if set(candidate_log_loss) != set(PROBABILITY_MODELS) or not all(
        isfinite(value) and value >= 0 for value in candidate_log_loss.values()
    ):
        raise ValueError("Selection requires finite log loss for each prespecified candidate")
    cutoff = min(candidate_log_loss.values()) + SIMPLICITY_TOLERANCE
    return next(model for model in PROBABILITY_MODELS if candidate_log_loss[model] <= cutoff)


@dataclass(frozen=True, slots=True)
class FrozenSelection:
    probability_model: str
    candidate_log_loss: dict[str, float]
    sigmoid_trial_raw_log_loss: float | None = None
    sigmoid_trial_log_loss: float | None = None
    sigmoid: SigmoidCalibration | None = None

    def __post_init__(self) -> None:
        if self.probability_model != select_probability_model(self.candidate_log_loss):
            raise ValueError("Frozen probability model disagrees with the prespecified selection rule")
        raw, trial = self.sigmoid_trial_raw_log_loss, self.sigmoid_trial_log_loss
        if self.probability_model == "home_rate":
            if raw is not None or trial is not None or self.sigmoid is not None:
                raise ValueError("The home-rate model does not use a sigmoid trial")
            return
        if raw is None or trial is None or not all(isfinite(x) and x >= 0 for x in (raw, trial)):
            raise ValueError("A variable candidate requires the later sigmoid trial metrics")
        if (self.sigmoid is not None) != (raw - trial > CALIBRATION_MINIMUM_GAIN):
            raise ValueError("Frozen calibration disagrees with the prespecified acceptance rule")

    def metadata(self) -> dict:
        return {
            "format_version": SELECTION_FORMAT,
            "source_version": SOURCE_VERSION,
            "snapshot_sha256": SNAPSHOT_SHA256,
            "protocol": _protocol(),
            "runtime": _runtime(),
            "selection": asdict(self),
        }

    @classmethod
    def from_metadata(cls, metadata: dict) -> "FrozenSelection":
        fixed = {
            "format_version": SELECTION_FORMAT,
            "source_version": SOURCE_VERSION,
            "snapshot_sha256": SNAPSHOT_SHA256,
            "protocol": _protocol(),
            "runtime": _runtime(),
        }
        if not isinstance(metadata, dict) or any(metadata.get(key) != value for key, value in fixed.items()):
            raise ValueError("Frozen selection does not match the snapshot, protocol, schema or runtime")
        try:
            selected = dict(metadata["selection"])
            if selected["sigmoid"] is not None:
                selected["sigmoid"] = SigmoidCalibration(**selected["sigmoid"])
            return cls(**selected)
        except (KeyError, TypeError, AttributeError) as error:
            raise ValueError("Frozen selection has invalid decision fields") from error


def _feature_rows(games: Iterable[Game], through_season: int) -> list[FeatureRow]:
    return build_features(
        (
            game for game in games
            if DEVELOPMENT_SEASONS[0] <= game.season_end_year <= through_season
            and game.stage in HISTORY_STAGES
        ),
        ELO_CONFIG,
    )


def training_and_test_rows(
    rows: Sequence[FeatureRow], test_season: int
) -> tuple[list[FeatureRow], list[FeatureRow]]:
    eligible = [row for row in rows if row.game.stage == "regular" and not row.game.neutral_site]
    train = [row for row in eligible if row.game.season_end_year < test_season]
    test = [row for row in eligible if row.game.season_end_year == test_season]
    if not train or not test:
        raise ValueError(f"Season {test_season} requires nonempty training and evaluation cohorts")
    if max(row.game.game_date for row in train) >= min(row.game.game_date for row in test):
        raise ValueError("Every training date must precede the evaluation dates")
    return train, test


def _observed_wins(rows: Sequence[FeatureRow]) -> Vector:
    return np.asarray([row.game.home_win for row in rows], dtype=np.float64)


def _log_loss(observed: Vector, probability: Vector) -> float:
    return float(log_loss(observed, probability, labels=(0, 1)))


def _binary_metrics(observed: Vector, probability: Vector) -> dict:
    bins = reliability_bins(observed, probability)
    ece = sum(
        bucket["count"] * abs(bucket["mean_prediction"] - bucket["observed_rate"])
        for bucket in bins if bucket["count"]
    ) / len(observed)
    return {
        "log_loss": _log_loss(observed, probability),
        "brier": float(brier_score_loss(observed, probability)),
        "accuracy": float(np.mean((probability >= 0.5) == observed)),
        "roc_auc": float(roc_auc_score(observed, probability)) if len(np.unique(observed)) == 2 else None,
        "ece_10": ece,
        "reliability_bins": bins,
    }


def _point_metrics(observed: Vector, prediction: Vector) -> dict[str, float]:
    residual = observed - prediction
    return {"mae": float(np.mean(np.abs(residual))), "rmse": float(np.sqrt(np.mean(residual**2)))}


@dataclass(frozen=True, slots=True)
class GameForecast:
    game: Game
    values: dict[str, float | None]
    probabilities: dict[str, float]
    selected_home: float
    baseline_margin: float
    baseline_total: float
    projected_margin: float
    projected_total: float

    def csv_row(self) -> dict:
        game = self.game
        return {
            "game_id": game.game_id,
            "season_end_year": game.season_end_year,
            "game_date": game.game_date.isoformat(),
            "information_cutoff": game.game_date.isoformat(),
            "home_team_id": game.home_team_id,
            "away_team_id": game.away_team_id,
            "observed_home_points": game.home_score,
            "observed_away_points": game.away_score,
            "observed_home_win": game.home_win,
            "observed_margin": game.point_margin,
            "observed_total": game.home_score + game.away_score,
            **{f"p_{name}": self.probabilities[name] for name in PROBABILITY_MODELS},
            "p_selected_home": self.selected_home,
            "p_selected_away": 1 - self.selected_home,
            "baseline_margin": self.baseline_margin,
            "baseline_total": self.baseline_total,
            "projected_margin": self.projected_margin,
            "projected_total": self.projected_total,
            "projected_home_points": (self.projected_total + self.projected_margin) / 2,
            "projected_away_points": (self.projected_total - self.projected_margin) / 2,
            **{name: self.values[name] for name in PREDICTOR_NAMES},
        }


@dataclass(frozen=True, slots=True)
class ForecastFold:
    season: int
    training_rows: list[FeatureRow]
    test_rows: list[FeatureRow]
    suite: ModelSuite
    forecasts: Forecasts

    @classmethod
    def fit(cls, feature_rows: Sequence[FeatureRow], season: int) -> "ForecastFold":
        train, test = training_and_test_rows(feature_rows, season)
        model = ModelSuite.fit(train)
        return cls(season, train, test, model, model.predict(test))

    def game_forecasts(self, selected: Vector) -> list[GameForecast]:
        forecast = self.forecasts
        return [
            GameForecast(
                row.game,
                forecast.values[index],
                {name: float(values[index]) for name, values in forecast.probabilities.items()},
                float(selected[index]),
                self.suite.baseline_margin,
                self.suite.baseline_total,
                float(forecast.projected_margin[index]),
                float(forecast.projected_total[index]),
            )
            for index, row in enumerate(self.test_rows)
        ]


def _metrics(forecasts: Sequence[GameForecast]) -> dict:
    observed = np.asarray([forecast.game.home_win for forecast in forecasts])
    margin = np.asarray([forecast.game.point_margin for forecast in forecasts])
    total = np.asarray([forecast.game.home_score + forecast.game.away_score for forecast in forecasts])
    win = {
        model: _binary_metrics(observed, np.asarray([row.probabilities[model] for row in forecasts]))
        for model in PROBABILITY_MODELS
    }
    win["selected"] = _binary_metrics(observed, np.asarray([row.selected_home for row in forecasts]))
    return {
        "games": len(forecasts),
        "probability": win,
        "point_margin": {
            "training_mean": _point_metrics(margin, np.asarray([row.baseline_margin for row in forecasts])),
            "ridge": _point_metrics(margin, np.asarray([row.projected_margin for row in forecasts])),
        },
        "point_total": {
            "training_mean": _point_metrics(total, np.asarray([row.baseline_total for row in forecasts])),
            "ridge": _point_metrics(total, np.asarray([row.projected_total for row in forecasts])),
        },
        "missing_predictors": {
            name: sum(row.values[name] is None for row in forecasts) for name in PREDICTOR_NAMES
        },
    }


@dataclass(frozen=True, slots=True)
class DevelopmentRun:
    selection: FrozenSelection
    forecasts: list[GameForecast]
    metrics: dict


def develop(games: Iterable[Game]) -> DevelopmentRun:
    """Make the decision from development dates alone, even if passed later games."""
    rows = _feature_rows(games, DEVELOPMENT_SEASONS[-1])
    earlier, later = (ForecastFold.fit(rows, season) for season in DEVELOPMENT_FOLDS)
    early_actual = _observed_wins(earlier.test_rows)
    later_actual = _observed_wins(later.test_rows)
    pooled_actual = np.concatenate((early_actual, later_actual))
    losses = {
        name: _log_loss(pooled_actual, np.concatenate((
            earlier.forecasts.probabilities[name], later.forecasts.probabilities[name]
        )))
        for name in PROBABILITY_MODELS
    }
    model = select_probability_model(losses)
    early_p = earlier.forecasts.probabilities[model]
    later_p = later.forecasts.probabilities[model]
    later_selected = later_p
    trial_metrics = None
    raw_loss = trial_loss = None
    final_sigmoid = None
    if model != "home_rate":
        trial = SigmoidCalibration.fit(early_p, early_actual)
        trial_p = trial.apply(later_p)
        trial_metrics = _binary_metrics(later_actual, trial_p)
        trial_loss = trial_metrics["log_loss"]
        raw_loss = _log_loss(later_actual, later_p)
        if raw_loss - trial_loss > CALIBRATION_MINIMUM_GAIN:
            later_selected = trial_p
            final_sigmoid = SigmoidCalibration.fit(np.concatenate((early_p, later_p)), pooled_actual)
    selection = FrozenSelection(model, losses, raw_loss, trial_loss, final_sigmoid)
    early_games = earlier.game_forecasts(early_p)
    later_games = later.game_forecasts(later_selected)
    pooled_games = early_games + later_games
    return DevelopmentRun(selection, pooled_games, {
        "pooled": _metrics(pooled_games),
        "folds": {
            str(fold.season): {
                "training_games": len(fold.training_rows),
                "training_seasons": sorted({row.game.season_end_year for row in fold.training_rows}),
                "margin_residual_sigma": fold.suite.margin_residual_sigma,
                **_metrics(forecasts),
            }
            for fold, forecasts in ((earlier, early_games), (later, later_games))
        },
        "sigmoid_trial_later_season": trial_metrics,
        "elo_form_rest_ablation_log_loss_full_minus_elo": losses["logistic_full"] - losses["logistic_elo"],
        "legacy_coverage": {"A": 0, "B": 0, "C": 0},
    })


@dataclass(frozen=True, slots=True)
class HoldoutRun:
    forecasts: list[GameForecast]
    metrics: dict
    parameters: dict


def run_holdout(games: Iterable[Game], selection: FrozenSelection) -> HoldoutRun:
    """Refit on the four development seasons and apply the frozen decision to 2023."""
    rows = _feature_rows(games, HOLDOUT_SEASON)
    fold = ForecastFold.fit(rows, HOLDOUT_SEASON)
    selected = fold.forecasts.probabilities[selection.probability_model]
    if selection.sigmoid is not None:
        selected = selection.sigmoid.apply(selected)
    forecasts = fold.game_forecasts(selected)
    return HoldoutRun(
        forecasts,
        {
            "season_end_year": HOLDOUT_SEASON,
            "training_games": len(fold.training_rows),
            "training_seasons": sorted({row.game.season_end_year for row in fold.training_rows}),
            "probability_model": selection.probability_model,
            "calibrated": selection.sigmoid is not None,
            "legacy_coverage": {"A": 0, "B": 0, "C": 0},
            **_metrics(forecasts),
        },
        {
            "probability_model": selection.probability_model,
            "sigmoid": asdict(selection.sigmoid) if selection.sigmoid is not None else None,
            "elo": asdict(ELO_CONFIG),
            **fold.suite.parameters(),
        },
    )


def _snapshot(path: Path, seasons: Sequence[int]) -> list[Game]:
    with path.open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    if checksum != SNAPSHOT_SHA256:
        raise ValueError("Snapshot checksum does not match the pinned IRW snapshot")
    return read_games(path, seasons)


def _write_json(path: Path, value: dict) -> None:
    write_export(path, (json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8"))


def _write_forecasts(path: Path, forecasts: Sequence[GameForecast]) -> None:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=list(forecasts[0].csv_row()))
    writer.writeheader()
    writer.writerows(game.csv_row() for game in forecasts)
    _atomic_write(path, output.getvalue().encode("utf-8"))


def _publish_holdout(directory: Path, result: HoldoutRun, selection_digest: str) -> None:
    # Inherit the project directory's permissions so desktop Excel can read the export.
    staging = directory.with_name(f".holdout-{uuid4().hex}")
    staging.mkdir()
    games = staging / "games.csv"
    parameters = staging / "model_parameters.json"
    metrics = staging / "metrics.json"
    try:
        _write_forecasts(games, result.forecasts)
        provenance = {"selection_sha256": selection_digest}
        _write_json(parameters, {**result.parameters, **provenance})
        _write_json(metrics, {**result.metrics, **provenance})
        staging.rename(directory)
    finally:
        if staging.is_dir():
            for path in (games, parameters, metrics):
                path.unlink(missing_ok=True)
            staging.rmdir()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="stage", required=True)
    development = commands.add_parser("develop", help="Score development folds and freeze a choice")
    development.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT)
    development.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    holdout = commands.add_parser("holdout", help="Score the final season using the frozen choice")
    holdout.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT)
    holdout.add_argument("--selection", type=Path, default=DEFAULT_OUTPUT_DIR / "selection.json")
    args = parser.parse_args(argv)
    try:
        if args.stage == "develop":
            if (args.output_dir / "holdout").exists():
                raise ValueError("A holdout evaluation has already been published in this output directory")
            result = develop(_snapshot(args.snapshot, DEVELOPMENT_SEASONS))
            _write_forecasts(args.output_dir / "development_games.csv", result.forecasts)
            _write_json(args.output_dir / "development_metrics.json", result.metrics)
            selection_path = args.output_dir / "selection.json"
            _write_json(selection_path, result.selection.metadata())
            print(f"Frozen development selection: {selection_path}")
        else:
            directory = args.selection.parent / "holdout"
            if directory.exists():
                raise ValueError("A holdout evaluation has already been published in this output directory")
            frozen = args.selection.read_bytes()
            selection = FrozenSelection.from_metadata(json.loads(frozen))
            games = _snapshot(args.snapshot, (*DEVELOPMENT_SEASONS, HOLDOUT_SEASON))
            result = run_holdout(games, selection)
            _publish_holdout(directory, result, hashlib.sha256(frozen).hexdigest())
            print(f"Completed holdout evaluation: {directory}")
    except (OSError, ValueError) as error:
        parser.exit(1, f"Backtest failed: {error}\n")


if __name__ == "__main__":
    main()
