"""The short tables of the Today page, their switch, the possible lineups and a first game back."""

from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from nba_win_estimator.app import data, notes, player_rows, today_rows  # noqa: E402
from nba_win_estimator.app.demo import write_demo  # noqa: E402
from nba_win_estimator.app.paths import DATA_DIR_ENV, DEMO_ENV, AppPaths  # noqa: E402
from nba_win_estimator.forecast_ledger import write_csv  # noqa: E402
from nba_win_estimator.freshness import STALE  # noqa: E402

MAIN = Path(__file__).resolve().parents[1] / "src" / "nba_win_estimator" / "app" / "main.py"
TOTAL_COLUMNS = ["Game", "Home pts", "Away pts", "Line", "Pick", "Cautious EV", "Grade"]
Q1_COLUMNS = ["Game", "Home Q1", "Away Q1", "Pick", "Cautious EV", "Grade", "Note"]


@pytest.fixture
def demo(tmp_path, monkeypatch):
    folder = tmp_path / "demo"
    write_demo(folder)
    monkeypatch.setenv(DATA_DIR_ENV, str(folder))
    monkeypatch.setenv(DEMO_ENV, "1")
    return folder


def _open() -> AppTest:
    app = AppTest.from_file(str(MAIN), default_timeout=60).run()
    assert not app.exception, [error.value for error in app.exception]
    return app


def _texts(app: AppTest) -> str:
    return "\n".join(str(element.value) for element in (*app.markdown, *app.caption, *app.info, *app.warning))


def _table(app: AppTest, columns: list[str]) -> list[dict]:
    found, = (item.value for item in app.table if list(item.value.columns) == columns)
    return found.to_dict("records")


def _rewrite(folder: Path, key: str, change) -> None:
    paths = AppPaths(folder, True)
    rows = [dict(row) for row in data.read_table(paths, key).rows]
    write_csv(data.path_of(paths, key), data.EXPORTS[key].columns, change(rows))


def test_today_opens_short_with_one_plain_line_and_the_help_text(demo):
    app = _open()
    texts = _texts(app)
    assert texts.count(notes.SIGNAL_LINE) == 2 and texts.count(notes.CAUTIOUS_EV_TEXT) == 2
    assert notes.TIER_NOTE not in texts and "Price (T2 shrink to line)" not in [item.value for item in app.subheader]
    assert _table(app, TOTAL_COLUMNS) == [
        {"Game": "DAL @ DEN", "Home pts": "116.4", "Away pts": "111.1", "Line": "224.5", "Pick": "Over",
         "Cautious EV": "+0.090", "Grade": "A"},
        {"Game": "MIA @ CHI", "Home pts": "110.0", "Away pts": "111.0", "Line": "216.5", "Pick": "Over",
         "Cautious EV": "+0.182", "Grade": "A"}]
    first, second = _table(app, Q1_COLUMNS)
    assert (first["Pick"], first["Grade"], first["Note"]) == (
        "Away Over 26.5", "PASS", "Demo player DAL-9 returns after 24 missed games")
    assert (second["Pick"], second["Cautious EV"], second["Grade"], second["Note"]) == (
        "Total Over 54.5", "+0.024", "B", "Depends on Demo player MIA-2")


def test_the_switch_shows_the_full_tables_in_both_tabs_and_is_remembered(demo):
    app = _open()
    assert not app.toggle(key="today_advanced_lines").value and not app.toggle(key="today_advanced_q1").value
    app.toggle(key="today_advanced_q1").set_value(True).run()
    assert app.toggle(key="today_advanced_lines").value  # One choice for both tabs.
    assert not app.table[:] or all(list(item.value.columns) not in (TOTAL_COLUMNS, Q1_COLUMNS) for item in app.table)
    signal = next(item.value for item in app.dataframe if "EV robust" in item.value.columns)
    assert {"Total line", "Odds", "Side", "P(over)", "EV", "EV robust", notes.TIER_LABEL, "Reason", "Line status",
            "Result", "Recorded"} <= set(signal.columns)
    assert any("Fair odds over" in item.value.columns for item in app.dataframe)
    q1 = next(item.value for item in app.dataframe if "Total EV robust" in item.value.columns)
    assert {"Tipoff", "Base", "Flags", "Total Q1", "Home P(over)", "Away EV", "Status", "Total reason",
            "Uncertain players", "First game back"} <= set(q1.columns)
    app.switch_page("app_pages/journal.py").run()
    app.switch_page("app_pages/today.py").run()
    assert app.toggle(key="today_advanced_lines").value and app.toggle(key="today_advanced_q1").value
    app.toggle(key="today_advanced_lines").set_value(False).run()
    assert not app.toggle(key="today_advanced_q1").value and _table(app, TOTAL_COLUMNS)


def test_a_finished_game_keeps_its_result_next_to_the_grade_and_a_stale_line_has_no_pick(demo):
    app = _open()
    app.radio(key="today_date").set_value("Archive").run()
    stale, finished = _table(app, TOTAL_COLUMNS)
    assert stale["Game"] == "NYK @ BOS" and stale["Line"] == "220.5" and not stale["Pick"] and not stale["Cautious EV"]
    exported = next(row for row in data.read_table(AppPaths(demo, True), "daily_ensemble").rows
                    if row.get("fixture_id") == "SYNTH-02")
    mark = {"WIN": "✓ won", "LOSS": "✗ lost", "PUSH": "= refunded"}[exported["market_result"]]
    assert finished["Grade"] == f"{exported['market_tier']} {mark}"


def test_a_game_without_a_line_shows_its_points_and_an_empty_pick(demo):
    def no_line(rows):
        return [{**row, **{name: None for name in row if name.startswith("market_") and row["fixture_id"] == "SYNTH-04"}}
                for row in rows]
    _rewrite(demo, "daily_ensemble", no_line)
    row = _table(_open(), TOTAL_COLUMNS)[1]
    assert row == {"Game": "MIA @ CHI", "Home pts": "110.0", "Away pts": "111.0", "Line": "", "Pick": "",
                   "Cautious EV": "", "Grade": ""}


def test_fifteen_games_each_have_one_row_in_both_short_tables(demo):
    def fifteen(rows):
        game = next(row for row in rows if row.get("fixture_id") == "SYNTH-04")
        return [*(row for row in rows if row.get("fixture_id") != "SYNTH-04"), *(
            {**game, "fixture_id": f"SYNTH-9{number:02d}", "matchup": f"T{number:02d} @ CHI",
             "away_team_id": f"T{number:02d}"} for number in range(14))]
    for key in ("daily_ensemble", "q1_forecasts"):
        _rewrite(demo, key, fifteen)
    app = _open()
    names = ["DAL @ DEN", *(f"T{number:02d} @ CHI" for number in range(14))]
    assert [row["Game"] for row in _table(app, TOTAL_COLUMNS)] == names
    assert [row["Game"] for row in _table(app, Q1_COLUMNS)] == names


def test_a_first_game_back_warns_beside_the_total_and_keeps_its_grade(demo):
    app = _open()
    titles = [str(item.proto.title) for item in app.warning]
    assert titles.count("First game back") == 2  # Total lines and Game detail.
    assert "DAL @ DEN: Demo player DAL-9 returns after 24 missed games" in _texts(app)
    assert notes.RETURN_TOTAL_TEXT in _texts(app) and _table(app, TOTAL_COLUMNS)[0]["Grade"] == "A"


def test_game_detail_lists_the_possible_lineups_with_the_worst_case_marked(demo):
    app = _open()
    app.selectbox(key="today_game").select("MIA @ CHI").run()
    cases = next(item.value for item in app.table if "Who plays" in item.value.columns).to_dict("records")
    assert [row["Who plays"] for row in cases] == ["Demo player MIA-2 plays (main case)", "Demo player MIA-2 out"]
    assert [row["Flags"] for row in cases] == ["1 / 0", "1 / 1"]
    assert [row["Total Over 54.5"] for row in cases] == ["+0.058", "**+0.024** (worst case)"]
    assert [row["Away Under 26.5"] for row in cases] == ["**\u22120.041** (worst case)", "\u22120.007"]
    assert "Total Over 54.5 · cautious EV +0.024 · **B** · depends on Demo player MIA-2" in _texts(app)
    players = next(item.value for item in app.dataframe if "Stored status" in item.value.columns)
    assert len(players) == 16
    assert players.set_index("Player").loc["Demo player MIA-2", "Stored status"] == "Uncertain"


# --- The rules of the short tables -------------------------------------------------------------------------------


def _q1(**values) -> dict:
    return {"fixture_id": "F", "matchup": "A @ B", "tipoff_pl": "2026-01-18T01:30:00", "flag_status": "confirmed",
            "offsets_home": "28.0", "offsets_away": "27.0", "b0_home": "28.4", "b0_away": "27.2",
            "signal_status": "Priced", "priced_variant": "b0_offsets", **values}


def _line(market: str, tier: str, robust: object, side: str = "OVER", **values) -> dict:
    return {f"{market}_line": "27.5", f"{market}_side": side, f"{market}_tier": tier, f"{market}_ev_robust": robust,
            **{f"{market}_{name}": value for name, value in values.items()}}


def test_the_best_q1_line_has_the_highest_grade_then_ev_then_the_fixed_order():
    best = today_rows.best_q1
    assert best(_q1(**_line("total", "B", "0.049"), **_line("home", "A", "0.051"), **_line("away", "PASS", "0.2"))) == "home"
    assert best(_q1(**_line("total", "B", "0.021"), **_line("away", "B", "0.03"))) == "away"
    assert best(_q1(**_line("away", "B", "0.03"), **_line("home", "B", "0.03"), **_line("total", "B", "0.03"))) == "total"
    assert best(_q1(**_line("total", "B", None, ev="0.09"), **_line("home", "B", "0.021"))) == "home"  # An older method.
    assert best(_q1(**_line("total", "PASS", None, side=""))) is None and best(_q1()) is None


def test_the_q1_note_says_what_is_open():
    note = lambda **values: today_rows.q1_rows([_q1(**values)])[0]["Note"]  # noqa: E731
    assert note(**_line("total", "B", "0.03")) == ""
    assert note(flag_status="partial", **_line("total", "PASS", "0.03")) == "Flags not confirmed"
    assert note(uncertain_players="X Y", **_line("total", "B", "0.03", tier_reason="Robust EV")) == "Uncertain: X Y"
    assert note(uncertain_players="X Y", **_line("total", "B", "0.03", tier_reason="depends on X Y")) == "Depends on X Y"
    stale = today_rows.q1_rows([_q1(signal_status=STALE, **_line("total", "PASS", None, side=""))])[0]
    assert (stale["Note"], stale["Pick"], stale["Grade"]) == ("Stale data", "", "PASS (not priced)")


def test_the_q1_points_are_those_behind_the_price():
    points = today_rows.q1_points
    assert points(_q1()) == ("28.0", "27.0")
    assert points(_q1(offsets_home=None, offsets_away=None, priced_variant=None)) == ("28.4", "27.2")
    assert points(_q1(priced_variant="b0")) == ("28.4", "27.2")
    assert points(_q1(priced_variant="ridge", challenger_home="29.0", challenger_away="26.0")) == ("29.0", "26.0")


def test_a_line_of_the_older_method_shows_its_plain_ev_marked():
    assert today_rows.cautious_ev("0.0312", "0.06") == "+0.031"
    assert today_rows.cautious_ev(None, "-0.0312") == "\u22120.031 (EV, older method)"
    assert today_rows.cautious_ev("", "") == ""


def test_a_line_priced_on_an_earlier_forecast_says_so(demo):
    """The price stays as it was stored, while the points shown are the newest forecast."""
    note = lambda **values: today_rows.q1_rows([_q1(**values)])[0]["Note"]  # noqa: E731
    assert note(**_line("home", "B", "0.03", edge="0.5")) == ""  # 27.5 + 0.5 is the 28.0 shown.
    assert note(**_line("home", "B", "0.03", edge="1.3")) == "Priced on an earlier forecast (28.8)"
    assert note(**_line("total", "B", "0.03", edge="27.5")) == ""
    game = {"matchup": "A @ B", "ensemble_home": "110.0", "ensemble_away": "111.0", "market_line": "216.5"}
    assert today_rows.earlier_priced([{**game, "market_edge": "4.5"}, {**game, "market_edge": None},
                                      {**game, "market_line": None}]) == []
    assert today_rows.earlier_priced([{**game, "market_edge": "3.1"}]) == ["A @ B (219.6)"]
    _rewrite(demo, "daily_ensemble", lambda rows: [{**row, "market_edge": 1.0 if row.get("fixture_id") == "SYNTH-04"
                                                    else row.get("market_edge")} for row in rows])
    assert "Priced on an earlier forecast, with this total: MIA @ CHI (217.5)." in _texts(_open())


def test_a_player_who_left_the_list_without_a_known_date_is_only_back(demo):
    row = {"player_group": "long_absence", "athlete_name": "X", "missed_games": "24", "returned_on": "unknown"}
    assert player_rows.detail(row) == "back, 24 games missed before"
    assert player_rows.detail({**row, "returned_on": "2026-01-10"}) == "first game back 2026-01-10, 24 games missed before"
