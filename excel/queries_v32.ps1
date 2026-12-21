[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseApprovedVerbs', '', Scope='Function',
    Target='Refresh-V32Workbook', Justification='Public name used by the builders, sync scripts and tests; kept stable.')]
param()

$v32Views = @(
    @{
        Name='V32Journal'; Sheet='Forecast Journal'; Anchor='A5'; File='forecast_journal.csv'; Columns=@(
            'game_date|Date|date','home_team_id|Home','away_team_id|Away',
            'p_selected_home|Home Win Probability|number','p_selected_away|Away Win Probability|number',
            'projected_home_points|Predicted Home Score|number','projected_away_points|Predicted Away Score|number',
            'actual_home_score|Actual Home Score|integer','actual_away_score|Actual Away Score|integer',
            'predicted_winner|Predicted Winner','actual_winner|Actual Winner','correct_prediction|Correct Prediction|integer',
            'projected_margin|Predicted Margin|number','actual_margin|Actual Margin|integer',
            'margin_absolute_error|Margin Absolute Error|number','total_absolute_error|Total Absolute Error|number',
            'brier_score|Brier Score|number','log_loss|Log Loss|number','home_elo|Elo Home|number',
            'away_elo|Elo Away|number','model_version|Model Version','generated_at_utc|Forecast Timestamp',
            'result_status|Result Status','result_source|Result Source','projected_total|Predicted Total|number',
            'forecast_role|Forecast Role','selected_for_metrics|Used in Monitor|integer','fixture_id|Fixture ID',
            'forecast_id|Forecast ID','tipoff_utc|Tipoff UTC','source_observed_at_utc|Source Observed UTC',
            'source_snapshot_sha256|Source SHA-256','feature_cutoff_utc|Feature Cutoff UTC',
            'model_parameters_sha256|Parameters SHA-256','p_elo|Elo Win Probability|number',
            'p_home_rate|Home Rate Probability|number','p_logistic_elo|Logistic Elo Probability|number',
            'p_logistic_full|Logistic Full Probability|number','p_margin_normal|Margin Normal Probability|number',
            'feature_origin|Feature Origin','pregame_features|Pregame Features','raw_predictors|Raw Predictors',
            'imputed_predictors|Imputed Predictors','missing_predictors|Missing Predictors',
            'actual_total|Actual Total|integer','result_id|Result ID'
        )
    },
    @{
        Name='V32EloDaily'; Sheet='V32 Sources'; Anchor='A1'; File='elo_daily.csv'; Columns=@(
            'game_date|Date|date','team_id|Team','season_end_year|Season|integer',
            'elo_before|Elo Before|number','elo_after|Elo After|number','elo_change|Elo Change|number',
            'games_on_date|Games Today|integer','games_played_before|Games Before|integer',
            'games_played_after|Games After|integer','win_pct_last_5_after|Last 5 Win Rate|number',
            'points_for_last_5_after|Last 5 Points For|number','points_against_last_5_after|Last 5 Points Against|number',
            'point_margin_last_5_after|Last 5 Margin|number','season_reset_change|Season Reset Change|number',
            'as_of_utc|Data Updated UTC','data_sha256|Data SHA-256','source_version|Source Version',
            'elo_config_sha256|Elo Config SHA-256'
        )
    },
    @{
        Name='V32EloGames'; Sheet='V32 Sources'; Anchor='T1'; File='elo_games.csv'; Columns=@(
            'fixture_id|Fixture ID','game_date|Date|date','season_end_year|Season|integer','home_team_id|Home',
            'away_team_id|Away','elo_home_before|Home Elo Before|number','elo_away_before|Away Elo Before|number',
            'elo_home_after_day|Home Elo After Day|number','elo_away_after_day|Away Elo After Day|number',
            'elo_home_change|Home Elo Change|number','elo_away_change|Away Elo Change|number',
            'p_elo|Home Elo Probability|number','result_source|Result Source','result_id|Result ID',
            'snapshot_sha256|Source SHA-256','as_of_utc|Data Updated UTC','data_sha256|Data SHA-256',
            'source_version|Source Version','elo_config_sha256|Elo Config SHA-256'
        )
    },
    @{
        Name='V32Learning'; Sheet='Learning Monitor'; Anchor='A6'; File='learning_monitor.csv'; Columns=@(
            'model_version|Model Version','window|Window','issued_forecasts|Issued Forecasts|integer',
            'forecast_fixtures|Forecast Fixtures|integer','settled_forecasts|Settled Forecasts|integer',
            'eligible_finals|Eligible Finals|integer','coverage|Coverage|number','accuracy|Accuracy|number',
            'brier|Brier Score|number','log_loss|Log Loss|number','roc_auc|ROC AUC|number','ece_10|ECE|number',
            'margin_mae|Margin MAE|number','margin_rmse|Margin RMSE|number','total_mae|Total MAE|number',
            'total_rmse|Total RMSE|number','margin_bias|Margin Bias|number','total_bias|Total Bias|number',
            'feature_completeness|Feature Completeness|number','as_of_utc|As of UTC'
        )
    },
    @{
        Name='V32Calibration'; Sheet='Learning Monitor'; Anchor='V6'; File='learning_calibration.csv'; Columns=@(
            'model_version|Model Version','window|Window','bin_low|Bin Low|number','bin_high|Bin High|number',
            'count|Games|integer','mean_prediction|Mean Prediction|number','observed_rate|Observed Rate|number',
            'as_of_utc|As of UTC'
        )
    },
    @{
        Name='V32Comparison'; Sheet='Learning Monitor'; Anchor='AE6'; File='learning_comparison.csv'; Columns=@(
            'champion_version|Champion','challenger_version|Challenger','model_version|Model Version',
            'paired_games|Paired Games|integer','first_game_date|First Date|date','last_game_date|Last Date|date',
            'log_loss|Log Loss|number','brier|Brier Score|number','accuracy|Accuracy|number','roc_auc|ROC AUC|number',
            'ece_10|ECE|number','margin_mae|Margin MAE|number','margin_rmse|Margin RMSE|number',
            'total_mae|Total MAE|number','total_rmse|Total RMSE|number','margin_bias|Margin Bias|number',
            'total_bias|Total Bias|number','as_of_utc|As of UTC'
        )
    },
    @{
        Name='V32Registry'; Sheet='Model Registry'; Anchor='A5'; File='model_registry.csv'; Columns=@(
            'model_version|Model ID','status|Status','is_active|Active|integer','trained_at_utc|Trained UTC',
            'training_start|Training Start|date','training_end|Training End|date','training_cutoff|Cutoff|date',
            'start_season|Start Season|integer','end_season|End Season|integer','observations|Training Games|integer',
            'features|Features','elo_variant|Elo','validation_log_loss|Validation Log Loss|number',
            'validation_brier|Validation Brier|number','parameters_sha256|Parameters SHA-256','reason|Reason'
        )
    },
    @{
        Name='V32ControlStatus'; Sheet='V32 Sources'; Anchor='AN1'; File='control_status.csv'; Columns=@('item|Item','value|Value')
    },
    @{
        Name='V32OperationLog'; Sheet='Control Panel'; Anchor='A33'; File='operation_log.csv'; Columns=@(
            'completed_at_utc|Completed UTC','operation|Operation','status|Status','message|Message',
            'api_attempts|API Requests|integer','cache_hits|Cache Hits|integer','rate_limited|HTTP 429|integer',
            'elapsed_seconds|Seconds|number'
        )
    },
    @{
        Name='V32Conflicts'; Sheet='Control Panel'; Anchor='J33'; File='result_conflicts.csv'; Columns=@(
            'conflict_id|Conflict ID','fixture_id|Fixture ID','game_date|NBA Date|date','home_team_id|Home',
            'away_team_id|Away','api_home_score|API Home|integer','api_away_score|API Away|integer',
            'manual_home_score|Manual Home|integer','manual_away_score|Manual Away|integer'
        )
    }
)

$v31Views = @(
    @{Name='V31DailyForecasts';Table='V31DailyForecastRows';Row=27;File='daily_forecasts.csv'},
    @{Name='V31HistoricalReplay';Table='V31HistoricalRows';Row=28},
    @{Name='V31HistoryQuality';Table='V31HistoryQualityRows';Row=29},
    @{Name='V31LiveQuality';Table='V31LiveQualityRows';Row=30;File='live_quality.csv'}
)

function Get-V32Query($View, [string]$SourcePath) {
    $sources = @()
    $types = @()
    $renames = @()
    foreach ($definition in $View.Columns) {
        $name, $label, $kind = $definition -split '\|'
        $sources += '"' + $name + '"'
        $type = switch ($kind) {
            'date' { 'type date' }
            'datetime' { 'type datetime' }
            'integer' { 'Int64.Type' }
            'number' { 'type number' }
            default { 'type text' }
        }
        $renames += '{"' + $name + '", "' + $label + '"}'
        $types += '{"' + $name + '", ' + $type + '}'
    }
    $journalCompatibility = if ($View.Name -eq 'V32Journal') {
        'if Table.HasColumns(Headed, "projected_total") then Headed else Table.AddColumn(Headed, "projected_total", each null)'
    } else { 'Headed' }
    $template = @'
let
    Path = "__PATH__",
    SourceNames = {__NAMES__},
    Types = {__TYPES__},
    Empty = #table(SourceNames, {List.Repeat({null}, List.Count(SourceNames))}),
    Raw = if Path = "" then Empty else
        let
            Csv = Csv.Document(File.Contents(Path), [Delimiter=",", Encoding=65001, QuoteStyle=QuoteStyle.Csv]),
            Headed = Table.PromoteHeaders(Csv, [PromoteAllScalars=true]),
            Compatible = __COMPATIBLE__,
            Selected = Table.SelectColumns(Compatible, SourceNames)
        in Selected,
    BlankAsNull = Table.ReplaceValue(Raw, "", null, Replacer.ReplaceValue, SourceNames),
    Typed = Table.TransformColumnTypes(BlankAsNull, Types, "en-US"),
    Rows = if Table.IsEmpty(Typed) then Empty else if Table.IsEmpty(Table.SelectRowsWithErrors(Typed))
        then Typed else error "The journal export contains invalid field values.",
    Result = Table.RenameColumns(Rows, {__RENAME__})
in
    Result
'@
    return $template.Replace('__PATH__', (Get-V32Literal $SourcePath)).
        Replace('__NAMES__', ($sources -join ', ')).
        Replace('__TYPES__', ($types -join ', ')).Replace('__COMPATIBLE__', $journalCompatibility).
        Replace('__RENAME__', ($renames -join ', '))
}

function Get-V32SourcePath([string]$ExportsPath, [string]$File) {
    if (!$ExportsPath) { return '' }
    $path = Get-V32Path (Join-Path $ExportsPath $File)
    if ($path -notmatch '^[A-Za-z]:[\\/]' -or ![IO.File]::Exists($path)) {
        throw ('Expected an existing local export for ' + $File + '.')
    }
    return $path
}

function Add-V32Query($Book, $View, [string]$ExportsPath, [string]$Formula = '') {
    $name = $View.Name
    if (!$Formula) { $Formula = Get-V32Query $View (Get-V32SourcePath $ExportsPath $View.File) }
    $null = $Book.Queries.Add($name, $Formula, ('Loads the local ' + $View.File + ' export.'))
    $connection = 'OLEDB;Provider=Microsoft.Mashup.OleDb.1;Data Source=$Workbook$;Location=' +
        $name + ';Extended Properties=""'
    $sheet = $Book.Worksheets.Item($View.Sheet)
    $table = $sheet.ListObjects.Add(0, $connection, [Type]::Missing, 1, $sheet.Range($View.Anchor))
    $query = $table.QueryTable
    $query.CommandType = 2
    $query.CommandText = 'SELECT * FROM [' + $name + ']'
    $query.RefreshOnFileOpen = $false
    $query.BackgroundQuery = $false
    $query.WorkbookConnection.RefreshWithRefreshAll = $true
    # Strip external data formatting and prefer the workbook's widths on subsequent refreshes.
    $query.AdjustColumnWidth = $false
    $query.PreserveFormatting = $true
    Invoke-V32Refresh $table $name
    $extra = if ($View.ContainsKey('DerivedColumns')) { $View.DerivedColumns } else { 0 }
    if ($table.ListColumns.Count -ne ($View.Columns.Count + $extra)) { throw ('Unexpected query schema for ' + $name + '.') }
    $table.Name = $name
    $table.TableStyle = 'TableStyleMedium2'
}

function Invoke-V32Refresh($Table, [string]$Name) {
    $loader = $Table.QueryTable
    $connection = $loader.Connection -join ''
    $command = $loader.CommandText -join ''
    if (!$connection.Contains('Microsoft.Mashup.OleDb.1') -or !$connection.Contains('Data Source=$Workbook$') -or
        !$connection.Contains('Location=' + $Name + ';') -or $command -cne ('SELECT * FROM [' + $Name + ']')) {
        throw ('Unexpected connection definition for ' + $Name + '.')
    }
    try {
        if (!$loader.Refresh($false)) { throw 'Excel did not refresh the table.' }
    }
    catch {
        throw ('Unable to load {0}. {1}' -f $Name, $_.Exception.Message)
    }
}

function Get-V32FormulaHash([string]$Formula) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        return [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes(
            ($Formula -replace '\r?\n', "`n")))).Replace('-', '')
    } finally { $sha.Dispose() }
}

function Set-V31QueryPaths($Book, [string]$ExportsPath, [string]$Replay, [string]$Quality) {
    $inputs = $Book.Worksheets.Item('Game Inputs')
    $data = $Book.Worksheets.Item('Forecast Sources')
    $hashes = $Book.Worksheets.Item('V32 Sources')
    foreach ($source in $v31Views) {
        $path = switch ($source.Name) {
            'V31HistoricalReplay' { $Replay }
            'V31HistoryQuality' { $Quality }
            default { Get-V32SourcePath $ExportsPath $source.File }
        }
        $query = $Book.Queries.Item($source.Name)
        $marker = 'EnteredPath = "",'
        if (!$query.Formula.Contains($marker) -or $inputs.Range(('B' + $source.Row)).Value2) {
            throw 'The v3.1 template must have blank CSV paths.'
        }
        if ($path) {
            $query.Formula = $query.Formula.Replace($marker, ('EnteredPath = "' + (Get-V32Literal $path) + '",'))
            $inputs.Range(('B' + $source.Row)).Value2 = $path
            $table = $data.ListObjects.Item($source.Table)
            Invoke-V32Refresh $table $source.Name
            Assert-V31Load $table $source.Name
        }
        $hashes.Range(('AQ' + $source.Row)).Value2 = Get-V32FormulaHash $query.Formula
    }
}

function Assert-V31Load($Table, [string]$Name) {
    $state = $Table.ListColumns.Item('load_state').DataBodyRange.Cells.Item(1,1).Value2
    if ($state -ne 'loaded' -and $state -ne 'empty') {
        $message = $Table.ListColumns.Item('load_message').DataBodyRange.Cells.Item(1,1).Value2
        throw ('Unable to load {0}. {1}' -f $Name, $message)
    }
}

function Refresh-V32Workbook($Book, [string]$ExportsPath) {
    $sheetNames = @($Book.Worksheets | ForEach-Object { $_.Name })
    foreach ($view in $v32Views) {
        $path = Get-V32SourcePath $ExportsPath $view.File
        $expected = Get-V32Query $view $path
        if ((Get-V32FormulaHash $Book.Queries.Item($view.Name).Formula) -cne (Get-V32FormulaHash $expected)) {
            throw ('The saved Power Query formula has changed for ' + $view.Name + '.')
        }
        $sheetName = if ($view.Name -eq 'V32Journal' -and 'Forecast Journal Detail' -in $sheetNames) {
            'Forecast Journal Detail'
        } else { $view.Sheet }
        Invoke-V32Refresh ($Book.Worksheets.Item($sheetName).ListObjects.Item($view.Name)) $view.Name
    }
    $data = $Book.Worksheets.Item('Forecast Sources')
    $hashes = $Book.Worksheets.Item('V32 Sources')
    foreach ($view in $v31Views | Where-Object { $_.ContainsKey('File') }) {
        $path = Get-V32SourcePath $ExportsPath $view.File
        $formula = $Book.Queries.Item($view.Name).Formula
        $expected = [string]$hashes.Range(('AQ' + $view.Row)).Value2
        if (!$formula.Contains(('EnteredPath = "' + (Get-V32Literal $path) + '",')) -or
            (Get-V32FormulaHash $formula) -cne $expected) {
            throw ('The saved Power Query formula has changed for ' + $view.Name + '.')
        }
        $table = $data.ListObjects.Item($view.Table)
        Invoke-V32Refresh $table $view.Name
        Assert-V31Load $table $view.Name
    }
}

function Select-V32CurrentFixture($Book, $Excel) {
    $inputs = $Book.Worksheets.Item('Game Inputs')
    if ($inputs.Range('B8').Value2 -cne 'Current Forecast') { return }
    $Excel.Calculate()
    $cell = $Book.Worksheets.Item('Daily Forecasts').Range('A7')
    $daily = $null
    if ($cell.HasSpill -eq $true) { $daily = $cell.SpillingToRange }
    $previous = [string]$inputs.Range('B9').Value2
    $first = ''
    if ($null -ne $daily -and $daily.Columns.Count -eq 9) {
        for ($index = 1; $index -le $daily.Rows.Count; $index++) {
            $label = [string]$daily.Cells.Item($index,1).Value2
            if ($index -eq 1) { $first = $label }
            if ($label -ceq $previous) { return }
        }
    }
    $inputs.Range('B9').Value2 = $first
}
