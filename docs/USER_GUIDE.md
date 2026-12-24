# NBA Win Estimator v3.2 user guide

> **Archived.** This guide describes a workbook that is no longer updated. Since v5.0.0 the [local app](USER_GUIDE_APP.md) replaces it; v4.9.1 is the last version that supports it. The files named here are in [excel/archive](../excel/archive/README.md).

For v4.0 and its two score ensemble views, use the [illustrated v4.0 guide](USER_GUIDE_V40.md). The instructions below cover the shared journal, team ratings and legacy workbook controls.

Open the public `.xlsx` in Microsoft 365 Excel for Windows to explore Demo. Build `outputs/NBA_Win_Estimator_DAILY.xlsx` for your own data, then double-click `update_forecasts.cmd` whenever you want to update the journal. Both workbooks use the `.xlsx` format and run without workbook macros. [Open the public Demo workbook](../excel/archive/NBA_Win_Estimator_v3.2.xlsx)

## First use

### Explore Demo

1. Open `excel/NBA_Win_Estimator_v3.2.xlsx` in desktop Excel.
2. Select **Game Inputs**. Set **Source mode** in `B8` to **Demo**. Enter `2026-01-15` in `B5` and pick `2026-01-15 NYK @ BOS [SYNTH-01]` from the **Matchup** list in `B9`. The **Guide** tab lists the other dates and teams.
3. Open **Dashboard** to read the probabilities, projected scores, margin and total. **Daily Forecasts** lists the matchups for the selected Demo date. The three-letter NBA team IDs label fictional examples.

![Excel-rendered Demo Dashboard with fictional BOS and NYK projections](user-guide-assets/dashboard.png)

### Set up your own workbook

Use the repository folder as the working directory for one-time setup. Daily use takes place in desktop Excel and the double-click launcher.

1. Install Python 3.13 and create `.venv`. Install the project and create the pinned v3 history and frozen model using the commands below. If you already have the verified archive and model file, reuse them. [Historical evaluation](../README.md#run-the-historical-evaluation)

   ```powershell
   py -3.13 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -e .
   .\.venv\Scripts\python.exe -m nba_win_estimator.data --fetch --output data/processed/games.csv --manifest data/processed/games.manifest.json
   .\.venv\Scripts\python.exe -m nba_win_estimator.backtest develop
   .\.venv\Scripts\python.exe -m nba_win_estimator.backtest holdout
   ```

2. Create a Free BALLDONTLIE account and open **Edit environment variables for your account** from Windows Start. Under user variables, create `BALLDONTLIE_API_KEY` and paste your key there. Close the workbook and double-click `update_forecasts.cmd`. Select `11` to check whether the key is configured. The launcher prints the presence of a key. The first successful **Daily Update** confirms that the provider accepts it. [BALLDONTLIE account tiers](https://docs.balldontlie.io/#account-tiers)
3. Run **Daily Update** from the launcher to populate the local exports. The first update obtains closed seasons and the current season through the chosen slate. Allow time for the request limit. Subsequent updates reuse the verified history.
4. To populate **Historical Replay** and **History Quality**, run these commands once after the historical source cache is ready. Both commands use the cached results. Reuse an existing verified v3.1 export when available. [Chronological methodology](METHODOLOGY.md)

   ```powershell
   .\.venv\Scripts\python.exe -m nba_win_estimator.v31_experiment develop
   .\.venv\Scripts\python.exe -m nba_win_estimator.v31_experiment holdout
   ```

5. With Excel closed, build the private daily workbook. If the daily filename is already in use, archive that workbook under a distinct name before creating the new one. Open `outputs/NBA_Win_Estimator_DAILY.xlsx` after the builder finishes. The options `-ReplayCsvPath` and `-HistoryQualityCsvPath` accept explicit historical CSV files. Choose the files in `data/exports/v31/holdout/` to include the final v3.1 holdout alongside its earlier folds when available.

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\excel\build_excel_v32.ps1 `
     -OutputPath outputs\NBA_Win_Estimator_DAILY.xlsx -DataDirectory data
   ```

### Find your files

```text
update_forecasts.cmd                       Daily launcher
update_forecasts.ps1                       PowerShell entry point for the same operations
excel/
  NBA_Win_Estimator_v3.2.xlsx              Public Demo workbook
  NBA_Win_Estimator_v3.1.xlsx              Published v3.1 workbook
  NBA_Win_Estimator_v3.xlsx                Published v3 workbook
  build_excel_v32.ps1                     v3.2 workbook builder
outputs/
  NBA_Win_Estimator_DAILY.xlsx             Private workbook for everyday use
data/
  cache/balldontlie-nba-v1/                Source snapshots and extraction manifests
  exports/current/                       Journal database and local Excel CSV files
  exports/modeling/holdout/                Frozen v3 parameters and original holdout
  exports/v31/                           Stored historical replay and quality exports
  exports/v32/evaluations/                Local team-strength and refit comparisons
  models/v32/                            Candidate parameters and registry decisions
  backups/                               Verified SQLite and model backups
```

The v3 and v3.1 files are historical workbook versions. The original owner may also have an earlier workbook in `legacy/` and working copies in `outputs/`. Keep these for reference. Run the launcher from the same project folder as the daily workbook and its local exports.

## Daily workflow

1. Save your changes and close `outputs/NBA_Win_Estimator_DAILY.xlsx`. Double-click `update_forecasts.cmd`, choose `1` **Daily Update** and press Enter. Pressing Enter at the initial menu also chooses `1`.
2. Wait for the result. A normal run prints **Success** with the counts of upcoming forecasts, settlements, conflicts, input issues and API requests. A **Review** result calls for checking its message before using the latest projections.
3. After the launcher reports that the workbook refreshed, open it and check **Control Panel → Latest update**. Read **Operation Status**, **Last Verified API Update UTC** and **Data Completeness**. Official finals appear in **Forecast Journal**.
4. Open **Elo Tracker**. Leave **NBA Date** blank for the latest displayed day. Check **Data updated UTC** and **Elo Through NBA Date** on **Control Panel** to tell when the workbook was rebuilt and which results its ratings include.
5. In **Game Inputs**, set `B8` to **Current Forecast**. Open **Daily Forecasts** and check the NBA date in the banner, the slate and the tipoff times. The chosen date comes from the daily export. For example, `20:00` Eastern on January 15 is `02:00` in Poland on January 16.
6. Return to **Game Inputs** and choose the matching `away @ home [fixture ID]` in `B9`. The list fills the team fields. Select a fresh matchup after every slate change.
7. Open **Dashboard**. Read **Home win**, **Away win**, the two projected scores, signed home margin and combined total. The forecast timestamp and tipoff establish when the forecast was issued. A projected margin of `+6` means a six-point advantage for the home team.
8. After the games finish, run `1` again. In **Forecast Journal**, filter **Date** to the earlier NBA date and check **Actual Home Score**, **Actual Away Score** and **Result Status**. Use **Learning Monitor** for the quality summary and sample sizes.

![Actual launcher menu reproduced from its text output, with Daily Update highlighted](user-guide-assets/launcher.png)

![Excel-rendered Daily Forecasts with a fictional Demo fixture](user-guide-assets/daily-forecasts.png)

![Excel-rendered Game Inputs with the source mode and fixture controls marked](user-guide-assets/game-inputs.png)

## Launcher operations

![Excel-rendered Control Panel in the public Demo workbook](user-guide-assets/control-panel.png)

The **Control Panel** shows the settings and the latest operation log. Run operations by saving and closing the workbook, opening `update_forecasts.cmd` and choosing the numbered action. Reopen after synchronization to see the updated tables. **Data → Refresh All** reloads local query tables if needed. The launcher performs the Python update, result import and workbook synchronization.

### 1 · Daily Update

Run before tipoff to get the current slate and after games to settle forecasts. It checks recent BALLDONTLIE results and schedule, imports saved manual entries, rebuilds Elo, appends eligible forecasts and refreshes the journal and scorecards. Check **Operation Status** and **Requests This Operation**. With **Automatic Candidate Training** set to **On**, a qualifying update can fit a candidate. The Champion stays active until an approved model change. Follow the **Review** or **Error** message before retrying.

### 2 · Import Manual Results

Use when you have independently confirmed a final score and an eligible row appears in **Results Input**. Paste both scores, save, close and run `2`. This operation uses the local database and cache to record claims, replay Elo and refresh the journal and learning metrics. Check the row status and correct flagged score cells before retrying. It uses no API calls and issues no new forecasts.

### 3 · Force API Refresh

Use to recheck a selected NBA date range. In **Control Panel**, set **Force Refresh Start** (`B28`) and **Force Refresh End** (`B29`) in chronological order. Save, close and choose `3`. The program downloads and validates the affected windows, then refreshes results and ratings. Check the request count and run `1` for new forecasts. If validation fails, read the message and narrow or correct the dates before trying again.

### 4 · Full Data Refresh

Use for a deliberate rebuild of the BALLDONTLIE history from the supported bridge seasons through the current slate. The pinned v3 archive supplies the earlier period. Choose `4` and read the estimated requests and waiting time. Type `FULL` to proceed. The program validates the refreshed history and retains previous inputs for audit. Check **Data Completeness** and run `1` for upcoming forecasts. If the run fails, use the last verified journal and inspect **Operation log** before retrying.

### 5 · Rebuild Team Ratings

Choose `5` when working offline with a populated local cache or after correcting data. It deterministically replays accepted results into `elo_daily.csv` and `elo_games.csv` and refreshes the journal, input queue and monitor. Check **Elo Through NBA Date**. A missing verified history requires a successful Daily Update. The model coefficients and forecast records are preserved.

### 6 · Train New Model

Save training settings in **Control Panel** and run `6` to fit a Ridge candidate with local verified history. It writes versioned parameter and validation files under `data/models/v32/`. **Model Registry** shows the new **Candidate**, training range and sample size. Early training is available and the launcher flags a small validation sample. If it fails, check the season range, data completeness and exact error. The active model and Elo configuration stay as selected.

### 7 · Evaluate Models

Choose `7` to compare the frozen benchmark, score-based rating variants and refit policies on shared chronological fixtures. It uses the cache and accepted results, then writes `metrics.csv` and the study receipt under `data/exports/v32/evaluations/`. Read **Success** and open the newest evaluation folder to compare rows with the same season, role and fixture set. Check the error for incomplete history if this operation fails. Use **Learning Monitor → Paired comparison** for genuinely issued forecasts on common fixtures.

### 8 · Change Active Model

Copy the candidate ID from **Model Registry** into **Control Panel → Model ID** (`B26`). Enter a **Reason** (`B27`), save, close and select `8`. Verify the ID and type `CONFIRM` to permit the change. The launcher verifies the prospective evidence before recording the selection. Check **Active Model** and run `1` to issue new forecasts. Use `ROLLBACK` in **Model ID** with a reason and the same confirmation flow to restore the previous approved model. If the launcher rejects the change, review its evidence message.

### 9 · Backup Database

Run after the database exists, especially before a major refresh or workbook rebuild. Choose `9` and check for **Verified backup saved**. The dated directory under `data/backups/` contains the SQLite copy, available model artifacts and checksum receipt. Check the error for a missing journal or a blocked local path if the copy fails. Save a separate copy of the workbook to preserve its unimported score cells and settings.

### 10 · Resolve Result Conflict

Follow **Control Panel → Result conflicts**. Check the fixture ID, team order and both score lines against the completed game. Copy **Conflict ID** into `B30`, choose `api` or `manual` in **Result Preference** (`B31`), and record a reason in `B27`. Save, close and select `10`. The program appends the decision and replays Elo using the chosen result. Check the updated **Result Status** and the disappearance of that active conflict. If the conflict record has changed, review the new ID and scores before retrying.

### 11 · Check API Key

Close the workbook, open the launcher and choose `11`. It reports whether `BALLDONTLIE_API_KEY` exists and makes zero requests. If the key is missing, check the Windows user variable and launch the menu again.

| Operations | API | Main local changes |
| --- | --- | --- |
| **1** | Incremental | Source cache, SQLite, Elo, journal, monitor and new pregame forecasts |
| **2**, **5**, **10** | Offline | Accepted scores or conflict decisions where applicable, Elo and views |
| **3**, **4** | Selected range or full bridge | Verified source catalogue, results, Elo and views |
| **6**, **7** | Offline | Candidate artifacts or chronological comparison |
| **8** | Offline | Approved selection for future issuance |
| **9** | Offline | Backup directory and receipt |
| **11** | Offline | Presence check in the launcher |

Previously issued rows and their pregame inputs are immutable across all operations. Updates append forecasts, result revisions and decisions where applicable. **Control Panel → Operation log** records completed operations and request counts.

## Enter and correct final scores

1. Open **Results Input** and find the fixture by **NBA Date**, **Home**, **Away** and **Fixture ID**. The editable green cells are **Home Score** and **Away Score** in columns `F:G`. Leave the date, team IDs, tipoff and fixture identity intact. For a known fixture with no settled score, the manual fallback can open three hours after verified tipoff. A provider observation that still lists a game as unfinished or inactive blocks manual settlement.
2. For consecutive eligible fixtures, copy a two-column block in the order shown in the sheet. Select the first **Home Score** cell and choose **Home → Paste → Values**. Use two whole scores from 1 to 250 and verify that the final scores are different. These Demo rows illustrate a paste layout.

   | NBA date | Home | Away | Home Score (F) | Away Score (G) |
   | --- | --- | --- | ---: | ---: |
   | 2026-01-15 | BOS | NYK | 112 | 106 |
   | 2026-01-15 | DEN | PHX | 101 | 103 |

3. Save, close and run `2`. On reopening, check **Status** in **Results Input** and **Result Status** in **Forecast Journal**. Accepted reports show **user reported final** or `user_reported_final`. A rejected entry keeps its saved scores and shows an issue to fix. When the API later agrees, the status becomes `api_confirmed` and Elo counts the fixture once.
4. If you mistyped a manual score, correct both cells on the same row and reimport. A disagreement with the official score exposes a conflict. Review `10` before choosing which score to retain. The first forecast, prior score observations and decision history can be audited separately.
5. Open **Elo Tracker**, select the NBA date and inspect **Elo Change**. Open **Forecast Journal** to inspect errors for the settled row. If the offline input queue needs updating, run `5` with the workbook closed, then reopen **Results Input**.

![Excel-rendered Results Input with Home Score and Away Score marked](user-guide-assets/results-input.png)

## Read the Forecast Journal

Use the filter arrows in the header row to select **Date**, **Home**, **Away**, **Model Version** or **Result Status**. Filter home and away separately when looking for every game involving a team. Scroll right to see result status and model details. Unhide columns from `Z` onward for fixture and forecast IDs, tipoff, forecast role, source and model hashes, raw predictors and imputation details. The local `forecast_journal.csv` carries the same records with provenance fields.

| Column group | How to read it |
| --- | --- |
| **Date**, **Home**, **Away** | The NBA Eastern date and the designated team roles. |
| **Home Win Probability**, **Away Win Probability** | Estimated chances at issuance. The two probabilities add to 100%. |
| **Predicted Home Score**, **Predicted Away Score**, **Predicted Total** | Expected points from the issued forecast. Decimal scores are normal. |
| **Actual Home Score**, **Actual Away Score** | Accepted final scores. A missing result leaves these cells blank. |
| **Predicted Winner**, **Actual Winner**, **Correct Prediction** | The model's higher-probability side, the winner and whether the two match. |
| **Predicted Margin**, **Actual Margin** | Home points minus away points. |
| **Margin Absolute Error**, **Total Absolute Error** | The size of each miss in points. |
| **Brier Score**, **Log Loss** | Errors for the probability assigned before the game. Lower is better. |
| **Elo Home**, **Elo Away** | Team ratings used before issuance when they were recorded. Older imported payloads can have missing audit fields. |
| **Model Version**, **Forecast Timestamp**, **Used in Monitor** | The model and issuance time, plus whether this is the earliest valid forecast used for the fixture and model. |
| **Result Status**, **Result Source** | Settlement state and origin. Pending, inactive and conflicting rows can have blank metrics. |

**Demo calculation.** Suppose a forecast gives the home team a 70% chance and projects 112–106. The final is 105–110. The away team wins and **Correct Prediction** is **No**. The projected margin is `+6` and the observed margin is `−5`, so the absolute margin error is `11`. The projected total is `218` and the observed total is `215`, so the total error is `3`. With a home outcome of `0`, Brier is `(0.70 − 0)² = 0.49`. The forecast assigned the outcome that occurred a probability of `0.30`, so Log Loss is `−ln(0.30) ≈ 1.204`.

**Historical Replay** uses stored forecasts recreated for past dates. In **Game Inputs**, choose **Historical Replay** in `B8`, select an NBA date in `B5`, then pick the matchup in `B9`. The **Historical Replay** sheet lists that day's stored projections and observed scores. **History Quality** shows the corresponding chronological study results. **Forecast Journal** contains the genuine pregame records as issued and retains all valid revisions. Historical replay and the Demo examples contribute no observations to the prospective monitor.

![Excel-rendered Forecast Journal layout in the public Demo workbook](user-guide-assets/forecast-journal.png)

## Follow Elo and forecast quality

### Elo Tracker

Enter an NBA Eastern date in `B4` or clear it for the latest date. The ranking lists all 30 teams, including teams that sat out on that date. Read **Elo Before**, **Elo After**, **Elo Change**, and the games played and last-five form. **Elo Before** uses results from earlier league dates. **Elo After** includes accepted scores for the selected date. Seasonal carryover and earlier score corrections are reflected in the replay. Choose up to three team IDs in `L4:N4` and set **Chart days** (`Q4`) to change the comparison chart.

![Excel-rendered Elo Tracker controls in the public Demo workbook](user-guide-assets/elo-tracker.png)

### Learning Monitor

Start with **Settled Forecasts**, **Eligible Finals** and **Coverage**. Coverage is the share of eligible finals with a matched forecast for that model. **Issued Forecasts** can exceed **Forecast Fixtures** because a fixture can have several revisions. Compare the `all`, `last_30`, `last_100` and `last_300` views while keeping each row's actual sample size in mind.

- **Accuracy** measures correct winners. **Brier Score** and **Log Loss** assess probabilities. **ROC AUC** measures the model's ability to rank home wins above home losses when both outcomes are present.
- **ECE** and **Calibration chart** show how predicted probabilities align with observed frequencies when there are at least 100 matched games in the relevant view. Open **Calibration chart** and pick the model in `AY4`. Points near the diagonal have similar predicted and observed home-win rates.
- **Margin MAE** and **Total MAE** summarize absolute point misses. RMSE gives larger misses more weight. Positive **Bias** means forecasts run high on the corresponding quantity. **Feature Completeness** measures the share of raw predictors present at issuance.
- Open **Paired comparison** to compare the Champion, Challenger and Elo on overlapping completed fixtures. A small or missing common sample calls for continued monitoring.

## Train, compare and select a model

Daily updates replay scores and compute fresh Elo and pregame inputs. Training fits new statistical coefficients, preprocessing and residual spread from earlier observations. To try a new candidate from the workbook:

1. Run **Daily Update** and inspect **Data Completeness**, **New Eligible Training Games** and **Training Readiness**. The default review threshold is 100 new eligible games and the candidate-training threshold is 400. Qualifying results can contribute training features whether or not a forecast was ever issued.
2. In **Control Panel**, use **Training Start Season** and **Training End Season** to select season end years, such as `2024` for 2023–24. Leave them blank to use available bounds. Choose **Expanding** to use all eligible seasons within the selection or **Rolling** plus **Rolling Seasons** to use the latest part of that selection. Keep the supported choices **E0** and **Ridge**. Leave **Automatic Candidate Training** at **Off** to train manually. **On** permits the daily updater to fit a candidate after the threshold, with approval still required to change the active model.
3. Save, close and run `6`. Open **Model Registry** and inspect **Training Games**, dates, feature list, Elo configuration, validation Log Loss and Brier. Validation scores come from a later chronological slice before the candidate's final fit uses the full selected cohort. Treat these as training-workflow evidence. The artifact and its hash are recorded locally.
4. Run `7` for the offline comparison of rating variants and refit policies. Compare the same evaluation fixtures and distinguish a prior published holdout from a fresh reserved period. Continue to run `1` for parallel prospective forecasts from the Champion and the latest eligible Challenger. Open **Learning Monitor → Paired comparison** after scores come in. [Evaluation methodology](METHODOLOGY.md)
5. Consider `8` only after a common prospective sample with at least 100 settled games and both outcomes. The candidate must beat Champion Log Loss by at least `0.001` and match or beat Elo Log Loss. Brier and ECE may rise by at most `0.001` and `0.02` respectively, and margin and total MAE may rise by at most `0.5` points each. Review the evidence and authorize the selection with the workbook reason and confirmation.

**Demo decision.** With 120 shared settled games and both outcomes, suppose Champion Log Loss is `0.612`, Elo is `0.614`, and the Challenger scores `0.608`. If Brier, ECE and point errors stay within the thresholds, the candidate qualifies for an explicit decision. With a Challenger Log Loss of `0.610` on the same sample and a total MAE increase of `0.8` points, keep the Champion.

## Data and offline use

The pinned historical archive supplies early scores. The BALLDONTLIE Free Games feed supplies recent dates, team and fixture IDs, tipoff, game status and final scores. Python computes Elo, recent form, rest and scoring features locally. ORTG, DRTG and pace require additional inputs. The cache keeps verified game snapshots and their extraction manifests. Daily runs request a recent overlap and catch up where coverage ends. [Data sources and usage terms](DATA_SOURCES.md)

The Free tier allows five requests per minute. The updater spaces attempts by at least 15 seconds, requests pages of up to 100 games and handles rate limits with bounded retries. Review **Requests This Operation**, **HTTP 429 This Operation** and **Operation log** for actual activity. Use `3` for a specific date range and `4` for a deliberate verified refresh of the full bridge. [BALLDONTLIE account tiers](https://docs.balldontlie.io/#account-tiers)

The SQLite database `data/exports/current/forecast_ledger.sqlite3` is the authoritative journal. Excel reads CSV files from the same directory through Power Query. The model files, evaluation exports, credentials, database and data-loaded workbook belong on your local machine. Offline, use `5` to replay the available scores, `2` to import eligible manual scores, and `6` or `7` to work with verified local history. Use **Demo** to explore the interface without local data.

## Troubleshooting

| What you see | What to do |
| --- | --- |
| **Dashboard** is blank | In **Game Inputs**, check `B8`, then select a current `B9` entry. Check **Selected forecast status** and the latest `1` result. |
| A game is missing | Check the NBA date and tipoff. Run `1` before the scheduled start. A pending earlier result, unknown status, postponement or already started game can make the fixture unavailable. |
| Local date and sheet date differ | Use NBA Eastern for filter and input dates. Use **Tipoff UTC** to check the time in your own zone. |
| Data looks stale | Save, close and run `1`. Confirm **Last Verified API Update UTC** and **Data Completeness**. For a Power Query refresh alone, use **Data → Refresh All** after the CSVs are ready. |
| `Expression.Error` or CSV path error | Open **Data → Queries & Connections** and read the failing query. Check the local export exists and run the updater. Rebuild a fresh private workbook with the correct data directory if the workbook points to an old location. |
| Missing key or HTTP 401 | Run `11`, verify the user variable name, check the key and account at the provider, then run `1`. The key check reports configuration without revealing the value. |
| HTTP 429 | Let the current operation finish its retries. Wait before rerunning and close parallel clients using the same key. Check the API count in **Operation log**. |
| Missing pregame inputs | Check source coverage and conflicts. The journal identifies fields handled by training medians and missing indicators. Resolve missing earlier results before requesting a fresh slate. |
| No effect when clicking an operation label | Double-click `update_forecasts.cmd` in File Explorer and choose the operation number. The workbook settings take effect after saving. |
| A macro security message appears | Open `outputs/NBA_Win_Estimator_DAILY.xlsx` or the published Demo `.xlsx`. Keep Office's macro security settings enabled. |
| Workbook is open, locked or read-only | Save and close Excel. Wait for the other update to finish and reopen the saved workbook after the next synchronization. Verify that the path is writable. |
| Update succeeds with no forecasts | Check the selected slate, time and status. A day without remaining eligible games can still settle prior forecasts and refresh Elo. |
| The project folder moved | Preserve the old workbook, local data and backup. Recreate `.venv` at the new location and build a fresh private workbook against the moved `data` directory. Preserve unimported scores from the old copy before switching. |
| Training fails | Check ordered season end years, the window length and **Training Readiness**. Read the launcher message for a missing file, unavailable history or insufficient observations. |

## Quick reference

| I want to… | Use this sequence |
| --- | --- |
| Start using live data | Build and open `outputs/NBA_Win_Estimator_DAILY.xlsx`. |
| Update and forecast | Save and close → `update_forecasts.cmd` → `1` → reopen → **Game Inputs** → **Current Forecast** → select the matchup → **Dashboard**. |
| Settle or reconcile scores | Run `1` for official finals. For a manual fallback, enter **Results Input** `F:G`, save and close, then run `2`. Review conflicts with `10`. |
| Check ratings and quality | **Elo Tracker** for dates and ratings. **Forecast Journal** for issued rows. **Learning Monitor** for prospective quality. **History Quality** for historical evaluation. |
| Train and compare | Save **Control Panel** training settings → run `6` → review **Model Registry** and run `7` → accumulate paired forecasts through `1`. |
| Select or restore a model | **Model ID** and **Reason** → save and close → `8` → `CONFIRM`. Use `ROLLBACK` to restore the previous approved model. |
| Work offline or save a backup | `5` replays verified local scores. `9` creates a backup. `11` checks key presence. |
| Find records and fix stale data | `data/exports/current/` holds SQLite and Excel CSVs. Check **Control Panel → Latest update** and **Operation log**, then run `1` with Excel closed. |
