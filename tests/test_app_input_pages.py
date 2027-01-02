"""The input pages: Inputs, Results, Settings and Operations, and the input source and leftovers on Data status.

They save only with the app as the input source, outside the Demo and while no operation runs; saving goes through
the validators of app_inputs, and starting an operation goes through runs.start_run.
"""

import csv
import json
import os
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from q1_synthetic import (
    HISTORY,
    ISSUE,
    LABELS,
    base_row,
    entry,
    observation,
    scheduled,
    synthetic_payload,
)
from q1_synthetic import (
    MAIN as Q1_GAME,
)

st = pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from nba_win_estimator import app_inputs  # noqa: E402
from nba_win_estimator.app import demo_players, notes, runs, ui  # noqa: E402
from nba_win_estimator.app.demo import AS_OF, CLOSED_FIXTURE, SLATE_DAY, write_demo  # noqa: E402
from nba_win_estimator.app.paths import DATA_DIR_ENV, DEMO_ENV  # noqa: E402
from nba_win_estimator.daily_forecast import LearningGames  # noqa: E402
from nba_win_estimator.data import Game  # noqa: E402
from nba_win_estimator.forecast_ledger import write_csv  # noqa: E402
from nba_win_estimator.player_status import clean_players  # noqa: E402
from nba_win_estimator.q1_live import Q1Context, base_rows, issue_q1  # noqa: E402
from nba_win_estimator.q1_market import Q1Settings, import_q1_inputs  # noqa: E402
from nba_win_estimator.q1_operational import Q1Model  # noqa: E402
from nba_win_estimator.training_games import SEASON_RULE, TrainingCheck, training_span  # noqa: E402

MAIN = Path(__file__).resolve().parents[1] / "src" / "nba_win_estimator" / "app" / "main.py"
EDITOR = f"inputs_{SLATE_DAY}_0"
ROSTER = "Roster changes"


def _texts(app: AppTest) -> str:
    elements = [*app.markdown, *app.caption, *app.info, *app.warning, *app.error, *app.success]
    return "\n".join(str(element.value) for element in elements)


def _open(page: str) -> AppTest:
    app = AppTest.from_file(str(MAIN), default_timeout=60)
    app.run()
    app.switch_page(f"app_pages/{page}.py").run()
    assert not app.exception, [error.value for error in app.exception]
    return app


def _clock(monkeypatch, moment: str) -> None:
    monkeypatch.setattr(ui, "now", lambda: datetime.fromisoformat(moment))


def _button(app: AppTest, key: str):
    return next(button for button in app.button if button.key == key)


def _table(app: AppTest, day: str = SLATE_DAY) -> AppTest:
    app.radio(key=f"inputs_mode_{day}").set_value("Table").run()
    assert not app.exception, [error.value for error in app.exception]
    return app


NAVIGATION = ("_back", "_skip", "_open")  # Moving between games and pages saves nothing, so it stays available.


@pytest.fixture
def app_dir(tmp_path, monkeypatch):
    """The fictional data set with the app as the input source, opened as private data (not the Demo) at its own time."""
    folder = tmp_path / "data"
    write_demo(folder)
    monkeypatch.setenv(DATA_DIR_ENV, str(folder))
    monkeypatch.setenv(DEMO_ENV, "0")
    _clock(monkeypatch, AS_OF)
    return folder


@pytest.fixture
def started(monkeypatch):
    calls = []

    def fake_start(data_dir, steps, *, label, **_):
        calls.append({"steps": list(steps), "label": label})
        return {"run_id": "test"}

    monkeypatch.setattr(runs, "start_run", fake_start)
    return calls


def test_demo_inputs_are_read_only_and_show_values_not_imported_yet(tmp_path, monkeypatch):
    folder = tmp_path / "demo"
    write_demo(folder)
    monkeypatch.setenv(DATA_DIR_ENV, str(folder))
    monkeypatch.setenv(DEMO_ENV, "1")
    app = _table(_open("inputs"))
    texts = _texts(app)
    assert notes.DEMO_INPUTS_TEXT in texts and "line 225.5" in texts
    assert _button(app, f"save_{SLATE_DAY}").disabled and _button(app, f"import_{SLATE_DAY}").disabled
    shown = app.dataframe[0].value
    assert list(shown["Game"]) == ["DAL @ DEN", "MIA @ CHI"]
    waiting = shown.set_index("Game")["Not imported yet"]
    assert waiting["DAL @ DEN"] == "line 225.5, home flag 1" and waiting["MIA @ CHI"] == ""


def test_inputs_save_a_valid_line_and_refuse_an_invalid_one(app_dir):
    app = _table(_open("inputs"))
    assert _button(app, f"save_{SLATE_DAY}").disabled  # Nothing edited yet.
    app.session_state[EDITOR] = {"edited_rows": {0: {"Total line": 230.5}}, "added_rows": [], "deleted_rows": []}
    app.run()
    _button(app, f"save_{SLATE_DAY}").click().run()
    assert not app.exception
    saved = app_inputs.load_games(app_dir, SLATE_DAY)
    assert saved["SYNTH-03"]["line"] == 230.5
    assert "Saved 1 game of" in _texts(app)  # The other game was not touched.

    before = (app_inputs.inputs_dir(app_dir) / "games" / f"{SLATE_DAY}.json").read_bytes()
    editor = f"inputs_{SLATE_DAY}_1"
    app.session_state[editor] = {"edited_rows": {1: {"Total line": 230.3}}, "added_rows": [], "deleted_rows": []}
    app.run()
    _button(app, f"save_{SLATE_DAY}").click().run()
    assert any("multiple of 0.5" in str(error.value) for error in app.error)
    assert (app_inputs.inputs_dir(app_dir) / "games" / f"{SLATE_DAY}.json").read_bytes() == before


def test_import_now_starts_market_then_q1_as_one_run(app_dir, started):
    app = _table(_open("inputs"))
    _button(app, f"import_{SLATE_DAY}").click().run()
    assert not app.exception
    assert [step.operation for step in started[0]["steps"]] == ["market", "q1"]
    assert started[0]["label"] == "Import now"


def test_workbook_source_makes_the_input_pages_view_only(app_dir):
    (app_inputs.inputs_dir(app_dir) / app_inputs.SOURCE_FILE).unlink()
    for page in ("inputs", "results", "settings", "operations"):
        app = _open(page)
        assert notes.WORKBOOK_SOURCE_TEXT in _texts(app)
        assert all(button.disabled for button in app.button
                   if button.key != "switch_to_app" and not (button.key or "").endswith(NAVIGATION)), page


def test_a_running_operation_blocks_saving_and_starting(app_dir, monkeypatch):
    monkeypatch.setattr(runs, "busy_reason", lambda data_dir: "Daily Update is running. Wait for it to finish.")
    for page in ("inputs", "operations"):
        app = _open(page)
        assert "Daily Update is running" in _texts(app)
        assert all(button.disabled for button in app.button if not (button.key or "").endswith(NAVIGATION)), page


def _wizard(day: str, version: int, fixture: str, name: str) -> str:
    return f"wizard_{day}_{version}_{fixture}_{name}"


def _status(app: AppTest, version: int, fixture: str, side: str, player: str):
    """The status switch of one listed player; the Demo names him by team and place in the list."""
    return app.button_group(key=_wizard(SLATE_DAY, version, fixture, f"{side}_status_demo-{player}"))


def _progress(app: AppTest) -> list[str]:
    return [element.proto.text for element in app.get("progress")]


def _clear_saved(app_dir) -> None:
    (app_inputs.inputs_dir(app_dir) / "games" / f"{SLATE_DAY}.json").unlink()


def test_the_wizard_is_the_default_and_an_untouched_save_stores_no_flag(app_dir):
    _clear_saved(app_dir)
    app = _open("inputs")
    assert app.radio(key=f"inputs_mode_{SLATE_DAY}").value == "Game by game"
    assert "Game 1 of 2" in _progress(app)
    links = [element.proto for element in app.get("link_button")]
    assert links and all(link.url == app_inputs.INJURY_REPORT_URL for link in links)
    assert "not a live (in-game) line" in _texts(app)
    _button(app, _wizard(SLATE_DAY, 0, "SYNTH-03", "save")).click().run()
    assert not app.exception
    saved = app_inputs.load_games(app_dir, SLATE_DAY).get("SYNTH-03", {})
    assert saved.get("home_missing") is None and saved.get("away_missing") is None
    assert "Game 2 of 2" in _progress(app)


def test_the_wizard_sets_flags_from_player_statuses_and_moves_back_and_skips(app_dir, started):
    _clear_saved(app_dir)
    (app_dir / "market" / "market.sqlite3").unlink()  # No roster changes here.
    app = _open("inputs")
    _button(app, _wizard(SLATE_DAY, 0, "SYNTH-03", "skip")).click().run()
    assert not (app_inputs.inputs_dir(app_dir) / "games" / f"{SLATE_DAY}.json").exists()  # Skip saves nothing.

    step = lambda name: _wizard(SLATE_DAY, 1, "SYNTH-04", name)  # noqa: E731
    _status(app, 1, "SYNTH-04", "home", "CHI-2").set_value("Out").run()
    assert app.checkbox(key=step("home_checked")).value  # An exception checks the team's absences.
    app.checkbox(key=step("away_checked")).check().run()  # Checked with nobody out: flag 0.
    app.text_input(key=step("line")).set_value("214.5").run()
    assert "Flag: **1** (1 of 5 core players out)" in _texts(app)
    assert "Flag: **0** (0 of 5 core players out)" in _texts(app)
    _button(app, step("save")).click().run()
    saved = app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-04"]
    assert (saved["home_missing"], saved["home_out"], saved["home_checked"]) == ("1", ["Demo player CHI-2"], True)
    assert (saved["away_missing"], saved["away_out"], saved["line"]) == ("0", [], 214.5)
    assert len(saved["home_players"]) == len(saved["away_players"]) == 8  # Everybody listed is stored.
    assert [row["athlete_name"] for row in saved["home_players"] if row["clicked"]] == ["Demo player CHI-2"]
    assert "Summary of" in " ".join(_progress(app))
    summary = app.dataframe[0].value
    assert list(summary["Game"]) == ["DAL @ DEN", "MIA @ CHI"] and summary["Saved flags"].tolist()[1] == "1 / 0"
    assert summary["Saved exceptions"].tolist()[1] == "Demo player CHI-2 Out; Demo player MIA-7 Out"

    _button(app, f"wizard_import_{SLATE_DAY}").click().run()
    assert [step.operation for step in started[0]["steps"]] == ["market", "q1"]

    _button(app, f"wizard_summary_back_{SLATE_DAY}").click().run()
    again = lambda name: _wizard(SLATE_DAY, 3, "SYNTH-04", name)  # noqa: E731
    assert _status(app, 3, "SYNTH-04", "home", "CHI-2").value == "Out"
    assert app.text_input(key=again("line")).value == "214.5"
    app.checkbox(key=again("home_checked")).uncheck().run()  # Unchecking clears the statuses: the flag is blank.
    assert _status(app, 3, "SYNTH-04", "home", "CHI-2").value == "Available"
    _button(app, again("save")).click().run()
    saved = app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-04"]
    assert saved["home_missing"] is None and saved["away_missing"] == "0"
    assert "home_out" not in saved and "home_players" not in saved

    # The table shows the values the wizard saved, and a flag typed there replaces the statuses.
    app = _table(app)
    shown = app.dataframe[0].value
    assert shown.loc["SYNTH-04", "Total line"] == "214.5" and shown.loc["SYNTH-04", "Away missing"] == "0"
    assert shown.loc["SYNTH-04", "Home missing"] is None
    editor = f"inputs_{SLATE_DAY}_0"
    app.session_state[editor] = {"edited_rows": {1: {"Away missing": "1"}}, "added_rows": [], "deleted_rows": []}
    app.run()
    _button(app, f"save_{SLATE_DAY}").click().run()
    saved = app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-04"]
    assert saved["away_missing"] == "1" and saved["line"] == 214.5
    assert "away_out" not in saved and "away_players" not in saved


def test_the_wizard_takes_closing_lines_from_tipoff_only(app_dir, monkeypatch):
    _clock(monkeypatch, "2026-01-16T03:00:00+00:00")
    day = "2026-01-15"
    app = _open("inputs")
    closing = app.number_input(key=_wizard(day, 0, CLOSED_FIXTURE, "closing_line"))
    assert not closing.disabled and closing.value == 228.0  # The saved correction, not imported yet.
    assert app.text_input(key=_wizard(day, 0, CLOSED_FIXTURE, "line")).disabled  # A past game: closing only.
    assert app.number_input(key=_wizard(SLATE_DAY, 0, "SYNTH-03", "closing_line")).disabled  # Before tipoff.
    closing.set_value(228.5).run()
    _button(app, _wizard(day, 0, CLOSED_FIXTURE, "save")).click().run()
    assert not app.exception and not app.error
    assert app_inputs.load_games(app_dir, day)[CLOSED_FIXTURE]["closing_line"] == 228.5

    _clock(monkeypatch, "2026-01-23T01:00:00+00:00")
    app = _open("inputs")
    app.selectbox(key="inputs_archive_date").select(day).run()
    assert app.number_input(key=_wizard(day, 0, CLOSED_FIXTURE, "closing_line")).disabled
    assert "up to 7 days after tipoff" in _texts(app)


def test_demo_wizard_moves_between_games_but_saves_nothing(tmp_path, monkeypatch):
    folder = tmp_path / "demo"
    write_demo(folder)
    monkeypatch.setenv(DATA_DIR_ENV, str(folder))
    monkeypatch.setenv(DEMO_ENV, "1")
    app = _open("inputs")
    assert _button(app, _wizard(SLATE_DAY, 0, "SYNTH-03", "save")).disabled
    assert _status(app, 0, "SYNTH-03", "home", "DEN-1").disabled
    assert "Flag: **1**, saved in the table" in _texts(app)
    _button(app, _wizard(SLATE_DAY, 0, "SYNTH-03", "skip")).click().run()
    _button(app, _wizard(SLATE_DAY, 1, "SYNTH-04", "skip")).click().run()
    assert _button(app, f"wizard_import_{SLATE_DAY}").disabled
    assert "1 of 2 games have saved values the journal does not hold yet" in _texts(app)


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


def test_settings_save_the_injury_report_link(app_dir):
    app = _open("settings")
    link = app.text_input(key="setting_app_injury_report_url_0")
    link.set_value("http://example.org")
    next(button for button in app.button if button.label == "Save link").click().run()
    assert "https:// address" in "\n".join(str(error.value) for error in app.error)
    app.text_input(key="setting_app_injury_report_url_0").set_value("https://example.org/injuries")
    next(button for button in app.button if button.label == "Save link").click().run()
    assert app_inputs.load_settings(app_dir)["app"]["injury_report_url"] == "https://example.org/injuries"
    app = _open("inputs")
    assert {element.proto.url for element in app.get("link_button")} == {"https://example.org/injuries"}  # Every team of the Demo is checked.


def test_settings_keep_an_emptied_link_for_checking_by_hand(app_dir):
    app = _open("settings")
    first, second = (app.text_input(key=f"setting_app_hand_link_{number}_0") for number in (1, 2))
    assert first.value == "https://www.espn.com/nba/team/injuries/_/name/{team}" and second.value == "https://www.sofascore.com/"
    second.set_value("")
    next(button for button in app.button if button.label == "Save link").click().run()
    saved = app_inputs.load_settings(app_dir)
    assert (saved["app"]["hand_link_1"], saved["app"]["hand_link_2"]) == (None, "")
    assert app_inputs.hand_links(saved, "GSW") == [("espn.com", "https://www.espn.com/nba/team/injuries/_/name/gs")]
    assert app.text_input(key="setting_app_hand_link_2_1").value == ""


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


def _preview(monkeypatch, found, **options):
    """What the step of 12 reads: a check without the model registry."""
    check = TrainingCheck(training_span(found), **options)
    monkeypatch.setattr(ui, "training_preview", lambda current: (check, ""))
    return check


GAME = Game("g1", 2027, date(2026, 12, 1), "BOS", "PHI", 110, 100)


def test_the_step_of_a_training_names_a_rolling_window_and_settings_says_whom_it_shapes(app_dir, started, monkeypatch):
    _preview(monkeypatch, LearningGames([GAME], [], [], {}))
    for window, shown in ((None, False), ("Expanding", False), ("Rolling", True)):
        settings = app_inputs.load_settings(app_dir)
        app_inputs.save_settings(app_dir, {**settings, "training": {"window": window, "rolling_seasons": 3}})
        app = _open("operations")
        _button(app, "open_train-ensemble").click().run()
        assert ("Rolling, 3 seasons. This training follows it too" in _texts(app)) == shown
    assert "also shapes **12 Train Ensemble Candidate**" in _texts(_open("settings"))


def test_the_step_of_a_training_shows_the_last_date_and_asks_to_confirm_what_is_left_out(app_dir, started, monkeypatch):
    _preview(monkeypatch, LearningGames([GAME], [], [], {}))
    app = _open("operations")
    _button(app, "open_train-ensemble").click().run()
    assert "Training data through 2026-12-01" in _texts(app) and SEASON_RULE in _texts(app)
    assert not _button(app, "dialog_start_train-ensemble").disabled

    late = replace(GAME, game_id="late", game_date=date(2026, 12, 3))
    check = _preview(monkeypatch, LearningGames(
        [GAME], [late], [(date(2026, 12, 2), "NYK @ BOS (2026-12-02): no accepted final score")], {}))
    app = _open("operations")
    _button(app, "open_train-ensemble").click().run()
    for text in ("NYK @ BOS (2026-12-02): no accepted final score", "PHI @ BOS (2026-12-03)"):
        assert text in _texts(app)
    assert _button(app, "dialog_start_train-ensemble").disabled
    app.checkbox(key=f"dialog_accept_{check.code}").check().run()
    _button(app, "dialog_start_train-ensemble").click().run()
    step = started[-1]["steps"][0]
    assert step.request["values"] == {"recipe": "five", "accept": check.code}
    assert app_inputs.request_errors(app_dir, {"format": 1, **step.request}) == []


def test_the_step_of_a_training_refuses_a_second_verdict_and_needs_a_reason_to_replace(app_dir, started, monkeypatch):
    _preview(monkeypatch, LearningGames([GAME], [], [], {}), refused="It already has the verdict of this season")
    app = _open("operations")
    _button(app, "open_train-ensemble").click().run()
    assert "already has the verdict" in _texts(app) and _button(app, "dialog_start_train-ensemble").disabled

    check = _preview(monkeypatch, LearningGames([GAME], [], [], {}), replaces="It has no verdict yet", technical=True)
    app = _open("operations")
    _button(app, "open_train-ensemble").click().run()
    assert "It has no verdict yet" in _texts(app) and _button(app, "dialog_start_train-ensemble").disabled
    assert "technical reason below" in _texts(app) and not app.checkbox  # Nothing to tick before the reason.
    app.text_area(key="dialog_reason_train-ensemble").set_value("Its file was damaged").run()
    assert _button(app, "dialog_start_train-ensemble").disabled
    app.checkbox(key=f"dialog_accept_{check.code}").check().run()
    _button(app, "dialog_start_train-ensemble").click().run()
    assert started[-1]["steps"][0].request["values"] == {
        "recipe": "five", "accept": check.code, "reason": "Its file was damaged"}

    check = _preview(monkeypatch, LearningGames([GAME], [], [], {}), replaces="The one of last season is still counting")
    app = _open("operations")
    _button(app, "open_train-ensemble").click().run()
    assert "technical reason below" not in _texts(app) and _button(app, "dialog_start_train-ensemble").disabled
    app.checkbox(key=f"dialog_accept_{check.code}").check().run()
    _button(app, "dialog_start_train-ensemble").click().run()
    assert started[-1]["steps"][0].request["values"] == {"recipe": "five", "accept": check.code}


def test_the_step_of_the_q1_fit_shows_the_corrected_games_it_stopped_with(app_dir, started):
    app = _open("operations")
    _button(app, "open_fit-q1").click().run()
    assert "Results were corrected" not in _texts(app)
    _button(app, "dialog_start_fit-q1").click().run()
    assert started[-1]["steps"][0].request is None

    path = app_dir / "exports" / "current" / app_inputs.CONFIRMATION_FILE
    path.write_text(json.dumps({"format": 1, "operation": "fit-q1", "code": "0123abcd",
                                "lines": ["PHI @ BOS (2026-12-01), 100-110 at the training, 100-112 now"]}), "utf-8")
    app = _open("operations")
    _button(app, "open_fit-q1").click().run()
    assert "100-110 at the training, 100-112 now" in _texts(app)
    app.checkbox(key="dialog_accept_0123abcd").check().run()
    _button(app, "dialog_start_fit-q1").click().run()
    assert started[-1]["steps"][0].request == {"operation": "fit-q1", "values": {"accept": "0123abcd"}}


def test_a_new_ensemble_has_five_members_unless_four_are_chosen(app_dir, started):
    app = _open("operations")
    _button(app, "open_train-ensemble").click().run()
    assert app.radio(key="dialog_recipe").value == "five" and notes.RECIPE_TEXT in _texts(app)
    _button(app, "dialog_start_train-ensemble").click().run()
    assert started[-1]["steps"][0].request == {"operation": "train-ensemble", "values": {"recipe": "five"}}
    app = _open("operations")
    _button(app, "open_train-ensemble").click().run()
    app.radio(key="dialog_recipe").set_value("four").run()
    app.text_area(key="dialog_reason_train-ensemble").set_value("M5b has a problem").run()
    _button(app, "dialog_start_train-ensemble").click().run()
    assert started[-1]["steps"][0].request["values"] == {"recipe": "four", "reason": "M5b has a problem"}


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


def _workbook_source(app_dir):
    path = app_inputs.inputs_dir(app_dir) / app_inputs.SOURCE_FILE
    path.write_text(json.dumps({"format": 1, "input_source": "workbook"}), encoding="utf-8")


def test_the_switch_to_the_app_is_one_button_and_keeps_the_saved_settings(app_dir):
    _workbook_source(app_dir)
    before = (app_inputs.inputs_dir(app_dir) / app_inputs.SETTINGS_FILE).read_bytes()
    app = _open("status")
    assert "No operation runs until you switch" in _texts(app)
    assert app_inputs.input_source(app_dir) == app_inputs.WORKBOOK  # Opening the page switches nothing.
    _button(app, "switch_to_app").click().run()
    assert not app.exception and app_inputs.input_source(app_dir) == app_inputs.APP
    assert (app_inputs.inputs_dir(app_dir) / app_inputs.SETTINGS_FILE).read_bytes() == before
    app.run()
    assert not [button for button in app.button if (button.key or "").startswith("switch")]


def test_the_switch_without_saved_settings_warns_that_they_start_from_defaults(app_dir):
    _workbook_source(app_dir)
    (app_inputs.inputs_dir(app_dir) / app_inputs.SETTINGS_FILE).unlink()
    app = _open("status")
    assert "every value will use its default" in _texts(app)
    _button(app, "switch_to_app").click().run()
    assert app_inputs.input_source(app_dir) == app_inputs.APP
    assert not (app_inputs.inputs_dir(app_dir) / app_inputs.SETTINGS_FILE).exists()


def test_what_an_interrupted_run_left_is_shown_and_never_deleted(app_dir):
    folder = app_dir.parent / "outputs" / ".excel-0123"
    folder.mkdir(parents=True)
    (folder / "previous.xlsx").write_bytes(b"kept")
    temporary = app_inputs.exports_dir(app_dir) / "daily_forecasts.csv.x.tmp"
    temporary.write_text("half", encoding="utf-8")
    os.utime(temporary, (0, 0))
    for page in ("status", "operations"):
        app = _open(page)
        texts = _texts(app)
        assert "previous.xlsx" in texts and "daily_forecasts.csv.x.tmp" in texts
        assert "Nothing is deleted automatically" in texts
        assert not [button for button in app.button if "delete" in button.label.lower()]
    assert (folder / "previous.xlsx").read_bytes() == b"kept" and temporary.is_file()
    assert not _button(app, "direct_backup").disabled


# --- Current dates and the archive ----------------------------------------------------------------------------------

NEWEST, OLDER = "2026-01-15", "2026-01-13"  # Archive dates at the time of the data set.


def _tabs(app: AppTest) -> list[str]:
    return [tab.label for tab in app.tabs]


def _priced(app_dir, *games: tuple[str, str]) -> None:
    """Add priced games to the closing listing: a fixture ID and its NBA date, tipped off at 00:30 UTC the next day."""
    path = app_inputs.exports_dir(app_dir) / "closing_fixtures.csv"
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        rows, columns = list(reader), reader.fieldnames
    for fixture, day in games:
        following = f"{day[:8]}{int(day[8:]) + 1:02d}"
        rows.append({"fixture_id": fixture, "game_date": day, "away_team_id": "NYK", "home_team_id": "MIA",
                     "tipoff_utc": f"{following}T00:30:00+00:00", "tipoff_pl": f"{following}T01:30:00",
                     "total_line": "220.5", "total_side": "OVER", "status": "No closing line stored"})
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, columns, restval="")
        writer.writeheader()
        writer.writerows(rows)


def test_inputs_opens_on_the_default_date_with_the_older_dates_in_the_archive(app_dir):
    _priced(app_dir, ("SYNTH-90", OLDER))
    app = _open("inputs")
    assert _tabs(app) == [f"{SLATE_DAY} (today)", "Archive", ROSTER]
    archive = app.selectbox(key="inputs_archive_date")
    assert archive.options == [NEWEST, OLDER] and archive.value == NEWEST
    assert "Games are out of date" not in [str(warning.proto.title) for warning in app.warning]


def test_inputs_puts_the_next_slate_first_once_every_game_of_today_started(app_dir, monkeypatch):
    _priced(app_dir, ("SYNTH-91", "2026-01-18"))
    assert _tabs(_open("inputs")) == [f"{SLATE_DAY} (today)", "2026-01-18 (tomorrow)", "Archive", ROSTER]
    _clock(monkeypatch, "2026-01-18T02:00:00+00:00")
    assert _tabs(_open("inputs")) == ["2026-01-18 (tomorrow)", f"{SLATE_DAY} (today)", "Archive", ROSTER]


def test_inputs_with_only_past_dates_opens_the_archive_and_asks_for_daily_update(app_dir, monkeypatch):
    _clock(monkeypatch, "2026-01-19T18:00:00+00:00")
    app = _open("inputs")
    assert _tabs(app) == ["Archive", ROSTER]
    assert app.selectbox(key="inputs_archive_date").value == SLATE_DAY
    assert "The next ones are on **2026-01-19** (9 games). Daily Update can list them now." in _texts(app)


def test_the_archive_counts_priced_games_without_a_closing_line(app_dir):
    assert "No priced game in the archive is missing a closing line." in _texts(_open("inputs"))
    # The 9 January game is listed, but its seven days are over.
    _priced(app_dir, ("SYNTH-90", OLDER), ("SYNTH-92", OLDER), ("SYNTH-93", NEWEST), ("SYNTH-94", "2026-01-09"))
    app = _open("inputs")
    assert f"3 priced games in the archive still without a closing line: {NEWEST} (1), {OLDER} (2)." in _texts(app)
    app.selectbox(key="inputs_archive_date").select(OLDER).run()
    app.number_input(key=_wizard(OLDER, 0, "SYNTH-90", "closing_line")).set_value(221.5).run()
    _button(app, _wizard(OLDER, 0, "SYNTH-90", "save")).click().run()
    assert f"2 priced games in the archive still without a closing line: {NEWEST} (1), {OLDER} (1)." in _texts(app)
    assert _tabs(app) == [f"{SLATE_DAY} (today)", "Archive", ROSTER]  # The labels stay, so the open tab stays open.


@pytest.mark.parametrize("mode", ["Game by game", "Table"])
def test_a_closing_line_saved_from_the_archive_goes_to_its_own_date(app_dir, mode):
    _priced(app_dir, ("SYNTH-90", OLDER), ("SYNTH-92", OLDER))
    games = app_inputs.inputs_dir(app_dir) / "games"
    before = {path.name: path.read_bytes() for path in games.iterdir()}
    app = _open("inputs")
    app.selectbox(key="inputs_archive_date").select(OLDER).run()
    if mode == "Table":
        _table(app, OLDER)
        app.session_state[f"inputs_{OLDER}_0"] = {"edited_rows": {1: {"Closing total": 222.5}}, "added_rows": [],
                                                  "deleted_rows": []}
        app.run()
        _button(app, f"save_{OLDER}").click().run()
    else:
        _button(app, _wizard(OLDER, 0, "SYNTH-90", "skip")).click().run()
        app.number_input(key=_wizard(OLDER, 1, "SYNTH-92", "closing_line")).set_value(222.5).run()
        _button(app, _wizard(OLDER, 1, "SYNTH-92", "save")).click().run()
    assert not app.exception and not app.error
    saved = app_inputs.load_games(app_dir, OLDER)
    assert {key: row["closing_line"] for key, row in saved.items()} == {"SYNTH-92": 222.5}
    assert app.selectbox(key="inputs_archive_date").value == OLDER
    assert {path.name: path.read_bytes() for path in games.iterdir() if path.name != f"{OLDER}.json"} == before


@pytest.mark.parametrize("mode", ["Game by game", "Table"])
def test_unsaved_archive_values_hold_the_date_until_saved_or_discarded(app_dir, mode):
    _priced(app_dir, ("SYNTH-90", OLDER))
    before = app_inputs.load_games(app_dir, NEWEST)

    def edit(version: int) -> None:
        if mode == "Table":
            app.session_state[f"inputs_{NEWEST}_{version}"] = {"edited_rows": {0: {"Closing total": 229.5}},
                                                               "added_rows": [], "deleted_rows": []}
        else:
            app.number_input(key=_wizard(NEWEST, version, CLOSED_FIXTURE, "closing_line")).set_value(229.5)
        app.run()
        app.selectbox(key="inputs_archive_date").select(OLDER).run()
        assert not app.exception

    def held() -> bool:
        return "inputs_archive_discard" in [button.key for button in app.button]

    app = _open("inputs")
    if mode == "Table":
        _table(app, NEWEST)
    edit(0)
    assert held() and app.selectbox(key="inputs_archive_date").value == NEWEST
    assert f"{NEWEST} has values you have not saved" in _texts(app)
    assert app_inputs.load_games(app_dir, NEWEST) == before

    _button(app, "inputs_archive_discard").click().run()
    assert not app.exception and not held() and app.selectbox(key="inputs_archive_date").value == OLDER
    app.selectbox(key="inputs_archive_date").select(NEWEST).run()
    assert not held() and app_inputs.load_games(app_dir, NEWEST) == before

    edit(1)
    assert held()
    _button(app, f"save_{NEWEST}" if mode == "Table" else _wizard(NEWEST, 1, CLOSED_FIXTURE, "save")).click().run()
    assert not app.exception and not held()
    assert app_inputs.load_games(app_dir, NEWEST)[CLOSED_FIXTURE]["closing_line"] == 229.5
    app.selectbox(key="inputs_archive_date").select(OLDER).run()
    assert not held() and app.selectbox(key="inputs_archive_date").value == OLDER


def test_player_statuses_count_as_unsaved_when_a_date_moves_to_the_archive(app_dir, monkeypatch):
    app = _open("inputs")
    _status(app, 0, "SYNTH-03", "home", "DEN-2").set_value("Out").run()
    _clock(monkeypatch, "2026-01-18T18:00:00+00:00")  # The slate is over; its unsaved step is kept open.
    app.run()
    assert _tabs(app) == ["Archive", ROSTER] and app.selectbox(key="inputs_archive_date").value == SLATE_DAY
    assert _status(app, 0, "SYNTH-03", "home", "DEN-2").value == "Out"
    assert f"{SLATE_DAY} has values you have not saved" in _texts(app)


def test_results_list_the_newest_date_first_and_save_each_score_to_its_game(app_dir):
    path = app_inputs.exports_dir(app_dir) / "results_queue.csv"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("False", "True"), encoding="utf-8")  # Every game can take a manual score.
    app = _open("results")
    shown = app.dataframe[0].value
    assert list(shown["NBA date"]) == [SLATE_DAY, SLATE_DAY, NEWEST, NEWEST]
    typed = {game: (100 + index, 90 + index) for index, game in enumerate(shown["Game"])}
    app.session_state["results_0"] = {"edited_rows": {
        index: {"Home score": typed[game][0], "Away score": typed[game][1]}
        for index, game in enumerate(shown["Game"])}, "added_rows": [], "deleted_rows": []}
    app.run()
    next(button for button in app.button if button.label == "Save").click().run()
    assert not app.exception and not app.error
    saved = app_inputs.load_results(app_dir).values()
    assert {f"{row['away_team_id']} @ {row['home_team_id']}": (row["home_score"], row["away_score"])
            for row in saved} == typed


def test_results_name_a_waiting_game_and_take_its_score_once_six_hours_have_passed(app_dir, monkeypatch):
    path = app_inputs.exports_dir(app_dir) / "results_queue.csv"
    with path.open(encoding="utf-8", newline="") as stream:
        header, *rows = csv.reader(stream)
    typed = app_inputs.load_results(app_dir)
    waiting, off, *_ = (row for row in (dict(zip(header, row, strict=True)) for row in rows)
                        if row["fixture_key"] not in typed)
    for row in (waiting, off):
        row.update(actual_home_score="", actual_away_score="", result_source="", conflict_id="", can_report="False",
                   result_status="not_eligible", fixture_state="in_progress", report_opens_utc="2026-01-17T06:00:00+00:00")
    off.update(fixture_state="postponed", report_opens_utc="")
    write_csv(path, header, [waiting, off])
    name = f"{waiting['away_team_id']} @ {waiting['home_team_id']} ({waiting['game_date']})"

    _clock(monkeypatch, "2026-01-17T05:59:00+00:00")
    app = _open("results")
    assert not app.exception and not app.dataframe
    assert f"{name}: a score can be typed from 2026-01-17 06:00 UTC" in _texts(app)
    assert off["home_team_id"] not in _texts(app)  # A game that was called off waits for nothing.

    _clock(monkeypatch, "2026-01-17T06:00:00+00:00")  # Nothing ran in between: the page goes by the clock.
    app = _open("results")
    assert list(app.dataframe[0].value["NBA date"]) == [waiting["game_date"]]
    assert list(app.dataframe[0].value["Status"]) == ["awaiting_result"]
    assert f"{name}, listed as in progress" in _texts(app) and "played to its end" in _texts(app)


def test_data_status_lists_the_games_an_update_names(app_dir):
    path = app_inputs.exports_dir(app_dir) / "control_status.csv"
    path.write_text(path.read_text(encoding="utf-8") + 'Games To Check,"PHI @ BOS (2026-01-16) is missing"\n', encoding="utf-8")
    app = _open("status")
    assert "PHI @ BOS (2026-01-16) is missing" in app.dataframe[0].value["Value"].tolist()


def test_a_saved_notice_does_not_move_the_tabs(app_dir):
    """The browser rebuilds the tabs, and opens the first one, when an element is added above them."""
    def above(app: AppTest) -> int:
        blocks = list(app.main.children.values())
        return next(index for index, block in enumerate(blocks) if block.type == "tab_container")

    app = _open("inputs")
    before = above(app)
    _button(app, _wizard(NEWEST, 0, CLOSED_FIXTURE, "save")).click().run()
    assert "Import now records it in the journal" in "".join(str(element.value) for element in app.success)
    assert above(app) == before


def test_an_unsaved_score_never_moves_to_another_game_when_the_queue_changes(app_dir):
    path = app_inputs.exports_dir(app_dir) / "results_queue.csv"
    header, first, second, *_ = path.read_text(encoding="utf-8").replace("False", "True").splitlines()
    path.write_text("\n".join([header, first, second]) + "\n", encoding="utf-8")
    app = _open("results")
    assert list(app.dataframe[0].value["Game"]) == ["NYK @ BOS", "GSW @ LAL"]
    app.session_state["results_0"] = {"edited_rows": {1: {"Home score": 120, "Away score": 101}}, "added_rows": [],
                                      "deleted_rows": []}
    app.run()
    assert not next(button for button in app.button if button.label == "Save").disabled
    # A run settles GSW @ LAL and lists a newer game: as many rows as before, other games.
    newer = second.replace("GSW", "MIA").replace("LAL", "CHI").replace("SYNTH-02", "SYNTH-04").replace(
        NEWEST, SLATE_DAY).replace("2026-01-16", "2026-01-18")
    path.write_text("\n".join([header, first, newer]) + "\n", encoding="utf-8")
    app.run()
    shown = app.dataframe[0].value
    assert list(shown["Game"]) == ["MIA @ CHI", "NYK @ BOS"]
    assert list(shown["Home score"].fillna(0)) == [0, 112]  # NYK @ BOS keeps its own saved score.
    assert next(button for button in app.button if button.label == "Save").disabled  # The typed row is gone.


# --- Rows of other games, what the journal holds, and rows saved in another tab -------------------------------------


def _export(app_dir, name: str, *rows: dict, key: str = "fixture_id") -> None:
    """Add rows to an export, first removing the present rows of the same games."""
    path = app_inputs.exports_dir(app_dir) / name
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        present, columns = list(reader), reader.fieldnames
    games = {row[key] for row in rows}
    write_csv(path, columns, [*(row for row in present if row[key] not in games), *rows])


def _priced_game(fixture: str, day: str) -> dict:
    return {"fixture_id": fixture, "game_date": day, "away_team_id": "NYK", "home_team_id": "MIA"}


def _save_file(app_dir, day: str, *rows: dict) -> None:
    app_inputs.write_json(app_inputs.inputs_dir(app_dir) / "games" / f"{day}.json", {
        "format": 1, "game_date": day, "saved_at_utc": AS_OF, "games": [{"saved_at_utc": AS_OF, **row} for row in rows]})


def _edit(app: AppTest, day: str, version: int, *edits: dict) -> None:
    """Type into the table: one mapping of column to value per row, None for an untouched row."""
    app.session_state[f"inputs_{day}_{version}"] = {
        "edited_rows": {index: values for index, values in enumerate(edits) if values}, "added_rows": [],
        "deleted_rows": []}
    app.run()


@pytest.mark.parametrize("mode", ["Game by game", "Table"])
def test_a_game_no_longer_listed_neither_stops_a_closing_line_nor_changes(app_dir, mode):
    """N8, as it was found: a saved row of a game that has left the listing refused every save of the date."""
    _priced(app_dir, ("SYNTH-90", OLDER))
    gone = {**_priced_game("SYNTH-97", OLDER), "away_team_id": "UTA", "line": 219.5, "home_missing": "1",
            "home_checked": True, "home_out": ["Player A"], "closing_line": 220.5, "saved_at_utc": AS_OF}
    _save_file(app_dir, OLDER, gone)
    app = _open("inputs")
    app.selectbox(key="inputs_archive_date").select(OLDER).run()
    if mode == "Table":
        _table(app, OLDER)
        _edit(app, OLDER, 0, {"Closing total": 222.5})
        _button(app, f"save_{OLDER}").click().run()
    else:
        app.number_input(key=_wizard(OLDER, 0, "SYNTH-90", "closing_line")).set_value(222.5).run()
        _button(app, _wizard(OLDER, 0, "SYNTH-90", "save")).click().run()
    assert not app.exception and not app.error
    saved = app_inputs.load_games(app_dir, OLDER)
    assert saved["SYNTH-90"]["closing_line"] == 222.5 and saved["SYNTH-97"] == gone


def test_the_table_checks_only_the_games_it_changed(app_dir):
    """A saved row that would be refused today, here a line on no half point, belongs to its own game."""
    first, second = (app_inputs.load_games(app_dir, SLATE_DAY)[key] for key in ("SYNTH-03", "SYNTH-04"))
    second = {**second, "line": 214.3}
    _save_file(app_dir, SLATE_DAY, first, second)
    app = _table(_open("inputs"))
    _edit(app, SLATE_DAY, 0, {"Total line": 230.5})
    _button(app, f"save_{SLATE_DAY}").click().run()
    assert not app.exception and not app.error
    saved = app_inputs.load_games(app_dir, SLATE_DAY)
    assert saved["SYNTH-03"]["line"] == 230.5 and saved["SYNTH-04"] == second


def _titles(app: AppTest) -> str:
    return "\n".join(str(item.proto.title) for item in (*app.info, *app.warning))


def _standing(app_dir, mode: str, day: str, fixture: str) -> tuple[AppTest, str]:
    """Open a date at one game, and everything its page says."""
    app = _open("inputs")
    if day != SLATE_DAY:
        app.selectbox(key="inputs_archive_date").select(day).run()
    if mode == "Table":
        _table(app, day)
        return app, "\n".join((_titles(app), _texts(app), app.dataframe[0].value.loc[fixture].to_string()))
    while not any(fixture in (button.key or "") for button in app.button):
        next(button for button in app.button if (button.key or "").endswith("_skip") and day in button.key).click().run()
    return app, _texts(app)


@pytest.mark.parametrize("mode", ["Game by game", "Table"])
def test_a_past_date_is_compared_with_the_journal(app_dir, mode):
    """N39: from the next day on a game is not in today's listing, but the journal holds its line and Q1 inputs."""
    _priced(app_dir, ("SYNTH-90", OLDER), ("SYNTH-92", OLDER))
    imported, missed = (_priced_game(key, OLDER) for key in ("SYNTH-90", "SYNTH-92"))
    _save_file(app_dir, OLDER,
               {**imported, "line": 220.5, "home_missing": "1", "away_missing": "0", "total_line": 55.5},
               {**missed, "line": 218.5})
    _export(app_dir, "market_journal.csv", {**imported, "revision": 1, "late": "No", "line": 220.5, "tier": "PASS"})
    _export(app_dir, "q1_journal.csv", {**imported, "revision": 1, "late": "No", "home_missing": "1",
                                        "away_missing": "0", "total_line": 55.5})
    app, text = _standing(app_dir, mode, OLDER, "SYNTH-90")
    assert "Saved but not imported yet" not in _titles(app) and "not imported yet: line 220.5" not in text
    if mode == "Table":
        row = app.dataframe[0].value.loc["SYNTH-90"]
        assert (row["Not imported yet"], row["Stored line"], row["Stored flags"]) == ("", 220.5, "1 / 0")
    # The other game was never imported, and an import can no longer take it: the page does not send you there.
    app, text = _standing(app_dir, mode, OLDER, "SYNTH-92")
    assert "line 218.5" in text and "can no longer be imported" in text
    # A journal row of another date is another entry (N19).
    _export(app_dir, "market_journal.csv", {**imported, "game_date": NEWEST, "revision": 1, "late": "No", "line": 220.5})
    assert "line 220.5" in _standing(app_dir, mode, OLDER, "SYNTH-90")[1]


@pytest.mark.parametrize("mode", ["Game by game", "Table"])
def test_a_line_stored_after_tipoff_says_that_it_is_late(app_dir, monkeypatch, mode):
    """N17: the import has stored it, so it is not waiting; the line stored in time keeps counting."""
    game = {key: app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-03"][key] for key in app_inputs.IDENTITY}
    _save_file(app_dir, SLATE_DAY, {**game, "line": 226.5, "total_line": 58.5, "home_missing": "1", "away_missing": "0"})
    _export(app_dir, "market_journal.csv", {**game, "revision": 2, "late": "Yes", "line": 226.5, "tier": "PASS"},
            {**game, "revision": 1, "late": "No", "line": 224.5, "tier": "A"})
    _export(app_dir, "q1_journal.csv",
            {**game, "revision": 2, "late": "Yes", "home_missing": "1", "away_missing": "0", "total_line": 58.5},
            {**game, "revision": 1, "late": "No", "home_missing": "1", "away_missing": "0"})
    _clock(monkeypatch, "2026-01-18T03:30:00+00:00")  # After the tipoff.
    app, text = _standing(app_dir, mode, SLATE_DAY, "SYNTH-03")
    assert "Saved but not imported yet" not in _titles(app) and "not imported yet: line" not in text
    assert "after tipoff" in text and "line 226.5" in text and "Q1 total 58.5" in text and "not count" in text
    assert "flag 1" not in text  # The flags were stored in time.


def _other_tab(app_dir, **values) -> None:
    row = {key: value for key, value in app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-03"].items()
           if key != "saved_at_utc"}
    app_inputs.save_game(app_dir, SLATE_DAY, {**row, **values})


def _type(app: AppTest, mode: str, version: int, line: float) -> None:
    if mode == "Table":
        _edit(app, SLATE_DAY, version, {"Total line": line})
    else:
        app.text_input(key=_wizard(SLATE_DAY, version, "SYNTH-03", "line")).set_value(str(line)).run()


def _press_save(app: AppTest, mode: str, version: int) -> None:
    key = f"save_{SLATE_DAY}" if mode == "Table" else _wizard(SLATE_DAY, version, "SYNTH-03", "save")
    _button(app, key).click().run()
    assert not app.exception, [error.value for error in app.exception]


def _both_versions(app: AppTest) -> dict:
    table = next(item.value for item in app.dataframe if "On this page" in item.value.columns)
    return {row["Value"]: (row["Saved now"], row["On this page"]) for _, row in table.iterrows()}


@pytest.mark.parametrize("choice", ["saved", "page"])
@pytest.mark.parametrize("mode", ["Game by game", "Table"])
def test_a_game_saved_in_another_tab_is_refused_with_both_versions(app_dir, mode, choice):
    """N20: the older tab used to erase the newer line without a word."""
    app = _open("inputs")
    if mode == "Table":
        _table(app)
    _other_tab(app_dir, line=227.5)
    path = app_inputs.inputs_dir(app_dir) / "games" / f"{SLATE_DAY}.json"
    before = path.read_bytes()
    _type(app, mode, 0, 223.5)
    _press_save(app, mode, 0)
    assert path.read_bytes() == before  # Refused.
    assert _both_versions(app)["Total line"] == ("227.5", "223.5")
    assert "DAL @ DEN: saved again since you opened it" in _titles(app)
    app.run()  # Both stay until one is chosen.
    assert _both_versions(app)["Total line"] == ("227.5", "223.5") and path.read_bytes() == before
    _button(app, f"versions_{SLATE_DAY}_{choice}").click().run()
    assert not app.exception and not app.error
    assert not any("On this page" in item.value.columns for item in app.dataframe)
    assert app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-03"]["line"] == (227.5 if choice == "saved" else 223.5)
    if choice == "saved":
        shown = (app.dataframe[0].value.loc["SYNTH-03", "Total line"] if mode == "Table"
                 else app.text_input(key=_wizard(SLATE_DAY, 1, "SYNTH-03", "line")).value)
        assert shown == "227.5"


@pytest.mark.parametrize("mode", ["Game by game", "Table"])
def test_a_third_version_is_shown_before_it_can_be_replaced(app_dir, mode):
    app = _open("inputs")
    if mode == "Table":
        _table(app)
    _other_tab(app_dir, line=227.5)
    _type(app, mode, 0, 223.5)
    assert _both_versions(app)["Total line"] == ("227.5", "223.5")
    _other_tab(app_dir, line=228.5)
    _button(app, f"versions_{SLATE_DAY}_page").click().run()
    assert app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-03"]["line"] == 228.5
    assert _both_versions(app)["Total line"] == ("228.5", "223.5")


@pytest.mark.parametrize("mode", ["Game by game", "Table"])
def test_a_page_without_typed_values_shows_what_another_tab_saved(app_dir, mode):
    app = _open("inputs")
    if mode == "Table":
        _table(app)
    _other_tab(app_dir, line=227.5)
    app.run()
    assert not app.exception and not any("On this page" in item.value.columns for item in app.dataframe)
    if mode == "Table":
        assert app.dataframe[0].value.loc["SYNTH-03", "Total line"] == "227.5"
        _type(app, mode, 0, 223.5)
        _press_save(app, mode, 0)
    else:
        assert app.text_input(key=_wizard(SLATE_DAY, 1, "SYNTH-03", "line")).value == "227.5"
        _type(app, mode, 1, 223.5)
        _press_save(app, mode, 1)
    assert app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-03"]["line"] == 223.5


def test_the_table_saves_the_other_games_when_the_saved_version_of_one_is_kept(app_dir):
    app = _table(_open("inputs"))
    _other_tab(app_dir, line=227.5)
    _edit(app, SLATE_DAY, 0, {"Total line": 223.5}, {"Total line": 215.5})
    _press_save(app, "Table", 0)
    assert app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-04"]["line"] != 215.5
    _button(app, f"versions_{SLATE_DAY}_saved").click().run()
    saved = app_inputs.load_games(app_dir, SLATE_DAY)
    assert (saved["SYNTH-03"]["line"], saved["SYNTH-04"]["line"]) == (227.5, 215.5)


def test_the_ticked_names_of_both_versions_are_shown(app_dir):
    app = _open("inputs")
    _other_tab(app_dir, home_missing=None, home_checked=True, home_out=["Demo player DEN-1", "Demo player DEN-3"])
    _status(app, 0, "SYNTH-03", "home", "DEN-2").set_value("Out").run()
    assert _both_versions(app)["Home missing"] == ("2+ (Demo player DEN-1, Demo player DEN-3)",
                                                   "1 (Demo player DEN-2 Out, Demo player DEN-8 Out)")


@pytest.mark.parametrize("choice", ["saved", "page"])
def test_a_score_saved_in_another_tab_is_refused_with_both_versions(app_dir, choice):
    app = _open("results")
    key = app.dataframe[0].value.index[0]
    row = app_inputs.load_results(app_dir)[key]
    app_inputs.save_results(app_dir, [{**row, "home_score": 131, "away_score": 99}])
    path = app_inputs.inputs_dir(app_dir) / app_inputs.RESULTS_FILE
    before = path.read_bytes()
    app.session_state["results_0"] = {"edited_rows": {0: {"Home score": 128, "Away score": 97}}, "added_rows": [],
                                      "deleted_rows": []}
    app.run()
    next(button for button in app.button if button.label == "Save").click().run()
    assert not app.exception and path.read_bytes() == before
    assert _both_versions(app)["Home–away"] == ("131–99", "128–97")
    _button(app, f"versions_results_{choice}").click().run()
    assert not app.exception and not app.error
    assert app_inputs.load_results(app_dir)[key]["home_score"] == (131 if choice == "saved" else 128)


def _click_statuses(app: AppTest, mode: str, statuses: dict[tuple[str, str], str]) -> None:
    """Set the statuses of listed players of SYNTH-03 in one of the two entry modes."""
    if mode == "Table":
        frame = next(item.value for item in app.dataframe if "Minutes or absence" in item.value.columns)
        places = {key: place for place, key in enumerate(frame.index)}
        app.session_state[f"inputs_players_{SLATE_DAY}_0_SYNTH-03"] = {
            "edited_rows": {places[f"SYNTH-03|{side}|demo-{player}"]: {"Status": status}
                            for (side, player), status in statuses.items()}, "added_rows": [], "deleted_rows": []}
        app.run()
    else:
        for (side, player), status in statuses.items():
            _status(app, 0, "SYNTH-03", side, player).set_value(status).run()


@pytest.mark.parametrize("mode", ["Game by game", "Table"])
def test_both_modes_save_the_same_statuses_and_show_the_open_cases(app_dir, mode):
    _clear_saved(app_dir)
    app = _open("inputs")
    if mode == "Table":
        _table(app)
    texts = _texts(app)
    assert "GTD, Doubtful and Questionable all mean Uncertain" in texts and "Probable counts as Available" in texts
    assert "Only the core five change the Q1 forecast" in texts and "open case" not in _titles(app)
    _click_statuses(app, mode, {("home", "DEN-1"): "Out", ("home", "DEN-2"): "Uncertain", ("home", "DEN-7"): "Out"})
    assert not app.exception
    assert "2 open cases" in _titles(app)
    assert "Demo player DEN-2 plays: flags 1 / – (main case, stored)" in _texts(app)
    assert "Demo player DEN-2 out: flags 2+ / –" in _texts(app)
    _press_save(app, mode, 0)
    assert not app.exception and not app.error
    saved = app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-03"]
    assert (saved["home_missing"], saved["home_out"], saved["home_checked"]) == ("1", ["Demo player DEN-1"], True)
    assert {row["athlete_name"]: row["status"] for row in saved["home_players"] if row["clicked"]} == {
        "Demo player DEN-1": "Out", "Demo player DEN-2": "Uncertain", "Demo player DEN-7": "Out"}
    assert len(saved["home_players"]) == 8 and "away_players" not in saved and saved.get("away_missing") is None


@pytest.mark.parametrize("mode", ["Game by game", "Table"])
def test_a_first_game_back_is_announced_and_never_moves_the_flag(app_dir, mode):
    _clear_saved(app_dir)
    app = _open("inputs")
    if mode == "Table":
        _table(app)
    assert "24 games missed" in _texts(app) or mode == "Table"
    _click_statuses(app, mode, {("away", "DAL-9"): "Available"})
    assert "first game back" in _titles(app).lower()
    assert "Demo player DAL-9 returns after 24 missed games" in _texts(app)
    _press_save(app, mode, 0)
    saved = app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-03"]
    assert (saved["away_missing"], saved["away_out"]) == ("0", [])
    back = saved["away_players"][-1]
    assert (back["athlete_name"], back["status"], back["missed_games"]) == ("Demo player DAL-9", "Available", 24)


def _long_absence(app_dir, minutes: str, missed: str = "31") -> list[dict]:
    """Give DAL-9 these numbers in the player list and return its rows as the pages read them: every value is text."""
    path = app_inputs.exports_dir(app_dir) / "q1_player_list.csv"
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    row, = (row for row in rows if row["athlete_name"] == "Demo player DAL-9")
    row.update(missed_games=missed, minutes_before=minutes)
    write_csv(path, tuple(rows[0]), rows)
    return rows


def _imported(app_dir, ledger: Path, listed: list[dict]) -> tuple[dict, dict]:
    """Import the saved Q1 inputs of SYNTH-03 into a journal with a forecast, under the identity of its game. The Demo's
    own journal holds no game. Returns the stored input and its signal."""
    scheduled(ledger)
    issue_q1(ledger, Q1Context(model=Q1Model.from_bytes(synthetic_payload()), labels=LABELS), upcoming=[observation(Q1_GAME)],
             bases=base_rows([base_row(Q1_GAME)], [base_row(Q1_GAME, ensemble=True)]), history=HISTORY, issued_at=ISSUE)
    saved = next(row for row in app_inputs.read_app_inputs(app_dir)[3]["entries"] if row["fixture_id"] == "SYNTH-03")
    game = {name: value for name, value in entry(Q1_GAME).items() if name != "row"}
    lists = {(Q1_GAME.game_id, game["game_date"], side): [row for row in listed if (row["fixture_id"], row["side"]) == ("SYNTH-03", side)]
             for side in ("home", "away")}
    snapshot, report = import_q1_inputs(ledger, [{**saved, **game, "home_missing": "0", "total_line": 54.5, "home_line": 27.5, "away_line": 27.5}],
                                        Q1Settings(), load=lambda version: Q1Model.from_bytes(synthetic_payload()), listed=lists,
                                        now=ISSUE + timedelta(minutes=5))
    assert not report.issues
    return snapshot.q1_inputs[-1], snapshot.q1_signals[-1]


@pytest.mark.parametrize("mode", ["Game by game", "Table"])
@pytest.mark.parametrize("status", ["Available", "Uncertain"])
@pytest.mark.parametrize(("minutes", "caps"), [("19.1", False), ("31.4", True)])
def test_a_long_absence_from_the_export_is_shown_saved_and_imported(app_dir, tmp_path, mode, status, minutes, caps):
    """Below 24 minutes the page stopped before its Save button: the export gives the minutes as text."""
    _clear_saved(app_dir)
    listed = _long_absence(app_dir, minutes)
    app = _open("inputs")
    if mode == "Table":
        _table(app)
    _click_statuses(app, mode, {("away", "DAL-9"): status})
    assert not app.exception, [error.value for error in app.exception]
    note = "Demo player DAL-9 returns after 31 missed games (19 min per game before, no PASS)"
    assert (note in _texts(app)) is not caps
    assert ("first game back" in _titles(app).lower()) is caps
    _press_save(app, mode, 0)
    assert not app.exception and not app.error
    back = app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-03"]["away_players"][-1]
    assert (back["athlete_name"], back["status"], back["missed_games"], back["minutes_before"]) == (
        "Demo player DAL-9", status, 31, float(minutes))

    stored, signal = _imported(app_dir, tmp_path / "journal.sqlite3", listed)
    person = {"athlete_id": "demo-DAL-9", "athlete_name": "Demo player DAL-9", "missed_games": 31, "status": status}
    assert stored["case_players"] == {"away": {"returning": [person]} if caps else {
        "light_returns": [{**person, "minutes_before": 19.1}]}}
    assert all((price["tier_reason"] == "Demo player DAL-9 returns after 31 missed games") is caps
               for price in signal["markets"].values())


@pytest.mark.parametrize("mode", ["Game by game", "Table"])
@pytest.mark.parametrize("minutes", ["", "n/a", "nan"])
def test_minutes_that_cannot_be_read_keep_the_cautious_cap(app_dir, tmp_path, mode, minutes):
    _clear_saved(app_dir)
    listed = _long_absence(app_dir, minutes)
    app = _open("inputs")
    if mode == "Table":
        _table(app)
    else:
        assert "31 games missed" in _texts(app) and "31 games missed, " not in _texts(app)  # No made-up minutes.
    _click_statuses(app, mode, {("away", "DAL-9"): "Available"})
    assert not app.exception, [error.value for error in app.exception]
    assert "first game back" in _titles(app).lower()
    _press_save(app, mode, 0)
    assert not app.exception and not app.error
    assert "minutes_before" not in app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-03"]["away_players"][-1]
    stored, _ = _imported(app_dir, tmp_path / "journal.sqlite3", listed)
    assert "returning" in stored["case_players"]["away"]


@pytest.mark.parametrize("mode", ["Game by game", "Table"])
@pytest.mark.parametrize("missed", ["", "n/a", "nan", "30.5"])
def test_a_number_of_missed_games_that_cannot_be_read_keeps_the_page_alive(app_dir, tmp_path, mode, missed):
    _clear_saved(app_dir)
    listed = _long_absence(app_dir, "19.1", missed)  # His minutes alone would leave the lines without a cap.
    app = _open("inputs")
    if mode == "Table":
        _table(app)
    else:
        assert "number of missed games not readable" in _texts(app) and "0 games missed" not in _texts(app)
    _click_statuses(app, mode, {("away", "DAL-9"): "Available"})
    assert not app.exception, [error.value for error in app.exception]
    assert "first game back" in _titles(app).lower() and "a number of missed games that cannot be read" in _texts(app)
    _press_save(app, mode, 0)
    assert not app.exception and not app.error
    assert app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-03"]["away_players"][-1]["missed_games"] is None
    assert not _open("inputs").exception and not _open("today").exception
    stored, signal = _imported(app_dir, tmp_path / "journal.sqlite3", listed)
    assert list(stored["case_players"]["away"]) == ["returning"]
    assert {price["tier"] for price in signal["markets"].values()} == {"PASS"}


@pytest.mark.parametrize("mode", ["Game by game", "Table"])
def test_a_core_player_with_an_unreadable_number_starts_as_uncertain_and_is_named(app_dir, mode):
    _clear_saved(app_dir)
    path = app_inputs.exports_dir(app_dir) / "q1_player_list.csv"
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    row, = (row for row in rows if row["athlete_name"] == "Demo player DEN-1")
    row["missed_last"] = "n/a"
    write_csv(path, tuple(rows[0]), rows)
    app = _open("inputs")
    if mode == "Table":
        _table(app)
    else:
        assert "number of missed games not readable" in _texts(app)
    assert not app.exception, [error.value for error in app.exception]
    _click_statuses(app, mode, {("home", "DEN-2"): "Out"})
    _press_save(app, mode, 0)
    assert not app.exception and not app.error
    saved = {row["athlete_name"]: row for row in app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-03"]["home_players"]}
    assert saved["Demo player DEN-1"]["status"] == "Uncertain" and not saved["Demo player DEN-1"]["clicked"]


def test_ticks_saved_before_player_statuses_open_as_out(app_dir):
    _clear_saved(app_dir)
    old = {**{key: value for key, value in _priced_game("SYNTH-03", SLATE_DAY).items()}, "away_team_id": "DAL",
           "home_team_id": "DEN", "home_missing": "1", "home_checked": True, "home_out": ["Demo player DEN-3"]}
    _save_file(app_dir, SLATE_DAY, old)
    app = _open("inputs")
    assert _status(app, 0, "SYNTH-03", "home", "DEN-3").value == "Out"
    assert _status(app, 0, "SYNTH-03", "home", "DEN-1").value == "Available"
    assert "Flag: **1** (1 of 5 core players out)" in _texts(app)
    assert "home player statuses" not in _texts(app)  # Nothing new waits for an import.


def test_without_the_longer_list_the_core_five_are_listed_and_saved_by_name(app_dir):
    """Until the first Daily Update of this version there are only the core lists, without athlete IDs."""
    _clear_saved(app_dir)
    (app_inputs.exports_dir(app_dir) / "q1_player_list.csv").unlink()
    app = _open("inputs")
    app.button_group(key=_wizard(SLATE_DAY, 0, "SYNTH-03", "home_status_Demo player DEN-2")).set_value("Out").run()
    _press_save(app, "Game by game", 0)
    saved = app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-03"]
    assert saved["home_missing"] == "1" and len(saved["home_players"]) == 5


def _present_list(app_dir, change) -> None:
    """Rewrite the present player list: ``change`` returns the new list position of a home player of SYNTH-03."""
    path = app_inputs.exports_dir(app_dir) / "q1_player_list.csv"
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    for row in rows:
        if row["fixture_id"] == "SYNTH-03" and row["side"] == "home":
            row["rank"] = change(int(row["rank"]))
            row["player_group"] = "core" if int(row["rank"]) <= 5 else "rotation"
    write_csv(path, tuple(rows[0]), rows)


def _saved_statuses(app_dir, statuses: dict[int, str], **values) -> dict:
    """A home team of SYNTH-03 saved with statuses by list position, and its line."""
    typed = [{**row, "status": statuses.get(row["rank"], "Available")} for row in demo_players.players("DEN")]
    core = sum(1 for place, status in statuses.items() if status == "Out" and place <= 5)
    row = {**_priced_game("SYNTH-03", SLATE_DAY), "away_team_id": "DAL", "home_team_id": "DEN", "line": 224.5,
           "home_missing": ("0", "1", "2+")[min(core, 2)], "home_checked": True,
           "home_out": [item["athlete_name"] for item in typed if item["status"] == "Out" and item["rank"] <= 5],
           "home_players": clean_players(typed, "home"), **values}
    _save_file(app_dir, SLATE_DAY, row)
    return row


@pytest.mark.parametrize("mode", ["Game by game", "Table"])
def test_a_flag_typed_without_names_never_becomes_another_one_in_silence(app_dir, mode):
    """The review: ticking the team or marking a bench player turned a typed 1 into 0 without a word."""
    _save_file(app_dir, SLATE_DAY, {**_priced_game("SYNTH-03", SLATE_DAY), "away_team_id": "DAL", "home_team_id": "DEN",
                                    "home_missing": "1"})
    app = _open("inputs")
    if mode == "Table":
        _table(app)
    _click_statuses(app, mode, {("home", "DEN-7"): "Out"})
    if mode == "Game by game":
        assert "The flag 1 typed in the table becomes 0" in _texts(app)
        return
    _press_save(app, mode, 0)
    assert any("home flag 1 does not match the 0 core players" in str(error.value) for error in app.error)
    assert app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-03"]["home_missing"] == "1"
    _edit(app, SLATE_DAY, 0, {"Home checked": True})
    _press_save(app, mode, 0)
    assert app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-03"]["home_missing"] == "1"
    _click_statuses(app, mode, {("home", "DEN-2"): "Out"})  # Now the names say the same as the flag.
    _press_save(app, mode, 0)
    saved = app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-03"]
    assert (saved["home_missing"], saved["home_out"]) == ("1", ["Demo player DEN-2"]) and not app.error


@pytest.mark.parametrize("mode", ["Game by game", "Table"])
def test_a_status_saved_by_name_stays_when_the_list_with_ids_arrives(app_dir, mode):
    row = _saved_statuses(app_dir, {2: "Out", 4: "Uncertain"})
    _save_file(app_dir, SLATE_DAY, {**row, "home_players": [{**item, "athlete_id": None}
                                                            for item in row["home_players"][:5]]})
    app = _open("inputs")
    if mode == "Table":
        _table(app)
    assert "2 open cases" in _titles(app) and "Saved for an older player list" not in _titles(app)
    if mode == "Table":
        _click_statuses(app, mode, {("home", "DEN-7"): "Out"})
        _edit(app, SLATE_DAY, 0, {"Total line": 230.5})
    else:
        app.text_input(key=_wizard(SLATE_DAY, 0, "SYNTH-03", "line")).set_value("230.5").run()
    _press_save(app, mode, 0)
    saved = app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-03"]
    assert (saved["line"], saved["home_missing"], saved["home_out"]) == (230.5, "1", ["Demo player DEN-2"])


@pytest.mark.parametrize("mode", ["Game by game", "Table"])
def test_a_core_five_that_changed_since_saving_is_named_and_can_be_saved_again(app_dir, mode):
    """The import uses the saved groups, so the page must not show the new ones as if they counted."""
    _saved_statuses(app_dir, {5: "Out", 6: "Uncertain"})
    _present_list(app_dir, lambda rank: {5: 6, 6: 5}.get(rank, rank))
    app = _open("inputs")
    if mode == "Table":
        _table(app)
    assert "Saved for an older player list" in _titles(app)
    texts = _texts(app)
    assert "Demo player DEN-5 (Out) is now one of players six to eight" in texts
    assert "Demo player DEN-6 (Uncertain) is now in the core five" in texts
    _press_save(app, mode, 0)
    assert not app.error
    saved = app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-03"]
    assert (saved["home_missing"], saved["home_out"]) == ("0", [])
    assert {item["athlete_name"][-1]: item["player_group"] for item in saved["home_players"] if item["clicked"]} == {
        "5": "rotation", "6": "core", "8": "rotation"}  # He missed the last two games.
    assert "Saved for an older player list" not in _titles(app)


@pytest.mark.parametrize("mode", ["Game by game", "Table"])
def test_a_started_game_keeps_the_list_it_was_saved_with(app_dir, monkeypatch, mode):
    """A closing line typed after tipoff must not turn the saved flag into the one of a newer list."""
    held = _saved_statuses(app_dir, {5: "Out", 6: "Uncertain"})
    _present_list(app_dir, lambda rank: {5: 6, 6: 5}.get(rank, rank))
    _clock(monkeypatch, "2026-01-18T03:30:00+00:00")
    app = _open("inputs")
    if mode == "Table":
        _table(app)
        _edit(app, SLATE_DAY, 0, {"Closing total": 225.5})
    else:
        app.number_input(key=_wizard(SLATE_DAY, 0, "SYNTH-03", "closing_line")).set_value(225.5).run()
    assert "Saved for an older player list" not in _titles(app)
    _press_save(app, mode, 0)
    saved = app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-03"]
    assert saved["closing_line"] == 225.5 and not app.error
    assert {name: saved[name] for name in ("home_missing", "home_out", "home_players")} == {
        name: held[name] for name in ("home_missing", "home_out", "home_players")}
    if mode == "Game by game":
        _button(app, _wizard(SLATE_DAY, 1, "SYNTH-04", "skip")).click().run()
        assert "Saved for an older player list" not in _titles(app)


@pytest.mark.parametrize("mode", ["Game by game", "Table"])
def test_a_started_game_keeps_a_flag_saved_from_ticks_only(app_dir, monkeypatch, mode):
    """The day of the upgrade: the row names who is out but holds no statuses."""
    held = _saved_statuses(app_dir, {5: "Out"}, home_players=None)
    _present_list(app_dir, lambda rank: {5: 6, 6: 5}.get(rank, rank))
    _clock(monkeypatch, "2026-01-18T03:30:00+00:00")
    app = _open("inputs")
    if mode == "Table":
        _table(app)
        _edit(app, SLATE_DAY, 0, {"Closing total": 225.5})
    else:
        assert "Flag: **1**, saved without player statuses (Demo player DEN-5)" in _texts(app)
        app.number_input(key=_wizard(SLATE_DAY, 0, "SYNTH-03", "closing_line")).set_value(225.5).run()
    assert "Saved for an older player list" not in _titles(app)
    _press_save(app, mode, 0)
    saved = app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-03"]
    assert (saved["closing_line"], saved["home_missing"], saved["home_out"]) == (225.5, "1", held["home_out"])


@pytest.mark.parametrize("mode", ["Game by game", "Table"])
def test_a_page_left_open_across_tipoff_changes_no_status(app_dir, monkeypatch, mode):
    """The page opened with the present list, in which he is back; the started game keeps the saved one."""
    away = clean_players([{**row, "returned_on": "", "status": "Out" if row["player_group"] == "long_absence" else "Available"}
                          for row in demo_players.players("DAL")], "away")
    _saved_statuses(app_dir, {}, away_missing="0", away_checked=True, away_out=[], away_players=away)
    path = app_inputs.exports_dir(app_dir) / "q1_player_list.csv"
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = [{**row, **({"returned_on": "2026-01-15"} if row["athlete_name"] == "Demo player DAL-9" else {})}
                for row in csv.DictReader(stream)]
    write_csv(path, tuple(rows[0]), rows)
    app = _open("inputs")
    if mode == "Table":
        _table(app)
    else:
        assert "Demo player DAL-9 played his first game back on 2026-01-15 after 24 missed games" in _texts(app)
    _clock(monkeypatch, "2026-01-18T03:30:00+00:00")
    app.run()
    if mode == "Table":
        _edit(app, SLATE_DAY, 0, {"Closing total": 225.5})
    else:
        app.number_input(key=_wizard(SLATE_DAY, 0, "SYNTH-03", "closing_line")).set_value(225.5).run()
    assert "First game back" not in _titles(app)
    _press_save(app, mode, 0)
    saved = app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-03"]
    assert saved["closing_line"] == 225.5 and saved["away_players"] == away


@pytest.mark.parametrize("mode", ["Game by game", "Table"])
def test_a_status_saved_in_another_tab_is_refused_with_both_versions(app_dir, mode):
    _saved_statuses(app_dir, {})
    app = _open("inputs")
    if mode == "Table":
        _table(app)
    typed = [{**row, "status": "Uncertain" if row["rank"] == 2 else "Available"} for row in demo_players.players("DEN")]
    _other_tab(app_dir, home_players=clean_players(typed, "home"))
    _click_statuses(app, mode, {("home", "DEN-3"): "Uncertain"})
    _press_save(app, mode, 0)
    ours = "Demo player DEN-3 Uncertain"  # The table shows what is saved now, with the click on top of it.
    ours = f"Demo player DEN-2 Uncertain, {ours}" if mode == "Table" else ours
    assert _both_versions(app)["Home missing"] == ("0 (Demo player DEN-2 Uncertain)", f"0 ({ours})")
    _button(app, f"versions_{SLATE_DAY}_saved").click().run()
    saved = app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-03"]["home_players"]
    assert [row["athlete_name"][-1] for row in saved if row["clicked"]] == ["2", "8"]


@pytest.mark.parametrize("mode", ["Game by game", "Table"])
def test_a_player_who_left_the_list_is_named_in_both_modes_and_on_the_summary(app_dir, mode):
    _saved_statuses(app_dir, {3: "Out"})
    _present_list(app_dir, lambda rank: rank)
    path = app_inputs.exports_dir(app_dir) / "q1_player_list.csv"
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    write_csv(path, tuple(rows[0]), [row for row in rows if row["athlete_name"] != "Demo player DEN-3"])
    app = _open("inputs")
    if mode == "Table":
        _table(app)
    assert "Demo player DEN-3 (Out) is no longer listed" in _texts(app)
    if mode == "Game by game":
        for version, fixture in enumerate(("SYNTH-03", "SYNTH-04")):
            _button(app, _wizard(SLATE_DAY, version, fixture, "skip")).click().run()
        assert "DAL @ DEN: Demo player DEN-3 (Out) is no longer listed" in _texts(app)


def test_a_team_unticked_again_says_what_the_journal_keeps(app_dir):
    """A blank flag keeps the stored one with its statuses; the page has to say so."""
    app = _open("inputs")
    assert "First game back: Demo player DAL-9 returns after 24 missed games" in _texts(app)
    keeps = "The journal keeps its flag"
    if app.checkbox(key=_wizard(SLATE_DAY, 0, "SYNTH-03", "away_checked")).value:
        app.checkbox(key=_wizard(SLATE_DAY, 0, "SYNTH-03", "away_checked")).uncheck().run()
    assert keeps in _texts(app)
    _table(app)
    assert "the journal keeps" not in _texts(app)
    _edit(app, SLATE_DAY, 0, {"Away checked": False})
    assert "Blank flags: the journal keeps DAL @ DEN away **0**" in _texts(app)
    stored = app.dataframe[0].value.set_index("Game")["Stored flags"]
    assert "Uncertain: Demo player MIA-2" in stored["MIA @ CHI"]
    assert "Demo player DAL-9 returns after 24 missed games" in stored["DAL @ DEN"]
