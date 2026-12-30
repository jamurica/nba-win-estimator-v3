"""How the games of each team went against the lines, without lines, and against our own forecast. Information only.

Nothing here enters a forecast, a price or a strategy. A line is my last valid one before tipoff; where I have none, the
closing line of the reference bookmaker that Daily Update fetched, always counted apart. The season's points come from the
schedule file of the last download, whose quarter scores have to add up to the final score.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from math import comb
from pathlib import Path

from .closing_lines import MANUAL_SOURCE, latest_closing
from .current_data import CALENDARS
from .teams import TEAM_IDS

MINE, REFERENCE = "mine", "reference"
FULL, Q1_TOTAL, Q1_TEAM = "full", "q1_total", "q1_team"
MARKETS = {FULL: "Full game", Q1_TOTAL: "Q1 total", Q1_TEAM: "Own Q1 line"}
RECENT = 10
MINIMUM = 10  # Below this many games with a line there are counts only.
ALL, HOME, AWAY = "all", "home", "away"


# --- The points of a season -------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Played:
    """A finished regular-season game with its first quarter and the number of periods, when they are known."""

    day: date
    home: str
    away: str
    home_points: int
    away_points: int
    home_q1: int | None = None
    away_q1: int | None = None
    periods: int | None = None

    @property
    def overtimes(self) -> int | None:
        return None if self.periods is None else self.periods - 4


def season_games(data_dir: Path, season: int) -> list[Played]:
    """The finished games of the schedule file; empty when it is not in the local data."""
    from . import v40_data as source
    from .q1_data import _period_values

    root = data_dir / "v40"
    try:
        asset = source._read_manifest(root, season)["assets"]["schedule"]
        source._bytes(root, asset, "schedule", season)
        rows = source._schedules(source._snapshot_path(root, asset["sha256"], source._asset_name("schedule", season)), season)
    except (OSError, ValueError, KeyError):
        return []
    calendar, found = CALENDARS[season], []
    for row in rows.values():
        home, away, day = source.ESPN_TEAMS.get(row["home_id"]), source.ESPN_TEAMS.get(row["away_id"]), row["game_date"]
        if row["status_type_completed"] is not True or not (home and away and isinstance(day, date)) \
                or not calendar.opening_day <= day <= calendar.regular_end or day == calendar.cup_final:
            continue
        scores, period = (row["home_score"], row["away_score"]), row["status_period"]
        if any(type(value) not in (int, float) or value != int(value) or value <= 0 for value in scores):
            continue
        scores = tuple(map(int, scores))
        quarters: tuple = (None, None, None)
        if type(period) in (int, float) and 4 <= period <= 12 and period == int(period) and all(
                source._verify_linescores(row.get(f"{side}_linescores"), int(period), score)
                for side, score in zip((HOME, AWAY), scores, strict=True)):
            quarters = (*(_period_values(row[f"{side}_linescores"])[0] for side in (HOME, AWAY)), int(period))
        found.append(Played(day, home, away, *scores, *quarters))
    return sorted(found, key=lambda game: (game.day, game.home))


def played_from(queue: Iterable[Mapping], q1_results: Iterable[Mapping]) -> list[Played]:
    """The finished games of the exports, for a computer without the schedule file. They do not say how long a game was."""
    quarters = {row["fixture_id"]: (int(float(row["home_q1"])), int(float(row["away_q1"]))) for row in q1_results
                if row.get("home_q1") not in (None, "") and row.get("away_q1") not in (None, "")}
    return sorted((Played(date.fromisoformat(row["game_date"]), row["home_team_id"], row["away_team_id"],
                          int(float(row["actual_home_score"])), int(float(row["actual_away_score"])),
                          *quarters.get(row["fixture_id"], (None, None))) for row in queue
                   if row.get("actual_home_score") not in (None, "") and row.get("actual_away_score") not in (None, "")),
                  key=lambda game: (game.day, game.home))


@dataclass(frozen=True, slots=True)
class Averages:
    """What a team scored and allowed per game, overtime included; the first quarter over the games that have it."""

    games: int
    scored: float
    allowed: float
    q1_games: int
    q1: float | None
    q1_allowed: float | None
    q1_share: float | None  # Of its own points, over the games with a known first quarter.

    @property
    def total(self) -> float:
        return self.scored + self.allowed

    @property
    def q1_total(self) -> float | None:
        return None if self.q1 is None else self.q1 + self.q1_allowed


def averages(games: Iterable[Played], team: str | None = None, place: str = ALL) -> Averages | None:
    """One team, or the league without ``team``: every game then counts once for each side, or once for one place."""
    rows = []
    for game in games:
        home = (game.home_points, game.away_points, game.home_q1, game.away_q1)
        away = (game.away_points, game.home_points, game.away_q1, game.home_q1)
        rows += [home] if place != AWAY and team in (None, game.home) else []
        rows += [away] if place != HOME and team in (None, game.away) else []
    if not rows:
        return None
    known = [row for row in rows if row[2] is not None]
    n, q = len(rows), len(known)
    return Averages(n, sum(row[0] for row in rows) / n, sum(row[1] for row in rows) / n, q,
                    sum(row[2] for row in known) / q if q else None, sum(row[3] for row in known) / q if q else None,
                    sum(row[2] for row in known) / sum(row[0] for row in known) if q else None)


# --- Against the lines -------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Lined:
    """A settled line of one game: the full-game total, the Q1 total or the Q1 points of one team."""

    game_date: str
    fixture_id: str
    home: str
    away: str
    market: str  # "full", "q1_total", "q1_home" or "q1_away".
    line: float
    points: float
    source: str = MINE

    @property
    def distance(self) -> float:
        return self.points - self.line


CLOSING_NAMES = {"total": FULL, "q1_total": Q1_TOTAL, "q1_home": "q1_home", "q1_away": "q1_away"}


def with_reference(mine: Iterable[Lined], closings: Iterable[Mapping], points: Mapping[tuple[str, str], float]) -> list[Lined]:
    """My lines, and the fetched closing line of every finished game and market where I have none. ``points`` is by fixture and
    market. A closing line that I typed myself belongs to my line, so it never stands in for one."""
    found = list(mine)
    held = {(row.fixture_id, row.market) for row in found}
    for (fixture_id, name), row in latest_closing(closings).items():
        market = CLOSING_NAMES.get(name)
        if market and row.get("source") != MANUAL_SOURCE and (fixture_id, market) not in held and (fixture_id, market) in points:
            found.append(Lined(row["game_date"], fixture_id, row["home_team_id"], row["away_team_id"], market, float(row["line"]),
                               points[fixture_id, market], REFERENCE))
    return sorted(found, key=lambda row: (row.game_date, row.fixture_id, row.market))


def closing_rows(journal: Path) -> list[dict]:
    """Every stored closing line; empty for a journal from before closing lines existed."""
    return _payloads(journal, "SELECT payload FROM closing_lines ORDER BY recorded_at, fixture_id, market, revision")


def of_team(rows: Iterable[Lined], team: str, market: str) -> list[Lined]:
    """The lines of one team in time order. Its own Q1 line is the one of the side it played on, never the opponent's."""
    if market == Q1_TEAM:
        return [row for row in rows if (row.market, team) in (("q1_home", row.home), ("q1_away", row.away))]
    return [row for row in rows if row.market == market and team in (row.home, row.away)]


@dataclass(frozen=True, slots=True)
class Record:
    """Over, under and push of some lines, and how far the points were from the line on average."""

    over: int = 0
    under: int = 0
    push: int = 0
    distance: float | None = None
    reference: int = 0  # How many of them are closing lines of the reference bookmaker.

    @property
    def games(self) -> int:
        return self.over + self.under + self.push

    @property
    def mine(self) -> int:
        return self.games - self.reference

    @property
    def enough(self) -> bool:
        return self.games >= MINIMUM

    @property
    def over_share(self) -> float | None:
        """Of the decided ones; None below ten games with a line."""
        return self.over / (self.over + self.under) if self.enough and self.over + self.under else None

    @property
    def luck(self) -> float | None:
        """How often at least this many fall on one side when both are equally likely; None below ten games."""
        return by_luck(max(self.over, self.under), self.over + self.under) if self.enough and self.over + self.under else None


def record(rows: Sequence[Lined]) -> Record:
    if not rows:
        return Record()
    return Record(sum(row.distance > 0 for row in rows), sum(row.distance < 0 for row in rows), sum(row.distance == 0 for row in rows),
                  sum(row.distance for row in rows) / len(rows), sum(row.source == REFERENCE for row in rows))


def by_luck(most: int, games: int) -> float:
    """The chance of ``most`` or more of ``games`` on one side, whichever it is, when every game is a coin toss."""
    if 2 * most <= games:
        return 1.0
    return 2 * sum(comb(games, k) for k in range(most, games + 1)) / 2 ** games


# --- Our own forecast ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Miss:
    """Real less forecast, on average, in the games of one team."""

    games: int
    total: float
    own: float  # The points of the team itself.
    allowed: float

    @property
    def enough(self) -> bool:
        return self.games >= MINIMUM


def forecasts(journal: Path) -> list[dict]:
    """The ensemble's last forecast of each game that was made before its tipoff."""
    rows = _payloads(journal, "SELECT payload FROM (SELECT payload, ROW_NUMBER() OVER (PARTITION BY fixture_id ORDER BY generated_at DESC, "
                              "forecast_id) AS place FROM forecasts WHERE json_extract(payload, '$.variant') = 'ensemble' "
                              "AND generated_at < tipoff) WHERE place = 1")
    names = ("fixture_id", "game_date", "home_team_id", "away_team_id", "projected_home_points", "projected_away_points")
    return [{name: row.get(name) for name in names} for row in rows]


def misses(rows: Iterable[Mapping], finals: Mapping[str, tuple[int, int]], season_start: str = "") -> dict[str, Miss]:
    """By team; ``finals`` has the home and away score of each finished game."""
    found: dict[str, list[tuple[float, float]]] = {}
    for row in rows:
        final = finals.get(row["fixture_id"])
        if final is None or row["projected_home_points"] is None or row["game_date"] < season_start:
            continue
        home, away = final[0] - row["projected_home_points"], final[1] - row["projected_away_points"]
        found.setdefault(row["home_team_id"], []).append((home, away))
        found.setdefault(row["away_team_id"], []).append((away, home))
    return {team: Miss(len(rows), sum(own + other for own, other in rows) / len(rows), sum(own for own, _ in rows) / len(rows),
                       sum(other for _, other in rows) / len(rows)) for team, rows in found.items()}


def _payloads(journal: Path, query: str) -> list[dict]:
    if not journal.is_file():
        return []
    try:
        with closing(sqlite3.connect(f"{journal.resolve().as_uri()}?mode=ro", uri=True, timeout=10)) as connection:
            return [json.loads(row[0]) for row in connection.execute(query)]
    except sqlite3.OperationalError as error:
        if "no such table" in str(error):
            return []
        raise


# --- Does a streak go on? -------------------------------------------------------------------------------------------------


def streak_check(games: Iterable[tuple[int, date, str, str, float, float]], most: int = 7, last: int = RECENT) -> dict:
    """What a team did after at least ``most`` overs, or unders, in its last ten games of the season against the line.

    A game is season, day, home, away, total points and line. A push takes a place among the ten and settles nothing.
    ``followed`` bets the side of the streak in every team's next game, so one game can be there for both teams.
    """
    seen: dict[tuple[int, str], list[int]] = {}
    after = {1: [0, 0], -1: [0, 0]}  # By side: the next game went the same way, and decided next games.
    team_games = streaks = 0
    for season, _, home, away, points, line in sorted(games, key=lambda row: (row[1], row[2])):
        way = (points > line) - (points < line)
        for team in (home, away):
            before = seen.setdefault((season, team), [])
            recent = before[-last:]
            if len(recent) == last:
                team_games += 1
                side = 1 if recent.count(1) >= most else -1 if recent.count(-1) >= most else 0
                streaks += side != 0
                if side and way:
                    after[side][0] += way == side
                    after[side][1] += 1
            before.append(way)
    followed, decided = after[1][0] + after[-1][0], after[1][1] + after[-1][1]
    return {"team_games": team_games, "streak_share": streaks / team_games if team_games else None,
            "over_after_overs": after[1][0] / after[1][1] if after[1][1] else None, "after_overs": after[1][1],
            "under_after_unders": after[-1][0] / after[-1][1] if after[-1][1] else None, "after_unders": after[-1][1],
            "followed": followed / decided if decided else None, "decided": decided}


TEAMS = tuple(sorted(TEAM_IDS))
