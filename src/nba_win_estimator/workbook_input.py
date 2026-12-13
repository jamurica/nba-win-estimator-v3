"""Read saved Excel controls and identity-bound result entries without recalculation."""

import posixpath
import re
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from pathlib import Path
from zipfile import ZipFile

CONTROL_NAMES = {
    "start_season": "V32TrainingStartSeason",
    "end_season": "V32TrainingEndSeason",
    "window": "V32TrainingWindow",
    "rolling_seasons": "V32RollingSeasons",
    "elo_variant": "V32EloVariant",
    "model_family": "V32ModelFamily",
    "review_after": "V32ReviewAfter",
    "train_after": "V32TrainAfter",
    "auto_train": "V32AutoTrain",
    "model_id": "V32SelectedModel",
    "reason": "V32OperationReason",
    "refresh_start": "V32RefreshStart",
    "refresh_end": "V32RefreshEnd",
    "conflict_id": "V32ConflictId",
    "conflict_preference": "V32ConflictPreference",
}
RESULT_TABLE = "V32ResultsInput"
RESULT_HEADERS = {
    "Fixture ID": "fixture_id",
    "NBA Date": "game_date",
    "Home": "home_team_id",
    "Away": "away_team_id",
    "Tipoff UTC": "tipoff_utc",
    "Home Score": "home_score",
    "Away Score": "away_score",
    "Fixture Key": "fixture_key",
}
MARKET_SHEET = "Market Lines"
MARKET_TABLE = "V41MarketLines"
MARKET_HEADERS = {
    "Fixture ID": "fixture_id",
    "NBA Date": "game_date",
    "Away": "away_team_id",
    "Home": "home_team_id",
    "Market Total Line": "line",
    "Notes": "notes",
}
MARKET_CONTROLS = {
    "odds": "V41DefaultOdds",
    "a_ev": "V41TierAEv",
    "b_ev": "V41TierBEv",
    "max_range": "V41TierMaxRange",
}
Q1_SHEET = "Q1 Inputs"
Q1_TABLE = "V42Q1Inputs"
Q1_HEADERS = {
    "Fixture ID": "fixture_id",
    "NBA Date": "game_date",
    "Away": "away_team_id",
    "Home": "home_team_id",
    "Home Missing Core": "home_missing",
    "Away Missing Core": "away_missing",
    "Q1 Total Line": "total_line",
    "Home Q1 Line": "home_line",
    "Away Q1 Line": "away_line",
    "Notes": "notes",
}
Q1_FIELDS = ("home_missing", "away_missing", "total_line", "home_line", "away_line")
# The Q1 Points Estimator workbook: its own Control Panel sheet, Q1P names and the Q1PInputs table.
Q1_WORKBOOK_SHEET = "Q1 Control Panel"
Q1_WORKBOOK_TABLE = "Q1PInputs"
Q1_WORKBOOK_CONTROLS = {
    "odds": "Q1PDefaultOdds",
    "a_ev": "Q1PTierAEv",
    "b_ev": "Q1PTierBEv",
    "require_confirmed": "Q1PRequireConfirmed",
    "min_games": "Q1PPromotionMinGames",
    "margin": "Q1PNonInferiorityMargin",
    "model_id": "Q1PSelectedModel",
    "reason": "Q1POperationReason",
    "conflict_id": "Q1PConflictId",
    "conflict_preference": "Q1PConflictPreference",
}
Q1_CONTROLS = {
    "odds": "V42Q1DefaultOdds",
    "a_ev": "V42Q1TierAEv",
    "b_ev": "V42Q1TierBEv",
    "require_confirmed": "V42Q1RequireConfirmed",
    "conflict_id": "V42Q1ConflictId",
    "conflict_preference": "V42Q1ConflictPreference",
}
_REL_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
_CELL = re.compile(r"([A-Z]+)([1-9][0-9]*)")
_CONTROL_REF = re.compile(r"=?'?Control Panel'?\!\$?([A-Z]+)\$?([1-9][0-9]*)")
_Q1_CONTROL_REF = re.compile(r"=?'?Q1 Control Panel'?\!\$?([A-Z]+)\$?([1-9][0-9]*)")
_INVALID = "A formula or error value"


def _column(number: int) -> str:
    labels = ""
    while number:
        number, remainder = divmod(number - 1, 26)
        labels = chr(65 + remainder) + labels
    return labels


def _column_number(label: str) -> int:
    number = 0
    for character in label:
        number = 26 * number + ord(character) - 64
    return number


def _rels(package: ZipFile, part: str) -> dict[str, str]:
    parent, filename = posixpath.split(part)
    path = posixpath.join(parent, "_rels", filename + ".rels")
    if path not in package.namelist():
        return {}
    return {
        row.get("Id"): (
            target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(parent, target))
        )
        for row in ET.fromstring(package.read(path))
        if row.get("TargetMode") != "External" and (target := row.get("Target"))
    }


def _flat_text(node: ET.Element) -> str:
    return "".join(part.text or "" for part in node.iterfind(".//{*}t"))


def _read_cells(sheet: ET.Element, strings: list[str]) -> dict[str, object]:
    cells = {}
    for cell in sheet.iterfind(".//{*}sheetData/{*}row/{*}c"):
        address = cell.get("r")
        kind = cell.get("t", "n")
        cached = cell.findtext("{*}v")
        if kind == "e" or cell.find("{*}f") is not None:
            cells[address] = _INVALID
        elif kind == "s" and cached is not None:
            cells[address] = strings[int(cached)]
        elif kind == "inlineStr":
            cells[address] = _flat_text(cell)
        elif kind == "n" and cached is not None:
            number = float(cached)
            cells[address] = int(number) if number.is_integer() else number
        elif kind == "b":
            cells[address] = _INVALID
        elif cached is not None:
            cells[address] = cached
    return cells


def excel_date(value: object) -> str:
    if type(value) is int and value > 60:
        return (date(1899, 12, 30) + timedelta(days=value)).isoformat()
    if isinstance(value, str):
        return date.fromisoformat(value.strip()).isoformat()
    raise ValueError("Enter a complete date")


def _parts(package: ZipFile) -> tuple[dict[str, str], list[str], dict[str, str]]:
    """Return sheet part paths by name, shared strings and workbook-level defined names."""
    manifest = ET.fromstring(package.read("xl/workbook.xml"))
    props = manifest.find("{*}workbookPr")
    if props is not None and props.get("date1904") in {"1", "true"}:
        raise ValueError("Daily workbook uses an unexpected Excel date system")
    relationships = _rels(package, "xl/workbook.xml")
    sheets = {row.get("name"): relationships[row.get(_REL_ID)]
              for row in manifest.iterfind(".//{*}sheets/{*}sheet")}
    strings = []
    if "xl/sharedStrings.xml" in package.namelist():
        strings = [_flat_text(row) for row in ET.fromstring(package.read("xl/sharedStrings.xml"))]
    named = {row.get("name"): row.text for row in manifest.iterfind(".//{*}definedName")
             if row.get("localSheetId") is None}
    return sheets, strings, named


def read_workbook_inputs(workbook: Path) -> tuple[dict, list[dict]]:
    """Return user-saved controls and only score rows with at least one entry."""
    with ZipFile(workbook) as package:
        sheets, strings, named = _parts(package)
        try:
            control = ET.fromstring(package.read(sheets["Control Panel"]))
            results_path = sheets["Results Input"]
        except KeyError:
            raise ValueError("Select the v3.2 daily workbook with Control Panel and Results Input") from None
        control_cells = _read_cells(control, strings)
        settings = {}
        for name, named_cell in CONTROL_NAMES.items():
            match = _CONTROL_REF.fullmatch(named.get(named_cell) or "")
            if not match:
                raise ValueError(f"Daily workbook is missing its control {named_cell}")
            settings[name] = control_cells.get("".join(match.groups()))
        entries = _results_rows(package, results_path, strings)
    return settings, entries


def read_market_inputs(workbook: Path) -> dict | None:
    """Return saved market controls and typed lines, or None for a workbook without Market Lines."""
    with ZipFile(workbook) as package:
        sheets, strings, named = _parts(package)
        if MARKET_SHEET not in sheets:
            return None
        controls = {}
        if "Control Panel" in sheets:
            control_cells = _read_cells(ET.fromstring(package.read(sheets["Control Panel"])), strings)
            for name, named_cell in MARKET_CONTROLS.items():
                match = _CONTROL_REF.fullmatch(named.get(named_cell) or "")
                controls[name] = control_cells.get("".join(match.groups())) if match else None
        cells, headings, rows = _table(package, sheets[MARKET_SHEET], strings, MARKET_TABLE, MARKET_SHEET,
                                       MARKET_HEADERS, f"{MARKET_SHEET} is missing the editable table {MARKET_TABLE}")
    entries = []
    for row in rows:
        entry = {target: cells.get(f"{headings[label]}{row}") for label, target in MARKET_HEADERS.items()}
        if entry["line"] in (None, ""):
            continue
        entry["row"] = row
        if entry["line"] == _INVALID:
            entry["entry_error"] = "The market total line is a formula or error value"
        if entry["notes"] == _INVALID:
            entry["notes"] = ""
        try:
            entry["game_date"] = excel_date(entry["game_date"])
        except (ValueError, OverflowError):
            entry["game_date"] = _INVALID
        entries.append(entry)
    return {"controls": controls, "entries": entries}


def read_q1_inputs(workbook: Path) -> dict | None:
    """Return saved Q1 controls and typed flags and lines, or None for a workbook without Q1 Inputs."""
    with ZipFile(workbook) as package:
        sheets, strings, named = _parts(package)
        if Q1_SHEET not in sheets:
            return None
        controls = {}
        if "Control Panel" in sheets:
            control_cells = _read_cells(ET.fromstring(package.read(sheets["Control Panel"])), strings)
            for name, named_cell in Q1_CONTROLS.items():
                match = _CONTROL_REF.fullmatch(named.get(named_cell) or "")
                controls[name] = control_cells.get("".join(match.groups())) if match else None
        cells, headings, rows = _table(package, sheets[Q1_SHEET], strings, Q1_TABLE, Q1_SHEET, Q1_HEADERS,
                                       f"{Q1_SHEET} is missing the editable table {Q1_TABLE}")
    return {"controls": controls, "entries": _q1_entries(cells, headings, rows)}


def read_q1_workbook(workbook: Path) -> dict:
    """Return the Q1 Points Estimator's saved controls and the typed flags and lines of its Q1 Inputs table."""
    with ZipFile(workbook) as package:
        sheets, strings, named = _parts(package)
        if Q1_WORKBOOK_SHEET not in sheets or Q1_SHEET not in sheets:
            raise ValueError("Select the Q1 Points Estimator workbook with the Q1 Control Panel and Q1 Inputs sheets")
        control_cells = _read_cells(ET.fromstring(package.read(sheets[Q1_WORKBOOK_SHEET])), strings)
        controls = {}
        for name, named_cell in Q1_WORKBOOK_CONTROLS.items():
            match = _Q1_CONTROL_REF.fullmatch(named.get(named_cell) or "")
            if not match:
                raise ValueError(f"Q1 workbook is missing its control {named_cell}")
            controls[name] = control_cells.get("".join(match.groups()))
        cells, headings, rows = _table(package, sheets[Q1_SHEET], strings, Q1_WORKBOOK_TABLE, Q1_SHEET, Q1_HEADERS,
                                       f"{Q1_SHEET} is missing the editable table {Q1_WORKBOOK_TABLE}")
    return {"controls": controls, "entries": _q1_entries(cells, headings, rows)}


def _q1_entries(cells: dict[str, object], headings: dict[str, str], rows: range) -> list[dict]:
    """Q1 input rows with at least one typed flag or line; formula and error cells are reported, not read."""
    entries = []
    for row in rows:
        entry = {target: cells.get(f"{headings[label]}{row}") for label, target in Q1_HEADERS.items()}
        if all(entry[name] in (None, "") for name in Q1_FIELDS):
            continue
        entry["row"] = row
        if any(entry[name] == _INVALID for name in Q1_FIELDS):
            entry["entry_error"] = "A Q1 flag or line is a formula or error value"
        if entry["notes"] == _INVALID:
            entry["notes"] = ""
        try:
            entry["game_date"] = excel_date(entry["game_date"])
        except (ValueError, OverflowError):
            entry["game_date"] = _INVALID
        entries.append(entry)
    return entries


def _table(package: ZipFile, path: str, strings: list[str], name: str, sheet_name: str,
           headers: dict[str, str], missing: str) -> tuple[dict[str, object], dict[str, str], range]:
    """Return a sheet's cached cells, the column letter of each table header and the data rows."""
    sheet = ET.fromstring(package.read(path))
    relationships = _rels(package, path)
    for link in sheet.iterfind(".//{*}tablePart"):
        table = ET.fromstring(package.read(relationships[link.get(_REL_ID)]))
        if table.get("name") == name:
            break
    else:
        raise ValueError(missing)
    start, end = (table.get("ref", "").split(":") + [""])[:2]
    first = _CELL.fullmatch(start)
    last = _CELL.fullmatch(end)
    if not first or not last:
        raise ValueError(f"{sheet_name} has an invalid table range")
    left = _column_number(first[1])
    headings = {
        column.get("name"): _column(left + index)
        for index, column in enumerate(table.iterfind(".//{*}tableColumn"))
    }
    if not set(headers) <= headings.keys():
        raise ValueError(f"{sheet_name} table headers are incomplete")
    return _read_cells(sheet, strings), headings, range(int(first[2]) + 1, int(last[2]) + 1)


def _results_rows(package: ZipFile, path: str, strings: list[str]) -> list[dict]:
    cells, headings, rows = _table(package, path, strings, RESULT_TABLE, "Results Input", RESULT_HEADERS,
                                   "Results Input is missing the editable results table")
    entries = []
    for row in rows:
        entry = {
            target: cells.get(f"{headings[label]}{row}")
            for label, target in RESULT_HEADERS.items()
        }
        if entry["home_score"] in (None, "") and entry["away_score"] in (None, ""):
            continue
        try:
            entry["game_date"] = excel_date(entry["game_date"])
        except (ValueError, OverflowError):
            entry["game_date"] = _INVALID
        entries.append(entry)
    return entries
