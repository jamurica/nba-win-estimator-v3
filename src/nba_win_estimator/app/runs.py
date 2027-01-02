"""Launcher runs started from the app: one detached process per job, its log and its record under data/app/runs.

A job is one or more launcher operations run in order (Import now is ``market`` then ``q1``). ``start_run`` checks
every value before anything starts:
- operation codes come from a fixed whitelist;
- per-run requests are validated against the registry and conflict exports;
- the input source must be the app.

It then claims ``active.json`` with an exclusive create and spawns ``python -m nba_win_estimator.app.runs <run
folder>`` detached. That process runs ``python -m nba_win_estimator.launcher`` once per step from an argument list
(never through a shell) and without a console window, writes ``output.log`` and ``run.json`` and releases
``active.json`` at the end. The launcher keeps its own lock and checks the typed confirmation words again.

A run whose process is gone never blocks the next one. Its ``active.json`` stays until then, and is moved into the
folder of its run (``run_state`` decides whether a process is still the one a record names). This module does not import
Streamlit.
"""

import json
import os
import re
import secrets
import subprocess
import sys
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from .. import app_inputs, run_state
from ..demo_guard import refuse_on_demo
from ..forecast_ledger import utc_text

# Every operation code, as in control_panel.OPERATIONS.
OPERATIONS = (
    "daily", "manual", "force", "full", "rebuild", "train", "evaluate", "model", "backup", "resolve", "key",
    "train-ensemble", "evaluate-ensemble", "market", "q1", "fit-q1", "train-q1", "evaluate-q1", "model-q1",
    "odds-check",
)
OFFLINE_OPERATIONS = ("fit-q1", "train-q1")
DATED_OPERATIONS = ("daily",)
# Operations whose parameters come only from a request (app_inputs.REQUEST_FIELDS lists what each may carry).
REQUEST_OPERATIONS = ("model", "model-q1", "force", "resolve", "full")
LAUNCHER = Path("src") / "nba_win_estimator" / "launcher.py"
OUTSIDE = "A launcher operation started outside the app is running"
ROOT_ENV = "NBA_APP_LAUNCHER_ROOT"
STARTING_GRACE_SECONDS = 60
RUNNING, SUCCESS, FAILED, UNEXPECTED = "running", "Success", "Failed", "Ended unexpectedly"
_RUN_ID = re.compile(r"\d{8}T\d{6}Z-[0-9a-f]{6}")
_STATUS_LINE = re.compile(r"^(Success|Review|Error) \| ")


class RunRefused(ValueError):
    """The run was not started; nothing was written or spawned."""

    def __init__(self, errors: Sequence[str]):
        self.errors = list(errors)
        super().__init__("; ".join(self.errors))


@dataclass(frozen=True, slots=True)
class Step:
    """One launcher operation of a job and the values passed with it."""

    operation: str
    request: Mapping | None = None
    game_date: str | None = None
    offline: bool = False
    unattended: bool = False  # Only Daily Update by itself: it trains and confirms nothing.
    values: dict = field(default_factory=dict)  # Display only: what the request carries.


def launcher_root() -> Path:
    """The project folder whose launcher runs: the variable NBA_APP_LAUNCHER_ROOT, or this checkout."""
    configured = os.environ.get(ROOT_ENV)
    return Path(configured).resolve() if configured else Path(__file__).resolve().parents[3]


def _now_text(now: datetime | None = None) -> str:
    return utc_text(now or datetime.now(UTC))


def _write(path: Path, value: Mapping) -> None:
    run_state.write_record(path, value)


def _read(path: Path) -> dict | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


# --- Checks before a run ----------------------------------------------------------------------------------------


def step_errors(data_dir: Path, step: Step, *, today: date | None = None) -> list[str]:
    """Every reason a step cannot start: an unknown operation, a bad date or option, or an invalid request."""
    if step.operation not in OPERATIONS:
        return [f"Unknown operation {step.operation!r}"]
    errors = []
    if step.offline and step.operation not in OFFLINE_OPERATIONS:
        errors.append(f"{step.operation} has no offline option")
    if step.unattended and step.operation != "daily":
        errors.append("Only Daily Update can run by itself")
    if step.game_date is not None:
        if step.operation not in DATED_OPERATIONS:
            errors.append(f"{step.operation} takes no NBA date")
        else:
            try:
                date.fromisoformat(step.game_date)
            except (TypeError, ValueError):
                errors.append("Select an NBA date")
    if step.request is None:
        if step.operation in REQUEST_OPERATIONS:
            errors.append(f"{step.operation} needs its parameters from the app")
        return errors
    request = {"format": app_inputs.FORMAT, **step.request}
    if request.get("operation") != step.operation:
        errors.append("The request was written for another operation")
    if step.operation in app_inputs.CONFIRMATION_WORDS and \
            request.get("confirmation") != app_inputs.CONFIRMATION_WORDS[step.operation]:
        errors.append(f"Type {app_inputs.CONFIRMATION_WORDS[step.operation]} to confirm")
    errors.extend(app_inputs.request_errors(data_dir, request, today=today))
    return list(dict.fromkeys(errors))  # Each reason once.


def _arguments(data_dir: Path, step: Step, *, request_path: Path | None, python: str) -> list[str]:
    """The launcher command of one step, as an argument list."""
    arguments = [python, "-m", "nba_win_estimator.launcher", "--operation", step.operation,
                 "--data-dir", str(Path(data_dir).resolve())]
    if step.game_date:
        arguments += ["--date", step.game_date]
    if step.offline:
        arguments.append("--offline")
    if step.unattended:
        arguments.append("--unattended")
    if request_path is not None:
        arguments += ["--request", str(request_path.resolve())]
        if step.operation in app_inputs.CONFIRMATION_WORDS:
            arguments.append("--confirm")
    return arguments


# --- The active run ---------------------------------------------------------------------------------------------


def _active_path(data_dir: Path) -> Path:
    return app_inputs.runs_dir(data_dir) / run_state.ACTIVE_FILE


def run_folder(data_dir: Path, run_id: str) -> Path:
    return _run_dir(data_dir, run_id)


def _run_dir(data_dir: Path, run_id: str) -> Path:
    if not _RUN_ID.fullmatch(run_id or ""):
        raise ValueError("Invalid run ID")
    return app_inputs.runs_dir(data_dir) / run_id


def _record_of(data_dir: Path, active: Mapping) -> tuple[Path, dict | None]:
    """The run record active.json names; the runs folder and None when it names none."""
    run_id = active.get("run_id")
    if isinstance(run_id, str) and _RUN_ID.fullmatch(run_id):
        path = _run_dir(data_dir, run_id) / "run.json"
        return path, _read(path)
    return app_inputs.runs_dir(data_dir) / "run.json", None


def current_run(data_dir: Path) -> dict | None:
    """The app's running job, or None. A run whose process is gone is marked as ended unexpectedly here."""
    active = run_state.active_run(data_dir)
    if active is None:
        return None
    alive = run_state.run_alive(data_dir, active, STARTING_GRACE_SECONDS)
    path, record = _record_of(data_dir, active)
    if alive:
        return record or dict(active)
    if record and record.get("status") in (RUNNING, "starting"):
        record.update(status=UNEXPECTED, ended_at_utc=_now_text())
        _write(path, record)
    return None


def _set_aside(data_dir: Path, active: Mapping) -> None:
    """Move the active.json of a run whose process is gone into the folder of that run, so a new run can start."""
    path, record = _record_of(data_dir, active)
    run_state.move_record(_active_path(data_dir), path.with_name(
        "interrupted_active.json" if record is not None else f"interrupted_active_{secrets.token_hex(3)}.json"))


def busy_reason(data_dir: Path) -> str | None:
    """Why a run cannot start now, or None."""
    run = current_run(data_dir)
    if run is not None:
        return f'{run.get("label") or "An operation"} is running. Wait for it to finish.'
    if run_state.launcher_running(data_dir):
        return f"{OUTSIDE}{outside_operation(data_dir)}. Wait for it to finish."
    return None


def outside_operation(data_dir: Path) -> str:
    """What the launcher outside the app runs, when it says so (the launcher of v4.9.1 does not)."""
    mark = run_state.read_mark(data_dir) or {}
    if not run_state.owner_alive(mark, since="started_at_utc"):
        return ""
    if mark.get("operation") == "menu":
        return " (its menu window is open)"
    return f" ({mark.get('operation')})"


def _claim(data_dir: Path, run_id: str, label: str) -> None:
    path = _active_path(data_dir)
    try:
        # One claim at a time, so that two starts cannot both set the same interrupted run aside.
        with run_state.exclusive_lock(path.with_name("claim.lock")):
            reason = busy_reason(data_dir)
            if reason:
                raise RunRefused([reason])
            active = run_state.active_run(data_dir)
            if active is not None:
                _set_aside(data_dir, active)
            # The app of v4.9.1 does not know claim.lock, so the file itself must be new as well.
            run_state.create_record(path, {"format": app_inputs.FORMAT, "run_id": run_id, "label": label,
                                           "pid": None, "claimed_at_utc": _now_text()})
    except (run_state.LockHeld, FileExistsError):
        raise RunRefused(["Another run is starting. Try again in a moment."]) from None


# --- Starting a run ---------------------------------------------------------------------------------------------


def start_run(data_dir: Path, steps: Sequence[Step], *, label: str, root: Path | None = None,
              python: str | None = None, today: date | None = None, spawn: bool = True) -> dict:
    """Check every step, claim the active run and start the detached runner. Returns the run record."""
    refuse_on_demo()
    data_dir = Path(data_dir)
    root = root or launcher_root()
    errors = [] if steps else ["Select an operation"]
    try:
        if app_inputs.input_source(data_dir) != app_inputs.APP:
            errors.append("The app is not the input source yet. Switch to it on the Data status page first.")
    except ValueError as error:
        errors.append(str(error))
    for step in steps:
        errors.extend(step_errors(data_dir, step, today=today))
    if not (root / LAUNCHER).is_file():
        errors.append(f"{LAUNCHER.as_posix()} was not found in {root}")
    if errors:
        raise RunRefused(errors)
    reason = busy_reason(data_dir)
    if reason:
        raise RunRefused([reason])

    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(3)
    _claim(data_dir, run_id, label)
    folder = _run_dir(data_dir, run_id)
    try:
        folder.mkdir(parents=True)
        planned = []
        for index, step in enumerate(steps, start=1):
            request_path = None
            if step.request is not None:
                request_path = folder / f"request_{index}.json"
                _write(request_path, {"format": app_inputs.FORMAT, **step.request})
            planned.append({
                "operation": step.operation, "values": dict(step.values),
                "arguments": _arguments(data_dir, step, request_path=request_path, python=python or sys.executable),
                "exit_code": None, "started_at_utc": None, "ended_at_utc": None,
            })
        record = {"format": app_inputs.FORMAT, "run_id": run_id, "label": label, "status": "starting",
                  "root": str(root), "data_dir": str(data_dir.resolve()),
                  "started_at_utc": _now_text(), "ended_at_utc": None, "pid": None, "steps": planned}
        _write(folder / "run.json", record)
        if spawn:
            record["pid"] = _spawn(folder, root)
    except BaseException:
        run_state.remove_record(_active_path(data_dir))
        raise
    if spawn:
        # The runner is alive from here on, so the claim stays whatever happens: without it a second run could start.
        # The runner records its own PID in run.json; the app records it in active.json unless the run has already
        # finished and released it, or another program holds the file.
        with suppress(OSError):
            active = _read(_active_path(data_dir))
            if active and active.get("run_id") == run_id:
                _write(_active_path(data_dir), {**active, "pid": record["pid"],
                                                "pid_started": run_state.process_started(record["pid"])})
    return record


def _spawn(folder: Path, root: Path) -> int:
    """Start the runner detached from the app, from an argument list, with no console and no input."""
    options: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
                     "close_fds": True, "cwd": str(root), "shell": False}
    if os.name == "nt":
        # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
        options["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000
    else:
        options["start_new_session"] = True
    process = subprocess.Popen([sys.executable, "-m", "nba_win_estimator.app.runs", str(folder)], **options)
    return process.pid


# --- The detached runner ----------------------------------------------------------------------------------------

CREATE_NO_WINDOW = 0x08000000


def _hidden() -> dict:
    """Options that start a console child without a window.

    The runner itself has no console (DETACHED_PROCESS), so Windows would give each launcher step a new console with a
    window of its own. CREATE_NO_WINDOW gives it a console without one. Nothing changes on other systems.
    """
    return {"creationflags": CREATE_NO_WINDOW} if os.name == "nt" else {}


def execute(folder: Path) -> int:
    """Run every step of a recorded job in order, append the output to output.log and close the run."""
    folder = Path(folder)
    path = folder / "run.json"
    record = _read(path)
    if record is None:
        return 2
    data_dir = Path(record["data_dir"])
    # Each step runs the code of the project folder, also when another copy is installed in the environment.
    environment = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(Path(record["root"]) / "src")}
    worst = 0
    try:
        record.update(status=RUNNING, pid=os.getpid(), pid_started=run_state.process_started(os.getpid()))
        _write(path, record)
        with (folder / "output.log").open("ab") as log:
            for index, step in enumerate(record["steps"], start=1):
                log.write(f"=== Step {index} of {len(record['steps'])}: {step['operation']} ===\n".encode())
                log.flush()
                step["started_at_utc"] = _now_text()
                _write(path, record)
                try:
                    completed = subprocess.run(step["arguments"], stdin=subprocess.DEVNULL, stdout=log,
                                               stderr=subprocess.STDOUT, cwd=record["root"], env=environment,
                                               check=False, shell=False, **_hidden())
                    code = completed.returncode
                except OSError as error:
                    log.write(f"The launcher could not start: {error}\n".encode())
                    code = 1
                log.flush()
                step.update(exit_code=code, ended_at_utc=_now_text())
                worst = worst or code
                _write(path, record)
        record.update(status=SUCCESS if worst == 0 else FAILED, exit_code=worst, ended_at_utc=_now_text())
        _write(path, record)
    finally:
        active = _read(_active_path(data_dir))
        if active and active.get("run_id") == record.get("run_id"):
            run_state.remove_record(_active_path(data_dir))
    return worst


# --- Reading runs ------------------------------------------------------------------------------------------------


def recent_runs(data_dir: Path, limit: int = 10) -> list[dict]:
    folder = app_inputs.runs_dir(data_dir)
    if not folder.is_dir():
        return []
    records = [record for path in folder.iterdir()
               if path.is_dir() and _RUN_ID.fullmatch(path.name) and (record := _read(path / "run.json"))]
    return sorted(records, key=lambda record: record.get("started_at_utc") or "", reverse=True)[:limit]


def log_text(data_dir: Path, run: Mapping) -> str:
    path = _run_dir(data_dir, str(run.get("run_id") or "")) / "output.log"
    try:
        return path.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return ""


def log_tail(data_dir: Path, run: Mapping, lines: int = 30) -> str:
    return "\n".join(log_text(data_dir, run).splitlines()[-lines:])


def outcome(data_dir: Path, run: Mapping) -> dict:
    """What a finished run reported: the status lines of the control panel, and why a step stopped."""
    text = log_text(data_dir, run).splitlines()
    return {"status_lines": [line for line in text if _STATUS_LINE.match(line)],
            "error_lines": [line.strip() for line in text if line.startswith(("Control Panel error.", "Not started."))]}


def elapsed_seconds(run: Mapping) -> float | None:
    try:
        started = datetime.fromisoformat(str(run.get("started_at_utc")))
    except ValueError:
        return None
    ended = run.get("ended_at_utc")
    end = datetime.fromisoformat(ended) if ended else datetime.now(UTC)
    return max(0.0, (end - started).total_seconds())


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if len(arguments) != 1:
        print("Usage: python -m nba_win_estimator.app.runs <run folder>", file=sys.stderr)
        return 2
    return execute(Path(arguments[0]))


if __name__ == "__main__":
    sys.exit(main())
