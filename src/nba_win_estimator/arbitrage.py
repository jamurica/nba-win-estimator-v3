"""Two bets that together win the same whatever happens: a calculator, and a search over rows of odds for later.

No Streamlit, no network and no source here. Amounts are whole grosz. ``r`` is what 1 PLN of stake pays: the decimal odds, or
the odds times 0.88 when 12% tax is taken from the stake. An arbitrage exists only when 1/r1 + 1/r2 is below 1.
"""

import math
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

KEEP = 0.88  # What is left of a stake after 12% tax.
LOWEST, HIGHEST = 1.01, 100.0
STEP = 100  # Grosz: stakes are rounded to 1 PLN unless I choose another step.
TOGETHER = timedelta(minutes=10)  # Two odds typed further apart may never have stood at the same time.
SMALL = 1e-9
ARBITRAGE, NOTHING, MIDDLE = "arbitrage", "none", "middle"


class ArbitrageError(ValueError):
    """The typed values cannot be worked out; the text says why."""


@dataclass(frozen=True, slots=True)
class Price:
    """One side at one bookmaker. The first side is the home team or over, the second the away team or under."""

    odds: float
    taxed: bool = False
    line: float | None = None
    bookmaker: str = ""

    @property
    def pays(self) -> float:
        return self.odds * (KEEP if self.taxed else 1.0)


@dataclass(frozen=True, slots=True)
class Result:
    """Both stakes after rounding and what they give."""

    kind: str  # ARBITRAGE, NOTHING or MIDDLE.
    total: float  # 1/r1 + 1/r2.
    stakes: tuple[int, int]
    payouts: tuple[int, int]
    lowest: tuple[float | None, float | None]  # The lowest odds of each side that still give a profit beside the other one.
    lines: tuple[float | None, float | None] = (None, None)

    @property
    def staked(self) -> int:
        return sum(self.stakes)

    @property
    def profits(self) -> tuple[int, int]:
        """If the first side wins, and if the second one does."""
        return self.payouts[0] - self.staked, self.payouts[1] - self.staked

    @property
    def profit(self) -> int:
        """The smaller one: what is sure after rounding, below 0 when it costs money."""
        return min(self.profits)

    @property
    def percent(self) -> float:
        return self.profit / self.staked

    @property
    def push(self) -> bool:
        """Whether the points can be equal to a line, so that a stake comes back."""
        return any(line is not None and float(line).is_integer() for line in self.lines)

    @property
    def inside(self) -> int | None:
        """In a middle: the profit when both bets win."""
        return sum(self.payouts) - self.staked if self.kind == MIDDLE else None


def check(first: Price, second: Price) -> None:
    for price, name in ((first, "first"), (second, "second")):
        if not LOWEST <= price.odds <= HIGHEST:
            raise ArbitrageError(f"The odds of the {name} side must be decimal odds from {LOWEST:.2f} to {HIGHEST:.0f}")
    if (first.line is None) != (second.line is None):
        raise ArbitrageError("Enter the line of both sides")
    if first.line is not None and first.line > second.line:
        raise ArbitrageError("Over has a higher line than under, so both bets can lose. This is no pair")


def lowest_odds(other: Price, taxed: bool) -> float | None:
    """The lowest odds, in steps of 0.01, that still give a profit beside ``other``; None when no odds do."""
    left = 1 - 1 / other.pays
    if left <= SMALL:
        return None
    needed = 1 / left / (KEEP if taxed else 1.0)
    return (math.floor(needed * 100 + 1e-7) + 1) / 100


def work_out(first: Price, second: Price, *, amount: int | None = None, fixed: tuple[int, int] | None = None,
             step: int = STEP) -> Result:
    """The two stakes for the whole ``amount``, or beside a ``fixed`` stake given as (side 0 or 1, grosz)."""
    check(first, second)
    if step < 1:
        raise ArbitrageError("The step must be at least 0.01")
    r = first.pays, second.pays
    total = 1 / r[0] + 1 / r[1]
    if fixed is not None:
        place, stake = fixed
        if stake <= 0:
            raise ArbitrageError("Enter the stake")
        other = covering_stake(stake * r[place], r[1 - place], step)
        stakes = (stake, other) if place == 0 else (other, stake)
    else:
        if not amount or amount <= 0:
            raise ArbitrageError("Enter how much you want to bet in all")
        stakes = tuple(_round(amount / one / total, step) for one in r)
    if min(stakes) <= 0:
        raise ArbitrageError("The amount is too small for this rounding step")
    payouts = tuple(math.floor(stake * one + 1e-6) for stake, one in zip(stakes, r, strict=True))
    kind = MIDDLE if first.line != second.line else ARBITRAGE if total < 1 - SMALL else NOTHING
    return Result(kind, total, stakes, payouts, (lowest_odds(second, first.taxed), lowest_odds(first, second.taxed)),
                  (first.line, second.line))


def covering_stake(difference: float, pays: float, step: int = STEP) -> int:
    """The stake on the other side that makes both results equal, rounded. ``difference`` is how much more I have when the
    first bet wins than when it loses; the page My bets uses it for a promotion too."""
    return _round(difference / pays, step)


def _round(value: float, step: int) -> int:
    return math.floor(value / step + 0.5) * step


def apart(first: datetime | None, second: datetime | None) -> bool:
    """Whether two odds were typed too far from each other to have stood together."""
    return first is not None and second is not None and abs(first - second) > TOGETHER


# --- For later: a search over rows ---------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Quote:
    """One row of odds: a side of one market at one bookmaker at one time. ``side`` is 0 for home or over, 1 for away or under."""

    bookmaker: str
    game: str
    market: str
    line: float | None
    side: int
    odds: float
    taxed: bool
    at: datetime


@dataclass(frozen=True, slots=True)
class Pair:
    first: Quote
    second: Quote
    total: float

    @property
    def margin(self) -> float:
        """The profit as a share of both stakes, before rounding."""
        return 1 / self.total - 1

    @property
    def together(self) -> bool:
        return not apart(self.first.at, self.second.at)


def find(rows: Iterable[Quote]) -> list[Pair]:
    """Every pair of two bookmakers on one game, market and line whose sum is below 1, best first.

    Of the same bookmaker, line and side only the newest row counts. Rows with impossible odds are left out.
    """
    newest: dict[tuple, Quote] = {}
    for row in rows:
        if row.side not in (0, 1) or not (math.isfinite(row.odds) and LOWEST <= row.odds <= HIGHEST):
            continue
        key = row.game, row.market, row.line, row.side, row.bookmaker
        if key not in newest or row.at > newest[key].at:
            newest[key] = row
    groups: dict[tuple, tuple[list[Quote], list[Quote]]] = {}
    for (game, market, line, side, _), row in newest.items():
        groups.setdefault((game, market, line), ([], []))[side].append(row)
    found = []
    for firsts, seconds in groups.values():
        for one in firsts:
            for other in seconds:
                total = 1 / Price(one.odds, one.taxed).pays + 1 / Price(other.odds, other.taxed).pays
                if one.bookmaker != other.bookmaker and total < 1 - SMALL:
                    found.append(Pair(one, other, total))
    return sorted(found, key=lambda pair: (pair.total, pair.first.game, pair.first.market, pair.first.bookmaker, pair.second.bookmaker))
