"""The chance of a blowout from a typed handicap, for the Matchups page. Information only: no price and no forecast uses it.

The method and its test are the addition of 2026-12-30 to docs/MATCHUPS_PROTOCOL.md: the margin of the favourite is a normal
distribution around a straight line of the handicap. One distribution gives both chances, so they always fit together.
The constants come from blowout_study and change only with a new run of it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from statistics import NormalDist

from . import market_store, market_values
from .market_values import HANDICAP

LIMITS = (15, 20)
SEASONS = "2023-24 to 2025-26"
GAMES = 3673
START, SLOPE, SPREAD = -1.4064869346069482, 1.1854429853005866, 13.626952237262564
# Share of regular-season games whose handicap was at least this large: 2007-08 to 2025-26, and the last three seasons.
ALL_SEASONS = {
    0.5: 0.9895, 1: 0.986, 1.5: 0.9559, 2: 0.9036, 2.5: 0.8586, 3: 0.7973, 3.5: 0.752, 4: 0.6904, 4.5: 0.6464,
    5: 0.5863, 5.5: 0.5449, 6: 0.4893, 6.5: 0.4492, 7: 0.3947, 7.5: 0.3569, 8: 0.3103, 8.5: 0.2785, 9: 0.24,
    9.5: 0.212, 10: 0.1796, 10.5: 0.1571, 11: 0.1314, 11.5: 0.1144, 12: 0.0932, 12.5: 0.0809, 13: 0.0641,
    13.5: 0.0547, 14: 0.0413, 14.5: 0.0336, 15: 0.0254, 15.5: 0.021, 16: 0.0147, 16.5: 0.0125, 17: 0.0082,
    17.5: 0.0062, 18: 0.0045, 18.5: 0.0032, 19: 0.002, 19.5: 0.0017, 20: 0.0009, 20.5: 0.0008, 21: 0.0007,
    21.5: 0.0005,
}
LAST_SEASONS = {
    0.5: 1, 1: 0.9828, 1.5: 0.9728, 2: 0.8919, 2.5: 0.8821, 3: 0.795, 3.5: 0.7863, 4: 0.6956, 4.5: 0.6872,
    5: 0.5984, 5.5: 0.5911, 6: 0.5192, 6.5: 0.5099, 7: 0.4307, 7.5: 0.4247, 8: 0.3648, 8.5: 0.3564, 9: 0.2959,
    9.5: 0.2902, 10: 0.2393, 10.5: 0.2347, 11: 0.1879, 11.5: 0.1832, 12: 0.1438, 12.5: 0.141, 13: 0.1054,
    13.5: 0.101, 14: 0.0743, 14.5: 0.0716, 15: 0.0536, 15.5: 0.0515, 16: 0.0335, 16.5: 0.0321, 17: 0.0212,
    17.5: 0.0193, 18: 0.0128, 18.5: 0.0109, 19: 0.0065, 19.5: 0.0057, 20: 0.0035, 20.5: 0.0035, 21: 0.0027,
    21.5: 0.0027, 22: 0.0019, 22.5: 0.0016, 23: 0.0014, 23.5: 0.0014, 24: 0.0005,
}


@dataclass(frozen=True, slots=True)
class Typed:
    """The handicap of one game as I typed it before tipoff, for the home team."""

    home_line: float
    market: bool  # The market line, because my bookmaker's handicap was not typed.

    @property
    def size(self) -> float:
        return abs(self.home_line)

    @property
    def side(self) -> str | None:
        return None if not self.home_line else "home" if self.home_line < 0 else "away"


def chance(handicap: float, limit: int, *, either: bool = False) -> float:
    """The chance that the favourite wins by ``limit`` or more, or that either team does. Margins are whole numbers."""
    centre, normal = START + SLOPE * handicap, NormalDist()
    favourite = normal.cdf((centre - (limit - 0.5)) / SPREAD)
    return favourite + normal.cdf((-(limit - 0.5) - centre) / SPREAD) if either else favourite


def typed_handicap(entries: Iterable[market_store.Entry], game: Mapping, tipoff: datetime) -> Typed | None:
    """My bookmaker's handicap in its newest revision before tipoff, else the market line, else None."""
    values = market_values.read_values(market_values.before(entries, tipoff))
    name = market_values.key(game, HANDICAP)
    own, other = values.own.get(name), values.other.get(name)
    if own is not None and own.line is not None:
        return Typed(own.line, False)
    return Typed(other.line, True) if other is not None else None


def share_of(shares: Mapping[float, float], handicap: float) -> float | None:
    """The share of games with a handicap of at least this size; None when it is rarer than 1 in 2,000."""
    return shares.get(round(2 * handicap) / 2)
