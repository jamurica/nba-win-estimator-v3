"""Inputs: the total line, missing-core flags and Q1 lines of each game, one tab per NBA date, saved under data/inputs.

Save checks every row with the import validators and writes the whole date or nothing. Import now runs Import Market
Lines and then Import Q1 Inputs as one job, as the workbook import did. The values the journal holds come from the
fixture exports and are shown beside each row.
"""

import math
from datetime import timedelta

import pandas as pd
import streamlit as st

from nba_win_estimator import app_inputs
from nba_win_estimator.app import runs, ui
from nba_win_estimator.q1_market import BUCKET_LABELS, q1_settings
from nba_win_estimator.v41_market import market_settings

EDITABLE = {
    "line": "Total line", "notes": "Line notes", "home_missing": "Home missing", "away_missing": "Away missing",
    "total_line": "Q1 total", "home_line": "Q1 home", "away_line": "Q1 away", "q1_notes": "Q1 notes",
}
NUMBERS = ("line", "total_line", "home_line", "away_line")
FLAGS = ("home_missing", "away_missing")
READ_ONLY = ("Game", "Tipoff (Poland)", "Not imported yet", "Stored line", "Odds", "Tier", "Line status",
             "Stored flags", "Stored Q1 lines", "Q1 odds", "Q1 status", "Issues", "Home core players",
             "Away core players")


def _number(value: object) -> float | None:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return None if math.isnan(number) else number


def _text(value: object) -> str | None:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    text = str(value).strip()
    return text or None


def _show(value: object) -> str:
    number = _number(value)
    return "–" if number is None else f"{number:g}"


def _pending(saved: dict, market: dict | None, q1: dict | None) -> list[str]:
    """Saved values the journal does not hold yet: they are recorded by the next Import now."""
    items = []
    if saved.get("line") is not None and _number(saved["line"]) != _number((market or {}).get("stored_line")):
        items.append(f"line {_show(saved['line'])}")
    for side in ("home", "away"):
        value = saved.get(f"{side}_missing")
        if value is not None and value != (q1 or {}).get(f"stored_{side}_missing"):
            items.append(f"{side} flag {value}")
    for name in ("total", "home", "away"):
        value = saved.get(f"{name}_line")
        if value is not None and _number(value) != _number((q1 or {}).get(f"stored_{name}_line")):
            items.append(f"Q1 {name} {_show(value)}")
    return items


def _odds() -> tuple[float | None, float | None]:
    try:
        settings = app_inputs.load_settings(current.data_dir)
    except ValueError:
        return None, None
    try:
        market = market_settings(settings["market"]).odds
    except ValueError:
        market = None
    try:
        q1 = q1_settings(settings["q1"]).odds
    except ValueError:
        q1 = None
    return market, q1


def _issues(key: str) -> dict[str, list[str]]:
    table = ui.table(key)
    found: dict[str, list[str]] = {}
    if ui.available(table, quiet=True):
        for row in table.rows:
            if row.get("fixture_id") and row.get("message"):
                found.setdefault(row["fixture_id"], []).append(row["message"])
    return found


def _rows(day: str) -> tuple[list[dict], pd.DataFrame]:
    """The fixtures of one date in tipoff order, and the editor table: saved values, then what the journal holds."""
    listed = {**fixtures.q1, **fixtures.market}
    order = sorted((row for row in listed.values() if row.get("game_date") == day),
                   key=lambda row: (row.get("tipoff_utc") or "", row["fixture_id"]))
    try:
        saved_rows = app_inputs.load_games(current.data_dir, day)
    except ValueError as error:
        st.error(f"The saved inputs of {day} could not be read: {error}")
        saved_rows = {}
    identities, table = [], []
    for fixture in order:
        identifier = fixture["fixture_id"]
        market, q1 = fixtures.market.get(identifier), fixtures.q1.get(identifier)
        saved = saved_rows.get(identifier) or {}
        if saved and any(str(saved.get(key) or "") != str(fixture.get(key) or "") for key in app_inputs.IDENTITY):
            saved = {}  # Saved for another fixture identity: the import ignores it.
        identities.append({key: fixture.get(key) for key in app_inputs.IDENTITY})
        pending = _pending(saved, market, q1)
        q1_stored = " / ".join(_show((q1 or {}).get(f"stored_{name}_line")) for name in ("total", "home", "away"))
        table.append({
            "Game": f"{fixture.get('away_team_id')} @ {fixture.get('home_team_id')}",
            "Tipoff (Poland)": (fixture.get("tipoff_pl") or "").replace("T", " ")[:16],
            **{label: saved.get(name) for name, label in EDITABLE.items()},
            "Not imported yet": ", ".join(pending),
            "Stored line": _number((market or {}).get("stored_line")),
            "Odds": market_odds if market else None,
            "Tier": (market or {}).get("tier"),
            "Line status": (market or {}).get("status") if market else "Not listed for total lines",
            "Stored flags": (f"{q1.get('stored_home_missing') or '–'} / {q1.get('stored_away_missing') or '–'}"
                             if q1 else ""),
            "Stored Q1 lines": q1_stored if q1 else "",
            "Q1 odds": q1_odds if q1 else None,
            "Q1 status": (q1 or {}).get("status") if q1 else "No Q1 inputs for this game",
            "Issues": "; ".join([*market_issues.get(identifier, []), *q1_issues.get(identifier, [])]),
            "Home core players": (q1 or {}).get("home_core_players"),
            "Away core players": (q1 or {}).get("away_core_players"),
        })
    frame = pd.DataFrame(table, columns=["Game", "Tipoff (Poland)", *EDITABLE.values(), *READ_ONLY[2:]])
    for name in NUMBERS:
        frame[EDITABLE[name]] = pd.to_numeric(frame[EDITABLE[name]], errors="coerce")
    return identities, frame


def _submitted(identities: list[dict], edited: pd.DataFrame) -> list[dict]:
    rows = []
    for identity, (_, row) in zip(identities, edited.iterrows(), strict=True):
        values = dict(identity)
        for name, label in EDITABLE.items():
            values[name] = _number(row[label]) if name in NUMBERS else _text(row[label])
        rows.append(values)
    return rows


current = ui.page_header("Inputs", "The total line, missing-core flags and Q1 lines of each game for today and "
                                   "tomorrow. Save keeps them in data/inputs; Import now records them in the journal.")
state = ui.input_state(current)
ui.input_banner(state)
if notice := st.session_state.pop("inputs_notice", None):
    st.success(notice, icon=":material/check_circle:")

fixtures = app_inputs.read_fixtures(current.data_dir)
dates = app_inputs.input_dates(fixtures)
if not dates:
    st.info("No game is listed for input yet. Daily Update lists today's and tomorrow's games.")
    st.stop()
today = ui.league_today()
names = {today.isoformat(): "today", (today + timedelta(days=1)).isoformat(): "tomorrow"}
if not current.demo and not set(dates) & set(names):
    st.warning("The listed games are not today's or tomorrow's. Run Daily Update to list the current games.",
               title="Games are out of date")
market_odds, q1_odds = _odds()
market_issues, q1_issues = _issues("market_issues"), _issues("q1_issues")
st.caption(f"Total lines are stored at the default odds {_show(market_odds)} and Q1 lines at {_show(q1_odds)}, set "
           "on the Settings page; no odds are entered per game. A blank line or flag keeps the value the journal "
           "holds. Flags count the missing core players: 0, 1 or 2+.")

tabs = st.tabs([f"{day} ({names[day]})" if day in names else day for day in dates])
for day, tab in zip(dates, tabs, strict=True):
    with tab:
        identities, frame = _rows(day)
        version = st.session_state.setdefault(f"inputs_version_{day}", 0)
        key = f"inputs_{day}_{version}"
        config = {
            EDITABLE["line"]: st.column_config.NumberColumn(min_value=0.5, step=0.5, format="%.1f",
                                                            help="Full-game total points line"),
            EDITABLE["notes"]: st.column_config.TextColumn(max_chars=app_inputs.NOTE_LIMIT),
            **{EDITABLE[name]: st.column_config.SelectboxColumn(options=list(BUCKET_LABELS),
                                                                help="Missing core players: 0, 1 or 2+")
               for name in FLAGS},
            **{EDITABLE[name]: st.column_config.NumberColumn(min_value=0.5, step=0.5, format="%.1f")
               for name in ("total_line", "home_line", "away_line")},
            EDITABLE["q1_notes"]: st.column_config.TextColumn(max_chars=app_inputs.NOTE_LIMIT),
            "Stored line": st.column_config.NumberColumn(format="%.1f"),
            "Odds": st.column_config.NumberColumn(format="%.2f", help="Default odds stored with a new line"),
            "Q1 odds": st.column_config.NumberColumn(format="%.2f", help="Default odds stored with new Q1 lines"),
            "Stored flags": st.column_config.TextColumn(help="Home / away flags the journal holds"),
            "Stored Q1 lines": st.column_config.TextColumn(help="Total / home / away Q1 lines the journal holds"),
        }
        edited = st.data_editor(frame, key=key, hide_index=True, num_rows="fixed", width="stretch",
                                column_config=config, disabled=True if not state.writable else list(READ_ONLY))
        pending = [f"{row['Game']}: {row['Not imported yet']}" for _, row in frame.iterrows()
                   if row["Not imported yet"]]
        if pending:
            st.warning("\n".join(f"- {item}" for item in pending), title="Saved but not imported yet",
                       icon=":material/pending:")
        changes = st.session_state.get(key) or {}
        unsaved = bool(changes.get("edited_rows"))
        with st.container(horizontal=True):
            save = st.button("Save", key=f"save_{day}", type="primary", icon=":material/save:",
                             disabled=not state.writable or not unsaved)
            start = st.button("Import now", key=f"import_{day}", icon=":material/upload:",
                              disabled=not state.writable or unsaved,
                              help="Save the changes first." if unsaved else
                              "Runs Import Market Lines, then Import Q1 Inputs, for every saved date.")
        if save:
            try:
                record = app_inputs.save_games(current.data_dir, day, _submitted(identities, edited),
                                               fixtures=fixtures)
            except app_inputs.InputError as error:
                ui.errors_box("Nothing was saved", error.errors)
            else:
                st.session_state[f"inputs_version_{day}"] = version + 1
                st.session_state["inputs_notice"] = (f"Saved {len(record['games'])} games of {day}. Press Import "
                                                     "now to record them in the journal.")
                st.rerun()
        if start:
            problems = ui.start_job(current, [runs.Step("market"), runs.Step("q1")], "Import now")
            if problems:
                ui.errors_box("Import now did not start", problems)
            else:
                st.rerun()

ui.skip_refresh_option(disabled=not state.writable)
