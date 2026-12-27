# Team-lines protocol (Stage 12, Part A)

This is a pre-registered research design, committed before any result is computed. It asks two questions about the full game, on past seasons:

1. **Do the ensemble's home and away points add anything to the bookmaker's implied team lines**, and how would A/B/PASS grades on those lines have done?
2. If one game offers three graded lines (total, home, away), **how do simple ways of choosing bets compare?**

- It is research only. It changes no forecast, artifact, registry entry, setting, workbook or app page, and trains no production model.
- No variant, threshold, strategy or season is added or changed after results are seen. Nothing is chosen or tuned on return.
- Where the task left a choice open, this document takes the simplest defensible option and says why ("Choice:").

> **These are implied lines of unknown timing, not real team lines.** They are computed from one total and one spread of Kaggle dataset A. The bookmaker and the time of those lines are unknown. A bookmaker's own team line and its price can differ. All prices here are assumed.

**What was seen before this commit.** The total and margin results of Stages 2, 4, 10 and 11. In short: the line is closer to the result than the ensemble for both targets; the weight of the ensemble total is about 0.03 with an interval that contains 0; the total's A and B lines won 49.7% on development and 49.3% on 2025-26 at 1.85, below the 54.1% needed. A team's points are half of total plus or minus margin, so these results already make an edge on team lines unlikely. No error, weight, grade or return of a home or away line, and no result of any strategy, was computed.

## Data

- Only the private data copy in the `nba-recalibration` worktree is read. Nothing is downloaded. No 2026-27 result is read.
- **Forecasts:** the season-ahead forecasts G_k of the present ensemble from Stage 10 ([recalibration protocol](RECALIBRATION_PROTOCOL.md)), with the cache and score checks of Stage 4 ([game-uncertainty protocol](GAME_UNCERTAINTY_PROTOCOL.md)): the code hash of the cache equals this worktree's code, G_2026 passes gate R1, and every final score equals the history. If a check fails, the study stops.
- **Errors of the calibration block.** The cache stores the block errors of margin and total as two separately sorted lists, so home and away errors cannot be read from it. The block forecasts are rebuilt with the Stage 11 function `member_forecasts`, and the rebuilt ensemble must equal the stored G_k within 1e-9 (gate R0) for every season.
- **Seasons.** Season *k* ends in year *k*. Development is 2022-23 to 2024-25 (2023–2025), pooled for decisions. 2020-21 and 2021-22 are used only for fitting. 2025-26 (2026) is the reused holdout: reported, never used to choose.
- **Games:** the total-line cohort of Stage 10 (cohort rules C3): regular season, home venue, complete G_k, agreeing scores, a spread, and a total in the v4.1 range. So every game has all three lines.

## Implied team lines

With the total T and the home margin line M of a game:

- home line = (T + M) / 2, away line = (T − M) / 2.
- T and M lie on the half-point grid. If one does not, the study stops.
- **Accuracy** uses the exact value.
- **Everything that needs over, under or push** (the weight, grades, settlement) uses the nearest half point. The exact value is often a quarter point, such as 112.25, which is equally far from two half points. **Tie rule:** take the neighbour that ends in .5, so 112.25 and 112.75 both become 112.5. Choice: the rule depends on the line alone, moves lines up and down about equally often, and most team lines on offer end in .5.
- The number of moved lines and their mean shift are reported, and the A+B result of the lines that were not moved.

## Part 1: team points

Three groups: **home**, **away**, and **team lines** (home and away pooled). Decisions use team lines; home and away alone are descriptive.

**Accuracy.** MAE and mean error (actual minus forecast) of the ensemble and of the exact implied line, on the same games, with the block interval of the MAE difference (`point_comparison`).

**Added information.** The T2 rule of Stage 10 for each side: P(over) from the block errors of that side, centred on their median, around L + w (F − L), with L the graded line and F the ensemble's points.

- For season *k*, w_k maximises the no-push log likelihood on 2020-21 to *k − 1*, on the grid 0.00 to 1.00. Team lines share one w; home and away also get their own.
- The log loss of the no-push P(over) at w_k is compared with ln 2, the log loss of 0.5.
- The interval of w is that of the unconstrained optimum (grid −1.00 to 2.00), with the grid refitted on each block resample. Choice: the constrained grid cannot go below 0, so it could not show that w is not above 0. Reported for pooled development and, as in Stage 10, for all of 2020-21 to 2024-25.

**Decision rule 1. The forecast adds information to the implied team lines only if, for team lines on pooled development,** the 95% interval of the unconstrained w is above 0 **and** the 95% interval of the log-loss difference (P(over) at w_k minus 0.5) is below 0.

The same numbers for the total are computed by the same code. They must equal Stage 10 and are shown next to the team lines.

**Grades.** The production robust-bias method (`robust_price`, credible level 90%) for each side:

- **Shape:** the errors of that side on G_k's own calibration block.
- **Prior:** season medians and standard errors of that side's error in the season-ahead refits F_j of Stage 10, for 2020-21 to *k − 1* only. This is the production recipe of `season_bias.json`, which has no home and away rows for the ensemble. The total rows built the same way must equal that file. Known limit from Stage 10: F_j uses fixed weights of M2 and M3, while the fusion of G_k changes by season.
- **Current bias:** that side's G_k errors on the last 30 NBA dates strictly before the game's date, at least 30 games (`RollingBias`).
- **Thresholds:** A from a robust EV of 5%, B from 2%, no model-range criterion (the Q1 rule, `assign_q1_tier`).
- **Prices:** 1.85, the production default, and 1.91.

Reported per season and pooled for A, B, A+B and PASS: count, won, lost, pushes, win rate with a 95% interval, and return per 100 staked with a 95% interval, next to the total lines of the same games. The total keeps its production grade, with the five-model range.

- **Win rate** = won / (won + lost). **Return per 100 staked** = 100 × profit / number of bets. A push is a bet whose stake comes back. (Stage 10's ROI leaves pushes out of the denominator, so its values differ slightly.)

## Part 2: strategies

**Universe:** the total, home and away lines graded A or B at the price in question, with an equal stake per bet.

| Name | Rule |
|---|---|
| S1 every pick | each line is a separate bet |
| S2 best per game | one bet per game: the highest grade, then the highest robust EV, then total before home before away. The maintainer's chosen main strategy |
| S3 best per night | one bet per NBA date by the same order. Choice: if lines of two games are still equal, the lower game ID |
| S0 control | one random A or B line per game, averaged over 1,000 draws, seed 2027 |

S0 and S2 bet on exactly the same games. S0 shows whether the ranking itself helps.

**Reported** per season and pooled: bets, win rate, return per 100 staked, largest drop from a peak, and the worst month.

- Profit is counted in stakes. The largest drop is measured on the running profit at the end of each NBA date, starting from 0, so the order of games within a night does not matter.
- The worst month is the calendar month with the lowest profit.
- For S0, drop and worst month are computed for each draw and then averaged. An averaged path would look smoother than any real one.

**Decision rule 2 (primary comparison).** S2 minus S0 in return per 100 staked, at 1.85, on pooled development. **The ranking helps only if the 95% interval is above 0.**

**Decision rule 3.** A strategy is profitable only if the 95% interval of its return is above 0.

**Descriptive, with Holm-adjusted p values on pooled development:**

- Comparisons of return: S1 − S0, S3 − S0, S2 − S1 and S3 − S2 at both prices, and S2 − S0 at 1.91 (9 rows).
- **Terciles of robust EV within A+B** (all three markets): win rate and return, and the difference between the highest and the lowest tercile at both prices (4 rows). The two cut points come from pooled development at each price and are also applied to every season.
- These 13 rows form one Holm family. The returns against 0 (four strategies, two prices) form a second one with 8 rows.

## Statistics

- **Bootstrap:** whole 14-day calendar blocks of the cohort, 2,000 resamples, seed 2027 (`block_bootstrap`), 95% percentile intervals, two-sided p. All lines of a game, and all games of a fortnight, stay together. Every strategy uses the same draws. Win rates and returns are ratios of sums, recomputed on each resample. Wilson intervals of the win rate are stored as well, for comparison with Stage 10.
- **How strongly the three results of one game move together:** the correlations of result minus implied line; for pairs of A or B lines of one game, the correlation of their profits and how often both win or both lose; and the number of independent bets that S1 is worth, from the variance with whole games as units and with 14-day blocks as units.
- **Smallest detectable effect:** 2.8 × the bootstrap standard error, which a two-sided 5% test finds with 80% power. For S2 − S0, the return of each strategy, the win rate of A+B, the log-loss difference and w.

**Suspicion check.** A log-loss gain of more than 0.005 on team lines, or any return whose interval is above 0, is investigated as a possible leak before anything is reported.

## Checks

- The total grades of 2025-26 must equal those of Stage 10 (`T0 Robust bias v1`) line by line at both prices: probabilities and robust EV within 1e-9, side, grade, result and profit. If not, the study stops. The development seasons are checked the same way.
- The w of the total and its log loss must equal Stage 10.
- Tests on synthetic data: implied lines and rounding, sign of the margin, no result of the priced date or later enters a grade, no result of season *k* enters w_k or the prior of *k*, the choice of each strategy and its ties, one bet per game and per night, settlement with pushes, drop and worst month, and the decision rules at their limits.

## Review and outputs

- An independent reviewer without prior context checks leakage first, then the implied line, the bootstrap and the decision rules. Confirmed findings are fixed and the study is rerun into a new directory; earlier runs are kept.
- Outputs: new directories under `reports_local/stage12/`. Reports: `reports_local/STAGE12_REPORT_EN.md` and `_PL.md`.

## Corrections after the results (2026-12-24)

Written after the first run and the independent review. The text above is unchanged. No rule, variant, threshold or season changed, and no decision depends on these points.

- **The prior is not strictly "earlier seasons only".** The refits F_j are trained on earlier games, but their two fixed fusion weights (M2 0.07, M3 0.93) were fitted on 2024-25 in the fixed-protocol artifact. So the priors of 2022-23 to 2024-25 contain one number from the priced season or a later one. The Stage 10 grades share this. It does not touch rule 1. With weights of 0/1, 0.5/0.5 and 1/0 instead, rule 2 keeps its answer, and at 1.85 S2 still loses about 8 per 100 staked.
- **The log-loss half of rule 1 carries no evidence of its own when w_k is 0.** P(over) is then exactly 0.5 on half-point lines and differs from it on whole-number lines only through the asymmetry of the errors. The answer rests on the interval of w, and the smallest detectable log loss at such a w does not describe the power to find a useful forecast.
- **Quarter points are not "often" on development.** They are 9% of its team lines, nearly all in 2022-23, and 42% in 2025-26. All but two games of 2023-24 and 2024-25 have a total and a spread that both end in .5, probably because the source of dataset A changed.
- **Suspicion check.** The first run scanned only the returns of the strategies. The code now scans every table with returns, as written above.

## Reproduce

```powershell
python -m nba_win_estimator.team_lines_study --data-dir <copy of data> --stage10-cache <folder with G_k and F_k files> --stage10-run <Stage 10 run directory> --cache <directory> --output <new directory> --workers 6
```
