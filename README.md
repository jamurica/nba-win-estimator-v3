# NBA Win Estimator

A forecasting system for NBA games that runs on one computer. Every day it forecasts win chances, margins, total points, first-quarter points and player statistics, and stores each forecast before the game starts. Afterwards it scores itself, and it is built to say honestly when a model is not good enough.

It began as a personal Excel workbook and is now a Python project with a local app. **The bookmaker's line is still more accurate than my models, and nothing here is betting advice.**

![The page Season in View: expected record, place and chances of every team, on invented Demo data](docs/user-guide-assets/app-readme.png)

*One page of the app: the rest of the season, simulated many times. This is the Demo: every record and number in the picture is made up.*

## What I built

- **Data.** Results and schedules from an API, historical scores from a public archive, team and player box scores. Each download is checked, dated and stored with its checksum. [Data sources](docs/DATA_SOURCES.md)
- **Forecasts that cannot be changed afterwards.** A local database keeps every forecast with its time, model version and inputs. It refuses a forecast issued after tipoff, and rows can only be added.
- **Evaluation in time order.** A model only sees what was known before the game. It is chosen on earlier seasons and scored on a later one. A new ensemble must first hold its own on 300 new games. [Methodology](docs/METHODOLOGY.md)
- **Research with rules fixed in advance.** Before each study I commit the question, the data and the rule for a "yes". Most answers were "no", and they are all published. [Research](docs/RESEARCH.md)
- **An app** with 14 pages: forecasts, matchups, a simulation of the season, model quality, inputs and operations. [App guide](docs/USER_GUIDE_APP.md)
- **Tests and operations.** More than 2,400 automatic test cases that need no network, continuous integration, backups, recovery after a crash, and a [maintenance guide](docs/MAINTENANCE_GUIDE.md).

## Main results

"Error" is the average miss in points. Ranges in brackets are 95% intervals.

| Question | Answer |
|---|---|
| Does the first model beat simple averages on a season it never saw (2022–23, 1,228 games)? | **Yes.** Error of the margin 10.21 against 10.91, of the total 14.89 against 16.11 |
| Does it beat the Elo rating at picking win chances there? | **Not proven.** Log loss 0.64727 against 0.65402, but the interval of the difference includes zero |
| Does the ensemble beat the bookmaker's line (2025–26, 1,222 games)? | **No.** Error of the total 15.09 against 14.58, of the margin 11.45 against 10.83 |
| Would betting its best-graded totals have paid? | **No.** 625 lines, 48.3% of the settled bets won; 52.4% were needed |
| Does following each team from game to game help the ensemble (4,909 games)? | **A little.** Error of the total 14.78 down to 14.67. It is now waiting for its test on new games |
| Can player points, rebounds and assists be forecast better than by a weighted average (47,061 player-games)? | **Yes,** by 1.1% to 2.7% |
| Does defence against a position matter beyond the team's defence overall? | **No,** for points, rebounds and assists alike |
| Does knowing who is missing improve the margin? | **Not proven:** 0.083 points better, p = 0.117 |

All studies with their data, rules and protocols: [Research](docs/RESEARCH.md).

## Try the Demo

You need Python 3.13. No key, no account and no data are needed, and the Demo saves nothing.

```shell
git clone https://github.com/jamurica/nba-win-estimator-v3.git && cd nba-win-estimator-v3
python -m pip install -e ".[app,ensemble]"
python -m nba_win_estimator.app --demo
```

Then open <http://127.0.0.1:8501>. To run it with real games, follow [Set up live forecasts](docs/USER_GUIDE_APP.md#set-up-live-forecasts).

## How it works

```mermaid
flowchart LR
    S["Sources<br/>results, schedules,<br/>box scores"] --> F["Features<br/>only from<br/>earlier dates"]
    F --> M["Models<br/>versioned, with<br/>training cutoff"]
    M -->|before tipoff| J[("Journal<br/>append-only")]
    S -->|after the game| J
    I["My inputs<br/>lines, missing<br/>players"] --> J
    J --> E["Evaluation"]
    J --> A["Local app"]
    E --> A
```

Details, and what keeps information from the future out of a forecast: [Architecture](docs/ARCHITECTURE.md).

## How it was made

I developed the project with an AI coding assistant (Claude Code). The methodology and the decisions are mine: what to test, which rule decides, what is accepted and what is stopped. One decision departs from its rule, and the [protocol](docs/TEAM_STRENGTH_PROTOCOL.md#decision-of-the-maintainer-2026-12-24-after-the-results) says so.

## Read more

- [Research](docs/RESEARCH.md): every study in one table, then in full, and how to reproduce the historical evaluation.
- [Architecture](docs/ARCHITECTURE.md): the parts and how they fit together.
- [Roadmap](docs/ROADMAP.md): what is decided for this season and the next one.
- [All documents](docs/README.md): for the user, the maintainer and the researcher.
- [Changelog](CHANGELOG.md): what each version changed.

## Data and license

The Demo data is made up. Historical results come from FiveThirtyEight's NBA Elo archive, republished by Item Response Warehouse under CC BY 4.0. Downloaded data, my own inputs and the original workbook stay on my computer. [Sources and terms of use](docs/DATA_SOURCES.md)

The [MIT license](LICENSE) covers the original Python code in `src/`, the tests in `tests/` and the script `excel/archive/build_excel.ps1`. This is an educational portfolio project in sports analytics and forecasting.
