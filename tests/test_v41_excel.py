import csv
import hashlib
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
from zipfile import ZipFile
from zoneinfo import ZoneInfo

import pytest
from test_v32_excel_com import SAVE_MANUAL, _exports, _ps, _sheet_script
from test_v40_excel import _slate

from nba_win_estimator.forecast_ledger import write_csv
from nba_win_estimator.journal_views import RESULT_VIEW_COLUMNS
from nba_win_estimator.v40_daily_view import DAILY_ENSEMBLE_COLUMNS, DAILY_ENSEMBLE_FILE
from nba_win_estimator.v41_market import (
    CALIBRATION_COLUMNS,
    CALIBRATION_FILE,
    EVALUATION_COLUMNS,
    EVALUATION_FILE,
    FIXTURE_COLUMNS,
    FIXTURES_FILE,
    ISSUE_COLUMNS,
    ISSUES_FILE,
    JOURNAL_COLUMNS,
    JOURNAL_FILE,
    LADDER_COLUMNS,
    LADDER_FILE,
    MarketSettings,
    market_settings,
)
from nba_win_estimator.workbook_input import read_market_inputs, read_workbook_inputs

REPOSITORY = Path(__file__).resolve().parents[1]
V40_DEMO = REPOSITORY / "excel" / "NBA_Win_Estimator_v4.0.xlsx"
DEMO = REPOSITORY / "excel" / "NBA_Win_Estimator_v4.1.xlsx"
V41_SHEETS = {"Market Lines", "Market Journal", "Market Evaluation", "V41 Sources"}
V41_TABLES = {"V41MarketLines", "V41DailySignals", "V41MarketLadder", "V41MarketJournal", "V41MarketEvaluation",
              "V41MarketCalibration", "V41TotalCalibration"}
# Spill and implicit-intersection markers are operators rather than worksheet functions.
OPERATORS = {"ANCHORARRAY", "SINGLE"}


def _sheet_names(package: ZipFile) -> set[str]:
    return {sheet.attrib["name"] for sheet in ET.fromstring(package.read("xl/workbook.xml")).findall(".//{*}sheet")}


def _tables(package: ZipFile) -> dict[str, list[str]]:
    tables = {}
    for name in package.namelist():
        if re.fullmatch(r"xl/tables/table\d+\.xml", name):
            table = ET.fromstring(package.read(name))
            tables[table.attrib["displayName"]] = [column.attrib["name"] for column in table.findall(".//{*}tableColumn")]
    return tables


def _new_functions(package: ZipFile) -> set[str]:
    """Functions newer than Excel 2007, which the file format marks with the _xlfn prefix."""
    found = set()
    for name in package.namelist():
        if name == "xl/workbook.xml" or re.fullmatch(r"xl/worksheets/sheet\d+\.xml", name):
            text = package.read(name).decode("utf-8")
            found |= set(re.findall(r"_xlfn\.(?:_xlws\.)?([A-Z][A-Z0-9.]*)", text))
    return found - OPERATORS


def test_v41_demo_adds_market_sheets_and_keeps_every_v40_table():
    with ZipFile(V40_DEMO) as original, ZipFile(DEMO) as demo:
        assert _sheet_names(demo) - _sheet_names(original) == V41_SHEETS
        assert not _sheet_names(original) - _sheet_names(demo)
        before, after = _tables(original), _tables(demo)
        assert {name: headers for name, headers in after.items() if name in before} == before
        assert set(after) - set(before) == V41_TABLES
        assert after["V41MarketLines"][:6] == ["Fixture ID", "NBA Date", "Away", "Home", "Market Total Line", "Notes"]
        assert len(ET.fromstring(demo.read("xl/connections.xml"))) == 25
        assert not any(name.lower().endswith("vbaproject.bin") or name.startswith("xl/externalLinks/")
                       for name in demo.namelist())
        for name in demo.namelist():
            if name.endswith(".rels"):
                assert all(item.get("TargetMode") != "External" for item in ET.fromstring(demo.read(name))), name
        assert _new_functions(demo) <= _new_functions(original)
        assert "LAMBDA" not in _new_functions(demo)
        strings = demo.read("xl/sharedStrings.xml")
        assert b"Fictional late line" in strings and b"Demo retrospective" in strings
        assert b"bdl:" not in strings
        properties = ET.fromstring(demo.read("docProps/core.xml"))
        for field in ("creator", "lastModifiedBy"):
            assert properties.findtext("{*}" + field, "").strip() in ("", "NBA Win Estimator")


def test_v41_demo_market_lines_read_as_launcher_inputs():
    inputs = read_market_inputs(DEMO)
    assert market_settings(inputs["controls"]) == MarketSettings()
    assert [(row["fixture_id"], row["game_date"], row["line"]) for row in inputs["entries"]] == [
        ("SYNTH-01", "2026-01-15", 221.5), ("SYNTH-04", "2026-01-15", 231),
        ("SYNTH-02", "2026-01-16", 228.5), ("SYNTH-03", "2026-01-17", 219.5),
    ]
    assert all(row["fixture_id"].startswith("SYNTH-") and "entry_error" not in row for row in inputs["entries"])
    assert read_workbook_inputs(DEMO) == read_workbook_inputs(V40_DEMO)
    assert read_market_inputs(V40_DEMO) is None


def _read(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def _market_exports(exports: Path, *, stored: float | None, issues: list[dict], fixtures: tuple[str, ...]) -> None:
    """Write the files that the market step produces, as after an import of the line ``stored``."""
    zone = ZoneInfo("Europe/Warsaw")
    slate = {row["fixture_id"]: row for row in _read(exports / "ensemble_forecasts.csv")
             if row["row_type"] == "forecast" and row["variant"] == "Champion"}

    def poland(stamp: str) -> str:
        return datetime.fromisoformat(stamp).astimezone(zone).replace(tzinfo=None).isoformat(timespec="seconds")

    rows = []
    for fixture_id in fixtures:
        game = slate[fixture_id]
        line = stored if fixture_id == "test:upcoming" else None
        rows.append({
            **{key: game[key] for key in ("fixture_id", "game_date", "away_team_id", "home_team_id", "tipoff_utc")},
            "tipoff_pl": poland(game["tipoff_utc"]), "fixture_state": "scheduled", "stored_line": line,
            "revision": 1 if line else None, "tier": "A" if line else None,
            "status": "Stored r1: A" if line else "No line stored",
        })
    write_csv(exports / FIXTURES_FILE, FIXTURE_COLUMNS, rows)
    write_csv(exports / ISSUES_FILE, ISSUE_COLUMNS, issues)
    if stored is None:
        return
    game = slate["test:upcoming"]
    signal = {
        "market_line": stored, "market_odds": 1.9, "market_recorded_pl": poland(game["generated_at_utc"]),
        "market_edge": 4.5, "market_p_over": 0.61, "market_p_under": 0.39, "market_p_push": 0.0, "market_side": "OVER",
        "market_ev": 0.159, "market_min_odds": 1.6393, "market_fair_line": 222.0, "market_model_range": 6.0,
        "market_agree": 5, "market_tier": "A", "market_tier_reason": "EV and model agreement meet tier A",
        "market_status": "Priced", "market_paired_issued_pl": poland(game["generated_at_utc"]),
        "market_weighted_components": "M1, M2, M3, M4", "market_component_p_over": "M1 58.0%", "market_revision": 1,
    }
    daily = [{**row, **signal} if row["fixture_id"] == "test:upcoming" else row
             for row in _read(exports / DAILY_ENSEMBLE_FILE)]
    write_csv(exports / DAILY_ENSEMBLE_FILE, DAILY_ENSEMBLE_COLUMNS, daily)
    identity = {key: game[key] for key in ("fixture_id", "game_date", "away_team_id", "home_team_id")}
    write_csv(exports / LADDER_FILE, LADDER_COLUMNS, [
        {**identity, "offset": offset, "line": 222 + offset, "p_over": 0.6 - offset / 40, "p_under": 0.37 + offset / 40,
         "p_push": 0.03, "min_odds_over": 1.6, "min_odds_under": 2.6, "fair_line": 222.0, "market_line": stored}
        for offset in (-2, 0, 2)
    ])
    write_csv(exports / JOURNAL_FILE, JOURNAL_COLUMNS, [{
        **identity, "tipoff_pl": poland(game["tipoff_utc"]), "revision": 1, "recorded_pl": signal["market_recorded_pl"],
        "reason": "new", "late": "No", "line": stored, "odds_over": 1.9, "odds_under": 1.9, "status": "Priced",
        "tier": "A", "side": "OVER", "used_in_evaluation": "No", "evaluation_note": "Awaiting final", "line_id": "a" * 64,
    }])
    write_csv(exports / EVALUATION_FILE, EVALUATION_COLUMNS, [
        {"window": "all", "segment": "All lines", "lines": 1, "settled": 1, "wins": 1, "hit_rate": 1.0,
         "sample_note": "Small sample: 1 settled"},
        {"window": "all", "segment": "A", "lines": 1, "settled": 1, "wins": 1, "hit_rate": 1.0},
    ])
    write_csv(exports / CALIBRATION_FILE, CALIBRATION_COLUMNS, [])


CHECK_FIRST_RUN = r"""
$ErrorActionPreference = 'Stop'
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
. $request.helper
Invoke-V32Native $request.workbook {
    param($Book, $Excel)
    $Excel.Calculate()
    $lines = $Book.Worksheets.Item('Market Lines')
    $table = $lines.ListObjects.Item('V41MarketLines')
    if ($Book.Queries.Count -ne 25 -or $Book.Worksheets.Count -ne 29 -or $Book.Worksheets.Item('V41 Sources').Visible -ne 0 -or
        $table.ListRows.Count -ne 1 -or $lines.Range('A6').Value2 -or
        $lines.Range('A3').Value2 -cne 'No upcoming fixtures yet. Daily Update lists the next seven days here.' -or
        $Book.Worksheets.Item('Daily Ensemble Forecasts').Range('BB11').Value2 -ne '' -or
        $Book.Worksheets.Item('Control Panel').Range('N20').Value2 -ne 1.85 -or
        $Book.Worksheets.Item('Market Evaluation').Range('A3').Value2 -cne
            'No settled market lines yet. Enter lines in Market Lines and run Import Market Lines.') {
        throw 'Missing market exports should leave the v4.1 views empty and ready for the first import.'
    }
}
"""
TYPE_LINES = r"""
$ErrorActionPreference = 'Stop'
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
. $request.helper
Invoke-V32Native $request.workbook {
    param($Book, $Excel)
    $sheet = $Book.Worksheets.Item('Market Lines')
    $table = $sheet.ListObjects.Item('V41MarketLines')
    if (!$sheet.ProtectContents -or $table.ListRows.Count -ne 2 -or $sheet.Range('A6').Value2 -cne 'test:other' -or
        $sheet.Range('A7').Value2 -cne 'test:upcoming' -or $sheet.Range('A7').Locked -ne $true -or
        $sheet.Range('E7').Locked -ne $false -or $sheet.Range('F7').Locked -ne $false -or
        $sheet.Range('I7').Value2 -cne 'No line stored') {
        throw 'Market Lines should list upcoming fixtures with protected identities and editable lines.'
    }
    $sheet.Range('E6').Value2 = [double]230.5
    $sheet.Range('E7').Value2 = [double]221.5
    $sheet.Range('F7').Value2 = 'manual note'
    $Book.Worksheets.Item('Control Panel').Range('N20').Value2 = [double]1.9
}
"""
CHECK_MARKET = r"""
$ErrorActionPreference = 'Stop'
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
. $request.helper
Invoke-V32Native $request.workbook {
    param($Book, $Excel)
    $Excel.Calculate()
    $lines = $Book.Worksheets.Item('Market Lines')
    if ($lines.Range('E7').Value2 -ne 221.5 -or $lines.Range('F7').Value2 -cne 'manual note' -or
        $lines.Range('H7').Value2 -ne 221.5 -or $lines.Range('I7').Value2 -cne 'Stored r1: A' -or
        $lines.Range('E6').Value2 -ne 230.5 -or $lines.Range('H6').Value2 -or
        $lines.Range('I6').Value2 -cne 'Issue: Fixture date or teams differ from the verified schedule' -or
        $lines.Range('E6').DisplayFormat.Interior.Color -ne 0xD6EDFC -or
        $lines.Range('E7').DisplayFormat.Interior.Color -ne 0xDAF3E2 -or
        $lines.Range('I6').DisplayFormat.Interior.Color -ne 0xDDDDF8) {
        throw 'The sync changed typed lines or did not report stored lines and issues.'
    }
    $daily = $Book.Worksheets.Item('Daily Ensemble Forecasts')
    $found = $false
    foreach ($row in 11,12) {
        if ($daily.Range('AS' + $row).Value2 -ceq 'test:upcoming') {
            $found = $true
            if ($daily.Range('BB' + $row).Value2 -ne 221.5 -or $daily.Range('BC' + $row).Value2 -ne 4.5 -or
                $daily.Range('BE' + $row).Value2 -cne 'OVER' -or $daily.Range('BJ' + $row).Value2 -cne '5/5' -or
                $daily.Range('BK' + $row).Value2 -cne 'A' -or $daily.Range('BL' + $row).Value2 -cne '' -or
                $daily.Range('BM' + $row).Value2 -cne 'Priced' -or
                $daily.Range('BK' + $row).DisplayFormat.Interior.Color -ne 0xDAF3E2) {
                throw 'The daily market block is not aligned with its fixture.'
            }
        } elseif ($daily.Range('BB' + $row).Value2 -ne '' -or $daily.Range('BK' + $row).Value2 -ne '') {
            throw 'A fixture without a stored line shows market values.'
        }
    }
    if (!$found) { throw 'The upcoming fixture is missing from the daily view.' }
    $forecast = $Book.Worksheets.Item('Ensemble Forecast')
    if ($forecast.Range('N31').Value2 -cne 'test:upcoming' -or $forecast.Range('B32').Value2 -ne 221.5 -or
        $forecast.Range('D32').Value2 -ne 1.9 -or $forecast.Range('J34').Value2 -cne 'A' -or
        $forecast.Range('H34').Value2 -cne '5/5' -or $forecast.Range('A40').Value2 -ne 220 -or
        $forecast.Range('G41').Value2 -cne 'Fair line, rounded' -or $forecast.Range('A43').Value2) {
        throw 'The single-game market details or ladder are incorrect.'
    }
    $journal = $Book.Worksheets.Item('Market Journal').ListObjects.Item('V41MarketJournal')
    $evaluation = $Book.Worksheets.Item('Market Evaluation')
    if ($journal.ListRows.Count -ne 1 -or
        $journal.ListColumns.Item('Fixture ID').DataBodyRange.Cells.Item(1,1).Value2 -cne 'test:upcoming' -or
        $evaluation.ListObjects.Item('V41MarketEvaluation').ListRows.Count -ne 2 -or
        !([string]$evaluation.Range('A3').Value2).StartsWith('Hit rates show Wilson') -or
        $Book.Worksheets.Item('Control Panel').Range('N20').Value2 -ne 1.9) {
        throw 'Market Journal, Market Evaluation or the saved market settings did not refresh as expected.'
    }
}
"""
CHECK_PRUNED = r"""
$ErrorActionPreference = 'Stop'
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
. $request.helper
Invoke-V32Native $request.workbook {
    param($Book, $Excel)
    $lines = $Book.Worksheets.Item('Market Lines')
    if ($lines.ListObjects.Item('V41MarketLines').ListRows.Count -ne 1 -or $lines.Range('A6').Value2 -cne 'test:other' -or
        $lines.Range('E6').Value2 -ne 230.5 -or !$lines.ProtectContents -or
        $lines.Range('I6').Value2 -cne 'Issue: the fixture changed or left the schedule window. Clear this line.') {
        throw 'Imported lines outside the window should be pruned while lines never imported stay.'
    }
}
"""


@pytest.mark.excel_com
@pytest.mark.skipif(sys.platform != "win32", reason="Windows desktop Excel COM is required")
def test_v41_bound_copy_keeps_typed_lines_and_refreshes_market_views_in_desktop_excel():
    powershell = shutil.which("powershell.exe")
    if powershell is None:
        pytest.skip("Windows PowerShell is required for Excel COM")
    outputs = REPOSITORY / "outputs"
    outputs.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="v41_excel_test_", dir=outputs) as folder:
        scratch = Path(folder)
        data = scratch / "data"
        exports = data / "exports" / "current"
        _exports(exports)
        write_csv(exports / "results_queue.csv", RESULT_VIEW_COLUMNS, [{
            "fixture_id": "test:pending", "game_date": "2026-03-04", "home_team_id": "BOS", "away_team_id": "NYK",
            "tipoff_utc": "2026-03-05T00:30:00+00:00", "fixture_key": "a" * 64,
            "fixture_state": "scheduled", "result_status": "awaiting_result", "can_report": True,
        }])
        prior = scratch / "v32-synthetic.xlsx"
        bound = scratch / "v40-synthetic.xlsx"
        workbook = scratch / "v41-synthetic.xlsx"
        _ps(powershell, "-File", "excel/build_excel_v32.ps1", "-OutputPath", str(prior), "-DataDirectory", str(data))
        _sheet_script(powershell, SAVE_MANUAL, prior)
        original_inputs = read_workbook_inputs(prior)
        _ps(powershell, "-File", "excel/build_excel_v40.ps1", "-OutputPath", str(bound),
            "-TemplatePath", str(prior), "-DataDirectory", str(data))
        bound_digest = hashlib.sha256(bound.read_bytes()).digest()
        _ps(powershell, "-File", "excel/build_excel_v41.ps1", "-OutputPath", str(workbook),
            "-TemplatePath", str(bound), "-DataDirectory", str(data))
        assert hashlib.sha256(bound.read_bytes()).digest() == bound_digest
        _sheet_script(powershell, CHECK_FIRST_RUN, workbook)
        assert read_market_inputs(workbook) == {
            "controls": {"odds": 1.85, "a_ev": 0.05, "b_ev": 0.02, "max_range": 15}, "entries": [],
        }

        def sync() -> None:
            _ps(powershell, "-File", "excel/sync_excel_v32.ps1", "-WorkbookPath", str(workbook), "-ExportsPath", str(exports))

        _slate(exports, available=True)
        _market_exports(exports, stored=None, issues=[], fixtures=("test:upcoming", "test:other"))
        sync()
        _sheet_script(powershell, TYPE_LINES, workbook)
        inputs = read_market_inputs(workbook)
        assert inputs["controls"]["odds"] == 1.9
        assert [(row["fixture_id"], row["line"], row["notes"]) for row in inputs["entries"]] == [
            ("test:other", 230.5, None), ("test:upcoming", 221.5, "manual note"),
        ]
        _market_exports(exports, stored=221.5, fixtures=("test:upcoming", "test:other"), issues=[{
            "fixture_id": "test:other", "row": 6, "message": "Fixture date or teams differ from the verified schedule",
        }])
        sync()
        _sheet_script(powershell, CHECK_MARKET, workbook)
        _market_exports(exports, stored=221.5, issues=[], fixtures=())
        sync()
        _sheet_script(powershell, CHECK_PRUNED, workbook)
        assert read_workbook_inputs(workbook) == original_inputs
