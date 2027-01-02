"""Fixed texts the app shows next to model signals, T2 prices, fair odds and stale data. They repeat the README and the guides."""

from ..forecast_ledger import FAIR_ODDS_NOTE
from ..freshness import STALE

TIER_LABEL = "Model signal (unproven)"

TIER_NOTE = (
    "**The model signal is unproven: it is not a betting signal.** The side, EV and A/B/PASS label come from the "
    "stored price (robust bias v1), which stays fixed so that the closing-line-value test can measure it. Against "
    "historical bookmaker lines it found no edge: in the 2025–26 regular season (1,222 games) the 625 A and B total "
    "lines won 48.3% of settled bets at an assumed price of 1.91, where breaking even needs 52.4%; in the "
    "2022–23 to 2024–25 development seasons A and B won 49.9% (95% interval 47.8% to 52.0%). The Stage 10 "
    "recalibration study (docs/RECALIBRATION_PROTOCOL.md) found that the ensemble total adds nothing measurable to "
    "the line."
)

SIGNAL_LINE = "The grades come from the model signal, which has not been shown to beat the line."
CAUTIOUS_EV_TEXT = (
    "**Cautious EV**: EV if the model's recent average error is at the less favourable end of its likely range."
)
CASES_TEXT = (
    "One row per possible lineup. The stored grade of a line uses its worst case, and it is PASS when another case "
    "favours the other side. The main case, where an uncertain player plays, is a convention and not a measured rate."
)
RETURN_TOTAL_TEXT = (
    "After an absence of 10 games or more the Q1 lines of the game are graded PASS when he averaged at least 24 minutes before it; "
    "otherwise they keep their grade. The full-game total always keeps its grade, but no model knows about the return."
)
WINNER_TAB_TEXT = (
    "**A test, not advice.** In 16,082 games of 2009–10 to January 2023 a plain rating got a weight of only 0.07 beside the "
    "bookmaker's odds, and in Stage 22 (3,679 games of 2022–23 to 2024–25) our own chance got −0.01 (−0.20 to 0.20). Where the two "
    "differed by 5 percentage points or more, the bookmaker's chance was right. So a large EV here is almost always our error."
)
RADAR_TEXT = (
    "Your bookmaker's line is at least 1.5 points from the middle line of other bookmakers. No model of ours is used, and this is no "
    "grade and no stake. In older seasons such sides won 55% to 58%, and odds of 1.85 need 54.1%; the guide says why that is weak evidence."
)

T2_NOTE = (
    "**Price (T2 shrink to line).** This is the honest price of the line: the forecast is moved only w = {w:.2f} of "
    "the way from the line towards the ensemble total (95% interval 0.00 to 0.19, fitted on 5,942 lines of "
    "2020–21 to 2024–25), so P(over) stays close to one half. It shows **no measurable edge over the line**. It has "
    "no side, label or EV: the same default odds are assumed on both sides, so an EV would only reflect that "
    "assumption. T2 assumes the entered line is the bookmaker's main line; alternative lines are priced around it."
)

Q1_NO_T2_NOTE = (
    "Q1 lines have no T2 price: Stage 10 had no old Q1 lines to fit one on. The Q1 model signal below is unproven."
)

Q1_GRADES_TEXT = "**Q1 grades**: on real bookmaker lines from 2026, A and B did no better than blind bets."
NOTHING_TONIGHT_TEXT = (
    "**Nothing tonight is the normal answer.** With today's rule the gap to Pinnacle gave no bet at any of five looks in 505 games of 2026. "
    "So no fetch is needed only to look for bets: one look between 18:30 and 20:00 Poland time is enough."
)

LADDER_T2_TEXT = "Alternative lines priced with T2 around the stored main line."
LADDER_MODEL_TEXT = (
    "No line is stored: these alternative lines come from the model price (robust bias v1), which is **unproven**. "
    "Enter the main line to see the T2 price."
)

LINEUP_NOTE = (
    "**Lineup note.** The stored Q1 flags say {side} is missing two or more core players and the other team none. "
    "The full-game forecast does not know lineups. In 2022–23 to 2024–25, measured with who actually played, the "
    "forecast overrated a home team missing two or more core players against an opponent missing none by about "
    "4.3 points of margin (216 games), and underrated the home team by about 3.3 points when only the away team was "
    "depleted (224 games). This is information, not a correction."
)



def lineup_side(flags: dict | None) -> str:
    """'the home team' or 'the away team' when the stored flags are 2+ on one side and 0 on the other, else ''."""
    if not flags:
        return ""
    home, away = str(flags.get("home_missing") or ""), str(flags.get("away_missing") or "")
    if home == "2+" and away == "0":
        return "the home team"
    if away == "2+" and home == "0":
        return "the away team"
    return ""


DRIFT_TEXT = (
    "Warnings only: they never change a forecast, a price or a model. Log loss counts the Active ensemble's own "
    "forecasts issued while it is Active, so the count starts again after each activation or rollback. The total "
    "bias is compared with zero, allowing for ordinary season-to-season drift."
)

ENSEMBLE_GATE_TEXT = (
    "A newly trained ensemble is a Candidate: it is journaled beside the Active ensemble but never prices a line, "
    "never feeds Q1 and is never the main forecast. The gate judges it once, on the first 300 common settled games "
    "with fresh forecasts (at least 20 NBA dates, about six weeks). It passes when the upper 95% bounds of its "
    "log-loss and total-MAE differences from the Active are at most +0.010 and +0.30 points and its log loss is not "
    "worse than Elo. No metric from the Candidate's live forecasts is shown before the verdict. A passed Candidate "
    "becomes Active only through 8 Change Active Model, with a reason and CONFIRM, and only while the Active it was "
    "measured against is still Active. An equal Candidate passes about three times in four."
)

TRAINING_BACKTEST = "Training backtest, not gate evidence"
TRAINING_BACKTEST_TEXT = (
    f"{TRAINING_BACKTEST}: rows of a retrospective cohort come from the training run, on games played before the "
    "ensemble was registered. They are written once at training and are never the evidence of the ensemble gate, "
    "which is measured on later live forecasts only. An ensemble trained with 12 Train Ensemble Candidate has no such rows: "
    "it is fitted on every completed game."
)


def source_label(cohort: object) -> str:
    """The source of an ensemble comparison or PIT row: a training backtest, or live forecasts."""
    text = str(cohort or "")
    if text.startswith("retrospective"):
        return TRAINING_BACKTEST
    return "Live forecasts" if text.lower().startswith(("prospective", "demo prospective")) else ""


ENSEMBLE_ROLLBACK_NOTE = (
    "ROLLBACK SHADOW restores the previous Active ensemble and the Q1 model fitted on its base. It is refused when no "
    "such Q1 model exists; ROLLBACK SHADOW WITHOUT Q1 rolls back anyway, and Q1 then has no forecasts and no prices "
    "until 16 Fit Q1 Model fits one. **A rollback cannot be undone:** the ensemble it removes can never be activated "
    "again. New lines wait for the next Daily Update, which forecasts the games with the restored ensemble."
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

READ_ONLY_TEXT = "The app is not the input source yet: no operation can run. Switch it on the Data status page."

APP_SOURCE_TEXT = (
    "Input source: **app**. Inputs are saved under `data/inputs` and operations run from the Operations page. The "
    "app never writes the exports or the journal itself."
)

WORKBOOK_SOURCE_TEXT = (
    "The app is not the input source yet. The Inputs, Results, Settings and Operations pages are view-only until you "
    "switch the input source on the Data status page."
)

DEMO_INPUTS_TEXT = "Demo data is read-only: nothing can be saved or run."

SUMMARY_CHANGED_TEXT = (
    "You changed the main rules after seeing results, so a better number here proves nothing."
)

SUMMARY_PAST_TESTS = (
    "Past tests (the project's Stage 12 study): on full-game lines of 2022–23 to 2024–25, every one of these ways to "
    "choose bets, and a graded line picked at random, lost about 8 PLN per 100 PLN staked at odds of 1.85. Coin flips "
    "lose 7.50 PLN. That study had no Q1 lines."
)

SUMMARY_SCOREBOARD_TEXT = (
    "This is a scoreboard, not a recommendation. *Best per game* is the main strategy only because it places fewer "
    "bets than *Every pick*, not because it picks better."
)

SUMMARY_DESCRIBES_TEXT = (
    "Only one view gets a verdict: Best per game, stakes of 100, 100 and 0 PLN, all teams, all markets, the whole "
    "season. Many other views can be tried, and some will look good by luck."
)

SUMMARY_GRADES_TEXT = (
    "The grades are unproven. **A** and **B** are the model's own labels, and **PASS** means it sees no reason to bet. "
    "On full-game totals of 2022–23 to 2024–25, A and B won 49.7% and PASS 51.6% (Stage 12 study, odds of 1.85). In "
    "the 2025–26 test, 625 A and B picks on full-game totals won 48.3%, less than the 52.4% needed at the odds of 1.91 "
    "used there. Treat this page as a scoreboard, not as advice."
)

REPLAY_TEXT = (
    "Newest games first. **Actual** columns are the final scores; **forecast** columns are what the model forecast "
    "from the information before the game. The v3 total forecast has one input, the teams' prior scoring total. In a season's first "
    "games the teams have no scoring history yet, so that input is filled with the training median and every such "
    "game gets the same forecast total, about 223 to 224 points. Those rows are marked Imputed in Total input."
)

RECIPE_LABELS = {"five": "Five members: M1–M4 and M5b (default)", "four": "Four members: M1–M4"}
RECIPE_TEXT = (
    "M5b is the dynamic team-strength model of docs/TEAM_STRENGTH_PROTOCOL.md. Its parameters are fixed; training only "
    "fits its fusion weight and calibration with those of M1–M4. Choose four members only when M5b has a problem. The "
    "recipe cannot be changed after training."
)
