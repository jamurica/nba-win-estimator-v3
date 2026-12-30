"""Every app page renders on the Demo data and on an empty data directory, without writing anything."""

import csv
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
PAGES = ("today", "summary", "journal", "evaluation", "models", "teams", "status", "inputs", "results", "settings",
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


def _full_today() -> AppTest:
    """The Today page with the switch to its full tables on."""
    app = _render("today")
    app.toggle(key="today_advanced_lines").set_value(True).run()
    assert not app.exception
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
    app = _full_today()
    texts = _texts(app)
    assert notes.TIER_NOTE in texts and notes.FAIR_ODDS_TEXT in texts
    # The slate is fresh; the stale saved forecast is on an earlier date.
    assert notes.STALE_TEXT not in texts
    lines = next(frame.value for frame in app.dataframe if notes.TIER_LABEL in frame.value.columns)
    assert set(lines[notes.TIER_LABEL].dropna()) <= {"A", "B", "PASS"}
    app.radio(key="today_date").set_value("Archive").run()
    assert app.selectbox(key="today_archive_date").value == "2026-01-15"
    assert notes.STALE_TEXT in _texts(app)


def test_today_separates_the_t2_price_from_the_unproven_model_signal(demo):
    from nba_win_estimator.app import data
    from nba_win_estimator.app.paths import AppPaths
    from nba_win_estimator.total_shrink import setting

    app = _full_today()
    headers = [element.value for element in app.subheader]
    assert "Price (T2 shrink to line)" in headers and "Model signal (unproven, tracked for CLV)" in headers
    texts = _texts(app)
    assert notes.T2_NOTE.format(w=setting().w) in texts and notes.Q1_NO_T2_NOTE in texts
    price = next(frame.value for frame in app.dataframe if "Fair odds over" in frame.value.columns)
    assert not {"Side", "EV", notes.TIER_LABEL, "Result"} & set(price.columns) and "Outcome" in price.columns
    signal = next(frame.value for frame in app.dataframe if notes.TIER_LABEL in frame.value.columns)
    assert {"Side", "EV robust", "Result"} <= set(signal.columns)
    exported = {row["fixture_id"]: row for row in data.read_table(AppPaths(demo, True), "market_t2").rows}
    assert sorted(price["P(over)"].round(6)) == sorted(round(float(exported[key]["p_over"]), 6)
                                                       for key in ("SYNTH-03", "SYNTH-04"))
    assert all(0.4 < value < 0.6 for value in price["P(over)"])


def test_game_detail_shows_the_t2_ladder_and_the_lineup_note(demo):
    app = _render("today")
    app.selectbox(key="today_game").select("DAL @ DEN").run()
    texts = _texts(app)
    assert notes.LADDER_T2_TEXT in texts
    assert notes.LINEUP_NOTE.format(side="the home team") in texts
    app.selectbox(key="today_game").select("MIA @ CHI").run()
    assert "Lineup note" not in _texts(app)


def test_lineup_side_needs_two_or_more_on_one_side_and_none_on_the_other():
    assert notes.lineup_side({"home_missing": "2+", "away_missing": "0"}) == "the home team"
    assert notes.lineup_side({"home_missing": "0", "away_missing": "2+"}) == "the away team"
    for home, away in (("2+", "1"), ("2+", "2+"), ("1", "0"), ("0", "0"), (None, "2+")):
        assert notes.lineup_side({"home_missing": home, "away_missing": away}) == ""
    assert notes.lineup_side(None) == ""


def test_models_shows_drift_warnings_and_evaluation_compares_t2(demo):
    models = _render("models")
    assert "Drift warnings" in [element.value for element in models.subheader]
    assert notes.DRIFT_TEXT in _texts(models)
    assert "Ensemble gate" in [element.value for element in models.subheader]
    assert notes.ENSEMBLE_GATE_TEXT in _texts(models)
    tiles = {metric.label: metric.value for metric in models.metric}
    assert tiles["Common games"] == "118 / 300" and tiles["NBA dates"] == "17 / 20"
    assert (tiles["State"], tiles["Verdict"]) == ("Counting", "Too early")
    assert "demo-ensemble-v5" in _texts(models)
    evaluation = _render("evaluation")
    table = next(frame.value for frame in evaluation.dataframe if "Log loss, T2" in frame.value.columns)
    assert {"Log loss, stored price", "Log loss, 0.5", "Brier, T2"} <= set(table.columns)
    assert "Pricing method" in [box.label for box in evaluation.selectbox]
    method = evaluation.selectbox(key="q1m_method")
    assert set(method.options) == {"As recorded", "Robust bias v1", "Calibration median", "Robust bias v1 with player cases"}
    players = next(frame.value for frame in evaluation.dataframe if "Marked before tipoff" in frame.value.columns)
    assert players["Player games"].tolist() == [24, 17, 5] and players["Share played"].isna().all()
    assert "No conclusion below 50 players (23 so far)" in players["Note"].tolist()


def test_today_q1_tab_shows_the_exported_ev_and_robust_ev_of_every_q1_line(demo):
    from nba_win_estimator.app import data
    from nba_win_estimator.app.paths import AppPaths

    app = _full_today()
    shown = next(frame.value for frame in app.dataframe if "Total EV robust" in frame.value.columns)
    day = app.radio(key="today_date").value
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
    assert f"**Too early**: {primary['with_close']} of 100 lines" in info and "pre-registered" in info and "99% interval" in info
    assert "at your default odds of 1.85 a bet on a total pays from a mean CLV of about +1.8 points" in info
    shown = next(frame.value for frame in app.dataframe if "Mean CLV (points)" in frame.value.columns)
    assert list(shown["Segment"]) == ["A", "B", "A+B", "PASS"]
    assert set(shown.loc[shown["Segment"] != "A+B", "Reading"].fillna("")) == {""}
    assert shown["Resampled by"].iloc[2] == "NBA dates"
    lines = next(frame.value for frame in app.dataframe if "CLV, robust bias" in frame.value.columns)
    assert (lines["Game"] == "GSW @ LAL").any()


def _primary_row(monkeypatch, change):
    """The Evaluation page with other values in the primary row of the closing line export."""
    from nba_win_estimator.app import data

    real = data.read_csv

    def changed(path, *args, **kwargs):
        table = real(path, *args, **kwargs)
        for row in table.rows:
            if row.get("primary") == "Yes":
                change(row)
        return table

    monkeypatch.setattr(data, "read_csv", changed)
    return "\n".join(str(element.value) for element in _render("evaluation").info)


def test_the_evaluation_page_shows_the_last_reading_and_when_the_next_one_is_due(demo, monkeypatch):
    read = {"reading": "Edge indicated", "with_close": "131", "reading_lines": "100", "next_reading_lines": "200",
            "reading_at_utc": "2027-03-04T01:30:00+00:00", "reading_mean_clv": "0.52", "reading_low99": "0.1",
            "reading_high99": "0.94"}
    info = _primary_row(monkeypatch, lambda row: row.update(read))
    assert ("**Edge indicated**, read at 100 lines on 2027-03-04: mean CLV +0.52 points, 99% +0.10 to +0.94. The next reading "
            "is at 200 lines, there are 131 now.") in info


def test_the_evaluation_page_says_when_a_reading_had_too_few_dates(demo, monkeypatch):
    few = {"reading": "Too few dates", "with_close": "104", "reading_lines": "100", "next_reading_lines": "200",
           "reading_at_utc": "2026-11-12T01:30:00+00:00", "reading_mean_clv": "0.52", "reading_low99": "", "reading_high99": ""}
    info = _primary_row(monkeypatch, lambda row: row.update(few))
    assert "**Too few dates**, read at 100 lines on 2026-11-12: mean CLV +0.52 points, no interval yet." in info
    assert "needs at least 20 dates and 3 blocks" in info


def test_the_evaluation_page_sets_the_promise_beside_the_result(demo):
    app = _render("evaluation")
    shown = next(frame.value for frame in app.dataframe if "Promised win rate" in frame.value.columns)
    assert list(shown["Market"]) == ["Total", "Q1 total", "Q1 home", "Q1 away"]
    assert all(note.startswith("No conclusion: ") for note in shown["Note"])
    assert "no price or grade follows from it" in _texts(app)


def test_the_models_page_shows_the_note_of_the_log_loss_row(demo, monkeypatch):
    from nba_win_estimator.app import data

    real = data.read_csv

    def changed(path, *args, **kwargs):
        table = real(path, *args, **kwargs)
        for row in table.rows:
            if row.get("check") == "Log loss (last 100 games)":
                row.update(state="Within limits", note="Worse than a coin flip.")
        return table

    monkeypatch.setattr(data, "read_csv", changed)
    app = _render("models")
    assert "**Log loss (last 100 games): note.** Worse than a coin flip." in [str(element.value) for element in app.info]
    assert not any("log loss" in str(element.value).lower() for element in app.warning)


def test_an_export_of_an_earlier_version_shows_no_reading(demo, monkeypatch):
    def older(row):
        row.update(reading="Edge indicated", with_close="131")
        for name in [name for name in row if name.startswith(("reading_", "next_reading"))]:
            del row[name]

    info = _primary_row(monkeypatch, older)
    assert "**Edge indicated**" not in info and "It appears here after the next run." in info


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
    assert list(tmp_path.iterdir()) == []


def test_the_app_starts_on_copied_backups_so_that_the_source_can_be_chosen(tmp_path, monkeypatch):
    from streamlit.web import cli

    from nba_win_estimator.app.__main__ import main

    monkeypatch.setattr(cli, "main", lambda: 0)
    monkeypatch.setattr("sys.argv", ["app"])
    monkeypatch.setenv(DATA_DIR_ENV, "")
    monkeypatch.setenv(DEMO_ENV, "")
    (tmp_path / "backups").mkdir()
    assert main(["--data-dir", str(tmp_path)]) == 0
    assert (tmp_path / "exports" / "current").is_dir()


def test_training_backtest_rows_are_labelled_apart_from_live_forecasts(demo):
    assert notes.source_label("retrospective_2025_26") == notes.TRAINING_BACKTEST
    assert notes.source_label("Prospective common games") == "Live forecasts"
    app = _render("evaluation")
    box = next(box for box in app.selectbox if box.key == "comparison_cohort")
    box.select("retrospective_2025_26").run()
    table = next(frame.value for frame in app.dataframe if "Source" in frame.value.columns
                 and "Total MAE" in frame.value.columns)
    assert set(table["Source"]) == {notes.TRAINING_BACKTEST}
    assert notes.TRAINING_BACKTEST_TEXT in _texts(app)


def test_today_opens_on_the_default_date_and_keeps_older_dates_in_the_archive(demo, monkeypatch):
    from datetime import datetime

    from nba_win_estimator.app import ui

    app = _render("today")
    choice = app.radio(key="today_date")
    assert choice.options == ["2026-01-17 (today)", "Archive"] and choice.value == "2026-01-17"
    assert "today_archive_date" not in [box.key for box in app.selectbox]  # The date box is in Archive only.
    assert list(app.dataframe[0].value["Game"]) == ["DAL @ DEN", "MIA @ CHI"]
    choice.set_value("Archive").run()
    assert app.selectbox(key="today_archive_date").value == "2026-01-15"
    assert list(app.dataframe[0].value["Game"]) == ["NYK @ BOS", "GSW @ LAL"]

    # Only past dates: the newest one is shown, without a choice of current dates.
    monkeypatch.setattr(ui, "now", lambda: datetime.fromisoformat("2026-01-20T18:00:00+00:00"))
    app = _render("today")
    assert "today_date" not in [radio.key for radio in app.radio]
    archive = app.selectbox(key="today_archive_date")
    assert archive.options == ["2026-01-17", "2026-01-15"] and archive.value == "2026-01-17"


def test_the_journal_lists_results_newest_first(demo):
    app = _render("journal")
    queue = next(frame.value for frame in app.dataframe if "Can report" in frame.value.columns)
    assert list(queue["Date"]) == ["2026-01-17", "2026-01-17", "2026-01-15", "2026-01-15"]


def test_the_recipe_of_every_ensemble_is_shown_and_a_missed_candidate_is_named(demo):
    from nba_win_estimator.ensemble_gate import GATE_COLUMNS, GATE_FILE
    from nba_win_estimator.forecast_ledger import write_csv

    app = _render("models")
    texts = _texts(app)
    assert "(4 members: M1–M4)" in texts and "(5 members: M1–M4 and M5b)" in texts
    assert "did not journal the Candidate" not in texts
    table = next(frame.value for frame in app.dataframe if "Ensemble recipe" in frame.value.columns)
    assert list(table["Ensemble recipe"].fillna("")) == ["", "", "4 members: M1–M4", "5 members: M1–M4 and M5b"]
    path = demo / "exports" / "current" / GATE_FILE
    with path.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    write_csv(path, GATE_COLUMNS, [{**rows[0], "reasons": "M5b could not be computed."}])
    assert "**The last update did not journal the Candidate.** M5b could not be computed." in _texts(_render("models"))


def test_today_shows_a_five_member_ensemble_without_a_fixed_number_of_members(demo):
    from nba_win_estimator.forecast_ledger import write_csv
    from nba_win_estimator.members import KNOWN_MEMBERS
    from nba_win_estimator.v40_daily_view import (
        DAILY_ENSEMBLE_COLUMNS,
        DAILY_ENSEMBLE_FILE,
        STRENGTH_COLUMNS,
        model_ranges,
    )

    def models():
        app = _render("today")
        return _texts(app), next(list(frame.value["Model"]) for frame in app.dataframe if "Model" in frame.value.columns)

    texts, listed = models()
    assert "Range of M1–M4 (Complete)" in texts and listed == ["Champion", "M1", "M2", "M3", "M4", "ensemble"]
    path = demo / "exports" / "current" / DAILY_ENSEMBLE_FILE
    with path.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    five = {"m5b_home": 131.0, "m5b_away": 101.0, "m5b_margin": 30.0, "m5b_total": 232.0, "m5b_home_win": 0.9,
            "m5b_version": "demo-ensemble-v5-m5b"}
    for row in rows[1:]:
        row.update(five)
        row.update(model_ranges(row, KNOWN_MEMBERS))
    write_csv(path, (*DAILY_ENSEMBLE_COLUMNS, *STRENGTH_COLUMNS), rows)
    texts, listed = models()
    assert "Range of M1–M4 and M5b (Complete)" in texts
    assert listed == ["Champion", "M1", "M2", "M3", "M4", "M5b", "ensemble"]
