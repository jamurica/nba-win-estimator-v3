# Availability protocol (Stage 8a, Part A)

This is a pre-registered research design, committed before any result is computed. It asks one question: **is knowing who plays worth points to the season-ahead ensemble?**

- Part A is research only and changes no operational code.
- Part B, which would build anything, needs the maintainer's approval of the report.
- No variant, threshold or season is added or changed after results are seen.
- Where the task left a choice open, this document takes the simplest defensible option and says why ("Choice:").

**What was seen before this commit.** To define the fields and the reason groups, the schema of the 2024 player-box snapshot and the frequency of its `did_not_play` and `reason` values were inspected. In that season `reason` reads "COACH'S DECISION" on most rows, including rows with minutes. No forecast, error or outcome was computed.

## Background

The market benchmark (Stage 2) and the recalibration study (Stage 10) found that:

- the market line beats every model on margin and total;
- for totals, the best shrinkage weight towards the model is about 0.

The most likely reason is that the models do not know who plays. This study measures how much that information could add before anything is built.

## Inputs

**Forecasts.** The season-ahead emulated forecasts G_k of the recalibration study (`recalibration_forecasts.build_seasons`), read from its cache. They are keyed by code and input hashes, so nothing is refit. Season *k* is the season ending in year *k*, and G_k exists for *k* = 2021–2026.

**Player box scores.** The ESPN player box snapshots stored locally under `data/q1`, for seasons 2019–2027, read from the recalibration worktree's copy of `data/`:

- validated per team and game by `q1_data.load_player_boxes`, which checks scores, starters, dates and sides;
- the per-player statistics needed for the impact measure (FGM, FGA, FTM, FTA, OREB, DREB, AST, STL, BLK, TOV, PF, PTS) come from the same rows, joined on (game date, team, athlete).

**Market lines.** Dataset A, with the spread and total as joined in the market benchmark (`market_history_data.join`), for the diagnostics only.

**Journal.** The 2026-27 journal copy, for descriptive rows only.

Nothing is downloaded. The data copy is only read, and its SHA-256 inventory is checked before and after.

## Coverage, and how a player who did not play is marked

For every season the report gives:

- canonical regular-season non-neutral games, and team-games with a valid player box, with their share;
- the fields in the snapshot;
- the raw rows by `did_not_play`, `active` and `reason`, grouped into:
  - coach's decision;
  - injury or illness, meaning the text contains INJUR, ILLNESS, SORE, SPRAIN, STRAIN, SURGERY, KNEE, ANKLE, BACK, HAMSTRING, FOOT, HIP, CONCUSSION, CONTUSION, FRACTURE or TEAR;
  - suspension;
  - rest or personal;
  - other;
  - missing.

  For each group, played rows and DNP rows are counted separately.
- for players expected but unavailable at tipoff (defined below): whether they are listed as DNP in the box or are absent from it altogether.

**Usable season.** At least 95% of the season's regular-season non-neutral team-games have a valid player box. A season below that is dropped from fitting and scoring, and the report says what is lost.

Choice: one fixed threshold, applied before any result is seen.

## Cohort

For each season *k*, the cohort is the games of G_k with:

- a complete ensemble forecast;
- regular season, not at a neutral site;
- a valid player box for both teams in the target game.

The same cohort is used for both information sets and all variants. The plain ensemble is scored on exactly the same games.

## Definitions

For team *T* on NBA date *D* of season *k*, only boxes on dates strictly before *D* are used, except for the target game's participation under Tipoff.

**Appearance.** A row with positive minutes for a team.

**Player pool P(T, D).** Players with an appearance for *T* in season *k* or *k − 1* before *D*, whose latest appearance before *D* was for *T*. A player traded away leaves *T*'s pool at his first appearance for the new team. He enters the new team's pool at his first appearance for it.

**Recent form W(T, D).** *T*'s last games before *D* in season *k* with a valid box, at most 10.

- f_p is the share of W in which *p* appeared for *T*.
- If W is empty (the team's first game of the season), every feature is 0 and the game is counted.

Choice: 10 games, as in the existing Q1 core rule. Only the current season is used, so departed players do not look like fresh absences on opening night.

**Expected minutes e_p.** The mean minutes of *p*'s last appearances for *T* before *D*, at most 20, in seasons *k* and *k − 1*.

**Impact i_p.** Hollinger's Game Score per minute over *p*'s last appearances for any team before *D*, at most 40, in seasons *k* and *k − 1*, shrunk towards the league mean μ_k with K = 300 pseudo-minutes:

i_p = (Σ GmSc + K·μ_k) / (Σ minutes + K).

- GmSc = PTS + 0.4·FGM − 0.7·FGA − 0.4·(FTA − FTM) + 0.7·OREB + 0.3·DREB + STL + 0.7·AST + 0.7·BLK − 0.4·PF − TOV.
- μ_k is the league-wide Game Score per minute over all valid player boxes of season *k − 1*, which is fixed before season *k*.

Choice: Game Score is the standard one-number box-score measure. The windows of 20 and 40 games are longer than 10, as the task asks. K = 300 minutes is about ten full games.

**Player value.** v_p = e_p · i_p.

**Availability a_p.** Two information sets, always reported separately:

- **Tipoff (optimistic upper bound):** a_p = 1 if *p* appeared for *T* in the target game. This is the only target-game value used. Its minutes and statistics never enter.
- **Day before (truly pregame, lower bound):** a_p = 0 if *T* has a previous game in season *k* and *p* did not appear in it; otherwise a_p = 1.

**Core list.** The existing Q1 rule, `q1_absence.CoreIndex.core(T, k, D)`: the five players with most minutes in *T*'s last ten games before *D*, filled from the previous season when the team has fewer than five current games, skipping players last seen with another team.

### Features

The ensemble's recent form already reflects recent absences, so every feature is a **change against recent form**. An absence and a return enter with opposite signs.

| Variant | Definition for side s |
|---|---|
| V1 Core count | min(M_today, 2) − mean over w ∈ W of min(M_w, 2), where M counts core players without an appearance (today under the information set; in game w, from its box) |
| V2 Minutes share | Σ_p e_p·(f_p − a_p) / Σ_p e_p·f_p over P; 0 when the denominator is 0 |
| V3 Value change | Σ_p v_p·(a_p − f_p) over P: the strength available today minus the average strength that produced recent form |

- V1 and V2 grow with absences. V3 grows with availability.
- V3 captures a star returning after a long absence: f_p is near 0 and a_p = 1, so his whole value enters.
- V1 keeps the core rule. A player outside the core cannot count in it, by construction.

Choice: the change form, so that returns count. The level of absences would count again what the recent form already holds.

## Models

For each variant, each information set and each target, a ridge correction is added to the G_k forecast:

- Margin: r = actual home margin − G_k margin; x = V_home − V_away.
- Total: r = actual total − G_k total; x = V_home + V_away.
- r̂ = β·x, **no intercept**, with β = Σxr / (Σx² + λ) and λ = 100·mean(x²) over the fit games (the weight of 100 games at β = 0).

Choice:

- One coefficient per target keeps the home and away effects symmetric.
- No intercept, because an intercept would credit the correction with any bias of the ensemble.
- λ is fixed in advance and shrinks β by only a few percent with several thousand fit games.

For scored season *k*, β is fit on every cohort game of the usable G_j with 2021 ≤ j < k:

| Scoring | Seasons | Fitted on |
|---|---|---|
| Development | 2022-23, 2023-24, 2024-25 (*k* = 2023–2025) | earlier seasons, so at least 2 seasons for 2022-23 |
| **Reused holdout** | 2025-26 (*k* = 2026) | 2021–2025; reported, never used to choose |
| Descriptive | 2026-27 journal | 2021–2026 |

For the journal, the base forecast is the issued ensemble's newest fresh forecast before tipoff (as in the Stage 3 and Stage 10 journal selection) and the corrections are applied to it.

## Evaluation

**Primary.** Home-margin MAE, correction minus plain ensemble:

- per-game difference |r − β·x| − |r| on pooled development (2022-23 to 2024-25);
- 95% percentile interval and two-sided p from the paired bootstrap of non-overlapping 14-day blocks (2,000 resamples, seed 2027, at least 8 blocks), as in `market_history_metrics`;
- Holm across V1, V2 and V3, separately within each information set.

**Rule, applied separately to Tipoff and Day before.** A variant is worth pursuing if, on pooled development:

- the change is at most −0.05 points; and
- its Holm p is below 0.05.

**Pre-stated reading:**

- No variant passes under Tipoff: stop this direction.
- A variant passes under Tipoff, none under Day before: an injury-report source is needed.
- A variant passes under Day before: a first version is possible without a new source.
- If Day before passes while Tipoff fails, the result is flagged as suspicious, because Tipoff should bound Day before, and the reading is not applied.

**Secondary (descriptive).**

- Total MAE difference with its block interval.
- RMSE and mean signed error of margin and total.
- Every metric per season.
- The fitted β per scored season.

**Diagnostics (descriptive).**

1. Ensemble error by missing core players: home bucket (0, 1, 2+) against away bucket, with games, mean signed margin error and margin MAE, per information set. The bucket is the level count of the existing rule.
2. Returns: team-games where a player returns (Tipoff) after missing at least 10 consecutive games of *T* in season *k*, and was in *T*'s core list on the date of the first missed game. Reported: games, the team-perspective mean signed error and MAE of the plain ensemble and of each Tipoff correction. Under Day before such a return is not visible before tipoff, which the report states.
3. Gap to the market line on the benchmark cohort (cohort games with a dataset A spread and total whose scores agree):
   - MAE of the line, the plain ensemble and each correction;
   - the share of the gap closed, (MAE_plain − MAE_corrected) / (MAE_plain − MAE_line), for margin and total.
4. Encompassing slope against the line (`market_history_metrics.encompassing`): (actual − line) on (forecast − line), for the plain ensemble and each correction, margin and total.

**Source feasibility.** A short section on what an official pregame injury report would have to provide: timestamps, history and licence. It is written only from existing knowledge, marked unverified, with nothing downloaded.

## Tests

Synthetic data only. The tests check:

- target-game statistics never change a feature;
- only earlier dates enter;
- Tipoff uses target participation and Day before does not;
- traded players;
- returns;
- the fit uses earlier seasons only.

## Review and outputs

- An independent reviewer with no prior context checks leakage above all, then the definitions, the rule and Holm.
- Findings and their disposition are reported. Fixes are rerun into a new output directory, and the first run is kept.
- Outputs go to a new directory under `reports_local/stage8a/`.
- Reports go to `reports_local/STAGE8A_AVAILABILITY_REPORT_EN.md` and `_PL.md`.

## Reproduce

```powershell
.\.venv\Scripts\python.exe -m nba_win_estimator.availability_study --data-dir <copy of data> --forecast-cache <recalibration cache root> --output <new directory> --as-of 2026-12-22T15:30:00+00:00
```
