# v4.1 market totals: Power Query definitions, fictional demo rows and the Market Lines synchronization.
# Dot-source after workbook_v32.ps1, queries_v32.ps1 and queries_v40.ps1.
[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseApprovedVerbs', '', Scope='Function',
    Target='Refresh-V41Workbook', Justification='Public name used by the builders, sync scripts and tests; kept stable.')]
[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseDeclaredVarsMoreThanAssignments', 'v41QuerySheets',
    Justification='Read by views_v41.ps1, which is dot-sourced after this file.')]
param()

$v41DailyColumns = @(
    'row_type|Row type','game_date|NBA Eastern date|date','fixture_id|Fixture ID',
    'market_line|Line|number','market_odds|Odds|number','market_recorded_pl|Recorded Poland|datetime',
    'market_edge|Edge|number','market_p_over|P over|number','market_p_under|P under|number',
    'market_p_push|P push|number','market_side|Side','market_ev|EV|number','market_min_odds|Min odds|number',
    'market_fair_line|Fair line|number','market_model_range|Model range|number','market_agree|Agree|integer',
    'market_tier|Tier','market_tier_reason|Tier reason','market_result|Result','market_status|Signal status',
    'market_paired_issued_pl|Paired forecast Poland|datetime','market_weighted_components|Weighted components',
    'market_component_p_over|Component P over','market_revision|Revision|integer',
    'market_ev_robust|EV robust|number','market_fair_edge|Edge vs fair|number','market_bias|Bias used|number',
    'market_bias_s|Bias SD|number','market_bias_note|Bias note','market_method|Pricing method'
)
$v41LadderColumns = @(
    'fixture_id|Fixture ID','game_date|NBA date|date','away_team_id|Away','home_team_id|Home','offset|Offset|number',
    'line|Line|number','p_over|P over|number','p_under|P under|number','p_push|P push|number',
    'min_odds_over|Min odds over|number','min_odds_under|Min odds under|number','fair_line|Fair line|number',
    'market_line|Market line|number','ensemble_model_version|Ensemble version',
    'forecast_issued_pl|Forecast issued Poland|datetime'
)
# Display order differs from the CSV order; Power Query selects the columns by name.
$v41JournalColumns = @(
    'game_date|NBA date|date','tipoff_pl|Tipoff Poland|datetime','away_team_id|Away','home_team_id|Home',
    'revision|Revision|integer','recorded_pl|Recorded Poland|datetime','reason|Reason','late|Late',
    'line|Line|number','odds_over|Odds over|number','odds_under|Odds under|number',
    'ensemble_total|Ensemble total|number','edge|Edge|number','fair_edge|Edge vs fair|number','p_over|P over|number',
    'p_under|P under|number','p_push|P push|number','side|Side','ev|EV|number','ev_robust|EV robust|number',
    'min_odds|Min odds|number','fair_line|Fair line|number','bias|Bias used|number','bias_s|Bias SD|number',
    'bias_low|Bias low|number','bias_high|Bias high|number','bias_tau|Season drift SD|number',
    'model_range|Model range|number','agree_count|Agree|integer','tier|Tier','tier_reason|Tier reason',
    'method|Pricing method','final_total|Final total|integer','result|Result','profit|Profit|number',
    'used_in_evaluation|Used in evaluation','evaluation_note|Evaluation note','status|Signal status',
    'forecast_issued_pl|Paired forecast Poland|datetime','bias_note|Bias note','shadow_method|Shadow method',
    'shadow_side|Shadow side','shadow_ev|Shadow EV|number','shadow_tier|Shadow tier','notes|Notes',
    'ensemble_model_version|Ensemble version','artifact_schema|Artifact schema|integer','fixture_id|Fixture ID',
    'line_id|Line ID'
)
$v41EvaluationColumns = @(
    'data_status|Data','method|Method','window|Window','segment|Segment','lines|Lines|integer',
    'settled|Settled|integer','pending|Pending|integer','no_forecast|No forecast|integer',
    'late_excluded|Late excluded|integer','identity_excluded|Identity excluded|integer',
    'stale_excluded|Stale excluded|integer','wins|Wins|integer','losses|Losses|integer','pushes|Pushes|integer','hit_rate|Hit rate|number',
    'hit_rate_low95|Hit rate low 95%|number','hit_rate_high95|Hit rate high 95%|number',
    'profit_units|Profit units|number','roi|ROI|number','mean_odds|Mean odds|number','point_games|Point games|integer',
    'ensemble_total_mae|Ensemble total MAE|number','ensemble_total_rmse|Ensemble total RMSE|number',
    'ensemble_mean_error|Ensemble mean error|number','line_total_mae|Line total MAE|number',
    'line_total_rmse|Line total RMSE|number','line_mean_error|Line mean error|number',
    'probability_games|Probability games|integer','brier_over|Brier over|number','brier_baseline|Brier baseline|number',
    'log_loss_over|Log loss over|number','log_loss_baseline|Log loss baseline|number','sample_note|Sample note',
    'as_of_utc|As of UTC'
)
$v41CalibrationColumns = @(
    'bin|Bin|integer','bin_low|Bin low|number','bin_high|Bin high|number','games|Games|integer',
    'mean_p_over|Mean P over|number','observed_over_rate|Observed over rate|number','as_of_utc|As of UTC'
)
$v41TotalCalibrationColumns = @(
    'cohort|Cohort','model_version|Model version','games|Games|integer','bin|PIT bin|integer','bin_low|Bin low|number',
    'bin_high|Bin high|number','count|Count|integer','share|Share|number','expected_share|Expected share|number',
    'mean_signed_error|Mean signed error|number','coverage_80|Coverage 80%|number','coverage_95|Coverage 95%|number'
)
# Added names the source columns introduced with robust pricing. A workbook saved before then has the formula without
# them and the older anchors; Update-V41RobustPricing rebuilds its query sheets.
$v41Views = @(
    @{Name='V41DailySignals'; Sheet='V41 Sources'; Anchor='A1'; File='daily_ensemble_forecasts.csv'; Columns=$v41DailyColumns;
      Added=@('market_ev_robust','market_fair_edge','market_bias','market_bias_s','market_bias_note','market_method')},
    @{Name='V41MarketLadder'; Sheet='V41 Sources'; Anchor='AF1'; File='market_ladder.csv'; Columns=$v41LadderColumns;
      Added=@()},
    @{Name='V41MarketJournal'; Sheet='Market Journal'; Anchor='A5'; File='market_journal.csv'; Columns=$v41JournalColumns;
      Added=@('ev_robust','fair_edge','bias','bias_s','bias_low','bias_high','bias_tau','bias_note','method',
              'shadow_method','shadow_side','shadow_ev','shadow_tier')},
    @{Name='V41MarketEvaluation'; Sheet='Market Evaluation'; Anchor='A6'; File='market_evaluation.csv';
      Columns=$v41EvaluationColumns; Added=@('data_status','method','stale_excluded')},
    @{Name='V41MarketCalibration'; Sheet='Market Evaluation'; Anchor='AJ6'; File='market_calibration.csv';
      Columns=$v41CalibrationColumns; Added=@()},
    @{Name='V41TotalCalibration'; Sheet='Market Evaluation'; Anchor='AR6'; File='ensemble_total_calibration.csv';
      Columns=$v41TotalCalibrationColumns; Added=@()}
)
$v41QuerySheets = @('Market Journal','Market Evaluation','V41 Sources')
$v41MarketHeaders = @('Fixture ID','NBA Date','Away','Home','Market Total Line','Notes','Tipoff Poland','Stored Line',
    'Status','Tipoff UTC')
$v41InactiveStates = @('postponed','canceled','abandoned')

function Get-V41DemoRevisions {
    # Fictional lines for the demo fixtures at odds 1.85. The bias estimate +0.45 (SD 0.90) puts each fair line half a
    # point above the ensemble total; EV robust sets the tier, and the calibration-median price is kept as the shadow.
    $common = @{odds_over=1.85; odds_under=1.85; ensemble_model_version='Demo v4.1'; artifact_schema=2; status='Priced';
                bias=0.45; bias_s=0.9; bias_low=-1.03; bias_high=1.93; bias_tau=0.88; method='Robust bias v1';
                shadow_method='Calibration median'}
    $pricing = @{
        'SYNTH-01-1'=@{ev_robust=0.058; fair_edge=3.5; shadow_side='OVER'; shadow_ev=0.089; shadow_tier='A'}
        'SYNTH-01-2'=@{ev_robust=0.071; fair_edge=4.5; shadow_side='OVER'; shadow_ev=0.131; shadow_tier='A'}
        'SYNTH-04-1'=@{ev_robust=-0.061; fair_edge=-1.0; shadow_side='UNDER'; shadow_ev=-0.025; shadow_tier='PASS'}
        'SYNTH-03-1'=@{ev_robust=0.024; fair_edge=2.5; shadow_side='OVER'; shadow_ev=0.043; shadow_tier='B'}
    }
    $rows = @(
        @{fixture_id='SYNTH-01'; game_date='2026-01-15'; away_team_id='NYK'; home_team_id='BOS'; revision=1;
          tipoff='2026-01-15T23:30:00+00:00'; recorded='2026-01-15T15:20:00+00:00'; reason='new'; late='No';
          line=222.5; issued='2026-01-15T15:00:00+00:00'; ensemble_total=225.5; edge=3.0; p_over=0.5866;
          p_under=0.4134; p_push=0.0; side='OVER'; ev=0.0852; min_odds=1.7047; fair_line=226.0; model_range=5.0;
          agree_count=4; tier='A'; tier_reason='EV and model agreement meet tier A'; used_in_evaluation='No';
          evaluation_note='Superseded by revision 2'; notes='Fictional opening line'},
        @{fixture_id='SYNTH-01'; game_date='2026-01-15'; away_team_id='NYK'; home_team_id='BOS'; revision=2;
          tipoff='2026-01-15T23:30:00+00:00'; recorded='2026-01-15T18:10:00+00:00'; reason='changed'; late='No';
          line=221.5; issued='2026-01-15T15:00:00+00:00'; ensemble_total=225.5; edge=4.0; p_over=0.6106;
          p_under=0.3894; p_push=0.0; side='OVER'; ev=0.1297; min_odds=1.6376; fair_line=226.0; model_range=5.0;
          agree_count=5; tier='A'; tier_reason='EV and model agreement meet tier A'; final_total=231; result='WIN';
          profit=0.85; used_in_evaluation='Yes'; evaluation_note='Settled'; notes='Fictional line after a move'},
        @{fixture_id='SYNTH-04'; game_date='2026-01-15'; away_team_id='MIA'; home_team_id='CHI'; revision=1;
          tipoff='2026-01-15T23:30:00+00:00'; recorded='2026-01-15T15:40:00+00:00'; reason='new'; late='No';
          line=231.0; issued='2026-01-15T15:00:00+00:00'; ensemble_total=229.5; edge=-1.5; p_over=0.4608;
          p_under=0.5092; p_push=0.03; side='UNDER'; ev=-0.0279; min_odds=1.9048; fair_line=230.0; model_range=5.0;
          agree_count=4; tier='PASS'; tier_reason='EV below tier B'; used_in_evaluation='No';
          evaluation_note='Awaiting final'; notes='Fictional whole-number line'},
        @{fixture_id='SYNTH-02'; game_date='2026-01-16'; away_team_id='GSW'; home_team_id='LAL'; revision=1;
          tipoff='2026-01-16T23:30:00+00:00'; recorded='2026-01-16T23:45:00+00:00'; reason='new'; late='Yes';
          line=228.5; status='No eligible ensemble forecast'; ensemble_model_version=$null; artifact_schema=$null;
          tier='PASS'; tier_reason='Recorded at or after tipoff'; used_in_evaluation='No';
          evaluation_note='Recorded at or after tipoff'; notes='Fictional late line'},
        @{fixture_id='SYNTH-03'; game_date='2026-01-17'; away_team_id='DAL'; home_team_id='DEN'; revision=1;
          tipoff='2026-01-17T23:30:00+00:00'; recorded='2026-01-17T15:30:00+00:00'; reason='new'; late='No';
          line=219.5; issued='2026-01-17T15:00:00+00:00'; ensemble_total=221.5; edge=2.0; p_over=0.5622;
          p_under=0.4378; p_push=0.0; side='OVER'; ev=0.0401; min_odds=1.7788; fair_line=222.0; model_range=5.0;
          agree_count=3; tier='B'; tier_reason='EV meets tier B'; final_total=214; result='LOSS'; profit=-1.0;
          used_in_evaluation='Yes'; evaluation_note='Settled'; notes='Fictional line'}
    )
    foreach ($row in $rows) {
        $output = @{}
        $key = '{0}-{1}' -f $row.fixture_id,$row.revision
        if ($pricing.ContainsKey($key)) {
            foreach ($name in $common.Keys) { $output[$name] = $common[$name] }
            foreach ($name in $pricing[$key].Keys) { $output[$name] = $pricing[$key][$name] }
        } else {
            # A late line is never priced, so it carries no bias estimate.
            foreach ($name in @('odds_over','odds_under','ensemble_model_version','artifact_schema','status')) {
                $output[$name] = $common[$name]
            }
        }
        foreach ($name in $row.Keys) { $output[$name] = $row[$name] }
        $output.line_id = 'demo-{0}-r{1}' -f $row.fixture_id,$row.revision
        $output
    }
}

function ConvertTo-V41DemoPoland([string]$Utc) {
    if (!$Utc) { return $null }
    $zone = [TimeZoneInfo]::FindSystemTimeZoneById('Central European Standard Time')
    return ConvertTo-V40DemoPoland $Utc $zone
}

function New-V41DemoJournal {
    $rows = foreach ($revision in Get-V41DemoRevisions) {
        $row = @{}
        foreach ($key in $revision.Keys) { $row[$key] = $revision[$key] }
        $row.tipoff_pl = ConvertTo-V41DemoPoland $revision.tipoff
        $row.recorded_pl = ConvertTo-V41DemoPoland $revision.recorded
        $row.forecast_issued_pl = ConvertTo-V41DemoPoland $revision['issued']
        $row
    }
    $rows | Sort-Object -Property @{Expression={ $_.recorded_pl }; Descending=$true}
}

function New-V41DemoSignals {
    @{row_type='status'; game_date='2026-01-15'}
    $shown = Get-V41DemoRevisions | Group-Object { $_.fixture_id } | ForEach-Object {
        $_.Group | Sort-Object { $_.revision } | Select-Object -Last 1
    }
    foreach ($revision in ($shown | Sort-Object { $_.fixture_id })) {
        $odds = if ($revision['side'] -eq 'UNDER') { $revision.odds_under } else { $revision.odds_over }
        @{
            row_type='game'; game_date=$revision.game_date; fixture_id=$revision.fixture_id
            market_line=$revision.line; market_odds=$odds; market_recorded_pl=(ConvertTo-V41DemoPoland $revision.recorded)
            market_edge=$revision['edge']; market_p_over=$revision['p_over']; market_p_under=$revision['p_under']
            market_p_push=$revision['p_push']; market_side=$revision['side']; market_ev=$revision['ev']
            market_min_odds=$revision['min_odds']; market_fair_line=$revision['fair_line']
            market_model_range=$revision['model_range']; market_agree=$revision['agree_count']
            market_tier=$revision.tier; market_tier_reason=$revision.tier_reason; market_result=$revision['result']
            market_status=$(if ($revision.late -eq 'Yes') { 'Late line' } else { $revision.status })
            market_paired_issued_pl=(ConvertTo-V41DemoPoland $revision['issued'])
            market_weighted_components=$(if ($revision['issued']) { 'M1, M2, M3, M4' } else { $null })
            market_revision=$revision.revision; market_ev_robust=$revision['ev_robust']
            market_fair_edge=$revision['fair_edge']; market_bias=$revision['bias']; market_bias_s=$revision['bias_s']
            market_bias_note=$revision['bias_note']; market_method=$revision['method']
        }
    }
}

function Get-V41DemoProbabilities([double]$Line, [double]$Fair) {
    # A smooth fictional curve: whole-number lines carry a small push probability.
    $push = if ($Line % 1 -eq 0) { 0.03 } else { 0.0 }
    $over = 1 / (1 + [Math]::Exp(($Line - $Fair) / 10))
    return @([Math]::Round($over * (1 - $push), 4), [Math]::Round((1 - $over) * (1 - $push), 4), $push)
}

function New-V41DemoLadder {
    $shown = Get-V41DemoRevisions | Where-Object { $_['fair_line'] } | Group-Object { $_.fixture_id } | ForEach-Object {
        $_.Group | Sort-Object { $_.revision } | Select-Object -Last 1
    }
    foreach ($revision in ($shown | Sort-Object { $_.fixture_id })) {
        $center = [Math]::Floor($revision.fair_line * 2 + 0.5) / 2
        foreach ($offset in @(-6,-4,-2,0,2,4,6)) {
            $line = $center + $offset
            $over, $under, $push = Get-V41DemoProbabilities $line $revision.fair_line
            @{
                fixture_id=$revision.fixture_id; game_date=$revision.game_date; away_team_id=$revision.away_team_id
                home_team_id=$revision.home_team_id; offset=$offset; line=$line; p_over=$over; p_under=$under
                p_push=$push; min_odds_over=[Math]::Round((1 - $push) / $over, 4)
                min_odds_under=[Math]::Round((1 - $push) / $under, 4); fair_line=$revision.fair_line
                market_line=$revision.line; ensemble_model_version=$revision.ensemble_model_version
                forecast_issued_pl=(ConvertTo-V41DemoPoland $revision.issued)
            }
        }
    }
}

function New-V41DemoEvaluation {
    $note = 'Small sample: {0} settled. Calibration shown from 100 settled'
    $stamp = '2026-01-18T09:00:00+00:00'
    $common = @{window='all'; mean_odds=1.85; brier_baseline=0.25; log_loss_baseline=0.6931; as_of_utc=$stamp}
    $rows = @(
        @{segment='All lines'; lines=3; settled=2; pending=1; no_forecast=0; late_excluded=1; identity_excluded=0;
          wins=1; losses=1; pushes=0; hit_rate=0.5; hit_rate_low95=0.0945; hit_rate_high95=0.9055; profit_units=-0.15;
          roi=-0.075; point_games=2; ensemble_total_mae=6.5; ensemble_total_rmse=6.5765; ensemble_mean_error=-1.0;
          line_total_mae=7.5; line_total_rmse=7.7621; line_mean_error=2.0; probability_games=2; brier_over=0.2338;
          log_loss_over=0.6596; sample_note=($note -f 2)},
        @{segment='A'; lines=1; settled=1; pending=0; no_forecast=0; wins=1; losses=0; pushes=0; hit_rate=1.0;
          hit_rate_low95=0.2065; hit_rate_high95=1.0; profit_units=0.85; roi=0.85; point_games=1;
          ensemble_total_mae=5.5; ensemble_total_rmse=5.5; ensemble_mean_error=5.5; line_total_mae=9.5;
          line_total_rmse=9.5; line_mean_error=9.5; probability_games=1; brier_over=0.1516; log_loss_over=0.4932;
          sample_note=($note -f 1)},
        @{segment='B'; lines=1; settled=1; pending=0; no_forecast=0; wins=0; losses=1; pushes=0; hit_rate=0.0;
          hit_rate_low95=0.0; hit_rate_high95=0.7935; profit_units=-1.0; roi=-1.0; point_games=1;
          ensemble_total_mae=7.5; ensemble_total_rmse=7.5; ensemble_mean_error=-7.5; line_total_mae=5.5;
          line_total_rmse=5.5; line_mean_error=-5.5; probability_games=1; brier_over=0.316; log_loss_over=0.8259;
          sample_note=($note -f 1)},
        @{segment='A+B'; lines=2; settled=2; pending=0; no_forecast=0; wins=1; losses=1; pushes=0; hit_rate=0.5;
          hit_rate_low95=0.0945; hit_rate_high95=0.9055; profit_units=-0.15; roi=-0.075; point_games=2;
          ensemble_total_mae=6.5; ensemble_total_rmse=6.5765; ensemble_mean_error=-1.0; line_total_mae=7.5;
          line_total_rmse=7.7621; line_mean_error=2.0; probability_games=2; brier_over=0.2338; log_loss_over=0.6596;
          sample_note=($note -f 2)},
        @{segment='PASS'; lines=1; settled=0; pending=1; no_forecast=0; wins=0; losses=0; pushes=0; profit_units=0.0;
          point_games=0; probability_games=0; mean_odds=$null; brier_baseline=$null; log_loss_baseline=$null;
          sample_note=($note -f 0)}
    )
    # Every fictional line stores both methods with the same tiers, so the method rows repeat the recorded results.
    foreach ($method in @('As recorded','Robust bias v1','Calibration median')) {
        foreach ($row in $rows) {
            $output = @{data_status='Fresh'; method=$method}
            foreach ($key in $common.Keys) { $output[$key] = $common[$key] }
            foreach ($key in $row.Keys) { $output[$key] = $row[$key] }
            if ($method -eq 'As recorded') {
                $output.stale_excluded = 0
            } else {
                foreach ($key in @('late_excluded','identity_excluded')) { $output.Remove($key) }
            }
            $output
        }
    }
}

function New-V41DemoTotalCalibration {
    $counts = @(18,22,19,21,20,23,17,20,21,19)
    for ($i = 0; $i -lt $counts.Count; $i++) {
        @{cohort='Demo retrospective'; model_version='Demo v4.1'; games=200; bin=($i + 1); bin_low=($i / 10);
          bin_high=(($i + 1) / 10); count=$counts[$i]; share=($counts[$i] / 200); expected_share=0.1;
          mean_signed_error=0.4; coverage_80=0.79; coverage_95=0.945}
    }
}

function Get-V41Query($View, [string]$ExportsPath) {
    $path = ''
    if ($ExportsPath) {
        $path = Get-V32Path (Join-Path $ExportsPath $View.File)
        if ($path -notmatch '^[A-Za-z]:[\\/]') { throw 'Market exports must reside on a local drive.' }
    }
    # Exports written before v4.1 lack the market columns; they load as blanks.
    $formula = (Get-V32Query $View $path).Replace('Table.SelectColumns(Compatible, SourceNames)',
        'Table.SelectColumns(Compatible, SourceNames, MissingField.UseNull)')
    if ($path) {
        # A first build can precede the first market import. A present but invalid CSV still fails validation.
        $optionalSource = @'
    ReadAttempt = try Binary.Buffer(File.Contents(Path)),
    Contents = if not ReadAttempt[HasError] then ReadAttempt[Value]
        else if ReadAttempt[Error][Reason] = "DataSource.NotFound" then null
        else error ReadAttempt[Error],
    Raw = if Contents = null then Empty else
'@
        $formula = $formula.Replace('Csv.Document(File.Contents(Path),', 'Csv.Document(Contents,').Replace(
            '    Raw = if Path = "" then Empty else', $optionalSource.TrimEnd())
    } else {
        # Calibration needs 100 settled lines, so the demo leaves that table empty.
        $rows = @(switch ($View.Name) {
            'V41DailySignals' { New-V41DemoSignals }
            'V41MarketLadder' { New-V41DemoLadder }
            'V41MarketJournal' { New-V41DemoJournal }
            'V41MarketEvaluation' { New-V41DemoEvaluation }
            'V41TotalCalibration' { New-V41DemoTotalCalibration }
        })
        $formula = $formula.Replace('Raw = if Path = "" then Empty else',
            ('Raw = if Path = "" then ' + (Get-V40DemoExpression $View $rows) + ' else'))
    }
    return $formula
}

function Get-V41LegacyView($View) {
    # The view as saved before robust pricing: the same query without the added columns.
    $legacy = $View.Clone()
    $legacy.Columns = @($View.Columns | Where-Object { ($_ -split '\|')[0] -notin $View.Added })
    return $legacy
}

function Get-V41Layout($Book, [string]$ExportsPath) {
    # Current when every saved market query matches, Legacy when every one matches the layout before robust pricing.
    $current = $true
    $legacy = $true
    foreach ($view in $v41Views) {
        $saved = Get-V32FormulaHash $Book.Queries.Item($view.Name).Formula
        if ($saved -cne (Get-V32FormulaHash (Get-V41Query $view $ExportsPath))) { $current = $false }
        if ($saved -cne (Get-V32FormulaHash (Get-V41Query (Get-V41LegacyView $view) $ExportsPath))) { $legacy = $false }
    }
    if ($current) { return 'Current' }
    if ($legacy) { return 'Legacy' }
    return 'Changed'
}

function Refresh-V41Workbook($Book, [string]$ExportsPath) {
    foreach ($view in $v41Views) {
        $query = $Book.Queries.Item($view.Name)
        if ((Get-V32FormulaHash $query.Formula) -cne (Get-V32FormulaHash (Get-V41Query $view $ExportsPath))) {
            throw ('The saved Power Query formula has changed for ' + $view.Name + '.')
        }
        Invoke-V32Refresh ($Book.Worksheets.Item($view.Sheet).ListObjects.Item($view.Name)) $view.Name
    }
}

function Assert-V41MarketTable($Table) {
    if ($Table.ListColumns.Count -ne $v41MarketHeaders.Count) { throw 'Market Lines has an unexpected table layout.' }
    for ($i = 0; $i -lt $v41MarketHeaders.Count; $i++) {
        if ($Table.ListColumns.Item($i+1).Name -cne $v41MarketHeaders[$i]) { throw 'Market Lines headers have changed.' }
    }
}

function Format-V41MarketLines($Sheet, $Table) {
    $body = $Table.DataBodyRange
    $rows = $body.Rows.Count
    foreach ($column in @(1,2,3,4,6,9,10)) { $body.Columns.Item($column).NumberFormat = '@' }
    $body.Columns.Item(5).NumberFormat = '0.0'
    $body.Columns.Item(7).NumberFormat = 'dd.mm.yyyy hh:mm'
    $body.Columns.Item(8).NumberFormat = '0.0'
    $body.Columns.Item(9).WrapText = $true
    $body.Locked = $true
    $editable = $body.Cells.Item(1,5).Resize($rows,2)
    $editable.Locked = $false
    $editable.Interior.Color = $v32Input
    $line = $body.Cells.Item(1,5).Resize($rows,1)
    $line.Validation.Delete()
    $first = $line.Cells.Item(1,1).Address($false, $false)
    $line.Validation.Add(7, 1, 1, ('=AND(ISNUMBER({0}),{0}>=100,{0}<=350,MOD({0}*2,1)=0)' -f $first))
    $line.Validation.IgnoreBlank = $true
    $line.Validation.ShowError = $true
    $line.Validation.ErrorMessage = 'Enter the main total line from 100 to 350 in steps of 0.5, for example 221.5.'
    $body.RowHeight = 22
}

function Test-V41PendingLine($Typed, $Stored) {
    if ($null -eq $Typed -or [string]$Typed -eq '') { return $false }
    if ($Typed -is [double] -and $Stored -is [double]) { return $Typed -ne $Stored }
    return $true
}

function Set-V41MarketStatus($Row, $Record, [hashtable]$Issues) {
    $culture = [Globalization.CultureInfo]::InvariantCulture
    $tipoff = [datetime]::ParseExact([string]$Record.tipoff_pl, "yyyy-MM-dd'T'HH:mm:ss", $culture)
    # Windows PowerShell cannot pass a method's numeric result to a COM property without an explicit cast.
    $Row.Cells.Item(1,7).Value2 = [double]$tipoff.ToOADate()
    if ([string]$Record.stored_line) {
        $Row.Cells.Item(1,8).Value2 = [double]([double]::Parse([string]$Record.stored_line, $culture))
    } else {
        $null = $Row.Cells.Item(1,8).ClearContents()
    }
    $Row.Cells.Item(1,9).Resize(1,2).NumberFormat = '@'
    $id = [string]$Record.fixture_id
    $status = if ($Issues.ContainsKey($id)) { 'Issue: ' + $Issues[$id] } else { [string]$Record.status }
    if ([string]$Record.fixture_state -in $v41InactiveStates) {
        $status = 'Fixture ' + $Record.fixture_state + '. ' + $status
    }
    $Row.Cells.Item(1,9).Value2 = $status
    $Row.Cells.Item(1,10).Value2 = [string]$Record.tipoff_utc
}

function Remove-V41InputWindowSetting($Book) {
    # Market Lines once had a setting for the number of listed NBA dates. A workbook saved then loses it here.
    foreach ($name in @($Book.Names | Where-Object { $_.Name -ceq 'V41InputDaysAhead' })) {
        $cells = $name.RefersToRange.EntireRow.Range('J1:R1')
        $cells.Validation.Delete()
        $null = $cells.UnMerge()
        $null = $cells.Clear()
        $name.Delete()
    }
}

function Update-V41MarketLines($Book, [string]$ExportsPath) {
    # Updates only Tipoff Poland, Stored Line, Status and the hidden Tipoff UTC of existing rows.
    Remove-V41InputWindowSetting $Book
    $sheet = $Book.Worksheets.Item('Market Lines')
    $table = $sheet.ListObjects.Item('V41MarketLines')
    Assert-V41MarketTable $table
    $source = Join-Path $ExportsPath 'market_fixtures.csv'
    if (![IO.File]::Exists($source)) { return 0 }
    $fixtures = @(Read-V32Csv $source @('fixture_id','game_date','away_team_id','home_team_id','tipoff_utc','tipoff_pl',
        'fixture_state','stored_line','status'))
    $byId = @{}
    foreach ($record in $fixtures) {
        $id = [string]$record.fixture_id
        if (!$id -or $byId.ContainsKey($id)) { throw 'The market fixtures export contains an invalid or duplicate fixture ID.' }
        $byId[$id] = $record
    }
    $issues = @{}
    $general = @()
    $issueSource = Join-Path $ExportsPath 'market_issues.csv'
    $issueRows = @()
    if ([IO.File]::Exists($issueSource)) { $issueRows = @(Read-V32Csv $issueSource @('fixture_id','row','message')) }
    foreach ($issue in $issueRows) {
        if (![string]$issue.fixture_id) { $general += [string]$issue.message }
        elseif (!$issues.ContainsKey([string]$issue.fixture_id)) { $issues[[string]$issue.fixture_id] = [string]$issue.message }
    }
    $sheet.Unprotect()
    $seen = @{}
    # Walk upward so that deleting a row never moves one that is still to be visited.
    for ($index = $table.ListRows.Count; $index -ge 1; $index--) {
        $row = $table.ListRows.Item($index).Range
        $values = $row.Value2
        $id = [string]$values[1,1]
        $record = if ($id -and $byId.ContainsKey($id)) { $byId[$id] } else { $null }
        $current = $null -ne $record
        if ($current) {
            foreach ($pair in @(@(2,'game_date'),@(3,'away_team_id'),@(4,'home_team_id'))) {
                if ([string]$values[1,$pair[0]] -cne [string]$record.($pair[1])) { $current = $false }
            }
        }
        if ($current) {
            $seen[$id] = $true
            Set-V41MarketStatus $row $record $issues
            continue
        }
        if ($id -and (Test-V41PendingLine $values[1,5] $values[1,8])) {
            # Keep a line that was typed but never imported, and do not list the fixture twice.
            $seen[$id] = $true
            $row.Cells.Item(1,9).Value2 = 'Issue: the fixture changed or left the schedule window. Clear this line.'
            continue
        }
        if ($table.ListRows.Count -gt 1) { $table.ListRows.Item($index).Delete() }
        else { $null = $row.ClearContents() }
    }
    $blank = $null
    if ($table.ListRows.Count -eq 1 -and ![string]$table.DataBodyRange.Cells.Item(1,1).Value2) {
        $blank = $table.ListRows.Item(1).Range
    }
    $now = [DateTimeOffset]::UtcNow
    $added = 0
    foreach ($record in $fixtures) {
        $id = [string]$record.fixture_id
        $tipoff = [DateTimeOffset]::Parse([string]$record.tipoff_utc, [Globalization.CultureInfo]::InvariantCulture)
        if ($seen.ContainsKey($id) -or $tipoff -le $now -or [string]$record.fixture_state -in $v41InactiveStates) { continue }
        if ($null -ne $blank) { $row = $blank; $blank = $null } else { $row = $table.ListRows.Add().Range }
        $row.Cells.Item(1,1).Resize(1,4).NumberFormat = '@'
        Set-V32Values ($row.Cells.Item(1,1)) @($id,[string]$record.game_date,[string]$record.away_team_id,
            [string]$record.home_team_id) -Across
        Set-V41MarketStatus $row $record $issues
        $added++
    }
    if ($table.ListRows.Count -gt 1) {
        $sort = $table.Sort
        $sort.SortFields.Clear()
        $null = $sort.SortFields.Add($table.ListColumns.Item('Tipoff UTC').DataBodyRange, 0, 1)
        $null = $sort.SortFields.Add($table.ListColumns.Item('Fixture ID').DataBodyRange, 0, 1)
        $sort.Header = 1
        $sort.Apply()
        $sort.SortFields.Clear()
    }
    Format-V41MarketLines $sheet $table
    $sheet.Range('A3').Value2 = if ($general.Count) {
        'Market lines were not imported. ' + $general[0]
    } elseif ($issues.Count) {
        '{0} market line issue(s). Review Status, correct the line and run Import Market Lines again.' -f $issues.Count
    } elseif (![string]$table.DataBodyRange.Cells.Item(1,1).Value2) {
        'No upcoming fixtures yet. Daily Update lists the games of the current NBA date here.'
    } else {
        'Type the main total line (for example 221.5), save and close Excel, then run Import Market Lines. Amber lines are not imported yet.'
    }
    Protect-V32Results $sheet
    return $added
}
