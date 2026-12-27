[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$OutputPath,
    [string]$TemplatePath,
    [string]$DataDirectory,
    [string]$ReplayCsvPath,
    [string]$HistoryQualityCsvPath
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'workbook_v32.ps1')
. (Join-Path $PSScriptRoot 'queries_v32.ps1')
. (Join-Path $PSScriptRoot 'queries_v40.ps1')
. (Join-Path $PSScriptRoot 'views_v40.ps1')

$demoTemplate = Join-Path $PSScriptRoot 'NBA_Win_Estimator_v3.2.xlsx'
if (!$TemplatePath) { $TemplatePath = $demoTemplate }
$template = Get-V32Path $TemplatePath
$output = Get-V32Path $OutputPath
$private = [bool]$DataDirectory
$fromDemo = $template -ieq $demoTemplate
if (![IO.File]::Exists($template) -or [IO.Path]::GetExtension($template) -ine '.xlsx') {
    throw 'TemplatePath must be a saved v3.2 or v4.0 .xlsx workbook.'
}
if ([IO.Path]::GetExtension($output) -ine '.xlsx' -or (Test-Path -LiteralPath $output)) {
    throw 'OutputPath must be a new .xlsx file. Existing workbooks are never rebuilt in place.'
}
if (!$private -and (!$fromDemo -or $ReplayCsvPath -or $HistoryQualityCsvPath)) {
    throw 'A Demo build must use the published v3.2 template and blank paths.'
}

$exports = ''
if ($private) {
    Assert-V32PrivateWorkbook $output
    $data = Get-V32Path $DataDirectory
    $exports = Join-Path $data 'exports/current'
    if (!$fromDemo) {
        Assert-V32PrivateWorkbook $template
        if ($ReplayCsvPath -or $HistoryQualityCsvPath) {
            throw 'A bound private template keeps its existing replay paths.'
        }
    } else {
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

$hash = (Get-FileHash -LiteralPath $template -Algorithm SHA256).Hash
$stage = New-V32Stage $output
try {
    [IO.File]::Copy($template, $stage)
    Invoke-V32Native $stage {
        param($Book, $Excel)
        $sheets = @($Book.Worksheets | ForEach-Object { $_.Name })
        $hasDaily = $private -and $Book.Queries.Count -eq 19 -and $Book.Worksheets.Count -eq 25 -and
            'Daily Ensemble Forecasts' -in $sheets -and 'Forecast Journal Detail' -in $sheets
        if ($hasDaily -and !$Book.HasVBProject) {
            Refresh-V32Workbook $Book $exports
            Refresh-V40Workbook $Book $exports
            $view = $v40DailyViews[0]
            $query = $Book.Queries.Item($view.Name)
            $formula = Get-V40Query $view $exports
            $source = $Book.Worksheets.Item($view.Sheet).ListObjects.Item($view.Name)
            if ((Get-V32FormulaHash $query.Formula) -cne (Get-V32FormulaHash $formula)) {
                $query.Formula = $formula
                Invoke-V32Refresh $source $view.Name
            }
            if ($source.ListColumns.Count -ne ($view.Columns.Count + $view.DerivedColumns)) {
                throw ('Unexpected query schema for ' + $view.Name + '.')
            }
            $daily = $Book.Worksheets.Item('Daily Ensemble Forecasts')
            Update-V40DailyEnsembleView $Book $daily
            Set-V32Window $Excel $daily 10 4
            [pscustomobject]@{Path=$output; Mode=$Book.Worksheets.Item('Game Inputs').Range('B8').Value2;
                Queries=$Book.Queries.Count; ResultRowsAdded=0}
            return
        }
        $wasV40 = $private -and $Book.Queries.Count -eq 17 -and 'Ensemble Forecast' -in $sheets -and 'V40 Sources' -in $sheets
        $wasV32 = $Book.Worksheets.Count -eq 20 -and $Book.Queries.Count -eq 15
        if ((!$wasV40 -and !$wasV32) -or $Book.HasVBProject -or 'Daily Ensemble Forecasts' -in $sheets -or
            'Forecast Journal Detail' -in $sheets) {
            throw 'Use the macro-free v3.2 workbook or a supported private v4.0 workbook.'
        }
        $inputs = $Book.Worksheets.Item('Game Inputs')
        $Book.RemovePersonalInformation = $true
        if ($fromDemo) {
            if ($inputs.Range('B8').Value2 -cne 'Demo' -or $inputs.Range('B12').Value2) {
                throw 'Expected the published v3.2 workbook in Demo mode.'
            }
            foreach ($view in $v32Views) {
                $query = $Book.Queries.Item($view.Name)
                if ((Get-V32FormulaHash $query.Formula) -cne (Get-V32FormulaHash (Get-V32Query $view ''))) {
                    throw ('The Demo template source has changed for ' + $view.Name + '.')
                }
                if ($private) { $query.Formula = Get-V32Query $view (Get-V32SourcePath $exports $view.File) }
            }
            if ($private) { Set-V31QueryPaths $Book $exports $ReplayCsvPath $HistoryQualityCsvPath }
        }
        if ($private) { Refresh-V32Workbook $Book $exports }
        if ($wasV40) {
            Refresh-V40Workbook $Book $exports
            $forecast = $Book.Worksheets.Item('Ensemble Forecast')
            $sources = $Book.Worksheets.Item('V40 Sources')
        } else {
            $forecast = $Book.Worksheets.Add([Type]::Missing, $Book.Worksheets.Item('Daily Forecasts'))
            $forecast.Name = 'Ensemble Forecast'
            $compare = $Book.Worksheets.Add([Type]::Missing, $forecast)
            $compare.Name = 'Model Comparison'
            $sources = $Book.Worksheets.Add([Type]::Missing, $Book.Worksheets.Item($Book.Worksheets.Count))
            $sources.Name = 'V40 Sources'
            foreach ($view in $v40Views) { Add-V32Query $Book $view $exports (Get-V40Query $view $exports) }
            Set-V40ForecastView $forecast $private
            Set-V40ComparisonView $compare $private
            Set-V40Navigation $Book $private
            Set-V32Window $Excel $compare 6 2
            Set-V32Window $Excel $forecast 0
        }
        $daily = $Book.Worksheets.Add([Type]::Missing, $Book.Worksheets.Item('Daily Forecasts'))
        $daily.Name = 'Daily Ensemble Forecasts'
        $detail = $Book.Worksheets.Item('Forecast Journal')
        $detail.Name = 'Forecast Journal Detail'
        $summary = $Book.Worksheets.Add($detail)
        $summary.Name = 'Forecast Journal'
        foreach ($view in $v40DailyViews) { Add-V32Query $Book $view $exports (Get-V40Query $view $exports) }
        Set-V40DailyEnsembleView $Book $daily $private
        Set-V40JournalSummaryView $summary $detail
        if (!$forecast.Range('A29').Value2) {
            $null = $forecast.Hyperlinks.Add($forecast.Range('A29'), '', "'Daily Ensemble Forecasts'!A1",
                [Type]::Missing, 'Daily Ensemble Forecasts')
        }
        $sources.Visible = 0
        if ($private -and !$wasV40) {
            $added = Update-V32Results $Book $exports
            $inputs.Range('B8').Value2 = 'Current Forecast'
            Select-V32CurrentFixture $Book $Excel
        } else {
            $added = 0
        }
        Set-V32Window $Excel $summary 5 3
        Set-V32Window $Excel $daily 10 4
        [pscustomobject]@{Path=$output; Mode=$inputs.Range('B8').Value2; Queries=$Book.Queries.Count; ResultRowsAdded=$added}
    }
    if ((Get-FileHash -LiteralPath $template -Algorithm SHA256).Hash -cne $hash) { throw 'The template changed during the build.' }
    [IO.File]::Move($stage, $output)
} finally {
    if ([IO.File]::Exists($stage)) { [IO.File]::Delete($stage) }
    [IO.Directory]::Delete((Split-Path -Parent $stage))
}
