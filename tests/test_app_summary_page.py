"""The Summary page draws the calculations, keeps the reader's choices and says plainly when there is nothing to show."""

from dataclasses import replace
from datetime import datetime, timedelta
from itertools import product as product_of
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.dataframe_util import convert_arrow_bytes_to_pandas_df  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

from nba_win_estimator.app import data, notes, summary, ui  # noqa: E402
from nba_win_estimator.app import demo as demo_module  # noqa: E402
from nba_win_estimator.app.demo import write_demo  # noqa: E402
from nba_win_estimator.app.paths import DATA_DIR_ENV, DEMO_ENV, AppPaths  # noqa: E402
from nba_win_estimator.forecast_ledger import write_csv  # noqa: E402
from nba_win_estimator.v40_daily_view import WARSAW  # noqa: E402

MAIN = Path(__file__).resolve().parents[1] / "src" / "nba_win_estimator" / "app" / "main.py"


@pytest.fixture
def demo(tmp_path, monkeypatch):
    folder = tmp_path / "demo"
    write_demo(folder)
    monkeypatch.setenv(DATA_DIR_ENV, str(folder))
    monkeypatch.setenv(DEMO_ENV, "1")
    return folder


def ui_now() -> datetime:
    return datetime.fromisoformat(demo_module.AS_OF)


def _open(tab: str = "Results") -> AppTest:
    app = AppTest.from_file(str(MAIN), default_timeout=60).run()
    app.switch_page("app_pages/summary.py").run()
    return _tab(app, tab)


def _fine(app: AppTest) -> AppTest:
    assert not app.exception, [error.value for error in app.exception]
    return app


def _texts(app: AppTest) -> str:
    return "\n".join(str(element.value) for element in (*app.markdown, *app.caption, *app.info, *app.warning,
                                                       *app.subheader))


def _tab(app: AppTest, tab: str) -> AppTest:
    app.session_state["summary_tab"] = tab
    return _fine(app.run())


def test_results_give_the_verdict_only_for_the_main_view(demo):
    app = _open()
    texts = _texts(app)
    assert f"**{summary.VERDICTS[summary.INSIDE]}**" in texts and "Read at 100 settled bets" in texts
    assert notes.SUMMARY_GRADES_TEXT in texts and notes.SUMMARY_CHANGED_TEXT not in texts
    assert {metric.label for metric in app.metric} == {"Win rate", "Return per 100 PLN staked", "Biggest drop"}
    assert "coin flips at the same odds" in texts and "to break even" in texts
    # A filter is no change of the rules, but the view then only describes.
    app.selectbox(key="summary_team").select("BOS").run()
    texts = _texts(_fine(app))
    assert notes.SUMMARY_DESCRIBES_TEXT in texts and "30 teams" in texts and "Read at 100" not in texts
    assert notes.SUMMARY_CHANGED_TEXT not in texts


def test_stakes_have_one_value_and_the_reset_restores_the_main_rules(demo):
    app = _open()
    app.slider(key="summary_slider_B").set_value(50).run()
    assert app.number_input(key="summary_number_B").value == 50
    assert notes.SUMMARY_CHANGED_TEXT in _texts(_fine(app))
    app.number_input(key="summary_number_B").set_value(30).run()
    assert app.slider(key="summary_slider_B").value == 30 and "Your stakes differ" in _texts(app)
    app.button(key="summary_set_PASS_100").click().run()
    assert app.slider(key="summary_slider_PASS").value == 100
    app.button(key="summary_reset").click().run()
    assert [app.slider(key=f"summary_slider_{grade}").value for grade in summary.GRADES] == [100, 100, 0]
    assert notes.SUMMARY_CHANGED_TEXT not in _texts(_fine(app))
    # The choices last for the session, also after a visit to another page.
    app.button(key="summary_set_A_0").click().run()
    app.switch_page("app_pages/teams.py").run()
    app.switch_page("app_pages/summary.py").run()
    assert _fine(app).slider(key="summary_slider_A").value == 0
    app = _tab(app, "Strategies")
    app.switch_page("app_pages/teams.py").run()
    app.switch_page("app_pages/summary.py").run()
    assert notes.SUMMARY_SCOREBOARD_TEXT in _texts(_fine(app))
    app.button(key="summary_set_B_0").click().run()
    assert "Every stake is 0" in _texts(_fine(app))


def test_tonight_says_that_tests_do_not_support_real_money_and_names_games_with_two_bets(demo):
    app = _open("Tonight")
    texts = _texts(app)
    assert "## 2 bets tonight" in texts and "do not support betting real money" in texts
    assert texts.count(notes.SUMMARY_PAST_TESTS) == 1 and "More than one bet on the same game" not in texts
    assert {metric.label: metric.value.replace("\u00a0", " ") for metric in app.metric} == {
        "At stake": "200 PLN", "If all win": "+170 PLN", "If all lose": "\u2212200 PLN"}
    table = app.table[0].value
    assert list(table["Your bet"]).count("not chosen") == 2 and "Check first" in table.columns
    saved = app.session_state["summary_choices"]
    app.session_state["summary_choices"] = {**saved, "strategy": summary.EVERY}
    assert "More than one bet on the same game: MIA @ CHI" in _texts(_fine(app.run()))
    for grade in ("A", "B"):
        app.button(key=f"summary_set_{grade}_0").click().run()
    assert "## No bet tonight" in _texts(app) and "Every stake is 0" in _texts(_fine(app))


def test_tonight_says_why_there_is_no_bet(demo):
    paths = AppPaths(demo, True)
    for key in ("market_journal", "q1_journal"):
        rows = [{name: "PASS" if name.endswith("tier") and value else value for name, value in row.items()}
                for row in data.read_table(paths, key).rows]
        write_csv(data.path_of(paths, key), data.EXPORTS[key].columns, rows)
    texts = _texts(_open("Tonight"))
    assert "## No bet tonight" in texts and "graded lines tonight, but none that your rules bet" in texts


def test_strategies_are_a_scoreboard_without_a_winner(demo):
    app = _open("Strategies")
    texts = _texts(app)
    assert notes.SUMMARY_SCOREBOARD_TEXT in texts and texts.count(notes.SUMMARY_PAST_TESTS) == 1
    table = app.table[0].value
    assert [name.replace("\u00a0", " ") for name in table["Strategy"]] == [
        f"**{name}**" for name in summary.STRATEGIES.values()]
    assert {"Return per 100 PLN", "Coin flips per 100 PLN"} <= set(table.columns)
    for word in ("best strategy", "winner", "recommended"):
        assert word not in texts.lower()


def test_the_strategies_use_the_stakes_that_were_chosen(demo):
    app = _open("Strategies")
    app.slider(key="summary_slider_B").set_value(10).run()
    table = _fine(app).table[0].value
    book = summary.read_book(lambda key: data.read_table(AppPaths(demo, True), key).rows)
    view = summary.View(stakes={"A": 100, "B": 10, "PASS": 0})
    today = summary.nba_today(ui_now())
    expected = [summary.money(summary.track(summary.bets(book, replace(view, strategy=name), today), view.stakes).profit)
                for name in summary.STRATEGIES]
    plain = [summary.money(summary.track(summary.bets(book, summary.View(strategy=name), today), summary.DEFAULT_STAKES).profit)
             for name in summary.STRATEGIES]
    assert list(table["Profit"]) == expected != plain


def test_the_page_uses_the_nba_date_and_not_the_date_in_utc(demo, monkeypatch):
    """At 03:00 UTC it is still the evening before in New York, and the games of that evening are tonight's."""
    monkeypatch.setattr(demo_module, "AS_OF", "2026-01-18T03:00:00+00:00")
    late = _texts(_open("Tonight"))
    assert "## 2 bets tonight" in late
    monkeypatch.setattr(demo_module, "AS_OF", "2026-01-18T17:00:00+00:00")  # Noon of the next NBA date.
    assert "## 2 bets tonight" not in _texts(_open("Tonight"))
    days = []
    verdict = summary.main_verdict
    monkeypatch.setattr(summary, "main_verdict", lambda book, today: days.append(today) or verdict(book, today))
    for moment in ("2026-01-18T03:00:00+00:00", "2026-01-18T17:00:00+00:00"):
        monkeypatch.setattr(demo_module, "AS_OF", moment)
        _open()
        assert days[-1].isoformat() == ("2026-01-17" if "T03" in moment else "2026-01-18")


def test_every_bet_lists_all_finished_picks_and_marks_the_skipped_ones(demo):
    app = _open("Every bet")
    table = app.dataframe[0].value
    book = summary.read_book(lambda key: data.read_table(AppPaths(demo, True), key).rows)
    finished = [line for line in book.lines if line.settled]
    assert len(table) == len(finished) and (table["Profit"] == "not bet").sum() == len(finished) - 179
    assert list(table["NBA date"]) == sorted(table["NBA date"], reverse=True)
    assert set(table["Result"]) == {"Won", "Lost", "Refunded"}


def test_a_bet_on_a_game_postponed_later_shows_as_refunded(demo):
    paths = AppPaths(demo, True)
    book = summary.read_book(lambda key: data.read_table(paths, key).rows)
    bet = next(line for line in choose_main(book) if line.game_date == "2026-01-14")
    # The provider postponed the game after the evening: no final, and the state was read the next morning.
    for key in ("market_journal", "q1_journal"):
        rows = [{**row, "used_in_evaluation": "No", "evaluation_note": "Awaiting final"}
                | {name: None for name in row if name.endswith(("result", "profit", "actual")) or name == "final_total"}
                if row["fixture_id"] == bet.fixture_id else row for row in data.read_table(paths, key).rows]
        write_csv(data.path_of(paths, key), data.EXPORTS[key].columns, rows)
    queue = data.read_table(paths, "results_queue").rows
    write_csv(data.path_of(paths, "results_queue"), data.EXPORTS["results_queue"].columns, [*queue, {
        "fixture_id": bet.fixture_id, "game_date": bet.game_date, "away_team_id": bet.away, "home_team_id": bet.home,
        "tipoff_utc": bet.tipoff.isoformat(), "fixture_state": "postponed",
        "source_observed_at_utc": "2026-01-15T15:00:00+00:00"}])
    app = _open("Every bet")
    table = app.dataframe[0].value
    row, = table[table["Result"] == "Refunded, game postponed"].to_dict("records")
    assert row["Game"] == bet.game and row["Your bet"] == "100\u00a0PLN" and row["Profit"] == "0\u00a0PLN"
    assert "1 refunded because the game was postponed or moved" in _texts(_tab(app, "Results"))
    _tab(app, "Strategies")
    settled = app.table[0].value.set_index("Strategy")["Settled bets"].iloc[1]
    assert len(_bet_rows(app)) == int(settled) + 1
    assert "The list also holds 1 bet refunded because the game was postponed or moved" in _texts(app)


def test_every_bet_notes_a_bet_on_an_earlier_version_of_a_line(demo):
    paths = AppPaths(demo, True)
    read = lambda: summary.read_book(lambda key: data.read_table(paths, key).rows)  # noqa: E731
    today = summary.nba_today(ui.now())
    book, view = read(), summary.View(summary.BEST_DAY)
    bet = next(line for line in summary.bets(book, view, today) if line.market == "full" and line.settled)
    verdict = summary.main_verdict(book, today)
    # A second revision of its line, stored after the first tipoff of that night but before its own.
    first = bet.tipoff - timedelta(hours=1)
    rows = data.read_table(paths, "market_journal").rows
    row = next(row for row in rows if row["fixture_id"] == bet.fixture_id and row["used_in_evaluation"] == "Yes")
    stored = (bet.tipoff - timedelta(minutes=30)).astimezone(WARSAW).replace(tzinfo=None).isoformat()
    old = {**row, "used_in_evaluation": "No", "evaluation_note": "Superseded by revision 9", "final_total": None,
           "result": None, "profit": None}
    write_csv(data.path_of(paths, "market_journal"), data.EXPORTS["market_journal"].columns, [
        *(item for item in rows if item is not row), old, {**row, "revision": "9", "recorded_pl": stored}])
    queue = data.read_table(paths, "results_queue").rows
    write_csv(data.path_of(paths, "results_queue"), data.EXPORTS["results_queue"].columns, [*queue, {
        "fixture_id": "first-game", "game_date": bet.game_date, "away_team_id": "AAA", "home_team_id": "BBB",
        "tipoff_utc": first.isoformat(), "fixture_state": "final"}])
    changed = read()
    used = next(line for line in summary.bets(changed, view, today) if line.game_date == bet.game_date)
    assert used.earlier and (used.key, used.line, used.odds, used.result) == (bet.key, bet.line, bet.odds, bet.result)
    assert summary.main_verdict(changed, today) == verdict
    app = _open("Every bet")
    assert "Note" not in app.dataframe[0].value.columns  # The main rules use the line of Evaluation.
    app.session_state["summary_choices"] = {**app.session_state["summary_choices"], "strategy": summary.BEST_DAY}
    table = _tab(app, "Every bet").dataframe[0].value
    row, = table[table["Note"] == "Earlier version of the line"].to_dict("records")
    assert row["Game"] == bet.game and row["Your bet"] != "not bet"
    assert "uses the version stored before it" in _texts(app)


def choose_main(book):
    return summary.choose(book.lines, summary.DEFAULT_STAKES, summary.BEST_GAME, book.first_tipoffs)


def test_every_tab_survives_missing_lines_games_and_results(demo, monkeypatch):
    # A summer day: the season stays, but there is no game tonight.
    monkeypatch.setattr(ui, "now", lambda: datetime.fromisoformat("2026-08-20T18:00:00+00:00"))
    app = _open("Tonight")
    assert "## No games tonight" in _texts(app) and "do not support betting real money" in _texts(app)
    saved = app.session_state["summary_choices"]
    app.session_state["summary_choices"] = {**saved, "period": "d7"}
    for tab in ("Results", "Strategies", "Every bet"):
        assert "No settled bet matches your choices yet" in _texts(_tab(app, tab))
    # No line at all, but a game tonight.
    paths = AppPaths(demo, True)
    monkeypatch.undo()
    monkeypatch.setenv(DATA_DIR_ENV, str(demo))
    monkeypatch.setenv(DEMO_ENV, "1")
    for key in ("market_journal", "q1_journal"):
        write_csv(data.path_of(paths, key), data.EXPORTS[key].columns, [])
    app = _open("Tonight")
    assert "No line is stored yet" in _texts(app) and "No graded line for tonight" in _texts(app)
    assert f"**{summary.VERDICTS[summary.TOO_EARLY]}**" in _texts(_tab(app, "Results"))


# --- The bets behind the numbers -----------------------------------------------------------------------------------

BET_COLUMNS = ["Date", "Game", "Pick", "Grade", "Cautious EV", "Result", "Profit"]
STAKES = ({"A": 100, "B": 100, "PASS": 0}, {"A": 50, "B": 0, "PASS": 30}, {"A": 0, "B": 0, "PASS": 0})


def _views(teams):
    for number, (team, product, period, strategy) in enumerate(product_of(
            [summary.ALL_TEAMS, *teams], summary.PRODUCTS, summary.PERIODS, summary.STRATEGIES)):
        for stakes in STAKES:
            yield number, summary.View(strategy, stakes, team, product, period)


def _bet_rows(app: AppTest):
    return next((item.value for item in app.dataframe if list(item.value.columns) == BET_COLUMNS), None)


def _choose(app: AppTest, view: summary.View) -> AppTest:
    app.session_state["summary_choices"] = {**app.session_state["summary_choices"], "strategy": view.strategy,
                                            "team": view.team, "product": view.product, "period": view.period,
                                            "stakes": dict(view.stakes)}
    return _fine(app.run())


def _numbers(text: str) -> float:
    return float(text.replace("\u00a0", "").replace(summary.MINUS, "-").replace("PLN", ""))


def test_the_listed_bets_give_the_same_numbers_for_every_combination_of_filters(demo):
    book = summary.read_book(lambda key: data.read_table(AppPaths(demo, True), key).rows)
    today, seen = datetime.fromisoformat("2026-01-17T18:00:00+00:00").date(), 0
    for _, view in _views(book.teams):
        placed = summary.bets(book, view, today)
        result, listed = summary.track(placed, view.stakes), summary.finished(placed)
        assert len(listed) == result.settled + result.void
        assert sum(summary.outcome(line) == "Won" for line in listed) == result.won
        assert sum(summary.profit(line, view.stakes) for line in listed) == pytest.approx(result.profit)
        assert [line.game_date for line in listed] == sorted((line.game_date for line in listed), reverse=True)
        seen += bool(listed)
    assert seen > 300


@pytest.mark.parametrize("part", range(3))
def test_the_results_table_follows_the_choices_and_matches_the_numbers_above_it(demo, part):
    app, checked = _open(), 0
    for number, view in list(_views(["BOS"]))[part::10]:  # Ten is no multiple of a filter, so each part meets every choice.
        _choose(app, view)
        rows, texts = _bet_rows(app), _texts(app)
        if rows is None:
            assert "settled bet matches your choices" in texts or "Every stake is 0" in texts
            continue
        heading = next(item.value for item in app.markdown if item.value.startswith("# "))
        profit = _numbers(heading.split("[")[-1].strip("]# "))
        assert f"{len(rows)} settled bet{'' if len(rows) == 1 else 's'}" in texts, number
        won, lost = (rows["Result"] == "Won").sum(), (rows["Result"] == "Lost").sum()
        assert f"{won} of {won + lost} bet{'' if won + lost == 1 else 's'} won" in texts
        assert rows["Profit"].sum() == pytest.approx(profit)
        checked += 1
    assert checked >= 5


def test_the_strategies_tab_lists_the_bets_of_one_strategy_starting_with_the_chosen_one(demo):
    app = _open("Strategies")

    def check(name: str) -> None:
        rows = _bet_rows(app)
        board = app.table[0].value.set_index("Strategy")
        numbers = board.loc[f"**{summary.STRATEGIES[name]}**".replace(" ", summary.SPACE)]
        assert app.button_group(key="summary_listed").value == name
        assert len(rows) == int(numbers["Settled bets"]) and rows["Profit"].sum() == pytest.approx(_numbers(numbers["Profit"]))
        won, lost = (rows["Result"] == "Won").sum(), (rows["Result"] == "Lost").sum()
        assert numbers["Win rate"] == summary.percent(won / (won + lost))

    check(summary.BEST_GAME)
    app.button_group(key="summary_listed").set_value(summary.BEST_DAY).run()
    check(summary.BEST_DAY)
    app.button_group(key="summary_period").set_value("d30").run()
    check(summary.BEST_DAY)  # A filter keeps the listed strategy.
    app.button_group(key="summary_strategy").set_value(summary.EVERY).run()
    check(summary.EVERY)  # Another strategy above starts the list with it.


def test_tonight_shows_the_same_columns_and_waits_for_the_results(demo):
    app = _open("Tonight")
    table = app.table[0].value
    assert set(BET_COLUMNS) <= set(table.columns)
    mine = table[table["Your bet"] != "not chosen"]
    assert len(mine) == 2 and set(mine["Result"]) == {"waiting"} and set(mine["Profit"]) == {"–"}
    assert list(mine["Cautious EV"]) == ["+0.182", "+0.090"]
    assert set(table[table["Your bet"] == "not chosen"]["Profit"]) == {"not bet"}
    checks = " ".join(table["Check first"])
    assert "Demo player DAL-9 returns after 24 missed games: no model knows about it" in checks
    assert "Uncertain: Demo player MIA-2. The grade uses the worst case" in checks


def test_a_line_of_the_older_method_shows_its_stored_ev_marked(demo):
    book = summary.read_book(lambda key: data.read_table(AppPaths(demo, True), key).rows)
    old = [line for line in book.lines if line.older_method]
    assert old and all(line.ev_robust is None and line.shown_ev == line.ev for line in old)
    assert max(line.game_date for line in old) <= "2025-11-09"
    app = _open()
    shown = _display(app.dataframe[0])
    assert shown["Cautious EV"].iloc[-1].endswith(" (EV, older method)")
    assert shown["Cautious EV"].iloc[0] in {"+0.044", "+0.043"} and "EV, older method" in _texts(app)
    every = _display(_tab(app, "Every bet").dataframe[0])
    assert every["Cautious EV"].str.endswith("(EV, older method)").sum() == len(
        [line for line in old if line.settled])


def _display(element):
    """The texts a styled table shows instead of its numbers."""
    return convert_arrow_bytes_to_pandas_df(element.proto.arrow_data.styler.display_values)


def test_a_postponed_bet_is_listed_with_its_note_and_no_profit(demo):
    paths = AppPaths(demo, True)
    book = summary.read_book(lambda key: data.read_table(paths, key).rows)
    bet = next(line for line in choose_main(book) if line.game_date == "2026-01-14")
    postponed = [summary.replace(line, result=None, points=None, off=True) if line.fixture_id == bet.fixture_id else line
                 for line in choose_main(book)]
    listed = summary.finished(postponed)
    row = next(line for line in listed if line.fixture_id == bet.fixture_id)
    assert summary.outcome(row) == "Refunded, game postponed" and summary.profit(row, summary.DEFAULT_STAKES) == 0
    waiting = summary.replace(row, off=False)
    assert summary.outcome(waiting) == "waiting" and summary.profit(waiting, summary.DEFAULT_STAKES) is None
    assert waiting not in summary.finished([waiting])
