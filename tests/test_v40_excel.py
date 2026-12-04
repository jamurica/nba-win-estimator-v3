import hashlib
import shutil
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from xml.etree import ElementTree as ET
from zipfile import ZipFile
from zoneinfo import ZoneInfo

import pytest
from test_v32_excel_com import SAVE_MANUAL, _exports, _ps, _sheet_script

from nba_win_estimator.daily_forecast import FORECAST_COLUMNS
from nba_win_estimator.forecast_ledger import write_csv
from nba_win_estimator.journal_views import JOURNAL_COLUMNS, RESULT_VIEW_COLUMNS
from nba_win_estimator.v40_daily_view import write_daily_ensemble_view
from nba_win_estimator.v40_live import COMPARISON_COLUMNS, SLATE_COLUMNS
from nba_win_estimator.workbook_input import read_workbook_inputs

REPOSITORY = Path(__file__).resolve().parents[1]
DEMO = REPOSITORY / "excel" / "NBA_Win_Estimator_v4.0.xlsx"


def test_v40_demo_keeps_v32_structure_and_adds_macro_free_comparison_views():
    with ZipFile(REPOSITORY / "excel" / "NBA_Win_Estimator_v3.2.xlsx") as original, ZipFile(DEMO) as demo:
        def sheet_names(package):
            return {sheet.attrib["name"] for sheet in ET.fromstring(package.read("xl/workbook.xml")).findall(".//{*}sheet")}

        assert sheet_names(demo) - sheet_names(original) == {
            "Daily Ensemble Forecasts", "Ensemble Forecast", "Forecast Journal Detail", "Model Comparison", "V40 Sources",
        }
        assert not sheet_names(original) - sheet_names(demo)
        assert not any(name.lower().endswith("vbaproject.bin") for name in demo.namelist())
        strings = demo.read("xl/sharedStrings.xml")
        assert b"[SYNTH-01]" in strings
        assert b"Demo retrospective" in strings
        assert b"Demo prospective" in strings
        assert b"bdl:" not in strings
        assert b"Min-Max shows the spread of available M1-M4 forecasts." in strings
        tables = [ET.fromstring(demo.read(name)) for name in demo.namelist() if name.startswith("xl/tables/table")]
        slate = next(table for table in tables if table.attrib["displayName"] == "V40DailyEnsemble")
        headers = [column.attrib["name"] for column in slate.findall(".//{*}tableColumn")]
        assert headers[-11:] == [
            "Min Home Points", "Max Home Points", "Min Away Points", "Max Away Points",
            "Min Total Points", "Max Total Points", "Min Home Margin", "Max Home Margin",
            "Min Home Win Probability", "Max Home Win Probability", "Range inputs",
        ]
        for package, size in ((original, 15), (demo, 19)):
            connections = ET.fromstring(package.read("xl/connections.xml"))
            assert len(connections) == size
        assert not any(name.startswith("xl/externalLinks/") for name in demo.namelist())


def _slate(exports: Path, *, available: bool, expired: bool = False) -> None:
    now = datetime.now(UTC)
    tip = now + (timedelta(hours=-1) if expired else timedelta(hours=5))
    generated = tip - timedelta(hours=6)
    day = tip.astimezone(ZoneInfo("America/New_York")).date()
    matchup = f"{day} NYK @ BOS [test:upcoming]"
    common = {
        "game_date": day.isoformat(), "fixture_id": "test:upcoming", "matchup": matchup,
        "home_team_id": "BOS", "away_team_id": "NYK", "tipoff_utc": tip.isoformat(),
        "generated_at_utc": generated.isoformat(), "source_observed_at_utc": generated.isoformat(),
        "feature_cutoff_utc": generated.isoformat(), "season_end_year": day.year + int(day.month >= 10),
        "p_selected_home": 0.5, "p_selected_away": 0.5, "projected_home_points": 111, "projected_away_points": 111,
        "projected_margin": 0, "projected_total": 222,
    }
    write_csv(exports / "daily_forecasts.csv", FORECAST_COLUMNS, [
        {"row_type": "status", "game_date": day.isoformat(), "update_state": "ready"},
        {**common, "row_type": "forecast", "update_state": "ready", "forecast_id": "v3-demo", "model_version": "v3"},
    ])
    rows = [
        {"row_type": "status", "game_date": day.isoformat(), "model_version": "v4-demo", "advanced_through_nba_date": day,
         "state": "ready" if available else "Fallback", "message": "Synthetic integration fixture"},
        {**common, "row_type": "forecast", "variant": "Champion", "state": "Production" if available else "Fallback",
         "forecast_id": "v3-demo", "model_version": "v3", "forecast_role": "champion"},
    ]
    values = {
        "M1": (105, 115, 0, 0), "M2": (125, 110, 0.75 if available else None, 0.25),
        "M3": (112, 108, 0.5, 0.25), "M4": (120, 125, 0.62, 0.5),
        "ensemble": (130, 96, 0.95, None),
    }
    for variant, (home, away, home_win, weight) in values.items():
        if not available and variant in ("M3", "ensemble"):
            rows.append({"row_type": "availability", "matchup": matchup, "variant": variant, "state": "Unavailable",
                         "message": "Missing verified possession inputs"})
        else:
            version = "v4-demo" if variant == "ensemble" else f"v4-demo-{variant.lower()}"
            row = {**common, "row_type": "forecast", "variant": variant, "state": "Shadow", "strategy": "separate",
                   "model_version": version, "forecast_id": version,
                   "projected_home_points": home, "projected_away_points": away, "projected_margin": home - away,
                   "projected_total": home + away, "p_selected_home": home_win,
                   "p_selected_away": 1 - home_win if home_win is not None else None,
                   "margin_weight": weight, "total_weight": weight,
                   "home_points_80_low": 97, "home_points_80_high": 125}
            rows.append(row)
    other = [{**row, "fixture_id": "test:other", "home_team_id": "MIA", "away_team_id": "CHI",
              "forecast_id": f"other-{row['forecast_id']}"}
             for row in rows if row["row_type"] == "forecast"]
    other[0].update(projected_home_points=145, projected_away_points=85, projected_margin=60, projected_total=230,
                    p_selected_home=0.99, p_selected_away=0.01)
    prior = {**rows[1], "game_date": (day - timedelta(days=1)).isoformat(), "fixture_id": "test:archived",
             "tipoff_utc": (tip - timedelta(days=1)).isoformat(), "generated_at_utc": (generated - timedelta(days=1)).isoformat(),
             "source_observed_at_utc": (generated - timedelta(days=1)).isoformat(),
             "forecast_id": "first-archived", "actual_home_score": 115, "actual_away_score": 102, "result_status": "api_confirmed"}
    write_csv(exports / "ensemble_forecasts.csv", SLATE_COLUMNS, [*rows, *other])
    write_daily_ensemble_view(exports, SimpleNamespace(forecasts=[prior]))
    write_csv(exports / "forecast_journal.csv", JOURNAL_COLUMNS, [
        prior,
        {**prior, "forecast_id": "later-archived", "projected_home_points": 127,
         "generated_at_utc": (generated - timedelta(hours=23)).isoformat()},
        {**prior, "forecast_id": "shadow-archived", "forecast_role": "component"},
        {**rows[1], "result_status": "scheduled"},
    ])
    write_csv(exports / "ensemble_comparison.csv", COMPARISON_COLUMNS, [
        {"cohort": "Synthetic comparison", "variant": "ensemble", "games": 1 if available else 0,
         "mae_home_points": 8.2 if available else None},
    ])


CHECK_FIRST_RUN = r"""
$ErrorActionPreference = 'Stop'
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
. $request.helper
Invoke-V32Native $request.workbook {
    param($Book, $Excel)
    $Book.RefreshAll()
    $Excel.CalculateUntilAsyncQueriesDone()
    $Excel.Calculate()
    $forecast = $Book.Worksheets.Item('Ensemble Forecast')
    $comparison = $Book.Worksheets.Item('Model Comparison')
    $daily = $Book.Worksheets.Item('Daily Ensemble Forecasts')
    if ($forecast.Range('B6').Value2 -cne 'Run Daily Update to load an ensemble slate.' -or
        $comparison.Range('A4').Value2 -cne 'No comparison exports loaded. Run Evaluate Ensemble Models.' -or
        $forecast.Range('B16').Value2 -or $comparison.Range('E7').Value2 -or
        $daily.Range('A6').Value2 -cne 'Run Daily Update to load a slate.') {
        throw 'Missing first-run exports should leave the ensemble views empty and ready for refresh.'
    }
}
"""
CHECK_LIVE = r"""
$ErrorActionPreference = 'Stop'
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
. $request.helper
Invoke-V32Native $request.workbook {
    param($Book, $Excel)
    $Book.RefreshAll()
    $Excel.CalculateUntilAsyncQueriesDone()
    $Excel.Calculate()
    $forecast = $Book.Worksheets.Item('Ensemble Forecast')
    $comparison = $Book.Worksheets.Item('Model Comparison')
    if ($Book.Queries.Count -ne 19 -or $forecast.Range('B11').Value2 -ne 111 -or
        $forecast.Range('D11').Value2 -ne 0 -or $forecast.Range('H12').Value2 -ne 0 -or
        $comparison.Range('E7').Value2 -ne 1 -or $comparison.Range('I7').Value2 -ne 8.2 -or
        $forecast.Range('B25').Value2 -cne '97 to 125') {
        throw 'Workbook did not load the synthetic test projections and comparison metrics.'
    }
    $daily = $Book.Worksheets.Item('Daily Ensemble Forecasts')
    if ($daily.Range('AY4').Value2 -ne 2 -or $daily.Range('D11').Value2 -eq $daily.Range('D12').Value2 -or
        $daily.Range('F11').Value2 -ne 130 -or $daily.Range('O11').Value2 -ne 34 -or $daily.Range('AB11').Value2 -ne 112) {
        throw 'Daily Ensemble Forecasts has an incorrect slate or component score.'
    }
    # The min team scores sum to 213, but no model predicts that total.
    # Champion and Ensemble predict scores outside the component ranges, and M1 has zero weight.
    $bounds = @{G=105; H=125; J=108; K=125; M=220; N=245; P=-10; Q=15; S=0; T=0.75}
    foreach ($row in 11,12) {
        foreach ($column in $bounds.Keys) {
            $cell = $column + $row
            $value = $daily.Range($cell).Value2
            if ($value -isnot [double] -or $value -ne $bounds[$column]) {
                throw ('Incorrect numeric component bound at ' + $cell + '. Expected ' + $bounds[$column] + '; got ' + $value + '.')
            }
            if ($daily.Range($cell).DisplayFormat.Interior.Color -ne 0xD6EDFC) {
                throw ('A large component spread should be highlighted at ' + $cell + '.')
            }
        }
        if ($daily.Range('U' + $row).Value2 -cne 'Complete') { throw 'Incorrect component coverage for a complete forecast.' }
    }
    $daily.Range('H4').Value2 = 'M3 Possession'
    $Excel.Calculate()
    if ($daily.Range('AF11').Value2 -ne 4 -or $daily.Range('AI11').Value2 -cne 'v4-demo-m3') {
        throw 'The model selector did not change the selected metrics.'
    }
    $prior = [datetime]::FromOADate([double]$daily.Range('B5').Value2).AddDays(-1).ToString('yyyy-MM-dd')
    $daily.Range('B4').Value2 = $prior
    $Excel.Calculate()
    if ($daily.Range('AY4').Value2 -ne 1 -or $daily.Range('E11').Value2 -cne 'Issued history' -or
        $daily.Range('F11').Value2 -ne '' -or $daily.Range('U11').Value2 -cne 'Unavailable' -or $daily.Range('A12').Value2) {
        throw 'The selected NBA date did not filter the saved forecasts.'
    }
    foreach ($column in $bounds.Keys) {
        $cell = $daily.Range($column + '11')
        if ($cell.Value2 -cne '' -or $cell.DisplayFormat.Interior.Color -eq 0xD6EDFC) {
            throw 'A bound with no component values should stay blank and unhighlighted.'
        }
    }
    $daily.Range('B4').Value2 = 'Latest slate'
    $daily.Range('H4').Value2 = 'Champion'
    $summary = $Book.Worksheets.Item('Forecast Journal').ListObjects.Item('V40JournalSummary')
    $detail = $Book.Worksheets.Item('Forecast Journal Detail').ListObjects.Item('V32Journal')
    if ($summary.ListRows.Count -ne 2 -or $detail.ListRows.Count -ne 4 -or
        $summary.ListColumns.Item('Forecast ID').DataBodyRange.Cells.Item(2,1).Value2 -cne 'first-archived' -or
        $summary.ListColumns.Item('Actual Home Score').DataBodyRange.Cells.Item(1,1).Value2) {
        throw 'Journal summary did not retain the first settled Champion and leave pending results blank.'
    }
}
"""
CHECK_FALLBACK = r"""
$ErrorActionPreference = 'Stop'
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
. $request.helper
Invoke-V32Native $request.workbook {
    param($Book, $Excel)
    $Excel.Calculate()
    $forecast = $Book.Worksheets.Item('Ensemble Forecast')
    $comparison = $Book.Worksheets.Item('Model Comparison')
    $daily = $Book.Worksheets.Item('Daily Ensemble Forecasts')
    if ($forecast.Range('J11').Value2 -cne 'Fallback' -or $forecast.Range('J14').Value2 -cne 'Unavailable' -or
        $forecast.Range('B16').Value2 -ne '' -or $forecast.Range('B25').Value2 -ne '' -or
        $comparison.Range('E7').Value2 -ne 0 -or $comparison.Range('I7').Value2 -or
        $daily.Range('E11').Value2 -cne 'Fallback' -or $daily.Range('F11').Value2 -ne '' -or $daily.Range('AB11').Value2 -ne '') {
        throw 'Missing ensemble inputs or prospective scores were treated as numeric results.'
    }
    if ($daily.Range('U11').Value2 -cne 'Partial (2/4)' -or $daily.Range('G11').Value2 -ne 105 -or
        $daily.Range('H11').Value2 -ne 125 -or $daily.Range('J11').Value2 -ne 110 -or
        $daily.Range('S11').Value2 -isnot [double] -or $daily.Range('S11').Value2 -ne 0 -or $daily.Range('T11').Value2 -ne 0.62) {
        throw 'Partial inputs should use available values, retain true zeroes and report incomplete models.'
    }
}
"""
CHECK_EXPIRED = r"""
$ErrorActionPreference = 'Stop'
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
. $request.helper
Invoke-V32Native $request.workbook {
    param($Book, $Excel)
    $inputs = $Book.Worksheets.Item('Game Inputs')
    $slate = $Book.Worksheets.Item('V40 Sources').ListObjects.Item('V40Slate')
    $inputs.Range('B9').Value2 = $slate.ListColumns.Item('Matchup').DataBodyRange.Cells.Item(2,1).Value2
    $Excel.Calculate()
    $forecast = $Book.Worksheets.Item('Ensemble Forecast')
    if ($forecast.Range('B4').Value2 -ne '' -or $forecast.Range('B16').Value2 -ne '') {
        throw 'A selected game remained visible after its tipoff.'
    }
}
"""


@pytest.mark.excel_com
@pytest.mark.skipif(sys.platform != "win32", reason="Windows desktop Excel COM is required")
def test_v40_bound_copy_preserves_manual_results_and_refreshes_in_desktop_excel():
    powershell = shutil.which("powershell.exe")
    if powershell is None:
        pytest.skip("Windows PowerShell is required for Excel COM")
    outputs = REPOSITORY / "outputs"
    outputs.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="v40_excel_test_", dir=outputs) as folder:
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
        workbook = scratch / "v40-synthetic.xlsx"
        _ps(powershell, "-File", "excel/build_excel_v32.ps1", "-OutputPath", str(prior), "-DataDirectory", str(data))
        _sheet_script(powershell, SAVE_MANUAL, prior)
        original_digest = hashlib.sha256(prior.read_bytes()).digest()
        original_inputs = read_workbook_inputs(prior)
        _ps(powershell, "-File", "excel/build_excel_v40.ps1", "-OutputPath", str(workbook),
            "-TemplatePath", str(prior), "-DataDirectory", str(data))
        _sheet_script(powershell, CHECK_FIRST_RUN, workbook)
        _slate(exports, available=True)
        _ps(powershell, "-File", "excel/sync_excel_v32.ps1", "-WorkbookPath", str(workbook), "-ExportsPath", str(exports))
        _sheet_script(powershell, CHECK_LIVE, workbook)
        good_digest = hashlib.sha256(workbook.read_bytes()).digest()
        write_csv(exports / "ensemble_forecasts.csv", SLATE_COLUMNS, [{"projected_home_points": "invalid"}])
        with pytest.raises(AssertionError, match="Unable to load V40Slate"):
            _ps(powershell, "-File", "excel/sync_excel_v32.ps1", "-WorkbookPath", str(workbook), "-ExportsPath", str(exports))
        assert hashlib.sha256(workbook.read_bytes()).digest() == good_digest
        for check, kwargs in ((CHECK_FALLBACK, {"available": False}), (CHECK_EXPIRED, {"available": True, "expired": True})):
            _slate(exports, **kwargs)
            _ps(powershell, "-File", "excel/sync_excel_v32.ps1", "-WorkbookPath", str(workbook), "-ExportsPath", str(exports))
            _sheet_script(powershell, check, workbook)
        assert read_workbook_inputs(workbook) == original_inputs
        assert hashlib.sha256(prior.read_bytes()).digest() == original_digest
