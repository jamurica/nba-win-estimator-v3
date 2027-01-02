"""Evaluation: settled lines, Q1, closing line value, win-probability calibration, model comparison and history, as
exported."""

import altair as alt
import pandas as pd
import streamlit as st

from nba_win_estimator import (
    app_inputs,
    bets_store,
    closing_lines,
    line_value,
    matchups_store,
    odds_step,
    promised,
    rare,
)
from nba_win_estimator.app import (
    clv_books,
    coupons,
    demo_bets,
    notes,
    ui,
    views,
)
from nba_win_estimator.app.input_wizard import number
from nba_win_estimator.app.matchups_rows import LABELS as STATISTICS
from nba_win_estimator.app.real_chance import needed_move
from nba_win_estimator.app.summary import plural
from nba_win_estimator.bias_pricing import CASES_METHOD, METHOD_LABELS
from nba_win_estimator.matchups_live import MIN_EVALUATED
from nba_win_estimator.player_status import MIN_PLAYERS

current = ui.page_header("Evaluation", "Every figure here is computed by the pipeline and read from its exports.")
market, q1, kept, clv, win, comparison, history, player_tab, winner_tab, rare_tab, view_tab = st.tabs(
    ["Total lines", "Q1", "Promised and real", "Closing line value", "Win probability", "Model comparison", "History",
     "Players", "Winner (Test)", "Rare situations", "My view"])


REPLAY_IMPUTED = "Imputed (no scoring history yet)"


def _choice(label: str, rows: list[dict], column: str, preferred: str | None = None, key: str = "") -> str | None:
    values = sorted({row[column] for row in rows if row.get(column)})
    if not values:
        return None
    index = values.index(preferred) if preferred in values else 0
    return st.selectbox(label, values, index=index, key=key or f"{key}_{column}")


def _preliminary(rows: list[dict], settled: str) -> list[dict]:
    return [{**row, "sample": ui.small_sample(row.get(settled))} for row in rows]


def _reliability(rows: list[dict], predicted: str, observed: str, count: str) -> None:
    points = ui.frame(rows, {predicted: "Predicted", observed: "Observed", count: "Games"},
                      numeric=(predicted, observed, count)).dropna()
    if points.empty:
        return
    diagonal = alt.Chart(pd.DataFrame({"Predicted": [0, 1], "Observed": [0, 1]})).mark_line(
        strokeDash=[4, 4], color="gray").encode(x="Predicted", y="Observed")
    dots = alt.Chart(points).mark_circle().encode(
        x=alt.X("Predicted", scale=alt.Scale(domain=[0, 1])), y=alt.Y("Observed", scale=alt.Scale(domain=[0, 1])),
        size="Games", tooltip=["Predicted", "Observed", "Games"])
    st.altair_chart(diagonal + dots, width="stretch")


EVALUATION_COLUMNS = {
    "segment": "Model signal", "lines": "Lines", "settled": "Settled", "wins": "Wins", "losses": "Losses",
    "pushes": "Pushes", "hit_rate": "Hit rate", "hit_rate_low95": "Hit rate 95% low",
    "hit_rate_high95": "Hit rate 95% high", "profit_units": "Profit (units)", "roi": "Return", "mean_odds": "Mean odds",
    "stale_excluded": "Stale excluded", "sample": "Sample", "sample_note": "Note",
}
EVALUATION_FORMATS = {"hit_rate": ui.PROBABILITY, "hit_rate_low95": ui.PROBABILITY, "hit_rate_high95": ui.PROBABILITY,
                      "profit_units": "%+.2f", "roi": ui.PROBABILITY, "mean_odds": ui.ODDS}

with market:
    ui.tier_note()
    table = ui.table("market_evaluation")
    if ui.available(table):
        left, middle, right = st.columns(3)
        with left:
            status = _choice("Data status", table.rows, "data_status", "Fresh", key="market_status")
        with middle:
            method = _choice("Pricing method", table.rows, "method", "As recorded", key="market_method")
        with right:
            window = _choice("Window", table.rows, "window", "all", key="market_window")
        rows = ui.rows_where(table, data_status=status, method=method, window=window)
        ui.show(_preliminary(rows, "settled"), EVALUATION_COLUMNS, formats=EVALUATION_FORMATS, key="market_eval")
        st.caption("Point accuracy of the same settled games: ensemble total against the line.")
        ui.show(rows[:1], {"point_games": "Games", "ensemble_total_mae": "Ensemble total MAE",
                           "line_total_mae": "Line total MAE", "ensemble_mean_error": "Ensemble mean error",
                           "line_mean_error": "Line mean error", "brier_over": "Brier P(over)",
                           "brier_baseline": "Brier baseline"},
                formats={"ensemble_total_mae": "%.2f", "line_total_mae": "%.2f", "ensemble_mean_error": "%+.2f",
                         "line_mean_error": "%+.2f", "brier_over": "%.4f", "brier_baseline": "%.4f"},
                key="market_points")
    t2 = ui.table("market_t2_evaluation")
    if ui.available(t2, quiet=True):
        st.subheader("Probability of over: stored price, T2 and a coin flip")
        ui.show(_preliminary(t2.rows, "probability_games"), {
            "data_status": "Data status", "window": "Window", "probability_games": "Lines",
            "t0_log_loss_over": "Log loss, stored price", "t2_log_loss_over": "Log loss, T2",
            "log_loss_baseline": "Log loss, 0.5", "t0_brier_over": "Brier, stored price", "t2_brier_over": "Brier, T2",
            "brier_baseline": "Brier, 0.5", "sample": "Sample", "sample_note": "Note",
        }, formats={name: "%.4f" for name in ("t0_log_loss_over", "t2_log_loss_over", "log_loss_baseline",
                                              "t0_brier_over", "t2_brier_over", "brier_baseline")},
            key="market_t2_eval")
        st.caption("The same fresh settled lines as the As recorded All lines row, pushes left out; lower is better. "
                   "Stored price is the price each line was recorded with (robust bias v1 for new lines). "
                   "Descriptive only: no decision follows from this table.")
    calibration = ui.table("market_calibration")
    if ui.available(calibration, quiet=True):
        st.subheader("P(over) calibration")
        _reliability(calibration.rows, "mean_p_over", "observed_over_rate", "games")
    totals = ui.table("total_calibration")
    if ui.available(totals, quiet=True):
        st.subheader("Ensemble total PIT")
        ui.show([{**row, "source": notes.source_label(row.get("cohort"))} for row in totals.rows],
                {"cohort": "Cohort", "source": "Source", "model_version": "Model", "games": "Games", "bin": "Bin",
                              "share": "Share", "expected_share": "Expected", "coverage_80": "80% coverage",
                              "coverage_95": "95% coverage"},
                formats={"share": ui.PROBABILITY, "expected_share": ui.PROBABILITY, "coverage_80": ui.PROBABILITY,
                         "coverage_95": ui.PROBABILITY}, key="market_pit")
        if any(notes.source_label(row.get("cohort")) == notes.TRAINING_BACKTEST for row in totals.rows):
            st.caption(notes.TRAINING_BACKTEST_TEXT)

with q1:
    ui.tier_note()
    ui.q1_grades_note()
    points = ui.table("q1_point_evaluation")
    if ui.available(points):
        left, middle, right = st.columns(3)
        with left:
            status = _choice("Data status", points.rows, "data_status", "Fresh", key="q1p_status")
        with middle:
            window = _choice("Window", points.rows, "window", "all", key="q1p_window")
        with right:
            flags = _choice("Flag group", points.rows, "flag_group", "All", key="q1p_flags")
        rows = ui.rows_where(points, data_status=status, window=window, flag_group=flags)
        ui.show(_preliminary(rows, "games"), {
            "target": "Target", "games": "Games", "b0_mae": "B0 MAE", "offsets_mae": "B0+offsets MAE",
            "line_observations": "Lines", "line_mae": "Line MAE", "offsets_mae_line_games": "B0+offsets MAE, line games",
            "sample": "Sample", "sample_note": "Note",
        }, formats={"b0_mae": "%.2f", "offsets_mae": "%.2f", "line_mae": "%.2f", "offsets_mae_line_games": "%.2f"},
            key="q1_points")
    priced = ui.table("q1_market_evaluation")
    if ui.available(priced, quiet=True):
        st.subheader("Q1 lines")
        columns = st.columns(4)
        selected = {}
        for column, (name, label, preferred) in zip(columns, (
                ("data_status", "Data status", "Fresh"), ("method", "Pricing method", "As recorded"),
                ("window", "Window", "all"), ("market", "Market", "total")), strict=True):
            with column:
                selected[name] = _choice(label, priced.rows, name, preferred, key=f"q1m_{name}")
        rows = [row for row in ui.rows_where(priced, **selected) if row.get("flag_group") in (None, "All")] \
            or ui.rows_where(priced, **selected)
        ui.show(_preliminary(rows, "settled"), {"flag_group": "Flag group", **EVALUATION_COLUMNS},
                formats=EVALUATION_FORMATS, key="q1_market")
        if any(row.get("method") == METHOD_LABELS[CASES_METHOD] for row in priced.rows):
            st.caption(f"*{METHOD_LABELS[CASES_METHOD]}* grades a line by its worst lineup when a core player was "
                       "uncertain, and as PASS before a first game back. All other lines are the same under both names.")
    players = ui.table("q1_player_evaluation")
    if ui.available(players, quiet=True):
        st.subheader("Did the uncertain players play?")
        ui.show(players.rows, {
            "row": "Marked before tipoff", "players": "Player games", "waiting": "Waiting", "played": "Played",
            "did_not_play": "Did not play", "played_share": "Share played", "share_low95": "95% low",
            "share_high95": "95% high", "note": "Note",
        }, formats={"players": ui.COUNT, "waiting": ui.COUNT, "played": ui.COUNT, "did_not_play": ui.COUNT,
                    "played_share": ui.PROBABILITY, "share_low95": ui.PROBABILITY, "share_high95": ui.PROBABILITY},
            key="q1_player_eval", alt="How often players marked Uncertain, or back from a long absence, really played")
        st.caption(f"A player counts once per game, with the last status stored before tipoff. Shares appear from "
                   f"{MIN_PLAYERS} settled players; until then there is no conclusion. The main case of a Q1 price "
                   "assumes that an uncertain player plays. This record will show whether that is right.")

with kept:
    table = ui.table("promised_results")
    if ui.available(table):
        st.markdown("**Did A and B lines win as often as their prices promised?**")
        ui.show(table.rows, {
            "market": "Market", "lines": "Won or lost", "pushes": "Pushes", "promised_rate": "Promised win rate",
            "real_rate": "Real win rate", "real_low95": "Real, 95% low", "real_high95": "Real, 95% high",
            "difference": "Real less promised", "note": "Note",
        }, formats={"lines": ui.COUNT, "pushes": ui.COUNT, "promised_rate": ui.PROBABILITY, "real_rate": ui.PROBABILITY,
                    "real_low95": ui.PROBABILITY, "real_high95": ui.PROBABILITY, "difference": ui.PROBABILITY},
            key="promised_results", alt="The win rate that A and B lines promised, and the real one, by market")
        st.caption(f"Settled A and B lines from fresh forecasts, as recorded, without pushes. The promised rate is the mean "
                   f"chance the stored prices gave to their side. Below {promised.MIN_LINES} lines there is no conclusion. "
                   "Later, a promise above the whole 95% range means that the prices promise too much. The table only "
                   "describes: no price or grade follows from it.")

CLV_COLUMNS = {
    "segment": "Segment", "lines": "Lines", "with_close": "With closing line", "without_close": "No closing line",
    "mean_clv": "Mean CLV (points)", "mean_clv_low95": "95% low", "mean_clv_high95": "95% high",
    "interval_unit": "Resampled by", "interval_groups": "Groups", "positive_share": "Positive",
    "positive_low95": "Positive 95% low", "positive_high95": "Positive 95% high", "zero_share": "At zero",
    "negative_share": "Negative", "reading": "Reading", "sample_note": "Note",
}
CLV_FORMATS = {"mean_clv": "%+.2f", "mean_clv_low95": "%+.2f", "mean_clv_high95": "%+.2f", "positive_share": ui.PROBABILITY,
               "positive_low95": ui.PROBABILITY, "positive_high95": ui.PROBABILITY, "zero_share": ui.PROBABILITY,
               "negative_share": ui.PROBABILITY}


def _primary_text(row: dict | None) -> str:
    """The pre-registered reading, from the export's primary row."""
    every = closing_lines.READ_EVERY
    rule = (f"The one pre-registered reading is Total, As recorded, Fresh, A+B. It is made only at {every}, {2 * every}, "
            f"{3 * every}... lines with a closing line and stays until the next one. It says Edge indicated when the whole "
            "99% interval of the mean CLV is above zero. That interval is the wider of two, one by NBA dates and one by "
            f"14-day blocks, and needs at least {closing_lines.MIN_DATES} dates and {closing_lines.READ_BLOCKS} blocks.")
    if not row or row.get("next_reading_lines") in (None, ""):
        return rule + " It appears here after the next run."
    now, upcoming = number(row.get("with_close")) or 0, number(row["next_reading_lines"])
    if not number(row.get("reading_lines")):
        return f"**{row['reading']}**: {now:.0f} of {upcoming:.0f} lines with a closing line. {rule}"
    low, high = number(row.get("reading_low99")), number(row.get("reading_high99"))
    interval = f"99% {low:+.2f} to {high:+.2f}" if low is not None and high is not None else "no interval yet"
    return (f"**{row['reading']}**, read at {number(row['reading_lines']):.0f} lines on {row['reading_at_utc'][:10]}: mean "
            f"CLV {number(row['reading_mean_clv']):+.2f} points, {interval}. The next reading is at {upcoming:.0f} lines, "
            f"there are {now:.0f} now. {rule}")


def _needed_text() -> str:
    """How far the closing line has to move my way before a bet at my default odds pays."""
    odds = app_inputs.default_odds(current.data_dir)["full"]
    points = needed_move(odds, line_value.load()[line_value.FULL])
    return (f"**What a bet needs:** at your default odds of {odds:.2f} a bet on a total pays from a mean CLV of about "
            f"{points:+.1f} points, before tax. A smaller edge can be real and still lose money.")


with clv:
    st.caption("CLV compares our line with the closing line, the last line before tipoff: closing minus our line "
               "for OVER, our line minus closing for UNDER, in points. Lines with no closing line are counted, "
               "not scored. It does not depend on the result, so it settles faster than the return.")
    evaluation = ui.table("clv_evaluation")
    if ui.available(evaluation):
        primary = next((row for row in evaluation.rows if row.get("primary") == "Yes"), None)
        st.info(f"{_primary_text(primary)}\n\n{_needed_text()}", icon=":material/flag:")
        if start := odds_step.start_date(ui.market_entries(current)[0]):
            st.caption(f"The reading counts the A and B lines from NBA date **{start}**, the first date after the automatic closing lines "
                       "were switched on. The tables below describe every line.")
        left, middle, right = st.columns(3)
        with left:
            status = _choice("Data status", evaluation.rows, "data_status", "Fresh", key="clv_status")
        with middle:
            method = _choice("Pricing method", evaluation.rows, "method", "As recorded", key="clv_method")
        with right:
            market_name = _choice("Market", evaluation.rows, "market", "Total", key="clv_market")
        rows = ui.rows_where(evaluation, data_status=status, method=method, market=market_name)
        ui.show(rows, CLV_COLUMNS, formats=CLV_FORMATS, key="clv_eval")
        st.caption("These figures follow every import and only describe: many rows, looked at every day, show edges by "
                   "chance. Their 95% interval resamples whole 14-day blocks once there are 8 of them, otherwise whole "
                   "NBA dates from 20 dates; below that there is no interval. Positive, at zero and negative "
                   "share the same count: every line with a closing line.")
    lines = ui.table("clv_lines")
    if ui.available(lines, quiet=True):
        books = clv_books.by_book(lines.rows, ui.market_entries(current)[0])
        if any(row.book != clv_books.BY_HAND for row in books):
            st.markdown("**By the bookmaker of your line**")
            st.table(pd.DataFrame([{
                "Bookmaker": row.book, "Lines": row.market, "A and B lines": str(row.lines), "With closing line": str(row.closed),
                "Mean CLV (points)": "–" if row.mean is None else f"{row.mean:+.2f}", "Above 0": "–" if row.positive is None else f"{row.positive:.0%}",
            } for row in books]), hide_index=True, border="horizontal", alt="Closing line value by the bookmaker of my line")
            st.caption("Description only: the readings above take every line, whatever its bookmaker. The closing line is Pinnacle's, so lines "
                       "of a bookmaker that differs more from Pinnacle move more, both ways.")
        with st.expander(f"Closing line value by line ({len(lines.rows)} priced lines)"):
            ui.show(lines.rows, {
                "game_date": "NBA date", "matchup": "Game", "market": "Market", "data_status": "Data", "line": "Line",
                "side": "Side", "tier": notes.TIER_LABEL, "closing_line": "Closing line", "closing_revision": "Revision",
                "closing_recorded_pl": "Closing entered (Poland)", "clv": "CLV", "robust_clv": "CLV, robust bias",
                "previous_clv": "CLV, calibration median",
            }, formats={"line": ui.POINTS, "closing_line": ui.POINTS, "clv": "%+.1f", "robust_clv": "%+.1f",
                        "previous_clv": "%+.1f"}, key="clv_lines")
        ui.q1_grades_note(any(str(row.get("market") or "").startswith("Q1") for row in lines.rows))

with win:
    ui.fair_odds_note()
    calibration = ui.table("win_calibration")
    if ui.available(calibration):
        summary = ui.rows_where(calibration, row_type="summary")
        ui.show(_preliminary(summary, "games"), {
            "cohort": "Cohort", "phase": "Phase", "variant": "Model", "model_version": "Version", "games": "Games",
            "brier_score": "Brier", "log_loss": "Log loss", "ece": "ECE", "mean_probability": "Mean home win",
            "home_win_rate": "Home win rate", "sample": "Sample",
        }, formats={"brier_score": "%.4f", "log_loss": "%.4f", "ece": "%.4f", "mean_probability": ui.PROBABILITY,
                    "home_win_rate": ui.PROBABILITY}, key="win_summary")
        bins = [row for row in calibration.rows if row.get("row_type") != "summary"]
        if bins:
            cohort = _choice("Cohort", bins, "cohort", "Prospective common games", key="win_cohort")
            variant = _choice("Model", [row for row in bins if row.get("cohort") == cohort], "variant", "ensemble",
                              key="win_variant")
            chosen = [row for row in bins if row.get("cohort") == cohort and row.get("variant") == variant]
            _reliability(chosen, "mean_prediction", "observed_rate", "count")
            ui.show(chosen, {"bin_low": "From", "bin_high": "To", "count": "Games", "mean_prediction": "Predicted",
                             "observed_rate": "Observed"},
                    formats={"bin_low": "%.1f", "bin_high": "%.1f", "mean_prediction": "%.3f",
                             "observed_rate": "%.3f"}, key="win_bins")
        else:
            st.caption("Reliability bins appear from 100 games.")
    st.subheader("Learning monitor")
    monitor = ui.table("learning_monitor")
    if ui.available(monitor, quiet=True):
        ui.show(monitor.rows, {"model_version": "Model", "window": "Window", "settled": "Settled",
                               "log_loss": "Log loss", "brier": "Brier", "accuracy": "Accuracy", "ece_10": "ECE",
                               "margin_mae": "Margin MAE", "total_mae": "Total MAE"},
                formats={"log_loss": "%.4f", "brier": "%.4f", "accuracy": ui.PROBABILITY, "ece_10": "%.4f",
                         "margin_mae": "%.2f", "total_mae": "%.2f"}, key="learning_monitor")
    paired = ui.table("learning_comparison")
    if ui.available(paired, quiet=True):
        st.caption("Paired comparison on common settled games")
        ui.show(paired.rows, {column: column.replace("_", " ").capitalize() for column in paired.header},
                key="learning_comparison")

with comparison:
    table = ui.table("ensemble_comparison")
    if ui.available(table):
        cohort = _choice("Cohort", table.rows, "cohort", key="comparison_cohort")
        if notes.source_label(cohort) == notes.TRAINING_BACKTEST:
            st.info(notes.TRAINING_BACKTEST_TEXT, icon=":material/history:")
        ui.show([{**row, "source": notes.source_label(row.get("cohort"))} for row in ui.rows_where(table, cohort=cohort)], {
            "source": "Source", "variant": "Model", "model_version": "Version", "season_end_year": "Season", "phase": "Phase",
            "games": "Games", "coverage": "Coverage", "stale_games": "Stale games", "mae_home_points": "Home MAE",
            "mae_away_points": "Away MAE", "mae_margin": "Margin MAE", "mae_total": "Total MAE",
            "log_loss": "Log loss", "brier_score": "Brier", "ece": "ECE", "coverage_total_80": "Total 80% coverage",
            "coverage_total_95": "Total 95% coverage",
        }, formats={"coverage": ui.PROBABILITY, "mae_home_points": "%.2f", "mae_away_points": "%.2f",
                    "mae_margin": "%.2f", "mae_total": "%.2f", "log_loss": "%.4f", "brier_score": "%.4f",
                    "ece": "%.4f", "coverage_total_80": ui.PROBABILITY, "coverage_total_95": ui.PROBABILITY},
            key="comparison_rows")
    q1_table = ui.table("q1_model_comparison")
    if ui.available(q1_table, quiet=True):
        st.subheader("Q1 models")
        ui.show(q1_table.rows, {column: column.replace("_", " ").capitalize() for column in q1_table.header},
                key="comparison_q1")

with history:
    live = ui.table("live_quality")
    if ui.available(live, quiet=True):
        st.subheader("Live quality")
        ui.show(live.rows, {"cohort": "Cohort", "model_version": "Model", "games": "Games",
                            "log_loss": "Log loss", "brier": "Brier", "accuracy": "Accuracy", "ece_10": "ECE",
                            "margin_mae": "Margin MAE", "total_mae": "Total MAE"},
                formats={"log_loss": "%.4f", "brier": "%.4f", "accuracy": ui.PROBABILITY, "ece_10": "%.4f",
                         "margin_mae": "%.2f", "total_mae": "%.2f"}, key="history_live")
    quality = ui.table("history_quality")
    if ui.available(quality, quiet=True):
        st.subheader("Historical quality (holdout)")
        ui.show(quality.rows, {"cohort": "Cohort", "season_end_year": "Season", "model_version": "Model",
                               "games": "Games", "log_loss": "Log loss", "brier": "Brier", "accuracy": "Accuracy",
                               "margin_mae": "Margin MAE", "total_mae": "Total MAE"},
                formats={"log_loss": "%.4f", "brier": "%.4f", "accuracy": ui.PROBABILITY, "margin_mae": "%.2f",
                         "total_mae": "%.2f"}, key="history_quality")
    replay = ui.table("history_forecasts")
    if ui.available(replay, quiet=True):
        st.subheader("Historical replay")
        seasons = sorted({row["season_end_year"] for row in replay.rows if row.get("season_end_year")})
        season = _choice("Season", replay.rows, "season_end_year", preferred=seasons[-1] if seasons else None,
                         key="replay_season")
        games = sorted(ui.rows_where(replay, season_end_year=season), key=lambda row: row.get("game_date") or "",
                       reverse=True)
        if "prior_scoring_total" in replay.header:
            for row in games:
                row["total_input"] = "" if row.get("prior_scoring_total") else REPLAY_IMPUTED
        ui.show(games, {
            "game_date": "Date", "matchup": "Game", "observed_home_points": "Home (actual)",
            "observed_away_points": "Away (actual)", "observed_margin": "Margin (actual)",
            "observed_total": "Total (actual)", "projected_margin": "Margin (forecast)",
            "projected_total": "Total (forecast)", "total_input": "Total input",
            "p_selected_home": "Home win (forecast)", "model_version": "Model",
        }, formats={"observed_home_points": ui.COUNT, "observed_away_points": ui.COUNT,
                    "observed_margin": "%+d", "observed_total": ui.COUNT, "p_selected_home": ui.PROBABILITY,
                    "projected_margin": ui.SIGNED, "projected_total": ui.POINTS}, key="history_replay")
        st.caption(notes.REPLAY_TEXT)
    st.caption(notes.SMALL_SAMPLE_TEXT)

with player_tab:
    st.markdown("**Are the player forecasts of the Matchups page closer than the season average?**")
    try:
        saved = matchups_store.latest(matchups_store.read(matchups_store.store_path(current.data_dir),
                                                          matchups_store.EVALUATION)).get("players")
    except matchups_store.MatchupsError as error:
        saved = None
        st.error(str(error))
    if saved is None or not saved.body["rows"]:
        st.info("No finished game with a saved player forecast yet. Daily Update fills this in.")
    else:
        found = saved.body
        st.metric("Player-games", found["player_games"], width="content")
        ui.show([{**row, "statistic": STATISTICS[row["statistic"]]} for row in found["rows"]], {
            "statistic": "Statistic", "forecast_error": "Average error, forecast",
            "average_error": "Average error, season average", "mean_miss": "Real less forecast",
        }, formats={"forecast_error": "%.2f", "average_error": "%.2f", "mean_miss": "%+.2f"}, key="matchups_evaluation",
            alt="The average error of the player forecasts next to that of the season average, by statistic")
        st.caption(("" if found["enough"] else f"**No conclusion below {MIN_EVALUATED} player-games.** ")
                   + "The last forecast saved before each tipoff, for players who played. A smaller error is better. A "
                     "player with fewer than five games this season has the average of his last 82 games instead. In a "
                     "game with an uncertain teammate the case where he plays counts. No betting rule follows from this.")

with winner_tab:
    st.markdown("**Is our win chance better than the bookmaker's?** A test without stakes, apart from every other count of the program.")
    summary = ui.table("winner_evaluation")
    if ui.available(summary):
        chances = ui.rows_where(summary, part="chances")
        every = number(next((row.get("games") for row in chances if row.get("version") == rare.ALL), None)) or 0
        st.metric("Finished games with the odds of both teams", f"{every:.0f}", width="content")
        ui.show(chances, {
            "version": "Games", "games": "Count", "our_log_loss": "Log loss, ours", "book_log_loss": "Log loss, bookmaker",
            "log_loss_difference": "Ours less bookmaker", "log_loss_low": "99% low", "log_loss_high": "99% high", "our_brier": "Brier, ours",
            "book_brier": "Brier, bookmaker", "brier_difference": "Ours less bookmaker, Brier", "brier_low": "Brier 99% low",
            "brier_high": "Brier 99% high", "note": "Note",
        }, formats={"games": ui.COUNT, **{name: "%.4f" for name in ("our_log_loss", "book_log_loss", "our_brier", "book_brier")},
                    **{name: "%+.4f" for name in ("log_loss_difference", "log_loss_low", "log_loss_high", "brier_difference", "brier_low",
                                                  "brier_high")}},
            key="winner_chances", alt="Log loss and Brier score of our chance and the bookmaker's on the same games")
        st.caption("Lower is better, so a negative difference favours our chance. Both use what was known before tipoff: the last ensemble "
                   "forecast and your last odds, with the margin removed. The 99% interval is the wider of two, by NBA date and by 14-day "
                   "block; it needs 20 dates and 3 blocks.")
        st.markdown("**The paper record**: one unit on every side with that EV, at your last odds before tipoff")
        ui.show(ui.rows_where(summary, part="paper"), {
            "row": "Sides", "version": "Games", "bets": "Bets", "won": "Won", "our_chance": "Our chance", "book_chance": "Bookmaker's chance",
            "real_share": "Really won", "profit": "Profit, units", "mean_profit": "Profit per unit", "note": "Note",
        }, formats={"bets": ui.COUNT, "won": ui.COUNT, "our_chance": ui.PROBABILITY, "book_chance": ui.PROBABILITY,
                    "real_share": ui.PROBABILITY, "profit": "%+.2f", "mean_profit": "%+.3f"},
            key="winner_paper", alt="The paper record of the winner test by EV and by Clean and Check games")
        st.caption(f"No conclusion below {rare.WINNER_GAMES} games, for each version apart. Clean games had none of the known reasons why our "
                   "forecast may be wrong. In older data only about one game in six was Clean.")
    games = ui.table("winner_games")
    if ui.available(games, quiet=True):
        with st.expander(f"Winner test by game ({len(games.rows)})"):
            ui.show(games.rows, {
                "game_date": "NBA date", "matchup": "Game", "home_odds": "Odds home", "away_odds": "Odds away", "home_chance": "Our chance home",
                "book_home_chance": "Bookmaker's chance home", "ev_home": "EV home", "ev_away": "EV away", "verdict": "Our error?",
                "reasons": "Why", "winner": "Winner", "closing_home_odds": "Closing odds home", "closing_away_odds": "Closing odds away",
            }, formats={"home_odds": ui.ODDS, "away_odds": ui.ODDS, "home_chance": ui.PROBABILITY, "book_home_chance": ui.PROBABILITY,
                        "ev_home": "%+.3f", "ev_away": "%+.3f", "closing_home_odds": ui.ODDS, "closing_away_odds": ui.ODDS},
                key="winner_games")

with rare_tab:
    st.markdown("**Three rare situations, recorded without stakes.** The rules were fixed before the first case and are never tuned.")
    st.markdown("- **R1**: your total is at least 1.5 points from the market line; the side it favours at your odds.\n"
                "- **R2**: the same for the handicap.\n"
                f"- **R3**: the winner at odds of {rare.LONG_ODDS:.2f} or more while our fair odds are {rare.FAIR_ODDS:.2f} or less.")
    summary = ui.table("rare_evaluation")
    if ui.available(summary):
        def _reading(row: dict) -> str:
            text, low, high = row.get("reading") or "", number(row.get("reading_low")), number(row.get("reading_high"))
            count, following = number(row.get("reading_cases")) or 0, number(row.get("next_reading_cases")) or 0
            if count:
                interval = f", {low:+.2f} to {high:+.2f}" if low is not None and high is not None else ""
                return f"{text} at {count:.0f} cases{interval}; next at {following:.0f}"
            return f"{text}: {number(row.get('with_close')) or 0:.0f} of {following:.0f} cases with a closing value"

        ui.show([{**row, "reading": _reading(row)} for row in summary.rows], {
            "rule": "Rule", "name": "Situation", "cases": "Cases", "won": "Won", "lost": "Lost", "push": "Push", "needed": "Needed",
            "mean_profit": "Profit per unit", "with_close": "With closing value", "mean_movement": "Movement toward the side", "unit": "In",
            "reading": "Reading", "open": "Open", "not_checked": "Not checked",
        }, formats={**{name: ui.COUNT for name in ("cases", "won", "lost", "push", "with_close", "open", "not_checked")},
                    "needed": ui.PROBABILITY, "mean_profit": "%+.3f", "mean_movement": "%+.2f"},
            key="rare_summary", alt="Cases, results and the movement of the closing line for each rare situation")
        st.caption(f"The conclusion comes only from the movement of the closing line toward the side, read at {rare.READ_EVERY}, "
                   f"{2 * rare.READ_EVERY}, {3 * rare.READ_EVERY}... cases. Because three rules are tested, the interval is wider: 99.67% instead "
                   "of 99%, the wider of the one by NBA date and the one by 14-day block. Without closing values there are only counts. A rule "
                   "never becomes a proposal by itself.")
    found = ui.table("rare_cases")
    if ui.available(found, quiet=True):
        with st.expander(f"The cases ({len(found.rows)})"):
            ui.show(found.rows, {
                "rule": "Rule", "game_date": "NBA date", "matchup": "Game", "side": "Side", "my_line": "Your line", "market_line": "Market line",
                "market_source": "Market line from",
                "odds": "Odds", "default_odds": "Default odds", "fair_odds": "Our fair odds", "state": "State", "result": "Result",
                "profit": "Profit", "closing": "Closing value", "movement": "Movement",
            }, formats={"my_line": ui.POINTS, "market_line": ui.POINTS, "odds": ui.ODDS, "fair_odds": ui.ODDS, "profit": "%+.2f",
                        "closing": "%.1f", "movement": "%+.1f"}, key="rare_cases")

with view_tab:
    st.caption("What you wrote on the page My view before the games. It changes no proposal, stake or forecast: nothing in the program "
               "reads it.")
    bets_path = bets_store.bets_path(current.data_dir)
    try:
        bets_entries = bets_store.read(bets_path, read_only=current.demo)
    except bets_store.BetsError as error:
        st.error(str(error), title="Your views cannot be read")
        bets_entries = ()
    rows = lambda key: ui.table(key).rows  # noqa: E731
    if current.demo:  # The scores of the whole fictional season, as on My bets.
        rows = demo_bets.reader(rows, demo_bets.NO_EDGE)
    scores = coupons.read_scores(rows)
    judged = views.judge(views.read(bets_entries, scores.fixtures), scores, views.closing_lines_of(rows("clv_lines")),
                         ui.market_entries(current)[0])
    everything, verdict = views.group(judged), views.reading(judged, bets_entries)
    if verdict.fresh and not current.demo:  # A reading is made once, from the views it names.
        try:
            bets_store.save(bets_path, views.reading_changes(verdict), now=ui.now())
        except bets_store.BetsError:
            pass  # The next visit stores it.
    if not judged:
        st.info("No view yet. Write one on the page My view before a game starts, also when you do not bet: otherwise only your bets "
                "would be judged.", icon=":material/psychology:")
    else:
        st.markdown(views.reading_text(verdict, everything.compared))
        if everything.decided:
            sides = [f"{everything.right} of {everything.decided} were right; with your own chances it would have been "
                     f"{everything.expected * everything.decided:.1f}."]
            if everything.compared:
                sides.append(f"Brier score: you **{everything.mine:.3f}**, the line **{everything.line:.3f}**, from {plural(everything.compared, 'view')}. "
                             "Lower is better; one half every time gives 0.250.")
            if everything.closed:
                sides.append(f"The closing line moved your way in {everything.toward} of {everything.closed}, against you in {everything.away}, "
                             f"and stayed in {everything.same}.")
            st.markdown("\n".join(f"- {text}" for text in sides))
        st.table(pd.DataFrame(views.reason_rows(views.by_reason(judged))), hide_index=True, border="horizontal", alt="My views by reason")
        st.caption("By reason there are only numbers and never a verdict: eight small groups always hold one that looks good by luck. A push, a "
                   "postponed game and a moved game do not count. Where no odds were stored, the chance of a line of points is one half.")
        with st.expander("Every view", key="view_list"):
            st.dataframe(pd.DataFrame(views.view_rows(judged)), hide_index=True, width="stretch")
