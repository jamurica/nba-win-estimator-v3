"""Teams: Elo ratings for one NBA date, the history of up to three teams, and how games went against the lines."""

from datetime import date, timedelta
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from nba_win_estimator import team_trends
from nba_win_estimator.app import (
    coupons,
    data,
    demo_trends,
    season_facts,
    summary,
    ui,
)
from nba_win_estimator.app import trend_rows as show
from nba_win_estimator.app.paths import AppPaths
from nba_win_estimator.current_data import CALENDARS


@st.cache_data(show_spinner="Reading Elo ratings…", max_entries=16)
def _ranking(data_dir: str, demo: bool, day: str, stamp: object) -> list[dict]:
    return data.elo_ranking(AppPaths(Path(data_dir), demo), day)


@st.cache_data(show_spinner="Reading Elo ratings…", max_entries=16)
def _history(data_dir: str, demo: bool, teams: tuple[str, ...], since: str, stamp: object) -> list[dict]:
    return data.elo_history(AppPaths(Path(data_dir), demo), teams, since)


current = ui.page_header("Teams", "Elo ratings after each NBA date, as the Daily Update replays them, and how the games of each team went.")
span = data.elo_dates(current)
if span is None:
    st.info("`elo_daily.csv` is not there yet. Run Daily Update.")
    st.stop()
first, last = (date.fromisoformat(value) for value in span)
stamp = ui.stamp(data.path_of(current, "elo_daily"))
day = st.date_input("NBA date", value=last, min_value=first, max_value=last)
ranking = _ranking(str(current.data_dir), current.demo, day.isoformat(), stamp)
if ranking:
    ui.show(ranking, {"rank": "Rank", "team_id": "Team", "elo_after": "Elo", "elo_change": "Change",
                      "games_played_after": "Games", "win_pct_last_5_after": "Win % last 5",
                      "point_margin_last_5_after": "Margin last 5"},
            formats={"elo_after": "%.1f", "elo_change": "%+.1f", "win_pct_last_5_after": ui.PROBABILITY,
                     "point_margin_last_5_after": ui.SIGNED}, key="teams_ranking")
else:
    st.info("No rating for this date.")

teams = sorted(row["team_id"] for row in ranking)
chosen = st.multiselect("Teams", teams, default=teams[:3], max_selections=3)
days = st.slider("Days", 30, 365, 120, step=30)
if chosen:
    since = (day - timedelta(days=days)).isoformat()
    rows = [row for row in _history(str(current.data_dir), current.demo, tuple(chosen), since, stamp)
            if row["game_date"] <= day.isoformat()]
    points = ui.frame(rows, {"game_date": "Date", "team_id": "Team", "elo_after": "Elo"}, numeric=("elo_after",))
    if not points.empty:
        chart = alt.Chart(points).mark_line().encode(
            x="Date:T", y=alt.Y("Elo:Q", scale=alt.Scale(zero=False)), color="Team:N", tooltip=["Date:T", "Team", "Elo"])
        st.altair_chart(chart, width="stretch")

# --- Trends ---------------------------------------------------------------------------------------------------------------


def _rows(key: str) -> list[dict]:
    table = ui.table(key)
    return table.rows if ui.available(table, quiet=True) else []


@st.cache_data(show_spinner=False, max_entries=4)
def _journal(path: str, stamp: object) -> tuple[list[dict], list[dict]]:
    return team_trends.closing_rows(Path(path)), team_trends.forecasts(Path(path))


st.divider()
st.subheader("Team trends")
st.markdown(show.WARNING)
today = summary.nba_today(ui.now())
season = season_facts.season_of(today)
start = CALENDARS[season].opening_day.isoformat() if season in CALENDARS else ""
closings, forecasts = _journal(str(current.journal), ui.stamp(current.journal))
lines = show.lines_of(summary.read_book(_rows), closings, _rows, start)
whose = st.segmented_control("Show", ["All teams", "One team"], default="All teams", key="trends_show") or "All teams"
team = st.selectbox("Team", team_trends.TEAMS, key="trends_team", width=180) if whose == "One team" else None

st.markdown("#### Against the lines")
if not lines:
    st.info("No finished game with a line is stored for this season yet.", icon=":material/hourglass_empty:")
else:
    market = st.segmented_control("Line", list(show.MARKETS), format_func=show.MARKETS.get, default=show.FULL, key="trends_market") or show.FULL
    if team is None:
        ui.show(show.percents(show.all_teams(lines, market, team_trends.TEAMS), "share", "luck"), {
            "team": "Team", "games": "Games", "lines": "Lines", "over": "Over", "under": "Under", "push": "Push", "share": "Over share",
            "distance": "Average distance", "last_over": "Last 10: over", "last_under": "Under (last 10)", "last_push": "Push (last 10)",
            "last_distance": "Distance (last 10)", "luck": "This or more by luck"},
            formats={"share": show.PERCENT, "distance": ui.SIGNED, "last_distance": ui.SIGNED, "luck": show.PERCENT,
                     **dict.fromkeys(("games", "over", "under", "push", "last_over", "last_under", "last_push"), "%d")},
            key="trends_lines", pinned=("team",), alt="Over, under and push of every team against its lines",
            helps={"luck": "How many teams would have their last ten at least this one-sided if every game were a coin toss.",
                   "lines": "Your last valid line before tipoff. Where you have none, the closing line of the reference bookmaker that "
                            "Daily Update fetched.", "distance": "Real points less the line, on average."})
    else:
        st.table(pd.DataFrame(show.one_team(lines, team)), hide_index=True, border="horizontal",
                 alt=f"Over, under and push of {team} against its lines")
        ui.show(show.recent(lines, team, market), {"date": "NBA date", "game": "Game", "line": "Line", "points": "Points", "distance": "Distance",
                                                   "result": "Result", "source": "Whose line"},
                formats={"line": ui.POINTS, "points": "%.0f", "distance": ui.SIGNED}, key="trends_recent",
                alt=f"The last ten lines of {team}")
    st.caption(f"{show.LUCK} Below {team_trends.MINIMUM} games with a line there are counts only. A line is your last valid one before tipoff. "
               "Where you have none it is the closing line of the reference bookmaker, if Daily Update fetched it, and the column Lines says how "
               "many. A game without any line of yours is not counted: Daily Update does not ask for its lines.")

st.markdown("#### Points without any line")
games, by_quarter = season_facts.played(current, today)
if not games:
    st.info("No finished game of this season is in the local data.", icon=":material/hourglass_empty:")
else:
    place = st.segmented_control("Where", list(show.PLACES), format_func=show.PLACES.get, default=team_trends.ALL, key="trends_place") or team_trends.ALL
    ui.show(show.percents(show.points_rows(games, team_trends.TEAMS if team is None else [team], place), "q1_share"), {
        "team": "Team", "games": "Games", "scored": "Scored", "allowed": "Allowed", "total": "Total", "q1": "Q1 points", "q1_total": "Q1 total",
        "q1_share": "Share of its points in Q1", **({} if by_quarter else {"q1_games": "Games with a known Q1"})},
        formats={"scored": ui.POINTS, "allowed": ui.POINTS, "total": ui.POINTS, "q1": ui.POINTS, "q1_total": ui.POINTS,
                 "q1_share": show.TENTHS, "games": "%d", **({} if by_quarter else {"q1_games": "%d"})},
        key="trends_points", pinned=("team",), alt="Points scored and allowed per game by every team, with the league's average")
    st.caption(f"Per game in the regular season, {len(games)} games, overtime included."
               + ("" if by_quarter else " The schedule file is not on this computer, so first quarters are known only since the app stores them."))

st.markdown("#### Our own forecast")
missed = demo_trends.misses() if current.demo else team_trends.misses(
    forecasts, coupons.final_pairs(_rows("results_queue")), start)
if team is not None:
    missed = {name: row for name, row in missed.items() if name == team}
if not missed:
    st.info("No finished game with a forecast of the ensemble is stored for this season yet.", icon=":material/hourglass_empty:")
else:
    ui.show(show.miss_rows(missed), {"team": "Team", "games": "Games", "total": "Total: real less forecast", "own": "Its own points",
                                     "allowed": "Points it allowed"},
            formats={"games": "%d", "total": ui.SIGNED, "own": ui.SIGNED, "allowed": ui.SIGNED}, key="trends_misses", pinned=("team",),
            alt="Real points less our forecast for the games of every team")
    st.caption(show.FORECAST_NOTE)
