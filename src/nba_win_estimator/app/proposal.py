"""What is worth betting tonight: usually nothing. No Streamlit here.

A pick needs a grade A or B, a fresh line stored in time, a flag check for a Q1 line, and a game that has not begun. Its
chance comes from real_chance.py, never from the model's P(over) or EV. At most one bet per game is chosen: the highest
chance first, then the grade, the cautious EV and a fixed order.

A stake is a quarter of Kelly at the real odds, at most 2% of the capital per coupon, whole PLN, and inside the weekly
limit. Every line takes the tax of its own bookmaker, as Settings says; the switch of the page counts only for a line whose
bookmaker is not known. A double is only proposed when no single of the evening pays at the real odds and none was placed: in
practice at a bookmaker who keeps 12% tax, charged once per coupon. One coupon has one bookmaker, so both its lines are his.

Every proposal is stored as it was shown. It is never computed again with later knowledge.
"""

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime

from .. import bets_store, market_values
from ..bets_store import Change, Entry
from ..line_value import LineValue
from ..market_store import Entry as MarketEntry
from ..market_values import WINNER
from ..pregame import Chosen, Offer, book_name, chosen
from ..q1_market import CONFIRMED
from . import pinnacle, portfolio
from .coupons import (
    FUN,
    LINES,
    OPEN,
    OWN,
    PAIR,
    PLAYER,
    PLAYERS,
    PROGRAM,
    PROMO,
    TEST,
    Coupon,
    Leg,
    Result,
    Scores,
    Settled,
    automatic,
    leg_of,
)
from .portfolio import Account, Picture
from .real_chance import (
    APART,
    CHECK_BOTH,
    EVEN,
    GROUP,
    MINE,
    OTHER,
    SAME,
    Chance,
    GroupState,
    Share,
    chance_of,
    family,
    group_states,
    learn,
    needed_chance,
    needed_move,
    pairs,
    read_closed,
    read_seconds,
    reading_changes,
)
from .real_chance import lowest_odds as _lowest
from .summary import GRADES, MARKET, Book, Line, nba_today, plain, rank

NO_TAX, TAX_12 = "none", "12"
TAXES = {NO_TAX: "No tax", TAX_12: "12% tax"}
KEEPS = {NO_TAX: 1.0, TAX_12: 0.88}  # What is left of the stake after the tax.
PER_GAME, PER_DAY = "game", "day"
MODES = {PER_GAME: "Best per game", PER_DAY: "Best per day"}
TAX, MODE, FUN_PLAN, BOOKMAKER = "tax", "mode", "fun_plan", "bookmaker"  # Settings in the bets file.

KELLY, CAP = 0.25, 0.02
# Higher odds than this count as this when the page decides whether a bet pays. Seasons without any edge often show a
# small move by chance, and at odds near 2.00 every small move would be a bet; so no bet is made below a chance of 51.3%.
HIGHEST_ODDS = 1.95
FUN_STAKE, FUN_PER_WEEK = 0.01, 3
SUREST = 0.95  # The highest chance that the cost of a bet is counted with.
PLN = 100  # Grosz.

BET, IN_DOUBLE, NO_EDGE, TAXED = "Bet it", "Bet it, in the double", "No edge", "Too low after tax"
WEAKER, HAVE, USED_UP = "A stronger pick from this game is taken", "You already have a coupon on this game", "Weekly limit is used up"
TOO_SMALL, ONE_A_DAY, NO_CAPITAL = "The stake would be below 1 PLN", "Only the first pick tonight", "No confirmed balance yet"
FUN_ONLY = "Fun plan only"
WHY_APART = {
    TEST: "A bet on the winner is a test. It stands in a row of its own and in no other count.",
    PLAYERS: "A player bet stands in a row of its own. It is in the balance, and in no strategy, rate or reading.",
    PAIR: "Half of an arbitrage pair. It stands in a row of its own and is nobody's pick.",
    PROMO: "A promotion stands in a row of its own. It is in the balance, and in no edge, reading or comparison with the program.",
}
NOT_NOW = {
    "started": "The game has started", "stale": "The forecast uses stale data",
    "flags": "Enter the missing players of both teams first", "off": "The game was postponed or moved",
    "late": "The line was stored too late", "gone": "Your bookmaker no longer shows this line",
    "changed": "You saved another line on Inputs: import it first",
}

NOTHING, SINGLES, DOUBLE, NO_GAMES, NO_LINES = "nothing", "singles", "double", "no games", "no lines"


def coin(value: float) -> float:
    """A payout to the grosz, half up, without the noise of binary fractions."""
    return math.floor(value + 0.5 + 1e-6)


# --- One bet ---------------------------------------------------------------------------------------------------


def kelly(chance: float, odds: float) -> float:
    """The full Kelly share of the capital; 0 when the bet loses money on average."""
    return max(0.0, (chance * odds - 1) / (odds - 1))


def stake_of(chance: float, odds: float, capital: int, room: int) -> int:
    """The stake in grosz: a quarter of Kelly, at most 2% of the capital and the room, down to whole PLN."""
    share = min(KELLY * kelly(chance, odds), CAP)
    return math.floor(min(share * capital, room) / PLN + 1e-9) * PLN


@dataclass(frozen=True, slots=True)
class Pick:
    """A line of tonight with grade A or B, its chance and what is decided about it."""

    line: Line
    chance: Chance
    odds: float  # Real: after the tax at the bookmaker of the line.
    decision: str = NO_EDGE
    players: str = ""  # The players the grade depends on.
    book: str = ""  # The bookmaker of the line to take; empty when it is not known.
    tax: str = NO_TAX

    @property
    def needed(self) -> float:
        return needed_chance(min(self.odds, HIGHEST_ODDS))

    @property
    def pays(self) -> bool:
        """Whether a single earns money on average at the real odds."""
        return self.chance.p * min(self.odds, HIGHEST_ODDS) > 1 + 1e-9

    @property
    def pays_before_tax(self) -> bool:
        return self.chance.p * min(self.line.odds, HIGHEST_ODDS) > 1 + 1e-9

    @property
    def order(self) -> tuple:
        """Highest chance, then the grade, the cautious EV and the fixed order of the Summary page."""
        return -round(self.chance.p, 9), *rank(self.line)

    @property
    def text(self) -> str:
        """The pick with the line to take, which may be the other bookmaker's."""
        line = replace(self.line, line=self.chance.line)
        return line.market_pick

    def leg(self, origin: str) -> Leg:
        line = self.line
        return Leg(line.fixture_id, line.game_date, line.away, line.home, line.market, line.side, self.chance.line,
                   line.tipoff, origin, self.shown())

    def shown(self) -> dict:
        """The numbers behind the pick, as they are stored with a proposal and a coupon."""
        return {"my_line": self.line.line, "revision": self.line.revision, "odds": self.line.odds, "grade": self.line.grade,
                "ev_robust": self.line.ev_robust, "chance": round(self.chance.p, 6), "needed": round(self.needed, 6),
                "from_closing": round(self.chance.from_closing, 4), "from_gap": round(self.chance.from_gap, 4),
                "book": self.chance.book, "decision": self.decision, "players": self.players,
                **({} if self.chance.from_pinnacle is None else {"gap_to_pinnacle": round(self.chance.from_pinnacle, 4)})}


@dataclass(frozen=True, slots=True)
class Bet:
    """One proposed coupon."""

    picks: tuple[Pick, ...]
    stake: int
    payout: int
    odds: float
    chance: float
    fun: bool = False

    @property
    def book(self) -> str:
        """Its bookmaker. A coupon has one, and so one tax."""
        return self.picks[0].book

    @property
    def tax(self) -> str:
        return self.picks[0].tax

    @property
    def lowest_odds(self) -> float:
        """The lowest real odds worth taking."""
        return _lowest(self.chance)

    @property
    def gain(self) -> float:
        """What such a coupon earns on average, in grosz; below 0 for the fun plan."""
        return self.chance * self.payout - self.stake

    @property
    def body(self) -> dict:
        origin = FUN if self.fun else PROGRAM
        return {"legs": [pick.leg(origin).body() for pick in self.picks], "stake": self.stake, "payout": self.payout,
                "odds": round(self.odds, 6), "chance": round(self.chance, 6), "lowest_odds": self.lowest_odds}


def double_pays(picks: Sequence[Pick]) -> bool:
    """Whether these picks of one bookmaker together earn money on average after the tax, with high odds counted as HIGHEST_ODDS."""
    return math.prod(pick.chance.p * min(pick.line.odds, HIGHEST_ODDS) for pick in picks) * KEEPS[picks[0].tax] > 1 + 1e-9


def make_bet(picks: Sequence[Pick], stake: int, *, fun: bool = False) -> Bet:
    """A coupon at the bookmaker of its picks: one single, or two picks of the same bookmaker."""
    odds, chance = KEEPS[picks[0].tax], 1.0
    for pick in picks:
        odds *= pick.line.odds
        chance *= EVEN if fun else pick.chance.p
    return Bet(tuple(picks), stake, int(coin(stake * odds)), odds, chance, fun)


# --- Tonight ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Choices:
    """What I chose on the page."""

    tax: str = NO_TAX  # Of a line whose bookmaker is not known.
    mode: str = PER_GAME
    fun: bool = False


def read_choices(entries: Iterable[Entry], night: date) -> Choices:
    """My choices: the tax and the fun plan are remembered, Best per day only for its evening."""
    entries = list(entries)
    mode = bets_store.setting(entries, MODE, {})
    return Choices(bets_store.setting(entries, TAX, NO_TAX), PER_DAY if mode.get("night") == night.isoformat()
                   and mode.get("mode") == PER_DAY else PER_GAME, bool(bets_store.setting(entries, FUN_PLAN, False)))


def choice_change(entries: Iterable[Entry], name: str, value, night: date) -> Change | None:
    return bets_store.setting_change(entries, name, {"night": night.isoformat(), "mode": value} if name == MODE else value)


def seen_at(shown: "Evening", picks: Iterable[Pick]) -> datetime | None:
    """When the oldest price behind these picks was typed or fetched, another bookmaker's included."""
    found = [moment for pick in picks if pick.line.key in shown.compared for moment in shown.compared[pick.line.key].times]
    found += [pick.chance.second.typed_at for pick in picks if pick.chance.second and pick.chance.verdict in (MINE, OTHER, SAME)]
    return min(found, default=None)


def beside(shown: "Evening", values: Mapping[str, LineValue]) -> list[pinnacle.Row]:
    """The table of the evening. A side that is a pick of tonight has the chance of the pick."""
    return pinnacle.table(shown.compared.values(), shown.pinnacle_shares, values, lambda one: KEEPS[shown.tax_of(one.book)], HIGHEST_ODDS,
                          {(*pick.line.key, pick.line.side): pick.chance.p for pick in shown.picks if not pick.chance.book})


@dataclass(frozen=True, slots=True)
class Evening:
    """Everything the tab Tonight shows."""

    night: date
    choices: Choices
    games: int = 0
    entered: int = 0  # Stored lines of tonight, whatever their grade.
    picks: tuple[Pick, ...] = ()
    bets: tuple[Bet, ...] = ()
    fun: Bet | None = None
    placed: int = 0  # Coupons of the program that I placed for tonight.
    fun_placed: int = 0  # Coupons of the fun plan that I placed this NBA week.
    money: Picture | None = None
    states: Mapping[str, GroupState] | None = None
    shares: Mapping[str, Share] | None = None
    fun_block: str = ""  # Why the fun plan offers nothing although it is on.
    compared: Mapping[tuple[str, str, str], pinnacle.Compared] = field(default_factory=dict)  # Every line beside Pinnacle's.
    pinnacle_shares: Mapping[str, Share] | None = None
    usual: Mapping[tuple[str, str, str], float] = field(default_factory=dict)  # The odds of two equal sides, by line.
    past: tuple[pinnacle.Compared, ...] = ()  # Earlier lines beside Pinnacle's, when I took them.
    books: Chosen = Chosen()  # noqa: RUF009  # Which bookmakers take tax, as Settings says.

    def tax_of(self, book: str) -> str:
        """The tax of a line: that of its bookmaker, or the switch of the page when the bookmaker is not known."""
        return self.choices.tax if not book else TAX_12 if self.books.takes_tax(book) else NO_TAX

    def tax_text(self, book: str) -> str:
        """The bookmaker of a line and the tax that counts for it."""
        tax = TAXES[self.tax_of(book)].lower()
        return f"bookmaker not known, {tax}" if not book else f"{book}, {tax}{' until you answer in Settings' if self.books.tax_of(book) is None else ''}"

    @property
    def unsaid(self) -> tuple[str, ...]:
        """The bookmakers of tonight's lines of which Settings does not say whether they take tax."""
        names = [*(one.book for one in self.compared.values()), *(pick.book for pick in self.picks)]
        return tuple({name.casefold(): name for name in names if name and self.books.tax_of(name) is None}.values())

    def untaxed_at(self, one: "Pick | pinnacle.Row") -> str:
        """Where a line that only the tax keeps from paying is worth a look: my bookmaker for typed lines, when it takes no
        tax and the line is another one's. Empty when there is nothing to look at. It is a hint: the line and the odds there
        are not known, so no coupon follows from it."""
        book, hand = one.book if isinstance(one, Pick) else one.compared.book, self.books.hand
        open_now = one.decision not in (*NOT_NOW.values(), HAVE) if isinstance(one, Pick) else one.compared.verdict == pinnacle.USED
        return hand if (open_now and book and book.casefold() != hand.casefold() and self.books.tax_of(hand) is False
                        and one.pays_before_tax and not one.pays) else ""

    @property
    def state(self) -> str:
        if self.bets:
            return DOUBLE if len(self.bets[0].picks) > 1 else SINGLES
        return NO_GAMES if not self.games and not self.entered else NO_LINES if not self.entered else NOTHING

    @property
    def headline(self) -> str:
        return {NO_GAMES: "No games tonight", NO_LINES: "No lines for tonight yet", DOUBLE: "One double tonight",
                NOTHING: "Bet nothing more tonight" if self.placed else "Bet nothing tonight",
                SINGLES: "One single tonight" if len(self.bets) == 1 else f"{len(self.bets)} singles tonight"}[self.state]

    @property
    def reason(self) -> str:
        """One sentence why."""
        decisions = {pick.decision for pick in self.picks}
        cost = plain(sum(bet.stake for bet in self.bets) / PLN)
        if self.state == NO_GAMES:
            return "The exports have no game for this NBA date. Daily Update reads the schedule."
        if self.state == NO_LINES:
            return "Enter tonight's lines on the Inputs page and import them; then this page says whether one is worth a bet."
        if self.state == DOUBLE:
            return ("After the tax no single pays, but it is charged once per coupon, so these two bets together do; the stake is "
                    f"{cost}.")
        if self.state == SINGLES:
            return ("Its chance is above what the odds need" if len(self.bets) == 1 else "Their chances are above what the odds need")\
                + f", and {'it costs' if len(self.bets) == 1 else 'together they cost'} {cost}: a quarter of Kelly, never above 2% of "\
                "your capital for one coupon."
        if not self.picks:
            return "None of tonight's lines has grade A or B."
        for decision, text in (
                (NO_CAPITAL, "A pick has an edge, but no balance is confirmed yet, so no stake can be counted."),
                (USED_UP, "A pick has an edge, but the weekly limit is used up."),
                (TOO_SMALL, "A pick has an edge, but its stake would be below 1 PLN."),
                (ONE_A_DAY, "You chose one bet for this evening and have placed it.")):
            if decision in decisions:
                return text
        if decisions <= {*NOT_NOW.values(), HAVE}:
            return "No line of tonight can be bet any more, or not yet: see the reasons below."
        if TAXED in decisions:
            return self._taxed
        taxes = {pick.tax for pick in self.picks}
        return "No pick has a confirmed edge, " + ("so the right stake is 0 PLN." if taxes == {NO_TAX} else "and the tax makes the bar even higher."
                                                   if taxes == {TAX_12} else "and where a tax is taken the bar is even higher.")

    @property
    def advice(self) -> str:
        """The one line under tonight's picks when no coupon is proposed."""
        if self.placed or {pick.decision for pick in self.picks} & {NO_CAPITAL, USED_UP, TOO_SMALL, ONE_A_DAY, TAXED}:
            return f"**Suggested stake: 0 PLN.** {self.reason}"
        return ("**Suggested stake: 0 PLN.** The model has not yet proven an edge over the bookmaker, so these picks are the model's "
                "opinion, not a reason to bet.")

    @property
    def equal(self) -> bool:
        """Whether every pick still stands at the starting value."""
        return all(abs(pick.chance.p - EVEN) < 1e-9 for pick in self.picks)

    @property
    def _taxed(self) -> str:
        """Why picks that pay only before the tax give no double."""
        if self.placed or any(pick.pays for pick in self.picks):
            return "The picks that are left have an edge before the tax, but not after it."
        if self.choices.mode == PER_DAY:
            return "A pick has an edge before the tax, but not after it, and Best per day allows no double."
        taxed = [pick for pick in self.picks if pick.decision == TAXED]
        if len({pick.line.fixture_id for pick in taxed}) > 1:
            if not _pair_of(taxed):
                return "Some picks have an edge before the tax, but not after it, and a double needs two of one bookmaker."
            return "Some picks have an edge before the tax, but not after it, not even two together in a double."
        return "A pick has an edge before the tax, but not after it, and there is no second one for a double."


def players_of(line: Line, book: Book) -> str:
    """The players whose status the grade of a line depends on, from the stored notes."""
    flags, found = book.flags.get(line.fixture_id) or {}, []
    if MARKET[line.market].product != "full":
        reason = str(flags.get(f"{MARKET[line.market].prefix}tier_reason") or "")
        if reason.startswith("depends on"):
            found.append(f"The grade {reason}")
        elif uncertain := flags.get("uncertain_players"):
            found.append(f"Uncertain: {uncertain}")
    if returning := flags.get("returning_players"):
        found.append(f"{returning}, which no model knows")
    return ". ".join(found)


def _blocked(line: Line, book: Book, now: datetime) -> str:
    """Why a line cannot be proposed now; empty when it can."""
    fixture = book.fixtures.get(line.fixture_id)
    tipoff = min(filter(None, (fixture.tipoff if fixture else None, line.tipoff)))
    if line.off or (fixture and fixture.off(line.game_date)):
        return NOT_NOW["off"]
    if tipoff <= now or line.settled:
        return NOT_NOW["started"]
    if line.stored >= tipoff:
        return NOT_NOW["late"]
    if line.fixture_id in book.stale:
        return NOT_NOW["stale"]
    if MARKET[line.market].product != "full" and line.flags != CONFIRMED:
        return NOT_NOW["flags"]
    return ""


def known_at(account: Account, moment: datetime) -> Account:
    """The account without coupons placed and results that count from later than ``moment``."""
    return replace(account, coupons=tuple(
        one if one.result.at is None or one.result.at <= moment else replace(one, result=Result(OPEN))
        for one in account.coupons if one.coupon.placed_at <= moment))


def evening(book: Book, clv_rows: Iterable[Mapping], entries: Iterable[Entry], scores: Scores, now: datetime,
            values: Mapping[str, LineValue], *, choices: Choices | None = None, night: date | None = None,
            lines: Iterable[Line] | None = None, start: date | None = None,
            my_odds: Mapping[tuple[str, str, str], float] | None = None, usual: Iterable[Line] = (),
            offers: Sequence[Offer] = (), typed: Iterable[MarketEntry] = ()) -> Evening:
    """The proposal for an NBA date from what was known at ``now``.

    Closing lines, results and my own entries from after ``now`` are left out, whatever the exports hold by today.
    ``lines`` replaces the lines of the book, to look at a past evening with the lines as they stood then. ``start`` is
    the first NBA date whose lines enter a reading of closing lines (docs/METHODOLOGY.md). ``my_odds`` are the real odds
    that I typed for the picked side of a line, by line; without them the stored default odds count. ``usual`` holds the
    lines with the odds of two equal sides: a pick whose typed odds are higher starts below one half, as in the form.
    ``offers`` is what the bookmakers showed at every fetch and ``typed`` what I saved beside my lines: from both comes the
    comparison with Pinnacle, which also takes a line of Pinnacle that I typed as a second bookmaker. ``typed`` also holds
    the settings, and with them the tax of every bookmaker.
    """
    night = night or nba_today(now)
    entries = [entry for entry in entries if entry.recorded_at <= now]
    choices = choices or read_choices(entries, night)
    account = known_at(portfolio.read_account(entries, scores), now)
    money = portfolio.picture(account, night, now=now)
    closed, seconds = read_closed(clv_rows, now), read_seconds(entries, now)
    states = group_states([line for line in closed if start is None or line.game_date >= start.isoformat()], entries, now)
    theirs = [one for one in seconds if pinnacle.is_pinnacle(one.book)]  # Pinnacle has rules and a share t of its own.
    seconds = [one for one in seconds if not pinnacle.is_pinnacle(one.book)]
    shares = learn(pairs(seconds, closed), entries, now)
    offers, typed = [offer for offer in offers if offer.at <= now], [entry for entry in typed if entry.recorded_at <= now]
    taxes = Evening(night, choices, books=chosen(typed))
    past = pinnacle.history(book.lines, typed, offers, theirs, values, now)
    own_shares = pinnacle.shares(past, closed, values, entries, now)
    day = night.isoformat()
    mine = [line for line in (book.lines if lines is None else lines) if line.game_date == day and line.stored <= now
            and not line.known_off]
    equal = {line.key: line.odds for line in usual}
    compared = pinnacle.tonight(mine, typed, offers, theirs, entries, values, now)
    real = dict(my_odds or {})
    for key, one in compared.items():  # The odds of the last fetch that still shows my line are the ones I can get.
        if one.fetched and one.first and one.second:
            real[key], equal[key] = one.odds(one.line.side), 2 / market_values.implied_sum(one.first, one.second)
        elif one.verdict in pinnacle.COUNTS and (one.first or one.second):  # Only one side's odds: the other side's follow.
            real.setdefault(key, one.likely_odds(one.line.side))
    games = {row.fixture_id for row in book.fixtures.values() if not row.off(day)} | {line.fixture_id for line in mine}
    entered = len(mine) + sum(row.game_date == day for row in book.uncounted)
    picks = []
    for line in mine:
        if line.grade not in GRADES[:2]:
            continue
        group = GROUP[line.market]
        chance, one = chance_of(line, states[group], seconds, shares, values[group]), compared[line.key]
        if not chance.book and (odds := real.get(line.key)):  # Those of another bookmaker's line are not known.
            begins = start_chance([equal.get(line.key, line.odds)], odds)
            chance = replace(chance, p=max(0.0, chance.p + begins - EVEN))
            line = replace(line, odds=odds)
        chance = _beside_pinnacle(chance, one, line, own_shares, values[group], states[group].move)
        wait = {pinnacle.GONE: NOT_NOW["gone"], pinnacle.CHANGED: NOT_NOW["changed"]}.get(one.verdict, "")
        where = chance.book or one.book
        tax = taxes.tax_of(where)
        picks.append(Pick(line, chance, line.odds * KEEPS[tax], _blocked(line, book, now) or wait or NO_EDGE, players_of(line, book), where, tax))
    # Only a bet on a game line blocks a pick or counts as one. A bet on the winner is a test, and the others stand apart.
    tonight = [one for one in portfolio.proven(account.coupons) if any(leg.game_date == day for leg in one.coupon.legs)]
    picks, bets = _choose(picks, tonight, choices, money)
    placed = sum(one.coupon.origin == PROGRAM for one in tonight)
    fun = fun_nights(account, entries)
    shown = Evening(night, choices, len(games), entered, tuple(sorted(picks, key=lambda pick: pick.order)), tuple(bets), None,
                    placed, sum(money.week[0] <= one <= money.week[1] for one in fun), money, states, shares,
                    compared=compared, pinnacle_shares=own_shares, usual=equal, past=tuple(past), books=taxes.books)
    return _with_fun(shown, fun) if choices.fun and shown.state == NOTHING and not placed else shown


def _beside_pinnacle(chance: Chance, one: pinnacle.Compared, line: Line, shares: Mapping[str, Share], value: LineValue,
                     move: float) -> Chance:
    """The chance of a pick with Pinnacle's line taken into account.

    With another bookmaker's line that counts as well, the lower of the two chances holds: the larger of several gaps
    would be right too rarely. ``move`` stays the points above the start, which the form needs for a line I type there.
    """
    if one.verdict not in pinnacle.COUNTS:
        return chance
    share, gap = shares[family(line.market)], one.toward(line.side)
    p = one.chance(line.side, share, value, move)
    if chance.verdict in (MINE, OTHER, SAME) and chance.p <= p:
        return replace(chance, from_pinnacle=gap)
    begins = chance.p - value.d * chance.move
    return replace(chance, p=p, move=(p - begins) / value.d, from_pinnacle=gap)


def _choose(picks: list[Pick], tonight: Sequence[Settled], choices: Choices, money: Picture) -> tuple[list[Pick], list[Bet]]:
    """Decide about every pick. The order never looks at a result, and nothing here raises a stake after a loss."""
    decided: dict[tuple, Pick] = {}
    taken = {leg.fixture_id for one in tonight for leg in one.coupon.legs}
    placed = [one for one in tonight if one.coupon.origin == PROGRAM]

    def say(pick: Pick, decision: str) -> None:
        decided[pick.line.key] = replace(pick, decision=decision)

    free = []
    for pick in sorted(picks, key=lambda one: one.order):
        if pick.decision in NOT_NOW.values():
            say(pick, pick.decision)
        elif pick.line.fixture_id in taken:
            say(pick, HAVE)
        else:
            free.append(pick)

    bets: list[Bet] = []
    room = money.week_left
    singles, games = [], set()
    for pick in free:
        if not pick.pays:
            say(pick, TAXED if pick.pays_before_tax else NO_EDGE)
        elif pick.line.fixture_id in games:
            say(pick, WEAKER)
        else:
            games.add(pick.line.fixture_id)
            singles.append(pick)
    for place, pick in enumerate(singles):
        if choices.mode == PER_DAY and (place or placed):
            say(pick, ONE_A_DAY)
            continue
        if money.capital is None:
            say(pick, NO_CAPITAL)
            continue
        wanted = stake_of(pick.chance.p, pick.odds, money.capital, money.capital)
        stake = min(wanted, math.floor(room / PLN + 1e-9) * PLN)
        if stake < PLN:
            say(pick, USED_UP if wanted >= PLN else TOO_SMALL)
            continue
        room -= stake
        say(pick, BET)
        bets.append(make_bet([decided[pick.line.key]], stake))
    # Only when tonight has no single that pays, also not one that I have placed or whose game has begun.
    if not placed and choices.mode == PER_GAME and not any(pick.pays for pick in picks):
        bets = _double([pick for pick in free if pick.pays_before_tax], money, say, decided)
    return list(decided.values()), bets


def _pair_of(free: Iterable[Pick]) -> list[Pick]:
    """The first two picks of the order from different games and of one bookmaker; empty when there are none. Only the first
    pick of each game takes part. Lines whose bookmaker is not known belong together, and never to a known one."""
    first: dict[str, Pick] = {}
    for pick in free:
        first.setdefault(pick.line.fixture_id, pick)
    legs = list(first.values())
    return next(([one, other] for place, one in enumerate(legs) for other in legs[place + 1:]
                 if one.book.casefold() == other.book.casefold()), [])


def _double(free: Sequence[Pick], money: Picture, say, decided: Mapping[tuple, Pick]) -> list[Bet]:
    """The first two picks of one bookmaker, when both pay before the tax and the double after it."""
    legs = _pair_of(free)
    if not legs or not double_pays(legs):
        return []
    trial = make_bet(legs, PLN)
    if money.capital is None:
        for pick in legs:
            say(pick, NO_CAPITAL)
        return []
    wanted = stake_of(trial.chance, trial.odds, money.capital, money.capital)
    stake = min(wanted, math.floor(money.week_left / PLN + 1e-9) * PLN)
    games = {pick.line.fixture_id for pick in legs}
    for pick in free:
        if pick not in legs and pick.line.fixture_id in games:
            say(pick, WEAKER)
    for pick in legs:
        say(pick, IN_DOUBLE if stake >= PLN else USED_UP if wanted >= PLN else TOO_SMALL)
    return [make_bet([decided[pick.line.key] for pick in legs], stake)] if stake >= PLN else []


def _bet_key(leg: Leg) -> tuple[str, str, str, str]:
    """The same bet at any line."""
    return leg.fixture_id, leg.game_date, leg.market, leg.side


def fun_nights(account: Account, entries: Iterable[Entry]) -> list[date]:
    """The night of every coupon of the fun plan that I placed.

    A bet that the fun plan had offered counts too when it was saved as my own choice, for example at another line:
    otherwise the fun plan would offer a second coupon for that night.
    """
    offered = {_bet_key(leg_of(leg)) for entry in entries if entry.kind == bets_store.PROPOSAL and entry.body.get("fun")
               for leg in entry.body["fun"]["legs"]}
    return [one.coupon.night for one in account.coupons if one.coupon.origin == FUN or (
        one.coupon.origin == OWN and one.coupon.kind not in (PAIR, PROMO) and any(_bet_key(leg) in offered for leg in one.coupon.legs))]


def _with_fun(shown: Evening, nights: Sequence[date]) -> Evening:
    """The fun plan: one single for the strongest pick, 1% of the capital, at most one a night and three a week."""
    money = shown.money
    free = [pick for pick in shown.picks if pick.decision not in (*NOT_NOW.values(), HAVE)]
    edge = {USED_UP, TOO_SMALL, NO_CAPITAL, ONE_A_DAY} & {pick.decision for pick in shown.picks}
    if money.capital is None:
        block = "it needs a confirmed balance"
    elif shown.night in nights:
        block = "you have placed tonight's coupon"
    elif shown.fun_placed >= FUN_PER_WEEK:
        block = f"you have placed {FUN_PER_WEEK} coupons this NBA week"
    elif not free or edge:
        block = "there is no pick for it"
    else:
        stake = math.floor(min(FUN_STAKE * money.capital, money.week_left) / PLN + 1e-9) * PLN
        block = "" if stake >= PLN else "the weekly limit is used up" if money.week_left < PLN else "1% of your capital is below 1 PLN"
    if block:
        return replace(shown, fun_block=block)
    first = replace(free[0], decision=FUN_ONLY)
    return replace(shown, fun=make_bet([first], stake, fun=True),
                   picks=tuple(first if pick.line.key == first.line.key else pick for pick in shown.picks))


# --- What was shown --------------------------------------------------------------------------------------------


def proposal_body(shown: Evening) -> dict:
    """The proposal as it is stored: what was proposed, by which choices and from which numbers. A bet has a tax of its own
    only when its bookmaker takes another one than the switch of the page says."""
    def body(bet: Bet) -> dict:
        return {**bet.body, **({} if bet.tax == shown.choices.tax else {"tax": bet.tax})}

    return {"night": shown.night.isoformat(), "headline": shown.headline, "tax": shown.choices.tax, "mode": shown.choices.mode,
            "capital": shown.money.capital, "week_left": shown.money.week_left,
            "moves": {name: round(state.move, 4) for name, state in shown.states.items()},
            "t": {name: round(share.t, 4) for name, share in shown.shares.items()},
            **({"t_pinnacle": {name: round(share.t, 4) for name, share in shown.pinnacle_shares.items()}}
               if any(pick.chance.from_pinnacle is not None for pick in shown.picks) else {}),
            "bets": [body(bet) for bet in shown.bets], "fun": body(shown.fun) if shown.fun else None,
            "picks": [pick.leg(PROGRAM).body() for pick in shown.picks]}


def store_changes(shown: Evening, entries: Iterable[Entry]) -> list[Change]:
    """What to save after showing the evening: new readings, and the proposal when it is not the one shown last.

    An evening without picks is stored only when it takes back an earlier proposal.
    """
    changes = [*reading_changes(shown.states, shown.shares), *reading_changes({}, shown.pinnacle_shares, pinnacle.FAMILY)]
    last = bets_store.latest(entries, bets_store.PROPOSAL).get(shown.night.isoformat())
    if shown.picks or (last and last.body["picks"]):
        body = proposal_body(shown)
        if last is None or bets_store._json(last.body) != bets_store._json(body):
            changes.append(Change(bets_store.PROPOSAL, shown.night.isoformat(), body, last.revision if last else 0))
    return changes


def as_stored(shown: Evening, now: datetime) -> list[Entry]:
    """The evening as an entry that was not saved, for the Demo."""
    return [Entry(0, bets_store.PROPOSAL, shown.night.isoformat(), 10**6, now, proposal_body(shown))]


def in_force(entries: Iterable[Entry], night: date, moment: datetime) -> Entry | None:
    """The proposal of a night that was shown last at a moment."""
    return max((entry for entry in entries if entry.kind == bets_store.PROPOSAL and entry.key == night.isoformat()
                and entry.recorded_at <= moment), key=lambda entry: entry.revision, default=None)


def _takes(leg: Leg, proposed: Leg) -> bool:
    """The same bet at the proposed line or a better one."""
    if (leg.fixture_id, leg.game_date, leg.market, leg.side) != (
            proposed.fixture_id, proposed.game_date, proposed.market, proposed.side):
        return False
    return leg.line <= proposed.line if leg.side == "OVER" else leg.line >= proposed.line


def with_origin(coupon: Coupon, entries: Iterable[Entry]) -> tuple[Coupon, str]:
    """The coupon marked with who chose it, by the proposal shown when it was placed, and the reason in one sentence.

    It is the program's only as a whole: the same bets, each at the proposed line or a better one, and real odds that
    are worth taking. The fun plan has no lowest odds. A coupon placed after a tipoff, or without a stored proposal, is
    my own choice. The numbers shown for its picks are kept in every case.
    """
    if coupon.kind != LINES:
        return replace(coupon, legs=tuple(replace(leg, origin=OWN, shown={}) for leg in coupon.legs), proposal={}), WHY_APART[coupon.kind]
    found = in_force(entries, coupon.night, coupon.placed_at)
    late = coupon.first_tipoff is not None and coupon.placed_at >= coupon.first_tipoff
    if found is None or late:
        why = "it was placed after its game had started" if late else "no proposal was stored for that evening by then"
        return replace(coupon, legs=tuple(replace(leg, origin=OWN, shown={}) for leg in coupon.legs), proposal={}), \
            f"It counts as your own choice: {why}."
    body, origin, why = found.body, OWN, "This is your own choice. It is kept apart from the program's picks."
    for bet, name in [*((bet, PROGRAM) for bet in body["bets"]), *(((body["fun"], FUN),) if body.get("fun") else ())]:
        proposed = [leg_of(leg) for leg in bet["legs"]]
        if len(proposed) != len(coupon.legs) or not all(any(_takes(leg, one) for one in proposed) for leg in coupon.legs):
            continue
        if name == PROGRAM and coupon.odds < bet["lowest_odds"] - 0.005:
            why = (f"It counts as your own choice: the program takes this bet only at real odds of {bet['lowest_odds']:.2f} or "
                   "more.")
            continue
        origin = name
        why = "This is the program's proposal." if name == PROGRAM else "This is the coupon of the fun plan."
        break
    shown = {(leg["fixture_id"], leg["market"], leg["side"]): leg.get("shown") or {} for leg in body["picks"]}
    return replace(coupon, legs=tuple(replace(leg, origin=origin, shown=shown.get((leg.fixture_id, leg.market, leg.side), {}))
                                      for leg in coupon.legs), proposal={"night": found.key, "revision": found.revision}), why


def usual_odds(leg: Leg, lines: Iterable[Line], default_odds: Mapping[str, float]) -> float:
    """The odds of my stored line for the market of a bet, else the default odds of Settings."""
    stored = next((line for line in lines if line.key == (leg.fixture_id, leg.game_date, leg.market)), None)
    return stored.odds if stored else default_odds["full" if leg.market == "full" else "q1"]


def start_chance(usual: Sequence[float], odds: float) -> float:
    """Where each bet of a coupon I am typing starts, from its usual odds and the real odds before tax.

    The usual odds stand for two equal sides. Higher ones say that the bookmaker gives my side less than one half; a
    double shares this equally between its bets. Equal sides never pay more than 2.00, so usual odds above it count as it.
    """
    equal = math.prod(min(one, 1 / EVEN) for one in usual)
    return EVEN * min(1.0, equal / odds) ** (1 / len(usual))


def cost_chance(chance: float, usual: Sequence[float], odds: float) -> float:
    """The chance that the cost of a coupon is counted with; no rule and no reading uses it.

    The start of a bet is one half at most, also at odds below the usual ones, because low odds are no reason to bet. For what
    the bet costs they do say something: the bookmaker then gives my side more than one half. So here the start goes by the
    odds in both directions, and a gain or loss of the line stays on top of it. ``odds`` are before tax.
    """
    equal, each = math.prod(min(one, 1 / EVEN) for one in usual), 1 / len(usual)
    above = max(0.0, EVEN * (equal / odds) ** each - EVEN)
    return min(SUREST, chance ** each + above) ** len(usual) if above else chance


def tax_at(entries: Iterable[Entry], moment: datetime) -> str:
    """What the switch of the page said at a moment."""
    said = [entry.body["value"] for entry in entries if entry.kind == bets_store.SETTING and entry.key == TAX and entry.recorded_at <= moment]
    return said[-1] if said else NO_TAX


def _before_tax(coupons: Iterable[Settled], entries: Iterable[Entry], lines: Iterable[Line],
                default_odds: Mapping[str, float]) -> Iterable[tuple[Coupon, list[float], float]]:
    """My stored coupons with the usual odds of each bet and their odds before tax.

    The tax is the one stored with the coupon; without one, what the switch said when the coupon was typed, or when the
    proposal of a coupon on paper was shown.
    """
    taxes = [entry for entry in entries if entry.kind == bets_store.SETTING and entry.key == TAX]
    stored: dict[tuple, Line] = {}
    for line in lines:
        stored.setdefault(line.key, line)
    for one in coupons:
        coupon = one.coupon
        tax = coupon.tax or tax_at(taxes, coupon.entered_at or coupon.placed_at)
        usual = [usual_odds(leg, filter(None, [stored.get((leg.fixture_id, leg.game_date, leg.market))]), default_odds)
                 for leg in coupon.legs]
        yield coupon, usual, coupon.odds / KEEPS[tax]


def starts(coupons: Iterable[Settled], entries: Iterable[Entry], lines: Iterable[Line],
           default_odds: Mapping[str, float]) -> dict[str, float]:
    """Where each bet of my stored coupons started, by coupon: the rule of the form, without any gain of the line."""
    return {coupon.key: start_chance(usual, odds) for coupon, usual, odds in _before_tax(coupons, entries, lines, default_odds)}


def cost_chances(coupons: Iterable[Settled], entries: Iterable[Entry], lines: Iterable[Line],
                 default_odds: Mapping[str, float]) -> dict[str, float]:
    """The chance that the cost of each coupon is counted with: from the stored chance, or from the start without one."""
    return {coupon.key: cost_chance(start_chance(usual, odds) ** len(usual) if coupon.chance is None else coupon.chance, usual, odds)
            for coupon, usual, odds in _before_tax(coupons, entries, lines, default_odds)}


def leg_chance(leg: Leg, shown: Evening | None, values: Mapping[str, LineValue], start: float = EVEN) -> float:
    """The chance of a bet I am typing: its start, with what the line of tonight's pick gains or loses.

    A line on the coupon that is worse than the one of the pick lowers it. A better one is not trusted to raise it. A line
    that is no pick has the points of its gap to Pinnacle, so that the form and the table of the evening agree.
    """
    pick = next((pick for pick in shown.picks if pick.line.key == (leg.fixture_id, leg.game_date, leg.market)
                 and pick.line.side == leg.side), None) if shown else None
    one = shown.compared.get((leg.fixture_id, leg.game_date, leg.market)) if shown else None
    if leg.line is None or pick is None and (one is None or one.verdict not in pinnacle.COUNTS):
        return start
    value = values[GROUP[leg.market]]
    if pick is not None:
        line, move = pick.chance.line, pick.chance.move
    else:
        line, move = one.line.line, one.points(leg.side, shown.pinnacle_shares[family(leg.market)], 0.0, value.reach)
    worse = leg.line - line if leg.side == "OVER" else line - leg.line
    points = move - max(0.0, worse)
    return max(0.0, start + value.d * max(-value.reach, min(points, value.reach)))


def usual_of(legs: Iterable[Leg], shown: Evening, lines: Iterable[Line], default_odds: Mapping[str, float]) -> list[float]:
    """The odds of two equal sides for each bet of a coupon that I am typing."""
    lines = list(lines)
    return [shown.usual.get((leg.fixture_id, leg.game_date, leg.market)) or usual_odds(leg, lines, default_odds) for leg in legs]


def bet_cost_chance(bet: Bet, shown: Evening) -> float:
    """The chance that the cost of a proposed coupon is counted with. The fun plan has no chance but the start."""
    usual, odds = [shown.usual.get(pick.line.key) or pick.line.odds for pick in bet.picks], bet.odds / KEEPS[bet.tax]
    return cost_chance(start_chance(usual, odds) if bet.fun else bet.chance, usual, odds)


def form_tax(legs: Iterable[Leg], shown: Evening) -> tuple[str, str]:
    """The tax that a coupon I am typing starts with, and the bookmakers it comes from: those of my stored lines of its games.
    With one that takes tax it is 12%. Without a known one it is the switch of the page."""
    books = {}
    for leg in legs:
        key = leg.fixture_id, leg.game_date, leg.market
        pick = next((pick for pick in shown.picks if (pick.line.key, pick.line.side, pick.chance.line) == (key, leg.side, leg.line)), None)
        if name := pick.book if pick else shown.compared[key].book if key in shown.compared else "":
            books[name.casefold()] = name
    taxes = {shown.tax_of(name) for name in books.values()} or {shown.choices.tax}
    return TAX_12 if TAX_12 in taxes else NO_TAX, " and ".join(books.values())


def coupon_chance(legs: Sequence[Leg], shown: Evening, values: Mapping[str, LineValue], lines: Iterable[Line],
                  default_odds: Mapping[str, float], odds: float | None, tax: str | None = None) -> float | None:
    """The chance of the coupon I am typing at its real odds, payout divided by stake. None with a bet on the winner or a player.
    Without ``tax`` it is that of ``form_tax``."""
    if any(leg.market in (WINNER, PLAYER) for leg in legs):
        return None
    usual = usual_of(legs, shown, lines, default_odds)
    start = EVEN if odds is None else start_chance(usual, odds / KEEPS[tax or form_tax(legs, shown)[0]])
    return math.prod(leg_chance(leg, shown, values, start) for leg in legs)


def skipped(entries: Iterable[Entry], coupons: Iterable[Settled], scores: Scores, now: datetime) -> list[Settled]:
    """The program's bets that I did not place, settled on paper at the stored odds and the tax chosen then.

    For every game the last proposal shown before its tipoff counts, also one that no longer has the game. A bet is
    mine when any coupon has it, also at another line and as my own choice.
    """
    versions: dict[str, list[Entry]] = {}
    for entry in entries:
        if entry.kind == bets_store.PROPOSAL and entry.recorded_at <= now:
            versions.setdefault(entry.key, []).append(entry)
    mine = {_bet_key(leg) for one in coupons if one.coupon.kind not in (PAIR, PROMO) for leg in one.coupon.legs}
    found = []
    for night, shown in versions.items():
        shown.sort(key=lambda entry: entry.revision)
        last: dict[str, tuple[Entry, Mapping | None]] = {}
        tipoffs: dict[str, datetime | None] = {}  # Of every game so far, as the newest proposal that has it says.
        for entry in shown:
            tipoffs |= {leg["fixture_id"]: leg_of(leg).tipoff for leg in entry.body["picks"]}
            for fixture_id, tipoff in tipoffs.items():
                if tipoff is None or entry.recorded_at < tipoff:
                    bet = next((bet for bet in entry.body["bets"]
                                if any(leg["fixture_id"] == fixture_id for leg in bet["legs"])), None)
                    last[fixture_id] = (entry, bet)
        unique = {id(bet): (entry, bet) for entry, bet in last.values() if bet is not None}
        for number, (entry, bet) in enumerate(unique.values()):
            legs = tuple(leg_of(leg) for leg in bet["legs"])
            if any(_bet_key(leg) in mine for leg in legs):
                continue
            first = min((leg.tipoff for leg in legs if leg.tipoff), default=entry.recorded_at)
            if first > now:
                continue  # Still to be placed.
            coupon = Coupon(f"paper:{night}:{number}", legs, bet["stake"], bet["payout"], entry.recorded_at, tax=bet.get("tax"))
            found.append(Settled(coupon, automatic(coupon, scores)))
    return found


# --- How close is an edge --------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Distance:
    """How far a group is from the move at which a single, or a double after tax, pays."""

    state: GroupState
    odds: float  # Stored, before the tax.
    single: float  # Points needed.
    double: float | None  # Points that each bet of a double needs; None without tax.
    reach: float
    tax: str = NO_TAX

    @property
    def possible(self) -> bool:
        """Whether a single can pay at all: a larger move than was measured is never counted."""
        return self.single <= self.reach


def distances(shown: Evening, values: Mapping[str, LineValue], default_odds: Mapping[str, float]) -> list[Distance]:
    """The three groups with the points they need, at tonight's usual odds or the default ones, each with the tax of that line.
    Without a pick it is the tax of the bookmaker of my fetched lines, or else the switch of the page."""
    rows = []
    for group, state in shown.states.items():
        prices = sorted((pick.line.odds, pick.tax) for pick in shown.picks if GROUP[pick.line.market] == group)
        odds, tax = prices[len(prices) // 2] if prices else (default_odds["full" if group == "full" else "q1"],
                                                            shown.tax_of(book_name(shown.books.book)))
        keeps = KEEPS[tax]
        value = values[group]
        both = None if keeps == 1 else needed_move(min(odds, HIGHEST_ODDS) * math.sqrt(keeps), value)
        rows.append(Distance(state, odds, needed_move(min(odds * keeps, HIGHEST_ODDS), value), both, value.reach, tax))
    return rows


def second_text(pick: Pick) -> str:
    """What the second line means for a pick, in a few words."""
    chance = pick.chance
    if chance.second is None:
        return ""
    gap = abs(chance.second.line - pick.line.line)
    return {MINE: "Keep your line, it is better", OTHER: f"Take the line of {chance.book}, {chance.line:.1f}",
            SAME: f"{chance.second.book} has the same line",
            APART: f"{gap:g} apart, but not typed within 10 minutes, so it is not used",
            CHECK_BOTH: f"{gap:g} apart: check both lines again first"}[chance.verdict]


def can_type(pick: Pick) -> bool:
    """Whether a second line still makes sense for a pick."""
    return pick.decision not in (NOT_NOW["started"], NOT_NOW["off"], NOT_NOW["late"])
