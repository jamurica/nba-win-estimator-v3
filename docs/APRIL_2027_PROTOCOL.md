# Protocol for April 2027: the gap and the first-quarter model on new games

Written and committed on 2 January 2027, before any game from 1 January 2027 was scored. It follows the [odds history study](ODDS_HISTORY_PROTOCOL.md), which ended twice with "not known". The games until 31 December 2026 are used up. This protocol says what is counted on the new ones, and what follows.

**Period.** The regular season from NBA date 1 January 2027 to its end on 11 April 2027, without games on neutral courts. Scored **once**, after it has ended. Until then nobody joins a result to a price of this period. What the app itself shows and counts every evening goes on and is no part of this.

## What the test is good for

I bet without tax only at Betclic, and the source of the prices does not have Betclic. At Fortuna and Superbet I pay 12% tax. So the test says **how far a gap to Pinnacle can be believed at all**. It does not say that I should bet at these two.

## Data

- **Prices:** the histories of Pinnacle, Fortuna and Superbet, downloaded once more in the first week after the regular season. They stay private: no price enters this repository, before or after the test.
- **Results, first-quarter scores and the features of our model:** the project's data after the last game.
- Start, close, main line, and the rule that a price from the start or later is never read: as in the [odds history study](ODDS_HISTORY_PROTOCOL.md#rules-of-time).
- The report names how many games have no history, no result or no forecast. Without a result for at least 90% of the games with prices, nothing is scored until the results are there.

## 1. The gap, in exactly one looser version

- **The rule** is that of [My bets](METHODOLOGY.md#my-bets-real-chance-stake-and-choice) with one change: **the whole gap counts** and not one third of it. Everything else stays: the main line, the start of at most one half, odds above 1.95 as 1.95, the reach of *d*, a large gap left out at its look, the bet five minutes after the look at the price of that moment, and at most one bet per game, market and bookmaker.
- **When:** at the five looks, 12, 6, 3 and 1 hour and 15 minutes before the start. No other version, no other time.
- **Fortuna and Superbet are counted apart.** Each has its own answer.
- **Two measures of equal weight,** both without tax:
  1. Pinnacle's fair chance of the side at its close, at my line, minus 1 / odds;
  2. the real result: the return per stake at the real odds.

  The close alone is not enough. A gap that is still there shows that Pinnacle did not move, not that it was right.

**Answer, for each bookmaker.** *Yes* when both means are above 0 and the corrected p is below 0.05. The p of a bookmaker is the larger one of its two measures, and Holm corrects over the two bookmakers. *No* when the upper end of the 95% interval of one of the two measures is below 0. Otherwise *not known*. With fewer than 30 bets that have both a close and a result, or fewer than eight dates, no test is made, and the answer is *not known*.

**What follows.** A change of the app needs both measures, so a *yes*. Even then nothing changes by itself: how much of a gap counts is decided afterwards, with a rule of its own. With *no* or *not known* the rule stays as it is.

**What can be seen.** The real result is very noisy, so *not known* is the likely answer:

| Bets at one bookmaker, as an example | Smallest mean by the close, 80% power | Smallest real return, 80% power |
|---:|---:|---:|
| 100 | 0.8 points | 27% |
| 200 | 0.6 points | 19% |
| 300 | 0.5 points | 15% |

Computed for a standard deviation of 3 percentage points and of 95% of the stake, one test at 5%, independent bets. The correction and games alike in one night make it harder.

## 2. The weight of our first-quarter forecast, and the grades

- **Forecast, line and weight** as in [H2 of the study](ODDS_HISTORY_PROTOCOL.md#h2-our-q1-model-beside-pinnacle): `w` in `points − line = w × (forecast − line)`, the total, home and away lines together, each divided by the spread of its errors. The same fixed ensemble, the same correction of the level, the same values of *d* and of the spreads.
- It is given **on the new games alone** and **together with the two old periods** (482 games of February to April 2026 and 432 of October to 21 December 2026). The games of 22 to 31 December had no result in the study. They belong to no period.
- **The return of the grades A and B** together, on Pinnacle's closing first-quarter lines at its real odds, without tax, on the new games alone. Beside it, as a description: the same with 12% tax, and on the lines of Fortuna and Superbet one hour before the start.
- **Check.** The two old periods are computed again with the new data. When one of their weights differs by more than 0.02 from the published one, the reason is found and written down before the new games are scored.

## 3. The decision that follows, fixed now

The first-quarter chances of the model for 2027/28 are **drawn to the line** when both are true:

1. the upper end of the 95% interval of the weight of **all periods together** is below 0.5;
2. the grades A and B do not reach a return of zero without tax: their mean return on the new games is below 0.

Then:

- The price of a first-quarter line uses `line + w × (forecast − line)`, as [Stage 10](METHODOLOGY.md#displayed-total-line-price-t2) did for the full-game total. `w` is the weight of all periods together, one for all three lines, never below 0 and never above 1.
- The old method with its grades is still computed and stored, and only counted in the background.
- It is built before October 2027. No forecast, price or grade of 2026–27 changes.

When one of the two is not true, the method stays, and the sentence beside the grades says what the new games showed.

**What is known already.** On the two old periods the first point holds: 0.07 [−0.18, 0.33]. The new games would need a weight of about 0.6 or more by themselves to change that. So the second point decides most of it. Until now the grades lost about 6%, no better than blind bets, which lose the bookmaker's margin. Grades without any skill would still reach zero in up to about one of five such periods by luck, and then nothing changes. That is accepted: the rule is fixed, and it is not read again with another limit.

## 4. Only described

- **Whether first quarters end below or above the line.** The mean difference with its interval, by month. No test, no answer, and no bet follows from it. The weight is given once more without the common level of each market, because a level that is wrong for months moves the plain weight.
- The result of the gap with 12% tax, and how many bets there were by market and look.

## Statistics

95% intervals from 2,000 resamples with seed 2027, once by NBA dates and once by blocks of seven days; the wider interval and the larger two-sided p count. Groups of fewer than ten bets are only counted. Play-in and playoffs are not in it.

## Order of work

1. In the first week after the regular season the maintainer downloads the histories with their own script, on an evening without other fetches. [Maintenance guide](MAINTENANCE_GUIDE.md#april-the-odds-histories)
2. The [code of the study](../src/nba_win_estimator/odds_history_study.py) gets this period. Its changes and tests are committed before a result is joined.
3. The period is scored once. Nothing is changed after the results.
4. Published are the answers of section 1 with their numbers, the weights and returns of section 2, and the decision. Prices stay private, and so do descriptions of how gaps come and go.

## Limits

- The close is Pinnacle's own, and the times are those at which the source noted a price.
- Three and a half months of two bookmakers are one part of one season.
- The forecast tested here is that of the fixed ensemble of April 2025, as in the study. The ensemble in use in 2027/28 may be another one. Its first-quarter forecast is made in the same way, so the weight is taken over.
- A weight between 0 and 0.5 cannot be told from either end with certainty. The decision is a rule for acting, not a proof.
