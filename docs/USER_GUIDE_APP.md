# Local app guide

The local app runs in a browser on your own computer. It shows today's forecasts, fair odds, priced lines, Q1, evaluation, models and data status. You also enter lines, flags, scores and settings there and start every operation from it.

Python computes every value. The app never writes the exports in `data/exports/current` or the forecast journal itself: operations started from the app run [the launcher](LAUNCHER.md), the same program that `update_forecasts.cmd` opens. The app writes only four folders:

- `data/inputs`: what you enter (input source, settings, lines and flags, manual scores);
- `data/bets`: your coupons, payments and confirmed balances from [My bets](#my-bets);
- `data/matchups`: your player lines from [Matchups](#matchups), beside the player forecasts that Daily Update saves there;
- `data/app/runs`: one folder per run started from the app, with its log.

For the weekly checks, the model lifecycle, the season calendar, backups and what to do when something goes wrong, see the [Maintenance guide](MAINTENANCE_GUIDE.md).

## Install

The app needs the optional `app` dependencies: Streamlit 1.68 or later. Install them once into the project environment, and again after an upgrade that raises the version:

```powershell
.venv\Scripts\python -m pip install -e ".[app,ensemble]"
```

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

The dates are NBA dates (US Eastern): a game at 1:30 in the night in Poland belongs to the NBA date of the evening before. A banner gives the slate status from the last Daily Update. Four tabs follow:

- **Forecasts.** One row per game:
  - tipoff in Poland time;
  - the ensemble's points, margin and home win probability;
  - fair odds for the ensemble and the Champion;
  - whether the M1–M4 models agree;
  - the data status of the forecast.

  In a Fallback row only the Champion issued a forecast.
- **Total lines.** A short table with one row per game: the predicted points of both teams, the line, the **pick** (Over or Under), the **cautious EV** and the **grade**. A game without a line shows its points and an empty pick. When a game is final, a small mark next to the grade gives the result of the pick: *✓ won*, *✗ lost* or *= refunded*.
- **Q1.** The same for the first quarter. The points are the forecast for the stored missing-core flags. The pick is the best of the game's three Q1 lines, with its market, side and line: the highest grade, then the highest cautious EV, then total, home, away. The **Note** says when the missing players were not entered for a team, a player is uncertain or may play his first game back, the data are stale, or the line was priced on an earlier forecast than the points shown. Then it names the points of that forecast, because a stored price stays when a later update issues a new forecast. Total lines says the same under its table.

  **Cautious EV** is the EV if the model's recent average error is at the less favourable end of its likely range. It is the *EV robust* of the full tables, and the grade A, B or PASS uses it. The grades come from the model signal, which has not been shown to beat the line.

  **Advanced stats**, a switch above both tables, shows the full tables instead. It is off when you open the app and keeps your choice until you close or reload the browser tab. The full tables are:
  - **Total lines, Price (T2 shrink to line)**: P(over), P(under), the fair odds of each side (no bookmaker margin; a push returns the stake), the price status and the outcome (OVER, UNDER or PUSH) once the game is final. This is the price to read. It moves the forecast only w = 0.03 of the way from the line towards the ensemble total, so it stays close to one half and shows no measurable edge over the line. It has no side, label or EV: both sides are offered at the same default odds, so an EV would only reflect that assumption. It assumes the line you entered is the bookmaker's main line. When a line belongs to a later season than the weight was fitted for, the Note column says *Refit due*; the weight is still used.
  - **Total lines, Model signal (unproven, tracked for CLV)**: the side, P(over), EV and EV robust at the stored odds, the A, B or PASS label with its reason, and the result (WIN, LOSS or PUSH of that side), from the stored price (robust bias v1). The stored price stays fixed so that the closing-line-value test can measure it; against historical lines it found no edge.
  - **Q1**: for each Q1 line (total, home and away) the line, the side that the EV and model signal refer to, P(over), the EV, the EV robust, the model signal (unproven) with its reason and the result, and the uncertain and returning players. Q1 lines have no T2 price: there is no historical test of Q1 lines against the market. The Game column stays in view while you scroll the table sideways.

    EV averages over the uncertain forecast bias. EV robust is the lower EV at the two ends of the bias interval. When a player is uncertain it is the lowest of the possible lineups (see [Player statuses](#player-statuses)). It sets the model signal.
- **Game detail.** For one game:
  - each model's projection, the range of the ensemble's members and the ensemble's 80% and 95% intervals. The members are M1–M4, and M5b when the Active ensemble has five members; the page names them;
  - the T2 price of the stored line and, below it, the model signal;
  - the line ladder: with a stored line, alternative lines priced with T2 around it; without one, the model ladder, marked unproven;
  - a **lineup note** when the stored Q1 flags say one team is missing two or more core players and the other none. The full-game forecast does not know lineups: in 2022–23 to 2024–25 it overrated such a depleted home team by about 4.3 points of margin (216 games) and underrated the home team by about 3.3 points when only the away team was depleted (224 games). The note is information, not a correction;
  - the three stored Q1 lines with their pick, cautious EV, grade and reason;
  - with an uncertain player, the **possible lineups**: who plays, the Q1 points, and the cautious EV of each stored line, with the worst case marked (see [Player statuses](#player-statuses));
  - the Q1 scenario grid for every flag combination, the Q1 ladder, and the listed players of both teams with their stored statuses.

When a player may play his first game after a long absence, a box above Total lines and in Game detail names him. The full-game total keeps its grade, but no model knows about the return.

![Today page on the Demo data](user-guide-assets/app-today.png)

![Total lines on the Demo data, the short view](user-guide-assets/app-today-lines.png)

![Q1 on the Demo data, the short view with uncertain and returning players](user-guide-assets/app-today-q1.png)

![Total lines on the Demo data with Advanced stats on: the T2 price above the model signal](user-guide-assets/app-today-advanced.png)

![Game detail on the Demo data: the possible lineups of a game with an uncertain player](user-guide-assets/app-today-detail.png)

**Summary** shows in plain words what the model's picks would have earned if you had followed them. Nothing on it was really bet, and it changes nothing: the page only reads the exports. It counts the same lines, results and odds as the Evaluation page: the last valid line before tipoff, at its stored odds, without stale data. A refunded bet (a push) gives the stake back. There is no tax.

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

The four tabs:

- **Tonight.** The bets of the current NBA date by your rules, the money at stake, the result if all win or all lose, and one list of the bets and of the graded lines that were not chosen (Profit says *not bet*). A bet that has no result yet says *waiting*. One sentence says whether the record supports betting real money. *Check first* lists what the app knows: a depleted team that the full-game forecast does not know about, a player who may play his first game after a long absence, an uncertain player, missing players not entered, stale data, a game that has started, a line that was changed after the first tipoff (*Best per day* only), and the age of the line. From 6 hours on it asks you to check the line again. A blue box names the games with more than one bet, because such bets often win or lose together.
- **Results.** The profit or loss, the win rate next to the rate needed to break even, the return per 100 PLN staked next to that of coin flips at the same odds, and the biggest drop from the best point. Below them is the list of exactly these bets, and then a chart. The chart shows the profit over time; about 99 of 100 runs of coin-flip bets would end inside the shaded range. Below it is the win rate of every finished pick by grade and market, whatever your strategy and stakes.
- **Strategies.** The three strategies in one table and on one chart. Compare the return per 100 PLN, not the profit: more bets put more money at risk. It is a scoreboard, not a recommendation. Under the table you choose which of the three strategies the list of bets shows; it starts with the one selected above.
- **Every bet.** All finished picks, newest first. *not bet* marks those that your strategy or your stakes skipped. *Refunded, game postponed* marks a bet whose game was postponed or moved after the choice. It is not counted as a settled bet, because Evaluation has no result for it. With *Best per day*, the note *Earlier version of the line* marks a bet on a line that was changed after the first tipoff of the night: the bet uses the version stored before it, so it can differ from the line on Evaluation.

**The lists of bets** on Tonight, Results and Strategies follow the team, market, period, strategy and stakes you chose, so their rows are exactly the bets behind the numbers above them, newest first: the NBA date, the game, the pick, the grade, the cautious EV, the result and the profit. Bets without a result are not part of the numbers on Results and Strategies; a line under the list says how many are waiting. The cautious EV is the one stored with the line. A line from before v4.4.0 has none: the column shows its stored plain EV, marked *EV, older method*. The two are not comparable, because the plain EV does not allow for an average error of the model. Every bet has the same column.

**Can this be trusted yet?** Only one view gets a verdict: the main rules with all teams, all markets and the whole season. It is read at 100, 200, 300 and so on settled bets, and stays the same in between unless a result arrives late or is corrected. Before 100 it says *Too early to say*; then the result was better than luck usually gives, no sign of skill, or worse than luck usually gives. Every other view only describes. Even without any skill, *Better than luck usually gives* would appear at some reading in about 1 season in 80 with 300 settled bets, and in about 1 in 40 with 1,200.

**Past tests do not support betting real money.** On full-game lines of 2022–23 to 2024–25 each of the three strategies, and a graded line picked at random, lost about 8 PLN per 100 PLN staked at odds of 1.85; coin flips lose 7.50 PLN. Q1 lines were not tested. A and B are the model's own labels: on the totals of those seasons they won 49.7%, and PASS 51.6%. In 2025–26 A and B were ahead of PASS at odds of 1.85 (49.3% to 47.7%) but not at 1.91 (48.3% to 48.4%). The numbers come from the project's [Stage 12 study](METHODOLOGY.md#team-lines-and-strategies-stage-12-no-added-information).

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

![Closing line value on the Demo data](user-guide-assets/app-evaluation-clv.png)

The **Players** tab compares the saved player forecasts of [Matchups](#matchups) with what the players did: the number of player-games, and for each statistic the average error of the forecast next to that of the season average. *Real less forecast* is the average miss, so a value below zero means that we forecast too much. No conclusion below 500 player-games.

![The Players tab of the Evaluation page, Demo data](user-guide-assets/app-evaluation-matchups.png)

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

**Teams** shows the Elo ranking on a date and the rating history of up to three teams.

**Data status** covers:

- the input source;
- what an interrupted run left behind, if anything;
- the last full-game and Q1 operations;
- the operation log;
- data completeness and team box-score freshness;
- the journal's schema version and size;
- every export with its age;
- the backups.

#### Matchups

The date and the game are chosen as on Today. The page reads its own file, `data/matchups/matchups.sqlite3`, which **Daily Update** fills before the games. Nothing here changes another forecast, a price, a grade or the journal, and nothing here is a reason to bet: no test has shown an edge over a bookmaker's line on players. Only regular-season games of this season with a home court are covered.

![Matchups, the game and the positions, on the Demo data](user-guide-assets/app-matchups-game.png)

**The game and a blowout.** Our margin, and how often such a game ends 15 or more and 20 or more points apart, whoever wins. For 20 or more the chance comes from our margin and from how far past margins were off. For 15 or more that calculation did not pass its test, so the page shows the share of all games since 2018–19, the same number for every game. One sentence says what a blowout does to starters: they play less and produce less, but nobody can see it well enough before the game to improve a player's forecast. So a likely blowout is information, and the numbers below do not contain it.

**Positions.** For both teams, the expected change of points, rebounds, assists and made threes in percent against a normal game of that team. +4% means 4% more than usual. It holds two things: the pace of the two teams together, and what the opponent allows, compared with what his earlier opponents were expected to produce. A team that only met weak centres therefore does not look like a good defence. The study found that the opponent's record against **one position** improves no forecast, so guards, forwards and centres show the number of the whole team. A darker colour is a bigger change in either direction. The percentages for points, rebounds and threes were about right on average. For assists the real change in 2025–26 was about 1.5 times the one shown.

**Advanced stats** adds, for each team: pace and opponent apart, and the raw average per game the opponent allowed to each position, with the number of games behind it. Read the raw average as history. As a forecast it was worse than knowing nothing about the position.

![Matchups, a player with what moved his forecast, on the Demo data](user-guide-assets/app-matchups-player.png)

**Player.** Choose the team, then one of the players of Inputs. The table shows the forecast for this game next to his season average and his last 10 games, for points, rebounds, assists, threes, steals + blocks and minutes.

- **80% range:** in about 8 of 10 games he ends inside it. It held in 80% to 82% of the player-games of 2025–26 for all five statistics, so all five show it. If a statistic misses that test in a later study, the page says so and leaves its range out.
- **What moved the forecast** goes in steps from his average to the forecast, in points, rebounds and so on: minutes, form, pace, opponent, absent teammates and *Other inputs*, which is what the model adds beyond the simple formula.
- **Out** on Inputs: he gets no forecast, and his teammates' forecasts change.
- **Uncertain** on Inputs: his teammates show two forecasts, one with him and one without him. With several uncertain players the first table counts all of them in, the second counts all of them out.
- **No statuses saved** for a team: the page assumes that everybody who played in the team's last game plays again. The caption above the table says so.
- **Back from a long absence:** a warning. Nobody knows how many minutes he will get.
- **Averages only:** a player with fewer than 20 expected minutes or fewer than 10 games gets no forecast, because the study did not test such players.

Statuses count from the next **Import now** or Daily Update on. If they changed on Inputs since, the page says so. A forecast is never overwritten: every change is saved as a new version with its time, up to tipoff.

**My player lines** is optional. Choose a player, a statistic, the line and, if you like, both odds, for a game that has not started. After the game add the closing line, within 7 days, as for your other lines. The table shows your line next to our forecast, and later what the player did. *Void* means he did not play. *Game moved* means the game was played on another date than the one you typed the line for: such a line stays without a result. There is deliberately no grade, no EV, no chance of over and no recommended side: the probability of going over a line failed its clean test for points. A correction is saved as a new version. *Withdraw* takes a line out of the list.

After the season the lines answer one question: does the closing line move toward our forecast? The first reading is at 100 lines with a closing line. [Matchups protocol](MATCHUPS_PROTOCOL.md#reading-my-player-lines-after-the-season)

**The first days.** The player model has to be built once a season from the stored box scores. Daily Update does it in pieces of up to 40 seconds, so the page may say *The player model of this season is being prepared: step 5 of 13* for up to 13 updates. The [Maintenance guide](MAINTENANCE_GUIDE.md#the-player-model-of-matchups) shows how to build it at once, which takes about five minutes.

#### My bets

The page has four tabs. It never changes a forecast, a price, a grade or the journal, and everything you type there goes to one private file, `data/bets/bets.sqlite3`. A correction is saved as a new version; nothing in the file is overwritten. [How the numbers are made](METHODOLOGY.md#my-bets-real-chance-stake-and-choice)

**Tonight** answers one question: what is worth betting on this NBA date? Usually the answer is **Bet nothing tonight**, because the program has no proven edge over the bookmaker.

![My bets, the Tonight tab without an edge, on the Demo data](user-guide-assets/app-bets-tonight.png)

- **The headline** is *Bet nothing tonight*, *One single tonight* (or more), or *One double tonight*, with one sentence why. *No lines for tonight yet* and *No games tonight* say that there is nothing to judge.
- **Capital** is your last confirmed balance with the results since then. **Left this week** is what remains of the weekly limit; every coupon you placed counts. Without a confirmed balance nothing is proposed.
- **Bookmaker**: *No tax* or *12% tax*. The tax takes 12% of the stake, so odds of 1.85 are really 1.63. The page remembers your choice.
- **Choice for this evening**: *Best per game* allows one bet from each game. *Best per day* allows only the first bet and no double, for this evening only. Neither of them makes a bet where there is no edge.
- **A proposed coupon** shows the stake, the payout, the lowest real odds that are still worth taking and the average gain. If a grade depends on an uncertain player, the name is there. **I placed this coupon** opens the filled form of the next tab.
- **Why this answer** lists tonight's A and B picks: the real chance, the chance needed at your odds, the second line and the decision. The **real chance** of a pick is 50%, because the odds stored with your lines stand for two equal sides, until one of two things shows an edge: your earlier lines were clearly better than the closing lines, or a second bookmaker shows that your line is off. The model's own EV is not used, because past tests found no edge in it.
- **How close is a confirmed edge?** shows for the full game, the Q1 total and the Q1 total of one team how far the lines moved your way, at the cautious end, and how much your odds need. A group is read only at 100, 200, 300… lines with a closing line, so **enter the closing lines**: without them nothing can ever be confirmed. The cautious end is the low end of the same 99% interval as in the reading under **Evaluation → Closing line value**. *Too few dates* under a group means that its last reading counts as 0 points.
- **Fun plan** is off when you start. When it is on and nothing has an edge, the page offers one small coupon, 1% of the capital, at most one per night and three per week. It costs money on average, and the page says how much. It is not a recommendation.

![My bets with a confirmed edge, a fictional example of the Demo](user-guide-assets/app-bets-edge.png)

**A second bookmaker (optional).** Type the bookmaker's name once, then its line beside a pick. The page names the better line and saves it at once with the time; empty the field to remove it. The difference counts for the chance and the stake only when **both lines were typed at most 10 minutes apart**:

- *My line is still 224.5* stores the present time for your own line. Press it after you have looked at your bookmaker again.
- *Both are still right* does the same for both lines.
- From a difference of 3 points (1.5 in Q1) the page asks you to look at both lines again before it counts them. Usually one of them is a typing error or an old line. After you enter a new line of your own it asks again.

**Add a coupon.** Copy it from the bookmaker: the NBA date, single or double, for each bet the game, the market, the side and the line on the coupon, then the stake and *Coupon pays if it wins*, stake included. The real odds are the payout divided by the stake, so tax is already counted. On the right you see the real odds, how often such a coupon must win, the real chance now and what the coupon costs or gives on average. The page refuses two bets from one game and a payout that is not above the stake.

**Real chance now** starts at 50% only when the coupon pays the usual odds or less. The usual odds are those stored with your line for that market, or the default odds in Settings when you have no line there. Higher odds mean that the bookmaker gives your side less than half: with usual odds of 1.85, a coupon at 1.95 starts at 47.4%. For a double the two usual odds are multiplied and the difference is shared equally between the bets. The tax you chose on *Tonight* is taken out before the comparison. Then a better or worse line is counted. So a coupon without an edge never looks profitable only because its odds are high. The field shows – until every bet has a game.

![My bets, the Add a coupon tab, on the Demo data](user-guide-assets/app-bets-add.png)

- **A coupon you forgot.** Choose the past NBA date: the games of that night appear, and the coupon is settled at once. It is marked *added later*. Its time is set just before that night's first tipoff and marked as estimated, unless you type another one. A coupon whose games are still ahead is placed now, also when other games of the night have begun.
- If the coupon is from before a balance you confirmed, the page first shows how the difference saved with that balance changes. The money you saw then stays true, so the coupon is not counted twice.
- A coupon typed after tipoff is accepted and marked.
- The page says whether the coupon follows the program's proposal, follows the fun plan or is your own choice, and why. The proposal counts as it was shown that evening.

**Portfolio** shows the balance (paid in, less paid out, plus the profit), the open stakes, the profit, the coupons won against the rate you need, the biggest drop of the profit, and the balance beside the money you paid in. A top-up raises both lines, so it never looks like a win.

![My bets, the Portfolio tab, on the Demo data](user-guide-assets/app-bets-portfolio.png)

- **As of the end of NBA date** shows the portfolio as it was then, from everything you have entered by now. A line says how many coupons were added later.
- **Confirm the balance every Sunday.** Type the money your accounts show, without open stakes. A difference is saved as money paid in or out, or as a correction if you say so.
- **A result changed after you confirmed a balance** appears after a corrected score or a new result by hand. Look at the new difference and press *Save the new difference*. Another entry never accepts it along the way, and if that entry changes the same balance, the page shows both together and asks.
- **You and the program** compares the program's picks you bet, your own choices, and the program's picks you skipped (on paper). Singles and doubles are apart. There is no verdict before 100 settled coupons. It compares each group with luck: a 50% chance for every bet, and less when its odds before tax are above your usual ones, by the same rule as on the tab *Add a coupon*. The last profit column leaves out the coupons added later, because one remembers winners more easily.
- **Where this may end** simulates the rest of the season at your recent pace, stakes and odds, without any edge: each bet has a 50% chance, or less when its odds are above your usual ones. High odds therefore no longer make the end of the season look better. It is not a forecast.

**My coupons** lists every coupon with its result, newest first. Choose one to see each bet, to correct it, to remove it or to set the result by hand. A result by hand wins over the scores until you choose *Automatic* again. It counts from the date you give; the page offers the date of the last game, or today when a game was postponed. An amount you typed is there again when you open the coupon. The box at the top names the coupons that wait for you: after a push or a cancelled game in a double, type what the bookmaker paid.

![My bets, the My coupons tab, on the Demo data](user-guide-assets/app-bets-coupons.png)

On the Demo a switch above the tabs shows the page without and with a confirmed edge. Both are fictional.

### Enter

**Inputs** has one tab per current NBA date that the last Daily Update listed, marked *today* or *tomorrow*, by the same rule as [Today](#view): it opens on the earliest date with a game that has not tipped off. The last tab, [Archive](#archive), holds the earlier dates. Each date opens **Game by game**; the switch above it changes to **Table**. Both save the same values to the same file, `data/inputs/games/<date>.json`, with the same checks, so you can mix them.

**Game by game** takes one game at a time, in tipoff order, with a progress line (*Game 2 of 3*). Each step shows:

- the matchup, the tipoff in Poland time, the forecast total (the ensemble, or the Champion in a Fallback row) and the Q1 total of the priced Q1 model;
- what the journal holds: the line, its model signal and status, the flags, the Q1 lines, the closing lines, the issues of the last import, the saved values not imported yet, and those that do not count (see [Saved values and the journal](#saved-values-and-the-journal));
- **NBA injury report**, a link to the official report (the address is a setting);
- the players of each team, each with a status *Available*, *Uncertain* or *Out*, and an **Absences checked** box per team (see [Player statuses](#player-statuses));
- the fields: total line, line notes, Q1 total, Q1 home, Q1 away, Q1 notes, and the closing lines;
- the default odds the lines are stored at, read-only.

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

#### Player statuses

Each team lists the **eight players with the most minutes over its last 10 games**. The first five are the **core five**, the same players that the missing-core flag has always counted. Everybody starts as *Available*, so you click only the exceptions. The words of the injury sources mean:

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

- Until his first game back his default is *Out*. Change it when he may play. He never counts as a missing core player and never changes the flag.
- Marked *Available* or *Uncertain* for his **first game back**, every Q1 line of that game is graded PASS with the reason *NAME returns after N missed games*. The points, probabilities and EVs stay as calculated. The full-game total keeps its grade and shows the same words as a warning.
- From his second game on there is only a note, until the minutes rule puts him among the eight. If the return is cancelled, mark him *Out* again before tipoff.
- No points are added for a return: past data showed no stable error of the ensemble in such games.

**The record.** Import now stores every status of a checked team with the time, and never overwrites one: a change is a new row. After the game, Daily Update adds from the box scores whether the player appeared. Older saved inputs with only 0, 1 or 2+ work as before, and without an uncertain or returning player every price is the same as before.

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

**Results** lists the games that can take a manual score now, games with an open result conflict, and games you saved a score for, newest date first. A score can be typed from six hours after the scheduled tipoff, also when the results provider still lists the game as scheduled or in progress; from three hours when the game was last read before its tipoff. Until then the box *Waiting for a final score* names the game and the time. Type a score only when you know that the game was played to its end on that date: a postponed or moved game must not get one. When the provider finishes the game later, it confirms your score or opens a conflict. Enter whole home and away scores from 1 to 250; a tie is refused. Clear both scores of a row to remove it. *Import Manual Results* records them, and Daily Update reads them as well. An open conflict is settled with Resolve Result Conflict on the Operations page.

**Settings** has five blocks:

- **Training:** seasons, window, review and training thresholds, auto train;
- **Total-line pricing:** default odds, the model signal's A and B minimum EV and A maximum model range, the minimum games for the current bias and the credible level;
- **Q1 pricing and promotion gate:** the same for Q1, whether only confirmed flags are priced, and the Q1 promotion minimum games and non-inferiority margin;
- **Links:** the address of the NBA injury report the Inputs page links to. Blank uses the NBA's page, <https://www.nba.com/players/injury-report>; change it if the NBA moves the report. Only an `https://` address is accepted.
- **My bets:** the weekly limit, 5% of the capital unless you change it (1 to 10%). It is kept with your coupons and applies at once.

Each block has its own Save button. A blank field uses the default shown in it. Every block is checked with the control panel's own validators; an invalid value saves nothing and is listed. New line revisions store the default odds and model-signal thresholds in force when they are imported; earlier revisions keep theirs.

### Run

**Operations** starts every operation. Each start runs the launcher in the background, so you can keep using the app or close it: the run goes on when you close the browser or the app. See [Operations and confirmations](#operations-and-confirmations).

The **run panel** in the sidebar follows a running operation: its name, elapsed time, step and the end of its log. When the run ends, the panel shows its result: the status line the operation printed, why it stopped if it did, and the newest operation-log entry. Every page then reads the new exports.

## The daily routine

1. **Start the app** with `start_app.cmd` and open <http://127.0.0.1:8501>.
2. **Daily Update.** On Operations, keep the NBA date on today and press *Daily Update*. The sidebar follows the run; it ends with a status line such as `Success | 8 upcoming, …`. Daily Update settles finished games, lists today's games for input and issues the forecasts.
3. **Enter the lines and flags.** Inputs opens on today's games, game by game:
   1. Open the injury report with the link. For each team, mark who is *Out* or *Uncertain* (see [Player statuses](#player-statuses)) and tick **Absences checked**, also when everybody is available.
   2. Enter the total line and the Q1 lines of the game.
   3. Press **Save and next**, or **Skip** a game you do not follow. If a value is invalid, nothing is saved and every problem is listed; correct it and save again.

   The summary after the last game lists the saved values that are not imported yet. The Table mode does the same in one table.
4. **Import now.** Press *Import now*. It runs Import Market Lines and then Import Q1 Inputs as one run; Q1 runs even when the line import reports issues. When it ends, the stored columns show the new values, *Not imported yet* is empty and the Issues column shows any problem.
5. **Read the forecasts.** On Today, the Total lines and Q1 tabs show one row per game with the pick, the cautious EV and the grade of the unproven model signal. *Advanced stats* adds the T2 price and the full tables.
6. **Before tipoff, when something changes** (a new line, or you learn that an uncertain player plays or not), correct the game, save and press Import now again. Each import records a new revision.
7. **After tipoff, the closing lines.** Note the last line offered before tipoff, not a live line. From tipoff, enter it in the closing fields of the game and Import now; for an earlier date, open the **Archive** tab, which says which dates still miss one. You have 7 days; Daily Update also imports saved closing lines.
8. **If you bet**, open [My bets](#my-bets) before tipoff, and enter every coupon you place there. On Sunday confirm the balance.
9. **Next day.** Daily Update settles yesterday's games. If a game has no result, the update still issues the forecasts of the other games, ends with Review and names it; Results lists it as soon as a score can be typed. A game where the API and a saved score disagree is there as well. Enter the score, Save, and press *Import Manual Results*, or use *Resolve Result Conflict* for an open conflict.
10. **When the Learning Monitor says so.** Evaluate, train and, if a candidate passes the gate, change the model on Operations (see below).

## Operations and confirmations

| Group | Operations | How they start |
|---|---|---|
| Daily | Daily Update (today or tomorrow), Import now, Import Manual Results | One click |
| Imports | Import Market Lines, Import Q1 Inputs | One click |
| Evaluations | Evaluate Models, Evaluate Ensemble Models, Evaluate Q1 Models | One click |
| Maintenance | Rebuild Team Ratings, Backup Database, Check API Key | One click |
| Training and corrections | Train New Model, Train Ensemble Candidate, Fit Q1 Model, Train Q1 Challenger, Force API Refresh, Resolve Result Conflict | A step where you enter the values and press Start |
| Typed confirmation | Full Data Refresh, Change Active Model, Change Active Q1 Model | A step where you type FULL or CONFIRM |

Two of the one-click operations, as their help says:

- **Backup Database** saves a verified copy of the journal, the models, your inputs in `data/inputs`, your coupons in `data/bets` and the player forecasts and lines in `data/matchups`, with a SHA-256 checksum of every file in `receipt.json`, in a new folder under `data/backups`. It does not copy the API cache or the box scores. If a registered model file is missing or damaged, the run ends with Review and names it. [Backups and recovery](MAINTENANCE_GUIDE.md#7-backups-and-recovery)
- **Check API Key** only checks that `BALLDONTLIE_API_KEY` is set. It sends no request, so a wrong or expired key shows up only in the next operation that calls the API.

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

**After an interrupted run**, for example a crash or a restart of the computer, Operations and Data status show the box *Left by an interrupted run*. It names each file or folder that was left, what it means and whether you may delete it. The app deletes nothing, and none of it blocks a new run. [What to do after a crash](MAINTENANCE_GUIDE.md#6-if--then-)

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
| My bets proposes nothing although a pick has the grade A | The grade is the model's own label. No edge over the bookmaker is confirmed | Nothing. *How close is a confirmed edge?* shows how far it is |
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
