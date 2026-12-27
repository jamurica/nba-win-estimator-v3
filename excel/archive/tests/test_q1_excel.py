import base64
import hashlib
import json
import re
import shutil
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
from zipfile import ZipFile
from zoneinfo import ZoneInfo

import pytest
from test_v32_excel_com import _ps, _sheet_script
from test_v41_excel import (
    _defined_names,
    _legacy_scripts,
    _new_functions,
    _run_script,
    _sheet_names,
    _tables,
)

from nba_win_estimator import q1_comparison, q1_market
from nba_win_estimator.forecast_ledger import write_csv
from nba_win_estimator.journal_views import CONTROL_COLUMNS
from nba_win_estimator.model_registry import Q1_REGISTRY_COLUMNS
from nba_win_estimator.q1_comparison import GateSettings, gate_settings
from nba_win_estimator.q1_live import CORE_COLUMNS, CORE_FILE
from nba_win_estimator.q1_market import (
    MARKETS,
    Q1Settings,
    flag_value,
    q1_line,
    q1_settings,
)
from nba_win_estimator.workbook_input import Q1_HEADERS, read_q1_workbook

REPOSITORY = Path(__file__).resolve().parents[1]
DEMO = REPOSITORY / "excel" / "NBA_Q1_Estimator_v1.0.xlsx"
SHEETS = [
    ("Guide", "visible"), ("Q1 Forecasts", "visible"), ("Q1 Scenarios", "visible"), ("Q1 Inputs", "visible"),
    ("Q1 Journal", "visible"), ("Q1 Evaluation", "visible"), ("Q1 Model Comparison", "visible"),
    ("Q1 Control Panel", "visible"), ("Model Registry", "visible"), ("Changelog", "visible"),
    ("Q1 Sources", "hidden"), ("Q1 Helpers", "hidden"),
]
TABLES = {"Q1PInputs", "Q1PForecasts", "Q1PScenarios", "Q1PLadder", "Q1PCorePlayers", "Q1PControlStatus",
          "Q1PJournal", "Q1PPointEvaluation", "Q1PMarketEvaluation", "Q1PResults", "Q1PPromotion", "Q1PComparison",
          "Q1PRegistry"}
NAMES = {"Q1PDefaultOdds", "Q1PTierAEv", "Q1PTierBEv", "Q1PRequireConfirmed", "Q1PBiasMinGames", "Q1PBiasCredibleLevel",
         "Q1PPromotionMinGames",
         "Q1PNonInferiorityMargin", "Q1PSelectedModel", "Q1POperationReason", "Q1PConflictId", "Q1PConflictPreference",
         "Q1PDates", "Q1PFixtures", "Q1PModelChoices"}
EXPORTS = {
    q1_market.FORECAST_FILE: q1_market.FORECAST_COLUMNS, q1_market.SCENARIO_FILE: q1_market.SCENARIO_COLUMNS,
    q1_market.LADDER_FILE: q1_market.LADDER_COLUMNS, CORE_FILE: CORE_COLUMNS,
    q1_market.JOURNAL_FILE: q1_market.JOURNAL_COLUMNS, q1_market.POINT_FILE: q1_market.POINT_COLUMNS,
    q1_market.MARKET_FILE: q1_market.MARKET_COLUMNS, q1_market.RESULTS_FILE: q1_market.RESULT_COLUMNS,
    q1_comparison.COMPARISON_FILE: q1_comparison.COMPARISON_COLUMNS,
    q1_comparison.PROMOTION_FILE: q1_comparison.PROMOTION_COLUMNS,
    q1_comparison.REGISTRY_FILE: Q1_REGISTRY_COLUMNS, "q1_control_status.csv": CONTROL_COLUMNS,
}
# Names that belong to the full-game workbooks (V3, V31, V32, V40, V41, V42 and so on).
FULL_GAME_NAME = re.compile(r"V\d")


def test_q1_demo_is_a_standalone_workbook_with_only_q1_objects():
    with ZipFile(DEMO) as demo:
        workbook = ET.fromstring(demo.read("xl/workbook.xml"))
        assert [(sheet.attrib["name"], sheet.attrib.get("state", "visible"))
                for sheet in workbook.findall(".//{*}sheet")] == SHEETS
        tables = _tables(demo)
        assert set(tables) == TABLES
        assert tables["Q1PInputs"][:10] == list(Q1_HEADERS)
        names = set(_defined_names(demo))
        assert NAMES <= names and all(name in NAMES or name.startswith("ExternalData_") for name in names)
        connections = ET.fromstring(demo.read("xl/connections.xml"))
        queries = {re.search(r"Location=([^;]+);", item.find("{*}dbPr").attrib["connection"])[1] for item in connections}
        assert queries == TABLES - {"Q1PInputs"}
        assert not [name for name in names | set(tables) | queries | _sheet_names(demo) if FULL_GAME_NAME.match(name)]
        assert not any(name.lower().endswith("vbaproject.bin") or name.startswith("xl/externalLinks/")
                       for name in demo.namelist())
        for name in demo.namelist():
            if name.endswith(".rels"):
                assert all(item.get("TargetMode") != "External" for item in ET.fromstring(demo.read(name))), name
        assert "LAMBDA" not in _new_functions(demo)
        strings = demo.read("xl/sharedStrings.xml")
        for text in (b"Demo Q1 B0", b"Demo Q1 Ridge", b"Fictional late input", b"Open conflict", b"Insufficient games",
                     b"Q1 Points Estimator v1.0"):
            assert text in strings, text
        assert b"bdl:" not in strings and b"V42" not in strings
        for name in demo.namelist():
            if name.endswith(".xml"):
                assert not re.search(rb"[A-Za-z]:\\\\|Users\\\\", demo.read(name)), name
        properties = ET.fromstring(demo.read("docProps/core.xml"))
        for field in ("creator", "lastModifiedBy"):
            assert properties.findtext("{*}" + field, "").strip() == ""


def test_q1_demo_inputs_and_settings_read_as_valid_launcher_inputs():
    inputs = read_q1_workbook(DEMO)
    controls = inputs["controls"]
    assert q1_settings(controls) == Q1Settings()
    assert gate_settings(controls) == GateSettings()
    assert {key: controls[key] for key in ("model_id", "reason", "conflict_id", "conflict_preference")} == dict.fromkeys(
        ("model_id", "reason", "conflict_id", "conflict_preference"))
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
    with pytest.raises(ValueError, match="Q1 Points Estimator workbook"):
        read_q1_workbook(REPOSITORY / "excel" / "NBA_Win_Estimator_v4.1.xlsx")


@pytest.mark.skipif(shutil.which("powershell.exe") is None, reason="Windows PowerShell is required")
def test_q1_queries_select_exactly_the_q1_export_columns():
    script = r"""
$ErrorActionPreference = 'Stop'
foreach ($name in 'workbook_v32','queries_v32','queries_v40','queries_v41','queries_q1') {
    . (Join-Path (Join-Path (Get-Location) 'excel') ($name + '.ps1'))
}
$views = foreach ($view in $q1pViews) {
    [pscustomobject]@{Name=$view.Name; File=$view.File; Names=@($view.Columns | ForEach-Object { ($_ -split '\|')[0] });
        Labels=@($view.Columns | ForEach-Object { ($_ -split '\|')[1] }); Added=@($view.Added);
        Legacy=@((Get-V41LegacyView $view).Columns | ForEach-Object { ($_ -split '\|')[0] })}
}
ConvertTo-Json @($views) -Depth 3 -Compress
"""
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    views = json.loads(_ps(shutil.which("powershell.exe"), "-EncodedCommand", encoded))
    assert {view["File"] for view in views} == set(EXPORTS)
    assert all(view["Name"].startswith("Q1P") for view in views)
    for view in views:
        assert sorted(view["Names"]) == sorted(EXPORTS[view["File"]]), view["File"]
        assert len(set(view["Labels"])) == len(view["Labels"]), view["File"]
        # A workbook saved before robust pricing selected exactly the columns that are not marked as added.
        assert set(view["Added"]) <= set(view["Names"]), view["File"]
        assert view["Legacy"] == [name for name in view["Names"] if name not in view["Added"]], view["File"]
    added = {view["File"]: set(view["Added"]) for view in views}
    assert added[q1_market.FORECAST_FILE] == set(q1_market.FORECAST_COLUMNS[q1_market.FORECAST_COLUMNS.index(
        "total_ev_robust"):])
    assert added[q1_market.JOURNAL_FILE] == set(q1_market.JOURNAL_COLUMNS[q1_market.JOURNAL_COLUMNS.index(
        "total_ev_robust"):])


# --- Desktop Excel -------------------------------------------------------------------------------------------------


def _q1_exports(exports: Path, *, game_date: date, stored: bool, issues: list[dict], fixtures: tuple[str, ...]) -> None:
    """Write the files that Daily Update and the Q1 operations produce for two upcoming synthetic fixtures."""
    zone = ZoneInfo("Europe/Warsaw")
    tipoff = datetime.combine(game_date, datetime.min.time(), UTC) + timedelta(hours=23, minutes=30)

    def poland(moment: datetime) -> str:
        return moment.astimezone(zone).replace(tzinfo=None).isoformat(timespec="seconds")

    games = {"test:upcoming": ("NYK", "BOS"), "test:other": ("MIA", "CHI")}
    issued = poland(tipoff - timedelta(hours=8))
    through = (game_date - timedelta(days=1)).isoformat()
    rows = []
    for fixture_id in fixtures:
        mine = stored and fixture_id == "test:upcoming"
        away, home = games[fixture_id]
        rows.append({
            "fixture_id": fixture_id, "game_date": game_date.isoformat(), "away_team_id": away, "home_team_id": home,
            "tipoff_utc": tipoff.isoformat(), "tipoff_pl": poland(tipoff), "fixture_state": "scheduled",
            "stored_home_missing": "1" if mine else None, "stored_away_missing": "0" if mine else None,
            "stored_total_line": 54.5 if mine else None, "revision": 1 if mine else None,
            "status": "Stored r1: flags 1/0 confirmed; total A" if mine else "No Q1 inputs stored",
            "home_core_players": "Core One, Core Two" if fixture_id == "test:upcoming" else "",
            "away_core_players": "Core Three" if fixture_id == "test:upcoming" else "",
        })
    write_csv(exports / q1_market.FIXTURES_FILE, q1_market.FIXTURE_COLUMNS, rows)
    write_csv(exports / q1_market.ISSUES_FILE, q1_market.ISSUE_COLUMNS, issues)
    identity = {"fixture_id": "test:upcoming", "game_date": game_date.isoformat(), "away_team_id": "NYK",
                "home_team_id": "BOS"}
    write_csv(exports / CORE_FILE, CORE_COLUMNS, [
        {"fixture_id": "test:upcoming", "game_date": game_date.isoformat(), "side": side, "team_id": team, "rank": rank,
         "athlete_name": name, "window_minutes": minutes, "window_games": 10, "window_start": "2026-01-01",
         "window_end": through, "core_source": "current season", "boxes_through": through}
        for side, team, rank, name, minutes in (("away", "NYK", 1, "Core Three", 33.0),
                                               ("home", "BOS", 1, "Core One", 35.5), ("home", "BOS", 2, "Core Two", 31.25))
    ])
    shift = (-0.36, 0.1) if stored else (0.0, 0.0)
    forecast = {
        **identity, "row_type": "game", "matchup": "NYK @ BOS", "tipoff_utc": tipoff.isoformat(),
        "tipoff_pl": poland(tipoff), "source": "ensemble", "base_model_version": "v4-demo",
        "q1_model_version": "q1-test", "league_q1_share": 0.245, "b0_home": 27.0, "b0_away": 26.5, "b0_total": 53.5,
        "offsets_home": 27.0 + shift[0], "offsets_away": 26.5 + shift[1], "offsets_total": 53.5 + sum(shift),
        "home_missing": "1" if stored else None, "away_missing": "0" if stored else None,
        "flag_status": "confirmed" if stored else "unconfirmed", "forecast_issued_pl": issued,
        "active_q1_model": "B0", "challenger_model_version": "q1-ridge-test", "challenger_home": 26.8,
        "challenger_away": 26.9, "challenger_total": 53.7, "challenger_flag_status": "confirmed" if stored else "unconfirmed",
        "challenger_issued_pl": issued,
    }
    if stored:
        forecast.update(input_revision=1, priced_variant="b0_offsets", signal_status="Priced", total_line=54.5,
                        total_edge=-1.26, total_p_over=0.43, total_p_push=0.0, total_side="UNDER", total_ev=0.0545,
                        total_ev_robust=0.0512, total_min_odds=1.7544, total_fair_line=53.5, total_bias=-0.24,
                        total_bias_s=0.3, total_tier="A", challenger_total_edge=-0.8, pricing_method="Robust bias v1")
    write_csv(exports / q1_market.FORECAST_FILE, q1_market.FORECAST_COLUMNS, [
        {"row_type": "status", "game_date": game_date.isoformat(), "message": "Synthetic Q1 fixture."}, forecast])
    grids = (("B0+offsets", "ensemble", "q1-test", 27.0, 0.4, 26.5, 0.3),
             ("Challenger", "standalone", "q1-ridge-test", 26.8, 0.5, 26.9, 0.2))
    write_csv(exports / q1_market.SCENARIO_FILE, q1_market.SCENARIO_COLUMNS, [
        {"fixture_id": "test:upcoming", "game_date": game_date.isoformat(), "matchup": "NYK @ BOS", "model": model,
         "home_missing": home, "away_missing": away, "home_q1": home_base - home_step * index,
         "away_q1": away_base - away_step * column,
         "total_q1": home_base - home_step * index + away_base - away_step * column, "source": source,
         "q1_model_version": version, "entered": "Yes" if stored and (home, away) == ("1", "0") else None}
        for model, source, version, home_base, home_step, away_base, away_step in grids
        for index, home in enumerate(("0", "1", "2+")) for column, away in enumerate(("0", "1", "2+"))
    ])
    write_csv(exports / q1_market.LADDER_FILE, q1_market.LADDER_COLUMNS, [
        {"fixture_id": "test:upcoming", "game_date": game_date.isoformat(), "matchup": "NYK @ BOS", "market": "Q1 total",
         "offset": offset, "line": 53.5 + offset, "p_over": 0.5 - offset / 20, "p_under": 0.5 + offset / 20,
         "p_push": 0.0, "min_odds_over": 2.0, "min_odds_under": 2.0, "fair_line": 53.5, "entered_line": 54.5,
         "priced_variant": "b0_offsets"}
        for offset in range(-3, 4)
    ] if stored else [])
    write_csv(exports / q1_market.JOURNAL_FILE, q1_market.JOURNAL_COLUMNS, [{
        **identity, "tipoff_pl": poland(tipoff), "revision": 1, "recorded_pl": issued, "reason": "new", "late": "No",
        "home_missing": "1", "away_missing": "0", "flag_status": "confirmed", "odds": 1.9, "status": "Priced",
        "total_line": 54.5, "total_tier": "A", "total_side": "UNDER", "used_in_evaluation": "No",
        "evaluation_note": "Awaiting Q1 result", "input_id": "b" * 64,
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
    write_csv(exports / q1_comparison.COMPARISON_FILE, q1_comparison.COMPARISON_COLUMNS, [
        {"window": "all", "flag_group": "All", "target": "total", "games": 1, "observations": 1, "b0_mae": 1.5,
         "offsets_mae": 1.2, "challenger_mae": 1.4, "challenger_versions": "q1-ridge-test",
         "sample_note": "Small sample: 1", "as_of_utc": "2026-01-03T09:00:00+00:00"},
    ])
    write_csv(exports / q1_comparison.PROMOTION_FILE, q1_comparison.PROMOTION_COLUMNS, [
        {"challenger_model_version": "q1-ridge-test", "training_cutoff": "2026-01-01", "active_model": "B0",
         "target": target, "games": 1, "blocks": 1, "min_games": 300, "min_blocks": 8, "margin": 0.05,
         "target_status": "Insufficient games", "gate_status": "Insufficient games", "passed": 0,
         "reasons": "1 game, need 300", "as_of_utc": "2026-01-03T09:00:00+00:00"}
        for target in ("team", "total")
    ])
    write_csv(exports / q1_comparison.REGISTRY_FILE, Q1_REGISTRY_COLUMNS, [
        {"model_version": "q1-test", "kind": "B0", "status": "Q1 Champion", "is_active": 1,
         "training_cutoff": "2026-01-01", "reason": "Synthetic"},
        {"model_version": "q1-ridge-test", "kind": "Ridge Challenger", "status": "Q1 challenger (shadow)",
         "is_active": 0, "training_cutoff": "2026-01-01", "alpha": 1000, "reason": "Synthetic"},
    ])
    write_csv(exports / "q1_control_status.csv", CONTROL_COLUMNS, [
        {"item": "Last Q1 Operation", "value": "Daily Update"}, {"item": "Operation Status", "value": "Success"},
        {"item": "Q1 Input Issues", "value": len(issues)}, {"item": "Q1 Gate Status", "value": "Insufficient games"},
    ])


CHECK_FIRST_RUN = r"""
$ErrorActionPreference = 'Stop'
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
. $request.helper
Invoke-V32Native $request.workbook {
    param($Book, $Excel)
    $Excel.Calculate()
    $inputs = $Book.Worksheets.Item('Q1 Inputs')
    $control = $Book.Worksheets.Item('Q1 Control Panel')
    if ($Book.Queries.Count -ne 12 -or $Book.Worksheets.Count -ne 12 -or $Book.Worksheets.Item('Q1 Sources').Visible -ne 0 -or
        $Book.Worksheets.Item('Q1 Helpers').Visible -ne 0 -or !$inputs.ProtectContents -or
        $inputs.ListObjects.Item('Q1PInputs').ListRows.Count -ne 1 -or $inputs.Range('A6').Value2 -or
        $inputs.Range('A3').Value2 -cne 'No upcoming fixtures yet. Daily Update lists the games of the current NBA date here.' -or
        $Book.Worksheets.Item('Q1 Forecasts').Range('E5').Value2 -cne
            'No Q1 forecasts yet. Run 16 Fit Q1 Model and 17 Train Q1 Challenger once, then Daily Update.' -or
        $Book.Worksheets.Item('Q1 Forecasts').Range('A11').Value2 -ne '' -or
        $Book.Worksheets.Item('Q1 Scenarios').Range('B5').Value2 -cne 'No upcoming fixture with a Q1 forecast. Run Daily Update.' -or
        $Book.Worksheets.Item('Q1 Evaluation').Range('A3').Value2 -cne
            'No settled Q1 scores yet. Daily Update records Q1 finals from BALLDONTLIE and ESPN.' -or
        !([string]$Book.Worksheets.Item('Q1 Model Comparison').Range('A3').Value2).StartsWith('No common Q1 games yet.') -or
        $control.Range('E16').Value2 -ne 1.85 -or $control.Range('E19').Value2 -cne 'On' -or
        $control.Range('E20').Value2 -ne 30 -or $control.Range('E21').Value2 -ne 0.9 -or
        $control.Range('E23').Value2 -ne 300 -or $control.Range('E24').Value2 -ne 0.05 -or $control.Range('E34').Value2 -ne '' -or
        @($Book.Names | Where-Object { $_.Name -ceq 'Q1PInputDaysAhead' }).Count) {
        throw 'Missing Q1 exports should leave the Q1 views empty and ready for the first update.'
    }
}
"""
# A Q1 workbook built before robust pricing: typed inputs and changed settings, before the first sync.
TYPE_Q1_LEGACY = r"""
$ErrorActionPreference = 'Stop'
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
. $request.helper
Invoke-V32Native $request.workbook {
    param($Book, $Excel)
    $sheet = $Book.Worksheets.Item('Q1 Inputs')
    $control = $Book.Worksheets.Item('Q1 Control Panel')
    if ($sheet.Range('A7').Value2 -cne 'test:upcoming' -or $Book.Names.Item('Q1PInputDaysAhead').RefersTo -cne
        '=''Q1 Control Panel''!$E$20' -or @($Book.Names | Where-Object { $_.Name -ceq 'Q1PBiasMinGames' }).Count -or
        $Book.Names.Item('Q1PPromotionMinGames').RefersTo -cne '=''Q1 Control Panel''!$E$22') {
        throw 'The Q1 workbook built before robust pricing has an unexpected layout.'
    }
    $sheet.Range('E7').Value2 = '1'
    $sheet.Range('F7').Value2 = '0'
    $sheet.Range('G7').Value2 = [double]54.5
    $sheet.Range('J7').Value2 = 'kept q1 note'
    $control.Range('E16').Value2 = [double]1.95
    $control.Range('E22').Value2 = [double]400
}
"""
CHECK_Q1_UPGRADED = r"""
$ErrorActionPreference = 'Stop'
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
. $request.helper
foreach ($name in 'queries_v32','queries_v40','queries_v41','queries_q1') {
    . (Join-Path (Split-Path -Parent $request.helper) ($name + '.ps1'))
}
Invoke-V32Native $request.workbook {
    param($Book, $Excel)
    $control = $Book.Worksheets.Item('Q1 Control Panel')
    if ((Get-Q1PLayout $Book $request.exports) -cne 'Current' -or $control.Range('A20').Value2 -cne 'Q1 bias minimum games' -or
        $Book.Worksheets.Item('Q1 Forecasts').Range('U10').Value2 -cne 'EV robust' -or
        $Book.Worksheets.Item('Q1 Evaluation').Range('A6').Value2 -cne 'Data' -or
        !$Book.Worksheets.Item('Q1 Inputs').ProtectContents) {
        throw 'The sync did not rebuild the Q1 workbook in the robust pricing layout.'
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
    $table = $sheet.ListObjects.Item('Q1PInputs')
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
    $control = $Book.Worksheets.Item('Q1 Control Panel')
    if ($Book.Names.Item('Q1PBiasMinGames').RefersTo -cne '=''Q1 Control Panel''!$E$20' -or
        $Book.Names.Item('Q1PBiasCredibleLevel').RefersTo -cne '=''Q1 Control Panel''!$E$21' -or
        $control.Range('A20').Value2 -cne 'Q1 bias minimum games' -or $control.Range('E20').Validation.Type -ne 1 -or
        $control.Range('E21').Validation.Type -ne 2 -or $control.Range('E21').NumberFormat -cne '0%') {
        throw 'The Q1 Control Panel should hold the two bias settings with their validation.'
    }
    $control.Range('E16').Value2 = [double]1.9
    $control.Range('E20').Value2 = [double]40
    $control.Range('E21').Value2 = [double]0.8
    $control.Range('E23').Value2 = [double]400
    $control.Range('E28').Value2 = 'q1-ridge-test'
    $control.Range('E29').Value2 = 'synthetic reason'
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
        $inputs.Range('L6').DisplayFormat.Interior.Color -ne 0xDDDDF8 -or !$inputs.ProtectContents -or
        !([string]$inputs.Range('A3').Value2).StartsWith('1 Q1 issue(s).')) {
        throw 'The sync changed typed Q1 inputs or did not report stored inputs and issues.'
    }
    $forecasts = $Book.Worksheets.Item('Q1 Forecasts')
    if ($forecasts.Range('C11').Value2 -cne 'NYK' -or $forecasts.Range('D11').Value2 -cne 'BOS' -or
        $forecasts.Range('E11').Value2 -cne '1' -or $forecasts.Range('G11').Value2 -cne 'confirmed' -or
        [Math]::Abs($forecasts.Range('M11').Value2 - 53.24) -gt 1e-9 -or $forecasts.Range('N11').Value2 -ne 54.5 -or
        $forecasts.Range('S11').Value2 -cne 'UNDER' -or $forecasts.Range('U11').Value2 -ne 0.0512 -or
        $forecasts.Range('X11').Value2 -ne -0.24 -or $forecasts.Range('Y11').Value2 -ne 0.3 -or
        $forecasts.Range('Z11').Value2 -cne 'A' -or
        $forecasts.Range('Z11').DisplayFormat.Interior.Color -ne 0xDAF3E2 -or $forecasts.Range('AB11').Value2 -ne '' -or
        $forecasts.Range('BJ11').Value2 -ne 53.7 -or $forecasts.Range('BK11').Value2 -ne -0.8 -or
        $forecasts.Range('BO11').Value2 -cne 'B0' -or $forecasts.Range('BS11').Value2 -cne 'Robust bias v1' -or
        $forecasts.Range('BW11').Value2 -cne 'q1-ridge-test' -or
        $forecasts.Range('CB11').Value2 -cne 'test:upcoming' -or $forecasts.Range('A12').Value2 -or
        $forecasts.Range('E5').Value2 -cne '1 game. Synthetic Q1 fixture.') {
        throw 'Q1 Forecasts did not show the priced Q1 line and the Challenger for the latest slate.'
    }
    $scenarios = $Book.Worksheets.Item('Q1 Scenarios')
    if ($scenarios.Range('Z4').Value2 -cne 'test:upcoming' -or [Math]::Abs($scenarios.Range('B11').Value2 - 53.1) -gt 1e-9 -or
        [Math]::Abs($scenarios.Range('N12').Value2 - 25.9) -gt 1e-9 -or $scenarios.Range('I5').Value2 -cne 'ensemble' -or
        $scenarios.Range('B11').DisplayFormat.Interior.Color -ne 0xDAF3E2 -or $scenarios.Range('A16').Value2 -cne 'Q1 total' -or
        $scenarios.Range('J20').Value2 -cne 'Entered line' -or $scenarios.Range('J19').Value2 -cne 'Fair line, rounded' -or
        $scenarios.Range('R10').Value2 -cne 'Core Three' -or $scenarios.Range('R12').Value2 -cne 'Core Two' -or
        $scenarios.Range('P13').Value2) {
        throw 'Q1 Scenarios did not show the B0+offsets grid, the ladder or the core players of the next fixture.'
    }
    $scenarios.Range('I4').Value2 = 'Challenger'
    $Excel.Calculate()
    if ([Math]::Abs($scenarios.Range('B11').Value2 - 53.2) -gt 1e-9 -or $scenarios.Range('I5').Value2 -cne 'standalone' -or
        $scenarios.Range('L5').Value2 -cne 'q1-ridge-test' -or $scenarios.Range('B10').DisplayFormat.Interior.Color -eq 0xF5EFE8) {
        throw 'Q1 Scenarios did not switch to the Challenger grid.'
    }
    $scenarios.Range('I4').Value2 = 'B0+offsets'
    $evaluation = $Book.Worksheets.Item('Q1 Evaluation')
    $results = $evaluation.ListObjects.Item('Q1PResults')
    $comparison = $Book.Worksheets.Item('Q1 Model Comparison')
    $control = $Book.Worksheets.Item('Q1 Control Panel')
    if (!([string]$evaluation.Range('A3').Value2).StartsWith('Errors are actual minus forecast') -or
        $results.ListColumns.Item('Q1 status').DataBodyRange.Cells.Item(1,1).Value2 -cne 'Open conflict' -or
        $evaluation.Range('BR7').DisplayFormat.Interior.Color -ne 0xDDDDF8 -or
        $Book.Worksheets.Item('Q1 Journal').ListObjects.Item('Q1PJournal').ListRows.Count -ne 1 -or
        $comparison.ListObjects.Item('Q1PPromotion').ListRows.Count -ne 2 -or
        $comparison.Range('R7').Value2 -cne 'Insufficient games' -or
        $comparison.Range('R7').DisplayFormat.Interior.Color -ne 0xD6EDFC -or
        !([string]$comparison.Range('A3').Value2).StartsWith('Difference is Challenger MAE') -or
        $Book.Worksheets.Item('Model Registry').ListObjects.Item('Q1PRegistry').ListRows.Count -ne 2 -or
        $control.Range('E16').Value2 -ne 1.9 -or $control.Range('E20').Value2 -ne 40 -or
        $control.Range('E21').Value2 -ne 0.8 -or $control.Range('E34').Value2 -cne 'Daily Update' -or
        $control.Range('E45').Value2 -cne '1' -or $control.Range('E45').DisplayFormat.Interior.Color -ne 0xDDDDF8 -or
        $Book.Worksheets.Item('Q1 Helpers').Range('E2').Value2 -cne 'q1-ridge-test') {
        throw 'Q1 Evaluation, Q1 Journal, the comparison, the registry or the Q1 Control Panel did not refresh as expected.'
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
    if ($inputs.ListObjects.Item('Q1PInputs').ListRows.Count -ne 1 -or $inputs.Range('A6').Value2 -cne 'test:other' -or
        $inputs.Range('E6').Value2 -cne '2+' -or !$inputs.ProtectContents -or
        $inputs.Range('L6').Value2 -cne 'Issue: the fixture changed or left the schedule window. Clear these inputs.') {
        throw 'Imported Q1 inputs outside the window should be pruned while inputs never imported stay.'
    }
}
"""
# A stand-in for a v4.2-layout full-game workbook: the parts that the Q1 builder reads from it.
MAKE_V42_TEMPLATE = r"""
$ErrorActionPreference = 'Stop'
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
. $request.helper
Invoke-V32Native $request.workbook {
    param($Book, $Excel)
    $control = $Book.Worksheets.Item(1)
    $control.Name = 'Control Panel'
    foreach ($name in 'V41 Sources','Q1 Sources','Q1 Inputs') {
        $sheet = $Book.Worksheets.Add([Type]::Missing, $Book.Worksheets.Item($Book.Worksheets.Count))
        $sheet.Name = $name
    }
    $inputs = $Book.Worksheets.Item('Q1 Inputs')
    Set-V32Values ($inputs.Range('A5')) @('Fixture ID','NBA Date','Away','Home','Home Missing Core','Away Missing Core',
        'Q1 Total Line','Home Q1 Line','Away Q1 Line','Notes','Tipoff Poland','Status','Home Core Players',
        'Away Core Players','Stored Home Missing','Stored Away Missing','Stored Total Line','Stored Home Line',
        'Stored Away Line','Tipoff UTC') -Across
    $table = $inputs.ListObjects.Add(1, $inputs.Range('A5:T7'), [Type]::Missing, 1)
    $table.Name = 'V42Q1Inputs'
    $inputs.Range('A6:T7').NumberFormat = '@'
    $inputs.Range('G6:I7,K6:K7,Q6:S7').NumberFormat = '0.0'
    Set-V32Values ($inputs.Range('A6')) @('test:upcoming',$request.date,'NYK','BOS','1','0') -Across
    $inputs.Range('G6').Value2 = [double]54.5
    $inputs.Range('J6').Value2 = 'carried note'
    $inputs.Range('T6').Value2 = $request.tipoff
    Set-V32Values ($inputs.Range('A7')) @('test:gone','2026-01-02','DAL','DEN','2+') -Across
    $inputs.Range('T7').Value2 = '2026-01-03T01:00:00+00:00'
    $control.Range('X10').Value2 = [double]1.95
    $control.Range('X11').Value2 = [double]0.06
    $control.Range('X12').Value2 = [double]0.03
    $control.Range('X13').Value2 = 'Off'
    $control.Range('X14').Value2 = 'abc'
    $control.Range('X15').Value2 = 'ESPN'
    $names = 'V42Q1DefaultOdds','V42Q1TierAEv','V42Q1TierBEv','V42Q1RequireConfirmed','V42Q1ConflictId','V42Q1ConflictPreference'
    for ($i = 0; $i -lt $names.Count; $i++) {
        $null = $Book.Names.Add($names[$i], ('=''Control Panel''!$X$' + [string]($i + 10)))
    }
}
"""


def _structure(path: Path) -> dict:
    """Sheets, tables with their headers, defined names other than query anchors, and query names."""
    with ZipFile(path) as package:
        workbook = ET.fromstring(package.read("xl/workbook.xml"))
        connections = ET.fromstring(package.read("xl/connections.xml"))
        return {
            "sheets": [(sheet.attrib["name"], sheet.attrib.get("state", "visible"))
                       for sheet in workbook.findall(".//{*}sheet")],
            "tables": _tables(package),
            "names": sorted(name for name in _defined_names(package) if not name.startswith("ExternalData_")),
            "queries": sorted(re.search(r"Location=([^;]+);", item.find("{*}dbPr").attrib["connection"])[1]
                              for item in connections),
        }


@pytest.mark.excel_com
@pytest.mark.skipif(sys.platform != "win32", reason="Windows desktop Excel COM is required")
def test_q1_private_workbook_keeps_typed_inputs_through_syncs_and_carries_v42_inputs_in_desktop_excel():
    powershell = shutil.which("powershell.exe")
    if powershell is None:
        pytest.skip("Windows PowerShell is required for Excel COM")
    outputs = REPOSITORY / "outputs"
    outputs.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="q1_excel_test_", dir=outputs) as folder:
        scratch = Path(folder)
        data = scratch / "data"
        exports = data / "exports" / "current"
        exports.mkdir(parents=True)
        workbook = scratch / "q1-synthetic.xlsx"
        _ps(powershell, "-File", "excel/build_excel_q1.ps1", "-OutputPath", str(workbook), "-DataDirectory", str(data))
        _sheet_script(powershell, CHECK_FIRST_RUN, workbook)
        defaults = {"odds": 1.85, "a_ev": 0.05, "b_ev": 0.02, "require_confirmed": "On", "min_games": 300,
                    "margin": 0.05, "model_id": None, "reason": None, "conflict_id": None, "conflict_preference": None,
                    "bias_min_games": 30, "credible_level": 0.9}
        assert read_q1_workbook(workbook) == {"controls": defaults, "entries": []}

        def sync(path: Path = workbook) -> None:
            _ps(powershell, "-File", "excel/sync_excel_q1.ps1", "-WorkbookPath", str(path), "-ExportsPath", str(exports))

        game_date = datetime.now(UTC).date() + timedelta(days=3)
        both = ("test:upcoming", "test:other")
        _q1_exports(exports, game_date=game_date, stored=False, issues=[], fixtures=both)
        sync()

        # A Q1 workbook built before robust pricing: its first sync rebuilds the workbook, carries the typed inputs
        # and settings and keeps the previous file.
        legacy_root = _legacy_scripts(scratch / "legacy")
        built = legacy_root / "outputs" / "q1-before.xlsx"
        _ps(powershell, "-File", str(legacy_root / "excel" / "build_excel_q1.ps1"), "-OutputPath", str(built),
            "-DataDirectory", str(data))
        before = scratch / "q1-before.xlsx"
        shutil.copyfile(built, before)
        _sheet_script(powershell, TYPE_Q1_LEGACY, before)
        sync(before)
        kept = list((scratch / "backups").glob("q1-before_before_robust_pricing_*.xlsx"))
        assert len(kept) == 1 and read_q1_workbook(kept[0])["controls"]["bias_min_games"] is None
        _run_script(powershell, CHECK_Q1_UPGRADED, before, exports=exports)
        upgraded = read_q1_workbook(before)
        assert upgraded["controls"] == {**defaults, "odds": 1.95, "min_games": 400}
        assert [(row["fixture_id"], row["home_missing"], row["away_missing"], row["total_line"], row["notes"])
                for row in upgraded["entries"]] == [("test:upcoming", "1", "0", 54.5, "kept q1 note")]
        assert _structure(before) == _structure(workbook)
        sync(before)
        assert len(list((scratch / "backups").glob("*.xlsx"))) == 1

        _sheet_script(powershell, TYPE_Q1, workbook)
        q1 = read_q1_workbook(workbook)
        assert q1["controls"] == {**defaults, "odds": 1.9, "min_games": 400, "model_id": "q1-ridge-test",
                                  "reason": "synthetic reason", "bias_min_games": 40, "credible_level": 0.8}
        assert [(row["fixture_id"], row["home_missing"], row["away_missing"], row["total_line"], row["home_line"],
                 row["notes"]) for row in q1["entries"]] == [
            ("test:other", "2+", None, None, None, None), ("test:upcoming", "1", "0", 54.5, None, "q1 note"),
        ]
        issue = {"fixture_id": "test:other", "row": 6, "message": "Fixture date or teams differ from the verified schedule"}
        _q1_exports(exports, game_date=game_date, stored=True, issues=[issue], fixtures=both)
        sync()
        _sheet_script(powershell, CHECK_Q1, workbook)

        # A saved Q1 workbook as the template is copied and refreshed; the template itself is not changed.
        copied = scratch / "q1-copy.xlsx"
        digest = hashlib.sha256(workbook.read_bytes()).digest()
        _ps(powershell, "-File", "excel/build_excel_q1.ps1", "-OutputPath", str(copied), "-TemplatePath", str(workbook),
            "-DataDirectory", str(data))
        assert hashlib.sha256(workbook.read_bytes()).digest() == digest
        assert read_q1_workbook(copied) == read_q1_workbook(workbook)

        _q1_exports(exports, game_date=game_date, stored=True, issues=[], fixtures=())
        sync()
        _sheet_script(powershell, CHECK_Q1_PRUNED, workbook)

        # A v4.2-layout workbook is read only: settings, flags, lines and notes move to a new Q1 workbook.
        legacy = scratch / "v42-layout.xlsx"
        carried = scratch / "q1-carried.xlsx"
        script = (
            "$ErrorActionPreference = 'Stop'; . (Join-Path (Get-Location) 'excel/queries_q1.ps1'); "
            f"New-Q1PPackage '{legacy}'"
        )
        _ps(powershell, "-Command", script)
        request = {"date": game_date.isoformat(),
                   "tipoff": (datetime.combine(game_date, datetime.min.time(), UTC) + timedelta(hours=23, minutes=30)
                              ).isoformat()}
        encoded = base64.b64encode(MAKE_V42_TEMPLATE.encode("utf-16le")).decode("ascii")
        _ps(powershell, "-EncodedCommand", encoded, script_input=json.dumps({
            "helper": str(REPOSITORY / "excel" / "workbook_v32.ps1"), "workbook": str(legacy), **request}))
        _q1_exports(exports, game_date=game_date, stored=False, issues=[], fixtures=both)
        digest = hashlib.sha256(legacy.read_bytes()).digest()
        _ps(powershell, "-File", "excel/build_excel_q1.ps1", "-OutputPath", str(carried), "-TemplatePath", str(legacy),
            "-DataDirectory", str(data))
        assert hashlib.sha256(legacy.read_bytes()).digest() == digest
        result = read_q1_workbook(carried)
        assert result["controls"] == {**defaults, "odds": 1.95, "a_ev": 0.06, "b_ev": 0.03, "require_confirmed": "Off",
                                      "conflict_id": "abc", "conflict_preference": "ESPN"}
        # Typed inputs that were never imported stay, including those for a fixture outside the schedule window.
        assert [(row["fixture_id"], row["home_missing"], row["away_missing"], row["total_line"], row["notes"])
                for row in result["entries"]] == [
            ("test:gone", "2+", None, None, None), ("test:upcoming", "1", "0", 54.5, "carried note"),
        ]
