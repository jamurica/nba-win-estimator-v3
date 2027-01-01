"""Publish local views derived from the immutable forecast journal."""

from datetime import datetime
from math import log
from pathlib import Path
from sys import float_info

from .current_data import utc_datetime
from .forecast_ledger import (
    FAIR_ODDS_COLUMNS,
    QUEUE_COLUMNS,
    LedgerSnapshot,
    canonical_json,
    earliest_forecasts,
    fair_odds_fields,
    results_queue,
    write_csv,
)

JOURNAL_COLUMNS = (
    "game_date", "home_team_id", "away_team_id", "p_selected_home", "p_selected_away",
    "projected_home_points", "projected_away_points", "actual_home_score", "actual_away_score",
    "predicted_winner", "actual_winner", "correct_prediction", "projected_margin", "actual_margin",
    "margin_absolute_error", "total_absolute_error", "brier_score", "log_loss", "home_elo",
    "away_elo", "model_version", "generated_at_utc", "result_status", "result_source",
    "forecast_role", "selected_for_metrics", "fixture_id", "forecast_id", "tipoff_utc",
    "source_observed_at_utc", "source_snapshot_sha256", "feature_cutoff_utc",
    "model_parameters_sha256", "p_elo", "p_home_rate", "p_logistic_elo", "p_logistic_full",
    "p_margin_normal", "feature_origin", "pregame_features", "raw_predictors",
    "imputed_predictors", "missing_predictors", "actual_total", "result_id", "projected_total", "source_id",
    *FAIR_ODDS_COLUMNS,  # Appended after every earlier column, so the earlier order stays.
)
# One Champion row per fixture for the local app.
SUMMARY_FILE = "forecast_journal_summary.csv"
RESULT_VIEW_COLUMNS = (*QUEUE_COLUMNS, "actual_home_score", "actual_away_score", "result_source",
                       # Appended last: exports before v5.2.0 and v5.2.1 do not have them.
                       "status_first_seen_utc", "report_opens_utc")
# When each game left a date it was planned for. The Summary page needs it for the first tipoff of a night.
SCHEDULE_CHANGES_FILE = "schedule_changes.csv"
SCHEDULE_CHANGE_COLUMNS = ("fixture_id", "game_date", "left_first_seen_utc")
CONFLICT_COLUMNS = (
    "conflict_id", "fixture_id", "game_date", "home_team_id", "away_team_id",
    "api_home_score", "api_away_score", "manual_home_score", "manual_away_score",
)
MANUAL_ISSUE_COLUMNS = ("fixture_id", "fixture_key", "message")
CONTROL_COLUMNS = ("item", "value")
OPERATION_COLUMNS = (
    "completed_at_utc", "operation", "status", "message", "api_attempts", "cache_hits",
    "rate_limited", "elapsed_seconds",
)


def _belongs(row: dict, result: dict) -> bool:
    """A result without a valid tipoff grades nothing: nobody can say whether the forecast came before it."""
    return bool(result["tipoff_utc"]) and all(
        row[field] == result[field] for field in ("fixture_id", "game_date", "home_team_id", "away_team_id")) and (
        utc_datetime(row["generated_at_utc"]) < min(utc_datetime(row["tipoff_utc"]), utc_datetime(result["tipoff_utc"]))
    )


def _metrics(row: dict, result: dict) -> dict:
    home = result["home_score"]
    away = result["away_score"]
    actual_home_win = int(home > away)
    home_probability = row["p_selected_home"]
    actual_probability = home_probability if actual_home_win else 1 - home_probability
    return {
        "actual_home_score": home,
        "actual_away_score": away,
        "actual_winner": row["home_team_id"] if actual_home_win else row["away_team_id"],
        "correct_prediction": int((home_probability >= 0.5) == bool(actual_home_win)),
        "actual_margin": home - away,
        "actual_total": home + away,
        "margin_absolute_error": abs(row["projected_margin"] - (home - away)),
        "total_absolute_error": abs(row["projected_total"] - (home + away)),
        "brier_score": (home_probability - actual_home_win) ** 2,
        "log_loss": -log(min(1 - float_info.epsilon, max(float_info.epsilon, actual_probability))),
        "result_status": result["result_status"],
        "result_source": result["result_source"],
        "result_id": result["result_id"],
    }


def journal_rows(snapshot: LedgerSnapshot, now: datetime) -> list[dict]:
    selected = {row["forecast_id"] for row, _ in earliest_forecasts(snapshot.forecasts, snapshot.results)}
    states = {row["fixture_id"]: row for row in snapshot.fixtures}
    outcomes = {row["fixture_id"]: row for row in snapshot.results}
    conflicts = {row["fixture_id"] for row in snapshot.conflicts}
    records = []
    for row in reversed(snapshot.forecasts):
        identifier = row["fixture_id"]
        fixture = states.get(identifier, {})
        result = outcomes.get(identifier)
        if identifier in conflicts:
            status = "conflict"
        elif fixture and any(row[key] != fixture[key] for key in ("game_date", "home_team_id", "away_team_id")):
            status = "fixture_revised"
        elif fixture.get("fixture_state") in {"postponed", "canceled", "abandoned", "in_progress", "delayed", "suspended"}:
            status = fixture["fixture_state"]
        elif result is not None and not result["tipoff_utc"]:
            status = "fixture_revised"
        else:
            status = "scheduled" if utc_datetime(row["tipoff_utc"]) >= now else "awaiting_result"
        features = row.get("pregame_features")
        raw = row.get("raw_predictors") or {name: row.get(name) for name in (
            "elo_diff", "form_margin_diff", "rest_diff", "prior_scoring_total",
        )}
        record = {
            **row,
            **fair_odds_fields(row),
            "forecast_role": row.get("forecast_role", "champion"),
            "source_id": row.get("source_id", "balldontlie-nba-v1-games") if identifier.startswith("bdl:") else None,
            "predicted_winner": row["home_team_id"] if row["p_selected_home"] >= 0.5 else row["away_team_id"],
            "result_status": status,
            "selected_for_metrics": int(row["forecast_id"] in selected),
            "feature_origin": "issued_full" if features is not None else "issued_v31_partial",
            "pregame_features": canonical_json(features) if features is not None else None,
            "raw_predictors": canonical_json(raw),
            "imputed_predictors": canonical_json(row["imputed_predictors"]) if "imputed_predictors" in row else None,
            "missing_predictors": ", ".join(row["missing_predictors"]) if "missing_predictors" in row else None,
        }
        if result is not None and _belongs(row, result):
            record.update(_metrics(row, result))
        records.append(record)
    return records


def _summary_priority(row: dict) -> int:
    if row.get("actual_home_score") is not None and row.get("actual_away_score") is not None:
        return 0
    return 2 if row.get("result_status") == "fixture_revised" else 1


def journal_summary(records: list[dict]) -> list[dict]:
    """One Champion forecast per fixture.

    A settled forecast comes first, then one whose fixture was not revised, then the earliest issued, then the
    lowest forecast ID. The rows are ordered by NBA date, newest first, then by fixture ID.
    """
    chosen: dict[str, dict] = {}
    champions = (row for row in records if row.get("fixture_id") and row.get("forecast_role") in ("champion", None))
    for row in sorted(champions, key=lambda row: (
        _summary_priority(row), utc_datetime(row["generated_at_utc"]), row["forecast_id"],
    )):
        chosen.setdefault(row["fixture_id"], row)
    by_fixture = sorted(chosen.values(), key=lambda row: row["fixture_id"])
    return sorted(by_fixture, key=lambda row: row["game_date"], reverse=True)


def write_journal_views(
    output: Path, snapshot: LedgerSnapshot, now: datetime, manual_issues: list[dict],
) -> dict:
    records = journal_rows(snapshot, now)
    input_queue = results_queue(snapshot, now=now)
    by_id = {row["fixture_id"]: row for row in snapshot.fixtures}
    # Keep an exact fixture key even when a score was already typed and later settled.
    recent = input_queue + [{
        **by_id.get(row["fixture_id"], row),
        "can_report": False,
        "result_status": row["result_status"],
        "result_source": row["result_source"],
        "actual_home_score": row["home_score"],
        "actual_away_score": row["away_score"],
    } for row in snapshot.results]
    write_csv(output / "forecast_journal.csv", JOURNAL_COLUMNS, records)
    write_csv(output / SUMMARY_FILE, JOURNAL_COLUMNS, journal_summary(records))
    write_csv(output / "results_queue.csv", RESULT_VIEW_COLUMNS, [
        {**row, "status_first_seen_utc": snapshot.status_first_seen.get(row["fixture_id"])} for row in recent])
    write_csv(output / SCHEDULE_CHANGES_FILE, SCHEDULE_CHANGE_COLUMNS, [
        dict(zip(SCHEDULE_CHANGE_COLUMNS, (*key, seen), strict=True)) for key, seen in sorted(snapshot.dates_left.items())])
    write_csv(output / "result_conflicts.csv", CONFLICT_COLUMNS, snapshot.conflicts)
    write_csv(output / "manual_result_issues.csv", MANUAL_ISSUE_COLUMNS, manual_issues)
    return {
        "issued_forecasts": len(records),
        "settled_forecasts": sum(row["selected_for_metrics"] for row in records),
        "manual_issues": len(manual_issues),
        "conflicts": len(snapshot.conflicts),
    }
