[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$OutputPath,
    [string]$TemplatePath,
    [string]$DataDirectory
)

# Builds the daily workbook: the v4.0 layout plus manual market total lines (v4.1) and Q1 points (v4.2).
# Demo: the published v4.0 workbook becomes the fictional demo.
# Private: a saved v4.0, v4.1 or v4.2 workbook is copied, so settings, scores and typed inputs carry over.
# Without a template, a private v4.0 workbook is built first.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'workbook_v32.ps1')
. (Join-Path $PSScriptRoot 'queries_v32.ps1')
. (Join-Path $PSScriptRoot 'queries_v40.ps1')
. (Join-Path $PSScriptRoot 'views_v40.ps1')
. (Join-Path $PSScriptRoot 'queries_v41.ps1')
. (Join-Path $PSScriptRoot 'views_v41.ps1')
. (Join-Path $PSScriptRoot 'queries_v42.ps1')
. (Join-Path $PSScriptRoot 'views_v42.ps1')

$demoTemplate = Join-Path $PSScriptRoot 'NBA_Win_Estimator_v4.0.xlsx'
$output = Get-V32Path $OutputPath
$private = [bool]$DataDirectory
if ([IO.Path]::GetExtension($output) -ine '.xlsx' -or (Test-Path -LiteralPath $output)) {
    throw 'OutputPath must be a new .xlsx file. Existing workbooks are never rebuilt in place.'
}
if (!$private) {
    if ($TemplatePath -and (Get-V32Path $TemplatePath) -ine $demoTemplate) {
        throw 'A Demo build must use the published v4.0 workbook.'
    }
    $TemplatePath = $demoTemplate
}
$exports = ''
if ($private) {
    Assert-V32PrivateWorkbook $output
    $exports = Join-Path (Get-V32Path $DataDirectory) 'exports/current'
}

$stage = New-V32Stage $output
$folder = Split-Path -Parent $stage
$generated = ''
try {
    if (!$TemplatePath) {
        $generated = Join-Path $folder 'NBA_Win_Estimator_V40_DAILY.xlsx'
        $null = & (Join-Path $PSScriptRoot 'build_excel_v40.ps1') -OutputPath $generated -DataDirectory $DataDirectory
        $TemplatePath = $generated
    }
    $template = Get-V32Path $TemplatePath
    if (![IO.File]::Exists($template) -or [IO.Path]::GetExtension($template) -ine '.xlsx') {
        throw 'TemplatePath must be a saved v4.0, v4.1 or v4.2 .xlsx workbook.'
    }
    if ($private) { Assert-V32PrivateWorkbook $template }
    $hash = (Get-FileHash -LiteralPath $template -Algorithm SHA256).Hash
    [IO.File]::Copy($template, $stage)
    $receipt = Invoke-V32Native $stage {
        param($Book, $Excel)
        $sheets = @($Book.Worksheets | ForEach-Object { $_.Name })
        $daily = 'Daily Ensemble Forecasts' -in $sheets -and 'Forecast Journal Detail' -in $sheets
        $isV40 = $daily -and $Book.Queries.Count -eq 19 -and $Book.Worksheets.Count -eq 25 -and 'Market Lines' -notin $sheets
        $isV41 = $daily -and $Book.Queries.Count -eq 25 -and $Book.Worksheets.Count -eq 29 -and 'Market Lines' -in $sheets -and
            'Q1 Inputs' -notin $sheets
        $isV42 = $daily -and $Book.Queries.Count -eq 33 -and $Book.Worksheets.Count -eq 35 -and 'Market Lines' -in $sheets -and
            'Q1 Inputs' -in $sheets
        if ($Book.HasVBProject -or (!$isV40 -and !$isV41 -and !$isV42) -or (!$private -and !$isV40)) {
            throw 'Use the published v4.0 workbook or a saved private v4.0, v4.1 or v4.2 workbook.'
        }
        $inputs = $Book.Worksheets.Item('Game Inputs')
        if (!$private) {
            if ($inputs.Range('B8').Value2 -cne 'Demo') { throw 'Expected the published v4.0 workbook in Demo mode.' }
            foreach ($view in @($v40Views) + @($v40DailyViews)) {
                $query = $Book.Queries.Item($view.Name)
                if ((Get-V32FormulaHash $query.Formula) -cne (Get-V32FormulaHash (Get-V40Query $view ''))) {
                    throw ('The Demo template source has changed for ' + $view.Name + '.')
                }
            }
            $Book.RemovePersonalInformation = $true
        } else {
            Refresh-V32Workbook $Book $exports
            Refresh-V40Workbook $Book $exports
            # Bring an older v4.0 daily view up to date before the market block is placed beside it.
            $view = $v40DailyViews[0]
            $query = $Book.Queries.Item($view.Name)
            $formula = Get-V40Query $view $exports
            $source = $Book.Worksheets.Item($view.Sheet).ListObjects.Item($view.Name)
            if ((Get-V32FormulaHash $query.Formula) -cne (Get-V32FormulaHash $formula)) {
                $query.Formula = $formula
                Invoke-V32Refresh $source $view.Name
                Update-V40DailyEnsembleView $Book ($Book.Worksheets.Item('Daily Ensemble Forecasts'))
            }
            if ($source.ListColumns.Count -ne ($view.Columns.Count + $view.DerivedColumns)) {
                throw ('Unexpected query schema for ' + $view.Name + '.')
            }
        }
        $added = 0
        if ($isV41 -or $isV42) {
            Refresh-V41Workbook $Book $exports
            $added = Update-V41MarketLines $Book $exports
        } else {
            $lines = $Book.Worksheets.Add([Type]::Missing, $Book.Worksheets.Item('Results Input'))
            $lines.Name = 'Market Lines'
            $journal = $Book.Worksheets.Add([Type]::Missing, $lines)
            $journal.Name = 'Market Journal'
            $evaluation = $Book.Worksheets.Add([Type]::Missing, $Book.Worksheets.Item('Model Comparison'))
            $evaluation.Name = 'Market Evaluation'
            $sources = $Book.Worksheets.Add([Type]::Missing, $Book.Worksheets.Item($Book.Worksheets.Count))
            $sources.Name = 'V41 Sources'
            foreach ($view in $v41Views) { Add-V32Query $Book $view $exports (Get-V41Query $view $exports) }
            Set-V41MarketLinesView $lines $private
            Set-V41JournalView $journal
            Set-V41EvaluationView $evaluation $private
            Set-V41Navigation $Book $private
            $sources.Visible = 0
            if ($private) { $added = Update-V41MarketLines $Book $exports }
            Set-V32Window $Excel $evaluation 6 2
            Set-V32Window $Excel $journal 5 4
            Set-V32Window $Excel $lines 5 4
        }
        $q1Added = 0
        if ($isV42) {
            Refresh-V42Workbook $Book $exports
            $q1Added = Update-V42Q1Inputs $Book $exports
        } else {
            $q1Inputs = $Book.Worksheets.Add([Type]::Missing, $Book.Worksheets.Item('Market Journal'))
            $q1Inputs.Name = 'Q1 Inputs'
            $q1Forecasts = $Book.Worksheets.Add([Type]::Missing, $q1Inputs)
            $q1Forecasts.Name = 'Q1 Forecasts'
            $q1Scenarios = $Book.Worksheets.Add([Type]::Missing, $q1Forecasts)
            $q1Scenarios.Name = 'Q1 Scenarios'
            $q1Journal = $Book.Worksheets.Add([Type]::Missing, $q1Scenarios)
            $q1Journal.Name = 'Q1 Journal'
            $q1Evaluation = $Book.Worksheets.Add([Type]::Missing, $Book.Worksheets.Item('Market Evaluation'))
            $q1Evaluation.Name = 'Q1 Evaluation'
            $q1Sources = $Book.Worksheets.Add([Type]::Missing, $Book.Worksheets.Item($Book.Worksheets.Count))
            $q1Sources.Name = 'Q1 Sources'
            foreach ($view in $v42Views) { Add-V32Query $Book $view $exports (Get-V42Query $view $exports) }
            Set-V42Q1InputsView $q1Inputs $private
            Set-V42Q1ForecastsView $Book $q1Forecasts $private
            Set-V42Q1ScenariosView $Book $q1Scenarios $private
            Set-V42Q1JournalView $q1Journal
            Set-V42Q1EvaluationView $q1Evaluation $private
            Set-V42Navigation $Book $private
            $q1Sources.Visible = 0
            if ($private) { $q1Added = Update-V42Q1Inputs $Book $exports }
            Set-V32Window $Excel $q1Evaluation 6 0
            Set-V32Window $Excel $q1Journal 5 4
            Set-V32Window $Excel $q1Scenarios 0 0
            Set-V32Window $Excel $q1Forecasts 10 4
            Set-V32Window $Excel $q1Inputs 5 4
        }
        Set-V41ForecastMarketView ($Book.Worksheets.Item('Ensemble Forecast'))
        $dailySheet = $Book.Worksheets.Item('Daily Ensemble Forecasts')
        Set-V41DailyMarketView $dailySheet
        Set-V32Window $Excel $dailySheet 10 4
        [pscustomobject]@{Path=$output; Mode=$inputs.Range('B8').Value2; Queries=$Book.Queries.Count;
            Sheets=$Book.Worksheets.Count; MarketRowsAdded=$added; Q1RowsAdded=$q1Added}
    }
    if ((Get-FileHash -LiteralPath $template -Algorithm SHA256).Hash -cne $hash) { throw 'The template changed during the build.' }
    [IO.File]::Move($stage, $output)
    $receipt
} finally {
    if ([IO.File]::Exists($stage)) { [IO.File]::Delete($stage) }
    if ($generated -and [IO.File]::Exists($generated)) { [IO.File]::Delete($generated) }
    if ([IO.Directory]::Exists($folder)) { [IO.Directory]::Delete($folder) }
}
