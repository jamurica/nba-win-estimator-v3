"""The arbitrage calculator and the search over rows, on synthetic odds."""

from datetime import UTC, datetime, timedelta

import pytest

from nba_win_estimator import arbitrage
from nba_win_estimator.arbitrage import ArbitrageError, Price, Quote, find, work_out

NOW = datetime(2026, 12, 20, 18, tzinfo=UTC)


def test_the_stakes_split_the_amount_so_that_both_sides_pay_the_same():
    found = work_out(Price(2.10), Price(2.05), amount=100_00, step=1)
    assert found.kind == arbitrage.ARBITRAGE and found.total == pytest.approx(1 / 2.10 + 1 / 2.05)
    assert found.stakes == (49_40, 50_60) and found.staked == 100_00
    assert abs(found.payouts[0] - found.payouts[1]) <= 2 and found.profit == min(found.profits) == 3_73
    assert found.percent == pytest.approx(0.0373)


def test_rounding_shows_the_smaller_profit_and_can_take_all_of_it():
    exact = work_out(Price(2.02), Price(2.00), amount=30_00, step=1)
    rounded = work_out(Price(2.02), Price(2.00), amount=30_00, step=10_00)
    assert exact.profit > 0 and exact.kind == rounded.kind == arbitrage.ARBITRAGE
    assert rounded.stakes == (10_00, 20_00) and rounded.profit == 20_20 - 30_00


def test_tax_is_taken_from_the_stake():
    plain, taxed = work_out(Price(2.10), Price(2.10), amount=100_00), work_out(Price(2.10, True), Price(2.10, True), amount=100_00)
    assert plain.kind == arbitrage.ARBITRAGE and taxed.kind == arbitrage.NOTHING
    assert taxed.payouts == (92_40, 92_40) and taxed.profit == -7_60
    one = work_out(Price(2.40, True), Price(2.00), amount=100_00, step=1)
    assert one.kind == arbitrage.ARBITRAGE and one.stakes[0] < one.stakes[1]


def test_a_fixed_stake_on_one_side():
    found = work_out(Price(2.10), Price(2.05), fixed=(0, 50_00))
    assert found.stakes == (50_00, 51_00)
    assert work_out(Price(2.10), Price(2.05), fixed=(1, 50_00)).stakes == (49_00, 50_00)


@pytest.mark.parametrize("taxed", [False, True])
def test_the_lowest_odds_still_give_a_profit_and_one_step_less_does_not(taxed):
    other = Price(1.91)
    lowest = arbitrage.lowest_odds(other, taxed)
    assert 1 / Price(lowest, taxed).pays + 1 / other.pays < 1
    assert 1 / Price(lowest - 0.01, taxed).pays + 1 / other.pays >= 1 - 1e-12
    assert arbitrage.lowest_odds(Price(2.0), False) == 2.01
    assert arbitrage.lowest_odds(Price(1.10, True), False) is None


def test_different_lines_are_a_middle_or_no_pair():
    middle = work_out(Price(1.90, line=220.5), Price(1.90, line=224.5), amount=100_00)
    assert middle.kind == arbitrage.MIDDLE and middle.profit == -5_00 and middle.inside == 90_00 and not middle.push
    better = work_out(Price(2.10, line=220), Price(2.10, line=221), amount=100_00)
    assert better.kind == arbitrage.MIDDLE and better.profit > 0 and better.push
    with pytest.raises(ArbitrageError, match="both bets can lose"):
        work_out(Price(2.10, line=224.5), Price(2.10, line=220.5), amount=100_00)
    with pytest.raises(ArbitrageError, match="line of both"):
        work_out(Price(2.10, line=224.5), Price(2.10), amount=100_00)


def test_a_whole_line_can_be_a_push():
    assert work_out(Price(2.10, line=220), Price(2.10, line=220), amount=100_00).push
    assert not work_out(Price(2.10, line=220.5), Price(2.10, line=220.5), amount=100_00).push
    assert not work_out(Price(2.10), Price(2.10), amount=100_00).push


@pytest.mark.parametrize(("first", "options"), [
    (Price(1.0), {"amount": 100_00}), (Price(2.1), {"amount": 0}), (Price(2.1), {"amount": None}), (Price(2.1), {"fixed": (0, 0)}),
    (Price(2.1), {"amount": 40}), (Price(2.1), {"amount": 100_00, "step": 0})])
def test_wrong_values_are_refused(first, options):
    with pytest.raises(ArbitrageError):
        work_out(first, Price(2.1), **options)


def test_odds_typed_more_than_ten_minutes_apart():
    assert not arbitrage.apart(NOW, NOW + timedelta(minutes=10)) and arbitrage.apart(NOW, NOW - timedelta(minutes=11))
    assert not arbitrage.apart(None, NOW)


def quote(book, side, odds, *, game="g1", market="winner", line=None, taxed=False, minutes=0):
    return Quote(book, game, market, line, side, odds, taxed, NOW + timedelta(minutes=minutes))


def test_the_search_finds_every_pair_best_first():
    rows = [quote("A", 0, 2.10), quote("B", 1, 2.05), quote("C", 1, 2.00), quote("A", 1, 1.80), quote("B", 0, 1.90),
            quote("A", 0, 2.20, game="g2", market="full", line=220.5), quote("B", 1, 2.10, game="g2", market="full", line=220.5),
            quote("B", 1, 9.00, game="g2", market="full", line=221.5)]
    found = find(rows)
    assert [(p.first.game, p.first.bookmaker, p.second.bookmaker) for p in found] == [("g2", "A", "B"), ("g1", "A", "B"), ("g1", "A", "C")]
    assert found[0].margin == pytest.approx(1 / (1 / 2.2 + 1 / 2.1) - 1) and found[0].together


def test_the_search_takes_the_newest_row_the_tax_and_two_bookmakers():
    assert not find([quote("A", 0, 3.0), quote("A", 0, 1.9, minutes=5), quote("B", 1, 2.0)])
    assert not find([quote("A", 0, 2.1, taxed=True), quote("B", 1, 2.1)])
    assert not find([quote("A", 0, 3.0), quote("A", 1, 3.0)]) and not find([]) and not find([quote("A", 0, float("nan")), quote("B", 1, 5.0)])
    late, = find([quote("A", 0, 2.2), quote("B", 1, 2.2, minutes=30)])
    assert not late.together
