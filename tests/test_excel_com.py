import base64
import csv
import json
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from nba_win_estimator.backtest import GameForecast
from nba_win_estimator.data import Game
from nba_win_estimator.modeling import PROBABILITY_MODELS

WORKBOOK = Path(__file__).resolve().parents[1] / "excel" / "NBA_Win_Estimator_v3.xlsx"
SESSION = WORKBOOK.parent / "excel_session.ps1"

# These forecasts were computed independently in Python from the pinned parameters.
EXPECTED_FULL = [0.6073453449651556, 0.3926546550348444, 3.7610178213782177,
                 223.3925159455188, 113.5767668834485, 109.8157490620703]
EXPECTED_MISSING = [0.5537539252850721, 0.44624607471492794, 1.8659853139020255,
                    225.38118413695082, 113.62358472542643, 111.7575994115244]

EXCEL_CHECK = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
if (Get-Process -Name EXCEL -ErrorAction SilentlyContinue) { 'EXCEL_IN_USE'; exit 0 }
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
. ([string]$request.session)
$excel = $null
$book = $null
$process = $null
$label = 'test_excel_com.py EXCEL_CHECK'
function SetMatch([string]$dateFormula, [string]$homeId, [string]$awayId) {
    $inputs.Range('B5').Formula2 = $dateFormula
    $inputs.Range('B6').Value2 = $homeId
    $inputs.Range('B7').Value2 = $awayId
    $calculation.Calculate()
    $dashboard.Calculate()
}
function ReadOutput {
    $values = @(foreach ($row in 11..16) { $dashboard.Range("C$row").Value2 })
    [ordered]@{
        values = $values
        status = $dashboard.Range('A4').Value2
        status_fill = $dashboard.Range('A4').DisplayFormat.Interior.Color
        missing_count = $calculation.Range('B7').Value2
        form_value = $calculation.Range('B11').Value2
        rest_value = $calculation.Range('B12').Value2
        form_missing = $calculation.Range('C11').Value2
        rest_missing = $calculation.Range('C12').Value2
    }
}
try {
    $excel = New-Object -ComObject Excel.Application
    # No Excel was running before, so this is the process the test started.
    $process = Get-ExcelSessionProcess $excel
    Register-ExcelSession $process $label
    $excel.Visible = $false
    $excel.DisplayAlerts = $false
    $excel.EnableEvents = $false
    $excel.AskToUpdateLinks = $false
    $excel.AutomationSecurity = 3
    if ($excel.Workbooks.Count -ne 0) { throw 'Expected an empty Excel session.' }
    $book = $excel.Workbooks.Open([string]$request.workbook, 0, $true)
    if ($book.ActiveSheet.Name -cne 'Dashboard') { throw 'The dashboard was not active at open.' }
    $dashboard = $book.Worksheets.Item('Dashboard')
    $calculation = $book.Worksheets.Item('Calculation')
    $inputs = $book.Worksheets.Item('Game Inputs')
    $data = $book.Worksheets.Item('Data')
    if ($inputs.Range('B8').Value2 -cne 'Synthetic' -or $inputs.Range('B12').Value2 -ne $null) {
        throw 'Public workbook must open with synthetic data and a blank CSV setting.'
    }
    if ($dashboard.ChartObjects().Count -ne 1 -or $book.Queries.Count -ne 1) {
        throw 'Expected a native chart and one Power Query.'
    }
    $null = $excel.CalculateFullRebuild()
    $full = ReadOutput
    SetMatch '=DATE(2026,1,16)' 'LAL' 'GSW'
    $missing = ReadOutput
    SetMatch '=DATE(2026,1,15)' 'bos' 'NYK'
    $unmatched = ReadOutput
    $inputs.Range('B12').Value2 = [string]$request.archive
    $archive = $data.ListObjects.Item('V3CsvRows')
    if (-not $archive.QueryTable.Refresh($false) -or $archive.ListRows.Count -ne 1) {
        throw 'Power Query did not load exactly one synthetic CSV fixture.'
    }
    $inputs.Range('B8').Formula2 = 'Local CSV'
    SetMatch '=DATE(2026,1,19)' 'BOS' 'NYK'
    $loaded = ReadOutput
    $inputs.Range('B12').Value2 = [IO.Path]::ChangeExtension([string]$request.archive, '.pending.csv')
    SetMatch '=DATE(2026,1,19)' 'BOS' 'NYK'
    $pending = ReadOutput
    @{ full = $full; missing = $missing; unmatched = $unmatched; local_csv = $loaded; pending = $pending } |
        ConvertTo-Json -Compress -Depth 6
} finally {
    # Release the sheets and tables before the workbook closes; see excel/excel_session.ps1.
    $dashboard = $calculation = $inputs = $data = $archive = $null
    Clear-ExcelComReferences
    if ($null -ne $book) {
        try { $book.Close($false) } finally { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($book) }
        $book = $null
    }
    if ($null -ne $excel) {
        try { $excel.Quit() } finally { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($excel) }
        $excel = $null
    }
    Clear-ExcelComReferences
    Close-ExcelSession $process $label
}
"""


@pytest.mark.excel_com
@pytest.mark.skipif(sys.platform != "win32", reason="Windows desktop Excel COM is required")
def test_desktop_excel_recalculates_and_refreshes_local_csv(tmp_path):
    powershell = shutil.which("powershell.exe")
    if powershell is None:
        pytest.skip("Windows PowerShell is required for Excel COM")
    game = Game("QA-LOCAL", 2026, date(2026, 1, 19), "BOS", "NYK", 135, 101)
    predictors = dict(elo_diff=45.0, form_margin_diff=3.2, rest_diff=0.0, prior_scoring_total=223.5)
    forecast = GameForecast(game, predictors, dict.fromkeys(PROBABILITY_MODELS, 0.5), 0.5, 0, 0, 0, 0)
    record = forecast.csv_row()
    archive = tmp_path / "games.csv"
    with archive.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(record))
        writer.writeheader()
        writer.writerow(record)

    encoded = base64.b64encode(EXCEL_CHECK.encode("utf-16le")).decode("ascii")
    execution = subprocess.run(
        [powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "RemoteSigned", "-WindowStyle", "Hidden",
         "-EncodedCommand", encoded],
        input=json.dumps({"workbook": str(WORKBOOK), "archive": str(archive), "session": str(SESSION)}),
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=55,
        check=False,
    )
    if execution.stdout.strip() == "EXCEL_IN_USE":
        pytest.skip("An Excel session is already running")
    assert execution.returncode == 0, execution.stderr
    result = json.loads(execution.stdout)
    assert result["full"]["values"] == pytest.approx(EXPECTED_FULL, rel=0, abs=1e-10)
    assert result["missing"]["values"] == pytest.approx(EXPECTED_MISSING, rel=0, abs=1e-10)
    assert result["missing"]["missing_count"] == 1
    assert result["missing"]["form_value"] in (None, "")
    assert result["missing"]["form_missing"] == 1
    assert result["missing"]["rest_value"] == 0
    assert result["missing"]["rest_missing"] == 0
    assert result["missing"]["status_fill"] == 0x1B587C
    assert result["unmatched"]["status"].startswith("Unavailable")
    assert result["unmatched"]["status_fill"] == 0x323294
    assert result["unmatched"]["values"] == [""] * 6
    assert result["local_csv"]["values"] == pytest.approx(EXPECTED_FULL, rel=0, abs=1e-10)
    assert result["pending"]["status"] == "Unavailable: refresh the selected local CSV"
    assert result["pending"]["values"] == [""] * 6
