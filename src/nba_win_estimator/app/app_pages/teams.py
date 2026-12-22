"""Teams: Elo ratings for one NBA date and the history of up to three teams."""

from datetime import date, timedelta
from pathlib import Path

import altair as alt
import streamlit as st

from nba_win_estimator.app import data, ui
from nba_win_estimator.app.paths import AppPaths


@st.cache_data(show_spinner="Reading Elo ratings…", max_entries=16)
def _ranking(data_dir: str, demo: bool, day: str, stamp: object) -> list[dict]:
    return data.elo_ranking(AppPaths(Path(data_dir), demo), day)


@st.cache_data(show_spinner="Reading Elo ratings…", max_entries=16)
def _history(data_dir: str, demo: bool, teams: tuple[str, ...], since: str, stamp: object) -> list[dict]:
    return data.elo_history(AppPaths(Path(data_dir), demo), teams, since)


current = ui.page_header("Teams", "Elo ratings after each NBA date, as the Daily Update replays them.")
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
