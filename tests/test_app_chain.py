"""Fetch lines, save and import with one click: the same as the three clicks, and never more than once."""

from datetime import UTC, datetime

import pytest

pytest.importorskip("streamlit")
from test_app_fetch import FIRST, SECOND, _save_all, world  # noqa: E402, F401
from test_app_input_pages import (  # noqa: E402, F401
    _button,
    _open,
    _texts,
    app_dir,
)

from nba_win_estimator import (  # noqa: E402
    app_inputs,
    market_store,
    pregame,
    run_state,
)
from nba_win_estimator.app import (  # noqa: E402
    evening,
    evening_chain,
    extra_inputs,
    fetch_box,
    runs,
)
from nba_win_estimator.app.demo import SLATE_DAY  # noqa: E402
from nba_win_estimator.app.report_waits import Waiting  # noqa: E402


@pytest.fixture
def jobs(monkeypatch):
    found = []
    monkeypatch.setattr(evening_chain.run, "__kwdefaults__", {**evening_chain.run.__kwdefaults__,
                                                              "start": lambda data_dir, steps, *, label: found.append((label, [one.operation for one in steps]))})
    return found


def press(app):
    _button(app, f"chain_{SLATE_DAY}").click().run()
    assert not app.exception, [error.value for error in app.exception]
    return app


def without_time(rows):
    return {name: {key: value for key, value in row.items() if key != "saved_at_utc"} for name, row in rows.items()}


def test_one_click_does_what_the_three_clicks_do(world, jobs):  # noqa: F811
    app = press(_open("inputs"))
    by_chain, entries = world.saved, [(one.kind, one.key, dict(one.body)) for one in world.entries]
    assert jobs == [("Import now", ["market", "q1"])] and world.saved[FIRST]["line"] == 221.5
    text = _texts(app)
    assert all(f"**{name}**" in text for name in ("Fetch", "Save", "Import")) and not app.error
    assert world.own("full").line == 221.5
    # The same evening again with the single steps.
    market = market_store.store_path(world.folder)
    market.unlink()
    app_inputs._games_path(world.folder, SLATE_DAY).unlink()
    from pregame_world import ready
    ready(world.folder)
    _save_all(world.fetch())
    assert without_time(world.saved) == without_time(by_chain)
    assert [(one.kind, one.key, dict(one.body)) for one in world.entries] == entries


def test_before_it_starts_it_says_what_it_will_do(world, jobs):  # noqa: F811
    text = _texts(_open("inputs"))
    assert "at most 3 requests" in text and "fills only what is empty, saves, and starts Import now" in text and not jobs


def test_a_typed_line_is_never_replaced(world, jobs):  # noqa: F811
    row = {**{name: world.games[0].get(name) for name in app_inputs.IDENTITY}, "line": 230.5}
    app_inputs.save_games(world.folder, SLATE_DAY, [row], fixtures=app_inputs.read_fixtures(world.folder), now=world.now)
    app = press(_open("inputs"))
    assert world.saved[FIRST]["line"] == 230.5 and world.saved[FIRST]["total_line"] == 55.5
    assert "it stayed" in _texts(app) and jobs


def test_a_field_that_is_not_saved_blocks_the_button(world, jobs):  # noqa: F811
    app = _open("inputs")
    next(item for item in app.text_input if (item.key or "").endswith("_line")).set_value("230.5").run()
    assert _button(app, f"chain_{SLATE_DAY}").disabled
    assert not jobs


def test_it_stops_when_a_bookmaker_does_not_answer(world, jobs, monkeypatch):  # noqa: F811
    before = world.saved
    monkeypatch.setattr(pregame, "fetch", lambda *args, **more: pregame.Fetched(problem="the source does not answer"))
    app = press(_open("inputs"))
    assert app.error[0].value.startswith("the source does not answer. Nothing was saved or imported.")
    assert world.saved == before and not jobs


def test_after_a_stop_what_was_fetched_fills_the_fields(world, jobs, monkeypatch):  # noqa: F811
    real = pregame.fetch

    def half(*args, **more):
        done = real(*args, **more)
        return pregame.Fetched(done.answers, done.left_out, done.left, done.evenings, "the second bookmaker does not answer")
    monkeypatch.setattr(pregame, "fetch", half)
    app = press(_open("inputs"))
    assert "Nothing is saved yet" in _texts(app) and world.saved.get(FIRST, {}).get("line") is None and not jobs


def test_it_stops_when_the_odds_cannot_be_stored(world, jobs, monkeypatch):  # noqa: F811
    monkeypatch.setattr(extra_inputs, "store", lambda *args: "The lines were saved, but not the odds and the market lines. The disk is full.")
    app = press(_open("inputs"))
    assert "Stopped at: Save" in str(app.error[0].proto) and world.saved[FIRST]["line"] == 221.5 and not jobs


def test_it_stops_when_another_operation_starts_meanwhile(world, monkeypatch):  # noqa: F811
    def refused(*args, **more):
        raise runs.RunRefused(["Daily Update is running"])
    monkeypatch.setattr(evening_chain.run, "__kwdefaults__", {**evening_chain.run.__kwdefaults__, "start": refused})
    app = press(_open("inputs"))
    assert "Daily Update is running. The lines are saved. Press Import now when it is free." in app.error[0].value
    assert world.saved[FIRST]["line"] == 221.5


def test_nothing_is_saved_when_an_operation_began_during_the_fetch(world, jobs, monkeypatch):  # noqa: F811
    app, real, before = _open("inputs"), pregame.fetch, world.saved

    def slow(*args, **more):
        done = real(*args, **more)
        monkeypatch.setattr(runs, "busy_reason", lambda *args: "Daily Update is running. Wait for it to finish.")
        return done
    monkeypatch.setattr(pregame, "fetch", slow)
    press(app)
    assert world.saved == before and not jobs


def test_a_second_window_does_nothing(world, jobs):  # noqa: F811
    app = _open("inputs")
    with run_state.exclusive_lock(world.folder / fetch_box.LOCK):
        press(app)
        assert fetch_box.BUSY in app.error[0].value and not jobs and world.own("full") is None
    press(app)
    assert len(jobs) == 1


def test_a_second_click_asks_and_saves_nothing_more(world, jobs):  # noqa: F811
    press(_open("inputs"))
    rows, left = world.saved, pregame.known_left(world.entries, world.now)
    world.at(1)
    app = press(_open("inputs"))
    assert world.saved == rows and pregame.known_left(world.entries, world.now) == left and "No field was empty" in _texts(app)


def test_a_line_that_another_window_saved_during_the_fetch_stays(world, jobs, monkeypatch):  # noqa: F811
    app, real = _open("inputs"), pregame.fetch

    def slow(*args, **more):
        done = real(*args, **more)
        row = {**{name: world.games[0].get(name) for name in app_inputs.IDENTITY}, "line": 199.5}
        app_inputs.save_games(world.folder, SLATE_DAY, [row], fixtures=app_inputs.read_fixtures(world.folder), now=world.now)
        return done
    monkeypatch.setattr(pregame, "fetch", slow)
    press(app)
    assert world.saved[FIRST]["line"] == 199.5 and world.saved[SECOND]["line"] == 214.0
    own = world.own("full")
    assert (own.line, own.first) == (199.5, None)  # Not the odds of another line.


def game(name, *needs, waiting=(), fixture=None, teams=()):
    return {"fixture_id": fixture or name, "name": name, "needs": list(needs), "teams": list(teams), "waiting": list(waiting)}


def team(code):
    return Waiting("G", "home", code, "", datetime(2026, 12, 29, 19, tzinfo=UTC), False, "no report read yet", "expected by 20:00")


def test_the_evening_list_names_the_steps_that_are_missing():
    def known(*games, **more):
        return evening.Known(datetime(2026, 12, 29, tzinfo=UTC), "2026-12-29", games=games, **more)
    both = known(game("A", "no total line", "no Q1 lines", teams=[team("PHI")]), game("B", teams=[team("BOS")]))
    assert evening.steps(both) == [("player statuses", "2 games"), ("lines", "1 game")]
    assert evening.steps(known(game("A", waiting=["line"]))) == [("import", "1 game")]
    assert evening.steps(known(game("A", "no total line"), skipped=frozenset({"A"}))) == []
    assert evening.steps(known(game("A"))) == [] and evening.steps(known(game("A", "no total line"), forecast=False)) == []


def test_today_links_to_the_missing_step(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(evening, "_needs", lambda *args: ["no total line"])
    text = _texts(_open("today"))
    assert "Tonight: " in text and "**lines** missing for 2 games" in text


@pytest.mark.parametrize(("name", "step"), [("fetch", "Fetch"), ("busy", "Save"), ("start", "Import")])
def test_an_error_of_the_computer_is_a_sentence_and_names_the_step(world, monkeypatch, name, step):  # noqa: F811
    def broken(*args, **more):
        raise PermissionError("access denied")
    real, asked = runs.busy_reason, []
    monkeypatch.setattr(evening_chain.run, "__kwdefaults__", {**evening_chain.run.__kwdefaults__, "start": broken if name == "start" else None})
    if name == "fetch":
        monkeypatch.setattr(pregame, "fetch", broken)
    if name == "busy":
        fetched = pregame.fetch
        monkeypatch.setattr(pregame, "fetch", lambda *args, **more: (asked.append(1), fetched(*args, **more))[1])

        def busy(folder):  # The first look after the fetch fails, the later ones of the page do not.
            return broken(asked.clear()) if asked else real(folder)
        monkeypatch.setattr(runs, "busy_reason", busy)
    app = press(_open("inputs"))
    assert f"Stopped at: {step}" in str(app.error[0].proto) and "access denied" in app.error[0].value
    assert (world.saved.get(FIRST, {}).get("line") == 221.5) == (name == "start")
