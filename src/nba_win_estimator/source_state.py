"""Use verified season snapshots and overlapping NBA-date deltas for the daily feed."""

import json
import re
from collections.abc import Container, Iterable
from dataclasses import dataclass, field, replace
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
    RECORDED,
    SCHEDULE_EXCEPTIONS,
    SOURCE_TEAMS,
    SUPPORTED_SEASON,
    GameObservation,
    normalize_observation,
    reconcile_observations,
    utc_datetime,
    validate_final_history,
)
from .data import DataValidationError, _atomic_write
from .teams import team_id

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
    return load_references(data_dir, references)


def load_references(data_dir: Path, references: Iterable[dict]) -> list[GameSnapshot]:
    """The downloads behind a list of ``manifest_references``, each checked against its checksum."""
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


def _by_time(snapshots: Iterable[GameSnapshot], season: int) -> list[GameSnapshot]:
    return sorted((item for item in snapshots if interval(item)[0] == season),
                  key=lambda item: (snapshot_time(item), item.manifest_path.name))


def merge_windows(snapshots: Iterable[GameSnapshot], season: int) -> list[GameObservation]:
    """Use the newest covered dates while retaining earlier snapshots for audit.

    Every contradiction is an error. That fits a finished season and a study; the running season uses
    ``current_season``, where the problem of one game stays with that game.
    """
    rows = {}
    for item in _by_time(snapshots, season):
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


@dataclass(frozen=True, slots=True)
class Window:
    """One read of the provider's list: the dates it answers for, and when."""

    start: date
    end: date
    observed_at: datetime
    sha256: str


@dataclass(frozen=True, slots=True)
class UnreadableRow:
    """A listed game that fails the checks of ``normalize_observation``."""

    fixture_id: str
    name: str
    day: date  # Its date, or the first date of the window when the row has none.
    reason: str
    teams: frozenset[str] = frozenset()  # Both teams, when the row names two NBA teams.
    foreign: bool = False  # A team outside the NBA plays: no game of the season, whatever becomes of it.

    @property
    def meeting(self) -> tuple[date, frozenset[str]]:
        return self.day, self.teams


@dataclass(slots=True)
class CurrentSeason:
    """The running season as the newest read of each date lists it. A game missing here is judged by the journal."""

    rows: list[GameObservation] = field(default_factory=list)
    unreadable: dict[str, UnreadableRow] = field(default_factory=dict)
    windows: list[Window] = field(default_factory=list)

    def just_read(self, day: date) -> bool:
        """Whether the last read answers for ``day``. Older news about single rows was told when it was read."""
        return bool(self.windows) and self.windows[-1].start <= day

    def newest_window(self, day: date) -> Window | None:
        return max((item for item in self.windows if item.start <= day <= item.end),
                   key=lambda item: item.observed_at, default=None)


def _unreadable(raw: dict, window: Window, error: DataValidationError) -> UnreadableRow:
    def text(value: object) -> str:
        return str((value.get("abbreviation") if isinstance(value, dict) else None) or "?")

    def nba(side: str) -> str:
        try:
            return team_id(text(raw.get(side)))
        except ValueError:
            return ""

    def foreign(side: str) -> bool:
        team = raw.get(side) or {}
        return not nba(side) and bool(team.get("abbreviation")) and type(team.get("id")) is int and (
            team["id"] > len(SOURCE_TEAMS))

    sides = "visitor_team", "home_team"
    try:
        day = date.fromisoformat(raw["date"])
    except (KeyError, TypeError, ValueError):
        day = window.start
    name = f"{text(raw.get('visitor_team'))} @ {text(raw.get('home_team'))} ({day})"
    teams = frozenset(filter(None, map(nba, sides)))
    return UnreadableRow(f"bdl:{raw['id']}" if raw.get("id") else f"no ID, {name}", name, day,
                         str(error).partition(": ")[2], teams if len(teams) == 2 else frozenset(),
                         any(map(foreign, sides)))


def current_season(snapshots: Iterable[GameSnapshot]) -> CurrentSeason:
    """Merge the reads of the running season without letting one game stop the others."""
    season = CurrentSeason()
    rows: dict[str, GameObservation] = {}
    for item in _by_time(snapshots, SUPPORTED_SEASON):
        _, start, end = interval(item)
        window = Window(start, end, snapshot_time(item), item.manifest["sha256"])
        season.windows.append(window)
        incoming, wrong = {}, {}
        for raw in item.games:
            try:
                row = normalize_observation(raw, season=SUPPORTED_SEASON, start=start, end=end,
                                            observed_at=window.observed_at, snapshot_sha256=window.sha256)
            except DataValidationError as error:
                bad = _unreadable(raw, window, error)
                wrong[bad.fixture_id] = bad
            else:
                incoming[row.fixture.game_id] = row
        if sum(not bad.foreign for bad in wrong.values()) > 2 and not incoming:
            # Not one odd game: the provider's format changed.
            raise DataValidationError(f"None of the {len(wrong)} listed games could be read: "
                                      f"{next(iter(wrong.values())).reason}")
        rows = {key: row for key, row in rows.items()
                if not start <= row.fixture.game_date <= end and key not in wrong}
        season.unreadable = {key: bad for key, bad in season.unreadable.items()
                             if not start <= bad.day <= end and key not in incoming}
        rows.update(incoming)
        season.unreadable.update(wrong)
    season.unreadable = {key: bad for key, bad in season.unreadable.items() if bad.meeting not in SCHEDULE_EXCEPTIONS}
    season.rows = one_game_per_matchup(
        _recorded_exception(row) for row in sorted(rows.values(), key=lambda row: (row.fixture.game_date,
                                                                                    row.fixture.game_id)))
    return season


def matchup(row: GameObservation) -> tuple[date, frozenset[str]]:
    return row.fixture.game_date, frozenset({row.fixture.home_team_id, row.fixture.away_team_id})


def without_result(row: GameObservation, state: str, problem: str) -> GameObservation:
    return replace(row, state=state, problem=problem, home_score=None, away_score=None, home_periods=None,
                   away_periods=None)


def _recorded_exception(row: GameObservation) -> GameObservation:
    if matchup(row) in SCHEDULE_EXCEPTIONS and row.state not in INACTIVE_STATES | {FINAL}:
        return without_result(row, "canceled", RECORDED)
    return row


TWICE = "the provider has it twice"


def one_game_per_matchup(rows: Iterable[GameObservation], *, answered: Container[str] = ()) -> list[GameObservation]:
    """Two teams meet once a date. Of several IDs for a meeting the finished one counts, else the oldest ID.

    A game known only from the answer to its own request (``answered``) gives way to one that the list has. Rows
    judged before keep that judgment.
    """
    rows, chosen = list(rows), {}
    order = {FINAL: 0, "in_progress": 1, "unknown": 3}

    def turn(row: GameObservation) -> tuple[int, bool, int]:
        # A final score before the tipoff is no result.
        early = row.state == FINAL and row.tipoff_utc is not None and row.observed_at <= row.tipoff_utc
        return (2 if early else order.get(row.state, 2), row.fixture.game_id in answered,
                int(row.fixture.game_id.removeprefix("bdl:")))

    open_rows = [row for row in rows if row.state not in INACTIVE_STATES and not row.problem.startswith(TWICE)]
    for row in sorted(open_rows, key=turn):
        chosen.setdefault(matchup(row), []).append(row)
    result = []
    for row in rows:
        same = chosen.get(matchup(row), [row])
        if len(same) > 1 and row in open_rows:
            finals = {frozenset({(item.fixture.home_team_id, item.home_score), (item.fixture.away_team_id, item.away_score)})
                      for item in same if item.state == FINAL}
            ids = " and ".join(item.fixture.game_id for item in same)
            if len(finals) > 1:
                row = without_result(row, "unknown", f"{TWICE}, as {ids}, with different final scores")
            elif row is not same[0]:
                row = without_result(row, "canceled", f"{TWICE}, as {ids}; {same[0].fixture.game_id} counts")
        result.append(row)
    return result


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
    season = current_season(snapshots)
    pending = [
        *(row.fixture.game_date for row in season.rows
          if row.fixture.game_date < day and row.state not in INACTIVE_STATES | {FINAL}),
        *(bad.day for bad in season.unreadable.values() if bad.day < day and not bad.foreign),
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
        known = len(current_season(snapshots).rows if year == SUPPORTED_SEASON else merge_windows(snapshots, year))
        missing_days = max(0, ((CALENDARS[year].last_game or day) - covered_through(snapshots, year)).days)
        expected = known + 10 * missing_days
        estimate += max(1, ceil(expected / PAGE_SIZE))
    return estimate


@dataclass(slots=True)
class VerifiedSources:
    snapshots: list[GameSnapshot]
    closed: list[GameObservation]
    season: CurrentSeason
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
        current_season(snapshots), covered,
    )


def adopt_catalogue(output: Path, verified: VerifiedSources, *, reviewed_at: datetime) -> None:
    """Keep the reads of a completed update, and up to when its journal was compared with the one before it."""
    state = {"source_manifests": manifest_references(verified.snapshots), "reviewed_at_utc": reviewed_at.isoformat()}
    _atomic_write(output / STATE_FILE, (json.dumps(state, sort_keys=True) + "\n").encode())


def last_review(output: Path) -> datetime | None:
    """The journal time of the last completed update. An update that failed later has told nobody what it recorded."""
    path = output / STATE_FILE
    value = json.loads(path.read_bytes()).get("reviewed_at_utc") if path.is_file() else None
    return utc_datetime(value) if value else None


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
