# NBA Win Estimator v4.1 and Q1 Points Estimator v1.0

NBA Win Estimator began as a personal Excel and Power Query project for forecasting NBA games. The original workbook combines three hand-built methods based on team standings and power rankings, pace and efficiency ratings, and scoring averages.

Excel remains the main interface in v3. It displays win probabilities for both teams, the expected home-minus-away point margin, total points, and projected team scores. Python imports and validates the historical results, builds date-grouped pregame features, and evaluates models in chronological order. Excel reads the local `games.csv` export through Power Query and applies the fitted parameters with worksheet formulas. [Evaluation and export contract](docs/METHODOLOGY.md)

## Q1 Points Estimator

The [Q1 Demo workbook](excel/NBA_Q1_Estimator_v1.0.xlsx) shows fictional first-quarter (Q1) forecasts in their own workbook. **B0** is the league's Q1 share of game points times the ensemble's home and away points, the baseline that no dedicated Q1 model beat in the research phase. In **Q1 Inputs**, enter how many core players each team will miss (0, 1 or 2+) and any Q1 total or team lines. **B0 + offsets** shifts B0 for those absences, and typed lines get probabilities, expected value and a provisional tier from the active Q1 model.

A standalone Ridge **Challenger** runs in shadow beside B0. It keeps Q1 forecasts independent of the full-game ensemble; it was not more accurate in research. **Q1 Model Comparison** scores B0, B0 + offsets, the Challenger and your lines on common prospective games. A non-inferiority gate decides whether the Challenger may become the active model, and only after you confirm it. Run **Fit Q1 Model** and **Train Q1 Challenger** once before the first Daily Update and again after each new ensemble version or Champion change. Build the private workbook with `excel/build_excel_q1.ps1`. [Q1 guide](docs/USER_GUIDE_Q1.md) · [Q1 methodology](docs/METHODOLOGY.md#q1-points-estimator-v10)

## Market totals evaluation

Open the [v4.1 Demo workbook](excel/NBA_Win_Estimator_v4.1.xlsx) to see the over/under evaluation with fictional lines. In **Market Lines**, type the bookmaker's main total line for a game, then run **Import Market Lines** or **Daily Update**. The ensemble's stored total residuals give the probability of over, under and push, the expected value at a default price, and a provisional tier: A, B or PASS. **Market Journal** keeps every line revision. **Market Evaluation** settles the last valid line before tipoff against the final score and reports hit rates, profit and probability scores by tier. The tiers are hypotheses that are measured prospectively. They are not betting advice. [v4.1 guide](docs/USER_GUIDE_V41.md) · [Market methodology](docs/METHODOLOGY.md#v41-market-totals-evaluation)

To upgrade, build `outputs/NBA_Win_Estimator_V41_DAILY.xlsx` from the saved v4.0 workbook with `excel/build_excel_v41.ps1`. The launcher prefers it to the v4.0 file. Market lines stay in the private local journal. Probabilities need an ensemble candidate trained with v4.1 code.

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

## Player props, team strength and game uncertainty studies

Three more pre-registered studies are finished (Stages 8b, 11 and 4). They are research only: **nothing in the app, the forecasts or the prices has changed**, and none of them shows a betting edge.

- **Player props: stopped.** A boosting model forecasts points, rebounds and assists 1.1% to 2.7% better (CRPS) than a tuned weighted average of the player's earlier games. The probability of going over a line is not reliable for points and for points + rebounds + assists. A correction worked on 2022–23 to 2024–25 but failed its clean test on 5,694 player-games of 2026–27, where its P(over) was 2.4 to 2.8 percentage points too high. There is no app page. The lines were synthetic.
- **Team strength: continues.** A model that follows each team's attack and defence from game to game, added to the ensemble as a fifth member, lowers the error of the total by about 0.11 points (14.78 to 14.67) and the log loss from 0.6260 to 0.6232 over 4,909 games. This is the version with schedule effects (M5b). The protocol preferred the simpler version without them (M5a); the maintainer chose M5b after seeing the results. The market line is still more accurate, by 0.50 points on the total. M5b is not in the app. It has to be built into a Candidate and pass the ensemble gate first.
- **Uncertainty per game: stopped.** Neither variant could usefully tell certain from uncertain games before tipoff. The best gain was 0.30% CRPS against the required 0.5%, and one constant spread did as well. All games keep the same spread.

[Player props protocol](docs/PLAYER_PROPS_PROTOCOL.md) · [P(over) shape protocol](docs/PLAYER_PROPS_SHAPE_PROTOCOL.md) · [Team-strength protocol](docs/TEAM_STRENGTH_PROTOCOL.md) · [Game-uncertainty protocol](docs/GAME_UNCERTAINTY_PROTOCOL.md) · [Methodology](docs/METHODOLOGY.md#player-props-team-strength-and-game-uncertainty-research)

## Fair odds and win-probability calibration

The forecast journal and the v4 forecast exports show fair decimal odds for the home and away teams: 1 / P of the issued Champion and ensemble win probability, with no bookmaker margin.

In 2025–26 the issued ensemble probability was over-confident at the extremes. Where it gave the home team 0.90 to 1.00, it predicted 0.93 on average, and the home team won 0.82 of those games. So **fair odds for big favourites are too short**. They are not recalibrated now; that is a later phase.

`win_probability_calibration.csv` scores the issued probabilities of prospective games with Brier score, log loss and a ten-bin reliability table. Stale forecasts are scored separately. [Fair odds and calibration](docs/USER_GUIDE_V41.md#fair-odds-and-win-probability-calibration)

## Local app

The local app shows today's forecasts with fair odds, the priced total lines, Q1, evaluation and calibration, the model registries and data status in a browser. Once the input source is switched to the app on its Data status page, the app is also where you enter total lines, missing-core flags, Q1 lines, manual scores and settings, and start every launcher operation. Until then the workbooks and `update_forecasts.cmd` stay the input source, and the input pages are view-only. The app writes only `data/inputs` and its run logs in `data/app/runs`; Python writes the exports and the journal. Install it with `pip install -e ".[app]"` (Streamlit 1.68 or later), then double-click `start_app.cmd`, or run `python -m nba_win_estimator.app`. Add `--demo` to see fictional data. It serves on 127.0.0.1 only. [App guide](docs/USER_GUIDE_APP.md) · [Maintenance guide](docs/MAINTENANCE_GUIDE.md): what to check daily, weekly, monthly and through the season, when to train or change a model, and what to do when something goes wrong.

## Workbook refresh

`update_forecasts.cmd` reads inputs from two workbooks in `outputs/`: the newest full-game workbook (V41, then V40, then v3.2) and the Q1 workbook. Daily Update and the other data operations refresh every recognised workbook at the top level of `outputs/`, the two input workbooks first and the rest for viewing only. The Q1 operations refresh the Q1 workbook, and the other full-game operations the full-game input workbook. The launcher never writes to `excel/` and skips archived and v4.2-layout workbooks with a reason. Run `.\update_forecasts.ps1 -ListWorkbooks` to see the plan without running anything. To leave a workbook out, list it with `"enabled": false` in a private `launcher_workbooks.json`; see `launcher_workbooks.example.json`. [Which workbooks the launcher refreshes](docs/USER_GUIDE_Q1.md#which-workbooks-the-launcher-refreshes)

## Score ensemble and daily use

Open the [v4.0 Demo workbook](excel/NBA_Win_Estimator_v4.0.xlsx) in desktop Excel. **Daily Ensemble Forecasts** shows all issued forecasts for the selected NBA date, with one row per fixture and tipoff in Poland time. **Ensemble Forecast** shows individual projections and prediction intervals for a selected game. **Model Comparison** reports common-game results. Demo fixtures and metrics are fictional. [Illustrated v4.0 guide](docs/USER_GUIDE_V40.md)

For live use on Windows, set up the private `outputs/NBA_Win_Estimator_V40_DAILY.xlsx`. Save and close it, double-click `update_forecasts.cmd`, and choose **Daily Update**. The update fetches results and the schedule, settles earlier forecasts, replays Elo, records eligible pregame projections and refreshes the workbook. The frozen v3 Champion supplies the production forecast. The Active ensemble issues shadow forecasts while its possession inputs are available; a newly trained ensemble is journaled beside it as a Candidate until it passes the [activation gate](docs/ENSEMBLE_GATE_PROTOCOL.md). [Training, evaluation, and fallback](docs/V40_PROTOCOL.md)

Use **Train Ensemble Candidate** to create a versioned local candidate and **Evaluate Ensemble Models** to refresh the comparison. The first fit uses the fixed research protocol. Later fits use chronologically ordered fusion and calibration windows. The scheduler uses stored coefficients on daily runs. The launcher offers the existing v3.2 operations in the same menu.

## Forecast journal and rating tools

The [v3.2 Demo workbook](excel/NBA_Win_Estimator_v3.2.xlsx) and its [illustrated guide](docs/USER_GUIDE.md) remain available for the forecast journal workflow. The v4 workbook includes those same results, rating and monitoring tools.

- **Results Input** accepts saved scores for eligible fixtures. The API confirms matching scores and surfaces disagreements for review.
- **Forecast Journal** shows a Champion forecast and result per fixture. **Forecast Journal Detail** retains each saved projection, version, input provenance, and error metric. **Elo Tracker** shows the ratings and form of all 30 teams.
- **Learning Monitor** measures prospective forecasts. **Historical Replay** and **History Quality** show the separate backtest.
- **Control Panel** contains training settings and the last operation status. The launcher runs offline rating rebuilds, data refreshes, backups, training, comparisons and approved model changes.

The frozen v3 fit remains the default champion. The daily update uses its stored parameters. Training registers a candidate for shadow forecasts. Activation requires prospective evidence, comparative thresholds and explicit confirmation. [Methodology](docs/METHODOLOGY.md#v32-forecast-journal-and-periodic-learning) · [Changelog](CHANGELOG.md)

## Archived v3.1 workflow

The v3.1 updater reads the BALLDONTLIE Free Games feed, extends the pinned v3 Elo history, and applies the exact frozen v3 fit. Run it before tipoff. The first run downloads three completed seasons and the current season to a local cache. Later runs reuse verified history. The updater does not fit a model.

The downloadable template opens in Demo mode. Use the private build below to connect your exports. [Download the v3.1 Demo workbook](excel/NBA_Win_Estimator_v3.1.xlsx)

1. Install the project in `.venv` and set `BALLDONTLIE_API_KEY` in your Windows user environment. The original v3 snapshot and frozen `data/exports/modeling/holdout/model_parameters.json` are required. See the historical evaluation commands below.
2. From a v3.1 checkout, run the updater.

   ```powershell
   powershell -NoProfile -ExecutionPolicy RemoteSigned -File .\update_forecasts.ps1
   ```

3. Open the v3.1 workbook and select **Data > Refresh All**. **Daily Forecasts** uses the NBA Eastern date in the export and shows the upcoming slate. On **Game Inputs**, select **Current Forecast** and choose a matchup. **Dashboard** shows its score, probabilities, predictors and issuance timestamps.

The private workbook is built with `excel/build_excel_v31.ps1`. Its default input is the clean, published v3 template. Supply `-DailyCsvPath` and `-LiveQualityCsvPath` with absolute paths to `data/exports/current/daily_forecasts.csv` and `data/exports/current/live_quality.csv`. For historical data, point `-ReplayCsvPath` and `-HistoryQualityCsvPath` to the corresponding CSVs under `data/exports/v31/holdout/`. Choose a new `-OutputPath` under `outputs/` for a build with local data. Run the builder in desktop Excel on Windows with existing Excel sessions closed. Each new query reads the local file configured at build time. Rebuild the private workbook to move those files. **Historical Replay** uses fold-specific stored forecasts. **Demo** contains the fictional examples.

Use the optional `-GameDate yyyy-MM-dd` for the next NBA Eastern date once the previous slate has finished. The updater currently validates the calendar through the 2026–27 season. The data source, usage terms and coverage checks are documented here. [Data sources](docs/DATA_SOURCES.md)

## Use the published v3 workbook

Open the macro-free workbook in Microsoft 365 Excel for Windows. It opens on the **Dashboard** with a fictional BOS–NYK matchup. The **Guide** lists three examples. On **Game Inputs**, select the date and the home and away team IDs. The dashboard shows the exclusive data cutoff, the model version, and any missing predictors replaced by their training medians. A recorded zero stays zero. [Download the workbook](excel/NBA_Win_Estimator_v3.xlsx)

1. To replay a historical matchup, generate the Python export below.
2. Paste the absolute path to `data/exports/modeling/holdout/games.csv` as text in **Game Inputs!B12**.
3. In **Data → Queries & Connections**, refresh **V3ForecastArchive** and wait for it to finish successfully. Select **Local CSV** on **Game Inputs** and enter a game date and the two team IDs in their original home and away order. Refresh again after updating the CSV at the same path.

Each forecast requires one matching row with pregame predictors. The holdout export covers the 2022–23 regular season at non-neutral venues. For example, select **2022-10-18**, **BOS** as home, and **PHI** as away. To forecast other matchups, the model needs dated pregame features in the same schema.

![Excel-rendered dashboard preview for the synthetic BOS–NYK matchup](assets/excel_dashboard.png)

## Run the historical evaluation

Create and activate a Python 3.13 virtual environment, then run these commands from the repository root.

```shell
python -m pip install -e ".[dev,plots]"
python -m nba_win_estimator.data --fetch --output data/processed/games.csv --manifest data/processed/games.manifest.json
python -m nba_win_estimator.backtest develop
python -m nba_win_estimator.backtest holdout
python -m nba_win_estimator.diagnostics --figures-dir assets
python -m ruff check src tests
python -m pytest -m "not excel_com"
```

The first import downloads the versioned archive. Subsequent runs verify the local cache against its manifest. The model commands require the exact snapshot checksum listed in the data documentation. If the publisher changes the exported bytes, use a verified local copy with `--input PATH` on the importer and `--snapshot PATH` on both backtest commands. Development saves the selected configuration before the holdout command reads the final season. Predictions, metrics and fitted parameters are written to `data/exports/modeling/holdout/`. To reproduce the run in a fresh directory, pass `--output-dir` to `develop` and point `holdout --selection` to its `selection.json`. Use the resulting `holdout/games.csv` as `--predictions` for `diagnostics` and as the CSV path in Excel. [Pinned snapshot and usage terms](docs/DATA_SOURCES.md#historical-game-results)

The GitHub Actions workflow runs lint and the offline Python and workbook-package tests. Run `python -m pytest -m excel_com` in a Windows session with desktop Excel installed and closed to check formula recalculation and the local Power Query refresh. Each Excel session records its own Excel process in the file named by `NBA_EXCEL_PID_FILE`. An `excel_com` test fails, and only that process is stopped, if it is still running after the test.

### Rebuild the workbook on Windows

Run the builder in Windows PowerShell with desktop Excel closed, the local scripts permitted, and the model export ready. Choose a new output filename and use the `model_parameters.json` alongside your chosen `games.csv`.

```powershell
.\excel\build_excel.ps1 `
  -OutputPath outputs\NBA_Win_Estimator_v3.xlsx `
  -ModelParametersPath data\exports\modeling\holdout\model_parameters.json
```

The original v2 owner can also build a private copy with the embedded historical replay and preserved legacy sheets. Supply the reviewed local original via `-LegacyWorkbookPath`, the export via `-ArchiveCsvPath`, and a fresh output path under `outputs/`. Use the individual `V3ForecastArchive` refresh when loading a different local export. [Private integration and known legacy issues](docs/KNOWN_ISSUES.md#excel-integration-status)

## Held-out results

On 1,228 games from the 2022–23 regular season, the selected Ridge margin probability reached log loss **0.64727** compared with **0.65402** for Elo. The paired 95% block-bootstrap interval for the difference includes zero. The full logistic model scored 0.64713 on this period. Model selection was finalized on the earlier seasons. Ridge margin and total MAE were **10.21** and **14.89** points versus **10.91** and **16.11** for the training means. [Full evaluation and limitations](docs/METHODOLOGY.md#final-evaluation)

![Reliability diagram and forecast probability distribution on the 2022–23 holdout](assets/holdout_calibration.png)

![Point margin and total forecast errors on the 2022–23 holdout](assets/holdout_point_errors.png)

## Data, license, and intended use

The published workbook contains fictional sample matchups and fitted model parameters. The historical results are from FiveThirtyEight's NBA Elo archive, republished by Item Response Warehouse under CC BY 4.0. Raw and processed data, historical game exports, and the legacy workbook are stored locally. [Data attribution and usage terms](docs/DATA_SOURCES.md)

The MIT license covers the original Python code in `src/`, the tests in `tests/`, and the PowerShell builder `excel/build_excel.ps1`. [MIT license](LICENSE)

This is an educational portfolio project in sports analytics and statistical forecasting.
