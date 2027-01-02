"""Two accounts: where the same bet has the better line or odds, and pairs that win whatever happens. No Streamlit here.

It works only while a further bookmaker is switched on in Settings, only between bookmakers where I can bet, so never with
Pinnacle, and only with prices of the same ten minutes. It never changes which line is mine, no forecast and no chance.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from .. import arbitrage, market_store, market_values, pregame
from ..line_value import LineValue
from ..market_store import Entry
from ..market_values import HANDICAP, MARKETS, WINNER
from ..pregame import Chosen, Offer
from .pinnacle import Compared, is_pinnacle

SMALL = 1e-9


@dataclass(frozen=True, slots=True)
class Better:
    """The same bet at my other account, when it is worth more there."""

    book: str
    line: float
    odds: float
    taxed: bool
    at: datetime
    more: float  # What it is worth more, as a share of the stake.


def books(chosen: Chosen) -> tuple[str, ...]:
    """The bookmakers of a fetch at which I can bet. None while no further one is switched on."""
    return tuple(filter(None, (chosen.book, chosen.further))) if chosen.further else ()


def better(one: Compared, side: str, odds: float, offers: Iterable[Offer], chosen: Chosen, value: LineValue, *,
           unknown_taxed: bool = False) -> Better | None:
    """The best price of this bet at the other accounts, or None when mine is the best one.

    ``odds`` are mine for this side. A line that is better by a point adds d to the chance that my own odds give; the tax is
    taken off at every bookmaker of which Settings does not say that it takes none. ``unknown_taxed`` is the tax of a line of
    mine whose bookmaker is not known.
    """
    line = one.line
    chance, found = one.p_mine if side == "OVER" else 1 - one.p_mine, []
    keeps = lambda name: arbitrage.KEEP if chosen.takes_tax(name) else 1.0  # noqa: E731
    mine = chance * odds * (keeps(one.book) if one.book else arbitrage.KEEP if unknown_taxed else 1.0)
    game = {"fixture_id": line.fixture_id, "game_date": line.game_date, "away_team_id": line.away, "home_team_id": line.home}
    day = pregame.of_day(offers, game)
    for slug in books(chosen):
        offer = pregame.newest(day, slug, line.tipoff)
        if offer is None or offer.name.casefold() == one.book.casefold() or arbitrage.apart(offer.at, one.at):
            continue
        for quote in offer.quotes(market_store.game_key(game), line.market):
            points = line.line - quote.line if side == "OVER" else quote.line - line.line
            price = quote.first if side == "OVER" else quote.second
            if abs(points) > value.reach + SMALL:
                continue
            worth = (chance + value.d * points) * price * keeps(offer.name)
            if worth > mine + SMALL:
                found.append(Better(offer.name, quote.line, price, chosen.takes_tax(offer.name), offer.at, worth - mine))
    return max(found, key=lambda price: (round(price.more, 9), price.book), default=None)


def rows(games: Iterable[Mapping], entries: Iterable[Entry], offers: Sequence[Offer], chosen: Chosen, now: datetime) -> list[arbitrage.Quote]:
    """Every price of games that have not begun at the bookmakers where I can bet: those of the last fetch of each, and what I
    typed for the bookmaker of my typed lines."""
    slugs, found = books(chosen), []
    if not slugs:
        return found
    own = market_values.read_values(entries).own
    names = {pregame.book_name(slug).casefold(): pregame.book_name(slug) for slug in slugs}

    def add(book: str, game: str, market: str, line: float | None, odds: Iterable[float | None], at: datetime) -> None:
        found.extend(arbitrage.Quote(book, game, market, line, side, price, chosen.takes_tax(book), at)
                     for side, price in enumerate(odds) if price)

    for game in games:
        tipoff = game["tipoff"]
        if tipoff is None or tipoff <= now:
            continue
        name, day = market_store.game_key(game), pregame.of_day(offers, game)
        for slug in slugs:
            if (offer := pregame.newest(day, slug, now)) is None:
                continue
            for market in MARKETS:
                for quote in offer.quotes(name, market):
                    add(offer.name, name, market, quote.line, (quote.first, quote.second), offer.at)
        for market in MARKETS:
            mine = own.get(market_values.key(game, market))
            if mine is None or mine.source != market_values.MANUAL or not mine.book or is_pinnacle(mine.book) or (
                    market != WINNER and mine.line is None):
                continue
            add(names.get(mine.book.casefold(), mine.book), name, market, mine.line, (mine.first, mine.second), mine.line_at)
    return found


def pairs(prices: Iterable[arbitrage.Quote]) -> list[arbitrage.Pair]:
    """Pairs that win whatever happens, best first, without those whose prices are more than ten minutes apart."""
    return [pair for pair in arbitrage.find(prices) if pair.together]


def side_name(market: str, side: int, home: str, away: str, line: float | None) -> str:
    """For example "Under 221.5" or "DEN -4.5"."""
    if market == WINNER:
        return (home, away)[side]
    if market == HANDICAP:
        points = line if side == 0 else -line
        return f"{(home, away)[side]} {points:+g}".replace("-", "−")
    return f"{('Over', 'Under')[side]} {line:g}"


__all__ = ["Better", "better", "books", "pairs", "rows", "side_name"]
