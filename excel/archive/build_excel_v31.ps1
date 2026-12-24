[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$OutputPath,
    [string]$TemplatePath,
    [string]$DailyCsvPath,
    [string]$ReplayCsvPath,
    [string]$HistoryQualityCsvPath,
    [string]$LiveQualityCsvPath,
    [string]$GameDate,
    [string]$FixtureId
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'excel_session.ps1')
if (-not $TemplatePath) { $TemplatePath = Join-Path $PSScriptRoot 'NBA_Win_Estimator_v3.xlsx' }
$culture = [Globalization.CultureInfo]::InvariantCulture
$navy = 0x39251B
$teal = 0x73650B
$white = 0xFFFFFF
$blueTint = 0xF5EFE8
$tealTint = 0xF1F4D9

$archiveColumns = @(
    'game_id', 'season_end_year', 'game_date', 'information_cutoff', 'home_team_id', 'away_team_id',
    'observed_home_points', 'observed_away_points', 'observed_home_win', 'observed_margin', 'observed_total',
    'p_home_rate', 'p_elo', 'p_logistic_elo', 'p_logistic_full', 'p_margin_normal', 'p_selected_home',
    'p_selected_away', 'baseline_margin', 'baseline_total', 'projected_margin', 'projected_total',
    'projected_home_points', 'projected_away_points', 'elo_diff', 'form_margin_diff', 'rest_diff', 'prior_scoring_total'
)
$dailyColumns = @(
    'row_type', 'update_state', 'message', 'game_date', 'fixture_id', 'matchup', 'season_end_year',
    'home_team_id', 'away_team_id', 'tipoff_utc', 'generated_at_utc', 'source_observed_at_utc',
    'feature_cutoff_utc', 'model_version', 'forecast_id'
) + $archiveColumns[11..27]
$replayColumns = $archiveColumns + @(
    'model_version', 'validation_role', 'train_through_season', 'matchup', 'model_parameters_sha256'
)
$qualityColumns = @(
    'cohort', 'season_end_year', 'model_version', 'games', 'covered_games', 'log_loss', 'brier', 'accuracy',
    'ece_10', 'margin_mae', 'margin_rmse', 'total_mae', 'total_rmse', 'mean_home_probability', 'actual_home_rate',
    'as_of_utc'
)
$textColumns = @(
    'row_type', 'update_state', 'message', 'fixture_id', 'matchup', 'home_team_id', 'away_team_id', 'tipoff_utc',
    'generated_at_utc', 'source_observed_at_utc', 'feature_cutoff_utc', 'model_version', 'forecast_id', 'game_id',
    'validation_role', 'model_parameters_sha256', 'cohort', 'as_of_utc'
)
$integerColumns = @(
    'season_end_year', 'train_through_season', 'observed_home_points', 'observed_away_points',
    'observed_home_win', 'observed_margin', 'observed_total', 'games', 'covered_games'
)

function Set-Labels($Sheet, [string]$Address, [string[]]$Labels, [switch]$Across) {
    $rows = if ($Across) { 1 } else { $Labels.Count }
    $columns = if ($Across) { $Labels.Count } else { 1 }
    $values = [object[,]]::new($rows, $columns)
    for ($index = 0; $index -lt $Labels.Count; $index++) {
        if ($Across) { $values[0, $index] = $Labels[$index] }
        else { $values[$index, 0] = $Labels[$index] }
    }
    $Sheet.Range($Address).Resize($rows, $columns).Value2 = $values
}

function Set-Header($Sheet, [string]$Title, [string]$Subtitle, [string]$EndColumn) {
    $canvas = $Sheet.Range(('A1:{0}40' -f $EndColumn))
    $canvas.Font.Name = 'Aptos'
    $canvas.Font.Size = 11
    $canvas.Font.Color = $navy
    $canvas.Interior.Color = $white
    $canvas.VerticalAlignment = -4108
    $titleRange = $Sheet.Range(('A1:{0}1' -f $EndColumn))
    $titleRange.Merge()
    $titleRange.Interior.Color = $navy
    $titleRange.Font.Color = $white
    $titleRange.Font.Bold = $true
    $titleRange.Font.Size = 24
    $titleRange.RowHeight = 42
    $Sheet.Range('A1').Value2 = '  ' + $Title
    $subtitleRange = $Sheet.Range(('A2:{0}2' -f $EndColumn))
    $subtitleRange.Merge()
    $subtitleRange.Interior.Color = $blueTint
    $subtitleRange.RowHeight = 26
    $Sheet.Range('A2').Value2 = '  ' + $Subtitle
    $Sheet.Tab.Color = $teal
}

function Set-Band($Sheet, [string]$Address, [string]$Label) {
    $range = $Sheet.Range($Address)
    $range.Merge()
    $range.Interior.Color = $teal
    $range.Font.Color = $white
    $range.Font.Bold = $true
    $range.RowHeight = 24
    $range.Cells.Item(1,1).Value2 = '  ' + $Label
}

function Set-TableHeader($Sheet, [string]$Address) {
    $range = $Sheet.Range($Address)
    $range.Interior.Color = $teal
    $range.Font.Color = $white
    $range.Font.Bold = $true
    $range.WrapText = $true
    $range.RowHeight = 28
}

function Get-LocalQuery([string]$CsvPath, [string[]]$Columns, [switch]$Daily) {
    $names = ($Columns | ForEach-Object { '"' + $_ + '"' }) -join ', '
    $pairs = foreach ($column in $Columns) {
        $type = if ($column -in $textColumns) { 'type text' } elseif ($column -in @('game_date', 'information_cutoff')) {
            'type date'
        } elseif ($column -in $integerColumns) { 'Int64.Type' } else { 'type number' }
        '{"' + $column + '", ' + $type + '}'
    }
    $extra = if ($Daily) {
        @'
    Status = Table.SelectRows(Typed, each [row_type] = "status"),
    Forecasts = Table.SelectRows(Typed, each [row_type] = "forecast"),
    ParseUTC = (value as nullable text) as datetimezone =>
        if value <> null and (Text.EndsWith(value, "Z") or Text.EndsWith(value, "+00:00"))
        then DateTimeZone.FromText(value, [Culture="en-US"]) else error "Expected a UTC timestamp.",
    CheckedStatus = if Table.RowCount(Status) <> 1 or List.First(Typed[row_type], null) <> "status"
        or Table.RowCount(Typed) <> 1 + Table.RowCount(Forecasts)
        then error "The daily file must start with one status row." else Status{0},
    CheckedState = if List.Contains({"ready", "no_upcoming", "error"}, CheckedStatus[update_state])
        and CheckedStatus[game_date] <> null
        and (CheckedStatus[update_state] = "ready" or Table.IsEmpty(Forecasts))
        then CheckedStatus[update_state] else error "Invalid daily source state.",
    WithTipoff = Table.AddColumn(Typed, "tipoff_local", each if [row_type] = "forecast"
        then DateTimeZone.RemoveZone(DateTimeZone.ToLocal(ParseUTC([tipoff_utc]))) else null, type nullable datetime),
    WithPregame = Table.AddColumn(WithTipoff, "valid_pregame", each if [row_type] <> "forecast" then false else
        let Generated = ParseUTC([generated_at_utc]), Tipoff = ParseUTC([tipoff_utc]),
            FeatureCutoff = ParseUTC([feature_cutoff_utc]), Seen = ParseUTC([source_observed_at_utc])
        in [update_state] = "ready" and [game_date] = CheckedStatus[game_date] and Generated < Tipoff
            and FeatureCutoff <= Generated and Seen <= Generated and [forecast_id] <> null
            and [fixture_id] <> null and [model_version] <> null and [matchup] <> null
            and [home_team_id] <> null and [away_team_id] <> null and [home_team_id] <> [away_team_id],
        type logical),
    Validated = if CheckedState <> "error" and Table.IsEmpty(Table.SelectRowsWithErrors(WithPregame))
        then WithPregame else if CheckedState = "error" then WithPregame else error "Invalid daily forecast timestamps.",
'@
    } else { '    Validated = Typed,' }
    $extraColumns = if ($Daily) { ', "tipoff_local", "valid_pregame"' } else { '' }
    $extraTypes = if ($Daily) { ', {"tipoff_local", type datetime}, {"valid_pregame", type logical}' } else { '' }
    $source = @'
let
    ColumnNames = {__COLUMNS__},
    ColumnTypes = {__TYPES__},
    EnteredPath = "__PATH__",
    Path = Text.Trim(EnteredPath),
    RefreshUTC = DateTimeZone.ToText(DateTimeZone.FixedUtcNow(), [Format="yyyy-MM-dd'T'HH:mm:ss'Z'", Culture="en-US"]),
    Empty = Table.TransformColumnTypes(#table({__COLUMNS____EXTRA_COLUMNS__},
        {List.Repeat({null}, List.Count({__COLUMNS____EXTRA_COLUMNS__}))}), {__TYPES____EXTRA_TYPES__}, "en-US"),
    RowsFromFile = if Path = "" then Empty else
    let
    Drive = Text.Upper(Text.Start(Path, 1)),
    IsLocalCsv = Text.Length(Path) > 7 and Text.Length(Drive) = 1
        and Text.Contains("ABCDEFGHIJKLMNOPQRSTUVWXYZ", Drive)
        and (Text.Range(Path, 1, 2) = ":\" or Text.Range(Path, 1, 2) = ":/")
        and Text.EndsWith(Path, ".csv", Comparer.OrdinalIgnoreCase),
    File = if IsLocalCsv then File.Contents(Path) else error "Use an absolute local Windows CSV path.",
    Csv = Csv.Document(File, [Delimiter=",", Encoding=65001, QuoteStyle=QuoteStyle.Csv]),
    Headed = Table.PromoteHeaders(Csv, [PromoteAllScalars=true]),
    Checked = if Table.ColumnNames(Headed) = ColumnNames then Headed else error "The CSV columns do not match this export.",
    Blanks = Table.ReplaceValue(Checked, "", null, Replacer.ReplaceValue, ColumnNames),
    TypedInput = Table.TransformColumnTypes(Blanks, ColumnTypes, "en-US"),
    Typed = if Table.IsEmpty(Table.SelectRowsWithErrors(TypedInput)) then TypedInput else error "The CSV contains invalid values.",
__DAILY_LOGIC__
    Buffered = Table.Buffer(Validated)
    in Buffered,
    Result = if Path = "" then null else try Table.Buffer(RowsFromFile),
    State = if Result = null then "not_configured" else if Result[HasError] then "load_error"
        else if Table.IsEmpty(Result[Value]) then "empty" else "loaded",
    Message = if State = "load_error" then Result[Error][Message] else null,
    Rows = if State = "loaded" then Result[Value] else Empty,
    WithPath = Table.AddColumn(Rows, "loaded_source_path", each EnteredPath, type text),
    WithTime = Table.AddColumn(WithPath, "loaded_at_utc", each if List.Contains({"loaded", "empty"}, State) then RefreshUTC else null, type text),
    WithState = Table.AddColumn(WithTime, "load_state", each State, type text),
    WithMessage = Table.AddColumn(WithState, "load_message", each Message, type text)
in
    WithMessage
'@
    $literalPath = $CsvPath.Replace('#', '#(0023)').Replace('"', '""')
    return $source.Replace('__COLUMNS__', $names).Replace('__TYPES__', ($pairs -join ', ')).
        Replace('__DAILY_LOGIC__', $extra).Replace('__EXTRA_COLUMNS__', $extraColumns).
        Replace('__EXTRA_TYPES__', $extraTypes).Replace('__PATH__', $literalPath)
}

function Add-LocalQuery($Book, $Sheet, [hashtable]$Source) {
    $name = $Source.Query
    $formula = Get-LocalQuery $Source.Input $Source.Columns -Daily:($name -eq 'V31DailyForecasts')
    $null = $Book.Queries.Add($name, $formula, 'Imports the local estimator CSV configured for this workbook.')
    $connection = 'OLEDB;Provider=Microsoft.Mashup.OleDb.1;Data Source=$Workbook$;Location=' +
        $name + ';Extended Properties=""'
    $table = $Sheet.ListObjects.Add(0, $connection, [Type]::Missing, 1, $Sheet.Range($Source.Anchor))
    $queryTable = $table.QueryTable
    $queryTable.CommandType = 2
    $queryTable.CommandText = 'SELECT * FROM [' + $name + ']'
    $queryTable.RefreshOnFileOpen = $false
    $queryTable.BackgroundQuery = $false
    $queryTable.WorkbookConnection.RefreshWithRefreshAll = $true
    if (!$queryTable.Refresh($false)) { throw ('Excel did not load the schema for ' + $name + '.') }
    $expectedColumns = $Source.Columns.Count + 4
    if ($name -eq 'V31DailyForecasts') { $expectedColumns += 2 }
    if ($table.ListColumns.Count -ne $expectedColumns) { throw ('Unexpected query schema for ' + $name + '.') }
    $table.Name = $Source.Table
    $table.TableStyle = 'TableStyleMedium2'
    return ,$table
}

function Get-FullPath([string]$Path) {
    return $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path)
}

function Assert-PrivateOutput([string]$Target, [string]$Repository) {
    $roots = @(Join-Path $Repository 'outputs')
    $parent = Split-Path -Parent $Repository
    if ((Split-Path -Leaf $parent) -eq '.cache') {
        $roots += Join-Path (Split-Path -Parent $parent) 'outputs'
    }
    foreach ($root in $roots) {
        if (!$Target.StartsWith($root + '\', [StringComparison]::OrdinalIgnoreCase)) { continue }
        $folder = Split-Path -Parent $Target
        while ($folder.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)) {
            if ([IO.Directory]::Exists($folder) -and
                ([IO.File]::GetAttributes($folder) -band [IO.FileAttributes]::ReparsePoint)) {
                throw 'Private builds require ordinary directories inside outputs.'
            }
            $folder = Split-Path -Parent $folder
        }
        return
    }
    throw 'Builds that load local CSV files must use an output path inside the ignored outputs directory.'
}

function Initialize-ExcelProcessLookup {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
namespace NbaWinEstimatorV31 {
    public static class WindowProcess {
        [DllImport("user32.dll")]
        public static extern uint GetWindowThreadProcessId(IntPtr window, out uint processId);
    }
}
'@
}

function Get-ExcelProcess($Application) {
    $excelProcessId = [uint32]0
    $threadId = [NbaWinEstimatorV31.WindowProcess]::GetWindowThreadProcessId(
        [IntPtr][long]$Application.Hwnd, [ref]$excelProcessId)
    if ($threadId -eq 0 -or $excelProcessId -eq 0) { throw 'Unable to verify Excel process ownership.' }
    return Get-Process -Id $excelProcessId
}

function Set-List($Range, [string]$Name, [string]$Prompt) {
    $Range = $Range.MergeArea
    $Range.Validation.Delete()
    try { $Range.Validation.Add(3, 1, 1, ('=' + $Name)) }
    catch { throw ('Excel did not accept the {0} dropdown. {1}' -f $Name, $_.Exception.Message) }
    $Range.Validation.IgnoreBlank = $true
    $Range.Validation.InCellDropdown = $true
    $Range.Validation.InputMessage = $Prompt
    $Range.Validation.ErrorMessage = $Prompt
    $Range.Validation.ShowInput = $true
    $Range.Validation.ShowError = $true
}

function Write-Inputs($Book, $Sheet, $Teams, [object[]]$Sources) {
    $Sheet.Range('A2').Value2 = '  Choose the source and matchup'
    $Sheet.Range('A5').Value2 = 'Replay or demo date'
    $Sheet.Range('B6:B7').Validation.Delete()
    $Sheet.Range('B6:B7').Interior.Color = $blueTint
    $Sheet.Range('B6:B7').NumberFormat = 'General'
    $Sheet.Range('B6').Formula2 = '=IFERROR(IF(Calculation!B30=0,"",INDEX(''Daily Forecasts''!$A$7#,Calculation!B30,2)),"")'
    $Sheet.Range('B7').Formula2 = '=IFERROR(IF(Calculation!B30=0,"",INDEX(''Daily Forecasts''!$A$7#,Calculation!B30,3)),"")'
    $Sheet.Range('A9').Value2 = 'Matchup'
    $Sheet.Range('B9:H9').Merge()
    $Sheet.Range('B9:H9').Interior.Color = $tealTint
    $Sheet.Range('B9:H9').RowHeight = 24
    $Sheet.Range('B9').NumberFormat = '@'
    Set-Labels $Teams 'C2' @('Demo', 'Current Forecast', 'Historical Replay', 'Local CSV', 'Archive replay')
    $Book.Names.Item('V3Modes').RefersTo = '=Teams!$C$2:$C$6'
    Set-List ($Sheet.Range('B8')) 'V3Modes' 'Select a forecast or replay source.'
    $null = $Book.Names.Add('V31MatchList', '=''Daily Forecasts''!$A$7:INDEX(''Daily Forecasts''!$A:$A,6+IFERROR(ROWS(''Daily Forecasts''!$A$7#),1))')
    Set-List ($Sheet.Range('B9')) 'V31MatchList' 'Select a matchup from the list for this date and source.'
    $Sheet.Range('B8').Value2 = 'Demo'
    $Sheet.Range('B9').Value2 = '2026-01-15 NYK @ BOS [SYNTH-01]'

    $Sheet.Range('A14').Value2 = '  Local CSV loads the v3 archive. Use the source settings below for current forecasts and stored v3.1 replay.'
    $Sheet.Range('A15').Value2 = '  Current Forecast uses the league date from the daily export. Choose a matchup after updating the source.'
    Set-Band $Sheet 'A17:H17' 'Current Forecast'
    $Sheet.Range('A18').Value2 = 'Selected forecast status'
    $Sheet.Range('B18:H18').Merge()
    $Sheet.Range('B18').Formula2 = '=Calculation!B8'
    $Sheet.Range('B18:H18').Interior.Color = $blueTint
    $Sheet.Range('B18:H18').WrapText = $true
    $Sheet.Range('A18:H18').RowHeight = 36
    Set-Labels $Sheet 'A19' @('Home win', '', 'Away win', '', 'Margin', '', 'Total', '') -Across
    foreach ($pair in @(@('B19', 'B19'), @('D19', 'B20'), @('F19', 'B17'), @('H19', 'B18'))) {
        $Sheet.Range($pair[0]).Formula2 = '=IF(Calculation!B9,Calculation!{0},"")' -f $pair[1]
        $Sheet.Range($pair[0]).Interior.Color = $tealTint
        $Sheet.Range($pair[0]).Font.Bold = $true
    }
    $Sheet.Range('B19,D19').NumberFormat = '0.0%'
    $Sheet.Range('F19').NumberFormat = '+0.0;-0.0;0.0'
    $Sheet.Range('H19').NumberFormat = '0.0'
    $Sheet.Range('A19:H19').RowHeight = 26
    $Sheet.Range('A20').Value2 = 'Scheduled tipoff (UTC)'
    $Sheet.Range('A21').Value2 = 'Forecast generated (UTC)'
    $Sheet.Range('A22').Value2 = 'Game ID'
    $Sheet.Range('A23').Value2 = 'Forecast ID'
    $Sheet.Range('A24').Value2 = 'Last successful refresh (UTC)'
    $Sheet.Range('E20').Value2 = 'Cutoff'
    $Sheet.Range('E21').Value2 = 'Data updated (UTC)'
    $Sheet.Range('E22').Value2 = 'Model'
    $Sheet.Range('E24').Value2 = 'Source state'
    foreach ($entry in @(
        @('B20:D20', 'B20', 'B40'), @('F20:H20', 'F20', 'B6'), @('B21:D21', 'B21', 'B41'),
        @('F21:H21', 'F21', 'B49'), @('B22:D22', 'B22', 'B5'), @('F22:H22', 'F22', 'B43'),
        @('B23:H23', 'B23', 'B44'), @('B24:D24', 'B24', 'B33'), @('F24:H24', 'F24', 'B35')
    )) {
        $Sheet.Range($entry[0]).Merge()
        $Sheet.Range($entry[1]).Formula2 = '=IF(Calculation!{0}="","",Calculation!{0})' -f $entry[2]
    }
    $Sheet.Range('F20').NumberFormat = 'yyyy-mm-dd'
    $Sheet.Range('F22:H22').WrapText = $true
    $Sheet.Range('A20:H24').RowHeight = 24
    $Sheet.Range('A22:H22').RowHeight = 32

    Set-Band $Sheet 'A26:H26' 'Configured CSV sources'
    foreach ($source in $Sources) {
        $row = $source.Row
        $Sheet.Range("A$row").Value2 = $source.Label
        $range = $Sheet.Range(('B{0}:H{0}' -f $row))
        $range.Merge()
        $range.NumberFormat = '@'
        $range.Interior.Color = $blueTint
        $range.RowHeight = 25
        $null = $Book.Names.Add($source.PathName, ('=''Game Inputs''!$B${0}' -f $row))
    }
    $Sheet.Range('A32:H32').Merge()
    $Sheet.Range('A32:H32').WrapText = $true
    $Sheet.Range('A32:H32').RowHeight = 36
    $Sheet.Range('A32').Value2 = '  Run the updater, then select Data > Refresh All. Rebuild this workbook to change its configured CSV paths.'
}

function Get-MatchListFormula([string]$Table, [string]$IdColumn, [string]$Gate, [switch]$Stored, [switch]$Current) {
    $id = '{0}[{1}]' -f $Table,$IdColumn
    $date = '{0}[game_date]' -f $Table
    $homeRef = '{0}[home_team_id]' -f $Table
    $awayRef = '{0}[away_team_id]' -f $Table
    $label = if ($Stored) { "${Table}[matchup]" } else { 'TEXT({0},"yyyy-mm-dd")&" "&{1}&" @ "&{2}&" ["&{3}&"]"' -f $date,$awayRef,$homeRef,$id }
    $tipoff = if ($Current) { 'IF({0}[tipoff_utc]="","",{0}[tipoff_utc])' -f $Table } else { "IF($id<>`"`",`"`",`"`")" }
    $include = '({0}=Calculation!$B$48)*({1}<>"")*({2}<>"")' -f $date,$id,$label
    $empty = 'IF({0}<>"","","")' -f $id
    $scores = @($empty,$empty,$empty,$empty)
    if ($Current) {
        $include += ('*({0}[row_type]="forecast")*({0}[valid_pregame]=TRUE)*({0}[tipoff_local]>NOW())' -f $Table)
        $scores = @('p_selected_home','p_selected_away','projected_margin','projected_total') |
            ForEach-Object { 'IF({0}[{1}]="","",{0}[{1}])' -f $Table,$_ }
    }
    $grid = 'HSTACK({0},{1},{2},{3},{4},{5})' -f $label,$homeRef,$awayRef,$tipoff,$id,($scores -join ',')
    $sortColumn = if ($Current) { 4 } else { 1 }
    return 'IF({0},SORT(FILTER({1},{2},""),{3},1),"")' -f $Gate,$grid,$include,$sortColumn
}

function Write-DailyList($Sheet) {
    $Sheet.Range('A:A').ColumnWidth = 45
    $Sheet.Range('B:C').ColumnWidth = 12
    $Sheet.Range('D:D').ColumnWidth = 31
    $Sheet.Range('E:E').ColumnWidth = 17
    $Sheet.Range('F:I').ColumnWidth = 14
    Set-Header $Sheet 'Daily Forecasts' '  NBA league date and scheduled games from the selected source' 'I'
    $Sheet.Range('A4:I4').Merge()
    $Sheet.Range('A4:I4').WrapText = $true
    $Sheet.Range('A4:I4').RowHeight = 36
    $Sheet.Range('A4:I4').Interior.Color = $blueTint
    $Sheet.Range('A4').Formula2 = '=IF(ISNUMBER(Calculation!B48),"  "&TEXT(Calculation!B48,"yyyy-mm-dd"),"  Select a date or update the daily CSV")&"  /  "&Calculation!B2&IF(Calculation!B35="","","  /  "&Calculation!B35)&IF(IFERROR(INDEX(A7#,1,1),"")="","  /  No matchups","")&IF(Calculation!B49="","","  /  Data updated "&LEFT(Calculation!B49,19)&" UTC")'
    Set-Labels $Sheet 'A6' @('Matchup', 'Home', 'Away', 'Tipoff (UTC)', 'Game ID', 'Home win', 'Away win', 'Home margin', 'Total points') -Across
    Set-TableHeader $Sheet 'A6:I6'
    $demo = Get-MatchListFormula 'V3Synthetic' 'game_id' 'TRUE'
    $archive = Get-MatchListFormula 'V3ReplayRows' 'game_id' 'TRUE'
    $local = Get-MatchListFormula 'V3CsvRows' 'game_id' 'Calculation!B26'
    $daily = Get-MatchListFormula 'V31DailyForecastRows' 'fixture_id' 'AND(Calculation!B28="loaded",Calculation!B32="ready")' -Stored -Current
    $replay = Get-MatchListFormula 'V31HistoricalRows' 'game_id' 'Calculation!B29="loaded"' -Stored
    $Sheet.Range('A7').Formula2 = '=IFERROR(IF(Calculation!B2="Demo",{0},IF(Calculation!B2="Current Forecast",{1},IF(Calculation!B2="Historical Replay",{2},IF(Calculation!B2="Local CSV",{3},IF(Calculation!B2="Archive replay",{4},""))))),"")' -f $demo,$daily,$replay,$local,$archive
    $Sheet.Range('A7:I40').RowHeight = 21
    $Sheet.Range('A7:A40').Font.Bold = $true
    $Sheet.Range('F7:G40').NumberFormat = '0.0%'
    $Sheet.Range('H7:I40').NumberFormat = '0.0'
}

function Get-LoadState([string]$Table, [string]$Path) {
    return 'IF({0}="","not_configured",IFERROR(IF(EXACT({0},INDEX({1}[loaded_source_path],1)),INDEX({1}[load_state],1),"path_changed"),"refresh_required"))' -f $Path,$Table
}

function Get-LoadStatus([string]$StateCell, [string]$Table) {
    return 'SWITCH({0},"loaded","Loaded","empty","CSV has no rows","not_configured","Build a private workbook with a local CSV","path_changed","Restore the configured path or rebuild the workbook","refresh_required","Refresh the configured local CSV","load_error","CSV load failed. "&INDEX({1}[load_message],1),"Source unavailable")' -f $StateCell,$Table
}

function Get-RowValue([string]$Table, [string]$Column, [switch]$Number) {
    $value = 'INDEX({0}[{1}],$B$4)' -f $Table,$Column
    if ($Number) { return 'IF(COUNT({0})=1,{0},"")' -f $value }
    return 'IF({0}="","",{0})' -f $value
}

function Write-Calculation($Sheet) {
    # Keep the native v3 demo and archive calculation for the original sources.
    foreach ($address in @('B3','B4','B5','B6','B8','B9','B10','B11','B12','B13','B17','B18','B19','B20','B21','B22','B24','B25')) {
        $cell = $Sheet.Range($address)
        $cell.Formula2 = $cell.Formula2.Replace('"Synthetic"', '"Demo"')
    }
    Set-Labels $Sheet 'A27' @('Stored forecast source', 'Daily CSV load state', 'Historical CSV load state',
        'Selected list row', 'Matching list entries', 'Daily update state', 'Selected source refresh (UTC)',
        'Daily snapshot date', 'Selected source status', 'Selected local tipoff', 'Verified pregame row',
        'Stored metrics complete', 'Reserved', 'Scheduled tipoff (UTC)', 'Forecast generated (UTC)',
        'Source observed (UTC)', 'Selected model version', 'Forecast ID', 'Historical validation role',
        'Historical training season', 'Historical parameter hash', 'Active league date', 'Last data update (UTC)')
    $Sheet.Range('B27').Formula2 = '=OR(B2="Current Forecast",B2="Historical Replay")'
    $Sheet.Range('B28').Formula2 = '=' + (Get-LoadState 'V31DailyForecastRows' 'V31DailyForecastPath')
    $Sheet.Range('B29').Formula2 = '=' + (Get-LoadState 'V31HistoricalRows' 'V31HistoricalReplayPath')
    $Sheet.Range('B31').Formula2 = '=IFERROR(IF(''Game Inputs''!B9="",0,SUM(--EXACT(''Game Inputs''!B9,INDEX(''Daily Forecasts''!$A$7#,0,1)))),0)'
    $Sheet.Range('B30').Formula2 = '=IFERROR(IF(B31<>1,0,XMATCH(TRUE,EXACT(''Game Inputs''!B9,INDEX(''Daily Forecasts''!$A$7#,0,1)),0)),0)'
    $Sheet.Range('B32').Formula2 = '=IF(B28="loaded",INDEX(V31DailyForecastRows[update_state],1),"")'
    $Sheet.Range('B33').Formula2 = '=IF(B2="Current Forecast",IF(OR(B28="loaded",B28="empty"),INDEX(V31DailyForecastRows[loaded_at_utc],1),""),IF(B2="Historical Replay",IF(OR(B29="loaded",B29="empty"),INDEX(V31HistoricalRows[loaded_at_utc],1),""),""))'
    $Sheet.Range('B34').Formula2 = '=IF(B28="loaded",INDEX(V31DailyForecastRows[game_date],1),"")'
    $Sheet.Range('B48').Formula2 = '=IF(B2="Current Forecast",B34,IF(ISNUMBER(''Game Inputs''!B5),''Game Inputs''!B5,""))'
    $Sheet.Range('B49').Formula2 = '=IF(AND(B2="Current Forecast",B28="loaded"),IF(INDEX(V31DailyForecastRows[source_observed_at_utc],1)="","",INDEX(V31DailyForecastRows[source_observed_at_utc],1)),"")'
    $dailyState = Get-LoadStatus 'B28' 'V31DailyForecastRows'
    $replayState = Get-LoadStatus 'B29' 'V31HistoricalRows'
    $Sheet.Range('B35').Formula2 = '=IF(B2="Current Forecast",IF(B28<>"loaded",{0},SWITCH(B32,"ready","Ready","no_upcoming","No upcoming games","error","Source update failed: "&INDEX(V31DailyForecastRows[message],1),"Source unavailable")),IF(B2="Historical Replay",{1},IF(B2="Local CSV",IF(B26,"Loaded","Refresh the selected local CSV"),"")))' -f $dailyState,$replayState
    $Sheet.Range('B36').Formula2 = '=IF(AND(B2="Current Forecast",B4>0),INDEX(V31DailyForecastRows[tipoff_local],B4),"")'
    $Sheet.Range('B37').Formula2 = '=IF(AND(B2="Current Forecast",B4>0),INDEX(V31DailyForecastRows[valid_pregame],B4),FALSE)'
    $fields = @('p_selected_home', 'p_selected_away', 'projected_margin', 'projected_total', 'projected_home_points', 'projected_away_points')
    $metricChecks = foreach ($table in @('V31DailyForecastRows','V31HistoricalRows')) {
        $refs = ($fields | ForEach-Object { 'INDEX({0}[{1}],B4)' -f $table,$_ }) -join ','
        'COUNT({0})=6' -f $refs
    }
    $Sheet.Range('B38').Formula2 = '=IF(B4=0,FALSE,IF(B2="Current Forecast",{0},IF(B2="Historical Replay",{1},FALSE)))' -f $metricChecks[0],$metricChecks[1]

    $daily = 'V31DailyForecastRows'
    $replay = 'V31HistoricalRows'
    $dailyMatch = '({0}[game_date]=B48)*EXACT({0}[matchup],''Game Inputs''!$B$9)*({0}[row_type]="forecast")' -f $daily
    $replayMatch = '({0}[game_date]=''Game Inputs''!$B$5)*EXACT({0}[matchup],''Game Inputs''!$B$9)' -f $replay
    $cell = $Sheet.Range('B3')
    $cell.Formula2 = '=IF(B27,B31,IF(B31>1,B31,{0}))' -f $cell.Formula2.Substring(1)
    $cell = $Sheet.Range('B4')
    $cell.Formula2 = '=IF(B27,IF(B3<>1,0,IFERROR(IF(B2="Current Forecast",XMATCH(1,{0},0),XMATCH(1,{1},0)),0)),{2})' -f $dailyMatch,$replayMatch,$cell.Formula2.Substring(1)

    $cell = $Sheet.Range('B9')
    $cell.Formula2 = '=IF(B27,IF(B2="Current Forecast",AND(B4>0,B38,B32="ready",B37,ISNUMBER(B36),NOW()<B36),AND(B4>0,B38,ISNUMBER(B6),B6<=''Game Inputs''!B5)),{0})' -f $cell.Formula2.Substring(1)
    $dailyUnavailable = 'OR(B28<>"loaded",B32<>"ready")'
    $replayUnavailable = 'B29<>"loaded"'
    $storedStatus = 'IF(IF(B2="Current Forecast",{0},{1}),"Unavailable: "&B35,IF(B3>1,"Unavailable: duplicate matchups",IF(B4=0,"Choose a matchup for this date",IF(NOT(B9),IF(AND(B2="Current Forecast",ISNUMBER(B36),NOW()>=B36),"Unavailable: tipoff reached","Unavailable: invalid or incomplete stored forecast"),IF(B7>0,"Forecast available with imputed inputs","Forecast available")))))' -f $dailyUnavailable,$replayUnavailable
    $cell = $Sheet.Range('B8')
    $cell.Formula2 = '=IF(B27,{0},IF(B31>1,"Unavailable: duplicate matchups",IF(AND(B31=0,B26),"Choose a matchup for this date",{1})))' -f $storedStatus,$cell.Formula2.Substring(1)

    $storedFields = [ordered]@{
        B5 = @('fixture_id','game_id'); B6 = @('feature_cutoff_utc','information_cutoff')
        B10 = @('elo_diff','elo_diff'); B11 = @('form_margin_diff','form_margin_diff')
        B12 = @('rest_diff','rest_diff'); B13 = @('prior_scoring_total','prior_scoring_total')
        B17 = @('projected_margin','projected_margin'); B18 = @('projected_total','projected_total')
        B19 = @('p_selected_home','p_selected_home'); B20 = @('p_selected_away','p_selected_away')
        B21 = @('projected_home_points','projected_home_points'); B22 = @('projected_away_points','projected_away_points')
        B24 = @('','observed_home_points'); B25 = @('','observed_away_points')
        B40 = @('tipoff_utc',''); B41 = @('generated_at_utc',''); B42 = @('source_observed_at_utc','')
        B43 = @('model_version','model_version'); B44 = @('forecast_id',''); B45 = @('','validation_role')
        B46 = @('','train_through_season'); B47 = @('','model_parameters_sha256')
    }
    $numbers = @('B10','B11','B12','B13','B17','B18','B19','B20','B21','B22','B24','B25','B46')
    $projections = @('B17','B18','B19','B20','B21','B22')
    foreach ($address in $storedFields.Keys) {
        $dailyColumn,$replayColumn = $storedFields[$address]
        $dailyValue = if ($dailyColumn) { Get-RowValue $daily $dailyColumn -Number:($address -in $numbers) } else { '""' }
        $replayValue = if ($replayColumn) { Get-RowValue $replay $replayColumn -Number:($address -in $numbers -or $address -eq 'B6') } else { '""' }
        $cell = $Sheet.Range($address)
        $legacy = if ($cell.Formula2) { $cell.Formula2.Substring(1) } else { '""' }
        $gate = if ($address -in $projections) { 'NOT(B9)' } else { 'B4=0' }
        $cell.Formula2 = '=IF(B27,IF({0},"",IF(B2="Current Forecast",{1},{2})),{3})' -f $gate,$dailyValue,$replayValue,$legacy
    }
    $Sheet.Range('B43').Formula2 = '=IF(B27,IF(B4=0,"",IF(B2="Current Forecast",INDEX(V31DailyForecastRows[model_version],B4),INDEX(V31HistoricalRows[model_version],B4))),"v3 / "&Parameters!B4)'
}

function Write-Dashboard($Sheet) {
    $Sheet.Range('A2').Value2 = '  Set the date, source and matchup on Game Inputs'
    $Sheet.Range('B6').Formula2 = '=SWITCH(Calculation!B2,"Demo","Demo matchup","Current Forecast","Current forecast","Historical Replay","Stored historical replay","Local CSV","Local CSV replay","Embedded archive replay")'
    $Sheet.Range('C7').Formula2 = '=IF(Calculation!B30=0,"",''Game Inputs''!B7&" @ "&''Game Inputs''!B6)'
    $Sheet.Range('C8').Formula2 = '=IF(Calculation!B6="","",Calculation!B6)'
    $Sheet.Range('C8:E8').Merge()
    $Sheet.Range('A25:J25').WrapText = $true
    $Sheet.Range('A25:J25').RowHeight = 32
    $Sheet.Range('A25').Formula2 = '=IF(Calculation!B27,"  "&Calculation!B43&IF(Calculation!B45="",""," / "&Calculation!B45&" / trained through "&Calculation!B46&" / "&LEFT(Calculation!B47,16)),"  Model v3 / "&Parameters!B4&" / "&LEFT(Parameters!B5,16))'
    $Sheet.Range('B27').Value2 = 'Forecast generated (UTC)'
    $Sheet.Range('B28').Value2 = 'Scheduled tipoff (UTC)'
    foreach ($row in 27,28) { $Sheet.Range(('C{0}:J{0}' -f $row)).Merge() }
    $Sheet.Range('C27').Formula2 = '=Calculation!B41'
    $Sheet.Range('C28').Formula2 = '=Calculation!B40'
}

function Write-Quality($Sheet, [hashtable]$Source, [string]$Title, [string]$Description) {
    $table = $Source.Table
    $Sheet.Range('A:A').ColumnWidth = 28
    $Sheet.Range('B:B').ColumnWidth = 11
    $Sheet.Range('C:C').ColumnWidth = 28
    $Sheet.Range('D:O').ColumnWidth = 12
    $Sheet.Range('P:P').ColumnWidth = 25
    Set-Header $Sheet $Title ('  ' + $Description) 'P'
    $Sheet.Range('A4:P4').Merge()
    $Sheet.Range('A4:P4').Interior.Color = $blueTint
    $Sheet.Range('A4:P4').WrapText = $true
    $Sheet.Range('A4:P4').RowHeight = 32
    $state = Get-LoadState $table $Source.PathName
    $status = Get-LoadStatus 'stateCode' $table
    $Sheet.Range('A4').Formula2 = '=LET(stateCode,{0},"  "&{1}&IF(OR(stateCode="loaded",stateCode="empty"),"  /  Last successful refresh (UTC) "&INDEX({2}[loaded_at_utc],1),""))' -f $state,$status,$table
    Set-Labels $Sheet 'A6' @('Cohort','Season end','Model','Games','Covered games','Log loss','Brier','Accuracy',
        'ECE (10)','Margin MAE','Margin RMSE','Total MAE','Total RMSE','Mean home prob.','Home win rate','As of (UTC)') -Across
    Set-TableHeader $Sheet 'A6:P6'
    $columns = ($qualityColumns | ForEach-Object { 'IF({0}[{1}]="","",{0}[{1}])' -f $table,$_ }) -join ','
    $Sheet.Range('A7').Formula2 = '=IF({0}="loaded",FILTER(HSTACK({1}),{2}[cohort]<>"",""),"")' -f $state,$columns,$table
    $Sheet.Range('D7:E60').NumberFormat = '#,##0'
    $Sheet.Range('F7:G60').NumberFormat = '0.0000'
    $Sheet.Range('H7:I60').NumberFormat = '0.0%'
    $Sheet.Range('J7:M60').NumberFormat = '0.00'
    $Sheet.Range('N7:O60').NumberFormat = '0.0%'
    $Sheet.Range('A7:P60').RowHeight = 21
}

function Write-Guide($Guide, $Changelog) {
    $Guide.Range('A4').Value2 = '  Demo matchups'
    $Guide.Range('A5').Value2 = '  Choose Demo, set a date and select the matchup. The example predictors are fictional.'
    $Guide.Range('A10').Value2 = '  Current forecasts and replay'
    $Guide.Range('A11').Value2 = '  Run the updater, select Data > Refresh All, and choose a matchup from the current NBA league date.'
    $Guide.Range('A12').Value2 = '  Current Forecast uses the saved pregame forecast and its source timestamps. Recalculate or refresh before reading a forecast near tipoff.'
    $Guide.Range('A13').Value2 = '  Historical Replay shows each stored out-of-sample forecast with its model and training season. Local CSV and Archive replay retain the v3 scoring behavior.'
    $Guide.Range('A14').Value2 = '  History Quality measures stored historical folds. Live Quality measures forecasts retained in the live ledger and matched to outcomes.'
    $Guide.Range('A11:H14').RowHeight = 45
    $Guide.Range('A16:H16').Merge()
    $Guide.Range('A16').Value2 = '  Local queries: V31DailyForecasts, V31HistoricalReplay, V31HistoryQuality, V31LiveQuality.'
    $Guide.Range('A16:H16').RowHeight = 25
    Set-Band $Changelog 'A9:H9' 'v3.1'
    $Changelog.Range('A10:H10').Merge()
    $Changelog.Range('A10:H10').WrapText = $true
    $Changelog.Range('A10:H10').RowHeight = 34
    $Changelog.Range('A10').Value2 = '  Added the date-filtered matchup list, current pregame forecasts, stored historical replay and separate history and live quality views.'
}

$output = Get-FullPath $OutputPath
$template = Get-FullPath $TemplatePath
if ([IO.Path]::GetExtension($output) -ine '.xlsx' -or [IO.File]::Exists($output)) {
    throw 'OutputPath must be a new .xlsx file.'
}
if (![IO.File]::Exists($template) -or [IO.Path]::GetExtension($template) -ine '.xlsx') {
    throw 'TemplatePath must be the clean published v3 workbook.'
}

$sources = @(
    @{Query='V31DailyForecasts'; Table='V31DailyForecastRows'; Anchor='A1'; Row=27; Label='Daily forecasts CSV';
        PathName='V31DailyForecastPath'; Input=$DailyCsvPath; Columns=$dailyColumns},
    @{Query='V31HistoricalReplay'; Table='V31HistoricalRows'; Anchor='AN1'; Row=28; Label='Historical replay CSV';
        PathName='V31HistoricalReplayPath'; Input=$ReplayCsvPath; Columns=$replayColumns},
    @{Query='V31HistoryQuality'; Table='V31HistoryQualityRows'; Anchor='CA1'; Row=29; Label='History quality CSV';
        PathName='V31HistoryQualityPath'; Input=$HistoryQualityCsvPath; Columns=$qualityColumns},
    @{Query='V31LiveQuality'; Table='V31LiveQualityRows'; Anchor='DZ1'; Row=30; Label='Live quality CSV';
        PathName='V31LiveQualityPath'; Input=$LiveQualityCsvPath; Columns=$qualityColumns}
)
$configured = @($sources | Where-Object { ![string]::IsNullOrWhiteSpace($_.Input) })
if ($configured.Count) { Assert-PrivateOutput $output (Split-Path -Parent $PSScriptRoot) }
foreach ($source in $configured) {
    $source.Input = Get-FullPath $source.Input
    if ($source.Input -notmatch '^[A-Za-z]:[\\/]' -or ![IO.File]::Exists($source.Input) -or
        [IO.Path]::GetExtension($source.Input) -ine '.csv') { throw ('Expected an existing local CSV for ' + $source.Query + '.') }
}
$dateSerial = if ($GameDate) { [datetime]::ParseExact($GameDate, 'yyyy-MM-dd', $culture).ToOADate() } else { $null }
$initialMode = if ($DailyCsvPath) { 'Current Forecast' } elseif ($ReplayCsvPath) { 'Historical Replay' } else { 'Demo' }
if (Get-Process -Name EXCEL -ErrorAction SilentlyContinue) { throw 'Close existing desktop Excel processes before building.' }
Initialize-ExcelProcessLookup
$templateHash = (Get-FileHash -LiteralPath $template -Algorithm SHA256).Hash
$stageFolder = Join-Path (Split-Path -Parent $output) ('.excel-v31-' + [guid]::NewGuid().ToString('N'))
$stage = Join-Path $stageFolder ([IO.Path]::GetFileName($output))
$null = [IO.Directory]::CreateDirectory($stageFolder)
$excel = $book = $guard = $priorUserName = $excelProcess = $failure = $cleanupError = $null
$inputs = $data = $dailySheet = $historySheet = $liveSheet = $rawSheet = $calc = $dashboard = $tables = $table = $view = $sheet = $null
$ownsExcel = $false
$sessionLabel = 'build_excel_v31.ps1 ' + [IO.Path]::GetFileName($output)
try {
    [IO.File]::Copy($template, $stage)
    if (Get-Process -Name EXCEL -ErrorAction SilentlyContinue) { throw 'Excel started before the build could acquire its isolated session.' }
    $startedAt = [datetime]::UtcNow
    $excel = New-Object -ComObject Excel.Application
    $excelProcess = Get-ExcelProcess $excel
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
    $priorUserName = $excel.UserName
    $excel.UserName = 'NBA Win Estimator'
    $guard = $excel.Workbooks.Add(-4167)
    $excel.Calculation = -4135
    $book = $excel.Workbooks.Open($stage, 0, $false)
    $guard.Close($false)
    $guard = $null
    if ($book.ReadOnly -or $book.Queries.Count -ne 1 -or $book.Worksheets.Count -ne 8) {
        throw 'Use the clean published v3 workbook as the template.'
    }
    $book.RemovePersonalInformation = $true
    $inputs = $book.Worksheets.Item('Game Inputs')
    $data = $book.Worksheets.Item('Data')
    if ($inputs.Range('B8').Value2 -cne 'Synthetic' -or $inputs.Range('B12').Value2 -or
        $data.ListObjects.Item('V3CsvRows').Range.Cells.Item(2,1).Value2 -or
        $data.ListObjects.Item('V3ReplayRows').Range.Cells.Item(2,1).Value2) {
        throw 'Use an unloaded public v3 workbook as the template.'
    }
    $book.Connections.Item(1).RefreshWithRefreshAll = $false
    $dailySheet = $book.Worksheets.Add($book.Worksheets.Item('Parameters'))
    $dailySheet.Name = 'Daily Forecasts'
    $historySheet = $book.Worksheets.Add($book.Worksheets.Item('Parameters'))
    $historySheet.Name = 'History Quality'
    $liveSheet = $book.Worksheets.Add($book.Worksheets.Item('Parameters'))
    $liveSheet.Name = 'Live Quality'
    $rawSheet = $book.Worksheets.Add($book.Worksheets.Item('Teams'))
    $rawSheet.Name = 'Forecast Sources'
    $calc = $book.Worksheets.Item('Calculation')
    $dashboard = $book.Worksheets.Item('Dashboard')
    Write-Inputs $book $inputs ($book.Worksheets.Item('Teams')) $sources
    $tables = @{}
    foreach ($source in $sources) {
        $tables[$source.Query] = Add-LocalQuery $book $rawSheet $source
    }
    Write-Calculation $calc
    Write-DailyList $dailySheet
    Write-Dashboard $dashboard
    Write-Quality $historySheet $sources[2] 'History Quality' 'Stored out-of-sample forecasts by validation cohort and season'
    Write-Quality $liveSheet $sources[3] 'Live Quality' 'Recorded pregame forecasts matched to final results'
    Write-Guide ($book.Worksheets.Item('Guide')) ($book.Worksheets.Item('Changelog'))
    foreach ($source in $configured) {
        $inputs.Range(('B' + $source.Row)).Value2 = $source.Input
        $table = $tables[$source.Query]
        $state = $table.ListColumns.Item('load_state').DataBodyRange.Cells.Item(1,1).Value2
        if ($state -eq 'load_error') {
            $message = $table.ListColumns.Item('load_message').DataBodyRange.Cells.Item(1,1).Value2
            throw ('Could not load {0}: {1}' -f $source.Query,$message)
        }
    }

    $inputs.Range('B8').Value2 = $initialMode
    if ($null -eq $dateSerial -and $initialMode -eq 'Current Forecast') {
        $dateSerial = $tables['V31DailyForecasts'].ListColumns.Item('game_date').DataBodyRange.Cells.Item(1,1).Value2
    } elseif ($null -eq $dateSerial -and $initialMode -eq 'Historical Replay') {
        $dateSerial = $excel.WorksheetFunction.Max($tables['V31HistoricalReplay'].ListColumns.Item('game_date').DataBodyRange)
    }
    if ($dateSerial -gt 0) { $inputs.Range('B5').Value2 = [double]$dateSerial }
    $excel.Calculation = -4105
    $null = $excel.CalculateFullRebuild()
    $view = $dailySheet.Range('A7').SpillingToRange
    $selected = ''
    if ($null -ne $view -and $view.Columns.Count -eq 9) {
        for ($row = 1; $row -le $view.Rows.Count; $row++) {
            if (!$FixtureId -or $view.Cells.Item($row,5).Value2 -ceq $FixtureId) {
                $selected = $view.Cells.Item($row,1).Value2
                break
            }
        }
    }
    if ($FixtureId -and !$selected) { throw 'FixtureId is absent from the selected date and source.' }
    $inputs.Range('B9').Value2 = [string]$selected
    $null = $excel.CalculateFullRebuild()
    if (!$configured.Count -and !$GameDate -and $calc.Range('B9').Value2 -ne $true) {
        throw 'The demo matchup did not produce an available forecast.'
    }
    foreach ($sheet in @($dailySheet,$historySheet,$liveSheet)) {
        $sheet.Activate()
        $excel.ActiveWindow.DisplayGridlines = $false
        $excel.ActiveWindow.SplitRow = 6
        $excel.ActiveWindow.FreezePanes = $true
        $sheet.Range('A1').Select()
    }
    $rawSheet.Visible = 0
    $dashboard.Activate()
    $dashboard.Range('A1').Select()
    $book.Save()
    $book.Close($false)
    $book = $null
    if ((Get-FileHash -LiteralPath $template -Algorithm SHA256).Hash -cne $templateHash) {
        throw 'The v3 template changed during the build.'
    }
    [IO.File]::Move($stage, $output)
    [pscustomobject]@{Path=$output; Mode=$initialMode; SelectedMatchup=$selected; Queries=5; PrivateSources=$configured.Count}
}
catch {
    $failure = $_
    throw ('Excel build failed at line {0}. {1}' -f $_.InvocationInfo.ScriptLineNumber, $_.Exception.Message)
}
finally {
    # Release the sheets and tables before the workbooks close (see excel_session.ps1); each step runs even if one fails.
    $inputs = $data = $dailySheet = $historySheet = $liveSheet = $rawSheet = $calc = $dashboard = $tables = $table = $view = $sheet = $null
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
