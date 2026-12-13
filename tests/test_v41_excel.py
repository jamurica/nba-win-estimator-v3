import base64
import csv
import hashlib
import json
import re
import shutil
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
from zipfile import ZipFile
from zoneinfo import ZoneInfo

import pytest
from test_v32_excel_com import SAVE_MANUAL, _exports, _ps, _sheet_script
from test_v40_excel import _slate

from nba_win_estimator import q1_market
from nba_win_estimator.forecast_ledger import write_csv
from nba_win_estimator.journal_views import RESULT_VIEW_COLUMNS
from nba_win_estimator.q1_live import CORE_COLUMNS, CORE_FILE
from nba_win_estimator.q1_market import (
    MARKETS,
    Q1Settings,
    flag_value,
    q1_line,
    q1_settings,
)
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
from nba_win_estimator.workbook_input import (
    Q1_HEADERS,
    read_market_inputs,
    read_q1_inputs,
    read_workbook_inputs,
)

REPOSITORY = Path(__file__).resolve().parents[1]
V40_DEMO = REPOSITORY / "excel" / "NBA_Win_Estimator_v4.0.xlsx"
DEMO = REPOSITORY / "excel" / "NBA_Win_Estimator_v4.1.xlsx"
V41_SHEETS = {"Market Lines", "Market Journal", "Market Evaluation", "V41 Sources"}
V41_TABLES = {"V41MarketLines", "V41DailySignals", "V41MarketLadder", "V41MarketJournal", "V41MarketEvaluation",
              "V41MarketCalibration", "V41TotalCalibration"}
V42_SHEETS = {"Q1 Inputs", "Q1 Forecasts", "Q1 Scenarios", "Q1 Journal", "Q1 Evaluation", "Q1 Sources"}
V42_TABLES = {"V42Q1Inputs", "V42Q1Forecasts", "V42Q1Scenarios", "V42Q1Ladder", "V42Q1CorePlayers", "V42Q1Journal",
              "V42Q1PointEvaluation", "V42Q1MarketEvaluation", "V42Q1Results"}
Q1_EXPORTS = {
    q1_market.FORECAST_FILE: q1_market.FORECAST_COLUMNS, q1_market.SCENARIO_FILE: q1_market.SCENARIO_COLUMNS,
    q1_market.LADDER_FILE: q1_market.LADDER_COLUMNS, CORE_FILE: CORE_COLUMNS,
    q1_market.JOURNAL_FILE: q1_market.JOURNAL_COLUMNS, q1_market.POINT_FILE: q1_market.POINT_COLUMNS,
    q1_market.MARKET_FILE: q1_market.MARKET_COLUMNS, q1_market.RESULTS_FILE: q1_market.RESULT_COLUMNS,
}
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


def test_v41_demo_adds_market_and_q1_sheets_and_keeps_every_v40_table():
    with ZipFile(V40_DEMO) as original, ZipFile(DEMO) as demo:
        assert _sheet_names(demo) - _sheet_names(original) == V41_SHEETS | V42_SHEETS
        assert not _sheet_names(original) - _sheet_names(demo)
        before, after = _tables(original), _tables(demo)
        assert {name: headers for name, headers in after.items() if name in before} == before
        assert set(after) - set(before) == V41_TABLES | V42_TABLES
        assert after["V41MarketLines"][:6] == ["Fixture ID", "NBA Date", "Away", "Home", "Market Total Line", "Notes"]
        assert after["V42Q1Inputs"][:10] == list(Q1_HEADERS)
        assert len(ET.fromstring(demo.read("xl/connections.xml"))) == 33
        assert not any(name.lower().endswith("vbaproject.bin") or name.startswith("xl/externalLinks/")
                       for name in demo.namelist())
        for name in demo.namelist():
            if name.endswith(".rels"):
                assert all(item.get("TargetMode") != "External" for item in ET.fromstring(demo.read(name))), name
        assert _new_functions(demo) <= _new_functions(original)
        assert "LAMBDA" not in _new_functions(demo)
        strings = demo.read("xl/sharedStrings.xml")
        assert b"Fictional late line" in strings and b"Demo retrospective" in strings
        assert b"Fictional late input" in strings and b"Demo Q1 B0" in strings and b"Open conflict" in strings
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


def test_v42_demo_q1_inputs_read_as_valid_launcher_inputs():
    inputs = read_q1_inputs(DEMO)
    assert q1_settings(inputs["controls"]) == Q1Settings()
    assert inputs["controls"]["conflict_id"] is None and inputs["controls"]["conflict_preference"] is None
    assert [(row["fixture_id"], row["game_date"], row["home_missing"], row["away_missing"], row["total_line"],
             row["home_line"], row["away_line"]) for row in inputs["entries"]] == [
        ("SYNTH-01", "2026-01-15", "1", "0", 53.5, 27.5, None),
        ("SYNTH-04", "2026-01-15", None, None, 51, None, None),
        ("SYNTH-02", "2026-01-16", "0", "0", 56.5, None, None),
        ("SYNTH-03", "2026-01-17", "0", "2+", None, None, 25.5),
    ]
    for row in inputs["entries"]:
        assert row["fixture_id"].startswith("SYNTH-") and "entry_error" not in row
        assert {flag_value(row["home_missing"]), flag_value(row["away_missing"])} <= {None, "0", "1", "2+"}
        for market in MARKETS:
            q1_line(row[f"{market}_line"], market)
    assert read_q1_inputs(V40_DEMO) is None


@pytest.mark.skipif(shutil.which("powershell.exe") is None, reason="Windows PowerShell is required")
def test_v42_queries_select_exactly_the_q1_export_columns():
    script = r"""
$ErrorActionPreference = 'Stop'
foreach ($name in 'workbook_v32','queries_v32','queries_v40','queries_v41','queries_v42') {
    . (Join-Path (Join-Path (Get-Location) 'excel') ($name + '.ps1'))
}
$views = foreach ($view in $v42Views) {
    [pscustomobject]@{File=$view.File; Names=@($view.Columns | ForEach-Object { ($_ -split '\|')[0] });
        Labels=@($view.Columns | ForEach-Object { ($_ -split '\|')[1] })}
}
ConvertTo-Json @($views) -Depth 3 -Compress
"""
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    views = json.loads(_ps(shutil.which("powershell.exe"), "-EncodedCommand", encoded))
    assert {view["File"] for view in views} == set(Q1_EXPORTS)
    for view in views:
        assert sorted(view["Names"]) == sorted(Q1_EXPORTS[view["File"]]), view["File"]
        assert len(set(view["Labels"])) == len(view["Labels"]), view["File"]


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


def _q1_exports(exports: Path, *, stored: bool, issues: list[dict], fixtures: tuple[str, ...]) -> None:
    """Write the files that the Q1 step produces; ``stored`` follows an import of flags 1/0 and a 54.5 total line."""
    zone = ZoneInfo("Europe/Warsaw")
    slate = {row["fixture_id"]: row for row in _read(exports / "ensemble_forecasts.csv")
             if row["row_type"] == "forecast" and row["variant"] == "Champion"}

    def poland(stamp: str) -> str:
        return datetime.fromisoformat(stamp).astimezone(zone).replace(tzinfo=None).isoformat(timespec="seconds")

    game = slate["test:upcoming"]
    identity = {key: game[key] for key in ("fixture_id", "game_date", "away_team_id", "home_team_id")}
    through = (date.fromisoformat(game["game_date"]) - timedelta(days=1)).isoformat()
    rows = []
    for fixture_id in fixtures:
        mine = stored and fixture_id == "test:upcoming"
        rows.append({
            **{key: slate[fixture_id][key] for key in ("fixture_id", "game_date", "away_team_id", "home_team_id",
                                                      "tipoff_utc")},
            "tipoff_pl": poland(slate[fixture_id]["tipoff_utc"]), "fixture_state": "scheduled",
            "stored_home_missing": "1" if mine else None, "stored_away_missing": "0" if mine else None,
            "stored_total_line": 54.5 if mine else None, "revision": 1 if mine else None,
            "status": "Stored r1: flags 1/0 confirmed; total A" if mine else "No Q1 inputs stored",
            "home_core_players": "Core One, Core Two" if fixture_id == "test:upcoming" else "",
            "away_core_players": "Core Three" if fixture_id == "test:upcoming" else "",
        })
    write_csv(exports / q1_market.FIXTURES_FILE, q1_market.FIXTURE_COLUMNS, rows)
    write_csv(exports / q1_market.ISSUES_FILE, q1_market.ISSUE_COLUMNS, issues)
    write_csv(exports / CORE_FILE, CORE_COLUMNS, [
        {"fixture_id": "test:upcoming", "game_date": game["game_date"], "side": side, "team_id": team, "rank": rank,
         "athlete_name": name, "window_minutes": minutes, "window_games": 10, "window_start": "2026-01-01",
         "window_end": through, "core_source": "current season", "boxes_through": through}
        for side, team, rank, name, minutes in (("away", "NYK", 1, "Core Three", 33.0),
                                               ("home", "BOS", 1, "Core One", 35.5), ("home", "BOS", 2, "Core Two", 31.25))
    ])
    shift = (-0.36, 0.1) if stored else (0.0, 0.0)
    forecast = {
        **identity, "row_type": "game", "matchup": "NYK @ BOS", "tipoff_utc": game["tipoff_utc"],
        "tipoff_pl": poland(game["tipoff_utc"]), "source": "ensemble", "base_model_version": "v4-demo",
        "q1_model_version": "q1-test", "league_q1_share": 0.245, "b0_home": 27.0, "b0_away": 26.5, "b0_total": 53.5,
        "offsets_home": 27.0 + shift[0], "offsets_away": 26.5 + shift[1], "offsets_total": 53.5 + sum(shift),
        "home_missing": "1" if stored else None, "away_missing": "0" if stored else None,
        "flag_status": "confirmed" if stored else "unconfirmed", "forecast_issued_pl": poland(game["generated_at_utc"]),
    }
    if stored:
        forecast.update(input_revision=1, priced_variant="b0_offsets", signal_status="Priced", total_line=54.5,
                        total_edge=-1.26, total_p_over=0.43, total_p_push=0.0, total_side="UNDER", total_ev=0.0545,
                        total_min_odds=1.7544, total_fair_line=53.5, total_tier="A")
    write_csv(exports / q1_market.FORECAST_FILE, q1_market.FORECAST_COLUMNS, [
        {"row_type": "status", "game_date": game["game_date"], "message": "Synthetic Q1 fixture."}, forecast])
    write_csv(exports / q1_market.SCENARIO_FILE, q1_market.SCENARIO_COLUMNS, [
        {**{key: identity[key] for key in ("fixture_id", "game_date")}, "matchup": "NYK @ BOS", "home_missing": home,
         "away_missing": away, "home_q1": 27.0 - 0.4 * index, "away_q1": 26.5 - 0.3 * column,
         "total_q1": 53.5 - 0.4 * index - 0.3 * column, "source": "ensemble", "q1_model_version": "q1-test",
         "entered": "Yes" if stored and (home, away) == ("1", "0") else None}
        for index, home in enumerate(("0", "1", "2+")) for column, away in enumerate(("0", "1", "2+"))
    ])
    write_csv(exports / q1_market.LADDER_FILE, q1_market.LADDER_COLUMNS, [
        {**{key: identity[key] for key in ("fixture_id", "game_date")}, "matchup": "NYK @ BOS", "market": "Q1 total",
         "offset": offset, "line": 53.5 + offset, "p_over": 0.5 - offset / 20, "p_under": 0.5 + offset / 20,
         "p_push": 0.0, "min_odds_over": 2.0, "min_odds_under": 2.0, "fair_line": 53.5, "entered_line": 54.5,
         "priced_variant": "b0_offsets"}
        for offset in range(-3, 4)
    ] if stored else [])
    write_csv(exports / q1_market.JOURNAL_FILE, q1_market.JOURNAL_COLUMNS, [{
        **identity, "tipoff_pl": poland(game["tipoff_utc"]), "revision": 1, "recorded_pl": poland(game["generated_at_utc"]),
        "reason": "new", "late": "No", "home_missing": "1", "away_missing": "0", "flag_status": "confirmed",
        "odds": 1.9, "status": "Priced", "total_line": 54.5, "total_tier": "A", "total_side": "UNDER",
        "used_in_evaluation": "No", "evaluation_note": "Awaiting Q1 result", "input_id": "b" * 64,
    }] if stored else [])
    write_csv(exports / q1_market.POINT_FILE, q1_market.POINT_COLUMNS, [
        {"window": "all", "flag_group": "All", "target": "total", "games": 1, "observations": 1, "b0_mae": 1.5,
         "b0_rmse": 1.5, "b0_mse": 2.25, "b0_mean_error": -1.5, "line_observations": 0, "sample_note": "Small sample: 1"},
    ])
    write_csv(exports / q1_market.MARKET_FILE, q1_market.MARKET_COLUMNS, [
        {"window": "all", "market": "All", "flag_group": "All", "segment": "All lines", "lines": 1, "settled": 0,
         "pending": 1, "sample_note": "Small sample: 0"},
    ])
    write_csv(exports / q1_market.RESULTS_FILE, q1_market.RESULT_COLUMNS, [
        {"fixture_id": "test:past", "game_date": "2026-01-02", "matchup": "CHI @ MIA",
         "tipoff_pl": "2026-01-03T01:30:00", "balldontlie_home_q1": 30, "balldontlie_away_q1": 25,
         "espn_home_q1": 30, "espn_away_q1": 26, "q1_status": "Open conflict", "conflict_id": "c" * 64},
    ])


CHECK_FIRST_RUN = r"""
$ErrorActionPreference = 'Stop'
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
. $request.helper
Invoke-V32Native $request.workbook {
    param($Book, $Excel)
    $Excel.Calculate()
    $lines = $Book.Worksheets.Item('Market Lines')
    $table = $lines.ListObjects.Item('V41MarketLines')
    if ($Book.Queries.Count -ne 33 -or $Book.Worksheets.Count -ne 35 -or $Book.Worksheets.Item('V41 Sources').Visible -ne 0 -or
        $table.ListRows.Count -ne 1 -or $lines.Range('A6').Value2 -or
        $lines.Range('A3').Value2 -cne 'No upcoming fixtures yet. Daily Update lists the next seven days here.' -or
        $Book.Worksheets.Item('Daily Ensemble Forecasts').Range('BB11').Value2 -ne '' -or
        $Book.Worksheets.Item('Control Panel').Range('N20').Value2 -ne 1.85 -or
        $Book.Worksheets.Item('Market Evaluation').Range('A3').Value2 -cne
            'No settled market lines yet. Enter lines in Market Lines and run Import Market Lines.') {
        throw 'Missing market exports should leave the v4.1 views empty and ready for the first import.'
    }
    $q1 = $Book.Worksheets.Item('Q1 Inputs')
    if ($Book.Worksheets.Item('Q1 Sources').Visible -ne 0 -or !$q1.ProtectContents -or
        $q1.ListObjects.Item('V42Q1Inputs').ListRows.Count -ne 1 -or $q1.Range('A6').Value2 -or
        $q1.Range('A3').Value2 -cne 'No upcoming fixtures yet. Daily Update lists the next seven days here.' -or
        $Book.Worksheets.Item('Q1 Forecasts').Range('E5').Value2 -cne
            'No Q1 forecasts yet. Run 16 Fit Q1 Model once, then Daily Update.' -or
        $Book.Worksheets.Item('Q1 Forecasts').Range('A11').Value2 -ne '' -or
        $Book.Worksheets.Item('Q1 Scenarios').Range('B5').Value2 -cne 'No upcoming fixture with a Q1 forecast. Run Daily Update.' -or
        $Book.Worksheets.Item('Q1 Evaluation').Range('A3').Value2 -cne
            'No settled Q1 scores yet. Daily Update records Q1 finals from BALLDONTLIE and ESPN.' -or
        $Book.Worksheets.Item('Control Panel').Range('X10').Value2 -ne 1.85 -or
        $Book.Worksheets.Item('Control Panel').Range('X13').Value2 -cne 'On') {
        throw 'Missing Q1 exports should leave the v4.2 views empty and ready for the first import.'
    }
}
"""
TYPE_Q1 = r"""
$ErrorActionPreference = 'Stop'
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
. $request.helper
Invoke-V32Native $request.workbook {
    param($Book, $Excel)
    $sheet = $Book.Worksheets.Item('Q1 Inputs')
    $table = $sheet.ListObjects.Item('V42Q1Inputs')
    if (!$sheet.ProtectContents -or $table.ListRows.Count -ne 2 -or $sheet.Range('A6').Value2 -cne 'test:other' -or
        $sheet.Range('A7').Value2 -cne 'test:upcoming' -or $sheet.Range('A7').Locked -ne $true -or
        $sheet.Range('E7:J7').Locked -ne $false -or $sheet.Range('K7').Locked -ne $true -or
        $sheet.Range('L7').Value2 -cne 'No Q1 inputs stored' -or $sheet.Range('M7').Value2 -cne 'Core One, Core Two' -or
        $sheet.Range('N7').Value2 -cne 'Core Three' -or $sheet.Range('T7').Value2 -cne $sheet.Range('T6').Value2) {
        throw 'Q1 Inputs should list upcoming fixtures with protected identities, core players and editable inputs.'
    }
    $sheet.Range('E6').Value2 = '2+'
    $sheet.Range('E7').Value2 = '1'
    $sheet.Range('F7').Value2 = '0'
    $sheet.Range('G7').Value2 = [double]54.5
    $sheet.Range('J7').Value2 = 'q1 note'
    $Book.Worksheets.Item('Control Panel').Range('X10').Value2 = [double]1.9
}
"""
CHECK_Q1 = r"""
$ErrorActionPreference = 'Stop'
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
. $request.helper
Invoke-V32Native $request.workbook {
    param($Book, $Excel)
    $Excel.Calculate()
    $inputs = $Book.Worksheets.Item('Q1 Inputs')
    if ($inputs.Range('E7').Value2 -cne '1' -or $inputs.Range('F7').Value2 -cne '0' -or $inputs.Range('G7').Value2 -ne 54.5 -or
        $inputs.Range('J7').Value2 -cne 'q1 note' -or $inputs.Range('O7').Value2 -cne '1' -or
        $inputs.Range('P7').Value2 -cne '0' -or $inputs.Range('Q7').Value2 -ne 54.5 -or
        $inputs.Range('L7').Value2 -cne 'Stored r1: flags 1/0 confirmed; total A' -or
        $inputs.Range('E6').Value2 -cne '2+' -or $inputs.Range('O6').Value2 -or
        $inputs.Range('L6').Value2 -cne 'Issue: Fixture date or teams differ from the verified schedule' -or
        $inputs.Range('E6').DisplayFormat.Interior.Color -ne 0xD6EDFC -or
        $inputs.Range('E7').DisplayFormat.Interior.Color -ne 0xDAF3E2 -or
        $inputs.Range('G7').DisplayFormat.Interior.Color -ne 0xDAF3E2 -or
        $inputs.Range('L6').DisplayFormat.Interior.Color -ne 0xDDDDF8 -or !$inputs.ProtectContents -or
        !([string]$inputs.Range('A3').Value2).StartsWith('1 Q1 issue(s).')) {
        throw 'The sync changed typed Q1 inputs or did not report stored inputs and issues.'
    }
    $forecasts = $Book.Worksheets.Item('Q1 Forecasts')
    if ($forecasts.Range('C11').Value2 -cne 'NYK' -or $forecasts.Range('D11').Value2 -cne 'BOS' -or
        $forecasts.Range('E11').Value2 -cne '1' -or $forecasts.Range('G11').Value2 -cne 'confirmed' -or
        [Math]::Abs($forecasts.Range('M11').Value2 - 53.24) -gt 1e-9 -or $forecasts.Range('N11').Value2 -ne 54.5 -or
        $forecasts.Range('R11').Value2 -cne 'UNDER' -or $forecasts.Range('V11').Value2 -cne 'A' -or
        $forecasts.Range('V11').DisplayFormat.Interior.Color -ne 0xDAF3E2 -or $forecasts.Range('X11').Value2 -ne '' -or
        $forecasts.Range('BD11').Value2 -cne 'test:upcoming' -or $forecasts.Range('A12').Value2 -or
        $forecasts.Range('E5').Value2 -cne '1 game. Synthetic Q1 fixture.') {
        throw 'Q1 Forecasts did not show the priced Q1 line for the latest slate.'
    }
    $scenarios = $Book.Worksheets.Item('Q1 Scenarios')
    if ($scenarios.Range('Z4').Value2 -cne 'test:upcoming' -or [Math]::Abs($scenarios.Range('B11').Value2 - 53.1) -gt 1e-9 -or
        [Math]::Abs($scenarios.Range('N12').Value2 - 25.9) -gt 1e-9 -or
        $scenarios.Range('B11').DisplayFormat.Interior.Color -ne 0xDAF3E2 -or $scenarios.Range('A16').Value2 -cne 'Q1 total' -or
        $scenarios.Range('J20').Value2 -cne 'Entered line' -or $scenarios.Range('J19').Value2 -cne 'Fair line, rounded' -or
        $scenarios.Range('R10').Value2 -cne 'Core Three' -or $scenarios.Range('R12').Value2 -cne 'Core Two' -or
        $scenarios.Range('P13').Value2) {
        throw 'Q1 Scenarios did not show the grid, the ladder or the core players of the next fixture.'
    }
    $evaluation = $Book.Worksheets.Item('Q1 Evaluation')
    $results = $evaluation.ListObjects.Item('V42Q1Results')
    if (!([string]$evaluation.Range('A3').Value2).StartsWith('Errors are actual minus forecast') -or
        $results.ListColumns.Item('Q1 status').DataBodyRange.Cells.Item(1,1).Value2 -cne 'Open conflict' -or
        $evaluation.Range('BM7').DisplayFormat.Interior.Color -ne 0xDDDDF8 -or
        $Book.Worksheets.Item('Q1 Journal').ListObjects.Item('V42Q1Journal').ListRows.Count -ne 1 -or
        $Book.Worksheets.Item('Control Panel').Range('X10').Value2 -ne 1.9) {
        throw 'Q1 Evaluation, Q1 Journal or the saved Q1 settings did not refresh as expected.'
    }
}
"""
CHECK_Q1_PRUNED = r"""
$ErrorActionPreference = 'Stop'
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
. $request.helper
Invoke-V32Native $request.workbook {
    param($Book, $Excel)
    $inputs = $Book.Worksheets.Item('Q1 Inputs')
    if ($inputs.ListObjects.Item('V42Q1Inputs').ListRows.Count -ne 1 -or $inputs.Range('A6').Value2 -cne 'test:other' -or
        $inputs.Range('E6').Value2 -cne '2+' -or !$inputs.ProtectContents -or
        $inputs.Range('L6').Value2 -cne 'Issue: the fixture changed or left the schedule window. Clear these inputs.') {
        throw 'Imported Q1 inputs outside the window should be pruned while inputs never imported stay.'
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
def test_v41_bound_copy_keeps_typed_inputs_and_refreshes_market_and_q1_views_in_desktop_excel():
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
        q1_controls = {"odds": 1.85, "a_ev": 0.05, "b_ev": 0.02, "require_confirmed": "On", "conflict_id": None,
                       "conflict_preference": None}
        assert read_q1_inputs(workbook) == {"controls": q1_controls, "entries": []}

        def sync() -> None:
            _ps(powershell, "-File", "excel/sync_excel_v32.ps1", "-WorkbookPath", str(workbook), "-ExportsPath", str(exports))

        both = ("test:upcoming", "test:other")
        _slate(exports, available=True)
        _market_exports(exports, stored=None, issues=[], fixtures=both)
        _q1_exports(exports, stored=False, issues=[], fixtures=both)
        sync()
        _sheet_script(powershell, TYPE_LINES, workbook)
        _sheet_script(powershell, TYPE_Q1, workbook)
        inputs = read_market_inputs(workbook)
        assert inputs["controls"]["odds"] == 1.9
        assert [(row["fixture_id"], row["line"], row["notes"]) for row in inputs["entries"]] == [
            ("test:other", 230.5, None), ("test:upcoming", 221.5, "manual note"),
        ]
        q1 = read_q1_inputs(workbook)
        assert q1["controls"] == {**q1_controls, "odds": 1.9}
        assert [(row["fixture_id"], row["home_missing"], row["away_missing"], row["total_line"], row["home_line"],
                 row["notes"]) for row in q1["entries"]] == [
            ("test:other", "2+", None, None, None, None), ("test:upcoming", "1", "0", 54.5, None, "q1 note"),
        ]
        issue = {"fixture_id": "test:other", "row": 6, "message": "Fixture date or teams differ from the verified schedule"}
        _market_exports(exports, stored=221.5, fixtures=both, issues=[issue])
        _q1_exports(exports, stored=True, fixtures=both, issues=[issue])
        sync()
        _sheet_script(powershell, CHECK_MARKET, workbook)
        _sheet_script(powershell, CHECK_Q1, workbook)
        _market_exports(exports, stored=221.5, issues=[], fixtures=())
        _q1_exports(exports, stored=True, issues=[], fixtures=())
        sync()
        _sheet_script(powershell, CHECK_PRUNED, workbook)
        _sheet_script(powershell, CHECK_Q1_PRUNED, workbook)
        assert read_workbook_inputs(workbook) == original_inputs
