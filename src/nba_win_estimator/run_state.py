"""Whether an operation runs, and what an interrupted one left behind.

One launcher runs at a time. It holds ``data/exports/current/launcher.lock`` open, which only the operating system
can end: when the process stops for any reason, the lock is free and the empty file means nothing. On Windows the file
is opened with no sharing, as the PowerShell launcher of v4.9.1 and earlier opened it, so the old and the new launcher
exclude each other. Other systems use ``flock``.

While a launcher runs it also keeps ``data/app/launcher.json``, which says what runs and since when. It is never used
as a lock. When a process is killed the file stays, and the next start reports it.

``leftovers`` lists what an interrupted run left, in plain words. Nothing here deletes a leftover.
"""

import json
import os
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .data import _atomic_write

CURRENT = Path("exports") / "current"
LOCK_FILE = "launcher.lock"
MARK = Path("app") / "launcher.json"
INTERRUPTED = Path("app") / "interrupted"
RUNS = Path("app") / "runs"
ACTIVE_FILE = "active.json"
MENU = "menu"  # The operation of a launcher whose menu is open.
JOURNAL = CURRENT / "forecast_ledger.sqlite3"
LOCK_WAIT_SECONDS = 2.0  # The app looks at the lock file for an instant; that must not refuse a launcher.
CLAIM_SECONDS = 60
TEMPORARY_SECONDS = 60  # A younger temporary file may belong to a save that is running now.


class LockHeld(RuntimeError):
    """Another process holds the lock."""


# --- The lock -----------------------------------------------------------------------------------------------------


def _open_exclusive(path: Path):
    """Open ``path`` so that nobody else can, and return the function that closes it; BlockingIOError when held."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.restype = wintypes.HANDLE
        kernel32.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                         wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        # GENERIC_READ | GENERIC_WRITE, no sharing, not inherited by child processes, OPEN_ALWAYS.
        handle = kernel32.CreateFileW(str(path), 0xC0000000, 0, None, 4, 0x80, None)
        if handle == wintypes.HANDLE(-1).value:
            code = ctypes.get_last_error()
            if code in (32, 33):  # ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION
                raise BlockingIOError(code, "The file is held by another process", str(path))
            raise ctypes.WinError(code)
        return lambda: kernel32.CloseHandle(handle)
    import fcntl

    stream = path.open("a+b")
    try:
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BaseException:
        stream.close()
        raise
    return stream.close


@contextmanager
def exclusive_lock(path: Path, *, wait: float = LOCK_WAIT_SECONDS) -> Iterator[None]:
    """Hold ``path`` for this process alone; LockHeld when another process still has it after ``wait`` seconds."""
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + wait
    while True:
        try:
            release = _open_exclusive(path)
            break
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise LockHeld(str(path)) from None
            time.sleep(0.05)
    try:
        yield
    finally:
        release()


def lock_path(data_dir: Path) -> Path:
    return Path(data_dir) / CURRENT / LOCK_FILE


def launcher_running(data_dir: Path) -> bool:
    """True while a launcher, old or new, holds the lock file."""
    path = lock_path(data_dir)
    if not path.is_file():
        return False
    try:
        with path.open("rb") as stream:
            if os.name != "nt":
                import fcntl

                fcntl.flock(stream.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
            return False
    except (PermissionError, BlockingIOError):
        return True
    except OSError:
        return False


# --- Processes ----------------------------------------------------------------------------------------------------


def _windows_process(pid: int) -> tuple[bool, float | None]:
    """Whether the process runs, and when it started."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel32.GetProcessTimes.argtypes = (wintypes.HANDLE, *(ctypes.POINTER(wintypes.FILETIME),) * 4)
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False, None
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != 259:  # STILL_ACTIVE
            return False, None
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel32.GetProcessTimes(handle, *(ctypes.byref(value) for value in times)):
            return True, None
        ticks = (times[0].dwHighDateTime << 32) + times[0].dwLowDateTime
        return True, ticks / 1e7 - 11644473600  # 100 ns since 1601 to seconds since 1970
    finally:
        kernel32.CloseHandle(handle)


def pid_alive(pid: object) -> bool:
    """Whether a process with this ID is running. Windows calls are made only on Windows."""
    if type(pid) is not int or pid <= 0:
        return False
    if os.name == "nt":
        return _windows_process(pid)[0]
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except (OSError, OverflowError):
        return False
    return True


def process_started(pid: object) -> float | None:
    """When a running process started, in seconds since 1970; None when it is gone or the system does not say."""
    if type(pid) is not int or pid <= 0:
        return None
    if os.name == "nt":
        return _windows_process(pid)[1]
    try:
        ticks = int(Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").rpartition(")")[2].split()[19])
        boot = next(int(line.split()[1]) for line in Path("/proc/stat").read_text(encoding="utf-8").splitlines()
                    if line.startswith("btime "))
        return boot + ticks / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError, StopIteration):
        return None


def _seconds(value: object) -> float | None:
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except (ValueError, OSError, OverflowError):  # Windows refuses years outside 1970-3000.
        return None


def owner_alive(record: Mapping, *, since: str = "claimed_at_utc") -> bool:
    """Whether the process a record names still runs. Windows gives a process ID to another program later, above all
    after a restart, so the start time has to agree as well. A record of v4.9.1 has no start time: its process then
    has to have started around the time the record gives."""
    pid = record.get("pid")
    if not pid_alive(pid):
        return False
    actual = process_started(pid)
    if actual is None:
        return True
    started = record.get("pid_started")
    if isinstance(started, (int, float)) and not isinstance(started, bool):
        return abs(actual - started) <= 2
    claimed = _seconds(record.get(since))
    return claimed is None or claimed - 60 <= actual <= claimed + 600


def claimed_recently(active: Mapping, seconds: float = CLAIM_SECONDS) -> bool:
    """A run the app has just claimed, before its process ID is recorded."""
    if active.get("pid") is not None:
        return False
    claimed = _seconds(active.get("claimed_at_utc"))
    return claimed is not None and 0 <= datetime.now(UTC).timestamp() - claimed + 5 < seconds + 5


# --- The records --------------------------------------------------------------------------------------------------


def _read(path: Path) -> dict | None:
    """A JSON object; None when the file is missing, an empty object when it cannot be read."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _patiently[T](action: Callable[[], T]) -> T:
    """Windows refuses to replace, move or delete a file while another program reads it. The app reads these small
    files every two seconds, so try again for a moment."""
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        try:
            return action()
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.05)


def write_record(path: Path, value: Mapping) -> None:
    """Write a small JSON record whole, through a temporary file."""
    content = (json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    _patiently(lambda: _atomic_write(path, content, wait=0))


def create_record(path: Path, value: Mapping) -> None:
    """Write a small JSON record that must not exist yet; FileExistsError when it does."""
    content = (json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    with path.open("xb") as stream:
        stream.write(content)


def move_record(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    _patiently(lambda: source.replace(target))


def remove_record(path: Path) -> None:
    _patiently(lambda: path.unlink(missing_ok=True))


def active_run(data_dir: Path) -> dict | None:
    """The run the app claimed last, as recorded in ``active.json``, or None."""
    value = _read(Path(data_dir) / RUNS / ACTIVE_FILE)
    if value == {}:
        return {"run_id": None, "pid": None, "unreadable": True}
    return value


def run_alive(data_dir: Path, active: Mapping, seconds: float = CLAIM_SECONDS) -> bool:
    """Whether the run of ``active.json`` is starting or running. The app records the process it started there, and
    the runner records its own in ``run.json``; either one counts."""
    if owner_alive(active) or claimed_recently(active, seconds):
        return True
    name = str(active.get("run_id") or "")
    if not name or Path(name).name != name:
        return False
    run = _read(Path(data_dir) / RUNS / name / "run.json") or {}
    return run.get("status") in ("starting", "running") and owner_alive(run, since="started_at_utc")


def read_mark(data_dir: Path) -> dict | None:
    return _read(Path(data_dir) / MARK)


def write_mark(data_dir: Path, operation: str) -> None:
    """Say what this launcher runs. It only informs, so a failure to write it never stops the operation."""
    pid = os.getpid()
    record = {"format": 1, "operation": operation, "pid": pid, "pid_started": process_started(pid),
              "started_at_utc": datetime.now(UTC).isoformat(timespec="seconds")}
    with suppress(OSError):
        write_record(Path(data_dir) / MARK, record)


def clear_mark(data_dir: Path) -> None:
    """Remove the mark of this process when its run ends normally."""
    if (read_mark(data_dir) or {}).get("pid") == os.getpid():
        with suppress(OSError):
            remove_record(Path(data_dir) / MARK)


def keep_old_mark(data_dir: Path) -> Path | None:
    """Move the mark of an interrupted launcher to ``data/app/interrupted``. Call it only while holding the lock.

    A mark of the menu is left for the next one to replace: no operation had been chosen, so nothing was interrupted.
    """
    source = Path(data_dir) / MARK
    if not source.is_file() or (read_mark(data_dir) or {}).get("operation") == MENU:
        return None
    target = Path(data_dir) / INTERRUPTED / f"launcher_{datetime.now(UTC):%Y%m%dT%H%M%S%fZ}.json"
    move_record(source, target)
    return target


# --- Leftovers ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Leftover:
    """Something an interrupted run left, what it means and what to do about it."""

    kind: str  # "launcher", "run", "journal", "temporary", "backup", "download" or "workbook"
    path: Path
    text: str


def _age(path: Path) -> float:
    try:
        return time.time() - path.stat().st_mtime
    except OSError:
        return 0.0


def _run_finished(data_dir: Path, active: Mapping) -> bool:
    """A run that ended and only did not remove active.json: nothing was interrupted."""
    name = str(active.get("run_id") or "")
    if not name or Path(name).name != name:
        return False
    return (_read(data_dir / RUNS / name / "run.json") or {}).get("status") in ("Success", "Failed")


def _when(value: object) -> str:
    seconds = _seconds(value)
    return "at an unknown time" if seconds is None else f"{datetime.fromtimestamp(seconds, UTC):%Y-%m-%d %H:%M} UTC"


def leftovers(data_dir: Path, outputs: Path | None = None) -> list[Leftover]:
    """What interrupted runs left in the data folder and in ``outputs``. Only reads.

    Call it when no operation runs, or from the launcher that holds the lock: a running operation has temporary
    files of its own.
    """
    data_dir = Path(data_dir)
    outputs = data_dir.parent / "outputs" if outputs is None else outputs
    found = []
    mark = read_mark(data_dir)
    if mark is not None and mark.get("operation") != MENU and not (
            mark.get("pid") == os.getpid() or owner_alive(mark, since="started_at_utc")):
        found.append(Leftover("launcher", data_dir / MARK, (
            f"A launcher run did not finish: {mark.get('operation') or 'unknown operation'}, started "
            f"{_when(mark.get('started_at_utc'))}. Its process is gone and it blocks nothing. Run the operation again. "
            "A launcher start moves this record to data/app/interrupted.")))
    active = active_run(data_dir)
    if active is not None and not run_alive(data_dir, active) and not _run_finished(data_dir, active):
        found.append(Leftover("run", data_dir / RUNS / ACTIVE_FILE, (
            f"A run started from the app did not finish: {active.get('label') or 'unknown operation'}, started "
            f"{_when(active.get('claimed_at_utc'))}. Its process is gone and it blocks nothing. Read its log on the "
            "Operations page and run it again. A start from the app moves this record to the folder of its run.")))
    hot = data_dir / JOURNAL.with_name(JOURNAL.name + "-journal")
    if hot.is_file() and _age(hot) > TEMPORARY_SECONDS:
        found.append(Leftover("journal", hot, (
            "A write to the forecast journal was cut off. Do NOT delete this file: the database needs it to undo the "
            "unfinished write. Run 5 Rebuild Team Ratings or Daily Update, which repairs the journal.")))
    for folder in ("exports", "inputs", "models"):
        for path in sorted((data_dir / folder).rglob("*.tmp")):
            if path.is_file() and _age(path) > TEMPORARY_SECONDS:
                found.append(Leftover("temporary", path, (
                    "An unfinished temporary file. No program reads it; you may delete it.")))
    for path in sorted((data_dir / "backups").glob("journal_and_models_*")):
        if path.is_dir() and not (path / "receipt.json").is_file() and _age(path) > TEMPORARY_SECONDS:
            found.append(Leftover("backup", path, (
                "An incomplete backup: it has no receipt.json. Do not restore from it. Run Backup Database again; "
                "you may delete this folder.")))
    for path in sorted((data_dir / "cache").glob("*/v32-refresh-*")):
        if _age(path) > TEMPORARY_SECONDS:
            found.append(Leftover("download", path, (
                "An unfinished Force or Full Data Refresh. The data in use was not changed; you may delete this "
                "folder.")))
    for path in sorted(outputs.glob(".excel-*")) if outputs.is_dir() else ():
        kept = (path / "previous.xlsx").is_file()
        found.append(Leftover("workbook", path, (
            "A workbook refresh of version 4 was cut off. " + (
                "It holds previous.xlsx, your workbook as it was before that refresh: open the workbook in outputs "
                "first, and keep previous.xlsx if that one does not open." if kept else
                "It holds no previous.xlsx; you may delete this folder."))))
    return found


KINDS = {  # One and several, for the summary of Daily Update.
    "launcher": ("unfinished launcher run", "unfinished launcher runs"), "run": ("unfinished run from the app", "unfinished runs from the app"),
    "journal": ("cut-off journal write", "cut-off journal writes"), "temporary": ("temporary file", "temporary files"),
    "backup": ("incomplete backup", "incomplete backups"), "download": ("unfinished download", "unfinished downloads"),
    "workbook": ("workbook folder of version 4", "workbook folders of version 4"),
}
NAMED = 3  # Of each kind; the Operations page and the run log list them all.


def leftover_summary(found: Sequence[Leftover]) -> str:
    """One sentence for the summary of an operation, or an empty text."""
    parts = []
    for kind, (one, several) in KINDS.items():
        names = [item.path.name for item in found if item.kind == kind]
        if names:
            more = f" and {len(names) - NAMED} more" if len(names) > NAMED else ""
            parts.append(f"{len(names)} {one if len(names) == 1 else several} ({', '.join(names[:NAMED])}{more})")
    return f"Left by an interrupted run: {'; '.join(parts)}. Nothing was deleted: the Operations page says what each one means" if parts else ""
