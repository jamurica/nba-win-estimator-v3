"""The chance that a promotion is worked out with, and its texts. No Streamlit here.

The chance never comes from our model. In this order: Pinnacle's odds of exactly this line from a fetch of the last ten
minutes, both odds of a second bookmaker that I typed, and one half when my odds are those of two equal sides. A fetch or
a pair of odds has the margin taken out in proportion. Without any of them there is no value.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from .. import market_store, market_values, pregame
from ..line_value import LineValue
from ..market_values import WINNER
from ..promotions import FREEBET, KINDS, NO_TAX, REFUND, Offer, Value
from .coupons import COVER
from .real_chance import EVEN, GROUP
from .summary import plain

NEAR = 0.10  # Odds this close to the usual ones of Settings are those of two equal sides.
PINNACLE, SECOND, HALF = "pinnacle", "second", "half"
MARKED = {**KINDS, COVER: "The other side that covers an offer"}
WARNING = "An offer is no reason for a larger stake than usual."


@dataclass(frozen=True, slots=True)
class Bet:
    """The bet that an offer is used for. Without a game it is any other bet."""

    game: Mapping | None = None  # fixture_id, game_date, away_team_id, home_team_id and tipoff_utc.
    market: str = ""
    side: str = ""
    line: float | None = None


@dataclass(frozen=True, slots=True)
class Chance:
    """The chance of a win when the bet is no push, and where it comes from."""

    p: float
    source: str
    text: str


def push_of(bet: Bet, values: Mapping[str, LineValue]) -> float:
    """The chance that the points equal the line: only on a whole line of a total or a Q1 line."""
    if bet.market not in GROUP or bet.line is None or not float(bet.line).is_integer():
        return 0.0
    return values[GROUP[bet.market]].d


def from_pinnacle(offers: Iterable[pregame.Offer], bet: Bet, now: datetime) -> tuple[Chance | None, str]:
    """Pinnacle's chance of exactly this bet, or why there is none."""
    if bet.game is None or not bet.side or (bet.line is None and bet.market != WINNER):
        return None, "choose the game, the side and the line of the bet"
    offer = pregame.newest(pregame.of_day([one for one in offers if one.at <= now], bet.game), pregame.REFERENCE)
    if offer is None:
        return None, "no fetch of this date has Pinnacle's lines"
    if now - offer.at > pregame.OLD:
        return None, f"Pinnacle's lines are from {pregame.poland(offer.at)}, older than {int(pregame.OLD.total_seconds() // 60)} minutes"
    quote = offer.at_line(market_store.game_key(bet.game), bet.market, None if bet.market == WINNER else bet.line)
    if quote is None:
        return None, f"Pinnacle does not show this line at {pregame.poland(offer.at)}"
    first = bet.side == market_values.SIDES[bet.market][0]
    return Chance(quote.over if first else 1 - quote.over, PINNACLE,
                  f"from Pinnacle's odds {quote.first:.2f} / {quote.second:.2f} of this line at {pregame.poland(offer.at)}, without the margin"), ""


def chance_of(offers: Iterable[pregame.Offer], bet: Bet, now: datetime, *, second: tuple[float | None, float | None], odds: float | None,
              usual: float) -> tuple[Chance | None, str]:
    """The chance of the bet and why a better source was not used. ``second`` are the odds of my side and of the other side
    at a second bookmaker, ``odds`` the normal ones of mine and ``usual`` those of two equal sides."""
    found, why = from_pinnacle(offers, bet, now)
    if found is not None:
        return found, ""
    if fair := market_values.fair_chances(*second):
        return Chance(fair[0], SECOND, f"from the odds {second[0]:.2f} / {second[1]:.2f} of your second bookmaker, without the margin"), why
    if odds is not None and abs(odds - usual) <= NEAR + 1e-9:
        return Chance(EVEN, HALF, f"one half, because odds of {odds:.2f} are those of two equal sides"), why
    return None, why


def usual_margin(usual: float, keeps: float) -> float:
    """What 1 PLN of an ordinary bet costs on average: one half at the usual odds, after the tax."""
    return max(0.0, 1 - EVEN * usual * keeps)


def percent(value: float) -> str:
    return f"{100 * value:.1f}%".replace("-", "\u2212")


def verdict(offer: Offer, found: Value) -> str:
    """What the offer is worth in one sentence."""
    if found.nothing:
        cost = f", about {plain(-round(found.value) / 100)}" if found.value <= -0.5 else ""
        if found.eaten:
            why = "the turnover costs as much as the bonus brings" + (f", and the bet itself costs money on average{cost}" if cost else "")
        elif offer.kind == FREEBET:
            why = "at these odds its winnings do not cover the tax"
        elif found.value + found.turnover_cost >= 0.5:
            why = f"after the turnover the bet still costs money on average{cost}"
        else:
            why = f"even with it the bet costs money on average{cost}"
        return f"**This offer is worth nothing:** {why}."
    return f"On average this offer brings you about **{plain(round(found.value) / 100)}**, {percent(found.percent)} of the {'freebet' if offer.kind == FREEBET else 'stake'}."


def notes_of(offer: Offer, found: Value) -> list[str]:
    """What the value rests on, in plain sentences."""
    lines = []
    if found.stake < offer.amount:
        lines.append(f"The offer covers a stake of at most {plain(found.stake / 100)}, so only that much is counted.")
    if found.without is not None:
        word = "costs" if found.without < 0 else "gives"
        lines.append(f"The same bet without the offer {word} about {plain(abs(round(found.without)) / 100)} on average.")
    if found.turnover_cost >= 0.5:
        lines.append(f"The turnover takes about {plain(round(found.turnover_cost) / 100)} of it: every further bet costs the usual margin of "
                     f"{percent(offer.turnover.margin)}.")
    if offer.kind == REFUND and offer.refund_as == FREEBET:
        lines.append("A refund as a freebet counts only what a freebet is worth on a bet like this one, not its full amount.")
    if offer.kind == NO_TAX and not offer.taxed:
        lines.append("Without the switch for the tax this offer adds nothing: switch it on when your bookmaker usually takes it.")
    if offer.push:
        again = "a freebet is taken as lost" if offer.kind == FREEBET else "the stake comes back"
        lines.append(f"On a whole line the points equal it in about {percent(offer.push)} of games. Then {again}.")
    return lines


def odds_rows(rows: Sequence[tuple[float, Value]]) -> list[dict]:
    """How the value changes with the odds of the bet."""
    return [{"Odds on the coupon": f"{odds:.2f}", "Value": plain(round(found.value) / 100), "Of the amount": percent(found.percent)}
            for odds, found in rows]
