"""The tab Tonight: what it says, what it stores, the second bookmaker, and the two examples of the Demo."""

from datetime import date, timedelta

import pytest
from bets_world import at
from chance_world import poland, season
from test_app_my_bets_page import MAIN, SUN, Page, button, fine, page, texts, widget

from nba_win_estimator import bets_store, market_store, market_values
from nba_win_estimator.app import coupons, portfolio, proposal, runs
from nba_win_estimator.app.demo import write_demo
from nba_win_estimator.app.paths import DATA_DIR_ENV, DEMO_ENV
from nba_win_estimator.closing_lines import LINE_COLUMNS
from nba_win_estimator.forecast_ledger import write_csv
from nba_win_estimator.v41_market import JOURNAL_COLUMNS

AppTest = pytest.importorskip("streamlit.testing.v1").AppTest
assert page  # The fixture of the other file.


PICKS = "Tonight's picks"


def lines(page: Page, *rows, clv=()) -> None:
    """Store tonight's totals an hour before now: number, side, line, grade."""
    page.write()
    out = page.folder / "exports" / "current"
    games = {row["fixture_id"]: row for row in page.world.fixtures}
    write_csv(out / "market_journal.csv", JOURNAL_COLUMNS, [{
        **{key: games[f"bdl:{number}"][key] for key in ("fixture_id", "game_date", "away_team_id", "home_team_id")},
        "tipoff_pl": poland(at(SUN, "15:30" if number == 2 else "19:00")), "revision": 1,
        "recorded_pl": poland(at(SUN) - timedelta(hours=1)), "late": "No", "line": value, "odds_over": 1.85, "odds_under": 1.85,
        "status": "Priced", "side": side, "tier": grade, "ev_robust": 0.03, "used_in_evaluation": "No",
        "evaluation_note": "Awaiting final"} for number, side, value, grade in rows])
    write_csv(out / "clv_lines.csv", LINE_COLUMNS, clv)


def show(page: Page) -> AppTest:
    """The page without writing the exports again."""
    return fine(AppTest.from_file(str(MAIN), default_timeout=60).run().switch_page("app_pages/my_bets.py").run())


def headline(app: AppTest) -> str:
    return next(one.value for one in app.markdown if one.value.startswith("## "))[3:]


def capital(page: Page, amount: float) -> None:
    moment = at("2027-01-10", "08:00")
    page.bets.save([bets_store.Change(bets_store.BALANCE, "start", portfolio.confirmation_body(moment, round(amount * 100), round(
        amount * 100), portfolio.PAYMENT))], moment)


def kinds(page: Page, kind: str) -> list:
    return [entry for entry in page.bets.entries if entry.kind == kind]


def test_it_opens_first_and_says_when_nothing_is_entered(page):
    page.write()
    app = show(page)
    assert app.session_state["bets_tab"] == "Tonight" and headline(app) == "No lines for tonight yet"
    assert "Enter tonight's lines on the Inputs page" in texts(app) 
    app.button(key="bets_start").click()
    assert fine(app.run()).session_state["bets_tab"] == "Portfolio" and "Start with the money you have" in texts(app)
    page.world.fixtures.clear()
    page.write()
    assert headline(show(page)) == "No games tonight"
    assert not page.bets.path.exists()


def test_without_an_edge_the_answer_is_nothing_and_is_stored_once(page):
    capital(page, 1000)
    lines(page, (2, "OVER", 224.5, "A"), (3, "UNDER", 215.5, "C"))
    app = show(page)
    assert headline(app) == PICKS and "**Suggested stake: 0 PLN.** The model has not yet proven an edge" in texts(app)
    assert [one.proto.text for one in app.get("progress")] == [f"0.0 of {points} points" for points in ("1.9", "0.9", "0.7")]
    assert {one.label: one.value.replace("\u00a0", " ") for one in app.metric} == {"Capital": "1 000 PLN", "Left this week": "50 PLN"}
    shown = app.table[0].value
    assert "Real chance" not in shown and "Every pick starts at 50% until closing lines" in texts(app)
    assert list(shown["Needed"]) == ["54.1%"] and list(shown["Decision"]) == ["No edge"]
    fine(app.run())
    stored, = kinds(page, bets_store.PROPOSAL)
    assert stored.key == SUN and stored.body["bets"] == [] and stored.body["capital"] == 100_000


def test_a_reading_on_too_few_dates_is_named_and_gives_no_bet(page):
    capital(page, 1000)
    start = date.fromordinal(date(2026, 12, 1).toordinal() // 14 * 14)  # 20 dates in two blocks of 14 days.
    lines(page, (2, "OVER", 224.5, "A"), clv=season(100, 3.0, first=start, per_day=5))
    app = show(page)
    assert headline(app) == PICKS
    assert "Too few dates at 100 lines: a reading needs 20 NBA dates and 3 blocks of 14 days" in texts(app)


def test_a_confirmed_edge_is_proposed_and_opens_the_filled_form(page):
    capital(page, 1000)
    lines(page, (2, "OVER", 224.5, "A"), (3, "UNDER", 215.5, "B"), clv=season(100, 3.0))
    app = show(page)
    assert headline(app) == "2 singles tonight" and len(kinds(page, bets_store.READING)) == 1
    app.button(key="bets_place_0").click()
    fine(app.run())
    assert app.session_state["bets_tab"] == "Add a coupon"
    assert widget(app, "selectbox", "_game_1").value == "bdl:2" and widget(app, "number_input", "_full_line").value == 224.5
    assert "This is the program's proposal." in texts(app)
    assert next(one.value for one in app.metric if one.label == "Real chance now") != "50.0%"
    button(app, "Save the coupon").click()
    fine(app.run())
    one, = coupons.read_coupons(page.bets.entries)
    assert one.origin == coupons.PROGRAM and one.legs[0].shown["decision"] == proposal.BET
    assert one.stake == kinds(page, bets_store.PROPOSAL)[0].body["bets"][0]["stake"] == 1000
    app = page.tab(app, "Tonight")
    assert headline(app) == "One single tonight"
    assert proposal.HAVE in list(app.table[0].value["Decision"])
    assert "40 PLN" in next(one.value for one in app.metric if one.label == "Left this week").replace("\u00a0", " ")


def test_my_choices_are_saved_and_remembered(page):
    capital(page, 1000)
    lines(page, (2, "OVER", 224.5, "A"))
    app = show(page)
    app.button_group(key="bets_tax_0").set_value("12")
    fine(app.run())
    assert "pays 16.28 PLN, so the real odds are 1.63" in texts(app)
    app.button_group(key=f"bets_mode_{SUN}_0").set_value("day")
    fine(app.run())
    app = show(page)
    assert app.button_group(key="bets_tax_1").value == "12" and app.button_group(key=f"bets_mode_{SUN}_1").value == "day"
    page.moment = at("2027-01-11")
    assert show(page).button_group(key="bets_mode_2027-01-11_1").value == "game"  # Best per day only for its evening.


def test_my_choices_can_be_switched_back_and_forth_in_one_visit(page):
    """Each click is one entry: a widget that finds its old self again would save for ever."""
    capital(page, 1000)
    lines(page, (2, "OVER", 224.5, "A"))
    app = show(page)
    for number, value in enumerate(("12", "none", "12", "none")):
        app.button_group(key=f"bets_tax_{number}").set_value(value)
        fine(app.run())
        app.toggle(key=f"bets_fun_{number}").set_value(value == "12")
        fine(app.run())
        app.button_group(key=f"bets_mode_{SUN}_{number}").set_value("day" if value == "12" else "game")
        fine(app.run())
        assert app.button_group(key=f"bets_tax_{number + 1}").value == value
        assert len(kinds(page, bets_store.SETTING)) == 3 * (number + 1)
    fine(app.run())
    assert len(kinds(page, bets_store.SETTING)) == 12


def test_a_choice_made_in_another_tab_is_shown_and_not_undone(page):
    capital(page, 1000)
    lines(page, (2, "OVER", 224.5, "A"))
    first, other = show(page), show(page)
    other.button_group(key="bets_tax_0").set_value("12")
    fine(other.run())
    fine(first.run())
    assert first.button_group(key="bets_tax_1").value == "12"
    first.button_group(key="bets_tax_1").set_value("none")
    fine(first.run())
    fine(other.run())
    assert other.button_group(key="bets_tax_2").value == "none" and len(kinds(page, bets_store.SETTING)) == 2


def test_the_name_of_the_other_bookmaker_can_be_changed_back(page):
    lines(page, (2, "OVER", 224.5, "A"))
    app = show(page)
    for number, name in enumerate(("Betbook", "Otherbook", "Betbook")):
        app.text_input(key=f"bets_book_{number}").set_value(name)
        fine(app.run())
    assert app.text_input(key="bets_book_3").value == "Betbook" and len(kinds(page, bets_store.SETTING)) == 3


def test_a_coupon_on_the_later_game_after_the_first_tipoff_follows_the_proposal(page):
    """The night has begun at 15:30; the coupon on the game of 19:00 is placed now, and is not offered again."""
    capital(page, 1000)
    lines(page, (3, "UNDER", 215.5, "A"))
    page.moment = at(SUN, "16:30")
    app = show(page)
    app.toggle(key="bets_fun_0").set_value(True)
    fine(app.run())
    button(app, "I placed this coupon").click()
    fine(app.run())
    assert "This is the coupon of the fun plan." in texts(app) and "marked as estimated" not in texts(app)
    button(app, "Save the coupon").click()
    fine(app.run())
    one, = coupons.read_coupons(page.bets.entries)
    assert (one.placed_at, one.estimated, one.origin) == (page.moment, False, coupons.FUN)
    assert "The fun plan offers nothing" in texts(page.tab(app, "Tonight"))


def test_the_fun_plan_offers_one_coupon_with_its_cost(page):
    capital(page, 1000)
    lines(page, (2, "OVER", 224.5, "B"), (3, "UNDER", 215.5, "A"))
    app = show(page)
    app.toggle(key="bets_fun_0").set_value(True)
    fine(app.run())
    assert headline(app) == PICKS and "Fun plan, 1 of 3 this week" in texts(app)
    assert "Average cost: **0.75 PLN** at a 50% chance" in texts(app) and "Skip it below" not in texts(app)
    button(app, "I placed this coupon").click()
    fine(app.run())
    assert "This is the coupon of the fun plan." in texts(app)
    button(app, "Save the coupon").click()
    fine(app.run())
    assert coupons.read_coupons(page.bets.entries)[0].origin == coupons.FUN
    assert "The fun plan offers nothing" in texts(page.tab(app, "Tonight"))


def second(app: AppTest):
    return next(one for one in app.number_input if (one.key or "").startswith("bets_second_"))


def test_a_second_line_counts_only_when_both_were_looked_at_together(page):
    capital(page, 1000)
    lines(page, (2, "OVER", 224.5, "A"))  # Stored an hour ago.
    app = show(page)
    assert second(app).disabled  # A bookmaker needs a name.
    app.text_input(key="bets_book_0").set_value("Betbook")
    fine(app.run())
    second(app).set_value(226.5)
    fine(app.run())
    saved, = kinds(page, bets_store.LINE)
    assert (saved.body["book"], saved.body["line"], saved.body["my_line"]) == ("Betbook", 226.5, 224.5)
    assert "not typed within 10 minutes" in texts(app) and "Real chance" not in app.table[0].value
    button(app, "Both are still right: 224.5 and 226.5").click()
    fine(app.run())
    assert "Keep your line, it is better" in texts(app) and app.table[0].value["Real chance"][0] == "**52.2%**"
    second(app).set_value(None)
    fine(app.run())
    assert kinds(page, bets_store.LINE)[-1].body["removed"] and "Real chance" not in app.table[0].value


def test_my_line_is_confirmed_first_and_a_large_gap_asks_for_a_second_look(page):
    capital(page, 1000)
    lines(page, (2, "OVER", 224.5, "A"))
    app = show(page)
    button(app, "My line is still 224.5").click()
    fine(app.run())
    assert len(kinds(page, bets_store.CHECK)) == 1
    app.text_input(key="bets_book_0").set_value("Betbook")
    fine(app.run())
    second(app).set_value(220.5)
    fine(app.run())
    assert "4 apart: check both lines again first" in texts(app) and "Real chance" not in app.table[0].value
    button(app, "I checked both: 224.5 and 220.5").click()
    fine(app.run())
    assert "Take the line of Betbook, 220.5" in texts(app) and app.table[0].value["Real chance"][0] == "**54.4%**"
    assert headline(app) == "One single tonight"
    button(app, "I placed this coupon").click()
    fine(app.run())
    assert widget(app, "number_input", "_full_line").value == 220.5


def test_a_second_line_that_cannot_be_right_is_refused(page):
    lines(page, (2, "OVER", 224.5, "A"))
    app = show(page)
    app.text_input(key="bets_book_0").set_value("Betbook")
    fine(app.run())
    second(app).set_value(226.3)
    fine(app.run())
    assert "multiple of 0.5" in texts(app) and not kinds(page, bets_store.LINE)


def test_nothing_is_stored_while_an_operation_writes_the_exports(page, monkeypatch):
    capital(page, 1000)
    lines(page, (2, "OVER", 224.5, "A"))
    monkeypatch.setattr(runs, "busy_reason", lambda data_dir: "Daily Update is running.")
    assert headline(show(page)) == PICKS and not kinds(page, bets_store.PROPOSAL)


def test_a_busy_file_is_named_and_the_answer_still_shown(page, monkeypatch):
    capital(page, 1000)
    lines(page, (2, "OVER", 224.5, "A"))
    save = bets_store.save

    def busy(path, changes, **options):
        changes = list(changes)
        if any(change.kind == bets_store.PROPOSAL for change in changes):
            raise bets_store.BetsError("The bets file is busy. Wait a moment and try again; nothing was saved.")
        return save(path, changes, **options)

    monkeypatch.setattr(bets_store, "save", busy)
    app = show(page)
    assert headline(app) == PICKS and "The bets file is busy" in texts(app)


@pytest.fixture
def demo(tmp_path, monkeypatch):
    folder = tmp_path / "demo"
    write_demo(folder)
    monkeypatch.setenv(DATA_DIR_ENV, str(folder))
    monkeypatch.setenv(DEMO_ENV, "1")
    return folder


def test_the_demo_shows_both_examples_on_every_tab_and_saves_nothing(demo):
    path = bets_store.bets_path(demo)
    before = path.read_bytes()
    app = AppTest.from_file(str(MAIN), default_timeout=60).run().switch_page("app_pages/my_bets.py").run()
    assert headline(fine(app)) == PICKS
    app.button_group(key="bets_example").set_value("edge")
    assert headline(fine(app.run())) == "2 singles tonight"
    app.button(key="bets_place_0").click()
    assert "This is the program's proposal." in texts(fine(app.run()))
    app.session_state["bets_tab"] = "Tonight"
    fine(app.run())
    app.button_group(key="bets_tax_0").set_value("12")
    assert headline(fine(app.run())) == "One double tonight"
    app.toggle(key="bets_fun_0").set_value(True)
    app.button_group(key="bets_example").set_value("none")
    fine(app.run())
    assert headline(app) == PICKS and "Fun plan, 1 of 3 this week" in texts(app)
    for tab, needle in (("Add a coupon", "Copy it from the coupon"), ("Portfolio", "You and the program"),
                        ("My coupons", "coupons, newest first")):
        app.session_state["bets_tab"] = tab
        assert needle in texts(fine(app.run()))
        saves = [one for one in app.button if one.label.startswith(("Save", "Confirm", "Remove"))]
        assert all(one.disabled for one in saves)
    assert path.read_bytes() == before


def test_the_demo_is_the_same_every_time_and_keeps_an_existing_file(demo, tmp_path):
    entries = bets_store.read(bets_store.bets_path(demo))
    write_demo(tmp_path / "again")
    assert bets_store.read(bets_store.bets_path(tmp_path / "again")) == entries
    bets_store.bets_path(tmp_path / "again").write_bytes(b"mine")
    write_demo(tmp_path / "again")
    assert bets_store.bets_path(tmp_path / "again").read_bytes() == b"mine"


# --- Tonight's picks, my own odds and the winner -----------------------------------------------------------------


def typed(page: Page, market: str, line: float, first: float | None, second: float | None) -> None:
    """My own odds for the game SUN, number 2, typed an hour before now."""
    game = next(row for row in page.world.fixtures if row["fixture_id"] == "bdl:2")
    body = {"line": line, "first": first, "second": second}
    path = market_store.store_path(page.folder)
    change = market_values.own_change(market_store.read_or_empty(path), {name: game[name] for name in market_store.IDENTITY},
                                      market, *body.values())
    market_store.save(path, [change], now=at(SUN) - timedelta(hours=1))


def test_i_bet_this_opens_the_form_with_an_empty_stake(page):
    lines(page, (2, "OVER", 224.5, "A"), (3, "UNDER", 215.5, "B"))
    app = show(page)
    assert len([one for one in app.button if one.label == "I bet this"]) == 2
    app.button(key="bets_pick_1").click()
    fine(app.run())
    assert app.session_state["bets_tab"] == "Add a coupon"
    assert widget(app, "selectbox", "_game_1").value == "bdl:3" and widget(app, "number_input", "_full_line").value == 215.5
    assert widget(app, "number_input", "_stake").value is None


def test_a_started_game_cannot_be_bet_and_best_per_day_names_one(page):
    lines(page, (2, "OVER", 224.5, "B"), (3, "UNDER", 215.5, "A"))
    page.moment = at(SUN, "16:00")
    app = show(page)
    assert [one.disabled for one in app.button if one.label == "I bet this"] == [True, False]
    app.button_group(key=f"bets_mode_{SUN}_0").set_value("day")
    fine(app.run())
    assert [one.disabled for one in app.button if one.label == "I bet this"] == [False]
    assert "Summary is set to Best per game and My bets to Best per day" in texts(app)


def test_summary_and_my_bets_name_the_same_picks_for_the_same_choice(page):
    lines(page, (2, "OVER", 224.5, "A"), (3, "UNDER", 215.5, "B"))
    app = show(page)
    mine = [one.value for one in app.markdown if one.value.startswith("**Full\u00a0game:")]
    app.switch_page("app_pages/summary.py").run()
    app.session_state["summary_tab"] = "Tonight"
    fine(app.run())
    table = app.table[0].value
    assert list(table["Your bet"]) == ["**100\u00a0PLN**"] * 2 and len(mine) == 2
    plain = " ".join(mine).replace("\u00a0", " ")
    assert all(pick.replace("\u00a0", " ").split(" at ")[0] in plain for pick in table["Pick"])
    assert "Summary and My bets name the same picks" in texts(app)


def test_my_typed_odds_replace_the_default_in_the_proposal(page):
    capital(page, 1000)
    lines(page, (2, "OVER", 224.5, "A"), clv=season(100, 3.0))
    typed(page, "full", 224.5, 1.70, 2.05)
    app = show(page)
    assert headline(app) == PICKS and "**224.5** at 1.70" in texts(app).replace("\u00a0", " ")
    assert list(app.table[0].value["Needed"]) == ["58.8%"] and list(app.table[0].value["Odds"]) == ["1.70"]
    typed(page, "full", 224.5, 1.97, 1.97)  # Two equal sides: it starts at one half.
    app = show(page)
    assert headline(app) == "One single tonight" and list(app.table[0].value["Needed"]) == ["51.3%"]  # 1.97 counts as 1.95.
    bet, = kinds(page, bets_store.PROPOSAL)[-1].body["bets"]
    assert bet["odds"] == 1.97 and bet["legs"][0]["shown"]["odds"] == 1.97
    even = bet["chance"]
    typed(page, "full", 224.5, 2.20, 1.65)  # The bookmaker itself gives my side 42.9%: the pick starts there.
    app = show(page)
    assert headline(app) == PICKS and list(app.table[0].value["Real chance"]) == [f"**{even - 0.5 + 1.65 / 3.85:.1%}**"]
    typed(page, "full", 223.5, 1.60, 2.20)  # For another line than the priced one: the default counts.
    assert list(show(page).table[0].value["Odds"]) == ["1.85 (default)"]


def test_a_winner_coupon_is_typed_and_stands_apart(page):
    capital(page, 1000)
    lines(page, (2, "OVER", 224.5, "A"))
    app = page.tab(show(page), "Add a coupon")
    widget(app, "selectbox", "_game_1").set_value("bdl:2")
    widget(app, "selectbox", "_market_1").set_value("winner")
    fine(app.run())
    next(one for one in app.button_group if one.key.endswith("_winner_side")).set_value("AWAY")
    widget(app, "number_input", "_stake").set_value(10)
    widget(app, "number_input", "_payout").set_value(31)
    fine(app.run())
    assert "A bet on the winner is a test" in texts(app)
    assert next(one.value for one in app.metric if one.label == "Real chance now") == "–"
    button(app, "Save the coupon").click()
    fine(app.run())
    one, = coupons.read_coupons(page.bets.entries)
    assert one.winner and one.legs[0].pick == f"Winner: {one.legs[0].away}" and one.origin == coupons.OWN
    app = page.tab(app, "Portfolio")
    row = next(table.value for table in app.table if "Reading" in table.value).set_index("Coupons").loc["**Winner (test)**"]
    kinds_shown = next(table.value for table in app.table if "Kind of bet" in table.value)
    assert list(kinds_shown["Kind of bet"]) == ["**Winner (test)**"]
    assert row["Reading"] == "None: a test"
    assert proposal.HAVE not in texts(page.tab(app, "Tonight"))  # A test blocks no pick.
