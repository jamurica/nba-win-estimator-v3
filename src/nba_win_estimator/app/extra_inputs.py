"""What can be typed beside the lines on the Inputs page: real odds, the winner, the handicap and the market line.

Everything here is optional and folded away behind one switch, whose position is remembered. Both entry modes use this
module. Nothing typed here changes a forecast, a stored price or a grade; it is kept in ``market_store``.

Odds belong to a line. While the fields are open, what is in them is what is saved. While they are folded away, a
changed line drops the odds that were typed for the old one, and the page says so.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from nba_win_estimator import app_inputs, market_store, market_values, pregame
from nba_win_estimator.app import ui
from nba_win_estimator.app.input_rows import number, show
from nba_win_estimator.app.paths import AppPaths
from nba_win_estimator.closing_lines import window_error
from nba_win_estimator.current_data import utc_datetime
from nba_win_estimator.market_store import CLOSE, OTHER, OWN, Change, Entry, MarketError
from nba_win_estimator.market_values import FULL, HANDICAP, Q1, WINNER

OPEN = "extra_fields"  # The setting that remembers whether the fields are open.
TITLE = "Odds, winner, handicap and market line"
ROW_OF = {FULL: "line", "q1_total": "total_line", "q1_home": "home_line", "q1_away": "away_line"}
LABELS = {"line": "Total line", "total_line": "Q1 total", "home_line": "Q1 home", "away_line": "Q1 away"}
PAIRS = (FULL, *Q1, WINNER, HANDICAP)
MIDDLE = (FULL, HANDICAP)  # The markets with a market line.
BOTH_TEXT = "Both lines are current: I have just looked at my bookmaker's line and at the market line"
CHECKED_TEXT = "I have checked both lines for typing errors"
MARKET_HELP = ("The middle line of other bookmakers, as a comparison site shows it. It counts only when it was typed at most "
               "10 minutes from your own line, or when you confirm that both are current. A whole number stays whole here.")
HALF_HELP = "A whole number becomes .5 by itself. For a real whole line type the decimal, for example 221.0."


# --- Entries ---------------------------------------------------------------------------------------------------


def entries_of(entries: Iterable[Entry], game: Mapping) -> tuple[Entry, ...]:
    """What the fields of one game were filled from: its lines, odds, market lines and closing values."""
    prefix = market_store.game_key(game) + "|"
    return tuple(entry for entry in entries if entry.kind in (OWN, OTHER, CLOSE) and entry.key.startswith(prefix))


def opened(entries: Iterable[Entry], game: Mapping) -> dict[str, object]:
    """The value every field opens with, by its name."""
    entries = list(entries)
    values, fields = market_values.read_values(entries), {}
    for market in PAIRS:
        own = values.own.get(market_values.key(game, market))
        fields[f"{market}_first"], fields[f"{market}_second"] = (own.first, own.second) if own else (None, None)
        if market == HANDICAP:
            fields["handicap_line"] = market_values.shown_line(own.line if own else None)
    for market in MIDDLE:
        other = values.other.get(market_values.key(game, market))
        fields[f"market_{market}"], fields[f"books_{market}"] = (other.line, other.books) if other else (None, None)
    typed = market_store.latest(entries, CLOSE)
    for market, names in ((WINNER, ("first", "second")), (HANDICAP, ("line",))):
        entry = typed.get(f"{market_values.key(game, market)}|{market_values.MANUAL}")
        body = {} if entry is None or entry.body.get("withdrawn") else entry.body
        fields.update({f"close_{market}_{name}": body.get(name) for name in names})
    return {**fields, "both_now": False, "checked": False}


def filled(fill: pregame.Fill | None) -> dict[str, object]:
    """The fetched values by the name of their field: the lines of the row and the extra fields."""
    fields: dict[str, object] = {}
    for market, quote in (fill.quotes if fill else {}).items():
        if market == HANDICAP:
            fields["handicap_line"] = market_values.shown_line(quote.line)
        elif market != WINNER:
            fields[ROW_OF[market]] = quote.line
        fields[f"{market}_first"], fields[f"{market}_second"] = quote.first, quote.second
    return fields


def whole(fill: pregame.Fill | None, key: Callable[[str], str]) -> pregame.Fill | None:
    """A fetch without the markets in whose open fields something else is typed: a line and its two odds stay together."""
    def fits(market: str, quote: pregame.Quote) -> bool:
        state = st.session_state
        if any(state.get(key(f"{market}_{side}")) not in (None, value) for side, value in (("first", quote.first), ("second", quote.second))):
            return False
        return market == WINNER or not (typed := state.get(key(ROW_OF.get(market, "handicap_line")))) or _same(typed, quote.line)

    return fill and replace(fill, quotes={market: quote for market, quote in fill.quotes.items() if fits(market, quote)})


def without_old_odds(values: Mapping[str, object], came: Mapping[str, "Source"], key: Callable[[str], str]) -> dict[str, object]:
    """The start values of the extra fields, without fetched odds whose line was changed while the fields were folded away."""
    kept = dict(values)
    for market, source in came.items():
        name = key(ROW_OF.get(market, "handicap_line"))
        if market != WINNER and name in st.session_state and not _same(st.session_state[name], source.line):
            for side, odds in ((f"{market}_first", source.first), (f"{market}_second", source.second)):
                if kept.get(side) == odds:
                    kept[side] = None
    return kept


def _same(typed: object, line: float | None) -> bool:
    try:
        return market_values.typed_line(market_values.half_point(typed), "") == line
    except MarketError:
        return False


@dataclass(frozen=True, slots=True)
class Source:
    """The fetched line that stands in a field, filled now or saved before."""

    label: str  # For example "Fortuna, 20:41".
    line: float | None
    first: float | None
    second: float | None


def sources(entries: Iterable[Entry], game: Mapping, fill: pregame.Fill | None) -> dict[str, Source]:
    """Where the values of each market came from, for those that a fetch brought."""
    found = {}
    for own in market_values.read_values(entries).own.values():
        if own.source not in ("", market_values.MANUAL):
            found[own.market] = Source(f"{pregame.book_name(own.book)}, {pregame.poland(own.line_at)}", own.line, own.first, own.second)
    for market, quote in (fill.quotes if fill else {}).items():
        found[market] = Source(fill.offer.label, quote.line, quote.first, quote.second)
    return found


@dataclass(frozen=True, slots=True)
class Built:
    changes: tuple[Change, ...]
    told: tuple[str, ...]  # What the save did besides storing what was typed.


def build(entries: Sequence[Entry], game: Mapping, lines: Mapping[str, float | None], typed: Mapping | None, *,
          now: datetime, fill: pregame.Fill | None = None, hand: Mapping[str, str] | None = None, cleared: bool = False) -> Built:
    """What a save adds for one game. ``typed`` holds the fields, or None while they are folded away; ``lines`` my
    lines of the total and the Q1 markets. A closing value outside its window is an error, never dropped in silence.

    ``entries`` are those the fields were opened with, so a value that another tab saved since refuses the save.
    ``InputError`` lists everything that is wrong.

    ``fill`` is what a fetch put into the fields: a market that still holds exactly this is stored with its origin, any
    other one with ``hand``, the origin of a line I typed. Fetched odds belong to the fetched line: over another line they
    are dropped, unless the page has done that already (``cleared``) and what stands there was typed since.
    """
    changes, told, errors = [], [], []
    fetched = sources(entries, game, fill)

    def origin(market: str, line: float | None, first: float | None, second: float | None) -> Mapping[str, str] | None:
        quote = fill.quotes.get(market) if fill else None
        return pregame.origin(fill.offer) if quote and (quote.line, quote.first, quote.second) == (line, first, second) else hand

    def own_odds(market: str, line: float | None, first: float | None, second: float | None) -> tuple[float | None, float | None]:
        """The odds of a line, without those that were fetched for another one."""
        source = fetched.get(market)
        if cleared or source is None or source.line == line:
            return first, second
        old = tuple(value if value is not None and value == came else None for value, came in ((first, source.first), (second, source.second)))
        if old == (None, None):
            return first, second
        told.append(f"{market_values.NAMES[market]}: the odds {odds_text(*old)} were fetched for {show(source.line)} "
                    "and are no longer used")
        return None if old[0] else first, None if old[1] else second

    def add(make: Callable[[], Change | None]) -> None:
        try:
            if (change := make()) is not None:
                changes.append(change)
        except ValueError as error:
            errors.append(str(error))

    values = market_values.read_values(entries)
    for market in ROW_OF:
        own, line = values.own.get(market_values.key(game, market)), lines.get(market)
        first, second = (typed[f"{market}_first"], typed[f"{market}_second"]) if typed else (own.first, own.second) if own else (None, None)
        quote = fill.quotes.get(market) if fill else None
        if typed:
            first, second = own_odds(market, line, first, second)
        elif quote and quote.line == line:
            first, second = quote.first, quote.second  # The fields are folded away; the page names these odds beside the line.
        elif own is not None and own.line != line and (own.first or own.second):
            told.append(f"{market_values.NAMES[market]}: the odds {odds_text(own.first, own.second)} were for {show(own.line)} "
                        "and are no longer used")
            first = second = None
        # The time of the total line is always kept, for the comparison with a market line. A Q1 line only with odds.
        if market == FULL or own is not None or first is not None or second is not None:
            add(lambda market=market, line=line, first=first, second=second: market_values.own_change(
                entries, game, market, line, first, second, origin(market, line, first, second)))
    if typed is None:
        for market in (WINNER, HANDICAP):
            if fill and (quote := fill.quotes.get(market)):
                add(lambda market=market, quote=quote: market_values.own_change(entries, game, market, quote.line, quote.first, quote.second,
                                                                               pregame.origin(fill.offer)))
        return _built(changes, told, errors)
    add(lambda: market_values.own_change(entries, game, WINNER, None, typed["winner_first"], typed["winner_second"],
                                         origin(WINNER, None, typed["winner_first"], typed["winner_second"])))
    handicap = None
    try:
        handicap = market_values.typed_line(market_values.half_point(typed["handicap_line"]), "Handicap")
        first, second = own_odds(HANDICAP, handicap, typed["handicap_first"], typed["handicap_second"])
        add(lambda: market_values.own_change(entries, game, HANDICAP, handicap, first, second, origin(HANDICAP, handicap, first, second)))
    except MarketError as error:
        errors.append(str(error))
    looked = now if typed["both_now"] else None  # The tick about typing errors says nothing about the time.
    for market, mine in ((FULL, lines.get(FULL)), (HANDICAP, handicap)):
        line, books = typed[f"market_{market}"], typed[f"books_{market}"]
        if line is None and books is not None:
            errors.append(f"{market_values.NAMES[market]}: enter the market line beside the number of bookmakers")
            continue
        checked = bool(typed["checked"]) and _far(market, mine, line)
        add(lambda market=market, mine=mine, line=line, books=books, checked=checked: market_values.other_change(
            entries, game, market, line, books, mine, looked, checked=checked, now=looked if mine is not None else None))
    add(lambda: market_values.closing_change(entries, game, WINNER, first=typed["close_winner_first"],
                                             second=typed["close_winner_second"], now=now))
    add(lambda: market_values.closing_change(entries, game, HANDICAP, line=typed["close_handicap_line"], now=now))
    return _built(changes, told, errors)


def _built(changes: list[Change], told: list[str], errors: list[str]) -> Built:
    if errors:
        raise app_inputs.InputError(errors)
    return Built(tuple(changes), tuple(told))


def _far(market: str, mine: float | None, line: float | None) -> bool:
    """Whether the two lines are so far apart that one may be mistyped."""
    return mine is not None and line is not None and abs(mine - line) >= market_values.CHECK_GAP - market_values.SMALL


def odds_text(first: float | None, second: float | None) -> str:
    return " / ".join("–" if value is None else f"{value:.2f}" for value in (first, second))


def store(current: AppPaths, built: Iterable[Built], now: datetime) -> str:
    """Save what was built, after the lines were saved. Returns why it could not be saved, or an empty text."""
    changes = [change for one in built for change in one.changes]
    try:
        market_store.save(market_store.store_path(current.data_dir), changes, now=now)
    except (MarketError, OSError) as error:
        return f"The lines were saved, but not the odds and the market lines. {error}"
    return ""


def closing_ready(game: Mapping, now: datetime) -> bool:
    try:
        return window_error(utc_datetime(str(game.get("tipoff_utc") or "")), now) is None
    except ValueError:
        return False


# --- Fields ----------------------------------------------------------------------------------------------------


def _halve(key: str, source: Source | None = None, odds: Sequence[str] = ()) -> None:
    """Give a whole number its half, and take fetched odds away with the line they belong to."""
    st.session_state[key] = market_values.half_point(st.session_state.get(key))
    if source is None:
        return
    try:
        same = market_values.typed_line(st.session_state[key], "") == source.line
    except MarketError:
        return
    if not same:
        for name, came in zip(odds, (source.first, source.second), strict=False):
            if st.session_state.get(name) == came:
                st.session_state[name] = None


def own_line(label: str, value: object, key: str, *, enabled: bool, placeholder: str = "Blank keeps the stored value",
             source: Source | None = None, odds: Sequence[str] = ()) -> str:
    """A line of my own bookmaker as text: a whole number gets .5 as soon as the field is left, and what will be saved
    stands below."""
    st.session_state.setdefault(key, market_values.shown_line(number(value)))
    with st.container(gap="xsmall"):
        typed = st.text_input(label, key=key, disabled=not enabled, placeholder=placeholder, on_change=_halve, args=(key, source, odds),
                              help=HALF_HELP)
        try:
            line = market_values.typed_line(market_values.half_point(typed), label)
        except MarketError:
            st.caption(":orange[Not a number]")
        else:
            st.caption("Nothing to save" if line is None else f"Will be saved: **{line:.1f}**")
            if source is not None and line is not None and line == source.line:
                st.caption(f":material/cloud_download: {source.label} · {odds_text(source.first, source.second)}")
    return market_values.half_point(typed)


def switch(current: AppPaths, entries: Sequence[Entry], state: ui.InputState, scope: str, now: datetime) -> bool:
    """The switch that opens the extra fields. Its position is remembered for every game and the next visit."""
    kept = bool(st.session_state.get(OPEN, market_store.setting(entries, OPEN, False)))
    key = f"{OPEN}_{scope}"
    st.session_state[key] = kept

    def remember() -> None:
        st.session_state[OPEN] = st.session_state[key]
        if state.writable:
            try:
                market_store.save(market_store.store_path(current.data_dir),
                                  [market_store.setting_change(entries, OPEN, st.session_state[key])], now=now)
            except (MarketError, OSError):
                pass  # Only the position of a switch: it still holds for this session.

    return st.toggle(TITLE, key=key, on_change=remember,
                     help="Optional. Real odds for your lines, the odds of the winner, your bookmaker's handicap and the middle line "
                          "of other bookmakers. Nothing here changes a forecast or a grade.")


def _odds(label: str, name: str, key: Callable[[str], str], values: Mapping, enabled: bool, usual: float | None) -> float | None:
    st.session_state.setdefault(key(name), values[name])  # A fetch may fill it, or a new line empty it.
    return st.number_input(label, value=None, min_value=1.01, step=0.01, format="%.2f", key=key(name), disabled=not enabled,
                           placeholder=f"{usual:.2f} (default)" if usual else "Optional")


def fields(game: Mapping, values: Mapping, lines: Mapping[str, float | None], *, key: Callable[[str], str],
           odds: Mapping[str, float | None], enabled: bool, q1: bool, closing: bool, fetched: Mapping[str, Source] | None = None) -> dict:
    """The extra fields of one game in the step by step mode. ``values`` are the ones they open with."""
    home, away = game.get("home_team_id"), game.get("away_team_id")
    typed, fetched = dict(values), fetched or {}
    with st.container(border=True):
        st.markdown("**Odds at your bookmaker** · empty means the default odds")
        for market in (FULL, *(Q1 if q1 else ())):
            line = lines.get(market)
            left, over, under = st.columns([1.2, 1, 1], vertical_alignment="center")
            left.markdown(f"{market_values.NAMES[market]} {show(line)}")
            with over:
                typed[f"{market}_first"] = _odds("Over", f"{market}_first", key, values, enabled, odds["full" if market == FULL else "q1"])
            with under:
                typed[f"{market}_second"] = _odds("Under", f"{market}_second", key, values, enabled, odds["full" if market == FULL else "q1"])
        st.markdown("**The winner** · overtime included")
        columns = st.columns([1.2, 1, 1])
        for column, name, team in zip(columns[1:], ("winner_first", "winner_second"), (home, away), strict=True):
            with column:
                typed[name] = _odds(f"{team} wins", name, key, values, enabled, None)
        st.markdown(f"**Handicap of {home}** · −4.5 means that {home} gives 4.5 points")
        columns = st.columns([1.2, 1, 1])
        with columns[0]:
            typed["handicap_line"] = _handicap(key, values, home, enabled, fetched.get(HANDICAP))
        for column, name, team in zip(columns[1:], ("handicap_first", "handicap_second"), (home, away), strict=True):
            with column:
                typed[name] = _odds(f"{team} with the handicap", name, key, values, enabled, odds["full"])
        if shown := [f"{market_values.NAMES[market].lower()} from {source.label}" for market in (WINNER, HANDICAP) if (source := fetched.get(market))
                     and (typed[f"{market}_first"], typed[f"{market}_second"]) == (source.first, source.second)]:
            st.caption(f":material/cloud_download: {' · '.join(shown).capitalize()}")
        st.markdown("**Market line** · the middle line of other bookmakers", help=MARKET_HELP)
        columns = st.columns(4)
        for place, (market, label) in enumerate(((FULL, "Total, market line"), (HANDICAP, f"Handicap of {home}, market line"))):
            typed[f"market_{market}"] = columns[2 * place].number_input(
                label, value=values[f"market_{market}"], step=0.5, format="%.1f", key=key(f"market_{market}"), disabled=not enabled,
                placeholder="Optional")
            typed[f"books_{market}"] = columns[2 * place + 1].number_input(
                "Bookmakers", value=values[f"books_{market}"], min_value=1, step=1, key=key(f"books_{market}"), disabled=not enabled,
                placeholder="Optional")
        typed.update(_looked(typed, lines, key, enabled))
        if closing:
            st.markdown("**Closing odds and closing handicap** · the last ones before tipoff")
            columns = st.columns(3)
            for column, name, label in zip(columns, ("close_winner_first", "close_winner_second", "close_handicap_line"),
                                           (f"Closing odds {home}", f"Closing odds {away}", f"Closing handicap of {home}"), strict=True):
                line = name.endswith("line")
                typed[name] = column.number_input(label, value=values[name], min_value=None if line else 1.01, step=0.5 if line else 0.01,
                                                  format="%.1f" if line else "%.2f", key=key(name), disabled=not enabled,
                                                  placeholder="Optional")
        _questions(typed, q1=q1)
    return typed


def _handicap(key: Callable[[str], str], values: Mapping, home: object, enabled: bool, source: Source | None) -> str:
    name = key("handicap_line")
    st.session_state.setdefault(name, values["handicap_line"])
    line = st.text_input(f"Handicap of {home}", key=name, disabled=not enabled, placeholder="Optional", on_change=_halve,
                         args=(name, source, (key("handicap_first"), key("handicap_second"))),
                         help=HALF_HELP)
    return market_values.half_point(line)


def _own_handicap(typed: Mapping) -> float | None:
    try:
        return market_values.typed_line(market_values.half_point(typed["handicap_line"]), "Handicap")
    except MarketError:
        return None


def _looked(typed: Mapping, lines: Mapping[str, float | None], key: Callable[[str], str], enabled: bool) -> dict:
    pairs = {FULL: (lines.get(FULL), typed[f"market_{FULL}"]), HANDICAP: (_own_handicap(typed), typed[f"market_{HANDICAP}"])}
    if not any(mine is not None and line is not None for mine, line in pairs.values()):
        return {"both_now": False, "checked": False}
    found = {"both_now": st.checkbox(BOTH_TEXT, key=key("both_now"), disabled=not enabled,
                                     help="Not needed when you type both now. Tick it when one of them was saved earlier and still "
                                          "stands: then both get the time of this save."), "checked": False}
    if far := [f"{market_values.NAMES[market].lower()} {show(mine)} and {show(line)}" for market, (mine, line) in pairs.items()
               if _far(market, mine, line)]:
        st.warning(f"{' · '.join(far)} are 3 points apart or more. Such a gap is often a typing error, or a line that has moved. "
                   "Look at both again.", icon=":material/rule:")
        found["checked"] = st.checkbox(CHECKED_TEXT, key=key("checked"), disabled=not enabled)
    return found


def _questions(typed: Mapping, *, q1: bool) -> None:
    """Pairs of odds that look mistyped."""
    for market in PAIRS:
        if market in Q1 and not q1:
            continue
        if text := market_values.odds_question(typed[f"{market}_first"], typed[f"{market}_second"]):
            st.warning(f"{market_values.NAMES[market]}: {text}", icon=":material/rule:")


# --- The same fields as a table --------------------------------------------------------------------------------

COLUMNS = {
    **{f"{market}_{part}": f"{market_values.NAMES[market]} {side}" for market in (FULL, *Q1)
       for part, side in (("first", "over"), ("second", "under"))},
    "winner_first": "Home wins", "winner_second": "Away wins", "handicap_line": "Home handicap",
    "handicap_first": "Handicap odds home", "handicap_second": "Handicap odds away",
    "market_full": "Market total", "books_full": "Bookmakers, total", "market_handicap": "Market handicap",
    "books_handicap": "Bookmakers, handicap", "both_now": "Both current", "checked": "Both checked",
    "close_winner_first": "Closing odds home", "close_winner_second": "Closing odds away",
    "close_handicap_line": "Closing handicap",
}
_TICKS = ("both_now", "checked")


def table(games: Sequence[Mapping], entries: Sequence[Entry], *, key: str, enabled: bool,
          fills: Mapping[str, pregame.Fill] | None = None) -> tuple[dict[str, dict], set[str]]:
    """The extra fields of a whole date as one table: what stands in every row, by fixture, and the rows that differ from
    what is saved. ``fills`` puts fetched values into empty cells."""
    rows = [{**opened(entries_of(entries, game), game)} for game in games]
    start = [{**row, **{name: value for name, value in filled((fills or {}).get(game["fixture_id"])).items() if name in row}}
             for game, row in zip(games, rows, strict=True)]
    frame = pd.DataFrame([{COLUMNS[name]: value for name, value in row.items()} for row in start], columns=list(COLUMNS.values()),
                         index=[game["fixture_id"] for game in games])
    for name, label in COLUMNS.items():
        if name not in (*_TICKS, "handicap_line"):
            frame[label] = pd.to_numeric(frame[label], errors="coerce")
    frame["Home handicap"] = frame["Home handicap"].astype(object)
    frame.insert(0, "Game", [f"{game['away_team_id']} @ {game['home_team_id']}" for game in games])
    config: dict[str, object] = {"Game": st.column_config.TextColumn(pinned=True)}
    for name, label in COLUMNS.items():
        if name in _TICKS:
            config[label] = st.column_config.CheckboxColumn(help={"both_now": BOTH_TEXT, "checked": CHECKED_TEXT}[name])
        elif name == "handicap_line":
            config[label] = st.column_config.TextColumn(help=HALF_HELP)
        elif name.startswith("books_"):
            config[label] = st.column_config.NumberColumn(min_value=1, step=1, format="%d")
        elif name in ("market_full", "market_handicap", "close_handicap_line"):
            config[label] = st.column_config.NumberColumn(step=0.5, format="%.1f", help=MARKET_HELP if name.startswith("market") else None)
        else:
            config[label] = st.column_config.NumberColumn(min_value=1.01, step=0.01, format="%.2f")
    edited = st.data_editor(frame, key=key, hide_index=True, num_rows="fixed", width="stretch", column_config=config,
                            disabled=["Game"] if enabled else True, alt="Odds, winner, handicap and market line of each game")
    found, touched = {}, set()
    for game, before, (_, row) in zip(games, rows, edited.iterrows(), strict=True):
        typed = {}
        for name, label in COLUMNS.items():
            value = row[label]
            typed[name] = bool(value) if name in _TICKS else market_values.half_point(None if pd.isna(value) else value) \
                if name == "handicap_line" else number(value)
        found[game["fixture_id"]] = typed
        if typed != before:
            touched.add(game["fixture_id"])
        for market in PAIRS:
            if text := market_values.odds_question(typed[f"{market}_first"], typed[f"{market}_second"]):
                st.warning(f"{game['away_team_id']} @ {game['home_team_id']}, {market_values.NAMES[market]}: {text}",
                           icon=":material/rule:")
    return found, touched


def path_of(current: AppPaths) -> Path:
    return market_store.store_path(current.data_dir)
