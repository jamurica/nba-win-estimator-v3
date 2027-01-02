"""Daily Update by itself, once a day, started by a Windows task that I create with my own hands.

This module never creates, changes or removes a task. The task runs ``auto_daily.pyw``, and that does nothing unless the
setting is on, no operation is running and no run by itself has started yet on this day in Poland. Then it starts the same
run as the button in the app, with the same lock and the same launcher, and with ``--unattended``: nothing is trained,
activated or confirmed. What needs an answer waits in the app.

``data/app/auto_daily.json`` says when it last ran and how it ended. When the computer was off at the time of the task,
Windows starts it once as soon as it is on again, also on a later day; the guard of one run a day stays. A day on which
the computer was never on is named, never made up for: Daily Update always brings in everything that is missing.
"""

import json
import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from . import market_store, run_state
from .current_data import utc_datetime
from .market_store import Entry, MarketError

SWITCH, TIME = "auto_daily", "auto_daily_time"  # Settings in the market file.
START_TIME = "10:30"
LABEL = "Daily Update by itself"
TASK = "NBA Daily Update"
POLAND = ZoneInfo("Europe/Warsaw")
RECORD, LOCK = Path("app") / "auto_daily.json", Path("app") / "auto_daily.lock"
GRACE = timedelta(minutes=30)  # So long after its time a day without a run counts as missed.
AHEAD = timedelta(minutes=5)  # A clock may be set back a little between two runs.
MOST_DAYS = 14
STARTED, SKIPPED, BROKEN = "started", "Not started", "Ended unexpectedly"
_TIME = re.compile(r"([01]\d|2[0-3]):[0-5]\d")


def switched_on(entries: Sequence[Entry]) -> bool:
    return market_store.setting(entries, SWITCH, False) is True


def start_time(entries: Sequence[Entry]) -> str:
    """The time in Poland at which the task starts. The task itself has its own copy of it."""
    value = str(market_store.setting(entries, TIME, START_TIME) or "")
    return value if _TIME.fullmatch(value) else START_TIME


def check_time(text: str) -> str:
    """A time as HH:MM; ValueError with a plain sentence otherwise."""
    value = text.strip().replace(".", ":")
    value = f"0{value}" if re.fullmatch(r"\d:\d\d", value) else value
    if not _TIME.fullmatch(value):
        raise ValueError("Write the time as hours and minutes, for example 10:30")
    return value


def read_record(data_dir: Path) -> dict:
    try:
        found = json.loads((Path(data_dir) / RECORD).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _moment(value: object) -> datetime | None:
    try:
        found = utc_datetime(str(value))
    except (ValueError, OverflowError):
        return None
    return found if 2000 < found.year < 9000 else None


def _last(record: Mapping, now: datetime) -> datetime | None:
    """When it last ran. A time still to come, from a wrong clock, would stop every later run, so it counts as none."""
    found = _moment(record.get("at_utc"))
    return found if found is not None and found <= now + AHEAD else None


def _day(moment: datetime) -> date:
    return moment.astimezone(POLAND).date()


def _since(entries: Sequence[Entry]) -> datetime | None:
    """When the setting or its time was last changed: earlier days owed nothing."""
    held = market_store.latest(entries, market_store.SETTING)
    return max((held[name].recorded_at for name in (SWITCH, TIME) if name in held), default=None)


def missed_days(entries: Sequence[Entry], record: Mapping, now: datetime) -> list[date]:
    """The days in Poland since the last run on which it should have started and did not, the oldest first."""
    since, last = _since(entries), _last(record, now)
    if not switched_on(entries) or since is None:
        return []
    hour, minute = map(int, start_time(entries).split(":"))
    today, found = _day(now), []
    for back in range(MOST_DAYS, -1, -1):
        day = today - timedelta(days=back)
        due = datetime.combine(day, time(hour, minute), POLAND)
        if since < due and due + GRACE <= now and (last is None or day > _day(last)):
            found.append(day)
    return found


# --- The run ----------------------------------------------------------------------------------------------------


def _console_python() -> str:
    """The Python with a console beside ``pythonw.exe``, so that the output of a step reaches its log."""
    found = Path(sys.executable)
    beside = found.with_name(re.sub("^pythonw", "python", found.name, flags=re.IGNORECASE))
    return str(beside if beside.is_file() else found)


def run(data_dir: Path, *, clock: Callable[[], datetime] = lambda: datetime.now(UTC), root: Path | None = None) -> str:
    """Do today's run. Returns what happened in one sentence; a run that is not wanted changes no file."""
    data_dir = Path(data_dir)
    store = market_store.store_path(data_dir)
    if not store.is_file():
        return "The setting is off. Nothing was done."
    try:
        entries = market_store.read(store)
    except (MarketError, OSError) as error:
        return f"The setting could not be read, so nothing was done. {error}"
    if not switched_on(entries):
        return "The setting is off. Nothing was done."
    try:
        with run_state.exclusive_lock(data_dir / LOCK, wait=0):
            return _run(data_dir, entries, clock, root)
    except run_state.LockHeld:
        return "Another run by itself is going on. Nothing was done."


def _run(data_dir: Path, entries: Sequence[Entry], clock: Callable[[], datetime], root: Path | None) -> str:
    from .app import (
        runs,  # Free of Streamlit; imported late, because the app imports this module.
    )

    now, before = clock(), read_record(data_dir)
    last = _last(before, now)
    # The list of runs answers for a record that was lost or damaged.
    started = [_moment(one.get("started_at_utc")) for one in runs.recent_runs(data_dir, 50) if one.get("label") == LABEL]
    if last is not None and _day(last) >= _day(now) or any(one is not None and _day(one) == _day(now) for one in started):
        return "It already ran today. Nothing was done."
    record = {"format": 1, "at_utc": now.isoformat(timespec="seconds"), "state": STARTED, "text": "", "ended_at_utc": None, "run_id": None,
              "missed": [day.isoformat() for day in missed_days(entries, before, now) if day < _day(now)]}

    def write(**values: object) -> None:
        record.update(values)
        run_state.write_record(data_dir / RECORD, record)

    if reason := runs.busy_reason(data_dir):
        write(state=SKIPPED, text=reason, ended_at_utc=record["at_utc"])
        return f"Nothing was done. {reason}"
    try:
        job = runs.start_run(data_dir, [runs.Step("daily", unattended=True)], label=LABEL, root=root, python=_console_python(), spawn=False)
    except (runs.RunRefused, OSError, ValueError) as error:
        write(state=SKIPPED, text=str(error), ended_at_utc=clock().isoformat(timespec="seconds"))
        return f"Nothing was done. {error}"
    write(run_id=job["run_id"])
    code = runs.execute(runs.run_folder(data_dir, job["run_id"]))
    told = runs.outcome(data_dir, job)
    state, text = ending(told["status_lines"], told["error_lines"], code)
    write(state=state, text=text, ended_at_utc=clock().isoformat(timespec="seconds"))
    return f"{state}. {text}"


def ending(status_lines: Sequence[str], error_lines: Sequence[str], code: int) -> tuple[str, str]:
    """How the run ended, in the words of the control panel: Success, Review or Error."""
    if status_lines:
        state, _, text = status_lines[-1].partition(" | ")
        return ("Error" if code else state), text.rpartition(" | API requests")[0] or text
    return ("Error" if code else "Success"), (error_lines[-1] if error_lines else "The log of the run on Operations says more")


# --- What the app says ------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Note:
    text: str
    bad: bool = False


def _clock_text(moment: datetime, now: datetime) -> str:
    local = moment.astimezone(POLAND)
    return f"today at {local:%H:%M}" if local.date() == _day(now) else f"on {local:%Y-%m-%d} at {local:%H:%M}"


def notes(data_dir: Path, entries: Sequence[Entry], now: datetime) -> list[Note]:
    """When it last ran by itself, how that ended, and the days on which it did not run. Nothing while it is off."""
    if not switched_on(entries):
        return []
    record, found = read_record(data_dir), []
    at = _last(record, now)
    if at is None and record:
        found.append(Note(f"{LABEL} is on for {start_time(entries)}. When it last ran is not known: the time in its record is still to come or cannot "
                          "be read. Look at the clock of the computer.", True))
    elif at is None:
        found.append(Note(f"{LABEL} is on for {start_time(entries)} and has not run yet. It needs the Windows task from the maintenance guide."))
    else:
        state = str(record.get("state") or "")
        if state == STARTED and not _going_on(data_dir):
            state = BROKEN
        text = str(record.get("text") or "").rstrip(".")
        words = {STARTED: "is running now", BROKEN: "ended unexpectedly. Run Daily Update, and look at the log on Operations",
                 SKIPPED: f"did not start: {text}"}.get(state, f"ended with {state}{f': {text}' if state != 'Success' and text else ''}")
        found.append(Note(f"{LABEL} {_clock_text(at, now)} {words}.", state in (BROKEN, SKIPPED, "Error")))
    held, missed = record.get("missed"), missed_days(entries, record, now)
    earlier = [day for day in missed if day < _day(now)]
    days = [*(map(str, held) if isinstance(held, list) else ()), *(day.isoformat() for day in earlier)]
    if days:
        found.append(Note(f"It did not run on {', '.join(days)}: the computer was off on that day, or the Windows task is missing. Nothing is made up for, "
                          "because one Daily Update brings in everything that is missing.", bool(earlier)))
    if len(earlier) < len(missed):
        found.append(Note(f"It has not run today at {start_time(entries)}. When the computer was off then, Windows starts it once, some minutes after it "
                          "is on again. If nothing comes, look at the Windows task."))
    return found


def _going_on(data_dir: Path) -> bool:
    active = run_state.active_run(data_dir)
    return active is not None and run_state.run_alive(data_dir, active)


def commands(root: str, at: str) -> dict[str, str]:
    """The PowerShell commands that I run myself: create the task, look at it, remove it."""
    def quoted(text: str) -> str:
        return "'" + text.replace("'", "''") + "'"

    folder = root.rstrip("\\/")
    return {
        "Create the task": "\n".join((
            f"$root = {quoted(folder)}",
            "$action = New-ScheduledTaskAction -Execute \"$root\\.venv\\Scripts\\pythonw.exe\" -Argument 'auto_daily.pyw' -WorkingDirectory $root",
            f"$trigger = New-ScheduledTaskTrigger -Daily -At {quoted(at)}",
            "$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries",
            f"Register-ScheduledTask -TaskName {quoted(TASK)} -Action $action -Trigger $trigger -Settings $settings")),
        "Look at it": f"Get-ScheduledTask -TaskName {quoted(TASK)} | Get-ScheduledTaskInfo",
        "Remove it": f"Unregister-ScheduledTask -TaskName {quoted(TASK)}",
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Run for the data folder of this project, or for the one named as the only argument."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    data_dir = Path(os.path.abspath(arguments[0])) if arguments else Path(__file__).resolve().parents[2] / "data"
    try:
        text = run(data_dir)
    except Exception as error:  # There is no window: the record is the only place where I can read it.
        text = f"{type(error).__name__}: {error}"
        with suppress(OSError):
            run_state.write_record(data_dir / RECORD, {**read_record(data_dir), "state": "Error", "text": text,
                                                       "ended_at_utc": datetime.now(UTC).isoformat(timespec="seconds")})
        return 1
    if sys.stdout is not None:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
