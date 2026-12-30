"""The short tables of the Today page, their switch, the possible lineups and a first game back."""

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from nba_win_estimator import market_store, market_values  # noqa: E402
from nba_win_estimator.app import data, market_rows, notes, player_rows, today_rows  # noqa: E402
from nba_win_estimator.app.demo import write_demo  # noqa: E402
from nba_win_estimator.app.paths import DATA_DIR_ENV, DEMO_ENV, AppPaths  # noqa: E402
from nba_win_estimator.forecast_ledger import write_csv  # noqa: E402
from nba_win_estimator.freshness import STALE  # noqa: E402

MAIN = Path(__file__).resolve().parents[1] / "src" / "nba_win_estimator" / "app" / "main.py"
MINE = ["Your odds", "EV at your odds", "Wins needed"]
TOTAL_COLUMNS = ["Game", "Home pts", "Away pts", "Line", "Pick", "Grade", "Cautious EV"]
Q1_COLUMNS = ["Game", "Home Q1", "Away Q1", "Pick", "Grade", "Cautious EV", "Note"]
WINNER_COLUMNS = ["Game", "Team", "Our chance", "Our fair odds", "Your odds", "Bookmaker's chance", "Difference", "EV", "Our error?", "Why"]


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
    """The rows of a short table without the cells for my own odds and without the grey of a PASS row."""
    found, = (item.value for item in app.table if [name for name in item.value.columns if name not in MINE or name in columns] == columns)
    return [{name: re.sub(r"^:gray\[(.*)\]$", r"\1", text) for name, text in row.items() if name in columns}
            for row in found.to_dict("records")]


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
        "PASS (away Over 26.5)", "PASS", "Demo player DAL-9 returns after 24 missed games")
    assert (second["Pick"], second["Cautious EV"], second["Grade"], second["Note"]) == (
        "Total Over 54.5", "+0.024", "B", "Depends on Demo player MIA-2")


def test_the_switch_shows_the_full_tables_in_both_tabs_and_is_remembered(demo):
    app = _open()
    assert not app.toggle(key="today_advanced_lines").value and not app.toggle(key="today_advanced_q1").value
    app.toggle(key="today_advanced_q1").set_value(True).run()
    assert app.toggle(key="today_advanced_lines").value  # One choice for both tabs.
    short = [item.value for item in app.table if "Chance in the model" not in item.value.columns]  # Without What if.
    assert all("Cautious EV" not in table.columns for table in short)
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


# --- My odds, the winner, the radar and the reasons -------------------------------------------------------------


def test_my_odds_stand_beside_the_stored_signal_and_change_no_grade(demo):
    app = _open()
    first, second = _table(app, [*TOTAL_COLUMNS, *MINE])
    # The odds of the first game were typed for 225.5, but the journal prices 224.5: they are named and not used.
    assert (first["Your odds"], first["EV at your odds"], first["Wins needed"]) == ("1.85 (typed for 225.5)", "+0.090", "54.1%")
    assert first["Cautious EV"] == "+0.090" and first["Grade"] == "A"
    stored = 0.1821  # The exported cautious EV at 1.85; the same chance at 1.90.
    assert second["Your odds"] == "1.90" and second["Wins needed"] == "52.6%"
    assert float(second["EV at your odds"]) == pytest.approx((1 + stored) / 1.85 * 1.9 - 1, abs=0.001)
    assert list(app.table[0].value.columns).index("Grade") == list(app.table[0].value.columns).index("Pick") + 1


def test_without_typed_odds_the_short_tables_have_no_extra_columns(demo):
    (demo / "market" / "market.sqlite3").unlink()
    app = _open()
    assert list(app.table[0].value.columns) == TOTAL_COLUMNS and "Line radar" not in [item.proto.title for item in app.info]


def test_a_pass_row_is_grey_and_its_pick_is_only_a_lean(demo):
    row = next(item.value for item in _open().table if "Home Q1" in item.value.columns).to_dict("records")[0]
    assert all(text.startswith(":gray[") for text in row.values() if text)
    assert row["Pick"] == ":gray[PASS (away Over 26.5)]"
    assert today_rows.lean("Over", "PASS") == "PASS (over)" and today_rows.lean("Over", "A") == "Over"


@pytest.mark.parametrize(("line", "side", "p_over", "push"), [(220.0, "OVER", 0.48, 0.03), (220.0, "UNDER", 0.48, 0.03), (220.5, "OVER", 0.5, 0.0)])
def test_the_ev_at_my_odds_uses_the_stored_chance_also_for_a_whole_line(line, side, p_over, push):
    chance = p_over if side == "OVER" else 1 - p_over - push
    ev = chance * 1.85 - (1 - push)
    own = market_values.Own("full", line, 1.95, 1.95, None, 1)
    price = market_rows.my_price(own, line, side, default=1.85, stored_odds=1.85, p_over=p_over, ev=ev, robust=ev - 0.02)
    assert price.typed and price.ev == pytest.approx((ev - 0.02 + 1 - push) / 1.85 * 1.95 - (1 - push))
    default = market_rows.my_price(None, line, side, default=1.85, stored_odds=1.85, p_over=p_over, ev=ev, robust=ev - 0.02)
    assert not default.typed and default.ev == pytest.approx(ev - 0.02) and default.needed == pytest.approx(1 / 1.85)


def test_odds_for_one_side_only_count_for_that_side():
    own = market_values.Own("full", 220.5, 1.95, None, None, 1)
    price = lambda side: market_rows.my_price(own, 220.5, side, default=1.85, stored_odds=1.85, p_over=0.5, ev=-0.075, robust=-0.1)  # noqa: E731
    assert price("OVER").odds == 1.95 and price("UNDER").odds == 1.85 and not price("UNDER").typed


def test_the_winner_tab_is_a_test_with_the_fixed_text_and_the_reasons(demo):
    app = _open()
    assert "Winner (Test)" in [tab.label for tab in app.tabs]
    texts = _texts(app)
    for part in ("16,082 games", "0.07", "3,679 games", "−0.01 (−0.20 to 0.20)", "almost always our error"):
        assert part in texts
    rows = _table(app, WINNER_COLUMNS)
    home, away = rows[0], rows[1]
    exported = next(row for row in data.read_table(AppPaths(demo, True), "daily_ensemble").rows if row.get("fixture_id") == "SYNTH-03")
    chance, sums = float(exported["ensemble_home_win"]), 1 / 1.52 + 1 / 2.55
    assert home["Team"] == "DEN" and home["Our chance"] == f"{chance:.1%}" and home["Our fair odds"] == f"{1 / chance:.2f}"
    assert home["Bookmaker's chance"] == f"{1 / 1.52 / sums:.1%}" and away["Bookmaker's chance"] == f"{1 / 2.55 / sums:.1%}"
    assert float(away["EV"].replace("−", "-")) == pytest.approx((1 - chance) * 2.55 - 1, abs=0.001)
    assert home["Our error?"] == away["Our error?"] == "Check"
    assert "Demo player DEN-1" in home["Why"] and "our full-game forecast does not contain" in home["Why"]
    assert not {"Grade", "Stake"} & set(rows[0])
    assert "Check: what our forecast may not know" in [item.proto.title for item in app.info]  # Game detail says the same.


def test_the_radar_names_the_side_both_lines_and_the_size(demo):
    box = next(item for item in _open().info if item.proto.title == "Line radar")
    assert "yours 225.5, market line 227.5 (9 bookmakers). **2.0 points** in favour of **the over 225.5**" in box.value
    assert "CHI yours +1.5, market line −0.5 (11 bookmakers). **2.0 points** in favour of **CHI +1.5**" in box.value


def test_the_radar_reads_the_handicap_for_the_away_team_and_leaves_games_that_started():
    now = datetime(2026, 1, 17, 18, 0, tzinfo=UTC)
    game = {"fixture_id": "G", "game_date": "2026-01-17", "away_team_id": "MIA", "home_team_id": "CHI", "matchup": "MIA @ CHI",
            "tipoff_pl": "2026-01-18T01:30:00"}
    own = market_values.own_change((), game, "handicap", -6.5, None, None)
    entries = [market_store.Entry(1, own.kind, own.key, 1, now, own.body)]
    other = market_values.other_change(entries, game, "handicap", -3.0, 7, -6.5, now)
    entries.append(market_store.Entry(2, other.kind, other.key, 1, now + timedelta(minutes=9), other.body))
    (found,), apart = market_rows.radar([game], entries, now)
    assert found.text.startswith("Check both lines first.") and "in favour of **MIA +6.5**" in found.text and not apart
    assert market_rows.radar([game], entries, now + timedelta(hours=8)) == ([], [])
    entries[1] = market_store.Entry(2, other.kind, other.key, 1, now + timedelta(minutes=11), other.body)
    assert market_rows.radar([game], entries, now) == ([], ["MIA @ CHI handicap"])
