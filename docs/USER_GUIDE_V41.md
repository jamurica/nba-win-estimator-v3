# NBA Win Estimator v4.1 user guide

v4.1 adds a market totals (over/under) evaluation to the v4.0 workbook. You type the bookmaker's main total line for a game. The ensemble then gives the probability of over, under and push, the expected value at a default price, and a provisional tier. After the game, the line is settled against the final score. The tiers are hypotheses that the workbook measures over time. They are not betting advice.

First-quarter (Q1) points have their own workbook, the Q1 Points Estimator. Its forecasts, flags, lines and settings are no longer part of the v4.1 workbook. See the [Q1 user guide](USER_GUIDE_Q1.md), which also explains how to move a workbook with the v4.2 Q1 sheets to the new layout.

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

5. Run `1` **Daily Update**. The launcher reads inputs from the v4.1 workbook when it exists, and from the v4.0 workbook otherwise. **Market Lines** now lists the games of the current NBA date. Daily Update also refreshes the other recognised workbooks in `outputs/` for viewing. Run `.\update_forecasts.ps1 -ListWorkbooks` to see which. [Which workbooks the launcher refreshes](USER_GUIDE_Q1.md#which-workbooks-the-launcher-refreshes)

## Enter lines each day

1. After **Daily Update**, open the v4.1 workbook and go to **Market Lines**. Type the main total line for each game you follow in **Market Total Line**, for example `221.5`. Use the bookmaker's main line, not an alternative line. **Notes** is optional. The other columns are protected.
2. Save and close Excel. Run `14` **Import Market Lines**. The next **Daily Update** imports typed lines as well, after issuing that day's forecasts.
3. Reopen the workbook. **Stored Line** shows the recorded line and **Status** shows the revision, tier and later the result, for example `Stored r1: A` or `Stored r2: B, WIN`.

**Market Lines** lists the games of the current NBA date, by tipoff. NBA dates are US Eastern game dates, so a 23:00 and a 01:00 Polish-time game of the same slate stay together. Games of earlier NBA dates leave the sheet; their lines stay in **Market Journal**. To enter lines for tomorrow's games, run Daily Update for that date once today's games have finished, for example `.\update_forecasts.ps1 -GameDate 2026-12-21`. A line typed but never imported for a game that leaves the sheet stays, marked as an issue, until you clear it.

Enter lines before tipoff. A line recorded at or after tipoff is stored as late and is never evaluated. To correct a line, type the new value and import again. The journal keeps every revision, and the newest valid one before tipoff is evaluated. Clearing a cell does not delete a stored line.

| What you see | Meaning |
| --- | --- |
| Amber **Market Total Line** | The typed line differs from the stored line. Import it, or restore the stored value. |
| Red **Status** starting with `Issue:` | The import rejected this row. Read the message, correct the line and import again. |
| `No line stored` | No line has been imported for this game. |
| `Late line stored (rN)` | The latest line arrived at or after tipoff. It is kept but excluded. |

## Read the market block

**Daily Ensemble Forecasts** shows the market columns from BB onwards, beside the frozen matchup columns.

| Column | Meaning |
| --- | --- |
| **Line** | The evaluated stored line, or the newest stored line when none qualifies. |
| **Edge** | Ensemble total minus the line, in points. |
| **Edge vs fair** | Fair line minus the line, in points. |
| **P(over)** | Probability that the final total is above the line, averaged over the uncertain bias. |
| **Side** | OVER or UNDER, the side with the higher expected value. |
| **EV** | Expected profit per unit stake at the recorded odds, averaged over the uncertain bias. A push returns the stake. |
| **EV robust** | The lower EV of the chosen side at the two ends of the bias interval. It sets the tier. |
| **Min odds** | Break-even decimal odds for the chosen side. |
| **Fair line** | The median final total the pricing expects: ensemble total plus the bias and the spread of the calibration errors. |
| **Bias used** | The estimated bias of the ensemble total, actual minus forecast, in points. |
| **Bias SD** | The uncertainty of that estimate, in points. |
| **Range (5 models)** | Largest minus smallest total of the Champion and M1–M4. |
| **Agree (n/5)** | How many of the five models are on the chosen side of the line. Shown only. |
| **Tier** | A (green), B (amber) or PASS (grey). |
| **Result** | WIN (green), LOSS (red) or PUSH after the final score. |
| **Signal status** | `Priced`, `Late line`, `Stale team box scores` (amber), `No eligible ensemble forecast`, `Ensemble artifact unavailable` or `Retrain candidate for O/U`. |
| **Pricing method** | `Robust bias v1`, or `Calibration median` for a line priced before robust pricing. |
| **Bias note** | Shown when fewer settled games than **Bias minimum games** were available, so the season prior was used alone. |

Tier A needs EV robust of at least 5% and a five-model range of at most 15 points. Tier B needs EV robust of at least 2%, which includes A-level EV robust with a wider or unknown range. Every other line is PASS. Model disagreement can only lower a tier. Change the default odds and thresholds in **Control Panel** under **Market totals (O/U)**. Changes apply to lines imported afterwards, and earlier revisions keep the values recorded with them.

The bias combines the long-run drift of the forecast error between seasons with the median error of the last 30 NBA dates. Two settings in the same block control it. **Bias minimum games** (default 30) is the number of settled games needed before the recent errors count. **Bias credible level** (default 90%) is the width of the bias interval behind EV robust. The [methodology](METHODOLOGY.md#line-pricing-under-an-uncertain-bias) gives the formulas. An unchanged line that was priced before robust pricing is priced again at the next import, before tipoff, as a revision with reason `repriced`.

### How to read one priced line

Take a line of 221.5 with odds of 1.85 on both sides.

1. **P(over)** is the chance that the final total ends above 221.5. It starts from the ensemble total plus **Bias used**, the points by which recent and past finals have tended to differ from the forecast. It then spreads the outcome as wide as past forecast errors, and averages over the uncertainty in the bias, shown as **Bias SD**. P(under) is the rest, apart from a push on a whole-number line.
2. **Fair line** is the total at which over and under are equally likely under this pricing. **Edge vs fair** is how far your line is from it: a line 3 points below the fair line favours OVER.
3. **Min odds** is the lowest price at which the chosen side breaks even: 1 / P on a .5 line, for example 1 / 0.56 = 1.79. At recorded odds above it, EV is positive.
4. **EV** is the average profit per unit stake at the recorded odds, for example 0.56 × 1.85 − 1 = +3.6%. **EV robust** repeats it with the bias fixed at the less favourable end of its interval. A line reaches a tier only when EV robust clears the threshold, so a price that depends on a lucky bias stays PASS.
5. The model has no injury, rest or lineup information, while the market does. A large edge often means the market knows something the model does not. Check the news before you read it as value.

**Ensemble Forecast** shows the same signal for the selected game from row 31, including P(under), P(push), the recording and paired forecast times in Poland time, EV robust, the bias, the tier reason, and each component's P(over). The ladder below prices lines from 6 points under to 6 points over the rounded fair line. Ladder lines are for reference and are never graded.

## Read Market Journal and Market Evaluation

**Market Journal** lists every stored revision, newest first, with its frozen signal, final total, result and profit. **Used in evaluation** and **Evaluation note** explain which revision counts for a fixture, for example `Superseded by revision 2` or `Recorded at or after tipoff`.

**Market Evaluation** has one row per data status, method, window and segment. Read the rows with **Data** `Fresh` and **Method** `As recorded`: they grade each line as it was priced. Rows with **Data** `Stale` summarize lines paired with a forecast built on stale team box scores, which **Stale excluded** counts beside the headline. Rows with **Method** `Robust bias v1` and `Calibration median` grade both pricing methods on the same lines. **Window** is `all` for every settled line, or `last_30`, `last_100` or `last_300` for the most recent settled lines by tipoff. **Segment** is `All lines`, `A`, `B`, `A+B` or `PASS`. Read **Settled** first. **Sample note** marks rows with fewer than 30 settled lines and rolling windows that are not yet full, and the hit rate's Wilson 95% interval shows how wide the uncertainty remains. ROI divides profit by wins plus losses. The point columns compare the ensemble and the line with the final total on the same games. Brier score and log loss compare P(over) with a 50% baseline. The calibration table appears from 100 settled lines. The retrospective total PIT on the right shows how well the stored residuals fitted earlier seasons; it is a report, not a selection rule.

The model has no injury or lineup information, while the line usually does. Treat a large edge as a prompt to check the news, not as evidence on its own.

## Files and troubleshooting

| File or directory | Purpose |
| --- | --- |
| `outputs/NBA_Win_Estimator_V41_DAILY.xlsx` | Private v4.1 workbook, preferred by the launcher. |
| `excel/NBA_Win_Estimator_v4.1.xlsx` | Public workbook with fictional market lines. |
| `data/exports/current/forecast_ledger.sqlite3` | Journal, now with append-only `market_lines` and `market_signals` tables. |
| `data/exports/current/market_*.csv` | Market journal, evaluation, calibration, fixtures, issues and ladder exports. |
| `data/exports/current/ensemble_total_calibration.csv` | Retrospective total PIT of registered ensemble versions. |
| `data/backups/` | Verified backups, including the `pre_v41` journal copy. |
| `outputs/backups/` | The copy of a workbook kept when a refresh added the robust pricing layout. |

- **Retrain candidate for O/U**: the paired forecast came from a schema-1 artifact. Run `12` **Train Ensemble Candidate**, then **Daily Update**. A later import re-pairs unchanged lines that still lack probabilities, if a new forecast arrives before tipoff.
- **Stale team box scores**: the box-score release had not reached the latest completed NBA date when the paired forecast was issued. **Team Box Score Freshness** in **Control Panel** names the missing date. The line stays in PASS until a later **Daily Update** has the box scores and the next import prices it.
- **Robust pricing layout added**: the first refresh of a workbook saved before robust pricing rebuilds its market query sheets and adds the two bias settings. Typed lines and settings carry over. The previous file is kept in a `backups` folder beside the workbook, for example `outputs\backups\NBA_Win_Estimator_V41_DAILY_before_robust_pricing_20261221T090000Z.xlsx`. Delete it once the new layout works for you.
- **No eligible ensemble forecast**: no ensemble forecast for that game was issued before the line was recorded, for example during a fallback. Run **Daily Update** before tipoff and import again.
- **Ensemble artifact unavailable**: the registered artifact failed its checksum or is missing. Restore it from a backup.
- **Import Market Lines needs the v4.1 workbook**: the launcher found only a v4.0 workbook. Build the v4.1 workbook first.
- **Market settings** errors: correct the values under **Market totals (O/U)** in **Control Panel**. Blank cells use the defaults.
- **This workbook has the v4.2 layout with Q1 sheets**: rebuild it with `build_excel_v41.ps1`, which removes the Q1 sheets, and build the Q1 workbook as described in the [Q1 user guide](USER_GUIDE_Q1.md#set-up-the-private-workbook).

For Q1 messages, see the [Q1 user guide](USER_GUIDE_Q1.md#files-and-troubleshooting). For setup and refresh problems, use the [shared troubleshooting guide](USER_GUIDE.md#troubleshooting).
