"""The box "Tonight's lines" on Inputs: one button that asks the bookmakers, and what may be done with the answer.

A fetch fills empty fields and saves nothing. Saving is one click for every game, or game by game as before. A saved line
stays until I take the new one for that game: refreshed until tipoff, my line would become the closing line and its value
about zero for a false reason. No player status, tick or flag is touched here, and nothing is imported.
"""

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from nba_win_estimator import (
    app_inputs,
    market_store,
    market_values,
    odds_source,
    odds_step,
    pregame,
    run_state,
)
from nba_win_estimator.app import extra_inputs, notes, ui
from nba_win_estimator.app.input_rows import number
from nba_win_estimator.app.paths import AppPaths
from nba_win_estimator.current_data import utc_datetime
from nba_win_estimator.market_store import Entry, MarketError
from nba_win_estimator.market_values import (
    FULL,
    HANDICAP,
    MARKETS,
    NAMES,
    WINNER,
    shown_line,
)

KEEP_TEXT = ("A saved line never moves by itself. The evaluation compares the last line you saved before tipoff with the closing line: "
             "if you took every new line until the start, yours would become the closing line and its value would be about zero for a "
             "false reason. Take a new one only when you would bet at it now.")
LOCK = Path("app") / "evening.lock"
BUSY = "Another window is fetching or saving lines right now. Nothing was done here; look again in a moment"
FIELDS = {FULL: "line", "q1_total": "total_line", "q1_home": "home_line", "q1_away": "away_line"}


@dataclass(frozen=True, slots=True)
class Lines:
    """One date with what was fetched for it."""

    day: str
    games: Sequence[Mapping]  # Those still ahead.
    offers: Sequence[pregame.Offer] = ()
    fills: Mapping[str, pregame.Fill] = field(default_factory=dict)  # By fixture, while a fetch of this visit waits for my save.
    moved: Mapping[str, pregame.Fill] = field(default_factory=dict)  # The same games with what differs from my saved lines.


def _key(day: str) -> str:
    return f"fetched_{day}"


def forget(day: str, fixture_id: str | None = None) -> None:
    """A saved game is filled no more, also not a field that I emptied. Without a game: nothing of this date is."""
    held = st.session_state.get(_key(day))
    if held and fixture_id:
        held["done"].add(fixture_id)
    elif held:
        st.session_state.pop(_key(day))


def _own_lines(fixture: Mapping, saved: Mapping, stored: Mapping[str, float | None], values: market_values.Values) -> dict[str, float | None]:
    """My line of every market: the saved one, else the one the journal holds, which an empty field keeps."""
    lines = {market: number(saved.get(name)) if number(saved.get(name)) is not None else stored.get(market) for market, name in FIELDS.items()}
    own = values.own.get(market_values.key(fixture, HANDICAP))
    return {**lines, HANDICAP: own.line if own else None, WINNER: None}


@contextmanager
def alone(data_dir: Path) -> Iterator[None]:
    """One window at a time asks the bookmakers; ``run_state.LockHeld`` at once when another one does."""
    with run_state.exclusive_lock(Path(data_dir) / LOCK, wait=0):
        yield


def _ask(current: AppPaths, games: Sequence[Mapping], day: str) -> pregame.Fetched:
    try:
        with alone(current.data_dir):
            return pregame.fetch(current.data_dir, games, day, client=CLIENT, clock=ui.now)
    except run_state.LockHeld:
        return pregame.Fetched(problem=BUSY)
    except OSError as error:
        return pregame.Fetched(problem=str(error).rstrip("."))


def fill_for(offer: pregame.Offer, game: Mapping, saved: Mapping, stored: Mapping[str, float | None], entries: Sequence[Entry],
             markets: Iterable[str]) -> pregame.Fill:
    """What these lines bring into the empty fields of one game, and where they differ from mine."""
    values = market_values.read_values(extra_inputs.entries_of(entries, game))
    return pregame.fill_of(offer, game, _own_lines(game, saved, stored, values), values, tuple(markets))


def read(current: AppPaths, day: str, games: Iterable[Mapping], saved: Callable[[Mapping], Mapping],
         stored: Callable[[Mapping], Mapping[str, float | None]], open_markets: Callable[[Mapping], Iterable[str]],
         entries: Sequence[Entry], now: datetime) -> Lines:
    """What the last fetch of my bookmaker means for every game of a date that has not begun."""
    ahead = []
    for game in games:
        try:
            if utc_datetime(str(game.get("tipoff_utc") or "")) > now:
                ahead.append(game)
        except ValueError:
            continue
    offers = ui.offers(current, day)
    mine = pregame.newest(offers, pregame.chosen(entries).book)
    held = st.session_state.get(_key(day))
    # What fills the fields is the fetch of this visit: another tab may have made a newer one since.
    visit = next((one for one in offers if held and mine and one.bookmaker == mine.bookmaker and one.at == held["at"]), None)
    fills, moved = {}, {}
    if mine is not None:
        for game in ahead:
            values = market_values.read_values(extra_inputs.entries_of(entries, game))
            own, markets = _own_lines(game, saved(game), stored(game), values), tuple(open_markets(game))
            fill = pregame.fill_of(mine, game, own, values, markets)
            if visit is not None and game["fixture_id"] not in held["done"]:
                first = fill if visit is mine else pregame.fill_of(visit, game, own, values, markets)
                if first.quotes:
                    fills[game["fixture_id"]] = first
            if fill.moved:
                moved[game["fixture_id"]] = fill
    return Lines(day, ahead, offers, fills, moved)


def name_of(game: Mapping) -> str:
    return f"{game['away_team_id']} @ {game['home_team_id']}"


def quote_text(market: str, quote: pregame.Quote | None) -> str:
    if quote is None:
        return "–"
    odds = f"{quote.first:.2f} / {quote.second:.2f}"
    return odds if quote.line is None else f"{quote.line:.1f} · {odds}"


def age_text(at: datetime, now: datetime) -> str:
    minutes = max(0, int((now - at).total_seconds() // 60))
    return "just now" if not minutes else f"{minutes} min ago" if minutes < 90 else f"{minutes // 60} h ago"


# --- The box ---------------------------------------------------------------------------------------------------


def box(current: AppPaths, state: ui.InputState, lines: Lines, entries: Sequence[Entry], fixtures: app_inputs.Fixtures,
        saved: Callable[[Mapping], Mapping], unsaved: bool, redraw: Callable[[], None], now: datetime) -> None:
    """Draw the box. ``unsaved``: something typed on this date is not saved yet. ``redraw`` opens its fields anew."""
    if not lines.games:
        return
    chosen, day = pregame.chosen(entries), lines.day
    # The answer is put into this plain dictionary in the same moment. A click or a key pressed while the page was asking
    # stops the script at its next Streamlit call, and the requests would be spent for nothing.
    result = st.session_state.setdefault(f"fetch_result_{day}", {})
    if "done" in result:
        _arrived(day, result, chosen, unsaved, redraw)
    with st.container(border=True):
        left, right = st.columns([2, 3], vertical_alignment="center")
        tonight = day == min(day, _today(now))
        with left:
            clicked = st.button("Fetch tonight's lines" if tonight else "Fetch the lines of this date", key=f"fetch_{day}",
                                icon=":material/cloud_download:", disabled=not state.writable or current.demo, width="stretch",
                                help=notes.DEMO_INPUTS_TEXT if current.demo else "Asks once for each bookmaker below. It fills empty fields; "
                                     "nothing is saved until you save it.")
        with right:
            asked = [f"**{pregame.book_name(slug)}**{' (your lines)' if slug == chosen.book else ' (further)' if slug == chosen.further else ''}"
                     for slug in chosen.slugs]
            left_now = pregame.known_left(entries, now)
            count = "" if left_now is None else (f" {left_now} requests are left this month, enough for about "
                                                 f"{pregame.evenings(left_now, len(chosen.slugs), now)} more evenings with one fetch.")
            st.caption(f"{', '.join(asked)}.{'' if chosen.book else ' You type your lines by hand (Settings).'}{count}")
        if clicked:
            with st.spinner("Asking the bookmakers"):
                result["done"] = _ask(current, lines.games, day)
            st.rerun()
        _said(st.session_state.get(f"fetch_said_{day}"))
        _waiting(current, state, lines, entries, fixtures, saved, unsaved, redraw, now)
        _moved(current, state, lines, entries, fixtures, saved, unsaved, redraw, now)
        _checks(current, state, lines, entries, now)
        _table(lines, chosen, now)


def _arrived(day: str, result: dict, chosen: pregame.Chosen, unsaved: bool, redraw: Callable[[], None]) -> None:
    """Let an answer fill the fields. Interrupted, it is done again: every step may be repeated."""
    done = result["done"]
    st.session_state[f"fetch_said_{day}"] = done
    mine = next((one for one in done.answers if one.bookmaker == chosen.book and not one.problem), None)
    if mine is not None:
        st.session_state[_key(day)] = {"at": mine.at, "done": set()}
        st.session_state[extra_inputs.OPEN] = True  # The odds are part of what was fetched.
        if not unsaved:
            redraw()
    result.pop("done", None)
    st.rerun()


CLIENT: Callable[[], odds_source.Client] | None = None  # The tests put a made-up source here.


def _today(now: datetime) -> str:
    return now.astimezone(odds_step.LEAGUE_ZONE).date().isoformat()


def _said(done: pregame.Fetched | None) -> None:
    if done is None:
        return
    if problem := done.problem or "; ".join(f"{pregame.book_name(one.bookmaker)}: {one.problem}" for one in done.answers if one.problem):
        st.warning(f"The lines were not all fetched: {problem}. Typing, saving and importing work as always.", icon=":material/cloud_off:")
    if done.text:
        st.caption(f"{done.text}.")
    if done.left_out:
        st.caption(f":material/help: Left out: {'; '.join(done.left_out)}. Type these by hand.")


def _waiting(current: AppPaths, state: ui.InputState, lines: Lines, entries: Sequence[Entry], fixtures: app_inputs.Fixtures,
             saved: Callable[[Mapping], Mapping], unsaved: bool, redraw: Callable[[], None], now: datetime) -> None:
    """What was filled and waits for my save."""
    if not lines.fills:
        return
    games = [game for game in lines.games if game["fixture_id"] in lines.fills]
    offer = lines.fills[games[0]["fixture_id"]].offer
    count = f"{len(games)} {'game' if len(games) == 1 else 'games'}"
    st.info(f"The empty fields of {count} were filled from **{offer.label}** ({age_text(offer.at, now)}). Nothing is saved yet.",
            icon=":material/edit_note:")
    if unsaved:
        st.caption("You typed something that is not saved yet. Save it first, so that it stays as you typed it; then save the lines for "
                   "all games.")
    if st.button("Save these lines for all games", key=f"fetch_save_{lines.day}", icon=":material/save:", disabled=not state.writable or unsaved,
                 help="It saves lines, odds, handicaps and winners. Player statuses, Absences checked and flags stay as they are, and "
                      "Import now stays your own click."):
        _store(current, lines.day, games, lines.fills, entries, fixtures, saved, redraw, now)


@dataclass(frozen=True, slots=True)
class Written:
    """Lines that were saved, by game, and why their odds were not."""

    texts: tuple[tuple[str, Mapping[str, pregame.Quote]], ...]
    problem: str = ""

    def notice(self, day: str, *, taken: bool = False) -> str:
        """What was really stored: without the market file only the lines of the total and of Q1."""
        def says(quotes: Mapping[str, pregame.Quote]) -> str:
            return ", ".join(f"{NAMES[market].lower()} {shown_line(quote.line) if self.problem else quote_text(market, quote)}"
                             for market, quote in quotes.items() if not self.problem or market in FIELDS) or "nothing"

        return (f"Saved the {'new ' if taken else ''}lines of {len(self.texts)} {'game' if len(self.texts) == 1 else 'games'} of {day}"
                f"{', without their odds' if self.problem else ''}:\n" + "\n".join(f"- **{name}**: {says(quotes)}" for name, quotes in self.texts))


def write(current: AppPaths, day: str, games: Sequence[Mapping], fills: Mapping[str, pregame.Fill], entries: Sequence[Entry],
          fixtures: app_inputs.Fixtures, saved: Callable[[Mapping], Mapping], now: datetime) -> Written:
    """Save the fetched lines of these games in one step. Everything else of a row stays. No Streamlit call."""
    hand, rows, built, texts = pregame.typed_origin(entries), [], [], []
    for game in games:
        fill, before = fills[game["fixture_id"]], saved(game)
        row = {name: before.get(name) for name in app_inputs.GAME_FIELDS} | {name: game.get(name) for name in app_inputs.IDENTITY}
        row |= {name: value for name, value in extra_inputs.filled(fill).items() if name in FIELDS.values()}
        rows.append(row)
        held = extra_inputs.entries_of(entries, game)
        built.append(extra_inputs.build(held, game, {market: number(row.get(name)) for market, name in FIELDS.items()}, None, now=now,
                                        fill=fill, hand=hand))
        texts.append((name_of(game), fill.quotes))
    app_inputs.save_games(current.data_dir, day, rows, fixtures=fixtures, opened={row["fixture_id"]: saved(row) for row in rows}, now=now,
                          lines_only=True)
    return Written(tuple(texts), extra_inputs.store(current, built, now))


def _store(current: AppPaths, day: str, games: Sequence[Mapping], fills: Mapping[str, pregame.Fill], entries: Sequence[Entry],
           fixtures: app_inputs.Fixtures, saved: Callable[[Mapping], Mapping], redraw: Callable[[], None], now: datetime,
           *, taken: bool = False) -> None:
    """Save the fetched lines of these games and say what was saved."""
    try:
        written = write(current, day, games, fills, entries, fixtures, saved, now)
    except app_inputs.ChangedError:
        st.session_state["inputs_problem"] = "Another tab saved one of these games in the meantime. Nothing was saved; look again."
        st.rerun()
    except app_inputs.InputError as error:
        ui.errors_box("Nothing was saved", error.errors)
        return
    st.session_state["inputs_problem"] = written.problem
    st.session_state["inputs_notice"] = f"{written.notice(day, taken=taken)}\n\nImport now records them in the journal."
    redraw()
    st.rerun()


def _moved(current: AppPaths, state: ui.InputState, lines: Lines, entries: Sequence[Entry], fixtures: app_inputs.Fixtures,
           saved: Callable[[Mapping], Mapping], unsaved: bool, redraw: Callable[[], None], now: datetime) -> None:
    """My saved lines beside other ones that my bookmaker shows now."""
    if not lines.moved:
        return
    st.markdown(f"**Your saved lines and the lines of {next(iter(lines.moved.values())).offer.label}**")
    for game in lines.games:
        fill = lines.moved.get(game["fixture_id"])
        if fill is None:
            continue
        own = market_values.read_values(extra_inputs.entries_of(entries, game)).own
        parts = []
        for market, (line, quote) in fill.moved.items():
            mine = own.get(market_values.key(game, market))
            typed = mine is None or mine.book != fill.offer.bookmaker
            parts.append(f"{NAMES[market]} {'you saved' if typed else 'was'} {shown_line(line)}, {fill.offer.name + ' has' if typed else 'now'} "
                         f"**{shown_line(quote.line)}** ({quote.first:.2f} / {quote.second:.2f})")
        left, right = st.columns([4, 1], vertical_alignment="center")
        left.markdown(f"{name_of(game)}: {'; '.join(parts)}")
        if right.button("Use the new line", key=f"fetch_use_{lines.day}_{game['fixture_id']}", disabled=not state.writable or unsaved, width="stretch"):
            _store(current, lines.day, [game], {game["fixture_id"]: pregame.Fill(fill.offer, {market: quote for market, (_, quote) in fill.moved.items()})},
                   entries, fixtures, saved, redraw, now, taken=True)
    st.caption(f"{KEEP_TEXT} The new line counts in the journal after Import now.")


def _checks(current: AppPaths, state: ui.InputState, lines: Lines, entries: Sequence[Entry], now: datetime) -> None:
    """Gaps to Pinnacle so large that one of the two lines may be wrong."""
    for game in lines.games:
        held = extra_inputs.entries_of(entries, game)
        checks = [entry for entry in entries if entry.kind == market_store.CHECKED]
        values = pregame.with_reference(market_values.read_values(held), lines.offers, game, checks)
        for market in (FULL, HANDICAP):
            name = market_values.key(game, market)
            gap = market_values.gap_of(values.own.get(name), values.other.get(name))
            if gap is None or not gap.source or not gap.together or not gap.unchecked:
                continue
            left, right = st.columns([4, 1], vertical_alignment="center")
            left.markdown(f":material/rule: {name_of(game)}, {NAMES[market].lower()}: yours {shown_line(gap.mine)}, {odds_source.REFERENCE_NAME} "
                          f"{shown_line(gap.line)}. A gap of 3 points or more is often an error. Look at both before it counts.")
            if right.button("I checked both", key=f"fetch_checked_{name}", disabled=not state.writable, width="stretch"):
                try:
                    market_store.save(market_store.store_path(current.data_dir), [pregame.check_change(entries, game, market, gap.mine, gap.line)],
                                      now=now)
                except (MarketError, OSError) as error:
                    ui.errors_box("The check was not saved", [str(error)])
                    return
                st.rerun()


def _table(lines: Lines, chosen: pregame.Chosen, now: datetime) -> None:
    """The main lines of every asked bookmaker side by side."""
    shown = [offer for slug in chosen.slugs if (offer := pregame.newest(lines.offers, slug))]
    if not shown:
        return
    rows = []
    for game in lines.games:
        key = market_store.game_key(game)
        for market in MARKETS:
            quotes = [offer.main(key, market) for offer in shown]
            if any(quotes):
                rows.append({"Game": name_of(game) if not rows or rows[-1]["_game"] != key else "", "_game": key, "Market": NAMES[market],
                             **{offer.label: quote_text(market, quote) for offer, quote in zip(shown, quotes, strict=True)}})
    if not rows:
        return
    with st.expander(f"What the bookmakers showed ({', '.join(f'{offer.label}, {age_text(offer.at, now)}' for offer in shown)})"):
        st.table(pd.DataFrame([{name: value for name, value in row.items() if name != "_game"} for row in rows]), hide_index=True,
                 border="horizontal", alt="The main line and both odds of every market at each bookmaker")
        st.caption("Over / under, or home / away. The time is when the page asked. The odds change until you place a bet, so look at your "
                   "bookmaker right before it.")

