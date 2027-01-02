"""Operation 9 Backup Database and the manual restore described in docs/MAINTENANCE_GUIDE.md, on synthetic data."""

import hashlib
import json
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from nba_win_estimator import (
    bets_store,
    control_panel,
    market_store,
    matchups_store,
    season_store,
)
from nba_win_estimator.forecast_ledger import migrate_ledger, read_only_connection

LEDGER = Path("exports/current/forecast_ledger.sqlite3")
NOW = datetime(2027, 1, 10, 18, tzinfo=UTC)
INPUTS = {
    "inputs/input_source.json": {"format": 1, "input_source": "app"},
    "inputs/settings.json": {"format": 1, "market": {"odds": 1.85}},
    "inputs/games/2026-12-22.json": {"format": 1, "games": [{"fixture_id": "bdl:1", "line": 221.5}]},
    "inputs/results.json": {"format": 1, "results": []},
}


def _write(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def _updates(ledger: Path, *rows: str) -> None:
    with closing(sqlite3.connect(ledger)) as connection, connection:
        connection.executemany("INSERT INTO updates VALUES (?, '{}')", [(row,) for row in rows])


def _data_dir(tmp_path: Path, *, inputs: bool = True) -> Path:
    data = tmp_path / "data"
    migrate_ledger(data / LEDGER)
    _updates(data / LEDGER, "2026-12-01T00:00:00+00:00")
    _write(data / control_panel.MODEL_PARAMETERS, {"frozen": "v3"})
    _write(data / control_panel.REGISTRY_DIR / "registry.json", {"format": 1, "artifacts": {}, "decisions": []})
    _write(data / control_panel.REGISTRY_DIR / "artifacts" / "q1-b0-20261210-0000000000000000.json", {"q1": 1})
    if inputs:
        for name, value in INPUTS.items():
            _write(data / name, value)
    return data


def _receipt(backup: Path) -> dict:
    return json.loads((backup / "receipt.json").read_text(encoding="utf-8"))["sha256"]


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_backup_saves_the_app_inputs_with_checksums(tmp_path):
    data = _data_dir(tmp_path)
    backup = control_panel.backup_bundle(data)
    receipt = _receipt(backup)
    assert set(INPUTS) <= set(receipt)
    assert {"exports/modeling/holdout/model_parameters.json", "models/v32/registry.json",
            "models/v32/artifacts/q1-b0-20261210-0000000000000000.json"} <= set(receipt)
    journal = [name for name in receipt if name.startswith("forecast_ledger.sqlite3/")]
    assert len(journal) == 1 and journal[0].endswith(".sqlite3")
    for name, digest in receipt.items():
        assert _sha(backup / name) == digest
    for name in INPUTS:
        assert (backup / name).read_bytes() == (data / name).read_bytes()


def test_backup_without_app_inputs_still_succeeds(tmp_path):
    data = _data_dir(tmp_path, inputs=False)
    backup = control_panel.backup_bundle(data)
    receipt = _receipt(backup)
    assert not (backup / "inputs").exists()
    assert not any(name.startswith("inputs/") for name in receipt)
    assert "models/v32/registry.json" in receipt


def test_a_failed_backup_leaves_no_folder(tmp_path):
    data = _data_dir(tmp_path)
    (data / LEDGER).unlink()
    with pytest.raises(sqlite3.OperationalError):
        control_panel.backup_bundle(data)
    assert not list((data / "backups").iterdir())


def _move_aside(data: Path, aside: Path) -> None:
    """Restore step 2: the journal and any leftover -journal file move together; the rest is kept as a copy."""
    aside.mkdir(parents=True)
    for path in (data / LEDGER).parent.glob("forecast_ledger.sqlite3*"):
        shutil.move(path, aside / path.name)
    shutil.copytree(data / control_panel.REGISTRY_DIR, aside / "models_v32")
    shutil.move(data / "inputs", aside / "inputs")


def _restore(data: Path, backup: Path) -> None:
    """Restore step 3: copy the backup back."""
    journal = next((backup / "forecast_ledger.sqlite3").glob("*.sqlite3"))
    shutil.copy2(journal, data / LEDGER)
    shutil.copytree(backup / "models", data / "models", dirs_exist_ok=True)
    shutil.copy2(backup / control_panel.MODEL_PARAMETERS, data / control_panel.MODEL_PARAMETERS)
    if (backup / "inputs").is_dir():
        shutil.copytree(backup / "inputs", data / "inputs")


def _restored_path(data: Path, name: str) -> Path:
    """Restore step 4: where each file of receipt.json is after the restore."""
    return data / LEDGER if name.startswith("forecast_ledger.sqlite3/") else data / name


def _crash_mid_write(ledger: Path) -> None:
    """A writer that ends without committing, as at a power cut, leaves a hot rollback journal."""
    child = (
        "import os, sqlite3, sys\n"
        "connection = sqlite3.connect(sys.argv[1])\n"
        "connection.execute('PRAGMA cache_size=1')\n"
        "connection.execute('BEGIN')\n"
        "connection.executemany('INSERT INTO updates VALUES (?, ?)',"
        " [('2099-02-%05d' % i, 'x' * 500) for i in range(5000)])\n"
        "os._exit(1)\n"
    )
    subprocess.run([sys.executable, "-c", child, str(ledger)], check=False)
    assert Path(f"{ledger}-journal").is_file()


def _update_count(ledger: Path) -> int:
    with closing(read_only_connection(ledger)) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        return connection.execute("SELECT COUNT(*) FROM updates").fetchone()[0]


def test_the_guides_restore_returns_journal_registry_and_inputs(tmp_path):
    data = _data_dir(tmp_path)
    backup = control_panel.backup_bundle(data)

    # Changes after the backup, then a crash during a write.
    _updates(data / LEDGER, "2026-12-02T00:00:00+00:00")
    _write(data / control_panel.REGISTRY_DIR / "registry.json", {"format": 1, "artifacts": {}, "decisions": [],
                                                                  "changed": True})
    _write(data / "inputs/settings.json", {"format": 1, "market": {"odds": 1.95}})
    (data / "inputs/games/2026-12-22.json").unlink()
    _write(data / "inputs/games/2026-12-23.json", {"format": 1, "games": []})
    _crash_mid_write(data / LEDGER)
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        control_panel.backup_bundle(data)  # A hot journal stops every read-only open, the backup included.
    assert list((data / "backups").iterdir()) == [backup]  # The failed backup left no folder.

    _move_aside(data, tmp_path / "before_restore")
    _restore(data, backup)

    for name, digest in _receipt(backup).items():
        assert _sha(_restored_path(data, name)) == digest, name
    assert sorted(path.relative_to(data).as_posix() for path in (data / "inputs").rglob("*.json")) == sorted(INPUTS)
    assert not Path(f"{data / LEDGER}-journal").exists()
    assert _update_count(data / LEDGER) == 1

    # One offline operation on the restored data.
    assert control_panel.run_operation(data, "backup", day=date(2026, 12, 22), controls={}, entries=[]) == 0
    status = json.loads((data / LEDGER.parent / "operations_log.json").read_text(encoding="utf-8"))
    assert status["operations"][0]["status"] == "Success"

    # The pair moved aside stays consistent: opened for writing, it rolls back to the committed state.
    aside = tmp_path / "before_restore" / "forecast_ledger.sqlite3"
    with closing(sqlite3.connect(aside)) as connection:
        assert connection.execute("SELECT COUNT(*) FROM updates").fetchone() == (2,)


def test_a_leftover_journal_beside_a_restored_file_undoes_the_restore(tmp_path):
    """Why restore step 2 moves the -journal file with the journal: SQLite would play it into the restored copy."""
    data = _data_dir(tmp_path)
    backup = control_panel.backup_bundle(data)
    _updates(data / LEDGER, "2026-12-02T00:00:00+00:00", "2026-12-03T00:00:00+00:00")
    _crash_mid_write(data / LEDGER)

    journal = next((backup / "forecast_ledger.sqlite3").glob("*.sqlite3"))
    shutil.copy2(journal, data / LEDGER)  # The -journal file is left where it was.
    with closing(sqlite3.connect(data / LEDGER)) as connection:
        assert connection.execute("SELECT COUNT(*) FROM updates").fetchone() != (1,)


# --- My bets ---------------------------------------------------------------------------------------------------


def _bets(data: Path, *keys: str) -> Path:
    path = bets_store.bets_path(data)
    bets_store.save(path, [bets_store.Change(bets_store.COUPON, key, {"stake": 1000}) for key in keys], now=NOW)
    return path


def test_the_backup_holds_my_bets_and_lists_them_in_the_receipt(tmp_path):
    data = _data_dir(tmp_path)
    without = control_panel.backup_bundle(data)
    assert "bets/bets.sqlite3" not in _receipt(without) and not (without / "bets").exists()
    path = _bets(data, "c1", "c2")
    bets_store.save(path, [
        bets_store.Change(bets_store.COUPON, "offer", {"stake": 1, "promo": {"kind": "freebet", "amount": 5000, "stake": 0, "payout": 8200}}),
        bets_store.Change(bets_store.VIEW, "bdl:1|2027-01-10|full", {"side": "OVER", "percent": 58, "reason": "form"})], now=NOW)
    before = path.read_bytes()
    with closing(sqlite3.connect(path)) as page:  # The app may be open.
        page.execute("BEGIN")
        page.execute("SELECT * FROM entries").fetchone()
        backup = control_panel.backup_bundle(data)
    assert _receipt(backup)["bets/bets.sqlite3"] == _sha(backup / "bets/bets.sqlite3")
    assert json.loads((backup / "receipt.json").read_bytes())["problems"] == _problems(without)
    assert (saved := bets_store.read(backup / "bets/bets.sqlite3")) == bets_store.read(path)
    assert {entry.kind for entry in saved} == {bets_store.COUPON, bets_store.VIEW} and any("promo" in entry.body for entry in saved)
    assert path.read_bytes() == before


def _problems(backup: Path) -> list[str]:
    return json.loads((backup / "receipt.json").read_bytes())["problems"]


def test_a_damaged_bets_file_is_named_and_the_journal_is_saved_all_the_same(tmp_path):
    data = _data_dir(tmp_path)
    path = bets_store.bets_path(data)
    path.parent.mkdir()
    path.write_bytes(b"no database " * 200)
    text, extra = control_panel._backup(data)
    backup = next((data / "backups").iterdir())
    assert "bets/bets.sqlite3: not saved" in text and extra["backup_problems"] == _problems(backup)
    assert not (backup / "bets").exists() and any(name.startswith("forecast_ledger") for name in _receipt(backup))


def test_the_guides_restore_returns_my_bets_or_leaves_them_alone(tmp_path):
    data = _data_dir(tmp_path)
    path = _bets(data, "c1")
    backup = control_panel.backup_bundle(data)
    _bets(data, "c2")

    # A restore of the journal alone does not touch the newer coupons.
    _move_aside(data, tmp_path / "first")
    _restore(data, backup)
    assert len(bets_store.read(path)) == 2

    # The bets file itself: moved aside with a leftover -journal file, then copied back.
    aside = tmp_path / "second"
    aside.mkdir()
    for file in path.parent.glob("bets.sqlite3*"):
        shutil.move(file, aside / file.name)
    shutil.copy2(backup / "bets/bets.sqlite3", path)
    assert _sha(path) == _receipt(backup)["bets/bets.sqlite3"]
    assert [entry.key for entry in bets_store.read(path)] == ["c1"]
    _bets(data, "c3")
    assert [entry.key for entry in bets_store.read(path)] == ["c1", "c3"]


def test_a_backup_never_changes_the_forecast_journal_or_the_exports(tmp_path):
    data = _data_dir(tmp_path)
    before = {file: _sha(file) for file in data.rglob("*") if file.is_file()}
    _bets(data, "c1")
    control_panel.backup_bundle(data)
    assert {file: _sha(file) for file in before} == before


def test_the_backup_holds_the_player_forecasts_and_names_a_damaged_file(tmp_path):
    data = _data_dir(tmp_path)
    path = matchups_store.store_path(data)
    matchups_store.save(path, [matchups_store.Change(matchups_store.LINE, "bdl:1|a|PTS", {"line": 20.5}, 0)], now=NOW)
    backup = control_panel.backup_bundle(data)
    name = "matchups/matchups.sqlite3"
    assert _receipt(backup)[name] == _sha(backup / name) and not (backup / "bets").exists()
    lines = matchups_store.LINE
    assert matchups_store.read(backup / name, lines) == matchups_store.read(path, lines)
    path.write_bytes(b"no database " * 200)
    text, _ = control_panel._backup(data)
    assert f"{name}: not saved" in text


def test_the_backup_holds_my_odds_and_roster_changes_and_names_a_damaged_file(tmp_path):
    data = _data_dir(tmp_path)
    path, name = market_store.store_path(data), "market/market.sqlite3"
    market_store.save(path, [market_store.Change(market_store.OWN, "a|b|c|d|winner", {"first": 1.5, "second": 2.6}, 0)], now=NOW)
    backup = control_panel.backup_bundle(data)
    assert _receipt(backup)[name] == _sha(backup / name)
    assert market_store.read(backup / name) == market_store.read(path)
    path.write_bytes(b"no database " * 200)
    text, _ = control_panel._backup(data)
    assert f"{name}: not saved" in text


def test_the_backup_holds_the_saved_season_simulations_and_names_a_damaged_file(tmp_path):
    data = _data_dir(tmp_path)
    path, name = season_store.store_path(data), "season/season.sqlite3"
    season_store.save(path, [(season_store.DAY, "2027-01-10", {"simulations": 10_000}),
                              (season_store.STRENGTH_OF_DAY, "2027-01-10", {"used": True, "handicaps": 200})], now=NOW)
    backup = control_panel.backup_bundle(data)
    assert _receipt(backup)[name] == _sha(backup / name)
    for kind in (season_store.DAY, season_store.STRENGTH_OF_DAY):
        assert season_store.read(backup / name, kind) == season_store.read(path, kind) != {}
    path.write_bytes(b"no database " * 200)
    text, _ = control_panel._backup(data)
    assert f"{name}: not saved" in text
