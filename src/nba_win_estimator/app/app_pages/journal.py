"""Journal: the issued forecasts, the stored lines and Q1 inputs, and the results behind them."""

import streamlit as st

from nba_win_estimator.app import notes, ui
from nba_win_estimator.app.dates import newest_first

ui.page_header("Journal", "Every saved pregame forecast and line revision, as the append-only journal keeps them.")
forecasts, market, q1, results = st.tabs(["Forecasts", "Total lines", "Q1", "Results and conflicts"])

with forecasts:
    detail = st.toggle("Every saved forecast", value=False,
                       help="Off: one Champion forecast per fixture: the settled one first, then the earliest issued.")
    journal = ui.table("journal" if detail else "journal_summary")
    if ui.available(journal):
        dates = sorted({row["game_date"] for row in journal.rows if row.get("game_date")}, reverse=True)
        chosen = st.multiselect("NBA dates", dates, default=dates[:7], key="journal_dates")
        rows = [row for row in journal.rows if row.get("game_date") in set(chosen)]
        ui.show(rows, {
            "game_date": "Date", "away_team_id": "Away", "home_team_id": "Home", "model_version": "Model",
            "forecast_role": "Role", "p_selected_home": "Home win", "fair_odds_home": "Fair odds home",
            "fair_odds_away": "Fair odds away", "projected_home_points": "Home pts",
            "projected_away_points": "Away pts", "actual_home_score": "Home score", "actual_away_score": "Away score",
            "correct_prediction": "Correct", "margin_absolute_error": "Margin error",
            "total_absolute_error": "Total error", "result_status": "Result status", "generated_at_utc": "Issued UTC",
            "fixture_id": "Fixture",
        }, formats={"p_selected_home": ui.PROBABILITY, "fair_odds_home": ui.ODDS, "fair_odds_away": ui.ODDS,
                    "projected_home_points": ui.POINTS, "projected_away_points": ui.POINTS,
                    "margin_absolute_error": ui.POINTS, "total_absolute_error": ui.POINTS}, key="journal_rows")
        ui.fair_odds_note()

with market:
    lines = ui.table("market_journal")
    if ui.available(lines):
        ui.show(lines.rows, {
            "game_date": "Date", "away_team_id": "Away", "home_team_id": "Home", "revision": "Revision",
            "recorded_pl": "Recorded", "late": "Late", "line": "Line", "odds_over": "Odds", "status": "Status",
            "ensemble_total": "Ensemble total", "side": "Side", "ev": "EV", "ev_robust": "EV robust",
            "tier": notes.TIER_LABEL, "final_total": "Final total", "result": "Result", "profit": "Profit",
            "used_in_evaluation": "Evaluated", "evaluation_note": "Note",
        }, formats={"line": ui.POINTS, "odds_over": ui.ODDS, "ensemble_total": ui.POINTS, "ev": "%+.3f",
                    "ev_robust": "%+.3f", "final_total": "%.0f", "profit": "%+.2f"}, key="journal_market")
        ui.tier_note()

with q1:
    inputs = ui.table("q1_journal")
    if ui.available(inputs):
        ui.show(inputs.rows, {
            "game_date": "Date", "away_team_id": "Away", "home_team_id": "Home", "revision": "Revision",
            "recorded_pl": "Recorded", "home_missing": "Home missing", "away_missing": "Away missing",
            "flag_status": "Flags", "status": "Status", "total_line": "Total line",
            "total_tier": "Total model signal (unproven)", "total_result": "Total result", "home_line": "Home line",
            "home_tier": "Home model signal (unproven)", "away_line": "Away line",
            "away_tier": "Away model signal (unproven)", "used_in_evaluation": "Evaluated",
            "uncertain_players": "Uncertain players", "returning_players": "First game back",
            "pricing_method": "Pricing method",
        }, formats={"total_line": ui.POINTS, "home_line": ui.POINTS, "away_line": ui.POINTS}, key="journal_q1")
        ui.q1_grades_note()
    finals = ui.table("q1_results")
    if ui.available(finals, quiet=True):
        st.subheader("Q1 scores")
        ui.show(finals.rows, {
            "game_date": "Date", "matchup": "Game", "balldontlie_home_q1": "BALLDONTLIE home",
            "balldontlie_away_q1": "BALLDONTLIE away", "espn_home_q1": "ESPN home", "espn_away_q1": "ESPN away",
            "home_q1": "Home Q1", "away_q1": "Away Q1", "q1_status": "Status", "conflict_id": "Conflict",
        }, key="journal_q1_results")

with results:
    conflicts = ui.table("result_conflicts")
    if ui.available(conflicts, quiet=True):
        st.error(f"{len(conflicts.rows)} result conflicts wait for a decision (operation 10 Resolve Result Conflict).")
        ui.show(newest_first(conflicts.rows), {"conflict_id": "Conflict", "game_date": "Date", "away_team_id": "Away",
                                 "home_team_id": "Home", "api_home_score": "API home", "api_away_score": "API away",
                                 "manual_home_score": "Manual home", "manual_away_score": "Manual away"},
                key="journal_conflicts")
    else:
        st.success("No result conflict.")
    issues = ui.table("manual_issues")
    if ui.available(issues, quiet=True):
        st.warning("Manual result issues")
        ui.show(issues.rows, {"fixture_id": "Fixture", "fixture_key": "Fixture key", "message": "Issue"},
                key="journal_manual_issues")
    queue = ui.table("results_queue")
    if ui.available(queue, quiet=True):
        st.subheader("Results")
        ui.show(newest_first(queue.rows), {"game_date": "Date", "away_team_id": "Away", "home_team_id": "Home",
                             "fixture_state": "Fixture state", "result_status": "Result status",
                             "can_report": "Can report", "actual_home_score": "Home score",
                             "actual_away_score": "Away score", "result_source": "Source"}, key="journal_queue")
