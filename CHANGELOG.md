# Changelog

## v3.2.0

- Added an append-only SQLite forecast journal with additive migration and verified backups. It stores model versions, pregame inputs and distinct result revisions.
- Added manual score entry, API confirmation, explicit conflict resolution and deterministic daily Elo history for all 30 teams.
- Added prospective quality monitoring by model version and rolling sample, with calibration and common-game comparisons.
- Added a local model registry, periodic Ridge refits, a shadow challenger and explicit activation and rollback controls.
- Added an offline chronological experiment for E0–E3 team strength, the v3 and v3.1 models, and expanding and rolling refits.
- Added a macro-free daily workbook and one Windows launcher for update, training, comparisons and backup. Published an illustrated guide and a fictional Demo workbook.

## v3.1

- Added the rate-limited BALLDONTLIE Free updater, continuous Elo history through the current season and append-only storage for issued forecasts and final scores.
- Added the v3.1 desktop Excel builder with Current Forecast, date-filtered Daily Forecasts, stored Historical Replay, Demo, History Quality and Live Quality.
- Evaluated score-based PPG, home/away splits and previous-season weighting against the four-predictor baseline on eight completed seasons.

## v3

- Audited the legacy workbook and verified a native Excel save on a disposable copy.
- Documented the historical data source, known legacy issues, and chronological evaluation protocol.
- Set up Python packaging, lint configuration, and a separate marker for desktop Excel integration tests.
- Added a strict five-season results import with a checksum-verified cache and date-grouped pregame features.
- Reproduced the legacy formulas and checked selected corrections against desktop Excel using synthetic inputs.
- Added chronological home-rate, Elo, logistic and Ridge comparisons with a frozen development selection and a separate final evaluation.
- Exported per-game forecasts and fitted parameters for Excel, and generated aggregate calibration, point-error and uncertainty diagnostics.
- Added the macro-free Excel v3 dashboard, fictional matchups, local CSV replay via Power Query, and desktop Excel integration checks.
- Added a private build that retains the legacy workbook objects and corrects the weighted mean and away ATS formulas.
- Licensed the original source code, tests, and workbook build script under MIT.
