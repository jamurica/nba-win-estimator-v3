"""The A and B picks of tonight by one rule, the same for Summary and My bets, and why the two pages may differ.

It holds no Streamlit and decides nothing by itself: the choice is that of ``summary.tonight``.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime

from . import summary
from .proposal import NOT_NOW, Evening, Pick, players_of
from .summary import ALL_TEAMS, DEFAULT_STAKES, MARKET, STRATEGIES, Book, Line, View

GRADES = ("A", "B")
type Numbers = Mapping[tuple[str, str, str, int], float]


@dataclass(frozen=True, slots=True)
class Row:
    """One pick as the page shows it. ``pick`` holds the decision about it, when the line is still the present one."""

    line: Line
    number: float | None  # Our own number behind the stored price.
    pick: Pick | None
    players: str = ""  # The players the grade depends on.

    @property
    def closed(self) -> str:
        """Why it can no longer be bet; empty while it can."""
        if self.line.settled:
            return NOT_NOW["started"]
        if self.line.void:
            return NOT_NOW["off"]
        decision = self.pick.decision if self.pick else ""
        return decision if decision in (NOT_NOW["started"], NOT_NOW["off"]) else ""


def numbers(total_rows: Iterable[Mapping], q1_rows: Iterable[Mapping]) -> Numbers:
    """The forecast behind every stored line, by game, date, market and revision."""
    found = {}
    for source, rows in (("market_journal", total_rows), ("q1_journal", q1_rows)):
        markets = [market for market in MARKET.values() if market.source == source]
        for row in rows:
            for market in markets:
                value = summary._number(row.get("ensemble_total" if source == "market_journal" else f"{market.prefix}forecast"))
                if value is not None and row.get("fixture_id"):
                    found[row["fixture_id"], row["game_date"], market.key, summary._revision(row)] = value
    return found


def rows(book: Book, mode: str, now: datetime, shown: Evening, known: Numbers) -> list[Row]:
    """The picks of the chosen rule in tipoff order."""
    decided = {(pick.line.key, pick.line.revision): pick for pick in shown.picks}
    return [Row(row.line, known.get((*row.line.key, row.line.revision)), decided.get((row.line.key, row.line.revision)),
                players_of(row.line, book))
            for row in summary.tonight(book, View(mode, dict(DEFAULT_STAKES)), now).bets if row.line.grade in GRADES]


def differences(mode: str, view: View) -> list[str]:
    """Why Summary with ``view`` and My bets with ``mode`` may name other picks. Empty: they name the same ones."""
    found = []
    if view.strategy != mode:
        found.append(f"Summary is set to {STRATEGIES[view.strategy]} and My bets to {STRATEGIES[mode]}")
    if view.team != ALL_TEAMS:
        found.append(f"Summary shows only {view.team}")
    if view.product != "all":
        found.append(f"Summary shows only {summary.PRODUCTS[view.product]}")
    if none := [grade for grade in GRADES if not view.stakes.get(grade)]:
        found.append(f"Summary has no stake on grade {' or '.join(none)}")
    if view.stakes.get("PASS"):
        found.append("Summary has a stake on PASS")
    return found


def difference_text(mode: str, view: View) -> str:
    """One sentence for both pages."""
    if found := differences(mode, view):
        return f"Summary and My bets can name different picks now: {'; '.join(found)}."
    return "Summary and My bets name the same picks: both use the same rule and choice."
