"""My view: what I think of a game before it starts, also when I do not bet. One tap for the side, a number, one tap for the
reason, one to save. Every rule is in nba_win_estimator.app.views; what I save goes to data/bets/bets.sqlite3."""

import streamlit as st

from nba_win_estimator import bets_store, market_values
from nba_win_estimator.app import coupons, demo_bets, notes, summary, ui, views
from nba_win_estimator.v40_daily_view import WARSAW

NOTICE, SIGHT = "view_notice", "view_sight"
KEEP = {"persist_state": "session"}

current = ui.page_header("My view", "What you think of a game, written down before it starts. Also when you do not bet.")
path = bets_store.bets_path(current.data_dir)
try:
    entries = bets_store.read(path, read_only=current.demo)
except bets_store.BetsError as error:
    st.error(str(error), title="Your views cannot be read")
    st.stop()
now = ui.now()


def _rows(key: str) -> list[dict]:
    table = ui.table(key)
    return table.rows if ui.available(table, quiet=True) else []


rows = demo_bets.reader(_rows, demo_bets.NO_EDGE) if current.demo else _rows
scores, book = coupons.read_scores(rows), summary.read_book(rows)
typed, unreadable = ui.market_entries(current)
own, offers = market_values.read_values(typed).own, ui.offers(current)
games = views.open_games(scores.fixtures, now)
if notice := st.session_state.pop(NOTICE, None):
    st.success(notice, icon=":material/check_circle:")
st.caption("It changes no proposal, stake or forecast. Nothing in the program reads it; Evaluation, My view, compares it with the results. "
           "Write one for the games you skip too: otherwise only your bets would be judged.")
if current.demo:
    st.info(notes.DEMO_INPUTS_TEXT, icon=":material/lock:")
if unreadable:
    st.warning(f"Your own odds and the fetched lines cannot be read. {unreadable}", icon=":material/warning:")
if not games:
    st.info("No game that has not started is in the local schedule. The next Daily Update brings the games of today and tomorrow.",
            icon=":material/event_busy:")
    st.stop()

with st.container(horizontal=True, vertical_alignment="bottom"):
    day = st.segmented_control("Date", list(games)[:3], format_func=summary.day_text, default=next(iter(games)), key="view_day") or next(iter(games))
    sight = st.toggle("Show the program's pick and grade", key="view_show", **KEEP,
                      help="Off, so that your view is your own. Once they were in sight, every view of this date is stored as written "
                           "with them in sight. The page cannot know what you saw on other pages.")
seen = st.session_state.setdefault(SIGHT, set())
if sight:
    seen.add(day)
held = {view.key: view for view in views.read(entries, scores.fixtures)}


def _save(change: bets_store.Change | None, text: str) -> None:
    if change is None:
        st.session_state[NOTICE] = "Nothing has changed since your last save."
        st.rerun()
    try:
        bets_store.save(path, [change], now=ui.now())
    except bets_store.BetsError as error:
        st.error(str(error), title="Nothing was saved")
        return
    st.session_state[NOTICE] = text
    st.rerun()


def _form(game: summary.Fixture, choice: str, lines: dict[str, float | None]) -> None:
    market, side = choice.split("|")
    view = held.get(views.view_key(game.fixture_id, game.game_date, market))
    # The saved revision is in the key, so that the fields start anew with what was saved.
    key = f"view_{game.fixture_id}_{market}_{side}_{view.revision if view else 0}"
    mine = view if view and view.side == side else None  # The chance of the other side is another number.
    for name, value in (("chance", round(100 * mine.chance) if mine else None), ("reason", mine.reason if mine else None),
                        ("note", mine.note if mine else "")):
        st.session_state.setdefault(f"{key}_{name}", value)
    line = None
    with st.container(horizontal=True, vertical_alignment="bottom"):
        if market != market_values.WINNER:
            line = st.number_input("Line", value=view.line if view else lines[market], min_value=0.5, max_value=400.0, step=0.5, format="%.1f", key=f"{key}_line", width=150)
        chance = st.number_input("Your chance, %", min_value=views.LOWEST, max_value=views.HIGHEST, step=1, key=f"{key}_chance", width=170, placeholder="1 to 99",
                                 help="How often your side would win if this game were played 100 times.")
    reason = st.pills("Reason", list(views.REASONS), format_func=views.REASONS.get, key=f"{key}_reason")
    note = st.text_input("Note, if you like", key=f"{key}_note", max_chars=views.NOTE_LIMIT)
    with st.container(horizontal=True):
        save = st.button("Save my view", type="primary", key=f"{key}_save", disabled=current.demo)
        back = view is not None and st.button("Take it back", key=f"{key}_back", disabled=current.demo)
    if not save and not back:
        return
    moment = ui.now()
    fresh = bets_store.read(path)
    try:
        if back:
            _save(views.withdrawal(fresh, game, game.game_date, market, moment), "Your view was taken back.")
        else:
            fair, source = views.chance_of_line(game, market, side, line, own, offers, moment)
            _save(views.change(fresh, game, game.game_date, market, side=side, line=line, percent=chance, reason=reason, note=note or "",
                               shown=game.game_date in seen, line_chance=fair, line_source=source, now=moment),
                  f"Saved: {game.away} @ {game.home}. You can change it until the game starts.")
    except views.ViewError as error:
        st.error("  \n".join(f"{text[0].upper()}{text[1:]}." for text in error.errors), title="Nothing was saved")


for game in sorted((game for game in scores.fixtures.values() if game.game_date == day and not game.off(day) and game.tipoff and game.tipoff <= now),
                   key=lambda game: game.tipoff):
    mine = [f"{view.text}, {views.percent(view.chance)}" for market in views.VIEW_MARKETS
            if (view := held.get(views.view_key(game.fixture_id, day, market)))]
    st.caption(f":material/lock: {game.away} @ {game.home} has started, so your view is locked: {'; '.join(mine) or 'you wrote none'}.")
ui.q1_grades_note(sight and any(line.game_date == day and line.market != "full" for line in book.lines))
for game in games[day]:
    lines = {market: views.start_line(game, market, book.lines, own, offers) for market in views.VIEW_MARKETS}
    with st.container(border=True):
        st.markdown(f"**{game.away} @ {game.home}**, {game.tipoff.astimezone(WARSAW):%H:%M}")
        if sight:
            st.caption(f"The program: {views.program_says(game, book.lines)}.")
        for market in views.VIEW_MARKETS:
            if view := held.get(views.view_key(game.fixture_id, game.game_date, market)):
                st.markdown(f":material/check: {view.text}, {views.percent(view.chance)}, {views.REASONS.get(view.reason, view.reason)}. "
                            f"Saved {view.saved_at.astimezone(WARSAW):%H:%M}.")
        options = views.choices(game, lines)
        choice = st.pills(f"Your side in {game.away} @ {game.home}", list(options), format_func=options.get, key=f"view_side_{game.fixture_id}",
                          label_visibility="collapsed")
        if choice:
            _form(game, choice, lines)
st.caption("A line comes from your stored line, else from the one you typed, else from Pinnacle's last fetch. Change it when you mean another.")
