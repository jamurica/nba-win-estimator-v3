"""Core players from earlier dates and the missing-core flags that stand in for a pregame injury report.

Core players of team T before NBA date D are the five players with most minutes for T in T's last ten
completed games with a valid player box on dates strictly before D in the current season. When T has fewer
than five such games, the window is filled up to ten games with T's latest games of the previous season.
A player whose latest appearance before D was for another team is skipped and the next player moves up.

``missing_core`` for a target game counts core players without a positive-minute row for T in that game.
It deliberately uses the target game's participation list, as a proxy for the injury report the owner enters
before tipoff. No other target-game box score value enters a feature row.
"""

from bisect import bisect_left
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from .data import Game
from .q1_data import TeamPlayers

CORE_SIZE = 5
CORE_WINDOW = 10
CORE_MIN_CURRENT = 5
LOW_SAMPLE_GAMES = 3
TOP_RANKS = 2
BUCKET_LABELS = ("0", "1", "2+")
CORE_COLUMNS = (
    "fixture_id", "game_date", "season_end_year", "team_id", "side", "core_source", "rank", "athlete_id",
    "athlete_name", "window_minutes", "window_games", "window_start", "window_end", "window_team_minutes",
    "played_in_target",
)


@dataclass(frozen=True, slots=True)
class CorePlayer:
    athlete_id: str
    name: str
    rank: int
    window_minutes: float
    window_games: int


@dataclass(frozen=True, slots=True)
class CoreList:
    team_id: str
    before: date
    season_end_year: int
    players: tuple[CorePlayer, ...]
    source: str
    window_games: int
    window_start: date | None
    window_end: date | None
    window_minutes: float
    skipped_moved: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Absence:
    game_id: str
    team_id: str
    side: str
    core: CoreList
    missing: tuple[str, ...] | None

    @property
    def known(self) -> bool:
        return self.missing is not None

    @property
    def missing_core(self) -> int | None:
        return None if self.missing is None else len(self.missing)

    @property
    def bucket(self) -> int | None:
        return None if self.missing is None else min(len(self.missing), 2)

    @property
    def top2_missing(self) -> int | None:
        if self.missing is None:
            return None
        return int(any(player.rank <= TOP_RANKS and player.athlete_id in self.missing for player in self.core.players))

    @property
    def missing_share(self) -> float | None:
        if self.missing is None:
            return None
        if self.core.window_minutes <= 0:
            return 0.0
        lost = sum(player.window_minutes for player in self.core.players if player.athlete_id in self.missing)
        return lost / self.core.window_minutes


def bucket_label(bucket: int | None) -> str:
    return "" if bucket is None else BUCKET_LABELS[bucket]


class CoreIndex:
    """Chronological per-team player boxes and per-player appearances for cutoff queries."""

    def __init__(self, boxes: Mapping[tuple[str, str], TeamPlayers]) -> None:
        self.boxes = boxes
        team_games: dict[str, list[TeamPlayers]] = defaultdict(list)
        appearances: dict[str, list[tuple[date, str, str]]] = defaultdict(list)
        names: dict[str, tuple[date, str]] = {}
        for box in sorted(boxes.values(), key=lambda item: (item.game_date, item.game_id, item.team_id)):
            team_games[box.team_id].append(box)
            for line in box.lines:
                if line.played:
                    appearances[line.athlete_id].append((box.game_date, box.game_id, box.team_id))
                names[line.athlete_id] = (box.game_date, line.name)
        self.team_games = dict(team_games)
        self.team_dates = {team: [box.game_date for box in games] for team, games in team_games.items()}
        self.appearances = dict(appearances)
        self.appearance_dates = {athlete: [item[0] for item in items] for athlete, items in appearances.items()}
        self.names = {athlete: value[1] for athlete, value in names.items()}

    def _window(self, team: str, season: int, before: date) -> tuple[list[TeamPlayers], str]:
        games = self.team_games.get(team, [])
        position = bisect_left(self.team_dates.get(team, []), before)
        current = []
        index = position - 1
        while index >= 0 and len(current) < CORE_WINDOW and games[index].season_end_year == season:
            current.append(games[index])
            index -= 1
        while index >= 0 and games[index].season_end_year == season:
            index -= 1
        prior = []
        if len(current) < CORE_MIN_CURRENT:
            while index >= 0 and len(current) + len(prior) < CORE_WINDOW and games[index].season_end_year == season - 1:
                prior.append(games[index])
                index -= 1
        if prior:
            source = "prior_only" if not current else "mixed_prior"
        elif current:
            source = "current" if len(current) >= CORE_MIN_CURRENT else "current_short"
        else:
            source = "none"
        return list(reversed(prior)) + list(reversed(current)), source

    def latest_team_before(self, athlete: str, before: date) -> str | None:
        position = bisect_left(self.appearance_dates.get(athlete, []), before)
        return self.appearances[athlete][position - 1][2] if position else None

    def core(self, team: str, season: int, before: date, size: int = CORE_SIZE) -> CoreList:
        """The ``size`` players with most minutes. A longer list starts with the same core five."""
        window, source = self._window(team, season, before)
        minutes: Counter = Counter()
        games: Counter = Counter()
        total = 0.0
        for box in window:
            for athlete, played in box.minutes().items():
                minutes[athlete] += played
                games[athlete] += 1
                total += played
        ranked = sorted(minutes, key=lambda athlete: (-minutes[athlete], -games[athlete], athlete))
        players = []
        skipped = []
        for athlete in ranked:
            if len(players) == size:
                break
            if self.latest_team_before(athlete, before) != team:
                skipped.append(athlete)
                continue
            players.append(CorePlayer(athlete, self.names.get(athlete, ""), len(players) + 1,
                                      float(minutes[athlete]), games[athlete]))
        return CoreList(team, before, season, tuple(players), source, len(window),
                        window[0].game_date if window else None, window[-1].game_date if window else None,
                        total, tuple(skipped))

    def absence(self, game: Game, side: str) -> Absence:
        team = game.home_team_id if side == "home" else game.away_team_id
        core = self.core(team, game.season_end_year, game.game_date)
        target = self.boxes.get((game.game_id, team))
        if target is None or not core.players:
            return Absence(game.game_id, team, side, core, None)
        played = target.minutes()
        return Absence(game.game_id, team, side, core,
                       tuple(player.athlete_id for player in core.players if player.athlete_id not in played))


def build_absences(games: Iterable[Game], boxes: Mapping[tuple[str, str], TeamPlayers]) -> tuple[
    dict[tuple[str, str], Absence], CoreIndex,
]:
    """Return absence records keyed by (game ID, side) for every canonical fixture."""
    index = CoreIndex(boxes)
    result = {}
    for game in games:
        for side in ("home", "away"):
            result[(game.game_id, side)] = index.absence(game, side)
    return result, index


def absence_features(absences: Mapping[tuple[str, str], Absence], game_id: str) -> dict[str, int | float | None]:
    """The only target-game information allowed in a feature row: participation of earlier-date core players."""
    values = {}
    for side in ("home", "away"):
        record = absences.get((game_id, side))
        values.update({
            f"{side}_missing_core": None if record is None else record.missing_core,
            f"{side}_missing_bucket": None if record is None else record.bucket,
            f"{side}_top2_missing": None if record is None else record.top2_missing,
            f"{side}_missing_share": None if record is None else record.missing_share,
        })
    return values


def _season_counts(values: Iterable[int | None]) -> dict[str, int]:
    counts = Counter("unknown" if value is None else BUCKET_LABELS[value] for value in values)
    return {label: counts.get(label, 0) for label in (*BUCKET_LABELS, "unknown")}


def absence_diagnostics(
    games: Sequence[Game], absences: Mapping[tuple[str, str], Absence], index: CoreIndex,
) -> dict:
    """Bucket distributions and edge cases. Edge-case checks may look ahead; they are reports, never features."""
    seasons = defaultdict(lambda: defaultdict(list))
    edge = defaultdict(Counter)
    season_teams = defaultdict(set)
    for box in index.boxes.values():
        for line in box.lines:
            if line.played:
                season_teams[(line.athlete_id, box.season_end_year)].add(box.team_id)
    for game in games:
        if game.stage != "regular" or game.neutral_site:
            continue
        for side in ("home", "away"):
            record = absences[(game.game_id, side)]
            year = str(game.season_end_year)
            seasons[year]["bucket"].append(record.bucket)
            seasons[year]["top2"].append(record.top2_missing)
            counts = edge[year]
            counts[f"core_source_{record.core.source}"] += 1
            if record.core.skipped_moved:
                counts["core_lists_skipping_moved_players"] += 1
            if 0 < len(record.core.players) < CORE_SIZE:
                counts["core_lists_with_fewer_than_five_players"] += 1
            counts["core_players_with_fewer_than_three_window_games"] += sum(
                player.window_games < LOW_SAMPLE_GAMES for player in record.core.players)
            if record.core.source in ("mixed_prior", "prior_only"):
                counts["prior_season_core_never_seen_for_team_this_season"] += sum(
                    record.team_id not in season_teams.get((player.athlete_id, game.season_end_year), set())
                    for player in record.core.players)
            for athlete in record.missing or ():
                later = [item for item in index.appearances.get(athlete, [])
                         if item[0] >= game.game_date and item[2] != record.team_id]
                if any(index.boxes[(item[1], item[2])].season_end_year == game.season_end_year for item in later):
                    counts["missing_core_instances_later_played_for_another_team"] += 1
            if not record.known:
                counts["unknown_missing_core"] += 1
    return {
        "rule": {"core_size": CORE_SIZE, "window_games": CORE_WINDOW, "minimum_current_games": CORE_MIN_CURRENT,
                 "prior_season_fill": True, "skip_player_last_seen_with_other_team": True,
                 "played_means_positive_minutes": True},
        "buckets_regular_non_neutral": {year: _season_counts(values["bucket"]) for year, values in sorted(seasons.items())},
        "top2_missing_regular_non_neutral": {
            year: dict(Counter("unknown" if value is None else str(value) for value in values["top2"]))
            for year, values in sorted(seasons.items())},
        "edge_cases": {year: dict(counts) for year, counts in sorted(edge.items())},
        "two_way_status": "Not in the source. Core players with fewer than three window games are the proxy count.",
    }


def core_rows(games: Iterable[Game], absences: Mapping[tuple[str, str], Absence]) -> list[dict]:
    rows = []
    for game in games:
        for side in ("home", "away"):
            record = absences[(game.game_id, side)]
            rows.extend(_rows(record.core, {"fixture_id": game.game_id, "game_date": game.game_date.isoformat(),
                                            "side": side}, record.missing))
    return rows


def latest_core_rows(index: CoreIndex, teams: Iterable[str], season: int, before: date) -> list[dict]:
    """Core lists each team would show for the next NBA date. Participation is unknown before tipoff."""
    rows = []
    for team in sorted(teams):
        rows.extend(_rows(index.core(team, season, before), {"fixture_id": "", "game_date": before.isoformat(),
                                                             "side": ""}, None))
    return rows


def _rows(core: CoreList, base: dict, missing: tuple[str, ...] | None) -> list[dict]:
    return [{
        **base, "season_end_year": core.season_end_year, "team_id": core.team_id, "core_source": core.source,
        "rank": player.rank, "athlete_id": player.athlete_id, "athlete_name": player.name,
        "window_minutes": round(player.window_minutes, 1), "window_games": player.window_games,
        "window_start": core.window_start.isoformat() if core.window_start else "",
        "window_end": core.window_end.isoformat() if core.window_end else "",
        "window_team_minutes": round(core.window_minutes, 1),
        "played_in_target": "" if missing is None else int(player.athlete_id not in missing),
    } for player in core.players]
