"""Real coupons: what may be typed, their marks and their settlement from the accepted scores or by hand."""

from dataclasses import replace
from datetime import date, timedelta

import pytest
from bets_world import Bets, World, at, later

from nba_win_estimator.app import coupons
from nba_win_estimator.app.coupons import (
    ASK,
    CANCELLED,
    LOST,
    OPEN,
    POSTPONED,
    REFUNDED,
    WON,
    CouponError,
    make_coupon,
)

DAY = "2027-01-10"
NOON = at(DAY)


@pytest.fixture
def world() -> World:
    world = World()
    for number, clock in enumerate(("19:00", "20:30", "22:00")):
        world.game(number, DAY, clock)
    return world


def settled(bets: Bets, key: str = "c"):
    return next(one for one in coupons.settle_all(bets.entries, bets.world.scores) if one.coupon.key == key)


# --- Typing ----------------------------------------------------------------------------------------------------


def test_real_odds_come_from_the_payout_with_and_without_tax(world):
    taxed = make_coupon("c", [world.leg(0, DAY)], 10, 16.28, NOON, estimated=False, scores=world.scores, now=NOON)
    plain = make_coupon("d", [world.leg(0, DAY)], 10, 18.50, NOON, estimated=False, scores=world.scores, now=NOON)
    assert (taxed.stake, taxed.payout) == (1000, 1628)
    assert taxed.odds == pytest.approx(1.628) and plain.odds == pytest.approx(1.85)


def test_everything_wrong_with_a_coupon_is_said_at_once(world):
    leg = world.leg(0, DAY)
    with pytest.raises(CouponError) as error:
        make_coupon("c", [leg, world.leg(0, DAY, "q1_total", line=55.5)], 10, 10, later(NOON, hours=1), estimated=False,
                    scores=world.scores, now=NOON)
    text = str(error.value)
    assert "Two bets from one game" in text and "higher than the stake" in text and "in the future" in text


@pytest.mark.parametrize(("change", "message"), [
    ({"fixture_id": "bdl:77"}, "game from the list"), ({"game_date": "2027-01-11"}, "game from the list"),
    ({"home": "LAL"}, "game from the list"), ({"line": 220.3}, "multiple of 0.5"), ({"line": None}, "line"),
    ({"side": "BOTH"}, "Over or Under"), ({"market": "moneyline"}, "market"),
    ({"market": "winner"}, "team that wins")])
def test_an_unknown_game_market_side_or_line_is_refused(world, change, message):
    from dataclasses import replace

    with pytest.raises(CouponError, match=message):
        make_coupon("c", [replace(world.leg(0, DAY), **change)], 10, 18.5, NOON, estimated=False, scores=world.scores, now=NOON)


@pytest.mark.parametrize(("stake", "payout"), [(0, 5), (-1, 5), (None, 5), (5, None), (5, 5), (5, 4.99), (float("nan"), 5)])
def test_a_payout_not_above_the_stake_or_a_missing_amount_is_refused(world, stake, payout):
    with pytest.raises(CouponError):
        make_coupon("c", [world.leg(0, DAY)], stake, payout, NOON, estimated=False, scores=world.scores, now=NOON)


def test_three_bets_are_refused(world):
    with pytest.raises(CouponError, match="one bet, or two"):
        make_coupon("c", [world.leg(number, DAY) for number in range(3)], 5, 50, NOON, estimated=False, scores=world.scores,
                    now=NOON)


def test_the_same_coupon_typed_twice_is_noticed(world):
    bets = Bets(world)
    first = bets.coupon("c", [world.leg(0, DAY)], placed=NOON)
    again = make_coupon("d", [world.leg(0, DAY)], 10, 18.5, NOON, estimated=False, scores=world.scores, now=NOON)
    other = make_coupon("e", [world.leg(0, DAY)], 11, 18.5, NOON, estimated=False, scores=world.scores, now=NOON)
    saved = coupons.read_coupons(bets.entries)
    assert coupons.twins(again, saved) and not coupons.twins(other, saved) and not coupons.twins(first, saved)


# --- Times -----------------------------------------------------------------------------------------------------


def test_the_placing_time_is_now_before_the_first_tipoff_and_an_estimate_after_it(world):
    night, first = date(2027, 1, 10), [world.leg(0, DAY)]
    assert coupons.default_placed(night, first, world.scores, NOON) == (NOON, False)
    estimate = (at(DAY, "18:59"), True)
    assert coupons.default_placed(night, first, world.scores, at(DAY, "19:00")) == estimate
    assert coupons.default_placed(night, first, world.scores, at("2027-01-20")) == estimate
    # Until a game is chosen a past night has an estimate, and tonight has none.
    assert coupons.default_placed(night, [], world.scores, at("2027-01-20")) == estimate
    assert coupons.default_placed(night, [], world.scores, at(DAY, "20:00")) == (at(DAY, "20:00"), False)


def test_a_coupon_on_a_later_game_is_placed_now_although_the_night_has_begun(world):
    evening = at(DAY, "20:30")  # Game 0 began at 19:00, game 2 begins at 22:00.
    leg = replace(world.leg(2, DAY), tipoff=at(DAY, "22:00"))
    assert coupons.default_placed(date(2027, 1, 10), [leg], world.scores, evening) == (evening, False)
    both = [leg, replace(world.leg(0, DAY), tipoff=at(DAY, "19:00"))]
    assert coupons.default_placed(date(2027, 1, 10), both, world.scores, evening) == (at(DAY, "18:59"), True)


def test_a_double_over_two_nights_is_placed_before_its_first_game(world):
    """Also when the bet typed first is on the later night."""
    world.game(8, "2027-01-08", "20:00", final=(100, 90))
    legs = [replace(world.leg(0, DAY), tipoff=at(DAY, "19:00")), replace(world.leg(8, "2027-01-08"), tipoff=at("2027-01-08", "20:00"))]
    assert coupons.default_placed(date(2027, 1, 10), legs, world.scores, at("2027-01-20")) == (at("2027-01-08", "19:59"), True)


def test_the_marks_of_a_late_a_forgotten_and_a_corrected_coupon(world):
    bets = Bets(world)
    bets.coupon("early", [world.leg(0, DAY)], placed=NOON)
    bets.coupon("late", [world.leg(0, DAY)], 11, placed=at(DAY, "18:00"), now=at(DAY, "19:30"))
    bets.coupon("old", [world.leg(0, DAY)], 12, placed=at(DAY, "18:59"), now=at("2027-01-12"), estimated=True)
    marks = {one.key: one.marks for one in coupons.read_coupons(bets.entries)}
    assert marks == {"early": (), "late": ("typed after tipoff",), "old": ("added later", "placing time estimated")}
    from nba_win_estimator.bets_store import COUPON, Change

    early = next(one for one in coupons.read_coupons(bets.entries) if one.key == "early")
    bets.save([Change(COUPON, "early", early.body(), 1)], at(DAY, "23:00"))
    early = next(one for one in coupons.read_coupons(bets.entries) if one.key == "early")
    assert early.marks == ("corrected after tipoff",) and early.entered_at == NOON


def test_a_coupon_belongs_to_the_nba_date_not_to_the_polish_one(world):
    """A game that starts at 22:00 in New York is on the next calendar day in Poland."""
    bets = Bets(world)
    made = bets.coupon("c", [world.leg(2, DAY)], placed=at(DAY, "21:00"))
    assert made.night == date(2027, 1, 10)
    assert not settled(bets).coupon.late
    bets.coupon("after", [world.leg(2, DAY)], 11, placed=at(DAY, "21:00"), now=at("2027-01-11", "00:30"))
    assert settled(bets, "after").coupon.late


# --- Settling --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("market", "side", "line", "state"), [
    ("full", "OVER", 220.5, WON), ("full", "UNDER", 220.5, LOST), ("full", "OVER", 221, REFUNDED), ("full", "UNDER", 221, REFUNDED),
    ("full", "OVER", 221.5, LOST), ("q1_total", "UNDER", 55.5, WON), ("q1_home", "OVER", 30.5, LOST), ("q1_home", "OVER", 29.5, WON),
    ("q1_away", "UNDER", 25, REFUNDED), ("q1_away", "UNDER", 25.5, WON)])
def test_a_single_is_settled_by_the_line_on_the_coupon(world, market, side, line, state):
    world.game(0, DAY, final=(111, 110), q1=(30, 25))
    bets = Bets(world)
    bets.coupon("c", [world.leg(0, DAY, market, side, line)], placed=NOON)
    one = settled(bets)
    assert (one.result.state, one.result.on, one.result.by_hand) == (state, date(2027, 1, 10), False)
    assert one.profit == {WON: 850, LOST: -1000, REFUNDED: 0}[state]


def test_a_double_needs_both_bets_and_is_lost_by_the_first_lost_one(world):
    bets = Bets(world)
    bets.coupon("c", [world.leg(0, DAY), world.leg(1, DAY)], 10, 34, placed=NOON)
    assert settled(bets).result.state == OPEN
    world.game(0, DAY, final=(120, 110))
    assert settled(bets).result.state == OPEN
    world.game(1, DAY, "20:30", final=(120, 110))
    assert settled(bets).result.state == WON and settled(bets).profit == 2400
    world.game(1, DAY, "20:30")
    world.game(0, DAY, final=(100, 110))
    lost = settled(bets)
    assert (lost.result.state, lost.profit) == (LOST, -1000)  # The other game is not finished.
    assert lost.result.at == at(DAY, "21:00")


def test_a_double_with_a_lost_bet_is_lost_even_when_the_other_game_is_postponed(world):
    bets = Bets(world)
    bets.coupon("c", [world.leg(0, DAY), world.leg(1, DAY)], 10, 34, placed=NOON)
    world.game(0, DAY, final=(100, 110))
    world.game(1, DAY, "20:30", state="postponed")
    assert settled(bets).result.state == LOST


@pytest.mark.parametrize("second", ["push", "cancelled"])
def test_a_push_or_a_cancelled_game_in_a_double_asks_for_the_paid_amount(world, second):
    bets = Bets(world)
    bets.coupon("c", [world.leg(0, DAY), world.leg(1, DAY, line=220)], 10, 34, placed=NOON)
    if second == "push":
        world.game(1, DAY, "20:30", final=(110, 110))
    else:
        world.game(1, DAY, "20:30", state="canceled")
    assert settled(bets).result.state == OPEN  # The first game can still lose it.
    world.game(0, DAY, final=(120, 110))
    waiting = settled(bets)
    assert waiting.result.state == ASK and not waiting.done and waiting.profit == 0
    bets.result("c", coupons.OTHER, DAY, at("2027-01-11"), 18.5)
    assert (settled(bets).result.state, settled(bets).profit) == (WON, 850)
    world.game(0, DAY, final=(100, 110))
    bets.withdraw("c", at("2027-01-11"))
    assert settled(bets).result.state == LOST


def test_a_double_without_any_decided_bet_gives_the_stake_back(world):
    bets = Bets(world)
    bets.coupon("c", [world.leg(0, DAY, line=220), world.leg(1, DAY)], 10, 34, placed=NOON)
    world.game(0, DAY, final=(110, 110))
    world.game(1, DAY, "20:30", state="canceled")
    assert (settled(bets).result.state, settled(bets).profit) == (REFUNDED, 0)


def test_a_cancelled_game_refunds_a_single_and_a_postponed_one_stays_open(world):
    bets = Bets(world)
    bets.coupon("c", [world.leg(0, DAY)], placed=NOON)
    world.game(0, DAY, state="canceled")
    assert settled(bets).result.legs[0].state == CANCELLED and settled(bets).result.state == REFUNDED
    world.game(0, DAY, state="postponed")
    assert settled(bets).result.state == POSTPONED and not settled(bets).done


def test_a_game_moved_to_another_date_does_not_settle_the_coupon_with_its_later_score(world):
    bets = Bets(world)
    bets.coupon("c", [world.leg(0, DAY)], placed=NOON)
    world.game(0, "2027-02-01", final=(130, 120))
    assert settled(bets).result.state == POSTPONED and "by hand" in settled(bets).result.note
    bets.result("c", REFUNDED, "2027-01-12", at("2027-01-12"))
    assert settled(bets).result.on == date(2027, 1, 12)


def test_an_old_q1_bet_without_a_stored_q1_score_stays_open_and_says_why(world):
    bets = Bets(world)
    bets.coupon("c", [world.leg(0, DAY, "q1_total", line=55.5)], placed=NOON)
    world.game(0, DAY, final=(120, 110))
    assert settled(bets).result.state == OPEN and "no accepted Q1 score" in settled(bets).result.note


def test_a_corrected_score_changes_an_automatic_result_but_not_one_set_by_hand(world):
    bets = Bets(world)
    bets.coupon("auto", [world.leg(0, DAY)], placed=NOON)
    bets.coupon("hand", [world.leg(0, DAY)], 20, 37, placed=NOON)
    world.game(0, DAY, final=(120, 110))
    bets.result("hand", WON, DAY, at("2027-01-11"))
    world.game(0, DAY, final=(110, 110))
    assert settled(bets, "auto").result.state == LOST
    hand = settled(bets, "hand")
    assert hand.result.state == WON and hand.result.by_hand and hand.result.automatic.state == LOST
    bets.withdraw("hand", at("2027-01-12"))
    assert settled(bets, "hand").result.state == LOST and not settled(bets, "hand").result.by_hand


@pytest.mark.parametrize(("result", "on", "paid", "message"), [
    ("Maybe", DAY, None, "Choose"), (coupons.OTHER, DAY, None, "amount"), (coupons.OTHER, DAY, -1, "amount"),
    (WON, "2027-01-13", None, "future"), (WON, "2027-01-09", None, "before the coupon")])
def test_a_wrong_result_by_hand_is_refused(world, result, on, paid, message):
    bets = Bets(world)
    bets.coupon("c", [world.leg(0, DAY)], placed=NOON)
    with pytest.raises(CouponError, match=message):
        bets.result("c", result, on, at("2027-01-12"), paid)


def test_a_paid_amount_below_the_stake_is_a_loss_of_the_difference(world):
    bets = Bets(world)
    bets.coupon("c", [world.leg(0, DAY)], placed=NOON)
    bets.result("c", coupons.OTHER, DAY, at(DAY, "20:00"), 6)
    one = settled(bets)
    assert (one.result.state, one.profit, one.result.at) == (LOST, -400, at(DAY, "20:00"))


def test_a_result_belongs_to_the_date_of_the_game_that_decided_it(world):
    world.game(5, "2027-01-11")
    bets = Bets(world)
    bets.coupon("c", [world.leg(0, DAY), world.leg(5, "2027-01-11")], 10, 34, placed=NOON)
    world.game(0, DAY, final=(120, 110))
    world.game(5, "2027-01-11", final=(120, 110))
    one = settled(bets)
    assert one.result.on == date(2027, 1, 11) and one.coupon.night == date(2027, 1, 10)
    assert one.as_of(date(2027, 1, 10)).result.state == OPEN
    assert one.as_of(date(2027, 1, 11)).result.state == WON


def test_a_result_for_equal_lines_is_the_one_of_the_summary_page(world):
    """The same rule as the two journals: every half point around the total."""
    from nba_win_estimator.v41_market import _outcome

    world.game(0, DAY, final=(111, 110), q1=(30, 25))
    for half in range(-6, 7):
        for side in coupons.SIDES:
            line = 221 + half / 2
            leg = world.leg(0, DAY, "full", side, line)
            state = coupons.leg_result(leg, world.scores).state
            assert state == {"WIN": WON, "LOSS": LOST, "PUSH": coupons.PUSH}[_outcome(221, line, side, 1.85)[0]]


def test_the_game_time_is_short_enough_for_a_result_known_the_same_night():
    assert coupons.GAME_TIME <= timedelta(hours=2)


# --- After the independent review ------------------------------------------------------------------------------


def test_a_result_by_hand_keeps_its_choice_its_amount_and_its_moment(world):
    bets = Bets(world)
    bets.coupon("c", [world.leg(0, DAY)], placed=NOON)
    bets.result("c", coupons.OTHER, "2027-01-12", at("2027-01-12", "10:00"), 14.5)
    one = settled(bets)
    assert (one.result.chosen, one.result.paid, one.result.at) == (coupons.OTHER, 1450, at("2027-01-12", "10:00"))
    later = at("2027-01-12", "18:00")
    again = coupons.result_body(one.coupon, coupons.OTHER, one.result.on, later, 14.5, one.manual)
    assert again == one.manual  # Nothing to save.
    more = coupons.result_body(one.coupon, coupons.OTHER, one.result.on, later, 15, one.manual)
    assert (more["paid"], more["at_utc"]) == (1500, one.manual["at_utc"])
    moved = coupons.result_body(one.coupon, coupons.OTHER, date(2027, 1, 11), later, 15, one.manual)
    assert moved["at_utc"] != one.manual["at_utc"]
    bets.withdraw("c", later)
    assert settled(bets).result.chosen == ""
    fresh = coupons.result_body(one.coupon, "Won", date(2027, 1, 12), later, None, settled(bets).manual)
    assert fresh["at_utc"] == coupons.bets_store.text(later)


def test_the_date_offered_for_a_result_by_hand(world):
    bets, today = Bets(world), date(2027, 1, 14)
    bets.coupon("open", [world.leg(0, DAY)], placed=NOON)
    assert coupons.result_day(settled(bets, "open"), today) == date(2027, 1, 10)
    world.game(0, DAY, state="postponed")
    assert coupons.result_day(settled(bets, "open"), today) == today  # The bookmaker settles it now, not back then.
    bets.result("open", "Refunded", "2027-01-12", at("2027-01-12"))
    assert coupons.result_day(settled(bets, "open"), today) == date(2027, 1, 12)


def test_no_result_counts_from_before_the_coupon_was_placed(world):
    world.game(0, DAY, final=(120, 110))
    bets, late = Bets(world), at("2027-01-11", "01:30")
    bets.coupon("c", [world.leg(0, DAY)], placed=late)
    one = settled(bets).result
    assert (one.state, one.at, one.on) == ("Won", late, date(2027, 1, 11))
    assert coupons.result_moment(settled(bets).coupon, date(2027, 1, 10), at("2027-01-12")) == late


def test_the_game_of_a_saved_coupon_is_accepted_when_the_exports_have_moved_it(world):
    bets = Bets(world)
    made = bets.coupon("c", [world.leg(0, DAY)], placed=NOON)
    world.game(0, "2027-01-15")
    now = at("2027-01-11")
    with pytest.raises(coupons.CouponError, match="choose a game"):
        make_coupon("c", made.legs, 12, 20, NOON, estimated=False, scores=world.scores, now=now)
    again = make_coupon("c", made.legs, 12, 20, NOON, estimated=False, scores=world.scores, now=now, saved=made.legs)
    assert again.stake == 1200 and again.legs == made.legs
    other = [replace(made.legs[0], fixture_id="bdl:77")]
    with pytest.raises(coupons.CouponError, match="choose a game"):
        make_coupon("c", other, 12, 20, NOON, estimated=False, scores=world.scores, now=now, saved=made.legs)


# --- The winner --------------------------------------------------------------------------------------------------


def winner(world, number: int, side: str):
    return replace(world.leg(number, DAY), market="winner", side=side, line=0.5)


@pytest.mark.parametrize(("away", "home"), [(101, 99), (99, 101), (120, 119), (88, 131)])
def test_a_winner_bet_follows_the_final_score_with_overtime(world, away, home):
    """The stored final holds overtime, whatever the score was after four quarters."""
    bets = Bets(world)
    bets.coupon("away", [winner(world, 0, "AWAY")], 10, 25, placed=NOON)
    bets.coupon("home", [winner(world, 0, "HOME")], 10, 15, placed=NOON)
    assert settled(bets, "away").result.state == OPEN
    world.game(0, DAY, "19:00", state="final", final=(home, away))
    won, lost = ("away", "home") if away > home else ("home", "away")
    assert settled(bets, won).result.state == WON and settled(bets, won).profit == {"away": 1500, "home": 500}[won]
    assert settled(bets, lost).result.state == LOST and settled(bets, lost).profit == -1000


def test_a_winner_bet_on_a_postponed_game_waits_for_me_and_a_corrected_score_counts(world):
    bets = Bets(world)
    bets.coupon("c", [winner(world, 0, "HOME")], 10, 25, placed=NOON)
    world.game(0, DAY, "19:00", state="postponed")
    assert settled(bets).result.state == POSTPONED
    world.game(0, DAY, "19:00", state="final", final=(100, 110))
    assert settled(bets).result.state == LOST
    world.game(0, DAY, "19:00", state="final", final=(112, 110))
    assert settled(bets).result.state == WON


def test_a_double_with_a_winner_needs_both_and_counts_as_a_test(world):
    bets = Bets(world)
    made = bets.coupon("c", [winner(world, 0, "HOME"), world.leg(1, DAY, line=200.5)], 10, 40, placed=NOON)
    assert made.winner and made.double and made.legs[0].pick.startswith("Winner: ")
    world.game(0, DAY, "19:00", state="final", final=(112, 100))
    assert settled(bets).result.state == OPEN
    world.game(1, DAY, "20:30", state="final", final=(112, 100))
    assert settled(bets).result.state == WON
    with pytest.raises(CouponError, match="Two bets from one game"):
        make_coupon("d", [winner(world, 2, "HOME"), world.leg(2, DAY)], 10, 40, NOON, estimated=False, scores=world.scores, now=NOON)


def test_an_older_version_reads_a_winner_bet_as_an_open_total(world):
    """What v5.6.0 looks at: the old fields hold a known market and a game that no export has, and the pick is beside them."""
    body = Bets(world).coupon("c", [winner(world, 0, "AWAY")], 10, 25, placed=NOON).body()["legs"][0]
    assert (body["market"], body["side"], body["line"], body["fixture_id"]) == ("full", "OVER", 0.5, f"winner:{world.leg(0, DAY).fixture_id}")
    old = coupons.leg_of({name: value for name, value in body.items() if name != "winner"})
    world.game(0, DAY, "19:00", state="final", final=(100, 110))
    assert coupons.leg_result(old, world.scores).state == OPEN and coupons.leg_of(body).side == "AWAY"


# --- A player ------------------------------------------------------------------------------------------------------


def player(world, number: int, side: str = "OVER", line: float = 22.5, statistic: str = "PTS"):
    who = {"athlete_id": "p1", "name": "A. Player", "team": "BOS", "statistic": statistic}
    return replace(world.leg(number, DAY), market=coupons.PLAYER, side=side, line=line, player=who)


def with_players(bets: Bets, number: int, players: dict, key: str = "c"):
    scores = replace(bets.world.scores, players={bets.world.leg(number, DAY).game_key: players})
    return next(one for one in coupons.settle_all(bets.entries, scores) if one.coupon.key == key).result


def test_a_player_bet_is_settled_from_the_player_results(world):
    bets = Bets(world)
    made = bets.coupon("c", [player(world, 0)], 10, 18, placed=NOON)
    assert made.kind == coupons.PLAYERS and made.legs[0].pick == "A. Player, points: Over 22.5"
    assert settled(bets).result.state == OPEN and not settled(bets).result.note
    world.game(0, DAY, "19:00", state="final", final=(100, 110))
    assert "player results of this game are not stored" in settled(bets).result.note
    assert with_players(bets, 0, {"p1": [30, 23, 5, 5, 2, 1]}).state == WON
    assert with_players(bets, 0, {"p1": [30, 22, 50, 5, 2, 1]}).state == LOST
    void = with_players(bets, 0, {"p2": [30, 23, 5, 5, 2, 1]})
    assert void.state == REFUNDED and void.paid == 1000 and void.legs[0].state == coupons.DID_NOT_PLAY
    bets.coupon("p", [player(world, 0, "UNDER", 5, "AST")], 10, 18, placed=NOON)
    assert with_players(bets, 0, {"p1": [30, 23, 9, 5, 2, 1]}, "p").state == REFUNDED


def test_a_player_joins_another_game_in_a_double_but_never_the_same_one(world):
    bets = Bets(world)
    made = bets.coupon("c", [player(world, 0), world.leg(1, DAY, line=200.5)], 10, 33, placed=NOON)
    assert made.kind == coupons.PLAYERS and made.double
    world.game(0, DAY, "19:00", state="final", final=(112, 100))
    world.game(1, DAY, "20:30", state="final", final=(112, 100))
    assert with_players(bets, 0, {"p1": [30, 23, 5, 5, 2, 1]}).state == WON
    assert with_players(bets, 0, {}).state == ASK  # A void beside a won bet: only the bookmaker knows the new odds.
    for second in (world.leg(2, DAY), player(world, 2, statistic="REB")):
        with pytest.raises(CouponError, match="Two bets from one game"):
            make_coupon("d", [player(world, 2), second], 10, 40, NOON, estimated=False, scores=world.scores, now=NOON)


def test_everything_wrong_with_a_player_bet_is_said(world):
    wrong = replace(player(world, 0, "", 22.3), player={"athlete_id": None, "name": "", "team": "", "statistic": "BLK"})
    with pytest.raises(CouponError) as error:
        make_coupon("c", [wrong], 10, 18, NOON, estimated=False, scores=world.scores, now=NOON)
    assert all(text in str(error.value) for text in ("a player", "a statistic", "whole or half number", "Over or Under"))


def test_an_older_version_reads_a_player_bet_as_an_open_total(world):
    bets = Bets(world)
    body = bets.coupon("c", [player(world, 0)], 10, 18, placed=NOON).body()["legs"][0]
    assert (body["market"], body["side"], body["line"], body["fixture_id"]) == ("full", "OVER", 0.5, f"player:{world.leg(0, DAY).fixture_id}")
    old = coupons.leg_of({name: value for name, value in body.items() if name != "player"})
    world.game(0, DAY, "19:00", state="final", final=(100, 110))
    assert coupons.leg_result(old, world.scores).state == OPEN
    again = coupons.leg_of(body)
    assert (again.side, again.line, again.player["statistic"], again.fixture_id) == ("OVER", 22.5, "PTS", world.leg(0, DAY).fixture_id)


# --- An arbitrage pair ----------------------------------------------------------------------------------------------


def pair(world, bets: Bets, over: float = 220.5, under: float = 220.5):
    price = {"bookmaker": "Betbook", "odds": 2.1, "taxed": False}
    made = coupons.make_pair("t", [(world.leg(0, DAY, line=over), 5000, 10500, price),
                                   (world.leg(0, DAY, side="UNDER", line=under), 5000, 10500, {**price, "bookmaker": "Other"})],
                             scores=world.scores, now=NOON)
    bets.save([coupons.bets_store.Change("coupon", one.key, one.body()) for one in made], NOON)
    return coupons.read_coupons(bets.entries)


def test_a_pair_is_two_linked_coupons_that_together_earn_the_same(world):
    bets = Bets(world)
    first, second = pair(world, bets)
    assert {first.kind, second.kind} == {coupons.PAIR} and coupons.other_half(first, [first, second]) == second
    assert not coupons.twins(replace(first, key="new", pair={}), [first, second])
    world.game(0, DAY, "19:00", state="final", final=(120, 110))
    assert [settled(bets, key).profit for key in ("t-1", "t-2")] == [5500, -5000]
    with pytest.raises(CouponError, match="same line"):
        pair(world, Bets(world), 220.5, 224.5)


def test_only_one_of_the_two_was_placed(world):
    bets = Bets(world)
    first, second = pair(world, bets)
    bets.save(coupons.single_changes(second, first), later(NOON, minutes=5))
    left, = coupons.read_coupons(bets.entries)
    assert (left.key, left.kind, left.origin, left.pair) == ("t-2", coupons.LINES, coupons.OWN, {})


def test_an_older_version_opens_a_pair_as_two_coupons(world):
    bets = Bets(world)
    for one in pair(world, bets):
        assert set(one.body()) - {"pair"} == {"legs", "stake", "payout", "placed_at_utc", "placed_estimated"}
