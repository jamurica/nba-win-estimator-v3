"""The Inputs page's game-by-game mode, and the helpers it shares with the table mode.

One step per game, in tipoff order: what the journal holds, the forecast totals, the players of both teams with a
status each, the line fields and, from tipoff for seven days, the closing-line fields. Save and next calls
``app_inputs.save_game``, so the wizard and the table use the same validators and the same file. A missing-core flag
is set here only for a team whose absences were checked: it is the number of core players marked Out, 0, 1 or 2+. A
summary of the date ends the steps, with one Import now.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime

import streamlit as st

from nba_win_estimator import (
    app_inputs,
    market_store,
    market_values,
    player_status,
    pregame,
    report_store,
    report_times,
    roster,
)
from nba_win_estimator.app import (
    extra_inputs,
    fetch_box,
    input_rows,
    mark_box,
    player_rows,
    report_waits,
    runs,
    ui,
)
from nba_win_estimator.app.input_rows import (
    CLOSING,
    Q1_LINES,
    SIDES,
    number,
    show,
    text,
)
from nba_win_estimator.app.paths import AppPaths
from nba_win_estimator.closing_lines import MARKET_LABELS
from nba_win_estimator.market_store import Entry, MarketError
from nba_win_estimator.q1_market import q1_settings
from nba_win_estimator.v41_market import market_settings

CLOSING_NOTE = ("The closing line is the last line before tipoff, not a live (in-game) line. Enter it from tipoff "
                "for 7 days.")
LATE_TEXT = "Stored after tipoff, so late; they do not count: "
MISSED_TEXT = "Saved but never imported, and can no longer be imported: "
UNOFFICIAL = ("A status from an unofficial page is best set to *Uncertain*, unless the player is surely out. What you set stays yours, with its "
              "time; a newer official report shows both and proposes its own.")
Q1_LABELS = {"b0": "B0", "b0_offsets": "B0+offsets", "ridge": "Challenger"}


# --- Shared with the table ------------------------------------------------------------------------------------------


def stored_closing(closing: Mapping | None) -> str:
    """The closing lines the journal holds for a game, for example "Total 221.5, Q1 total 55.5"."""
    values = [f"{MARKET_LABELS[market]} {show((closing or {}).get(column))}" for market, column in CLOSING.values()
              if number((closing or {}).get(column)) is not None]
    return ", ".join(values)


def default_odds(data_dir) -> tuple[float | None, float | None]:
    """The default odds new total and Q1 lines are stored at, from the saved settings."""
    try:
        settings = app_inputs.load_settings(data_dir)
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


def issues(key: str) -> dict[str, list[str]]:
    table = ui.table(key)
    found: dict[str, list[str]] = {}
    if ui.available(table, quiet=True):
        for row in table.rows:
            if row.get("fixture_id") and row.get("message"):
                found.setdefault(row["fixture_id"], []).append(row["message"])
    return found


def games_of(fixtures: app_inputs.Fixtures, day: str) -> list[dict]:
    """The listed fixtures of one date in tipoff order; a market or Q1 listing wins over the closing listing."""
    listed = {**fixtures.closing, **fixtures.q1, **fixtures.market}
    return sorted((row for row in listed.values() if row.get("game_date") == day),
                  key=lambda row: (row.get("tipoff_utc") or "", row["fixture_id"]))


def saved_of(saved_rows: Mapping[str, dict], fixture: Mapping) -> dict:
    """The saved row of a fixture, or an empty one when it was saved for another fixture identity."""
    saved = saved_rows.get(fixture["fixture_id"]) or {}
    if saved and any(str(saved.get(key) or "") != str(fixture.get(key) or "") for key in app_inputs.IDENTITY):
        return {}  # The import ignores it.
    return saved


def flags_text(home: object, away: object) -> str:
    return f"{home or '–'} / {away or '–'}"


# --- The wizard -----------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Context:
    """What one date's steps need: the listings, saved rows, exports read once per run of the page."""

    current: AppPaths
    state: ui.InputState
    fixtures: app_inputs.Fixtures
    day: str
    saved: dict[str, dict]
    market_odds: float | None
    q1_odds: float | None
    issues: dict[str, list[str]]
    now: datetime
    stored: Callable[[Mapping], input_rows.Stored]  # What the journal holds of a game.
    entries: Sequence[Entry] = ()  # What was typed beside the lines, and the roster changes.
    fills: Mapping[str, pregame.Fill] = field(default_factory=dict)  # Fetched values for empty fields, by fixture.

    @property
    def changes(self) -> list[roster.Item]:
        return roster.items(self.entries)

    def seen(self, saved: Mapping, fixture: Mapping) -> dict:
        """A saved row as the import reads it, with the roster changes in force."""
        return roster.seen_row(saved, self.entries, self.now, mark_box.tipoff_of(fixture)) if saved else {}

    def flagged(self, fixture: Mapping, side: str) -> bool:
        """Whether a team has a flag, saved or in the journal, so that nothing is asked about it."""
        name, held = f"{side}_missing", self.stored(fixture)
        return bool(self.seen(saved_of(self.saved, fixture), fixture).get(name) or (held.q1_in_time or held.q1).get(name)
                    or (self.fixtures.q1.get(fixture["fixture_id"]) or {}).get(f"stored_{name}"))

    def played_before(self) -> frozenset[str]:
        """The teams that also play on the date before, by the games that the exports know."""
        table = ui.table("results_queue")
        known = table.rows if ui.available(table, quiet=True) else []
        return report_times.played_before(date.fromisoformat(self.day), (
            *known, *self.fixtures.q1.values(), *self.fixtures.market.values(), *self.fixtures.closing.values()))

    def waiting(self) -> list[report_waits.Waiting]:
        """The teams of this date that are not checked, by the last report that was taken over."""
        try:
            taken = report_store.read(market_store.store_path(self.current.data_dir), day=self.day, read_only=self.current.demo)
        except (MarketError, OSError):
            taken = ()  # The box of the report says why.
        states, at = report_waits.of_report(taken, self.day)
        games = [game for game in games_of(self.fixtures, self.day) if game["fixture_id"] in self.fixtures.q1]
        return report_waits.teams(self.day, games, self.now, states=states, at=at, done=self.flagged, before=self.played_before())


def _forecasts() -> tuple[dict[str, tuple[str, float | None]], dict[str, tuple[str, float | None]]]:
    """The forecast total of each fixture (ensemble, or the Champion in a Fallback row) and its priced Q1 total."""
    totals: dict[str, tuple[str, float | None]] = {}
    table = ui.table("daily_ensemble")
    if ui.available(table, quiet=True):
        for row in table.rows:
            if row.get("row_type") == "game" and row.get("fixture_id"):
                fallback = row.get("state") == "Fallback" or number(row.get("ensemble_total")) is None
                totals[row["fixture_id"]] = (("Champion (fallback)", number(row.get("champion_total"))) if fallback
                                             else ("Ensemble", number(row.get("ensemble_total"))))
    q1: dict[str, tuple[str, float | None]] = {}
    table = ui.table("q1_forecasts")
    if ui.available(table, quiet=True):
        for row in table.rows:
            if row.get("row_type") == "game" and row.get("fixture_id"):
                variant = row.get("priced_variant") or "b0"
                column = {"b0_offsets": "offsets_total", "ridge": "challenger_total"}.get(variant, "b0_total")
                q1[row["fixture_id"]] = (Q1_LABELS.get(variant, variant), number(row.get(column)))
    return totals, q1


def _key(context: Context, version: int, identifier: str, name: str) -> str:
    return f"wizard_{context.day}_{version}_{identifier}_{name}"


def _uncheck(checked_key: str, defaults: dict[str, str]) -> None:
    if not st.session_state.get(checked_key):
        for key, status in defaults.items():
            st.session_state[key] = status


def _click(checked_key: str, status_key: str, default: str) -> None:
    if st.session_state.get(status_key) not in (None, default):
        st.session_state[checked_key] = True  # An exception checks the team's absences.


def _status_key(context: Context, version: int, identifier: str, side: str, player: Mapping) -> str:
    return _key(context, version, identifier, f"{side}_status_{player_status.player_key(player)}")


def _by_hand(context: Context, one: report_waits.Waiting, settings: Mapping) -> None:
    """Beside a team without a complete report: wait or act, and the pages I may read myself."""
    st.markdown(f"{one.badge} {one.text}")
    if links := app_inputs.hand_links(settings, one.team):
        with st.container(horizontal=True, gap="small"):
            for place, (name, url) in enumerate(links):
                st.link_button(name, url, icon=":material/open_in_new:", type="tertiary",
                               key=f"hand_link_{context.day}_{one.fixture_id}_{one.side}_{place}")
    st.caption(UNOFFICIAL)


def _absences(context: Context, version: int, fixture: Mapping, side: str, players: list[dict], saved: Mapping,
              journal: Mapping, *, enabled: bool, waiting: report_waits.Waiting | None = None,
              settings: Mapping | None = None) -> tuple[bool, list[dict]] | None:
    """The status of each listed player of one team, and whether its absences were checked; None without a list.
    ``journal`` holds the stored flags."""
    team = fixture.get(f"{side}_team_id") or side
    st.markdown(f"**{team}** ({side})")
    if waiting:
        _by_hand(context, waiting, settings or {})
    identifier = fixture["fixture_id"]
    if not players:
        if saved.get(f"{side}_checked"):
            out = ", ".join(saved.get(f"{side}_out") or []) or "nobody out"
            st.caption(f"Flag: **{saved.get(f'{side}_missing')}**, saved without player statuses ({out}). It stays as it is.")
        else:
            st.caption("No players are listed for this team. Daily Update lists them; the flag is not set here.")
        return None
    checked_key = _key(context, version, identifier, f"{side}_checked")
    st.session_state.setdefault(checked_key, bool(saved.get(f"{side}_checked")))
    keys = {_status_key(context, version, identifier, side, player): player for player in players}
    before = st.session_state.get(f"wizard_opened_{context.day}", {})
    for key, player in keys.items():  # An untouched status follows the list, also when the game starts meanwhile.
        if key not in st.session_state or key in before and st.session_state[key] == before[key]:
            st.session_state[key] = player["status"]
    st.checkbox("Absences checked", key=checked_key, disabled=not enabled, on_change=_uncheck,
                args=(checked_key, {key: player_status.default_status(player) for key, player in keys.items()}),
                help="Tick when you have read the injury report for this team, even when nobody is out. Without "
                     "it the flag stays blank (unconfirmed).")
    player_rows.show_outdated({"": player_rows.outdated(players, saved, side)}, "Save this game again to use the present "
                                                                                 "list.")
    names = {player_status.player_key(player): key for key, player in keys.items()}
    with st.container(gap="xsmall"):
        for title, note, members in player_rows.ordered(players):
            st.caption(f"**{title}**" + (f", {note}" if note else ""),
                       help=player_rows.LONG_NOTE if title == player_status.GROUP_LABELS[player_status.LONG_ABSENCE] else None)
            for player in members:
                key, name = names[player_status.player_key(player)], player["athlete_name"]
                with st.container(horizontal=True, vertical_alignment="center", gap="small"):
                    st.markdown(f"{name}  \n:small[:gray[{player_rows.label(player)}]]", width="stretch")
                    st.segmented_control(f"Status of {name}", player_status.STATUSES, key=key, required=True,
                                         label_visibility="collapsed", disabled=not enabled, on_change=_click,
                                         args=(checked_key, key, player_status.default_status(player)))
    typed = [{**player, "status": st.session_state.get(key) or player_status.default_status(player)}
             for key, player in keys.items()]
    checked = bool(st.session_state.get(checked_key))
    if left := player_rows.untouched(typed):
        st.caption(f"Out by the missed games, not touched by you: {', '.join(left)}. " + (
            "It counts, because the team is saved as checked." if checked and saved.get(f"{side}_checked") else
            "It counts once you have saved this team as checked."))
    season = ui.table("season_players")
    for item in roster.joined(context.changes, team, date.fromisoformat(context.day),
                              season.rows if ui.available(season, quiet=True) else []):
        minutes = f", {item.minutes:.1f} min per game before" if item.minutes else ""
        st.caption(f"New here: {item.athlete_name}{minutes} ({item.text}). Only a note until he has played for this team.")
    out = player_status.core_out(typed)
    typed_flag = None if saved.get(f"{side}_checked") else saved.get(f"{side}_missing")
    if checked:
        core, flag = sum(player["player_group"] == player_status.CORE for player in typed), app_inputs.flag_from_ticks(out)
        st.caption(f"Flag: **{flag}** ({len(out)} of {core} core players out)")
        if typed_flag not in (None, flag):
            st.warning(f"The flag {typed_flag} typed in the table becomes {flag}. Mark every core player who is out.")
    elif typed_flag:
        st.caption(f"Flag: **{typed_flag}**, saved in the table. Tick Absences checked to set it from the players.")
    elif held := journal.get(f"stored_{side}_missing"):
        st.caption(f"Flag: blank. The journal keeps its flag **{held}** and the statuses behind it. To change them, tick "
                   "Absences checked and save.")
    else:
        st.caption("Flag: blank (unconfirmed)")
    return checked, typed


def _line(label: str, value: object, key: str, *, enabled: bool, low: float = 0.5) -> float | None:
    return st.number_input(label, value=number(value), min_value=low, step=0.5, format="%.1f", key=key,
                           disabled=not enabled, placeholder="Blank keeps the stored value")


def _step(context: Context, version: int, index: int, games: list[dict], forecasts: tuple, listed: Mapping,
          opened: dict, entries: Sequence[Entry]) -> None:
    """One game. ``opened`` is the saved row its fields were opened with, and ``entries`` what was typed beside the lines
    at that time; the files may hold newer ones."""
    fixture = games[index]
    identifier = fixture["fixture_id"]
    market = context.fixtures.market.get(identifier)
    q1 = context.fixtures.q1.get(identifier)
    closing = context.fixtures.closing.get(identifier)
    saved = saved_of(context.saved, fixture)
    writable = context.state.writable
    tipoff = (fixture.get("tipoff_pl") or "").replace("T", " ")[:16]

    st.progress((index + 1) / (len(games) + 1), text=f"Game {index + 1} of {len(games)}")
    st.subheader(f"{fixture.get('away_team_id')} @ {fixture.get('home_team_id')}")
    totals, q1_totals = forecasts
    label, total = totals.get(identifier, ("Forecast", None))
    q1_label, q1_total = q1_totals.get(identifier, ("Q1", None))
    with st.container(horizontal=True):
        st.metric("Tipoff (Poland)", tipoff or "–")
        st.metric(f"Forecast total ({label})", "–" if total is None else f"{total:.1f}")
        st.metric(f"Q1 total ({q1_label})", "–" if q1_total is None else f"{q1_total:.1f}")
    stored = []
    held = context.stored(fixture)
    if line := input_rows.market_row(market, held):
        stored.append(f"Line {show(line.get('stored_line'))}, model signal {line.get('tier') or '–'}: "
                      f"{line.get('status') or '–'}")
    if inputs := input_rows.q1_row(q1, held):
        flags = flags_text(inputs.get("stored_home_missing"), inputs.get("stored_away_missing"))
        stored.append(f"Flags (home / away) {flags}; Q1 lines "
                      f"{' / '.join(show(inputs.get(f'stored_{name}_line')) for name in Q1_LINES)}: "
                      f"{inputs.get('status') or '–'}")
    stored += input_rows.case_names(held)
    if closing:
        stored.append(f"Closing lines: {stored_closing(closing) or 'none'}")
    if problems := context.issues.get(identifier):
        stored.append("Issues: " + "; ".join(problems))
    standing = input_rows.standing(context.seen(saved, fixture), fixture, context.fixtures, held, context.now)
    if standing.waiting:
        stored.append("Saved, not imported yet: " + ", ".join(standing.waiting))
    if standing.late:
        stored.append(LATE_TEXT + ", ".join(standing.late))
    if standing.missed:
        stored.append(MISSED_TEXT + ", ".join(standing.missed))
    st.markdown("**In the journal**\n" + "\n".join(f"- {item}" for item in stored or ["Nothing stored yet"]))

    settings = {}
    try:
        settings = app_inputs.load_settings(context.current.data_dir)
    except ValueError:
        pass
    st.link_button("NBA injury report", app_inputs.injury_report_url(settings), icon=":material/open_in_new:",
                   help="The official report; the link can be changed on the Settings page.")
    players = {side: player_rows.with_statuses(listed.get((identifier, side), []), opened, side,
                                               ahead=input_rows.ahead(fixture, context.now)) for side in SIDES}
    ticks = {}
    if q1:
        st.caption(f"{player_rows.STATUS_HELP} {player_rows.CORE_NOTE}")
        columns, waits = st.columns(2), {one.side: one for one in context.waiting() if one.fixture_id == identifier}
        for column, side in zip(columns, SIDES, strict=True):
            with column.container(key=_place(context.day, side)):
                ticks[side] = _absences(context, version, fixture, side, players[side], opened, inputs or {},
                                        enabled=writable, waiting=waits.get(side), settings=settings)
        _move_to_team(context.day)
        typed = {side: tick[1] for side, tick in ticks.items() if tick and tick[0]}
        player_rows.show_cases({side: app_inputs.flag_from_ticks(player_status.core_out(typed[side]))
                                if side in typed else opened.get(f"{side}_missing") for side in SIDES}, typed)
    else:
        st.caption("Q1 inputs and flags cover regular-season games at a home venue that the Q1 listing holds.")

    key = lambda name: _key(context, version, identifier, name)  # noqa: E731
    values: dict[str, object] = {}
    lines: dict[str, float | None] = {}
    wrong: list[str] = []
    _let_go(context.day, _fetched_fields(context.fills.get(identifier), key))
    fill = extra_inputs.whole(context.fills.get(identifier), key)
    st.session_state[f"wizard_filled_{context.day}"] = _fetched_fields(fill, key)
    fetched, came = extra_inputs.filled(fill), extra_inputs.sources(entries, fixture, context.fills.get(identifier))
    start = {**opened, **{name: value for name, value in fetched.items() if name in extra_inputs.LABELS}}
    extra_values = {**extra_inputs.opened(entries, fixture), **{name: value for name, value in fetched.items() if name not in start}}
    extra_values = extra_inputs.without_old_odds(extra_values, came, key)  # First: odds of an old line must not come back.
    _refill(context.day, {key(name): value for name, value in {**_line_texts(start), **extra_values}.items()})

    def own(name: str, field_market: str, enabled: bool) -> None:
        """A line of my bookmaker: the typed text, and the number it stands for."""
        label = extra_inputs.LABELS[name]
        shown = extra_inputs.own_line(label, start.get(name), key(name), enabled=enabled, source=came.get(field_market),
                                      odds=(key(f"{field_market}_first"), key(f"{field_market}_second")))
        try:
            values[name] = lines[field_market] = market_values.typed_line(shown, label)
        except ValueError as error:
            values[name] = lines[field_market] = number(opened.get(name))
            wrong.append(str(error))

    with st.container(horizontal=True):
        own("line", market_values.FULL, writable and bool(market))
        values["notes"] = st.text_input("Line notes", value=opened.get("notes") or "", key=key("notes"),
                                        max_chars=app_inputs.NOTE_LIMIT, disabled=not (writable and market))
    with st.container(horizontal=True):
        for name in Q1_LINES:
            own(f"{name}_line", f"q1_{name}", writable and bool(q1))
        values["q1_notes"] = st.text_input("Q1 notes", value=opened.get("q1_notes") or "", key=key("q1_notes"),
                                           max_chars=app_inputs.NOTE_LIMIT, disabled=not (writable and q1))
    st.caption(f"Stored at the default odds: total {show(context.market_odds)}, Q1 {show(context.q1_odds)} "
               "(Settings page). Blank keeps the value the journal holds.")

    opens = extra_inputs.switch(context.current, context.entries, context.state, f"{context.day}_{identifier}", context.now)
    closes = extra_inputs.closing_ready(fixture, context.now)
    extra = extra_inputs.fields(fixture, extra_values, lines, key=key, enabled=writable, q1=bool(q1), closing=closes, fetched=came,
                                odds={"full": context.market_odds, "q1": context.q1_odds}) if opens else None
    mark_box.show(context.current, context.entries, fixture, key=key("mark"), enabled=writable, now=context.now)

    open_problem = app_inputs.closing_open(closing, context.now) if closing else None
    closing_enabled = writable and bool(closing) and open_problem is None
    st.markdown("**Closing lines**")
    st.caption(CLOSING_NOTE + (f" {open_problem}." if open_problem else "")
               + ("" if closing else " Closing lines are taken for games with a priced line."))
    with st.container(horizontal=True):
        for name, (market_name, _column) in CLOSING.items():
            values[name] = _line(f"Closing {MARKET_LABELS[market_name]}", opened.get(name), key(name),
                                 enabled=closing_enabled)

    row = {name: fixture.get(name) for name in app_inputs.IDENTITY}
    row.update({name: saved.get(name) for name in (*app_inputs.GAME_FIELDS[len(app_inputs.IDENTITY):],)})
    if market:
        row.update(line=values["line"], notes=text(values["notes"]))
    if q1:
        row.update({f"{name}_line": values[f"{name}_line"] for name in Q1_LINES}, q1_notes=text(values["q1_notes"]))
        for side in SIDES:
            if ticks.get(side) is None:
                continue
            checked, statuses = ticks[side]
            row[f"{side}_checked"], row[f"{side}_out"] = checked, None  # The store takes the names from the statuses.
            row[f"{side}_players"] = player_status.clean_players(statuses, side) if checked else None
            if checked:
                row[f"{side}_out"] = player_status.core_out(statuses)
                row[f"{side}_missing"] = None  # The store sets it from the players.
            else:  # A flag typed in the table stays; one set from the players goes blank when unchecked again.
                row[f"{side}_missing"] = None if opened.get(f"{side}_checked") else opened.get(f"{side}_missing")
    if closing_enabled:
        row.update({name: values[name] for name in CLOSING})
    st.session_state[f"wizard_opened_{context.day}"] = {key(name): value for name, value in {
        **_opened(start, players), **(extra_values if opens else {})}.items()}

    name = f"{fixture.get('away_team_id')} @ {fixture.get('home_team_id')}"
    conflict = input_rows.conflicts({identifier: row}, {identifier: saved}, {identifier: opened}, input_rows.game_text)
    chosen = input_rows.choose(context.day, conflict, {identifier: saved}, {identifier: name})
    if chosen == "saved":
        discard(context.day)
        st.rerun()

    with st.container(horizontal=True):
        back = st.button("Back", key=key("back"), icon=":material/arrow_back:", disabled=index == 0)
        save = st.button("Save and next", key=key("save"), type="primary", icon=":material/save:",
                         disabled=not writable)
        skip = st.button("Skip", key=key("skip"), icon=":material/skip_next:",
                         help="Go to the next game without saving this one.")
    if (chosen == "page" or save and not conflict) and wrong:
        ui.errors_box("Nothing was saved", wrong)
        return
    if chosen == "page" or save and not conflict:
        try:
            built = extra_inputs.build(extra_inputs.entries_of(context.entries, fixture) if chosen else entries, fixture, lines,
                                       extra, now=context.now, fill=fill, hand=pregame.typed_origin(context.entries), cleared=True)
            app_inputs.save_game(context.current.data_dir, context.day, row, fixtures=context.fixtures,
                                 opened={identifier: saved if chosen else opened}, now=context.now)
        except app_inputs.ChangedError:
            st.rerun()  # Saved elsewhere since this run of the page read the file: show both versions.
        except app_inputs.InputError as error:
            ui.errors_box("Nothing was saved", error.errors)
            return
        st.session_state["inputs_problem"] = extra_inputs.store(context.current, [built], context.now)
        st.session_state["inputs_notice"] = " ".join((f"Saved {name}. Import now records it in the journal.",
                                                      *(f"{text}." for text in built.told)))
        fetch_box.forget(context.day, identifier)
        st.session_state.pop(f"wizard_filled_{context.day}", None)
        _go(context.day, index + 1)
    elif back:
        _go(context.day, index - 1)
    elif skip:
        _go(context.day, index + 1)


def _opened(saved: Mapping, players: Mapping[str, list[dict]]) -> dict[str, object]:
    """The value each field of a step opens with, by field name. ``players`` holds their opening statuses."""
    fields: dict[str, object] = {name: number(saved.get(name)) for name in CLOSING}
    fields.update(_line_texts(saved))
    fields.update({name: saved.get(name) or "" for name in ("notes", "q1_notes")})
    for side in SIDES:
        fields[f"{side}_checked"] = bool(saved.get(f"{side}_checked"))
        fields.update({f"{side}_status_{player_status.player_key(player)}": player["status"]
                       for player in players[side]})
    return fields


def _line_texts(row: Mapping) -> dict[str, str]:
    return {name: market_values.shown_line(number(row.get(name))) for name in extra_inputs.LABELS}


def _fetched_fields(fill: pregame.Fill | None, key: Callable[[str], str]) -> dict[str, dict[str, object]]:
    """What a fetch puts into the fields of the open step, by market."""
    return {market: {key(name): market_values.shown_line(value) if name in extra_inputs.LABELS else value
                     for name, value in extra_inputs.filled(replace(fill, quotes={market: quote})).items()}
            for market, quote in (fill.quotes if fill else {}).items()}


def _let_go(day: str, fetched: Mapping[str, Mapping[str, object]]) -> None:
    """Empty the fields that still hold exactly what an earlier fetch put there, so that the newer one, or the saved value,
    takes their place. Otherwise the old line would look like one that I typed now."""
    state, opened = st.session_state, dict(st.session_state.get(f"wizard_opened_{day}", {}))
    for market, held in state.get(f"wizard_filled_{day}", {}).items():
        here = {key: value for key, value in held.items() if key in state}
        if here and fetched.get(market) != held and all(state[key] == value for key, value in here.items()):
            for key, value in here.items():
                state[key] = opened[key] = "" if isinstance(value, str) else None
    state[f"wizard_opened_{day}"] = opened


def _refill(day: str, values: Mapping[str, object]) -> None:
    """Put newly fetched values into the open step where a field is empty and was opened empty. What I typed stays."""
    before = st.session_state.get(f"wizard_opened_{day}", {})
    for key, value in values.items():
        if value not in (None, "") and before.get(key, value) in (None, "") and st.session_state.get(key, value) in (None, ""):
            st.session_state[key] = value


def unsaved(day: str) -> bool:
    """Whether the open step of a date holds a value that differs from the saved one."""
    state = st.session_state
    return any(key in state and state[key] != value for key, value in state.get(f"wizard_opened_{day}", {}).items())


def discard(day: str) -> None:
    """Create the open step of a date again from the saved values."""
    st.session_state.pop(f"wizard_opened_{day}", None)
    st.session_state[f"wizard_version_{day}"] = st.session_state.get(f"wizard_version_{day}", 0) + 1


def open_team(day: str, step: int, side: str) -> None:
    """Show the game of a team, game by game, and move the page to the players of that team once."""
    if st.session_state.get(f"wizard_step_{day}", 0) != step:
        st.session_state[f"wizard_step_{day}"] = step
        discard(day)
    st.session_state[f"inputs_mode_{day}"] = "Game by game"
    st.session_state[f"wizard_team_{day}"] = side


def _place(day: str, side: str) -> str:
    return f"team_{day}_{side}"


def _move_to_team(day: str) -> None:
    """The fields of a game stand far below the boxes of the evening, so the page is moved there after the click."""
    with st.container():  # Always there, so that nothing below it changes its place.
        if side := st.session_state.pop(f"wizard_team_{day}", None):
            st.html(f"<script>(() => {{ const team = document.querySelector('.st-key-{_place(day, side)}'); if (team) "
                    "{ team.style.scrollMarginTop = '5rem'; team.scrollIntoView({block: 'start'}); } })();</script>",
                    unsafe_allow_javascript=True)


def _go(day: str, step: int) -> None:
    """Move to a step; the fields are created again from the saved values, so unsaved edits are dropped."""
    st.session_state[f"wizard_step_{day}"] = max(step, 0)
    discard(day)
    st.rerun()


def not_counted(rows: list[dict]) -> None:
    """Name the saved values of a date that no import will make count: stored late, or never stored."""
    for part, title in (("late", LATE_TEXT), ("missed", MISSED_TEXT)):
        if found := [f"- {row['game']}: {row[part]}" for row in rows if row[part]]:
            st.info("\n".join(found), title=title.rstrip(": "), icon=":material/history:")


def _summary(context: Context, games: list[dict], listed: Mapping) -> None:
    st.progress(1.0, text=f"Summary of {context.day}: {len(games)} games")
    rows, older = [], {}
    for fixture in games:
        identifier = fixture["fixture_id"]
        saved = saved_of(context.saved, fixture)
        q1 = identifier in context.fixtures.q1 or context.stored(fixture).q1
        saved = context.seen(saved, fixture)
        if identifier in context.fixtures.q1 and input_rows.ahead(fixture, context.now):
            older[f"{fixture.get('away_team_id')} @ {fixture.get('home_team_id')}"] = [
                text for side in SIDES for text in player_rows.outdated(listed.get((identifier, side), []), saved, side)]
        standing = input_rows.standing(saved, fixture, context.fixtures, context.stored(fixture), context.now)
        rows.append({
            "game": f"{fixture.get('away_team_id')} @ {fixture.get('home_team_id')}",
            "tipoff": (fixture.get("tipoff_pl") or "").replace("T", " ")[:16],
            "line": number(saved.get("line")),
            "flags": flags_text(saved.get("home_missing"), saved.get("away_missing")) if q1 else "",
            "players": "; ".join(filter(None, (player_rows.exceptions(app_inputs.side_players(saved, side))
                                               for side in SIDES))),
            "q1": " / ".join(show(saved.get(f"{name}_line")) for name in Q1_LINES) if q1 else "",
            "closing": ", ".join(f"{MARKET_LABELS[market_name]} {show(saved.get(name))}"
                                 for name, (market_name, _column) in CLOSING.items() if saved.get(name) is not None),
            "pending": ", ".join(standing.waiting), "late": ", ".join(standing.late),
            "missed": ", ".join(standing.missed),
        })
    ui.show(rows, {"game": "Game", "tipoff": "Tipoff (Poland)", "line": "Saved line", "flags": "Saved flags",
                   "players": "Saved exceptions", "q1": "Saved Q1 lines", "closing": "Saved closing lines", "pending": "Not imported yet"},
            formats={"line": ui.POINTS}, key=f"wizard_summary_{context.day}")
    player_rows.show_outdated(older, "Go back to the game and save it again to use the present list.")
    waiting = [row for row in rows if row["pending"]]
    if waiting:
        st.warning(f"{len(waiting)} of {len(games)} games have saved values the journal does not hold yet.",
                   title="Saved but not imported yet", icon=":material/pending:")
    elif not any(row["missed"] for row in rows):
        st.caption("The journal holds every saved value of this date.")
    not_counted(rows)
    with st.container(horizontal=True):
        if st.button("Back", key=f"wizard_summary_back_{context.day}", icon=":material/arrow_back:"):
            _go(context.day, len(games) - 1)
        if st.button("Start again", key=f"wizard_restart_{context.day}", icon=":material/first_page:"):
            _go(context.day, 0)
        start = st.button("Import now", key=f"wizard_import_{context.day}", type="primary",
                          icon=":material/upload:", disabled=not context.state.writable,
                          help="Runs Import Market Lines, then Import Q1 Inputs, for every saved date.")
    if start:
        problems = ui.start_job(context.current, [runs.Step("market"), runs.Step("q1")], "Import now")
        if problems:
            ui.errors_box("Import now did not start", problems)
        else:
            st.rerun()


def render(context: Context) -> None:
    """The steps of one date: one game at a time, then the summary."""
    games = games_of(context.fixtures, context.day)
    if not games:
        st.info("No game of this date is listed for input.")
        return
    step = min(st.session_state.get(f"wizard_step_{context.day}", 0), len(games))
    version = st.session_state.get(f"wizard_version_{context.day}", 0)
    listed = player_rows.listed(context.changes)
    if step == len(games):
        _summary(context, games, listed)
        return
    fixture = games[step]
    saved = saved_of(context.saved, fixture)
    key, mark = f"wizard_base_{context.day}", (version, fixture["fixture_id"])
    present = extra_inputs.entries_of(context.entries, fixture)
    held_mark, opened, entries = st.session_state.get(key, (None, {}, ()))
    if held_mark != mark:
        opened, entries = saved, present
    elif not unsaved(context.day) and (app_inputs.saved_values(opened) != app_inputs.saved_values(saved) or entries != present):
        discard(context.day)  # Nothing typed here: the fields follow what another tab saved.
        version, opened, entries = version + 1, saved, present
    st.session_state[key] = ((version, fixture["fixture_id"]), opened, entries)
    _step(context, version, step, games, _forecasts(), listed, opened, entries)
