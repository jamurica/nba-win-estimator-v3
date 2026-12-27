"""Operations started from the app: the whitelist, request checks, the exclusive start and the detached runner.

Most runner tests replace each step's launcher command with a short Python stub.
"""

import json
import os
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

import pytest
from test_app_inputs import data_dir as data_dir  # noqa: F401 (pytest fixture)

from nba_win_estimator import app_inputs, control_panel, run_state
from nba_win_estimator.app import runs

TODAY = date(2026, 12, 1)


@pytest.fixture
def app_dir(data_dir):  # noqa: F811
    app_inputs.set_input_source(data_dir, "app")
    return data_dir


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "project folder"
    (folder / runs.LAUNCHER).parent.mkdir(parents=True)
    (folder / runs.LAUNCHER).write_text("# stub launcher\n", encoding="utf-8")
    (folder / runs.LAUNCHER).with_name("__init__.py").write_text("", encoding="utf-8")
    return folder


def _start(app_dir, root, steps, **options):
    return runs.start_run(app_dir, steps, label="Test job", root=root, python="python-stub", today=TODAY,
                          spawn=False, **options)


def _stub(record_dir: Path, codes: list[int]) -> None:
    """Replace each step's launcher command with a Python stub that prints a status line and exits."""
    path = record_dir / "run.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    for step, code in zip(record["steps"], codes, strict=True):
        status = "Success" if code == 0 else "Error"
        step["arguments"] = [sys.executable, "-c",
                             f"print('{status} | {step['operation']} stub | API requests 0'); "
                             f"raise SystemExit({code})"]
    path.write_text(json.dumps(record), encoding="utf-8")


def test_the_whitelist_is_every_operation():
    assert set(runs.OPERATIONS) == set(control_panel.OPERATIONS)


def test_an_unknown_operation_and_bad_values_are_refused_before_anything_is_written(app_dir, root):
    with pytest.raises(runs.RunRefused, match="Unknown operation 'daily; del data'"):
        _start(app_dir, root, [runs.Step("daily; del data")])
    for step, message in (
        (runs.Step("model", {"operation": "model", "values": {"model_id": "made-up", "reason": "x"},
                             "confirmation": "CONFIRM"}), "registered model"),
        (runs.Step("model", {"operation": "model", "values": {"model_id": "synthetic-candidate", "reason": "x"}}),
         "Type CONFIRM"),
        (runs.Step("force", {"operation": "force", "values": {"refresh_start": "2026-11-20",
                                                              "refresh_end": "2026-12-25"}}), "future"),
        (runs.Step("resolve"), "needs its parameters from the app"),
        (runs.Step("daily", game_date="tomorrow"), "Select an NBA date"),
        (runs.Step("market", offline=True), "no offline option"),
        (runs.Step("full", {"operation": "daily", "confirmation": "FULL"}), "another operation"),
    ):
        with pytest.raises(runs.RunRefused, match=message):
            _start(app_dir, root, [step])
    with pytest.raises(runs.RunRefused) as refused:
        _start(app_dir, root, [runs.Step("full", {"operation": "full", "values": {}, "confirmation": "full"})])
    assert refused.value.errors == ["Type FULL to confirm"]  # Each reason once.
    assert not (app_dir / "app").exists()


def test_runs_start_only_with_the_app_as_the_input_source(data_dir, root):  # noqa: F811
    with pytest.raises(runs.RunRefused, match="not the input source yet"):
        _start(data_dir, root, [runs.Step("evaluate")])


def test_a_second_start_is_refused_while_a_run_is_alive_and_a_dead_run_is_closed(app_dir, root):
    first = _start(app_dir, root, [runs.Step("evaluate")])
    active = app_dir / "app" / "runs" / "active.json"
    claimed = json.loads(active.read_text(encoding="utf-8"))
    assert claimed["run_id"] == first["run_id"] and claimed["pid"] is None
    # Just claimed, no process ID yet: still counts as running.
    with pytest.raises(runs.RunRefused, match="Test job is running"):
        _start(app_dir, root, [runs.Step("backup")])
    with pytest.raises(app_inputs.InputError):
        app_inputs.save_settings(app_dir, app_inputs.empty_settings())

    own = {"pid": os.getpid(), "pid_started": run_state.process_started(os.getpid())}
    active.write_text(json.dumps({**claimed, **own}), encoding="utf-8")
    with pytest.raises(runs.RunRefused, match="Test job is running"):
        _start(app_dir, root, [runs.Step("backup")])

    # The process has gone without finishing: the run is marked and the next start goes ahead.
    active.write_text(json.dumps({**claimed, "pid": 2 ** 30}), encoding="utf-8")
    second = _start(app_dir, root, [runs.Step("backup")])
    old = json.loads((app_dir / "app" / "runs" / first["run_id"] / "run.json").read_text(encoding="utf-8"))
    assert old["status"] == runs.UNEXPECTED and second["run_id"] != first["run_id"]
    # The interrupted claim is kept in the folder of its run.
    kept = json.loads((app_dir / "app" / "runs" / first["run_id"] / "interrupted_active.json").read_text("utf-8"))
    assert kept["pid"] == 2 ** 30 and json.loads(active.read_text("utf-8"))["run_id"] == second["run_id"]


def test_a_process_id_given_to_another_program_does_not_block_a_start(app_dir, root):
    first = _start(app_dir, root, [runs.Step("evaluate")])
    active = app_dir / "app" / "runs" / "active.json"
    claimed = json.loads(active.read_text(encoding="utf-8"))
    # This process is alive, but it is not the one the record names: after a restart the ID was used again.
    active.write_text(json.dumps({**claimed, "pid": os.getpid(), "pid_started": 1.0}), encoding="utf-8")
    assert runs.current_run(app_dir) is None
    assert _start(app_dir, root, [runs.Step("backup")])["run_id"] != first["run_id"]


def test_an_unreadable_claim_does_not_block_and_is_kept(app_dir, root):
    folder = app_dir / "app" / "runs"
    folder.mkdir(parents=True)
    (folder / "active.json").write_text("{half", encoding="utf-8")
    _start(app_dir, root, [runs.Step("evaluate")])
    kept, = folder.glob("interrupted_active_*.json")
    assert kept.read_text(encoding="utf-8") == "{half"


def test_a_run_that_started_keeps_its_claim_when_the_record_cannot_be_written(app_dir, root, monkeypatch):
    active = app_dir / "app" / "runs" / "active.json"
    write = run_state.write_record

    def held(path, value):  # Another program reads active.json for longer than the app waits.
        if path == active:
            raise PermissionError("held")
        write(path, value)

    monkeypatch.setattr(run_state, "write_record", held)
    monkeypatch.setattr(runs, "_spawn", lambda folder, root: os.getpid())
    first = runs.start_run(app_dir, [runs.Step("evaluate")], label="Test job", root=root)
    assert first["pid"] == os.getpid() and json.loads(active.read_text("utf-8"))["run_id"] == first["run_id"]
    with pytest.raises(runs.RunRefused, match="Test job is running"):
        runs.start_run(app_dir, [runs.Step("backup")], label="Second", root=root)


def test_a_claim_made_by_another_app_in_the_same_instant_is_not_overwritten(app_dir, root, monkeypatch):
    active = app_dir / "app" / "runs" / "active.json"
    active.parent.mkdir(parents=True, exist_ok=True)
    active.write_text("other", encoding="utf-8")
    monkeypatch.setattr(run_state, "active_run", lambda data_dir: None)  # It appeared just after the check.
    with pytest.raises(runs.RunRefused, match="Another run is starting"):
        _start(app_dir, root, [runs.Step("evaluate")])
    assert active.read_text(encoding="utf-8") == "other"


def test_a_start_names_the_operation_running_outside_the_app(app_dir, root):
    with run_state.exclusive_lock(run_state.lock_path(app_dir)):
        with pytest.raises(runs.RunRefused, match="started outside the app is running. Wait"):
            _start(app_dir, root, [runs.Step("backup")])
        run_state.write_mark(app_dir, "daily")
        with pytest.raises(runs.RunRefused, match=r"started outside the app is running \(daily\)"):
            _start(app_dir, root, [runs.Step("backup")])
        assert not (app_dir / "app" / "runs" / "active.json").exists()


def test_the_runner_runs_every_step_logs_them_and_releases_the_run(app_dir, root):
    record = _start(app_dir, root, [runs.Step("market"), runs.Step("q1")])
    folder = app_dir / "app" / "runs" / record["run_id"]
    _stub(folder, [1, 0])
    assert runs.execute(folder) == 1  # The q1 step still runs after the market step failed.
    finished = json.loads((folder / "run.json").read_text(encoding="utf-8"))
    assert [step["exit_code"] for step in finished["steps"]] == [1, 0]
    assert finished["status"] == runs.FAILED and finished["ended_at_utc"]
    assert not (app_dir / "app" / "runs" / "active.json").exists()
    result = runs.outcome(app_dir, finished)
    assert result["status_lines"] == ["Error | market stub | API requests 0", "Success | q1 stub | API requests 0"]
    assert set(result) == {"status_lines", "error_lines"}
    assert "=== Step 2 of 2: q1 ===" in runs.log_text(app_dir, finished)
    assert runs.recent_runs(app_dir)[0]["run_id"] == record["run_id"]
    assert runs.current_run(app_dir) is None


def test_launcher_arguments_are_a_list_with_only_the_options_that_apply(app_dir, root, tmp_path):
    model = {"operation": "model", "values": {"model_id": "synthetic-candidate", "reason": "Gate passed"},
             "confirmation": "CONFIRM"}
    record = _start(app_dir, root, [runs.Step("model", model)])
    arguments = record["steps"][0]["arguments"]
    assert arguments[:3] == ["python-stub", "-m", "nba_win_estimator.launcher"]
    assert arguments[arguments.index("--operation") + 1] == "model"
    assert arguments[arguments.index("--data-dir") + 1] == str(app_dir.resolve())
    assert "--confirm" in arguments
    request = Path(arguments[arguments.index("--request") + 1])
    assert request.parent.name == record["run_id"]
    assert json.loads(request.read_text(encoding="utf-8")) == {"format": 1, **model}
    assert all(isinstance(argument, str) for argument in arguments)

    (app_dir / "app" / "runs" / "active.json").unlink()
    record = _start(app_dir, root, [runs.Step("daily", game_date="2026-12-02"), runs.Step("fit-q1", offline=True)])
    daily, fit = (step["arguments"] for step in record["steps"])
    assert daily[daily.index("--date") + 1] == "2026-12-02" and "--offline" not in daily
    assert "--offline" in fit and "--confirm" not in fit and "--request" not in fit


def test_the_runner_is_spawned_detached_from_an_argument_list_without_a_shell(app_dir, root, monkeypatch):
    seen = {}

    class Process:
        pid = 4321

    def popen(arguments, **options):
        seen.update(arguments=arguments, options=options)
        return Process()

    monkeypatch.setattr(runs.subprocess, "Popen", popen)
    record = runs.start_run(app_dir, [runs.Step("evaluate")], label="Evaluate", root=root, today=TODAY)
    assert isinstance(seen["arguments"], list) and seen["options"]["shell"] is False
    assert seen["arguments"][1:3] == ["-m", "nba_win_estimator.app.runs"]
    assert seen["options"]["stdin"] is runs.subprocess.DEVNULL
    if os.name == "nt":
        assert seen["options"]["creationflags"] & 0x00000008  # DETACHED_PROCESS
    else:
        assert seen["options"]["start_new_session"] is True
    active = json.loads((app_dir / "app" / "runs" / "active.json").read_text(encoding="utf-8"))
    assert record["pid"] == active["pid"] == 4321


def test_launcher_steps_start_without_a_console_window(app_dir, root, monkeypatch):
    seen = []

    class Completed:
        returncode = 0

    def run(arguments, **options):
        seen.append(options)
        return Completed()

    record = _start(app_dir, root, [runs.Step("market"), runs.Step("q1")])
    monkeypatch.setattr(runs.subprocess, "run", run)
    assert runs.execute(app_dir / "app" / "runs" / record["run_id"]) == 0
    assert len(seen) == 2 and all(options["shell"] is False for options in seen)
    if os.name == "nt":
        assert all(options["creationflags"] & runs.CREATE_NO_WINDOW for options in seen)
    else:
        assert all("creationflags" not in options for options in seen)


def test_process_checks_work_on_every_platform():
    assert run_state.pid_alive(os.getpid()) is True
    assert run_state.pid_alive(2 ** 30) is False
    assert run_state.pid_alive(None) is False and run_state.pid_alive("12") is False


STUB_LAUNCHER = """
import argparse, os, pathlib, sys, time
parser = argparse.ArgumentParser()
parser.add_argument("--operation")
parser.add_argument("--data-dir")
options = parser.parse_args()
if os.name == "nt":  # 0 means there is no console window, so nothing pops up.
    import ctypes
    print("Console window:", ctypes.windll.kernel32.GetConsoleWindow())
gate = pathlib.Path(options.data_dir) / "stub_gate"
while not gate.exists():
    time.sleep(0.05)
print(f"Success | {options.operation} stub | API requests 0")
"""


def _wait_until(condition, seconds=60):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.1)
    assert condition()


def test_a_detached_run_executes_the_launcher_of_the_project_folder_and_releases_the_run(app_dir, root):
    (root / runs.LAUNCHER).write_text(STUB_LAUNCHER, encoding="utf-8")
    record = runs.start_run(app_dir, [runs.Step("evaluate")], label="Evaluate", root=root, today=TODAY)
    try:
        with pytest.raises(runs.RunRefused, match="Evaluate is running"):
            runs.start_run(app_dir, [runs.Step("backup")], label="Backup", root=root, today=TODAY)
    finally:
        (app_dir / "stub_gate").touch()
    _wait_until(lambda: runs.current_run(app_dir) is None)
    finished = runs.recent_runs(app_dir)[0]
    log = runs.log_text(app_dir, finished)
    assert finished["run_id"] == record["run_id"] and finished["status"] == runs.SUCCESS, log
    assert runs.outcome(app_dir, finished)["status_lines"] == ["Success | evaluate stub | API requests 0"]
    assert os.name != "nt" or "Console window: 0" in log, log
    assert not (app_dir / "app" / "runs" / "active.json").exists()


def test_a_run_goes_on_after_the_app_and_its_console_are_gone(app_dir, root):
    """Closing the browser, or the app itself, does not touch a run: it belongs to neither."""
    (root / runs.LAUNCHER).write_text(STUB_LAUNCHER, encoding="utf-8")
    code = ("import sys; from pathlib import Path; from nba_win_estimator.app import runs; "
            "runs.start_run(Path(sys.argv[1]), [runs.Step('evaluate')], label='Evaluate', root=Path(sys.argv[2]))")
    environment = {**os.environ, "PYTHONPATH": str(Path(runs.__file__).resolve().parents[2])}
    subprocess.run([sys.executable, "-c", code, str(app_dir), str(root)], check=True, env=environment, timeout=60)
    assert runs.current_run(app_dir) is not None  # The process that started it has ended.
    (app_dir / "stub_gate").touch()
    _wait_until(lambda: runs.current_run(app_dir) is None)
    assert runs.recent_runs(app_dir)[0]["status"] == runs.SUCCESS


@pytest.mark.skipif(os.name != "nt", reason="Windows process handles")
def test_a_finished_child_process_is_not_alive_on_windows():
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    process.wait()
    assert run_state.pid_alive(process.pid) is False
