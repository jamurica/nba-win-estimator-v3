# Architecture

One Python package, one local database and a browser app on the same computer. There is no server and no cloud part.

```mermaid
flowchart TD
    subgraph Sources
        API["BALLDONTLIE API<br/>schedule and results"]
        HIST["Public archives<br/>scores and box scores"]
        ODDS["OddsPapi, optional<br/>lines and closing prices"]
        ME["Typed in the app<br/>lines, player statuses, scores"]
    end
    API --> CHECK["Checks: source, time of reading, checksum,<br/>one result per game"]
    HIST --> CHECK
    CHECK --> FEAT["Features, one NBA date at a time"]
    FEAT --> CHAMP["Champion<br/>frozen v3 models"]
    FEAT --> ENS["Active ensemble M1 to M4<br/>and a Candidate beside it"]
    ENS --> Q1["First-quarter model"]
    FEAT --> PLAYER["Player forecasts"]
    REG["Model registry<br/>versions, cutoffs, checksums, decisions"] --- CHAMP
    REG --- ENS
    REG --- Q1
    CHAMP --> J[("Forecast journal<br/>SQLite, append-only")]
    ENS --> J
    Q1 --> J
    CHECK -->|final scores| J
    ME -->|import| J
    ODDS --> MARKET[("Market file<br/>append-only")]
    ME --> MARKET
    PLAYER --> MATCH[("Matchups file<br/>append-only")]
    J --> PRICE["Prices and grades of lines"]
    PRICE --> J
    J --> EXP["Exports, CSV files"]
    EXP --> APP["Local app"]
    MARKET --> APP
    MATCH --> APP
    APP -->|starts| OPS["Launcher: one operation at a time"]
    OPS --> CHECK
```

## The parts

- **Sources.** Each download is kept with its source, the time of reading and a checksum. When two sources disagree about a score, the game waits until a person decides, and the decision is stored with its reason. [Data sources](DATA_SOURCES.md)
- **Journal.** A SQLite database with every issued forecast, every line typed and every result. Nothing in it is updated or deleted: the database itself refuses both. A correction is a new row.
- **Models.** The *Champion* is the production forecast: a small frozen model. The *ensemble* combines four models of scores and is the base of total prices and of the first quarter. A newly trained ensemble is a *Candidate*. It forecasts beside the active one and is used for nothing until it passes a [gate](ENSEMBLE_GATE_PROTOCOL.md) on 300 new games and a person activates it. The registry keeps each version with its training cutoff, its checksum and every decision about it. [Journal and learning](METHODOLOGY.md#v32-forecast-journal-and-periodic-learning) · [First quarter](METHODOLOGY.md#q1-points-estimator-v10)
- **Prices.** For a typed line the stored errors of the model give the chance of over and under, the expected value and a grade. The grades are an unproven signal that is being measured, not advice. [Market methodology](METHODOLOGY.md#v41-market-totals-evaluation)
- **Exports.** After each operation the journal is written out as CSV files. The app reads these files and computes no forecast itself.
- **App.** Streamlit pages on 127.0.0.1. The app saves only what is typed in it. Everything else goes through the [launcher](LAUNCHER.md), which runs one operation at a time under a lock and names what an interrupted run left behind.

## Why no information from the future enters a forecast

1. **Features by date.** All features of an NBA date are built before any result of that date is applied. A source that gives only dates is treated as known the next day.
2. **Time of issue.** The database refuses a forecast whose time is not before tipoff. Lines and player statuses entered later are kept, marked as late, and count for nothing.
3. **Training cutoff.** Every model carries the date of its last training game. It is never used for a game on or before that date, and it is compared with other models only on later games.
4. **Which forecast counts.** Several forecasts of one game may be issued before tipoff. Each evaluation has a fixed rule for which of them counts, so nobody can pick the better one afterwards.
5. **Evaluation in time order.** Models, scaling and calibration are fitted on earlier seasons, chosen on development seasons, and then scored on a later one. Where that later season had been looked at before, the study says so. [Methodology](METHODOLOGY.md#chronological-evaluation)
6. **Tests.** Automatic tests change the result of a game and check that no earlier forecast, feature or price moves.

One exception is known and stated: research on missing players uses who really played, as a stand-in for what a person would type before the game. Live forecasts use only what was typed. [Q1 research limits](METHODOLOGY.md#limitations-1)

## Where things are

| Place | Content |
|---|---|
| `src/nba_win_estimator/` | The package. Files that end in `_study.py` are research and change nothing live |
| `src/nba_win_estimator/app/` | The app and its pages |
| `tests/` | The tests. None needs a network |
| `docs/` | Guides, methodology and protocols, see the [index](README.md) |
| `data/` | Local only, never in Git: downloads, journal, models, exports, backups |
| `excel/archive/` | The old Excel scripts and Demo workbooks, no longer used |
