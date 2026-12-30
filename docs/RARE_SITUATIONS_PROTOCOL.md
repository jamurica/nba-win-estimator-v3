# Rare situations and the winner test: protocol (Stage 21)

This document is committed before the app can record the first case. It fixes three rules for rare situations (part A) and the paper record of the winner market (part B). Both are trial records without stakes.

Rules for the whole document:

- No rule, limit, choice of odds or reading point is added or changed after a case is seen. A change needs the maintainer's decision, a date here, and starts a new record.
- A rule never becomes a proposal, a grade or a stake by itself. That needs the maintainer's decision and a new stage.
- Nothing here enters the strategies, simulations and numbers of the Summary page, the picks of My bets, or the counts toward a confirmed edge.
- Where the task left a choice open, this document takes the most cautious simple option ("Choice:").

## What was seen before this commit

The limits below come from older public data and were chosen **after** looking at them. They are hypotheses, not results of this project's own lines. None of the maintainer's own lines, odds or results was looked at.

| Rule | Older data | Result there |
|---|---|---|
| R1 and R2 together | 2006-07 to 2017-18, one bookmaker's line against the middle line of the others, at least 1.5 points apart, times of the lines unknown | 57.8% of 1,536 sides won (54.9% to 60.7%); in 2015-18 55.4% of 498 (50.1% to 60.7%) |
| R3 | 2009-10 to January 2023, a plain rating in place of our model | 334 sides won 23.4% against 16.3% implied, return +39% ± 28; in 2016-17 to January 2023 +20% ± 36; neighbouring limits were much weaker |

[Stage 16](HANDICAP_PROTOCOL.md) did not confirm the lower limit of 1 point for the handicap. At odds of 1.85 a side needs 54.1%.

## Part A. Three rules

### Words

- **My line** is the line of my own bookmaker, typed on Inputs. **Market line** is the middle line of other bookmakers, read from a comparison site and typed on Inputs.
- Since 2026-12-30 (v5.9.0) the market line can also be a fetched Pinnacle line: see [the change below](#change-of-2026-12-30-pinnacle-as-the-market-line).
- **Together** means that the two were typed, or confirmed as still current, at most 10 minutes apart.
- **Handicap** is always written for the home team: −4.5 means that the home team gives 4.5 points. Margin = home points minus away points, overtime included.
- **Odds** are the ones I typed for that side and that line. Without them the default odds in force count, and the case is marked so.

### Rules

| Rule | Market | Case | Side |
|---|---|---|---|
| R1 | Full-game total | market line and my line at least 1.5 points apart, together | over when the market line is higher, under when it is lower |
| R2 | Handicap | the same, both for the home team | home when my handicap is higher than the market's, away when it is lower |
| R3 | Winner | my odds for a team are 5.00 or more while our fair odds for it are 3.50 or less | that team |

R1 and R2 take no model of ours. R3 takes the win probability of the ensemble; fair odds are 1 / probability.

### Which values count

- Only values entered before tipoff. Choice: the **last** state before tipoff counts, not the first moment a rule held. A line that my bookmaker moved back before tipoff is then no case, which can only make the record look worse.
- From a gap of 3 points both lines must be checked again on the page. An unchecked gap of that size is not a case; the table counts such gaps apart.
- R3 uses the last ensemble forecast issued before tipoff.
- One case per game and rule. A game that is postponed or moved to another date before it starts is no case.
- A case is recorded whether or not a coupon was placed.
- Values entered at or after tipoff are kept as late and change nothing.

### Settlement

- From the accepted final score, overtime included. R1: the total against my line. R2: margin + my home handicap; above 0 home wins, below 0 away wins. R3: the team that won.
- Exactly on the line is a push: profit 0, counted apart, in neither *won* nor *needed*.
- Profit is in units: odds − 1 for a win, −1 for a loss. *Needed* is the mean of 1 / odds over the cases won or lost.

### Movement of the closing line

- R1: closing total − my line for an over, my line − closing total for an under, in points.
- R2: my home handicap − closing home handicap for home, the opposite for away, in points.
- R3: the closing chance of the side minus its chance at my last odds before tipoff, both with the margin removed in proportion, in percentage points. It needs the odds of both teams at both times.
- A closing value typed by hand wins over one from the automatic source.

### Reading

- Per rule, at its first 50, 100, 150… cases with a closing value, in the order those values were first entered. Between two readings the last one stays. Below 50 there are only counts.
- The interval is the one of `closing_lines.reading_interval`: the wider of two t-intervals, one with NBA dates and one with 14-day blocks as groups, with at least 20 dates and 3 blocks.
- R1, R2 and R3 are three tests. The two-sided level is therefore 1 − 0.01 / 3 = 99.67% for each, in place of 99%.
- The words are fixed: *Line moves the side's way* when the whole interval is above 0, otherwise *Not shown*. *Not enough dates* when there is no interval.
- Without closing values there is no conclusion, only counts. Wins, profit and return are shown and never read.
- Even a positive reading is not yet a paying bet: at 1.85 a side needs a movement of about 1.9 points on the total ([METHODOLOGY](METHODOLOGY.md#my-bets-real-chance-stake-and-choice)).

R1 and R2 can expect about 14 cases per season together at one bookmaker, so a first reading may take several seasons.

## Part B. The winner test

The winner market is recorded to test one question: is our chance ever better than the bookmaker's?

### Games and chances

- Games with the odds of **both** teams typed before tipoff and an ensemble forecast issued before tipoff, with a final score.
- Odds: the last ones typed before tipoff. Bookmaker's chance = (1 / odds) divided by the sum of both.
- Our chance: the last ensemble forecast issued before tipoff.
- Log loss and Brier score of both on the same games. The interval of the mean difference is the same reading interval at 99%.

### Paper record

One unit on each side that passes, in two rows fixed now:

1. every side with EV above 0;
2. every side with EV of at least 10%.

EV = our chance × odds − 1. Each row is shown in three versions: all games, Clean, Check. Next to each stand our mean chance, the bookmaker's mean chance and the real share of wins. **No conclusion below 300 games**, for each version by itself. The count is of games, not of sides.

### Clean and Check

A game is **Clean** only when none of these holds for either team at tipoff. Otherwise it is **Check**, with the reasons.

1. A player of the eight is Out or Uncertain, or a team was not checked.
2. A player joined or left the eight by a trade, waiver or signing within the team's last 10 games: an entry of Roster changes, or a player who appeared for another team before in this season.
3. A player may play his first game after a long absence.
4. A team has played fewer than 10 games this season.
5. I marked the game or the team by hand: *The model does not see something*.

Choices:

- A mark counts only when it was entered before tipoff. A later one is kept as late and changes nothing. The same holds for statuses and roster changes.
- Reason 2 counts the 10 latest games of the team before the game. A player who joined counts from his first game for the team, or from the date of the entry while he has not played. A player who left counts from the date of the entry, or from his first game for another team.
- When the facts for reasons 2 to 4 were not saved before tipoff, the game is Check with the reason *Not known*.

The reasons change no forecast, price or grade.

Background, seen before this commit: in 1,410 clean games of 2010-11 to 2017-18 a plain Elo rating had a weight of 0.23 beside the odds (−0.12 to 0.58), in the others 0.05 (−0.08 to 0.19). Betting every EV above 0 lost 3.1% (± 8.9) in clean games and 4.2% in the others. In 16,082 games of 2009-10 to January 2023 a plain rating got a weight of 0.07, and in [Stage 22](PLAYER_VALUE_PROTOCOL.md) our own chance got −0.01 (−0.20 to 0.20) on 3,679 games. The expected result of this test is therefore that our chance adds nothing.

## Change of 2026-12-30: Pinnacle as the market line

Written and committed before the app could record a case of this kind, on the maintainer's decision (Stage 23B, v5.9.0). No case of the new kind existed, and no case, odds or result of the maintainer was looked at.

What changes, for R1 and R2 only:

- A market line that I typed counts, as before. **Without one, the main line of Pinnacle counts** (`pinnacle+30` at OddsPapi, the same bookmaker whose closing lines are used).
- The main line is the one the source marks as main; with no mark, or several, the one of them whose two odds are closest.
- The last fetch before tipoff counts, as the last state always did. My own line and the Pinnacle line must be together: at most 10 minutes apart. For a fetched line the time that counts is the time of fetching. When a later fetch still shows my saved line as the main line of my bookmaker, my line counts as confirmed at that time.
- A Pinnacle line that is a full 3 points or more away still needs my look at both lines. Unchecked it is no case and is counted apart.
- Each case stores where its market line came from: *typed* or *Pinnacle*.
- My own line, my winner odds and my handicap may now come from the same click, at one fixed bookmaker chosen on Settings before any pick is seen.

What stays: the three rules, the limits of 1.5 and 3 points, the sides, settlement, reading points and the level of 99.67%. No test is added. R3 and part B use my bookmaker's odds whether they were typed or fetched.

What this may do to the record: the older data compared one bookmaker with the **middle** of many. Pinnacle is one bookmaker, and the closing line of R1 and R2 is Pinnacle's own. So a movement in cases with a Pinnacle market line partly shows only that Pinnacle stayed where it was. Such cases enter the same count, and the table names their source, so that the two kinds can be told apart.
