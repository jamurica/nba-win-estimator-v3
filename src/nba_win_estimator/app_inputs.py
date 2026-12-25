"""The app's input store under ``data/inputs``: the input source, settings, typed lines and flags, and final scores.

This store is the only input source. Up to v4.9.1 the Excel workbooks were the other one, and
``inputs/input_source.json`` names which was chosen; while it does not name the app, the launcher stops and explains how
to switch. Saving reuses the validators of the import pipeline and checks identity against the fixture exports;
importing runs ``plan_import``, ``plan_q1_import`` and ``settle_results``. This module does not import Streamlit.
"""

import csv
import json
import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from . import closing_lines, run_state
from .current_data import LEAGUE_ZONE, utc_datetime
from .forecast_ledger import fixture_key, manual_scores, utc_text
from .members import RECIPES
from .q1_absence import CORE_SIZE
from .q1_comparison import gate_settings
from .q1_market import flag_value, q1_line, q1_settings
from .run_state import CURRENT, RUNS
from .v41_market import market_line, market_settings

FORMAT = 1
INPUTS = "inputs"
SOURCE_FILE = "input_source.json"
SETTINGS_FILE = "settings.json"
GAMES = "games"
RESULTS_FILE = "results.json"
WORKBOOK, APP = "workbook", "app"
SOURCES = (WORKBOOK, APP)

# The settings of each block, and the values an operation takes from its per-run request.
TRAINING_KEYS = ("start_season", "end_season", "window", "rolling_seasons", "elo_variant", "model_family",
                 "review_after", "train_after", "auto_train")
OPERATION_KEYS = ("model_id", "reason", "refresh_start", "refresh_end", "conflict_id", "conflict_preference")
MARKET_KEYS = ("odds", "a_ev", "b_ev", "max_range", "bias_min_games", "credible_level")
Q1_KEYS = ("odds", "a_ev", "b_ev", "require_confirmed", "bias_min_games", "credible_level", "min_games", "margin")
Q1_OPERATION_KEYS = ("model_id", "reason", "conflict_id", "conflict_preference")
APP_KEYS = ("injury_report_url",)
SETTING_BLOCKS = {"training": TRAINING_KEYS, "market": MARKET_KEYS, "q1": Q1_KEYS, "app": APP_KEYS}
# The NBA's injury report page; the season pages of official.nba.com redirect to it. A setting can replace it.
INJURY_REPORT_URL = "https://www.nba.com/players/injury-report"
URL_LIMIT = 500

IDENTITY = ("fixture_id", "game_date", "away_team_id", "home_team_id")
LINE_FIELDS = ("line", "notes")
Q1_FIELDS = ("home_missing", "away_missing", "total_line", "home_line", "away_line")
# The closing line of each market, typed from tipoff for seven days; the market each field records.
CLOSING_FIELDS = tuple(closing_lines.ENTRY_FIELDS.values())
CLOSING_MARKET_OF = {name: market for market, name in closing_lines.ENTRY_FIELDS.items()}
# Absences of the core players, kept in data/inputs only: whether a side was checked and the players ticked out.
TICK_FIELDS = ("home_checked", "away_checked", "home_out", "away_out")
GAME_FIELDS = (*IDENTITY, "line", "notes", *Q1_FIELDS, "q1_notes", *CLOSING_FIELDS, *TICK_FIELDS)
RESULT_IDENTITY = ("fixture_id", "game_date", "home_team_id", "away_team_id", "tipoff_utc")
NOTE_LIMIT = 500
REASON_LIMIT = 500
DATE_FILE = re.compile(r"\d{4}-\d{2}-\d{2}")

# Per-run requests: the operations that take parameters, and the values each may carry.
REQUEST_FIELDS = {
    "force": ("refresh_start", "refresh_end"),
    "model": ("model_id", "reason"),
    "model-q1": ("model_id", "reason"),
    "resolve": ("target", "conflict_id", "conflict_preference", "reason"),
    "full": (),
    "train": ("reason",),
    "train-ensemble": ("reason", "recipe"),
    "fit-q1": ("reason",),
    "train-q1": ("reason",),
}
CONFIRMATION_WORDS = {"full": "FULL", "model": "CONFIRM", "model-q1": "CONFIRM"}
ENSEMBLE_ID = re.compile(r"v40-ensemble-[0-9]{8}-[a-f0-9]{16}")
FULL_ROLLBACK = ("ROLLBACK", "ROLLBACK SHADOW", "ROLLBACK SHADOW WITHOUT Q1")
Q1_ROLLBACK = ("ROLLBACK",)
FULL_PREFERENCES = ("api", "manual")
Q1_PREFERENCES = ("BALLDONTLIE", "ESPN")


class InputError(ValueError):
    """Nothing was saved: every reason is listed."""

    def __init__(self, errors: Iterable[str]):
        self.errors = list(errors)
        super().__init__("; ".join(self.errors))


@dataclass(frozen=True, slots=True)
class Fixtures:
    """The fixtures the last run listed for input, by fixture ID."""

    market: dict[str, dict]
    q1: dict[str, dict]
    results: dict[str, dict]  # by fixture key
    closing: dict[str, dict] = field(default_factory=dict)  # priced fixtures open for closing lines


# --- Paths and files ---------------------------------------------------------------------------------------------


def inputs_dir(data_dir: Path) -> Path:
    return Path(data_dir) / INPUTS


def runs_dir(data_dir: Path) -> Path:
    return Path(data_dir) / RUNS


def exports_dir(data_dir: Path) -> Path:
    return Path(data_dir) / CURRENT


def write_json(path: Path, value: Mapping) -> None:
    """Write a whole file at once: a temporary file in the same folder, then a rename over the old one."""
    run_state.write_record(path, value)


def _read_json(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"{path.name} could not be read: {error}") from None
    if not isinstance(value, dict) or value.get("format") != FORMAT:
        raise ValueError(f"{path.name} is not a format {FORMAT} input file")
    return value


def _now(now: datetime | None) -> str:
    return utc_text(now or datetime.now(UTC))


# --- Input source ------------------------------------------------------------------------------------------------


def source_record(data_dir: Path) -> dict:
    """The input source file. A missing file means the workbooks, as it did up to v4.9.1, so it never counts as the
    app. An invalid file is an error, never a default."""
    record = _read_json(inputs_dir(data_dir) / SOURCE_FILE)
    if record is None:
        return {"format": FORMAT, "input_source": WORKBOOK}
    if record.get("input_source") not in SOURCES:
        raise ValueError(f'{SOURCE_FILE} must name "workbook" or "app" as input_source')
    return record


def input_source(data_dir: Path) -> str:
    return source_record(data_dir)["input_source"]


def set_input_source(data_dir: Path, source: str, *, now: datetime | None = None) -> dict:
    """Make the app the input source, on the maintainer's request. Saved settings, lines and scores stay as they are."""
    if source != APP:
        raise ValueError("The app is the only input source")
    _refuse_while_running(data_dir)
    return write_source(data_dir, now=now)


def write_source(data_dir: Path, *, now: datetime | None = None) -> dict:
    record = {"format": FORMAT, "input_source": APP, "changed_at_utc": _now(now), "settings_copied_from": None}
    try:
        previous = source_record(data_dir)
    except ValueError:
        previous = {}  # Switching replaces an unreadable file.
    if previous.get("settings_copied_from"):
        record["settings_copied_from"] = previous["settings_copied_from"]
    write_json(inputs_dir(data_dir) / SOURCE_FILE, record)
    return record


# --- Running operations ------------------------------------------------------------------------------------------


def operation_running(data_dir: Path) -> str | None:
    """Why inputs cannot be saved now, or None when no operation runs."""
    if run_state.launcher_running(data_dir):
        return "A launcher operation is running. Wait for it to finish, then save."
    active = run_state.active_run(data_dir)
    if active and run_state.run_alive(data_dir, active):
        return f'{active.get("label") or "An operation"} started from the app is running. Wait for it to finish.'
    return None


def _refuse_while_running(data_dir: Path) -> None:
    reason = operation_running(data_dir)
    if reason:
        raise InputError([reason])


# --- Exports ------------------------------------------------------------------------------------------------------


def _csv_rows(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return [{key: (value if value != "" else None) for key, value in row.items() if key is not None}
                for row in csv.DictReader(stream)]


def read_fixtures(data_dir: Path) -> Fixtures:
    """The fixtures listed for input by the last run: market lines, Q1 inputs, closing lines and manual results."""
    out = exports_dir(data_dir)
    market = {row["fixture_id"]: row for row in _csv_rows(out / "market_fixtures.csv") if row.get("fixture_id")}
    q1 = {row["fixture_id"]: row for row in _csv_rows(out / "q1_fixtures.csv") if row.get("fixture_id")}
    results = {row["fixture_key"]: row for row in _csv_rows(out / "results_queue.csv") if row.get("fixture_key")}
    closing = {row["fixture_id"]: row for row in _csv_rows(out / closing_lines.FIXTURES_FILE)
               if row.get("fixture_id")}
    return Fixtures(market, q1, results, closing)


def closing_open(fixture: Mapping, moment: datetime) -> str | None:
    """Why closing lines of a listed fixture cannot be typed at ``moment``, or None when they can."""
    try:
        tipoff = utc_datetime(str(fixture.get("tipoff_utc") or ""))
    except ValueError:
        return "Fixture has no verified tipoff"
    return closing_lines.window_error(tipoff, moment)


def _same(saved: Mapping, fixture: Mapping) -> bool:
    return all(str(saved.get(key) or "") == str(fixture.get(key) or "") for key in IDENTITY)


# --- Settings -------------------------------------------------------------------------------------------------------


def empty_settings() -> dict:
    return {block: dict.fromkeys(keys) for block, keys in SETTING_BLOCKS.items()}


def load_settings(data_dir: Path) -> dict:
    """Saved settings with every key; a blank value means the default."""
    stored = _read_json(inputs_dir(data_dir) / SETTINGS_FILE) or {}
    settings = empty_settings()
    for block, keys in SETTING_BLOCKS.items():
        values = stored.get(block) or {}
        settings[block].update({key: values.get(key) for key in keys})
    return settings


def settings_errors(settings: Mapping) -> list[str]:
    """The validators the control panel applies, run on each block."""
    from .control_panel import training_settings

    errors = []
    for label, check, block in (("Training", training_settings, "training"), ("Market", market_settings, "market"),
                                ("Q1", q1_settings, "q1"), ("Q1 gate", gate_settings, "q1"),
                                ("Link", _link_settings, "app")):
        try:
            check(dict(settings.get(block) or {}))
        except ValueError as error:
            errors.append(f"{label} settings: {error}")
    return errors


def _link_settings(values: Mapping) -> None:
    url = values.get("injury_report_url")
    if url is None:
        return
    if not isinstance(url, str) or not re.fullmatch(r"https://[^\s/]+\.[^\s]+", url) or len(url) > URL_LIMIT:
        raise ValueError(f"The injury report link must be an https:// address of at most {URL_LIMIT} characters")


def injury_report_url(settings: Mapping) -> str:
    """The saved injury report link, or the NBA's page when none is saved."""
    return (settings.get("app") or {}).get("injury_report_url") or INJURY_REPORT_URL


def save_settings(data_dir: Path, settings: Mapping, *, now: datetime | None = None) -> dict:
    _refuse_while_running(data_dir)
    clean = empty_settings()
    for block, keys in SETTING_BLOCKS.items():
        values = settings.get(block) or {}
        unknown = set(values) - set(keys)
        if unknown:
            raise InputError([f"Unknown {block} setting {sorted(unknown)[0]}"])
        clean[block].update({key: _blank(values.get(key)) for key in keys})
    errors = settings_errors(clean)
    if errors:
        raise InputError(errors)
    record = {"format": FORMAT, "saved_at_utc": _now(now), **clean}
    write_json(inputs_dir(data_dir) / SETTINGS_FILE, record)
    return record


def _blank(value: object) -> object:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    if isinstance(value, str):
        value = value.strip()
        return value or None
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


# --- Lines and flags per NBA date ---------------------------------------------------------------------------------


def _games_path(data_dir: Path, day: str) -> Path:
    if not DATE_FILE.fullmatch(day):
        raise ValueError("Select an NBA date")
    date.fromisoformat(day)
    return inputs_dir(data_dir) / GAMES / f"{day}.json"


def load_games(data_dir: Path, day: str) -> dict[str, dict]:
    """The saved rows of one NBA date by fixture ID."""
    record = _read_json(_games_path(data_dir, day)) or {}
    return {row["fixture_id"]: row for row in record.get("games") or [] if isinstance(row, dict) and row.get("fixture_id")}


def _note(value: object) -> str | None:
    value = _blank(value)
    return None if value is None else str(value)[:NOTE_LIMIT]


def _flag(value: object) -> str | None:
    return flag_value(_blank(value))


def flag_from_ticks(names: Iterable[str]) -> str:
    """The missing-core flag of a checked side: the number of ticked core players, stored as 0, 1 or 2+."""
    flag = flag_value(len(list(names)))
    assert flag is not None
    return flag


def _ticks(row: Mapping, side: str) -> tuple[bool, list[str] | None]:
    """Whether the absences of a side were checked, and the core players ticked out (None when not checked)."""
    names = row.get(f"{side}_out")
    if names is None or (isinstance(names, float) and math.isnan(names)):
        names = []
    if isinstance(names, str) or not isinstance(names, Iterable):
        raise ValueError(f"The {side} players out must be a list of names")
    names = [str(name).strip() for name in names]
    if any(not name or len(name) > 100 for name in names) or len(set(names)) != len(names):
        raise ValueError(f"The {side} players out must be distinct names")
    if len(names) > CORE_SIZE:
        raise ValueError(f"At most {CORE_SIZE} core players can be out per team")
    checked = row.get(f"{side}_checked")
    if checked not in (None, True, False):
        raise ValueError(f"Absences checked of the {side} team must be on or off")
    if not checked and not names:
        return False, None
    return True, names  # Ticking a player checks the side.


def save_games(data_dir: Path, day: str, rows: Iterable[Mapping], *, fixtures: Fixtures | None = None,
               now: datetime | None = None) -> dict:
    """Validate and save the typed values of one NBA date. Any invalid row means nothing is written.

    A blank line or flag keeps the stored value. Rows with no value are not saved. A
    priced or closing value equal to the saved one is kept when the listing or the closing window no longer holds the
    game, so closing lines can be added to a past date; the import submits listed games only.
    """
    _refuse_while_running(data_dir)
    path = _games_path(data_dir, day)
    fixtures = fixtures or read_fixtures(data_dir)
    try:
        previous = load_games(data_dir, day)
    except ValueError:
        previous = {}
    moment = now or datetime.now(UTC)
    stamp = _now(moment)
    errors, saved = [], []
    for row in rows:
        identifier = str(row.get("fixture_id") or "")
        label = f'{row.get("away_team_id") or "?"} @ {row.get("home_team_id") or "?"}'
        market_fixture, q1_fixture = fixtures.market.get(identifier), fixtures.q1.get(identifier)
        closing_fixture = fixtures.closing.get(identifier)
        values = {key: row.get(key) for key in IDENTITY}
        try:
            if values["game_date"] != day:
                raise ValueError("The row belongs to another NBA date")
            if not market_fixture and not q1_fixture and not closing_fixture:
                raise ValueError("Fixture is not listed in the fixture exports; run Daily Update")
            for fixture in (market_fixture, q1_fixture, closing_fixture):
                if fixture and not _same(values, fixture):
                    raise ValueError("Fixture date or teams differ from the fixture export")
            line = _blank(row.get("line"))
            values["line"] = market_line(line) if line is not None else None
            values["notes"] = _note(row.get("notes"))
            for side in ("home", "away"):
                flag = _flag(row.get(f"{side}_missing"))
                checked, names = _ticks(row, side)
                if checked:
                    derived = flag_from_ticks(names or [])
                    if flag is not None and flag != derived:
                        raise ValueError(f"The {side} flag {flag} does not match the {len(names or [])} core "
                                         "players ticked out")
                    flag = derived
                values[f"{side}_missing"] = flag
                values[f"{side}_checked"] = checked
                values[f"{side}_out"] = names
            for market in ("total", "home", "away"):
                values[f"{market}_line"] = q1_line(_blank(row.get(f"{market}_line")), market)
            values["q1_notes"] = _note(row.get("q1_notes"))
            kept = previous.get(identifier) or {}
            kept = kept if _same(kept, values) else {}
            if values["line"] not in (None, kept.get("line")) and not market_fixture:
                raise ValueError("Fixture is not listed for market lines")
            if not q1_fixture and any(values[name] not in (None, kept.get(name)) for name in Q1_FIELDS):
                raise ValueError("Q1 inputs cover regular-season games at a home venue only")
            for name in CLOSING_FIELDS:
                value = _blank(row.get(name))
                values[name] = None if value is None else closing_lines.closing_value(value, CLOSING_MARKET_OF[name])
            if any(values[name] not in (None, kept.get(name)) for name in CLOSING_FIELDS):
                if not closing_fixture:
                    raise ValueError("Closing lines are taken for games with a priced line, from tipoff for 7 days")
                problem = closing_open(closing_fixture, moment)
                if problem:
                    raise ValueError(problem)
        except (ValueError, TypeError) as error:
            errors.append(f"{label}: {error}")
            continue
        if any(values[name] is not None for name in (*LINE_FIELDS, *Q1_FIELDS, "q1_notes", *CLOSING_FIELDS)):
            for side in ("home", "away"):
                if not values[f"{side}_checked"]:
                    del values[f"{side}_checked"], values[f"{side}_out"]
            saved.append({**values, "saved_at_utc": stamp})
    if len({row["fixture_id"] for row in saved}) != len(saved):
        errors.append("Two rows refer to the same fixture")
    if errors:
        raise InputError(errors)
    record = {"format": FORMAT, "game_date": day, "saved_at_utc": stamp,
              "games": sorted(saved, key=lambda row: row["fixture_id"])}
    write_json(path, record)
    return record


def save_game(data_dir: Path, day: str, row: Mapping, *, fixtures: Fixtures | None = None,
              now: datetime | None = None) -> dict:
    """Save one game of a date, keeping the other saved games of the date as they are, with ``save_games``."""
    fixtures = fixtures or read_fixtures(data_dir)
    try:
        saved = load_games(data_dir, day)
    except ValueError as error:
        raise InputError([f"The saved inputs of {day} could not be read: {error}"]) from error
    identifier = str(row.get("fixture_id") or "")
    rows = [{key: value for key, value in other.items() if key != "saved_at_utc"}
            for key, other in saved.items() if key != identifier]
    return save_games(data_dir, day, [*rows, row], fixtures=fixtures, now=now)


# --- Manual final scores ------------------------------------------------------------------------------------------


def load_results(data_dir: Path) -> dict[str, dict]:
    """Saved manual scores by fixture key."""
    record = _read_json(inputs_dir(data_dir) / RESULTS_FILE) or {}
    return {row["fixture_key"]: row for row in record.get("results") or []
            if isinstance(row, dict) and row.get("fixture_key")}


def save_results(data_dir: Path, rows: Iterable[Mapping], *, fixtures: Fixtures | None = None,
                 now: datetime | None = None) -> dict:
    """Validate and save every manual score row; a row with both scores blank is removed."""
    _refuse_while_running(data_dir)
    fixtures = fixtures or read_fixtures(data_dir)
    stamp = _now(now)
    errors, saved = [], []
    for row in rows:
        key = str(row.get("fixture_key") or "")
        label = f'{row.get("away_team_id") or "?"} @ {row.get("home_team_id") or "?"} ({row.get("game_date") or "?"})'
        home, away = _blank(row.get("home_score")), _blank(row.get("away_score"))
        if home is None and away is None:
            continue
        try:
            queued = fixtures.results.get(key)
            if queued is None:
                raise ValueError("Fixture is not in the results queue export")
            identity = {name: queued.get(name) for name in RESULT_IDENTITY}
            if any(str(row.get(name) or "") != str(identity[name] or "") for name in RESULT_IDENTITY):
                raise ValueError("Fixture identity differs from the results queue export")
            if fixture_key(identity) != key:
                raise ValueError("Fixture identity differs from its fixture key")
            scores = manual_scores({"home_score": home, "away_score": away})
        except (ValueError, TypeError) as error:
            errors.append(f"{label}: {error}")
            continue
        saved.append({**identity, "fixture_key": key, "home_score": scores[0], "away_score": scores[1],
                      "saved_at_utc": stamp})
    if errors:
        raise InputError(errors)
    record = {"format": FORMAT, "saved_at_utc": stamp, "results": sorted(saved, key=lambda row: row["fixture_key"])}
    write_json(inputs_dir(data_dir) / RESULTS_FILE, record)
    return record


# --- What the control panel reads ---------------------------------------------------------------------------------


def _cell(value: object) -> object:
    """A saved number as the import takes it: whole numbers as int."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _game_rows(data_dir: Path, fixtures: Mapping[str, dict]) -> list[tuple[dict, dict]]:
    """Saved rows whose fixture the export still lists with the same identity, in export order."""
    by_day: dict[str, dict[str, dict]] = {}
    pairs = []
    ordered = sorted(fixtures.values(), key=lambda row: (row.get("tipoff_utc") or "", row["fixture_id"]))
    for fixture in ordered:
        day = fixture.get("game_date") or ""
        if day not in by_day:
            try:
                by_day[day] = load_games(data_dir, day)
            except ValueError:
                by_day[day] = {}
        saved = by_day[day].get(fixture["fixture_id"])
        if saved and _same(saved, fixture):
            pairs.append((saved, fixture))
    return pairs


def read_app_inputs(data_dir: Path, request: Mapping | None = None) -> tuple[dict, list[dict], dict, dict]:
    """The saved inputs as the control panel dispatches them: ``(controls, entries, market, q1)``.

    ``controls`` holds the training settings, ``entries`` the manual scores, and ``market`` and ``q1`` their settings
    with one entry per typed row. Only fixtures the current exports list are submitted. The per-run parameters of
    ``request`` fill the operation keys.
    """
    settings = load_settings(data_dir)
    fixtures = read_fixtures(data_dir)
    controls = {**{key: settings["training"].get(key) for key in TRAINING_KEYS}, **dict.fromkeys(OPERATION_KEYS)}
    market_controls = {key: settings["market"].get(key) for key in MARKET_KEYS}
    q1_controls = {**{key: settings["q1"].get(key) for key in Q1_KEYS}, **dict.fromkeys(Q1_OPERATION_KEYS)}
    _apply_request(controls, q1_controls, request or {})

    market_entries = []
    for saved, _ in _game_rows(data_dir, fixtures.market):
        if saved.get("line") is None:
            continue
        market_entries.append({**{key: saved[key] for key in IDENTITY}, "line": _cell(saved["line"]),
                               "notes": saved.get("notes"), "row": len(market_entries) + 1})
    q1_entries = []
    for saved, _ in _game_rows(data_dir, fixtures.q1):
        if all(saved.get(name) is None for name in Q1_FIELDS):
            continue
        q1_entries.append({**{key: saved[key] for key in IDENTITY},
                           **{name: _cell(saved.get(name)) for name in Q1_FIELDS},
                           "notes": saved.get("q1_notes"), "row": len(q1_entries) + 1})
    entries = []
    for key, saved in sorted(load_results(data_dir).items()):
        queued = fixtures.results.get(key)
        if queued is None or any(str(saved.get(name) or "") != str(queued.get(name) or "") for name in RESULT_IDENTITY):
            continue
        entries.append({**{name: saved.get(name) for name in RESULT_IDENTITY},
                        "home_score": saved.get("home_score"), "away_score": saved.get("away_score"),
                        "fixture_key": key})
    return (controls, entries, {"controls": market_controls, "entries": market_entries},
            {"controls": q1_controls, "entries": q1_entries})


def read_closing_entries(data_dir: Path) -> list[dict]:
    """Saved closing lines of the fixtures the closing listing still holds, one entry per fixture and market."""
    entries = []
    for saved, _ in _game_rows(data_dir, read_fixtures(data_dir).closing):
        for name in CLOSING_FIELDS:
            if saved.get(name) is not None:
                entries.append({**{key: saved[key] for key in IDENTITY}, "market": CLOSING_MARKET_OF[name],
                                "line": _cell(saved[name]), "row": len(entries) + 1})
    return entries


def _apply_request(controls: dict, q1_controls: dict, request: Mapping) -> None:
    operation = request.get("operation")
    values = request.get("values") or {}
    if operation == "model-q1" or (operation == "resolve" and values.get("target") == "q1"):
        target = q1_controls
    elif operation in ("fit-q1", "train-q1"):
        target = q1_controls
    else:
        target = controls
    for key in OPERATION_KEYS:
        if values.get(key) not in (None, "") and key in target:
            target[key] = values[key]


# --- Per-run requests ---------------------------------------------------------------------------------------------


def read_request(path: Path) -> dict:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"The operation request could not be read: {error}") from None
    if not isinstance(value, dict) or value.get("format") != FORMAT:
        raise ValueError("The operation request is not a format 1 request")
    return value


def _registered(data_dir: Path, file: str) -> list[dict]:
    return _csv_rows(exports_dir(data_dir) / file)


def request_errors(data_dir: Path, request: Mapping, *, today: date | None = None) -> list[str]:
    """Check a per-run request against the operation's fields and the registry and conflict exports."""
    from .control_panel import OPERATIONS

    operation = request.get("operation")
    if operation not in OPERATIONS:
        return [f"Unknown operation {operation!r}"]
    values = request.get("values") or {}
    if not isinstance(values, dict):
        return ["Request values must be an object"]
    allowed = REQUEST_FIELDS.get(operation, ())
    errors = [f"{operation} does not take {key}" for key in sorted(values) if key not in allowed]
    if any(not isinstance(value, str) for value in values.values()):
        errors.append("Request values must be text")
        return errors
    confirmation = request.get("confirmation")
    if confirmation not in (None, CONFIRMATION_WORDS.get(operation)):
        errors.append(f"{operation} takes no confirmation word" if operation not in CONFIRMATION_WORDS
                      else f"Type {CONFIRMATION_WORDS[operation]} to confirm")
    reason = values.get("reason", "")
    if len(reason) > REASON_LIMIT:
        errors.append(f"The reason must be at most {REASON_LIMIT} characters")
    if operation in ("model", "model-q1", "resolve") and not reason.strip():
        errors.append("Enter a reason")
    if "recipe" in values and operation == "train-ensemble" and values["recipe"] not in RECIPES:
        errors.append("Select the five-member or the four-member recipe")
    today = today or datetime.now(UTC).astimezone(LEAGUE_ZONE).date()
    if operation == "force":
        try:
            start, end = (date.fromisoformat(values.get(name, "")) for name in ("refresh_start", "refresh_end"))
        except ValueError:
            errors.append("Enter complete start and end dates")
        else:
            if start > end:
                errors.append("The start date must not be after the end date")
            if end > today:
                errors.append("The end date must not be in the future")
    if operation == "model":
        model = values.get("model_id", "")
        # An ensemble can be chosen only while its gate passed (Eligible); a Ridge candidate while it is not active.
        known = {row["model_version"] for row in _registered(data_dir, "model_registry.csv")
                 if row.get("model_version") and str(row.get("is_active")) not in ("1", "True", "true")
                 and (row.get("status") == "Eligible" if ENSEMBLE_ID.fullmatch(row["model_version"])
                      else row.get("status") != "Active ensemble")}
        if model not in known and model not in FULL_ROLLBACK:
            errors.append("Select a registered model that is not active, ROLLBACK, ROLLBACK SHADOW or "
                          "ROLLBACK SHADOW WITHOUT Q1")
    if operation == "model-q1":
        model = values.get("model_id", "")
        known = {row["model_version"] for row in _registered(data_dir, "q1_model_registry.csv")
                 if row.get("model_version") and str(row.get("is_active")) not in ("1", "True", "true")}
        if model not in known and model not in Q1_ROLLBACK:
            errors.append("Select a registered Q1 model that is not active, or ROLLBACK")
    if operation == "resolve":
        target = values.get("target")
        conflict = values.get("conflict_id", "")
        preference = values.get("conflict_preference", "")
        if target == "full":
            open_ids = {row["conflict_id"] for row in _registered(data_dir, "result_conflicts.csv") if row.get("conflict_id")}
            preferences = FULL_PREFERENCES
        elif target == "q1":
            open_ids = {row["conflict_id"] for row in _registered(data_dir, "q1_results.csv") if row.get("conflict_id")}
            preferences = Q1_PREFERENCES
        else:
            return [*errors, 'Select a full-game or Q1 conflict ("full" or "q1")']
        if conflict not in open_ids:
            errors.append("Select an open conflict from the conflict export")
        if preference not in preferences:
            errors.append(f"Select {' or '.join(preferences)}")
    return errors


def validate_request(data_dir: Path, request: Mapping, *, today: date | None = None) -> dict:
    errors = request_errors(data_dir, request, today=today)
    if errors:
        raise InputError(errors)
    return dict(request)
