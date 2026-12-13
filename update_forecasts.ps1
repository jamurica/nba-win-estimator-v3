[CmdletBinding()]
param(
    [string]$DataDirectory,
    [string]$PythonPath,
    [string]$GameDate,
    [string]$WorkbookPath,
    [switch]$Menu,
    [switch]$Ensemble,
    [ValidateSet('daily','manual','force','full','rebuild','train','evaluate','model','backup','resolve','key',
        'train-ensemble','evaluate-ensemble','market','q1','fit-q1')]
    [string]$Operation = 'daily',
    [switch]$SkipWorkbookSync
)

$ErrorActionPreference = 'Stop'
if (-not $DataDirectory) { $DataDirectory = Join-Path $PSScriptRoot 'data' }
if (-not $PythonPath) { $PythonPath = Join-Path $PSScriptRoot '.venv\Scripts\python.exe' }
if (-not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) {
    throw 'Create the project Python environment in .venv or supply -PythonPath.'
}
$DataDirectory = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($DataDirectory)
# The newest ensemble workbook wins: v4.1 adds market lines to the v4.0 layout, and v4.2 adds the Q1 sheets
# to the same V41 workbook.
$ensembleBooks = @('NBA_Win_Estimator_V41_DAILY.xlsx', 'NBA_Win_Estimator_V40_DAILY.xlsx')
$ensembleOperation = $Operation -in @('train-ensemble', 'evaluate-ensemble', 'market', 'q1', 'fit-q1')
if ($WorkbookPath) {
    $WorkbookPath = (Resolve-Path -LiteralPath $WorkbookPath).Path
} else {
    $defaultData = Join-Path $PSScriptRoot 'data'
    $defaultBook = Join-Path $PSScriptRoot 'outputs\NBA_Win_Estimator_DAILY.xlsx'
    if ($DataDirectory -eq $defaultData) {
        $WorkbookPath = $ensembleBooks |
            ForEach-Object { Join-Path $PSScriptRoot ('outputs\' + $_) } |
            Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } |
            Select-Object -First 1
        if (!$WorkbookPath -and !$Ensemble -and !$ensembleOperation -and (Test-Path -LiteralPath $defaultBook -PathType Leaf)) {
            $WorkbookPath = $defaultBook
        }
    }
}
$runEnsemble = $Ensemble -or $ensembleOperation -or ($WorkbookPath -and ([IO.Path]::GetFileName($WorkbookPath) -in $ensembleBooks))
$exports = Join-Path $DataDirectory 'exports\current'
[void][System.IO.Directory]::CreateDirectory($exports)
$syncFlag = Join-Path $exports ([guid]::NewGuid().ToString() + '.tmp')
$launcherLock = $null
$savedWorkbook = $null

$previousPythonPath = $env:PYTHONPATH
$processHasKey = [bool][Environment]::GetEnvironmentVariable(
    'BALLDONTLIE_API_KEY', 'Process'
)
try {
    try {
        $launcherLock = [System.IO.File]::Open((Join-Path $exports 'launcher.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
    } catch [System.IO.IOException] {
        throw 'A workbook operation is already running. Wait for it to finish.'
    }
    if ($WorkbookPath -and ($Menu -or $Operation -ne 'key')) {
        try {
            $savedWorkbook = [System.IO.File]::Open($WorkbookPath, 'Open', 'Read', 'Read')
        } catch [System.IO.IOException] {
            throw 'Save and close the daily workbook in Excel, then retry the operation.'
        }
    }
    if (-not $processHasKey) {
        $env:BALLDONTLIE_API_KEY = [Environment]::GetEnvironmentVariable(
            'BALLDONTLIE_API_KEY', 'User'
        )
    }
    $env:PYTHONPATH = Join-Path $PSScriptRoot 'src'
    $command = if ($Menu) { 'menu' } else { $Operation }
    $arguments = @('-m', 'nba_win_estimator.control_panel', $command, '--data-dir', $DataDirectory)
    if ($runEnsemble) { $arguments += '--ensemble' }
    if ($savedWorkbook) {
        $arguments += @('--workbook', $WorkbookPath)
        if (-not $SkipWorkbookSync) { $arguments += @('--sync-flag', $syncFlag) }
    }
    if ($GameDate) {
        $arguments += @('--date', $GameDate)
    }
    & $PythonPath @arguments
    $operationResult = $LASTEXITCODE
    if ($savedWorkbook) {
        $savedWorkbook.Dispose()
        $savedWorkbook = $null
    }
    if (Test-Path -LiteralPath $syncFlag -PathType Leaf) {
        try {
            & (Join-Path $PSScriptRoot 'excel\sync_excel_v32.ps1') -WorkbookPath $WorkbookPath -ExportsPath $exports
            Write-Host ('Workbook refreshed. Open ' + [IO.Path]::GetFileName($WorkbookPath) + ' to view the result.')
        } catch {
            throw ('Workbook synchronization failed after the operation. Save and close Excel and retry. ' + $_.Exception.Message)
        }
    }
    if ($operationResult -ne 0) {
        throw 'Operation failed. See the status above.'
    }
} finally {
    if ($savedWorkbook) { $savedWorkbook.Dispose() }
    Remove-Item -LiteralPath $syncFlag -ErrorAction SilentlyContinue
    if ($launcherLock) { $launcherLock.Dispose() }
    $env:PYTHONPATH = $previousPythonPath
    if (-not $processHasKey) {
        Remove-Item -LiteralPath Env:BALLDONTLIE_API_KEY -ErrorAction SilentlyContinue
    }
}
