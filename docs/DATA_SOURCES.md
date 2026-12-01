# Data sources

## Historical game results

The selected source is FiveThirtyEight's NBA Elo game file, republished by Item Response Warehouse from an Internet Archive capture dated March 6, 2025. The IRW table documents the scores, game date, venue indicator, playoff indicator, and season. The published table and the original data repository identify CC BY 4.0 as the data license. [IRW table and download](https://itemresponsewarehouse.org/tables/fivethirtyeight_nba_1946_2023/) · [FiveThirtyEight NBA forecast data](https://github.com/fivethirtyeight/data/tree/master/nba-forecasts) · [Publisher's license notice](https://github.com/fivethirtyeight/data#readme) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)

The input is pinned to the table in `irw_competitions` v7.2. The local import verified the five seasons below, including the regular-season game counts and date range for each season. Spot checks matched the two games on October 16, 2018 and the final on June 12, 2023 to the league's game pages. [BOS–PHI](https://www.nba.com/game/phi-vs-bos-0021800001) · [GSW–OKC](https://www.nba.com/game/okc-vs-gsw-0021800002/play-by-play) · [2023 NBA Finals Game 5](https://www.nba.com/game/mia-vs-undefined-0042200405)

| Season | Regular season | Play-in | Playoffs |
| --- | ---: | ---: | ---: |
| 2018–19 | 1,230 | 0 | 82 |
| 2019–20 | 1,059 | 1 | 83 |
| 2020–21 | 1,080 | 6 | 85 |
| 2021–22 | 1,230 | 6 | 87 |
| 2022–23 | 1,230 | 6 | 84 |
| Total | 5,829 | 19 | 421 |

The archive retrieved on December 1, 2026 has SHA-256 `46814d80064bf7f7a80eb809b04a8d182cf4c6f53ab9c09f96f14e0e44fa625f`. Downloaded snapshots, checksums, and processed games are stored locally under `data/`. The public CSV endpoint returned a full-file response to a range request. Rerunning the import reuses a verified cached snapshot or restarts the single download when needed.

## Interpretation

- The source supplies a designated home side and identifies neutral sites. The imported seasons include 180 neutral games, with 96 in the regular season. Dates arrive as epoch-day timestamps. Use the decoded calendar date for date-grouped features and keep tipoff and final-observation times missing.
- The available observations support score-based pregame features and Elo. Offensive rating, defensive rating, and pace require additional verified inputs.
- The archive supports historical replay through its documented cutoff. A current matchup requires recent results from a permitted source and a known forecast date.

## Reference and legacy data

Use official NBA schedules and game pages to spot-check recorded dates and outcomes. The NBA Stats FAQ describes NBA.com/Stats as a viewing service and restricts data downloads for academic and personal use. Review the terms of a proposed box-score source before adding an adapter. [NBA Stats FAQ](https://www.nba.com/stats/help/faq) · [NBA Terms of Use](https://www.nba.com/termsofuse)

The local legacy workbook includes cached results and historic Power Query connections from several sources. Use the workbook for the structural and formula audit. The historical evaluation uses the separately published archive above.
