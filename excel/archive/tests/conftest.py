import warnings

import pytest
from excel_processes import (
    PID_FILE_ENV,
    excel_process_ids,
    read_pid_file,
    stop_leftovers,
)

from nba_win_estimator import bias_pricing

# Seconds an Excel process may take to exit after its script has returned.
EXCEL_EXIT_WAIT = 15.0


@pytest.fixture
def certain_bias(monkeypatch):
    """A bias known to be zero. Pricing then equals the empirical distribution of centred residuals."""
    exact = {key: bias_pricing.Prior(0.0, 0.0, 0.0, 7) for key in bias_pricing.season_priors()}
    monkeypatch.setattr(bias_pricing, "season_priors", lambda: exact)


@pytest.fixture(autouse=True)
def excel_leftover_check(request, tmp_path_factory, monkeypatch):
    """Fails an excel_com test that leaves an Excel process of its own running, and stops only that process.

    The excel scripts record each Excel process they start in the NBA_EXCEL_PID_FILE file (excel/excel_session.ps1).
    Other Excel processes, such as the user's own, are never stopped. Tests without the marker are not affected.
    """
    if request.node.get_closest_marker("excel_com") is None:
        yield
        return
    pid_file = tmp_path_factory.mktemp("excel_sessions") / "excel_pids.txt"
    monkeypatch.setenv(PID_FILE_ENV, str(pid_file))
    before = excel_process_ids()
    yield
    sessions = read_pid_file(pid_file)
    by_script = [session for session in sessions if session.stopped_by_script]
    if by_script:
        warnings.warn("Excel did not exit after Quit and its script stopped it: " + "; ".join(
            f"PID {session.pid} ({session.label})" for session in by_script), stacklevel=1)
    left = stop_leftovers([session for session in sessions if not session.stopped_by_script], wait=EXCEL_EXIT_WAIT)
    # Scripts from an earlier commit, which some tests build with, do not record their sessions. Only report those.
    unrecorded = excel_process_ids() - before - {session.pid for session in sessions}
    if unrecorded:
        warnings.warn(f"Excel processes not recorded by any script are running and were left alone: {sorted(unrecorded)}",
                      stacklevel=1)
    if left:
        pytest.fail(f"{len(left)} Excel process(es) started by this test were still running {EXCEL_EXIT_WAIT:.0f} s "
                    "after it ended and were stopped: " + "; ".join(
                        f"PID {session.pid} ({session.label})" for session in left))
