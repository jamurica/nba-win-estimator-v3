"""Use verified season snapshots and overlapping NBA-date deltas for the daily feed."""

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory

from .balldontlie import (
    PAGE_SIZE,
    GameSnapshot,
    fetch_games_snapshot,
    load_games_snapshot,
)
from .current_data import (
    CALENDARS,
    CLOSED_SEASONS,
    DAY,
    FINAL,
    INACTIVE_STATES,
    SUPPORTED_SEASON,
    GameObservation,
    normalize_observation,
    reconcile_observations,
    utc_datetime,
    validate_final_history,
)
from .data import DataValidationError, _atomic_write

SOURCE_CACHE = "cache/balldontlie-nba-v1"
STATE_FILE = "source_state_v32.json"
RECENT = timedelta(minutes=5)
LOOKBACK = timedelta(days=6)
_MANIFEST = re.compile(r"[0-9a-f]{64}\.json")


def snapshot_time(snapshot: GameSnapshot, *, started: bool = False) -> datetime:
    field = "extraction_started_at_utc" if started else "extraction_completed_at_utc"
    return utc_datetime(snapshot.manifest[field])


def interval(snapshot: GameSnapshot) -> tuple[int, date, date]:
    params = snapshot.manifest["request_parameters"]
    try:
        year, = params["seasons[]"]
        return int(year) + 1, date.fromisoformat(params["start_date"]), date.fromisoformat(params["end_date"])
    except (KeyError, TypeError, ValueError):
        raise DataValidationError("The catalogue contains an unbounded snapshot") from None


def snapshot_observations(snapshot: GameSnapshot, season: int, start: date, end: date):
    observed_at = snapshot_time(snapshot)
    return [
        normalize_observation(row, season=season, start=start, end=end,
                              observed_at=observed_at, snapshot_sha256=snapshot.manifest["sha256"])
        for row in snapshot.games
    ]


def manifest_references(snapshots: Iterable[GameSnapshot]) -> list[dict]:
    return [
        {
            "manifest": snapshot.manifest_path.name,
            "sha256": snapshot.manifest["sha256"],
            "extraction_completed_at_utc": snapshot.manifest["extraction_completed_at_utc"],
        }
        for snapshot in snapshots
    ]


def read_catalogue(data_dir: Path, output: Path) -> list[GameSnapshot]:
    """Bootstrap from the v3.1 receipt and thereafter from the verified catalogue."""
    state = output / STATE_FILE
    if state.is_file():
        references = json.loads(state.read_bytes())["source_manifests"]
    elif (output / "live_quality.json").is_file():
        references = json.loads((output / "live_quality.json").read_bytes()).get(
            "latest_update", {}
        ).get("source_manifests", [])
    else:
        return []
    cache = data_dir / SOURCE_CACHE
    snapshots = []
    for row in references:
        name = row["manifest"]
        if not isinstance(name, str) or not _MANIFEST.fullmatch(name):
            raise DataValidationError("Invalid source catalogue manifest name")
        # The v3.1 archive overlap is verified by load_closed_history separately.
        snapshot = load_games_snapshot(cache / "manifests" / name)
        if snapshot.manifest["sha256"] != row["sha256"]:
            raise DataValidationError("Catalogue checksum differs from the verified snapshot")
        if interval(snapshot)[0] in CALENDARS:
            snapshots.append(snapshot)
    return snapshots


def covered_through(snapshots: Iterable[GameSnapshot], season: int) -> date:
    covered = CALENDARS[season].opening_day - DAY
    for _, start, end in sorted(window for item in snapshots if (window := interval(item))[0] == season):
        if start > covered + DAY:
            break
        covered = max(covered, end)
    return covered


def merge_windows(snapshots: Iterable[GameSnapshot], season: int) -> list[GameObservation]:
    """Use the newest covered dates while retaining earlier snapshots for audit."""
    rows = {}
    items = sorted((item for item in snapshots if interval(item)[0] == season),
                   key=lambda item: (snapshot_time(item), item.manifest_path.name))
    for item in items:
        _, start, end = interval(item)
        incoming = {row.fixture.game_id: row for row in snapshot_observations(item, season, start, end)}
        for game_id, old in list(rows.items()):
            replacement = incoming.get(game_id)
            if old.state == FINAL and replacement is not None and (
                replacement.state != FINAL or replacement.fixture != old.fixture
            ):
                raise DataValidationError(f"Verified final {game_id} changed fixture identity or final status")
            if not start <= old.fixture.game_date <= end or replacement is not None:
                continue
            if old.state not in INACTIVE_STATES:
                raise DataValidationError(f"Previously observed game {game_id} is absent from a refreshed window")
            del rows[game_id]
        rows.update(incoming)
    return reconcile_observations(rows.values())


def _prune(snapshots: Iterable[GameSnapshot]) -> list[GameSnapshot]:
    """Drop redundant references while preserving immutable cache artifacts."""
    unique = {item.manifest_path.name: item for item in snapshots}
    keep: list[GameSnapshot] = []
    for item in sorted(unique.values(), key=snapshot_time, reverse=True):
        season, start, end = interval(item)
        if not any(year == season and left <= start <= end <= right
                   for year, left, right in map(interval, keep)):
            keep.append(item)
    return list(reversed(keep))


def _download(cache: Path, season: int, start: date, end: date, *, force: bool) -> GameSnapshot:
    params = {"seasons[]": [season - 1], "start_date": start.isoformat(), "end_date": end.isoformat()}
    snapshot = fetch_games_snapshot(cache, params, force_refresh=force, max_checkpoint_age=0 if force else 300)
    if not force and datetime.now(UTC) - snapshot_time(snapshot, started=True) > RECENT:
        snapshot = fetch_games_snapshot(cache, params, force_refresh=True, max_checkpoint_age=300)
    return snapshot


def incremental_snapshot(cache: Path, snapshots: list[GameSnapshot], day: date) -> GameSnapshot:
    previous = covered_through(snapshots, SUPPORTED_SEASON)
    opening = CALENDARS[SUPPORTED_SEASON].opening_day
    start = max(opening, min(day - LOOKBACK, previous + DAY))
    pending = [
        row.fixture.game_date for row in merge_windows(snapshots, SUPPORTED_SEASON)
        if row.fixture.game_date < day and row.state not in INACTIVE_STATES | {FINAL}
    ]
    if pending:
        start = min(start, min(pending))
    return _download(cache, SUPPORTED_SEASON, start, day, force=False)


def refresh_ranges(start: date, end: date, upper: date) -> list[tuple[int, date, date]]:
    if start > end or end > upper or start < CALENDARS[min(CLOSED_SEASONS)].opening_day:
        raise DataValidationError("Select ordered dates within the verified BALLDONTLIE calendar")
    return [
        (year, max(start, calendar.opening_day), min(end, calendar.last_game or upper))
        for year, calendar in CALENDARS.items()
        if max(start, calendar.opening_day) <= min(end, calendar.last_game or upper)
    ]


def estimate_full_requests(snapshots: list[GameSnapshot], day: date) -> int:
    """Estimate pages from verified counts and plausible counts for unseen dates."""
    estimate = 0
    for year in (*CLOSED_SEASONS, SUPPORTED_SEASON):
        known = len(merge_windows(snapshots, year))
        missing_days = max(0, ((CALENDARS[year].last_game or day) - covered_through(snapshots, year)).days)
        expected = known + 10 * missing_days
        estimate += max(1, ceil(expected / PAGE_SIZE))
    return estimate


@dataclass(slots=True)
class VerifiedSources:
    snapshots: list[GameSnapshot]
    closed: list[GameObservation]
    current: list[GameObservation]
    covered_through: date


def verify_catalogue(snapshots: list[GameSnapshot], day: date) -> VerifiedSources:
    closed = []
    for year in CLOSED_SEASONS:
        if covered_through(snapshots, year) < CALENDARS[year].last_game:
            raise DataValidationError(f"Source catalogue has a gap in season {year}")
        items = merge_windows(snapshots, year)
        validate_final_history([game for row in items if (game := row.completed_game()) is not None], year)
        closed.extend(items)
    covered = covered_through(snapshots, SUPPORTED_SEASON)
    if covered < day:
        raise DataValidationError(f"Verified NBA scores and schedule extend through {covered}")
    return VerifiedSources(
        _prune(snapshots), closed,
        merge_windows(snapshots, SUPPORTED_SEASON), covered,
    )


def adopt_catalogue(output: Path, verified: VerifiedSources) -> None:
    refs = manifest_references(verified.snapshots)
    _atomic_write(output / STATE_FILE, (json.dumps({"source_manifests": refs}, sort_keys=True) + "\n").encode())


def force_catalogue(
    data_dir: Path, prior: list[GameSnapshot], ranges: list[tuple[int, date, date]], day: date,
) -> VerifiedSources:
    """Keep the live cache untouched until all replacement windows validate."""
    cache = data_dir / SOURCE_CACHE
    cache.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="v32-refresh-", dir=cache) as temp:
        stage = Path(temp)
        updates = [_download(stage, season, start, end, force=True) for season, start, end in ranges]
        verified = verify_catalogue([*prior, *updates], day)
        for snapshot in updates:
            for path in (snapshot.path, snapshot.manifest_path):
                target = cache / path.relative_to(stage)
                if not target.is_file():
                    _atomic_write(target, path.read_bytes())
        imported = [load_games_snapshot(cache / "manifests" / item.manifest_path.name)
                    for item in updates]
    return verify_catalogue([*prior, *imported], verified.covered_through)
