[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$OutputPath,
    [string]$TemplatePath,
    [string]$DataDirectory,
    [string]$ReplayCsvPath,
    [string]$HistoryQualityCsvPath
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'workbook_v32.ps1')
. (Join-Path $PSScriptRoot 'queries_v32.ps1')
. (Join-Path $PSScriptRoot 'views_v32.ps1')

if (!$TemplatePath) { $TemplatePath = Join-Path $PSScriptRoot 'NBA_Win_Estimator_v3.1.xlsx' }
$template = Get-V32Path $TemplatePath
$output = Get-V32Path $OutputPath
if (![IO.File]::Exists($template) -or [IO.Path]::GetExtension($template) -ine '.xlsx') {
    throw 'TemplatePath must be the clean published v3.1 workbook.'
}
if ([IO.Path]::GetExtension($output) -ine '.xlsx' -or (Test-Path -LiteralPath $output)) {
    throw 'OutputPath must be a new .xlsx file. Existing workbooks are never rebuilt in place.'
}

$private = [bool]$DataDirectory
$exports = ''
if ($private) {
    Assert-V32PrivateWorkbook $output
    $data = Get-V32Path $DataDirectory
    $exports = Join-Path $data 'exports/current'
    if (!$ReplayCsvPath) {
        $ReplayCsvPath = @('holdout','development') | ForEach-Object {
            Join-Path $data ("exports/v31/$_/history_forecasts.csv")
        } | Where-Object { [IO.File]::Exists($_) } | Select-Object -First 1
    }
    if (!$HistoryQualityCsvPath) {
        $HistoryQualityCsvPath = @('holdout','development') | ForEach-Object {
            Join-Path $data ("exports/v31/$_/history_quality.csv")
        } | Where-Object { [IO.File]::Exists($_) } | Select-Object -First 1
    }
}
elseif ($ReplayCsvPath -or $HistoryQualityCsvPath) {
    throw 'Local historical exports require a private build with DataDirectory.'
}
foreach ($parameter in @('ReplayCsvPath','HistoryQualityCsvPath')) {
    $value = Get-Variable -Name $parameter -ValueOnly
    if (!$value) { continue }
    $resolved = Get-V32Path $value
    if ($resolved -notmatch '^[A-Za-z]:[\\/]' -or ![IO.File]::Exists($resolved) -or
        [IO.Path]::GetExtension($resolved) -ine '.csv') {
        throw ('Expected an existing local CSV in ' + $parameter + '.')
    }
    Set-Variable -Name $parameter -Value $resolved
}

$originalHash = (Get-FileHash -LiteralPath $template -Algorithm SHA256).Hash
$stage = New-V32Stage $output
try {
    [IO.File]::Copy($template, $stage)
    Invoke-V32Native $stage {
        param($Book, $Excel)
        if ($Book.Worksheets.Count -ne 12 -or $Book.Queries.Count -ne 5 -or
            $Book.Worksheets.Item('Game Inputs').Range('B8').Value2 -cne 'Demo' -or
            $Book.Worksheets.Item('Game Inputs').Range('B12').Value2) {
            throw 'The v3.2 builder requires the clean published v3.1 workbook in Demo mode.'
        }
        $Book.RemovePersonalInformation = $true
        $sheets = @{}
        foreach ($name in @('Control Panel','Results Input','Forecast Journal','Elo Tracker','Learning Monitor',
            'Model Registry','Historical Replay','V32 Sources')) {
            $sheet = $Book.Worksheets.Add([Type]::Missing, $Book.Worksheets.Item($Book.Worksheets.Count))
            $sheet.Name = $name
            $sheets[$name] = $sheet
        }
        Set-V31QueryPaths $Book $exports $ReplayCsvPath $HistoryQualityCsvPath
        foreach ($view in $v32Views) { Add-V32Query $Book $view $exports }
        Set-V32ResultsView $sheets['Results Input']
        Set-V32JournalView $sheets['Forecast Journal']
        Set-V32RegistryView $Book $sheets['Model Registry']
        Set-V32EloView $Book $sheets['Elo Tracker'] $Excel
        Set-V32LearningView $Book $sheets['Learning Monitor'] $Excel
        Set-V32ControlView $Book $sheets['Control Panel'] $private
        Set-V32ReplayView $sheets['Historical Replay']
        Set-V32Guide $Book
        $resultsAdded = 0
        if ($private) {
            $resultsAdded = Update-V32Results $Book $exports
            $Book.Worksheets.Item('Game Inputs').Range('B8').Value2 = 'Current Forecast'
            Select-V32CurrentFixture $Book $Excel
        }
        $sheets['V32 Sources'].Visible = 0
        Set-V32Window $Excel $sheets['Results Input'] 5
        Set-V32Window $Excel $sheets['Forecast Journal'] 5 3
        Set-V32Window $Excel $sheets['Elo Tracker'] 7
        Set-V32Window $Excel $sheets['Learning Monitor'] 6 2
        Set-V32Window $Excel $sheets['Model Registry'] 5
        Set-V32Window $Excel $sheets['Historical Replay'] 6
        Set-V32Window $Excel $sheets['Control Panel'] 0
        if (!$private) { $Book.Worksheets.Item('Dashboard').Activate() }
        [pscustomobject]@{
            Path=$output
            Mode=$Book.Worksheets.Item('Game Inputs').Range('B8').Value2
            Queries=$Book.Queries.Count
            ResultRowsAdded=$resultsAdded
        }
    }
    if ((Get-FileHash -LiteralPath $template -Algorithm SHA256).Hash -cne $originalHash) {
        throw 'The v3.1 template changed during the build.'
    }
    [IO.File]::Move($stage, $output)
}
finally {
    if ([IO.File]::Exists($stage)) { [IO.File]::Delete($stage) }
    [IO.Directory]::Delete((Split-Path -Parent $stage))
}
