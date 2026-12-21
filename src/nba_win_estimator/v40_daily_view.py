"""Project issued forecasts into one Excel row per fixture."""

import argparse
import csv
from collections import defaultdict
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

from .current_data import utc_datetime
from .forecast_ledger import (
    FAIR_ODDS_NOTE,
    LedgerSnapshot,
    fair_odds_fields,
    read_snapshot,
    write_csv,
)
from .v41_market import MARKET_COLUMNS, daily_market_fields

SLATE_FILE = "ensemble_forecasts.csv"
DAILY_ENSEMBLE_FILE = "daily_ensemble_forecasts.csv"
COMPONENTS = ("M1", "M2", "M3", "M4")
VARIANTS = (*COMPONENTS, "ensemble")
BASE_MODELS = ("Champion", *COMPONENTS)
WARSAW = ZoneInfo("Europe/Warsaw")
METRICS = {
    "home": "projected_home_points",
    "away": "projected_away_points",
    "margin": "projected_margin",
    "total": "projected_total",
    "home_win": "p_selected_home",
    "version": "model_version",
}
DAILY_ENSEMBLE_COLUMNS = (
    "row_type", "game_date", "tipoff_pl", "away_team_id", "home_team_id", "state",
    *(f"ensemble_{metric}" for metric in METRICS),
    *(f"{model.lower()}_{metric}" for model in BASE_MODELS for metric in METRICS),
    "box_scores_through", "box_scores_read_pl", "schedule_read_pl", "issued_pl", "fusion",
    "margin_weights", "total_weights", "fixture_id", "message",
    *MARKET_COLUMNS,  # v4.1 market signal columns stay after every v4.0 column.
    # Fair odds stay after every v4.1 column; the workbooks select their columns by name.
    *(f"{model}_fair_odds_{side}" for model in ("ensemble", "champion") for side in ("home", "away")),
    "fair_odds_note",
)


def _poland(timestamp: str | None) -> str:
    if not timestamp:
        return ""
    return utc_datetime(timestamp).astimezone(WARSAW).replace(tzinfo=None).isoformat(timespec="seconds")


def _issue_order(row: dict) -> tuple:
    return utc_datetime(row["generated_at_utc"]), row["forecast_id"]


def _identity(row: dict) -> tuple:
    return row["game_date"], row["home_team_id"], row["away_team_id"], utc_datetime(row["tipoff_utc"])


def _eligible(row: dict) -> bool:
    if row.get("row_type") != "forecast" or row.get("forecast_kind", "prospective") != "prospective":
        return False
    return _issue_order(row)[0] < utc_datetime(row["tipoff_utc"])


def _bundle_key(row: dict) -> tuple:
    variant = row["variant"]
    parent = row.get("ensemble_model_version") or row["model_version"].removesuffix(f"-{variant.lower()}")
    return _issue_order(row)[0], parent, row.get("input_sha256")


def _matched_components(rows: list[dict], champion: dict, *, current: bool) -> dict:
    """Keep the freshest coherent candidate bundle and its exact recorded matchup."""
    stamp = _issue_order(champion)[0]
    identity = _identity(champion)
    candidates = [
        row for row in rows
        if row.get("variant") in VARIANTS and _identity(row) == identity
        and (current or _issue_order(row)[0] == stamp)
    ]
    if not candidates:
        return {}
    latest = _bundle_key(max(candidates, key=_issue_order))
    return {row["variant"]: row for row in sorted(candidates, key=_issue_order) if _bundle_key(row) == latest}


def _weights(ensemble: dict, components: dict, kind: str) -> str:
    weights = ensemble.get("ensemble_weights", {}).get(kind) or {
        model: components.get(model, {}).get(f"{kind}_weight") for model in COMPONENTS
    }
    if not all(weights.get(model) not in ("", None) for model in COMPONENTS):
        return ""
    return ", ".join(f"{model} {float(weights[model]):.1%}" for model in COMPONENTS)


def _fixture_row(champion: dict, components: dict, *, current: bool) -> dict:
    ensemble = components.get("ensemble", {})
    recent = max(components.values(), key=_issue_order, default=champion)
    state = ("Issued" if ensemble else "Fallback") if current else "Issued history"
    output = {
        "row_type": "game", "state": state, "tipoff_pl": _poland(champion["tipoff_utc"]),
        "issued_pl": _poland(recent["generated_at_utc"]), "schedule_read_pl": _poland(recent.get("source_observed_at_utc")),
        "box_scores_through": recent.get("advanced_through_nba_date"),
        "box_scores_read_pl": _poland(recent.get("advanced_observed_at_utc")), "fusion": ensemble.get("strategy"),
        "margin_weights": _weights(ensemble, components, "margin") if ensemble else "",
        "total_weights": _weights(ensemble, components, "total") if ensemble else "",
        "message": champion.get("message", "") if current else "Saved pregame forecasts",
        **{field: champion[field] for field in ("fixture_id", "game_date", "away_team_id", "home_team_id")},
    }
    for model, row in {"Champion": champion, **components}.items():
        output.update({f"{model.lower()}_{metric}": row.get(field) for metric, field in METRICS.items()})
    for model, row in (("ensemble", ensemble), ("champion", champion)):
        odds = fair_odds_fields(row)
        output.update({f"{model}_fair_odds_{side}": odds[f"fair_odds_{side}"] for side in ("home", "away")})
    if any(output[f"{model}_fair_odds_home"] is not None for model in ("ensemble", "champion")):
        output["fair_odds_note"] = FAIR_ODDS_NOTE
    return output


def _fixtures(rows: Iterable[dict], *, current: bool) -> dict:
    buckets = defaultdict(list)
    for row in rows:
        if _eligible(row):
            buckets[row["fixture_id"]].append(row)
    fixtures = {}
    for fixture_id, issued in buckets.items():
        if current:
            primary = (row for row in issued if row.get("variant") == "Champion")
        else:
            primary = (row for row in issued if row.get("forecast_role", "champion") == "champion")
        champion = max(primary, key=_issue_order, default=None)
        if champion is not None:
            components = _matched_components(issued, champion, current=current)
            fixtures[fixture_id] = _fixture_row(champion, components, current=current)
    return fixtures


def _read_csv(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def write_daily_ensemble_view(output: Path, snapshot: LedgerSnapshot) -> None:
    """Use the updater's selected slate rows and retain earlier issued fixture bundles."""
    rows = _read_csv(output / SLATE_FILE)
    status = next((row for row in rows if row["row_type"] == "status"), {})
    fixtures = _fixtures(snapshot.forecasts, current=False)
    if status.get("state", "").lower() in {"ready", "fallback"}:
        fixtures.update(_fixtures(rows, current=True))
    for fixture_id, market in daily_market_fields(snapshot).items():
        if fixture_id in fixtures:
            fixtures[fixture_id].update(market)
    records = sorted(fixtures.values(), key=lambda row: (row["game_date"], row["tipoff_pl"], row["fixture_id"]))
    if status.get("game_date"):
        records.insert(0, {
            "row_type": "status", "game_date": status["game_date"], "state": status["state"],
            "message": status["message"], "box_scores_through": status["advanced_through_nba_date"],
        })
    write_csv(output / DAILY_ENSEMBLE_FILE, DAILY_ENSEMBLE_COLUMNS, records)


def mark_daily_ensemble_stale(output: Path, day: date, message: str) -> None:
    """Keep the saved projection rows accessible even if the journal cannot be opened."""
    path = output / DAILY_ENSEMBLE_FILE
    records = [
        {**row, "state": "Issued history"} for row in _read_csv(path) if row["row_type"] == "game"
    ]
    write_csv(path, DAILY_ENSEMBLE_COLUMNS, [
        {"row_type": "status", "game_date": day.isoformat(), "state": "Stale", "message": message},
        *records,
    ])


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exports", type=Path, default=Path("data/exports/current"))
    args = parser.parse_args(argv)
    write_daily_ensemble_view(args.exports, read_snapshot(args.exports / "forecast_ledger.sqlite3"))


if __name__ == "__main__":
    main()
