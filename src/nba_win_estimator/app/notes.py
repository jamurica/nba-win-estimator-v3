"""Fixed texts the app shows next to tiers, fair odds and stale data. They repeat the README and the guides."""

from ..forecast_ledger import FAIR_ODDS_NOTE
from ..freshness import STALE

TIER_LABEL = "Tier (model assessment)"

TIER_NOTE = (
    "**Tiers are model assessments, not betting signals.** In a research benchmark against historical bookmaker "
    "lines, the line was more accurate than every model: in the 2025–26 regular season (1,222 games) the ensemble's "
    "mean absolute error on the total was 15.09 points, against 14.58 for the line. With the robust bias rule, the "
    "625 tier A and B total lines won 48.3% of settled bets, a return of −7.7% of stakes at an assumed price of "
    "1.91; breaking even needs 52.4%. See the market benchmark protocol (docs/MARKET_BENCHMARK_PROTOCOL.md)."
)

FAIR_ODDS_TEXT = (
    f"{FAIR_ODDS_NOTE} In 2025–26 the issued ensemble probability was over-confident at the extremes: where it gave "
    "the home team 0.90 to 1.00, it predicted 0.93 on average and the home team won 0.82 of those games. **Fair odds "
    "for big favourites are too short.** The live reliability table is on the Evaluation page."
)

STALE_TEXT = (
    f"**{STALE}.** The box scores behind an ensemble forecast did not reach the latest completed NBA date. The "
    "forecast is still issued and journaled, but no line is priced with it, and evaluations report it separately."
)

SMALL_SAMPLE_TEXT = "Fewer than 30 settled games: treat the rates as preliminary."

DEMO_TEXT = (
    "**Demo data.** Every team, fixture, forecast, line and score here is fictional, written for this demo. "
    "Nothing is read from a private data directory."
)

READ_ONLY_TEXT = (
    "The app reads the exports and the journal and never writes them. Enter inputs and run operations in the "
    "workbooks and `update_forecasts.cmd` until the input source is switched to the app."
)

APP_SOURCE_TEXT = (
    "Input source: **app**. Inputs are saved under `data/inputs` and operations run from the Operations page. The "
    "workbooks refresh as view-only copies. The app never writes the exports or the journal itself."
)

WORKBOOK_SOURCE_TEXT = (
    "Input source: **workbooks**. The Inputs, Results, Settings and Operations pages are view-only. Switch the "
    "input source on the Data status page to enter inputs and run operations here."
)

DEMO_INPUTS_TEXT = "Demo data is read-only: nothing can be saved or run."

REPLAY_TEXT = (
    "Newest games first. **Actual** columns are the final scores; **forecast** columns are what the model forecast "
    "from the information before the game. The v3 total forecast has one input, the teams' prior scoring total. In a season's first "
    "games the teams have no scoring history yet, so that input is filled with the training median and every such "
    "game gets the same forecast total, about 223 to 224 points. Those rows are marked Imputed in Total input."
)
