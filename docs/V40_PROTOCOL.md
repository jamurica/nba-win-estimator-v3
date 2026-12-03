# v4.0 score-model evaluation protocol

## Population and chronology

Use the verified NBA score history from 2018–19 onward. Results are ordered by NBA Eastern game date. Build the features of every game on a date before applying any result from that date. Keep the final score, estimated game possessions, and per-possession efficiency of the target game out of its feature row. Regular-season games at non-neutral sites form the comparison cohort. Report the number of eligible games and data coverage, including fixtures without valid team box scores. Read the same fixtures for each paired comparison.

| Period | Role |
| --- | --- |
| 2018–19 to 2021–22 | Initial expanding-window fits and historical state |
| 2022–23 and 2023–24 | Chronological folds for bounded hyperparameter and single-model selection |
| First two thirds of 2024–25 NBA game dates | Out-of-sample base forecasts for weight estimation and forward selection of the fusion method |
| Last third of 2024–25 NBA game dates | Out-of-sample probability and prediction-interval estimation |
| 2025–26 and the observed portion of 2026–27 | Retrospective comparison with the frozen v3 production benchmark |
| Future NBA dates after candidate registration | Prospective shadow comparison with actual pre-tipoff records |

Fit each fold's preprocessing and base-model coefficients with earlier game dates. Use expanding fits for the 2024–25 fusion folds. Refit the base models on the dates before the calibration block and score the entire calibration block with those parameters. Fit fusion only with the weight block. Use the subsequent calibration block for each model's margin error distribution and joint team-score residuals. The ordering applies to every candidate, including the arithmetic mean and any regularized weights. Keep the v3 freeze and its published experiments intact. Earlier versions examined portions of the retrospective comparison period. Label those results accordingly. Assign an actual issuance timestamp only in the live updater after verification of the available source snapshots, schedule, and tipoff.

## Models and selection

Compare M1 Ridge margin and total, M2 opponent-adjusted scoring, M3 expected possessions times team efficiency, and M4 regularized gradient boosting. Use a small predetermined set of configurations for each model. Compare a selected single model, equal weights, one weight vector for margin and total, and two weight vectors. Weights are finite and nonnegative and each vector sums to one. Estimate weights with squared error and assess fusion methods on forward splits within the weight block. The mean of home and away MAE drives selection. Prefer the less complex approach in a tie. Repeat the common-game comparison on the report periods with the selection frozen.

The home score is half of total plus margin. The away score is half of total minus margin. Apply a consistent nonnegative score projection if needed and derive margin and total from the resulting scores. Use residuals from the calibration block to estimate normal and empirical win probabilities. Evaluate calibration and predictive intervals separately. Combine the two errors of each paired residual into a margin error and a total error before taking interval quantiles. Assess central 80% and 95% intervals.

Report point MAE and RMSE for the two teams, margin and total. Report Log Loss, Brier score, ROC AUC, accuracy, calibration, interval coverage and interval width where defined. Include season and phase results, error correlations, the stability of learned weights, and a bounded feature-group ablation. Use a paired calendar-block bootstrap for retrospective differences. Mark small or undefined metrics and preserve the prospective sample count alongside quality.

## Operational evaluation

Register each candidate with a checksum, feature version, provenance, training and calibration dates, configuration, and validation statistics. Preserve versions and join prospective forecasts to finalized results using the fixture ID and verified schedule. The daily job runs inference. Periodic fits use a new version and ordered blocks, and exclude data assigned to evaluate that version. A model trained after an outcome is observed cannot supply that game's prospective forecast. Use the existing frozen v3 Champion for routine predictions and identify any fallback. Missing possession inputs have an explicit status. Replacing the production Champion requires sufficient prospective evidence and owner approval.
