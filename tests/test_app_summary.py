"""The Summary calculations: which lines count, what each strategy bets, what it earned and what the verdict says."""

import ast
import math
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from nba_win_estimator import v41_market
from nba_win_estimator.app import data, summary
from nba_win_estimator.app.demo import AS_OF, write_demo
from nba_win_estimator.app.summary import (
    BEST_DAY,
    BEST_GAME,
    EVERY,
    LOST,
    REFUNDED,
    WON,
    Book,
    Fixture,
    Line,
    View,
    choose,
    rank,
    track,
)

DAY = "2026-12-01"
TODAY = date(2026, 12, 20)
EQUAL = {"A": 1, "B": 1, "PASS": 1}
MAIN = {"A": 100, "B": 100, "PASS": 0}


def _tip(day: str, hour: float = 24.5) -> datetime:
    return datetime.fromisoformat(day).replace(tzinfo=UTC) + timedelta(hours=hour)


def _line(fixture="G1", market="full", grade="A", ev=0.05, result=None, *, day=DAY, odds=1.85, away="BOS", home="NYK",
          side="OVER", value=220.5, hour=24.5, stored=15.0, flags="confirmed") -> Line:
    moment = _tip(day, stored)
    return Line(fixture, day, away, home, market, value, side, odds, grade, ev, _tip(day, hour), moment, moment, result,
                None if result is None else 221.0, flags)


def _bets(lines, strategy, stakes=MAIN, first=None):
    first = first if first is not None else Book(tuple(lines)).first_tipoffs
    return [(line.fixture_id, line.market) for line in choose(lines, stakes, strategy, first)]


# --- Strategies -----------------------------------------------------------------------------------------------


def test_every_pick_bets_each_line_with_a_stake():
    lines = [_line(), _line(market="q1_total", grade="B"), _line(market="q1_home", grade="PASS")]
    assert _bets(lines, EVERY) == [("G1", "full"), ("G1", "q1_total")]
    assert len(_bets(lines, EVERY, EQUAL)) == 3
    assert _bets(lines, EVERY, {"A": 0, "B": 0, "PASS": 0}) == []


def test_best_per_game_takes_the_grade_then_the_robust_ev_then_the_market_order():
    lines = [_line(market="full", grade="B", ev=0.9), _line(market="q1_total", ev=0.05), _line(market="q1_away", ev=0.07),
             _line("G2", "q1_away", ev=0.06), _line("G2", "q1_home", ev=0.06), _line("G2", "q1_total", grade="B", ev=0.2)]
    assert _bets(lines, BEST_GAME) == [("G1", "q1_away"), ("G2", "q1_home")]
    # A grade without a stake does not take part, however good it is.
    assert _bets(lines, BEST_GAME, {"A": 0, "B": 50, "PASS": 0}) == [("G1", "full"), ("G2", "q1_total")]
    # An older line without a robust EV comes after one that has it, and two of them follow the market order.
    old = [_line(market="full", ev=None), _line(market="q1_total", ev=None), _line(market="q1_away", ev=0.05)]
    assert _bets(old, BEST_GAME) == [("G1", "q1_away")]
    assert _bets(old[:2][::-1], BEST_GAME) == [("G1", "full")]


def test_best_per_day_bets_once_per_date_among_lines_stored_before_the_first_tipoff():
    lines = [_line("G1", ev=0.05, hour=24.5), _line("G2", ev=0.09, hour=27, stored=25), _line("G3", ev=0.07, hour=28),
             _line("G4", day="2026-12-02", grade="B")]
    # G2 is the best line, but it was stored after the first game of the night had started.
    assert _bets(lines, BEST_DAY) == [("G3", "full"), ("G4", "full")]
    assert _bets(lines, BEST_GAME) == [("G1", "full"), ("G2", "full"), ("G3", "full"), ("G4", "full")]
    # Exactly at the first tipoff is too late.
    edge = [_line("G1", stored=24.5, hour=26)]
    assert _bets(edge, BEST_DAY, first={DAY: _tip(DAY, 24.5)}) == []


def test_the_first_tipoff_counts_games_without_a_line():
    line = _line("G2", hour=27, stored=25)
    games = {"G1": Fixture("G1", DAY, "LAL", "DEN", _tip(DAY, 24.5), "final"),
             "G2": Fixture("G2", DAY, "BOS", "NYK", _tip(DAY, 27), "scheduled")}
    book = Book((line,), fixtures=games)
    assert book.first_tipoffs[DAY] == _tip(DAY, 24.5)
    assert choose(book.lines, MAIN, BEST_DAY, book.first_tipoffs) == []


def test_the_same_evidence_always_gives_the_same_choice_between_games():
    lines = [_line("G2"), _line("G1"), _line("G3", hour=24)]
    assert _bets(lines, BEST_DAY) == _bets(lines[::-1], BEST_DAY) == [("G3", "full")]
    assert _bets(lines[:2], BEST_DAY) == [("G1", "full")]


@pytest.mark.parametrize("strategy", [EVERY, BEST_GAME, BEST_DAY])
def test_a_result_never_changes_a_choice(strategy):
    lines = [_line("G1", "full", "A", 0.06), _line("G1", "q1_total", "A", 0.05), _line("G1", "q1_home", "B", 0.03),
             _line("G2", "full", "B", 0.02), _line("G2", "q1_away", "B", 0.04), _line("G3", "full", "PASS", -0.02)]
    expected = _bets(lines, strategy, {"A": 100, "B": 50, "PASS": 10})
    for shift in range(4):
        # Every mix of won, lost, refunded and still waiting, on every line.
        marked = [replace(line, result=(None, WON, LOST, REFUNDED)[(index + shift) % 4], points=200.0 + index)
                  for index, line in enumerate(lines)]
        assert _bets(marked, strategy, {"A": 100, "B": 50, "PASS": 10}) == expected
    # The best line of G1 still waits for its result, so the game has no settled bet; the finished one is not taken.
    marked = [replace(lines[0], result=None), replace(lines[1], result=WON)]
    result = track(choose(marked, MAIN, BEST_GAME, {}), MAIN)
    assert (result.settled, result.waiting) == (0, 1)


def test_a_negative_robust_ev_still_comes_before_an_unknown_one():
    lines = [_line(market="full", ev=None), _line(market="q1_total", ev=-0.01)]
    assert _bets(lines, BEST_GAME) == [("G1", "q1_total")]


def test_rank_ignores_the_result():
    assert rank(_line(result=WON)) == rank(_line(result=LOST)) == rank(_line())


# --- Filters --------------------------------------------------------------------------------------------------


def test_a_team_has_the_totals_of_its_games_and_its_own_q1_line_at_home_or_away():
    at_home = [_line("G1", market, home="NYK", away="BOS") for market in ("full", "q1_total", "q1_home", "q1_away")]
    away = [_line("G2", market, home="LAL", away="NYK", day="2026-12-02")
            for market in ("full", "q1_total", "q1_home", "q1_away")]
    other = [_line("G3", home="LAL", away="BOS", day="2026-12-03")]
    chosen = summary.select([*at_home, *away, *other], View(team="NYK"), TODAY)
    assert [(line.fixture_id, line.market) for line in chosen] == [
        ("G1", "full"), ("G1", "q1_total"), ("G1", "q1_home"), ("G2", "full"), ("G2", "q1_total"), ("G2", "q1_away")]
    assert at_home[2].team == "NYK" and away[3].team == "NYK" and away[2].team == "LAL"
    assert at_home[2].pick == "NYK Over 220.5" and at_home[0].pick == "Over 220.5"


def test_market_filter_and_the_number_of_bets_a_game_can_give():
    lines = [_line(market=market) for market in ("full", "q1_total", "q1_home", "q1_away")]
    assert [line.market for line in summary.select(lines, View(product="full"), TODAY)] == ["full"]
    assert len(summary.select(lines, View(product="q1"), TODAY)) == 3
    assert "up to 4 bets: full-game total, Q1 total, Q1 home, Q1 away" in summary.strategy_text(View(EVERY))
    assert "one bet: full-game total" in summary.strategy_text(View(EVERY, product="full"))
    assert "up to 3 bets: full-game total, Q1 total, Q1 NYK" in summary.strategy_text(View(EVERY, team="NYK"))
    assert "up to 2 bets: Q1 total, Q1 NYK" in summary.strategy_text(View(EVERY, team="NYK", product="q1"))


def test_periods_count_nba_dates_up_to_today_and_the_season_is_that_of_the_newest_line():
    lines = [_line(day=day) for day in ("2026-04-01", "2026-11-20", "2026-11-21", "2026-12-13", "2026-12-14", "2026-12-20")]
    picked = lambda period: [line.game_date for line in summary.in_period(lines, period, TODAY)]  # noqa: E731
    assert picked("season") == ["2026-11-20", "2026-11-21", "2026-12-13", "2026-12-14", "2026-12-20"]
    assert picked("d30") == ["2026-11-21", "2026-12-13", "2026-12-14", "2026-12-20"]
    assert picked("d7") == ["2026-12-14", "2026-12-20"]
    later = [*lines, _line(day="2026-12-21")]
    for period in ("d30", "d7"):  # A line for tomorrow belongs to no period that ends today.
        assert summary.in_period(later, period, TODAY) == summary.in_period(lines, period, TODAY)
    # In the summer the finished season stays; without lines it is the season of today.
    assert summary.season(lines, date(2027, 8, 20)) == 2027 and summary.season([], date(2027, 8, 20)) == 2028


# --- Money ----------------------------------------------------------------------------------------------------


def test_profit_uses_the_stored_odds_and_a_push_returns_the_stake():
    lines = [_line("G1", result=WON, odds=2.0), _line("G2", result=LOST), _line("G3", result=REFUNDED, odds=3.0),
             _line("G4", grade="B", result=WON, odds=1.5), _line("G5")]
    result = track(lines, {"A": 100, "B": 40, "PASS": 0})
    assert (result.won, result.lost, result.refunded, result.waiting, result.settled) == (2, 1, 1, 1, 4)
    assert result.profit == pytest.approx(100 - 100 + 20) and result.staked == 240
    assert result.per_100 == pytest.approx(100 * 20 / 240) and result.win_rate == pytest.approx(2 / 3)
    assert not result.equal_stakes and "Your stakes differ" in summary.result_sentence(result)
    # Break-even with equal stakes: wins x mean odds = bets.
    even = track(lines, EQUAL)
    assert even.equal_stakes and even.break_even == pytest.approx(3 / (2.0 + 1.85 + 1.5))
    assert even.coin == pytest.approx((2.0 + 1.85 + 1.5) / 2 - 3)


def test_the_biggest_drop_counts_from_the_best_point_day_by_day_and_from_the_start():
    results = (LOST, WON, WON, LOST, LOST, LOST, WON)
    lines = [_line(f"G{index}", result=result, day=f"2026-12-{index + 1:02d}", odds=2.0)
             for index, result in enumerate(results)]
    result = track(lines, EQUAL)
    assert [day.profit for day in result.days] == [-1, 0, 1, 0, -1, -2, -1] and result.drop == 3
    # The start counts as the best point until something was won.
    losing = [_line(f"G{index}", result=LOST, day=f"2026-12-{index + 1:02d}") for index in range(3)]
    assert track(losing, EQUAL).drop == 3
    # Two bets of one date are netted before the drop is taken.
    assert track([_line("G1", result=LOST, odds=2.0), _line("G2", result=WON, odds=2.0)], EQUAL).drop == 0


def test_the_break_even_mark_of_the_grade_table_leaves_refunds_and_waiting_lines_out():
    lines = [_line("G1", result=WON, odds=2.0), _line("G2", result=LOST, odds=2.0), _line("G3", result=REFUNDED, odds=9.0),
             _line("G4", odds=9.0), _line("G5", grade="B", result=REFUNDED)]
    cells = {cell.grade: cell for cell in next(iter(summary.grade_table(lines, View()).values()))}
    assert (cells["A"].won, cells["A"].lost, cells["A"].break_even) == (1, 1, 0.5)
    assert cells["B"].rate is None and cells["B"].break_even is None


def test_the_coin_flip_range_adds_the_bets_of_one_game_before_squaring():
    apart = track([_line("G1", result=WON), _line("G2", result=LOST)], MAIN)
    together = track([_line("G1", result=WON), _line("G1", "q1_total", result=LOST)], MAIN)
    assert apart.coin == together.coin == pytest.approx(2 * 100 * (1.85 / 2 - 1))
    assert apart.variance == pytest.approx(2 * 92.5 ** 2) and together.variance == pytest.approx(185 ** 2)
    assert together.high - together.coin == pytest.approx(2.576 * 185)
    assert apart.days[-1].low == apart.low and apart.days[-1].high == apart.high
    refund = track([_line("G1", result=REFUNDED)], MAIN)
    assert refund.variance == 0 and refund.per_100 is None and refund.win_rate is None
    assert summary.result_sentence(refund) == "Every stake came back."


def test_sentences_and_amounts():
    won = track([_line(result=WON)], MAIN)
    assert summary.result_sentence(won) == "1 of 1 bet won. That was enough to make money at these odds."
    lines = [_line(f"G{index}", result=WON if index < 5 else LOST) for index in range(10)]
    assert "5 of 10 bets won. That was too few to make money: at these odds about 6 wins" in summary.result_sentence(
        track(lines, MAIN))
    # With different odds the number of wins alone can mislead: then the sentence does not name one.
    mixed = track([_line(f"G{i}", result=WON, odds=1.8) for i in range(53)]
                  + [_line(f"L{i}", result=LOST, odds=1.95) for i in range(43)], MAIN)
    assert mixed.profit < 0 and "The odds differ" in summary.result_sentence(mixed)
    mixed = track([_line(f"G{i}", result=WON if i < 5 else LOST, odds=1.8 + i % 2 / 10) for i in range(20)], MAIN)
    assert "at these odds about 11 wins were needed" in summary.result_sentence(mixed)
    assert "about 1 win was needed" in summary.result_sentence(track([_line(result=LOST)], MAIN))
    assert summary.money(1234.5) == "+1\u00a0234.50\u00a0PLN" and summary.money(-85.00000001) == "\u221285\u00a0PLN"
    assert summary.money(0.001) == "0\u00a0PLN" and summary.plain(300) == "300\u00a0PLN"
    assert "one bet" not in summary.strategy_text(View(BEST_GAME)).lower().replace("one bet per game", "")


def test_empty_data():
    book = summary.read_book(lambda key: [])
    now = datetime(2026, 12, 20, 18, tzinfo=UTC)
    assert book == Book(opening=()) and book.teams == [] and book.first_tipoffs == {}
    assert summary.select(book.lines, View(), TODAY) == [] and choose([], MAIN, BEST_DAY, {}) == []
    result = track([], MAIN)
    assert (result.settled, result.profit, result.per_100, result.break_even, result.days) == (0, 0, None, None, ())
    assert summary.result_sentence(result).startswith("No settled bet")
    assert summary.main_verdict(book, TODAY).state == summary.TOO_EARLY
    night = summary.tonight(book, View(), now)
    assert (night.games, night.rows, night.stake, night.all_win, night.shared_games) == (0, (), 0, 0, [])
    assert all(cell.rate is None for cells in summary.grade_table([], View()).values() for cell in cells)


# --- The verdict ----------------------------------------------------------------------------------------------


def _run(results) -> list[Line]:
    start = date(2026, 11, 1)
    return [_line(f"G{index:04d}", result=result, day=(start + timedelta(days=index // 10)).isoformat())
            for index, result in enumerate(results)]


def test_the_verdict_is_read_only_at_every_hundredth_settled_bet():
    assert summary.read_verdict(_run([WON] * 99), MAIN).state == summary.TOO_EARLY
    first = summary.read_verdict(_run([WON] * 100), MAIN)
    assert (first.state, first.read_at, first.next_reading) == (summary.BETTER, 100, 200) and first.supports
    # The bets after a reading do not move it, however they end.
    later = summary.read_verdict(_run([WON] * 100 + [LOST] * 99), MAIN)
    assert replace(later, settled=100) == first
    assert summary.read_verdict(_run([WON] * 100 + [LOST] * 100), MAIN).read_at == 200
    assert summary.read_verdict(_run([WON, LOST] * 50), MAIN).state == summary.INSIDE
    assert summary.read_verdict(_run([LOST] * 100), MAIN).state == summary.WORSE
    # Refunds count as settled, as on the Evaluation page; waiting bets do not.
    assert summary.read_verdict(_run([WON] * 90 + [REFUNDED] * 10), MAIN).read_at == 100
    assert summary.read_verdict(_run([WON] * 99 + [None] * 5), MAIN).state == summary.TOO_EARLY


def test_the_verdict_needs_more_wins_than_the_coin_flip_range_allows():
    n, sd = 100, 100 * 1.85 / 2 * math.sqrt(100)
    limit = 100 * n * (1.85 / 2 - 1) + 2.576 * sd
    wins = next(wins for wins in range(n + 1) if 185 * wins - 100 * n > limit)
    assert summary.read_verdict(_run([WON] * wins + [LOST] * (n - wins)), MAIN).state == summary.BETTER
    assert summary.read_verdict(_run([WON] * (wins - 1) + [LOST] * (n - wins + 1)), MAIN).state == summary.INSIDE


def test_better_than_luck_with_a_loss_does_not_support_real_money():
    verdict = summary.Verdict(summary.BETTER, 2000, 2000, -500.0, -30000.0, -700.0)
    assert not verdict.supports
    assert summary.real_money_sentence(verdict).startswith("Past tests do not support betting real money")
    assert "still lost money" in summary.verdict_sentence(verdict)
    for state in (summary.TOO_EARLY, summary.INSIDE, summary.WORSE):
        assert "do not support betting real money" in summary.real_money_sentence(summary.Verdict(state, 50))
    assert "luck alone can do that too" in summary.real_money_sentence(replace(verdict, profit=500.0))


def test_only_the_main_view_is_the_main_view():
    assert View().is_main and View().main_rules
    for changed in (View(strategy=EVERY), View(stakes={"A": 100, "B": 90, "PASS": 0}), View(team="BOS"),
                    View(product="q1"), View(period="d30")):
        assert not changed.is_main
    assert View(team="BOS").main_rules and not View(strategy=BEST_DAY).main_rules
    # The verdict does not depend on what is chosen: it takes the season's lines of all teams and markets.
    lines = _run([WON] * 60) + _run([LOST] * 60)
    assert summary.main_verdict(Book(tuple(lines)), TODAY) == summary.read_verdict(
        choose(lines, MAIN, BEST_GAME, {}), MAIN)


# --- Reading the exports --------------------------------------------------------------------------------------


def _full_row(**changes) -> dict:
    row = {"fixture_id": "G1", "game_date": DAY, "away_team_id": "BOS", "home_team_id": "NYK",
           "tipoff_pl": "2026-12-02T01:30:00", "revision": "1", "recorded_pl": "2026-12-01T16:00:00", "late": "No",
           "line": "220.5", "odds_over": "1.85", "odds_under": "1.95", "status": "Priced", "side": "UNDER", "tier": "A",
           "ev_robust": "0.06", "final_total": None, "result": None, "profit": None, "used_in_evaluation": "No",
           "evaluation_note": "Awaiting final"}
    return {**row, **changes}


def _read(*rows, **others) -> Book:
    tables = {"market_journal": rows, **others}
    return summary.read_book(lambda key: tables.get(key, []))


def test_only_the_last_valid_fresh_line_counts():
    old = _full_row(line="219.5", evaluation_note="Superseded by revision 2")
    valid = _full_row(revision="2", recorded_pl="2026-12-01T20:00:00")
    late = _full_row(revision="3", line="230.5", late="Yes", side="OVER", tier="PASS",
                     evaluation_note="Recorded at or after tipoff", recorded_pl="2026-12-02T02:00:00")
    book = _read(late, valid, old)
    line, = book.lines
    assert (line.line, line.side, line.odds, line.grade, line.result) == (220.5, "UNDER", 1.95, "A", None)
    assert line.tipoff == datetime(2026, 12, 2, 0, 30, tzinfo=UTC) and not book.uncounted
    # A line entered only after tipoff, a stale one and one without a side are no bets, and the page can say why.
    for row, reason in ((late, "Recorded at or after tipoff"),
                        (_full_row(evaluation_note="Awaiting final. Stale team box scores: reported separately"), "Stale data"),
                        (_full_row(side=None, evaluation_note="No eligible ensemble forecast"), "No eligible ensemble forecast")):
        book = _read(row)
        assert not book.lines and [item.reason for item in book.uncounted] == [reason]
    settled, = _read(_full_row(used_in_evaluation="Yes", evaluation_note="Settled", result="PUSH", profit="0.0",
                               final_total="220")).lines
    assert settled.result == REFUNDED and settled.points == 220


def test_odd_values_in_the_exports_stop_nothing_and_raise_no_grade():
    assert _read(_full_row(tier="C")).lines[0].grade == "PASS" and _read(_full_row(tier=None)).lines[0].grade == "PASS"
    for moment in ("n/a", "2026-13-45", ""):  # A damaged time of the last read: the same as no time.
        assert _read(_full_row(), control_status=_verified(moment)) == _read(_full_row())
    # A line that Evaluation counts as finished but gives no result is in neither count.
    assert _read(_full_row(used_in_evaluation="Yes", evaluation_note="Settled", result=None)).lines == ()


def test_the_age_of_a_line_starts_when_its_value_was_entered_not_when_it_was_priced_again():
    first = _full_row(evaluation_note="Superseded by revision 2", line="219.5", recorded_pl="2026-12-01T09:00:00")
    typed = _full_row(revision="2", evaluation_note="Superseded by revision 3", recorded_pl="2026-12-01T10:00:00")
    repriced = _full_row(revision="3", recorded_pl="2026-12-01T18:00:00")
    line, = _read(repriced, typed, first).lines
    assert (line.entered, line.stored) == (datetime(2026, 12, 1, 9, tzinfo=UTC), datetime(2026, 12, 1, 17, tzinfo=UTC))


def _game(fixture="G1", day=DAY, tipoff="2026-12-02T00:30:00+00:00", **changes) -> dict:
    return {"fixture_id": fixture, "game_date": day, "tipoff_utc": tipoff, "away_team_id": "BOS",
            "home_team_id": "NYK", "fixture_state": "scheduled", **changes}


WIN = {"used_in_evaluation": "Yes", "evaluation_note": "Settled", "result": "WIN", "final_total": "210"}
BEFORE, AFTER = "2026-12-01T20:00:00+00:00", "2026-12-02T09:00:00+00:00"  # The first tipoff is at 00:30 UTC.


def _verified(moment: str) -> list[dict]:
    return [{"item": "Last Verified API Update UTC", "value": moment}]


def _day_bets(book: Book, strategy=BEST_DAY) -> list[tuple]:
    return [(line.fixture_id, line.void, line.result) for line in choose(book.lines, MAIN, strategy, book.first_tipoffs)]


def test_a_game_postponed_after_the_choice_keeps_the_bet_as_a_refund_with_no_other_bet_that_night():
    best, second = _full_row(ev_robust="0.09"), _full_row(fixture_id="G2")
    planned = _read(best, second, market_fixtures=[_game(), _game("G2")], control_status=_verified(BEFORE))
    assert _day_bets(planned) == [("G1", False, None)]
    changed = {"evaluation_note": "Fixture date, teams or tipoff changed"}
    replay = _game(day="2026-12-19", tipoff="2026-12-20T00:30:00+00:00", source_observed_at_utc="2026-12-20T09:00:00+00:00",
                   fixture_state="final")
    other = _game("G2", fixture_state="final", source_observed_at_utc=AFTER)
    new_line = _full_row(game_date="2026-12-19", tipoff_pl="2026-12-20T01:30:00", recorded_pl="2026-12-19T16:00:00",
                         revision="2")
    books = {
        "later that night": _read(best, second, market_fixtures=[_game(fixture_state="postponed"), _game("G2")],
                                  control_status=_verified("2026-12-02T01:00:00+00:00")),
        "the next day": _read(best, {**second, **WIN}, control_status=_verified(AFTER), results_queue=[
            _game(fixture_state="postponed", source_observed_at_utc=AFTER), other]),
        "a new date set": _read(best, {**second, **WIN}, control_status=_verified(AFTER), results_queue=[other],
                                journal_summary=[_game(result_status="fixture_revised", fixture_state=None)]),
        "a new line for it": _read({**best, "evaluation_note": "Superseded by revision 2"}, new_line, {**second, **WIN},
                                   control_status=_verified("2026-12-19T15:00:00+00:00"), results_queue=[other],
                                   market_fixtures=[{**replay, "fixture_state": "scheduled"}]),
        "played again": _read({**best, **changed}, {**second, **WIN}, control_status=_verified("2026-12-20T09:00:00+00:00"),
                              results_queue=[replay, other]),
        "no time of the read": _read(best, {**second, **WIN}, results_queue=[_game(fixture_state="postponed"), other]),
    }
    for when, book in books.items():
        that_night = [bet for bet, line in zip(_day_bets(book), choose(book.lines, MAIN, BEST_DAY, book.first_tipoffs),
                                               strict=True) if line.game_date == DAY]
        assert that_night == [("G1", True, None)], when
        # Best per game keeps the bet on each game: the postponed one is a refund, the other one counts.
        assert ("G1", True, None) in _day_bets(book, BEST_GAME) and "G2" in [bet[0] for bet in _day_bets(book, BEST_GAME)]
    result = track(choose(books["the next day"].lines, MAIN, BEST_GAME, {}), MAIN)
    assert (result.settled, result.won, result.void, result.waiting, result.staked) == (1, 1, 1, 0, 100)
    assert "1 refunded because the game was postponed or moved" in summary.result_sentence(result)


def test_the_next_line_counts_only_if_the_postponement_was_known_before_the_first_tipoff():
    best, second = _full_row(ev_robust="0.09"), _full_row(fixture_id="G2")
    off, other = _game(fixture_state="postponed"), _game("G2")
    for book in (_read(best, second, market_fixtures=[off, other], control_status=_verified(BEFORE)),
                 _read(best, {**second, **WIN}, control_status=_verified(AFTER),
                       results_queue=[{**off, "source_observed_at_utc": BEFORE}, other]),
                 # The listing has no time of its own; the results queue already read the same state earlier.
                 _read(best, second, control_status=_verified(AFTER), market_fixtures=[off, other],
                       results_queue=[{**off, "source_observed_at_utc": BEFORE}])):
        assert [bet[0] for bet in _day_bets(book)] == ["G2"]
        assert [bet[0] for bet in _day_bets(book, BEST_GAME)] == [bet[0] for bet in _day_bets(book, EVERY)] == ["G2"]
    # Read one second before the first tipoff is in time, at the tipoff it is not. An earlier game moves the limit.
    early = _game("G0", tipoff="2026-12-01T18:00:00+00:00")
    for moment, games, expected in (("2026-12-02T00:29:59+00:00", [], "G2"), ("2026-12-02T00:30:00+00:00", [], "G1"),
                                    (BEFORE, [early], "G1"), ("2026-12-01T17:59:00+00:00", [early], "G2")):
        book = _read(best, second, market_fixtures=[off, other, *games], control_status=_verified(moment))
        assert [bet[0] for bet in _day_bets(book)] == [expected], moment


def test_a_later_postponement_does_not_open_the_night_for_a_line_that_came_too_late():
    # G0 was the first game. It was postponed later, so a line stored after its tipoff still comes too late.
    late = _full_row(recorded_pl="2026-12-01T20:00:00")
    early = _game("G0", tipoff="2026-12-01T17:30:00+00:00", fixture_state="postponed")
    assert _day_bets(_read(late, results_queue=[{**early, "source_observed_at_utc": AFTER}, _game()])) == []
    known = _read(late, results_queue=[{**early, "source_observed_at_utc": "2026-12-01T12:00:00+00:00"}, _game()])
    assert _day_bets(known) == [("G1", False, None)]


def test_the_first_time_a_status_was_seen_shows_the_next_day_that_a_postponement_was_known_in_time():
    best, second = _full_row(ev_robust="0.09"), {**_full_row(fixture_id="G2"), **WIN}
    off = _game(fixture_state="postponed", source_observed_at_utc=AFTER)
    moved = _game(day="2026-12-19", tipoff="2026-12-20T00:30:00+00:00", source_observed_at_utc="2026-12-20T09:00:00+00:00",
                  fixture_state="final")
    for game in (off, moved):
        for seen, expected in ((BEFORE, "G2"), (AFTER, "G1"), (None, "G1")):  # None: an export without the column.
            row = {**game, "status_first_seen_utc": seen} if seen else game
            book = _read(best, second, control_status=_verified(AFTER), results_queue=[row, _game("G2")])
            assert [bet[0] for bet in _day_bets(book)] == [expected], (game["game_date"], seen)
            assert summary.main_verdict(book, TODAY).settled == 1  # G2, whatever the export can show about G1.


def test_the_line_of_a_moved_game_is_the_last_one_before_tipoff():
    gone = {"evaluation_note": "Fixture date, teams or tipoff changed"}
    first = _full_row(**gone)
    late = _full_row(revision="2", line="230.5", late="Yes", recorded_pl="2026-12-02T02:00:00", **gone)
    moved = _game(day="2026-12-19", tipoff="2026-12-20T00:30:00+00:00", source_observed_at_utc=AFTER)
    line, = _read(late, first, control_status=_verified(AFTER), results_queue=[moved]).lines
    assert (line.line, line.void) == (220.5, True)
    # The forecast journal alone may say that the date changed, whatever state the game has.
    line, = _read(_full_row(), journal_summary=[_game(result_status="fixture_revised")]).lines
    assert line.void


def test_a_game_without_a_line_that_was_moved_later_still_opened_its_night():
    """The night began when it was planned to begin, because nobody knew yet that the game would be moved."""
    late = _full_row(recorded_pl="2026-12-01T20:00:00")  # Stored at 19:00 UTC, after the planned tipoff of G0.
    early = _game("G0", tipoff="2026-12-01T17:30:00+00:00")
    moved = _game("G0", day="2026-12-19", tipoff="2026-12-20T00:30:00+00:00", source_observed_at_utc=AFTER)
    assert _day_bets(_read(late, journal_summary=[early], results_queue=[moved, _game()])) == []
    in_time = {**moved, "source_observed_at_utc": "2026-12-01T12:00:00+00:00"}
    assert _day_bets(_read(late, journal_summary=[early], results_queue=[in_time, _game()])) == [("G1", False, None)]


@pytest.mark.parametrize(("left", "expected"), [
    (BEFORE, "G2"), ("2026-12-02T00:29:59+00:00", "G2"), ("2026-12-02T00:30:00+00:00", "G1"), (AFTER, "G1"), (None, "G1")])
def test_a_second_postponement_does_not_change_when_the_first_one_was_known(left, expected):
    """G1 left the evening in time, got a new date and was postponed again. The queue knows only the last change."""
    best, second = _full_row(ev_robust="0.09"), {**_full_row(fixture_id="G2"), **WIN}
    again = _game(day="2026-12-19", tipoff="2026-12-20T00:30:00+00:00", fixture_state="postponed",
                  source_observed_at_utc="2026-12-19T12:00:00+00:00", status_first_seen_utc="2026-12-19T12:00:00+00:00")
    changes = [{"fixture_id": "G1", "game_date": DAY, "left_first_seen_utc": left}] if left else []
    book = _read(best, second, control_status=_verified(AFTER), results_queue=[again, _game("G2")], schedule_changes=changes)
    assert [bet[0] for bet in _day_bets(book)] == [expected]
    # A time stored for another date of the game says nothing about this evening.
    other = [{**row, "game_date": "2026-12-19"} for row in changes]
    book = _read(best, second, control_status=_verified(AFTER), results_queue=[again, _game("G2")], schedule_changes=other)
    assert [bet[0] for bet in _day_bets(book)] == ["G1"]


# G1 starts at 23:00 UTC and G2 at 00:30. The line of G2 was changed at 23:30, after the first tipoff.
EARLY = _game("G1", tipoff="2026-12-01T23:00:00+00:00", fixture_state="final")
OPENED = _full_row(fixture_id="G2", line="215.5", side="OVER", odds_over="1.80", tier="A", ev_robust="0.07",
                   evaluation_note="Superseded by revision 2", recorded_pl="2026-12-01T20:00:00")
CHANGED = _full_row(fixture_id="G2", revision="2", tier="B", ev_robust="0.03", recorded_pl="2026-12-02T00:30:00",
                    **{**WIN, "final_total": "212", "used_in_evaluation": "Yes"})
FIRST = _full_row(tipoff_pl="2026-12-02T00:00:00", tier="B", ev_robust="0.02", **WIN)


def _views(book: Book) -> dict[str, list[tuple]]:
    return {strategy: [(line.fixture_id, line.line, line.side, line.odds, line.grade, line.result, line.earlier)
                       for line in summary.bets(book, View(strategy), TODAY)] for strategy in summary.STRATEGIES}


def test_best_per_day_uses_a_line_as_it_stood_at_the_first_tipoff():
    book = _read(CHANGED, OPENED, FIRST, results_queue=[EARLY, _game("G2", fixture_state="final")])
    first, final = ("G1", 220.5, "UNDER", 1.95, "B", WON, False), ("G2", 220.5, "UNDER", 1.95, "B", WON, False)
    views = _views(book)
    # The earlier version was an A pick for more points, so it is chosen, and 212 points make it a loss.
    assert views[BEST_DAY] == [("G2", 215.5, "OVER", 1.80, "A", LOST, True)]
    assert views[EVERY] == views[BEST_GAME] == [first, final]
    # Without the change the same bet is no earlier version, and the other strategies follow the line of Evaluation.
    kept = _read({**OPENED, **WIN, "result": "LOSS", "final_total": "212"}, FIRST, results_queue=[EARLY])
    assert _views(kept)[BEST_DAY] == [("G2", 215.5, "OVER", 1.80, "A", LOST, False)]
    # The verdict reads the lines of Evaluation: an earlier version changes nothing in it.
    plain = _read(CHANGED, FIRST, results_queue=[EARLY, _game("G2", fixture_state="final")])
    assert summary.main_verdict(book, TODAY) == summary.main_verdict(plain, TODAY)
    # Every bet shows the line once: the version that was bet stands in for the one of Evaluation.
    listed = summary.with_bets(book.lines, summary.bets(book, View(BEST_DAY), TODAY))
    assert [(line.fixture_id, line.earlier) for line in listed] == [("G1", False), ("G2", True)]
    assert summary.with_bets(book.lines, summary.bets(book, View(), TODAY)) == list(book.lines)


def test_the_latest_version_in_time_counts_and_one_stored_at_the_first_tipoff_does_not():
    older = {**OPENED, "line": "210.5"}
    in_time = {**OPENED, "revision": "2", "line": "216.5", "recorded_pl": "2026-12-01T23:59:59"}
    at_tipoff = {**OPENED, "revision": "3", "line": "217.5", "recorded_pl": "2026-12-02T00:00:00"}
    changed = {**CHANGED, "revision": "4"}
    book = _read(changed, at_tipoff, in_time, older, results_queue=[EARLY])
    assert [(line.line, line.result) for line in summary.bets(book, View(BEST_DAY), TODAY)] == [(216.5, LOST)]
    # A revision marked late is no version in time, whatever its time looks like.
    marked = {**in_time, "revision": "3", "line": "218.5", "late": "Yes"}
    book = _read(changed, marked, in_time, older, results_queue=[EARLY])
    assert [line.line for line in summary.bets(book, View(BEST_DAY), TODAY)] == [216.5]
    # A line first stored after the first tipoff has no version in time.
    assert summary.bets(_read(CHANGED, results_queue=[EARLY]), View(BEST_DAY), TODAY) == []


@pytest.mark.parametrize(("points", "side", "result"), [
    ("216", "OVER", WON), ("215", "OVER", LOST), ("216", "UNDER", LOST), ("215", "UNDER", WON), ("215.5", "OVER", REFUNDED)])
def test_an_earlier_version_settles_by_the_rule_of_evaluation(points, side, result):
    opened = {**OPENED, "side": side}
    book = _read({**CHANGED, "final_total": points}, opened, results_queue=[EARLY])
    line, = summary.bets(book, View(BEST_DAY), TODAY)
    kind, _ = v41_market._outcome(float(points), 215.5, side, line.odds)
    assert line.result == result == summary.RESULTS[kind] and line.points == float(points)


def test_an_earlier_version_waits_is_refunded_or_drops_out_like_any_line():
    def bet(changed, *games, opened=OPENED, **others):
        book = _read({**CHANGED, "used_in_evaluation": "No", "result": None, "final_total": None, **changed}, opened,
                     results_queue=[EARLY, *games], **others)
        return [(line.line, line.result, line.void, line.points) for line in summary.bets(book, View(BEST_DAY), TODAY)]

    waiting = {"evaluation_note": "Awaiting final"}
    assert bet(waiting) == [(215.5, None, False, None)]
    assert bet(waiting, _game("G2", fixture_state="postponed", source_observed_at_utc=AFTER)) == [(215.5, None, True, None)]
    # The last revision has no side or used stale data, so Evaluation has no result; the score is in the results queue.
    final = _game("G2", fixture_state="final", actual_home_score="110", actual_away_score="108")
    assert bet({"side": None, "evaluation_note": "No eligible ensemble forecast"}, final) == [(215.5, WON, False, 218)]
    stale = {"evaluation_note": "Settled. Stale team box scores: reported separately", "final_total": "218"}
    assert bet({**stale, "forecast_issued_pl": "2026-12-01T23:00:00"}, final) == [(215.5, WON, False, 218)]
    # The earlier version used the same stale forecast, or has the mark itself, or the teams of the game changed.
    issued = {"forecast_issued_pl": "2026-12-01T12:00:00"}
    assert bet({**stale, **issued}, final, opened={**OPENED, **issued}) == []
    assert bet(waiting, final, opened={**OPENED, "status": "Stale team box scores"}) == []
    assert bet(waiting, {**final, "home_team_id": "LAL"}) == []


def test_an_earlier_q1_version_settles_each_market_with_its_own_points():
    row = {"fixture_id": "G2", "game_date": DAY, "away_team_id": "BOS", "home_team_id": "NYK", "late": "No",
           "tipoff_pl": "2026-12-02T01:30:00", "odds": "1.85", "flag_status": "confirmed", "used_in_evaluation": "No"}
    opened = {**row, "revision": "1", "recorded_pl": "2026-12-01T20:00:00", "evaluation_note": "Superseded by revision 2",
              "total_line": "55.5", "total_side": "OVER", "total_tier": "B", "total_ev_robust": "0.02",
              "home_line": "28.5", "home_side": "UNDER", "home_tier": "A", "home_ev_robust": "0.05"}
    changed = {**opened, "revision": "2", "recorded_pl": "2026-12-02T00:30:00", "used_in_evaluation": "Yes",
               "evaluation_note": "Settled", "total_line": "57.5", "total_actual": "57", "total_result": "LOSS",
               "home_side": None}
    book = summary.read_book(lambda key: {"q1_journal": [changed, opened], "results_queue": [EARLY],
                                          "q1_results": [{"fixture_id": "G2", "home_q1": "30", "away_q1": "27",
                                                          "total_q1": "57"}]}.get(key, []))
    assert [(line.market, line.line, line.result, line.points) for line in book.opening] == [
        ("q1_total", 55.5, WON, 57), ("q1_home", 28.5, LOST, 30)]
    assert [(line.market, line.earlier) for line in summary.bets(book, View(BEST_DAY), TODAY)] == [("q1_home", True)]


def test_tonight_keeps_the_best_per_day_bet_when_its_line_changes_after_the_first_tipoff():
    waiting = {"used_in_evaluation": "No", "result": None, "final_total": None, "evaluation_note": "Awaiting final"}
    book = _read({**CHANGED, **waiting}, OPENED, {**FIRST, **waiting}, market_fixtures=[EARLY, _game("G2")])
    now = datetime(2026, 12, 1, 23, 45, tzinfo=UTC)
    night = summary.tonight(book, View(BEST_DAY), now)
    assert [(row.line.fixture_id, row.line.line, row.chosen) for row in night.rows] == [("G2", 215.5, True), ("G1", 220.5, False)]
    assert any("Earlier version of the line" in check for check in night.rows[0].checks)
    main = summary.tonight(book, View(), now)
    assert not any(row.line.earlier for row in main.rows) and len(main.bets) == 2


def test_a_line_that_evaluation_has_settled_is_never_a_postponement():
    book = _read(_full_row(**WIN), results_queue=[_game(fixture_state="postponed", source_observed_at_utc=BEFORE)])
    assert _day_bets(book, EVERY) == [("G1", False, WON)]


def test_the_first_tipoff_of_a_past_night_counts_a_game_that_had_no_forecast():
    late = _full_row(recorded_pl="2026-12-01T20:00:00")
    early = _game("G0", tipoff="2026-12-01T17:30:00+00:00")
    evening = _read(late, journal_summary=[_game()], market_fixtures=[early, _game()])
    past = _read({**late, "used_in_evaluation": "Yes", "evaluation_note": "Settled", "result": "WIN"},
                 journal_summary=[_game()], results_queue=[{**early, "fixture_state": "final"}, _game()])
    for book in (evening, past):
        assert book.lines and choose(book.lines, MAIN, BEST_DAY, book.first_tipoffs) == []


# --- Tonight --------------------------------------------------------------------------------------------------

NOW = datetime(2026, 12, 1, 22, tzinfo=UTC)


def _night(lines, view=None, **book) -> summary.Tonight:
    return summary.tonight(Book(tuple(lines), **book), view or View(), NOW)


def test_tonight_lists_the_bets_first_then_the_graded_lines_that_were_not_chosen():
    lines = [_line("G1", "full", "B"), _line("G1", "q1_total", "A", odds=2.0), _line("G1", "q1_home", "PASS"),
             _line("G2", "q1_away", "B", hour=27), _line("G9", day="2026-12-02")]
    night = _night(lines)
    assert [(row.line.fixture_id, row.line.market, row.chosen) for row in night.rows] == [
        ("G1", "q1_total", True), ("G2", "q1_away", True), ("G1", "full", False)]
    assert night.stake == 200 and night.all_win == pytest.approx(100 + 85) and night.graded == 4
    assert night.shared_games == []
    night = _night(lines, View(EVERY, {"A": 100, "B": 50, "PASS": 10}))
    assert len(night.bets) == 4 and night.stake == 210 and night.shared_games == ["BOS @ NYK"]
    assert _night(lines, View(stakes={"A": 0, "B": 0, "PASS": 0})).bets == []


def test_tonight_names_only_facts_the_exports_have():
    flags = {"G1": {"home_missing": "2+", "away_missing": "0", "flag_status": "confirmed"}}
    texts = lambda *args, **book: "; ".join(_night(*args, **book).rows[0].checks)  # noqa: E731
    fresh = texts([_line(stored=21.5)], flags=flags)
    assert "core players of the home team are missing" in fresh and "Line entered 30 min ago" in fresh
    assert "check it again" not in fresh
    assert "Line entered 7 hours ago, check it again" in texts([_line()], flags=flags)
    # The limit is six hours: NOW is 22:00 UTC.
    for stored, asked in ((16.1, False), (16.0, True), (15.5, True)):
        assert ("check it again" in texts([_line(stored=stored)], flags=flags)) is asked, stored
    # The lineup note is about the full-game forecast; the Q1 forecast uses the flags.
    assert "core players" not in texts([_line(market="q1_total")], flags=flags)
    assert "Missing players were not entered for both teams" in texts([_line()])
    assert "Missing players were not entered" in texts([_line(market="q1_total", flags="partial")], flags=flags)
    assert "stale data" in texts([_line()], stale=frozenset({"G1"}))
    assert "The game has started" in texts([_line(hour=21, stored=20)])


def test_tonight_takes_the_tipoff_and_the_number_of_games_from_the_schedule():
    line = _line("G1", hour=24.5, stored=20)
    games = {"G1": Fixture("G1", DAY, "BOS", "NYK", _tip(DAY, 21.5), "scheduled"),
             "G2": Fixture("G2", DAY, "LAL", "DEN", _tip(DAY, 26), "postponed"),
             "G3": Fixture("G3", "2026-12-19", "MIA", "CHI", _tip("2026-12-19"), "scheduled"),
             "G4": Fixture("G4", DAY, "MIA", "CHI", _tip(DAY, 26), "scheduled")}
    night = _night([line], fixtures=games)
    row, = night.rows
    # The game was moved forward after the line was stored: at 22:00 UTC it has begun.
    assert row.tipoff == _tip(DAY, 21.5) and "The game has started, too late to bet" in row.checks
    assert night.games == 2  # Neither the postponed game nor the one of another date.
    later = _night([_line("G1", hour=21.5, stored=20)], fixtures={"G1": replace(games["G1"], tipoff=_tip(DAY, 24.5))})
    assert later.rows[0].tipoff == _tip(DAY, 24.5) and "The game has started, too late to bet" not in later.rows[0].checks


def test_tonight_keeps_a_bet_postponed_later_as_a_refund_and_drops_one_known_before():
    rows = (_full_row(ev_robust="0.09"), _full_row(fixture_id="G2"))
    games = [_game(fixture_state="postponed"), _game("G2")]
    for strategy, others in ((BEST_DAY, 0), (BEST_GAME, 1), (EVERY, 1)):
        view = View(strategy)
        known = _read(*rows, market_fixtures=games, control_status=_verified(BEFORE))
        night = summary.tonight(known, view, NOW)
        assert [row.line.fixture_id for row in night.rows] == ["G2"] and night.stake == 100
        assert [item.reason for item in night.uncounted] == ["Postponed or moved before the first tipoff"]
        later = _read(*rows, market_fixtures=games, control_status=_verified("2026-12-02T01:00:00+00:00"))
        night = summary.tonight(later, view, _tip(DAY, 25.5))
        refund = next(row for row in night.rows if row.line.fixture_id == "G1")
        assert refund.chosen and refund.checks == ("The game was postponed or moved: a bet on it is a refund",)
        assert len(night.open_bets) == others and night.stake == 100 * others  # The refund is not at stake.
        # The page says the same on the evening and in the record afterwards.
        assert {row.line for row in night.bets} == set(choose(later.lines, MAIN, strategy, later.first_tipoffs))


def test_tonight_leaves_finished_bets_out_of_the_totals():
    night = _night([_line("G2", result=LOST), _line("G3")])
    assert night.games == 2 and [row.line.fixture_id for row in night.bets] == ["G2", "G3"]
    assert night.stake == 100 and [row.line.fixture_id for row in night.open_bets] == ["G3"]


# --- Parity with the Evaluation exports -----------------------------------------------------------------------


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    paths = write_demo(tmp_path_factory.mktemp("summary") / "demo")
    return lambda key: data.read_table(paths, key).rows


@pytest.mark.parametrize(("export", "group", "markets"), [
    ("market_evaluation", None, ("full",)), ("q1_market_evaluation", "Total", ("q1_total",)),
    ("q1_market_evaluation", "Team", ("q1_home", "q1_away")),
    ("q1_market_evaluation", "All", ("q1_total", "q1_home", "q1_away")),
])
def test_every_pick_with_stake_one_equals_the_evaluation_exports(demo, export, group, markets):
    book = summary.read_book(demo)
    today = summary.nba_today(datetime.fromisoformat(AS_OF))
    picked = [line for line in choose(summary.select(book.lines, View(EVERY, EQUAL), today), EQUAL, EVERY,
                                      book.first_tipoffs) if line.market in markets]
    rows = [row for row in demo(export) if (row["data_status"], row["method"], row["window"]) == (
        "Fresh", "As recorded", "all") and row.get("market") == group and row.get("flag_group") in (None, "All")]
    assert len(rows) == len(v41_market.SEGMENTS)
    for row in rows:
        grades = {"All lines": summary.GRADES, "A+B": ("A", "B")}.get(row["segment"], (row["segment"],))
        result = track([line for line in picked if line.grade in grades], EQUAL)
        assert result.settled > 10
        assert (result.settled, result.won, result.lost, result.refunded, result.waiting) == tuple(
            int(row[name]) for name in ("settled", "wins", "losses", "pushes", "pending"))
        assert result.win_rate == pytest.approx(float(row["hit_rate"]), abs=1e-12)
        assert result.profit == pytest.approx(float(row["profit_units"]), abs=1e-9)
        assert result.per_100 == pytest.approx(100 * float(row["roi"]), abs=1e-9)


def test_the_demo_fills_every_tab(demo):
    book, now = summary.read_book(demo), datetime.fromisoformat(AS_OF)
    today = summary.nba_today(now)
    assert summary.main_verdict(book, today).read_at == 100
    assert any(line.result == REFUNDED for line in book.lines) and book.uncounted
    for strategy in summary.STRATEGIES:
        view = View(strategy)
        chosen = choose(summary.select(book.lines, view, today), view.stakes, strategy, book.first_tipoffs)
        assert track(chosen, view.stakes).settled > 50
    night = summary.tonight(book, View(), now)
    assert len(night.bets) == 2 and len(night.rows) > len(night.bets)
    assert summary.tonight(book, View(EVERY), now).shared_games
    assert any("core players" in check for row in night.rows for check in row.checks)


def test_the_calculations_do_not_import_streamlit():
    tree = ast.parse(Path(summary.__file__).read_text(encoding="utf-8"))
    names = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    names |= {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert not any(name.startswith("streamlit") for name in names)
