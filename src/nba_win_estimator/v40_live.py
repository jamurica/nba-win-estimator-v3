"""Issue v4 shadow forecasts and export comparisons from the existing forecast journal."""

import csv
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from .backtest import _binary_metrics, _point_metrics
from .current_data import SUPPORTED_SEASON, GameObservation, utc_datetime
from .data import Game
from .features import FeatureRow, Fixture
from .forecast_ledger import (
    FAIR_ODDS_COLUMNS,
    LedgerSnapshot,
    earliest_forecasts,
    fair_odds_fields,
    fingerprint,
    forecast_envelope,
    score_quality,
    write_csv,
)
from .freshness import FreshnessIndex, assess, warning
from .members import BASE_MEMBERS, STRENGTH_MEMBER, StrengthError, forecast_members
from .modeling import predictor_values
from .v40_daily_view import COMPONENTS, SLATE_FILE, mark_daily_ensemble_stale

if TYPE_CHECKING:
    from .v40_data import AdvancedData
    from .v40_model import V40Ensemble, V40Forecast

INTERVAL_TARGETS = ("home_points", "away_points", "margin", "total")
INTERVAL_LEVELS = (80, 95)
INTERVAL_COLUMNS = tuple(
    f"{target}_{level}_{bound}" for target in INTERVAL_TARGETS
    for level in INTERVAL_LEVELS for bound in ("low", "high")
)
SLATE_COLUMNS = (
    "row_type", "game_date", "fixture_id", "matchup", "home_team_id", "away_team_id", "tipoff_utc",
    "variant", "state", "message", "model_version", "generated_at_utc", "source_observed_at_utc",
    "advanced_through_nba_date", "advanced_observed_at_utc", "strategy", "margin_weight", "total_weight",
    "p_selected_home", "p_selected_away", "projected_home_points", "projected_away_points",
    "projected_margin", "projected_total", *INTERVAL_COLUMNS, "forecast_id",
    *FAIR_ODDS_COLUMNS,  # Appended after every earlier column, so the earlier order stays.
)
COMPARISON_COLUMNS = (
    "cohort", "variant", "model_version", "season_end_year", "phase", "games", "eligible_games", "available_games",
    "coverage", "common_coverage", "stale_games",
    "mae_home_points", "rmse_home_points", "mae_away_points", "rmse_away_points", "mean_score_mae",
    "mean_score_rmse", "mae_margin", "rmse_margin", "mae_total", "rmse_total", "accuracy", "brier_score", "log_loss",
    "roc_auc", "ece", *(f"bias_{target}" for target in INTERVAL_TARGETS),
    *(f"coverage_{target}_{level}" for target in INTERVAL_TARGETS for level in INTERVAL_LEVELS),
)
COMPARISON_FILE = "ensemble_comparison.csv"
WIN_CALIBRATION_FILE = "win_probability_calibration.csv"
WIN_CALIBRATION_COLUMNS = (
    "cohort", "phase", "variant", "model_version", "probability", "row_type", "games", "brier_score", "log_loss",
    "ece", "mean_probability", "home_win_rate", "bin_low", "bin_high", "count", "mean_prediction", "observed_rate",
)
RELIABILITY_MINIMUM = 100  # Reliability bins and ECE need at least 100 games, as in the learning exports.
TOTAL_CALIBRATION_COLUMNS = (
    "cohort", "model_version", "games", "bin", "bin_low", "bin_high", "count", "share", "expected_share",
    "mean_signed_error", "coverage_80", "coverage_95",
)
TOTAL_CALIBRATION_VIEW = "ensemble_total_calibration.csv"


@dataclass(slots=True)
class EnsembleSlate:
    # ``candidate`` is the Active ensemble (the name predates the gate protocol). ``gate`` is the gate-protocol
    # Candidate, journaled apart and never priced, never a Q1 base and never the main ensemble.
    candidate: "V40Ensemble | None" = None
    message: str = ""
    advanced_date: date | None = None
    source_observed: str = ""
    source_references: list[dict] = field(default_factory=list)
    forecasts: dict[str, tuple[FeatureRow[Fixture], "V40Forecast"]] = field(default_factory=dict)
    freshness: dict = field(default_factory=dict)
    prepared: "AdvancedData | None" = None  # Verified team box scores, reused for the Q1 labels of this update.
    gate: "V40Ensemble | None" = None
    gate_roles: object = None
    gate_message: str = ""
    gate_forecasts: dict[str, tuple[FeatureRow[Fixture], "V40Forecast"]] = field(default_factory=dict)

    @property
    def variants(self) -> tuple[str, ...]:
        """The forecast rows of the Active ensemble: its own members, then the ensemble."""
        return (*(self.candidate.members if self.candidate is not None else BASE_MEMBERS), "ensemble")

    def metadata(self) -> dict:
        return {
            "advanced_through_nba_date": self.advanced_date.isoformat() if self.advanced_date else "",
            "advanced_observed_at_utc": self.source_observed,
            **self.freshness,
        }

    @property
    def stale_warning(self) -> str:
        return warning(self.freshness, self.advanced_date.isoformat() if self.advanced_date else "")


def open_ensemble(data_dir: Path, day: date, *, online: bool) -> EnsembleSlate:
    """Check optional inputs before the short-lived NBA schedule verification."""
    from .model_registry import active_ensemble, gate_candidate

    slate = EnsembleSlate()
    moment = datetime.now(UTC)
    try:
        slate.gate, slate.gate_roles = gate_candidate(data_dir, day, as_of=moment)
    except (OSError, ValueError):
        slate.gate, slate.gate_message = None, "The ensemble Candidate could not be verified; it is not journaled."
    try:
        slate.candidate = active_ensemble(data_dir, day, as_of=moment)
    except (OSError, ValueError):
        slate.message = "The registered ensemble artifact could not be verified."
    else:
        if slate.candidate is None:
            slate.message = "No verified ensemble candidate is registered for this NBA date."
        elif online:
            from .v40_data import download_releases

            try:
                download_releases(data_dir, [SUPPORTED_SEASON], refresh=True)
            except (OSError, ValueError):
                slate.message = "The team box-score release could not be refreshed. Showing the scores-only fallback."
    return slate


def predict_slate(
    slate: EnsembleSlate, data_dir: Path, history: list[Game], upcoming: list[GameObservation], day: date,
) -> None:
    from .v40_data import load_advanced
    from .v40_features import build_fixture_rows

    model = slate.candidate
    if not upcoming:
        return
    if model is None:
        if slate.gate is not None:
            slate.gate_message = "There is no verified Active ensemble, so the Candidate is not journaled in this update."
        return
    history = [game for game in history if game.game_date < day]
    advanced = None
    try:
        prepared = load_advanced(data_dir, history)
        slate.advanced_date = prepared.latest_game_date
        slate.source_references = [
            {"season_end_year": season, "asset_kind": kind, "sha256": asset["sha256"],
             "extracted_at_utc": asset["extracted_at_utc"]}
            for season, manifest in sorted(prepared.summary["snapshots"].items())
            for kind, asset in sorted(manifest["assets"].items())
        ]
        observed = [utc_datetime(item["extracted_at_utc"]) for item in slate.source_references]
        latest = max(observed, default=None)
        if latest and latest > datetime.now(UTC):
            raise ValueError("An advanced-stats snapshot is dated after the forecast cutoff")
        latest_season = max((item["season_end_year"] for item in slate.source_references), default=None)
        slate.source_observed = max((
            item["extracted_at_utc"] for item in slate.source_references if item["season_end_year"] == latest_season
        ), default="")
        if not slate.message:
            advanced = prepared.games
        slate.freshness = assess(history, prepared.games, day)
        slate.prepared = prepared
    except (OSError, ValueError):
        slate.message = "Verified team box scores are unavailable. Showing the scores-only fallback."
        slate.prepared = None
        slate.advanced_date = None
        slate.source_observed = ""
        slate.source_references = []
        slate.freshness = {}

    try:
        rows = build_fixture_rows(history, [item.fixture for item in upcoming], advanced, model.elo_config)
        predictions = model.predict_many(rows, history)
        slate.forecasts = {row.game.game_id: (row, value) for row, value in zip(rows, predictions, strict=True)}
    except StrengthError as error:
        # Never a four-member forecast under a five-member version: the Champion stays, as without an ensemble.
        slate.message = f"{error} No ensemble forecast was issued. Showing the scores-only fallback."
    except (OSError, ValueError):
        slate.message = "The ensemble prediction could not be verified. Showing the scores-only fallback."
    gate = slate.gate
    if gate is not None and (advanced is None or not slate.forecasts):
        cause = "The team box scores are not available" if advanced is None else "The Active ensemble has no forecast"
        slate.gate_message = f"{cause}, so the Candidate is not journaled in this update."
    elif gate is not None:
        # The Candidate sees the same history, schedule and box scores as the Active, in the same update.
        try:
            rows = build_fixture_rows(history, [item.fixture for item in upcoming], advanced, gate.elo_config)
            slate.gate_forecasts = {row.game.game_id: (row, value)
                                    for row, value in zip(rows, gate.predict_many(rows, history), strict=True)}
        except StrengthError as error:
            slate.gate_forecasts, slate.gate_message = {}, f"{error} The Candidate is not journaled in this update."
        except (OSError, ValueError):
            slate.gate_forecasts, slate.gate_message = {}, "The Candidate prediction failed; it is not journaled."


def issue_shadow_rows(
    slate: EnsembleSlate, upcoming: list[GameObservation], *, issued_at: datetime, input_hash: str,
) -> list[dict]:
    model = slate.candidate
    if model is None:
        return []
    source_hash = fingerprint({"scores": input_hash, "team_boxscores": slate.source_references,
                               "advanced_used": not bool(slate.message), "feature_contract": "v40"})
    forecasts = []
    for item in upcoming:
        bundle = slate.forecasts.get(item.fixture.game_id)
        if bundle is None or item.tipoff_utc <= issued_at:
            continue
        row, value = bundle
        legacy_inputs = predictor_values(row)
        for variant, prediction in value.predictions.items():
            version = model.model_version if variant == "ensemble" else f"{model.model_version}-{variant.lower()}"
            if variant not in slate.variants:
                raise ValueError("Unknown ensemble component in live forecast")
            role = "challenger" if variant == "ensemble" else "component"
            raw = prediction.raw_predictors
            imputed = prediction.imputed_predictors
            forecasts.append({
                **forecast_envelope(item, role=role, version=version, parameters_sha256=model.parameters_sha256,
                                    input_sha256=source_hash, issued_at=issued_at),
                **legacy_inputs, "ensemble_model_version": model.model_version, "variant": variant,
                "home_elo": row.features["home_elo"], "away_elo": row.features["away_elo"],
                "p_elo": row.elo_home_win_probability, "pregame_features": row.features,
                "raw_predictors": raw, "imputed_predictors": imputed,
                "missing_predictors": [name for name, result in raw.items() if result is None],
                "model_input_values": {**raw, **imputed},
                "p_selected_home": prediction.home_win_probability, "p_selected_away": prediction.away_win_probability,
                **fair_odds_fields({"p_selected_home": prediction.home_win_probability,
                                    "p_selected_away": prediction.away_win_probability}),
                "projected_home_points": prediction.projected_home_points,
                "projected_away_points": prediction.projected_away_points,
                "projected_margin": prediction.projected_margin, "projected_total": prediction.projected_total,
                "prediction_intervals": prediction.intervals, "ensemble_weights": value.weights,
                "strategy": value.strategy, "advanced_source_references": slate.source_references,
                **slate.metadata(),
            })
    return forecasts


def issue_candidate_rows(
    slate: EnsembleSlate, upcoming: list[GameObservation], *, issued_at: datetime, input_hash: str,
) -> list[dict]:
    """One journal row per fixture for the gate-protocol Candidate, only where the Active also predicted the game.

    The check is on the Active's prediction, not on its issued row; the gate pairs only games where both versions
    have a journaled forecast, so a Candidate row without an Active row is never scored.

    The rows carry ``forecast_role`` and ``variant`` "candidate": the journal keeps them out of every view.
    """
    from .forecast_ledger import CANDIDATE_ROLE

    model = slate.gate
    if model is None or not slate.gate_forecasts:
        return []
    source_hash = fingerprint({"scores": input_hash, "team_boxscores": slate.source_references,
                               "advanced_used": True, "feature_contract": "v40"})
    rows = []
    for item in upcoming:
        bundle, active = slate.gate_forecasts.get(item.fixture.game_id), slate.forecasts.get(item.fixture.game_id)
        if bundle is None or active is None or item.tipoff_utc <= issued_at:
            continue
        row, value = bundle
        prediction, strength = value.predictions.get("ensemble"), value.predictions.get(STRENGTH_MEMBER)
        if prediction is None:  # A game no ensemble forecasts, such as one at a neutral site. The others keep their rows.
            continue
        rows.append({
            **forecast_envelope(item, role=CANDIDATE_ROLE, version=model.model_version,
                                parameters_sha256=model.parameters_sha256, input_sha256=source_hash,
                                issued_at=issued_at),
            "variant": CANDIDATE_ROLE, "candidate_model_version": model.model_version,
            "active_model_version": slate.candidate.model_version if slate.candidate else None,
            "p_elo": row.elo_home_win_probability,
            "p_selected_home": prediction.home_win_probability, "p_selected_away": prediction.away_win_probability,
            "projected_home_points": prediction.projected_home_points,
            "projected_away_points": prediction.projected_away_points,
            "projected_margin": prediction.projected_margin, "projected_total": prediction.projected_total,
            "prediction_intervals": prediction.intervals, "strategy": value.strategy,
            "advanced_source_references": slate.source_references, **slate.metadata(),
            # M5b alone, for a description after the verdict. Nothing reads or exports it.
            **({"member_forecasts": {STRENGTH_MEMBER: {
                "p_selected_home": strength.home_win_probability,
                "projected_home_points": strength.projected_home_points,
                "projected_away_points": strength.projected_away_points,
                "projected_margin": strength.projected_margin, "projected_total": strength.projected_total,
                "raw_predictors": strength.raw_predictors,
            }}} if strength is not None else {}),
        })
    return rows


def _view_row(forecast: dict) -> dict:
    row = {**forecast, **fair_odds_fields(forecast)}
    for target, levels in forecast.get("prediction_intervals", {}).items():
        for level, (lower, upper) in levels.items():
            row.update({f"{target}_{level}_low": lower, f"{target}_{level}_high": upper})
    if forecast.get("variant") in COMPONENTS:
        for kind in ("margin", "total"):
            row[f"{kind}_weight"] = forecast["ensemble_weights"][kind][forecast["variant"]]
    return row


def write_slate_view(
    output: Path, day: date, *, slate: EnsembleSlate, state: str, message: str,
    champion_rows: list[dict], shadows: list[dict], journal: LedgerSnapshot | None,
) -> None:
    """Use stored issuance times, including when a repeated update deduplicated a row."""
    ids = {row["forecast_id"] for row in shadows}
    stored = {(row["fixture_id"], row.get("variant")): row for row in journal.forecasts
              if row["forecast_id"] in ids} if journal else {}
    values = []
    for primary in champion_rows:
        fixture_id = primary["fixture_id"]
        identity = {key: primary[key] for key in (
            "game_date", "fixture_id", "matchup", "home_team_id", "away_team_id", "tipoff_utc",
        )}
        bundle = slate.forecasts.get(fixture_id)
        unavailable = bundle[1].unavailable if bundle else {}
        has_ensemble = (fixture_id, "ensemble") in stored
        values.append({**primary, **fair_odds_fields(primary), "variant": "Champion",
                       "state": "Production" if has_ensemble else "Fallback",
                       "message": "" if has_ensemble else slate.message or unavailable.get("ensemble", "Ensemble unavailable")})
        for variant in slate.variants:
            issued = stored.get((fixture_id, variant))
            if issued:
                values.append({**_view_row(issued), "state": "Shadow"})
            else:
                values.append({**identity, **slate.metadata(), "row_type": "availability", "variant": variant,
                               "state": "Unavailable", "message": unavailable.get(variant) or slate.message or "Unavailable"})
    write_csv(output / SLATE_FILE, SLATE_COLUMNS, [{
        "row_type": "status", "game_date": day.isoformat(), "state": state, "message": message,
        "model_version": slate.candidate.model_version if slate.candidate else "", **slate.metadata(),
    }, *values])


def mark_slate_stale(output: Path, day: date) -> None:
    message = "The NBA update failed. See Control Panel."
    write_slate_view(output, day, slate=EnsembleSlate(), state="Stale", message=message,
                     champion_rows=[], shadows=[], journal=None)
    mark_daily_ensemble_stale(output, day, message)


def _paired_comparison(pairs: list[tuple[dict, dict]]) -> dict:
    forecasts, actuals = zip(*pairs, strict=True)
    base = score_quality(list(forecasts), list(actuals))
    metrics = {"accuracy": base["accuracy"], "log_loss": base["log_loss"], "brier_score": base["brier"],
               "roc_auc": base["roc_auc"], "ece": base["ece_10"] if len(pairs) >= 100 else None}
    observed = {
        "home_points": np.array([row["home_score"] for row in actuals]),
        "away_points": np.array([row["away_score"] for row in actuals]),
    }
    observed["margin"] = observed["home_points"] - observed["away_points"]
    observed["total"] = observed["home_points"] + observed["away_points"]
    for target, truth in observed.items():
        estimates = np.array([row[f"projected_{target}"] for row in forecasts])
        scores = _point_metrics(truth, estimates)
        for metric in ("mae", "rmse"):
            metrics[f"{metric}_{target}"] = scores[metric]
        metrics[f"bias_{target}"] = float(np.mean(estimates - truth))
        for level in INTERVAL_LEVELS:
            bounds = [row.get("prediction_intervals", {}).get(target, {}).get(str(level)) for row in forecasts]
            if all(item is not None for item in bounds):
                low, high = np.asarray(bounds).T
                metrics[f"coverage_{target}_{level}"] = float(np.mean((low <= truth) & (truth <= high)))
    metrics["mean_score_mae"] = (metrics["mae_home_points"] + metrics["mae_away_points"]) / 2
    metrics["mean_score_rmse"] = (metrics["rmse_home_points"] + metrics["rmse_away_points"]) / 2
    return metrics


def _calibration_rows(label: dict, probabilities: list[float], outcomes: list[bool]) -> list[dict]:
    """Brier, log loss, mean P and home win rate; ECE and ten reliability bins from 100 games."""
    probability = np.asarray(probabilities, dtype=np.float64)
    observed = np.asarray(outcomes, dtype=bool)
    score = _binary_metrics(observed, probability)
    enough = len(probability) >= RELIABILITY_MINIMUM
    label = {**label, "probability": "issued", "games": len(probability)}
    rows = [{**label, "row_type": "summary", "brier_score": score["brier"], "log_loss": score["log_loss"],
             "ece": score["ece_10"] if enough else None, "mean_probability": float(probability.mean()),
             "home_win_rate": float(observed.mean())}]
    if enough:
        rows.extend({**label, "row_type": "reliability", "bin_low": bucket["bin_lower"], "bin_high": bucket["bin_upper"],
                     "count": bucket["count"], "mean_prediction": bucket["mean_prediction"],
                     "observed_rate": bucket["observed_rate"]} for bucket in score["reliability_bins"])
    return rows


def write_comparison_view(output: Path, snapshot: LedgerSnapshot, *, champion: str, research: Path) -> None:
    """Display versioned prospective scores on a common sample and separate retrospective results.

    A game counts as stale when any compared forecast was built on stale team box scores. Stale games leave the
    common sample, are counted beside it and are scored in their own cohort.

    The win-probability calibration of the issued probabilities uses the same prospective cohorts: never the
    retrospective research rows, and stale games always apart from the common sample.
    """
    freshness = FreshnessIndex(snapshot)
    rows, calibration = [], []
    for artifact in sorted(research.glob("*.csv")) if research.is_dir() else ():
        with artifact.open(encoding="utf-8", newline="") as stream:
            rows.extend(csv.DictReader(stream))
    finals = [row for row in snapshot.results if row.get("stage") == "regular" and not row.get("neutral_site")]
    pairs = earliest_forecasts(snapshot.forecasts, finals)
    by_version: dict[str, dict] = {}
    for row, result in pairs:
        by_version.setdefault(row["model_version"], {})[row["fixture_id"]] = (row, result)
    ensembles = {row["ensemble_model_version"] for row in snapshot.forecasts if "ensemble_model_version" in row}
    primary = by_version.get(champion, {})
    for version in sorted(ensembles):
        first = min(utc_datetime(row["generated_at_utc"]) for row in snapshot.forecasts
                    if row.get("ensemble_model_version") == version)
        opportunities = {row["fixture_id"] for row in finals if row.get("tipoff_utc") and utc_datetime(row["tipoff_utc"]) >= first}
        variants = {"Champion": (champion, primary)}
        members = forecast_members(next((row for row in snapshot.forecasts if row.get("variant") == "ensemble"
                                         and row.get("ensemble_model_version") == version), None))
        for variant in (*members, "ensemble"):
            model_id = version if variant == "ensemble" else f"{version}-{variant.lower()}"
            variants[variant] = (model_id, by_version.get(model_id, {}))
        common = opportunities.intersection(*(paired for _, paired in variants.values()))
        eligible = len(opportunities)
        stale = {key for key in common if any(freshness.is_stale(paired[key][0]) for _, paired in variants.values())}
        common -= stale
        cohort = {"cohort": "Prospective common games", "phase": version, "games": len(common),
                  "eligible_games": eligible, "common_coverage": len(common) / eligible if eligible else None,
                  "stale_games": len(stale)}
        for variant, (model_id, paired) in variants.items():
            selected = [paired[key] for key in sorted(common)]
            available = len(opportunities.intersection(paired))
            rows.append({**cohort, "variant": variant, "model_version": model_id,
                         "available_games": available, "coverage": available / eligible if eligible else None,
                         **(_paired_comparison(selected) if selected else {})})
        elo_pairs = [primary[key] for key in sorted(common)]
        if elo_pairs and all(row.get("p_elo") is not None for row, _ in elo_pairs):
            outcomes = np.array([result["home_score"] > result["away_score"] for _, result in elo_pairs])
            score = _binary_metrics(outcomes, np.array([row["p_elo"] for row, _ in elo_pairs]))
            rows.append({**cohort, "variant": "Elo", "model_version": "E0", "available_games": len(elo_pairs),
                         "coverage": len(elo_pairs) / eligible, "accuracy": score["accuracy"],
                         "brier_score": score["brier"], "log_loss": score["log_loss"], "roc_auc": score["roc_auc"],
                         "ece": score["ece_10"] if len(elo_pairs) >= 100 else None})
        for name, keys in (("Prospective common games", sorted(common)), ("Prospective stale games", sorted(stale))):
            if not keys:
                continue
            for variant, (model_id, paired) in variants.items():
                chosen = [paired[key] for key in keys]
                calibration.extend(_calibration_rows(
                    {"cohort": name, "phase": version, "variant": variant, "model_version": model_id},
                    [row["p_selected_home"] for row, _ in chosen],
                    [result["home_score"] > result["away_score"] for _, result in chosen]))
            baseline = [primary[key] for key in keys]
            if all(row.get("p_elo") is not None for row, _ in baseline):
                calibration.extend(_calibration_rows(
                    {"cohort": name, "phase": version, "variant": "Elo", "model_version": "E0"},
                    [row["p_elo"] for row, _ in baseline],
                    [result["home_score"] > result["away_score"] for _, result in baseline]))
        if stale:
            rows.extend({"cohort": "Prospective stale games", "phase": version, "games": len(stale),
                         "eligible_games": eligible, "common_coverage": len(stale) / eligible, "stale_games": len(stale),
                         "variant": variant, "model_version": model_id,
                         **_paired_comparison([paired[key] for key in sorted(stale)])}
                        for variant, (model_id, paired) in variants.items())
    write_csv(output / COMPARISON_FILE, COMPARISON_COLUMNS, rows)
    write_csv(output / WIN_CALIBRATION_FILE, WIN_CALIBRATION_COLUMNS, calibration)


def write_total_calibration_view(output: Path, research: Path) -> None:
    """Collect the report-only retrospective PIT summaries of every registered ensemble version."""
    rows = []
    for artifact in sorted(research.glob("*.csv")) if research.is_dir() else ():
        with artifact.open(encoding="utf-8", newline="") as stream:
            rows.extend(csv.DictReader(stream))
    write_csv(output / TOTAL_CALIBRATION_VIEW, TOTAL_CALIBRATION_COLUMNS, rows)
