"""One button after the statuses: fetch the lines, save them, start Import now.

The three steps are the ones with buttons of their own, in the same order, with the same functions, checks and cost. The
chain stops at the first step that fails and says which; what was done before stays done. It fills empty fields only. A
typed value and a saved line stay, and no status, tick or flag is touched.

``run`` never calls Streamlit. A second click stops a page at its next Streamlit call, so between the first request and the
start of the import there is none. A lock file keeps a second window out.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime

import streamlit as st

from nba_win_estimator import (
    app_inputs,
    market_store,
    pregame,
    pregame_store,
    run_state,
)
from nba_win_estimator.app import fetch_box, input_wizard, notes, runs, ui
from nba_win_estimator.app.paths import AppPaths
from nba_win_estimator.current_data import utc_datetime

TITLE = "Fetch lines, save and import"
FETCH, SAVE, IMPORT = "Fetch", "Save", "Import"


@dataclass(slots=True)
class Done:
    """What the button did."""

    steps: list[tuple[str, str]] = field(default_factory=list)  # Each finished step with its sentence.
    failed: str = ""  # The step that stopped it.
    why: str = ""
    fetched: pregame.Fetched | None = None
    saved: tuple[str, ...] = ()  # Fixtures whose lines were saved.
    started: bool = False


def plan(chosen: pregame.Chosen, left: int | None) -> str:
    """What the button will do, in one line, before it is pressed."""
    names = [pregame.book_name(slug) for slug in chosen.slugs]
    asked = ", ".join(names[:-1]) + f" and {names[-1]}" if len(names) > 1 else "".join(names)
    count = "how many are left is not known yet" if left is None else f"{left} are left this month"
    return (f"It asks {asked} (at most {len(names) + 1} requests, {count}), fills only what is empty, saves, and starts Import now for "
            "every saved date. What you typed stays.")


def run(current: AppPaths, day: str, games: Sequence[Mapping], stored: Mapping[str, Mapping[str, float | None]],
        markets: Mapping[str, Sequence[str]], *, client: Callable | None, clock: Callable[[], datetime],
        start: Callable[..., object] = runs.start_run) -> Done:
    """``stored``: my lines that the journal holds, and ``markets``: those that can still be typed, both by fixture."""
    done = Done()
    try:
        with fetch_box.alone(current.data_dir):
            _run(done, current, day, games, stored, markets, client, clock, start)
    except run_state.LockHeld:
        done.failed, done.why = FETCH, fetch_box.BUSY
    except (OSError, ValueError, RuntimeError) as error:  # A file that cannot be read, for example. What was done stays done.
        done.failed = (FETCH, SAVE, IMPORT)[min(len(done.steps), 2)]
        done.why = f"Something on the computer was in the way: {error}"
    return done


def _run(done: Done, current: AppPaths, day: str, games: Sequence[Mapping], stored: Mapping, markets: Mapping, client: Callable | None,
         clock: Callable[[], datetime], start: Callable[..., object]) -> None:
    if reason := runs.busy_reason(current.data_dir):  # It may have started in another window.
        done.failed, done.why = FETCH, reason
        return
    done.fetched = fetched = pregame.fetch(current.data_dir, games, day, client=client, clock=clock)
    if problem := fetched.problem or "; ".join(f"{pregame.book_name(one.bookmaker)}: {one.problem}" for one in fetched.answers if one.problem):
        done.failed, done.why = FETCH, problem
        return
    done.steps.append((FETCH, fetched.text + (f". Left out: {'; '.join(fetched.left_out)}. Type these by hand" if fetched.left_out else "")))
    if reason := runs.busy_reason(current.data_dir):  # Nothing is saved while an operation reads the files.
        done.failed, done.why = SAVE, reason
        return
    try:
        text, done.saved, problem = _save(current, day, games, stored, markets, clock())
    except app_inputs.InputError as error:  # Also when another tab saved in between.
        done.failed, done.why = SAVE, "; ".join(error.errors)
        return
    except (ValueError, OSError) as error:
        done.failed, done.why = SAVE, str(error)
        return
    if problem:
        done.failed, done.why = SAVE, problem
        return
    done.steps.append((SAVE, text))
    try:
        start(current.data_dir, [runs.Step("market"), runs.Step("q1")], label="Import now")
    except runs.RunRefused as error:
        done.failed, done.why = IMPORT, "; ".join(error.errors)
        return
    except OSError as error:
        done.failed, done.why = IMPORT, f"It could not start: {error}"
        return
    done.started = True
    done.steps.append((IMPORT, "Import now started"))


def _save(current: AppPaths, day: str, games: Sequence[Mapping], stored: Mapping, markets: Mapping,
          now: datetime) -> tuple[str, tuple[str, ...], str]:
    """Save what the fetch brings into empty fields, from the files as they are now and not as the page had read them."""
    path = market_store.store_path(current.data_dir)
    entries, rows = market_store.read(path), app_inputs.load_games(current.data_dir, day)
    mine = pregame.newest(pregame.offers(pregame_store.read(path, day=day)), pregame.chosen(entries).book)
    if mine is None:
        return "No bookmaker gives you lines, so nothing was filled", (), ""

    def saved(game: Mapping) -> Mapping:
        return input_wizard.saved_of(rows, game)

    fills, moved = {}, 0
    ahead = [game for game in games if utc_datetime(str(game["tipoff_utc"])) > now]
    if not ahead:
        return "", (), "Every game has begun in the meantime, so no line was saved"
    for game in ahead:
        fill = fetch_box.fill_for(mine, game, saved(game), stored[game["fixture_id"]], entries, markets[game["fixture_id"]])
        moved += bool(fill.moved)
        if fill.quotes:
            fills[game["fixture_id"]] = fill
    stays = f". {moved} {'game has' if moved == 1 else 'games have'} a line of yours that differs; it stayed" if moved else ""
    if not fills:
        return f"No field was empty{stays}", (), ""
    written = fetch_box.write(current, day, [game for game in games if game["fixture_id"] in fills], fills, entries,
                              app_inputs.read_fixtures(current.data_dir), saved, now)
    return written.notice(day) + stays, tuple(fills), written.problem


# --- The button ------------------------------------------------------------------------------------------------


def box(current: AppPaths, state: ui.InputState, lines: fetch_box.Lines, entries: Sequence[market_store.Entry],
        stored: Callable[[Mapping], Mapping[str, float | None]], open_markets: Callable[[Mapping], Sequence[str]], unsaved: bool,
        open_report: bool, redraw: Callable[[], None], now: datetime) -> None:
    """Draw the button of one date. ``unsaved``: something typed or set is not saved yet. ``open_report``: an injury report
    was read and not taken over."""
    if not lines.games:
        return
    day, chosen = lines.day, pregame.chosen(entries)
    # As in ``fetch_box``: the answer is put away in the same moment, whatever I press meanwhile.
    result = st.session_state.setdefault(f"chain_result_{day}", {})
    if "done" in result:
        _arrived(day, result["done"], redraw)
        result.pop("done", None)
        st.rerun()
    with st.container(border=True):
        left, right = st.columns([2, 3], vertical_alignment="center")
        allowed = state.writable and not current.demo and not unsaved
        with left:
            clicked = st.button(TITLE, key=f"chain_{day}", type="primary", icon=":material/playlist_add_check:", disabled=not allowed,
                                width="stretch", help=notes.DEMO_INPUTS_TEXT if current.demo else
                                "The three steps one after another. It stops at the first one that fails.")
        with right:
            st.caption(plan(chosen, pregame.known_left(entries, now)))
            if unsaved:
                st.caption("You typed or set something on this date that is not saved yet. Save or discard it first.")
            elif open_report:
                st.caption(":material/info: The injury report you read is not taken over yet.")
        if clicked and allowed:
            held = {game["fixture_id"]: dict(stored(game)) for game in lines.games}
            markets = {game["fixture_id"]: tuple(open_markets(game)) for game in lines.games}
            with st.spinner("Fetching, saving and starting the import"):
                result["done"] = run(current, day, lines.games, held, markets, client=fetch_box.CLIENT, clock=ui.now)
            st.rerun()
        _said(st.session_state.get(f"chain_said_{day}"))


def _arrived(day: str, done: Done, redraw: Callable[[], None]) -> None:
    """Show what was done. Stopped after the fetch, the lines fill the fields as after a fetch of its own."""
    st.session_state[f"chain_said_{day}"] = done
    if done.fetched is not None and not done.saved and done.failed:
        st.session_state.setdefault(f"fetch_result_{day}", {})["done"] = done.fetched
    elif done.fetched is not None:
        st.session_state[f"fetch_said_{day}"] = done.fetched
        fetch_box.forget(day)
        redraw()
    if done.started:
        st.session_state["run_started"] = "Import now"
    st.cache_data.clear()


def _said(done: Done | None) -> None:
    if done is None:
        return
    for name, text in done.steps:
        st.markdown(f":material/check: **{name}**: {text}")
    if done.failed:
        st.error(f"{done.why.rstrip('.')}. {_rest(done.failed)}", title=f"Stopped at: {done.failed}")


def _rest(failed: str) -> str:
    return {FETCH: "Nothing was saved or imported.", SAVE: "Nothing was imported. The lines that were fetched are kept.",
            IMPORT: "The lines are saved. Press Import now when it is free."}[failed]
