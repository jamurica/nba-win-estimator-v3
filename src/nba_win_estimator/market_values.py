"""What I type beside the lines, checked and read back: odds, the winner, the handicap and the market line. No Streamlit.

Everything is kept in ``market_store`` by game and market, and every reader takes the state before a moment, usually the
tipoff. A handicap is always written for the home team, and a margin is home points minus away points, overtime included.
None of these values changes a forecast, a stored price or a grade.
"""

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from . import market_store
from .closing_lines import window_error
from .current_data import utc_datetime
from .market_store import CLOSE, IDENTITY, OTHER, OWN, Change, Entry, MarketError
from .q1_market import q1_line
from .v41_market import market_line

FULL, HANDICAP, WINNER = "full", "handicap", "winner"
Q1 = ("q1_total", "q1_home", "q1_away")
LINED = (FULL, *Q1, HANDICAP)
MARKETS = (*LINED, WINNER)
NAMES = {FULL: "Total", "q1_total": "Q1 total", "q1_home": "Q1 home", "q1_away": "Q1 away", HANDICAP: "Handicap",
         WINNER: "Winner"}
# The two sides of each market: the side of the first odds and that of the second.
SIDES = {**dict.fromkeys((FULL, *Q1), ("OVER", "UNDER")), HANDICAP: ("HOME", "AWAY"), WINNER: ("HOME", "AWAY")}
WIN, LOSS, PUSH = "WIN", "LOSS", "PUSH"

LOWEST_ODDS, HIGHEST_ODDS = 1.01, 1000.0
SUM_LOW, SUM_HIGH = 1.00, 1.15  # Outside, the odds of a pair are probably mistyped.
HANDICAP_LIMIT = 60.0
MOST_BOOKS = 200
TOGETHER = timedelta(minutes=10)
RADAR_GAP, CHECK_GAP = 1.5, 3.0  # Points between my line and the market line.
MANUAL = "manual"
SMALL = 1e-9


# --- Typing ----------------------------------------------------------------------------------------------------


def half_point(text: str | None) -> str:
    """What a line field of my own bookmaker becomes: a whole number typed without a decimal gets ".5".

    221 becomes 221.5 and -4 becomes -4.5; 221.0 and 221,0 stay a whole line. Anything else is left as typed.
    """
    typed = str(text or "").strip().replace("−", "-").replace(",", ".").replace(" ", "")
    digits = typed.lstrip("+-")
    if digits.isascii() and digits.isdigit() and len(typed) - len(digits) <= 1:
        return f"{typed}.5"
    return typed


def typed_line(text: object, name: str) -> float | None:
    """A line from a text field; None when it is empty."""
    if text is None or not str(text).strip():
        return None
    try:
        value = float(str(text).strip().replace("−", "-").replace(",", ".").replace(" ", ""))
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        raise MarketError(f"{name}: {str(text).strip()!r} is not a number")
    return value


def shown_line(value: float | None) -> str:
    """A saved line as its field shows it, so that opening a page changes nothing."""
    return "" if value is None else f"{value:.1f}"


def check_line(value: float, market: str) -> float:
    if market == FULL:
        found = market_line(value)
    elif market in Q1:
        found = q1_line(value, {"q1_total": "total", "q1_home": "home", "q1_away": "away"}[market])
    else:
        if abs(value) > HANDICAP_LIMIT or not (2 * value).is_integer():
            raise MarketError(f"The handicap must be a multiple of 0.5 between -{HANDICAP_LIMIT:.0f} and {HANDICAP_LIMIT:.0f}")
        found = value
    if found is None:
        raise MarketError(f"Enter the {NAMES[market].lower()} line")
    return float(found) + 0.0  # No minus zero.


def check_odds(value: float | None, name: str) -> float | None:
    if value is None:
        return None
    if not LOWEST_ODDS <= value <= HIGHEST_ODDS:
        raise MarketError(f"{name}: decimal odds are between {LOWEST_ODDS:.2f} and {HIGHEST_ODDS:.0f}")
    return float(value)


def implied_sum(first: float | None, second: float | None) -> float | None:
    return None if first is None or second is None else 1 / first + 1 / second


def odds_question(first: float | None, second: float | None) -> str:
    """Why a pair of odds should be looked at again, or an empty text."""
    total = implied_sum(first, second)
    if total is None or SUM_LOW - SMALL <= total <= SUM_HIGH + SMALL:
        return ""
    return (f"The two odds imply {total:.1%} together. " + (
        "Below 100% a bookmaker would lose money" if total < SUM_LOW else "Above 115% the margin is unusually high")
        + ": check both numbers.")


def fair_chances(first: float | None, second: float | None) -> tuple[float, float] | None:
    """The bookmaker's chances with the margin removed in proportion; None without both odds."""
    total = implied_sum(first, second)
    return None if total is None else (1 / first / total, 1 / second / total)


# --- Changes ---------------------------------------------------------------------------------------------------


def key(game: Mapping, market: str) -> str:
    return f"{market_store.game_key(game)}|{market}"


def _identity(game: Mapping, market: str) -> dict:
    return {**{name: game.get(name) for name in IDENTITY}, "market": market}


def _change(entries: Iterable[Entry], kind: str, name: str, body: Mapping) -> Change | None:
    entry = market_store.latest(entries, kind).get(name)
    if entry is not None and dict(entry.body) == dict(body):
        return None
    return Change(kind, name, body, entry.revision if entry else 0)


def own_change(entries: Iterable[Entry], game: Mapping, market: str, line: float | None, first: float | None,
               second: float | None, origin: Mapping[str, str] | None = None) -> Change | None:
    """My bookmaker's line and odds of one market; None when nothing changed. Empty fields withdraw what was there.

    ``origin`` says where the values came from and at which bookmaker, and for a fetched line when it was fetched. The same
    values keep the origin they were first saved with, unless a fetch brought them again.
    """
    label = NAMES[market]
    sides = ("over", "under") if SIDES[market][0] == "OVER" else ("home", "away")
    first, second = (check_odds(value, f"{label}, {side} odds") for value, side in zip((first, second), sides, strict=True))
    if market != WINNER:
        if line is None and (first is not None or second is not None):
            raise MarketError(f"{label}: enter the line of these odds")
        line = None if line is None else check_line(line, market)
    body = {**_identity(game, market), "line": line, "first": first, "second": second}
    held = market_store.latest(entries, OWN).get(key(game, market))
    if held is None and line is None and first is None and second is None:
        return None
    if held is not None and all(held.body[name] == body[name] for name in ("line", "first", "second")) \
            and "at_utc" not in (origin or {}):
        return None
    return _change(entries, OWN, key(game, market), {**body, **(origin or {})})


def other_change(entries: Iterable[Entry], game: Mapping, market: str, line: float | None, books: int | None,
                 own_line: float | None, own_at: datetime | None, *, checked: bool = False, now: datetime | None = None,
                 ) -> Change | None:
    """The market line of the total or the handicap, with my line beside it and the time that line was last looked at."""
    entry = market_store.latest(entries, OTHER).get(key(game, market))
    if line is None:
        return None if entry is None or entry.body["line"] is None else Change(
            OTHER, entry.key, {**entry.body, "line": None, "books": None, "checked": False}, entry.revision)
    if books is not None and not (float(books).is_integer() and 1 <= books <= MOST_BOOKS):
        raise MarketError(f"The number of bookmakers is a whole number from 1 to {MOST_BOOKS}")
    line, books = check_line(line, market), None if books is None else int(books)
    same = entry is not None and entry.body["line"] == line
    both = same and entry.body["own_line"] == own_line  # The two lines that an earlier look was about.
    known = both and bool(entry.body["checked"])
    if same and now is None and entry.body["books"] == books and (known or not checked):
        return None  # Nothing typed: a new look at my line alone says nothing about the market line.
    body = {**_identity(game, market), "line": line, "books": books, "own_line": own_line,
            "own_at_utc": market_store.text(own_at) if own_at else entry.body["own_at_utc"] if both else None,
            "checked": checked or known}
    # ``at_utc`` makes a confirmation of the same two lines a new revision. Another number of bookmakers keeps the last one.
    at = market_store.text(now) if now else entry.body.get("at_utc") if same else None
    return Change(OTHER, key(game, market), {**body, **({"at_utc": at} if at else {})},
                  entry.revision if entry else 0)


def closing_change(entries: Iterable[Entry], game: Mapping, market: str, *, line: float | None = None,
                   first: float | None = None, second: float | None = None, now: datetime) -> Change | None:
    """The closing odds of the winner or the closing handicap, typed in the window of the other closing lines."""
    name = f"{key(game, market)}|{MANUAL}"
    if line is None and first is None and second is None:
        entry = market_store.latest(entries, CLOSE).get(name)
        if entry is None or entry.body.get("withdrawn"):
            return None
        if problem := window_error(utc_datetime(game["tipoff_utc"]), now):
            raise MarketError(problem)
        return Change(CLOSE, name, {**entry.body, "withdrawn": True}, entry.revision)
    if market == WINNER and (first is None or second is None):
        raise MarketError("Closing odds of the winner: enter both teams")
    body = {**_identity(game, market), "source": MANUAL, "line": None if line is None else check_line(line, market),
            "first": check_odds(first, "Closing odds, home"), "second": check_odds(second, "Closing odds, away")}
    change = _change(entries, CLOSE, name, body)
    if change is not None and (problem := window_error(utc_datetime(game["tipoff_utc"]), now)):
        raise MarketError(problem)
    return change


# --- Reading back ----------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Own:
    """My bookmaker's line and odds of one market, with the time each was last typed."""

    market: str
    line: float | None
    first: float | None
    second: float | None
    line_at: datetime  # When I typed the line, or when it was fetched.
    revision: int
    source: str = ""  # MANUAL, or the source of a fetched line; empty before v5.9.0.
    book: str = ""  # The bookmaker: its name when I typed the line, its name at the source when it was fetched.
    odds_at: datetime | None = None  # When the line got its present odds: a new price for the same line has its own time.
    saved_at: datetime | None = None  # When the line was saved, also a fetched one.

    def odds(self, side: str) -> float | None:
        return self.first if side == SIDES[self.market][0] else self.second


@dataclass(frozen=True, slots=True)
class Other:
    market: str
    line: float
    books: int | None
    own_line: float | None
    own_at: datetime | None
    checked: bool
    line_at: datetime
    revision: int
    source: str = ""  # Empty: typed by hand.


def before(entries: Iterable[Entry], moment: datetime | None) -> list[Entry]:
    """What was saved before ``moment``: at tipoff itself it is too late."""
    return [entry for entry in entries if moment is None or entry.recorded_at < moment]


@dataclass(slots=True)
class Values:
    """The state of the file at one moment, by game and market."""

    own: dict[str, Own] = field(default_factory=dict)
    other: dict[str, Other] = field(default_factory=dict)
    first_other: dict[str, datetime] = field(default_factory=dict)


def read_values(entries: Iterable[Entry]) -> Values:
    """Every typed line and pair of odds in its newest revision."""
    found = Values()
    since: dict[tuple[str, str], tuple[object, datetime]] = {}
    priced: dict[str, tuple[object, datetime]] = {}
    for entry in entries:
        if entry.kind not in (OWN, OTHER):
            continue
        body, slot = entry.body, (entry.kind, entry.key)
        # A new price for the same line is no new look at the line; a confirmation is one.
        mark = (body["line"], body.get("at_utc"))
        if slot not in since or since[slot][0] != mark:
            since[slot] = mark, entry.recorded_at
        at = since[slot][1]
        if entry.kind == OWN:
            if body.get("at_utc"):  # The time that counts for a fetched line is the time of fetching.
                at = min(entry.recorded_at, utc_datetime(body["at_utc"]))
            odds = (*mark, body["first"], body["second"])
            if entry.key not in priced or priced[entry.key][0] != odds:
                priced[entry.key] = odds, at if body.get("at_utc") else entry.recorded_at
            found.own[entry.key] = Own(body["market"], body["line"], body["first"], body["second"], at, entry.revision,
                                       body.get("source", ""), body.get("book", ""), priced[entry.key][1], since[slot][1])
        elif body["line"] is None:
            found.other.pop(entry.key, None)
        else:
            found.other[entry.key] = Other(body["market"], body["line"], body["books"], body["own_line"],
                                           utc_datetime(body["own_at_utc"]) if body["own_at_utc"] else None,
                                           bool(body["checked"]), at, entry.revision)
    return found


@dataclass(frozen=True, slots=True)
class Gap:
    """My line beside the market line of one game."""

    market: str
    mine: float
    line: float
    books: int | None
    together: bool
    checked: bool
    source: str = ""  # Where the market line came from; empty: typed by hand.

    @property
    def size(self) -> float:
        return self.line - self.mine if self.market == FULL else self.mine - self.line

    @property
    def side(self) -> str:
        """The side my bookmaker's line favours: an over below the market, and the home team with more points added."""
        return SIDES[self.market][0 if self.size > 0 else 1]

    @property
    def shown(self) -> bool:
        return self.together and abs(self.size) >= RADAR_GAP - SMALL

    @property
    def unchecked(self) -> bool:
        return abs(self.size) >= CHECK_GAP - SMALL and not self.checked


def gap_of(own: Own | None, other: Other | None) -> Gap | None:
    """Both lines of one market. They are together when mine was typed, or confirmed, within ten minutes of the other."""
    if own is None or other is None or own.line is None:
        return None
    times = [own.line_at] + ([other.own_at] if other.own_at and other.own_line == own.line else [])
    together = any(abs(other.line_at - at) <= TOGETHER for at in times)
    return Gap(own.market, own.line, other.line, other.books, together, other.checked and other.own_line == own.line,
               other.source)


@dataclass(frozen=True, slots=True)
class Closing:
    """A closing line or pair of odds of one market, with the time it was first entered."""

    market: str
    source: str
    line: float | None
    first: float | None
    second: float | None
    first_at: datetime
    at: datetime
    bookmaker: str = ""
    price_at: str = ""


def closings(entries: Iterable[Entry], game: Mapping, market: str) -> Closing | None:
    """The closing value of the handicap or the winner: the one typed by hand, else the one of the reference bookmaker."""
    prefix, found = f"{key(game, market)}|", {}
    for entry in entries:
        if entry.kind != CLOSE or not entry.key.startswith(prefix):
            continue
        source, body = entry.key.removeprefix(prefix), entry.body
        if source.startswith("own:"):  # My own bookmaker's line is only a description.
            continue
        if body.get("withdrawn"):
            found.pop(source, None)
            continue
        first_at = found[source].first_at if source in found else entry.recorded_at
        found[source] = Closing(market, source, body["line"], body["first"], body["second"], first_at, entry.recorded_at,
                                body.get("bookmaker") or "", body.get("price_at_utc") or "")
    return found.get(MANUAL) or next(iter(found.values()), None)


# --- Money and results -----------------------------------------------------------------------------------------


def expected(chance: float, odds: float) -> float:
    return chance * odds - 1


def settle(market: str, side: str, line: float | None, home: int, away: int) -> str:
    """The result of a bet on a full-game total, a handicap or the winner, from the final score, overtime included."""
    if market == WINNER:
        value = home - away
    elif market == HANDICAP:
        value = home - away + line
    elif market == FULL:
        value = home + away - line
    else:
        raise ValueError(f"No final score settles {market!r}")
    if side not in SIDES[market]:
        raise ValueError(f"Unknown side {side!r}")
    if abs(value) < SMALL:
        return PUSH
    return WIN if (value > 0) == (side == SIDES[market][0]) else LOSS


def profit(result: str, odds: float) -> float:
    return {WIN: odds - 1, LOSS: -1.0, PUSH: 0.0}[result]


def movement(market: str, side: str, mine: float, closing: float) -> float:
    """How far the closing line went the side's way, in points."""
    moved = closing - mine if market == FULL else mine - closing
    return moved if side == SIDES[market][0] else -moved
