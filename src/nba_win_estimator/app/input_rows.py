"""What the journal holds of a saved row, and what to do when another tab saved the same row in the meantime.

Both entry modes of the Inputs page use this module, and the Results page uses its second part.
"""

import math
from collections.abc import Callable, Container, Mapping
from dataclasses import dataclass, field
from datetime import datetime

import streamlit as st

from nba_win_estimator import app_inputs
from nba_win_estimator.app import player_rows, ui
from nba_win_estimator.closing_lines import MARKET_LABELS
from nba_win_estimator.current_data import utc_datetime
from nba_win_estimator.player_status import same_player

SIDES = ("home", "away")
Q1_LINES = ("total", "home", "away")
# The closing-line fields of a game, with the column of the closing listing that holds the stored value.
CLOSING = {name: (market, f"closing_{market}") for market, name in
           ((app_inputs.CLOSING_MARKET_OF[name], name) for name in app_inputs.CLOSING_FIELDS)}
LABELS = {
    "line": "Total line", "notes": "Line notes", "home_missing": "Home missing", "away_missing": "Away missing",
    "total_line": "Q1 total", "home_line": "Q1 home", "away_line": "Q1 away", "q1_notes": "Q1 notes",
    "closing_line": "Closing total", "closing_q1_total": "Closing Q1 total", "closing_q1_home": "Closing Q1 home",
    "closing_q1_away": "Closing Q1 away",
}


def number(value: object) -> float | None:
    try:
        result = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return None if math.isnan(result) else result


def text(value: object) -> str | None:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    result = str(value).strip()
    return result or None


def show(value: object) -> str:
    result = number(value)
    return "–" if result is None else f"{result:g}"


# --- What the journal holds ---------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Stored:
    """The journal's revisions of one game on its date: the newest one, and the newest one stored before tipoff."""

    line: dict = field(default_factory=dict)
    line_in_time: dict = field(default_factory=dict)
    q1: dict = field(default_factory=dict)
    q1_in_time: dict = field(default_factory=dict)
    players: dict = field(default_factory=dict)  # The stored statuses by side.


@dataclass(frozen=True, slots=True)
class Standing:
    """Where each saved value of a game stands. A value the journal holds and counts is in none of the lists."""

    waiting: list[str]  # Import now records it.
    late: list[str]  # Stored after tipoff: it does not count.
    missed: list[str]  # Not stored, and no import takes it any more.


def _game(row: Mapping) -> tuple[str, ...]:
    return tuple(str(row.get(name) or "") for name in app_inputs.IDENTITY)


def journal() -> Callable[[Mapping], Stored]:
    """Look up a game in the two journal exports by its ID, date and teams: a line of another date is not its line."""
    found: dict[tuple, dict[str, dict]] = {}
    for key, part in (("market_journal", "line"), ("q1_journal", "q1")):
        table = ui.table(key)
        if not ui.available(table, quiet=True):
            continue
        for row in table.rows:
            held = found.setdefault(_game(row), {})
            for name in (part, *([] if row.get("late") == "Yes" else [f"{part}_in_time"])):
                if (number(row.get("revision")) or 0) > (number(held.get(name, {}).get("revision")) or 0):
                    held[name] = row
    for game, statuses in player_rows.stored_statuses().items():
        found.setdefault(game, {})["players"] = statuses
    return lambda fixture: Stored(**found.get(_game(fixture), {}))


def market_row(listed: Mapping | None, stored: Stored) -> Mapping | None:
    """The stored line of a game as the listing describes it, from the journal once the listing has moved on."""
    row = stored.line_in_time or stored.line
    if listed or not row:
        return listed
    status = (f"Stored r{row['revision']}: {row.get('tier') or 'PASS'}" if stored.line_in_time
              else f"Late line stored (r{row['revision']})")
    return {"stored_line": row.get("line"), "tier": row.get("tier"),
            "status": status + (f", {row['result']}" if row.get("result") else "")}


def q1_row(listed: Mapping | None, stored: Stored) -> Mapping | None:
    row = stored.q1
    if listed or not row:
        return listed
    return {**{f"stored_{name}": row.get(name) for name in app_inputs.Q1_FIELDS},
            "status": f"{'Late input stored' if row.get('late') == 'Yes' else 'Stored'} (r{row['revision']})"}


def case_names(stored: Stored) -> list[str]:
    """The uncertain and returning players the stored Q1 lines are priced with."""
    row = stored.q1_in_time or stored.q1
    return [f"{label}: {row[name]}" for name, label in (("uncertain_players", "Uncertain"),
                                                         ("returning_players", "First game back")) if row.get(name)]


def ahead(fixture: Mapping, now: datetime) -> bool:
    """Whether the game has a known tipoff that is still to come."""
    try:
        return now < utc_datetime(str(fixture.get("tipoff_utc") or ""))
    except ValueError:
        return False


def standing(saved: Mapping, fixture: Mapping, fixtures: app_inputs.Fixtures, stored: Stored,
             now: datetime) -> Standing:
    """Compare a saved row with the journal, not with today's listing, which drops a game on the next day."""
    identifier = fixture["fixture_id"]
    market, q1, closing = (listing.get(identifier) for listing in (fixtures.market, fixtures.q1, fixtures.closing))
    result = Standing([], [], [])

    def place(label: str, value: object, name: str, newest: Mapping, in_time: Mapping, *, listed: bool) -> None:
        same = lambda row: value == row.get(name) or None is not number(value) == number(row.get(name))  # noqa: E731
        if value is None:
            return
        if not same(newest):
            (result.waiting if listed else result.missed).append(label)
        elif newest.get("late") == "Yes" and not same(in_time):
            # Called late by a tipoff that has moved back since: the next import records it in time.
            (result.waiting if listed and ahead(fixture, now) else result.late).append(label)

    # Without the journal export the listing says what is stored.
    place(f"line {show(saved.get('line'))}", saved.get("line"), "line",
          stored.line or {"line": (market or {}).get("stored_line")}, stored.line_in_time, listed=bool(market))
    newest = stored.q1 or {name: (q1 or {}).get(f"stored_{name}") for name in app_inputs.Q1_FIELDS}
    for side in SIDES:
        name = f"{side}_missing"
        place(f"{side} flag {saved.get(name)}", saved.get(name), name, newest, stored.q1_in_time, listed=bool(q1))
        _place_players(saved, side, stored, result, listed=bool(q1))
    for market_name in Q1_LINES:
        name = f"{market_name}_line"
        place(f"Q1 {market_name} {show(saved.get(name))}", saved.get(name), name, newest, stored.q1_in_time,
              listed=bool(q1))
    still_open = closing is not None and app_inputs.closing_open(closing, now) is None
    for name, (market_name, column) in CLOSING.items():
        place(f"closing {MARKET_LABELS[market_name]} {show(saved.get(name))}", saved.get(name), column, closing or {},
              {}, listed=still_open)
    return result


def _place_players(saved: Mapping, side: str, stored: Stored, result: Standing, *, listed: bool) -> None:
    """Whether the journal holds the saved player statuses of one side."""
    held = [(row["status"], same_player(row, stored.players.get(side, [])) or {})
            for row in app_inputs.side_players(saved, side)]
    if any(row.get("newest_status") != status for status, row in held):
        (result.waiting if listed else result.missed).append(f"{side} player statuses")
    elif any(row.get("newest_late") == "Yes" and row.get("status") != status or row.get("late") == "Yes"
             for status, row in held):
        result.late.append(f"{side} player statuses")


# --- A row saved in another tab -----------------------------------------------------------------------------------


def opened_rows(key: str, version: int, saved: Mapping[str, dict], typed: Container[str]) -> dict[str, dict]:
    """The saved rows the fields on the page were opened with. A row with nothing typed follows the file."""
    held_version, held = st.session_state.get(key, (None, {}))
    if held_version != version:
        held = {}
    rows = {name: held.get(name, row) if name in typed else row for name, row in saved.items()}
    st.session_state[key] = (version, rows)
    return rows


def game_text(row: Mapping) -> dict[str, str]:
    """The values of a game's row by label, a flag with the ticked players it was set from."""
    values = {}
    for name, label in LABELS.items():
        side = name.removesuffix("_missing")
        if side in SIDES:
            names = row.get(f"{side}_out") or []
            checked = bool(row.get(f"{side}_checked"))
            flag = app_inputs.flag_from_ticks(names) if checked else row.get(name)
            players = app_inputs.side_players(row, side)
            said = player_rows.exceptions(players) if players else ", ".join(names)
            values[label] = (flag or "–") + (f" ({said or 'nobody out'})" if checked else "")
        elif name.endswith("notes"):
            values[label] = text(row.get(name)) or "–"
        else:
            values[label] = show(row.get(name))
    return values


def conflicts(typed: Mapping[str, dict], saved: Mapping[str, dict], opened: Mapping[str, dict],
              values: Callable[[Mapping], dict[str, str]]) -> dict[str, list[tuple[str, str, str]]]:
    """The typed rows whose saved row changed since the page was opened: each value that differs, in both versions."""
    found = {}
    for key, row in typed.items():
        if app_inputs.saved_values(opened[key]) != app_inputs.saved_values(saved[key]):
            present, page = values(saved[key]), values(row)
            if differs := [(label, present[label], page[label]) for label in page if present[label] != page[label]]:
                found[key] = differs
    return found


def choose(scope: str, found: Mapping[str, list[tuple[str, str, str]]], saved: Mapping[str, dict],
           names: Mapping[str, str], *, others: bool = False) -> str | None:
    """Show both versions of each row and return the chosen one: "saved", "page", or None until a button is pressed.

    The page's version can replace only a saved version that was on the screen: after one more save elsewhere the new
    one is shown first.
    """
    key = f"versions_{scope}"
    if not found:
        st.session_state.pop(key, None)
        return None
    seen = st.session_state.get(key)
    st.session_state[key] = shown = {name: app_inputs.saved_values(saved[name]) for name in found}
    several = len(found) > 1
    st.warning("It was saved in another tab or window. What you typed here is not saved, and nothing is lost: both "
               "versions are below. To combine them, correct the values above first, then save this page's version.",
               title=f"{', '.join(names[name] for name in found)}: saved again since you opened "
                     f"{'them' if several else 'it'}", icon=":material/sync_problem:")
    ui.show([{"game": names[name], "value": label, "saved": present, "page": page}
             for name, rows in found.items() for label, present, page in rows],
            {"game": "Game", "value": "Value", "saved": "Saved now", "page": "On this page"}, key=f"{key}_table")
    with st.container(horizontal=True):
        keep = st.button("Keep the saved version", key=f"{key}_saved", icon=":material/inventory:",
                         help="Drops what you typed here for it." + (" Your other changes are saved." if others else ""))
        replace = st.button("Save this page's version", key=f"{key}_page", icon=":material/save:",
                            help="Replaces the saved version.")
    if keep:
        return "saved"
    if replace and seen == shown:
        return "page"
    if replace:
        st.caption("It was saved once more in the meantime. Look at the new version before you replace it.")
    return None
