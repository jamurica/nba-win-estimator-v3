"""The app's only access to the data directory: CSV exports, JSON status files and the journal, all read-only.

Nothing here computes a forecast, a metric or a price. Python writes those into the exports; this module finds the
files, reads them and reports when one is missing, unreadable or lacks a column its writer produces. It does not
import Streamlit, so the tests and any later published demo can use it directly.
"""

import csv
import json
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from .. import (
    closing_lines,
    drift_warnings,
    ensemble_gate,
    player_status,
    promised,
    q1_comparison,
    q1_live,
    q1_market,
    rare,
    run_state,
    season_players,
    v40_daily_view,
    v40_live,
    v41_market,
)
from ..daily_forecast import FORECAST_COLUMNS as DAILY_FORECAST_COLUMNS
from ..elo_history import ELO_DAILY_COLUMNS, ELO_GAME_COLUMNS
from ..forecast_ledger import QUALITY_COLUMNS, SCHEMA_VERSION, read_only_connection
from ..journal_views import (
    CONFLICT_COLUMNS,
    CONTROL_COLUMNS,
    JOURNAL_COLUMNS,
    MANUAL_ISSUE_COLUMNS,
    OPERATION_COLUMNS,
    RESULT_VIEW_COLUMNS,
    SCHEDULE_CHANGE_COLUMNS,
    SCHEDULE_CHANGES_FILE,
    SUMMARY_FILE,
)
from ..learning_monitor import CALIBRATION_COLUMNS as LEARNING_CALIBRATION_COLUMNS
from ..learning_monitor import COMPARISON_COLUMNS as LEARNING_COMPARISON_COLUMNS
from ..learning_monitor import LEARNING_COLUMNS
from ..model_registry import (
    PROMOTION_GATE_COLUMNS,
    PROMOTION_GATE_FILE,
    Q1_REGISTRY_COLUMNS,
    REGISTRY_COLUMNS,
)
from .paths import AppPaths

OK, MISSING, UNREADABLE = "ok", "missing", "unreadable"


@dataclass(frozen=True, slots=True)
class Export:
    """One file the pipeline writes, with the columns its writer produces (None when not checked)."""

    key: str
    file: str
    title: str
    columns: tuple[str, ...] | None
    folder: str = "current"  # "current" (data/exports/current) or "holdout" (data/exports/v31/holdout)
    large: bool = False  # Read only through a filtered reader, never whole.


def _exports() -> tuple[Export, ...]:
    return (
        Export("daily_ensemble", v40_daily_view.DAILY_ENSEMBLE_FILE, "Daily ensemble forecasts",
               v40_daily_view.DAILY_ENSEMBLE_COLUMNS),
        Export("slate", v40_live.SLATE_FILE, "Ensemble slate and intervals", v40_live.SLATE_COLUMNS),
        Export("daily_forecasts", "daily_forecasts.csv", "Champion forecasts (v3.1 list)", DAILY_FORECAST_COLUMNS),
        Export("journal", "forecast_journal.csv", "Forecast journal", JOURNAL_COLUMNS),
        Export("journal_summary", SUMMARY_FILE, "Forecast journal, one row per fixture", JOURNAL_COLUMNS),
        Export("results_queue", "results_queue.csv", "Results queue", RESULT_VIEW_COLUMNS),
        Export("schedule_changes", SCHEDULE_CHANGES_FILE, "Dates that games left", SCHEDULE_CHANGE_COLUMNS),
        Export("result_conflicts", "result_conflicts.csv", "Result conflicts", CONFLICT_COLUMNS),
        Export("manual_issues", "manual_result_issues.csv", "Manual result issues", MANUAL_ISSUE_COLUMNS),
        Export("control_status", "control_status.csv", "Control status", CONTROL_COLUMNS),
        Export("q1_control_status", "q1_control_status.csv", "Q1 control status", CONTROL_COLUMNS),
        Export("operation_log", "operation_log.csv", "Operation log", OPERATION_COLUMNS),
        Export("model_registry", "model_registry.csv", "Model registry", REGISTRY_COLUMNS),
        Export("promotion_gate", PROMOTION_GATE_FILE, "Promotion gate", PROMOTION_GATE_COLUMNS),
        Export("ensemble_comparison", v40_live.COMPARISON_FILE, "Model comparison", v40_live.COMPARISON_COLUMNS),
        Export("win_calibration", v40_live.WIN_CALIBRATION_FILE, "Win-probability calibration",
               v40_live.WIN_CALIBRATION_COLUMNS),
        Export("total_calibration", v40_live.TOTAL_CALIBRATION_VIEW, "Ensemble total calibration",
               v40_live.TOTAL_CALIBRATION_COLUMNS),
        Export("learning_monitor", "learning_monitor.csv", "Learning monitor", LEARNING_COLUMNS),
        Export("learning_calibration", "learning_calibration.csv", "Learning calibration",
               LEARNING_CALIBRATION_COLUMNS),
        Export("learning_comparison", "learning_comparison.csv", "Learning comparison", LEARNING_COMPARISON_COLUMNS),
        Export("live_quality", "live_quality.csv", "Live quality", QUALITY_COLUMNS),
        Export("elo_daily", "elo_daily.csv", "Elo ratings by date", ELO_DAILY_COLUMNS, large=True),
        Export("elo_games", "elo_games.csv", "Elo by game", ELO_GAME_COLUMNS, large=True),
        Export("market_fixtures", v41_market.FIXTURES_FILE, "Market lines: fixtures", v41_market.FIXTURE_COLUMNS),
        Export("market_issues", v41_market.ISSUES_FILE, "Market lines: issues", v41_market.ISSUE_COLUMNS),
        Export("market_journal", v41_market.JOURNAL_FILE, "Market journal", v41_market.JOURNAL_COLUMNS),
        Export("market_evaluation", v41_market.EVALUATION_FILE, "Market evaluation", v41_market.EVALUATION_COLUMNS),
        Export("market_calibration", v41_market.CALIBRATION_FILE, "Market calibration",
               v41_market.CALIBRATION_COLUMNS),
        Export("market_ladder", v41_market.LADDER_FILE, "Market ladder", v41_market.LADDER_COLUMNS),
        Export("market_t2", v41_market.T2_FILE, "Market lines: T2 price", v41_market.T2_COLUMNS),
        Export("market_t2_evaluation", v41_market.T2_EVALUATION_FILE, "Market lines: T2 evaluation",
               v41_market.T2_EVALUATION_COLUMNS),
        Export("market_ladder_t2", v41_market.LADDER_T2_FILE, "Market ladder (T2)", v41_market.LADDER_T2_COLUMNS),
        Export("drift_warnings", drift_warnings.DRIFT_FILE, "Drift warnings", drift_warnings.DRIFT_COLUMNS),
        Export("ensemble_gate", ensemble_gate.GATE_FILE, "Ensemble gate", ensemble_gate.GATE_COLUMNS),
        Export("closing_fixtures", closing_lines.FIXTURES_FILE, "Closing lines: fixtures",
               closing_lines.FIXTURE_COLUMNS),
        Export("clv_lines", closing_lines.LINES_FILE, "Closing line value by line", closing_lines.LINE_COLUMNS),
        Export("clv_evaluation", closing_lines.EVALUATION_FILE, "Closing line value evaluation",
               closing_lines.EVALUATION_COLUMNS),
        Export("promised_results", promised.PROMISED_FILE, "Promised against real win rate", promised.PROMISED_COLUMNS),
        Export("q1_forecasts", q1_market.FORECAST_FILE, "Q1 forecasts", q1_market.FORECAST_COLUMNS),
        Export("q1_fixtures", q1_market.FIXTURES_FILE, "Q1 inputs: fixtures", q1_market.FIXTURE_COLUMNS),
        Export("q1_issues", q1_market.ISSUES_FILE, "Q1 inputs: issues", q1_market.ISSUE_COLUMNS),
        Export("q1_journal", q1_market.JOURNAL_FILE, "Q1 journal", q1_market.JOURNAL_COLUMNS),
        Export("q1_point_evaluation", q1_market.POINT_FILE, "Q1 point evaluation", q1_market.POINT_COLUMNS),
        Export("q1_market_evaluation", q1_market.MARKET_FILE, "Q1 market evaluation", q1_market.MARKET_COLUMNS),
        Export("q1_results", q1_market.RESULTS_FILE, "Q1 results", q1_market.RESULT_COLUMNS),
        Export("q1_scenarios", q1_market.SCENARIO_FILE, "Q1 scenarios", q1_market.SCENARIO_COLUMNS),
        Export("q1_ladder", q1_market.LADDER_FILE, "Q1 ladder", q1_market.LADDER_COLUMNS),
        Export("q1_core_players", q1_live.CORE_FILE, "Q1 core players", q1_live.CORE_COLUMNS),
        Export("q1_player_list", q1_live.LIST_FILE, "Q1 players: eight per team and long absences",
               q1_live.LIST_COLUMNS),
        Export("q1_cases", q1_market.CASE_FILE, "Q1 cases of uncertain players", q1_market.CASE_COLUMNS),
        Export("q1_player_statuses", player_status.RECORD_FILE, "Player statuses", player_status.RECORD_COLUMNS),
        Export("q1_player_evaluation", player_status.EVALUATION_FILE, "Player statuses: evaluation",
               player_status.EVALUATION_COLUMNS),
        Export("q1_model_comparison", q1_comparison.COMPARISON_FILE, "Q1 model comparison",
               q1_comparison.COMPARISON_COLUMNS),
        Export("q1_promotion", q1_comparison.PROMOTION_FILE, "Q1 promotion gate", q1_comparison.PROMOTION_COLUMNS),
        Export("q1_model_registry", q1_comparison.REGISTRY_FILE, "Q1 model registry", Q1_REGISTRY_COLUMNS),
        Export("season_players", season_players.PLAYERS_FILE, "Players of the season", season_players.PLAYERS_COLUMNS),
        Export("games_ahead", season_players.AHEAD_FILE, "Next dates with games", season_players.AHEAD_COLUMNS),
        Export("rare_cases", rare.CASES_FILE, "Rare situations: cases", rare.CASES_COLUMNS),
        Export("rare_evaluation", rare.SUMMARY_FILE, "Rare situations: summary", rare.SUMMARY_COLUMNS),
        Export("winner_games", rare.WINNER_FILE, "Winner test: games", rare.WINNER_COLUMNS),
        Export("winner_evaluation", rare.WINNER_SUMMARY_FILE, "Winner test: evaluation", rare.WINNER_SUMMARY_COLUMNS),
        Export("history_quality", "history_quality.csv", "Historical quality (holdout)", QUALITY_COLUMNS,
               folder="holdout"),
        Export("history_forecasts", "history_forecasts.csv", "Historical replay (holdout)", None, folder="holdout"),
    )


EXPORTS: dict[str, Export] = {export.key: export for export in _exports()}


@dataclass(frozen=True, slots=True)
class Table:
    """The rows of one export, blank cells as None, and what the reader found."""

    key: str
    title: str
    path: Path
    state: str
    rows: list[dict] = field(default_factory=list)
    header: tuple[str, ...] = ()
    missing_columns: tuple[str, ...] = ()
    modified: datetime | None = None
    size: int | None = None
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.state == OK

    def column(self, name: str) -> list:
        return [row.get(name) for row in self.rows]


def path_of(paths: AppPaths, key: str) -> Path:
    export = EXPORTS[key]
    return (paths.holdout if export.folder == "holdout" else paths.exports) / export.file


def _modified(path: Path) -> datetime:
    return datetime.fromtimestamp(path.stat().st_mtime, UTC)


def _cell(value: str | None) -> str | None:
    return None if value is None or value == "" else value


def read_csv(path: Path, *, key: str = "", title: str = "", expected: Iterable[str] | None = None,
             rows: bool = True) -> Table:
    """Read one CSV export; ``rows=False`` reads only the header."""
    title = title or path.name
    if not path.is_file():
        return Table(key, title, path, MISSING)
    try:
        stat = path.stat()
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            header = tuple(reader.fieldnames or ())
            records = [{name: _cell(value) for name, value in row.items() if name is not None}
                       for row in reader] if rows else []
    except (OSError, UnicodeDecodeError, csv.Error) as error:
        return Table(key, title, path, UNREADABLE, error=str(error))
    missing = tuple(name for name in expected if name not in header) if expected is not None else ()
    return Table(key, title, path, OK, records, header, missing, datetime.fromtimestamp(stat.st_mtime, UTC),
                 stat.st_size)


def read_table(paths: AppPaths, key: str) -> Table:
    """One registered export. A large export is read through its filtered reader instead."""
    export = EXPORTS[key]
    if export.large:
        raise ValueError(f"{export.file} is read through a filtered reader")
    return read_csv(path_of(paths, key), key=key, title=export.title, expected=export.columns)


def key_values(table: Table) -> dict[str, str]:
    """The item and value pairs of a control status export."""
    return {row["item"]: row.get("value") or "" for row in table.rows if row.get("item")}


def read_json(path: Path) -> dict | None:
    """A JSON status file, or None when it is missing or cannot be read."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def number(value: object) -> float | None:
    """A number from a CSV cell; None when blank or not a number."""
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def operations(paths: AppPaths) -> list[dict]:
    """The launcher's recent operations, newest first, from operations_log.json."""
    log = read_json(paths.export("operations_log.json")) or {}
    entries = log.get("operations")
    return [entry for entry in entries if isinstance(entry, dict)] if isinstance(entries, list) else []


def export_inventory(paths: AppPaths) -> list[dict]:
    """Every registered export with its state, age, size and any column its writer adds that the file lacks."""
    inventory = []
    for key, export in EXPORTS.items():
        table = read_csv(path_of(paths, key), key=key, title=export.title, expected=export.columns, rows=False)
        inventory.append({
            "export": export.title, "file": export.file, "folder": export.folder, "state": table.state,
            "modified_utc": table.modified, "size_bytes": table.size,
            "missing_columns": ", ".join(table.missing_columns), "error": table.error,
        })
    return inventory


def journal_health(path: Path) -> dict:
    """Schema version, table sizes and the latest timestamps of the journal, read without a lock or a write."""
    if not path.is_file():
        return {"state": MISSING, "path": str(path)}
    health: dict = {"state": OK, "path": str(path), "size_bytes": path.stat().st_size,
                    "modified_utc": _modified(path), "expected_schema_version": SCHEMA_VERSION}
    try:
        with closing(read_only_connection(path)) as connection:
            health["schema_version"], = connection.execute("PRAGMA user_version").fetchone()
            names = [name for (name,) in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            health["tables"] = {
                name: connection.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0] for name in names
            }
            for label, table, column in (("latest_update_utc", "updates", "generated_at"),
                                         ("latest_forecast_utc", "forecasts", "generated_at"),
                                         ("latest_result_utc", "results", "observed_at")):
                if table in names:
                    health[label], = connection.execute(f'SELECT MAX("{column}") FROM "{table}"').fetchone()
    except sqlite3.Error as error:
        return {**health, "state": UNREADABLE, "error": str(error)}
    return health


def launcher_running(paths: AppPaths) -> bool:
    """True while a launcher holds its lock file."""
    return run_state.launcher_running(paths.data_dir)


def backups(paths: AppPaths) -> list[dict]:
    """Backup folders, newest first, with the creation time their receipt records when it has one."""
    if not paths.backups.is_dir():
        return []
    rows = []
    for folder in paths.backups.iterdir():
        if not folder.is_dir():
            continue
        receipt = read_json(folder / "receipt.json") or {}
        rows.append({
            "backup": folder.name, "modified_utc": _modified(folder),
            "created_utc": receipt.get("created_at_utc") or receipt.get("completed_at_utc"),
            "receipt": bool(receipt),
        })
    return sorted(rows, key=lambda row: row["modified_utc"], reverse=True)


def _elo_rows(path: Path) -> Iterator[dict]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            yield {name: _cell(value) for name, value in row.items() if name is not None}


def elo_dates(paths: AppPaths) -> tuple[str, str] | None:
    """The first and last NBA date of elo_daily.csv, which is written in date order."""
    path = path_of(paths, "elo_daily")
    try:
        with path.open("rb") as stream:
            stream.readline()
            first = stream.readline().decode("utf-8").split(",", 1)[0]
            stream.seek(max(0, path.stat().st_size - 4096))
            last = [line for line in stream.read().decode("utf-8", "replace").splitlines() if line][-1]
    except (OSError, IndexError):
        return None
    return (first, last.split(",", 1)[0]) if first else None


def elo_ranking(paths: AppPaths, day: str) -> list[dict]:
    """Every team's rating on one NBA date, highest first, with its rank."""
    path = path_of(paths, "elo_daily")
    if not path.is_file():
        return []
    rows = []
    for row in _elo_rows(path):
        date = row.get("game_date") or ""
        if date == day:
            rows.append(row)
        elif date > day:
            break
    rows.sort(key=lambda row: -(number(row.get("elo_after")) or 0.0))
    return [{"rank": index, **row} for index, row in enumerate(rows, start=1)]


def elo_history(paths: AppPaths, teams: Iterable[str], since: str) -> list[dict]:
    """The daily ratings of some teams from one NBA date on."""
    path = path_of(paths, "elo_daily")
    chosen = set(teams)
    if not path.is_file() or not chosen:
        return []
    return [row for row in _elo_rows(path) if (row.get("game_date") or "") >= since and row.get("team_id") in chosen]
