# NBA Win Estimator v3

NBA Win Estimator began as a personal Excel and Power Query project for forecasting NBA games. The original workbook combines three hand-built methods based on team standings and power rankings, pace and efficiency ratings, and scoring averages.

The goal of v3 is to keep Excel as the main interface and add a reproducible Python workflow for historical data, pregame features, and model evaluation. The planned outputs are win probabilities for both teams, the expected home-minus-away point margin, the expected total points, and projected team scores.

## Development status

The v3 modernization is in its initial setup. The workbook audit and historical data review will establish which legacy calculations can be reproduced and which sources can support a chronological backtest.

## Roadmap

1. Audit the legacy workbook, including formulas, Power Query connections, pivot tables, and the data model.
2. Verify and correct the legacy calculations where the original inputs are available.
3. Build historical features from information available before each game. Compare the legacy methods, home advantage, Elo, and regularized models using chronological validation.
4. Build an Excel dashboard for game entry and predictions, with the data cutoff and model version visible alongside the results.
5. Document the setup, data sources, methods, verified results, and remaining limitations.

## Data and intended use

The source workbook and raw working data are stored locally. The data-source documentation will record the terms that govern access and reuse for each source selected during the audit.

This is an educational portfolio project in sports analytics and statistical forecasting.
