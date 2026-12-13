# NBA Win Estimator v4.1 and v4.2 user guide

v4.1 adds a market totals (over/under) evaluation to the v4.0 workbook. You type the bookmaker's main total line for a game. The ensemble then gives the probability of over, under and push, the expected value at a default price, and a provisional tier. After the game, the line is settled against the final score. The tiers are hypotheses that the workbook measures over time. They are not betting advice.

v4.2 adds first-quarter (Q1) points to the same workbook. It forecasts home, away and total Q1 points, lets you enter how many core players each team will miss, and prices Q1 lines you type. See [Q1 points (v4.2)](#q1-points-v42).

Use the [public v4.1 workbook](../excel/NBA_Win_Estimator_v4.1.xlsx) to explore the fictional Demo in Microsoft 365 Excel for Windows. For real games, use `outputs/NBA_Win_Estimator_V41_DAILY.xlsx`. Both workbooks are macro-free. The [v4.0 user guide](USER_GUIDE_V40.md) covers the ensemble forecasts, model ranges and Model Comparison. The [methodology](METHODOLOGY.md#v41-market-totals-evaluation) defines every market metric and lists the limitations.

## Try the Demo

1. Open `excel/NBA_Win_Estimator_v4.1.xlsx`. **Daily Ensemble Forecasts** opens on the fictional slate. Select **Market lines** in cell U4, or scroll right to column BB, to see the market block. SYNTH-01 shows a tier A line that won, and SYNTH-04 a whole-number line in PASS.
2. Choose **2026-01-16** in **NBA date** for a late line, and **2026-01-17** for a tier B line that lost.
3. Open **Ensemble Forecast** and scroll down to row 31 for the selected game's market details and the ladder of alternative lines.
4. Open **Market Lines**, **Market Journal** and **Market Evaluation**. Every line, result and metric in the Demo is fictional, and the sample is far too small to say anything about the tiers.

## Upgrade a private v4.0 workbook once

1. Save and close Excel. Update the checkout and reinstall the project with the ensemble dependencies.

   ```powershell
   .\.venv\Scripts\python.exe -m pip install -e ".[ensemble]"
   ```

2. Double-click `update_forecasts.cmd` and run `9` **Backup Database**. The first v4.1 journal write also creates a verified `pre_v41` backup in `data/backups/`. Keep both. v4.0 code does not open the migrated journal, so returning to v4.0 means restoring the backup.
3. Run `12` **Train Ensemble Candidate**. Until a candidate that stores total residuals is registered, this reruns the fixed protocol and writes a schema-2 artifact. Check the new version in **Model Registry**. Older artifacts keep forecasting, but their market signals show **Retrain candidate for O/U** and stay in PASS.
4. Build the v4.1 workbook from the saved v4.0 workbook. Settings, saved scores and selections carry over. The builder never changes the template and writes a new file.

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\excel\build_excel_v41.ps1 `
     -TemplatePath outputs\NBA_Win_Estimator_V40_DAILY.xlsx `
     -OutputPath outputs\NBA_Win_Estimator_V41_DAILY.xlsx -DataDirectory data
   ```

   Without `-TemplatePath`, the builder first builds a private v4.0 workbook from the published v3.2 template. A saved v4.1 workbook can also serve as the template; its typed lines and market settings carry over.

5. Run `1` **Daily Update**. The launcher uses the v4.1 workbook when it exists, and the v4.0 workbook otherwise. **Market Lines** now lists the games of the next seven days.

## Enter lines each day

1. After **Daily Update**, open the v4.1 workbook and go to **Market Lines**. Type the main total line for each game you follow in **Market Total Line**, for example `221.5`. Use the bookmaker's main line, not an alternative line. **Notes** is optional. The other columns are protected.
2. Save and close Excel. Run `14` **Import Market Lines**. The next **Daily Update** imports typed lines as well, after issuing that day's forecasts.
3. Reopen the workbook. **Stored Line** shows the recorded line and **Status** shows the revision, tier and later the result, for example `Stored r1: A` or `Stored r2: B, WIN`.

Enter lines before tipoff. A line recorded at or after tipoff is stored as late and is never evaluated. To correct a line, type the new value and import again. The journal keeps every revision, and the newest valid one before tipoff is evaluated. Clearing a cell does not delete a stored line.

| What you see | Meaning |
| --- | --- |
| Amber **Market Total Line** | The typed line differs from the stored line. Import it, or restore the stored value. |
| Red **Status** starting with `Issue:` | The import rejected this row. Read the message, correct the line and import again. |
| `No line stored` | No line has been imported for this game. |
| `Late line stored (rN)` | The latest line arrived at or after tipoff. It is kept but excluded. |

Rows for games that started more than two days ago leave the sheet once their line is imported or blank. Their history stays in **Market Journal**. A typed line that was never imported is kept and flagged until you clear it.

## Read the market block

**Daily Ensemble Forecasts** shows the market columns from BB onwards, beside the frozen matchup columns.

| Column | Meaning |
| --- | --- |
| **Line** | The evaluated stored line, or the newest stored line when none qualifies. |
| **Edge** | Ensemble total minus the line, in points. |
| **P(over)** | Probability that the final total is above the line. |
| **Side** | OVER or UNDER, the side with the higher expected value. |
| **EV** | Expected profit per unit stake at the recorded odds. A push returns the stake. |
| **Min odds** | Break-even decimal odds for the chosen side. |
| **Fair line** | Ensemble total plus the median calibration residual. |
| **Range (5 models)** | Largest minus smallest total of the Champion and M1–M4. |
| **Agree (n/5)** | How many of the five models are on the chosen side of the line. |
| **Tier** | A (green), B (amber) or PASS (grey). |
| **Result** | WIN (green), LOSS (red) or PUSH after the final score. |
| **Signal status** | `Priced`, `Late line`, `No eligible ensemble forecast`, `Ensemble artifact unavailable` or `Retrain candidate for O/U`. |

Tier A needs EV of at least 5% and a five-model range of at most 15 points. Tier B needs EV of at least 2%, which includes A-level EV with a wider or unknown range. Every other line is PASS. Model disagreement can only lower a tier. Change the default odds and thresholds in **Control Panel** under **Market totals (O/U)**. Changes apply to lines imported afterwards, and earlier revisions keep the values recorded with them.

**Ensemble Forecast** shows the same signal for the selected game from row 31, including P(under), P(push), the recording and paired forecast times in Poland time, the tier reason, and each component's P(over). The ladder below prices lines from 6 points under to 6 points over the rounded fair line. Ladder lines are for reference and are never graded.

## Read Market Journal and Market Evaluation

**Market Journal** lists every stored revision, newest first, with its frozen signal, final total, result and profit. **Used in evaluation** and **Evaluation note** explain which revision counts for a fixture, for example `Superseded by revision 2` or `Recorded at or after tipoff`.

**Market Evaluation** has one row per window and segment. **Window** is `all` for every settled line, or `last_30`, `last_100` or `last_300` for the most recent settled lines by tipoff. **Segment** is `All lines`, `A`, `B`, `A+B` or `PASS`. Read **Settled** first. **Sample note** marks rows with fewer than 30 settled lines and rolling windows that are not yet full, and the hit rate's Wilson 95% interval shows how wide the uncertainty remains. ROI divides profit by wins plus losses. The point columns compare the ensemble and the line with the final total on the same games. Brier score and log loss compare P(over) with a 50% baseline. The calibration table appears from 100 settled lines. The retrospective total PIT on the right shows how well the stored residuals fitted earlier seasons; it is a report, not a selection rule.

The model has no injury or lineup information, while the line usually does. Treat a large edge as a prompt to check the news, not as evidence on its own.

## Q1 points (v4.2)

v4.2 forecasts first-quarter points for regular-season games at a home venue. **B0** is the league's Q1 share of game points times the ensemble's home and away points. **B0 + offsets** adjusts B0 for the number of core players each team will miss, which you enter. When you type a Q1 line, the workbook prices it as for full-game totals. The [methodology](METHODOLOGY.md#q1-points-operational-phase-b) explains why no level correction is applied and how the offsets were fitted.

### Try the Q1 Demo

1. In `excel/NBA_Win_Estimator_v4.1.xlsx`, open **Q1 Forecasts**. It opens on **2026-01-15**. SYNTH-01 has flags 1 and 0, a Q1 total line in tier A that won and a home line in PASS that lost. SYNTH-04 has no flags, so its whole-number total line stays in PASS even though its EV reaches tier A.
2. Choose **2026-01-16** in **NBA date** for an input recorded after tipoff, and **2026-01-17** for a tier B away line whose Q1 score is held back by a disagreement between the two sources.
3. Open **Q1 Scenarios** for the 3×3 grids of every flag pair, the ladder and the core players of the selected game.
4. Open **Q1 Inputs**, **Q1 Journal** and **Q1 Evaluation**. All flags, lines, players and results are fictional.

### Upgrade a private v4.1 workbook once

1. Save and close Excel. Update the checkout and reinstall the project with `.\.venv\Scripts\python.exe -m pip install -e ".[ensemble]"`.
2. Run `9` **Backup Database**. The first v4.2 journal write also creates a verified `pre_v42` backup in `data/backups/`. v4.1 code does not open the migrated journal, so returning to v4.1 means restoring that backup.
3. Run `16` **Fit Q1 Model**. It refreshes the current season's ESPN player boxes under `data/q1/`, fits the offsets and residuals from local data and registers the model. **Model Registry** lists it with status `Q1 current`.
4. Rename `outputs\NBA_Win_Estimator_V41_DAILY.xlsx`, for example to `NBA_Win_Estimator_V41_before_Q1.xlsx`, and build the new workbook from it. The builder never changes the template. Typed market lines, settings and selections carry over.

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\excel\build_excel_v41.ps1 `
     -TemplatePath outputs\NBA_Win_Estimator_V41_before_Q1.xlsx `
     -OutputPath outputs\NBA_Win_Estimator_V41_DAILY.xlsx -DataDirectory data
   ```

5. Run `1` **Daily Update**. It issues the Q1 forecasts for the slate and lists the next seven days in **Q1 Inputs**.

Run `16` **Fit Q1 Model** again after a new ensemble version is registered or the Champion changes. Until then, Q1 forecasts are still issued, but lines show `Refit the Q1 model for <version>` and stay in PASS.

### Enter flags and Q1 lines

1. After **Daily Update**, open **Q1 Inputs**. **Home Core Players** and **Away Core Players** list each team's five core players, the top five by minutes over its last 10 earlier games. Count how many of them will miss the game and type `0`, `1` or `2+` in **Home Missing Core** and **Away Missing Core**.
2. Optionally type the bookmaker's **Q1 Total Line**, **Home Q1 Line** and **Away Q1 Line**, for example `55.5` or `27.5`. **Notes** is optional.
3. Save and close Excel. Run `15` **Import Q1 Inputs**. The next **Daily Update** imports typed inputs as well, after issuing that day's forecasts.
4. Reopen the workbook. **Status** shows the stored revision, the flag status and each line's tier, for example `Stored r1: flags 1/0 confirmed; total A, home PASS`.

Enter flags and lines before tipoff. Each change to a flag or line is a new revision, and the newest valid one before tipoff is evaluated. Clearing a cell does not delete a stored value, and a changed note alone adds no revision. Leaving a flag blank counts as unknown, not as 0: the forecast then adds no offset, and with **Q1 require confirmed flags** On, every line of that game stays in PASS.

| What you see | Meaning |
| --- | --- |
| Amber flag or line | The typed value differs from the stored one. Import it, or restore the stored value. |
| Red **Status** starting with `Issue:` | The import rejected this row. Read the message, correct the row and import again. |
| `No Q1 inputs stored` | Nothing has been imported for this game. |
| `Late input stored (rN)` | The latest input arrived at or after tipoff. It is kept but excluded. |

Rows for games that started more than two days ago leave the sheet. Their history stays in **Q1 Journal**. A row with typed values that were never imported is kept and flagged until you clear it.

### Read the Q1 sheets

**Q1 Forecasts** shows one row per game for the date chosen in **NBA date**. The bands are the flags, **B0**, **B0 + offsets**, one block for each line (line, edge, P(over), P(push), side, EV, min odds, fair line, tier and result), the actual Q1 score and the sources. Edge is the priced forecast minus the line. The fair line is the forecast plus the median historical residual. **Flags** is amber when it is `partial` or `unconfirmed`. **Source** is `fallback_v3` when the ensemble was unavailable and B0 scaled the Champion's points.

Tier A needs EV of at least 5% and tier B at least 2%. With both flags entered, a line is priced from B0 + offsets; otherwise from B0. Change the default odds, thresholds and the confirmed-flag rule in **Control Panel** under **Q1 settings**. Changes apply to inputs imported afterwards.

**Q1 Scenarios** shows, for the fixture chosen in **Next fixture**, the home, away and total forecasts for every combination of 0, 1 and 2+ missing core players. The stored flags are highlighted. Below are the ladder of lines from 3 points under to 3 points over the rounded fair line, for reference only, and the core players with their minutes.

**Q1 Journal** lists every stored revision, newest first, with its frozen prices, the Q1 score, result and profit, and the evaluation note.

**Q1 Evaluation** has three tables, linked from row 4:

- **Point errors** compare B0 and B0 + offsets with the Q1 score: MAE, RMSE, MSE and mean signed error (actual minus forecast) for the total, the team scores pooled, home and away. The flag groups are `All`, `0/0`, `Any absence` and `Unconfirmed`, where unconfirmed means not both flags entered. The **Typed line** columns score your line, and the **on line games** columns score both forecasts on exactly the same games.
- **Typed lines** give hit rate with a Wilson 95% interval, profit, ROI, Brier score and log loss by window, market, flag group and tier.
- **Q1 finals and conflicts** list each game's Q1 score by source and its status: `Confirmed` when BALLDONTLIE and ESPN agree, `BALLDONTLIE only` or `ESPN only`, `Resolved (…)` after a decision, `Open conflict` or `Final score pending`.

Read the sample counts first. Amber counts mark fewer than 30 games, and the **Sample note** marks rolling windows that are not yet full.

### Resolve a Q1 score conflict

When the sources disagree, the game's Q1 lines stay pending and **Control Panel** shows the count under **Q1 Result Conflicts**. Copy the **Conflict ID** from **Q1 finals and conflicts** in **Q1 Evaluation** to **Q1 conflict ID** in **Control Panel**. Choose **Q1 preference**, BALLDONTLIE or ESPN, type a **Reason**, save, close Excel and run `10` **Resolve Result Conflict**. Clear **Q1 conflict ID** afterwards, because a filled ID makes operation `10` resolve the Q1 conflict instead of a full-game one.

## Files and troubleshooting

| File or directory | Purpose |
| --- | --- |
| `outputs/NBA_Win_Estimator_V41_DAILY.xlsx` | Private v4.1 workbook, preferred by the launcher. |
| `excel/NBA_Win_Estimator_v4.1.xlsx` | Public workbook with fictional market lines. |
| `data/exports/current/forecast_ledger.sqlite3` | Journal, now with append-only `market_lines` and `market_signals` tables. |
| `data/exports/current/market_*.csv` | Market journal, evaluation, calibration, fixtures, issues and ladder exports. |
| `data/exports/current/ensemble_total_calibration.csv` | Retrospective total PIT of registered ensemble versions. |
| `data/exports/current/q1_*.csv` | Q1 forecasts, journal, evaluations, results, fixtures, issues, scenarios, ladder and core players. |
| `data/models/v32/artifacts/q1-b0-*.json` | Registered Q1 models, listed under `q1_models` in `registry.json`. |
| `data/q1/` | ESPN player-box snapshots and manifests used for the core players and the Q1 fit. |
| `data/backups/` | Verified backups, including the `pre_v41` and `pre_v42` journal copies. |

- **Retrain candidate for O/U**: the paired forecast came from a schema-1 artifact. Run `12` **Train Ensemble Candidate**, then **Daily Update**. A later import re-pairs unchanged lines that still lack probabilities, if a new forecast arrives before tipoff.
- **No eligible ensemble forecast**: no ensemble forecast for that game was issued before the line was recorded, for example during a fallback. Run **Daily Update** before tipoff and import again.
- **Ensemble artifact unavailable**: the registered artifact failed its checksum or is missing. Restore it from a backup.
- **Import Market Lines needs the v4.1 workbook**: the launcher found only a v4.0 workbook. Build the v4.1 workbook first.
- **Market settings** errors: correct the values under **Market totals (O/U)** in **Control Panel**. Blank cells use the defaults.
- **No Q1 model is registered for this NBA date**: run `16` **Fit Q1 Model**, then **Daily Update**. A model applies from the day after its training cutoff.
- **Refit the Q1 model for &lt;version&gt;**: the forecast's base model differs from the one the Q1 residuals were measured on. Run `16` **Fit Q1 Model**, then **Daily Update** before tipoff. Its import re-prices unchanged inputs that still lack probabilities.
- **No eligible Q1 forecast**: no Q1 forecast was issued before the input was recorded. Run **Daily Update** before tipoff and import again.
- **Q1 forecasts cover regular-season games at a home venue only**: play-in, playoff, NBA Cup championship and neutral-site games have no Q1 forecast.
- **Import Q1 Inputs needs the v4.2 workbook**: rebuild the workbook with `build_excel_v41.ps1` as described above.
- **Q1 settings** errors: correct the values under **Q1 settings** in **Control Panel**. Blank cells use the defaults. A settings error stops the Q1 import but not the rest of **Daily Update**.
- **Core-player lists** show an older date when the player boxes could not be refreshed. **Core Lists Through NBA Date** in **Control Panel** shows the last box-score date used.

For setup and refresh problems, use the [shared troubleshooting guide](USER_GUIDE.md#troubleshooting).
