"""Daily Update by itself: only when I switched it on, once a day, with the same lock, and without a decision of mine."""

import json
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_app_inputs import data_dir as data_dir  # noqa: F401 (pytest fixture)
from test_app_operations import app_dir, root  # noqa: F401 (pytest fixtures)

from nba_win_estimator import (
    auto_daily,
    control_panel,
    daily_forecast,
    launcher,
    market_store,
    run_state,
)
from nba_win_estimator.app import runs

START = datetime(2026, 12, 28, 8, 0, tzinfo=UTC)  # 9:00 in Poland.
RUN = datetime(2026, 12, 29, 9, 30, tzinfo=UTC)  # 10:30 in Poland.
STUB = """import json, pathlib, sys
here = pathlib.Path(__file__).with_name("calls.txt")
here.write_text((here.read_text() if here.exists() else "") + json.dumps(sys.argv[1:]) + "\\n")
print({line!r})
sys.exit({code})
"""


def switch(folder, value=True, at="10:30", now=START):
    path = market_store.store_path(folder)
    for name, one in {auto_daily.SWITCH: value, auto_daily.TIME: at}.items():
        market_store.save(path, [market_store.setting_change(market_store.read(path) if path.is_file() else (), name, one)], now=now)
    return market_store.read(path)


def stub(folder, line="Success | 9 upcoming, 1 settled | API requests 3", code=0):
    (folder / runs.LAUNCHER).write_text(STUB.format(line=line, code=code), encoding="utf-8")


def calls(folder):
    path = (folder / runs.LAUNCHER).with_name("calls.txt")
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def go(folder, root, now=RUN):  # noqa: F811
    return auto_daily.run(folder, clock=lambda: now, root=root)


def files(folder):
    return {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def test_it_does_nothing_while_the_setting_is_off(app_dir, root):  # noqa: F811
    stub(root)
    before = files(app_dir)
    assert "off" in go(app_dir, root) and files(app_dir) == before
    switch(app_dir, False)
    before = files(app_dir)
    assert "off" in go(app_dir, root) and files(app_dir) == before and not calls(root)


def test_it_runs_the_launcher_once_a_day_without_a_decision(app_dir, root):  # noqa: F811
    stub(root)
    switch(app_dir)
    assert go(app_dir, root).startswith("Success. 9 upcoming, 1 settled")
    call, = calls(root)
    assert call[:2] == ["--operation", "daily"] and "--unattended" in call and "--confirm" not in call and "--request" not in call
    assert "already ran" in go(app_dir, root, RUN + timedelta(hours=8)) and len(calls(root)) == 1
    assert go(app_dir, root, RUN + timedelta(days=1)).startswith("Success") and len(calls(root)) == 2
    job = runs.recent_runs(app_dir)[0]
    assert (job["label"], job["status"]) == (auto_daily.LABEL, "Success") and run_state.active_run(app_dir) is None


def test_it_does_nothing_while_an_operation_runs_and_says_so(app_dir, root):  # noqa: F811
    stub(root)
    entries = switch(app_dir)
    with run_state.exclusive_lock(run_state.lock_path(app_dir)):
        assert "Nothing was done" in go(app_dir, root)
    assert not calls(root)
    note = auto_daily.notes(app_dir, entries, RUN)[0]
    assert note.bad and "did not start" in note.text and "is running" in note.text


def test_two_starts_at_the_same_time_run_once(app_dir, root):  # noqa: F811
    stub(root)
    switch(app_dir)
    with run_state.exclusive_lock(app_dir / auto_daily.LOCK):
        assert "going on" in go(app_dir, root)
    assert not calls(root)


def test_a_failed_run_is_told(app_dir, root):  # noqa: F811
    stub(root, "Error | The source does not answer | API requests 1", 1)
    entries = switch(app_dir)
    go(app_dir, root)
    note = auto_daily.notes(app_dir, entries, RUN + timedelta(hours=7))[0]
    assert note.bad and note.text == "Daily Update by itself today at 10:30 ended with Error: The source does not answer."


def test_a_run_that_was_killed_is_told(app_dir):  # noqa: F811
    entries = switch(app_dir)
    run_state.write_record(app_dir / auto_daily.RECORD, {"at_utc": RUN.isoformat(), "state": "started"})
    assert "ended unexpectedly" in auto_daily.notes(app_dir, entries, RUN)[0].text


def test_missed_days_are_named_and_not_made_up_for(app_dir, root):  # noqa: F811
    stub(root)
    entries = switch(app_dir)
    go(app_dir, root)
    later = RUN + timedelta(days=3)
    assert auto_daily.missed_days(entries, auto_daily.read_record(app_dir), later - timedelta(hours=1)) == [date(2026, 12, 30), date(2026, 12, 31)]
    go(app_dir, root, later)
    assert len(calls(root)) == 2
    text = " ".join(one.text for one in auto_daily.notes(app_dir, entries, later + timedelta(hours=5)))
    assert "did not run on 2026-12-30, 2026-12-31" in text


def test_a_start_that_windows_makes_up_for_runs_once_and_a_day_without_the_computer_is_named(app_dir, root):  # noqa: F811
    """The computer is off at 10:30. Windows starts the run when it is on again, on the same day or on a later one."""
    stub(root)
    entries = switch(app_dir)
    evening = RUN + timedelta(hours=8)  # 18:30 in Poland.
    note, later = auto_daily.notes(app_dir, entries, evening)[-2:]
    assert "did not run on 2026-12-28" in note.text and note.bad  # The day before, when the computer was never on.
    assert "has not run today at 10:30" in later.text and "2026-12-29" not in note.text + later.text and not later.bad
    assert go(app_dir, root, evening).startswith("Success")
    assert "already ran" in go(app_dir, root, evening + timedelta(minutes=5)) and len(calls(root)) == 1
    text = " ".join(one.text for one in auto_daily.notes(app_dir, entries, evening + timedelta(hours=1)))
    assert "today at 18:30 ended with Success" in text and "did not run on 2026-12-28:" in text and "has not run today" not in text
    # Off for two days, and on again early in the morning: that is the run of the new day, and 10:30 adds none.
    morning = datetime(2027, 1, 1, 6, 0, tzinfo=UTC)
    assert go(app_dir, root, morning).startswith("Success") and "already ran" in go(app_dir, root, RUN + timedelta(days=3))
    assert len(calls(root)) == 2
    text = " ".join(one.text for one in auto_daily.notes(app_dir, entries, morning + timedelta(hours=6)))
    assert "did not run on 2026-12-30, 2026-12-31:" in text and "has not run today" not in text


@pytest.mark.parametrize(("now", "missed"), [
    (datetime(2026, 12, 28, 9, 29, tzinfo=UTC), 0), (datetime(2026, 12, 28, 9, 59, tzinfo=UTC), 0),
    (datetime(2026, 12, 28, 10, 0, tzinfo=UTC), 1), (datetime(2026, 12, 28, 23, 30, tzinfo=UTC), 1)])
def test_a_day_counts_as_missed_half_an_hour_after_its_time(app_dir, now, missed):  # noqa: F811
    assert len(auto_daily.missed_days(switch(app_dir), {}, now)) == missed


def test_the_day_of_the_switch_owes_nothing_when_its_time_was_over(app_dir):  # noqa: F811
    entries = switch(app_dir, now=START + timedelta(hours=4))
    assert auto_daily.missed_days(entries, {}, START + timedelta(hours=9)) == []


def test_midnight_and_summer_time_follow_the_clock_in_poland(app_dir, root):  # noqa: F811
    stub(root)
    entries = switch(app_dir, now=datetime(2027, 3, 26, 8, tzinfo=UTC))
    go(app_dir, root, datetime(2027, 3, 27, 9, 30, tzinfo=UTC))  # Saturday 10:30, winter time.
    record = auto_daily.read_record(app_dir)
    assert auto_daily.missed_days(entries, record, datetime(2027, 3, 28, 8, 59, tzinfo=UTC)) == []  # Sunday 10:59, summer time.
    assert auto_daily.missed_days(entries, record, datetime(2027, 3, 28, 9, 0, tzinfo=UTC)) == [date(2027, 3, 28)]
    assert go(app_dir, root, datetime(2027, 3, 28, 8, 30, tzinfo=UTC)).startswith("Success")
    assert "already ran" in go(app_dir, root, datetime(2027, 3, 28, 21, 59, tzinfo=UTC))
    assert go(app_dir, root, datetime(2027, 3, 28, 22, 1, tzinfo=UTC)).startswith("Success")  # A new day in Poland.


@pytest.mark.parametrize(("typed", "kept"), [("10:30", "10:30"), ("9:05", "09:05"), ("9.05", "09:05"), (" 23:59 ", "23:59")])
def test_times(typed, kept):
    assert auto_daily.check_time(typed) == kept


@pytest.mark.parametrize("typed", ["", "24:00", "10:60", "ten", "10:3", "10:30'; Remove-Item x"])
def test_a_wrong_time_is_refused(typed):
    with pytest.raises(ValueError, match="for example 10:30"):
        auto_daily.check_time(typed)


def test_the_commands_name_one_task_and_quote_the_folder():
    found = auto_daily.commands("C:\\Kuba's folder\\nba", "10:30")
    assert all("'NBA Daily Update'" in command for command in found.values())
    create = found["Create the task"]
    assert "$root = 'C:\\Kuba''s folder\\nba'" in create and "-Daily -At '10:30'" in create and "-StartWhenAvailable" in create
    assert "auto_daily.pyw" in create and (Path(__file__).resolve().parents[1] / "auto_daily.pyw").is_file()
    assert "RunLevel" not in create and "Password" not in create


def test_nothing_in_the_program_creates_a_task():
    source = Path(auto_daily.__file__).parent
    for path in source.rglob("*.py"):
        words = path.read_text(encoding="utf-8")
        assert "schtasks" not in words.casefold() and ("Register-ScheduledTask" not in words or path.name == "auto_daily.py")
    assert "subprocess" not in Path(auto_daily.__file__).read_text(encoding="utf-8")


def test_the_file_of_the_task_starts_the_module(app_dir):  # noqa: F811
    script = Path(__file__).resolve().parents[1] / "auto_daily.pyw"
    done = subprocess.run([sys.executable, "-c", f"import runpy, sys; sys.argv = ['x', {str(app_dir)!r}]; runpy.run_path({str(script)!r}, run_name='__main__')"],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0 and "The setting is off" in done.stdout


# --- Without me nothing is trained or confirmed ------------------------------------------------------------------


@pytest.mark.parametrize("arguments", [["--operation", "train"], ["--operation", "model"], ["--menu"], ["--operation", "fit-q1"]])
def test_only_daily_update_can_run_unattended(arguments):
    with pytest.raises(launcher.LauncherError, match="only to daily"):
        launcher._options([*arguments, "--unattended"])
    assert launcher._options(["--unattended"]).operation == "daily"
    assert runs.step_errors(Path("."), runs.Step("train", unattended=True)) == ["Only Daily Update can run by itself"]


def test_a_new_data_folder_is_not_confirmed(tmp_path, capsys):
    assert launcher.main(["--unattended", "--data-dir", str(tmp_path)]) == 1
    assert "Run Daily Update once yourself first" in capsys.readouterr().err and not list(tmp_path.iterdir())


@pytest.mark.parametrize(("unattended", "auto", "trains", "asks"), [(False, True, True, False), (True, True, False, True), (True, False, False, False)])
def test_auto_train_becomes_a_question(tmp_path, monkeypatch, unattended, auto, trains, asks):
    seen = {}

    def pipeline(data_dir, day, *, settings, **more):  # noqa: F811
        seen.update(settings)
        return {"message": "", "upcoming_forecasts": 0, "settled_forecasts": 0, "conflicts": 0, "manual_issues": 0}
    monkeypatch.setattr(control_panel, "run_pipeline", pipeline)
    control_panel._dispatch(tmp_path, "daily", date(2026, 12, 29), {"auto_train": "On" if auto else "Off", "_unattended": unattended}, [], confirmed=False)
    assert (bool(seen["auto_train"]), bool(seen.get("auto_train_ask"))) == (trains, asks)


def test_the_threshold_of_a_training_is_as_before():
    day = date(2026, 12, 29)
    games = [SimpleNamespace(stage="regular", neutral_site=False, game_date=date(2026, 12, 1), season_end_year=2027)] * 5
    selection = SimpleNamespace(last_training_cutoff=date(2026, 11, 1))
    assert daily_forecast._training_due(games, day, selection, {"train_after": 5}) == 5
    assert daily_forecast._training_due(games, day, selection, {"train_after": 6}) == 0
    assert daily_forecast._auto_train(None, games, day, selection, {"auto_train": True, "train_after": 6}, None, None) is None
    assert daily_forecast._auto_train(None, games, day, selection, {"auto_train": False, "train_after": 1}, None, None) is None


def test_a_record_from_a_wrong_clock_stops_nothing(app_dir, root):  # noqa: F811
    stub(root)
    entries = switch(app_dir)
    run_state.write_record(app_dir / auto_daily.RECORD, {"at_utc": "2031-01-01T10:00:00+00:00", "state": "Success"})
    note = auto_daily.notes(app_dir, entries, RUN)[0]
    assert note.bad and "is not known" in note.text and "2031" not in note.text
    assert go(app_dir, root).startswith("Success") and len(calls(root)) == 1


@pytest.mark.parametrize("damage", ["[]", "{", "", '{"at_utc": null}'])
def test_a_damaged_record_gives_no_second_run(app_dir, root, damage, monkeypatch):  # noqa: F811
    stub(root)
    switch(app_dir)
    go(app_dir, root)
    started = runs.recent_runs(app_dir)[0]["started_at_utc"]  # The run itself has the real time.
    (app_dir / auto_daily.RECORD).write_text(damage, encoding="utf-8")
    assert "already ran" in go(app_dir, root, datetime.fromisoformat(started)) and len(calls(root)) == 1


@pytest.mark.parametrize("values", [{"missed": 3}, {"at_utc": "9999-12-31T23:59:59+00:00"}, {"at_utc": "0001-01-01T00:00:00+00:00"}, {"missed": [3], "text": 5}])
def test_odd_values_in_the_record_are_no_error(app_dir, values):  # noqa: F811
    entries = switch(app_dir)
    run_state.write_record(app_dir / auto_daily.RECORD, {"at_utc": RUN.isoformat(), "state": "Success", **values})
    assert auto_daily.notes(app_dir, entries, RUN)


def test_a_training_of_mine_answers_the_question(tmp_path):
    (tmp_path / "control_details.json").write_text(json.dumps({"training_question": "Auto train is on", "upcoming": 3}), encoding="utf-8")

    def done(operation, status):
        control_panel._record(tmp_path, control_panel.OPERATIONS[operation], status, "Done", control_panel.RequestUsage(), 0.0, None, {})
        return json.loads((tmp_path / "control_details.json").read_text(encoding="utf-8"))
    assert "training_question" in done("train", "Error") and "training_question" in done("backup", "Success")
    assert done("train", "Success") == {"upcoming": 3}
