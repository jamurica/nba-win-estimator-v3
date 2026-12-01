# NBA Win Estimator v3

NBA Win Estimator began as a personal Excel and Power Query project for forecasting NBA games. The original workbook combines three hand-built methods based on team standings and power rankings, pace and efficiency ratings, and scoring averages.

The goal of v3 is to keep Excel as the main interface and add a reproducible Python workflow for historical data, pregame features, and model evaluation. The planned outputs are win probabilities for both teams, the expected home-minus-away point margin, the expected total points, and projected team scores.

## Development status

The workbook audit, a native Excel save test on a disposable copy, and the five-season historical import are complete. The Python implementation of selected legacy calculations matches desktop Excel on synthetic cases. Historical model evaluation is the next milestone. [Legacy findings](docs/KNOWN_ISSUES.md) · [Data source](docs/DATA_SOURCES.md) · [Evaluation protocol](docs/METHODOLOGY.md)

## Run the historical import

Create and activate a Python 3.13 virtual environment, then run these commands from the repository root.

```shell
python -m pip install -e ".[dev,plots]"
python -m nba_win_estimator.data --fetch --output data/processed/games.csv --manifest data/processed/games.manifest.json
python -m pytest -m "not excel_com"
```

The first import downloads the pinned archive. Subsequent runs reuse the local cache after checking its checksum. Use `--input PATH` in place of `--fetch` to import a local copy. The normalized games and provenance manifest are written under `data/`.

## Roadmap

1. Audit the legacy workbook, including formulas, Power Query connections, pivot tables, and the data model.
2. Verify and correct the legacy calculations where the original inputs are available.
3. Build historical features from information available before each game. Compare the legacy methods, home advantage, Elo, and regularized models using chronological validation.
4. Build an Excel dashboard for game entry and predictions, with the data cutoff and model version visible alongside the results.
5. Document the setup, data sources, methods, verified results, and remaining limitations.

## Data and intended use

The source workbook and raw working data are stored locally. The data-source documentation will record the terms that govern access and reuse for each source selected during the audit.

This is an educational portfolio project in sports analytics and statistical forecasting.
