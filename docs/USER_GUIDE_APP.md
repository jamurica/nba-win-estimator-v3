# Local app guide

The local app shows today's forecasts, fair odds, priced lines, Q1, evaluation, models and data status in a browser on your own computer. It covers the same results as the v3.2, V40, V41 and Q1 workbooks.

The app only reads. Python computes every value and writes it to the exports in `data/exports/current` and to the forecast journal. The app reads those files and never writes them. Inputs and operations stay in the workbooks and `update_forecasts.cmd` for now, and the workbooks keep working as before. You can use both side by side.

## Install

The app needs the optional `app` dependencies (Streamlit). Install them once into the project environment:

```powershell
.venv\Scripts\python -m pip install -e ".[app]"
```

## Start and stop

Double-click `start_app.cmd`, or run:

```powershell
.venv\Scripts\python -m nba_win_estimator.app
```

Then open <http://127.0.0.1:8501> in a browser. To stop the app, press Ctrl+C in its window.

The app reads `data` in the project folder. Options:

| Option | Effect |
|---|---|
| `--data-dir DIR` | Read another data directory, which must contain `exports/current` |
| `--demo` | Show a fictional data set instead of your data |
| `--port N` | Serve on another port |

The app listens only on 127.0.0.1, so other computers cannot reach it, and Streamlit usage statistics are switched off. With `--demo`, the app writes the fictional data set to a temporary folder, deletes it on exit and never reads `data`.

## Pages

**Today** shows one NBA date, the latest by default. A banner gives the slate status from the last Daily Update. Four tabs follow:

- **Forecasts.** One row per game:
  - tipoff in Poland time;
  - the ensemble's points, margin and home win probability;
  - fair odds for the ensemble and the Champion;
  - whether the M1–M4 models agree;
  - the data status of the forecast.

  In a Fallback row only the Champion issued a forecast.
- **Total lines.** The stored main total line, the probability of over and under, the EV and EV robust at the stored odds, and the tier.
- **Q1.** The B0 + offsets forecast for the stored missing-core flags. For each Q1 line (total, home and away), it shows the line, the EV, the EV robust and the tier.

  EV averages over the uncertain forecast bias. EV robust is the lower EV at the two ends of the bias interval, and it sets the tier.
- **Game detail.** For one game:
  - each model's projection, the M1–M4 range and the ensemble's 80% and 95% intervals;
  - the line ladder;
  - the Q1 scenario grid for every flag combination, the Q1 ladder and the core players behind the flags.

**Journal** lists the saved forecasts, either one Champion forecast per fixture or every saved forecast. It also has the line and Q1 input revisions, the Q1 scores, the results and any result conflict.

**Evaluation** shows the settled total lines and Q1 lines by tier rule and window, with point accuracy against the line. It also covers:

- win-probability calibration with a reliability chart;
- the Learning Monitor;
- model comparison;
- live and historical quality.

Rows with fewer than 30 settled games are marked *Preliminary*.

**Models** lists both model registries. For each full-game candidate it shows the evidence of the promotion gate against the active model, then the Q1 promotion gate and the training readiness. To change a model, still use operation 8 or 19.

**Teams** shows the Elo ranking on a date and the rating history of up to three teams.

**Data status** covers:

- the last full-game and Q1 operations;
- the operation log;
- data completeness and team box-score freshness;
- the journal's schema version and size;
- every export with its age;
- the backups.

## Tiers, fair odds and stale data

- **Tier (model assessment).** Tiers are the model's own assessment, not betting signals. A research benchmark compared the models with historical bookmaker lines, and the line was more accurate than every model. In 2025–26 the 625 total lines rated tier A or B won 48.3% of settled bets at an assumed 1.91, a return of −7.7% of stakes; breaking even needs 52.4%. [Market benchmark protocol](MARKET_BENCHMARK_PROTOCOL.md)
- **Fair odds** are 1 / P of the issued win probability, with no bookmaker margin and no recalibration. The probability is over-confident at the extremes, so fair odds for big favourites are too short. The reliability chart on the Evaluation page shows by how much. [Fair odds and calibration](USER_GUIDE_V41.md#fair-odds-and-win-probability-calibration)
- **Stale.** If the team box scores behind an ensemble forecast did not reach the latest completed NBA date, the forecast still appears, labelled *Stale*. No line is priced with it, and evaluations report it separately.

## Older exports

The app shows whatever the last run wrote. If an export is older than the current code, a page says it lacks some newer columns; they appear after the next Daily Update. If a file does not exist yet, the page says which operation writes it.

## What comes next

Entering inputs (lines, odds settings, Q1 flags and lines, final scores, settings and model choices) and running launcher operations from the app is the next phase. Until then, and until you switch the input source to the app, keep entering inputs in the workbooks.
