"""The app's read layer finds, reads and checks the exports and the journal without writing anything."""

import ast
import hashlib
import json
from pathlib import Path

import pytest

from nba_win_estimator.app import data
from nba_win_estimator.app.paths import AppPaths, from_environment
from nba_win_estimator.elo_history import ELO_DAILY_COLUMNS
from nba_win_estimator.forecast_ledger import SCHEMA_VERSION, migrate_ledger, write_csv
from nba_win_estimator.journal_views import CONTROL_COLUMNS, OPERATION_COLUMNS
from nba_win_estimator.v41_market import FIXTURE_COLUMNS


def _tree(root: Path) -> dict:
    return {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob("*")) if path.is_file()}


@pytest.fixture
def paths(tmp_path):
    paths = AppPaths(tmp_path / "data")
    paths.exports.mkdir(parents=True)
    write_csv(paths.export("control_status.csv"), CONTROL_COLUMNS, [
        {"item": "Operation Status", "value": "Success"}, {"item": "Message", "value": ""},
    ])
    write_csv(paths.export("operation_log.csv"), OPERATION_COLUMNS, [
        {"completed_at_utc": "2026-12-21T18:59:10+00:00", "operation": "Daily Update", "status": "Success"},
    ])
    # An older market fixtures export without its last column.
    write_csv(paths.export("market_fixtures.csv"), FIXTURE_COLUMNS[:-1], [
        {"fixture_id": "bdl:1", "game_date": "2026-12-21", "stored_line": "", "revision": "2"},
    ])
    (paths.export("operations_log.json")).write_text(json.dumps({"operations": [
        {"operation": "Daily Update", "status": "Success"}, "not an entry",
    ]}), encoding="utf-8")
    write_csv(paths.export("elo_daily.csv"), ELO_DAILY_COLUMNS, [
        {"game_date": day, "team_id": team, "elo_after": elo}
        for day, ratings in (("2026-12-19", {"BOS": 1600, "NYK": 1550}), ("2026-12-20", {"BOS": 1580, "NYK": 1590}))
        for team, elo in ratings.items()
    ])
    migrate_ledger(paths.journal)
    backup = paths.backups / "journal_and_models_20261221T010352958935Z"
    backup.mkdir(parents=True)
    (backup / "receipt.json").write_text(json.dumps({"created_at_utc": "2026-12-21T01:03:53+00:00"}), "utf-8")
    return paths


def test_tables_report_missing_files_and_columns_and_read_blanks_as_none(paths):
    status = data.read_table(paths, "control_status")
    assert status.ok and data.key_values(status) == {"Operation Status": "Success", "Message": ""}
    assert data.read_table(paths, "daily_ensemble").state == data.MISSING
    fixtures = data.read_table(paths, "market_fixtures")
    assert fixtures.missing_columns == (FIXTURE_COLUMNS[-1],)
    assert fixtures.rows == [{**dict.fromkeys(FIXTURE_COLUMNS[:-1]), "fixture_id": "bdl:1",
                              "game_date": "2026-12-21", "revision": "2"}]
    assert data.number("2") == 2.0 and data.number(None) is None and data.number("n/a") is None
    with pytest.raises(ValueError, match="filtered reader"):
        data.read_table(paths, "elo_daily")
    assert data.operations(paths) == [{"operation": "Daily Update", "status": "Success"}]


def test_unreadable_file_is_reported_not_raised(paths):
    paths.export("live_quality.csv").write_bytes(b"\xff\xfe\x00broken")
    table = data.read_table(paths, "live_quality")
    assert table.state == data.UNREADABLE and table.error


def test_inventory_journal_health_and_backups(paths):
    inventory = {row["file"]: row for row in data.export_inventory(paths)}
    assert set(inventory) == {export.file for export in data.EXPORTS.values()}
    assert inventory["control_status.csv"]["state"] == data.OK
    assert inventory["daily_ensemble_forecasts.csv"]["state"] == data.MISSING
    assert inventory["market_fixtures.csv"]["missing_columns"] == FIXTURE_COLUMNS[-1]
    health = data.journal_health(paths.journal)
    assert health["state"] == data.OK and health["schema_version"] == SCHEMA_VERSION
    assert health["tables"]["forecasts"] == 0 and health["latest_forecast_utc"] is None
    assert data.journal_health(paths.exports / "absent.sqlite3")["state"] == data.MISSING
    backup, = data.backups(paths)
    assert backup["created_utc"] == "2026-12-21T01:03:53+00:00" and backup["receipt"]
    assert data.launcher_running(paths) is False


def test_elo_readers_filter_the_large_export(paths):
    assert data.elo_dates(paths) == ("2026-12-19", "2026-12-20")
    ranking = data.elo_ranking(paths, "2026-12-20")
    assert [(row["rank"], row["team_id"]) for row in ranking] == [(1, "NYK"), (2, "BOS")]
    assert [row["elo_after"] for row in data.elo_history(paths, ["BOS"], "2026-12-20")] == ["1580"]
    assert data.elo_ranking(paths, "2026-12-01") == []


def test_reading_everything_writes_nothing(paths):
    before = _tree(paths.data_dir)
    for key, export in data.EXPORTS.items():
        if not export.large:
            data.read_table(paths, key)
    data.export_inventory(paths)
    data.journal_health(paths.journal)
    data.backups(paths)
    data.elo_ranking(paths, "2026-12-20")
    assert _tree(paths.data_dir) == before


def test_read_layer_does_not_import_streamlit():
    source = Path(data.__file__).read_text(encoding="utf-8")
    imported = {alias.name for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Import)
                for alias in node.names}
    imported |= {node.module or "" for node in ast.walk(ast.parse(source)) if isinstance(node, ast.ImportFrom)}
    assert not any(name.startswith("streamlit") for name in imported)


def test_paths_come_from_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("NBA_APP_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("NBA_APP_DEMO", "1")
    paths = from_environment()
    assert paths.data_dir == tmp_path.resolve() and paths.demo
    assert paths.journal == tmp_path.resolve() / "exports" / "current" / "forecast_ledger.sqlite3"
