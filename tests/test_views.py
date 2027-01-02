"""My own views: what counts, when it is locked, the two Brier scores, and the rule of the reading."""

from dataclasses import replace
from datetime import date, timedelta

import pytest
from bets_world import Bets, World, at

from nba_win_estimator import bets_store, closing_lines, market_store
from nba_win_estimator.app import coupons, portfolio, proposal, views
from nba_win_estimator.app.summary import Fixture
from nba_win_estimator.app.views import OFF, PUSH, RIGHT, WAITING, WRONG, ViewError
from nba_win_estimator.market_values import WINNER

DAY = "2027-01-10"
NOON, TIP = at(DAY), at(DAY, "19:00")


@pytest.fixture
def world() -> World:
    world = World()
    world.game(0, DAY, "19:00")
    return world


def _write(bets: Bets, when, *, number=0, day=DAY, market="full", side="OVER", line=220.5, percent=57, reason="form", **more):
    game = bets.world.scores.fixtures[bets.world.leg(number, day).fixture_id]
    change = views.change(bets.entries, game, day, market, side=side, line=None if market == WINNER else line, percent=percent, reason=reason, now=when, **more)
    if change:
        bets.save([change], when)
    return change


def _judged(bets: Bets, lines=None, market=()):
    return views.judge(views.read(bets.entries, bets.world.scores.fixtures), bets.world.scores, lines or {}, market)


# --- Writing --------------------------------------------------------------------------------------------------------


def test_every_change_is_a_revision_and_the_same_again_is_none(world):
    bets = Bets(world)
    _write(bets, NOON, line_chance=0.5, line_source="half")
    _write(bets, NOON + timedelta(hours=1), percent=61, note="  late scratch ")
    assert _write(bets, NOON + timedelta(hours=2), percent=61, note="late scratch") is None
    (view,) = views.read(bets.entries, world.scores.fixtures)
    assert (view.chance, view.revision, view.note, view.text) == (0.61, 2, "late scratch", "Full game: Over 220.5")
    assert [entry.body["chance"] for entry in bets.entries] == [0.57, 0.61]


def test_at_tipoff_a_view_is_locked(world):
    bets = Bets(world)
    _write(bets, TIP - timedelta(seconds=1))
    for moment in (TIP, TIP + timedelta(hours=1)):
        with pytest.raises(ViewError, match="locked"):
            _write(bets, moment, percent=80)
        with pytest.raises(ViewError, match="locked"):
            game = next(iter(world.scores.fixtures.values()))
            views.withdrawal(bets.entries, game, DAY, "full", moment)


def test_what_is_saved_after_the_real_start_does_not_count(world):
    bets = Bets(world)
    _write(bets, NOON, percent=57)
    _write(bets, TIP - timedelta(minutes=20), percent=90)
    world.game(0, DAY, "18:30")  # It began half an hour earlier than the schedule said.
    (view,) = views.read(bets.entries, world.scores.fixtures)
    assert view.chance == 0.57
    world.game(0, DAY, "11:00")
    assert views.read(bets.entries, world.scores.fixtures) == []


def test_wrong_fields_are_all_named(world):
    with pytest.raises(ViewError) as error:
        _write(Bets(world), NOON, side="", line=None, percent=None, reason=None)
    assert len(error.value.errors) == 4
    for percent in (0, 100):
        with pytest.raises(ViewError, match="1 to 99"):
            _write(Bets(world), NOON, percent=percent)


def test_a_pick_that_was_in_sight_once_stays_marked(world):
    bets = Bets(world)
    _write(bets, NOON, shown=True)
    _write(bets, NOON + timedelta(hours=1), percent=60, shown=False)
    assert views.read(bets.entries, world.scores.fixtures)[0].shown


def test_a_view_can_be_taken_back_and_written_again(world):
    bets = Bets(world)
    _write(bets, NOON)
    game = next(iter(world.scores.fixtures.values()))
    bets.save([views.withdrawal(bets.entries, game, DAY, "full", NOON)], NOON + timedelta(minutes=1))
    assert views.read(bets.entries, world.scores.fixtures) == []
    _write(bets, NOON + timedelta(minutes=2))
    assert views.read(bets.entries, world.scores.fixtures)[0].revision == 3


# --- Results --------------------------------------------------------------------------------------------------------


def test_results_of_every_market(world):
    bets = Bets(world)
    for market, side, line in (("full", "OVER", 220.5), ("q1_total", "UNDER", 55.0), ("q1_home", "OVER", 28.5), (WINNER, "AWAY", None)):
        _write(bets, NOON, market=market, side=side, line=line)
    assert {one.result for one in _judged(bets)} == {WAITING}
    world.game(0, DAY, "19:00", final=(120, 110), q1=(30, 25))
    assert {one.view.market: one.result for one in _judged(bets)} == {"full": RIGHT, "q1_total": PUSH, "q1_home": RIGHT, WINNER: WRONG}


def test_a_moved_and_a_postponed_game_do_not_count(world):
    world.game(1, DAY, "20:30")
    bets = Bets(world)
    _write(bets, NOON)
    _write(bets, NOON, number=1)
    world.game(0, DAY, "19:00", state="postponed")
    world.game(1, "2027-01-12", "19:00", final=(120, 110))
    assert [one.result for one in _judged(bets)] == [OFF, OFF]
    assert views.group(_judged(bets)) == views.Group()
    with pytest.raises(ViewError, match="postponed or moved"):
        _write(bets, NOON, percent=70)
    _write(bets, NOON, number=1, day="2027-01-12")  # The new date takes a view of its own.
    assert [one.result for one in _judged(bets)][-1] == RIGHT


def test_the_two_brier_scores(world):
    world.game(1, DAY, "20:30")
    bets = Bets(world)
    _write(bets, NOON, percent=60, line_chance=0.5)
    _write(bets, NOON, number=1, percent=70, line_chance=0.55, reason="absence")
    _write(bets, NOON, number=1, market=WINNER, side="HOME", percent=80, reason="absence")  # Without odds: nothing to compare with.
    world.game(0, DAY, "19:00", final=(120, 110))  # Over 220.5 right.
    world.game(1, DAY, "20:30", final=(100, 90))  # Over 220.5 wrong.
    found = views.group(_judged(bets))
    # Mine: (0.4^2 + 0.7^2) / 2 = 0.325. The line: (0.5^2 + 0.55^2) / 2 = 0.27625.
    assert (found.views, found.decided, found.right, found.compared) == (3, 3, 2, 2)
    assert found.mine == pytest.approx(0.325) and found.line == pytest.approx(0.27625) and found.expected == pytest.approx(0.7)
    assert [(name, group.views) for name, group in views.by_reason(_judged(bets))] == [("Absence", 2), ("Form", 1)]


def test_how_far_the_closing_line_moved(world):
    bets = Bets(world)
    _write(bets, NOON)
    _write(bets, NOON, market="q1_total", side="UNDER", line=55.5)
    _write(bets, NOON, market=WINNER, side="AWAY", line_chance=0.40)
    view = views.read(bets.entries, world.scores.fixtures)[0]
    key = market_store.game_key({"fixture_id": view.fixture_id, "game_date": DAY, "away_team_id": view.away, "home_team_id": view.home})
    close = market_store.Entry(1, market_store.CLOSE, f"{key}|winner|oddspapi", 1, TIP, {"line": None, "first": 2.0, "second": 2.0})
    lines = {(view.fixture_id, DAY, "full"): 223.0, (view.fixture_id, DAY, "q1_total"): 56.5}
    found = {one.view.market: one.moved for one in _judged(bets, lines, [close])}
    assert found == {"full": 2.5, "q1_total": -1.0, WINNER: pytest.approx(0.10)}
    group = views.group(_judged(bets, lines, [close]))
    assert (group.closed, group.toward, group.away, group.same) == (3, 2, 1, 0)
    assert views.closing_lines_of([{"fixture_id": "a", "game_date": DAY, "market": "Q1 home", "closing_line": "28.5"},
                                   {"fixture_id": "b", "game_date": DAY, "market": "Total", "closing_line": ""}]) == {("a", DAY, "q1_home"): 28.5}


# --- The reading ------------------------------------------------------------------------------------------------------


def _many(count: int, mine: float, *, dates: int = 100, right=lambda n: n % 10 < 8, line: float = 0.5) -> list[views.Judged]:
    found = []
    for number in range(count):
        day = date(2027, 1, 1) + timedelta(days=number * dates // count)
        view = views.View(f"g{number:04d}", day.isoformat(), "A", "B", "full", "OVER", 220.5, mine, "form", "", False, at(day.isoformat()), line, "half", NOON, 1)
        found.append(views.Judged(view, RIGHT if right(number) else WRONG))
    return found


def test_no_verdict_below_one_hundred_and_the_next_one_at_two_hundred():
    assert views.reading(_many(99, 0.8)).state == views.TOO_EARLY
    # 80% right with a chance of 80%: 0.16 on average against 0.25 of the line.
    first = views.reading(_many(100, 0.8))
    assert (first.state, first.read_at, first.mean) == (views.BETTER, 100, pytest.approx(-0.09)) and first.high < 0
    assert views.reading(_many(199, 0.8)).read_at == 100 and sorted(views.reading(_many(200, 0.8)).fresh) == [100, 200]
    assert "better than those of the line" in views.reading_text(first, 120) and "Too early" in views.reading_text(views.reading([]), 0)


def test_the_verdict_can_go_the_other_way_or_be_none():
    assert views.reading(_many(100, 0.7, right=lambda n: n % 10 < 3)).state == views.WORSE
    assert views.reading(_many(100, 0.52, right=lambda n: n % 2 == 0)).state == views.NO_DIFFERENCE
    assert views.reading(_many(100, 0.7, dates=19)).state == views.FEW_DATES


def test_the_interval_is_the_one_of_the_closing_line_readings():
    judged = _many(100, 0.8)
    ends = closing_lines.reading_interval([one.difference for one in judged], [date.fromisoformat(one.view.game_date) for one in judged])
    found = views.reading(judged)
    assert (found.low, found.high) == (ends["low"], ends["high"])


def test_a_stored_reading_keeps_its_views(world):
    bets = Bets(world)
    judged = _many(100, 0.8)
    bets.save(views.reading_changes(views.reading(judged)), NOON)
    late = replace(judged[0], view=replace(judged[0].view, fixture_id="late", tipoff=judged[0].view.tipoff - timedelta(days=1)), result=WRONG)
    again = views.reading([late, *judged], bets.entries)
    assert again.fresh == {} and again.mean == pytest.approx(-0.09) and again.read_at == 100
    # The readings of My bets do not see it, in this version and in older ones: theirs start with another name.
    assert all(key.startswith("view:") for key in bets_store.latest(bets.entries, bets_store.READING))


def test_only_views_with_a_chance_of_the_line_are_read():
    judged = [replace(one, view=replace(one.view, line_chance=None)) for one in _many(150, 0.7)]
    assert views.reading(judged).state == views.TOO_EARLY


# --- It touches nothing else ------------------------------------------------------------------------------------------


def test_views_change_no_proposal_account_or_coupon(world):
    bets = Bets(world)
    before = portfolio.read_account(bets.entries, world.scores), proposal.read_choices(bets.entries, date.fromisoformat(DAY))
    _write(bets, NOON)
    bets.save(views.reading_changes(views.reading(_many(100, 0.8))), NOON)
    after = portfolio.read_account(bets.entries, world.scores)
    assert portfolio.picture(after, date.fromisoformat(DAY), now=NOON) == portfolio.picture(before[0], date.fromisoformat(DAY), now=NOON) and coupons.read_coupons(bets.entries) == []
    assert proposal.read_choices(bets.entries, date.fromisoformat(DAY)) == before[1]


def test_what_one_tap_offers():
    game = Fixture("g", DAY, "PHI", "BOS", TIP)
    found = views.choices(game, {"full": 224.5, "q1_total": None, "q1_home": 28.5, "q1_away": None, WINNER: None})
    assert found == {"full|OVER": "Over 224.5", "full|UNDER": "Under 224.5", "winner|AWAY": "PHI wins", "winner|HOME": "BOS wins",
                     "q1_total|OVER": "Q1 over", "q1_total|UNDER": "Q1 under", "q1_home|OVER": "Q1 BOS over 28.5", "q1_home|UNDER": "Q1 BOS under 28.5"}
    started = replace(game, fixture_id="h", tipoff=NOON)
    assert views.open_games({"g": game, "h": started}, NOON) == {DAY: [game]}
