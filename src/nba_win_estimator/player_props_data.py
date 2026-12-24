"""Stage 8b, Part A: player-game rows with pregame features. Research only (docs/PLAYER_PROPS_PROTOCOL.md).

The study walks through NBA dates. Every row of a date is built from the state before that date, and only then are
the date's boxes added to the state. ``team_rows`` receives the names of the target game's participants and never
their minutes or statistics: the names select the rows and mark absent rotation teammates.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from itertools import groupby
from pathlib import Path

import numpy as np

STATS = ("PTS", "REB", "AST", "3PM", "PRA")
PRIMARY = ("PTS", "REB", "AST")
POSITIONS = ("G", "F", "C")
AVERAGE_HALF_LIVES = (2, 4, 8, 15, 30, 60)
RATE_HALF_LIVES = (10, 20, 40, 80, 160)
HALF_LIVES = tuple(sorted({*AVERAGE_HALF_LIVES, *RATE_HALF_LIVES}))
RATE_INDEX = tuple(HALF_LIVES.index(h) for h in RATE_HALF_LIVES)
MIN_APPEARANCES = 10
MIN_EXPECTED = 20.0
TEAMMATE_EXPECTED = 15.0
FORM_GAMES = 10
LONG_GAMES = 82
SEASON_MIN_GAMES = 5
LEAGUE_PRIOR_GAMES = 200.0
PRIOR_MIN_MINUTES = 250.0
NEW_TEAM_GAMES = 15
EARLY_GAMES = 15
FIRST_TARGET = 2020
DECAY = np.asarray([2.0 ** (-1.0 / h) for h in HALF_LIVES])


# --- Records ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PlayerGame:
    athlete: str
    position: str
    minutes: float
    starter: bool
    stats: tuple[float, ...]  # in the order of STATS
    possessions: float  # FGA + 0.44 FTA - OREB + TOV of this player


@dataclass(frozen=True, slots=True)
class TeamBox:
    team: str
    players: tuple[PlayerGame, ...]  # positive minutes only
    available: frozenset[str] = frozenset()  # listed without minutes: a coach's decision, or no reason given

    @property
    def names(self) -> frozenset[str]:
        return frozenset(p.athlete for p in self.players)


@dataclass(frozen=True, slots=True)
class Match:
    game_id: str
    day: date
    season: int
    home: str
    away: str
    target: bool  # regular season and not neutral
    boxes: Mapping[str, TeamBox]  # valid boxes only


def position_group(label: str | None) -> str:
    text = str(label or "").upper()
    return "C" if "C" in text else "G" if text.endswith("G") else "F"


def box_possessions(box: TeamBox) -> float:
    return sum(p.possessions for p in box.players)


def game_pace(boxes: Iterable[TeamBox]) -> float:
    """Mean team possessions per 48 minutes; overtimes are read from the summed player minutes."""
    values = []
    for box in boxes:
        played = sum(p.minutes for p in box.players) / 5
        overtimes = max(0, round((played - 48) / 5))
        values.append(box_possessions(box) * 48 / (48 + 5 * overtimes))
    return float(np.mean(values))


# --- State before a date ---------------------------------------------------------------------------------------


@dataclass(slots=True)
class PlayerState:
    minutes: list[float] = field(default_factory=list)
    stats: list[tuple[float, ...]] = field(default_factory=list)
    starts: list[bool] = field(default_factory=list)
    seasons: list[int] = field(default_factory=list)
    teams: list[str] = field(default_factory=list)
    days: list[date] = field(default_factory=list)
    names: list[frozenset[str]] = field(default_factory=list)  # who appeared for the team in that game
    position: str = "F"
    weight: np.ndarray = field(default_factory=lambda: np.zeros(len(HALF_LIVES)))
    ew_minutes: np.ndarray = field(default_factory=lambda: np.zeros(len(HALF_LIVES)))
    ew_exposure: np.ndarray = field(default_factory=lambda: np.zeros(len(HALF_LIVES)))
    ew_stats: np.ndarray = field(default_factory=lambda: np.zeros((len(HALF_LIVES), len(STATS))))

    def add(self, item: PlayerGame, exposure: float, season: int, team: str, day: date, names: frozenset[str]) -> None:
        self.minutes.append(item.minutes)
        self.stats.append(item.stats)
        self.starts.append(item.starter)
        self.seasons.append(season)
        self.teams.append(team)
        self.days.append(day)
        self.names.append(names)
        self.position = item.position
        self.weight = self.weight * DECAY + 1.0
        self.ew_minutes = self.ew_minutes * DECAY + item.minutes
        self.ew_exposure = self.ew_exposure * DECAY + exposure
        self.ew_stats = self.ew_stats * DECAY[:, None] + np.asarray(item.stats)

    @property
    def expected(self) -> float:
        """The protocol's expected minutes: the mean of the last ten appearances."""
        return float(np.mean(self.minutes[-FORM_GAMES:])) if self.minutes else 0.0


@dataclass(slots=True)
class TeamSeason:
    season: int
    games: int = 0  # every canonical game, also without a valid box
    last_day: date | None = None
    pace_sum: float = 0.0
    pace_games: int = 0
    allowed: np.ndarray = field(default_factory=lambda: np.zeros(len(STATS)))
    faced: float = 0.0  # opponent possessions behind ``allowed``
    recent: list[frozenset[str]] = field(default_factory=list)


@dataclass(slots=True)
class LeagueSeason:
    stats: np.ndarray = field(default_factory=lambda: np.zeros(len(STATS)))
    possessions: float = 0.0
    pace: float = 0.0
    team_games: int = 0
    games: dict[str, list[tuple[float, float, tuple[float, ...]]]] = field(default_factory=lambda: defaultdict(list))
    positions: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Prior:
    """League averages and empirical Bayes priors of one finished season."""

    season: int
    stats: np.ndarray  # per team-game
    possessions: float  # per team-game
    pace: float
    rate: dict[str, np.ndarray]  # position -> rate per exposure minute
    credibility: dict[str, np.ndarray]  # position -> K in exposure minutes
    overall: np.ndarray


def credibility(groups: Sequence[tuple[np.ndarray, np.ndarray]]) -> float:
    """Buehlmann-Straub K = within variance per minute / between variance, from (exposure, count) per player."""
    if len(groups) < 2:
        return 1e6
    totals = np.asarray([x.sum() for x, _ in groups])
    rates = np.asarray([y.sum() / x.sum() for x, y in groups])
    within = sum(float(np.sum((y - rate * x) ** 2 / x)) for (x, y), rate in zip(groups, rates, strict=True))
    within /= max(1, sum(len(x) - 1 for x, _ in groups))
    everything = totals.sum()
    mean = float(totals @ rates / everything)
    between = float(totals @ (rates - mean) ** 2 - (len(groups) - 1) * within)
    between /= everything - float(totals @ totals) / everything
    return min(1e6, within / between) if between > 0 else 1e6


def season_prior(season: int, league: LeagueSeason) -> Prior:
    by_position: dict[str, list[tuple[np.ndarray, np.ndarray]]] = defaultdict(list)
    regulars: dict[str, list[tuple[np.ndarray, np.ndarray]]] = defaultdict(list)
    for athlete, games in league.games.items():
        x = np.asarray([g[1] for g in games])
        y = np.asarray([g[2] for g in games])
        group = league.positions[athlete]
        by_position[group].append((x, y))
        if sum(g[0] for g in games) >= PRIOR_MIN_MINUTES:
            regulars[group].append((x, y))
    everyone = [item for items in by_position.values() for item in items]

    def rate(items) -> np.ndarray:
        return sum(y.sum(axis=0) for _, y in items) / sum(x.sum() for x, _ in items)

    overall = rate(everyone)
    rates = {p: rate(by_position[p]) if by_position[p] else overall for p in POSITIONS}
    constants = {p: np.asarray([credibility([(x, y[:, s]) for x, y in regulars[p]]) for s in range(len(STATS))])
                 for p in POSITIONS}
    n = league.team_games
    return Prior(season, league.stats / n, league.possessions / n, league.pace / n, rates, constants, overall)


class State:
    """Everything known before the current date."""

    def __init__(self, first_pace: float) -> None:
        self.players: dict[str, PlayerState] = defaultdict(PlayerState)
        self.members: dict[str, set[str]] = defaultdict(set)
        self.teams: dict[str, TeamSeason] = {}
        self.league = LeagueSeason()
        self.season: int | None = None
        self.prior: Prior | None = None
        self.first_pace = first_pace  # 2018-19 mean pace: the first season has no earlier one and no targets

    def open_season(self, season: int) -> None:
        if self.season == season:
            return
        if self.season is not None:
            if season != self.season + 1:
                raise ValueError("Seasons must be consecutive and in order")
            self.prior = season_prior(self.season, self.league)
        self.season = season
        self.league = LeagueSeason()
        self.teams = {}

    def team(self, team: str) -> TeamSeason:
        return self.teams.setdefault(team, TeamSeason(self.season))

    def league_pace(self) -> float:
        prior = self.first_pace if self.prior is None else self.prior.pace
        return (self.league.pace + LEAGUE_PRIOR_GAMES * prior) / (self.league.team_games + LEAGUE_PRIOR_GAMES)

    def league_rates(self) -> tuple[np.ndarray, float]:
        """Statistics per possession and possessions per team-game, season to date with the prior season's weight."""
        possessions = self.league.possessions + LEAGUE_PRIOR_GAMES * self.prior.possessions
        stats = self.league.stats + LEAGUE_PRIOR_GAMES * self.prior.stats
        return stats / possessions, possessions / (self.league.team_games + LEAGUE_PRIOR_GAMES)

    def add_day(self, matches: Sequence[Match]) -> None:
        pace_level = self.league_pace()
        for match in matches:
            for team in (match.home, match.away):
                season = self.team(team)
                season.games += 1
                season.last_day = match.day
            if not match.boxes:
                continue
            pace = game_pace(match.boxes.values())
            for team, box in match.boxes.items():
                opponent = self.team(match.away if team == match.home else match.home)
                stats = np.sum([p.stats for p in box.players], axis=0)
                possessions = box_possessions(box)
                own = self.team(team)
                own.pace_sum += pace
                own.pace_games += 1
                own.recent = [*own.recent, box.names][-FORM_GAMES:]
                opponent.allowed = opponent.allowed + stats
                opponent.faced += possessions
                self.league.stats = self.league.stats + stats
                self.league.possessions += possessions
                self.league.pace += pace
                self.league.team_games += 1
                for item in box.players:
                    player = self.players[item.athlete]
                    if player.teams and player.teams[-1] != team:
                        self.members[player.teams[-1]].discard(item.athlete)
                    self.members[team].add(item.athlete)
                    exposure = item.minutes * pace / pace_level
                    player.add(item, exposure, match.season, team, match.day, box.names)
                    self.league.games[item.athlete].append((item.minutes, exposure, item.stats))
                    self.league.positions[item.athlete] = item.position


# --- Rows ------------------------------------------------------------------------------------------------------


def shrunk_rates(player: PlayerState, prior: Prior) -> np.ndarray:
    """Empirical Bayes rates per exposure minute, (rate half-life, statistic)."""
    k, rho = prior.credibility[player.position], prior.rate[player.position]
    index = list(RATE_INDEX)
    return (player.ew_stats[index] + k * rho) / (player.ew_exposure[index][:, None] + k)


def is_eligible(player: PlayerState | None) -> bool:
    return player is not None and len(player.minutes) >= MIN_APPEARANCES and player.expected >= MIN_EXPECTED


def _move(player: PlayerState, team: str, season: int) -> int:
    """1: first games after an in-season trade; 2: after an offseason move; 0: neither."""
    stint = 0
    for past in reversed(player.teams):
        if past != team:
            break
        stint += 1
    if stint >= NEW_TEAM_GAMES or stint == len(player.teams):
        return 0
    return 1 if player.seasons[-1 - stint] == season else 2


def team_rows(state: State, match: Match, team: str, participants: frozenset[str],
              available: frozenset[str] = frozenset()) -> list[dict]:
    """Pregame rows of the team's eligible participants. ``participants`` are names only.

    ``available`` names teammates who did not play but do not count as absent (Part A2). Part A leaves it empty.
    """
    prior, season = state.prior, match.season
    own = state.team(team)
    other = state.team(match.away if team == match.home else match.home)
    pace_level = state.league_pace()
    league_rate, league_possessions = state.league_rates()
    mates = []
    for athlete in sorted(state.members[team]):
        player = state.players[athlete]
        if player.seasons[-1] >= season - 1 and player.expected >= TEAMMATE_EXPECTED:
            mates.append((athlete, player))
    mate_expected = np.asarray([p.expected for _, p in mates])
    mate_plays = np.asarray([float(a in participants or a in available) for a, _ in mates])
    mate_position = np.asarray([p.position for _, p in mates], dtype=object)
    # teammate rate above the league average, (teammate, rate half-life, statistic)
    surplus = np.asarray([shrunk_rates(p, prior) - prior.overall for _, p in mates]).reshape(
        len(mates), len(RATE_HALF_LIVES), len(STATS))
    rest = 10 if own.last_day is None else min(10, (match.day - own.last_day).days)
    rows = []
    for athlete in sorted(participants):
        player = state.players.get(athlete)
        if not is_eligible(player):
            continue
        stats = np.asarray(player.stats[-LONG_GAMES:])
        in_season = [i for i, s in enumerate(player.seasons) if s == season]
        season_games = len(in_season)
        long_stats = stats.mean(axis=0)
        reference = [player.names[i] for i in in_season if player.teams[i] == team][-FORM_GAMES:]
        change = np.zeros(len(mates))
        if reference:
            shares = np.asarray([sum(a in names for names in reference) / len(reference) for a, _ in mates])
            others = np.asarray([a != athlete for a, _ in mates], dtype=bool)
            change = np.where(others, shares - mate_plays, 0.0) if len(mates) else change
            missing = others & (shares > 0) & (mate_plays == 0) if len(mates) else change.astype(bool)
        else:
            missing = np.zeros(len(mates), dtype=bool)
        vacated = mate_expected * change
        same = mate_position == player.position if len(mates) else np.zeros(0, dtype=bool)
        rows.append({
            "game_id": match.game_id, "day": match.day.toordinal(), "season": season, "athlete": athlete, "team": team,
            "weight": player.weight.copy(), "ew_minutes": player.ew_minutes.copy(),
            "ew_exposure": player.ew_exposure.copy(), "ew_stats": player.ew_stats.copy(),
            "long_stats": long_stats, "long_minutes": float(np.mean(player.minutes[-LONG_GAMES:])),
            "season_stats": (np.mean([player.stats[i] for i in in_season], axis=0)
                             if season_games >= SEASON_MIN_GAMES else long_stats),
            "last10_stats": stats[-FORM_GAMES:].mean(axis=0),
            "expected": player.expected, "last_minutes": player.minutes[-1],
            "sd_minutes": float(np.std(player.minutes[-FORM_GAMES:])),
            "prior_rate": prior.rate[player.position], "prior_k": prior.credibility[player.position],
            "league_pace": pace_level, "own_pace_sum": own.pace_sum, "own_pace_games": own.pace_games,
            "other_pace_sum": other.pace_sum, "other_pace_games": other.pace_games,
            "allowed_games": other.allowed / (league_rate * league_possessions),
            "faced_games": other.faced / league_possessions,
            "home": float(team == match.home), "rest": float(rest),
            "days_out": float(min(60, (match.day - player.days[-1]).days)), "team_games": float(own.games),
            "season_games": float(season_games), "team_appearances": float(min(LONG_GAMES, player.teams.count(team))),
            "start_share": float(np.mean(player.starts[-FORM_GAMES:])),
            "position": float(POSITIONS.index(player.position)),
            "team_share": float(np.mean([athlete in names for names in own.recent])) if own.recent else 0.0,
            "move": _move(player, team, season),
            "known_delta": float(vacated.sum()), "known_same": float(vacated[same].sum()) if len(mates) else 0.0,
            "known_surplus": np.einsum("m,mhs->hs", vacated, surplus) / (240 * prior.overall),
            "known_count": float(missing.sum()),
            "known_minutes": float(mate_expected[missing].sum()) if len(mates) else 0.0,
        })
    return rows


def build_rows(matches: Sequence[Match], first_target: int = FIRST_TARGET, *,
               coach_is_absence: bool = True) -> dict[str, np.ndarray]:
    """All population rows in date order, with the target values ``y`` and ``minutes`` attached afterwards.

    ``coach_is_absence`` keeps the Part A definition: every rotation teammate without minutes is absent. Part A2
    counts the box's ``available`` names as playing.
    """
    ordered = sorted(matches, key=lambda m: (m.day, m.game_id))
    first = ordered[0].season
    first_pace = float(np.mean([game_pace(m.boxes.values()) for m in ordered if m.season == first and m.boxes]))
    state = State(first_pace)
    rows: list[dict] = []
    for _, group in groupby(ordered, key=lambda m: m.day):
        today = list(group)
        state.open_season(today[0].season)
        for match in today:
            if not match.target or match.season < first_target:
                continue
            for team in (match.home, match.away):
                box = match.boxes.get(team)
                if box is None:
                    continue
                outcome = {p.athlete: p for p in box.players}
                available = frozenset() if coach_is_absence else box.available
                for row in team_rows(state, match, team, box.names, available):
                    item = outcome[row["athlete"]]
                    rows.append(row | {"y": np.asarray(item.stats), "minutes": item.minutes})
        state.add_day(today)
    if not rows:
        raise ValueError("No eligible player-games")
    return {key: np.asarray([row[key] for row in rows]) for key in rows[0]}


# --- Loading ---------------------------------------------------------------------------------------------------


COLUMNS = ("game_date", "team_id", "team_abbreviation", "athlete_id", "athlete_position_abbreviation", "minutes",
           "points", "rebounds", "assists", "three_point_field_goals_made", "field_goals_attempted",
           "free_throws_attempted", "offensive_rebounds", "turnovers")


def closed_games(data_dir: Path, last_season: int) -> list:
    """``daily_forecast.load_closed_history`` without opening any season after ``last_season``."""
    from .current_data import CALENDARS, CLOSED_SEASONS
    from .daily_forecast import (
        SOURCE_CACHE,
        _archive,
        _completed,
        _read_window,
        validate_final_history,
    )

    games = [game for game in _archive(data_dir) if game.season_end_year <= last_season]
    for season in CLOSED_SEASONS:
        if season > last_season:
            continue
        calendar = CALENDARS[season]
        observations, _ = _read_window(data_dir / SOURCE_CACHE, season, calendar.opening_day, calendar.last_game,
                                       offline=True)
        found = _completed(observations)
        validate_final_history(found, season)
        games.extend(found)
    return games


def current_games(data_dir: Path) -> list:
    """Finished 2026-27 games of the verified result catalogue, read offline.

    The season stops before the first date with an unfinished game and at the first gap between the result windows,
    so no game is missing from a history.
    """
    from .current_data import FINAL, INACTIVE_STATES, SUPPORTED_SEASON
    from .daily_forecast import CURRENT_OUTPUT, _completed
    from .source_state import covered_through, merge_windows, read_catalogue

    snapshots = read_catalogue(data_dir, data_dir / CURRENT_OUTPUT)
    covered = covered_through(snapshots, SUPPORTED_SEASON)
    observations = merge_windows(snapshots, SUPPORTED_SEASON)
    pending = [row.fixture.game_date for row in observations if row.state not in INACTIVE_STATES | {FINAL}]
    return [game for game in _completed(observations)
            if game.game_date <= covered and (not pending or game.game_date < min(pending))]


def is_available(reason: str | None) -> bool:
    """Whether a listed player without minutes counts as available: a coach's decision, or no reason given."""
    text = str(reason or "").strip().upper()
    return not text or text.startswith("COACH")


def snapshot_hashes(data_dir: Path, last_season: int) -> dict[str, str]:
    """The recorded SHA-256 of each season's player-box snapshot, for cache keys and the freeze."""
    from .q1_data import _player_manifest_path, _player_root, _read_player_manifest

    root = _player_root(data_dir)
    return {str(season): _read_player_manifest(root, season)["asset"]["sha256"]
            for season in range(FIRST_TARGET - 1, last_season + 1) if _player_manifest_path(root, season).is_file()}


def load_matches(data_dir: Path, last_season: int, *, prospective: bool = False) -> tuple[list[Match], dict]:
    """Validated matches of 2018-19 to ``last_season``. No file of a later season is opened.

    ``prospective`` unlocks 2026-27, which is reserved for the single clean test of Part A2.
    """
    import duckdb

    from .q1_data import (
        _player_asset,
        _player_root,
        _read_player_manifest,
        _row_team,
        _snapshot_path,
        load_player_boxes,
        q1_labels,
    )
    from .v40_data import load_advanced

    if last_season > 2026 and not prospective:
        raise ValueError("2026-27 is reserved for a prospective test")
    games = closed_games(data_dir, last_season)
    if last_season > 2026:
        games = games + current_games(data_dir)
    advanced = load_advanced(data_dir, games)
    labels, _ = q1_labels(data_dir, games, advanced)
    boxes, report = load_player_boxes(data_dir, games, advanced, labels)
    root = _player_root(data_dir)
    settings = {"autoinstall_known_extensions": "false", "autoload_known_extensions": "false", "threads": "1"}
    raw: dict[tuple[str, str, str], dict] = {}
    listed: dict[tuple[str, str], set[str]] = defaultdict(set)
    snapshots = {}
    for season in sorted({g.season_end_year for g in games}):
        manifest = _read_player_manifest(root, season)
        snapshots[season] = manifest["asset"]["sha256"]
        path = _snapshot_path(root, manifest["asset"]["sha256"], _player_asset(season))
        with duckdb.connect(":memory:", config=settings) as connection:
            found = connection.execute(
                f"SELECT {', '.join(COLUMNS)} FROM read_parquet(?) WHERE minutes > 0", [str(path)]).fetchall()
            idle = connection.execute(
                "SELECT game_date, team_id, team_abbreviation, athlete_id, reason FROM read_parquet(?) "
                "WHERE coalesce(minutes, 0) = 0 AND athlete_id IS NOT NULL", [str(path)]).fetchall()
        for values in found:
            row = dict(zip(COLUMNS, values, strict=True))
            try:
                team = _row_team(row)
            except ValueError:
                continue
            raw[(str(row["game_date"])[:10], team, str(row["athlete_id"]))] = row
        for day, number, abbreviation, athlete, reason in idle:
            try:
                team = _row_team({"team_id": number, "team_abbreviation": abbreviation})
            except ValueError:
                continue
            if is_available(reason):
                listed[(str(day)[:10], team)].add(str(athlete))
    matches = []
    for game in games:
        valid = {}
        for team in (game.home_team_id, game.away_team_id):
            box = boxes.get((game.game_id, team))
            if box is None:
                continue
            players = []
            for line in box.lines:
                if not line.played:
                    continue
                row = raw[(game.game_date.isoformat(), team, line.athlete_id)]
                if row["minutes"] != line.minutes or row["points"] != line.points:
                    raise ValueError(f"Statistics of {game.game_id} do not match the validated box")
                points, rebounds, assists = float(row["points"]), float(row["rebounds"]), float(row["assists"])
                stats = (points, rebounds, assists, float(row["three_point_field_goals_made"]),
                         points + rebounds + assists)
                possessions = (row["field_goals_attempted"] + 0.44 * row["free_throws_attempted"]
                               - row["offensive_rebounds"] + row["turnovers"])
                if not all(math.isfinite(v) for v in (*stats, possessions)):
                    raise ValueError(f"Missing statistics in {game.game_id}")
                players.append(PlayerGame(line.athlete_id, position_group(row["athlete_position_abbreviation"]),
                                          float(line.minutes), bool(line.starter), stats, float(possessions)))
            valid[team] = TeamBox(team, tuple(players), frozenset(listed[(game.game_date.isoformat(), team)]))
        matches.append(Match(game.game_id, game.game_date, game.season_end_year, game.home_team_id, game.away_team_id,
                             game.stage == "regular" and not game.neutral_site, valid))
    coverage = {}
    for season in sorted(snapshots):
        chosen = [m for m in matches if m.season == season]
        targets = [m for m in chosen if m.target]
        coverage[season] = {
            "games": len(chosen), "team_games_with_box": sum(len(m.boxes) for m in chosen),
            "target_games": len(targets), "target_team_games_with_box": sum(len(m.boxes) for m in targets),
            "appearances": sum(len(b.players) for m in chosen for b in m.boxes.values()),
            "issues": report["seasons"][str(season)]["issues"], "snapshot_sha256": snapshots[season],
        }
    return matches, coverage
