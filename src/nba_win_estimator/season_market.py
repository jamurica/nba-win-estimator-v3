"""The strength of a team from handicaps of the last 30 days (docs/SEASON_PROTOCOL.md, Stage 24B).

A handicap is written as the home margin it implies: +7.5 means that the home team gives 7.5 points. Nothing here reads a
result of a game.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date

import numpy as np

from .season_simulation import Season, Strengths
from .team_strength import INDEX, N

MARKET, MEAN = "market", "market_mean"
WINDOW_DAYS = 30
HALF_LIFE = 30.0
LEAST_GAMES = 5  # Handicaps of every team in the window; below it the present strength is used.


@dataclass(frozen=True, slots=True)
class Handicap:
    """One game with a handicap."""

    game_date: date
    home: str
    away: str
    margin: float
    neutral: bool = False


@dataclass(frozen=True, slots=True)
class Ratings:
    """Points better than the average team, and the home advantage that the handicaps hold."""

    points: np.ndarray
    home: float
    games: int


def window(handicaps: Iterable[Handicap], day: date) -> list[Handicap]:
    """The handicaps of the last 30 days: everything from ``day`` on is left out."""
    return [one for one in handicaps if 1 <= (day - one.game_date).days <= WINDOW_DAYS]


def counts(chosen: Iterable[Handicap]) -> np.ndarray:
    """Handicaps of every team."""
    found = np.zeros(N, dtype=int)
    for one in chosen:
        found[[INDEX[one.home], INDEX[one.away]]] += 1
    return found


def ratings(handicaps: Iterable[Handicap], day: date) -> Ratings | None:
    """Weighted least squares over the window; None while a team has fewer than five handicaps."""
    chosen = window(handicaps, day)
    if counts(chosen).min() < LEAST_GAMES:
        return None
    rows = np.zeros((len(chosen) + 1, N + 1))
    target = np.zeros(len(chosen) + 1)
    for place, one in enumerate(chosen):
        weight = 0.5 ** ((day - one.game_date).days / HALF_LIFE / 2)  # Its square is the weight of the game.
        rows[place, INDEX[one.home]], rows[place, INDEX[one.away]] = weight, -weight
        rows[place, N] = 0.0 if one.neutral else weight
        target[place] = weight * one.margin
    rows[-1, :N] = 1.0  # The strengths sum to zero; no game says anything about their sum.
    found = np.linalg.lstsq(rows, target, rcond=None)[0]
    return Ratings(found[:N], float(found[N]), len(chosen))


def strength(found: Ratings, error: float, weekly: float, sigma: float) -> Strengths:
    """A strength to simulate with: ``error`` and ``weekly`` in points, ``sigma`` of a margin around its handicap."""
    from scipy.special import ndtr

    def draws(rng: np.random.Generator, n: int) -> tuple[np.ndarray, np.ndarray]:
        return found.points + error * rng.standard_normal((n, N)), np.full(n, found.home)

    return Strengths(MARKET, draws, weekly, lambda x: ndtr(x / sigma), {})


def halves(first: Season, second: Season) -> Season:
    """The mean of two strengths: half of the simulated seasons of each."""
    from .season_rules import Postseason, Table

    half = len(first.wins) // 2

    def both(one: np.ndarray, other: np.ndarray) -> np.ndarray:
        return np.concatenate([one[:half], other[:half]])

    def sides(one: dict, other: dict) -> dict:
        return {side: both(one[side], other[side]) for side in one}

    table = post = None
    if first.table is not None:
        table = Table(*(both(getattr(first.table, name), getattr(second.table, name)) for name in Table.__dataclass_fields__))
    if first.post is not None:
        parts = {name: (getattr(first.post, name), getattr(second.post, name)) for name in Postseason.__dataclass_fields__}
        post = Postseason(**{name: sides(*pair) if isinstance(pair[0], dict) else both(*pair) for name, pair in parts.items()})
    return Season(both(first.wins, second.wins), both(first.home_won, second.home_won), table, post)


def sigma_of(margins: Sequence[float], handicaps: Sequence[float]) -> float:
    """The root mean square of the real margins around their handicaps."""
    return float(np.sqrt(np.mean((np.asarray(margins, dtype=float) - np.asarray(handicaps, dtype=float)) ** 2)))
