# v4.2 Q1 points: Power Query definitions, fictional demo rows and the Q1 Inputs synchronization.
# Dot-source after workbook_v32.ps1, queries_v32.ps1, queries_v40.ps1 and queries_v41.ps1.

$v42Markets = [ordered]@{total='Total'; home='Home'; away='Away'}
$v42MarketLabels = @{total='Q1 total'; home='Home Q1'; away='Away Q1'}
$v42ForecastColumns = @(
    'row_type|Row type','game_date|NBA date|date','fixture_id|Fixture ID','matchup|Matchup','away_team_id|Away',
    'home_team_id|Home','tipoff_utc|Tipoff UTC','tipoff_pl|Tipoff Poland|datetime','source|Source',
    'base_model_version|Base model','q1_model_version|Q1 model','league_q1_share|League Q1 share|number',
    'b0_home|B0 home|number','b0_away|B0 away|number','b0_total|B0 total|number','offsets_home|Offsets home|number',
    'offsets_away|Offsets away|number','offsets_total|Offsets total|number','home_missing|Home missing',
    'away_missing|Away missing','flag_status|Flag status','input_revision|Input revision|integer',
    'priced_variant|Priced variant','signal_status|Signal status'
)
foreach ($market in $v42Markets.Keys) {
    $label = $v42Markets[$market]
    $v42ForecastColumns += @("${market}_line|$label line|number","${market}_edge|$label edge|number",
        "${market}_p_over|$label P over|number","${market}_p_push|$label P push|number","${market}_side|$label side",
        "${market}_ev|$label EV|number","${market}_min_odds|$label min odds|number",
        "${market}_fair_line|$label fair line|number","${market}_tier|$label tier","${market}_result|$label result")
}
$v42ForecastColumns += @('actual_home_q1|Actual home Q1|integer','actual_away_q1|Actual away Q1|integer',
    'actual_total_q1|Actual total Q1|integer','q1_result_status|Q1 result status',
    'forecast_issued_pl|Issued Poland|datetime','active_q1_model|Active Q1 model',
    'challenger_model_version|Challenger model','challenger_home|Challenger home|number',
    'challenger_away|Challenger away|number','challenger_total|Challenger total|number',
    'challenger_total_edge|Challenger total edge|number','challenger_home_edge|Challenger home edge|number',
    'challenger_away_edge|Challenger away edge|number','challenger_flag_status|Challenger flag status',
    'challenger_issued_pl|Challenger issued Poland|datetime','message|Details')
$v42ScenarioColumns = @(
    'fixture_id|Fixture ID','game_date|NBA date|date','matchup|Matchup','model|Model','home_missing|Home missing',
    'away_missing|Away missing','home_q1|Home Q1|number','away_q1|Away Q1|number','total_q1|Total Q1|number',
    'entered|Entered','source|Source','q1_model_version|Q1 model'
)
$v42LadderColumns = @(
    'fixture_id|Fixture ID','game_date|NBA date|date','matchup|Matchup','market|Market','offset|Offset|number',
    'line|Line|number','p_over|P over|number','p_under|P under|number','p_push|P push|number',
    'min_odds_over|Min odds over|number','min_odds_under|Min odds under|number','fair_line|Fair line|number',
    'entered_line|Entered line|number','priced_variant|Priced variant'
)
$v42CoreColumns = @(
    'fixture_id|Fixture ID','game_date|NBA date|date','side|Side','team_id|Team','rank|Rank|integer',
    'athlete_name|Player','window_minutes|Window minutes|number','window_games|Window games|integer',
    'window_start|Window start|date','window_end|Window end|date','core_source|Core source',
    'boxes_through|Box scores through|date'
)
# Display order differs from the CSV order; Power Query selects the columns by name.
$v42JournalColumns = @(
    'game_date|NBA date|date','tipoff_pl|Tipoff Poland|datetime','away_team_id|Away','home_team_id|Home',
    'revision|Revision|integer','recorded_pl|Recorded Poland|datetime','reason|Reason','late|Late',
    'home_missing|Home missing','away_missing|Away missing','flag_status|Flag status','odds|Odds|number',
    'priced_variant|Priced with','status|Signal status','b0_total|B0 total|number','offsets_total|Offsets total|number'
)
$v42JournalFields = @('line|line|number','forecast|forecast|number','edge|edge|number','p_over|P over|number',
    'p_under|P under|number','p_push|P push|number','side|side','ev|EV|number','min_odds|min odds|number',
    'fair_line|fair line|number','tier|tier','tier_reason|tier reason','actual|actual|integer','result|result',
    'profit|profit|number')
foreach ($market in $v42Markets.Keys) {
    foreach ($field in $v42JournalFields) {
        $name, $label, $kind = $field -split '\|'
        $definition = '{0}_{1}|{2} {3}' -f $market,$name,$v42Markets[$market],$label
        if ($kind) { $definition += '|' + $kind }
        $v42JournalColumns += $definition
    }
}
$v42JournalColumns += @('used_in_evaluation|Used in evaluation','evaluation_note|Evaluation note','notes|Notes',
    'source|Source','base_model_version|Base model','q1_model_version|Q1 model',
    'forecast_issued_pl|Paired forecast Poland|datetime','fixture_id|Fixture ID','input_id|Input ID')
$v42PointColumns = @(
    'window|Window','flag_group|Flags','target|Target','games|Games|integer','observations|Observations|integer',
    'b0_mae|B0 MAE|number','b0_rmse|B0 RMSE|number','b0_mse|B0 MSE|number','b0_mean_error|B0 mean error|number',
    'offsets_mae|Offsets MAE|number','offsets_rmse|Offsets RMSE|number','offsets_mse|Offsets MSE|number',
    'offsets_mean_error|Offsets mean error|number','line_observations|Line observations|integer',
    'line_mae|Line MAE|number','line_rmse|Line RMSE|number','line_mse|Line MSE|number',
    'line_mean_error|Line mean error|number','b0_mae_line_games|B0 MAE on line games|number',
    'b0_rmse_line_games|B0 RMSE on line games|number','b0_mse_line_games|B0 MSE on line games|number',
    'offsets_mae_line_games|Offsets MAE on line games|number','offsets_rmse_line_games|Offsets RMSE on line games|number',
    'offsets_mse_line_games|Offsets MSE on line games|number','sample_note|Sample note','as_of_utc|As of UTC'
)
$v42MarketColumns = @(
    'window|Window','market|Market','flag_group|Flags','segment|Segment','lines|Lines|integer','settled|Settled|integer',
    'pending|Pending|integer','no_forecast|No probability|integer','late_excluded|Late excluded|integer',
    'identity_excluded|Identity excluded|integer','wins|Wins|integer','losses|Losses|integer','pushes|Pushes|integer',
    'hit_rate|Hit rate|number','hit_rate_low95|Hit rate low 95%|number','hit_rate_high95|Hit rate high 95%|number',
    'profit_units|Profit units|number','roi|ROI|number','mean_odds|Mean odds|number',
    'probability_lines|Probability lines|integer','brier_over|Brier over|number','brier_baseline|Brier baseline|number',
    'log_loss_over|Log loss over|number','log_loss_baseline|Log loss baseline|number','sample_note|Sample note',
    'as_of_utc|As of UTC'
)
$v42ResultColumns = @(
    'game_date|NBA date|date','matchup|Matchup','tipoff_pl|Tipoff Poland|datetime',
    'balldontlie_home_q1|BALLDONTLIE home|integer','balldontlie_away_q1|BALLDONTLIE away|integer',
    'espn_home_q1|ESPN home|integer','espn_away_q1|ESPN away|integer','home_q1|Accepted home|integer',
    'away_q1|Accepted away|integer','total_q1|Accepted total|integer','q1_status|Q1 status','conflict_id|Conflict ID',
    'fixture_id|Fixture ID'
)
$v42Views = @(
    @{Name='V42Q1Forecasts'; Sheet='Q1 Sources'; Anchor='A1'; File='q1_forecasts.csv'; Columns=$v42ForecastColumns},
    @{Name='V42Q1Scenarios'; Sheet='Q1 Sources'; Anchor='BT1'; File='q1_scenarios.csv'; Columns=$v42ScenarioColumns},
    @{Name='V42Q1Ladder'; Sheet='Q1 Sources'; Anchor='CG1'; File='q1_ladder.csv'; Columns=$v42LadderColumns},
    @{Name='V42Q1CorePlayers'; Sheet='Q1 Sources'; Anchor='CV1'; File='q1_core_players.csv'; Columns=$v42CoreColumns},
    @{Name='V42Q1Journal'; Sheet='Q1 Journal'; Anchor='A5'; File='q1_journal.csv'; Columns=$v42JournalColumns},
    @{Name='V42Q1PointEvaluation'; Sheet='Q1 Evaluation'; Anchor='A6'; File='q1_point_evaluation.csv';
      Columns=$v42PointColumns},
    @{Name='V42Q1MarketEvaluation'; Sheet='Q1 Evaluation'; Anchor='AB6'; File='q1_market_evaluation.csv';
      Columns=$v42MarketColumns},
    @{Name='V42Q1Results'; Sheet='Q1 Evaluation'; Anchor='BC6'; File='q1_results.csv'; Columns=$v42ResultColumns}
)
$v42Q1Headers = @('Fixture ID','NBA Date','Away','Home','Home Missing Core','Away Missing Core','Q1 Total Line',
    'Home Q1 Line','Away Q1 Line','Notes','Tipoff Poland','Status','Home Core Players','Away Core Players',
    'Stored Home Missing','Stored Away Missing','Stored Total Line','Stored Home Line','Stored Away Line','Tipoff UTC')
$v42Q1Stored = @('stored_home_missing','stored_away_missing','stored_total_line','stored_home_line','stored_away_line')

# --- Fictional demo rows -----------------------------------------------------------------------------------------

$v42DemoOdds = 1.85
$v42DemoModel = @{source='ensemble'; base_model_version='Demo v4.1 ensemble'; q1_model_version='Demo Q1 B0';
    league_q1_share=0.2455}
# Fictional bucket offsets: a team's own missing core players lower its Q1 points; the opponent's raise them a little.
$v42DemoOwn = @{'0'=0.0; '1'=-0.36; '2+'=-0.83}
$v42DemoOpponent = @{'0'=0.0; '1'=0.10; '2+'=0.15}
$v42DemoScale = @{total=5.0; home=3.6; away=3.6}
$v42DemoPush = @{total=0.045; home=0.065; away=0.065}

function Get-V42DemoPrice([string]$Market, [double]$Line, [double]$Forecast, [double]$Fair, [bool]$Confirmed) {
    # A smooth fictional curve around the fair line; whole-number lines carry a push probability.
    $push = if ($Line % 1 -eq 0) { $v42DemoPush[$Market] } else { 0.0 }
    $over = 1 / (1 + [Math]::Exp(($Line - $Fair) / $v42DemoScale[$Market]))
    $pOver = [Math]::Round($over * (1 - $push), 4)
    $pUnder = [Math]::Round((1 - $over) * (1 - $push), 4)
    $evOver = $pOver * $v42DemoOdds - (1 - $push)
    $evUnder = $pUnder * $v42DemoOdds - (1 - $push)
    $side = if ($evOver -gt $evUnder) { 'OVER' } else { 'UNDER' }
    $chosen = if ($side -eq 'OVER') { $pOver } else { $pUnder }
    $ev = [Math]::Round([Math]::Max($evOver, $evUnder), 4)
    $tier = if ($ev -ge 0.05) { 'A' } elseif ($ev -ge 0.02) { 'B' } else { 'PASS' }
    $reason = if ($tier -eq 'PASS') { 'EV below tier B' } else { "EV meets tier $tier" }
    if ($tier -ne 'PASS' -and !$Confirmed) {
        $reason = "Tier $tier EV, but both missing-core flags are not entered"
        $tier = 'PASS'
    }
    return @{line=$Line; odds=$v42DemoOdds; forecast=$Forecast; edge=[Math]::Round($Forecast - $Line, 2); p_over=$pOver;
        p_under=$pUnder; p_push=$push; side=$side; ev=$ev; min_odds=[Math]::Round((1 - $push) / $chosen, 4);
        fair_line=$Fair; tier=$tier; tier_reason=$reason}
}

function Get-V42FlagStatus($HomeFlag, $AwayFlag) {
    if ($null -ne $HomeFlag -and $null -ne $AwayFlag) { return 'confirmed' }
    if ($null -ne $HomeFlag -or $null -ne $AwayFlag) { return 'partial' }
    return 'unconfirmed'
}

function Get-V42DemoGames {
    # Lines map a market to @(line, fictional fair line). Finals map a source to @(home Q1, away Q1).
    $games = @(
        @{fixture_id='SYNTH-01'; game_date='2026-01-15'; away_team_id='NYK'; home_team_id='BOS'
          tipoff='2026-01-15T23:30:00+00:00'; issued='2026-01-15T15:00:00+00:00'; recorded='2026-01-15T16:05:00+00:00'
          b0_home=28.0; b0_away=27.4; home_missing='1'; away_missing='0'; late=$false
          lines=@{total=@(53.5,55.0); home=@(27.5,27.4)}; balldontlie=@(30,27); espn=$null
          notes='Fictional flags and lines'},
        @{fixture_id='SYNTH-04'; game_date='2026-01-15'; away_team_id='MIA'; home_team_id='CHI'
          tipoff='2026-01-15T23:30:00+00:00'; issued='2026-01-15T15:00:00+00:00'; recorded='2026-01-15T15:40:00+00:00'
          b0_home=27.0; b0_away=26.2; home_missing=$null; away_missing=$null; late=$false
          lines=@{total=@(51.0,53.0)}; balldontlie=$null; espn=$null; notes='Fictional line without flags'},
        @{fixture_id='SYNTH-02'; game_date='2026-01-16'; away_team_id='GSW'; home_team_id='LAL'
          tipoff='2026-01-16T23:30:00+00:00'; issued='2026-01-16T15:00:00+00:00'; recorded='2026-01-16T23:45:00+00:00'
          b0_home=28.6; b0_away=28.1; home_missing='0'; away_missing='0'; late=$true
          lines=@{total=@(56.5,$null)}; balldontlie=@(26,29); espn=@(26,29); notes='Fictional late input'},
        @{fixture_id='SYNTH-03'; game_date='2026-01-17'; away_team_id='DAL'; home_team_id='DEN'
          tipoff='2026-01-17T23:30:00+00:00'; issued='2026-01-17T15:00:00+00:00'; recorded='2026-01-17T15:30:00+00:00'
          b0_home=28.3; b0_away=27.2; home_missing='0'; away_missing='2+'; late=$false
          lines=@{away=@(25.5,26.4)}; balldontlie=@(29,24); espn=@(29,25); notes='Fictional flags'}
    )
    foreach ($game in $games) {
        $game.matchup = '{0} @ {1}' -f $game.away_team_id,$game.home_team_id
        $game.input_status = Get-V42FlagStatus $game.home_missing $game.away_missing
        $confirmed = $game.input_status -eq 'confirmed' -and !$game.late
        # A late input never produces a B0+offsets forecast, so the issued one with blank flags stays shown.
        $game.forecast_home_missing = if ($game.late) { $null } else { $game.home_missing }
        $game.forecast_away_missing = if ($game.late) { $null } else { $game.away_missing }
        $game.flag_status = Get-V42FlagStatus $game.forecast_home_missing $game.forecast_away_missing
        $homeShift = 0.0
        $awayShift = 0.0
        if ($null -ne $game.forecast_home_missing -and $null -ne $game.forecast_away_missing) {
            $homeShift = $v42DemoOwn[$game.home_missing] + $v42DemoOpponent[$game.away_missing]
            $awayShift = $v42DemoOwn[$game.away_missing] + $v42DemoOpponent[$game.home_missing]
        }
        $game.b0 = @{home=$game.b0_home; away=$game.b0_away; total=[Math]::Round($game.b0_home + $game.b0_away, 2)}
        $game.offsets = @{home=[Math]::Round($game.b0_home + $homeShift, 2); away=[Math]::Round($game.b0_away + $awayShift, 2)}
        $game.offsets.total = [Math]::Round($game.offsets.home + $game.offsets.away, 2)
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
        foreach ($market in $v42Markets.Keys) {
            if (!$game.lines.ContainsKey($market)) { continue }
            $line, $fair = $game.lines[$market]
            if ($game.late) {
                $game.markets[$market] = @{line=$line; odds=$v42DemoOdds; tier='PASS'; tier_reason='Recorded at or after tipoff'}
                continue
            }
            $price = Get-V42DemoPrice $market $line $priced[$market] $fair $confirmed
            if ($game.accepted) {
                $actual = $game.accepted[$market]
                $price.actual = $actual
                if ($actual -eq $line) { $price.result = 'PUSH'; $price.profit = 0.0 }
                elseif (($actual -gt $line) -eq ($price.side -eq 'OVER')) {
                    $price.result = 'WIN'; $price.profit = [Math]::Round($v42DemoOdds - 1, 2)
                } else { $price.result = 'LOSS'; $price.profit = -1.0 }
            }
            $game.markets[$market] = $price
        }
        $game
    }
}

function Get-V42DemoInputStatus($Game) {
    if ($Game.late) { return 'Late input stored (r1)' }
    $homeFlag = if ($null -ne $Game.home_missing) { $Game.home_missing } else { '?' }
    $awayFlag = if ($null -ne $Game.away_missing) { $Game.away_missing } else { '?' }
    $tiers = @(foreach ($market in $v42Markets.Keys) {
        if ($Game.markets.ContainsKey($market)) { '{0} {1}' -f $market,$Game.markets[$market].tier }
    })
    $status = 'Stored r1: flags {0}/{1} {2}' -f $homeFlag,$awayFlag,$Game.input_status
    if ($tiers.Count) { $status += '; ' + ($tiers -join ', ') }
    return $status
}

function New-V42DemoForecasts {
    @{row_type='status'; game_date='2026-01-15'; message='Fictional Q1 forecasts for the demo fixtures.'}
    foreach ($game in Get-V42DemoGames) {
        $row = @{
            row_type='game'; game_date=$game.game_date; fixture_id=$game.fixture_id; matchup=$game.matchup
            away_team_id=$game.away_team_id; home_team_id=$game.home_team_id; tipoff_utc=$game.tipoff
            tipoff_pl=(ConvertTo-V41DemoPoland $game.tipoff); b0_home=$game.b0.home; b0_away=$game.b0.away
            b0_total=$game.b0.total; offsets_home=$game.offsets.home; offsets_away=$game.offsets.away
            offsets_total=$game.offsets.total; home_missing=$game.forecast_home_missing
            away_missing=$game.forecast_away_missing; flag_status=$game.flag_status; input_revision=1
            priced_variant=$game.priced_variant; signal_status=$(if ($game.late) { 'Late input' } else { $game.status })
            forecast_issued_pl=(ConvertTo-V41DemoPoland $game.issued)
        }
        foreach ($key in $v42DemoModel.Keys) { $row[$key] = $v42DemoModel[$key] }
        foreach ($market in $game.markets.Keys) {
            foreach ($name in @('line','edge','p_over','p_push','side','ev','min_odds','fair_line','tier','result')) {
                $row[('{0}_{1}' -f $market,$name)] = $game.markets[$market][$name]
            }
        }
        if ($game.accepted) {
            $row.actual_home_q1 = $game.accepted.home
            $row.actual_away_q1 = $game.accepted.away
            $row.actual_total_q1 = $game.accepted.total
            $row.q1_result_status = $game.accepted.status
        }
        $row
    }
}

function New-V42DemoScenarios {
    foreach ($game in Get-V42DemoGames) {
        foreach ($homeFlag in @('0','1','2+')) {
            foreach ($awayFlag in @('0','1','2+')) {
                $homeShift = $v42DemoOwn[$homeFlag] + $v42DemoOpponent[$awayFlag]
                $awayShift = $v42DemoOwn[$awayFlag] + $v42DemoOpponent[$homeFlag]
                $entered = !$game.late -and $game.home_missing -ceq $homeFlag -and $game.away_missing -ceq $awayFlag
                @{fixture_id=$game.fixture_id; game_date=$game.game_date; matchup=$game.matchup; home_missing=$homeFlag
                  away_missing=$awayFlag; home_q1=[Math]::Round($game.b0.home + $homeShift, 2)
                  away_q1=[Math]::Round($game.b0.away + $awayShift, 2)
                  total_q1=[Math]::Round($game.b0.total + $homeShift + $awayShift, 2)
                  entered=$(if ($entered) { 'Yes' } else { $null }); source=$v42DemoModel.source
                  q1_model_version=$v42DemoModel.q1_model_version}
            }
        }
    }
}

function New-V42DemoLadder {
    foreach ($game in Get-V42DemoGames) {
        if ($game.late) { continue }
        foreach ($market in $v42Markets.Keys) {
            if (!$game.markets.ContainsKey($market)) { continue }
            $entry = $game.markets[$market]
            $center = [Math]::Floor($entry.fair_line * 2 + 0.5) / 2
            foreach ($offset in -3..3) {
                $line = $center + $offset
                $price = Get-V42DemoPrice $market $line $entry.forecast $entry.fair_line $true
                @{fixture_id=$game.fixture_id; game_date=$game.game_date; matchup=$game.matchup
                  market=$v42MarketLabels[$market]; offset=$offset; line=$line
                  p_over=$price.p_over; p_under=$price.p_under; p_push=$price.p_push
                  min_odds_over=[Math]::Round((1 - $price.p_push) / $price.p_over, 4)
                  min_odds_under=[Math]::Round((1 - $price.p_push) / $price.p_under, 4); fair_line=$entry.fair_line
                  entered_line=$entry.line; priced_variant=$game.priced_variant}
            }
        }
    }
}

function New-V42DemoCore {
    $minutes = @(34.6,33.1,31.8,29.5,27.2)
    foreach ($game in Get-V42DemoGames) {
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

function Get-V42DemoCoreNames($Game, [string]$Side) {
    $team = $Game[$Side + '_team_id']
    return ((1..5) | ForEach-Object { '{0} Player {1}' -f $team,[char](64 + $_) }) -join ', '
}

function New-V42DemoJournal {
    $rows = foreach ($game in Get-V42DemoGames) {
        $row = @{
            fixture_id=$game.fixture_id; game_date=$game.game_date; away_team_id=$game.away_team_id
            home_team_id=$game.home_team_id; tipoff_pl=(ConvertTo-V41DemoPoland $game.tipoff); revision=1
            recorded_pl=(ConvertTo-V41DemoPoland $game.recorded); reason='new'
            late=$(if ($game.late) { 'Yes' } else { 'No' }); home_missing=$game.home_missing
            away_missing=$game.away_missing; flag_status=$game.input_status; odds=$v42DemoOdds; status=$game.status
            priced_variant=$game.priced_variant; forecast_issued_pl=(ConvertTo-V41DemoPoland $game.issued)
            b0_total=$game.b0.total; offsets_total=$(if ($game.late) { $null } else { $game.offsets.total })
            notes=$game.notes; input_id=('demo-q1-{0}-r1' -f $game.fixture_id)
        }
        foreach ($key in $v42DemoModel.Keys) { if ($key -ne 'league_q1_share') { $row[$key] = $v42DemoModel[$key] } }
        foreach ($market in $game.markets.Keys) {
            foreach ($name in @('line','forecast','edge','p_over','p_under','p_push','side','ev','min_odds','fair_line',
                                'tier','tier_reason','actual','result','profit')) {
                $row[('{0}_{1}' -f $market,$name)] = $game.markets[$market][$name]
            }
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

function New-V42DemoResults {
    $rows = foreach ($game in Get-V42DemoGames) {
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

function New-V42DemoPoints {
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
    foreach ($row in $rows) { $row.window = 'all'; $row.as_of_utc = $stamp; $row }
}

function New-V42DemoMarkets {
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
    $rows = @(
        @(@{market='All'; flag_group='All'; segment='All lines'; lines=4; pending=2; late_excluded=1; identity_excluded=0}, $both),
        @(@{market='All'; flag_group='All'; segment='A'; lines=1; pending=0}, $win),
        @(@{market='All'; flag_group='All'; segment='B'; lines=1; pending=1}, $none),
        @(@{market='All'; flag_group='All'; segment='A+B'; lines=2; pending=1}, $win),
        @(@{market='All'; flag_group='All'; segment='PASS'; lines=2; pending=1}, $loss),
        @(@{market='Total'; flag_group='All'; segment='All lines'; lines=2; pending=1}, $win),
        @(@{market='Team'; flag_group='All'; segment='All lines'; lines=2; pending=1}, $loss),
        @(@{market='All'; flag_group='Any absence'; segment='All lines'; lines=3; pending=1}, $both),
        @(@{market='All'; flag_group='Unconfirmed'; segment='All lines'; lines=1; pending=1}, $none)
    )
    foreach ($pair in $rows) {
        $row = @{window='all'; no_forecast=0; as_of_utc=$stamp}
        foreach ($part in $pair) { foreach ($key in $part.Keys) { $row[$key] = $part[$key] } }
        $row
    }
}

# --- Queries -----------------------------------------------------------------------------------------------------

function Get-V42Query($View, [string]$ExportsPath) {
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
            'V42Q1Forecasts' { New-V42DemoForecasts }
            'V42Q1Scenarios' { New-V42DemoScenarios }
            'V42Q1Ladder' { New-V42DemoLadder }
            'V42Q1CorePlayers' { New-V42DemoCore }
            'V42Q1Journal' { New-V42DemoJournal }
            'V42Q1PointEvaluation' { New-V42DemoPoints }
            'V42Q1MarketEvaluation' { New-V42DemoMarkets }
            'V42Q1Results' { New-V42DemoResults }
        })
        $formula = $formula.Replace('Raw = if Path = "" then Empty else',
            ('Raw = if Path = "" then ' + (Get-V40DemoExpression $View $rows) + ' else'))
    }
    return $formula
}

function Refresh-V42Workbook($Book, [string]$ExportsPath) {
    foreach ($view in $v42Views) {
        $query = $Book.Queries.Item($view.Name)
        if ((Get-V32FormulaHash $query.Formula) -cne (Get-V32FormulaHash (Get-V42Query $view $ExportsPath))) {
            throw ('The saved Power Query formula has changed for ' + $view.Name + '.')
        }
        Invoke-V32Refresh ($Book.Worksheets.Item($view.Sheet).ListObjects.Item($view.Name)) $view.Name
    }
}

# --- Q1 Inputs ---------------------------------------------------------------------------------------------------

function Assert-V42Q1Table($Table) {
    if ($Table.ListColumns.Count -ne $v42Q1Headers.Count) { throw 'Q1 Inputs has an unexpected table layout.' }
    for ($i = 0; $i -lt $v42Q1Headers.Count; $i++) {
        if ($Table.ListColumns.Item($i+1).Name -cne $v42Q1Headers[$i]) { throw 'Q1 Inputs headers have changed.' }
    }
}

function Format-V42Q1Inputs($Sheet, $Table) {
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

function Test-V42Q1Pending($Values) {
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

function Set-V42Q1Status($Row, $Record, [hashtable]$Issues) {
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
    for ($i = 2; $i -lt $v42Q1Stored.Count; $i++) {
        $value = [string]$Record.($v42Q1Stored[$i])
        $cell = $Row.Cells.Item(1,(15 + $i))
        if ($value) { $cell.Value2 = [double]([double]::Parse($value, $culture)) } else { $null = $cell.ClearContents() }
    }
    $Row.Cells.Item(1,20).NumberFormat = '@'
    $Row.Cells.Item(1,20).Value2 = [string]$Record.tipoff_utc
}

function Update-V42Q1Inputs($Book, [string]$ExportsPath) {
    # Updates only the protected columns of existing rows; typed flags, lines and notes are never changed.
    $sheet = $Book.Worksheets.Item('Q1 Inputs')
    $table = $sheet.ListObjects.Item('V42Q1Inputs')
    Assert-V42Q1Table $table
    $source = Join-Path $ExportsPath 'q1_fixtures.csv'
    if (![IO.File]::Exists($source)) { return 0 }
    $fixtures = @(Read-V32Csv $source (@('fixture_id','game_date','away_team_id','home_team_id','tipoff_utc','tipoff_pl',
        'fixture_state','status','home_core_players','away_core_players') + $v42Q1Stored))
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
            Set-V42Q1Status $row $record $issues
            continue
        }
        if ($id -and (Test-V42Q1Pending $values)) {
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
        Set-V42Q1Status $row $record $issues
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
    Format-V42Q1Inputs $sheet $table
    $sheet.Range('A3').Value2 = if ($general.Count) {
        'Q1 inputs were not imported. ' + $general[0]
    } elseif ($issues.Count) {
        '{0} Q1 issue(s). Review Status, correct the row and run Import Q1 Inputs again.' -f $issues.Count
    } elseif (![string]$table.DataBodyRange.Cells.Item(1,1).Value2) {
        'No upcoming fixtures yet. Daily Update lists the next seven days here.'
    } else {
        'Enter missing core players (0, 1 or 2+) and any Q1 lines, save and close Excel, then run Import Q1 Inputs. Amber cells are not imported yet.'
    }
    Protect-V32Results $sheet
    return $added
}
