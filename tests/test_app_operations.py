"""Operations started from the app: the whitelist, request checks, the exclusive start and the detached runner.

The runner tests replace each step's launcher command with a short Python stub, so they run on Linux CI too.
"""

import json
import os
import re
import sys
from datetime import date
from pathlib import Path

import pytest
from test_app_inputs import data_dir as data_dir  # noqa: F401 (pytest fixture)

from nba_win_estimator import app_inputs, control_panel
from nba_win_estimator.app import runs

REPOSITORY = Path(__file__).resolve().parents[1]
TODAY = date(2026, 12, 1)


@pytest.fixture
def app_dir(data_dir):  # noqa: F811
    app_inputs.set_input_source(data_dir, "app")
    return data_dir


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    (folder / runs.LAUNCHER).write_text("# stub launcher\n", encoding="utf-8")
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
                             f"print('  Refreshed     Book.xlsx  [V41]  sync_excel_v32.ps1 (view-only refresh)'); "
                             f"raise SystemExit({code})"]
    path.write_text(json.dumps(record), encoding="utf-8")


def test_the_whitelist_is_every_launcher_and_control_panel_operation():
    assert set(runs.OPERATIONS) == set(control_panel.OPERATIONS)
    script = (REPOSITORY / "update_forecasts.ps1").read_text(encoding="utf-8")
    validate_set = re.search(r"\[ValidateSet\(([^)]*)\)\]\s*\[string\]\$Operation", script, re.S)[1]
    assert set(re.findall(r"'([^']+)'", validate_set)) == set(runs.OPERATIONS)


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
    with pytest.raises(runs.RunRefused, match="input source is the workbooks"):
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

    active.write_text(json.dumps({**claimed, "pid": os.getpid()}), encoding="utf-8")
    with pytest.raises(runs.RunRefused, match="Test job is running"):
        _start(app_dir, root, [runs.Step("backup")])

    # The process has gone without finishing: the run is marked and the next start goes ahead.
    active.write_text(json.dumps({**claimed, "pid": 2 ** 30}), encoding="utf-8")
    second = _start(app_dir, root, [runs.Step("backup")])
    old = json.loads((app_dir / "app" / "runs" / first["run_id"] / "run.json").read_text(encoding="utf-8"))
    assert old["status"] == runs.UNEXPECTED and second["run_id"] != first["run_id"]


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
    assert len(result["workbook_lines"]) == 2
    assert "=== Step 2 of 2: q1 ===" in runs.log_text(app_dir, finished)
    assert runs.recent_runs(app_dir)[0]["run_id"] == record["run_id"]
    assert runs.current_run(app_dir) is None


def test_launcher_arguments_are_a_list_with_only_the_options_that_apply(app_dir, root, tmp_path):
    model = {"operation": "model", "values": {"model_id": "synthetic-candidate", "reason": "Gate passed"},
             "confirmation": "CONFIRM"}
    record = _start(app_dir, root, [runs.Step("model", model)], skip_refresh=True)
    arguments = record["steps"][0]["arguments"]
    assert arguments[arguments.index("-Operation") + 1] == "model"
    assert arguments[arguments.index("-PythonPath") + 1] == "python-stub"
    assert arguments[arguments.index("-DataDirectory") + 1] == str(app_dir.resolve())
    assert "-SkipWorkbookSync" in arguments and "-Confirm" in arguments
    request = Path(arguments[arguments.index("-Request") + 1])
    assert request.parent.name == record["run_id"]
    assert json.loads(request.read_text(encoding="utf-8")) == {"format": 1, **model}
    assert all(isinstance(argument, str) for argument in arguments)

    (app_dir / "app" / "runs" / "active.json").unlink()
    default_root = app_dir.parent  # The data directory is <root>\data: no -DataDirectory.
    (default_root / runs.LAUNCHER).write_text("# stub\n", encoding="utf-8")
    data = default_root / "data"
    data.mkdir(exist_ok=True)
    app_inputs.set_input_source(data, "app")
    record = runs.start_run(data, [runs.Step("daily", game_date="2026-12-02"), runs.Step("fit-q1", offline=True)],
                            label="Two", root=default_root, python="python-stub", today=TODAY, spawn=False)
    daily, fit = (step["arguments"] for step in record["steps"])
    assert "-DataDirectory" not in daily and daily[daily.index("-GameDate") + 1] == "2026-12-02"
    assert "-Offline" in fit and "-Confirm" not in fit and "-Request" not in fit and "-SkipWorkbookSync" not in fit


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
    assert app_inputs.pid_alive(os.getpid()) is True
    assert app_inputs.pid_alive(2 ** 30) is False
    assert app_inputs.pid_alive(None) is False and app_inputs.pid_alive("12") is False


@pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell and detached processes")
def test_a_detached_run_executes_a_stub_launcher_and_releases_the_run_on_windows(app_dir, root):
    import time

    # The stub reports its console window: 0 means PowerShell runs without one, so nothing pops up.
    (root / runs.LAUNCHER).write_text(
        "param([string]$Operation, [string]$PythonPath, [string]$DataDirectory, [switch]$SkipWorkbookSync)\n"
        "Add-Type -Namespace Stub -Name Console -MemberDefinition "
        "'[DllImport(\"kernel32.dll\")] public static extern IntPtr GetConsoleWindow();'\n"
        "Write-Host \"Console window: $([Stub.Console]::GetConsoleWindow())\"\n"
        "Write-Host \"Input source: app (stub). Workbook input sheets were not read.\"\n"
        "Write-Host \"Success | $Operation stub | API requests 0\"\n"
        "exit 0\n", encoding="utf-8")
    record = runs.start_run(app_dir, [runs.Step("evaluate")], label="Evaluate", root=root, today=TODAY,
                            skip_refresh=True)
    with pytest.raises(runs.RunRefused, match="Evaluate is running"):
        runs.start_run(app_dir, [runs.Step("backup")], label="Backup", root=root, today=TODAY)
    deadline = time.monotonic() + 60
    while runs.current_run(app_dir) is not None and time.monotonic() < deadline:
        time.sleep(0.5)
    finished = runs.recent_runs(app_dir)[0]
    assert finished["run_id"] == record["run_id"] and finished["status"] == runs.SUCCESS, runs.log_text(app_dir, finished)
    assert runs.outcome(app_dir, finished)["status_lines"] == ["Success | evaluate stub | API requests 0"]
    assert "Console window: 0" in runs.log_text(app_dir, finished), runs.log_text(app_dir, finished)
    assert not (app_dir / "app" / "runs" / "active.json").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows process handles")
def test_a_finished_child_process_is_not_alive_on_windows():
    import subprocess

    process = subprocess.Popen([sys.executable, "-c", "pass"])
    process.wait()
    assert app_inputs.pid_alive(process.pid) is False
