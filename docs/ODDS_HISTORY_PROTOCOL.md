# Odds history protocol (Stage 24C)

Written on 2 January 2027, before any game result was joined to a price. Two questions are tested, the rest is description. An independent review on the same day led to corrections, also before any result was joined. They are listed at the [end](#corrections-before-scoring).

**Result.** Both questions ended as **not known**. The numbers stand in the [last section](#result).

**About this public version.** The protocol and the code were committed on the maintainer's computer before the scoring and came into this repository afterwards, in one piece. Three statements about the prices themselves were taken out: the usual odds of one bookmaker, how long a main line is closed, and the largest gap that had been seen. Rule, measures, periods and decisions are unchanged.

- **H1, the gap.** Does a side that the gap rule of [My bets](METHODOLOGY.md#my-bets-real-chance-stake-and-choice) takes at my bookmaker still have a higher chance than its odds need when Pinnacle closes?
- **H2, our Q1 model.** Does our first-quarter forecast add anything beside Pinnacle's first-quarter line?

Nothing here changes the app, a forecast, a price, a grade or a setting.

## What was known before this was written

The histories were read for their form, for the counts below and for the number of bets in October and November. All of it uses prices from before the start only. The distance between our forecasts and Pinnacle's closing Q1 line was computed for the power of H2. **No result of a game and no change of a price until the close had been looked at.**

An earlier study of ours had seen the results of the regular season 2025–26, and the program runs in 2026–27. The Q1 lines are new to all studies.

## Data

| Source | Use |
|---|---|
| Price histories of OddsPapi, downloaded until 1 January 2027, private | Every price change of Pinnacle, Fortuna and Superbet |
| Private copy of the project's data, up to 21 December 2026 | Results, first-quarter scores, features of our model |

1,097 finished games from 1 February to 31 December 2026. 8 have no history at the source and 5 an empty one. Pinnacle has prices for 1,084 games; in 2 of them (25 March 2026) the first one came 16 minutes after the planned start, so 1,082 count. Superbet has 505 games and Fortuna 502, all from 20 October 2026 on.

Games with a price before the start, by month:

| Bookmaker, market | Feb | Mar | Apr | May | Jun | Oct | Nov | Dec |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Finished games | 163 | 237 | 147 | 40 | 5 | 84 | 212 | 209 |
| Pinnacle, total | 155 | 229 | 147 | 40 | 5 | 84 | 212 | 209 |
| Pinnacle, Q1 total | 156 | 225 | 147 | 40 | 5 | 84 | 212 | 209 |
| Pinnacle, Q1 of one team | 83 | 196 | 147 | 40 | 5 | 84 | 212 | 209 |
| Superbet, each of the four markets | 0 | 0 | 0 | 0 | 0 | 84 | 212 | 209 |
| Fortuna, total | 0 | 0 | 0 | 0 | 0 | 81 | 71 | 209 |
| Fortuna, Q1 total | 0 | 0 | 0 | 0 | 0 | 81 | 70 | 209 |
| Fortuna, Q1 of one team | 0 | 0 | 0 | 0 | 0 | 76 | 97 | 209 |

Months are those of the start in UTC; three games of 31 December that began after midnight UTC stand in December.

**Missing results.** The copy ends on 21 December. The 71 games after it have prices and no result. The main measure of H1 needs none.

## Rules of time

- **Start.** The planned start, or the real one when that is earlier. A price from this moment or later is never read. In every game of the download the recorded real start is later than the planned one.
- **A price holds** until the next row of the same side. A line can be bet when both sides are open. A line that never had two sides is left out.
- **Close.** The rule of [Methodology](METHODOLOGY.md#closing-lines-from-a-source): the last prices of both sides before the start, at most 60 minutes old, with the lines that were open until the last minute. Pinnacle's chance at the close for another line than its own is taken from its nearest line and *d* per point.
- **Main line.** The open line whose two odds are closest to each other. The histories do not hold the mark of the main line that the live answer has. So the rule "nothing is compared while Pinnacle has its marked main line closed" cannot be repeated exactly. A check before the scoring showed that this hardly matters.

## H1: the gap

**The rule,** as in v5.9.1, for Fortuna and Superbet, each as "my" bookmaker:

- My line is my bookmaker's main line. Markets: total, Q1 total, Q1 home, Q1 away.
- `p_mine` and `p_pinnacle` are the chances of over from both odds, the margin taken out in proportion, Pinnacle's at my line. `gap = (p_pinnacle − p_mine) / d`.
- The shown chance is `min(0.5, chance of my odds) + d × min(2/3 × 1/2 × gap, reach)`. Moves from closing lines are 0.
- A side is taken when the shown chance times the odds, at most 1.95, is above 1. Pinnacle's nearest line must lie within the reach of *d*.
- **A gap of 3 points, or 1.5 in Q1, asks for a second look at both lines. Here such a market is left out at that look.** A later look counts again when the gap has become smaller. The number of bets that had such a gap at an earlier look is given beside the result.
- A grade A or B is not asked for. The question is the gap, and the table of the evening shows it without a grade.

**The bet** takes the price of the same line and side five minutes after the look, and only when it is open and still pays with the shown chance. At most one bet per game, market and bookmaker: that of the earliest of the looks 12, 6, 3 and 1 hour and 15 minutes before the start. "Any time" looks at every change of a price from 12 hours before the start on, and at the five looks, and takes the first bet that can be placed. Nobody can do that by hand; it is an upper limit.

**Main measure:** Pinnacle's fair chance of the side at the close, at my line, minus 1 / odds. The unit is one bet, both bookmakers and all markets together. Beside it: the real result with the real odds, without tax and with 12% (88% of the stake is played).

**Periods:** to 30 November 2026 a first look, 1 to 31 December the confirmation, scored once.

**Decision.** *Yes* when the mean is above 0 in both periods and the corrected p of December is below 0.05. *No* when the upper end of the 95% interval of December is below 0. Otherwise *not known*. Below 30 bets with a close in December, or with fewer than eight dates, no test is made, and p counts as 1. **Because the first period has no bet (below), "yes" cannot be reached here, whatever December shows.**

### H1 cannot be answered with this sample

From prices before the start alone, **the rule gives no bet at all in the 303 games of 20 October to 30 November**, at no looking time, and also none at any time. Nothing changes when a large gap counts after the second look.

The reason is arithmetic. At odds of 1.89 on both sides, as an example, a third of the gap has to be worth 2.9 percentage points. That needs 1.3 points in the Q1 of one team, 1.8 in the Q1 total and 4 in the total. From 1.5 points (3 in the total) on, the game is left out. So at these odds only gaps between 1.3 and 1.5 points in the Q1 of one team are left. Better odds need less: with 1.95 on both sides the three numbers are 0.6, 0.8 and 1.75 points.

- **Expected bets in December:** 0. With 0 in 303 games, the 95% limit is 1 bet in 100 games, so 2 in December.
- **What could be seen:** with 30 bets and a standard deviation of 3 percentage points, a mean of 1.5 points with 80% power. With the real result, 30 bets show only a return of 50% or more.

The rule is counted in both periods all the same, because "it never bets" is itself an answer that matters. What the gap is worth is then only described, below.

## H2: our Q1 model beside Pinnacle

- **Forecast.** B0, the league's Q1 share times the points of the ensemble `v40-ensemble-20250413-462ab9a096eaaffe`. Its parameters are fitted on games to 13 April 2025, before every game used here. Features and the league's share use earlier NBA dates only. The program's correction of the level is added as in its prices: the posterior `b_hat` from the medians of earlier seasons and the errors of the last 30 NBA dates before the game.
- **Line.** Pinnacle's fair Q1 line at the close: its main line plus (chance of over − 0.5) / *d*.
- **Weight.** `w` in `points − line = w × (forecast − line)`, by least squares without an intercept. The one test takes the total, home and away lines together, each divided by the spread of its errors (8.27 points for the total, 5.90 for a team, from `line_value.json`). `w = 0` means that our forecast adds nothing, 0.5 that both are equally useful.
- **Games.** Regular season at a home venue. Play-in and playoffs are described apart, because the model was made for the regular season.
- **Periods.** February to April 2026 first, then October to 21 December 2026, scored once.

**Decision.** *Yes* when w is above 0 in both periods and the corrected p of the second is below 0.05. *No* when the upper end of the 95% interval of the second period is below 0.25. This limit is a convention: at a weight of 0.25 a game in which we differ by two standard deviations gains 3 to 5 percentage points, little more than the margin of about 3 costs, and every other game less. Otherwise *not known*.

**What can be seen.** Our forecasts lie close to the line, so the sample says little about the weight:

| Period | Games | Distance to the line, standard deviation: total, home, away | Smallest weight seen with 80% power: total, home, away | The same with the doubled p |
|---|---:|---|---|---|
| February to April | 482, of one team 380 | 1.9, 1.4, 1.3 | 0.55, 0.61, 0.66 | 0.61, 0.67, 0.72 |
| October to 21 December | 432 | 1.7, 0.9, 1.0 | 0.66, 0.85, 0.77 | 0.72, 0.97, 0.88 |

All three lines together: about 0.6 in the second period, and about 0.67 with the doubled p that counts here, because H1 has no test. So **only a large weight can be found.** A weight of 0.2 to 0.5, which would matter, will probably end as *not known*.

Beside the test, without a verdict: the weight of each market, the weight without the correction of the level, and the weight with the mean of both sides taken out of each market. A level that is wrong for months, in our forecast and in the line, moves the plain weight and no resampling of dates shows it.

*d* and the spreads come from Q1 errors up to 13 December 2026, so games scored here are among them. They only scale the numbers.

## Statistics

- **Intervals:** 95%, 2,000 resamples, seed 2027, once with NBA dates and once with blocks of seven days as units. The wider interval and the larger two-sided p count. Blocks need at least eight of them; December has five, so there only dates are used.
- **Holm** over H1 and H2. An H1 without a test counts as p = 1, so the p of H2 is doubled.
- The p is slightly too small when whole nights or weeks go the same way. In made-up data with strong shifts, 7.6% instead of 5% fell below 0.05. A corrected p between 0.03 and 0.05 is called weak.
- Groups of fewer than ten bets are only counted. Their mean would say little and could give away a price.
- Regular season and playoffs are never mixed.

## Only described, no verdict

1. **Who moves first.** The fair line of each bookmaker each minute from 12 hours before the start. A move is a change by half a point or more within ten minutes, the next one at the earliest ten minutes later. Either the other bookmaker had already gone at least a quarter point the same way in these ten minutes, or the time is measured until it has gone half of the move, at most 60 minutes. A bookmaker without a line at the end of this hour counts as closed, not as one that does not follow. By market, bookmaker and time before the start, and in both directions.
2. **How often and how long.** Gaps of at least 0.5, 1.0 and 1.5 points at each look, the time until they fall below the limit, and the number per evening at each half hour of Polish time. A spell without a comparison, as when a line is closed, ends a gap only from five minutes on. A gap that lasts until the start is cut there, so the medians are lower limits.
3. **Who closes the gap.** For gaps of at least half a point at a look: the share of the gap that my bookmaker and that Pinnacle has gone by the close, by least squares through the origin. The rest stays open. Also the slope of the real points on the gap, the only number here that does not take Pinnacle as the truth.
4. **Lower limits.** The same rule with 1/3 (today), 1/2, 2/3 and the whole of the gap, with the large gaps left out and with them counted after the second look, at the looks and at any time, and with any of my bookmaker's lines instead of the main one (the line with the highest shown chance at the look). Bets, main measure and return. **Exploration:** several versions are compared on the same games, so the best one looks better than it is.
5. **Our grades** A and B on real Q1 lines, with the program's robust price at its usual odds of 1.85, settled at the real odds: on Pinnacle's closing lines, and on the lines of my bookmakers one hour before the start. The absolute error of our forecast beside that of the line. As a second version, the forecast with the offsets for missing core players. It knows who really played, so it stands for flags that were set without a mistake. Its offsets are fitted on games before 1 February 2026; only the medians of its earlier seasons, from which the level starts, were made with the offsets of today.
6. **Market strength:** not here.
7. **Players:** how many players, lines and games there are, and what is missing to know the names. No result.

## Limits

- Times are those at which the source noted a price. If it reads one bookmaker more slowly than another, a gap can exist only in the file. The five minutes before a bet help a little.
- The close is Pinnacle's own. That a gap is still there at the close shows that Pinnacle has not moved, not that it was right.
- Nothing here says how much could be staked, or whether an account would be limited.
- Two months of two bookmakers are one part of one season.
- The features of our model use box scores as revised later, which can make past forecasts slightly better.

## Corrections before scoring

An independent review of the first version and of the code, on 2 January 2027, led to these changes. No result had been joined to a price, and neither the rule, the main measures, the periods nor the decisions were changed.

- The row of the finished games left out the 8 games without a history.
- H1: a very large gap leaves the market out at that look only, as the code did; the text said "the game". Said openly: "yes" cannot be reached. Bets without a close do not count towards the 30.
- H1, "any time": tries again at the next change when a bet cannot be placed. Before, it could miss bets that the looks found. "Any line" chooses its line at the look and no longer knows whether it will still be open five minutes later.
- H2: the reason for the limit of 0.25 was wrong; the limit stays. The power with the doubled p and the weight without a common level were added.
- Descriptions: a line that closes for some seconds no longer ends a gap. A bookmaker that closes is no longer counted as one that never follows. The Polish clock is right in the night in which it is changed.
- The scoring of both periods together starts only after each of them was scored.

## Result

Scored on 2 January 2027, each period once. Nothing was changed after the results.

| Question | First period | Second period | Answer |
|---|---|---|---|
| **H1, the gap** | 0 bets at the five looks in 303 games | 0 bets at the five looks in 202 games | **Not known.** Without a bet there was nothing to measure, p = 1 |
| **H2, our Q1 model** | 482 games, weight 0.02 [−0.35, 0.39] | 432 games, weight 0.14 [−0.20, 0.48], corrected p = 0.83 | **Not known.** A "no" needed an upper end below 0.25 |

Both periods together give a weight of 0.07 [−0.18, 0.33]. A weight of 0 means that our forecast adds nothing to Pinnacle's line.

**Our grades on real lines** (a description): A and B lost about 6% of the stake on real closing Q1 lines without tax, no better than blind bets.

**What stays private.** The maintainer keeps the other descriptions of this protocol private: who moves first and how fast, how often and when gaps exist, who closes them, and the looser versions of the rule with their results. They are about the prices of bookmakers and not about the quality of this project's forecasts. So not every result of this study is public, and none of the private ones changes an answer above.

**What follows.** Nothing changes in the rule, the grades or their thresholds. The app says beside the Q1 grades that they did no better than blind bets on real lines. The next test, on games from 1 January 2027 on, has a [protocol of its own](APRIL_2027_PROTOCOL.md).
