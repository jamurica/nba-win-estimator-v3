"""The launcher: its arguments, its lock, the input source, interrupted runs and exit codes.

Most tests call it in this process with a stub operation. Those that need a second process start one without a network
key. Every fixture and key here is made up.
"""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from nba_win_estimator import app_inputs, control_panel, launcher, run_state
from nba_win_estimator.balldontlie import API_KEY_ENV

SOURCE = Path(launcher.__file__).resolve().parents[1]
DEAD = 2 ** 30  # No system gives a process this ID.


@pytest.fixture
def data(tmp_path, monkeypatch):
    """A data folder with a space in its path and the app as the input source."""
    folder = tmp_path / "my project" / "data folder"
    folder.mkdir(parents=True)
    app_inputs.write_source(folder)
    monkeypatch.setenv(API_KEY_ENV, "made-up-key")
    return folder


@pytest.fixture
def panel(monkeypatch):
    """Stands in for the operation: records its arguments and what the world looks like while it runs."""
    seen = []
    state = {"code": 0}

    def main(arguments, *, chosen, leftovers=""):
        folder = Path(arguments[arguments.index("--data-dir") + 1])
        chosen("backup" if arguments[0] == "menu" else arguments[0])
        seen.append({"arguments": arguments, "locked": run_state.launcher_running(folder),
                     "mark": run_state.read_mark(folder), "key": os.environ.get(API_KEY_ENV), "leftovers": leftovers})
        if isinstance(state["code"], BaseException):
            raise state["code"]
        if state["code"] is not None:
            sys.exit(state["code"])

    monkeypatch.setattr(control_panel, "main", main)
    seen_state = type("Panel", (), {"seen": seen, "state": state})
    return seen_state


def _process(data, *arguments, **options):
    environment = {**os.environ, "PYTHONPATH": str(SOURCE), API_KEY_ENV: "made-up-key"}
    return subprocess.Popen([sys.executable, "-m", "nba_win_estimator.launcher", "--data-dir", str(data), *arguments],
                            env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, **options)


def _wait_until(condition, seconds=60):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert condition()


# --- Arguments ----------------------------------------------------------------------------------------------------


def test_the_operation_runs_under_the_lock_and_the_marks_are_gone_afterwards(data, panel):
    assert launcher.main(["--operation", "daily", "--data-dir", str(data), "--date", "2026-12-02"]) == 0
    call, = panel.seen
    assert call["arguments"] == ["daily", "--data-dir", str(data), "--date", "2026-12-02"]
    assert call["locked"] and call["mark"]["operation"] == "daily" and call["mark"]["pid"] == os.getpid()
    assert not run_state.launcher_running(data) and run_state.read_mark(data) is None


def test_the_option_names_of_the_powershell_launcher_still_work(data, panel, capsys):
    assert launcher.main(["-Operation", "Fit-Q1", "-DataDirectory", str(data), "-Offline", "-SkipWorkbookSync"]) == 0
    assert panel.seen[0]["arguments"] == ["fit-q1", "--data-dir", str(data), "--offline"]
    assert "no workbook is refreshed" in capsys.readouterr().out
    assert launcher.main(["-DataDirectory", str(data), "-WorkbookPath", "Book.xlsx"]) == 1
    assert "-WorkbookPath was removed in version 5" in capsys.readouterr().err
    assert len(panel.seen) == 1


def test_the_recipe_of_a_new_ensemble_is_passed_only_when_it_was_chosen(data, panel):
    assert launcher.main(["--operation", "train-ensemble", "--data-dir", str(data)]) == 0
    assert launcher.main(["--operation", "train-ensemble", "--data-dir", str(data), "--recipe", "four"]) == 0
    assert [call["arguments"][3:] for call in panel.seen] == [[], ["--recipe", "four"]]


def test_the_reason_and_the_code_of_a_confirmed_list_are_passed_on(data, panel):
    for operation, options in (("train", ["--reason", "A new season"]), ("fit-q1", ["--accept", "0123abcd"]),
                               ("train-ensemble", ["--reason", "Files were damaged", "--accept", "0123abcd"])):
        assert launcher.main(["--operation", operation, "--data-dir", str(data), *options]) == 0
        assert panel.seen[-1]["arguments"][3:] == options


@pytest.mark.parametrize(("arguments", "message"), [
    (["--operation", "dayly"], "Unknown operation 'dayly'"),
    (["--operation"], "expected one argument"),
    (["--nonsense"], "nrecognized arguments"),
    (["--date", "tomorrow"], "not valid. Write it as YYYY-MM-DD"),
    (["--confirm"], "--confirm applies only"),
    (["--operation", "daily", "--confirm", "--request", __file__], "--confirm applies only"),
    (["--operation", "full", "--request", "missing.json"], "existing request file"),
    (["--operation", "train-ensemble", "--recipe", "six"], "invalid choice: 'six'"),
    (["--operation", "daily", "--recipe", "four"], "--recipe applies only to train-ensemble"),
    (["--operation", "train-ensemble", "--recipe", "four", "--request", __file__], "--recipe applies only"),
    (["--operation", "daily", "--reason", "x"], "--reason applies only to train and train-ensemble"),
    (["--operation", "train", "--accept", "0123abcd"], "--accept applies only to train-ensemble and fit-q1"),
    (["--operation", "fit-q1", "--accept", "0123abcd", "--request", __file__], "--accept applies only"),
])
def test_wrong_arguments_stop_before_the_lock(data, panel, capsys, arguments, message):
    assert launcher.main(["--data-dir", str(data), *arguments]) == 1
    error = capsys.readouterr().err
    assert error.startswith("Not started. ") and message in error
    assert not panel.seen and not run_state.lock_path(data).exists()


def test_an_installed_copy_needs_the_data_folder_named(tmp_path, panel, capsys, monkeypatch):
    monkeypatch.setattr(launcher, "project_root", lambda: tmp_path)
    assert launcher.main([]) == 1
    assert "Name the data folder with --data-dir" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == [] and not panel.seen


@pytest.mark.parametrize("used", [*launcher.USED, None])
def test_only_an_unused_data_folder_starts_with_the_app_as_its_source(tmp_path, panel, used):
    fit = tmp_path / "exports" / "current" / "model.json"  # The frozen fit comes before the first Daily Update.
    fit.parent.mkdir(parents=True)
    fit.write_text("{}", encoding="utf-8")
    if used is not None:
        (tmp_path / used).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / used).write_text("{}", encoding="utf-8")
    assert launcher.main(["--data-dir", str(tmp_path)]) == (0 if used is None else 1)
    assert len(panel.seen) == (used is None)


def test_a_missing_data_folder_is_refused_and_not_created(tmp_path, panel, capsys):
    assert launcher.main(["--data-dir", str(tmp_path / "typo")]) == 1
    assert "does not exist" in capsys.readouterr().err
    assert not (tmp_path / "typo").exists() and not panel.seen


@pytest.mark.parametrize(("ending", "code"), [
    (0, 0), (None, 0), (1, 1), (7, 1), (RuntimeError("broken"), 1), (KeyboardInterrupt(), 1)])
def test_every_ending_is_exit_code_0_or_1_and_frees_the_lock(data, panel, capsys, ending, code):
    panel.state["code"] = ending
    assert launcher.main(["--operation", "evaluate", "--data-dir", str(data)]) == code
    assert ("Operation failed. See the status above." in capsys.readouterr().err) is bool(code)
    assert not run_state.launcher_running(data) and run_state.read_mark(data) is None


def test_the_menu_records_the_chosen_operation(data, panel):
    assert launcher.main(["--menu", "--data-dir", str(data)]) == 0
    assert panel.seen[0]["arguments"][0] == "menu" and panel.seen[0]["mark"]["operation"] == "backup"


# --- The API key --------------------------------------------------------------------------------------------------


def test_the_key_comes_from_the_process_and_else_from_the_user_environment(data, panel, monkeypatch):
    monkeypatch.setattr(launcher, "user_api_key", lambda: "from-the-user-environment")
    launcher.main(["--operation", "key", "--data-dir", str(data)])
    monkeypatch.delenv(API_KEY_ENV)
    launcher.main(["--operation", "key", "--data-dir", str(data)])
    assert [call["key"] for call in panel.seen] == ["made-up-key", "from-the-user-environment"]
    assert API_KEY_ENV not in os.environ  # Restored, as the old launcher did.


# --- The input source ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("content", ['{"format": 1, "input_source": "workbook"}', None, "{half"])
def test_nothing_runs_and_nothing_switches_until_the_app_is_the_input_source(data, panel, capsys, content):
    path = app_inputs.inputs_dir(data) / app_inputs.SOURCE_FILE
    if content is None:
        path.unlink()
    else:
        path.write_text(content, encoding="utf-8")
    before = {item: item.read_bytes() for item in data.rglob("*") if item.is_file()}
    assert launcher.main(["--data-dir", str(data)]) == 1
    error = capsys.readouterr().err
    assert "Data status" in error and not panel.seen
    assert {item: item.read_bytes() for item in data.rglob("*") if item.is_file()} == before


def test_a_new_data_folder_starts_with_the_app(tmp_path, panel):
    folder = tmp_path / "new"
    folder.mkdir()
    assert launcher.main(["--operation", "key", "--data-dir", str(folder)]) == 0
    assert app_inputs.input_source(folder) == "app"


# --- The lock and a second start ----------------------------------------------------------------------------------


def test_a_second_launcher_is_refused_and_told_what_runs(data, panel, capsys):
    first = _process(data, "--menu")  # It waits for a choice and holds the lock.
    try:
        _wait_until(lambda: run_state.read_mark(data) is not None or first.poll() is not None)
        assert launcher.main(["--operation", "daily", "--data-dir", str(data)]) == 1
        error = capsys.readouterr().err
        assert "already running" in error and "menu" in error and f"process {run_state.read_mark(data)['pid']}" in error
        assert not panel.seen
    finally:
        output, _ = first.communicate("0\n", timeout=60)
    assert first.returncode == 0, output
    assert launcher.main(["--operation", "daily", "--data-dir", str(data)]) == 0


@pytest.mark.skipif(os.name != "nt" or shutil.which("powershell.exe") is None, reason="Windows PowerShell is required")
def test_the_old_powershell_launcher_and_this_one_exclude_each_other(data, panel, capsys, monkeypatch):
    lock = run_state.lock_path(data)
    lock.parent.mkdir(parents=True)
    monkeypatch.setenv("LOCK_UNDER_TEST", str(lock))
    # The call of update_forecasts.ps1 up to v4.9.1.
    open_lock = ("[System.IO.File]::Open($env:LOCK_UNDER_TEST, [System.IO.FileMode]::OpenOrCreate, "
                 "[System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)")
    command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command"]
    old = subprocess.Popen([*command, f"$s = {open_lock}; 'held'; [Console]::In.ReadLine() | Out-Null; $s.Dispose()"],
                           stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert old.stdout.readline().strip() == "held"
        assert run_state.launcher_running(data)
        assert launcher.main(["--data-dir", str(data)]) == 1
        assert "already running" in capsys.readouterr().err and not panel.seen
    finally:
        old.communicate("\n", timeout=60)
    with run_state.exclusive_lock(lock):
        refused = subprocess.run([*command, f"try {{ $s = {open_lock}; 'opened' }} catch {{ 'refused' }}"],
                                 capture_output=True, text=True, timeout=60)
    assert refused.stdout.strip() == "refused"


def test_a_short_look_at_the_lock_file_does_not_refuse_a_start(data, panel):
    lock = run_state.lock_path(data)
    lock.parent.mkdir(parents=True)
    held, free = threading.Event(), threading.Event()

    def look():
        with run_state.exclusive_lock(lock):
            held.set()
            free.wait(0.3)

    reader = threading.Thread(target=look)
    reader.start()
    held.wait(10)
    assert launcher.main(["--data-dir", str(data)]) == 0
    reader.join()


# --- An interrupted run -------------------------------------------------------------------------------------------


def test_a_killed_launcher_frees_the_lock_is_reported_and_blocks_nothing(data, panel, capsys):
    first = _process(data, "--menu")
    _wait_until(lambda: run_state.read_mark(data) is not None or first.poll() is not None)
    menu = run_state.read_mark(data)
    first.kill()
    first.communicate(timeout=60)
    _wait_until(lambda: not run_state.pid_alive(menu["pid"]))
    assert run_state.lock_path(data).is_file() and not run_state.launcher_running(data)
    # Only the menu was open: nothing had been chosen, so nothing was interrupted.
    assert menu["operation"] == "menu" and run_state.leftovers(data) == []
    interrupted = {**menu, "operation": "evaluate"}
    run_state.write_record(data / run_state.MARK, interrupted)
    leftover, = run_state.leftovers(data)
    assert leftover.kind == "launcher" and "did not finish: evaluate" in leftover.text

    assert launcher.main(["--operation", "daily", "--data-dir", str(data)]) == 0
    assert "Left by an earlier run" in capsys.readouterr().out and len(panel.seen) == 1
    kept, = (data / run_state.INTERRUPTED).glob("launcher_*.json")  # Moved aside, not deleted.
    assert json.loads(kept.read_text(encoding="utf-8")) == interrupted
    assert run_state.leftovers(data) == []


@pytest.mark.parametrize("started", ["2026-12-01T00:00:00+00:00", "0001-01-01T00:00:00", "9999-12-31T23:59:59", "?"])
def test_an_old_record_that_cannot_be_moved_does_not_stop_the_operation(data, panel, capsys, monkeypatch, started):
    run_state.write_record(data / run_state.MARK, {"operation": "daily", "pid": DEAD, "started_at_utc": started})
    (data / run_state.INTERRUPTED).write_text("a file where the folder should be", encoding="utf-8")
    assert launcher.main(["--data-dir", str(data)]) == 0
    assert len(panel.seen) == 1 and "The operation runs all the same" in capsys.readouterr().out


@pytest.mark.skipif(os.name != "nt", reason="Only Windows refuses to move a file another program reads")
def test_an_old_record_held_by_another_program_does_not_stop_the_operation(data, panel, monkeypatch):
    monkeypatch.setattr(run_state, "LOCK_WAIT_SECONDS", 0.1)
    run_state.write_record(data / run_state.MARK, {"operation": "daily", "pid": DEAD})
    with (data / run_state.MARK).open("rb"):
        assert launcher.main(["--data-dir", str(data)]) == 0
    assert len(panel.seen) == 1


def test_leftovers_are_named_in_plain_words_and_nothing_is_deleted(data):
    out = data / "exports" / "current"
    out.mkdir(parents=True)
    outputs = data.parent / "outputs"
    (outputs / ".excel-1").mkdir(parents=True)
    (outputs / ".excel-1" / "previous.xlsx").write_bytes(b"workbook")
    (outputs / ".excel-2").mkdir()
    for name, files in (("journal_and_models_1", ["receipt.json"]), ("journal_and_models_2", [])):
        (data / "backups" / name).mkdir(parents=True)
        for file in files:
            (data / "backups" / name / file).write_text("{}", encoding="utf-8")
    (data / "cache" / "nba" / "v32-refresh-x").mkdir(parents=True)
    runs = data / run_state.RUNS
    runs.mkdir(parents=True)
    (runs / "active.json").write_text(json.dumps({
        "run_id": "20261201T000000Z-abcdef", "label": "Daily Update", "pid": DEAD,
        "claimed_at_utc": "2026-12-01T00:00:00+00:00"}), encoding="utf-8")
    (out / "old.csv.tmp").write_text("half", encoding="utf-8")
    (out / "forecast_ledger.sqlite3-journal").write_bytes(b"undo")
    (out / "saving_now.csv.tmp").write_text("half", encoding="utf-8")
    for path in (out / "old.csv.tmp", out / "forecast_ledger.sqlite3-journal", data / "cache" / "nba" / "v32-refresh-x",
                 data / "backups" / "journal_and_models_1", data / "backups" / "journal_and_models_2"):
        os.utime(path, (0, 0))
    before = sorted(data.parent.rglob("*"))
    found = {(item.kind, item.path.name): item.text for item in run_state.leftovers(data)}
    assert set(found) == {("run", "active.json"), ("journal", "forecast_ledger.sqlite3-journal"),
                          ("temporary", "old.csv.tmp"), ("backup", "journal_and_models_2"), ("download", "v32-refresh-x"),
                          ("workbook", ".excel-1"), ("workbook", ".excel-2")}
    assert "Do NOT delete" in found["journal", "forecast_ledger.sqlite3-journal"]
    assert "previous.xlsx, your workbook" in found["workbook", ".excel-1"]
    assert "Daily Update, started 2026-12-01 00:00 UTC" in found["run", "active.json"]
    assert sorted(data.parent.rglob("*")) == before


def test_the_operation_hears_what_an_interrupted_run_left_and_nothing_is_deleted(data, panel):
    out = data / "exports" / "current"
    out.mkdir(parents=True)
    assert launcher.main(["--data-dir", str(data)]) == 0 and panel.seen[-1]["leftovers"] == ""
    (data.parent / "outputs" / ".excel-v32-1").mkdir(parents=True)
    for number in range(5):
        (out / f"old{number}.csv.tmp").write_text("half", encoding="utf-8")
        os.utime(out / f"old{number}.csv.tmp", (0, 0))
    before = sorted(data.parent.rglob("*.tmp"))
    assert launcher.main(["--data-dir", str(data)]) == 0
    text = panel.seen[-1]["leftovers"]
    assert text.startswith("Left by an interrupted run: ") and ".excel-v32-1" in text
    assert "5 " in text and "old2.csv.tmp and 2 more" in text and "old3" not in text
    assert "Nothing was deleted" in text and sorted(data.parent.rglob("*.tmp")) == before and len(before) == 5
    assert run_state.leftover_summary([]) == ""


def test_the_owner_of_a_record_is_checked_by_its_start_time_too():
    own = {"pid": os.getpid(), "pid_started": run_state.process_started(os.getpid())}
    if own["pid_started"] is None:
        pytest.skip("This system does not say when a process started")
    assert run_state.owner_alive(own)
    assert not run_state.owner_alive({**own, "pid_started": own["pid_started"] - 3600})
    # Records of v4.9.1 have no start time; the time of the claim decides.
    assert not run_state.owner_alive({"pid": os.getpid(), "claimed_at_utc": "2020-01-01T00:00:00+00:00"})
    assert not run_state.owner_alive({"pid": DEAD})


# --- The real control panel in a second process ---------------------------------------------------------------------


def test_real_operations_end_with_their_status_line_and_exit_code(data):
    good, failing = _process(data, "--operation", "key"), _process(data.parent / "nothing", "--operation", "key")
    output, _ = good.communicate(timeout=60)
    assert good.returncode == 0 and "BALLDONTLIE key is configured." in output and "made-up-key" not in output
    failing.communicate(timeout=60)
    assert failing.returncode == 1
    failed = _process(data, "--operation", "manual")  # No fitted model in this folder.
    output, _ = failed.communicate(timeout=60)
    assert failed.returncode == 1 and "Error | " in output and "Operation failed. See the status above." in output
    assert (data / "exports" / "current" / "operation_log.csv").is_file()


@pytest.mark.skipif(os.name != "nt", reason="update_forecasts.cmd is a Windows file")
def test_the_double_click_file_passes_the_menu_choice_and_the_exit_code(tmp_path):
    root = tmp_path / "project with spaces"
    text = (SOURCE.parent / "update_forecasts.cmd").read_text(encoding="utf-8")
    assert "powershell" not in text.lower()
    package = root / "src" / "nba_win_estimator"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "launcher.py").write_text("import sys; print('ARGS', sys.argv[1:]); sys.exit(len(sys.argv) - 2)\n",
                                         encoding="utf-8")
    # The folder has no Python of its own, so the copy of the file uses the one that runs this test.
    text = text.replace("%~dp0.venv\\Scripts\\python.exe", sys.executable)
    (root / "update_forecasts.cmd").write_text(text, encoding="utf-8")
    start = f'cmd.exe /d /s /c ""{root / "update_forecasts.cmd"}"'
    result = subprocess.run(start + '"', input="\n", capture_output=True, text=True, timeout=60)
    assert "ARGS ['--menu']" in result.stdout and result.returncode == 0, result.stdout + result.stderr
    result = subprocess.run(start + ' x"', input="\n", capture_output=True, text=True, timeout=60)
    assert "ARGS ['--menu', 'x']" in result.stdout and result.returncode == 1
