"""Import the pinned IRW score archive, with an opt-in download and local cache."""

import argparse
import csv
import hashlib
import io
import json
import re
import time
from collections import Counter
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

from .teams import TEAM_IDS, team_id

SOURCE_URL = (
    "https://redivis.com/api/v1/tables/"
    "datapages.irw_competitions%3Av7_2.fivethirtyeight_nba_1946_2023/rows?format=csv"
)
SOURCE_REFERENCE = "https://itemresponsewarehouse.org/tables/fivethirtyeight_nba_1946_2023/"
LICENSE_URL = "https://creativecommons.org/licenses/by/4.0/"
SOURCE_VERSION = "irw_competitions v7.2"
DEFAULT_SEASONS = (2019, 2020, 2021, 2022, 2023)
DEFAULT_CACHE_DIR = Path("data/cache/irw-nba-elo-v7.2")
MAX_SNAPSHOT_BYTES = 16 * 1024 * 1024
IRW_COLUMNS = (
    "agent_a", "agent_b", "date", "homefield", "playoff",
    "score_a", "score_b", "season", "winner",
)
EPOCH = date(1970, 1, 1)
SECONDS_PER_DAY = 86400
# Opening and closing dates and actual game counts for NBA regular seasons.
# For 2019/20 see https://www.nba.com/nba-returns-2020-faq and
# https://api-hub.nba.com/news/the-five-everything-to-know-for-week-16.
REGULAR_SEASONS = {
    2019: (date(2018, 10, 16), date(2019, 4, 10), 1230),
    2020: (date(2019, 10, 22), date(2020, 8, 14), 1059),
    2021: (date(2020, 12, 22), date(2021, 5, 16), 1080),
    2022: (date(2021, 10, 19), date(2022, 4, 10), 1230),
    2023: (date(2022, 10, 18), date(2023, 4, 9), 1230),
}
REGULAR_TOKENS = {"", "0", "false", "regular"}
PLAYOFF_TOKENS = {"1", "true", "playoff", "playoffs", "q", "s", "c", "f"}
PLAY_IN_TOKENS = {"p", "pi", "playin", "play-in", "play_in"}
PLAY_IN_WINDOWS = {
    2020: (date(2020, 8, 15), date(2020, 8, 16)),
    2021: (date(2021, 5, 18), date(2021, 5, 21)),
    2022: (date(2022, 4, 12), date(2022, 4, 15)),
    2023: (date(2023, 4, 11), date(2023, 4, 14)),
}


class DataValidationError(ValueError):
    """The input does not match the pinned archive contract."""


@dataclass(frozen=True, slots=True)
class Game:
    game_id: str
    season_end_year: int
    game_date: date
    home_team_id: str
    away_team_id: str
    home_score: int
    away_score: int
    neutral_site: bool = False
    stage: str = "regular"
    source_playoff: str = ""

    @property
    def home_win(self) -> int:
        return int(self.home_score > self.away_score)

    @property
    def point_margin(self) -> int:
        return self.home_score - self.away_score


def _parse_game_date(value: str) -> date:
    if re.fullmatch(r"-?[0-9]+", value):
        days, remainder = divmod(int(value), SECONDS_PER_DAY)
        if remainder:
            raise ValueError(f"IRW date is not a whole epoch day: {value!r}")
        return EPOCH + timedelta(days=days)
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return date.fromisoformat(value)
    raise ValueError(f"Invalid IRW date {value!r}")


def _classify_stage(value: str, game_date: date, season: int) -> str:
    token = value.casefold()
    start, end, _ = REGULAR_SEASONS[season]
    if start <= game_date <= end:
        return "regular" if token in REGULAR_TOKENS else "unknown"
    if season in PLAY_IN_WINDOWS:
        start, end = PLAY_IN_WINDOWS[season]
        if start <= game_date <= end:
            return "play_in" if token in PLAY_IN_TOKENS else "unknown"
    if token in PLAYOFF_TOKENS:
        return "playoffs"
    return "unknown"


def _parse_game(row: dict[str, str], season: int) -> Game:
    game_date = _parse_game_date(row["date"])
    if game_date.year not in (season - 1, season):
        raise ValueError(f"Game date {game_date} falls outside season {season}")
    home = team_id(row["agent_a"])
    away = team_id(row["agent_b"])
    if home == away:
        raise ValueError(f"Team {home} appears on both sides")
    if row["homefield"] not in ("", "agent_a"):
        raise ValueError(f"Unexpected homefield {row['homefield']!r}")
    if not all(re.fullmatch(r"[0-9]+", row[field]) for field in ("score_a", "score_b")):
        raise ValueError("A completed game requires two positive integer scores")
    home_score = int(row["score_a"])
    away_score = int(row["score_b"])
    if min(home_score, away_score) < 1 or home_score == away_score:
        raise ValueError("A completed game requires positive, unequal scores")
    expected_winner = "agent_a" if home_score > away_score else "agent_b"
    if row["winner"] != expected_winner:
        raise ValueError(f"Winner {row['winner']!r} disagrees with final score")
    return Game(
        game_id=f"538:{season}:{game_date}:{home}:{away}",
        season_end_year=season,
        game_date=game_date,
        home_team_id=home,
        away_team_id=away,
        home_score=home_score,
        away_score=away_score,
        neutral_site=row["homefield"] == "",
        stage=_classify_stage(row["playoff"], game_date, season),
        source_playoff=row["playoff"],
    )


def _validate_coverage(games: list[Game], seasons: tuple[int, ...]) -> None:
    for season in seasons:
        regular = [
            game for game in games if game.season_end_year == season and game.stage == "regular"
        ]
        first_day, last_day, expected_count = REGULAR_SEASONS[season]
        teams = Counter(team for game in regular for team in (game.home_team_id, game.away_team_id))
        days = {game.game_date for game in regular}
        if (
            len(regular) != expected_count
            or set(teams) != TEAM_IDS
            or first_day not in days
            or last_day not in days
        ):
            raise DataValidationError(
                f"Season {season} has {len(regular)} classified regular-season games "
                f"across {len(teams)} teams. Expected {expected_count} games across 30 teams "
                f"including {first_day} and {last_day}."
            )
        if season != 2020 and any(count != expected_count // 15 for count in teams.values()):
            raise DataValidationError(f"Season {season} has unexpected per-team game counts")


def _parse_csv(
    content: bytes, seasons: Iterable[int], *, require_complete: bool = True
) -> list[Game]:
    selected_seasons = tuple(sorted(set(seasons)))
    if not selected_seasons or not set(selected_seasons) <= set(REGULAR_SEASONS):
        raise DataValidationError("Select at least one season end year from 2019 through 2023")
    try:
        stream = io.StringIO(content.decode("utf-8-sig"), newline="")
    except UnicodeError as error:
        raise DataValidationError("IRW CSV must use UTF-8") from error
    reader = csv.DictReader(stream, strict=True)
    games: list[Game] = []
    matchups: set[tuple[int, date, frozenset[str]]] = set()
    try:
        if reader.fieldnames is None or sorted(reader.fieldnames) != sorted(IRW_COLUMNS):
            raise DataValidationError("Unexpected IRW CSV header")
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError("CSV row length does not match the header")
            if not re.fullmatch(r"[0-9]{4}", row["season"]):
                raise ValueError(f"Invalid season {row['season']!r}")
            season = int(row["season"])
            if season not in selected_seasons:
                continue
            game = _parse_game(row, season)
            matchup = (season, game.game_date, frozenset((game.home_team_id, game.away_team_id)))
            if matchup in matchups:
                raise ValueError(f"Repeated matchup {game.game_id}")
            matchups.add(matchup)
            games.append(game)
    except (ValueError, OverflowError, csv.Error) as error:
        raise DataValidationError(f"IRW CSV line {reader.line_num}: {error}") from error
    missing_seasons = set(selected_seasons) - {game.season_end_year for game in games}
    if missing_seasons:
        raise DataValidationError(f"Missing selected seasons: {sorted(missing_seasons)}")
    if require_complete:
        _validate_coverage(games, selected_seasons)
    return sorted(games, key=lambda game: (game.game_date, game.game_id))


def _read_bytes(path: Path) -> bytes:
    with path.open("rb") as stream:
        return _bounded_read(stream)


def _bounded_read(stream) -> bytes:
    content = stream.read(MAX_SNAPSHOT_BYTES + 1)
    if len(content) > MAX_SNAPSHOT_BYTES:
        raise DataValidationError(f"Snapshot exceeds {MAX_SNAPSHOT_BYTES} bytes")
    return content


def read_games(
    path: str | Path, seasons: Iterable[int] = DEFAULT_SEASONS, *, require_complete: bool = True
) -> list[Game]:
    """Read the local IRW CSV and validate the selected regular-season coverage."""
    return _parse_csv(_read_bytes(Path(path)), seasons, require_complete=require_complete)


LOCK_WAIT_SECONDS = 2.0  # A program that only reads a file, such as the app, lets it go at once.
_HELD: ContextVar[dict[Path, bytes] | None] = ContextVar("exports held by another program", default=None)


class LockedFileError(PermissionError):
    """A file that has to be replaced is held by another program."""

    def __str__(self) -> str:
        return (f"{self.filename} could not be written: another program has it open. Close it there and run the "
                "operation again")


def _atomic_write(path: Path, content: bytes, *, wait: float | None = None) -> None:
    """Write a file whole, through a temporary file. Windows refuses to replace a file that another program has open,
    so try again for ``wait`` seconds before saying which file it is."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete_on_close=False) as temp:
        temp.write(content)
        temp.close()
        deadline = time.monotonic() + (LOCK_WAIT_SECONDS if wait is None else wait)
        while True:
            try:
                Path(temp.name).replace(path)
                return
            except PermissionError as error:
                if time.monotonic() >= deadline:
                    raise LockedFileError(error.errno, error.strerror, str(path)) from error
                time.sleep(0.05)


@contextmanager
def held_exports() -> Iterator[dict[Path, bytes]]:
    """Let an operation go on when another program has an export open: its content waits for ``write_held``."""
    held: dict[Path, bytes] = {}
    token = _HELD.set(held)
    try:
        yield held
    finally:
        _HELD.reset(token)


def write_export(path: Path, content: bytes) -> None:
    """Write a view of the journal, which the journal can always make again. Sources, models and the journal itself
    never go through here: without them an operation stops."""
    held = _HELD.get()
    try:
        # One wait is enough for an operation: a second locked file is tried again at its end.
        _atomic_write(path, content, wait=0 if held else None)
    except LockedFileError:
        if held is None:
            raise
        held[path] = content
    else:
        if held:
            held.pop(path, None)


def write_held(held: dict[Path, bytes]) -> list[Path]:
    """Try the waiting exports once more and return those that are still held."""
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    for path, content in list(held.items()):
        try:
            _atomic_write(path, content, wait=max(0.0, deadline - time.monotonic()))
        except LockedFileError:
            continue
        del held[path]
    return sorted(held)


def _provenance(content: bytes, *, mode: str) -> dict:
    return {
        "source": "FiveThirtyEight NBA Elo game file via Item Response Warehouse",
        "source_url": SOURCE_URL,
        "source_reference": SOURCE_REFERENCE,
        "source_version": SOURCE_VERSION,
        "source_doi": "10.57761/he7v-mt65",
        "archive_capture_date": "2025-03-06",
        "license": "CC BY 4.0",
        "license_url": LICENSE_URL,
        "sha256": hashlib.sha256(content).hexdigest(),
        "bytes": len(content),
        "snapshot_recorded_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "acquisition": mode,
        "date_convention": "Archive calendar date. No tipoff or final observation timestamp.",
        "transformations": "Season selection, team-code aliases, stage flags and derived game IDs",
    }


def _fetch_or_reuse(cache_dir: Path, *, refresh: bool) -> tuple[list[Game], dict]:
    manifest_path = cache_dir / "manifest.json"
    if manifest_path.exists() and not refresh:
        metadata = json.loads(manifest_path.read_text(encoding="utf-8"))
        digest = metadata.get("sha256") if isinstance(metadata, dict) else None
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise DataValidationError("Cache manifest has an invalid SHA-256")
        if metadata.get("source_url") != SOURCE_URL or metadata.get("source_version") != SOURCE_VERSION:
            raise DataValidationError("Cache manifest is for a different source or version")
        content = _read_bytes(cache_dir / "snapshots" / f"{digest}.csv")
        if hashlib.sha256(content).hexdigest() != digest or len(content) != metadata.get("bytes"):
            raise DataValidationError("Cached snapshot failed checksum or size verification")
        return _parse_csv(content, DEFAULT_SEASONS), metadata

    # The published URL can answer a Range request with 200. Retry whole snapshots.
    with urlopen(SOURCE_URL, timeout=30) as response:
        if response.status != 200 or response.headers.get_content_type() != "text/csv":
            raise DataValidationError("The pinned source did not return HTTP 200 text/csv")
        content = _bounded_read(response)
    metadata = _provenance(content, mode="download")
    snapshot = cache_dir / "snapshots" / f"{metadata['sha256']}.csv"
    if not snapshot.exists() or _read_bytes(snapshot) != content:
        _atomic_write(snapshot, content)
    try:
        games = _parse_csv(content, DEFAULT_SEASONS)
    except DataValidationError as error:
        raise DataValidationError(f"{error} Downloaded CSV retained at {snapshot}.") from error
    _atomic_write(manifest_path, _json_bytes(metadata))
    return games, metadata


def _json_bytes(value: dict) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _write_games(path: Path, games: list[Game]) -> None:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=[*asdict(games[0]), "home_win", "point_margin"])
    writer.writeheader()
    for game in games:
        writer.writerow({**asdict(game), "home_win": game.home_win, "point_margin": game.point_margin})
    _atomic_write(path, output.getvalue().encode("utf-8"))


def _summary(games: list[Game]) -> dict:
    return {
        "games": len(games),
        "seasons": {
            season: dict(Counter(game.stage for game in games if game.season_end_year == season))
            for season in DEFAULT_SEASONS
        },
        "neutral_games": sum(game.neutral_site for game in games),
        "unknown_stage_tokens": dict(
            Counter(game.source_playoff for game in games if game.stage == "unknown")
        ),
    }


def _check_destination(path: Path | None, protected: Iterable[Path]) -> None:
    if path and any(path.resolve() == item.resolve() for item in protected):
        raise DataValidationError(f"Output would overwrite an input or manifest: {path}")


def main(argv: list[str] | None = None) -> None:
    """Import the five seasons and print an auditable JSON summary."""
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--input", type=Path, help="Local copy of the pinned IRW CSV")
    source.add_argument("--fetch", action="store_true", help="Reuse cache or download the pinned CSV")
    parser.add_argument("--refresh", action="store_true", help="Fetch a fresh snapshot in fetch mode")
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    parser.add_argument("--sha256", help="Expected checksum for an explicit local input")
    parser.add_argument("--output", type=Path, help="Write normalized game CSV")
    parser.add_argument("--manifest", type=Path, help="Save the JSON provenance and import summary")
    arguments = parser.parse_args(argv)
    if arguments.refresh and not arguments.fetch:
        parser.error("--refresh requires --fetch")
    if arguments.sha256 and not arguments.input:
        parser.error("--sha256 requires --input")
    try:
        if arguments.manifest:
            _check_destination(arguments.output, (arguments.manifest,))
        if arguments.input:
            protected = (arguments.input,)
            _check_destination(arguments.output, protected)
            _check_destination(arguments.manifest, protected)
            content = _read_bytes(arguments.input)
            provenance = _provenance(content, mode="local_file")
            if arguments.sha256 and arguments.sha256.lower() != provenance["sha256"]:
                raise DataValidationError("Local input checksum does not match --sha256")
            games = _parse_csv(content, DEFAULT_SEASONS)
        else:
            cache_dir = arguments.cache_dir.resolve()
            for destination in (arguments.output, arguments.manifest):
                if destination and destination.resolve().is_relative_to(cache_dir):
                    raise DataValidationError("Place exports outside the cache directory")
            games, provenance = _fetch_or_reuse(cache_dir, refresh=arguments.refresh)
        report = {"provenance": provenance, "summary": _summary(games)}
        if arguments.output:
            _write_games(arguments.output, games)
        if arguments.manifest:
            _atomic_write(arguments.manifest, _json_bytes(report))
    except (OSError, ValueError) as error:
        parser.exit(1, f"Import failed: {error}\n")
    print(_json_bytes(report).decode("utf-8"), end="")


if __name__ == "__main__":
    main()
