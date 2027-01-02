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

## Evaluation exports

`data/exports/modeling/holdout/games.csv` carries matchup identifiers, dates and exclusive cutoffs, observed scores, model probabilities, margin, total, projected scores, and four raw pregame predictors. Blank predictors represent missing inputs. `model_parameters.json` gives the fitted medians, centers, scales, intercepts and ordered coefficients, plus the margin residual sigma and the SHA-256 of the frozen selection. A spreadsheet can recover a fitted linear score by imputing from the exported medians, applying `(value - center) / scale` to each input, and appending the corresponding missing indicators before the coefficient product. Observed outcomes in the file support evaluation and display.

Replaying the exported coefficients reproduced all six outputs for each of the 1,228 fixtures. A separate desktop Excel check matched those outputs on two complete and two missing-input fixtures within an absolute tolerance of `1e-10`.

## v3.1 live forecasting

The original v3 fit is the live baseline. Every update replays eligible final scores from 2018–19 to the current season. Following the v3 rules, Elo carries across seasons with shrinkage toward 1,500. Recent form, scoring and rest start fresh each season. Play-in, playoff and NBA Cup championship scores update the state, and neutral games receive zero Elo home advantage. Pregame values use only completed games with an earlier NBA league date. Scheduled fixtures have separate identities and carry no outcome. The UTC feature cutoff records the end of the source extraction that supplied the prior-date results.

The updater stores forecast IDs, league date, schedule revision, source and model fingerprints, generation time and projections in SQLite before writing the exports that the app reads. It verifies a scheduled status and issuance before the reported tipoff. A repeated issuance with the same fixture revision, model and inputs reuses the saved projection. Final scores and subsequent corrections are appended as independent observations. Live metrics use the earliest forecast for the matching fixture, league date, home/away identities and active model that precedes the final observation's tipoff timestamp. Coverage denominators are observed finals since the first update with a usable tipoff. Live evaluation begins when a result arrives.

## v3.1 expanded score experiment

The experiment uses eight completed seasons, 2018–19 through 2025–26. It fits each fold using only earlier seasons and scores non-neutral regular-season games. Fold-specific parameters and cohort IDs are stored with each export. After four development folds in 2021–22 through 2024–25, the selection and input fingerprint are frozen. The separately invoked final evaluation uses 2025–26. The original 2022–23 v3 test remains the published v3 benchmark.

The baseline refits the four original predictors. Expanded models also use pregame season scoring and venue-specific scoring offsets. Neutral games contribute to overall points per game and are excluded from home and away samples. The prior-weight candidate blends previous-season averages with the current rolling window while a team has fewer than five completed games. The previous-season weight is `max(5 - n, 0)` for `n` current games. The development comparison prefers the unweighted model when it is within 0.001 log loss of the best expanded candidate. The existing model remains the live default.

| Evaluation | Model | Games | Log loss | Brier | Margin MAE | Total MAE |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Development | Four predictors | 4,909 | 0.62628 | 0.21844 | 10.85 | 15.02 |
| Development | PPG and venue | 4,909 | 0.62605 | 0.21818 | 10.86 | 14.91 |
| Development | PPG, venue and prior weighting | 4,909 | 0.62547 | 0.21798 | 10.85 | 14.89 |
| 2025–26 holdout | Four predictors | 1,225 | 0.60382 | 0.20805 | 11.45 | 15.61 |
| 2025–26 holdout | PPG and venue | 1,225 | 0.60024 | 0.20639 | 11.42 | 15.65 |

Prior weighting reduced development log loss from 0.70130 to 0.69258 in the 315 early-season games. The four-predictor baseline recorded 0.66490 there. The pooled difference between expanded variants was below the 0.001 selection threshold, so the final test compared the unweighted model with the baseline. The unweighted model improved holdout win-probability metrics and slightly reduced margin error. The baseline had lower total-points MAE.

To reproduce the experiment after downloading the historical bridge, run these offline commands in order. The holdout export contains 6,134 unique out-of-sample baseline forecasts, with 1,225 rows marked as the independent test. Expanded comparison forecasts have their own export.

```powershell
python -m nba_win_estimator.v31_experiment develop
python -m nba_win_estimator.v31_experiment holdout
```

## v3.2 forecast journal and periodic learning

### Forecasts and results

All dates used for feature cutoffs are NBA Eastern league dates. A fixture must have a verified scheduled UTC tipoff later than the forecast timestamp. The feature state for that date contains accepted final results from earlier league dates. A game without an accepted result never enters the feature state, and training stops before the first date with such a game ([One game does not stop the others](#one-game-does-not-stop-the-others)).

The SQLite journal stores immutable forecast payloads and a separate history of fixture observations, score revisions and explicit resolutions. Each forecast records the raw predictors, training-median imputation, model version and parameter hash alongside its outputs. The earliest eligible forecast for each fixture and model version is used for monitoring. Identity and orientation must agree with the effective result. A schedule revision must still place the forecast before the earlier known tipoff. v3.1 forecasts retain the inputs that were actually recorded at issuance.

Matching manual and provider scores become API-confirmed. Disagreements remain open until an operator records the chosen source and the reason. All accepted finals feed the same date-grouped feature and Elo replay. The daily Elo export contains before and after ratings, form and game counts for all 30 teams. Season carryover and game deltas are recorded separately.

From v5.2.0 the column `status_first_seen_utc` of `results_queue.csv` is the time when the journal first saw a game with its present date and status. Scheduled, live and final count as one status, and a postponement and the new date that follows it as one change. Only the Summary page of the app reads it, to tell whether a postponement was known before the first tipoff of a night. From v5.2.1 `report_opens_utc` is the time from which a final score of the game can be typed; it is blank for a game that was called off.

From v5.10.0 `schedule_changes.csv` lists, for each game and each date it was once planned for, when the journal first saw that it had left that date. A second postponement does not change the time of the first one, and a game that is back on its old date has not left it. Only the Summary page reads it, for the first tipoff of a night.

### One game does not stop the others

From v5.2.1 a problem with one game leaves out or marks that game, Daily Update names it and ends with Review, and the other games get their forecasts. The journal is the memory: it keeps every game that was ever listed, so a game that disappears from a newer read of its date is noticed.

| Problem | What happens |
|---|---|
| A game seen before is missing from a newer read of its date | The provider is asked for this one game by its ID. A new date, a postponement or a cancellation is recorded. If the answer does not help, the last observation is kept and marked as unverified: no forecast, and the game does not count as played, not even when a final score was seen before. A typed score of such a game counts, and the provider is still asked for seven days so that the two are compared |
| An earlier game has no final score | It waits. A final score can be typed from six hours after the scheduled tipoff, also while the provider still lists the game as scheduled or in progress. A later final from the provider confirms the typed score or opens a conflict |
| A game was not read again since its tipoff | As before, a final score can be typed from three hours after the scheduled tipoff |
| A game has no valid tipoff time | No forecast. A valid tipoff lies on the NBA date of the game in Eastern time and is not midnight. Its final score can be typed from six hours after the end of its NBA date. Its result counts in the history, but no forecast and no line is graded against it |
| A row cannot be read, or its status is unknown | No forecast and no result for this game |
| The provider lists one team twice on a date, or the same final of two teams at most two days apart | One of the two is wrong and nobody can say which, so both count as listed. Daily Update names them while the date is still read |
| The provider has the same two teams twice on one date, or a game under a new ID | One of the two is used, the other is marked as cancelled and named. Two teams meet once a date, so a meeting never counts twice, also when one of the scores was typed. With two different final scores neither counts until one is typed |
| A neutral-site game is not on the schedule of its date | A warning. If the teams meet on another date, that game keeps the venue the provider lists, a normal home game, until `NEUTRAL_GAMES` says otherwise |
| A typed score and the provider's differ | The game counts for nothing until the conflict is decided |
| The provider takes a final score back | The game has no result again. If an earlier typed score differs from the score taken back, the typed one is not used by itself, also when the conflict was decided before: that is a new conflict to decide, each time it happens. A score typed after the provider's last word counts |
| The provider changes a final score, its date or its teams | The newer version counts, and Daily Update names both once |
| A game of the opening slate is not known | A warning until it is recorded in `SCHEDULE_EXCEPTIONS`. Without any game of that slate the season is not read from its start, which is an error |

**What a missing result changes.** Elo, form, scoring and rest are computed from the accepted games, so for the two teams of an unsettled game they are one game behind until it is settled. Forecasts already issued are not changed. Training, the training readiness counts and the bias of a new fit use only the games before the first unsettled one, so a hole in the results is never trained on.

The forecasts of a date still wait until the earlier games are over, also shortly after midnight Eastern: the first forecast of a game is the one that is evaluated, so it needs their results. A game that is not over four hours after its tipoff, or is missing, does not hold them back. What Daily Update says once, such as a new date or a changed final, is said by the next update that completes if one fails.

At most twelve games are asked for by ID in one operation, 15 seconds apart and only while the schedule stays fresh enough for forecasts; the rest are asked for first at the next update. A list that leaves out more than 15 known games at once, a full NBA date, says nothing about single games: it is treated as incomplete, and the update stops without recording anything. The check of a finished season still requires a complete season and names what is missing. A game that was moved or cancelled for good is recorded by hand in `SCHEDULE_EXCEPTIONS` (`current_data.py`), and the check then accepts it.

### Prospective monitoring and registry

The monitor reports issued, unique and settled forecasts and coverage among known finals since the model's first forecast. It reports Accuracy, Brier Score, Log Loss, ROC AUC with two classes, margin and total MAE and RMSE, signed errors and feature completeness. The last 30, 100 and 300 settled fixtures form rolling windows. ECE and calibration bins require at least 100 cases.

The periodic trainer rebuilds valid pregame features and fits the existing Ridge margin and total models. It learns the imputation, scaling and residual dispersion on the fitting segment. An earlier-date fit scores the latest fifth of training dates for chronological validation. The final candidate refits on the full eligible window, so that validation is an internal diagnostic. The versioned registry records the cohort, settings, parameters, checksum and decisions. The default champion is the original frozen v3 fit. The newest eligible candidate can issue shadow forecasts via Daily Update.

Promotion requires at least 100 shared prospectively settled games after candidate training, with both outcome classes. Log Loss must improve by 0.001 over the champion and match or improve on Elo. The allowed increases are 0.001 for Brier Score, 0.02 for ECE and 0.5 points for each point MAE. Applying a change additionally requires explicit confirmation. The previous approved champion can be restored.

`promotion_gate.csv` (v4.5) reports this evidence for each eligible candidate against the active model: the common games, both models' metrics, the Elo log loss, and whether the gate passes and why not. Daily Update and the model operations write it beside `model_registry.csv`. It only reports; activation applies the gate itself.

### Team strength research

E0 is the original Elo. E1 tunes the update step, home advantage and seasonal carryover on the 2022–23 through 2024–25 development seasons. E2 adjusts E1 updates by a bounded log-margin multiplier and evaluates a correction for the winner's pregame rating. E3 learns a separate matchup probability from Elo, recent form, season record, mean margin and strength of schedule. It compares windows of 5, 10 and 15 games, an exponential mean and selected feature omissions. E3 inputs for Ridge are generated with weights fitted on earlier seasons.

Models are compared on common non-neutral regular-season fixtures. The study also replays the frozen v3, a newer four-predictor fit, the v3.1 scoring and venue variant and expanding or rolling refits every 400 newly available observations. The season ending in 2026 has an existing v3.1 evaluation. The later season is evaluated chronologically as retrospective research. Local receipts preserve input and fixture hashes, ratings, computation times and results. The historical benchmark reports above remain available.

## v4.0 score ensemble

The score models use the same NBA Eastern cutoff for training and live inference. Games on one NBA date contribute to the state after all fixtures on that date receive their pregame features. Recent form uses earlier results in the current season. Seasonal and venue averages shrink towards prior-season observations when available. Team strength uses E0, season results, average scoring margin, and the earlier pregame Elo of opponents. [Chronological protocol](V40_PROTOCOL.md)

### Score models and weights

- **M1, Ridge margin and total** fits the signed home margin and combined points, using the existing four-predictor representation as its starting point.
- **M2, opponent-adjusted scoring** uses separate offense and defense team effects with Ridge regularization. It estimates the two scores using points for and against by venue, recent form, opponent strength and league scoring.
- **M3, possessions and efficiency** estimates team possessions as `FGA + 0.44 * FTA - OREB + TOV` using verified total turnovers. The average across both teams estimates game possessions. Pace scales that estimate to 48 minutes using the verified game duration. The scoring-efficiency target uses 100 times a team's points divided by the shared estimate. The historical rating features use the previous team's and opponent's separate estimated possessions for offense and defense. A fitted full-game possession component and the two scoring-efficiency estimates yield both projected scores. The model also uses eFG, turnover rate, offensive rebounding and free throw rate from earlier dates. The target game's box score supplies the postgame labels.
- **M4, gradient boosting** fits bounded-depth regressors with a small, predetermined search, using the earlier score, context, strength, pace and efficiency features.
- **M5b, dynamic team strength** (optional, from v5.1.0) follows each team's attack and defence from game to game and adds the effects of the schedule. [M5b in the ensemble](#m5b-in-the-ensemble)

An ensemble names its own members. Artifacts trained before v5.1.0 have M1–M4; a new one has M1–M4 and M5b, or M1–M4 when that recipe is chosen.

The fusion compares a selected single model, equal weights and constrained common or separate weights for margin and total. Both sets of learned weights are nonnegative and sum to one. The final score pair determines the signed margin and total. Normal, empirical and sigmoid win estimates are compared using later calibration data. The central 80% and 95% score intervals use paired residuals so both score errors contribute to the joint margin and total uncertainty.

### Issuance and evaluation

The model registry verifies the local ensemble artifact by SHA-256. A Daily Update appends each available component and the ensemble to the same SQLite journal as the Champion. Stored fields include the versions, prediction cutoff, raw inputs, imputed values, source receipts, weights, win probabilities and prediction intervals. The update uses fixed parameters. A missing M3 output makes the fusion unavailable, and the production fallback is shown.

Use the retrospective and prospective comparison cohorts separately. The latter uses actual issued forecasts, joins finalized results by identity, and evaluates the earliest valid entries per version on common games. The published v3 and v3.1 experiments remain available alongside the v4 reports. A new periodic candidate uses a separate version and an earlier-date fitting, fusion and calibration sequence. The first operational release uses the frozen v3 Champion and allows v4 artifacts for shadow evaluation.

From v4.5, `daily_ensemble_forecasts.csv` also carries values that the v4.0 workbook computed in Power Query, so other readers such as the local app need no formula of their own. The new columns follow every earlier column:

- `range_min_*` and `range_max_*`: the lowest and highest value of the ensemble's members (M1–M4, and M5b in a five-member ensemble) for the home, away, total and margin points and the home win probability.
- `range_inputs`: `Complete` when all members have every metric, otherwise `Partial (n/4)`, or `(n/5)` with five members, or `Unavailable`.
- `range_wide_*`: 1 when the range, rounded to ten decimals, is at least 10 points for a team score or the margin, 15 for the total or 0.15 for the probability.
- `forecast_data_status`: `Fresh` or `Stale` for the team box scores behind the ensemble forecast, from the journal; blank for a Champion fallback row.
- `m5b_*`: the values of M5b. These columns come last and exist only when a five-member ensemble issued a forecast (from v5.1.0).

`forecast_journal_summary.csv` keeps one Champion forecast per fixture, chosen by a fixed rule. A settled forecast comes first, then one whose fixture was not revised, then the earliest issued.

### M5b in the ensemble

M5b is the model of the [team-strength study](TEAM_STRENGTH_PROTOCOL.md): a Kalman filter of each team's attack, defence, the scoring level and home advantage, with 12 schedule effects (rest, schedule density, travel, time zones and altitude, for the home and the away side). From v5.1.0 it can be the fifth member of an ensemble. The study's decision was made by the maintainer after its results; see [Dynamic team strength](#dynamic-team-strength-stage-11-continues-with-m5b).

- **Fixed parameters.** The 10 filter parameters and 12 effects were fitted once and are committed in `src/nba_win_estimator/team_strength_m5b.json` with a pinned SHA-256. A game of season *s* uses the parameters fitted on the seasons before *s*. The production fit covers 2018–19 to 2025–26 (9,519 games) and serves 2026–27 and later seasons. Two older fits, through 2023–24 and through 2024–25, are used only where a training window or a backtest reaches back into 2024–25 or 2025–26. Neither training nor a Daily Update fits or tunes them.
- **State.** For every forecast the filter replays the finished regular-season games of earlier NBA dates. Nothing of the state is stored, so a corrected score takes effect with the next update. Games of the forecast date never enter, also when they are already final.
- **Schedule facts** use only games finished before the forecast date, and the date and venue of the game itself. They count all stages, as in the study.
- **Neutral site.** As before, no ensemble forecasts a neutral-site game, so M5b does not either. The finished game does enter the state, with home advantage, travel, time zones and altitude at zero, because the source does not name the venue. After it, each team is taken to be back home.
- **Postponed and cancelled games** are not in the history. They count neither for the strength nor for the rest of a team. The game is forecast again on its new date.
- **A missing result of an earlier date** follows the existing rule: no new forecasts are issued until the result arrives. When only the box scores are late, the forecast of a five-member ensemble is marked *Stale* like any other, although M5b itself needs only the scores.
- **Failure.** If M5b cannot be computed, a five-member ensemble issues nothing. For the Active ensemble the Champion fallback is shown with the reason, and a total line without an earlier ensemble forecast of that day gets no price; a Candidate is not journaled in that update and the update ends in *Review*. A forecast of the other four members never appears under a five-member version.
- **Training.** M1–M4 are trained as before. M5b enters the same windows for the fusion weights, the calibration and the backtest, forecast date by date.
- **Finished seasons.** The fixed parameters belong to the results they were fitted on, so training a five-member ensemble first compares the finished seasons 2018–19 to 2025–26, all stages, with that fit. A game is its date and its two teams. Up to 5 games with another score, venue flag or stage are named in the log and stored in the artifact's provenance, and training goes on; the parameters stay as they are. With more, or with a missing or an added game, training stops before it downloads or fits anything and names the games. The committed file `team_strength_m5b_games.json` holds only checksums, no scores.
- **What an ensemble stores.** Artifact schema 3 holds the list of members, the parameters of M5b with their checksum, and the calibration residuals of the home and away points, paired by game. Nothing uses these paired residuals yet. Schema 1 and 2 artifacts load and forecast as before.
- **Unchanged.** The range and agreement rule of the model signal still use the Champion and M1–M4, so the signal's definition does not depend on the recipe. The maintainer decides whether M5b should count there only after a five-member Candidate has passed. The gate, its thresholds, T2 and the closing-line reading are the same.
- **M5b alone.** A five-member Candidate's journal row also keeps the forecast of M5b alone, with its schedule facts, in `member_forecasts`. It is for a description after the verdict; no page or export reads it.

### Ensemble activation gate

From v4.9.0 a newly trained ensemble is registered as a **Candidate** and never goes live by itself ([protocol](ENSEMBLE_GATE_PROTOCOL.md)). The **Active** ensemble, initially the one the earlier rule selected, keeps issuing the ensemble forecasts that price total lines and feed Q1. Daily Update also journals one Candidate row per game, with the same history, schedule and box scores, under `forecast_role` *candidate*; every reader of ensemble forecasts selects the Active version and never a Candidate row.

The gate is evaluated once, on the first 300 common settled regular-season games at a home venue with fresh forecasts of both versions issued before tipoff, extended to the end of that NBA date and to at least 20 NBA dates. Postponed, cancelled or moved games, and games without a result 72 hours after tipoff, are dropped and counted. For the per-game Candidate-minus-Active differences in log loss (probabilities clipped at 1e-6) and absolute total error, a paired bootstrap that resamples NBA dates (2,000 resamples, seed 2027) gives two-sided 95% percentile intervals. The Candidate passes when both upper ends are at most +0.010 and +0.30 points and its log loss on the sample is not above Elo's. The verdict and its evidence are frozen in the registry; no metric from the Candidate's live forecasts is exported before it (the training run's retrospective rows, on games completed before registration, are shown as *Training backtest, not gate evidence*; an ensemble trained with operation 12 has none, because every completed game is used to fit it). A loss that is not a finite number never passes: the update reports it as a fault and gives no verdict. One Candidate per season gets a verdict; another can be trained in the same season only when the first one failed for a technical reason before its verdict, and that reason is stored ([amendment of 2026-12-28](ENSEMBLE_GATE_PROTOCOL.md#amendment-2026-12-28-what-counts-one-verdict-per-season-corrected-results)). A verdict counts only against the Active it was measured against: if the Active changes after a pass, the pass is no longer valid and a new Candidate is needed; a failed Candidate is never reopened. Activation needs a valid pass, a dated reason, a typed confirmation and a Q1 B0 fitted on the Candidate's base. Until the first activation or rollback under the protocol, Q1 keeps the earlier rule (the newest B0) but never uses a B0 fitted on the base of an ensemble that has not been Active; from then on Q1 uses the newest B0 of the Active base.

A simulation on the development seasons 2020–21 to 2024–25 (two recipes, their per-game difference centred per season) passed an equal Candidate in 76% of 604 starts; 6.6% failed only on the Elo condition. A degradation of +0.0034 log loss or +0.12 points of total MAE passed half the time. The date bootstrap was conservative for log loss and too narrow for total MAE (spread of non-overlapping sample means 0.54 and 1.33 times the bootstrap standard error).

## v4.1 market totals evaluation

v4.1 compares the ensemble's total-points forecast with the bookmaker's main total line, which the user enters by hand. It measures that comparison prospectively. The provisional tiers are hypotheses to test, not a betting system.

### Total probabilities

An artifact with schema 2 stores, for each model's calibration, the sorted residuals of the total. These are the actual total minus the fused prediction on the calibration block. Their mean is stored as the total bias. Each residual added to a new prediction simulates one final total. For a line ending in .5, P(over) is `(k + 0.5) / (n + 1)`, where `k` counts simulated totals above the line and `n` is the number of residuals. P(under) is the complement. For a whole-number line, totals within half a point of the line count as a push: `p_over = (k_over + 0.5) / (n + 1)`, `p_under = (k_under + 0.5) / (n + 1)` and `p_push = k_push / (n + 1)`. The three always sum to one, and the smoothing keeps over and under strictly between 0 and 1 at extreme lines. The fair line is the prediction plus the median residual.

Schema-1 artifacts load and forecast as before. They have no total residuals, so their market signals show **Retrain candidate for O/U**. A registered candidate that supports market totals switches later training to the periodic protocol. Until then, Train Ensemble Candidate reruns the fixed protocol, whose calibration block ends with the 2024–25 season.

The evaluation reports a retrospective probability integral transform (PIT) of the ensemble total for each `retrospective_*` cohort, plus a pooled cohort when there are several. Each game's PIT is `(#{prediction + r_j <= actual} + 0.5) / (n + 1)`. The report gives a 10-bin histogram, the mean signed error (actual minus predicted), and the shares of PIT values in [0.10, 0.90] and [0.025, 0.975] as empirical 80% and 95% coverage. It is a report only and does not enter model selection.

### Line records and pairing

Each import records one time for all lines and keeps only valid entries. A valid line is a number, a multiple of 0.5 between 100 and 350, and belongs to a known fixture whose date and teams match the latest verified schedule. A new fixture receives revision 1 and a changed line the next revision. An unchanged line adds nothing. A cleared cell never deletes a stored line. Each revision freezes the default odds for both sides and the tier thresholds in force at recording. Later changes to the Control Panel affect only new revisions.

A line recorded at or after the verified tipoff is stored with `late` set. It receives tier PASS and is excluded from evaluation. Recorded times are import times. In a Daily Update, the import runs after that update has issued its forecasts, so the new forecasts can pair with the lines.

A stored line belongs to a game by its date and teams, and the game's present tipoff decides whether it came in time:

- A new tipoff on the same date keeps the line. If the game began before the line was recorded, the line does not count. If the tipoff moved back after a line was stored as late, the next import before the new tipoff records the line again, in time; the late revision stays as it was stored.
- A game on a new date is a new entry. The old line, flags and closing lines do not count for it, not even for a blank cell, and the same values can be recorded again, with reason `new`. Lines of the old date are counted under *Fixture date, teams or tipoff changed*.

The signal pairs a revision with the latest forecast of the **Active** ensemble for the same fixture identity issued before the line was recorded. After an activation or a rollback a forecast of the ensemble that is no longer Active prices no new line. When the new Active has no forecast of the game yet, nothing is stored as priced: the import names the game and says to run Daily Update first. The next Daily Update issues that forecast and then prices the line. Prices stored before the change stay, and evaluation still counts the latest valid revision. The same holds for Q1 lines, their cases of uncertain players, and the ladders. It also uses the M1–M4 forecasts from the same ensemble version and issuance, and the latest Champion forecast issued at or before that time. The probabilities come from the ensemble calibration of the paired forecast's own artifact, after its checksum is verified. Suppose the latest revision has no probabilities and an O/U-capable forecast now exists before tipoff. The next import then stores the unchanged line as a new revision with reason `repaired`.

### Signals and tiers

- **Edge** is the ensemble total minus the line.
- **Expected value** uses a flat one-unit stake, where a push returns the stake: `EV = p_side * odds - (1 - p_push)`. The side with the higher EV is chosen. On a tie, the sign of the edge decides.
- **Break-even odds** are `(1 - p_push) / p_side`. On a .5 line, these reduce to `p * odds - 1` and `1 / p`.
- **Model range** is the largest minus the smallest total of the Champion and M1–M4. It is blank when any of the five is missing. **Agree** counts the models strictly on the chosen side of the line.
- **Tier A** requires EV of at least the A threshold (default 5%) and a range of at most the maximum (default 15 points). **Tier B** requires EV of at least the B threshold (default 2%). It also covers A-level EV with a wider or unknown range. Every other line is **PASS**, as is any line without probabilities. Disagreement can only lower a tier.
- The ladder prices the fair line, rounded half-up to 0.5, at offsets of 0, ±2, ±4 and ±6 points. It is shown for upcoming games and never graded.

When probabilities are unavailable, the side follows the sign of the edge. The line then belongs to the PASS hypothesis.

Since robust pricing, the probabilities, the fair line and the tier treat the bias as uncertain. See [Line pricing under an uncertain bias](#line-pricing-under-an-uncertain-bias).

### Settlement and evaluation

For each fixture, the evaluation uses the latest revision that is not late and was recorded before both the recorded and the final tipoff. Its date and teams must also match the accepted final. Earlier revisions are listed as superseded. A fixture with only late revisions, or whose identity changed, is counted but not graded. A settled line returns WIN, LOSS or PUSH for the chosen side, with profit `odds - 1`, `-1` or `0` at the recorded odds.

Market Evaluation reports all settled lines and the A, B, A+B and PASS segments. Each segment has a cumulative row and rolling rows for the last 30, 100 and 300 settled lines, ordered by tipoff. The rows show:

- line, pending, no-forecast, late and identity counts, which are never hidden
- wins, losses and pushes, the hit rate with a Wilson 95% interval, profit, ROI over wins plus losses, and the mean odds
- the total MAE, RMSE and mean error of both the ensemble and the line against the final total, on the same games
- the Brier score and log loss of the no-push P(over), `p_over / (p_over + p_under)`, on non-push results, against baselines of 0.25 and ln 2

Rows with fewer than 30 settled lines are marked as small samples. The 10-bin calibration of P(over) appears only from 100 settled lines.

### Limitations

- The model has no injury, rest or lineup information, while the line usually reflects it. An edge can come from news the model does not see.
- Recorded times are import times, not bookmaker quote times. The stored line is not necessarily the closing line.
- The default odds are assumed for both sides. Actual prices, margins and limits differ by bookmaker and over time.
- The tiers and thresholds are untested hypotheses. Several segments and windows are compared, so some apparent differences will be due to chance. Small samples deserve particular caution.
- Line entry is manual and limited to the main total. Typing errors are validated only for format and range.
- The journal migration is additive. To return to v4.0 code, restore the `pre_v41` backup, because v4.0 does not open a schema-2 journal.

## Displayed total-line price (T2)

The Stage 10 recalibration study ([protocol](RECALIBRATION_PROTOCOL.md), question A2) compared four ways to turn the ensemble total into P(over) for a line `L`. The winner, **T2 shrink to line**, moves the forecast `F` only part of the way from the line: `F' = L + w (F − L)`. P(over), P(under) and P(push) are the empirical rule of the [total probabilities](#total-probabilities) applied to `F'` and the calibration-block total residuals centred on their median.

- **Weight.** `w` is chosen on a grid from 0.00 to 1.00 by the highest no-push log likelihood on all earlier seasons with lines, ties to the smaller weight. Fitted on 5,942 lines of 2020–21 to 2024–25, `w = 0.03`, with a 95% interval of 0.00 to 0.19 over 14-day blocks (unconstrained, −0.06 to 0.19). The model total adds nothing measurable to the line. The weight, its rule and its provenance are committed in `src/nba_win_estimator/total_shrink.json`. It is refit once after each season by the same rule and never automatically; a line of a later season keeps the committed weight and is marked *Refit due*.
- **Display only.** T2 is computed when the exports are written, from the stored line, the stored ensemble total and the calibration residuals of the ensemble version that priced the line. Nothing is written to the journal. T2 prices only lines the stored method priced, so both are scored on the same lines. It has fair odds `(1 − P(push)) / P(side)` and no side, tier or EV: both sides are stored at the same default odds, so an EV would only reflect that assumption. It writes `market_t2.csv`, `market_t2_evaluation.csv` (log loss and Brier score of the no-push P(over) for the stored price, T2 and 0.5 on the fresh settled lines of the As recorded All lines row; descriptive only) and `market_ladder_t2.csv`. Every earlier export is unchanged.
- **Main line.** T2 assumes the entered line is the bookmaker's main line. Alternative lines of the ladder keep that main line's centre `L + w (F − L)`.
- **Model signal.** The stored price (robust bias v1), its side, EV and A/B/PASS label are unchanged and remain the fixed method of the [closing line value](#closing-line-value) reading. They are shown as the *model signal (unproven)*: its A and B lines did not reach break-even in development seasons (49.9%, 95% interval 47.8% to 52.0%) or on 2025–26 (48.3% at 1.91). T2 gives no A or B lines.
- **Q1.** Q1 lines have no T2 price. On real Q1 lines from 2026 the grades A and B did no better than blind bets, and the [protocol for April 2027](APRIL_2027_PROTOCOL.md) says when the Q1 chances would be drawn to the line in the same way.

### Drift warnings

Every Daily Update writes `drift_warnings.csv` (study question A5). Both checks warn only:

- **Log loss.** The mean log loss of the Active ensemble version's home-win probability over its last 100 settled games, each game with the version's newest fresh forecast before tipoff. Only forecasts of the Active version issued while it was Active count, so the count restarts after each activation or rollback; Candidate forecasts never count. It warns above `R + 2.576 · sd / √100`, where `R = 0.626` and `sd = 0.370` are the mean and per-game standard deviation of the issued log loss over 7,214 games of the season-ahead refits for 2020–21 to 2025–26 (`drift_reference.json`).
- **Total bias.** The median total error over the last 30 NBA dates with at least 30 games, as in [line pricing](#line-pricing-under-an-uncertain-bias), against zero. It warns when `|b| > 2.576 · √(v0 + SE²)`, where `v0` is the variance of the season prior from the season-bias rows before the current season and `SE` the median's standard error.

The log-loss limit, about 0.721, lies above ln 2 ≈ 0.693, the log loss of saying 50% before every game. Since 2026-12-28 the row also carries a note while the mean over the same 100 games is above 0.693 and not above the limit. The note is information only. The pre-registered limit, its window and its states are unchanged. In a stretch of ordinary games a model as good as in the study seasons shows the note now and then: its 100-game mean has a standard error of 0.037, so it passes 0.693 by chance in about 3 or 4 of 100 windows.

A total MAE alarm was dropped: it never fired in the study.

### Lineup note

The Stage 8a availability study ([protocol](AVAILABILITY_PROTOCOL.md)) stopped: the pre-registered rule passed no correction (Tipoff V3 margin MAE −0.083 points, Holm p = 0.117). Its descriptive table is shown as a note when the stored Q1 flags say one team misses two or more core players and the other none: in 2022–23 to 2024–25, measured with who actually played, the forecast overrated such a depleted home team by about 4.3 points of margin (216 games) and underrated the home team by about 3.3 points when only the away team was depleted (224 games). The note changes no forecast.

## Player props, team strength, game uncertainty, team lines and Q1 starters research

Five pre-registered studies, finished on 2026-12-24 and 2026-12-25. They change no forecast, price, artifact or export. Differences are new minus present, so negative is better. Intervals are 95% from a paired bootstrap of 14-day blocks, and p values are Holm-adjusted. None of the studies shows a betting edge.

### Player props (Stage 8b): stopped

[Protocol](PLAYER_PROPS_PROTOCOL.md) · [P(over) shape protocol](PLAYER_PROPS_SHAPE_PROTOCOL.md). Every forecast assumes that the player appears, and all lines are synthetic.

- **Mean forecast.** On 47,061 player-games of 2022–23 to 2024–25 the boosting model V3 has a lower CRPS than a tuned weighted average: −1.1% to −1.2% on points, rebounds and assists without absences, and −1.7% to −2.7% when it knows which teammates are out.
- **P(over).** For points and points + rebounds + assists (PRA) the present model puts P(over) about 2 percentage points too low on development. The correction S1 passed the rule there. On the clean test (5,694 player-games of 2026–27, scored once) it was worse than the present model in all four cells: log loss +0.0012 to +0.0015 and P(over) 2.4 to 2.8 points too high. A likely cause, found after the test, is that the mean forecast was about 0.4 points too high that season.
- **Decision.** P(over) for points and PRA is not shown, and Stage 8b got no app page. Stage 20 shows the mean forecast of V3 on the page [Matchups](#matchups-stage-20-information-only), without P(over). A teammate listed with a coach's decision, or with no reason, no longer counts as a known absence; this costs 0.10–0.15% CRPS and is closer to what is known before a game.

### Dynamic team strength (Stage 11): continues with M5b

[Protocol](TEAM_STRENGTH_PROTOCOL.md). M5a is a Kalman filter of team attack, defence, scoring level and home advantage. M5b adds rest, schedule density, travel, time zones and altitude. Each was added to the present ensemble as a fifth member, on 4,909 games of 2021–22 to 2024–25.

| Ensemble with | Log loss (present 0.6260) | Holm p | Total MAE (present 14.78) | Holm p |
|---|---|---|---|---|
| M5a | −0.0010 [−0.0025, +0.0005] | 0.195 | −0.119 [−0.178, −0.059] | ≤ 0.002 |
| M5b | −0.0027 [−0.0042, −0.0013] | ≤ 0.002 | −0.108 [−0.151, −0.067] | ≤ 0.002 |

- **Decision, a departure from the protocol.** Both pass, and the protocol then prefers M5a as the simpler one. The maintainer chose M5b after seeing the results: the total is practically equal, M5b improves the win probability in all four development seasons, the effects of rest and altitude are plausible, and no 2026–27 game had been scored with either version.
- **Reused holdout 2025–26.** It shows no difference between the two: log loss −0.0087 and −0.0086, total MAE −0.14 and −0.15 points.
- **Against the line.** The ensemble with M5b is still 0.50 points behind the line on the total and adds nothing the line does not contain.
- **Part of the gain may come from fresher fitting.** Against an ensemble whose models are refitted right up to the season, M5a gains only 0.04 points on the total in development (exploratory, not significant).
- **Next.** From v5.1.0 a new ensemble Candidate can contain [M5b as its fifth member](#m5b-in-the-ensemble). The [activation gate](#ensemble-activation-gate) judges it on new games. The gate shows that a Candidate is not clearly worse, not that it is better.

### Uncertainty per game (Stage 4): stopped

[Protocol](GAME_UNCERTAINTY_PROTOCOL.md). Two ways to give each game its own spread, conformal intervals by group (U1) and a scale model (U2), were compared with the present constant spread on 3,679 games of 2022–23 to 2024–25. The rule asked for a CRPS at least 0.5% lower.

- The largest gain was 0.30% on the margin and 0.13% on the total (both U2). One constant spread fitted on more past errors gained as much (0.33% and 0.12%), so nothing came from telling games apart.
- **Decision.** One constant spread stays for all games. Its 80% interval covered 78.7% of the totals and 80.7% of the margins.

### Team lines and strategies (Stage 12): no added information

[Protocol](TEAM_LINES_PROTOCOL.md). Home and away lines are implied from one total and one spread of unknown timing; every price is assumed.

- **Weight.** In `L + w (F − L)` for team points, w = 0.00 [−0.07, 0.05] on 7,247 lines of 2022–23 to 2024–25. At that weight P(over) is a coin flip, so its log loss equals that of 0.5.
- **Grades.** With the robust-bias method and no model-range criterion, A and B lines won 49.6% [48.0%, 51.2%] at 1.85, PASS lines 49.5%.
- **Totals of the same games**, with their production grade at 1.85: A and B won 49.7% [47.1%, 52.4%], PASS 51.6% [49.4%, 53.9%]. In 2025–26 the order depends on the assumed odds: A and B 49.3% against 47.7% for PASS at 1.85, and 48.3% against 48.4% at 1.91.
- **Strategies.** At 1.85, every pick, the best pick per game, the best per night and a random graded line lost 8.0 to 8.3 per 100 staked; coin flips lose 7.5. The best line per game minus a random graded line of the same game: −0.2 per 100 staked [−1.6, +1.3]. A higher robust EV does not win more often. No strategy is profitable.
- **Known limit.** The season prior of the grades comes from refits whose fixed fusion weights were fitted on 2024–25. The Stage 10 grades share this. Other weights change no decision.
- **Dependence.** Total and team results against their lines correlate 0.80, so three lines of one game are far fewer than three independent bets.

### Starters versus bench in Q1 (Stage 5): stopped

[Protocol](Q1_STARTERS_PROTOCOL.md). The gap in points per 36 minutes between starters and bench over a team's last ten games was added to B0 and compared with B0 plus a constant on 3,679 games of 2022–23 to 2024–25. The MAE of team Q1 points changed by −0.002 [−0.008, +0.003]; the rule asked for an interval below 0. One standard deviation of the own gap is worth +0.26 [+0.08, +0.43] points, that of the opponent −0.01 [−0.15, +0.13]. The design detects effects of about 0.6 points.

### Handicaps (Stage 16): no added information by the rule

[Protocol](HANDICAP_PROTOCOL.md). Lines have no time stamps.

- **A model that corrects the line.** Log loss minus ln 2 on 2012–13 to 2021–22: ridge +0.0006 [0.0000, 0.0013], boosting +0.0004 [0.0000, 0.0008]. The confirmation seasons 2022–23 to 2025–26 were not scored.
- **Winner's odds against the handicap.** Slope of (result − line) on (implied − offered handicap): 0.34 [−0.10, 0.78] on development, 0.57 on confirmation (above 0 one-sided), −0.23 [−1.18, 0.70] in a second dataset.
- **A bookmaker at least 1 point from the median of the others.** Wins above the margin-free price: handicaps +5.2 points [1.9, 8.8] on development and +4.2 [−1.1, 9.5] on confirmation; totals +3.5 [1.3, 5.7] and +1.8 [−1.3, 4.7]. Not confirmed.
- **Fair line** = own + *t* × (other − own). Against the median of the others *t* = 0.79 [0.53, 1.08] for handicaps and 0.67 [0.40, 1.01] for totals; against Pinnacle 0.89 [0.54, 1.13] and 0.83 [0.27, 1.14]. For two interchangeable bookmakers *t* is 0.5 by construction.
- **One point of line** changes the chance near the line by 3.2% for handicaps and 2.2% for totals (2022–23 to 2025–26).

### Matchups (Stage 20): information only

[Protocol](MATCHUPS_PROTOCOL.md). Development 2022–23 to 2024–25 (47,061 player-games), then 2025–26 once (16,045), and 2026–27 as a report (5,694). Earlier studies had already used all of these seasons for other questions. CRPS differences in the unit of the statistic; negative is better.

| Statistic | Opponent overall against no opponent | Position against opponent overall | Holm p | 2025–26 |
|---|---|---|---:|---|
| PTS | −0.0031 | +0.0018 [0.0005, 0.0030] | 0.96 | +0.0003 [−0.0014, 0.0023] |
| REB | −0.0013 | −0.0005 [−0.0011, 0.0001] | 0.71 | −0.0005 [−0.0013, 0.0003] |
| AST | −0.0023 | −0.0002 [−0.0005, 0.0001] | 0.50 | −0.0001 [−0.0005, 0.0004] |
| 3PM | −0.0010 | −0.0001 [−0.0003, 0.0001] | – | −0.0001 [−0.0003, 0.0002] |
| Steals + blocks | −0.0024 | 0.0000 | – | 0.0000 [−0.0004, 0.0003] |

- **Position is not used.** No statistic passes the rule. A raw table of what a team allowed to a position makes the forecasts 1.6% to 2.9% worse on development and 1.3% to 2.4% worse in 2025–26. All positions show the factor of the whole team.
- **What the opponent is worth.** It moves a points forecast by 0.24 on average and by more than 0.69 in one of 20 player-games. With the real minutes known, it lowers the mean absolute error of points by 0.007, of rebounds by 0.003, of assists by 0.004.
- **Displayed percentage.** Slope of the real change on the displayed one, development: PTS 0.94 [0.81, 1.06], REB 0.81 [0.67, 0.95], AST 1.13 [0.97, 1.26], 3PM 1.01, steals + blocks 1.29 [1.14, 1.43]. In 2025–26: PTS 1.29 [1.01, 1.56], REB 0.98, AST 1.47 [1.25, 1.67], 3PM 0.86, steals + blocks 1.29. The page says that changes of assists and of steals + blocks are shown too small.
- **Forecast shown.** V3 of Stage 8b with known absences: 0.3% to 2.4% better than the formula V1 on development and 0.5% to 2.2% in 2025–26. Mean absolute error in 2025–26, next to the season average: points 5.07 and 5.29, rebounds 1.98 and 2.03, assists 1.52 and 1.57, threes 1.023 and 1.031, steals + blocks 1.006 and 1.024. When no statuses are typed, the players of the last game are assumed; not knowing the absences then costs 1.5% CRPS on points.
- **80% range.** Of four whole-number ranges the one closest to 80% is shown. It held in 80.3% (PTS), 80.7% (REB), 80.4% (AST), 81.7% (3PM) and 80.4% (steals + blocks) of 2025–26, inside the required 77% to 83%.
- **Chance of a blowout.** From the ensemble's margin and its stored errors. For 20 or more: log loss −0.0057 [−0.0113, −0.0009] against the league's share on development and −0.0119 [−0.0186, −0.0055] in 2025–26, mean chance 20.9% and real share 22.9%: shown. For 15 or more: −0.0044 [−0.0103, +0.0009] on development, so the league's share is shown, although 2025–26 looked good (−0.0157). In the 105 games of 2026–27 both chances were worse than the constant: 20.5% expected and 13.3% real for 20 or more.
- **Expected blowouts and starters,** real less forecast, 2020–21 to 2024–25. A blowout is a line or a margin of 12.5 or more.

| Who expects it | Games | Minutes | Points |
|---|---:|---|---|
| Bookmaker and our model | 111 | −1.17 [−1.80, −0.52] | −0.38 [−0.78, 0.02] |
| Only the bookmaker | 417 | −1.35 [−1.64, −1.04] | −0.30 [−0.55, −0.07] |
| Only our model | 34 | −1.27 [−2.58, −0.06] | −0.47 [−1.26, 0.31] |
| Neither | 5,423 | −0.21 [−0.35, −0.09] | −0.03 [−0.10, 0.03] |

- **No correction for a blowout.** Neither our margin nor the spread and its difference from our margin lowers the CRPS of starters by the rule (all Holm p ≥ 0.80), so a likely blowout never changes a player forecast. In games that really ended 20 or more points apart, starters played 3.6 minutes less than forecast and scored 1.6 points less.
- **On the page.** Forecasts are saved with every Daily Update and Q1 import before tipoff, in a file of their own, with the method, the statuses used and the time. Evaluation compares them with the results. No betting rule exists for player lines; the [reading after the season](MATCHUPS_PROTOCOL.md#reading-my-player-lines-after-the-season) was fixed before the first line.

### Player value and absences (Stage 22): not proven for the winner

[Protocol](PLAYER_VALUE_PROTOCOL.md). Can an absence weighted by how good the player is improve the chance of winning, also beside the bookmaker? Tuned on 2020–21 and 2021–22, decided on 3,679 games of 2022–23 to 2024–25, then 2025–26 once (1,218 games). Earlier studies had used all of these seasons. The status of a team's eight players is known, as it is typed in the app; everybody else plays if he played in the last game. Differences are new minus present; negative is better.

| Value and form | Log loss (present 0.6221) | Holm p | 2025–26 (present 0.6020) | Margin MAE (present 10.71) |
|---|---|---:|---|---|
| Box value, correction | −0.0043 [−0.0089, 0.0007] | 0.34 | −0.0056 [−0.0113, −0.0005] | −0.115 [−0.187, −0.044] |
| Box value, own model | −0.0047 [−0.0120, 0.0027] | 0.42 | −0.0134 [−0.0265, −0.0009] | −0.065 [−0.187, 0.057] |
| Plus-minus value, correction | −0.0035 [−0.0087, 0.0022] | 0.42 | −0.0052 [−0.0135, 0.0012] | −0.114 [−0.192, −0.030] |
| Plus-minus value, own model | −0.0077 [−0.0168, 0.0022] | 0.35 | −0.0147 [−0.0311, 0.0014] | −0.181 [−0.347, −0.022] |

- **No combination passes the rule**, so no value is accepted. All eight differences point the right way, but the design detects only about 0.007 to 0.014. Of the secondary measures the two corrections pass on the margin and on the total (−0.040 and −0.025 points); by the protocol they cannot rescue the primary one.
- **Beside the market.** The weight of the ensemble's winner chance is −0.01 [−0.20, 0.20], and that of the best player-value forecast −0.03 [−0.22, 0.17]. A fixed mix is not better than the market alone (+0.0010 [−0.0003, 0.0025]). Weights that adapt from game to game are not proven better than fixed ones and end at the market's level.
- **When the ensemble and the market differ** by at least 5, 10 or 15 percentage points, the team that the ensemble likes more wins 35.0%, 33.2% and 31.9%. The market said 35.5%, 32.6% and 30.8%, the ensemble 47.6%, 48.8% and 51.4%. In every band the market is right. It is also ahead when the model knows everybody who played: log loss 0.5955 against 0.6062 for the best form.
- **First game without the best player.** The opponent covered the spread in 49.0% [45.5%, 52.4%] of 788 games of 2018–19 to 2025–26 (one-sided p 0.72), so the team without its star covered about 51.0%. A bet needs 54.1% at 1.85; neither side reaches it. The time of the spread is unknown.
- **Tiers.** By the reference value (Game Score per minute), a player who costs at least 3.5 points is worth more than 98.7% [98.4%, 98.9%] of the pairs of other core players of his team. This follows from the values. Real results do not show it: with only one such player out the ensemble is 1.6 [0.4, 3.0] points too high for his team (355 games), with two lesser core players out 1.9 [0.9, 3.0] (543).
- **Core five by expected minutes** instead of minutes in the last ten games: Q1 total MAE +0.001 [−0.008, 0.010], team Q1 −0.001 [−0.009, 0.006]. The present list stays. The lists differ in 65% to 77% of team-games, by about one player.
- **Decision rule.** Nothing changes in the app: no forecast, price, grade or offset uses a player's value.

## Q1 points research (Phase A)

Phase A estimates home and away first-quarter points offline. It asks whether a dedicated Q1 model beats B0, the league Q1 share times the v4 ensemble's points. It also measures what absences of core players change. The commands are `python -m nba_win_estimator.q1_experiment develop` and then `holdout`. They write only under `data/q1/exports/`. No forecast, journal entry, registry entry or workbook changes. [Q1 protocol](Q1_PROTOCOL.md) · [Q1 sources](DATA_SOURCES.md#q1-labels-and-player-box-scores)

### Method

Q1 labels come from verified ESPN linescores from 2019–20 onward. Q1 state is replayed by NBA date. It includes:

- Q1 points for and against by season, venue and the last 10 games
- each team's Q1 share of its game points
- league values

Team values shrink toward the league with fixed pseudo-game weights. The core players of a team are its top five by minutes over its last 10 earlier games, filled from the previous season early in a season. The bucket counts core players without positive minutes in the target game: 0, 1 or 2+. This deliberately uses one fact from the target game, standing in for the manual flag of a later phase. No other target-game box field is used.

All settings were chosen on the 2022–23 and 2023–24 folds with expanding fits on earlier dates, then frozen:

- **Selected Ridge:** Q1 inputs only, alpha 100
- **Operational absence variant:** full-game and Q1 inputs plus buckets, alpha 1000
- **B1 share prior:** 40 pseudo-games
- **Boosting:** the gate opened (Ridge minus B2 −0.174 points, 95% CI −0.211 to −0.138), and depth 3 was selected
- **B0+A offsets:** fitted on B0-v3 fold residuals

The final fit uses 5,727 games through 2024-04-14. Residual distributions come from 2024–25. For B0, B1 and B0+A they come from the 421 games from 2025-02-13, where the replayed v4 artifact becomes out of sample. The replay reproduces the artifact's stored calibration residuals exactly. It matches the 7 journal forecasts of the same artifact exactly.

### Results

The report cohort covers 1,578 common games: 1,225 from 2025–26 and 353 observed from 2026–27. MAE and RMSE are in Q1 points. "Mean team MAE" is the mean of home and away MAE per game. "Total MAE" is the MAE of the Q1 total. "Total bias" is the mean signed error of the total, actual minus predicted. Each difference column compares that metric with B0 and gives its paired 14-day block-bootstrap 95% interval (19 blocks).

| Model | Home MAE | Away MAE | Mean team MAE | Mean team MAE vs B0 [95% CI] | Total MAE | Total MAE vs B0 [95% CI] | Total RMSE | Total bias |
| --- | ---: | ---: | ---: | --- | ---: | --- | ---: | ---: |
| B0, league share × v4 | 4.756 | 4.621 | 4.688 | — | 6.552 | — | 8.268 | −0.20 |
| B1, team shares × v4 | 4.774 | 4.613 | 4.694 | +0.005 [−0.014, +0.024] | 6.564 | +0.012 [−0.019, +0.043] | 8.282 | −0.23 |
| B0+A, B0 with bucket offsets | 4.747 | 4.617 | 4.682 | −0.007 [−0.018, +0.005] | 6.541 | −0.011 [−0.028, +0.007] | 8.266 | +0.02 |
| B0-v3, league share × v3 | 4.780 | 4.649 | 4.715 | +0.026 [+0.005, +0.049] | 6.579 | +0.027 [−0.046, +0.099] | 8.313 | +0.46 |
| B2, Q1 averages | 4.983 | 4.765 | 4.874 | +0.185 [+0.132, +0.237] | 6.805 | +0.253 [+0.141, +0.356] | 8.555 | +0.10 |
| Ridge, full-game inputs | 4.767 | 4.630 | 4.698 | +0.010 [−0.015, +0.034] | 6.583 | +0.031 [−0.010, +0.074] | 8.297 | +0.32 |
| Ridge, Q1 inputs (selected) | 4.764 | 4.623 | 4.693 | +0.005 [−0.018, +0.026] | 6.566 | +0.014 [−0.032, +0.059] | 8.282 | −0.13 |
| Ridge, both | 4.751 | 4.609 | 4.680 | −0.008 [−0.028, +0.012] | 6.555 | +0.003 [−0.025, +0.037] | 8.257 | +0.02 |
| Ridge, both + buckets (operational) | 4.743 | 4.604 | 4.673 | −0.015 [−0.036, +0.006] | 6.552 | −0.000 [−0.033, +0.038] | 8.256 | +0.05 |
| Ridge, both + missing share | 4.741 | 4.604 | 4.672 | −0.016 [−0.038, +0.006] | 6.552 | −0.000 [−0.032, +0.036] | 8.257 | +0.05 |
| Ridge, both + buckets + share (report only) | 4.740 | 4.604 | 4.672 | −0.016 [−0.040, +0.006] | 6.552 | −0.000 [−0.034, +0.038] | 8.256 | +0.05 |
| Ridge, both + buckets + top-two flag (report only) | 4.746 | 4.598 | 4.672 | −0.017 [−0.040, +0.007] | 6.553 | +0.001 [−0.033, +0.041] | 8.256 | +0.06 |
| Boosting, both + buckets | 4.795 | 4.616 | 4.706 | +0.017 [−0.006, +0.038] | 6.563 | +0.011 [−0.038, +0.056] | 8.288 | −0.23 |

B0's mean signed error, actual minus forecast, in Q1 points:

| B0 cohort | Games | Home | Away | Total |
| --- | ---: | ---: | ---: | ---: |
| Report cohort | 1,578 | +0.007 | −0.208 | −0.201 |
| 2025–26 | 1,225 | +0.130 | −0.043 | +0.087 |
| 2026–27, observed | 353 | −0.422 | −0.779 | −1.201 |
| Report cohort, no core absence | 563 | +0.169 | −0.176 | −0.008 |
| Report cohort, any core absence | 1,008 | −0.082 | −0.193 | −0.275 |
| Residual block, 2025-02-13 to 2025-04-13 | 421 | +0.147 | −0.472 | −0.325 |

**No dedicated model beats B0 on the pre-specified report cohort.** All Ridge intervals include zero. The difference in total MAE is within ±0.04 points with intervals spanning zero. B2 is clearly worse. Scaling v4 beats scaling v3. In 2025–26 alone, the absence-aware Ridge variants improve the mean score MAE by 0.025 to 0.028 points, with intervals ending just below zero. In 2026–27 they are 0.02 points worse, from 353 games and too few calendar blocks for an interval. Many candidates were compared, so a single interval that excludes zero is weak evidence.

On the development folds, the Q1-only Ridge scored 4.674. The other sets scored between 4.692 and 4.711, against 4.682 for B0-v3. Absence representations differ by at most 0.002: buckets 4.694, missing share 4.692, buckets + share 4.693, buckets + top-two flag 4.693. The top-two flag was not adopted.

The Ridge fit on 2019–20 to 2023–24 gives these absence effects, in points per team-quarter:

- own team with 1 missing core player: −0.23 [−0.43, −0.03]
- own team with 2+ missing: −0.54 [−0.85, −0.22]
- opponent with 1 missing: +0.05 [−0.17, +0.26]
- opponent with 2+ missing: +0.21 [−0.09, +0.57]

For the Q1 total, one team with 2+ missing changes the forecast by −0.32 [−0.84, +0.14]. In the report seasons, B0 overestimates teams with 2+ missing core players by 0.70 points [0.20, 1.27] (367 team-games). B0 has a mean score MAE of 4.51 on the 563 games without absences and 4.78 on the 1,008 games with any absence. The operational Ridge improves the latter only to 4.76.

Q1 total intervals from 2024–25 residuals cover:

- B0: 78.1% at the 80% level and 95.2% at the 95% level
- operational Ridge: 78.6% and 93.6%

The residual SD of the total is about 8.1–8.3 points. At the fair whole-number line, B0 predicts a 3.9% push rate. The observed rate is 5.1%.

### Limitations

- The bucket is measured from the target game's minutes. It is an idealized version of the manual flag. Late scratches, minutes restrictions and early exits are not separated.
- Injured inactive players are not listed explicitly, and the source has no two-way status. A core player with few window games is the only proxy.
- B0 with v4 exists only from 2025-02-13, so its residual distribution rests on 421 games. The v3 auxiliaries cover the longer period.
- The chosen alphas of 1000 and the B1 prior of 40 sit at the edges of their grids.
- 2026–27 has too few blocks for an interval. The BALLDONTLIE cache holds no quarter scores for a second-source check.

## Q1 points operational (Phase B)

v4.2 issues B0 every day and adds the user's missing-core flags as fixed offsets. It prices manually typed Q1 lines and evaluates forecasts and lines prospectively. The population is the Phase A cohort: regular-season games at a home venue. The Phase A holdout results above remain the reference evaluation.

### Forecasts

- **B0** is the league Q1 share times the home and away points of the full-game forecast issued in the same Daily Update. The base is the ensemble row of that update, marked `ensemble`, or the Champion's row when the ensemble is unavailable, marked `fallback_v3`. Both Q1 forecasts are stored with the same issuance time as the full-game forecasts.
- **League Q1 share** follows the Phase A rule and is computed for each issuance from verified ESPN labels on earlier NBA dates: the season's ratio of sums, blended with up to 100 team-games of the previous season. Each forecast stores the share, its team-games and the labels-through date. The registered model stores the rule and its value at the training cutoff for reference only.
- **B0 + offsets** adds one shift per team for its own and its opponent's missing-core bucket (0, 1 or 2+), using the flags of the latest input revision recorded before issuance. A blank flag adds nothing. An input import also stores a new B0 + offsets forecast from the latest B0 issued before that recording, unless the input is late.

**No level correction is applied.** Flags of 0 and 0, or blank flags, give exactly B0. On the report cohort, B0's total bias is −0.01 points on games without absences and −0.28 on games with any absence, which is what the offsets address. The overall level error changes sign between seasons (+0.09 in 2025–26, −1.20 in early 2026–27) and is about one standard error. It comes from the full-game level of the base forecast. The Phase A intercept of +0.34 per team was fitted on the v3 base and mostly measures v3's under-forecast, so applying it to the v4-based B0 would add about 0.7 points to every total. B0's away score has been below the forecast in every period studied (−0.21 on the report cohort). Q1 Evaluation shows the home and away mean signed error so this can be monitored prospectively.

### Fit

Launcher operation `16` **Fit Q1 Model** (`python -m nba_win_estimator.q1_operational fit`) uses every eligible labelled game through the latest completed NBA date. Research is closed, so no holdout is withheld.

- **Offsets** come from a ridge-shrunk regression of team-perspective Q1 residuals of B0-v3, the league share times the frozen v3 points, from 2022–23, the first season outside the v3 fit. Each game gives a home and an away perspective with four indicators: own team 1 or 2+ missing, opponent 1 or 2+ missing. Unpenalized season intercepts absorb each season's level error. They are stored as diagnostics and never applied. The penalty is the residual variance over a prior variance of 0.5² points² per bucket effect. At least 400 perspectives are required. The training bucket counts core players without positive minutes in the target game (Phase A rule). The artifact stores the shrunk and unshrunk coefficients, the counts, the naive standard errors and the fit window. Bucket gaps barely depend on the base: on the Phase A report cohort, B0's own-team gaps against bucket 0 were −0.24 and −0.77 points and B0-v3's −0.23 and −0.82.
- **Residuals** are stored as sorted actual-minus-forecast values for the home, away and total Q1, for B0 and for B0 + offsets with the training buckets. The `ensemble` set replays the active registered ensemble from its out-of-sample start; the fit stops unless the replay reproduces the artifact's stored residuals. The `fallback_v3` set scales the active Champion after its training cutoff. Each set needs at least 200 games and records its base model version and parameter checksum.
- The artifact is canonical JSON named `q1-b0-YYYYMMDD-<fingerprint>`. It is registered in a separate `q1_models` registry family with its SHA-256 and the reason, and its provenance lists the history, label, player-box and Phase A selection checksums. Loading verifies the checksum and the version fingerprint. The most recently fitted model whose training cutoff precedes the slate date is active.

If an issuance uses a base model version other than the one the residuals were measured on, the forecasts are still issued, but probabilities are withheld with the status `Refit the Q1 model for <version>`. Run Fit Q1 Model after each new ensemble or Champion version.

### Inputs and pricing

Q1 Inputs takes two flags and up to three lines per fixture. A flag is 0, 1 or 2+, and any whole number from 2 counts as 2+. A Q1 total line is a multiple of 0.5 from 30 to 90, and a team line a multiple of 0.5 from 10 to 50. The fixture's date and teams must match the verified schedule. Flag status is `confirmed` when both flags are entered, `partial` with one and `unconfirmed` with none.

Revisions follow the v4.1 rules. A change to any flag or line adds the next revision. A blank cell keeps the stored value. Notes alone do not add a revision. Each revision freezes the default odds, the tier thresholds and the confirmed-flag rule. An input recorded at or after tipoff is stored as late, priced as PASS and excluded from evaluation. If the latest revision has no probabilities and a priced forecast now exists before tipoff, the next import stores the unchanged values with reason `repaired`.

- With confirmed flags, a line is priced from B0 + offsets and its residuals. Otherwise it is priced from B0 and the B0 residuals.
- Each line uses the matching residual set (total, home or away) and the v4.1 empirical rule: a whole-number line has a push band of ±0.5 points, and the smoothed over, under and push probabilities sum to one. EV, side, break-even odds and the fair line (forecast plus the median residual) are as in v4.1. Edge is the forecast minus the line.
- **Tier A** needs EV of at least 5% and **tier B** at least 2%. No model-range criterion applies. With **Q1 require confirmed flags** On (the default), a line without both flags entered is capped at PASS. Late inputs and lines without probabilities are PASS.
- The ladder prices the fair line, rounded to 0.5, at offsets of 0, ±1, ±2 and ±3 points for each market with a typed line. It is never graded.
- **Q1 Scenarios** shows the home, away and total forecasts for every combination of the two flags.

Since robust pricing, the probabilities, the fair line and the tier treat the bias as uncertain. See [Line pricing under an uncertain bias](#line-pricing-under-an-uncertain-bias).

The flags can come from typed player statuses. An uncertain core player then opens several lineups, and the tier uses the worst of them. See [Player statuses in Q1 prices](#player-statuses-in-q1-prices).

### Results and settlement

Q1 scores come from two sources: BALLDONTLIE period fields that sum to the final score, and ESPN linescores verified as in Phase A. Each source counts only when its final score matches the journal's accepted final. Agreeing sources give `Confirmed`. A single source is used alone. A disagreement stays open and keeps the fixture pending until operation `10` **Resolve Result Conflict** records which source to use, with a reason.

**A typed final that won a conflict.** When the sources disagreed about a final score and **Resolve Result Conflict** kept the score typed by hand, the quarter scores of that game belong to the score that was not accepted. No source then has quarters that add up to the accepted final, so the Q1 lines of the game are not settled and stay out of every count. The line says so. This is a decision and not an open fault: quarters typed by hand would be a new source.

For each fixture, the latest revision that is not late and was recorded before both the recorded and the final tipoff is graded, with its frozen signal. Its date and teams must match the accepted final. Earlier revisions are superseded. A settled line returns WIN, LOSS or PUSH with profit `odds − 1`, `−1` or `0`.

### Evaluation

The point evaluation pairs each accepted Q1 score with the latest B0 and B0 + offsets forecasts issued before tipoff, including fixtures without inputs. Flag groups follow the flags of that B0 + offsets forecast: **0/0**, **Any absence** (both flags entered, at least one above 0) and **Unconfirmed** (not both entered), plus **All**. For the total, the pooled team score, home and away, it reports MAE, RMSE, MSE and mean signed error (actual minus forecast) of both forecasts. The line columns compare the typed line with the result on the games that have one, and score B0 and B0 + offsets on exactly those games.

The market evaluation reports each window, market (all, total, team) and flag group by tier segment (all lines, A, B, A+B, PASS). It shows line, pending, no-probability, late and identity counts, wins, losses and pushes, the hit rate with a Wilson 95% interval, profit, ROI over wins plus losses, mean odds, and the Brier score and log loss of the no-push P(over) against 0.25 and ln 2. Windows are cumulative and the last 30, 100 and 300 settled items by tipoff. Rows with fewer than 30 settled items, and rolling windows that are not yet full, are marked. Counts are never hidden.

### Limitations

- The flags are the user's judgment before tipoff. The offsets were fitted on the target game's actual minutes, an idealized version of the flag, so late scratches and minutes limits weaken them in practice.
- B0 inherits the level error of the full-game forecast. That error has changed sign between seasons and is not corrected.
- The ensemble residual set rests on the games since the ensemble's out-of-sample start, a few hundred at first.
- The BALLDONTLIE period fields are optional, so ESPN can be the only source. Their names were confirmed on a cached live response of 2026-12-20, where all 45 overlapping finals matched ESPN. [Data sources](DATA_SOURCES.md#v42-q1-scores-player-boxes-and-inputs)
- Recorded times are import times, and the default odds are assumed for both sides. Q1 markets often carry a larger margin than full-game totals.
- Tiers and thresholds are hypotheses. Many segments, markets and windows are compared, so some differences will be due to chance.
- The journal migration is additive. To return to v4.1 code, restore the `pre_v42` backup, because v4.1 does not open a schema-3 journal.

## Q1 Points Estimator v1.0

The Q1 Points Estimator treats Q1 points apart from the full game. It keeps B0 and B0 + offsets as defined in Phase B and adds a standalone Challenger, a prospective comparison of all three models, and a gate for changing the active Q1 model. The population, settlement and evaluation rules of Phase B are unchanged. Q1 settings, flags, lines, model selections and Q1 conflict decisions come from the app; up to v4.9.1 they could come from the Q1 workbook.

### Challenger

The Challenger is the Phase A ridge model on the `both_abs_bucket` feature set: the full-game context and strength features, the shrunk Q1 scoring and Q1-share features, and the four missing-core bucket terms (own team 1 or 2+, opponent 1 or 2+). It predicts home and away Q1 points from the stacked home-attack and away-attack perspectives. It does not scale a full-game forecast, so a new ensemble version or Champion does not invalidate it.

**The Challenger exists for independence from the full-game ensemble, not because it was better.** In the Phase A report, its MAE difference against B0 was −0.015 points for the score of a team, 95% CI [−0.036, +0.006], and −0.000 for the total, 95% CI [−0.033, +0.038]. A second, standalone Q1 model keeps Q1 forecasts available if the ensemble changes or fails, and its prospective record shows whether it can replace B0.

- **Selection.** Alpha is chosen from the Phase A grid (1, 10, 100, 1000) by the Phase A metric, the mean of home and away Q1 MAE, on the Phase A development folds: expanding fits tested on 2022–23 and 2023–24, using only games before the first 2024–25 NBA date. The fit stops unless the selected alpha equals the frozen Phase A selection (1000). Q1 state shrinkage keeps the fixed Phase A pseudo-games.
- **Final fit.** All eligible labelled games through the latest completed NBA date, with the selected alpha. The training buckets are the Phase A rule: core players without positive minutes in the target game.
- **Residuals.** Season-ahead expanding refits. For each season from 2024–25 through the current one, a fit on every earlier NBA date predicts that season's eligible games through the training cutoff. The home, away and total residuals (actual minus forecast) of those predictions price the Challenger's lines. Each set needs at least 200 games.
- **Live forecasts.** Features come from the v4.0 fixture rows with the frozen v3 Elo configuration and the Q1 history of earlier NBA dates only. The bucket terms come from the user's flags. **A blank flag counts as bucket 0**, as for B0 + offsets, and is reported as unconfirmed. Because the bucket effects are additive (coefficient divided by the feature scale), a flag change re-issues the stored base plus fixed effects.
- **Artifact.** Canonical JSON named `q1-ridge-YYYYMMDD-<fingerprint>`, registered in the `q1_models` family with its SHA-256 and reason. It stores the linear model, the feature version (a hash of the feature names, perspectives and shrinkage), the cohort, alpha, fold scores, sample sizes, residual sets and the checksums of the history, labels, player boxes and the Phase A selection. It references no v4 artifact. A trained Challenger runs in shadow; it never becomes active on its own.

**Best-case residuals.** The Challenger's stored residuals use absence buckets read from target-game minutes, a best case. Live forecasts use your manual flags, so live errors may be somewhat larger than the stored residuals suggest. B0 + offsets has the same limitation for its offsets.

### Issuance and pricing

Daily Update issues B0, B0 + offsets and the Challenger with one issuance time, the same as the full-game forecasts. A Challenger failure is reported and does not stop B0. An input import re-issues B0 + offsets and the Challenger with the new flags. Challenger forecasts are stored in the append-only `q1_model_forecasts` table of journal schema 4. Existing tables are unchanged, and the migration writes a verified `pre_q1v1` backup first. Evaluation reads open the journal read-only and accept schema 3 as having no Challenger forecasts.

Lines are priced by the **active Q1 model**. By default this is the latest B0 model: B0 + offsets with confirmed flags, otherwise B0, exactly as in Phase B. A Challenger activated through the gate prices from its own forecast and residuals. The Challenger's edge against each typed line is always shown.

### Comparison

`q1_model_comparison.csv` scores B0, B0 + offsets, the Challenger and the typed line on **common prospective games**: an accepted Q1 score and all three forecasts issued before tipoff, each the latest issued before tipoff. Windows are cumulative and the last 30, 100 and 300 games; flag groups are All, 0/0, Any absence and Unconfirmed; targets are the total, the pooled team score, home and away. Each cell reports MAE, RMSE, MSE and mean signed error. The line columns cover games with a typed line, and every model is also scored on exactly those games.

### Non-inferiority gate

The gate compares one Challenger with the active model as issued (B0 + offsets while B0 is active) on shared settled games after the Challenger's training cutoff, with flags pooled. It passes only when all of these hold:

- at least **N** shared games, the **Q1 promotion minimum games** setting (default 300, a whole number from 100 to 5000), and at least 8 calendar blocks;
- for **mean team Q1 MAE**, the per-game difference is the Challenger's mean absolute team error minus the active model's, and the upper bound of its paired calendar-block bootstrap 95% interval is below **+M** points, the **Q1 non-inferiority margin** setting (default 0.05, from 0.01 to 0.50);
- for **Q1 total MAE**, the same rule with the same M.

The bootstrap is the project's v4.0 interval: 14-day calendar blocks, 2,000 resamples and seed 2027. At a typical schedule, 8 blocks take about 16 weeks. `q1_promotion.csv` reports, for each target, the point difference, the interval, the games and blocks, N and M in force, and the status with reasons: `Pass`, `Fail`, `Insufficient games`, `Insufficient blocks` or invalid settings.

The gate only reports evidence. Operation `19` **Change Active Q1 Model** recomputes it and activates the selected Challenger only when it passes, with a reason and an explicit CONFIRM. The decision records N, M, the games, the differences, the intervals and the blocks. ROLLBACK restores the previous Q1 model. B0 itself is not refitted by this release.

### Limitations

- The gate is a non-inferiority test with a small margin. A pass means the Challenger is not materially worse on the shared games, not that it is better.
- Many windows, groups and targets are reported. Only the gate's two targets decide a model change.
- The Challenger's residuals and offsets were measured with target-game absence buckets, a best case for manual flags.
- The comparison starts with the first Daily Update that issues Challenger forecasts. Earlier games have no Challenger forecast and are not back-filled.
- The journal migration is additive. To return to v4.2 code, restore the `pre_q1v1` backup, because v4.2 does not open a schema-4 journal.

## Why this forecast

Game detail splits the stored margin and total of the Champion and of the ensemble into parts, in points. It explains the
model, not basketball: "adds 2.1 points in the model" says what the model does with its inputs, never why a team is good.

**Method.** One for every model: the Shapley value of each group of inputs against one fixed average game, worked out over
all 128 combinations of the seven groups. Nothing is sampled. For the linear models (the Champion, M1, M2) this is exactly
the coefficient times the distance from the average, summed over the group. For M3 (pace times points per possession) and M4
(trees) it shares equally what groups do together. The parts of the ensemble are those of its members with the stored
weights. Parts are shown only when they add up to the stored forecast within a millionth of a point.

**Average game.** Points, ratings and pace stand at the level of the league on that day, which every ensemble forecast
stores; the other inputs have their middle value in the training games of that ensemble. Both teams are alike. What is left
of the margin is home court; the total starts at the total of the average game.

| Group | Inputs |
|---|---|
| strength | Elo, the Elo of earlier opponents, share of wins, point margin and net rating of the season |
| recent form | every average of the last 5, 10 or 15 games or with fading weights, except the pace |
| pace | pace of the season and recent pace |
| offence, defence | points and ratings of the season scored and allowed, the shooting factors of the season, the team effects of M2 |
| rest | days since the last game and back-to-back |
| everything together | the scoring level of the league, the number of games, flags of missing data |

The dynamic strength M5b, once it is a member, is linear in its own state: attack is offence, defence is defence, its home
advantage is home court and its schedule effects are rest. Its state is saved with the forecast by Daily Update. Without
that it stays in one piece in "everything together", and the page says so.

**Check of stability, fixed before it was run.** 300 regular-season games are drawn from 2023-24 and 2024-25 with a fixed
seed and explained with the Active ensemble. The parts are compared with the parts of two other fair average games. A group is stable when, for the margin and for
the total and against both choices, its part changes by at most 0.5 points on average and the correlation over the games is
at least 0.95 (a part that is always below 0.05 points needs no correlation). If offence or defence fails, the two become
one group and the check is repeated; any other group that fails joins "everything together".

*First run, failed.* The average game then had the middle values of the training games, and the others were the mean values
of all games of 2023-24 and of 2024-25. Every part of the margin was stable. For the total recent form, pace, offence and
defence changed by 0.7 to 1.6 points on average, each with a correlation of 1.000: the parts differed by a constant, because
the league scores and runs differently from season to season. "Average" was not one thing. The average game was therefore
moved to the level of the league on the day of the forecast, as described above. The same rule is applied to 300 other games
(another seed). The two other average games are now the mean values of the games of the same season so far, and of its last
30 days.

*Second run.* Every part of the margin passed again (largest change 0.01 points). Of the total, pace (0.45 and 0.50 points),
offence (0.39 and 0.19), defence (0.29 and 0.15), rest and strength passed. Recent form failed (1.42 and 0.92 points, with
correlations of 0.96 and 0.94), so by the rule it is in "everything together" for the total, and stands alone only for the
margin. The total of the Champion has one input, the scoring in the last five games of both teams, so its whole distance
from an average game stands in "everything together".

### What if

The trial takes a stored price and replaces only the line or the odds. The chance, the cautious EV and the grade come from the functions that made the stored price, with the stored forecast, the stored estimate of its bias, the stored thresholds and, for a Q1 line, the stored possible lineups. At the stored line and odds the answer is therefore the stored price. On a private copy all 14 full-game and 42 Q1 prices of the present method came back without any difference. Nothing is written. A line priced with an older method has no trial.

## Season in View

The page simulates the rest of the season 10,000 times once per NBA date. The study behind it is in the [season protocol](SEASON_PROTOCOL.md): two strengths, Elo and M5b, against a baseline, the share of games won with eight games of a .500 team added. Neither had a lower mean absolute error of final wins on 2022–23 to 2024–25 (3.81 and 3.78 against 3.69), and 2025–26, scored once, gave the same order (4.32, 4.10, 4.07). So the page shows the baseline. A strength is drawn from its Beta distribution in every simulation, and the chance of a home win is the difference of the two log odds plus that of the league's home wins since 2007–08.

The 80% ranges of the baseline held in 78.6% of cases where the simulations promised 84.2%, and in 71.7% in 2025–26. By the rule fixed before the results they were not widened, and the page says it.

**The strength of the market, from v5.11.0.** A handicap says by how much the market expects the home team to win. Weighted least squares over the closing handicaps of the last 30 days, with a half-life of 30 days and one home advantage, give each team a strength in points. It is drawn with an error of 2 points and moves by 1 point a week; the chance of a home win is Φ(difference / 12.43). Half of the simulated seasons use this strength and half the baseline, so every number is the mean of the two.

On 2022–23 to 2024–25 the mean missed the final wins by 3.50, the market alone by 3.58 and the baseline by 3.69 (mean less baseline −0.19, 95% −0.32 to −0.05). Its ranges held in 86.1% of cases, with 84.1% promised. In 2025–26, scored once and without a part in the choice, it was 3.98 against 4.07, and the ranges held in only 77.5%. The gain is small, the direction was known before the test and these seasons had been used before, so it is a choice by a rule and no proof.

Live, a game counts with Pinnacle's closing handicap, else with the main handicap of the last fetch before tipoff. A handicap typed by hand names no bookmaker and is not used. Until every team has at least 5 in the last 30 days the baseline alone is used, and the page says why. Every saved date keeps the baseline version beside the mean. A handicap of a game with a missing star says something about that evening and not about the team; nothing corrects for it. [Rule and result](SEASON_PROTOCOL.md#stage-24b-2027-01-02-strength-from-the-market)

The order of a conference, the play-in and the bracket follow the rules of the NBA; the order of the criteria and the one simplification are in the protocol. The code gave the real places, play-in and brackets of six finished seasons.

## Team trends

A description of what is stored: over, under and push against my last valid lines (or, marked as such, the fetched closing lines), points per game, and the error of the ensemble's last forecast before tipoff. No forecast, price, grade or strategy reads it, and a test checks that no other module imports it.

**Check on old lines, 2026-12-30.** 22,808 regular-season games of 2007–08 to 2025–26 with a real full-game line, own code. A team had at least 7 of its last 10 games of the season on one side in 32.6% of cases; coin tosses give 34.4%. After at least 7 overs the next game went over in 49.8% of 6,381 decided cases, and after at least 7 unders under in 49.8% of 6,494. Betting that every streak goes on won 49.8% of 12,875 bets, and odds of 1.85 need 54.1%. One game can be there for both of its teams, so the cases are not independent. For first quarters there are no old lines, so nothing is known there.

## Blowout chances from the handicap

When a handicap is typed for a game, Matchups takes the chances of a win by 15 and by 20 or more from it alone: the final margin of the favourite is normal around 1.185 × handicap − 1.406 with a standard deviation of 13.63 points, fitted on the 3,673 games of 2023–24 to 2025–26. Rules, comparisons and intervals are in the [Matchups protocol](MATCHUPS_PROTOCOL.md). The difference between our margin and the handicap showed no sign of adding anything, so it is shown and changes no chance.

## Arbitrage

With r = odds, or 0.88 × odds when 12% tax is taken from the stake, two bets on the two sides of one market at the same line give a sure profit only when 1/r₁ + 1/r₂ is below 1. The stake on a side is the whole amount × (1/r) divided by that sum. Stakes are rounded to the chosen step, and the profit shown is the smaller of the two after rounding. A search over many bookmakers exists as a pure function with tests on synthetic rows; no source is connected to it.

## Line pricing under an uncertain bias

From method `robust-bias-v1`, shown as **Robust bias v1**, full-game total lines and Q1 lines are priced as described here. The sections above describe the previous method, **Calibration median**. Lines priced earlier keep their stored method.

### Why the bias is uncertain

The previous method used the calibration residuals as they were, so the fair line was the forecast plus their median. That median acted as an exact and permanent bias. A calibration window is short and can sit inside one phase of a season. After the retrain of 2026-12-15, every full-game fair line sat 2.59 points below its forecast, and every Q1 total fair line about 1.5 points below. That shift alone created many UNDER signals. Season-ahead refits show that the median error moves from season to season: for the ensemble total, by a standard deviation of 0.88 points. The new method therefore treats the bias as an unknown quantity with its own uncertainty.

### Rule

The rule applies separately to each model family and target. Families:

- the ensemble total;
- Q1 B0 and B0 + offsets, each for its full-game base source (`ensemble` or `fallback_v3`);
- the Q1 Challenger.

The Q1 targets are the total, home and away. Errors are actual minus forecast, so a positive bias means more points than forecast.

1. **Shape.** `r0 = r − median(r)`, where `r` are the calibration residuals of the matching cohort, as before. The calibration window supplies the shape only, never the location.
2. **Prior.** Refits on strictly earlier NBA dates, with frozen settings, predict each season from 2020-21. One part is not earlier: the families B0 + offsets take their absence offsets from one registered Q1 model for all seasons, although it was fitted on games of those seasons too. A separate calculation with offsets fitted only on earlier dates moved the bias by at most 0.02 points. For each season `k` this gives a median error `m_k` and its standard error `e_k`. `e_k` is the larger of `1.2533 · sd / √n` and a bootstrap of the median. With `K` seasons:
   - prior mean: `μ0 = mean(m_k)`;
   - sampling variance: `σ² = mean(e_k²)`;
   - drift between seasons, by the method of moments and never negative: `τ² = max(0, var(m_k) − σ²)`;
   - standard error of the mean: `SE(μ0)² = (τ² + σ²) / K`;
   - prior variance: `v0 = τ² + SE(μ0)²`.

   The table is `src/nba_win_estimator/season_bias.json`. `python -m nba_win_estimator.bias_drift` recomputes it from local data, read-only, and compares the result with the committed table; `--output` writes a new table to review. The ensemble and Challenger families have 7 seasons. The `fallback_v3` families have 5, because the frozen v3 model is out of sample only from 2022-23.
3. **Current bias.** `b_cur` is the median error over the games of the last 30 NBA dates whose result is recorded at pricing time.
   - Each game contributes the newest forecast that is fresh and was issued before tipoff.
   - Games inside the calibration window count, because that window supplies only the shape.
   - A game with only stale forecasts does not count; the number of such games is stored.
   - `b_cur` needs at least **N_min** games, the **bias minimum games** setting (default 30, a whole number from 10 to 1000). With fewer, the prior is used alone and the line carries the note *Current bias missing*.
4. **Standard error of `b_cur`.** `SE_cur` is the bootstrap standard error of the median over NBA-date blocks: games of one NBA date are resampled together, with 2,000 resamples and seed 2027. It never falls below the standard error for independent games, the larger of `1.2533 · sd / √n` and a bootstrap over single games. A bootstrap alone understates the error when many errors lie close to the median.
5. **Posterior.** The prior and the current bias are combined as a normal, inverse-variance average:
   - `1 / s² = 1 / v0 + 1 / SE_cur²`;
   - `b̂ = s² · (μ0 / v0 + b_cur / SE_cur²)`.

   Without `b_cur`, `b̂ = μ0` and `s² = v0`.
6. **Probabilities and fair line.** The bias takes 21 equally likely values, `b_j = b̂ + s · Φ⁻¹((j − 0.5) / 21)` for `j = 1 … 21`.
   - P(over), P(under) and P(push) are the averages of the v4.1 empirical line probabilities of `forecast + b_j + r0` over these values. The push band and smoothing are unchanged, and the result is deterministic.
   - The fair line is the forecast plus the median of all `b_j + r0_i`.
   - EV, side and minimum odds follow the v4.1 formulas on these averaged probabilities.
   - **Edge** stays the forecast minus the line. **Edge vs fair** is the fair line minus the line.
7. **Robust EV and tiers.** The credible interval of the bias is `b̂ ± z · s`, with `z = Φ⁻¹((1 + L) / 2)`. `L` is the **bias credible level** setting (default 90%, from 50% to 99%).
   - **EV robust** is the lower of the chosen side's two EVs, one with the bias fixed at each end of the interval.
   - Tiers use EV robust with the unchanged thresholds: A at least 5%, B at least 2%.
   - The model-range criterion for full-game totals and the confirmed-flag rule for Q1 still apply.
   - **Agree** is shown only and never changes a tier.

With `s = 0` and the bias set to the calibration median, the rule reproduces the previous prices exactly.

### Rationale

Averaging the probabilities over the posterior of the bias is Bayesian model averaging: each plausible bias contributes in proportion to its posterior weight, so P(over) and EV reflect the uncertainty about the location. The tier is a max-min decision: a line must have enough EV for its side at both ends of the credible interval, the least favourable plausible bias. A shift of the forecast's location alone can no longer produce tier A or B. The prior supplies the long-run behaviour of each family. Recent settled games move the estimate only as far as their own precision allows.

### Two properties

- **The 14-day blocks cannot be used.** The block bootstrap switches from NBA dates to 14-day blocks from 8 such blocks. The 30-date window spans about a month, at most about 4 blocks, so `SE_cur` always resamples NBA dates. The switch is implemented as decided but does not trigger.
- **The current season is used twice.** The 2026-27 season, through the table's date, is one of the 7 prior seasons, and its latest games also form `b_cur`. All 7 seasons are kept: without 2026-27, the Q1 total drift estimate falls to 0 and its interval becomes implausibly narrow, [−0.15, +0.25] points.

### Records, re-pricing and evaluation

Each priced line stores in its signal payload:

- the method;
- `b̂`, `s`, the credible level and interval;
- the prior mean, `τ` and `SE(μ0)`;
- `b_cur` with its standard error, games, block unit, dates and stale games removed;
- EV robust;
- the full price of the previous method, as a shadow.

The journal schema is unchanged.

An unchanged line before tipoff whose latest revision used an earlier method gets a new revision with reason `repriced` at the next import (Daily Update, operation `14` or `15`). Settlement still grades the latest valid revision.

The market evaluations of both products add a method column:

- **As recorded** grades each line as it was priced: the record that counts.
- **Robust bias v1** and **Calibration median** grade both methods on the same settled lines: the fresh lines whose signal stores both prices.
- **Robust bias v1 with player cases** is added for Q1 from the first line with an uncertain or a returning player on, again on the same lines. It differs from Robust bias v1 only on those lines.

### Data freshness

The box-score release can lag the verified final scores. A forecast built then misses the newest games in its features.

- **Expected date.** For each slate, it is the latest earlier NBA date with a completed game in the score history.
- **Fresh or stale.** The team box-score snapshot is fresh when every completed game on that date has a verified team-box match. Otherwise the snapshot is stale.
- **Issuing.** Stale forecasts are still issued and journaled, with the expected date and the missing games. Daily Update and the app warn.
- **Pricing.** A line paired with a stale forecast gets the status `Stale team box scores`, no probabilities and PASS. The next Daily Update with fresh box scores issues a new forecast, and the `repaired` path prices the unchanged line.
- **Older forecasts.** Forecasts stored before these fields existed are classified by their stored box-score date. A Q1 forecast takes the status of the ensemble forecast it was issued with.

**A recorded case.** On 2026-12-04, ensemble `v40-ensemble-20250413-c28012ec9c852ead` issued forecasts from a team box-score snapshot that ended on 2026-12-01, so the games of 2 and 3 December were missing from their features. A replay on today's files differs from two of those journal forecasts by 0.78 and 0.30 points. A replay on the snapshot each forecast recorded reproduces them exactly, so the cause is late source data, not the code. The journal keeps these forecasts unchanged; the guard now classifies them as stale.

Headline evaluation rows use fresh forecasts only. Stale ones are counted beside the headline and summarized in rows with data status `Stale`. This applies to the market evaluations, the Q1 point evaluation and the model comparisons. In a paired comparison, a game is stale when any compared forecast is stale. The Q1 promotion gate leaves stale games out and reports their number.

### Ensemble replay before a Q1 fit

Operation `16` **Fit Q1 Model** first replays the calibration block of each ensemble it fits on, and stops unless the stored residuals are reproduced within 1e-6 points. Box scores and results are corrected later, so the replay uses both as they were at the training. The box-score snapshots are recorded in the ensemble artifact. The results are read from the journal as it was then, because the journal only appends, and the result numbers stored in the artifact prove that it is the same journal. An earlier version replayed on the results of today, so one corrected final score blocked the operation and with it the activation.

The operation then compares the results of today with those of the training, up to its last date. Up to five corrected games are allowed: they are named with their effect on the calibration totals and need a confirmation. More than five, or a game that is missing or was added, stops the operation before anything is registered. The same limit holds for M5b. The ensemble stays as it was trained; the Q1 model is fitted on the results of today. The Q1 fit itself uses the current files, and the report shows how far they move the ensemble totals of the same games. On 2026-12-20, the recorded replay matched 291 games exactly, and later revisions moved 11 totals by at most 0.0043 points. An artifact without recorded snapshots is checked on the current files.

### Limitations

- The prior assumes that the drift between seasons is normal and that its size stays the same. Seven seasons estimate it only roughly.
- The current bias is a short-window median. Within a season the bias can change faster than 30 NBA dates show.
- Normal approximations are used for the posterior and the credible interval. The bootstrap and the floor reduce, but do not remove, the risk of understating `SE_cur`.
- The model still has no injury, rest or lineup information, while the market does.

## Player statuses in Q1 prices

The app takes a status for each player instead of a count of missing players. Nothing was fitted for this. The Q1 offsets, thresholds and the pricing rule are the ones above; a status only decides for which flags a line is priced.

### Who is listed

- **The eight.** The eight players of a team with the most minutes over its last 10 games, by the core rule of [Phase A](#method): the window is filled from the previous season while the team has fewer than five games, and a player who last played for another team is skipped. The first five are the core five.
- **Long absences.** A player who was in the core five on the date of the first game he missed, has missed at least 10 consecutive games of the team in this season, and last played for this team. This is the definition of returns in the [availability protocol](AVAILABILITY_PROTOCOL.md). Only his latest run of at least 10 missed games counts. He leaves the group when the minutes rule puts him among the eight.

Both lists use only games on earlier NBA dates.

### What a status means

A status is **Available** (the default), **Uncertain** or **Out**. GTD, Doubtful and Questionable mean Uncertain; Probable counts as Available. A long absence is Out by default until the first game back.

**Changed on 2026-12-30 (v5.7.0), before the first use: missed games and roster changes.**

1. *Missed the last games.* A listed player who missed his team's last two games or more starts as Out. After one missed game he is only marked. The rule was fixed before the count: start as Out from the number of missed games after which at least 60% also miss the next one. Counted on the local seasons 2019-20 to 2026-27, only with games before the date:

   | Missed in a row | Core five, missed the next game too | The eight |
   |---|---:|---:|
   | 1 | 50.6% of 4,698 | 52.5% of 8,680 |
   | 2 | **68.6%** of 1,662 (66.3 to 70.8) | **70.3%** of 3,870 |
   | 3 | 77.7% of 654 | 78.1% of 2,190 |
   | 4 or more | 84.9% of 239 | 82.8% of 1,892 |

   This start counts only after the team has been saved, so a team that nobody checked keeps no flag.
2. *Roster changes.* An entry *Traded*, *Out for the season*, *Out until a date* or *Waived* sets the player to Out in every game from its date on, as soon as it is saved. The team still has to be confirmed as checked. A status chosen in one game wins for that game. The order is: the status chosen in the game, the roster entry, the long absence, the missed games. *Out until a date* ends as Uncertain. A game that has started keeps what it had.
3. *What stays.* Who belongs to the core five and to the eight, and what a flag means. A core player who was traded still counts as missing until the minutes rule drops him, because the offsets were measured that way on past seasons, trades included. A player who joined adds nothing: he is a note until he has played.

The study is `python -m nba_win_estimator.status_rules_study`.

The flag of a team is the number of its core five who are Out: 0, 1 or 2+. The offsets were fitted on the number of missing core-five players, so no other status enters a price: those of players six to eight are stored for later research, and a long absence never counts as a missing core player.

### Cases

An Uncertain core player plays, or he does not. All combinations of a game reduce to the possible flags of each team, so there are at most nine cases. Each case has exactly the price that its flags alone would get: the forecast the app prices with for those flags, with the residuals and the posterior bias of that forecast.

- **Main case.** Every Uncertain player plays. Its flags are stored, and its forecast is the only one of the game, so the point evaluation is not mixed. This is a convention, not a measured rate.
- **Side, points, P(over), EV and fair line** are those of the main case.
- **Cautious EV** is the lowest EV robust of that side over all cases. The tier uses it with the unchanged thresholds.
- **PASS**, when another case favours the other side.
- When the tier is lower than in the main case, the reason is *depends on NAME*: the uncertain players of the teams whose flag differs in the deciding case.

The lowest value over a set can only fall when a case is added, so an uncertain player never raises a tier.

A team whose absences were not checked has no flag. The lines of the game are then priced from B0 without any flag, as before, so an uncertain player of the other team changes no price. They stay PASS while only confirmed flags are priced.

The groups are those of the list the statuses were saved with. When the core five change afterwards, the Inputs page asks to save them again. From tipoff on the saved groups stay.

### First game back

A player of the group Long absences who is Available or Uncertain for his first game back caps every Q1 line of that game at PASS, with the reason *NAME returns after N missed games*. No number changes. The full-game total keeps its tier and shows the same words as a warning. From the second game on there is only a note.

**Changed on 2026-12-30 (v5.7.0), for lines stored from this version on.** The cap applies only when the player averaged at least 24 minutes over his last 10 appearances before the absence. For the others the grade stays and the return is a note. The limit was fixed before the count. A list from an earlier version does not hold these minutes, so there the cap stays. On the local seasons:

| | At least 24 minutes before | Fewer |
|---|---:|---:|
| Returns, 2019-20 to 2026-27 | 266 | 38 |
| Minutes in the first game back, mean and median | 23.1 and 23.0 | 16.3 and 16.0 |
| Q1 error of his team's points, 2021-22 to 2025-26 | 4.87 (188 returns) | 4.06 (26 returns) |

In ordinary games the same error is 4.68 (5,914 team-games). The lighter group minus ordinary games is −0.62 points (−2.08 to 1.01), and for the Q1 total −0.31 (−2.19 to 1.77). So the lighter group shows no larger error, which was the condition for the new rule. It is small: 26 games cannot exclude an error up to about a point larger.

No points are added for a return. The Stage 8a study, run by the [availability protocol](AVAILABILITY_PROTOCOL.md), found no stable error of the ensemble in such games (120 and 57 team-games), and its correction by player value overshot.

### Records

- The method is stored as `robust-bias-cases-v1` in `cases_method`, beside `method`, which names the price of the main case. The line stores the main case's EV robust and tier, and the side and EV robust of every case. A line without an uncertain or a returning player stores nothing new and is identical to one priced before.
- Every status of a checked team is a row in the append-only journal table `player_statuses`, with the player, team, game, source `typed`, the time it was typed and the time it was recorded. A change is a new row. A flag typed as 0, 1 or 2+ over the statuses of a team adds a row *Withdrawn* for each of its players, who then count nowhere. A status recorded at or after tipoff is marked late. An update after tipoff adds nothing that nobody typed.
- After the game, `player_appearances` stores whether the player has minutes in the box score of that team and game. This is recorded for evaluation and never enters a forecast.

### Evaluation

**Did the uncertain players play?** counts one status per player and game, the last one recorded before tipoff. Rows are the core five and players six to eight marked Uncertain, and first games back marked Available or Uncertain. The share with a Wilson 95% interval is shown from 50 players on; below that, counts only. No decision follows from the table. It collects data for a later, pre-registered test of lineups on real pregame information.

### Limitations

- That the main case is right most of the time is an assumption until the record shows it.
- The worst case ignores how likely it is. A player who almost certainly plays lowers a tier as much as a true game-time decision.
- The offsets were fitted on target-game minutes and know only the number of missing players, not who they are.
- The full-game total, its price and the win probability do not use statuses.
- A player who comes back for one game and is lost again counts as returned. His next comeback is an ordinary game unless he misses 10 more games in a row.
- Early in a season the core five come from the season before. The group then also holds players who left the league or were released: they last played for this team.

## Promised against real

A price says how often its side should win. `promised_results.csv` sets that beside what happened, for the lines graded A or B, one row per market (Total, Q1 total, Q1 home, Q1 away):

- **Lines.** Those the market evaluations count: the latest valid revision before tipoff, priced from a fresh forecast, with the side and grade as recorded, and with a win or a loss. Pushes are counted apart and are in no rate.
- **Promised.** The mean chance of the side without a push, `P(side) / (P(over) + P(under))`.
- **Real.** Wins divided by wins and losses, with a Wilson 95% interval.

Below 100 lines the row says *No conclusion*. The table is computed after every import and describes. It is not a pre-registered reading, and no price, grade or model follows from it.

## Closing line value

Closing line value (CLV) measures whether the market moved toward our side after we priced a line. It is a check of the priced lines, not a model and not a source of tiers.

### Definition

The closing line is the last pregame line of the same market, offered just before tipoff, not a live line. For a priced line `L` with side OVER or UNDER and closing line `C`:

- OVER: `CLV = C − L`;
- UNDER: `CLV = L − C`.

CLV is in points. It is positive when the closing line moved our way. It does not depend on the result: a pushed or unsettled game has the same CLV as a graded one.

CLV covers the line revision that enters evaluation, for the full-game total and the Q1 total, home and away lines. A line counts only when it has a side. Late revisions, revisions replaced by a later one and revisions whose fixture identity changed are left out, as in the market evaluations. A line without a closing line is counted but not scored.

### Why CLV

A line's return depends on the result of each game, which is mostly noise. Several hundred settled bets are needed before the return separates an edge of a few percent from zero. CLV is far less noisy: lines that beat the close tend to beat the market in the long run, and a few points of movement show up within weeks. CLV therefore gives an earlier, outcome-free check of whether the sides the model picks agree with where the market goes.

### Records

Closing lines are typed in the app from tipoff until 7 days after it, or fetched by Daily Update in the same window ([below](#closing-lines-from-a-source)), and refused outside it. Import Market Lines, and Daily Update with it, records them in the append-only journal table `closing_lines` (journal schema 5): one row per fixture, market and revision, with the line, source `manual`, the recording time in UTC and the fixture identity. A closing line belongs to the game by its date and teams, so a new tipoff on the same date keeps it. A typed value equal to the latest revision is unchanged, however long ago it was stored; a new value is a new revision, and CLV uses the latest one. The priced-line rules are unchanged: a line typed after tipoff is still stored as late and PASS and is left out.

### Closing lines from a source

*Added on 2026-12-30 (v5.7.0), before the first value was stored.* Daily Update can fetch the closing lines by itself from [OddsPapi](https://oddspapi-v4.mintlify.site/en/docs/). It is off until a read-only check has passed and the maintainer switches it on.

- **Reference bookmaker: Pinnacle** (`pinnacle+30`), the sharpest market that the source covers. It was fixed before the first value and is never chosen by results. The line of the maintainer's own bookmaker is stored beside it as a description and is never read.
- **Which price.** The last prices of both sides that were set before the planned start, or before the real start when that is earlier. A price from this moment or later is never used. A line counts only while both sides could be bet. A market whose last price was taken down more than 60 minutes before the same moment has no closing line.

  *Changed on 2026-12-30 (v5.7.1), before any closing line was stored.* v5.7.0 took the last price before the real start. The source records that start later than the ball goes up, so a live price could stand before it, which would harm the Q1 lines most. The source itself advises the planned start. The cost: in a game that starts late, the prices of the last minutes before the real tip-off are not used.
- **The main line** is the one whose two odds are closest to each other, among the lines that could be bet until the last minute.
- **Which game.** Both teams, the date in US Eastern time and a tipoff within 3 hours must agree, and exactly one game may fit. In any doubt nothing is taken.
- **Which games are asked for.** Those that tipped off within the last 7 days and have a priced line without a closing line, A and B first, then the oldest, on at most three days each. An answer that is missing or unreadable for one game leaves the others alone. A list without any finished NBA game is a fault of the source: it uses up no day of any game. While the file that holds the start date cannot be read, no line enters a reading. 50 requests of the month stay in reserve.
- A closing line typed by hand wins and is never replaced. Each row stores its source, bookmaker, price time and both odds.
- Handicap and winner prices of the same answer go to `data/market/market.sqlite3`. They are used only by the [trial records](RARE_SITUATIONS_PROTOCOL.md).

**The bookmaker of my line.** *Added on 2026-12-30 (v5.9.0).* From v5.9.0 on my line can come from another bookmaker than before. A fetched line is that of the one bookmaker chosen in Settings, Fortuna or Superbet; a typed one is that of the bookmaker named there for typed lines. The source and the bookmaker are stored with each line. One bookmaker is fixed in advance, and the page never takes the better of two for a pick: a choice made after seeing the pick would raise the closing line value without any skill. The pre-registered readings keep their rules, their lines and their counts. Evaluation shows the mean closing line value by bookmaker as a description. A change of the bookmaker during the season can move the mean, because the closing line is Pinnacle's and bookmakers follow Pinnacle to different degrees.

A later fetch never replaces a saved line by itself. Evaluation takes the last line that was stored before tipoff. If the page renewed it until the start, my line would become the closing line, and its closing line value would be about zero for a false reason.

**Start of counting.** *Changed on 2026-12-30 (v5.7.0), when no closing line had been recorded and no result had been seen.* The readings below and those of [My bets](#real-chance) ask for a closing line of at least 80% of the A and B lines or start at the first hundred. Lines from the months without any closing line would refuse them for good. So once the automatic step is switched on, only lines from the next NBA date on count, for all three groups of My bets and for the pre-registered reading. The date is stored at the first switch-on and never moved, also when the step is switched off and on again. Without a start date every line counts, as before. The 80%, the 100 lines and the intervals stay. The other rows of the table describe all lines, as before.

### Evaluation

The export `clv_evaluation.csv` reports, for each data status (Fresh, Stale), market (Total, Q1 total, Q1 home, Q1 away), tier rule (As recorded, Robust bias v1, Calibration median) and segment (A, B, A+B, PASS):

- the lines, the lines with a closing line and the lines without;
- the mean CLV with a 95% interval;
- the share of positive CLV with a 95% Wilson interval, and the shares at zero and negative. All three share one denominator: the lines with a closing line.

The interval resamples whole groups of lines, 2,000 times with seed 2027, and takes the 2.5% and 97.5% quantiles of the resampled mean. It uses 14-day blocks when the lines span at least 8 of them, as `block_se` does; otherwise whole NBA dates when there are at least 20; otherwise no interval is given. The unit used is reported in each row. This 95% interval only describes; the [reading](#pre-registered-reading) uses another one. As recorded uses the side and tier each line was stored with. Robust bias v1 and Calibration median cover the lines whose signal stores both prices, so they are compared on the same lines. For the Q1 markets, Robust bias v1 with player cases joins them from the first line with an uncertain or a returning player on; the rows of the total do not change. Lines priced from stale forecasts have rows of their own, with data status Stale. `clv_lines.csv` lists every priced line with its closing line and the CLV of each rule.

### Pre-registered reading

Only one row is read: **market Total, tier rule As recorded, Fresh, segment A+B**. It was chosen before any closing line was recorded.

- It is read only at 100, 200, 300… lines with a closing line. Before the first hundred it says *Too early*. Between two readings the last one stays.
- A reading takes the first 100, 200, 300… lines in the order in which their closing lines were first entered, with the closing lines stored at the moment the last of them was entered. It can therefore be recomputed from the journal at any time. A closing line corrected later enters at the next reading.
- It says *Edge indicated* when the whole two-sided 99% interval of the mean CLV, defined below, is above zero, and *No edge indicated* otherwise. Without at least 20 NBA dates and 3 blocks of 14 days there is no interval. It then says *Too few dates*, which is no edge either.

**The interval of a reading.** Two intervals are computed from the same *N* lines with mean *m*: one with NBA dates as groups, one with 14-day blocks. With *G* groups, *n<sub>g</sub>* lines in group *g* and *S<sub>g</sub>* the sum of their CLV:

`SE = sqrt(G / (G − 1) × Σ (S_g − m × n_g)²) / N`, and the interval is `m ± t(0.995, G − 1) × SE`.

The low end of the reading is the lower of the two low ends, and its high end the higher of the two high ends. Lines of one date depend on each other. Neighbouring dates may too, which only the blocks can see. The blocks are few, and the *t* quantile with *G* − 1 degrees of freedom allows for that. Evaluation and [My bets](#real-chance) use the same function.

`clv_evaluation.csv` holds the reading in the primary row: its lines, time, mean and interval, and the count at which the next one is due. The daily mean and its 95% interval follow every import and only describe.

**Changed on 2026-12-28 and 2026-12-29 (v5.5.0; v5.4.0 read otherwise).** Both changes were made before any reading of 100 lines: the copy of the journal checked on 2026-12-28 held none.

1. *2026-12-28: when it is read.* Up to v5.4.0 the row was read after every import, from 100 lines on, with the 95% interval. In simulated seasons without any edge *Edge indicated* appeared in 14 to 20% of the seasons, because the interval was looked at every day. Since then it is read only at each full hundred, with a 99% interval.
2. *2026-12-29: which interval.* The 99% interval was first taken from the bootstrap of the daily figures. With 8 to 12 blocks that interval is too narrow, and with whole dates it takes neighbouring dates as independent. The rule above replaces it.

Share of simulated seasons without an edge in which *Edge indicated* appears at some reading. 1,200 seasons per case, 165 dates, about 5 lines per date, line moves with a standard deviation of 2 points, and an effect shared by the lines of one date of 0.5 or 1.0 points:

| Correlation of neighbouring dates | Bootstrap, blocks from 8 on (2026-12-28) | Bootstrap, whole dates only | This rule |
|---|---:|---:|---:|
| 0 | 6.6 to 6.8% | 3.2% | 0.3 to 0.8% |
| 0.5 | 9.4 to 13.0% | 7.3 to 12.2% | 1.9 to 2.3% |
| 0.8 | 16.8 to 26.1% | 18.5 to 31.2% | 4.8 to 6.5% |

The price is that a small edge is found less often. Within a season a true mean CLV of +0.3 points is found in 23 to 73% of cases (55 to 92% with the bootstrap of 2026-12-28), and one of +0.6 in 57 to 100% (85 to 100%). One of +1.0 is found in 92 to 100%, and one of +1.8, which a bet on a total needs, in every simulated season. The first reading often falls on too few dates: in about a third of the simulated seasons.

**What a bet needs.** *Edge indicated* does not mean that a bet pays. At odds *o* it pays from a chance of 1 / *o*, so the mean CLV has to reach (1 / *o* − 0.5) / *d* points, with *d* = 0.022 for the full-game total ([Points into chance](#real-chance)). At the default odds of 1.85 that is about 1.8 points, before tax. The Evaluation page shows the number for the odds in Settings next to the reading.

Every other row is descriptive. With 4 markets, 3 rules, 4 segments and 2 data statuses there are close to 100 rows, so some would show an apparent edge by chance alone.

### Limitations

- A fetched closing line is that of another bookmaker than the one of the priced line. A constant difference between the two would enter the CLV of every line in the same direction as the side it favours.
- The closing lines typed by hand come from one bookmaker, so they carry entry errors and that bookmaker's own margin and timing. The recording time is stored but not modelled, and nothing checks that a value is the true last pregame line.
- Lines are stored at the default odds, and no odds are recorded for the closing line. CLV is therefore in points, not in probability or price; a move across a frequent total, such as from 219.5 to 220.5, counts the same as any other one-point move.
- Q1 lines are fewer and their markets thinner, so their CLV is noisier.
- A positive CLV shows agreement with later market movement, not profit. A line that beats the close still loses money if the bookmaker's margin is larger than the edge.

## My bets: real chance, stake and choice

The page My bets says what is worth betting tonight and keeps the coupons that were really placed. Nothing in it feeds back into forecasts, prices, grades or the journal. The rules are in `app/real_chance.py`, `app/proposal.py`, `app/coupons.py` and `app/portfolio.py`, the storage in `bets_store.py`.

### Real chance

The model's P(over) and EV are never used for a stake, because past tests found no edge in them. A pick of the program starts at 50%, because it is priced at the stored odds, which stand for two equal sides (for typed odds see below):

`chance = 0.5 + d × move`

*d* is the gain in the chance to win for one point of line. The *move* is the number of points by which the line is better than the fair one. It comes from the CLV of earlier lines or from a second bookmaker, whichever is larger. The two are not added, because both may measure the same thing.

**A coupon typed by hand** has odds of its own, and they carry information. When my side pays 1.95 and the other 1.76, the bookmaker gives my side about 47%. On the tab *Add a coupon* 0.5 is therefore replaced by a start:

`start = 0.5 × min(1, usual odds / odds before tax)`

- The usual odds are those stored with my line for that market, or the default odds in Settings when there is no line. Usual odds above 2.00 count as 2.00, because two equal sides never pay more.
- The odds before tax are the payout divided by the stake, divided by what the [tax of the bookmaker](#stake) leaves (1 or 0.88). The form starts from the tax of my line's bookmaker, and I can change it there.
- For a double, the product of the usual odds is compared with the odds before tax, and each bet gets the square root of that factor.
- Odds at or below the usual ones change nothing. The gain or loss of the line is added afterwards, and the chance is never below 0.

*Changed on 2026-12-30 (v5.7.0):* when both odds of the priced line were typed on Inputs, the usual odds are those that two equal sides would have at the same margin, `2 / (1/over + 1/under)`.

Without an edge the chance times the real odds is then at most 1, whatever the odds. Tonight's proposals use the same start when I typed the odds of the picked side for that very line; at the stored default odds they start at 0.5. The numbers stored with a coupon are those of the proposal.

*Changed on 2026-12-30 (v5.7.0):* before, no real odds were known when a proposal was made. With typed odds a start of 0.5 would propose a side only because the bookmaker gives it less than one half: at 2.20 against 1.65 its chance without the margin is 42.9%. The start is never above 0.5, so this rule only removes or lowers bets. The tab *Portfolio* uses the same start, without the gain or loss of the line, for its comparison with luck and for the end of the season. It takes the tax stored with the coupon. A coupon without one, such as every coupon from before v5.11.1, takes what the switch of the page said when it was first typed. So a later change of a tax does not change the past.

**Move from closing lines.** Three groups are read: the full-game total, the Q1 total, and the Q1 total of one team (home and away pooled). A group holds the fresh lines with the grade A or B as recorded, one row per line, with the CLV defined [above](#definition).

- A group is read only at 100, 200, 300… lines with a closing line, in the order in which the closing lines were entered. Of the group's lines whose 7 days for a closing line are over, at least 80% must have one; otherwise that reading is refused and the next hundred is the next chance. Between two readings the last one stays in force.
- The move is the lower end of the two-sided 99% interval of the mean CLV, never below 0. It is the [interval of the pre-registered reading](#pre-registered-reading), from the same function: the wider of the one by NBA dates and the one by 14-day blocks. With fewer than 20 dates or 3 blocks it is 0.
- A reading is stored with its lines, so a line entered later does not change it. A corrected closing line does.
- The move counts only up to the distance at which *d* was measured: 5 points for the full game, 3 for the Q1 total, 2 for one team in Q1.

This is a new use of CLV. The [pre-registered reading](#pre-registered-reading) answers another question, about the A and B totals together, and gives words instead of points. Both are made at each hundred lines with the same 99% interval. *Changed on 2026-12-29 (v5.5.0):* v5.4.0 took the 0.5% quantile of the group bootstrap. The page reads stored readings with the new interval too.

**Points into chance.** *d* is the share of games that end within the reach of the line, divided by twice the reach, rounded down. `line_value.json` holds the values with their provenance.

| Group | *d* | Measured, with 95% interval | From |
|---|---:|---:|---|
| Full-game total | 0.022 | 0.0221 [0.0209, 0.0232] | 4,901 games of 2022–23 to 2025–26 against the market total; the same as in Stage 16 |
| Q1 total | 0.048 | 0.0480 [0.0460, 0.0501] | 5,271 errors of the registered Q1 B0 model |
| Q1, one team | 0.067 | 0.0675 [0.0645, 0.0705] | The same model, home and away pooled |

Against real frequencies: on the same games a line that was better by 1, 2, 3, 4 and 5 points won 2.3, 4.4, 6.7, 9.0 and 11.0 percentage points more often; 0.022 per point gives 2.2 to 11.0. When these values were fitted there were no historical Q1 lines here. Real first quarters around lines made from the market total and handicap give 0.049 [0.047, 0.051] and 0.068 [0.066, 0.070], so the committed Q1 values are slightly cautious. The values are refitted once a year by hand with `python -m nba_win_estimator.line_value`.

**A second bookmaker.** For tonight's A and B picks another bookmaker's line can be typed: `fair line = my line + t × (second line − my line)`.

- *t* starts at 0.5. For two bookmakers about which nothing is known this is right on average, whatever the gap.
- The gap counts only when both lines were typed at most 10 minutes apart. My line has the time it was entered, or of a later confirmation that it still stands. From a gap of 3 points (1.5 in Q1) both lines must be checked again first; that check holds only for the two lines that were looked at.
- The better line is the one to take, and the chance is that of the better line. When mine is better, its advantage is *t* × gap; when the other one is, (1 − *t*) × gap. Once *t* has been learned, the second formula uses the upper end of its interval instead of *t*, which is stricter. With several bookmakers the best line wins, and the smallest of their gaps counts.
- *t* learns from pairs of lines and never from wins and losses. It is the slope through the origin of (closing line − my line) on (second line − my line), for pairs at most 10 minutes apart with a gap of at least 0.5 and a closing line. Full game and Q1 are separate, and whole games are resampled together. It is read at 100, 200, 300… pairs. When the 99% interval lies wholly above or wholly below 0.5, *t* becomes its lower end, kept between 0 and 0.9; otherwise it stays as it was.

**Pinnacle.** *Added on 2026-12-30 (v5.9.0), before any line of Pinnacle was stored before a game.* The button on Inputs brings Pinnacle's lines at the same minute as mine. Pinnacle is a second bookmaker by the rules above, with these differences:

- **Chances are compared, not bare lines.** `p_mine` is the chance of over from my two odds, with the margin taken out in proportion. `p_pinnacle` is the same from Pinnacle at my line. When Pinnacle does not show my line, its nearest line is taken and *d* is added for each point between the two; beyond the reach of *d* a gap in favour of a side is not believed, and a gap against it counts as one at the reach. While Pinnacle has its marked main line closed, nothing is compared: it is moving that line, and the lines that stay open may stand far away. The gap is

  `gap = (p_pinnacle − p_mine) / d`, in points, above 0 in favour of over.

  Example with invented prices: my Q1 line of one team is 25.5 at 2.05 / 1.80, so `p_mine` = 46.8%. Pinnacle has 24.5 at even odds, so at 25.5 it gives over 50% − 6.7 = 43.3%. The gap is −3.5 / 6.7 = −0.52 points, in favour of under. The bare lines are 1.0 apart.
- **Nothing is counted twice.** The chance of a side starts at my own odds' chance of it, never above one half. What my odds say already is in the start, and the gap holds only the rest. Example: over 25.5 pays 2.05 at my bookmaker, and Pinnacle takes both sides as equal at 25.5. The over starts at 46.8% and the gap is 0.48 points in its favour. Even the whole gap brings it only to 50%, Pinnacle's own number.
- **Missing odds.** With only one of my two odds, equal sides are taken to pay the default odds: the chance of that side is 0.5 × default odds / its odds. The other side's odds then follow from the same sum, 2 / default = 1 / over + 1 / under, and are not taken as the default odds. Without any of my odds, both sides are taken as equal, and a gap counts only against a side: in favour of one it may be nothing but the odds that I did not type. The page says so. A Pinnacle line that I type has no odds and counts as even.
- **Time.** A fetched line has the time of its fetch, so the lines of one click are always together. A later fetch that still shows my fetched line confirms it, with its odds of that moment. When my bookmaker no longer shows it, nothing is compared and nothing is proposed until I take the new line. A typed line is confirmed only by me. Odds are half of the comparison, so new odds for the same line have their own time, and Pinnacle has to be fetched again within ten minutes of them. My confirmation of a fetched line brings back neither older odds nor a line that is no longer shown. Of a fetched and a typed line of Pinnacle the newer one counts.
- **A gap in favour of a side counts with two thirds of *t*, a gap against it with all of *t*, at least one half.** The reason is the simulation below. The larger of this move and that of the closing lines counts, never their sum. A gap of 3 points (1.5 in Q1) must be checked first; until then it counts only against a side. A check holds for the odds that were there when I looked, not for those of a later fetch.
- **With another second bookmaker as well** the lower of the two chances holds. No pick is ever moved to Pinnacle's line, because no bet can be placed there.
- **The share *t* of Pinnacle is learned apart** and is stored apart. The closing line is Pinnacle's own. So such pairs show only whether Pinnacle moves towards my bookmaker before tipoff. They cannot show that Pinnacle is right: a Pinnacle that never moves gives *t* = 1, whatever the truth. Therefore *t* starts at one half and its readings may only lower it. A pair is taken at the moment and the odds at which I took my line, not at the last fetch, when Pinnacle would be compared with itself. Lines of Pinnacle that I typed as a second bookmaker no longer enter the *t* of the other bookmakers; readings that are stored stay.
- **A record** counts how often the sides that a gap favoured really won. It is a description, and no rule reads it.

**How large a gap must be.** At even odds of 1.85 half of the gap has to be worth 4.1 percentage points: 3.7 points for the total, 1.7 for the Q1 total and 1.2 for a team's Q1 line. With two thirds of *t* it is 2.5 and 1.8 points in Q1, and for the total more than the page compares. On the evening of 2026-12-30 the main lines of two bookmakers were the same as Pinnacle's in 34 of 48 comparisons and never more than 1.5 points away. A real gap is rare. In the [study of the odds histories](ODDS_HISTORY_PROTOCOL.md#result) this rule gave no bet at the five looks in 505 games of October to December 2026, so "nothing tonight" is the normal answer.

**Simulation (Stage 23B).** 6 million games per case with a true line, two bookmakers that miss it by noise and now and then by a gross error, half-point lines, margins as on that evening and odds rounded to 0.01. For the sides that qualify, the shown chance against the true one, in percent, for a team's Q1 line:

| Noise | *t* = 1/2: shown | true | 2/3 of it: shown | true |
|---|---:|---:|---:|---:|
| My bookmaker errs twice as much | 53.8 | 56.3 | 53.7 | 58.7 |
| Both err alike | 53.9 | 54.0 | 53.7 | 56.1 |
| Pinnacle errs twice as much | 53.8 | 51.5 | 53.7 | 53.2 |
| Two of three gross errors are Pinnacle's | 54.6 | 53.0 | 53.7 | 53.8 |
| Every gross error is Pinnacle's | 54.6 | 49.6 | 53.7 | 49.4 |

One half is right on average only when both err alike. As nobody knows who errs, the cautious share is used. The total and the Q1 total behave in the same way. In the last row no share helps: then the check of both lines is the only protection. With noise twice as large as on that evening and a Pinnacle that errs twice as much, even the cautious share shows about 1.8 points too much.

### Stake

- **Real odds** are payout / stake, so tax is already counted. With *12% tax* the page takes 88% of the stake as played: odds of 1.85 are really 1.63.
- **The tax belongs to the bookmaker of the line.** *Changed on 2027-01-02 (v5.11.1).* Each line takes the tax that Settings gives its bookmaker, in the proposal, the table beside Pinnacle, the double, the needed gap and the cost. Before, one switch counted for every line of the evening, so a line of a bookmaker with tax could look better than it was. The switch is left for lines whose bookmaker is not known. While Settings does not say whether a bookmaker takes tax, 12% counts and the page asks. Betclic starts without tax.
- **Only a hint.** A line that pays before its tax and not after it names my bookmaker for typed lines, when that one takes no tax. Its line and odds are not known then, so no stake follows before I type them.
- **Stake** = a quarter of Kelly at the real odds, at most 2% of the capital per coupon, rounded down to whole PLN; below 1 PLN there is no bet.
- **Capital** = the last confirmed balance plus the profit settled since then, less money paid out since. Money paid in counts from the next confirmation.
- **Weekly limit.** All coupons of an NBA week (Sunday to Saturday), placed and proposed, stay within a share of the capital, 5% by default. A coupon belongs to the week of its first game.
- **Odds above 1.95 count as 1.95** when the page decides whether a bet pays, so no single is proposed below a chance of 51.3%. In a double each bet is capped in the same way before the tax, so with 12% tax two equal bets need at least 54.7% each. The stake and the payout follow the real odds. The next section says why.

### False alarms

A season without any edge can still show a positive lower end by chance. 1,000 simulated seasons per case were read by this rule, in all three groups together, for three numbers of lines per night. The lines were independent, or alike within a night, or alike within a night and a fortnight, or neighbouring nights were alike too, with a correlation of 0.5 or 0.8. The same seasons were read with the interval of v5.4.0. The table gives the worst case.

| Season without an edge in which the page would ever propose a stake | Interval of v5.4.0 | This rule |
|---|---:|---:|
| Odds 1.85 | 0% | 0% |
| Odds 1.90 | 0.4% | 0% |
| Odds 1.95, neighbouring nights correlated by 0.5 at most | 1.4% | 0.3% |
| Odds 1.95, neighbouring nights correlated by 0.8 | 6.1% | 0.6% |
| Odds 1.95, line moves 1.5 times wider, correlated by 0.5 at most | 4.7% | 0.5% |
| Odds 1.95, line moves 1.5 times wider, correlated by 0.8 | 15.2% | 2.5% |
| Double after 12% tax, line moves 1.5 times wider | 0.1% | 0% |

The ceiling of 1.95 is still needed: the lower end itself is above 0 at some reading of one of the three groups in 1 to 16% of such seasons, and in up to 20% with a correlation of 0.8 (11 to 48% and 62% with the interval of v5.4.0). At odds of 2.00 each of these would become a bet. The table covers closing lines only. A gap to a second bookmaker is not a statistical reading and can give a stake on any night.

For *t*, on synthetic pairs, a reading leaves 0.5 by mistake in 1.0 to 1.6% of cases. A true 0.9 is found at 100 pairs in 38 to 80% of cases and at 200 in 71 to 99%, depending on the noise.

### Choice

- Only fresh lines with the grade A or B take part, before tipoff, stored in time and with checked flags in Q1. At most one bet per game: the highest chance first, then the grade, then the cautious EV, then a fixed order.
- *Best per game* goes through all of them, *Best per day* takes only the first and no double. There is no choice of all lines, because bets on one game often win or lose together, so stakes sized one by one would be too high.
- **Singles** are proposed when they have positive expected growth at the real odds.
- **A double** is proposed only when tonight has no single that does, also not one that was placed or whose game has begun, when both bets have a positive EV before tax, and the double has one after tax. One coupon has one bookmaker: of the strongest pick of each game, it takes the first two of the order that are at the same one. Lines whose bookmaker is not known count as one bookmaker, and never join a known one. After any coupon of the program was placed for the night there is none.
- **Fun plan**: off by default. When nothing has an edge, one single of 1% of the capital, at most one per night and three per week, inside the weekly limit, shown with its [average cost](#what-a-bet-costs). Its bet uses up the night also when it was saved as an own choice, for example at another line. It is not a recommendation.
- A proposal is stored with its numbers when it is shown, and stored again when it changes or is taken back. A coupon counts as the program's only when it has exactly the proposed bets, on the proposed or a better line and at odds that are still worth taking. A proposal is never recomputed for a past evening.

### Results and portfolio

- **Coupons** settle by the accepted final and Q1 scores and the line on the coupon, by the rule of the journals. A double is lost when one bet is lost. A push or a cancelled game in a double, whose other bet is not lost, asks for the paid amount. A postponed game stays open. A result set by hand wins over the scores and can be withdrawn.
- **Times.** A coupon is placed now while all its games are still ahead. Otherwise the offered time is one minute before the first tipoff of the night of its first game, marked as estimated. A result counts from the end of the game that decided it; one set by hand from the end of the game on its date, for today from now, and it keeps that moment while its date stays the same. No result counts from before the coupon was placed.
- **Balance** = paid in − paid out + settled profit. Open stakes are part of it and shown apart. The Sunday confirmation stores the amount that was seen; the difference is derived. When a forgotten coupon from before a confirmation is added, the seen amount stays and the difference is recomputed. An entry saves only the confirmations that it changes and shows. One that a corrected score has changed waits until it is accepted by itself.
- **As of.** A past date is rebuilt from all events by their own dates, also those entered later.
- **Groups.** The program's picks that were bet, own choices, and the program's picks that were skipped, on paper at the stored odds. A pick is not skipped when any coupon has it, at whatever line. Singles and doubles stay apart. A group gets a verdict only at 100, 200, 300… settled coupons, against 99% of what luck would give at the same stakes and real odds. Luck means that each bet wins with its start, as the coupon form computes it: 0.5, or less at odds above the usual ones. The result is shown with and without coupons added later, because one remembers winners more easily.
- **End of the season.** 4,000 simulated runs at the pace, stakes and odds of the last four weeks, with a fixed seed. Every bet, also of an open coupon, wins with the same start; the middle 90% is shown.

### What a bet costs

On average a bet brings (1 − q) × (p × payout − stake). p is the real chance that the page uses, and q is the chance that the points equal a whole line, which brings the stake back: the same value of a point as above, for singles only. The payout is after tax. Example: 20 PLN that pay 33.44 at one half give 0.5 × 33.44 − 20 = −3.28 PLN.

**For the cost alone, the start goes by the odds in both directions.** *Changed on 2027-01-02 (v5.11.1).* Instead of the one-sided start above it is

`0.5 × usual odds / odds before tax`, never above 95%.

What the line gains or loses stays on top of it. At odds of 1.50 with tax and usual odds of 1.85 this is 61.7%, so 100 PLN cost 100 − 0.617 × 1.32 × 100 = 18.6 PLN. The one-sided start would say 34.

Why do the two differ? They answer two questions. *Should I bet?* There a mistake in favour of the bet costs money, and low odds are no reason to bet: the formula takes the usual margin for granted and knows nothing about the side. So the proposal keeps its start of at most one half, and so do the stored chances and every reading. *What does this bet cost me?* There one half is no careful answer but a wrong one: a bookmaker who pays 1.50 gives the side far more than one half, and the cost would look almost twice as large as it is. At odds above the usual ones both formulas agree.

**Cost and luck** in the portfolio split the profit of the total and Q1 coupons that were won or lost in the chosen time. *Expected cost* is the sum of these averages, *luck* is the profit less that sum. From v5.11.0 a coupon keeps the chance that stood on the form when it was saved. One without it takes the start of its bets. Both are then corrected for odds below the usual ones as above; the stored chance itself stays. The page says how many coupons have none. Coupons of promotions, tests on the winner, player bets and arbitrage pairs are not in it. Luck is no skill: a selection that is really better than the chance used here would show as luck as well.

### Promotions

An offer is worked out as the average of its two ends, with r for what 1 PLN pays (the odds, × 0.88 with tax), p for the chance, S for the stake and q as above:

| Offer | If the bet wins | If it loses | Example with its value |
|---|---|---|---|
| **Freebet** F | F × (r − 1), or F × r when the freebet itself is paid out | 0 | 50 PLN at 3.00, p = 32%: 0.32 × 100 = **32.00** |
| **Higher odds** | S × (higher r − 1) | −S | 50 PLN at 2.50 instead of 2.00, p = 48%: 0.48 × 75 − 0.52 × 50 = **10.00** |
| **Refund** R of a lost stake, in cash | S × (r − 1) | R − S | 50 PLN at 2.00, p = 48%, all back: 0.48 × 50 = **24.00** |
| The same as a freebet | S × (r − 1) | R × the value of 1 PLN of a freebet on a bet like this one, less S | 24 − 0.52 × (50 − 24) = **10.48** |
| **No tax** | S × (odds − 1) | −S | 50 PLN at 1.90, p = 50%: 22.50 − 25 = **−2.50**, so worth nothing |

- **The chance** comes from Pinnacle's two odds of exactly this line, from a fetch at most 10 minutes old, without the margin in proportion. Else from both odds of a second bookmaker. Else one half, only when the odds are within 0.10 of the usual ones. Otherwise there is no value. Our model is never asked.
- **A turnover** of n times the bonus, or the amount, costs n × that × the margin of an ordinary bet, which is 1 − 0.5 × the default odds × 0.88 with tax. It is taken from the bonus and never below zero, because nobody has to go on. For a refund as a freebet it is due only when that freebet wins. Three times 100 PLN at 5% takes 15 of them, so the first example is worth 0.32 × 85 = 27.20. A turnover often costs more in practice: with a time limit or minimum odds of its own one bets what one would not choose.
- **Other odds** in the table keep the margin: twice the odds have half the chance.
- **The other side covered.** The stake makes both ends equal: (win − lose) ÷ what 1 PLN pays on the other side, rounded to whole PLN. The smaller end is called sure only when every part is cash at once.
- **A coupon of a promotion** has its own row. It is in no edge, rate, reading, comparison or luck. Its money is in the balance, and its own stake counts in the weekly limit. A freebet has no stake of mine.

### My own view

Written before the first view. A view is my side of a total, a Q1 line or the winner, my chance for it from 1% to 99%, and one of eight reasons. It changes no proposal, stake or forecast: no other part of the program reads it.

- **What counts.** The last revision saved before tipoff, by the start that was known then and by the one known now, whichever is earlier. A later entry is refused. Games that were postponed or moved to another date do not count, and neither does a push. Whether the program's pick and grade were in sight on the page is stored, and once true stays true.
- **The chance of the line** is stored with the view: Pinnacle's last fetch of exactly this line, else my two typed odds, both without the margin in proportion, else one half for a line of points. The winner without odds has none and is not compared.
- **Scores.** The Brier score is the mean of (chance − 1 or 0)². Lower is better; one half every time gives 0.25. Mine and that of the line are computed on the same views.
- **The reading.** No verdict below 100 views with a result and a chance of the line. Then at the first 100, 200, 300… by the time of the game: the mean difference, mine less the line's, with the [99% interval](#pre-registered-reading) of the closing-line readings (by NBA date and by 14-day blocks, the wider end counts, at least 20 dates and 3 blocks). Wholly below 0: my chances were better. Wholly above 0: worse. Otherwise no difference that luck cannot explain. The views of a reading are stored by name.
- **Reasons** get counts and scores and never a verdict. With eight groups one of them always looks good by luck.
- **The closing line** moved my way when it ended above my line for an over, below it for an under, or with a higher chance of my winner. This too is only a count.

### Limitations

- The chance rests on closing lines typed by hand from one bookmaker, see [above](#limitations-6).
- Odds below the usual ones keep the start of 0.5 in the readings, although such a side wins more often. A group of coupons at low odds can therefore look better than luck. Only the [cost](#what-a-bet-costs) counts them in both directions.
- A coupon from before v5.11.1 knows only what the switch said. If the switch was wrong for its bookmaker, its odds before tax are wrong too.
- That a better line than the close wins more often by *d* per point is an average over games and lines. It does not know the game.
- The gap to Pinnacle rests on the assumption that nobody knows which of the two bookmakers errs. If Pinnacle errs more than my bookmaker, the shown chance is too high.
- The winner and the handicap are compared by the radar with bare lines, not by chances.
- *t* = 0.5 is an assumption until 100 pairs are read. A bookmaker that is usually off makes the gap look like an edge.
- The rule finds only large and lasting edges. At odds of 1.85 a single needs a chance of 54.1%, so the lower end of the mean CLV must reach 1.9 points on the full game, 0.9 on the Q1 total and 0.7 on one team in Q1; the mean itself must be higher.
