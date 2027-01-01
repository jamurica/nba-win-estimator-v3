"""The block of the network that every test runs under."""

import os
import socket

import pytest

from nba_win_estimator import odds_source


def test_no_test_reaches_the_internet_and_no_key_is_seen():
    for call in (lambda: socket.create_connection(("192.0.2.1", 443), 1), lambda: socket.getaddrinfo("example.com", 443),
                 lambda: socket.socket().connect_ex(("192.0.2.1", 443))):
        with pytest.raises(PermissionError, match="tried to use the network"):
            call()
    assert odds_source.KEY_ENV not in os.environ
    with pytest.raises(odds_source.OddsError, match="could not be reached"):
        odds_source.Client("made-up-key").get("/v4/account")
