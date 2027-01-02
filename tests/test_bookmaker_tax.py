"""Every line takes the tax of its own bookmaker, a coupon has one bookmaker, and the cost of a bet at low odds."""

from dataclasses import replace
from datetime import timedelta
from itertools import product

import pytest
from chance_world import NOW, line
from pregame_world import FORTUNA, SUPERBET
from test_pinnacle import PIN, Night, evening, game_of
from test_proposal import DEFAULTS, VALUES, Desk

from nba_win_estimator import bets_store, market_store, pregame
from nba_win_estimator.app import accounts, coupons, notes, proposal
from nba_win_estimator.app.proposal import KEEPS, NO_TAX, TAX_12, Choices
from nba_win_estimator.market_store import Entry
from nba_win_estimator.pregame import Offer, Quote

NAMES = {FORTUNA: "Fortuna", SUPERBET: "Superbet", "Betclic": "Betclic"}
TAXED = {True: TAX_12, False: NO_TAX, None: TAX_12}  # What counts for an answer of Settings; without one 12%.


def said(taxed=(), untaxed=()) -> Night:
    """An evening with these answers in Settings, and no others."""
    night = Night()
    night.entries = [Entry(number, market_store.SETTING, name, 1, NOW - timedelta(days=30), {"value": list(value)}) for number, (name, value) in
                     enumerate(((pregame.TAXED, taxed), (pregame.UNTAXED, untaxed)), 1) if value]
    return night


def answers(**by_book) -> Night:
    return said([name for name, tax in by_book.items() if tax], [name for name, tax in by_book.items() if tax is False])


def edges(desk, night, *books, points=3.0, odds=1.92):
    """One total per game with an edge, each at its bookmaker; "" leaves the bookmaker unknown."""
    found = []
    for number, book in enumerate(books):
        mine = desk.edge(line(number, odds=odds), points)
        if book:
            night.own(mine, odds, odds, book=book)
        found.append(mine)
    return found


# --- Settings --------------------------------------------------------------------------------------------------


def test_an_older_settings_file_keeps_its_answers_and_leaves_the_others_open():
    old = pregame.chosen(said(taxed=["Fortuna"]).entries)
    assert [old.tax_of(name) for name in ("Fortuna", "fortuna", "Superbet", "Betclic")] == [True, True, None, False]
    assert [old.takes_tax(name) for name in ("Fortuna", "Superbet", "Betclic")] == [True, True, False]
    empty = pregame.chosen([])
    assert empty.tax_of("Betclic") is False and empty.tax_of("Fortuna") is None and empty.mine == "Betclic"
    assert pregame.chosen(said(taxed=["Betclic"]).entries).tax_of("Betclic") is True  # My answer wins over the start.


# --- The evening -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("first", "second", "switch"), [*product((True, False, None), (True, False, None), (NO_TAX, TAX_12))])
def test_every_mix_of_two_bookmakers_and_taxes(first, second, switch):
    """Each line is priced with the tax of its own bookmaker, whatever the switch says, in the pick and in the table."""
    desk, night = Desk(), answers(Fortuna=first, Superbet=second)
    mine = edges(desk, night, FORTUNA, SUPERBET)
    night.offers.append(Offer(PIN, mine[0].entered, mine[0].game_date, {
        market_store.game_key(game_of(one)): {"full": (Quote(one.line + 5, 1.9, 1.9),)} for one in mine}))
    for one in mine:
        night.checked(one, one.line + 5)  # An edge of 53.7%, enough at 1.92 without tax.
    shown = evening(desk, night, *mine, choices=Choices(tax=switch))
    tax = dict(zip([one.key for one in mine], (TAXED[first], TAXED[second]), strict=True))
    for pick in shown.picks:
        assert pick.tax == tax[pick.line.key] and pick.odds == pytest.approx(1.92 * KEEPS[pick.tax])
        assert pick.pays == (pick.tax == NO_TAX) and pick.pays_before_tax
    rows = {row.compared.key: row for row in proposal.beside(shown, VALUES)}
    assert {key: row.needed for key, row in rows.items()} == {key: pytest.approx(1 / (1.92 * KEEPS[one])) for key, one in tax.items()}
    # One that pays is a single. Without one, two taxed lines would make a double, but these are of two bookmakers.
    assert [(len(bet.picks), bet.tax) for bet in shown.bets] == [(1, NO_TAX)] * list(tax.values()).count(NO_TAX)
    assert set(shown.unsaid) == {name for name, answer in (("Fortuna", first), ("Superbet", second)) if answer is None}
    if not shown.bets:
        assert shown.reason == "Some picks have an edge before the tax, but not after it, and a double needs two of one bookmaker."


@pytest.mark.parametrize("switch", [NO_TAX, TAX_12])
def test_a_double_has_one_bookmaker(switch):
    for books, wanted in (((FORTUNA, FORTUNA), (0, 1)), ((FORTUNA, SUPERBET, FORTUNA), (0, 2)), ((SUPERBET, FORTUNA, FORTUNA), (1, 2))):
        desk, night = Desk(), answers(Fortuna=True, Superbet=True)
        mine = edges(desk, night, *books)
        bet, = evening(desk, night, *mine, choices=Choices(tax=switch)).bets
        assert {pick.line.key for pick in bet.picks} == {mine[place].key for place in wanted}, books
        assert bet.book == "Fortuna" and bet.odds == pytest.approx(1.92 ** 2 * 0.88)


def test_a_line_without_a_known_bookmaker_has_the_switch_and_never_joins_a_known_one():
    desk, night = Desk(), answers(Fortuna=True)
    mine = edges(desk, night, FORTUNA, "")
    taxed = evening(desk, night, *mine, choices=Choices(tax=TAX_12))
    assert {pick.book: pick.tax for pick in taxed.picks} == {"Fortuna": TAX_12, "": TAX_12} and not taxed.bets
    free = evening(desk, night, *mine, choices=Choices(tax=NO_TAX))
    assert {pick.book: pick.tax for pick in free.picks} == {"Fortuna": TAX_12, "": NO_TAX} and [bet.book for bet in free.bets] == [""]
    assert "bookmaker not known, no tax" == free.tax_text("") and free.tax_text("Fortuna") == "Fortuna, 12% tax"
    desk, night = Desk(), Night()
    assert len(evening(desk, night, *edges(desk, night, "", ""), choices=Choices(tax=TAX_12)).bets[0].picks) == 2  # As before v5.11.1.


def test_the_line_of_a_second_bookmaker_takes_its_tax():
    for answer in (True, False, None):
        desk, night = Desk(), answers(Betbook=answer, Fortuna=False)
        mine = line(1, odds=1.92)
        night.own(mine, 1.92, 1.92)
        desk.second(mine, mine.line - 4, checked=True)
        pick, = evening(desk, night, mine).picks
        assert (pick.chance.book, pick.book, pick.tax) == ("Betbook", "Betbook", TAXED[answer])


def test_a_taxed_line_that_would_pay_without_tax_is_a_hint_and_no_coupon():
    desk, night = Desk(), answers(Fortuna=True)
    mine, = edges(desk, night, FORTUNA)
    night.show(PIN, mine, (mine.line + 5, 1.9, 1.9)).checked(mine, mine.line + 5)
    shown = evening(desk, night, mine)
    row, = proposal.beside(shown, VALUES)
    assert shown.bets == () and shown.untaxed_at(shown.picks[0]) == "Betclic" == shown.untaxed_at(row)
    assert shown.untaxed_at(replace(shown.picks[0], decision=proposal.NOT_NOW["started"])) == ""
    # Nothing to look at: no edge before tax, a line at Betclic itself, or Betclic with tax.
    for books, more, points in ((FORTUNA, {"Fortuna": True}, 0.5), ("Betclic", {}, 3), (FORTUNA, {"Fortuna": True, "Betclic": True}, 3)):
        desk, night = Desk(), answers(**more)
        shown = evening(desk, night, *edges(desk, night, books, points=points))
        assert [shown.untaxed_at(pick) for pick in shown.picks] == [""]


def test_a_stored_proposal_names_a_tax_only_when_it_is_not_that_of_the_switch():
    desk, night = Desk(), answers(Fortuna=True)
    shown = evening(desk, night, *edges(desk, night, FORTUNA, FORTUNA), choices=Choices(tax=NO_TAX))
    assert [bet["tax"] for bet in proposal.proposal_body(shown)["bets"]] == [TAX_12]
    same = evening(desk, night, *edges(Desk(), Night(), FORTUNA, FORTUNA), choices=Choices(tax=TAX_12))
    assert all("tax" not in bet for bet in proposal.proposal_body(same)["bets"])


def test_the_distance_to_an_edge_has_the_tax_of_tonights_line():
    desk, night = Desk(), answers(Fortuna=True)
    shown = evening(desk, night, *edges(desk, night, FORTUNA))
    rows = {row.state.group: row for row in proposal.distances(shown, VALUES, DEFAULTS)}
    assert rows["full"].tax == TAX_12 and rows["full"].double is not None and rows["q1_total"].tax == NO_TAX


def test_my_line_without_a_bookmaker_is_compared_with_the_tax_of_the_switch():
    mine = line(1, side="OVER", value=221.5)
    night = Night().own(mine, 1.9, 1.9, book="").show(SUPERBET, mine, (221.5, 1.9, 1.9)).show(FORTUNA, mine, (221.5, 1.9, 1.9))
    one, books = night.compare(mine), pregame.Chosen(FORTUNA, SUPERBET, untaxed=("Fortuna", "Superbet"))
    look = lambda taxed: accounts.better(one, "OVER", 1.9, night.offers, books, VALUES["full"], unknown_taxed=taxed)  # noqa: E731
    assert one.book == "" and look(False) is None and look(True).more == pytest.approx(0.5 * 1.9 * 0.12)


# --- The form and my coupons -----------------------------------------------------------------------------------


def _leg(mine) -> coupons.Leg:
    return coupons.Leg(mine.fixture_id, mine.game_date, mine.away, mine.home, mine.market, mine.side, mine.line, mine.tipoff)


def test_the_form_starts_from_the_tax_of_my_line():
    desk, night = Desk(), answers(Fortuna=True, Superbet=False)
    taxed, free, unknown = edges(desk, night, FORTUNA, SUPERBET, "")
    shown = evening(desk, night, taxed, free, unknown, choices=Choices(tax=NO_TAX))
    assert proposal.form_tax([_leg(taxed)], shown) == (TAX_12, "Fortuna") and proposal.form_tax([_leg(free)], shown) == (NO_TAX, "Superbet")
    assert proposal.form_tax([_leg(taxed), _leg(free)], shown)[0] == TAX_12 and proposal.form_tax([_leg(unknown)], shown) == (NO_TAX, "")
    # 1.92 before tax is a little above the usual 1.90, so the start is below one half; without the tax in mind it would be one half.
    lines = [replace(taxed, odds=1.90)]
    shown = replace(shown, usual={})
    with_tax = proposal.coupon_chance([_leg(taxed)], shown, VALUES, lines, DEFAULTS, 1.92 * 0.88)
    assert with_tax == pytest.approx(proposal.coupon_chance([_leg(taxed)], shown, VALUES, lines, DEFAULTS, 1.92 * 0.88, NO_TAX) - 0.5 + 0.5 * 1.90 / 1.92)


def test_a_coupon_keeps_its_own_tax_and_an_older_one_that_of_the_switch():
    desk = Desk()
    mine = line(1, odds=1.90)
    made = coupons.Coupon("new", (_leg(mine),), 1000, 1760, NOW, tax=TAX_12)  # 2.00 before tax.
    assert made.body()["tax"] == TAX_12 and "tax" not in replace(made, tax=None).body()
    desk.save([bets_store.Change(bets_store.COUPON, one.key, one.body()) for one in (made, replace(made, key="old", tax=None))], NOW)
    settled = coupons.settle_all(desk.entries, desk.world.scores)
    assert proposal.starts(settled, desk.entries, [mine], DEFAULTS) == {"new": pytest.approx(0.475), "old": 0.5}
    desk.save([bets_store.setting_change(desk.entries, proposal.TAX, TAX_12)], NOW + timedelta(minutes=1))
    assert proposal.starts(settled, desk.entries, [mine], DEFAULTS)["old"] == 0.5  # The switch came later.


# --- The cost at low odds --------------------------------------------------------------------------------------


def test_the_cost_goes_by_the_odds_in_both_directions():
    cost = proposal.cost_chance
    assert cost(0.5, [1.85], 1.85) == 0.5
    # 1.50 with 12% tax, the example of the task: about 19 PLN of 100, not 34.
    chance = cost(0.5, [1.85], 1.50)
    assert chance == pytest.approx(0.5 * 1.85 / 1.50) and 100 * (1 - chance * 1.50 * 0.88) == pytest.approx(18.6, abs=0.01)
    high = proposal.start_chance([1.85], 2.10)
    assert cost(high, [1.85], 2.10) == high == pytest.approx(0.5 * 1.85 / 2.10)  # Above the usual odds the start already says it.
    assert cost(0.5, [1.85], 1.01 * 0.9) == proposal.SUREST
    assert cost(0.53, [1.85], 1.50) == pytest.approx(0.03 + 0.5 * 1.85 / 1.50)  # What the line gains stays on top.
    assert cost(0.25, [1.85, 1.85], 1.5 ** 2) == pytest.approx((0.5 * 1.85 / 1.50) ** 2)


def test_only_the_cost_uses_it():
    desk, mine = Desk(), line(1, odds=1.85)
    low = coupons.Coupon("low", (_leg(mine),), 10_000, 13_200, NOW, tax=TAX_12)  # 1.50 before tax.
    desk.save([bets_store.Change(bets_store.COUPON, one.key, one.body()) for one in (low, replace(low, key="kept", chance=0.5))], NOW)
    settled = coupons.settle_all(desk.entries, desk.world.scores)
    assert set(proposal.starts(settled, desk.entries, [mine], DEFAULTS).values()) == {0.5}
    assert list(proposal.cost_chances(settled, desk.entries, [mine], DEFAULTS).values()) == pytest.approx([0.5 * 1.85 / 1.50] * 2)
    shown = evening(desk, Night(), mine)
    assert proposal.coupon_chance([_leg(mine)], shown, VALUES, [mine], DEFAULTS, 1.32, TAX_12) == 0.5


def test_the_sentence_about_the_q1_grades_is_one_short_sentence():
    assert notes.Q1_GRADES_TEXT.count(".") == 1 and "2026" in notes.Q1_GRADES_TEXT
