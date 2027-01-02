"""The tab Promotions of the page My bets: what an offer of a bookmaker is worth, and the other side that covers it."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

import pandas as pd
import streamlit as st

from .. import market_values, promotions
from ..line_value import LineValue
from ..market_values import WINNER
from ..pregame import Chosen, book_name
from ..pregame import Offer as Fetch
from ..promotions import (
    BOOST,
    CASH,
    FREEBET,
    KINDS,
    REFUND,
    TURNOVER_OF,
    Offer,
    PromotionError,
    Turnover,
)
from . import promo_rows, summary
from .coupons import WINNER_LINE, WINNER_SIDES, Leg, grosz
from .proposal import KEEPS, NO_TAX, TAX_12
from .summary import CURRENCY, MARKET, Fixture

KEEP = {"persist_state": "session"}
STAKE_NAMES = {FREEBET: "The freebet", BOOST: "Your stake", REFUND: "Your stake", promotions.NO_TAX: "Your stake"}
REFUNDS = {CASH: "Cash", FREEBET: "A freebet"}
REFUND_KINDS = tuple(REFUNDS)
ANOTHER = "Another one"


@dataclass(frozen=True, slots=True)
class Around:
    """What the page knows."""

    games: Mapping[str, Fixture]  # Tonight's games that have not begun.
    day: str
    fetches: Sequence[Fetch]
    default_odds: Mapping[str, float]
    values: Mapping[str, LineValue]
    now: datetime
    books: Chosen  # My bookmakers, and which of them take the tax.
    taxed: bool  # Whether a bookmaker that I do not name takes it, as chosen on the tab Tonight.


def _key(name: str) -> str:
    return f"promo_{name}"


def _money(label: str, name: str, *, example: str = "", help_text: str | None = None) -> int | None:
    typed = st.number_input(f"{label}, {CURRENCY}", value=None, min_value=0.0, step=1.0, format="%.2f", key=_key(name),
                            placeholder=example or None, help=help_text, **KEEP)
    return grosz(typed) if typed is not None else None


def _odds(label: str, name: str, *, example: str = "", help_text: str | None = None) -> float | None:
    return st.number_input(label, value=None, min_value=1.01, max_value=100.0, step=0.01, format="%.2f", key=_key(name),
                           placeholder=example or None, help=help_text, **KEEP)


def _tax(around: Around, name: str, label: str, start: str, *, unnamed: bool, help_text: str | None = None) -> bool:
    """The bookmaker and its tax. The tax starts from Settings for the chosen one and can be changed here."""
    books = around.books
    names = list({one.casefold(): one for one in (books.mine, books.hand, book_name(books.further), *books.taxed, *books.untaxed) if one}.values())
    chosen = st.selectbox(label, [*names, ANOTHER], index=names.index(start) if start in names else len(names), key=_key(f"{name}_book"), **KEEP)
    taxed = unnamed if chosen == ANOTHER else books.takes_tax(chosen)
    found = st.toggle("It takes 12% tax", value=taxed, key=_key(f"{name}_{chosen}_{taxed}"), help=help_text, **KEEP)
    if chosen != ANOTHER and books.tax_of(chosen) is None:
        st.caption(f"Settings does not say whether {chosen} takes tax, so it starts with 12%.")
    return found


def _bet(around: Around) -> tuple[promo_rows.Bet, Leg | None]:
    """The bet I would use the offer for. Any other bet works too, without Pinnacle."""
    left, right = st.columns(2)
    with left:
        chosen = st.selectbox("Game", list(around.games), index=None, key=_key("game"), placeholder="Another bet, not in this list",
                              format_func=lambda one: f"{around.games[one].away} @ {around.games[one].home}", **KEEP)
    if chosen is None:
        return promo_rows.Bet(), None
    game = around.games[chosen]
    with right:
        market = st.selectbox("Market", [*MARKET, WINNER], key=_key("market"),
                              format_func=lambda one: "Winner" if one == WINNER else MARKET[one].label, **KEEP)
    names = dict(zip(WINNER_SIDES, (game.home, game.away), strict=True)) if market == WINNER else {"OVER": "Over", "UNDER": "Under"}
    left, right = st.columns(2)
    with left:
        side = st.segmented_control("Your side", list(names), format_func=names.get, key=_key(f"side_{market}"), **KEEP) or ""
    with right:
        line = None if market == WINNER else st.number_input("Line", value=None, step=0.5, format="%.1f", key=_key(f"line_{chosen}_{market}"),
                                                             placeholder="For example 224.5", **KEEP)
    identity = {"fixture_id": chosen, "game_date": around.day, "away_team_id": game.away, "home_team_id": game.home, "tipoff_utc": game.tipoff}
    leg = Leg(chosen, around.day, game.away, game.home, market, side, WINNER_LINE if market == WINNER else line, game.tipoff)
    return promo_rows.Bet(identity, market, side, line), leg if side and leg.line is not None else None


def _turnover(keeps: float, usual: float) -> Turnover:
    with st.expander("It has a turnover condition", key=_key("turnover_box")):
        left, right = st.columns(2)
        with left:
            times = st.number_input("How many times", value=0.0, min_value=0.0, max_value=promotions.MOST_TIMES, step=1.0, format="%.1f",
                                    key=_key("times"), help="For example 3: three times the amount has to be bet before you can take it out.", **KEEP)
        with right:
            of = st.segmented_control("Times", list(TURNOVER_OF), format_func=TURNOVER_OF.get, default=promotions.OF_BONUS, key=_key("of"),
                                      **KEEP) or promotions.OF_BONUS
        margin = promo_rows.usual_margin(usual, keeps)
        st.caption(f"Each {CURRENCY} of these further bets costs about {promo_rows.percent(margin)}: one half at your default odds of {usual:.2f}"
                   f"{', after the tax' if keeps < 1 else ''}.")
    return Turnover(times, of, margin)


def draw(around: Around, place: Callable[[Leg | None, Mapping], None], cover: Callable[[Leg | None], None]) -> None:
    """``place`` opens the form with the bet marked as this promotion, ``cover`` with its other side."""
    st.subheader("What is an offer worth?")
    st.caption(f"{promo_rows.WARNING} A calculator: nothing here is saved or changes a proposal.")
    fields, answer = st.columns([5, 4], gap="large")
    with fields:
        kind = st.segmented_control("What the bookmaker gives", list(KINDS), format_func=KINDS.get, default=FREEBET, key=_key("kind"), **KEEP)\
            or FREEBET
        with st.container(border=True):
            st.markdown("**The bet**")
            bet, leg = _bet(around)
            left, right = st.columns(2)
            with left:
                odds = _odds("Normal odds" if kind == BOOST else "Odds", "odds", example="For example 1.90",
                             help_text="The decimal odds your bookmaker shows for this bet, before tax" + (" and without the offer." if kind == BOOST else "."))
            with right:
                boosted = _odds("Higher odds", "boosted", example="For example 2.50") if kind == BOOST else None
            taxed = _tax(around, "taxed", "Bookmaker of the offer", around.books.mine, unnamed=around.taxed,
                         help_text="Also from a freebet. For the offer No tax switch it on: that is what you save.")
        with st.container(border=True):
            st.markdown("**The terms of the offer**")
            left, right = st.columns(2)
            with left:
                amount = _money(STAKE_NAMES[kind], "amount", example="For example 50")
                lowest = _odds("Lowest odds", "lowest", example="None")
            with right:
                highest = None if kind == FREEBET else _money("Highest stake", "highest", example="None")
                refund = _money("At most comes back", "refund", example="The whole stake") if kind == REFUND else None
                refund_as = (st.segmented_control("It comes back as", list(REFUNDS), format_func=REFUNDS.get, default=FREEBET, key=_key("refund_as"),
                                                  **KEEP) or FREEBET) if kind == REFUND else CASH
            back = st.toggle("The freebet itself is paid out too", key=_key("back"), help="Usually it is not: you get only the winnings.",
                             **KEEP) if kind == FREEBET else False
            usual = around.default_odds["q1" if bet.market in market_values.Q1 else "full"]
            keeps = KEEPS[TAX_12 if taxed else NO_TAX]
            turnover = _turnover(keeps, around.default_odds["full"])
        with st.container(border=True):
            st.markdown("**Your second bookmaker**")
            left, right = st.columns(2)
            with left:
                same = _odds("Odds of your side", "same", example="Optional")
            with right:
                other = _odds("Odds of the other side", "other", example="Optional", help_text="Needed to cover the other side.")
            second = next((one for one in (book_name(around.books.further), around.books.hand) if one and one != around.books.mine), "")
            other_taxed = _tax(around, "other_taxed", "Its name", second, unnamed=False)
    with answer:
        if amount is None or odds is None or (kind == BOOST and boosted is None):
            st.info("Type the amount and the odds.", icon=":material/calculate:")
            return
        chance, why = promo_rows.chance_of(around.fetches, bet, around.now, second=(same, other), odds=odds, usual=usual)
        if chance is None:
            st.warning(f"No chance for this bet, so no value: {why}. Type both odds of a second bookmaker; its odds say how likely each side is.",
                       icon=":material/help:")
            return
        offer = Offer(kind, amount, odds, chance.p, taxed, boosted, lowest, highest, back, refund, refund_as, turnover, promo_rows.push_of(bet, around.values))
        try:
            found = promotions.value(offer)
        except PromotionError as error:
            st.error(f"{error}.", icon=":material/block:")
            return
        _answer(offer, found, chance, why if bet.game is not None else "")
        _table(offer)
        _cover(offer, other, other_taxed)
        st.markdown(f"**{promo_rows.WARNING}**")
        comes = {"refund": None if refund is None or refund >= offer.stake else refund, "refund_as": refund_as} if kind == REFUND else {}
        with st.container(horizontal=True):
            st.button("I placed it", key=_key("place"), type="primary", icon=":material/receipt_long:", on_click=place,
                      args=(leg, {"kind": kind, **comes}), help="Opens the form with this bet, marked as a promotion.")
            if other is not None:
                st.button("I covered the other side", key=_key("place_cover"), icon=":material/receipt_long:", on_click=cover, args=(_opposite(leg),),
                          help="Opens the form with the other side. It belongs to the promotion too.")


def _opposite(leg: Leg | None) -> Leg | None:
    if leg is None:
        return None
    first, second = market_values.SIDES[leg.market]
    return Leg(leg.fixture_id, leg.game_date, leg.away, leg.home, leg.market, second if leg.side == first else first, leg.line, leg.tipoff)


def _answer(offer: Offer, found: promotions.Value, chance: promo_rows.Chance, why: str) -> None:
    with st.container(horizontal=True):  # They go below each other when there is no room.
        st.metric("Worth on average", summary.money(round(found.value) / 100), width="content")
        st.metric("Of the amount", promo_rows.percent(found.percent), width="content")
        st.metric("Chance to win", summary.percent(chance.p), width="content")
    st.markdown(promo_rows.verdict(offer, found))
    st.caption(f"The chance is {chance.text}." + (f" Pinnacle was not used: {why}." if why else "") + " It never comes from our model.")
    for text in promo_rows.notes_of(offer, found):
        st.caption(text)


def _table(offer: Offer) -> None:
    rows = promotions.by_odds(offer)
    if len(rows) > 1:
        st.markdown("**With other odds**")
        st.table(pd.DataFrame(promo_rows.odds_rows(rows)), hide_index=True, border="horizontal", alt="The value of the offer at other odds")
        st.caption("The same terms on a bet with the same margin: twice the odds have half the chance."
                   + (" A freebet is worth more at high odds, and is then lost more often." if offer.kind == FREEBET and not offer.stake_back else ""))


def _cover(offer: Offer, other: float | None, taxed: bool) -> None:
    st.markdown("**With the other side covered**")
    if other is None:
        st.caption("Type the odds of the other side at your second bookmaker to see what is sure.")
        return
    try:
        found = promotions.cover(offer, other, taxed)
    except PromotionError as error:
        st.error(f"{error}.", icon=":material/block:")
        return
    if not found.stake:
        st.caption("The amount is too small to cover the other side with whole PLN." if found.win > found.lose else
                   "The offer brings no more when your bet wins than when it loses, so there is nothing to cover.")
        return
    stake, sure = summary.plain(found.stake / 100), summary.plain(abs(round(found.sure)) / 100)
    word = "sure" if found.exact else "left on average, because a part of the offer is no cash at once"
    st.markdown(f"Bet **{stake}** on the other side at {other:.2f}: " + (
        f"whoever wins, **{sure}** is {word}." if found.sure > 0.5 else f"then you lose about **{sure}** whoever wins, so do not cover it."
        if found.sure < -0.5 else "then you win and lose nothing."))
    st.caption(f"If your bet wins: {summary.money(round(found.win) / 100)}. If it loses: {summary.money(round(found.lose) / 100)}. "
               + ("" if not offer.push else "On a whole line both stakes come back and the freebet is gone. " if offer.kind == FREEBET else
                  "On a whole line both stakes come back, so you win and lose nothing. ")
               + "Place both right after each other, and check that both bookmakers settle the game the same way.")
