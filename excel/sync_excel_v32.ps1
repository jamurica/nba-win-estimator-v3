[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$WorkbookPath,
    [Parameter(Mandatory = $true)][string]$ExportsPath
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'workbook_v32.ps1')
. (Join-Path $PSScriptRoot 'queries_v32.ps1')
. (Join-Path $PSScriptRoot 'queries_v40.ps1')
. (Join-Path $PSScriptRoot 'queries_v41.ps1')
. (Join-Path $PSScriptRoot 'views_v41.ps1')

$target = Get-V32Path $WorkbookPath
$exports = Get-V32Path $ExportsPath
Assert-V32PrivateWorkbook $target
if (![IO.File]::Exists($target) -or [IO.Path]::GetExtension($target) -ine '.xlsx') {
    throw 'WorkbookPath must identify a saved private daily .xlsx workbook.'
}
$lockFile = Join-Path (Split-Path -Parent $target) ('~$' + [IO.Path]::GetFileName($target))
if ([IO.File]::Exists($lockFile)) { throw 'Save and close the daily workbook in Excel before running this operation.' }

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
        throw 'Excel or another process has the daily workbook open. Save and close it before refreshing.'
    }
    $before = (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash
    $destination = [IO.File]::Open($stage, 'CreateNew', 'Write', 'None')
    try { $source.CopyTo($destination) } finally { $destination.Dispose() }
    $receipt = Invoke-V32Native $stage {
        param($Book, $Excel)
        $sheets = @($Book.Worksheets | ForEach-Object { $_.Name })
        if ('Q1 Sources' -in $sheets) {
            # Q1 points moved to the Q1 Points Estimator; this layout's Q1 sheets would no longer refresh.
            throw 'This workbook has the v4.2 layout with Q1 sheets. Rebuild it with build_excel_v41.ps1 and build_excel_q1.ps1.'
        }
        Refresh-V32Workbook $Book $exports
        if ('Ensemble Forecast' -in $sheets -or 'Model Comparison' -in $sheets) {
            Refresh-V40Workbook $Book $exports
        }
        $marketAdded = 0
        $upgraded = $false
        if ('Market Lines' -in $sheets) {
            # A workbook saved before robust pricing gets the new market columns and settings once.
            $upgraded = Update-V41RobustPricing $Book $Excel $exports
            Refresh-V41Workbook $Book $exports
            $marketAdded = Update-V41MarketLines $Book $exports
        }
        $added = Update-V32Results $Book $exports
        Select-V32CurrentFixture $Book $Excel
        [pscustomobject]@{Path=$target; ResultRowsAdded=$added; MarketRowsAdded=$marketAdded; Status='Refreshed';
            RobustPricingAdded=$upgraded; Backup=''}
    }
    if ([IO.File]::Exists($lockFile) -or (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash -cne $before) {
        throw 'The saved workbook changed during refresh. Close it and retry with the current file.'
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
