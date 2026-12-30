"""Verify local SportsDataverse team box scores against the NBA score history."""

import argparse
import ast
import csv
import hashlib
import importlib
import io
import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .current_data import LEAGUE_ZONE, utc_datetime
from .data import Game, _atomic_write
from .teams import TEAM_IDS

SOURCE_ID = "sportsdataverse-espn-nba-season-bulk"
PUBLISHER = "https://github.com/sportsdataverse/hoopR-nba-data"
PUBLISHER_LICENSE = f"{PUBLISHER}/blob/main/LICENSE.md"
LICENSE_URL = "https://creativecommons.org/licenses/by/4.0/"
UPSTREAM_TERMS = "https://disneytermsofuse.com/polish/"
ATTRIBUTION = "ESPN NBA box scores and schedules, compiled by SportsDataverse hoopR-nba-data (CC BY 4.0)"
REPOSITORY = "sportsdataverse/sportsdataverse-data"
FIRST_SEASON = 2019
MANIFEST_VERSION = 1
MAX_BYTES = 16 * 1024 * 1024
SHA256 = re.compile(r"[a-f0-9]{64}")
RELEASES = {
    "boxes": ("espn_nba_team_boxscores", "team_box_{season}.csv"),
    "schedule": ("espn_nba_schedules", "nba_schedule_{season}.parquet"),
}
RELEASE_HOSTS = {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}
ESPN_TEAMS = dict(enumerate((
    "ATL BOS NOP CHI CLE DAL DEN DET GSW HOU IND LAC LAL MIA MIL MIN BKN NYK ORL PHI PHX POR "
    "SAC SAS OKC UTA WAS TOR MEM CHA"
).split(), 1))
ESPN_ALIASES = {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "UTAH": "UTA", "WSH": "WAS"}
STAGE_TYPES = {"regular": 2, "cup_final": 2, "play_in": 5, "playoffs": 3}
BOX_COUNTS = {
    "field_goals_made": "fgm", "field_goals_attempted": "fga",
    "three_point_field_goals_made": "fg3m", "three_point_field_goals_attempted": "fg3a",
    "free_throws_made": "ftm", "free_throws_attempted": "fta",
    "offensive_rebounds": "oreb", "defensive_rebounds": "dreb", "turnovers": "turnovers",
}
BOX_HEADERS = {
    "game_id", "season", "season_type", "game_date", "game_date_time", "team_id", "team_abbreviation",
    "opponent_team_id", "opponent_team_abbreviation", "team_home_away", "team_score", "opponent_team_score",
    "team_winner", "team_turnovers", "total_turnovers", *BOX_COUNTS,
}
SCHEDULE_HEADERS = {
    "game_id", "season", "game_date", "home_id", "away_id", "status_type_completed", "status_period",
    "format_regulation_periods", "home_score", "away_score",
}
LINESCORE_HEADERS = {"home_linescores", "away_linescores"}


class _DownloadRedirect(HTTPRedirectHandler):
    def __init__(self, hosts: set[str]) -> None:
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != "https" or target.hostname not in self.hosts:
            raise ValueError("An unrecognized host was returned for a release download")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _get(url: str, *, is_json: bool = False) -> bytes:
    headers = {"User-Agent": "NBAWinEstimator/v4", "Accept-Encoding": "identity"}
    if is_json:
        headers["Accept"] = "application/vnd.github+json"
    hosts = {"api.github.com"} if is_json else RELEASE_HOSTS
    opener = build_opener(_DownloadRedirect(hosts))
    with opener.open(Request(url, headers=headers), timeout=30) as response:
        location = urlsplit(response.geturl())
        if response.status != 200 or location.scheme != "https" or location.hostname not in hosts:
            raise ValueError("Unexpected GitHub release response")
        content = response.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        raise ValueError("GitHub release response exceeds its size bound")
    return content


def _snapshot_path(root: Path, checksum: str, asset: str) -> Path:
    if not isinstance(checksum, str) or not SHA256.fullmatch(checksum):
        raise ValueError("Invalid asset checksum")
    return root / "snapshots" / f"{checksum}-{asset}"


def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _manifest_path(root: Path, season: int) -> Path:
    return root / "manifests" / f"{season}.json"


def _asset_name(kind: str, season: int) -> str:
    return RELEASES[kind][1].format(season=season)


def _asset_url(kind: str, season: int) -> str:
    tag, _ = RELEASES[kind]
    return f"https://github.com/{REPOSITORY}/releases/download/{tag}/{_asset_name(kind, season)}"


def _csv_rows(content: bytes) -> list[dict[str, str]]:
    source = csv.DictReader(io.StringIO(content.decode("utf-8-sig"), newline=""))
    fields = source.fieldnames
    if fields is None or BOX_HEADERS - set(fields) or len(fields) != len(set(fields)):
        raise ValueError("Missing or duplicated ESPN box scores CSV headers")
    try:
        rows = list(source)
    except csv.Error:
        raise ValueError("Invalid ESPN box scores CSV record") from None
    if not rows or any(None in row or None in row.values() for row in rows):
        raise ValueError("Malformed ESPN box scores CSV rows")
    return rows


def _bytes(root: Path, asset: dict, kind: str, season: int) -> bytes:
    name = _asset_name(kind, season)
    if (
        not isinstance(asset, dict) or asset.get("asset_name") != name
        or asset.get("url") != _asset_url(kind, season)
    ):
        raise ValueError("Manifest asset name or origin mismatch")
    path = _snapshot_path(root, asset.get("sha256"), name)
    content = path.read_bytes()
    if len(content) != asset.get("bytes") or _sha256(content) != asset["sha256"]:
        raise ValueError(f"Local ESPN snapshot failed verification for {name}")
    for field in ("extracted_at_utc", "asset_updated_at_utc"):
        value = asset.get(field)
        try:
            if not isinstance(value, str):
                raise ValueError
            utc_datetime(value)
        except (ValueError, OverflowError):
            raise ValueError(f"Invalid source timestamp for {name}: {field}") from None
    return content


def _schedules(path: Path, season: int) -> dict[str, dict]:
    try:
        duckdb = importlib.import_module("duckdb")
    except ImportError:
        raise ValueError("Install the v4 data dependencies to read season schedules") from None
    settings = {"autoinstall_known_extensions": "false", "autoload_known_extensions": "false", "threads": "1"}
    try:
        with duckdb.connect(":memory:", config=settings) as connection:
            available = {row[0] for row in connection.execute("DESCRIBE FROM read_parquet(?)", [str(path)]).fetchall()}
            if SCHEDULE_HEADERS - available:
                raise ValueError(f"Missing ESPN schedule columns for {season}")
            columns = sorted(SCHEDULE_HEADERS | (LINESCORE_HEADERS & available))
            query = f"SELECT {', '.join(columns)} FROM read_parquet(?)"
            rows = [dict(zip(columns, values, strict=True)) for values in connection.execute(query, [str(path)]).fetchall()]
    except duckdb.Error:
        raise ValueError(f"Cannot load expected ESPN schedule columns for {season}") from None
    if not rows or any(row["season"] != season for row in rows):
        raise ValueError(f"Missing or unexpected season in ESPN schedule for {season}")
    by_id = {}
    for row in rows:
        game_id = str(row["game_id"])
        if not game_id.isdecimal() or game_id in by_id:
            raise ValueError(f"Invalid or duplicate schedule game ID in season {season}")
        by_id[game_id] = row
    return by_id


def schedule_dates(data_dir: Path, season: int) -> list[date]:
    """The NBA date of every game between two NBA teams in the season schedule of the last download."""
    root = data_dir / "v40"
    asset = _read_manifest(root, season)["assets"]["schedule"]
    _bytes(root, asset, "schedule", season)
    path = _snapshot_path(root, asset["sha256"], _asset_name("schedule", season))
    return [row["game_date"] for row in _schedules(path, season).values()
            if row["home_id"] in ESPN_TEAMS and row["away_id"] in ESPN_TEAMS and isinstance(row["game_date"], date)]


def _read_manifest(root: Path, season: int) -> dict:
    manifest = json.loads(_manifest_path(root, season).read_bytes())
    if not (
        isinstance(manifest, dict)
        and manifest.get("version") == MANIFEST_VERSION
        and manifest.get("season_end_year") == season
        and isinstance(manifest.get("assets"), dict) and set(manifest["assets"]) == set(RELEASES)
    ):
        raise ValueError(f"Invalid ESPN release manifest for {season}")
    return manifest


def _release_metadata(kind: str) -> dict:
    tag, _ = RELEASES[kind]
    url = f"https://api.github.com/repos/{REPOSITORY}/releases/tags/{tag}"
    metadata = json.loads(_get(url, is_json=True))
    if not (
        isinstance(metadata, dict) and metadata.get("tag_name") == tag
        and metadata.get("html_url") == f"https://github.com/{REPOSITORY}/releases/tag/{tag}"
        and isinstance(metadata.get("assets"), list)
    ):
        raise ValueError("GitHub returned unexpected release metadata")
    return metadata


def _pilot_extraction(root: Path, pilot_asset: Path, kind: str, checksum: str) -> str | None:
    """Reuse a verified earlier receipt when the optional pilot metadata is usable."""
    receipt = (pilot_asset.with_suffix(".json") if kind == "boxes"
               else root / "pilot" / "reference" / "espn_schedule_manifest.json")
    try:
        report = json.loads(receipt.read_bytes())
    except (OSError, ValueError):
        return None
    if not isinstance(report, dict):
        return None
    records = [report] if kind == "boxes" else report.get("files")
    field = "extraction_at_utc" if kind == "boxes" else "extracted_at_utc"
    if not isinstance(records, list):
        return None
    for row in records:
        if not isinstance(row, dict) or row.get("sha256") != checksum or not isinstance(row.get(field), str):
            continue
        try:
            return utc_datetime(row[field]).isoformat()
        except (ValueError, OverflowError):
            continue
    return None


def _save_asset(root: Path, metadata: dict, kind: str, season: int) -> dict:
    name = _asset_name(kind, season)
    wanted = [item for item in metadata["assets"] if isinstance(item, dict) and item.get("name") == name]
    if len(wanted) != 1:
        raise ValueError(f"Expected a single release asset named {name}")
    asset = wanted[0]
    url = _asset_url(kind, season)
    digest = asset.get("digest") or ""
    checksum = digest.removeprefix("sha256:") if isinstance(digest, str) else ""
    size = asset.get("size")
    if not (
        isinstance(digest, str) and digest.startswith("sha256:") and SHA256.fullmatch(checksum)
        and type(size) is int and 0 < size <= MAX_BYTES
        and asset.get("browser_download_url") == url and asset.get("state") == "uploaded"
        and type(asset.get("id")) is int and isinstance(asset.get("updated_at"), str)
    ):
        raise ValueError(f"Invalid GitHub release asset metadata for {name}")
    target = _snapshot_path(root, checksum, name)
    receipt_path = target.with_suffix(".json")
    cached_pilot = (
        root / "pilot" / "espn" / "raw" / target.name if kind == "boxes"
        else root / "pilot" / "reference" / "snapshots" / f"espn_nba_schedules_{season}" / f"{checksum}.parquet"
    )
    if target.is_file():
        content = target.read_bytes()
    elif cached_pilot.is_file():
        content = cached_pilot.read_bytes()
    else:
        content = _get(url)
    if len(content) != size or _sha256(content) != checksum:
        raise ValueError(f"Download size or checksum mismatch for {name}")
    if kind == "boxes" and any(row["season"] != str(season) for row in _csv_rows(content)):
        raise ValueError(f"Unexpected season in {name}")
    if kind == "schedule" and not (content.startswith(b"PAR1") and content.endswith(b"PAR1")):
        raise ValueError(f"Invalid ESPN schedule Parquet envelope in {name}")
    if receipt_path.is_file():
        receipt = json.loads(receipt_path.read_bytes())
        _bytes(root, receipt, kind, season)
        return receipt | {
            "source_id": SOURCE_ID, "version": f"{metadata['tag_name']}/{asset['id']}",
            "asset_updated_at_utc": asset["updated_at"],
        }
    if not target.is_file():
        _atomic_write(target, content)
    if kind == "schedule":
        _schedules(target, season)
    extracted = _pilot_extraction(root, cached_pilot, kind, checksum) if cached_pilot.is_file() else None
    receipt = {
        "source_id": SOURCE_ID, "attribution": ATTRIBUTION, "publisher_url": PUBLISHER,
        "publisher_license_url": PUBLISHER_LICENSE, "license_url": LICENSE_URL,
        "upstream_terms_url": UPSTREAM_TERMS, "usage_scope": "Private noncommercial research", "url": url,
        "version": f"{metadata['tag_name']}/{asset['id']}", "asset_name": name,
        "asset_updated_at_utc": asset["updated_at"], "extracted_at_utc": extracted or datetime.now(UTC).isoformat(),
        "sha256": checksum, "bytes": size, "snapshot": target.relative_to(root).as_posix(),
    }
    _atomic_write(receipt_path, json.dumps(receipt, sort_keys=True, indent=2).encode())
    return receipt


def download_releases(data_root: Path, seasons: Iterable[int], *, refresh: bool = False) -> dict[int, dict]:
    """Download missing season files or recheck selected assets against GitHub release metadata.

    Call with just the current season for regular refreshes. Earlier snapshots are immutable.
    No BALLDONTLIE request is made and no API credential is read.
    """
    root = data_root / "v40"
    years = sorted(set(seasons))
    if any(type(season) is not int or not FIRST_SEASON <= season <= 2100 for season in years):
        raise ValueError("Unsupported ESPN season")
    manifests = {}
    pending = []
    for season in years:
        if refresh or not _manifest_path(root, season).is_file():
            pending.append(season)
        else:
            manifest = _read_manifest(root, season)
            for kind, asset in manifest["assets"].items():
                _bytes(root, asset, kind, season)
            manifests[season] = manifest
    if pending:
        metadata = {kind: _release_metadata(kind) for kind in RELEASES}
        for season in pending:
            assets = {kind: _save_asset(root, release, kind, season) for kind, release in metadata.items()}
            manifest = {
                "version": MANIFEST_VERSION, "season_end_year": season, "assets": assets,
                "checked_at_utc": datetime.now(UTC).isoformat(),
            }
            _atomic_write(_manifest_path(root, season), json.dumps(manifest, indent=2, sort_keys=True).encode())
            manifests[season] = manifest
    return manifests


@dataclass(frozen=True, slots=True)
class BoxScore:
    team_id: str
    points: int
    fgm: int
    fga: int
    fg3m: int
    fg3a: int
    ftm: int
    fta: int
    oreb: int
    dreb: int
    turnovers: int
    team_turnovers: int | None
    total_turnovers: int | None

    @property
    def turnover_status(self) -> str:
        if self.team_turnovers is None or self.total_turnovers is None:
            return "missing_turnover_component"
        if self.team_turnovers < 0:
            return "negative_team_turnovers"
        if self.turnovers + self.team_turnovers != self.total_turnovers:
            return "turnover_components_disagree"
        if self.fga + 0.44 * self.fta - self.oreb + self.total_turnovers <= 0:
            return "nonpositive_possessions"
        return "complete"

    @property
    def estimated_possessions(self) -> float | None:
        if self.turnover_status != "complete":
            return None
        return self.fga + 0.44 * self.fta - self.oreb + self.total_turnovers


@dataclass(frozen=True, slots=True)
class TeamGamePair:
    game_id: str
    game_date: date
    home: BoxScore
    away: BoxScore
    duration_minutes: int | None
    clock_status: str
    espn_game_id: str
    espn_tipoff_utc: datetime
    boxes_sha256: str
    schedule_sha256: str

    @property
    def possessions(self) -> float | None:
        home = self.home.estimated_possessions
        away = self.away.estimated_possessions
        if self.duration_minutes is None or home is None or away is None:
            return None
        return (home + away) / 2

    @property
    def pace_48(self) -> float | None:
        if (possessions := self.possessions) is None:
            return None
        return 48 * possessions / self.duration_minutes

    @property
    def home_efficiency(self) -> float | None:
        if (possessions := self.possessions) is None:
            return None
        return self.home.points / possessions

    @property
    def away_efficiency(self) -> float | None:
        if (possessions := self.possessions) is None:
            return None
        return self.away.points / possessions

    def matches(self, game: Game) -> bool:
        return (
            self.game_id == game.game_id
            and self.game_date == game.game_date
            and (self.home.team_id, self.away.team_id) == (game.home_team_id, game.away_team_id)
            and (self.home.points, self.away.points) == (game.home_score, game.away_score)
        )


@dataclass(frozen=True, slots=True)
class AdvancedData:
    games: dict[str, TeamGamePair]
    summary: dict
    latest_game_date: date | None


def _int(value: str, *, signed: bool = False) -> int:
    pattern = r"-?[0-9]+" if signed else r"[0-9]+"
    if not re.fullmatch(pattern, value):
        raise ValueError("non_integer_box_score_value")
    return int(value)


def _team(row: dict, prefix: str = "") -> str:
    number = row[f"{prefix}team_id"]
    abbreviation = row[f"{prefix}team_abbreviation"]
    team = ESPN_ALIASES.get(abbreviation, abbreviation)
    if ESPN_TEAMS.get(_int(number)) != team:
        raise ValueError("espn_team_id_abbreviation_disagreement")
    return team


def _ordered_pair(rows: list[dict], season: int) -> tuple[dict, dict, date, datetime, str, str]:
    if len(rows) != 2 or {row["team_home_away"] for row in rows} != {"home", "away"}:
        raise ValueError("duplicate_team_rows_or_invalid_roles")
    home, away = sorted(rows, key=lambda row: row["team_home_away"] != "home")
    if any(row["season"] != str(season) for row in rows):
        raise ValueError("espn_season_disagreement")
    if any(home[field] != away[field] for field in ("season_type", "game_date", "game_date_time")):
        raise ValueError("espn_game_metadata_disagreement")
    home_id, away_id = _team(home), _team(away)
    if home_id == away_id or _team(home, "opponent_") != away_id or _team(away, "opponent_") != home_id:
        raise ValueError("espn_opponent_identity_disagreement")
    try:
        day = date.fromisoformat(home["game_date"])
        tipoff = datetime.fromisoformat(home["game_date_time"])
    except ValueError:
        raise ValueError("invalid_espn_date") from None
    if tipoff.utcoffset() is None or tipoff.astimezone(LEAGUE_ZONE).date() != day:
        raise ValueError("espn_nba_eastern_date_disagreement")
    return home, away, day, tipoff.astimezone(UTC), home_id, away_id


def _box(row: dict, team: str, points: int, opponent_points: int) -> BoxScore:
    if (_int(row["team_score"]), _int(row["opponent_team_score"])) != (points, opponent_points):
        raise ValueError("espn_final_score_disagreement")
    if row["team_winner"].lower() != str(points > opponent_points).lower():
        raise ValueError("espn_winner_disagreement")
    counts = {target: _int(row[source]) for source, target in BOX_COUNTS.items()}
    score = BoxScore(
        team_id=team, points=points, **counts,
        team_turnovers=_int(row["team_turnovers"], signed=True) if row["team_turnovers"] else None,
        total_turnovers=_int(row["total_turnovers"]) if row["total_turnovers"] else None,
    )
    if not (
        score.fga > 0 and score.fg3m <= score.fg3a <= score.fga
        and score.fg3m <= score.fgm <= score.fga
        and score.fgm - score.fg3m <= score.fga - score.fg3a
        and score.ftm <= score.fta
        and 2 * score.fgm + score.fg3m + score.ftm == points
    ):
        raise ValueError("invalid_shooting_or_box_points_identity")
    return score


def _verify_linescores(value, period: int, points: int) -> bool:
    if not isinstance(value, str) or len(value) > 4000:
        return False
    try:
        entries = ast.literal_eval(re.sub(r"\}\s+\{", "}, {", value))
        if not isinstance(entries, list) or len(entries) != period or any(type(entry) is not dict for entry in entries):
            return False
        periods = [entry.get("period") for entry in entries]
        ordered = (
            all("period" not in entry for entry in entries)
            or (all(type(number) in (float, int) for number in periods) and periods == list(range(1, period + 1)))
        )
        return (
            ordered
            and all(type(entry["value"]) in (int, float) and entry["value"] >= 0
                    and int(entry["value"]) == entry["value"] for entry in entries)
            and sum(entry["value"] for entry in entries) == points
        )
    except (SyntaxError, ValueError, TypeError, KeyError, OverflowError):
        return False


def _duration(schedule: dict | None, game: Game) -> tuple[int | None, str]:
    if schedule is None:
        return None, "no_espn_schedule_row"
    if not (
        schedule["status_type_completed"] is True
        and schedule["game_date"] == game.game_date
        and ESPN_TEAMS.get(schedule["home_id"]) == game.home_team_id
        and ESPN_TEAMS.get(schedule["away_id"]) == game.away_team_id
        and (schedule["home_score"], schedule["away_score"]) == (game.home_score, game.away_score)
        and schedule["format_regulation_periods"] == 4
    ):
        return None, "schedule_identity_or_status_mismatch"
    period = schedule["status_period"]
    if type(period) not in (int, float) or not 4 <= period <= 12 or int(period) != period:
        return None, "invalid_espn_final_period"
    final_period = int(period)
    minutes = 48 + 5 * (final_period - 4)
    if all(key not in schedule for key in LINESCORE_HEADERS):
        # The 2018/19 publisher snapshot exposes the final period but no per-quarter scores.
        return minutes, "espn_final_period_only"
    if not all(_verify_linescores(schedule.get(f"{side}_linescores"), final_period, score)
               for side, score in (("home", game.home_score), ("away", game.away_score))):
        return None, "linescore_could_not_confirm_period"
    return minutes, "espn_period_and_linescores"


def _date_team_key(game: Game) -> tuple[date, str, str]:
    return game.game_date, game.home_team_id, game.away_team_id


def _season_matches(
    season: int, games: list[Game], rows: list[dict], schedules: dict[str, dict], assets: dict,
) -> tuple[dict[str, TeamGamePair], dict]:
    by_identity = {_date_team_key(game): game for game in games}
    if len(by_identity) != len(games):
        raise ValueError(f"Ambiguous NBA score fixture identities in season {season}")
    by_espn_id = defaultdict(list)
    latest_reference_date = max(game.game_date for game in games)
    for row in rows:
        if not row["game_id"].isdecimal():
            raise ValueError("Invalid ESPN box score game ID")
        by_espn_id[row["game_id"]].append(row)
    matched = {}
    rejected = []
    duplicate_fixtures = set()
    seen = set()
    for espn_id, group in by_espn_id.items():
        try:
            home, away, day, tipoff, home_id, away_id = _ordered_pair(group, season)
            if day > latest_reference_date:
                continue
            game = by_identity.get((day, home_id, away_id))
            if game is None:
                reason = "home_away_disagreement" if (day, away_id, home_id) in by_identity else "no_score_fixture"
                raise ValueError(reason)
            if game.game_id in seen:
                duplicate_fixtures.add(game.game_id)
                raise ValueError("multiple_espn_ids_for_score_fixture")
            seen.add(game.game_id)
            if _int(home["season_type"]) != STAGE_TYPES.get(game.stage):
                raise ValueError("espn_stage_disagreement")
            home_box = _box(home, home_id, game.home_score, game.away_score)
            away_box = _box(away, away_id, game.away_score, game.home_score)
        except ValueError as error:
            rejected.append({"espn_game_id": espn_id, "reason": str(error)})
            continue
        minutes, clock = _duration(schedules.get(espn_id), game)
        matched[game.game_id] = TeamGamePair(
            game.game_id, day, home_box, away_box, minutes, clock, espn_id, tipoff,
            assets["boxes"]["sha256"], assets["schedule"]["sha256"],
        )
    for game_id in duplicate_fixtures:
        matched.pop(game_id, None)
    eligible = {game_id: pair for game_id, pair in matched.items() if pair.possessions is not None}
    regular_ids = {game.game_id for game in games if game.stage == "regular"}
    summary = {
        "score_games": len(games), "matched_games": len(matched), "ready_games": len(eligible),
        "score_regular_games": len(regular_ids), "ready_regular_games": len(regular_ids & eligible.keys()),
        "latest_matched_game_date": _iso(_latest(matched.values())),
        "latest_ready_game_date": _iso(_latest(eligible.values())),
        "verified_overtime_games": sum(pair.duration_minutes > 48 for pair in eligible.values()),
        "clock_evidence": dict(Counter(pair.clock_status for pair in matched.values())),
        "turnover_evidence": dict(Counter(box.turnover_status for pair in matched.values() for box in (pair.home, pair.away))),
        "issues": dict(Counter(row["reason"] for row in rejected)), "rejected_source_games": rejected,
        "missing_game_ids": sorted(game.game_id for game in games if game.game_id not in matched),
        "without_possessions_game_ids": sorted(matched.keys() - eligible.keys()),
    }
    return matched, summary


def _iso(day: date | None) -> str | None:
    return day.isoformat() if day is not None else None


def _latest(pairs: Iterable[TeamGamePair]) -> date | None:
    return max((pair.game_date for pair in pairs), default=None)


def load_advanced(data_root: Path, games: Iterable[Game], *, recorded: Mapping[str, dict] | None = None) -> AdvancedData:
    """Use only box scores matched to supplied completed games, including preserved home/away roles.

    ``recorded`` holds season manifests stored with an earlier run, keyed by season. It replaces the current manifests,
    so the result uses the same immutable, checksummed snapshots as that run.
    """
    root = data_root / "v40"
    by_season = defaultdict(list)
    seen = set()
    for game in games:
        if game.game_id in seen or {game.home_team_id, game.away_team_id} - TEAM_IDS:
            raise ValueError("Duplicate game ID or unknown franchise in verified history")
        seen.add(game.game_id)
        by_season[game.season_end_year].append(game)
    matched = {}
    reports = {}
    snapshots = {}
    for year, season_games in sorted(by_season.items()):
        if not _manifest_path(root, year).is_file() if recorded is None else str(year) not in recorded:
            reports[str(year)] = {
                "score_games": len(season_games), "matched_games": 0, "ready_games": 0,
                "score_regular_games": sum(game.stage == "regular" for game in season_games),
                "ready_regular_games": 0, "verified_overtime_games": 0, "clock_evidence": {}, "turnover_evidence": {},
                "latest_matched_game_date": None, "latest_ready_game_date": None,
                "missing_game_ids": sorted(game.game_id for game in season_games),
                "issues": {"no_espn_season_snapshot": len(season_games)},
                "rejected_source_games": [], "without_possessions_game_ids": [],
            }
            continue
        try:
            manifest = _read_manifest(root, year) if recorded is None else recorded[str(year)]
            assets = manifest["assets"]
            boxes = _csv_rows(_bytes(root, assets["boxes"], "boxes", year))
            _bytes(root, assets["schedule"], "schedule", year)
            path = _snapshot_path(root, assets["schedule"]["sha256"], _asset_name("schedule", year))
        except (KeyError, TypeError, OSError):
            raise ValueError(f"Incomplete local ESPN data or receipt for {year}") from None
        result, summary = _season_matches(year, season_games, boxes, _schedules(path, year), assets)
        matched.update(result)
        reports[str(year)] = summary
        snapshots[str(year)] = manifest
    latest = _latest(pair for pair in matched.values() if pair.possessions is not None)
    return AdvancedData(matched, {
        "source_id": SOURCE_ID, "source_attribution": ATTRIBUTION, "license_url": LICENSE_URL,
        "publisher_url": PUBLISHER, "upstream_terms_url": UPSTREAM_TERMS, "snapshots": snapshots,
        "seasons": reports, "latest_game_date": _iso(latest),
        "latest_game_date_with_boxes": _iso(_latest(matched.values())),
    }, latest)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--download", action="store_true", help="Download missing season files")
    parser.add_argument("--refresh-season", type=int, help="Recheck one active season release")
    args = parser.parse_args()
    if args.refresh_season is not None:
        download_releases(args.data_dir, [args.refresh_season], refresh=True)
    from .daily_forecast import history_for_learning
    history, _, _ = history_for_learning(args.data_dir)
    if args.download:
        download_releases(args.data_dir, {game.season_end_year for game in history})
    data = load_advanced(args.data_dir, history)
    target = args.data_dir / "v40" / "coverage.json"
    _atomic_write(target, json.dumps(data.summary, indent=2, sort_keys=True).encode())
    for year, season in data.summary["seasons"].items():
        print(f"{year}: {season['ready_games']} of {season['score_games']} games with verified possession inputs")
    print(f"Saved snapshot provenance and fixture coverage to {target}")


if __name__ == "__main__":
    main()
