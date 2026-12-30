"""The finished games of the present season for the pages Summary and Teams, read once per state of the files."""

from datetime import date
from pathlib import Path

import streamlit as st

from .. import team_trends
from ..current_data import CALENDARS, SUPPORTED_SEASON
from . import data, demo_trends, ui
from .paths import AppPaths


def season_of(day: date) -> int:
    """The season of an NBA date: the one it lies in, or the last one that had begun."""
    return max((season for season, one in CALENDARS.items() if one.opening_day <= day), default=SUPPORTED_SEASON)


@st.cache_data(show_spinner="Reading the games of the season…", max_entries=8)
def _games(data_dir: str, season: int, stamp: object) -> list[team_trends.Played]:
    return team_trends.season_games(Path(data_dir), season)


def played(current: AppPaths, day: date) -> tuple[list[team_trends.Played], bool]:
    """The games, and whether they come from the schedule file with its quarter scores. Without it the exports are used."""
    if current.demo:
        return demo_trends.played(), True
    season = season_of(day)
    found = _games(str(current.data_dir), season, ui.stamp(data.path_of(current, "results_queue")))
    if found:
        return found, True
    rows = [ui.table(key) for key in ("results_queue", "q1_results")]
    start = CALENDARS[season].opening_day.isoformat() if season in CALENDARS else ""
    queue = [row for row in rows[0].rows if row.get("game_date", "") >= start] if ui.available(rows[0], quiet=True) else []
    return team_trends.played_from(queue, rows[1].rows if ui.available(rows[1], quiet=True) else []), False
