import hashlib
import shutil
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
from zipfile import ZipFile
from zoneinfo import ZoneInfo

import pytest
from test_v32_excel_com import SAVE_MANUAL, _exports, _ps, _sheet_script

from nba_win_estimator.daily_forecast import FORECAST_COLUMNS
from nba_win_estimator.forecast_ledger import write_csv
from nba_win_estimator.journal_views import RESULT_VIEW_COLUMNS
from nba_win_estimator.v40_live import COMPARISON_COLUMNS, SLATE_COLUMNS
from nba_win_estimator.workbook_input import read_workbook_inputs

REPOSITORY = Path(__file__).resolve().parents[1]
DEMO = REPOSITORY / "excel" / "NBA_Win_Estimator_v4.0.xlsx"


def test_v40_demo_keeps_v32_structure_and_adds_macro_free_comparison_views():
    with ZipFile(REPOSITORY / "excel" / "NBA_Win_Estimator_v3.2.xlsx") as original, ZipFile(DEMO) as demo:
        def sheet_names(package):
            return {sheet.attrib["name"] for sheet in ET.fromstring(package.read("xl/workbook.xml")).findall(".//{*}sheet")}

        assert sheet_names(demo) - sheet_names(original) == {"Ensemble Forecast", "Model Comparison", "V40 Sources"}
        assert not sheet_names(original) - sheet_names(demo)
        assert not any(name.lower().endswith("vbaproject.bin") for name in demo.namelist())
        assert b"[SYNTH-01]" in demo.read("xl/sharedStrings.xml")
        assert b"Demo retrospective" in demo.read("xl/sharedStrings.xml")
        assert b"Demo prospective" in demo.read("xl/sharedStrings.xml")
        assert b"bdl:" not in demo.read("xl/sharedStrings.xml")
        for package, size in ((original, 15), (demo, 17)):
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
        {**common, "row_type": "forecast", "variant": "Champion", "state": "Production" if available else "Fallback"},
    ]
    for variant in ("M1", "M2", "M3", "M4", "ensemble"):
        if not available and variant in ("M3", "ensemble"):
            rows.append({"row_type": "availability", "matchup": matchup, "variant": variant, "state": "Unavailable",
                         "message": "Missing verified possession inputs"})
        else:
            rows.append({**common, "row_type": "forecast", "variant": variant, "state": "Shadow", "strategy": "separate",
                         "margin_weight": 0, "total_weight": 0.25, "home_points_80_low": 97, "home_points_80_high": 125})
    write_csv(exports / "ensemble_forecasts.csv", SLATE_COLUMNS, rows)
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
    if ($forecast.Range('B6').Value2 -cne 'Run Daily Update to load an ensemble slate.' -or
        $comparison.Range('A4').Value2 -cne 'No comparison exports loaded. Run Evaluate Ensemble Models.' -or
        $forecast.Range('B16').Value2 -or $comparison.Range('E7').Value2) {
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
    if ($Book.Queries.Count -ne 17 -or $forecast.Range('B11').Value2 -ne 111 -or
        $forecast.Range('D11').Value2 -ne 0 -or $forecast.Range('H12').Value2 -ne 0 -or
        $comparison.Range('E7').Value2 -ne 1 -or $comparison.Range('I7').Value2 -ne 8.2 -or
        $forecast.Range('B25').Value2 -cne '97 to 125') {
        throw 'Workbook did not load the synthetic test projections and comparison metrics.'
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
    if ($forecast.Range('J11').Value2 -cne 'Fallback' -or $forecast.Range('J14').Value2 -cne 'Unavailable' -or
        $forecast.Range('B16').Value2 -ne '' -or $forecast.Range('B25').Value2 -ne '' -or
        $comparison.Range('E7').Value2 -ne 0 -or $comparison.Range('I7').Value2) {
        throw 'Missing ensemble inputs or prospective scores were treated as numeric results.'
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
