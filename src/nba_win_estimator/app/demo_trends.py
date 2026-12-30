"""The fictional season behind the team trends of the Demo: invented points, first quarters and forecast errors of all 30 teams.

The lines on that part of the page are those of the Demo journal. Nothing here is a real game, and it says nothing about a team.
"""

import random
from datetime import date, timedelta
from functools import cache

from ..team_trends import TEAMS, Miss, Played

SEED = 2027
FIRST, NIGHTS = date(2025, 10, 21), 88


@cache
def _strengths() -> dict[str, tuple[float, float]]:
    draw = random.Random(SEED)
    return {team: (draw.gauss(0, 4), draw.gauss(0, 4)) for team in TEAMS}


@cache
def played() -> list[Played]:
    """Seven invented games a night."""
    draw, found = random.Random(SEED + 1), []
    for night in range(NIGHTS):
        teams = draw.sample(TEAMS, 14)
        for home, away in zip(teams[::2], teams[1::2], strict=True):
            attack = _strengths()
            points = [round(draw.gauss(114 + attack[one][0] + attack[other][1] + extra, 11)) for one, other, extra in
                      ((home, away, 1.2), (away, home, -1.2))]
            if points[0] == points[1]:
                points[0] += 1
            quarters = [max(12, round(draw.gauss(value * 0.25, 4.5))) for value in points]
            found.append(Played(FIRST + timedelta(days=night), home, away, *points, *quarters, 5 if draw.random() < 0.06 else 4))
    return found


@cache
def misses() -> dict[str, Miss]:
    draw = random.Random(SEED + 2)
    found = {}
    for team in TEAMS:
        own, allowed = draw.gauss(0, 1.6), draw.gauss(0, 1.6)
        found[team] = Miss(draw.randint(17, 23), own + allowed, own, allowed)
    return found
