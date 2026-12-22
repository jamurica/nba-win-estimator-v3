# Recalibration protocol (Stage 10, Part A)

Stage 10 Part A is offline research. It asks five questions:

- whether the ensemble's win probability can be calibrated better;
- whether total lines can be priced better;
- what that means for the tiers;
- how a newly trained ensemble should be gated;
- which drift alarms would work.

The study reads local data from a copy of `data/` and a copy of the forecast journal. It writes only to a new output directory outside the data directory. It changes no forecast, journal entry, registry entry, setting, workbook or app page.

The questions, variants, cohorts, metrics and decision rules below were fixed before any result was seen. No variant is added after results are seen. Any further analysis belongs to a later phase.

**2025-26 has been examined twice already**: by the market benchmark (Stage 2) and the Champion analysis (Stage 3). In every table it is called the **reused holdout**. Development and selection use only the seasons 2020-21 to 2024-25.

This study does not revisit the Stage 3 decision between v3 and v4 as Champion. A recalibrated v4 may be proposed as Champion again only on new prospective games.

## Questions

- **A1.** P(home win) of the ensemble is over-confident at the extremes. Does this come from the short calibration block, about two months? Compare the issued mapping with three simple alternatives.
- **A2.** The no-push P(over) of total lines scored worse than a coin flip. Compare the current robust rule with three alternatives, among them a prior centred at 0 and shrinkage of the forecast towards the line.
- **A3.** Under the A2 choice, how many lines would be tier A or B, and with what hit rate? Set out the options for the tiers.
- **A4.** Propose a gate for a newly trained ensemble.
- **A5.** Propose drift alarms for the rolling error and bias, and report how often each would have fired falsely in past seasons.

## Facts behind A1

These are stored parameters, not outcomes:

- The fixed-protocol artifact `v40-ensemble-20250413-462ab9a096eaaffe` issues `sigmoid(a + b · logit Φ((m + b_cal) / σ))`.
  - b = 1.588 and a = −0.086, with b_cal = −0.314 and σ = 14.303.
  - These were fitted on 421 games from 2025-02-13 to 2025-04-13.
  - A slope above 1 moves every probability away from 0.5.
- The live periodic artifact `v40-ensemble-20261214-bc9417aa897115b5` uses the **normal** method: Φ((m − 0.414) / 14.136), fitted on 291 games from the start of 2026-27. Its margin fusion is "separate": 0.56 M1 and 0.44 M3.
- The method (normal, empirical or sigmoid) is selected on the last third of the calibration block, about 140 games (`v40_experiment._calibrate`).

## Forecasts: season-ahead emulation of the fixed protocol

Season *k* is the season ending in year *k*. For each *k* from 2021 to 2026, the study reruns the fixed protocol as it would have run before season *k*. The result is the forecast set **G_k**:

1. The fusion and calibration season is *k − 1*. Its eligible NBA dates are split as `_protocol` splits them: the first two thirds for the fusion weights, and the last third as the **calibration block**.
2. The hyperparameters are frozen at the fixed artifact's values: M1 10, M2 160, M3 100, M4 depth 2. Everything else is refit on earlier dates only:
   - the fusion samples (`_fusion_samples`, three folds);
   - the fusion strategy and weights (`_choose_fusion`);
   - M1–M4 on every date before the block (`_train_rows`, `_fit_models`, expanding window);
   - the calibrations on the block (`_calibrate_all`, with production's method selection).
3. The fitted models, fusion and calibration forecast every eligible game of season *k* with a complete ensemble forecast.

Rows and replays:

- Eligible games are regular-season games at a home venue.
- Feature rows are built on the team box-score snapshots recorded in `462ab…` (`market_history_forecasts.recorded_rows`), which cover 2018-19 to 2025-26.
- v3 comes from the frozen fit and is out of sample from 2022-23. It is used only for the five-model range of the tiers.

**Minimums are not relaxed.** A season may fail any existing minimum of the protocol:

- 40 games per model fit;
- 40 games with possession targets for M3;
- 20 fixtures per fusion fold;
- 45 NBA dates for fusion and calibration;
- 60 calibration games, with 20 in each part.

If a season fails one of them, it is dropped and the emulation starts one season later. The report states what the loss costs: the seasons and games that are no longer scored or no longer available for pooled fits. Every question then starts one season later, keeping the same rule: a pooled fit needs at least one earlier season, and a prior needs at least two.

**Limitation.** The four frozen hyperparameters were chosen on the 2022-23 and 2023-24 folds. For *k* ≤ 2024 that is a mild look-ahead in settings, never in fitted parameters.

**Auxiliary set F_k**, used only for the A4 sizing, is the `bias_drift` recipe:

- M2 and M3, with the frozen shared weights of `462ab…`;
- trained on every date before season *k*;
- built on the same recorded rows.

Its total medians must match `season_bias.json` within 0.01 points.

**Resuming.** Each season's G_k and F_k are saved as soon as they are done. They are keyed by a hash of the code that produces them and a hash of the inputs (feature rows, possession labels, frozen settings). An interrupted run reuses the finished seasons with matching keys and refits nothing else.

### Reproduction gates

If any gate fails, the study stops and reports.

- **R1.** G_2026 reproduces `462ab…` within 1e-9:
  - the fusion strategy and weights;
  - the ensemble calibration: method, `margin_bias`, `margin_sigma`, sigmoid, and the margin and total residuals;
  - the 2025-26 ensemble margins, totals and probabilities of the benchmark export `benchmark-20261221T203343Z/games.csv`.
- **R2.** T0 on 2025-26 reproduces that export's robust rows at 1.91 in `backtest_lines.csv`: p_over, p_under, side, ev_robust and tier, for all 1,222 lines.
- **R3.** The v3 and Elo replays pass the benchmark's gates (`v3_gate`, `elo_gate`).
- **D2.** The F_k total medians match `season_bias.json` within 0.01 points.

## Shared statistics

**Cohorts.** A1 uses eligible games with a complete G_k forecast. A2 and A3 also need:

- a dataset A line of unknown timing;
- agreeing scores;
- a total line in the v4.1 range.

These are the C3 rules of the market benchmark. On the reused holdout, the cohort is exactly C4: 1,222 games.

**Paired intervals.**

- The paired statistic is the mean per-game difference, variant minus reference.
- Its interval is the 95% percentile interval from resampling non-overlapping 14-day calendar blocks with replacement, 2,000 times with seed 2027, with at least 8 blocks (`market_history_metrics.probability_difference`, `block_bootstrap`).
- The two-sided p-value is 2 × the smaller share of resampled means on either side of 0, floored at 1/2,000 (`two_sided_p`).

**Multiple comparisons.** Holm is applied within each question's three primary comparisons (`holm`). Every other row is descriptive.

**Scoring.** Probabilities are clipped to [1e-6, 1 − 1e-6]. Reliability uses 10 equal-width bins, with ECE (`probability_summary`).

**2026-27.** Rows from the journal copy are descriptive only, because the protocol differs (periodic) and there are few games. For each game they use the newest fresh forecast issued before tipoff, as in Stage 3. Intervals resample whole NBA dates when there are at least 20, and are otherwise omitted.

## A1. Win probability

Variants, where *m* is the ensemble margin of G_k:

| Name | Mapping | Fitted on |
|---|---|---|
| P0 Issued | the production `_calibrate` result: sigmoid, normal or empirical, as selected | block of *k − 1* |
| P1 Block normal | Φ((m + b_cal) / σ_cal), the issued method without a sigmoid | block of *k − 1* |
| P2 Pooled sigmoid | sigmoid(a + b · logit Φ((m + b_cal) / σ_cal)). Only *a* and *b* are refit, with `SigmoidCalibration.fit` | every game of G_j, 2021 ≤ j < k, each with its own season's b_cal and σ_cal |
| P3 Pooled normal (wider scale) | Φ((m + b̄) / σ̄), where b̄ and σ̄ are the mean and population SD of the margin residuals | every game of G_j, 2021 ≤ j < k |

Seasons:

- Development scoring uses *k* = 2022–2025. Season 2021 supplies pooled fitting data only.
- On the reused holdout:
  - P0 is the stored probability of `462ab…`;
  - P1 uses that artifact's block;
  - P2 and P3 are fit on G_2021–G_2025.

**Metrics.** Each is given per development season and pooled:

- log loss (primary);
- Brier;
- ECE;
- mean P against the home win rate;
- the 10-bin reliability, with the 0.0–0.1 and 0.9–1.0 bins shown explicitly.

**Decision rule** (development only). Switch from P0 to Pi only if, on the pooled development seasons:

- the log-loss difference is below −0.002;
- the Brier difference is at most +0.0005;
- the Holm-adjusted p is below 0.05, with a negative difference.

If several variants qualify, take the lowest log loss. Within 0.0005 of it, prefer P1, then P3, then P2. Otherwise keep P0. The reused holdout and 2026-27 confirm only; they never change the choice.

**Reading of "short block"**, fixed now:

- P1 − P0 isolates the sigmoid fitted on the block.
- P3 − P1 isolates the block's scale against the pooled scale.
- P2 − P0 isolates the sample size of the sigmoid fit.

The short block is implicated if P2 or P3 beats P0 under the rule and the gap in the extreme bins narrows.

### The live ensemble

The emulation is of the fixed protocol. The live ensemble `bc9417…` uses the normal method, not the sigmoid suspected of causing the over-confidence. The report therefore states, for each finding, whether it applies to `bc9417…`, to the fixed artifacts, or only to future trainings.

For every `bc9417…` forecast in the journal copy (the newest forecast per fixture), the report gives each variant's change against the stored P(home win):

- the mean and maximum absolute change;
- the share of games above 0.9 or below 0.1, under the issued and each variant mapping.

These variants use:

- P1: the artifact's own block parameters, which equal its issued method;
- P2: the pooled (a, b) applied to the artifact's own b_cal and σ_cal;
- P3: the pooled b̄ and σ̄.

The comparison is descriptive and never affects the choice. The report also states:

- what an approved change would mean for the live artifact, such as a stored mapping applied to its margins;
- what it would mean only for future trainings, such as a change to the calibration step of the protocol.

## A2. Total lines

*F* is the ensemble total and *L* the line. *r0* denotes residuals centred on their median, and *r_blk* the total residuals of the block of *k − 1*.

| Name | Rule |
|---|---|
| T0 Robust bias v1 | Production: the prior from the `season_bias.json` rows before *k* (μ0, τ, SE(μ0)); b_cur over 30 NBA dates with at least 30 games (`RollingBias`); the posterior; the 21-point mixture with r0 from r_blk (`robust_price`) |
| T1 Zero-centred prior | T0 with μ0 = 0 and the same prior variance v0 = τ² + SE(μ0)² |
| T2 Shrink to line | `empirical_line_probabilities(r0_blk, L + w · (F − L), L)`, with no bias term. *w* is chosen on the grid 0.00, 0.01, …, 1.00 to maximize the no-push log likelihood on earlier seasons; ties take the smaller *w* |
| T3 Pooled shape | T1 with r0 from every total residual of G_j, 2021 ≤ j < k, centred on its median |

Seasons:

- Development scoring uses *k* = 2023–2025, because a prior needs at least two earlier seasons.
- T2's w_k is fit on 2021 to *k − 1*.
- The final *w* is fit on 2021–2025 and applied to the reused holdout.

**Reporting *w*.** The report gives:

- the constrained value;
- the unconstrained optimum on the grid −1.00 to 2.00;
- its block-bootstrap 95% interval, with the grid refit on each resample.

When the interval contains 0, it says: "w ≈ 0: the model adds nothing to the line."

**Metrics.**

- The primary metric is the log loss of the no-push P(over), `p_over / (p_over + p_under)`, on non-push settled lines.
- Also reported: Brier, mean P(over) against the over rate, and the 10-bin reliability.
- Baselines are ln 2 and 0.25.

**Decision rule.** The same as A1, applied to Ti − T0. Ties are taken in the order T1, T2, T3.

## A3. Tiers

**Assignment.** Tiers come from `v41_market.assign_tier` with the default thresholds: A needs EV ≥ 5% and a range ≤ 15 points; B needs EV ≥ 2%.

- EV robust is used for T0, T1 and T3. T2 has no interval, so it uses EV.
- The range is the five-model range: v3 and M1–M4 of G_k.

**Prices.**

- Production's default price is 1.85.
- The market benchmark's primary assumed price was 1.91.
- Both are reported.

**Rows.** For development (pooled and per season) and the reused holdout:

- lines per tier and W-L-P;
- the hit rate with a Wilson 95% interval, against break-even 1/odds (52.36% at 1.91, 54.05% at 1.85);
- ROI, shown but never used to choose anything.

A stricter example is shown as counts only: the credible level at 95%, an existing setting.

**Options for the maintainer.** Keep the tiers, make them stricter, rename them to a neutral label, or remove them until CLV shows an edge. No threshold is tuned on ROI.

**Recommendation logic, fixed now.**

- Recommend "keep" only if the development A+B Wilson lower bound exceeds break-even.
- Otherwise the default recommendation is a **neutral label while CLV evidence accumulates, not removal**. Any deviation must be explained.

**CLV.** The pre-registered CLV reading uses the A+B lines as recorded. For each A2 variant, the report gives:

- the number of A+B lines per season, at production's 1.85 and at 1.91;
- how a change of pricing would change that reading.

It proposes how to keep the CLV test on one fixed method if pricing changes, for example by storing the T0 tier as a shadow and reading CLV on it.

## A4. Ensemble gate (design)

The proposal follows the full-game gate (common prospective games, the Elo check) and the Q1 gate (non-inferiority, block intervals). It covers:

- a shadow period, in which a new ensemble is journaled but does not price lines, base B0 or appear as the main ensemble until it passes;
- common fresh settled games after the candidate's cutoff;
- a minimum number of games and blocks that can be reached before the next retrain, about 400 games later;
- non-inferiority margins on total MAE and log loss;
- what happens to the Q1 B0 refit;
- rollback.

Computed:

1. Sizing: the interval half-width against the number of games, from paired G_k − F_k differences in development seasons.
2. The current journal status of `bc9417…` against its predecessor on common games from 2026-12-15.

## A5. Drift alarms

Thresholds are fixed at the 99% level (z = 2.576) and are not tuned on false alarms. They are evaluated on every NBA date of G_2022–G_2026 and of the 2026-27 journal.

| Alarm | Metric and window | Fires when |
|---|---|---|
| Total bias | b_cur over 30 NBA dates, at least 30 games, SE_cur as in production | \|b_cur − μ0\| > 2.576 · √(v0 + SE_cur²), using the prior in force (T0, or the A2 choice) |
| Total error | total MAE of the last 100 settled games | MAE₁₀₀ > R + 2.576 · sd(\|e\|) / √100, where R and sd come from every game of G_j, 2021 ≤ j < k |
| Win probability | log loss of the last 100 settled games, for P0 and for the A1 choice if different | LL₁₀₀ > R_LL + 2.576 · sd(ll) / √100, with the same expanding reference |

Each season reports:

- the dates evaluated and the dates firing, with their share;
- the episodes, that is, runs of consecutive firing dates;
- the first firing date.

No model fault is known in these seasons, so every firing counts as a false alarm.

## Review and outputs

An independent reviewer with no prior context checks:

- leakage;
- that selection used only development seasons;
- the interval and p-value definitions, and Holm;
- the reproduction gates.

Findings and their disposition are reported. Fixes are rerun into a new output directory, and the first run is kept.

## Reproduce

```powershell
.\.venv\Scripts\python.exe -m nba_win_estimator.recalibration_study --data-dir <copy of data> --output <new directory> [--cache <directory>]
```

The output directory must not exist and must lie outside the data directory.
