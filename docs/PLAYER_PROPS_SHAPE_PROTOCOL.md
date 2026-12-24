# Player props: the shape of P(over) (Stage 8b, Part A2)

This is a pre-registered research design, committed before any result is computed. It asks one question: **can the forecast distribution of V3 be corrected so that P(over) for points and PRA is honest?**

- It is research only and changes no operational code. It extends [the Part A protocol](PLAYER_PROPS_PROTOCOL.md); every definition not repeated here is the one written there.
- No correction, threshold, line or season is added or changed after results are seen.
- Where the task left a choice open, this document takes the simplest defensible option and says why ("Choice:").
- All lines are synthetic. There are no market prop lines in this project, and nothing here can show a betting edge.

**What was seen before this commit.** Everything in the Part A report: the P(over) gap of about 3 points for points and PRA in 2022-23 to 2025-26, the pooled PIT histograms, and the reviewer's rerun with coach's decisions counted as playing. Also the wording and the number of the absence reasons in the player boxes of 2018-19 to 2024-25. No game, box or result of 2026-27 was read.

## The model

V3 of Part A, with its features, its frozen settings (`develop-20261224T110517Z/freeze.json`) and its mean forecast. Nothing is tuned again.

- **V3 Basic** is unchanged.
- **V3 Known absences** is refitted once with a new definition of an absent teammate.
- **Present V3** means the V3 mean with the negative binomial distribution of Part A, whose a and b are fitted for season *k* on the chronological forecasts of 2020-21 to *k − 1*.

### Absence, new definition

A rotation teammate q (Part A definition, e ≥ 15) without positive minutes for T in the target game is

- **absent** when the box of T has no row for him, or his row gives a reason other than a coach's decision;
- **available** when his row says "coach's decision" or gives no reason.

Available teammates count as playing tonight (a_q = 1). The share f_q of the reference games in which he appeared keeps its Part A definition.

- Choice: every stated reason except a coach's decision counts, not only a list of injury words. Illness, rest, suspension, protocols, personal reasons and "not with team" are all things an injury report says. A missing reason is not treated as one.
- The rows do not change: they are still the players who appeared.

The change is reported as CRPS of V3 Known under the new and the old definition, per target, on development. It decides nothing.

## Seasons

| Seasons | Use |
|---|---|
| 2020-21 and 2021-22 | V3 forecasts that only feed the first fits |
| 2022-23 to 2024-25 | development, pooled for the decision |
| 2025-26 | reused holdout: scored once in Part A, reported here, never used to choose |
| 2026-27 up to the end of the data copy | clean test, scored once after the freeze and the review |

- For a scored season *k*, V3 is fitted on 2019-20 to *k − 1*. The negative binomial and both corrections are fitted on the V3 forecasts of 2020-21 to *k − 1*. Each of those forecasts was itself made for a season its model had not seen.
- For 2026-27 this includes the forecasts of 2025-26. That is fitting in date order, not choosing: the corrections, the rule and the decision are fixed before.
- **2026-27 games** come from the verified result catalogue of the copy, read offline. The season stops before the first date with an unfinished game, and at the first gap between the stored result windows. Games without a valid player box give no rows, as in Part A.

## Step 1: the cause

Computed on development for present V3, for all five targets and both information sets, on the lines defined below. The **gap** is the actual over rate minus the mean P(over).

1. **The code.** Outcomes are drawn once from the present V3 distribution itself (seed 2027). The gap must be close to 0; otherwise the evaluation is wrong and the study stops.
2. **The mean.** Mean of y − μ, overall and by fifths of μ.
3. **The spread.** Mean of z², with z = (y − μ)/σ and σ² = μ + aμ^b.
4. **The skew.** Mean of z³ of the actual outcomes next to the value the negative binomial implies.
5. **Early exits.** An early exit is a game with fewer than half of the player's expected minutes e. The table gives their share and an "in-sample" comparison: μ is multiplied by Σy/Σμ, a and b are refitted, and the gap is measured, once on all development rows and once without the early exits.
6. The gap by line distance, by expected-minutes group and by season.

**Pre-stated reading.** Early exits are the main cause if leaving them out removes more than half of the in-sample gap. The skew is the cause if the gap stays and the actual mean of z³ is below the implied one. Otherwise the cause is reported as not identified. Step 1 does not change the corrections.

## Step 2: two corrections

Both keep the V3 mean forecast μ as their input. Both are fitted per target, information set and scored season, on the same earlier forecasts as a and b, and use the a and b of that season.

**S1, recalibration of the distribution.** F₁(x) = G(F(x)), where F is the present V3 distribution function.

- G is the monotone cubic interpolation (PCHIP) through (0, 0), nine points and (1, 1). The nine points are the mean non-randomised PIT distribution function of the earlier forecasts at 0.1, 0.2, …, 0.9.
- Choice: the ten bins of the Part A PIT table. They need no tuning, and the interpolation keeps G smooth and rising.

**S2, empirical residual shape.** F₂(x) = H((x + 0.5 − μ)/σ(μ)), with σ(μ)² = μ + aμ^b.

- H is the empirical distribution function of the earlier standardised residuals. Each count y is spread evenly over (y − 0.5, y + 0.5) before it is standardised, so H is continuous. It is stored on a grid from −10 to 20 in steps of 0.01.
- The mass below 0 goes to 0. The mass above the last value goes to the last value.
- Choice: the spread that present V3 already gives at that expected value. It is the "scale by the expected value" without a new parameter.

Both results are distribution functions that never fall and end at 1, so P(over) falls as the line rises. The mean of a corrected distribution can differ from μ; it is reported.

**S1 is the simpler correction**: nine numbers against a whole curve. This settles ties in the rule.

**Rebounds, assists and threes are not corrected.** Their present V3 calibration is reported on the same kind of lines.

## Lines

For each corrected model, m is the median of **its own** distribution (the smallest value with F ≥ 0.5). The lines are m − 3.5, m − 1.5, m − 0.5, m + 0.5, m + 1.5 and m + 3.5, positive lines only. S1 and present V3 are compared on the lines of S1, S2 and present V3 on the lines of S2. Present V3 alone uses its own median.

## Rule

**Primary metric:** log loss of P(over), clipped at 10⁻⁶, averaged over the lines of a player-game and then over player-games. The comparison is correction minus present V3 on the same rows and lines.

- Paired bootstrap of non-overlapping 14-day calendar blocks, 2,000 resamples, seed 2027, two-sided p.
- Holm over 8 comparisons: S1 and S2 × points and PRA × Basic and Known absences. Choice: both information sets, because a product would use Basic whenever no absences are entered.

A correction is **accepted for a target in an information set** if, on pooled development, all of these hold:

1. its log loss is lower and the Holm p is below 0.05;
2. the absolute average gap over all lines is at most 1.0 percentage point;
3. no expected-minutes group (20–24, 24–28, 28–32, 32 or more) has an absolute gap above 2.0 points;
4. its CRPS is at most 0.1% higher than that of present V3.

If both corrections are accepted, S1 is taken. If none is accepted, P(over) for that target must not be shown in that information set.

Gaps use the same weights as the log loss: lines are averaged within a player-game first.

## Reported, without a role in the rule

- Per season; by line distance; by expected-minutes group, with a reliability table for 32 or more expected minutes.
- Brier score and calibration error in ten bins, PIT histogram, coverage of the 80% interval, MAE of the median, mean of the corrected distribution minus actual.
- The same tables for 2025-26 (reused holdout) and 2026-27 (clean test).

**Clean test, pre-stated reading.** About two months hold fewer than the 8 blocks the project needs for an interval, so none is given. The clean test **confirms** an accepted correction when, on 2026-27, its log loss is lower than that of present V3 and its absolute average gap is smaller. With one season's start, a gap of a point or two can still be chance; the report gives a standard error from date clusters as orientation.

## Order of work

1. `develop` loads no game after 2024-25. It first repeats Part A with the old definition and must reproduce its stored score hash bit for bit. Then it runs steps 1 and 2, applies the rule and writes a freeze file with the hashes of the code and of the development scores.
2. Independent review; confirmed findings are fixed and `develop` is rerun into a new directory.
3. `clean` refuses to run when the code differs from the freeze or when a scoring was completed before. It reproduces the development scores and then scores 2025-26 and 2026-27 once. `clean --check-only` shows how complete the seasons are and scores nothing.

## Tests

Synthetic data only: the new absence definition changes only the Known-absences features; target-game minutes and statistics never enter; date order; the corrections use earlier seasons only; the corrected distributions are proper and P(over) falls with the line; a calibrated forecast stays unchanged; a known distortion is repaired; the rule at its limits; the guard of the clean test.

## Decision of the maintainer, 2026-12-24, after the results

- **P(over) for points and PRA is stopped.** S1 passed the rule on development, but the clean test on 2026-27 did not confirm it: its log loss was higher than that of present V3 and its gap larger, for both targets and in both information sets. Neither the present nor the corrected P(over) is shown.
- **There is no app page for player props.**
- **The new definition of a known absence stays.** A coach's decision, or no reason, counts as available. It costs 0.10–0.15% CRPS and is closer to what is known before a game.
- The 2026-27 games up to 2026-12-21 are used and are no longer a clean test for these targets.

## Reproduce

```powershell
python -m nba_win_estimator.player_props_shape develop --data-dir <copy of data> --cache <directory> --part-a <Part A freeze.json> --output <new directory>
python -m nba_win_estimator.player_props_shape clean --data-dir <copy of data> --cache <directory> --part-a <Part A freeze.json> --freeze <develop output>/freeze.json --output <new directory>
```
