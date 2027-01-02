"""The pages of v5.8.0 on the Demo: Season in View, why and what if, the week, players apart, and team trends."""

from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from nba_win_estimator import bets_store, season_store, team_trends  # noqa: E402
from nba_win_estimator.app import (  # noqa: E402
    coupons,
    data,
    player_summary,
    season_rows,
    trend_rows,
    week,
    why,
)
from nba_win_estimator.app.demo import write_demo  # noqa: E402
from nba_win_estimator.app.paths import DATA_DIR_ENV, DEMO_ENV, AppPaths  # noqa: E402

MAIN = Path(__file__).resolve().parents[1] / "src" / "nba_win_estimator" / "app" / "main.py"


@pytest.fixture(scope="module")
def written(tmp_path_factory):
    folder = tmp_path_factory.mktemp("demo")
    write_demo(folder)
    return folder


@pytest.fixture
def demo(written, monkeypatch):
    """The Demo of the whole file: no page here may change it."""
    monkeypatch.setenv(DATA_DIR_ENV, str(written))
    monkeypatch.setenv(DEMO_ENV, "1")
    before = {path: path.read_bytes() for path in written.rglob("*") if path.is_file()}
    yield written
    assert {path: path.read_bytes() for path in written.rglob("*") if path.is_file()} == before


def _fine(app: AppTest) -> AppTest:
    assert not app.exception, [error.value for error in app.exception]
    return app


def _open(page: str, **state) -> AppTest:
    app = AppTest.from_file(str(MAIN), default_timeout=60).run()
    for key, value in state.items():
        app.session_state[key] = value
    app.switch_page(f"app_pages/{page}.py")
    return _fine(app.run())


def _texts(app: AppTest) -> str:
    return "\n".join(str(element.value) for element in (*app.markdown, *app.caption, *app.info, *app.warning, *app.subheader, *app.error))


def _table(app: AppTest, column: str):
    return next(item.value for item in app.table if column in item.value.columns)


# --- Season in View ------------------------------------------------------------------------------------------------


def test_the_season_page_names_what_is_not_in_it_and_never_shows_zero(demo):
    app = _open("season")
    texts = _texts(app)
    assert "Nobody checks who is injured" in texts and "in 2025-26 only 78%" in texts and season_rows.STARS in texts
    assert season_rows.WHY_MARKET.strip() in texts and "Simplified" in texts and "from the method" in texts
    cells = [str(cell) for item in app.table for row in item.value.to_dict("records") for cell in row.values()]
    assert "below 1%" in cells and not {"0%", "100%"} & set(cells)


def test_a_day_without_handicaps_says_which_strength_it_used(demo):
    app = _open("season")
    chosen = app.selectbox(key="season_day")
    texts = _texts(_fine(chosen.set_value(chosen.options[-1] if chosen.options[-1] in chosen.options else None).run()))
    assert "share of games won alone" in texts and "at least 5 handicaps" in texts
    assert "Injuries are not in it" in texts and "too narrow" in texts and season_rows.WHY_SIMPLE.strip() in texts


def test_the_season_page_without_a_file_says_when_it_starts(tmp_path, monkeypatch):
    monkeypatch.setenv(DATA_DIR_ENV, str(tmp_path))
    monkeypatch.setenv(DEMO_ENV, "0")
    assert "Nothing is saved yet" in _texts(_open("season"))
    assert not season_store.store_path(tmp_path).exists()


# --- Game detail ---------------------------------------------------------------------------------------------------


def test_the_parts_stand_in_game_detail_for_both_models(demo):
    app = _open("today")
    parts = _table(app, "Part")
    assert parts["Part"].iloc[0] == "Average game" and parts["Part"].iloc[-1] == "**Forecast**"

    def number(text: str) -> float:
        return float(text.strip("*").replace("\u2212", "-")) if text[-1].isdigit() or text.endswith("*") else 0.0

    for column in ("Home margin", "Total"):
        *rows, last = map(number, parts[column])
        assert sum(rows) == pytest.approx(last, abs=0.01)
    assert "In the model, " in _texts(app) and why.PARTS_TEXT in _texts(app)
    app.segmented_control(key="why_model").set_value("Champion").run()
    assert not _table(_fine(app), "Part").equals(parts)


def test_a_trial_stands_beside_the_stored_price_and_changes_nothing(demo):
    app = _open("today")
    assert why.TRIAL_TEXT in _texts(app)
    stored, trial = _table(app, "Chance in the model").to_dict("records")
    assert {name: value for name, value in stored.items() if name} == {name: value for name, value in trial.items() if name}
    line = next(item for item in app.number_input if item.label == "Line to try")
    line.set_value(line.value + 8).run()
    again, moved = _table(_fine(app), "Chance in the model").to_dict("records")
    assert again == stored and moved["Line"] != stored["Line"] and moved["Chance in the model"] != stored["Chance in the model"]


# --- The week ------------------------------------------------------------------------------------------------------


def test_the_week_says_what_it_cannot_show_and_saves_nothing_on_the_demo(demo):
    app = _open("summary", summary_tab="Week in review")
    texts = _texts(app)
    assert week.WARNING in texts and "12\u00a0Jan" in texts.replace(" Jan", "\u00a0Jan")
    assert len(_table(app, "Stored facts")) == 5
    save = next(button for button in app.button if button.label == "Save as a file")
    assert save.disabled
    app.date_input(key="summary_week").set_value("2025-08-05").run()
    assert "Nothing is stored for this week." in _texts(_fine(app))


# --- Players apart -------------------------------------------------------------------------------------------------


def test_player_bets_and_lines_have_their_own_part_without_a_grade(demo):
    app = _open("summary", summary_area="Players")
    texts = _texts(app)
    assert "2 coupons" in texts and "no grade and no strategy" in texts
    assert not app.tabs and not app.metric
    assert list(_table(app, "Coupon")["Result"]) == [coupons.REFUNDED, coupons.WON]
    heads = {name for item in (*app.table, *app.dataframe) for name in item.value.columns}
    assert not {"Grade", "EV", "Strategy"} & heads


def test_player_bets_and_pairs_enter_no_count_of_the_game_lines(demo):
    """The season's picks come from the stored lines; the coupons stand in another file."""
    first = _open("summary", summary_tab="Strategies").table[0].value
    entries = bets_store.read(bets_store.bets_path(demo), read_only=True)
    kinds = {coupon.kind for coupon in coupons.read_coupons(entries)}
    assert {coupons.PLAYERS, coupons.PAIR, coupons.LINES, coupons.TEST, coupons.PROMO} == kinds
    assert _open("summary", summary_tab="Strategies").table[0].value.equals(first)


def test_the_errors_by_statistic_are_over_the_same_lines():
    rows = [{"statistic": "PTS", "real": 20.0, "forecast": 18.0, "line": 21.5, "closing": None},
            {"statistic": "PTS", "real": 10.0, "forecast": 14.0, "line": 11.5, "closing": 12.0},
            {"statistic": "PTS", "real": "Waiting", "forecast": 14.0, "line": 11.5, "closing": 12.0},
            {"statistic": "REB", "real": 5.0, "forecast": None, "line": 4.5, "closing": None}]
    one, = player_summary.by_statistic(rows)
    assert (one.lines, one.forecast, one.line, one.closing, one.closed) == (2, 3.0, 1.5, 2.0, 1)
    assert player_summary.all_forecasts(None) == []


# --- Team trends ---------------------------------------------------------------------------------------------------


def test_team_trends_are_information_and_open_for_one_team(demo):
    app = _open("teams")
    texts = _texts(app)
    assert "Information, not a tip" in texts and trend_rows.LUCK in texts and "not known" in texts
    app.segmented_control(key="trends_show").set_value("One team").run()
    app.selectbox(key="trends_team").select("DEN").run()
    lines = _table(_fine(app), "Over share")
    assert len(lines) == 6 and lines["This or more by luck"].iloc[1].endswith("of teams")


def test_the_demo_knows_no_real_game_or_team_result(demo):
    current = AppPaths(demo, True)
    assert data.read_table(current, "market_journal").rows
    assert set(team_trends.TEAMS) >= {row["home_team_id"] for row in data.read_table(current, "market_journal").rows}
