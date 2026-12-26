"""Inputs: the lines, missing-core flags and closing lines of each game, saved under data/inputs.

One tab per current NBA date, the default date first (``dates.split_dates``), and an Archive tab with the earlier
dates, which stay listed for closing lines. Each date opens game by game (``input_wizard``); the table shows the same
saved values and saves to the same file. Save checks every row with the import validators and writes the whole date or
nothing. Import now runs Import Market Lines and then Import Q1 Inputs as one job. The
values the journal holds come from the fixture exports and are shown beside each row.
"""

import pandas as pd
import streamlit as st

from nba_win_estimator import app_inputs
from nba_win_estimator.app import input_rows, input_wizard, runs, ui
from nba_win_estimator.app.dates import ARCHIVE, date_label, split_dates
from nba_win_estimator.app.input_rows import number, show, text
from nba_win_estimator.q1_market import BUCKET_LABELS

EDITABLE = input_rows.LABELS
NUMBERS = ("line", "total_line", "home_line", "away_line", *app_inputs.CLOSING_FIELDS)
FLAGS = ("home_missing", "away_missing")
PRICED = tuple(name for name in EDITABLE if name not in app_inputs.CLOSING_FIELDS)
READ_ONLY = ("Game", "Tipoff (Poland)", "Not imported yet", "Stored line", "Odds", "Model signal (unproven)", "Line status",
             "Stored flags", "Stored Q1 lines", "Q1 odds", "Q1 status", "Stored closing lines", "Issues",
             "Home core players", "Away core players")
MODES = ("Game by game", "Table")
ARCHIVE_DATE, WANTED_DATE = "inputs_archive_date", "inputs_archive_wanted"


def _rows(day: str, saved_rows: dict) -> tuple[list[dict], pd.DataFrame]:
    """The fixtures of one date in tipoff order, and the editor table: saved values, then what the journal holds."""
    identities, table = [], []
    for fixture in input_wizard.games_of(fixtures, day):
        identifier = fixture["fixture_id"]
        market, q1 = fixtures.market.get(identifier), fixtures.q1.get(identifier)
        closing = fixtures.closing.get(identifier)
        saved = input_wizard.saved_of(saved_rows, fixture)
        held = stored(fixture)
        standing = input_rows.standing(saved, fixture, fixtures, held, moment)
        line, inputs = input_rows.market_row(market, held), input_rows.q1_row(q1, held)
        game = f"{fixture.get('away_team_id')} @ {fixture.get('home_team_id')}"
        identities.append({**{key: fixture.get(key) for key in app_inputs.IDENTITY}, "_saved": saved,
                           "_standing": {"game": game, "late": ", ".join(standing.late),
                                         "missed": ", ".join(standing.missed)}})
        q1_stored = " / ".join(show((inputs or {}).get(f"stored_{name}_line")) for name in ("total", "home", "away"))
        table.append({
            "Game": game,
            "Tipoff (Poland)": (fixture.get("tipoff_pl") or "").replace("T", " ")[:16],
            **{label: saved.get(name) for name, label in EDITABLE.items()},
            "Not imported yet": ", ".join(standing.waiting),
            "Stored line": number((line or {}).get("stored_line")),
            "Odds": market_odds if market else None,
            "Model signal (unproven)": (line or {}).get("tier"),
            "Line status": (line or {}).get("status") if line else "Not listed for total lines",
            "Stored flags": (input_wizard.flags_text(inputs.get("stored_home_missing"),
                                                     inputs.get("stored_away_missing")) if inputs else ""),
            "Stored Q1 lines": q1_stored if inputs else "",
            "Q1 odds": q1_odds if q1 else None,
            "Q1 status": (inputs or {}).get("status") if inputs else "No Q1 inputs for this game",
            "Stored closing lines": input_wizard.stored_closing(closing),
            "Issues": "; ".join(issues.get(identifier, [])),
            "Home core players": (q1 or {}).get("home_core_players"),
            "Away core players": (q1 or {}).get("away_core_players"),
        })
    frame = pd.DataFrame(table, columns=["Game", "Tipoff (Poland)", *EDITABLE.values(), *READ_ONLY[2:]],
                         index=[row["fixture_id"] for row in identities])  # Typed values follow the games.
    for name in NUMBERS:
        frame[EDITABLE[name]] = pd.to_numeric(frame[EDITABLE[name]], errors="coerce")
    return identities, frame


def _submitted(identities: list[dict], edited: pd.DataFrame) -> dict[str, dict]:
    """The rows of the table as they would be saved, by fixture ID."""
    rows = {}
    for identity, (_, row) in zip(identities, edited.iterrows(), strict=True):
        saved = identity["_saved"]
        values = {key: value for key, value in identity.items() if not key.startswith("_")}
        for name, label in EDITABLE.items():
            values[name] = number(row[label]) if name in NUMBERS else text(row[label])
        for side in ("home", "away"):
            # The players ticked in the wizard stay with an unchanged flag; a flag typed here replaces them.
            if saved.get(f"{side}_checked") and values[f"{side}_missing"] == saved.get(f"{side}_missing"):
                values[f"{side}_checked"], values[f"{side}_out"] = True, saved.get(f"{side}_out") or []
        rows[identity["fixture_id"]] = values
    return rows


def _table(day: str, saved_rows: dict) -> None:
    identities, frame = _rows(day, saved_rows)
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
        **{EDITABLE[name]: st.column_config.NumberColumn(min_value=0.5, step=0.5, format="%.1f",
                                                         help=input_wizard.CLOSING_NOTE)
           for name in app_inputs.CLOSING_FIELDS},
        "Stored line": st.column_config.NumberColumn(format="%.1f"),
        "Odds": st.column_config.NumberColumn(format="%.2f", help="Default odds stored with a new line"),
        "Q1 odds": st.column_config.NumberColumn(format="%.2f", help="Default odds stored with new Q1 lines"),
        "Stored flags": st.column_config.TextColumn(help="Home / away flags the journal holds"),
        "Stored Q1 lines": st.column_config.TextColumn(help="Total / home / away Q1 lines the journal holds"),
        "Stored closing lines": st.column_config.TextColumn(help="The closing lines the journal holds"),
    }
    listed = any(row["fixture_id"] in fixtures.market or row["fixture_id"] in fixtures.q1 for row in identities)
    # A past date is listed for closing lines only: its priced columns are view-only.
    locked = list(READ_ONLY) if listed else [*READ_ONLY, *(EDITABLE[name] for name in PRICED)]
    if not listed:
        st.caption("This date is listed for closing lines only: its lines and flags can no longer be changed.")
    edited = st.data_editor(frame, key=key, hide_index=True, num_rows="fixed", width="stretch",
                            column_config=config, disabled=True if not state.writable else locked)
    waiting = [f"{row['Game']}: {row['Not imported yet']}" for _, row in frame.iterrows() if row["Not imported yet"]]
    if waiting:
        st.warning("\n".join(f"- {item}" for item in waiting), title="Saved but not imported yet",
                   icon=":material/pending:")
    input_wizard.not_counted([row["_standing"] for row in identities])
    shown = _submitted(identities, frame)
    typed = {name: row for name, row in _submitted(identities, edited).items() if row != shown[name]}
    present = {row["fixture_id"]: row["_saved"] for row in identities}
    opened = input_rows.opened_rows(f"inputs_opened_{day}", version, present, typed)
    conflict = input_rows.conflicts(typed, present, opened, input_rows.game_text)
    others = [row for name, row in typed.items() if name not in conflict]
    names = {row["fixture_id"]: row["_standing"]["game"] for row in identities}
    chosen = input_rows.choose(day, conflict, present, names, others=bool(others))
    changes = st.session_state.get(key) or {}
    unsaved = bool(changes.get("edited_rows"))
    with st.container(horizontal=True):
        save = st.button("Save", key=f"save_{day}", type="primary", icon=":material/save:",
                         disabled=not state.writable or not unsaved)
        start = st.button("Import now", key=f"import_{day}", icon=":material/upload:",
                          disabled=not state.writable or unsaved,
                          help="Save the changes first." if unsaved else
                          "Runs Import Market Lines, then Import Q1 Inputs, for every saved date.")
    if chosen or save and not conflict:
        # Only the games typed into are saved and checked. Keeping a saved version saves the others.
        rows = others if chosen == "saved" else list(typed.values())
        try:
            if rows:
                app_inputs.save_games(current.data_dir, day, rows, fixtures=fixtures,
                                      opened={**opened, **{name: present[name] for name in conflict}}, now=moment)
        except app_inputs.ChangedError:
            st.rerun()  # Saved elsewhere since this run of the page read the file: show both versions.
        except app_inputs.InputError as error:
            ui.errors_box("Nothing was saved", error.errors)
        else:
            st.session_state[f"inputs_version_{day}"] = version + 1
            if rows:
                st.session_state["inputs_notice"] = (f"Saved {len(rows)} {'game' if len(rows) == 1 else 'games'} of "
                                                     f"{day}. Press Import now to record them in the journal.")
            st.rerun()
    if start:
        problems = ui.start_job(current, [runs.Step("market"), runs.Step("q1")], "Import now")
        if problems:
            ui.errors_box("Import now did not start", problems)
        else:
            st.rerun()


def _date(day: str) -> None:
    """One NBA date, game by game or as a table."""
    try:
        saved_rows = app_inputs.load_games(current.data_dir, day)
    except ValueError as error:
        st.error(f"The saved inputs of {day} could not be read: {error}")
        saved_rows = {}
    mode = st.radio("Entry", MODES, horizontal=True, key=f"inputs_mode_{day}", label_visibility="collapsed",
                    persist_state="page")
    if mode == MODES[0]:
        input_wizard.render(input_wizard.Context(current, state, fixtures, day, saved_rows, market_odds, q1_odds,
                                                 issues, moment, stored))
    else:
        _table(day, saved_rows)


def _unsaved(day: str) -> bool:
    table = st.session_state.get(f"inputs_{day}_{st.session_state.get(f'inputs_version_{day}', 0)}") or {}
    return bool(table.get("edited_rows")) or input_wizard.unsaved(day)


def _discard(day: str, wanted: str) -> None:
    input_wizard.discard(day)
    st.session_state[f"inputs_version_{day}"] = st.session_state.get(f"inputs_version_{day}", 0) + 1
    st.session_state[ARCHIVE_DATE] = wanted


def _archive_date(days: list[str]) -> str:
    """The chosen archive date. Only that date is drawn, and Streamlit drops the values of fields it does not draw, so
    a date with unsaved values stays open until they are saved or discarded."""
    chosen = st.session_state.get(ARCHIVE_DATE, days[0])
    held = next((day for day in days if _unsaved(day)), None)
    if held is None:
        st.session_state.pop(WANTED_DATE, None)
    elif chosen != held:
        st.session_state[ARCHIVE_DATE], st.session_state[WANTED_DATE] = held, chosen
    with st.container():
        day = st.selectbox("Archive date", days, key=ARCHIVE_DATE)
        wanted = st.session_state.get(WANTED_DATE)
        if held and wanted in days:
            st.warning(f"{held} has values you have not saved. Save them first, or discard them to open {wanted}.",
                       title="Unsaved values", icon=":material/edit_off:")
            st.button(f"Discard and open {wanted}", key="inputs_archive_discard", on_click=_discard,
                      args=(held, wanted))
    return day


def _without_closing(days: list[str]) -> str:
    """How many priced games of these dates have no closing line, saved or stored, that can still be entered."""
    counts = {}
    for day in days:
        try:
            saved_rows = app_inputs.load_games(current.data_dir, day)
        except ValueError:
            saved_rows = {}
        counts[day] = sum(
            app_inputs.closing_open(fixture, moment) is None and not input_wizard.stored_closing(fixture)
            and all(input_wizard.saved_of(saved_rows, fixture).get(name) is None for name in app_inputs.CLOSING_FIELDS)
            for fixture in fixtures.closing.values() if fixture.get("game_date") == day)
    total = sum(counts.values())
    if not total:
        return "No priced game in the archive is missing a closing line."
    return (f"{total} priced {'game' if total == 1 else 'games'} in the archive still without a closing line: "
            + ", ".join(f"{day} ({count})" for day, count in counts.items() if count) + ".")


current = ui.page_header("Inputs", "The total line, missing-core flags and Q1 lines of each game for today and "
                                   "tomorrow, and the closing lines from tipoff. Save keeps them in data/inputs; "
                                   "Import now records them in the journal.")
state = ui.input_state(current)
# The messages that come and go have one fixed place: an element added above the tabs would close the open tab.
messages = st.container()
with messages:
    ui.input_banner(state)
    if notice := st.session_state.pop("inputs_notice", None):
        st.success(notice, icon=":material/check_circle:")

fixtures = app_inputs.read_fixtures(current.data_dir)
moment = ui.now()
dates, archive = split_dates([*fixtures.market.values(), *fixtures.q1.values(), *fixtures.closing.values()], moment)
if not dates and not archive:
    st.info("No game is listed for input yet. Daily Update lists today's and tomorrow's games.")
    st.stop()
if not dates:
    messages.warning("The listed games are not today's or tomorrow's. Run Daily Update to list the current games.",
                     title="Games are out of date")
market_odds, q1_odds = input_wizard.default_odds(current.data_dir)
market_issues, q1_issues = input_wizard.issues("market_issues"), input_wizard.issues("q1_issues")
stored = input_rows.journal()
issues = {key: [*market_issues.get(key, []), *q1_issues.get(key, [])] for key in {*market_issues, *q1_issues}}
st.caption(f"Total lines are stored at the default odds {show(market_odds)} and Q1 lines at {show(q1_odds)}, set "
           "on the Settings page; no odds are entered per game. A blank line or flag keeps the value the journal "
           "holds. Flags count the missing core players: 0, 1 or 2+.")

# The Archive label never changes: a changed label would close the open tab as well.
tabs = st.tabs([*(date_label(day, moment) for day in dates), ARCHIVE])
for day, tab in zip(dates, tabs[:-1], strict=True):
    with tab:
        _date(day)
with tabs[-1]:
    if archive:
        st.caption(_without_closing(archive))
        _date(_archive_date(archive))
    else:
        st.info("No earlier date is listed. Dates with priced games stay here for 7 days, for closing lines.")

