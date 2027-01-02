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

## BALLDONTLIE NBA Games for v3.1

The Free Games endpoint supplies final scores, stable NBA team and provider game IDs, an Eastern league date, and lifecycle and tipoff fields. The initial authenticated checks on December 1, 2026 confirmed all eight games on that day's official schedule, seven finals from November 30, and the archived BOS–PHI result on October 18, 2022. The bridge also reconciles both sources across all five 2023 Finals games. [Games endpoint](https://docs.balldontlie.io/#get-all-games) · [NBA schedule for December 1](https://www.nba.com/games?date=2026-12-01)

The Free limit is five requests per minute. Requests use pages of up to 100 with at least 15 seconds between attempts across updater processes. The transport honors a bounded `Retry-After` and resumes verified history downloads. The key stays in the user environment and the request header. Snapshots contain allowed game fields and a manifest with the source, terms, endpoint version, query, extraction times and SHA-256. Store the Games snapshots, exports and journal locally. The provider permits model training and projections subject to its terms, including restrictions on redistributing data as a substitute feed. [Account tiers](https://docs.balldontlie.io/#account-tiers) · [BALLDONTLIE terms](https://www.balldontlie.io/terms.html)

The bridge verified 1,319 games in 2023–24, 1,321 in 2024–25 and 1,322 in 2025–26. Each season has 82 regular games for each franchise, six play-in games, a complete 15-series playoff bracket and one NBA Cup championship. Cup championships update the game state and are excluded from the regular-season evaluation cohort. Known neutral courts come from the league schedule and Cup records. Team-hosted games use the designated venue role except games explicitly designated neutral. [2023–24 schedule](https://pr.nba.com/2023-24-nba-regular-season-schedule/) · [2024–25 schedule](https://www.nba.com/news/2024-25-nba-regular-season-schedule) · [2025–26 officials guide](https://cms.nba.com/wp-content/uploads/sites/4/2025/10/2025-26-NBA-Officials-Guide.pdf#page=4) · [2026–27 schedule](https://www.nba.com/news/2026-27-nba-regular-season-schedule) · [NBA Finals records](https://cdn.nba.com/manage/2026/10/2026-27-NBA-Guide_v2.pdf#page=180)

The Games response has no venue field. The checked calendar records international neutral games and Cup venues, including Las Vegas semifinals through 2025–26. Starting in 2026–27, only the NBA Cup championship among tournament games uses a neutral site. In the 2026–27 season through December 1, the known neutral matches include the explicitly labeled Houston–San Antonio game in Austin and Denver–Indiana in Mexico City. Maintain the calendar and its documented venue exceptions when adding a season. [Cup venue rules](https://pr.nba.com/nba-cup-semifinal-host-sites-coachs-challenge-rules/) · [2023 Cup results](https://www.nba.com/news/nba-in-season-tournament-key-dates-schedule) · [2024 Cup results](https://www.nba.com/news/2024-emirates-nba-cup-tracker) · [2025 Cup records](https://cdn.nba.com/manage/2026/10/2026-27-NBA-Guide_v2.pdf#page=29) · [Austin and Global Games](https://www.nba.com/news/2026-27-schedule-announced) · [NBA Mexico City Game](https://www.nba.com/news/nba-mexico-city-game-2026-everything-to-know)

The latest live window includes a rolling recent-results interval. Past months are cached after the final day has settled. The updater checks the opening slate, known neutral games and the continued presence of every game the journal has seen. For a journaled game that is missing from a newer read of its date it asks `GET /v1/games/<ID>` of the same provider for that one game; the answer and its manifest are kept under `data/cache/balldontlie-nba-v1/lookups`. A value of an unexpected type is dropped from a row, and a row that repeats an ID replaces the earlier one. The provider documents this request as *Get a Specific Game*. It has been tested only against invented answers, not against the provider itself. A first download of an ordinary current-season fixture relies on the provider's coverage. Official NBA pages are used for spot checks.

### Advanced features

Game scores support earlier scoring averages and home/away splits. ORTG, DRTG and Pace require team possessions and playing time or verified team-level advanced stats. Free Games does not provide those inputs. The documented `nba_api` client offers LeagueGameLog, ScheduleLeagueV2, ScoreboardV3 and BoxScoreAdvancedV3. Its MIT license covers the client code. A read-only transport check on December 1, 2026 received a timeout from Stats and HTTP 403 from the CDN. Automated use would require a dependable endpoint and applicable rights from the data provider. [nba_api endpoint guide](https://github.com/swar/nba_api/blob/master/docs/nba_api/stats/endpoint_guide.md) · [NBA Terms of Use](https://www.nba.com/termsofuse)

The local legacy workbook includes cached results and historic Power Query connections from several sources. Use the workbook for the structural and formula audit. The historical evaluation uses the separately published archive above.

## v3.2 cache and exports

Daily Update reuses checked, completed seasons. Its ordinary current-season window includes seven NBA dates and can extend back to fill a gap or recheck an earlier pending fixture. A very recent verified identical request can be reused. Force API Refresh selects an NBA Eastern date range, and Full Data Refresh replaces the provider coverage starting with the 2023–24 season after confirmation. The pinned earlier archive continues to anchor the Elo history. Replacement data must pass validation before the active catalogue changes.

Data status in the app reports the actual HTTP attempts, including retries, and shows the latest verified observation time. Local rebuilds, result imports, training and comparisons use stored data. The `data/` directory, SQLite backups, snapshots, CSV exports and restricted artifacts stay local, and so do the private workbooks of versions up to v4.9.1. The Demo of the app and the archived Demo workbooks contain fictional rows.

## v4.0 team box scores and game duration

The possession experiment reads season releases maintained by the SportsDataverse hoopR NBA data authors. We use `team_box_<season>.csv` for the two team boxes and `nba_schedule_<season>.parquet` for final scores and period counts. The season key is the year in which the season ends. The publisher identifies the curated release data as CC BY 4.0. This project joins, validates, and derives metrics from those releases for private noncommercial analysis. The license covers the rights the publisher can grant. ESPN and NBA rights remain applicable to their respective materials, and the pipeline does not query ESPN or NBA Stats directly. Keep the snapshots, derived rows and fitted parameters local. [Team boxes](https://github.com/sportsdataverse/sportsdataverse-data/releases/expanded_assets/espn_nba_team_boxscores) · [Schedules](https://github.com/sportsdataverse/sportsdataverse-data/releases/expanded_assets/espn_nba_schedules) · [Publisher license](https://github.com/sportsdataverse/hoopR-nba-data/blob/main/LICENSE.md) · [Terms of use](https://disneytermsofuse.com/polish/)

The archive and BALLDONTLIE results define NBA dates, fixture IDs, participants, home and away roles, venues, and the history of standings and Elo. Supplementary records must agree on NBA date, both team IDs, orientation and both final scores. A final-duration check uses both linescore totals where available. The publisher's 2018–19 schedule contains only the period count. All periods after the fourth add five minutes. Conflicting scores, turnovers, ambiguous matches and invalid time inputs are excluded from possession calculations. The audit keeps their counts and canonical game IDs.

Content-addressed files and the season manifests under `data/v40/` preserve the artifact URL, extracted time, publisher version and SHA-256. A daily update verifies only the active season's release metadata and retrieves changed assets. It still uses BALLDONTLIE Free Games for schedule and results. The app shows the last accepted box-score date and the observation time of the cached file. When the source is missing or the model's coverage rule fails, the Champion provides the fallback.

## Q1 labels and player box scores

The Q1 research reads first-quarter scores from the linescores in the existing `data/v40` schedule snapshots, read-only and with their SHA-256 checked. A label is accepted only for a completed game whose ESPN schedule row matches the canonical NBA date, both team IDs, orientation and both final scores. The game must have four regulation periods, a final period from 4 to 12, one linescore entry per period, and periods that add up to each final score. The ESPN ID must agree with the one already validated by the team-box join. The 2018–19 schedule release has no linescore columns, so its 1,312 games have no Q1 label. From 2019–20 through 2026-12-11, 9,270 of 9,275 fixtures have a label, including 8,530 of 8,535 regular-season games at non-neutral sites. The exceptions are four 2019–20 games whose schedule row is dated one day late, so the dates do not match, and one whose linescore does not confirm the period count. The four were played on 23, 28 and 29 February 2020 and are left out. There are no ESPN ID conflicts. The BALLDONTLIE cache keeps only allow-listed game fields, and none of its 14 snapshots contain quarter scores. A second-source cross-check was therefore not possible. [Player boxes](https://github.com/sportsdataverse/sportsdataverse-data/releases/expanded_assets/espn_nba_player_boxscores)

Player minutes come from `player_box_<season>.parquet` in the SportsDataverse `espn_nba_player_boxscores` release, maintained by the hoopR NBA data authors under the licence and terms listed for the team boxes above. The project uses the Parquet assets because the CSV assets of 15–18.7 MB exceed the 16 MiB download bound of `v40_data`. The columns used are:

- `game_id`, `season`, `season_type`, `game_date`, `home_away` and `team_id` for the join
- `athlete_id` and `athlete_display_name` for the player
- `minutes`, `points`, `starter`, `did_not_play` and `team_score` for the game line

`did_not_play` is true exactly when `minutes` is blank. `active` repeats `starter`, and `reason` defaults to "COACH'S DECISION" even for players who played, so neither field is used. Injured inactive players are usually absent from the box, which is why a core player without positive minutes counts as missing. The source has no contract or two-way status.

Rows join on the ESPN ID already validated for each canonical fixture. A team-game is excluded, with its reason counted, in any of these cases:

- the season or stage does not match
- the team or `home_away` role does not match
- an athlete is missing or duplicated
- minutes appear on a DNP row
- the team does not have exactly five starters
- the played players' points differ from the canonical score

Two source patterns are normalized and counted. Placeholder rows without an athlete, minutes or points are dropped. Bench rows with no minutes and zero or blank points, but `did_not_play` false, are treated as DNP. Excluded team-games by season:

- 2018–19: 28 (18 starter-count, 8 points, 2 missing team rows)
- 2019–20: 2 (points)
- 2020–21: 13 (12 missing minutes or points, 1 points)
- 2025–26: 7 (points)
- every other season: none

Each season asset is stored as a content-addressed file under `data/q1/snapshots/`, with a receipt and a manifest under `data/q1/manifests/`. Together they record:

- the download URL and the publisher version (`tag/asset_id`)
- the asset update time and the extraction time
- the size and SHA-256, checked against GitHub's digest
- the attribution and licence links

Stored snapshots are immutable. Only `--refresh-season`, and from v4.2 the online refresh of the current season described below, rechecks a season. The research exports, core-player lists and reports stay local under `data/q1/exports/`.

## v4.1 manual market lines

Market total lines are private user input. The project does not download odds or connect to a bookmaker. Each imported line is stored in the local SQLite journal with source `manual`, its revision number, its import time in UTC, the default odds and tier thresholds then in force, and any note typed with it. The import time is the recording time, not the time the bookmaker quoted the line. Market lines and signals stay local with the rest of `data/` and `outputs/`. The archived v4.1 Demo workbook and the Demo of the app contain only fictional lines for synthetic fixtures. Check the terms of the bookmaker or odds service before copying their prices.

From v5.7.0 the optional values of Inputs are private user input as well: your bookmaker's odds, the handicap, the winner odds, the middle line of other bookmakers read by hand from a comparison site, marks and roster changes. They stay in `data/market/market.sqlite3`.

From v4.7, closing lines are private user input too: the last pregame line of each priced market, typed in the app from tipoff until 7 days after it. Each is stored in the journal table `closing_lines` with source `manual`, its revision and its recording time in UTC, and stays local with the rest of the journal. [Closing line value](METHODOLOGY.md#closing-line-value)

## Market history: Kaggle dataset A

The market benchmark reads `nba_2008-2026.csv` from the Kaggle dataset `cviaxmiwnptr/nba-betting-data-october-2007-to-june-2024`, version 4. Its licence is CC0 1.0, a public domain dedication. The file has 24,440 games from 2007–08 to 2025–26; `season` is the year in which the season ends. Each row holds the date, the two teams, the final score, quarter and overtime scores, the favoured side, one absolute spread, one total, moneylines and outcome codes. [Dataset](https://www.kaggle.com/datasets/cviaxmiwnptr/nba-betting-data-october-2007-to-june-2024) · [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/) · [Protocol](MARKET_BENCHMARK_PROTOCOL.md)

The file used has SHA-256 `729eb2ead85c14affbb81ae9a4c611fee9790b8dd3d1d7824e1ddba14410a8c4` and was downloaded on 2026-12-15. `python -m nba_win_estimator.market_history ingest` copies it to `data/market_history/raw/` under that checksum. It also writes a manifest with the slug, version, file name, download date, checksum, licence, size and extraction time. The snapshot, manifest and exports stay local.

Checks on this version:

- All 30 team codes map to canonical IDs. Every row from 2018–19 to 2025–26 joins a canonical fixture by NBA date and both teams, and no row matches only with the teams swapped.
- Three 2025–26 rows have a final score that differs from the verified final; they are excluded.
- Three rows lack a spread: one in 2019–20 and two in 2021–22. Every other row has a spread and a total.
- The recomputed cover and over/under codes agree with `id_spread` and `id_total` on every row. This confirms the home-margin convention `+spread` for a home favourite and `−spread` otherwise.
- Moneylines end on 2023-01-16. They cover 664 of the 1,320 games of 2022–23 and no later game.
- Dataset Q1 scores match the verified ESPN labels in 8,911 of 8,914 compared games from 2019–20 to 2025–26.

Caveats:

- The bookmaker and the time of each line are unknown, so the project calls them market lines of unknown timing. The dataset gives no prices for spreads and totals.
- Every total and spread of 2023–24 and 2024–25 ends in .5 (two games excepted), unlike the other seasons. The bookmaker or the method behind the lines probably changed.
- The `h2_*` columns are not used, because their meaning is unclear.
- Play-in games are flagged neither regular season nor playoffs.

## Market history: Kaggle dataset B

The handicap study reads the Kaggle dataset `ehallmar/nba-historical-stats-and-betting-data` (archive SHA-256 `9f8546195539588c38c5bd71d2fb13de96db1da1359d6e8b311715853147b4dd`): handicaps, totals and winner's odds with prices from ten named bookmakers, 2006–07 to 2017–18. **The licence has not been verified**, so raw rows stay local. The lines have no time stamps. Side 1 is the visitor; `price1` of a total is the over. Sportsbetting repeats BetOnline line for line. October games have no lines. Some rows, mostly of 2006–07, have a reversed sign or the total of one half.

## v4.2 Q1 scores, player boxes and inputs

From v4.2, the BALLDONTLIE Games allow-list also keeps the period scores `home_q1` to `home_q4`, `home_ot1` to `home_ot3` and the matching `visitor_*` fields. The names follow the provider's Games documentation and were confirmed on a cached live response (see the check below). The fields stay optional. A final contributes a Q1 score only when its periods are non-negative whole numbers that add up to each final score. New manifests record the allow-list under `allowed_game_fields`. Earlier snapshots lack the period fields and still load unchanged. [Games endpoint](https://docs.balldontlie.io/#get-all-games)

Each Daily Update stores a Q1 score from each source in the journal, with its observation time and evidence. BALLDONTLIE evidence is the snapshot SHA-256. ESPN evidence is the linescore of the verified `data/v40` schedule snapshot, its SHA-256, the ESPN game ID and the join, accepted under the rules in [Q1 labels and player box scores](#q1-labels-and-player-box-scores). A source is used only when its final score matches the journal's accepted final. Agreeing sources confirm each other, a single source is used alone and a disagreement waits for the user's decision. The `data/v40` snapshots are read and never changed.

When online, Daily Update and Fit Q1 Model recheck the current season's `player_box_<season>.parquet` asset and store a changed release as a new content-addressed snapshot under `data/q1/`, with the same receipt and manifest fields as above. Earlier seasons are not downloaded again. If the refresh fails, the core-player lists use the last snapshot and show its latest box-score date. The core players of a fixture come only from box scores on earlier NBA dates.

**Live check of the BALLDONTLIE quarter fields, 2026-12-21.** The read-only check below ran on the Games snapshot cached by the Daily Update of 2026-12-20. It reads the cached files only, needs no API key or network and writes nothing. All period fields are present under the documented names, every final's periods add up to both final scores, and the Q1 scores agree with the verified ESPN labels on every overlapping final. The sample is one week of games; the check can be repeated on any later snapshot.

#### BALLDONTLIE quarter-field check

- Snapshot: SHA-256 `a893719227fbb81d400f85c11e7c49aa0e3839818af807edb33aa8c2a27abf46`, extracted 2026-12-20T13:33:09+00:00, game dates 2026-12-14 to 2026-12-20, 55 games.
- Quarter and overtime fields present: `home_q1`, `home_q2`, `home_q3`, `home_q4`, `visitor_q1`, `visitor_q2`, `visitor_q3`, `visitor_q4`, `home_ot1`, `home_ot2`, `home_ot3`, `visitor_ot1`, `visitor_ot2`, `visitor_ot3`.
- Fields missing: none.
- Final games: 45. Periods sum to both final scores in 45; not reconciled: none.
- Games not yet final: 10, of which 10 have a null `home_q1`.
- Finals not normalised to a canonical fixture: none.
- BALLDONTLIE against verified ESPN Q1 on overlapping finals: 45 overlapping, 45 match, 0 differ.
- Reconciled finals without a verified ESPN Q1 label yet: none.

To repeat it, optionally on an older snapshot with `--snapshot <SHA-256 prefix>`:

```powershell
$env:PYTHONPATH = 'src'
.\.venv\Scripts\python.exe -m nba_win_estimator.q1_source_check --data-dir data
```

From the Q1 Points Estimator v1.0, Q1 settings, flags, lines and notes are typed in the app and saved under `data/inputs`; up to v4.9.1 they could be typed in a private Q1 workbook. Missing-core flags, Q1 lines and notes are private user input, stored in the local journal with their import time. The import time is the recording time, not the bookmaker's quote time. The project does not download Q1 odds. Fitted Q1 models and Q1 exports stay local. The archived Q1 Demo workbook, `excel/archive/NBA_Q1_Estimator_v1.0.xlsx`, contains only fictional Q1 forecasts, flags, lines, players, models and results for the synthetic Demo fixtures.

## NBA injury report

*From v5.12.0. Read on Inputs, only from a file or a text that the user gives.*

- **The program downloads nothing from the NBA.** The user opens the official page, saves the report and drops it in, or pastes its text. Whether an automatic download is allowed for this use is not clear, so the program is not built on it. The link is only a link.
- **What is read:** the time of the report, and for each game of the date the teams with player, status and reason. A page that is missing or a layout that is not known refuses the whole report.
- **The layout,** checked with real reports on 2027-01-02: a table of seven columns with the heading on the first page only. A team goes on on the next page without its name, and so can a reason. A reason of two lines stands evenly above and below the height of its player, so some programs give its first line before him, for the first player of all even before the first date. A PDF is therefore read by the place of each word, and the order in which the file was written has to give the same players and statuses. A line of a reason whose place is not clear is left out; a name or a status without its place refuses the report.
- **What is kept:** for each report that was taken over its time, the named players of the teams of that evening with status and reason, and what was saved from it, in the table `reports` of `data/market/market.sqlite3`. It is private and append-only, for a review after the season. The file itself is not kept.
- **What is not in the repository:** no report and no part of one. The tests and the Demo use invented names.
- **Use.** The statuses work like typed ones: only the core five change the Q1 price, and the time of saving counts, not the time of the report.

### When a report is expected

*From v5.12.1. Source: <https://www.nba.com/injury-report>, season 2026-27, read on 2027-01-02. In the code it stands in one place, `report_times.py`.*

| Game | A team reports on the day of the game |
|---|---|
| After 5 p.m. local time | between 11 a.m. and 1 p.m. local time |
| At 5 p.m. local time or earlier | between 8 and 10 a.m. local time |
| Second day of a back-to-back | by 1 p.m. local time; here also for an early game |

- **Whose local time is not said.** So the time is worked out for the home cities of both teams, each by its own clock, and the later one counts. On a neutral court too.
- **It is called *expected*,** because teams are often late. The page also asks for a first report by 5 p.m. of the day before. That is not used here.
- **A back-to-back** is seen from the games that the app knows. When the day before was never loaded, the ordinary time counts; that makes a difference only for an early game.
- **The links for checking by hand** (ESPN, Sofascore) are only links. The program reads nothing from these pages.

## OddsPapi closing lines

*Read on 2026-12-30. The real answers were looked at on the same day with the maintainer's own key. Used only after the check has passed and the maintainer has switched the step on.*

The free plan of [OddsPapi](https://oddspapi.io/en/pricing) supplies the price history of finished games and, from v5.9.0, the open prices before a game, through a documented API. No live price is used.

- **Terms.** The [terms](https://oddspapi.io/en/legal/terms) forbid reselling or redistributing the data as a product and sharing the key. They do not mention private storage; the documentation recommends caching. The maintainer decided on 2026-12-30: private use only, the values stay on this computer, no publication and no resale. Read the terms again before any other use.
- **Requests.** 250 a month, reset on the first day at 00:00 UTC. One call counts as one request, also when it ends with a processed error. The price history and the account call are not counted, but the history is refused once the quota is used up. An error 429 can carry the pause to wait, `retryMs`. The program waits once for at most 10 seconds, otherwise it stops. [Requests and quota](https://oddspapi-v4.mintlify.site/en/docs/requests-and-quota)
- **What is read.** `account` (the quota), `markets`, `fixtures` (finished basketball games with both teams and the planned and real start; the program keeps the NBA ones), `bookmakers` (only by the check) and `historical-odds` (at most three bookmakers per call). [Documentation](https://oddspapi-v4.mintlify.site/en/docs/)
- **Bookmakers.** Pinnacle is the reference, read as `pinnacle+30`: the same prices about 30 seconds later. Of the Polish bookmakers the live list has STS (`sts.pl`), Superbet (`superbet.pl`) and Fortuna (`efortuna.pl`); Betclic, forBET, LVBET and Totalbet are not listed. A name that is unknown or outside the plan makes the whole answer empty, so the program sends only names from the live list, and asks once more for Pinnacle alone when an answer is empty.
- **Overtime** is included in the total, the handicap and the winner: their market names say *incl. overtime*.
- **Finished games** always say `hasOdds` false although their price history is there, so the program does not ask for it. An empty list of games comes as error 404 with the code `FIXTURE_NOT_FOUND`. The history of a single game can be missing.
- **The real start** is recorded late: 10 and 14 minutes after the planned one in the two games looked at. The source advises to take prices from before the planned start.
- **Not documented:** the number of the NBA competition and the market numbers. The program finds games by name and markets by type and period. The check shows whether they are there.
- **Before the games (v5.9.0).** Only on a click on Inputs, never by itself: `odds-by-tournaments` with the NBA (`tournamentIds` 132) and exactly one `bookmaker` per call, one request each, and once per NBA date `fixtures` for the team names, one more request. Only games with status 0 before their planned start count, and only markets that are open on both sides. An error 403 (`RESTRICTED_ACCESS`) refuses one bookmaker: the plan has no STS (`sts.pl`), seen on 2026-12-30. The check asks each bookmaker once and stores what the plan allows. `changedAt` is the time of the last change of a price and does not mean that an old price is out of date.
- **What is kept.** For each fetch, bookmaker and game all lines with both odds, in the table `quotes` of `data/market/market.sqlite3`, append-only. They are private, like the closing lines: no copy in the repository, the Demo, the guides or a report. The Demo holds invented lines.
- **Provenance.** Each closing line in the journal has the source `oddspapi`, the bookmaker, the price time and both odds. The key is read from `ODDSPAPI_API_KEY` and is never stored, logged or shown.
