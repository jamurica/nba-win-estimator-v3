# Research

The questions this project asked of its data, with the rule that was fixed before the answer was known. Most answers are "no", and they are kept on purpose. **No study shows a betting edge.**

How to read the table:

- **Rule fixed before** is the condition that decided. From Stage 8a and Stage 10 on, it was committed to this repository before any result of the study was computed. The first three rows fixed their procedure before the last season was scored. "CRPS" is the error of a whole forecast distribution, "MAE" the mean absolute error in points, "log loss" the error of a probability; lower is better in all three. Square brackets hold 95% intervals.
- **Development** seasons decide. A later season is then scored once by each study. Several studies share the same seasons, 2025–26 above all, so that season was no longer new to the later ones; each protocol says what had been seen before.
- **Words from betting.** The *line* is the number a bookmaker offers: a total of 224.5 points, or a *handicap* (also called spread) of −4.5 for the favourite. Betting *over* wins when the result is higher. The *closing line* is the last one before the game. *Breaking even* at odds of 1.91 needs 52.4% of bets won. A and B are grades that the app gives to a line, PASS means none. Q1 is the first quarter.
- **Words from statistics.** An interval that includes zero means that chance can explain the difference. *Corrected p* (Holm) is the p-value after allowing for several tests at once. The *ensemble* combines four models of the score, and *M5b* is the fifth that may join it.
- The studies stand in the order in which they belong together. The stage numbers are only labels.
- The market lines are historical lines of unknown timing, one per game. Prices for totals and handicaps are mostly assumed.

## The studies in one table

| Study | Question | Data | Rule fixed before | Result | Protocol |
|---|---|---|---|---|---|
| **First models (v3)** | Does a small model beat Elo on a season it has never seen? | 5,733 games; the held-out season 2022–23 has 1,228 | Choose the model on 2020–21 and 2021–22 by log loss, then score 2022–23 once | Log loss 0.64727 against 0.65402 for Elo; the interval of the difference includes zero. MAE of margin and total 10.21 and 14.89 against 10.91 and 16.11 for plain averages | [Methodology](METHODOLOGY.md#chronological-evaluation) |
| **More inputs (v3.1)** | Do season scoring and venue help the first model? | 4,909 games of 2021–22 to 2024–25, then 1,225 of 2025–26 | Choose on the development seasons; a more complex variant needs at least 0.001 lower log loss | **Mixed.** In 2025–26 the log loss fell from 0.60382 to 0.60024, but the error of the total rose from 15.61 to 15.65 | [Methodology](METHODOLOGY.md#v31-expanded-score-experiment) |
| **First quarter (Phase A)** | Does a model of its own beat a fixed share of the full-game forecast? | 1,578 games of 2025–26 and 2026–27 | Choose on 2022–23 and 2023–24; among models within 0.01 points the simplest | **No.** No dedicated model beats the league's share | [Q1](Q1_PROTOCOL.md) |
| **Market benchmark** | How close are the models to the bookmaker's line? | 1,222 games of 2025–26, earlier seasons beside them | Questions, games, measures and groups fixed; no model refitted | **The line is better.** Total 15.09 against 14.58, margin 11.45 against 10.83; no model adds information to it | [Benchmark](MARKET_BENCHMARK_PROTOCOL.md) |
| **Recalibration (Stage 10)** | Can the win chance or the price of a total be calibrated better? | 2021–22 to 2024–25; 5,942 lines for the weight | Switch only if the log loss falls by more than 0.002 with corrected p < 0.05 and the Brier score does not rise | **Win chance: no switch. Total: yes,** to a price close to one half, because beside the line the model's total gets a weight of only 0.03 [0.00, 0.19]. It won because the old chances were worse than a coin toss | [Recalibration](RECALIBRATION_PROTOCOL.md) |
| **Missing players (Stage 8a)** | Is knowing who plays worth points to the forecast? | 2022–23 to 2024–25 | Margin error lower by at least 0.05 points with corrected p < 0.05 | **Not proven.** −0.083 points, p = 0.117, although the study knew who really played | [Availability](AVAILABILITY_PROTOCOL.md) |
| **Player statistics (Stage 8b)** | Can points, rebounds and assists be forecast better than by an average? | 47,061 player-games | CRPS at least 1% lower with corrected p < 0.05 on two of three statistics | **Yes,** by 1.1% to 1.2%, and by 1.7% to 2.7% when it is known which teammates are out. Shown on the page Matchups | [Player props](PLAYER_PROPS_PROTOCOL.md) |
| **Chance over a player line (Stage 8b, A2)** | Can that chance be made honest? | 5,694 player-games of 2026–27 as the clean test | Lower log loss, a gap of at most 1 point, then one clean test | **No.** The correction passed on old seasons and failed the clean test: 2.4 to 2.8 percentage points too high | [P(over) shape](PLAYER_PROPS_SHAPE_PROTOCOL.md) |
| **Team strength (Stage 11)** | Does a model that follows teams from game to game help the ensemble? | 4,909 games of 2021–22 to 2024–25 | Log loss at least 0.002 lower, or total MAE at least 0.05 lower, with corrected p < 0.05 and the other measure not clearly worse | **Yes, a little.** Total 14.78 to 14.67, log loss 0.6260 to 0.6232. The maintainer chose the version M5b after seeing the results, against the rule's preference for the simpler one; the protocol says so | [Team strength](TEAM_STRENGTH_PROTOCOL.md) |
| **Certain and uncertain games (Stage 4)** | Can we tell before a game that its forecast is less certain? | 3,679 games of 2022–23 to 2024–25 | CRPS at least 0.5% lower with corrected p < 0.05, and 80% ranges that hold in every group | **No.** The best gain was 0.30%, and one constant spread did as well | [Game uncertainty](GAME_UNCERTAINTY_PROTOCOL.md) |
| **Team lines and ways to choose bets (Stage 12)** | Do our team points add to the implied lines? Does any way of choosing bets pay? | 3,679 games of 2022–23 to 2024–25 | Weight above 0 and lower log loss; a return with its interval above 0 | **No, and no.** Weight 0.00 [−0.07, 0.05]; every way lost about 8 per 100 staked | [Team lines](TEAM_LINES_PROTOCOL.md) |
| **Starters in the first quarter (Stage 5)** | Does a strong starting five score more in Q1 than forecast? | 3,679 games of 2022–23 to 2024–25 | The interval of the error difference below 0, and better in two of three seasons | **Too little to use:** about a quarter of a point | [Q1 starters](Q1_STARTERS_PROTOCOL.md) |
| **Handicaps (Stage 16)** | Does anything known before a game help to choose the side of a handicap? | 11,863 games of 2012–13 to 2021–22; two datasets | Pass on development and again on confirmation | **No estimator.** A bookmaker that stands apart looked promising (55.3%), but the confirmation failed | [Handicap](HANDICAP_PROTOCOL.md) |
| **Matchups (Stage 20)** | Does defence against a position matter beyond defence overall? | 47,061 player-games, then 2025–26 once | Better for a statistic with corrected p < 0.05, and not worse in 2025–26 | **No,** for no statistic. Raw "defence against position" tables make forecasts worse | [Matchups](MATCHUPS_PROTOCOL.md) |
| **Player value (Stage 22)** | Does weighting an absence by how good the player is improve the chance of winning? | 3,679 games, then 2025–26 once | The interval of the log loss below 0, corrected p < 0.05, and not worse in 2025–26 | **Not proven.** Best −0.0077 [−0.0168, 0.0022]; beside the odds its weight is about 0 | [Player value](PLAYER_VALUE_PROTOCOL.md) |
| **Season simulation (Stage 23)** | Which team strength gives the best expected number of wins? | 360 team dates of 2022–23 to 2024–25, then 2025–26 once | Lowest error of final wins; if nothing beats the simple share of games won, show that | **The simple one:** 3.69 wins against 3.81 for Elo and 3.78 for M5b | [Season](SEASON_PROTOCOL.md) |
| **Strength from the market (Stage 24B)** | Do the closing handicaps of the last 30 days say more about the final number of wins? | 360 team dates of 2022–23 to 2024–25, 1,320 older ones as support, then 2025–26 once | Lower error than the share of games won, and a range that holds at least as often | **Yes, a little:** the mean of both missed by 3.50 wins against 3.69, and its range held in 86% against 79%. In 2025–26 3.98 against 4.07. The direction was known before | [Season](SEASON_PROTOCOL.md#stage-24b-2027-01-02-strength-from-the-market) |
| **Blowouts (Stage 23)** | Is the handicap a better sign of a blowout than our margin? | 3,673 games, then 2025–26 once | Lower log loss than both comparisons, for 15 and for 20 points | **Yes.** The page uses the handicap; our margin beside it adds nothing we can show | [Matchups](MATCHUPS_PROTOCOL.md#addition-of-2026-12-30-stage-23-part-g-the-blowout-from-the-handicap) |
| **Streaks** | After seven overs in ten games, is the next one an over again? | 22,808 games of 2007–08 to 2025–26 | None: a check, not a study | **No.** 49.8% of such streaks went on; coin tosses give 50% | [Methodology](METHODOLOGY.md#team-trends) |
| **Winner and rare situations (Stage 21)** | Is our win chance ever better than the odds? Do three rare situations pay? | New games from v5.7.0 on | No conclusion below 300 games, or below 50 cases with a closing line | **Open.** Recorded without stakes | [Rare situations](RARE_SITUATIONS_PROTOCOL.md) |

One more protocol is no study but a standing rule: a newly trained ensemble has to pass the [ensemble activation gate](ENSEMBLE_GATE_PROTOCOL.md) on 300 new games before it may be used. The ensemble itself was chosen by the [v4.0 protocol](V40_PROTOCOL.md).

The sections below give each result in full.

## First models: the held-out season 2022–23

On 1,228 games from the 2022–23 regular season, the selected Ridge margin probability reached log loss **0.64727** compared with **0.65402** for Elo. The paired 95% block-bootstrap interval for the difference includes zero. The full logistic model scored 0.64713 on this period. Model selection was finalized on the earlier seasons. Ridge margin and total MAE were **10.21** and **14.89** points versus **10.91** and **16.11** for the training means. [Full evaluation and limitations](METHODOLOGY.md#final-evaluation)

![Reliability diagram and forecast probability distribution on the 2022–23 holdout](../assets/holdout_calibration.png)

![Point margin and total forecast errors on the 2022–23 holdout](../assets/holdout_point_errors.png)

## Against historical market lines

A research benchmark compared the models with historical bookmaker lines of unknown timing, one spread and one total per game from Kaggle dataset A. The line was more accurate than every model.

- In the 2025–26 regular season (1,222 games), the ensemble's mean absolute error was 15.09 points on the total, against 14.58 for the line, and 11.45 points on the home margin, against 10.83.
- The frozen v3 Champion was behind the line in every season from 2022–23 to 2025–26.
- No model added information that the line did not already contain.

The v4.1 tiers showed no edge on the same 2025–26 total lines, at an assumed price of 1.91 (−110):

- With the robust bias rule, the 625 tier A and B lines won 48.3% of settled bets, for a return of −7.7% of stakes. Breaking even at 1.91 needs 52.4%.
- The earlier calibration-median rule gave the same hit rate and return on 963 lines.

**Tiers are model assessments, not betting signals.** The tested ensemble was the fixed-protocol research artifact, not the current production fit, so the results describe the method. [Benchmark protocol](MARKET_BENCHMARK_PROTOCOL.md) · [What the result means for the tiers](USER_GUIDE_V41.md#against-historical-market-lines)

## Recalibration and availability studies

Two pre-registered studies followed the benchmark (Stage 10 and Stage 8a). They used development seasons for every decision; 2025–26 was a reused holdout.

- **Win probability.** No alternative calibration met the switch rule, so the issued probability is unchanged.
- **Total lines.** The best weight on the ensemble total, fitted on 5,942 lines of 2020–21 to 2024–25, is w = 0.03 (95% interval 0.00 to 0.19): the model total adds nothing measurable to the line. Since v4.8.0 the app shows this **T2 price** (shrink to line), with P(over) close to one half and no side or EV. The earlier price, its side and its A/B/PASS label are still computed and stored unchanged, now called the **model signal (unproven)**, because the closing-line-value test measures that fixed method. In 2022–23 to 2024–25 its A and B lines won 49.9% (95% interval 47.8% to 52.0%), below break-even.
- **Drift.** The app warns, and never acts, when the Active ensemble's log loss over 100 games or its total bias over 30 NBA dates drifts beyond z = 2.576.
- **Ensemble activation.** Since v4.9.0 a newly trained ensemble is a Candidate, journaled beside the Active ensemble but never used for prices or Q1. It becomes Active only after it passes a one-time gate on 300 common games (about six weeks) and the maintainer activates it. An equal Candidate passes about three times in four. [Ensemble gate protocol](ENSEMBLE_GATE_PROTOCOL.md)
- **Player availability.** Corrections for missing players, measured with who actually played, did not pass the rule (margin MAE −0.083 points, Holm p = 0.117), so that direction stopped.

[Recalibration protocol](RECALIBRATION_PROTOCOL.md) · [Availability protocol](AVAILABILITY_PROTOCOL.md) · [Methodology](METHODOLOGY.md#displayed-total-line-price-t2)

## Player props, team strength, game uncertainty, team lines and Q1 starters studies

Five more pre-registered studies are finished (Stages 8b, 11, 4, 12 and 5). None of them shows a betting edge, and none has changed the forecasts or the prices in use. Later studies, of handicaps, player matchups, player value, the season and blowouts, are listed with them. One result, M5b, can enter the next ensemble Candidate.

- **Player props: stopped.** A boosting model forecasts points, rebounds and assists 1.1% to 2.7% better (CRPS) than a tuned weighted average of the player's earlier games. The probability of going over a line is not reliable for points and for points + rebounds + assists. A correction worked on 2022–23 to 2024–25 but failed its clean test on 5,694 player-games of 2026–27, where its P(over) was 2.4 to 2.8 percentage points too high. The lines were synthetic. The mean forecast is shown on the page Matchups since Stage 20, without any P(over).
- **Team strength: continues.** A model that follows each team's attack and defence from game to game, added to the ensemble as a fifth member, lowers the error of the total by about 0.11 points (14.78 to 14.67) and the log loss from 0.6260 to 0.6232 over 4,909 games. This is the version with schedule effects (M5b). The protocol preferred the simpler version without them (M5a); the maintainer chose M5b after seeing the results. The market line is still more accurate, by 0.50 points on the total. Since v5.1.0 a new ensemble Candidate can contain M5b. It has to pass the ensemble gate on new games before it can be used.
- **Uncertainty per game: stopped.** Neither variant could usefully tell certain from uncertain games before tipoff. The best gain was 0.30% CRPS against the required 0.5%, and one constant spread did as well. All games keep the same spread.
- **Team points lines and betting strategies: no edge (Stage 12).** On 3,679 games of 2022–23 to 2024–25, home and away lines implied by the market total and spread miss by 8.84 points on average, the ensemble by 9.21. The best weight on the ensemble is 0.00 (95% interval −0.07 to 0.05). A and B grades on these lines won 49.6%, below the 54.1% needed at 1.85. Betting every pick, the best pick per game, the best per night or a random one all lost about 8 per 100 staked. These are implied lines of unknown timing, not real team lines.
- **Starters versus bench in Q1: stopped.** Teams whose starters are much stronger than their bench score about a quarter of a point more in Q1 than forecast. That is too little to improve the forecast: its average error of 4.67 points does not change measurably.
- **Handicaps: no estimator (Stage 16).** A model with rest, travel, altitude, Elo and recent form does not beat a coin against the handicap (11,863 games of 2012–13 to 2021–22), and the winner's odds add nothing proven. When one bookmaker's line stands at least 1 point apart from the median of the others, the side it favours won 55.3% of handicaps and 53.2% of totals in 2008–09 to 2017–18, but the confirmation test failed and the lines have no time stamps. No handicap grades are built. [Handicap protocol](HANDICAP_PROTOCOL.md)
- **Matchups: a page, no betting edge (Stage 20).** What a team allows to guards, forwards or centres improves no forecast of points, rebounds or assists beyond what it allows overall (47,061 player-games of 2022–23 to 2024–25, repeated on 2025–26). The opponent overall helps a little: about 0.007 points in the mean absolute error of a player's points. Raw "defence against position" tables make forecasts worse. The player forecast of the Stage 8b study is shown with an 80% range, which held in 80% to 82% of the player-games of 2025–26. Starters lose about 3 to 4 minutes in games that end 20 or more points apart, but no correction made before the game helps. The page **Matchups** shows this as information. [Matchups protocol](MATCHUPS_PROTOCOL.md)
- **Player value and absences: not proven (Stage 22).** Weighting an absence by how good the player is improves the chance of winning in all four tested versions, but none passes the rule on 3,679 games of 2022–23 to 2024–25 (best log loss −0.0077 [−0.0168, 0.0022]). Beside the winner's odds our weight is about 0. Where the ensemble and the odds differ by at least 5 percentage points, the odds are right. In the first game a team plays without its best player, the opponent covered the spread in 49.0% of the games [45.5%, 52.4%], so the team without its star in about 51.0%; neither reaches the 54.1% needed at 1.85. Nothing changes in the app. [Player value protocol](PLAYER_VALUE_PROTOCOL.md)
- **Season simulation: the simple strength is enough (Stage 23).** Elo and the dynamic strength M5b missed the final number of wins by 3.81 and 3.78 on 2022–23 to 2024–25, the share of games won shrunk toward 50% by 3.69. In 2025–26, scored once, the order was the same. The page **Season in View** used the simple one alone until v5.10.1. Its 80% ranges are too narrow, and the page says so. [Season protocol](SEASON_PROTOCOL.md)
- **Strength from the market: a small gain (Stage 24B).** The strength implied by the closing handicaps of the last 30 days, averaged with the share of games won, missed the final wins by 3.50 on 2022–23 to 2024–25, against 3.69 (difference −0.19, 95% −0.32 to −0.05), and its ranges held as often as promised. In 2025–26, scored once, the order was the same, but the gain was half as large and the ranges were too narrow again. The direction was known before the test. **Season in View** uses the mean once every team has five handicaps of Pinnacle. [Season protocol](SEASON_PROTOCOL.md#stage-24b-2027-01-02-strength-from-the-market)
- **Blowouts: the handicap knows more than we do (Stage 23).** The chance that the favourite wins by 15 or 20 points is better from the closing handicap than from the league's share or from our margin, also in 2025–26. Our margin beside it adds nothing we can show. [Matchups protocol](MATCHUPS_PROTOCOL.md)
- **Winner and rare situations: recorded, not used (Stage 21).** From v5.7.0 the app compares our win chance with typed bookmaker odds and records three rare situations without stakes, by rules fixed before the first case. No conclusion below 300 games, or below 50 cases with a closing line. [Rare situations protocol](RARE_SITUATIONS_PROTOCOL.md)

[Season protocol](SEASON_PROTOCOL.md) · [Matchups protocol](MATCHUPS_PROTOCOL.md) · [Player props protocol](PLAYER_PROPS_PROTOCOL.md) · [P(over) shape protocol](PLAYER_PROPS_SHAPE_PROTOCOL.md) · [Team-strength protocol](TEAM_STRENGTH_PROTOCOL.md) · [Game-uncertainty protocol](GAME_UNCERTAINTY_PROTOCOL.md) · [Team-lines protocol](TEAM_LINES_PROTOCOL.md) · [Q1 starters protocol](Q1_STARTERS_PROTOCOL.md) · [Methodology](METHODOLOGY.md#player-props-team-strength-game-uncertainty-team-lines-and-q1-starters-research)

## Fair odds and win-probability calibration

The forecast journal and the v4 forecast exports show fair decimal odds for the home and away teams: 1 / P of the issued Champion and ensemble win probability, with no bookmaker margin.

In 2025–26 the issued ensemble probability was over-confident at the extremes. Where it gave the home team 0.90 to 1.00, it predicted 0.93 on average, and the home team won 0.82 of those games. So **fair odds for big favourites are too short**. They are not recalibrated now; that is a later phase.

`win_probability_calibration.csv` scores the issued probabilities of prospective games with Brier score, log loss and a ten-bin reliability table. Stale forecasts are scored separately. [Fair odds and calibration](USER_GUIDE_V41.md#fair-odds-and-win-probability-calibration)

## Run the historical evaluation

Create and activate a Python 3.13 virtual environment, then run these commands from the repository root.

```shell
python -m pip install -e ".[dev,plots,ensemble,app]"
python -m nba_win_estimator.data --fetch --output data/processed/games.csv --manifest data/processed/games.manifest.json
python -m nba_win_estimator.backtest develop
python -m nba_win_estimator.backtest holdout
python -m nba_win_estimator.diagnostics --figures-dir assets
python -m ruff check src tests
python -m pytest
```

The first import downloads the versioned archive. Subsequent runs verify the local cache against its manifest. The model commands require the exact snapshot checksum listed in the data documentation. If the publisher changes the exported bytes, use a verified local copy with `--input PATH` on the importer and `--snapshot PATH` on both backtest commands. Development saves the selected configuration before the holdout command reads the final season. Predictions, metrics and fitted parameters are written to `data/exports/modeling/holdout/`. To reproduce the run in a fresh directory, pass `--output-dir` to `develop` and point `holdout --selection` to its `selection.json`. Use the resulting `holdout/games.csv` as `--predictions` for `diagnostics`. [Pinned snapshot and usage terms](DATA_SOURCES.md#historical-game-results)

The GitHub Actions workflow runs lint and the offline tests on Linux. Tests of Windows-only parts, such as the lock shared with the launcher of v4.9.1, are skipped there.
