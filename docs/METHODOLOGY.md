# Forecasting methodology

This protocol defines the planned historical evaluation. The data audit and experiment reports will record the eligible seasons and the model configuration used for each run.

## Forecast outputs

Each forecast identifies the home team, away team, game date, and information cutoff. Let `margin` be expected home points minus expected away points and `total` be expected combined points. Expected home points are `(total + margin) / 2`, and expected away points are `(total - margin) / 2`. The away win probability is one minus the home win probability.

## Pregame information

For date-only sources, build every forecast for date `D` from completed games dated before `D`. Update team histories and Elo after producing the day's features. Preserve missing history explicitly, and fit any imputation and scaling within the training window. Store the source and date convention with the game data.

Use the 5,733 verified non-neutral regular-season games as the primary evaluation cohort. Completed games at neutral sites and other stages can still update earlier team history, with zero Elo home advantage for neutral games. The score archive supports earlier results, rolling points for and against, Elo, and days since the previous game. Efficiency ratings and pace require verified box-score inputs or other dated sources.

## Chronological evaluation

With five complete seasons, reserve the latest season as the final holdout. Use the first two seasons for initial fitting, score the third, expand the training window, and score the fourth. Select hyperparameters, features, and calibration from this development period. Refit on the development data before forecasting the holdout. During the holdout, update pregame histories with earlier results while keeping fitted parameters fixed.

Compare a training-window home win rate, Elo, regularized logistic regression, regularized point-margin regression, and regularized total-points regression. Compare projected margin and total with training-window mean baselines. Where the necessary inputs are available, report original and corrected legacy calculations with their own coverage and parity checks. Estimate any dispersion used to turn margin predictions into win probabilities from training residuals or earlier out-of-sample residuals.

Use pooled walk-forward log loss to select the win probability model. Among candidates within 0.001 log loss of the best model, favor a model with fewer inputs and a simpler Excel integration. Use Brier score and reliability plots to describe calibration. For a sigmoid calibrator, fit on earlier out-of-sample predictions, compare metrics on later development predictions, and freeze the decision before the holdout. Report accuracy and ROC AUC as supporting measures. Use MAE and RMSE for margin and total predictions.

Run a limited feature ablation during development. For uncertainty on paired metric differences, resample contiguous date blocks within seasons where the sample permits. Compare results on common scored games so differences in input coverage remain visible.
