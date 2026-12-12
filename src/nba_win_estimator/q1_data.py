"""First-quarter labels from ESPN linescores and verified ESPN player box scores."""

import ast
import importlib
import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from .current_data import utc_datetime
from .data import Game, _atomic_write
from .v40_data import (
    ESPN_ALIASES,
    ESPN_TEAMS,
    LICENSE_URL,
    MAX_BYTES,
    PUBLISHER,
    PUBLISHER_LICENSE,
    REPOSITORY,
    SHA256,
    STAGE_TYPES,
    UPSTREAM_TERMS,
    AdvancedData,
    _asset_name,
    _bytes,
    _get,
    _manifest_path,
    _read_manifest,
    _schedules,
    _sha256,
    _snapshot_path,
    _verify_linescores,
)

Q1_DIRECTORY = "q1"
PLAYER_SOURCE_ID = "sportsdataverse-espn-nba-player-boxscores"
PLAYER_ATTRIBUTION = "ESPN NBA player box scores, compiled by SportsDataverse hoopR-nba-data (CC BY 4.0)"
PLAYER_TAG = "espn_nba_player_boxscores"
PLAYER_ASSET = "player_box_{season}.parquet"
PLAYER_MANIFEST_VERSION = 1
FIRST_PLAYER_SEASON = 2019
FIRST_LABEL_SEASON = 2020
STARTERS = 5
PLAYER_COLUMNS = (
    "game_id", "season", "season_type", "game_date", "athlete_id", "athlete_display_name", "team_id",
    "team_abbreviation", "home_away", "minutes", "points", "starter", "did_not_play", "team_score",
)


@dataclass(frozen=True, slots=True)
class Q1Label:
    """Verified per-period scores of one canonical fixture. Only the first entry is a Q1 target."""

    game_id: str
    home_q1: int
    away_q1: int
    home_periods: tuple[int, ...]
    away_periods: tuple[int, ...]
    espn_game_id: str
    join: str
    schedule_sha256: str

    @property
    def total_q1(self) -> int:
        return self.home_q1 + self.away_q1


@dataclass(frozen=True, slots=True)
class PlayerLine:
    athlete_id: str
    name: str
    minutes: float | None
    starter: bool
    points: int | None

    @property
    def played(self) -> bool:
        return self.minutes is not None and self.minutes > 0


@dataclass(frozen=True, slots=True)
class TeamPlayers:
    """The validated player box of one team in one canonical fixture."""

    game_id: str
    game_date: date
    season_end_year: int
    team_id: str
    side: str
    lines: tuple[PlayerLine, ...]

    def minutes(self) -> dict[str, float]:
        return {line.athlete_id: line.minutes for line in self.lines if line.played}

    def names(self) -> dict[str, str]:
        return {line.athlete_id: line.name for line in self.lines}


# --- Player box snapshots -------------------------------------------------------------------------------------


def _player_root(data_root: Path) -> Path:
    return data_root / Q1_DIRECTORY


def _player_asset(season: int) -> str:
    return PLAYER_ASSET.format(season=season)


def _player_url(season: int) -> str:
    return f"https://github.com/{REPOSITORY}/releases/download/{PLAYER_TAG}/{_player_asset(season)}"


def _player_manifest_path(root: Path, season: int) -> Path:
    return root / "manifests" / f"player_box_{season}.json"


def _player_release() -> dict:
    url = f"https://api.github.com/repos/{REPOSITORY}/releases/tags/{PLAYER_TAG}"
    metadata = json.loads(_get(url, is_json=True))
    if not (
        isinstance(metadata, dict) and metadata.get("tag_name") == PLAYER_TAG
        and metadata.get("html_url") == f"https://github.com/{REPOSITORY}/releases/tag/{PLAYER_TAG}"
        and isinstance(metadata.get("assets"), list)
    ):
        raise ValueError("GitHub returned unexpected player box release metadata")
    return metadata


def _player_bytes(root: Path, asset: dict, season: int) -> bytes:
    name = _player_asset(season)
    if not isinstance(asset, dict) or asset.get("asset_name") != name or asset.get("url") != _player_url(season):
        raise ValueError("Player box manifest asset name or origin mismatch")
    path = _snapshot_path(root, asset.get("sha256"), name)
    content = path.read_bytes()
    if len(content) != asset.get("bytes") or _sha256(content) != asset["sha256"]:
        raise ValueError(f"Local player box snapshot failed verification for {name}")
    for field in ("extracted_at_utc", "asset_updated_at_utc"):
        value = asset.get(field)
        try:
            if not isinstance(value, str):
                raise ValueError
            utc_datetime(value)
        except (ValueError, OverflowError):
            raise ValueError(f"Invalid source timestamp for {name}: {field}") from None
    return content


def _read_player_manifest(root: Path, season: int) -> dict:
    manifest = json.loads(_player_manifest_path(root, season).read_bytes())
    if not (
        isinstance(manifest, dict) and manifest.get("version") == PLAYER_MANIFEST_VERSION
        and manifest.get("season_end_year") == season and isinstance(manifest.get("asset"), dict)
    ):
        raise ValueError(f"Invalid player box manifest for {season}")
    return manifest


def _player_rows(path: Path, season: int) -> list[dict]:
    try:
        duckdb = importlib.import_module("duckdb")
    except ImportError:
        raise ValueError("Install the v4 data dependencies to read player box scores") from None
    settings = {"autoinstall_known_extensions": "false", "autoload_known_extensions": "false", "threads": "1"}
    try:
        with duckdb.connect(":memory:", config=settings) as connection:
            available = {row[0] for row in connection.execute("DESCRIBE FROM read_parquet(?)", [str(path)]).fetchall()}
            if set(PLAYER_COLUMNS) - available:
                raise ValueError(f"Missing ESPN player box columns for {season}")
            query = f"SELECT {', '.join(PLAYER_COLUMNS)} FROM read_parquet(?)"
            rows = [dict(zip(PLAYER_COLUMNS, values, strict=True))
                    for values in connection.execute(query, [str(path)]).fetchall()]
    except duckdb.Error:
        raise ValueError(f"Cannot load expected ESPN player box columns for {season}") from None
    if not rows or any(str(row["season"]) != str(season) for row in rows):
        raise ValueError(f"Missing or unexpected season in ESPN player boxes for {season}")
    return rows


def _save_player_asset(root: Path, metadata: dict, season: int) -> dict:
    name = _player_asset(season)
    wanted = [item for item in metadata["assets"] if isinstance(item, dict) and item.get("name") == name]
    if len(wanted) != 1:
        raise ValueError(f"Expected a single release asset named {name}")
    asset = wanted[0]
    url = _player_url(season)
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
    content = target.read_bytes() if target.is_file() else _get(url)
    if len(content) != size or _sha256(content) != checksum:
        raise ValueError(f"Download size or checksum mismatch for {name}")
    if not (content.startswith(b"PAR1") and content.endswith(b"PAR1")):
        raise ValueError(f"Invalid ESPN player box Parquet envelope in {name}")
    version = f"{metadata['tag_name']}/{asset['id']}"
    if receipt_path.is_file():
        receipt = json.loads(receipt_path.read_bytes())
        _player_bytes(root, receipt, season)
        return receipt | {"version": version, "asset_updated_at_utc": asset["updated_at"]}
    if not target.is_file():
        _atomic_write(target, content)
    _player_rows(target, season)
    receipt = {
        "source_id": PLAYER_SOURCE_ID, "attribution": PLAYER_ATTRIBUTION, "publisher_url": PUBLISHER,
        "publisher_license_url": PUBLISHER_LICENSE, "license_url": LICENSE_URL,
        "upstream_terms_url": UPSTREAM_TERMS, "usage_scope": "Private noncommercial research", "url": url,
        "version": version, "asset_name": name, "asset_updated_at_utc": asset["updated_at"],
        "extracted_at_utc": datetime.now(UTC).isoformat(), "sha256": checksum, "bytes": size,
        "snapshot": target.relative_to(root).as_posix(),
    }
    _atomic_write(receipt_path, json.dumps(receipt, sort_keys=True, indent=2).encode())
    return receipt


def download_player_boxes(data_root: Path, seasons: Iterable[int], *, refresh: bool = False) -> dict[int, dict]:
    """Download missing season player boxes into ``data/q1`` or recheck the given seasons.

    Earlier snapshots are content-addressed and never overwritten. No other directory is written.
    """
    root = _player_root(data_root)
    years = sorted(set(seasons))
    if any(type(season) is not int or not FIRST_PLAYER_SEASON <= season <= 2100 for season in years):
        raise ValueError("Unsupported ESPN player box season")
    manifests = {}
    pending = []
    for season in years:
        if refresh or not _player_manifest_path(root, season).is_file():
            pending.append(season)
        else:
            manifest = _read_player_manifest(root, season)
            _player_bytes(root, manifest["asset"], season)
            manifests[season] = manifest
    if pending:
        release = _player_release()
        for season in pending:
            asset = _save_player_asset(root, release, season)
            manifest = {"version": PLAYER_MANIFEST_VERSION, "season_end_year": season, "asset": asset,
                        "checked_at_utc": datetime.now(UTC).isoformat()}
            _atomic_write(_player_manifest_path(root, season),
                          json.dumps(manifest, indent=2, sort_keys=True).encode())
            manifests[season] = manifest
    return manifests


def player_box_provenance(data_root: Path) -> dict[str, dict]:
    root = _player_root(data_root)
    result = {}
    for path in sorted((root / "manifests").glob("player_box_*.json")):
        season = int(path.stem.removeprefix("player_box_"))
        result[str(season)] = _read_player_manifest(root, season)
    return result


# --- First-quarter labels --------------------------------------------------------------------------------------


def _period_values(value: str) -> tuple[int, ...]:
    """Parse a linescore string that ``_verify_linescores`` has already accepted."""
    entries = ast.literal_eval(re.sub(r"\}\s+\{", "}, {", value))
    return tuple(int(entry["value"]) for entry in entries)


def _schedule_label(schedule: dict, game: Game) -> tuple[tuple[tuple[int, ...], tuple[int, ...]] | None, str]:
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
    sides = (("home", game.home_score), ("away", game.away_score))
    if not all(_verify_linescores(schedule.get(f"{side}_linescores"), final_period, score) for side, score in sides):
        return None, "linescore_could_not_confirm_period"
    return (_period_values(schedule["home_linescores"]), _period_values(schedule["away_linescores"])), "labelled"


def season_labels(
    season: int, games: list[Game], schedules: Mapping[str, dict], box_ids: Mapping[str, str], schedule_sha256: str,
) -> tuple[dict[str, Q1Label], dict]:
    """Join schedule rows to canonical fixtures with the v4.0 identity rules and read the period scores."""
    if schedules and not any("home_linescores" in row for row in schedules.values()):
        return {}, {"score_games": len(games), "labelled_games": 0,
                    "issues": {"no_linescores_in_snapshot": len(games)}, "rejected": []}
    index = defaultdict(list)
    for espn_id, row in schedules.items():
        home, away = ESPN_TEAMS.get(row["home_id"]), ESPN_TEAMS.get(row["away_id"])
        if row["status_type_completed"] is True and home and away:
            index[(row["game_date"], home, away)].append(espn_id)
    labels = {}
    joins = Counter()
    rejected = []
    for game in games:
        key = (game.game_date, game.home_team_id, game.away_team_id)
        candidates = sorted(index.get(key, ()))
        box_id = box_ids.get(game.game_id)
        if box_id is not None and candidates and candidates != [box_id]:
            reason = "espn_id_conflict"
        elif box_id is not None:
            espn_id, join, reason = box_id, "team_box_espn_id", ""
        elif len(candidates) == 1:
            espn_id, join, reason = candidates[0], "schedule_identity", ""
        elif len(candidates) > 1:
            reason = "ambiguous_schedule_rows"
        else:
            reason = "home_away_disagreement" if (game.game_date, game.away_team_id, game.home_team_id) in index \
                else "no_schedule_row"
        if not reason:
            schedule = schedules.get(espn_id)
            periods, reason = (None, "no_schedule_row") if schedule is None else _schedule_label(schedule, game)
            if periods is not None:
                labels[game.game_id] = Q1Label(game.game_id, periods[0][0], periods[1][0], periods[0], periods[1],
                                               espn_id, join, schedule_sha256)
                joins[join] += 1
                continue
        rejected.append({"game_id": game.game_id, "game_date": game.game_date.isoformat(), "reason": reason})
    eligible = [game for game in games if game.stage == "regular" and not game.neutral_site]
    summary = {
        "score_games": len(games), "labelled_games": len(labels),
        "eligible_games": len(eligible), "labelled_eligible_games": sum(game.game_id in labels for game in eligible),
        "labelled_overtime_games": sum(len(label.home_periods) > 4 for label in labels.values()),
        "joins": dict(joins), "issues": dict(Counter(row["reason"] for row in rejected)), "rejected": rejected,
        "latest_labelled_date": max((game.game_date for game in games if game.game_id in labels), default=None),
    }
    if summary["latest_labelled_date"] is not None:
        summary["latest_labelled_date"] = summary["latest_labelled_date"].isoformat()
    return labels, summary


def q1_labels(data_root: Path, games: Iterable[Game], advanced: AdvancedData) -> tuple[dict[str, Q1Label], dict]:
    """Read the v4.0 schedule snapshots read-only and return verified Q1 labels with a per-season audit."""
    root = data_root / "v40"
    by_season = defaultdict(list)
    for game in games:
        by_season[game.season_end_year].append(game)
    box_ids = {game_id: pair.espn_game_id for game_id, pair in advanced.games.items()}
    labels: dict[str, Q1Label] = {}
    report = {}
    for year, season_games in sorted(by_season.items()):
        if not _manifest_path(root, year).is_file():
            report[str(year)] = {"score_games": len(season_games), "labelled_games": 0,
                                 "issues": {"no_espn_season_snapshot": len(season_games)}, "rejected": []}
            continue
        manifest = _read_manifest(root, year)
        asset = manifest["assets"]["schedule"]
        _bytes(root, asset, "schedule", year)
        path = _snapshot_path(root, asset["sha256"], _asset_name("schedule", year))
        result, summary = season_labels(year, season_games, _schedules(path, year), box_ids, asset["sha256"])
        labels.update(result)
        report[str(year)] = summary | {"schedule_sha256": asset["sha256"], "schedule_version": asset.get("version")}
    return labels, report


# --- Player box scores -----------------------------------------------------------------------------------------


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _flag(value) -> bool:
    if isinstance(value, bool):
        return value
    text = _text(value).lower()
    if text in ("true", "1"):
        return True
    if text in ("false", "0", ""):
        return False
    raise ValueError("invalid_boolean_value")


def _number(value) -> float | None:
    text = _text(value)
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        raise ValueError("non_numeric_minutes_or_points") from None
    if number != number or number < 0:
        raise ValueError("non_numeric_minutes_or_points")
    return number


def _team_players(rows: list[dict], game: Game, team: str) -> tuple[TeamPlayers, Counter]:
    """Validate one team's rows. Rows without a player or a recorded minute are normalized and counted."""
    side = "home" if team == game.home_team_id else "away"
    score = game.home_score if side == "home" else game.away_score
    if any(_text(row["season"]) != str(game.season_end_year) for row in rows):
        raise ValueError("espn_season_disagreement")
    if any(int(_text(row["season_type"]) or -1) != STAGE_TYPES.get(game.stage) for row in rows):
        raise ValueError("espn_stage_disagreement")
    if any(_text(row["game_date"])[:10] != game.game_date.isoformat() for row in rows):
        raise ValueError("espn_date_disagreement")
    if any(_text(row["home_away"]) != side for row in rows):
        raise ValueError("home_away_role_disagreement")
    if any(_number(row["team_score"]) != score for row in rows):
        raise ValueError("team_score_disagreement")
    lines = []
    notes = Counter()
    for row in rows:
        athlete = _text(row["athlete_id"])
        minutes, points = _number(row["minutes"]), _number(row["points"])
        dnp, starter = _flag(row["did_not_play"]), _flag(row["starter"])
        if not athlete:
            # The publisher emits a few empty placeholder rows; they carry no minutes and no points.
            if minutes is None and not points and not starter:
                notes["placeholder_rows_without_athlete"] += 1
                continue
            raise ValueError("invalid_athlete_id")
        if not athlete.isdecimal():
            raise ValueError("invalid_athlete_id")
        if dnp and minutes is not None:
            raise ValueError("did_not_play_with_minutes")
        if not dnp and minutes is None and not points and not starter:
            # A bench entry without recorded minutes or points did not play in the box-score sense.
            notes["bench_rows_without_minutes_treated_as_dnp"] += 1
            dnp = True
        if not dnp and (minutes is None or points is None):
            raise ValueError("missing_minutes_or_points")
        lines.append(PlayerLine(athlete, _text(row["athlete_display_name"]), None if dnp else minutes,
                                starter, None if dnp else int(points)))
    if len({line.athlete_id for line in lines}) != len(lines):
        raise ValueError("duplicate_athlete")
    if sum(line.starter for line in lines) != STARTERS:
        raise ValueError("starter_count")
    if sum(line.points or 0 for line in lines) != score:
        raise ValueError("player_points_disagree_with_score")
    ordered = tuple(sorted(lines, key=lambda line: line.athlete_id))
    return TeamPlayers(game.game_id, game.game_date, game.season_end_year, team, side, ordered), notes


def _row_team(row: dict) -> str:
    try:
        number = int(_text(row["team_id"]))
    except ValueError:
        raise ValueError("invalid_espn_team_id") from None
    abbreviation = _text(row["team_abbreviation"])
    team = ESPN_ALIASES.get(abbreviation, abbreviation)
    if ESPN_TEAMS.get(number) != team:
        raise ValueError("espn_team_id_abbreviation_disagreement")
    return team


def season_player_boxes(
    season: int, games: list[Game], rows: list[dict], espn_ids: Mapping[str, str],
) -> tuple[dict[tuple[str, str], TeamPlayers], dict]:
    """Validate each team's player box of canonical fixtures joined by their verified ESPN game ID."""
    by_espn = {espn_id: game for game in games if (espn_id := espn_ids.get(game.game_id)) is not None}
    grouped: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    unknown_team_rows = 0
    for row in rows:
        game_id = _text(row["game_id"])
        if game_id not in by_espn:
            continue
        try:
            grouped[game_id][_row_team(row)].append(row)
        except ValueError:
            unknown_team_rows += 1
    result = {}
    rejected = []
    notes = Counter()
    for espn_id, game in sorted(by_espn.items()):
        teams = grouped.get(espn_id, {})
        for team in teams:
            if team not in (game.home_team_id, game.away_team_id):
                rejected.append({"game_id": game.game_id, "team_id": team, "reason": "team_not_in_fixture"})
        for team in (game.home_team_id, game.away_team_id):
            try:
                if team not in teams:
                    raise ValueError("missing_team_rows")
                result[(game.game_id, team)], counted = _team_players(teams[team], game, team)
                notes.update(counted)
            except ValueError as error:
                rejected.append({"game_id": game.game_id, "team_id": team, "reason": str(error)})
    source_games = {_text(row["game_id"]) for row in rows}
    summary = {
        "score_games": len(games), "fixtures_with_espn_id": len(by_espn),
        "expected_team_games": 2 * len(by_espn), "valid_team_games": len(result),
        "source_games_without_fixture": len(source_games - set(by_espn)),
        "rows_with_unknown_team": unknown_team_rows, "normalized_rows": dict(notes),
        "issues": dict(Counter(row["reason"] for row in rejected if row["reason"] != "team_not_in_fixture")),
        "foreign_team_groups": sum(row["reason"] == "team_not_in_fixture" for row in rejected),
        "rejected": rejected,
        "latest_valid_date": max((item.game_date for item in result.values()), default=None),
    }
    if summary["latest_valid_date"] is not None:
        summary["latest_valid_date"] = summary["latest_valid_date"].isoformat()
    return result, summary


def load_player_boxes(
    data_root: Path, games: Iterable[Game], advanced: AdvancedData, labels: Mapping[str, Q1Label],
) -> tuple[dict[tuple[str, str], TeamPlayers], dict]:
    """Return validated player boxes keyed by (canonical game ID, team ID), with a per-season audit."""
    root = _player_root(data_root)
    by_season = defaultdict(list)
    espn_ids = {}
    conflicts = []
    for game in games:
        by_season[game.season_end_year].append(game)
        candidates = set()
        if (pair := advanced.games.get(game.game_id)) is not None:
            candidates.add(pair.espn_game_id)
        if (label := labels.get(game.game_id)) is not None:
            candidates.add(label.espn_game_id)
        if len(candidates) == 1:
            espn_ids[game.game_id] = candidates.pop()
        elif candidates:
            conflicts.append(game.game_id)
    result = {}
    report = {}
    for year, season_games in sorted(by_season.items()):
        if not _player_manifest_path(root, year).is_file():
            report[str(year)] = {"score_games": len(season_games), "valid_team_games": 0,
                                 "issues": {"no_player_box_snapshot": 2 * len(season_games)}, "rejected": []}
            continue
        manifest = _read_player_manifest(root, year)
        _player_bytes(root, manifest["asset"], year)
        path = _snapshot_path(root, manifest["asset"]["sha256"], _player_asset(year))
        boxes, summary = season_player_boxes(year, season_games, _player_rows(path, year), espn_ids)
        result.update(boxes)
        report[str(year)] = summary | {"snapshot_sha256": manifest["asset"]["sha256"],
                                       "asset_updated_at_utc": manifest["asset"]["asset_updated_at_utc"]}
    return result, {"seasons": report, "espn_id_conflicts": sorted(conflicts)}
