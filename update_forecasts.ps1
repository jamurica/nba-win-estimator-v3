[CmdletBinding()]
param(
    [string]$DataDirectory,
    [string]$PythonPath,
    [string]$GameDate,
    [string]$WorkbookPath,
    [string]$Q1WorkbookPath,
    [switch]$Menu,
    [switch]$Ensemble,
    [ValidateSet('daily','manual','force','full','rebuild','train','evaluate','model','backup','resolve','key',
        'train-ensemble','evaluate-ensemble','market','q1','fit-q1','train-q1','evaluate-q1','model-q1')]
    [string]$Operation = 'daily',
    [switch]$Offline,
    [switch]$SkipWorkbookSync,
    [switch]$ListWorkbooks
)

# Runs one Control Panel operation and then refreshes the workbooks in outputs/ that the operation affects.
# excel/launcher_workbooks.ps1 recognises the workbooks and sets the refresh scope of each operation.
# -ListWorkbooks prints that plan and exits without running Python, an operation or a refresh.
$ErrorActionPreference = 'Stop'
# Print a stopped launcher's reason as one plain line; cleanup in the finally blocks below has already run.
trap {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
. (Join-Path $PSScriptRoot 'excel\launcher_workbooks.ps1')
if (-not $DataDirectory) { $DataDirectory = Join-Path $PSScriptRoot 'data' }
if (-not $PythonPath) { $PythonPath = Join-Path $PSScriptRoot '.venv\Scripts\python.exe' }
if (!$ListWorkbooks -and -not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) {
    throw 'Create the project Python environment in .venv or supply -PythonPath.'
}
$DataDirectory = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($DataDirectory)
# Workbooks are discovered only for the default data directory; another data directory uses only explicit paths.
$discover = $DataDirectory -eq (Join-Path $PSScriptRoot 'data')
$ensembleOperation = !$Menu -and $Operation -in $launcherEnsembleOperations
$plan = Get-LauncherPlan -Root $PSScriptRoot -Discover $discover -WorkbookPath $WorkbookPath `
    -Q1WorkbookPath $Q1WorkbookPath -EnsembleOnly ($Ensemble -or $ensembleOperation)
$primary = $plan.Primary
$q1Book = $plan.Q1
# Ensemble mode follows the primary workbook's layout, not its file name.
$runEnsemble = $Ensemble -or $ensembleOperation -or ($primary -and $primary.Ensemble)
if ($ListWorkbooks) {
    Write-LauncherPlan $plan $Operation (Get-LauncherScope $Operation $SkipWorkbookSync) $runEnsemble
    return
}

$exports = Join-Path $DataDirectory 'exports\current'
[void][System.IO.Directory]::CreateDirectory($exports)
$syncFlag = Join-Path $exports ([guid]::NewGuid().ToString() + '.tmp')
$launcherLock = $null
$opened = New-Object Collections.ArrayList
$failed = @()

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
    $inputs = @($primary, $q1Book | Where-Object { $_ })
    if ($Menu -or $Operation -ne 'key') {
        # The input workbooks stay readable but cannot be saved while the operation reads them.
        foreach ($book in $inputs) {
            try {
                [void]$opened.Add([System.IO.File]::Open($book.Path, 'Open', 'Read', 'Read'))
            } catch [System.IO.IOException] {
                throw ('Save and close ' + $book.File + ' in Excel, then retry the operation.')
            }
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
    if ($opened.Count) {
        if ($primary) { $arguments += @('--workbook', $primary.Path) }
        if ($q1Book) { $arguments += @('--q1-workbook', $q1Book.Path) }
    }
    if ($Offline) { $arguments += '--offline' }
    $refreshable = @($plan.Entries | Where-Object { $_.Status -eq 'Candidate' -or $_.Role })
    if ($refreshable.Count -and -not $SkipWorkbookSync) { $arguments += @('--sync-flag', $syncFlag) }
    if ($GameDate) {
        $arguments += @('--date', $GameDate)
    }
    & $PythonPath @arguments
    $operationResult = $LASTEXITCODE
    foreach ($handle in $opened) { $handle.Dispose() }
    $opened.Clear()
    if (Test-Path -LiteralPath $syncFlag -PathType Leaf) {
        # The control panel writes the operation it ran, which is how a menu choice sets the refresh scope.
        $ran = ([IO.File]::ReadAllText($syncFlag)).Trim()
        if (!$ran) { $ran = $Operation }
        $failed = @(Invoke-LauncherRefresh $plan $ran $PSScriptRoot $exports)
    }
    if ($operationResult -ne 0) {
        throw 'Operation failed. See the status above.'
    }
    if ($failed.Count) {
        throw ('Workbook refresh failed for ' + (($failed | ForEach-Object { $_.File }) -join ', ') +
            '. Save and close Excel and run the operation again.')
    }
} finally {
    foreach ($handle in $opened) { $handle.Dispose() }
    Remove-Item -LiteralPath $syncFlag -ErrorAction SilentlyContinue
    if ($launcherLock) { $launcherLock.Dispose() }
    $env:PYTHONPATH = $previousPythonPath
    if (-not $processHasKey) {
        Remove-Item -LiteralPath Env:BALLDONTLIE_API_KEY -ErrorAction SilentlyContinue
    }
}
