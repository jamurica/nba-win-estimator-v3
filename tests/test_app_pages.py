"""Every app page renders on the Demo data and on an empty data directory, without writing anything."""

import hashlib
import json
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from nba_win_estimator.app import notes  # noqa: E402
from nba_win_estimator.app.demo import write_demo  # noqa: E402
from nba_win_estimator.app.paths import DATA_DIR_ENV, DEMO_ENV  # noqa: E402

MAIN = Path(__file__).resolve().parents[1] / "src" / "nba_win_estimator" / "app" / "main.py"
PAGES = ("today", "journal", "evaluation", "models", "teams", "status", "inputs", "results", "settings",
         "operations")


def _tree(root: Path) -> dict:
    return {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob("*")) if path.is_file()}


def _texts(app: AppTest) -> str:
    elements = [*app.markdown, *app.caption, *app.info, *app.warning, *app.error, *app.success]
    return "\n".join(str(element.value) for element in elements)


def _render(page: str) -> AppTest:
    app = AppTest.from_file(str(MAIN), default_timeout=60)
    app.run()
    if page != "today":
        app.switch_page(f"app_pages/{page}.py").run()
    assert not app.exception, [error.value for error in app.exception]
    return app


@pytest.fixture
def demo(tmp_path, monkeypatch):
    folder = tmp_path / "demo"
    write_demo(folder)
    monkeypatch.setenv(DATA_DIR_ENV, str(folder))
    monkeypatch.setenv(DEMO_ENV, "1")
    return folder


@pytest.mark.parametrize("page", PAGES)
def test_every_page_renders_on_demo_data_and_writes_nothing(demo, page):
    before = _tree(demo)
    app = _render(page)
    assert notes.DEMO_TEXT in _texts(app)
    assert _tree(demo) == before


def test_today_shows_the_honesty_notes_tier_label_and_stale_flag(demo):
    app = _render("today")
    texts = _texts(app)
    assert notes.TIER_NOTE in texts and notes.FAIR_ODDS_TEXT in texts
    # The slate is fresh; the stale saved forecast is on an earlier date.
    assert notes.STALE_TEXT not in texts
    lines = next(frame.value for frame in app.dataframe if notes.TIER_LABEL in frame.value.columns)
    assert set(lines[notes.TIER_LABEL].dropna()) <= {"A", "B", "PASS"}
    app.selectbox[0].select("2026-01-15").run()
    assert notes.STALE_TEXT in _texts(app)


def test_today_q1_tab_shows_the_exported_ev_and_robust_ev_of_every_q1_line(demo):
    from nba_win_estimator.app import data
    from nba_win_estimator.app.paths import AppPaths

    app = _render("today")
    shown = next(frame.value for frame in app.dataframe if "Total EV robust" in frame.value.columns)
    day = app.selectbox[0].value
    exported = {row["matchup"]: row for row in data.read_table(AppPaths(demo, True), "q1_forecasts").rows
                if row.get("row_type") == "game" and row.get("game_date") == day}
    assert sorted(shown["Game"]) == sorted(exported)
    for market in ("total", "home", "away"):
        for column, label in ((f"{market}_ev", f"{market.capitalize()} EV"),
                              (f"{market}_ev_robust", f"{market.capitalize()} EV robust"),
                              (f"{market}_p_over", f"{market.capitalize()} P(over)")):
            for _, row in shown.iterrows():
                assert row[label] == pytest.approx(float(exported[row["Game"]][column]))
        # The side the EV and tier refer to, as exported, beside them.
        labels = list(shown.columns)
        side = f"{market.capitalize()} side"
        assert labels.index(f"{market.capitalize()} line") < labels.index(side) < labels.index(
            f"{market.capitalize()} EV")
        for _, row in shown.iterrows():
            assert row[side] == exported[row["Game"]][f"{market}_side"] and row[side] in ("OVER", "UNDER")
    # Game stays visible while the wide table scrolls.
    table = next(frame for frame in app.dataframe if "Total EV robust" in frame.value.columns)
    assert json.loads(table.proto.columns)["Game"]["pinned"] is True


def test_historical_replay_labels_actual_scores_apart_from_forecasts(demo):
    app = _render("evaluation")
    replay = next(frame.value for frame in app.dataframe if "Total (forecast)" in frame.value.columns)
    assert {"Home (actual)", "Away (actual)", "Margin (forecast)", "Home win (forecast)"} <= set(replay.columns)
    assert "Home" not in replay.columns and "Total" not in replay.columns
    assert list(replay["Date"]) == sorted(replay["Date"], reverse=True)
    # The first game of the season has no scoring history: its forecast total comes from the imputed input.
    imputed = replay.loc[replay["Total input"] == "Imputed (no scoring history yet)", "Game"]
    assert list(imputed) == ["NYK @ BOS"]
    assert notes.REPLAY_TEXT in _texts(app)


def test_closing_line_value_reads_only_the_pre_registered_row(demo):
    from nba_win_estimator.app import data
    from nba_win_estimator.app.paths import AppPaths

    app = _render("evaluation")
    exported = data.read_table(AppPaths(demo, True), "clv_evaluation").rows
    primary, = [row for row in exported if row["primary"] == "Yes"]
    assert (primary["market"], primary["method"], primary["data_status"], primary["segment"]) == (
        "Total", "As recorded", "Fresh", "A+B")
    assert primary["reading"] == "Too early"  # Fewer than 100 lines with a closing line.
    info = "\n".join(str(element.value) for element in app.info)
    assert "**Too early**" in info and "pre-registered" in info and "NBA dates" in info
    shown = next(frame.value for frame in app.dataframe if "Mean CLV (points)" in frame.value.columns)
    assert list(shown["Segment"]) == ["A", "B", "A+B", "PASS"]
    assert set(shown.loc[shown["Segment"] != "A+B", "Reading"].fillna("")) == {""}
    assert shown["Resampled by"].iloc[2] == "NBA dates"
    lines = next(frame.value for frame in app.dataframe if "CLV, robust bias" in frame.value.columns)
    assert (lines["Game"] == "GSW @ LAL").any()


@pytest.mark.parametrize("page", PAGES)
def test_every_page_renders_without_exports(tmp_path, monkeypatch, page):
    (tmp_path / "exports" / "current").mkdir(parents=True)
    monkeypatch.setenv(DATA_DIR_ENV, str(tmp_path))
    monkeypatch.setenv(DEMO_ENV, "0")
    _render(page)


def test_start_command_listens_locally_without_telemetry(tmp_path):
    from nba_win_estimator.app.__main__ import main, server_arguments

    arguments = server_arguments(8501)
    assert arguments[arguments.index("--server.address") + 1] == "127.0.0.1"
    assert arguments[arguments.index("--browser.gatherUsageStats") + 1] == "false"
    # Without exports the command stops before starting a server.
    assert main(["--data-dir", str(tmp_path)]) == 2