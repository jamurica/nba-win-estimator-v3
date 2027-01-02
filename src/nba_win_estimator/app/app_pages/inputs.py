"""Inputs: the lines, missing-core flags and closing lines of each game, saved under data/inputs.

One tab per current NBA date, the default date first (``dates.split_dates``), and an Archive tab with the earlier
dates, which stay listed for closing lines. Each date opens game by game (``input_wizard``); the table shows the same
saved values and saves to the same file. Save checks every row with the import validators and writes the whole date or
nothing. Import now runs Import Market Lines and then Import Q1 Inputs as one job. The
values the journal holds come from the fixture exports and are shown beside each row.

Above both modes stand the injury report (``report_box``), the lines of the evening (``fetch_box``) and the search for a
player (``finder``), below them the optional fields (``extra_inputs``), and after the Archive the tab with the roster
changes (``roster_tab``).
"""

from collections.abc import Mapping
from dataclasses import replace

import pandas as pd
import streamlit as st

from nba_win_estimator import app_inputs, market_values, player_status, pregame, roster
from nba_win_estimator.app import (
    evening,
    evening_chain,
    extra_inputs,
    fetch_box,
    finder,
    input_rows,
    input_wizard,
    player_rows,
    report_box,
    roster_tab,
    runs,
    ui,
)
from nba_win_estimator.app.dates import ARCHIVE, date_label, split_dates
from nba_win_estimator.app.input_rows import number, show, text
from nba_win_estimator.q1_market import BUCKET_LABELS

EDITABLE = input_rows.LABELS
OWN_LINES = tuple(extra_inputs.LABELS)  # My own bookmaker's lines are text: a whole number gets .5.
NUMBERS = (*OWN_LINES, *app_inputs.CLOSING_FIELDS)
FLAGS = ("home_missing", "away_missing")
CHECKS = {"home_checked": "Home checked", "away_checked": "Away checked"}
SIDES = input_rows.SIDES
PRICED = tuple(name for name in EDITABLE if name not in app_inputs.CLOSING_FIELDS)
READ_ONLY = ("Game", "Tipoff (Poland)", "Not imported yet", "Stored line", "Odds", "Model signal (unproven)", "Line status",
             "Stored flags", "Stored Q1 lines", "Q1 odds", "Q1 status", "Stored closing lines", "Issues",
             "Home core players", "Away core players")
MODES = ("Game by game", "Table")
ROSTER = "Roster changes"
ARCHIVE_DATE, WANTED_DATE = "inputs_archive_date", "inputs_archive_wanted"


def _rows(day: str, saved_rows: dict, fills: Mapping[str, pregame.Fill]) -> tuple[list[dict], pd.DataFrame, pd.DataFrame]:
    """The fixtures of one date in tipoff order, and the editor table: saved values, then what the journal holds. The table
    comes twice: as it is saved, and with fetched values in its empty cells."""
    identities, table = [], []
    for fixture in input_wizard.games_of(fixtures, day):
        identifier = fixture["fixture_id"]
        market, q1 = fixtures.market.get(identifier), fixtures.q1.get(identifier)
        closing = fixtures.closing.get(identifier)
        saved = input_wizard.saved_of(saved_rows, fixture)
        held = stored(fixture)
        standing = input_rows.standing(roster.seen_row(saved, market_entries, moment, _tipoff(fixture)) if saved else saved,
                                       fixture, fixtures, held, moment)
        line, inputs = input_rows.market_row(market, held), input_rows.q1_row(q1, held)
        game = f"{fixture.get('away_team_id')} @ {fixture.get('home_team_id')}"
        identities.append({**{key: fixture.get(key) for key in app_inputs.IDENTITY}, "_saved": saved, "_fixture": fixture,
                           "_ahead": input_rows.ahead(fixture, moment),
                           "_flags": {side: (inputs or {}).get(f"stored_{side}_missing") for side in SIDES},
                           "_standing": {"game": game, "late": ", ".join(standing.late),
                                         "missed": ", ".join(standing.missed)}})
        q1_stored = " / ".join(show((inputs or {}).get(f"stored_{name}_line")) for name in ("total", "home", "away"))
        table.append({
            "Game": game,
            "Tipoff (Poland)": (fixture.get("tipoff_pl") or "").replace("T", " ")[:16],
            **{label: (market_values.shown_line(number(saved.get(name))) or None) if name in OWN_LINES else saved.get(name)
               for name, label in EDITABLE.items()},
            **{label: bool(saved.get(name)) for name, label in CHECKS.items()},
            "Not imported yet": ", ".join(standing.waiting),
            "Stored line": number((line or {}).get("stored_line")),
            "Odds": market_odds if market else None,
            "Model signal (unproven)": (line or {}).get("tier"),
            "Line status": (line or {}).get("status") if line else "Not listed for total lines",
            "Stored flags": "; ".join((input_wizard.flags_text(inputs.get("stored_home_missing"),
                                                               inputs.get("stored_away_missing")),
                                       *input_rows.case_names(held))) if inputs else "",
            "Stored Q1 lines": q1_stored if inputs else "",
            "Q1 odds": q1_odds if q1 else None,
            "Q1 status": (inputs or {}).get("status") if inputs else "No Q1 inputs for this game",
            "Stored closing lines": input_wizard.stored_closing(closing),
            "Issues": "; ".join(issues.get(identifier, [])),
            "Home core players": (q1 or {}).get("home_core_players"),
            "Away core players": (q1 or {}).get("away_core_players"),
        })
    columns = list(EDITABLE.values())
    columns[columns.index(EDITABLE["home_missing"]):columns.index(EDITABLE["away_missing"]) + 1] = [
        EDITABLE["home_missing"], CHECKS["home_checked"], EDITABLE["away_missing"], CHECKS["away_checked"]]
    frame = pd.DataFrame(table, columns=["Game", "Tipoff (Poland)", *columns, *READ_ONLY[2:]],
                         index=[row["fixture_id"] for row in identities])  # Typed values follow the games.
    for name in app_inputs.CLOSING_FIELDS:
        frame[EDITABLE[name]] = pd.to_numeric(frame[EDITABLE[name]], errors="coerce")
    for name in OWN_LINES:
        frame[EDITABLE[name]] = frame[EDITABLE[name]].astype("string")
    start = frame.copy()
    for identifier, fill in fills.items():
        for name, value in extra_inputs.filled(fill).items():
            if name in OWN_LINES and identifier in start.index:
                start.loc[identifier, EDITABLE[name]] = market_values.shown_line(value)
    return identities, frame, start


def _tipoff(fixture: Mapping):
    return input_wizard.mark_box.tipoff_of(fixture)


def _own_line(cell: object, name: str, saved: Mapping, wrong: list[str] | None, game: str) -> float | None:
    """A typed line of my bookmaker. One that is no number is named in ``wrong``, and the saved one stands."""
    typed = None if cell is None or pd.isna(cell) else str(cell)
    try:
        return market_values.typed_line(market_values.half_point(typed), f"{game}, {extra_inputs.LABELS[name]}")
    except ValueError as error:
        if wrong is not None:
            wrong.append(str(error))
        return number(saved.get(name))


def _players(identities: list[dict], listed: dict) -> dict[tuple[str, str], list[dict]]:
    """The listed players of each game open for Q1 inputs, by fixture and side, with their saved or default status."""
    found = {(row["fixture_id"], side): player_rows.with_statuses(listed.get((row["fixture_id"], side), []),
                                                                  row["_saved"], side, ahead=row["_ahead"])
             for row in identities if row["fixture_id"] in fixtures.q1 for side in SIDES}
    return {key: members for key, members in found.items() if members}


def _player_table(day: str, version: int, identity: dict, players: dict) -> dict[tuple[str, str, str], str]:
    """The status editor of one game. Returns the shown status by fixture, side and player."""
    identifier = identity["fixture_id"]
    keys, rows = [], []
    for side in SIDES:
        for player in [row for _, _, members in player_rows.ordered(players.get((identifier, side), [])) for row in members]:
            keys.append((identifier, side, player_status.player_key(player)))
            rows.append({"Team": identity[f"{side}_team_id"], "Player": player["athlete_name"],
                         "Status": player["status"], "Group": player_status.GROUP_LABELS[player["player_group"]],
                         "Minutes or absence": player_rows.detail(player), "Roster change": player.get("roster") or ""})
    if not rows:
        return {}
    game = identity["_standing"]["game"]
    with st.expander(f"Players of {game}", icon=":material/groups:"):
        frame = pd.DataFrame(rows, index=["|".join(key) for key in keys])
        edited = st.data_editor(
            frame, key=f"inputs_players_{day}_{version}_{identifier}", hide_index=True, num_rows="fixed",
            width="stretch", height="content", alt=f"The status of each listed player of {game}",
            column_config={"Status": st.column_config.SelectboxColumn(options=list(player_status.STATUSES),
                                                                      required=True)},
            disabled=True if not state.writable else [name for name in frame if name != "Status"])
    return {key: status or frame["Status"].iloc[place]
            for place, (key, status) in enumerate(zip(keys, edited["Status"], strict=True))}


def _submitted(identities: list[dict], edited: pd.DataFrame, players: dict[tuple[str, str], list[dict]],
               statuses: dict[tuple[str, str, str], str], older: dict[tuple[str, str], list[str]],
               wrong: list[str] | None = None) -> dict[str, dict]:
    """The rows of the table as they would be saved, by fixture ID. ``statuses`` holds the shown player statuses.

    A changed status or a new tick in a checked column sets the flag from the players, but never against a flag typed
    without names: the two have to agree, or the store refuses the row. A flag typed as 0, 1 or 2+ replaces the
    statuses, and an unticked column clears them. The teams in ``older`` are saved with the present list.
    """
    rows = {}
    for identity, (_, row) in zip(identities, edited.iterrows(), strict=True):
        saved, identifier = identity["_saved"], identity["fixture_id"]
        values = {key: value for key, value in identity.items() if not key.startswith("_")}
        for name, label in EDITABLE.items():
            values[name] = _own_line(row[label], name, saved, wrong, identity["_standing"]["game"]) if name in OWN_LINES else \
                number(row[label]) if name in NUMBERS else text(row[label])
        for side in SIDES:
            flag, held = f"{side}_missing", bool(saved.get(f"{side}_checked"))
            members = players.get((identifier, side), [])
            typed = [{**player, "status": statuses.get((identifier, side, player_status.player_key(player)),
                                                       player["status"])} for player in members]
            ticked = bool(row[CHECKS[f"{side}_checked"]])
            changed = [player["status"] for player in typed] != [player["status"] for player in members]
            if changed or ticked and (not held or older.get((identifier, side)) and values[flag] == saved.get(flag)):
                values.update({f"{side}_checked": True, f"{side}_out": player_status.core_out(typed),
                               f"{side}_players": player_status.clean_players(typed, side) or None})
                if held and values[flag] == saved.get(flag):
                    values[flag] = None  # The store sets it from the players. A flag typed as well has to agree.
            elif held and ticked and values[flag] == saved.get(flag):
                values.update({name: saved[name] for name in (f"{side}_checked", f"{side}_out", f"{side}_players")
                               if saved.get(name) is not None})
            elif held and not ticked and values[flag] == saved.get(flag):
                values[flag] = None
        rows[identifier] = values
    return rows


def _table(day: str, saved_rows: dict, fills: Mapping[str, pregame.Fill]) -> None:
    version = st.session_state.setdefault(f"inputs_version_{day}", 0)
    if fills and _edited(day, version) and st.session_state.get(f"inputs_filled_{day}") != version:
        # Another table would drop what was typed into this one. The fetched values come after it is saved.
        st.caption("The fetched lines fill the empty cells as soon as you have saved what you typed here.")
        fills = {}
    if fills:
        st.session_state[f"inputs_filled_{day}"] = version
    identities, frame, start = _rows(day, saved_rows, fills)
    key = f"inputs_{day}_{version}"
    config = {
        EDITABLE["line"]: st.column_config.TextColumn(help=f"Full-game total points line. {extra_inputs.HALF_HELP}"),
        EDITABLE["notes"]: st.column_config.TextColumn(max_chars=app_inputs.NOTE_LIMIT),
        **{EDITABLE[name]: st.column_config.SelectboxColumn(options=list(BUCKET_LABELS),
                                                            help="Missing core players: 0, 1 or 2+")
           for name in FLAGS},
        **{label: st.column_config.CheckboxColumn(
            help="Tick when you have read the injury report for this team, even when nobody is out. The flag then "
                 "comes from the player statuses below.") for label in CHECKS.values()},
        **{EDITABLE[name]: st.column_config.TextColumn(help=extra_inputs.HALF_HELP)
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
    locked = list(READ_ONLY) if listed else [*READ_ONLY, *(EDITABLE[name] for name in PRICED), *CHECKS.values()]
    if not listed:
        st.caption("This date is listed for closing lines only: its lines and flags can no longer be changed.")
    edited = st.data_editor(start, key=key, hide_index=True, num_rows="fixed", width="stretch",
                            column_config=config, disabled=True if not state.writable else locked)
    if halved := _halved(identities, edited):
        st.caption(f"Will be saved: {'; '.join(halved)}.")
    games = [row["_fixture"] for row in identities]
    held_version, entries = st.session_state.get(f"inputs_market_{day}", (None, ()))
    extra_key = f"inputs_extra_{day}_{version}"
    if held_version != version or not _edited(day, version):
        entries = market_entries  # Nothing typed: the fields follow what is saved.
    st.session_state[f"inputs_market_{day}"] = (version, entries)
    extras: dict[str, dict] = {}
    touched: set[str] = set()
    opens = extra_inputs.switch(current, market_entries, state, f"table_{day}", moment)
    if opens:
        extras, touched = extra_inputs.table(games, entries, key=extra_key, enabled=state.writable, fills=fills)
    touched |= set(fills)
    if fills:
        st.caption(f":material/cloud_download: Filled from {next(iter(fills.values())).offer.label}, not saved yet.")
    players = _players(identities, player_rows.listed(changes))
    statuses: dict[tuple[str, str, str], str] = {}
    if players:
        st.markdown("**Player statuses**", help=player_rows.LONG_NOTE)
        st.caption(f"{player_rows.STATUS_HELP} {player_rows.CORE_NOTE} A changed status ticks the team as checked.")
        with st.container(gap="xsmall"):
            for identity in identities:
                statuses |= _player_table(day, version, identity, players)
    waiting = [f"{row['Game']}: {row['Not imported yet']}" for _, row in frame.iterrows() if row["Not imported yet"]]
    if waiting:
        st.warning("\n".join(f"- {item}" for item in waiting), title="Saved but not imported yet",
                   icon=":material/pending:")
    input_wizard.not_counted([row["_standing"] for row in identities])
    older = {(row["fixture_id"], side): player_rows.outdated(
        players.get((row["fixture_id"], side), []),
        roster.seen_row(row["_saved"], market_entries, moment, _tipoff(row["_fixture"])) if row["_saved"] else row["_saved"], side)
             for row in identities if row["fixture_id"] in fixtures.q1 for side in SIDES}
    named: dict[str, list[str]] = {}
    for row in identities:
        named.setdefault(row["_standing"]["game"], []).extend(
            text for side in SIDES for text in older.get((row["fixture_id"], side), []))
    player_rows.show_outdated(named, "Press Save to use the present list.")
    shown = _submitted(identities, frame, players, {}, older)
    wrong: list[str] = []
    present_rows = _submitted(identities, edited, players, statuses, older, wrong)
    typed = {name: row for name, row in present_rows.items() if row != shown[name]}
    again = {name for (name, _), texts in older.items() if texts} - set(typed)  # Saved with the others, on Save.
    kept = [f"{row['_standing']['game']} {side} **{row['_flags'][side]}**" for row in identities for side in SIDES
            if (row["fixture_id"], side) in players and row["_flags"][side]
            and not present_rows[row["fixture_id"]].get(f"{side}_missing")
            and not present_rows[row["fixture_id"]].get(f"{side}_checked")]
    if kept:
        st.caption(f"Blank flags: the journal keeps {', '.join(kept)} and the statuses behind them. To change one, tick "
                   "its checked column and save.")
    for identity in identities:
        row = present_rows[identity["fixture_id"]]
        held = {side: app_inputs.side_players(row, side) for side in SIDES}
        player_rows.show_cases({side: app_inputs.flag_from_ticks(player_status.core_out(held[side])) if held[side]
                                else row.get(f"{side}_missing") for side in SIDES}, held, identity["_standing"]["game"])
    present = {row["fixture_id"]: row["_saved"] for row in identities}
    opened = input_rows.opened_rows(f"inputs_opened_{day}", version, present, typed)
    conflict = input_rows.conflicts(typed, present, opened, input_rows.game_text)
    others = [row for name, row in typed.items() if name not in conflict]
    names = {row["fixture_id"]: row["_standing"]["game"] for row in identities}
    chosen = input_rows.choose(day, conflict, present, names, others=bool(others))
    unsaved = _edited(day, version)
    with st.container(horizontal=True):
        save = st.button("Save", key=f"save_{day}", type="primary", icon=":material/save:",
                         disabled=not state.writable or not (unsaved or again or fills))
        import_now = st.button("Import now", key=f"import_{day}", icon=":material/upload:",
                          disabled=not state.writable or unsaved,
                          help="Save the changes first." if unsaved else
                          "Runs Import Market Lines, then Import Q1 Inputs, for every saved date.")
    if (chosen or save and not conflict) and wrong:
        ui.errors_box("Nothing was saved", wrong)
    elif chosen or save and not conflict:
        # Only the games typed into are saved and checked. Keeping a saved version saves the others.
        rows = [*(others if chosen == "saved" else typed.values()), *(present_rows[name] for name in sorted(again))]
        dropped = set(conflict) if chosen == "saved" else set()
        try:
            built = _extras(identities, present_rows, {row["fixture_id"] for row in rows} | touched - dropped, extras, entries, fills)
            if rows:
                app_inputs.save_games(current.data_dir, day, rows, fixtures=fixtures,
                                      opened={**opened, **{name: present[name] for name in conflict}}, now=moment)
        except app_inputs.ChangedError:
            st.rerun()  # Saved elsewhere since this run of the page read the file: show both versions.
        except app_inputs.InputError as error:
            ui.errors_box("Nothing was saved", error.errors)
        else:
            st.session_state[f"inputs_version_{day}"] = version + 1
            st.session_state["inputs_problem"] = extra_inputs.store(current, built, moment)
            for identifier in fills:
                fetch_box.forget(day, identifier)
            if saved_games := {row["fixture_id"] for row in rows} | touched - dropped:
                count = len(saved_games)
                st.session_state["inputs_notice"] = " ".join((
                    f"Saved {count} {'game' if count == 1 else 'games'} of {day}." + (
                        " Press Import now to record them in the journal." if rows else ""),
                    *(f"{text}." for one in built for text in one.told)))
            st.rerun()
    if import_now:
        problems = ui.start_job(current, [runs.Step("market"), runs.Step("q1")], "Import now")
        if problems:
            ui.errors_box("Import now did not start", problems)
        else:
            st.rerun()


def _halved(identities: list[dict], edited: pd.DataFrame) -> list[str]:
    """The typed lines that become another number when they are saved, by game."""
    found = []
    for identity, (_, row) in zip(identities, edited.iterrows(), strict=True):
        for name in OWN_LINES:
            cell = row[EDITABLE[name]]
            typed = "" if cell is None or pd.isna(cell) else str(cell).strip()
            if (becomes := market_values.half_point(typed)) != typed.replace(",", "."):
                found.append(f"{identity['_standing']['game']} {EDITABLE[name].lower()} **{becomes}**")
    return found


def _extras(identities: list[dict], rows: Mapping[str, dict], chosen: set[str], extras: Mapping[str, dict],
            entries, fills: Mapping[str, pregame.Fill]) -> list[extra_inputs.Built]:
    """What the save adds beside the lines: odds, winner, handicap and market line of the games that are saved."""
    built, errors = [], []
    for identity in identities:
        identifier, fixture = identity["fixture_id"], identity["_fixture"]
        if identifier not in chosen:
            continue
        lines = {market: number(rows[identifier].get(name)) for market, name in extra_inputs.ROW_OF.items()}
        try:
            built.append(extra_inputs.build(extra_inputs.entries_of(entries, fixture), fixture, lines, extras.get(identifier),
                                            now=moment, fill=fills.get(identifier), hand=pregame.typed_origin(market_entries)))
        except app_inputs.InputError as error:
            errors += [f"{identity['_standing']['game']}: {text}" for text in error.errors]
    if errors:
        raise app_inputs.InputError(errors)
    return built


def _date(day: str, *, find: bool = True) -> None:
    """One NBA date, game by game or as a table, with the search for a player above both."""
    try:
        saved_rows = app_inputs.load_games(current.data_dir, day)
    except ValueError as error:
        st.error(f"The saved inputs of {day} could not be read: {error}")
        saved_rows = {}
    context = input_wizard.Context(current, state, fixtures, day, saved_rows, market_odds, q1_odds, issues, moment, stored, market_entries)
    lines = fetch_box.Lines(day, ())
    if find:
        games = input_wizard.games_of(fixtures, day)
        row_of = lambda game: input_wizard.saved_of(saved_rows, game)  # noqa: E731
        own = {game["fixture_id"]: row_of(game) for game in games}
        unsaved = _unsaved(day) or finder.waiting(day)
        report_box.box(current, state, day, games, own, player_rows.listed(changes), fixtures, unsaved, lambda: _redraw(day), moment,
                       flagged=context.flagged, before_day=context.played_before())
        lines = fetch_box.read(current, day, games, row_of, _stored_lines, _open_markets, market_entries, moment)
        evening_chain.box(current, state, lines, market_entries, _stored_lines, _open_markets, unsaved, f"report_{day}" in st.session_state,
                          lambda: _redraw(day), moment)
        fetch_box.box(current, state, lines, market_entries, fixtures, row_of, _unsaved(day), lambda: _redraw(day), moment)
        finder.box(current, state, day, games, own, player_rows.listed(changes), changes, fixtures, moment)
    mode = st.radio("Entry", MODES, horizontal=True, key=f"inputs_mode_{day}", label_visibility="collapsed",
                    persist_state="page")
    if mode == MODES[0]:
        input_wizard.render(replace(context, fills=lines.fills))
    else:
        _table(day, saved_rows, lines.fills)


def _stored_lines(fixture: Mapping) -> dict[str, float | None]:
    """My lines that the journal holds for a game."""
    held = stored(fixture)
    line = input_rows.market_row(fixtures.market.get(fixture["fixture_id"]), held)
    inputs = input_rows.q1_row(fixtures.q1.get(fixture["fixture_id"]), held)
    return {market_values.FULL: number((line or {}).get("stored_line")),
            **{market: number((inputs or {}).get(f"stored_{market.removeprefix('q1_')}_line")) for market in market_values.Q1}}


def _open_markets(fixture: Mapping) -> list[str]:
    """The markets whose lines can still be typed for a game."""
    listed = {market_values.FULL: fixture["fixture_id"] in fixtures.market,
              **dict.fromkeys(market_values.Q1, fixture["fixture_id"] in fixtures.q1)}
    return [market for market in market_values.MARKETS if listed.get(market, True)]


def _redraw(day: str) -> None:
    """Open the fields of a date anew from what is saved, in both modes."""
    input_wizard.discard(day)
    st.session_state[f"inputs_version_{day}"] = st.session_state.get(f"inputs_version_{day}", 0) + 1


def _edited(day: str, version: int) -> bool:
    """Whether the table of a date or one of its player tables holds an edit."""
    return any(bool((value or {}).get("edited_rows")) for name, value in st.session_state.items()
               if name in (f"inputs_{day}_{version}", f"inputs_extra_{day}_{version}")
               or str(name).startswith(f"inputs_players_{day}_{version}_"))


def _unsaved(day: str) -> bool:
    return _edited(day, st.session_state.get(f"inputs_version_{day}", 0)) or input_wizard.unsaved(day)


def _discard(day: str, wanted: str) -> None:
    _redraw(day)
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
    if problem := st.session_state.pop("inputs_problem", None):
        st.error(problem, title="Not everything was saved")

market_entries, market_problem = ui.market_entries(current)
if market_problem:
    messages.error(market_problem, title="The odds, market lines and roster changes cannot be read")
changes = roster.items(market_entries)
fixtures = app_inputs.read_fixtures(current.data_dir)
moment = ui.now()
dates, archive = split_dates([*fixtures.market.values(), *fixtures.q1.values(), *fixtures.closing.values()], moment)
with messages:
    if not dates and evening.offer_next(current, state, moment):
        pass  # A day without games: the next date is named, with a button when it can be loaded now.
    elif not dates and not archive:
        st.info("No game is listed for input yet. Daily Update lists today's and tomorrow's games.")
    elif not dates:
        st.warning("The listed games are not today's or tomorrow's. Run Daily Update to list the current games.",
                   title="Games are out of date")
market_odds, q1_odds = input_wizard.default_odds(current.data_dir)
market_issues, q1_issues = input_wizard.issues("market_issues"), input_wizard.issues("q1_issues")
stored = input_rows.journal()
issues = {key: [*market_issues.get(key, []), *q1_issues.get(key, [])] for key in {*market_issues, *q1_issues}}
st.caption(f"Total lines are stored at the default odds {show(market_odds)} and Q1 lines at {show(q1_odds)}, set "
           "on the Settings page; your own odds beside a line are optional. A blank line or flag keeps the value the journal "
           "holds. Flags count the missing core players: 0, 1 or 2+. An uncertain player counts as playing in the flag.")

# The Archive label never changes: a changed label would close the open tab as well.
tabs = st.tabs([*(date_label(day, moment) for day in dates), ARCHIVE, ROSTER])
for day, tab in zip(dates, tabs[:-2], strict=True):
    with tab:
        _date(day)
with tabs[-2]:
    if archive:
        st.caption(_without_closing(archive))
        _date(_archive_date(archive), find=False)
    else:
        st.info("No earlier date is listed. Dates with priced games stay here for 7 days, for closing lines.")
with tabs[-1]:
    roster_tab.render(current, market_entries, enabled=state.writable, now=moment)
