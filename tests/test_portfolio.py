"""My money: the balance, Sunday confirmations, forgotten coupons, the weekly limit, the comparison and the range."""

import random
from collections import defaultdict
from dataclasses import replace
from datetime import date, timedelta

import pytest
from bets_world import Bets, World, at

from nba_win_estimator import bets_store
from nba_win_estimator.app import coupons, portfolio
from nba_win_estimator.app.coupons import FUN, LOST, OWN, PROGRAM, REFUNDED, WON
from nba_win_estimator.app.portfolio import CORRECTION, PAYMENT
from nba_win_estimator.bets_store import BALANCE, MONEY, Change

SAT, SUN, MON = "2027-01-09", "2027-01-10", "2027-01-11"  # 10 January 2027 is a Sunday.


EVEN = defaultdict(lambda: 0.5)  # Every bet starts at 50%.


class Money(Bets):
    """Coupons and payments with the account they give."""

    def account(self):
        return portfolio.read_account(self.entries, self.world.scores)

    def now(self, moment):
        return portfolio.picture(self.account(), coupons.nba_date(moment), now=moment)

    def on(self, day: str):
        return portfolio.picture(self.account(), date.fromisoformat(day))

    def pay(self, key: str, amount: float, moment, now=None, *, out: bool = False) -> None:
        self.save([Change(MONEY, key, portfolio.payment_body(amount, out=out, at=moment, now=now or moment))], now or moment)

    def confirm(self, key: str, seen: float, moment, treatment: str = PAYMENT) -> int:
        """Confirm what the accounts hold; returns the saved difference in grosz."""
        explained, _ = portfolio.expected(self.account(), moment)
        difference = round(seen * 100) - explained
        self.save([Change(BALANCE, key, portfolio.confirmation_body(moment, round(seen * 100), difference, treatment))], moment)
        return difference

    def add_late(self, key, legs, stake, payout, *, placed, now, treatments=None):
        """Type a forgotten coupon as the page does: preview, then save it with the changed confirmations."""
        made = coupons.make_coupon(key, tuple(legs), stake, payout, placed, estimated=True, scores=self.world.scores, now=now)
        change = Change(bets_store.COUPON, key, made.body())
        shown = portfolio.preview(self.entries, [change], self.world.scores, now)
        self.save([change, *portfolio.confirmation_changes(shown.after, treatments, [new.key for _, new in shown.changes])], now)
        return shown


@pytest.fixture
def world() -> World:
    world = World()
    world.game(0, SAT, final=(120, 110))
    world.game(1, SAT, "22:30", final=(120, 110))
    world.game(2, SUN, "15:30", final=(120, 110))
    world.game(3, SUN, "19:00")
    world.game(4, MON)
    return world


@pytest.fixture
def money(world) -> Money:
    return Money(world)


def won(money: Money, key: str, number: int, day: str, stake: float, payout: float, **more):
    return money.coupon(key, [money.world.leg(number, day, side="OVER")], stake, payout, **more)


def lost(money: Money, key: str, number: int, day: str, stake: float, payout: float, **more):
    return money.coupon(key, [money.world.leg(number, day, side="UNDER")], stake, payout, **more)


# --- Balance and confirmations ---------------------------------------------------------------------------------


def test_a_top_up_changes_the_balance_and_never_the_profit(money):
    money.pay("m1", 500, at(SAT))
    won(money, "c", 0, SAT, 10, 18.5, placed=at(SAT, "18:00"))
    before = money.on(SAT)
    money.pay("m2", 200, at(SUN))
    after = money.on(SUN)
    assert (before.balance, before.profit, before.paid) == (50850, 850, 50000)
    assert (after.balance, after.profit, after.paid) == (70850, 850, 70000)
    assert portfolio.tally(after.coupons).per_100 == portfolio.tally(before.coupons).per_100 == pytest.approx(85)
    money.pay("m3", 100, at(MON), out=True)
    assert (money.on(MON).balance, money.on(MON).paid_in, money.on(MON).paid_out) == (60850, 70000, 10000)


def test_open_stakes_are_in_the_balance_and_shown_apart(money):
    money.pay("m1", 500, at(SAT))
    won(money, "c", 3, SUN, 10, 18.5, placed=at(SUN, "18:00"))
    shown = money.now(at(SUN, "18:30"))
    assert (shown.balance, shown.open_stakes, shown.profit) == (50000, 1000, 0)
    assert portfolio.expected(money.account(), at(SUN, "18:30")) == (49000, 1000)  # What the bookmaker shows.


def test_the_first_confirmation_is_the_starting_money(money):
    assert money.now(at(SUN)).capital is None and not money.account().started
    assert money.confirm("b1", 500, at(SUN)) == 50000
    shown = money.now(at(SUN))
    assert (shown.balance, shown.paid_in, shown.profit, shown.capital) == (50000, 50000, 0, 50000)


@pytest.mark.parametrize(("treatment", "expected"), [(PAYMENT, (53000, 0)), (CORRECTION, (50000, 3000))])
def test_a_difference_is_a_payment_or_a_named_correction(money, treatment, expected):
    money.confirm("b1", 500, at(SAT))
    assert money.confirm("b2", 530, at(SUN), treatment) == 3000
    shown = money.now(at(SUN))
    assert (shown.paid_in, shown.corrections) == expected and shown.balance == 53000 and shown.profit == 0


def test_a_negative_difference_is_money_paid_out(money):
    money.confirm("b1", 500, at(SAT))
    money.confirm("b2", 420, at(SUN))
    shown = money.now(at(SUN))
    assert (shown.paid_out, shown.balance) == (8000, 42000)


def test_an_open_stake_is_no_difference(money):
    money.confirm("b1", 500, at(SAT))
    won(money, "c", 3, SUN, 20, 37, placed=at(SUN, "11:00"))
    assert money.confirm("b2", 480, at(SUN, "12:00")) == 0
    assert money.now(at(SUN, "12:00")).capital == 50000


def test_capital_is_the_confirmed_balance_and_the_profit_since(money, world):
    money.confirm("b1", 500, at(SAT))
    lost(money, "a", 0, SAT, 10, 18.5, placed=at(SAT, "18:00"))
    assert money.now(at(SUN)).capital == 49000
    money.pay("in", 100, at(SUN, "13:00"))
    assert money.now(at(SUN, "13:00")).capital == 49000  # Not before I confirm it.
    money.pay("out", 50, at(SUN, "13:30"), out=True)
    assert money.now(at(SUN, "13:30")).capital == 44000  # At once.
    assert money.confirm("b2", 540, at(SUN, "14:00")) == 0
    assert money.now(at(SUN, "14:00")).capital == 54000


# --- Forgotten coupons -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("result", [WON, LOST])
def test_a_forgotten_coupon_before_a_confirmation_is_not_counted_twice(money, result):
    """The accounts held what they held: the coupon changes the difference, not the confirmed balance."""
    money.confirm("b1", 500, at("2027-01-08"))
    seen = 508.5 if result == WON else 490
    assert money.confirm("b2", seen, at(SUN)) == round(seen * 100) - 50000  # Saved as paid in or out by mistake.
    before = money.now(at(SUN, "13:00"))
    side = "OVER" if result == WON else "UNDER"
    shown = money.add_late("c", [money.world.leg(0, SAT, side=side)], 10, 18.5, placed=at(SAT, "18:59"), now=at(SUN, "13:00"))
    (old, new), = shown.changes
    assert (old.difference, new.difference) == (before.balance - 50000, 0)
    assert shown.balance_before == shown.balance_after
    after = money.now(at(SUN, "13:00"))
    assert after.balance == before.balance and after.capital == before.capital
    assert (after.paid, after.profit) == (50000, 850 if result == WON else -1000)
    assert not any(one.outdated for one in money.account().confirmations)


def test_a_forgotten_coupon_that_was_open_at_the_confirmation_counts_there_as_open(money):
    money.confirm("b1", 500, at("2027-01-08"))
    money.confirm("b2", 490, at(SAT, "18:30"))  # 10 were staked already, and I forgot to type it.
    shown = money.add_late("c", [money.world.leg(0, SAT)], 10, 18.5, placed=at(SAT, "18:00"), now=at(SUN))
    (_, new), = shown.changes
    assert new.difference == 0 and new.balance == 50000
    assert money.now(at(SUN)).balance == 50850


def test_a_forgotten_coupon_after_the_last_confirmation_changes_no_confirmation(money):
    money.confirm("b1", 500, at("2027-01-08"))
    shown = money.add_late("c", [money.world.leg(0, SAT)], 10, 18.5, placed=at(SAT, "18:59"), now=at(SUN))
    assert shown.changes == () and (shown.balance_before, shown.balance_after) == (50000, 50850)


def test_only_the_first_confirmation_after_a_forgotten_coupon_changes(money):
    money.confirm("b1", 500, at("2027-01-08"))
    money.confirm("b2", 490, at(SUN))
    money.confirm("b3", 490, at(MON))
    shown = money.add_late("c", [money.world.leg(0, SAT, side="UNDER")], 10, 18.5, placed=at(SAT, "18:59"), now=at(MON, "13:00"))
    assert [(old.key, old.difference, new.difference) for old, new in shown.changes] == [("b2", -1000, 0)]
    assert money.now(at(MON, "13:00")).balance == 49000


def test_a_difference_that_appears_can_be_named_a_correction(money):
    money.confirm("b1", 500, at("2027-01-08"))
    money.confirm("b2", 500, at(SUN))
    money.add_late("c", [money.world.leg(0, SAT, side="UNDER")], 10, 18.5, placed=at(SAT, "18:59"), now=at(SUN, "13:00"),
                   treatments={"b2": CORRECTION})
    shown = money.now(at(SUN, "13:00"))
    assert (shown.corrections, shown.profit, shown.balance, shown.paid_in) == (1000, -1000, 50000, 50000)


def test_a_later_score_correction_is_noticed_beside_the_confirmed_balance(money, world):
    money.confirm("b1", 500, at("2027-01-08"))
    won(money, "c", 0, SAT, 10, 18.5, placed=at(SAT, "18:00"))
    assert money.confirm("b2", 508.5, at(SUN)) == 0
    world.game(0, SAT, final=(100, 110))
    last = money.account().confirmations[-1]
    assert last.outdated and last.difference == 1850 and last.saved_difference == 0
    assert money.now(at(SUN)).balance == 50850  # The money I saw stays true.
    money.save(portfolio.confirmation_changes(money.account(), {"b2": CORRECTION}), at(SUN, "13:00"))
    assert not money.account().confirmations[-1].outdated


def test_a_forgotten_payment_before_a_confirmation_explains_its_difference(money):
    money.confirm("b1", 500, at(SAT))
    money.confirm("b2", 600, at(SUN), CORRECTION)
    change = Change(MONEY, "m", portfolio.payment_body(100, out=False, at=at(SAT, "20:00"), now=at(SUN, "13:00")))
    shown = portfolio.preview(money.entries, [change], money.world.scores, at(SUN, "13:00"))
    assert [(old.difference, new.difference) for old, new in shown.changes] == [(10000, 0)]
    assert shown.balance_after == shown.balance_before == 60000


def test_a_result_that_is_not_sure_stands_in_the_way_of_a_confirmation(money, world):
    won(money, "playing", 3, SUN, 10, 18.5, placed=at(SUN, "11:00"))
    won(money, "tomorrow", 4, MON, 10, 18.5, placed=at(SUN, "11:00"))
    won(money, "done", 0, SAT, 10, 18.5, placed=at(SAT, "11:00"))

    def waiting(moment):
        return [one.coupon.key for one in portfolio.in_the_way(money.account(), moment)]

    assert waiting(at(SUN, "18:00")) == []
    assert waiting(at(SUN, "19:30")) == ["playing"]
    world.game(3, SUN, final=(120, 110))
    assert waiting(at(SUN, "20:30")) == ["playing"]  # Its end is not before this moment by the clock of the page.
    assert waiting(at(SUN, "21:30")) == []
    world.game(3, SUN, state="postponed")
    assert waiting(at(SUN, "21:30")) == []


# --- As of a date ----------------------------------------------------------------------------------------------


def test_the_past_is_shown_from_all_events_by_their_own_dates(money, world):
    money.confirm("b1", 500, at("2027-01-08"))
    won(money, "tomorrow", 3, SUN, 20, 37, placed=at(SAT, "12:00"))
    world.game(3, SUN, final=(120, 110))
    money.add_late("old", [world.leg(1, SAT, side="UNDER")], 10, 18.5, placed=at(SAT, "18:59"), now=at(MON))
    saturday = money.on(SAT)
    assert (saturday.balance, saturday.open_stakes, saturday.profit) == (49000, 2000, -1000)
    assert saturday.added_later == 1 and saturday.capital == 49000
    assert money.on("2027-01-08").coupons == ()
    assert money.on(SUN).balance == 50700
    today = money.now(at(MON))
    assert today.balance == 50700 and len(today.coupons) == 2


def test_a_game_that_ends_after_midnight_in_new_york_belongs_to_its_night(money):
    won(money, "c", 1, SAT, 10, 18.5, placed=at(SAT, "18:00"))  # Tipoff 22:30, over at 00:30.
    assert money.on(SAT).profit == 850


# --- The weekly limit ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("day", "start"), [("2027-01-09", "2027-01-03"), ("2027-01-10", "2027-01-10"), ("2027-01-16", "2027-01-10"),
                                            ("2027-01-17", "2027-01-17"), ("2027-03-14", "2027-03-14")])
def test_an_nba_week_runs_from_sunday_to_saturday(day, start):
    first, last = portfolio.week_of(date.fromisoformat(day))
    assert first == date.fromisoformat(start) and last - first == timedelta(days=6)
    assert first.weekday() == 6 and last.weekday() == 5


def test_the_weekly_limit_starts_anew_on_sunday(money):
    money.confirm("b1", 1000, at("2027-01-08"))
    won(money, "sat", 0, SAT, 30, 55, placed=at(SAT, "18:00"))
    saturday = money.on(SAT)
    assert (saturday.week_used, saturday.week_limit) == (3000, 5125) and saturday.week_left == 2125
    sunday = money.now(at(SUN, "10:00"))
    assert (sunday.week_used, sunday.week_left) == (0, 5125)


def test_a_sunday_evening_in_poland_and_a_late_game_stay_in_the_right_week(money):
    """The Saturday game of 22:30 in New York starts on Sunday morning in Poland and counts to the old week."""
    money.confirm("b1", 1000, at("2027-01-08"))
    won(money, "late", 1, SAT, 30, 55, placed=at(SAT, "22:00"))
    assert money.on(SAT).week_used == 3000
    assert money.now(at(SUN, "00:15")).week_used == 0


def test_a_coupon_counts_in_the_week_of_its_game_and_a_refund_still_counts(money, world):
    money.confirm("b1", 1000, at("2027-01-08"))
    won(money, "ahead", 3, SUN, 30, 55, placed=at(SAT, "12:00"))
    assert money.on(SAT).week_used == 0 and money.on(SUN).week_used == 3000
    world.game(3, SUN, state="canceled")
    assert money.on(SUN).week_used == 3000 and money.on(SUN).profit == 0


def test_the_limit_in_force_on_a_date_is_used_for_that_date(money):
    money.confirm("b1", 1000, at("2027-01-08"))
    money.save([bets_store.setting_change((), portfolio.WEEKLY_LIMIT, 0.02)], at(SUN))
    assert money.on(SAT).week_limit == 5000 and money.on(SUN).week_limit == 2000


def test_a_confirmation_is_due_every_sunday(money):
    assert portfolio.confirmation_due(money.account(), at(SAT))
    money.confirm("b1", 500, at(SAT))
    assert not portfolio.confirmation_due(money.account(), at(SAT, "23:00"))
    assert portfolio.confirmation_due(money.account(), at(SUN, "00:10"))
    money.confirm("b2", 500, at(SUN))
    assert not portfolio.confirmation_due(money.account(), at("2027-01-16"))


# --- What the coupons earned -----------------------------------------------------------------------------------


def _many(world: World, count: int, *, origin: str = OWN, wins: int = 0, late: bool = False, stake: float = 10,
          payout: float = 18.5) -> Money:
    """``count`` finished singles, one a day from 1 November, the first ``wins`` of them won."""
    money = Money(world)
    for number in range(count):
        day = (date(2026, 11, 1) + timedelta(days=number)).isoformat()
        world.game(100 + number, day, final=(120, 110))
        side = "OVER" if number < wins else "UNDER"
        placed = at(day, "18:00")
        money.coupon(f"c{number:03}", [world.leg(100 + number, day, side=side, origin=origin)], stake, payout, placed=placed,
                     now=placed + timedelta(days=2) if late else placed)
    return money


def test_the_numbers_of_the_portfolio(money, world):
    won(money, "a", 0, SAT, 10, 18.5, placed=at(SAT, "18:00"))
    lost(money, "b", 1, SAT, 30, 55.5, placed=at(SAT, "18:00"))
    lost(money, "c", 2, SUN, 20, 40, placed=at(SUN, "12:00"))
    money.coupon("d", [world.leg(2, SUN, line=230)], 50, 95, placed=at(SUN, "12:00"))
    got = portfolio.tally(money.now(at(MON)).coupons)
    assert (got.won, got.lost, got.refunded, got.staked, got.profit) == (1, 2, 1, 6000, -4150)
    assert got.per_100 == pytest.approx(-4150 / 60) and got.rate == pytest.approx(1 / 3)
    assert got.needed == pytest.approx(3 / (1.85 + 1.85 + 2.0))
    assert got.drop == 4150


def test_the_biggest_drop_is_from_the_best_point(world):
    money = _many(world, 6, wins=3)
    got = portfolio.tally(money.now(at("2026-12-01")).coupons)
    assert got.drop == 3000 and got.profit == 2550 - 3000


def test_the_comparison_keeps_singles_doubles_and_late_coupons_apart(world):
    money = _many(world, 3, origin=PROGRAM, wins=2)
    day = "2026-11-01"
    now = at("2026-12-01")
    own = [world.leg(100, day), world.leg(101, "2026-11-02")]
    money.coupon("own", own, 10, 34, placed=at(day, "18:00"), now=now)
    money.coupon("fun", [world.leg(100, day, origin=FUN)], 5, 9, placed=at(day, "18:00"))
    mixed = [world.leg(100, day, origin=PROGRAM), world.leg(101, "2026-11-02")]
    money.coupon("mixed", mixed, 10, 34, placed=at(day, "18:00"))
    paper = money.now(now).coupons[:1]
    groups = {(group.name, group.double): group for group in portfolio.compare(money.now(now).coupons, paper, EVEN)}
    assert set(groups) == {(PROGRAM, False), (OWN, False), (OWN, True), (FUN, False), (portfolio.SKIPPED, False)}
    assert groups[PROGRAM, False].all.settled == 3 and groups[PROGRAM, False].all.profit == 2 * 850 - 1000
    doubles = groups[OWN, True]
    assert (doubles.all.settled, doubles.in_time.settled) == (2, 1) and doubles.label == "Your own choices: doubles"
    assert groups[OWN, False].all.settled == 0 and groups[OWN, False].reading.state == portfolio.TOO_EARLY


def test_a_bet_on_the_winner_is_in_the_money_and_in_no_rate_or_simulation(world):
    money = _many(world, 40, wins=20)
    money.pay("m", 1000, at("2026-11-01"))
    before = money.on("2026-12-10")
    leg = replace(world.leg(139, "2026-12-10"), market="winner", side="HOME")
    money.coupon("test", [leg], 100, 900, placed=at("2026-12-10", "18:00"))
    shown = money.on("2026-12-10")
    staked = sum(one.coupon.stake for one in shown.coupons if one.coupon.winner)
    assert staked == 10_000 and shown.week_used == before.week_used + staked and shown.balance != before.balance
    assert portfolio.tally(portfolio.proven(shown.coupons)) == portfolio.tally(before.coupons)
    groups = {(group.name, group.double): group for group in portfolio.compare(shown.coupons, (), EVEN)}
    assert groups[OWN, False] == {(one.name, one.double): one for one in portfolio.compare(before.coupons, (), EVEN)}[OWN, False]
    row = groups[portfolio.TEST, False]
    assert (row.label, row.all.settled, row.reading.read_at) == ("Winner (test)", 1, 0)
    first, again = portfolio.season_range(before, EVEN), portfolio.season_range(shown, EVEN)
    assert again.coupons == first.coupons and again.recent == first.recent
    assert again.middle - first.middle == pytest.approx(shown.balance - before.balance, abs=1)


def test_player_bets_and_pairs_share_the_balance_and_stand_apart(world):
    money = _many(world, 40, wins=20)
    money.pay("m", 1000, at("2026-11-01"))
    before, day = money.on("2026-12-10"), "2026-12-10"
    who = {"athlete_id": "p1", "name": "A. Player", "team": "BOS", "statistic": "PTS"}
    leg = world.leg(139, day)
    money.coupon("test", [replace(leg, market="player", line=20.5, player=who)], 100, 900, placed=at(day, "18:00"))
    money.result("test", WON, day, at(day, "23:30"))
    price = {"bookmaker": "B", "odds": 2.1, "taxed": False}
    made = coupons.make_pair("t", [(leg, 5000, 10500, price), (replace(leg, side="UNDER"), 5000, 10500, price)], scores=world.scores,
                             now=at(day, "18:00"))
    money.save([Change(bets_store.COUPON, one.key, one.body()) for one in made], at(day, "18:00"))
    shown = money.on(day)
    kinds = {kind.name: kind for kind in portfolio.kinds(shown.coupons)}
    assert (kinds[coupons.PLAYERS].count, kinds[coupons.PLAYERS].profit) == (1, 80_000)
    pairs = kinds[coupons.PAIR]
    assert (pairs.count, pairs.settled, pairs.staked, pairs.profit) == (1, 1, 10_000, 500)
    assert sum(kind.profit for kind in kinds.values()) == shown.profit and shown.balance == before.balance + 80_500
    assert portfolio.compare(shown.coupons, (), EVEN) == portfolio.compare(before.coupons, (), EVEN)
    assert portfolio.tally(portfolio.proven(shown.coupons)) == portfolio.tally(before.coupons)
    first, again = portfolio.season_range(before, EVEN), portfolio.season_range(shown, EVEN)
    assert (again.coupons, again.recent) == (first.coupons, first.recent)


def test_there_is_no_verdict_below_100_settled_coupons(world):
    money = _many(world, 99, wins=99)
    shown = money.now(at("2027-05-01"))
    assert portfolio.read_group(shown.coupons, EVEN) == portfolio.Reading()
    money = _many(world, 100, wins=100)
    assert portfolio.read_group(money.now(at("2027-05-01")).coupons, EVEN) == portfolio.Reading(portfolio.BETTER, 100)


@pytest.mark.parametrize(("wins", "state"), [(50, portfolio.INSIDE), (30, portfolio.WORSE), (70, portfolio.BETTER)])
def test_the_verdict_compares_with_coin_flips(world, wins, state):
    money = _many(world, 100, wins=wins)
    assert portfolio.read_group(money.now(at("2027-05-01")).coupons, EVEN).state == state


def test_the_verdict_stays_between_two_readings(world):
    money = _many(world, 150, wins=70)
    assert portfolio.read_group(money.now(at("2027-05-01")).coupons, EVEN) == portfolio.Reading(portfolio.BETTER, 100)


def test_high_odds_are_compared_with_the_chance_they_stand_for(world):
    # Bets at 3.70 that win as often as such odds say, about 25 of 100. At an even chance that would look bad.
    money = _many(world, 100, wins=25, payout=37)
    shown = money.now(at("2027-05-01")).coupons
    fair = {one.coupon.key: 0.25 for one in shown}
    assert portfolio.read_group(shown, EVEN).state == portfolio.WORSE
    assert portfolio.read_group(shown, fair).state == portfolio.INSIDE
    # Won 45 times, which is far more than 25: with an even chance for every bet this would pass for luck.
    money = _many(World(), 100, wins=45, payout=37)
    shown = money.now(at("2027-05-01")).coupons
    assert portfolio.read_group(shown, EVEN).state == portfolio.INSIDE
    assert portfolio.read_group(shown, fair).state == portfolio.BETTER


def test_a_double_uses_the_chance_of_its_bets_twice(world):
    money = Money(world)
    for number in range(100):
        first, second = (date(2026, 11, 1) + timedelta(days=number + more) for more in (0, 1))
        for place, day in enumerate((first, second)):
            world.game(1000 + 2 * number + place, day.isoformat(), final=(120, 110))
        side = "OVER" if number < 16 else "UNDER"
        money.coupon(f"d{number:03}", [world.leg(1000 + 2 * number, first.isoformat(), side=side),
                                       world.leg(1001 + 2 * number, second.isoformat(), side=side)], 10, 62.5,
                     placed=at(first.isoformat(), "18:00"))
    shown = money.now(at("2027-05-01")).coupons
    assert portfolio.read_group(shown, defaultdict(lambda: 0.4)).state == portfolio.INSIDE  # 16 of 100 is 0.4 x 0.4.
    assert portfolio.read_group(shown, defaultdict(lambda: 0.2)).state == portfolio.BETTER  # 4 of 100 are expected.


# --- The chart and the range -----------------------------------------------------------------------------------


def test_the_chart_ends_at_the_balance_of_every_date(world):
    money = _many(world, 20, wins=9)
    money.pay("m1", 300, at("2026-11-01"))
    money.pay("m2", 100, at("2026-11-08"))
    money.confirm("b", 420, at("2026-11-09"), CORRECTION)
    account, days = money.account(), portfolio.history(money.account(), date(2026, 11, 20))
    for day in days:
        shown = portfolio.picture(account, day.day)
        assert (day.balance, day.paid, day.profit) == (shown.balance, shown.paid, shown.profit)
    assert [day.day for day in portfolio.history(account, date(2026, 11, 3))][-1] == date(2026, 11, 3)


def test_the_season_range_is_fixed_and_needs_a_few_recent_coupons(world):
    money = _many(world, 40, wins=20)
    money.pay("m", 1000, at("2026-11-01"))
    shown = money.on("2026-12-10")
    first, again = portfolio.season_range(shown, EVEN), portfolio.season_range(shown, EVEN)
    assert first == again and first.end == portfolio.season_end(shown.day) == date(2027, 4, 11) and first.recent == 28
    further = (first.end - date(2026, 12, 10)).days
    assert first.coupons == further  # One a day.
    mean = shown.balance + further * (0.5 * 1850 - 1000)
    sd = 0.5 * 1850 * further ** 0.5
    assert first.middle == pytest.approx(mean, abs=0.15 * sd)
    assert first.low == pytest.approx(mean - 1.645 * sd, abs=0.2 * sd) and first.high == pytest.approx(mean + 1.645 * sd, abs=0.2 * sd)
    assert portfolio.season_range(portfolio.picture(portfolio.read_account((), world.scores), date(2026, 12, 10)), EVEN) is None


def test_the_season_range_uses_the_start_of_every_bet_also_of_open_ones(world):
    money = _many(world, 40, wins=20)
    money.pay("m", 5000, at("2026-11-01"))
    world.game(500, "2026-12-11")
    shown = money.on("2026-12-10")
    low = {one.coupon.key: 0.3 for one in shown.coupons}
    even, less = portfolio.season_range(shown, EVEN), portfolio.season_range(shown, low)
    assert even.middle - less.middle == pytest.approx(0.2 * 1850 * even.coupons, rel=0.06)
    # A coupon for tomorrow is not one of the recent ones, so it counts once.
    money.coupon("open", [world.leg(500, "2026-12-11")], 1000, 4000, placed=at("2026-12-10", "12:00"))
    shown = money.on("2026-12-10")
    never = {one.coupon.key: 0.5 if one.done else 0.0 for one in shown.coupons}
    always = {one.coupon.key: 0.5 if one.done else 1.0 for one in shown.coupons}
    assert portfolio.season_range(shown, always).middle - portfolio.season_range(shown, never).middle == 400_000


def test_the_season_of_a_date_ends_with_its_own_regular_season():
    assert portfolio.season_end(date(2026, 1, 17)) == date(2026, 4, 12)
    assert portfolio.season_end(date(2026, 7, 1)) == date(2027, 4, 11)
    assert portfolio.season_end(date(2030, 1, 1)) == date(2027, 4, 11)  # The last season the program knows.


def test_the_range_never_falls_below_zero(world):
    money = _many(world, 40, wins=0, stake=100, payout=185)
    money.pay("m", 4000, at("2026-11-01"))
    assert portfolio.season_range(money.on("2026-12-10"), EVEN).low == 0


# --- Random histories against a plain recount ------------------------------------------------------------------


def test_random_histories_agree_with_a_plain_recount(world):
    """Whatever is typed in whatever order, every confirmed balance stays what I saw plus the stakes that were out."""
    random.seed(15)
    for _ in range(60):
        world = World()
        money = Money(world)
        days = [date(2027, 1, 1) + timedelta(days=number) for number in range(12)]
        for number, day in enumerate(days):
            world.game(number, day.isoformat(), final=(120, 110) if random.random() < 0.9 else None,
                       state="canceled" if random.random() < 0.3 else "postponed")
        now = at("2027-01-20")
        truth = []
        for step in range(14):
            number = random.randrange(12)
            day = days[number].isoformat()
            kind = random.choice(["coupon", "coupon", "money", "balance"])
            if kind == "coupon":
                stake = random.randint(1, 50)
                money.add_late(f"c{step}", [world.leg(number, day, side=random.choice(["OVER", "UNDER"]))], stake,
                               round(stake * random.uniform(1.4, 2.2), 2), placed=at(day, "18:59"), now=now)
            elif kind == "money":
                change = Change(MONEY, f"m{step}", portfolio.payment_body(random.randint(1, 300), out=random.random() < 0.3,
                                                                          at=at(day, "03:00"), now=now))
                after = portfolio.preview(money.entries, [change], world.scores, now).after
                money.save([change, *portfolio.confirmation_changes(after)], now)
            else:
                moment = at(day, f"0{random.randrange(4, 9)}:{random.randrange(10, 59)}")
                seen = random.randint(0, 900)
                explained, _ = portfolio.expected(money.account(), moment)
                change = Change(BALANCE, f"b{step}", portfolio.confirmation_body(
                    moment, seen * 100, seen * 100 - explained, random.choice([PAYMENT, CORRECTION])))
                after = portfolio.preview(money.entries, [change], world.scores, now).after
                money.save([change, *portfolio.confirmation_changes(after)], now)
                truth.append((moment, seen * 100))
        account = money.account()
        assert not any(one.outdated for one in account.confirmations)
        for moment, seen in truth:
            assert portfolio.expected(account, moment)[0] == seen
        shown = portfolio.picture(account, date(2027, 1, 20), now=now)
        if truth:
            last = max(moment for moment, _ in truth)
            holds = {one: seen for one, seen in truth}[last]
            staked = sum(one.coupon.stake for one in account.coupons if one.coupon.placed_at <= last
                         and not (one.done and one.result.at <= last))
            since = sum(one.profit for one in account.coupons if one.done and one.result.at > last)
            moved = [one.amount for one in account.payments if one.at > last]
            assert shown.balance == holds + staked + since + sum(moved)
            assert shown.capital == max(0, holds + staked + since + sum(value for value in moved if value < 0))
        assert shown.balance == shown.paid_in - shown.paid_out + shown.corrections + shown.profit
        assert REFUNDED not in {one.result.state for one in shown.coupons if one.decided}


def test_an_entry_saves_only_the_confirmations_it_changes(money, world):
    """A confirmation that waits for me because of a corrected score is not accepted along the way."""
    money.confirm("b1", 500, at("2027-01-08"))
    won(money, "c", 0, SAT, 10, 18.5, placed=at(SAT, "18:00"))
    money.confirm("b2", 508.5, at(SUN))
    money.confirm("b3", 508.5, at(MON))
    world.game(0, SAT, final=(100, 110))
    assert [one.outdated for one in money.account().confirmations] == [False, True, False]
    money.add_late("d", [world.leg(3, SUN)], 5, 9, placed=at(SUN, "18:00"), now=at(MON, "13:00"))
    states = {one.key: (one.revision, one.saved_difference, one.outdated) for one in money.account().confirmations}
    assert states == {"b1": (1, 50000, False), "b2": (1, 0, True), "b3": (2, 500, False)}
    money.save(portfolio.confirmation_changes(money.account(), {"b2": CORRECTION}), at(MON, "14:00"))
    assert not any(one.outdated for one in money.account().confirmations)
