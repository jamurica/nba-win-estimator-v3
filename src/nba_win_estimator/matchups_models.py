"""The factors, ranges and chances of the Matchups page, for the study and for the daily step.

Everything works on the arrays of ``matchups_data``. The definitions are those of docs/MATCHUPS_PROTOCOL.md; V1, V2 and
V3 are the functions of ``player_props_models``, unchanged.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import numpy as np

from .matchups_data import SLOT, TARGETS
from .player_props_data import RATE_HALF_LIVES
from .player_props_models import (
    CHUNK,
    distribution,
    expected_minutes,
    features,
    opponent_factor,
    pace_factor,
    rate,
)

Rows = Mapping[str, np.ndarray]
RANGE_LEVEL = 0.80
LIMITS = (15, 20)  # A blowout: a final margin of at least this many points.
SUPPORT = {"PTS": 150, "REB": 60, "AST": 60, "3PM": 60, "STOCKS": 60}


def column(target: str) -> int:
    return TARGETS.index(target)


def own_settings(settings: Mapping, target: str) -> Mapping:
    """The V1 and V3 settings of a statistic, stored under the names of Stage 8b."""
    return settings["targets"][SLOT[target]]


# --- V1 in parts -----------------------------------------------------------------------------------------------


def minutes_of(rows: Rows, settings: Mapping) -> np.ndarray:
    return expected_minutes(rows, settings["minutes"]["half_life"], settings["minutes"]["kappa"])


def pace_of(rows: Rows, settings: Mapping, target: str) -> np.ndarray:
    return pace_factor(rows, own_settings(settings, target)["matchup_games"])


def own_pace(rows: Rows, settings: Mapping, target: str) -> np.ndarray:
    """The usual pace of the player's own team over the league's, shrunk as in V1."""
    games, level = own_settings(settings, target)["matchup_games"], rows["league_pace"]
    return (rows["own_pace_sum"] + games * level) / (rows["own_pace_games"] + games) / level


def rate_of(rows: Rows, settings: Mapping, target: str) -> np.ndarray:
    return rate(rows, SLOT[target], own_settings(settings, target)["rate_half_life"])


def overall_v1(rows: Rows, settings: Mapping, target: str) -> np.ndarray:
    return opponent_factor(rows, SLOT[target], own_settings(settings, target)["matchup_games"])


def without_opponent(rows: Rows, settings: Mapping, target: str) -> np.ndarray:
    """M r P: the forecast against an average opponent at tonight's pace."""
    return minutes_of(rows, settings) * rate_of(rows, settings, target) * pace_of(rows, settings, target)


# --- The defence by position -----------------------------------------------------------------------------------


def _expected(rows: Rows, name: str, settings: Mapping, target: str) -> np.ndarray:
    """What was expected against the opponent, from the players' rates with the half-life of V1."""
    half_life = RATE_HALF_LIVES.index(own_settings(settings, target)["rate_half_life"])
    return rows[name][:, half_life, column(target)]


def overall_adjusted(rows: Rows, settings: Mapping, target: str, opponent_units: float) -> np.ndarray:
    """O*: produced over expected against this opponent, shrunk toward 1."""
    actual = rows["defence_actual"][:, column(target)]
    return (actual + opponent_units) / (_expected(rows, "defence_expected", settings, target) + opponent_units)


def position_factor(rows: Rows, settings: Mapping, target: str, opponent_units: float,
                    position_units: float) -> np.ndarray:
    """F: the same for the player's position, shrunk toward O*."""
    overall = overall_adjusted(rows, settings, target, opponent_units)
    actual = rows["position_actual"][:, column(target)]
    return (actual + position_units * overall) / (
        _expected(rows, "position_expected", settings, target) + position_units)


def raw_table(rows: Rows, target: str) -> np.ndarray:
    """The usual "defence against position" table: allowed per game over the league's, without shrinkage."""
    allowed, league = rows["raw_allowed"][:, column(target)], rows["raw_league"][:, column(target)]
    known = (rows["defence_games"] > 0) & (league > 0) & (rows["labelled"] > 0)
    return np.where(known, allowed / np.where(known, league, 1.0), 1.0)


def displayed_change(rows: Rows, settings: Mapping, target: str, factor: np.ndarray) -> np.ndarray:
    """The change against a normal game of the player's team: its own pace and an average opponent."""
    return pace_of(rows, settings, target) / own_pace(rows, settings, target) * factor - 1


# --- V3 --------------------------------------------------------------------------------------------------------


def boosting_inputs(rows: Rows, settings: Mapping, target: str, information: str,
                    factor: np.ndarray | None = None) -> np.ndarray:
    """The inputs of V3, with the position factor as one more column when it is given."""
    x = features(rows, SLOT[target], settings, information)
    return x if factor is None else np.column_stack([x, factor])


# --- The displayed range ---------------------------------------------------------------------------------------


def displayed_range(cdf: np.ndarray, level: float = RANGE_LEVEL) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Low end, high end and probability of the whole-number range closest to ``level``.

    With l and h the 10% and 90% quantiles the candidates are [l, h], [l+1, h], [l, h-1] and [l+1, h-1]. Ties go to
    the wider range, then to the one with the lower start.
    """
    index, tail = np.arange(len(cdf)), (1 - level) / 2
    low, high = (np.argmax(cdf >= p - 1e-12, axis=1) for p in (tail, 1 - tail))
    best = None
    for up, down in ((0, 0), (0, 1), (1, 0), (1, 1)):
        start, stop = low + up, high - down
        usable = start <= stop
        below = np.where(start > 0, cdf[index, np.maximum(start - 1, 0)], 0.0)
        probability = np.where(usable, cdf[index, np.maximum(stop, 0)] - below, 0.0)
        away = np.where(usable, np.abs(probability - level), np.inf)
        if best is None:
            best = start, stop, probability, away
            continue
        better = away < best[3] - 1e-12
        best = tuple(np.where(better, new, old) for new, old in zip((start, stop, probability, away), best, strict=True))
    return best[0], best[1], best[2]


def ranges_of(mean: np.ndarray, a: float, b: float, target: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The displayed range of forecasts with a negative binomial distribution."""
    parts = []
    for start in range(0, len(mean), CHUNK):
        cdf = np.minimum(np.cumsum(distribution(mean[start:start + CHUNK], a, b, SUPPORT[target]), axis=1), 1.0)
        parts.append(displayed_range(cdf))
    return tuple(np.concatenate(found) for found in zip(*parts, strict=True))


def spread_of(mean: float, a: float, b: float) -> float:
    return float(np.sqrt(mean + a * mean ** b))


# --- Blowouts --------------------------------------------------------------------------------------------------


def blowout_chance(margins: Sequence[float] | np.ndarray, residuals: Sequence[float] | np.ndarray,
                   limit: int) -> np.ndarray:
    """The chance of a final margin of ``limit`` or more, either way, from an ensemble's own stored margin errors.

    A simulated margin is rounded to a whole number as real ones are, and both outcomes get half a game, as the win
    probability does.
    """
    residuals = np.asarray(residuals, dtype=float)
    simulated = np.abs(np.asarray(margins, dtype=float)[:, None] + residuals[None, :])
    return ((simulated >= limit - 0.5).sum(axis=1) + 0.5) / (len(residuals) + 1)
