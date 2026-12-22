"""Evaluation: settled lines, Q1, win-probability calibration, model comparison and history, as exported."""

import altair as alt
import pandas as pd
import streamlit as st

from nba_win_estimator.app import notes, ui

ui.page_header("Evaluation", "Every figure here is computed by the pipeline and read from its exports.")
market, q1, win, comparison, history = st.tabs(
    ["Total lines", "Q1", "Win probability", "Model comparison", "History"])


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
    "segment": "Segment", "lines": "Lines", "settled": "Settled", "wins": "Wins", "losses": "Losses",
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
            method = _choice("Tier rule", table.rows, "method", "As recorded", key="market_method")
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
    calibration = ui.table("market_calibration")
    if ui.available(calibration, quiet=True):
        st.subheader("P(over) calibration")
        _reliability(calibration.rows, "mean_p_over", "observed_over_rate", "games")
    totals = ui.table("total_calibration")
    if ui.available(totals, quiet=True):
        st.subheader("Ensemble total PIT")
        ui.show(totals.rows, {"cohort": "Cohort", "model_version": "Model", "games": "Games", "bin": "Bin",
                              "share": "Share", "expected_share": "Expected", "coverage_80": "80% coverage",
                              "coverage_95": "95% coverage"},
                formats={"share": ui.PROBABILITY, "expected_share": ui.PROBABILITY, "coverage_80": ui.PROBABILITY,
                         "coverage_95": ui.PROBABILITY}, key="market_pit")

with q1:
    ui.tier_note()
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
                ("data_status", "Data status", "Fresh"), ("method", "Tier rule", "As recorded"),
                ("window", "Window", "all"), ("market", "Market", "total")), strict=True):
            with column:
                selected[name] = _choice(label, priced.rows, name, preferred, key=f"q1m_{name}")
        rows = [row for row in ui.rows_where(priced, **selected) if row.get("flag_group") in (None, "All")] \
            or ui.rows_where(priced, **selected)
        ui.show(_preliminary(rows, "settled"), {"flag_group": "Flag group", **EVALUATION_COLUMNS},
                formats=EVALUATION_FORMATS, key="q1_market")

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
        ui.show(ui.rows_where(table, cohort=cohort), {
            "variant": "Model", "model_version": "Version", "season_end_year": "Season", "phase": "Phase",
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
