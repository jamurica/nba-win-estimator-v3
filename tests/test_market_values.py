"""What is typed beside the lines: half points, odds, the winner, the handicap, the market line and their settlement."""

import sqlite3
from datetime import UTC, datetime, timedelta
from fractions import Fraction

import pytest

from nba_win_estimator import market_store as store
from nba_win_estimator import market_values as mv
from nba_win_estimator.market_store import Changed, MarketError

NOW = datetime(2026, 12, 30, 18, 0, tzinfo=UTC)
MINUTE = timedelta(minutes=1)
TIP = NOW + timedelta(hours=6)
GAME = {"fixture_id": "g1", "game_date": "2026-12-30", "away_team_id": "BOS", "home_team_id": "DEN",
        "tipoff_utc": TIP.isoformat()}


def saved(path, *steps):
    """Save each ``(minutes after NOW, make)`` in order, where ``make`` takes the entries so far."""
    for minutes, make in steps:
        change = make(store.read(path))
        store.save(path, [change] if change else [], now=NOW + minutes * MINUTE)
    return store.read(path)


def own(market, line, first=None, second=None):
    return lambda entries: mv.own_change(entries, GAME, market, line, first, second)


def other(market, line, mine, at=None, **more):
    return lambda entries: mv.other_change(entries, GAME, market, line, more.pop("books", 9), mine, at, **more)


@pytest.mark.parametrize(("typed", "becomes"), [
    ("221", "221.5"), ("221.0", "221.0"), ("221,0", "221.0"), ("221,5", "221.5"), ("-4", "-4.5"), ("−4", "-4.5"),
    ("+4", "+4.5"), ("-4.0", "-4.0"), ("0", "0.5"), ("", ""), (" 55 ", "55.5"), ("abc", "abc"), ("--4", "--4"),
    ("221.", "221."), (None, "")])
def test_a_whole_number_gets_half_a_point_unless_its_decimal_is_typed(typed, becomes):
    assert mv.half_point(typed) == becomes
    assert mv.half_point(becomes) == becomes  # A second look changes nothing.


def test_a_saved_line_is_shown_with_its_decimal_so_that_opening_a_page_changes_nothing():
    for line in (221.0, 221.5, -4.0, -4.5, 0.0):
        assert mv.typed_line(mv.half_point(mv.shown_line(line)), "Line") == line
    assert mv.shown_line(None) == "" and mv.typed_line("  ", "Line") is None
    for wrong in ("abc", "nan", "inf", "1e999"):
        with pytest.raises(MarketError, match="is not a number"):
            mv.typed_line(wrong, "Total")


def test_lines_and_odds_are_checked_before_anything_is_saved():
    with pytest.raises(ValueError):
        mv.own_change([], GAME, mv.FULL, 221.25, None, None)
    with pytest.raises(MarketError, match="handicap"):
        mv.own_change([], GAME, mv.HANDICAP, -61.0, None, None)
    with pytest.raises(MarketError, match="enter the line of these odds"):
        mv.own_change([], GAME, mv.FULL, None, 1.9, None)
    with pytest.raises(MarketError, match="over odds: decimal odds"):
        mv.own_change([], GAME, mv.FULL, 221.5, 1.0, None)
    one_sided = mv.own_change([], GAME, mv.FULL, 221.5, None, 1.92)
    assert (one_sided.body["first"], one_sided.body["second"]) == (None, 1.92)
    assert mv.own_change([], GAME, mv.WINNER, None, None, None) is None


@pytest.mark.parametrize(("first", "second", "asks"), [
    (2.0, 2.0, False), (2.02, 2.0, True), (1.85, 1.85, False), (1.74, 1.74, False), (1.73, 1.73, True), (1.9, None, False),
    (None, None, False)])
def test_a_pair_of_odds_outside_100_to_115_percent_asks_for_a_check(first, second, asks):
    assert bool(mv.odds_question(first, second)) == asks


def test_the_margin_is_removed_in_proportion():
    home, away = mv.fair_chances(1.50, 2.70)
    assert home == pytest.approx((1 / 1.5) / (1 / 1.5 + 1 / 2.7)) and home + away == pytest.approx(1)
    assert mv.fair_chances(1.5, None) is None


def test_the_line_keeps_its_time_when_only_the_odds_change(tmp_path):
    path = tmp_path / "m.sqlite3"
    entries = saved(path, (0, own(mv.FULL, 221.5)), (30, own(mv.FULL, 221.5, 1.9, 1.9)), (31, own(mv.FULL, 221.5, 1.9, 1.9)))
    found = mv.read_values(entries).own[mv.key(GAME, mv.FULL)]
    assert (found.line_at, found.first, found.revision) == (NOW, 1.9, 2)
    entries = saved(path, (40, own(mv.FULL, 222.5, 1.9, 1.9)), (50, own(mv.FULL, 221.5, 1.9, 1.9)))
    assert mv.read_values(entries).own[mv.key(GAME, mv.FULL)].line_at == NOW + 50 * MINUTE


@pytest.mark.parametrize(("market", "mine", "line", "side", "shown", "unchecked"), [
    (mv.FULL, 221.5, 223.0, "OVER", True, False), (mv.FULL, 221.5, 220.0, "UNDER", True, False),
    (mv.FULL, 221.5, 222.5, "OVER", False, False), (mv.FULL, 221.5, 224.5, "OVER", True, True),
    # The bookmaker asks the home team to give 3.5, the others 5.5: home is the better side here, and so on.
    (mv.HANDICAP, -3.5, -5.5, "HOME", True, False), (mv.HANDICAP, -5.5, -3.5, "AWAY", True, False),
    (mv.HANDICAP, 4.5, 2.5, "HOME", True, False), (mv.HANDICAP, 1.5, -1.5, "HOME", True, True)])
def test_the_radar_names_the_side_and_asks_for_a_check_from_three_points(tmp_path, market, mine, line, side, shown, unchecked):
    path = tmp_path / "m.sqlite3"
    entries = saved(path, (0, own(market, mine)), (0, other(market, line, mine)))
    values = mv.read_values(entries)
    gap = mv.gap_of(values.own[mv.key(GAME, market)], values.other[mv.key(GAME, market)])
    assert (gap.side, gap.shown, gap.unchecked) == (side, shown, unchecked)


def test_two_lines_count_only_when_typed_or_confirmed_within_ten_minutes(tmp_path):
    path = tmp_path / "m.sqlite3"

    def gap(entries):
        values = mv.read_values(entries)
        return mv.gap_of(values.own[mv.key(GAME, mv.FULL)], values.other.get(mv.key(GAME, mv.FULL)))

    assert gap(saved(path, (0, own(mv.FULL, 221.5)), (10, other(mv.FULL, 224.5, 221.5)))).together
    late = saved(path, (11, other(mv.FULL, 225.5, 221.5)))
    assert not gap(late).together
    # The same two lines again are no new entry; the button "both are current" is one, and it counts as a check too.
    assert mv.other_change(late, GAME, mv.FULL, 225.5, 9, 221.5, None) is None
    at = NOW + 40 * MINUTE
    both = saved(path, (40, other(mv.FULL, 225.5, 221.5, at, now=at, checked=True)))
    assert gap(both).together and not gap(both).unchecked
    # A new line of mine makes the confirmation void.
    assert not gap(saved(path, (55, own(mv.FULL, 220.5)))).together
    assert gap(saved(path, (56, other(mv.FULL, None, 220.5)))) is None


def test_another_number_of_bookmakers_keeps_the_confirmation_and_the_check(tmp_path):
    later = NOW + 180 * MINUTE
    entries = saved(tmp_path / "a.sqlite3", (0, own(mv.FULL, 221.5)),
                    (180, other(mv.FULL, 225.5, 221.5, later, now=later, checked=True)), (215, other(mv.FULL, 225.5, 221.5, books=11)))
    found = mv.read_values(entries)
    gap = mv.gap_of(found.own[mv.key(GAME, mv.FULL)], found.other[mv.key(GAME, mv.FULL)])
    assert gap.books == 11 and gap.together and gap.checked
    moved = mv.other_change(entries, GAME, mv.FULL, 226.5, 11, 221.5, None)  # Another line needs a new look.
    assert not moved.body["checked"] and "at_utc" not in moved.body and moved.body["own_at_utc"] is None
    apart = saved(tmp_path / "b.sqlite3", (0, own(mv.FULL, 221.5)), (180, other(mv.FULL, 225.5, 221.5)))
    change = mv.other_change(apart, GAME, mv.FULL, 225.5, 9, 221.5, None, checked=True)  # The check alone confirms no time.
    assert change.body["checked"] and "at_utc" not in change.body and change.body["own_at_utc"] is None


@pytest.mark.parametrize("market", [mv.FULL, mv.HANDICAP, mv.WINNER])
def test_settlement_agrees_with_a_separate_count(market):
    """Counted here in halves of a point with whole numbers, not with the formula of the module."""
    for home, away in ((110, 104), (104, 110), (131, 128), (98, 97), (120, 101)):
        for halves in range(-14, 15) if market == mv.HANDICAP else range(2 * (home + away) - 4, 2 * (home + away) + 5):
            line = halves / 2
            for side in mv.SIDES[market]:
                if market == mv.WINNER:
                    won = {"HOME": home > away, "AWAY": away > home}[side]
                    even = False
                elif market == mv.HANDICAP:
                    # The home team gets the handicap; the away team gets the opposite one.
                    mine, theirs = (home, away) if side == "HOME" else (away, home)
                    given = Fraction(halves, 2) if side == "HOME" else -Fraction(halves, 2)
                    won, even = mine + given > theirs, mine + given == theirs
                else:
                    won = home + away > line if side == "OVER" else home + away < line
                    even = 2 * (home + away) == halves
                expected = mv.PUSH if even else mv.WIN if won else mv.LOSS
                assert mv.settle(market, side, line, home, away) == expected, (market, side, line, home, away)


def test_money_and_the_movement_of_the_closing_line():
    assert [mv.profit(result, 2.5) for result in (mv.WIN, mv.LOSS, mv.PUSH)] == [1.5, -1.0, 0.0]
    assert mv.expected(0.5, 1.9) == pytest.approx(-0.05)
    assert mv.movement(mv.FULL, "OVER", 221.5, 224.0) == 2.5 and mv.movement(mv.FULL, "UNDER", 221.5, 224.0) == -2.5
    # I got home -3.5 and it closed at -5.5: two points better than the close.
    assert mv.movement(mv.HANDICAP, "HOME", -3.5, -5.5) == 2.0 and mv.movement(mv.HANDICAP, "AWAY", -3.5, -5.5) == -2.0


def test_closing_values_keep_their_window_and_a_typed_one_wins(tmp_path):
    path = tmp_path / "m.sqlite3"
    make = lambda moment, first, second: lambda entries: mv.closing_change(  # noqa: E731
        entries, GAME, mv.WINNER, first=first, second=second, now=moment)
    with pytest.raises(MarketError, match="from tipoff"):
        make(NOW, 1.5, 2.6)([])
    with pytest.raises(MarketError, match="up to 7 days"):
        make(TIP + timedelta(days=7, minutes=1), 1.5, 2.6)([])
    with pytest.raises(MarketError, match="both teams"):
        make(TIP, 1.5, None)([])
    source = store.Change(store.CLOSE, f"{mv.key(GAME, mv.WINNER)}|oddspapi",
                          {"line": None, "first": 1.55, "second": 2.5, "source": "oddspapi", "bookmaker": "x"})
    mine = store.Change(store.CLOSE, f"{mv.key(GAME, mv.WINNER)}|own:sts-pl", {**source.body, "first": 9.0})
    store.save(path, [source, mine], now=TIP + MINUTE)
    assert mv.closings(store.read(path), GAME, mv.WINNER).first == 1.55
    store.save(path, [make(TIP + 2 * MINUTE, 1.6, 2.4)(store.read(path))], now=TIP + 2 * MINUTE)
    typed = mv.closings(store.read(path), GAME, mv.WINNER)
    assert (typed.first, typed.source) == (1.6, "manual")
    store.save(path, [make(TIP + 3 * MINUTE, None, None)(store.read(path))], now=TIP + 3 * MINUTE)
    assert mv.closings(store.read(path), GAME, mv.WINNER).first == 1.55


def test_the_file_is_append_only_refuses_two_tabs_and_can_be_copied(tmp_path):
    path = store.store_path(tmp_path)
    assert store.read(path) == () and not path.exists()  # Looking creates nothing.
    entries = saved(path, (0, own(mv.FULL, 221.5)))
    first, second = own(mv.FULL, 222.5)(entries), own(mv.FULL, 223.5)(entries)
    store.save(path, [first], now=NOW)
    with pytest.raises(Changed):
        store.save(path, [second], now=NOW)
    assert store.save(path, [first], now=NOW) == ()  # The same value from the other tab is no conflict.
    with sqlite3.connect(path) as connection:
        for command in ("UPDATE entries SET body = '{}'", "DELETE FROM entries"):
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                connection.execute(command)
    connection.close()
    copy = tmp_path / "copy.sqlite3"
    store.backup(path, copy)
    assert store.read(copy) == store.read(path) and len(store.read(path)) == 2
    with sqlite3.connect(copy) as connection:
        connection.execute("PRAGMA user_version = 99")
    connection.close()
    with pytest.raises(MarketError, match="newer version"):
        store.read(copy)
    assert store.read_or_empty(copy) == ()
    path.write_bytes(b"not a database" * 100)
    with pytest.raises(MarketError, match="could not be used"):
        store.read(path)
