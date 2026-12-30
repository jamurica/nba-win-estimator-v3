""""The model does not see something": one click that marks a game, or a team until a date, as Check.

The same button stands on Inputs and in the Winner tab of Today. A mark counts only when it was saved before tipoff. It
changes no forecast, price or grade; it only says that a large EV of this game may be our error.
"""

from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta

import streamlit as st

from nba_win_estimator import game_notes, market_store
from nba_win_estimator.app.paths import AppPaths
from nba_win_estimator.current_data import utc_datetime
from nba_win_estimator.market_store import Change, Entry, MarketError

LABEL = "The model does not see something"
THIS_GAME = "This game"


def _save(current: AppPaths, change: Change | None, now: datetime) -> None:
    try:
        market_store.save(market_store.store_path(current.data_dir), [change] if change else [], now=now)
    except (MarketError, OSError) as error:
        st.session_state["mark_problem"] = str(error)


def _mark(current: AppPaths, entries: Sequence[Entry], game: Mapping, reason: str, key: str, now: datetime) -> None:
    state, day = st.session_state, date.fromisoformat(game["game_date"])
    scope, note = state.get(f"{key}_scope") or THIS_GAME, state.get(f"{key}_note") or ""
    try:
        change = game_notes.mark_change(entries, reason, note=note, **(
            {"game": game} if scope == THIS_GAME else {"team": scope, "start": day, "until": state.get(f"{key}_until")}))
    except MarketError as error:
        state["mark_problem"] = str(error)
        return
    _save(current, change, now)


def _unmark(current: AppPaths, entries: Sequence[Entry], key: str, now: datetime) -> None:
    _save(current, game_notes.unmark_change(entries, key), now)


def tipoff_of(game: Mapping) -> datetime | None:
    try:
        return utc_datetime(str(game.get("tipoff_utc") or ""))
    except ValueError:
        return None


def show(current: AppPaths, entries: Sequence[Entry], game: Mapping, *, key: str, enabled: bool, now: datetime, label: str = LABEL) -> None:
    """The button and the marks of one game."""
    if problem := st.session_state.pop("mark_problem", None):
        st.error(problem, title="The mark was not saved")
    tipoff, day = tipoff_of(game), date.fromisoformat(game["game_date"])
    marks = game_notes.marks_of(entries, game, tipoff)
    with st.container(horizontal=True, vertical_alignment="center"):
        with st.popover(label, icon=":material/visibility_off:", disabled=not enabled, key=f"{key}_box"):
            st.caption("Click the reason. The game then counts as Check, and nothing else changes.")
            teams = [game["away_team_id"], game["home_team_id"]]
            scope = st.segmented_control("For", [THIS_GAME, *teams], default=THIS_GAME, key=f"{key}_scope",
                                         help="A team is marked in every game until the date you choose.")
            if scope in teams:
                st.date_input("Until, included", value=day + timedelta(days=14), min_value=day, key=f"{key}_until")
            st.text_input("Note (optional)", key=f"{key}_note", max_chars=game_notes.NOTE_LIMIT)
            with st.container(horizontal=True):
                for number, reason in enumerate(game_notes.REASONS):
                    st.button(reason.capitalize(), key=f"{key}_reason_{number}", disabled=not enabled,
                              on_click=_mark, args=(current, entries, game, reason, key, now))
        for mark in marks:
            until = f", until {mark.until}" if mark.until else ""
            st.button(f"Remove: {mark.reason}{f' ({mark.team})' if mark.team else ''}{until}", key=f"{key}_remove_{mark.key}",
                      type="tertiary", icon=":material/close:", disabled=not enabled, on_click=_unmark,
                      args=(current, entries, mark.key, now), help=mark.note or None)
    if tipoff and (late := game_notes.late_marks(entries, game, tipoff)):
        st.caption(f"Marked after tipoff, so it changes nothing: {', '.join(mark.reason for mark in late)}.")
