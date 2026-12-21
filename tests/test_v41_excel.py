import base64
import csv
import hashlib
import json
import re
import shutil
import subprocess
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
    MARKET_COLUMNS,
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


def _defined_names(package: ZipFile) -> list[str]:
    return [name.attrib["name"] for name in ET.fromstring(package.read("xl/workbook.xml")).findall(".//{*}definedName")]


def test_v41_demo_adds_only_market_sheets_and_keeps_every_v40_table():
    with ZipFile(V40_DEMO) as original, ZipFile(DEMO) as demo:
        assert _sheet_names(demo) - _sheet_names(original) == V41_SHEETS
        assert not _sheet_names(original) - _sheet_names(demo)
        assert not {name for name in _sheet_names(demo) if name.startswith("Q1 ")}
        before, after = _tables(original), _tables(demo)
        assert {name: headers for name, headers in after.items() if name in before} == before
        assert set(after) - set(before) == V41_TABLES
        assert after["V41MarketLines"][:6] == ["Fixture ID", "NBA Date", "Away", "Home", "Market Total Line", "Notes"]
        assert not [name for name in _defined_names(demo) if name.startswith(("V42", "Q1"))]
        assert set(_defined_names(demo)) - set(_defined_names(original)) >= {"V41DefaultOdds"}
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
        assert b"Q1 " not in strings and b"bdl:" not in strings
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


@pytest.mark.skipif(shutil.which("powershell.exe") is None, reason="Windows PowerShell is required")
def test_v41_queries_select_the_market_export_columns_and_mark_the_robust_pricing_additions():
    script = r"""
$ErrorActionPreference = 'Stop'
foreach ($name in 'workbook_v32','queries_v32','queries_v40','queries_v41') {
    . (Join-Path (Join-Path (Get-Location) 'excel') ($name + '.ps1'))
}
$views = foreach ($view in $v41Views) {
    [pscustomobject]@{Name=$view.Name; File=$view.File; Names=@($view.Columns | ForEach-Object { ($_ -split '\|')[0] });
        Labels=@($view.Columns | ForEach-Object { ($_ -split '\|')[1] }); Added=@($view.Added);
        Legacy=@((Get-V41LegacyView $view).Columns | ForEach-Object { ($_ -split '\|')[0] })}
}
ConvertTo-Json @($views) -Depth 3 -Compress
"""
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    views = {view["Name"]: view for view in json.loads(_ps(shutil.which("powershell.exe"), "-EncodedCommand", encoded))}
    exact = {"V41MarketJournal": JOURNAL_COLUMNS, "V41MarketEvaluation": EVALUATION_COLUMNS,
             "V41MarketCalibration": CALIBRATION_COLUMNS, "V41MarketLadder": LADDER_COLUMNS}
    for name, columns in exact.items():
        assert sorted(views[name]["Names"]) == sorted(columns), name
    daily = views["V41DailySignals"]
    assert set(MARKET_COLUMNS) <= set(daily["Names"]) <= set(DAILY_ENSEMBLE_COLUMNS)
    for view in views.values():
        assert len(set(view["Labels"])) == len(view["Labels"]), view["Name"]
        assert set(view["Added"]) <= set(view["Names"]), view["Name"]
        assert view["Legacy"] == [name for name in view["Names"] if name not in view["Added"]], view["Name"]
    # The additions are exactly the robust-pricing and freshness columns of each export.
    assert set(daily["Added"]) == set(MARKET_COLUMNS[MARKET_COLUMNS.index("market_ev_robust"):])
    assert set(views["V41MarketJournal"]["Added"]) == set(JOURNAL_COLUMNS[JOURNAL_COLUMNS.index("ev_robust"):])
    assert set(views["V41MarketEvaluation"]["Added"]) == {"data_status", "method", "stale_excluded"}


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
        "market_ev_robust": 0.071, "market_fair_edge": 0.5, "market_bias": -0.9, "market_bias_s": 0.8,
        "market_bias_note": "", "market_method": "Robust bias v1",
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
        "ev_robust": 0.071, "method": "Robust bias v1", "shadow_method": "Calibration median", "shadow_tier": "A",
    }])
    write_csv(exports / EVALUATION_FILE, EVALUATION_COLUMNS, [
        {"data_status": "Fresh", "method": "As recorded", "window": "all", "segment": "All lines", "lines": 1,
         "settled": 1, "stale_excluded": 0, "wins": 1, "hit_rate": 1.0, "sample_note": "Small sample: 1 settled"},
        {"data_status": "Fresh", "method": "As recorded", "window": "all", "segment": "A", "lines": 1, "settled": 1,
         "wins": 1, "hit_rate": 1.0},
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
    $control = $Book.Worksheets.Item('Control Panel')
    if ($Book.Queries.Count -ne 25 -or $Book.Worksheets.Count -ne 29 -or $Book.Worksheets.Item('V41 Sources').Visible -ne 0 -or
        $table.ListRows.Count -ne 1 -or $lines.Range('A6').Value2 -or
        $lines.Range('A3').Value2 -cne 'No upcoming fixtures yet. Daily Update lists the games of the current NBA date here.' -or
        $Book.Worksheets.Item('Daily Ensemble Forecasts').Range('BB11').Value2 -ne '' -or
        $Book.Worksheets.Item('Daily Ensemble Forecasts').Range('BH10').Value2 -cne 'EV robust' -or
        $Book.Worksheets.Item('Ensemble Forecast').Range('A35').Value2 -cne 'EV robust' -or
        $control.Range('N20').Value2 -ne 1.85 -or
        $Book.Worksheets.Item('Market Evaluation').Range('A3').Value2 -cne
            'No settled market lines yet. Enter lines in Market Lines and run Import Market Lines.') {
        throw 'Missing market exports should leave the v4.1 views empty and ready for the first import.'
    }
    if (@($Book.Names | Where-Object { $_.Name -ceq 'V41InputDaysAhead' }).Count -or
        $Book.Names.Item('V41BiasMinGames').RefersTo -cne '=''Control Panel''!$N$30' -or
        $Book.Names.Item('V41BiasCredibleLevel').RefersTo -cne '=''Control Panel''!$N$31' -or
        $control.Range('N30').Value2 -ne 30 -or $control.Range('N31').Value2 -ne 0.9 -or
        $control.Range('N30').Validation.Type -ne 1 -or $control.Range('N31').Validation.Type -ne 2 -or
        $control.Range('J18').Value2 -cne 'Team Box Score Freshness' -or $control.Range('J29').Value2 -cne 'Stale Market Lines') {
        throw 'The bias settings and the freshness and stale-line status rows are missing from the Control Panel.'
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
    $control = $Book.Worksheets.Item('Control Panel')
    $control.Range('N20').Value2 = [double]1.9
    $control.Range('N30').Value2 = [double]40
    $control.Range('N31').Value2 = [double]0.8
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
                $daily.Range('BD' + $row).Value2 -ne 0.5 -or $daily.Range('BF' + $row).Value2 -cne 'OVER' -or
                $daily.Range('BH' + $row).Value2 -ne 0.071 -or $daily.Range('BK' + $row).Value2 -ne -0.9 -or
                $daily.Range('BL' + $row).Value2 -ne 0.8 -or $daily.Range('BN' + $row).Value2 -cne '5/5' -or
                $daily.Range('BO' + $row).Value2 -cne 'A' -or $daily.Range('BP' + $row).Value2 -cne '' -or
                $daily.Range('BQ' + $row).Value2 -cne 'Priced' -or $daily.Range('BR' + $row).Value2 -cne 'Robust bias v1' -or
                $daily.Range('BO' + $row).DisplayFormat.Interior.Color -ne 0xDAF3E2) {
                throw 'The daily market block is not aligned with its fixture.'
            }
        } elseif ($daily.Range('BB' + $row).Value2 -ne '' -or $daily.Range('BO' + $row).Value2 -ne '') {
            throw 'A fixture without a stored line shows market values.'
        }
    }
    if (!$found) { throw 'The upcoming fixture is missing from the daily view.' }
    $forecast = $Book.Worksheets.Item('Ensemble Forecast')
    if ($forecast.Range('N31').Value2 -cne 'test:upcoming' -or $forecast.Range('B32').Value2 -ne 221.5 -or
        $forecast.Range('D32').Value2 -ne 1.9 -or $forecast.Range('J34').Value2 -cne 'A' -or
        $forecast.Range('H34').Value2 -cne '5/5' -or $forecast.Range('B35').Value2 -ne 0.071 -or
        $forecast.Range('F35').Value2 -ne -0.9 -or $forecast.Range('J35').Value2 -cne 'Robust bias v1' -or
        $forecast.Range('A42').Value2 -ne 220 -or
        $forecast.Range('G43').Value2 -cne 'Fair line, rounded' -or $forecast.Range('A45').Value2) {
        throw 'The single-game market details or ladder are incorrect.'
    }
    $journal = $Book.Worksheets.Item('Market Journal').ListObjects.Item('V41MarketJournal')
    $evaluation = $Book.Worksheets.Item('Market Evaluation')
    if ($journal.ListRows.Count -ne 1 -or
        $journal.ListColumns.Item('Fixture ID').DataBodyRange.Cells.Item(1,1).Value2 -cne 'test:upcoming' -or
        $evaluation.ListObjects.Item('V41MarketEvaluation').ListRows.Count -ne 2 -or
        !([string]$evaluation.Range('A3').Value2).StartsWith('Hit rates show Wilson') -or
        $evaluation.Range('A7').Value2 -cne 'Fresh' -or $evaluation.Range('B7').Value2 -cne 'As recorded' -or
        $Book.Worksheets.Item('Control Panel').Range('N20').Value2 -ne 1.9 -or
        $Book.Worksheets.Item('Control Panel').Range('N30').Value2 -ne 40 -or
        $Book.Worksheets.Item('Control Panel').Range('N31').Value2 -ne 0.8) {
        throw 'Market Journal, Market Evaluation or the saved market settings did not refresh as expected.'
    }
}
"""
# A v4.1 workbook built before robust pricing: a typed line and a changed setting, before the first sync.
TYPE_LEGACY = r"""
$ErrorActionPreference = 'Stop'
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
. $request.helper
Invoke-V32Native $request.workbook {
    param($Book, $Excel)
    $sheet = $Book.Worksheets.Item('Market Lines')
    if ($sheet.Range('A7').Value2 -cne 'test:upcoming' -or $Book.Names.Item('V41InputDaysAhead').RefersTo -cne
        '=''Control Panel''!$N$30' -or @($Book.Names | Where-Object { $_.Name -ceq 'V41BiasMinGames' }).Count) {
        throw 'The workbook built before robust pricing has an unexpected layout.'
    }
    $sheet.Range('E7').Value2 = [double]221.5
    $sheet.Range('F7').Value2 = 'kept note'
    $Book.Worksheets.Item('Control Panel').Range('N23').Value2 = [double]12
}
"""
CHECK_UPGRADED = r"""
$ErrorActionPreference = 'Stop'
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
. $request.helper
. (Join-Path (Split-Path -Parent $request.helper) 'queries_v32.ps1')
. (Join-Path (Split-Path -Parent $request.helper) 'queries_v40.ps1')
. (Join-Path (Split-Path -Parent $request.helper) 'queries_v41.ps1')
Invoke-V32Native $request.workbook {
    param($Book, $Excel)
    $Excel.Calculate()
    $lines = $Book.Worksheets.Item('Market Lines')
    $control = $Book.Worksheets.Item('Control Panel')
    $daily = $Book.Worksheets.Item('Daily Ensemble Forecasts')
    if ((Get-V41Layout $Book $request.exports) -cne 'Current' -or $lines.Range('E7').Value2 -ne 221.5 -or
        $lines.Range('F7').Value2 -cne 'kept note' -or $control.Range('N23').Value2 -ne 12 -or
        $control.Range('N30').Value2 -ne 30 -or $control.Range('J30').Value2 -cne 'Bias minimum games' -or
        $daily.Range('BH10').Value2 -cne 'EV robust' -or $daily.Range('BS10').Value2 -cne 'Bias note' -or
        $Book.Worksheets.Item('Ensemble Forecast').Range('A41').Value2 -cne 'Line' -or
        $Book.Worksheets.Item('Market Evaluation').Range('A6').Value2 -cne 'Data' -or
        $Book.Worksheets.Item('Market Journal').Range('AW:AW').EntireColumn.Hidden -ne $true) {
        throw 'The sync did not add the robust pricing layout while keeping typed lines and settings.'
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


# A stand-in for the retired v4.2 layout: the Q1 sheets, eight V42 queries and names, and the Control Panel, Guide
# and Changelog blocks that the v4.2 builder added to a v4.1 workbook. Q1 points now have their own workbook.
MAKE_V42_LAYOUT = r"""
$ErrorActionPreference = 'Stop'
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
. $request.helper
. (Join-Path (Split-Path -Parent $request.helper) 'queries_v32.ps1')
Invoke-V32Native $request.workbook {
    param($Book, $Excel)
    $after = $Book.Worksheets.Item('Market Journal')
    foreach ($name in 'Q1 Inputs','Q1 Forecasts','Q1 Scenarios','Q1 Journal','Q1 Evaluation') {
        $sheet = $Book.Worksheets.Add([Type]::Missing, $after)
        $sheet.Name = $name
        $after = $sheet
    }
    $sources = $Book.Worksheets.Add([Type]::Missing, $Book.Worksheets.Item($Book.Worksheets.Count))
    $sources.Name = 'Q1 Sources'
    $column = 1
    foreach ($name in 'V42Q1Forecasts','V42Q1Scenarios','V42Q1Ladder','V42Q1CorePlayers','V42Q1Journal',
                      'V42Q1PointEvaluation','V42Q1MarketEvaluation','V42Q1Results') {
        $anchor = $sources.Cells.Item(1, $column).Address($false, $false)
        Add-V32Query $Book @{Name=$name; Sheet='Q1 Sources'; Anchor=$anchor; File='q1.csv'; Columns=@('fixture_id|Fixture ID')} ''
        $column += 3
    }
    $sources.Visible = 0
    $inputs = $Book.Worksheets.Item('Q1 Inputs')
    Set-V32Values ($inputs.Range('A5')) @('Fixture ID','NBA Date','Away','Home','Home Missing Core','Away Missing Core',
        'Q1 Total Line','Home Q1 Line','Away Q1 Line','Notes') -Across
    $table = $inputs.ListObjects.Add(1, $inputs.Range('A5:J6'), [Type]::Missing, 1)
    $table.Name = 'V42Q1Inputs'
    $inputs.Range('A6:F6').NumberFormat = '@'
    Set-V32Values ($inputs.Range('A6')) @('test:upcoming','2026-03-04','NYK','BOS','1','0') -Across
    $inputs.Range('G6').Value2 = [double]54.5
    Protect-V32Results $inputs
    $control = $Book.Worksheets.Item('Control Panel')
    $control.Range('S:S').ColumnWidth = 3
    $control.Range('T:W').ColumnWidth = 9
    $control.Range('X:AB').ColumnWidth = 12
    Set-V32Band ($control.Range('T4:AB4')) 'Q1 points (first quarter)'
    $control.Range('T5:AB5').Merge()
    $control.Range('T5').Value2 = '15  Import Q1 Inputs records the flags and lines typed in Q1 Inputs.'
    $null = $control.Hyperlinks.Add($control.Range('T7'), '', "'Q1 Inputs'!A1", [Type]::Missing, 'Q1 Inputs')
    Set-V32Band ($control.Range('T9:AB9')) 'Q1 settings'
    $names = @('V42Q1DefaultOdds','V42Q1TierAEv','V42Q1TierBEv','V42Q1RequireConfirmed','V42Q1ConflictId',
               'V42Q1ConflictPreference')
    for ($i = 0; $i -lt $names.Count; $i++) {
        $row = $i + 10
        $control.Range("T${row}:W${row}").Merge()
        $control.Range("T$row").Value2 = $names[$i]
        $control.Range("X$row").Interior.Color = $v32Input
        $null = $Book.Names.Add($names[$i], ('=''Control Panel''!$X${0}' -f $row))
        $control.Range("Y${row}:AB${row}").Merge()
    }
    $control.Range('X10').Value2 = [double]1.9
    Add-V32List ($control.Range('X13')) 'On,Off' 'On caps a line at PASS until both flags are entered.'
    $control.Range('X13').Value2 = 'On'
    $control.Range('T13:AB15').RowHeight = 30
    Set-V32Band ($control.Range('T17:AB17')) 'Q1 status'
    $control.Range('X18').Formula2 = '=IF(COUNTIF(V32ControlStatus[Item],T18)=0,"",INDEX(V32ControlStatus[Value],MATCH(T18,V32ControlStatus[Item],0)))'
    Add-V32Rule ($control.Range('X23:AB23')) '=AND(ISNUMBER($X$23),$X$23>0)' $v32Red
    $null = $Book.Names.Add('V42Q1Dates', '=''Q1 Forecasts''!$BK$5')
    $guide = $Book.Worksheets.Item('Guide')
    Set-V32Band ($guide.Range('A33:H33')) 'Q1 points (first quarter)'
    foreach ($row in 34..36) {
        $guide.Range("A${row}:H${row}").Merge()
        $guide.Range("A${row}:H${row}").WrapText = $true
        $guide.Range("A${row}:H${row}").RowHeight = 30
        $guide.Range("A$row").Value2 = '  Q1 guide line'
    }
    $change = $Book.Worksheets.Item('Changelog')
    Set-V32Band ($change.Range('A21:H21')) 'v4.2'
    $change.Range('A22:H22').Merge()
    $change.Range('A22:H22').RowHeight = 33
    $change.Range('A22').Value2 = '  Added first-quarter points.'
    if ($Book.Queries.Count -ne 33 -or $Book.Worksheets.Count -ne 35) { throw 'The v4.2 stand-in is incomplete.' }
}
"""


# The last commit before robust pricing. Its scripts build the workbooks that a sync must upgrade.
LEGACY_COMMIT = "fc6d233"


def _legacy_scripts(root: Path) -> Path:
    """The workbook scripts of LEGACY_COMMIT under root/excel, with root/outputs for the private workbooks they build."""
    if shutil.which("git") is None:
        pytest.skip("git is required to build a workbook from before robust pricing")
    root.mkdir(parents=True)
    archive = root / "legacy.zip"
    subprocess.run(["git", "archive", "--format=zip", "-o", str(archive), LEGACY_COMMIT, "excel"],
                   cwd=REPOSITORY, check=True, capture_output=True, timeout=60)
    with ZipFile(archive) as package:
        for name in package.namelist():
            if name.endswith(".ps1"):
                package.extract(name, root)
    (root / "outputs").mkdir()
    return root


def _run_script(powershell: str, script: str, workbook: Path, **extra: Path) -> None:
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    request = {"helper": str(REPOSITORY / "excel" / "workbook_v32.ps1"), "workbook": str(workbook),
               **{key: str(value) for key, value in extra.items()}}
    _ps(powershell, "-EncodedCommand", encoded, script_input=json.dumps(request))


def _sheet_paths(package: ZipFile) -> dict[str, str]:
    rels = {item.attrib["Id"]: item.attrib["Target"]
            for item in ET.fromstring(package.read("xl/_rels/workbook.xml.rels"))}
    key = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
    return {sheet.attrib["name"]: "xl/" + rels[sheet.attrib[key]].lstrip("/").removeprefix("xl/")
            for sheet in ET.fromstring(package.read("xl/workbook.xml")).findall(".//{*}sheet")}


def _layout(path: Path) -> dict:
    """The parts of a workbook that the v4.2 layout changed, in a comparable form."""
    with ZipFile(path) as package:
        workbook = ET.fromstring(package.read("xl/workbook.xml"))
        strings = [
            "".join(text.text or "" for text in item.findall(".//{*}t"))
            for item in ET.fromstring(package.read("xl/sharedStrings.xml")).findall("{*}si")
        ]
        layout = {
            "sheets": [(sheet.attrib["name"], sheet.attrib.get("state", "visible"))
                       for sheet in workbook.findall(".//{*}sheet")],
            "names": sorted((name.attrib["name"], name.attrib.get("localSheetId", ""), name.text or "")
                            for name in workbook.findall(".//{*}definedName")),
            "queries": sorted(re.search(r"Location=([^;]+);", item.find("{*}dbPr").attrib["connection"])[1]
                              for item in ET.fromstring(package.read("xl/connections.xml"))),
            "tables": _tables(package),
        }
        paths = _sheet_paths(package)
        for name in ("Control Panel", "Guide", "Changelog"):
            sheet = ET.fromstring(package.read(paths[name]))
            cells = {}
            for cell in sheet.findall(".//{*}c"):
                value = cell.findtext("{*}v")
                if cell.attrib.get("t") == "s" and value is not None:
                    value = strings[int(value)]
                if value is not None or cell.find("{*}f") is not None:
                    cells[cell.attrib["r"]] = (cell.findtext("{*}f"), value)
            layout[name] = {
                "rows": {row.attrib["r"]: row.attrib["ht"] for row in sheet.findall(".//{*}row")
                         if row.attrib.get("customHeight") == "1"},
                "columns": [(column.attrib["min"], column.attrib["max"], column.attrib["width"])
                            for column in sheet.findall(".//{*}col") if column.attrib.get("customWidth") == "1"],
                "merges": sorted(item.attrib["ref"] for item in sheet.findall(".//{*}mergeCell")),
                "links": sorted(item.attrib["ref"] for item in sheet.findall(".//{*}hyperlink")),
                "validations": sorted(item.attrib["sqref"] for item in sheet.findall(".//{*}dataValidation")),
                "rules": sorted(item.attrib["sqref"] for item in sheet.findall(".//{*}conditionalFormatting")),
                "cells": cells,
            }
        return layout


@pytest.mark.excel_com
@pytest.mark.skipif(sys.platform != "win32", reason="Windows desktop Excel COM is required")
def test_v41_bound_copy_keeps_typed_lines_refreshes_market_views_and_strips_a_v42_layout_in_desktop_excel():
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
            "controls": {"odds": 1.85, "a_ev": 0.05, "b_ev": 0.02, "max_range": 15, "bias_min_games": 30,
                         "credible_level": 0.9},
            "entries": [],
        }

        # A v4.2-layout workbook is refused by the sync and returned to the v4.1 layout by the builder.
        legacy = scratch / "v42-layout.xlsx"
        rebuilt = scratch / "v41-rebuilt.xlsx"
        shutil.copyfile(workbook, legacy)
        _sheet_script(powershell, MAKE_V42_LAYOUT, legacy)
        refused = subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
             "excel/sync_excel_v32.ps1", "-WorkbookPath", str(legacy), "-ExportsPath", str(exports)],
            cwd=REPOSITORY, capture_output=True, encoding="utf-8", errors="replace", timeout=180, check=False,
        )
        assert refused.returncode != 0 and "v4.2 layout with Q1 sheets" in refused.stdout + refused.stderr
        legacy_digest = hashlib.sha256(legacy.read_bytes()).digest()
        _ps(powershell, "-File", "excel/build_excel_v41.ps1", "-OutputPath", str(rebuilt),
            "-TemplatePath", str(legacy), "-DataDirectory", str(data))
        assert hashlib.sha256(legacy.read_bytes()).digest() == legacy_digest
        expected, actual = _layout(workbook), _layout(rebuilt)
        for part in expected:
            assert actual[part] == expected[part], part

        def sync() -> None:
            _ps(powershell, "-File", "excel/sync_excel_v32.ps1", "-WorkbookPath", str(workbook), "-ExportsPath", str(exports))

        both = ("test:upcoming", "test:other")
        _slate(exports, available=True)
        _market_exports(exports, stored=None, issues=[], fixtures=both)
        sync()

        # A workbook built before robust pricing, with a typed line and the retired NBA dates setting: its first
        # sync rebuilds the market query sheets, keeps the line and settings and keeps the previous file.
        legacy_root = _legacy_scripts(scratch / "legacy")
        legacy_bound = legacy_root / "outputs" / "v40-bound.xlsx"
        shutil.copyfile(bound, legacy_bound)
        built = legacy_root / "outputs" / "v41-before.xlsx"
        _ps(powershell, "-File", str(legacy_root / "excel" / "build_excel_v41.ps1"), "-OutputPath", str(built),
            "-TemplatePath", str(legacy_bound), "-DataDirectory", str(data))
        before = scratch / "v41-before.xlsx"
        shutil.copyfile(built, before)
        _sheet_script(powershell, TYPE_LEGACY, before)
        _ps(powershell, "-File", "excel/sync_excel_v32.ps1", "-WorkbookPath", str(before), "-ExportsPath", str(exports))
        kept = list((scratch / "backups").glob("v41-before_before_robust_pricing_*.xlsx"))
        assert len(kept) == 1 and read_market_inputs(kept[0])["controls"]["bias_min_games"] is None
        _run_script(powershell, CHECK_UPGRADED, before, exports=exports)
        upgraded = read_market_inputs(before)
        assert upgraded["controls"] == {"odds": 1.85, "a_ev": 0.05, "b_ev": 0.02, "max_range": 12,
                                        "bias_min_games": 30, "credible_level": 0.9}
        assert [(row["fixture_id"], row["line"], row["notes"]) for row in upgraded["entries"]] == [
            ("test:upcoming", 221.5, "kept note")]
        expected, actual = _layout(workbook), _layout(before)
        for part in ("sheets", "names", "queries", "tables"):
            assert actual[part] == expected[part], part
        for part in ("rows", "columns", "merges", "links", "validations", "rules"):
            assert actual["Control Panel"][part] == expected["Control Panel"][part], part
        # A second sync finds the current layout and keeps no further copy.
        _ps(powershell, "-File", "excel/sync_excel_v32.ps1", "-WorkbookPath", str(before), "-ExportsPath", str(exports))
        assert len(list((scratch / "backups").glob("*.xlsx"))) == 1

        _sheet_script(powershell, TYPE_LINES, workbook)
        inputs = read_market_inputs(workbook)
        assert (inputs["controls"]["odds"], inputs["controls"]["bias_min_games"], inputs["controls"]["credible_level"]) == (
            1.9, 40, 0.8)
        assert [(row["fixture_id"], row["line"], row["notes"]) for row in inputs["entries"]] == [
            ("test:other", 230.5, None), ("test:upcoming", 221.5, "manual note"),
        ]
        issue = {"fixture_id": "test:other", "row": 6, "message": "Fixture date or teams differ from the verified schedule"}
        _market_exports(exports, stored=221.5, fixtures=both, issues=[issue])
        sync()
        _sheet_script(powershell, CHECK_MARKET, workbook)
        _market_exports(exports, stored=221.5, issues=[], fixtures=())
        sync()
        _sheet_script(powershell, CHECK_PRUNED, workbook)
        assert read_workbook_inputs(workbook) == original_inputs
