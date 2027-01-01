# NBA Win Estimator

A forecasting system for NBA games that runs on one computer. Every day it forecasts win chances, margins, total points, first-quarter points and player statistics, and stores each forecast before the game starts. After the game it scores the forecast.

It began as a personal Excel workbook and is now a Python project with a local app. **The bookmakers still forecast better than my models, and nothing here is betting advice.**

![The page Season in View: expected record, place and chances of every team, on invented Demo data](docs/user-guide-assets/app-readme.png)

*One page of the app: the rest of the season, simulated many times. This is the Demo: every record and number in the picture is made up.*

## What I built

- **Data.** Results and schedules from an API, historical scores from a public archive, team and player box scores. Each download is checked, dated and stored with its checksum. [Data sources](docs/DATA_SOURCES.md)
- **Forecasts that cannot be changed afterwards.** A local database keeps every forecast with its time, model version and inputs. It refuses a forecast issued after tipoff, and rows can only be added.
- **Evaluation in time order.** A model only sees what was known before the game. It is chosen on earlier seasons and scored on a later one. A new ensemble must first be about as good as the one in use on 300 new games. [Methodology](docs/METHODOLOGY.md)
- **Research with rules fixed in advance.** For all but the first studies the question, the data and the rule for a "yes" were committed before any result was computed. Most answers were "no", and they are all published. [Research](docs/RESEARCH.md)
- **An app** with 14 pages: forecasts, matchups, a simulation of the season, model quality, inputs and operations. One page keeps a record of my own bets; it usually proposes none. [App guide](docs/USER_GUIDE_APP.md)
- **Tests and operations.** More than 2,400 automatic test cases, for example that changing the result of a game moves no earlier forecast. Continuous integration, backups, recovery after a crash, and a [maintenance guide](docs/MAINTENANCE_GUIDE.md).

## Main results

Three things help to read the table. The **ensemble** combines four models of the score; it is the newer one, and the small **first model** still gives the official forecast. The **bookmaker's line** is the margin or the total that a bookmaker expects, and it is the hardest benchmark there is. **Error** is the average miss in points, and **log loss** the error of a win chance: lower is better for both. Errors of different seasons cannot be compared with each other.

| Question | Answer |
|---|---|
| Does the first model beat simple averages on a season it never saw (2022–23, 1,228 games)? | **Yes.** Error of the margin 10.21 against 10.91, of the total 14.89 against 16.11 |
| Are its win chances better there than those of the Elo rating, a standard strength rating? | **Not proven.** Log loss 0.64727 against 0.65402, a difference that chance can explain |
| Can player points, rebounds and assists be forecast better than by a weighted average (47,061 player-games)? | **Yes,** by 1.1% to 1.2%, and by 1.7% to 2.7% when it is known which teammates are out |
| Does defence against a position matter beyond the team's defence overall? | **No,** for points, rebounds and assists alike |
| Does knowing who is missing improve the margin? | **Not proven.** Even when it is known who really played, the error falls by only 0.083 points, which chance can explain |
| Does following each team from game to game help the ensemble (4,909 games)? | **A little.** Error of the total 14.78 down to 14.67. This version is waiting for its test on new games |
| Is the ensemble better than the bookmaker's line (2025–26, 1,222 games)? | **No.** Error of the total 15.09 against 14.58, of the margin 11.45 against 10.83 |
| Would betting the totals it liked best have paid? | **No.** Of 625 such lines 48.3% won, draws left out, and at the assumed odds of 1.91 it takes 52.4% to break even |

All studies with their data, rules and protocols: [Research](docs/RESEARCH.md).

## Try the Demo

You need Git and Python 3.13, best in a [virtual environment](https://docs.python.org/3/library/venv.html) of its own. No key, no account and no data are needed, and the Demo saves nothing. On macOS and Linux the command may be `python3`.

```shell
git clone https://github.com/jamurica/nba-win-estimator-v3.git
python -m pip install -e "./nba-win-estimator-v3[app,ensemble]"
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

I developed the project with an AI coding assistant, Claude Code. It wrote most of the code, the tests and the documents. The methodology and the decisions are mine: what to test, which rule decides, what is accepted and what is stopped. Once I departed from a rule, when I chose the team-strength model after seeing the results; the [protocol](docs/TEAM_STRENGTH_PROTOCOL.md#decision-of-the-maintainer-2026-12-24-after-the-results) says so.

## Read more

- [Research](docs/RESEARCH.md): every study in one table, then in full, and how to reproduce the historical evaluation.
- [Architecture](docs/ARCHITECTURE.md): the parts and how they fit together.
- [Roadmap](docs/ROADMAP.md): what is decided for this season and the next one.
- [All documents](docs/README.md): for the user, the maintainer and the researcher.
- [Changelog](CHANGELOG.md): what each version changed.

## Data and license

The Demo data is made up. Historical results come from FiveThirtyEight's NBA Elo archive, republished by Item Response Warehouse under CC BY 4.0. Downloaded data, my own inputs and the original workbook stay on my computer. [Sources and terms of use](docs/DATA_SOURCES.md)

The [MIT license](LICENSE) covers the original Python code in `src/`, the tests in `tests/`, `public_demo/` and the script `excel/archive/build_excel.ps1`. This is an educational portfolio project in sports analytics and forecasting.
