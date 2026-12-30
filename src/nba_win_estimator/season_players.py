"""The players of this season by team, who changed teams, and what is known about a game before tipoff. No Streamlit.

Everything comes from the player box scores of earlier NBA dates (``CoreIndex``). Three uses: the player lists of the
Roster changes tab, the comparison of my roster changes with the box scores, and the facts behind Clean and Check, which
are saved before tipoff. Nothing here changes a forecast or a price.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from . import market_store, roster
from .current_data import utc_datetime
from .forecast_ledger import utc_text, write_csv
from .market_store import FACTS, IDENTITY, Change
from .player_status import LIST_SIZE, SIDES
from .q1_absence import CoreIndex

DAY = timedelta(days=1)
RECENT_GAMES = 10
PLAYERS_FILE = "season_players.csv"
PLAYERS_COLUMNS = (
    "athlete_id", "athlete_name", "team_id", "games", "minutes", "minutes_per_game", "last_played", "moved_from",
    "moved_on", "was_listed", "boxes_through",
)
AHEAD_FILE = "games_ahead.csv"  # The next NBA dates with games, from the season schedule.
AHEAD_COLUMNS = ("game_date", "games", "as_of_utc")
AHEAD_DATES = 14


@dataclass(frozen=True, slots=True)
class Move:
    """A player's first game for another team within one season."""

    athlete_id: str
    name: str
    old: str
    new: str
    day: date
    was_listed: bool  # One of the old team's eight after his last game there.


def _season_games(index: CoreIndex, athlete: str, season: int) -> list[tuple[date, str, str]]:
    return [item for item in index.appearances.get(athlete, ()) if index.boxes[item[1], item[2]].season_end_year == season]


def moves(index: CoreIndex, season: int) -> list[Move]:
    """Every change of team in a season, by the box scores."""
    found = []
    for athlete in index.appearances:
        games = _season_games(index, athlete, season)
        for (before, _, old), (day, _, new) in zip(games, games[1:], strict=False):
            if old != new:
                eight = {player.athlete_id for player in index.core(old, season, before + DAY, LIST_SIZE).players}
                found.append(Move(athlete, index.names.get(athlete, athlete), old, new, day, athlete in eight))
    return sorted(found, key=lambda move: (move.day, move.name))


def player_rows(index: CoreIndex, season: int, through: str, found: Iterable[Move]) -> list[dict]:
    """Everybody who played this season, with his present team, most minutes first in each team."""
    latest = {move.athlete_id: move for move in found}
    rows = []
    for athlete in index.appearances:
        games = _season_games(index, athlete, season)
        if not games:
            continue
        minutes = sum(index.boxes[game, team].minutes()[athlete] for _, game, team in games)
        move = latest.get(athlete)
        rows.append({
            "athlete_id": athlete, "athlete_name": index.names.get(athlete) or athlete, "team_id": games[-1][2],
            "games": len(games), "minutes": round(minutes, 1), "minutes_per_game": round(minutes / len(games), 1),
            "last_played": games[-1][0].isoformat(), "moved_from": move.old if move else "",
            "moved_on": move.day.isoformat() if move else "", "was_listed": "Yes" if move and move.was_listed else "",
            "boxes_through": through})
    return sorted(rows, key=lambda row: (row["team_id"], -row["minutes"], row["athlete_name"]))


def game_facts(index: CoreIndex, fixture: Mapping, found: Iterable[Move], through: str) -> dict:
    """How many games each team has played, and who joined or left its eight within its last ten games."""
    season, day = fixture["season_end_year"], date.fromisoformat(fixture["game_date"])
    found, sides = [move for move in found if move.day < day], {}
    for side in SIDES:
        team = fixture[f"{side}_team_id"]
        games = [box.game_date for box in index.team_games.get(team, ()) if box.season_end_year == season
                 and box.game_date < day]
        since = games[-RECENT_GAMES:][0] if games else day
        eight = {player.athlete_id for player in index.core(team, season, day, LIST_SIZE).players}
        sides[side] = {"games": len(games), "since": since.isoformat(),
                       "joined": [move.name for move in found if move.new == team and move.day >= since
                                  and move.athlete_id in eight],
                       "left": [move.name for move in found if move.old == team and move.day >= since and move.was_listed]}
    return {**{name: fixture[name] for name in IDENTITY}, "sides": sides, "boxes_through": through}


def appearances(index: CoreIndex, season: int) -> dict[str, list[tuple[date, str]]]:
    return {athlete: [(day, team) for day, _, team in _season_games(index, athlete, season)] for athlete in index.appearances}


def step(data_dir: Path, output: Path, index: CoreIndex, fixtures: Iterable[Mapping], *, season: int, through: str,
         today: date, now: datetime, known: Iterable[Mapping] = ()) -> dict:
    """Write the season's players, save the facts of the games ahead and end the entries of players who played.

    ``known`` holds the games of the journal, for their tipoffs. It never raises: a failure is one sentence under ``notes_error`` and changes nothing else.
    """
    try:
        found = moves(index, season)
        write_csv(output / PLAYERS_FILE, PLAYERS_COLUMNS, player_rows(index, season, through, found))
        path = market_store.store_path(data_dir)
        entries = market_store.read(path)
        tipoffs = {(row[f"{side}_team_id"], date.fromisoformat(row["game_date"])): utc_datetime(row["tipoff_utc"])
                   for row in known if row.get("tipoff_utc") for side in SIDES}
        changes, told = roster.played_since(entries, appearances(index, season), index.names, today, tipoffs)
        held = market_store.latest(entries, FACTS)
        for fixture in fixtures:
            key = market_store.game_key(fixture)
            changes.append(Change(FACTS, key, game_facts(index, fixture, found, through),
                                  held[key].revision if key in held else 0))
        market_store.save(path, changes, now=now)
        return {"roster_ended": told} if told else {}
    except (ValueError, KeyError, OSError) as error:
        return {"notes_error": f"The facts about the games ahead were not saved, so they count as Check. {error}"}


def ahead_rows(days: Iterable[date], today: date, now: datetime) -> list[dict]:
    """The next dates with games, today included, from the dates of the season schedule."""
    counts: dict[date, int] = {}
    for day in days:
        if day >= today:
            counts[day] = counts.get(day, 0) + 1
    return [{"game_date": day.isoformat(), "games": counts[day], "as_of_utc": utc_text(now)}
            for day in sorted(counts)[:AHEAD_DATES]]


def write_ahead(data_dir: Path, output: Path, season: int, *, today: date, now: datetime) -> None:
    """The next dates with games, for a day without any. A schedule that cannot be read leaves the last list."""
    from .v40_data import schedule_dates

    try:
        days = schedule_dates(data_dir, season)
    except (OSError, ValueError, KeyError):
        return
    write_csv(output / AHEAD_FILE, AHEAD_COLUMNS, ahead_rows(days, today, now))
