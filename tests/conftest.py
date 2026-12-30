import os
import socket

import pytest

from nba_win_estimator import bias_pricing

LOCAL = {"localhost", "127.0.0.1", "::1", "0.0.0.0", "", None}


def _refuse(address) -> None:
    host = address[0] if isinstance(address, tuple) else None
    if (host.decode() if isinstance(host, bytes) else host) not in LOCAL:
        raise PermissionError("A test tried to use the network")


@pytest.fixture(autouse=True, scope="session")
def no_network():
    """No test reaches a source on the internet, whatever a key of this computer would allow. Only this computer answers."""
    kept = {name: os.environ.pop(name, None) for name in ("ODDSPAPI_API_KEY", "BALLDONTLIE_API_KEY")}
    with pytest.MonkeyPatch.context() as patch:
        connect, connect_ex, names = socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo
        patch.setattr(socket.socket, "connect", lambda self, address: (_refuse(address), connect(self, address))[1])
        patch.setattr(socket.socket, "connect_ex", lambda self, address: (_refuse(address), connect_ex(self, address))[1])
        patch.setattr(socket, "getaddrinfo", lambda host, *rest, **more: (_refuse((host,)), names(host, *rest, **more))[1])
        yield
    os.environ.update({name: value for name, value in kept.items() if value is not None})


@pytest.fixture
def certain_bias(monkeypatch):
    """A bias known to be zero. Pricing then equals the empirical distribution of centred residuals."""
    exact = {key: bias_pricing.Prior(0.0, 0.0, 0.0, 7) for key in bias_pricing.season_priors()}
    monkeypatch.setattr(bias_pricing, "season_priors", lambda: exact)


def pytest_terminal_summary(terminalreporter):
    """On GitHub, name the failed tests as annotations: they can be read without opening the log."""
    if os.environ.get("GITHUB_ACTIONS") == "true":
        for report in (terminalreporter.stats.get("failed", []) + terminalreporter.stats.get("error", []))[:9]:
            text = f"{report.nodeid} {str(report.longrepr)[-1500:]}".replace("%", "%25").replace("\r", "").replace("\n", "%0A")
            terminalreporter.write_line(f"::error title=Failed test::{text}")
