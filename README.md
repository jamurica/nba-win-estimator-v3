# NBA Win Estimator

Forecasts of NBA games with win probabilities, point margins, totals, fair odds and first-quarter points, in a local app on your own computer. Python fetches the results, builds the features, issues and journals the forecasts before tipoff and scores them afterwards. Models are evaluated in chronological order, and every change of a live model needs evidence from games played after it was trained. [Methodology](docs/METHODOLOGY.md)

The project began as a personal Excel workbook. Since v5.0.0 it no longer uses Excel: the app is the only place for inputs. The Demo workbooks and their scripts are in the [archive](excel/archive/README.md); v4.9.1 is the last version that supports them.

## Local app

1. Create a Python 3.13 environment in `.venv` and install the project: `python -m pip install -e ".[app,ensemble]"`.
2. Double-click `start_app.cmd`, or run `python -m nba_win_estimator.app`. Add `--demo` to see fictional data; nothing else is needed for that.
3. For live forecasts, build the frozen v3 fit with the [historical evaluation](#run-the-historical-evaluation) and set `BALLDONTLIE_API_KEY` in your Windows user environment. Start the first **Daily Update** from `update_forecasts.cmd`; after that use the Operations page. Run it before tipoff.

- **Summary** shows in plain words what the model's picks would have earned, as a scoreboard and not as advice.
- **My bets** shows tonight's A and B picks and the stake they justify, which is usually 0, and keeps the coupons you really placed, their results and your balance.
- **Today** starts with what is still missing for the evening and shows the slate with the Champion and ensemble forecasts, fair odds, priced total lines, Q1 and, as a test, the winner against your bookmaker's odds.
- **Season in View** simulates the rest of the season once a day: expected records, places and the chances of the playoffs and the title. Injuries are not in it.
- **Matchups** shows for one game what each team should produce against this opponent, how likely a blowout is, and a forecast for each player. It is information, not betting advice.
- **Inputs, Results and Settings** take total lines, Q1 lines, player statuses (out or uncertain), lasting roster changes, optional real odds and market lines, closing lines, manual scores and settings. Daily Update can fetch closing lines from a free source.
- **Operations** starts every operation, from Daily Update to training, model changes and backups.
- **Evaluation, Models, Journal and Data status** show how the forecasts did, which model is live and whether the data is complete.

The app listens on 127.0.0.1 only. It writes `data/inputs`, your coupons in `data/bets`, your player lines in `data/matchups`, your odds, market lines and roster changes in `data/market`, a week in review you save in `outputs` and its run records in `data/app`; the exports, the journal and `data/season` are written by the operations it starts. [App guide](docs/USER_GUIDE_APP.md) · [Maintenance guide](docs/MAINTENANCE_GUIDE.md): what to check daily, weekly, monthly and through the season, when to train or change a model, and what to do when something goes wrong.

`update_forecasts.cmd` opens the same operations as a menu in a console. [The launcher](docs/LAUNCHER.md)

## Forecasts and models

- The frozen v3 fit is the **Champion** and supplies the production forecast. A retrained Ridge candidate runs beside it and can replace it only after prospective evidence, comparative thresholds and explicit confirmation. [Forecast journal and periodic learning](docs/METHODOLOGY.md#v32-forecast-journal-and-periodic-learning)
- The **score ensemble** issues shadow forecasts and is the base of the total prices and Q1. It combines four models; from v5.1.0 a new one can also contain **M5b**, which follows team strength from game to game. A newly trained ensemble is a Candidate, journaled beside the Active one, until it passes a one-time gate. [Training, evaluation and fallback](docs/V40_PROTOCOL.md) · [Ensemble activation gate](docs/ENSEMBLE_GATE_PROTOCOL.md)
- The **forecast journal** is a local SQLite database that keeps every issued projection with its version, inputs and time. Results are appended, never overwritten.

## Q1 Points Estimator

**B0** is the league's first-quarter (Q1) share of game points times the ensemble's home and away points, the baseline that no dedicated Q1 model beat in the research phase. **B0 + offsets** shifts it for missing core players (0, 1 or 2+ per team). When a core player is uncertain, a Q1 line is graded by the worst of the possible lineups. Typed Q1 lines get probabilities, expected value and a provisional label from the active Q1 model.

A standalone Ridge **Challenger** runs in shadow beside B0. It keeps Q1 forecasts independent of the full-game ensemble; it was not more accurate in research. A non-inferiority gate on common prospective games decides whether it may become the active model, and only after you confirm it. Run **Fit Q1 Model** and **Train Q1 Challenger** once before the first Daily Update. Run **Fit Q1 Model** again once a new ensemble may be activated, after a rollback and after a Champion change. Do not train the Challenger again for a new ensemble: only the newest one counts, and its 16-week comparison would start again. [Q1 methodology](docs/METHODOLOGY.md#q1-points-estimator-v10)

## Market totals evaluation

Type the bookmaker's main total line on **Inputs** and import it. The ensemble's stored total residuals give the probability of over, under and push, the expected value at a default price and a provisional label. The journal keeps every line revision; the last valid line before tipoff is settled against the final score, and closing lines, typed or fetched after the game, measure the closing-line value. The labels are hypotheses that are measured prospectively. They are not betting advice. Lines stay in the private local journal. [Market methodology](docs/METHODOLOGY.md#v41-market-totals-evaluation)

## Against historical market lines

A research benchmark compared the models with historical bookmaker lines of unknown timing, one spread and one total per game from Kaggle dataset A. The line was more accurate than every model.

- In the 2025–26 regular season (1,222 games), the ensemble's mean absolute error was 15.09 points on the total, against 14.58 for the line, and 11.45 points on the home margin, against 10.83.
- The frozen v3 Champion was behind the line in every season from 2022–23 to 2025–26.
- No model added information that the line did not already contain.

The v4.1 tiers showed no edge on the same 2025–26 total lines, at an assumed price of 1.91 (−110):

- With the robust bias rule, the 625 tier A and B lines won 48.3% of settled bets, for a return of −7.7% of stakes. Breaking even at 1.91 needs 52.4%.
- The earlier calibration-median rule gave the same hit rate and return on 963 lines.

**Tiers are model assessments, not betting signals.** The tested ensemble was the fixed-protocol research artifact, not the current production fit, so the results describe the method. [Benchmark protocol](docs/MARKET_BENCHMARK_PROTOCOL.md) · [What the result means for the tiers](docs/USER_GUIDE_V41.md#against-historical-market-lines)

## Recalibration and availability studies

Two pre-registered studies followed the benchmark (Stage 10 and Stage 8a). They used development seasons for every decision; 2025–26 was a reused holdout.

- **Win probability.** No alternative calibration met the switch rule, so the issued probability is unchanged.
- **Total lines.** The best weight on the ensemble total, fitted on 5,942 lines of 2020–21 to 2024–25, is w = 0.03 (95% interval 0.00 to 0.19): the model total adds nothing measurable to the line. Since v4.8.0 the app shows this **T2 price** (shrink to line), with P(over) close to one half and no side or EV. The earlier price, its side and its A/B/PASS label are still computed and stored unchanged, now called the **model signal (unproven)**, because the closing-line-value test measures that fixed method. In 2022–23 to 2024–25 its A and B lines won 49.9% (95% interval 47.8% to 52.0%), below break-even.
- **Drift.** The app warns, and never acts, when the Active ensemble's log loss over 100 games or its total bias over 30 NBA dates drifts beyond z = 2.576.
- **Ensemble activation.** Since v4.9.0 a newly trained ensemble is a Candidate, journaled beside the Active ensemble but never used for prices or Q1. It becomes Active only after it passes a one-time gate on 300 common games (about six weeks) and the maintainer activates it. An equal Candidate passes about three times in four. [Ensemble gate protocol](docs/ENSEMBLE_GATE_PROTOCOL.md)
- **Player availability.** Corrections for missing players, measured with who actually played, did not pass the rule (margin MAE −0.083 points, Holm p = 0.117), so that direction stopped.

[Recalibration protocol](docs/RECALIBRATION_PROTOCOL.md) · [Availability protocol](docs/AVAILABILITY_PROTOCOL.md) · [Methodology](docs/METHODOLOGY.md#displayed-total-line-price-t2)

## Player props, team strength, game uncertainty, team lines and Q1 starters studies

Five more pre-registered studies are finished (Stages 8b, 11, 4, 12 and 5). None of them shows a betting edge, and none has changed the forecasts or the prices in use. Three later studies, of handicaps, of player matchups and of player value, are listed with them. One result, M5b, can enter the next ensemble Candidate.

- **Player props: stopped.** A boosting model forecasts points, rebounds and assists 1.1% to 2.7% better (CRPS) than a tuned weighted average of the player's earlier games. The probability of going over a line is not reliable for points and for points + rebounds + assists. A correction worked on 2022–23 to 2024–25 but failed its clean test on 5,694 player-games of 2026–27, where its P(over) was 2.4 to 2.8 percentage points too high. The lines were synthetic. The mean forecast is shown on the page Matchups since Stage 20, without any P(over).
- **Team strength: continues.** A model that follows each team's attack and defence from game to game, added to the ensemble as a fifth member, lowers the error of the total by about 0.11 points (14.78 to 14.67) and the log loss from 0.6260 to 0.6232 over 4,909 games. This is the version with schedule effects (M5b). The protocol preferred the simpler version without them (M5a); the maintainer chose M5b after seeing the results. The market line is still more accurate, by 0.50 points on the total. Since v5.1.0 a new ensemble Candidate can contain M5b. It has to pass the ensemble gate on new games before it can be used.
- **Uncertainty per game: stopped.** Neither variant could usefully tell certain from uncertain games before tipoff. The best gain was 0.30% CRPS against the required 0.5%, and one constant spread did as well. All games keep the same spread.
- **Team points lines and betting strategies: no edge (Stage 12).** On 3,679 games of 2022–23 to 2024–25, home and away lines implied by the market total and spread miss by 8.84 points on average, the ensemble by 9.21. The best weight on the ensemble is 0.00 (95% interval −0.07 to 0.05). A and B grades on these lines won 49.6%, below the 54.1% needed at 1.85. Betting every pick, the best pick per game, the best per night or a random one all lost about 8 per 100 staked. These are implied lines of unknown timing, not real team lines.
- **Starters versus bench in Q1: stopped.** Teams whose starters are much stronger than their bench score about a quarter of a point more in Q1 than forecast. That is too little to improve the forecast: its average error of 4.67 points does not change measurably.
- **Handicaps: no estimator (Stage 16).** A model with rest, travel, altitude, Elo and recent form does not beat a coin against the handicap (11,863 games of 2012–13 to 2021–22), and the winner's odds add nothing proven. When one bookmaker's line stands at least 1 point apart from the median of the others, the side it favours won 55.3% of handicaps and 53.2% of totals in 2008–09 to 2017–18, but the confirmation test failed and the lines have no time stamps. No handicap grades are built. [Handicap protocol](docs/HANDICAP_PROTOCOL.md)
- **Matchups: a page, no betting edge (Stage 20).** What a team allows to guards, forwards or centres improves no forecast of points, rebounds or assists beyond what it allows overall (47,061 player-games of 2022–23 to 2024–25, repeated on 2025–26). The opponent overall helps a little: about 0.007 points in the mean absolute error of a player's points. Raw "defence against position" tables make forecasts worse. The player forecast of the Stage 8b study is shown with an 80% range, which held in 80% to 82% of the player-games of 2025–26. Starters lose about 3 to 4 minutes in games that end 20 or more points apart, but no correction made before the game helps. The page **Matchups** shows this as information. [Matchups protocol](docs/MATCHUPS_PROTOCOL.md)
- **Player value and absences: not proven (Stage 22).** Weighting an absence by how good the player is improves the chance of winning in all four tested versions, but none passes the rule on 3,679 games of 2022–23 to 2024–25 (best log loss −0.0077 [−0.0168, 0.0022]). Beside the winner's odds our weight is about 0. Where the ensemble and the odds differ by at least 5 percentage points, the odds are right. In the first game a team plays without its best player, the opponent covered the spread in 49.0% of the games [45.5%, 52.4%], so the team without its star in about 51.0%; neither reaches the 54.1% needed at 1.85. Nothing changes in the app. [Player value protocol](docs/PLAYER_VALUE_PROTOCOL.md)
- **Season simulation: the simple strength is enough (Stage 23).** Elo and the dynamic strength M5b missed the final number of wins by 3.81 and 3.78 on 2022–23 to 2024–25, the share of games won shrunk toward 50% by 3.69. In 2025–26, scored once, the order was the same. The page **Season in View** uses the simple one. Its 80% ranges are too narrow, and the page says so. [Season protocol](docs/SEASON_PROTOCOL.md)
- **Blowouts: the handicap knows more than we do (Stage 23).** The chance that the favourite wins by 15 or 20 points is better from the closing handicap than from the league's share or from our margin, also in 2025–26. Our margin beside it adds nothing we can show. [Matchups protocol](docs/MATCHUPS_PROTOCOL.md)
- **Winner and rare situations: recorded, not used (Stage 21).** From v5.7.0 the app compares our win chance with typed bookmaker odds and records three rare situations without stakes, by rules fixed before the first case. No conclusion below 300 games, or below 50 cases with a closing line. [Rare situations protocol](docs/RARE_SITUATIONS_PROTOCOL.md)

[Season protocol](docs/SEASON_PROTOCOL.md) · [Matchups protocol](docs/MATCHUPS_PROTOCOL.md) · [Player props protocol](docs/PLAYER_PROPS_PROTOCOL.md) · [P(over) shape protocol](docs/PLAYER_PROPS_SHAPE_PROTOCOL.md) · [Team-strength protocol](docs/TEAM_STRENGTH_PROTOCOL.md) · [Game-uncertainty protocol](docs/GAME_UNCERTAINTY_PROTOCOL.md) · [Team-lines protocol](docs/TEAM_LINES_PROTOCOL.md) · [Q1 starters protocol](docs/Q1_STARTERS_PROTOCOL.md) · [Methodology](docs/METHODOLOGY.md#player-props-team-strength-game-uncertainty-team-lines-and-q1-starters-research)

## Fair odds and win-probability calibration

The forecast journal and the v4 forecast exports show fair decimal odds for the home and away teams: 1 / P of the issued Champion and ensemble win probability, with no bookmaker margin.

In 2025–26 the issued ensemble probability was over-confident at the extremes. Where it gave the home team 0.90 to 1.00, it predicted 0.93 on average, and the home team won 0.82 of those games. So **fair odds for big favourites are too short**. They are not recalibrated now; that is a later phase.

`win_probability_calibration.csv` scores the issued probabilities of prospective games with Brier score, log loss and a ten-bin reliability table. Stale forecasts are scored separately. [Fair odds and calibration](docs/USER_GUIDE_V41.md#fair-odds-and-win-probability-calibration)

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

The first import downloads the versioned archive. Subsequent runs verify the local cache against its manifest. The model commands require the exact snapshot checksum listed in the data documentation. If the publisher changes the exported bytes, use a verified local copy with `--input PATH` on the importer and `--snapshot PATH` on both backtest commands. Development saves the selected configuration before the holdout command reads the final season. Predictions, metrics and fitted parameters are written to `data/exports/modeling/holdout/`. To reproduce the run in a fresh directory, pass `--output-dir` to `develop` and point `holdout --selection` to its `selection.json`. Use the resulting `holdout/games.csv` as `--predictions` for `diagnostics`. [Pinned snapshot and usage terms](docs/DATA_SOURCES.md#historical-game-results)

The GitHub Actions workflow runs lint and the offline tests on Linux. Tests of Windows-only parts, such as the lock shared with the launcher of v4.9.1, are skipped there.

## Held-out results

On 1,228 games from the 2022–23 regular season, the selected Ridge margin probability reached log loss **0.64727** compared with **0.65402** for Elo. The paired 95% block-bootstrap interval for the difference includes zero. The full logistic model scored 0.64713 on this period. Model selection was finalized on the earlier seasons. Ridge margin and total MAE were **10.21** and **14.89** points versus **10.91** and **16.11** for the training means. [Full evaluation and limitations](docs/METHODOLOGY.md#final-evaluation)

![Reliability diagram and forecast probability distribution on the 2022–23 holdout](assets/holdout_calibration.png)

![Point margin and total forecast errors on the 2022–23 holdout](assets/holdout_point_errors.png)

## Data, license, and intended use

The published Demo data contains fictional matchups. The historical results are from FiveThirtyEight's NBA Elo archive, republished by Item Response Warehouse under CC BY 4.0. Raw and processed data, historical game exports, and the legacy workbook are stored locally. [Data attribution and usage terms](docs/DATA_SOURCES.md)

The MIT license covers the original Python code in `src/`, the tests in `tests/`, and the PowerShell builder `excel/archive/build_excel.ps1`. [MIT license](LICENSE)

This is an educational portfolio project in sports analytics and statistical forecasting.
