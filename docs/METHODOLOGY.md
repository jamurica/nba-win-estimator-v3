# Forecasting methodology

This document records the selection protocol and results for the five-season historical evaluation. The archive, date convention, and source license are documented separately. [Data sources](DATA_SOURCES.md)

## Forecast outputs

Each forecast identifies the home team, away team, game date, and information cutoff. Let `margin` be expected home points minus expected away points and `total` be expected combined points. Expected home points are `(total + margin) / 2`, and expected away points are `(total - margin) / 2`. The away win probability is one minus the home win probability.

## Pregame information

For date-only sources, build every forecast for date `D` from completed games dated before `D`. Update team histories and Elo after producing the day's features. Preserve missing history explicitly, and fit any imputation and scaling within the training window. Store the source and date convention with the game data.

Use the 5,733 verified non-neutral regular-season games as the primary evaluation cohort. Completed games at neutral sites and other stages can still update earlier team history, with zero Elo home advantage for neutral games. The score archive supports earlier results, rolling points for and against, Elo, and days since the previous game. Efficiency ratings and pace require verified box-score inputs or other dated sources.

## Chronological evaluation

Fit on seasons ending in 2019–2020 to predict 2021, then expand the training window through 2021 to predict 2022. Select the win probability model and its calibration on these development forecasts. Refit on all four development seasons and score the final season ending in 2023. During this final period, update histories with earlier results while keeping fitted parameters fixed.

Elo uses an initial rating of 1,500, a K factor of 20, a 100-point home advantage and 75% carryover toward 1,500 between seasons. Form and rest histories start fresh each season. The rolling averages use up to five completed games from the current season and require at least one result.

The two logistic models use `C=1`. One uses only the Elo differential and the other adds the difference in rolling margins and days since the previous game, capped at seven per side. Ridge margin (`alpha=10`) uses the same three predictors. Ridge total (`alpha=10`) uses the average of the two teams' rolling combined score averages, computed from points for and against. Each fitted model uses its training medians and population standardization with a missing indicator for each input. The margin model maps the projected home-minus-away margin to `Φ(margin / sigma)`, where `sigma` is the population standard deviation of its training residuals. [Ridge regression reference](https://scikit-learn.org/stable/modules/linear_model.html#ridge-regression-and-classification)

Use pooled walk-forward log loss to select the win probability model. Among candidates within 0.001 log loss of the best model, prefer the training home win rate, Elo, Elo-only logistic, full logistic, then the Ridge margin probability in that order. Fit a sigmoid on 2021 out-of-sample probabilities for the selected variable model and test it on 2022. Accept it only if it reduces log loss by more than 0.001, and refit the accepted sigmoid on the two development folds. Report Brier score, accuracy at 0.5, ROC AUC, and expected calibration error (ECE) over ten equal-width bins. Use MAE and RMSE for margin and total. [Scoring reference](https://scikit-learn.org/stable/modules/model_evaluation.html#log-loss) · [Calibration curves](https://scikit-learn.org/stable/modules/calibration.html#calibration-curves)

## Development results

| Forecast season | Training games | Evaluated games | Ridge probability log loss | Elo log loss |
| --- | ---: | ---: | ---: | ---: |
| 2020–21 | 2,195 | 1,080 | 0.65006 | 0.66624 |
| 2021–22 | 3,275 | 1,230 | 0.63559 | 0.65267 |

On the pooled 2,310 games, log loss was 0.64236 for the Ridge margin probability, 0.64410 for full logistic, 0.64481 for Elo-only logistic, 0.65901 for Elo and 0.69068 for the training home win rate. In the ablation, adding form and rest together improved full logistic by 0.00070. The forward sigmoid trial increased the selected candidate's log loss from 0.63559 to 0.63598. The frozen selection retained the raw Ridge margin probability.

## Final evaluation

The final fit used 4,505 development games. The holdout comprised 1,228 non-neutral regular-season games from October 18, 2022 through April 9, 2023. Training residual sigma was 13.8066 points. Elo inputs were available throughout, and the form, rest and scoring inputs were each missing in 16 fixtures. The model handled these fixtures using its training transforms.

| Probability model | Log loss | Brier | Accuracy | ROC AUC | ECE |
| --- | ---: | ---: | ---: | ---: | ---: |
| Training home win rate | 0.68088 | 0.24388 | 58.14% | 0.5000 | 0.02272 |
| Elo | 0.65402 | 0.22992 | 62.79% | 0.6495 | 0.04674 |
| Logistic with Elo only | 0.64893 | 0.22833 | 62.54% | 0.6495 | 0.02981 |
| Full logistic | 0.64713 | 0.22772 | 61.48% | 0.6498 | 0.03570 |
| Selected Ridge margin probability | 0.64727 | 0.22789 | 61.56% | 0.6482 | 0.03709 |

Full logistic had the lowest log loss on the final period by 0.00014. Elo led accuracy at the 0.5 threshold. The development selection remained in use. The selected model's paired log loss difference versus Elo was −0.00675, with an approximate 95% interval [−0.01474, 0.00078]. The interval includes zero. Versus the training home win rate, the difference was −0.03361 [−0.04719, −0.02135]. Intervals resample nonoverlapping 14-day calendar blocks with replacement using 2,000 replicates and seed 2026. There were 13 blocks in the holdout.

| Target | Training mean MAE | Ridge MAE | Training mean RMSE | Ridge RMSE |
| --- | ---: | ---: | ---: | ---: |
| Home minus away margin | 10.91 | 10.21 | 13.67 | 13.00 |
| Combined points | 16.11 | 14.89 | 20.63 | 19.12 |

Ridge reduced margin MAE by 0.70 points [0.50, 0.96] and total MAE by 1.22 points [0.82, 1.62] under the same block procedure. Forecasts averaged 0.54 points below actual margins and 1.95 below actual totals. The 90th percentiles of absolute error were 21.65 and 31.35 points respectively. These are aggregate statistics for the single test season.

The historical archive supplies scores and dates. Exact pregame power rankings, smoothed opponent buckets, pace, efficiency and the original PPG splits are unavailable for this benchmark. Legacy A/B/C therefore have no historical comparison on the common cohort. Their verified formula reproduction is documented separately. Calendar-day cutoffs approximate result availability when tipoff and observation timestamps are absent. [Legacy findings](KNOWN_ISSUES.md)

## Excel exports

`data/exports/modeling/holdout/games.csv` carries matchup identifiers, dates and exclusive cutoffs, observed scores, model probabilities, margin, total, projected scores, and four raw pregame predictors. Blank predictors represent missing inputs. `model_parameters.json` gives the fitted medians, centers, scales, intercepts and ordered coefficients, plus the margin residual sigma and the SHA-256 of the frozen selection. A spreadsheet can recover a fitted linear score by imputing from the exported medians, applying `(value - center) / scale` to each input, and appending the corresponding missing indicators before the coefficient product. Observed outcomes in the file support evaluation and display.

Replaying the exported coefficients reproduced all six outputs for each of the 1,228 fixtures. A separate desktop Excel check matched those outputs on two complete and two missing-input fixtures within an absolute tolerance of `1e-10`.
