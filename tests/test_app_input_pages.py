"""The input pages: Inputs, Results, Settings, Operations and the input source switch on Data status.

They save only with the app as the input source, outside the Demo and while no operation runs; saving goes through
the validators of app_inputs, and starting an operation goes through runs.start_run.
"""

import json
from pathlib import Path

import pytest

st = pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from nba_win_estimator import app_inputs  # noqa: E402
from nba_win_estimator.app import notes, runs  # noqa: E402
from nba_win_estimator.app.demo import SLATE_DAY, write_demo  # noqa: E402
from nba_win_estimator.app.paths import DATA_DIR_ENV, DEMO_ENV  # noqa: E402

MAIN = Path(__file__).resolve().parents[1] / "src" / "nba_win_estimator" / "app" / "main.py"
EDITOR = f"inputs_{SLATE_DAY}_0"


def _texts(app: AppTest) -> str:
    elements = [*app.markdown, *app.caption, *app.info, *app.warning, *app.error, *app.success]
    return "\n".join(str(element.value) for element in elements)


def _open(page: str) -> AppTest:
    app = AppTest.from_file(str(MAIN), default_timeout=60)
    app.run()
    app.switch_page(f"app_pages/{page}.py").run()
    assert not app.exception, [error.value for error in app.exception]
    return app


def _button(app: AppTest, key: str):
    return next(button for button in app.button if button.key == key)


@pytest.fixture
def app_dir(tmp_path, monkeypatch):
    """The fictional data set with the app as the input source, opened as private data (not the Demo)."""
    folder = tmp_path / "data"
    write_demo(folder)
    monkeypatch.setenv(DATA_DIR_ENV, str(folder))
    monkeypatch.setenv(DEMO_ENV, "0")
    return folder


@pytest.fixture
def started(monkeypatch):
    calls = []

    def fake_start(data_dir, steps, *, label, skip_refresh=False, **_):
        calls.append({"steps": list(steps), "label": label, "skip_refresh": skip_refresh})
        return {"run_id": "test"}

    monkeypatch.setattr(runs, "start_run", fake_start)
    return calls


def test_demo_inputs_are_read_only_and_show_values_not_imported_yet(tmp_path, monkeypatch):
    folder = tmp_path / "demo"
    write_demo(folder)
    monkeypatch.setenv(DATA_DIR_ENV, str(folder))
    monkeypatch.setenv(DEMO_ENV, "1")
    app = _open("inputs")
    texts = _texts(app)
    assert notes.DEMO_INPUTS_TEXT in texts and "line 225.5" in texts
    assert _button(app, f"save_{SLATE_DAY}").disabled and _button(app, f"import_{SLATE_DAY}").disabled
    shown = app.dataframe[0].value
    assert list(shown["Game"]) == ["DAL @ DEN", "MIA @ CHI"]
    assert shown.loc[shown["Game"] == "MIA @ CHI", "Not imported yet"].item() == "away flag 1"


def test_inputs_save_a_valid_line_and_refuse_an_invalid_one(app_dir):
    app = _open("inputs")
    assert _button(app, f"save_{SLATE_DAY}").disabled  # Nothing edited yet.
    app.session_state[EDITOR] = {"edited_rows": {0: {"Total line": 230.5}}, "added_rows": [], "deleted_rows": []}
    app.run()
    _button(app, f"save_{SLATE_DAY}").click().run()
    assert not app.exception
    saved = app_inputs.load_games(app_dir, SLATE_DAY)
    assert saved["SYNTH-03"]["line"] == 230.5
    assert "Saved 2 games" in _texts(app)

    before = (app_inputs.inputs_dir(app_dir) / "games" / f"{SLATE_DAY}.json").read_bytes()
    editor = f"inputs_{SLATE_DAY}_1"
    app.session_state[editor] = {"edited_rows": {1: {"Total line": 230.3}}, "added_rows": [], "deleted_rows": []}
    app.run()
    _button(app, f"save_{SLATE_DAY}").click().run()
    assert any("multiple of 0.5" in str(error.value) for error in app.error)
    assert (app_inputs.inputs_dir(app_dir) / "games" / f"{SLATE_DAY}.json").read_bytes() == before


def test_import_now_starts_market_then_q1_as_one_run(app_dir, started):
    app = _open("inputs")
    _button(app, f"import_{SLATE_DAY}").click().run()
    assert not app.exception
    assert [step.operation for step in started[0]["steps"]] == ["market", "q1"]
    assert started[0]["label"] == "Import now" and started[0]["skip_refresh"] is False


def test_workbook_source_makes_the_input_pages_view_only(app_dir):
    (app_inputs.inputs_dir(app_dir) / app_inputs.SOURCE_FILE).unlink()
    for page in ("inputs", "results", "settings", "operations"):
        app = _open(page)
        assert notes.WORKBOOK_SOURCE_TEXT in _texts(app)
        assert all(button.disabled for button in app.button if button.key != "switch_to_app"), page


def test_a_running_operation_blocks_saving_and_starting(app_dir, monkeypatch):
    monkeypatch.setattr(runs, "busy_reason", lambda data_dir: "Daily Update is running. Wait for it to finish.")
    for page in ("inputs", "operations"):
        app = _open(page)
        assert "Daily Update is running" in _texts(app)
        assert all(button.disabled for button in app.button), page


def test_results_save_scores_and_reject_a_tie(app_dir):
    app = _open("results")
    shown = app.dataframe[0].value
    assert list(shown["Game"]) == ["NYK @ BOS"] and shown["Home score"].item() == 112
    app.session_state["results_0"] = {"edited_rows": {0: {"Home score": 110, "Away score": 110}}, "added_rows": [],
                                      "deleted_rows": []}
    app.run()
    next(button for button in app.button if button.label == "Save").click().run()
    assert any("MIA" not in str(error.value) and "BOS" in str(error.value) for error in app.error)
    assert next(iter(app_inputs.load_results(app_dir).values()))["home_score"] == 112

    app.session_state["results_0"] = {"edited_rows": {0: {"Home score": 113}}, "added_rows": [], "deleted_rows": []}
    app.run()
    next(button for button in app.button if button.label == "Save").click().run()
    assert next(iter(app_inputs.load_results(app_dir).values()))["home_score"] == 113


def test_settings_save_one_block_with_the_validators(app_dir):
    app = _open("settings")
    odds = next(widget for widget in app.number_input if widget.key == "setting_market_odds_0")
    odds.set_value(11.0)
    next(button for button in app.button if button.label == "Save total-line pricing").click().run()
    assert "between 1.01 and 10" in "\n".join(str(error.value) for error in app.error)
    assert app_inputs.load_settings(app_dir)["market"]["odds"] == 1.85

    odds = next(widget for widget in app.number_input if widget.key == "setting_market_odds_0")
    odds.set_value(1.9)
    next(button for button in app.button if button.label == "Save total-line pricing").click().run()
    assert not app.exception
    settings = app_inputs.load_settings(app_dir)
    assert settings["market"]["odds"] == 1.9 and settings["training"]["review_after"] == 100


def test_operations_start_a_direct_operation_and_a_dated_daily_update(app_dir, started):
    app = _open("operations")
    _button(app, "direct_backup").click().run()
    assert [step.operation for step in started[-1]["steps"]] == ["backup"]
    next(button for button in app.button if button.label == "Daily Update").click().run()
    step = started[-1]["steps"][0]
    assert step.operation == "daily" and step.game_date == app.selectbox(key="operations_day").value


def test_full_data_refresh_starts_only_after_full_is_typed(app_dir, started):
    app = _open("operations")
    _button(app, "open_full").click().run()
    assert _button(app, "dialog_start_full").disabled
    app.text_input(key="dialog_word_full").set_value("full").run()
    assert _button(app, "dialog_start_full").disabled
    app.text_input(key="dialog_word_full").set_value("FULL").run()
    _button(app, "dialog_start_full").click().run()
    step = started[-1]["steps"][0]
    assert step.operation == "full" and step.request == {"operation": "full", "values": {}, "confirmation": "FULL"}


def test_model_change_needs_a_reason_and_confirm(app_dir, monkeypatch):
    spawned = []
    monkeypatch.setattr(runs, "_spawn", lambda folder, root: spawned.append(folder) or 4242)
    app = _open("operations")
    _button(app, "open_model").click().run()
    app.text_input(key="dialog_word_model").set_value("CONFIRM").run()
    assert _button(app, "dialog_start_model").disabled  # No reason yet.
    app.text_area(key="dialog_reason_model").set_value("Passed the gate").run()
    assert "v3" not in app.selectbox(key="dialog_model_model").options  # The active model is not offered.
    app.selectbox(key="dialog_model_model").select("demo-ridge-candidate").run()
    _button(app, "dialog_start_model").click().run()
    assert len(spawned) == 1
    request = json.loads((spawned[0] / "request_1.json").read_text(encoding="utf-8"))
    assert request == {"format": 1, "operation": "model", "confirmation": "CONFIRM",
                       "values": {"model_id": "demo-ridge-candidate", "reason": "Passed the gate"}}


def test_switching_back_to_workbooks_shows_the_settings_that_change(app_dir, monkeypatch):
    workbook = app_dir.parent / "outputs" / "Book.xlsx"
    monkeypatch.setattr(app_inputs, "workbook_candidates", lambda outputs: {"full": [workbook], "q1": []})
    monkeypatch.setattr(app_inputs, "copy_workbook_settings", lambda full, q1: app_inputs.empty_settings())
    st.cache_data.clear()
    app = _open("status")
    shown = next(frame.value for frame in app.dataframe if "Workbook (after)" in frame.value.columns)
    assert "review_after" in set(shown["Setting"])
    assert "Book.xlsx" in _texts(app)
    assert _button(app, "switch_to_workbooks").disabled
    app.checkbox(key="switch_checked").check().run()
    _button(app, "switch_to_workbooks").click().run()
    assert app_inputs.input_source(app_dir) == app_inputs.WORKBOOK
    # Back to the app: the saved settings are kept, no workbook is read.
    before = (app_inputs.inputs_dir(app_dir) / app_inputs.SETTINGS_FILE).read_bytes()
    _button(app, "switch_to_app").click().run()
    assert app_inputs.input_source(app_dir) == app_inputs.APP
    assert (app_inputs.inputs_dir(app_dir) / app_inputs.SETTINGS_FILE).read_bytes() == before


def test_switching_to_the_app_copies_the_workbook_settings_once(tmp_path, monkeypatch):
    folder = tmp_path / "data"
    (folder / "exports" / "current").mkdir(parents=True)
    monkeypatch.setenv(DATA_DIR_ENV, str(folder))
    monkeypatch.setenv(DEMO_ENV, "0")
    copied = app_inputs.empty_settings()
    copied["market"]["odds"] = 1.9
    monkeypatch.setattr(app_inputs, "copy_workbook_settings", lambda full, q1: copied)
    st.cache_data.clear()
    app = _open("status")
    _button(app, "switch_to_app").click().run()
    record = json.loads((app_inputs.inputs_dir(folder) / app_inputs.SOURCE_FILE).read_text(encoding="utf-8"))
    assert record["input_source"] == "app"
    assert app_inputs.load_settings(folder)["market"]["odds"] == 1.9


def test_switching_back_without_any_workbook_says_so(app_dir):
    app = _open("status")
    assert any("No input workbook" in str(warning.proto.title) for warning in app.warning) or \
        "No input workbook was found" in _texts(app)
