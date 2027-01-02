"""The tab Promotions, the coupon of an offer in the form, and the cost of a bet beside the stake and in the portfolio."""

from dataclasses import replace
from datetime import timedelta

import pytest

pytest.importorskip("streamlit")
from bets_world import at  # noqa: E402
from test_app_my_bets_page import (  # noqa: E402
    SUN,
    Page,
    button,
    fill,
    fine,
    texts,
    widget,
)

from nba_win_estimator import bets_store, market_store, pregame_store  # noqa: E402
from nba_win_estimator.app import coupons  # noqa: E402
from nba_win_estimator.bets_store import COUPON, Change  # noqa: E402
from nba_win_estimator.pregame import REFERENCE  # noqa: E402
from nba_win_estimator.pregame_store import FETCH, LINES, Row  # noqa: E402

AppTest = pytest.importorskip("streamlit.testing.v1").AppTest
OFFERS = "Promotions"


@pytest.fixture
def page(tmp_path, monkeypatch) -> Page:
    page = Page(tmp_path, monkeypatch)
    page.world.game(0, "2027-01-09", final=(120, 110), q1=(30, 25))
    page.world.game(2, SUN, "15:30")
    page.world.game(3, SUN, "19:00")
    return page


def _type(app: AppTest, **values) -> AppTest:
    for name, value in values.items():
        app.number_input(key=f"promo_{name}").set_value(value)
    return fine(app.run())


def _metric(app: AppTest, label: str) -> str:
    return next(one.value for one in app.metric if one.label == label).replace("\u00a0", " ")


def _kind(app: AppTest, kind: str) -> AppTest:
    next(one for one in app.button_group if one.key == "promo_kind").set_value(kind)
    return fine(app.run())


def test_a_freebet_with_the_odds_of_a_second_bookmaker(page):
    app = page.open(OFFERS)
    assert "An offer is no reason for a larger stake than usual." in texts(app)
    _type(app, amount=50.0, odds=3.0)
    assert "No chance for this bet" in texts(app)  # Odds of 3.00 are no even line.
    # 2.80 and 1.50: 34.88% for my side. 0.34884 x 50 x 2 = 34.88; the switch for the tax is off without a saved choice of it.
    for toggle in app.toggle:
        if toggle.key.startswith("promo_taxed"):
            toggle.set_value(False)
    _type(app, same=2.8, other=1.5)
    shown = texts(app)
    assert "+34.88" in _metric(app, "Worth on average") and _metric(app, "Of the amount") == "69.8%" and "second bookmaker" in shown
    # The other side: 100 / 1.50 = 66.67, so 67 PLN. I win 100 - 67 = 33, or 100.50 - 67 = 33.50.
    assert "Bet **67 PLN** on the other side at 1.50: whoever wins, **33 PLN** is sure." in shown and "If it loses: +33.50 PLN" in shown
    assert any("With other odds" in one.value for one in app.markdown)


def test_pinnacles_fetch_gives_the_chance_and_the_page_says_when_it_is_old(page):
    leg = page.world.leg(3, SUN)
    name = f"{leg.fixture_id}|{leg.game_date}|{leg.away}|{leg.home}"
    when = page.moment - timedelta(minutes=4)
    pregame_store.save(market_store.store_path(page.folder), [
        Row(LINES, SUN, when, REFERENCE, name, {"full": [[224.5, 1.85, 2.05, 1, 3]]}), Row(FETCH, SUN, when, REFERENCE, "", {})])
    app = page.open(OFFERS)
    _kind(app, "refund")
    app.selectbox(key="promo_game").set_value("bdl:3")
    fine(app.run())
    next(one for one in app.button_group if one.key == "promo_side_full").set_value("OVER")
    app.number_input(key="promo_line_bdl:3_full").set_value(224.5)
    _type(app, amount=50.0, odds=1.9)
    assert _metric(app, "Chance to win") == "52.6%" and "from Pinnacle's odds 1.85 / 2.05" in texts(app)
    page.moment += timedelta(minutes=7)
    fine(app.run())
    assert _metric(app, "Chance to win") == "50.0%" and "older than 10 minutes" in texts(app) and "one half" in texts(app)
    button(app, "I placed it").click()
    fine(app.run())
    assert widget(app, "toggle", "_promo").value and widget(app, "selectbox", "_promo_kind").value == "refund"
    assert widget(app, "selectbox", "_game_1").value == "bdl:3" and widget(app, "number_input", "_stake").value is None


def test_a_promotion_is_saved_from_the_form_and_stays_out_of_the_cost(page):
    app = page.open("Add a coupon")
    fill(app, [(2, "OVER", 224.5)], 50, 82)
    assert "On average this bet costs you about" in texts(app)
    widget(app, "toggle", "_promo").set_value(True)
    fine(app.run())
    widget(app, "selectbox", "_promo_kind").set_value("freebet")
    fine(app.run())
    assert "On average this bet" not in texts(app) and "costs you nothing" in texts(app)
    button(app, "Save the coupon").click()
    fine(app.run())
    (coupon,) = coupons.read_coupons(bets_store.read(bets_store.bets_path(page.folder)))
    assert (coupon.stake, coupon.payout, coupon.promo) == (0, 82_00, {"kind": "freebet", "amount": 50_00})
    cells = [str(cell) for table in page.tab(app, "My coupons").table for row in table.value.to_dict("records") for cell in row.values()]
    assert any("freebet" in cell for cell in cells) and any("Promotion: " in cell for cell in cells)


def test_the_kind_has_to_be_chosen(page):
    """Nothing is called a freebet by itself: its stake would leave no trace in the balance."""
    app = page.open("Add a coupon")
    fill(app, [(2, "OVER", 224.5)], 50, 82)
    widget(app, "toggle", "_promo").set_value(True)
    fine(app.run())
    button(app, "Save the coupon").click()
    fine(app.run())
    assert "Choose the kind of promotion" in texts(app) and not bets_store.read(bets_store.bets_path(page.folder))


@pytest.mark.parametrize("kind", ["boost", "no_tax"])
def test_a_payout_with_the_offer_in_it_gives_no_chance(page, kind):
    app = page.open("Add a coupon")
    fill(app, [(2, "OVER", 224.5)], 50, 125)
    assert "Real chance now" in {one.label for one in app.metric}
    widget(app, "toggle", "_promo").set_value(True)
    fine(app.run())
    widget(app, "selectbox", "_promo_kind").set_value(kind)
    fine(app.run())
    assert "Real chance now" not in {one.label for one in app.metric} and "already holds the offer" in texts(app)
    assert "On average this bet" not in texts(app)


def test_the_cost_is_named_and_low_odds_say_that_it_is_less(page):
    app = page.open("Add a coupon")
    fill(app, [(2, "OVER", 224.5)], 20, 33.44)
    low = "Your odds are below the usual ones, so this counts with a chance of"
    # 33.44 for 20 is 1.672. Without tax these are low odds: 0.5 x 1.85 / 1.672 = 55.3%, so -1.50.
    assert "On average this bet costs you about **1.50" in texts(app) and f"{low} 55.3%" in texts(app)
    # With 12% tax in it the odds were 1.90, an ordinary line above the usual 1.85: 0.5 x 1.85 / 1.90 = 48.7% gives -3.72.
    widget(app, "button_group", "_tax_none").set_value("12")
    fine(app.run())
    assert "On average this bet costs you about **3.72" in texts(app) and low not in texts(app)
    # The example of the task, 1.50 before tax: about 19 per 100 and not 34.
    widget(app, "number_input", "_payout").set_value(26.40)
    fine(app.run())
    assert "On average this bet costs you about **3.72" in texts(app) and f"{low} 61.7%" in texts(app)


def test_the_portfolio_splits_the_profit(page):
    # Won: 20 at 1.672, chance one half: +13.44, expected -3.28, luck +16.72.
    made = coupons.make_coupon("a", (page.world.leg(0, "2027-01-09"),), 20, 33.44, at("2027-01-09"), estimated=False, scores=page.world.scores, now=page.moment)
    page.bets.save([Change(COUPON, "a", replace(made, chance=0.5, tax="12").body())], page.moment)
    app = page.open("Portfolio")
    assert (_metric(app, "Of which expected cost"), _metric(app, "Of which luck")) == ("\u22123.28 PLN", "+16.72 PLN")
    assert "no stored chance" not in texts(app) and "luck is everything above or below it" in texts(app)


def test_the_tab_opens_without_a_schedule(tmp_path, monkeypatch):
    app = Page(tmp_path, monkeypatch).open(OFFERS)
    _type(app, amount=50.0, odds=1.9)
    assert "one half" in texts(app)
