# NBA Win Estimator v3

NBA Win Estimator began as a personal Excel and Power Query project for forecasting NBA games. The original workbook combines three hand-built methods based on team standings and power rankings, pace and efficiency ratings, and scoring averages.

The goal of v3 is to keep Excel as the main interface and add a reproducible Python workflow for historical data, pregame features, and model evaluation. The planned outputs are win probabilities for both teams, the expected home-minus-away point margin, the expected total points, and projected team scores.

## Development status

The workbook audit, five-season historical import, and chronological model evaluation are complete. Selected legacy calculations match desktop Excel on synthetic cases. The workbook integration will use the fitted parameters and dated forecasts exported by Python. [Legacy findings](docs/KNOWN_ISSUES.md) · [Data source](docs/DATA_SOURCES.md) · [Evaluation and export contract](docs/METHODOLOGY.md)

## Run the historical evaluation

Create and activate a Python 3.13 virtual environment, then run these commands from the repository root.

```shell
python -m pip install -e ".[dev,plots]"
python -m nba_win_estimator.data --fetch --output data/processed/games.csv --manifest data/processed/games.manifest.json
python -m nba_win_estimator.backtest develop
python -m nba_win_estimator.backtest holdout
python -m nba_win_estimator.diagnostics --figures-dir assets
python -m pytest -m "not excel_com"
```

The first import downloads the pinned archive. Subsequent runs reuse the local cache after verifying its checksum. For a local copy of that snapshot, use `--input PATH` on the importer and `--snapshot PATH` on both backtest commands. Development saves the selected configuration before the holdout command reads the final season. Predictions, metrics and fitted parameters are written to `data/exports/modeling/holdout/`. To reproduce the run in a fresh directory, pass `--output-dir` to `develop` and point `holdout --selection` to its `selection.json`.

## Held-out results

On 1,228 games from the 2022–23 regular season, the selected Ridge margin probability reached log loss **0.64727** compared with **0.65402** for Elo. The paired 95% block-bootstrap interval for the difference includes zero. The full logistic model scored 0.64713 on this period. Model selection was finalized on the earlier seasons. Ridge margin and total MAE were **10.21** and **14.89** points versus **10.91** and **16.11** for the training means. [Full evaluation and limitations](docs/METHODOLOGY.md#final-evaluation)

![Reliability diagram and forecast probability distribution on the 2022–23 holdout](assets/holdout_calibration.png)

![Point margin and total forecast errors on the 2022–23 holdout](assets/holdout_point_errors.png)

## Data and intended use

The source workbook and raw working data are stored locally. The data-source documentation will record the terms that govern access and reuse for each source selected during the audit.

This is an educational portfolio project in sports analytics and statistical forecasting.
