"""What an offer of a bookmaker is worth: a freebet, higher odds, a refund of a lost stake, or play without the tax.

No Streamlit, no network and no source here. Amounts are grosz, as fractions until they are shown. An offer has two
results that count: what I have more or less when the bet wins and when it loses. Its value is their mean by the chance
of the bet. ``r`` is what 1 PLN of stake pays: the decimal odds, or the odds times 0.88 when 12% tax is taken.

    freebet                  wins F(r - 1), or F x r when the stake comes back; loses nothing
    higher odds              wins S(r' - 1), r' from the higher odds; loses S
    refund of a lost stake   wins S(r - 1); loses S - R, where a refund R as a freebet counts only what a freebet is worth
    no tax                   wins S(odds - 1); loses S

On a whole line the points can equal it. Then a stake comes back and a freebet is taken as lost.

A turnover condition asks for further bets of ``times`` the bonus or the amount. Each of them costs the usual margin, tax
included, so a bonus is worth less by times x margin. It is never worth less than nothing, because I can leave it.

The chance never comes from our model. docs/METHODOLOGY.md, "Promotions", has the same formulas with an example of each.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace

from .arbitrage import HIGHEST, KEEP, LOWEST, STEP, covering_stake

FREEBET, BOOST, REFUND, NO_TAX = "freebet", "boost", "refund", "no_tax"
KINDS = {FREEBET: "Freebet", BOOST: "Higher odds", REFUND: "Refund of a lost stake", NO_TAX: "No tax"}
CASH = "cash"  # A refund is CASH or a FREEBET.
OF_BONUS, OF_AMOUNT = "bonus", "amount"
TURNOVER_OF = {OF_BONUS: "what the offer pays", OF_AMOUNT: "the amount of the offer"}
EVEN = 0.5
TABLE_ODDS = (1.5, 1.8, 2.0, 2.5, 3.0, 4.0, 6.0)
MOST_TIMES = 100.0
SMALL = 1e-9


class PromotionError(ValueError):
    """The typed terms cannot be worked out; the text says why."""


@dataclass(frozen=True, slots=True)
class Turnover:
    """Further bets that the bookmaker asks for before a bonus can be paid out."""

    times: float = 0.0
    of: str = OF_BONUS
    margin: float = 0.0  # What 1 PLN of such a bet costs on average, tax included.

    def left(self, bonus: float, amount: float) -> float:
        """What is left of a bonus after its turnover; 0 when the turnover costs more than the bonus."""
        if bonus <= 0 or not self.times:
            return bonus
        return max(0.0, bonus - self.times * self.margin * (bonus if self.of == OF_BONUS else amount))


@dataclass(frozen=True, slots=True)
class Offer:
    """The terms of an offer and the bet I would use it for."""

    kind: str
    amount: int  # Grosz: the freebet, or my stake.
    odds: float  # The normal odds of the bet.
    chance: float  # Of a win when the bet is not a push.
    taxed: bool = False  # The bookmaker takes 12% of every stake, also of a freebet.
    boosted: float | None = None  # The higher odds of BOOST.
    lowest_odds: float | None = None
    highest_stake: int | None = None
    stake_back: bool = False  # A winning freebet also pays its own amount.
    refund: int | None = None  # Grosz that come back after a loss; the whole stake when it is empty.
    refund_as: str = CASH
    turnover: Turnover = Turnover()
    push: float = 0.0  # The chance that the points equal a whole line.

    @property
    def pays(self) -> float:
        """What 1 PLN pays without the offer."""
        return self.odds * (KEEP if self.taxed else 1.0)

    @property
    def taken_odds(self) -> float:
        """The odds on the coupon."""
        return self.boosted if self.kind == BOOST else self.odds

    @property
    def stake(self) -> int:
        """The stake or freebet that the offer covers."""
        return self.amount if self.highest_stake is None else min(self.amount, self.highest_stake)


@dataclass(frozen=True, slots=True)
class Value:
    """What an offer is worth on average, in grosz."""

    stake: int
    win: float  # What I have more when the bet wins.
    lose: float  # What I have more when it loses; below 0 for a lost stake.
    value: float
    without: float | None  # The same bet without the offer; None for a freebet, which costs nothing.
    turnover_cost: float  # What the further bets take from the bonus on average.
    eaten: bool = False  # The turnover takes the whole bonus.

    @property
    def percent(self) -> float:
        return self.value / self.stake

    @property
    def nothing(self) -> bool:
        """Whether the offer is worth nothing: at best it brings back what it costs."""
        return self.value < 0.5


def check(offer: Offer) -> None:
    """Refuse terms that cannot be right, and a bet for which the offer does not count."""
    if offer.kind not in KINDS:
        raise PromotionError("Choose the kind of offer")
    if offer.amount <= 0:
        raise PromotionError("Enter the freebet" if offer.kind == FREEBET else "Enter the stake")
    for odds, name in ((offer.odds, "normal"), *(((offer.boosted, "higher"),) if offer.kind == BOOST else ())):
        if odds is None or not LOWEST <= odds <= HIGHEST:
            raise PromotionError(f"The {name} odds must be decimal odds from {LOWEST:.2f} to {HIGHEST:.0f}")
    if offer.kind == BOOST and offer.boosted <= offer.odds:
        raise PromotionError("The higher odds are not above the normal ones")
    if not 0 < offer.chance < 1:
        raise PromotionError("The chance must be between 0% and 100%")
    if offer.lowest_odds and offer.taken_odds < offer.lowest_odds - SMALL:
        raise PromotionError(f"The offer counts only from odds of {offer.lowest_odds:.2f}. This bet has {offer.taken_odds:.2f}")
    if offer.highest_stake is not None and offer.highest_stake <= 0:
        raise PromotionError("The highest stake must be above 0")
    if offer.refund is not None and offer.refund <= 0:
        raise PromotionError("The refund must be above 0")
    if not 0 <= offer.turnover.times <= MOST_TIMES:
        raise PromotionError(f"The turnover must be from 0 to {MOST_TIMES:.0f} times")


def refund_of(offer: Offer) -> float:
    """What a lost bet brings back in money, after the turnover. A freebet counts only what it is worth on a bet like this
    one, and its turnover is due only when it wins."""
    amount = min(offer.stake, offer.refund if offer.refund is not None else offer.stake)
    if offer.refund_as == CASH:
        return offer.turnover.left(amount, offer.stake)
    return (1 - offer.push) * offer.chance * offer.turnover.left(amount * max(0.0, offer.pays - 1), amount)


def bonuses(offer: Offer) -> tuple[float, float]:
    """What the offer adds when the bet wins and when it loses, after the turnover."""
    stake = offer.stake
    if offer.kind == REFUND:
        return 0.0, refund_of(offer)
    if offer.kind == FREEBET:
        bonus = stake * (offer.pays if offer.stake_back else max(0.0, offer.pays - 1))
    elif offer.kind == BOOST:
        bonus = stake * (offer.boosted - offer.odds) * (KEEP if offer.taxed else 1.0)
    else:
        bonus = stake * (offer.odds - offer.pays)
    return offer.turnover.left(bonus, stake), 0.0


def states(offer: Offer) -> tuple[float, float]:
    """What I have more when the bet wins and when it loses, after the turnover."""
    plain = (0.0, 0.0) if offer.kind == FREEBET else (offer.stake * (offer.pays - 1), -float(offer.stake))
    return tuple(base + bonus for base, bonus in zip(plain, bonuses(offer), strict=True))  # type: ignore[return-value]


def _mean(offer: Offer, win: float, lose: float) -> float:
    return (1 - offer.push) * (offer.chance * win + (1 - offer.chance) * lose)


def value(offer: Offer) -> Value:
    """The value of an offer. Raises ``PromotionError``."""
    check(offer)
    win, lose = states(offer)
    worth = _mean(offer, win, lose)
    easy = replace(offer, turnover=Turnover())
    free = states(easy)
    without = None if offer.kind == FREEBET else _mean(offer, offer.stake * (offer.pays - 1), -float(offer.stake))
    return Value(offer.stake, win, lose, worth, without, _mean(offer, *free) - worth,
                 max(bonuses(offer)) < 0.5 <= max(bonuses(easy)))


def by_odds(offer: Offer, odds: Sequence[float] = TABLE_ODDS) -> list[tuple[float, Value]]:
    """The same offer on bets with other odds and the same margin: twice the odds have half the chance. Higher odds keep
    their ratio to the normal ones. Odds that the offer does not allow are left out."""
    found = []
    for one in odds:
        chance = offer.chance * offer.taken_odds / one
        ratio = one / offer.taken_odds
        other = replace(offer, odds=offer.odds * ratio, boosted=None if offer.boosted is None else one, chance=chance)
        if chance < 1 and other.odds >= LOWEST and not (offer.lowest_odds and one < offer.lowest_odds - SMALL):
            found.append((one, value(other)))
    return found


@dataclass(frozen=True, slots=True)
class Cover:
    """The other side at another bookmaker, and what both bets give together."""

    stake: int
    payout: int
    win: float  # If the bet of the offer wins.
    lose: float
    exact: bool  # False when a part of it is an average: a turnover, or a refund as a freebet.

    @property
    def sure(self) -> float:
        """The smaller result: what stays whoever wins."""
        return min(self.win, self.lose)


def cover(offer: Offer, odds: float, taxed: bool, *, step: int = STEP) -> Cover:
    """Cover the other side so that both results are as equal as the rounding allows. Of the stakes one step apart the one
    with the larger sure part is taken."""
    check(offer)
    if not LOWEST <= odds <= HIGHEST:
        raise PromotionError(f"The odds of the other side must be decimal odds from {LOWEST:.2f} to {HIGHEST:.0f}")
    if step < 1:
        raise PromotionError("The step must be at least 0.01")
    win, lose = states(offer)
    pays = odds * (KEEP if taxed else 1.0)
    best = covering_stake(win - lose, pays, step)
    paid = lambda stake: math.floor(stake * pays + 1e-6)  # noqa: E731
    stake = max((max(0, one) for one in (best, best - step, best + step)), key=lambda one: min(win - one, lose + paid(one) - one)) if best > 0 else 0
    payout = paid(stake)
    exact = not offer.turnover.times and not (offer.kind == REFUND and offer.refund_as == FREEBET)
    return Cover(stake, payout, win - stake, lose + payout - stake, exact)
