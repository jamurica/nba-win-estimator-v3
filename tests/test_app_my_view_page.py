"""The page My view: three taps and a number, the switch for the program's pick, and the lock at tipoff."""

from datetime import timedelta

import pytest

pytest.importorskip("streamlit")
from bets_world import at  # noqa: E402
from test_app_my_bets_page import (  # noqa: E402
    MAIN,
    SUN,
    Page,
    button,
    fine,
    texts,
)

from nba_win_estimator import bets_store, market_store  # noqa: E402
from nba_win_estimator.market_store import OWN, Change  # noqa: E402

AppTest = pytest.importorskip("streamlit.testing.v1").AppTest


@pytest.fixture
def page(tmp_path, monkeypatch) -> Page:
    page = Page(tmp_path, monkeypatch)
    page.world.game(2, SUN, "15:30")
    page.world.game(3, SUN, "19:00")
    return page


def _open(page: Page) -> AppTest:
    page.write()
    app = AppTest.from_file(str(MAIN), default_timeout=60).run()
    return fine(app.switch_page("app_pages/my_view.py").run())


def _tap(app: AppTest, key: str, value) -> None:
    next(one for one in app.button_group if one.key and one.key.startswith("view_") and one.key.endswith(key)).set_value(value)
    fine(app.run())


def _number(app: AppTest, label: str, value) -> None:
    next(one for one in app.number_input if one.label == label).set_value(value)


def _stored(page: Page) -> list[dict]:
    return [entry.body for entry in bets_store.read(bets_store.bets_path(page.folder)) if entry.kind == bets_store.VIEW]


def test_a_winner_takes_three_taps_and_one_number(page):
    app = _open(page)
    _tap(app, "side_bdl:3", "winner|HOME")  # One.
    _number(app, "Your chance, %", 62)
    _tap(app, "_reason", "tired")  # Two.
    button(app, "Save my view").click()  # Three.
    fine(app.run())
    (body,) = _stored(page)
    assert (body["market"], body["side"], body["line"], body["chance"], body["reason"], body["shown"]) == ("winner", "HOME", None, 0.62, "tired", False)
    assert body["line_chance"] is None and "Saved" in texts(app) and "62%, Tired team" in texts(app)


def test_the_line_i_typed_is_filled_in_and_gives_the_chance_of_the_line(page):
    world = page.world
    leg = world.leg(3, SUN)
    key = f"{leg.fixture_id}|{leg.game_date}|{leg.away}|{leg.home}|full"
    market_store.save(market_store.store_path(page.folder), [Change(OWN, key, {"market": "full", "line": 226.5, "first": 1.80, "second": 2.00})],
                      now=page.moment - timedelta(hours=1))
    app = _open(page)
    _tap(app, "side_bdl:3", "full|UNDER")
    assert next(one for one in app.number_input if one.label == "Line").value == 226.5
    _number(app, "Your chance, %", 55)
    _tap(app, "_reason", "line")
    button(app, "Save my view").click()
    fine(app.run())
    (body,) = _stored(page)
    # 1 / 2.00 of 1 / 1.80 + 1 / 2.00.
    assert body["line"] == 226.5 and body["line_chance"] == pytest.approx(0.473684) and "you typed" in body["line_source"]
    # The other side starts without my number, and my own side with it.
    assert next(one for one in app.number_input if one.label == "Your chance, %").value == 55
    _tap(app, "side_bdl:3", "full|OVER")
    assert next(one for one in app.number_input if one.label == "Your chance, %").value is None


def test_the_program_stays_out_of_sight_until_i_ask_and_that_is_stored(page):
    app = _open(page)
    assert "The program:" not in texts(app)
    app.toggle(key="view_show").set_value(True)
    assert "The program: no stored line" in texts(fine(app.run()))
    app.toggle(key="view_show").set_value(False)  # Switched off again, but I have seen it.
    fine(app.run())
    _tap(app, "side_bdl:2", "winner|AWAY")
    _number(app, "Your chance, %", 30)
    _tap(app, "_reason", "feeling")
    button(app, "Save my view").click()
    fine(app.run())
    assert _stored(page)[0]["shown"] is True


def test_a_game_that_starts_while_the_form_is_open_is_refused(page):
    app = _open(page)
    _tap(app, "side_bdl:2", "winner|AWAY")
    _number(app, "Your chance, %", 30)
    _tap(app, "_reason", "feeling")
    page.moment = at(SUN, "15:30")
    button(app, "Save my view").click()
    fine(app.run())
    assert _stored(page) == [] and "has started" in texts(app) and "locked" in texts(app)


def test_missing_fields_are_named_and_nothing_is_saved(page):
    app = _open(page)
    _tap(app, "side_bdl:2", "q1_total|OVER")
    button(app, "Save my view").click()
    fine(app.run())
    assert "Choose a reason" in texts(app) and "1 to 99 percent" in texts(app) and _stored(page) == []


def test_the_demo_shows_its_views_and_saves_none(tmp_path, monkeypatch):
    from nba_win_estimator.app.demo import write_demo
    from nba_win_estimator.app.paths import DATA_DIR_ENV, DEMO_ENV

    write_demo(tmp_path)
    monkeypatch.setenv(DATA_DIR_ENV, str(tmp_path))
    monkeypatch.setenv(DEMO_ENV, "1")
    before = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    app = AppTest.from_file(str(MAIN), default_timeout=60).run()
    fine(app.switch_page("app_pages/my_view.py").run())
    fine(app.switch_page("app_pages/evaluation.py").run())
    shown = texts(app)
    assert "Too early for a verdict" in shown and "By reason there are only numbers" in shown and "changes no proposal, stake or forecast" in shown
    assert {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()} == before
