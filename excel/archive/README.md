# Archived Excel workbooks

Up to v4.9.1 the project was used through Excel. The launcher read lines, flags, scores and settings from workbooks and refreshed them after each operation through Power Query and desktop Excel. The [local app](../../docs/USER_GUIDE_APP.md) replaced them. Since v5.0.0 no code in this repository reads, opens or refreshes a workbook.

**v4.9.1 (commit `d001f4a`) is the last version that supports these files.** They are kept for reference and do not run from this folder: the scripts expect their old places, the launcher `update_forecasts.ps1` and the module `workbook_input.py` of that version.

## What is here

| Files | What they were |
| --- | --- |
| `NBA_Win_Estimator_v3.xlsx`, `_v3.1`, `_v3.2`, `_v4.0`, `_v4.1` | Demo workbooks of the full-game estimator, with fictional games. They still open in Excel in Demo mode |
| `NBA_Q1_Estimator_v1.0.xlsx` | Demo workbook of the Q1 Points Estimator |
| `build_excel*.ps1` | Built a Demo or private workbook |
| `views_*.ps1`, `queries_*.ps1`, `workbook_v32.ps1` | Sheets and Power Query definitions the builders used |
| `sync_excel_v32.ps1`, `sync_excel_q1.ps1`, `excel_session.ps1` | Refreshed a private workbook and closed Excel afterwards |
| `launcher_workbooks.ps1`, `launcher_workbooks.example.json` | Chose which workbooks a run read and refreshed |
| `update_forecasts.ps1` | The launcher up to v4.9.1. Its behaviour, and what replaced it, is in [docs/LAUNCHER.md](../../docs/LAUNCHER.md) |
| `excel_dashboard.png` | A picture of the v3 dashboard |
| `tests/` | The tests of all of the above, including the `excel_com` tests that drove desktop Excel. They are not part of the test run |

The guides describe the workbooks as they were: [v3.2](../../docs/USER_GUIDE.md), [v4.0](../../docs/USER_GUIDE_V40.md), [v4.1](../../docs/USER_GUIDE_V41.md), [Q1](../../docs/USER_GUIDE_Q1.md).

## Getting the last version with Excel

A separate checkout leaves your current folder as it is:

```powershell
git worktree add ..\nba-excel-v4.9.1 d001f4a
```

The new folder has the workbooks in `excel/`, the scripts and the tests in their old places. It needs its own `.venv` and data. To go back with your real data, follow [Going back to v4.9.1](../../docs/MAINTENANCE_GUIDE.md#going-back-to-v491).

## The older workflows

- **v3** (`NBA_Win_Estimator_v3.xlsx`): a macro-free workbook that applied the fitted v3 parameters with worksheet formulas and replayed the holdout from a local `games.csv`.
- **v3.1**: the first live forecasts from the BALLDONTLIE Free feed, read from `daily_forecasts.csv`.
- **v3.2**: the forecast journal, manual results, Elo tracker, learning monitor and control panel.
- **v4.0, v4.1**: the score ensemble and the market totals evaluation.
- **Q1 v1.0**: first-quarter forecasts, flags and lines in their own workbook.
