"""The fictional file behind Season in View of the Demo: an invented league, simulated with the production code.

The team names are real abbreviations; every strength, result and chance is drawn at random. The end of the season is
not in it, because the Demo stands in the middle of one.
"""

from datetime import date, datetime, timedelta
from functools import cache
from itertools import permutations
from math import inf
from pathlib import Path

import numpy as np

from .. import season_store
from ..data import Game
from ..season_view import Planned, day_body
from ..team_strength import TEAMS

SEASON, OPENING = 2026, date(2025, 10, 21)
SEED, SIMULATIONS, EVERY = 23, 300, 9  # A small simulation of every ninth day keeps the Demo quick.


def _league(until: date) -> tuple[list[Game], list[Planned]]:
    """Every team meets 24 others three times and five of them twice, 82 games in all, on invented dates and with invented
    results before ``until``."""
    rng = np.random.default_rng(SEED)
    strength = dict(zip(TEAMS, rng.normal(0, 4, len(TEAMS)), strict=True))
    met = {pair: 1 for pair in permutations(TEAMS, 2)}  # 58 games of each team, once at home and once away.
    for step in range(1, 13):  # And 24 more, twelve at home and twelve away.
        for place, team in enumerate(TEAMS):
            met[team, TEAMS[(place + step) % len(TEAMS)]] += 1
    games = [pair for pair, count in met.items() for _ in range(count)]
    rng.shuffle(games)
    days, busy, day = [], set(), OPENING
    left = [tuple(map(str, pair)) for pair in games]
    while left:
        busy, rest = set(), []
        for home, away in left:
            if len(busy) < 16 and not {home, away} & busy:
                busy |= {home, away}
                days.append((day, home, away))
            else:
                rest.append((home, away))
        left, day = rest, day + timedelta(days=2 if day.toordinal() % 7 == 3 else 1)
    played, planned = [], []
    for number, (day, home, away) in enumerate(days):
        name = f"DEMO-{number:04d}"
        planned.append(Planned(name, SEASON, day, home, away))
        if day < until:
            margin = round(rng.normal(strength[home] - strength[away] + 2.5, 12)) or 1
            total = round(rng.normal(228, 18) / 2) * 2 + margin % 2
            played.append(Game(name, SEASON, day, home, away, (total + margin) // 2, (total - margin) // 2, False, "regular"))
    return played, planned


@cache
def _bodies(last: date) -> tuple[tuple[date, dict], ...]:
    """The saves of the season. Only the last one has the games of its evening worked out: that is most of the time."""
    played, planned = _league(last)
    days = [last - timedelta(days=EVERY * step) for step in reversed(range((last - OPENING).days // EVERY))]
    found = []
    for day in days:
        body = day_body(played, planned, SEASON, day, simulations=SIMULATIONS, swing_simulations=SIMULATIONS,
                        deadline=inf if day == last else 0.0)
        found.append((day, body if day == last else {**body, "tonight_games": 0}))
    return tuple(found)


def write(data_dir: Path, now: datetime) -> None:
    season_store.create(season_store.store_path(data_dir), [
        (season_store.DAY, season_store.day_key(SEASON, day), now - timedelta(days=(now.date() - day).days), body)
        for day, body in _bodies(now.date())])
