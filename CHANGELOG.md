# Changelog

## v5.12.1: Teams that have not submitted their injury report

- **Wait or act.** For each team without a complete report the app says *Wait*, with the time by which its report is expected in Poland, or *Needs you*: that time has passed, or the game starts within 90 minutes. Only the second is marked, and it stands first. You see it under the table of the report, beside the team on Inputs and in the evening list. [Guide](docs/USER_GUIDE_APP.md#teams-that-have-not-submitted) · [Rule and source](docs/DATA_SOURCES.md#when-a-report-is-expected)
- **Check by hand,** a button at such a team, opens its players with two links to pages that you read yourself: the team's injuries on ESPN, and Sofascore. Both links are settings and can be empty. The app reads nothing from them.
- **A newer report:** the page says from when on it is worth reading again. There is no timer and no download.
- **A status of yours that an official report replaces** is named with the time at which you saved it. The rules are those of v5.12.0.
- Forecasts, prices, grades, stakes, readings and the journal are identical to v5.12.0 for the same inputs, and that version still opens every file.

## v5.12.0: The evening with fewer clicks

- **Read the injury report,** a box on Inputs: drop in the PDF of the official report or paste its text, look at one table of the evening, and take the statuses over with one button. The teams that submitted are ticked as checked, the others are named. An unclear name is asked and never guessed. A status of yours that is later than the report stays. Long absences and Roster changes are only compared. A newer report shows only what is new. The program downloads nothing from the NBA. The reader was checked with real reports: every word is taken by its place on the page, and a second reading has to agree on every player and status. [Guide](docs/USER_GUIDE_APP.md#read-the-injury-report) · [Source](docs/DATA_SOURCES.md#nba-injury-report)
- **Fetch lines, save and import,** one button for the three steps, with the same checks and the same number of requests. It stops at the first step that fails and never replaces a typed or saved value. [Guide](docs/USER_GUIDE_APP.md#fetch-lines-save-and-import)
- **The evening list** on Today starts with the three steps of the evening and says which one is still missing.
- **Daily Update by itself,** off at the start: Windows starts it once a day with a task that you create yourself, or once the computer is on again when it was off at that time. It trains, activates and confirms nothing; a question waits on Today. Today also says when it last ran and names a day on which the computer was never on. [Commands](docs/MAINTENANCE_GUIDE.md#daily-update-by-itself)
- **A second copy of the backup** in a folder on another drive, off at the start: at most once every 7 days, with every checksum compared. Nothing is ever deleted. [Rule](docs/MAINTENANCE_GUIDE.md#the-second-copy)
- **Correction in [Research](docs/RESEARCH.md):** the gap study used all 505 games to 31 December 2026. 21 December is the end of the games for our Q1 forecast only.
- **One new package** in the extra `app`: `pypdf`, which reads the text of a PDF. Without it the text can still be pasted. After an update: `pip install -e ".[app,ensemble]"`.
- Forecasts, prices, grades, stakes, readings and the journal are identical to v5.11.1 for the same inputs, and that version still opens every file.

## v5.11.1: The tax belongs to the bookmaker, the cost at low odds, and a study on real prices

- **The tax of each line** on My bets is now that of its bookmaker, as Settings says, in the proposal, the table beside Pinnacle, the double, the needed gap and the cost. Before, one switch counted for every line of the evening. The switch is left for lines whose bookmaker is not known. Where Settings has no answer yet, 12% counts and the page asks once; Betclic starts without tax. [Rule](docs/METHODOLOGY.md#stake)
- **A double** never joins lines of two bookmakers.
- **A hint:** when only the tax keeps a line from paying, the page names the bookmaker without tax where a look is worth it. It proposes no coupon there.
- **Settings** asks for each bookmaker whether it takes tax. **Promotions** has a choice of the bookmaker. There, in **Arbitrage** and in the form of a coupon the tax starts from the chosen bookmaker and can be changed.
- **What a bet costs** now goes by the odds in both directions, so odds below the usual ones no longer look almost twice as expensive as they are. Proposals, stored chances and readings keep the careful one half. [Why they differ](docs/METHODOLOGY.md#what-a-bet-costs)
- **Research on real bookmaker prices:** the protocol, the code and the two main answers, both "not known". The descriptions of the prices are kept private. [Study](docs/ODDS_HISTORY_PROTOCOL.md)
- **Q1 grades** have a sentence beside them wherever they are shown: on real lines from 2026, A and B did no better than blind bets. The grades and their label are unchanged.
- **The next test** is fixed before any of its games was scored, with the decision that follows from it. [Protocol for April 2027](docs/APRIL_2027_PROTOCOL.md)
- Forecasts, prices, grades and the journal are identical to v5.11.0. A proposal differs only where the tax of a bookmaker is not that of the old switch, or where a double would have joined two bookmakers. v5.11.0 still opens every file.

## v5.11.0: The market in Season in View, what an offer is worth, what a bet costs, and my own views

- **Season in View** uses the mean of two strengths: the share of games won, as before, and what Pinnacle's closing handicaps of the last 30 days imply. In a test with rules fixed before it missed the final number of wins by 3.5 on average, against 3.7. Until each team has five such handicaps the page keeps the old strength and says why. [Rule and result](docs/SEASON_PROTOCOL.md#stage-24b-2027-01-02-strength-from-the-market)
- **Promotions,** a new tab of My bets: what a freebet, higher odds, a refund or play without tax is worth, what a turnover takes of it, and what is sure when the other side is covered. The chance comes from Pinnacle or a second bookmaker, never from our model. [Formulas](docs/METHODOLOGY.md#promotions)
- **A coupon can be marked as a promotion.** It has its own row in the portfolio and is in no edge, reading or comparison.
- **What a bet costs** stands beside the stake in the form and in the proposal. The portfolio splits the profit into expected cost and luck. A coupon now keeps the chance it was placed with. [Method](docs/METHODOLOGY.md#what-a-bet-costs)
- **My view,** a new page: write down your side, your chance and a reason before a game, also without a bet. Evaluation compares your views with the results and with the line. No verdict below 100 of them. [Rule](docs/METHODOLOGY.md#my-own-view)
- **A new installation** can activate its first ensemble after a typed confirmation, because there is nothing to compare it with. Never where one is or was active. [Dated exception](docs/ENSEMBLE_GATE_PROTOCOL.md#amendment-2027-01-02-the-first-ensemble-of-an-installation)
- **Champion rollback:** a second `ROLLBACK` no longer brings back the model that the first one removed. It goes one activation further back, or is refused.
- **Backups:** the maintenance guide says which old ones may be deleted. The program never deletes one. [Rule](docs/MAINTENANCE_GUIDE.md#which-backups-to-keep)
- Forecasts, prices, grades, stakes, readings and the journal are identical to v5.10.1, and that version still opens every file.

## v5.10.1: A shorter README

- **README:** the section on how the project was made is gone. The one departure from a rule now stands with the research, with its link.
- **Demo:** it is opened on your own computer, as the README describes. A public one stays an idea on the [roadmap](docs/ROADMAP.md#ideas-not-decided).
- Only documents and the version number changed. The program is the same as in v5.10.0.

## v5.10.0: Clean-up, the rest of the audit, and the project for a first-time reader

- **Inputs:** a number of missed games that cannot be read no longer stops the page. The player is shown with *number of missed games not readable*. A core player then starts as Uncertain, and a first game back keeps the cautious cap. No price becomes less cautious than in v5.9.1.
- **Daily Update** names what an interrupted run left behind in its summary. It deletes nothing.
- **Outside the season** (before opening night and after 1 July) backup, rebuild, the evaluations and the check of the closing-line source run. Updates, imports, trainings and fits still stop.
- **Q1 rollback:** a second `ROLLBACK` no longer brings back the Challenger that the first one removed. It goes one activation further back, or is refused.
- **Q1 lines** of a game whose typed final was chosen in a conflict say that the quarter scores do not count, and why. No count changes.
- **Summary, Best per day:** a second postponement of a game no longer changes what was known on the first night. The new export `schedule_changes.csv` holds the times.
- **Tests** for every rule of Summary that had none, and for the operations outside the season. No test depends on the real date any more.
- **Documents for a first-time reader:** a short [README](README.md), the studies in one table in [Research](docs/RESEARCH.md), [Architecture](docs/ARCHITECTURE.md), [Roadmap](docs/ROADMAP.md) and an [index](docs/README.md) for the user, the maintainer and the researcher. The set-up for live forecasts moved to the [app guide](docs/USER_GUIDE_APP.md#set-up-live-forecasts).
- **February training:** one page with the dates, the steps, what not to do and what to do when it fails. [Checklist](docs/MAINTENANCE_GUIDE.md#february-the-five-member-candidate)
- **Public Demo, prepared and not published:** `public_demo/` starts the Demo on a web host. On the Demo every save, download and operation is now refused in the program too, not only by a disabled button. [Steps](docs/MAINTENANCE_GUIDE.md#the-public-demo)
- The example of Pinnacle's comparison uses invented prices.
- `outputs/` is ignored by Git in every folder. Three unused names are gone.
- Forecasts, prices, grades, readings and everything stored are identical to v5.9.1.

## v5.9.1: Inputs no longer stops when a player returns after a long absence

- **Fix:** on Inputs, Game by game, the page stopped before its Save button when a player under *Long absences* with fewer than 24 minutes per game before was set to Available or Uncertain. The player list gives its numbers as text, and the note about him needs a real number. In the app since v5.7.0; Import now was not affected.
- Minutes before an absence that cannot be read no longer stop a page or a save. They count as unknown, so his first game back keeps the cautious cap: every Q1 line of the game is graded PASS.
- Forecasts, prices, grades and what an import stores are identical to v5.9.0.

## v5.9.0: The lines of the evening with one click

- **Fetch tonight's lines,** a button on Inputs: the total, the Q1 lines, the handicap and the winner of every game from your bookmaker, Fortuna or Superbet, with exact odds, and Pinnacle's beside them. It fills only empty fields. *Save these lines for all games* saves them in one step and touches no player status and no flag. Typing works as before, and what you typed always wins.
- **A saved line never moves by itself.** After a later fetch the page says "was 221.5, now 223.0" and offers *Use the new line* for each game.
- **Settings: Lines before the games.** One bookmaker for your lines, a further one if you have two accounts, the bookmaker of typed lines, and who takes the tax. Start value: typed by hand.
- **Beside Pinnacle,** a new table on My bets: the gap in points between the chances of the two bookmakers, not between bare lines. Usually it says that no line is far enough. It needs your own odds beside the line. A large gap must be checked first, and prices older than 10 minutes ask for a new fetch. [Method and simulation](docs/METHODOLOGY.md#real-chance)
- **A proposed coupon no longer fills the stake and the payout.** Copy them from the bookmaker; the page shows the lowest odds that are still worth taking.
- **Two accounts:** where the same bet is better at your other bookmaker, and a list of real arbitrage pairs between them. Pinnacle never takes part.
- **Closing line value by the bookmaker of your line** on Evaluation, as a description. The readings keep their rules.
- **Radar and rare situations:** Pinnacle's line stands in when you typed no market line. [Dated change](docs/RARE_SITUATIONS_PROTOCOL.md)
- **Fix:** a bookmaker that your plan refuses no longer stops the closing lines. The check asks each bookmaker once, and Settings offers only those that are allowed. Run *Check Closing Line Source* once after the update.
- The same line gives the same forecast, price and grade as in v5.8.0, whether it was typed or fetched. Fetched lines are kept in `data/market/market.sqlite3`, append-only and in 9 Backup Database. Older versions leave them alone.

## v5.8.0: Season in View, why this forecast, and the week in review

- **New page: Season in View.** Once per NBA date Daily Update plays the rest of the season 10,000 times: expected record with an 80% range, place, and the chances of the top 6, the play-in, the playoffs, the conference title and the title. A chart over time, tonight's games that matter most for a team, and after the season the saved chances against what happened. Injuries are not in it.
- **Study (Stage 23).** Neither Elo nor the dynamic strength M5b forecast the final number of wins better than the share of games won, shrunk toward 50%. So the page uses that simple strength and says so. Its ranges held less often than promised, and the page says that too. [Protocol](docs/SEASON_PROTOCOL.md)
- **Why this forecast,** in Game detail: the stored margin and total of the ensemble and of the Champion in parts that add up. [Method](docs/METHODOLOGY.md#why-this-forecast)
- **What if,** next to it: another line and other odds for a stored price, with the chance, the cautious EV and the grade at once. Nothing is saved.
- **Week in review,** a new tab in Summary, Monday to Sunday: average errors, the five largest misses with stored facts, picks, coupons, closing lines, and what is still to type. It can be saved as a Markdown file.
- **Player bets** in My bets, settled from the player results of Matchups. Summary has a part **Players** of its own. They never enter a strategy, a rate or a confirmed edge.
- **Team trends** on Teams: over and under against your lines, points without any line, and our own error for each team. Information only.
- **Arbitrage,** a new tab in My bets: a calculator, and a linked pair of coupons with its own row in the portfolio. It searches for nothing.
- **Matchups:** with a typed handicap both blowout chances come from it. It was better than the league's share and than our margin in the test. [Protocol](docs/MATCHUPS_PROTOCOL.md)
- **New private file:** `data/season/season.sqlite3`, append-only, in 9 Backup Database. Older versions leave it alone.
- Forecasts, prices, grades and journal rows are identical to v5.7.1.

## v5.7.1: The check of the closing-line source works on real answers

- **Check Closing Line Source** failed with *error 404*: it asked only for games with open odds, and a finished game never has them. It now asks for finished games, says an empty list in plain words, tries up to three games when a price history is missing, names the question that failed, and shows the planned and the real start of its example game.
- **Which closing price:** the last one before the planned start, or before the real start when that is earlier. Changed before any closing line was stored. [Dated change](docs/METHODOLOGY.md#closing-lines-from-a-source)
- **Settings** offers only bookmakers that the last check found. The names of STS, Superbet and Fortuna are corrected. Betclic is not covered; the reading always uses Pinnacle.
- An empty list of games is a warning of Daily Update and uses up no try of a game. When the source asks for a pause of at most 10 seconds, the program waits and asks once more.
- Forecasts, prices, grades and existing journal rows are identical to v5.7.0.

## v5.7.0: Evening list, real odds, the winner test and closing lines by themselves

- **Evening list** at the top of Today and Operations: only what is still missing, each with one click.
- **Your real odds,** optional, for the total, the Q1 lines, the handicap and the winner. Today shows the EV at your odds and the wins they need beside the stored signal; My bets uses them. The grade stays.
- **Winner (Test).** Our chance beside the bookmaker's, with *Clean* or *Check* and the reasons why our forecast may be wrong. No grade, stake or proposal. Coupons accept the winner; their profit has its own row. Evaluation compares both chances, with no conclusion below 300 games.
- **Line radar** and the market line: games where your bookmaker's line is at least 1.5 points from the middle line of others.
- **Rare situations:** three rules, fixed before the first case, recorded without stakes. [Protocol](docs/RARE_SITUATIONS_PROTOCOL.md)
- **Quicker typing.** A whole number becomes .5 for your own lines. A search box finds a player in any game of the date. The eight are ordered by minutes per game played. After two missed games in a row a player starts as Out.
- **Roster changes,** a new tab on Inputs: one entry for a trade, a season-ending injury or a signing holds for every game. Daily Update checks the list against the box scores.
- **Closing lines by themselves.** Daily Update can fetch them from a free source after the games. Off until a read-only check has passed. A typed line always wins. Closing lines count from the first NBA date after the switch. [Method](docs/METHODOLOGY.md#closing-lines-from-a-source)
- **PASS after a long absence** now only for players who averaged at least 24 minutes before it. [Dated change](docs/METHODOLOGY.md#player-statuses-in-q1-prices)
- **My bets, Tonight** opens with the picks and one line about the stake; the calculation is folded. Summary names the same picks for the same choice.
- **Today:** the grade stands directly after the pick, and PASS rows are grey with their pick as a lean, *PASS (over)*.
- **New private file:** `data/market/market.sqlite3`, append-only, in 9 Backup Database. Older versions leave it alone.
- **Study (Stage 22):** weighting absences by player value does not improve the winner beside the bookmaker's odds. Nothing was built. [Protocol](docs/PLAYER_VALUE_PROTOCOL.md)
- Apart from the new PASS rule and fetched closing lines, forecasts, prices, grades and journal rows are identical to v5.6.0.

## v5.6.0: Matchups

- **New page: Matchups.** For one game: our margin and how often such a game ends 15 or 20 points apart; the expected change of points, rebounds, assists and threes of both teams against a normal game; and a forecast for each player next to his averages, with an 80% range and what moved it. Players marked Out or Uncertain on Inputs change it. It is information: no grade, no EV, no chance of over.
- **My player lines.** Optional: a line and its closing line next to the forecast, and what the player did. A correction is a new version.
- **Evaluation, new tab Players:** the forecasts against the results and the season average. No conclusion below 500 player-games.
- Daily Update and Import Q1 Inputs save the player forecasts before tipoff in a file of their own, `data/matchups`. 9 Backup Database copies it. A failure there never stops an update.
- **Study (Stage 20).** Defence by position improves no forecast, and neither does a correction for blowouts. [Protocol](docs/MATCHUPS_PROTOCOL.md)
- Forecasts, prices, grades and journal rows are identical to v5.5.0.

## v5.5.0: Ready for the February training

- **Train Ensemble Candidate shows what it uses.** Before it starts: the last date of the training data, the games without a result and the finished games left out because of them. With such games it needs a confirmation. The reason typed for operations 6 and 12 is kept in the registry.
- **Corrected results no longer block Fit Q1 Model or an activation.** The ensemble is replayed on the results it was trained on. Up to five corrected games are named with their effect and need a confirmation; more, or a missing or added game, stops the operation. A game that lost its result is named.
- **One verdict per season.** Another Candidate can be trained in the same season only when the first one failed for a technical reason before its verdict. [Amendment of 2026-12-28](docs/ENSEMBLE_GATE_PROTOCOL.md)
- **The gate counts what its protocol says:** the last forecast before the real start of a game, no result after 72 hours, and the games of the first day. A loss that is not a finite number never passes.
- **After an activation or a rollback only the Active ensemble prices new lines,** on totals, on Q1 and in every possible lineup. Until it has forecast a game, the import says *Run Daily Update first* and stores nothing. Stored prices stay.
- **Closing line value is read only at 100, 200, 300… lines.** The reading uses the wider of two 99% intervals, one with NBA dates and one with 14-day blocks as groups, and needs 20 dates and 3 blocks. In simulated seasons without an edge it says *Edge indicated* in 0.3 to 6.5% of cases. *My bets* uses the same interval, so its stakes start later. The page also says how many points a bet needs at the default odds. [Dated change](docs/METHODOLOGY.md#pre-registered-reading)
- **New tab *Promised and real*** on Evaluation, and the export `promised_results.csv`: the win rate that A and B prices promised, the real one and the count, by market. No conclusion below 100 lines.
- **A note on Models** when the log loss of the last 100 games is worse than a coin flip. The pre-registered limit is unchanged.
- **My bets, Portfolio:** the end of the season and the comparison with luck start each bet at the chance of the coupon form.
- **Data status** names the Active ensemble and the Candidate, and a repaired Q1 step clears its error.
- New tests for the rules that change a number or a verdict. Corrected sentences in the guides and in the app.
- Without a Candidate, forecasts, prices, grades and journal rows are identical to v5.4.0.

## v5.4.0: My bets

- **New page: My bets.** It says what is worth betting tonight, which is usually nothing, and keeps the coupons you really placed, their results and your balance. It changes no forecast, price, grade, journal row or existing export.
- **Tonight.** The chance of a bet starts at 50% and rises only with the closing line value of earlier lines, read at every hundredth line, or with the line of a second bookmaker typed within ten minutes. The model's own EV is never used for a stake. A stake is a quarter of Kelly at the real odds, at most 2% of the capital per coupon, inside a weekly limit. In simulated seasons without any edge the closing-line rule proposes a stake in at most 1.3%, and in 4.5% in the hardest case. [Method](docs/METHODOLOGY.md#my-bets-real-chance-stake-and-choice)
- **Coupons.** Singles, and doubles from two games. Real odds are the payout divided by the stake, so tax is already counted. Odds above the usual ones lower the chance shown for a coupon, so high odds alone never make it look profitable. Coupons settle from the scores the app already has. A result can be set by hand, and a forgotten coupon can be added later.
- **Portfolio.** Balance, open stakes, profit and the biggest drop, today or as of a past date. The balance is confirmed every Sunday, and money paid in never looks like a win. The program's picks, your own choices and the skipped picks are compared, with no verdict below 100 settled coupons.
- **Fun plan,** off by default: one small coupon when nothing has an edge, shown with what it costs on average.
- **New private file:** `data/bets/bets.sqlite3`, append-only. Backup Database includes it, and the restore steps cover it. Older versions leave it alone.
- **Settings** has the weekly limit, 5% of the capital by default.
- **New command:** `python -m nba_win_estimator.line_value` measures what one point of line is worth, once a year.

## v5.3.0: Player statuses and a simpler Today page

- **A status for each player instead of a count.** Inputs lists eight players per team and marks the core five. Each is Available, Uncertain or Out. The flag 0, 1 or 2+ comes from the core five marked Out. Old inputs and typed flags keep working.
- **Uncertain core players open several lineups.** A Q1 line is priced for each of them. The side comes from the lineup in which the player plays, and the grade uses the lowest EV robust. A lower grade says *depends on NAME*. The method is stored as `robust-bias-cases-v1` in `cases_method`.
- **Long absences.** A core player who has missed at least 10 games in a row is listed separately. In the first game back every Q1 line is PASS, and the full-game total shows a warning.
- **Today opens short.** Total lines and Q1 fit a 1280-pixel window. *Advanced stats* shows the full tables. Game detail lists the possible lineups.
- **Summary lists the bets behind its numbers** on Tonight, Results and Strategies, with their cautious EV.
- **Evaluation counts how often uncertain players played.** No share is shown below 50 players.
- **Journal:** two append-only tables, `player_statuses` and `player_appearances`, are added with a backup when the first status is stored. The schema version stays 5, and v5.2.1 still reads the journal.
- **New exports:** `q1_player_list.csv`, `q1_cases.csv`, `q1_player_statuses.csv`, `q1_player_evaluation.csv`.
- Without an uncertain or returning player, every forecast, price, grade and journal row is unchanged. The full-game total, its price and the win probability do not use statuses.
- **Handicaps** (Stage 16, `handicap_study`): research only. Neither a model that corrects the line, nor the winner's odds, nor a bookmaker that stands apart passes both development and confirmation, so no handicap estimator is built. The study measures how far to move towards a second bookmaker's line and what one point of line is worth.

## v5.2.1: One game does not stop the others

- **A problem with one game no longer stops the forecasts of the others.** Daily Update leaves out or marks that game, names it, ends with Review and issues the rest. Data status lists the games under *Games To Check*, and those that were moved or called off under *Games Changed*. A game without an accepted result is never trained on: training stops before its date. On an ordinary day forecasts, prices and journal rows are the same as in v5.2.0. [Rule and table](docs/METHODOLOGY.md#one-game-does-not-stop-the-others)
  - A neutral-site game that is postponed, cancelled or moved is a warning. If the teams meet on another date, that game keeps the venue the provider lists, and the warning asks to check `NEUTRAL_GAMES`. `SCHEDULE_EXCEPTIONS` records such a change by hand and lets the finished season pass its check. [What to do](docs/MAINTENANCE_GUIDE.md#a-neutral-site-game-changes)
  - A game that disappears from the provider's list is asked for by its ID. A new date is recorded. Without a useful answer only this game is left out, unverified, with a warning at every update until it is settled. A list that leaves out more than 15 known games at once is treated as incomplete: the update stops and records nothing.
  - A meeting of two teams never counts twice, also when the provider gives it a new ID or a score was typed for it. A typed score that differs from a final the provider takes back is not used until you decide the conflict. A final that the provider changes is named with both versions, and so are two games of one team on a date.
  - A final score can be typed on Results from six hours after the scheduled tipoff, also while the provider lists the game as scheduled or in progress. Results names the games that wait and the time.
  - A game without a valid tipoff time is left out with a warning, and so is a row that cannot be read. Every game of the day that gets no forecast although it has not begun is named, and so is a known game that is moved or called off later.
  - Shortly after midnight Eastern the forecasts wait for games still being played, as before. A game that is not over four hours after its tipoff no longer holds them back.
  - A result without a valid tipoff time counts in the history but grades no forecast and no line. In older versions it could end every update.
- **Saving inputs checks only the games you save.** A saved game that has left the list no longer refuses every other save of its date, and it keeps its values and ticked players in both entry modes.
- **Inputs compares saved values with the journal, not with today's list.** Lines of past dates are no longer shown as *Not imported yet*. A line stored after tipoff says that it is late and does not count, and a value that can no longer be imported says so.
- **A game saved in another tab is not overwritten.** Inputs and Results refuse the save, show both versions and let you choose.
- **A stored line belongs to the game by date and teams.** A new tipoff on the same date keeps the closing line, and a line is late by the real tipoff. A new date is a new entry: the old line, flags and closing lines do not count for it, and the same values can be stored again. A closing line that is already stored is no longer reported after the 7 days. CLV, prices and grades are calculated as before. [Rule](docs/METHODOLOGY.md#line-records-and-pairing)
- **Failures are visible.** A failed drift check, ensemble gate or T2 step turns *Success* into *Review*, and the message names the step. A fault in the program that nobody expected is recorded as *Error*; before, the status of the earlier run stayed.
- **An export file that another program has open no longer stops an operation.** The write is tried again for a moment and once more at the end. If the file is still open, the forecasts are issued all the same, the operation ends with Review and the message names the file.
- **Force API Refresh of later dates** also reads the dates between, so no unseen day is left out of the history.
- **Backup Database checks every registered model file** against its registered checksum. If one is missing or damaged, it saves everything else, ends with Review and names it.
- **`results_queue.csv` has a new last column**, `report_opens_utc`: from when a final score can be typed. Exports without it still work.

## v5.2.0: Summary page

- **New page: Summary.** It shows in plain words what the model's picks would have earned: tonight's bets, results, three strategies side by side and every finished pick. It reads the existing exports and counts the same lines, results and odds as Evaluation. You choose the team, the market, the period, the strategy and the stake per grade; the choices last for the session.
- **One verdict only**, for the main rules (Best per game; 100, 100 and 0 PLN) over the whole season, read at every hundredth settled bet against coin flips (z = 2.576). Between two readings it changes only when a result arrives late or is corrected. A season without skill reads "better than luck" about 1 time in 80 with 300 bets and 1 in 40 with 1,200. Past tests do not support betting real money, and the page says so, with the study its numbers come from.
- **Postponed games.** A bet whose game is postponed or moved after the choice is a refund, and no other line takes its place. *Best per day* uses each line as it stood at the first tipoff of the night.
- **Demo:** a fictional season of lines and results, evaluated with the production code.
- **`results_queue.csv` has a new last column**, `status_first_seen_utc`: when the journal first saw a game with its present date and status. Exports without it still work.
- Forecasts, prices, grades, the journal, inputs and operations are unchanged, and so is the rest of the exports.
- [App guide](docs/USER_GUIDE_APP.md#view)

### Research in this release

These two studies change no version, forecast or price.

- **Team lines and strategies** (Stage 12, `team_lines_study`): research only. The ensemble's home and away points add nothing to team lines implied by the market total and spread, and no simple way of choosing bets is better than a random graded line. [Protocol](docs/TEAM_LINES_PROTOCOL.md)
- **First-quarter points and the starting five** (Stage 5, `q1_starters_study`): stopped. The gap between a team's starters and its bench did not improve the Q1 forecast on 2022–23 to 2024–25 (team MAE −0.002 [−0.008, +0.003]). Research only. [Protocol](docs/Q1_STARTERS_PROTOCOL.md)

## v5.1.0: M5b in the next ensemble Candidate

- **Training can add a fifth member.** In the app, 12 Train Ensemble Candidate now asks for a recipe: five members (M1–M4 and M5b, the default) or four (M1–M4, as before). The console menu does not ask and trains five. M5b is the dynamic team-strength model of the Stage 11 study: its parameters are fixed and committed, and training fits only its fusion weight and calibration, in the same windows as the others. For four members in the console: `--operation train-ensemble --recipe four`. Before it starts, every training prints which recipe it trains and how to choose the four-member one.
- **Training with M5b checks the finished seasons first.** Up to 5 games whose score was corrected since M5b was fitted give a note that names them, and training goes on. With more, or when a finished game is missing or was added, training stops before it begins and names the games. Four members do not need the check.
- **Nothing changes until you train.** With the present models, forecasts, prices, journal rows and exports are the same as in v5.0.0. A five-member ensemble starts as the Candidate and has to pass the unchanged ensemble gate.
- **Daily Update** computes M5b only when the Candidate or the Active ensemble contains it, from games finished before the forecast date. If M5b fails, the five-member ensemble issues nothing: the Active falls back to the Champion, the Candidate is not journaled, and the status line and Models say why. It is never replaced by a forecast of the other four.
- **App.** Models shows the recipe of each ensemble and warns when the last update did not journal the Candidate. The ranges and texts on Today follow the members of the Active ensemble.
- **Artifact schema 3** stores the list of members, the M5b parameters with a checksum, and the calibration residuals of home and away points, paired by game, for later use. Schema 1 and 2 artifacts load and forecast as before.
- **Unchanged:** the gate and its thresholds, the T2 price, the model signal (its range and agreement rule still use the Champion and M1–M4; whether M5b should count there is decided after a pass), the closing-line reading and the journal schema.
- **Fixed:** on a date with a neutral-site game, which no ensemble forecasts, the Candidate was not journaled for the other games either. This affected every Candidate since v4.9.0.
- **The warning that the Candidate was not journaled** now also names missing box scores and a missing Active ensemble as the cause, and an operation that issues no forecasts no longer clears it.
- **Fixed:** after the update that gave the gate's verdict, 8 Change Active Model still refused the Candidate until the next Daily Update, because the registry export was written before the verdict. This affected every version since v4.9.0.
- **Going back:** v5.0.0 and older versions cannot read an ensemble trained under v5.1.0, with either recipe. [Going back to v5.0.0](docs/MAINTENANCE_GUIDE.md#going-back-to-v500)
- `daily_ensemble_forecasts.csv` gains `m5b_*` columns at the end, only while a five-member ensemble is Active. A five-member Candidate's journal rows also keep the forecast of M5b alone; nothing shows it.
- [M5b in the ensemble](docs/METHODOLOGY.md#m5b-in-the-ensemble) · [February checklist](docs/MAINTENANCE_GUIDE.md#february-the-five-member-candidate) · [App guide](docs/USER_GUIDE_APP.md)

### Research in this release

These studies change nothing in the app, the launcher, the forecasts or the prices.

- **Three pre-registered studies added**, each with its protocol, code and tests:
  - **Player props** (Stage 8b, `player_props_study`, `player_props_shape`): stopped. The correction of P(over) for points and points + rebounds + assists failed its clean test on 2026–27. There is no app page. The new definition of a known absence stays.
  - **Team strength** (Stage 11, `team_strength_study`): continues. Both versions of the new model M5 pass the rule. The maintainer chose M5b after the results, although the protocol prefers the simpler M5a; the reasons are in the protocol. It is the fifth member described above.
  - **Uncertainty per game** (Stage 4, `game_uncertainty_study`): stopped. No variant passed, and one constant spread stays.
- Fixed: the provenance record of the research studies always said `git_dirty: false`, and could hold the hash of another study's file. `git_dirty: false` in earlier runs of the recalibration and availability studies is therefore not reliable. Their results are not affected.
- [Methodology](docs/METHODOLOGY.md#player-props-team-strength-game-uncertainty-team-lines-and-q1-starters-research) · [Team-strength protocol](docs/TEAM_STRENGTH_PROTOCOL.md)

## v5.0.0: no Excel, one launcher in Python

- **The app is the only place for inputs.** No workbook is read, opened or refreshed, so an operation ends when its Python step ends: in the maintainer's logs, a Daily Update took 4 to 5 minutes, of which all but about 15 to 20 seconds was Excel.
- **If the input source is still the workbooks, nothing runs** and nothing switches by itself. The launcher says how to switch: Data status → *Use the app as the input source*. Settings already copied into the app stay. To copy settings that exist only in a workbook, switch in v4.9.1 first.
- **New launcher** `python -m nba_win_estimator.launcher` replaces `update_forecasts.ps1` for the app and for `update_forecasts.cmd`, with the same operation codes, checks, lock, key lookup, status lines, log and exit codes. The old option names still work. It and the launcher of v4.9.1 exclude each other. [The launcher](docs/LAUNCHER.md)
- **Interrupted runs.** The launcher, Data status and Operations list what an interrupted run left behind, in plain words, and delete nothing. A process number that Windows has given to another program no longer blocks the app: before, a run cut off by a crash or a restart could block it until that program ended.
- **Removed from the app:** *Skip workbook refresh*, the workbook lines of a run, the switch back to the workbooks and the copy of settings from workbooks.
- **Removed from the code:** `workbook_input.py`, `--workbook`, `--q1-workbook`, `--ensemble` and `--sync-flag` of the control panel, which now runs only through the launcher, and the `excel_com` test marker.
- **Archived in [excel/archive](excel/archive/README.md):** the Excel scripts, the Demo workbooks, the old launcher and their tests.
- Forecasts, pricing, the journal, the input files and every export are unchanged, also the exports that only the workbooks read. Old and new gave the same files, journal rows and exit codes on two copies of the same data.
- **Going back** to v4.9.1 needs no change to the data. [Going back to v4.9.1](docs/MAINTENANCE_GUIDE.md#going-back-to-v491)

## v4.9.1: current dates first, older dates in an Archive

- **One date rule.** Current dates are NBA today, NBA tomorrow and every date with a game that has not tipped off. A page opens on the earliest date with a game that has not tipped off; the other current dates follow. Every other date is in the archive, newest first. The rule uses the tipoff times of the exports.
- **Inputs** has one tab per current date, marked *today* or *tomorrow*, and a last tab, **Archive**, with the earlier dates that stay listed for closing lines. Archive opens on the newest one and says how many priced games still have no closing line, and on which dates. With no current date only Archive is shown, with the message that asks for Daily Update.
- **Unsaved values in Archive** hold the date: choosing another one asks to save them first or to discard them.
- Fixed: after a save on Inputs, the open tab could close and the first one open, because the confirmation appeared above the tabs.
- **Today** chooses between the current dates and Archive; the date box appears only in Archive. With no current date it shows the newest date.
- **Newest date first** on Results, in the result conflicts and results on Journal, and in the conflict list of Resolve Result Conflict. In the tables on Inputs and Results, typed values are tied to their games, not to row numbers.
- What is saved, checked, priced and imported is unchanged.
- [App guide](docs/USER_GUIDE_APP.md)

## v4.9.0: ensemble activation gate

- **A trained ensemble never goes live by itself.** 12 Train Ensemble Candidate now registers the new ensemble as the **Candidate**. The **Active ensemble**, which prices the total lines and is the base of Q1, changes only through 8 Change Active Model, with a dated reason and CONFIRM, after the Candidate passed its gate. Upgrading changes no forecast: the ensemble the earlier rule used stays Active. One Candidate at a time; a newer one supersedes it. [Ensemble activation gate protocol](docs/ENSEMBLE_GATE_PROTOCOL.md)
- **Candidate journaling.** Daily Update journals one Candidate forecast per game beside the Active, from the same inputs, with `forecast_role` *candidate*. It never prices a line, never feeds Q1 and is never shown as the ensemble forecast; every reader selects the Active version. The journal schema is unchanged.
- **The gate.** It is evaluated once, on the first 300 common settled games with fresh forecasts (extended to the end of that NBA date and to at least 20 NBA dates, about six weeks). It passes when the upper ends of the 95% date-bootstrap intervals of the Candidate-minus-Active differences are at most +0.010 log loss and +0.30 points of total MAE and the Candidate's log loss is not above Elo's. Postponed, cancelled or moved games, and games without a result after 72 hours, are dropped and counted. The verdict is frozen in the registry; no metric from the Candidate's live forecasts is shown before it. A failed Candidate stops being journaled and is never reopened. A pass counts only against the Active it was measured against: if the Active changes afterwards, the state becomes *No longer valid* ("Pass no longer valid: the Active ensemble changed") and a new Candidate is needed.
- **Models** shows an **Ensemble gate** section: the Active and the Candidate, progress against 300 games and 20 NBA dates, the state (*Counting*, *Eligible*, *Failed*, *No longer valid*), the verdict and whether Q1 is ready. New export `ensemble_gate.csv`. The registry shows the ensemble statuses *Active ensemble*, *Candidate*, *Eligible*, *Failed*, *No longer valid*, *Superseded*, *Retired*, *Rejected* and *Earlier*. 8 Change Active Model offers only an Eligible ensemble.
- **Q1 follows the Active base.** Until the first activation or rollback under v4.9.0, Q1 keeps the earlier rule, the newest B0, so the upgrade changes no Q1 forecast; a B0 fitted on a Candidate's base is never used before that Candidate is activated. From then on the Q1 model in force is the newest B0 fitted on the Active ensemble. When one run of 16 fits both bases, the Candidate's B0 is timed one second earlier. 16 Fit Q1 Model also fits the Candidate's base once it is Eligible, and activation is refused without that fit. `ROLLBACK SHADOW` restores the previous Active and its Q1 model, and stops with a notice if that Q1 model is missing; `ROLLBACK SHADOW WITHOUT Q1` rolls back anyway and leaves Q1 unpriced until 16 has run.
- **Training backtest, not gate evidence.** Evaluation → Model comparison and the ensemble total PIT label the training run's retrospective rows with a new *Source* column; they come from games completed before training and are not part of the gate.
- **Drift warnings** count only forecasts of the Active version issued while it was Active; the count restarts after each activation or rollback.
- **Going back before v4.9.0 is unsafe once a Candidate has journal rows**: older code would read them as ensemble forecasts and take the Candidate as the live ensemble. Run 9 Backup Database before the first 12 under v4.9.0. [Going back to older code](docs/MAINTENANCE_GUIDE.md#going-back-to-older-code)
- New research module `nba_win_estimator.ensemble_gate_simulation` measures the gate's pass rate on past seasons: an equal Candidate passed 76% of 604 starts, 6.6% failed only on the Elo condition.
- [Methodology](docs/METHODOLOGY.md#ensemble-activation-gate) · [App guide](docs/USER_GUIDE_APP.md) · [Maintenance guide](docs/MAINTENANCE_GUIDE.md)

## v4.8.0: honest total-line price, model signal relabelled, drift warnings

- **T2 price of total lines.** Today shows each stored total line's price from the Stage 10 study, *T2 shrink to line*: the forecast is moved only w = 0.03 of the way from the line towards the ensemble total (95% interval 0.00 to 0.19, fitted on 5,942 lines of 2020–21 to 2024–25), so P(over) stays close to one half. It gives P(over), P(under) and fair odds, and no side, label or EV; it shows no measurable edge over the line. It assumes the entered line is the main line. The weight and its provenance are in `src/nba_win_estimator/total_shrink.json`; it is refit once a year by hand, and a later season shows *Refit due*. Q1 lines have no T2 price.
- **Nothing stored changes.** T2 is computed when the exports are written and goes to new files: `market_t2.csv`, `market_t2_evaluation.csv` and `market_ladder_t2.csv`. Every earlier export keeps its columns and rows, including `market_ladder.csv` that the v4.1 workbook reads. How lines are priced and stored (signal, method, tier, thresholds, journal schema) and the pre-registered closing-line-value reading are unchanged; a test pins the stored signal identifiers, and a run on a copy of a real journal gave byte-identical files before and after.
- **Model signal (unproven).** The side, EV and A/B/PASS label of the stored price (robust bias v1) are shown under *Model signal (unproven, tracked for CLV)*, for total and Q1 lines. The labels *Tier* and *Tier rule* became *Model signal* and *Pricing method* on every page; the settings keep their meaning. The note says plainly that the signal found no edge against historical lines. The workbooks keep their labels.
- **Evaluation** compares the log loss and Brier score of P(over) from the stored price, from T2 and from a coin flip on the same fresh settled lines, descriptively.
- **Game detail** shows the T2 price and a T2 ladder around the stored line; without a stored line it shows the model ladder marked unproven. A **lineup note** appears when the stored Q1 flags say one team misses two or more core players and the other none (Stage 8a: such a home team was overrated by about 4.3 points of margin in 2022–25).
- **Drift warnings** on the Models page, written to `drift_warnings.csv` by Daily Update: log loss of the live ensemble version over its last 100 games, and total bias over the last 30 NBA dates against zero, both at z = 2.576. Warnings only; nothing changes by itself.
- The Stage 10 study now uses the production T2 function, and reproduces all 9,802 T2 prices of its run exactly.
- [Methodology](docs/METHODOLOGY.md#displayed-total-line-price-t2) · [App guide](docs/USER_GUIDE_APP.md) · [Maintenance guide](docs/MAINTENANCE_GUIDE.md)

## v4.7.1: backups with inputs, a tested restore and the maintenance guide

- **Backup Database also saves `data/inputs`**: the input source, the settings, the lines and flags of each NBA date and the manual scores, with their SHA-256 in `receipt.json` beside the journal and the models. A data folder without `data/inputs`, as in workbook mode, is backed up as before. Backups made earlier do not contain the inputs.
- Fixed: a Backup Database that failed, for example on a journal with a write cut off by a crash, left a folder without `receipt.json` that looked like a backup. The folder is now removed and the error reported.
- Fixed: the Operations page said that Backup Database copies the source catalogue and that Check API Key checks that the key works. Backup Database saves the journal, the models and the inputs; Check API Key only checks that the key is set and sends no request.
- **Maintenance guide.** New [docs/MAINTENANCE_GUIDE.md](docs/MAINTENANCE_GUIDE.md): the daily, weekly, monthly and per-season checks, what is normal on Data status and Evaluation, the model lifecycle with both promotion gates, the season calendar, an if-then table, backups and recovery, and a reference of every operation, file and setting.
- **Tested restore.** The guide's manual restore was tested on a temporary copy of a real data folder and runs on synthetic data in `tests/test_backup.py`. The steps now move a leftover `forecast_ledger.sqlite3-journal` aside together with the journal: left beside a restored journal, SQLite plays it into the restored file and brings back the state being replaced. After a crash, a leftover journal file makes every read-only access fail with *attempt to write a readonly database* until an operation that writes the journal, such as Rebuild Team Ratings, rolls the cut-off write back.
- [Maintenance guide](docs/MAINTENANCE_GUIDE.md) · [App guide](docs/USER_GUIDE_APP.md)

## v4.7.0: input wizard and closing line value

- **Journal schema 5.** The first import after the upgrade adds the append-only table `closing_lines` and nothing else, after a verified backup labelled `pre_clv` in `data/backups`. Every earlier table and row is unchanged. Older versions refuse a schema 5 journal; to go back, restore the `pre_clv` backup.
- **Game-by-game input.** Each date on the Inputs page opens one game at a time, in tipoff order, with a progress line. A step shows the matchup, the tipoff, the forecast totals, what the journal holds and a link to the NBA injury report. It also has both teams' five core players as *out* checkboxes, the line fields and the read-only default odds. Back, Save and next and Skip move between games; a summary of the date ends with one Import now. The table stays available and saves to the same file with the same checks.
- **Absences checked.** A team's missing-core flag is set in this mode only when its absences are checked: it is then the number of ticked players (0, 1 or 2+), by the same rule as a typed flag. Ticking a player checks the team. Without the check the flag stays blank (unconfirmed), so an untouched step stores no flag. The ticked names stay in `data/inputs`, never in the journal.
- **Closing lines.** The closing line of each priced market (total, Q1 total, Q1 home, Q1 away) is the last pregame line, not a live line. It is entered in either mode from tipoff until 7 days after it, refused outside that window, and listed in the new `closing_fixtures.csv`. Import Market Lines, and Daily Update with it, records it with source `manual` and its time; a correction adds a revision. Lines typed after tipoff keep their rules: stored late, PASS, left out.
- **Closing line value.** New exports `clv_lines.csv` and `clv_evaluation.csv`, and a Closing line value tab on the Evaluation page. CLV is closing minus line for OVER and line minus closing for UNDER, in points; lines without a closing line are counted, not scored. The evaluation is per data status, market, tier rule and segment. It gives the mean CLV with a 95% interval over 14-day blocks (from 8) or NBA dates (from 20), and the positive, zero and negative shares with a Wilson interval. Only the pre-registered row (Total, As recorded, Fresh, A+B) reads, from 100 lines with a closing line; every other row is descriptive. [Closing line value](docs/METHODOLOGY.md#closing-line-value)
- Today, Q1 tab: each Q1 line now shows the side its EV and tier refer to and P(over), from the exported columns, and the Game column stays in view while the table scrolls.
- Settings gains a **Links** block with the injury report address. It is an app-only setting, never compared with or copied from the workbooks.
- Fixed: runs started from the app opened an empty console window. The launcher steps now start without one.
- The `app` extra now requires Streamlit 1.68 or later, up from 1.50. The app uses alert titles, page help, a session-persisted option and chart widths that older releases lack; 1.68.0 is the oldest release on which the app tests pass. Run `pip install -e ".[app]"` to upgrade.
- [App guide](docs/USER_GUIDE_APP.md)

## v4.6.0: inputs and operations in the local app

- The launcher reads its inputs from one source at a time, chosen by `data/inputs/input_source.json`: the workbooks (the default, and a missing file) or the app. An invalid file stops the launcher with a message. The two sources are never mixed.
- With the app as the input source:
  - the launcher opens no workbook input sheet, runs in ensemble mode and prints the input source at the start, in `-ListWorkbooks` and after the workbook summary;
  - the workbooks refresh as view-only copies, and an open workbook is skipped;
  - the console refuses Change Active Model, Change Active Q1 Model, Force API Refresh and Resolve Result Conflict, which take their values from the app. Full Data Refresh still asks for FULL typed.
- New app pages:
  - **Inputs**, one tab per NBA date, one row per game: the total line, both missing-core flags, the Q1 lines and notes. Beside each row it shows what the journal holds, the statuses and issues, the core players and the saved values not imported yet. Save checks every row with the import validators and writes the date whole or not at all. Import now runs Import Market Lines and Import Q1 Inputs as one run.
  - **Results**: manual final scores, checked as the manual import checks them.
  - **Settings**: the training, total-line pricing and Q1 pricing and gate settings, checked with the control panel validators.
  - **Operations**: every launcher operation as a background run with its log under `data/app/runs`.
    - Training, fitting, a forced refresh and a conflict resolution open a step for their values.
    - Full Data Refresh needs FULL typed, after the request estimate. The model changes need CONFIRM, beside the promotion gate evidence. Python checks the word again.
    - Every value is validated before a run starts.
    - One run at a time: the app claims the run exclusively, and the launcher lock still applies.
    - Workbook refresh stays on unless skipped.
  - A sidebar run panel follows the running operation and shows its result.
- Data status switches the input source. Switching to the app copies the workbook settings once (never lines, flags or scores). Switching back shows the settings that will change first.
- The import pipeline, the validators and the workbook mode of the launcher are unchanged. The app writes only `data/inputs` and `data/app/runs`.
- Historical replay: actual scores and forecasts are labelled apart. The page opens on the latest season, newest games first. Rows whose v3 total input was imputed (a season's first games, about 223 to 224 points every time) are marked and explained.
- Fixed: an app page opened by its URL or reloaded ran without the entry script, so without the sidebar. The pages folder is now `app_pages`.
- [App guide](docs/USER_GUIDE_APP.md)

## v4.5.0: local app, read-only

- Added a local app: `python -m nba_win_estimator.app` or `start_app.cmd`, with the optional `app` extra (Streamlit). Its six pages are Today, Journal, Evaluation, Models, Teams and Data status. They show the forecasts with fair odds, the priced total lines, Q1, evaluation and calibration, both registries and data status.
  - The app reads the exports and the journal (read-only) and never writes them. Every value comes from an export.
  - It serves on 127.0.0.1 with usage statistics off. `--demo` shows a fictional data set and never reads private data.
  - Tier columns read *Tier (model assessment)* beside the market benchmark result. Fair odds carry the over-confidence note, and stale forecasts are flagged.
  - The Today page's Q1 tab shows the EV and EV robust of the Q1 total, home and away lines, as the Q1 Forecasts sheet does.
  - [App guide](docs/USER_GUIDE_APP.md)
- Values that only the workbooks computed are now exported:
  - `daily_ensemble_forecasts.csv` adds the M1–M4 ranges, their coverage, wide-range flags with the V40 sheet thresholds, and the ensemble forecast's data status (Fresh or Stale). The new columns follow every earlier column.
  - New `forecast_journal_summary.csv` keeps one Champion forecast per fixture, chosen by the V40 Forecast Journal rule.
  - New `promotion_gate.csv` reports the full-game promotion gate evidence for each eligible candidate. The gate itself is unchanged.
- Workbook layout and queries are unchanged, and the workbooks remain the place for inputs and operations.

## v4.4.0: market benchmark, fair odds and win-probability calibration

- Added an offline market benchmark, `python -m nba_win_estimator.market_history ingest|benchmark`. It compares the frozen v4 ensemble, its components, the v3 Champion and Elo with historical market lines of unknown timing from Kaggle dataset A, and replays the v4.1 tiers on those lines at assumed prices. It writes only under `data/market_history/` and changes no forecast, journal, registry or workbook. [Protocol](docs/MARKET_BENCHMARK_PROTOCOL.md)
- Benchmark result, now in the README and the v4.1 and Q1 guides:
  - Against historical lines of unknown timing, the models were less accurate than the line. In 2025–26 the ensemble's total MAE was 15.09 against the line's 14.58, and its margin MAE 11.45 against 10.83.
  - The v4.1 tiers showed no edge. At an assumed 1.91, the 625 tier A and B total lines won 48.3% of settled bets, for a return of −7.7%.
  - Tiers are model assessments, not betting signals.
- Fair odds, 1 / P of the issued win probability for the home and away teams, with the note `fair_odds_note`. They come from the Champion and ensemble probabilities as issued, with no robust bias rule and no recalibration.
  - New forecasts store them in the journal.
  - `forecast_journal.csv` and `ensemble_forecasts.csv` add `fair_odds_home`, `fair_odds_away` and `fair_odds_note`.
  - `daily_ensemble_forecasts.csv` adds the ensemble and Champion pairs.
  - The new columns follow every earlier column. `daily_forecasts.csv` is unchanged, because the v3.1 query needs exactly its columns.
  - The guides warn that fair odds for big favourites are too short. In 2025–26 games rated 0.9–1.0 averaged a predicted 0.93 against an observed 0.82.
- Added `win_probability_calibration.csv`.
  - It gives the Brier score, log loss, mean probability and home win rate of the issued win probabilities of prospective games, by model. From 100 games it adds ECE and ten reliability bins.
  - Its cohorts match Model Comparison, so stale forecasts are scored separately.
- Workbook layout and queries are unchanged.

## v4.3.1: no Excel processes left running

- The build and sync scripts no longer leave windowless Excel processes behind. When a script read `Workbook.Names`, the `ExternalData_*` names of the Power Query tables kept Excel running after it quit. It stayed with no workbook open until stopped by hand. The same happened when a build wrote its summary straight to the console while it still held a worksheet with such a table. A test run that was cut off midway left an Excel process that held its workbook open.
- Every Excel session now releases its COM objects before the workbook closes, and writes its output only after Excel has exited. It then waits for its own Excel process to exit. As a last resort it stops that process, never any other Excel. Daily Update lists such a stop in its workbook summary, with the workbook, the step and the process ID.
- The `excel_com` tests fail if a test leaves an Excel process of its own running. A new test covers sessions that read the names of a query table, fail midway, write output to the console, or run one after another in one process.
- Workbook layout, queries and outputs are unchanged.

## v4.3.0: line pricing under an uncertain bias

- Full-game total lines and Q1 lines are priced with method **Robust bias v1**. It treats the forecast's bias as uncertain instead of taking the calibration median as exact. [Methodology](docs/METHODOLOGY.md#line-pricing-under-an-uncertain-bias) has the formulas.
  - The bias combines a prior from season-ahead refits with the median error of the last 30 NBA dates. The prior is the committed table `season_bias.json`, which `python -m nba_win_estimator.bias_drift` checks read-only.
  - Probabilities and the fair line average over 21 values of the bias.
  - **EV robust**, the lower EV at the two ends of the credible interval, sets the tier. Thresholds, the range criterion and the confirmed-flag rule are unchanged.
  - New settings in both Control Panels: **bias minimum games** (default 30) and **bias credible level** (default 90%).
  - Each signal also stores the previous method's price. Market Evaluation and Q1 Evaluation grade both methods on the same lines, beside the rows as recorded.
  - An unchanged line before tipoff that was priced with the previous method is priced again at the next import, as a revision with reason `repriced`.
- Added a freshness check of the team box scores behind each ensemble forecast.
  - When the latest completed NBA date is missing games, Daily Update warns and the forecasts are journaled as stale.
  - Lines paired with a stale forecast get **Stale team box scores** and PASS until a later Daily Update has the box scores.
  - Evaluations and the Q1 promotion gate leave stale forecasts out of their headline rows and show them separately, with counts.
- Operation `16` **Fit Q1 Model** replays the ensemble on the box-score snapshots recorded in its artifact. Later revisions of old box scores no longer stop the fit, and the report shows their size.
- Workbooks:
  - New columns: bias used and its SD, edge vs fair line, EV robust, the pricing method and a note when the current bias is missing.
  - The status cells show stale counts and the box-score freshness.
  - The next sync of a workbook saved before this change rebuilds its market query sheets (v4.1) or the whole workbook (Q1). Typed lines, inputs and settings carry over, and the previous file is moved to a `backups` folder beside the workbook.
  - Both Demos are rebuilt with fictional examples of the new columns.

## Q1 Points Estimator v1.0

- First-quarter points moved to their own workbook. `excel/NBA_Q1_Estimator_v1.0.xlsx` is the fictional Demo. `excel/build_excel_q1.ps1` builds the private workbook and `excel/sync_excel_q1.ps1` refreshes it.
  - Sheets: **Guide**, **Q1 Forecasts**, **Q1 Scenarios**, **Q1 Inputs**, **Q1 Journal**, **Q1 Evaluation**, **Q1 Model Comparison**, **Q1 Control Panel**, **Model Registry** and **Changelog**.
  - The builder carries Q1 settings, flags, lines and notes over from a v4.2-layout workbook, opened read-only.
  - The launcher reads Q1 settings, inputs, model selections and Q1 conflict decisions only from this workbook.
- Added a standalone Ridge Q1 **Challenger** on the Phase A `both_abs_bucket` features, trained with launcher operation `17` **Train Q1 Challenger**.
  - Its alpha must reproduce the Phase A selection, and its pricing residuals come from season-ahead refits.
  - It is issued in shadow with B0 at the same issuance time, and is re-issued when Q1 inputs are imported.
  - It exists for independence from the full-game ensemble, not because it was more accurate.
- Added `18` **Evaluate Q1 Models**. It scores B0, B0 + offsets, the Challenger and the typed lines on common prospective games (`q1_model_comparison.csv`) and reports a non-inferiority gate (`q1_promotion.csv`).
  - The gate needs at least N shared games and 8 two-week blocks.
  - For both mean team Q1 MAE and Q1 total MAE, the block-bootstrap 95% upper bound of the difference must be below +M points.
  - N and M are set in **Q1 Control Panel**: defaults 300 and 0.05.
- Added `19` **Change Active Q1 Model**. It activates a Challenger only when its gate passes, with a reason and a typed CONFIRM. ROLLBACK restores the previous Q1 model. Nothing is promoted automatically.
- Q1 models are exported to `q1_model_registry.csv` with the statuses `Q1 Champion`, `Q1 challenger (shadow)`, `B0 (not active)`, `Superseded` and `Unavailable`. They no longer appear in the full-game **Model Registry** or in **Last Trained Model**.
- The SQLite journal migrates additively to schema 4 with an append-only `q1_model_forecasts` table and a verified `pre_q1v1` backup. v4.2 code does not open a migrated journal.
- The launcher recognises each workbook at the top level of `outputs/` by its sheets.
  - It reads inputs from the newest full-game workbook and the Q1 workbook, and refreshes the workbooks each operation affects. Daily Update refreshes every recognised workbook.
  - It skips archived, v4.2-layout and unrecognised workbooks with a reason, and never writes to `excel/`.
  - `-ListWorkbooks` prints the plan without running anything.
  - The optional `launcher_workbooks.json` leaves workbooks out.
  - `-Q1WorkbookPath` and `-Offline` are new parameters.
  - One failed refresh no longer stops the others.
- Added `python -m nba_win_estimator.q1_source_check`. It is a read-only check of the BALLDONTLIE quarter fields against the verified ESPN Q1 scores.
- **Market Lines** and **Q1 Inputs** list the games of the current NBA date, sorted by tipoff, instead of the games from two days back to seven days ahead.
  - NBA dates are US Eastern game dates, so a late and an after-midnight game of one slate stay together.
  - Games of earlier NBA dates leave the sheets; their history stays in the journals.
  - Tomorrow's games are added only after a run with `-GameDate` set to tomorrow.
  - The settings **Market Lines NBA dates ahead** and **Q1 Inputs NBA dates ahead** are gone. The journal holds later games only after such a run, so a larger value listed nothing more. The next refresh removes them from saved workbooks.
  - Typed values for games still listed carry over as before.
- Fixed: market settlement, evaluation and fixture exports are refreshed on every ensemble Daily Update, also when the input workbook has no **Market Lines** sheet.
- The v4.1 workbook returns to the v4.1 layout.
  - `build_excel_v41.ps1` removes the Q1 sheets, queries, names and Control Panel, Guide and Changelog rows from a v4.2-layout template.
  - `sync_excel_v32.ps1` refuses a workbook that still has them.
  - The public v4.1 Demo no longer contains Q1 data.

## v4.2.0

- Added daily first-quarter (Q1) point forecasts for regular-season games at a home venue. **B0** multiplies the ensemble's home and away points by the league Q1 share of game points on earlier dates, the rule validated in the Q1 research. When the ensemble row is missing, B0 scales the Champion's points and is marked `fallback_v3`. **B0 + offsets** adds fixed shifts for the user's missing-core-player flags. No level correction is applied: flags of 0 and 0, or blank flags, give exactly B0.
- Added launcher operation `16` **Fit Q1 Model**. It fits the missing-core offsets and the empirical Q1 residuals of each base forecast source from local data and registers a checksummed artifact in a separate `q1_models` registry family. Probabilities are withheld when the base forecast comes from a different model version than the fit.
- The SQLite journal migrates additively to schema 3 with append-only Q1 forecast, input, signal, result and resolution tables and a verified `pre_v42` backup. v4.1 code does not open a migrated journal.
- Q1 scores are recorded from BALLDONTLIE period fields and verified ESPN linescores. Agreeing sources confirm the score, and a single source is used alone. A disagreement stays open until it is resolved with `10` **Resolve Result Conflict** and the new Q1 conflict cells in **Control Panel**.
- Added **Q1 Inputs** and launcher operation `15` **Import Q1 Inputs** for missing-core flags (0, 1 or 2+) and manual Q1 total, home and away lines. Each change is an immutable revision with its recording time, default odds and tier thresholds. Inputs recorded at or after tipoff are kept but excluded. **Q1 Inputs** lists the core players of each team from earlier box scores.
- Typed Q1 lines get over, under and push probabilities, expected value, break-even odds, the fair line and a ladder from the empirical residuals. Tiers A and B need EV of at least 5% and 2%. With **Q1 require confirmed flags** On, a line without both flags entered stays in PASS. Tiers are hypotheses under evaluation.
- Added a prospective Q1 evaluation: MAE, RMSE, MSE and mean signed error of B0 and B0 + offsets by flag group, the same errors on games with a typed line beside the line itself, and hit rate with Wilson 95% intervals, ROI, Brier score and log loss by tier and market, in cumulative and rolling 30/100/300 windows.
- The v4.1 workbook builder adds **Q1 Forecasts**, **Q1 Scenarios**, **Q1 Inputs**, **Q1 Journal** and **Q1 Evaluation**, a Q1 block in **Control Panel** and a hidden **Q1 Sources** sheet. All v3.2, v4.0 and v4.1 queries, tables and columns are unchanged. The public workbook adds fictional Q1 Demo data.

## v4.1.0

- Added a prospective evaluation of manual bookmaker total lines. **Market Lines** records the main over/under line per game. Each change is an immutable revision with its import time, default odds and tier thresholds. A line recorded at or after tipoff is kept but excluded.
- Ensemble artifacts (schema 2) now store empirical total residuals. They give over, under and push probabilities, the fair line, expected value at the default odds, break-even odds and an alternative-line ladder. Schema-1 artifacts still load and forecast unchanged and show **Retrain candidate for O/U** for market probabilities.
- Added provisional A, B and PASS tiers from expected value and the five-model total range. Model disagreement can only lower a tier. Tiers are hypotheses under evaluation.
- Settled lines against accepted finals with cumulative and rolling 30/100/300 results by tier. Results include Wilson 95% intervals, ROI, pushes, ensemble and line total errors, and Brier score and log loss against 50% baselines. Calibration appears from 100 settled lines.
- Added a retrospective PIT report for the ensemble total. The first schema-2 candidate reruns the fixed protocol so that the report stays out of sample.
- The SQLite journal migrates additively to schema 2 with append-only market tables and a verified `pre_v41` backup. v4.0 code does not open a migrated journal.
- Added the v4.1 workbook with **Market Lines**, **Market Journal** and **Market Evaluation**, a market block in **Daily Ensemble Forecasts**, single-game market details and launcher operation `14` **Import Market Lines**. All v3.2 and v4.0 queries, tables and columns are unchanged.

## v4.0.0

- Added M1–M4 forecast ranges to the daily view for both team scores, game total, home margin, and home win probability. The view flags large spreads and incomplete inputs.
- Added a date-filtered Daily Ensemble Forecasts view with local Poland tipoff, component scores, and model metrics. The Forecast Journal opens with one Champion forecast per fixture and links to all saved versions.
- Added four score models using date-grouped scoring, team effects, verified possession estimates and gradient boosting.
- Added chronological weight selection, normal and empirical win probability comparisons, and calibrated prediction intervals based on paired score residuals.
- Registered checksummed ensemble versions and individual components for immutable shadow issuance, with an explicit scores-only fallback when the ensemble is unavailable.
- Added common-fixture comparisons of score errors, probability quality and coverage in retrospective and prospective cohorts.
- Added Ensemble Forecast and Model Comparison in the macro-free workbook and ensemble training and evaluation in the daily launcher.

## v3.2.0

- Added an append-only SQLite forecast journal with additive migration and verified backups. It stores model versions, pregame inputs and distinct result revisions.
- Added manual score entry, API confirmation, explicit conflict resolution and deterministic daily Elo history for all 30 teams.
- Added prospective quality monitoring by model version and rolling sample, with calibration and common-game comparisons.
- Added a local model registry, periodic Ridge refits, a shadow challenger and explicit activation and rollback controls.
- Added an offline chronological experiment for E0–E3 team strength, the v3 and v3.1 models, and expanding and rolling refits.
- Added a macro-free daily workbook and one Windows launcher for update, training, comparisons and backup. Published an illustrated guide and a fictional Demo workbook.

## v3.1

- Added the rate-limited BALLDONTLIE Free updater, continuous Elo history through the current season and append-only storage for issued forecasts and final scores.
- Added the v3.1 desktop Excel builder with Current Forecast, date-filtered Daily Forecasts, stored Historical Replay, Demo, History Quality and Live Quality.
- Evaluated score-based PPG, home/away splits and previous-season weighting against the four-predictor baseline on eight completed seasons.

## v3

- Audited the legacy workbook and verified a native Excel save on a disposable copy.
- Documented the historical data source, known legacy issues, and chronological evaluation protocol.
- Set up Python packaging, lint configuration, and a separate marker for desktop Excel integration tests.
- Added a strict five-season results import with a checksum-verified cache and date-grouped pregame features.
- Reproduced the legacy formulas and checked selected corrections against desktop Excel using synthetic inputs.
- Added chronological home-rate, Elo, logistic and Ridge comparisons with a frozen development selection and a separate final evaluation.
- Exported per-game forecasts and fitted parameters for Excel, and generated aggregate calibration, point-error and uncertainty diagnostics.
- Added the macro-free Excel v3 dashboard, fictional matchups, local CSV replay via Power Query, and desktop Excel integration checks.
- Added a private build that retains the legacy workbook objects and corrects the weighted mean and away ATS formulas.
- Licensed the original source code, tests, and workbook build script under MIT.
