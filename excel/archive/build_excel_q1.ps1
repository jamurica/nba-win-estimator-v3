[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$OutputPath,
    [string]$TemplatePath,
    [string]$DataDirectory
)

# Builds the Q1 Points Estimator v1.0 workbook.
# Demo: a new workbook with fictional data only, such as excel/NBA_Q1_Estimator_v1.0.xlsx.
# Private (-DataDirectory): a new workbook that loads data/exports/current. With -TemplatePath, either
#   - a saved Q1 Points Estimator workbook is copied and refreshed, so settings and typed inputs carry over (one saved
#     before robust pricing is laid out again with them); or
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

$stage = New-V32Stage $output
$folder = Split-Path -Parent $stage
try {
    if ($copy) { [IO.File]::Copy($template, $stage) } else { New-Q1PPackage $stage }
    $receipt = Invoke-V32Native $stage {
        param($Book, $Excel)
        $carried = 0
        $upgraded = $false
        if ($copy) {
            if ($Book.HasVBProject -or !(Test-Q1PWorkbook $Book)) {
                throw 'TemplatePath is not a saved Q1 Points Estimator workbook.'
            }
            $upgraded = Update-Q1PRobustPricing $Book $Excel $exports
            Refresh-Q1PWorkbook $Book $exports
        } else {
            $carry = if ($template) { Read-Q1PLegacyInputs $Excel $template } else { $null }
            New-Q1PWorkbook $Book $Excel $exports $private
            if ($null -ne $carry) { $carried = Write-Q1PCarriedInputs $Book $carry }
            if (!$private) { $Book.RemovePersonalInformation = $true }
        }
        $added = 0
        if ($private) { $added = Update-Q1PInputs $Book $exports }
        if (!(Test-Q1PWorkbook $Book) -or $Book.Worksheets.Count -ne $q1pSheets.Count) {
            throw 'The Q1 workbook does not have the expected sheets and queries.'
        }
        [pscustomobject]@{Path=$output; Mode=$(if ($private) { 'Private' } else { 'Demo' }); Queries=$Book.Queries.Count;
            Sheets=$Book.Worksheets.Count; CarriedInputRows=$carried; Q1RowsAdded=$added; RobustPricingAdded=$upgraded}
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
