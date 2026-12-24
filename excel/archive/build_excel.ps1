[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$OutputPath,
    [Parameter(Mandatory = $true)][string]$ModelParametersPath,
    [string]$ArchiveCsvPath,
    [string]$LegacyWorkbookPath
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'excel_session.ps1')
$repository = Split-Path -Parent $PSScriptRoot
$legacyDigest = '5046d06fda0fbe4ca81b5787847642c05877087f78bbc723dff07201112d4722'
$invariant = [Globalization.CultureInfo]::InvariantCulture

$columns = @(
    'game_id', 'season_end_year', 'game_date', 'information_cutoff', 'home_team_id', 'away_team_id',
    'observed_home_points', 'observed_away_points', 'observed_home_win', 'observed_margin', 'observed_total',
    'p_home_rate', 'p_elo', 'p_logistic_elo', 'p_logistic_full', 'p_margin_normal', 'p_selected_home', 'p_selected_away',
    'baseline_margin', 'baseline_total', 'projected_margin', 'projected_total', 'projected_home_points',
    'projected_away_points', 'elo_diff', 'form_margin_diff', 'rest_diff', 'prior_scoring_total'
)
$teamIds = ('ATL BOS BKN CHA CHI CLE DAL DEN DET GSW HOU IND LAC LAL MEM ' +
    'MIA MIL MIN NOP NYK OKC ORL PHI PHX POR SAC SAS TOR UTA WAS').Split(' ')
$features = @('elo_diff', 'form_margin_diff', 'rest_diff', 'prior_scoring_total')
$textColumns = @('game_id', 'home_team_id', 'away_team_id')
$dateColumns = @('game_date', 'information_cutoff')
$integerColumns = @('season_end_year', 'observed_home_points', 'observed_away_points', 'observed_home_win',
    'observed_margin', 'observed_total')

function Resolve-LocalInput([string]$Path) {
    $file = Get-Item -LiteralPath $Path
    if ($file.PSIsContainer -or $file.FullName -notmatch '^[A-Za-z]:[\\/]') {
        throw 'Use an existing local file.'
    }
    return $file.FullName
}

function Assert-PrivateDestination([string]$Destination) {
    $outputRoot = Join-Path $repository 'outputs'
    $prefix = [IO.Path]::GetFullPath($outputRoot).TrimEnd('\') + '\'
    if (!$Destination.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Builds that include local data or the legacy workbook must use an output path inside the ignored outputs directory.'
    }
    $folder = [IO.Path]::GetDirectoryName($Destination)
    while ($folder.StartsWith($outputRoot, [StringComparison]::OrdinalIgnoreCase)) {
        if (Test-Path -LiteralPath $folder) {
            $directory = Get-Item -LiteralPath $folder
            if (!$directory.PSIsContainer -or ($directory.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                throw 'Private builds require ordinary directories inside outputs.'
            }
        }
        $folder = [IO.Path]::GetDirectoryName($folder)
    }
}

function Assert-ModelNumber($Value, [string]$Field) {
    if ($null -eq $Value -or $Value -is [string] -or $Value -is [bool] -or
        [double]::IsNaN([double]$Value) -or [double]::IsInfinity([double]$Value)) {
        throw ('Model parameter must be a finite number: ' + $Field)
    }
}

function Assert-LinearModel($Model, [string[]]$InputFeatures) {
    $designTerms = @($InputFeatures) + @($InputFeatures | ForEach-Object { $_ + '_missing' })
    if (($Model.input_features -join ',') -cne ($InputFeatures -join ',') -or
        ($Model.design_terms -join ',') -cne ($designTerms -join ',')) {
        throw 'The model contains an incompatible feature order.'
    }
    Assert-ModelNumber $Model.intercept 'intercept'
    foreach ($field in @('medians', 'centers', 'scales', 'coefficients')) {
        $length = $InputFeatures.Count
        if ($field -eq 'coefficients') { $length *= 2 }
        if ($Model.$field.Count -ne $length) { throw ('Wrong vector length for ' + $field) }
        foreach ($value in $Model.$field) {
            Assert-ModelNumber $value $field
            if ($field -eq 'scales' -and [double]$value -le 0) { throw 'Model scales must be positive.' }
        }
    }
}

function Convert-ArchiveValue([string]$Field, [string]$Value) {
    if ([string]::IsNullOrWhiteSpace($Value)) { return $null }
    if ($Field -in $textColumns) {
        if ($Value -cnotmatch '^[A-Za-z0-9_.:-]+$') { throw ('Invalid archive identifier in ' + $Field) }
        return $Value
    }
    if ($Field -in $dateColumns) {
        return [datetime]::ParseExact($Value, 'yyyy-MM-dd', $invariant).ToOADate()
    }
    $number = 0.0
    if (![double]::TryParse($Value, [Globalization.NumberStyles]::Float, $invariant, [ref]$number) -or
        [double]::IsNaN($number) -or [double]::IsInfinity($number)) {
        throw ('Invalid archive number in ' + $Field)
    }
    if ($Field -in $integerColumns -and $number -ne [Math]::Truncate($number)) {
        throw ('Archive column must contain integers: ' + $Field)
    }
    return $number
}

function Set-Matrix($Sheet, [string]$Start, $Values) {
    $range = $Sheet.Range($Start).Resize($Values.GetLength(0), $Values.GetLength(1))
    $range.Value2 = $Values
}

function Set-LabelColumn($Sheet, [string]$Start, [string[]]$Labels) {
    $values = [object[,]]::new($Labels.Count, 1)
    for ($i = 0; $i -lt $Labels.Count; $i++) { $values[$i, 0] = $Labels[$i] }
    Set-Matrix $Sheet $Start $values
}

function New-InputTable($Sheet, [string]$Start, [string]$Name, [object[]]$Rows) {
    $values = [object[,]]::new([Math]::Max(2, $Rows.Count + 1), $columns.Count)
    for ($i = 0; $i -lt $columns.Count; $i++) { $values[0, $i] = $columns[$i] }
    for ($i = 0; $i -lt $Rows.Count; $i++) {
        for ($j = 0; $j -lt $columns.Count; $j++) { $values[($i + 1), $j] = $Rows[$i][$columns[$j]] }
    }
    $range = $Sheet.Range($Start).Resize($values.GetLength(0), $columns.Count)
    foreach ($offset in @(1, 5, 6)) { $range.Columns.Item($offset).NumberFormat = '@' }
    foreach ($offset in @(3, 4)) { $range.Columns.Item($offset).NumberFormat = 'yyyy-mm-dd' }
    Set-Matrix $Sheet $Start $values
    $table = $Sheet.ListObjects.Add(1, $range, [Type]::Missing, 1)
    $table.Name = $Name
    $table.TableStyle = 'TableStyleMedium2'
    return ,$table
}

function Get-ArchiveQuery {
    $names = ($columns | ForEach-Object { '"' + $_ + '"' }) -join ', '
    $pairs = foreach ($column in $columns) {
        $type = if ($column -in $textColumns) { 'type text' } elseif ($column -in $dateColumns) {
            'type date'
        } elseif ($column -in $integerColumns) { 'Int64.Type' } else { 'type number' }
        '{"' + $column + '", ' + $type + '}'
    }
    $types = $pairs -join ', '
    $source = @'
let
    ColumnNames = {__COLUMNS__},
    ColumnTypes = {__TYPES__},
    Setting = Excel.CurrentWorkbook(){[Name="V3ArchiveCsvPath"]}[Content],
    Value = Table.ToRows(Setting){0}{0},
    EnteredPath = if Value = null then "" else Text.From(Value),
    Path = Text.Trim(EnteredPath),
    Empty = #table(ColumnNames, {}),
    Rows =
        if Path = "" then Empty
        else
            let
                Drive = Text.Upper(Text.Start(Path, 1)),
                LocalCsv = Text.Length(Path) > 7 and Text.Length(Drive) = 1
                    and Text.Contains("ABCDEFGHIJKLMNOPQRSTUVWXYZ", Drive)
                    and (Text.Range(Path, 1, 2) = ":\" or Text.Range(Path, 1, 2) = ":/")
                    and Text.EndsWith(Path, ".csv", Comparer.OrdinalIgnoreCase),
                File = if LocalCsv then File.Contents(Path) else error "Use a local absolute Windows path to a CSV.",
                Csv = Csv.Document(File, [Delimiter=",", Encoding=65001, QuoteStyle=QuoteStyle.Csv]),
                Header = Table.PromoteHeaders(Csv, [PromoteAllScalars=true]),
                Checked = if Table.ColumnNames(Header) = ColumnNames
                    then Header else error "Use the estimator games.csv export with all columns in their original order."
            in
                Table.ReplaceValue(Checked, "", null, Replacer.ReplaceValue, ColumnNames),
    Typed = Table.TransformColumnTypes(Rows, ColumnTypes, "en-US"),
    Sourced = Table.AddColumn(Typed, "loaded_source_path", each EnteredPath, type text)
in
    Sourced
'@
    return $source.Replace('__COLUMNS__', $names).Replace('__TYPES__', $types)
}

function Add-ArchiveQuery($Book, $Data) {
    $name = 'V3ForecastArchive'
    $null = $Book.Queries.Add($name, (Get-ArchiveQuery), 'Imports an explicitly selected local games.csv export.')
    $connection = 'OLEDB;Provider=Microsoft.Mashup.OleDb.1;Data Source=$Workbook$;Location=' +
        $name + ';Extended Properties=""'
    $table = $null
    try {
        $table = $Data.ListObjects.Add(0, $connection, [Type]::Missing, 1, $Data.Range('BG1'))
        $queryTable = $table.QueryTable
        $queryTable.CommandType = 2
        $queryTable.CommandText = 'SELECT * FROM [' + $name + ']'
        $queryTable.RefreshOnFileOpen = $false
        $queryTable.BackgroundQuery = $false
        # The named path is empty at build time. This retrieves the typed, empty schema.
        if (!$queryTable.Refresh($false)) { throw 'Excel did not load the empty table.' }
        if ($table.ListColumns.Count -ne $columns.Count + 1) { throw 'Excel loaded an unexpected query schema.' }
        $table.Name = 'V3CsvRows'
        $table.TableStyle = 'TableStyleMedium2'
        return $true
    }
    catch {
        if ($null -ne $table) { $table.Delete() }
        $Data.Range('BG1:CI2').Clear()
        $fallback = New-InputTable $Data 'BG1' 'V3CsvRows' @()
        $fallback.ListColumns.Add().Name = 'loaded_source_path'
        Write-Warning 'Excel could not bind the local query. The workbook includes its definition and supports a direct local archive build.'
        return $false
    }
}

function Add-LegacyFixes($Book) {
    $calc = $Book.Worksheets.Item('Calc')
    $ats = $Book.Worksheets.Item('ATS Data').ListObjects.Item('Table30')
    $awayRecord = $ats.ListColumns.Item('ATS_Away').DataBodyRange
    $awayCover = $ats.ListColumns.Item('ATS_Away_%').DataBodyRange
    if ($awayRecord.Row -ne 2 -or $awayRecord.Column -ne 6 -or $awayRecord.Rows.Count -ne 9 -or
        $awayCover.Row -ne 2 -or $awayCover.Column -ne 7 -or $awayCover.Rows.Count -ne 9) {
        throw 'The legacy ATS table layout does not match the baseline.'
    }
    foreach ($tableName in @('ATS Away Favorite', 'ATS Away Underdog')) {
        $lookupTable = $Book.Worksheets.Item($tableName).ListObjects.Item($tableName.Replace(' ', '_'))
        foreach ($field in @('Team', 'ATS Record', 'Cover %')) { $null = $lookupTable.ListColumns.Item($field) }
    }
    for ($row = 2; $row -le 15; $row++) {
        $old = '(AC{0}*1/L{0}+AD{0}*1/M{0}/(1/L{0}+1/M{0}))' -f $row
        if ($calc.Range("Y$row").Formula2 -ne ('=' + $old)) { throw 'The legacy weighted mean differs from the baseline.' }
        $deviation = '=IF(Y{0}>=1,Y{0}-1,1-Y{0})' -f $row
        if ($calc.Range("AK$row").Formula2 -ne $deviation) { throw 'The legacy weighted mean deviation differs from the baseline.' }
    }
    foreach ($legacyRange in @($awayRecord, $awayCover)) {
        for ($row = 1; $row -le $legacyRange.Rows.Count; $row++) {
            $old = $legacyRange.Cells.Item($row, 1).Formula2
            if ($old -notmatch 'ATS_Home_Favorite\[Team\]' -or $old -notmatch 'ATS_Home_Underdog\[Team\]') {
                throw 'The legacy ATS lookup differs from the baseline.'
            }
        }
    }
    for ($row = 2; $row -le 15; $row++) {
        $calc.Range("Y$row").Formula2 = '=IF(OR(COUNT(L{0},M{0},AC{0},AD{0})<>4,L{0}<=0,M{0}<=0),"",(AC{0}/L{0}+AD{0}/M{0})/(1/L{0}+1/M{0}))' -f $row
        $calc.Range("AK$row").Formula2 = '=IF(ISNUMBER(Y{0}),ABS(Y{0}-1),"")' -f $row
    }
    $lookup = '=IF(OR([@Away]="",[@Fav]=""),"",IF([@Away]=[@Fav],XLOOKUP([@Away],ATS_Away_Favorite[Team],IF(ATS_Away_Favorite[{0}]="","",ATS_Away_Favorite[{0}]),"",0),XLOOKUP([@Away],ATS_Away_Underdog[Team],IF(ATS_Away_Underdog[{0}]="","",ATS_Away_Underdog[{0}]),"",0)))'
    $awayRecord.Formula2 = $lookup -f 'ATS Record'
    $awayCover.Formula2 = $lookup -f 'Cover %'
}

function Disable-LegacyRefreshAll($Book) {
    $disabled = 0
    $unsupported = 0
    for ($i = 1; $i -le $Book.Connections.Count; $i++) {
        $connection = $Book.Connections.Item($i)
        try {
            $connection.RefreshWithRefreshAll = $false
            if ($connection.RefreshWithRefreshAll) { $unsupported++ }
            else { $disabled++ }
        }
        catch { $unsupported++ }
    }
    return @{Disabled=$disabled; Unsupported=$unsupported}
}

function Assert-NoRunningExcel {
    if (Get-Process -Name EXCEL -ErrorAction SilentlyContinue) {
        throw 'Close existing desktop Excel processes before running the isolated builder.'
    }
}

function Initialize-ExcelProcessLookup {
    if (!('NbaWinEstimator.WindowProcess' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
namespace NbaWinEstimator {
    public static class WindowProcess {
        [DllImport("user32.dll")]
        public static extern uint GetWindowThreadProcessId(IntPtr window, out uint processId);
    }
}
'@
    }
}

function Get-ExcelApplicationProcess($Application) {
    $excelProcessId = [uint32]0
    $threadId = [NbaWinEstimator.WindowProcess]::GetWindowThreadProcessId(
        [IntPtr][long]$Application.Hwnd, [ref]$excelProcessId)
    if ($threadId -eq 0 -or $excelProcessId -eq 0) { throw 'Unable to verify Excel process ownership.' }
    return Get-Process -Id $excelProcessId
}

function Set-Title($Sheet, [string]$Title, [string]$Subtitle, [string]$LastColumn) {
    $canvas = $Sheet.Range(('A1:{0}32' -f $LastColumn))
    $canvas.Font.Name = 'Aptos'
    $canvas.Font.Size = 11
    $canvas.Font.Color = $navy
    $canvas.Interior.Color = $white
    $canvas.VerticalAlignment = -4108
    $titleRange = $Sheet.Range(('A1:{0}1' -f $LastColumn))
    $titleRange.Merge()
    $titleRange.Interior.Color = $navy
    $titleRange.Font.Color = $white
    $titleRange.Font.Bold = $true
    $titleRange.Font.Size = 24
    $titleRange.RowHeight = 42
    $Sheet.Range('A1').Value2 = '  ' + $Title
    $subtitleRange = $Sheet.Range(('A2:{0}2' -f $LastColumn))
    $subtitleRange.Merge()
    $subtitleRange.Interior.Color = $blueTint
    $subtitleRange.RowHeight = 26
    $Sheet.Range('A2').Value2 = '  ' + $Subtitle
    $Sheet.Tab.Color = $teal
}

function Set-Band($Sheet, [string]$Address, [string]$Label) {
    $band = $Sheet.Range($Address)
    $band.Merge()
    $band.Interior.Color = $teal
    $band.Font.Color = $white
    $band.Font.Bold = $true
    $band.RowHeight = 24
    $band.Cells.Item(1,1).Value2 = '  ' + $Label
}

function Set-TextBlock($Sheet, [int]$Row, [string]$LastColumn, [string]$Value, [int]$Height = 30) {
    $block = $Sheet.Range(('A{0}:{1}{0}' -f $Row,$LastColumn))
    $block.Merge()
    $block.WrapText = $true
    $block.RowHeight = $Height
    $block.Cells.Item(1,1).Value2 = '  ' + $Value
}

function Set-ListValidation($Range, [string]$ListName, [string]$Prompt) {
    $validation = $Range.Validation
    $validation.Add(3, 1, 1, $ListName)
    $validation.IgnoreBlank = $false
    $validation.InCellDropdown = $true
    $validation.InputMessage = $Prompt
    $validation.ErrorTitle = 'Choose a listed value'
    $validation.ErrorMessage = $Prompt
    $validation.ShowInput = $true
    $validation.ShowError = $true
}

function Get-ModeExpression([string]$Pattern, [string]$Fallback) {
    $seed = $Pattern -f 'V3Synthetic'
    $replay = $Pattern -f 'V3ReplayRows'
    $csv = $Pattern -f 'V3CsvRows'
    return ('IF($B$2="Synthetic",{0},IF($B$2="Archive replay",{1},IF($B$2="Local CSV",{2},{3})))' -f
        $seed, $replay, $csv, $Fallback)
}

function Write-Parameters($Sheet, $Parameters) {
    $Sheet.Range('A:A').ColumnWidth = 28
    $Sheet.Range('B:F').ColumnWidth = 17
    Set-Title $Sheet 'Model parameters' 'Fitted training statistics and separate missing-input terms' 'F'
    Set-LabelColumn $Sheet 'A4' @('Selected probability', 'Model selection SHA-256', 'Margin intercept',
        'Total intercept', 'Margin residual sigma')
    $Sheet.Range('B4').Value2 = [string]$Parameters.probability_model
    $Sheet.Range('B5:F5').Merge()
    $Sheet.Range('B5').NumberFormat = '@'
    $Sheet.Range('B5').Value2 = [string]$Parameters.selection_sha256
    $Sheet.Range('B6').Value2 = [double]$Parameters.ridge_margin.intercept
    $Sheet.Range('B7').Value2 = [double]$Parameters.ridge_total.intercept
    $Sheet.Range('B8').Value2 = [double]$Parameters.margin_residual_sigma
    $Sheet.Range('B6:B8').NumberFormat = '0.000000'
    $matrix = [object[,]]::new(5, 6)
    $headers = @('Raw feature', 'Median', 'Center', 'Scale', 'Coefficient', 'Missing coeff.')
    for ($i = 0; $i -lt $headers.Count; $i++) { $matrix[0,$i] = $headers[$i] }
    for ($i = 0; $i -lt $features.Count; $i++) {
        $model = $Parameters.ridge_margin
        $index = $i
        $size = 3
        if ($i -eq 3) { $model = $Parameters.ridge_total; $index = 0; $size = 1 }
        $r = $i + 1
        $matrix[$r,0] = $features[$i]
        $matrix[$r,1] = [double]$model.medians[$index]
        $matrix[$r,2] = [double]$model.centers[$index]
        $matrix[$r,3] = [double]$model.scales[$index]
        $matrix[$r,4] = [double]$model.coefficients[$index]
        $matrix[$r,5] = [double]$model.coefficients[($index + $size)]
    }
    Set-Matrix $Sheet 'A11' $matrix
    $Sheet.Range('A11:F11').Interior.Color = $teal
    $Sheet.Range('A11:F11').Font.Color = $white
    $Sheet.Range('A11:F11').Font.Bold = $true
    $Sheet.Range('A12:F15').Interior.Color = $blueTint
    $Sheet.Range('B12:F15').NumberFormat = '0.000000'
    Set-TextBlock $Sheet 17 'F' 'Blank inputs use the training median and retain a separate missing indicator. A numeric zero stays a zero.'
    Set-TextBlock $Sheet 18 'F' 'Home-win probability is the normal CDF of the projected signed margin with the fitted residual sigma.'
}

function Write-GameInputs($Sheet, [hashtable]$Initial, [string]$Mode) {
    $Sheet.Range('A:A').ColumnWidth = 32
    $Sheet.Range('B:B').ColumnWidth = 26
    $Sheet.Range('C:H').ColumnWidth = 12
    Set-Title $Sheet 'Game inputs' 'Enter the date and the exact IDs for the home and away teams' 'H'
    Set-Band $Sheet 'A4:H4' 'Matchup'
    Set-LabelColumn $Sheet 'A5' @('Game date', 'Home team ID', 'Away team ID', 'Source mode')
    $Sheet.Range('B5').Value2 = [double]$Initial.game_date
    $Sheet.Range('B5').NumberFormat = 'yyyy-mm-dd'
    $Sheet.Range('B6:B8').NumberFormat = '@'
    $Sheet.Range('B6').Value2 = [string]$Initial.home_team_id
    $Sheet.Range('B7').Value2 = [string]$Initial.away_team_id
    $Sheet.Range('B8').Value2 = $Mode
    $Sheet.Range('B5:B8').Interior.Color = $tealTint
    $Sheet.Range('B5:B8').RowHeight = 24
    Set-ListValidation ($Sheet.Range('B6')) '=V3TeamIds' 'Select the canonical home team ID.'
    Set-ListValidation ($Sheet.Range('B7')) '=V3TeamIds' 'Select the canonical away team ID.'
    Set-ListValidation ($Sheet.Range('B8')) '=V3Modes' 'Select Synthetic, Local CSV, or Archive replay.'
    Set-Band $Sheet 'A11:H11' 'Local CSV setup'
    $Sheet.Range('A12').Value2 = 'Local games.csv path'
    $Sheet.Range('B12:H12').Merge()
    $Sheet.Range('B12').NumberFormat = '@'
    $Sheet.Range('B12:H12').Interior.Color = $tealTint
    $Sheet.Range('B12:H12').RowHeight = 24
    Set-TextBlock $Sheet 14 'H' 'For a local CSV, enter an absolute Windows path, then refresh V3ForecastArchive individually in Queries & Connections.' 33
    Set-TextBlock $Sheet 15 'H' 'Synthetic mode uses the three example matchups on Guide. Archive replay uses a snapshot embedded by the private builder.' 33
}

function Write-Calculation($Sheet) {
    Set-LabelColumn $Sheet 'A2' @('Source mode', 'Exact matching rows', 'Source row index', 'Game ID',
        'Exclusive information cutoff', 'Missing pregame predictors', 'Forecast status', 'Ready')
    Set-LabelColumn $Sheet 'A10' $features
    $Sheet.Range('B2').Formula2 = '=''Game Inputs''!B8'
    $match = '({0}[game_date]=''Game Inputs''!$B$5)*EXACT({0}[home_team_id],''Game Inputs''!$B$6)*EXACT({0}[away_team_id],''Game Inputs''!$B$7)'
    $countExpression = Get-ModeExpression ('IFERROR(SUMPRODUCT(' + $match + '),0)') '0'
    $findExpression = Get-ModeExpression ('IFERROR(XMATCH(1,' + $match + ',0),0)') '0'
    $Sheet.Range('A26').Value2 = 'Local CSV source loaded'
    $Sheet.Range('B26').Formula2 = '=IF(B2="Local CSV",IFERROR(AND(V3ArchiveCsvPath<>"",EXACT(V3ArchiveCsvPath,INDEX(V3CsvRows[loaded_source_path],1))),FALSE),TRUE)'
    $Sheet.Range('B3').Formula2 = '=IF(OR(NOT(B26),COUNT(''Game Inputs''!B5)<>1,''Game Inputs''!B6="",''Game Inputs''!B7="",''Game Inputs''!B6=''Game Inputs''!B7),0,' + $countExpression + ')'
    $Sheet.Range('B4').Formula2 = '=IF(B3<>1,0,' + $findExpression + ')'
    $Sheet.Range('B5').Formula2 = '=IF(B4=0,"",' + (Get-ModeExpression 'INDEX({0}[game_id],$B$4)' '""') + ')'
    $numericFields = [ordered]@{
        B6 = 'information_cutoff'
        B10 = 'elo_diff'
        B11 = 'form_margin_diff'
        B12 = 'rest_diff'
        B13 = 'prior_scoring_total'
        B24 = 'observed_home_points'
        B25 = 'observed_away_points'
    }
    foreach ($address in $numericFields.Keys) {
        $lookup = 'INDEX({0}[' + $numericFields[$address] + '],$B$4)'
        $numeric = 'IF(COUNT(' + $lookup + ')=1,' + $lookup + ',"")'
        $Sheet.Range($address).Formula2 = '=IF($B$4=0,"",' + (Get-ModeExpression $numeric '""') + ')'
    }
    $Sheet.Range('B6').NumberFormat = 'yyyy-mm-dd'
    $Sheet.Range('B7').Formula2 = '=IF(B4=0,"",4-COUNT(B10:B13))'
    $Sheet.Range('B8').Formula2 = '=IF(OR(COUNT(''Game Inputs''!B5)<>1,''Game Inputs''!B6="",''Game Inputs''!B7=""),"Enter a date and two team IDs",IF(''Game Inputs''!B6=''Game Inputs''!B7,"Unavailable: home and away must differ",IF(NOT(B26),"Unavailable: refresh the selected local CSV",IF(B3>1,"Unavailable: duplicate date and team IDs",IF(B4=0,"Unavailable: no exact matchup in this source",IF(NOT(B9),"Unavailable: missing or invalid cutoff",IF(B7>0,"Forecast available with imputed inputs","Forecast available")))))))'
    $Sheet.Range('B9').Formula2 = '=AND(B4>0,ISNUMBER(B6),B6<=''Game Inputs''!B5)'
    for ($r = 10; $r -le 13; $r++) {
        $parameterRow = $r + 2
        $Sheet.Range("C$r").Formula2 = '=IF($B$4=0,"",--NOT(ISNUMBER(B{0})))' -f $r
        $Sheet.Range("D$r").Formula2 = '=IF($B$4=0,"",(IF(C{0}=1,Parameters!B{1},B{0})-Parameters!C{1})/Parameters!D{1})' -f $r,$parameterRow
    }
    Set-LabelColumn $Sheet 'A17' @('Projected home minus away margin', 'Projected total', 'Home win probability',
        'Away win probability', 'Projected home points', 'Projected away points')
    $Sheet.Range('B17').Formula2 = '=IF(NOT(B9),"",Parameters!B6+SUMPRODUCT(D10:D12,Parameters!E12:E14)+SUMPRODUCT(C10:C12,Parameters!F12:F14))'
    $Sheet.Range('B18').Formula2 = '=IF(NOT(B9),"",Parameters!B7+D13*Parameters!E15+C13*Parameters!F15)'
    $Sheet.Range('B19').Formula2 = '=IF(NOT(B9),"",NORM.DIST(B17,0,Parameters!B8,TRUE))'
    $Sheet.Range('B20').Formula2 = '=IF(NOT(B9),"",1-B19)'
    $Sheet.Range('B21').Formula2 = '=IF(NOT(B9),"",(B18+B17)/2)'
    $Sheet.Range('B22').Formula2 = '=IF(NOT(B9),"",(B18-B17)/2)'
    Set-LabelColumn $Sheet 'A24' @('Observed home points', 'Observed away points')
}

function Write-Dashboard($Sheet) {
    $Sheet.Range('A:A').ColumnWidth = 4
    $Sheet.Range('B:B').ColumnWidth = 30
    $Sheet.Range('C:C').ColumnWidth = 16
    $Sheet.Range('D:J').ColumnWidth = 12
    Set-Title $Sheet 'NBA Win Estimator' 'Choose the date, team IDs, and source on Game Inputs' 'J'
    $Sheet.Range('A4:J4').Merge()
    $Sheet.Range('A4').Formula2 = '=Calculation!B8'
    $Sheet.Range('A4:J4').Interior.Color = $teal
    $Sheet.Range('A4:J4').Font.Color = $white
    $Sheet.Range('A4:J4').Font.Bold = $true
    $Sheet.Range('A4:J4').IndentLevel = 1
    $Sheet.Range('A4:J4').RowHeight = 26
    $rules = $Sheet.Range('A4:J4').FormatConditions
    $unavailable = $rules.Add(2, [Type]::Missing, '=LEFT($A$4,11)="Unavailable"')
    $unavailable.Interior.Color = 0x323294
    $imputed = $rules.Add(2, [Type]::Missing, '=$A$4="Forecast available with imputed inputs"')
    $imputed.Interior.Color = 0x1B587C
    $Sheet.Range('B6:E6').Merge()
    $Sheet.Range('B6').Formula2 = '=IF(Calculation!B2="Synthetic","Synthetic example",IF(Calculation!B2="Local CSV","Local CSV replay","Embedded archive replay"))'
    $Sheet.Range('B6:E6').Font.Bold = $true
    $Sheet.Range('B7').Value2 = 'Matchup'
    $Sheet.Range('C7:E7').Merge()
    $Sheet.Range('C7').Formula2 = '=IF(OR(''Game Inputs''!B6="",''Game Inputs''!B7=""),"",''Game Inputs''!B6&" vs "&''Game Inputs''!B7)'
    $Sheet.Range('B8').Value2 = 'Exclusive data cutoff'
    $Sheet.Range('C8').Formula2 = '=IF(ISNUMBER(Calculation!B6),Calculation!B6,"")'
    $Sheet.Range('C8').NumberFormat = 'yyyy-mm-dd'
    Set-LabelColumn $Sheet 'B10' @('Forecast metric', 'Home win', 'Away win', 'Margin (home minus away)',
        'Combined points', 'Home points', 'Away points')
    $Sheet.Range('C10').Value2 = 'Projection'
    $Sheet.Range('B10:C10').Interior.Color = $teal
    $Sheet.Range('B10:C10').Font.Color = $white
    $Sheet.Range('B10:C10').Font.Bold = $true
    $Sheet.Range('B10:C16').RowHeight = 25
    $projectionCells = @('B19', 'B20', 'B17', 'B18', 'B21', 'B22')
    for ($i=0; $i -lt $projectionCells.Count; $i++) {
        $row = $i + 11
        $Sheet.Range("C$row").Formula2 = '=IF(Calculation!$B$9,Calculation!{0},"")' -f $projectionCells[$i]
    }
    $Sheet.Range('C11:C12').NumberFormat = '0.0%'
    $Sheet.Range('C13').NumberFormat = '+0.0;-0.0;0.0'
    $Sheet.Range('C14:C16').NumberFormat = '0.0'
    $Sheet.Range('C11:C16').Font.Bold = $true
    $Sheet.Range('C11:C16').Interior.Color = $tealTint
    $Sheet.Range('B18').Value2 = 'Missing pregame inputs'
    $Sheet.Range('C18').Formula2 = '=IF(Calculation!B4=0,"",Calculation!B7&" of 4")'
    $Sheet.Range('E18:J18').Merge()
    $Sheet.Range('E18').Formula2 = '=IF(Calculation!B4=0,"",TEXTJOIN(", ",TRUE,IF(Calculation!C10=1,"Elo difference",""),IF(Calculation!C11=1,"Form margin",""),IF(Calculation!C12=1,"Rest difference",""),IF(Calculation!C13=1,"Prior scoring total","")))'
    $Sheet.Range('E18:J18').WrapText = $true
    $Sheet.Range('E18:J18').RowHeight = 24
    $Sheet.Range('B19').Value2 = 'Game ID'
    $Sheet.Range('C19:J19').Merge()
    $Sheet.Range('C19').Formula2 = '=IF(Calculation!B4=0,"",Calculation!B5)'
    $Sheet.Range('B21').Value2 = 'Observed points (replay)'
    $Sheet.Range('C21').Formula2 = '=IF(ISNUMBER(Calculation!B24),Calculation!B24,"")'
    $Sheet.Range('D21').Formula2 = '=IF(ISNUMBER(Calculation!B25),Calculation!B25,"")'
    $Sheet.Range('C20').Value2 = 'Home'
    $Sheet.Range('D20').Value2 = 'Away'
    $Sheet.Range('B21:D21').Interior.Color = $blueTint
    Set-TextBlock $Sheet 23 'J' 'A positive margin favors the home team. Observed points do not enter forecast formulas.' 24
    $Sheet.Range('A25:J25').Merge()
    $Sheet.Range('A25').Formula2 = '="  Model v3 / "&Parameters!B4&" / "&LEFT(Parameters!B5,16)'
    $Sheet.Range('A25:J25').Interior.Color = $blueTint
    $Sheet.Range('A25:J25').RowHeight = 23

    $anchor = $Sheet.Range('E7:J17')
    $chartObject = $Sheet.ChartObjects().Add([double]$anchor.Left, [double]$anchor.Top, [double]$anchor.Width, [double]$anchor.Height)
    $chartObject.Name = 'V3WinProbability'
    $chart = $chartObject.Chart
    $chart.ChartType = 51
    $chart.SetSourceData($Sheet.Range('B10:C12'), 2)
    $chart.HasLegend = $false
    $chart.HasTitle = $true
    $chart.ChartTitle.Text = 'Win probability'
    $axis = $chart.Axes(2)
    $axis.MinimumScale = 0
    $axis.MaximumScale = 1
    $axis.TickLabels.NumberFormat = '0%'
    $chart.SeriesCollection(1).Format.Fill.ForeColor.RGB = $teal
}

function Write-Guide($Sheet, [bool]$QueryBound, [bool]$IsIntegrated) {
    $Sheet.Range('A:H').ColumnWidth = 15
    Set-Title $Sheet 'Workbook guide' 'Historical replay and demonstration' 'H'
    Set-Band $Sheet 'A4:H4' 'Synthetic examples'
    Set-TextBlock $Sheet 5 'H' 'Choose Synthetic on Game Inputs and enter one of the date and team pairs below. The example predictors are fictional.'
    Set-TextBlock $Sheet 6 'H' '2026-01-15   BOS home / NYK away   All four predictors available' 24
    Set-TextBlock $Sheet 7 'H' '2026-01-16   LAL home / GSW away   Form margin missing, rest difference zero' 24
    Set-TextBlock $Sheet 8 'H' '2026-01-17   DEN home / DAL away   Elo difference zero, three predictors missing' 24
    Set-Band $Sheet 'A10:H10' 'Historical replay'
    if ($QueryBound) {
        Set-TextBlock $Sheet 11 'H' 'Paste the absolute CSV path on Game Inputs. Refresh V3ForecastArchive in Data > Queries & Connections. Wait for a successful refresh, then select Local CSV. Refresh again after editing the file.' 48
    }
    else {
        Set-TextBlock $Sheet 11 'H' 'Excel could not bind the query when building this workbook. The direct archive build accepts a local games.csv and provides Archive replay.' 40
    }
    Set-TextBlock $Sheet 12 'H' 'Archive replay selects an embedded export, when present. Matchups require an exact game date and team orientation. The cutoff is exclusive.' 36
    Set-TextBlock $Sheet 13 'H' 'The dashboard reports unavailable for missing or duplicate matchups. A missing predictor in a matched matchup uses the fitted training median.' 36
    Set-TextBlock $Sheet 14 'H' 'The export supplies all four pregame predictors. Market lines, live-game updates, and newly computed team features are outside this workbook.' 36
    if ($IsIntegrated) {
        Set-Band $Sheet 'A16:H16' 'Private legacy archive'
        Set-TextBlock $Sheet 17 'H' 'Legacy sheets are hidden in this copy. Use Excel Unhide to inspect them. Refresh only V3ForecastArchive when loading an explicit local file.' 36
    }
}

function Write-Changelog($Sheet, [bool]$IsIntegrated) {
    $Sheet.Range('A:H').ColumnWidth = 15
    Set-Title $Sheet 'Changelog' 'Workbook and replay changes' 'H'
    Set-Band $Sheet 'A4:H4' 'v3'
    Set-TextBlock $Sheet 5 'H' 'Added the margin-normal forecast, signed home-minus-away margin, point projections, and a native probability chart.' 34
    Set-TextBlock $Sheet 6 'H' 'Added synthetic examples, exact matchup selection, and a Power Query for a user-selected local export.' 34
    Set-TextBlock $Sheet 7 'H' 'Added training-median imputation and a visible count of missing predictors.' 30
    if ($IsIntegrated) {
        Set-Band $Sheet 'A9:H9' 'Private integration'
        Set-TextBlock $Sheet 10 'H' 'Corrected the weighted mean and its deviation in Calc, plus the away ATS lookups in ATS Data. Missing inputs stay blank.' 40
    }
}

$output = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputPath)
if ($output -notmatch '^[A-Za-z]:[\\/]' -or [IO.Path]::GetExtension($output) -ine '.xlsx') {
    throw 'OutputPath must be a local .xlsx file.'
}
if (Test-Path -LiteralPath $output) { throw 'OutputPath already exists. Choose a new filename.' }
$integrated = ![string]::IsNullOrWhiteSpace($LegacyWorkbookPath)
$withArchive = ![string]::IsNullOrWhiteSpace($ArchiveCsvPath)
if ($integrated -or $withArchive) { Assert-PrivateDestination $output }

$parameters = Get-Content -LiteralPath (Resolve-LocalInput $ModelParametersPath) -Encoding UTF8 -Raw | ConvertFrom-Json
if ($parameters.probability_model -cne 'margin_normal' -or $null -ne $parameters.sigmoid -or
    $parameters.selection_sha256 -cnotmatch '^[a-f0-9]{64}$') {
    throw 'The builder requires frozen margin_normal parameters without sigmoid calibration.'
}
Assert-ModelNumber $parameters.margin_residual_sigma 'margin_residual_sigma'
if ($parameters.margin_residual_sigma -le 0) { throw 'The margin residual sigma must be positive.' }
Assert-LinearModel $parameters.ridge_margin $features[0..2]
Assert-LinearModel $parameters.ridge_total @($features[3])

$archiveRows = @()
if ($withArchive) {
    $sourceCsv = Resolve-LocalInput $ArchiveCsvPath
    if ([IO.Path]::GetExtension($sourceCsv) -ine '.csv') { throw 'ArchiveCsvPath must be a CSV.' }
    $archiveRows = @(
        Import-Csv -LiteralPath $sourceCsv -Encoding UTF8 | ForEach-Object {
            if (($_.PSObject.Properties.Name -join ',') -cne ($columns -join ',')) {
                throw 'Archive CSV headers must match the games.csv export in order.'
            }
            $record = @{}
            foreach ($column in $columns) { $record[$column] = Convert-ArchiveValue $column $_.$column }
            if ($null -eq $record.game_id -or $null -eq $record.game_date -or
                $null -eq $record.information_cutoff -or $record.information_cutoff -gt $record.game_date -or
                $record.home_team_id -cnotin $teamIds -or $record.away_team_id -cnotin $teamIds -or
                $record.home_team_id -ceq $record.away_team_id) {
                throw 'Archive row has an invalid date, cutoff, identifier, or team orientation.'
            }
            $record
        }
    )
    if ($archiveRows.Count -eq 0 -or $archiveRows.Count -gt 1048575) { throw 'Archive row count is outside Excel table limits.' }
}

$syntheticRows = @(
    @{game_id='SYNTH-01'; season_end_year=2026; game_date=([datetime]::new(2026,1,15).ToOADate())
      information_cutoff=([datetime]::new(2026,1,15).ToOADate()); home_team_id='BOS'; away_team_id='NYK'
      elo_diff=45.0; form_margin_diff=3.2; rest_diff=0.0; prior_scoring_total=223.5},
    @{game_id='SYNTH-02'; season_end_year=2026; game_date=([datetime]::new(2026,1,16).ToOADate())
      information_cutoff=([datetime]::new(2026,1,16).ToOADate()); home_team_id='LAL'; away_team_id='GSW'
      elo_diff=-21.0; rest_diff=0.0; prior_scoring_total=226.25},
    @{game_id='SYNTH-03'; season_end_year=2026; game_date=([datetime]::new(2026,1,17).ToOADate())
      information_cutoff=([datetime]::new(2026,1,17).ToOADate()); home_team_id='DEN'; away_team_id='DAL'
      elo_diff=0.0}
)

$legacySource = $null
if ($integrated) {
    $legacySource = Resolve-LocalInput $LegacyWorkbookPath
    if ((Get-FileHash -LiteralPath $legacySource -Algorithm SHA256).Hash -ine $legacyDigest) {
        throw 'Legacy source SHA-256 does not match the reviewed workbook.'
    }
}

$navy = 0x39251B
$teal = 0x73650B
$white = 0xFFFFFF
$blueTint = 0xF5EFE8
$tealTint = 0xF1F4D9

$folder = [IO.Path]::GetDirectoryName($output)
$stageFolder = Join-Path $folder ('.excel-build-' + [guid]::NewGuid().ToString('N'))
$stage = Join-Path $stageFolder ([IO.Path]::GetFileName($output))
Assert-NoRunningExcel
Initialize-ExcelProcessLookup
$null = [IO.Directory]::CreateDirectory($stageFolder)
$excel = $book = $guard = $priorUserName = $excelProcess = $failure = $cleanupError = $null
$tabs = $sheet = $first = $null
$ownsExcel = $false
$sessionLabel = 'build_excel.ps1 ' + [IO.Path]::GetFileName($output)
$legacyRefreshAll = @{Disabled=0; Unsupported=0}
try {
    if ($integrated) {
        [IO.File]::Copy($legacySource, $stage)
        if ((Get-FileHash -LiteralPath $stage -Algorithm SHA256).Hash -ine $legacyDigest) {
            throw 'Staged copy SHA-256 does not match the reviewed workbook.'
        }
    }
    Assert-NoRunningExcel
    $startedAt = [datetime]::UtcNow
    $excel = New-Object -ComObject Excel.Application
    $excelProcess = Get-ExcelApplicationProcess $excel
    $ownsExcel = $excelProcess.ProcessName -ieq 'EXCEL' -and
        $excelProcess.StartTime.ToUniversalTime() -ge $startedAt -and
        $excelProcess.SessionId -eq (Get-Process -Id $PID).SessionId
    if (!$ownsExcel) { throw 'COM did not connect to a new Excel process in this session.' }
    Register-ExcelSession $excelProcess $sessionLabel
    $excel.Visible = $false
    $excel.DisplayAlerts = $false
    $excel.AskToUpdateLinks = $false
    $excel.EnableEvents = $false
    $excel.AutomationSecurity = 3
    if (!$integrated) {
        $priorUserName = $excel.UserName
        $excel.UserName = 'NBA Win Estimator'
    }
    $guard = $excel.Workbooks.Add(-4167)
    $excel.Calculation = -4135
    $excel.CalculateBeforeSave = $false
    $legacyNames = @()
    if ($integrated) {
        $book = $excel.Workbooks.Open($stage, 0, $false)
        if ($book.ReadOnly) { throw 'The staged copy opened read-only.' }
        $guard.Close($false)
        $guard = $null
        for ($i = 1; $i -le $book.Worksheets.Count; $i++) { $legacyNames += $book.Worksheets.Item($i).Name }
        Add-LegacyFixes $book
        $legacyRefreshAll = Disable-LegacyRefreshAll $book
    }
    else {
        $book = $guard
        $guard = $null
        $book.RemovePersonalInformation = $true
    }

    $tabs = @{}
    $names = @('Dashboard', 'Guide', 'Game Inputs', 'Parameters', 'Changelog', 'Data', 'Calculation', 'Teams')
    for ($i = $names.Count - 1; $i -ge 0; $i--) {
        $name = $names[$i]
        $first = $book.Worksheets.Item(1)
        if (!$integrated -and $name -eq 'Teams') { $sheet = $first }
        else { $sheet = $book.Worksheets.Add($first) }
        $sheet.Name = $name
        $tabs[$name] = $sheet
    }

    Set-LabelColumn $tabs.Teams 'A1' (@('Canonical team ID') + $teamIds)
    Set-LabelColumn $tabs.Teams 'C1' @('Source mode', 'Synthetic', 'Local CSV', 'Archive replay')
    $null = $book.Names.Add('V3TeamIds', '=Teams!$A$2:$A$31')
    $null = $book.Names.Add('V3Modes', '=Teams!$C$2:$C$4')
    $null = $book.Names.Add('V3ArchiveCsvPath', '=''Game Inputs''!$B$12')
    $initial = $syntheticRows[0]
    $initialMode = 'Synthetic'
    if ($withArchive) { $initial = $archiveRows[0]; $initialMode = 'Archive replay' }
    Write-GameInputs $tabs['Game Inputs'] $initial $initialMode
    Write-Parameters $tabs.Parameters $parameters
    $null = New-InputTable $tabs.Data 'A1' 'V3Synthetic' $syntheticRows
    $null = New-InputTable $tabs.Data 'AD1' 'V3ReplayRows' $archiveRows
    $queryBound = Add-ArchiveQuery $book $tabs.Data
    Write-Calculation $tabs.Calculation
    Write-Dashboard $tabs.Dashboard
    Write-Guide $tabs.Guide $queryBound $integrated
    Write-Changelog $tabs.Changelog $integrated

    foreach ($name in $names[0..4]) {
        $tabs[$name].Activate()
        $excel.ActiveWindow.DisplayGridlines = $false
    }
    $tabs['Game Inputs'].Activate()
    $excel.ActiveWindow.SplitRow = 4
    $excel.ActiveWindow.FreezePanes = $true
    $tabs.Dashboard.Activate()
    $excel.ActiveWindow.SplitRow = 4
    $excel.ActiveWindow.FreezePanes = $true
    $tabs.Dashboard.Range('A1').Select()
    foreach ($name in @('Data', 'Calculation', 'Teams')) { $tabs[$name].Visible = 0 }
    foreach ($name in $legacyNames) {
        $sheet = $book.Worksheets.Item($name)
        if ($sheet.Visible -eq -1) { $sheet.Visible = 0 }
    }

    $excel.Calculation = -4105
    $tabs.Calculation.Calculate()
    $tabs.Dashboard.Calculate()
    if ($tabs.Calculation.Range('B9').Value2 -ne $true) {
        throw 'The initial matchup did not produce an available forecast.'
    }
    if ($integrated) {
        $book.Save()
        if ((Get-FileHash -LiteralPath $legacySource -Algorithm SHA256).Hash -ine $legacyDigest) {
            throw 'The source workbook changed during the build.'
        }
    }
    else { $book.SaveAs($stage, 51) }
    $book.Close($false)
    $book = $null
    [IO.File]::Move($stage, $output)
    [pscustomobject]@{
        Path = $output
        Mode = $initialMode
        LocalQueryBound = $queryBound
        IntegratedLegacy = $integrated
        LegacyRefreshAllDisabled = $legacyRefreshAll.Disabled
        LegacyRefreshAllUnsupported = $legacyRefreshAll.Unsupported
        EmbeddedArchiveRows = $archiveRows.Count
        SelectionSha256 = $parameters.selection_sha256
    }
}
catch {
    $failure = $_
    throw
}
finally {
    # Release the sheets before the workbooks close (see excel_session.ps1); each step runs even if one fails.
    $tabs = $sheet = $first = $null
    Clear-ExcelComReferences
    foreach ($workbook in @($book, $guard)) {
        if ($null -eq $workbook) { continue }
        try { $workbook.Close($false) } catch { if ($null -eq $cleanupError) { $cleanupError = $_ } }
        try { $null = [Runtime.InteropServices.Marshal]::FinalReleaseComObject($workbook) } catch { }
    }
    $workbook = $book = $guard = $null
    if ($null -ne $excel) {
        if ($ownsExcel) {
            try {
                if ($null -ne $priorUserName) { $excel.UserName = $priorUserName }
            } catch { if ($null -eq $cleanupError) { $cleanupError = $_ } }
            try { $excel.Quit() } catch { if ($null -eq $cleanupError) { $cleanupError = $_ } }
        }
        try { $null = [Runtime.InteropServices.Marshal]::FinalReleaseComObject($excel) } catch { }
        $excel = $null
    }
    Clear-ExcelComReferences
    if ($ownsExcel) { Close-ExcelSession $excelProcess $sessionLabel }
    if ([IO.File]::Exists($stage)) { [IO.File]::Delete($stage) }
    if ([IO.Directory]::Exists($stageFolder)) { [IO.Directory]::Delete($stageFolder) }
}
if ($null -ne $cleanupError -and $null -eq $failure) { throw $cleanupError }
