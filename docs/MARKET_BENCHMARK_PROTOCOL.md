# Market benchmark protocol

The market benchmark asks how the project's forecasts compare with a bookmaker's line. It is offline research. It replays frozen models without refitting, reads local data only and writes only under `data/market_history/`. It changes no forecast, journal entry, registry entry or workbook. The questions, cohorts, metrics and segments below were fixed before any result was seen. Any further analysis belongs to a later phase.

The lines come from Kaggle dataset A. Its bookmaker and the time of each line are unknown, so every line is called a **market line of unknown timing**. It may be an opening or a closing line. The dataset has no prices for spreads and totals, so every price below is an **assumed price**. [Data source](DATA_SOURCES.md#market-history-kaggle-dataset-a)

## Questions

1. How close are the models to the line, out of sample, for the total and the home margin?
2. Does each model carry information beyond the line?
3. What would the v4.1 pricing and tiers have done historically?
4. In which pre-registered situations does the gap between model and line behave differently?
5. Do the dataset's Q1 scores agree with the verified ESPN Q1 labels?
6. Does the robust bias rule help, compared with the calibration-median method on the same lines?
7. Is the win probability well calibrated, and does the robust bias rule applied to the home margin improve it?

## Data and conventions

- Dataset team codes map to the canonical IDs: `gs`, `no`, `ny`, `sa`, `utah` and `wsh` become `GSW`, `NOP`, `NYK`, `SAS`, `UTA` and `WAS`, and the other 24 codes are upper-cased. An unknown code stops the ingest.
- Rows join the canonical fixtures from 2018–19 by NBA date, home team and away team. Earlier seasons are outside canonical coverage. A row that matches only with home and away swapped is reported and not joined. A season with more than 0.5% of its canonical regular-season games unmatched stops the ingest, and so does a joined season with more than 0.5% of its rows disagreeing with `id_spread` or `id_total`.
- The line's home margin is `+spread` when the home team is favoured and `−spread` otherwise. The dataset's cover code (`id_spread`) and over/under code (`id_total`) are recomputed from the final scores to check the sign.
- Errors are actual minus forecast. The line is scored as a forecast of the same quantity.
- The `h2_*` columns are never read, because their meaning is unclear.
- A game whose dataset score differs from the canonical final is excluded.

## Forecasts

All forecasts are replayed from frozen parameters, without any refit.

- **v4 ensemble and M1–M4:** artifact `v40-ensemble-20250413-462ab9a096eaaffe`, the fixed-protocol ensemble. It was fit on dates through 2025-02-12 and calibrated on 2025-02-13 to 2025-04-13. The feature rows use the team box-score snapshots recorded in the artifact. The replay must reproduce the stored 2025–26 evaluation of the ensemble, M1–M4 and v3 exactly, or the benchmark stops.
- **v3 Champion:** the frozen v3 fit, out of sample from 2022–23. The replay must reproduce the stored per-season v3 evaluation and the per-game 2022–23 forecasts.
- **Elo:** the fixed E0 configuration, with no margin or total. The replay must reproduce the stored E0 probabilities.

## Cohorts

All cohorts are regular-season games at a home venue, joined to a dataset row, with agreeing scores. C4, C4-ref and C3 also need a spread and a total; CML and ELO-ML need only both moneylines.

| Cohort | Models | Seasons | Role |
| --- | --- | --- | --- |
| C4 | ensemble, M1–M4, v3 | 2025–26, all six forecasts available | Evidence |
| C4-ref | ensemble, M1–M4 | 2024–25 | In-sample reference only: the ensemble's fit and calibration period |
| C3 | v3 | 2022–23 to 2025–26, per season and pooled | Evidence |
| CML | v3, Elo | 2022–23 games with both moneylines | Win probability against the moneyline |
| ELO-ML | Elo | 2018–19 to 2021–22 games with both moneylines | Exploratory |

E0 was set as the fixed default configuration and never tuned on 2018–19 to 2021–22, so ELO-ML is not in sample. Elo starts at 1,500 in 2018–19.

## Point accuracy and information beyond the line

- Each model, target and cohort reports MAE, RMSE and mean signed error for the model and for the line, on the same games.
- The paired difference of absolute errors, and of squared errors, gets a 95% interval from the 14-day calendar-block bootstrap of the v4.0 protocol: 2,000 resamples, seed 2027 and at least 8 blocks.
- The encompassing test regresses `actual − line` on `model − line` by ordinary least squares. The slope and the intercept get 95% percentile intervals from the same block resampling, with the regression refitted on each resample. A slope above 0 whose interval lies above 0 means the model adds information beyond the line.

## Win probability against the moneyline

American moneylines are converted to decimal odds. The margin is removed in proportion to the implied probabilities: `p_home = (1/o_home) / (1/o_home + 1/o_away)`. Brier score, log loss, ECE (10 bins), mean probability and the home win rate are reported for each forecast and for the market. Paired differences against the market get the block interval when there are at least 8 blocks.

## Tier backtest

The backtest prices every 2025–26 C4 game's total line with both methods, exactly as the production code does:

- **Calibration median** (the method before robust pricing) uses `bias_pricing.previous_price` on the artifact's total residuals.
- **Robust bias v1** uses `bias_pricing.robust_price` with a posterior from `combine`:
  - The **prior** comes from the season-ahead medians of `season_bias.json` for the seasons before 2025–26 only (2020–21 to 2024–25).
  - The **current bias** `b_cur` uses the games of the last 30 NBA dates that have any completed game, of any stage, strictly before the priced game's date. As in production, only games with a forecast of the priced family contribute. These are regular-season games at a home venue, including calibration-window games when they fall inside the window. With fewer than 30 such games, the prior is used alone.
  - The credible level is 90%.

Tiers come from `v41_market.assign_tier`, with the five-model range of the v3 Champion and M1–M4 and the default thresholds. A settled line returns WIN, LOSS or PUSH. ROI is profit over wins plus losses, the v4.1 definition. Both methods run at assumed prices of 1.91 (−110) and 1.85.

The tables are per method, price and tier segment (all lines, A, B, A+B, PASS), and per absolute edge bucket (under 2, 2–4, 4–6, 6 or more points; edge is the ensemble total minus the line). Each row gives the count, wins, losses, pushes, hit rate with a Wilson 95% interval, profit and ROI. The no-push P(over) gets a Brier score and log loss against 0.25 and ln 2, and a 10-bin reliability table from 100 lines. Lines are split into "forecast and side agree" and "side from the bias term only".

The spread backtest is exploratory, because v4.1 does not price spreads. It prices P(home margin > line) with the ensemble's margin residuals and the ensemble margin. The production functions accept only positive lines, so forecast and line are both shifted by 100 points. An integer shift keeps the half-point and push structure and leaves every probability unchanged. The margin prior comes from the season refits described below. The tier range is the five-model margin range.

### Margin prior

`season_bias.json` has no margin family. The benchmark reruns the season-ahead recipe of `bias_drift`: M2 and M3 refits on strictly earlier NBA dates with the ensemble's shared weights, for 2020–21 to 2024–25. The frozen v3 contributes its margin errors from 2022–23 to 2024–25. The same refits must reproduce the committed total medians within 0.01 points, or the benchmark stops. The table is written only to the benchmark export.

## Win-probability calibration

For the ensemble on C4:

- **(a)** the issued probability, the artifact's sigmoid method;
- **(a′)** the robust issued probability, the primary comparison. It is the mean over the 21-point bias grid of the issued probability at margin `m + (b_j − b_cal)`. `b_cal` is the stored `margin_bias`, the mean of the calibration margin residuals. The issued probability is `Φ((m + margin_bias)/σ)` before its sigmoid, so with `s = 0` and `b = b_cal` the rule reproduces (a).
- **(b)** the empirical count over the stored margin residuals, as they are;
- **(c)** the robust empirical count: the mean over the grid of `(#{m + b_j + r0_i > 0} + 0.5) / (n + 1)`, with `r0` the residuals centred on their median.

The primary comparison is (a′) against (a). For v3, (a) is `Φ(m/σ)` and the robust version averages `Φ((m + b_j)/σ)`. The robust version is evaluated only in seasons with at least two earlier out-of-sample seasons for its prior: 2024–25 and 2025–26. Each method reports the Brier score, log loss, ECE, a 10-bin reliability table, and the mean probability against the home win rate. Paired differences get block intervals. For every family that uses `b_cur`, the benchmark reports by month how many lines or games used `b_cur` and how many used the prior alone.

## Segments

Segments are exploratory. Each is compared with its complement:

1. back-to-back for either team;
2. a difference of 2 or more days since the previous game (games without both values are left out);
3. either team in its first 20 regular-season games;
4. either team in its last 20 regular-season games;
5. an absolute spread of 10 or more;
6. a total line in the top quintile of its season;
7. a total line in the bottom quintile of its season;
8. a five-model range in the top quartile (2025–26 only).

The quintile and quartile cut points use the whole season, so they are drawn after the fact. They define groups only and never enter a forecast. The models are the ensemble on C4 and v3 on C3 pooled (segments 1–7).

Each segment reports:

- the number of games;
- the model-minus-line MAE difference;
- the encompassing slope, inside and outside the segment;
- the hit rate of A and B lines under the robust rule at 1.91 (ensemble only).

The tested quantities are the segment-minus-complement differences of the MAE difference and of the slope. Each gets a block interval and a two-sided p-value: twice the smaller share of resamples on either side of zero, floored at one resample. A segment is tested only when at least 8 calendar blocks hold segment games and at least 8 hold complement games, the minimum of every block interval here. Otherwise its gaps are reported without an interval or p-value and it stays out of the Holm family. Resamples that draw no segment or no complement game are dropped and counted. The p-values are Holm-adjusted across the tested segments within each model, target and statistic. Hit rates get Wilson intervals only.

## Q1 cross-check

Dataset Q1 scores are compared with the verified ESPN labels for every joined game with a label from 2019–20 to 2025–26. The comparison reports the match rate per season and lists the mismatches.

## Reproduce

```powershell
$env:PYTHONPATH = 'src'
.\.venv\Scripts\python.exe -m nba_win_estimator.market_history ingest --source <path>\nba_2008-2026.csv
.\.venv\Scripts\python.exe -m nba_win_estimator.market_history benchmark
```

`ingest` copies the file to `data/market_history/raw/` under its SHA-256 and writes `data/market_history/manifests/dataset_a.json` once. Neither is ever replaced. Each run writes a new directory under `data/market_history/exports/`.

## Limitations

- The bookmaker and the timing of each line are unknown. A closing line contains more information than an opening line, so the comparison may be harsher or milder than one at the time a forecast would be used.
- All spread and total prices are assumed. Real prices, margins and limits vary.
- The tested ensemble is the fixed-protocol artifact, not the ensemble in production. The results describe the method and the protocol rather than the live model.
- The features use box scores as revised later, which can make retrospective forecasts slightly optimistic.
- The models have no injury, rest or lineup information, while the line usually reflects it.
- One season of v4 evidence (about 1,200 games) and about 660 games with moneylines limit the precision. Segments and many tables are compared, so some differences will be due to chance.
