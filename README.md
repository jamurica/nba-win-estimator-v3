# NBA Win Estimator v3.2

NBA Win Estimator began as a personal Excel and Power Query project for forecasting NBA games. The original workbook combines three hand-built methods based on team standings and power rankings, pace and efficiency ratings, and scoring averages.

Excel remains the main interface in v3. It displays win probabilities for both teams, the expected home-minus-away point margin, total points, and projected team scores. Python imports and validates the historical results, builds date-grouped pregame features, and evaluates models in chronological order. Excel reads the local `games.csv` export through Power Query and applies the fitted parameters with worksheet formulas. [Evaluation and export contract](docs/METHODOLOGY.md)

## Daily forecasts and forecast journal

Open the public [v3.2 Demo workbook](excel/NBA_Win_Estimator_v3.2.xlsx) in desktop Excel to explore the interface with fictional data. The [illustrated user guide](docs/USER_GUIDE.md) covers setup, daily use, results, model training and troubleshooting.

For live use on Windows, set up the local history and build `outputs/NBA_Win_Estimator_DAILY.xlsx` as described in the guide. Save and close the workbook, then double-click `update_forecasts.cmd` and select **Daily Update**. The launcher fetches the latest schedule and results with BALLDONTLIE Free, settles previous forecasts, replays Elo, records new pregame predictions and refreshes the workbook. Open the daily workbook to see the updated slate.

- **Results Input** accepts saved scores for eligible fixtures. The API confirms matching scores and surfaces disagreements for review.
- **Forecast Journal** retains issued forecasts, input provenance, results and error metrics. **Elo Tracker** shows the ratings and form of all 30 teams.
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

The GitHub Actions workflow runs lint and the offline Python and workbook-package tests. Run `python -m pytest -m excel_com` in a Windows session with desktop Excel installed and closed to check formula recalculation and the local Power Query refresh.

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
