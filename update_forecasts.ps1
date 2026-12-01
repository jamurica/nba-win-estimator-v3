[CmdletBinding()]
param(
    [string]$DataDirectory,
    [string]$PythonPath,
    [string]$GameDate
)

$ErrorActionPreference = 'Stop'
if (-not $DataDirectory) { $DataDirectory = Join-Path $PSScriptRoot 'data' }
if (-not $PythonPath) { $PythonPath = Join-Path $PSScriptRoot '.venv\Scripts\python.exe' }
if (-not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) {
    throw 'Set PythonPath to the Python executable for the project environment.'
}

$previousPythonPath = $env:PYTHONPATH
$processHasKey = [bool][Environment]::GetEnvironmentVariable(
    'BALLDONTLIE_API_KEY', 'Process'
)
try {
    if (-not $processHasKey) {
        $env:BALLDONTLIE_API_KEY = [Environment]::GetEnvironmentVariable(
            'BALLDONTLIE_API_KEY', 'User'
        )
    }
    $env:PYTHONPATH = Join-Path $PSScriptRoot 'src'
    $arguments = @('-m', 'nba_win_estimator.daily_forecast', '--data-dir', $DataDirectory)
    if ($GameDate) {
        $arguments += @('--date', $GameDate)
    }
    & $PythonPath @arguments
    if ($LASTEXITCODE -ne 0) {
        throw 'Forecast update failed. See the status above.'
    }
} finally {
    $env:PYTHONPATH = $previousPythonPath
    if (-not $processHasKey) {
        Remove-Item -LiteralPath Env:BALLDONTLIE_API_KEY -ErrorAction SilentlyContinue
    }
}
