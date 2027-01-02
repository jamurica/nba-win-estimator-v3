"""The evening list: what is still missing before tonight's games, each with one click to the right place.

``missing`` decides and is free of Streamlit. ``box`` draws the same list at the top of Today and of Operations. A closing
line is never a task: the list names closing lines only when the automatic step is switched on and failed.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

import streamlit as st

from nba_win_estimator import (
    app_inputs,
    auto_daily,
    bets_store,
    market_store,
    odds_step,
)
from nba_win_estimator.app import (
    coupons,
    data,
    demo_bets,
    input_rows,
    input_wizard,
    report_waits,
    runs,
    ui,
)
from nba_win_estimator.app.dates import split_dates
from nba_win_estimator.app.paths import AppPaths
from nba_win_estimator.control_panel import FAILED_STEPS
from nba_win_estimator.current_data import LEAGUE_ZONE, utc_datetime
from nba_win_estimator.market_store import DISMISSED, STEP, Change, Entry, MarketError

ALL_SET = "All set for tonight"
DAILY = "Daily Update"
GAME_TIME = timedelta(hours=3)  # After its tipoff a game has surely ended.
SETTLED_BY = timedelta(hours=12)  # A coupon or a score that is still open this long after the tipoff needs a look.
ONE_DAY = timedelta(days=1)
RUN, INPUTS, IMPORT, MY_BETS, RESULTS, STATUS, SETTINGS = "run", "inputs", "import", "my_bets", "results", "status", "settings"
OPERATIONS = "operations"
BUTTONS = {RUN: "Run Daily Update", INPUTS: "Enter", IMPORT: "Import now", MY_BETS: "Open My coupons", RESULTS: "Open Results",
           STATUS: "Open Data status", SETTINGS: "Open Settings", OPERATIONS: "Open Operations"}
STATUSES, LINES, IMPORTED = "player statuses", "lines", "import"
PAGES = Path(__file__).resolve().parent / "app_pages"  # Absolute: the app can also start from public_demo.


@dataclass(frozen=True, slots=True)
class Item:
    """One thing that is missing."""

    key: str
    text: str
    go: str
    place: int = 0  # The step of the game on Inputs.
    skip: bool = False  # A game that may be left out on purpose.
    side: str = ""  # A team of the game that needs me now: its report is overdue, or the game is near.


@dataclass(frozen=True, slots=True)
class Known:
    """What the list is made from, read once."""

    now: datetime
    day: str | None  # The NBA date with the next games that are listed.
    next_day: str | None = None  # The next date with games after everything that is listed, from the schedule.
    next_games: int = 0
    games: Sequence[Mapping] = ()  # Of ``day``, not started, with what is missing under ``needs``, ``teams`` and ``waiting``.
    forecast: bool = True  # Daily Update has issued forecasts for ``day``.
    ran: datetime | None = None  # When Daily Update last ended without an error.
    ended: Sequence[datetime] = ()  # When known games without an accepted score ended.
    failed: Sequence[str] = ()
    question: str = ""  # What Daily Update by itself left for me to decide.
    closing: Mapping = field(default_factory=dict)  # The last run of the closing-line step, when it failed.
    coupons: int = 0
    reviews: int = 0
    skipped: frozenset[str] = frozenset()


def _count(number: int, one: str, more: str) -> str:
    return f"{number} {one if number == 1 else more}"


def steps(known: Known) -> list[tuple[str, str]]:
    """The three steps of the evening that are still missing, in their order: a name, and what is missing. A game that I
    skipped asks for nothing."""
    if not known.day or not known.forecast:
        return []
    games = [game for game in known.games if game["fixture_id"] not in known.skipped]
    unread = [game["name"] for game in games if game.get("teams")]
    bare = [game["name"] for game in games if any("line" in need for need in game["needs"])]
    found = [(STATUSES, unread), (LINES, bare), (IMPORTED, [game["name"] for game in known.games if game["waiting"]])]
    return [(name, _count(len(these), "game", "games")) for name, these in found if these]


def missing(known: Known) -> tuple[list[Item], list[str]]:
    """The list, and the games that were left out on purpose."""
    items, left_out = [Item("question", known.question, OPERATIONS)] if known.question else [], []
    today = known.now.astimezone(LEAGUE_ZONE).date()
    ended = sum(known.ran is None or end > known.ran for end in known.ended if end <= known.now)
    wanted = known.day or (known.next_day if known.next_day and date.fromisoformat(known.next_day) <= today + ONE_DAY else None)
    if known.day and not known.forecast or not known.day and wanted:
        games = "" if known.day else f" ({_count(known.next_games, 'game', 'games')})"
        items.append(Item("daily", f"Daily Update has not run for {wanted} yet{games}", RUN))
    elif ended:
        text = f"{_count(ended, 'game has', 'games have')} ended since the last Daily Update"
        items.append(Item("daily", text, RUN if wanted else STATUS))
    waiting, urgent = 0, []
    for place, game in enumerate(known.games):
        waiting += bool(game["waiting"])
        teams = game.get("teams", ())
        if not game["needs"] and not teams:
            continue
        if game["fixture_id"] in known.skipped:
            left_out.append(game["name"])
        else:
            now = next((one.side for one in teams if one.needs_me), "")
            item = Item(game["fixture_id"], (f"{report_waits.NEEDS_BADGE} " if now else "") + f"**{game['name']}**: " + "; ".join(
                filter(None, (", ".join(game["needs"]), *report_waits.grouped(teams)))), INPUTS, game.get("place", place), True, now)
            (urgent if now else items).append(item)
    if waiting:
        items.append(Item("import", f"{_count(waiting, 'game is', 'games are')} saved but not imported yet", IMPORT))
    if known.closing:
        days = known.closing.get("days_left")
        text = f"The closing lines were not all fetched: {str(known.closing['problem']).rstrip('.')}"
        if known.closing.get("left"):
            text += f". {_count(known.closing['left'], 'game is', 'games are')} left" + (
                "" if days is None else f", {_count(days, 'day', 'days')} for the oldest")
        items.append(Item("closing", text, RUN if wanted else STATUS))
    if known.coupons:
        items.append(Item("coupons", f"{_count(known.coupons, 'coupon needs', 'coupons need')} a result", MY_BETS))
    if known.reviews:
        items.append(Item("results", f"{_count(known.reviews, 'result needs', 'results need')} your review", RESULTS))
    items += [Item(f"failed{number}", text, STATUS) for number, text in enumerate(known.failed)]
    return urgent + items, left_out  # What needs me now stands first.


# --- Reading ---------------------------------------------------------------------------------------------------


def _rows(key: str) -> list[dict]:
    table = ui.table(key)
    return table.rows if ui.available(table, quiet=True) else []


def _moment(value: object) -> datetime | None:
    try:
        return utc_datetime(str(value))
    except ValueError:
        return None


def next_date(now: datetime, listed: Iterable[str]) -> tuple[str | None, int]:
    """The next NBA date with games that the exports do not list yet, from the season schedule."""
    today, listed = now.astimezone(LEAGUE_ZONE).date().isoformat(), set(listed)
    ahead = [row for row in _rows("games_ahead") if row["game_date"] >= today and row["game_date"] not in listed]
    return (ahead[0]["game_date"], int(float(ahead[0]["games"]))) if ahead else (None, 0)


def dismissal(day: str, fixture_id: str) -> str:
    return f"evening|{day}|{fixture_id}"


def _needs(game: Mapping, saved: Mapping, stored: input_rows.Stored, fixtures: app_inputs.Fixtures) -> list[str]:
    """What has neither been saved nor stored for a game that is still to come."""
    identifier, found = game["fixture_id"], []
    line, q1 = stored.line_in_time or stored.line, stored.q1_in_time or stored.q1
    market, inputs = fixtures.market.get(identifier) or {}, fixtures.q1.get(identifier) or {}
    if identifier in fixtures.market and all(value is None for value in map(input_rows.number, (
            saved.get("line"), line.get("line"), market.get("stored_line")))):
        found.append("no total line")
    if identifier in fixtures.q1:
        if all(input_rows.number(value) is None for name in input_rows.Q1_LINES for value in (
                saved.get(f"{name}_line"), q1.get(f"{name}_line"), inputs.get(f"stored_{name}_line"))):
            found.append("no Q1 lines")
    return found


def _games(current: AppPaths, fixtures: app_inputs.Fixtures, day: str, entries: Sequence[Entry], now: datetime) -> list[dict]:
    try:
        saved_rows = app_inputs.load_games(current.data_dir, day)
    except ValueError:
        saved_rows = {}
    stored, context = input_rows.journal(), input_wizard.Context(current, ui.input_state(current), fixtures, day, saved_rows, None, None,
                                                                 {}, now, input_rows.journal(), entries)
    found, waits = [], context.waiting()
    for place, game in enumerate(input_wizard.games_of(fixtures, day)):
        if not input_rows.ahead(game, now):
            continue
        saved = input_wizard.saved_of(saved_rows, game)
        seen, held = context.seen(saved, game), stored(game)
        found.append({**game, "name": f"{game['away_team_id']} @ {game['home_team_id']}", "place": place,
                      "needs": _needs(game, saved, held, fixtures),
                      "teams": [one for one in waits if one.fixture_id == game["fixture_id"]],
                      "waiting": input_rows.standing(seen, game, fixtures, held, now).waiting if saved else []})
    return found


def _open_coupons(current: AppPaths, now: datetime, ran: datetime | None) -> int:
    """My coupons that should have a result by now and have none."""
    try:
        entries = bets_store.read(bets_store.bets_path(current.data_dir), read_only=current.demo)
    except ValueError:
        return 0  # My bets says why.
    if not entries:
        return 0
    rows = demo_bets.reader(_rows, st.session_state.get("bets_example") or demo_bets.NO_EDGE) if current.demo else _rows
    old = 0
    for one in coupons.settle_all(entries, coupons.read_scores(rows, coupons.player_results(current.data_dir, entries))):
        last = max(leg.tipoff or datetime.combine(date.fromisoformat(leg.game_date), datetime.max.time(), LEAGUE_ZONE)
                    for leg in one.coupon.legs)
        # Before the next Daily Update a missing score is no task: that update is one already.
        old += not one.done and (one.result.state == coupons.ASK or ran is not None and last + SETTLED_BY <= now
                                 and last + GAME_TIME <= ran)
    return old


def _reviews(now: datetime, ran: datetime | None) -> int:
    """Conflicts between sources, and games without a score although Daily Update has looked since."""
    waiting = 0
    for row in _rows("results_queue"):
        tipoff = _moment(row.get("tipoff_utc"))
        waiting += str(row.get("can_report")).lower() in ("true", "1", "yes") and not row.get("result_source") and not row.get("conflict_id") \
            and tipoff is not None and ran is not None and tipoff + SETTLED_BY <= min(now, ran)
    return waiting + sum(bool(row.get("conflict_id")) for key in ("result_conflicts", "q1_results") for row in _rows(key))


def _failed(current: AppPaths, log: Sequence[Mapping]) -> list[str]:
    newest = max(log, key=lambda row: row.get("completed_at_utc") or "", default=None)
    found = []
    if newest is not None and newest.get("status") == "Error":
        found.append(f"{newest.get('operation')} failed: {str(newest.get('message') or '').rstrip('.')}")
    details = _details(current)
    # A failure of the closing-line step has its own row, with the days left.
    return found + [str(details[name]).rstrip(".") for name in FAILED_STEPS if details.get(name) and name not in ("odds_error", "training_question")]


def _details(current: AppPaths) -> dict:
    return data.read_json(current.exports / "control_details.json") or {}


def read(current: AppPaths, entries: Sequence[Entry], now: datetime) -> Known:
    fixtures = app_inputs.read_fixtures(current.data_dir)
    listed = [*fixtures.market.values(), *fixtures.q1.values()]
    waiting = [row for row in listed if input_rows.ahead(row, now)]
    day = split_dates(waiting, now)[0][0] if waiting else None
    log = _rows("operation_log")
    ran = max((moment for row in log if row.get("operation") == DAILY and row.get("status") != "Error"
               and (moment := _moment(row.get("completed_at_utc")))), default=None)
    ended = [tipoff + GAME_TIME for row in _rows("results_queue") if not row.get("result_source")
             and row.get("fixture_state") not in ("postponed", "canceled", "abandoned") and (tipoff := _moment(row.get("tipoff_utc")))]
    last = market_store.latest(entries, STEP).get(odds_step.LAST)
    gone = market_store.latest(entries, DISMISSED)
    next_day, count = next_date(now, {str(row["game_date"]) for row in listed})
    return Known(
        now, day, next_day, count, tuple(_games(current, fixtures, day, entries, now)) if day else (),
        any(row.get("row_type") == "game" and row.get("game_date") == day for row in _rows("daily_ensemble")), ran, tuple(ended),
        tuple(_failed(current, log)), str(_details(current).get("training_question") or ""), dict(last.body) if last and last.body["problem"] and odds_step.switched_on(entries) else {},
        _open_coupons(current, now, ran), _reviews(now, ran),
        frozenset(key.split("|")[2] for key, entry in gone.items() if key.startswith(f"evening|{day}|") and entry.body["dismissed"]))


# --- Drawing ---------------------------------------------------------------------------------------------------


def _start_daily(current: AppPaths, day: str) -> None:
    problems = ui.start_job(current, [runs.Step("daily", game_date=day)], DAILY)
    if problems:
        ui.errors_box("Daily Update did not start", problems)
    else:
        st.rerun()


def _go(current: AppPaths, known: Known, item: Item, day: str) -> None:
    if item.go == RUN:
        _start_daily(current, day)
    elif item.go == IMPORT:
        problems = ui.start_job(current, [runs.Step("market"), runs.Step("q1")], "Import now")
        if problems:
            ui.errors_box("Import now did not start", problems)
        else:
            st.rerun()
    else:
        if item.go == INPUTS:
            input_wizard.open_team(known.day, item.place, item.side)
        elif item.go == MY_BETS:
            st.session_state["bets_tab"] = "My coupons"
        st.switch_page(PAGES / f"{item.go}.py")


def _dismiss(current: AppPaths, entries: Sequence[Entry], day: str, fixture_id: str, gone: bool, now: datetime) -> None:
    key = dismissal(day, fixture_id)
    entry = market_store.latest(entries, DISMISSED).get(key)
    try:
        market_store.save(market_store.store_path(current.data_dir), [Change(DISMISSED, key, {"dismissed": gone},
                                                                           entry.revision if entry else 0)], now=now)
    except (MarketError, OSError) as error:
        st.session_state["evening_problem"] = str(error)


def box(current: AppPaths) -> None:
    """The list at the top of Today and of Operations. It keeps one place, so a change in it never closes an open tab."""
    with st.container(gap="small"):
        _box(current)


def _box(current: AppPaths) -> None:
    now, state = ui.now(), ui.input_state(current)
    entries, _ = ui.market_entries(current)
    known = read(current, entries, now)
    items, left_out = missing(known)
    day = known.day or known.next_day or ""
    for note in auto_daily.notes(current.data_dir, entries, now):
        st.markdown(f":material/{'error' if note.bad else 'schedule'}: {note.text}" if note.bad else f":small[:material/schedule: {note.text}]")
    if problem := st.session_state.pop("evening_problem", None):
        st.error(problem, title="This was not saved")
    if not items:
        if known.day:
            st.success(f"**{ALL_SET}** ({known.day}).", icon=":material/check_circle:")
        else:
            st.info(_no_games(known), icon=":material/event_available:")
    else:
        with st.container(border=True, gap="xsmall"):
            st.markdown(f"**Still to do for {day}**" if known.day else "**Still to do**")
            if open_steps := steps(known):
                with st.container(horizontal=True, vertical_alignment="center", gap="small"):
                    st.markdown(_steps_text(open_steps), width="stretch")
                    st.page_link(PAGES / "inputs.py", label="Go to this step", icon=":material/arrow_forward:")
            for item in items:
                with st.container(horizontal=True, vertical_alignment="center", gap="small"):
                    st.markdown(item.text, width="stretch")
                    if st.button("Check by hand" if item.side else BUTTONS[item.go], key=f"evening_{item.key}{'' if item.go in (RUN, IMPORT) else '_open'}", disabled=item.go in (RUN, IMPORT) and not state.writable):
                        _go(current, known, item, day)
                    if item.skip:
                        st.button("Skip tonight", key=f"evening_skip_{item.key}", type="tertiary", disabled=not state.writable,
                                  help="It leaves this list for this date only.", on_click=_dismiss,
                                  args=(current, entries, day, item.key, True, now))
            if not known.day and (text := _no_games(known)):
                st.caption(text)
    if left_out:
        with st.container(horizontal=True, vertical_alignment="center"):
            st.caption(f"Skipped tonight: {', '.join(left_out)}.")
            for game in known.games:
                if game["name"] in left_out:
                    st.button(f"Show {game['name']} again", key=f"evening_back_{game['fixture_id']}", type="tertiary",
                              disabled=not state.writable, on_click=_dismiss, args=(current, entries, day, game["fixture_id"], False, now))


def _steps_text(open_steps: Sequence[tuple[str, str]]) -> str:
    """The three steps in one line: done, or for how many games one is missing."""
    found = dict(open_steps)
    return "Tonight: " + " · ".join(f":material/radio_button_unchecked: **{name}** missing for {found[name]}" if name in found
                                    else f":material/check_circle: {name}" for name in (STATUSES, LINES, IMPORTED))


def _no_games(known: Known) -> str:
    if known.next_day is None:
        return "No game is listed. Daily Update reads the schedule."
    first = date.fromisoformat(known.next_day) - ONE_DAY
    today = known.now.astimezone(LEAGUE_ZONE).date()
    when = "Daily Update can list them now" if first <= today else f"Daily Update can list them from {first} on"
    return f"No games to come are listed. The next ones are on **{known.next_day}** ({_count(known.next_games, 'game', 'games')}). {when}."


def offer_next(current: AppPaths, state: ui.InputState, now: datetime) -> bool:
    """On Inputs, on a day without games: name the next date, with a button when it can be loaded now."""
    fixtures = app_inputs.read_fixtures(current.data_dir)
    day, count = next_date(now, {str(row["game_date"]) for row in (*fixtures.market.values(), *fixtures.q1.values())})
    if day is None:
        return False
    known = Known(now, None, day, count)
    st.info(_no_games(known), icon=":material/event_available:")
    if date.fromisoformat(day) <= now.astimezone(LEAGUE_ZONE).date() + ONE_DAY and st.button(
            f"Run Daily Update for {day}", key="inputs_next_day", type="primary", disabled=not state.writable):
        _start_daily(current, day)
    return True
