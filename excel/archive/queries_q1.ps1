# Q1 Points Estimator v1.0: Power Query definitions, fictional demo rows and the Q1 Inputs synchronization.
# Dot-source after workbook_v32.ps1, queries_v32.ps1, queries_v40.ps1 and queries_v41.ps1, whose shared helpers
# (staging, Power Query, demo expressions, Poland time) this workbook reuses. Every workbook object is named Q1P*.
[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseApprovedVerbs', '', Scope='Function',
    Target='Refresh-Q1PWorkbook', Justification='Public name used by the builder, sync script and tests; kept stable.')]
[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseDeclaredVarsMoreThanAssignments', 'q1pSheets',
    Justification='Read by views_q1.ps1 and the Q1 builder and sync, which dot-source this file.')]
param()

$q1pMarkets = [ordered]@{total='Total'; home='Home'; away='Away'}
$q1pMarketLabels = @{total='Q1 total'; home='Home Q1'; away='Away Q1'}
$q1pForecastColumns = @(
    'row_type|Row type','game_date|NBA date|date','fixture_id|Fixture ID','matchup|Matchup','away_team_id|Away',
    'home_team_id|Home','tipoff_utc|Tipoff UTC','tipoff_pl|Tipoff Poland|datetime','source|Source',
    'base_model_version|Base model','q1_model_version|Q1 model','league_q1_share|League Q1 share|number',
    'b0_home|B0 home|number','b0_away|B0 away|number','b0_total|B0 total|number','offsets_home|Offsets home|number',
    'offsets_away|Offsets away|number','offsets_total|Offsets total|number','home_missing|Home missing',
    'away_missing|Away missing','flag_status|Flag status','input_revision|Input revision|integer',
    'priced_variant|Priced variant','signal_status|Signal status'
)
foreach ($market in $q1pMarkets.Keys) {
    $label = $q1pMarkets[$market]
    $q1pForecastColumns += @("${market}_line|$label line|number","${market}_edge|$label edge|number",
        "${market}_fair_edge|$label edge vs fair|number",
        "${market}_p_over|$label P over|number","${market}_p_push|$label P push|number","${market}_side|$label side",
        "${market}_ev|$label EV|number","${market}_ev_robust|$label EV robust|number",
        "${market}_min_odds|$label min odds|number","${market}_fair_line|$label fair line|number",
        "${market}_bias|$label bias used|number","${market}_bias_s|$label bias SD|number",
        "${market}_tier|$label tier","${market}_result|$label result")
}
$q1pForecastColumns += @('actual_home_q1|Actual home Q1|integer','actual_away_q1|Actual away Q1|integer',
    'actual_total_q1|Actual total Q1|integer','q1_result_status|Q1 result status',
    'forecast_issued_pl|Issued Poland|datetime','active_q1_model|Active Q1 model',
    'challenger_model_version|Challenger model','challenger_home|Challenger home|number',
    'challenger_away|Challenger away|number','challenger_total|Challenger total|number',
    'challenger_total_edge|Challenger total edge|number','challenger_home_edge|Challenger home edge|number',
    'challenger_away_edge|Challenger away edge|number','challenger_flag_status|Challenger flag status',
    'challenger_issued_pl|Challenger issued Poland|datetime','message|Details','pricing_method|Pricing method',
    'bias_note|Bias note')
$q1pScenarioColumns = @(
    'fixture_id|Fixture ID','game_date|NBA date|date','matchup|Matchup','model|Model','home_missing|Home missing',
    'away_missing|Away missing','home_q1|Home Q1|number','away_q1|Away Q1|number','total_q1|Total Q1|number',
    'entered|Entered','source|Source','q1_model_version|Q1 model'
)
$q1pLadderColumns = @(
    'fixture_id|Fixture ID','game_date|NBA date|date','matchup|Matchup','market|Market','offset|Offset|number',
    'line|Line|number','p_over|P over|number','p_under|P under|number','p_push|P push|number',
    'min_odds_over|Min odds over|number','min_odds_under|Min odds under|number','fair_line|Fair line|number',
    'entered_line|Entered line|number','priced_variant|Priced variant'
)
$q1pCoreColumns = @(
    'fixture_id|Fixture ID','game_date|NBA date|date','side|Side','team_id|Team','rank|Rank|integer',
    'athlete_name|Player','window_minutes|Window minutes|number','window_games|Window games|integer',
    'window_start|Window start|date','window_end|Window end|date','core_source|Core source',
    'boxes_through|Box scores through|date'
)
# Display order differs from the CSV order; Power Query selects the columns by name.
$q1pJournalColumns = @(
    'game_date|NBA date|date','tipoff_pl|Tipoff Poland|datetime','away_team_id|Away','home_team_id|Home',
    'revision|Revision|integer','recorded_pl|Recorded Poland|datetime','reason|Reason','late|Late',
    'home_missing|Home missing','away_missing|Away missing','flag_status|Flag status','odds|Odds|number',
    'priced_variant|Priced with','status|Signal status','pricing_method|Pricing method','b0_total|B0 total|number',
    'offsets_total|Offsets total|number'
)
# Field, label, type and display format of each per-market journal column.
$q1pJournalFields = @('line|line|number|0.0','forecast|forecast|number|0.00','edge|edge|number|+0.00;-0.00;0.00',
    'fair_edge|edge vs fair|number|+0.00;-0.00;0.00','p_over|P over|number|0.0%','p_under|P under|number|0.0%',
    'p_push|P push|number|0.0%','side|side','ev|EV|number|+0.0%;-0.0%;0.0%','ev_robust|EV robust|number|+0.0%;-0.0%;0.0%',
    'min_odds|min odds|number|0.00','fair_line|fair line|number|0.0','bias|bias used|number|+0.00;-0.00;0.00',
    'bias_s|bias SD|number|0.00','tier|tier','tier_reason|tier reason','actual|actual|integer|0','result|result',
    'profit|profit|number|+0.00;-0.00;0.00','shadow_side|shadow side','shadow_ev|shadow EV|number|+0.0%;-0.0%;0.0%',
    'shadow_tier|shadow tier')
foreach ($market in $q1pMarkets.Keys) {
    foreach ($field in $q1pJournalFields) {
        $name, $label, $kind, $null = $field -split '\|'
        $definition = '{0}_{1}|{2} {3}' -f $market,$name,$q1pMarkets[$market],$label
        if ($kind) { $definition += '|' + $kind }
        $q1pJournalColumns += $definition
    }
}
$q1pJournalColumns += @('used_in_evaluation|Used in evaluation','evaluation_note|Evaluation note','bias_note|Bias note',
    'shadow_method|Shadow method','notes|Notes',
    'source|Source','base_model_version|Base model','q1_model_version|Q1 model',
    'forecast_issued_pl|Paired forecast Poland|datetime','fixture_id|Fixture ID','input_id|Input ID')
$q1pPointColumns = @(
    'data_status|Data','window|Window','flag_group|Flags','target|Target','games|Games|integer',
    'stale_games|Stale games|integer','observations|Observations|integer',
    'b0_mae|B0 MAE|number','b0_rmse|B0 RMSE|number','b0_mse|B0 MSE|number','b0_mean_error|B0 mean error|number',
    'offsets_mae|Offsets MAE|number','offsets_rmse|Offsets RMSE|number','offsets_mse|Offsets MSE|number',
    'offsets_mean_error|Offsets mean error|number','line_observations|Line observations|integer',
    'line_mae|Line MAE|number','line_rmse|Line RMSE|number','line_mse|Line MSE|number',
    'line_mean_error|Line mean error|number','b0_mae_line_games|B0 MAE on line games|number',
    'b0_rmse_line_games|B0 RMSE on line games|number','b0_mse_line_games|B0 MSE on line games|number',
    'offsets_mae_line_games|Offsets MAE on line games|number','offsets_rmse_line_games|Offsets RMSE on line games|number',
    'offsets_mse_line_games|Offsets MSE on line games|number','sample_note|Sample note','as_of_utc|As of UTC'
)
$q1pMarketColumns = @(
    'data_status|Data','method|Method','window|Window','market|Market','flag_group|Flags','segment|Segment',
    'lines|Lines|integer','settled|Settled|integer','pending|Pending|integer','no_forecast|No probability|integer',
    'late_excluded|Late excluded|integer','identity_excluded|Identity excluded|integer',
    'stale_excluded|Stale excluded|integer','wins|Wins|integer','losses|Losses|integer','pushes|Pushes|integer',
    'hit_rate|Hit rate|number','hit_rate_low95|Hit rate low 95%|number','hit_rate_high95|Hit rate high 95%|number',
    'profit_units|Profit units|number','roi|ROI|number','mean_odds|Mean odds|number',
    'probability_lines|Probability lines|integer','brier_over|Brier over|number','brier_baseline|Brier baseline|number',
    'log_loss_over|Log loss over|number','log_loss_baseline|Log loss baseline|number','sample_note|Sample note',
    'as_of_utc|As of UTC'
)
$q1pResultColumns = @(
    'game_date|NBA date|date','matchup|Matchup','tipoff_pl|Tipoff Poland|datetime',
    'balldontlie_home_q1|BALLDONTLIE home|integer','balldontlie_away_q1|BALLDONTLIE away|integer',
    'espn_home_q1|ESPN home|integer','espn_away_q1|ESPN away|integer','home_q1|Accepted home|integer',
    'away_q1|Accepted away|integer','total_q1|Accepted total|integer','q1_status|Q1 status','conflict_id|Conflict ID',
    'fixture_id|Fixture ID'
)
$q1pModelNames = [ordered]@{b0='B0'; offsets='Offsets'; challenger='Challenger'}
$q1pComparisonColumns = @('data_status|Data','window|Window','flag_group|Flags','target|Target','games|Games|integer',
    'stale_games|Stale games|integer','observations|Observations|integer')
foreach ($model in $q1pModelNames.Keys) {
    $label = $q1pModelNames[$model]
    $q1pComparisonColumns += @("${model}_mae|$label MAE|number","${model}_rmse|$label RMSE|number",
        "${model}_mse|$label MSE|number","${model}_mean_error|$label mean error|number")
}
$q1pComparisonColumns += @('line_observations|Line observations|integer','line_mae|Line MAE|number',
    'line_rmse|Line RMSE|number','line_mse|Line MSE|number','line_mean_error|Line mean error|number')
foreach ($model in $q1pModelNames.Keys) {
    $label = $q1pModelNames[$model]
    $q1pComparisonColumns += @("${model}_mae_line_games|$label MAE on line games|number",
        "${model}_rmse_line_games|$label RMSE on line games|number","${model}_mse_line_games|$label MSE on line games|number")
}
$q1pComparisonColumns += @('challenger_versions|Challenger versions','sample_note|Sample note','as_of_utc|As of UTC')
$q1pPromotionColumns = @(
    'challenger_model_version|Challenger model','training_cutoff|Training cutoff|date','active_model|Active model',
    'target|Target','games|Shared games|integer','stale_games|Stale games excluded|integer',
    'blocks|Calendar blocks|integer','min_games|Minimum games (N)|integer',
    'min_blocks|Minimum blocks|integer','margin|Margin (M)|number','challenger_mae|Challenger MAE|number',
    'active_mae|Active model MAE|number','point_difference|Difference|number','ci_low|95% CI low|number',
    'ci_high|95% CI high|number','block_days|Block days|integer','simulations|Bootstrap trials|integer',
    'target_status|Target status','gate_status|Gate status','passed|Passed|integer','reasons|Reasons',
    'as_of_utc|As of UTC'
)
$q1pRegistryColumns = @(
    'model_version|Model ID','kind|Kind','status|Status','is_active|Active|integer','trained_at_utc|Trained UTC',
    'training_start|Training start|date','training_end|Training end|date','training_cutoff|Cutoff|date',
    'games|Training games|integer','residual_games|Residual games','features|Features','alpha|Alpha|number',
    'feature_version|Feature version','parameters_sha256|Parameters SHA-256','reason|Reason'
)
# Added names the source columns introduced with robust pricing. A workbook saved before then has the formulas without
# them and the older anchors; Update-Q1PRobustPricing rebuilds it with its settings and typed inputs.
$q1pAddedMarket = @('fair_edge','ev_robust','bias','bias_s')
$q1pViews = @(
    @{Name='Q1PForecasts'; Sheet='Q1 Sources'; Anchor='A1'; File='q1_forecasts.csv'; Columns=$q1pForecastColumns;
      Added=@(@(foreach ($market in $q1pMarkets.Keys) { $q1pAddedMarket | ForEach-Object { "${market}_$_" } }) +
              @('pricing_method','bias_note'))},
    @{Name='Q1PScenarios'; Sheet='Q1 Sources'; Anchor='CH1'; File='q1_scenarios.csv'; Columns=$q1pScenarioColumns; Added=@()},
    @{Name='Q1PLadder'; Sheet='Q1 Sources'; Anchor='CU1'; File='q1_ladder.csv'; Columns=$q1pLadderColumns; Added=@()},
    @{Name='Q1PCorePlayers'; Sheet='Q1 Sources'; Anchor='DJ1'; File='q1_core_players.csv'; Columns=$q1pCoreColumns;
      Added=@()},
    @{Name='Q1PControlStatus'; Sheet='Q1 Sources'; Anchor='DW1'; File='q1_control_status.csv';
      Columns=@('item|Item','value|Value'); Added=@()},
    @{Name='Q1PPromotion'; Sheet='Q1 Model Comparison'; Anchor='A6'; File='q1_promotion.csv'; Columns=$q1pPromotionColumns;
      Added=@('stale_games')},
    @{Name='Q1PComparison'; Sheet='Q1 Model Comparison'; Anchor='X6'; File='q1_model_comparison.csv';
      Columns=$q1pComparisonColumns; Added=@('data_status','stale_games')},
    @{Name='Q1PRegistry'; Sheet='Model Registry'; Anchor='A5'; File='q1_model_registry.csv'; Columns=$q1pRegistryColumns;
      Added=@()},
    @{Name='Q1PJournal'; Sheet='Q1 Journal'; Anchor='A5'; File='q1_journal.csv'; Columns=$q1pJournalColumns;
      Added=@(@(foreach ($market in $q1pMarkets.Keys) {
                  @($q1pAddedMarket) + @('shadow_side','shadow_ev','shadow_tier') | ForEach-Object { "${market}_$_" }
              }) + @('pricing_method','shadow_method','bias_note'))},
    @{Name='Q1PPointEvaluation'; Sheet='Q1 Evaluation'; Anchor='A6'; File='q1_point_evaluation.csv';
      Columns=$q1pPointColumns; Added=@('data_status','stale_games')},
    @{Name='Q1PMarketEvaluation'; Sheet='Q1 Evaluation'; Anchor='AD6'; File='q1_market_evaluation.csv';
      Columns=$q1pMarketColumns; Added=@('data_status','method','stale_excluded')},
    @{Name='Q1PResults'; Sheet='Q1 Evaluation'; Anchor='BH6'; File='q1_results.csv'; Columns=$q1pResultColumns; Added=@()}
)
# The settings the workbook keeps on its Q1 Control Panel. A rebuild carries their saved values.
$q1pSettingNames = @('Q1PDefaultOdds','Q1PTierAEv','Q1PTierBEv','Q1PRequireConfirmed','Q1PBiasMinGames',
    'Q1PBiasCredibleLevel','Q1PPromotionMinGames','Q1PNonInferiorityMargin','Q1PSelectedModel','Q1POperationReason',
    'Q1PConflictId','Q1PConflictPreference')
$q1pInputHeaders = @('Fixture ID','NBA Date','Away','Home','Home Missing Core','Away Missing Core','Q1 Total Line',
    'Home Q1 Line','Away Q1 Line','Notes','Tipoff Poland','Status','Home Core Players','Away Core Players',
    'Stored Home Missing','Stored Away Missing','Stored Total Line','Stored Home Line','Stored Away Line','Tipoff UTC')
$q1pInputStored = @('stored_home_missing','stored_away_missing','stored_total_line','stored_home_line','stored_away_line')

# --- Fictional demo rows -----------------------------------------------------------------------------------------

$q1pDemoOdds = 1.85
$q1pDemoModel = @{source='ensemble'; base_model_version='Demo v4.1 ensemble'; q1_model_version='Demo Q1 B0';
    league_q1_share=0.2455}
# Fictional bucket offsets: a team's own missing core players lower its Q1 points; the opponent's raise them a little.
$q1pDemoOwn = @{'0'=0.0; '1'=-0.36; '2+'=-0.83}
$q1pDemoOpponent = @{'0'=0.0; '1'=0.10; '2+'=0.15}
$q1pDemoScale = @{total=5.0; home=3.6; away=3.6}
$q1pDemoPush = @{total=0.045; home=0.065; away=0.065}
# The fictional shadow Challenger: its own 0/0 base per game and its own additive bucket effects.
$q1pDemoChallenger = 'Demo Q1 Ridge'
$q1pDemoChallengerOwn = @{'0'=0.0; '1'=-0.42; '2+'=-0.95}
$q1pDemoChallengerOpponent = @{'0'=0.0; '1'=0.06; '2+'=0.12}

# Fictional bias SDs. The demo shows both effects of an uncertain bias: SYNTH-01 total drops from A to B, SYNTH-03 away
# from B to PASS, and SYNTH-04 total keeps A on EV robust but stays capped at PASS by its unconfirmed flags.
$q1pDemoBiasSd = @{total=0.25; home=0.20; away=0.20}

function Get-Q1PDemoCurve([string]$Market, [double]$Line, [double]$Fair) {
    # A smooth fictional curve around the fair line; whole-number lines carry a push probability.
    $push = if ($Line % 1 -eq 0) { $q1pDemoPush[$Market] } else { 0.0 }
    $over = 1 / (1 + [Math]::Exp(($Line - $Fair) / $q1pDemoScale[$Market]))
    $pOver = [Math]::Round($over * (1 - $push), 4)
    $pUnder = [Math]::Round((1 - $over) * (1 - $push), 4)
    return @{p_over=$pOver; p_under=$pUnder; p_push=$push; OVER=($pOver * $q1pDemoOdds - (1 - $push));
        UNDER=($pUnder * $q1pDemoOdds - (1 - $push))}
}

function Get-Q1PDemoTier([double]$Ev, [bool]$Confirmed) {
    $tier = if ($Ev -ge 0.05) { 'A' } elseif ($Ev -ge 0.02) { 'B' } else { 'PASS' }
    $reason = if ($tier -eq 'PASS') { 'EV below tier B' } else { "EV meets tier $tier" }
    if ($tier -ne 'PASS' -and !$Confirmed) { return @('PASS', "Tier $tier EV, but both missing-core flags are not entered") }
    return @($tier, $reason)
}

function Get-Q1PDemoPrice([string]$Market, [double]$Line, [double]$Forecast, [double]$Fair, [bool]$Confirmed) {
    # EV robust is the lower EV of the chosen side with the fair line at the ends of the 90% bias interval.
    $curve = Get-Q1PDemoCurve $Market $Line $Fair
    $side = if ($curve.OVER -gt $curve.UNDER) { 'OVER' } else { 'UNDER' }
    $chosen = if ($side -eq 'OVER') { $curve.p_over } else { $curve.p_under }
    $ev = [Math]::Round($curve[$side], 4)
    $spread = 1.6449 * $q1pDemoBiasSd[$Market]
    $robust = [Math]::Round([Math]::Min((Get-Q1PDemoCurve $Market $Line ($Fair - $spread))[$side],
        (Get-Q1PDemoCurve $Market $Line ($Fair + $spread))[$side]), 4)
    $tier, $reason = Get-Q1PDemoTier $robust $Confirmed
    $shadowTier, $null = Get-Q1PDemoTier $ev $Confirmed
    return @{line=$Line; odds=$q1pDemoOdds; forecast=$Forecast; edge=[Math]::Round($Forecast - $Line, 2);
        fair_edge=[Math]::Round($Fair - $Line, 2); p_over=$curve.p_over; p_under=$curve.p_under; p_push=$curve.p_push;
        side=$side; ev=$ev; ev_robust=$robust; min_odds=[Math]::Round((1 - $curve.p_push) / $chosen, 4); fair_line=$Fair;
        bias=[Math]::Round($Fair - $Forecast, 2); bias_s=$q1pDemoBiasSd[$Market]; tier=$tier; tier_reason=$reason;
        shadow_side=$side; shadow_ev=$ev; shadow_tier=$shadowTier}
}

function Get-Q1PFlagStatus($HomeFlag, $AwayFlag) {
    if ($null -ne $HomeFlag -and $null -ne $AwayFlag) { return 'confirmed' }
    if ($null -ne $HomeFlag -or $null -ne $AwayFlag) { return 'partial' }
    return 'unconfirmed'
}

function Get-Q1PDemoRidge($Game, [string]$HomeFlag, [string]$AwayFlag) {
    $homeQ1 = [Math]::Round($Game.challenger[0] + $q1pDemoChallengerOwn[$HomeFlag] + $q1pDemoChallengerOpponent[$AwayFlag], 2)
    $awayQ1 = [Math]::Round($Game.challenger[1] + $q1pDemoChallengerOwn[$AwayFlag] + $q1pDemoChallengerOpponent[$HomeFlag], 2)
    return @{home=$homeQ1; away=$awayQ1; total=[Math]::Round($homeQ1 + $awayQ1, 2)}
}

function Get-Q1PDemoGames {
    # Lines map a market to @(line, fictional fair line). Finals map a source to @(home Q1, away Q1).
    $games = @(
        @{fixture_id='SYNTH-01'; challenger=@(27.6,27.9); game_date='2026-01-15'; away_team_id='NYK'; home_team_id='BOS'
          tipoff='2026-01-15T23:30:00+00:00'; issued='2026-01-15T15:00:00+00:00'; recorded='2026-01-15T16:05:00+00:00'
          b0_home=28.0; b0_away=27.4; home_missing='1'; away_missing='0'; late=$false
          lines=@{total=@(53.5,55.0); home=@(27.5,27.4)}; balldontlie=@(30,27); espn=$null
          notes='Fictional flags and lines'},
        @{fixture_id='SYNTH-04'; challenger=@(26.4,26.8); game_date='2026-01-15'; away_team_id='MIA'; home_team_id='CHI'
          tipoff='2026-01-15T23:30:00+00:00'; issued='2026-01-15T15:00:00+00:00'; recorded='2026-01-15T15:40:00+00:00'
          b0_home=27.0; b0_away=26.2; home_missing=$null; away_missing=$null; late=$false
          lines=@{total=@(51.0,53.0)}; balldontlie=$null; espn=$null; notes='Fictional line without flags'},
        @{fixture_id='SYNTH-02'; challenger=@(28.9,27.7); game_date='2026-01-16'; away_team_id='GSW'; home_team_id='LAL'
          tipoff='2026-01-16T23:30:00+00:00'; issued='2026-01-16T15:00:00+00:00'; recorded='2026-01-16T23:45:00+00:00'
          b0_home=28.6; b0_away=28.1; home_missing='0'; away_missing='0'; late=$true
          lines=@{total=@(56.5,$null)}; balldontlie=@(26,29); espn=@(26,29); notes='Fictional late input'},
        @{fixture_id='SYNTH-03'; challenger=@(28.0,27.5); game_date='2026-01-17'; away_team_id='DAL'; home_team_id='DEN'
          tipoff='2026-01-17T23:30:00+00:00'; issued='2026-01-17T15:00:00+00:00'; recorded='2026-01-17T15:30:00+00:00'
          b0_home=28.3; b0_away=27.2; home_missing='0'; away_missing='2+'; late=$false
          lines=@{away=@(25.5,26.4)}; balldontlie=@(29,24); espn=@(29,25); notes='Fictional flags'}
    )
    foreach ($game in $games) {
        $game.matchup = '{0} @ {1}' -f $game.away_team_id,$game.home_team_id
        $game.input_status = Get-Q1PFlagStatus $game.home_missing $game.away_missing
        $confirmed = $game.input_status -eq 'confirmed' -and !$game.late
        # A late input never produces a B0+offsets forecast, so the issued one with blank flags stays shown.
        $game.forecast_home_missing = if ($game.late) { $null } else { $game.home_missing }
        $game.forecast_away_missing = if ($game.late) { $null } else { $game.away_missing }
        $game.flag_status = Get-Q1PFlagStatus $game.forecast_home_missing $game.forecast_away_missing
        $homeShift = 0.0
        $awayShift = 0.0
        if ($null -ne $game.forecast_home_missing -and $null -ne $game.forecast_away_missing) {
            $homeShift = $q1pDemoOwn[$game.home_missing] + $q1pDemoOpponent[$game.away_missing]
            $awayShift = $q1pDemoOwn[$game.away_missing] + $q1pDemoOpponent[$game.home_missing]
        }
        $game.b0 = @{home=$game.b0_home; away=$game.b0_away; total=[Math]::Round($game.b0_home + $game.b0_away, 2)}
        $game.offsets = @{home=[Math]::Round($game.b0_home + $homeShift, 2); away=[Math]::Round($game.b0_away + $awayShift, 2)}
        $game.offsets.total = [Math]::Round($game.offsets.home + $game.offsets.away, 2)
        # The Challenger treats a blank flag as 0, like B0 + offsets, and uses the flags of the issued forecast.
        $homeFlag = if ($null -ne $game.forecast_home_missing) { $game.forecast_home_missing } else { '0' }
        $awayFlag = if ($null -ne $game.forecast_away_missing) { $game.forecast_away_missing } else { '0' }
        $game.ridge = Get-Q1PDemoRidge $game $homeFlag $awayFlag
        $game.priced_variant = if ($confirmed) { 'b0_offsets' } else { 'b0' }
        $priced = if ($confirmed) { $game.offsets } else { $game.b0 }
        $game.status = if ($game.late) { 'Recorded at or after tipoff' } else { 'Priced' }
        $game.accepted = $null
        $api = $game.balldontlie
        $espn = $game.espn
        if ($api -and $espn -and ($api[0] -ne $espn[0] -or $api[1] -ne $espn[1])) {
            $game.conflict_id = 'demo-q1-conflict-' + $game.fixture_id
        } elseif ($api -or $espn) {
            $chosen = if ($api) { $api } else { $espn }
            $label = if ($api -and $espn) { 'Confirmed' } elseif ($api) { 'BALLDONTLIE only' } else { 'ESPN only' }
            $game.accepted = @{home=$chosen[0]; away=$chosen[1]; total=$chosen[0] + $chosen[1]; status=$label}
        }
        $game.markets = @{}
        foreach ($market in $q1pMarkets.Keys) {
            if (!$game.lines.ContainsKey($market)) { continue }
            $line, $fair = $game.lines[$market]
            if ($game.late) {
                $game.markets[$market] = @{line=$line; odds=$q1pDemoOdds; tier='PASS'; tier_reason='Recorded at or after tipoff'}
                continue
            }
            $price = Get-Q1PDemoPrice $market $line $priced[$market] $fair $confirmed
            if ($game.accepted) {
                $actual = $game.accepted[$market]
                $price.actual = $actual
                if ($actual -eq $line) { $price.result = 'PUSH'; $price.profit = 0.0 }
                elseif (($actual -gt $line) -eq ($price.side -eq 'OVER')) {
                    $price.result = 'WIN'; $price.profit = [Math]::Round($q1pDemoOdds - 1, 2)
                } else { $price.result = 'LOSS'; $price.profit = -1.0 }
            }
            $game.markets[$market] = $price
        }
        $game
    }
}

function Get-Q1PDemoInputStatus($Game) {
    if ($Game.late) { return 'Late input stored (r1)' }
    $homeFlag = if ($null -ne $Game.home_missing) { $Game.home_missing } else { '?' }
    $awayFlag = if ($null -ne $Game.away_missing) { $Game.away_missing } else { '?' }
    $tiers = @(foreach ($market in $q1pMarkets.Keys) {
        if ($Game.markets.ContainsKey($market)) { '{0} {1}' -f $market,$Game.markets[$market].tier }
    })
    $status = 'Stored r1: flags {0}/{1} {2}' -f $homeFlag,$awayFlag,$Game.input_status
    if ($tiers.Count) { $status += '; ' + ($tiers -join ', ') }
    return $status
}

function New-Q1PDemoForecasts {
    @{row_type='status'; game_date='2026-01-15'; message='Fictional Q1 forecasts for the demo fixtures.'}
    foreach ($game in Get-Q1PDemoGames) {
        $row = @{
            row_type='game'; game_date=$game.game_date; fixture_id=$game.fixture_id; matchup=$game.matchup
            away_team_id=$game.away_team_id; home_team_id=$game.home_team_id; tipoff_utc=$game.tipoff
            tipoff_pl=(ConvertTo-V41DemoPoland $game.tipoff); b0_home=$game.b0.home; b0_away=$game.b0.away
            b0_total=$game.b0.total; offsets_home=$game.offsets.home; offsets_away=$game.offsets.away
            offsets_total=$game.offsets.total; home_missing=$game.forecast_home_missing
            away_missing=$game.forecast_away_missing; flag_status=$game.flag_status; input_revision=1
            priced_variant=$game.priced_variant; signal_status=$(if ($game.late) { 'Late input' } else { $game.status })
            forecast_issued_pl=(ConvertTo-V41DemoPoland $game.issued); active_q1_model='B0'
            challenger_model_version=$q1pDemoChallenger; challenger_home=$game.ridge.home
            challenger_away=$game.ridge.away; challenger_total=$game.ridge.total; challenger_flag_status=$game.flag_status
            challenger_issued_pl=(ConvertTo-V41DemoPoland $game.issued)
        }
        foreach ($market in $game.markets.Keys) {
            $row[('challenger_{0}_edge' -f $market)] = [Math]::Round($game.ridge[$market] - $game.markets[$market].line, 2)
        }
        foreach ($key in $q1pDemoModel.Keys) { $row[$key] = $q1pDemoModel[$key] }
        foreach ($market in $game.markets.Keys) {
            foreach ($name in @('line','edge','fair_edge','p_over','p_push','side','ev','ev_robust','min_odds','fair_line',
                                'bias','bias_s','tier','result')) {
                $row[('{0}_{1}' -f $market,$name)] = $game.markets[$market][$name]
            }
        }
        if (!$game.late) { $row.pricing_method = 'Robust bias v1' }
        if ($game.accepted) {
            $row.actual_home_q1 = $game.accepted.home
            $row.actual_away_q1 = $game.accepted.away
            $row.actual_total_q1 = $game.accepted.total
            $row.q1_result_status = $game.accepted.status
        }
        $row
    }
}

function New-Q1PDemoScenarios {
    foreach ($game in Get-Q1PDemoGames) {
        foreach ($homeFlag in @('0','1','2+')) {
            foreach ($awayFlag in @('0','1','2+')) {
                $homeShift = $q1pDemoOwn[$homeFlag] + $q1pDemoOpponent[$awayFlag]
                $awayShift = $q1pDemoOwn[$awayFlag] + $q1pDemoOpponent[$homeFlag]
                $entered = !$game.late -and $game.home_missing -ceq $homeFlag -and $game.away_missing -ceq $awayFlag
                $identity = @{fixture_id=$game.fixture_id; game_date=$game.game_date; matchup=$game.matchup
                  home_missing=$homeFlag; away_missing=$awayFlag; entered=$(if ($entered) { 'Yes' } else { $null })}
                $offsets = @{model='B0+offsets'; home_q1=[Math]::Round($game.b0.home + $homeShift, 2)
                  away_q1=[Math]::Round($game.b0.away + $awayShift, 2)
                  total_q1=[Math]::Round($game.b0.total + $homeShift + $awayShift, 2); source=$q1pDemoModel.source
                  q1_model_version=$q1pDemoModel.q1_model_version}
                $ridge = Get-Q1PDemoRidge $game $homeFlag $awayFlag
                $challenger = @{model='Challenger'; home_q1=$ridge.home; away_q1=$ridge.away; total_q1=$ridge.total
                  source='standalone'; q1_model_version=$q1pDemoChallenger}
                foreach ($part in @($offsets, $challenger)) {
                    foreach ($key in $identity.Keys) { $part[$key] = $identity[$key] }
                    $part
                }
            }
        }
    }
}

function New-Q1PDemoLadder {
    foreach ($game in Get-Q1PDemoGames) {
        if ($game.late) { continue }
        foreach ($market in $q1pMarkets.Keys) {
            if (!$game.markets.ContainsKey($market)) { continue }
            $entry = $game.markets[$market]
            $center = [Math]::Floor($entry.fair_line * 2 + 0.5) / 2
            foreach ($offset in -3..3) {
                $line = $center + $offset
                $price = Get-Q1PDemoPrice $market $line $entry.forecast $entry.fair_line $true
                @{fixture_id=$game.fixture_id; game_date=$game.game_date; matchup=$game.matchup
                  market=$q1pMarketLabels[$market]; offset=$offset; line=$line
                  p_over=$price.p_over; p_under=$price.p_under; p_push=$price.p_push
                  min_odds_over=[Math]::Round((1 - $price.p_push) / $price.p_over, 4)
                  min_odds_under=[Math]::Round((1 - $price.p_push) / $price.p_under, 4); fair_line=$entry.fair_line
                  entered_line=$entry.line; priced_variant=$game.priced_variant}
            }
        }
    }
}

function New-Q1PDemoCore {
    $minutes = @(34.6,33.1,31.8,29.5,27.2)
    foreach ($game in Get-Q1PDemoGames) {
        foreach ($side in @('away','home')) {
            $team = $game[$side + '_team_id']
            for ($rank = 1; $rank -le 5; $rank++) {
                @{fixture_id=$game.fixture_id; game_date=$game.game_date; side=$side; team_id=$team; rank=$rank
                  athlete_name=('{0} Player {1}' -f $team,[char](64 + $rank)); window_minutes=$minutes[$rank - 1]
                  window_games=10; window_start='2025-12-20'; window_end='2026-01-14'; core_source='current season'
                  boxes_through='2026-01-14'}
            }
        }
    }
}

function Get-Q1PDemoCoreNames($Game, [string]$Side) {
    $team = $Game[$Side + '_team_id']
    return ((1..5) | ForEach-Object { '{0} Player {1}' -f $team,[char](64 + $_) }) -join ', '
}

function New-Q1PDemoJournal {
    $rows = foreach ($game in Get-Q1PDemoGames) {
        $row = @{
            fixture_id=$game.fixture_id; game_date=$game.game_date; away_team_id=$game.away_team_id
            home_team_id=$game.home_team_id; tipoff_pl=(ConvertTo-V41DemoPoland $game.tipoff); revision=1
            recorded_pl=(ConvertTo-V41DemoPoland $game.recorded); reason='new'
            late=$(if ($game.late) { 'Yes' } else { 'No' }); home_missing=$game.home_missing
            away_missing=$game.away_missing; flag_status=$game.input_status; odds=$q1pDemoOdds; status=$game.status
            priced_variant=$game.priced_variant; forecast_issued_pl=(ConvertTo-V41DemoPoland $game.issued)
            b0_total=$game.b0.total; offsets_total=$(if ($game.late) { $null } else { $game.offsets.total })
            notes=$game.notes; input_id=('demo-q1-{0}-r1' -f $game.fixture_id)
        }
        foreach ($key in $q1pDemoModel.Keys) { if ($key -ne 'league_q1_share') { $row[$key] = $q1pDemoModel[$key] } }
        foreach ($market in $game.markets.Keys) {
            foreach ($field in $q1pJournalFields) {
                $name = ($field -split '\|')[0]
                $row[('{0}_{1}' -f $market,$name)] = $game.markets[$market][$name]
            }
        }
        if (!$game.late) {
            $row.pricing_method = 'Robust bias v1'
            $row.shadow_method = 'Calibration median'
        }
        if ($game.late) {
            $row.used_in_evaluation = 'No'
            $row.evaluation_note = 'Recorded at or after tipoff'
        } elseif ($game.accepted) {
            $row.used_in_evaluation = 'Yes'
            $row.evaluation_note = 'Settled'
        } else {
            $row.used_in_evaluation = 'No'
            $row.evaluation_note = 'Awaiting Q1 result'
        }
        $row
    }
    $rows | Sort-Object -Property @{Expression={ $_.recorded_pl }; Descending=$true}
}

function New-Q1PDemoResults {
    $rows = foreach ($game in Get-Q1PDemoGames) {
        if (!$game.balldontlie -and !$game.espn) { continue }
        $row = @{fixture_id=$game.fixture_id; game_date=$game.game_date; matchup=$game.matchup
            tipoff_pl=(ConvertTo-V41DemoPoland $game.tipoff)}
        if ($game.balldontlie) {
            $row.balldontlie_home_q1 = $game.balldontlie[0]
            $row.balldontlie_away_q1 = $game.balldontlie[1]
        }
        if ($game.espn) {
            $row.espn_home_q1 = $game.espn[0]
            $row.espn_away_q1 = $game.espn[1]
        }
        if ($game.accepted) {
            $row.home_q1 = $game.accepted.home
            $row.away_q1 = $game.accepted.away
            $row.total_q1 = $game.accepted.total
            $row.q1_status = $game.accepted.status
        } else {
            $row.q1_status = 'Open conflict'
            $row.conflict_id = $game.conflict_id
        }
        $row
    }
    $rows | Sort-Object -Property @{Expression={ $_.game_date }; Descending=$true},@{Expression={ $_.fixture_id }}
}

function New-Q1PDemoPoints {
    # Scored on SYNTH-01 (flags 1/0, typed total and home lines) and SYNTH-02 (late input, so unconfirmed flags).
    $stamp = '2026-01-18T09:00:00+00:00'
    $rows = @(
        @{flag_group='All'; target='total'; games=2; observations=2; b0_mae=1.65; b0_rmse=1.6508; b0_mse=2.725;
          b0_mean_error=-0.05; offsets_mae=1.78; offsets_rmse=1.7818; offsets_mse=3.1748; offsets_mean_error=0.08;
          line_observations=1; line_mae=3.5; line_rmse=3.5; line_mse=12.25; line_mean_error=3.5; b0_mae_line_games=1.6;
          b0_rmse_line_games=1.6; b0_mse_line_games=2.56; offsets_mae_line_games=1.86; offsets_rmse_line_games=1.86;
          offsets_mse_line_games=3.4596; sample_note='Small sample: 2'},
        @{flag_group='All'; target='team'; games=2; observations=4; b0_mae=1.475; b0_rmse=1.7125; b0_mse=2.9325;
          b0_mean_error=-0.025; offsets_mae=1.59; offsets_rmse=1.8296; offsets_mse=3.3474; offsets_mean_error=0.04;
          line_observations=1; line_mae=2.5; line_rmse=2.5; line_mse=6.25; line_mean_error=2.5; b0_mae_line_games=2.0;
          b0_rmse_line_games=2.0; b0_mse_line_games=4.0; offsets_mae_line_games=2.36; offsets_rmse_line_games=2.36;
          offsets_mse_line_games=5.5696; sample_note='Small sample: 2'},
        @{flag_group='All'; target='home'; games=2; observations=2; b0_mae=2.3; b0_rmse=2.3195; b0_mse=5.38;
          b0_mean_error=-0.3; offsets_mae=2.48; offsets_rmse=2.4829; offsets_mse=6.1648; offsets_mean_error=-0.12;
          line_observations=1; line_mae=2.5; line_rmse=2.5; line_mse=6.25; line_mean_error=2.5; b0_mae_line_games=2.0;
          b0_rmse_line_games=2.0; b0_mse_line_games=4.0; offsets_mae_line_games=2.36; offsets_rmse_line_games=2.36;
          offsets_mse_line_games=5.5696; sample_note='Small sample: 2'},
        @{flag_group='All'; target='away'; games=2; observations=2; b0_mae=0.65; b0_rmse=0.6964; b0_mse=0.485;
          b0_mean_error=0.25; offsets_mae=0.7; offsets_rmse=0.728; offsets_mse=0.53; offsets_mean_error=0.2;
          line_observations=0; sample_note='Small sample: 2'},
        @{flag_group='0/0'; target='total'; games=0; observations=0; line_observations=0; sample_note='Small sample: 0'},
        @{flag_group='Any absence'; target='total'; games=1; observations=1; b0_mae=1.6; b0_rmse=1.6; b0_mse=2.56;
          b0_mean_error=1.6; offsets_mae=1.86; offsets_rmse=1.86; offsets_mse=3.4596; offsets_mean_error=1.86;
          line_observations=1; line_mae=3.5; line_rmse=3.5; line_mse=12.25; line_mean_error=3.5; b0_mae_line_games=1.6;
          b0_rmse_line_games=1.6; b0_mse_line_games=2.56; offsets_mae_line_games=1.86; offsets_rmse_line_games=1.86;
          offsets_mse_line_games=3.4596; sample_note='Small sample: 1'},
        @{flag_group='Unconfirmed'; target='total'; games=1; observations=1; b0_mae=1.7; b0_rmse=1.7; b0_mse=2.89;
          b0_mean_error=-1.7; offsets_mae=1.7; offsets_rmse=1.7; offsets_mse=2.89; offsets_mean_error=-1.7;
          line_observations=0; sample_note='Small sample: 1'}
    )
    foreach ($row in $rows) {
        $row.data_status = 'Fresh'
        $row.window = 'all'
        $row.stale_games = 0
        $row.as_of_utc = $stamp
        $row
    }
}

function New-Q1PDemoMarkets {
    # Settled: SYNTH-01 total (tier A, WIN) and home (PASS, LOSS). Pending: SYNTH-04 total and SYNTH-03 away.
    $stamp = '2026-01-18T09:00:00+00:00'
    $win = @{settled=1; wins=1; losses=0; pushes=0; hit_rate=1.0; hit_rate_low95=0.2065; hit_rate_high95=1.0;
        profit_units=0.85; roi=0.85; mean_odds=1.85; probability_lines=1; brier_over=0.1811; brier_baseline=0.25;
        log_loss_over=0.5544; log_loss_baseline=0.6931; sample_note='Small sample: 1'}
    $loss = @{settled=1; wins=0; losses=1; pushes=0; hit_rate=0.0; hit_rate_low95=0.0; hit_rate_high95=0.7935;
        profit_units=-1.0; roi=-1.0; mean_odds=1.85; probability_lines=1; brier_over=0.257; brier_baseline=0.25;
        log_loss_over=0.707; log_loss_baseline=0.6931; sample_note='Small sample: 1'}
    $both = @{settled=2; wins=1; losses=1; pushes=0; hit_rate=0.5; hit_rate_low95=0.0945; hit_rate_high95=0.9055;
        profit_units=-0.15; roi=-0.075; mean_odds=1.85; probability_lines=2; brier_over=0.219; brier_baseline=0.25;
        log_loss_over=0.6307; log_loss_baseline=0.6931; sample_note='Small sample: 2'}
    $none = @{settled=0; wins=0; losses=0; pushes=0; profit_units=0.0; probability_lines=0; sample_note='Small sample: 0'}
    # As recorded and Robust bias v1 tiers: SYNTH-01 total is B on EV robust; the other three lines are PASS.
    $robust = @(
        @(@{segment='All lines'; lines=4; pending=2}, $both), @(@{segment='A'; lines=0; pending=0}, $none),
        @(@{segment='B'; lines=1; pending=0}, $win), @(@{segment='A+B'; lines=1; pending=0}, $win),
        @(@{segment='PASS'; lines=3; pending=2}, $loss)
    )
    # Calibration median tiers on the same lines: SYNTH-01 total A, SYNTH-03 away B.
    $previous = @(
        @(@{segment='All lines'; lines=4; pending=2}, $both), @(@{segment='A'; lines=1; pending=0}, $win),
        @(@{segment='B'; lines=1; pending=1}, $none), @(@{segment='A+B'; lines=2; pending=1}, $win),
        @(@{segment='PASS'; lines=2; pending=1}, $loss)
    )
    $groups = @(
        @(@{market='Total'; flag_group='All'; segment='All lines'; lines=2; pending=1}, $win),
        @(@{market='Team'; flag_group='All'; segment='All lines'; lines=2; pending=1}, $loss),
        @(@{market='All'; flag_group='Any absence'; segment='All lines'; lines=3; pending=1}, $both),
        @(@{market='All'; flag_group='Unconfirmed'; segment='All lines'; lines=1; pending=1}, $none)
    )
    $sets = @(
        @{method='As recorded'; rows=(@($robust) + @($groups)); counts=$true},
        @{method='Robust bias v1'; rows=$robust; counts=$false},
        @{method='Calibration median'; rows=$previous; counts=$false}
    )
    foreach ($set in $sets) {
        foreach ($pair in $set.rows) {
            $row = @{data_status='Fresh'; method=$set.method; window='all'; market='All'; flag_group='All';
                no_forecast=0; as_of_utc=$stamp}
            foreach ($part in $pair) { foreach ($key in $part.Keys) { $row[$key] = $part[$key] } }
            if ($set.counts) { $row.stale_excluded = 0 }
            if ($set.counts -and $row.market -eq 'All' -and $row.flag_group -eq 'All' -and $row.segment -eq 'All lines') {
                $row.late_excluded = 1
                $row.identity_excluded = 0
            }
            $row
        }
    }
}

function New-Q1PDemoComparison {
    # The same settled games as New-Q1PDemoPoints (SYNTH-01 and SYNTH-02), with the fictional Challenger added.
    $stamp = '2026-01-18T09:00:00+00:00'
    $rows = @(
        @{target='total'; observations=2; b0=@(1.65,1.6508,2.725,-0.05); offsets=@(1.78,1.7818,3.1748,0.08)
          challenger=@(1.73,1.7349,3.0098,0.13); line=@(1,3.5,3.5,12.25,3.5); onLine=@(@(1.6,1.6,2.56),@(1.86,1.86,3.4596),@(1.86,1.86,3.4596))},
        @{target='team'; observations=4; b0=@(1.475,1.7125,2.9325,-0.025); offsets=@(1.59,1.8296,3.3474,0.04)
          challenger=@(1.995,2.178,4.7435,0.065); line=@(1,2.5,2.5,6.25,2.5); onLine=@(@(2.0,2.0,4.0),@(2.36,2.36,5.5696),@(2.82,2.82,7.9524))},
        @{target='home'; observations=2; b0=@(2.3,2.3195,5.38,-0.3); offsets=@(2.48,2.4829,6.1648,-0.12)
          challenger=@(2.86,2.8603,8.1812,-0.04); line=@(1,2.5,2.5,6.25,2.5); onLine=@(@(2.0,2.0,4.0),@(2.36,2.36,5.5696),@(2.82,2.82,7.9524))},
        @{target='away'; observations=2; b0=@(0.65,0.6964,0.485,0.25); offsets=@(0.7,0.728,0.53,0.2)
          challenger=@(1.13,1.1427,1.3058,0.17); line=@(0); onLine=$null}
    )
    foreach ($item in $rows) {
        $row = @{data_status='Fresh'; window='all'; flag_group='All'; target=$item.target; games=2; stale_games=0
            observations=$item.observations
            line_observations=$item.line[0]; challenger_versions=$q1pDemoChallenger; sample_note='Small sample: 2'
            as_of_utc=$stamp}
        $index = 0
        foreach ($model in $q1pModelNames.Keys) {
            $values = $item[$model]
            $row["${model}_mae"], $row["${model}_rmse"], $row["${model}_mse"], $row["${model}_mean_error"] = $values
            if ($item.onLine) {
                $row["${model}_mae_line_games"], $row["${model}_rmse_line_games"], $row["${model}_mse_line_games"] = $item.onLine[$index]
            }
            $index++
        }
        if ($item.line[0]) { $null, $row.line_mae, $row.line_rmse, $row.line_mse, $row.line_mean_error = $item.line }
        $row
    }
}

function New-Q1PDemoPromotion {
    # Two shared games fall far short of N, so the fictional gate reports insufficient games.
    $stamp = '2026-01-18T09:00:00+00:00'
    $reasons = 'Mean team Q1 MAE: 2 games, need 300; Q1 total MAE: 2 games, need 300'
    foreach ($item in @(@('team',1.995,1.59), @('total',1.73,1.78))) {
        $target, $challenger, $active = $item
        @{challenger_model_version=$q1pDemoChallenger; training_cutoff='2026-01-10'; active_model='B0'; target=$target
          games=2; stale_games=0; blocks=1; min_games=300; min_blocks=8; margin=0.05; challenger_mae=$challenger; active_mae=$active
          point_difference=[Math]::Round($challenger - $active, 4); block_days=14; simulations=2000
          target_status='Insufficient games'; gate_status='Insufficient games'; passed=0; reasons=$reasons
          as_of_utc=$stamp}
    }
}

function New-Q1PDemoRegistry {
    @{model_version=$q1pDemoModel.q1_model_version; kind='B0'; status='Q1 Champion'; is_active=1
      trained_at_utc='2026-01-11T08:00:00+00:00'; training_start='2019-10-22'; training_end='2026-01-10'
      training_cutoff='2026-01-10'; games=8000; residual_games='ensemble 1900, fallback_v3 5000'
      features='league Q1 share x base points; own and opponent missing-core buckets'; reason='Fictional demo model'}
    @{model_version=$q1pDemoChallenger; kind='Ridge Challenger'; status='Q1 challenger (shadow)'; is_active=0
      trained_at_utc='2026-01-11T08:05:00+00:00'; training_start='2019-10-22'; training_end='2026-01-10'
      training_cutoff='2026-01-10'; games=8000; residual_games='2600'; features='both_abs_bucket'; alpha=1000
      feature_version='demo'; reason='Fictional demo model'}
}

$q1pStatusItems = @('Last Q1 Operation','Operation Status','Message','Active Q1 Model','B0 Model','Q1 Challenger',
    'Q1 Status','Q1 Forecasts On Slate','Q1 Fallback Forecasts','Challenger Forecasts On Slate','Q1 Inputs Recorded',
    'Q1 Input Issues','Q1 Inputs With Stale Forecasts','Settled Q1 Lines','Q1 Result Conflicts',
    'Core Lists Through NBA Date','Team Box Score Freshness','Common Q1 Games Scored','Q1 Gate Status')

function New-Q1PDemoControlStatus {
    $values = @('Evaluate Q1 Models','Success','2 common Q1 games scored. Gate: Insufficient games (N 300, M 0.05)','B0',
        $q1pDemoModel.q1_model_version,$q1pDemoChallenger,'Ready','2','0','2','4','0','0','2','1','2026-01-14','Fresh',
        '2','Insufficient games')
    for ($i = 0; $i -lt $q1pStatusItems.Count; $i++) { @{item=$q1pStatusItems[$i]; value=$values[$i]} }
}

# --- Queries -----------------------------------------------------------------------------------------------------

function Get-Q1PQuery($View, [string]$ExportsPath) {
    $path = ''
    if ($ExportsPath) {
        $path = Get-V32Path (Join-Path $ExportsPath $View.File)
        if ($path -notmatch '^[A-Za-z]:[\\/]') { throw 'Q1 exports must reside on a local drive.' }
    }
    $formula = Get-V32Query $View $path
    if ($path) {
        # A first build can precede the first Q1 update. A present but invalid CSV still fails validation.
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
        $rows = @(switch ($View.Name) {
            'Q1PForecasts' { New-Q1PDemoForecasts }
            'Q1PScenarios' { New-Q1PDemoScenarios }
            'Q1PLadder' { New-Q1PDemoLadder }
            'Q1PCorePlayers' { New-Q1PDemoCore }
            'Q1PJournal' { New-Q1PDemoJournal }
            'Q1PPointEvaluation' { New-Q1PDemoPoints }
            'Q1PMarketEvaluation' { New-Q1PDemoMarkets }
            'Q1PResults' { New-Q1PDemoResults }
            'Q1PControlStatus' { New-Q1PDemoControlStatus }
            'Q1PPromotion' { New-Q1PDemoPromotion }
            'Q1PComparison' { New-Q1PDemoComparison }
            'Q1PRegistry' { New-Q1PDemoRegistry }
        })
        $formula = $formula.Replace('Raw = if Path = "" then Empty else',
            ('Raw = if Path = "" then ' + (Get-V40DemoExpression $View $rows) + ' else'))
    }
    return $formula
}

function Get-Q1PLayout($Book, [string]$ExportsPath) {
    # Current when every saved query matches, Legacy when every one matches the layout before robust pricing.
    $current = $true
    $legacy = $true
    foreach ($view in $q1pViews) {
        $saved = Get-V32FormulaHash $Book.Queries.Item($view.Name).Formula
        if ($saved -cne (Get-V32FormulaHash (Get-Q1PQuery $view $ExportsPath))) { $current = $false }
        if ($saved -cne (Get-V32FormulaHash (Get-Q1PQuery (Get-V41LegacyView $view) $ExportsPath))) { $legacy = $false }
    }
    if ($current) { return 'Current' }
    if ($legacy) { return 'Legacy' }
    return 'Changed'
}

function Read-Q1PSavedInputs($Book) {
    # The saved settings and every Q1 Inputs row of this workbook, as values for Write-Q1PCarriedInputs.
    $table = $Book.Worksheets.Item('Q1 Inputs').ListObjects.Item('Q1PInputs')
    Assert-Q1PTable $table
    $names = @($Book.Names | ForEach-Object { $_.Name })
    $settings = [ordered]@{}
    foreach ($name in $q1pSettingNames) {
        if ($name -cin $names) { $settings[$name] = $Book.Names.Item($name).RefersToRange.Value2 }
    }
    $rows = New-Object Collections.ArrayList
    if ([string]$table.DataBodyRange.Cells.Item(1,1).Value2) {
        for ($index = 1; $index -le $table.ListRows.Count; $index++) {
            $values = $table.ListRows.Item($index).Range.Value2
            $row = New-Object object[] $q1pInputHeaders.Count
            for ($column = 1; $column -le $q1pInputHeaders.Count; $column++) { $row[$column - 1] = $values[1,$column] }
            $null = $rows.Add($row)
        }
    }
    return @{Settings=$settings; Rows=$rows}
}

function Refresh-Q1PWorkbook($Book, [string]$ExportsPath) {
    foreach ($view in $q1pViews) {
        $query = $Book.Queries.Item($view.Name)
        if ((Get-V32FormulaHash $query.Formula) -cne (Get-V32FormulaHash (Get-Q1PQuery $view $ExportsPath))) {
            throw ('The saved Power Query formula has changed for ' + $view.Name + '.')
        }
        Invoke-V32Refresh ($Book.Worksheets.Item($view.Sheet).ListObjects.Item($view.Name)) $view.Name
    }
}

# --- Q1 Inputs ---------------------------------------------------------------------------------------------------

function Assert-Q1PTable($Table) {
    if ($Table.ListColumns.Count -ne $q1pInputHeaders.Count) { throw 'Q1 Inputs has an unexpected table layout.' }
    for ($i = 0; $i -lt $q1pInputHeaders.Count; $i++) {
        if ($Table.ListColumns.Item($i+1).Name -cne $q1pInputHeaders[$i]) { throw 'Q1 Inputs headers have changed.' }
    }
}

function Format-Q1PInputs($Sheet, $Table) {
    $body = $Table.DataBodyRange
    $rows = $body.Rows.Count
    foreach ($column in @(1,2,3,4,5,6,10,12,13,14,15,16,20)) { $body.Columns.Item($column).NumberFormat = '@' }
    foreach ($column in @(7,8,9,17,18,19)) { $body.Columns.Item($column).NumberFormat = '0.0' }
    $body.Columns.Item(11).NumberFormat = 'dd.mm.yyyy hh:mm'
    foreach ($column in @(10,12,13,14)) { $body.Columns.Item($column).WrapText = $true }
    $body.Locked = $true
    $editable = $body.Cells.Item(1,5).Resize($rows,6)
    $editable.Locked = $false
    $editable.Interior.Color = $v32Input
    $flags = $body.Cells.Item(1,5).Resize($rows,2)
    $flags.HorizontalAlignment = -4108
    $body.Cells.Item(1,15).Resize($rows,2).HorizontalAlignment = -4108
    Add-V32List $flags '0,1,2+' 'Core players expected to miss the game: 0, 1 or 2+. Leave blank until you know.'
    $flags.Validation.ErrorMessage = 'Enter 0, 1 or 2+ missing core players.'
    $limits = @(
        @(7,30,90,'Enter the Q1 total line from 30 to 90 in steps of 0.5, for example 54.5.'),
        @(8,10,50,'Enter the home Q1 line from 10 to 50 in steps of 0.5, for example 27.5.'),
        @(9,10,50,'Enter the away Q1 line from 10 to 50 in steps of 0.5, for example 26.5.')
    )
    foreach ($limit in $limits) {
        $column, $low, $high, $message = $limit
        $line = $body.Cells.Item(1,$column).Resize($rows,1)
        $line.Validation.Delete()
        $first = $line.Cells.Item(1,1).Address($false, $false)
        $line.Validation.Add(7, 1, 1, ('=AND(ISNUMBER({0}),{0}>={1},{0}<={2},MOD({0}*2,1)=0)' -f $first,$low,$high))
        $line.Validation.IgnoreBlank = $true
        $line.Validation.ShowError = $true
        $line.Validation.ErrorMessage = $message
    }
    $body.RowHeight = 30
}

function Test-Q1PPending($Values) {
    # Typed flags or lines that differ from the stored revision have not been imported yet.
    for ($column = 5; $column -le 9; $column++) {
        $typed = $Values[1,$column]
        $stored = $Values[1,($column + 10)]
        if ($null -eq $typed -or [string]$typed -eq '') { continue }
        if ($typed -is [double] -and $stored -is [double]) {
            if ($typed -ne $stored) { return $true }
        } elseif ([string]$typed -cne [string]$stored) { return $true }
    }
    return $false
}

function Set-Q1PStatus($Row, $Record, [hashtable]$Issues) {
    $culture = [Globalization.CultureInfo]::InvariantCulture
    $tipoff = [datetime]::ParseExact([string]$Record.tipoff_pl, "yyyy-MM-dd'T'HH:mm:ss", $culture)
    # Windows PowerShell cannot pass a method's numeric result to a COM property without an explicit cast.
    $Row.Cells.Item(1,11).Value2 = [double]$tipoff.ToOADate()
    $Row.Cells.Item(1,12).Resize(1,5).NumberFormat = '@'
    $id = [string]$Record.fixture_id
    $status = if ($Issues.ContainsKey($id)) { 'Issue: ' + $Issues[$id] } else { [string]$Record.status }
    if ([string]$Record.fixture_state -in $v41InactiveStates) {
        $status = 'Fixture ' + $Record.fixture_state + '. ' + $status
    }
    $Row.Cells.Item(1,12).Value2 = $status
    $Row.Cells.Item(1,13).Value2 = [string]$Record.home_core_players
    $Row.Cells.Item(1,14).Value2 = [string]$Record.away_core_players
    $Row.Cells.Item(1,15).Value2 = [string]$Record.stored_home_missing
    $Row.Cells.Item(1,16).Value2 = [string]$Record.stored_away_missing
    for ($i = 2; $i -lt $q1pInputStored.Count; $i++) {
        $value = [string]$Record.($q1pInputStored[$i])
        $cell = $Row.Cells.Item(1,(15 + $i))
        if ($value) { $cell.Value2 = [double]([double]::Parse($value, $culture)) } else { $null = $cell.ClearContents() }
    }
    $Row.Cells.Item(1,20).NumberFormat = '@'
    $Row.Cells.Item(1,20).Value2 = [string]$Record.tipoff_utc
}

function Remove-Q1PInputWindowSetting($Book) {
    # Q1 Inputs once had a setting for the number of listed NBA dates. A workbook saved then loses it here.
    foreach ($name in @($Book.Names | Where-Object { $_.Name -ceq 'Q1PInputDaysAhead' })) {
        $cells = $name.RefersToRange.EntireRow.Range('A1:L1')
        $cells.Validation.Delete()
        $null = $cells.UnMerge()
        $null = $cells.Clear()
        $name.Delete()
    }
}

function Update-Q1PInputs($Book, [string]$ExportsPath) {
    # Updates only the protected columns of existing rows; typed flags, lines and notes are never changed.
    Remove-Q1PInputWindowSetting $Book
    $sheet = $Book.Worksheets.Item('Q1 Inputs')
    $table = $sheet.ListObjects.Item('Q1PInputs')
    Assert-Q1PTable $table
    $source = Join-Path $ExportsPath 'q1_fixtures.csv'
    if (![IO.File]::Exists($source)) { return 0 }
    $fixtures = @(Read-V32Csv $source (@('fixture_id','game_date','away_team_id','home_team_id','tipoff_utc','tipoff_pl',
        'fixture_state','status','home_core_players','away_core_players') + $q1pInputStored))
    $byId = @{}
    foreach ($record in $fixtures) {
        $id = [string]$record.fixture_id
        if (!$id -or $byId.ContainsKey($id)) { throw 'The Q1 fixtures export contains an invalid or duplicate fixture ID.' }
        $byId[$id] = $record
    }
    $issues = @{}
    $general = @()
    $issueSource = Join-Path $ExportsPath 'q1_issues.csv'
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
            Set-Q1PStatus $row $record $issues
            continue
        }
        if ($id -and (Test-Q1PPending $values)) {
            # Keep inputs that were typed but never imported, and do not list the fixture twice.
            $seen[$id] = $true
            $row.Cells.Item(1,12).Value2 = 'Issue: the fixture changed or left the schedule window. Clear these inputs.'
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
        $row.Cells.Item(1,1).Resize(1,6).NumberFormat = '@'
        Set-V32Values ($row.Cells.Item(1,1)) @($id,[string]$record.game_date,[string]$record.away_team_id,
            [string]$record.home_team_id) -Across
        Set-Q1PStatus $row $record $issues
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
    Format-Q1PInputs $sheet $table
    $sheet.Range('A3').Value2 = if ($general.Count) {
        'Q1 inputs were not imported. ' + $general[0]
    } elseif ($issues.Count) {
        '{0} Q1 issue(s). Review Status, correct the row and run Import Q1 Inputs again.' -f $issues.Count
    } elseif (![string]$table.DataBodyRange.Cells.Item(1,1).Value2) {
        'No upcoming fixtures yet. Daily Update lists the games of the current NBA date here.'
    } else {
        'Enter missing core players (0, 1 or 2+) and any Q1 lines, save and close Excel, then run Import Q1 Inputs. Amber cells are not imported yet.'
    }
    Protect-V32Results $sheet
    return $added
}

# --- A new workbook and the carry-over from a v4.2-layout workbook -----------------------------------------------

$q1pSheets = @('Guide','Q1 Forecasts','Q1 Scenarios','Q1 Inputs','Q1 Journal','Q1 Evaluation','Q1 Model Comparison',
    'Q1 Control Panel','Model Registry','Changelog','Q1 Sources','Q1 Helpers')
# The v4.2 layout kept these Q1 settings on the full-game Control Panel.
$q1pLegacyControls = [ordered]@{
    V42Q1DefaultOdds='Q1PDefaultOdds'; V42Q1TierAEv='Q1PTierAEv'; V42Q1TierBEv='Q1PTierBEv'
    V42Q1RequireConfirmed='Q1PRequireConfirmed'; V42Q1ConflictId='Q1PConflictId'
    V42Q1ConflictPreference='Q1PConflictPreference'
}

function New-Q1PPackage([string]$Path) {
    # A minimal package with one Guide sheet; Excel adds the remaining parts when the build saves it.
    Add-Type -AssemblyName System.IO.Compression
    $main = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    $relations = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    $package = 'http://schemas.openxmlformats.org/package/2006'
    $office = 'application/vnd.openxmlformats-officedocument.spreadsheetml'
    $head = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    $parts = [ordered]@{
        '[Content_Types].xml' = $head + ('<Types xmlns="{0}/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="{1}.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="{1}.worksheet+xml"/><Override PartName="/xl/styles.xml" ContentType="{1}.styles+xml"/></Types>' -f $package,$office)
        '_rels/.rels' = $head + ('<Relationships xmlns="{0}/relationships"><Relationship Id="rId1" Type="{1}/officeDocument" Target="xl/workbook.xml"/></Relationships>' -f $package,$relations)
        'xl/workbook.xml' = $head + ('<workbook xmlns="{0}" xmlns:r="{1}"><sheets><sheet name="Guide" sheetId="1" r:id="rId1"/></sheets></workbook>' -f $main,$relations)
        'xl/_rels/workbook.xml.rels' = $head + ('<Relationships xmlns="{0}/relationships"><Relationship Id="rId1" Type="{1}/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="{1}/styles" Target="styles.xml"/></Relationships>' -f $package,$relations)
        'xl/worksheets/sheet1.xml' = $head + ('<worksheet xmlns="{0}"><sheetData/></worksheet>' -f $main)
        'xl/styles.xml' = $head + ('<styleSheet xmlns="{0}"><fonts count="1"><font><sz val="11"/><name val="Aptos Narrow"/><family val="2"/></font></fonts><fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills><borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>' -f $main)
    }
    $stream = [IO.File]::Open($Path, 'CreateNew', 'ReadWrite', 'None')
    try {
        $zip = New-Object IO.Compression.ZipArchive($stream, [IO.Compression.ZipArchiveMode]::Create)
        try {
            foreach ($name in $parts.Keys) {
                $writer = New-Object IO.StreamWriter($zip.CreateEntry($name).Open(), (New-Object Text.UTF8Encoding($false)))
                try { $writer.Write($parts[$name]) } finally { $writer.Dispose() }
            }
        } finally { $zip.Dispose() }
    } finally { $stream.Dispose() }
}

function Test-Q1PWorkbook($Book) {
    $sheets = @($Book.Worksheets | ForEach-Object { $_.Name })
    return 'Q1 Control Panel' -in $sheets -and 'Q1 Sources' -in $sheets -and 'Q1 Inputs' -in $sheets -and
        'V32 Sources' -notin $sheets -and $Book.Queries.Count -eq $q1pViews.Count
}

function Read-Q1PLegacyInputs($Excel, [string]$Path) {
    # Opens a v4.2-layout workbook read-only and returns its Q1 settings and every Q1 Inputs row as values.
    $source = $Excel.Workbooks.Open($Path, 0, $true)
    try {
        $sheets = @($source.Worksheets | ForEach-Object { $_.Name })
        if ('V41 Sources' -notin $sheets -or 'Q1 Sources' -notin $sheets -or 'Q1 Inputs' -notin $sheets) {
            throw 'TemplatePath must be a saved Q1 Points Estimator workbook or a v4.2-layout workbook with Q1 Inputs.'
        }
        $table = $source.Worksheets.Item('Q1 Inputs').ListObjects.Item('V42Q1Inputs')
        Assert-Q1PTable $table
        $settings = [ordered]@{}
        foreach ($name in $q1pLegacyControls.Keys) {
            $settings[$q1pLegacyControls[$name]] = $source.Names.Item($name).RefersToRange.Value2
        }
        $rows = New-Object Collections.ArrayList
        if ([string]$table.DataBodyRange.Cells.Item(1,1).Value2) {
            for ($index = 1; $index -le $table.ListRows.Count; $index++) {
                $values = $table.ListRows.Item($index).Range.Value2
                $row = New-Object object[] $q1pInputHeaders.Count
                for ($column = 1; $column -le $q1pInputHeaders.Count; $column++) { $row[$column - 1] = $values[1,$column] }
                $null = $rows.Add($row)
            }
        }
        return @{Settings=$settings; Rows=$rows}
    } finally { $source.Close($false) }
}

function Write-Q1PCarriedInputs($Book, $Carry) {
    # Settings, typed flags, lines and notes as saved; Update-Q1PInputs then refreshes the protected columns.
    foreach ($name in $Carry.Settings.Keys) {
        $value = $Carry.Settings[$name]
        $cell = $Book.Names.Item($name).RefersToRange
        if ($null -eq $value -or [string]$value -eq '') { $null = $cell.ClearContents() }
        elseif ($value -is [double]) { $cell.Value2 = [double]$value }
        else { $cell.Value2 = [string]$value }
    }
    if (!$Carry.Rows.Count) { return 0 }
    $sheet = $Book.Worksheets.Item('Q1 Inputs')
    $table = $sheet.ListObjects.Item('Q1PInputs')
    $sheet.Unprotect()
    $blank = ![string]$table.DataBodyRange.Cells.Item(1,1).Value2
    foreach ($values in $Carry.Rows) {
        if ($blank) { $row = $table.ListRows.Item(1).Range; $blank = $false } else { $row = $table.ListRows.Add().Range }
        foreach ($column in @(1,2,3,4,5,6,10,12,13,14,15,16,20)) { $row.Cells.Item(1,$column).NumberFormat = '@' }
        for ($column = 1; $column -le $values.Count; $column++) {
            $value = $values[$column - 1]
            if ($null -eq $value -or [string]$value -eq '') { continue }
            $cell = $row.Cells.Item(1,$column)
            if ($value -is [double]) { $cell.Value2 = [double]$value } else { $cell.Value2 = [string]$value }
        }
    }
    Format-Q1PInputs $sheet $table
    Protect-V32Results $sheet
    return $Carry.Rows.Count
}

function Get-Q1PPackageSheets([string]$Path) {
    # Sheet names from the package itself, read without Excel and without locking the file.
    Add-Type -AssemblyName System.IO.Compression
    $stream = [IO.File]::Open($Path, 'Open', 'Read', ([IO.FileShare]::ReadWrite -bor [IO.FileShare]::Delete))
    try {
        $zip = New-Object IO.Compression.ZipArchive($stream, [IO.Compression.ZipArchiveMode]::Read)
        try {
            $entry = $zip.GetEntry('xl/workbook.xml')
            if ($null -eq $entry) { throw 'The template is not an Excel workbook package.' }
            $reader = New-Object IO.StreamReader($entry.Open())
            try { [xml]$workbook = $reader.ReadToEnd() } finally { $reader.Dispose() }
            return @($workbook.workbook.sheets.sheet | ForEach-Object { $_.name })
        } finally { $zip.Dispose() }
    } finally { $stream.Dispose() }
}
