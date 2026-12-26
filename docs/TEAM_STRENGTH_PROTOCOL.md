# Team-strength protocol (Stage 11, Part A)

This is a pre-registered research design, committed before any result is computed. It asks one question: **does a dynamic team-strength model of the scores (M5) make the ensemble better?**

- It is research only. It changes no forecast, artifact, registry entry, setting, workbook or app page, and trains no production model.
- No variant, effect, threshold or season is added or changed after results are seen.
- Where the task left a choice open, this document takes the simplest defensible option and says why ("Choice:").
- Nothing here can show a betting edge.

**What was seen before this commit.** The Stage 3, 8a and 10 reports; the number of games per season and stage; the list of neutral-site games. No forecast, likelihood or error of M5 was computed.

## Data

- Only the private data copy in the `nba-recalibration` worktree is read. Nothing is downloaded.
- Games: `daily_forecast.load_closed_history`, offline, 2018-19 to 2025-26. **No file of 2026-27 results is read.**
- Season *k* ends in year *k*.

| Seasons | Use |
|---|---|
| 2018-19 to *s − 1* | parameters of M5 for season *s* |
| 2020-21 to 2023-24 | also fusion and calibration seasons, each for the season after it |
| 2021-22 to 2024-25 (2022–2025) | development, pooled for the decision |
| 2025-26 (2026) | reused holdout: reported, never used to choose |

## M5a: a Gaussian state-space model of scores

For a game with home team *i* and away team *j*:

- home points = L + H/2 + A_i − D_j + e_h
- away points = L − H/2 + A_j − D_i + e_a

A is a team's attack and D its defence, in points against an average team. L is the league scoring level per team. H is the home advantage in the margin; it is 0 at a neutral site. The errors e_h and e_a are normal with a common variance σ² and correlation r, because pace and overtime move both scores together.

**Within a season** A, D and L are random walks with a variance per calendar day: q_A, q_D, q_L. H is constant within a season.

**Between seasons** every strength is multiplied by φ < 1, which moves it towards the league mean of 0, and gets extra variance s_A² or s_D². L and H keep their value and get extra variance s_L² and s_H².

**Start (before 2018-19).** A and D are independent normal with mean 0 and the variance s²/(1 − φ²) that the yearly step itself implies. L starts at 110 with standard deviation 10, H at 2.5 with standard deviation 2.

**Filter.** A Kalman filter in date order. All games of a date are forecast from the state before that date, and only then does the date update the state. The forecast is normal: a mean for both scores and a covariance that contains the uncertainty of the strengths.

**Games.** Regular-season games, neutral sites included. Choice: playoff, play-in and cup-final scores do not enter. They are played at another pace and with other rotations, and using them would need an extra effect.

**Fitting.** The ten parameters σ, r, q_A, q_D, q_L, s_A, s_D, s_L, s_H and φ maximise the likelihood of the one-step forecasts of all games of 2018-19 to *s − 1*.

- Optimiser: L-BFGS-B on transformed parameters (logarithms of standard deviations, inverse hyperbolic tangent of r, logit of φ), one fixed start, numerical gradients.
- Start: σ 11, r 0.3, daily standard deviations 0.15 (A, D) and 0.10 (L), yearly 2.5 (A, D), 1.5 (L), 0.5 (H), φ 0.7.
- Bounds: daily standard deviations 0.001–1, yearly 0.01–10, σ 5–20, r −0.9 to 0.9, φ 0.05–0.98. A parameter at a bound is reported.
- The parameters are fixed before season *s* starts. The state goes on learning from earlier dates of season *s*.

## M5b: M5a plus the schedule

The mean of each score gets effects of six schedule facts known before the game, for the team itself and for its opponent. With x_i for the scoring team and x_j for its opponent, points change by b·x_i + c·x_j.

| Fact | Definition |
|---|---|
| No rest | 1 if the team also played the day before |
| Long rest | 1 if it had three or more days without a game, or this is its first game of the season |
| Games in 7 days | its games on the seven dates before the game date |
| Travel | great-circle distance from the city of its last game to this one, in 1,000 km |
| Time zones | absolute difference of local time between the two cities, in hours, on the game date |
| Visitor at altitude | 1 for the visiting team in Denver or Utah, unless it is Denver or Utah itself |

- That gives 12 coefficients. Choice: two rest classes against "one or two days off", because the effect of rest is not a straight line.
- Rest and the seven-day count use every game of the season, including the cup final and the play-in. Games of the target date never count.
- **Position.** Before its first game of a season a team is at home. After a game it is in the home team's city. After a neutral-site game it is taken to be back home, and the travel to a neutral site is set to 0, because the data does not name the venue.
- The coefficients are fitted together with the ten parameters by likelihood on 2018-19 to *s − 1* (generalised least squares inside the likelihood) and are frozen for season *s*. They have no penalty.

**Coordinates** (latitude, longitude, time zone), typed from general knowledge. City level is enough for distances in 1,000 km.

| Team | Lat | Lon | Zone | Team | Lat | Lon | Zone |
|---|---|---|---|---|---|---|---|
| ATL | 33.76 | −84.40 | New York | MIA | 25.78 | −80.19 | New York |
| BKN | 40.68 | −73.98 | New York | MIL | 43.05 | −87.92 | Chicago |
| BOS | 42.37 | −71.06 | New York | MIN | 44.98 | −93.28 | Chicago |
| CHA | 35.23 | −80.84 | New York | NOP | 29.95 | −90.08 | Chicago |
| CHI | 41.88 | −87.67 | Chicago | NYK | 40.75 | −73.99 | New York |
| CLE | 41.50 | −81.69 | New York | OKC | 35.46 | −97.52 | Chicago |
| DAL | 32.79 | −96.81 | Chicago | ORL | 28.54 | −81.38 | New York |
| DEN | 39.75 | −105.01 | Denver | PHI | 39.90 | −75.17 | New York |
| DET | 42.34 | −83.06 | New York | PHX | 33.45 | −112.07 | Phoenix |
| GSW | 37.77 | −122.39 | Los Angeles | POR | 45.53 | −122.67 | Los Angeles |
| HOU | 29.75 | −95.36 | Chicago | SAC | 38.58 | −121.50 | Los Angeles |
| IND | 39.76 | −86.16 | New York | SAS | 29.43 | −98.44 | Chicago |
| LAC | 34.04 | −118.27 | Los Angeles | TOR | 43.64 | −79.38 | New York |
| LAL | 34.04 | −118.27 | Los Angeles | UTA | 40.77 | −111.90 | Denver |
| MEM | 35.14 | −90.05 | Chicago | WAS | 38.90 | −77.02 | New York |

Toronto played its 2020-21 home games in Tampa: 27.94, −82.45, New York time. Moves within a metropolitan area (Clippers, Warriors) are ignored.

## The ensemble with M5

The present ensemble of season *k* is **G_k** of Stage 10: fusion and calibration on season *k − 1*, frozen hyperparameters, everything refit on earlier dates ([recalibration protocol](RECALIBRATION_PROTOCOL.md)).

The ensemble with M5a (or M5b) is built with the same steps on the same games and dates, with M5 as a fifth member:

1. the same fusion samples of season *k − 1* (first two thirds of its dates), with M1–M4 from the same fold fits, and M5 forecasts of season *k − 1* whose parameters come from seasons before *k − 1*;
2. the same choice between equal, shared and separate weights, and the same non-negative weights that sum to 1;
3. the same calibration block (last third), and the same selection of the probability method;
4. forecasts of season *k*, with M5 parameters from seasons before *k*.

M5 is needed for 2020-21 to 2025-26. For 2020-21 its parameters rest on two seasons.

### Gate

- The present ensemble is rebuilt from the closed seasons only. Leaving out the rows of 2026-27 changes the input key of the Stage 10 cache, so the season-ahead forecasts are recomputed.
- **R0.** For every *k* from 2022 to 2026, the four-member path of this study's code reproduces the G_k stored by Stage 10: points of M1–M4 and of the ensemble, fusion weights, strategy, calibration method and parameters, within 1e-9.
- **R1.** `recalibration_forecasts.gate_r1` passes for G_2026.
- If a gate fails, the study stops and Task 3 begins.

## Comparison and rule

**Games:** every game of 2021-22 to 2024-25 with a complete G_k forecast.

**Primary metrics,** per game: log loss of the issued home-win probability (clipped to [1e-6, 1 − 1e-6]) and absolute error of the total. The comparison is the ensemble with M5 minus the present ensemble.

- Paired bootstrap of non-overlapping 14-day blocks, 2,000 resamples, seed 2027, 95% interval and two-sided p.
- Holm over four comparisons: M5a and M5b × log loss and total MAE.

**A variant is worth pursuing** if, on pooled development, either

- its log loss is at least 0.002 lower with Holm p < 0.05, and its total MAE is at most 0.10 points higher; or
- its total MAE is at least 0.05 points lower with Holm p < 0.05, and its log loss is at most 0.005 higher.

If both variants pass, M5a is preferred as the simpler one. If none passes, the recommendation is to stop.

**Suspicion check.** A gain above 0.010 in log loss or 0.30 points in total MAE is investigated as a possible leak before anything is reported.

## Secondary (descriptive)

- **M5 alone** against Elo, v3 and M1–M4 on the same games: log loss, Brier score, margin MAE, total MAE. M1–M5 get their probability from their own calibration on the block of season *k − 1*, as in production. M5 is also shown with the probability of its own normal distribution, Φ(margin / its standard deviation). v3 is out of sample only from 2022-23 and is compared there.
- Margin MAE, Brier score and calibration (ten bins, ECE) of the three ensembles.
- The weight the fusion gives M5, per season, and the strategy chosen.
- Correlation of the margin errors and of the total errors of M5 with those of M1–M4.
- Games in which at least one team has played fewer than 15 games of the season, against the rest.
- **Market line** (dataset A, unknown timing, cohort of Stage 10 A2): MAE of margin and total against the line's, and the encompassing slope of (actual − line) on (forecast − line).
- **M5's own uncertainty:** coverage of its 80% interval, and mean and standard deviation of its standardised errors, for margin and total, by season phase. The phase follows the smaller number of games played by the two teams: 0–14, 15–26, 27–53, 54 or more.
- The same primary table per season and for 2025-26.
- The fitted parameters and schedule coefficients per season.

## Tests

Synthetic data only: a game's own score and later games never change its forecast; games of one date do not see each other; parameters and coefficients of season *s* ignore season *s* and later; the filter equals a direct Gaussian computation; simulated parameters and effects are recovered; schedule facts on hand-made calendars; the general fusion equals production for four members; the rule at its limits.

## Clarifications of 2026-12-24, after the first run and the review

These lines only describe what the code already did. They change no definition, number or decision.

- At a neutral site the time-zone fact is 0, like the travel, for the same reason: the venue is not named.
- R1 is applied to the stored G_2026. R0 shows that the rebuilt ensemble equals it.
- The suspicion limits apply to the pooled primary table. Single seasons and subgroups that pass them are named in the report.
- The cached forecasts of M1–M4 are keyed by the feature values and box-score labels themselves, not only by the code and the games.

## Review and outputs

- An independent reviewer without prior context checks leakage first, then the definitions, the gate, the rule and Holm. Confirmed findings are fixed and the study is rerun into a new directory; earlier runs are kept.
- Outputs: new directories under `reports_local/stage11/`. Reports: `reports_local/STAGE11_TEAM_STRENGTH_REPORT_EN.md` and `_PL.md`.

## Decision of the maintainer, 2026-12-24, after the results

**The work continues to Part B with M5b.**

**This departs from the rule above.** Both variants passed, and in that case the rule prefers M5a as the simpler one. Taking M5b is a deliberate change by the maintainer, made after the results were seen. It is not a pre-registered outcome. The reasons:

- The gain on the total is practically equal: −0.12 points of MAE with M5a and −0.11 with M5b.
- M5b lowers the log loss of the win probability in all four development seasons (pooled −0.0027, Holm p ≤ 0.002). M5a does not (pooled −0.0010, Holm p 0.195).
- The fitted effects of rest and altitude are plausible.
- The choice was made before any 2026-27 game was scored with M5a or M5b.

What limits it:

- The reused holdout 2025-26 shows no difference between the two: log loss −0.0087 with M5a and −0.0086 with M5b, total MAE −0.14 and −0.15 points.
- The advantage of M5b over M5a therefore rests on the same development seasons that suggested the choice.
- The [ensemble activation gate](ENSEMBLE_GATE_PROTOCOL.md) judges the Candidate on new games. It shows whether the Candidate is not clearly worse than the Active ensemble; it does not prove that M5b is better.

## Part B: M5b in the ensemble (v5.1.0)

M5b is built into training and the Daily Update as this protocol defines it, with no new features and no tuning. [M5b in the ensemble](METHODOLOGY.md#m5b-in-the-ensemble)

- **Parameters.** The fits for 2024-25 and 2025-26 repeat the study's fits exactly. The production fit is the same procedure on 2018-19 to 2025-26. `python -m nba_win_estimator.strength_member --data-dir <copy of data> --output <new file>` repeats all three and writes the checksums of the finished games beside it.
- **Finished games.** Training with M5b compares the finished seasons with those of the fit: up to 5 corrected games give a note, more or a missing or added game stop it. A new fit would be a new methodology decision.
- **Proof.** Asked date by date, the production model gives the study's forecast for all 1,230 games of 2025-26, and the production training gives the study's five-member ensemble of that season: points, win probabilities, fusion weights and calibration residuals. Every difference is 0.
- **No 2026-27 game** was scored with M5b while it was built. The first ones enter at the training of the Candidate, which fits the fusion weights and the calibration of all members on the latest games before its cutoff. The gate counts only games journaled after the registration.

## Reproduce

```powershell
python -m nba_win_estimator.team_strength_study --data-dir <copy of data> --stage10-cache <folder with G_k files> --cache <directory> --output <new directory>
```
