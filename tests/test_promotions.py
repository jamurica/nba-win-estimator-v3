"""What an offer is worth, with every example worked out by hand in the comment above it."""

from dataclasses import replace
from datetime import date, timedelta

import pytest
from bets_world import Bets, World, at, later

from nba_win_estimator import arbitrage, bets_store, promotions
from nba_win_estimator.app import coupons, portfolio, promo_rows, proposal
from nba_win_estimator.app.coupons import (
    LOST,
    OPEN,
    PROMO,
    REFUNDED,
    WON,
    CouponError,
    make_coupon,
)
from nba_win_estimator.line_value import LineValue
from nba_win_estimator.pregame import REFERENCE, Quote
from nba_win_estimator.pregame import Offer as Fetch
from nba_win_estimator.promotions import (
    BOOST,
    CASH,
    FREEBET,
    NO_TAX,
    OF_AMOUNT,
    REFUND,
    Offer,
    PromotionError,
    Turnover,
)

DAY = "2027-01-10"
NOON = at(DAY)
VALUES = {"full": LineValue(0.02, 5.0), "q1_total": LineValue(0.03, 3.0), "q1_team": LineValue(0.04, 2.0)}


def worth(*terms, **more) -> float:
    """In PLN."""
    return promotions.value(Offer(*terms, **more)).value / 100


# --- The kinds ---------------------------------------------------------------------------------------------------


def test_a_freebet():
    # 50 PLN at 3.00 with a chance of 32% brings 100 PLN in 32 of 100 cases: 0.32 x 100 = 32.
    assert worth(FREEBET, 50_00, 3.0, 0.32) == pytest.approx(32)
    # With tax 1 PLN pays 2.64, so the winnings are 82: 0.32 x 82 = 26.24.
    assert worth(FREEBET, 50_00, 3.0, 0.32, taxed=True) == pytest.approx(26.24)
    # When the freebet is paid out too: 0.32 x 150 = 48.
    assert worth(FREEBET, 50_00, 3.0, 0.32, stake_back=True) == pytest.approx(48)
    assert promotions.value(Offer(FREEBET, 50_00, 3.0, 0.32)).percent == pytest.approx(0.64)


def test_higher_odds():
    # 50 PLN at 2.50 instead of 2.00, chance 48%: 0.48 x 75 - 0.52 x 50 = 36 - 26 = 10. Without it 0.48 x 50 - 26 = -2.
    found = promotions.value(Offer(BOOST, 50_00, 2.0, 0.48, boosted=2.5))
    assert found.value == pytest.approx(10_00) and found.without == pytest.approx(-2_00)
    # With tax 1 PLN pays 2.20: 0.48 x 60 - 26 = 2.80.
    assert worth(BOOST, 50_00, 2.0, 0.48, taxed=True, boosted=2.5) == pytest.approx(2.80)
    with pytest.raises(PromotionError, match="not above"):
        worth(BOOST, 50_00, 2.0, 0.48, boosted=2.0)


def test_a_refund_of_a_lost_stake():
    # 50 PLN at 2.00, chance 48%, all of it back in cash: 0.48 x 50 = 24.
    assert worth(REFUND, 50_00, 2.0, 0.48) == pytest.approx(24)
    # At most 20 PLN back: 24 - 0.52 x 30 = 8.40.
    assert worth(REFUND, 50_00, 2.0, 0.48, refund=20_00) == pytest.approx(8.40)
    # Back as a freebet: 50 PLN of it are worth 0.48 x 50 = 24, so a loss costs 26: 24 - 0.52 x 26 = 10.48.
    assert worth(REFUND, 50_00, 2.0, 0.48, refund_as=FREEBET) == pytest.approx(10.48)


def test_play_without_tax():
    # 50 PLN at 1.90, chance one half: 0.5 x 45 - 25 = -2.50. It costs less than with tax, 0.5 x 33.60 - 25 = -8.20,
    # and is still worth nothing.
    found = promotions.value(Offer(NO_TAX, 50_00, 1.9, 0.5, taxed=True))
    assert found.value == pytest.approx(-2_50) and found.without == pytest.approx(-8_20) and found.nothing
    assert worth(NO_TAX, 50_00, 2.1, 0.5, taxed=True) == pytest.approx(2.50)


def test_a_whole_line():
    # The points equal it in 2% of games: the freebet is gone then, and a stake comes back.
    assert worth(FREEBET, 50_00, 3.0, 0.32, push=0.02) == pytest.approx(0.98 * 32)
    assert worth(BOOST, 50_00, 2.0, 0.48, boosted=2.5, push=0.02) == pytest.approx(0.98 * 10)


def test_the_turnover_costs_the_margin_of_every_further_bet():
    # The freebet wins 100 PLN. Three times 100 at a margin of 5% costs 15, so 85 are left: 0.32 x 85 = 27.20.
    found = promotions.value(Offer(FREEBET, 50_00, 3.0, 0.32, turnover=Turnover(3, margin=0.05)))
    assert found.value == pytest.approx(27_20) and found.turnover_cost == pytest.approx(4_80)
    # Three times the amount of 50 costs 7.50: 0.32 x 92.50 = 29.60.
    assert worth(FREEBET, 50_00, 3.0, 0.32, turnover=Turnover(3, OF_AMOUNT, 0.05)) == pytest.approx(29.60)
    # Twenty times 100 at 5% costs the whole bonus, and nobody has to take it: nothing, and never below it.
    assert worth(FREEBET, 50_00, 3.0, 0.32, turnover=Turnover(25, margin=0.05)) == 0
    assert promotions.value(Offer(FREEBET, 50_00, 3.0, 0.32, turnover=Turnover(25, margin=0.05))).nothing
    # A refund of 50 PLN in cash with one turnover at 16.4%: 41.80 are left, so 24 - 0.52 x 8.20 = 19.736.
    assert worth(REFUND, 50_00, 2.0, 0.48, turnover=Turnover(1, margin=0.164)) == pytest.approx(19.736)
    # A refund as a freebet has its turnover only when that freebet wins: it wins 50 and keeps 25, so it is worth 12.
    # 0.48 x 50 - 0.52 x (50 - 12) = 4.24.
    after = Turnover(10, OF_AMOUNT, 0.05)
    assert worth(FREEBET, 50_00, 2.0, 0.48, turnover=after) == pytest.approx(12)
    assert worth(REFUND, 50_00, 2.0, 0.48, refund_as=FREEBET, turnover=after) == pytest.approx(4.24)
    # The stake itself has no turnover: higher odds add 25 PLN, 10 of it stay after 60%: 0.48 x 60 - 26 = 2.80.
    assert worth(BOOST, 50_00, 2.0, 0.48, boosted=2.5, turnover=Turnover(12, margin=0.05)) == pytest.approx(2.80)


def test_the_terms_are_checked():
    with pytest.raises(PromotionError, match="from odds of 1.80"):
        worth(FREEBET, 50_00, 1.7, 0.55, lowest_odds=1.8)
    assert worth(BOOST, 50_00, 1.7, 0.55, boosted=1.9, lowest_odds=1.8)  # The odds on the coupon count.
    # At most 20 PLN are covered: 0.48 x 20 = 9.60.
    found = promotions.value(Offer(REFUND, 50_00, 2.0, 0.48, highest_stake=20_00))
    assert (found.stake, found.value) == (20_00, pytest.approx(9_60))
    for bad in ({"amount": 0}, {"odds": 1.0}, {"odds": 200.0}, {"chance": 1.0}, {"highest_stake": 0}, {"turnover": Turnover(-1)}):
        with pytest.raises(PromotionError):
            promotions.value(replace(Offer(REFUND, 50_00, 2.0, 0.48), **bad))


def test_other_odds_keep_the_margin():
    # 0.32 x 3.00 = 0.96 at every odds: a freebet at 2.00 has 48% and brings 24, at 6.00 16% and brings 40.
    rows = dict(promotions.by_odds(Offer(FREEBET, 50_00, 3.0, 0.32)))
    assert rows[2.0].value == pytest.approx(24_00) and rows[3.0].value == pytest.approx(32_00) and rows[6.0].value == pytest.approx(40_00)
    assert list(dict(promotions.by_odds(Offer(FREEBET, 50_00, 3.0, 0.32, lowest_odds=2.5)))) == [2.5, 3.0, 4.0, 6.0]
    # Higher odds keep their ratio: 2.50 on the coupon is the offer itself.
    boost = Offer(BOOST, 50_00, 2.0, 0.48, boosted=2.5)
    assert dict(promotions.by_odds(boost))[2.5] == promotions.value(boost)


# --- The other side covered ------------------------------------------------------------------------------------------


def test_covering_the_other_side():
    # The freebet wins 100 more than it loses. 100 / 1.50 = 66.67, so 67 PLN: 100 - 67 = 33, or 100.50 - 67 = 33.50.
    found = promotions.cover(Offer(FREEBET, 50_00, 3.0, 0.32), 1.5, False)
    assert (found.stake, found.payout, found.win, found.lose) == (67_00, 100_50, 33_00, 33_50)
    assert found.sure == 33_00 and found.exact
    # A cash refund of 50 at 2.00: 50 more or nothing. Other side 1.90 with tax pays 1.672: 29.90, so 30 PLN, 20 or 20.16.
    found = promotions.cover(Offer(REFUND, 50_00, 2.0, 0.48), 1.9, True)
    assert found.stake == 30_00 and found.win == pytest.approx(20_00) and found.lose == pytest.approx(20_16)
    # Higher odds: 75 or -50. 125 / 1.95 = 64.10, so 64 PLN: 11, or 124.80 - 64 - 50 = 10.80.
    found = promotions.cover(Offer(BOOST, 50_00, 2.0, 0.48, boosted=2.5), 1.95, False)
    assert found.stake == 64_00 and found.win == pytest.approx(11_00) and found.sure == pytest.approx(10_80)
    # A freebet of 75 at 1.30 wins 22.50. Other side 3.50: 6 PLN leave 16.50 or 15.00, 7 PLN leave 15.50 or 17.50.
    found = promotions.cover(Offer(FREEBET, 75_00, 1.3, 0.7), 3.5, False)
    assert (found.stake, found.sure) == (7_00, pytest.approx(15_50))
    # It can also lose whoever wins.
    assert promotions.cover(Offer(NO_TAX, 50_00, 1.9, 0.5, taxed=True), 1.9, True).sure < 0
    # A refund as a freebet and a turnover are averages, so nothing is called sure.
    assert not promotions.cover(Offer(REFUND, 50_00, 2.0, 0.48, refund_as=FREEBET), 1.9, False).exact
    assert not promotions.cover(Offer(FREEBET, 50_00, 3.0, 0.32, turnover=Turnover(1, margin=0.1)), 1.5, False).exact


def test_the_cover_is_the_stake_of_the_arbitrage_tab():
    pair = arbitrage.work_out(arbitrage.Price(2.10), arbitrage.Price(2.05), fixed=(0, 50_00))
    plain = promotions.cover(Offer(NO_TAX, 50_00, 2.10, 0.49), 2.05, False)  # Without tax the offer is an ordinary bet.
    assert plain.stake == pair.stakes[1] and (round(plain.win), round(plain.lose)) == pair.profits


# --- Where the chance comes from ---------------------------------------------------------------------------------


GAME = {"fixture_id": "bdl:0", "game_date": DAY, "away_team_id": "ATL", "home_team_id": "BOS"}
NAME = f"bdl:0|{DAY}|ATL|BOS"


def _fetch(minutes: int, quotes=(Quote(224.0, 1.80, 2.10), Quote(224.5, 1.90, 1.98, True))) -> Fetch:
    return Fetch(REFERENCE, NOON - timedelta(minutes=minutes), DAY, {NAME: {"full": tuple(quotes), "winner": (Quote(None, 1.5, 2.7),)}})


def _chance(fetches, bet, *, second=(None, None), odds=1.9):
    return promo_rows.chance_of(fetches, bet, NOON, second=second, odds=odds, usual=1.85)


def test_pinnacle_comes_first_and_only_with_exactly_this_line():
    over = promo_rows.Bet(GAME, "full", "OVER", 224.5)
    found, why = _chance([_fetch(9)], over, second=(1.5, 2.5))
    assert found.source == promo_rows.PINNACLE and found.p == pytest.approx((1 / 1.90) / (1 / 1.90 + 1 / 1.98)) and not why
    assert _chance([_fetch(9)], replace(over, side="UNDER"))[0].p == pytest.approx(1 - found.p)
    assert _chance([_fetch(9)], promo_rows.Bet(GAME, "winner", "AWAY"))[0].p == pytest.approx((1 / 2.7) / (1 / 1.5 + 1 / 2.7))
    # Eleven minutes, another line, another date: the second bookmaker, and the reason.
    for fetches, bet, text in (([_fetch(11)], over, "older than 10 minutes"), ([_fetch(1)], replace(over, line=225.5), "does not show this line"),
                               ([], over, "no fetch")):
        found, why = _chance(fetches, bet, second=(1.5, 2.5))
        assert found.source == promo_rows.SECOND and found.p == pytest.approx(0.625) and text in why
    later_fetch = Fetch(REFERENCE, NOON + timedelta(minutes=1), DAY, _fetch(0).games)
    assert _chance([later_fetch], over)[0].source == promo_rows.HALF  # Not known yet.


def test_one_half_is_only_for_even_lines():
    other = promo_rows.Bet()
    found, _ = _chance([], other, odds=1.95)
    assert (found.p, found.source) == (0.5, promo_rows.HALF) and "one half" in found.text
    assert _chance([], other, odds=1.96)[0] is None and _chance([], other, odds=3.0)[0] is None
    assert _chance([], other, second=(3.0, None), odds=3.0)[0] is None  # One side says nothing about the margin.


def test_a_whole_line_has_the_share_of_one_point():
    assert promo_rows.push_of(promo_rows.Bet(GAME, "full", "OVER", 224.0), VALUES) == 0.02
    assert promo_rows.push_of(promo_rows.Bet(GAME, "q1_home", "OVER", 28.0), VALUES) == 0.04
    assert promo_rows.push_of(promo_rows.Bet(GAME, "full", "OVER", 224.5), VALUES) == promo_rows.push_of(promo_rows.Bet(GAME, "winner", "HOME"), VALUES) == 0


def test_the_sentences_name_what_is_counted():
    eaten = Offer(FREEBET, 50_00, 3.0, 0.32, turnover=Turnover(25, margin=0.05))
    assert "worth nothing" in (text := promo_rows.verdict(eaten, promotions.value(eaten))) and "turnover" in text
    dear = Offer(NO_TAX, 50_00, 1.9, 0.5, taxed=True)
    assert "worth nothing" in (text := promo_rows.verdict(dear, promotions.value(dear))) and "2.50" in text and "costs money" in text
    # 20 PLN more when it wins, 15 after the turnover: the bonus is not gone, the bet costs 0.45 x 60 - 27.50 = -0.50.
    close = Offer(BOOST, 50_00, 1.9, 0.45, boosted=2.3, turnover=Turnover(5, margin=0.05))
    assert "after the turnover the bet still costs money on average, about 0.50" in promo_rows.verdict(close, promotions.value(close))
    low = Offer(FREEBET, 50_00, 1.1, 0.85, taxed=True)
    assert "do not cover the tax" in promo_rows.verdict(low, promotions.value(low))
    good = Offer(REFUND, 50_00, 2.0, 0.48, highest_stake=20_00, refund_as=FREEBET, push=0.02)
    found = promotions.value(good)
    text = " ".join([promo_rows.verdict(good, found), *promo_rows.notes_of(good, found)])
    assert "brings you about" in text and "at most 20" in text and "not its full amount" in text and "the stake comes back" in text


# --- A coupon of an offer ------------------------------------------------------------------------------------------


@pytest.fixture
def world() -> World:
    world = World()
    world.game(0, DAY, "19:00")
    world.game(1, DAY, "20:30")
    return world


def _save(bets: Bets, key: str, legs, stake, payout, promo=None, *, chance=None, placed=NOON):
    made = replace(make_coupon(key, tuple(legs), stake, payout, placed, estimated=False, scores=bets.world.scores, now=placed, promo=promo), chance=chance)
    bets.save([bets_store.Change(bets_store.COUPON, key, made.body())], placed)
    return made


def _settled(bets: Bets, key: str):
    return next(one for one in coupons.settle_all(bets.entries, bets.world.scores) if one.coupon.key == key)


def test_a_freebet_coupon_costs_nothing(world):
    bets = Bets(world)
    _save(bets, "f", [world.leg(0, DAY)], 50, 82, {"kind": FREEBET})
    read = coupons.read_coupons(bets.entries)[0]
    assert (read.stake, read.payout, read.kind, read.free, read.odds) == (0, 82_00, PROMO, True, pytest.approx(1.64))
    assert read.legs[0].fixture_id == "bdl:0" and _settled(bets, "f").result.state == OPEN
    world.game(0, DAY, "19:00", final=(100, 100))  # 200 points, over 220.5 lost.
    assert (_settled(bets, "f").result.state, _settled(bets, "f").profit) == (LOST, 0)
    world.game(0, DAY, "19:00", final=(120, 110))
    assert (_settled(bets, "f").result.state, _settled(bets, "f").profit) == (WON, 82_00)
    now = at("2027-01-11")
    for result, profit in ((LOST, 0), (REFUNDED, 0), (WON, 82_00)):
        bets.result("f", result, DAY, now)
        assert (_settled(bets, "f").result.state, _settled(bets, "f").profit) == (result, profit)


def test_a_refund_in_cash_is_counted_after_a_loss_and_a_freebet_is_not(world):
    bets = Bets(world)
    for key, way in (("cash", CASH), ("free", FREEBET)):
        _save(bets, key, [world.leg(0, DAY)], 50, 92.5, {"kind": REFUND, "refund": 30_00, "refund_as": way})
    world.game(0, DAY, "19:00", final=(100, 100))
    assert (_settled(bets, "cash").result.state, _settled(bets, "cash").profit) == (LOST, -20_00)
    assert _settled(bets, "free").profit == -50_00
    bets.result("cash", LOST, DAY, at("2027-01-11"))
    assert (_settled(bets, "cash").result.state, _settled(bets, "cash").profit) == (LOST, -20_00)


def test_a_wrong_promotion_is_refused(world):
    for promo, text in (({"kind": "gift"}, "kind of promotion"), ({"kind": REFUND, "refund": 60_00, "refund_as": CASH}, "more than the stake"),
                        ({"kind": REFUND, "refund": None, "refund_as": CASH}, "comes back"), ({"kind": REFUND, "refund": 1, "refund_as": "x"}, "cash or a freebet")):
        with pytest.raises(CouponError, match=text):
            make_coupon("c", [world.leg(0, DAY)], 50, 92.5, NOON, estimated=False, scores=world.scores, now=NOON, promo=promo)


def test_a_promotion_has_its_own_row_and_is_in_nothing_else(world):
    bets = Bets(world)
    _save(bets, "own", [world.leg(1, DAY)], 10, 18.5)
    _save(bets, "promo", [world.leg(0, DAY)], 50, 125, {"kind": BOOST})
    _save(bets, "cover", [world.leg(0, DAY, side="UNDER")], 64, 124.8, {"kind": coupons.COVER})
    world.game(0, DAY, "19:00", final=(120, 110))
    world.game(1, DAY, "20:30", final=(120, 110))
    settled = coupons.settle_all(bets.entries, world.scores)
    assert [one.coupon.key for one in portfolio.proven(settled)] == ["own"]
    rows = {kind.name: kind for kind in portfolio.kinds(settled)}
    assert rows[PROMO].label == "Promotions" and (rows[PROMO].count, rows[PROMO].profit) == (2, 75_00 - 64_00)
    starts = {one.coupon.key: 0.5 for one in settled}
    groups = portfolio.compare(settled, [], starts)
    assert sum(group.all.settled for group in groups) == 1 and portfolio.cost(settled, starts).coupons == 1
    marked, why = proposal.with_origin(next(one.coupon for one in settled if one.coupon.key == "promo"), bets.entries)
    assert marked.origin == coupons.OWN and "no edge, reading or comparison" in why
    # A pick that I took with an offer stays one that I skipped: the comparison is about ordinary stakes.
    picture = portfolio.picture(portfolio.read_account(bets.entries, world.scores), date.fromisoformat(DAY), now=later(NOON, hours=12))
    assert picture.profit == 8_50 + 11_00 and picture.week_used == 10_00 + 50_00 + 64_00


@pytest.mark.parametrize("market", ["full", "winner", "player"])
@pytest.mark.parametrize("promo", [{"kind": FREEBET}, {"kind": REFUND, "refund": 50_00, "refund_as": CASH}])
def test_an_older_version_reads_the_coupon_and_never_settles_it(world, market, promo):
    """What v5.10.1 reads: the old fields alone. It knows neither ``promo`` nor ``real_fixture_id``, in the bet or in its block."""
    bets = Bets(world)
    player = {"athlete_id": 1, "name": "A Player", "team": "ATL", "statistic": "points"} if market == "player" else {}
    leg = replace(world.leg(0, DAY, market, "HOME" if market == "winner" else "OVER", 0.5 if market == "winner" else 220.5), player=player)
    made = coupons.Coupon("f", (leg,), 0 if promo["kind"] == FREEBET else 50_00, 82_00, NOON,
                          promo={**promo, **({"amount": 50_00} if promo["kind"] == FREEBET else {})})
    bets.save([bets_store.Change(bets_store.COUPON, "f", made.body())], NOON)
    (read,) = coupons.read_coupons(bets.entries)
    assert (read.legs, read.stake, read.payout, read.promo) == (made.legs, made.stake, made.payout, made.promo)
    body = dict(bets.entries[0].body)
    assert body["stake"] >= 1 and body["payout"] > body["stake"]
    del body["promo"]
    (bet,) = body["legs"]
    for block in (bet, bet.get("winner", {}), bet.get("player", {})):
        block.pop("real_fixture_id", None)
    old = coupons.Coupon("f", tuple(map(coupons.leg_of, body["legs"])), body["stake"], body["payout"], NOON)
    world.game(0, DAY, "19:00", final=(120, 110))
    assert old.legs[0].fixture_id == "promo:bdl:0" and old.odds and coupons.automatic(old, world.scores).state == OPEN


# --- What a bet costs ------------------------------------------------------------------------------------------------


def test_the_average_of_one_bet():
    # 20 PLN at 1.672 after tax, one half: 0.5 x 33.44 - 20 = -3.28.
    assert portfolio.average(0.5, 20_00, 33_44) == pytest.approx(-3_28)
    assert portfolio.average(0.55, 20_00, 38_00) == pytest.approx(90)
    # A push in 2% of games brings the stake back: 0.98 x -3.28.
    assert portfolio.average(0.5, 20_00, 33_44, 0.02) == pytest.approx(-321.44)


def test_only_a_single_on_a_whole_line_has_a_push(world):
    d = {"full": 0.02, "q1_total": 0.03}
    assert portfolio.push_chance([world.leg(0, DAY, line=220.0)], d) == 0.02
    assert portfolio.push_chance([world.leg(0, DAY)], d) == portfolio.push_chance([world.leg(0, DAY, line=220.0), world.leg(1, DAY)], d) == 0
    assert portfolio.push_chance([world.leg(0, DAY, "q1_home", line=28.0)], d) == 0


def test_the_cost_adds_up_over_coupons_and_a_double(world):
    world.game(2, "2027-01-12", "19:00")
    bets = Bets(world)
    _save(bets, "a", [world.leg(0, DAY)], 20, 33.44, chance=0.5)  # Expected -3.28.
    _save(bets, "b", [world.leg(0, DAY, line=230.0)], 10, 18.5, chance=0.48)  # A push: neither cost nor luck.
    _save(bets, "c", [world.leg(0, DAY), world.leg(1, DAY)], 10, 30, chance=0.3)  # A double: 0.3 x 30 - 10 = -1.
    _save(bets, "d", [world.leg(1, DAY, side="UNDER")], 10, 18.5)  # No stored chance: one half, -0.75.
    _save(bets, "e", [world.leg(2, "2027-01-12")], 10, 18.5, chance=0.5)  # Open.
    world.game(0, DAY, "19:00", final=(120, 110))
    world.game(1, DAY, "20:30", final=(120, 110))
    settled = coupons.settle_all(bets.entries, world.scores)
    starts = {one.coupon.key: one.coupon.chance or 0.5 for one in settled}  # As proposal.cost_chances gives them at the usual odds.
    found = portfolio.cost(settled, starts)
    assert (found.coupons, found.without) == (3, 1)
    assert found.profit == 13_44 + 20_00 - 10_00
    assert found.expected == pytest.approx(-3_28 - 1_00 - 75) and found.luck == pytest.approx(found.profit - found.expected)
    parts = [portfolio.cost([one], starts) for one in settled]
    assert sum(one.expected for one in parts) == pytest.approx(found.expected) and sum(one.luck for one in parts) == pytest.approx(found.luck)
    assert portfolio.cost(settled, starts, date(2027, 1, 11)) == portfolio.Cost()
    # A double without a stored chance has one half for each of its bets.
    double = replace(settled[2], coupon=replace(settled[2].coupon, chance=None))
    chances = proposal.cost_chances([double], [], [], {"full": 3.0 ** 0.5, "q1": 1.85})
    assert portfolio.cost([double], chances).expected == pytest.approx(0.25 * 30_00 - 10_00)


def test_the_chance_is_kept_with_the_coupon(world):
    bets = Bets(world)
    made = _save(bets, "a", [world.leg(0, DAY)], 20, 33.44, chance=0.512345678)
    assert coupons.read_coupons(bets.entries)[0].chance == 0.512346 and made.body()["chance"] == 0.512346
    _save(bets, "b", [world.leg(1, DAY)], 20, 33.44)
    assert "chance" not in bets.entries[1].body and coupons.read_coupons(bets.entries)[1].chance is None
