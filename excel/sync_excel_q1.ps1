[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$WorkbookPath,
    [Parameter(Mandatory = $true)][string]$ExportsPath
)

# Refreshes a saved Q1 Points Estimator workbook from the exports. Typed flags, lines, notes and settings stay as
# saved; the workbook is refreshed in a staged copy and replaced atomically only if it did not change meanwhile.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'workbook_v32.ps1')
. (Join-Path $PSScriptRoot 'queries_v32.ps1')
. (Join-Path $PSScriptRoot 'queries_v40.ps1')
. (Join-Path $PSScriptRoot 'queries_v41.ps1')
. (Join-Path $PSScriptRoot 'views_v41.ps1')
. (Join-Path $PSScriptRoot 'queries_q1.ps1')
. (Join-Path $PSScriptRoot 'views_q1.ps1')

$target = Get-V32Path $WorkbookPath
$exports = Get-V32Path $ExportsPath
Assert-V32PrivateWorkbook $target
if (![IO.File]::Exists($target) -or [IO.Path]::GetExtension($target) -ine '.xlsx') {
    throw 'WorkbookPath must identify a saved private Q1 Points Estimator .xlsx workbook.'
}
$lockFile = Join-Path (Split-Path -Parent $target) ('~$' + [IO.Path]::GetFileName($target))
if ([IO.File]::Exists($lockFile)) { throw 'Save and close the Q1 workbook in Excel before running this operation.' }

$source = $null
$stage = New-V32Stage $target
$backup = Join-Path (Split-Path -Parent $stage) 'previous.xlsx'
$replaced = $false
try {
    try {
        # Permit atomic replacement while denying another writer for the duration of the refresh.
        $source = [IO.File]::Open($target, 'Open', 'Read', ([IO.FileShare]::Read -bor [IO.FileShare]::Delete))
    }
    catch [IO.IOException] {
        throw 'Excel or another process has the Q1 workbook open. Save and close it before refreshing.'
    }
    $before = (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash
    $destination = [IO.File]::Open($stage, 'CreateNew', 'Write', 'None')
    try { $source.CopyTo($destination) } finally { $destination.Dispose() }
    $receipt = Invoke-V32Native $stage {
        param($Book, $Excel)
        if ($Book.HasVBProject -or !(Test-Q1PWorkbook $Book)) {
            throw 'WorkbookPath is not a Q1 Points Estimator workbook.'
        }
        # A workbook saved before robust pricing is laid out again once, with its settings and typed inputs.
        $upgraded = Update-Q1PRobustPricing $Book $Excel $exports
        Refresh-Q1PWorkbook $Book $exports
        $added = Update-Q1PInputs $Book $exports
        if (!(Test-Q1PWorkbook $Book) -or $Book.Worksheets.Count -ne $q1pSheets.Count) {
            throw 'The Q1 workbook does not have the expected sheets and queries.'
        }
        [pscustomobject]@{Path=$target; Q1RowsAdded=$added; Status='Refreshed'; RobustPricingAdded=$upgraded; Backup=''}
    }
    if ([IO.File]::Exists($lockFile) -or (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash -cne $before) {
        throw 'The saved Q1 workbook changed during refresh. Close it and retry with the current file.'
    }
    [IO.File]::Replace($stage, $target, $backup)
    $replaced = $true
    if ($receipt.RobustPricingAdded) {
        # Keep the workbook as it was before its layout changed, beside it under backups.
        $kept = Join-Path (Split-Path -Parent $target) 'backups'
        $null = [IO.Directory]::CreateDirectory($kept)
        $name = '{0}_before_robust_pricing_{1}.xlsx' -f [IO.Path]::GetFileNameWithoutExtension($target),
            [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')
        $receipt.Backup = Join-Path $kept $name
        [IO.File]::Move($backup, $receipt.Backup)
    }
    $receipt
}
finally {
    if ($null -ne $source) { $source.Dispose() }
    if ($replaced -and [IO.File]::Exists($backup)) { [IO.File]::Delete($backup) }
    if ([IO.File]::Exists($stage)) { [IO.File]::Delete($stage) }
    if (![IO.File]::Exists($backup)) { [IO.Directory]::Delete((Split-Path -Parent $stage)) }
}
