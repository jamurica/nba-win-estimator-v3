# Maintenance guide

This guide says what to check and run to keep the estimator healthy: daily, weekly, monthly and through the season. It is written for the local app, which is the only place for inputs since v5.0.0.

- How to use each page: [App guide](USER_GUIDE_APP.md).
- Why the rules are what they are: [Methodology](METHODOLOGY.md).
- What the launcher does and checks: [The launcher](LAUNCHER.md).

Operation numbers are the numbers of the `update_forecasts.cmd` menu. The Data status page uses them too, for example "Operation 9 Backup Database". Every operation is started on the **Operations** page.

## 1. Overview

### Daily

| ✓ | Task | Page | Operation |
|---|---|---|---|
| ☐ | Read the evening list: it names only what is still missing | Today, Operations | – |
| ☐ | Run Daily Update for today. Expect `Success` or `Review` | Operations | 1 Daily Update |
| ☐ | Check the slate banner and that no row says *Stale* | Today | – |
| ☐ | Read the injury report, look at the table, take it over; or mark the players by hand | Inputs | – |
| ☐ | Fetch lines, save and import; or type them, save and import | Inputs | Import now (14 + 15) |
| ☐ | Only while the automatic closing lines are off or failed: after tipoff, enter the closing lines (within 7 days) and import | Inputs (earlier dates: Archive tab) | Import now |
| ☐ | Enter a score for a game with no result, or settle a conflict | Results | 2 Import Manual Results, 10 Resolve Result Conflict |
| ☐ | If you bet: record every coupon you placed, winners and losers alike | My bets | – |

### Weekly

| ✓ | Task | Page | Operation |
|---|---|---|---|
| ☐ | Read the operation log: errors, HTTP 429, API requests | Data status | – |
| ☐ | Check freshness, completeness and open conflicts | Data status | – |
| ☐ | Read the settled lines, Q1 lines, CLV and calibration | Evaluation | – |
| ☐ | Read Training Readiness, the promotion gates, the ensemble gate and the drift warnings | Data status, Models | – |
| ☐ | Read the roster changes in force and end those that are over | Inputs → Roster changes | – |
| ☐ | If you bet: confirm the balance on Sunday | My bets → Portfolio | – |
| ☐ | Make a backup | Operations | 9 Backup Database |

### Monthly

| ✓ | Task | Page | Operation |
|---|---|---|---|
| ☐ | Refresh the Q1 comparison and read the Q1 gate | Operations, Models | 18 Evaluate Q1 Models |
| ☐ | Refresh the ensemble comparison | Operations, Evaluation → Model comparison | 13 Evaluate Ensemble Models |
| ☐ | Decide on training if a readiness threshold is reached (section 4) | Models | 6, 12, 16 |
| ☐ | Copy the newest folder of `data/backups` to another drive, and [thin out the old ones](#which-backups-to-keep) | – | – |
| ☐ | Check the journal schema version and the export ages | Data status | – |

### Per season

| ✓ | Task | When | Operation |
|---|---|---|---|
| ☐ | Make sure the code knows the new season's calendar | Before opening night | Code update (section 5) |
| ☐ | Back up, then check the API key and the closing line source | Preseason | 9, 11, Check Closing Line Source |
| ☐ | Expect wide intervals and *Preliminary* rows | Opening weeks | – |
| ☐ | Expect no Q1 forecasts for play-in and playoff games | From the play-in | – |
| ☐ | Refit and archive (a methodology decision) | Offseason | 6, 12, 13, 16, 17 |
| ☐ | Train an ensemble Candidate early enough for its gate: about six weeks of regular season ([February checklist](#february-the-five-member-candidate)) | By late February | 9, then 12 |
| ☐ | Refit the T2 weight w once, by the committed rule (a methodology decision) | After the regular season | Code update (section 5) |
| ☐ | Refit the value of one point of line that My bets uses (a methodology decision) | After the regular season | Code update (section 5) |

## 2. Daily routine

The full routine, with screenshots, is in the app guide: [The daily routine](USER_GUIDE_APP.md#the-daily-routine). In short:

1. Start the app with `start_app.cmd` and open <http://127.0.0.1:8501>.
2. **Operations → Daily Update** for today. The run panel ends with a status line such as `Success | 8 upcoming, …`.
3. **Inputs → Read the injury report**: drop the PDF in, look at the table, **Take over these statuses**. Teams without a report yet are named, with *Wait* or *Needs you* and a button **Check by hand**. By hand it works as before: mark who is *Out* or *Uncertain* and tick **Absences checked** for each team. GTD, Questionable and Doubtful all mean *Uncertain*.
4. **Inputs → Fetch lines, save and import**. Without a bookmaker in Settings type the lines, save, and press **Import now**.
5. *Not imported yet* should be empty afterwards. The first line of the evening list on Today shows a step that is missing.
6. **Today**: read the priced lines. **Advanced stats** shows the full tables. If you learn later who plays, change the status on Inputs and **Import now** again before tipoff.
7. **My bets**, if you bet. Prices older than 10 minutes ask for a new fetch, and a fresh look at the bookmaker comes right before every bet.
8. Closing lines: with the [automatic step](#the-closing-line-source) on, Daily Update fetches them. Otherwise enter them after tipoff and **Import now** again. You have 7 days.
9. **Matchups**, if you want the players: the forecasts are saved by Daily Update and again by **Import now**.
10. Next day, Daily Update settles yesterday's games. Anything without a result appears on **Results**.

What the status of a run means:

| Status | Meaning | What to do |
|---|---|---|
| `Success` | Everything ran and nothing needs attention | Nothing |
| `Review` | It ran, but something needs a look: a message, a result conflict, an input issue, a training notice, fallback games on the slate, line or Q1 issues, stale team box scores, a failed drift check, ensemble gate, T2 step, player-forecast step or second copy of the backup, a question that Daily Update by itself left for you, a file that another program has open, or a model file missing from a backup | Read the message, then section 6 |
| `Error` | The operation stopped. Data refreshes keep the last verified journal, and `daily_forecasts_last_good.csv` keeps the last good slate | Read the message, then section 6 |

## 3. Weekly checks

### Data status

| Item | Normal | Not normal |
|---|---|---|
| **Operation Status** (Full game and Q1) | `Success`, sometimes `Review` with a clear reason | `Error`, or the same `Review` reason day after day |
| **Data Completeness** | `Verified through <yesterday's NBA date>` | `Stale`, or `Check conflicts or pending earlier results` |
| **Games To Check** | Not listed | The games the last update left out or could not settle, with the reason (section 6). Training stops before the first of them |
| **Games Changed** | Not listed | For information: the games that were moved or called off since the update before, all of them. Listed for one update |
| **Result Conflicts**, **Q1 Result Conflicts** | 0 | Any open conflict. The game of a full-game conflict counts for nothing until it is decided, and training stops before its date |
| **Team Box Score Freshness** | `Fresh` | A *Stale team box scores* note that is still there a day later |
| **Fallback Games On Slate** | 0 | Ensemble forecasts missing for several days |
| **Training Readiness**, **Ensemble Training Readiness** | `Collecting eligible games` or `Review due` | `Candidate training threshold reached` means a decision is due (section 4) |
| **Q1 Status** | `Ready` | `Refit the Q1 model for <version>` |
| Operation log: **HTTP 429** | 0 | Non-zero on several runs |
| Operation log: **API requests** | About 1 for a Daily Update | Dozens on an ordinary day |
| Journal: **Schema version** | 5, the version the code expects | Any other number (the page says so in red) |
| Exports: **Modified UTC** | Today, after Daily Update | Days old although Daily Update ran |
| Backups | A folder from the last week | No backup since the last training or model change |

### Evaluation

The Evaluation page reports results that are mostly chance in the short run. Read them with these rules:

- **Small samples.** A row with fewer than 30 settled games or lines is marked *Preliminary*. Calibration bins and ECE appear only from 100. The CLV reading is made only at 100, 200, 300… lines with a closing line.
- **95% intervals.** The hit rate carries a Wilson 95% interval. Its width at a 50% hit rate is roughly:

  | Settled lines | Hit rate interval |
  |---:|---|
  | 30 | ±17 points |
  | 100 | ±10 points |
  | 300 | ±6 points |
  | 1,000 | ±3 points |

  Breaking even needs 1 / odds: 54.1% at the default odds of 1.85, 52.4% at 1.91. Until the whole interval sits above that, a positive return is not evidence of an edge.
- **Many rows.** Model-signal segments, windows, markets, flag groups and pricing rules make close to 100 rows. Some will look good by chance. Only the gates (section 4) and the one pre-registered CLV row are decision rules.
- **CLV.** Read only the blue box: **Total, As recorded, Fresh, A+B**, at 100, 200, 300… lines with a closing line, with the 99% interval. Before the first hundred it says *Too early*; between two readings the last one stays. *Too few dates* at the first hundred is normal and means no edge. The daily figures in the table describe. *Edge indicated* is not enough for a bet to pay: the box also says how many points that takes at your default odds. [Closing line value](METHODOLOGY.md#closing-line-value)
- **Summary page.** It shows the same settled lines as money. Only one view gets a verdict: *Best per game*, stakes of 100, 100 and 0 PLN, all teams, all markets, the whole season, read at 100, 200, 300 and so on settled bets against coin flips (z = 2.576). It is not a gate: no model, price or grade follows from it. [Summary](USER_GUIDE_APP.md#view)
- **Stale rows** are reported apart from the headline rows. Many stale rows mean the box-score source was late on many days.

| Tab | Normal | Worth a closer look |
|---|---|---|
| Total lines, Q1 | Hit rates near 50% with wide intervals; ensemble MAE above the line's MAE; log loss of T2 and of the stored price near the coin flip's 0.693 | Many `late` or `identity` counts: lines typed after tipoff, or fixtures that moved |
| Promised and real | *No conclusion* below 100 lines per market; after that a real rate near 50% and a promise above it, as in past tests | A promise far above the whole 95% range of the real rate: do not bet on the model signal |
| Closing line value | *Too early*, then a mean near zero | Many priced lines without a closing line |
| Win probability | Reliability points near the diagonal, over-confident at the extremes | A large gap in the middle bins once there are hundreds of games |
| Model comparison | Small differences between versions | A large unexplained jump between versions: report it before acting |

### Drift warnings

Models → **Drift warnings** has two checks. They are warnings only: nothing changes by itself, and the operation status is not affected.

| Check | Normal | Warning | What to do |
|---|---|---|---|
| **Log loss (last 100 games)** | *Not enough games* for the first 100 settled games of an Active ensemble, then *Within limits* | The Active ensemble's mean log loss over its last 100 games is above 0.626 + 2.576 × 0.370 / 10 ≈ 0.721 | Check the inputs (stale box scores, conflicts). If it stays, a retraining decision is due (section 4). Only forecasts of the Active version issued while it was Active count; the count starts again after each activation or rollback. Candidate forecasts never count. An information note appears earlier, while the mean is worse than a coin flip (0.693) and not above the limit. One note is no alarm: a good model shows it in 3 or 4 of 100 windows. If it stays for weeks, look at the inputs first |
| **Total bias (last 30 NBA dates)** | *Within limits* | The median total error is further from zero than 2.576 × √(v0 + SE²), where v0 is the season-to-season variance of earlier seasons in `season_bias.json` | The line prices already allow for bias. Note it; check the bias prior in the offseason (section 5) |

The log-loss reference (mean 0.626, per-game sd 0.370, 7,214 games of 2020–21 to 2025–26) is committed in `src/nba_win_estimator/drift_reference.json` with its provenance. A total MAE alarm is not used: in the Stage 10 study it never fired, so it is too insensitive to be useful.

### Daily Update by itself

Windows can start Daily Update once a day. It is off at the start, and the program never creates, changes or removes a Windows task: you run these commands yourself. Settings shows them with your folder and your time already filled in.

**Switch it on**

1. Settings → **Daily Update by itself**: set the time (10:30 in Poland is proposed: the results of the night are in, and the evening is far away), switch it on, save.
2. Open PowerShell from the Start menu, without administrator rights, and create the task:

```powershell
$root = 'C:\path\to\nba-win-estimator-v3'   # the folder of the project
$action = New-ScheduledTaskAction -Execute "$root\.venv\Scripts\pythonw.exe" -Argument 'auto_daily.pyw' -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Daily -At '10:30'
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName 'NBA Daily Update' -Action $action -Trigger $trigger -Settings $settings
```

**Look at it:** when it last started and when it starts next. Result 0 means that the program ended, also when it had nothing to do. How Daily Update ended stands on Today.

```powershell
Get-ScheduledTask -TaskName 'NBA Daily Update' | Get-ScheduledTaskInfo
```

**Remove it**

```powershell
Unregister-ScheduledTask -TaskName 'NBA Daily Update'
```

**Another time:** change it in Settings, remove the task and create it again. The task has its own copy of the time.

**What the run does**

- It is the same Daily Update, with the same lock and the same launcher, for today's NBA date. Its log is on Operations.
- It does nothing when the switch is off, when an operation is running, or when it already ran by itself on this day in Poland. So to pause it, the switch is enough.
- It trains, activates and confirms nothing. With **Auto train** on and enough new games it asks on Today; a Daily Update that you start yourself then trains as before.
- **The computer was off at that time:** `-StartWhenAvailable` lets Windows start the missed run once, some minutes after the computer is on again and you are signed in. It stays at one run by itself on a day. Until then Today says that it has not run yet.
- **A day on which the computer was never on** is not made up for. Today names it, and the next Daily Update brings in everything that is missing.
- A missed run that starts after midnight is the one run of the new day, so nothing starts at 10:30. When the last results are then not in yet, the evening list on Today asks for a Daily Update: start it yourself.
- A Daily Update that you start yourself does not count as the run by itself. When the computer is first on in the evening, wait some minutes for the run, or start Daily Update yourself and let the second one end before you fetch the lines.

### Backups

Run **9 Backup Database** once a week, and always before training, a model change, a Full Data Refresh or a code upgrade. See section 7 for what it saves and what it does not, for the tested restore, and for [which old backups you may delete](#which-backups-to-keep).

## 4. Model lifecycle

### Roles

- The **Champion** issues the production full-game forecast. By default it is the frozen v3 fit (`v3`, status `Benchmark`). Only a v3.2 Ridge candidate that passes the promotion gate can replace it.
- The **Active ensemble** is a shadow of the Champion. Its forecasts are on Today and price the total lines and B0, but it never becomes the Champion. From v4.9.0 it changes only by an explicit activation or rollback (operation 8).
- An ensemble **Candidate** is a newly trained ensemble. Daily Update journals its forecasts beside the Active, but it never prices a line, never feeds Q1 and is never shown as the ensemble forecast. The ensemble gate judges it once (section 4, Ensemble).
- The **recipe** of an ensemble is its list of members. Five members are M1–M4 and M5b, the dynamic team-strength model; four members are M1–M4, as before v5.1.0. An ensemble keeps its recipe for good. [M5b in the ensemble](METHODOLOGY.md#m5b-in-the-ensemble)
- A full-game **candidate** runs in shadow beside the Champion. Only the newest candidate issues shadow forecasts.
- The **Q1 Champion** prices the Q1 lines: B0 (B0 + offsets with confirmed flags) unless a Q1 Challenger was activated. The newest Q1 Challenger runs in shadow.

No model becomes active by itself. Every change needs a passing gate, a reason and a typed CONFIRM. A rollback needs only the reason and CONFIRM.

### Decision table

| Signal | Action | Operation | Confirmation |
|---|---|---|---|
| **Training Readiness: Review due** (Data status) | Read Evaluation → Win probability → Learning monitor. Optionally run the offline study | 7 Evaluate Models | One click |
| **Training Readiness: Candidate training threshold reached** | Train a full-game candidate, unless a candidate is still collecting gate evidence | 6 Train New Model | Step, optional reason |
| **Promotion gate: Passes** (Models) | Change the Champion, then refit Q1 and run Daily Update | 8 Change Active Model → 16 → 1 | Reason and CONFIRM |
| New Champion worse in the Learning monitor | Restore the previous Champion | 8 with `ROLLBACK` | Reason and CONFIRM |
| **Ensemble Training Readiness: Candidate training threshold reached**, or lines show *Retrain candidate for O/U* | Back up, then train an ensemble. It is registered as the Candidate; the Active keeps pricing | 9 → 12 Train Ensemble Candidate → 13 | Step, optional reason |
| **Ensemble gate: Pass** (Models, state *Eligible*) | Fit Q1 on the Candidate's base, activate the Candidate, then Daily Update | 16 Fit Q1 Model → 8 Change Active Model → 1 | Reason and CONFIRM |
| **Ensemble gate: Fail** | Nothing changes: the Active stays and the Candidate stops being journaled. The next one can be trained in the next season | – | – |
| The Champion changed | Refit the Q1 model, then Daily Update | 16 Fit Q1 Model → 1 | Step, optional reason |
| Q1 Status says `Refit the Q1 model for <version>` | Same as above | 16 → 1 | Step |
| The newly activated ensemble behaves worse | Return to the previous Active ensemble and its Q1 model | 8 with `ROLLBACK SHADOW` (or `ROLLBACK SHADOW WITHOUT Q1`, see below) | Reason and CONFIRM |
| No Q1 Challenger registered | Train one | 17 Train Q1 Challenger | Step, optional reason |
| **Q1 promotion gate: Pass** (Models → Q1) | Activate the Challenger, then Daily Update | 19 Change Active Q1 Model → 1 | Reason and CONFIRM |
| Active Q1 Challenger worse in the Q1 comparison | Return to the previous Q1 model | 19 with `ROLLBACK` | Reason and CONFIRM |

When and whether to retrain is a methodology decision for the maintainer. The thresholds tell you when a decision is due, not what to decide.

### Full game: v3.2 Ridge candidates

**Readiness.** Two thresholds on the Settings page, counted from the latest training cutoff:

- **Review after settled games** (default 100);
- **Train after settled games** (default 400, never below the review threshold).

Two places show readiness, and they count differently:

| Where | Counts | Says |
|---|---|---|
| Data status → **Training Readiness** | New eligible games (regular season, home venue) after the cutoff, and settled Champion forecasts for the review | `Review due` from 100; `Candidate training threshold reached` from 400 eligible games |
| Models → **Training readiness** | Settled Champion forecasts after the cutoff only (**New settled forecasts**) | *A review is due* from 100; *Training is due* from 400 |

The Models figure grows only with forecasts actually issued and settled, so it can lag behind the Data status figure.

**Auto train** (Settings, default Off). With On, Daily Update trains a candidate by itself once 400 new eligible games have accumulated. It still never activates one.

**The promotion gate.** Models → **Promotion gate** shows, for each candidate against the Champion, the evidence that Change Active Model applies again before it acts. A candidate passes only when all of these hold on the common settled games after its training cutoff:

| Rule | Limit |
|---|---|
| Common prospective games | At least 100, both outcomes (home and away wins) present |
| Log loss | At least 0.001 below the Champion's, and no worse than Elo's |
| Brier score | At most 0.001 above the Champion's |
| ECE (10 bins) | At most 0.02 above the Champion's |
| Margin MAE and total MAE | Each at most 0.5 points above the Champion's |

**Passes** is 1 or 0, and **Why not** lists every failed rule. **Common games** against **Required** shows how far the candidate is.

**Train one candidate at a time.** Only the newest candidate issues shadow forecasts, and the gate counts only its forecasts issued after it was trained. Training another candidate stops the previous one from collecting evidence.

### Ensemble

From v4.9.0 a newly trained ensemble never goes live by itself. The rules are in the [Ensemble activation gate protocol](ENSEMBLE_GATE_PROTOCOL.md).

1. **Signal.** Data status → **Ensemble Training Readiness** counts new eligible games since the ensemble's training cutoff with the same two thresholds. A line status *Retrain candidate for O/U* means the paired forecast came from an older artifact without total residuals.
2. **Back up.** **9 Backup Database** before the first **12** under v4.9.0; see [Going back to older code](#going-back-to-older-code).
3. **Train.** **12 Train Ensemble Candidate** (about 6 minutes on the maintainer's PC). It registers the new ensemble as the **Candidate** and refreshes the comparison. The step asks for the **Recipe**: five members (M1–M4 and M5b, the default) or four (M1–M4). The Training block on Settings applies to M1–M4: a rolling window needs 2 to 8 seasons. M5b keeps its fixed parameters. Before it starts, the step shows **Training data through** with the last date it would use, and, if there are any, the games without an accepted result and the finished games left out because of them. Then it starts only after your tick. The reason you type is kept in the registry. The run log starts with the recipe and with how to choose four members. Nothing changes for the forecasts: the Active ensemble keeps pricing the total lines and Q1.
4. **Counting.** From the next Daily Update the Candidate is journaled beside the Active, one row per game. Models → **Ensemble gate** shows the progress: common games against 300 and NBA dates against 20. No metric from the Candidate's live forecasts is shown before the verdict.
5. **Verdict.** Daily Update evaluates the gate once, on the first 300 common settled games with fresh forecasts of both, extended to the end of that NBA date and to at least 20 NBA dates. It passes when the upper ends of the 95% intervals (bootstrap by NBA date) of the Candidate-minus-Active differences are at most **+0.010 log loss** and **+0.30 points total MAE**, and the Candidate's log loss is not above Elo's. The verdict is frozen in the registry and never recomputed. Postponed, cancelled or moved games, and games without a result 72 hours after tipoff, are dropped and counted, so they never hold the verdict back.
6. **If it passed** (state *Eligible*): **16 Fit Q1 Model** fits B0 on the Active base and on the Candidate base. Then **8 Change Active Model**: choose the Candidate, give a reason, type CONFIRM. Activation is refused without a B0 on the Candidate's base. Then run Daily Update; the new Active prices from that update on, and Q1 uses the B0 of its base.
7. **If it failed** (state *Failed*): the Active stays and the Candidate is no longer journaled. A failed Candidate is never reopened, and the next one can be trained in the next season.
8. **If the Active changed after a pass** (state *No longer valid*, "Pass no longer valid: the Active ensemble changed"): a pass counts only against the Active it was measured against. The Candidate is no longer journaled and cannot be activated. The next one can be trained in the next season.

**One verdict per season.** One Candidate per season gets a verdict, Pass or Fail. After it **12** refuses to train another ensemble until the next season. Before it, another one can be trained only when the first one failed for a technical reason, for example because M5b fails again and again. **12** then asks for that reason and for your confirmation: the first Candidate is replaced for good and the count starts again at zero. An ensemble that is just as good as the Active passes three times in four, so with several tries some ensemble would pass by luck. An activation or rollback of the Active also restarts the count of a Candidate that is still counting.

**Corrected results.** **16** checks each ensemble on the results it was trained on. A final score corrected after the training does not block it: up to five such games are named with their effect and need your confirmation. More, or a missing or added game, stop it with a clear message.

**What counts.** A game counts with the newest forecasts issued before it really began. A game without a result 72 hours after its tipoff is dropped for good, also when the result comes later. If the computer is off for more than 72 hours, the last game day before the break is therefore lost for the count.

**Which Q1 model is used.** Until the first activation or rollback under v4.9.0, Q1 keeps the earlier rule: the newest B0, whatever its base, so the upgrade changes no Q1 forecast. A B0 fitted on a Candidate's base is never used before that Candidate is activated, even when 16 fitted it last. From the first activation or rollback on, Q1 uses only the newest B0 fitted on the Active ensemble. When 16 fits both bases in one run, the Candidate's B0 is timed one second earlier, so the order is unambiguous.

**Training backtest rows.** Evaluation → Model comparison and the ensemble total PIT have rows marked *Training backtest, not gate evidence*. They belong to the first ensemble of December 2026, whose training kept a period apart. An ensemble trained with **12** is fitted on every completed game, so it has no such rows: nothing is missing when they do not appear. The gate uses only the live forecasts after registration.

**How long it takes.** At about seven regular-season games a day the sample needs about six weeks. In the simulation every sample held 300 to 313 games on 37 to 44 NBA dates. For 2026–27, whose regular season ends on 2027-04-11, train a Candidate **by about 2027-02-24** if it is to be judged this season. Only regular-season games at a home venue count; a Candidate still counting at the end of the regular season waits for the next one.

**How often an equal Candidate passes.** In the simulation on 2020–21 to 2024–25 an ensemble as good as the Active passed 76% of the time; 6.6% failed only because of the Elo condition. A Candidate worse by 0.0034 log loss, or by 0.12 points of total MAE, passed half the time. A failed gate is therefore not proof that the Candidate is worse.

**After an activation or a rollback** run **1 Daily Update** before new lines. Only forecasts of the present Active ensemble price a new line. Until it has forecast a game, a new line of that game is not stored, and the import says *Run Daily Update first*. The typed line stays in the saved inputs and Daily Update imports it. Prices already stored stay.

**Rollback.** A rollback is final for the ensemble it removes: it cannot be activated again, and because of the rule above no other one can be activated in that season. **8 Change Active Model** with `ROLLBACK SHADOW` restores the Active that preceded the last activation, and Q1 follows with the newest B0 of that base. If no B0 on that base exists, the rollback is refused with a notice. `ROLLBACK SHADOW WITHOUT Q1` then rolls back anyway: Q1 has no forecasts and no prices until **16 Fit Q1 Model** fits a B0 on that base. A Q1 model of another base is never used. Before the first activation under v4.9.0, `ROLLBACK SHADOW` keeps its earlier meaning: the shadow returns to the previous registered ensemble.

**The first ensemble of a new installation** has nothing to be compared with. Models shows the state *First ensemble*. Run **16 Fit Q1 Model**, then **8 Change Active Model** with a reason and `CONFIRM`: it becomes Active without a gate. That works only while no ensemble is or ever was Active, so never on an installation that has one. [Dated exception](ENSEMBLE_GATE_PROTOCOL.md#amendment-2027-01-02-the-first-ensemble-of-an-installation)

**If M5b fails.** Only a five-member ensemble needs M5b.

- *Five-member Candidate:* the Daily Update ends in **Review** with `Candidate: M5b could not be computed: … The Candidate is not journaled in this update.` Models shows the same warning. The Active ensemble, prices and Q1 are not affected. The games of that update do not count for the gate, unless an earlier update of the day journaled them. The warning stays until an update with forecasts journals the Candidate again.
- *Five-member Active:* no ensemble forecast is issued. Today shows the Champion as the fallback, with the reason, and Q1 uses the Champion's points. A total line gets no price (*No eligible ensemble forecast*, PASS), unless an ensemble forecast of that game was issued earlier the same day; the line then keeps using that forecast. The next successful Daily Update prices the lines again. If the failure stays, go back to the four-member ensemble with `ROLLBACK SHADOW`.
- A forecast of only four members is never issued under a five-member version.

### February: the five-member Candidate

The one page for the training with M5b. Every name in bold is an operation or a button in the app.

| When | What |
|---|---|
| **10 to 24 February 2027** | Train once. The best days are **19 to 24 February**: the All-Star break has no games, so no game is lost for the count. From 25 February to 11 April the schedule has 352 games and the gate needs 300 that count. Earlier leaves more room for lost games; **later than 24 February is too late** |
| From the next Daily Update on | The Candidate forecasts beside the Active ensemble. You see no change in forecasts, prices or Q1 |
| **About 30 March to 7 April 2027** | Daily Update gives the one verdict of this season |
| Until 1 July 2027 | Last day for **16** and every other training of this season |

**On the day.** About 20 minutes, of which the training takes about 7.

| ✓ | Step | Go on only when |
|---|---|---|
| ☐ | 1. Run **1 Daily Update** | `Success`. Data status: *Team Box Score Freshness* is `Fresh`, no open conflict, no missing result |
| ☐ | 2. Settings → Training | The window is **Expanding** |
| ☐ | 3. Models → Ensemble gate | No Candidate is *Counting* |
| ☐ | 4. Run **9 Backup Database** and copy the new folder of `data/backups` to another drive | The folder holds `receipt.json` |
| ☐ | 5. Operations → **12 Train Ensemble Candidate**, recipe **Five members: M1–M4 and M5b** | *Training data through* shows the last NBA date with games, 2027-02-18 in the break, and no game without a result is listed |
| ☐ | 6. Type a reason and start. Leave the computer on | The log ends with `Registered v40-ensemble-… (5 members: M1–M4 and M5b)` |
| ☐ | 7. Open Models | The Active has the same version as before. The new one is the Candidate, *5 members: M1–M4 and M5b*, *Counting* |
| ☐ | 8. Run **1 Daily Update** again | `Success`, and no message that begins with `Candidate:` |

The log may say `Finished games corrected since M5b was fitted`. Up to five such games are named, and the training is valid.

**In the weeks after.** Run Daily Update every day before the first tipoff. Once a week look at Models → Ensemble gate: *Common games* grows by about the number of finished games, less on days with late box scores or a game at a neutral site, and *Dropped games* holds only postponed or moved ones.

**What not to do until the verdict**

- Do not train another ensemble. It replaces the Candidate for good and the count starts at zero.
- Do not change or roll back the Active ensemble. The count starts again, and after a pass the pass is no longer valid.
- Do not leave the computer off for more than 72 hours: games without a result by then are lost for the count.
- Do not look for the Candidate's results, in the journal or anywhere else. Nothing shows them before the verdict, and the rule only works when it is read once.
- Do not change the limits of the gate after the count has begun.

**When something fails**

| What you see | What to do |
|---|---|
| `Training stopped before it began` | Nothing was registered and nothing changed. More than five old games were corrected, or one is missing or new. See [If … then …](#6-if--then-) |
| The training breaks off or the computer restarts | Look at Models. Without a new Candidate nothing was registered: run **12** again. What the broken run left is named on Data status and blocks nothing |
| Training with five members fails twice | Train with **four members** by 24 February, so that the count can still finish |
| Daily Update says `Candidate: M5b could not be computed` | The Active, the prices and Q1 are not affected. Read the reason and run Daily Update again later. Those games do not count. If it stays for days and it is before 24 February, train with four members: the step asks for the technical reason, so write what failed |
| The Candidate is registered but something else is wrong | Leave it. It is used for nothing. Going back means restoring the backup of step 4, see [Going back to older code](#going-back-to-older-code); every forecast issued after it is then lost |
| The regular season ends before 300 games | No verdict. The Candidate waits and goes on counting next season |

**After the verdict.** *Eligible*: **16 Fit Q1 Model**, then **8 Change Active Model**, then **1 Daily Update**, in this order. *Failed*: do nothing, the Active stays. Details in step 6 and 7 of [Ensemble](#ensemble). Once there is a verdict, no other ensemble can be trained this season.

### Q1 Challenger

The Challenger keeps Q1 forecasts independent of the full-game ensemble. It was not more accurate in research.

**The non-inferiority gate** (Models → Q1 → **Q1 promotion gate**) compares the Challenger with the active Q1 model on shared settled games after the Challenger's training cutoff, flags pooled, stale games left out:

| Rule | Default | Setting |
|---|---|---|
| At least **N** shared games | 300 | Q1 promotion minimum games, 100 to 5000 |
| At least 8 calendar blocks of 14 days | 8 | Fixed |
| Mean team Q1 MAE: upper end of the 95% interval of the difference below **+M** | M = 0.05 points | Q1 non-inferiority margin, 0.01 to 0.50 |
| Q1 total MAE: the same rule with the same M | – | – |

The status is `Pass`, `Fail`, `Insufficient games` or `Insufficient blocks`. Eight blocks take about 16 weeks. A pass means *not materially worse*, not *better*.

- **Refresh:** **18 Evaluate Q1 Models**. Daily Update refreshes it too.
- **Activate:** **19 Change Active Q1 Model**: choose the Challenger, give a reason, type CONFIRM. The operation recomputes the gate and refuses a Challenger that fails. Then run Daily Update to price lines with it.
- **Roll back:** 19 with `ROLLBACK`. It restores the model before the activation in force. A second one goes one activation further back, or says *No previous Q1 Champion is available for rollback*: a model that was rolled back returns only through its gate.
- **Train one Challenger and leave it.** Only the newest Challenger issues forecasts, and its gate counts games after its own training cutoff. Retraining restarts the 16 weeks.

### Registry statuses

Models → **Full game**:

| Status | Meaning |
|---|---|
| `Benchmark` | The frozen v3 fit. **Active** = 1 while it is the Champion, the default |
| `Active` | A v3.2 Ridge candidate that passed the gate and was activated: the Champion |
| `Candidate` | A Ridge candidate in shadow, or the ensemble Candidate: journaled beside the Active, counting gate games |
| `Active ensemble` | The ensemble that prices the total lines and is the base of Q1. **Active** stays 0: that column marks the Champion |
| `Eligible` | An ensemble Candidate whose gate passed; 8 Change Active Model can activate it, and it is the only ensemble that operation offers |
| `No longer valid` | An ensemble Candidate whose pass was measured against an Active that has since changed. It is no longer journaled and cannot be activated |
| `Failed` | An ensemble Candidate whose gate failed. It is no longer journaled and cannot be activated |
| `Superseded` | An ensemble Candidate replaced by a newer one before its verdict |
| `Retired` | An ensemble that was Active under the gate protocol and was replaced by an activation or a rollback |
| `Earlier` | An older ensemble registered before v4.9.0 that is not the Active |
| `Rejected` | An ensemble removed with `ROLLBACK SHADOW` while no activation under the gate protocol was in force (the earlier rollback rule), or a Ridge candidate rolled back with `ROLLBACK` |
| `Unavailable` | The artifact failed its checksum or is missing. Restore it from a backup |

Models → **Q1**:

| Status | Meaning |
|---|---|
| `Q1 Champion` | The model that prices Q1 lines |
| `B0 (not active)` | The newest B0 while a Challenger is the Q1 Champion |
| `B0 for the Candidate` | The newest B0 fitted on the ensemble Candidate's base, needed before its activation |
| `Q1 challenger (shadow)` | The newest Challenger, forecasting in shadow |
| `Superseded` | An older B0 or Challenger, replaced by a newer fit |
| `Unavailable` | The artifact failed its checksum |

### The player model of Matchups

The player forecasts come from one file per season, `data/matchups/model/player-model-<season>-*.npz`, built from the stored box scores of the seasons before. It is built once and does not change during the season, so a forecast of March uses the same model as one of December.

- **By itself.** Every Daily Update builds for up to 40 seconds and stops. The build has 13 steps. On a busy computer one step took 13 to 44 seconds, so it can take up to 13 updates.
- **At once.** Close no window, start no other operation, and run in the project folder:

  ```powershell
  .\.venv\Scripts\python.exe -m nba_win_estimator.matchups_player_model --data-dir data
  ```

  It takes about five minutes on a busy computer. It holds the update lock, so an operation started meanwhile waits. It writes only `data/matchups/model`.
- **What it needs.** The stored player box scores of the earlier seasons, `data/q1/`. If a season is missing, nothing is built, the page names the season, and Daily Update stays Success.
- **Next season.** The settings, the spread of each statistic, the statistics with a range and the chances of a blowout are fixed in the code (`matchups_player_model.py`, `matchups_live.py`) with the numbers of the study. A new season needs the study run again, which is a methodology decision and a code update. Until then Matchups saves nothing for the new season.

### The closing line source

The step is off until you switch it on. What you do once:

1. Create a free account at <https://oddspapi.io> and copy the key.
2. Save it as a Windows user variable. In PowerShell: `[Environment]::SetEnvironmentVariable('ODDSPAPI_API_KEY', (Read-Host 'Key'), 'User')`. Then close the app and start it again.
3. Operations → Maintenance → **Check Closing Line Source**. It uses about 7 requests of the month and says what it found, and which bookmakers your plan allows: each one is asked once. Run it once more after the update to v5.9.0, because earlier checks did not test the plan. Compare the total of its example game with another page: it is the last one before the planned start, overtime included.
4. Settings → **Closing lines by themselves**: your own bookmaker if you like, the switch, Save. Only bookmakers that the last check found are offered. Betclic is not covered, which changes nothing for the reading: it always uses Pinnacle.

What to know:

- The free plan has 250 requests a month, counted anew on the first day of the month. A normal month needs about 30: one per Daily Update that has games to ask for. The price history itself is not counted.
- The count is read from the source before anything is asked. The step stops 50 requests before the limit and says how many games are left.
- A game is asked for on at most three days, within 7 days of its tipoff. Then the status line of the update names it once, and you can still type its lines. When the source lists no finished NBA game at all, the update says so and no game loses a day.
- A failed check names the question that failed: the account, the bookmakers, the markets, the games or the price history. For the price history it tries up to three games.
- If a later check does not pass, the step is off until a check passes again. The start date and the stored lines stay.
- A bookmaker that the plan refuses (error 403) costs only its own line: the program asks again for Pinnacle alone.
- **Never** change the reference bookmaker because of a result. It is fixed in the code (`REFERENCE` in `odds_source.py`), and another one is a methodology decision. [Closing lines from a source](METHODOLOGY.md#closing-lines-from-a-source)

## 5. Season calendar

The code knows the 2026–27 season: opening night 2026-10-20, NBA Cup final 2026-12-11, last regular-season day 2027-04-11, play-in from 2027-04-13, playoffs from 2027-04-17. Daily Update accepts today or tomorrow from opening night through 2027-07-01 and refuses other dates with *Select today or tomorrow on the verified NBA Eastern calendar*. Outside these dates only the operations that need no games run: **5 Rebuild Team Ratings**, **9 Backup Database**, **7**, **13** and **18** (the evaluations) and **Check Closing Line Source** (from v5.10.0).

| Phase | What happens | What to do |
|---|---|---|
| **Preseason** | Preseason games are not forecast. A new season needs its calendar in the code (`SUPPORTED_SEASON` and `CALENDARS` in `current_data.py`, with its neutral-site games) | Get the code update before opening night. Then **9 Backup Database**, **11 Check API Key** and a first Daily Update on opening day |
| **Opening weeks** | Few games per team. The v3 Champion's total input is imputed with the training median until a team has a scoring history, so many totals sit at about 223–224. The current bias needs 30 settled games in the last 30 NBA dates; until then lines are priced from the season prior alone and note *Current bias missing*. Core players are filled from the previous season | Expect *Preliminary* rows and wide intervals. Do not train or change models on these weeks |
| **NBA Cup final** | A neutral site: no home advantage, no Q1 forecast, outside the evaluation cohort | Nothing |
| **Trade deadline** | The models see teams, not players. Ratings and form follow a traded roster only as games are played. The listed players come from each team's last 10 games, so they catch up after a few games. A traded player leaves the list of his old team after his first game for the new one | Check the listed players on Inputs before marking them. No model change for the deadline alone |
| **All-Star break** | Several days without games. Daily Update succeeds with no forecasts | Nothing. A good moment for a backup and a look at Evaluation |
| **Neutral-site games** | Known ones are listed in the code (`NEUTRAL_GAMES`). One that is not played on its date gives a warning at every update; an unknown one does not stop Daily Update: it is forecast as a normal home game, with a home advantage that does not exist | Report an unknown one at once, best before Daily Update issues its forecasts: a stored forecast stays as it is. The calendar needs a code update. See [A neutral-site game changes](#a-neutral-site-game-changes) |
| **End of the regular season** | Rest days and resting starters, which the models do not see | Flag absences carefully. Readiness counts stop: they count regular-season games only |
| **First week after the regular season** | The odds histories of the season can still be downloaded | [April: the odds histories](#april-the-odds-histories) |
| **Play-in and playoffs** | Full-game forecasts and total lines continue. **No Q1 forecasts or Q1 lines**: Q1 covers regular-season games at a home venue only. Model comparisons, readiness and gates count regular-season games at a home venue only | Keep running Daily Update. Expect the gates and readiness to stand still |
| **Offseason** | No games. After 2027-07-01 imports, updates, trainings and fits stop; backup, rebuild and the evaluations still run | Steps 2, 3 and 7 of the list below **by 2027-07-01**, the rest when you like |

**Offseason checklist:**

1. **9 Backup Database**, then copy `data/backups` to another drive.
2. **By 2027-07-01**, because **6**, **12**, **16** and **17** refuse to run after it. Decide on refits. Training, windows and Champion changes are methodology decisions. If you refit: **6** and/or **12**, then **13**, then **16 Fit Q1 Model**; train a new Q1 Challenger with **17** only if you accept restarting its gate.
3. Refit the T2 weight once after the regular season, by the rule in `src/nba_win_estimator/total_shrink.json`: the weight on a grid from 0.00 to 1.00 with the highest no-push log likelihood on all earlier seasons with lines, ties to the smaller weight. The Stage 10 study code (`python -m nba_win_estimator.recalibration_study`) computes it. The new value is a methodology decision and a code update of that file; nothing refits it automatically. Until then a later season keeps the committed w, and its lines show *Refit due*.
4. Check the bias prior. `python -m nba_win_estimator.bias_drift` recomputes the season table read-only and compares it with `src/nba_win_estimator/season_bias.json`; `--output` writes a new table to review. Changing the committed table is a methodology decision.
5. Rerun the market benchmark only if a newer historical line set is available. `python -m nba_win_estimator.market_history ingest --source <file>` and then `benchmark` write a new folder under `data/market_history/exports/`. [Benchmark protocol](MARKET_BENCHMARK_PROTOCOL.md#reproduce)
6. Refit the value of one point of line that My bets uses, `src/nba_win_estimator/line_value.json`. `python -m nba_win_estimator.line_value --data-dir data --output <new file>` measures it from the stored historical lines and the errors of the registered Q1 model, and writes a new file to review; it never overwrites one. Changing the committed file is a methodology decision and a code update. Without a refit the old values stay in use.
7. Refit the player model of Matchups for the next season: see [The player model of Matchups](#the-player-model-of-matchups). Then read your player lines by the rule of the [Matchups protocol](MATCHUPS_PROTOCOL.md#reading-my-player-lines-after-the-season).
8. Read **After the season** on Season in View: the saved chances against what happened. One season is little evidence, so it is no reason by itself to change the strength it uses.
9. Get the code update with the next season's calendar. The format of the playoffs and the tie-break rules of Season in View have to be checked with it (`season_rules.py`).

### April: the odds histories

The [protocol for April 2027](APRIL_2027_PROTOCOL.md) needs the odds histories of the regular season from 1 January 2027. The program does not fetch them. In the **first week after the regular season, 12 to 18 April 2027**:

1. Choose an evening without other fetches: no *Fetch tonight's lines* and no Check Closing Line Source while it runs, so that the requests do not get in each other's way.
2. Run your own download script, the one of December. Keep the files outside this repository: they hold bookmakers' prices and are not for publication.
3. Check that every game from 1 January to 11 April is there, and write down the ones that are missing. Do not look at a price beside a result.
4. Score once by the protocol. A second scoring of the same games is not allowed.

## 6. If … then …

| If | Why | Then |
|---|---|---|
| **Stale team box scores** on Today, Data status or a line | The box-score release had not reached the latest completed NBA date when the forecast was issued | Wait a few hours and run Daily Update again. A fresh forecast before tipoff lets the next import price the unchanged line (`repaired`). Stale forecasts stay in the journal and are evaluated apart |
| Status **Review** | Something needs a look; the operation ran | Read the message in the run panel and on Data status, then the matching row below |
| Status **Error** | The operation stopped. A data refresh keeps the last verified journal | Read the message and the run log (Operations → Recent runs). Fix the cause and run the operation again. *Unexpected error, …* is a fault in the program: keep the run log and report it |
| *A @ B (date) has no final score yet; one can be typed on Results from … UTC* | The provider still lists an earlier game as scheduled or in progress, or has not been read since. The other games have their forecasts | Wait for the provider, or enter the score on Results from the named time and run **2 Import Manual Results**. When the provider finishes the game, it confirms your score or opens a conflict |
| *A @ B (date) is missing from the provider's list …* | The game was listed before and is gone. The provider was asked for it by its ID and did not help. It gets no forecast and does not count as played | Look up on the official schedule what happened. If it was played, enter the score on Results. If it was moved or cancelled, usually the provider lists it again within days; if not, it needs an entry in `SCHEDULE_EXCEPTIONS` (a code update) |
| *A @ B (date) was moved to …*, or *was postponed* or *called off* | The provider gave a known game a new date or called it off. Said once | Nothing |
| *A @ B (date) has no valid tipoff time and is left out* | The provider gives no tipoff, or one on another date | Run Daily Update again before tipoff |
| *A @ B (date): the provider lists a final score without a valid tipoff time*, or *before the scheduled tipoff* | The score cannot be checked against the start of the game | Nothing. The first counts once the NBA date is over; the second counts when the provider corrects it, or type the score on Results |
| *A @ B (date) had a result and is now listed as …* | The provider took a final score back | Nothing for a day. If it stays, compare with the official result and enter the score on Results |
| *A @ B (date): the provider changed this final, from … to …* | The provider corrected a score, a date or the teams of a finished game. The newer version counts now. Said once | Compare with the official result. If the new version is wrong, report it: a typed score cannot replace a final score that the provider confirms |
| *A @ B (date): the provider has it twice, as … and …* | The provider holds one game under two IDs. One of them is used | Nothing. With *different final scores* neither counts: enter the official score on Results for one of them |
| *HOU is listed twice on …* | The provider gives one team two games on one date, so one of them is wrong. Nobody can say which, so both count as listed. Said while the date is still read, about a week | Compare with the official schedule. If the wrong game gets a final score, report it: only a code update can leave it out |
| *A @ B (date) and A @ B (date) have the same final score* | Two finals of the same teams with the same score at most two days apart. The provider may hold one game under two IDs and dates. Both count | The same |
| *A @ B (date) is left out: recorded in SCHEDULE_EXCEPTIONS* | The code says that this game is not played on its date | Nothing. If it is played after all, the entry has to go (a code update) |
| *A @ B (date) is left out: a newer reading of it differs* | The journal knows a newer tipoff or status than the read this update used, for example after a Force API Refresh that failed | Run Daily Update again after five minutes |
| *A @ B (date), bdl:…, cannot be read (…)* | One row of the provider's list is wrong or lacks something. The date is read again at every update | Nothing for a day. If the game was never played, it needs an entry in `SCHEDULE_EXCEPTIONS` (a code update) |
| *A @ B (date) is left out: the provider still lists it as scheduled for …*, or *gives its status as …* | A game of today that should have begun, or whose status does not fit its tipoff | Run Daily Update again before tipoff |
| *The provider's list leaves out N known games, so it is incomplete and was not used* | More than 15 known games are missing at once. Nothing was recorded and no forecasts were issued | Run Daily Update again after five minutes, or later |
| *The opening slate of … has N known games instead of 3* | An opening-night game was moved or cancelled, or never listed | Record it in `SCHEDULE_EXCEPTIONS` (a code update) |
| *… this neutral-site game is not played on its date. Check NEUTRAL_GAMES* | A game abroad was postponed, cancelled or moved | [A neutral-site game changes](#a-neutral-site-game-changes) |
| *A @ B (date): the typed score and the provider's differ. Resolve the conflict*, or *the provider took back its final score, and the typed one differs from it* | An open full-game result conflict. The game counts for nothing until then; the other games have their forecasts | Results shows it. **10 Resolve Result Conflict**: choose the conflict, the source to keep (API or manual) and a reason |
| *N earlier NBA results are pending: A @ B (date), …* | The games before the date you asked for are still being played, for example shortly after midnight Eastern, or tomorrow's forecasts were asked for while games of today are still to be played. The first forecast of a game is the one that is evaluated, so it waits for their results. A game that takes longer than four hours no longer holds anything back | Run Daily Update again when those games are over |
| Q1 result conflict | BALLDONTLIE and ESPN Q1 scores disagree. The game's Q1 lines stay pending; forecasts are not blocked | **10 Resolve Result Conflict**: choose the Q1 conflict, BALLDONTLIE or ESPN, and a reason |
| A start is refused: *… is running* or *A launcher operation started outside the app is running* | One operation at a time | Wait; the sidebar follows the run. A console run of `update_forecasts.cmd` blocks the app too |
| *Not started. A launcher operation is already running* (console) | Another run holds the launcher lock. The message names it, or gives no name when it is a v4.9.1 launcher | Wait for it to finish |
| *Not started. The input source is still the workbooks*, or *No input source is chosen* | `data/inputs/input_source.json` names the workbooks or is missing | Data status → *Use the app as the input source*. [Switching from the workbooks](USER_GUIDE_APP.md#switching-from-the-workbooks) |
| *Left by an interrupted run* (app, and from v5.10.0 the summary of Daily Update) or *Left by an earlier run* (console) | A crash, a restart or a closed console cut an operation off | It blocks nothing. Read what it says about each file, then run the operation again; see below |
| *Timed out waiting for a BALLDONTLIE cache lock* | Another operation held the update lock for 20 minutes | Wait for that operation, then retry |
| *BALLDONTLIE key is missing* or *Set a valid BALLDONTLIE_API_KEY* | The Windows user variable `BALLDONTLIE_API_KEY` is not set | Set it, restart the app, run **11 Check API Key**. Operation 11 checks only that the key is set, with no request |
| HTTP 401 | The key is wrong or expired | Check the key at the provider |
| HTTP 429; *Games rate limit persisted after bounded retries*; *Retry-After exceeds the automatic retry limit*; *cooldown exceeds the automatic retry limit* | Too many requests. Requests are spaced at least 15 seconds apart and retried up to 3 times, waiting at most 120 seconds | Wait a few minutes. Close other programs that use the same key. Check **HTTP 429** in the operation log |
| A game was **postponed** or canceled | Postponed, canceled and abandoned games never hold back the other games. New lines for them are refused (*Fixture is postponed or canceled*) | Nothing. Forecasts and lines for the original date are not graded against a result on another date; the game gets new forecasts on its new date |
| A line has **no probabilities** | Its status says why: *Stale team box scores*, *No eligible ensemble forecast*, *Retrain candidate for O/U* or *Refit the Q1 model for …* | Run Daily Update before tipoff and import again. For *Refit the Q1 model for …* run **16 Fit Q1 Model** first. *Retrain candidate for O/U* means that the Active ensemble is too old to price totals. A training does not help before tipoff: a new ensemble is only a Candidate and prices nothing until it is activated |
| A **Q1 line stays in PASS** with probabilities | **Price only confirmed flags** is On and a flag is blank | Tick **Absences checked** for both teams, save, Import now |
| A Q1 line is PASS and says *NAME returns after N missed games* | A player of **Long absences** is marked *Available* or *Uncertain* for his first game back. No model knows about the return | Nothing, or mark him *Out* if the return is cancelled |
| A Q1 grade is lower and says *depends on NAME* | The grade holds only if the uncertain player plays | Set his status when you know it, save, Import now |
| Inputs lists **only five players** per team | The longer list is written by Daily Update from v5.3.0 on | Run Daily Update |
| *Saved for an older player list* on Inputs | The core five changed after you saved. The import still uses the saved groups | Look at the named players and save the game again, then Import now |
| The table refuses to save: *flag 1 does not match the 0 core players marked Out* | A flag typed without names disagrees with the statuses | Mark who is out, or clear the flag |
| *Priced on an earlier forecast* on Today | A later update issued a new forecast. A stored price stays | Nothing. A changed line or status is priced on the newest forecast |
| A core player is **not listed** | He missed the last games, so he has few minutes in them. From 10 games missed in a row he is under **Long absences** | Nothing. Only listed core players count for the flag |
| A line is **late** | It was recorded at or after tipoff | Nothing; it is stored as PASS and left out of evaluation. If the tipoff was moved back and the game has not begun, press **Import now** again: the line is then recorded in time |
| A game **moved to another date** and its fields are empty again | The line, flags and closing lines of the old date do not count for the new one | Enter them again, even when they are the same, then **Import now** |
| A game is **missing on Inputs** | Inputs lists the dates of the last Daily Update; earlier dates are in its Archive tab. *The listed games are not today's or tomorrow's* means none ran today | Run Daily Update, for tomorrow if needed |
| **The app shows old data** | Pages read the exports of the last run | Data status → Exports: check **Modified UTC**. After an Error, run Daily Update again. *Lacks newer columns* goes away after the next Daily Update |
| *attempt to write a readonly database*, or Data status cannot read the journal | A write was cut off and left `forecast_ledger.sqlite3-journal`; read-only access cannot undo it | Do not delete that file. Run **5 Rebuild Team Ratings** or Daily Update; it rolls the cut-off write back |
| **PC crash or shutdown during an operation** | The run never finished | See below |
| `Review` with *The drift warnings were not computed*, *The ensemble gate was not evaluated* or *The T2 prices were not exported* | That step failed; the message ends with the reason. The forecasts are issued. Until it works again, the drift warnings are empty, Models keeps the earlier count of the Candidate, or the T2 prices are missing | Run Daily Update again. If it repeats, keep the message and the run log: the code needs a look |
| `Review` with *The player forecasts of the Matchups page were not saved* | Only the last step failed; the message ends with the reason. All other forecasts, prices and grades are complete | Run Daily Update again. *… is damaged* or *cannot be read*: move the named file out of `data/matchups/model`; Daily Update builds it again |
| `Review` with *Season in View was not updated* | Only the last step failed; the message ends with the reason. Everything else is complete | Run Daily Update again on the same NBA date. A date without a saved simulation stays empty in the chart |
| Season in View names teams with missing games | The schedule in the local data does not hold 82 games for them yet, or a postponed game has no new date | Nothing to repair by hand. Run Daily Update; the simulation counts only games it knows |
| Matchups says *… was written by a newer version of the app* | You went back to older code | Return to the newer code. The file is left as it is |
| *Not written, because another program has it open: …* | Another program, often Excel, holds an export file. The operation tried again for a few seconds and at its end. Forecasts, lines and results are in the journal; only this file still shows the earlier state | Close the file there, then run the operation again |
| *Backup saved … but it is not complete* | A registered model file is missing or damaged in `data/models/v32` | Copy the named file back from an earlier backup, then run **9 Backup Database** again. The forecasts of that model stay unavailable until then |
| *Backup saved … but it is not complete* and *bets/bets.sqlite3: not saved* | The file of My bets is damaged or busy. Everything else is in the backup | Run **9 Backup Database** again. If it repeats, restore the bets file from an earlier backup: [My bets only](#my-bets-only) |
| The status line says that closing lines were not fetched | Only this last step failed; the message ends with the reason. The forecasts are complete | Nothing at first: the next Daily Update tries again within 7 days. If it repeats, see [The closing line source](#the-closing-line-source) |
| The evening list says that an entry of **Roster changes** ended | The player was marked Out and played | Check the entry on Inputs → Roster changes; enter it again if it was the box score of another game |
| *Backup saved … but it is not complete* and *market/market.sqlite3: not saved* | The file with your odds, market lines, marks and roster changes is damaged or busy | Run **9 Backup Database** again. If it repeats, move the file aside and copy the one of an earlier backup back, as for [My bets only](#my-bets-only) with the folder `market` |
| My bets says *The bets file is busy* | Another tab, a backup or a sync program holds the file for a moment. Nothing was saved | Wait a few seconds and save again |
| My bets says *The bets file … could not be used* | The file was cut off or changed by another program. Nothing is written to it any more | [My bets only](#my-bets-only) |
| My bets says *… was written by a newer version of the app* | You went back to older code | Return to the newer code. The file is left as it is |
| A coupon stays **Open** although the game is over | No accepted score is stored: Daily Update has not run since, a result conflict is open, or the Q1 score is missing | Run Daily Update. For an old Q1 score that the app never had, set the result by hand on My coupons |
| A coupon asks for the **paid amount** | A push or a cancelled game in a double: the odds of the other bet are not known | Copy the paid amount from the bookmaker on My coupons |
| **Restoring from a backup** | Data damaged or a change to undo | Section 7 |
| Status **Review** with `Candidate: M5b could not be computed …`, or the warning *The last update did not journal the Candidate* on Models with that reason | M5b failed for the five-member Candidate. Nothing else is affected | Run Daily Update again before tipoff. If it stays, [If M5b fails](#ensemble) and the February checklist |
| `Candidate: The team box scores are not available …` or `… no verified Active ensemble …` | The Candidate is journaled only beside a full forecast of the Active ensemble | Solve the problem of the Active ensemble, named in the same status line, then run Daily Update again |
| `Training stopped before it began: the finished seasons differ too much from those M5b was fitted on` after 12 | More than 5 games of 2018–19 to 2025–26 were corrected since M5b was fitted, or a finished game is missing or was added. The message names them. Nothing was trained | Compare the named games with the official results. If the stored data is wrong, repair it with **3 Force API Refresh** for the dates of those games and train again. If the source really changed, a new fit of M5b is a methodology decision; until then only four members can be trained (recipe **Four members**, or `--recipe four`) |
| *M5b could not be computed … No ensemble forecast was issued* on Today | The Active ensemble has five members and M5b failed; the Champion fallback is shown | Run Daily Update again. If it stays, `ROLLBACK SHADOW` with 8 |
| Activation refused: *Fit Q1 Model (16) has not fitted a B0 on the Candidate yet* | No B0 was fitted on the Candidate's base | **16 Fit Q1 Model**, then 8 again |
| Activation refused: *The Candidate is Counting* or *… Failed* | Only an Eligible Candidate can be activated | Wait for the verdict; a failed Candidate stays inactive |
| Activation refused: *Pass no longer valid: the Active ensemble changed* | The Active changed after the verdict | Nothing this season. The next Candidate can be trained in the next one |
| Activation refused: *… only once: after a rollback a new Candidate is needed* | The ensemble was Active before and was rolled back | Nothing this season. A rollback is final |
| `Training not started: it needs your confirmation` after 12 | A finished game has no accepted result, so the training would stop before it, or a counting Candidate would be replaced. The message names everything | Run Daily Update. Settle what is left on Results or with **10**, run Daily Update once more and train again. Or tick the confirmation in the step; in the console repeat the command with `--accept` and the code shown |
| `Training not started. … already has the verdict of this season` after 12 | One Candidate per season gets a verdict | Wait for the next season |
| `Q1 fit not started: results were corrected after the training` after 16 | Up to five final scores were corrected since the ensemble was trained. They are named with their effect | Compare them with the official results. Then open the step of **16** again and tick *I confirm these corrected games*; in the console `--accept` and the code shown |
| `Q1 fit not started: … from before the training … no accepted result now` after 16 | A score of an earlier date is open again: a result conflict, or a final the provider withdrew. Every later game waits for it | Settle the named game on Results or with **10 Resolve Result Conflict**, run Daily Update and start **16** again |
| `Q1 fit stopped before anything was registered: the results differ too much` after 16 | More than five corrected games, or a missing or added one | Check the named games and repair wrong data with **3 Force API Refresh** for their dates. If the source really changed so much, activation is a methodology decision |
| *Run Daily Update first* for a line, after an activation or rollback | The present Active ensemble has not forecast that game yet. The line was not stored | **1 Daily Update**. It issues the forecast and imports the typed line. If the message stays after the update, that update could not forecast the game with this ensemble; its status says why |
| *Run 16 Fit Q1 Model and then Daily Update first* for a Q1 line | The Active ensemble has no Q1 model, for example after `ROLLBACK SHADOW WITHOUT Q1`. The line was not stored | **16 Fit Q1 Model**, then **1 Daily Update** |
| *No verdict: the loss of N of M games is not a finite number …* | A fault in a stored forecast, not a result of the gate | The Candidate keeps its state and there is no verdict. Keep the run log and report it |
| Rollback refused: *… Enter ROLLBACK SHADOW WITHOUT Q1 …* | No B0 exists on the base of the ensemble to restore | Roll back with `ROLLBACK SHADOW WITHOUT Q1`, then run **16 Fit Q1 Model** and Daily Update. Q1 has no forecasts and no prices until then. Running 16 before the rollback does not help: it does not fit the base of the ensemble to restore |
| Q1 says *No Q1 B0 model is fitted on the Active ensemble …* | A rollback without Q1, or a registry restored without that B0 | **16 Fit Q1 Model** → 1 |

### A neutral-site game changes

The provider does not say where a game is played, so the games abroad are listed by hand in `NEUTRAL_GAMES` in `src/nba_win_estimator/current_data.py`. When one of them is postponed, cancelled or moved, Daily Update keeps working and repeats a warning. If the two teams meet on another date, the program does not guess the venue: that game counts as a home game of the team the provider lists as home, with home advantage and an ensemble and Q1 forecast.

To end the warning, two lines of code have to change:

1. Record the old date in `SCHEDULE_EXCEPTIONS`: `(date(2027, 1, 14), frozenset({"NOP", "SAS"})): MOVED,` or `CANCELLED`.
2. Only if the new date is also at a neutral site, add the new date to `NEUTRAL_GAMES`. Do this before Daily Update issues forecasts for that date: the game is neutral from the next update on, but a forecast already issued with home advantage stays in the journal as it is.

The same entry lets the finished season pass its check next summer (*Season … is missing a verified neutral-site matchup*, *… Regular-season totals differ from 82*). An ordinary game that is never made up needs the entry `CANCELLED` too: the check then accepts 81 games for its two teams.

**After a crash or shutdown during an operation:**

1. Start the app. The interrupted run shows *Ended unexpectedly*, and the box *Left by an interrupted run* on Data status and Operations lists what it left. Nothing there blocks a new run and nothing is deleted for you. Read the log under `data/app/runs/<run ID>/output.log`.
2. Leave `launcher.lock` and `update.lock` in `data/exports/current`. They are operating-system locks that end with the process; the files themselves are harmless.
3. **Never delete `forecast_ledger.sqlite3-journal`** if one is beside the journal. It holds what SQLite needs to undo the interrupted write. While it is there, everything that only reads the journal fails with *attempt to write a readonly database*: the Journal block of Data status, **9 Backup Database** and the evaluations. Run **5 Rebuild Team Ratings** (offline) or Daily Update: the first operation that writes the journal rolls the interrupted write back and removes the file. This was tested on a copy of real data: the committed rows stayed, the unfinished write was gone and the integrity check passed.
4. With nothing running, these leftovers are not read and may be removed:
   - `*.tmp` files from an interrupted file write in `data/exports`, `data/inputs` or `data/models`;
   - the records of interrupted runs in `data/app/interrupted`;
   - a `data/backups/journal_and_models_*` folder without `receipt.json`: an incomplete backup, never to be restored;
   - `data/cache/balldontlie-nba-v1/v32-refresh-*` from an interrupted Force or Full Data Refresh; the live cache is changed only after the download validates.
5. A folder `outputs/.excel-*` is a staging folder of a workbook refresh by version 4. **If it holds `previous.xlsx`, that is your workbook as it was before the refresh**: open the workbook in `outputs` first, and keep `previous.xlsx` if that one does not open. Otherwise the folder can be removed.
6. Run the operation again. Daily Update verifies the sources and journal again; the journal is append-only, so a repeated issuance with the same inputs reuses the saved forecast.

## 7. Backups and recovery

### What is saved

| Backup | When | Where | Contains |
|---|---|---|---|
| **9 Backup Database** | When you run it | `data/backups/journal_and_models_<UTC time>/` | The journal, checked for integrity and row counts; `exports/modeling/holdout/model_parameters.json`; `models/v32/registry.json` and every artifact; from v4.7.1 every JSON file under `data/inputs` (input source, settings, lines and flags per date, manual scores); `bets/bets.sqlite3`, your coupons, payments and confirmed balances, if you use My bets; `matchups/matchups.sqlite3`, the saved player forecasts and your player lines; from v5.7.0 `market/market.sqlite3`, your odds, market lines, marks and roster changes, from v5.12.0 with the injury reports that you took over; from v5.8.0 `season/season.sqlite3`, the saved simulations of Season in View; and `receipt.json` with the SHA-256 of every file |
| Journal migration | Automatically, before a code version changes the journal schema | `data/backups/forecast_ledger_pre_<label>_<UTC time>.sqlite3` | The journal before the change: `pre_v41`, `pre_v42`, `pre_q1v1`, `pre_clv`. Needed to go back to older code. `pre_statuses` is the journal before its first player status; going back to v5.2.1 does not need it |
| Last good slate | When a data refresh fails | `data/exports/current/daily_forecasts_last_good.csv` | The last slate with state `ready` |

Inside a Backup Database folder the journal is in a **subfolder named `forecast_ledger.sqlite3`**, as `forecast_ledger.sqlite3\forecast_ledger_pre_v32_<UTC time>.sqlite3`. The file name keeps an old label; it is the full current journal. A data folder without `data/inputs` is backed up without it.

If Backup Database fails, it removes the folder it had started (from v4.7.1), so every `journal_and_models_*` folder with a `receipt.json` holds everything that was there. From v5.2.1 it also compares every registered model file with its registered checksum. If one is missing or damaged, the run ends with `Review` and names it, the message says *Backup saved … but it is not complete*, and `receipt.json` lists it under `problems`. Data status → **Backups** lists the folders in `data/backups` and whether each has a receipt. The journal copies of migrations are files, not folders, so they are not in that list.

**Not in any backup:** the API cache, the box-score and player-box snapshots, the exports, the app's run logs and the old workbooks. Backups made before v4.7.1 do not contain `data/inputs`.

### Restoring safely

There is no restore operation; you restore by hand in PowerShell. Everything recorded after the backup is lost: forecasts issued since then cannot be issued again, because their tipoffs have passed. Restore only to repair damage or to return to older code.

**How this was tested (v4.7.1).** On a temporary copy of a real data folder: Backup Database; then a journal migration, a new Q1 model in the registry, changed and new input files, and a write cut off mid-transaction; then the steps below. Every file matched `receipt.json`, the journal opened with the backup's contents and integrity, the registry and inputs were the backup's, and Rebuild Team Ratings ran on the restored copy. The same sequence runs on synthetic data in `tests/test_backup.py`.

1. **Stop.** Stop the app (Ctrl+C in its window). Make sure no operation runs: no run in the sidebar, no `update_forecasts.cmd` window.
2. **Back up the current state** with **9 Backup Database** if it still works. If it fails with *attempt to write a readonly database*, skip it: step 3 keeps that state.
3. **Move the current state aside.** In PowerShell in the project folder, set the backup to restore and run:

   ```powershell
   $data = (Resolve-Path .\data).Path
   $backup = "$data\backups\journal_and_models_<UTC time>"   # the backup to restore
   $aside = "$data\backups\before_restore_" + (Get-Date -Format 'yyyyMMddTHHmmss')
   New-Item -ItemType Directory $aside | Out-Null
   Move-Item "$data\exports\current\forecast_ledger.sqlite3*" $aside
   Copy-Item "$data\models\v32" "$aside\models_v32" -Recurse
   Copy-Item "$data\exports\modeling\holdout\model_parameters.json" $aside
   Move-Item "$data\inputs" "$aside\inputs"
   if (Test-Path "$data\bets") { Copy-Item "$data\bets" "$aside\bets" -Recurse }
   if (Test-Path "$data\matchups") { Copy-Item "$data\matchups" "$aside\matchups" -Recurse }
   if (Test-Path "$data\market") { Copy-Item "$data\market" "$aside\market" -Recurse }
   if (Test-Path "$data\season") { Copy-Item "$data\season" "$aside\season" -Recurse }
   $restoreBets = $false   # $true also takes My bets back to the backup
   $restoreMatchups = $false   # $true also takes the player forecasts and lines back
   $restoreMarket = $false   # $true also takes your odds, market lines, marks and roster changes back
   $restoreSeason = $false   # $true also takes the saved season simulations back
   ```

   **My bets** has a file of its own, `data/bets/bets.sqlite3`. It does not depend on the journal, so restoring the journal is no reason to lose the coupons you typed since. Leave `$restoreBets` at `$false` unless the bets file itself is damaged. The same holds for `data/matchups/matchups.sqlite3` and `$restoreMatchups`, for `data/market/market.sqlite3` and `$restoreMarket`, and for `data/season/season.sqlite3` and `$restoreSeason`.

   The journal moves together with a `forecast_ledger.sqlite3-journal`, if there is one. **Never leave that file beside a restored journal**: SQLite would play it into the restored file and bring back the state you are replacing. The test showed exactly that. Moved together, the pair stays consistent and can be opened later.
4. **Copy the backup back:**

   ```powershell
   Copy-Item (Get-ChildItem "$backup\forecast_ledger.sqlite3\*.sqlite3").FullName "$data\exports\current\forecast_ledger.sqlite3"
   Copy-Item "$backup\models\v32\*" "$data\models\v32" -Recurse -Force
   Copy-Item "$backup\exports\modeling\holdout\model_parameters.json" "$data\exports\modeling\holdout" -Force
   if (Test-Path "$backup\inputs") { Copy-Item "$backup\inputs" "$data\inputs" -Recurse }
   else { Copy-Item "$aside\inputs" "$data\inputs" -Recurse }   # a backup made before v4.7.1
   if ($restoreBets -and (Test-Path "$backup\bets\bets.sqlite3")) {
       Remove-Item "$data\bets\bets.sqlite3*"   # a copy is in $aside
       New-Item -ItemType Directory -Force "$data\bets" | Out-Null
       Copy-Item "$backup\bets\bets.sqlite3" "$data\bets"
   }
   if ($restoreMatchups -and (Test-Path "$backup\matchups\matchups.sqlite3")) {
       Remove-Item "$data\matchups\matchups.sqlite3*"   # a copy is in $aside
       New-Item -ItemType Directory -Force "$data\matchups" | Out-Null
       Copy-Item "$backup\matchups\matchups.sqlite3" "$data\matchups"
   }
   if ($restoreMarket -and (Test-Path "$backup\market\market.sqlite3")) {
       Remove-Item "$data\market\market.sqlite3*"   # a copy is in $aside
       New-Item -ItemType Directory -Force "$data\market" | Out-Null
       Copy-Item "$backup\market\market.sqlite3" "$data\market"
   }
   if ($restoreSeason -and (Test-Path "$backup\season\season.sqlite3")) {
       Remove-Item "$data\season\season.sqlite3*"   # a copy is in $aside
       New-Item -ItemType Directory -Force "$data\season" | Out-Null
       Copy-Item "$backup\season\season.sqlite3" "$data\season"
   }
   ```

   Model files trained after the backup stay in `data/models/v32/artifacts` but are not in the restored `registry.json`, so they are neither listed nor used. Leave them. Without `data/inputs` no operation runs, because no input source is chosen; that is why an older backup takes the current inputs back.
5. **Check every file against the receipt**, before anything opens the journal:

   ```powershell
   $receipt = Get-Content "$backup\receipt.json" -Raw | ConvertFrom-Json
   foreach ($file in $receipt.sha256.PSObject.Properties) {
       if ($file.Name -like 'bets/*' -and -not $restoreBets) { continue }   # you kept the present one
       if ($file.Name -like 'matchups/*' -and -not $restoreMatchups) { continue }
       if ($file.Name -like 'market/*' -and -not $restoreMarket) { continue }
       if ($file.Name -like 'season/*' -and -not $restoreSeason) { continue }
       $restored = if ($file.Name -like 'forecast_ledger.sqlite3/*') { "$data\exports\current\forecast_ledger.sqlite3" }
                   else { Join-Path $data $file.Name }
       $hash = if (Test-Path -LiteralPath $restored) { (Get-FileHash -LiteralPath $restored -Algorithm SHA256).Hash.ToLower() } else { 'missing' }
       '{0}  {1}' -f $(if ($hash -eq $file.Value) { 'OK  ' } else { 'DIFF' }), $file.Name
   }
   ```

   Every line must start with `OK`. The journal's checksum changes once an operation writes to it, so check first.
6. **Open and run.** Start the app. Data status → **Journal** shows the restored counts. A schema version below 5, from a backup made by older code, is shown in red until the next operation that writes the journal upgrades it; that operation also saves a `pre_*` copy in `data/backups`. Then run Daily Update.

Keep the `before_restore_*` folder until you are sure the restore is what you wanted.

### Which backups to keep

A new backup holds every forecast, coupon and input that an older one holds, because the files are append-only. So a few are enough:

- **keep the newest five** `journal_and_models_*` folders;
- **keep the newest one of each older week**;
- **keep every file `*_pre_*`**. Only they lead back to older code;
- **keep a copy of the newest folder on another drive.** A backup on the same drive does not help when the drive fails. [The second copy](#the-second-copy) does it for you; without it copy the folder by hand once a month and after each training.

The rest you may delete by hand, in the Windows Explorer. Delete a whole folder and nothing inside one. **The program never deletes a backup by itself.** When something has just gone wrong, delete nothing until the restore worked.

### The second copy

**Settings → A second copy of the backup:** type a folder on another drive, for example `E:\NBA backup`. It must exist. Empty means no copy.

- Daily Update copies the newest `journal_and_models_*` folder there, at most once every 7 days, reads every file of the copy again and compares it with the checksums in `receipt.json`. Its summary says so.
- **It makes no backup itself.** Run **9 Backup Database** once a week as before; when there is nothing newer to copy, the summary says that. A copy that is gone from the drive is made again.
- **When the drive is missing** the summary says it and the update goes on. The next Daily Update tries again.
- **A copy that differs** from the backup ends the update with `Review`. The incomplete copy stays there with `.part` in its name; you may delete it. A backup that is damaged itself is not copied and also gives `Review`; make a new one.
- **It never deletes or overwrites anything**, there or here. The rule above says which copies you may delete by hand.

To restore from the other drive, copy the folder back to `data/backups` and follow [Restoring safely](#restoring-safely).

### My bets only

To take only the bets file back, stop the app and run this in the project folder. Coupons and payments entered after the backup are lost; type them again.

```powershell
$data = (Resolve-Path .\data).Path
$backup = "$data\backups\journal_and_models_<UTC time>"   # the newest backup that has a bets folder
$aside = "$data\backups\bets_before_restore_" + (Get-Date -Format 'yyyyMMddTHHmmss')
New-Item -ItemType Directory $aside | Out-Null
New-Item -ItemType Directory -Force "$data\bets" | Out-Null
if (Test-Path "$data\bets\bets.sqlite3") { Move-Item "$data\bets\bets.sqlite3*" $aside }   # with a leftover bets.sqlite3-journal
Copy-Item "$backup\bets\bets.sqlite3" "$data\bets"
$receipt = Get-Content "$backup\receipt.json" -Raw | ConvertFrom-Json
(Get-FileHash "$data\bets\bets.sqlite3" -Algorithm SHA256).Hash.ToLower() -eq $receipt.sha256.'bets/bets.sqlite3'   # must print True
```

### Going back from v5.12.1 to v5.12.0

`git switch --detach 767aaa5`, and start the app again. Every file opens as before. Only the two links for checking by hand are not known there: they stay in `data/inputs/settings.json` until settings are saved in v5.12.0, and are the proposed ones again afterwards.

### Going back from v5.12.0 to v5.11.1

Nothing has to be restored. **First remove the Windows task**, if you made one: `Unregister-ScheduledTask -TaskName 'NBA Daily Update'`. v5.11.1 does not have the file that it starts. Then close the app, run `git switch --detach` with the merge commit of v5.11.1 (`a223f15`), and start the app again. Every file keeps its format. While v5.11.1 runs:

- the injury reports that you took over stay in `market.sqlite3` and are not shown. The statuses that came from them are ordinary statuses;
- the switch of Daily Update by itself and the folder of the second copy are not read;
- a status that you change there counts as yours when you return.

To return: close the app, `git switch main`, and create the task again if you want it.

### Going back from v5.11.1 to v5.11.0

Nothing has to be restored. Close the app, run `git switch --detach` with the merge commit of v5.11.0 (`140645e`), and start the app again. Every file keeps its format. While v5.11.0 runs:

- **one switch on My bets counts for every line again.** Set it to *12% tax* before you look at lines of a bookmaker with tax;
- your answer *No tax* for a bookmaker is not read, and your answer *12% tax* is, as before, used only to compare two bookmakers;
- a coupon saved in v5.11.1 with a tax of its own is read with the tax of the switch. This touches only its comparison with luck and the end of the season, never its money.

To return: close the app, `git switch main`.

### Going back from v5.11.0 to v5.10.1

Nothing has to be restored. Close the app, run `git switch --detach` with the commit of v5.10.1 (`190d22d`), and start the app again. Every file keeps its format, and what v5.11.0 added waits untouched. While v5.10.1 runs:

- **Season in View** shows the share of games won alone, for every date. It was saved beside the new one;
- **your views** are not shown;
- **a coupon of a promotion** is shown as an ordinary one that stays open, because its games have a name that v5.10.1 does not know. It enters no rate and no comparison. Its stake counts as open. A freebet stands there with a stake of 0.01 PLN. Do not correct such a coupon there, and do not confirm a balance while one is open: both would store the wrong amount. They are right again in v5.11.0;
- the first ensemble of a new installation stays Active. There and everywhere else the registry reads the same.

To return: close the app, `git switch main`.

### Going back from v5.10.0 to v5.9.1

Nothing has to be restored. Close the app, run `git switch --detach` with the commit of v5.9.1 (`a679594`), and start the app again. v5.10.0 stores nothing in a new form. Its new export `data/exports/current/schedule_changes.csv` stays and v5.9.1 ignores it. One rare case: if the number of missed games of a saved player could not be read, v5.9.1 stops Inputs for that game, so set the player again before you go back.

To return: close the app, `git switch main`.

### Going back from v5.9.0 to v5.8.0

Nothing has to be restored. Close the app, run `git switch --detach` with the commit of v5.8.0 (`55945c4`), and start the app again. The journal, the models and every file keep their format. While v5.8.0 runs:

- your saved lines and odds are there and count as before. It does not show where they came from;
- nothing is fetched before the games, and the stored fetches wait untouched in `data/market/market.sqlite3`. Its **9 Backup Database** copies them, because it copies the whole file;
- if *STS* stands in *Closing lines by themselves*, choose another bookmaker or *None* first: there the refusal stops the whole step;
- the gap to Pinnacle does not count on My bets, and a Pinnacle line that you type there counts as any other second bookmaker's.

To return: close the app, `git switch main`.

### Going back from v5.8.0 to v5.7.1

Nothing has to be restored. Close the app, run `git switch --detach` with the commit of v5.7.1 (`8844c7a`), and start the app again. The journal, the models and every file keep their format. v5.7.1 does not read `data/season`, leaves it as it is and does not copy it in **9 Backup Database**, so copy that folder yourself first. While it runs:

- no season simulation is saved, and those dates stay empty in the chart later;
- a bet on a player shows as *Full game: Over 0.5* and stays open. Do not settle it by hand there. v5.8.0 shows and settles it again;
- the two coupons of an arbitrage pair count as two ordinary coupons of your own.

To return: close the app, `git switch main`, and run Daily Update.

### Going back from v5.7.1 to v5.7.0

Nothing has to be restored. First switch *Fetch closing lines in Daily Update* off in Settings: v5.7.0 would take prices up to the real start of a game, which is another definition. Then close the app, run `git switch --detach` with the commit of v5.7.0 (`cbf83d9`), and start the app again. Type the closing lines by hand meanwhile.

### Going back from v5.7.0 to v5.6.0

Nothing has to be restored. Close the app, run `git switch --detach` with the commit of v5.6.0 (`6cbdaf9`), and start the app again. The journal, the models and every file keep their format. v5.6.0 does not read `data/market`, leaves it as it is and does not copy it in **9 Backup Database**, so copy that folder yourself first. While it runs:

- your odds, market lines, marks and roster changes have no effect, so a player who is out for the season has to be marked Out in every game;
- no closing line is fetched. Those already stored stay and count there too, but without the start date: the 80% rule then looks at all old A and B lines;
- a coupon on the winner shows as *Full game: Over 0.5* and stays open. Do not settle it by hand there. v5.7.0 shows and settles it again;
- a return after a long absence caps every Q1 line at PASS again, for new lines.

To return: close the app, `git switch main`, and run Daily Update.

### Going back from v5.6.0 to v5.5.0

Nothing has to be restored. Close the app, run `git switch --detach` with the release commit of v5.5.0 (`c594c2f`), and start the app again. The journal, the models, `data/inputs` and `data/bets` keep their format. Versions up to v5.5.0 do not read `data/matchups`, leave it as it is and do not copy it in **9 Backup Database**. While such a version runs, no player forecast is saved, and those games stay without one. To return to v5.6.0: close the app, `git switch main`, and run Daily Update; the page goes on with the same file.

### Going back from v5.5.0 to v5.4.0

Nothing has to be restored. Close the app, run `git switch --detach` with the release commit of v5.4.0 (`c2c5f97`), and start the app again. The journal, the models and `data/bets` keep their format, and v5.4.0 ignores the new columns and `promised_results.csv`. To return: close the app, `git switch main`, and run Daily Update.

What v5.4.0 does differently, so do not use it on such a day:

- **After an activation or a rollback** it can price a new line from a forecast of the other ensemble. Run Daily Update before you enter lines.
- **A score corrected after a training** stops 16 Fit Q1 Model. Do not run 12, 16 or 8 with it.
- **Closing line value** is read after every import with the 95% interval, and My bets uses the narrower interval. Do not act on an edge that only v5.4.0 shows.

### Going back from v5.4.0 to a version without My bets

Nothing has to be restored. Close the app, run `git switch --detach` with the release commit of v5.3.0 (`8f449e7`), and start the app again. Versions 4.9.1 and 5.0.0 to 5.3.0 do not read `data/bets`, leave it as it is and do not copy it in **9 Backup Database**. Before you go back, copy the folder `data/bets` yourself. After you return to v5.4.0, the page goes on with the same file, and coupons for the days in between can be added with *Add a coupon*.

### Going back to older code

Once the ensemble Candidate has journal rows, code before v4.9.0 would read them as ordinary ensemble forecasts, and its registry code would take the newest registered ensemble, the Candidate, as the live one. **Going back to a version before v4.9.0 is then unsafe.** Make a backup with **9 Backup Database** before the first **12 Train Ensemble Candidate** under v4.9.0. If you must go back, restore that backup (above) together with the older code; everything recorded after it is lost.

### Going back from v5.3.0 to v5.2.1

Nothing has to be restored. Tested on a copy: v5.2.1 runs Daily Update and opens every page on a journal and saved inputs with player statuses, and v5.3.0 goes on after it. Close the app, run `git switch --detach` with the merge commit of v5.2.1 (`fb78bac`), and start the app again. While v5.2.1 runs:

- Inputs shows the flag 0, 1 or 2+ but not the statuses. Saving a game there drops its *Uncertain* marks and its long absences; the flag stays.
- No line is priced over the possible lineups. Lines priced that way before keep their grade, and Evaluation counts them under *Robust bias v1*.
- No status and no appearance is recorded. The rows already stored stay in the journal, and v5.3.0 adds the missing appearances when you return to it.

### Going back from v5.2.1

v5.2.1 changes neither the journal format nor the inputs, so nothing has to be restored. Tested on a copy: v4.9.1 runs on data that v5.2.1 wrote, and v5.2.1 goes on after it. The rule for an ensemble trained under v5.1.0 or later still holds, see the next section.

One difference: while a known game is missing from the provider's list, an older version stops every Daily Update with *Previously observed game … is absent from a refreshed window*. It runs again when the provider lists the game, or after you return to v5.2.1.

### Going back to v5.0.0

v5.1.0 changes neither the journal nor the inputs. Until you train an ensemble under v5.1.0, v5.0.0 runs on the same data and nothing has to be restored.

An ensemble trained under v5.1.0, with five or with four members, has a newer file format that v5.0.0 and older versions cannot read:

| The ensemble trained under v5.1.0 is | What v5.0.0 does | What to do |
|---|---|---|
| the **Candidate** | Forecasts and prices go on, but the Candidate is not journaled and **Daily Update does not say so**; the gate still reads *Counting*. Models shows the Candidate as *Unavailable*. **16 Fit Q1 Model** fails with *Unsupported v4 ensemble artifact metadata* | Return to v5.1.0 or later soon, and run 16 only there. The count continues from where it stopped; the days in between are lost |
| the **Active** ensemble | *The registered ensemble artifact could not be verified*: the Champion fallback and no prices for total lines | **8 Change Active Model** with `ROLLBACK SHADOW`, best before you change the code. It also works in v5.0.0 |

1. Stop the app (Ctrl+C), wait until no operation runs, and make a backup with **9 Backup Database**.
2. In PowerShell in the project folder:

   ```powershell
   git status --short          # must print nothing
   git switch --detach 3140444
   ```

3. Start the app and run Daily Update. To return to v5.1.0: stop the app, then `git switch main`.

### Going back to v4.9.1

If you trained an ensemble under v5.1.0, the table above applies to v4.9.1 too. v5.0.0 changed neither the journal, the models, the inputs nor any export, so otherwise v4.9.1 runs on the same data and nothing has to be restored. It keeps the app as its input source and refreshes the workbooks again.

1. Stop the app (Ctrl+C) and wait until no operation runs.
2. Make a backup with **9 Backup Database**, as before every change of version.
3. In PowerShell in the project folder, take the code of v4.9.1. Your branches, `data` and `outputs` stay as they are:

   ```powershell
   git status --short          # must print nothing
   git switch --detach d001f4a
   ```

4. Start the app as before and run Daily Update. If you moved your workbooks to `outputs\archive`, move them back to `outputs` first; otherwise v4.9.1 has nothing to refresh. The first refresh brings them up to date.
5. To return to v5: stop the app, then `git switch main`.

A `data/app/launcher.json` or `data/app/interrupted` left by v5 is ignored by v4.9.1.

### Old workbooks in outputs

Nothing updates the files in `outputs` any more: `NBA_Win_Estimator_V41_DAILY.xlsx`, `NBA_Q1_Estimator_DAILY.xlsx`, older `NBA_Win_Estimator_*` workbooks and the copies in `outputs/backups`. They show the state of the last refresh by version 4, and what you type there is not read. `launcher_workbooks.json` in the project folder has no effect either.

The app never moves or deletes them. When you no longer need them at hand, move them yourself, with Excel closed:

```powershell
New-Item -ItemType Directory -Force outputs\archive | Out-Null
Move-Item outputs\*.xlsx outputs\archive
```

Keep them until you are sure you will not go back. Lines, flags and settings that you typed in a workbook but never imported exist only there.

### Never delete

- `data/exports/current/forecast_ledger.sqlite3`, and a `forecast_ledger.sqlite3-journal` beside it;
- `data/models/v32/` (`registry.json` and `artifacts/`): a missing artifact makes its model `Unavailable`;
- `data/exports/modeling/holdout/model_parameters.json`: the frozen v3 Champion;
- `data/cache/balldontlie-nba-v1/`: the verified API snapshots; rebuilding them takes a Full Data Refresh;
- `data/v40/` and `data/q1/`: the box-score and player-box snapshots recorded in the models;
- `data/inputs/`: what you entered;
- `data/bets/`: your coupons, payments and confirmed balances. They exist nowhere else;
- `data/matchups/matchups.sqlite3`: your player lines and the player forecasts as they were before each game. They cannot be made again;
- `data/market/market.sqlite3`: your odds, market lines, marks, roster changes and the start date of the closing-line counts. They exist nowhere else;
- the newest backups and every `*_pre_*` journal copy in `data/backups/`. Older ones may go by the [rule for backups](#which-backups-to-keep).

## 8. Reference

### Operations

Durations are from the operation log on the maintainer's PC in December 2026. Up to v4.9.1 the workbook refresh came on top, about 4 to 5 minutes for a Daily Update; since v5.0.0 the operation ends here.

| # | Operation | Code | What it does | API | Typical duration | Start | When |
|---:|---|---|---|---|---|---|---|
| 1 | Daily Update | `daily` | Fetches results and the schedule, settles, replays Elo, issues forecasts, imports saved lines, flags, player statuses, closing lines and scores, and records which listed players appeared. When switched on, it then fetches closing lines from OddsPapi. Last it simulates the rest of the season, once per NBA date | About 1 request, and about 1 counted request to OddsPapi | 10–25 s, and about 3–6 s for the first complete run of a date, up to 15 s once the handicaps are enough | One click, today or tomorrow | Every day |
| 2 | Import Manual Results | `manual` | Records the scores saved on Results | None | Not logged | One click | A game without a result |
| 3 | Force API Refresh | `force` | Downloads a date range again and validates it | 1 request per page, 15 s apart | Depends on the range | Step: start and end date | Wrong or missing results |
| 4 | Full Data Refresh | `full` | Downloads every supported season again | Many | Shown before you confirm: requests ÷ 4 minutes | Type FULL | Damaged cache only |
| 5 | Rebuild Team Ratings | `rebuild` | Replays accepted results into Elo. Also undoes a write cut off by a crash | None | About 10 s (restore test) | One click | Offline, after corrections or a crash |
| 6 | Train New Model | `train` | Trains a v3.2 Ridge candidate | None | Not logged | Step: optional reason | Training threshold reached |
| 7 | Evaluate Models | `evaluate` | Offline comparison of rating variants and refit policies under `data/exports/v32` | None | Not logged | One click | Review due |
| 8 | Change Active Model | `model` | Activates a Ridge candidate that passes the promotion gate, or an ensemble Candidate whose gate passed; `ROLLBACK`; `ROLLBACK SHADOW`; `ROLLBACK SHADOW WITHOUT Q1` | None | Not logged | Model, reason, CONFIRM | Gate passes |
| 9 | Backup Database | `backup` | Verified copy of the journal, models, inputs, My bets, Matchups, the market file and Season in View, with checksums | None | Under 1 s | One click | Weekly and before changes |
| 10 | Resolve Result Conflict | `resolve` | Records which source's score to keep, full game or Q1 | None | Not logged | Conflict, source, reason | Open conflict |
| 11 | Check API Key | `key` | Says whether the key is set; no request | None | Instant | One click | Key problems, new season |
| 12 | Train Ensemble Candidate | `train-ensemble` | Trains an ensemble and registers it as the Candidate (never Active), then evaluates | None | About 6 min | Step: recipe, optional reason, a tick when games are left out or a Candidate is replaced | Ensemble threshold reached; back up first; one verdict per season |
| 13 | Evaluate Ensemble Models | `evaluate-ensemble` | Refreshes the ensemble comparison | None | Not logged | One click | Monthly, after 12 |
| 14 | Import Market Lines | `market` | Records total lines and closing lines | None | 1–2 s | One click (part of Import now) | After entering lines |
| 15 | Import Q1 Inputs | `q1` | Records flags, player statuses and Q1 lines, re-issues B0 + offsets and the Challenger | None | 1–2 s | One click (part of Import now) | After entering flags |
| 16 | Fit Q1 Model | `fit-q1` | Fits B0 offsets and residuals on the Active ensemble and, while the Candidate is Eligible, also on the Candidate; registers the B0 models | Player boxes unless *Offline* | 13–16 s per base | Step: reason, *Offline*, a tick when results were corrected | Eligible Candidate, rollback or new Champion |
| 17 | Train Q1 Challenger | `train-q1` | Trains a Q1 Ridge Challenger | Player boxes unless *Offline* | About 17 s | Step: reason, *Offline* | Once; offseason |
| 18 | Evaluate Q1 Models | `evaluate-q1` | Rewrites the Q1 exports, comparison and gate | None | About 1 s | One click | Monthly |
| – | Check Closing Line Source | `odds-check` | Asks OddsPapi whether it has the finished games, tipoff times, markets and bookmakers the program needs; asks once for each bookmaker whether the plan allows it; writes nothing to the journal | About 7 counted requests to OddsPapi | Under a minute | One click | Before the automatic step is switched on, when it keeps failing, and when your plan changes |
| 19 | Change Active Q1 Model | `model-q1` | Activates a Challenger that passes the gate; `ROLLBACK` | None | Not logged | Model, reason, CONFIRM | Q1 gate passes |

"Not logged" means no run of it was in the log; the offline operations take seconds to minutes. Operations 3, 8, 10 and 19 refuse to start from `update_forecasts.cmd`; Full Data Refresh asks for FULL in the console.

### Key files and folders

| Path | Content |
|---|---|
| `data/exports/current/forecast_ledger.sqlite3` | The journal: forecasts, results, lines, Q1, closing lines, player statuses. Append-only, schema 5. The tables `player_statuses` and `player_appearances` are added when the first row is stored |
| `data/exports/current/*.csv`, `*.json` | Exports the app reads, including `control_status.csv`, `q1_control_status.csv`, `operations_log.json` (last 50 operations), `learning_status.json`, `model_registry.csv`, `promotion_gate.csv`, `q1_model_registry.csv`, `q1_promotion.csv`. `elo_games.csv` and `learning_calibration.csv` were read only by the workbooks; they are still written |
| `data/exports/current/launcher.lock`, `update.lock` | Operation locks. The files stay between runs; a lock is held only while its process runs |
| `data/exports/modeling/holdout/model_parameters.json` | The frozen v3 Champion |
| `data/models/v32/` | `registry.json` (models and decisions) and `artifacts/` (`v32-ridge-*`, `v40-ensemble-*`, `q1-b0-*`, `q1-ridge-*`) |
| `data/cache/balldontlie-nba-v1/` | Verified API snapshots |
| `data/v40/`, `data/q1/` | Team box-score and player-box snapshots |
| `data/inputs/` | App input source, settings, lines, flags and player statuses per date, manual scores |
| `data/bets/bets.sqlite3` | My bets: coupons, results set by hand, payments, confirmed balances, second lines, stored proposals and readings, and the page's own settings; from v5.11.0 your views. Append-only: a correction is a new revision. Written only by the app's pages My bets, My view, Evaluation (the names of a reading) and Settings, never by an operation. Private; made with the first thing you save |
| `data/matchups/matchups.sqlite3` | Matchups: player forecasts before each game, what the players did, your player lines and the numbers of Evaluation → Players. Append-only: a correction is a new revision. It grows by about 30 KB for each saved version of a game, so to some tens of MB in a season. Written by Daily Update, by Import Q1 Inputs and by the page |
| `data/matchups/model/` | The player model of the season, `player-model-<season>-*.npz`, and its unfinished steps while it is being built. It can be built again from the box scores |
| `data/market/market.sqlite3` | Everything optional from Inputs: your odds, winner odds, handicaps, market lines, marks and roster changes, closing prices of the winner and the handicap, what the automatic step did, and its start date; from v5.9.0 also every line the bookmakers showed at your fetches before the games, in the table `quotes`; from v5.12.0 the injury reports that you took over, in the table `reports`: time, statuses and reasons. Append-only: a correction is a new revision. Written by the app and by Daily Update. It never holds the key. Private |
| `data/season/season.sqlite3` | Season in View: the simulation of each NBA date, the real end of a season, and the parts of the M5b forecasts for *Why this forecast*; from v5.11.0 each date a second time with the strength of the market, or why not. Append-only. About 10 to 25 KB per date, twice that with the market. Written by Daily Update only. A date that was never saved is not made up later |
| `outputs/week_<first>_to_<last>.md` | A week in review you saved. It holds your own coupons, so keep it private. A second file of the same week gets a number |
| `data/exports/current/winner_evaluation.csv`, `winner_games.csv`, `rare_evaluation.csv`, `rare_cases.csv`, `season_players.csv`, `games_ahead.csv` | The winner test, the rare situations, the players of the season by team and the next dates with games. From v5.7.0 |
| `data/app/runs/` | One folder per app run (`run.json`, `output.log`); `active.json` while a run is going |
| `data/app/auto_daily.json`, `auto_daily.lock`, `evening.lock` | When Daily Update last ran by itself and how it ended, and two locks: for that run, and for fetching the lines in one window at a time |
| `auto_daily.pyw` | What the Windows task starts, see [Daily Update by itself](#daily-update-by-itself) |
| `data/app/launcher.json`, `data/app/interrupted/` | What the launcher runs now, and the records of runs that were cut off |
| `data/backups/` | Backups (section 7) |
| `outputs/` | Your workbooks from version 4, no longer updated; see [Old workbooks in outputs](#old-workbooks-in-outputs) |
| `src/nba_win_estimator/season_bias.json` | The committed season bias prior |
| `src/nba_win_estimator/team_strength_m5b.json` | The committed parameters of M5b, fitted on 2018–19 to 2025–26, with a pinned checksum |
| `src/nba_win_estimator/team_strength_m5b_games.json` | Checksums of the finished games M5b was fitted on, for the check before training; no scores |
| `src/nba_win_estimator/total_shrink.json` | The committed T2 weight w = 0.03 for 2026–27, its fitting rule and provenance |
| `src/nba_win_estimator/drift_reference.json` | The committed log-loss reference of the drift warnings |
| `src/nba_win_estimator/line_value.json` | The committed value of one point of line for My bets (0.022, 0.048, 0.067), with its rule and provenance |
| `data/exports/current/ensemble_gate.csv` | The ensemble gate: Active, Candidate, progress and, after the verdict, its evidence. The frozen verdicts are in `registry.json` (`ensemble_gate_verdicts`), the activations and rollbacks in `ensemble_decisions` |
| `data/exports/current/market_t2.csv`, `market_t2_evaluation.csv`, `market_ladder_t2.csv`, `drift_warnings.csv` | The T2 price of every stored line, its evaluation against the stored price and 0.5, the T2 ladder, the drift warnings. Every older export keeps its columns |
| `data/exports/current/q1_player_list.csv`, `q1_cases.csv`, `q1_player_statuses.csv`, `q1_player_evaluation.csv` | The eight players and long absences of each team, the possible lineups of each game, the status that counts for each player and game, and how often uncertain players played. `q1_core_players.csv` keeps the core five as before |
| `%TEMP%\nba-win-estimator-balldontlie-free-v1` | The shared request timer for the 15-second spacing |

### Settings and defaults

A blank field uses the default. The Settings page checks every value with the same rules.

| Block | Setting | Default | Allowed |
|---|---|---|---|
| Training | Training start season, end season | Earliest, latest | Season end years 2019–2027, start ≤ end |
| Training | Training window | Expanding | Expanding, Rolling |
| Training | Rolling seasons | 4 | 1–9; an ensemble fit needs 2–8 |
| Training | Elo variant, model family | E0, Ridge | Only these |
| Training | Review after settled games | 100 | 1–10000 |
| Training | Train after settled games | 400 | 1–10000, not below review |
| Training | Auto train | Off | On, Off |
| Total-line pricing | Default odds | 1.85 | 1.01–10 |
| Total-line pricing | Model signal A minimum EV, B minimum EV | 0.05, 0.02 | 0 ≤ B ≤ A < 1 |
| Total-line pricing | Model signal A maximum model range | 15 points | 0–60 |
| Total-line pricing | Minimum games for the current bias | 30 | 10–1000 |
| Total-line pricing | Credible level | 0.90 | 0.50–0.99 |
| Q1 | Default odds | 1.85 | 1.01–10 |
| Q1 | Q1 model signal A minimum EV, B minimum EV | 0.05, 0.02 | 0 ≤ B ≤ A < 1 |
| Q1 | Price only confirmed flags | On | On, Off |
| Q1 | Minimum games for the current bias, credible level | 30, 0.90 | 10–1000, 0.50–0.99 |
| Q1 | Q1 promotion minimum games (N) | 300 | 100–5000 |
| Q1 | Q1 non-inferiority margin (M) | 0.05 points | 0.01–0.50 |
| Links | NBA injury report link | `https://www.nba.com/players/injury-report` | An `https://` address |
| Links | Checking by hand, link 1 | `https://www.espn.com/nba/team/injuries/_/name/{team}` | An `https://` address, or empty for no link. `{team}` becomes the short name that ESPN gives the team |
| Links | Checking by hand, link 2 | `https://www.sofascore.com/` | The same |
| Closing lines by themselves | Fetch closing lines in Daily Update | Off | On only after the check has passed. Kept in the market file |
| Closing lines by themselves | Your own bookmaker | None | None, and those of STS, Superbet and Fortuna that the last check found. A description only |
| Lines before the games | My lines come from | Typed by hand | Typed by hand, and Fortuna or Superbet when the plan allows them. Kept in the market file |
| Lines before the games | Further bookmaker | None | The other one of the two |
| Lines before the games | Where I bet when I type a line by hand | Betclic | Any name |
| Lines before the games | Tax on your stake, one answer for each bookmaker you use | No answer, and then 12% counts; Betclic: no tax | 12% tax, No tax. Used for every line on My bets, and as the start on Promotions and Arbitrage |
| Daily Update by itself | Let the Windows task run Daily Update | Off | On, Off. Kept in the market file |
| Daily Update by itself | Time in Poland | 10:30 | HH:MM. The Windows task has its own copy |
| A second copy of the backup | Folder on another drive | Empty: no copy | A folder that exists and is not inside the project. Kept in the market file |
| My bets | Weekly limit | 5% of the capital | 1–10%. Kept in the bets file, not in `settings.json`, because older versions would drop it there |

New line revisions store the odds and thresholds in force when they are imported; earlier revisions keep theirs.

### Fixed thresholds

| Threshold | Value |
|---|---|
| Full-game promotion gate | 100 common games; log loss −0.001 and ≤ Elo; Brier +0.001; ECE +0.02; MAE +0.5 points |
| Ensemble gate | 300 common games, at least 20 NBA dates; upper 95% bounds ≤ +0.010 log loss and ≤ +0.30 points total MAE; log loss ≤ Elo; 2,000 resamples by NBA date, seed 2027; dropped after 72 h without a result |
| Q1 gate calendar blocks | 8 blocks of 14 days |
| *Preliminary* mark | Fewer than 30 settled games or lines |
| Calibration bins and ECE | From 100 |
| CLV reading | At 100, 200, 300… lines with a closing line; the wider of two 99% intervals, by NBA dates and by 14-day blocks; at least 20 dates and 3 blocks |
| Current bias window | Last 30 NBA dates |
| Closing line entry | From tipoff to 7 days after |
| Rolling windows | Last 30, 100 and 300 |
| API request spacing | At least 15 s; up to 3 attempts; Retry-After up to 120 s |
| Update lock wait | 20 minutes |
| T2 weight w | 0.03 for 2026–27 (`total_shrink.json`); refit once a year by hand |
| Drift warning, log loss | Last 100 games of the Active version issued while Active; above ≈ 0.721 (z = 2.576); an information note above 0.693 |
| Promised and real | No conclusion below 100 lines with a win or a loss per market |
| My bets, stake | A quarter of Kelly, at most 2% of the capital per coupon, whole PLN; odds above 1.95 count as 1.95 |
| My bets, coupon typed by hand | Its chance starts at 0.5 × usual odds / odds before tax, at most 0.5; the usual odds are those of your stored line, or the default odds in Settings |
| My bets, tax | 12% of the stake at every bookmaker for which Settings has no other answer; the switch on the page only for a line without a known bookmaker; a double only of two lines of one bookmaker |
| My bets, cost of a bet | 0.5 × usual odds / odds before tax in both directions, at most 95%; only for the sentence about the cost and for *Cost and luck* |
| My bets, readings | At 100, 200, 300… lines with a closing line (80% coverage), with the interval of the CLV reading; and at 100, 200, 300… pairs, with a two-sided 99% interval of 2,000 resamples of whole games, seed 2027 |
| My bets, second bookmaker | Both lines within 10 minutes; a second look from a gap of 3 points, 1.5 in Q1 |
| Start as Out after missed games | From 2 games in a row; 1 is only a mark |
| PASS after a long absence | At least 24 minutes per game over the last 10 appearances before an absence of 10 games or more; otherwise a note |
| Lines before the games | On a click only; one request per bookmaker, and one for the list of games of a date; a second click within 3 minutes uses the stored answer; 50 requests a month in reserve |
| My bets, Pinnacle | Chances compared at the same line; two thirds of *t* for a side, all of *t* and at least one half against it; *t* starts at 0.5 and can only fall; both lines within 10 minutes; a second look from a gap of 3 points, 1.5 in Q1; no bet without your odds; prices older than 10 minutes ask for a new fetch |
| Line radar | From 1.5 points between your line and the market line, at most 10 minutes apart; both checked from 3 points |
| Odds pair to look at again | Implied chances that add up to less than 1.00 or more than 1.15 |
| Winner test | Rows EV > 0 and EV ≥ 10%; Clean and Check apart; no conclusion below 300 games each |
| Rare situations | R1 and R2 from 1.5 points, R3 odds ≥ 5.00 with our fair odds ≤ 3.50; read at 50, 100, 150… cases with a closing value, 99.67% interval, at least 20 dates and 3 blocks |
| Closing lines from the source | Games of the last 7 days, at most 20 per run and 3 days per game; 50 requests a month in reserve; the last price before the planned start, or before the real one if earlier, not older than 60 minutes at that moment |
| Matchups, player forecasts | From 20 expected minutes and 10 games; the model is built in at most 40 s per Daily Update; no conclusion on Evaluation below 500 player-games; first reading of the player lines at 100 pairs |
| Season in View | 10,000 simulations once per NBA date, 4,000 for the games of tonight; at most 20 s per Daily Update; the share of games won with 8 games of a .500 team added |
| Team trends | Shares and averages from 10 games with a line; the last 10 games |
| Blowout from the handicap | Used whenever a handicap is typed; constants in `handicap_blowout.py`, fitted on 2023–24 to 2025–26; refit after a season by a new dated section of the protocol |
| Arbitrage | Profit after rounding, step 1 PLN; a warning when the two odds were typed more than 10 minutes apart. The list of pairs holds only prices at most 10 minutes apart, never Pinnacle |
| Drift warning, total bias | At least 30 games in the last 30 NBA dates; \|b\| > 2.576 √(v0 + SE²) |

### The public Demo

`public_demo/` holds what a web host needs to show the Demo to strangers. Nothing is published, and the app on your computer does not use the folder.

- `streamlit_app.py` writes the invented data to a temporary folder when the server starts and shows the normal app on it. It ignores every private data directory and needs no key. On the Demo each save, download and operation is refused.
- `requirements.txt` lists the same packages as `pyproject.toml`. A test fails when they differ.

Try it on your computer first: `.venv\Scripts\python -m streamlit run public_demo/streamlit_app.py --server.address 127.0.0.1 --server.port 8601`. To publish it on Streamlit Community Cloud, sign in there with GitHub, choose this repository, the branch `main` and the file `public_demo/streamlit_app.py`, set Python 3.13 in the advanced settings, and enter no secrets. Every push to `main` then updates the page. Deleting the app there takes it offline.

## 9. What the notes in the app mean

- **Price (T2 shrink to line).** The displayed price of a total line: P(over), P(under) and fair odds from the forecast moved only w = 0.03 of the way from the line towards the ensemble total. It shows no measurable edge and has no side, label or EV. It assumes the entered line is the main line. *Refit due* means the line belongs to a later season than w was fitted for; w is still used. Q1 lines have no T2 price. [Recalibration protocol](RECALIBRATION_PROTOCOL.md)
- **Model signal (unproven).** A, B or PASS is the stored price's (robust bias v1) reading of a line, not a betting signal. A needs an EV robust of at least 5% and, for totals, a model range of at most 15 points; B at least 2%. For a Q1 line with an uncertain player the lowest EV robust of the possible lineups counts. In a research benchmark the bookmaker line was more accurate than every model, and the 2025–26 A and B total lines won 48.3% at an assumed 1.91, a return of −7.7%. The stored price stays fixed because the closing-line-value test measures it. [Market benchmark protocol](MARKET_BENCHMARK_PROTOCOL.md)
- **Lineup note** (Today → Game detail): the stored Q1 flags say one team is missing two or more core players and the other none. The full-game forecast does not know lineups; in 2022–25 such a depleted home team was overrated by about 4.3 points of margin. Information only.
- **Cautious EV** in the short tables is the same number as **EV robust** in the full ones: the lower EV of the chosen side at the two ends of the bias interval. A line has to be good at both ends to reach A or B. [Line pricing under an uncertain bias](METHODOLOGY.md#line-pricing-under-an-uncertain-bias)
- **EV, older method** marks a line from before v4.4.0. It has no cautious EV, so its stored plain EV is shown. The two are not comparable.
- **Possible lineups** (Inputs, Today → Game detail): an uncertain core player plays or does not. The stored forecast is the case where he plays, a convention and not a measured rate. The grade uses the worst case. [Player statuses in Q1 prices](METHODOLOGY.md#player-statuses-in-q1-prices)
- **Withdrawn** (Today → Game detail): a flag 0, 1 or 2+ was typed over the statuses of the team. They count nowhere from then on.
- **depends on NAME**: the grade would be higher if the uncertain player certainly played.
- **NAME returns after N missed games**: the first game back after a long absence of a player who averaged at least 24 minutes before it. Every Q1 line of the game is PASS; the full-game total keeps its grade with a warning.
- **PASS (over)**: no bet. The model leans to the over, not clearly enough for a grade.
- **EV at your odds**: the cautious EV of the stored signal at the odds you typed. The grade stays that of the default odds.
- **Clean and Check** (Today → Winner, Game detail): whether one of the known reasons holds why our forecast may be wrong. Clean is no recommendation.
- **Suggested stake: 0 PLN** (My bets): no edge is confirmed. It is the normal answer, not an error.
- **Out by the missed games, not touched by you**: the default after two missed games. It counts only once the team is saved as checked.
- **Current bias missing** means fewer than 30 settled games in the last 30 NBA dates; the season prior prices the line alone. Normal in the opening weeks.
- **Fair odds** are 1 / P of the issued win probability, with no bookmaker margin and no recalibration. In 2025–26 the probability was over-confident at the extremes: where it gave the home team 0.90 to 1.00, the home team won 0.82 of those games. **Fair odds for big favourites are too short.** The reliability chart on Evaluation → Win probability shows the live picture.
- **Stale** (*Stale team box scores*): the box scores behind an ensemble forecast did not reach the latest completed NBA date. The forecast is shown and journaled, no line is priced with it, and evaluations report it apart. [Data freshness](METHODOLOGY.md#data-freshness)
- **Fallback**: only the Champion issued a forecast for the game; the ensemble was unavailable.
- **Ensemble gate** (Models): *Counting* while the Candidate collects its 300 games, *Eligible* after a pass, *Failed* after a fail, *No longer valid* when the Active changed after a pass, *No Candidate* when none is registered. *Too early* means no verdict yet; no metric from the Candidate's live forecasts is shown before it.
- **Training backtest, not gate evidence** (Evaluation): a row of a training run's retrospective comparison or PIT, on games completed before training. It is not part of the gate. An ensemble trained with **12** has none.
- **Preliminary**: fewer than 30 settled games; treat the rates as preliminary.
- **Late**: a line or input recorded at or after tipoff. It is stored, priced as PASS and left out of evaluation.
- **Imputed** (historical replay, *Total input*): a team had no scoring history yet, so the v3 total input used the training median.
