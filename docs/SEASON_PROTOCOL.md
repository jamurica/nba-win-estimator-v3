# Season protocol (Stage 23, Part A)

This is a pre-registered research design, committed before any result is computed. It answers one question for the page *Season in View*: **which strength of a team gives the best expected number of final wins, and do its ranges hold?**

- No candidate, grid value, season, metric or rule is added or changed after results are seen.
- Where the task left a choice open, this document takes the most cautious simple option ("Choice:").
- Nothing here can show a betting edge. The page is information: no grade, no EV, no part of any forecast, price or strategy.

**What was seen before this commit:** the number of games per season and stage, the dates of the seasons, the reports of the earlier stages. No simulation was run and no error of final wins was computed.

## Data

- A private data copy, read offline. Nothing is downloaded. Season *k* ends in year *k*.
- 2018-19 to 2025-26: `daily_forecast.load_closed_history`. 2007-08 to 2017-18: the final scores of dataset A of [the market benchmark](MARKET_BENCHMARK_PROTOCOL.md). Neutral sites before 2018-19: `handicap_data.NEUTRAL`.
- Regular-season games only. The cup final is not in the standings and is left out, as in the NBA.
- Clubs that moved keep one identity (Seattle is OKC, New Jersey is BKN), as in the earlier stages.

| Seasons | Use |
|---|---|
| 2007-08 to 2012-13 | history: ratings and the first fits of M5b |
| 2013-14 to 2018-19 and 2021-22 | tuning, by CRPS |
| 2022-23 to 2024-25 | the decision, pooled |
| 2025-26 | scored once, after an independent review of the frozen code. It is reported and never used to choose |

**Shortened seasons** are 2011-12 (66 games from 25 December), 2019-20 (stopped in March, finished by 22 teams, 64 to 75 games) and 2020-21 (72 games from 22 December). Their own rule: their results feed the ratings and the fits of later seasons, but they are never replayed and never scored. A replay date means another thing in them, and in 2019-20 the number of games was not known in advance. 2012-13 has one cancelled game (Boston and Indiana played 81) and lies in the history.

## Replays

- Four dates per season: 1 December, 1 January, 1 February, 1 March. A replay uses only results of earlier dates.
- The remaining games are the season's own games from that date on, with home team and date. Choice: the calendar as it was finally played. A postponed game therefore stands on its later date, and in December the cup games of two teams are known a little early. Both are the same for every candidate.
- 10,000 simulations per replay, seed 2027.

## Candidates

Each candidate gives a strength per team **with an uncertainty that is drawn anew in every simulation, and that moves from week to week until the end**. Within a simulation the games are independent given the strengths.

| Name | Strength on the replay date | Chance of a home win, given the drawn strengths | Tuned |
|---|---|---|---|
| **Baseline** | share of wins drawn from Beta(W + *k*/2, L + *k*/2): today's win rate shrunk toward 50% | log odds of the home share − log odds of the away share + *c*, with *c* the log odds of the league's home wins in all earlier seasons; no *c* at a neutral site | *k* in 4, 8, 16, 24, 32, 48 |
| **Elo**, the simple one | the present Elo (K 20, home 100, carry-over 0.75, unchanged), plus a normal error with standard deviation *s* | the Elo formula | *s* in 0, 30, 60, 90 Elo points; weekly move *w* in 0, 5, 10, 15 |
| **M5b**, the dynamic strength | the filtered state of the [Stage 11](TEAM_STRENGTH_PROTOCOL.md) model with its full covariance, multiplied by *κ* | Φ(margin / √(2σ²(1 − r))), with the schedule effects of the remaining games; the strengths move by its own fitted daily variances | *κ* in 1, 1.5, 2, 3 |

- The baseline has no weekly move. Its Beta already is its uncertainty.
- Elo starts at 1500 in 2007-08 for the tuning seasons. For the decision and for 2025-26 it is the production Elo, which starts in 2018-19.
- M5b of a tuning season is fitted on all seasons from 2007-08 to the one before. For the decision and for 2025-26 it is fitted as in Stage 11 and in production, on 2018-19 to the season before (the packaged fits for 2024-25 and 2025-26).
- Schedule effects of a remaining game use the calendar only, never a result.

**Tuning:** the lowest mean CRPS of final wins over all teams and replays of the tuning seasons, for each candidate on its own. Ties go to the smaller value. An optimum at the edge of a grid is reported and the grid is not extended.

## Metrics

Per team and replay, on 30 teams × 4 dates per season:

- **MAE of final wins**: |mean of the simulated final wins − real final wins|. This is the decision metric. Root mean square error is reported.
- **Range**: the 10% and 90% quantile of the simulated final wins (inverted distribution function, both ends included). How often it held, next to the share of simulations inside it. Whole numbers make that share larger than 80%, so the fair comparison is between the two.
- **CRPS** of final wins.
- **Brier score of reaching the playoffs** (the last 16), only for seasons in the present format with the play-in: 2021-22 and later. In earlier seasons places were given in another way. As a comparison: a constant 16/30. That is a very low bar, above all on 1 March, and beating it is no evidence of good chances. The top 6 and places 7 to 10 are reported in the same way.
- The conference title and the title: one team a season, so no metric can judge them. They are not tested, and the page says so.

Intervals: 95% bootstrap over whole team-seasons (4 dates together), 5,000 resamples, seed 2027. With 90 team-seasons they are wide. They describe the result and are not part of the rule. Teams of one season are not independent, because one team's win is another's loss, so these intervals are probably too narrow.

## Rule

On the pooled MAE of final wins of 2022-23 to 2024-25:

1. Take the lower of Elo and M5b. If Elo is higher by at most 1%, take Elo.
2. If neither is lower than the baseline, show the baseline and say so on the page.
3. If the range of the chosen strength held more than 5 percentage points less often than its simulations promise, on the decision seasons, the page says how often it really held next to every range. No range is widened after the fact.

**Suspicion check.** A MAE below 60% of the baseline's, or a range that never fails, is investigated as a possible leak before anything is reported.

## The season itself

**Divisions and conferences** are the present ones, unchanged since 2004-05.

**Order in the conference**, from "Play-In and Playoff Tie-Break Procedures" on [nba.com/standings](https://www.nba.com/standings?Season=2025-26), read on 2026-12-30:

| Two teams | More than two teams |
|---|---|
| 1. games against each other | 1. division winner |
| 2. division winner | 2. games among the tied teams |
| 3. division record, if in the same division | 3. division record, if all are in the same division |
| 4. conference record | 4. conference record |
| 5. record against the teams of the own conference that can play in the postseason | 5. the same |
| 6. record against those of the other conference | – |
| 7. point difference | 6. point difference |

- Ties for the division are broken first, and that result counts only for who won the division.
- When a criterion separates only some of the tied teams, those still tied start again from the first criterion.
- Teams that can play in the postseason are those with one of the ten best records of their conference, ties for tenth place included.
- **Simplified:** the simulation has no scores, so the point difference is replaced by a random draw. The NBA uses one too, as the very last step. The check on finished seasons uses the real point difference.

**Postseason:** places 1 to 6 go to the playoffs. Play-in: 7 hosts 8, the winner is 7th; 9 hosts 10; the loser of the first game hosts the winner of the second, and the winner is 8th. Then best of seven, 2-2-1-1-1, bracket 1-8/4-5 and 2-7/3-6 without a new order, home court for the higher place. In the Finals it goes to the better record. A tie there is simplified: the games against each other, then a draw. No source of 2026 names a change for 2026-27.

**Check of the engine:** with the real results of every finished season from 2021-22 on, the computed places have to give the real play-in games, their hosts and all eight first-round pairs. This uses no forecast.

## Not in it

Injuries, trades, coaching changes and resting players before the playoffs. The page says so.

## Order of work

1. `develop`: tuning, the decision, the freeze file with the chosen values and hashes of the code and of the scores. No game of 2025-26 is used: the loader reads the file, and those games are dropped before any calculation.
2. An independent reviewer without prior context checks leakage, definitions and the rule. Confirmed findings are fixed and `develop` is rerun into a new directory; earlier runs are kept.
3. `holdout` refuses to run when the code differs from the freeze or when it was completed before. It repeats the decision scores and then scores 2025-26 once.

## Changes after the independent review, before any result

The review of 2026-12-30 looked at the code while the first `develop` was still fitting M5b. **No result of this study existed.** That first run was stopped after its fits; only the fits were kept, because they depend on nothing that was changed.

- The baseline's *c* now really comes from all earlier seasons in the decision seasons too. The code had used only 2018-19 onward.
- Rule 1 had an unclear corner: Elo within 1% of M5b, but not better than the baseline while M5b is. **Elo is preferred only when it beats the baseline itself; otherwise M5b is taken.**
- Both ends of a grid are reported. The code hash is taken before the first number and compared at the end. The freeze holds the fit for 2025-26 and more code files. One marker for all freezes stops a second holdout. The holdout runs the suspicion check too.

## Result

**2026-12-30. Neither strength beat the baseline, so the page shows the baseline and says so.** The second `develop` used the kept fits and the reviewed code. Nothing looked suspicious.

**Tuning** (7 seasons, 840 team dates): the baseline *k* = 8, Elo *s* = 60 with *w* = 15, M5b *κ* = 1. Elo's *w* and M5b's *κ* are at the edge of their grids (the highest and the lowest value). The grids were not extended. In the tuning seasons M5b (3.69 wins) and Elo (3.72) were better than the baseline (3.92).

**Decision**, 2022-23 to 2024-25, 360 team dates:

| | MAE of final wins (95%) | CRPS | Range held / promised | Brier, playoffs | Top 6 | Places 7 to 10 |
|---|---|---|---|---|---|---|
| **Baseline** | **3.69** (3.35 to 4.04) | 2.556 | 78.6% / 84.2% | 0.098 | 0.115 | 0.153 |
| Elo | 3.81 (3.45 to 4.21) | 2.634 | 80.0% / 84.0% | 0.097 | 0.115 | 0.152 |
| M5b | 3.78 (3.39 to 4.17) | 2.627 | 83.3% / 84.0% | 0.105 | 0.116 | 0.149 |
| Constant | – | – | – | 0.249 | 0.240 | 0.196 |

- Differences of the MAE: Elo − baseline +0.121 (−0.130 to +0.376), M5b − baseline +0.086 (−0.171 to +0.333), M5b − Elo −0.035 (−0.297 to +0.218). Every interval holds 0: the three are about equally good, and none is shown to be worse.
- Rule 1: Elo is 0.9% above M5b, so Elo would be the strength. Rule 2: neither is below the baseline, so **the baseline is shown**. Rule 3: its range held 5.6 points less often than promised, so **the page says it**.
- MAE by replay date, baseline / Elo / M5b: 1 December 5.04 / 5.43 / 5.26, 1 January 4.41 / 4.35 / 4.38, 1 February 3.09 / 3.18 / 3.30, 1 March 2.23 / 2.28 / 2.16.

**2025-26, scored once**, 120 team dates, never used to choose:

| | MAE of final wins (95%) | CRPS | Range held / promised | Brier, playoffs |
|---|---|---|---|---|
| **Baseline** | **4.07** (3.21 to 5.02) | 2.945 | 71.7% / 84.2% | 0.079 |
| Elo | 4.32 (3.37 to 5.37) | 3.103 | 74.2% / 84.2% | 0.094 |
| M5b | 4.10 (3.32 to 4.95) | 2.904 | 79.2% / 83.9% | 0.109 |

The order of the MAE is the same. The range of the baseline was again too narrow, and by more. It was not widened: a wider range chosen now would be fitted to these seasons.

**For later:** M5b's ranges held best in both parts. A rule that also counts the range is a new question for new seasons, not a change of this result.

## Stage 24B, 2027-01-02: strength from the market

Written and committed before any result of this part is computed by this code. The sections above stay as they are.

**The question:** does a strength from closing handicaps give a better expected number of final wins than the present one, the shrunk share of wins, and does its range hold at least as often?

**What was seen before.** A quick test by the maintainer outside this repository: a strength from the closing handicaps of the last 30 days missed the final wins by 3.54 on average and the share of wins by 3.80, over 14 seasons of 2008-09 to 2024-25 and the same four dates. It was better in 13 of 14, and in the last four only by 0.05 to 0.13. So the direction in the decision seasons is known, and this part is a repetition under fixed rules and not a blind test. The ranges were not looked at. Also seen: every result above, and how many games have a handicap (all but three of the regular season).

### Data

- The home margin that the handicap implies, from dataset A of the market benchmark: one line per game, source and time unknown. It is the only source of the decision seasons. Regular-season games only.
- Dataset B has Pinnacle's handicap for 2007-08 to 2017-18. Because the page would use Pinnacle, the support seasons are repeated with it where it has a correct row (`handicap_data.wrong_rows`). This is a description and decides nothing.
- Results, seasons, shortened seasons, neutral sites and replays as above. A replay uses only games of earlier dates.

### Candidates

| Name | Strength |
|---|---|
| **Baseline** | the present one, *k* = 8, unchanged. Its scores must repeat the result above exactly |
| **Market** | see below |
| **Mean of both** | half of the simulated seasons (5,000) come from each of the two, so every expected number is the mean of both |

**Market**, on date *D*:

1. Games of the season from *D* − 30 days to *D* − 1 with a handicap. Weight ½^(age / 30), the age in days.
2. Weighted least squares: handicap margin = strength of the home team − strength of the visitor + *h*, without *h* at a neutral site. One *h* for the window. The strengths sum to zero.
3. Fewer than 5 such games for any team: the present strength is used.
4. Chance of a home win = Φ(margin / σ). σ is the root mean square of (real margin − handicap margin) over the regular-season games of all earlier seasons of dataset A.
5. Uncertainty: a normal error with standard deviation *s*, drawn once per simulation and team, and a normal weekly move with standard deviation *w*. Tuned like Elo, by the lowest mean CRPS on the same seven tuning seasons: *s* in 0, 1, 2, 3, 4 points and *w* in 0, 0.5, 1, 1.5 points. Ties go to the smaller value; an optimum at the edge is reported and the grid is not extended.

### Rule

On 2022-23 to 2024-25, pooled:

1. A new strength is allowed when its MAE of final wins is lower than that of the baseline **and** its 80% range held in at least as large a share of the cases.
2. Of the allowed ones the lower MAE is taken. When none is allowed, the present strength stays.

The older seasons (2008-09 to 2021-22 without the shortened ones) are support: reported with the same settings, without a part in the rule. Seven of them were used for tuning. The 95% intervals over team-seasons are reported and are not part of the rule: the difference may well be within luck, and then the page says so.

**2025-26 is spent** and decides nothing. It is scored once, after an independent review of the code, and only reported.

**Suspicion check** as above: an MAE below 60% of the baseline's, or a range that never fails, is investigated first.

### On the page, if the rule allows it

- Live the handicaps are Pinnacle's: the closing price, else the last fetch before tipoff. A handicap typed by hand has no known bookmaker and is not used.
- While any team has fewer than 5 of them in the last 30 days, the page uses the present strength and says why. It shows which strength a saved day used.
- A handicap of a game with a missing star says something about that evening and not about the team. The page says so.

### Result

**2027-01-02. Both new strengths are allowed, and the mean of both is shown.** The baseline repeated every published number above. No game date fell back to the present strength and nothing looked suspicious.

**Tuning** (840 team dates): *s* = 2 points and *w* = 1 point per week. Neither is at an edge, and the optimum is flat: *s* = 3 with *w* = 0 is almost as good.

**Decision**, 2022-23 to 2024-25, 360 team dates:

| | MAE of final wins | Against the baseline (95%) | CRPS | Range held / promised | Brier, playoffs | Top 6 | Places 7 to 10 |
|---|---|---|---|---|---|---|---|
| Baseline | 3.69 | | 2.556 | 78.6% / 84.2% | 0.098 | 0.115 | 0.153 |
| Market | 3.58 | −0.11 (−0.38 to +0.15) | 2.464 | 85.0% / 84.1% | 0.105 | 0.115 | 0.147 |
| **Mean of both** | **3.50** | −0.19 (−0.32 to −0.05) | 2.422 | 86.1% / 84.1% | 0.098 | 0.112 | 0.148 |

- MAE by date, baseline / market / mean: 1 December 5.04 / 4.92 / 4.74, 1 January 4.41 / 4.11 / 4.10, 1 February 3.09 / 3.01 / 2.98, 1 March 2.23 / 2.28 / 2.20. The gain is largest early in a season.
- The mean was better in each of the three seasons, by 0.17 to 0.20 wins.

**Support**, 11 older seasons, 1,320 team dates: baseline 3.84, market 3.52 (−0.48 to −0.17 against the baseline), mean 3.59 (−0.34 to −0.17). In the nine seasons with Pinnacle's own handicaps: market −0.34 (−0.52 to −0.17), mean −0.27 (−0.37 to −0.18). There the market alone was the best, in the decision seasons the mean.

**2025-26, scored once** after the review, 120 team dates, without a part in the choice: baseline 4.07, market 4.03 (−0.70 to +0.58), **mean 3.98** (−0.42 to +0.23). The ranges held in 71.7%, 75.8% and **77.5%** of cases with 84% promised. The order is the same; the gain is half of that in the decision seasons, and the ranges were too narrow again. No fallbacks.

**How to read it.** The gain is small, about a fifth of a win. The direction was known before the test, the decision seasons had been used in Stage 23 already, and the teams of one season depend on each other, so the intervals are rather too narrow. This is a choice by a rule and not a proof.

**The independent review** repeated the numbers with its own simulator and its own least squares and found nothing that changes a result. Worth knowing:

- σ comes from all earlier seasons and was 12.2 to 12.3 in the decision seasons; the real spread around the handicaps was 12.5 to 13.6 in them. The chances are slightly too sharp. Nothing was changed.
- The expected number of the mean uses half of the seasons of each strength, so it differs from the exact average of the two rows by up to 0.16 wins, which is the noise of the simulation.
- Dataset B still holds one row with a wrong sign that `handicap_data.wrong_rows` misses (4 February 2017). It is in the support with Pinnacle only, and its effect there is below 0.01.

**Live settings:** *s* = 2, *w* = 1 and, by the same rule, σ = 12.43 from all seasons before 2026-27.

## Tests

Synthetic data only: a league with known strengths; two-way and multi-way ties for every criterion; a partly broken tie; a team that has already qualified or is out; the play-in and the bracket; results from the replay date on never change a forecast; a missing schedule; two runs on one date.

## Reproduce

```powershell
python -m nba_win_estimator.season_study develop --data-dir <copy of data> --output <new directory>
python -m nba_win_estimator.season_study holdout --data-dir <copy of data> --freeze <develop output>/freeze.json --output <new directory>
```

Stage 24B, with the files of dataset B for the support:

```powershell
python -m nba_win_estimator.season_market_study develop --data-dir <copy of data> --dataset-b <copy of dataset B> --output <new directory>
```
