import base64
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from excel_processes import ExcelSession, is_running

REPOSITORY = Path(__file__).resolve().parents[1]

# Several Excel sessions in one PowerShell process, as the launcher runs its syncs. A Power Query table gives the
# workbook a sheet-scoped ExternalData_1 name, as every query table in the v3.2 to Q1 workbooks has: a Name object of
# that kind, still referenced when the workbook closed, used to keep Excel running after Quit.
SESSIONS = r"""
$ErrorActionPreference = 'Stop'
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
. ([string]$request.helper)
. ([string]$request.queries)
. ([string]$request.package)
New-Q1PPackage ([string]$request.workbook)

function Get-Session([int]$Index) {
    $line = @(Get-Content -LiteralPath $env:NBA_EXCEL_PID_FILE | Where-Object { $_ -like 'started*' })[$Index]
    $fields = $line -split "`t"
    [pscustomobject]@{Pid=[int]$fields[1]; Started=[long]$fields[2]}
}
function Test-Running($Session) {
    $process = Get-Process -Id $Session.Pid -ErrorAction SilentlyContinue
    return $null -ne $process -and $process.StartTime.ToFileTimeUtc() -eq $Session.Started
}

$results = [ordered]@{}
Invoke-V32Native ([string]$request.workbook) {
    param($Book, $Excel)
    $view = @{Name='CleanupRows'; Sheet='Guide'; Anchor='A5'; File='synthetic'; Columns=@('fixture_id|Fixture ID')}
    Add-V32Query $Book $view '' 'let Source = #table({"Fixture ID"}, {{"test:first"}, {"test:second"}}) in Source'
    $null = $Book.Names.Add('CleanupInput', '=Guide!$A$1')
}
$results.layout = Test-Running (Get-Session 0)

Invoke-V32Native ([string]$request.workbook) {
    param($Book, $Excel)
    $Excel.Calculate()
    if (!@($Book.Names | Where-Object { $_.Name -ceq 'CleanupInput' }).Count) { throw 'The name was not saved.' }
    $script:external = @($Book.Names | Where-Object { $_.Name -like '*!ExternalData_*' } | ForEach-Object { $_.Name })
}
$results.external_names = $script:external
$results.names = Test-Running (Get-Session 1)

try {
    Invoke-V32Native ([string]$request.workbook) {
        param($Book, $Excel)
        $names = @($Book.Names | ForEach-Object { $_ })
        $range = $Book.Worksheets.Item(1).Range('A1:C1')
        $range.Value2 = [double]3
        throw ('Failure midway with ' + $names.Count + ' names held')
    }
    $results.thrown = ''
} catch {
    $results.thrown = $_.Exception.Message
}
$results.failure = Test-Running (Get-Session 2)

Invoke-V32Native ([string]$request.workbook) {
    param($Book, $Excel)
    $null = @($Book.Names | ForEach-Object { $_.RefersTo })
}
$results.again = Test-Running (Get-Session 3)

# Output that goes straight on to the host, as from build_excel_v32.ps1, while the action holds the query table sheet.
Invoke-V32Native ([string]$request.workbook) {
    param($Book, $Excel)
    $sheet = $Book.Worksheets.Item('Guide')
    'Session output: ' + $sheet.ListObjects.Count + ' table'
}
$results.output = Test-Running (Get-Session 4)
$results.stopped = @(Get-Content -LiteralPath $env:NBA_EXCEL_PID_FILE | Where-Object { $_ -like 'stopped*' } |
    ForEach-Object { [string]$_ })
$results | ConvertTo-Json -Compress
"""


# A reference that the script keeps past the close, here in a global variable, cannot be collected: Excel then stays
# and the session stops its own process as a last resort.
HELD_REFERENCE = r"""
$ErrorActionPreference = 'Stop'
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
. ([string]$request.helper)
. ([string]$request.queries)
. ([string]$request.package)
New-Q1PPackage ([string]$request.workbook)
Invoke-V32Native ([string]$request.workbook) {
    param($Book, $Excel)
    $view = @{Name='CleanupRows'; Sheet='Guide'; Anchor='A5'; File='synthetic'; Columns=@('fixture_id|Fixture ID')}
    Add-V32Query $Book $view '' 'let Source = #table({"Fixture ID"}, {{"test:first"}}) in Source'
}
Invoke-V32Native ([string]$request.workbook) {
    param($Book, $Excel)
    $global:heldName = $Book.Names.Item('Guide!ExternalData_1')
}
$stops = @($global:NbaExcelStoppedSessions | ForEach-Object { [pscustomobject]@{Pid=$_.Pid; Step=$_.Step} })
$records = @(Get-Content -LiteralPath $env:NBA_EXCEL_PID_FILE | ForEach-Object { [string]$_ })
ConvertTo-Json -Compress -InputObject @{stops=$stops; records=$records}
"""


def _run_sessions(script: str, tmp_path, timeout: int = 300) -> tuple[subprocess.CompletedProcess, dict]:
    powershell = shutil.which("powershell.exe")
    if powershell is None:
        pytest.skip("Windows PowerShell is required for Excel COM")
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    request = {"helper": str(REPOSITORY / "excel" / "workbook_v32.ps1"),
               "queries": str(REPOSITORY / "excel" / "queries_v32.ps1"),
               "package": str(REPOSITORY / "excel" / "queries_q1.ps1"), "workbook": str(tmp_path / "cleanup.xlsx")}
    process = subprocess.run(
        [powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
        input=json.dumps(request), capture_output=True, encoding="utf-8", errors="replace", timeout=timeout, check=False,
    )
    assert process.returncode == 0, process.stdout + process.stderr
    return process, json.loads(process.stdout.strip().splitlines()[-1])


@pytest.mark.excel_com
@pytest.mark.skipif(sys.platform != "win32", reason="Windows desktop Excel COM is required")
def test_excel_sessions_end_their_own_excel_process_also_after_names_and_failures(tmp_path):
    process, result = _run_sessions(SESSIONS, tmp_path)
    # The workbook has the query table name that used to keep Excel running.
    external = result["external_names"]
    assert (external if isinstance(external, list) else [external]) == ["Guide!ExternalData_1"]
    assert result["thrown"].startswith("Failure midway")
    assert "Session output: 1 table" in process.stdout.splitlines()
    # Each session's Excel had exited by the time Invoke-V32Native returned, without being stopped.
    sessions = ("layout", "names", "failure", "again", "output")
    assert {key: result[key] for key in sessions} == dict.fromkeys(sessions, False)
    assert not result["stopped"]


def _as_list(value) -> list:
    return value if isinstance(value, list) else [value]


@pytest.mark.excel_com
@pytest.mark.skipif(sys.platform != "win32", reason="Windows desktop Excel COM is required")
@pytest.mark.filterwarnings("ignore:Excel did not exit after Quit")
def test_a_session_whose_excel_does_not_exit_stops_only_its_own_process(tmp_path):
    process, result = _run_sessions(HELD_REFERENCE, tmp_path)
    records = [line.split("\t") for line in _as_list(result["records"])]
    started = [fields[1:3] for fields in records if fields[0] == "started"]
    stopped = [fields[1:3] for fields in records if fields[0] == "stopped"]
    # The first session exited by itself; the second session stopped its own process, by PID and start time.
    assert len(started) == 2 and stopped == [started[1]]
    assert [(stop["Pid"], stop["Step"]) for stop in _as_list(result["stops"])] == [
        (int(started[1][0]), "command cleanup.xlsx")]
    assert "did not exit 30 s after Quit and was stopped" in process.stdout + process.stderr
    assert not is_running(ExcelSession(int(started[1][0]), int(started[1][1]), "held reference"))


FAKE_SYNC = r"""
param([string]$WorkbookPath, [string]$ExportsPath)
if ($null -eq $global:NbaExcelStoppedSessions) { $global:NbaExcelStoppedSessions = New-Object Collections.ArrayList }
$name = [IO.Path]::GetFileName($WorkbookPath)
[void]$global:NbaExcelStoppedSessions.Add([pscustomobject]@{Pid=4242; Started=(Get-Date); Step="sync_excel_v32.ps1 $name"})
if ($name -like 'Q1*') { throw 'Synthetic sync failure.' }
[pscustomobject]@{Status='Refreshed'; Backup=''}
"""
LAUNCHER = r"""
$ErrorActionPreference = 'Stop'
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
. ([string]$request.launcher)
function New-Entry([string]$File, [string]$Role) {
    [pscustomobject]@{File=$File; Path=(Join-Path ([string]$request.root) $File); Layout='V41'; Product='full-game'; Rank=3
        Ensemble=$true; Sync='fake_sync.ps1'; Status='Candidate'; Reason=''; Role=$Role; Seconds=$null}
}
$primary = New-Entry 'DAILY.xlsx' 'primary'
$q1 = New-Entry 'Q1.xlsx' 'q1'
$plan = [pscustomobject]@{Entries=@($primary, $q1); Primary=$primary; Q1=$q1}
$failed = @(Invoke-LauncherRefresh $plan 'daily' ([string]$request.root) ([string]$request.root))
'FAILED ' + (@($failed | ForEach-Object { $_.File }) -join ',')
'LEFT ' + [string]($null -eq $global:NbaExcelStoppedSessions)
"""


@pytest.mark.skipif(shutil.which("powershell.exe") is None, reason="Windows PowerShell is required")
def test_launcher_summary_names_the_workbook_step_and_pid_of_an_excel_that_a_sync_stopped(tmp_path):
    (tmp_path / "excel").mkdir()
    (tmp_path / "excel" / "fake_sync.ps1").write_text(FAKE_SYNC, encoding="utf-8")
    encoded = base64.b64encode(LAUNCHER.encode("utf-16le")).decode("ascii")
    request = {"launcher": str(REPOSITORY / "excel" / "launcher_workbooks.ps1"), "root": str(tmp_path)}
    process = subprocess.run(
        [shutil.which("powershell.exe"), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-EncodedCommand", encoded],
        input=json.dumps(request), capture_output=True, encoding="utf-8", errors="replace", timeout=120, check=False,
    )
    assert process.returncode == 0, process.stdout + process.stderr
    lines = [line.strip() for line in process.stdout.splitlines()]
    stopped = [line for line in lines if line.startswith("Excel stopped")]
    assert stopped == [
        "Excel stopped DAILY.xlsx  [V41]  step sync_excel_v32.ps1 DAILY.xlsx: Excel process 4242 did not exit after "
        "Quit; the sync stopped it. Other Excel processes were not touched.",
        "Excel stopped Q1.xlsx  [V41]  step sync_excel_v32.ps1 Q1.xlsx: Excel process 4242 did not exit after "
        "Quit; the sync stopped it. Other Excel processes were not touched.",
    ]
    # The failed sync is still reported as failed, and the launcher clears the record afterwards.
    assert any(line.startswith("Failed") and "Synthetic sync failure." in line for line in lines)
    assert "FAILED Q1.xlsx" in lines and "LEFT True" in lines