"""The chance that a bet wins, from closing lines only. No Streamlit here.

The model's P(over) and EV are never used: past tests found no edge in them. A bet starts at 50%. It gets more only when
my lines have been better than the closing lines, or when a second bookmaker shows that my line is off:

    chance = 0.5 + d x move, where d is the gain per point of line (line_value.json)

The move from closing lines is read for three groups at 100, 200, 300... lines with a closing line, and only when at
least 80% of the lines whose time for a closing line is over have one. It is the lower end of the 99% interval of the
mean closing line value (``closing_lines.reading_interval``), never below 0. Between two readings the last one stays in force. This is a new use of closing
line value: the pre-registered reading on the Evaluation page is another question, about A and B totals together, and
gives one of three words, not a number of points.

The gap to a second bookmaker moves the fair line from mine towards the other by the share t. t starts at one half and
learns only from my own pairs of lines and their closing lines, never from wins and losses.
"""

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import numpy as np

from .. import bets_store
from ..bets_store import Change, Entry
from ..closing_lines import WINDOW, reading_interval
from ..current_data import utc_datetime
from ..freshness import FRESH_DATA
from ..line_value import FULL, Q1_TEAM, Q1_TOTAL, LineValue
from .coupons import CouponError, line_error
from .summary import MARKETS, Line, _number, _poland

GROUP = {"full": FULL, "q1_total": Q1_TOTAL, "q1_home": Q1_TEAM, "q1_away": Q1_TEAM}
GROUP_NAMES = {FULL: "Full-game total", Q1_TOTAL: "Q1 total", Q1_TEAM: "Q1, one team"}
_LABELS = {"Total": "full", "Q1 total": "q1_total", "Q1 home": "q1_home", "Q1 away": "q1_away"}  # Of clv_lines.csv.
READ_EVERY, COVERAGE = 100, 0.8
EVEN = 0.5

TOGETHER = timedelta(minutes=10)  # Two lines typed further apart may have been the same line at two times.
CHECK_GAP = {"full": 3.0}  # From this gap both lines have to be checked again; 1.5 for a Q1 line.
CHECK_GAP_Q1 = 1.5
MIN_GAP = 0.5
SMALL = 1e-9
T_START, T_RANGE, T_TRIALS, T_SEED = 0.5, (0.0, 0.9), 2000, 2027
T_LEVELS = (0.005, 0.995)  # Two-sided 99%, as z = 2.576.
FAMILIES = {"full": "Full game", "q1": "First quarter"}


def market_name(key: str) -> str:
    return next(market.short for market in MARKETS if market.key == key)


# --- Closing line value ----------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Closed:
    """One fresh A or B line of the closing-line export, as recorded."""

    fixture_id: str
    game_date: str
    market: str
    tipoff: datetime
    line: float
    side: str
    closing: float | None = None
    closed_at: datetime | None = None  # When the closing line was entered, in its present revision.

    @property
    def key(self) -> str:
        return f"{self.fixture_id}|{self.game_date}|{self.market}"

    @property
    def clv(self) -> float:
        """Closing minus my line for an over, my line minus closing for an under, as closing_lines.py defines it."""
        return self.closing - self.line if self.side == "OVER" else self.line - self.closing

    @property
    def order(self) -> tuple:
        return self.closed_at, self.tipoff, self.fixture_id, self.market


def read_closed(rows: Iterable[Mapping], now: datetime) -> list[Closed]:
    """The lines behind the readings as they were known at ``now``: a closing line entered later is not there yet."""
    found = []
    for row in rows:
        market, tipoff = _LABELS.get(row.get("market") or ""), _poland(row.get("tipoff_pl"))
        if market is None or tipoff is None or tipoff > now or row.get("data_status") != FRESH_DATA \
                or row.get("tier") not in ("A", "B") or row.get("side") not in ("OVER", "UNDER"):
            continue
        closing, closed_at = _number(row.get("closing_line")), _poland(row.get("closing_recorded_pl"))
        if closing is None or closed_at is None or closed_at > now:
            closing = closed_at = None
        found.append(Closed(row["fixture_id"], row["game_date"], market, tipoff, float(row["line"]), row["side"], closing,
                            closed_at))
    return found


@dataclass(frozen=True, slots=True)
class MoveReading:
    """One reading of a group: its first ``lines`` lines with a closing line, in the order they were entered."""

    group: str
    lines: int
    keys: tuple[str, ...]
    coverage: float  # Of the lines whose time for a closing line was over at that moment.
    mean: float
    low: float | None  # Lower end of the interval; None with too few dates for one.
    high: float | None = None

    @property
    def allowed(self) -> bool:
        return self.coverage >= COVERAGE

    @property
    def move(self) -> float:
        """The points used: the lower end, never below 0."""
        return max(0.0, self.low) if self.low is not None else 0.0

    def body(self) -> dict:
        return {"lines": self.lines, "keys": list(self.keys), "coverage": self.coverage, "mean": self.mean,
                "low": self.low, "high": self.high}


@dataclass(frozen=True, slots=True)
class GroupState:
    """Where a group stands: its last allowed reading and what is still missing for the next."""

    group: str
    closed: int = 0
    coverage: float | None = None  # Now; None while no line has run out of time.
    reading: MoveReading | None = None
    refused: tuple[int, ...] = ()  # Hundreds that were not read because too many closing lines were missing.
    fresh: tuple[MoveReading, ...] = ()  # Readings that are not stored yet.

    @property
    def move(self) -> float:
        return self.reading.move if self.reading else 0.0

    @property
    def next_at(self) -> int:
        return (self.closed // READ_EVERY + 1) * READ_EVERY


def _covered(lines: Iterable[Closed], moment: datetime) -> float | None:
    """The share with a closing line among the lines that can no longer get one."""
    over = [line for line in lines if line.tipoff + WINDOW < moment]
    if not over:
        return None
    return sum(line.closed_at is not None and line.closed_at <= moment for line in over) / len(over)


def _read(group: str, chosen: Sequence[Closed], keys: Sequence[str], coverage: float) -> MoveReading:
    values = [line.clv for line in chosen]
    found = reading_interval(values, [date.fromisoformat(line.game_date) for line in chosen])
    return MoveReading(group, len(keys), tuple(keys), coverage, sum(values) / len(values) if values else 0.0,
                       found["low"] if found else None, found["high"] if found else None)


def group_states(closed: Iterable[Closed], entries: Iterable[Entry], now: datetime) -> dict[str, GroupState]:
    """The state of the three groups at ``now``.

    A reading takes exactly the first 100, 200, 300... lines and is stored with their names, so that lines corrected or
    added later cannot change which lines it was made of. The closing lines themselves are used as they are now: a
    typing error that is put right also puts the reading right.
    """
    stored = {key: entry.body for key, entry in bets_store.latest(
        (entry for entry in entries if entry.recorded_at <= now), bets_store.READING).items()}
    by_group: dict[str, list[Closed]] = defaultdict(list)
    for line in closed:
        by_group[GROUP[line.market]].append(line)
    states = {}
    for group in GROUP_NAMES:
        lines = by_group[group]
        done = sorted((line for line in lines if line.closed_at is not None), key=lambda line: line.order)
        by_key = {line.key: line for line in done}
        hundreds = {count for count in range(READ_EVERY, len(done) + 1, READ_EVERY)}
        hundreds |= {int(key.split(":")[1]) for key in stored if key.startswith(f"{group}:")}
        readings, refused, fresh = [], [], []
        for count in sorted(hundreds):
            body = stored.get(f"{group}:{count}")
            if body is not None:
                chosen = [by_key[key] for key in body["keys"] if key in by_key]
                reading = _read(group, chosen, body["keys"], body["coverage"])
            else:
                chosen = done[:count]
                coverage = _covered(lines, chosen[-1].closed_at)
                reading = _read(group, chosen, [line.key for line in chosen], 1.0 if coverage is None else coverage)
                fresh.append(reading)
            if reading.allowed:
                readings.append(reading)
            else:
                refused.append(count)
        states[group] = GroupState(group, len(done), _covered(lines, now), readings[-1] if readings else None,
                                   tuple(refused), tuple(fresh))
    return states


def reading_changes(states: Mapping[str, GroupState], shares: "Mapping[str, Share]", prefix: str = "") -> list[Change]:
    """What stores the new readings, those that were refused included, so that they are never made again."""
    return [*(Change(bets_store.READING, f"{state.group}:{reading.lines}", reading.body())
              for state in states.values() for reading in state.fresh),
            *(Change(bets_store.READING, f"t:{prefix}{share.family}:{count}", {"keys": list(keys)})
              for share in shares.values() for count, keys in share.fresh.items())]


# --- A second bookmaker ----------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SecondLine:
    """Another bookmaker's line for a pick, with my line as it was when I typed it."""

    fixture_id: str
    game_date: str
    market: str
    book: str
    line: float
    typed_at: datetime
    my_line: float
    my_side: str
    my_line_at: datetime  # When that line was entered. A new price or new flags for it are no new look at the line.
    tipoff: datetime | None
    checked: bool = False  # I looked at both lines again because of a large gap.
    revision: int = 1
    checks: tuple[tuple[float, datetime], ...] = ()  # The times at which I confirmed a line of mine.

    @property
    def key(self) -> str:
        return second_key(self.fixture_id, self.game_date, self.market, self.book)

    def matches(self, my_line: float, my_line_at: datetime) -> bool:
        """Whether this line and mine were typed, or mine confirmed, at most ten minutes apart."""
        times = [my_line_at, *(at for line, at in self.checks if line == my_line)]
        if self.my_line == my_line:
            times.append(self.my_line_at)
        return any(abs(self.typed_at - at) <= TOGETHER for at in times)


def second_key(fixture_id: str, game_date: str, market: str, book: str) -> str:
    return "|".join((fixture_id, game_date, market, book.strip().casefold()))


def needs_check(market: str, gap: float) -> bool:
    return abs(gap) >= CHECK_GAP.get(market, CHECK_GAP_Q1) - SMALL


def second_body(line: Line, book: str, value: object, now: datetime, *, checked: bool = False) -> dict:
    """A typed second line, checked. ``CouponError`` lists what is wrong."""
    errors = []
    if not book.strip():
        errors.append("Enter the bookmaker's name")
    if problem := line_error(value, line.market):
        errors.append(problem)
    if line.tipoff <= now:
        errors.append("The game has started")
    if errors:
        raise CouponError(errors)
    return {"fixture_id": line.fixture_id, "game_date": line.game_date, "market": line.market, "book": book.strip()[:40],
            "line": float(value), "typed_at_utc": bets_store.text(now), "my_line": line.line, "my_side": line.side,
            "my_line_at_utc": bets_store.text(line.entered), "tipoff_utc": bets_store.text(line.tipoff), "checked": checked}


def check_change(entries: Iterable[Entry], line: Line, now: datetime) -> Change:
    """The change that stores "my line is still X" with the present time."""
    key = "|".join(line.key)
    entry = bets_store.latest(entries, bets_store.CHECK).get(key)
    return Change(bets_store.CHECK, key, {"line": line.line, "at_utc": bets_store.text(now)}, entry.revision if entry else 0)


def read_seconds(entries: Iterable[Entry], now: datetime) -> list[SecondLine]:
    """The newest line of each bookmaker for each pick typed by ``now`` and before the game, without the removed ones."""
    entries = [entry for entry in entries if entry.recorded_at <= now]
    checks: dict[str, list[tuple[float, datetime]]] = defaultdict(list)
    for entry in entries:
        if entry.kind == bets_store.CHECK:
            checks[entry.key].append((entry.body["line"], utc_datetime(entry.body["at_utc"])))
    found = []
    for entry in bets_store.latest(entries, bets_store.LINE).values():
        body = entry.body
        if body.get("removed"):
            continue
        pick = "|".join((body["fixture_id"], body["game_date"], body["market"]))
        found.append(SecondLine(
            body["fixture_id"], body["game_date"], body["market"], body["book"], body["line"],
            utc_datetime(body["typed_at_utc"]), body["my_line"], body["my_side"], utc_datetime(body["my_line_at_utc"]),
            utc_datetime(body["tipoff_utc"]) if body.get("tipoff_utc") else None, body["checked"], entry.revision,
            tuple(checks[pick])))
    return found


@dataclass(frozen=True, slots=True)
class Pair:
    """My line and another bookmaker's of the same minutes, with the closing line."""

    key: str
    fixture_id: str
    market: str
    book: str
    gap: float  # Second line minus mine.
    close: float  # Closing line minus mine.
    order: tuple

    @property
    def family(self) -> str:
        return family(self.market)


def family(market: str) -> str:
    return "full" if market == "full" else "q1"


def pairs(seconds: Iterable[SecondLine], closed: Iterable[Closed]) -> list[Pair]:
    """The pairs that t learns from: ten minutes apart at most, half a point or more, and closed."""
    lines = {line.key: line for line in closed if line.closed_at is not None}
    found = []
    for second in seconds:
        line = lines.get("|".join((second.fixture_id, second.game_date, second.market)))
        gap = second.line - second.my_line
        if line is None or abs(gap) < MIN_GAP or not second.matches(second.my_line, second.my_line_at) \
                or (needs_check(second.market, gap) and not second.checked):
            continue
        found.append(Pair(second.key, second.fixture_id, second.market, second.book, gap, line.closing - second.my_line,
                          (line.closed_at, line.tipoff, second.fixture_id, second.market, second.book.casefold())))
    return sorted(found, key=lambda pair: pair.order)


def slope(chosen: Sequence[Pair]) -> float:
    """The share of the gap that the closing line went, through the origin."""
    return sum(pair.gap * pair.close for pair in chosen) / sum(pair.gap ** 2 for pair in chosen)


def slope_interval(chosen: Sequence[Pair]) -> tuple[float, float]:
    """Its 99% interval, whole games resampled together."""
    top, bottom = defaultdict(float), defaultdict(float)
    for pair in chosen:
        top[pair.fixture_id] += pair.gap * pair.close
        bottom[pair.fixture_id] += pair.gap ** 2
    games = sorted(top)
    tops, bottoms = np.asarray([top[game] for game in games]), np.asarray([bottom[game] for game in games])
    drawn = np.random.default_rng(T_SEED).integers(len(games), size=(T_TRIALS, len(games)))
    low, high = np.quantile(tops[drawn].sum(axis=1) / bottoms[drawn].sum(axis=1), T_LEVELS).tolist()
    return low, high


@dataclass(frozen=True, slots=True)
class Share:
    """The share t of the gap that is taken for real, and what it was learned from."""

    family: str
    t: float = T_START
    high: float = T_START  # The upper end of the interval that moved t; the start value before.
    pairs: int = 0
    read_at: int = 0  # The last hundred that was read.
    slope: float | None = None  # Of every pair so far. Description only.
    books: Mapping[str, tuple[int, float]] = field(default_factory=dict)  # Pairs and slope by bookmaker. Description only.
    fresh: Mapping[int, tuple[str, ...]] = field(default_factory=dict)  # Readings that are not stored yet: their pairs.

    @property
    def next_at(self) -> int:
        return (self.pairs // READ_EVERY + 1) * READ_EVERY

    def mine_better(self, gap: float) -> float:
        """The points that my line is better than the fair one, when the gap is in my favour."""
        return self.t * abs(gap)

    def other_better(self, gap: float) -> float:
        """The points that the other line is better than the fair one. A larger t makes this smaller, so once t has been
        learned the upper end of its interval is used here."""
        return (1 - min(1.0, max(self.t, self.high))) * abs(gap)


def learn(found: Sequence[Pair], entries: Iterable[Entry] = (), now: datetime | None = None, *, prefix: str = "",
          top: float = T_RANGE[1]) -> dict[str, Share]:
    """t of the full game and of the first quarter. ``prefix`` keeps the stored readings of one bookmaker apart, and
    ``top`` is the highest t that its pairs may give.

    Read only at the first 100, 200, 300... pairs, which are stored by name like those of the closing-line readings.
    When the 99% interval of the slope lies wholly on one side of one half, t becomes its lower end, kept between 0 and
    0.9. Otherwise it stays as it was.
    """
    stored = {key: entry.body for key, entry in bets_store.latest(
        (entry for entry in entries if now is None or entry.recorded_at <= now), bets_store.READING).items()}
    shares = {}
    for name in FAMILIES:
        mine = [pair for pair in found if pair.family == name]
        by_key = {pair.key: pair for pair in mine}
        hundreds = {count for count in range(READ_EVERY, len(mine) + 1, READ_EVERY)}
        hundreds |= {int(key.split(":")[2]) for key in stored if key.startswith(f"t:{prefix}{name}:")}
        t, high, fresh = T_START, T_START, {}
        for count in sorted(hundreds):
            body = stored.get(f"t:{prefix}{name}:{count}")
            chosen = mine[:count] if body is None else [by_key[key] for key in body["keys"] if key in by_key]
            if body is None:
                fresh[count] = tuple(pair.key for pair in chosen)
            if not chosen:
                continue
            ends = slope_interval(chosen)
            if ends[0] > T_START or ends[1] < T_START:
                t, high = min(max(ends[0], T_RANGE[0]), top), ends[1]
        books: dict[str, list[Pair]] = defaultdict(list)
        for pair in mine:
            books[pair.book].append(pair)
        shares[name] = Share(name, t, high, len(mine), max(hundreds, default=0), slope(mine) if mine else None,
                             {book: (len(own), slope(own)) for book, own in sorted(books.items())}, fresh)
    return shares


# --- The chance of one pick ------------------------------------------------------------------------------------

NONE, MINE, OTHER, SAME, APART, CHECK_BOTH = "none", "mine", "other", "same", "apart", "check"


@dataclass(frozen=True, slots=True)
class Chance:
    """The chance of one pick, and the line it holds for."""

    p: float
    line: float  # Mine, or the other bookmaker's when that one is better.
    book: str = ""  # Whose line it is; empty for mine.
    move: float = 0.0  # The points used.
    from_closing: float = 0.0
    from_gap: float = 0.0
    second: SecondLine | None = None
    verdict: str = NONE  # What the second line says.
    from_pinnacle: float | None = None  # The gap to Pinnacle in favour of this side, in points; None without one.


def chance_of(line: Line, state: GroupState, seconds: Iterable[SecondLine], shares: Mapping[str, Share],
              value: LineValue) -> Chance:
    """Half, and the gain for the larger of two moves: that of the closing lines and that of the gap.

    The two are not added: the mean closing line value already holds a part of the gaps of its lines. A move is
    counted only up to the reach that *d* was measured on.
    """
    best = Chance(EVEN + value.gain(state.move), line.line, move=min(state.move, value.reach), from_closing=state.move)
    share = shares[family(line.market)]
    found = []
    for second in seconds:
        if (second.fixture_id, second.game_date, second.market) != line.key:
            continue
        gap = second.line - line.line
        verdict = (SAME if not gap else APART if not second.matches(line.line, line.entered)
                   else CHECK_BOTH if needs_check(line.market, gap) and not (second.checked and second.my_line == line.line)
                   else MINE if (gap > 0) == (line.side == "OVER") else OTHER)
        points = share.mine_better(gap) if verdict == MINE else share.other_better(gap) if verdict == OTHER else 0.0
        move = min(max(state.move, points), value.reach)
        found.append(Chance(EVEN + value.d * move, second.line if verdict == OTHER else line.line,
                            second.book if verdict == OTHER else "", move, state.move, points, second, verdict))
    if not found:
        return best
    # With several other bookmakers the best line for this side wins. When mine is the best one, the smallest of their
    # gaps counts: the largest of several would be right too rarely.
    sign = 1 if line.side == "OVER" else -1
    order = (OTHER, MINE, SAME, CHECK_BOTH, APART)
    return min(found, key=lambda one: (sign * one.line, one.verdict not in (OTHER, MINE, SAME), one.from_gap,
                                       order.index(one.verdict), one.second.book.casefold()))


def needed_chance(odds: float) -> float:
    """The chance at which a coupon at these real odds earns nothing."""
    return 1 / odds


def needed_move(odds: float, value: LineValue) -> float:
    """The points of closing line value from which a bet at these odds pays."""
    return max(0.0, (needed_chance(odds) - EVEN) / value.d)


def lowest_odds(chance: float) -> float:
    """1 / chance, rounded up to two decimals."""
    return math.ceil(100 / chance - 1e-9) / 100
