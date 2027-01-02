"""The evening list: what it names, where each click goes, and when it is empty."""

import csv
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

st = pytest.importorskip("streamlit")
from test_app_input_pages import _button, _open, _texts, app_dir, started  # noqa: E402, F401

from nba_win_estimator import market_store, odds_step  # noqa: E402
from nba_win_estimator.app import evening, ui  # noqa: E402
from nba_win_estimator.app.demo import AS_OF, SLATE_DAY  # noqa: E402
from nba_win_estimator.app.evening import Known, missing  # noqa: E402

NOW = datetime(2026, 1, 17, 18, 0, tzinfo=UTC)
READY = Known(NOW, SLATE_DAY, ran=NOW - timedelta(hours=1),
              games=({"fixture_id": "G1", "name": "A @ B", "needs": [], "waiting": []},))


def _texts_of(known):
    return [item.text for item in missing(known)[0]]


def _with(**game):
    return replace(READY, games=({**READY.games[0], **game},))


def test_nothing_missing_is_an_empty_list():
    assert missing(READY) == ([], [])


def test_daily_update_is_named_without_forecasts_or_when_games_have_ended_since():
    item = missing(replace(READY, forecast=False))[0][0]
    assert item.go == evening.RUN and "has not run for 2026-01-17" in item.text
    ended = (NOW - timedelta(minutes=30), NOW - timedelta(hours=5), NOW + timedelta(hours=2))
    assert _texts_of(replace(READY, ended=ended)) == ["1 game has ended since the last Daily Update"]
    assert _texts_of(replace(READY, ran=None, ended=ended)) == ["2 games have ended since the last Daily Update"]


def test_a_game_is_named_with_what_it_needs_and_can_be_skipped_for_the_date():
    known = _with(needs=["no total line", "no Q1 lines"])
    items, left_out = missing(known)
    assert [(item.text, item.go, item.skip) for item in items] == [
        ("**A @ B**: no total line, no Q1 lines", evening.INPUTS, True)] and not left_out
    assert missing(replace(known, skipped=frozenset({"G1"}))) == ([], ["A @ B"])
    assert missing(replace(READY, skipped=frozenset({"G1"}))) == ([], [])  # Nothing is missing, so nothing was left out.


def test_saved_values_wait_for_the_import():
    assert _texts_of(_with(waiting=["line 220.5"])) == ["1 game is saved but not imported yet"]


def test_closing_lines_are_named_only_with_the_problem_the_games_and_the_days_left():
    closing = {"problem": "The monthly limit is reached.", "left": 3, "days_left": 2}
    assert _texts_of(replace(READY, closing=closing)) == [
        "The closing lines were not all fetched: The monthly limit is reached. 3 games are left, 2 days for the oldest"]


def test_coupons_results_and_failed_steps_lead_to_their_pages():
    items, _ = missing(replace(READY, coupons=2, reviews=1, failed=("The player model failed",)))
    assert [(item.text, item.go) for item in items] == [
        ("2 coupons need a result", evening.MY_BETS), ("1 result needs your review", evening.RESULTS),
        ("The player model failed", evening.STATUS)]


def test_a_date_that_is_not_listed_yet_is_offered_only_when_it_can_be_loaded():
    tomorrow = replace(READY, day=None, games=(), next_day="2026-01-18", next_games=5)
    assert _texts_of(tomorrow) == ["Daily Update has not run for 2026-01-18 yet (5 games)"]
    assert missing(replace(tomorrow, next_day="2026-01-25")) == ([], [])


# --- On the pages ----------------------------------------------------------------------------------------------


def _rows(folder, name, change):
    path = folder / "exports" / "current" / name
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        rows, columns = list(reader), reader.fieldnames
    change(rows)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, columns)
        writer.writeheader()
        writer.writerows(rows)


@pytest.mark.parametrize("page", ["today", "operations"])
def test_the_list_stands_on_today_and_on_operations_and_a_game_can_be_skipped(app_dir, page):  # noqa: F811
    app = _open(page)
    assert "**DAL @ DEN**: no Q1 lines" not in _texts(app)  # The journal holds them.
    _button(app, "evening_coupons_open")
    change = market_store.read(market_store.store_path(app_dir))
    (app_dir / "inputs" / "games" / f"{SLATE_DAY}.json").unlink()
    for name in ("market_fixtures.csv", "q1_fixtures.csv"):
        _rows(app_dir, name, lambda rows: [row.update({key: "" for key in row if key.startswith("stored_")}) for row in rows])
    _rows(app_dir, "market_journal.csv", lambda rows: rows.clear())
    _rows(app_dir, "q1_journal.csv", lambda rows: rows.clear())
    st.cache_data.clear()
    app = _open(page)
    assert "**DAL @ DEN**: no total line, no Q1 lines; DAL and DEN: no report read yet, expected by 21:00" in _texts(app)
    _button(app, "evening_skip_SYNTH-03").click().run()
    assert "**DAL @ DEN**:" not in _texts(app) and "Skipped tonight: DAL @ DEN." in _texts(app)
    assert len(market_store.read(market_store.store_path(app_dir))) == len(change) + 1
    _button(app, "evening_back_SYNTH-03").click().run()
    assert "**DAL @ DEN**:" in _texts(app)
    _button(app, "evening_SYNTH-04_open").click().run()
    assert not app.exception and app.session_state[f"wizard_step_{SLATE_DAY}"] == 1


def test_a_failed_closing_step_is_named_only_while_the_step_is_on(app_dir):  # noqa: F811
    path, moment = market_store.store_path(app_dir), datetime.fromisoformat(AS_OF)
    failed = market_store.Change(market_store.STEP, odds_step.LAST, {
        "at_utc": AS_OF, "stored": 0, "left": 4, "problem": "The monthly limit is reached", "days_left": 3})
    market_store.save(path, [failed], now=moment)
    assert "closing lines were not all fetched" not in _texts(_open("today"))
    market_store.save(path, [market_store.Change(market_store.SOURCE, odds_step.CHECKED, {"passed": True},
                                                 market_store.latest(market_store.read(path), market_store.SOURCE)[odds_step.CHECKED].revision),
                             market_store.setting_change(market_store.read(path), odds_step.SWITCH, True)], now=moment)
    assert "4 games are left, 3 days for the oldest" in _texts(_open("today"))


def test_a_day_without_games_says_when_the_next_ones_are(app_dir, monkeypatch):  # noqa: F811
    monkeypatch.setattr(ui, "now", lambda: datetime.fromisoformat(AS_OF) + timedelta(days=4))
    _rows(app_dir, "games_ahead.csv", lambda rows: rows[0].update(game_date="2026-01-25", games="6"))
    assert "The next ones are on **2026-01-25** (6 games)" in _texts(_open("today"))
