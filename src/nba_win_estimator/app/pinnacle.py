"""My lines beside Pinnacle's of the same minutes, compared by their chances. No Streamlit here.

A line says little without its odds: 25.5 at 2.05 / 1.80 is nearly 25. So the two are compared by the chance of over:

    p_mine      from my two odds, the margin taken out in proportion
    p_pinnacle  the same from Pinnacle at my line; when it does not show my line, at its nearest one, and d per point between
    gap         (p_pinnacle - p_mine) / d, in points; above 0 it favours over

The gap enters the rules of ``real_chance``: ten minutes apart at most, the share t, the larger of two moves, the check of
large gaps. The chance of a side starts at p_mine, never above one half, so what my own odds say already is in the start
and only the rest is in the gap: 25.5 at 2.05 / 1.80 against 24.5 at even odds is a gap of 0.5 points and not of 1.0.

Pinnacle has a share t of its own. The closing line is Pinnacle's too, so these pairs only show whether Pinnacle moves
towards my bookmaker, never that Pinnacle is right. They may lower t below its start, and never raise it above.

Of a gap in favour of a side only CAUTION x t counts. In the simulation of Stage 23B the full t showed a chance about two
percentage points too high on the sides that qualify, when Pinnacle errs more than my bookmaker: the largest of many gaps
is often an error. With two thirds of it, and noise that gives gaps like those of the measured evening, the shown chance was
not above the true one, or by less than one point. When only Pinnacle makes gross errors no share helps, but a second look at
both lines does.
"""

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from .. import bets_store, market_store, market_values, odds_source, pregame
from ..current_data import utc_datetime
from ..line_value import LineValue
from ..market_store import OWN, Entry
from ..market_values import Own
from ..pregame import Offer, Quote
from .real_chance import (
    EVEN,
    GROUP,
    MIN_GAP,
    T_START,
    TOGETHER,
    Closed,
    Pair,
    SecondLine,
    Share,
    family,
    learn,
    needs_check,
)
from .summary import LOST, WON, Line

NAME = "Pinnacle"
FAMILY = "pinnacle_"  # Before the family in the key of a stored reading of t. Older versions do not look at these.
SMALL = 1e-9
CAUTION = 2 / 3  # The part of t that a gap in favour of a side is worth.

# What can be said about one line of mine. Only USED moves a chance up. BARE: neither of my odds is known, so a gap in a
# side's favour may be nothing but the odds that I did not type.
USED, CHECK, BARE, APART, GONE, CHANGED, FAR, MISSING = "used", "check", "bare", "apart", "gone", "changed", "far", "missing"
SHOWN = (USED, CHECK, BARE)  # Those of the table of the evening.
COUNTS = (*SHOWN, FAR)  # A gap against a side always counts, also one that is too large to believe in its favour.


def is_pinnacle(book: str) -> bool:
    """Whether a bookmaker's name that I typed means Pinnacle."""
    return "pinnacle" in book.casefold()


# --- The sums, also for whole arrays ---------------------------------------------------------------------------


def moved_chance(p_over, from_line, to_line, d: float):
    """The chance of over at ``to_line`` when it is ``p_over`` at ``from_line``."""
    return p_over + d * (from_line - to_line)


def gap_points(p_mine, p_other, d: float):
    """How many points the other bookmaker's view is above mine. Above 0 it favours over."""
    return (p_other - p_mine) / d


# --- One line --------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Compared:
    """My line and Pinnacle's of one market."""

    line: Line
    verdict: str
    at: datetime  # When my line was last seen.
    book: str = ""  # My bookmaker, empty when it is not known.
    fetched: bool = False  # Whether my line came from a fetch.
    first: float | None = None  # My odds: over and under.
    second: float | None = None
    p_mine: float = EVEN  # Of over.
    assumed: str = ""  # What was assumed because odds are missing.
    other: float | None = None  # Pinnacle's line that was compared.
    other_first: float | None = None
    other_second: float | None = None
    other_at: datetime | None = None
    p_other: float | None = None  # Of over at my line.
    gap: float | None = None  # In points, above 0 favours over.

    @property
    def key(self) -> tuple[str, str, str]:
        return self.line.key

    @property
    def side(self) -> str:
        """The side that the gap favours; empty without one."""
        return "" if self.gap is None or abs(self.gap) < SMALL else "OVER" if self.gap > 0 else "UNDER"

    def odds(self, side: str) -> float | None:
        return self.first if side == "OVER" else self.second

    def likely_odds(self, side: str) -> float:
        """The odds of a side. When only the other side's are known, those that fit them: equal sides pay the usual odds, so
        2 / usual = 1 / over + 1 / under."""
        if (known := self.odds(side)) or not (self.first or self.second):
            return known or self.line.odds
        chance = self.p_mine if side == "OVER" else 1 - self.p_mine
        return max(1.01, EVEN * min(self.line.odds, 1 / EVEN) / chance)

    def toward(self, side: str) -> float:
        """The gap in favour of a side; below 0 it speaks against it."""
        return 0.0 if self.gap is None else self.gap if side == "OVER" else -self.gap

    def start(self, side: str) -> float:
        """Where the chance of a side starts: what my own odds say, never above one half."""
        return min(EVEN, self.p_mine if side == "OVER" else 1 - self.p_mine)

    def points(self, side: str, share: Share, move: float, reach: float) -> float:
        """The net points for a side: the larger of the closing-line move and the share of a gap in its favour, or the
        move less the share of a gap against it. A gap that waits for my check, for my odds or for a nearer line counts only
        against a side."""
        gap = self.toward(side)
        if self.verdict not in COUNTS or (self.verdict != USED and gap > 0):
            return min(max(move, 0.0), reach)
        if gap >= 0:
            return min(max(move, CAUTION * share.t * gap), reach)
        return min(max(move, 0.0), reach) - max(share.t, T_START) * min(-gap, reach)

    def chance(self, side: str, share: Share, value: LineValue, move: float = 0.0) -> float:
        return max(0.0, self.start(side) + value.d * self.points(side, share, move, value.reach))

    @property
    def times(self) -> tuple[datetime, ...]:
        return (self.at,) if self.other_at is None or self.verdict not in COUNTS else (self.at, self.other_at)


def my_chance(first: float | None, second: float | None, usual: float) -> tuple[float, str]:
    """The chance of over from my odds, and what is assumed. ``usual`` are the odds of two equal sides."""
    if fair := market_values.fair_chances(first, second):
        return fair[0], ""
    equal = min(usual, 1 / EVEN)
    if first or second:
        p = min(max(EVEN * equal / (first or second), 0.02), 0.98)
        name = "over" if first else "under"
        return (p if first else 1 - p), f"only the odds of {name} are known, so equal sides are taken to pay {usual:.2f}"
    return EVEN, "your odds are not known, so both sides are taken as equal"


def _compare(line: Line, at: datetime, odds: tuple[float | None, float | None], quote: Quote | None, quote_at: datetime | None,
             value: LineValue, *, together: bool, checked: bool, book: str = "", fetched: bool = False) -> Compared:
    """``quote`` is Pinnacle's line nearest to mine; its odds may be missing when I typed it (``quote.first`` 0)."""
    p_mine, assumed = my_chance(*odds, line.odds)
    known = {"book": book, "fetched": fetched, "first": odds[0], "second": odds[1], "p_mine": p_mine, "assumed": assumed}
    if quote is None:
        return Compared(line, MISSING, at, **known)
    typed = not quote.first
    known |= {"other": quote.line, "other_first": None if typed else quote.first, "other_second": None if typed else quote.second,
              "other_at": quote_at}
    if not together:
        return Compared(line, APART, at, **known)
    p_other = moved_chance(EVEN if typed else quote.over, quote.line, line.line, value.d)
    gap = gap_points(p_mine, p_other, value.d)
    verdict = (FAR if abs(quote.line - line.line) > value.reach + SMALL else BARE if not odds[0] and not odds[1]
               else CHECK if needs_check(line.market, gap) and not checked else USED)
    return Compared(line, verdict, at, **known, p_other=p_other, gap=gap)


# --- Tonight ---------------------------------------------------------------------------------------------------


def _name(line: Line) -> str:
    return f"{line.fixture_id}|{line.game_date}|{line.away}|{line.home}"


def _game(line: Line) -> dict[str, str]:
    return {"fixture_id": line.fixture_id, "game_date": line.game_date, "away_team_id": line.away, "home_team_id": line.home}


def _held(entries: Iterable[Entry]) -> dict[str, list[Entry]]:
    """My lines and my checks of large gaps, by game."""
    held: dict[str, list[Entry]] = defaultdict(list)
    for entry in entries:
        if entry.kind in (OWN, market_store.CHECKED):
            held["|".join(entry.key.split("|")[:4])].append(entry)
    return held


def _looks(bets: Iterable[Entry]) -> dict[str, list[tuple[float, datetime]]]:
    """The times at which I said that a line of mine still stands."""
    found: dict[str, list[tuple[float, datetime]]] = defaultdict(list)
    for entry in bets:
        if entry.kind == bets_store.CHECK:
            found[entry.key].append((entry.body["line"], utc_datetime(entry.body["at_utc"])))
    return found


def _typed(line: Line, seconds: Iterable[SecondLine]) -> SecondLine | None:
    """Pinnacle's line as I typed it myself."""
    return max((one for one in seconds if (one.fixture_id, one.game_date, one.market) == line.key and is_pinnacle(one.book)),
               key=lambda one: one.typed_at, default=None)


def tonight(lines: Iterable[Line], entries: Iterable[Entry], offers: Sequence[Offer], seconds: Iterable[SecondLine],
            bets: Iterable[Entry], values: Mapping[str, LineValue], now: datetime) -> dict[tuple[str, str, str], Compared]:
    """Every line of ``lines`` beside Pinnacle's newest one, as it was known at ``now``.

    My fetched line counts as seen again at the last fetch that still shows it, with the odds of that fetch. When my
    bookmaker no longer shows it, nothing is compared until I take the new line. A line that I typed is confirmed by me
    alone. A Pinnacle line that I typed after the last fetch wins over it.

    Odds are half of the comparison. So a line stands beside Pinnacle's only from the moment at which it had its present
    odds, and my look at a large gap holds only for odds that were there when I looked.
    """
    entries = [entry for entry in entries if entry.recorded_at <= now]
    held, looks = _held(entries), _looks(entry for entry in bets if entry.recorded_at <= now)
    offers, seconds, found = [offer for offer in offers if offer.at <= now], list(seconds), {}
    for line in lines:
        name, game, mine = _name(line), _game(line), market_values.before(held.get(_name(line), ()), line.tipoff)
        own = market_values.read_values(mine).own.get(f"{name}|{line.market}")
        day = pregame.of_day(offers, game)
        times, odds, book, fetched, state = _mine(line, own, day, looks.get("|".join(line.key), ()))
        at = max(times)
        if state:
            found[line.key] = Compared(line, state, at, book, fetched, *odds, my_chance(*odds, line.odds)[0])
            continue
        offer, typed = pregame.newest(day, pregame.REFERENCE, line.tipoff), _typed(line, seconds)
        value = values[GROUP[line.market]]
        if typed is not None and (offer is None or typed.typed_at > offer.at):
            quote, seen = Quote(typed.line, 0.0, 0.0), typed.typed_at
            checked = typed.checked and typed.my_line == line.line and seen >= min(times)
        elif offer is not None:
            quote, seen = _beside(offer, name, line), offer.at
            checked = quote is not None and pregame.is_checked(mine, game, line.market, line.line, quote.line, max(seen, min(times)))
        else:
            quote, seen, checked = None, None, False
        together = seen is not None and any(abs(seen - moment) <= TOGETHER for moment in times)
        found[line.key] = _compare(line, at, odds, quote, seen, value, together=together, checked=checked, book=book, fetched=fetched)
    return found


def _beside(offer: Offer, name: str, line: Line) -> Quote | None:
    """Pinnacle's odds of my line, or of its line nearest to it. None while it has its main line closed."""
    near = offer.nearest(name, line.market, line.line)
    return near and (offer.at_line(name, line.market, line.line) or near)


def _mine(line: Line, own: Own | None, day: Sequence[Offer], looks: Iterable[tuple[float, datetime]],
          ) -> tuple[list[datetime], tuple[float | None, float | None], str, bool, str]:
    """The times at which my line was seen with its present odds, these odds, its bookmaker, whether it was fetched, and why
    it cannot be compared."""
    looks = [seen for value, seen in looks if value == line.line]
    other = own is not None and own.line is not None and abs(own.line - line.line) >= SMALL
    if other and own.source and own.saved_at > line.entered:
        return [line.entered, *looks], (None, None), pregame.book_name(own.book), own.source == odds_source.SOURCE, CHANGED
    if own is None or own.line is None or other:  # Another line from before this one, or saved by a version before v5.9.0.
        return [line.entered, *looks], (None, None), "", False, ""
    book, fetched = pregame.book_name(own.book), own.source == odds_source.SOURCE
    seen, odds, state = own.odds_at, (own.first, own.second), ""
    # My look confirms the line. For a fetched one it cannot bring back older odds, or a line that is no longer shown.
    if fetched and (offer := pregame.newest(day, own.book, line.tipoff)) is not None and offer.at > seen:
        quote = offer.at_line(_name(line), line.market, line.line)
        if quote is None:
            state = GONE
        else:
            seen, odds = offer.at, (quote.first, quote.second)
    return [seen, *(moment for moment in looks if moment > seen)], odds, book, fetched, state


# --- What it learned, and how it ended -------------------------------------------------------------------------


def history(lines: Iterable[Line], entries: Iterable[Entry], offers: Iterable[Offer], seconds: Iterable[SecondLine],
            values: Mapping[str, LineValue], now: datetime) -> list[Compared]:
    """Every line whose game has begun, beside Pinnacle at the moment at which I took it.

    That moment and not the last one before tipoff: the closing line is Pinnacle's, so near tipoff it would be compared
    with itself.
    """
    held, by_day, typed = _held(entries), defaultdict(list), defaultdict(list)
    for offer in offers:
        if offer.bookmaker == pregame.REFERENCE:
            by_day[offer.day].append(offer)
    for one in seconds:
        if is_pinnacle(one.book):
            typed[one.fixture_id, one.game_date, one.market].append(one)
    found = []
    for line in lines:
        if line.tipoff > now or not (by_day[line.game_date] or line.key in typed):
            continue
        name, game, mine = _name(line), _game(line), market_values.before(held.get(_name(line), ()), line.tipoff)
        at, odds = _taken(line, [entry for entry in mine if entry.kind == OWN and entry.key == f"{name}|{line.market}"])
        near = [offer for offer in by_day[line.game_date] if abs(offer.at - at) <= TOGETHER and offer.at < line.tipoff]
        value = values[GROUP[line.market]]
        if near:
            offer = min(near, key=lambda one: (abs(one.at - at), one.at))
            quote = _beside(offer, name, line)
            checked = quote is not None and pregame.is_checked(mine, game, line.market, line.line, quote.line, max(at, offer.at))
            found.append(_compare(line, at, odds, quote, offer.at, value, together=True, checked=checked))
        elif one := _typed(line, typed.get(line.key, ())):
            found.append(_compare(line, at, odds, Quote(one.line, 0.0, 0.0), one.typed_at, value, together=abs(one.typed_at - at) <= TOGETHER,
                                  checked=one.checked and one.my_line == line.line))
    return found


def _taken(line: Line, rows: Sequence[Entry]) -> tuple[datetime, tuple[float | None, float | None]]:
    """When I took this line and at which odds. Odds that came later than ten minutes after it are not those I took."""
    own = market_values.read_values(rows).own
    now_mine = next(iter(own.values()), None)
    if now_mine is None or now_mine.line is None or abs(now_mine.line - line.line) >= SMALL:
        return line.entered, (None, None)
    run: list[Entry] = []  # The last unbroken run of revisions with this line, oldest first.
    for entry in rows:
        run = [*run, entry] if entry.body["line"] == now_mine.line else []
    start = run[0].recorded_at
    first = next((entry for entry in run if entry.body["first"] and entry.body["second"] and entry.recorded_at - start <= TOGETHER), run[0])
    at = utc_datetime(first.body["at_utc"]) if first.body.get("at_utc") else first.recorded_at
    return min(at, first.recorded_at), (first.body["first"], first.body["second"])


def shares(past: Iterable[Compared], closed: Iterable[Closed], values: Mapping[str, LineValue], bets: Iterable[Entry],
           now: datetime) -> dict[str, Share]:
    """The share t for Pinnacle, from the A and B lines with a closing line, by the rules of ``real_chance.learn``."""
    ends, found = {tuple(line.key.split("|")): line for line in closed if line.closed_at is not None}, []
    for one in past:
        line = ends.get(one.key)
        if line is None or one.verdict != USED or abs(one.gap) < MIN_GAP - SMALL:
            continue
        fair = one.line.line + (one.p_mine - EVEN) / values[GROUP[one.line.market]].d  # The line at which my odds would be even.
        found.append(Pair(line.key, line.fixture_id, line.market, NAME, one.gap, line.closing - fair,
                          (line.closed_at, line.tipoff, line.fixture_id, line.market)))
    return learn(sorted(found, key=lambda pair: pair.order), bets, now, prefix=FAMILY, top=T_START)


@dataclass(frozen=True, slots=True)
class Ended:
    """How the sides that a gap favoured ended. A description: no rule reads it."""

    name: str
    games: int = 0  # Lines, not games: one game may have several.
    won: int = 0
    lost: int = 0

    @property
    def share(self) -> float | None:
        return self.won / (self.won + self.lost) if self.won + self.lost else None


def record(past: Iterable[Compared]) -> list[Ended]:
    """All gaps of half a point or more, and those from which a large one starts."""
    rows = {"full": "Full game", "q1": "First quarter"}
    counts: dict[tuple[str, bool], list[int]] = defaultdict(lambda: [0, 0, 0])
    for one in past:
        if one.verdict not in SHOWN or abs(one.gap) < MIN_GAP - SMALL or one.line.result is None:
            continue
        result = one.line.result
        if one.side != one.line.side:
            result = {WON: LOST, LOST: WON}.get(result, result)
        for large in (False, True) if needs_check(one.line.market, one.gap) else (False,):
            count = counts[family(one.line.market), large]
            count[0] += 1
            count[1] += result == WON
            count[2] += result == LOST
    return [Ended(f"{name}, {'a large gap' if large else 'half a point or more'}", *counts[key, large])
            for key, name in rows.items() for large in (False, True) if (key, large) in counts]


# --- The table of the evening ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Row:
    """One line of tonight with the side that Pinnacle favours."""

    compared: Compared
    odds: float  # Of the favoured side, before tax.
    known: bool  # Whether I know these odds, or the default ones stand in.
    chance: float
    needed: float
    pays: bool  # Whether the gap is large enough at these odds.
    pays_before_tax: bool = False

    @property
    def lowest_odds(self) -> float:
        return 1 / self.chance


def table(compared: Iterable[Compared], shares: Mapping[str, Share], values: Mapping[str, LineValue],
          keeps: Callable[[Compared], float], cap: float, chances: Mapping[tuple[str, str, str, str], float] | None = None) -> list[Row]:
    """The lines that could be compared, large gaps first. ``keeps`` is what the tax at the bookmaker of a line leaves, ``chances``
    are those of tonight's picks by line and side, so that this table and the proposal never name two numbers for one bet."""
    rows = []
    for one in compared:
        if one.verdict not in SHOWN:
            continue
        side = one.side or one.line.side
        odds, value = one.likely_odds(side), values[GROUP[one.line.market]]
        chance = (chances or {}).get((*one.key, side))
        if chance is None:
            chance = one.chance(side, shares[family(one.line.market)], value)
        real = min(odds * keeps(one), cap)
        rows.append(Row(one, odds, one.odds(side) is not None, chance, 1 / real, chance * real > 1 + SMALL,
                        chance * min(odds, cap) > 1 + SMALL))
    # A gap of one point is worth more in a team's Q1 line than in a full game, so the order goes by what it is worth.
    return sorted(rows, key=lambda row: (-round(abs(row.compared.gap) * values[GROUP[row.compared.line.market]].d, 9),
                                         row.compared.line.tipoff, row.compared.key))


def needed_gap(odds: float, t: float, value: LineValue) -> float | None:
    """The gap in points from which a bet at even chances pays at these real odds when the share ``t`` of it is real.
    None when it would have to be larger than the lines are ever compared."""
    gap = max(0.0, (1 / odds - EVEN) / value.d) / t if t > 0 else float("inf")
    return gap if gap <= value.reach + SMALL else None
