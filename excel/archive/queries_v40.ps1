[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseApprovedVerbs', '', Scope='Function',
    Target='Refresh-V40Workbook', Justification='Public name used by the builders, sync scripts and tests; kept stable.')]
[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseDeclaredVarsMoreThanAssignments', 'v40DailyDetails',
    Justification='Read by views_v40.ps1, which is dot-sourced after this file.')]
param()

$slateColumns = @(
    'row_type|Row type','game_date|NBA date|date','fixture_id|Fixture ID','matchup|Matchup',
    'home_team_id|Home','away_team_id|Away','tipoff_utc|Tipoff UTC','variant|Variant','state|Status',
    'message|Details','model_version|Model version','generated_at_utc|Issued UTC',
    'source_observed_at_utc|Schedule read UTC','advanced_through_nba_date|Box scores through|date',
    'advanced_observed_at_utc|Box scores read UTC','strategy|Strategy','margin_weight|Margin weight|number',
    'total_weight|Total weight|number','p_selected_home|Home win|number','p_selected_away|Away win|number',
    'projected_home_points|Home points|number','projected_away_points|Away points|number',
    'projected_margin|Home margin|number','projected_total|Total points|number','forecast_id|Forecast ID'
)
$v40Targets = [ordered]@{ home_points='Home'; away_points='Away'; margin='Margin'; total='Total' }
foreach ($target in $v40Targets.Keys) {
    foreach ($level in @(80,95)) {
        foreach ($bound in @('low','high')) {
            $slateColumns += '{0}_{1}_{2}|{3} {1}% {2}|number' -f $target,$level,$bound,$v40Targets[$target]
        }
    }
}
$comparisonColumns = @(
    'cohort|Cohort','variant|Variant','season_end_year|Season end|integer','phase|Phase',
    'games|Common games|integer','eligible_games|Eligible games|integer','common_coverage|Common coverage|number',
    'mean_score_mae|Mean team MAE|number','mae_home_points|Home MAE|number','mae_away_points|Away MAE|number',
    'mae_margin|Margin MAE|number','mae_total|Total MAE|number','log_loss|Log loss|number','brier_score|Brier|number',
    'accuracy|Accuracy|number','roc_auc|ROC AUC|number','ece|ECE|number','mean_score_rmse|Mean team RMSE|number',
    'rmse_home_points|Home RMSE|number','rmse_away_points|Away RMSE|number','rmse_margin|Margin RMSE|number',
    'rmse_total|Total RMSE|number','bias_home_points|Home bias|number','bias_away_points|Away bias|number',
    'bias_margin|Margin bias|number','bias_total|Total bias|number','available_games|Model games|integer',
    'coverage|Model coverage|number','model_version|Model version'
)
foreach ($level in @(80,95)) {
    foreach ($target in $v40Targets.Keys) {
        $comparisonColumns += 'coverage_{0}_{1}|{2} {1}% coverage|number' -f $target,$level,$v40Targets[$target]
    }
}
$v40Views = @(
    @{Name='V40Slate'; Sheet='V40 Sources'; Anchor='A1'; File='ensemble_forecasts.csv'; Columns=$slateColumns; DerivedColumns=1},
    @{Name='V40Comparison'; Sheet='Model Comparison'; Anchor='A6'; File='ensemble_comparison.csv'; Columns=$comparisonColumns}
)

$v40DailyModels = @('Champion','M1','M2','M3','M4')
$v40DailyDetails = @('Champion','M1 Ridge','M2 Opponent','M3 Possession','M4 Boosting','Ensemble')
$v40DailyMetrics = [ordered]@{
    home='Home|number'; away='Away|number'; margin='Margin|number'; total='Total|number'
    home_win='Home win|number'; version='Version'
}
$dailyEnsembleColumns = @('row_type|Row type','game_date|NBA Eastern date|date',
    'tipoff_pl|Tipoff Poland|datetime','away_team_id|Away','home_team_id|Home','state|Status')
foreach ($model in (@('Ensemble') + $v40DailyModels)) {
    foreach ($metric in $v40DailyMetrics.Keys) {
        $dailyEnsembleColumns += '{0}_{1}|{2} {3}' -f $model.ToLowerInvariant(),$metric,$model,$v40DailyMetrics[$metric]
    }
}
$dailyEnsembleColumns += @('box_scores_through|Box scores through|date','box_scores_read_pl|Box scores read Poland|datetime',
    'schedule_read_pl|Schedule read Poland|datetime','issued_pl|Issued Poland|datetime','fusion|Fusion method',
    'margin_weights|Margin weights','total_weights|Total weights','fixture_id|Fixture ID','message|Details')
$journalSummaryColumns = @('Date','Away','Home','Predicted Home Score','Predicted Away Score','Home Win Probability',
    'Actual Home Score','Actual Away Score','Result Status','Correct Prediction','Margin Absolute Error',
    'Total Absolute Error','Model Version','Forecast Timestamp','Fixture ID','Forecast ID')
$v40DailyViews = @(
    @{Name='V40DailyEnsemble'; Sheet='V40 Sources'; Anchor='AT1'; File='daily_ensemble_forecasts.csv';
      Columns=$dailyEnsembleColumns; DerivedColumns=11},
    @{Name='V40JournalSummary'; Sheet='Forecast Journal'; Anchor='A5'; File='forecast_journal.csv'; Columns=$journalSummaryColumns}
)

function New-V40DemoSlate {
    param([switch]$DailyExamples)

    $sources = @(
        @('2026-01-15','NYK','BOS','SYNTH-01',0,$true),
        @('2026-01-16','GSW','LAL','SYNTH-02',3,$false),
        @('2026-01-17','DAL','DEN','SYNTH-03',-2,$true)
    )
    if ($DailyExamples) {
        $sources += ,@('2026-01-15','MIA','CHI','SYNTH-04',2,$true)
    }
    $models = @(
        @('Champion',113.6,109.8,0.607,$null,$null), @('M1',114,108,0.65,0.20,0.20),
        @('M2',116,110,0.65,0.30,0.25), @('M3',114,112,0.56,0.10,0.25),
        @('M4',118,109,0.72,0.40,0.30), @('ensemble',116.15,109.35,0.67,$null,$null)
    )
    @{row_type='status'; state='Demo'; message='Fictional examples. Use Game Inputs to change the demo matchup.';
      model_version='Demo v4.0'; advanced_through_nba_date='2026-01-14'; advanced_observed_at_utc='2026-01-15T14:58:00+00:00'}
    foreach ($fixture in $sources) {
        $day, $awayTeam, $homeTeam, $id, $shift, $advanced = $fixture
        foreach ($model in $models) {
            $variant, $homePoints, $awayPoints, $homeWin, $marginWeight, $totalWeight = $model
            $row = @{
                row_type='forecast'; game_date=$day; fixture_id=$id; matchup="$day $awayTeam @ $homeTeam [$id]";
                home_team_id=$homeTeam; away_team_id=$awayTeam; variant=$variant; state='Demo';
                tipoff_utc=($day + 'T23:30:00+00:00'); generated_at_utc=($day + 'T15:00:00+00:00');
                source_observed_at_utc=($day + 'T14:59:00+00:00'); advanced_through_nba_date='2026-01-14';
                advanced_observed_at_utc=($day + 'T14:58:00+00:00'); model_version='Demo v4.0'; strategy='separate';
                forecast_id=('demo-' + $id + '-' + $variant)
            }
            if (!$advanced -and $variant -in @('M3','ensemble')) {
                $row.row_type = 'availability'
                $row.state = 'Unavailable'
                $row.message = 'Demo fixture without verified possession inputs.'
                $row
                continue
            }
            if ($variant -eq 'Champion' -and !$advanced) {
                $row.state = 'Fallback'
                $row.message = 'Demo Champion fallback.'
            }
            $row.projected_home_points = $homePoints + $shift
            $row.projected_away_points = $awayPoints + $shift
            $row.projected_margin = $homePoints - $awayPoints
            $row.projected_total = $homePoints + $awayPoints + 2 * $shift
            $row.p_selected_home = $homeWin
            $row.p_selected_away = 1 - $homeWin
            $row.margin_weight = $marginWeight
            $row.total_weight = $totalWeight
            if ($variant -ne 'Champion') {
                $center = @{home_points=$row.projected_home_points; away_points=$row.projected_away_points;
                            margin=$row.projected_margin; total=$row.projected_total}
                $radius = @{home_points=12; away_points=11; margin=15; total=18}
                foreach ($target in $v40Targets.Keys) {
                    foreach ($level in @(80,95)) {
                        $width = if ($level -eq 95) { $radius[$target] + 8 } else { $radius[$target] }
                        $row[('{0}_{1}_low' -f $target,$level)] = $center[$target] - $width
                        $row[('{0}_{1}_high' -f $target,$level)] = $center[$target] + $width
                    }
                }
            }
            $row
        }
    }
}

function ConvertTo-V40DemoPoland([string]$Utc, $Zone) {
    $moment = [DateTimeOffset]::Parse($Utc, [Globalization.CultureInfo]::InvariantCulture)
    return [TimeZoneInfo]::ConvertTime($moment, $Zone).ToString('yyyy-MM-ddTHH:mm:ss')
}

function New-V40DemoDaily {
    $zone = [TimeZoneInfo]::FindSystemTimeZoneById('Central European Standard Time')
    @{row_type='status'; game_date='2026-01-15'; state='Demo'; box_scores_through='2026-01-14';
      message='Choose a date to compare fictional forecasts.'}
    $fields = [ordered]@{
        home='projected_home_points'; away='projected_away_points'; margin='projected_margin'
        total='projected_total'; home_win='p_selected_home'; version='model_version'
    }
    $forecasts = @(New-V40DemoSlate -DailyExamples | Where-Object { $_.row_type -eq 'forecast' })
    foreach ($fixture in ($forecasts | Group-Object { $_.fixture_id } | Sort-Object Name)) {
        $primary = $fixture.Group | Where-Object { $_.variant -eq 'Champion' }
        $ensemble = $fixture.Group | Where-Object { $_.variant -eq 'ensemble' }
        $row = @{
            row_type='game'; game_date=$primary.game_date; fixture_id=$fixture.Name
            home_team_id=$primary.home_team_id; away_team_id=$primary.away_team_id
            tipoff_pl=(ConvertTo-V40DemoPoland $primary.tipoff_utc $zone)
            schedule_read_pl=(ConvertTo-V40DemoPoland $primary.source_observed_at_utc $zone)
            issued_pl=(ConvertTo-V40DemoPoland $primary.generated_at_utc $zone)
            box_scores_through=$primary.advanced_through_nba_date
            box_scores_read_pl=(ConvertTo-V40DemoPoland $primary.advanced_observed_at_utc $zone)
            state=$primary.state; message=$primary['message']
        }
        foreach ($forecast in $fixture.Group) {
            foreach ($metric in $fields.Keys) {
                $row[('{0}_{1}' -f $forecast.variant.ToLowerInvariant(),$metric)] = $forecast[$fields[$metric]]
            }
        }
        if ($ensemble) {
            $row.fusion = $ensemble.strategy
            $components = $fixture.Group | Where-Object { $_.variant -in $v40DailyModels[1..4] } | Sort-Object { $_.variant }
            foreach ($kind in @('margin','total')) {
                $row[$kind + '_weights'] = ($components | ForEach-Object {
                    '{0} {1:0.0%}' -f $_.variant,$_[$kind + '_weight']
                }) -join ', '
            }
        }
        $row
    }
}

function Get-V40JournalSummaryQuery($View) {
    $fields = ($View.Columns | ForEach-Object { '"' + $_ + '"' }) -join ', '
    $formula = @'
let
    Champions = Table.SelectRows(V32Journal, each [Fixture ID] <> null and
        ([Forecast Role] = "champion" or [Forecast Role] = null)),
    Ranked = Table.AddColumn(Champions, "View priority", each
        if [Actual Home Score] <> null and [Actual Away Score] <> null then 0
        else if [Result Status] = "fixture_revised" then 2 else 1, Int64.Type),
    Ordered = Table.Sort(Ranked, {{"View priority", Order.Ascending},
        {"Forecast Timestamp", Order.Ascending}, {"Forecast ID", Order.Ascending}}),
    OnePerFixture = Table.Distinct(Table.Buffer(Ordered), {"Fixture ID"}),
    Columns = {__FIELDS__},
    Selected = Table.SelectColumns(OnePerFixture, Columns),
    Result = if Table.IsEmpty(Selected) then #table(Columns, {List.Repeat({null}, List.Count(Columns))})
        else Table.Sort(Selected, {{"Date", Order.Descending}, {"Fixture ID", Order.Ascending}})
in
    Result
'@
    return $formula.Replace('__FIELDS__', $fields)
}

function New-V40DemoComparison {
    foreach ($model in @(@('Champion',8.9,12.4,0.61),@('M1',8.7,12.2,0.60),@('M2',8.4,12.0,0.60),
                         @('M3',8.6,12.5,0.61),@('M4',8.3,12.0,0.59),@('ensemble',8.2,11.8,0.58))) {
        $variant, $team, $margin, $loss = $model
        $row = @{
            cohort='Demo retrospective'; variant=$variant; model_version='Demo v4.0'; season_end_year=2026; phase='all';
            games=90; eligible_games=100; available_games=95; coverage=0.95; common_coverage=0.90;
            mae_home_points=$team - 0.1; mae_away_points=$team + 0.1; mean_score_mae=$team; mae_margin=$margin;
            mae_total=$margin + 1.1; log_loss=$loss; brier_score=0.21; accuracy=0.67; roc_auc=0.72; ece=0.04;
            rmse_home_points=$team+2.5; rmse_away_points=$team+2.7; mean_score_rmse=$team+2.6;
            rmse_margin=$margin+2.7; rmse_total=$margin+3.3; bias_home_points=0.1; bias_away_points=0.2;
            bias_margin=-0.1; bias_total=0.3
        }
        if ($variant -ne 'Champion') {
            foreach ($target in $v40Targets.Keys) {
                $row[('coverage_{0}_80' -f $target)] = 0.79
                $row[('coverage_{0}_95' -f $target)] = 0.94
            }
        }
        $row
    }
    @{cohort='Demo prospective'; variant='ensemble'; model_version='Demo v4.0'; phase='all'; games=0; eligible_games=0; available_games=0}
}

function Get-V40DemoExpression($View, [object[]]$Rows) {
    $entries = foreach ($row in $Rows) {
        $values = foreach ($column in $View.Columns) {
            $value = $row[($column -split '\|')[0]]
            if ($null -eq $value) { 'null' }
            elseif ($value -is [string]) { '"' + (Get-V32Literal $value) + '"' }
            else { [string]::Format([Globalization.CultureInfo]::InvariantCulture, '{0}', $value) }
        }
        '{' + ($values -join ', ') + '}'
    }
    return '#table(SourceNames, {' + ($entries -join ',') + '})'
}

function Get-V40DailyRangeProjection {
    return @'
    let
        Models = {"M1", "M2", "M3", "M4"},
        Metrics = {{"Home", "Home Points"}, {"Away", "Away Points"}, {"Total", "Total Points"},
            {"Margin", "Home Margin"}, {"Home win", "Home Win Probability"}},
        Labels = List.Combine(List.Transform(Metrics, each {"Min " & _{1}, "Max " & _{1}})),
        Score = (game as record, model as text, label as text) => Record.Field(game, model & " " & label),
        Bounds = (scores as list) as list =>
            if List.IsEmpty(scores) then {null, null} else {List.Min(scores), List.Max(scores)},
        Ranges = Table.AddColumn(Result, "Model ranges", (game as record) as record =>
            let
                MetricBounds = (label as text) as list =>
                    Bounds(List.RemoveNulls(List.Transform(Models, each Score(game, _, label)))),
                Values = List.Combine(List.Transform(Metrics, each MetricBounds(_{0}))),
                CompleteCount = List.Count(List.Select(Models, (model as text) =>
                    List.AllTrue(List.Transform(Metrics, each Score(game, model, _{0}) <> null)))),
                Coverage = if game[Row type] <> "game" then null
                    else if CompleteCount = 4 then "Complete"
                    else if List.NonNullCount(Values) = 0 then "Unavailable"
                    else "Partial (" & Number.ToText(CompleteCount, "0", "en-US") & "/4)"
            in Record.FromList(Values & {Coverage}, Labels & {"Range inputs"})),
        Expanded = Table.ExpandRecordColumn(Ranges, "Model ranges", Labels & {"Range inputs"}),
        Types = List.Transform(Labels, each {_, type number}) & {{"Range inputs", type text}}
    in
        Table.TransformColumnTypes(Expanded, Types, "en-US")
'@
}

function Get-V40Query($View, [string]$ExportsPath, [switch]$WithoutRanges) {
    if ($View.Name -eq 'V40JournalSummary') { return (Get-V40JournalSummaryQuery $View) }
    $path = ''
    if ($ExportsPath) {
        $path = Get-V32Path (Join-Path $ExportsPath $View.File)
        if ($path -notmatch '^[A-Za-z]:[\\/]') { throw 'Ensemble exports must reside on a local drive.' }
    }
    $formula = Get-V32Query $View $path
    if ($path) {
        # A first build can precede the v4 update. A present but invalid CSV still fails validation.
        $optionalSource = @'
    ReadAttempt = try Binary.Buffer(File.Contents(Path)),
    Contents = if not ReadAttempt[HasError] then ReadAttempt[Value]
        else if ReadAttempt[Error][Reason] = "DataSource.NotFound" then null
        else error ReadAttempt[Error],
    Raw = if Contents = null then Empty else
'@
        $formula = $formula.Replace('Csv.Document(File.Contents(Path),', 'Csv.Document(Contents,').Replace(
            '    Raw = if Path = "" then Empty else',
            $optionalSource.TrimEnd())
    } else {
        $rows = switch ($View.Name) {
            'V40Slate' { New-V40DemoSlate }
            'V40DailyEnsemble' { New-V40DemoDaily }
            default { New-V40DemoComparison }
        }
        $formula = $formula.Replace('Raw = if Path = "" then Empty else',
            ('Raw = if Path = "" then ' + (Get-V40DemoExpression $View $rows) + ' else'))
    }
    if ($View.Name -eq 'V40Slate') {
        $formula = $formula -replace '(\r?\n    )Result\s*$',
            '$1Table.AddColumn(Result, "Matchup variant", each if [Matchup] = null then null else [Matchup] & "|" & [Variant], type text)'
    } elseif ($View.Name -eq 'V40DailyEnsemble' -and !$WithoutRanges) {
        $formula = $formula -replace '(\r?\n)    Result\s*$', ('$1' + (Get-V40DailyRangeProjection))
    }
    return $formula
}

function Refresh-V40Workbook($Book, [string]$ExportsPath) {
    $sheets = @($Book.Worksheets | ForEach-Object { $_.Name })
    $views = $v40Views
    if ('Daily Ensemble Forecasts' -in $sheets -or 'Forecast Journal Detail' -in $sheets) {
        $views += $v40DailyViews
    }
    foreach ($view in $views) {
        $query = $Book.Queries.Item($view.Name)
        $savedHash = Get-V32FormulaHash $query.Formula
        $expectedHash = Get-V32FormulaHash (Get-V40Query $view $ExportsPath)
        if ($savedHash -cne $expectedHash -and ($view.Name -ne 'V40DailyEnsemble' -or
                $savedHash -cne (Get-V32FormulaHash (Get-V40Query $view $ExportsPath -WithoutRanges)))) {
            throw ('The saved Power Query formula has changed for ' + $view.Name + '.')
        }
        Invoke-V32Refresh ($Book.Worksheets.Item($view.Sheet).ListObjects.Item($view.Name)) $view.Name
    }
}
