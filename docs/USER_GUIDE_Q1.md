# Q1 Points Estimator v1.0 user guide

> **Archived.** This guide describes a workbook that is no longer updated. Since v5.0.0 the [local app](USER_GUIDE_APP.md) replaces it; v4.9.1 is the last version that supports it. The files named here are in [excel/archive](../excel/archive/README.md).

The Q1 Points Estimator forecasts first-quarter (Q1) points for NBA regular-season games at a home venue. It has its own workbook, its own launcher operations and its own model registry. It shares the local data with the full-game NBA Win Estimator: the SQLite journal, schedules, results, Elo ratings and box scores.

- **B0** is the league's Q1 share of game points times the full-game ensemble's home and away points.
- **B0 + offsets** shifts B0 for the number of core players each team will miss, which you enter.
- The **Challenger** is a standalone Ridge model on pregame team strength, Q1 scoring history and the same flags. It runs in shadow beside B0. It exists so that the Q1 forecast does not have to depend on the full-game ensemble, not because it was more accurate: in the research phase it was within 0.02 points of B0.

When you type a Q1 line, the active Q1 model prices it: probabilities of over, under and push, the expected value at a default price, and a provisional tier. The tiers are hypotheses that the workbook measures over time. They are not betting advice.

Use the [public Q1 workbook](../excel/archive/NBA_Q1_Estimator_v1.0.xlsx) to explore the fictional Demo in Microsoft 365 Excel for Windows. For real games, use `outputs/NBA_Q1_Estimator_DAILY.xlsx`. Both workbooks are macro-free. The [methodology](METHODOLOGY.md#q1-points-estimator-v10) defines every model, metric and the promotion gate, and lists the limitations.

## Try the Demo

1. Open `excel/NBA_Q1_Estimator_v1.0.xlsx`. **Guide** summarises the daily routine. Open **Q1 Forecasts**: it opens on **2026-01-15**. SYNTH-01 has flags 1 and 0, a Q1 total line in tier B that won and a home line in PASS that lost. The total line was tier A under the previous pricing method; its EV robust is lower. SYNTH-04 has no flags, so its whole-number total line stays in PASS even though its EV robust reaches tier A. Scroll right past **Actual Q1** to the **Challenger (shadow)** columns.
2. Choose **2026-01-16** in **NBA date** for an input recorded after tipoff, and **2026-01-17** for an away line in PASS, tier B under the previous method, whose Q1 score is held back by a disagreement between the two sources.
3. Open **Q1 Scenarios**. Choose **B0+offsets** or **Challenger** in **Model** to see each model's 3×3 grid of every flag pair. Below are the ladder and the core players of the selected game.
4. Open **Q1 Model Comparison**. The gate table shows `Insufficient games`: two shared games are far from the 300 required. Every flag, line, player, model and result in the Demo is fictional.

## Set up the private workbook

1. Save and close Excel. Update the checkout and reinstall the project with the ensemble dependencies.

   ```powershell
   .\.venv\Scripts\python.exe -m pip install -e ".[ensemble]"
   ```

2. Double-click `update_forecasts.cmd` and run `9` **Backup Database**. The first Daily Update of this version also creates a verified `pre_q1v1` backup of the journal in `data/backups/`. Keep both. Earlier code does not open the migrated journal, so going back means restoring that backup.
3. Run `16` **Fit Q1 Model** if no Q1 model is registered yet, then `17` **Train Q1 Challenger**. Each registers a checksummed model in the `q1_models` registry family.
4. Build the Q1 workbook. If your full-game workbook still has the v4.2 Q1 sheets, build from it: your Q1 settings, flags, lines and notes carry over. The builder opens the template read-only, never changes it and writes a new file.

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\excel\build_excel_q1.ps1 `
     -TemplatePath outputs\NBA_Win_Estimator_V41_DAILY.xlsx `
     -OutputPath outputs\NBA_Q1_Estimator_DAILY.xlsx -DataDirectory data
   ```

   Without `-TemplatePath`, the builder starts with the default settings and no typed inputs. A saved Q1 workbook can also serve as the template.

5. If your full-game workbook has the v4.2 Q1 sheets, rebuild it without them and keep the old file under a new name. The launcher skips the old file by its name and by its layout.

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\excel\build_excel_v41.ps1 `
     -TemplatePath outputs\NBA_Win_Estimator_V41_DAILY.xlsx `
     -OutputPath outputs\NBA_Win_Estimator_V41_DAILY_rebuilt.xlsx -DataDirectory data
   Rename-Item outputs\NBA_Win_Estimator_V41_DAILY.xlsx NBA_Win_Estimator_V41_with_Q1_v42.xlsx
   Rename-Item outputs\NBA_Win_Estimator_V41_DAILY_rebuilt.xlsx NBA_Win_Estimator_V41_DAILY.xlsx
   ```

6. Check which workbooks the launcher will refresh, then run `1` **Daily Update**.

   ```powershell
   .\update_forecasts.ps1 -ListWorkbooks
   ```

## Daily routine

1. Save and close both workbooks. Double-click `update_forecasts.cmd` and press Enter for `1` **Daily Update**. It issues B0, B0 + offsets and Challenger forecasts at the same moment, imports typed Q1 inputs, records Q1 finals and refreshes every recognised workbook.
2. Open the Q1 workbook. In **Q1 Inputs**, enter the flags and any Q1 lines for the games you follow (next section).
3. Save and close Excel. Run `15` **Import Q1 Inputs**, or wait for the next Daily Update. Both re-issue B0 + offsets and the Challenger with your flags.
4. Reopen the workbook and read **Q1 Forecasts**.

Run `16` **Fit Q1 Model** and `17` **Train Q1 Challenger** again after each new ensemble version or a Champion change.

## Enter flags and Q1 lines

1. After Daily Update, open **Q1 Inputs**. **Home Core Players** and **Away Core Players** list each team's five core players: the top five by minutes over its last 10 earlier games. Count how many of them will miss the game and type `0`, `1` or `2+` in **Home Missing Core** and **Away Missing Core**.
2. Optionally type the bookmaker's **Q1 Total Line**, **Home Q1 Line** and **Away Q1 Line**, for example `55.5` or `27.5`. **Notes** is optional. The other columns are protected.
3. Save and close Excel. Run `15` **Import Q1 Inputs**. The next Daily Update imports typed inputs as well, after issuing that day's forecasts.
4. Reopen the workbook. **Status** shows the stored revision, the flag status and each line's tier, for example `Stored r1: flags 1/0 confirmed; total A, home PASS`.

**Q1 Inputs** lists the games of the current NBA date, by tipoff. NBA dates are US Eastern game dates, so a 23:00 and a 01:00 Polish-time game of the same slate stay together. Games of earlier NBA dates leave the sheet; their inputs stay in **Q1 Journal**. To enter inputs for tomorrow's games, run Daily Update for that date once today's games have finished, for example `.\update_forecasts.ps1 -GameDate 2026-12-21`. Inputs typed but never imported for a game that leaves the sheet stay, marked as an issue, until you clear them.

Enter flags and lines before tipoff. Each change to a flag or line is a new revision, and the newest valid one before tipoff is evaluated. Clearing a cell does not delete a stored value, and a changed note alone adds no revision. A blank flag counts as unknown for pricing: with **Q1 require confirmed flags** On, every line of that game stays in PASS. Both B0 + offsets and the Challenger treat a blank flag as 0.

| What you see | Meaning |
| --- | --- |
| Amber flag or line | The typed value differs from the stored one. Import it, or restore the stored value. |
| Red **Status** starting with `Issue:` | The import rejected this row. Read the message, correct the row and import again. |
| `No Q1 inputs stored` | Nothing has been imported for this game. |
| `Late input stored (rN)` | The latest input arrived at or after tipoff. It is kept but excluded. |

## Read the Q1 sheets

**Q1 Forecasts** shows one row per game for the date chosen in **NBA date**. The bands are the flags, **B0**, **B0 + offsets**, one block for each line (line, edge, edge vs fair, P(over), P(push), side, EV, EV robust, min odds, fair line, bias used, bias SD, tier and result), the actual Q1 score, the **Challenger (shadow)** forecast with its edge against each typed line, and the sources and versions. **Active Q1 model** names the model that priced the lines. Edge is the priced forecast minus the line, and edge vs fair the fair line minus the line. **Signal status** is amber for `Stale team box scores`. **Pricing method** is `Robust bias v1`, or `Calibration median` for a line priced before robust pricing. **Bias note** appears when the season prior was used alone. **Flags** is amber when it is `partial` or `unconfirmed`. **Source** is `fallback_v3` when the ensemble was unavailable and B0 scaled the Champion's points.

Tier A needs EV robust of at least 5% and tier B at least 2%. While B0 is active, a line with both flags entered is priced from B0 + offsets, and otherwise from B0. Change the default odds, thresholds and the confirmed-flag rule in **Q1 Control Panel** under **Pricing settings**. Changes apply to inputs imported afterwards.

P(over), EV and the fair line average over the uncertain bias of the pricing model, actual minus forecast. **Bias used** is its estimate and **Bias SD** its uncertainty. The estimate combines the drift of the error between seasons with the median error of the last 30 NBA dates. **EV robust** is the lower EV of the chosen side at the two ends of the bias interval, so a line reaches a tier only if it holds for every plausible bias. Two settings under **Pricing settings** control the bias. **Q1 bias minimum games** (default 30) is the number of settled games needed before the recent errors count. **Q1 bias credible level** (default 90%) is the width of the interval. The [methodology](METHODOLOGY.md#line-pricing-under-an-uncertain-bias) gives the formulas. An unchanged line priced before robust pricing is priced again at the next import, before tipoff, as a revision with reason `repriced`.

### How to read one priced Q1 line

Take a Q1 total line of 54.5 with odds of 1.85 on both sides.

1. **P(over)** is the chance that the Q1 total ends above 54.5. It starts from the priced forecast plus **Bias used**, the points by which recent and past Q1 scores have tended to differ from that forecast. It then spreads the outcome as wide as past Q1 errors, and averages over the uncertainty in the bias, shown as **Bias SD**. P(under) is the rest, apart from a push on a whole-number line.
2. **Fair line** is the Q1 total at which over and under are equally likely under this pricing. **Edge vs fair** is how far your line is from it.
3. **Min odds** is the lowest price at which the chosen side breaks even: 1 / P on a .5 line, for example 1 / 0.57 = 1.75.
4. **EV** is the average profit per unit stake at the recorded odds, for example 0.57 × 1.85 − 1 = +5.5%. **EV robust** repeats it with the bias fixed at the less favourable end of its interval, and sets the tier. A price that depends on a lucky bias stays PASS.
5. The model knows only the missing-core flags you enter. It has no other injury, rest or lineup information, while the market does. A large edge often means the market knows something the model does not.

**Q1 Scenarios** shows, for the fixture chosen in **Next fixture** and the model chosen in **Model**, the home, away and total forecasts for every combination of 0, 1 and 2+ missing core players. The stored flags are highlighted. Below are the ladder of lines from 3 points under to 3 points over the rounded fair line, for reference only, and the core players with their minutes.

**Q1 Journal** lists every stored revision, newest first, with its frozen prices, the Q1 score, result and profit, and the evaluation note.

**Q1 Evaluation** has three tables, linked from row 4:

- **Point errors** compare B0 and B0 + offsets with the Q1 score: MAE, RMSE, MSE and mean signed error (actual minus forecast) for the total, the team scores pooled, home and away. The flag groups are `All`, `0/0`, `Any absence` and `Unconfirmed`, where unconfirmed means not both flags entered.
- **Typed lines** give hit rate with a Wilson 95% interval, profit, ROI, Brier score and log loss by window, market, flag group and tier. Read the rows with **Method** `As recorded`, which grade each line as it was priced. The `Robust bias v1` and `Calibration median` rows grade both pricing methods on the same lines.

In both tables, rows with **Data** `Fresh` are the headline. Forecasts built on stale team box scores are left out of them, counted beside them and summarized in rows with **Data** `Stale`. The model comparison and the gate leave such games out as well and report how many.
- **Q1 finals and conflicts** list each game's Q1 score by source and its status: `Confirmed` when BALLDONTLIE and ESPN agree, `BALLDONTLIE only` or `ESPN only`, `Resolved (…)` after a decision, `Open conflict`, `Final score pending` or `Not counted: the quarter scores belong to another final score`. The last one appears when a typed final was chosen in a conflict: the quarter scores of the other final then count for nothing, and the Q1 lines of that game stay without a result.

Read the sample counts first. Amber counts mark fewer than 30 games, and the **Sample note** marks rolling windows that are not yet full.

## Against historical market lines

Q1 lines have not been tested against historical market lines: the historical dataset has Q1 scores but no Q1 lines. B0 scales the full-game ensemble, so the full-game result matters here.

A research benchmark compared the models with historical bookmaker lines of unknown timing from Kaggle dataset A. The [benchmark protocol](MARKET_BENCHMARK_PROTOCOL.md) gives the method.

- **Accuracy.** In the 2025–26 regular season (1,222 games), the ensemble was less accurate than the line: its mean absolute error was 15.09 points on the full-game total, against 14.58 for the line, and 11.45 points on the home margin, against 10.83.
- **Tiers.** The full-game v4.1 tiers showed no edge. At an assumed price of 1.91, the 625 tier A and B total lines under the robust bias rule won 48.3% of settled bets, for a return of −7.7% of stakes. Breaking even needs 52.4%.

**Tiers are model assessments, not betting signals**, for Q1 lines as for full-game lines. Read a Q1 tier as the model's view of a line, which **Q1 Evaluation** keeps measuring, not as a reason to bet. The [v4.1 guide](USER_GUIDE_V41.md#against-historical-market-lines) gives the full result.

## Compare the models and change the active model

**Q1 Model Comparison** scores B0, B0 + offsets, the Challenger and your typed lines on common prospective games: a Q1 score has been accepted and all three forecasts were issued before tipoff. Run `18` **Evaluate Q1 Models** to refresh it. Daily Update refreshes it too.

The **Non-inferiority gate** table checks whether a Challenger may replace the active model. The test is not whether the Challenger is better. It asks whether the Challenger is worse by no more than a small margin **M**:

- at least **N** shared settled games after the Challenger's training cutoff, all flags pooled, spread over at least 8 two-week calendar blocks;
- for both mean team Q1 MAE and Q1 total MAE, the upper bound of the 95% block-bootstrap interval of the difference (Challenger minus active model) is below +M points.

Set N (default 300, a whole number from 100 to 5000) and M (default 0.05, from 0.01 to 0.50 points) in **Q1 Control Panel**. At a typical schedule the gate needs about 16 weeks of games. Until then it reports `Insufficient games` or `Insufficient blocks` with the counts so far.

To change the active model, choose the Challenger in **Q1 selected model**, type a **Q1 operation reason**, save and close Excel, run `19` **Change Active Q1 Model** and type `CONFIRM` when asked. The operation checks the gate again and stops if it does not pass. Choose `ROLLBACK` instead to restore the previous Q1 model. **Model Registry** shows each model's status: `Q1 Champion`, `Q1 challenger (shadow)`, `B0 (not active)`, `Superseded` or `Unavailable`.

## Resolve a Q1 score conflict

When the sources disagree, the game's Q1 lines stay pending and **Q1 Control Panel** shows the count. Copy the **Conflict ID** from **Q1 finals and conflicts** in **Q1 Evaluation** to **Q1 conflict ID** in **Q1 Control Panel**. Choose **Q1 conflict preference**, BALLDONTLIE or ESPN, type a **Q1 operation reason**, save, close Excel and run `10` **Resolve Result Conflict**. Clear **Q1 conflict ID** afterwards, because a filled ID makes operation `10` resolve the Q1 conflict instead of a full-game one.

## Which workbooks the launcher refreshes

The launcher looks at the top level of `outputs/` and recognises each workbook by its sheets. It never refreshes the published workbooks in `excel/`, and it never looks into subfolders such as `outputs/backups/`.

- Inputs are read from two workbooks only. The **primary full-game workbook** is the newest of V41, V40 and v3.2. The **Q1 workbook** is the one with the Q1 Points Estimator layout. Any other full-game workbook is refreshed for viewing only.
- `1` **Daily Update**, `2` **Import Manual Results**, `3` **Force API Refresh**, `4` **Full Data Refresh**, `5` **Rebuild Team Ratings** and `10` **Resolve Result Conflict** refresh every enabled workbook, the two input workbooks first.
- The Q1 operations `15` to `19` refresh the Q1 workbook only. The other full-game operations refresh the primary workbook only, and `11` **Check API Key** refreshes none.
- Workbooks with the v4.2 layout, archived v3 and v3.1 workbooks, unrecognised files and files named `*_before_*` or `*_with_Q1_v42*` are skipped. A workbook other than the two input workbooks that is open in Excel is skipped with a note. One failed refresh does not stop the others, but the launcher reports the failure and exits with an error at the end.

After each operation the launcher prints one line per workbook: `Refreshed`, `Skipped` or `Failed`, the file, its layout, the refresh script or the reason, and the seconds taken. To see the plan without running anything, use:

```powershell
.\update_forecasts.ps1 -ListWorkbooks                      # the plan for Daily Update
.\update_forecasts.ps1 -ListWorkbooks -Operation train-q1  # the plan for another operation
```

To leave a workbook out, copy `launcher_workbooks.example.json` to `launcher_workbooks.json` in the project folder and list it with `"enabled": false`. Entries are bare file names in `outputs/`. Without the file, or for a workbook it does not list, every recognised workbook is enabled. If two enabled workbooks share the newest layout, the launcher stops and names both; disable one or pass `-WorkbookPath`. `-Q1WorkbookPath` selects the Q1 workbook in the same way.

## Files and troubleshooting

| File or directory | Purpose |
| --- | --- |
| `outputs/NBA_Q1_Estimator_DAILY.xlsx` | Private Q1 workbook. |
| `excel/NBA_Q1_Estimator_v1.0.xlsx` | Public workbook with fictional Q1 data. |
| `launcher_workbooks.json` | Optional, private list of workbooks to leave out. See `launcher_workbooks.example.json`. |
| `data/exports/current/forecast_ledger.sqlite3` | Journal, with the append-only `q1_model_forecasts` table from schema 4. |
| `data/exports/current/q1_*.csv` | Q1 forecasts, journal, evaluations, results, fixtures, issues, scenarios, ladder, core players, model comparison, promotion gate, registry and status. |
| `data/models/v32/artifacts/q1-b0-*.json`, `q1-ridge-*.json` | Registered B0 models and Challengers, listed under `q1_models` in `registry.json`. |
| `data/q1/` | ESPN player-box snapshots used for the core players and both fits. |
| `data/backups/` | Verified backups, including the `pre_q1v1` journal copy. |
| `outputs/backups/` | The copy of a workbook kept when a refresh added the robust pricing layout. |

- **No Q1 forecasts yet**: run `16` **Fit Q1 Model** and `17` **Train Q1 Challenger** once, then Daily Update. A model applies from the day after its training cutoff.
- **Import Q1 Inputs needs the Q1 Points Estimator workbook**: build `outputs/NBA_Q1_Estimator_DAILY.xlsx` as described above, or pass `-Q1WorkbookPath`.
- **Refit the Q1 model for &lt;version&gt;**: the forecast's base model differs from the one the B0 residuals were measured on. Run `16` **Fit Q1 Model**, then Daily Update before tipoff.
- **Stale team box scores**: the box-score release had not reached the latest completed NBA date when the forecast was issued. **Team Box Score Freshness** in **Q1 Control Panel** names the missing date, and **Q1 Inputs With Stale Forecasts** counts the affected games. Their lines stay in PASS until a later Daily Update has the box scores and the next import prices them.
- **Robust pricing layout added**: the first refresh of a Q1 workbook saved before robust pricing builds it again in the new layout. Settings, flags, lines and notes carry over. The previous file is kept in a `backups` folder beside the workbook, for example `outputs\backups\NBA_Q1_Estimator_DAILY_before_robust_pricing_20261221T090000Z.xlsx`. Delete it once the new layout works for you.
- **No eligible Q1 forecast**: no Q1 forecast was issued before the input was recorded. Run Daily Update before tipoff and import again.
- **Q1 forecasts cover regular-season games at a home venue only**: play-in, playoff, NBA Cup championship and neutral-site games have no Q1 forecast.
- **Q1 settings** errors: correct the values under **Pricing settings** in **Q1 Control Panel**. Blank cells use the defaults. A settings error stops the Q1 import but not the rest of Daily Update.
- **Core-player lists** show an older date when the player boxes could not be refreshed. **Core Lists Through NBA Date** in **Q1 Control Panel** shows the last box-score date used.
- **Challenger columns are blank**: no Challenger is registered for that date, or it had no pregame features for the game. Run `17` **Train Q1 Challenger**, then Daily Update.
- **Invalid gate settings**: correct N or M in **Q1 Control Panel**. An invalid value stops only operations `18` and `19`.
- **Two enabled … workbooks** or **launcher_workbooks.json is not valid**: follow the message; nothing ran.
- **v4.2 layout with Q1 sheets**: the launcher no longer refreshes a full-game workbook that still has the Q1 sheets. Rebuild it as described in step 5 above.

For full-game workbooks, see the [v4.1 user guide](USER_GUIDE_V41.md). For setup and refresh problems, use the [shared troubleshooting guide](USER_GUIDE.md#troubleshooting).
