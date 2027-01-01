"""Closing line value by the bookmaker of my line, a description for Evaluation. No Streamlit here.

The pre-registered readings do not look at this: they take every A and B line, whatever its bookmaker. The closing line is
Pinnacle's, so a bookmaker whose lines differ more from Pinnacle's shows larger values in both directions.
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from .. import market_values, pregame
from ..freshness import FRESH_DATA
from ..market_store import OWN, Entry
from .real_chance import _LABELS, FAMILIES, family
from .summary import _number, _poland

BY_HAND = "Typed, bookmaker not stored"  # Before v5.9.0, or without a row of my own beside the line.
GRADES = ("A", "B")


@dataclass(frozen=True, slots=True)
class ByBook:
    book: str
    market: str
    lines: int
    closed: int
    mean: float | None
    positive: float | None  # The share above 0.


def by_book(rows: Iterable[Mapping], entries: Iterable[Entry]) -> list[ByBook]:
    """The fresh A and B lines of ``clv_lines.csv`` by the bookmaker that was stored with my line before tipoff."""
    held: dict[tuple[str, str], list[Entry]] = defaultdict(list)
    for entry in entries:
        if entry.kind == OWN:
            held[tuple(entry.key.split("|")[:2])].append(entry)
    found: dict[tuple[str, str], list[float | None]] = defaultdict(list)
    for row in rows:
        market, tipoff, line = _LABELS.get(row.get("market") or ""), _poland(row.get("tipoff_pl")), _number(row.get("line"))
        if market is None or tipoff is None or line is None or row.get("data_status") != FRESH_DATA or row.get("tier") not in GRADES:
            continue
        mine = market_values.before(held.get((row["fixture_id"], row["game_date"]), ()), tipoff)
        own = next((one for one in market_values.read_values(mine).own.values() if one.market == market and one.line == line), None)
        found[pregame.book_name(own.book) if own and own.book else BY_HAND, family(market)].append(_number(row.get("clv")))
    result = []
    for (book, group), values in sorted(found.items(), key=lambda item: (item[0][0] == BY_HAND, item[0])):
        closed = [value for value in values if value is not None]
        result.append(ByBook(book, FAMILIES[group], len(values), len(closed), sum(closed) / len(closed) if closed else None,
                             sum(value > 0 for value in closed) / len(closed) if closed else None))
    return result
