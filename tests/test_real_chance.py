"""The chance from closing lines and from a second bookmaker's line."""

import random
from dataclasses import replace
from datetime import date, timedelta

import pytest
from chance_world import NOW, TIP, Memory, clv_row, line, season

from nba_win_estimator import bets_store
from nba_win_estimator.app import real_chance
from nba_win_estimator.app.coupons import CouponError
from nba_win_estimator.app.real_chance import (
    APART,
    CHECK_BOTH,
    MINE,
    OTHER,
    SAME,
    GroupState,
    Pair,
    Share,
    chance_of,
    group_states,
    learn,
    pairs,
    read_closed,
    read_seconds,
    reading_changes,
)
from nba_win_estimator.closing_lines import mean_interval, reading_interval
from nba_win_estimator.line_value import FULL, Q1_TEAM, Q1_TOTAL, load

VALUES = load()
FLAT = {"full": Share("full"), "q1": Share("q1")}


def states(rows, entries=(), now=NOW):
    return group_states(read_closed(rows, now), entries, now)


def chance(mine, memory=None, *, state=None, shares=FLAT, now=NOW):
    group = real_chance.GROUP[mine.market]
    return chance_of(mine, state or GroupState(group), read_seconds(memory.entries if memory else (), now), shares, VALUES[group])


# --- Closing line value ----------------------------------------------------------------------------------------


def test_only_fresh_a_and_b_lines_known_by_now_are_read():
    day = date(2027, 1, 5)
    rows = [clv_row("a", day, 1.0), clv_row("b", day, 1.0, tier="B"), clv_row("c", day, 1.0, tier="C"),
            clv_row("p", day, 1.0, tier="PASS"), clv_row("s", day, 1.0, status="Stale"),
            clv_row("later", date(2027, 2, 11), None), clv_row("wait", day, None),
            clv_row("entered later", day, 1.0, closed=NOW + timedelta(minutes=1))]
    found = {row.fixture_id: row for row in read_closed(rows, NOW)}
    assert set(found) == {"a", "b", "wait", "entered later"}
    assert found["a"].clv == 1.0 and found["wait"].closing is None and found["entered later"].closing is None


@pytest.mark.parametrize("side", ["OVER", "UNDER"])
def test_the_value_of_a_line_is_the_one_of_the_evaluation(side):
    found = read_closed([clv_row("a", date(2027, 1, 5), 1.5, side=side)], NOW)[0]
    assert found.clv == 1.5


def test_a_group_has_no_move_before_its_hundredth_line():
    found = states(season(99, 2.0))
    assert found[FULL].move == 0 and found[FULL].closed == 99 and found[FULL].next_at == 100
    assert found[Q1_TOTAL].closed == found[Q1_TEAM].closed == 0


def test_the_move_is_the_lower_end_of_the_99_percent_interval_at_each_hundred():
    rows = season(250, 1.0)
    found = states(rows)[FULL]
    chosen = read_closed(rows[:200], NOW)
    ends = reading_interval([one.clv for one in chosen], [date.fromisoformat(one.game_date) for one in chosen])
    assert found.reading.lines == 200 and found.next_at == 300
    assert found.move == pytest.approx(ends["low"]) and 0 < found.move < 1.0
    usual = mean_interval([one.clv for one in chosen], [date.fromisoformat(one.game_date) for one in chosen])
    assert found.move < usual["low"]


def test_a_reading_on_too_few_dates_gives_no_move():
    start = date.fromordinal(date(2026, 12, 1).toordinal() // 14 * 14)
    rows = [clv_row(f"g{index}", start + timedelta(days=index // 5), 2.0 + index % 3) for index in range(100)]
    found = states(rows)[FULL]  # 20 dates, but only two blocks of 14 days.
    assert found.reading.lines == 100 and found.reading.low is None and found.reading.mean > 2
    assert found.move == 0 and chance(line(), state=found).p == 0.5


def test_between_two_readings_the_last_one_stays():
    at_100, at_199 = states(season(100, 1.0))[FULL], states(season(199, 1.0))[FULL]
    assert at_100.move == at_199.move > 0
    assert at_199.reading.lines == 100


def test_a_negative_mean_never_lowers_the_chance_below_a_half():
    found = states(season(100, -2.0))
    assert found[FULL].reading.low < 0 and found[FULL].move == 0
    assert chance(line(), state=found[FULL]).p == 0.5


def test_home_and_away_are_one_group():
    rows = season(50, 1.0, market="q1_home") + season(50, 1.0, market="q1_away", seed=2)
    assert states(rows)[Q1_TEAM].reading.lines == 100


def test_too_many_missing_closing_lines_refuse_a_hundred_and_the_next_one_can_be_read():
    first = date(2026, 10, 25)
    missing = [clv_row(f"m{number}", first + timedelta(days=number), None) for number in range(30)]
    refused = states(season(110, 1.0) + missing)[FULL]
    assert refused.reading is None and refused.refused == (100,) and refused.move == 0
    assert refused.fresh[0].coverage < 0.8
    later = states(season(200, 1.0) + missing)[FULL]
    assert later.refused == (100,) and later.reading.lines == 200 and later.reading.coverage >= 0.8


def test_a_line_that_can_still_get_its_closing_line_is_not_missing():
    recent = [clv_row(f"r{number}", date(2026, 12, 14), None) for number in range(60)]  # The last week of the hundred.
    found = states(season(100, 1.0) + recent)[FULL]
    assert found.reading.coverage == 1.0 and found.coverage < 0.8


def test_a_stored_reading_keeps_its_lines_whatever_is_added_later():
    memory, rows = Memory(), season(100, 1.0)
    first = states(rows)
    memory.save(reading_changes(first, FLAT), NOW)
    early = [clv_row(f"old{number}", date(2026, 10, 24), -9.0, closed=NOW - timedelta(days=80)) for number in range(20)]
    after = states(rows + early, memory.entries)[FULL]
    assert after.reading.keys == first[FULL].reading.keys and after.move == pytest.approx(first[FULL].move)
    assert not after.fresh and after.closed == 120
    assert states(rows + early)[FULL].reading.keys != after.reading.keys


def test_a_refused_hundred_stays_refused_when_the_missing_lines_come_later():
    memory, first = Memory(), date(2026, 10, 25)
    rows = season(100, 1.0)
    memory.save(reading_changes(states(rows + [clv_row(f"m{n}", first, None) for n in range(40)]), FLAT), NOW)
    filled = rows + [clv_row(f"m{n}", first, 5.0, closed=NOW + timedelta(hours=1)) for n in range(40)]
    found = states(filled, memory.entries, NOW + timedelta(hours=2))[FULL]
    assert found.closed == 140 and found.refused == (100,) and found.move == 0


def test_a_corrected_closing_line_corrects_the_reading_that_used_it():
    memory, rows = Memory(), season(100, 1.0)
    before = states(rows)
    memory.save(reading_changes(before, FLAT), NOW)
    wrong = clv_row("full:0", date(2026, 10, 25), -40.0, closed=NOW - timedelta(hours=1))
    after = states([wrong, *rows[1:]], memory.entries)[FULL]
    assert after.reading.keys == before[FULL].reading.keys and after.reading.mean < before[FULL].reading.mean


def test_a_reading_of_the_future_is_not_known_yet():
    memory, rows = Memory(), season(100, 1.0)
    memory.save(reading_changes(states(rows), FLAT), NOW)
    moment = NOW.replace(year=2026, month=11, day=20)
    assert states(rows, memory.entries, moment)[FULL].reading is None
    assert states(rows, memory.entries, moment)[FULL].closed < 60


# --- A second bookmaker ----------------------------------------------------------------------------------------


def near(mine, minutes=0):
    return mine.entered + timedelta(minutes=minutes)


@pytest.mark.parametrize(("side", "other", "verdict", "bet_line"), [
    ("OVER", 222.5, MINE, 220.5), ("OVER", 218.5, OTHER, 218.5), ("UNDER", 222.5, OTHER, 222.5),
    ("UNDER", 218.5, MINE, 220.5), ("OVER", 220.5, SAME, 220.5)])
def test_the_better_line_is_named_and_half_the_gap_counts(side, other, verdict, bet_line):
    mine, memory = line(side=side), Memory()
    memory.second(mine, "Betbook", other, near(mine, 5))
    found = chance(mine, memory)
    assert (found.verdict, found.line, found.book) == (verdict, bet_line, "Betbook" if verdict == OTHER else "")
    assert found.p == pytest.approx(0.5 + 0.022 * 0.5 * abs(other - 220.5))


def test_an_empty_field_changes_nothing():
    assert chance(line()) == real_chance.Chance(0.5, 220.5)


def test_a_gap_counts_only_within_ten_minutes_or_after_a_new_confirmation():
    mine, memory = line(), Memory()
    memory.second(mine, "Betbook", 222.5, near(mine, 11))
    late = chance(mine, memory)
    assert (late.verdict, late.p, late.from_gap) == (APART, 0.5, 0.0)
    memory.save([real_chance.check_change(memory.entries, mine, near(mine, 15))], near(mine, 15))
    assert chance(mine, memory).p == pytest.approx(0.522)
    memory.second(mine, "Betbook", 222.5, near(mine, 40))  # Typed again, too long after the confirmation.
    assert chance(mine, memory).verdict == APART


def test_a_confirmation_of_another_line_does_not_count():
    old, memory = line(value=219.5), Memory()
    memory.save([real_chance.check_change(memory.entries, old, near(old, 40))], near(old, 40))
    mine = replace(old, line=220.5)
    memory.second(mine, "Betbook", 222.5, near(mine, 42))
    assert chance(mine, memory).verdict == APART


def test_a_new_price_of_my_line_is_no_new_look_at_it():
    mine, memory = line(), Memory()
    mine = replace(mine, stored=near(mine, 40))
    memory.second(mine, "Betbook", 222.5, near(mine, 41))
    assert chance(mine, memory).verdict == APART


@pytest.mark.parametrize(("market", "value", "small", "large"), [("full", 220.5, 2.5, 3.0), ("q1_total", 56.5, 1.0, 1.5),
                                                                ("q1_home", 28.5, 1.0, 1.5)])
def test_a_large_gap_needs_a_second_look_at_both_lines(market, value, small, large):
    mine, memory = line(market=market, value=value), Memory()
    memory.second(mine, "A", value + small, near(mine))
    assert chance(mine, memory).verdict == MINE
    memory.second(mine, "A", value + large, near(mine))
    assert chance(mine, memory).verdict == CHECK_BOTH and chance(mine, memory).p == 0.5
    memory.second(mine, "A", value + large, near(mine), checked=True)
    assert chance(mine, memory).p > 0.5


def test_the_larger_of_the_two_moves_counts_and_they_are_never_added():
    mine, memory = line(), Memory()
    memory.second(mine, "Betbook", 222.5, near(mine))  # A move of 1 point.
    small, large = states(season(100, 0.6))[FULL], states(season(100, 2.0))[FULL]
    assert small.move < 1 < large.move
    assert chance(mine, memory, state=small).p == pytest.approx(0.522)
    assert chance(mine, memory, state=large).p == pytest.approx(0.5 + 0.022 * large.move)


def test_a_huge_move_counts_only_up_to_the_measured_reach():
    mine, memory = line(market="q1_home", value=28.5), Memory()
    memory.second(mine, "Betbook", 38.5, near(mine), checked=True)
    assert chance(mine, memory).p == pytest.approx(0.5 + 0.067 * 2)


def test_with_two_other_bookmakers_the_best_line_wins_and_the_smaller_gap_counts():
    mine, memory = line(), Memory()
    memory.second(mine, "Low", 219.5, near(mine))
    memory.second(mine, "Lower", 218.5, near(mine))
    assert (chance(mine, memory).book, chance(mine, memory).line) == ("Lower", 218.5)
    mine, memory = line(), Memory()
    memory.second(mine, "High", 221.5, near(mine))
    memory.second(mine, "Higher", 222.5, near(mine))
    assert chance(mine, memory).p == pytest.approx(0.511)


def test_a_second_line_is_checked_when_it_is_typed_and_can_be_removed():
    mine, memory = line(), Memory()
    for name, value, moment in (("", 221.5, NOW), ("A", 221.3, NOW), ("A", None, NOW), ("A", 221.5, TIP)):
        with pytest.raises(CouponError):
            real_chance.second_body(mine, name, value, moment)
    memory.second(mine, "Betbook", 222.5, near(mine))
    memory.second(mine, " betbook ", 221.5, near(mine))  # The same bookmaker again.
    seconds = read_seconds(memory.entries, NOW)
    assert [one.line for one in seconds] == [221.5] and seconds[0].revision == 2
    memory.save([bets_store.Change(bets_store.LINE, seconds[0].key, {**bets_store.latest(memory.entries, bets_store.LINE)[
        seconds[0].key].body, "removed": True}, 2)], NOW)
    assert read_seconds(memory.entries, NOW) == [] and len(memory.entries) == 3


# --- What t learns ---------------------------------------------------------------------------------------------


def made_pairs(count, share, *, noise=1.0, seed=3, market="full", book="A"):
    rng, found = random.Random(seed), []
    for number in range(count):
        gap = rng.choice((-1, 1)) * rng.choice((0.5, 1.0, 1.5, 2.0))
        found.append(Pair(f"p{number}", f"g{number}", market, book, gap, share * gap + rng.gauss(0, noise), (number,)))
    return found


def test_t_stays_one_half_before_a_hundred_pairs_and_without_a_clear_answer():
    assert learn(made_pairs(99, 0.9, noise=0.2))["full"].t == 0.5
    assert learn(made_pairs(199, 0.5))["full"].t == 0.5
    assert learn([])["q1"].next_at == 100


def test_t_becomes_the_lower_end_of_an_interval_wholly_on_one_side():
    found = made_pairs(100, 0.9, noise=0.4)
    low, high = real_chance.slope_interval(found)
    share = learn(found)["full"]
    assert 0.5 < low == share.t < 0.9 and share.high == high and share.read_at == 100
    assert share.other_better(2) == pytest.approx(2 * (1 - min(1.0, high))) and share.mine_better(-2) == pytest.approx(2 * low)
    small = learn(made_pairs(100, 0.1, noise=0.4))["full"]
    assert 0 <= small.t < 0.1 and small.high < 0.5
    assert learn(made_pairs(100, 1.6, noise=0.1))["full"].t == 0.9
    assert learn(made_pairs(100, -0.8, noise=0.1))["full"].t == 0.0


def test_t_keeps_its_value_between_readings_and_the_two_families_learn_apart():
    strong = made_pairs(100, 0.9, noise=0.3)
    later = strong + [replace(one, key=f"x{one.key}", close=-one.close, order=(1000 + one.order[0],)) for one in strong[:50]]
    shares = learn(later)
    assert shares["full"].t == learn(strong)["full"].t and shares["full"].pairs == 150
    assert shares["q1"].t == 0.5 and shares["q1"].pairs == 0


def test_the_interval_of_t_is_the_two_sided_99_percent_one():
    found = made_pairs(400, 0.6, noise=0.8)  # One pair per game.
    slope = real_chance.slope(found)
    square = sum(one.gap ** 2 for one in found)
    error = sum((one.gap * (one.close - slope * one.gap)) ** 2 for one in found) ** 0.5 / square
    low, high = real_chance.slope_interval(found)
    assert (high - low) / (2 * error) == pytest.approx(2.576, rel=0.1)  # The 95% interval would give 1.96.


def test_whole_games_are_resampled_together():
    alone = made_pairs(120, 0.7)
    grouped = [replace(one, fixture_id=f"g{number // 4}") for number, one in enumerate(alone)]
    assert real_chance.slope_interval(alone) != real_chance.slope_interval(grouped)
    repeated = [replace(one, key=f"{one.key}{copy}") for one in alone[:30] for copy in range(4)]
    low, high = real_chance.slope_interval(repeated)
    once = real_chance.slope_interval(alone[:30])
    assert high - low == pytest.approx(once[1] - once[0], rel=0.15)  # Four copies of a game know no more than one.


def test_bookmakers_are_listed_apart_but_only_as_description():
    found = made_pairs(60, 0.9, book="A") + [replace(one, key=f"b{one.key}", book="B") for one in made_pairs(30, 0.1, seed=4)]
    share = learn(found)["full"]
    assert {name: count for name, (count, _) in share.books.items()} == {"A": 60, "B": 30} and share.t == 0.5


def test_pairs_need_ten_minutes_half_a_point_a_check_and_a_closing_line():
    memory, day = Memory(), "2027-01-20"
    tipoff = TIP - timedelta(days=21)
    rows, wanted = [], set()
    for number, (minutes, other, checked, closing) in enumerate([
            (2, 222.0, False, 1.0), (11, 222.0, False, 1.0), (2, 220.5, False, 1.0), (2, 223.5, False, 1.0),
            (2, 223.5, True, 1.0), (2, 222.0, False, None)]):
        mine = line(number, day=day, tipoff=tipoff)
        memory.second(mine, "A", other, near(mine, minutes), checked=checked)
        rows.append(clv_row(mine.fixture_id, date.fromisoformat(day), closing))
        if number in (0, 4):
            wanted.add(mine.fixture_id)
    found = pairs(read_seconds(memory.entries, NOW), read_closed(rows, NOW))
    assert {one.fixture_id for one in found} == wanted
    assert {(one.gap, one.close) for one in found} == {(1.5, 1.0), (3.0, 1.0)}


def test_a_pair_keeps_my_line_as_it_was_when_the_second_one_was_typed():
    memory, day = Memory(), "2027-01-20"
    mine = line(0, day=day, tipoff=TIP - timedelta(days=21), value=219.5)
    memory.second(mine, "A", 221.5, near(mine))
    found = pairs(read_seconds(memory.entries, NOW), read_closed([clv_row("bdl:0", date.fromisoformat(day), 2.0, value=220.5)], NOW))
    assert (found[0].gap, found[0].close) == (2.0, 3.0)


def test_stored_pairs_of_a_reading_stay_the_same():
    memory, found = Memory(), made_pairs(100, 0.9, noise=0.3)
    first = learn(found)
    memory.save(reading_changes({}, first), NOW)
    early = replace(found[0], key="early", close=-30.0, order=(-1,))
    after = learn([early, *found], memory.entries, NOW)["full"]
    assert after.t == first["full"].t and not after.fresh
    assert learn([early, *found])["full"].t != after.t


# --- Numbers for the page --------------------------------------------------------------------------------------


@pytest.mark.parametrize(("p", "odds"), [(0.5, 2.0), (0.54, 1.86), (0.511, 1.96), (0.6, 1.67)])
def test_the_lowest_odds_are_rounded_up(p, odds):
    assert real_chance.lowest_odds(p) == odds and p * odds >= 1 - 1e-12


def test_the_needed_move_gives_the_needed_chance():
    needed = real_chance.needed_move(1.85, VALUES[FULL])
    assert 0.5 + 0.022 * needed == pytest.approx(1 / 1.85)
    assert real_chance.needed_move(2.1, VALUES[FULL]) == 0
