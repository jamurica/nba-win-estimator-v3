"""Start one operation: ``python -m nba_win_estimator.launcher --operation daily``, or ``--menu`` for the menu.

This is the only entry point for operations. ``update_forecasts.cmd`` opens its menu, and the app starts it for each
step of a run. It takes the launcher lock, finds the API key, reports what an interrupted run left behind, and runs the
control panel in this process, so the lock and the operation end together. No workbook is read, opened or refreshed.

The exit code is 0 or 1. The option names of ``update_forecasts.ps1`` (v4.9.1 and earlier) are accepted too.
See docs/LAUNCHER.md.
"""

import argparse
import os
import sys
import traceback
from datetime import date
from pathlib import Path

from . import app_inputs, control_panel, run_state
from .balldontlie import API_KEY_ENV
from .members import RECIPES
from .odds_source import KEY_ENV as ODDS_KEY_ENV

CONFIRMED = tuple(app_inputs.CONFIRMATION_WORDS)  # full, model, model-q1
# The options of update_forecasts.ps1, which PowerShell matched without regard to case.
OLD_NAMES = {"datadirectory": "--data-dir", "gamedate": "--date", "operation": "--operation", "menu": "--menu",
             "offline": "--offline", "request": "--request", "confirm": "--confirm"}
OLD_IGNORED = {"skipworkbooksync": "-SkipWorkbookSync is not needed any more: no workbook is refreshed.",
               "ensemble": "-Ensemble is not needed any more: it is always on."}
OLD_REFUSED = {
    "workbookpath": "-WorkbookPath was removed in version 5: no workbook is read or refreshed.",
    "q1workbookpath": "-Q1WorkbookPath was removed in version 5: no workbook is read or refreshed.",
    "listworkbooks": "-ListWorkbooks was removed in version 5: no workbook is refreshed.",
    "pythonpath": "-PythonPath was removed in version 5: the launcher runs in the Python that starts it.",
}
# Any of these shows that a data folder was used before.
USED = (run_state.JOURNAL, run_state.CURRENT / "operations_log.json", run_state.CURRENT / "control_status.csv",
        Path("models") / "v32" / "registry.json", app_inputs.INPUTS, "backups")
RUNNING = "A launcher operation is already running. Wait for it to finish."
SWITCH_HELP = (
    "Version 5 reads its inputs only from the app, so nothing was run and nothing was changed.\n"
    "To switch: start the app (start_app.cmd), open Data status and press \"Use the app as the input source\".\n"
    "Settings already saved in the app are kept. Settings that exist only in a workbook are not copied: enter them on "
    "the Settings page, or switch in version 4.9.1 first, which copies them."
)


class LauncherError(ValueError):
    """The launcher stopped before the operation started."""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise LauncherError(f"{message[:1].upper()}{message[1:]}. See --help.")


def project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _translate(argv: list[str]) -> list[str]:
    """Replace the option names of the PowerShell launcher with the current ones."""
    arguments = []
    for argument in argv:
        name = argument[1:].lower() if argument.startswith("-") and not argument.startswith("--") else None
        if name in OLD_REFUSED:
            raise LauncherError(OLD_REFUSED[name])
        if name in OLD_IGNORED:
            print(OLD_IGNORED[name])
            continue
        arguments.append(OLD_NAMES.get(name, argument))
    return arguments


def _options(argv: list[str]) -> argparse.Namespace:
    parser = _Parser(prog="python -m nba_win_estimator.launcher", allow_abbrev=False,
                     description="Run one operation of the NBA Win Estimator.")
    parser.add_argument("--operation", default="daily", metavar="CODE",
                        help="one of " + ", ".join(control_panel.OPERATIONS) + " (default daily)")
    parser.add_argument("--menu", action="store_true", help="choose the operation from a menu")
    parser.add_argument("--data-dir", help="the data folder (default: data in the project folder)")
    parser.add_argument("--date", help="NBA Eastern date, today or tomorrow, as YYYY-MM-DD")
    parser.add_argument("--offline", action="store_true", help="fit Q1 models from the snapshots already saved")
    parser.add_argument("--unattended", action="store_true",
                        help="daily only: nobody is there, so nothing is trained and every question waits for the app")
    parser.add_argument("--recipe", choices=tuple(RECIPES),
                        help="train-ensemble only: five members (M1-M4 and M5b, the default) or four (M1-M4)")
    parser.add_argument("--reason", help="train and train-ensemble only: why, for the model registry")
    parser.add_argument("--accept", metavar="CODE",
                        help="train-ensemble and fit-q1 only: confirm the list the last run showed with this code")
    parser.add_argument("--request", help="the values of one run, a file the app writes")
    parser.add_argument("--confirm", action="store_true", help="full, model and model-q1, only with --request")
    options = parser.parse_args(_translate(argv))
    if options.operation.lower() not in control_panel.OPERATIONS:
        raise LauncherError(f"Unknown operation {options.operation!r}. Choose one of: "
                            + ", ".join(control_panel.OPERATIONS))
    options.operation = options.operation.lower()
    if options.date is not None:
        try:
            date.fromisoformat(options.date)
        except ValueError:
            raise LauncherError(f"The date {options.date!r} is not valid. Write it as YYYY-MM-DD.") from None
    if options.confirm and (options.menu or not options.request or options.operation not in CONFIRMED):
        raise LauncherError("--confirm applies only to full, model and model-q1 started from the app with --request.")
    if options.unattended and (options.menu or options.request or options.operation != "daily"):
        raise LauncherError("--unattended applies only to daily.")
    if options.recipe and (options.menu or options.request or options.operation != "train-ensemble"):
        raise LauncherError("--recipe applies only to train-ensemble started without --request.")
    if options.reason and (options.menu or options.request or options.operation not in ("train", "train-ensemble")):
        raise LauncherError("--reason applies only to train and train-ensemble started without --request.")
    if options.accept and (options.menu or options.request or options.operation not in ("train-ensemble", "fit-q1")):
        raise LauncherError("--accept applies only to train-ensemble and fit-q1 started without --request.")
    if options.request and not Path(options.request).is_file():
        raise LauncherError(f"--request must name an existing request file: {options.request}")
    return options


def _data_dir(value: str | None) -> Path:
    if value is None:
        root = project_root()
        if not (root / "pyproject.toml").is_file():  # An installed copy has no project folder around it.
            raise LauncherError(f"{root} is not the project folder. Name the data folder with --data-dir.")
        return root / "data"
    folder = Path(os.path.abspath(value))
    if not folder.is_dir():
        raise LauncherError(f"The data folder does not exist: {folder}")
    return folder


def _is_new(data_dir: Path) -> bool:
    """A data folder no operation was recorded in yet, so there is no earlier input source to switch from. The frozen
    v3 fit may be there already: it is built before the first Daily Update."""
    return not any((data_dir / name).exists() for name in USED)


def _check_source(data_dir: Path) -> bool:
    """Stop unless the app is the input source. True for a new data folder, which has no input source yet."""
    path = app_inputs.inputs_dir(data_dir) / app_inputs.SOURCE_FILE
    try:
        source = app_inputs.input_source(data_dir)
    except ValueError:
        raise LauncherError(f"{path} is not valid. Choose the input source again on the app's Data status page.") from None
    if source == app_inputs.APP:
        return False
    if path.is_file():
        raise LauncherError(f"The input source is still the workbooks ({path}).\n{SWITCH_HELP}")
    if not _is_new(data_dir):
        raise LauncherError(f"No input source is chosen: {path} is missing, which used to mean the workbooks.\n"
                            f"{SWITCH_HELP}")
    return True


def user_api_key() -> str | None:
    return user_variable(API_KEY_ENV)


def user_variable(name: str) -> str | None:
    """A key from the Windows user environment, for programs started before it was set."""
    if os.name != "nt":
        return None
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, kind = winreg.QueryValueEx(key, name)
    except OSError:
        return None
    return (winreg.ExpandEnvironmentStrings(value) if kind == winreg.REG_EXPAND_SZ else str(value)) or None


def _busy(data_dir: Path) -> str:
    mark = run_state.read_mark(data_dir) or {}
    if not run_state.owner_alive(mark, since="started_at_utc"):
        return RUNNING  # The launcher of v4.9.1 and earlier leaves no record.
    return (f"{RUNNING} Running now: {mark.get('operation')}, since {mark.get('started_at_utc')}, "
            f"process {mark.get('pid')}.")


def _report_leftovers(data_dir: Path) -> list[run_state.Leftover]:
    """Say what an earlier run left. It only informs, so a file that cannot be read or moved never stops a run."""
    found = []
    try:
        found = run_state.leftovers(data_dir)
        for leftover in found:
            print(f"Left by an earlier run: {leftover.path}\n  {leftover.text}")
        run_state.keep_old_mark(data_dir)
    except (OSError, ValueError, OverflowError) as error:
        print(f"The records of an earlier run could not be read or moved: {error}\n  The operation runs all the same.")
    return found


def _run_panel(arguments: list[str], data_dir: Path, leftovers: str = "") -> int:
    """Run the control panel here and turn every way it can end into 0 or 1."""
    try:
        control_panel.main(arguments, chosen=lambda operation: run_state.write_mark(data_dir, operation), leftovers=leftovers)
    except SystemExit as stop:
        return 0 if stop.code in (None, 0) else 1
    except KeyboardInterrupt:
        print("The operation was interrupted. Run it again.", file=sys.stderr)
        return 1
    except Exception:
        traceback.print_exc()
        return 1
    return 0


def run(options: argparse.Namespace) -> int:
    data_dir = _data_dir(options.data_dir)
    new = _check_source(data_dir)
    if new and options.unattended:
        raise LauncherError("This data folder is new. Run Daily Update once yourself first.")
    own = {name: os.environ.get(name) for name in (API_KEY_ENV, ODDS_KEY_ENV)}
    try:
        with run_state.exclusive_lock(run_state.lock_path(data_dir)):
            leftovers = run_state.leftover_summary(_report_leftovers(data_dir))
            if new:
                app_inputs.write_source(data_dir)
                print(f"New data folder: the input source is the app ({app_inputs.inputs_dir(data_dir)}).")
            if not own[API_KEY_ENV] and (key := user_api_key()):
                os.environ[API_KEY_ENV] = key
            if not own[ODDS_KEY_ENV] and (key := user_variable(ODDS_KEY_ENV)):
                os.environ[ODDS_KEY_ENV] = key
            operation = run_state.MENU if options.menu else options.operation
            arguments = [operation, "--data-dir", str(data_dir)]
            arguments += ["--date", options.date] if options.date else []
            arguments += ["--offline"] if options.offline else []
            arguments += ["--unattended"] if options.unattended else []
            arguments += ["--recipe", options.recipe] if options.recipe else []
            arguments += ["--reason", options.reason] if options.reason else []
            arguments += ["--accept", options.accept] if options.accept else []
            arguments += ["--request", options.request] if options.request else []
            arguments += ["--confirm"] if options.confirm else []
            run_state.write_mark(data_dir, operation)
            try:
                code = _run_panel(arguments, data_dir, leftovers)
            finally:
                run_state.clear_mark(data_dir)
    except run_state.LockHeld:
        raise LauncherError(_busy(data_dir)) from None
    finally:
        for name, value in own.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
    if code:
        print("Operation failed. See the status above.", file=sys.stderr)
    return code


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            # Every line reaches the log at once, and a character the console lacks never stops an operation.
            stream.reconfigure(line_buffering=True, errors="backslashreplace")
    try:
        return run(_options(list(sys.argv[1:] if argv is None else argv)))
    except KeyboardInterrupt:
        print("Interrupted before the operation started.", file=sys.stderr)
        return 1
    except (LauncherError, OSError) as error:
        print(f"Not started. {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
