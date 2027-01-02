"""The My bets page saves what is typed, asks before it changes a confirmed balance and draws every empty state."""

from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from bets_world import Bets, World, at

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from nba_win_estimator import app_inputs, bets_store, matchups_store  # noqa: E402
from nba_win_estimator.app import coupons, ui  # noqa: E402
from nba_win_estimator.app.paths import DATA_DIR_ENV, DEMO_ENV  # noqa: E402
from nba_win_estimator.forecast_ledger import write_csv  # noqa: E402
from nba_win_estimator.journal_views import RESULT_VIEW_COLUMNS  # noqa: E402
from nba_win_estimator.q1_market import RESULT_COLUMNS  # noqa: E402
from nba_win_estimator.v41_market import FIXTURE_COLUMNS  # noqa: E402

MAIN = Path(__file__).resolve().parents[1] / "src" / "nba_win_estimator" / "app" / "main.py"
SAT, SUN = "2027-01-09", "2027-01-10"


class Page:
    """The page on a made-up data directory, with a clock of its own."""

    def __init__(self, folder: Path, monkeypatch) -> None:
        self.folder, self.world, self.moment = folder, World(), at(SUN)
        self.bets = Bets(self.world, bets_store.bets_path(folder))
        monkeypatch.setenv(DATA_DIR_ENV, str(folder))
        monkeypatch.delenv(DEMO_ENV, raising=False)
        monkeypatch.setattr(ui, "now", lambda: self.moment)

    def write(self) -> None:
        out = self.folder / "exports" / "current"
        out.mkdir(parents=True, exist_ok=True)
        write_csv(out / "results_queue.csv", RESULT_VIEW_COLUMNS, self.world.queue)
        write_csv(out / "market_fixtures.csv", FIXTURE_COLUMNS, self.world.fixtures)
        write_csv(out / "q1_results.csv", RESULT_COLUMNS, self.world.q1)

    def open(self, tab: str) -> AppTest:
        self.write()
        app = AppTest.from_file(str(MAIN), default_timeout=60).run()
        app.switch_page("app_pages/my_bets.py").run()
        return self.tab(app, tab)

    def tab(self, app: AppTest, tab: str) -> AppTest:
        app.session_state["bets_tab"] = tab
        return fine(app.run())


def fine(app: AppTest) -> AppTest:
    assert not app.exception, [error.value for error in app.exception]
    return app


def texts(app: AppTest) -> str:
    return "\n".join(str(element.value) for element in (*app.markdown, *app.caption, *app.info, *app.warning, *app.success,
                                                       *app.error, *app.subheader)).replace("\u00a0", " ")


def widget(app: AppTest, kind: str, ending: str):
    """A form field: its key starts with the form's token."""
    found = [one for one in getattr(app, kind) if one.key and one.key.endswith(ending)]
    assert len(found) == 1, (kind, ending, [one.key for one in getattr(app, kind)])
    return found[0]


def button(app: AppTest, label: str):
    return next(one for one in app.button if one.label == label)


@pytest.fixture
def page(tmp_path, monkeypatch) -> Page:
    page = Page(tmp_path, monkeypatch)
    page.world.game(0, SAT, final=(120, 110), q1=(30, 25))
    page.world.game(1, SAT, "22:30", final=(100, 110))
    page.world.game(2, SUN, "15:30")
    page.world.game(3, SUN, "19:00")
    return page


def fill(app: AppTest, legs, stake: float, payout: float, *, day: str | None = None) -> AppTest:
    if day:
        widget(app, "date_input", "_date_1").set_value(date.fromisoformat(day))
        fine(app.run())
    if len(legs) == 2:
        widget(app, "button_group", "_shape").set_value("Double")
        fine(app.run())
    for number, (game, side, line) in enumerate(legs, 1):
        widget(app, "selectbox", f"_game_{number}").set_value(f"bdl:{game}")
        fine(app.run())
        widget(app, "button_group", f"_{number}_bdl:{game}_full_side").set_value(side)
        widget(app, "number_input", f"_{number}_bdl:{game}_full_line").set_value(line)
    widget(app, "number_input", "_stake").set_value(stake)
    widget(app, "number_input", "_payout").set_value(payout)
    return fine(app.run())


def test_high_odds_alone_never_make_a_coupon_look_profitable(page):
    app = page.open("Add a coupon")

    def chance():
        return next(one.value for one in app.metric if one.label == "Real chance now")

    assert chance() == "–"
    fill(app, [(2, "OVER", 224.5)], 10, 18.50)
    assert chance() == "50.0%" and "On average this bet costs you about" in texts(app)
    for payout, shown in ((19.50, "47.4%"), (21, "44.0%"), (40, "23.1%")):
        widget(app, "number_input", "_payout").set_value(payout)
        fine(app.run())
        assert chance() == shown and "On average this bet costs you about" in texts(app) and "brings you" not in texts(app)
    widget(app, "button_group", "_shape").set_value("Double")
    fine(app.run())
    assert chance() == "–" and "On average this bet" not in texts(app)  # The second bet is still missing.


def test_a_coupon_for_tonight_is_typed_checked_and_saved_once(page):
    app = page.open("Add a coupon")
    fill(app, [(2, "OVER", 224.5)], 10, 16.28)
    metrics = {one.label: one.value for one in app.metric}
    assert metrics == {"Real odds": "1.63", "It must win at least": "61.4%", "Real chance now": "50.0%",
                       "Lowest real odds worth taking": "2.00"}
    button(app, "Save the coupon").click()
    fine(app.run())
    assert "Coupon saved. The next Daily Update after the game settles it." in texts(app)
    one, = coupons.read_coupons(page.bets.entries)
    assert (one.stake, one.payout, one.legs[0].line, one.legs[0].side, one.marks) == (1000, 1628, 224.5, "OVER", ())
    assert one.placed_at == page.moment and one.legs[0].tipoff == at(SUN, "15:30")
    assert widget(app, "number_input", "_stake").value is None  # A new, empty form.


def test_a_wrong_coupon_is_refused_with_every_reason(page):
    app = page.open("Add a coupon")
    button(app, "Save the coupon").click()
    fine(app.run())
    assert "Choose a game" in texts(app) and "Enter the stake" in texts(app)
    fill(app, [(2, "OVER", 224.5), (2, "UNDER", 230.5)], 10, 9)
    button(app, "Save the coupon").click()
    fine(app.run())
    assert "Two bets from one game" in texts(app) and "higher than the stake" in texts(app)
    assert not page.bets.path.exists()


def test_a_forgotten_coupon_is_settled_at_once_and_marked(page):
    page.moment = at("2027-01-12")
    app = page.open("Add a coupon")
    fill(app, [(0, "OVER", 224.5), (1, "UNDER", 220.5)], 10, 34, day=SAT)
    assert "marked “added later”" in texts(app) and "marked as estimated" in texts(app)
    button(app, "Save the coupon").click()
    fine(app.run())
    assert "Coupon saved. Won, +24 PLN." in texts(app)
    one, = coupons.read_coupons(page.bets.entries)
    assert one.marks == ("added later", "placing time estimated") and one.placed_at == at(SAT, "18:59")


def confirm(page: Page, amount: float, day: str, clock: str = "12:00") -> None:
    from nba_win_estimator.app import portfolio

    moment = at(day, clock)
    account = portfolio.read_account(page.bets.entries, page.world.scores)
    difference = round(amount * 100) - portfolio.expected(account, moment)[0]
    page.bets.save([bets_store.Change(bets_store.BALANCE, day, portfolio.confirmation_body(
        moment, round(amount * 100), difference, portfolio.PAYMENT))], moment)


def test_a_coupon_from_before_a_confirmed_balance_shows_the_change_first(page):
    page.bets.path.parent.mkdir(parents=True)
    confirm(page, 500, "2027-01-08")
    confirm(page, 490, SUN)
    page.moment = at("2027-01-12")
    app = page.open("Add a coupon")
    fill(app, [(0, "UNDER", 224.5)], 10, 18.5, day=SAT)
    assert "before a balance you confirmed" in texts(app) and "10 Jan 2027: the difference was −10 PLN" in texts(app)
    assert "Your balance now: 490 PLN before, 490 PLN after." in texts(app)
    button(app, "Save the coupon").click()
    fine(app.run())
    balance = bets_store.latest(page.bets.entries, bets_store.BALANCE)
    assert (balance[SUN].revision, balance[SUN].body["difference"], balance["2027-01-08"].revision) == (2, 0, 1)
    app = page.tab(app, "Portfolio")
    metrics = {one.label: one.value.replace("\u00a0", " ") for one in app.metric}
    assert metrics["Balance"] == "490 PLN" and metrics["Profit"] == "−10 PLN"
    assert "1 coupon of these was added later." in texts(app)


def test_a_coupon_can_be_corrected_settled_by_hand_and_removed(page):
    page.bets.coupon("c", [page.world.leg(2, SUN)], placed=at(SUN))
    page.moment = at("2027-01-11")
    app = page.open("My coupons")
    assert "1 coupon, newest first" in texts(app)
    app.selectbox(key="bets_chosen").set_value("c")
    fine(app.run())
    widget(app, "button_group", "bets_result_c_0").set_value("Won")
    fine(app.run())
    button(app, "Save the result").click()
    fine(app.run())
    assert "Result saved by hand." in texts(app) and "Set by hand. From the scores it would be: Open." in texts(app)
    widget(app, "button_group", "bets_result_c_1").set_value("Automatic")
    fine(app.run())
    button(app, "Save the result").click()
    fine(app.run())
    assert bets_store.latest(page.bets.entries, bets_store.RESULT)["c"].body == {"withdrawn": True}
    button(app, "Correct the coupon").click()
    fine(app.run())
    assert app.session_state["bets_tab"] == "Add a coupon" and "You are correcting the coupon" in texts(app)
    assert widget(app, "number_input", "_payout").value == 18.5
    widget(app, "number_input", "_payout").set_value(19.0)
    fine(app.run())
    button(app, "Save the correction").click()
    fine(app.run())
    one, = coupons.read_coupons(page.bets.entries)
    assert (one.payout, one.revision, one.key, one.placed_at) == (1900, 2, "c", at(SUN))
    app = page.tab(app, "My coupons")
    app.checkbox(key="bets_result_c_2_remove").check()
    fine(app.run())
    button(app, "Remove the coupon").click()
    fine(app.run())
    assert coupons.read_coupons(page.bets.entries) == [] and "No coupons yet" in texts(app)


def test_the_weekly_warning_does_not_count_a_corrected_coupon_twice(page):
    page.bets.save([bets_store.Change(bets_store.BALANCE, "start", {
        "at_utc": bets_store.text(at(SUN, "08:00")), "seen": 100_000, "difference": 100_000, "treatment": "payment"})], at(SUN, "08:00"))
    page.bets.coupon("c", [page.world.leg(2, SUN)], 30, 55.5, placed=at(SUN))
    app = page.open("My coupons")
    app.selectbox(key="bets_chosen").set_value("c")
    fine(app.run())
    button(app, "Correct the coupon").click()
    fine(app.run())
    assert "above your limit" not in texts(app)
    widget(app, "number_input", "_stake").set_value(51.0)
    fine(app.run())
    assert "With it this NBA week has 51 PLN staked, above your limit of 50 PLN." in texts(app)


def test_the_first_balance_and_a_sunday_confirmation(page):
    app = page.open("Portfolio")
    assert "No capital yet" in texts(app)
    widget(app, "number_input", "bets_confirm_0").set_value(500.0)
    fine(app.run())
    button(app, "Confirm the balance").click()
    fine(app.run())
    assert "Balance confirmed: 500 PLN." in texts(app)
    page.moment += timedelta(hours=1)
    fine(app.run())
    field = next(one for one in app.number_input if one.label.startswith("Money at your bookmakers"))
    assert "The page expects 500 PLN" in texts(app)
    field.set_value(520.0)
    fine(app.run())
    next(one for one in app.radio if "difference" in one.label).set_value("correction")
    fine(app.run())
    button(app, "Confirm the balance").click()
    fine(app.run())
    assert "The difference of +20 PLN is saved as a correction." in texts(app)
    assert {one.label: one.value for one in app.metric}["Profit"].startswith("0")


def test_a_payment_is_saved_and_can_be_taken_back(page):
    confirm(page, 500, SAT)
    app = page.open("Portfolio")
    next(one for one in app.number_input if one.label == "Amount, PLN").set_value(100.0)
    fine(app.run())
    next(one for one in app.button if one.label.startswith("Save: paid in")).click()
    fine(app.run())
    assert "It counts for the size of stakes from your next confirmed balance." in texts(app)
    entry, = bets_store.latest(page.bets.entries, bets_store.MONEY).values()
    assert entry.body["amount"] == 10000 and entry.body["at_utc"] == bets_store.text(page.moment)
    app.selectbox(key="bets_remove_money").set_value(entry.key)
    fine(app.run())
    button(app, "Remove this entry").click()
    fine(app.run())
    assert bets_store.latest(page.bets.entries, bets_store.MONEY)[entry.key].body == {"removed": True}


def test_a_day_in_the_past_shows_the_balance_of_that_day(page):
    confirm(page, 500, "2027-01-08")
    page.bets.coupon("c", [page.world.leg(0, SAT)], placed=at(SAT, "18:00"))
    app = page.open("Portfolio")
    assert next(one for one in app.metric if one.label == "Balance").value.startswith("508.50")
    app.date_input(key="bets_as_of").set_value(date(2027, 1, 8))
    fine(app.run())
    assert next(one for one in app.metric if one.label == "Balance").value.startswith("500")
    assert "How it was at the end of 8 Jan 2027" in texts(app) and not [one for one in app.button if "Confirm" in one.label]


def test_two_tabs_do_not_overwrite_each_other(page):
    page.bets.coupon("c", [page.world.leg(2, SUN)], placed=at(SUN))
    first = page.open("My coupons")
    first.selectbox(key="bets_chosen").set_value("c")
    fine(first.run())
    widget(first, "button_group", "bets_result_c_0").set_value("Lost")
    fine(first.run())
    page.bets.result("c", "Won", SUN, page.moment)  # The second tab is faster.
    original = bets_store.read
    entries = original(page.bets.path)
    try:
        bets_store.read = lambda path, **more: tuple(entry for entry in entries if entry.kind != bets_store.RESULT)
        button(first, "Save the result").click()
        fine(first.run())
    finally:
        bets_store.read = original
    assert "changed in another tab" in texts(first)
    assert bets_store.latest(page.bets.entries, bets_store.RESULT)["c"].body["result"] == "Won"


def test_every_empty_state_says_what_to_do(tmp_path, monkeypatch):
    page = Page(tmp_path, monkeypatch)
    app = page.open("Add a coupon")
    assert "No games yet" in texts(app)
    assert "No capital yet" in texts(page.tab(app, "Portfolio"))
    assert "No coupons yet" in texts(page.tab(app, "My coupons"))
    assert not page.bets.path.exists()


def test_a_file_of_a_newer_version_stops_the_page_with_a_reason(page):
    import sqlite3
    from contextlib import closing

    page.bets.coupon("c", [page.world.leg(2, SUN)], placed=at(SUN))
    with closing(sqlite3.connect(page.bets.path)) as connection:
        connection.execute("PRAGMA user_version = 9")
    app = AppTest.from_file(str(MAIN), default_timeout=60).run()
    app.switch_page("app_pages/my_bets.py").run()
    assert "newer version" in texts(fine(app)) and not app.tabs


def test_a_half_typed_coupon_survives_a_look_at_another_tab(page):
    app = page.open("Add a coupon")
    fill(app, [(2, "OVER", 224.5)], 10, 16.28)
    app = page.tab(app, "My coupons")
    app = page.tab(app, "Add a coupon")
    assert widget(app, "number_input", "_payout").value == 16.28
    assert widget(app, "selectbox", "_game_1").value == "bdl:2"


def test_the_page_never_touches_the_exports(page):
    page.write()
    before = {file: file.read_bytes() for file in (page.folder / "exports").rglob("*") if file.is_file()}
    app = page.open("Add a coupon")
    fill(app, [(2, "OVER", 224.5)], 10, 16.28)
    button(app, "Save the coupon").click()
    fine(app.run())
    after = {file: file.read_bytes() for file in (page.folder / "exports").rglob("*") if file.is_file()}
    assert before == after and isinstance(page.moment, datetime)


def test_the_weekly_limit_is_set_on_the_settings_page_and_kept_in_the_bets_file(page):
    page.write()
    app_inputs.set_input_source(page.folder, app_inputs.APP)
    app = AppTest.from_file(str(MAIN), default_timeout=60).run()
    app.switch_page("app_pages/settings.py")
    fine(app.run())
    field = app.number_input(key="setting_bets_weekly_limit")
    assert field.value == 5.0
    field.set_value(3.0)
    button(app, "Save the weekly limit").click()
    fine(app.run())
    assert "The weekly limit is 3% of the capital." in texts(app)
    assert bets_store.setting(page.bets.entries, "weekly_limit", None) == 0.03
    assert not (page.folder / "inputs" / "settings.json").exists()


def balances(page: Page) -> dict:
    return {key: (entry.revision, entry.body["difference"]) for key, entry in bets_store.latest(
        page.bets.entries, bets_store.BALANCE).items()}


def look_at(app: AppTest, key: str) -> AppTest:
    app.selectbox(key="bets_chosen").set_value(key)
    return fine(app.run())


def test_an_amount_set_by_hand_is_there_again_and_keeps_its_moment(page):
    page.bets.path.parent.mkdir(parents=True)
    confirm(page, 500, "2027-01-08")
    page.bets.coupon("c", [page.world.leg(0, SAT), page.world.leg(2, SUN)], 10, 34, placed=at(SAT, "18:00"))
    page.world.game(2, SUN, state="canceled")
    page.moment = at("2027-01-12", "10:00")
    page.bets.result("c", coupons.OTHER, "2027-01-12", page.moment, 18)
    confirm(page, 508, "2027-01-12", "12:00")
    page.moment = at("2027-01-12", "18:00")
    app = look_at(page.open("My coupons"), "c")
    assert widget(app, "button_group", "bets_result_c_1").value == coupons.OTHER
    assert widget(app, "number_input", "bets_result_c_1_paid").value == 18.0
    assert button(app, "Save the result").disabled  # Nothing has changed.
    assert "before a balance you confirmed" not in texts(app)
    widget(app, "number_input", "bets_result_c_1_paid").set_value(18.5)
    fine(app.run())
    assert "12 Jan 2027: the difference was 0 PLN and becomes **−0.50 PLN**" in texts(app)
    button(app, "Save the result").click()
    fine(app.run())
    body = bets_store.latest(page.bets.entries, bets_store.RESULT)["c"].body
    assert body["paid"] == 1850 and body["at_utc"] == bets_store.text(at("2027-01-12", "10:00"))


def test_a_postponed_game_offers_today_for_its_result(page):
    page.bets.coupon("c", [page.world.leg(2, SUN)], placed=at(SUN))
    page.world.game(2, SUN, state="postponed")
    page.moment = at("2027-01-14")
    app = look_at(page.open("My coupons"), "c")
    widget(app, "button_group", "bets_result_c_0").set_value("Refunded")
    fine(app.run())
    assert widget(app, "date_input", "bets_result_c_0_on").value == date(2027, 1, 14)


def test_another_confirmation_that_waits_is_not_accepted_with_an_entry(page):
    page.bets.path.parent.mkdir(parents=True)
    confirm(page, 500, "2027-01-08")
    page.bets.coupon("c", [page.world.leg(0, SAT)], 10, 18.5, placed=at(SAT, "18:00"))
    confirm(page, 508.5, SUN)
    page.world.game(0, SAT, final=(100, 90), q1=(30, 25))  # A corrected score: now the coupon has lost.
    page.moment = at("2027-01-12")
    app = page.open("Portfolio")
    assert "A result changed after you confirmed a balance." in texts(app)
    next(one for one in app.number_input if one.label == "Amount, PLN").set_value(100.0)
    fine(app.run())
    next(one for one in app.button if one.label.startswith("Save: paid in")).click()
    fine(app.run())
    assert balances(page) == {"2027-01-08": (1, 50000), SUN: (1, 0)}
    assert "A result changed after you confirmed a balance." in texts(app)
    button(app, "Save the new difference").click()
    fine(app.run())
    assert balances(page)[SUN] == (2, 1850) and "A result changed after" not in texts(app)


def test_an_entry_that_changes_a_waiting_confirmation_shows_both_and_asks(page):
    page.bets.path.parent.mkdir(parents=True)
    confirm(page, 500, "2027-01-08")
    page.bets.coupon("c", [page.world.leg(0, SAT)], 10, 18.5, placed=at(SAT, "18:00"))
    confirm(page, 508.5, SUN)
    page.world.game(0, SAT, final=(100, 90), q1=(30, 25))
    page.moment = at("2027-01-12")
    app = page.open("Add a coupon")
    fill(app, [(1, "OVER", 220.5)], 5, 9, day=SAT)
    assert "the difference was 0 PLN and becomes **+23.50 PLN** (money paid in, also because a result has changed since)" in texts(app)
    next(one for one in app.radio if "+23.50" in one.label.replace("\u00a0", " ")).set_value("correction")
    fine(app.run())
    button(app, "Save the coupon").click()
    fine(app.run())
    held = bets_store.latest(page.bets.entries, bets_store.BALANCE)[SUN].body
    assert (held["difference"], held["treatment"]) == (2350, "correction")


def test_a_change_of_a_confirmed_balance_that_was_not_shown_is_not_saved(page):
    """Another tab confirms a balance while a forgotten coupon waits for the click on Save."""
    page.bets.path.parent.mkdir(parents=True)
    confirm(page, 500, "2027-01-08")
    page.moment = at("2027-01-12")
    app = page.open("Add a coupon")
    fill(app, [(0, "UNDER", 224.5)], 10, 18.5, day=SAT)
    assert "before a balance you confirmed" not in texts(app)
    confirm(page, 490, "2027-01-11")  # The other tab.
    button(app, "Save the coupon").click()
    fine(app.run())
    assert "in a way you have not seen yet" in texts(app) and not coupons.read_coupons(page.bets.entries)
    assert "11 Jan 2027: the difference was −10 PLN" in texts(app)
    button(app, "Save the coupon").click()
    fine(app.run())
    assert len(coupons.read_coupons(page.bets.entries)) == 1 and balances(page)["2027-01-11"] == (2, 0)


def test_a_coupon_on_a_game_that_was_moved_away_can_still_be_corrected(page):
    page.bets.coupon("c", [page.world.leg(3, SUN)], placed=at(SUN))
    page.world.game(3, "2027-01-15")
    for number in (0, 1, 2):
        page.world.game(number, "2027-01-13")
    page.moment = at("2027-01-12")
    app = look_at(page.open("My coupons"), "c")
    button(app, "Correct the coupon").click()
    fine(app.run())
    game = widget(app, "selectbox", "_game_1")
    assert game.value == "bdl:3" and "postponed or moved" in game.options[0]
    widget(app, "number_input", "_stake").set_value(12.0)
    fine(app.run())
    button(app, "Save the correction").click()
    fine(app.run())
    one, = coupons.read_coupons(page.bets.entries)
    assert (one.stake, one.revision, one.legs[0].game_date) == (1200, 2, SUN)


def test_an_estimated_time_moves_with_the_night_when_a_coupon_is_corrected(page):
    page.moment = at("2027-01-12")
    page.bets.coupon("c", [page.world.leg(3, SUN)], placed=at(SUN, "15:29"), now=page.moment, estimated=True)
    app = look_at(page.open("My coupons"), "c")
    button(app, "Correct the coupon").click()
    fine(app.run())
    fill(app, [(0, "OVER", 224.5)], 10, 18.5, day=SAT)
    button(app, "Save the correction").click()
    fine(app.run())
    one, = coupons.read_coupons(page.bets.entries)
    assert (one.night, one.placed_at, one.estimated) == (date(2027, 1, 9), at(SAT, "18:59"), True)


# --- Player bets and arbitrage pairs ------------------------------------------------------------------------------


def matchup(page: Page, number: int) -> str:
    """Save the player list of a game as the page Matchups does, and give the key of the game."""
    game = page.world.scores.planned[SUN][f"bdl:{number}"]
    body = {"fixture_id": game.fixture_id, "game_date": SUN, "home_team_id": game.home, "away_team_id": game.away,
            "tipoff_utc": bets_store.text(game.tipoff), "teams": {
                "home": {"team": game.home, "players": [{"athlete_id": "p1", "athlete_name": "A. Player"}]},
                "away": {"team": game.away, "players": []}}}
    key = matchups_store.game_key(body)
    matchups_store.save(matchups_store.store_path(page.folder), [matchups_store.Change(matchups_store.GAME, key, body)], now=at(SUN, "10:00"))
    return key


def test_a_player_bet_is_typed_and_settled_from_matchups(page):
    app = page.open("Add a coupon")
    widget(app, "selectbox", "_game_1").set_value("bdl:2")
    widget(app, "selectbox", "_market_1").set_value("player")
    assert "No player list is saved for this game" in texts(fine(app.run()))
    key = matchup(page, 2)
    fine(app.run())
    widget(app, "selectbox", "_player").set_value("p1")
    widget(app, "button_group", "_player_side").set_value("OVER")
    widget(app, "number_input", "_player_line").set_value(22.5)
    widget(app, "number_input", "_stake").set_value(10)
    widget(app, "number_input", "_payout").set_value(18)
    fine(app.run())
    assert "in no strategy, rate or reading" in texts(app)
    button(app, "Save the coupon").click()
    fine(app.run())
    one, = coupons.read_coupons(page.bets.entries)
    assert one.kind == coupons.PLAYERS and one.text.endswith("A. Player, points: Over 22.5")
    page.world.game(2, SUN, "15:30", final=(120, 110))
    page.moment = at("2027-01-11", "09:00")
    matchups_store.save(matchups_store.store_path(page.folder), [matchups_store.Change(matchups_store.RESULT, key, {
        "game_date": SUN, "players": {"p1": [31, 25, 3, 4, 1, 2]}})], now=page.moment)
    app = page.open("My coupons")
    row = app.table[0].value.iloc[0]
    assert row["Result"] == "Won" and row["Chosen by"] == "Player bet"
    kinds = next(table.value for table in page.tab(app, "Portfolio").table if "Kind of bet" in table.value)
    assert list(kinds["Kind of bet"]) == ["**Player bets**"]


def odds(app: AppTest, first: float, second: float) -> AppTest:
    widget(app, "number_input", "_odds_1").set_value(first)
    widget(app, "number_input", "_odds_2").set_value(second)
    return fine(app.run())


def test_the_arbitrage_tab_calculates_warns_and_saves_a_pair(page):
    app = odds(page.open("Arbitrage"), 1.90, 1.90)
    assert "A calculator. To let the page look for pairs, switch on a further bookmaker in Settings" in texts(app)
    assert "**No arbitrage.**" in texts(app) and not [one for one in app.button if one.label == "Save the pair"]
    odds(app, 2.10, 2.05)
    assert "**An arbitrage.**" in texts(app) and button(app, "Save the pair").disabled
    widget(app, "selectbox", "_game").set_value("bdl:2")
    for place in range(3):
        widget(app, "checkbox", f"_check_{place}").set_value(True)
    button(fine(app.run()), "Save the pair").click()
    fine(app.run())
    first, second = coupons.read_coupons(page.bets.entries)
    assert (first.stake, second.stake) == (4900, 5100) and first.pair["id"] == second.pair["id"]
    assert {first.legs[0].side, second.legs[0].side} == {"HOME", "AWAY"}
    app = page.tab(app, "My coupons")
    assert set(app.table[0].value["Chosen by"]) == {"Arbitrage pair"}
    next(one for one in app.selectbox if one.key == "bets_chosen").set_value(first.key)
    next(one for one in fine(app.run()).checkbox if one.key.startswith("bets_half_")).set_value(True)
    button(fine(app.run()), "Make it an ordinary coupon").click()
    fine(app.run())
    left, = coupons.read_coupons(page.bets.entries)
    assert left.key == first.key and left.kind == coupons.TEST


def test_the_arbitrage_tab_names_a_middle_refuses_crossed_lines_and_sees_old_odds(page):
    app = page.open("Arbitrage")
    widget(app, "selectbox", "_market").set_value("full")
    fine(app.run())
    widget(app, "number_input", "_line_1").set_value(220.0)
    widget(app, "number_input", "_line_2").set_value(224.5)
    odds(app, 1.90, 1.90)
    assert "**A middle, not an arbitrage.**" in texts(app) and "one bet is a push" in texts(app)
    widget(app, "number_input", "_line_1").set_value(225.5)
    assert "both bets can lose" in texts(fine(app.run()))
    widget(app, "number_input", "_line_1").set_value(224.5)
    fine(app.run())
    assert "more than 10 minutes apart" not in texts(app)
    page.moment += timedelta(minutes=11)
    odds(app, 2.10, 1.90)
    assert "more than 10 minutes apart" in texts(app)
