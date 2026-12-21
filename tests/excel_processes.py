"""Excel processes started by the excel_com tests: the PID file and the leftover check.

Every Excel session started through COM by the excel scripts appends one line to the file named by
``NBA_EXCEL_PID_FILE``: the process ID, its start time as a UTC file time, and a label. The conftest fixture
sets the variable for each excel_com test and, at teardown, stops only those processes that are still running
with the same start time. An Excel process that is not in the file is never stopped.

The Windows calls are made only on Windows and only when a check runs, so this module imports anywhere.
"""
import sys
import time
from dataclasses import dataclass
from pathlib import Path

PID_FILE_ENV = "NBA_EXCEL_PID_FILE"
# Process.StartTime and GetProcessTimes read the same creation time. A millisecond allows for rounding only.
START_TOLERANCE = 10_000


@dataclass(frozen=True)
class ExcelSession:
    pid: int
    started: int  # UTC file time: 100 ns intervals since 1601-01-01
    label: str
    stopped_by_script: bool = False


def read_pid_file(path: Path) -> list[ExcelSession]:
    """Sessions in the order they were written. A ``stopped`` line marks a session that the script itself stopped."""
    if not path.exists():
        return []
    sessions: dict[tuple[int, int], ExcelSession] = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if not line.strip():
            continue
        fields = line.split("\t")
        if len(fields) < 3 or fields[0] not in ("started", "stopped"):
            raise ValueError(f"Unexpected line in the Excel PID file: {line!r}")
        kind, pid, started = fields[0], int(fields[1]), int(fields[2])
        label = fields[3] if len(fields) > 3 else ""
        key = (pid, started)
        if kind == "started":
            sessions[key] = ExcelSession(pid, started, label)
        elif key in sessions:
            sessions[key] = ExcelSession(pid, started, sessions[key].label, stopped_by_script=True)
        else:
            sessions[key] = ExcelSession(pid, started, label, stopped_by_script=True)
    return list(sessions.values())


def _kernel32():
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
    kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel32.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
    kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    return ctypes, wintypes, kernel32


def _open(session: ExcelSession, access: int):
    """A handle to the session's process if it is still running with the recorded start time, else None."""
    ctypes, wintypes, kernel32 = _kernel32()
    query = 0x1000  # PROCESS_QUERY_LIMITED_INFORMATION
    handle = kernel32.OpenProcess(access | query, False, session.pid)
    if not handle:
        return None
    times = [wintypes.FILETIME() for _ in range(4)]
    code = wintypes.DWORD()
    alive = (kernel32.GetProcessTimes(handle, *(ctypes.byref(item) for item in times))
             and kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) and code.value == 259)  # STILL_ACTIVE
    created = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
    if alive and abs(created - session.started) <= START_TOLERANCE:
        return handle
    kernel32.CloseHandle(handle)
    return None


def excel_process_ids() -> set[int]:
    """IDs of the running EXCEL.EXE processes; empty off Windows."""
    if sys.platform != "win32":
        return set()
    ctypes, wintypes, kernel32 = _kernel32()

    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]

    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    found = set()
    entry = Entry()
    entry.dwSize = ctypes.sizeof(entry)
    try:
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            if entry.szExeFile.lower() == "excel.exe":
                found.add(entry.th32ProcessID)
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return found


def is_running(session: ExcelSession) -> bool:
    if sys.platform != "win32":
        return False
    handle = _open(session, 0)
    if handle is None:
        return False
    _kernel32()[2].CloseHandle(handle)
    return True


def stop_leftovers(sessions: list[ExcelSession], wait: float = 15.0) -> list[ExcelSession]:
    """Wait for the recorded sessions to exit, then stop those still running. Returns the ones that were stopped."""
    if sys.platform != "win32":
        return []
    deadline = time.monotonic() + wait
    running = [session for session in sessions if is_running(session)]
    while running and time.monotonic() < deadline:
        time.sleep(0.5)
        running = [session for session in running if is_running(session)]
    kernel32 = _kernel32()[2]
    stopped = []
    for session in running:
        handle = _open(session, 0x0001 | 0x00100000)  # PROCESS_TERMINATE | SYNCHRONIZE
        if handle is None:
            continue
        try:
            # The handle was opened for the verified process, so a reused PID cannot be hit.
            kernel32.TerminateProcess(handle, 1)
            kernel32.WaitForSingleObject(handle, 10_000)
            stopped.append(session)
        finally:
            kernel32.CloseHandle(handle)
    return stopped
