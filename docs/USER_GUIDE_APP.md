# Local app guide

The local app runs in a browser on your own computer. It shows today's forecasts, fair odds, priced lines, Q1, evaluation, models and data status. You also enter lines, flags, scores and settings there and start every operation from it.

Python computes every value. The app never writes the exports in `data/exports/current` or the forecast journal itself: operations started from the app run [the launcher](LAUNCHER.md), the same program that `update_forecasts.cmd` opens. The app writes only five folders:

- `data/inputs`: what you enter (input source, settings, lines and flags, manual scores);
- `data/bets`: your coupons, payments and confirmed balances from [My bets](#my-bets);
- `data/matchups`: your player lines from [Matchups](#matchups), beside the player forecasts that Daily Update saves there;
- `data/market`: everything optional from Inputs, that is your real odds, the winner odds, the handicap, the market lines, your marks and the [roster changes](#roster-changes), beside the lines that the bookmakers showed at your fetches and the closing prices that Daily Update can fetch;
- `data/app/runs`: one folder per run started from the app, with its log.

For the weekly checks, the model lifecycle, the season calendar, backups and what to do when something goes wrong, see the [Maintenance guide](MAINTENANCE_GUIDE.md).

## Install

The app needs the optional `app` dependencies: Streamlit 1.68 or later. Install them once into the project environment, and again after an upgrade that raises the version:

```powershell
.venv\Scripts\python -m pip install -e ".[app,ensemble]"
```

## Set up live forecasts

The [Demo](../README.md#try-the-demo) needs none of this. For forecasts of real games:

1. Create a Python 3.13 environment in `.venv` and install the project as above.
2. Build the frozen v3 models with the [historical evaluation](RESEARCH.md#run-the-historical-evaluation).
3. Set `BALLDONTLIE_API_KEY` in your Windows user environment.
4. For first-quarter forecasts run **Fit Q1 Model** and **Train Q1 Challenger** once, from `update_forecasts.cmd`.
5. Start the first **Daily Update** there too, before tipoff. After that use the Operations page.

6. Train the first ensemble: **Train Ensemble Candidate**, then **Fit Q1 Model** again, then **Change Active Model** with a reason and the word `CONFIRM`. Then run **Daily Update**.

On a completely new installation only the Champion forecasts the games until step 6, and there are no prices of total lines. The first ensemble needs no [gate](ENSEMBLE_GATE_PROTOCOL.md#amendment-2027-01-02-the-first-ensemble-of-an-installation), because there is nothing to compare it with. Every later one has to pass it.

Do not train the Challenger again for a new ensemble: only the newest one counts, and its 16-week comparison would start again. Run **Fit Q1 Model** again once a new ensemble may be activated, after a rollback and after a Champion change.

## Start and stop

Double-click `start_app.cmd`, or run:

```powershell
.venv\Scripts\python -m nba_win_estimator.app
```

Then open <http://127.0.0.1:8501> in a browser. To stop the app, press Ctrl+C in its window. A run you started keeps going when you close the browser or stop the app; the sidebar picks it up again when you reopen the app.

The app reads `data` in the project folder. Options:

| Option | Effect |
|---|---|
| `--data-dir DIR` | Use another data directory, which must contain `exports/current` |
| `--demo` | Show a fictional data set instead of your data |
| `--port N` | Serve on another port |

The app listens only on 127.0.0.1, so other computers cannot reach it, and Streamlit usage statistics are switched off. With `--demo`, the app writes the fictional data set to a temporary folder, deletes it on exit and never reads `data`. Nothing can be saved or run on the Demo.

## The input source

Since v5.0.0 the app is the only place for inputs. Every operation reads what you saved under `data/inputs`; no workbook is read, opened or refreshed.

If `data/inputs/input_source.json` still names the workbooks, or is missing, no operation runs and the Inputs, Results, Settings and Operations pages are view-only until you switch once. Nothing switches by itself. [Switching from the workbooks](#switching-from-the-workbooks)

`update_forecasts.cmd` opens the same operations as a menu in a console and reads the same saved values. Four operations take values that only the app can give, so the console refuses them with "start it from the app": Change Active Model, Change Active Q1 Model, Force API Refresh and Resolve Result Conflict. Full Data Refresh asks you to type FULL in the console.

## Pages

The sidebar groups the pages into **View**, **Enter** and **Run**. Below them it shows the data directory, the input source and the run panel.

### View

**Today** shows one NBA date. Choose between the current dates and **Archive**:

- **Current dates** are NBA today, NBA tomorrow and any date with a game that has not tipped off yet. The page opens on the earliest date with a game that has not tipped off; once every game of today has started, that is tomorrow, if its forecasts are issued.
- **Archive** holds every other date. A date box appears there, newest first. With no current date the page shows the newest date with the box.

The dates are NBA dates (US Eastern): a game at 1:30 in the night in Poland belongs to the NBA date of the evening before. A banner gives the slate status from the last Daily Update.

**The evening list** stands at the top of Today, and also on Operations. Its first line shows the three steps of the evening, *player statuses*, *lines* and *import*: done, or for how many games one is missing, with a link to Inputs. Below it names only what is still missing for the date, each with one click to the right place: a Daily Update that has not run or is older than the last results, games without a total line or without Q1 lines, teams that are not checked yet, values saved but not imported, a coupon without a result, a result that needs your review, and a step of the last update that failed. Closing lines appear only when the [automatic step](#closing-lines-by-themselves) is on and failed. For a team that is not checked it says what is true: *no report read yet* or *not submitted* in the last one, and the time by which it is expected. A game with a team that [needs you](#teams-that-have-not-submitted) is marked, stands first and has the button **Check by hand**. When nothing is missing it says *All set for tonight*. A game you leave out on purpose can be skipped for that date with one click, and brought back the same way. When [Daily Update runs by itself](#daily-update-by-itself), the time and the result of the last run stand above the list, and a question that it left for you is the first item. On a day without games it names the next date with games.

**The line radar** is a blue box that appears only when it has something to say: a game where your bookmaker's total or handicap is at least 1.5 points from the *market line*, the middle line of other bookmakers that you typed on [Inputs](#your-odds-the-winner-and-the-market-line). When you typed none, the Pinnacle line of your last [fetch](#fetch-tonights-lines) stands in, and the box names it. Both lines must have been typed, or confirmed, at most 10 minutes apart. It names both lines, the difference and the side it favours. From 3 points on it first asks you to check both lines, because a typing error is then more likely. It uses no model of ours and shows no grade, stake or EV. **How good is it?** In 12 seasons (2006–07 to 2017–18) such sides won 57.8% of 1,536 cases (95% range 54.9% to 60.7%), but only 55.4% of the 498 cases of 2015–18 (50.1% to 60.7%), and odds of 1.85 need 54.1%. The limit of 1.5 was chosen after looking at those data, the old lines had no times, and our own [Stage 16 study](HANDICAP_PROTOCOL.md) did not confirm the lower limit of 1 point. Expect about 14 cases a season at one bookmaker.

Five tabs follow:

- **Forecasts.** One row per game:
  - tipoff in Poland time;
  - the ensemble's points, margin and home win probability;
  - fair odds for the ensemble and the Champion;
  - whether the M1–M4 models agree;
  - the data status of the forecast.

  In a Fallback row only the Champion issued a forecast.
- **Total lines.** A short table with one row per game: the predicted points of both teams, the line, the **pick** (Over or Under), the **grade** directly after it and the **cautious EV**. A row graded PASS is grey and its pick is only a lean, for example *PASS (over)*: the model leans that way, but it is no bet. A game without a line shows its points and an empty pick. When a game is final, a small mark next to the grade gives the result of the pick: *✓ won*, *✗ lost* or *= refunded*.

  When you typed your bookmaker's odds for a game of the date, three columns appear: **Your odds** (or your default odds, marked), **EV at your odds**, which is the cautious EV of the stored signal at those odds, and **Wins needed**, the share of such bets that must win to break even. The stored signal and its grade do not change with your odds. Odds typed for another line than the priced one are not used, and the row says so.
- **Q1.** The same for the first quarter. The points are the forecast for the stored missing-core flags. The pick is the best of the game's three Q1 lines, with its market, side and line: the highest grade, then the highest cautious EV, then total, home, away. The **Note** says when the missing players were not entered for a team, a player is uncertain or may play his first game back, the data are stale, or the line was priced on an earlier forecast than the points shown. Then it names the points of that forecast, because a stored price stays when a later update issues a new forecast. Total lines says the same under its table.

  **Cautious EV** is the EV if the model's recent average error is at the less favourable end of its likely range. It is the *EV robust* of the full tables, and the grade A, B or PASS uses it. The grades come from the model signal, which has not been shown to beat the line.

  **Advanced stats**, a switch above both tables, shows the full tables instead. It is off when you open the app and keeps your choice until you close or reload the browser tab. The full tables are:
  - **Total lines, Price (T2 shrink to line)**: P(over), P(under), the fair odds of each side (no bookmaker margin; a push returns the stake), the price status and the outcome (OVER, UNDER or PUSH) once the game is final. This is the price to read. It moves the forecast only w = 0.03 of the way from the line towards the ensemble total, so it stays close to one half and shows no measurable edge over the line. It has no side, label or EV: both sides are offered at the same default odds, so an EV would only reflect that assumption. It assumes the line you entered is the bookmaker's main line. When a line belongs to a later season than the weight was fitted for, the Note column says *Refit due*; the weight is still used.
  - **Total lines, Model signal (unproven, tracked for CLV)**: the side, P(over), EV and EV robust at the stored odds, the A, B or PASS label with its reason, and the result (WIN, LOSS or PUSH of that side), from the stored price (robust bias v1). The stored price stays fixed so that the closing-line-value test can measure it; against historical lines it found no edge.
  - **Q1**: for each Q1 line (total, home and away) the line, the side that the EV and model signal refer to, P(over), the EV, the EV robust, the model signal (unproven) with its reason and the result, and the uncertain and returning players. Q1 lines have no T2 price. The Game column stays in view while you scroll the table sideways.

    EV averages over the uncertain forecast bias. EV robust is the lower EV at the two ends of the bias interval. When a player is uncertain it is the lowest of the possible lineups (see [Player statuses](#player-statuses)). It sets the model signal.
- **Winner (Test).** Two rows per game, one for each team: our chance and fair odds from the ensemble, the odds you typed, the bookmaker's chance with the margin removed in proportion, the difference, and the EV at your odds. **This is a test, not advice.** In 16,082 games of 2009–10 to January 2023 a plain rating got a weight of only 0.07 beside the bookmaker's odds, and in Stage 22 our own chance got −0.01. Where the two differed by 5 percentage points or more, the bookmaker was right. So a large EV here is almost always our error. There is no grade, no stake and no proposal.

  Beside every EV stands **Clean** or **Check** with the reasons. A game is Clean only when none of these holds for either team:
  - one of the eight players is Out or Uncertain, or the team was not checked;
  - a player joined or left the eight by a trade, waiver or signing within the team's last 10 games;
  - a player may play his first game after a long absence;
  - the team has fewer than 10 games this season;
  - you marked the game. **The model does not see something** opens a short list: sudden trade, new coach, resting players, illness in the team, nothing left to play for, other. One click on the reason saves it, for this game or for a team until a date, with a note if you want. A mark counts only when it was entered before tipoff.

  Clean is no recommendation either. On 1,410 clean games of 2010–11 to 2017–18 a plain rating got a weight of 0.23 beside the odds (−0.12 to 0.58), and betting every EV above 0 still lost 3.1%.
- **Game detail.** For one game:
  - each model's projection, the range of the ensemble's members and the ensemble's 80% and 95% intervals. The members are M1–M4, and M5b when the Active ensemble has five members; the page names them;
  - **Why this forecast** and **What if**, below;
  - the T2 price of the stored line and, below it, the model signal;
  - the line ladder: with a stored line, alternative lines priced with T2 around it; without one, the model ladder, marked unproven;
  - a **lineup note** when the stored Q1 flags say one team is missing two or more core players and the other none. The full-game forecast does not know lineups: in 2022–23 to 2024–25 it overrated such a depleted home team by about 4.3 points of margin (216 games) and underrated the home team by about 3.3 points when only the away team was depleted (224 games). The note is information, not a correction;
  - the three stored Q1 lines with their pick, cautious EV, grade and reason;
  - with an uncertain player, the **possible lineups**: who plays, the Q1 points, and the cautious EV of each stored line, with the worst case marked (see [Player statuses](#player-statuses));
  - the **reasons** of the tab Winner (Test), as a note for the total and the Q1 lines too. They change no forecast, price or grade;
  - the Q1 scenario grid for every flag combination, the Q1 ladder, and the listed players of both teams with their stored statuses.

**Why this forecast** splits the stored home margin and total of the ensemble, or of the Champion, into parts in points. It starts from an average game: two equal teams at the level the league had that day. Then come home court, strength, recent form, pace, offence, defence, rest and *everything together*, which is the rest. The parts add up to the forecast. They say what the model does with its inputs, for example *strength adds 2.1 points in the model*, and not why a team is good. For the total, recent form is inside *everything together*, because a test on 300 past games showed that it cannot be separated in a stable way. The total of the Champion has only one input, so it is all in that one part. [Method](METHODOLOGY.md#why-this-forecast)

**What if** is a trial. Choose the total or one of the Q1 lines, then change the line or the odds: the table shows the stored price and, under it, the chance, the cautious EV and the grade for your values. They come from the same functions as the stored price, with the same forecast and lineups. Nothing is saved, and the stored price stays as it is. A line priced with an older method has no trial.

![Why this forecast on the Demo data](user-guide-assets/app-today-why.png)

![What if on the Demo data: a trial beside the stored price](user-guide-assets/app-today-whatif.png)

When a player may play his first game after a long absence, a box above Total lines and in Game detail names him. The full-game total keeps its grade, but no model knows about the return.

![Today page on the Demo data](user-guide-assets/app-today.png)

![Total lines on the Demo data, the short view](user-guide-assets/app-today-lines.png)

![Winner on the Demo data, with Clean and Check](user-guide-assets/app-today-winner.png)

![Q1 on the Demo data, the short view with uncertain and returning players](user-guide-assets/app-today-q1.png)

![Total lines on the Demo data with Advanced stats on: the T2 price above the model signal](user-guide-assets/app-today-advanced.png)

![Game detail on the Demo data: the possible lineups of a game with an uncertain player](user-guide-assets/app-today-detail.png)

**Summary** has two parts. **Game lines** is everything below. [**Players**](#players-in-summary) has your player bets and player lines, and nothing of the two is ever counted together.

**Game lines** shows in plain words what the model's picks would have earned if you had followed them. Nothing on it was really bet, and it changes nothing: the page only reads the exports. It counts the same lines, results and odds as the Evaluation page: the last valid line before tipoff, at its stored odds, without stale data. A refunded bet (a push) gives the stake back. There is no tax.

A game has up to four lines: the full-game total, the Q1 total, Q1 home and Q1 away. Above the tabs you choose:

- **Team**: the full-game and Q1 totals of the team's games and its own Q1 line, home or away as it played, never the opponent's line.
- **Market**: all, full game or first quarter.
- **Period**: the season of the newest line, or the last 30 or 7 NBA dates up to today. Tonight does not use it.
- **How you bet**:
  - *Every pick*: each line with a stake is a separate bet.
  - *Best per game*: one bet per game, the highest grade, then the highest cautious EV, then a fixed order of markets (full-game total, Q1 total, Q1 home, Q1 away). A line stored before v4.4.0 has no cautious EV and comes after those that have one.
  - *Best per day*: one bet per NBA date in the same order, only among lines stored before the first tipoff of that night. If you change a line after that tipoff, the version stored before it counts, with its own side, grade and odds.

  The choice is made among the lines that pass the filters and have a stake. It never looks at a result.

  **Postponed games.** A bet stays chosen when its game is postponed or moved to another date afterwards: the stake comes back, and no other line takes its place. A line is left out from the start only if the app's data shows that the change was known before the first tipoff of that night. From v5.2.0 the results queue keeps the time when the present date and status of a past game were first seen, so a past night shows the same choice as the evening itself. If the data cannot show it, the bet is a refund. That is so for exports of an earlier version, and for a moved game until its new tipoff has passed.
- **Stake** on each grade, with the slider, the number field or the buttons 0 and 100.

The **main rules** are *Best per game* with 100 PLN on A, 100 PLN on B and nothing on PASS. *Best per game* is the main strategy only because it places fewer bets. With another strategy or other stakes the page warns that a better number proves nothing, and **Back to main rules** restores them. Your choices last until you close or reload the browser tab.

The five tabs:

- **Tonight.** The bets of the current NBA date by your rules, the money at stake, the result if all win or all lose, and one list of the bets and of the graded lines that were not chosen (Profit says *not bet*). A bet that has no result yet says *waiting*. One sentence says whether the record supports betting real money. *Check first* lists what the app knows: a depleted team that the full-game forecast does not know about, a player who may play his first game after a long absence, an uncertain player, missing players not entered, stale data, a game that has started, a line that was changed after the first tipoff (*Best per day* only), and the age of the line. From 6 hours on it asks you to check the line again. A blue box names the games with more than one bet, because such bets often win or lose together. A line under the list says whether [My bets](#my-bets) names the same picks now, or why it does not: another choice there, a filter, or a grade without a stake here. Winner coupons and the winner test are nowhere on this page.
- **Results.** The profit or loss, the win rate next to the rate needed to break even, the return per 100 PLN staked next to that of coin flips at the same odds, and the biggest drop from the best point. Below them is the list of exactly these bets, and then a chart. The chart shows the profit over time; about 99 of 100 runs of coin-flip bets would end inside the shaded range. Below it is the win rate of every finished pick by grade and market, whatever your strategy and stakes.
- **Strategies.** The three strategies in one table and on one chart. Compare the return per 100 PLN, not the profit: more bets put more money at risk. It is a scoreboard, not a recommendation. Under the table you choose which of the three strategies the list of bets shows; it starts with the one selected above.
- **Every bet.** All finished picks, newest first. *not bet* marks those that your strategy or your stakes skipped. *Refunded, game postponed* marks a bet whose game was postponed or moved after the choice. It is not counted as a settled bet, because Evaluation has no result for it. With *Best per day*, the note *Earlier version of the line* marks a bet on a line that was changed after the first tipoff of the night: the bet uses the version stored before it, so it can differ from the line on Evaluation.
- **Week in review.** Choose any day; the tab shows its week, Monday to Sunday of NBA dates. The filters and stakes above do not change it.
  - The average error of our totals and Q1 points beside that of your lines, on the same games.
  - The five largest misses of our totals with facts the app has stored: overtime, a blowout, players Out, a late result. They are facts and not reasons.
  - Your A and B picks, your coupons by kind of bet, and how many of your lines have a closing line.
  - What you forgot to type and how many days are left. A closing line can be typed for 7 days after tipoff.
  - **Save as a file** writes a Markdown file into your private `outputs` folder. It never replaces an earlier one.

  One week is far too short to judge the model. It shows what happened and what is missing, and no more.

![The week in review on the Demo data](user-guide-assets/app-summary-week.png)

#### Players in Summary

Switch to **Players** at the top of Summary:

- **Your player coupons** from [My bets](#my-bets) with their profit.
- **Your player lines** from [Matchups](#matchups), with the closing line, our forecast and what the player did.
- **Forecast against result**, by statistic: how far our forecast, your line and the closing line were off on average, and below it the same for all player forecasts beside the season average.

There is no grade and no strategy here, because player lines have none.

![Players in Summary on the Demo data](user-guide-assets/app-summary-players.png)

#### The strategies count only game lines

*Best per game*, *Best per day* and *Every pick* know the full-game total, the Q1 total and the Q1 lines of the two teams. Player bets, winner bets and arbitrage pairs never enter them.

**The lists of bets** on Tonight, Results and Strategies follow the team, market, period, strategy and stakes you chose, so their rows are exactly the bets behind the numbers above them, newest first: the NBA date, the game, the pick, the grade, the cautious EV, the result and the profit. Bets without a result are not part of the numbers on Results and Strategies; a line under the list says how many are waiting. The cautious EV is the one stored with the line. A line from before v4.4.0 has none: the column shows its stored plain EV, marked *EV, older method*. The two are not comparable, because the plain EV does not allow for an average error of the model. Every bet has the same column.

**Can this be trusted yet?** Only one view gets a verdict: the main rules with all teams, all markets and the whole season. It is read at 100, 200, 300 and so on settled bets, and stays the same in between unless a result arrives late or is corrected. Before 100 it says *Too early to say*; then the result was better than luck usually gives, no sign of skill, or worse than luck usually gives. Every other view only describes. Even without any skill, *Better than luck usually gives* would appear at some reading in about 1 season in 80 with 300 settled bets, and in about 1 in 40 with 1,200.

**Past tests do not support betting real money.** On full-game lines of 2022–23 to 2024–25 each of the three strategies, and a graded line picked at random, lost about 8 PLN per 100 PLN staked at odds of 1.85; coin flips lose 7.50 PLN. That study had no Q1 lines; on real Q1 lines from 2026 [A and B did no better than blind bets](ODDS_HISTORY_PROTOCOL.md#result). A and B are the model's own labels: on the totals of those seasons they won 49.7%, and PASS 51.6%. In 2025–26 A and B were ahead of PASS at odds of 1.85 (49.3% to 47.7%) but not at 1.91 (48.3% to 48.4%). The numbers come from the project's [Stage 12 study](METHODOLOGY.md#team-lines-and-strategies-stage-12-no-added-information).

![Summary, the Results tab, on the Demo data](user-guide-assets/app-summary-results.png)

![Summary, the Tonight tab, on the Demo data](user-guide-assets/app-summary-tonight.png)

![Summary, the Strategies tab, on the Demo data](user-guide-assets/app-summary-strategies.png)

![Summary, the Every bet tab, on the Demo data](user-guide-assets/app-summary-bets.png)

**Matchups** shows, for one game, how much each team should produce against this opponent, how likely a blowout is, and a forecast for each player. It has a section of its own: [Matchups](#matchups).

**My bets** says what is worth betting tonight and keeps the coupons you really placed. It has a section of its own: [My bets](#my-bets).

**Journal** lists the saved forecasts, either one Champion forecast per fixture or every saved forecast. It also has the line and Q1 input revisions with the uncertain and returning players and the pricing method, the Q1 scores, the results and any result conflict, newest date first.

**Evaluation** shows the settled total lines and Q1 lines by pricing method and window, one row per model signal (A, B, A+B, PASS), with point accuracy against the line. A line with an uncertain or a returning player is stored with the pricing method *Robust bias v1 with player cases*; from the first such line on, that method has its own rows next to the two others, graded on the same lines. Under it, a table compares the log loss and Brier score of P(over) from the stored price, from T2 and from a coin flip (0.5) on the same fresh settled lines, pushes left out; lower is better. It describes; no decision follows from it. The page also covers:

- win-probability calibration with a reliability chart;
- the Learning Monitor;
- model comparison;
- live and historical quality;
- the historical replay.

Rows with fewer than 30 settled games are marked *Preliminary*.

**Did the uncertain players play?**, on the Q1 lines tab, counts how often players marked *Uncertain* really played, with the core five, players six to eight and first games back after a long absence apart. A player counts once per game, with the last status stored before tipoff. Below 50 finished players a row shows counts only, and no conclusion. [Player statuses](#player-statuses)

![The Q1 tab of the Evaluation page, Demo data, with the record of the uncertain players](user-guide-assets/app-evaluation-players.png)

In **Model comparison** and the ensemble total PIT table, a *Source* column tells live forecasts apart from rows marked *Training backtest, not gate evidence*. Those come from the training run of an ensemble that kept a period apart, as the first one of December 2026 did. An ensemble trained with 12 Train Ensemble Candidate is fitted on every completed game, so it has no such rows. The ensemble gate uses only live forecasts after registration.

![Total lines on the Evaluation page, Demo data, with the T2 comparison under the main table](user-guide-assets/app-evaluation-lines.png)

The **Promised and real** tab shows, for the lines graded A or B that won or lost, the average win rate their prices promised, the real win rate and the number of lines, by market. Pushes are counted apart. Below 100 lines the row says *No conclusion*. Later, a promise above the whole 95% range of the real rate means that the prices promise too much. The table describes: no price or grade follows from it. [Promised against real](METHODOLOGY.md#promised-against-real)

![Promised and real win rates on the Demo data](user-guide-assets/app-evaluation-promised.png)

The **Closing line value** tab compares each priced line with its closing line (see [Closing lines](#closing-lines)). CLV is closing minus our line for OVER and our line minus closing for UNDER, in points: positive means the market moved our way after we priced. Lines with no closing line are counted, not scored. The filters choose the data status, the pricing method and the market; the table has one row per model-signal segment (A, B, A+B, PASS) with:

- the lines, those with a closing line and those without;
- the mean CLV with a 95% interval, and what the interval resampled: whole 14-day blocks once there are 8 of them, otherwise whole NBA dates from 20 dates on, otherwise no interval;
- the shares of positive (with a 95% interval), zero and negative CLV, all out of the lines with a closing line.

Only one row reads: **Total, As recorded, Fresh, A+B**, chosen before any data came in. The blue box states it:

- It is read only at 100, 200, 300… lines with a closing line. Until the first hundred it says *Too early*, with the count so far. Between two readings the last one stays, with its date, its mean, its 99% interval and the count at which the next one is due.
- It says *Edge indicated* when the whole 99% interval is above zero, otherwise *No edge indicated*. That interval is the wider of two: one treats the lines of an NBA date as one group, the other the lines of a 14-day block. It is not the 95% interval of the table.
- *Too few dates* means that the lines came from fewer than 20 NBA dates or 3 blocks of 14 days. That can happen at the first hundred. It is no edge; the next hundred is the next chance.
- **What a bet needs** is the mean CLV from which a bet on a total pays at your default odds, about +1.8 points at 1.85 and before tax. A smaller edge can be real and still lose money.

The figures in the table follow every import and only describe. Every other row is descriptive too, because reading many rows, or one row every day, would find edges by chance. The CLV of each priced line is in the expander under the table. [Closing line value](METHODOLOGY.md#closing-line-value)

**By the bookmaker of your line** shows the same mean for each bookmaker at which your A and B lines were taken, once such a line is stored. It is a description. The closing line is Pinnacle's, so a bookmaker that differs more from Pinnacle shows larger moves both ways.

Once the [automatic closing lines](#closing-lines-by-themselves) are on, only lines from the start date on count for the reading; the tab names that date. The other rows describe all lines.

![Closing line value on the Demo data](user-guide-assets/app-evaluation-clv.png)

The **Players** tab compares the saved player forecasts of [Matchups](#matchups) with what the players did: the number of player-games, and for each statistic the average error of the forecast next to that of the season average. *Real less forecast* is the average miss, so a value below zero means that we forecast too much. No conclusion below 500 player-games.

![The Players tab of the Evaluation page, Demo data](user-guide-assets/app-evaluation-matchups.png)

The **Winner (Test)** tab asks whether our chance of the winner is better than your bookmaker's, on the games for which you typed both odds before tipoff: log loss and Brier score of both, the difference with an interval, and a paper record of one unit in two rows fixed in advance, every side with an EV above 0 and every side with an EV of at least 10%. Everything is shown for all games, Clean and Check. **No conclusion below 300 games, for each of the three apart.**

![The winner test on the Evaluation page, Demo data](user-guide-assets/app-evaluation-winner.png)

The **Rare situations** tab records three rules by itself from what you typed before tipoff, whether you bet or not:

- **R1**: your total is at least 1.5 points from the market line; the side it favours at your odds.
- **R2**: the same for the handicap.
- **R3**: the winner at odds of 5.00 or more while our fair odds are 3.50 or less.

For R1 and R2 the market line is the middle line that you typed, or else Pinnacle's from your last fetch before tipoff; the list of cases says which.

The table shows the cases, how many won, how many needed to, the profit per unit and how far the closing line moved toward the side. Only that movement is read, at 50, 100, 150… cases with a closing line, with an interval wide enough for three tests. *Line moves the side's way* means that the whole interval is above zero; *Not shown* means that it is not. Without closing lines there are only counts. A rule never becomes a proposal by itself. [Protocol](RARE_SITUATIONS_PROTOCOL.md)

![The three rare situations on the Evaluation page, Demo data](user-guide-assets/app-evaluation-rare.png)

In the **historical replay** (History tab), the columns marked *actual* are the final scores, and the columns marked *forecast* are what the model forecast from the information before the game. The page opens on the latest season, newest games first.

The v3 total forecast has one input, the teams' prior scoring total. In a season's first games no team has a scoring history yet, so that input is filled with the training median. Every such game gets the same forecast total, about 223 to 224 points, and *Total input* marks those rows as imputed.

![Historical replay on the Demo data](user-guide-assets/app-evaluation-replay.png)

**Models** lists both model registries. Under the full-game registry it shows the ensemble gate, the evidence of the promotion gate for each full-game candidate against the active model, the training readiness, the drift warnings and, on the Q1 tab, the Q1 promotion gate.

**Ensemble recipe**, a column of the registry, says which members an ensemble has: *4 members: M1–M4* or *5 members: M1–M4 and M5b*. The ensemble gate shows it beside the Active and the Candidate. M5b is the dynamic team-strength model. [M5b in the ensemble](METHODOLOGY.md#m5b-in-the-ensemble)

**Ensemble gate** shows the **Active ensemble**, which prices the total lines and is the base of Q1, and the **Candidate**, a newly trained ensemble journaled beside it. Tiles give the progress: **Common games** against 300 and **NBA dates** against 20. The box below says what the state means:

- *Counting*: the Candidate collects games. The verdict reads *Too early*, and no metric of the Candidate is shown. If the last update could not journal the Candidate, for example because M5b failed, a warning says so with the reason. Those games do not count, unless an earlier update of the day journaled them. The warning stays until an update with forecasts journals the Candidate again.
- *Eligible*: the gate passed. 8 Change Active Model can activate the Candidate once 16 Fit Q1 Model has fitted Q1 on its base (**Q1 ready** = 1).
- *Failed*: the gate failed, with the reasons. The Active stays and the Candidate is no longer journaled.
- *No longer valid*: the gate passed, but the Active ensemble changed afterwards ("Pass no longer valid: the Active ensemble changed"). The Candidate is no longer journaled and cannot be activated; a new one can be trained next season.
- *No Candidate*: none is registered. 12 Train Ensemble Candidate registers one.

After the verdict the table shows its evidence: the Candidate-minus-Active differences in log loss and total MAE, the upper ends of their 95% intervals against the limits +0.010 and +0.30, and the log losses of the Candidate and Elo. The verdict is made once and never recomputed. Before it, no metric from the Candidate's live forecasts is shown anywhere. Daily Update writes this box, so after 8 Change Active Model or 16 Fit Q1 Model it shows the new state from the next update on. [Ensemble activation gate protocol](ENSEMBLE_GATE_PROTOCOL.md)

**Drift warnings** has two checks, each *Warning*, *Within limits* or *Not enough games*:

- **Log loss (last 100 games):** the mean log loss of the Active ensemble's home-win probability over its last 100 settled games, against the study seasons 2020–21 to 2025–26 (0.626) plus 2.576 standard errors of a 100-game mean, about 0.721. Only the Active version's own forecasts issued while it was Active count, so the count starts again after each activation or rollback. That limit lies above a coin flip, whose log loss is 0.693. An information note therefore appears earlier, when the mean of the same 100 games is worse than 0.693. A good model shows it by chance about 3 or 4 times in 100.
- **Total bias (last 30 NBA dates):** the median of actual minus forecast total, against zero, allowing for ordinary season-to-season drift and the median's own uncertainty. It needs 30 games.

They are warnings only: nothing changes by itself, and the data status is not affected.

![Models page on the Demo data, with the ensemble gate and the drift warnings](user-guide-assets/app-models.png)

**Teams** shows the Elo ranking on a date and the rating history of up to three teams. Below them are the **Team trends**, for all 30 teams in a table you can sort, or for one team:

- **Against the lines.** Over, under and push for the full game, the Q1 total and the team's own Q1 line, and how far the points were from the line on average, for the season and the last 10. It uses your last valid line before tipoff. Where you have none it uses the closing line that Daily Update fetched, and the column *Lines* says how many of each. Daily Update asks only for games in which you have at least one priced line, so a game without any line of yours is not counted. Below 10 games with a line there are only counts.
- **Points without any line.** Points scored and allowed, the total, the Q1 points and the share of a team's points that fall in Q1, beside the league average. Choose all games, home or away.
- **Our own forecast.** How far the ensemble was off in the games of each team. Above 0 the model was too low.

**This is information and no tip.** *This or more by luck* says how many teams would look at least as one-sided if every game were a coin toss: 7 or more of 10 on one side happens to about a third of all teams at any time. In 22,808 regular-season games of 2007–08 to 2025–26 with real lines, a team with at least 7 overs in its last 10 went over in 49.8% of its next games. Following such streaks, over or under, won 49.8% of 12,875 bets, and odds of 1.85 need 54.1%. For first quarters no old lines exist, so there it is not known. No forecast, price or strategy uses these numbers.

![Team trends on the Demo data](user-guide-assets/app-teams-trends.png)

**Data status** covers:

- the input source;
- what an interrupted run left behind, if anything;
- the last full-game and Q1 operations;
- the operation log;
- data completeness and team box-score freshness;
- the journal's schema version and size;
- every export with its age;
- the backups.

#### Season in View

Once per NBA date **Daily Update** plays the rest of the regular season, the play-in and the playoffs 10,000 times from that morning's records, and saves the result. The page shows it for the date you choose:

- **East and West.** The expected record with its 80% range, the expected place, and the chances of the top 6, of the play-in (places 7 to 10), of the playoffs, of the conference title and of the title. *Playoffs* counts the teams that come through the play-in too. A chance below 1% says *below 1%* and never 0.
- **Tonight's games that matter for a team.** For the team you choose, the chance of the playoffs (or of the top 6) after each result of a game.
- **Over time.** Up to four teams, one point per saved date. Dates without a Daily Update stay empty; they are not worked out afterwards. A date is saved once, after all earlier results are in. An update in the morning, while last night's games are still being played, therefore saves none; a later one that day does.
- **After the season** the page compares the saved chances with what happened.
- **Strength of this day** says which strength the date you look at used, and why not the better one.

![Season in View on the Demo data](user-guide-assets/app-season.png)

What to keep in mind:

- **Nobody checks injuries,** trades, rest or teams that stop trying.
- **The strength of a team is the mean of two.** One is its share of games won, moved a little toward 50%. The other comes from the market: Pinnacle's closing handicaps of the last 30 days say how many points better than an average team it is. In a test on 2022–23 to 2024–25 the mean missed the final number of wins by 3.5 on average, the share of games won alone by 3.7. In 2025–26 it was 4.0 against 4.1. So the gain is small. Elo and the dynamic strength M5b were no better than the simple share.
- **It needs handicaps.** Each team must have at least 5 of them from the last 30 days: from your [fetches before the games](#fetch-tonights-lines), or from the [automatic closing lines](#closing-lines-by-themselves) with the winner and the handicap. Until then the page uses the share of games won alone and says how many teams lack them. A handicap you typed is not used, because nobody knows whose it is.
- **A handicap is about one evening.** When a star is out, it says something about that game and not about the team. A few such games can make a team look weaker than it is for up to 30 days.
- **The chart can have a step** on the day the strength changed. The caption names that day.
- **The ranges.** The simulations promised that the real wins are inside in 84% of cases. With both strengths it was 86% in 2022–23 to 2024–25, but only 78% in 2025–26; with the share of games won alone 79% and 72%.
- The test starts on 1 December. Before that take the numbers with more doubt.
- The two titles could not be tested, because a season has one champion.
- **Ties** follow the rules of the NBA. A simulated game has no score, so where the rules come to the point difference a draw decides.
- When games are missing in the local schedule, the page names the teams and how many games each lacks. It invents none. Run Daily Update again when the schedule is complete.

[Season protocol](SEASON_PROTOCOL.md)

#### Matchups

The date and the game are chosen as on Today. The page reads its own file, `data/matchups/matchups.sqlite3`, which **Daily Update** fills before the games. Nothing here changes another forecast, a price, a grade or the journal, and nothing here is a reason to bet: no test has shown an edge over a bookmaker's line on players. Only regular-season games of this season with a home court are covered.

![Matchups, the game and the positions, on the Demo data](user-guide-assets/app-matchups-game.png)

**The game and a blowout.** Our margin, and how often such a game ends 15 or more and 20 or more points apart, whoever wins. Where the chance comes from is written beside it:

- **You typed a handicap on Inputs:** both chances come from the handicap alone, for the favourite and for any team. The page also says how rare such a handicap is and shows our own margin beside it. In a test on 2022–23 to 2024–25 and on 2025–26 the handicap was better than the league's share and than our margin, for 15 and for 20 points. A favourite of 12.5 to 15 points won by 15 or more in 44% of games and by 20 or more in 29%; a favourite of up to 3 points in 14% and 7%.
- **You typed none:** both numbers are the share of all games since 2018–19, the same for every game. A chance of 20 or more from our margin passed its earlier test, but for 15 or more it did not, and two numbers from two methods would not fit together.

When our margin is larger than the handicap, the page shows the difference as a fact and changes no chance: we found no sign that it adds something. **A big handicap is no reason to bet on or against the favourite:** favourites of 12.5 to 15 points covered it in 48.4% of games. One sentence says what a blowout does to starters: they play less and produce less, but nobody can see it well enough before the game to improve a player's forecast. So a likely blowout is information, and the numbers below do not contain it.

**Positions.** For both teams, the expected change of points, rebounds, assists and made threes in percent against a normal game of that team. +4% means 4% more than usual. It holds two things: the pace of the two teams together, and what the opponent allows, compared with what his earlier opponents were expected to produce. A team that only met weak centres therefore does not look like a good defence. The study found that the opponent's record against **one position** improves no forecast, so guards, forwards and centres show the number of the whole team. A darker colour is a bigger change in either direction. The percentages for points, rebounds and threes were about right on average. For assists the real change in 2025–26 was about 1.5 times the one shown.

**Advanced stats** adds, for each team: pace and opponent apart, and the raw average per game the opponent allowed to each position, with the number of games behind it. Read the raw average as history. As a forecast it was worse than knowing nothing about the position.

![Matchups, a player with what moved his forecast, on the Demo data](user-guide-assets/app-matchups-player.png)

**Player.** Choose the team, then one of the players of Inputs. The table shows the forecast for this game next to his season average and his last 10 games, for points, rebounds, assists, threes, steals + blocks and minutes.

- **80% range:** in about 8 of 10 games he ends inside it. It held in 80% to 82% of the player-games of 2025–26 for all five statistics, so all five show it. If a statistic misses that test in a later study, the page says so and leaves its range out.
- **What moved the forecast** goes in steps from his average to the forecast, in points, rebounds and so on: minutes, form, pace, opponent, absent teammates and *Other inputs*, which is what the model adds beyond the simple formula.
- **Out** on Inputs, or on the [Roster changes](#roster-changes) tab: he gets no forecast, and his teammates' forecasts change.
- **Uncertain** on Inputs: his teammates show two forecasts, one with him and one without him. With several uncertain players the first table counts all of them in, the second counts all of them out.
- **No statuses saved** for a team: the page assumes that everybody who played in the team's last game plays again. The caption above the table says so.
- **Back from a long absence:** a warning. Nobody knows how many minutes he will get.
- **Averages only:** a player with fewer than 20 expected minutes or fewer than 10 games gets no forecast, because the study did not test such players.

Statuses count from the next **Import now** or Daily Update on. If they changed on Inputs since, the page says so. A forecast is never overwritten: every change is saved as a new version with its time, up to tipoff.

**My player lines** is optional. Choose a player, a statistic, the line and, if you like, both odds, for a game that has not started. After the game add the closing line, within 7 days, as for your other lines. The table shows your line next to our forecast, and later what the player did. *Void* means he did not play. *Game moved* means the game was played on another date than the one you typed the line for: such a line stays without a result. There is deliberately no grade, no EV, no chance of over and no recommended side: the probability of going over a line failed its clean test for points. A correction is saved as a new version. *Withdraw* takes a line out of the list.

After the season the lines answer one question: does the closing line move toward our forecast? The first reading is at 100 lines with a closing line. [Matchups protocol](MATCHUPS_PROTOCOL.md#reading-my-player-lines-after-the-season)

**The first days.** The player model has to be built once a season from the stored box scores. Daily Update does it in pieces of up to 40 seconds, so the page may say *The player model of this season is being prepared: step 5 of 13* for up to 13 updates. The [Maintenance guide](MAINTENANCE_GUIDE.md#the-player-model-of-matchups) shows how to build it at once, which takes about five minutes.

#### My bets

The page has six tabs. It never changes a forecast, a price, a grade or the journal, and everything you type there goes to one private file, `data/bets/bets.sqlite3`. A correction is saved as a new version; nothing in the file is overwritten. [How the numbers are made](METHODOLOGY.md#my-bets-real-chance-stake-and-choice)

**Tonight** starts with **Tonight's picks**: the A and B picks by the choice further down the page, best per game or best per day. Each shows the grade, your line with its odds, our number, and the players the grade depends on. **I bet this** opens the filled form of the next tab, where you add only the stake and the payout.

![My bets, the Tonight tab without an edge, on the Demo data](user-guide-assets/app-bets-tonight.png)

When a Q1 line is among the picks, one sentence reminds you what their grades were worth: on real bookmaker lines from 2026, A and B did no better than blind bets. The same sentence stands on every page that shows Q1 grades.

Directly below stands what they mean for money. Usually it says: **Suggested stake: 0 PLN.** The model has not yet proven an edge over the bookmaker, so these picks are the model's opinion, not a reason to bet. That is no error of the page. Only when an edge is confirmed does a proposed coupon with its stake stand on top.

**"Nothing tonight" is the normal answer.** With today's rule the gap to Pinnacle almost never leads to a bet: in the [study of 505 games of 2026](ODDS_HISTORY_PROTOCOL.md#result) it gave none at any of the five looks before a game. So you need no fetch only to look for bets. One look between 18:30 and 20:00 Poland time is enough.

- **The same picks as Summary.** Both pages use the same rule, so for the same choice they name the same picks. A line under the picks says when they can differ now, and why.
- **Capital** is your last confirmed balance with the results since then. **Left this week** is what remains of the weekly limit; every coupon you placed counts. Without a confirmed balance one button stands here, **Start with your balance**, which opens the form on the tab Portfolio.
- **The tax belongs to the bookmaker of the line.** The tax takes 12% of the stake, so odds of 1.85 are really 1.63. Each line takes what you said about its bookmaker in Settings, under *Lines before the games*, and the page names the bookmaker and the tax beside every line. Under your choices it says which tax counts for how many lines tonight.
  - **Tax of a line without a known bookmaker**: *No tax* or *12% tax*. This switch counts only for a line whose bookmaker the program does not know, for example one from an older version. The page remembers your choice.
  - **A bookmaker you have not answered for** counts with 12% tax, and the page asks you to say it once in Settings. Betclic starts without tax.
  - **Worth a look at Betclic.** A line at a bookmaker with tax can have an edge that only the tax takes away. Then the page names your bookmaker without tax: look there, and type its line and odds on Inputs. It is a hint and never a proposed coupon, because the line there may be another one.
  - **A double** holds two lines of one bookmaker, never of two, because one coupon has one bookmaker.
- **Choice for this evening**: *Best per game* allows one bet from each game. *Best per day* allows only the first bet and no double, for this evening only. Neither of them makes a bet where there is no edge.
- **A proposed coupon** shows the stake, the payout, the lowest real odds that are still worth taking and the average gain. If a grade depends on an uncertain player, the name is there. **I placed this coupon** opens the form of the next tab with its games, sides and lines.
- **Your real odds.** When you typed odds for the priced line on Inputs, the proposal and the coupon use them in place of the default ones. Odds above 1.95 count as 1.95 in the decision, so that high odds alone never make a bet; the payout uses the real ones. When your side pays more than the other one, the bookmaker gives it less than half, so the pick starts below 50%: at 2.20 against 1.65 at 42.9%.
- **What it costs.** Under the stake of a coupon stands one sentence, for example *On average this bet costs you about 3.28 PLN*. It comes from the real chance, your odds and the tax. When the coupon brings money on average, it says that instead. At odds below your usual ones your side wins more often than one half, so the sentence counts with that higher chance and names it. The real chance, the proposal and its stake stay with the careful one half. [Why the two differ](METHODOLOGY.md#what-a-bet-costs)
- **Fun plan** is off when you start. When it is on and nothing has an edge, the page offers one small coupon, 1% of the capital, at most one per night and three per week. It costs money on average, and the page says how much. It is not a recommendation.

- **These prices are from 20:41** on a coupon means that the lines behind it are older than 10 minutes. Fetch them again on Inputs, or look at your bookmaker when you typed the line, before you bet.
- **The stake and the payout of a proposed coupon stay empty** in the form. The odds change until you bet, so copy both from the bookmaker. *Lowest real odds worth taking* stands beside the real odds, so you can compare at once.

**Your lines beside Pinnacle's** follows when you have [fetched the lines](#fetch-tonights-lines). For each of your lines of tonight it shows both lines with their odds, the gap in points, the side that Pinnacle favours, and the chance of that side against the chance it needs. Large gaps stand first.

![My bets, your lines beside Pinnacle's, on the Demo data](user-guide-assets/app-bets-pinnacle.png)

- **The gap compares chances, not bare lines.** For example, 25.5 at 2.05 / 1.80 is nearly 25, so against 24.5 at even odds the gap is about 0.5 points and not 1.0.
- **Usually it says:** *No line of yours is far enough from Pinnacle tonight. That is the normal case.* At even odds of 1.85 a gap must be about 3.7 points for the total, 1.7 for the Q1 total and 1.2 for a team's Q1 line, if half of it is real. The page asks for more, because the largest gaps are often errors.
- **A large gap** says *check both first*. Look at both bookmakers, then press *I checked both*. Until then it cannot make a bet. Your check holds for the odds you looked at: after a new fetch the page asks again.
- **Without your odds** a gap says *type your odds first*. It cannot make a bet either.
- **A gap against one of tonight's picks lowers its chance.** The page never tells you to take Pinnacle's line, because you cannot bet there.
- **A side without grade A or B** gets no stake, however large the gap.
- *Not compared* names the lines that are missing and why. For lines you typed more than 10 minutes from the fetch, the page names these lines with their odds: look at your bookmaker and press *My typed lines still stand*, or type the new odds on Inputs. New odds for the same line count from the minute you save them, so fetch Pinnacle again after them. When your bookmaker no longer shows a line, take the new one on Inputs.

**Two accounts.** With a further bookmaker switched on in Settings, a pick says where the same bet is worth more: *Superbet has over 224.5 at 1.93*. The line, the odds and the tax of each bookmaker count, with 12% for one you have not answered for. It never changes which line is yours.

**How the stake is decided** is folded. Inside:

- Tonight's A and B picks with the **real chance**, the chance needed at your odds, the second line and the decision. Every pick starts at 50%, because usual odds stand for two equal sides, until one of two things shows an edge: your earlier lines were clearly better than the closing lines, or a second bookmaker shows that your line is off. While all of them stand at 50% the page says so in one sentence and leaves that column out. The model's own EV is not used, because past tests found no edge in it.
- A second bookmaker (optional), below.
- **How close is a confirmed edge?** shows for the full game, the Q1 total and the Q1 total of one team how far the lines moved your way, at the cautious end, and how much your odds need. A group is read only at 100, 200, 300… lines with a closing line, so **the closing lines must come from somewhere**: let the program [fetch them](#closing-lines-by-themselves), or type them. The cautious end is the low end of the same 99% interval as in the reading under **Evaluation → Closing line value**. *Too few dates* under a group means that its last reading counts as 0 points.

![My bets with a confirmed edge, a fictional example of the Demo](user-guide-assets/app-bets-edge.png)

- **Pinnacle**: how much of a gap to Pinnacle is taken for real, and a plain record of how the favoured sides ended. The record is a description; no rule reads it.

**A second bookmaker (optional)**, in the folded part. Pinnacle comes with the fetch, so this is for any other one. Type the bookmaker's name once, then its line beside a pick. The page names the better line and saves it at once with the time; empty the field to remove it. The difference counts for the chance and the stake only when **both lines were typed at most 10 minutes apart**:

- *My line is still 224.5* stores the present time for your own line. Press it after you have looked at your bookmaker again.
- *Both are still right* does the same for both lines.
- From a difference of 3 points (1.5 in Q1) the page asks you to look at both lines again before it counts them. Usually one of them is a typing error or an old line. After you enter a new line of your own it asks again.

**Add a coupon.** Copy it from the bookmaker: the NBA date, single or double, for each bet the game, the market, the side and the line on the coupon, or the team for **Winner (test)**, then the stake and *Coupon pays if it wins*, stake included. The real odds are the payout divided by the stake, so tax is already counted. Under the stake one sentence says what the bet costs or brings on average. On the right you see the real odds, how often such a coupon must win and the real chance now. The page refuses two bets from one game and a payout that is not above the stake.

**Real chance now** starts at 50% only when the coupon pays the usual odds or less. The usual odds are those stored with your line for that market, or the default odds in Settings when you have no line there. Higher odds mean that the bookmaker gives your side less than half: with usual odds of 1.85, a coupon at 1.95 starts at 47.4%. For a double the two usual odds are multiplied and the difference is shared equally between the bets. The tax is taken out before the comparison. Then a better or worse line is counted. So a coupon without an edge never looks profitable only because its odds are high. The field shows – until every bet has a game.

![My bets, the Add a coupon tab, on the Demo data](user-guide-assets/app-bets-add.png)

- **Tax in this payout** says what the odds before tax were. It starts from the bookmaker of your line; change it when you place the bet at another one. It never changes the payout you typed, and it is saved with the coupon.

- **A coupon you forgot.** Choose the past NBA date: the games of that night appear, and the coupon is settled at once. It is marked *added later*. Its time is set just before that night's first tipoff and marked as estimated, unless you type another one. A coupon whose games are still ahead is placed now, also when other games of the night have begun.
- If the coupon is from before a balance you confirmed, the page first shows how the difference saved with that balance changes. The money you saw then stays true, so the coupon is not counted twice.
- A coupon typed after tipoff is accepted and marked.
- **A bet on the winner** is settled from the final score, overtime included. It uses the same balance and weekly limit, but it is a test: its profit has a row of its own, *Winner (test)*, and it is in no rate, comparison, simulation or proposal. A double with one such bet counts as a test as a whole. For the winner the page shows no real chance.
- **A bet on a player** has the market **Player**: choose the player, the statistic, the side and the line. It is settled from the player results of [Matchups](#matchups). A player who did not play makes the bet void, and the stake comes back. A double may join a player bet with a bet on another game, never two bets of one game. It uses the same balance and weekly limit. Its profit has a row of its own, and it is in no rate, comparison, simulation or proposal.
- **It is a promotion.** Switch it on for a coupon that uses an offer, and choose the kind. With higher odds and with play without tax the form shows no chance: the payout already holds the offer. The tab Promotions works it out from the normal odds. For a **freebet** type the freebet as the stake and what the bookmaker pays when it wins, usually without the freebet itself: the coupon costs you nothing. For a **refund** say how much comes back after a loss and whether as cash or as a freebet. Cash is counted after a loss. A freebet that comes back is a coupon of its own when you use it. *The other side that covers an offer* is for the bet at the second bookmaker.
- The page says whether the coupon follows the program's proposal, follows the fun plan or is your own choice, and why. The proposal counts as it was shown that evening.

**Portfolio** shows the balance (paid in, less paid out, plus the profit), the open stakes, the profit, the coupons won against the rate you need, the biggest drop of the profit, and the balance beside the money you paid in. A top-up raises both lines, so it never looks like a win.

![My bets, the Portfolio tab, on the Demo data](user-guide-assets/app-bets-portfolio.png)

- **As of the end of NBA date** shows the portfolio as it was then, from everything you have entered by now. A line says how many coupons were added later.
- **Confirm the balance every Sunday.** Type the money your accounts show, without open stakes. A difference is saved as money paid in or out, or as a correction if you say so.
- **A result changed after you confirmed a balance** appears after a corrected score or a new result by hand. Look at the new difference and press *Save the new difference*. Another entry never accepts it along the way, and if that entry changes the same balance, the page shows both together and asks.
- **You and the program** compares the program's picks you bet, your own choices, and the program's picks you skipped (on paper). Singles and doubles are apart. There is no verdict before 100 settled coupons. It compares each group with luck: a 50% chance for every bet, and less when its odds before tax are above your usual ones, by the same rule as on the tab *Add a coupon*. The last profit column leaves out the coupons added later, because one remembers winners more easily. *Winner (test)* has its own row and gets no verdict.
- **Cost and luck** splits the profit of a chosen time: what such coupons cost on average, and the rest, which is luck. In the picture above the coupons should have lost 13.92 PLN and lost 13.62. It counts total and Q1 coupons that were won or lost. Odds below your usual ones count with their higher chance here too. A coupon from before v5.11.0 has no stored chance; one half counts for it at your usual odds, and the page says how many there are.
- **By kind of bet** shows the profit of total and Q1 bets, of winner bets (test), of player bets, of arbitrage pairs and of promotions apart. The balance is one.
- **Where this may end** simulates the rest of the season at your recent pace, stakes and odds, without any edge: each bet has a 50% chance, or less when its odds are above your usual ones. High odds therefore no longer make the end of the season look better. It is not a forecast.

**My coupons** lists every coupon with its result, newest first. Choose one to see each bet, to correct it, to remove it or to set the result by hand. A result by hand wins over the scores until you choose *Automatic* again. It counts from the date you give; the page offers the date of the last game, or today when a game was postponed. An amount you typed is there again when you open the coupon. The box at the top names the coupons that wait for you: after a push or a cancelled game in a double, type what the bookmaker paid.

![My bets, the My coupons tab, on the Demo data](user-guide-assets/app-bets-coupons.png)

**Arbitrage.** Two bookmakers can disagree so much that a bet on each side earns the same whatever happens. With a further bookmaker switched on in Settings, the tab first lists the **pairs between your bookmakers now**, best first, from the last fetch and from what you typed for the bookmaker of your typed lines. Only bookmakers where you can bet take part, never Pinnacle, and only prices at most 10 minutes apart. Usually there is none, and one sentence says so. A pair is often a price that is about to change, so look at both bookmakers first. Below is the calculator for the stakes:

1. Type the market, and for each side the bookmaker, the decimal odds and whether 12% tax is taken from the stake. When you type the bookmaker's name, the tax starts from what Settings says about it, and you can change it. For a total also the line. Then how much you want to bet in all, or a fixed stake on one side.
2. The page shows the sum of 1 divided by the odds (after tax). **Below 1 there is an arbitrage.** It shows both stakes, both payouts, and the profit after rounding, always the smaller of the two. *Lowest odds* says how far the other bookmaker may still fall. Without an arbitrage it says what the two bets would cost.
3. **The lines of a total must be the same.** Over at a lower line than under is a *middle*: you lose a little outside it and win both bets inside it. It is no arbitrage and cannot be saved as a pair. Over at a higher line than under can lose both, so the page refuses it. On a whole line the page shows what a push gives.
4. Before you save, tick the reminders: both odds still stand, both bookmakers count overtime and a postponed game in the same way, and the second bet comes right after the first. Odds typed more than 10 minutes apart get a warning.
5. **Save the pair** stores two linked coupons. They have their own row in the portfolio, and count neither as the program's pick, nor as your own choice, nor toward an edge. Both stakes count in the weekly limit. If only one of the two was placed, say so on **My coupons**; it then becomes an ordinary coupon.

![My bets, the arbitrage calculator, on the Demo data](user-guide-assets/app-bets-arbitrage.png)

How often does it happen? In the local odds of ten foreign bookmakers of 2006–07 to 2017–18, whose times are unknown, the best winner odds gave an arbitrage in about 7% of games, usually below 1%, and the same total line in under 1% of games. With 12% tax on both sides almost none is left. Bookmakers may limit accounts that do this.

**Promotions.** What is an offer of a bookmaker worth? A calculator: it saves nothing and changes no proposal.

1. Choose what the bookmaker gives: a **freebet**, **higher odds**, a **refund** of a lost stake, or **no tax**.
2. Choose the bookmaker of the offer. Its tax starts from Settings, and you can change it. Then type the bet: its odds, and the game with its line if it is on tonight's list. Type the terms: the amount, and if the offer has them the lowest odds, the highest stake, what comes back and how, and the turnover.
3. The page shows what the offer brings on average in PLN and in percent, and how that changes with the odds.
4. Choose the second bookmaker, with its tax, and type its odds of both sides to see what is **sure** when you cover the other side there, and with which stake.

![My bets, the Promotions tab, on the Demo data](user-guide-assets/app-bets-promotions.png)

- **The chance** comes from Pinnacle when a fetch of the last 10 minutes has exactly this line, else from the two odds of your second bookmaker. For a line with odds like 1.85 the page takes one half and says so. Otherwise it gives no value. It never asks our model.
- **A freebet is worth more at high odds,** because its stake is not paid out. It is then lost more often too.
- **Turnover.** *Three times the bonus* means three further bets, and each of them costs the bookmaker's margin. With a large turnover the page says that the offer is worth nothing.
- **An offer is no reason for a larger stake than usual.**
- **I placed it** and **I covered the other side** open the form with the bet, marked as a promotion. Such coupons have a row of their own in the portfolio and count in no edge, reading or comparison. [Formulas with an example of each](METHODOLOGY.md#promotions)

On the Demo a switch above the tabs shows the page without and with a confirmed edge. Both are fictional.

### Enter

**Inputs** has one tab per current NBA date that the last Daily Update listed, marked *today* or *tomorrow*, by the same rule as [Today](#view): it opens on the earliest date with a game that has not tipped off. Then come [Archive](#archive) with the earlier dates and [Roster changes](#roster-changes). On a day without games a box names the next date with games. Each date opens **Game by game**; the switch above it changes to **Table**. Both save the same values to the same file, `data/inputs/games/<date>.json`, with the same checks, so you can mix them.

**Game by game** takes one game at a time, in tipoff order, with a progress line (*Game 2 of 3*). Each step shows:

- the matchup, the tipoff in Poland time, the forecast total (the ensemble, or the Champion in a Fallback row) and the Q1 total of the priced Q1 model;
- what the journal holds: the line, its model signal and status, the flags, the Q1 lines, the closing lines, the issues of the last import, the saved values not imported yet, and those that do not count (see [Saved values and the journal](#saved-values-and-the-journal));
- **NBA injury report**, a link to the official report (the address is a setting);
- the players of each team, each with a status *Available*, *Uncertain* or *Out*, and an **Absences checked** box per team (see [Player statuses](#player-statuses));
- the fields: total line, line notes, Q1 total, Q1 home, Q1 away, Q1 notes, and the closing lines;
- the folded optional fields (see [Your odds, the winner and the market line](#your-odds-the-winner-and-the-market-line)), and **The model does not see something** to mark the game;
- the default odds the lines are stored at, read-only.

**Half points.** Nearly every line of your bookmaker ends in .5, so a whole number gets it by itself: type 221 and 221.5 is saved, type −4 as a handicap and −4.5 is saved. *Will be saved* beside the field shows the value at once. For a real whole line type the decimal, 221.0. This holds for your own total, Q1 lines and handicap. In the market line, a second bookmaker's line, the closing lines and in all odds a whole number stays whole, because other bookmakers often use whole lines. A value that is already saved never changes when the page is opened again.

**Find a player** stands above the statuses and searches all games of the date. An injury report goes from top to bottom, so type *lil*, see Lillard with his team and game, set his status there and type the next name. Accents and capital letters do not matter. A name that is not on the list is said to be not listed: then he changes nothing.

The missing-core flag of a team comes from the statuses of its core five:

- **Absences checked** not ticked: the flag stays blank (unconfirmed), as an empty cell did. A flag saved earlier in the table is kept and shown under the team. If the journal already holds a flag, a blank one keeps it with the statuses behind it, and the page says so. To withdraw a status, set it back and save with **Absences checked** ticked.
- **Absences checked** ticked: the flag is the number of core players marked *Out*: 0, 1 or 2+ for two or more. Tick it with everybody Available to confirm 0. It means that you looked, not that nobody is missing.
- Changing a status ticks **Absences checked** too. Unticking it sets everybody back to the default status.

The buttons:

- **Save and next** saves the game and opens the next one. If a value is invalid, nothing is saved and every problem is listed. A step you did not touch stores no flag.
- **Skip** opens the next game without saving.
- **Back** opens the previous game. Unsaved changes on a step are dropped when you leave it.

Save checks only the game you save, and the table only the games you changed, together with those saved for an older player list (see [Player statuses](#player-statuses)). Every other saved game of the date stays as it is, with its player statuses, also when it is no longer listed.

After the last game a summary lists every game of the date: the saved line, flags, Q1 lines and closing lines, and what is not imported yet. **Import now** there records them in the journal, as it does under the table.

![Inputs, one game of the date, on the Demo data](user-guide-assets/app-inputs-wizard.png)

![Inputs, the open lineups under the statuses, on the Demo data](user-guide-assets/app-inputs-lineups.png)

![Inputs, the summary of the date, on the Demo data](user-guide-assets/app-inputs-summary.png)

**Table** shows each game as one row. You enter:

| Column | What to enter |
|---|---|
| Total line | The full-game total points line, a multiple of 0.5 |
| Line notes | Optional, up to 500 characters |
| Home missing, Away missing | Missing core players: 0, 1 or 2+. The statuses fill it in for a checked team |
| Home checked, Away checked | *Absences checked* of the team; tick it to use the statuses |
| Q1 total, Q1 home, Q1 away | The first-quarter lines, multiples of 0.5 |
| Q1 notes | Optional, up to 500 characters |
| Closing total, Closing Q1 total, Closing Q1 home, Closing Q1 away | The closing lines, from tipoff (see [Closing lines](#closing-lines)) |

Under the table, one box per game, *Players of ...*, holds the statuses of both teams. A flag typed in the table replaces the statuses of that team: its players no longer open other lineups, and the record marks their statuses as *Withdrawn*. The other way round, a flag typed without names is never changed in silence: if you then set statuses that say something else, the table refuses to save until you mark who is out or clear the flag. Game by game names the change before you save.

The read-only columns beside each row show:

- what the journal holds: the stored line, its odds and model signal, the stored flags, Q1 lines and closing lines;
- the line status and the Q1 status;
- the issues the last import reported;
- the players who are not Available, and the core players behind the flags;
- *Not imported yet*: saved values that the next *Import now* records. An amber box under the table lists them too.

Odds are not entered per game. A new line is stored at the default odds on the Settings page, shown in the Odds and Q1 odds columns.

A blank cell keeps the value the journal holds. Q1 values are accepted only for games that have Q1 inputs (regular-season games at a home venue); the Q1 status says when a game has none. On an earlier date only the closing columns can be changed.

![Inputs page on the Demo data](user-guide-assets/app-inputs.png)

#### Read the injury report

At the top of each date. The report fills the player statuses of the whole evening, and nothing is saved before you have seen it.

1. **Open the official report** and save the PDF. The program downloads nothing from the NBA by itself. [Why](DATA_SOURCES.md#nba-injury-report)
2. **Drop the PDF** into the field. Or open *Paste the text instead*, paste the text of all pages and press **Read this text**.
   The PDF is the better way: in it every word has its place, and the page reads the table twice and compares. In a pasted text a reason is shown only when it is clear whose it is.
3. **Look at the table:** each listed player with his status now, the word of the report, the status after the button, and the reason. What changes stands first. Below it stand the players who were not *Available* and whom the report does not name.
4. **Answer the questions**, if there are any.
5. **Take over these statuses.** It saves what the table shows and ticks **Absences checked** for the teams that submitted their report.

![Inputs, a made-up injury report with two teams that have not submitted, on the Demo data](user-guide-assets/app-inputs-report.png)

| The report says | Status |
|---|---|
| Out | **Out** |
| Doubtful, Questionable | **Uncertain** |
| Probable, Available | **Available** |
| Nothing about a listed player, and his team has submitted | **Available**. The report only lists who is not fully available |

- **A team that has not submitted yet** stays as it is and is named, see [below](#teams-that-have-not-submitted).
- **Names.** Accents, capital letters and suffixes such as Jr. do not matter. Only one clear match counts. A name that could be a listed player is asked, also when only half of a double family name fits, and his team waits for your answer. Names of players who are not listed stand in a folded list.
- **Your own status wins when it is later than the report.** It stays, and a question lets you take the one of the report instead. An older one of yours is replaced, with a note. A flag that you typed without names stays until you choose *Use the report*.
- **Long absences and [Roster changes](#roster-changes)** are compared and never changed here.
- **A possible trade is asked:** a listed player whom the report names for another team, or who last played for another team, is never taken for healthy.
- **A newer report** shows only what is new since the last one, also a new name that is not among your listed players. What you changed in between is asked once.
- **Refused, with a sentence and without saving anything:** a report of another date, one older than the last one, one with a missing page or with its pages in another order, and one with another layout. A PDF is also refused when one row is not whole, or when the two readings do not agree on every player and status. Then set the statuses by hand, as below.
- **What was read is kept** in your private data, for a review after the season: the time of the report, statuses and reasons.

On the Demo *Show a made-up report* shows the table with invented entries.

##### Teams that have not submitted

Often only one team of a game has submitted its report. Every team without a complete one is listed under the table, as in the picture above, and beside its players in *Game by game*:

- **Wait:** its report is expected by the time shown, in Poland.
- **Needs you:** that time has passed, or the game starts within 90 minutes. Only these are marked, and they stand first.

The time comes from the [rules of the NBA](DATA_SOURCES.md#when-a-report-is-expected): in most evenings 19:00 to 22:00, earlier for a game in the afternoon. It is only *expected*, because teams are often late. Below the list stands from when on a newer report is worth reading. The page does not look by itself; it counts the time when you open it or click.

**Check by hand** opens the players of that team, with two links to open outside the app: its injuries on ESPN, and Sofascore. You can change or empty both on Settings. The app reads nothing from these pages. Set the statuses, tick **Absences checked** and save. The team then asks for nothing more.

- **A status from an unofficial page is best set to *Uncertain*,** unless the player is surely out.
- **It stays yours, with its time.** When a newer official report names the team, the table shows both and proposes the one of the report. A status that you saved after the time of the report stays, and the page asks.

#### Fetch lines, save and import

After the statuses one button does the rest: it fetches the lines, saves them and starts **Import now**. They are the same three steps as below, with the same checks and the same number of requests.

- **Before it starts,** one line says which bookmakers it asks, how many requests that can cost and how many are left.
- **It fills only what is empty.** What you typed and what is saved stays.
- **It stops at the first step that fails** and says which one. What was done stays done: after a failed fetch nothing is saved, and lines that did arrive wait in their fields.
- It waits while something on the date is not saved yet. A second click or a second window does nothing twice.

Use the single buttons when you want to look at the lines before they are saved.

#### Fetch tonight's lines

One button at the top of each date brings the lines and the exact odds of the whole evening from your bookmaker and puts Pinnacle's beside them. It needs the free OddsPapi key of [Closing lines by themselves](#closing-lines-by-themselves), and the choice of your bookmaker in **Settings → Lines before the games**. Until you choose one, you type your lines by hand as before.

1. **Fetch tonight's lines.** The empty fields of every listed game are filled: total, Q1 total, Q1 home, Q1 away, the handicap and the winner, each with its odds. Beside them stands where they came from, for example *Fortuna, 20:41*. Nothing is saved yet. A whole line stays whole.
2. **Look at them,** game by game or in the table. A line that you type over a fetched one takes the fetched odds away with it: type your own.
3. **Save these lines for all games.** One click saves them, and the page lists what it saved. Player statuses, *Absences checked* and flags stay as they are, game by game, and the evening list still asks for them. **Import now** stays your own click.

![Inputs, the button for all steps and the box with the fetched lines, on the Demo data](user-guide-assets/app-inputs-fetch.png)

- **What you typed wins.** A field with a value is never filled over. If you bet at Betclic, which the source does not have, type your line there: it is stored as a typed line of Betclic.
- **A saved line never moves by itself.** After a later fetch the page says *Total was 221.5, now 223.0*. **Use the new line** takes it, for that game only. A line that you saved after that fetch is not named. Take it only when you would bet at it now. If you took every new line until the start, your line would become the closing line and its closing line value would be about zero for a false reason.
- **A game that is left out** is named with the reason: it has begun, no game of the source fits it with certainty, or your bookmaker has it suspended. A main line that is *closed for the moment* is left out too: the bookmaker is moving it, so fetch again a few minutes later. Games without any odds yet simply stay empty.
- **A large gap to Pinnacle**, 3 points or more in the total or the handicap, asks you to check both before the radar counts it.
- **What the bookmakers showed** is folded: the main line of every market side by side, with the time of the fetch. The odds change until you bet, so look at your bookmaker right before it.
- **Requests.** The first click of a date costs one request for each bookmaker and one for the list of games, a later click one for each bookmaker: 3 and 2 with your bookmaker and Pinnacle, 4 and 3 with a further one. A second click within 3 minutes uses the stored answer. 50 requests of the month stay in reserve for the closing lines. The box says how many are left and for about how many evenings. Nothing is ever fetched by itself.
- **A failure** is one sentence with the reason. Typing, saving and importing work as always.

#### Your odds, the winner and the market line

The switch **Odds, winner, handicap and market line** opens the optional fields of a game. They are folded away until you open them, and the page remembers your choice. Nothing here is needed for a forecast, a price or a grade.

- **Over and Under** odds of the total and the Q1 lines. Empty means the default odds. Odds belong to a line. While the fields are open, what stands in them is saved; while they are folded away, a changed line drops the odds typed for the old one, and the page says so.
- **Winner**: the odds of both teams, overtime included.
- **Handicap** of the home team, for example −4.5 when it gives points, with its two odds.
- **Market line** of the total and the handicap: the middle line of other bookmakers, read from a comparison site, with the number of bookmakers. Tick *Both lines are current* when you have just looked at both; that stores one time for both lines. From a difference of 3 points tick also that you checked both for typing errors.
- After tipoff, the closing odds of the winner and the closing handicap, in the same 7 days as the other closing lines.

An odds pair whose chances add up to less than 1.00 or more than 1.15 is probably a typing error, and the page asks you to confirm it.

![Inputs, the optional odds and lines of a game, on the Demo data](user-guide-assets/app-inputs-odds.png)

#### Player statuses

Each team lists the **eight players with the most minutes over its last 10 games**. The first five are the **core five**, the same players that the missing-core flag has always counted. Inside the two groups the order follows the **minutes per game he played**, shown as *33.8 min per game, 5 of the last 10*, so a star who missed games does not stand below a role player. The order changes only what you see, not who belongs to the core five. Everybody starts as *Available*, with the exceptions below, so you click only what is different.

**Missed the last game.** A listed player who missed his team's last game stands at the top of the list with the number of games missed. After one missed game that is only a mark. From two in a row he starts as **Out**: in the last eight seasons such a player missed the next game too in about 69% of cases, and after three in about 78%. Such a status counts only after you have saved the team as checked, and the page names the ones you have not touched. The words of the injury sources mean:

| The source says | Mark |
|---|---|
| Out | **Out** |
| GTD, Questionable, Doubtful | **Uncertain** |
| Probable, or nothing | **Available** |

**What counts.** Only the core five change the Q1 forecast and its price, because the Q1 correction was measured on the number of missing core players. The statuses of players six to eight are stored for later research and change nothing.

**An uncertain core player.** The page shows at once which lineups are open. The app prices the case that he plays and the case that he does not:

- The main case, which is stored as the forecast, is the one where he plays. This is a convention, not a measured rate. The Evaluation page will show how often it is right.
- The points, the side, P(over) and the plain EV are those of the main case.
- The **cautious EV** is the lowest one over all open lineups, and the grade follows it. If another lineup favours the other side, the grade is PASS. So an uncertain player can lower a grade but never raise it.
- When the grade is lower than it would be in the main case, the reason says *depends on NAME*.
- When you learn before tipoff whether he plays, change his status, save and import. That is an ordinary new revision.

The full-game total, its price and the win probability do not use statuses.

**When the list changes after you saved.** New games can change who the core five are. The import prices the players in the groups they were saved in. When this matters for a player you marked, a box *Saved for an older player list* names him: save the game again to use the present list. After tipoff the game keeps the list it was saved with, so saving a closing line changes no flag.

**One team not checked.** While a team is unchecked, Q1 lines are priced without any flag, as before. All open lineups then have the same price, and the grade is PASS by the default setting.

**Long absences.** Under the eight, a separate group lists the players whom the minutes rule misses: a player who was in the core five on the date of the first game he missed, has missed at least 10 games of this team in a row in this season, and last played for this team.

- When the list does not say how many games he missed, he is shown with *number of missed games not readable*. His first game back then grades every Q1 line of the game PASS, whatever his minutes were. A core player whose last missed games cannot be read starts as *Uncertain*, so the worst lineup decides. The page stays open in both cases.
- Until his first game back his default is *Out*. Change it when he may play. He never counts as a missing core player and never changes the flag.
- Marked *Available* or *Uncertain* for his **first game back**, every Q1 line of that game is graded PASS with the reason *NAME returns after N missed games*, but only when he averaged **at least 24 minutes over his last 10 appearances before the absence**. A player who played less gets a note, and the grades stay. The minutes stand beside his name. The points, probabilities and EVs stay as calculated in both cases. The full-game total keeps its grade and shows the same words as a warning. The 24-minute rule holds for lines priced from v5.7.0 on.
- From his second game on there is only a note, until the minutes rule puts him among the eight. If the return is cancelled, mark him *Out* again before tipoff.
- No points are added for a return: past data showed no stable error of the ensemble in such games.

#### Roster changes

A tab of its own on Inputs, for news that holds for many games, so that you do not click it every evening. Choose the team, then the player from that team's players of this season, most minutes first (or find him with the search box), then what happened:

| Choice | What it asks | What it does |
|---|---|---|
| Traded | The new team | He leaves the old team and joins the new one, both written at once |
| Out for the season | – | Out in every game from that date |
| Out until a date | The date | Out before that date; from then on he starts as *Uncertain*, not as Available |
| Waived | – | Out for that team |
| Signed | The player: one of another team, or a new name | A note on his new team |

- Every entry has the date it starts, today unless you change it, and an optional note. *Add a row* lets you save several players of one trade together.
- **It counts as soon as you save it**, unlike the default after two missed games: the player is Out in every game from that date, with the reason beside his name, and you confirm the team as checked with one click. A status you set in one game wins, for that game only. A game that has started never changes.
- **The flag keeps its meaning.** A player of the core five who was traded or is out for the season still counts as missing until the minutes rule drops him, because the Q1 correction was measured that way.
- A player who joined is only a note, with his minutes per game before, until he has played there. No points are added.
- **Daily Update checks the list against the box scores.** An entry of a player who played ends, and the evening list names him. A game that had already started when you saved the entry does not count: it may be the one in which he was hurt. A listed player who appeared for another team is proposed as *Traded*, with his new team filled in: press *Confirm* or *Not needed*.
- *In force* lists the entries, newest first. *End today*, a correction or *Delete, it was a mistake* saves a new version; every earlier one stays stored.
- Matchups uses the same list, from the next Import now or Daily Update on.

![Inputs, the Roster changes tab, on the Demo data](user-guide-assets/app-inputs-roster.png)

**The record of the statuses.** Import now stores every status of a checked team with the time, and never overwrites one: a change is a new row. After the game, Daily Update adds from the box scores whether the player appeared. Older saved inputs with only 0, 1 or 2+ work as before, and without an uncertain or returning player every price is the same as before.

#### Saved values and the journal

Both modes compare what you saved with the journal, on earlier dates too:

| The page says | What it means | What to do |
|---|---|---|
| *Not imported yet* | The journal does not hold this value yet | Press **Import now** |
| *Stored after tipoff, so late; they do not count* | The journal holds it as a late entry. It is PASS and left out of evaluation; a line stored in time before it still counts | Nothing |
| *Saved but never imported, and can no longer be imported* | The game has left the list, or the 7 days for a closing line are over | Nothing; import on the same day next time |

If a game moves to another date, its line, flags and closing lines of the old date do not count for the new one. The new date opens with empty fields: enter the values again, even when they are the same. A new tipoff on the same date keeps everything.

#### The same game in two tabs

If you save a game in one tab of the browser while another tab still shows the older values, the other tab does not overwrite it:

- With nothing typed there, its fields change to the saved values.
- With something typed there, saving is refused, and a box shows each value that differs: *Saved now* and *On this page*. Nothing is lost until you choose **Keep the saved version** or **Save this page's version**. To combine them, correct the fields first, then save this page's version. In the table, keeping the saved version of one game saves your other changes.

Results works the same way for a final score.

#### Archive

The **Archive** tab holds the earlier dates that are still listed, mostly for their closing lines. Choose one in the date box, newest first; below it are the same Game by game and Table modes.

- The line at the top says how many priced games still have no closing line, and on which dates. A game counts while it has no closing line in any market, neither saved nor in the journal, and its 7 days have not passed.
- If the open date has values you have not saved, choosing another date keeps it open and asks you to save them first, or to press **Discard and open** the other date.
- When no listed game is today's, tomorrow's or still to come, Archive is the only tab, and a message asks you to run Daily Update.

![Inputs, the Archive tab, on the Demo data](user-guide-assets/app-inputs-archive.png)

#### Closing lines

The closing line is **the last pregame line, the one offered just before tipoff, not a live (in-game) line**. Enter it for the games you priced, in the closing fields of the game-by-game mode or the closing columns of the table: the closing total and, for Q1, the closing Q1 total, home and away.

- They are accepted **from tipoff until 7 days after it**. Before tipoff the fields are locked; after 7 days the game leaves the list. Once a date is over, its games are in the [Archive](#archive) tab.
- Saving keeps them in `data/inputs`; **Import now** records them in the journal with the time and the source *manual*. A corrected value is recorded as a new revision; the earlier one stays.
- The lines themselves keep their rules: a total or Q1 line typed after tipoff is still stored as late, PASS, and left out of evaluation.

The Evaluation page turns them into [closing line value](#view).

#### Closing lines by themselves

Nobody can type closing lines at night, and without them no edge can ever be confirmed. So Daily Update can fetch them from a free source, OddsPapi, after its forecasts. It is off until you switch it on:

1. Create a free account at <https://oddspapi.io>. The free plan has 250 requests a month.
2. Save the key as the Windows user variable `ODDSPAPI_API_KEY`, as you did for BALLDONTLIE, and start the app again. The key is never shown, logged or stored by the program.
3. On Operations, under Maintenance, run **Check Closing Line Source**. It looks at finished games with about 7 requests of the month, writes nothing to the journal, and says in plain words what it found: games, teams, the total and Q1 markets, and which bookmakers your plan allows: it asks each of them once. For one example game it shows the planned start, the real start and the closing prices, so you can compare the total with another page. If it fails, it names the question that failed.
4. When the check has passed, open **Settings → Closing lines by themselves**, choose your own bookmaker if it is offered, and switch it on. Only bookmakers that the last check found are offered. Betclic is not covered by the source. That changes nothing for the reading, which always uses Pinnacle.

From then on every Daily Update asks for games that tipped off in the last 7 days, have a priced line and no closing line yet, grades A and B first, oldest first. What counts is the last price of **Pinnacle** before the planned start, or before the real start if the game began earlier, never a live one. When it shows several lines, the one whose two odds are closest is taken. The line of your own bookmaker is stored beside it as a description. **A line you typed yourself always wins.** Any failure is only a warning: the forecasts are complete, and the next update tries again. The step stops at a reserve of 50 requests and says how many games are left. A normal month needs about one request per Daily Update.

**The start date.** When you switch it on for the first time, counting starts on the next NBA date. Earlier A and B lines, for which nobody could have a closing line, then no longer stand in the way of the first reading. The date is stored once and never moves.

**Results** lists the games that can take a manual score now, games with an open result conflict, and games you saved a score for, newest date first. A score can be typed from six hours after the scheduled tipoff, also when the results provider still lists the game as scheduled or in progress; from three hours when the game was last read before its tipoff. Until then the box *Waiting for a final score* names the game and the time. Type a score only when you know that the game was played to its end on that date: a postponed or moved game must not get one. When the provider finishes the game later, it confirms your score or opens a conflict. Enter whole home and away scores from 1 to 250; a tie is refused. Clear both scores of a row to remove it. *Import Manual Results* records them, and Daily Update reads them as well. An open conflict is settled with Resolve Result Conflict on the Operations page.

**Settings** has nine blocks:

- **Training:** seasons, window, review and training thresholds, auto train;
- **Total-line pricing:** default odds, the model signal's A and B minimum EV and A maximum model range, the minimum games for the current bias and the credible level;
- **Q1 pricing and promotion gate:** the same for Q1, whether only confirmed flags are priced, and the Q1 promotion minimum games and non-inferiority margin;
- **Links:** the address of the NBA injury report the Inputs page links to. Blank uses the NBA's page, <https://www.nba.com/players/injury-report>; change it if the NBA moves the report. Only an `https://` address is accepted. The two links for [checking a team by hand](#teams-that-have-not-submitted) stand there too; empty one and it is gone. `{team}` in an address becomes the short name that ESPN gives the team.
- **My bets:** the weekly limit, 5% of the capital unless you change it (1 to 10%). It is kept with your coupons and applies at once.
- **Closing lines by themselves:** the switch and your own bookmaker, see [above](#closing-lines-by-themselves).
- **Lines before the games:** where your lines come from, typed by hand, Fortuna or Superbet; a further bookmaker if you have two accounts; the bookmaker of the lines you type, Betclic at the start; and for each bookmaker you use whether it takes 12% tax from your stake. [My bets](#my-bets) prices every line with the tax of its bookmaker. A bookmaker without an answer counts with 12%; Betclic starts without tax. Your lines come from one fixed bookmaker, never from the better of two for a pick: that would spoil every later reading. Only names that your plan allows are offered.
- **Daily Update by itself:** a switch, off at the start, and the time, see [below](#daily-update-by-itself).
- **A second copy of the backup:** a folder on another drive, empty at the start. Daily Update then copies the newest backup there at most once every 7 days and compares every checksum. Without the drive it says so and goes on. It deletes nothing, there or here.

Each block has its own Save button. A blank field uses the default shown in it. Every block is checked with the control panel's own validators; an invalid value saves nothing and is listed. New line revisions store the default odds and model-signal thresholds in force when they are imported; earlier revisions keep theirs.

#### Daily Update by itself

Windows can start Daily Update once a day, for example at 10:30. When the computer is off at that time, it starts once, some minutes after the computer is on again.

1. In **Settings → Daily Update by itself** set the time, switch it on and save.
2. Open **Commands for PowerShell** there and run the first block yourself, once. The program never creates a task. [The commands, how to look at the task and how to remove it](MAINTENANCE_GUIDE.md#daily-update-by-itself)

![Settings, Daily Update by itself, on the Demo data](user-guide-assets/app-settings-automatic.png)

- It is the same Daily Update as with the button. It does nothing when the switch is off, when an operation is running or when it already ran by itself on that day.
- **It decides nothing for you:** it trains nothing, activates nothing and confirms nothing. What needs an answer is the first item on Today.
- **Today says when it last ran by itself and how that ended.** A day on which the computer was never on is named. Nothing is made up for, because one Daily Update brings in everything that is missing.

#### My view

What do **you** think of a game? Write it down before it starts, also when you do not bet. Otherwise only your bets would be judged, and those you chose.

1. Tap your side in the game: over or under, a Q1 line, or the winner.
2. Type your chance in percent.
3. Tap the reason: absence, rotation or minutes, tired team, style of play, form, the line looks wrong, feeling, or other. A note is optional.
4. Press **Save my view**.

![My view on the Demo data](user-guide-assets/app-my-view.png)

- **The program stays out of sight.** Its pick and grade are not on this page until you switch them on. The view stores whether they were shown. The page cannot know what you saw elsewhere, so write your view before you open Today.
- **The line** is filled in from your stored line, else from the one you typed, else from Pinnacle's last fetch. Change it when you mean another one.
- **You can change or take back a view until the game starts.** Every version stays in the file, and the last one before tipoff counts. After that the page refuses it.
- **It changes nothing:** no proposal, no stake and no forecast.

**How good are your views?** Evaluation → **My view** compares them with the results and with the chance of the line, both by the Brier score: the squared distance between a chance and what happened, so lower is better. It also counts how often the closing line moved your way, and gives the numbers by reason. There is **no verdict below 100 views** with a result, then one at 100, 200, 300 and so on. By reason there are only numbers. [The rule](METHODOLOGY.md#my-own-view)

![Evaluation, My view, on the Demo data](user-guide-assets/app-evaluation-my-view.png)

### Run

**Operations** starts every operation. Each start runs the launcher in the background, so you can keep using the app or close it: the run goes on when you close the browser or the app. See [Operations and confirmations](#operations-and-confirmations).

The **run panel** in the sidebar follows a running operation: its name, elapsed time, step and the end of its log. When the run ends, the panel shows its result: the status line the operation printed, why it stopped if it did, and the newest operation-log entry. Every page then reads the new exports.

## The daily routine

1. **Start the app** with `start_app.cmd` and open <http://127.0.0.1:8501>.
   The evening list at the top of Today says what is still missing, now and after every step. In short: **Daily Update, the injury report, lines and import with one button, My bets, and a fresh look at the bookmaker right before a bet.**
2. **Daily Update.** On Operations, keep the NBA date on today and press *Daily Update*. The sidebar follows the run; it ends with a status line such as `Success | 8 upcoming, …`. Daily Update settles finished games, lists today's games for input and issues the forecasts.
3. **Player statuses.** On Inputs [read the injury report](#read-the-injury-report), look at the table and press *Take over these statuses*. Teams without a report yet are named: *Wait* with a time, or *Needs you* with the button [Check by hand](#teams-that-have-not-submitted).
4. **Lines and import.** Press [Fetch lines, save and import](#fetch-lines-save-and-import). Or use the single steps: [Fetch tonight's lines](#fetch-tonights-lines), look at them, *Save these lines for all games*, and **Import now**. Without a bookmaker in Settings, type them in the next step.
5. **Enter by hand what is left.** Inputs opens on today's games, game by game:
   1. News that holds for many games, such as a trade or a season-ending injury, goes once to [Roster changes](#roster-changes).
   2. Without the PDF of the injury report: open it with the link. Type each name in **Find a player** and set his status there, or for each team mark who is *Out* or *Uncertain* (see [Player statuses](#player-statuses)) and tick **Absences checked**, also when everybody is available.
   3. Enter the total line and the Q1 lines of the game when they were not fetched; a whole number becomes .5 by itself. If you want, open the optional odds and market lines.
   4. Press **Save and next**, or **Skip** a game you do not follow. If a value is invalid, nothing is saved and every problem is listed; correct it and save again.

   The summary after the last game lists the saved values that are not imported yet. The Table mode does the same in one table.
6. **Import now**, after every change by hand. It runs Import Market Lines and then Import Q1 Inputs as one run; Q1 runs even when the line import reports issues. When it ends, the stored columns show the new values, *Not imported yet* is empty and the Issues column shows any problem.
7. **Read the forecasts.** On Today, the Total lines and Q1 tabs show one row per game with the pick, the cautious EV and the grade of the unproven model signal. *Advanced stats* adds the T2 price and the full tables.
8. **Before tipoff, when something changes** (a new line, or you learn that an uncertain player plays or not), correct the game, save and press Import now again. Each import records a new revision.
9. **If you bet**, open [My bets](#my-bets) before tipoff. When its prices are older than 10 minutes, fetch the lines again. Look at the bookmaker right before you bet, and compare the real odds with the lowest ones worth taking. Enter every coupon you place there. On Sunday confirm the balance.
10. **After tipoff, the closing lines.** With [the automatic step](#closing-lines-by-themselves) on there is nothing to do. Otherwise note the last line offered before tipoff, not a live line. From tipoff, enter it in the closing fields of the game and Import now; for an earlier date, open the **Archive** tab, which says which dates still miss one. You have 7 days; Daily Update also imports saved closing lines.
11. **Next day.** Daily Update settles yesterday's games. If a game has no result, the update still issues the forecasts of the other games, ends with Review and names it; Results lists it as soon as a score can be typed. A game where the API and a saved score disagree is there as well. Enter the score, Save, and press *Import Manual Results*, or use *Resolve Result Conflict* for an open conflict.
12. **When the Learning Monitor says so.** Evaluate, train and, if a candidate passes the gate, change the model on Operations (see below).

## Operations and confirmations

| Group | Operations | How they start |
|---|---|---|
| Daily | Daily Update (today or tomorrow), Import now, Import Manual Results | One click |
| Imports | Import Market Lines, Import Q1 Inputs | One click |
| Evaluations | Evaluate Models, Evaluate Ensemble Models, Evaluate Q1 Models | One click |
| Maintenance | Rebuild Team Ratings, Backup Database, Check API Key, Check Closing Line Source | One click |
| Training and corrections | Train New Model, Train Ensemble Candidate, Fit Q1 Model, Train Q1 Challenger, Force API Refresh, Resolve Result Conflict | A step where you enter the values and press Start |
| Typed confirmation | Full Data Refresh, Change Active Model, Change Active Q1 Model | A step where you type FULL or CONFIRM |

Three of the one-click operations, as their help says:

- **Backup Database** saves a verified copy of the journal, the models, your inputs in `data/inputs`, your coupons in `data/bets`, the player forecasts and lines in `data/matchups`, and your odds, market lines, marks and roster changes in `data/market`, with a SHA-256 checksum of every file in `receipt.json`, in a new folder under `data/backups`. It does not copy the API cache or the box scores. If a registered model file is missing or damaged, the run ends with Review and names it. [Backups and recovery](MAINTENANCE_GUIDE.md#7-backups-and-recovery)
- **Check API Key** only checks that `BALLDONTLIE_API_KEY` is set. It sends no request, so a wrong or expired key shows up only in the next operation that calls the API.
- **Check Closing Line Source** asks OddsPapi with about 7 requests of the month whether it has what the program needs and which bookmakers your plan allows. It writes nothing to the journal. [Closing lines by themselves](#closing-lines-by-themselves)

The steps ask for:

- **Train New Model, Train Ensemble Candidate:** an optional reason, which the model registry keeps. A new candidate never becomes active by itself. A new ensemble is registered as the Candidate.
  - Before Train Ensemble Candidate starts, the step shows **Training data through** with the last date it would use. A training stops before the first game without an accepted result. When there is such a game, the step names it with its reason, lists the finished games that would be left out, and starts only after you tick *I have read this and want to train now*. It is better to run Daily Update first and to settle what is left, on Results or with Resolve Result Conflict.
  - **One Candidate per season gets a verdict.** Another one can be trained in the same season only when the first one failed for a technical reason before its verdict. The step then says which Candidate is replaced for good, asks for the technical reason and needs the tick. After a verdict it refuses, and says so. A Candidate of an earlier season that is still counting, or passed and was not activated, is replaced only after the tick too.
  - When Settings have a Rolling window, the step says so: that setting shapes this training too.
  - Train Ensemble Candidate also asks for the **Recipe**: *Five members: M1–M4 and M5b (default)* or *Four members: M1–M4*. Choose four only when M5b has a problem. The recipe cannot be changed after training. The run log starts with the recipe that is trained. With five members it also names up to 5 finished games whose score was corrected since M5b was fitted. If there are more, or a finished game is missing or was added, training stops before it begins and names them. [What to do then](MAINTENANCE_GUIDE.md#6-if--then-)
- **Fit Q1 Model, Train Q1 Challenger:** an optional reason and *Offline*, which uses the stored data only.
  - When final scores were corrected after the ensemble was trained, Fit Q1 Model stops and names them with their effect. Open the step again: it shows the same list, and with *I confirm these corrected games* the operation goes on. More than five corrected games, or a missing or added one, stop it for good until the data is checked.
- **Force API Refresh:** a start and an end date, the end no later than today. If the start is after the last date already read, the dates between are read too.
- **Resolve Result Conflict:** an open conflict, the source whose score to keep, and a reason.
- **Full Data Refresh:** shows the estimated number of API requests and minutes, then asks you to type FULL.
- **Change Active Model, Change Active Q1 Model:** a model from the registry that is not active, or a rollback, and a reason. The step shows the promotion gate evidence of the last evaluation and asks you to type CONFIRM. The operation applies the gate again and refuses a model that does not pass.
  - For an ensemble, Change Active Model shows the ensemble gate instead. Only a Candidate whose gate passed (*Eligible*) is offered, and it can be activated only after 16 Fit Q1 Model has fitted Q1 on its base. The step lists the other ensembles it does not offer, with their state.
  - `ROLLBACK SHADOW` restores the previous Active ensemble and the Q1 model of its base. If that Q1 model does not exist, the operation stops with a notice. `ROLLBACK SHADOW WITHOUT Q1` rolls back anyway, and Q1 then has no forecasts and no prices until 16 Fit Q1 Model fits one.
  - A rollback is final for the ensemble it removes: that ensemble cannot be activated again.
  - After an activation or a rollback run **Daily Update** before you type new lines. Until then a new line of a game that the new Active has not forecast yet is not priced and not stored: the import says *Run Daily Update first*. What you typed stays in the saved inputs, and Daily Update imports it. Prices already stored stay as they are.

Every value is checked before anything starts:

- the operation must be on the fixed list;
- dates must be valid;
- models must be in the registry exports, and conflicts in the conflict exports;
- preferences must be one of the offered values;
- a reason can have at most 500 characters.

A refused start lists the reasons and starts nothing. Python checks the typed word again before Full Data Refresh or a model change does anything.

**One operation at a time.** While an operation runs:

- the start buttons are disabled;
- a second start is refused by the app's own claim on the run;
- an operation started from `update_forecasts.cmd` blocks the app too, and the app names it;
- the launcher keeps its own lock. The lock ends with the process, so an interrupted run never blocks the next one.

Saving inputs is refused as well until the run ends.

**Logs.** Each run has a folder `data/app/runs/<run ID>` with `run.json` (the steps, their exit codes and times) and `output.log` (everything the launcher printed). *Recent runs* on Operations lists them and shows a log. A run whose process disappeared, for example after a restart of the computer, is marked *Ended unexpectedly*.

![Operations page on the Demo data](user-guide-assets/app-operations.png)

![The step of Train Ensemble Candidate with invented games: the last date of the training data and the games left out](user-guide-assets/app-operations-recipe.png)

**After an interrupted run**, for example a crash or a restart of the computer, Operations and Data status show the box *Left by an interrupted run*. It names each file or folder that was left, what it means and whether you may delete it. Daily Update names them in its summary too. The app deletes nothing, and none of it blocks a new run. [What to do after a crash](MAINTENANCE_GUIDE.md#6-if--then-)

## Switching from the workbooks

This is needed once, and only if the workbooks were still your input source in v4.9.1. Data status then says so.

1. Open **Data status**.
2. If it says that no settings are saved in the app, decide first: every setting will use its default. To copy the settings from your workbooks, switch in v4.9.1, which can still read them, and then come back.
3. Press *Use the app as the input source*. It is refused while an operation runs.

Settings, lines and scores already saved in the app stay as they are. Your workbooks are not opened, changed or deleted; they are simply no longer updated. [Old workbooks](MAINTENANCE_GUIDE.md#old-workbooks-in-outputs)

![Data status on the Demo data when the input source still names the workbooks](user-guide-assets/app-status-switch.png)

The files under `data/inputs` are JSON with `"format": 1`:

| File | Content |
|---|---|
| `input_source.json` | `"app"`, when it was switched, and which workbooks the settings were first copied from. If the file is missing or names the workbooks, nothing runs until you switch |
| `settings.json` | The training, market and Q1 settings |
| `games/<NBA date>.json` | The saved lines, flags, Q1 lines and notes of one NBA date |
| `results.json` | The saved manual scores |

The optional values of Inputs are not in these files but in `data/market/market.sqlite3`, where nothing is ever overwritten.

Every file is written whole, through a temporary file, so an interrupted save leaves the previous version.

## Prices, model signals, fair odds and stale data

- **T2 price.** The displayed price of a total line. The Stage 10 study found that the ensemble total adds nothing measurable to the line: the best weight on it is w = 0.03 (95% interval 0.00 to 0.19, 5,942 lines of 2020–21 to 2024–25). T2 prices the line from the forecast moved w of the way from the line, so it shows no measurable edge. [Recalibration protocol](RECALIBRATION_PROTOCOL.md)
- **Model signal (unproven).** The side, EV and A/B/PASS label of the stored price (robust bias v1). They are not betting signals. Against historical bookmaker lines, the 625 total lines labelled A or B in 2025–26 won 48.3% of settled bets at an assumed 1.91, a return of −7.7% of stakes; breaking even needs 52.4%. In 2022–23 to 2024–25 A and B won 49.9% (95% interval 47.8% to 52.0%). The stored price stays fixed as the method the closing-line-value test measures. [Market benchmark protocol](MARKET_BENCHMARK_PROTOCOL.md)
- **Fair odds** are 1 / P of the issued win probability, with no bookmaker margin and no recalibration. The probability is over-confident at the extremes, so fair odds for big favourites are too short. The reliability chart on the Evaluation page shows by how much. [Fair odds and calibration](USER_GUIDE_V41.md#fair-odds-and-win-probability-calibration)
- **Stale.** If the team box scores behind an ensemble forecast did not reach the latest completed NBA date, the forecast still appears, labelled *Stale*. No line is priced with it, and evaluations report it separately.

## Older exports

The app shows whatever the last run wrote. If an export is older than the current code, a page says it lacks some newer columns; they appear after the next Daily Update. If a file does not exist yet, the page says so and names the file. Daily Update writes every export.

## Troubleshooting

| What you see | Why | What to do |
|---|---|---|
| Matchups says *The player model of this season is being prepared* | It is built in pieces by Daily Update | Run Daily Update on the next days, or [build it at once](MAINTENANCE_GUIDE.md#the-player-model-of-matchups) |
| Matchups says *No matchup is saved for this game* | Daily Update has not run on the date of this game yet, or it did not run before tipoff, or it is no regular-season game, or the game was postponed | Before tipoff run Daily Update on the date of the game; later there is nothing to do |
| Matchups says *Player forecasts need the player box scores of earlier seasons* | The files of those seasons are not in the data folder of this computer | The rest of the app works without them. The message names the seasons; see [The player model of Matchups](MAINTENANCE_GUIDE.md#the-player-model-of-matchups) |
| A line of the run says *The player forecasts of the Matchups page were not saved* | Only this step failed. Every other forecast is complete | Run Daily Update again; if it repeats, keep the message |
| My bets says *No lines for tonight yet* | No total or Q1 line of tonight is stored | Enter the lines on Inputs and press Import now |
| My bets says *Suggested stake: 0 PLN* although a pick has the grade A | The grade is the model's own label. No edge over the bookmaker is confirmed | Nothing. *How the stake is decided* shows how far a confirmed edge is |
| A line was saved with .5 although you typed a whole number | Your own bookmaker's lines get .5 by themselves | Type the decimal for a real whole line: 221.0 |
| A game has odds but no EV at your odds | They were typed for another line than the priced one | Look at the odds again on Inputs for the present line, then Save |
| Settings says that *the stored bookmaker was not found by the last check* | The source does not list this name, so it is not asked for. The closing lines of Pinnacle are not affected | Choose a bookmaker from the list, or None, and save |
| *Lines before the games* offers only *Typed by hand* | The plan was not tested yet, or it allows none of the bookmakers | Run Check Closing Line Source on Operations, then look again |
| *This report was not used* on Inputs | The sentence says why: another date, older than the last one, a missing page, or a layout that the page does not know | Save the PDF again and drop it in. If the layout is not known, set the statuses by hand |
| *Something changed after you saw this preview, so nothing was saved* | A status, a line or the report changed after the table was drawn | Look at the table again and press the button |
| A PDF cannot be read because a package is missing | The app was installed before v5.12.0 | `.venv\Scripts\python.exe -m pip install -e ".[app,ensemble]"`, or paste the text |
| *Stopped at: Fetch*, *Save* or *Import* | One step of the button failed, with the reason | What was done before stays. Use the single button of that step when the reason is gone |
| *Daily Update by itself … did not start* or *did not run on …* | An operation was running, the computer was off on that day or the Windows task is missing | Run Daily Update once. [The task](MAINTENANCE_GUIDE.md#daily-update-by-itself) |
| *It has not run today at …* | The computer was off at that time. Windows starts it once, some minutes after it is on again | Wait some minutes, or run Daily Update yourself |
| *The lines were not all fetched* on Inputs | The reason stands there: no answer, no key, no requests left, or the plan does not allow the bookmaker | Type the lines, or try again later. Everything else works |
| My bets says *Your bookmaker no longer shows this line* | At the last fetch your bookmaker had another line | On Inputs press *Use the new line* if you would bet at it, then Import now |
| My bets says *You saved another line on Inputs: import it first* | The journal still holds the earlier line | Press Import now |
| *Fetch closing lines in Daily Update* cannot be switched on | The check of the source has not passed yet | Run Check Closing Line Source on Operations |
| The evening list says that closing lines could not be fetched | The source did not answer, the key is missing or the requests of the month are used up | Read the reason there. The next Daily Update tries again within 7 days; you can also type the lines |
| Two saves: *… changed in another tab* for odds or a roster change | The same value was saved in another tab after this page opened. Nothing was overwritten | Reload the page and save again |
| My bets: *This changes a balance that you confirmed, in a way you have not seen yet* | A balance was confirmed or a result changed after the page was drawn. Nothing was saved | Look at the change that the page shows now, then save again |
| My bets: *… changed in another tab* | A coupon or a payment was saved in another tab after this page opened. Nothing was saved from this one | Reload the page, look at the new values, then save again if you still want to |
| Inputs, Results, Settings and Operations are greyed out with "The app is not the input source yet" | `input_source.json` names the workbooks or is missing | [Switch once](#switching-from-the-workbooks) on Data status |
| "Input source file is not valid" | `data/inputs/input_source.json` was edited or damaged | Press *Use the app as the input source* on Data status; no operation runs until then |
| Buttons are disabled with "… is running" | An operation is running, from the app or from `update_forecasts.cmd` | Wait for it; the sidebar shows its progress |
| "The listed games are not today's or tomorrow's" | No Daily Update has run today | Run Daily Update |
| "Nothing was saved" with a list | A value failed a check, such as a line not on the 0.5 grid, or Q1 values for a game without Q1 inputs | Correct the listed rows and save again; nothing else changed |
| Import now is disabled with "Save the changes first" | The table has unsaved edits | Press Save first |
| A flag stays blank after Save and next | **Absences checked** was not ticked for that team | Tick it (with everybody Available it confirms 0), then save again |
| The closing fields are locked, "A closing line can be entered from tipoff" | The game has not started | Enter the closing line after tipoff |
| "A closing line can be entered up to 7 days after tipoff" | The game tipped off more than 7 days ago | It can no longer be entered; CLV counts the line as having no closing line |
| "… saved again since you opened it" | The game was saved in another tab or window after this page opened | [Choose a version](#the-same-game-in-two-tabs) |
| "The saved inputs of … could not be read" | The file of that date in `data/inputs/games` is damaged. Saving is refused so that nothing is written over it | Move the file away or restore it from a [backup](MAINTENANCE_GUIDE.md#7-backups-and-recovery), then open the page again |
| "Closing lines are taken for games with a priced line" | The game has no priced line with a side | Nothing to do: CLV covers priced lines only |
| *Not imported yet* stays after Import now | The import reported an issue for that game | Read the Issues column and the run log, correct the row, Save, Import now |
| A model change step offers no model, or its start is refused | Only registered models that are not active can be chosen, and the gate must pass | Run the evaluation first and read the gate evidence on Models |
| Console says "start it from the app" | The operation needs values from the app | Start it on Operations |
| A run shows *Ended unexpectedly* | Its process disappeared, for example after a restart | Read its log under `data/app/runs`, then start the operation again |
| *Left by an interrupted run* | A crash, a restart or a closed console cut an operation off | Read what the box says about each file, then run the operation again. Never delete `forecast_ledger.sqlite3-journal` |
| A page says an export "is not there yet" | No operation has written it yet | Run Daily Update |
