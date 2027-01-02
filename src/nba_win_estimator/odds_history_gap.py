"""The gap rule of My bets (v5.9.1) on price histories: which side it takes, when, and at which odds.

The sums are those of ``app.pinnacle`` and ``app.proposal``, for whole arrays; a test compares them with the program. Only
prices from before the start enter a choice. The close and the result of a game are joined in ``odds_history_study``.
"""

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from .app.pinnacle import CAUTION, gap_points, moved_chance
from .app.proposal import HIGHEST_ODDS
from .app.real_chance import CHECK_GAP, CHECK_GAP_Q1, EVEN, GROUP, T_START
from .line_value import LineValue
from .odds_history import GameHistory, Ladder, fair_over

PINNACLE = "pinnacle+30"
OWN = {"efortuna.pl": "Fortuna", "superbet.pl": "Superbet"}
DELAY = 5 * 60.0  # Seconds from the moment a gap is seen to the bet, which is placed by hand.
LOOKS = {"12 h": 12 * 3600.0, "6 h": 6 * 3600.0, "3 h": 3 * 3600.0, "1 h": 3600.0, "15 min": 15 * 60.0}
ANY = "any time"
SMALL = 1e-9
# What becomes of a gap from which the program asks for a second look at both lines.
LEAVE_OUT, STAYS = "leave out", "stays"


@dataclass(frozen=True, slots=True)
class Compared:
    """My main line beside Pinnacle at several moments. NaN where nothing can be compared."""

    line: np.ndarray
    first: np.ndarray
    second: np.ndarray
    p_mine: np.ndarray  # Of over.
    other: np.ndarray  # Pinnacle's line that was compared.
    p_other: np.ndarray  # Pinnacle's chance of over at my line.
    gap: np.ndarray  # In points, above 0 favours over.
    near: np.ndarray  # Pinnacle's line lies within the reach of d.
    large: np.ndarray  # The program asks for a second look.
    value: LineValue

    @property
    def over(self) -> np.ndarray:
        return self.gap > 0

    @property
    def odds(self) -> np.ndarray:
        """Of the side that the gap favours."""
        return np.where(self.over, self.first, self.second)

    @property
    def start(self) -> np.ndarray:
        return np.minimum(EVEN, np.where(self.over, self.p_mine, 1 - self.p_mine))

    def chance(self, share: float = CAUTION * T_START) -> np.ndarray:
        """The shown chance of the favoured side: its start and the cautious share of the gap, up to the reach of d."""
        return self.start + self.value.d * np.minimum(share * np.abs(self.gap), self.value.reach)

    def pays(self, share: float = CAUTION * T_START) -> np.ndarray:
        """Whether the favoured side is worth a bet at my odds, whatever the size of the gap."""
        good = np.isfinite(self.gap) & self.near & (np.abs(self.gap) >= SMALL)
        return good & (self.chance(share) * np.minimum(self.odds, HIGHEST_ODDS) > 1 + SMALL)


def compare(mine: Ladder, pinnacle: Ladder, market: str, value: LineValue, moments: np.ndarray,
            line: np.ndarray | None = None) -> Compared:
    """My main line, or the given one, beside Pinnacle's same or nearest line at each moment."""
    moments = np.asarray(moments, dtype=float)
    ours, theirs = mine.quotes(moments), pinnacle.quotes(moments)
    if line is None:
        place = ours.main
    else:
        found = np.searchsorted(mine.lines, line)
        found = np.where((found < len(mine.lines)) & (mine.lines[np.minimum(found, len(mine.lines) - 1)] == line), found, -1)
        place = np.where((found >= 0) & ours.open[found, np.arange(len(moments))], found, -1)
    my_line, first, second = ours.at(place)
    other, one, two = theirs.at(theirs.nearest(my_line))
    p_mine = fair_over(first, second)
    p_other = moved_chance(fair_over(one, two), other, my_line, value.d)
    gap = gap_points(p_mine, p_other, value.d)
    limit = CHECK_GAP.get(market, CHECK_GAP_Q1)
    with np.errstate(invalid="ignore"):
        return Compared(my_line, first, second, p_mine, other, p_other, gap, np.abs(other - my_line) <= value.reach + SMALL,
                        np.abs(gap) >= limit - SMALL, value)


@dataclass(frozen=True, slots=True)
class Bet:
    """One bet by the rule, with what was known when it was placed."""

    game: str
    book: str
    market: str
    look: str
    before: float  # Seconds from the look to the start.
    over: bool
    line: float
    seen_odds: float
    odds: float  # Five minutes later.
    gap: float
    chance: float  # As shown at the look.
    p_mine: float  # Of the side.
    p_pinnacle: float  # Of the side, at the look.
    after_large: bool  # An earlier look had asked for a second look at the lines.


@dataclass(frozen=True, slots=True)
class View:
    """What one line of mine showed at some moments and five minutes after each, whatever share and rule is asked about."""

    history: GameHistory
    book: str
    market: str
    moments: np.ndarray
    seen: Compared
    later: Compared

    def takes(self, large: str, share: float) -> np.ndarray:
        """Where the rule takes the side at the look. ``LEAVE_OUT``: with a gap that asks for a second look it does not."""
        return self.seen.pays(share) & (~self.seen.large if large == LEAVE_OUT else True)

    def holds(self, large: str, share: float) -> np.ndarray:
        """Where the same line and side can still be bet five minutes later, at odds that pay with the chance that was shown.
        ``STAYS``: of a large gap the second look comes with the bet, and the gap must still pay then."""
        seen, later = self.seen, self.later
        odds = np.where(seen.over, later.first, later.second)
        with np.errstate(invalid="ignore"):
            good = seen.chance(share) * np.minimum(odds, HIGHEST_ODDS) > 1 + SMALL  # False when it is closed.
        return good & (True if large == LEAVE_OUT else ~seen.large | (later.pays(share) & (later.over == seen.over)))

    def bet(self, place: int, look: str, share: float) -> Bet:
        seen, later = self.seen, self.later
        over = bool(seen.over[place])
        chances = (float(p[place] if over else 1 - p[place]) for p in (seen.p_mine, seen.p_other))
        return Bet(self.history.game.id, self.book, self.market, look, self.history.cut - float(self.moments[place]), over,
                   float(seen.line[place]), float(seen.odds[place]), float((later.first if over else later.second)[place]),
                   float(seen.gap[place]), float(seen.chance(share)[place]), *chances, bool(seen.large[:place].any()))


def view_of(history: GameHistory, book: str, market: str, value: LineValue, moments: np.ndarray, line: float | None = None) -> View | None:
    """My main line, or the given one, beside Pinnacle. None when one of the two bookmakers has no such market."""
    mine, pinnacle = (history.books.get(name, {}).get(market) for name in (book, PINNACLE))
    if mine is None or pinnacle is None:
        return None
    seen = compare(mine, pinnacle, market, value, moments, None if line is None else np.full(len(moments), line))
    return View(history, book, market, moments, seen, compare(mine, pinnacle, market, value, moments + DELAY, seen.line))


def look_moments(history: GameHistory) -> np.ndarray:
    return history.cut - np.asarray(list(LOOKS.values()))


def bets_at_looks(view: View | None, *, large: str = LEAVE_OUT, share: float = CAUTION * T_START) -> dict[str, Bet]:
    """The bet of every look by itself."""
    if view is None:
        return {}
    good = view.takes(large, share) & view.holds(large, share)
    return {look: view.bet(place, look, share) for place, look in enumerate(LOOKS) if good[place]}


def views_of_every_line(history: GameHistory, book: str, market: str, value: LineValue) -> list[View]:
    """One view at the looks for every line of my bookmaker, the lowest first."""
    if market not in history.books.get(book, {}) or market not in history.books.get(PINNACLE, {}):
        return []
    return [view_of(history, book, market, value, look_moments(history), float(line)) for line in history.books[book][market].lines]


def bets_on_any_line(views: Sequence[View], *, large: str = LEAVE_OUT, share: float = CAUTION * T_START) -> dict[str, Bet]:
    """As ``bets_at_looks`` with every line of my bookmaker. The line is chosen at the look: the highest shown chance, then the
    lowest line. Whether it can still be bet five minutes later is not known then."""
    found: dict[str, Bet] = {}
    if not views:
        return found
    chances = np.asarray([np.where(view.takes(large, share), np.nan_to_num(view.seen.chance(share)), 0.0) for view in views])
    for place, look in enumerate(LOOKS):
        best = int(np.flatnonzero(chances[:, place] >= chances[:, place].max() - SMALL)[0])
        if chances[best, place] > 0 and views[best].holds(large, share)[place]:
            found[look] = views[best].bet(place, look, share)
    return found


def first_bet(bets: Mapping[str, Bet]) -> Bet | None:
    """One bet for each game and market: that of the earliest look."""
    return next((bets[look] for look in LOOKS if look in bets), None)


def view_all_the_time(history: GameHistory, book: str, market: str, value: LineValue) -> View | None:
    """My main line at the looks and at every moment of the last 12 hours at which something changed."""
    books = [history.books.get(name, {}).get(market) for name in (book, PINNACLE)]
    if None in books:
        return None
    looks, moments = look_moments(history), np.union1d(books[0].moments, books[1].moments)
    return view_of(history, book, market, value, np.union1d(looks, moments[(moments > looks[0]) & (moments + DELAY < history.cut)]))


def bet_any_time(view: View | None, *, large: str = LEAVE_OUT, share: float = CAUTION * T_START) -> Bet | None:
    """The first bet of somebody who looks again at every change of a price, with the same five minutes before the bet.

    The looks are among these moments, so this is an upper limit for them.
    """
    if view is None:
        return None
    good = np.flatnonzero(view.takes(large, share) & view.holds(large, share))
    return view.bet(int(good[0]), ANY, share) if len(good) else None


def each_market(history: GameHistory, values: Mapping[str, LineValue]) -> Iterator[tuple[str, str, LineValue]]:
    """Every bookmaker of mine and market of a game with the value of a point."""
    for book in OWN:
        for market in history.books.get(book, {}):
            yield book, market, values[GROUP[market]]
