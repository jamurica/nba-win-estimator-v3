"""The input pages: Inputs, Results, Settings and Operations, and the input source and leftovers on Data status.

They save only with the app as the input source, outside the Demo and while no operation runs; saving goes through
the validators of app_inputs, and starting an operation goes through runs.start_run.
"""

import csv
import json
import os
from datetime import datetime
from pathlib import Path

import pytest

st = pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from nba_win_estimator import app_inputs  # noqa: E402
from nba_win_estimator.app import notes, runs, ui  # noqa: E402
from nba_win_estimator.app.demo import AS_OF, CLOSED_FIXTURE, SLATE_DAY, write_demo  # noqa: E402
from nba_win_estimator.app.paths import DATA_DIR_ENV, DEMO_ENV  # noqa: E402
from nba_win_estimator.forecast_ledger import write_csv  # noqa: E402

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


def _clock(monkeypatch, moment: str) -> None:
    monkeypatch.setattr(ui, "now", lambda: datetime.fromisoformat(moment))


def _button(app: AppTest, key: str):
    return next(button for button in app.button if button.key == key)


def _table(app: AppTest, day: str = SLATE_DAY) -> AppTest:
    app.radio(key=f"inputs_mode_{day}").set_value("Table").run()
    assert not app.exception, [error.value for error in app.exception]
    return app


NAVIGATION = ("_back", "_skip")  # Moving between games saves nothing, so it stays available.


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
    assert shown.loc[shown["Game"] == "MIA @ CHI", "Not imported yet"].item() == "away flag 1"


def test_inputs_save_a_valid_line_and_refuse_an_invalid_one(app_dir):
    app = _table(_open("inputs"))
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


def test_the_wizard_sets_flags_from_ticked_players_and_moves_back_and_skips(app_dir, started):
    _clear_saved(app_dir)
    app = _open("inputs")
    _button(app, _wizard(SLATE_DAY, 0, "SYNTH-03", "skip")).click().run()
    assert not (app_inputs.inputs_dir(app_dir) / "games" / f"{SLATE_DAY}.json").exists()  # Skip saves nothing.

    step = lambda name: _wizard(SLATE_DAY, 1, "SYNTH-04", name)  # noqa: E731
    app.checkbox(key=step("home_out_1")).check().run()
    assert app.checkbox(key=step("home_checked")).value  # Ticking a player checks the team's absences.
    app.checkbox(key=step("away_checked")).check().run()  # Checked with nobody out: flag 0.
    app.number_input(key=step("line")).set_value(214.5).run()
    assert "Flag: **1** (1 of 5 out)" in _texts(app) and "Flag: **0** (0 of 5 out)" in _texts(app)
    _button(app, step("save")).click().run()
    saved = app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-04"]
    assert (saved["home_missing"], saved["home_out"], saved["home_checked"]) == ("1", ["Demo player CHI-2"], True)
    assert (saved["away_missing"], saved["away_out"], saved["line"]) == ("0", [], 214.5)
    assert "Summary of" in " ".join(_progress(app))
    summary = app.dataframe[0].value
    assert list(summary["Game"]) == ["DAL @ DEN", "MIA @ CHI"] and summary["Saved flags"].tolist()[1] == "1 / 0"

    _button(app, f"wizard_import_{SLATE_DAY}").click().run()
    assert [step.operation for step in started[0]["steps"]] == ["market", "q1"]

    _button(app, f"wizard_summary_back_{SLATE_DAY}").click().run()
    again = lambda name: _wizard(SLATE_DAY, 3, "SYNTH-04", name)  # noqa: E731
    assert app.checkbox(key=again("home_out_1")).value and app.number_input(key=again("line")).value == 214.5
    app.checkbox(key=again("home_checked")).uncheck().run()  # Unchecking clears the ticks: the flag is blank.
    assert not app.checkbox(key=again("home_out_1")).value
    _button(app, again("save")).click().run()
    saved = app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-04"]
    assert saved["home_missing"] is None and "home_out" not in saved and saved["away_missing"] == "0"

    # The table shows the values the wizard saved, and a flag typed there replaces the ticks.
    app = _table(app)
    shown = app.dataframe[0].value
    assert shown.loc["SYNTH-04", "Total line"] == 214.5 and shown.loc["SYNTH-04", "Away missing"] == "0"
    assert shown.loc["SYNTH-04", "Home missing"] is None
    editor = f"inputs_{SLATE_DAY}_0"
    app.session_state[editor] = {"edited_rows": {1: {"Away missing": "1"}}, "added_rows": [], "deleted_rows": []}
    app.run()
    _button(app, f"save_{SLATE_DAY}").click().run()
    saved = app_inputs.load_games(app_dir, SLATE_DAY)["SYNTH-04"]
    assert saved["away_missing"] == "1" and "away_out" not in saved and saved["line"] == 214.5


def test_the_wizard_takes_closing_lines_from_tipoff_only(app_dir, monkeypatch):
    _clock(monkeypatch, "2026-01-16T03:00:00+00:00")
    day = "2026-01-15"
    app = _open("inputs")
    closing = app.number_input(key=_wizard(day, 0, CLOSED_FIXTURE, "closing_line"))
    assert not closing.disabled and closing.value == 228.0  # The saved correction, not imported yet.
    assert app.number_input(key=_wizard(day, 0, CLOSED_FIXTURE, "line")).disabled  # A past game: closing only.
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
    assert app.checkbox(key=_wizard(SLATE_DAY, 0, "SYNTH-03", "home_out_0")).disabled
    assert "Flag: **1**, saved in the table" in _texts(app)
    _button(app, _wizard(SLATE_DAY, 0, "SYNTH-03", "skip")).click().run()
    _button(app, _wizard(SLATE_DAY, 1, "SYNTH-04", "skip")).click().run()
    assert _button(app, f"wizard_import_{SLATE_DAY}").disabled
    assert "2 of 2 games have saved values the journal does not hold yet" in _texts(app)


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
    assert {element.proto.url for element in app.get("link_button")} == {"https://example.org/injuries"}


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
    assert _tabs(app) == [f"{SLATE_DAY} (today)", "Archive"]
    archive = app.selectbox(key="inputs_archive_date")
    assert archive.options == [NEWEST, OLDER] and archive.value == NEWEST
    assert "Games are out of date" not in [str(warning.proto.title) for warning in app.warning]


def test_inputs_puts_the_next_slate_first_once_every_game_of_today_started(app_dir, monkeypatch):
    _priced(app_dir, ("SYNTH-91", "2026-01-18"))
    assert _tabs(_open("inputs")) == [f"{SLATE_DAY} (today)", "2026-01-18 (tomorrow)", "Archive"]
    _clock(monkeypatch, "2026-01-18T02:00:00+00:00")
    assert _tabs(_open("inputs")) == ["2026-01-18 (tomorrow)", f"{SLATE_DAY} (today)", "Archive"]


def test_inputs_with_only_past_dates_opens_the_archive_and_asks_for_daily_update(app_dir, monkeypatch):
    _clock(monkeypatch, "2026-01-19T18:00:00+00:00")
    app = _open("inputs")
    assert _tabs(app) == ["Archive"]
    assert app.selectbox(key="inputs_archive_date").value == SLATE_DAY
    assert "Run Daily Update to list the current games" in _texts(app)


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
    assert _tabs(app) == [f"{SLATE_DAY} (today)", "Archive"]  # The labels stay, so the open tab stays open.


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


def test_ticked_players_count_as_unsaved_when_a_date_moves_to_the_archive(app_dir, monkeypatch):
    app = _open("inputs")
    app.checkbox(key=_wizard(SLATE_DAY, 0, "SYNTH-03", "home_out_1")).check().run()
    _clock(monkeypatch, "2026-01-18T18:00:00+00:00")  # The slate is over; its unsaved step is kept open.
    app.run()
    assert _tabs(app) == ["Archive"] and app.selectbox(key="inputs_archive_date").value == SLATE_DAY
    assert app.checkbox(key=_wizard(SLATE_DAY, 0, "SYNTH-03", "home_out_1")).value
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
