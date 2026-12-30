"""Stage 22, Part A: who plays, for how many minutes, before each game. Research only (docs/PLAYER_VALUE_PROTOCOL.md).

Dates are walked in order. Every team-game of a date is built from the state before that date; only then are the date's
boxes added. From the target game only names enter: who had minutes, and whom the box lists as available.
"""

from __future__ import annotations

from bisect import bisect_left
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from itertools import combinations, groupby
from pathlib import Path

import numpy as np

from .availability_study import game_score
from .player_props_data import (
    HALF_LIVES,
    TEAMMATE_EXPECTED,
    Match,
    PlayerGame,
    State,
    TeamBox,
    game_pace,
    is_eligible,
)
from .q1_absence import CORE_MIN_CURRENT, CORE_SIZE, CoreIndex
from .q1_data import PlayerLine, TeamPlayers

RATES = ("PTS", "FGA", "3PA", "FTA", "OREB", "DREB", "AST", "STL", "BLK", "TOV", "PF")
SOURCE = {
    "points": "PTS", "field_goals_attempted": "FGA", "three_point_field_goals_attempted": "3PA",
    "free_throws_attempted": "FTA", "offensive_rebounds": "OREB", "defensive_rebounds": "DREB", "assists": "AST",
    "steals": "STL", "blocks": "BLK", "turnovers": "TOV", "fouls": "PF",
}
TYPED, TIPOFF, DAY_BEFORE = "Typed eight", "Tipoff", "Day before"
SETS = (TYPED, TIPOFF, DAY_BEFORE)
FULL = len(SETS)  # The row of a lineup matrix with all of the eight available; the removals follow it.
LIST_SIZE = 8
RECENT = 10
MINUTES_HALF_LIFE = 2  # The tuned expected minutes of Stage 8b, without shrinkage.
REFERENCE_GAMES = 10
TEAM_MINUTES = 240.0
LOWEST, HIGHEST = 5.0, 44.0
SEASON_APPEARANCES = 15
ALTERNATIVE_WINDOW, ALTERNATIVE_MIN = 15, 3
AVAILABILITY_GAMES = 20  # Expected minutes of Stage 8a.


# --- Boxes as arrays -------------------------------------------------------------------------------------------


@dataclass(slots=True)
class Box:
    team: str
    players: np.ndarray  # indices of the players with minutes
    minutes: np.ndarray
    stats: np.ndarray  # in the order of RATES
    scores: np.ndarray  # Game Score
    available: frozenset[int]

    @property
    def share(self) -> np.ndarray:
        """Minutes over 48, scaled so that the team has five players all the time."""
        return self.minutes * (TEAM_MINUTES / self.minutes.sum()) / 48.0


@dataclass(slots=True)
class Fixture:
    game_id: str
    day: date
    number: int  # index of the date
    season: int
    home: str
    away: str
    target: bool  # regular season and not neutral
    neutral: bool
    home_score: int
    away_score: int
    boxes: dict[str, Box]
    possessions: float = float("nan")
    pace: float = float("nan")  # possessions per 48 minutes

    @property
    def margin(self) -> int:
        return self.home_score - self.away_score

    @property
    def complete(self) -> bool:
        return len(self.boxes) == 2


@dataclass(slots=True)
class Data:
    fixtures: list[Fixture]  # in date order
    dates: list[date]
    athletes: list[str]
    names: list[str]
    matches: list[Match] = field(default_factory=list)
    ahead: frozenset[str] = frozenset()  # artificial games of the next day, for the present list only

    @property
    def seasons(self) -> np.ndarray:
        found = {f.number: f.season for f in self.fixtures}
        return np.asarray([found[i] for i in range(len(self.dates))])


def assemble(matches: Sequence[Match], scores: Mapping[str, tuple[int, int, bool]],
             extra: Mapping[tuple[str, str, str], tuple[Sequence[float], float]],
             names: Mapping[str, str] | None = None) -> Data:
    """``scores``: home score, away score and neutral site by game. ``extra``: rates and Game Score by (game, team, player)."""
    matches = sorted(matches, key=lambda m: (m.day, m.game_id))
    dates = sorted({m.day for m in matches})
    number = {day: i for i, day in enumerate(dates)}
    seen = {a for m in matches for box in m.boxes.values() for a in (*box.names, *box.available)}
    athletes = sorted(seen)
    index = {a: i for i, a in enumerate(athletes)}
    fixtures = []
    for m in matches:
        boxes = {}
        for team, box in m.boxes.items():
            found = [extra[(m.game_id, team, p.athlete)] for p in box.players]
            boxes[team] = Box(team, np.asarray([index[p.athlete] for p in box.players]),
                              np.asarray([p.minutes for p in box.players], dtype=float),
                              np.asarray([f[0] for f in found], dtype=float), np.asarray([f[1] for f in found], dtype=float),
                              frozenset(index[a] for a in box.available))
        home, away, neutral = scores[m.game_id]
        item = Fixture(m.game_id, m.day, number[m.day], m.season, m.home, m.away, m.target, neutral, home, away, boxes)
        if m.boxes:
            item.pace = game_pace(m.boxes.values())
            played = np.mean([b.minutes.sum() / 5 for b in boxes.values()])
            item.possessions = item.pace * (48 + 5 * max(0, round((played - 48) / 5))) / 48
        fixtures.append(item)
    return Data(fixtures, dates, athletes, [(names or {}).get(a, a) for a in athletes], matches)


# --- Team-games ------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class TeamGame:
    """One team before one target game. Rows of the matrices are lineups, columns the players of the pool."""

    fixture: Fixture
    team: str
    side: int  # 0 home, 1 away
    pool: np.ndarray
    plays: np.ndarray  # (lineup, player) bool: the three sets, all of the eight, then the removals
    minutes: np.ndarray  # M of Stage 8b
    delta: np.ndarray  # (lineup, player)
    same: np.ndarray
    expected: np.ndarray  # mean of the last ten appearances
    expected_8a: np.ndarray  # mean of the last twenty for this team
    appearances: np.ndarray  # this season
    recent: list[Box]
    eight: list[int]  # positions in the pool, the core five first
    alternative: list[int]
    out: np.ndarray  # typed Out, by position in the pool
    appeared: np.ndarray  # minutes in the target game
    in_previous: np.ndarray  # minutes in the previous game of this season
    recent_share: np.ndarray
    outside: int  # players of the target game who are not in the pool
    lineups: np.ndarray | None = None  # minutes over 48 after the redistribution

    @property
    def core(self) -> list[int]:
        return self.eight[:CORE_SIZE]

    @property
    def pairs(self) -> list[tuple[int, int]]:
        return list(combinations(range(len(self.core)), 2))

    def missing(self, players: Sequence[int], typed: bool) -> int:
        return sum(bool(self.out[p]) if typed else not self.appeared[p] for p in players)


def core_index(matches: Sequence[Match]) -> CoreIndex:
    boxes = {}
    for m in matches:
        for team, box in m.boxes.items():
            lines = tuple(PlayerLine(p.athlete, "", p.minutes, p.starter, 0) for p in box.players)
            boxes[(m.game_id, team)] = TeamPlayers(m.game_id, m.day, m.season, team,
                                                   "home" if team == m.home else "away", lines)
    return CoreIndex(boxes)


def alternative_core(index: CoreIndex, state: State, team: str, season: int, before: date) -> list[str]:
    """The five with the highest expected minutes among players with 3 appearances in the last 15 games."""
    games = index.team_games.get(team, [])[:bisect_left(index.team_dates.get(team, []), before)]
    current = [g for g in games[-ALTERNATIVE_WINDOW:] if g.season_end_year == season]
    window = current
    if len(current) < CORE_MIN_CURRENT:
        window = [g for g in games[-ALTERNATIVE_WINDOW:] if g.season_end_year >= season - 1]
    count = Counter(a for g in window for a in g.minutes())
    found = [a for a, n in count.items() if n >= ALTERNATIVE_MIN and index.latest_team_before(a, before) == team]
    return sorted(found, key=lambda a: (-state.players[a].expected, a))[:CORE_SIZE]


def team_game(state: State, index: CoreIndex, fixture: Fixture, team: str, side: int, numbers: Mapping[str, int],
              appeared: frozenset[str], available: frozenset[str], boxes: Mapping[tuple[str, str], Box]) -> TeamGame:
    """``appeared`` and ``available`` are names only, the single information from the target game."""
    season, day = fixture.season, fixture.day
    pool = [a for a in sorted(state.members[team]) if state.players[a].seasons[-1] >= season - 1]
    players = [state.players[a] for a in pool]
    place = {a: i for i, a in enumerate(pool)}
    games = index.team_games.get(team, [])[:bisect_left(index.team_dates.get(team, []), day)]
    last = set(games[-1].minutes()) if games else set()
    season_games = [g for g in games[-RECENT:] if g.season_end_year == season]
    previous = last if season_games else set()
    eight = [place[p.athlete_id] for p in index.core(team, season, day, LIST_SIZE).players]
    has = np.asarray([a in appeared for a in pool], dtype=bool)
    out = np.asarray([a not in appeared and a not in available for a in pool], dtype=bool)
    played_last = np.asarray([a in last for a in pool], dtype=bool)
    listed = np.zeros(len(pool), dtype=bool)
    listed[eight] = True
    whole = played_last | listed
    rows = [np.where(listed, ~out, played_last), has, played_last, whole]
    removals = [(q,) for q in eight] + [(eight[i], eight[j]) for i, j in combinations(range(len(eight[:CORE_SIZE])), 2)]
    for gone in removals:
        row = whole.copy()
        row[list(gone)] = False
        rows.append(row)
    plays = np.asarray(rows, dtype=bool).reshape(len(rows), len(pool))

    # Vacated minutes of Stage 8b: teammates with 15 expected minutes, against the player's own reference games.
    half = HALF_LIVES.index(MINUTES_HALF_LIFE)
    minutes = np.asarray([p.ew_minutes[half] / p.weight[half] for p in players])
    expected = np.asarray([p.expected for p in players])
    mate = expected >= TEAMMATE_EXPECTED
    shares, known = np.zeros((len(pool), len(pool))), np.zeros(len(pool), dtype=bool)
    counts = np.zeros(len(pool), dtype=int)
    in_8a = np.zeros(len(pool))
    for i, p in enumerate(players):
        first = bisect_left(p.seasons, season)
        counts[i] = len(p.seasons) - first
        reference = [p.names[j] for j in range(first, len(p.seasons)) if p.teams[j] == team][-REFERENCE_GAMES:]
        own = [p.minutes[j] for j in range(bisect_left(p.seasons, season - 1), len(p.seasons)) if p.teams[j] == team]
        in_8a[i] = float(np.mean(own[-AVAILABILITY_GAMES:]))
        if reference:
            known[i] = True
            for names in reference:
                for a in names:
                    j = place.get(a)
                    if j is not None:
                        shares[i, j] += 1.0 / len(reference)
    weight = np.where(mate, expected, 0.0)
    group = np.asarray([p.position for p in players], dtype=object)
    alike = (group[:, None] == group[None, :]).astype(float)
    others = weight[None, :] * (1.0 - np.eye(len(pool)))

    def vacated(matrix: np.ndarray) -> np.ndarray:
        return ((matrix * shares).sum(axis=1)[None, :] - plays.astype(float) @ matrix.T) * known[None, :]

    recent = [boxes[(g.game_id, team)] for g in season_games]
    names = [set(g.minutes()) for g in season_games]
    share = np.asarray([np.mean([a in n for n in names]) if names else 0.0 for a in pool])
    return TeamGame(fixture, team, side, np.asarray([numbers[a] for a in pool], dtype=int), plays, minutes,
                    vacated(others), vacated(others * alike), expected, in_8a, counts, recent, eight,
                    [place[a] for a in alternative_core(index, state, team, season, day)], out, has,
                    np.asarray([a in previous for a in pool], dtype=bool), share, len(appeared - set(pool)))


def minutes_terms(minutes: np.ndarray, delta: np.ndarray, same: np.ndarray) -> np.ndarray:
    """The design of Stage 8b's redistribution, last axis: delta, delta of the same position, delta by minutes."""
    return np.stack([delta, same, delta * (minutes - 28.0) / 10.0], axis=-1)


def redistribute(item: TeamGame, gamma: np.ndarray) -> np.ndarray:
    """Minutes over 48 of every lineup, scaled to five players."""
    moved = item.minutes[None, :] + minutes_terms(item.minutes[None, :], item.delta, item.same) @ gamma
    moved = np.clip(moved, np.minimum(LOWEST, item.minutes)[None, :], HIGHEST) * item.plays
    total = moved.sum(axis=1, keepdims=True)
    return np.divide(moved * TEAM_MINUTES, total, out=np.zeros_like(moved), where=total > 0) / 48.0


@dataclass(slots=True)
class Walk:
    team_games: dict[tuple[str, int], TeamGame]  # (game ID, side)
    pace: np.ndarray  # league pace on the morning of each date
    gammas: dict[int, np.ndarray]
    gamma_rows: dict[int, int]


def walk(data: Data) -> Walk:
    """Every target team-game with a valid box, from the first season on."""
    matches = {m.game_id: m for m in data.matches}
    index = core_index(data.matches)
    numbers = {a: i for i, a in enumerate(data.athletes)}
    boxes = {(f.game_id, team): box for f in data.fixtures for team, box in f.boxes.items()}
    first = data.fixtures[0].season
    # 2018-19 has no earlier season: its own mean pace is the start, as in Stage 8b. No game of it is scored.
    state = State(float(np.nanmean([f.pace for f in data.fixtures if f.season == first])))
    found: dict[tuple[str, int], TeamGame] = {}
    pace = np.zeros(len(data.dates))
    fits: dict[int, list[tuple[np.ndarray, float]]] = defaultdict(list)
    for number, group in groupby(data.fixtures, key=lambda f: f.number):
        today = list(group)
        state.open_season(today[0].season)
        pace[number] = state.league_pace()
        for f in today:
            if not f.target:
                continue
            for side, team in enumerate((f.home, f.away)):
                box = matches[f.game_id].boxes.get(team)
                if f.game_id in data.ahead:
                    found[(f.game_id, side)] = team_game(state, index, f, team, side, numbers, frozenset(), frozenset(), boxes)
                    continue
                if box is None or not state.members[team]:
                    continue
                item = team_game(state, index, f, team, side, numbers, box.names, box.available, boxes)
                found[(f.game_id, side)] = item
                if f.season > first:
                    fits[f.season] += _minute_rows(state, data, item, box)
        state.add_day([matches[f.game_id] for f in today])
    gammas, counts = {}, {}
    seasons = sorted({f.season for f in data.fixtures})
    for season in seasons[2:]:
        rows = [row for j in seasons if j < season for row in fits.get(j, [])]
        if rows:
            gammas[season] = np.linalg.lstsq(np.asarray([r[0] for r in rows]), np.asarray([r[1] for r in rows]),
                                             rcond=None)[0]
            counts[season] = len(rows)
    for season in seasons:  # Earlier seasons only serve as fits.
        gammas.setdefault(season, gammas[min(gammas)] if gammas else np.zeros(3))
    for item in found.values():
        item.lineups = redistribute(item, gammas[item.fixture.season])
    return Walk(found, pace, gammas, counts)


def _minute_rows(state: State, data: Data, item: TeamGame, box: TeamBox) -> list[tuple[np.ndarray, float]]:
    """The fit rows of Stage 8b: eligible players who appeared, with everybody known to be available counted in."""
    real = {p.athlete: p.minutes for p in box.players}
    known = np.asarray([data.athletes[a] in box.names or data.athletes[a] in box.available for a in item.pool])
    # Delta is linear in who plays, so the Tipoff row is moved by the players who were available.
    extra = known & ~item.plays[1]
    weight = np.where(item.expected >= TEAMMATE_EXPECTED, item.expected, 0.0) * extra
    rows = []
    for i, number in enumerate(item.pool):
        athlete = data.athletes[number]
        player = state.players[athlete]
        if athlete not in real or not is_eligible(player):
            continue
        reference = any(s == item.fixture.season and t == item.team for s, t in zip(player.seasons, player.teams, strict=True))
        position = np.asarray([state.players[data.athletes[n]].position == player.position for n in item.pool])
        delta = item.delta[1, i] - (weight.sum() if reference else 0.0)
        same = item.same[1, i] - (weight[position].sum() if reference else 0.0)
        rows.append((minutes_terms(item.minutes[i], delta, same), real[athlete] - item.minutes[i]))
    return rows


def with_next_day(data: Data) -> Data:
    """The data with one artificial game for every pair of teams on the day after the last one, without boxes."""
    from datetime import timedelta

    last = data.fixtures[-1]
    season = [f for f in data.fixtures if f.season == last.season]
    teams = sorted({t for f in season for t in (f.home, f.away)})
    day = data.dates[-1] + timedelta(days=1)
    fixtures, matches = list(data.fixtures), list(data.matches)
    for home, away in zip(teams[::2], teams[1::2], strict=True):
        name = f"ahead-{home}-{away}"
        fixtures.append(Fixture(name, day, len(data.dates), last.season, home, away, True, False, 0, 0, {}))
        matches.append(Match(name, day, last.season, home, away, True, {}))
    ahead = frozenset(f.game_id for f in fixtures[len(data.fixtures):])
    return Data(fixtures, [*data.dates, day], data.athletes, data.names, matches, ahead)


# --- Loading ---------------------------------------------------------------------------------------------------


def read_extra(path: Path) -> dict[tuple[str, str, str], tuple[tuple[float, ...], float, str]]:
    """Rates, Game Score and name by (date, team, player) for everybody with minutes."""
    import duckdb

    from .availability_study import STAT_COLUMNS
    from .q1_data import _row_team

    columns = tuple(dict.fromkeys(("game_date", "team_id", "team_abbreviation", "athlete_id", "athlete_display_name",
                                   *SOURCE, *STAT_COLUMNS)))
    settings = {"autoinstall_known_extensions": "false", "autoload_known_extensions": "false", "threads": "2"}
    with duckdb.connect(":memory:", config=settings) as connection:
        found = connection.execute(f"SELECT {', '.join(columns)} FROM read_parquet(?) WHERE minutes > 0 "
                                   "AND athlete_id IS NOT NULL", [str(path)]).fetchall()
    out = {}
    for values in found:
        row = dict(zip(columns, values, strict=True))
        try:
            team = _row_team(row)
        except ValueError:
            continue
        out[(str(row["game_date"])[:10], team, str(row["athlete_id"]))] = (
            tuple(float(row[name]) for name in SOURCE), game_score(row), str(row["athlete_display_name"]))
    return out


def load(data_dir: Path, last_season: int, tell: Callable[[str], None] = print) -> tuple[Data, list, dict]:
    """The boxes of 2018-19 to ``last_season`` and the game list. No file of a later season is opened."""
    from .player_props_data import closed_games, current_games, load_matches
    from .q1_data import (
        _player_asset,
        _player_root,
        _read_player_manifest,
        _snapshot_path,
    )

    matches, coverage = load_matches(data_dir, last_season, prospective=last_season > 2026)
    games = closed_games(data_dir, last_season) + (current_games(data_dir) if last_season > 2026 else [])
    root, raw = _player_root(data_dir), {}
    for season in coverage:
        digest = _read_player_manifest(root, season)["asset"]["sha256"]
        raw |= read_extra(_snapshot_path(root, digest, _player_asset(season)))
    extra, names = {}, {}
    for m in matches:
        for team, box in m.boxes.items():
            for p in box.players:
                rates, score, name = raw[(m.day.isoformat(), team, p.athlete)]
                extra[(m.game_id, team, p.athlete)] = rates, score
                names[p.athlete] = name
    tell(f"Boxes to {last_season}: {len(matches)} games")
    scores = {g.game_id: (g.home_score, g.away_score, bool(g.neutral_site)) for g in games}
    return assemble(matches, scores, extra, names), games, coverage


__all__ = ["Data", "Fixture", "PlayerGame", "TeamGame", "Walk", "assemble", "load", "walk"]
