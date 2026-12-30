"""The parts of an M5b forecast, saved by the Daily Update for "Why this forecast".

M5b is linear: the points of a team are the level of the league, half the home advantage, its attack less the other
team's defence, and the effects of the schedule. Its strengths come out of all games so far, so the parts can only be
worked out where those games are at hand, and they are saved once per stored forecast. A forecast whose parts do not add
up to its stored points gets none; "Why this forecast" then keeps M5b in one piece.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from datetime import date
from pathlib import Path

import numpy as np

from .data import Game
from .forecast_parts import DEFENCE, OFFENCE, REST, TOLERANCE
from .members import STRENGTH_MEMBER
from .strength_member import FACT_KEYS, StrengthMember
from .team_strength import HOME, INDEX, LEVEL, N, run_filter, schedule_facts, slates


def m5b_rows(journal: Path, day: date) -> list[dict]:
    """The stored M5b forecasts of a date. Only reads."""
    if not journal.is_file():
        return []
    with closing(sqlite3.connect(f"{journal.resolve().as_uri()}?mode=ro", uri=True, timeout=10)) as connection:
        rows = connection.execute("SELECT payload FROM forecasts WHERE json_extract(payload, '$.game_date') = ? "
                                  "AND json_extract(payload, '$.variant') = ?", (day.isoformat(), STRENGTH_MEMBER))
        return [json.loads(row[0]) for row in rows]


def state_of(member: StrengthMember, history: Sequence[Game], season: int, day: date) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The strengths before ``day``, the effects of the schedule facts, and the average facts of a team this season."""
    fitted = member.season_fit(season)
    known = [game for game in history if game.season_end_year <= season and game.game_date < day]
    facts, final = schedule_facts(known), {}
    effects = np.asarray(fitted.effects)
    run_filter(fitted.parameters, slates(known, facts), effects, season, final)
    if final["last"].season != season:
        raise ValueError("The season has no finished game yet")
    own = [facts[game.game_id] for game in known if game.season_end_year == season and game.stage == "regular"]
    return final["mean"], effects, np.mean(np.concatenate(own), axis=0)


def split(state: tuple[np.ndarray, np.ndarray, np.ndarray], home: str, away: str, facts: np.ndarray, *, neutral: bool = False) -> dict:
    """The parts of the margin and of the total against two average teams with an average schedule."""
    mean, effects, middle = state
    attack, defence = mean[:N] - mean[:N].mean(), mean[N:LEVEL] - mean[N:LEVEL].mean()
    base = 2 * (mean[LEVEL] + mean[:N].mean() - mean[N:LEVEL].mean())
    own, other = np.split(effects, 2)
    average = float((own + other) @ middle)
    points = [float(own @ facts[side] + other @ facts[1 - side]) for side in (0, 1)]
    h, a = INDEX[home], INDEX[away]
    return {"margin": {"start": 0.0 if neutral else float(mean[HOME]), OFFENCE: float(attack[h] - attack[a]),
                       DEFENCE: float(defence[h] - defence[a]), REST: points[0] - points[1]},
            "total": {"start": float(base + 2 * average), OFFENCE: float(attack[h] + attack[a]), DEFENCE: float(-defence[h] - defence[a]),
                      REST: points[0] + points[1] - 2 * average}}


def fits(parts: Mapping, row: Mapping) -> bool:
    home, away = row["projected_home_points"], row["projected_away_points"]
    return abs(sum(parts["margin"].values()) - (home - away)) <= TOLERANCE and abs(sum(parts["total"].values()) - (home + away)) <= TOLERANCE


def parts_of(rows: Sequence[Mapping], history: Sequence[Game], season: int, day: date) -> dict[str, dict]:
    """The parts of the stored M5b forecasts of ``day`` by forecast ID, only where they add up."""
    if not rows:
        return {}
    state = state_of(StrengthMember.packaged(), history, season, day)
    found = {}
    for row in rows:
        stored = row["raw_predictors"]
        facts = np.asarray([[float(stored[f"{side}.{name}"]) for name in FACT_KEYS] for side in ("home", "away")])
        parts = split(state, row["home_team_id"], row["away_team_id"], facts, neutral=bool(row.get("neutral_site")))
        if fits(parts, row):
            found[row["forecast_id"]] = parts
    return found
