"""Fictional players, their statuses and whether they played, for the Demo.

Tonight's games show both rules: in one of them an uncertain core player leaves two lineups open, in the other a
player may play his first game after a long absence. The records of the season before are drawn at random.
"""

import random
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta

from ..forecast_ledger import FIXTURE_KEYS, LedgerSnapshot
from ..player_status import (
    AVAILABLE,
    CORE,
    LIST_SIZE,
    LONG_ABSENCE,
    OUT,
    ROTATION,
    UNCERTAIN,
    clean_players,
    status_rows,
)
from ..q1_absence import CORE_SIZE

SEED = 18
FIRST_STATUSES = "2025-12-01"  # The first date with player statuses in the fictional season.
AWAY_SINCE = {"DAL": 24}  # The missed games of a long absence, by team.
MISSED_LAST = {("DEN", 8): 2, ("DEN", 4): 1, ("MIA", 7): 4}  # Games in a row missed so far, by team and place.
# Tonight's exceptions by fixture and side: the place in the team's list and the status.
TYPED = {
    "SYNTH-03": {"home": {1: OUT, 3: OUT}, "away": {9: UNCERTAIN}},
    "SYNTH-04": {"home": {2: OUT}, "away": {2: UNCERTAIN, 7: OUT}},
}


def name(team: str, place: int) -> str:
    return f"Demo player {team}-{place}"


def players(team: str) -> list[dict]:
    """The list of one team as the player-list export holds it: the eight by minutes, then a long absence."""
    rows = [{"rank": place, "athlete_id": f"demo-{team}-{place}", "athlete_name": name(team, place),
             "player_group": CORE if place <= CORE_SIZE else ROTATION, "window_minutes": 340 - place * 20,
             "window_games": 10 - MISSED_LAST.get((team, place), 0), "core_source": "current", "missed_last": MISSED_LAST.get((team, place))} for place in range(1, LIST_SIZE + 1)]
    if team in AWAY_SINCE:
        rows.append({"rank": LIST_SIZE + 1, "athlete_id": f"demo-{team}-9", "athlete_name": name(team, 9),
                     "player_group": LONG_ABSENCE, "missed_games": AWAY_SINCE[team], "first_missed": "2025-11-21", "minutes_before": 31.4,
                     "core_source": "current"})
    return rows


def typed(fixture: str, side: str, team: str) -> list[dict]:
    """The statuses of one team of tonight, as the Inputs page saves them."""
    chosen = TYPED[fixture][side]
    return clean_players([{**player, "status": chosen.get(player["rank"], OUT if player["player_group"] == LONG_ABSENCE
                                                          else AVAILABLE)} for player in players(team)], side)


def stored(fixture: Mapping, recorded: datetime) -> list[dict]:
    """Tonight's statuses in the shape the import stores them."""
    empty = LedgerSnapshot([], [], [], [])
    return status_rows(empty, fixture, {side: typed(fixture["fixture_id"], side, fixture[f"{side}_team_id"])
                                        for side in ("home", "away")}, recorded_at=recorded,
                       typed_at=(recorded - timedelta(minutes=2)).isoformat(), late=False)


def season(games: Sequence[Mapping]) -> tuple[dict[str, dict], list[dict], list[dict]]:
    """Statuses of a fictional season: the case players by fixture, the stored statuses and the appearances."""
    draw = random.Random(SEED)
    cases, statuses, appearances = {}, [], []
    for number, game in enumerate(games):
        if game["game_date"] < FIRST_STATUSES:
            continue
        found: list[tuple[str, int, str, str, int | None]] = []
        if number % 5 == 1:
            found.append(("away", draw.randint(1, CORE_SIZE), CORE, UNCERTAIN, None))
        if number % 7 == 3:
            found.append(("home", draw.randint(CORE_SIZE + 1, LIST_SIZE), ROTATION, UNCERTAIN, None))
        if number % 30 == 4:
            found.append(("home", 9, LONG_ABSENCE, AVAILABLE, draw.randint(10, 40)))
        for side, place, group, status, missed in found:
            team = game[f"{side}_team_id"]
            player = {"athlete_id": f"demo-{team}-{place}", "athlete_name": name(team, place)}
            identity = {**{key: game[key] for key in FIXTURE_KEYS}, "side": side, "team_id": team, **player}
            statuses.append({**identity, "player_group": group, "status": status, "clicked": True,
                             "missed_games": missed, "returned_on": None, "source": "typed",
                             "typed_at_utc": game["recorded"], "recorded_at_utc": game["recorded"], "late": False})
            appeared = draw.random() < 0.6
            appearances.append({**identity, "appeared": appeared,
                                "minutes": float(draw.randint(8, 36)) if appeared else None, "listed_in_box": True,
                                "source": "player box score"})
            if group == CORE:
                cases[game["fixture_id"]] = {side: {"uncertain": [player], "out": 0}}
            elif group == LONG_ABSENCE:
                cases.setdefault(game["fixture_id"], {})[side] = {
                    "returning": [{**player, "missed_games": missed, "status": status}]}
    return cases, statuses, appearances
