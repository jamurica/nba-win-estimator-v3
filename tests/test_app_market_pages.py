"""The switch of the closing lines on Settings, the two trial records on Evaluation and the roster changes on Matchups."""

from datetime import datetime, timedelta

import pytest

st = pytest.importorskip("streamlit")
from test_app_input_pages import _button, _open, _texts, app_dir  # noqa: E402, F401

from nba_win_estimator import market_store, odds_step, roster  # noqa: E402
from nba_win_estimator.app.demo import AS_OF  # noqa: E402
from nba_win_estimator.market_store import ROSTER, SOURCE, Change  # noqa: E402

NOW = datetime.fromisoformat(AS_OF)
SAVE, SWITCH = "setting_closing_save", "setting_closing_switch"


def _path(folder):
    return market_store.store_path(folder)


def _checked(folder, passed):
    held = market_store.latest(market_store.read(_path(folder)), SOURCE).get(odds_step.CHECKED)
    market_store.save(_path(folder), [Change(SOURCE, odds_step.CHECKED, {
        "passed": passed, "at_utc": AS_OF, "lines": ["Found: finished NBA games"], "markets": {}, "calls": 4,
        "books": ["sts.pl"]},
        held.revision if held else 0)], now=NOW)


def test_the_closing_lines_can_be_switched_on_only_after_a_passed_check(app_dir):  # noqa: F811
    _path(app_dir).unlink()  # The Demo holds a passed check.
    assert _open("settings").toggle(key=SWITCH).disabled
    _checked(app_dir, False)
    assert _open("settings").toggle(key=SWITCH).disabled
    _checked(app_dir, True)
    app = _open("settings")
    app.selectbox(key="setting_closing_book").select("sts.pl")
    app.toggle(key=SWITCH).set_value(True).run()
    _button(app, SAVE).click().run()
    assert not app.exception and not app.error
    entries = market_store.read(_path(app_dir))
    assert odds_step.switched_on(entries) and market_store.setting(entries, odds_step.OWN_BOOK) == "sts.pl"
    assert str(odds_step.start_date(entries)) == "2026-01-18"  # The first NBA date after the switch.
    assert "Closing lines count from NBA date **2026-01-18**" in _texts(app)


def test_settings_offers_only_the_bookmakers_that_the_check_found(app_dir):  # noqa: F811
    _path(app_dir).unlink()  # The Demo holds a passed check.
    assert _open("settings").selectbox(key="setting_closing_book").options == ["None"]
    _checked(app_dir, True)
    entries = market_store.read(_path(app_dir))
    market_store.save(_path(app_dir), [market_store.setting_change(entries, odds_step.OWN_BOOK, "sts-pl")], now=NOW)
    app = _open("settings")
    assert app.selectbox(key="setting_closing_book").options == ["None", "STS"] and app.selectbox(key="setting_closing_book").value == ""
    assert "Betclic is not covered" in _texts(app) and any("*sts-pl* was not allowed" in item.value for item in app.warning)
    _button(app, SAVE).click().run()
    assert not app.exception and market_store.setting(market_store.read(_path(app_dir)), odds_step.OWN_BOOK) == ""


def test_the_start_date_never_moves_when_the_step_is_switched_off_and_on_again(app_dir):  # noqa: F811
    _checked(app_dir, True)
    for number, wanted in enumerate((True, False, True)):
        entries = market_store.read(_path(app_dir))
        market_store.save(_path(app_dir), odds_step.switch_changes(entries, wanted, NOW + timedelta(days=9 * number)), now=NOW)
    entries = market_store.read(_path(app_dir))
    assert odds_step.switched_on(entries) and str(odds_step.start_date(entries)) == "2026-01-18"


def test_the_two_trial_records_stand_on_their_own_tabs_and_say_that_nothing_is_proved(app_dir):  # noqa: F811
    app = _open("evaluation")
    assert ["Winner (Test)", "Rare situations", "My view"] == [tab.label for tab in app.tabs][-3:]
    paper = next(item.value for item in app.dataframe if "Really won" in item.value.columns)
    assert list(paper["Sides"]) == ["EV above 0"] * 3 + ["EV of at least 10%"] * 3
    assert list(paper["Games"]) == ["All", "Clean", "Check"] * 2
    assert all("No conclusion below 300 games" in note for note in paper["Note"])
    rules = next(item.value for item in app.dataframe if "Rule" in item.value.columns and "Reading" in item.value.columns)
    assert list(rules["Rule"]) == ["R1", "R2", "R3"] and all(text.startswith("Too early") for text in rules["Reading"])
    assert "99.67% instead of 99%" in _texts(app) and "never becomes a proposal by itself" in _texts(app)


def test_matchups_asks_for_an_update_after_a_roster_change(app_dir):  # noqa: F811
    warning = "have changed since these numbers were saved"

    def shown():
        app = _open("matchups")
        app.selectbox(key="matchups_game").select("MIA @ CHI").run()
        return warning in _texts(app)

    assert not shown()
    body = roster.body_of("waived", athlete_id="demo-CHI-1", athlete_name="Demo player CHI-1", team="CHI", start=NOW.date())
    market_store.save(_path(app_dir), [Change(ROSTER, "new", body)], now=NOW + timedelta(minutes=1))
    assert shown()
