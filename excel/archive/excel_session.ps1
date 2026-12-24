# Ends the Excel sessions that the excel scripts start through COM, so that no Excel process of theirs keeps running.
#
# Excel does not exit if some COM objects of a workbook are still referenced when the workbook closes. The Name
# objects of query tables ('Sheet'!ExternalData_1 and so on), which a script gets when it reads Workbook.Names, are
# one known case. Excel then stays idle with no workbook open, also after the PowerShell process that started it has
# ended. Releasing the objects after the workbook has closed is too late. PowerShell releases them only at garbage
# collection, so a session collects them before it closes its workbooks.
#
# The objects must also be unreachable by then. When a scriptblock writes output that goes straight on to the host,
# its local variables stay reachable after it returns, so a worksheet held in one kept Excel running. A session
# therefore collects the output of its action and writes it only after Excel has exited.
#
# Each session records its own Excel process: the process ID from the window handle, and the start time. Only that
# process is ever waited for or stopped; any other Excel process, such as the user's own, is never touched.
# When NBA_EXCEL_PID_FILE is set, as the excel_com tests do, every session appends a line to that file.
[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidGlobalVars', '',
    Justification='The launcher reads the stopped sessions of the sync scripts that it runs in the same process.')]
param()

if (!('NbaWinEstimatorExcel.WindowProcess' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
namespace NbaWinEstimatorExcel {
    public static class WindowProcess {
        [DllImport("user32.dll")]
        public static extern uint GetWindowThreadProcessId(IntPtr window, out uint processId);
    }
}
'@
}

function Get-ExcelSessionProcess($Application) {
    # The process behind an Excel.Application object, found from its main window handle.
    $processId = [uint32]0
    $thread = [NbaWinEstimatorExcel.WindowProcess]::GetWindowThreadProcessId([IntPtr][long]$Application.Hwnd, [ref]$processId)
    if (!$thread -or !$processId) { throw 'Unable to verify Excel process ownership.' }
    return Get-Process -Id $processId
}

function Write-ExcelSessionRecord([string]$Kind, $Process, [string]$Label) {
    $file = $env:NBA_EXCEL_PID_FILE
    if (!$file) { return }
    $line = '{0}{1}{2}{1}{3}{1}{4}' -f $Kind, "`t", $Process.Id, $Process.StartTime.ToFileTimeUtc(), ($Label -replace '\s+', ' ')
    [IO.File]::AppendAllText($file, $line + [Environment]::NewLine)
}

function Register-ExcelSession($Process, [string]$Label) {
    # Call once the process is known to be the one this script started.
    Write-ExcelSessionRecord 'started' $Process $Label
}

function Clear-ExcelComReferences {
    # Releases the COM objects that the script no longer references. Two passes: finalizers can free more objects.
    [GC]::Collect()
    [GC]::WaitForPendingFinalizers()
    [GC]::Collect()
    [GC]::WaitForPendingFinalizers()
}

function Close-ExcelSession($Process, [string]$Label, [int]$Seconds = 30) {
    # Waits for the session's own Excel process to exit after Quit. If it is still running, stops that process only:
    # the Process object holds a handle to it, so a later process that reuses the ID cannot be hit.
    # A stop is recorded in $global:NbaExcelStoppedSessions for the launcher summary. Writes nothing to the pipeline.
    if ($null -eq $Process -or $Process.WaitForExit($Seconds * 1000)) { return }
    $started = $Process.StartTime
    $current = Get-Process -Id $Process.Id -ErrorAction SilentlyContinue
    if ($null -eq $current -or $current.StartTime -ne $started) { return }
    $Process.Kill()
    $null = $Process.WaitForExit(10000)
    Write-ExcelSessionRecord 'stopped' $Process $Label
    # Get-Variable, because the build scripts run under Set-StrictMode, where reading an unset variable fails.
    if ($null -eq (Get-Variable -Name NbaExcelStoppedSessions -Scope Global -ValueOnly -ErrorAction SilentlyContinue)) {
        $global:NbaExcelStoppedSessions = New-Object Collections.ArrayList
    }
    [void]$global:NbaExcelStoppedSessions.Add([pscustomobject]@{Pid=$Process.Id; Started=$started; Step=$Label})
    Write-Warning ('Excel process {0} ({1}) did not exit {2} s after Quit and was stopped.' -f $Process.Id, $Label, $Seconds)
}
