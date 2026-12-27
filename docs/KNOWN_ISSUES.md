# Legacy workbook findings

The read-only v2 audit counted 61 worksheets, including three hidden sheets, 47 Excel tables, 4,244 formula cells, 74 connection definitions, 42 query tables, and 72 Power Query definitions. The workbook contains a data model and 16 pivot tables.

## Formulas and inputs

| Area | Finding |
| --- | --- |
| Point margin | The 803 complete game rows from October 21, 2025 through February 10, 2026 store an absolute margin of victory. Its population standard deviation is 9.4217 points. The signed Team A minus Team B margin has a population standard deviation of 15.4641 points. Team A is the designated home or neutral side in the source transformation. These are descriptive statistics for the saved sample. |
| `Calc!Y2:Y15` | Parentheses apply the weight denominator to only one term in the intended inverse-weighted mean. Empty inputs in some rows produce division errors in the calculation and its downstream summaries. |
| `ATS Data!F2:G10` | Formulas select the home split for the away team. The lookup needs the away split and an explicit missing-match outcome. |
| Saved formula errors | The original package contains 384 `#REF!`, 375 `#DIV/0!`, and 104 `#N/A` values. These counts describe the stored results. |
| Probability and identity | The workbook uses raw strength factors, normalized probabilities, odds, and multiple missing-value defaults. Wildcard name matching can obscure the identity of a team. |
| Historical inputs | The three legacy methods depend on standings, power ratings, efficiency splits, and scoring samples. A fair historical comparison requires dated snapshots or a reconstruction from games played before the cutoff. |

The archived prediction logs contain 24 ATS hits and 21 points hits in 34 rows. The timing and selection of those rows remain unverified. One shared pivot cache contains the same 34 logged observations.

## Reproduced calculations

`nba_win_estimator.legacy` reproduces the audited formulas for the three original methods on resolved inputs. It also exposes a corrected margin and dispersion, the corrected weighted mean, and an exact ATS lookup by team, venue, and role. Desktop Excel and Python agreed on 29 synthetic comparisons. Historical coverage for the original methods depends on dated snapshots of their required inputs.

## Excel integration status

This section describes the archived workbooks of v3 to v4.9.1. Nothing reads or refreshes them since v5.0.0. [Archive](../excel/archive/README.md)

The public workbook uses eight sheets with five visible tabs. Desktop Excel recalculated the dashboard and refreshed its local CSV query using a synthetic file. Forecasts agreed with Python, including a missing predictor and a genuine zero.

The private build keeps the 61 legacy sheets hidden. It retains all 72 legacy Power Queries, 74 connections, 47 tables, 16 pivot tables, and four data model tables. The corrected weighted mean and its deviation return a blank for missing inputs. The away ATS lookup uses the away favorite or away underdog split and preserves numeric zero.

The archived sheets have 839 saved formula errors after the targeted corrections, including 384 `#REF!` values. Excel excludes 72 legacy connections from **Refresh All**. Two internal PowerPivot connections keep their Excel settings. External legacy refresh remains unverified. For replay, refresh only **V3ForecastArchive** in **Data → Queries & Connections**. [Excel connection types](https://learn.microsoft.com/en-us/office/vba/api/excel.xlconnectiontype)
