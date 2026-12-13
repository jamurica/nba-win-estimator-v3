# Q1 points research protocol (Phase A)

Phase A asks two questions. Does a dedicated first-quarter (Q1) model beat scaling the full-game forecast? What do absences of core players change? The phase is offline research. It issues no live forecasts, changes no workbook and fits no v3 or v4 parameters. A later phase would forecast up to one hour before the first tipoff of the slate. That phase would use a manual 0 / 1 / 2+ missing-core flag for each team and would not rely on confirmed starting lineups.

## Population and chronology

The targets are home Q1 points and away Q1 points. The Q1 total is their sum. Labels come from ESPN linescores in the SportsDataverse schedule releases. They are matched to the canonical fixtures with the v4.0 identity rules. The periods must add up to both final scores. The 2018–19 schedule release has no linescores, so Q1 labels start with 2019–20. 2018–19 still provides full-game state and player minutes.

Results are ordered by NBA Eastern game date. The features of every game on a date are built before any result from that date is applied. Evaluation uses regular-season games at non-neutral sites with a verified Q1 label. Neutral-site and postseason games still update the state.

| Period | Role |
| --- | --- |
| 2018–19 | Full-game state and core-player minutes only |
| 2019–20 to 2021–22 | Initial expanding fits and Q1 state |
| 2022–23 and 2023–24 | Expanding folds, fitted on all earlier dates, for every selection |
| 2024–25 | Final fit on dates before its first game, then residual distributions from this season |
| 2025–26 and the observed part of 2026–27 | Report with selection and parameters frozen |

`develop` reads only games dated before the first 2024–25 game. It writes `selection.json` with the protocol hash, the artifact digests and a fingerprint of every development input. `holdout` refuses a selection whose protocol, digests, calibration start or development inputs differ.

## Full-game sources

- **B0 (headline benchmark).** The league Q1 share times the v4 ensemble's home and away points. The share is the ratio of sums over earlier labelled games, blended with the previous season. The v4 points come from replaying the registered artifact `v40-ensemble-20250413-462ab9a096eaaffe` after its SHA-256 check. Only its stored parameters are used. The artifact's base models were fitted through 2025-02-12, so B0 exists from 2025-02-13. Its Q1 residual distribution comes from 2025-02-13 to 2025-04-13 (421 games).
- **v3 auxiliaries.** B0-v3 and B1-v3 apply the same shares to the frozen v3 Champion, which is out of sample from 2022–23. They cover the selection folds and the whole 2024–25 calibration season.
- **Replay checks.** The replay recomputes the artifact's stored total residuals on its own calibration block. It is also compared with every ensemble forecast in the forecast journal.

## Models

- **B1.** Team-specific Q1 shares times the same full-game points. The share is the league share plus the attacking team's deviation plus the opponent's conceded deviation. Both deviations shrink toward the league share with k pseudo-games, where k ∈ {10, 20, 40} is chosen on the folds through B1-v3.
- **B2.** Q1 averages only. The league venue Q1 points plus the attacking team's rolling-10 deviation plus the opponent's conceded rolling-10 deviation, each shrunk with 5 pseudo-games.
- **B0+A (diagnostic).** B0 plus fixed offsets for own and opponent buckets 1 and 2+. The offsets come from ordinary least squares on B0-v3 residuals in the two folds and are then frozen. Only the bucket offsets are applied, not the intercept.
- **Q1 Ridge.** Each fixture gives two rows: the home attack and the away attack, with `is_home`. Medians are imputed, inputs standardized and missing indicators added on the training rows. The alpha grid is {1, 10, 100, 1000}. The feature sets are:
  - **fg:** v4.0 full-game scoring, strength, pace, ratings and four factors
  - **q1:** Q1 state
  - **both:** fg and q1 together
  - **both + absence variants:** buckets, missing-minutes share, buckets + share, buckets + top-two flag

  Rest, back-to-back and the Elo edge are in every set.
- **Q1 boosting.** Runs only if the selected Ridge beats B2 on the pooled folds and the 95% calendar-block interval of the difference is below zero. It uses `v40_model.Boosting` with depth 2 or 3, on the operational absence set.

Q1 state shrinks toward league values with fixed pseudo-game weights: season 8, venue 5, rolling-10 5, and Q1 share 20 as a Ridge input. League values blend the current season with up to 100 team-games of the previous season.

## Absence rule

The core players of team T before date D are the top five by minutes over T's last 10 completed games before D. All stages count, and the games must have valid player boxes. With fewer than five current-season games, the window fills with T's latest games from the previous season. Ties go to more games, then to the athlete ID. A player whose latest appearance before D was for another team is skipped, and the next-ranked player takes the place.

A core player counts as present in the target game if he logged positive minutes for T. Otherwise he is missing, whether listed as DNP or absent from the box. The derived inputs are:

- the bucket of missing core players: 0, 1 or 2+
- a flag for a missing top-two-minutes core player
- the missing players' share of the window minutes

This is the only target-game information in any feature row. It stands in for the manual flag of the operational design. No other target-game box field enters a row. The input is unknown when the target box or the core list is unavailable.

## Selection and evaluation

- **Selection metric.** The mean of home and away Q1 MAE, pooled over the two folds.
- **Tie rule.** Candidates within 0.01 Q1 points of the best are tied. Among tied candidates, the less complex one is chosen, in the order fg or q1 < both < both + absences.
- **Absence representations.** They are compared on the folds. The operational representation is the bucket. The top-two flag is added only if it improves the metric by more than the tie tolerance.

The report gives MAE, RMSE and the mean signed error (actual minus predicted) for home Q1, away Q1 and the Q1 total. It splits them by cohort and by season phase. Paired 14-day calendar-block bootstrap intervals (2,000 trials) compare each model with B0 on common games, and with B0-v3 on the longer cohort. Intervals need at least eight blocks.

Each model's Q1 residual pairs from 2024–25 give the following:

- central 80% and 95% intervals for home, away and total
- the PIT histogram of the Q1 total
- the predicted push probability at the fair line rounded half-up to a whole number, against the observed push frequency

Absence effects are reported in three ways:

- Ridge coefficients in points, with 500 block-bootstrap refits over the fit window
- B0 residuals by own and opponent bucket
- accuracy on games with no absence against games with any absence

A 3×3 scenario table shows home bucket by away bucket for the first three fixtures of the last report date.
