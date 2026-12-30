# Matchups protocol (Stage 20)

This is a pre-registered research design, committed before any result is computed. It answers three questions for the Matchups page:

- **A1.** Does it help to know how an opponent defends each position, beyond how it defends overall?
- **A2.** Which player forecast should the page show, and for which statistics may it show a range?
- **A3.** How likely is a blowout, and what does an expected blowout do to starters?

Rules for the whole document:

- No variant, threshold, grid value or season is added or changed after results are seen.
- Where the task left a choice open, this document takes the most cautious simple option ("Choice:").
- Definitions not repeated here are those of [the player props protocol](PLAYER_PROPS_PROTOCOL.md) (Stage 8b, "8b") and of [its second part](PLAYER_PROPS_SHAPE_PROTOCOL.md) ("8b-A2").
- There are no historical player lines in this project. Nothing here can show a betting edge, and no result is described as one.

## What was seen before this commit

**No position factor, displayed percentage, new range or blowout chance was computed on this project's data.** Seen were:

- position labels, completeness of steals and blocks, number of spreads and of season-ahead forecasts per season, and running times;
- all reports of the earlier stages. Two of their results matter here. V3 is already known to have a lower CRPS than V1 on both development and 2025-26, so A2 is partly known. The 80% interval of 8b is known to cover 83% (points), 87% (rebounds) and 90% (assists);
- a planning study by the maintainer on other data (Kaggle player boxes, 2014-15 to 2017-18, about 68,500 appearances of 15 or more minutes, actual minutes known). It found a gain in mean absolute error from the opponent overall of 0.0104 PTS, 0.0057 REB, 0.0051 AST and 0.0016 3PM, and a further gain from the position of 0.0031 PTS (0.0012 to 0.0049), 0.0009 REB, none for AST and 0.0003 3PM. Raw position tables made the forecasts worse. **This is the hypothesis to confirm, not a result.**

## Seasons, and what they were used for before

Season *k* ends in year *k*.

| Seasons | Use here | Used earlier |
|---|---|---|
| 2018-19 | history only | history in 8b |
| 2019-20 to 2021-22 | tuning | tuning of the same player models in 8b |
| 2022-23 to 2024-25 | development, pooled for every decision | development in 8b, 8b-A2 and most team stages (2, 3, 4, 8a, 10, 11, 12, 16) |
| 2025-26 | scored once after everything is frozen | scored for V1, V2 and V3 in 8b and 8b-A2; a reused holdout for team margins in the team stages |
| 2026-27 to the end of the data copy | report only | clean test of P(over) in 8b-A2 |

So 2025-26 is new for the position factor and for the new range, but **not** a clean holdout for the player models or the margin.

## Data

- Player boxes, game list and 2026-27 catalogue: as in 8b and 8b-A2, from a private copy, read offline. Nothing is downloaded.
- Steals and blocks come from the same player boxes.
- Season-ahead margins of the present ensemble: the cache G_k of [Stage 10](RECALIBRATION_PROTOCOL.md) for 2020-21 to 2025-26. Every final score in it must equal the game list, otherwise the study stops.
- Market spread: dataset A of [the market benchmark](MARKET_BENCHMARK_PROTOCOL.md) (CC0), one line of unknown time per game.
- 2026-27 margins: the forecasts of the journal issued before tipoff.

## Targets

| Statistic | Role |
|---|---|
| PTS, REB, AST | primary |
| 3PM, STOCKS (steals + blocks of one player added together) | secondary |

**Rows and models** are those of 8b: a player who appears, with at least 10 earlier appearances and at least 20 expected minutes, in a regular-season game at a home venue. Every forecast is conditional on appearing. A known absence is defined as in 8b-A2. In the rows, STOCKS takes the place of PRA, which is not needed here. All other numbers must equal those of 8b-A2; the study checks this and stops otherwise.

The settings of PTS, REB, AST and 3PM are the frozen ones of 8b. The settings of STOCKS (half-lives, constants, boosting) are tuned with the grids and the rule of 8b on 2019-20 to 2021-22.

**Positions.** G, F and C from the ESPN label of the player's latest earlier appearance: C when the label contains C, G when it ends in G, F otherwise. A player without a label counts only toward the opponent's overall factor and gets that factor.

## A1. Defence by position

### Definition

For opponent *d*, position *g* and statistic *S*, over all valid boxes of season *k* before the date:

- **A** = what players of position *g* produced against *d*.
- **E** = what they were expected to produce: the sum of m · (q/λ_q) · r. Here m is the minutes really played in that earlier game, q/λ_q its pace against the league, and r the player's V1 rate **as it stood before that game**.

So a team that met weak centres is not taken for a good defence against centres. The factors, with A and E summed over all positions for the overall one:

- overall: O* = (A + n₁) / (E + n₁), shrunk toward 1;
- position: F = (A_g + n₂·O*) / (E_g + n₂), shrunk toward O*.

n₁ and n₂ are in expected units of the statistic.

### Compared forecasts

All have the mean M · r · P · X, with M, r and P of V1, on the same player-games and without absences:

| Name | X |
|---|---|
| No opponent | 1 |
| Overall V1 | the opponent factor of V1 in 8b (per possession, not adjusted for who played) |
| Overall adjusted | O* |
| Position | F |
| Raw position table, as a warning only | *S* per game allowed to position *g*, over the league's *S* per game of that position, without any shrinkage; 1 before the first game |

Each forecast has its own negative binomial a and b, fitted on its own forecasts of 2020-21 to *k − 1*.

### Tuning, on 2019-20 to 2021-22 only

First n₁ for O*, then n₂ for F with n₁ fixed. Criterion: pooled mean CRPS, as in 8b. Both grids are a base value times ¼, ½, 1, 2 or 4. An optimum at an edge is reported and the grid is not extended.

| Base | PTS | REB | AST | 3PM | STOCKS |
|---|---|---|---|---|---|
| n₁ | 500 | 500 | 200 | 100 | 100 |
| n₂ | 2000 | 2000 | 1000 | 500 | 500 |

The bases of PTS, REB, AST and the 500 of 3PM are the maintainer's. Choice: the other three are about as many games as those of AST.

### Rule, per statistic

Test statistic: CRPS of Position minus CRPS of the other forecast, averaged over the player-games of pooled development, with the 95% interval and two-sided p of 8b (14-day blocks, 2,000 resamples, seed 2027).

The position factor is **used** for a statistic when all of these hold:

1. against **Overall V1** and against **Overall adjusted** the interval lies entirely below 0. Choice: the first is the forecast in use; the second is the same formula without the position, so a pass cannot come from a better overall factor alone;
2. for PTS, REB and AST: Holm p below 0.05 over these three, on the larger of the two p values;
3. in 2025-26 neither of the two mean differences is above 0.

3PM and STOCKS need 1 and 3 on their own and are marked as secondary.

Where the factor is used, every row of that column shows F and the whole team shows O*. **Otherwise all positions and the whole team show the factor of V1.**

### What it is worth

For Position against Overall adjusted and for Overall V1 against No opponent, in units of the statistic: the mean and the 95th percentile of the change in the forecast, and the gain in mean absolute error of the mean forecast. The second is also given with the actual minutes, to compare with the planning study. The effect is expected to be small.

### Is the displayed percentage honest?

The page shows the change against **a normal game of the player's team**: its own usual pace and an average opponent.

displayed = (P / P_own) · X − 1, with P_own the shrunk pace of the own team over the league's, and X the factor the rule chose.

The normal game is N = M · r · P_own. On development, each statistic on its own:

- player-games are grouped by displayed percentage with limits at −8, −5, −3, −1, 1, 3, 5 and 8, and the sum of the actual statistic over the sum of N, minus 1, stands next to the mean displayed percentage;
- slope b of (actual / N) on the displayed percentage, weighted by N, with an intercept and a block interval. b = 1 is perfect. The intercept holds the general level error of V1, which is no matchup effect.

**Reading:** honest when the interval of b contains 1 or b is between 0.75 and 1.25. Otherwise the page says in one sentence how much of the displayed change was seen. The numbers are not rescaled.

## A2. Which player forecast

Compared with known absences (definition of 8b-A2), on the five statistics:

1. **V1p**: V1 with the position factor where the development part of A1 (points 1 and 2) accepts it, otherwise V1;
2. **V3**: as in 8b;
3. **V3p**: V3 with the factor F as one more input, for the statistics where A1 accepts it. Elsewhere it equals V3.

**Choice of one model for all statistics,** on pooled development: the best is the lowest mean over PTS, REB and AST of CRPS relative to V1p. If a simpler one (in the order above) has a CRPS at most 0.3% higher than the best for all three, the simplest such one is taken. If 2025-26 then rejects the position factor for a statistic, that statistic uses the model without it.

**Expected minutes** on the page are M₂ of 8b, which moves the minutes of absent teammates.

**Lineup when nothing is typed.** The study knows who was absent; the page may not. Two assumptions are compared on development with the chosen model: *usual* (every teammate plays as often as in the reference games, so all absence inputs are 0) and *last game* (a teammate plays when he appeared in the team's last game). The one with the lower mean relative CRPS over PTS, REB and AST becomes the default. Its CRPS next to that with known absences shows what typing statuses is worth.

### The range

**Handling of whole numbers, fixed now.** The page can show only whole numbers, and the usual interval from the 10% to the 90% quantile covers more than 80% because the end values count in full. So the displayed range is the one of four candidates whose forecast probability is **closest to 80%**: with *l* and *h* the 10% and 90% quantiles, the ranges [l, h], [l+1, h], [l, h−1] and [l+1, h−1], as far as they are not empty. Ties go to the wider one, then to the one with the lower start. What is displayed is exactly what is tested, and no correction is added. The test uses the known absences; the same table for the default lineup is reported next to it.

- Reported: how often the range holds, overall and by fifths of the forecast (limits from development), on development and 2025-26. Next to it the same for the usual interval.
- **Rule:** the page shows a range for a statistic only when it held in 77% to 83% of the 2025-26 player-games. Otherwise only the forecast is shown.

## A3. Blowouts

A blowout is a final margin of 15 or more, or 20 or more, either way, overtime included. Games: regular season, home venue, complete ensemble forecast.

### (a) The chance

- Chance = share of the ensemble's own stored margin errors *e* for which |margin forecast + *e*| reaches the limit, with half a game added to both outcomes, as the win probability does. The simulated margin is rounded to a whole number first, because final margins are whole numbers. Season *k* uses only what the emulated ensemble of season *k* had stored before it. Nothing is tuned.
- Comparison: a constant chance, the league's share of such games in all earlier seasons from 2018-19.
- Reported: ten bins of the forecast chance with the real share, mean chance next to the real share, Brier score and log loss.
- **Rule, per limit:** the chance is shown when, on development, its log loss is below that of the constant with a 95% block interval entirely below 0 and the mean chance is within 2 percentage points of the real share, and when in 2025-26 the log loss is not higher and the mean chance is within 4 points (about three standard errors of one season). Otherwise the page shows the league's share.

### (b) The bookmaker and our margin

On games with a spread, for **starters**: players who started at least half of their last 10 appearances. Choice: known before the game, unlike the actual lineup.

- *Expects a blowout* means a margin of 12.5 or more in either direction.
- Four cases: both, only the bookmaker, only our model, neither.
- As a number: difference = |spread| − our margin in the direction of the spread's favourite. A spread of 0 names no favourite: the difference is 0 and its players count neither as the favourite's nor as the underdog's.
- For each case, count of games and player-games, and the mean of actual minus forecast with a block interval, for minutes (forecast M₂), PTS, REB and AST (forecast of the model chosen in A2). For the difference: the slope per 5 points. All out-of-sample forecasts of 2020-21 to 2024-25 are used, 2025-26 is shown apart. Fewer than 8 blocks give no interval.
- Also shown, as description of what really happens: the same means for games that ended by less than 15, 15 or more, and 20 or more points, and for starters of the favourite and of the underdog.

**Use in the forecast.** Two corrections of the chosen forecast, for starters only: μ · exp(Σ c·x), with x centred on the fitting seasons and separate terms for the favourite and the underdog.

- **B1:** x = |our margin|. This one could be used by the app.
- **B2:** x = |spread| and the difference. The app has no spread, so it could only be information.

The coefficients c are a Poisson fit on the forecasts of 2020-21 to *k − 1*; a and b stay those of the uncorrected forecast. A correction is used for a statistic when its CRPS on starters is lower on development with an interval entirely below 0 and a Holm p below 0.05 over the six comparisons, and 2025-26 does not point the other way. Otherwise blowouts are information on the page and never move a player forecast.

## Order of work

1. `develop` uses no game after 2024-25 (the bookmaker's spreads are one file for all seasons; later rows are dropped as soon as it is read), repeats the V3 forecasts of 8b-A2, applies the rules and writes a freeze file with the settings and hashes of the code and of the scores.
2. An independent reviewer without prior context checks leakage, definitions and the rules. Confirmed findings are fixed and `develop` is rerun into a new directory; earlier runs are kept.
3. `holdout` refuses to run when the code differs from the freeze or when it was completed before. It reproduces the development scores, then scores 2025-26 once and adds 2026-27 as a report.

**Suspicion checks.** A position gain above 1% of CRPS, or a correction in A3 above 1%, is investigated as a possible leak before anything is reported.

## Tests

Synthetic data only: target-game minutes and statistics never change a feature; games of one date do not see each other; rates in E are those before the game; trades; a missing position; an opponent without games; the factors of a planted weak defence against one position; the choice of the range; the rules at their limits; the guard of the holdout.

## Reading my player lines after the season

Fixed now, before any line is entered. The page stores lines typed by the maintainer and shows them next to the forecast, without a grade, an expected value, a chance of over or a side.

- **Question:** does the closing line move toward our forecast?
- **Pair:** one line with a closing line, for a player who played, whose forecast was saved before the line was typed. The forecast is the last one saved before that moment. The line is its first entry; a corrected line starts again with the time of the correction. A player who did not play is void and forms no pair.
- **Value:** movement = closing line − line when the forecast is above the line, line − closing line when it is below. Divided by the forecast's standard deviation, so that points and assists can be read together. A forecast equal to the line is counted, not scored.
- **Reading:** the rule of Evaluation (`closing_lines.reading_interval`): the wider of two two-sided 99% intervals of the mean, by NBA dates and by 14-day blocks, with at least 20 dates and 3 blocks. It is made at 100, 200, 300… pairs in the order of their closing lines and stays until the next one. **The first reading is at 100 pairs.** Per statistic only as a description.
- "The closing line moves toward our forecast" is said only when the interval lies above 0. That would justify a new protocol for a betting rule. **Before that there is no betting rule.**

## Reproduce

```powershell
python -m nba_win_estimator.matchups_study develop --data-dir <copy of data> --props-freeze <8b freeze.json> --props-a2 <8b-A2 develop output> --margins <folder with G_k files> --cache <directory> --output <new directory>
python -m nba_win_estimator.matchups_study holdout --data-dir <copy of data> --props-freeze <8b freeze.json> --props-a2 <8b-A2 develop output> --margins <folder with G_k files> --cache <directory> --freeze <develop output>/freeze.json --output <new directory>
```

## Changes after the independent review, before 2025-26 was scored

The review of the first development run found no leakage and no error that changes a decision. These points were changed on 2026-12-29 and development was run again. No rule, grid or limit changed.

- The freeze also holds a hash of the ensemble's margins and of the spreads up to 2024-25, and `holdout` checks it. Two more modules belong to the hashed code.
- The blowout table also gives the starters of the favourite and of the underdog as a whole, which this protocol asked for. The treatment of a spread of 0 is now written down (32 games).
- How often the ranges hold with the default lineup is reported.
- The constants a and b for 2026-27 are written to the output, because the page needs them.

Two cautions for reading the results. The adjusted opponent factor and the position factor lie about 0.8% below 1 on average for points, and V1 is slightly too high for points, so part of their lower mean absolute error is only a lower level; only the two comparisons named in A1 describe an effect. The two blowout limits are tested without a correction for looking twice.

## Result

2025-26 was scored once, on 2026-12-29, with the frozen code and settings. The development scores were reproduced first.

| Question | Development | 2025-26 | Decision |
|---|---|---|---|
| Position factor: PTS, REB, AST, 3PM, steals + blocks | No statistic passes | Nothing to confirm | Not used; every position shows the factor of the opponent overall |
| Player forecast | V3, with known absences | – | V3; without typed statuses the players of the last game |
| 80% range | – | Held in 80.3% to 81.7% | Shown for all five statistics |
| Chance of 15 or more | Interval reaches +0.0009 | – | The league's share |
| Chance of 20 or more | Passes | Passes | Shown |
| Correction for blowouts, B1 and B2 | None passes | – | Not used |

Numbers: [Methodology](METHODOLOGY.md#matchups-stage-20-information-only). No suspicion check was triggered.

## Addition of 2026-12-30 (Stage 23, Part G): the blowout from the handicap

Committed before any result of this part was computed. The rules above stay as they are.

**Why.** The page shows the league's share for 15 or more, the same for every game, and our own chance for 20 or more. For a big favourite the two do not fit together. The bookmaker's handicap may say more.

**What was seen before this commit.** The maintainer's first check on the same local data, given with the task: with a handicap of 12.5 to 15 the favourite won by 15 or more in 44% of games and by 20 or more in 29%; from 15.5 to 18 in 57% and 41%; up to 3 points in 14% and 7%; favourites of 12.5 to 15 points covered in 48.6%. A plain Elo margin added nothing beside the handicap: −0.008 (± 0.012) for 15 points and −0.013 (± 0.014) for 20, on 21,575 games of 2008-09 to 2025-26. So the direction of the result is expected, and these seasons are not untouched. No log loss, no fit and no comparison was computed.

### Data and seasons

- Dataset A: one handicap of unknown time per game, called the closing handicap in the task. Regular season, home venue, with a handicap, the final score equal to the game list where there is one.
- *h* = the points the favourite gives, 0 or more. A handicap of 0 has no favourite: such a game counts for "any team", and the home team takes the favourite's place in the formula.
- Tuning 2015-16 to 2021-22, decision 2022-23 to 2024-25, 2025-26 scored once.

### The chance

Margin of the favourite = *a* + *b*·*h* + a normal error with standard deviation *s*, fitted by least squares on the last *N* seasons before the scored one. *N* is 3, 5 or 8, chosen by the lowest log loss on the tuning seasons, summed over the four events below; ties go to the smaller one. Final margins are whole numbers, so "15 or more" starts at 14.5.

Events: the favourite wins by 15 or more, by 20 or more; any team wins by 15 or more, by 20 or more. All four come from one distribution, so they always fit together.

### Compared with

1. the league's share of the same event in the same *N* seasons, for the favourite over the games with a favourite;
2. our present chance: the method of A3 with the ensemble's own stored margin errors, for the favourite's side with the errors of that side.

### Rule

On the games of 2022-23 to 2024-25 that have a handicap and a complete ensemble forecast: difference of log loss, 95% interval of 14-day blocks (2,000 resamples, seed 2027).

- A limit **passes** when the handicap is better than both comparisons with an interval entirely below 0, for the favourite and for any team.
- The page must show two chances that fit together. **So the handicap is used only when both limits pass.** 2025-26 is reported. If the handicap is worse there than one of the comparisons in the mean, it is not used either.
- Without a typed handicap both chances are the league's share. A3 did not accept our margin for 15 points, that decision stands, and mixing the two methods is what this part repairs.
- For 2026-27 the page uses *a*, *b* and *s* of the last *N* seasons including 2025-26, committed as constants, with the share of games by size of the handicap from the same seasons.

### Does our margin add anything?

For favourites only, on the games of the decision seasons in which the ensemble's margin toward the favourite is larger than the handicap: logistic regression of the event on a constant, *h* and *d* = our margin − *h*, once for 15 and once for 20 points. The coefficient of *d* with a 95% interval of 14-day blocks. It **adds something** only when the interval lies entirely above 0, for both limits. Then nothing is built: the finding is reported as an open decision. Otherwise the page shows the difference as a fact without a changed chance.

### Also described

The share of games by size of the handicap, how often the favourite covered, and the real share of both events by groups of *h* (0 to 3, 3.5 to 7, 7.5 to 12, 12.5 to 15, 15.5 to 18, 18.5 or more). Player forecasts do not change: A3 found no correction that helps.

**Added after the independent review of 2026-12-30** (the decision seasons had been computed, 2025-26 had not). Nothing in the formula or the rule changed.

- The mean chance against what happened is reported with an interval, because the review found the chances about 2 to 3 percentage points too high on average. The normal shape causes it: the real errors have a narrower middle and longer tails. A better shape would be a new design, with its own protocol.
- "Adds something" is a weak test: 744 games, and an interval wide enough to miss a moderate effect. A "no" therefore reads "no sign that it adds something".
- *N* = 3 is the lowest value of its grid, and its lead over 5 and 8 is tiny.

**Suspicion check.** A gain above 0.05 in log loss against the league's share is examined before it is reported.

### Result

`develop` on 2026-12-30, repeated without a difference after the review; 2025-26 scored once on the same day. *N* = 3 seasons.

Difference of log loss, handicap minus the comparison, with the 95% interval:

| Event | against the league's share, 2022-23 to 2024-25 | against our present chance | 2025-26, league / ours |
|---|---|---|---|
| favourite by 15 or more | −0.028 [−0.040, −0.018] | −0.014 [−0.022, −0.008] | −0.048 / −0.028 |
| favourite by 20 or more | −0.027 [−0.039, −0.018] | −0.015 [−0.021, −0.010] | −0.039 / −0.027 |
| any team by 15 or more | −0.010 [−0.019, −0.003] | −0.006 [−0.011, −0.001] | −0.027 / −0.012 |
| any team by 20 or more | −0.015 [−0.024, −0.008] | −0.009 [−0.014, −0.005] | −0.026 / −0.014 |

**Both limits pass, and 2025-26 agrees: the page uses the typed handicap.**

- **Level.** On 3,673 games of the decision seasons the mean chance was too high: 27.4% against 24.5% real for the favourite by 15 (real minus predicted −2.9 points, −4.0 to −1.7) and 16.9% against 15.4% by 20 (−1.6, −2.6 to −0.6). On 1,222 games of 2025-26 it was right: 29.7% and 29.6%, 18.9% and 19.1%. The page says so.
- **Our larger margin.** Coefficient of the difference beside the handicap, 744 games: −0.145 (−0.363 to +0.026) for 15 and −0.169 (−0.422 to +0.036) for 20. In 2025-26, 314 games: −0.053 (−0.155 to +0.031) and −0.038 (−0.238 to +0.108). No sign that it adds something, so it is shown as a fact.
- **Described**, 2007-08 to 2025-26, 22,678 games: a handicap of 12.5 to 15 was won by 15 or more in 43.7% and by 20 or more in 28.7%, and covered in 48.4%; from 15.5 to 18 in 57.5% and 41.5%; up to 3 points in 14.3% and 7.2%. Of 38 games with 19.5 or more, 12 were in 2025-26. The first check counted from 2008-09 and in another way, so its numbers differ a little.
- **Rarity.** 12.5 or more: 8.1% of all games, 14.1% in the last three seasons. The page shows both.
- Constants for 2026-27, from 2023-24 to 2025-26 (3,673 games): *a* = −1.406, *b* = 1.185, *s* = 13.63, in `handicap_blowout.py`.

```powershell
python -m nba_win_estimator.blowout_study develop --data-dir <copy of data> --margins <folder with G_k files> --output <new directory>
python -m nba_win_estimator.blowout_study holdout --data-dir <copy of data> --margins <folder with G_k files> --freeze <develop output>/freeze.json --output <new directory>
```
