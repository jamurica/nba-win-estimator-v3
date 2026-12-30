"""Simulations of the rest of a season: uncertain team strengths, the remaining games, places, play-in and bracket.

docs/SEASON_PROTOCOL.md defines the three strengths and says which one the page uses. A strength is drawn anew in every
simulation and moves from week to week, so a simulated season is as unsure as the strengths are.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date

import numpy as np

from .features import EloConfig, _ordered, _PregameState
from .season_rules import Known, Postseason, Table, postseason, standings
from .team_strength import (
    HOME,
    INDEX,
    LEVEL,
    TEAMS,
    Fit,
    N,
    run_filter,
    schedule_facts,
    slates,
)

SIMULATIONS = 10_000
WEEK = 7
BASELINE, ELO, STRENGTH = "baseline", "elo", "m5b"
ELO_SCALE = math.log(10) / 400
RANGE = (0.10, 0.90)


@dataclass(frozen=True, slots=True)
class Remaining:
    """The games still to play, in date order: home and away positions, weeks from today and a neutral site."""

    ids: tuple[str, ...]
    home: np.ndarray
    away: np.ndarray
    week: np.ndarray
    neutral: np.ndarray

    @classmethod
    def of(cls, games: Iterable, day: date) -> Remaining:
        chosen = sorted(games, key=lambda g: (g.game_date, g.game_id))
        return cls(tuple(g.game_id for g in chosen), np.asarray([INDEX[g.home_team_id] for g in chosen], dtype=int),
                   np.asarray([INDEX[g.away_team_id] for g in chosen], dtype=int),
                   np.asarray([(g.game_date - day).days // WEEK for g in chosen], dtype=int),
                   np.asarray([bool(g.neutral_site) for g in chosen], dtype=bool))


@dataclass(frozen=True, slots=True)
class Strengths:
    """Strengths today as a normal distribution or as drawn values, the weekly move and the chance of a home win.

    ``draws(rng, n)`` gives (n, 30) strengths and (n,) home advantages on one scale. The chance of a home win is
    ``link(strength of the home team − strength of the visitor + home advantage + effect of the schedule)``.
    """

    name: str
    draws: object
    weekly: float
    link: object
    effects: Mapping[str, float]


def _logistic(x: np.ndarray) -> np.ndarray:
    return 1 / (1 + np.exp(-x))


def record(games: Iterable, season: int) -> np.ndarray:
    """``wins[i, j]`` of the regular season so far."""
    wins = np.zeros((N, N), dtype=int)
    for game in games:
        if game.season_end_year == season and game.stage == "regular":
            home, away = INDEX[game.home_team_id], INDEX[game.away_team_id]
            wins[(home, away) if game.home_score > game.away_score else (away, home)] += 1
    return wins


def baseline(wins: np.ndarray, games: float, home_share: float) -> Strengths:
    """The share of wins, shrunk toward 50% by ``games`` games of a .500 team."""
    won, lost = wins.sum(axis=1), wins.sum(axis=0)
    edge = math.log(home_share / (1 - home_share))

    def draws(rng: np.random.Generator, n: int) -> tuple[np.ndarray, np.ndarray]:
        share = np.clip(rng.beta(won + games / 2, lost + games / 2, size=(n, N)), 1e-9, 1 - 1e-9)
        return np.log(share / (1 - share)), np.full(n, edge)

    return Strengths(BASELINE, draws, 0.0, _logistic, {})


def elo_ratings(history: Iterable, season: int, config: EloConfig = EloConfig()) -> np.ndarray:
    """The Elo of every team after the last game of ``history``, carried into ``season``."""
    from itertools import groupby

    state = _PregameState(config)
    for _, group in groupby(_ordered(history), key=lambda game: game.game_date):
        state.replay_day(list(group))
    state.enter_season(season)
    return np.asarray([state.ratings.get(team, config.initial_rating) for team in TEAMS])


def elo(ratings: np.ndarray, error: float, weekly: float, config: EloConfig = EloConfig()) -> Strengths:
    def draws(rng: np.random.Generator, n: int) -> tuple[np.ndarray, np.ndarray]:
        return (ratings + error * rng.standard_normal((n, N))) * ELO_SCALE, np.full(n, config.home_advantage * ELO_SCALE)

    return Strengths(ELO, draws, weekly * ELO_SCALE, _logistic, {})


def strength(history: Sequence, future: Sequence, season: int, day: date, fitted: Fit, scale: float = 1.0) -> Strengths:
    """The Kalman filter's state on ``day`` with its covariance, and the effects of the schedule of ``future``.

    ``future`` gives dates, teams and venues only; its scores are never read.
    """
    from scipy.special import ndtr

    known = [g for g in history if g.season_end_year <= season and g.game_date < day]
    calendar = schedule_facts([*known, *future])
    state: dict = {}
    run_filter(fitted.parameters, slates(known, calendar), np.asarray(fitted.effects), final=state)
    mean, covariance, last = state["mean"].copy(), state["covariance"].copy(), state["last"]
    if last.season < season:
        mean *= state["shrink"]
        covariance = covariance * np.outer(state["shrink"], state["shrink"]) + np.diag(state["yearly"])
    else:
        covariance = covariance + np.diag(state["daily"] * (day.toordinal() - last.day))
    view = np.zeros((N + 1, len(mean)))  # A team's strength in the margin is attack + defence; the last row is home.
    view[np.arange(N), np.arange(N)] = view[np.arange(N), N + np.arange(N)] = 1.0
    view[N, HOME] = 1.0
    centre, spread = view @ mean, scale * view @ covariance @ view.T
    root = np.linalg.cholesky(spread + 1e-9 * np.eye(N + 1))
    p = fitted.parameters
    noise = math.sqrt(2 * p["sigma"] ** 2 * (1 - p["r"]))
    half = len(fitted.effects) // 2
    own, other = np.asarray(fitted.effects[:half]), np.asarray(fitted.effects[half:])
    effects = {}
    for game in future:
        x = calendar[game.game_id]
        effects[game.game_id] = float((x[0] - x[1]) @ own + (x[1] - x[0]) @ other)
    assert LEVEL < HOME

    def draws(rng: np.random.Generator, n: int) -> tuple[np.ndarray, np.ndarray]:
        found = centre + rng.standard_normal((n, N + 1)) @ root.T
        return found[:, :N], found[:, N]

    weekly = math.sqrt(WEEK * (p["day_attack"] ** 2 + p["day_defence"] ** 2))
    return Strengths(STRENGTH, draws, weekly, lambda x: ndtr(x / noise), effects)


@dataclass(frozen=True, slots=True)
class Season:
    """What the simulations gave: wins against each opponent, places and, when asked for, the postseason."""

    wins: np.ndarray  # (simulations, 30, 30)
    home_won: np.ndarray  # (simulations, remaining games)
    table: Table | None = None
    post: Postseason | None = None

    @property
    def won(self) -> np.ndarray:
        return self.wins.sum(axis=2)


def simulate(strengths: Strengths, wins: np.ndarray, remaining: Remaining, rng: np.random.Generator, *,
             simulations: int = SIMULATIONS, places: bool = True, known: Known | None = None,
             points: np.ndarray | None = None) -> Season:
    """Play the remaining games ``simulations`` times.

    ``points`` is the real point difference; it decides ties only when no game remains, because a simulated game has no
    score.
    """
    level, home_edge = strengths.draws(rng, simulations)
    level = level.copy()
    total = np.broadcast_to(wins, (simulations, N, N)).astype(np.int16)
    home_won = np.empty((simulations, len(remaining.ids)), dtype=bool)
    week = 0
    for number, game_id in enumerate(remaining.ids):
        while week < remaining.week[number]:
            level += strengths.weekly * rng.standard_normal(level.shape)
            week += 1
        home, away = remaining.home[number], remaining.away[number]
        x = level[:, home] - level[:, away] + strengths.effects.get(game_id, 0.0)
        if not remaining.neutral[number]:
            x = x + home_edge
        won = rng.random(simulations) < strengths.link(x)
        home_won[:, number] = won
        total[:, home, away] += won
        total[:, away, home] += ~won
    if not places:
        return Season(total, home_won)
    table = standings(total, rng, points if not len(remaining.ids) else None)
    rows = np.arange(simulations)

    def chance(home: np.ndarray, away: np.ndarray) -> np.ndarray:
        return strengths.link(level[rows, home] - level[rows, away] + home_edge)

    return Season(total, home_won, table, postseason(table, total, chance, rng, known))


def quantile_range(values: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The 10% and 90% quantiles over the simulations, as whole numbers that were really simulated."""
    low, high = np.quantile(values, RANGE, axis=0, method="inverted_cdf")
    return low.astype(int), high.astype(int)
