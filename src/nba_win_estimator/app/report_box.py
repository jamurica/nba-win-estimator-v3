"""The box "Read the injury report" on Inputs: open the official report, drop the PDF in or paste its text, look, take over.

The program downloads nothing from the NBA. Reading saves nothing: the preview shows what would change, and one button
saves exactly that, through the same function as *Find a player*. The button carries the preview in its key, so a click on
an older preview saves nothing. What was taken over is kept in ``report_store``.
"""

from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime

import streamlit as st

from nba_win_estimator import app_inputs, injury_report, market_store, report_store
from nba_win_estimator.app import (
    demo_report,
    finder,
    input_rows,
    input_wizard,
    notes,
    report_rows,
    report_waits,
    ui,
)
from nba_win_estimator.app.paths import AppPaths
from nba_win_estimator.current_data import LEAGUE_ZONE
from nba_win_estimator.injury_report import ReportError
from nba_win_estimator.market_store import MarketError
from nba_win_estimator.report_store import Taken

TITLE = "Read the injury report"
HOW = ("Open the official report, save the PDF and drop it here, or paste its text. The program downloads nothing from the NBA. "
       "Nothing is saved before you have seen it.")
SILENCE = ("The report lists only players who are not fully available. A listed player it does not name is proposed as Available; the note says "
           "where he had another status. Long absences and Roster changes are compared and never changed here.")
HAND = ("Times are in Poland. They come from the rules of the NBA, and teams are often late. **Check by hand** opens the players of the "
        "team below, with links to two pages that you read yourself.")
COLUMNS = {"player": "Player", "team": "Team", "now": "Now", "report": "By the report", "after": "After the button", "reason": "Reason", "note": "Note"}


def when(at: datetime) -> str:
    """The time of a report as it is printed, and in Poland."""
    return f"{at.astimezone(LEAGUE_ZONE):%d %B, %I:%M %p} Eastern ({at.astimezone(ui.WARSAW):%H:%M} in Poland)"


def taken(current: AppPaths) -> tuple[tuple[Taken, ...], str]:
    """Every report taken over so far, and why they could not be read."""
    try:
        return report_store.read(market_store.store_path(current.data_dir), read_only=current.demo), ""
    except (MarketError, OSError) as error:
        return (), str(error)


def _hold(day: str, read: Callable[[], injury_report.Report]) -> None:
    """Read a report into this browser session, or keep the sentence why it was refused."""
    st.session_state.pop(f"report_{day}", None)
    st.session_state.pop(f"report_problem_{day}", None)
    st.session_state[f"report_answers_{day}"] = {}
    try:
        st.session_state[f"report_{day}"] = read()
    except ReportError as error:
        st.session_state[f"report_problem_{day}"] = str(error)


def _forget(day: str) -> None:
    for name in ("report", "report_problem", "report_answers", "report_shown"):
        st.session_state.pop(f"{name}_{day}", None)
    st.session_state[f"report_round_{day}"] = st.session_state.get(f"report_round_{day}", 0) + 1  # An empty file field and text field.


def _dropped(day: str, key: str) -> None:
    file = st.session_state.get(key)
    if file is None:  # Taken out of the field again: its preview goes with it.
        for name in ("report", "report_problem"):
            st.session_state.pop(f"{name}_{day}", None)
    else:
        content = file.getvalue()
        _hold(day, lambda: injury_report.read_pdf(content))


def _pasted(day: str, key: str) -> None:
    text = st.session_state.get(key) or ""
    _hold(day, lambda: injury_report.read_text(text))


def box(current: AppPaths, state: ui.InputState, day: str, games: Sequence[Mapping], saved: Mapping[str, Mapping], listed: Mapping,
        fixtures: app_inputs.Fixtures, unsaved: bool, redraw: Callable[[], None], now: datetime, *, flagged: Callable[[Mapping, str], bool],
        before_day: frozenset[str] = frozenset()) -> None:
    """Draw the box for one date. ``unsaved``: something typed on this date is not saved yet. ``redraw`` opens its fields anew.
    ``flagged`` tells a team that was checked, and ``before_day`` are the teams that played on the date before."""
    open_games = [game for game in games if game["fixture_id"] in fixtures.q1 and input_rows.ahead(game, now)]
    if not open_games:
        return
    people = finder.people(games, saved, listed, now, q1=fixtures.q1)
    before, problem = taken(current)
    last = next((one for one in reversed(before) if one.day == day), None)
    with st.container(border=True):
        st.markdown(f"**{TITLE}**")
        st.caption(HOW)
        _source(current, state, day, open_games, people, now)
        states, at = report_waits.of_report(before, day)
        waiting = report_waits.teams(day, open_games, now, states=states, at=at, done=flagged, before=before_day)
        if last is not None:
            st.caption(f"Last taken over: the report of {when(last.at)}." + ("" if waiting else " Every team is checked."))
        if problem:
            st.error(f"{problem} No report can be taken over until this is solved.")
            return
        if refused := st.session_state.get(f"report_problem_{day}"):
            st.error(f"{refused.rstrip('.')}. Nothing was saved.", title="This report was not used")
        report = st.session_state.get(f"report_{day}")
        if report is None:
            if last is not None:
                _waiting(day, games, waiting, unsaved, now)
            elif text := report_waits.expected_range(waiting, now):
                st.caption(text)
            return
        try:
            injury_report.check_for(report, date.fromisoformat(day), now, last.at if last else None)
        except ReportError as error:
            st.error(f"{str(error).rstrip('.')}. Nothing was saved.", title="This report was not used")
            return
        season = ui.table("season_players")
        preview = report_rows.compare(report, date.fromisoformat(day), open_games, people, saved, before=before,
                                      season=season.rows if ui.available(season, quiet=True) else [],
                                      answers=st.session_state.setdefault(f"report_answers_{day}", {}))
        sides = {(one.fixture_id, one.side): one for one in preview.sides}
        # The made-up report of the Demo shows its teams although the journal of the Demo holds all flags.
        handled = lambda game, side: not current.demo and flagged(game, side) or (one := sides.get((game["fixture_id"], side))) is None \
            or one.ready or one.state in (injury_report.SUBMITTED, report_rows.LOOKED)  # noqa: E731
        waiting = report_waits.teams(day, open_games, now, states={one.team: one.state for one in preview.sides}, at=report.at,
                                     done=handled, before=before_day)
        _preview(current, state, day, games, saved, people, preview, fixtures, unsaved, redraw, now, again=last is not None, waiting=waiting)


def _waiting(day: str, games: Sequence[Mapping], waiting: Sequence[report_waits.Waiting], unsaved: bool, now: datetime) -> None:
    """The teams without a complete report: those that need me first and marked, each with a way to its players."""
    if not waiting:
        return
    places = {game["fixture_id"]: place for place, game in enumerate(games)}
    st.markdown("**Teams without a complete report**")
    for one in waiting:
        with st.container(horizontal=True, vertical_alignment="center", gap="small"):
            st.markdown(f"{one.badge} **{one.team}** ({one.game}): {one.text}", width="stretch")
            st.button("Check by hand", key=f"report_hand_{day}_{one.fixture_id}_{one.side}", on_click=input_wizard.open_team,
                      args=(day, places[one.fixture_id], one.side), disabled=unsaved,
                      help="Save or discard what you typed on this date first." if unsaved else None)
    st.caption(" ".join(filter(None, (report_waits.read_again(waiting, now), HAND))))


def _source(current: AppPaths, state: ui.InputState, day: str, games: Sequence[Mapping], people: Sequence[finder.Found], now: datetime) -> None:
    number = st.session_state.get(f"report_round_{day}", 0)
    try:
        link = app_inputs.injury_report_url(app_inputs.load_settings(current.data_dir))
    except ValueError:
        link = app_inputs.INJURY_REPORT_URL
    file_key, text_key = f"report_file_{day}_{number}", f"report_text_{day}_{number}"
    left, right = st.columns([1, 2], vertical_alignment="center")
    with left:
        st.link_button("Open the official report", link, icon=":material/open_in_new:", width="stretch")
        if current.demo and st.button("Show a made-up report", key=f"report_demo_{day}", icon=":material/science:", width="stretch"):
            _hold(day, lambda: demo_report.report(day, games, people, now))
            st.rerun()
    with right:
        st.file_uploader("Drop the PDF here", type="pdf", key=file_key, max_upload_size=injury_report.MOST_BYTES // 1_000_000, on_change=_dropped, args=(day, file_key), disabled=not state.writable)
    with st.expander("Paste the text instead", icon=":material/content_paste:"):
        st.text_area("Text of the whole report", key=text_key, height=120, disabled=not state.writable,
                     placeholder="Open the report, press Ctrl+A and Ctrl+C, then Ctrl+V here")
        st.button("Read this text", key=f"report_read_{day}", icon=":material/plagiarism:", on_click=_pasted, args=(day, text_key),
                  disabled=not state.writable)


def _answer(day: str, question: str, key: str) -> None:
    answers, value = st.session_state[f"report_answers_{day}"], st.session_state.get(key)
    if value in (None, False):
        answers.pop(question, None)
    else:
        answers[question] = report_rows.LOOKED if value is True else value


def _ask(day: str, question: report_rows.Question, enabled: bool) -> None:
    key = f"report_answer_{day}_{question.key}"
    st.session_state[key] = st.session_state[f"report_answers_{day}"].get(question.key, question.default)
    st.markdown(f"{question.team} · {question.text}")
    st.segmented_control(question.text, [value for value, _ in question.options], format_func=dict(question.options).get, key=key,
                         label_visibility="collapsed", on_change=_answer, args=(day, question.key, key), disabled=not enabled)


def _preview(current: AppPaths, state: ui.InputState, day: str, games: Sequence[Mapping], saved: Mapping[str, Mapping],
             people: Sequence[finder.Found], preview: report_rows.Preview, fixtures: app_inputs.Fixtures, unsaved: bool,
             redraw: Callable[[], None], now: datetime, *, again: bool, waiting: Sequence[report_waits.Waiting]) -> None:
    key, old = f"report_take_{day}_{preview.digest}", st.session_state.get(f"report_shown_{day}")
    if old and old != key and st.session_state.get(old):
        st.warning("Something changed after you saw this preview, so nothing was saved. Look at it again.", icon=":material/sync_problem:")
    st.session_state[f"report_shown_{day}"] = key
    st.markdown(f"**The report of {when(preview.report.at)}**. Nothing of it is saved yet.")
    shown = preview.shown
    if shown:
        ui.show([{"player": line.found.player["athlete_name"], "team": line.found.team, "now": line.now,
                  "report": line.word, "after": _after(line, preview), "reason": line.reason, "note": line.note} for line in shown],
                COLUMNS, key=f"report_table_{day}", pinned=("player",), height=min(36 * (len(shown) + 1) + 2, 430),
                widths={"player": 140, "team": 55, "now": 80, "report": 100, "after": 115, "reason": 190, "note": 330}, alt="Each listed player with his status now and by the report")
    if again:
        hidden = len(preview.lines) - len(shown)
        if fresh := preview.unlisted_new:
            st.markdown(":material/person_search: **New in this report, and not among your listed players:** " + ", ".join(
                f"{row.name} ({team}, {row.status})" for team, row in fresh) + ". Is one of them a listed player under another name? Then set his status by hand.")
        st.caption(f"{'Only what is new since the last report is shown' if shown or fresh else 'Nothing is new since the last report'}. "
                   f"{hidden} {'player is' if hidden == 1 else 'players are'} as before.")
    if silent := [line for line in shown if line.kind == report_rows.CHANGE and line.word == report_rows.NOT_NAMED]:
        st.markdown(":material/visibility: **Not named in the report, and not Available until now:** " + ", ".join(
            f"{line.found.player['athlete_name']} ({line.found.team}, {line.now})" for line in silent)
            + ". The report only lists who is not fully available, so they are proposed as Available. Is that right?")
    st.caption(SILENCE)
    answers = st.session_state[f"report_answers_{day}"]
    open_now = [one for one in preview.questions if one.default is None or not one.key.startswith("name|")]
    if open_now:
        st.markdown("**For you to decide**")
        for question in open_now:
            _ask(day, question, state.writable)
    if settled := [one for one in preview.questions if one not in open_now]:
        with st.expander(f"Names you answered before ({len(settled)})"):
            for question in settled:
                _ask(day, question, state.writable)
    _waiting(day, games, waiting, unsaved, now)
    named = {(one.fixture_id, one.side) for one in waiting}
    left = [one for one in preview.sides if not one.ready and (one.fixture_id, one.side) not in named]
    if settled := [one for one in left if one.listed and one.state not in (injury_report.SUBMITTED, report_rows.LOOKED)]:
        st.caption(f"Not complete in this report, and checked already, so nothing is needed: {', '.join(one.team for one in settled)}. What you saved stays.")
        left = [one for one in left if one not in settled]
    if left:
        st.warning("\n".join(f"- **{one.team}** ({one.game}) {one.text}" for one in left), title="Not taken over from this report",
                   icon=":material/hourglass_empty:")
    for one in preview.sides:
        if one.state in (injury_report.EMPTY, report_rows.ABSENT, report_rows.LOOKED):
            name = f"looked|{one.fixture_id}|{one.side}"
            box_key = f"report_answer_{day}_{name}"
            st.session_state[box_key] = answers.get(name) == report_rows.LOOKED
            st.checkbox(f"I looked at the report: {one.team} has nobody to report", key=box_key, on_change=_answer, args=(day, name, box_key),
                        disabled=not state.writable)
    if preview.unlisted:
        with st.expander(f"Not among your listed players, so no status is needed ({len(preview.unlisted)})"):
            st.markdown("\n".join(f"- {row.name} ({team}), {row.status}{f': {row.reason}' if row.reason else ''}" for team, row in preview.unlisted))
    if unsaved:
        st.caption("You typed or set something on this date that is not saved yet. Save or discard it first.")
    ready = preview.ready
    new = [one.team for one in ready if not one.checked]
    if ready:
        st.caption(f"The button saves {preview.changes} {'change' if preview.changes == 1 else 'changes'}" + (
            f" and ticks Absences checked for {', '.join(new)}" if new else "") + ".")
    with st.container(horizontal=True):
        take = st.button("Take over these statuses" if preview.pending else "Nothing changes: keep this as the last report", key=key, type="primary",
                         icon=":material/done_all:", disabled=not state.writable or unsaved or not ready,
                         help=notes.DEMO_INPUTS_TEXT if current.demo else None)
        st.button("Discard the report", key=f"report_discard_{day}", type="tertiary", on_click=_forget, args=(day,))
    if take:
        _save(current, day, games, saved, people, preview, fixtures, redraw, now)


def _after(line: report_rows.Line, preview: report_rows.Preview) -> str:
    """The status after the button. A team that is not taken over stays as it is, whatever the report says of this player."""
    if line.kind != report_rows.ASK and not any((one.fixture_id, one.side) == (line.found.fixture_id, line.found.side) for one in preview.ready):
        return f"{line.now}, stays"
    return "waits for you" if line.kind == report_rows.ASK else f"→ {line.proposal}" if line.proposal != line.now else line.now


def _save(current: AppPaths, day: str, games: Sequence[Mapping], saved: Mapping[str, Mapping], people: Sequence[finder.Found],
          preview: report_rows.Preview, fixtures: app_inputs.Fixtures, redraw: Callable[[], None], now: datetime) -> None:
    """Save the statuses first and the report after them: without its record every status counts as mine, which is the careful side."""
    rows = finder.rows_to_save({game["fixture_id"]: game for game in games}, saved, people, preview.pending, every_team=False)
    try:
        if rows:
            app_inputs.save_games(current.data_dir, day, rows, fixtures=fixtures, now=now,
                                  opened={row["fixture_id"]: saved.get(row["fixture_id"]) or {} for row in rows})
    except app_inputs.InputError as error:
        ui.errors_box("Nothing was saved", error.errors)
        return
    problem = ""
    try:
        report_store.save(market_store.store_path(current.data_dir), Taken(day, preview.report.at, now, preview.body))
    except (MarketError, OSError) as error:
        problem = f"The statuses were saved, but not that they came from this report. {error}"
    teams, count = [one.team for one in preview.ready], preview.changes
    _forget(day)
    if problem:
        st.session_state["inputs_problem"] = problem
    st.session_state["inputs_notice"] = (f"Took over the report of {when(preview.report.at)}: {count} {'change' if count == 1 else 'changes'}, "
                                         f"{len(teams)} {'team' if len(teams) == 1 else 'teams'} checked."
                                         + (" Import now records them in the journal." if rows else ""))
    redraw()
    st.rerun()
