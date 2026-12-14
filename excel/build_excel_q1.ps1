[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$OutputPath,
    [string]$TemplatePath,
    [string]$DataDirectory
)

# Builds the Q1 Points Estimator v1.0 workbook.
# Demo: a new workbook with fictional data only, such as excel/NBA_Q1_Estimator_v1.0.xlsx.
# Private (-DataDirectory): a new workbook that loads data/exports/current. With -TemplatePath, either
#   - a saved Q1 Points Estimator workbook is copied and refreshed, so settings and typed inputs carry over; or
#   - a v4.2-layout full-game workbook is opened read-only and its Q1 settings, flags, lines and notes are copied
#     into a new Q1 workbook.
# The template is never changed, and the output is always a new file.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'workbook_v32.ps1')
. (Join-Path $PSScriptRoot 'queries_v32.ps1')
. (Join-Path $PSScriptRoot 'queries_v40.ps1')
. (Join-Path $PSScriptRoot 'queries_v41.ps1')
. (Join-Path $PSScriptRoot 'views_v41.ps1')
. (Join-Path $PSScriptRoot 'queries_q1.ps1')
. (Join-Path $PSScriptRoot 'views_q1.ps1')

$output = Get-V32Path $OutputPath
$private = [bool]$DataDirectory
if ([IO.Path]::GetExtension($output) -ine '.xlsx' -or (Test-Path -LiteralPath $output)) {
    throw 'OutputPath must be a new .xlsx file. Existing workbooks are never rebuilt in place.'
}
if (!$private -and $TemplatePath) { throw 'A Demo build creates a new workbook. A template needs DataDirectory.' }
$exports = ''
if ($private) {
    Assert-V32PrivateWorkbook $output
    $exports = Join-Path (Get-V32Path $DataDirectory) 'exports/current'
}
$template = ''
$hash = ''
$copy = $false
if ($TemplatePath) {
    $template = Get-V32Path $TemplatePath
    if (![IO.File]::Exists($template) -or [IO.Path]::GetExtension($template) -ine '.xlsx') {
        throw 'TemplatePath must be a saved Q1 Points Estimator workbook or a v4.2-layout workbook.'
    }
    Assert-V32PrivateWorkbook $template
    $lock = Join-Path (Split-Path -Parent $template) ('~$' + [IO.Path]::GetFileName($template))
    if ([IO.File]::Exists($lock)) { throw 'Save and close the template workbook in Excel before building.' }
    $hash = (Get-FileHash -LiteralPath $template -Algorithm SHA256).Hash
    $copy = 'Q1 Control Panel' -in (Get-Q1PPackageSheets $template)
}

function New-Q1PWorkbook($Book, $Excel) {
    # The sheets in display order; the package starts with Guide.
    $sheets = @{Guide=$Book.Worksheets.Item(1)}
    $previous = $sheets.Guide
    foreach ($name in $q1pSheets[1..($q1pSheets.Count - 1)]) {
        $sheet = $Book.Worksheets.Add([Type]::Missing, $previous)
        $sheet.Name = $name
        $sheets[$name] = $sheet
        $previous = $sheet
    }
    try {
        $null = $Book.Names.Add('Q1PNameCheck', '=1')
        $Book.Names.Item('Q1PNameCheck').Delete()
    } catch { throw 'Excel did not accept the Q1P name prefix of the workbook names.' }
    foreach ($view in $q1pViews) { Add-V32Query $Book $view $exports (Get-Q1PQuery $view $exports) }
    Set-Q1PHelpers $Book $sheets['Q1 Helpers']
    Set-Q1PInputsView $sheets['Q1 Inputs'] $private
    Set-Q1PForecastsView $Book $sheets['Q1 Forecasts'] $private
    Set-Q1PScenariosView $Book $sheets['Q1 Scenarios'] $private
    Set-Q1PJournalView $sheets['Q1 Journal']
    Set-Q1PEvaluationView $sheets['Q1 Evaluation'] $private
    Set-Q1PComparisonView $sheets['Q1 Model Comparison'] $private
    Set-Q1PControlPanelView $Book $sheets['Q1 Control Panel'] $private
    Set-Q1PRegistryView $sheets['Model Registry'] $private
    Set-Q1PGuide $sheets['Guide'] $private
    Set-Q1PChangelog $sheets['Changelog']
    $sheets['Q1 Sources'].Visible = 0
    $sheets['Q1 Helpers'].Visible = 0
    Set-V32Window $Excel $sheets['Changelog'] 0
    Set-V32Window $Excel $sheets['Model Registry'] 5 1
    Set-V32Window $Excel $sheets['Q1 Control Panel'] 0
    Set-V32Window $Excel $sheets['Q1 Model Comparison'] 6 0
    Set-V32Window $Excel $sheets['Q1 Evaluation'] 6 0
    Set-V32Window $Excel $sheets['Q1 Journal'] 5 4
    Set-V32Window $Excel $sheets['Q1 Inputs'] 5 4
    Set-V32Window $Excel $sheets['Q1 Scenarios'] 0 0
    Set-V32Window $Excel $sheets['Q1 Forecasts'] 10 4
    Set-V32Window $Excel $sheets['Guide'] 0
    if ($private) { $null = $sheets['Q1 Forecasts'].Activate() }
}

$stage = New-V32Stage $output
$folder = Split-Path -Parent $stage
try {
    if ($copy) { [IO.File]::Copy($template, $stage) } else { New-Q1PPackage $stage }
    $receipt = Invoke-V32Native $stage {
        param($Book, $Excel)
        $carried = 0
        if ($copy) {
            if ($Book.HasVBProject -or !(Test-Q1PWorkbook $Book)) {
                throw 'TemplatePath is not a saved Q1 Points Estimator workbook.'
            }
            Refresh-Q1PWorkbook $Book $exports
        } else {
            $carry = if ($template) { Read-Q1PLegacyInputs $Excel $template } else { $null }
            New-Q1PWorkbook $Book $Excel
            if ($null -ne $carry) { $carried = Write-Q1PCarriedInputs $Book $carry }
            if (!$private) { $Book.RemovePersonalInformation = $true }
        }
        $added = 0
        if ($private) { $added = Update-Q1PInputs $Book $exports }
        if (!(Test-Q1PWorkbook $Book) -or $Book.Worksheets.Count -ne $q1pSheets.Count) {
            throw 'The Q1 workbook does not have the expected sheets and queries.'
        }
        [pscustomobject]@{Path=$output; Mode=$(if ($private) { 'Private' } else { 'Demo' }); Queries=$Book.Queries.Count;
            Sheets=$Book.Worksheets.Count; CarriedInputRows=$carried; Q1RowsAdded=$added}
    }
    if ($template -and (Get-FileHash -LiteralPath $template -Algorithm SHA256).Hash -cne $hash) {
        throw 'The template changed during the build.'
    }
    [IO.File]::Move($stage, $output)
    $receipt
} finally {
    if ([IO.File]::Exists($stage)) { [IO.File]::Delete($stage) }
    if ([IO.Directory]::Exists($folder)) { [IO.Directory]::Delete($folder) }
}
