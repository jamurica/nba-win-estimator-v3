"""Promised against real: the win rate the stored prices of A and B lines promised, and the one that came.

One row per market. It covers the lines the market evaluations count: the latest valid revision before tipoff, priced
from a fresh forecast, with the side and grade as recorded. A push has no winner and is counted apart. The promised rate
is the mean chance of the side without a push, P(side) / (P(over) + P(under)). Below 100 lines the row says that there is
no conclusion. The table describes: no price, grade or model follows from it.
"""

from collections.abc import Iterable, Sequence
from datetime import datetime
from pathlib import Path

from .closing_lines import MARKET_LABELS
from .forecast_ledger import LedgerSnapshot, utc_text, write_csv

PROMISED_FILE = "promised_results.csv"
PROMISED_COLUMNS = ("market", "lines", "pushes", "promised_rate", "real_rate", "real_low95", "real_high95", "difference",
                    "note", "as_of_utc")
MIN_LINES = 100
GRADES = ("A", "B")


def _chance(priced: dict) -> float | None:
    """The chance of the side, given that the line does not push."""
    if priced.get("p_over") is None or priced.get("p_under") is None:
        return None
    side = priced["p_over"] if priced["side"] == "OVER" else priced["p_under"]
    return side / (priced["p_over"] + priced["p_under"])


def _lines(totals: Iterable, q1: Iterable) -> list[tuple[str, dict, str]]:
    """Market, stored price and result of every graded A or B line."""
    found = [("total", item.signal, item.result) for item in totals if item.used]
    for item in q1:
        if item.used:
            found += [(f"q1_{name}", item.signal["markets"][name], graded["result"])
                      for name, graded in item.markets.items() if graded["kind"] == "graded"]
    return [row for row in found if row[1].get("tier") in GRADES]


def promised_rows(totals: Sequence, q1: Sequence, *, as_of: datetime) -> list[dict]:
    """The rows of the settled totals (``v41_market.settle``) and Q1 revisions (``q1_market.settle_q1``)."""
    from .v41_market import wilson_interval

    every = _lines(totals, q1)
    rows = []
    for market, label in MARKET_LABELS.items():
        mine = [(_chance(priced), result) for name, priced, result in every if name == market]
        decided = [(chance, result == "WIN") for chance, result in mine if result != "PUSH" and chance is not None]
        count, wins = len(decided), sum(won for _, won in decided)
        promised, real = (sum(chance for chance, _ in decided) / count, wins / count) if count else (None, None)
        low, high = wilson_interval(wins, count)
        rows.append({
            "market": label, "lines": count, "pushes": sum(result == "PUSH" for _, result in mine), "promised_rate": promised,
            "real_rate": real, "real_low95": low, "real_high95": high,
            "difference": real - promised if count else None,
            "note": f"No conclusion: {count} of {MIN_LINES} lines" if count < MIN_LINES else "", "as_of_utc": utc_text(as_of)})
    return rows


def write_promised(output: Path, snapshot: LedgerSnapshot, *, now: datetime) -> None:
    from .q1_market import settle_q1
    from .v41_market import settle

    write_csv(output / PROMISED_FILE, PROMISED_COLUMNS, promised_rows(settle(snapshot), settle_q1(snapshot), as_of=now))
