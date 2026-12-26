# Starters-versus-bench protocol for first-quarter points (Stage 5, short version)

This is a pre-registered research design, committed before any result is computed. The starting five play most of the first quarter (Q1). It asks one question: **does a team whose starters are much stronger than its bench score or allow more in Q1 than the Q1 forecast expects?**

- It is research only. It changes no forecast, artifact, setting, workbook or app page.
- No variant, threshold or season is added or changed after results are seen.
- Where the task left a choice open, this document takes the simplest defensible option and says why ("Choice:").
- There are no historical Q1 bookmaker lines here. Even a pass would show a better forecast, not a betting edge.

**What was seen before this commit**

- Phase A of the [Q1 research](Q1_PROTOCOL.md): team-specific Q1 shares (B1) did not beat the league share (B0). Team Q1 MAE was 4.694 against 4.688, a difference of +0.005 [−0.014, +0.024].
- Stage 8a ([availability](AVAILABILITY_PROTOCOL.md)): no availability variant met its rule.
- The Stage 4 and Stage 10 reports. Stage 4 rebuilt season-ahead B0 forecasts of the Q1 total and reported their spread.
- The columns of the player-box files of 2018-19 to 2025-26, with the number of rows, of non-empty minutes and plus-minus values, and of starters per season. `starter`, `minutes`, `points` and `plus_minus` exist in every season; `plus_minus` is stored as text.
- No starter-bench gap and no relation of a gap to any score was computed.

## Data

- Only the private data copy in the `nba-recalibration` worktree and the Stage 10 forecast cache are read. Nothing is downloaded. No 2026-27 data is read.
- Season *k* ends in year *k*. **Development** is 2022-23 to 2024-25 (2023–2025), pooled for the decision. 2020-21 and 2021-22 are used only for fitting. 2025-26 (2026) is the **reused holdout**: reported, never used to choose.
- **Forecast B0.** The league Q1 share times the home and away points of the season-ahead ensemble forecasts G_k of Stage 10 ([recalibration protocol](RECALIBRATION_PROTOCOL.md)). The share is `league_q1_share` of `q1_features`, built from earlier dates only.
- **Checks before use** (`game_uncertainty_study.stored_forecasts`): the cache was written by this code, G_2026 equals the frozen artifact (gate R1), and every final score equals the history. If one fails, the study stops.
- **Player boxes and Q1 scores** come from the existing loaders, which check starters, points, dates and sides. Plus-minus is read from the same snapshots.
- **Games:** regular season at a home venue, with a complete G_k, a league Q1 share and a verified Q1 label.
- **Coverage** is reported per season: fields, team-games with a valid box, boxes with a usable plus-minus, and games with a Q1 label. A season below 95% in valid boxes or in Q1 labels is dropped from fitting and scoring.

## The feature

For team *T* on date *D* of season *k*:

- **Window:** *T*'s last games before *D* in season *k* with a valid box, at most 10, of every stage.
- **Raw gap:** 36 · (points of starters / minutes of starters) − 36 · (points of the bench / minutes of the bench), summed over the window. A player is a starter in a game if he started that game. The bench is everyone else with positive minutes.
- **League gap λ_k:** the same number over all valid boxes of season *k − 1*, fixed before season *k*.
- **Gap:** (n · raw gap + 5 · λ_k) / (n + 5), where *n* is the number of games in the window. With no game it equals λ_k.

The box of the target game, and so its lineup, never enters.

Choices:

- Only the current season is used, as in Stage 8a, because rosters change in the summer. The prior covers the first games.
- The prior of 5 pseudo-games is the one the existing rolling ten-game Q1 averages use.
- The gap itself is the regressor, not its distance from the league value.

**Secondary variant: plus-minus.** The same construction with plus-minus in place of points. A game enters its window sums only if every player with minutes has a readable plus-minus; *n* counts those games among the same last 10.

## Test 1: is the gap stable? (explains, decides nothing)

- For each team and development season, the games are numbered in date order. The raw gap is computed over the odd and over the even games, without shrinkage. Only games of the study cohort with a valid box count.
- The result is the Pearson correlation of the odd and even values over the 90 team-seasons, after subtracting the season's mean from each.
- The same is done for the mean of the team's Q1 points minus B0, for the mean of its opponents' Q1 points minus their B0, and for the plus-minus gap.
- Two 95% intervals, 2,000 trials, seed 2027:
  - whole 14-day calendar blocks, with the odd and even sums rebuilt in every trial. Repeating blocks adds noise, so this interval tends to lie too low;
  - whole teams with all their seasons, the natural unit of a correlation across teams.

## Test 2: does the gap improve the Q1 forecast? (primary)

Each game gives two rows, one per team: Q1 points, B0, the team's own gap and the opponent's gap.

- **Model:** B0 + a + b1 · own gap + b2 · opponent gap.
- **Reference:** B0 + a₀. A level correction is therefore not counted as a gain.
- For season *k*, the model and the reference are fitted by least squares on Q1 points minus B0 of all games of seasons 2020-21 to *k − 1*. a₀ is the mean of that difference. There is no penalty: three coefficients on thousands of rows need none.

**Metric:** MAE of team Q1 points. The difference of a game is the mean over its two teams of |error of the model| − |error of the reference|.

**Interval:** paired bootstrap of whole 14-day calendar blocks, 2,000 trials, seed 2027, so both teams of a game stay together.

**Rule.** Go on only if, on development:

1. the 95% interval of the pooled MAE difference lies below 0; and
2. the difference is negative in at least two of the three seasons.

Otherwise the recommendation is to close the topic. There is one primary comparison, so no correction for several tests is needed.

**Suspicion check.** A gain above 0.05 points (about 1%) is investigated as a possible leak before anything is reported.

## Secondary (descriptive)

- The plus-minus variant in the same comparison.
- The MAE of the Q1 total, model against reference.
- Games with and without a missing core player. A game counts as "missing" if at least one core player of either team did not play in that team's previous game of the season (`game_uncertainty_study.core_missing`). Choice: this "Day before" rule needs no target-game information.
- **Size of the effect.** b1 and b2 fitted on all development games, times one standard deviation of the gap, in Q1 points, with a block interval. The coefficients used for each season are listed as well.
- Every comparison per season and for the reused holdout, with the MAE of plain B0.

**Smallest detectable effect.** A simulation on the real gaps and calendar:

- the pairs of home and away differences from B0 are shuffled among the games of each season, which removes any real link with the gaps;
- an effect of *d* points per standard deviation of the own gap is added in every season;
- the fits and the full rule are repeated 500 times for each *d* = 0, 0.1, …, 1.0.

The smallest detectable effect is the smallest *d* for which the rule passes in at least 80% of the trials. The share at *d* = 0 is the false-alarm rate.

## Tests

Synthetic data only:

- games on or after the target date never change a gap;
- the lineup of the target game is never used;
- the shrinkage, on hand-made numbers;
- the home and away sides;
- no result of season *k* or later changes the coefficients of season *k*;
- a planted effect is found, and a zero effect is not;
- the rule at its limits.

## Review and outputs

- An independent reviewer without prior context checks leakage first, then the feature and the decision rule. Confirmed findings are fixed and the study is rerun into a new directory; earlier runs are kept.
- Outputs: new directories under `reports_local/stage5/`. Reports: `reports_local/STAGE5_REPORT_EN.md` and `_PL.md`.

## Reproduce

```powershell
python -m nba_win_estimator.q1_starters_study --data-dir <copy of data> --stage10-cache <folder with G_k files> --output <new directory>
```
