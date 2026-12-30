"""Promised against real: the win rate that the prices of A and B lines promised, and the real one."""

import csv
from datetime import UTC, date, datetime

import pytest

from nba_win_estimator import promised, v41_market
from nba_win_estimator.forecast_ledger import LedgerSnapshot
from nba_win_estimator.q1_market import Q1Revision
from nba_win_estimator.v41_market import Settled, wilson_interval

AS_OF = datetime(2027, 1, 5, tzinfo=UTC)


def total(result, *, side="OVER", over=0.6, under=0.4, tier="A", stale=False, kind="graded"):
    return Settled({}, {"side": side, "tier": tier, "p_over": over, "p_under": under}, kind, result=result, stale=stale)


def quarter(results, *, over=0.6, under=0.4, tier="B", stale=False, kind="graded"):
    markets = {name: {"side": "OVER", "tier": tier, "p_over": over, "p_under": under} for name in results}
    return Q1Revision({}, {"markets": markets}, "evaluated" if kind == "graded" else kind,
                      {name: {"kind": kind, "result": result} for name, result in results.items()}, stale=stale)


def rows(totals=(), q1=()):
    return {row["market"]: row for row in promised.promised_rows(totals, q1, as_of=AS_OF)}


def test_the_promise_is_the_chance_of_the_side_without_a_push():
    row = rows([total("WIN", over=0.55, under=0.35), total("LOSS", side="UNDER", over=0.3, under=0.6),
                total("LOSS", tier="B")])["Total"]
    assert row["promised_rate"] == pytest.approx((0.55 / 0.9 + 0.6 / 0.9 + 0.6) / 3)
    assert row["real_rate"] == pytest.approx(1 / 3) and row["lines"] == 3
    assert row["difference"] == pytest.approx(row["real_rate"] - row["promised_rate"])
    assert (row["real_low95"], row["real_high95"]) == wilson_interval(1, 3)


def test_only_fresh_graded_a_and_b_lines_count_and_pushes_stand_apart():
    row = rows([total("WIN"), total("PUSH", over=0.9, under=0.1), total("WIN", tier="PASS"), total("WIN", stale=True),
                total(None, kind="pending"), total("WIN", kind="late"), total("LOSS", over=None)])["Total"]
    assert (row["lines"], row["pushes"], row["real_rate"], row["promised_rate"]) == (1, 1, 1.0, pytest.approx(0.6))


def test_every_market_has_a_row_of_its_own():
    found = rows([total("WIN")], [quarter({"total": "LOSS", "home": "WIN"}), quarter({"home": "LOSS"}),
                                  quarter({"away": "WIN"}, stale=True), quarter({"away": "WIN"}, kind="pending")])
    assert {market: (row["lines"], row["real_rate"]) for market, row in found.items()} == {
        "Total": (1, 1.0), "Q1 total": (1, 0.0), "Q1 home": (2, 0.5), "Q1 away": (0, None)}
    assert found["Q1 away"]["promised_rate"] is None and found["Q1 away"]["note"] == "No conclusion: 0 of 100 lines"


def test_there_is_no_conclusion_below_100_lines():
    assert rows([total("WIN")] * 99)["Total"]["note"] == "No conclusion: 99 of 100 lines"
    assert rows([total("WIN")] * 99 + [total("PUSH")])["Total"]["note"] == "No conclusion: 99 of 100 lines"
    assert rows([total("WIN")] * 100)["Total"]["note"] == ""


def test_the_table_counts_the_same_lines_as_the_market_evaluation(tmp_path):
    from test_v41_market import _synthetic

    snapshot: LedgerSnapshot = _synthetic([("A", "OVER", 210.5, 215, False)] * 7 + [("B", "UNDER", 210.5, 215, False)] * 3 + [
        ("B", "UNDER", 210.0, 210, False), ("PASS", "UNDER", 210.5, 200, False), ("A", "OVER", 210.5, None, False),
        ("A", "OVER", 210.5, 230, True)])
    promised.write_promised(tmp_path, snapshot, now=AS_OF)
    with (tmp_path / promised.PROMISED_FILE).open(encoding="utf-8-sig", newline="") as stream:
        written = list(csv.DictReader(stream))
    assert tuple(written[0]) == promised.PROMISED_COLUMNS
    assert [row["market"] for row in written] == ["Total", "Q1 total", "Q1 home", "Q1 away"]
    evaluated = next(row for row in v41_market.evaluation_rows(v41_market.settle(snapshot), as_of=AS_OF)
                     if (row["window"], row["segment"]) == ("all", "A+B"))
    first = written[0]
    assert (int(first["lines"]), int(first["pushes"])) == (evaluated["wins"] + evaluated["losses"], evaluated["pushes"]) == (10, 1)
    assert float(first["real_rate"]) == evaluated["hit_rate"] == 0.7 and float(first["promised_rate"]) == pytest.approx(0.6)
    assert date.fromisoformat(first["as_of_utc"][:10]) == AS_OF.date()
