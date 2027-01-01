"""Store issued forecasts and final-score observations in separate append-only tables."""

import csv
import hashlib
import io
import json
import sqlite3
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import numpy as np

from .backtest import _binary_metrics, _point_metrics
from .current_data import (
    CALENDARS,
    DAY,
    INACTIVE_STATES,
    LEAGUE_ZONE,
    MAX_SCORE,
    NEUTRAL_GAMES,
    GameObservation,
    _stage,
    utc_datetime,
    valid_tipoff,
)
from .data import Game, write_export

QUALITY_COLUMNS = (
    "cohort", "season_end_year", "model_version", "games", "covered_games", "log_loss", "brier",
    "accuracy", "ece_10", "margin_mae", "margin_rmse", "total_mae", "total_rmse",
    "mean_home_probability", "actual_home_rate", "as_of_utc",
)
SCHEMA_VERSION = 5
JOURNAL_SCHEMA = 1  # First version with schedule observations and conflict decisions.
MARKET_SCHEMA = 2  # First version with manual market lines and their signals.
Q1_SCHEMA = 3  # First version with first-quarter forecasts, inputs, signals and results.
Q1_MODEL_SCHEMA = 4  # First version with forecasts of standalone Q1 models (the Q1 Challenger).
CLOSING_SCHEMA = 5  # First version with manual closing lines.
CLOSING_MARKETS = ("total", "q1_total", "q1_home", "q1_away")
Q1_MODEL_VARIANTS = ("ridge",)
MANUAL_MIN_AGE = timedelta(hours=3)
UNFINISHED_MIN_AGE = timedelta(hours=6)  # The provider still lists the game as scheduled or in progress.
MANUAL_MAX_SCORE = 250
FIXTURE_KEYS = ("fixture_id", "game_date", "home_team_id", "away_team_id", "tipoff_utc")
_OUTCOME_KEYS = FIXTURE_KEYS[:-1]
QUEUE_COLUMNS = (
    *FIXTURE_KEYS, "fixture_key", "fixture_state", "result_status", "can_report",
    "source_observed_at_utc", "snapshot_sha256", "conflict_id",
)

API_RESULT = "balldontlie"
MANUAL_RESULT = "manual"
_UNFINISHED = INACTIVE_STATES | {"in_progress", "delayed", "suspended"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS updates (
    generated_at TEXT PRIMARY KEY,
    provenance TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS forecasts (
    forecast_id TEXT PRIMARY KEY,
    fixture_id TEXT NOT NULL,
    model_version TEXT NOT NULL,
    generated_at TEXT NOT NULL,
    tipoff TEXT NOT NULL,
    payload TEXT NOT NULL,
    CHECK (generated_at < tipoff)
);
CREATE INDEX IF NOT EXISTS forecasts_fixture ON forecasts (fixture_id, generated_at);
CREATE TABLE IF NOT EXISTS results (
    result_id TEXT PRIMARY KEY,
    fixture_id TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS results_fixture ON results (fixture_id, observed_at);
"""

_JOURNAL_SCHEMA = """
CREATE TABLE fixture_observations (
    observation_id TEXT PRIMARY KEY,
    fixture_id TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX fixture_observations_latest ON fixture_observations (fixture_id, observed_at);
CREATE TABLE result_resolutions (
    conflict_id TEXT PRIMARY KEY,
    result_id TEXT NOT NULL REFERENCES results(result_id),
    decided_at TEXT NOT NULL,
    reason TEXT NOT NULL CHECK (length(trim(reason)) > 0)
);
"""

_MARKET_SCHEMA = """
CREATE TABLE market_lines (
    line_id TEXT PRIMARY KEY,
    fixture_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    recorded_at TEXT NOT NULL,
    payload TEXT NOT NULL,
    UNIQUE (fixture_id, revision)
);
CREATE INDEX market_lines_fixture ON market_lines (fixture_id, recorded_at);
CREATE TABLE market_signals (
    signal_id TEXT PRIMARY KEY,
    line_id TEXT NOT NULL UNIQUE REFERENCES market_lines(line_id),
    computed_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
"""

_Q1_SCHEMA = """
CREATE TABLE q1_forecasts (
    forecast_id TEXT PRIMARY KEY,
    fixture_id TEXT NOT NULL,
    variant TEXT NOT NULL CHECK (variant IN ('b0', 'b0_offsets')),
    model_version TEXT NOT NULL,
    generated_at TEXT NOT NULL,
    tipoff TEXT NOT NULL,
    payload TEXT NOT NULL,
    CHECK (generated_at < tipoff)
);
CREATE INDEX q1_forecasts_fixture ON q1_forecasts (fixture_id, generated_at);
CREATE TABLE q1_inputs (
    input_id TEXT PRIMARY KEY,
    fixture_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    recorded_at TEXT NOT NULL,
    payload TEXT NOT NULL,
    UNIQUE (fixture_id, revision)
);
CREATE INDEX q1_inputs_fixture ON q1_inputs (fixture_id, recorded_at);
CREATE TABLE q1_signals (
    signal_id TEXT PRIMARY KEY,
    input_id TEXT NOT NULL UNIQUE REFERENCES q1_inputs(input_id),
    computed_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE q1_results (
    q1_result_id TEXT PRIMARY KEY,
    fixture_id TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('balldontlie', 'espn')),
    observed_at TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX q1_results_fixture ON q1_results (fixture_id, recorded_at);
CREATE TABLE q1_result_resolutions (
    conflict_id TEXT PRIMARY KEY,
    q1_result_id TEXT NOT NULL REFERENCES q1_results(q1_result_id),
    decided_at TEXT NOT NULL,
    reason TEXT NOT NULL CHECK (length(trim(reason)) > 0)
);
"""

# Forecasts of standalone Q1 models, such as the Ridge Challenger, which do not scale a full-game forecast.
_Q1_MODEL_SCHEMA = """
CREATE TABLE q1_model_forecasts (
    forecast_id TEXT PRIMARY KEY,
    fixture_id TEXT NOT NULL,
    variant TEXT NOT NULL CHECK (variant IN ('ridge')),
    model_version TEXT NOT NULL,
    generated_at TEXT NOT NULL,
    tipoff TEXT NOT NULL,
    payload TEXT NOT NULL,
    CHECK (generated_at < tipoff)
);
CREATE INDEX q1_model_forecasts_fixture ON q1_model_forecasts (fixture_id, generated_at);
"""

# Manual closing lines: the last pregame line of each market, recorded at or after tipoff. Corrections add revisions.
_CLOSING_SCHEMA = """
CREATE TABLE closing_lines (
    closing_id TEXT PRIMARY KEY,
    fixture_id TEXT NOT NULL,
    market TEXT NOT NULL CHECK (market IN ('total', 'q1_total', 'q1_home', 'q1_away')),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    recorded_at TEXT NOT NULL,
    tipoff TEXT NOT NULL,
    payload TEXT NOT NULL,
    UNIQUE (fixture_id, market, revision),
    CHECK (recorded_at >= tipoff)
);
CREATE INDEX closing_lines_fixture ON closing_lines (fixture_id, market, recorded_at);
"""

# Statuses typed per player, and whether he appeared. These two tables are created, after a backup, when the first
# status is stored. The version stays 5: earlier code of version 5 accepts tables it does not know.
_STATUS_SCHEMA = """
CREATE TABLE player_statuses (
    status_id TEXT PRIMARY KEY,
    fixture_id TEXT NOT NULL,
    player TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX player_statuses_fixture ON player_statuses (fixture_id, recorded_at);
CREATE TABLE player_appearances (
    appearance_id TEXT PRIMARY KEY,
    fixture_id TEXT NOT NULL,
    player TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX player_appearances_fixture ON player_appearances (fixture_id, recorded_at);
"""

_JOURNAL_TABLES = frozenset({"updates", "forecasts", "results", "fixture_observations", "result_resolutions"})
_MARKET_TABLES = frozenset({"market_lines", "market_signals"})
_Q1_TABLES = frozenset({"q1_forecasts", "q1_inputs", "q1_signals", "q1_results", "q1_result_resolutions"})
_Q1_MODEL_TABLES = frozenset({"q1_model_forecasts"})
_CLOSING_TABLES = frozenset({"closing_lines"})
_STATUS_TABLES = frozenset({"player_statuses", "player_appearances"})
_ALL_TABLES = _JOURNAL_TABLES | _MARKET_TABLES | _Q1_TABLES | _Q1_MODEL_TABLES | _CLOSING_TABLES
Q1_SOURCES = ("balldontlie", "espn")
_V31_COLUMNS = {
    "updates": ("generated_at", "provenance"),
    "forecasts": ("forecast_id", "fixture_id", "model_version", "generated_at", "tipoff", "payload"),
    "results": ("result_id", "fixture_id", "observed_at", "payload"),
}


CANDIDATE_ROLE = "candidate"  # forecast_role of an ensemble Candidate (docs/ENSEMBLE_GATE_PROTOCOL.md)


@dataclass(frozen=True, slots=True)
class LedgerSnapshot:
    """Current journal views with original forecasts and uncontested results."""

    forecasts: list[dict]
    results: list[dict]
    fixtures: list[dict]
    conflicts: list[dict]
    market_lines: list[dict] = field(default_factory=list)
    market_signals: list[dict] = field(default_factory=list)
    q1_forecasts: list[dict] = field(default_factory=list)
    q1_inputs: list[dict] = field(default_factory=list)
    q1_signals: list[dict] = field(default_factory=list)
    q1_results: list[dict] = field(default_factory=list)
    q1_resolutions: list[dict] = field(default_factory=list)
    q1_model_forecasts: list[dict] = field(default_factory=list)
    closing_lines: list[dict] = field(default_factory=list)
    # Rows of an ensemble Candidate under the gate protocol. They are never in ``forecasts``, so no view, price,
    # Q1 base or evaluation can read them; only the ensemble gate does.
    candidate_forecasts: list[dict] = field(default_factory=list)
    status_first_seen: dict[str, str] = field(default_factory=dict)  # By fixture, see _status_first_seen.
    dates_left: dict[tuple[str, str], str] = field(default_factory=dict)  # By fixture and date, see _dates_left.
    player_statuses: list[dict] = field(default_factory=list)  # Typed before (or, marked late, after) tipoff.
    player_appearances: list[dict] = field(default_factory=list)  # From the player box scores of finished games.


@dataclass(frozen=True, slots=True)
class Settlement:
    snapshot: LedgerSnapshot
    games: list[Game]
    manual_issues: list[dict]


def canonical_json(value: dict) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def fingerprint(value: dict) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def utc_text(moment: datetime) -> str:
    if moment.utcoffset() is None:
        raise ValueError("A timezone offset is required")
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


def forecast_envelope(
    observation: GameObservation, *, role: str, version: str, parameters_sha256: str,
    input_sha256: str, issued_at: datetime,
) -> dict:
    """Use the same schedule identity and issuance fields for every prospective model."""
    fixture = observation.fixture
    if observation.tipoff_utc is None or not observation.observed_at <= issued_at < observation.tipoff_utc:
        raise ValueError("Forecast requires an observed schedule with a future tipoff")
    timestamp = utc_text(issued_at)
    revision = {
        "fixture_id": fixture.game_id,
        "game_date": fixture.game_date.isoformat(),
        "home_team_id": fixture.home_team_id,
        "away_team_id": fixture.away_team_id,
        "tipoff_utc": utc_text(observation.tipoff_utc),
    }
    identity = {
        "schedule_revision_sha256": fingerprint(revision),
        "model_parameters_sha256": parameters_sha256,
        "input_sha256": input_sha256,
        "model_version": version,
        "forecast_role": role,
    }
    return {
        "row_type": "forecast", "update_state": "ready", **revision, **identity,
        "forecast_id": fingerprint(identity), "forecast_kind": "prospective",
        "matchup": f"{fixture.game_date} {fixture.away_team_id} @ {fixture.home_team_id} [{fixture.game_id}]",
        "season_end_year": fixture.season_end_year,
        "source_observed_at_utc": utc_text(observation.observed_at),
        "source_id": "balldontlie-nba-v1-games",
        "source_snapshot_sha256": observation.snapshot_sha256,
        "feature_cutoff_utc": timestamp, "generated_at_utc": timestamp,
    }


FAIR_ODDS_COLUMNS = ("fair_odds_home", "fair_odds_away", "fair_odds_note")
FAIR_ODDS_NOTE = (
    "Fair odds = 1 / P of the issued win probability, with no bookmaker margin and no recalibration. "
    "A model assessment, not a betting price."
)


def _probability(value: object) -> float | None:
    """A probability from a journal payload or an exported CSV cell; None when missing or invalid."""
    if isinstance(value, bool) or value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if 0 < number <= 1 else None


def fair_odds(probability: object) -> float | None:
    """Decimal odds 1 / P of a probability in (0, 1]; None for a missing or invalid value."""
    number = _probability(probability)
    return None if number is None else 1 / number


def fair_odds_fields(row: Mapping) -> dict:
    """Fair odds of the issued home and away probabilities of one forecast row."""
    home = _probability(row.get("p_selected_home"))
    away = row.get("p_selected_away")
    if away in (None, "") and home is not None:
        away = 1 - home
    values = {"fair_odds_home": fair_odds(home), "fair_odds_away": fair_odds(away)}
    return {**values, "fair_odds_note": FAIR_ODDS_NOTE if any(values.values()) else None}


def write_csv(path: Path, columns: tuple[str, ...], rows: Iterable[dict]) -> None:
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    write_export(path, buffer.getvalue().encode("utf-8"))


def _read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", timeout=30, uri=True)


def read_only_connection(path: Path) -> sqlite3.Connection:
    """A connection that cannot write, create or migrate the journal; readers outside this module use it."""
    if not path.is_file():
        raise FileNotFoundError(path)
    return _read_only(path)


def _sqlite_backup(source: Path, destination: Path, *, label: str = "pre_v32",
                   tables: Iterable[str] = tuple(_V31_COLUMNS)) -> Path:
    destination.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    backup_path = destination / f"{source.stem}_{label}_{stamp}.sqlite3"
    backup_path.touch(exist_ok=False)
    with closing(_read_only(source)) as original, closing(sqlite3.connect(backup_path)) as backup:
        original.backup(backup)
        if backup.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise ValueError("The forecast journal backup failed its integrity check")
        for table in sorted(tables):
            query = f"SELECT COUNT(*) FROM {table}"
            if original.execute(query).fetchone() != backup.execute(query).fetchone():
                raise ValueError("The forecast journal backup has different row counts")
    return backup_path


def _create(connection: sqlite3.Connection, schema: str, tables: Iterable[str]) -> None:
    for sql in schema.split(";"):
        if sql.strip():
            connection.execute(sql)
    for table in sorted(tables):
        for action in ("UPDATE", "DELETE"):
            connection.execute(
                f"CREATE TRIGGER {table}_no_{action.lower()} BEFORE {action} ON {table} "
                f"BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END"
            )


def _create_tables(connection: sqlite3.Connection) -> None:
    _create(connection, _SCHEMA + _JOURNAL_SCHEMA + _MARKET_SCHEMA + _Q1_SCHEMA + _Q1_MODEL_SCHEMA + _CLOSING_SCHEMA,
            _ALL_TABLES)
    connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def migrate_ledger(ledger: Path, *, backup_dir: Path | None = None) -> Path | None:
    """Upgrade in one SQLite transaction, with a coherent backup of any earlier database.

    Each step only adds tables. Version 1 gains the market tables, version 2 the first-quarter tables, version 3
    the standalone Q1 model forecasts and version 4 the closing lines. Older code refuses a newer journal, so a
    downgrade restores the ``pre_v41``, ``pre_v42``, ``pre_q1v1`` or ``pre_clv`` backup written here. Reading a
    journal never migrates it.
    """
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(ledger, timeout=30)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        version, = connection.execute("PRAGMA user_version").fetchone()
        names = {name for (name,) in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )}
        steps = {
            Q1_MODEL_SCHEMA: ("pre_clv", _JOURNAL_TABLES | _MARKET_TABLES | _Q1_TABLES | _Q1_MODEL_TABLES,
                              _CLOSING_SCHEMA, _CLOSING_TABLES),
            Q1_SCHEMA: ("pre_q1v1", _JOURNAL_TABLES | _MARKET_TABLES | _Q1_TABLES, _Q1_MODEL_SCHEMA + _CLOSING_SCHEMA,
                        _Q1_MODEL_TABLES | _CLOSING_TABLES),
            MARKET_SCHEMA: ("pre_v42", _JOURNAL_TABLES | _MARKET_TABLES,
                            _Q1_SCHEMA + _Q1_MODEL_SCHEMA + _CLOSING_SCHEMA,
                            _Q1_TABLES | _Q1_MODEL_TABLES | _CLOSING_TABLES),
            JOURNAL_SCHEMA: ("pre_v41", _JOURNAL_TABLES,
                             _MARKET_SCHEMA + _Q1_SCHEMA + _Q1_MODEL_SCHEMA + _CLOSING_SCHEMA,
                             _MARKET_TABLES | _Q1_TABLES | _Q1_MODEL_TABLES | _CLOSING_TABLES),
        }
        if version == SCHEMA_VERSION:
            if not _ALL_TABLES <= names:
                raise ValueError("The forecast journal schema is incomplete")
            return None
        if version in steps:
            label, present, schema, added = steps[version]
            if not present <= names or names & added:
                raise ValueError("The forecast journal schema is incomplete")
            backup = _sqlite_backup(ledger, backup_dir or ledger.parent / "backups", label=label, tables=present)
            _create(connection, schema, added)
            connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            return backup
        if version != 0 or (names and set(_V31_COLUMNS) != names):
            raise ValueError("The existing database does not have a supported forecast journal schema")
        backup = None
        if names:
            for table, columns in _V31_COLUMNS.items():
                actual = tuple(row[1] for row in connection.execute(f"PRAGMA table_info({table})"))
                if actual != columns:
                    raise ValueError("The existing v3.1 forecast journal has unexpected columns")
            # The reserved write lock keeps the source stable while the backup connection reads it.
            backup = _sqlite_backup(ledger, backup_dir or ledger.parent / "backups")
        _create_tables(connection)
    return backup


def score_quality(predictions: list[dict], results: list[dict]) -> dict:
    """Score paired observations already checked for fixture and outcome integrity."""
    probability = np.array([row["p_selected_home"] for row in predictions])
    home = np.array([row["home_score"] for row in results])
    away = np.array([row["away_score"] for row in results])
    win = home > away
    margin = _point_metrics(home - away, np.array([row["projected_margin"] for row in predictions]))
    total = _point_metrics(home + away, np.array([row["projected_total"] for row in predictions]))
    return {
        **_binary_metrics(win, probability),
        "margin_mae": margin["mae"],
        "margin_rmse": margin["rmse"],
        "total_mae": total["mae"],
        "total_rmse": total["rmse"],
        "mean_home_probability": float(probability.mean()),
        "actual_home_rate": float(win.mean()),
    }


def fixture_key(identity: Mapping) -> str:
    """Fingerprint the exact row identity shown beside editable result cells."""
    return fingerprint({key: identity[key] for key in FIXTURE_KEYS})


def _fixture_record(observation: GameObservation) -> dict:
    fixture = observation.fixture
    row = {
        "fixture_id": fixture.game_id,
        "game_date": fixture.game_date.isoformat(),
        "season_end_year": fixture.season_end_year,
        "home_team_id": fixture.home_team_id,
        "away_team_id": fixture.away_team_id,
        "tipoff_utc": utc_text(observation.tipoff_utc) if observation.tipoff_utc else None,
        "source_observed_at_utc": utc_text(observation.observed_at),
        "snapshot_sha256": observation.snapshot_sha256,
        "fixture_state": observation.state,
        "neutral_site": fixture.neutral_site,
        "stage": fixture.stage,
        **({"source_problem": observation.problem} if observation.problem else {}),
    }
    return {**row, "fixture_key": fixture_key(row)}


def _legacy_fixture(source: Mapping, state: str) -> dict:
    """Read schedule evidence already present in an issued v3.1 record."""
    day = date.fromisoformat(source["game_date"])
    season = source.get("season_end_year", day.year + (day.month >= 7))
    stage = _stage(day, CALENDARS[season]) if season in CALENDARS else "regular"
    neutral_site = stage == "cup_final" or (
        day, frozenset({source["home_team_id"], source["away_team_id"]})
    ) in NEUTRAL_GAMES
    tipoff = source.get("tipoff_utc")
    row = {
        **{key: source[key] for key in FIXTURE_KEYS if key != "tipoff_utc"},
        "tipoff_utc": utc_text(utc_datetime(tipoff)) if tipoff else None,
        "fixture_state": state,
        "season_end_year": season,
        "stage": source.get("stage", stage),
        "neutral_site": source.get("neutral_site", neutral_site),
        "source_observed_at_utc": (
            source.get("source_observed_at_utc")
            or source.get("observed_at_utc")
            or source["generated_at_utc"]
        ),
        "snapshot_sha256": source.get("snapshot_sha256") or source.get("source_snapshot_sha256"),
    }
    return {**row, "fixture_key": fixture_key(row)}


def _forecast_rows(connection: sqlite3.Connection, now: str) -> list[dict]:
    return [json.loads(payload) for (payload,) in connection.execute(
        "SELECT payload FROM forecasts WHERE generated_at <= ? ORDER BY generated_at, forecast_id",
        (now,),
    )]


def _stored_results(connection: sqlite3.Connection, now: str) -> list[dict]:
    results = []
    for result_id, payload in connection.execute(
        "SELECT result_id, payload FROM results WHERE observed_at <= ? ORDER BY observed_at, result_id",
        (now,),
    ):
        row = json.loads(payload)
        if "fixture_key" not in row:
            row = {**_legacy_fixture(row, "final"), **row}
        results.append({
            "result_source": API_RESULT,
            **row,
            "result_id": result_id,
        })
    return results


def _latest_fixtures(
    connection: sqlite3.Connection, now: str, forecasts: Iterable[dict], stored_results: Iterable[dict],
) -> dict[str, dict]:
    # Published v3.1 forecasts and results are schedule evidence without a schema rewrite.
    fixtures = {}
    for forecast in forecasts:
        if forecast.get("forecast_kind", "prospective") == "prospective":
            fixtures[forecast["fixture_id"]] = _legacy_fixture(forecast, "scheduled")
    for result in stored_results:
        if result["result_source"] == API_RESULT:
            candidate = _legacy_fixture(result, "final")
            older = fixtures.get(result["fixture_id"])
            if older is None or candidate["source_observed_at_utc"] >= older["source_observed_at_utc"]:
                fixtures[result["fixture_id"]] = candidate
    version, = connection.execute("PRAGMA user_version").fetchone()
    if version >= JOURNAL_SCHEMA:
        for fixture_id, payload in connection.execute(
            """SELECT fixture_id, payload FROM fixture_observations WHERE observed_at <= ?
            ORDER BY observed_at, rowid""",  # Of two records of one read the later one is newer.
            (now,),
        ):
            row = json.loads(payload)
            older = fixtures.get(fixture_id)
            if older is None or row["source_observed_at_utc"] >= older["source_observed_at_utc"]:
                fixtures[fixture_id] = row
    return fixtures


type _Reads = dict[str, list[tuple[str, str, bool]]]


def _schedule_reads(
    connection: sqlite3.Connection, now: str, forecasts: Iterable[dict], stored_results: Iterable[dict],
) -> _Reads:
    """Every read of each game in order of time: when, for which date, and whether the game was on."""
    reads: _Reads = {}
    for row in (*(row for row in forecasts if row.get("forecast_kind", "prospective") == "prospective"),
                *(row for row in stored_results if row["result_source"] == API_RESULT)):
        seen = (row.get("source_observed_at_utc") or row.get("observed_at_utc") or row["generated_at_utc"])
        reads.setdefault(row["fixture_id"], []).append((seen, row["game_date"], True))
    version, = connection.execute("PRAGMA user_version").fetchone()
    if version >= JOURNAL_SCHEMA:
        for fixture_id, seen, day, state in connection.execute(
            """SELECT fixture_id, observed_at, json_extract(payload, '$.game_date'),
            json_extract(payload, '$.fixture_state') FROM fixture_observations WHERE observed_at <= ?""", (now,),
        ):
            reads.setdefault(fixture_id, []).append((seen, day, state not in INACTIVE_STATES))
    return {key: sorted(rows, key=lambda read: utc_datetime(read[0])) for key, rows in reads.items()}


def _dates_left(reads: _Reads) -> dict[tuple[str, str], str]:
    """When the journal first saw that a game is not played on a date it was planned for, for each such date. A second
    postponement does not touch the time of the first one. A game that is back on its old date has not left it."""
    left: dict[tuple[str, str], str] = {}
    for fixture_id, rows in reads.items():
        planned: set[str] = set()
        for seen, day, on in rows:
            if on:
                planned.add(day)
                left.pop((fixture_id, day), None)
            for other in planned - ({day} if on else set()):
                left.setdefault((fixture_id, other), utc_text(utc_datetime(seen)))
    return left


def _status_first_seen(reads: _Reads, fixtures: Mapping[str, dict]) -> dict[str, str]:
    """When the journal first saw each game with its present date and status.

    A game that goes from scheduled to live to final keeps its status, and a postponement and the new date that
    follows it are one change. So this is the first read after the last one that still planned the game for another
    date, or, for a game that is off now, that still planned it at all. An unknown state proves no change.
    """
    first_seen = {}
    for fixture_id, fixture in fixtures.items():
        day, off = fixture["game_date"], fixture["fixture_state"] in INACTIVE_STATES
        since = None
        for seen, planned, on in reads.get(fixture_id, ()):
            if on and (off or planned != day):
                since = None
            elif since is None:
                since = seen
        first_seen[fixture_id] = utc_text(utc_datetime(since or fixture["source_observed_at_utc"]))
    return first_seen


type _OutcomeSourceKey = tuple[str, ...]


def _outcome_source_key(row: Mapping, source: str) -> _OutcomeSourceKey:
    # A corrected minute on the same Eastern date does not create a new game.
    return (*tuple(row[field] for field in _OUTCOME_KEYS), source)


def _latest_by_source(stored_results: Iterable[dict]) -> dict[_OutcomeSourceKey, dict]:
    return {_outcome_source_key(row, row["result_source"]): row for row in stored_results}


def _scores(row: Mapping) -> tuple[int, int]:
    points = []
    for key in ("home_score", "away_score"):
        value = row.get(key)
        if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 10:
            value = int(value)
        elif type(value) is float and value.is_integer():
            value = int(value)
        if type(value) is not int or not 1 <= value <= MAX_SCORE:
            raise ValueError("Both scores must be positive whole numbers")
        points.append(value)
    if points[0] == points[1]:
        raise ValueError("A final NBA score cannot be tied")
    return points[0], points[1]


def manual_scores(row: Mapping) -> tuple[int, int]:
    """Validate a typed final score as the manual import does, before it is saved for import."""
    scores = _scores(row)
    if max(scores) > MANUAL_MAX_SCORE:
        raise ValueError(f"Manual scores above {MANUAL_MAX_SCORE} points require an official result")
    return scores


def _append_result(
    connection: sqlite3.Connection,
    latest: dict[_OutcomeSourceKey, dict],
    fixture: dict,
    scores: tuple[int, int],
    source: str,
    observed_at: str,
    *,
    again: bool = False,
) -> None:
    """Append a result that says something new; ``again`` also keeps the same score with its later time."""
    key = _outcome_source_key(fixture, source)
    payload = {
        **fixture,
        "result_source": source,
        "observed_at_utc": observed_at,
        "home_score": scores[0],
        "away_score": scores[1],
        **({"repeated": True} if again else {}),  # Nobody typed it anew, so it answers nothing said since.
    }
    old = latest.get(key)
    if old is not None and (
        old["observed_at_utc"] >= observed_at
        or (
            not again
            and (old["home_score"], old["away_score"]) == scores
            and old["neutral_site"] == payload["neutral_site"]
            and old["stage"] == payload["stage"]
            and old["tipoff_utc"] == payload["tipoff_utc"]
        )
    ):
        return
    result_id = fingerprint(payload)
    connection.execute(
        "INSERT INTO results VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
        (result_id, payload["fixture_id"], observed_at, canonical_json(payload)),
    )
    latest[key] = {**payload, "result_id": result_id}


def _observe(
    connection: sqlite3.Connection,
    observations: Iterable[GameObservation],
    fixtures: dict[str, dict],
    latest: dict[_OutcomeSourceKey, dict],
    now: str,
) -> None:
    for observation in sorted(observations, key=lambda row: row.observed_at):
        row = _fixture_record(observation)
        observed_at = row["source_observed_at_utc"]
        if observed_at > now:
            raise ValueError("The provider observation is later than the update")
        fixture_id = row["fixture_id"]
        prior = fixtures.get(fixture_id)
        if prior is not None and observed_at < prior["source_observed_at_utc"]:
            continue
        if prior and row["tipoff_utc"] is None and all(
            row[field] == prior[field] for field in ("game_date", "home_team_id", "away_team_id")
        ):
            row["tipoff_utc"] = prior["tipoff_utc"]
            row["fixture_key"] = fixture_key(row)
        if prior and row["fixture_state"] == "unknown" and row["fixture_key"] == prior["fixture_key"]:
            row["last_known_state"] = prior.get("last_known_state", prior["fixture_state"])
            row["last_known_observed_at_utc"] = prior.get(
                "last_known_observed_at_utc", prior["source_observed_at_utc"]
            )
        connection.execute(
            "INSERT INTO fixture_observations VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
            (fingerprint(row), fixture_id, observed_at, canonical_json(row)),
        )
        fixtures[fixture_id] = row
        if row["fixture_state"] == "final":
            if _tipoff(row) is not None:
                if observed_at <= row["tipoff_utc"]:
                    continue  # Not a result: it stays an unsettled game, which Daily Update names.
            elif observation.fixture.game_date >= observation.observed_at.astimezone(LEAGUE_ZONE).date():
                # A final without a valid tipoff needs a closed Eastern date to enter effective history.
                continue
            scores = _scores({"home_score": observation.home_score, "away_score": observation.away_score})
            _append_result(connection, latest, row, scores, API_RESULT, observed_at)


def _known_state(fixture: Mapping) -> str:
    return fixture.get("last_known_state", fixture["fixture_state"])


def _known_unfinished(fixture: dict) -> bool:
    state = _known_state(fixture)
    observed_at = fixture.get("last_known_observed_at_utc", fixture["source_observed_at_utc"])
    return state in _UNFINISHED or (
        state == "scheduled" and bool(fixture["tipoff_utc"]) and observed_at >= fixture["tipoff_utc"]
    )


def _tipoff(fixture: Mapping) -> datetime | None:
    return valid_tipoff(utc_datetime(fixture["tipoff_utc"]) if fixture["tipoff_utc"] else None,
                        date.fromisoformat(fixture["game_date"]))


def manual_opens(fixture: dict) -> datetime | None:
    """From when a final score can be typed for a game, or None for one that is postponed or cancelled.

    Six hours after the scheduled tipoff while the provider lists the game as unfinished, three hours when it was
    last read before its tipoff. Without a valid tipoff the six hours count from the end of the game's Eastern date.
    """
    if _known_state(fixture) in INACTIVE_STATES:
        return None
    tipoff = _tipoff(fixture)
    if tipoff is None:
        day_after = date.fromisoformat(fixture["game_date"]) + DAY
        return datetime.combine(day_after, time.min, LEAGUE_ZONE).astimezone(UTC) + UNFINISHED_MIN_AGE
    if _known_unfinished(fixture):
        return tipoff + UNFINISHED_MIN_AGE
    return tipoff + (MANUAL_MIN_AGE if _known_state(fixture) != "final" else timedelta(0))


def _manual_block(fixture: dict, now: datetime) -> str | None:
    opens = manual_opens(fixture)
    if opens is None:
        return "Provider lists the fixture as postponed or cancelled"
    tipoff = _tipoff(fixture)
    if tipoff is not None and tipoff >= now:
        return "Fixture has no verified past tipoff"
    if now >= opens:
        return None
    if tipoff is None:
        return "Fixture has no valid tipoff; a score can be typed six hours after the end of its NBA date"
    if _known_unfinished(fixture):
        return "Provider still lists the fixture as unfinished; a score can be typed six hours after scheduled tipoff"
    return "Manual fallback opens three hours after scheduled tipoff"


def _apply_manual(
    connection: sqlite3.Connection,
    entries: Iterable[Mapping],
    fixtures: dict[str, dict],
    latest: dict[_OutcomeSourceKey, dict],
    now: datetime,
) -> list[dict]:
    submitted = [row for row in entries if any(row.get(field) not in (None, "")
                 for field in ("home_score", "away_score")) or row.get("entry_error")]
    counts = Counter(row.get("fixture_id") for row in submitted)
    issues = []
    for row in submitted:
        identifier = row.get("fixture_id")
        try:
            if row.get("entry_error"):
                raise ValueError("Workbook row contains an invalid entry")
            if counts[identifier] > 1:
                raise ValueError("Multiple result entries refer to this fixture")
            fixture = fixtures.get(identifier)
            if fixture is None:
                raise ValueError("Fixture ID is not in the schedule")
            identity = {key: row[key] for key in FIXTURE_KEYS}
            identity["tipoff_utc"] = utc_text(utc_datetime(identity["tipoff_utc"])) if identity["tipoff_utc"] else None
            submitted_key = fixture_key(identity)
            if row.get("fixture_key") != submitted_key:
                raise ValueError("Fixture identity differs from the verified schedule")
            scores = _scores(row)
            if max(scores) > MANUAL_MAX_SCORE:
                raise ValueError(f"Manual scores above {MANUAL_MAX_SCORE} points require an official result")
            previous = latest.get(_outcome_source_key(identity, MANUAL_RESULT))
            same = bool(previous) and previous["fixture_key"] == submitted_key and _scores(previous) == scores
            if same and (submitted_key != fixture["fixture_key"] or _counts(previous, fixture)):
                # A saved score stays saved, also when the schedule was revised after its import.
                continue
            if submitted_key != fixture["fixture_key"]:
                raise ValueError("Fixture identity differs from the verified schedule")
            reason = _manual_block(fixture, now)
            if reason and same:
                continue  # Imported before. Daily Update names the game while its score does not count.
            if reason:
                raise ValueError(reason)
            _append_result(connection, latest, fixture, scores, MANUAL_RESULT, utc_text(now), again=same)
        except (ValueError, KeyError, TypeError) as error:
            issues.append({
                "fixture_id": identifier,
                "fixture_key": row.get("fixture_key"),
                "message": str(error) if isinstance(error, ValueError) else "Invalid fixture or score fields",
            })
    return issues


def _counts(manual: Mapping, fixture: dict) -> bool:
    """A typed score counts from its game's tipoff on, for an unfinished game from the time it could be typed."""
    typed, tipoff, opens = utc_datetime(manual["observed_at_utc"]), _tipoff(fixture), manual_opens(fixture)
    if opens is None or (tipoff is not None and typed <= tipoff):
        return False
    return typed >= opens or not (tipoff is None or _known_unfinished(fixture))


def _result_conflict(fixture: dict, api: dict, manual: dict, *, withdrawn_after: str = "") -> dict:
    """Two scores to decide between. Each time the provider takes back the score it last repeated is a new question."""
    conflict_id = fingerprint({"api_result_id": api["result_id"], "manual_result_id": manual["result_id"],
                               **({"withdrawn_after": withdrawn_after} if withdrawn_after else {})})
    return {
        **fixture,
        "conflict_id": conflict_id,
        "api_result_id": api["result_id"],
        "manual_result_id": manual["result_id"],
        "api_home_score": api["home_score"],
        "api_away_score": api["away_score"],
        "manual_home_score": manual["home_score"],
        "manual_away_score": manual["away_score"],
    }


def is_candidate(row: Mapping) -> bool:
    return row.get("forecast_role") == CANDIDATE_ROLE


def meeting(row: Mapping) -> tuple[str, frozenset[str]]:
    """What a game is, whatever its ID: two teams meet once a date."""
    return row["game_date"], frozenset({row["home_team_id"], row["away_team_id"]})


def _one_result_per_meeting(results: Iterable[dict]) -> list[dict]:
    """Never count a meeting twice, also when scores came in under two IDs. The provider's goes before a typed one."""
    chosen: dict[tuple, dict] = {}
    for row in sorted(results, key=lambda row: (row["result_source"] != API_RESULT, row["fixture_id"])):
        chosen.setdefault(meeting(row), row)
    return sorted(chosen.values(), key=lambda row: (row["game_date"], row["fixture_id"]))


def _snapshot(connection: sqlite3.Connection, now: str) -> LedgerSnapshot:
    every = _forecast_rows(connection, now)
    forecasts = [row for row in every if not is_candidate(row)]
    stored = _stored_results(connection, now)
    latest = _latest_by_source(stored)
    fixtures = _latest_fixtures(connection, now, forecasts, stored)
    results, conflicts = [], []
    version, = connection.execute("PRAGMA user_version").fetchone()
    decisions = dict(connection.execute(
        "SELECT conflict_id, result_id FROM result_resolutions WHERE decided_at <= ?", (now,),
    )) if version >= JOURNAL_SCHEMA else {}
    repeated = dict(connection.execute(
        "SELECT fixture_id, MAX(observed_at) FROM fixture_observations WHERE observed_at <= ? "
        "AND json_extract(payload, '$.fixture_state') = 'final' GROUP BY fixture_id", (now,),
    )) if version >= JOURNAL_SCHEMA else {}  # When the provider last listed a final score.
    for row in fixtures.values():
        if _known_state(row) in INACTIVE_STATES:
            continue
        api = latest.get(_outcome_source_key(row, API_RESULT))
        manual = latest.get(_outcome_source_key(row, MANUAL_RESULT))
        # The provider took its final score back, or no longer confirms it.
        withdrawn = bool(api) and (row["fixture_state"] != "final" or bool(
            row["tipoff_utc"] and api["observed_at_utc"] <= row["tipoff_utc"]))
        if manual and not _counts(manual, row):
            manual = None
        chosen = manual if withdrawn else api or manual
        if chosen is None:
            continue
        resolution = None
        # A score typed after the provider took its own back answers that. An earlier one was in doubt before.
        last = max(api["observed_at_utc"], repeated.get(row["fixture_id"], "")) if withdrawn else ""
        answered = withdrawn and manual["fixture_state"] != "final" and not manual.get("repeated") and (
            manual["observed_at_utc"] > last)
        if api and manual and _scores(api) != _scores(manual) and not answered:
            conflict = _result_conflict(row, api, manual)
            if withdrawn and decisions.get(conflict["conflict_id"]) != manual["result_id"]:
                conflict = _result_conflict(row, api, manual, withdrawn_after=last)
            resolution = conflict["conflict_id"]
            decision = decisions.get(resolution)
            if decision is None:
                conflicts.append(conflict)
                continue
            if decision not in {api["result_id"], manual["result_id"]}:
                raise ValueError("The chosen result does not belong to the recorded conflict")
            chosen = api if decision == api["result_id"] else manual
        status = "api_confirmed" if chosen["result_source"] == API_RESULT else "user_reported_final"
        results.append({
            **chosen,
            "tipoff_utc": row["tipoff_utc"],
            "fixture_key": row["fixture_key"],
            "reported_fixture_key": chosen["fixture_key"],
            "neutral_site": row["neutral_site"],
            "stage": row["stage"],
            "result_status": status,
            "resolved_conflict_id": resolution,
        })
    lines, signals = [], []
    if version >= MARKET_SCHEMA:
        lines = [json.loads(payload) for (payload,) in connection.execute(
            "SELECT payload FROM market_lines WHERE recorded_at <= ? ORDER BY recorded_at, fixture_id, revision",
            (now,),
        )]
        signals = [json.loads(payload) for (payload,) in connection.execute(
            "SELECT payload FROM market_signals WHERE computed_at <= ? ORDER BY computed_at, signal_id", (now,),
        )]
    q1 = {name: [] for name in ("forecasts", "inputs", "signals", "results", "resolutions")}
    if version >= Q1_SCHEMA:
        for name, query in (
            ("forecasts", "SELECT payload FROM q1_forecasts WHERE generated_at <= ? ORDER BY generated_at, forecast_id"),
            ("inputs", "SELECT payload FROM q1_inputs WHERE recorded_at <= ? ORDER BY recorded_at, fixture_id, revision"),
            ("signals", "SELECT payload FROM q1_signals WHERE computed_at <= ? ORDER BY computed_at, signal_id"),
            ("results", "SELECT payload FROM q1_results WHERE recorded_at <= ? ORDER BY recorded_at, q1_result_id"),
        ):
            q1[name] = [json.loads(payload) for (payload,) in connection.execute(query, (now,))]
        q1["resolutions"] = [
            {"conflict_id": conflict, "q1_result_id": chosen, "decided_at_utc": decided, "reason": reason}
            for conflict, chosen, decided, reason in connection.execute(
                "SELECT conflict_id, q1_result_id, decided_at, reason FROM q1_result_resolutions "
                "WHERE decided_at <= ? ORDER BY decided_at, conflict_id", (now,),
            )
        ]
    model_forecasts = []
    if version >= Q1_MODEL_SCHEMA:
        model_forecasts = [json.loads(payload) for (payload,) in connection.execute(
            "SELECT payload FROM q1_model_forecasts WHERE generated_at <= ? ORDER BY generated_at, forecast_id",
            (now,),
        )]
    closing_rows = []
    if version >= CLOSING_SCHEMA:
        closing_rows = [json.loads(payload) for (payload,) in connection.execute(
            "SELECT payload FROM closing_lines WHERE recorded_at <= ? ORDER BY recorded_at, fixture_id, market, revision",
            (now,),
        )]
    players: dict[str, list[dict]] = {}
    if _has_tables(connection, _STATUS_TABLES):
        for table, key in (("player_statuses", "status_id"), ("player_appearances", "appearance_id")):
            players[table] = [json.loads(payload) for (payload,) in connection.execute(
                f"SELECT payload FROM {table} WHERE recorded_at <= ? ORDER BY recorded_at, fixture_id, {key}", (now,),
            )]
    reads = _schedule_reads(connection, now, forecasts, stored)
    return LedgerSnapshot(
        forecasts,
        _one_result_per_meeting(results),
        sorted(fixtures.values(), key=lambda row: (row["game_date"], row["fixture_id"])),
        sorted(conflicts, key=lambda row: (row["game_date"], row["fixture_id"])),
        lines,
        signals,
        q1["forecasts"],
        q1["inputs"],
        q1["signals"],
        q1["results"],
        q1["resolutions"],
        model_forecasts,
        closing_rows,
        [row for row in every if is_candidate(row)],
        _status_first_seen(reads, fixtures),
        _dates_left(reads),
        **players,
    )


def read_snapshot(ledger: Path, *, now: datetime | None = None) -> LedgerSnapshot:
    """Read a consistent view without updating or migrating the source database."""
    if not ledger.is_file():
        return LedgerSnapshot([], [], [], [])
    with closing(_read_only(ledger)) as connection, connection:
        connection.execute("BEGIN")
        return _snapshot(connection, utc_text(now or datetime.now(UTC)))


def accepted_in_time(
    ledger: Path, results: Iterable[Mapping], deadlines: Mapping[str, datetime], *, now: datetime,
) -> set[str]:
    """The games among ``deadlines`` that had an accepted result at their own moment, all of them before ``now``.

    ``results`` holds the results accepted now. A game that has one had it at its moment as well when the journal
    shows no new score, no decision and no read without a final score since then, and it had none when its first score
    came later. Only the other games need the journal as it was at that moment.
    """
    stamp = utc_text(now)
    with closing(_read_only(ledger)) as connection, connection:
        connection.execute("BEGIN")
        current = {row["fixture_id"]: row for row in results}
        scores = {key: (first, last) for key, first, last in connection.execute(
            "SELECT fixture_id, MIN(observed_at), MAX(observed_at) FROM results WHERE observed_at <= ? "
            "GROUP BY fixture_id", (stamp,))}
        unfinished = dict(connection.execute(
            "SELECT fixture_id, MAX(observed_at) FROM fixture_observations WHERE observed_at <= ? "
            "AND json_extract(payload, '$.fixture_state') IS NOT 'final' GROUP BY fixture_id", (stamp,)))
        found, views = set(), {}
        for fixture_id, deadline in deadlines.items():
            moment, row = utc_text(deadline), current.get(fixture_id)
            if fixture_id not in scores or scores[fixture_id][0] > moment:
                continue
            if row is not None and scores[fixture_id][1] <= moment and not row["resolved_conflict_id"] \
                    and unfinished.get(fixture_id, "") < row["observed_at_utc"]:
                found.add(fixture_id)
                continue
            if moment not in views:
                views[moment] = {item["fixture_id"] for item in _snapshot(connection, moment).results}
            if fixture_id in views[moment]:
                found.add(fixture_id)
    return found


def settle_results(
    ledger: Path, *, observations: Iterable[GameObservation] = (),
    manual_entries: Iterable[Mapping] = (), now: datetime, backup_dir: Path | None = None,
) -> Settlement:
    """Append observations and return one accepted game per fixture for feature replay."""
    migrate_ledger(ledger, backup_dir=backup_dir)
    stamp = utc_text(now)
    with closing(sqlite3.connect(ledger, timeout=30)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        forecasts = _forecast_rows(connection, stamp)
        stored = _stored_results(connection, stamp)
        latest = _latest_by_source(stored)
        fixtures = _latest_fixtures(connection, stamp, forecasts, stored)
        _observe(connection, observations, fixtures, latest, stamp)
        issues = _apply_manual(connection, manual_entries, fixtures, latest, now)
        snapshot = _snapshot(connection, stamp)
    games = [Game(
        row["fixture_id"], row["season_end_year"], date.fromisoformat(row["game_date"]),
        row["home_team_id"], row["away_team_id"], row["home_score"], row["away_score"],
        bool(row["neutral_site"]), row["stage"], row["stage"],
    ) for row in snapshot.results]
    return Settlement(snapshot, games, issues)


def results_queue(snapshot: LedgerSnapshot, *, now: datetime) -> list[dict]:
    """Return stable score-entry rows for past fixtures still awaiting a resolution."""
    finalized = {meeting(row) for row in snapshot.results}
    conflicts = {row["fixture_id"]: row["conflict_id"] for row in snapshot.conflicts}
    queue = []
    for fixture in snapshot.fixtures:
        identifier = fixture["fixture_id"]
        tipoff, opens = fixture["tipoff_utc"], manual_opens(fixture)
        begun = (tipoff and utc_datetime(tipoff) < now) or (opens is not None and opens <= now)
        if meeting(fixture) in finalized or not begun:
            continue
        conflict = conflicts.get(identifier)
        block = _manual_block(fixture, now)
        status = "conflict" if conflict else "awaiting_result" if not block else "not_eligible"
        queue.append({
            **fixture,
            "result_status": status,
            "can_report": not (block or conflict),
            "report_opens_utc": utc_text(opens) if opens is not None else None,
            "conflict_id": conflict,
        })
    return queue


def resolve_result_conflict(
    ledger: Path, conflict_id: str, *, prefer: str, reason: str, now: datetime | None = None,
) -> dict:
    """Append a human decision for one exact pair of conflicting reports."""
    if prefer not in {"api", "manual"} or not reason.strip():
        raise ValueError("A conflict decision requires api or manual and a reason")
    if not ledger.is_file():
        raise ValueError("The forecast journal is missing")
    stamp = utc_text(now or datetime.now(UTC))
    with closing(sqlite3.connect(ledger, timeout=30)) as connection, connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("BEGIN IMMEDIATE")
        conflict = next((row for row in _snapshot(connection, stamp).conflicts
                         if row["conflict_id"] == conflict_id), None)
        if conflict is None:
            raise ValueError("The result conflict is already resolved or stale")
        result_id = conflict[f"{prefer}_result_id"]
        connection.execute(
            "INSERT INTO result_resolutions VALUES (?, ?, ?, ?)",
            (conflict_id, result_id, stamp, reason.strip()),
        )
    return {"conflict_id": conflict_id, "fixture_id": conflict["fixture_id"], "result_id": result_id}


def _content_id(row: Mapping, key: str) -> str:
    identifier = fingerprint({name: value for name, value in row.items() if name != key})
    if row.get(key) != identifier:
        raise ValueError(f"The market record {key} does not match its content")
    return identifier


def append_market_records[T](
    ledger: Path, plan: Callable[[LedgerSnapshot], tuple[list[dict], list[dict], T]], *,
    now: datetime, backup_dir: Path | None = None,
) -> tuple[LedgerSnapshot, T]:
    """Plan and append market line revisions and their signals against one consistent journal view."""
    migrate_ledger(ledger, backup_dir=backup_dir)
    stamp = utc_text(now)
    with closing(sqlite3.connect(ledger, timeout=30)) as connection, connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("BEGIN IMMEDIATE")
        lines, signals, outcome = plan(_snapshot(connection, stamp))
        for row in lines:
            line_id = _content_id(row, "line_id")
            revision = row["revision"]
            previous, = connection.execute(
                "SELECT COALESCE(MAX(revision), 0) FROM market_lines WHERE fixture_id = ?", (row["fixture_id"],),
            ).fetchone()
            if row["recorded_at_utc"] != stamp or type(revision) is not int or revision != previous + 1:
                raise ValueError("A market line revision does not follow the stored history")
            connection.execute("INSERT INTO market_lines VALUES (?, ?, ?, ?, ?)",
                               (line_id, row["fixture_id"], revision, stamp, canonical_json(row)))
        for row in signals:
            if row["computed_at_utc"] != stamp:
                raise ValueError("A market signal must be computed when its line is recorded")
            connection.execute("INSERT INTO market_signals VALUES (?, ?, ?, ?)",
                               (_content_id(row, "signal_id"), row["line_id"], stamp, canonical_json(row)))
        snapshot = _snapshot(connection, stamp)
    return snapshot, outcome


def append_closing_records[T](
    ledger: Path, plan: Callable[[LedgerSnapshot], tuple[list[dict], T]], *,
    now: datetime, backup_dir: Path | None = None,
) -> tuple[LedgerSnapshot, T]:
    """Plan and append closing-line revisions against one consistent journal view.

    Each row is a market of one fixture, recorded in this transaction at or after its tipoff, as the next revision of
    that fixture and market.
    """
    migrate_ledger(ledger, backup_dir=backup_dir)
    stamp = utc_text(now)
    with closing(sqlite3.connect(ledger, timeout=30)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        rows, outcome = plan(_snapshot(connection, stamp))
        for row in rows:
            closing_id = _content_id(row, "closing_id")
            revision, market = row["revision"], row.get("market")
            tipoff = utc_text(utc_datetime(row["tipoff_utc"]))
            previous, = connection.execute(
                "SELECT COALESCE(MAX(revision), 0) FROM closing_lines WHERE fixture_id = ? AND market = ?",
                (row["fixture_id"], market),
            ).fetchone()
            if row["recorded_at_utc"] != stamp or type(revision) is not int or revision != previous + 1:
                raise ValueError("A closing-line revision does not follow the stored history")
            if market not in CLOSING_MARKETS or stamp < tipoff:
                raise ValueError("A closing line must name its market and be recorded at or after tipoff")
            connection.execute("INSERT INTO closing_lines VALUES (?, ?, ?, ?, ?, ?, ?)",
                               (closing_id, row["fixture_id"], market, revision, stamp, tipoff, canonical_json(row)))
        snapshot = _snapshot(connection, stamp)
    return snapshot, outcome


@dataclass(slots=True)
class Q1Records:
    """First-quarter rows to append in one journal transaction."""

    forecasts: list[dict] = field(default_factory=list)
    inputs: list[dict] = field(default_factory=list)
    signals: list[dict] = field(default_factory=list)
    results: list[dict] = field(default_factory=list)
    model_forecasts: list[dict] = field(default_factory=list)
    statuses: list[dict] = field(default_factory=list)
    appearances: list[dict] = field(default_factory=list)


def _has_tables(connection: sqlite3.Connection, tables: frozenset[str]) -> bool:
    held = {name for (name,) in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    return tables <= held


def append_q1_records[T](
    ledger: Path, plan: Callable[[LedgerSnapshot], tuple[Q1Records, T]], *,
    now: datetime, backup_dir: Path | None = None,
) -> tuple[LedgerSnapshot, T]:
    """Plan and append Q1 forecasts, input revisions, signals and results against one journal view.

    Every new row carries the transaction time. Forecasts and results with an existing identity are kept as
    first stored, so a repeated run adds nothing.
    """
    migrate_ledger(ledger, backup_dir=backup_dir)
    stamp = utc_text(now)
    with closing(sqlite3.connect(ledger, timeout=30)) as connection, connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("BEGIN IMMEDIATE")
        records, outcome = plan(_snapshot(connection, stamp))
        if (records.statuses or records.appearances) and not _has_tables(connection, _STATUS_TABLES):
            _sqlite_backup(ledger, backup_dir or ledger.parent / "backups", label="pre_statuses", tables=_ALL_TABLES)
            _create(connection, _STATUS_SCHEMA, _STATUS_TABLES)
        for row in records.forecasts:
            tipoff = utc_text(utc_datetime(row["tipoff_utc"]))
            if row["generated_at_utc"] != stamp or tipoff <= stamp or row.get("variant") not in ("b0", "b0_offsets"):
                raise ValueError("A Q1 forecast must be issued before tipoff in this transaction")
            connection.execute(
                "INSERT INTO q1_forecasts VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (row["forecast_id"], row["fixture_id"], row["variant"], row["model_version"], stamp, tipoff,
                 canonical_json(row)),
            )
        for row in records.model_forecasts:
            tipoff = utc_text(utc_datetime(row["tipoff_utc"]))
            if row["generated_at_utc"] != stamp or tipoff <= stamp or row.get("variant") not in Q1_MODEL_VARIANTS:
                raise ValueError("A Q1 model forecast must be issued before tipoff in this transaction")
            connection.execute(
                "INSERT INTO q1_model_forecasts VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (row["forecast_id"], row["fixture_id"], row["variant"], row["model_version"], stamp, tipoff,
                 canonical_json(row)),
            )
        for row in records.inputs:
            input_id = _content_id(row, "input_id")
            revision = row["revision"]
            previous, = connection.execute(
                "SELECT COALESCE(MAX(revision), 0) FROM q1_inputs WHERE fixture_id = ?", (row["fixture_id"],),
            ).fetchone()
            if row["recorded_at_utc"] != stamp or type(revision) is not int or revision != previous + 1:
                raise ValueError("A Q1 input revision does not follow the stored history")
            connection.execute("INSERT INTO q1_inputs VALUES (?, ?, ?, ?, ?)",
                               (input_id, row["fixture_id"], revision, stamp, canonical_json(row)))
        for row in records.signals:
            if row["computed_at_utc"] != stamp:
                raise ValueError("A Q1 signal must be computed when its input is recorded")
            connection.execute("INSERT INTO q1_signals VALUES (?, ?, ?, ?)",
                               (_content_id(row, "signal_id"), row["input_id"], stamp, canonical_json(row)))
        for row in records.results:
            if row["recorded_at_utc"] != stamp or row.get("source") not in Q1_SOURCES:
                raise ValueError("A Q1 result must name its source and be recorded in this transaction")
            if row["observed_at_utc"] > stamp:
                raise ValueError("A Q1 result was observed after this update")
            connection.execute(
                "INSERT INTO q1_results VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (_content_id(row, "q1_result_id"), row["fixture_id"], row["source"], row["observed_at_utc"], stamp,
                 canonical_json(row)),
            )
        for table, key, rows in (("player_statuses", "status_id", records.statuses),
                                 ("player_appearances", "appearance_id", records.appearances)):
            for row in rows:
                if row["recorded_at_utc"] != stamp:
                    raise ValueError("A player record must carry the time of this transaction")
                connection.execute(f"INSERT INTO {table} VALUES (?, ?, ?, ?, ?)",
                                   (_content_id(row, key), row["fixture_id"], row["athlete_id"] or row["athlete_name"],
                                    stamp, canonical_json(row)))
        snapshot = _snapshot(connection, stamp)
    return snapshot, outcome


Q1_SOURCE_LABELS = {"balldontlie": "BALLDONTLIE", "espn": "ESPN"}


def latest_q1_results(snapshot: LedgerSnapshot) -> dict[tuple[str, str], dict]:
    """The latest stored Q1 observation per fixture and source."""
    latest: dict[tuple[str, str], dict] = {}
    for row in snapshot.q1_results:
        key = (row["fixture_id"], row["source"])
        older = latest.get(key)
        if older is None or (row["observed_at_utc"], row["recorded_at_utc"]) >= (
            older["observed_at_utc"], older["recorded_at_utc"]
        ):
            latest[key] = row
    return latest


def q1_outcomes(snapshot: LedgerSnapshot) -> tuple[dict[str, dict], list[dict]]:
    """Accept one Q1 score per fixture with an accepted final, and list open source disagreements.

    A source counts only when its game and final score match the journal's accepted final. Agreeing sources
    confirm each other, a single source is used alone and a disagreement stays open until a decision. A final without
    a valid tipoff grades nothing, as for full games.
    """
    finals = {row["fixture_id"]: row for row in snapshot.results if row.get("tipoff_utc")}
    latest = latest_q1_results(snapshot)
    decisions = {row["conflict_id"]: row["q1_result_id"] for row in snapshot.q1_resolutions}
    accepted, conflicts = {}, []
    for fixture_id, final in finals.items():
        candidates = {}
        for source in Q1_SOURCES:
            row = latest.get((fixture_id, source))
            if row is None or any(row[key] != final[key] for key in _OUTCOME_KEYS) or (
                row["home_score"], row["away_score"]
            ) != (final["home_score"], final["away_score"]):
                continue
            candidates[source] = row
        if not candidates:
            continue
        api, espn = candidates.get("balldontlie"), candidates.get("espn")
        resolution = None
        if api and espn and (api["home_q1"], api["away_q1"]) != (espn["home_q1"], espn["away_q1"]):
            resolution = fingerprint({"balldontlie_result_id": api["q1_result_id"],
                                      "espn_result_id": espn["q1_result_id"]})
            decision = decisions.get(resolution)
            if decision is None:
                conflicts.append({
                    **{key: final[key] for key in (*FIXTURE_KEYS, "season_end_year")},
                    "conflict_id": resolution,
                    "balldontlie_result_id": api["q1_result_id"], "espn_result_id": espn["q1_result_id"],
                    "balldontlie_home_q1": api["home_q1"], "balldontlie_away_q1": api["away_q1"],
                    "espn_home_q1": espn["home_q1"], "espn_away_q1": espn["away_q1"],
                })
                continue
            if decision not in {api["q1_result_id"], espn["q1_result_id"]}:
                raise ValueError("The chosen Q1 result does not belong to the recorded conflict")
            chosen = api if decision == api["q1_result_id"] else espn
            status = f"Resolved ({Q1_SOURCE_LABELS[chosen['source']]})"
        elif api and espn:
            chosen, status = api, "Confirmed"
        else:
            chosen = api or espn
            status = f"{Q1_SOURCE_LABELS[chosen['source']]} only"
        accepted[fixture_id] = {
            **{key: final[key] for key in (*FIXTURE_KEYS, "season_end_year")},
            "home_q1": chosen["home_q1"], "away_q1": chosen["away_q1"],
            "total_q1": chosen["home_q1"] + chosen["away_q1"], "q1_status": status, "q1_source": chosen["source"],
            "q1_result_id": chosen["q1_result_id"], "resolved_conflict_id": resolution,
            "sources": sorted(candidates),
        }
    return accepted, sorted(conflicts, key=lambda row: (row["game_date"], row["fixture_id"]))


def q1_of_another_final(snapshot: LedgerSnapshot, accepted: Mapping[str, dict], conflicts: Iterable[Mapping]) -> set[str]:
    """The games whose stored quarter scores all belong to another final than the accepted one, for example after a
    typed score was chosen in a conflict. They count for nothing, and no Q1 score is used instead."""
    stored = {row["fixture_id"] for row in snapshot.q1_results}
    return {row["fixture_id"] for row in snapshot.results if row.get("tipoff_utc") and row["fixture_id"] in stored} - set(
        accepted) - {row["fixture_id"] for row in conflicts}


def resolve_q1_conflict(
    ledger: Path, conflict_id: str, *, prefer: str, reason: str, now: datetime | None = None,
) -> dict:
    """Append a decision for one exact pair of disagreeing Q1 sources."""
    prefer = prefer.strip().lower()
    if prefer not in Q1_SOURCES or not reason.strip():
        raise ValueError("A Q1 conflict decision requires BALLDONTLIE or ESPN and a reason")
    if not ledger.is_file():
        raise ValueError("The forecast journal is missing")
    stamp = utc_text(now or datetime.now(UTC))
    with closing(sqlite3.connect(ledger, timeout=30)) as connection, connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("BEGIN IMMEDIATE")
        version, = connection.execute("PRAGMA user_version").fetchone()
        if version < Q1_SCHEMA:
            raise ValueError("The forecast journal has no Q1 results yet")
        _, conflicts = q1_outcomes(_snapshot(connection, stamp))
        conflict = next((row for row in conflicts if row["conflict_id"] == conflict_id), None)
        if conflict is None:
            raise ValueError("The Q1 conflict is already resolved or stale")
        result_id = conflict[f"{prefer}_result_id"]
        connection.execute("INSERT INTO q1_result_resolutions VALUES (?, ?, ?, ?)",
                           (conflict_id, result_id, stamp, reason.strip()))
    return {"conflict_id": conflict_id, "fixture_id": conflict["fixture_id"], "q1_result_id": result_id}


def earliest_forecasts(forecasts: Iterable[dict], results: Iterable[dict]) -> list[tuple[dict, dict]]:
    """Pair the first eligible prospective forecast per model and actual fixture."""
    outcomes = {row["fixture_id"]: row for row in results if row.get("tipoff_utc")}
    pairs = {}
    for forecast in sorted(forecasts, key=lambda row: (row["generated_at_utc"], row["forecast_id"])):
        if forecast.get("forecast_kind", "prospective") != "prospective":
            continue
        fixture_id = forecast["fixture_id"]
        key = fixture_id, forecast["model_version"]
        result = outcomes.get(fixture_id)
        if key in pairs or result is None:
            continue
        if all(forecast[field] == result[field] for field in ("game_date", "home_team_id", "away_team_id")) and (
            utc_datetime(forecast["generated_at_utc"]) < min(
                utc_datetime(forecast["tipoff_utc"]), utc_datetime(result["tipoff_utc"])
            )
        ):
            pairs[key] = (forecast, result)
    return sorted(pairs.values(), key=lambda pair: (
        pair[1]["tipoff_utc"], pair[0]["fixture_id"], pair[0]["model_version"],
    ))


def _monitor(
    connection: sqlite3.Connection, model: str, now: str, season: int
) -> tuple[dict, list[dict]]:
    launch, = connection.execute("SELECT MIN(generated_at) FROM updates").fetchone()
    snapshot = _snapshot(connection, now)
    final_games = [
        row for row in snapshot.results
        if row["tipoff_utc"] and launch <= row["tipoff_utc"] < now
    ]
    pairs = earliest_forecasts(
        (row for row in snapshot.forecasts if row["model_version"] == model), final_games,
    )
    summary = {
        "cohort": "Live since first update",
        "season_end_year": season,
        "model_version": model,
        "games": len(final_games),
        "covered_games": len(pairs),
        "as_of_utc": now,
    }
    if pairs:
        summary.update(score_quality([row[0] for row in pairs], [row[1] for row in pairs]))
    return summary, [{
        **result,
        "forecast_id": forecast["forecast_id"],
        "generated_at_utc": forecast["generated_at_utc"],
        "model_version": forecast["model_version"],
        "p_selected_home": forecast["p_selected_home"],
        "projected_margin": forecast["projected_margin"],
        "projected_total": forecast["projected_total"],
    } for forecast, result in pairs]


def record_update(
    ledger: Path,
    *,
    provenance: dict,
    forecasts: list[dict],
    observations: Iterable[GameObservation],
    generated_at: datetime,
    model: str,
    season: int,
    shadow_forecasts: Iterable[dict] = (),
) -> tuple[list[dict], dict, list[dict]]:
    """Commit first, return the persisted forecasts and current monitoring view."""
    migrate_ledger(ledger)
    now = utc_text(generated_at)
    with closing(sqlite3.connect(ledger, timeout=30)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "INSERT INTO updates VALUES (?, ?) ON CONFLICT DO NOTHING",
            (now, canonical_json(provenance)),
        )
        stored = _stored_results(connection, now)
        fixtures = _latest_fixtures(connection, now, _forecast_rows(connection, now), stored)
        _observe(connection, observations, fixtures, _latest_by_source(stored), now)
        persisted = []
        for shadow, rows in ((False, forecasts), (True, shadow_forecasts)):
            for row in rows:
                tipoff = utc_text(utc_datetime(row["tipoff_utc"]))
                if (
                    row["generated_at_utc"] != now or tipoff <= now
                    or (row["model_version"] == model) == shadow
                    or row.get("forecast_kind", "prospective") != "prospective"
                ):
                    raise ValueError("Forecast issuance does not match the pre-tipoff update")
                fixture = fixtures.get(row["fixture_id"])
                if fixture and (
                    fixture["fixture_state"] != "scheduled"
                    or fixture_key({**row, "tipoff_utc": tipoff}) != fixture["fixture_key"]
                ):
                    raise ValueError("Forecast issuance does not match the verified schedule")
                connection.execute(
                    "INSERT INTO forecasts VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                    (row["forecast_id"], row["fixture_id"], row["model_version"], now,
                     tipoff, canonical_json(row)),
                )
                if not shadow:
                    payload, = connection.execute(
                        "SELECT payload FROM forecasts WHERE forecast_id = ?", (row["forecast_id"],)
                    ).fetchone()
                    persisted.append(json.loads(payload))
        quality, paired = _monitor(connection, model, now, season)
    return persisted, quality, paired
