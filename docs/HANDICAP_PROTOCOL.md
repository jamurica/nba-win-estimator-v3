# Handicap protocol (Stage 16)

This is a research design, committed before any result is computed. One question: **does anything we can compute before a game help to choose the side that covers the handicap?** The answer decides whether a handicap estimator is built. A clear "no" is a good result.

- Research only. No forecast, price, grade, journal, export or app page changes.
- Nothing is added or changed after results are seen. Where the task left a choice open, this document takes the simplest defensible option ("Choice:").

**Words.** The *handicap* (also *line*) is written as the home margin it implies: +7.5 means that the home team gives 7.5 points. *Result* is the final home margin. The home side covers when result − line is above 0; at 0 the bet is a push and the stake comes back. *Return* is profit per 100 staked, pushes included as bets with profit 0. *Win rate* is won / (won + lost).

## Known before this commit

- The line beats the ensemble on the margin by 0.46 points of MAE in 2022-23 to 2024-25 and by 0.63 in 2025-26. The slope of (result − line) on (forecast − line) is not above 0, even when the model knows who played (Stage 8a). So the ensemble alone is not a candidate here.
- Dataset A, all games: the favourite covered 50.1%.
- Dataset B, without results: in 1,800 of 14,914 games one bookmaker's handicap differs from the median of the others by at least 1 point, in 425 by at least 2.
- Lines have no time stamps, and neither do the differences between bookmakers. **A gap may only mean that two lines were read at different times.**
- Break-even is 54.1% at 1.85 and 52.4% at 1.91.

Data quality and coverage were checked before this commit. No cover, winner, over or under was counted, and no line was compared with a result.

## Data

| | Dataset A | Dataset B |
|---|---|---|
| Source | Kaggle `cviaxmiwnptr/nba-betting-data-october-2007-to-june-2024`, version 4 | Kaggle `ehallmar/nba-historical-stats-and-betting-data` |
| Licence | CC0 1.0 | **not verified by the maintainer**; raw rows stay local, only code and aggregates are committed |
| Seasons used | 2007-08 to 2025-26 | 2006-07 to 2017-18 |
| Lines | one handicap and one total per game, source unknown; winner's odds to 16 January 2023; no handicap prices | handicap, total and winner's odds with prices from ten named bookmakers |

Archive of dataset B: SHA-256 `9f8546195539588c38c5bd71d2fb13de96db1da1359d6e8b311715853147b4dd`, extracted on 2026-12-27; the checksum of each file used is in `handicap_data.FILES`. Season *k* ends in year *k*.

**Cohort:** regular season, home venue, a handicap, and final scores that agree with a second source (dataset B's score table to 2017-18, the project's canonical history from 2018-19). 14 games with different scores are left out; one has no second source and stays. Neutral games before 2018-19 are a fixed list of 14 games abroad; each pair and date was found in the file.

| Season | 08 | 09 | 10 | 11 | 12 | 13 | 14 | 15 | 16 | 17 | 18 | 19 | 20 | 21 | 22 | 23 | 24 | 25 | 26 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Games, A | 1228 | 1228 | 1230 | 1227 | 990 | 1226 | 1227 | 1227 | 1228 | 1226 | 1227 | 1227 | 967 | 1080 | 1228 | 1228 | 1226 | 1225 | 1222 |

**What the checks of dataset B showed**

- `team_id` is always the visitor, so side 1 of a handicap is the visitor's and `price1` its price. `price1` of a total is the price of the over: a bookmaker with a higher total than the others charges less for it.
- Sportsbetting repeats BetOnline in every row. It is left out, so nine bookmakers remain. JustBet repeats Bookmaker in 84% of handicaps with prices; both stay.
- October games have no date and no lines. The scored seasons hold 8,100 games to 2014-15 and 3,490 from 2015-16.
- **Lines of both datasets on the same games** (A against the median of B): the same handicap in 72% to 84% of games of every season, mean difference 0.02 or less, at least 1 point apart in 0.5% to 4%. Totals: the same in 50% to 71%, at least 1 point apart in 2% to 9%.

### Wrong rows

Rules use lines and prices only, in this order. A wrong row is dropped before any median is taken.

| Rule | Handicaps | Totals |
|---|---|---|
| The two sides do not match | 53 | 72 |
| Impossible prices: the implied probabilities sum to less than 1.00 or more than 1.10 | 0 after the first rule | 0 after the first rule |
| Impossible total: outside 150 to 260 (mostly lines of one half) | – | 167 |
| Reversed sign: at least 3 points from the median of at least 2 others, and within 1.5 points of it with the sign turned | 65 | – |
| Contradicts the same bookmaker's winner's odds: chance of 60% or more for a team that receives points or plays at 0, or the implied handicap of Part B is at least 4 points away | 80 + 82 | – |

Of 109,779 handicap and 109,451 total rows. Most wrong rows are from 2006-07, which is never scored. Winner's odds that break the price rule count as missing.

**Gaps of 3 points or more** that survive are probably errors too. They stay in the main numbers, as the task asks, and every table of Part C is also given without them.

## Statistics

- **Bootstrap:** whole 14-day calendar blocks of the period's cohort, 2,000 resamples, seed 2027, 95% percentile intervals. All lines and bookmakers of a game stay together.
- **Development test:** the two-sided 95% interval. **Confirmation test:** one-sided at 5% (the 5th or 95th percentile of the same bootstrap).
- **Chance of a cover** from a shift *c* (expected result − line): the share of earlier errors *e* with *c* + *e* above 0. Errors enter with both signs, so that a shift of 0 gives exactly 50%, and each is spread evenly over ±0.5, because scores are whole numbers. It is the chance without a push.
- **Expected value** of a side: chance × decimal odds − 1. A push scales it but does not change its sign.

## Part A: a model that corrects the line

**Target:** result − line, dataset A. The model starts at the line and learns only a correction.

**Features, the same for both variants (18).** Everything comes from earlier NBA dates; all games of a date are described before any of them is used.

- For each team: days since its last game (at most 4; 4 for the first game of a season), back-to-back (yes or no), games in the last 7 days, travel in 1,000 km and time zones crossed since the last venue, as in M5b. Seattle is used for the club's 2007-08 season.
- Venue in Denver or Utah and a visitor from elsewhere, as in M5b.
- The line, its size, and whether the home team is the favourite (1, 0, or 0.5 at a line of 0).
- Phase of the season: mean games played by the two teams / 82.
- Elo margin − line. Elo uses only the scores of this file with FiveThirtyEight's published constants: start 1500, K 20, home advantage 100 (0 at a neutral venue), 75% kept between seasons, their margin multiplier, and 28 Elo points per point. Choice: fixed constants, so nothing is tuned.
- Each team's result − line, from its own side, over its last 10 games of the season: the sum divided by 10, so few games count little.

**Variants**

- **A1 ridge:** features standardised on the fitting seasons. The constant is penalised like any other weight, so a strong penalty gives back the line. Penalty 100, 1,000, 10,000 or 100,000.
- **A2 boosting:** scikit-learn `GradientBoostingRegressor`, squared error, start at 0, learning rate 0.03, half of the rows per tree, at least 200 games per leaf, seed 2027. Depth 1, 2 or 3; 25, 100 or 300 trees.

**Walk-forward.** 2007-08 only warms up Elo. For season *k* the settings are those with the lowest mean squared error over 2010-11 to *k − 1*, where each season *j* is forecast from a fit on 2008-09 to *j − 1* (ties: the simpler setting). The model is then fitted on 2008-09 to *k − 1*. The errors for the chance of a cover are the errors of those same earlier forecasts.

**Test:** log loss of the chance of a cover minus ln 2 (a coin), games without a push.

- **Development** 2012-13 to 2021-22. A variant passes if the 95% interval lies below 0 and its Holm-adjusted p for two variants is below 0.05.
- **Confirmation** 2022-23 to 2025-26. Scored once, only for the variant with the lower development log loss among those that pass, and only if one passes. It passes if the difference is below 0 at a one-sided 5% level. **If none passes, the code never scores it.**
- **Bets:** the better side when its expected value at 1.85 is above 0; 1.91 is shown too.

**Description, not used for selection:** cover rates in 2007-08 to 2021-22 against 50%, eight rows in one Holm family: the home side when only the home team, only the visitor, or both play back-to-back; the home side in Denver or Utah against a visitor from elsewhere; the favourite at 0.5 to 3, 3.5 to 6.5, 7 to 9.5 and 10 or more points. Choice: the confirmation seasons are left out, so that they stay unread if no variant passes.

## Part B: the winner's odds against the handicap

Within one bookmaker of dataset B:

1. Remove the margin from the winner's odds in proportion.
2. Turn the chance into a handicap with a rising curve (isotonic) from chance to **offered** handicap, fitted on that bookmaker's earlier seasons, the same for home and away. With fewer than 500 earlier rows, the curve of all bookmakers. Choice: fitted to lines and not to results, so it carries no result noise and *d* measures only how this pair of prices differs from the usual pair.
3. *d* = implied handicap − offered handicap.

**Primary test:** the slope of (result − line) on *d*, ordinary least squares with an intercept, all bookmakers pooled. It passes on development (2008-09 to 2014-15) if the 95% interval lies above 0, and on confirmation (2015-16 to 2017-18) if it is above 0 at a one-sided 5% level. A slope of 1 means that the winner's odds are right and the handicap is wrong; 0 means that *d* says nothing.

**Reported next to it, not deciding**

- **Price-adjusted slope.** A handicap at uneven prices (such as 1.80 against 2.05) already leans to one side, and *d* contains that. Here the offered line is first moved by (margin-free chance of the home side − 0.5) / 0.033, and the curve is fitted to such lines. If the primary slope passes and this one does not, the information sits in the handicap's own price.
- The slope with the margin removed by the power method, and with the rows that contradict the winner's odds.
- **Replication on dataset A,** 2018-19 to 16 January 2023, with a curve from its earlier seasons.
- **The opposite direction:** does the handicap correct the winner's odds? Slope of (home win − margin-free chance) on (chance implied by the handicap − margin-free chance), with the curve turned around.

**Bets.** Shift = *b* × *d*, with *b* the slope on all earlier seasons, held between 0 and 1. The bet is the side *d* points to when its expected value at that bookmaker's real price is above 0. One bet per game: the highest expected value, ties by the order of `handicap_data.BOOKS`. Choice: several bookmakers of one game are one opinion. Also shown: the same with *b* = 1, which takes *d* at face value; for dataset A at 1.85 and 1.91; and for the opposite direction on the winner's odds.

## Part C: a bookmaker that stands apart

Gap = a bookmaker's line − the median of the others (at least 3 others). The bet is the side the gap favours, **at that bookmaker's line and real price**: with a higher home margin than the others, the visitor; with a higher total, the under. Handicaps and full-game totals are separate markets.

**Primary:** gaps of at least 1 point, one bet per game (the largest gap, ties by the order of `BOOKS`), the seasons of Part B.

**Test:** the share of won bets minus the chance that the bookmaker's own prices give that side, margin removed. Choice: a bookmaker that stands apart often charges more for the better side. Beating 50% could then mean only that; beating the own price means that the others know something this quote does not show. The plain win rate is shown too.

- A market passes on development if the 95% interval lies above 0 and its Holm-adjusted p for two markets is below 0.05. It passes on confirmation if the difference is above 0 at a one-sided 5% level.
- Both must also hold without gaps of 3 points or more. Choice: otherwise data errors could pass the test.
- **A pass also needs this note: the gap may come from different reading times, so live pairs of lines must confirm it.**

Also shown, descriptively: gaps of at least 0.5, 1.5 and 2 points.

### How much of a gap is real

Fair line = own line + *t* × (other line − own line). *t* is the slope through 0 of (result − own line) on (other − own line).

- **Against the median of the others,** all bookmakers pooled, for each market and period, for all gaps and for gaps of at least 1 point, with and without gaps of 3 or more.
- **Two random bookmakers.** One random pair per game in random order, seed 2027. **This number is 0.5 by construction:** if the two are interchangeable, swapping them turns *t* into 1 − *t*, so the average is one half whatever the results are. The data can therefore only show whether *named* bookmakers differ. For that, *t* is given for each bookmaker against every other, and for each against Pinnacle, the one with the lowest margin.
- *t* = 0.5 is called right for the planned page unless the interval of such a named case excludes it.

### What one point is worth

Density = the share of games with |result − line| of at most 5 points, exactly 5 counting half, divided by 10. It says by how much one point of line changes the chance near the line. Also with 3 points instead of 5. For handicaps and totals of dataset A: all seasons, 2007-08 to 2011-12, 2012-13 to 2016-17, 2017-18 to 2021-22 and 2022-23 to 2025-26, and by size of the handicap and of the total. It does not say who covered, so it does not touch the confirmation of Part A.

## Part D: the present models, description only

With the saved season-ahead forecasts of Stage 10 (present ensemble), Stage 11 (with M5b as a fifth member) and Stage 8a (present ensemble plus the correction *Tipoff V3*, which knows who played), on the same games of 2022-23 to 2024-25 and 2025-26:

- the MAE of the margin against the line, with its interval;
- the best weight *w* in line + *w* × (forecast − line): the slope of (result − line) on (forecast − line).

The numbers must equal the tables of those stages where the games are the same. This part passes nothing.

## Decision rules

- **"Adds information":** the part passes its test on development and on confirmation.
- **"Worth building with grades":** in addition, its bets have a positive return on confirmation, and the 95% interval of the return over development and confirmation together lies above 0. Real prices where they exist, otherwise 1.85, with 1.91 shown.

**Suspicion check.** Before anything is reported, look for leakage and data errors if: the log loss of Part A is better than a coin by more than 0.003; any return has its interval above 0; or any win rate over at least 300 bets is above 55%. The search is shown in the report.

## What each part can find

Smallest true effect found in 80% of samples: 2.8 standard errors on development (two-sided 5%), 2.5 on confirmation (one-sided 5%). Computed from counts, lines and prices, with an assumed spread of result − line of 12 points for handicaps and 17.5 for totals.

| Part | Effect | Development | Confirmation |
|---|---|---|---|
| A | typical distance of the chance from 50% | 2.6 points (11,863 games); log loss 0.0013 | 3.6 points (4,901 games); 0.0025 |
| A | cover rate in a group of 2,000 / 6,000 games | 3.1 / 1.8 points | – |
| B | slope on *d* (*d* varies by only 0.36 to 0.42 points) | 0.67 | 0.85 |
| B | slope, replication on dataset A | 0.89 | – |
| C handicaps | win rate, gap of at least 1 point | 5.3 points (700 games) | 6.1 points (420 games) |
| C totals | the same | 3.3 points (1,790 games) | 3.9 points (1,018 games) |
| C | *t* against the median, all gaps, all scored seasons | 0.35 for either market | |
| C | return of the bets over both periods | 8.0 per 100 for handicaps, 5.0 for totals | |
| D | weight of the forecast | 0.18 | |

**Read a "no" with this table.** Break-even needs 1.2 points above 50% at Pinnacle's prices and 2.4 at most others, 4.1 at 1.85. A real but small edge, below these limits, can be missed. Part B can only see a *d* that is mostly true.

## Checks

- Synthetic tests: a planted effect is found and a zero effect is not; signs for home and away favourites; pushes; no use of the same or a later date; the join of dataset B; odds conversion; the confirmation of Part A stays closed without a pass.
- An independent reviewer without prior context recomputes the main numbers with own code. Confirmed findings are fixed and the study is rerun into a new directory; earlier runs are kept.
- The private data copy has the same checksums before and after.

## Corrections after the results (2026-12-27)

An independent reviewer recomputed the main numbers with own code and found no error in them. No rule, variant, threshold or period changed. The text above stays as it was committed.

- **Corrected code.** The Part B slope "with the rows that contradict the winner's odds" brought back only the 82 rows that are 4 points or more away, not the 80 on the wrong side. It now brings back both. This version is reported next to the primary test and decides nothing.
- **Two smallest effects were stated too low.** From the intervals of the run, the replication of Part B on dataset A can find a slope of 1.35, not 0.89, and *t* against the median 0.40 for handicaps and 0.43 for totals, not 0.35. The formula ignored that errors have fat tails and that games of the same days move together.
- **Details the text left open.** Elo also learns from playoff and neutral games. The form of a team uses every earlier game of the season with a line. The 14 games with different scores are not scored, but they still feed Elo and form. The flag for a win rate above 55% leaves out bets on the winner, whose odds are uneven.
- **What a "no" in Part A covers.** Both variants learn the mean of (result − line), while a cover depends on its median. Favourites by 0.5 to 6.5 points miss the line by 0.6 to 0.7 points on average, yet cover 50% to 51%. A model fitted directly to covers was not tested and is not added now.
- **Tests.** The reviewer planted 29 effective mistakes in copies of the code and the tests caught 17. Tests for the other 12 were added.

## Reproduce

```powershell
python -m nba_win_estimator.handicap_study --data-dir <copy of data> --dataset-b <folder with the extracted files> --stage8a <Stage 8a run> --stage10-cache <folder with G_k files> --stage11-cache <Stage 11 cache> --stage11 <Stage 11 run> --output <new directory> --workers 6
```
