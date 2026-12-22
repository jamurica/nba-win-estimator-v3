# Local app guide

The local app runs in a browser on your own computer. It shows today's forecasts, fair odds, priced lines, Q1, evaluation, models and data status. Once you switch the input source to the app, you also enter lines, flags, scores and settings there and start every launcher operation from it.

Python computes every value. The app never writes the exports in `data/exports/current` or the forecast journal itself: operations started from the app run the same launcher, `update_forecasts.ps1`, that `update_forecasts.cmd` runs. The app writes only two folders:

- `data/inputs`: what you enter (input source, settings, lines and flags, manual scores);
- `data/app/runs`: one folder per run started from the app, with its log.

## Install

The app needs the optional `app` dependencies (Streamlit). Install them once into the project environment:

```powershell
.venv\Scripts\python -m pip install -e ".[app]"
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

The launcher reads its inputs from one source at a time:

- **the workbooks** (the default): the Market Lines, Q1 Inputs and Results Input sheets and the control panels of the workbooks in `outputs`;
- **the app**: the values saved under `data/inputs`.

The two are never mixed. While the workbooks are the input source, the Inputs, Results, Settings and Operations pages are view-only, and you keep working in the workbooks and `update_forecasts.cmd` as before. The sidebar and the Data status page say which source is in use. [Switching the input source](#switching-the-input-source) explains the switch.

With the app as the input source:

- the launcher opens no workbook input sheet and passes no workbook to Python;
- it runs in ensemble mode;
- it prints `Input source: app (…\data\inputs). Workbook input sheets were not read.` at the start, in `-ListWorkbooks` and after the workbook summary;
- after an operation it still refreshes the workbooks, now as view-only copies, unless you skip the refresh.

`update_forecasts.cmd` keeps working with the app as the input source and reads the same saved values. Four operations take values that only the app can give, so the console refuses them with "start it from the app": Change Active Model, Change Active Q1 Model, Force API Refresh and Resolve Result Conflict. Full Data Refresh still asks you to type FULL in the console.

## Pages

The sidebar groups the pages into **View**, **Enter** and **Run**. Below them it shows the data directory, the input source and the run panel.

### View

**Today** shows one NBA date, the latest by default. A banner gives the slate status from the last Daily Update. Four tabs follow:

- **Forecasts.** One row per game:
  - tipoff in Poland time;
  - the ensemble's points, margin and home win probability;
  - fair odds for the ensemble and the Champion;
  - whether the M1–M4 models agree;
  - the data status of the forecast.

  In a Fallback row only the Champion issued a forecast.
- **Total lines.** The stored main total line, the probability of over and under, the EV and EV robust at the stored odds, and the tier.
- **Q1.** The B0 + offsets forecast for the stored missing-core flags. For each Q1 line (total, home and away), it shows the line, the EV, the EV robust and the tier.

  EV averages over the uncertain forecast bias. EV robust is the lower EV at the two ends of the bias interval, and it sets the tier.
- **Game detail.** For one game:
  - each model's projection, the M1–M4 range and the ensemble's 80% and 95% intervals;
  - the line ladder;
  - the Q1 scenario grid for every flag combination, the Q1 ladder and the core players behind the flags.

![Today page on the Demo data](user-guide-assets/app-today.png)

**Journal** lists the saved forecasts, either one Champion forecast per fixture or every saved forecast. It also has the line and Q1 input revisions, the Q1 scores, the results and any result conflict.

**Evaluation** shows the settled total lines and Q1 lines by tier rule and window, with point accuracy against the line. It also covers:

- win-probability calibration with a reliability chart;
- the Learning Monitor;
- model comparison;
- live and historical quality;
- the historical replay.

Rows with fewer than 30 settled games are marked *Preliminary*.

In the **historical replay** (History tab), the columns marked *actual* are the final scores, and the columns marked *forecast* are what the model forecast from the information before the game. The page opens on the latest season, newest games first.

The v3 total forecast has one input, the teams' prior scoring total. In a season's first games no team has a scoring history yet, so that input is filled with the training median. Every such game gets the same forecast total, about 223 to 224 points, and *Total input* marks those rows as imputed.

![Historical replay on the Demo data](user-guide-assets/app-evaluation-replay.png)

**Models** lists both model registries. For each full-game candidate it shows the evidence of the promotion gate against the active model, then the Q1 promotion gate and the training readiness.

**Teams** shows the Elo ranking on a date and the rating history of up to three teams.

**Data status** covers:

- the input source and the switch;
- the last full-game and Q1 operations;
- the operation log;
- data completeness and team box-score freshness;
- the journal's schema version and size;
- every export with its age;
- the backups.

### Enter

**Inputs** has one tab per NBA date that the last Daily Update listed: today and tomorrow. Each game is one row. You enter:

| Column | What to enter |
|---|---|
| Total line | The full-game total points line, a multiple of 0.5 |
| Line notes | Optional, up to 500 characters |
| Home missing, Away missing | Missing core players: 0, 1 or 2+ |
| Q1 total, Q1 home, Q1 away | The first-quarter lines, multiples of 0.5 |
| Q1 notes | Optional, up to 500 characters |

The read-only columns beside each row show:

- what the journal holds: the stored line, its odds and tier, the stored flags and Q1 lines;
- the line status and the Q1 status;
- the issues the last import reported;
- the core players behind the flags;
- *Not imported yet*: saved values that differ from what the journal holds. An amber box under the table lists them too.

Odds are not entered per game. A new line is stored at the default odds on the Settings page, shown in the Odds and Q1 odds columns.

A blank cell keeps the value the journal holds, as in the workbook sheets. Q1 values are accepted only for games that have Q1 inputs (regular-season games at a home venue); the Q1 status says when a game has none.

![Inputs page on the Demo data](user-guide-assets/app-inputs.png)

**Results** lists the games the results queue can take a manual score for, games with an open result conflict, and games you saved a score for. Enter whole home and away scores from 0 to 250; a tie is refused. Clear both scores of a row to remove it. *Import Manual Results* records them, and Daily Update reads them as well. An open conflict is settled with Resolve Result Conflict on the Operations page.

**Settings** holds what the control panels of the workbooks held:

- **Training:** seasons, window, review and training thresholds, auto train;
- **Total-line pricing:** default odds, tier A and B minimum EV, tier A maximum model range, the minimum games for the current bias and the credible level;
- **Q1 pricing and promotion gate:** the same for Q1, whether only confirmed flags are priced, and the Q1 promotion minimum games and non-inferiority margin.

Each block has its own Save button. A blank field uses the default shown in it. Every block is checked with the control panel's own validators; an invalid value saves nothing and is listed. New line revisions store the default odds and tier thresholds in force when they are imported; earlier revisions keep theirs.

### Run

**Operations** starts every launcher operation. Each start runs `update_forecasts.ps1` in the background, so you can keep using the app or close it. See [Operations and confirmations](#operations-and-confirmations).

The **run panel** in the sidebar follows a running operation: its name, elapsed time, step and the end of its log. When the run ends, the panel shows its result: the status line Python printed, the workbook refresh lines and the newest operation-log entry. Every page then reads the new exports.

## The daily routine

With the app as the input source:

1. **Start the app** with `start_app.cmd` and open <http://127.0.0.1:8501>.
2. **Daily Update.** On Operations, keep the NBA date on today and press *Daily Update*. The sidebar follows the run; it ends with a status line such as `Success | 8 upcoming, …`. Daily Update settles finished games, lists today's games for input and issues the forecasts.
3. **Enter the lines and flags.** On Inputs, open today's tab:
   1. Enter the total line of each game you follow.
   2. Enter both missing-core flags and the Q1 lines.
   3. Press **Save**. If a value is invalid, nothing is saved and every problem is listed; correct it and save again.

   The amber box then lists the saved values that are not imported yet.
4. **Import now.** Press *Import now*. It runs Import Market Lines and then Import Q1 Inputs as one run; Q1 runs even when the line import reports issues. When it ends, the stored columns show the new values, *Not imported yet* is empty and the Issues column shows any problem.
5. **Read the forecasts.** On Today, the Total lines and Q1 tabs show the priced lines with their EV, EV robust and tier.
6. **Before tipoff, when something changes** (a new line or an injury), correct the row, Save and press Import now again. Each import records a new revision.
7. **Next day.** Daily Update settles yesterday's games. If a game has no result after its tipoff, or the API and a saved score disagree, it appears on Results. Enter the score, Save, and press *Import Manual Results*, or use *Resolve Result Conflict* for an open conflict.
8. **When the Learning Monitor says so.** Evaluate, train and, if a candidate passes the gate, change the model on Operations (see below).

## Operations and confirmations

| Group | Operations | How they start |
|---|---|---|
| Daily | Daily Update (today or tomorrow), Import now, Import Manual Results | One click |
| Imports | Import Market Lines, Import Q1 Inputs | One click |
| Evaluations | Evaluate Models, Evaluate Ensemble Models, Evaluate Q1 Models | One click |
| Maintenance | Rebuild Team Ratings, Backup Database, Check API Key | One click |
| Training and corrections | Train New Model, Train Ensemble Candidate, Fit Q1 Model, Train Q1 Challenger, Force API Refresh, Resolve Result Conflict | A step where you enter the values and press Start |
| Typed confirmation | Full Data Refresh, Change Active Model, Change Active Q1 Model | A step where you type FULL or CONFIRM |

The steps ask for:

- **Train New Model, Train Ensemble Candidate:** an optional reason. A new candidate never becomes active by itself.
- **Fit Q1 Model, Train Q1 Challenger:** an optional reason and *Offline*, which uses the stored data only.
- **Force API Refresh:** a start and an end date, the end no later than today.
- **Resolve Result Conflict:** an open conflict, the source whose score to keep, and a reason.
- **Full Data Refresh:** shows the estimated number of API requests and minutes, then asks you to type FULL.
- **Change Active Model, Change Active Q1 Model:** a model from the registry that is not active, or a rollback, and a reason. The step shows the promotion gate evidence of the last evaluation and asks you to type CONFIRM. The operation applies the gate again and refuses a model that does not pass.

Every value is checked before anything starts:

- the operation must be on the fixed list;
- dates must be valid;
- models must be in the registry exports, and conflicts in the conflict exports;
- preferences must be one of the offered values;
- a reason can have at most 500 characters.

A refused start lists the reasons and starts nothing. Python checks the typed word again before Full Data Refresh or a model change does anything.

**Skip workbook refresh** (off by default) skips the refresh of the view-only workbooks after the runs you start while it is ticked, for example while a workbook is open in Excel. A workbook that is open in Excel is skipped anyway.

**One operation at a time.** While an operation runs:

- the start buttons are disabled;
- a second start is refused by the app's own claim on the run;
- an operation started from `update_forecasts.cmd` blocks the app too;
- the launcher keeps its own lock.

Saving inputs is refused as well until the run ends.

**Logs.** Each run has a folder `data/app/runs/<run ID>` with `run.json` (the steps, their exit codes and times) and `output.log` (everything the launcher printed). *Recent runs* on Operations lists them and shows a log. A run whose process disappeared, for example after a restart of the computer, is marked *Ended unexpectedly*.

![Operations page on the Demo data](user-guide-assets/app-operations.png)

## Switching the input source

The switch is on the Data status page. It is refused while an operation runs.

**To the app:**

1. Open *Switch to the app*.
2. The app preselects the workbooks the launcher would read in `outputs`. Check them or choose others, then look over the settings it will copy.
3. Press *Switch to the app*.

The settings are copied once, into `data/inputs/settings.json`, and the Settings page shows where they came from. If settings are already saved in the app, they are kept and no workbook is read. Lines, flags and scores are not copied: enter the current ones on Inputs and Results.

**Back to the workbooks:**

1. Open *Switch back to the workbooks*.
2. Look at the table of settings that differ between the app and the workbook control panels. After the switch, the workbook values apply again.
3. Tick *I have checked the settings that change* and press *Switch to the workbooks*.

Values saved in the app stay in `data/inputs` but are not read while the workbooks are the input source.

![The input source switch on the Demo data, which has no workbooks](user-guide-assets/app-status-switch.png)

The files under `data/inputs` are JSON with `"format": 1`:

| File | Content |
|---|---|
| `input_source.json` | `"workbook"` or `"app"`, when it was switched, and which workbooks the settings were copied from. A missing file means the workbooks |
| `settings.json` | The training, market and Q1 settings |
| `games/<NBA date>.json` | The saved lines, flags, Q1 lines and notes of one NBA date |
| `results.json` | The saved manual scores |

Every file is written whole, through a temporary file, so an interrupted save leaves the previous version.

## Tiers, fair odds and stale data

- **Tier (model assessment).** Tiers are the model's own assessment, not betting signals. A research benchmark compared the models with historical bookmaker lines, and the line was more accurate than every model. In 2025–26 the 625 total lines rated tier A or B won 48.3% of settled bets at an assumed 1.91, a return of −7.7% of stakes; breaking even needs 52.4%. [Market benchmark protocol](MARKET_BENCHMARK_PROTOCOL.md)
- **Fair odds** are 1 / P of the issued win probability, with no bookmaker margin and no recalibration. The probability is over-confident at the extremes, so fair odds for big favourites are too short. The reliability chart on the Evaluation page shows by how much. [Fair odds and calibration](USER_GUIDE_V41.md#fair-odds-and-win-probability-calibration)
- **Stale.** If the team box scores behind an ensemble forecast did not reach the latest completed NBA date, the forecast still appears, labelled *Stale*. No line is priced with it, and evaluations report it separately.

## Older exports

The app shows whatever the last run wrote. If an export is older than the current code, a page says it lacks some newer columns; they appear after the next Daily Update. If a file does not exist yet, the page says which operation writes it.

## Troubleshooting

| What you see | Why | What to do |
|---|---|---|
| Inputs, Results, Settings and Operations are greyed out with "Input source: workbooks" | The workbooks are the input source | Switch on Data status, or keep using the workbooks |
| "Input source file is not valid" | `data/inputs/input_source.json` was edited or damaged | Switch the input source again on Data status; the launcher also stops with this message until then |
| Buttons are disabled with "… is running" | An operation is running, from the app or from `update_forecasts.cmd` | Wait for it; the sidebar shows its progress |
| "The listed games are not today's or tomorrow's" | No Daily Update has run today | Run Daily Update |
| "Nothing was saved" with a list | A value failed a check, such as a line not on the 0.5 grid, or Q1 values for a game without Q1 inputs | Correct the listed rows and save again; nothing else changed |
| Import now is disabled with "Save the changes first" | The table has unsaved edits | Press Save first |
| *Not imported yet* stays after Import now | The import reported an issue for that game | Read the Issues column and the run log, correct the row, Save, Import now |
| A model change step offers no model, or its start is refused | Only registered models that are not active can be chosen, and the gate must pass | Run the evaluation first and read the gate evidence on Models |
| Console says "start it from the app" | The app is the input source and the operation needs values from the app | Start it on Operations |
| A run shows *Ended unexpectedly* | Its process disappeared, for example after a restart | Read its log under `data/app/runs`, then start the operation again |
| Workbook lines show *Skipped … open in Excel* | A workbook was open during the refresh | Close it; the next operation refreshes it |
| A page says an export "is not there yet" | The operation that writes it has not run yet | Run the operation it names |
