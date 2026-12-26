"""Fetch and verify local snapshots from the BALLDONTLIE NBA Games endpoint."""

import errno
import hashlib
import http.client
import json
import math
import os
import re
import time
from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from tempfile import gettempdir
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .data import _atomic_write

SOURCE_URL = "https://api.balldontlie.io/v1/games"
SOURCE_TERMS = "https://www.balldontlie.io/terms.html"
SOURCE_REFERENCE = "https://docs.balldontlie.io/#get-all-games"
GAME_REFERENCE = "https://docs.balldontlie.io/#get-a-specific-game"
SOURCE_VERSION = "NBA Games v1"
API_KEY_ENV = "BALLDONTLIE_API_KEY"
PAGE_SIZE = 100
MAX_PAGES = 32
MAX_PAGE_BYTES = 1024 * 1024
MAX_SNAPSHOT_BYTES = 8 * 1024 * 1024
MIN_REQUEST_INTERVAL = 15
MAX_RETRY_AFTER = 120
MAX_ATTEMPTS = 3
MAX_CHECKPOINT_AGE = 24 * 60 * 60
REQUEST_TIMEOUT = 30
LOCK_TIMEOUT = 20 * 60
SEASON_TYPES = {"preseason", "regular", "ist", "playin", "playoffs"}
GAME_FIELDS = (
    "id",
    "date",
    "datetime",
    "season",
    "season_type",
    "postseason",
    "postponed",
    "ist_stage",
    "status",
    "status_state",
    "period",
    "time",
    "home_team_score",
    "visitor_team_score",
    "neutral_site",
)
# v4.2 keeps the documented period scores. Older snapshots simply lack these fields.
PERIOD_FIELDS = tuple(
    f"{side}_{period}"
    for side in ("home", "visitor")
    for period in ("q1", "q2", "q3", "q4", "ot1", "ot2", "ot3")
)
GAME_FIELDS = GAME_FIELDS + PERIOD_FIELDS
TEAM_FIELDS = ("id", "abbreviation", "city", "name", "full_name")


class BallDontLieError(ValueError):
    """The snapshot or the provider response failed verification."""


@dataclass(frozen=True, slots=True)
class GameSnapshot:
    """Verified game rows and the files that record their provenance."""

    path: Path
    manifest_path: Path
    games: tuple[dict, ...]
    manifest: dict


@dataclass(slots=True)
class RequestUsage:
    attempts: int = 0
    rate_limited: int = 0
    cache_hits: int = 0


_REQUEST_USAGE: ContextVar[RequestUsage | None] = ContextVar("nba_games_request_usage", default=None)


@contextmanager
def track_requests():
    """Count transport attempts and verified cache reads for one operation."""
    usage = RequestUsage()
    token = _REQUEST_USAGE.set(usage)
    try:
        yield usage
    finally:
        _REQUEST_USAGE.reset(token)


def _json_bytes(value) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()


def _digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _parse_json(content: bytes, label: str):
    try:
        return json.loads(content)
    except (ValueError, RecursionError):
        raise BallDontLieError(f"{label} is not valid JSON") from None


def _read(path: Path, limit: int = MAX_SNAPSHOT_BYTES) -> bytes:
    try:
        with path.open("rb") as stream:
            content = stream.read(limit + 1)
    except OSError:
        raise BallDontLieError("The BALLDONTLIE cache file could not be read") from None
    if len(content) > limit:
        raise BallDontLieError("The BALLDONTLIE cache file exceeds its byte limit")
    return content


def _day(value) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise BallDontLieError("Game date filters must be ISO calendar dates")
    try:
        date.fromisoformat(value)
    except ValueError:
        raise BallDontLieError("Game date filters must be valid calendar dates") from None
    return value


def _window(params: Mapping) -> dict:
    if not isinstance(params, Mapping) or set(params) - {
        "seasons[]", "dates[]", "start_date", "end_date", "season_type", "per_page"
    }:
        raise BallDontLieError("Unsupported BALLDONTLIE Games window parameters")

    query = {"per_page": PAGE_SIZE}
    if "per_page" in params and params["per_page"] != PAGE_SIZE:
        raise BallDontLieError("BALLDONTLIE Games uses 100 rows per page")
    if "seasons[]" in params:
        seasons = params["seasons[]"]
        if (
            not isinstance(seasons, (list, tuple))
            or len(seasons) != 1
            or type(seasons[0]) is not int
            or not 1946 <= seasons[0] <= 9998
        ):
            raise BallDontLieError("Supply one integer NBA season start year")
        query["seasons[]"] = list(seasons)
    if "dates[]" in params:
        dates = params["dates[]"]
        if not isinstance(dates, (list, tuple)) or not 1 <= len(dates) <= 31:
            raise BallDontLieError("Supply between one and 31 game dates")
        query["dates[]"] = sorted(set(map(_day, dates)))
    if "start_date" in params or "end_date" in params:
        start = _day(params.get("start_date"))
        end = _day(params.get("end_date"))
        days = (date.fromisoformat(end) - date.fromisoformat(start)).days
        if not 0 <= days <= 366:
            raise BallDontLieError("Supply an ordered date range spanning at most 367 days")
        query.update(start_date=start, end_date=end)
    if len(query) == 1:
        raise BallDontLieError("Supply a bounded BALLDONTLIE Games window")
    if "season_type" in params:
        season_type = params["season_type"]
        if not isinstance(season_type, str) or season_type not in SEASON_TYPES:
            raise BallDontLieError("Unsupported BALLDONTLIE season type filter")
        query["season_type"] = season_type
    return query


def _safe_fields(item: dict, fields: tuple[str, ...], key: str = "") -> dict:
    cleaned = {}
    for field in fields:
        if field not in item:
            continue
        value = item[field]
        if isinstance(value, str) and key and key in value:
            raise BallDontLieError("The provider returned an unsafe game field")
        if type(value) is float and value.is_integer():
            value = int(value)
        # Another odd value is dropped. If the field matters, the merge leaves out that game and names it.
        if value is None or type(value) in (bool, int) or (isinstance(value, str) and len(value) <= 160):
            cleaned[field] = value
    return cleaned


def _repeated(old: dict, new: dict) -> dict:
    """The later of two rows with one ID, as pages can overlap while games finish.

    With two different final scores nobody can say which is right, so the row keeps none and cannot be read.
    """
    scores = ("home_team_score", "visitor_team_score")
    if old.get("status_state") == new.get("status_state") == "final" and any(old.get(key) != new.get(key) for key in scores):
        return {field: value for field, value in new.items() if field not in scores}
    return new


def _games(rows, key: str = "") -> tuple[dict, ...]:
    """The rows without anything unsafe. A row that is odd in itself stays, also without its ID, to be named later."""
    if not isinstance(rows, list) or len(rows) > PAGE_SIZE * MAX_PAGES:
        raise BallDontLieError("Invalid BALLDONTLIE Games rows")
    games: dict[object, dict] = {}
    for number, row in enumerate(rows):
        if not isinstance(row, dict):
            raise BallDontLieError("Invalid BALLDONTLIE Games row")
        game = _safe_fields(row, GAME_FIELDS, key)
        game_id = game.get("id")
        if type(game_id) is not int or game_id < 1:
            game["id"] = game_id = None
        for field in ("home_team", "visitor_team"):
            team = row.get(field)
            # A game without its teams stays in the snapshot; the merge leaves out that game and names it.
            game[field] = _safe_fields(team, TEAM_FIELDS, key) if isinstance(team, dict) else {}
        place = game_id or f"row {number}"
        games[place] = _repeated(games[place], game) if place in games else game
    return tuple(games.values())


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _time_from_iso(value) -> datetime:
    try:
        timestamp = datetime.fromisoformat(value)
        if timestamp.utcoffset() != UTC.utcoffset(timestamp):
            raise ValueError
        return timestamp
    except (TypeError, ValueError):
        raise BallDontLieError("Invalid BALLDONTLIE extraction timestamp") from None


def load_games_snapshot(manifest_path: str | Path) -> GameSnapshot:
    """Load a completed snapshot, verifying its provenance, size and SHA-256."""
    manifest_path = Path(manifest_path)
    metadata = _read(manifest_path, MAX_PAGE_BYTES)
    if re.fullmatch(r"[a-f0-9]{64}\.json", manifest_path.name) and (
        _digest(metadata) != manifest_path.stem
    ):
        raise BallDontLieError("BALLDONTLIE manifest failed checksum verification")
    manifest = _parse_json(metadata, "Snapshot manifest")
    if not isinstance(manifest, dict):
        raise BallDontLieError("Invalid BALLDONTLIE snapshot manifest")
    digest = manifest.get("sha256")
    if (
        not isinstance(digest, str)
        or not re.fullmatch(r"[a-f0-9]{64}", digest)
        or manifest.get("schema_version") != 1
        or manifest.get("source_url") != SOURCE_URL
        or manifest.get("source_version") != SOURCE_VERSION
        or manifest.get("source_reference") != SOURCE_REFERENCE
        or manifest.get("terms_url") != SOURCE_TERMS
        or manifest.get("request_parameters") != _window(manifest.get("request_parameters"))
    ):
        raise BallDontLieError("Invalid BALLDONTLIE snapshot provenance")
    allowed = manifest.get("allowed_game_fields")
    if allowed is not None and (
        not isinstance(allowed, list) or not all(isinstance(field, str) for field in allowed)
    ):
        raise BallDontLieError("Invalid BALLDONTLIE allowed game fields")
    start = _time_from_iso(manifest.get("extraction_started_at_utc"))
    end = _time_from_iso(manifest.get("extraction_completed_at_utc"))
    page_count = manifest.get("page_count")
    if start > end or type(page_count) is not int or not 1 <= page_count <= MAX_PAGES:
        raise BallDontLieError("Invalid BALLDONTLIE extraction metadata")
    path = manifest_path.parent.parent / "snapshots" / f"{digest}.json"
    content = _read(path)
    if len(content) != manifest.get("bytes") or _digest(content) != digest:
        raise BallDontLieError("BALLDONTLIE snapshot failed checksum or size verification")
    data = _parse_json(content, "Snapshot")
    if not isinstance(data, dict):
        raise BallDontLieError("Invalid BALLDONTLIE snapshot")
    games = _games(data.get("data"))
    if len(games) != manifest.get("game_count"):
        raise BallDontLieError("BALLDONTLIE snapshot game count does not match the manifest")
    return GameSnapshot(path, manifest_path, games, manifest)


@contextmanager
def _locked(path: Path):
    """Hold an OS file lock that releases when the process exits."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(exist_ok=True)
    with path.open("r+b", buffering=0) as stream:
        if os.name == "nt":
            import msvcrt

            def acquire():
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)

            def release():
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            def acquire():
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

            def release():
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)

        deadline = time.monotonic() + LOCK_TIMEOUT
        while True:
            try:
                acquire()
                break
            except OSError as error:
                if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                if time.monotonic() >= deadline:
                    raise BallDontLieError("Timed out waiting for a BALLDONTLIE cache lock") from None
                time.sleep(0.1)
        try:
            yield
        finally:
            release()


def _rate_dir() -> Path:
    return Path(gettempdir()) / "nba-win-estimator-balldontlie-free-v1"


def _rate_file_delay(path: Path) -> float:
    if not path.exists():
        return 0
    try:
        delay = float(_read(path, 64)) - time.time()
    except ValueError:
        raise BallDontLieError("Invalid BALLDONTLIE rate limit cache") from None
    if not math.isfinite(delay):
        raise BallDontLieError("Invalid BALLDONTLIE rate limit clock")
    if delay > MAX_RETRY_AFTER + MIN_REQUEST_INTERVAL:
        raise BallDontLieError("BALLDONTLIE cooldown exceeds the automatic retry limit")
    return max(0, delay)


def request_wait() -> timedelta:
    """How long the next request has to wait for its turn, for example after an answer that asked for a pause."""
    return timedelta(seconds=_rate_file_delay(_rate_dir() / "next-request"))


def _set_rate_time(path: Path, delay: float) -> None:
    _atomic_write(path, str(time.time() + delay).encode("ascii"))


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _retry_after(value: str | None) -> float:
    if value is None:
        return MIN_REQUEST_INTERVAL
    if re.fullmatch(r"[0-9]{1,10}", value):
        return float(value)
    try:
        timestamp = parsedate_to_datetime(value)
        return max(0, timestamp.timestamp() - time.time())
    except (AttributeError, OSError, TypeError, ValueError, OverflowError):
        raise BallDontLieError("Invalid BALLDONTLIE Retry-After header") from None


def _read_response(response) -> bytes:
    deadline = time.monotonic() + REQUEST_TIMEOUT
    content = bytearray()
    while True:
        chunk = response.read1(min(65536, MAX_PAGE_BYTES - len(content) + 1))
        if time.monotonic() > deadline:
            raise BallDontLieError("BALLDONTLIE response timed out")
        if not chunk:
            return bytes(content)
        content.extend(chunk)
        if len(content) > MAX_PAGE_BYTES:
            raise BallDontLieError("BALLDONTLIE Games page exceeds its byte limit")


def _valid_cursor(value) -> bool:
    return type(value) is int and 0 < value <= 2**63 - 1


def _request(url: str, key: str, *, attempts: int = MAX_ATTEMPTS) -> bytes:
    """One rate-limited GET of the Games endpoint; a rate-limited answer is repeated up to ``attempts`` times."""
    request = Request(url)
    request.add_header("Accept", "application/json")
    request.add_unredirected_header("Authorization", key)
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    rate_path = _rate_dir() / "next-request"
    usage = _REQUEST_USAGE.get()
    for _ in range(attempts):
        with _locked(rate_path.with_suffix(".lock")):
            time.sleep(_rate_file_delay(rate_path))
            _set_rate_time(rate_path, MIN_REQUEST_INTERVAL)
            try:
                if usage is not None:
                    usage.attempts += 1
                with opener.open(request, timeout=REQUEST_TIMEOUT) as response:
                    if response.status != 200 or response.headers.get_content_type() != "application/json":
                        raise BallDontLieError("Expected HTTP 200 application/json from BALLDONTLIE")
                    content = _read_response(response)
            except HTTPError as error:
                with error:
                    if error.code != 429:
                        raise BallDontLieError(f"BALLDONTLIE Games returned HTTP {error.code}") from None
                    if usage is not None:
                        usage.rate_limited += 1
                    retry = _retry_after(error.headers.get("Retry-After"))
                _set_rate_time(rate_path, max(MIN_REQUEST_INTERVAL, retry))
                if retry > MAX_RETRY_AFTER:
                    raise BallDontLieError(
                        "BALLDONTLIE Retry-After exceeds the automatic retry limit"
                    ) from None
                continue
            except (URLError, OSError, http.client.HTTPException):
                raise BallDontLieError("Could not retrieve a BALLDONTLIE Games page") from None
        return content
    raise BallDontLieError("BALLDONTLIE Games rate limit persisted after bounded retries")


def _page(query: dict, cursor: int | None, key: str) -> tuple[tuple[dict, ...], int | None]:
    params = {**query, **({"cursor": cursor} if cursor is not None else {})}
    content = _request(f"{SOURCE_URL}?{urlencode(sorted(params.items()), doseq=True)}", key)
    page = _parse_json(content, "BALLDONTLIE Games page")
    if not isinstance(page, dict) or not isinstance(page.get("meta"), dict):
        raise BallDontLieError("Missing BALLDONTLIE Games pagination metadata")
    games = _games(page.get("data"), key)
    next_cursor = page["meta"].get("next_cursor")
    if len(games) > PAGE_SIZE or (
        next_cursor is not None and (not _valid_cursor(next_cursor) or not games)
    ):
        raise BallDontLieError("Invalid BALLDONTLIE Games page or cursor")
    return games, next_cursor


def _game(number: int, key: str) -> dict:
    """One game by its ID ("Get a Specific Game"): an object under ``data``, with the fields of a list row.

    One attempt only, so that asking about one game cannot make the schedule read before it too old to use.
    """
    answer = _parse_json(_request(f"{SOURCE_URL}/{number}", key, attempts=1), "BALLDONTLIE game")
    row = answer.get("data") if isinstance(answer, dict) else None
    if not isinstance(row, dict):
        raise BallDontLieError("Missing BALLDONTLIE game")
    game, = _games([row], key)
    return game


def _checkpoint(path: Path, query: dict, key: str, max_age: int) -> dict:
    if path.exists():
        saved = _parse_json(_read(path), "BALLDONTLIE checkpoint")
        if not isinstance(saved, dict) or type(saved.get("state")) is not dict:
            raise BallDontLieError("Invalid BALLDONTLIE checkpoint")
        state = saved["state"]
        if _digest(_json_bytes(state)) != saved.get("sha256") or state.get("query") != query:
            raise BallDontLieError("BALLDONTLIE checkpoint failed verification")
        age = (datetime.now(UTC) - _time_from_iso(state.get("started"))).total_seconds()
        if 0 <= age < max_age:
            cursors = state.get("cursors")
            if (
                not isinstance(cursors, list)
                or not 1 <= len(cursors) <= MAX_PAGES + 1
                or cursors[0] is not None
            ):
                raise BallDontLieError("Invalid BALLDONTLIE checkpoint cursor history")
            visited = cursors[1:-1] if cursors[-1] is None else cursors[1:]
            if not all(map(_valid_cursor, visited)) or len(visited) != len(set(visited)):
                raise BallDontLieError("Invalid BALLDONTLIE checkpoint cursor history")
            state["games"] = list(_games(state.get("games"), key))
            return state
    return {"query": query, "started": _utc_now(), "games": [], "cursors": [None]}


def _write_checkpoint(path: Path, state: dict) -> None:
    data = _json_bytes(state)
    content = _json_bytes({"state": state, "sha256": _digest(data)})
    if len(content) > MAX_SNAPSHOT_BYTES:
        raise BallDontLieError("BALLDONTLIE checkpoint exceeds its byte limit")
    _atomic_write(path, content)


def _download(
    cache_dir: Path, progress: Path, latest: Path, query: dict, key: str, max_checkpoint_age: int
) -> GameSnapshot:
    state = _checkpoint(progress, query, key, max_checkpoint_age)
    cursors = state["cursors"]
    rows = state["games"]
    while len(cursors) == 1 or cursors[-1] is not None:
        if len(cursors) > MAX_PAGES:
            raise BallDontLieError("BALLDONTLIE Games exceeded the pagination limit")
        games, next_cursor = _page(query, cursors[-1], key)
        if next_cursor is not None and next_cursor in cursors:
            raise BallDontLieError("BALLDONTLIE Games repeated a pagination cursor")
        if next_cursor is not None and len(cursors) == MAX_PAGES:
            raise BallDontLieError("BALLDONTLIE Games exceeded the pagination limit")
        rows[:] = _games([*rows, *games])
        cursors.append(next_cursor)
        _write_checkpoint(progress, state)

    content = _json_bytes({"data": sorted(rows, key=lambda row: row["id"] or 0)})
    digest = _digest(content)
    data_path = cache_dir / "snapshots" / f"{digest}.json"
    if not data_path.exists() or _read(data_path) != content:
        _atomic_write(data_path, content)
    manifest = {
        "schema_version": 1,
        "source": "BALLDONTLIE NBA Games",
        "source_url": SOURCE_URL,
        "source_reference": SOURCE_REFERENCE,
        "source_version": SOURCE_VERSION,
        "terms_url": SOURCE_TERMS,
        "request_parameters": query,
        "extraction_started_at_utc": state["started"],
        "extraction_completed_at_utc": _utc_now(),
        "sha256": digest,
        "bytes": len(content),
        "page_count": len(cursors) - 1,
        "game_count": len(rows),
        "allowed_game_fields": list(GAME_FIELDS),
    }
    metadata = _json_bytes(manifest)
    manifest_path = cache_dir / "manifests" / f"{_digest(metadata)}.json"
    _atomic_write(manifest_path, metadata)
    snapshot = load_games_snapshot(manifest_path)
    _atomic_write(latest, metadata)
    progress.unlink()
    return snapshot


def fetch_games_snapshot(
    cache_dir: str | Path,
    params: Mapping,
    *,
    offline: bool = False,
    force_refresh: bool = False,
    max_checkpoint_age: int = MAX_CHECKPOINT_AGE,
) -> GameSnapshot:
    """Fetch one Games window, or reuse its verified local snapshot.

    A window accepts one start year in `seasons[]`, up to 31 `dates[]`,
    or a bounded `start_date` and `end_date` range. The documented `season_type`
    filter is optional. Incomplete downloads can resume for up to 24 hours.
    """
    if not 0 <= max_checkpoint_age <= MAX_CHECKPOINT_AGE:
        raise BallDontLieError("The checkpoint age must be between zero and 24 hours")
    if offline and force_refresh:
        raise BallDontLieError("Offline mode cannot force a BALLDONTLIE refresh")
    query = _window(params)
    cache_dir = Path(cache_dir).resolve()
    window_id = _digest(_json_bytes(query))
    latest = cache_dir / "manifests" / f"{window_id}.latest.json"
    if offline or (latest.exists() and not force_refresh):
        return _load_window(latest, query)
    progress = cache_dir / "progress" / f"{window_id}.json"
    with _locked(progress.with_suffix(".lock")):
        if latest.exists() and not force_refresh:
            return _load_window(latest, query)
        return _download(cache_dir, progress, latest, query, _api_key(), max_checkpoint_age)


def _api_key() -> str:
    key = os.environ.get(API_KEY_ENV, "").strip()
    if not key or len(key) > 512 or any(not 33 <= ord(char) <= 126 for char in key):
        raise BallDontLieError(f"Set a valid {API_KEY_ENV} for live retrieval")
    return key


@dataclass(frozen=True, slots=True)
class GameAnswer:
    """The provider's answer about one game, and the checksum of the file that keeps it."""

    game: dict
    observed_at: datetime
    sha256: str


def fetch_game(cache_dir: str | Path, number: int) -> GameAnswer:
    """Ask for one game by its ID and keep the answer, with its provenance, under ``lookups`` in the cache.

    A list window answers for its dates only, so it cannot say where a game went that left them. The request goes to
    the same endpoint, with the same key, rate limit and checks, and is never answered from the cache.
    """
    if type(number) is not int or number < 1:
        raise BallDontLieError("Supply one positive BALLDONTLIE game ID")
    folder = Path(cache_dir).resolve() / "lookups"
    with _locked(folder / f"{number}.lock"):
        game = _game(number, _api_key())
        if game["id"] != number:
            raise BallDontLieError("BALLDONTLIE answered with another game")
        observed = _utc_now()
        content = _json_bytes({"data": game})
        digest = _digest(content)
        _atomic_write(folder / f"{digest}.json", content)
        metadata = _json_bytes({
            "schema_version": 1, "source": "BALLDONTLIE NBA Games", "source_url": f"{SOURCE_URL}/{number}",
            "source_reference": GAME_REFERENCE, "source_version": SOURCE_VERSION, "terms_url": SOURCE_TERMS,
            "game_id": number, "extraction_completed_at_utc": observed, "sha256": digest, "bytes": len(content),
            "allowed_game_fields": list(GAME_FIELDS),
        })
        _atomic_write(folder / f"{number}-{_digest(metadata)[:16]}.manifest.json", metadata)
    return GameAnswer(game, _time_from_iso(observed), digest)


def _load_window(latest: Path, query: dict) -> GameSnapshot:
    if not latest.is_file():
        raise BallDontLieError("No verified BALLDONTLIE snapshot for this window")
    manifest_path = latest.with_name(f"{_digest(_read(latest, MAX_PAGE_BYTES))}.json")
    snapshot = load_games_snapshot(manifest_path)
    if snapshot.manifest["request_parameters"] != query:
        raise BallDontLieError("BALLDONTLIE cache manifest is for a different window")
    usage = _REQUEST_USAGE.get()
    if usage is not None:
        usage.cache_hits += 1
    return snapshot
