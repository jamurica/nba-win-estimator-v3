"""Summarize prospective forecasts against effective journal settlements."""

import json
from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from .backtest import _binary_metrics
from .current_data import LEAGUE_ZONE
from .data import Game, _atomic_write
from .forecast_ledger import earliest_forecasts, score_quality, utc_text, write_csv
from .modeling import PREDICTOR_NAMES

ROLLING_WINDOWS = (30, 100, 300)
CALIBRATION_MINIMUM = 100
PROMOTION_MINIMUM = 100
PROMOTION_LIMITS = {
    "log_loss_improvement": 0.001,
    "brier_increase": 0.001,
    "ece_increase": 0.02,
    "point_mae_increase": 0.5,
}
LEARNING_COLUMNS = (
    "model_version", "window", "issued_forecasts", "forecast_fixtures", "settled_forecasts",
    "eligible_finals", "coverage", "accuracy", "brier", "log_loss", "roc_auc", "ece_10",
    "margin_mae", "margin_rmse", "total_mae", "total_rmse", "margin_bias", "total_bias",
    "feature_completeness", "as_of_utc",
)
CALIBRATION_COLUMNS = (
    "model_version", "window", "bin_low", "bin_high", "count", "mean_prediction",
    "observed_rate", "as_of_utc",
)
COMPARISON_COLUMNS = (
    "champion_version", "challenger_version", "model_version", "paired_games", "first_game_date",
    "last_game_date", "log_loss", "brier", "accuracy", "roc_auc", "ece_10", "margin_mae",
    "margin_rmse", "total_mae", "total_rmse", "margin_bias", "total_bias", "as_of_utc",
)


def _moment(value: str) -> datetime:
    moment = datetime.fromisoformat(value)
    if moment.utcoffset() is None:
        raise ValueError("An offset is required on journal timestamps")
    return moment.astimezone(UTC)


def _order(row: dict) -> tuple[datetime, str]:
    return _moment(row["tipoff_utc"]), row["fixture_id"]


def _available(
    forecasts: Iterable[dict], results: Iterable[dict], as_of: datetime
) -> tuple[list[dict], list[dict]]:
    utc_text(as_of)
    issued = [
        row for row in forecasts
        if row.get("forecast_kind", "prospective") == "prospective"
        and _moment(row["generated_at_utc"]) <= as_of
        and _moment(row["generated_at_utc"]) < _moment(row["tipoff_utc"])
    ]
    finals = [
        row for row in results
        if row.get("tipoff_utc") and row.get("result_status") != "conflict"
        and _moment(row["tipoff_utc"]) < _moment(row["observed_at_utc"]) <= as_of
    ]
    return issued, finals


def _paired(forecasts: Iterable[dict], results: Iterable[dict]) -> list[tuple[dict, dict]]:
    return sorted(earliest_forecasts(forecasts, results), key=lambda pair: _order(pair[1]))


def _scores(pairs: list[tuple[dict, dict]]) -> dict:
    predictions, results = zip(*pairs, strict=True)
    score = score_quality(list(predictions), list(results))
    margin_bias = np.mean([
        forecast["projected_margin"] - (result["home_score"] - result["away_score"])
        for forecast, result in pairs
    ])
    total_bias = np.mean([
        forecast["projected_total"] - (result["home_score"] + result["away_score"])
        for forecast, result in pairs
    ])
    return {**score, "margin_bias": float(margin_bias), "total_bias": float(total_bias)}


def _availability_counts(issued: list[dict], finals: list[dict], pairs: list[tuple[dict, dict]]) -> dict:
    n = len(issued)
    return {
        "issued_forecasts": n,
        "forecast_fixtures": len({row["fixture_id"] for row in issued}),
        "settled_forecasts": len(pairs),
        "eligible_finals": len(finals),
        "coverage": len(pairs) / len(finals) if finals else None,
        "feature_completeness": (
            sum(row.get(feature) is not None for row in issued for feature in PREDICTOR_NAMES)
            / (n * len(PREDICTOR_NAMES)) if n else None
        ),
    }


def _summarize(
    model: str, window: str, issued: list[dict], finals: list[dict], pairs: list[tuple[dict, dict]],
    timestamp: str,
) -> tuple[dict, list[dict]]:
    summary = {
        "model_version": model,
        "window": window,
        "as_of_utc": timestamp,
        **_availability_counts(issued, finals, pairs),
    }
    if not pairs:
        return summary, []
    metrics = _scores(pairs)
    bins = metrics.pop("reliability_bins")
    if len(pairs) < CALIBRATION_MINIMUM:
        metrics["ece_10"] = None
        bins = []
    summary.update(metrics)
    return summary, [{
        "model_version": model, "window": window, "as_of_utc": timestamp,
        "bin_low": bucket["bin_lower"], "bin_high": bucket["bin_upper"], **bucket,
    } for bucket in bins]


def learning_readiness(
    forecasts: Iterable[dict], results: Iterable[dict], *, champion_version: str,
    training_cutoff: date | str | None = None, review_after: int = 100, train_after: int = 400,
    as_of: datetime | None = None, history: Iterable[Game] | None = None,
) -> dict:
    """Count eligible distinct champion settlements after the latest training cutoff."""
    if type(review_after) is not int or type(train_after) is not int or not 1 <= review_after <= train_after:
        raise ValueError("Review and training thresholds must be positive integers in ascending order")
    cutoff = date.fromisoformat(training_cutoff) if isinstance(training_cutoff, str) else training_cutoff
    moment = as_of or datetime.now(UTC)
    issued, finals = _available(forecasts, results, moment)
    new = [
        result for prediction, result in _paired(issued, finals)
        if prediction["model_version"] == champion_version
        and (cutoff is None or date.fromisoformat(result["game_date"]) > cutoff)
    ]
    historical = None if history is None else len({
        game.game_id for game in history
        if game.stage == "regular" and not game.neutral_site
        and game.game_date <= moment.astimezone(LEAGUE_ZONE).date()
        and (cutoff is None or game.game_date > cutoff)
    })
    return {
        "champion_version": champion_version,
        "training_cutoff": cutoff.isoformat() if cutoff else None,
        "new_settlements": len(new),
        "new_eligible_history": historical,
        "review_after": review_after,
        "train_after": train_after,
        "review_due": len(new) >= review_after,
        "training_due": len(new) >= train_after,
        "historical_review_due": historical is not None and historical >= review_after,
        "historical_training_due": historical is not None and historical >= train_after,
    }


def compare_prospective_models(
    forecasts: Iterable[dict], results: Iterable[dict], *, champion_version: str,
    challenger_version: str, as_of: datetime, training_cutoff: date | None = None,
    trained_at: datetime | None = None,
) -> dict:
    """Score common chronological fixtures using the same actuals and the stored Elo odds."""
    if champion_version == challenger_version:
        raise ValueError("Champion and challenger must be different versions")
    issued, finals = _available(forecasts, results, as_of)
    selected = defaultdict(dict)
    for prediction, result in _paired(issued, finals):
        if training_cutoff is not None and date.fromisoformat(result["game_date"]) <= training_cutoff:
            continue
        if prediction["model_version"] == challenger_version and trained_at is not None and (
            _moment(prediction["generated_at_utc"]) < trained_at
        ):
            continue
        selected[prediction["model_version"]][prediction["fixture_id"]] = (prediction, result)
    champion, challenger = selected[champion_version], selected[challenger_version]
    keys = sorted(champion.keys() & challenger.keys(), key=lambda key: _order(champion[key][1]))
    if not keys:
        return {"paired_games": 0, "models": {}, "observed_classes": 0}
    pairs = [champion[key] for key in keys]
    models = {
        champion_version: _scores(pairs),
        challenger_version: _scores([challenger[key] for key in keys]),
    }
    actual = np.asarray([result["home_score"] > result["away_score"] for _, result in pairs])
    elo = [prediction.get("p_elo") for prediction, _ in pairs]
    if all(isinstance(probability, (int, float)) and 0 <= probability <= 1 for probability in elo):
        models["elo_baseline"] = _binary_metrics(actual, np.asarray(elo, dtype=np.float64))
    return {
        "paired_games": len(keys),
        "first_game_date": pairs[0][1]["game_date"],
        "last_game_date": pairs[-1][1]["game_date"],
        "observed_classes": len(np.unique(actual)),
        "models": models,
    }


def promotion_evidence(
    forecasts: Iterable[dict], results: Iterable[dict], *, champion_version: str,
    challenger_version: str, as_of: datetime, training_cutoff: date, trained_at: datetime,
) -> dict:
    """Apply prespecified minimum sample and non-inferiority gates on the common sample."""
    comparison = compare_prospective_models(
        forecasts, results, champion_version=champion_version, challenger_version=challenger_version,
        as_of=as_of, training_cutoff=training_cutoff, trained_at=trained_at,
    )
    models = comparison["models"]
    reasons = []
    if comparison["paired_games"] < PROMOTION_MINIMUM:
        reasons.append(f"At least {PROMOTION_MINIMUM} common prospective settlements are required")
    if comparison["observed_classes"] != 2:
        reasons.append("Both outcome classes are required")
    if "elo_baseline" not in models:
        reasons.append("The common sample requires stored Elo probabilities")
    if not reasons:
        champion = models[champion_version]
        candidate = models[challenger_version]
        limits = PROMOTION_LIMITS
        if candidate["log_loss"] > min(
            champion["log_loss"] - limits["log_loss_improvement"], models["elo_baseline"]["log_loss"]
        ):
            reasons.append("Log Loss must beat the champion by 0.001 and match or beat Elo")
        for metric, maximum in (
            ("brier", limits["brier_increase"]), ("ece_10", limits["ece_increase"]),
            ("margin_mae", limits["point_mae_increase"]), ("total_mae", limits["point_mae_increase"]),
        ):
            if candidate[metric] > champion[metric] + maximum:
                reasons.append(f"{metric} worsened by more than {maximum:g}")
    return {
        **comparison, "passed": not reasons, "reasons": reasons, "minimum_games": PROMOTION_MINIMUM,
        "limits": PROMOTION_LIMITS.copy(),
    }


def write_learning_exports(
    output: Path, *, forecasts: Iterable[dict], results: Iterable[dict], as_of: datetime,
    champion_version: str, training_cutoff: date | str | None = None, review_after: int = 100,
    train_after: int = 400, history: Iterable[Game] | None = None,
) -> dict:
    """Write all/rolling model quality, adequate calibration and common-game comparisons."""
    issued, finals = _available(forecasts, results, as_of)
    timestamp = utc_text(as_of)
    per_model_issued = defaultdict(list)
    per_model_pairs = defaultdict(list)
    for forecast in issued:
        per_model_issued[forecast["model_version"]].append(forecast)
    for forecast, result in _paired(issued, finals):
        per_model_pairs[forecast["model_version"]].append((forecast, result))
    rows, bins, comparisons = [], [], []
    for version in sorted({champion_version, *per_model_issued}):
        model_issued = per_model_issued[version]
        pairs = per_model_pairs[version]
        launch = min((_moment(row["generated_at_utc"]) for row in model_issued), default=None)
        opportunities = [row for row in finals if launch is not None and _moment(row["tipoff_utc"]) >= launch]
        summary, calibration = _summarize(version, "all", model_issued, opportunities, pairs, timestamp)
        rows.append(summary)
        bins.extend(calibration)

        # A rolling window spans the earliest and latest selected fixture, ordered by tipoff and ID.
        for size in ROLLING_WINDOWS:
            recent = pairs[-size:]
            if recent:
                first, last = _order(recent[0][1]), _order(recent[-1][1])
                window_finals = [row for row in opportunities if first <= _order(row) <= last]
                window_ids = {row["fixture_id"] for row in window_finals}
                window_issued = [row for row in model_issued if row["fixture_id"] in window_ids]
            else:
                window_finals, window_issued = [], []
            summary, calibration = _summarize(
                version, f"last_{size}", window_issued, window_finals, recent, timestamp
            )
            rows.append(summary)
            bins.extend(calibration)
        if version != champion_version:
            common = compare_prospective_models(
                issued, finals, champion_version=champion_version, challenger_version=version, as_of=as_of,
            )
            models = common.pop("models")
            for label, metrics in models.items():
                comparisons.append({
                    **metrics, **common, "champion_version": champion_version, "challenger_version": version,
                    "model_version": label, "as_of_utc": timestamp,
                    "ece_10": metrics["ece_10"] if common["paired_games"] >= CALIBRATION_MINIMUM else None,
                })

    status = learning_readiness(
        issued, finals, champion_version=champion_version, training_cutoff=training_cutoff,
        review_after=review_after, train_after=train_after, as_of=as_of, history=history,
    )
    status.update({"as_of_utc": timestamp, "calibration_minimum": CALIBRATION_MINIMUM,
                   "model_counts": dict(Counter(row["model_version"] for row in issued))})
    write_csv(output / "learning_monitor.csv", LEARNING_COLUMNS, rows)
    write_csv(output / "learning_calibration.csv", CALIBRATION_COLUMNS, bins)
    write_csv(output / "learning_comparison.csv", COMPARISON_COLUMNS, comparisons)
    _atomic_write(
        output / "learning_status.json", (json.dumps(status, indent=2, sort_keys=True) + "\n").encode()
    )
    return status
