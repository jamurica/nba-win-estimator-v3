import os
import sys

import pytest
from excel_processes import ExcelSession, is_running, read_pid_file, stop_leftovers


def test_pid_file_lists_started_sessions_and_marks_those_the_script_stopped(tmp_path):
    path = tmp_path / "excel_pids.txt"
    # PowerShell writes UTF-8 with a byte order mark; the label is optional.
    path.write_text(
        "\ufeffstarted\t100\t133800000000000000\tsync_excel_v32.ps1 DAILY.xlsx\n"
        "started\t200\t133800000010000000\n"
        "\n"
        "stopped\t100\t133800000000000000\tsync_excel_v32.ps1 DAILY.xlsx\n",
        encoding="utf-8",
    )
    assert read_pid_file(path) == [
        ExcelSession(100, 133800000000000000, "sync_excel_v32.ps1 DAILY.xlsx", stopped_by_script=True),
        ExcelSession(200, 133800000010000000, ""),
    ]
    assert read_pid_file(tmp_path / "missing.txt") == []


def test_pid_file_rejects_unknown_lines(tmp_path):
    path = tmp_path / "excel_pids.txt"
    path.write_text("100\t133800000000000000\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Unexpected line"):
        read_pid_file(path)


@pytest.mark.skipif(sys.platform != "win32", reason="Process identity uses the Windows process API")
def test_a_session_is_running_only_with_its_recorded_start_time():
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
    times = [wintypes.FILETIME() for _ in range(4)]
    assert kernel32.GetProcessTimes(kernel32.GetCurrentProcess(), *(ctypes.byref(item) for item in times))
    started = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
    assert is_running(ExcelSession(os.getpid(), started, "this test"))
    # The same PID with another start time is a different process, such as one that reused the PID.
    other = ExcelSession(os.getpid(), started - 10_000_000, "reused PID")
    assert not is_running(other)
    # Not running, so nothing is stopped; this process is never touched.
    assert stop_leftovers([other], wait=0) == []


def test_off_windows_nothing_is_running_or_stopped(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    session = ExcelSession(os.getpid(), 0, "any")
    assert not is_running(session)
    assert stop_leftovers([session], wait=0) == []
