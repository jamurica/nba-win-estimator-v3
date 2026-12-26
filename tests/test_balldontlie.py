import io
import json
from datetime import UTC, datetime, timedelta
from email.message import Message
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import pytest

from nba_win_estimator import balldontlie
from nba_win_estimator.balldontlie import (
    BallDontLieError,
    fetch_game,
    fetch_games_snapshot,
    load_games_snapshot,
)

TEST_KEY = "test-credential-that-must-not-be-saved"
SEASON = {"seasons[]": [2025]}


class Clock:
    def __init__(self):
        self.seconds = 1_800_000_000.0

    def time(self):
        return self.seconds

    def monotonic(self):
        return self.seconds

    def sleep(self, seconds):
        self.seconds += seconds


class Response(io.BytesIO):
    status = 200

    def __init__(self, value):
        super().__init__(value if isinstance(value, bytes) else json.dumps(value).encode())
        self.headers = Message()
        self.headers["Content-Type"] = "application/json"


class Transport:
    def __init__(self, clock):
        self.clock = clock
        self.path = "/v1/games"
        self.responses = []
        self.calls = []

    def opener(self, proxy, redirects):
        assert not proxy.proxies
        assert isinstance(redirects, balldontlie._NoRedirect)
        assert redirects.redirect_request(None, None, 302, "", None, "https://example.com") is None
        return self

    def open(self, request, timeout):
        url = urlsplit(request.full_url)
        assert (url.scheme, url.netloc, url.path) == ("https", "api.balldontlie.io", self.path)
        assert TEST_KEY not in request.full_url
        assert "Authorization" not in request.headers
        assert request.unredirected_hdrs["Authorization"] == TEST_KEY
        assert timeout == balldontlie.REQUEST_TIMEOUT
        self.calls.append((self.clock.time(), parse_qs(url.query)))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return Response(response)


@pytest.fixture
def transport(monkeypatch, tmp_path):
    clock = Clock()
    transport = Transport(clock)
    monkeypatch.setattr(balldontlie, "time", clock)
    monkeypatch.setattr(balldontlie, "_rate_dir", lambda: tmp_path / "rate")
    monkeypatch.setattr(balldontlie, "build_opener", transport.opener)
    monkeypatch.setenv(balldontlie.API_KEY_ENV, TEST_KEY)
    return transport


def _game(game_id, **fields):
    return {
        "id": game_id,
        "status_state": "scheduled",
        "home_team": {"id": 2, "abbreviation": "BOS", "extra": TEST_KEY},
        "visitor_team": {"id": 23, "abbreviation": "PHI"},
        "secret": TEST_KEY,
        **fields,
    }


def _page(*rows, cursor=None):
    return {"data": list(rows), "meta": {"next_cursor": cursor}, "secret": TEST_KEY}


def _http_error(code, retry_after=None):
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return HTTPError(f"https://example.com/{TEST_KEY}", code, TEST_KEY, headers, io.BytesIO())


def test_snapshot_is_redacted_and_reused_offline(transport, tmp_path, monkeypatch):
    transport.responses.extend([_page(_game(3), cursor=3), _page(_game(2))])
    cache = tmp_path / "cache"
    snapshot = fetch_games_snapshot(cache, SEASON)

    assert [row["id"] for row in snapshot.games] == [2, 3]
    assert snapshot.manifest["request_parameters"] == {"per_page": 100, **SEASON}
    assert snapshot.manifest["page_count"] == 2
    assert snapshot.manifest["game_count"] == 2
    assert snapshot.path.stem == snapshot.manifest["sha256"]
    assert snapshot.manifest["extraction_started_at_utc"] <= (
        snapshot.manifest["extraction_completed_at_utc"]
    )
    assert transport.calls[1][1]["cursor"] == ["3"]
    assert transport.calls[1][0] - transport.calls[0][0] == 15
    assert all(TEST_KEY.encode() not in path.read_bytes() for path in cache.rglob("*.json"))
    assert not list((cache / "progress").glob("*.json"))

    monkeypatch.delenv(balldontlie.API_KEY_ENV)
    assert fetch_games_snapshot(cache, SEASON, offline=True) == snapshot
    assert fetch_games_snapshot(cache, SEASON) == snapshot
    assert len(transport.calls) == 2

    snapshot.path.write_text('{"data":[]}', encoding="utf-8")
    with pytest.raises(BallDontLieError, match="checksum or size"):
        fetch_games_snapshot(cache, SEASON, offline=True)


def test_restarts_at_last_verified_page(transport, tmp_path):
    transport.responses.extend([_page(_game(3), cursor=3), URLError(TEST_KEY)])
    cache = tmp_path / "cache"

    with pytest.raises(BallDontLieError, match="Could not retrieve") as exc:
        fetch_games_snapshot(cache, SEASON)
    assert TEST_KEY not in str(exc.value)
    with pytest.raises(BallDontLieError, match="No verified"):
        fetch_games_snapshot(cache, SEASON, offline=True)

    transport.responses.append(_page(_game(4)))
    snapshot = fetch_games_snapshot(cache, SEASON)
    assert [row["id"] for row in snapshot.games] == [3, 4]
    assert [params.get("cursor") for _, params in transport.calls] == [None, ["3"], ["3"]]


def test_live_fetch_does_not_resume_a_stale_checkpoint(transport, tmp_path, monkeypatch):
    transport.responses.extend([_page(_game(3), cursor=3), URLError(TEST_KEY)])
    cache = tmp_path / "cache"
    started = datetime.now(UTC) - timedelta(minutes=10)
    monkeypatch.setattr(balldontlie, "_utc_now", lambda: started.isoformat())
    with pytest.raises(BallDontLieError, match="Could not retrieve"):
        fetch_games_snapshot(cache, SEASON)

    monkeypatch.setattr(balldontlie, "_utc_now", lambda: datetime.now(UTC).isoformat())
    transport.responses.append(_page(_game(4)))
    snapshot = fetch_games_snapshot(cache, SEASON, max_checkpoint_age=300)
    assert [row["id"] for row in snapshot.games] == [4]
    assert "cursor" not in transport.calls[-1][1]


def test_refresh_preserves_old_manifest_and_rate_across_cache_directories(transport, tmp_path):
    transport.responses.extend([_page(_game(3)), _page(_game(4)), _page(_game(5))])
    cache = tmp_path / "cache"
    original = fetch_games_snapshot(cache, SEASON)
    refreshed = fetch_games_snapshot(cache, SEASON, force_refresh=True)
    fetch_games_snapshot(tmp_path / "other", SEASON)

    assert refreshed.path != original.path
    assert load_games_snapshot(original.manifest_path) == original
    assert fetch_games_snapshot(cache, SEASON, offline=True) == refreshed
    timestamps = [timestamp for timestamp, _ in transport.calls]
    assert timestamps == [timestamps[0], timestamps[0] + 15, timestamps[0] + 30]

    original.manifest_path.write_bytes(original.manifest_path.read_bytes() + b"\n")
    with pytest.raises(BallDontLieError, match="manifest failed checksum"):
        load_games_snapshot(original.manifest_path)


def test_rate_limit_retry_after_is_honored_without_credential_diagnostics(transport, tmp_path):
    transport.responses.extend([_http_error(429, "42"), _page(_game(3)), _http_error(403)])
    fetch_games_snapshot(tmp_path / "first", {"dates[]": ["2026-12-01"]})
    assert transport.calls[1][0] - transport.calls[0][0] == 42

    with pytest.raises(BallDontLieError, match="HTTP 403") as exc:
        fetch_games_snapshot(tmp_path / "second", SEASON)
    assert TEST_KEY not in str(exc.value)


def test_one_game_is_asked_for_by_its_id_and_the_answer_is_kept(transport, tmp_path, monkeypatch):
    transport.path = "/v1/games/7"
    transport.responses.extend([{"data": _game(7, date="2027-01-15")}, {"data": _game(7, date="2027-01-16")}])
    cache = tmp_path / "cache"
    first, second = fetch_game(cache, 7), fetch_game(cache, 7)
    assert (first.game["date"], second.game["date"]) == ("2027-01-15", "2027-01-16")  # Never from the cache.
    assert transport.calls[0][1] == {} and transport.calls[1][0] - transport.calls[0][0] == 15
    kept = json.loads((cache / "lookups" / f"{first.sha256}.json").read_bytes())["data"]
    assert kept == first.game and "secret" not in kept
    manifests = [json.loads(path.read_bytes()) for path in (cache / "lookups").glob("7-*.manifest.json")]
    assert {row["sha256"] for row in manifests} == {first.sha256, second.sha256}
    assert {row["source_url"] for row in manifests} == {"https://api.balldontlie.io/v1/games/7"}
    assert all(TEST_KEY.encode() not in path.read_bytes() for path in cache.rglob("*.json"))
    monkeypatch.delenv(balldontlie.API_KEY_ENV)
    with pytest.raises(BallDontLieError, match="Set a valid"):
        fetch_game(cache, 7)


@pytest.mark.parametrize(("response", "error"), [
    (_http_error(404), "HTTP 404"), (_http_error(429, "42"), "rate limit"), (URLError("down"), "Could not retrieve"),
    ({"data": _game(8)}, "another game"), ({"data": []}, "Missing BALLDONTLIE game"), ({"meta": {}}, "Missing"),
    (b"<html>", "BALLDONTLIE game"), ({"data": _game(7, status_state=TEST_KEY)}, "unsafe"),
])
def test_an_answer_about_one_game_that_does_not_help_is_an_error_after_one_attempt(transport, tmp_path, response, error):
    transport.path = "/v1/games/7"
    transport.responses.append(response)
    with pytest.raises(BallDontLieError, match=error) as caught:
        fetch_game(tmp_path / "cache", 7)
    assert TEST_KEY not in str(caught.value) and len(transport.calls) == 1
    assert not list((tmp_path / "cache" / "lookups").glob("*.json"))


@pytest.mark.parametrize("number", [0, -3, "7", True, None])
def test_only_a_game_id_is_asked_for(transport, tmp_path, number):
    with pytest.raises(BallDontLieError, match="positive"):
        fetch_game(tmp_path / "cache", number)
    assert not transport.calls


def test_rate_limit_remains_bounded_across_windows(transport, tmp_path):
    transport.responses.append(_http_error(429, "600"))
    with pytest.raises(BallDontLieError, match="Retry-After exceeds"):
        fetch_games_snapshot(tmp_path / "first", SEASON)
    with pytest.raises(BallDontLieError, match="cooldown exceeds"):
        fetch_games_snapshot(tmp_path / "second", SEASON)
    assert len(transport.calls) == 1


@pytest.mark.parametrize(
    ("responses", "error"),
    [
        ([_page(_game(3), cursor=3), _page(_game(4), cursor=3)], "repeated"),
        ([_page(_game(3, status_state=TEST_KEY))], "unsafe"),
        ([_page(_game(3), cursor="3")], "cursor"),
        ([_page(*(_game(i) for i in range(1, 102)))], "page"),
        ([b" " * (balldontlie.MAX_PAGE_BYTES + 1)], "byte limit"),
    ],
)
def test_unsafe_pages_never_become_snapshots(transport, tmp_path, responses, error):
    transport.responses.extend(responses)
    cache = tmp_path / "cache"
    with pytest.raises(BallDontLieError, match=error) as exc:
        fetch_games_snapshot(cache, SEASON)
    assert TEST_KEY not in str(exc.value)
    assert not list((cache / "manifests").glob("*.json"))
    assert all(TEST_KEY.encode() not in path.read_bytes() for path in cache.rglob("*.json"))


def test_an_odd_row_stays_without_its_odd_values(transport, tmp_path):
    odd = _game(5, status_state=["final"], home_team_score=101.0, datetime="x" * 200, period=float("inf"))
    transport.responses.append(json.dumps({"data": [odd, {**_game(6), "id": None}, {**_game(7), "home_team": "BOS"}],
                                           "meta": {}}).encode())
    snapshot = fetch_games_snapshot(tmp_path / "cache", SEASON)
    nameless, first, second = snapshot.games
    assert first["home_team_score"] == 101 and not {"status_state", "datetime", "period"} & set(first)
    assert (nameless["id"], nameless["home_team"]["abbreviation"], second["home_team"]) == (None, "BOS", {})
    assert fetch_games_snapshot(tmp_path / "cache", SEASON, offline=True).games == snapshot.games


def test_a_game_on_two_pages_is_kept_once_as_the_later_page_has_it(transport, tmp_path):
    final = {"status_state": "final", "home_team_score": 101, "visitor_team_score": 99}
    transport.responses.extend([
        _page(_game(3, status_state="in_progress"), _game(4, **final), _game(6, **final), cursor=3),
        _page(_game(3, **final), _game(4, **{**final, "home_team_score": 111}), _game(6, **final)),
    ])
    first, second, third = fetch_games_snapshot(tmp_path / "cache", SEASON).games
    assert first["status_state"] == "final" and third["home_team_score"] == 101
    # Two different final scores: the row keeps none, so the merge names this game and does not count it.
    assert second["status_state"] == "final" and not {"home_team_score", "visitor_team_score"} & set(second)


@pytest.mark.parametrize(
    "query", [{}, {"seasons[]": [2024, 2025]}, {"dates[]": ["2026-02-29"]}, {"key": TEST_KEY}]
)
def test_only_bounded_known_query_values_are_accepted(transport, tmp_path, query):
    with pytest.raises(BallDontLieError) as exc:
        fetch_games_snapshot(tmp_path / "cache", query)
    assert TEST_KEY not in str(exc.value)
    assert not transport.calls


def test_period_scores_are_kept_and_old_manifests_still_load(transport, tmp_path):
    periods = {
        "home_q1": 30, "home_q2": 25, "home_q3": 28, "home_q4": 27, "home_ot1": None,
        "visitor_q1": 24, "visitor_q2": 26, "visitor_q3": 22, "visitor_q4": 28,
        "home_timeouts_remaining": 2,
    }
    transport.responses.append(_page(_game(4, **periods)))
    cache = tmp_path / "cache"
    snapshot = fetch_games_snapshot(cache, SEASON)

    row = snapshot.games[0]
    assert row["home_q1"] == 30 and row["visitor_q4"] == 28 and row["home_ot1"] is None
    assert "home_timeouts_remaining" not in row
    assert snapshot.manifest["allowed_game_fields"] == list(balldontlie.GAME_FIELDS)
    assert set(balldontlie.PERIOD_FIELDS) <= set(balldontlie.GAME_FIELDS)

    # A v4.1 manifest has no allowed-field list and still verifies.
    legacy = {key: value for key, value in snapshot.manifest.items() if key != "allowed_game_fields"}
    content = balldontlie._json_bytes(legacy)
    path = cache / "manifests" / f"{balldontlie._digest(content)}.json"
    path.write_bytes(content)
    assert load_games_snapshot(path).games == snapshot.games

    broken = {**legacy, "allowed_game_fields": "home_q1"}
    content = balldontlie._json_bytes(broken)
    path = cache / "manifests" / f"{balldontlie._digest(content)}.json"
    path.write_bytes(content)
    with pytest.raises(BallDontLieError, match="allowed game fields"):
        load_games_snapshot(path)
