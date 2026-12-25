"""Chronological score-model development and evaluation with immutable artifacts."""

import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
from sklearn.metrics import roc_auc_score

from .current_model import FrozenV3Model
from .data import Game
from .features import FeatureRow
from .forecast_ledger import write_csv
from .members import STRENGTH_MEMBER, check_members
from .modeling import Vector, reliability_bins
from .strength_member import FACT_KEYS, StrengthMember, closed_games_sha256
from .v31_experiment import _new_directory, _write_json
from .v40_live import TOTAL_CALIBRATION_COLUMNS
from .v40_model import (
    INTERVAL_LEVELS,
    MODEL_NAMES,
    PAIR_METRICS,
    PROBABILITY_METHODS,
    STRATEGIES,
    BaseModel,
    Fusion,
    PossessionLabel,
    ScoreCalibration,
    V40Ensemble,
    advanced_ready,
    analytical_possession_forecast,
    eligible,
    has_possession_target,
    make_artifact,
    member_points,
    score_coordinates,
)

NBA_ZONE = ZoneInfo("America/New_York")
FIXED_DEVELOPMENT = (2023, 2024)
FIXED_FUSION_SEASON = 2025
V32_EXPERIMENT_LAST_DATE = date(2026, 12, 1)
TUNING_GRID = {"M1": (10, 100), "M2": (40, 160), "M3": (25, 100), "M4": (2, 3)}
FUSION_TIE_POINTS = 0.02
PROBABILITY_LOGLOSS_THRESHOLD = 0.002
PROBABILITY_BRIER_TOLERANCE = 0.0005
MIN_CALIBRATION_GAMES = 60
MIN_CALIBRATION_TAIL = 20
BOOTSTRAP_BLOCK_DAYS = 14
BOOTSTRAP_TRIALS = 2_000
COMPARISON_COLUMNS = (
    "cohort", "variant", "season_end_year", "phase", "games", "eligible_games", "available_games",
    "coverage", "common_coverage", "mean_score_mae", "mean_score_rmse",
    *(f"{measure}_{target}" for target in PAIR_METRICS for measure in ("mae", "rmse", "bias")),
    "brier_score", "log_loss", "accuracy", "roc_auc", "ece",
    *(f"coverage_{target}_{level}" for target in PAIR_METRICS for level in INTERVAL_LEVELS),
)
PIT_BINS = 10
TOTAL_CALIBRATION_FILE = "total_calibration.csv"


@dataclass(frozen=True, slots=True)
class Protocol:
    name: str
    development_years: tuple[int, ...]
    weights_dates: tuple[date, ...]
    calibration_dates: tuple[date, ...]
    train_window_seasons: int | None

    @property
    def cutoff(self) -> date:
        return self.calibration_dates[-1]


@dataclass(frozen=True, slots=True)
class BatchPrediction:
    points: Vector
    probabilities: Vector
    intervals: Vector | None = None
    score_forecast: bool = True


def _observed(rows: Sequence[FeatureRow]) -> Vector:
    return np.asarray([(row.game.home_score, row.game.away_score) for row in rows], dtype=np.float64).reshape(-1, 2)


def _protocol(rows: Sequence[FeatureRow], as_of: datetime, name: str, train_window_seasons: int | None) -> Protocol:
    if as_of.utcoffset() is None:
        raise ValueError("A timezone-aware training timestamp is required")
    if train_window_seasons is not None and not 2 <= train_window_seasons <= 8:
        raise ValueError("A rolling-window fit requires two to eight seasons")
    day = as_of.astimezone(NBA_ZONE).date()
    if name == "v40-fixed":
        if not set(range(2019, 2026)) <= {row.game.season_end_year for row in rows}:
            raise ValueError("The fixed protocol requires every NBA season from 2018/19 through 2024/25")
        dates = tuple(sorted({row.game.game_date for row in rows if row.game.season_end_year == FIXED_FUSION_SEASON}))
        if not dates or dates[-1] >= day:
            raise ValueError("The fixed protocol requires the completed 2024/25 regular season")
        development = FIXED_DEVELOPMENT
    elif name == "v40-periodic":
        dates = tuple(sorted({row.game.game_date for row in rows if row.game.game_date < day})[-120:])
        if len(dates) < 120:
            raise ValueError("Periodic fitting requires at least 120 NBA dates for fusion and calibration")
        years = sorted({row.game.season_end_year for row in rows if row.game.game_date < dates[0]})
        development = tuple(year for year in years if sum(
            row.game.season_end_year == year and row.game.game_date < dates[0] for row in rows
        ) >= 950 and all(row.game.game_date < dates[0] for row in rows if row.game.season_end_year == year))[-2:]
        if len(development) != 2:
            raise ValueError("Periodic fitting requires two completed earlier development seasons")
    else:
        raise ValueError(f"Unknown v4 training protocol {name}")
    split = 2 * len(dates) // 3
    if split < 30 or len(dates) - split < 15:
        raise ValueError("Separate fusion and calibration require at least 45 eligible NBA dates")
    return Protocol(name, development, dates[:split], dates[split:], train_window_seasons)


def _train_rows(rows: Sequence[FeatureRow], before: date, window: int | None) -> list[FeatureRow]:
    earlier = [row for row in rows if row.game.game_date < before]
    if window is None:
        return earlier
    years = sorted({row.game.season_end_year for row in earlier})[-window:]
    return [row for row in earlier if row.game.season_end_year in years]


def _on_dates(rows: Sequence[FeatureRow], dates: Sequence[date]) -> list[FeatureRow]:
    dates = set(dates)
    return [row for row in rows if row.game.game_date in dates]


def _fit_models(
    rows: Sequence[FeatureRow], labels: Mapping[str, PossessionLabel], tunings: Mapping[str, int],
    boosting_features: tuple[str, ...],
) -> dict[str, BaseModel]:
    return {name: BaseModel.fit(name, rows, labels, tunings[name], boosting_features) for name in MODEL_NAMES}


def _features() -> tuple[tuple[str, ...], dict[str, set[str]]]:
    from .v40_features import (
        FORM_FEATURES,
        FOUR_FACTORS_FEATURES,
        PACE_FEATURES,
        SCORING_FEATURES,
        STRENGTH_FEATURES,
    )

    groups = {
        "possessions_efficiency": set(PACE_FEATURES),
        "four_factors": set(FOUR_FACTORS_FEATURES),
        "elo": {"elo_diff", "home_elo", "away_elo", "home_sos_elo", "away_sos_elo"},
        "form": {*FORM_FEATURES, *(f"{side}_{term}_last_5" for side in ("home", "away")
                                  for term in ("win_pct", "points_for", "points_against", "point_margin"))},
    }
    rest = ("home_days_since_last_game", "away_days_since_last_game", "home_back_to_back", "away_back_to_back")
    full = tuple(dict.fromkeys((*SCORING_FEATURES, *STRENGTH_FEATURES, *FORM_FEATURES,
                               *PACE_FEATURES, *FOUR_FACTORS_FEATURES, "elo_diff", *rest)))
    # One short and one longer rolling horizon are sufficient alongside the EWMA.
    full = tuple(name for name in full if "_rolling_15_" not in name)
    return full, groups


def _weight_profiles(rows: Sequence[FeatureRow], predictions: Vector,
                     names: tuple[str, ...] = MODEL_NAMES) -> list[dict]:
    seasons = sorted({row.game.season_end_year for row in rows})
    actual = _observed(rows)
    profiles = []
    for season in seasons:
        included = np.asarray([row.game.season_end_year == season for row in rows])
        games = int(included.sum())
        if games >= MIN_CALIBRATION_GAMES:
            profiles.append({"season_end_year": season, "games": games, **{
                strategy: Fusion.fit(strategy, predictions[included], actual[included], names).parameters()
                for strategy in ("shared", "separate")
            }})
    return profiles


def _validate_folds(
    rows: Sequence[FeatureRow], labels: Mapping[str, PossessionLabel], protocol: Protocol,
    boosting_features: tuple[str, ...], ablation_groups: dict[str, set[str]],
) -> tuple[dict[str, int], dict]:
    candidates = {name: {setting: [] for setting in TUNING_GRID[name]} for name in MODEL_NAMES}
    batches = []
    reference = []
    for year in protocol.development_years:
        test = [row for row in rows if row.game.season_end_year == year]
        if not test or max(row.game.game_date for row in test) >= protocol.weights_dates[0]:
            raise ValueError("Development folds must finish before the first fusion date")
        prior = _train_rows(rows, test[0].game.game_date, protocol.train_window_seasons)
        common = [row for row in test if advanced_ready(row)]
        if len(common) < 40:
            raise ValueError(f"Development season {year - 1}/{year} lacks 40 common verified fixtures")
        actual = _observed(common)
        batches.append((prior, common, actual))
        reference.append(np.abs(analytical_possession_forecast(common) - actual))
        for name in MODEL_NAMES:
            for setting in TUNING_GRID[name]:
                model = BaseModel.fit(name, prior, labels, setting, boosting_features)
                candidates[name][setting].append(model.predict(common))
    scores = {
        name: {setting: float(np.concatenate([
            np.abs(prediction - actual) for prediction, (_, _, actual) in zip(predictions, batches, strict=True)
        ]).mean()) for setting, predictions in settings.items()}
        for name, settings in candidates.items()
    }
    selected = {name: min(scores[name], key=scores[name].__getitem__) for name in MODEL_NAMES}
    best_single = min(MODEL_NAMES, key=lambda name: scores[name][selected[name]])
    ablation = []
    for group, removed in ablation_groups.items():
        features = tuple(name for name in boosting_features if name not in removed)
        errors = [np.abs(BaseModel.fit("M4", prior, labels, selected["M4"], features).predict(common) - actual)
                  for prior, common, actual in batches]
        ablation.append({"group": group, "removed_features": sorted(set(boosting_features) & removed),
                         "mean_score_mae": float(np.concatenate(errors).mean()),
                         "delta_from_full_m4": float(np.concatenate(errors).mean()) - scores["M4"][selected["M4"]]})
    common_rows = [row for _, common, _ in batches for row in common]
    score_matrix = np.stack([np.concatenate(candidates[name][selected[name]]) for name in MODEL_NAMES], axis=1)
    return selected, {"tuning_mean_score_mae": scores, "single_winner": best_single, "ablation": ablation,
                      "diagnostic_yearly_weights": _weight_profiles(common_rows, score_matrix),
                      "analytical_m3_mean_score_mae": float(np.concatenate(reference).mean()),
                      "folds": [{"test_season_end_year": year, "common_games": len(common),
                                 "model_fit_games": len(prior),
                                 "model_fit_end": prior[-1].game.game_date.isoformat(),
                                 "test_start": common[0].game.game_date.isoformat(),
                                 "test_end": common[-1].game.game_date.isoformat()}
                                for year, (prior, common, _) in zip(protocol.development_years, batches, strict=True)]}


def _fusion_samples(
    rows: Sequence[FeatureRow], labels: Mapping[str, PossessionLabel], protocol: Protocol,
    tunings: dict[str, int], features: tuple[str, ...],
) -> tuple[list[FeatureRow], Vector, list[dict]]:
    matrices, selected, audit = [], [], []
    blocks = [
        tuple(day.tolist()) for day in np.array_split(np.asarray(protocol.weights_dates, dtype=object), 3)
    ]
    for dates in blocks:
        train = _train_rows(rows, dates[0], protocol.train_window_seasons)
        models = _fit_models(train, labels, tunings, features)
        test = [row for row in _on_dates(rows, dates) if advanced_ready(row)]
        if len(test) < 20:
            raise ValueError("Every fusion fold requires at least 20 fixtures with all four predictors")
        selected.extend(test)
        matrices.append(np.stack([models[name].predict(test) for name in MODEL_NAMES], axis=1))
        audit.append({"fit_end": train[-1].game.game_date.isoformat(), "fit_games": len(train),
                      "oos_from": dates[0].isoformat(), "oos_through": dates[-1].isoformat(), "games": len(test)})
    return selected, np.concatenate(matrices), audit


def _choose_fusion(rows: Sequence[FeatureRow], predictions: Vector, weights_dates: Sequence[date],
                   names: tuple[str, ...] = MODEL_NAMES) -> tuple[dict[str, Fusion], str, dict]:
    split_day = weights_dates[2 * len(weights_dates) // 3]
    first = np.asarray([row.game.game_date < split_day for row in rows])
    actual = _observed(rows)
    if min(int(first.sum()), int((~first).sum())) < 20:
        raise ValueError("Fusion selection requires distinct earlier fit and later score blocks")
    nested = {
        strategy: Fusion.fit(strategy, predictions[first], actual[first], names) for strategy in STRATEGIES
    }
    losses = {name: float(np.abs(weights.combine(predictions[~first]) - actual[~first]).mean())
              for name, weights in nested.items()}
    best_score = min(losses.values())
    winner = next(name for name in STRATEGIES if losses[name] <= best_score + FUSION_TIE_POINTS)
    fusions = {strategy: Fusion.fit(strategy, predictions, actual, names) for strategy in STRATEGIES}
    errors = predictions - actual[:, None, :]
    correlations = {}
    for index, name in enumerate(PAIR_METRICS):
        error = np.stack([score_coordinates(errors[:, model, :])[:, index] for model in range(len(names))], axis=1)
        correlations[name] = [[float(item) if np.isfinite(item) else None for item in row] for row in np.corrcoef(error.T)]
    return fusions, winner, {"strategy": winner, "nested_selection_mean_score_mae": losses,
                            "nested_selection_start": split_day.isoformat(), "selection_games": int((~first).sum()),
                            "weight_fit_games": len(rows),
                            "weights": {strategy: value.parameters() for strategy, value in fusions.items()},
                            "early_weights": {strategy: value.parameters() for strategy, value in nested.items()},
                            "late_weights": {strategy: Fusion.fit(strategy, predictions[~first], actual[~first],
                                                                        names).parameters()
                                             for strategy in STRATEGIES},
                            "diagnostic_yearly_weights": _weight_profiles(rows, predictions, names),
                            "residual_correlation_order": list(names),
                            "residual_correlations": correlations}


def _probability_losses(actual: Vector, probability: Vector) -> dict:
    observed = (actual[:, 0] > actual[:, 1]).astype(float)
    brier = (probability - observed) ** 2
    loss = -observed * np.log(probability) - (1 - observed) * np.log1p(-probability)
    return {"brier_score": float(brier.mean()), "log_loss": float(loss.mean())}


def _calibrate(rows: Sequence[FeatureRow], forecasts: Vector, dates: Sequence[date]) -> tuple[ScoreCalibration, dict]:
    split = dates[2 * len(dates) // 3]
    train = np.asarray([row.game.game_date < split for row in rows])
    if len(rows) < MIN_CALIBRATION_GAMES or min(int(train.sum()), int((~train).sum())) < MIN_CALIBRATION_TAIL:
        raise ValueError("The disjoint calibration block has too few complete forecasts to estimate uncertainty")
    actual = _observed(rows)
    first = ScoreCalibration.fit(forecasts[train], actual[train], "normal")
    methods = PROBABILITY_METHODS if first.sigmoid else PROBABILITY_METHODS[:2]
    margins = forecasts[~train, 0] - forecasts[~train, 1]
    losses = {method: _probability_losses(actual[~train], first.probabilities(margins, method=method))
              for method in methods}
    baseline = losses["normal"]
    plausible = [method for method in methods[1:] if
                 losses[method]["log_loss"] < baseline["log_loss"] - PROBABILITY_LOGLOSS_THRESHOLD
                 and losses[method]["brier_score"] <= baseline["brier_score"] + PROBABILITY_BRIER_TOLERANCE]
    method = min(plausible, key=lambda method: losses[method]["log_loss"]) if plausible else "normal"
    full = ScoreCalibration.fit(forecasts, actual, "normal")
    if method == "sigmoid" and full.sigmoid is None:
        method = "normal"
    fitted = replace(full, method=method)
    return fitted, {"method": method, "games": len(rows), "probability_selection_games": int((~train).sum()),
                    "selection_start": split.isoformat(), "selection_metrics": losses,
                    "margin_residual_std": fitted.margin_sigma,
                    "paired_residual_correlation": fitted.home_away_residual_correlation}


def _calibrate_all(
    rows: Sequence[FeatureRow], models: dict[str, BaseModel], weights: Mapping[str, Fusion],
    dates: Sequence[date], selected_strategy: str, history: Sequence[Game] | None = None,
) -> tuple[dict[str, ScoreCalibration], dict[str, ScoreCalibration], dict]:
    common = [row for row in rows if advanced_ready(row)]
    predictions = member_points(models, common, history)
    matrix = np.stack(list(predictions.values()), axis=1)
    predictions.update({strategy: fusion.combine(matrix) for strategy, fusion in weights.items()})
    fitted, audit = {}, {}
    for name, values in predictions.items():
        fitted[name], audit[name] = _calibrate(common, values, dates)
    live = {name: fitted[name] for name in models} | {"ensemble": fitted[selected_strategy]}
    alternatives = {name: fitted[name] for name in STRATEGIES}
    return live, alternatives, audit


def _batch(points: Vector, calibration: ScoreCalibration, *, method: str | None = None) -> BatchPrediction:
    probability = np.full(len(points), np.nan)
    intervals = np.full((len(points), len(INTERVAL_LEVELS), len(PAIR_METRICS), 2), np.nan)
    available = np.all(np.isfinite(points), axis=1)
    eligible = points[available]
    probability[available] = calibration.probabilities(eligible[:, 0] - eligible[:, 1], method=method)
    intervals[available] = calibration.intervals(eligible)
    return BatchPrediction(points, probability, intervals)


def _metrics(actual: Vector, batch: BatchPrediction, indices: np.ndarray) -> tuple[dict, list[dict]]:
    if not len(indices):
        return {}, []
    outcomes = score_coordinates(actual[indices])
    observed = outcomes[:, 2] > 0
    probabilities = np.clip(batch.probabilities[indices], 1e-6, 1 - 1e-6)
    reliability = reliability_bins(observed, probabilities)
    ece = sum(group["count"] * abs(group["mean_prediction"] - group["observed_rate"])
              for group in reliability if group["count"]) / len(indices)
    metrics = {**_probability_losses(actual[indices], probabilities),
               "accuracy": float(np.mean(observed == (probabilities >= 0.5))),
               "roc_auc": float(roc_auc_score(observed, probabilities)) if np.unique(observed).size == 2 else None,
               "ece": float(ece) if len(indices) >= 100 else None}
    if batch.score_forecast:
        errors = score_coordinates(batch.points[indices]) - outcomes
        mae, rmse, bias = np.abs(errors).mean(0), np.sqrt((errors**2).mean(0)), errors.mean(0)
        metrics.update({f"{measure}_{target}": float(values[index])
                        for measure, values in (("mae", mae), ("rmse", rmse), ("bias", bias))
                        for index, target in enumerate(PAIR_METRICS)})
        metrics.update({"mean_score_mae": float(np.mean(mae[:2])), "mean_score_rmse": float(np.mean(rmse[:2]))})
    if batch.intervals is not None:
        limits = batch.intervals[indices]
        covered = (limits[..., 0] <= outcomes[:, None, :]) & (outcomes[:, None, :] <= limits[..., 1])
        metrics.update({f"coverage_{name}_{level}": float(covered[:, j, i].mean())
                        for j, level in enumerate(INTERVAL_LEVELS) for i, name in enumerate(PAIR_METRICS)})
    return metrics, reliability


def _block_interval(rows: Sequence[FeatureRow], deltas: Vector, indices: np.ndarray) -> dict | None:
    groups: dict[int, list[float]] = {}
    for index in indices:
        week = rows[index].game.game_date.toordinal() // BOOTSTRAP_BLOCK_DAYS
        groups.setdefault(week, []).append(float(deltas[index]))
    if len(groups) < 8:
        return None
    keys = sorted(groups)
    totals = np.asarray([sum(groups[key]) for key in keys])
    counts = np.asarray([len(groups[key]) for key in keys])
    sampled = np.random.default_rng(2027).integers(len(keys), size=(BOOTSTRAP_TRIALS, len(keys)))
    bootstrap = totals[sampled].sum(axis=1) / counts[sampled].sum(axis=1)
    return {"point_difference": float(np.mean(deltas[indices])),
            "confidence_interval_95": np.quantile(bootstrap, [0.025, 0.975]).tolist(), "blocks": len(keys),
            "block_days": BOOTSTRAP_BLOCK_DAYS, "simulations": BOOTSTRAP_TRIALS}


def _cohort(day: date, season: int, trained_on: date) -> str:
    if season == 2026:
        return "retrospective_2025_26"
    if season == 2027 and day <= V32_EXPERIMENT_LAST_DATE:
        return "retrospective_2026_27_seen"
    if day <= trained_on:
        return f"retrospective_{season - 1}_{str(season)[-2:]}"
    return f"replay_after_freeze_{season - 1}_{str(season)[-2:]}"


def _phase(row: FeatureRow) -> str:
    played = ((row.features.get("home_games_played") or 0) + (row.features.get("away_games_played") or 0)) / 2
    return "early" if played < 27 else "middle" if played < 54 else "late"


def _pit_summary(pit: Vector, errors: Vector) -> dict:
    counts = np.histogram(pit, bins=PIT_BINS, range=(0, 1))[0]
    return {
        "games": len(pit),
        "bins": [{"bin": index + 1, "bin_low": index / PIT_BINS, "bin_high": (index + 1) / PIT_BINS,
                  "count": int(count), "share": float(count / len(pit))} for index, count in enumerate(counts)],
        "expected_share": 1 / PIT_BINS,
        "mean_signed_error": float(errors.mean()),
        "coverage_80": float(np.mean((pit >= 0.1) & (pit <= 0.9))),
        "coverage_95": float(np.mean((pit >= 0.025) & (pit <= 0.975))),
        "scope": "Report only. Ensemble total, actual minus predicted. Not used for any selection.",
    }


def _total_calibration(
    calibration: ScoreCalibration, points: Vector, actual: Vector, cohorts: Sequence[str], common: np.ndarray,
) -> dict:
    """Summarize retrospective PIT values for the ensemble total without changing any parameter."""
    if not calibration.supports_market_totals:
        return {}
    predicted, observed = points.sum(axis=1), actual.sum(axis=1)
    labels = np.asarray(cohorts, dtype=object)
    retrospective = np.asarray([label.startswith("retrospective_") for label in cohorts], dtype=bool)
    groups = {label: labels == label for label in sorted(set(cohorts)) if label.startswith("retrospective_")}
    if len(groups) > 1:
        groups["retrospective_all"] = retrospective
    summary = {}
    for label, mask in groups.items():
        selected = np.flatnonzero(mask & common)
        if len(selected):
            pit = calibration.total_pit(predicted[selected], observed[selected])
            summary[label] = _pit_summary(pit, observed[selected] - predicted[selected])
    return summary


def total_calibration_rows(summary: Mapping[str, dict], model_version: str) -> list[dict]:
    return [{"cohort": cohort, "model_version": model_version, "games": values["games"],
             "expected_share": values["expected_share"], "mean_signed_error": values["mean_signed_error"],
             "coverage_80": values["coverage_80"], "coverage_95": values["coverage_95"], **item}
            for cohort, values in summary.items() for item in values["bins"]]


def evaluate_existing(
    model: V40Ensemble, rows: Sequence[FeatureRow], frozen: FrozenV3Model, *,
    alternatives: Mapping[str, Fusion] | None = None,
    calibrations: Mapping[str, ScoreCalibration] | None = None,
    as_of: datetime | None = None, history: Sequence[Game] | None = None,
) -> tuple[list[dict], dict]:
    """Score pinned parameters on later matchups, without updating models or calibration.

    ``history`` holds the finished games M5b replays; an ensemble without M5b does not need it.
    """
    snapshot = as_of or datetime.now(UTC)
    if snapshot.utcoffset() is None:
        raise ValueError("Evaluation requires a timezone-aware timestamp")
    as_of_day = snapshot.astimezone(NBA_ZONE).date()
    tested = sorted((row for row in rows if eligible(row) and model.training_cutoff < row.game.game_date < as_of_day),
                    key=lambda row: (row.game.game_date, row.game.game_id))
    if not tested:
        return [], {"games": 0, "paired_games": 0, "coverage": None, "confidence_intervals": {}, "calibration_curves": {},
                    "total_calibration": {}}
    points = model.member_points(tested, history)
    stack = np.stack(list(points.values()), axis=1)
    points["ensemble"] = model.fusion.combine(stack)
    batches = {name: _batch(prediction, model.calibrations[name]) for name, prediction in points.items()}
    for name, fusion in (alternatives or {}).items():
        batches[f"fusion_{name}"] = _batch(fusion.combine(stack), calibrations[name])
    for method in PROBABILITY_METHODS:
        ensemble = model.calibrations["ensemble"]
        if method != "sigmoid" or ensemble.sigmoid is not None:
            batches[f"ensemble_probability_{method}"] = _batch(points["ensemble"], ensemble, method=method)
    benchmark = frozen.predict_many(tested)
    batches["v3"] = BatchPrediction(
        np.asarray([(row.projected_home_points, row.projected_away_points) for row in benchmark]),
        np.asarray([row.home_win_probability for row in benchmark]),
    )
    batches["elo"] = BatchPrediction(np.full_like(batches["v3"].points, np.nan),
                                     np.asarray([row.elo_home_win_probability for row in tested]), score_forecast=False)
    actual = _observed(tested)
    train_day = model.trained_at_utc.astimezone(NBA_ZONE).date()
    cohorts = [_cohort(row.game.game_date, row.game.season_end_year, train_day) for row in tested]
    common = np.all(np.isfinite(points["ensemble"]), axis=1)
    comparisons, reliability, uncertainty = [], {}, {}
    for cohort in sorted(set(cohorts)):
        mask = np.array([label == cohort for label in cohorts])
        season = tested[np.flatnonzero(mask)[0]].game.season_end_year
        for phase in ("all", "early", "middle", "late"):
            subset = mask if phase == "all" else mask & np.asarray([_phase(row) == phase for row in tested])
            if not np.any(subset):
                continue
            indices = np.flatnonzero(common & subset)
            for variant, batch in batches.items():
                available_count = int((subset & np.isfinite(batch.probabilities)).sum())
                metrics, bins = _metrics(actual, batch, indices)
                comparisons.append({"cohort": cohort, "variant": variant, "season_end_year": season, "phase": phase,
                                    "games": len(indices), "eligible_games": int(subset.sum()), "available_games": available_count,
                                    "coverage": available_count / int(subset.sum()), "common_coverage": len(indices) / int(subset.sum()),
                                    **metrics})
                if phase == "all" and variant in (*model.members, "ensemble", "v3", "elo"):
                    reliability[f"{cohort}|{variant}"] = bins
                if phase == "all" and variant in (*model.members, "v3"):
                    deltas = np.abs(points["ensemble"] - actual).mean(axis=1) - np.abs(batch.points - actual).mean(axis=1)
                    uncertainty[f"{cohort}|ensemble_minus_{variant}"] = _block_interval(tested, deltas, indices)
    return comparisons, {"games": len(tested), "paired_games": int(common.sum()), "coverage": float(common.mean()),
                         "confidence_intervals": uncertainty, "calibration_curves": reliability,
                         "total_calibration": _total_calibration(model.calibrations["ensemble"], points["ensemble"],
                                                                 actual, cohorts, common),
                         "scope": "Retrospective final scores. Prospective results are monitored in the forecast ledger."}


def _sort_rows(rows: Sequence[FeatureRow]) -> list[FeatureRow]:
    if len({row.game.game_id for row in rows}) != len(rows):
        raise ValueError("Duplicate fixture IDs cannot enter ensemble training")
    return sorted((row for row in rows if eligible(row)), key=lambda row: (row.game.game_date, row.game.game_id))


def fit_run(
    rows: Sequence[FeatureRow], labels: Mapping[str, PossessionLabel], frozen_model: FrozenV3Model,
    output_dir: Path, *, as_of: datetime | None = None, provenance: Mapping | None = None,
    train_window_seasons: int | None = None, protocol: str = "v40-fixed",
    progress: Callable[[str], None] | None = None,
    members: Sequence[str] = MODEL_NAMES, history: Sequence[Game] | None = None,
) -> V40Ensemble:
    """Fit M1-M4, select fusion and calibrate before opening the retrospective evaluation cohort.

    With M5b in ``members`` it joins the same fusion and calibration windows. It is not fitted here: its frozen
    parameters come from seasons before the season of each game, and its state from ``history``, the finished games of
    every stage and venue, on earlier dates only.
    """
    timestamp = as_of or datetime.now(UTC)
    names = check_members(members)
    if names[:len(MODEL_NAMES)] != MODEL_NAMES:
        raise ValueError("An ensemble is trained with M1-M4, with or without M5b")
    strength = StrengthMember.packaged() if STRENGTH_MEMBER in names else None
    if strength is not None and history is None:
        raise ValueError("Training with M5b requires the finished games it replays")
    ordered = _sort_rows(rows)
    spec = _protocol(ordered, timestamp, protocol, train_window_seasons)
    prior = [row for row in ordered if row.game.game_date <= spec.cutoff]
    features, groups = _features()
    if progress:
        progress("Comparing the four score models on earlier NBA seasons.")
    tuning, development = _validate_folds(prior, labels, spec, features, groups)
    if progress:
        progress("Creating out-of-sample forecasts for the fusion weights.")
    fusion_rows, fusion_points, fusion_folds = _fusion_samples(prior, labels, spec, tuning, features)
    if strength is not None:
        fusion_points = np.concatenate([fusion_points, strength.predict(fusion_rows, history)[:, None, :]], axis=1)
    fusions, selected, fusion_summary = _choose_fusion(fusion_rows, fusion_points, spec.weights_dates, names)
    model_fit = _train_rows(prior, spec.calibration_dates[0], spec.train_window_seasons)
    models = _fit_models(model_fit, labels, tuning, features)
    if strength is not None:
        models[STRENGTH_MEMBER] = strength
    calibration_rows = _on_dates(prior, spec.calibration_dates)
    if progress:
        progress("Calibrating win probabilities and prediction intervals on separate dates.")
    calibrations, alternatives, calibration_summary = _calibrate_all(calibration_rows, models, fusions,
                                                                    spec.calibration_dates, selected, history)
    summary = calibration_summary[selected]
    m3_count = sum(advanced_ready(row) and has_possession_target(labels.get(row.game.game_id)) for row in model_fit)
    completed_at = as_of or datetime.now(UTC)
    metadata = {
        "trained_at_utc": completed_at.astimezone(UTC).isoformat(),
        "input_as_of_utc": timestamp.astimezone(UTC).isoformat(),
        "elo": asdict(frozen_model.elo_config),
        "protocol": protocol,
        "trial": tuning,
        "training": {"start": model_fit[0].game.game_date.isoformat(), "end": model_fit[-1].game.game_date.isoformat(),
                     "cutoff": spec.cutoff.isoformat(), "observations": len(model_fit),
                     "possession_observations": m3_count, "start_season": model_fit[0].game.season_end_year,
                     "end_season": model_fit[-1].game.season_end_year, "rolling_seasons": spec.train_window_seasons},
        "features": {name: [list(FACT_KEYS)] if name == STRENGTH_MEMBER else [list(term.names) for term in model.terms]
                     for name, model in models.items()},
        "validation": {**summary["selection_metrics"][summary["method"]], "games": summary["probability_selection_games"],
                       "summary_scope": "Held-back tail of the calibration period. Used to select the probability method.",
                       "mean_score_mae": fusion_summary["nested_selection_mean_score_mae"][selected],
                       "score_scope": "Held-back tail of the fusion period. Used to select the weighting strategy."},
        "provenance": dict(provenance or {}),
    }
    if strength is not None:
        windows = {row.game.season_end_year for row in (*fusion_rows, *calibration_rows)}
        metadata["strength"] = {
            "parameters_sha256": strength.sha256,
            "production_fit_seasons": strength.season_fit(max(strength.fits)).audit["fit_seasons"],
            "window_fit_seasons": {str(year): strength.season_fit(year).audit["fit_seasons"] for year in sorted(windows)},
            "same_closed_games_as_the_fit": closed_games_sha256(history) == strength.body["closed_games_sha256"],
        }
    artifact = make_artifact(metadata, models, fusions[selected], calibrations)
    digest = hashlib.sha256(artifact).hexdigest()
    fitted = V40Ensemble.from_bytes(artifact, expected_sha256=digest)
    with _new_directory(Path(output_dir)) as pending:
        (pending / "artifact.json").write_bytes(artifact)
        if progress:
            progress("Evaluating the frozen parameters on later fixtures.")
        comparison, evaluation = evaluate_existing(fitted, ordered, frozen_model, alternatives=fusions,
                                                   calibrations=alternatives, as_of=timestamp, history=history)
        write_csv(pending / "model_comparison.csv", COMPARISON_COLUMNS, comparison)
        write_csv(pending / TOTAL_CALIBRATION_FILE, TOTAL_CALIBRATION_COLUMNS,
                  total_calibration_rows(evaluation["total_calibration"], fitted.model_version))
        _write_json(pending / "summary.json", {
            "model_version": fitted.model_version, "artifact_sha256": digest, "metadata": metadata,
            "development": development, "fusion": {**fusion_summary, "folds": fusion_folds},
            "calibration": {"from": spec.calibration_dates[0].isoformat(), "through": spec.cutoff.isoformat(),
                            "eligible_games": len(calibration_rows), "models": calibration_summary},
            "evaluation": evaluation,
        })
    return fitted
