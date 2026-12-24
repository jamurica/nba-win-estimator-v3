# Player props protocol (Stage 8b, Part A)

This is a pre-registered research design, committed before any result is computed. It asks one question: **can player points, rebounds and assists be forecast better than by a simple weighted average of the player's earlier games?**

- Part A is research only and changes no operational code.
- Part B, which would build anything, needs the maintainer's approval of the report.
- No variant, threshold, grid value or season is added or changed after results are seen.
- Where the task left a choice open, this document takes the simplest defensible option and says why ("Choice:").
- There are no historical prop lines in this project. Nothing here can show a betting edge, and no result is described as one.

**What was seen before this commit.** The schema of the player-box snapshots, the completeness of the statistics on rows with minutes, the position labels, duplicate player-dates, and the number of games and valid team boxes per season for 2018-19 to 2024-25. No forecast, error or outcome summary was computed.

## Targets

| Target | Role |
|---|---|
| Points (PTS), rebounds (REB), assists (AST) | primary |
| Three-pointers made (3PM), points + rebounds + assists (PRA) | secondary, descriptive |

PRA is modelled directly as its own count, not as a sum of three forecasts. Choice: a sum would need the dependence between the three.

Overtime counts, as it does for a prop.

## Population

A **player-game** is in the population when all of these hold:

1. The game is a regular-season game, not at a neutral site, with a valid box for the player's team.
2. The player appeared in it (positive minutes).
3. Before the game he had at least 10 earlier appearances in the data.
4. His **expected minutes** e are at least 20.

**Expected minutes e** are the mean minutes of the player's last 10 appearances before the game date (all of them when he has fewer than 10), for any team. This one definition serves eligibility, the teammate threshold and the diagnostic groups. It does not depend on any model or tuning. Choice: a plain 10-game mean, equal to the minimum history.

**Conditional forecasts.** Condition 2 uses the target game, on purpose: a prop is normally void when the player does not appear, so every forecast here is conditional on appearing. Conditions 3 and 4 are pregame only. A game that ended early for the player because of an injury stays in, both as a target and as history.

## Seasons

Season *k* ends in year *k*.

| Seasons | Use |
|---|---|
| 2018-19 (2019) | history only |
| 2019-20 to 2021-22 (2020–2022) | tuning |
| 2022-23 to 2024-25 (2023–2025) | development, pooled for the decision |
| 2025-26 (2026) | holdout, scored once after everything is frozen, never used to choose |
| 2026-27 (2027) | not read; reserved for a prospective test |

The season 2025-26 was a reused holdout for team forecasts in earlier stages. It has not been used for these targets.

**Order of work.** The development stage loads no game later than 2024-25. It writes a freeze file with the chosen settings and the hash of the code. The independent review and its fixes come before the freeze is final. The holdout stage then runs once, refuses to run when the code hash differs from the freeze, and refuses to run a second time for the same freeze.

## Inputs

- **Player boxes:** the ESPN snapshots under `data/q1` in the recalibration worktree's private copy, validated by `q1_data.load_player_boxes`. The statistics come from the same rows. History uses every valid box of any stage (regular season, play-in, playoffs, cup final, neutral sites).
- **Game list:** `daily_forecast.load_closed_history`, which covers 2018-19 to 2025-26 and does not read 2026-27.
- Nothing is downloaded. The copy's SHA-256 inventory is compared before and after.

**Date order.** The study walks through NBA dates. For each date it first builds the features of every game on that date, then adds that date's boxes to the history.

## Information sets

- **Basic:** nothing about tonight's absences.
- **Known absences:** in addition, which teammates with expected minutes of at least 15 do not play. This stands for what the maintainer can enter from the injury report.

A **teammate** q of player p for team T on date D is a player other than p whose latest appearance before D was for T, in season *k* or *k − 1*, with e ≥ 15. He is **absent** when he has no positive minutes for T in the target game. This participation flag of rotation teammates is the only target-game value that enters a feature. Target-game minutes and statistics never do. End-of-bench players (e < 15) are not counted, so garbage-time appearances of deep reserves cannot enter.

What this does not capture: a rotation player left out by the coach counts as absent although no injury report would say so, and so does a late scratch. A player who joined T by trade enters the teammate list only after his first appearance for T. Opponents' absences are not used.

## Notation

- Appearances of the player before D are ordered from the latest, j = 0, 1, 2, …
- EW(h) weights are w_j = 2^(−j/h), with half-life h in appearances.
- L is the **longer-term average**: the mean of the last 82 appearances (all when fewer), about one season.
- m is minutes, y the target count, q the pace of the game.

**Pace.** The possessions of a team are FGA + 0.44·FTA − OREB + TOV, summed over its player rows. Game pace q is the mean of both teams' possessions, scaled to 48 minutes. Overtimes are read from the summed player minutes. When only one box is valid, that box is used.

**League averages before D.** λ_S (statistic S per possession) and λ_q (pace) use all valid boxes of season *k* before D plus the averages of season *k − 1* with the weight of 200 team-games. Choice: this keeps opening-week averages stable without looking ahead.

## Models

### Baseline

μ = (N·S + κ·L) / (N + κ), where S is the EW(h) average of y, N = Σ w_j is its effective number of games, and κ is the shrinkage in games.

Tuned per target: h ∈ {2, 4, 8, 15, 30, 60} and κ ∈ {0, 3, 10, 30, 100}.

Two references are also reported, outside the tests:

- **Season average:** the mean over the player's appearances in season *k* before D; L when he has fewer than 5.
- **Last-10 average:** the mean of his last 10 appearances.

### V1: minutes × rate × matchup

μ = M · r · P · O

- **Expected minutes M:** the baseline formula applied to minutes. h and κ come from the same grids and are chosen once for all targets by the mean squared error of minutes.
- **Per-minute rate r:** exposure of an earlier game is x = m · q/λ_q, so the rate refers to a league-average pace, also after a trade. r = (Σ w·y + K·ρ) / (Σ w·x + K) with EW(h_r) weights.
- **Empirical Bayes prior:** ρ is the league rate of the player's position group (guard, forward, centre; from his latest earlier appearance) in season *k − 1*. K is the Bühlmann–Straub credibility constant of that group in season *k − 1*: the within-player variance per minute divided by the between-player variance, over players with at least 250 minutes. Both are fixed before season *k* starts.
- **Pace P:** expected pace of the game over λ_q, where the expected pace is pace(T) + pace(opponent) − λ_q. Each team's pace is its season-to-date mean shrunk to λ_q with G games.
- **Opponent O:** S allowed by the opponent per possession in season *k* before D, over λ_S, shrunk to 1 with G games.

Tuned per target: h_r ∈ {10, 20, 40, 80, 160} and G ∈ {10, 25, 50, 100}, with M already fixed.

### V2: V1 plus redistribution (Known absences only)

For player p, let the reference games be his last appearances for T in season *k* before D, at most 10. For a teammate q, f_q is the share of the reference games in which q appeared, and a_q is 1 when q plays tonight and 0 when he is absent. Everything is measured **against the reference games**, because p's own averages already reflect them. A teammate who returns therefore enters with the opposite sign. With no reference game, all terms are 0.

- Vacated minutes: Δ = Σ e_q (f_q − a_q), and Δ_same is the same sum over teammates in p's position group.
- Vacated production of S above average: V = Σ e_q (r_q − ρ̄)(f_q − a_q) / (240 ρ̄), with r_q the teammate's V1 rate and ρ̄ the league rate over all positions in season *k − 1*.

Minutes: M₂ = M + γ₁Δ + γ₂Δ_same + γ₃Δ(M − 28)/10, limited to 5–44 minutes. The three coefficients are ordinary least squares on m − M, without an intercept.

Mean: μ₂ = M₂ · r · P · O · exp(δV). δ is a one-parameter Poisson fit with the rest as the offset.

Choice: few coefficients and no intercept, so that V2 cannot take credit for any general bias of V1. V2 uses V1's tuned settings and has no grid of its own.

### V3: gradient boosting

One `HistGradientBoostingRegressor` per target with the Poisson loss. The V1 mean is the exposure: the model learns y/μ_V1 with weights μ_V1, which is a Poisson count model with offset log μ_V1. Choice: trees approximate a mean that runs from 2 to 35 points poorly, and the exposure form removes that handicap. The offset is V1 in both information sets, so the two V3 models differ only by the information.

Basic features, all pregame:

- V1 mean, baseline mean, longer-term, season and last-10 average of the target;
- M, e, longer-term average minutes, minutes of the last appearance, standard deviation of minutes over the last 10;
- r, P, O;
- home flag, days since the team's previous game (at most 10), days since the player's last appearance (at most 60);
- team games played in the season, player appearances in the season, earlier appearances for T (at most 82);
- share of starts in the last 10, position group, share of T's last 10 games in which he appeared.

Known absences adds Δ, Δ_same, V, the number of absent teammates with f_q > 0, and the sum of their expected minutes.

Choice: these are the inputs of the baseline, V1 and V2 plus the schedule and role facts known before the game.

Tuned per target and information set: leaves ∈ {4, 8, 16} and iterations ∈ {50, 100, 200, 400}. Fixed: learning rate 0.05, at least 100 rows per leaf, no early stopping, seed 2027.

### Explicit rules for trades and season starts

- **Trade.** The player's history follows him without a reset. Rates are pace-adjusted, so the old team's pace does not carry over. Pace, opponent and teammates are those of the new team. The reference games of V2 are only games for the new team, so its terms are 0 in his first game there.
- **Season start.** The player's averages continue across seasons without a reset. League averages and team factors restart from the prior season's league level as defined above. The V2 terms are 0 in his first game of the season.

Choice: one rule for the baseline and all variants, so no model gains from a special case.

## Count distribution

Every model, including the baseline and the references, gives a negative binomial distribution with its own mean μ and variance μ + a·μ^b, a > 0 and 0 ≤ b ≤ 3. The support is 0–150 for PTS and PRA and 0–60 for REB, AST and 3PM; the mass above the last value is added to it. P(over) for any line follows from the distribution.

a and b are fitted by maximum likelihood per model, target and information set:

- in tuning, on the scored tuning player-games themselves;
- for scored season *k*, on the model's own chronological forecasts for seasons 2021 to *k − 1*.

## Fitting and tuning order

1. Tune M, then the baseline, then V1, on the population of 2020–2022. The criterion is the pooled mean CRPS (mean squared error for minutes). Ties go to the first grid value. An optimum at the edge of a grid is reported and the grid is not extended.
2. Tune V3 with chronological folds: fit on 2020 and score 2021; fit on 2020–2021 and score 2022. The criterion is the pooled mean CRPS.
3. For each season *j* from 2021 on, fit V2 and V3 on the population of 2020 to *j − 1* and forecast *j*. The settings stay as tuned.
4. Fit the dispersion for each scored season as above.

## Evaluation

**Primary metric.** The continuous ranked probability score, CRPS = Σ_x (F(x) − 1{y ≤ x})², averaged over player-games. The comparison is model minus baseline on the same player-games of pooled development.

- 95% percentile interval and two-sided p from the paired bootstrap of non-overlapping 14-day calendar blocks: 2,000 resamples, seed 2027, as in `market_history_metrics`. All player-games of a block move together, so the dependence within a game and a date is respected.
- Holm within each information set, over all variant × primary-target comparisons: V1 and V3 in Basic (6), V2 and V3 in Known absences (6). V1 does not use absences, so it is shown under Known absences without a test.
- Holm over all five targets (10 comparisons per set) is also reported, as a description only.

**Rule, per information set.** A variant is worth pursuing if, on pooled development, for **at least two of the three primary targets**:

- its CRPS is at least 1% lower than the baseline's; and
- the Holm p of that same comparison is below 0.05.

**Pre-stated reading.**

- No variant passes in either set: stop this direction.
- A variant passes in Known absences only: a first version would be useful only with the absences entered before the forecast.
- A variant passes in Basic: a first version is possible without absences.
- Passing means better than a simple average. It says nothing about beating a prop line.

**Suspicion checks.** An improvement of more than 10% on a primary target, or V3 with known absences clearly worse than V3 without them, is investigated as a possible leak or error before anything is reported.

**Secondary (descriptive).**

- MAE of the distribution's median, and bias (mean of actual − μ).
- Coverage of the 80% interval from the 10% to the 90% quantile, next to the coverage the model itself expects, because discrete intervals cover more than 80%.
- PIT histogram in 10 bins, non-randomised form for counts.
- Calibration of P(over) at the lines m − 1.5, m − 0.5, m + 0.5 and m + 1.5 (positive lines only), where m is the median of the **baseline** distribution: Brier score, log loss and expected calibration error over ten bins. **These are synthetic lines, not market lines.**
- All primary comparisons per season.
- V3 with known absences minus V3 without them.

**Diagnostics (descriptive, development pooled).** CRPS of the baseline and the relative change of each variant by:

- expected minutes: 20–24, 24–28, 28–32, 32 or more;
- role: starter when he started at least half of his last 10 appearances, otherwise bench;
- missing teammates: at least one absent teammate with f_q > 0, or none;
- the team's first 15 games of the season, or later;
- the first 15 appearances for a new team, split into in-season trades and offseason moves, or neither.

**Minutes against rate.** For V1, with r* = r·P·O, the error splits exactly into y − M·r* = (m − M)·r* + (y − m·r*). The report gives the mean square of both parts and of their cross term. It also gives the CRPS and MAE of an oracle that knows the actual minutes (mean m·r*, dispersion fitted in the same way). The oracle uses target-game minutes, so it is a diagnostic and never a forecast. The error of M and M₂ against the actual minutes is reported too.

## Tests

Synthetic data only. The tests check:

- target-game minutes and statistics never change a feature, and in Basic neither does the participation of teammates;
- only earlier dates enter, and same-date games do not see each other;
- traded players;
- eligibility from pregame data only;
- tuning uses 2020–2022 only, and every fit uses earlier seasons only;
- distributions sum to 1 and have the intended mean, and the CRPS matches a direct computation;
- the rule, Holm and the freeze guard.

## Review and outputs

- An independent reviewer without prior context checks leakage first, then the definitions, the rule and Holm, **before** the holdout is scored.
- Confirmed findings are fixed and the development stage is rerun into a new directory. Earlier runs are kept.
- Outputs go to new directories under `reports_local/stage8b/`. The reports are `reports_local/STAGE8B_PROPS_REPORT_EN.md` and `_PL.md`.

## Clarifications after the review, before the holdout

Added on 2026-12-24, after the first development run and the independent review, and before 2025-26 was scored. No definition, model, grid, metric or rule changed. The development stage is rerun with the changed code, and 2025-26 is scored only if its scores are bit-identical to the first run.

- **Holdout guard.** The marker of the single scoring is written beside the freeze file and in the cache directory, so a copied or rebuilt freeze cannot score again. If a run stops before it writes its output, no result has been seen, and only the same freeze may start again.
- **Frozen code.** The code hash also covers `market_history_metrics.py` and `q1_data.py`.
- **Loading.** The development stage now opens no file of 2025-26 at all. The first run read that season's game list during validation and discarded it.
- **Absences decided by the coach.** The sentence on garbage time under *Information sets* holds for players with e < 15 only. For rotation teammates, being left out by the coach depends on how the game went: it is more frequent in close games. The Known-absences results therefore contain a small amount of information that no injury report would hold. The report gives its size as a post-hoc sensitivity, which does not enter the rule.

## Decision of the maintainer, 2026-12-24, after the results

Part B is not built, and there is no app page for player props. V3 passed the rule above, but P(over) for points and PRA is not honest enough to show; see the decision in [the shape protocol](PLAYER_PROPS_SHAPE_PROTOCOL.md). Later work uses that protocol's definition of a known absence, not the one above.

## Reproduce

```powershell
python -m nba_win_estimator.player_props_study develop --data-dir <copy of data> --cache <directory> --output <new directory>
python -m nba_win_estimator.player_props_study holdout --data-dir <copy of data> --cache <directory> --freeze <develop output>/freeze.json --output <new directory>
```
