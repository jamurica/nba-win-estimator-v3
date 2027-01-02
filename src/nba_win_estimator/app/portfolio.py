"""My real money: balance, confirmations, the weekly limit and what the coupons earned. No Streamlit here.

Balance = paid in - paid out + settled profit, and the corrections I named as such. Open stakes are part of the
balance and shown apart. Everything is computed when it is read, from every entry by its own date, so a forgotten
coupon typed today changes the past it belongs to.

A confirmation is the money I saw in the bookmakers' accounts at one moment. That amount stays true. The difference
between it and what the coupons and payments explain is computed from what is known now: a coupon added later changes
the difference, not the balance I confirmed, so it cannot be counted twice. The difference saved with the confirmation
is kept, and the page says when the two are no longer equal.
"""

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import numpy as np

from .. import bets_store
from ..bets_store import Change, Entry
from ..current_data import CALENDARS, SUPPORTED_SEASON, utc_datetime
from .coupons import (
    ASK,
    FUN,
    LINES,
    OPEN,
    OWN,
    PAIR,
    PLAYERS,
    PROGRAM,
    PROMO,
    TEST,
    WINNER_NAME,
    CouponError,
    Scores,
    Settled,
    end_of,
    grosz,
    nba_date,
    settle_all,
)
from .summary import (
    BETTER,
    INSIDE,
    READ_EVERY,
    TOO_EARLY,
    WON,
    WORSE,
    Z,
)

PAYMENT, CORRECTION = "payment", "correction"
TREATMENTS = {PAYMENT: "Money I paid in or out", CORRECTION: "A correction"}
WEEKLY_LIMIT = "weekly_limit"  # The setting: a share of the capital.
WEEKLY_DEFAULT, WEEKLY_RANGE = 0.05, (0.01, 0.10)
CONFIRM_EVERY = timedelta(days=7)

RECENT_DAYS, MIN_RECENT = 28, 5
RANGE_TRIALS, RANGE_SEED, RANGE = 4000, 2027, (0.05, 0.95)


# --- What the balance is made of -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Payment:
    """Money I paid in (above 0) or out (below 0)."""

    key: str
    amount: int
    at: datetime
    revision: int
    note: str = ""


@dataclass(frozen=True, slots=True)
class Confirmation:
    """The money I saw in the accounts at one moment, without open stakes."""

    key: str
    at: datetime
    seen: int
    saved_difference: int  # As it was when it was last saved.
    treatment: str
    revision: int
    difference: int = 0  # As it follows from everything known now.
    open_stakes: int = 0  # Of the coupons that were open at that moment.

    @property
    def balance(self) -> int:
        return self.seen + self.open_stakes

    @property
    def outdated(self) -> bool:
        return self.difference != self.saved_difference


@dataclass(frozen=True, slots=True)
class Account:
    """My coupons with their results, my payments and my confirmations, all in time order."""

    coupons: tuple[Settled, ...] = ()
    payments: tuple[Payment, ...] = ()
    confirmations: tuple[Confirmation, ...] = ()
    limits: tuple[tuple[datetime, float], ...] = ()  # The weekly limits I set, with their times.
    seen: int = 0  # The newest entry it was read from.

    @property
    def started(self) -> bool:
        """Whether a balance was ever confirmed: without one there is no capital."""
        return bool(self.confirmations)


def _out(coupons: Iterable[Settled], moment: datetime) -> list[Settled]:
    """The coupons whose stake was out at a moment."""
    return [one for one in coupons if one.coupon.placed_at <= moment and not (one.done and one.result.at <= moment)]


def _explained(coupons: Sequence[Settled], payments: Sequence[Payment], earlier: Sequence[Confirmation],
               moment: datetime) -> tuple[int, int]:
    """The money the accounts should hold at a moment, and the open stakes then."""
    profit = sum(one.profit for one in coupons if one.done and one.result.at <= moment)
    staked = sum(one.coupon.stake for one in _out(coupons, moment))
    paid = sum(one.amount for one in payments if one.at <= moment)
    return paid + sum(one.difference for one in earlier) + profit - staked, staked


def read_account(entries: Iterable[Entry], scores: Scores) -> Account:
    entries = list(entries)
    coupons = settle_all(entries, scores)
    payments = sorted((Payment(key, entry.body["amount"], utc_datetime(entry.body["at_utc"]), entry.revision,
                               entry.body.get("note", ""))
                       for key, entry in bets_store.latest(entries, bets_store.MONEY).items()
                       if not entry.body.get("removed")), key=lambda one: (one.at, one.key))
    confirmations: list[Confirmation] = []
    saved = [(key, entry) for key, entry in bets_store.latest(entries, bets_store.BALANCE).items()
             if not entry.body.get("removed")]
    for key, entry in sorted(saved, key=lambda row: (row[1].body["at_utc"], row[0])):
        at = utc_datetime(entry.body["at_utc"])
        explained, staked = _explained(coupons, payments, confirmations, at)
        confirmations.append(Confirmation(key, at, entry.body["seen"], entry.body["difference"], entry.body["treatment"],
                                          entry.revision, entry.body["seen"] - explained, staked))
    limits = tuple((entry.recorded_at, float(entry.body["value"])) for entry in entries
                   if entry.kind == bets_store.SETTING and entry.key == WEEKLY_LIMIT)
    return Account(tuple(coupons), tuple(payments), tuple(confirmations), limits, bets_store.account_id(entries))


def expected(account: Account, moment: datetime) -> tuple[int, int]:
    """What the accounts should hold at a moment, and the open stakes then."""
    return _explained(account.coupons, account.payments, [one for one in account.confirmations if one.at <= moment], moment)


def in_the_way(account: Account, now: datetime) -> list[Settled]:
    """Coupons without a sure result, which stand in the way of a confirmation: a game has begun, its result is not
    known yet, or the paid amount is missing.

    Otherwise a win that the bookmaker has already paid would be saved as money I paid in.
    """
    found = []
    for one in account.coupons:
        begun = any(leg.tipoff and leg.tipoff <= now and result.state == OPEN
                    for leg, result in zip(one.coupon.legs, one.result.legs, strict=True))
        unsure = one.result.at > now if one.done else begun or one.result.state == ASK
        if unsure and not one.result.by_hand:
            found.append(one)
    return found


def changed_confirmations(before: Account, after: Account) -> list[tuple[Confirmation, Confirmation]]:
    """The confirmations whose difference a new entry changes, as they are and as they would be.

    One that waits for me because of a changed score is not among them unless this entry changes it as well.
    """
    old = {one.key: one for one in before.confirmations}
    return [(old[one.key], one) for one in after.confirmations
            if one.key in old and one.difference != old[one.key].difference]


def confirmation_changes(account: Account, treatments: Mapping[str, str] | None = None,
                         only: Iterable[str] | None = None) -> list[Change]:
    """New revisions that save the present differences of the confirmations whose saved one is no longer right.

    ``only`` names those that I was shown. The others stay as they are and wait on the tab Portfolio.
    """
    treatments = treatments or {}
    return [Change(bets_store.BALANCE, one.key, confirmation_body(one.at, one.seen, one.difference,
                                                                 treatments.get(one.key, one.treatment)), one.revision)
            for one in account.confirmations if one.outdated and (only is None or one.key in only)]


def confirmation_body(at: datetime, seen: int, difference: int, treatment: str) -> dict:
    if treatment not in TREATMENTS:
        raise CouponError(["Say what the difference is"])
    return {"at_utc": bets_store.text(at), "seen": seen, "difference": difference, "treatment": treatment}


def payment_body(amount: object, *, out: bool, at: datetime, now: datetime, note: str = "") -> dict:
    value = grosz(amount)
    errors = []
    if value is None or value <= 0:
        errors.append("Enter the amount")
    if at > now:
        errors.append("The payment cannot be in the future")
    if errors:
        raise CouponError(errors)
    return {"amount": -value if out else value, "at_utc": bets_store.text(at), "note": note.strip()[:200]}


# --- One moment ------------------------------------------------------------------------------------------------


def week_of(day: date) -> tuple[date, date]:
    """The NBA week of a date: Sunday to Saturday."""
    start = day - timedelta(days=(day.weekday() + 1) % 7)
    return start, start + timedelta(days=6)


@dataclass(frozen=True, slots=True)
class Picture:
    """My money at the end of an NBA date, or now."""

    day: date
    paid_in: int = 0
    paid_out: int = 0
    corrections: int = 0
    profit: int = 0
    open_stakes: int = 0
    coupons: tuple[Settled, ...] = ()  # With the results known by then.
    confirmed: Confirmation | None = None
    capital: int | None = None  # None until a balance is confirmed.
    weekly_share: float = WEEKLY_DEFAULT
    week: tuple[date, date] = (date.min, date.min)
    week_used: int = 0

    @property
    def balance(self) -> int:
        return self.paid_in - self.paid_out + self.corrections + self.profit

    @property
    def paid(self) -> int:
        return self.paid_in - self.paid_out

    @property
    def week_limit(self) -> int:
        return math.floor(self.weekly_share * (self.capital or 0) + 1e-9)

    @property
    def week_left(self) -> int:
        return max(0, self.week_limit - self.week_used)

    @property
    def added_later(self) -> int:
        return sum(one.coupon.late for one in self.coupons)


def picture(account: Account, day: date, *, now: datetime | None = None) -> Picture:
    """The money at the end of ``day``. Give ``now`` for today's view, which counts everything up to this moment.

    A coupon is there from the NBA date it was placed on, its result from the NBA date of the game that decided it.
    """
    until = now if now is not None else end_of(day)
    if now is not None:
        coupons = tuple(account.coupons)
    else:
        coupons = tuple(one.as_of(day) for one in account.coupons if nba_date(one.coupon.placed_at) <= day)
    moves = [one.amount for one in account.payments if one.at <= until]
    confirmations = [one for one in account.confirmations if one.at <= until]
    moves += [one.difference for one in confirmations if one.treatment == PAYMENT]
    last = confirmations[-1] if confirmations else None
    week = week_of(day)
    share = next((value for at, value in reversed(account.limits) if at <= until), WEEKLY_DEFAULT)
    return Picture(
        day, sum(value for value in moves if value > 0), -sum(value for value in moves if value < 0),
        sum(one.difference for one in confirmations if one.treatment == CORRECTION),
        sum(one.profit for one in coupons), sum(one.coupon.stake for one in coupons if not one.done), coupons, last,
        None if last is None else _capital(last, coupons, account.payments, until), share, week,
        sum(one.coupon.stake for one in coupons if week[0] <= one.coupon.night <= week[1]))


def _capital(last: Confirmation, coupons: Iterable[Settled], payments: Iterable[Payment], until: datetime) -> int:
    """The last confirmed balance and the profit settled since then.

    Money paid out since then is taken off at once. Money paid in counts from the next confirmation.
    """
    profit = sum(one.profit for one in coupons if one.done and one.result.at > last.at)
    out = sum(one.amount for one in payments if last.at < one.at <= until and one.amount < 0)
    return max(0, last.balance + profit + out)


def confirmation_due(account: Account, now: datetime) -> bool:
    """Whether the last confirmation is older than the last Sunday."""
    if not account.confirmations:
        return True
    return nba_date(account.confirmations[-1].at) < week_of(nba_date(now))[0]


# --- What the coupons earned -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Tally:
    """Finished coupons. Refunded ones are counted apart and are in no rate."""

    won: int = 0
    lost: int = 0
    refunded: int = 0
    doubles: int = 0  # Among the won and lost ones.
    staked: int = 0
    profit: int = 0
    needed: float | None = None  # The win rate at which equal stakes at these real odds earn nothing.
    drop: int = 0  # The biggest fall of the profit from its best point, date by date.

    @property
    def decided(self) -> int:
        return self.won + self.lost

    @property
    def settled(self) -> int:
        return self.decided + self.refunded

    @property
    def rate(self) -> float | None:
        return self.won / self.decided if self.decided else None

    @property
    def per_100(self) -> float | None:
        return 100 * self.profit / self.staked if self.staked else None


def proven(coupons: Iterable[Settled]) -> tuple[Settled, ...]:
    """The coupons with bets on game lines only: total and Q1. Bets on the winner are a test, and player bets and arbitrage
    pairs stand apart, so only these enter rates, readings, proposals and simulations."""
    return tuple(one for one in coupons if one.coupon.kind == LINES)


KIND_NAMES = {LINES: "Total and Q1 bets", TEST: WINNER_NAME, PLAYERS: "Player bets", PAIR: "Arbitrage pairs",
              PROMO: "Promotions"}


@dataclass(frozen=True, slots=True)
class Kind:
    """What one kind of bet gave. An arbitrage counts as one pair, with both of its stakes."""

    name: str
    count: int  # Coupons, or pairs.
    settled: int
    staked: int  # Of the settled ones.
    profit: int  # What is settled so far; a pair with one settled half is not settled.

    @property
    def label(self) -> str:
        return KIND_NAMES[self.name]


def kinds(coupons: Iterable[Settled]) -> list[Kind]:
    """The profit of every kind that has a coupon. Together they are the profit in the balance."""
    groups: dict[str, dict[str, list[Settled]]] = {name: {} for name in KIND_NAMES}
    for one in coupons:
        groups[one.coupon.kind].setdefault(one.coupon.pair.get("id") or one.coupon.key, []).append(one)
    found = []
    for name, members in groups.items():
        done = [parts for parts in members.values() if all(one.done for one in parts)]
        if members:
            found.append(Kind(name, len(members), len(done), sum(one.coupon.stake for parts in done for one in parts),
                              sum(one.profit for parts in members.values() for one in parts)))
    return found


# --- What the bets cost ----------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Cost:
    """The profit of settled total and Q1 coupons in two parts: what their chances said, and luck."""

    coupons: int = 0  # Won or lost. A refunded one costs nothing and has no luck.
    profit: int = 0
    expected: float = 0.0  # Grosz; below 0 is the cost.
    without: int = 0  # Those without a stored chance.

    @property
    def luck(self) -> float:
        return self.profit - self.expected


def average(chance: float, stake: float, payout: float, push: float = 0.0) -> float:
    """What a bet gives on average, below 0 when it costs. ``chance`` is that of a win when it is no push, and a push
    brings the stake back."""
    return (1 - push) * (chance * payout - stake)


def push_chance(coupon_legs: Sequence, d: Mapping[str, float]) -> float:
    """The chance that the points equal the line of a single, from ``d`` of its market, the share of games on one point.
    A half-point line has none. With a push a double goes on at other odds, which only the bookmaker knows, so it has none
    here either."""
    if len(coupon_legs) != 1 or (leg := coupon_legs[0]).market not in d or leg.line is None or not float(leg.line).is_integer():
        return 0.0
    return d[leg.market]


def cost(coupons: Iterable[Settled], starts: Mapping[str, float], since: date | None = None) -> Cost:
    """The profit from ``since`` on, of which expected and of which luck. It adds up: a sum over coupons is the sum of both.

    The chance is the one stored with the coupon. One without it takes that of ``starts`` for each bet: one half, less at
    odds above the usual ones.
    """
    count = profit = without = 0
    expected = 0.0
    for one in proven(coupons):
        if not one.decided or (since is not None and one.result.on < since):
            continue
        chance = one.coupon.chance
        if chance is None:
            chance, without = starts[one.coupon.key] ** len(one.coupon.legs), without + 1
        count, profit = count + 1, profit + one.profit
        expected += average(chance, one.coupon.stake, one.coupon.payout)
    return Cost(count, profit, expected, without)


def tally(coupons: Iterable[Settled]) -> Tally:
    done = sorted((one for one in coupons if one.done), key=_result_order)
    decided = [one for one in done if one.decided]
    won = sum(one.result.state == WON for one in decided)
    by_day: dict[date, int] = {}
    for one in done:
        by_day[one.result.on] = by_day.get(one.result.on, 0) + one.profit
    total = peak = drop = 0
    for profit in by_day.values():
        total += profit
        peak = max(peak, total)
        drop = max(drop, peak - total)
    return Tally(won, len(decided) - won, len(done) - len(decided), sum(one.coupon.double for one in decided),
                 sum(one.coupon.stake for one in decided), total,
                 len(decided) / sum(one.coupon.odds for one in decided) if decided else None, drop)


def _result_order(one: Settled) -> tuple:
    return one.result.on, one.result.at, one.coupon.key


@dataclass(frozen=True, slots=True)
class Reading:
    """A group of coupons beside luck alone at the same stakes and real odds, read at 100, 200, 300... of them."""

    state: str = TOO_EARLY
    read_at: int = 0


def read_group(coupons: Iterable[Settled], starts: Mapping[str, float]) -> Reading:
    """No verdict below 100 settled coupons. Then the first 100, 200, 300... decide, so it cannot be caught at a good
    moment. The range is two-sided 99%, as on the Summary page, of bets that win with the chance ``starts`` gives each
    coupon's bets: one in two, less at odds above the usual ones, which win less often and pay more."""
    done = sorted((one for one in coupons if one.done), key=_result_order)
    count = len(done) // READ_EVERY * READ_EVERY
    if not count:
        return Reading()
    mean = variance = 0.0
    for one in done[:count]:
        if one.decided:
            chance = starts[one.coupon.key] ** len(one.coupon.legs)
            mean += chance * one.coupon.payout - one.coupon.stake
            variance += chance * (1 - chance) * one.coupon.payout ** 2
    profit, half = sum(one.profit for one in done[:count]), Z * math.sqrt(variance)
    return Reading(BETTER if profit > mean + half else WORSE if profit < mean - half else INSIDE, count)


SKIPPED = "skipped"
GROUP_NAMES = {PROGRAM: "The program's picks you bet", OWN: "Your own choices", FUN: "Fun plan",
               SKIPPED: "The program's picks you skipped, on paper"}
SHAPES = {False: "singles", True: "doubles"}


@dataclass(frozen=True, slots=True)
class Group:
    name: str
    double: bool
    all: Tally
    in_time: Tally  # Without the coupons added later.
    reading: Reading

    @property
    def label(self) -> str:
        if self.name == TEST:
            return WINNER_NAME + (": doubles" if self.double else "")
        return f"{GROUP_NAMES[self.name]}: {SHAPES[self.double]}"


def compare(coupons: Iterable[Settled], skipped: Iterable[Settled], starts: Mapping[str, float]) -> list[Group]:
    """Me and the program. Singles and doubles stay in rows of their own, and so does the fun plan. Player bets,
    arbitrage pairs and promotions are neither the program's picks nor my own choices here.

    ``starts`` is the chance of each bet by coupon, from proposal.starts.
    The three groups of the question are always there; a row of doubles or of the fun plan only when it has a coupon.
    """
    parts: dict[tuple[str, bool], list[Settled]] = {(name, False): [] for name in (PROGRAM, OWN, SKIPPED)}
    for one in coupons:
        if one.coupon.kind in (LINES, TEST):
            parts.setdefault((TEST if one.coupon.kind == TEST else one.coupon.origin, one.coupon.double), []).append(one)
    for one in skipped:
        parts.setdefault((SKIPPED, one.coupon.double), []).append(one)
    order = [*GROUP_NAMES, TEST]
    return [Group(name, double, tally(members), tally(one for one in members if not one.coupon.late),
                  Reading() if name == TEST else read_group(members, starts))
            for (name, double), members in sorted(parts.items(), key=lambda row: (order.index(row[0][0]), row[0][1]))]


# --- The chart and the end of the season -----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Day:
    day: date
    balance: int
    paid: int  # Paid in minus paid out so far.
    profit: int


def history(account: Account, until: date) -> list[Day]:
    """Balance, money paid in and profit at the end of every NBA date on which one of them changed."""
    changes: dict[date, list[int]] = {}

    def add(day: date, place: int, amount: int) -> None:
        if day <= until and amount:
            changes.setdefault(day, [0, 0, 0])[place] += amount

    for one in account.payments:
        add(nba_date(one.at), 0, one.amount)
    for one in account.confirmations:
        add(nba_date(one.at), 0 if one.treatment == PAYMENT else 1, one.difference)
    for one in account.coupons:
        if one.done:
            add(one.result.on, 2, one.profit)
    paid = corrections = profit = 0
    days = []
    for day in sorted(changes):
        paid, corrections, profit = (total + change for total, change in
                                     zip((paid, corrections, profit), changes[day], strict=True))
        days.append(Day(day, paid + corrections + profit, paid, profit))
    return days


@dataclass(frozen=True, slots=True)
class SeasonRange:
    """Where the balance may end: 90% of the simulated seasons."""

    end: date
    coupons: int  # Expected number of further coupons.
    recent: int  # The recent coupons it is based on.
    low: int = 0
    middle: int = 0
    high: int = 0


def season_end(day: date) -> date:
    """The end of the regular season that a date belongs to, or of the last known one."""
    return min((one.regular_end for one in CALENDARS.values() if one.regular_end >= day),
               default=CALENDARS[SUPPORTED_SEASON].regular_end)


def season_range(shown: Picture, starts: Mapping[str, float]) -> SeasonRange | None:
    """The end of the regular season at my recent pace, stakes and real odds, without any edge.

    Every bet wins with the chance ``starts`` gives its coupon: one in two, less at odds above the usual ones.
    The pace is that of the last 28 days, or since the first coupon when that is shorter, but at least 7 days. Further
    coupons are drawn from the recent ones with replacement. Open coupons are played out too. None below 5 recent ones.
    """
    end = season_end(shown.day)
    mine = proven(shown.coupons)
    recent = [one for one in mine if shown.day - timedelta(days=RECENT_DAYS) < one.coupon.night <= shown.day]
    if len(recent) < MIN_RECENT or shown.day >= end:
        return None
    first = min(one.coupon.night for one in mine)
    span = min(RECENT_DAYS, max(7, (shown.day - first).days + 1))
    further = round(len(recent) / span * (end - shown.day).days)
    rng = np.random.default_rng(RANGE_SEED)
    stake, payout, chance = (np.asarray([value(one.coupon) for one in recent], dtype=float) for value in (
        lambda coupon: coupon.stake, lambda coupon: coupon.payout, lambda coupon: starts[coupon.key] ** len(coupon.legs)))
    total = np.full(RANGE_TRIALS, float(shown.balance))
    drawn = rng.integers(len(recent), size=(RANGE_TRIALS, further))
    total += (np.where(rng.random(drawn.shape) < chance[drawn], payout[drawn], 0.0) - stake[drawn]).sum(axis=1)
    for one in mine:
        if not one.done:
            left = sum(result.state != WON for result in one.result.legs) or len(one.coupon.legs)
            total += np.where(rng.random(RANGE_TRIALS) < starts[one.coupon.key] ** left, one.coupon.payout, 0.0) - one.coupon.stake
    low, middle, high = np.quantile(np.maximum(total, 0.0), [RANGE[0], 0.5, RANGE[1]]).tolist()
    return SeasonRange(end, further, len(recent), round(low), round(middle), round(high))


@dataclass(frozen=True, slots=True)
class Preview:
    """What a new entry would change in the confirmed balances, shown before it is saved."""

    changes: tuple[tuple[Confirmation, Confirmation], ...] = ()
    balance_before: int = 0
    balance_after: int = 0
    after: Account = field(default_factory=Account)


def preview(entries: Sequence[Entry], changes: Sequence[Change], scores: Scores, now: datetime) -> Preview:
    """Read the account as if ``changes`` were already saved."""
    number = max((entry.id for entry in entries), default=0)
    added = [Entry(number + place, change.kind, change.key, change.replaces + 1, now, change.body)
             for place, change in enumerate(changes, 1)]
    before, after = read_account(entries, scores), read_account([*entries, *added], scores)
    day = nba_date(now)
    return Preview(tuple(changed_confirmations(before, after)), picture(before, day, now=now).balance,
                   picture(after, day, now=now).balance, after)
