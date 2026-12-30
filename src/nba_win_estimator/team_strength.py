"""M5: a dynamic team-strength model of scores (Stage 11, Part A). Research only, see docs/TEAM_STRENGTH_PROTOCOL.md.

A Kalman filter tracks an attack and a defence strength per team, the league scoring level and the home advantage.
All games of a date are forecast from the state before that date; only then does the date update the state. M5b adds
effects of schedule facts known before the game. The parameters of season s are fitted on seasons before s.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from itertools import groupby
from zoneinfo import ZoneInfo

import numpy as np

from .teams import TEAM_IDS

TEAMS = tuple(sorted(TEAM_IDS))
INDEX = {team: position for position, team in enumerate(TEAMS)}
N = len(TEAMS)
LEVEL, HOME = 2 * N, 2 * N + 1
STATES = 2 * N + 2
LEVEL_START, HOME_START = (110.0, 10.0), (2.5, 2.0)  # mean, standard deviation
Z80 = 1.2815515655446004

NAMES = ("sigma", "r", "day_attack", "day_defence", "day_level", "year_attack", "year_defence", "year_level",
         "year_home", "phi")
START = {"sigma": 11.0, "r": 0.3, "day_attack": 0.15, "day_defence": 0.15, "day_level": 0.10, "year_attack": 2.5,
         "year_defence": 2.5, "year_level": 1.5, "year_home": 0.5, "phi": 0.7}
BOUNDS = {"sigma": (5.0, 20.0), "r": (-0.9, 0.9), "day_attack": (0.001, 1.0), "day_defence": (0.001, 1.0),
          "day_level": (0.001, 1.0), "year_attack": (0.01, 10.0), "year_defence": (0.01, 10.0),
          "year_level": (0.01, 10.0), "year_home": (0.01, 10.0), "phi": (0.05, 0.98)}
STEP = 1e-4

FACTS = ("No rest", "Long rest", "Games in 7 days", "Travel", "Time zones", "Visitor at altitude")
ALTITUDE = ("DEN", "UTA")
_EAST, _CENTRAL, _MOUNTAIN, _PACIFIC = ("America/New_York", "America/Chicago", "America/Denver",
                                        "America/Los_Angeles")
CITIES = {
    "ATL": (33.76, -84.40, _EAST), "BKN": (40.68, -73.98, _EAST), "BOS": (42.37, -71.06, _EAST),
    "CHA": (35.23, -80.84, _EAST), "CHI": (41.88, -87.67, _CENTRAL), "CLE": (41.50, -81.69, _EAST),
    "DAL": (32.79, -96.81, _CENTRAL), "DEN": (39.75, -105.01, _MOUNTAIN), "DET": (42.34, -83.06, _EAST),
    "GSW": (37.77, -122.39, _PACIFIC), "HOU": (29.75, -95.36, _CENTRAL), "IND": (39.76, -86.16, _EAST),
    "LAC": (34.04, -118.27, _PACIFIC), "LAL": (34.04, -118.27, _PACIFIC), "MEM": (35.14, -90.05, _CENTRAL),
    "MIA": (25.78, -80.19, _EAST), "MIL": (43.05, -87.92, _CENTRAL), "MIN": (44.98, -93.28, _CENTRAL),
    "NOP": (29.95, -90.08, _CENTRAL), "NYK": (40.75, -73.99, _EAST), "OKC": (35.46, -97.52, _CENTRAL),
    "ORL": (28.54, -81.38, _EAST), "PHI": (39.90, -75.17, _EAST), "PHX": (33.45, -112.07, "America/Phoenix"),
    "POR": (45.53, -122.67, _PACIFIC), "SAC": (38.58, -121.50, _PACIFIC), "SAS": (29.43, -98.44, _CENTRAL),
    "TOR": (43.64, -79.38, _EAST), "UTA": (40.77, -111.90, _MOUNTAIN), "WAS": (38.90, -77.02, _EAST),
}
TAMPA = (27.94, -82.45, _EAST)  # Toronto's home games of 2020-21


# --- Schedule facts --------------------------------------------------------------------------------------------


def city(team: str, season: int) -> tuple[float, float, str]:
    return TAMPA if team == "TOR" and season == 2021 else CITIES[team]


def distance(first: tuple, second: tuple) -> float:
    """Great-circle distance in 1,000 km."""
    a, b = math.radians(first[0]), math.radians(second[0])
    half = math.sin((b - a) / 2) ** 2
    half += math.cos(a) * math.cos(b) * math.sin(math.radians(second[1] - first[1]) / 2) ** 2
    return 2 * 6.371 * math.asin(math.sqrt(min(1.0, half)))


def zone_gap(first: tuple, second: tuple, day: date) -> float:
    if first[2] == second[2]:
        return 0.0
    noon = datetime(day.year, day.month, day.day, 17, tzinfo=UTC)
    offsets = [noon.astimezone(ZoneInfo(place[2])).utcoffset().total_seconds() / 3600 for place in (first, second)]
    return abs(offsets[0] - offsets[1])


def schedule_facts(games: Sequence) -> dict[str, np.ndarray]:
    """Facts of both teams per game, (home or away, fact), from games on earlier dates of the season only."""
    played: dict[tuple[int, str], list[date]] = {}
    position: dict[tuple[int, str], tuple] = {}
    facts = {}
    ordered = sorted(games, key=lambda game: (game.game_date, game.game_id))
    for day, group in groupby(ordered, key=lambda game: game.game_date):
        today = list(group)
        for game in today:
            season = game.season_end_year
            venue = city(game.home_team_id, season)
            values = np.zeros((2, len(FACTS)))
            for side, team in enumerate((game.home_team_id, game.away_team_id)):
                dates = played.get((season, team), [])
                gap = (day - dates[-1]).days if dates else None
                here = position.get((season, team), city(team, season))
                away_high = side == 1 and game.home_team_id in ALTITUDE and team not in ALTITUDE
                values[side] = (gap == 1, gap is None or gap >= 4, sum(1 <= (day - d).days <= 7 for d in dates[-7:]),
                                0.0 if game.neutral_site else distance(here, venue),
                                0.0 if game.neutral_site else zone_gap(here, venue, day),
                                away_high and not game.neutral_site)
            facts[game.game_id] = values
        for game in today:
            season = game.season_end_year
            for team in (game.home_team_id, game.away_team_id):
                played.setdefault((season, team), []).append(day)
                position[(season, team)] = city(team if game.neutral_site else game.home_team_id, season)
    return facts


# --- Data ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Slate:
    """All model games of one date. Rows of ``y`` and ``x``: every home team first, then every away team."""

    day: int
    season: int
    ids: tuple[str, ...]
    home: np.ndarray
    away: np.ndarray
    court: np.ndarray  # +0.5 for the home row, -0.5 for the away row, 0 at a neutral site
    y: np.ndarray
    x: np.ndarray  # (2n, 2 * facts): own facts, then the opponent's; no columns for M5a


def slates(games: Sequence, facts: Mapping[str, np.ndarray] | None = None) -> list[Slate]:
    """Regular-season games by date. ``facts`` switches the schedule effects of M5b on."""
    chosen = sorted((g for g in games if g.stage == "regular"), key=lambda g: (g.game_date, g.game_id))
    out = []
    for day, group in groupby(chosen, key=lambda g: g.game_date):
        today = list(group)
        seasons = {g.season_end_year for g in today}
        if len(seasons) != 1:
            raise ValueError("One date holds games of two seasons")
        half = np.asarray([0.0 if g.neutral_site else 0.5 for g in today])
        x = np.zeros((2 * len(today), 0))
        if facts is not None:
            own = np.asarray([facts[g.game_id] for g in today])  # (game, side, fact)
            x = np.concatenate([np.hstack([own[:, 0], own[:, 1]]), np.hstack([own[:, 1], own[:, 0]])])
        out.append(Slate(day.toordinal(), seasons.pop(), tuple(g.game_id for g in today),
                         np.asarray([INDEX[g.home_team_id] for g in today]),
                         np.asarray([INDEX[g.away_team_id] for g in today]), np.concatenate([half, -half]),
                         np.asarray([g.home_score for g in today] + [g.away_score for g in today], dtype=float), x))
    return out


# --- Filter ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Forecast:
    """Pregame normal forecast of one game: home and away mean and their 2 x 2 covariance."""

    home: float
    away: float
    covariance: np.ndarray

    @property
    def margin_sd(self) -> float:
        return math.sqrt(self.covariance[0, 0] + self.covariance[1, 1] - 2 * self.covariance[0, 1])

    @property
    def total_sd(self) -> float:
        return math.sqrt(self.covariance[0, 0] + self.covariance[1, 1] + 2 * self.covariance[0, 1])


def _initial(p: Mapping[str, float], columns: int) -> tuple[np.ndarray, np.ndarray]:
    mean = np.zeros((STATES, columns))
    mean[LEVEL, 0], mean[HOME, 0] = LEVEL_START[0], HOME_START[0]
    variance = np.empty(STATES)
    variance[:N] = p["year_attack"] ** 2 / (1 - p["phi"] ** 2)
    variance[N:LEVEL] = p["year_defence"] ** 2 / (1 - p["phi"] ** 2)
    variance[LEVEL], variance[HOME] = LEVEL_START[1] ** 2, HOME_START[1] ** 2
    return mean, np.diag(variance)


def run_filter(p: Mapping[str, float], data: Sequence[Slate], effects: np.ndarray | None = None,
               forecast_season: int | None = None, final: dict | None = None
               ) -> tuple[float, np.ndarray, dict[str, Forecast]]:
    """Log likelihood, schedule effects and forecasts.

    The state is filtered for the scores and for every column of schedule facts at once, because all of them share
    the same gains. Without ``effects`` the likelihood is maximised over them; with ``effects`` they stay fixed.
    Forecasts are collected for ``forecast_season``. ``final`` receives the state after the last date.
    """
    from scipy.linalg import solve_triangular

    columns = 1 + data[0].x.shape[1]
    mean, cov = _initial(p, columns)
    diagonal = np.arange(STATES)
    daily = np.empty(STATES)
    daily[:N], daily[N:LEVEL] = p["day_attack"] ** 2, p["day_defence"] ** 2
    daily[LEVEL], daily[HOME] = p["day_level"] ** 2, 0.0
    yearly = np.empty(STATES)
    yearly[:N], yearly[N:LEVEL] = p["year_attack"] ** 2, p["year_defence"] ** 2
    yearly[LEVEL], yearly[HOME] = p["year_level"] ** 2, p["year_home"] ** 2
    shrink = np.ones(STATES)
    shrink[:LEVEL] = p["phi"]
    squares, logs, count = np.zeros((columns, columns)), 0.0, 0
    found: dict[str, Forecast] = {}
    previous: Slate | None = None
    for slate in data:
        if previous is not None:
            if slate.season == previous.season:
                cov[diagonal, diagonal] += daily * (slate.day - previous.day)
            else:
                mean *= shrink[:, None]
                cov *= np.outer(shrink, shrink)
                cov[diagonal, diagonal] += yearly
        previous = slate
        games = len(slate.home)
        attack = np.concatenate([slate.home, slate.away])
        defence = N + np.concatenate([slate.away, slate.home])
        court = slate.court[:, None]
        hp = cov[LEVEL] + court * cov[HOME] + cov[attack] - cov[defence]
        s = hp[:, [LEVEL]] + hp[:, [HOME]] * slate.court[None, :] + hp[:, attack] - hp[:, defence]
        level, pair = np.arange(2 * games), np.arange(games)
        s[level, level] += p["sigma"] ** 2
        s[pair, pair + games] += p["r"] * p["sigma"] ** 2
        s[pair + games, pair] += p["r"] * p["sigma"] ** 2
        expected = mean[LEVEL] + court * mean[HOME] + mean[attack] - mean[defence]
        innovation = np.column_stack([slate.y, slate.x]) - expected
        if slate.season == forecast_season:
            centre = expected[:, 0] + (innovation[:, 1:] @ effects if columns > 1 else 0.0)
            for i, game_id in enumerate(slate.ids):
                both = np.ix_([i, i + games], [i, i + games])
                found[game_id] = Forecast(float(centre[i]), float(centre[i + games]), s[both].copy())
        root = np.linalg.cholesky(s)
        gain = solve_triangular(root, hp, lower=True, check_finite=False)
        scaled = solve_triangular(root, innovation, lower=True, check_finite=False)
        mean = mean + gain.T @ scaled
        cov = cov - gain.T @ gain
        squares += scaled.T @ scaled
        logs += 2 * float(np.log(np.diag(root)).sum())
        count += 2 * games
    if effects is None:
        effects = np.linalg.solve(squares[1:, 1:], squares[1:, 0]) if columns > 1 else np.zeros(0)
    weights = np.concatenate([[1.0], -effects])
    if final is not None:
        final.update(mean=mean @ weights, covariance=cov, daily=daily, yearly=yearly, shrink=shrink, last=previous)
    likelihood = -0.5 * (logs + count * math.log(2 * math.pi) + float(weights @ squares @ weights))
    return likelihood, effects, found


# --- Fitting ---------------------------------------------------------------------------------------------------


def _pack(p: Mapping[str, float]) -> np.ndarray:
    return np.asarray([math.atanh(p[n]) if n == "r" else math.log(p[n] / (1 - p[n])) if n == "phi" else math.log(p[n])
                       for n in NAMES])


def _unpack(theta: np.ndarray) -> dict[str, float]:
    return {n: math.tanh(v) if n == "r" else 1 / (1 + math.exp(-v)) if n == "phi" else math.exp(v)
            for n, v in zip(NAMES, map(float, theta), strict=True)}


@dataclass(frozen=True, slots=True)
class Fit:
    parameters: dict[str, float]
    effects: list[float]  # empty for M5a
    audit: dict

    def to_json(self) -> dict:
        return {"parameters": self.parameters, "effects": self.effects, "audit": self.audit}


def fit(data: Sequence[Slate], season: int, start: Mapping[str, float] = START) -> Fit:
    """Maximum likelihood on the games before ``season``; the caller's later slates are cut off here."""
    from scipy.optimize import minimize

    earlier = [slate for slate in data if slate.season < season]
    if not earlier:
        raise ValueError(f"No earlier season to fit M5 for {season}")
    games = sum(len(slate.home) for slate in earlier)

    def loss(theta: np.ndarray) -> float:
        return -run_filter(_unpack(theta), earlier)[0] / games

    def gradient(theta: np.ndarray) -> np.ndarray:
        out = np.empty(len(theta))
        for i in range(len(theta)):
            shift = np.zeros(len(theta))
            shift[i] = STEP
            out[i] = (loss(theta + shift) - loss(theta - shift)) / (2 * STEP)
        return out

    low, high = (_pack({n: BOUNDS[n][side] for n in NAMES}) for side in (0, 1))
    found = minimize(loss, _pack(start), jac=gradient, method="L-BFGS-B", bounds=list(zip(low, high, strict=True)),
                     options={"maxiter": 200, "ftol": 1e-10, "gtol": 1e-6})
    parameters = _unpack(found.x)
    likelihood, effects, _ = run_filter(parameters, earlier)
    at_bound = [n for n, v, a, b in zip(NAMES, found.x, low, high, strict=True) if min(v - a, b - v) < 1e-3]
    return Fit(parameters, effects.tolist(),
               {"season": season, "fit_seasons": sorted({s.season for s in earlier}), "fit_games": games,
                "log_likelihood": likelihood, "converged": bool(found.success), "message": str(found.message),
                "iterations": int(found.nit), "at_bound": at_bound})


def forecast(data: Sequence[Slate], season: int, fitted: Fit) -> dict[str, Forecast]:
    """Pregame forecasts of every regular-season game of ``season``; the state learns from earlier dates only."""
    chosen = [slate for slate in data if slate.season <= season]
    return run_filter(fitted.parameters, chosen, np.asarray(fitted.effects), season)[2]
