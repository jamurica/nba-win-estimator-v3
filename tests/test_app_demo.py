"""The Demo data set is fictional, complete and in the exporters' own layout."""

from nba_win_estimator.app import data
from nba_win_estimator.app.demo import SLATE_DAY, write_demo
from nba_win_estimator.forecast_ledger import SCHEMA_VERSION


def test_demo_writes_every_export_with_its_writer_columns(tmp_path):
    paths = write_demo(tmp_path / "demo")
    assert paths.demo
    inventory = data.export_inventory(paths)
    assert all(row["state"] == data.OK for row in inventory), [row for row in inventory if row["state"] != data.OK]
    assert not any(row["missing_columns"] for row in inventory)
    health = data.journal_health(paths.journal)
    assert health["schema_version"] == SCHEMA_VERSION and health["tables"]["forecasts"] == 0
    # Nothing is written outside the chosen folder.
    assert all(path.is_relative_to(tmp_path / "demo") for path in tmp_path.rglob("*"))


def test_demo_is_fictional_and_shows_a_slate_lines_q1_and_a_stale_forecast(tmp_path):
    paths = write_demo(tmp_path)
    daily = data.read_table(paths, "daily_ensemble")
    status, *games = daily.rows
    assert status["row_type"] == "status" and status["game_date"] == SLATE_DAY
    assert all(row["fixture_id"].startswith("SYNTH-") for row in games)
    assert {row["forecast_data_status"] for row in games} == {"Fresh", "Stale"}
    assert all(row["range_inputs"] == "Complete" and row["ensemble_fair_odds_home"] for row in games)
    stale = next(row for row in games if row["forecast_data_status"] == "Stale")
    assert stale["market_tier"] is None and stale["market_status"] == "Stale team box scores"
    assert [row["fixture_id"] for row in games if row["range_wide_margin"] == "1"] == ["SYNTH-04"]
    assert len(data.read_table(paths, "q1_scenarios").rows) == 36
    assert data.elo_dates(paths)[1] < SLATE_DAY
    assert data.elo_ranking(paths, data.elo_dates(paths)[1])[0]["rank"] == 1
