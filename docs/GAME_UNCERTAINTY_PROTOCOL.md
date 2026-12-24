# Game-uncertainty protocol (Stage 4, Part A)

This is a pre-registered research design, committed before any result is computed. It asks one question: **can we tell before a game that its forecast is less certain than usual, and so give more honest intervals and win probabilities?**

- It is research only. It changes no forecast, artifact, registry entry, setting, workbook or app page, and trains no production model.
- The mean forecast does not change. Neither does the T2 price of a total line.
- No variant, group, input, threshold or season is added or changed after results are seen.
- Where the task left a choice open, this document takes the simplest defensible option and says why ("Choice:").
- Nothing here can show a betting edge.

**What was seen before this commit.** The Stage 3, 8a and 10 reports and the present calibration code. No spread, coverage or CRPS by group was computed.

## Data

- Only the private data copy in the `nba-recalibration` worktree is read. Nothing is downloaded. No 2026-27 file is read.
- **Forecasts:** the season-ahead forecasts G_k of the present ensemble from Stage 10 ([recalibration protocol](RECALIBRATION_PROTOCOL.md)), read from its cache for seasons 2020-21 to 2025-26. The study checks that the code hash of the cache equals this worktree's code, that G_2026 passes gate R1 against the frozen artifact, and that every final score in the cache equals the score history. If a check fails, the study stops.
- Season *k* ends in year *k*. Development is 2022-23 to 2024-25 (2023–2025), pooled for the decision. 2025-26 (2026) is the reused holdout: reported, never used to choose.
- **Games:** every regular-season game at a home venue with a complete G_k.
- **Targets:** total points and home margin, both primary.

## The three distributions

Write ŷ for the ensemble's forecast of the target and y for the result. For season *k*, c_k is the mean error (actual minus forecast) on G_k's own calibration block, the last third of season *k − 1*.

All three distributions have the same mean, ŷ + c_k. Only the spread around it differs.

**U0, the present constant spread.** ŷ plus each of the stored errors of the calibration block (about 400), exactly as the ensemble issues its intervals today. Its 80% and 95% intervals are the stored ones.

**Fit games of U1 and U2.** All games of seasons 2020-21 to *k − 1* with a complete G_j, each with its season-ahead error e = y − (ŷ + c_j). Nothing of season *k* is used.

**U1, conformal intervals by group.** Every game has three yes/no traits:

| Trait | Yes when |
|---|---|
| Early | at least one team has played fewer than 15 games of the season |
| High disagreement | the standard deviation of the four forecasts of M1–M4 for this target is above its median in the fit games |
| Core player missing | at least one core player of either team did not play in his team's previous game of this season (the Stage 8a "Day before" definition: five core players from the boxes before the date; no previous game means nobody is missing) |

- The traits give eight cells. **Merging:** a cell needs 250 fit games. Within each pair of season part and disagreement, if either core cell is smaller, the two are joined. After that, within a season part, if any group is smaller, that whole season part becomes one group. If a season part is still smaller, all games form one group. Choice of 250: the 80% point of so many errors is known to about 2.5 percentage points, inside the tolerance of the rule.
- The distribution of a game is ŷ + c_k ± |e| over the fit games of its group. This is the split-conformal method with the absolute error as the score. The 80% interval uses the ⌈0.8 (n + 1)⌉-th smallest |e| on both sides, and the 95% interval likewise. Choice: symmetric around the unchanged mean, because a signed version would also move the forecast.

**U2, a scale model.** The expected absolute error of a game is m = exp(b₀ + b·x), fitted by gamma regression with a log link and no penalty on |e| of the fit games. The inputs x are:

1. disagreement: the standard deviation of M1–M4 for the target;
2. early: 1 if at least one team has played fewer than 15 games;
3. late: 1 if both teams have played 54 or more games;
4. expected total;
5. absolute expected margin;
6. rest: how many of the two teams also played the day before (0, 1 or 2).

Inputs are standardised on the fit games, and an input outside the range of the fit games is set to the edge of that range. The distribution is ŷ + c_k ± m·|e_j|/m_j over all fit games *j*, and its intervals use the same conformal quantile of |e_j|/m_j, times m.

U1 and U2 are fitted separately for total and margin. There are no other variants.

**Reference R (not a variant).** U1's construction with all fit games in one group. It has the same constant spread for every game but rests on more past errors than U0. It can never be chosen. It shows how much of a gain comes from telling games apart and how much from the larger sample.

## Primary comparison and rule

**Metric:** CRPS of the distribution, for total and margin. U1 and U2 are compared with U0 on the same games.

- Paired bootstrap of non-overlapping 14-day blocks, 2,000 resamples, seed 2027, 95% interval and two-sided p.
- Holm over four comparisons: U1 and U2 × total and margin.
- Relative change = mean CRPS difference divided by U0's mean CRPS.

**A variant is worth pursuing** if, on pooled development:

1. its CRPS is at least 0.5% lower on one target with Holm p < 0.05;
2. its CRPS on the other target is at most 0.1% higher; and
3. its 80% interval covers between 77% and 83% of the games in every pre-registered group, for both targets.

- **Groups for condition 3:** both sides of each trait, that is early and later games, high and low disagreement, and core player missing or not. That gives six groups per target. Choice: the six groups and not the eight cells, because single cells are too small to tell 77% from 80%. High disagreement uses the same boundary as U1.
- If both variants pass, U1 is preferred: it has no regression model.
- **Reading.** If a variant passes but its CRPS on the target that made it pass is not lower than R's with p < 0.05, the report says that the gain comes from the larger sample of past errors and not from telling games apart.
- If no variant passes, the recommendation is to stop.

**Suspicion check.** A gain above 3% is investigated as a possible leak before anything is reported.

## Secondary (descriptive)

- Mean width and interval score of the 80% and 95% intervals, and their coverage, for U0, R, U1 and U2, over all games, per group and per cell.
- **P(home win) from the game's own spread:** the smoothed share of the margin distribution above zero, (count + 0.5) / (n + 1). Log loss, Brier score, ten reliability bins and ECE, against the probability issued by G_k and against U0's own share.
- **Do uncertain games have larger errors?** Games are sorted by the width of their 80% interval into fifths within each season. For each fifth: mean width, mean absolute error and coverage of U0 and of the variant. Also the rank correlation of width and absolute error.
- The groups after merging with their fit sizes and quantiles, and U2's coefficients, per season.
- The primary table per season and for 2025-26, and R against U0.
- **Example for the report.** The development games of 2024-25 at the 10th and the 90th percentile of U2's width for the total, chosen by that rule alone.

**Q1 total (descriptive).** Honest season-ahead B0 forecasts can be rebuilt: B0 is the league Q1 share on earlier dates times G_k's points, and the Q1 labels are in the local data. U0 for season *k* uses the B0 errors on the last third of the dates of season *k − 1*. U1 and U2 are built as above from the B0 errors of seasons 2020-21 to *k − 1*, with the total's disagreement and the expected Q1 total in place of the expected total. For 2020-21 there is no earlier block, so its mean error c is set to 0. They do not enter the rule. If the labels cover less than 95% of the games of a season from 2020-21 on, Q1 is left out and the reason is given.

## Tests

Synthetic data only: no result of season *k* or later changes a distribution of season *k*; the core-player trait sees no box of the target date or later; the CRPS equals a direct computation; conformal quantiles cover as promised; the merging rule on hand-made counts; a known scale model is recovered; the mean is the same in every variant; the rule at its limits.

## Review and outputs

- An independent reviewer without prior context checks leakage first, then the definitions, the rule and Holm. Confirmed findings are fixed and the study is rerun into a new directory; earlier runs are kept.
- Outputs: new directories under `reports_local/stage4/`. Reports: `reports_local/STAGE4_UNCERTAINTY_REPORT_EN.md` and `_PL.md`.

## Decision of the maintainer, 2026-12-24, after the results

**This direction is stopped, as the rule recommends.** No variant passed: the largest CRPS gain was 0.30%, against the required 0.5%, and the constant spread R gained as much. One constant spread for all games stays.

## Reproduce

```powershell
python -m nba_win_estimator.game_uncertainty_study --data-dir <copy of data> --stage10-cache <folder with G_k files> --output <new directory>
```
