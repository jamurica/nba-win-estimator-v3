# Changelog

## v4.1.0

- Added a prospective evaluation of manual bookmaker total lines. **Market Lines** records the main over/under line per game. Each change is an immutable revision with its import time, default odds and tier thresholds. A line recorded at or after tipoff is kept but excluded.
- Ensemble artifacts (schema 2) now store empirical total residuals. They give over, under and push probabilities, the fair line, expected value at the default odds, break-even odds and an alternative-line ladder. Schema-1 artifacts still load and forecast unchanged and show **Retrain candidate for O/U** for market probabilities.
- Added provisional A, B and PASS tiers from expected value and the five-model total range. Model disagreement can only lower a tier. Tiers are hypotheses under evaluation.
- Settled lines against accepted finals with cumulative and rolling 30/100/300 results by tier. Results include Wilson 95% intervals, ROI, pushes, ensemble and line total errors, and Brier score and log loss against 50% baselines. Calibration appears from 100 settled lines.
- Added a retrospective PIT report for the ensemble total. The first schema-2 candidate reruns the fixed protocol so that the report stays out of sample.
- The SQLite journal migrates additively to schema 2 with append-only market tables and a verified `pre_v41` backup. v4.0 code does not open a migrated journal.
- Added the v4.1 workbook with **Market Lines**, **Market Journal** and **Market Evaluation**, a market block in **Daily Ensemble Forecasts**, single-game market details and launcher operation `14` **Import Market Lines**. All v3.2 and v4.0 queries, tables and columns are unchanged.

## v4.0.0

- Added M1–M4 forecast ranges to the daily view for both team scores, game total, home margin, and home win probability. The view flags large spreads and incomplete inputs.
- Added a date-filtered Daily Ensemble Forecasts view with local Poland tipoff, component scores, and model metrics. The Forecast Journal opens with one Champion forecast per fixture and links to all saved versions.
- Added four score models using date-grouped scoring, team effects, verified possession estimates and gradient boosting.
- Added chronological weight selection, normal and empirical win probability comparisons, and calibrated prediction intervals based on paired score residuals.
- Registered checksummed ensemble versions and individual components for immutable shadow issuance, with an explicit scores-only fallback when the ensemble is unavailable.
- Added common-fixture comparisons of score errors, probability quality and coverage in retrospective and prospective cohorts.
- Added Ensemble Forecast and Model Comparison in the macro-free workbook and ensemble training and evaluation in the daily launcher.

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
