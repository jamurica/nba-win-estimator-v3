# NBA Win Estimator v4.0 user guide

Use the [public v4.0 workbook](../excel/NBA_Win_Estimator_v4.0.xlsx) to explore Demo in Microsoft 365 Excel for Windows. For real games, open `outputs/NBA_Win_Estimator_V40_DAILY.xlsx` after running the launcher. Both workbooks are macro-free. The [v3.2 user guide](USER_GUIDE.md) covers the shared journal, rating tracker, manual results, and Power Query controls.

## First use

### Try the Demo

1. Open `excel/NBA_Win_Estimator_v4.0.xlsx`. Go to **Ensemble Forecast** to see a fictional fixture, the Champion, M1–M4, and the combined projection.
2. Use **Choose matchup** to return to the **Game Inputs** selection. Keep the source mode on **Demo** while exploring the bundled files.
3. Open **Model Comparison**. Filter **Cohort** and **Phase** to compare variants on identical example fixtures. All bundled forecasts and scores are fictional.

### Prepare a private workbook once

1. Set up Python, the frozen v3 fit, the local data cache, and the Free BALLDONTLIE key as described in the [v3.2 setup](USER_GUIDE.md#first-use). With the basic environment in place, run the ensemble dependency installation from the repository folder.

   ```powershell
   .\.venv\Scripts\python.exe -m pip install -e ".[ensemble]"
   ```

2. Save and close Excel. Run **Daily Update** if the local BALLDONTLIE cache is empty. Build a new private workbook bound to the local exports.

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\excel\build_excel_v40.ps1 `
     -OutputPath outputs\NBA_Win_Estimator_V40_DAILY.xlsx -DataDirectory data
   ```

   To carry forward saved v3.2 inputs and settings from the same data directory, add `-TemplatePath outputs\NBA_Win_Estimator_DAILY.xlsx`. The builder creates a new file. Pick an unused output path if you are preserving an earlier v4 workbook.

3. Double-click `update_forecasts.cmd` and choose `11` **Check API Key** to verify setup without printing the key. Run `12` **Train Ensemble Candidate** when the history is ready. Initial training uses the fixed historical protocol and saves the ensemble candidate locally. The first run downloads the seasonal files.

## Daily forecasts

1. Save and close `outputs/NBA_Win_Estimator_V40_DAILY.xlsx`. Double-click `update_forecasts.cmd`. Press Enter to run `1` **Daily Update**.
2. Check the launcher result, then reopen the workbook. Use **Control Panel** to check the latest API update, the NBA date of the team box scores, the number of NBA API requests, and the ensemble status. **Daily Forecasts** and **Dashboard** show the production projections.
3. Set **Game Inputs → B8** to **Current Forecast**. Select the game in **B9**. The NBA date is Eastern Time. A tipoff at 8 p.m. Eastern in winter is at 2 a.m. on the following date in Poland.
4. Open **Ensemble Forecast**. Read the projected points in **Home** and **Away**. **Margin** is home points minus away points, and **Total** adds the two scores. The weight columns show each model's share of the ensemble margin and total. **Home Win** is the probability of a home win. The interval rows show the expected spread of possible scores, margins and totals at two coverage levels.
5. If the ensemble row shows **Unavailable**, read the reason and the latest team box-score date. The **Champion** row supplies the fallback projection. M1, M2 or M4 may still be available as individual shadows. The program preserves the trained weights.
6. After games finish, run `1` again. **Forecast Journal** retains the original timestamps and projections beside the final scores. **Model Comparison** updates the matched, settled sample.

![Excel-rendered Ensemble Forecast showing fictional scores, weights and prediction intervals](user-guide-assets/ensemble-forecast.png)

## Read Model Comparison

Choose one cohort and phase. Compare rows with the same **Common games** and **Common coverage**. The retrospective rows are replays computed from earlier-date game features. The prospective rows come from forecasts that the journal recorded before tipoff. **Common games** counts the matched fixtures for the comparison. **Model games** counts the qualifying fixtures for one variant. **Common coverage** divides the matched sample by the eligible fixtures. Use the same cohort for any ranking.

Lower score MAE or RMSE indicates smaller point errors. Smaller Log Loss and Brier Score are better for probabilities. Compare interval coverage with its nominal level. When the prospective sample is small, the workbook can show missing or unstable metrics. Inspect sample counts first.

![Excel-rendered Model Comparison with fictional retrospective and prospective example rows](user-guide-assets/model-comparison.png)

## Train and evaluate an ensemble candidate

| Launcher action | When to use it | What to check |
| --- | --- | --- |
| `12` **Train Ensemble Candidate** | Run the fixed experiment once or fit a later candidate with the newest verified games. In **Control Panel**, expanding or rolling settings apply to later fits. Rolling requires a window of 2–8 seasons. | The candidate ID appears in **Model Registry**. Parameters and reports are private. Daily Update uses the newest verified ensemble artifact as a shadow. |
| `13` **Evaluate Ensemble Models** | Refresh the existing retrospective comparison and score the finalized common journal fixtures. Uses local files. | **Model Comparison** displays the appropriate cohort and current sample counts. |
| `6` **Train New Model** and `7` **Evaluate Models** | Use the inherited v3.2 Ridge refit and team-strength study. | Read their validation and comparison outputs as explained in the v3.2 guide. |
| `8` **Change Active Model** | Manage verified production models under the v3.2 promotion rules. To return to an earlier ensemble shadow, enter `ROLLBACK SHADOW` in **Model ID**, enter a reason, save, and confirm the operation. | **Active Model** shows the Champion. The next daily update uses the preceding ensemble candidate or pauses shadow forecasts if no predecessor is available. |
| `9` **Backup Database** | Preserve the journal and the registered parameters before maintenance. | A verified backup and checksum receipt appear under `data/backups/`. |

## Files and troubleshooting

| File or directory | Purpose |
| --- | --- |
| `outputs/NBA_Win_Estimator_V40_DAILY.xlsx` | Private daily workbook selected by the launcher when it exists. |
| `outputs/NBA_Win_Estimator_DAILY.xlsx` | Original v3.2 daily workbook. The launcher can use it when the v4 file is absent. |
| `excel/NBA_Win_Estimator_v4.0.xlsx` | Public workbook with fictional Demo data. |
| `data/exports/current/forecast_ledger.sqlite3` | Shared local forecast journal, fixture observations, and result revisions. |
| `data/exports/current/ensemble_*.csv` | Locally generated ensemble status, forecasts and comparison tables. |
| `data/models/v32/` | Shared registry, verified v4 and Ridge artifacts, and approval history. |
| `data/v40/` and `data/exports/v40/` | Team box-score snapshots, checksums, and versioned research reports. |

For setup problems, use the [shared troubleshooting guide](USER_GUIDE.md#troubleshooting). If the new tabs stay empty after setup, check the candidate status, run **Daily Update** while the workbook is closed, and open the v4 file in `outputs/`. Power Query **Refresh All** reads existing local exports. The launcher fetches the provider data and generates new forecasts. If SportsDataverse lags, check the NBA date on **Ensemble Forecast** and the fixture-specific status before using the box-score projections.
