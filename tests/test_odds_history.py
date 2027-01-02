"""The reader of downloaded price histories and the gap rule on them, on made-up files."""

import random
from datetime import UTC, date, datetime, timedelta

import numpy as np
import odds_world as world
import pytest
from odds_world import FORTUNA, PINNACLE, START, before, line, rows

from nba_win_estimator import odds_history, odds_history_gap, odds_source
from nba_win_estimator.app import pinnacle as program
from nba_win_estimator.app.proposal import HIGHEST_ODDS
from nba_win_estimator.app.real_chance import EVEN, GROUP, Share, needs_check
from nba_win_estimator.app.summary import Line
from nba_win_estimator.line_value import LineValue, load
from nba_win_estimator.pregame import Quote

CUT = START.timestamp()
VALUES = load()
TEAM = VALUES["q1_team"]


def read(tmp_path, books, lines, game=None):
    root = world.write(tmp_path / "download", [game or world.game()], {"g1": books}, lines)
    return odds_history.read_history(root, odds_history.read_games(root)[0], odds_history.read_markets(root))


def ladder(tmp_path, *parts, market="q1_home", game=None):
    body = {key: value for part in parts for key, value in part.items()}
    values = [float(key[1:]) / 10 for key in body]
    found = read(tmp_path, {PINNACLE: body}, {market: values}, game)
    return found.books[PINNACLE].get(market)


def state(one, hours):
    quotes = one.quotes(np.asarray([CUT - hours * 3600]))
    return [(float(a), float(b), float(c)) for a, b, c, d in zip(quotes.lines, quotes.first[:, 0], quotes.second[:, 0],
                                                                quotes.open[:, 0], strict=True) if d]


# --- Reading ---------------------------------------------------------------------------------------------------


def test_a_price_holds_until_the_next_row_also_over_a_long_pause(tmp_path):
    one = ladder(tmp_path, line("q1_home", 28.5, rows((before(20), 1.9), (before(2), 1.8)), rows((before(20), 1.95))))
    assert state(one, 21) == []
    assert state(one, 20) == [(28.5, 1.9, 1.95)]
    assert state(one, 2.01) == [(28.5, 1.9, 1.95)]
    assert state(one, 2) == [(28.5, 1.8, 1.95)]
    assert state(one, 0) == [(28.5, 1.8, 1.95)]


def test_a_closed_line_cannot_be_bet_until_it_opens_again(tmp_path):
    one = ladder(tmp_path, line("q1_home", 28.5, rows((before(20), 1.9), (before(5), 1.9, False), (before(4), 1.7)),
                                rows((before(20), 1.9))))
    assert state(one, 5.01) and not state(one, 4.5) and state(one, 4) == [(28.5, 1.7, 1.9)]


def test_both_orders_of_time_give_the_same_ladder(tmp_path):
    same = before(3)
    over = rows((before(20), 1.9), (before(5), 1.85), (same, 1.8, False), (same, 1.75))
    under = rows((before(19), 1.9), (before(4), 1.95))
    first = ladder(tmp_path / "a", line("q1_home", 28.5, over, under))
    second = ladder(tmp_path / "b", line("q1_home", 28.5, over[::-1], under[::-1]))
    for hours in (19, 5, 4, 3, 1):
        assert state(first, hours) == state(second, hours)
    assert state(first, 1) == [(28.5, 1.75, 1.95)]  # Of two rows of one moment the later one counts.


def test_a_price_after_the_start_is_never_read(tmp_path):
    late = [(before(seconds=0), 3.0), (before(minutes=-5), 4.0)]
    one = ladder(tmp_path, line("q1_home", 28.5, rows((before(9), 1.9), *late), rows((before(9), 1.9), *late)),
                 line("q1_home", 29.5, rows(*late), rows(*late)))
    assert one.lines.tolist() == [28.5]
    assert one.moments.max() < CUT and one.closing(CUT).first.tolist() == [[1.9]]


def test_a_game_that_began_early_uses_the_real_start(tmp_path):
    early = START - timedelta(minutes=30)
    found = read(tmp_path, {PINNACLE: line("q1_home", 28.5, rows((before(9), 1.9), (before(minutes=20), 2.5)), rows((before(9), 1.9)))},
                 {"q1_home": [28.5]}, world.game(real=early))
    assert found.cut == early.timestamp()
    assert found.books[PINNACLE]["q1_home"].closing(found.cut).first.tolist() == [[1.9]]


def test_a_moved_start_counts_the_looks_from_the_new_start(tmp_path):
    later = START + timedelta(hours=2)
    found = read(tmp_path, {PINNACLE: line("q1_home", 28.5, rows((before(9), 1.9), (before(hours=-1), 1.7)), rows((before(9), 1.9)))},
                 {"q1_home": [28.5]}, world.game(start=later))
    quotes = found.books[PINNACLE]["q1_home"].quotes(np.asarray([found.cut - 3600, found.cut - 3 * 3600]))
    assert found.cut == later.timestamp() and quotes.first.tolist() == [[1.7, 1.9]]


def test_a_postponed_game_keeps_nothing_open_from_its_first_date(tmp_path):
    played = START + timedelta(days=20)
    found = read(tmp_path, {PINNACLE: line("q1_home", 28.5, rows((before(9), 1.9), (before(2), 1.9, False)), rows((before(9), 1.9)))},
                 {"q1_home": [28.5]}, world.game(start=played))
    one = found.books[PINNACLE]["q1_home"]
    assert found.game.day == date(2026, 11, 29)
    assert not one.quotes(found.cut - np.asarray(list(odds_history_gap.LOOKS.values()))).open.any()
    assert one.closing(found.cut) is None


def test_a_game_is_there_once_although_two_lists_name_it(tmp_path):
    root = world.write(tmp_path, [world.game(), world.game(), world.game("g2", START + timedelta(days=1))], {}, {"q1_home": [28.5]})
    assert [game.id for game in odds_history.read_games(root)] == ["g1", "g2"]
    assert odds_history.read_history(root, odds_history.read_games(root)[0], {}) is None


def test_a_line_that_never_had_two_sides_is_left_out(tmp_path):
    one = ladder(tmp_path, line("q1_home", 27.5, rows((before(9), 1.9)), None),
                 line("q1_home", 28.5, rows((before(9), 1.8)), rows((before(9), 2.0))))
    assert one.lines.tolist() == [28.5]


def test_unreadable_rows_and_prices_of_one_or_less_are_no_price(tmp_path):
    over = [*rows((before(9), 1.9)), ["not a time", 1.5, True, None], [before(8)], [before(7), None, True, None], *rows((before(6), 1.0), (before(5), 1.8))]
    one = ladder(tmp_path, line("q1_home", 28.5, over, rows((before(9), 1.9))))
    assert state(one, 8) and not state(one, 7) and not state(one, 6) and state(one, 5) == [(28.5, 1.8, 1.9)]


def test_lines_that_the_program_refuses_are_not_markets_here(tmp_path):
    root = world.write(tmp_path, [world.game()], {}, {"q1_home": [9.5, 28.5, 50.5], "full": [220.5], "q1_total": [20.5, 55.5]})
    kept = {(market, value) for market, value, *_ in odds_history.read_markets(root).values()}
    assert kept == {("q1_home", 28.5), ("full", 220.5), ("q1_total", 55.5)}


# --- Main line and close ---------------------------------------------------------------------------------------


def test_the_close_is_the_one_of_the_program(tmp_path):
    """Against ``odds_source.closes`` on many made-up histories, in the form of the live answer."""
    draw, seen = random.Random(3), 0
    for number in range(60):
        body, values = {}, draw.sample([27.5, 28.0, 28.5, 29.5, 30.5], draw.randint(1, 5))
        for value in values:
            over, under = (rows(*sorted(((before(seconds=draw.choice([draw.randint(1, 9000), draw.randint(1, 200)])),
                                          draw.randint(150, 260) / 100, draw.random() < 0.75) for _ in range(draw.randint(1, 6))),
                                        key=lambda row: row[0])) for _ in range(2))
            body |= line("q1_home", value, over, under)
        answer = {"bookmakers": {PINNACLE: {"markets": {key: {"outcomes": {name: {"players": {"0": [
            {"createdAt": row[0], "price": row[1], "active": row[2]} for row in side["0"]]}} for name, side in sides.items()}}
            for key, sides in body.items()}}}}
        root = world.write(tmp_path / str(number), [world.game()], {"g1": {PINNACLE: body}}, {"q1_home": values})
        expected = odds_source.closes(answer, PINNACLE, odds_history.read_markets(root), START)
        one = odds_history.read_history(root, odds_history.read_games(root)[0], odds_history.read_markets(root)).books[PINNACLE].get("q1_home")
        found = one and one.closing(CUT)
        assert (found is None) == (not expected)
        if expected:
            seen += 1
            places = np.flatnonzero(found.open[:, 0])
            close = expected[0]
            kept = {(float(found.lines[place]), float(found.first[place, 0]), float(found.second[place, 0])) for place in places}
            assert (close.line, close.first, close.second) in kept
            main = found.main[0]
            assert abs(found.first[main, 0] - found.second[main, 0]) == pytest.approx(abs(close.first - close.second))
    assert seen > 30


def test_the_main_line_is_the_open_one_with_the_closest_odds(tmp_path):
    one = ladder(tmp_path, line("q1_home", 27.5, rows((before(9), 1.7)), rows((before(9), 2.1))),
                 line("q1_home", 28.5, rows((before(9), 1.9), (before(3), 1.9, False)), rows((before(9), 1.9))),
                 line("q1_home", 29.5, rows((before(9), 2.0)), rows((before(9), 1.8))))
    quotes = one.quotes(np.asarray([CUT - 10 * 3600, CUT - 5 * 3600, CUT - 3600]))
    assert [None if place < 0 else float(quotes.lines[place]) for place in quotes.main] == [None, 28.5, 29.5]


def test_a_cached_game_is_the_same_and_never_inside_a_repository(tmp_path):
    root = world.write(tmp_path / "download", [world.game()], {"g1": {
        PINNACLE: line("q1_home", 28.5, rows((before(9), 1.9)), rows((before(9), 1.8)))}}, {"q1_home": [28.5]})
    assert odds_history.build_cache(root, tmp_path / "cache", workers=1) == (1, 1)
    path, = odds_history.cached(tmp_path / "cache")
    found = odds_history.read_cache(path)
    assert found.game == odds_history.read_games(root)[0] and state(found.books[PINNACLE]["q1_home"], 1) == [(28.5, 1.9, 1.8)]
    assert odds_history.cached(tmp_path / "cache", date(2026, 11, 10)) == []  # The NBA date is the 9th.
    with pytest.raises(ValueError, match="repository"):
        odds_history.build_cache(root, odds_history.Path(__file__).parent / "never", workers=1)


# --- The gap rule ----------------------------------------------------------------------------------------------


def mine_and_pinnacle(tmp_path, mine, theirs, market="q1_home"):
    lines = {market: sorted({float(key[1:]) / 10 for body in (mine, theirs) for key in body})}
    return read(tmp_path, {FORTUNA: mine, PINNACLE: theirs}, lines)


def at_looks(history, **rule):
    return odds_history_gap.bets_at_looks(
        odds_history_gap.view_of(history, FORTUNA, "q1_home", TEAM, odds_history_gap.look_moments(history)), **rule)


def any_time(history, **rule):
    return odds_history_gap.bet_any_time(odds_history_gap.view_all_the_time(history, FORTUNA, "q1_home", TEAM), **rule)


def even(market, value, odds, since=before(20), *more):
    return line(market, value, rows((since, odds), *more), rows((since, odds), *more))


def test_the_sums_are_those_of_the_program(tmp_path):
    """Gap, shown chance and the decision against ``app.pinnacle`` for random lines and odds."""
    draw, paid = random.Random(7), 0
    for number in range(150):
        market = draw.choice(list(world.TYPES))
        value, middle = VALUES[GROUP[market]], {"full": 224.5, "q1_total": 56.5}.get(market, 28.5)
        my_line, other = middle + draw.randint(-2, 2) / 2, middle + draw.randint(-6, 6) / 2
        odds = [draw.randint(178, 215) / 100 for _ in range(4)]
        history = mine_and_pinnacle(tmp_path / str(number), line(market, my_line, rows((before(20), odds[0])), rows((before(20), odds[1]))),
                                    line(market, other, rows((before(20), odds[2])), rows((before(20), odds[3]))), market)
        seen = odds_history_gap.compare(history.books[FORTUNA][market], history.books[PINNACLE][market], market, value,
                                        np.asarray([CUT - 3600]))
        ours = Line("g1", "2026-11-09", "MIA", "BOS", market, my_line, "OVER", "A", 1.85, None, START, START, START)
        theirs = program._compare(ours, START, tuple(odds[:2]), Quote(other, odds[2], odds[3]), START, value, together=True, checked=True)
        side = theirs.side or "OVER"
        assert seen.gap[0] == pytest.approx(theirs.gap) and seen.over[0] == (theirs.gap > 0)
        assert seen.near[0] == (theirs.verdict != program.FAR) and seen.large[0] == needs_check(market, theirs.gap)
        if theirs.verdict == program.USED:
            share = Share("q1", 0.5)
            assert seen.chance()[0] == pytest.approx(theirs.chance(side, share, value))
            row, = program.table([theirs], {"q1": share, "full": share}, {GROUP[market]: value}, lambda _: 1.0, HIGHEST_ODDS)
            assert bool(seen.pays()[0]) == (row.pays and bool(theirs.side))
            paid += row.pays
    assert paid > 5


def narrow(mine=1.95, other=27.0):
    """My line 28.5 at ``mine`` on both sides and Pinnacle even at ``other``: a gap of the difference, in favour of under."""
    return even("q1_home", 28.5, mine), even("q1_home", other, 1.95)


def test_a_bet_needs_a_large_enough_gap_and_a_very_large_one_is_left_out(tmp_path):
    looks = odds_history_gap.LOOKS
    found = {}
    for other in (28.0, 27.5, 27.0, 26.0):
        history = mine_and_pinnacle(tmp_path / str(other), *narrow(other=other))
        for large in (odds_history_gap.LEAVE_OUT, odds_history_gap.STAYS):
            found[other, large] = at_looks(history, large=large)
    left, stays = odds_history_gap.LEAVE_OUT, odds_history_gap.STAYS
    assert not found[28.0, left] and not found[28.0, stays]
    assert list(found[27.5, left]) == list(looks)  # 0.5 + 0.067 / 3 is above 1 / 1.95.
    assert not found[27.0, left] and list(found[27.0, stays]) == list(looks)  # 1.5 points ask for a second look.
    assert not found[26.0, left] and not found[26.0, stays]  # Farther than the reach of d.
    bet = odds_history_gap.first_bet(found[27.5, left])
    assert (bet.look, bet.over, bet.line, bet.odds) == ("12 h", False, 28.5, 1.95)
    assert bet.gap == pytest.approx(-1.0) and bet.chance == pytest.approx(0.5 + 0.067 / 3) and bet.p_pinnacle == pytest.approx(0.567)


def test_the_bet_takes_the_price_five_minutes_later_and_only_when_it_still_pays(tmp_path):
    def bets(name, *later):
        mine = line("q1_home", 28.5, rows((before(20), 1.95)), rows((before(20), 1.95), *later))
        history = mine_and_pinnacle(tmp_path / name, mine, even("q1_home", 27.5, 1.95))
        return at_looks(history)

    soon = before(hours=1, minutes=-4)  # Four minutes after the look one hour before.
    assert "1 h" in bets("same") and bets("better", (soon, 2.1))["1 h"].odds == 2.1
    assert bets("better2", (soon, 2.1))["1 h"].seen_odds == 1.95
    assert "1 h" not in bets("worse", (soon, 1.85)) and "1 h" not in bets("closed", (soon, 1.95, False))
    assert "1 h" in bets("too late", (before(hours=1, minutes=-6), 1.5))


def test_any_time_waits_for_the_gap_and_takes_five_minutes_too(tmp_path):
    appears = before(2)
    mine = even("q1_home", 28.5, 1.95)
    theirs = {**even("q1_home", 28.5, 1.95, before(20), (appears, 1.95, False)), **even("q1_home", 27.5, 1.95, appears)}
    history = mine_and_pinnacle(tmp_path / "a", mine, theirs)
    bet = any_time(history)
    assert bet.before == pytest.approx(7200, abs=1) and bet.look == odds_history_gap.ANY
    gone = even("q1_home", 28.5, 1.95, before(20), (before(hours=2, minutes=-3), 1.95, False))
    assert any_time(mine_and_pinnacle(tmp_path / "b", gone, theirs)) is None
    last = {**even("q1_home", 28.5, 1.95, before(20), (before(minutes=4), 1.95, False)), **even("q1_home", 27.5, 1.95, before(minutes=4))}
    assert any_time(mine_and_pinnacle(tmp_path / "c", mine, last)) is None


def test_any_time_is_an_upper_limit_for_the_looks(tmp_path):
    """The first try fails because my odds fall. Pinnacle moves on, the line pays again without a new start, and the looks bet."""
    fall = before(hours=7, minutes=-2)
    mine = even("q1_home", 28.5, 1.95, before(20), (fall, 1.91))
    theirs = {**even("q1_home", 28.5, 1.95, before(20), (before(7), 1.95, False)),
              **line("q1_home", 27.5, rows((before(7), 1.95), (fall, 2.05)), rows((before(7), 1.95), (fall, 1.85)))}
    history = mine_and_pinnacle(tmp_path, mine, theirs)
    assert list(at_looks(history)) == ["6 h", "3 h", "1 h", "15 min"]
    assert any_time(history).before == pytest.approx(7 * 3600 - 120, abs=1)


def test_a_large_gap_is_out_at_its_look_and_noted_later(tmp_path):
    theirs = {**even("q1_home", 26.5, 1.95, before(20), (before(8), 1.95, False)), **even("q1_home", 27.5, 1.95, before(8))}
    found = at_looks(mine_and_pinnacle(tmp_path, even("q1_home", 28.5, 1.95), theirs))
    assert list(found) == ["6 h", "3 h", "1 h", "15 min"] and found["6 h"].after_large
    assert not at_looks(mine_and_pinnacle(tmp_path / "b", *narrow(other=27.5)))["6 h"].after_large


def test_any_line_is_chosen_before_it_is_known_whether_it_stays_open(tmp_path):
    closes = (before(hours=12, minutes=-3), 1.935, False)
    theirs = even("q1_home", 27.0, 1.95)

    def first(name, *more):
        mine = {**even("q1_home", 28.0, 1.95), **line("q1_home", 28.5, rows((before(20), 2.04)), rows((before(20), 1.935), *more))}
        views = odds_history_gap.views_of_every_line(mine_and_pinnacle(tmp_path / name, mine, theirs), FORTUNA, "q1_home", TEAM)
        return odds_history_gap.bets_on_any_line(views)

    assert first("open")["12 h"].line == 28.5  # The larger gap of the two.
    found = first("closes", closes)
    assert "12 h" not in found and found["6 h"].line == 28.0


def test_nothing_is_compared_while_one_of_the_two_has_no_open_line(tmp_path):
    shut = even("q1_home", 27.5, 1.95, before(20), (before(7), 1.95, False))
    bets = at_looks(mine_and_pinnacle(tmp_path, even("q1_home", 28.5, 1.95), shut))
    assert list(bets) == ["12 h"]


def test_a_later_price_never_changes_an_earlier_choice(tmp_path):
    """Everything from five minutes after a look on is scrambled; the bet of that look stays."""
    plain = at_looks(mine_and_pinnacle(tmp_path / "a", *narrow(other=27.5)))
    wild = (before(hours=6, minutes=-5, seconds=-1), 1.2)
    mine, theirs = (even("q1_home", value, 1.95, before(20), wild) for value in (28.5, 27.5))
    changed = at_looks(mine_and_pinnacle(tmp_path / "b", mine, theirs))
    assert {look: plain[look] for look in ("12 h", "6 h")} == changed


def test_the_start_is_never_above_one_half(tmp_path):
    history = mine_and_pinnacle(tmp_path, line("q1_home", 28.5, rows((before(20), 1.5)), rows((before(20), 2.8))), even("q1_home", 30.0, 1.95))
    seen = odds_history_gap.compare(history.books[FORTUNA]["q1_home"], history.books[PINNACLE]["q1_home"], "q1_home",
                                    LineValue(TEAM.d, TEAM.reach), np.asarray([CUT - 60]))
    assert seen.p_mine[0] > 0.6 and seen.start[0] == (EVEN if seen.over[0] else pytest.approx(1 - seen.p_mine[0]))


def test_utc_is_what_the_files_hold():
    assert odds_history.side_of([["2026-11-10T00:30:00.000Z", 1.9, True, None]], 1e12).at[0] == datetime(2026, 11, 10, 0, 30, tzinfo=UTC).timestamp()
