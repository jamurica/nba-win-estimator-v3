# Player value protocol (Stage 22, Part A)

This is a pre-registered research design, committed before any result is computed. It asks one question: **does weighting an absence by how good the player is improve the chance of winning, also beside the bookmaker?**

- Part A is research only and changes no operational code. Part B needs the maintainer's approval of the report.
- No variant, grid value, threshold or season is added or changed after results are seen.
- Where the task left a choice open, this document takes the most cautious simple option ("Choice:").
- Season *k* ends in year *k*. "8a", "8b" and "8b-A2" are the [availability](AVAILABILITY_PROTOCOL.md), [player props](PLAYER_PROPS_PROTOCOL.md) and [shape](PLAYER_PROPS_SHAPE_PROTOCOL.md) protocols.

## What was seen before this commit

- All reports and code of the earlier stages. **8a already tested the reference value on 2022-23 to 2025-26**: margin error −0.083 points on development (Holm p 0.117) and −0.131 in 2025-26. So the direction of the effect in all scored seasons is partly known, and a pass here is weaker evidence than on new seasons.
- 8a, Stage 10, 11, 12 and 16 found that the market line beats every model and that our weight beside it is about 0. The line beats the ensemble by 0.46 to 0.63 points of margin, also when the model knows who played.
- The maintainer's planning study on other data: a weight of 0.07 (−0.02 to 0.15) for a plain Elo rating beside the odds; and, in 2010-11 to 2017-18, 32.4% wins against 37.3% implied in the first game without the best player (722 games). Later games without him showed much less, the odds had no times, and it was one of about ten splits. **The second is the hypothesis of A4.** Its seasons do not overlap with those used here.
- Field names and row counts of the inputs. No player value, strength, fusion weight or cover rate was computed on this project's data.

| Seasons | Use here | Used earlier |
|---|---|---|
| 2018-19 | history; first fit of the box weights; A4 | history in 8a and 8b |
| 2019-20 | history and fits; A4 | tuning in 8b and 20 |
| 2020-21, 2021-22 | **tuning** | fits in 8a; tuning in 8b and 20; development in 10 to 12 |
| 2022-23 to 2024-25 | **decision**, pooled | development in 2, 3, 4, 5, 8a, 8b, 10, 11, 12, 16, 20 |
| 2025-26 | scored **once**, frozen | a reused holdout in the same stages, so not clean |
| 2026-27 to the end of the copy | report only | clean test of 8b-A2; report in 8a and 20 |

## Data and cohort

- **Forecasts.** The season-ahead forecasts G_k of [Stage 10](RECALIBRATION_PROTOCOL.md) for 2021 to 2026, read from their cache, with each season's own stored win calibration. This is "the present ensemble". Every final score must equal the game list, otherwise the study stops.
- **Player boxes** as validated in 8a and 8b, of every stage as history. Nothing is downloaded; the private copy is hashed before and after.
- **Cohort** of 8a: complete G_k, regular season, no neutral site, a valid box of both teams. A season below 95% of valid team boxes is dropped.
- **Market spread.** Dataset A of the [market benchmark](MARKET_BENCHMARK_PROTOCOL.md), one line of unknown time per game, only where its score agrees.
- **2026-27.** The ensemble forecasts issued in the journal before tipoff.
- Dates are walked in order: all games of a date are built before any box of that date enters.

## Who plays

The pool of a team is that of 8a. *Out* for a player of the list means no minutes in the target game, unless the box lists him with a coach's decision or without a reason (the known absence of 8b-A2).

| Set | Rule |
|---|---|
| **Typed eight** (primary, decides) | of the eight players listed by the app (`CoreIndex.core`, size 8), everybody not Out plays; everybody else plays if he played in the team's previous game |
| Tipoff (8a) | everybody with minutes in the target game |
| Day before (8a) | everybody who played in the team's previous game |

This is the only information from the target game. How often a player of the eight had no minutes but does not count as Out is reported. The previous game is the last valid box, on opening night that of the season before. Choice: a player who has not yet appeared for the team is not in its pool, as in 8a, and a star who returns from outside the eight counts from his second game.

## A1. Value of a player

Points per 100 possessions that a player on the court adds against a league-average player, known on the morning of the game. A player's possessions are his minutes times the pace of the game per minute.

**Reference.** The impact *i* of 8a (Game Score per minute, last 40 appearances, shrunk to the league mean with 300 minutes) minus that mean, times 48. It keeps the shrinkage of 8a. For 2018-19 the league mean is that of the season to date.

**Box value.** v = Σ_s w_s (r_s − r̄_s).

- r_s: rate per 100 possessions of PTS, FGA, 3PA, FTA, OREB, DREB, AST, STL, BLK, TOV, PF over all earlier games. A game that is *t* days old weighs 2^(−t/H). r̄ is the same rate of the whole league.
- Shrinkage: K minutes of a **replacement player** are added. His rates are those of all players with fewer than 500 minutes in season *k − 1*. For 2018-19, which is only used to fit, those of that season.
- w for season *k*: ridge regression of the home margin per 100 possessions on an intercept and the home-minus-away sum of r_s · minutes/48, over the games of every season before *k*. The rates are those of the morning of each game and the minutes are the **expected** ones of A2, so the box score of a game never explains its own margin. The first fit games are those from 1 January 2019. Predictors are standardised; the penalty is λ_w times the number of games.

**Plus-minus value.** Ridge regression over all earlier games with both boxes: home margin per 100 possessions on home advantage and, for each player, his real minutes/48 in that game (minus for the away team). A game that is *t* days old weighs 2^(−t/H₂). The penalty λ pulls each player to **his box value of this morning**, not to 0. It is solved again for every date.

**Tuning** on 2020-21 and 2021-22: the squared margin error of the own margin model of A2 (typed eight), fitted on earlier seasons. Ties go to the first grid value; an optimum at an edge is reported and the grid is not extended.

| Step | Grid |
|---|---|
| Box | H ∈ {120, 240, 480} days × K ∈ {250, 500, 1000} minutes × λ_w ∈ {0.01, 0.1, 1} |
| Plus-minus, with the box fixed | H₂ ∈ {180, 365, 730} days × λ ∈ {25, 50, 100, 200, 400} |

**Is it sensible?** (descriptive)

- The best and worst 20 per season at its end, among players with at least 1,000 minutes (names only in the local report).
- Halves: the value computed from the first half of a season alone against that from the second half alone, players with at least 250 minutes in both.
- Months: the value known at the start of a month against the value from that month alone, at least 150 minutes in it.
- Both as correlations weighted by the smaller number of minutes, on 2022-23 to 2024-25. Months are shown for every known value against every value of the month alone, because a value compared only with itself favours the one that is shrunk most.

## A2. Strength of the team that plays

**Expected minutes.** M is the tuned expected minutes of 8b (average with a half-life of 2 appearances). With the players of the set, the accepted rule of 8b moves the minutes of absent teammates: M₂ = M + γ₁Δ + γ₂Δ_same + γ₃Δ(M − 28)/10, between min(5, M) and 44. The γ of season *k* are fitted as in 8b on seasons 2020 to *k − 1*; for earlier seasons, which only serve as fits, those of 2021. Then the minutes of the team are scaled to 240.

**Strength.** S = Σ v · M₂/48 · (league pace)/100, in points per game.

**Form 1, correction.** x = S today minus the mean of S over the last ten games of the season, those with **today's values and the real minutes of those games** scaled to 240; home minus away. No games yet: 0. The ridge without intercept of 8a (λ of 100 games) is fitted on the errors of G_j, 2021 ≤ *j* < *k*, and added to the margin of G_k.

**Form 2, own margin model.** Margin = h + b (S_home − S_away) by least squares on every season from 2020 to *k − 1*. It is combined as (1 − w) · G_k + w · own; w is the least-squares value on 2021 to *k − 1*, limited to 0 to 1, with own forecasts that were themselves made season-ahead.

The new margin goes through the stored win calibration of G_k. So the only change against the present ensemble is the margin.

**Primary measure:** log loss of the winner on pooled 2022-23 to 2024-25, new minus present, typed eight.

**Rule.** A combination of value (box, plus-minus) and form (1, 2) is **accepted** when

1. its 95% interval lies entirely below 0 (paired bootstrap of 14-day blocks, 2,000 draws, seed 2027);
2. its Holm p over the four combinations is below 0.05;
3. its difference in 2025-26 is not above 0.

If several are accepted, the lowest log loss of 2022-23 to 2024-25 is *the* accepted one. The reference value is reported beside them and cannot be accepted.

**Secondary family,** Holm over its ten comparisons, same three conditions; it cannot rescue the primary one:

- margin error (MAE), four combinations;
- total error: the same two forms with home **plus** away, four combinations;
- Q1 points of a team: B0 plus offsets for the own and the opponent's x of form 1 (box, plus-minus), against B0 plus the present offsets for 1 and 2+ missing core players under the same set. B0 is the league share times the points of G_k, as in [Stage 5](Q1_STARTERS_PROTOCOL.md). Both are fitted on 2021 to *k − 1* with an intercept that is not added, as in production.

Tipoff, Day before, every season and the reference are descriptive.

**Smallest detectable effect.** For every primary comparison 2.8 bootstrap standard errors are reported: a real gain of that size would be found in about 80% of such studies. A failure is read next to it.

**Suspicion check.** A gain of more than 0.010 in log loss (A2, A3) or 0.05 Q1 points (A6) is investigated as a possible leak before it is reported.

## A3. Fusion with the market

Cohort games with a spread. **Market:** logistic curve of the home win on the spread, fitted on all earlier regular seasons from 2018-19. **Ours:** the accepted combination of A2; when none is accepted, the present ensemble. All four answers are then also given for the combination with the lowest log loss of 2022-23 to 2024-25, as a description that decides nothing, because the question behind this study is whether *that* forecast adds something. The log loss of the market, of ours alone and of every fusion is given per season.

- **Fixed fusion:** logit P = a + b · logit(market) + c · logit(ours), without penalty, fitted on 2021 to *k − 1*.
- **Adapting fusion:** the same formula with online gradient descent on the log loss. It starts at a = 0, b = 1, c = 0 on the first date of 2020-21, moves once per date by η times the summed gradient of that date's games, and never restarts. η ∈ {0.0003, 0.001, 0.003, 0.01, 0.03} by the log loss of 2020-21 and 2021-22.

The four answers:

1. c fitted on 2022-23 to 2024-25, with its block interval, beside b; also with a market whose own a and b are free.
2. Fixed fusion minus market: used when the interval lies below 0 and 2025-26 is not above 0 (one comparison).
3. Adapting minus fixed fusion, same reading.
4. Games in which our chance and the market's differ by at least 5, 10 and 15 percentage points, and by 5 to 10 and 10 to 15: for the side we like more, our mean chance, the market's and the real share with a block interval.

## A4. The first game without a star

One test, fixed now.

- **Best player of a team** on the morning of the game: the highest value times expected minutes among the pool with at least 15 appearances this season. The value is the accepted one, or the reference when none is accepted; then the product is exactly the player value of 8a. Choice: with minutes, because a value per possession alone could name a short-minutes substitute. In 2018-19, where no other value exists, the reference is always used.
- **Event:** he has no minutes in the target game and had minutes in the team's previous game of the season, while the best player of the opponent has minutes. Regular season, no neutral site, both boxes valid, a spread.
- **Test:** the opponent covers more often than 50%; pushes are left out. Seasons 2018-19 to 2025-26, one-sided 5%, normal statistic with the variance clustered by date.
- Because 2025-26 is part of it, the test is computed **only in the final stage**. Before that only the number of events is shown.
- Reported beside it: the shares needed at odds of 1.85 (54.1%) and 1.91 (52.4%), each season, and games 2, 3 to 5 and 6 or later of the same absence.
- The time of the spread is unknown. If the line was taken after the news, a cover share of 50% says nothing about a bet placed before it, and a higher share could not be bought at an earlier price.

## A5. Tiers

Value: the accepted one; when none is accepted, the reference, with the plus-minus value beside it, both marked as not accepted.

- **Loss without a player** = b times the fall of S when he alone is taken out of the team with all of its eight available, after the redistribution; b is the slope of form 2 for that season. The chance is that of an even game, through the win calibration of G_k.
- **Tier 1** from 3.5 points, **tier 2** from 2, **tier 3** from 1, otherwise none.
- **"One star against two starters".** For every team-game of 2022-23 to 2025-26 with a tier 1 player: the share of the pairs among the other core-five players of his team that are not tier 1 whose joint loss is smaller than his. Beside it, the share of tier 1 players whose loss is above twice the median loss of a core-five player of the season.
- **Against real results** (descriptive): the error of the present ensemble, seen from the team, when exactly one tier 1 player is Out who played in at least half of the last ten games, and when exactly two such core-five players of lower tiers are.
- **How calm is a tier?** Share of players of the eight whose tier differs from that before the team's previous game.
- The present top 40, only in the local report.

## A6. Who counts as a core player

- **Present:** the five with the most minutes in the last 10 games (`q1_absence`).
- **Alternative:** the five with the highest mean minutes over their last ten appearances (the expected minutes of 8b), among players with at least 3 appearances in the last 15 games of the team. The window is filled from the season before, and moved players are skipped, as at present.
- **Flags:** 0, 1 or 2+ core players without minutes in the target game, as in production. Offsets as in A2, fitted **once on 2020-21 and 2021-22**.
- **Measures:** MAE of the Q1 total and of the Q1 points of a team, alternative minus present, on 2022-23 to 2024-25. Own family of two: interval below 0, Holm p below 0.05, 2025-26 not above 0. The alternative is recommended when one measure passes and the other is not worse.
- Reported: how often and by how many players the lists differ, the error only in games where the flags differ, and how many missing players of each list had already missed the last five games: the alternative can keep a star who has been out for a while, and the ensemble's form has then partly adapted.

## Order of work

1. This protocol. 2. Code and synthetic tests. 3. The *develop* stage opens no box, forecast or result later than 2024-25 and writes a freeze file: settings, scores and the hash of the code. The file with the spreads holds all seasons; its later rows are dropped on reading. 4. An independent reviewer without prior context checks leakage, definitions and rules. Confirmed findings are fixed and *develop* is run again into a new directory; earlier runs are kept. 5. The *final* stage scores 2025-26 once; it refuses changed code and a second run. Which value is accepted, and so which one A3 to A5 use, follows from the rule in the code, without a choice in between. Then 2026-27 as a report.

## Change of 30 December 2026, before any result

The maintainer asked for the protocol to be checked again against the task. **Seen by then:** the coverage of the boxes, the number of team-games and the coefficients γ of the minutes. No value, strength, log loss, fusion weight, tier or cover rate had been computed. No grid, season, comparison or rule changed. Added were the months table across values, the smallest detectable effect, the suspicion limits of A3 and A6, the four answers of A3 for an unaccepted combination, the calmness of tiers, the long absences in the lists of A6, and the count of available players without minutes.

Two details fixed while writing the code, also before any result: in 2020-21, which has no earlier season with forecasts, a combination equals the present ensemble, and this is what the fusion of A3 fits on; and the star of an absence in A4 stays the same player until he plays again or his latest appearance is for another team.

## Change of 30 December 2026, after the first *develop* run and the independent review

**Seen by then:** every table of 2020-21 to 2024-25. All four primary comparisons fail on 2022-23 to 2024-25. For A4 only the number of events was known, no cover share. Nothing of 2025-26 or 2026-27 was seen. No value, form, grid, season or rule of a decision changed. The reviewer found no leakage.

- **A4.** The code skipped a first game of a new best player while an earlier one was still away. The definition above contains these games (14 of 693 events to 2024-25), so they now count.
- **A5, real results.** "Exactly one tier 1 player is Out" is shown as written and, beside it, without another core player Out, which the first run had shown alone. The lost chance is the mean over expected margins from −5 to 5, because the stored calibration of 2024-25 is a step function.
- **Suspicion check.** Every A2 and A3 row beyond the limit is now listed, not only the pooled primary ones.
- **Freeze.** It now holds the scores, compared within 0.000001, and the hashes of all forecasts and boxes. The decision seasons are compared before 2025-26 is opened to any score. A sum in single precision, which moved the scores by about 10⁻¹⁰ when later players were added, is now in double precision.
- **Exploratory, outside the code and without any decision:** the gap between Typed eight and Tipoff, and the points lost per fresh absence by tier, were looked at on 2022-23 to 2024-25. The report marks them as such.

## Tests

Synthetic data only: a planted star effect is recovered; later games, same-date games and target statistics change nothing; traded players; a return after a long absence; a missing box; the three sets; Holm and the rules; the freeze guard. One season of the plus-minus value is recomputed from the raw files by separate code.

## Reproduce

```powershell
python -m nba_win_estimator.player_value_study develop --data-dir <copy of data> --margins <Stage 10 cache> --output <new directory>
python -m nba_win_estimator.player_value_study final --data-dir <copy of data> --margins <Stage 10 cache> --freeze <develop output>/freeze.json --output <new directory>
```

## Outcome (30 December 2026)

No combination passes the primary rule, so no value is accepted; the test of A4 fails and the alternative core five is not recommended. Numbers: [Methodology](METHODOLOGY.md#player-value-and-absences-stage-22-not-proven-for-the-winner).

- **How the final stage ran.** The first attempt stopped after the scoring in memory, before it wrote or showed any score, because the local write guard refused to open the journal database of the private copy. By the rule of the marker the same freeze and the same code ran again, on a copy with equal hashes, and finished. 2025-26 cannot be scored again.
- **Suspicion check.** Rows beyond the limit appeared, mostly of the own model and of the set Tipoff, in the decision seasons and in 2025-26. The gain grows with what the set knows about the target game: for the plus-minus value in the own model −0.0035, −0.0077 and −0.0159 (Day before, Typed eight, Tipoff) on the decision seasons and −0.0085, −0.0147 and −0.0235 in 2025-26. Day before uses nothing of the target game and stays within the limit on both. So the size comes from knowing who plays and from a second view of team strength. The independent review found no leakage, and the plus-minus values of one season equal a separate calculation from the raw files. The A3 row of 2021-22 compares weights that were fitted when the own forms still equalled the ensemble.
