import base64
import json
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from nba_win_estimator.daily_forecast import FORECAST_COLUMNS
from nba_win_estimator.elo_history import ELO_DAILY_COLUMNS, ELO_GAME_COLUMNS
from nba_win_estimator.forecast_ledger import QUALITY_COLUMNS, write_csv
from nba_win_estimator.journal_views import (
    CONFLICT_COLUMNS,
    CONTROL_COLUMNS,
    JOURNAL_COLUMNS,
    MANUAL_ISSUE_COLUMNS,
    OPERATION_COLUMNS,
    RESULT_VIEW_COLUMNS,
)
from nba_win_estimator.learning_monitor import (
    CALIBRATION_COLUMNS,
    COMPARISON_COLUMNS,
    LEARNING_COLUMNS,
)
from nba_win_estimator.model_registry import REGISTRY_COLUMNS
from nba_win_estimator.workbook_input import read_workbook_inputs

REPOSITORY = Path(__file__).resolve().parents[1]
SAVE_MANUAL = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
. $request.helper
Invoke-V32Native $request.workbook {
    param($Book, $Excel)
    $sheet = $Book.Worksheets.Item('Results Input')
    if (!$sheet.ProtectContents -or $sheet.Range('A6').Locked -ne $true -or $sheet.Range('F6').Locked -ne $false) {
        throw 'Results identity must be protected while the score cells remain editable.'
    }
    $sheet.Range('F6').Value2 = [double]111
    $sheet.Range('G6').Value2 = [double]99
    $Book.Worksheets.Item('Control Panel').Range('B19').Value2 = 'Rolling'
}
"""

CHECK_SYNC = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
. $request.helper
Invoke-V32Native $request.workbook {
    param($Book, $Excel)
    $Book.RefreshAll()
    $Excel.CalculateUntilAsyncQueriesDone()
    $Excel.Calculate()
    $results = $Book.Worksheets.Item('Results Input')
    if ($results.ListObjects.Item('V32ResultsInput').ListRows.Count -ne 2 -or
        $results.Range('H6').Value2 -cne 'API result differs' -or
        $results.Range('I6').Value2 -cne 'test-conflict' -or
        $results.Range('A7').Value2 -cne 'test:second') {
        throw 'Manual rows or fixture statuses changed while refreshing Power Query.'
    }
    if ($Book.Worksheets.Item('Game Inputs').Range('B9').Value2) {
        throw 'A stale fixture stayed selected when there were no upcoming games.'
    }
}
"""


def _ps(powershell: str, *arguments: str, script_input: str | None = None) -> str:
    process = subprocess.run(
        [powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", *arguments],
        cwd=REPOSITORY,
        input=script_input,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        check=False,
    )
    assert process.returncode == 0, process.stdout + process.stderr
    return process.stdout


def _sheet_script(powershell: str, script: str, workbook: Path) -> None:
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    request = json.dumps({"helper": str(REPOSITORY / "excel" / "workbook_v32.ps1"), "workbook": str(workbook)})
    _ps(powershell, "-EncodedCommand", encoded, script_input=request)


def _exports(output: Path) -> None:
    columns = {
        "forecast_journal": JOURNAL_COLUMNS,
        "elo_daily": ELO_DAILY_COLUMNS,
        "elo_games": ELO_GAME_COLUMNS,
        "learning_monitor": LEARNING_COLUMNS,
        "learning_calibration": CALIBRATION_COLUMNS,
        "learning_comparison": COMPARISON_COLUMNS,
        "model_registry": REGISTRY_COLUMNS,
        "control_status": CONTROL_COLUMNS,
        "operation_log": OPERATION_COLUMNS,
        "result_conflicts": CONFLICT_COLUMNS,
        "manual_result_issues": MANUAL_ISSUE_COLUMNS,
        "live_quality": QUALITY_COLUMNS,
    }
    for name, headings in columns.items():
        write_csv(output / f"{name}.csv", headings, [])
    write_csv(output / "daily_forecasts.csv", FORECAST_COLUMNS, [{
        "row_type": "status", "update_state": "no_upcoming", "message": "Synthetic integration fixture",
        "game_date": "2026-03-05", "generated_at_utc": "2026-03-05T05:30:00+00:00",
    }])


@pytest.mark.excel_com
@pytest.mark.skipif(sys.platform != "win32", reason="Windows desktop Excel COM is required")
def test_v32_sync_preserves_saved_manual_scores_across_native_refresh():
    powershell = shutil.which("powershell.exe")
    if powershell is None:
        pytest.skip("Windows PowerShell is required for Excel COM")
    outputs = REPOSITORY / "outputs"
    outputs.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="v32_excel_test_", dir=outputs) as folder:
        scratch = Path(folder)
        data = scratch / "data"
        exports = data / "exports" / "current"
        _exports(exports)
        first = {
            "fixture_id": "test:first", "game_date": "2026-03-04", "home_team_id": "BOS", "away_team_id": "NYK",
            "tipoff_utc": "2026-03-05T00:30:00+00:00", "fixture_key": "a" * 64,
            "fixture_state": "scheduled", "result_status": "awaiting_result", "can_report": True,
        }
        write_csv(exports / "results_queue.csv", RESULT_VIEW_COLUMNS, [first])
        workbook = scratch / "DAILY-test.xlsx"
        _ps(powershell, "-File", "excel/build_excel_v32.ps1", "-OutputPath", str(workbook),
            "-DataDirectory", str(data))
        _sheet_script(powershell, SAVE_MANUAL, workbook)
        controls, rows = read_workbook_inputs(workbook)
        assert controls["window"] == "Rolling"
        assert rows == [{
            **{name: value for name, value in first.items()
               if name not in ("fixture_state", "result_status", "can_report")},
            "home_score": 111, "away_score": 99,
        }]

        second = dict(first, fixture_id="test:second", fixture_key="b" * 64, home_team_id="MIA")
        disputed = dict(first, can_report=False, conflict_id="test-conflict", result_status="conflict")
        write_csv(exports / "results_queue.csv", RESULT_VIEW_COLUMNS, [second, disputed])
        write_csv(exports / "manual_result_issues.csv", MANUAL_ISSUE_COLUMNS, [{
            "fixture_id": first["fixture_id"], "fixture_key": first["fixture_key"], "message": "API result differs",
        }])
        for _ in range(2):
            _ps(powershell, "-File", "excel/sync_excel_v32.ps1", "-WorkbookPath", str(workbook),
                "-ExportsPath", str(exports))
        _sheet_script(powershell, CHECK_SYNC, workbook)
        assert read_workbook_inputs(workbook) == (controls, rows)
