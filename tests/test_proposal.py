"""Tonight's proposal: stakes, caps, the choice of bets, what is stored and what is never used."""

import math
import random
from dataclasses import replace
from datetime import date, timedelta

import pytest
from bets_world import Bets, World, at
from chance_world import NIGHT, NOW, TIP, book, clv_row, line, season

from nba_win_estimator import bets_store
from nba_win_estimator.app import coupons, portfolio, proposal, real_chance
from nba_win_estimator.app.coupons import FUN, OPEN, OWN, PROGRAM, WON
from nba_win_estimator.app.portfolio import PAYMENT
from nba_win_estimator.app.proposal import PER_DAY, PER_GAME, TAX_12, Choices
from nba_win_estimator.app.summary import Fixture, Uncounted
from nba_win_estimator.line_value import load

VALUES = load()
DAY = date.fromisoformat(NIGHT)
TAX = Choices(tax=TAX_12)


class Desk(Bets):
    """A bets file in memory with a confirmed balance, and the evening it gives."""

    def __init__(self, capital: float | None = 1000) -> None:
        world = World()
        for number in range(6):
            world.game(number, NIGHT)
        super().__init__(world)
        if capital is not None:
            self.confirm(capital, at("2027-02-07", "10:00"))

    def confirm(self, seen: float, moment) -> None:
        body = portfolio.confirmation_body(moment, round(seen * 100), 0, PAYMENT)
        self.save([bets_store.Change(bets_store.BALANCE, moment.isoformat(), body)], moment)

    def second(self, mine, value, *, name="Betbook", minutes=1, checked=False) -> None:
        moment = mine.entered + timedelta(minutes=minutes)
        body = real_chance.second_body(mine, name, value, moment, checked=checked)
        self.save([bets_store.Change(bets_store.LINE, real_chance.second_key(*mine.key, name), body)], moment)

    def edge(self, mine, points: float):
        """Give a line ``points`` of edge with a second line in its favour, at the start value of t."""
        self.second(mine, mine.line + (2 * points if mine.side == "OVER" else -2 * points), checked=True)
        return mine

    def tonight(self, *lines, clv=(), choices=None, now=NOW, games=0, **more):
        return proposal.evening(book(*lines, games=games, **more), clv, self.entries, self.world.scores, now, VALUES, choices=choices)

    def show(self, *lines, now=NOW, **more):
        """Show the evening and store it, as the page does."""
        shown = self.tonight(*lines, now=now, **more)
        self.save(proposal.store_changes(shown, self.entries), now)
        return shown


def decisions(shown) -> dict:
    return {pick.line.key: pick.decision for pick in shown.picks}


def bets(shown) -> list[tuple]:
    return [(tuple(pick.line.key for pick in bet.picks), bet.stake / 100) for bet in shown.bets]


# --- One stake -------------------------------------------------------------------------------------------------


def test_a_stake_is_a_quarter_of_kelly_in_whole_zloty():
    assert proposal.kelly(0.55, 2.0) == pytest.approx(0.10)
    assert proposal.stake_of(0.55, 2.0, 100_000, 100_000) == 2000  # 2.5% of 1000 PLN is above the cap of 2%.
    assert proposal.stake_of(0.53, 2.0, 100_000, 100_000) == 1500
    assert proposal.stake_of(0.53, 2.0, 100_900, 100_900) == 1500  # 15.135 rounds down.
    assert proposal.stake_of(0.53, 2.0, 100_000, 799) == 700  # The room that is left.
    assert proposal.stake_of(0.53, 2.0, 6000, 6000) == 0  # 0.90 PLN is no bet.
    assert proposal.stake_of(0.5, 1.95, 100_000, 100_000) == proposal.stake_of(0.5, 2.0, 100_000, 100_000) == 0


def test_tax_lowers_the_real_odds_and_the_payout():
    desk = Desk()
    mine = desk.edge(line(odds=1.85), 4)  # A chance of 58.8%.
    free, taxed = desk.tonight(mine), desk.tonight(mine, choices=TAX)
    assert free.bets[0].odds == pytest.approx(1.85) and free.bets[0].payout == round(free.bets[0].stake * 1.85)
    assert taxed.picks[0].odds == pytest.approx(1.628) and taxed.picks[0].needed == pytest.approx(1 / 1.628)
    assert taxed.bets == () and taxed.picks[0].decision == proposal.TAXED
    assert proposal.make_bet([taxed.picks[0]], 1000, 0.88).payout == 1628  # 10 PLN at 1.85 pays 16.28.


def test_a_single_after_tax_needs_a_very_high_chance():
    desk = Desk()
    shown = desk.tonight(desk.edge(line(market="q1_home", value=28.5, odds=1.95), 2), choices=TAX)  # 63.4%.
    assert shown.bets[0].odds == pytest.approx(1.716) and shown.bets[0].stake == 2000


def test_the_payout_is_rounded_to_the_grosz():
    pick = Desk().tonight(line(odds=1.905)).picks[0]
    assert proposal.make_bet([pick], 100, 1.0).payout == 191 and proposal.make_bet([pick], 100, 0.88).payout == 168


# --- The headline ----------------------------------------------------------------------------------------------


def test_without_an_edge_the_answer_is_nothing_with_a_reason():
    shown = Desk().tonight(line(), line(1, "q1_total", value=56.5, grade="B"))
    assert (shown.headline, shown.bets, shown.fun) == ("Bet nothing tonight", (), None)
    assert set(decisions(shown).values()) == {proposal.NO_EDGE} and "0 PLN" in shown.reason


def test_the_evening_says_when_there_is_no_game_no_line_or_no_good_line():
    desk = Desk()
    assert desk.tonight().headline == "No games tonight"
    empty = desk.tonight(games=3)
    assert empty.headline == "No lines for tonight yet" and "Enter tonight's lines" in empty.reason
    weak = desk.tonight(line(grade="C"), line(1, grade="PASS"))
    assert weak.headline == "Bet nothing tonight" and weak.reason == "None of tonight's lines has grade A or B."
    uncounted = desk.tonight(uncounted=(Uncounted("bdl:1", NIGHT, "CHI", "DEN", "full", "Stale data"),))
    assert uncounted.headline == "Bet nothing tonight"


def test_singles_are_counted_in_the_headline():
    desk = Desk()
    one, two = desk.edge(line(), 2), desk.edge(line(1), 3)
    assert desk.tonight(one).headline == "One single tonight"
    shown = desk.tonight(one, two)
    assert shown.headline == "2 singles tonight" and [pick.line.fixture_id for pick in shown.picks] == ["bdl:1", "bdl:0"]


# --- Chance ----------------------------------------------------------------------------------------------------


def test_the_models_numbers_never_change_a_chance_or_a_stake():
    desk = Desk()
    plain = desk.tonight(line(ev=0.001))
    loud = desk.tonight(line(ev=0.9, points=None))
    assert plain.picks[0].chance == loud.picks[0].chance and plain.bets == loud.bets == ()
    desk.edge(line(), 2)
    assert desk.tonight(line(ev=0.001)).bets[0].stake == desk.tonight(line(ev=0.9)).bets[0].stake


def test_a_confirmed_group_gives_singles_at_the_odds_that_pay():
    rows = season(100, 3.0)
    shown = Desk().tonight(line(odds=1.95), line(1, odds=1.80), clv=rows)
    move = shown.states["full"].move
    assert 2.5 < move < 3 and shown.picks[0].chance.p == pytest.approx(0.5 + 0.022 * move)
    assert decisions(shown) == {("bdl:0", NIGHT, "full"): proposal.BET, ("bdl:1", NIGHT, "full"): proposal.BET}
    weak = Desk().tonight(line(odds=1.70), clv=rows)
    assert weak.bets == () and weak.picks[0].decision == proposal.NO_EDGE


@pytest.mark.parametrize("odds", [2.0, 2.2])
def test_high_odds_alone_are_no_edge(odds):
    desk = Desk()
    plain, small = line(odds=odds), desk.edge(line(1, odds=odds), 0.5)  # 50% and 51.1%.
    shown = desk.tonight(plain, small)
    assert shown.bets == () and {pick.needed for pick in shown.picks} == {1 / 1.95}
    assert len(desk.tonight(desk.edge(line(2, odds=odds), 1)).bets) == 1


def test_a_q1_group_does_not_help_the_full_game():
    shown = Desk().tonight(line(), line(1, "q1_total", value=56.5), clv=season(100, 1.0, market="q1_total"))
    assert [pick.chance.p > 0.5 for pick in sorted(shown.picks, key=lambda pick: pick.line.market)] == [False, True]


# --- Which lines take part -------------------------------------------------------------------------------------


@pytest.mark.parametrize(("change", "now", "reason"), [
    ({}, TIP, "started"), ({"off": True}, NOW, "off"), ({"stored": TIP + timedelta(minutes=1)}, TIP - timedelta(hours=1), None)])
def test_a_line_that_cannot_be_bet_is_never_proposed(change, now, reason):
    desk = Desk()
    mine = replace(desk.edge(line(), 3), **change)
    shown = desk.tonight(mine, now=now)
    assert shown.bets == ()
    if reason:
        assert shown.picks[0].decision == proposal.NOT_NOW[reason]
        assert "can be bet any more" in shown.reason
    else:
        assert shown.picks == ()  # It was not stored yet at that moment.


def test_a_line_stored_after_a_tipoff_that_moved_forward_is_late():
    desk = Desk()
    mine = desk.edge(line(), 3)
    early = {mine.fixture_id: Fixture(mine.fixture_id, NIGHT, mine.away, mine.home, mine.stored, "scheduled")}
    shown = proposal.evening(replace(book(mine), fixtures=early), (), desk.entries, desk.world.scores, mine.stored, VALUES)
    assert shown.bets == () and shown.picks[0].decision in (proposal.NOT_NOW["late"], proposal.NOT_NOW["started"])


def test_stale_data_and_missing_flags_block_a_line():
    desk = Desk()
    full, quarter = desk.edge(line(), 3), desk.edge(line(1, "q1_total", value=56.5, flags="partial"), 1)
    shown = desk.tonight(full, quarter, stale=frozenset({"bdl:0"}))
    assert decisions(shown) == {full.key: proposal.NOT_NOW["stale"], quarter.key: proposal.NOT_NOW["flags"]}
    assert shown.bets == ()
    assert desk.tonight(replace(quarter, flags="unconfirmed")).bets == ()
    assert len(desk.tonight(replace(quarter, flags="confirmed")).bets) == 1


def test_a_line_known_to_be_off_before_the_night_takes_no_part():
    desk = Desk()
    shown = desk.tonight(replace(desk.edge(line(), 3), known_off=True, off=True))
    assert shown.picks == ()


def test_the_players_a_grade_depends_on_are_named():
    flags = {"bdl:0": {"fixture_id": "bdl:0", "total_tier_reason": "depends on Alan Test (DEN)", "uncertain_players": "Alan Test",
                       "returning_players": "Bo Demo (CHI) returns"}}
    shown = Desk().tonight(line(market="q1_total", value=56.5), line(0), flags=flags)
    by_market = {pick.line.market: pick.players for pick in shown.picks}
    assert "Alan Test (DEN)" in by_market["q1_total"] and "Bo Demo" in by_market["q1_total"]
    assert by_market["full"].startswith("Bo Demo")


# --- The choice ------------------------------------------------------------------------------------------------


def test_one_bet_per_game_by_the_highest_chance():
    desk = Desk()
    full, quarter = desk.edge(line(grade="A"), 2), desk.edge(line(0, "q1_total", value=56.5, grade="B"), 1.5)
    shown = desk.tonight(full, quarter)
    assert shown.picks[0].line.market == "q1_total"  # 0.572 against 0.544, whatever the grade.
    assert decisions(shown) == {quarter.key: proposal.BET, full.key: proposal.WEAKER}


def test_equal_chances_go_by_grade_then_the_cautious_ev_then_the_fixed_order():
    rows = season(100, 3.0) + season(100, 3.0, market="q1_total", seed=1)
    desk = Desk()
    a_low, b_high, a_high = line(0, ev=0.01), line(1, grade="B", ev=0.09), line(2, ev=0.05)
    shown = desk.tonight(b_high, a_low, a_high, clv=rows)
    assert [pick.line.fixture_id for pick in shown.picks] == ["bdl:2", "bdl:0", "bdl:1"]
    twins = desk.tonight(line(1), line(0), clv=rows)
    assert [pick.line.fixture_id for pick in twins.picks] == ["bdl:0", "bdl:1"]


def test_the_weekly_limit_holds_back_the_last_bets_of_the_order():
    desk = Desk()
    lines = [desk.edge(line(number, odds=2.0), 4) for number in range(4)]
    shown = desk.tonight(*lines)  # 2% each of 1000, and 5% in all.
    assert [stake for _, stake in bets(shown)] == [20, 20, 10]
    assert [pick.decision for pick in shown.picks].count(proposal.USED_UP) == 1
    assert shown.money.week_left == 5000


def test_coupons_of_the_same_week_count_and_those_before_sunday_do_not():
    desk = Desk()
    desk.world.game(6, "2027-02-06", final=(100, 90))
    desk.world.game(7, "2027-02-07")
    mine = desk.edge(line(odds=2.0), 4)
    desk.confirm(1000, at("2027-02-06", "09:00"))
    desk.coupon("saturday", [desk.world.leg(6, "2027-02-06", side="UNDER")], 45, 90, placed=at("2027-02-06"))
    before = desk.tonight(mine)
    assert before.money.week_used == 0 and before.bets[0].stake == 2000
    desk.coupon("sunday", [desk.world.leg(7, "2027-02-07")], 42, 80, placed=at("2027-02-07"))
    after = desk.tonight(mine)
    assert after.money.week_used == 4200 and after.bets[0].stake == 800
    desk.coupon("more", [desk.world.leg(1, NIGHT)], 20, 38, placed=at(NIGHT, "10:00"))
    full = desk.tonight(mine)
    assert full.bets == () and full.picks[0].decision == proposal.USED_UP and "weekly limit is used up" in full.reason


def test_a_game_i_already_have_a_coupon_on_gets_no_second_bet():
    desk = Desk()
    mine = desk.edge(line(), 3)
    desk.coupon("own", [desk.world.leg(0, NIGHT, "q1_home", "UNDER", 28.5)], placed=at(NIGHT, "12:00"))
    shown = desk.tonight(mine)
    assert shown.bets == () and shown.picks[0].decision == proposal.HAVE


def test_without_a_confirmed_balance_there_is_no_stake():
    desk = Desk(capital=None)
    shown = desk.tonight(desk.edge(line(), 3))
    assert shown.bets == () and shown.picks[0].decision == proposal.NO_CAPITAL and "no balance is confirmed" in shown.reason


def test_a_small_capital_gives_no_bet_below_one_zloty():
    desk = Desk(capital=40)
    shown = desk.tonight(desk.edge(line(), 3))
    assert shown.bets == () and shown.picks[0].decision == proposal.TOO_SMALL


def test_best_per_day_takes_only_the_first_bet_and_no_double():
    desk = Desk()
    lines = [desk.edge(line(number), 2 + number) for number in range(3)]
    shown = desk.tonight(*lines, choices=Choices(mode=PER_DAY))
    assert bets(shown)[0][0] == (lines[2].key,) and len(shown.bets) == 1
    assert list(decisions(shown).values()).count(proposal.ONE_A_DAY) == 2
    double = [desk.edge(line(number, odds=1.92, side="UNDER"), 3) for number in (3, 4)]
    assert len(desk.tonight(*double, choices=TAX).bets[0].picks) == 2
    assert desk.tonight(*double, choices=replace(TAX, mode=PER_DAY)).bets == ()
    assert desk.tonight(line(5), choices=Choices(mode=PER_DAY)).bets == ()  # It never creates a bet.


def test_best_per_day_stops_after_its_bet_is_placed():
    desk = Desk()
    lines = [desk.edge(line(number), 2 + number) for number in range(2)]
    shown = desk.show(*lines, choices=Choices(mode=PER_DAY))
    place(desk, shown.bets[0])
    after = desk.tonight(*lines, choices=Choices(mode=PER_DAY), now=NOW + timedelta(minutes=5))
    assert after.bets == () and after.headline == "Bet nothing more tonight"
    assert "one bet for this evening" in after.reason


# --- A double --------------------------------------------------------------------------------------------------


def test_a_double_is_proposed_only_when_no_single_pays_after_tax():
    desk = Desk()
    pair = [desk.edge(line(number, odds=1.92), 3) for number in range(2)]  # 56.6%: 1.087 before tax, 0.956 after it.
    shown = desk.tonight(*pair, choices=TAX)
    bet = shown.bets[0]
    assert shown.headline == "One double tonight" and [len(one.picks) for one in shown.bets] == [2]
    assert bet.odds == pytest.approx(1.92 ** 2 * 0.88) and bet.chance == pytest.approx(0.566 ** 2)
    assert bet.chance * bet.odds > 1 and bet.stake == proposal.stake_of(bet.chance, bet.odds, 100_000, 5000)
    assert bet.lowest_odds == math.ceil(100 / bet.chance) / 100 and bet.gain == pytest.approx(bet.chance * bet.payout - bet.stake)
    assert set(decisions(shown).values()) == {proposal.IN_DOUBLE}
    assert [len(one.picks) for one in desk.tonight(*pair).bets] == [1, 1]  # Without tax the singles pay.


def test_no_double_from_one_game_from_three_bets_or_below_even():
    desk = Desk()
    same = [desk.edge(line(0, odds=1.92), 3), desk.edge(line(0, "q1_total", value=56.5, odds=1.92), 1.5)]
    shown = desk.tonight(*same, choices=TAX)
    assert shown.bets == () and "no second one for a double" in shown.reason
    three = [desk.edge(line(number, odds=1.92), 3) for number in range(1, 4)]
    assert [len(bet.picks) for bet in desk.tonight(*three, choices=TAX).bets] == [2]
    weak = [desk.edge(line(number, odds=1.92), 2) for number in range(4, 6)]  # 1.044 each, 0.960 together after tax.
    assert desk.tonight(*weak, choices=TAX).bets == ()


def test_a_second_double_is_not_proposed_after_the_first_is_placed():
    desk = Desk()
    lines = [desk.edge(line(number, odds=1.92), 3) for number in range(4)]
    shown = desk.show(*lines, choices=TAX)
    place(desk, shown.bets[0])
    after = desk.tonight(*lines, choices=TAX, now=NOW + timedelta(minutes=5))
    assert after.bets == () and after.placed == 1


# --- The fun plan ----------------------------------------------------------------------------------------------


def place(desk, bet, key=None, now=None, *, payout=None):
    """Place a proposed bet as the page does, and give the saved coupon."""
    now = now or NOW + timedelta(minutes=2)
    body = bet.body
    made = coupons.make_coupon(key or f"c{len(desk.entries)}", [coupons.leg_of(leg) for leg in body["legs"]], body["stake"] / 100,
                               (payout or body["payout"]) / 100, now, estimated=False, scores=desk.world.scores, now=now)
    made, _ = proposal.with_origin(made, desk.entries)
    desk.save([bets_store.Change(bets_store.COUPON, made.key, made.body())], now)
    return next(one for one in coupons.read_coupons(desk.entries) if one.key == made.key)


def test_the_fun_plan_is_off_and_apart_and_costs_money():
    desk, fun = Desk(), Choices(fun=True)
    lines = [line(0, grade="B"), line(1)]
    assert desk.tonight(*lines).fun is None
    shown = desk.tonight(*lines, choices=fun)
    assert shown.headline == "Bet nothing tonight" and shown.bets == ()
    assert shown.fun.picks[0].line.fixture_id == "bdl:1" and shown.fun.stake == 1000 and shown.fun.gain < 0
    assert shown.fun.gain == pytest.approx(0.5 * 1950 - 1000)
    assert decisions(shown)[lines[1].key] == proposal.FUN_ONLY
    with_edge = desk.tonight(desk.edge(line(2), 3), *lines, choices=fun)
    assert with_edge.bets and with_edge.fun is None


def test_the_fun_plan_has_one_coupon_a_night_and_three_a_week():
    desk, fun = Desk(), Choices(fun=True)
    shown = desk.show(line(1), choices=fun)
    assert place(desk, shown.fun).origin == FUN
    after = desk.tonight(line(2), choices=fun, now=NOW + timedelta(minutes=9))
    assert after.fun is None and "tonight's coupon" in after.fun_block
    desk = Desk()
    for number, day in enumerate(("2027-02-07", "2027-02-08", "2027-02-09"), 10):
        desk.world.game(number, day)
        leg = replace(desk.world.leg(number, day), origin=FUN)
        desk.coupon(f"fun{number}", [leg], 10, 19, placed=at(day))
    full = desk.tonight(line(1), choices=fun)
    assert full.fun is None and "3 coupons this NBA week" in full.fun_block


def test_the_fun_plan_stays_inside_the_weekly_limit():
    desk, fun = Desk(), Choices(fun=True)
    desk.coupon("own", [desk.world.leg(3, NIGHT)], 45, 80, placed=at(NIGHT, "10:00"))
    assert desk.tonight(line(1), choices=fun).fun.stake == 500
    desk.coupon("own2", [desk.world.leg(4, NIGHT)], 5, 9, placed=at(NIGHT, "10:00"))
    assert desk.tonight(line(1), choices=fun).fun is None


# --- What is stored and whose choice a coupon was --------------------------------------------------------------


def test_the_proposal_is_stored_once_and_again_only_when_it_changes():
    desk = Desk()
    mine = desk.edge(line(), 3)
    desk.show(mine)
    desk.show(mine, now=NOW + timedelta(minutes=1))
    kept = [one for one in desk.entries if one.kind == bets_store.PROPOSAL]
    assert len(kept) == 1 and kept[0].key == NIGHT and kept[0].body["bets"][0]["stake"] == 2000
    desk.show(mine, choices=TAX, now=NOW + timedelta(minutes=2))
    assert len([one for one in desk.entries if one.kind == bets_store.PROPOSAL]) == 2
    assert proposal.in_force(desk.entries, DAY, NOW + timedelta(minutes=1)).revision == 1


def test_a_coupon_that_follows_the_proposal_is_the_programs():
    desk = Desk()
    shown = desk.show(desk.edge(line(), 3))
    saved = place(desk, shown.bets[0])
    assert saved.origin == PROGRAM and saved.proposal == {"night": NIGHT, "revision": 1}
    assert saved.legs[0].shown["chance"] == pytest.approx(0.566) and saved.legs[0].shown["decision"] == proposal.BET


@pytest.mark.parametrize(("change", "payout", "origin"), [
    ({}, 36.0, PROGRAM), ({}, 35.2, OWN), ({"line": 219.5}, 39.0, PROGRAM), ({"line": 221.5}, 39.0, OWN),
    ({"side": "UNDER"}, 39.0, OWN), ({"market": "q1_total", "line": 56.5}, 39.0, OWN)])
def test_a_worse_line_odds_too_low_or_another_side_is_my_own_choice(change, payout, origin):
    desk = Desk()
    desk.show(desk.edge(line(), 3))  # 56.6%: the lowest odds are 1.77.
    leg = replace(desk.world.leg(0, NIGHT), **change)
    made = coupons.make_coupon("c", [leg], 20, payout, NOW + timedelta(minutes=1), estimated=False, scores=desk.world.scores,
                               now=NOW + timedelta(minutes=1))
    assert proposal.with_origin(made, desk.entries)[0].origin == origin


def test_without_a_stored_proposal_or_before_it_the_coupon_is_my_own():
    desk = Desk()
    made = coupons.make_coupon("c", [desk.world.leg(0, NIGHT)], 20, 39, NOW, estimated=False, scores=desk.world.scores, now=NOW)
    assert proposal.with_origin(made, desk.entries)[0].origin == OWN
    desk.show(desk.edge(line(), 3), now=NOW + timedelta(minutes=30))
    assert proposal.with_origin(made, desk.entries)[0].origin == OWN


def test_a_forgotten_coupon_follows_the_proposal_of_its_evening_never_a_new_one():
    desk = Desk()
    desk.show(desk.edge(line(), 3))
    later = at("2027-02-12", "10:00")
    placed, estimated = coupons.default_placed(DAY, [replace(desk.world.leg(0, NIGHT), tipoff=TIP)], desk.world.scores, later)
    made = coupons.make_coupon("c", [desk.world.leg(0, NIGHT)], 20, 39, placed, estimated=estimated, scores=desk.world.scores, now=later)
    marked, _ = proposal.with_origin(made, desk.entries)
    assert marked.origin == PROGRAM and marked.proposal["revision"] == 1
    assert [one for one in desk.entries if one.kind == bets_store.PROPOSAL][-1].revision == 1


def test_a_coupon_placed_after_tipoff_is_my_own():
    desk = Desk()
    desk.show(desk.edge(line(), 3))
    late = TIP + timedelta(minutes=5)
    made = coupons.make_coupon("c", [desk.world.leg(0, NIGHT)], 20, 39, late, estimated=False, scores=desk.world.scores, now=late)
    assert proposal.with_origin(made, desk.entries)[0].origin == OWN


def test_one_leg_of_a_proposed_double_is_not_the_proposal():
    desk = Desk()
    shown = desk.show(*[desk.edge(line(number, odds=1.92), 3) for number in range(2)], choices=TAX)
    leg = coupons.leg_of(shown.bets[0].body["legs"][0])
    made = coupons.make_coupon("c", [leg], 10, 17, NOW, estimated=False, scores=desk.world.scores, now=NOW)
    marked, _ = proposal.with_origin(made, desk.entries)
    assert marked.origin == OWN and marked.legs[0].shown["decision"] == proposal.IN_DOUBLE
    assert place(desk, shown.bets[0]).origin == PROGRAM


# --- Skipped picks ---------------------------------------------------------------------------------------------


def paper(desk, now):
    account = portfolio.read_account(desk.entries, desk.world.scores)
    return proposal.skipped(desk.entries, account.coupons, desk.world.scores, now)


def test_a_skipped_pick_is_settled_on_paper_at_the_stored_odds():
    desk = Desk()
    lines = [desk.edge(line(number), 2 + number) for number in range(2)]
    shown = desk.show(*lines)
    place(desk, next(bet for bet in shown.bets if bet.picks[0].line.fixture_id == "bdl:1"))
    desk.show(*lines, now=NOW + timedelta(minutes=5))
    assert paper(desk, NOW + timedelta(minutes=6)) == []  # Still to be placed.
    after = TIP + timedelta(hours=1)
    waiting = paper(desk, after)
    assert [one.coupon.legs[0].fixture_id for one in waiting] == ["bdl:0"] and waiting[0].result.state == OPEN
    desk.world.game(0, NIGHT, final=(120, 110))
    settled = paper(desk, at("2027-02-11"))[0]
    assert settled.result.state == WON and settled.coupon.odds == pytest.approx(1.95, abs=0.01)
    groups = {(row.name, row.double): row for row in
              portfolio.compare([], [settled], proposal.starts([settled], desk.entries, lines, DEFAULTS))}
    assert groups[portfolio.SKIPPED, False].all.settled == 1


def test_the_last_proposal_before_the_tipoff_counts():
    desk = Desk()
    mine = line()
    desk.show(desk.edge(mine, 3))
    desk.show(replace(mine, line=226.5, side="UNDER"), now=NOW + timedelta(minutes=10))  # The edge is gone.
    assert paper(desk, at("2027-02-11")) == []


def test_a_proposal_shown_after_the_tipoff_changes_nothing():
    desk = Desk()
    mine = desk.edge(line(), 3)
    desk.show(mine)
    desk.show(mine, now=TIP + timedelta(minutes=1))
    assert len(paper(desk, at("2027-02-11"))) == 1


# --- My choices ------------------------------------------------------------------------------------------------


def test_the_tax_and_the_fun_plan_are_remembered_and_best_per_day_only_for_its_evening():
    desk = Desk()
    for name, value in ((proposal.TAX, TAX_12), (proposal.FUN_PLAN, True), (proposal.MODE, PER_DAY)):
        desk.save([proposal.choice_change(desk.entries, name, value, DAY)], NOW)
    assert proposal.read_choices(desk.entries, DAY) == Choices(TAX_12, PER_DAY, True)
    assert proposal.read_choices(desk.entries, DAY + timedelta(days=1)) == Choices(TAX_12, PER_GAME, True)
    assert proposal.choice_change(desk.entries, proposal.TAX, TAX_12, DAY) is None


# --- Nothing from the future -----------------------------------------------------------------------------------


def test_a_past_evening_uses_only_what_was_known_before_its_first_tipoff():
    desk, rows = Desk(), season(100, 1.5)
    mine = desk.edge(line(), 1)
    desk.world.game(6, "2027-02-08", final=(130, 120))
    desk.coupon("won", [desk.world.leg(6, "2027-02-08")], 10, 19, placed=at("2027-02-08"))
    moment = TIP - timedelta(minutes=1)
    late, others = at("2027-02-13"), [(f"x{number}", date(2027, 1, 20)) for number in range(10)]
    before = desk.tonight(mine, clv=[*rows, *(clv_row(*one, None) for one in others)], now=moment)
    # From here on everything is known only later: results, closing lines, second lines, coupons, money and settings.
    desk.world.game(0, NIGHT, final=(140, 130))
    more = [clv_row(*one, 9.0, closed=late - timedelta(hours=1)) for one in others]
    desk.confirm(9000, late)
    desk.save([bets_store.Change(bets_store.SETTING, portfolio.WEEKLY_LIMIT, {"value": 0.10})], late)
    desk.coupon("forgotten", [desk.world.leg(1, NIGHT)], 40, 80, placed=at(NIGHT, "09:00"), now=late, estimated=True)
    body = real_chance.second_body(mine, "Betbook", 230.5, moment)
    desk.save([bets_store.Change(bets_store.LINE, real_chance.second_key(*mine.key, "Betbook"), body, 1)], late)
    again = desk.tonight(mine, clv=[*rows, *more], now=moment)
    assert again == before
    assert proposal.proposal_body(again) == proposal.proposal_body(before)


def test_a_result_counts_for_the_capital_only_from_the_end_of_its_game():
    desk = Desk()
    desk.world.game(6, NIGHT, "13:00", final=(130, 120))
    desk.coupon("afternoon", [desk.world.leg(6, NIGHT)], 100, 200, placed=at(NIGHT, "12:00"))
    mine = desk.edge(line(odds=2.0), 4)
    assert desk.tonight(mine, now=at(NIGHT, "14:00")).money.capital == 100_000
    assert desk.tonight(mine, now=at(NIGHT, "16:30")).money.capital == 110_000


def test_a_loss_never_raises_the_next_stake():
    desk = Desk()
    mine = desk.edge(line(odds=2.0), 1)
    before = desk.tonight(mine).bets[0].stake
    desk.world.game(6, "2027-02-08", final=(90, 80))
    desk.coupon("lost", [desk.world.leg(6, "2027-02-08")], 40, 80, placed=at("2027-02-08"))
    after = desk.tonight(mine)
    assert after.money.capital == 96_000 and after.bets[0].stake <= before


# --- An independent calculation on random evenings -------------------------------------------------------------


def expected(rows, capital, used, limit, keeps, per_day):
    """The rules written again from the task, with lists and full scans instead of the module's own steps."""
    def money(chance, odds, room):
        best = (chance * odds - 1) / (odds - 1) / 4
        return int(min(best, 0.02) * capital / 100 + 1e-7) if best > 0 else 0, int(room / 100 + 1e-7)

    ordered = sorted(rows, key=lambda row: (-round(row["p"], 9), "ABC".index(row["grade"]), -row["ev"], row["place"], row["tip"],
                                            row["game"]))
    room, found = max(0, limit - used), []
    paying = [row for row in ordered if row["p"] > 1 / min(1.95, row["odds"] * keeps) + 1e-9]
    seen = set()
    firsts = [row for row in paying if not (row["game"] in seen or seen.add(row["game"]))]
    for row in firsts[:1] if per_day else firsts:
        want, left = money(row["p"], row["odds"] * keeps, room)
        stake = min(want, left)
        if stake >= 1:
            found.append(((row["key"],), stake * 100))
            room -= stake * 100
    if paying or per_day:
        return found
    seen = set()
    legs = [row for row in ordered if row["p"] > 1 / min(1.95, row["odds"]) + 1e-9 and not (row["game"] in seen or seen.add(row["game"]))][:2]
    if len(legs) == 2:
        chance, odds = legs[0]["p"] * legs[1]["p"], legs[0]["odds"] * legs[1]["odds"] * keeps
        counted = min(1.95, legs[0]["odds"]) * min(1.95, legs[1]["odds"]) * keeps
        if chance * counted > 1 + 1e-9:
            stake = min(money(chance, odds, room))
            if stake >= 1:
                return [((legs[0]["key"], legs[1]["key"]), stake * 100)]
    return []


def test_stakes_and_choice_agree_with_an_independent_calculation():
    rng, places, kinds = random.Random(15), {"full": 0, "q1_total": 1, "q1_home": 2, "q1_away": 3}, set()
    for trial in range(400):
        capital = rng.choice((60, 300, 1000, 2500))
        desk = Desk(capital)
        used = rng.choice((0, 0, 1, 3)) * capital // 100
        if used:
            desk.world.game(9, "2027-02-08")
            desk.coupon("used", [desk.world.leg(9, "2027-02-08")], used, used * 2, placed=at("2027-02-08"))
        lines, rows = [], []
        for number in range(rng.randint(1, 5)):
            tipoff = TIP + timedelta(minutes=30 * rng.randint(0, 6))
            for market in rng.sample(("full", "q1_total", "q1_home", "q1_away"), rng.randint(1, 3)):
                value = {"full": 220.5, "q1_total": 56.5}.get(market, 28.5)
                mine = line(number, market, rng.choice(("OVER", "UNDER")), value, odds=rng.choice((1.8, 1.85, 1.9, 1.95, 2.0)),
                            grade=rng.choice("AB"), ev=rng.choice((0.0, 0.01, 0.02)), tipoff=tipoff, stored=TIP - timedelta(hours=3))
                points = rng.choice((0, 0, 0.5, 1, 1.5, 2, 3))
                if points:
                    desk.edge(mine, points)
                d, reach = (0.022, 5) if market == "full" else (0.048, 3) if market == "q1_total" else (0.067, 2)
                lines.append(mine)
                rows.append({"key": mine.key, "game": mine.fixture_id, "market": market, "grade": mine.grade, "ev": mine.ev_robust,
                             "odds": mine.odds, "p": 0.5 + d * min(points, reach), "tip": tipoff, "place": places[market]})
        tax, per_day = rng.random() < 0.5, rng.random() < 0.25
        shown = desk.tonight(*lines, choices=Choices(TAX_12 if tax else "none", PER_DAY if per_day else PER_GAME))
        got = [(tuple(pick.line.key for pick in bet.picks), bet.stake) for bet in shown.bets]
        wanted = expected(rows, capital * 100, used * 100, 5 * capital, 0.88 if tax else 1.0, per_day)
        assert got == wanted, trial
        kinds.add((len(got[0][0]) if got else 0, len(got) > 1, tax, per_day))
        assert sum(stake for _, stake in got) + used * 100 <= max(5 * capital, used * 100)
        assert all(stake <= 2 * capital for _, stake in got)
        assert len({key[0] for keys, _ in got for key in keys}) == sum(len(keys) for keys, _ in got)
    assert {(0, False, False, False), (1, True, False, False), (2, False, True, False), (1, False, False, True)} <= kinds


def test_the_reason_of_an_own_choice_is_told():
    desk = Desk()
    desk.show(desk.edge(line(), 3))

    def why(payout, placed=NOW):
        made = coupons.make_coupon("c", [desk.world.leg(0, NIGHT)], 20, payout, placed, estimated=False, scores=desk.world.scores,
                                   now=max(NOW, placed))
        return proposal.with_origin(made, desk.entries)[1]

    assert why(39) == "This is the program's proposal."
    assert "only at real odds of 1.77 or more" in why(35)
    assert "no proposal was stored" in why(39, NOW - timedelta(hours=1)) and "after its game had started" in why(39, TIP)


def test_the_chance_of_a_typed_bet_follows_tonights_pick_and_a_worse_line_lowers_it():
    desk = Desk()
    shown = desk.tonight(desk.edge(line(), 2))
    leg = desk.world.leg(0, NIGHT)

    def chance(**change):
        return proposal.leg_chance(replace(leg, **change), shown, VALUES)

    assert chance() == pytest.approx(0.544) and chance(line=221.5) == pytest.approx(0.522)
    assert chance(line=210.5) == chance() and chance(line=250.5) == pytest.approx(0.5 - 0.11)
    assert chance(side="UNDER") == chance(market="q1_total", line=56.5) == 0.5 == proposal.leg_chance(leg, None, VALUES)


DEFAULTS = {"full": 1.85, "q1": 1.80}


def typed_chance(desk, legs, odds, *, shown=None, lines=(), defaults=DEFAULTS, choices=None):
    return proposal.coupon_chance(legs, shown or desk.tonight(choices=choices), VALUES, lines, defaults, odds)


def test_odds_above_the_usual_ones_lower_the_start_of_a_typed_bet():
    desk = Desk()
    leg, q1 = desk.world.leg(0, NIGHT), replace(desk.world.leg(1, NIGHT), market="q1_home")
    for odds in (None, 1.40, 1.85):
        assert typed_chance(desk, [leg], odds) == 0.5
    assert typed_chance(desk, [leg], 1.95) == pytest.approx(0.5 * 1.85 / 1.95)  # The 47% of a bookmaker with 1.95 and 1.76.
    assert typed_chance(desk, [leg], 2.40) == pytest.approx(0.5 * 1.85 / 2.40)
    assert typed_chance(desk, [q1], 1.85) == pytest.approx(0.5 * 1.80 / 1.85)
    # My stored line has its own usual odds, whatever its grade and side.
    stored = [line(odds=1.95, grade="PASS", side="UNDER"), line(1, "q1_home", value=28.5, odds=1.90)]
    assert typed_chance(desk, [leg], 1.95, lines=stored) == 0.5 == typed_chance(desk, [q1], 1.90, lines=stored)
    # With 12% tax real odds of 1.628 are 1.85 before tax.
    assert typed_chance(desk, [leg], 1.628, choices=TAX) == pytest.approx(0.5)
    assert typed_chance(desk, [leg], 1.95 * 0.88, choices=TAX) == pytest.approx(0.5 * 1.85 / 1.95)
    # A double compares the products, and each bet takes the same part of the difference.
    assert typed_chance(desk, [leg, q1], 1.85 * 1.80) == pytest.approx(0.25)
    assert typed_chance(desk, [leg, q1], 4.0) == pytest.approx(0.25 * 1.85 * 1.80 / 4.0)
    assert proposal.start_chance([1.85, 1.80], 4.0) == pytest.approx(0.5 * math.sqrt(1.85 * 1.80 / 4.0))


def test_the_line_is_added_to_the_lowered_start():
    desk = Desk()
    mine = desk.edge(line(odds=1.85), 2)
    shown, leg, other = desk.tonight(mine), desk.world.leg(0, NIGHT), desk.world.leg(1, NIGHT)
    start = 0.5 * 1.85 / 1.95
    assert typed_chance(desk, [leg], 1.95, shown=shown, lines=[mine]) == pytest.approx(start + 0.044)
    assert typed_chance(desk, [replace(leg, line=250.5)], 1.95, shown=shown, lines=[mine]) == pytest.approx(start - 0.11)
    each = proposal.start_chance([1.85, 1.85], 3.8)
    assert typed_chance(desk, [leg, other], 3.8, shown=shown, lines=[mine]) == pytest.approx((each + 0.044) * each)
    assert typed_chance(desk, [replace(leg, line=250.5)], 40, shown=shown, lines=[mine]) == 0  # Never below 0.


def test_the_portfolio_uses_the_start_of_the_form_with_the_tax_chosen_when_the_coupon_was_typed():
    desk = Desk()
    leg, q1 = desk.world.leg(0, NIGHT), desk.world.leg(1, NIGHT, "q1_home", line=28.5)
    stored = [line(odds=1.95, grade="PASS", side="UNDER")]
    odds, night = {"even": 1.85, "low": 1.40, "high": 2.40, "double": 4.0}, NOW - timedelta(hours=1)

    def starts(lines=()):
        account = portfolio.read_account(desk.entries, desk.world.scores)
        return proposal.starts(account.coupons, desk.entries, lines, DEFAULTS)

    for key, value in odds.items():
        desk.coupon(key, [leg, q1] if key == "double" else [leg], 10, 10 * value, placed=night)
    first = starts()
    for key, value in odds.items():
        legs = [leg, q1] if key == "double" else [leg]
        assert first[key] ** len(legs) == pytest.approx(typed_chance(desk, legs, value))  # What the form showed.
    assert first["even"] == first["low"] == 0.5 and first["high"] == pytest.approx(0.5 * 1.85 / 2.40)
    assert starts(stored)["high"] == pytest.approx(0.5 * 1.95 / 2.40)  # The odds of my own line for the game.

    desk.save([proposal.choice_change(desk.entries, proposal.TAX, proposal.TAX_12, date.fromisoformat(NIGHT))], NOW)
    assert starts() == first  # A tax chosen later does not change the coupons typed before.
    desk.coupon("taxed", [leg], 10, 24, placed=night, now=NOW + timedelta(minutes=5))
    assert starts()["taxed"] == pytest.approx(0.5 * 1.85 / (2.40 / 0.88))
    assert starts()["taxed"] == pytest.approx(typed_chance(desk, [leg], 2.40, choices=TAX))


def test_the_picks_i_skipped_start_at_an_even_chance_also_after_tax():
    desk = Desk()
    desk.save([proposal.choice_change(desk.entries, proposal.TAX, proposal.TAX_12, date.fromisoformat(NIGHT))],
              NOW - timedelta(minutes=1))
    mine = [desk.edge(line(number), 6) for number in range(2)]
    desk.show(*mine)
    left = paper(desk, TIP + timedelta(hours=1))
    assert left and {round(value, 3) for value in proposal.starts(left, desk.entries, mine, DEFAULTS).values()} == {0.5}


@pytest.mark.parametrize("choices", (Choices(), TAX))
@pytest.mark.parametrize("bets", (1, 2))
def test_a_coupon_without_an_edge_never_looks_profitable_because_of_its_odds(choices, bets):
    desk, rng = Desk(), random.Random(54)
    markets = ("full", "q1_total", "q1_home", "q1_away")
    for _ in range(400):
        legs = [replace(desk.world.leg(number, NIGHT), market=rng.choice(markets), side=rng.choice(("OVER", "UNDER")),
                        line=rng.choice((None, 20.5, 220.5, 300.5))) for number in range(bets)]
        # Settings and Inputs accept odds from 1.01 to 10, so also usual odds that no equal sides can have.
        stored = [line(number, leg.market, odds=round(rng.uniform(1.01, rng.choice((2, 10))), 2), grade=rng.choice(("A", "B", "PASS")))
                  for number, leg in enumerate(legs) if rng.random() < 0.5]
        defaults = {name: round(rng.uniform(1.01, rng.choice((2, 10))), 2) for name in DEFAULTS}
        shown = desk.tonight(*stored, choices=choices)
        assert all(pick.chance.p == 0.5 for pick in shown.picks)
        last = 1.0
        for odds in sorted(rng.choice((rng.uniform(1.01, 4), rng.uniform(1.01, 100))) for _ in range(12)):
            chance = typed_chance(desk, legs, odds, shown=shown, lines=stored, defaults=defaults)
            assert 0 <= chance <= last <= 1 and chance * odds <= 1 + 1e-9
            last = chance


def test_tonights_proposals_keep_the_numbers_of_the_stored_odds():
    """Literal values from before the form looked at the odds: chance, real odds, stake and payout."""
    expected = {
        (1.85, 0, "none"): (0.5, 1.85),
        (1.85, 2, "none"): (0.544, 1.85, 100, 185),
        (1.85, 4, "none"): (0.588, 1.85, 2000, 3700),
        (1.95, 0, "none"): (0.5, 1.95),
        (1.95, 2, "none"): (0.544, 1.95, 1600, 3120),
        (1.95, 4, "none"): (0.588, 1.95, 2000, 3900),
        (2.1, 0, "none"): (0.5, 2.1),
        (2.1, 2, "none"): (0.544, 2.1, 2000, 4200),
        (2.1, 4, "none"): (0.588, 2.1, 2000, 4200),
        (1.85, 0, "12"): (0.5, 1.628),
        (1.85, 2, "12"): (0.544, 1.628),
        (1.85, 4, "12"): (0.588, 1.628),
        (1.95, 0, "12"): (0.5, 1.716),
        (1.95, 2, "12"): (0.544, 1.716),
        (1.95, 4, "12"): (0.588, 1.716, 300, 515),
        (2.1, 0, "12"): (0.5, 1.848),
        (2.1, 2, "12"): (0.544, 1.848, 100, 185),
        (2.1, 4, "12"): (0.588, 1.848, 2000, 3696),
    }
    for (odds, points, tax), numbers in expected.items():
        desk = Desk()
        shown = desk.tonight(desk.edge(line(odds=odds), points), choices=Choices(tax=tax))
        pick, = shown.picks
        assert (round(pick.chance.p, 6), round(pick.odds, 6), *((shown.bets[0].stake, shown.bets[0].payout) if shown.bets else ())
                ) == numbers


def test_the_distance_to_an_edge_is_shown_for_each_group():
    desk = Desk()
    shown = desk.tonight(line(odds=1.85), choices=TAX)
    rows = {row.state.group: row for row in proposal.distances(shown, VALUES, {"full": 1.95, "q1": 1.85})}
    assert rows["full"].odds == 1.85 and rows["q1_total"].odds == 1.85
    assert rows["full"].single == pytest.approx((1 / (1.85 * 0.88) - 0.5) / 0.022) and not rows["full"].possible
    chance = 0.5 + 0.022 * rows["full"].double
    assert chance ** 2 * 1.85 ** 2 * 0.88 == pytest.approx(1)
    free = proposal.distances(desk.tonight(line(odds=1.85)), VALUES, {"full": 1.95, "q1": 1.85})
    assert free[0].double is None and free[0].possible


# --- After the independent review ------------------------------------------------------------------------------


def test_no_double_after_the_single_of_the_evening_or_beside_one_that_has_begun():
    desk = Desk()
    single = desk.edge(line(0, "q1_home", value=28.5, odds=1.95), 2)  # 63.4%: pays also after the tax.
    pair = [desk.edge(line(number, odds=1.92), 3) for number in (1, 2)]
    shown = desk.show(single, *pair, choices=TAX)
    assert shown.headline == "One single tonight"
    place(desk, shown.bets[0])
    after = desk.show(single, *pair, choices=TAX, now=NOW + timedelta(minutes=5))
    assert (after.bets, after.headline) == ((), "Bet nothing more tonight")
    assert after.reason == "The picks that are left have an edge before the tax, but not after it."
    other = Desk()
    early = replace(other.edge(line(0, "q1_home", value=28.5, odds=1.95), 2), tipoff=NOW - timedelta(minutes=1))
    pair = [other.edge(line(number, odds=1.92), 3) for number in (1, 2)]
    assert other.tonight(early, *pair, choices=TAX).bets == ()


def test_a_double_does_not_live_on_high_odds():
    """Two bets of 54.4% at 2.05 would earn after the tax; counted at 1.95 they do not."""
    desk = Desk()
    pair = [desk.edge(line(number, odds=2.05), 2) for number in range(2)]
    shown = desk.tonight(*pair, choices=TAX)
    assert proposal.make_bet(shown.picks, 1000, 0.88).gain > 0 and shown.bets == ()
    assert "not even two together in a double" in shown.reason
    rows = {row.state.group: row for row in proposal.distances(shown, VALUES, {"full": 1.95, "q1": 1.85})}
    assert (0.5 + 0.022 * rows["full"].double) ** 2 * 1.95 ** 2 * 0.88 == pytest.approx(1)
    enough = [desk.edge(line(number, odds=2.05), 2.25) for number in (2, 3)]  # 55.0%.
    bet, = desk.tonight(*enough, choices=TAX).bets
    assert bet.odds == pytest.approx(2.05 ** 2 * 0.88)  # The stake and the payout follow the real odds.


def test_the_reason_names_what_really_stops_a_double():
    desk = Desk()
    pair = [desk.edge(line(number, odds=1.92), 3) for number in range(2)]
    assert "Best per day allows no double" in desk.tonight(*pair, choices=replace(TAX, mode=PER_DAY)).reason
    assert "no second one for a double" in desk.tonight(pair[0], choices=TAX).reason
    weak = [desk.edge(line(number, odds=1.92), 2) for number in range(2, 4)]
    assert "not even two together in a double" in desk.tonight(*weak, choices=TAX).reason


def test_a_proposal_that_was_taken_back_is_in_force_no_more():
    desk = Desk()
    mine = desk.edge(line(), 3)
    desk.show(mine)
    desk.show(replace(mine, grade="C"), now=NOW + timedelta(minutes=10))
    desk.show(replace(mine, grade="C"), now=NOW + timedelta(minutes=11))
    kept = [one for one in desk.entries if one.kind == bets_store.PROPOSAL]
    assert [len(one.body["picks"]) for one in kept] == [1, 0]  # Stored once.
    now = NOW + timedelta(minutes=20)
    made = coupons.make_coupon("c", [desk.world.leg(0, NIGHT)], 20, 39, now, estimated=False, scores=desk.world.scores, now=now)
    assert proposal.with_origin(made, desk.entries)[0].origin == OWN
    assert paper(desk, at("2027-02-11")) == []


def test_a_proposal_taken_back_after_the_tipoff_still_counts_as_skipped():
    desk = Desk()
    mine = desk.edge(line(), 3)
    desk.show(mine)
    desk.show(replace(mine, grade="C"), now=TIP + timedelta(minutes=10))
    assert len(paper(desk, at("2027-02-11"))) == 1


def test_a_pick_i_bet_in_my_own_way_is_not_skipped():
    desk = Desk()
    lines = [desk.edge(line(number), 3) for number in range(2)]
    desk.show(*lines)
    desk.coupon("own", [desk.world.leg(0, NIGHT, line=221.5)], 20, 39, placed=NOW + timedelta(minutes=5))  # A worse line.
    assert coupons.read_coupons(desk.entries)[0].origin == OWN
    assert [one.coupon.legs[0].fixture_id for one in paper(desk, at("2027-02-11"))] == ["bdl:1"]


def test_the_fun_coupon_counts_also_when_it_was_saved_as_my_own_choice():
    desk, fun = Desk(), Choices(fun=True)
    desk.show(line(1), choices=fun)
    desk.coupon("own", [desk.world.leg(1, NIGHT, line=222.5)], 10, 19, placed=NOW + timedelta(minutes=5))
    after = desk.tonight(line(1), line(2), choices=fun, now=NOW + timedelta(minutes=9))
    assert coupons.read_coupons(desk.entries)[0].origin == OWN
    assert after.fun is None and "tonight's coupon" in after.fun_block and after.fun_placed == 1


def test_checking_both_lines_holds_only_for_the_line_of_mine_that_i_checked():
    desk = Desk()
    mine = line()
    desk.second(mine, 226.5, checked=True)
    assert desk.tonight(mine).picks[0].chance.p > 0.5
    moved = replace(mine, line=214.5, entered=mine.entered + timedelta(minutes=3))  # Now 12 points apart, still in 10 minutes.
    assert desk.tonight(moved).picks[0].chance.verdict == real_chance.CHECK_BOTH
    assert desk.tonight(moved).picks[0].chance.p == 0.5
