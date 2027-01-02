"""The settings of Daily Update by itself and of the second copy, and what Today says about them."""

import json
from datetime import timedelta

import pytest

pytest.importorskip("streamlit")
from test_app_input_pages import (  # noqa: E402, F401
    _button,
    _open,
    _texts,
    app_dir,
)

from nba_win_estimator import (  # noqa: E402
    auto_daily,
    market_store,
    run_state,
    second_copy,
)
from nba_win_estimator.app import ui  # noqa: E402
from nba_win_estimator.app.paths import DEMO_ENV  # noqa: E402


def stored(folder):
    return market_store.read(market_store.store_path(folder))


def test_both_are_off_at_the_start(app_dir):  # noqa: F811
    app = _open("settings")
    assert app.toggle(key="setting_auto_switch").value is False and app.text_input(key="setting_auto_time").value == "10:30"
    assert app.text_input(key="setting_copy_folder").value == ""
    assert not auto_daily.switched_on(stored(app_dir)) and second_copy.folder_of(stored(app_dir)) == ""


def test_the_switch_is_saved_with_its_time(app_dir):  # noqa: F811
    app = _open("settings")
    app.toggle(key="setting_auto_switch").set_value(True)
    app.text_input(key="setting_auto_time").set_value("9:15").run()
    assert any("-Daily -At '09:15'" in code.value for code in app.code)
    _button(app, "setting_auto_save").click().run()
    assert not app.exception and "on for 09:15" in _texts(app)
    assert auto_daily.switched_on(stored(app_dir)) and auto_daily.start_time(stored(app_dir)) == "09:15"
    app.text_input(key="setting_auto_time").set_value("99").run()
    assert _button(app, "setting_auto_save").disabled


def test_the_folder_is_checked_before_it_is_saved(app_dir, tmp_path, tmp_path_factory):  # noqa: F811
    app = _open("settings")
    app.text_input(key="setting_copy_folder").set_value(str(tmp_path / "none"))
    _button(app, "setting_copy_save").click().run()
    assert "does not exist" in app.error[0].value and second_copy.folder_of(stored(app_dir)) == ""
    app.text_input(key="setting_copy_folder").set_value(str(tmp_path))
    _button(app, "setting_copy_save").click().run()
    assert "inside the project" in app.error[0].value
    drive = tmp_path_factory.mktemp("drive")
    app.text_input(key="setting_copy_folder").set_value(str(drive))
    _button(app, "setting_copy_save").click().run()
    assert second_copy.folder_of(stored(app_dir)) == str(drive) and "same drive" in _texts(app)


def test_the_demo_names_no_folder_of_this_computer(app_dir, monkeypatch):  # noqa: F811
    monkeypatch.setenv(DEMO_ENV, "1")
    app = _open("settings")
    assert any("C:\\path\\to\\nba-win-estimator" in code.value for code in app.code)
    assert _button(app, "setting_auto_save").disabled and _button(app, "setting_copy_save").disabled


def test_today_says_when_it_ran_and_what_it_asks(app_dir, monkeypatch):  # noqa: F811
    now = ui.now()
    path = market_store.store_path(app_dir)
    market_store.save(path, [market_store.setting_change(stored(app_dir), auto_daily.SWITCH, True)], now=now - timedelta(days=3))
    run_state.write_record(app_dir / auto_daily.RECORD, {"at_utc": (now - timedelta(hours=8)).isoformat(), "state": "Review", "text": "Look at it."})
    details = app_dir / "exports" / "current" / "control_details.json"
    values = json.loads(details.read_text(encoding="utf-8")) if details.is_file() else {}
    details.write_text(json.dumps({**values, "training_question": "Auto train is on and 412 new games are there"}), encoding="utf-8")
    app = _open("today")
    text = _texts(app)
    assert "Daily Update by itself today at 11:00 ended with Review: Look at it." in text
    assert "412 new games" in text and _button(app, "evening_question_open").label == "Open Operations"
    assert text.index("Daily Update by itself") < text.index("412 new games") < text.index("coupons need")
