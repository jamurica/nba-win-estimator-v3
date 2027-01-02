# The launcher

Every operation starts through one Python program, `nba_win_estimator.launcher`. The app starts it for each step of a run; `update_forecasts.cmd` opens its menu. Up to v4.9.1 this was the PowerShell script `update_forecasts.ps1`, now in [excel/archive](../excel/archive/README.md).

## Commands

```powershell
$env:PYTHONPATH = 'src'
.venv\Scripts\python -m nba_win_estimator.launcher --menu
.venv\Scripts\python -m nba_win_estimator.launcher --operation daily --date 2026-12-25
```

| Option | Meaning |
|---|---|
| `--operation CODE` | The operation; `daily` when left out. Codes are in the [Maintenance guide](MAINTENANCE_GUIDE.md#operations) |
| `--menu` | Choose the operation from a menu; one choice, then the program ends |
| `--data-dir DIR` | The data folder; `data` in the project folder when left out. It must exist |
| `--date YYYY-MM-DD` | The NBA Eastern date: today or tomorrow |
| `--offline` | Fit Q1 models from the box-score snapshots already saved |
| `--unattended` | Only with `daily`, used by [Daily Update by itself](MAINTENANCE_GUIDE.md#daily-update-by-itself): nothing is trained, and a training that is due is reported as a question. A new data folder is refused |
| `--recipe five` or `four` | Only with `train-ensemble`: the members of the new ensemble, M1–M4 and M5b (`five`, the default) or M1–M4 (`four`). The menu trains five. Every training first prints its recipe and the command for four |
| `--reason TEXT` | Only with `train` and `train-ensemble`: why, for the model registry. A second Candidate in one season needs the technical reason here |
| `--accept CODE` | Only with `train-ensemble` and `fit-q1`: confirms the list that the last run showed, with the code it printed. Another list needs another code. For `train-ensemble` these are the games left out of the training, or the Candidate that would be replaced; for `fit-q1` the final scores corrected after the training |
| `--request FILE`, `--confirm` | Used by the app: the values of one run, and that the typed word was checked |

`update_forecasts.cmd` passes its own options on after `--menu`. The option names of the PowerShell script (`-Operation`, `-GameDate`, `-DataDirectory`, `-Offline`, `-Menu`, `-Request`, `-Confirm`) still work, in any case.

`--operation odds-check` checks the source of the closing lines. It has no number in the menu. The launcher takes `ODDSPAPI_API_KEY` for `daily` and `odds-check` as it takes `BALLDONTLIE_API_KEY`: from the process first, then from the Windows user environment, for this run only. Neither key is ever printed.

## What the old launcher did, and what this one does

The behaviour of `update_forecasts.ps1` was written down first, from its code and from runs on fictional data. The new launcher was tested against that list.

| Behaviour of v4.9.1 | v5.0.0 |
|---|---|
| Runs any of the 19 operation codes; no code means `daily` | Same |
| The exit code is 0 or 1, never another number | Same |
| An unknown operation or option ends with 1 before anything runs | Same; the message lists the codes |
| `-Menu` wins over `-Operation`. One choice, then the end; 0 leaves; Enter means 1; anything else ends with 1 | Same |
| Change Active Model, Change Active Q1 Model, Force API Refresh and Resolve Result Conflict are refused outside the app | Same |
| Full Data Refresh asks for FULL in the console; another answer cancels with exit code 0 | Same |
| `-Confirm` only for `full`, `model` and `model-q1`, and only with `-Request`; Python checks the typed word again | Same |
| A missing request file ends with 1 before the lock is taken | Same |
| Holds `data/exports/current/launcher.lock` with no sharing from before the menu until the end. A second start ends with 1 | Same file, opened the same way, so v4.9.1 and v5.0.0 exclude each other. The message now names the running operation, its start and its process. The launcher tries for up to 2 seconds before it refuses |
| The lock ends with the process; the file that stays means nothing | Same |
| `BALLDONTLIE_API_KEY` of the process first, then of the Windows user environment, for this run only | Same; the key is never printed |
| Status line `Success`, `Review` or `Error`, with the message and the number of API requests | Same: the control panel prints it |
| The run is recorded in `operation_log.csv`, `operations_log.json` and the control status files | Same |
| `data/inputs/input_source.json` names the input source; a missing file means the workbooks | Only the app is accepted. Anything else stops the run with instructions, and changes nothing. A data folder in which no operation has run yet starts with the app |
| Reads the input workbooks and refreshes the workbooks in `outputs` | Removed |
| `-WorkbookPath`, `-Q1WorkbookPath`, `-ListWorkbooks`, `-PythonPath` | Refused, with the reason |
| `-SkipWorkbookSync`, `-Ensemble` | Accepted and ignored, with a notice |
| Creates the folder of `-DataDirectory` when it does not exist | Refused, so a typing error no longer starts an empty data folder |
| Prints `Input source: app (…). Workbook input sheets were not read.` before and after the run | Removed; the control panel still prints what it read |

## An interrupted run

While it runs, the launcher keeps `data/app/launcher.json` with the operation, the start and the process. It only informs; the lock is `launcher.lock` alone. After taking the lock, the launcher lists what an earlier run left, in plain words, and then runs the operation. The app shows the same list on **Data status** and **Operations**:

- a launcher record or `active.json` whose process is gone. Windows can give the number of a finished process to another program, so the start time of the process is compared too;
- `.tmp` files older than a minute in `data/exports`, `data/inputs` and `data/models`;
- `forecast_ledger.sqlite3-journal`, which must **not** be deleted;
- a backup folder without `receipt.json`: it is incomplete, so do not restore from it;
- an unfinished refresh, `data/cache/*/v32-refresh-*`;
- `.excel-*` folders in `outputs`, left by a workbook refresh of version 4.

Daily Update also names them in its summary, at most three of each kind, so they are on Data status and in the operation log. Nothing is deleted, and none of these stops a run. The next start moves the launcher record to `data/app/interrupted` and `active.json` into the folder of its run. If another program holds the launcher record, the launcher says so and runs the operation. Closing the menu before a choice is not an interrupted run and is not reported.

## The two locks

`launcher.lock` covers a whole run. `update.lock`, taken inside Python around API and journal work, is unchanged and is waited for up to 20 minutes.
