"""The private bets file: append-only revisions, two tabs, a crash during a save, versions and its backup."""

import json
import shutil
import sqlite3
import subprocess
import sys
import textwrap
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest

from nba_win_estimator import bets_store
from nba_win_estimator.bets_store import BetsError, Change, Changed

NOW = datetime(2027, 1, 10, 18, tzinfo=UTC)
COUPON = Change(bets_store.COUPON, "c1", {"stake": 1000, "note": "zażółć"})


@pytest.fixture
def path(tmp_path) -> Path:
    return bets_store.bets_path(tmp_path)


def test_there_is_no_file_until_something_is_saved(path):
    assert bets_store.read(path) == ()
    assert bets_store.save(path, [], now=NOW) == ()
    assert not path.parent.exists()


def test_a_correction_is_a_new_revision_and_the_old_one_stays(path):
    bets_store.save(path, [COUPON], now=NOW)
    bets_store.save(path, [Change(bets_store.COUPON, "c1", {"stake": 2000}, 1)], now=NOW)
    entries = bets_store.read(path)
    assert [(entry.revision, entry.body["stake"]) for entry in entries] == [(1, 1000), (2, 2000)]
    assert entries[0].body["note"] == "zażółć" and entries[0].recorded_at == NOW
    assert bets_store.latest(entries, bets_store.COUPON)["c1"].revision == 2
    assert bets_store.first_saved(entries, bets_store.COUPON) == {"c1": NOW}


@pytest.mark.parametrize("statement", ["UPDATE entries SET body = '{}'", "DELETE FROM entries"])
def test_the_file_refuses_updates_and_deletes(path, statement):
    bets_store.save(path, [COUPON], now=NOW)
    with closing(sqlite3.connect(path)) as connection, pytest.raises(sqlite3.IntegrityError, match="append-only"):
        connection.execute(statement)


def test_a_second_tab_with_an_older_page_is_refused_and_saves_nothing(path):
    bets_store.save(path, [COUPON], now=NOW)
    bets_store.save(path, [Change(bets_store.COUPON, "c1", {"stake": 2000}, 1)], now=NOW)
    with pytest.raises(Changed):
        bets_store.save(path, [Change(bets_store.MONEY, "m1", {"amount": 5}),
                               Change(bets_store.COUPON, "c1", {"stake": 3000}, 1)], now=NOW)
    assert len(bets_store.read(path)) == 2


def test_the_same_form_sent_twice_is_saved_once(path):
    first = bets_store.save(path, [COUPON], now=NOW)
    assert bets_store.save(path, [COUPON], now=NOW, seen=0) == first
    assert len(bets_store.read(path)) == 1


def test_a_save_that_depends_on_every_coupon_is_refused_after_a_new_one(path):
    bets_store.save(path, [COUPON], now=NOW)
    seen = bets_store.account_id(bets_store.read(path))
    bets_store.save(path, [Change(bets_store.PROPOSAL, "2027-01-10", {"bets": []})], now=NOW)
    balance = Change(bets_store.BALANCE, "b1", {"seen": 1})
    assert bets_store.account_id(bets_store.read(path)) == seen  # A stored proposal is no change of the account.
    bets_store.save(path, [Change(bets_store.COUPON, "c2", {"stake": 1})], now=NOW)
    with pytest.raises(Changed, match="another tab"):
        bets_store.save(path, [balance], now=NOW, seen=seen)
    bets_store.save(path, [balance], now=NOW, seen=bets_store.account_id(bets_store.read(path)))


def test_a_file_of_a_newer_version_is_refused_and_left_alone(path):
    bets_store.save(path, [COUPON], now=NOW)
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(f"PRAGMA user_version = {bets_store.VERSION + 1}")
    before = path.read_bytes()
    for action in (lambda: bets_store.read(path), lambda: bets_store.save(path, [COUPON], now=NOW)):
        with pytest.raises(BetsError, match="newer version"):
            action()
    assert path.read_bytes() == before


def test_a_damaged_file_gives_a_plain_message(path):
    path.parent.mkdir(parents=True)
    path.write_bytes(b"not a database, " * 100)
    with pytest.raises(BetsError, match="could not be used"):
        bets_store.read(path)


def test_a_busy_file_gives_a_plain_message(path, monkeypatch):
    bets_store.save(path, [COUPON], now=NOW)
    monkeypatch.setattr(bets_store, "TIMEOUT", 0.05)
    with closing(sqlite3.connect(path, isolation_level=None)) as other:
        other.execute("BEGIN EXCLUSIVE")
        with pytest.raises(BetsError, match="busy"):
            bets_store.save(path, [Change(bets_store.COUPON, "c2", {})], now=NOW)
        other.execute("ROLLBACK")
    assert len(bets_store.read(path)) == 1


@pytest.mark.parametrize("spill", [False, True], ids=["before the pages are written", "with half of the pages written"])
def test_a_process_killed_during_a_save_leaves_the_earlier_entries(path, spill):
    """The killed save is undone at the next read, also when a part of it had reached the file."""
    bets_store.save(path, [Change(bets_store.COUPON, f"c{number}", {"note": "x" * 900}) for number in range(200)], now=NOW)
    code = textwrap.dedent("""
        import os, sqlite3, sys
        connection = sqlite3.connect(sys.argv[1], isolation_level=None)
        if sys.argv[2] == "True":
            connection.execute("PRAGMA cache_size = 2")
            connection.execute("PRAGMA cache_spill = 1")
        connection.execute("BEGIN IMMEDIATE")
        for number in range(400):
            connection.execute("INSERT INTO entries (kind, key, revision, recorded_at_utc, body) VALUES "
                               "('coupon', ?, 1, '2027-01-10T18:00:00+00:00', ?)", (f"d{number}", '{"a": "' + "y" * 900 + '"}'))
        os._exit(9)
    """)
    done = subprocess.run([sys.executable, "-c", code, str(path), str(spill)], check=False, timeout=60)
    assert done.returncode == 9
    assert (path.with_name(path.name + "-journal")).exists()
    copied = path.with_name("copied")
    copied.mkdir()
    for file in (path, path.with_name(path.name + "-journal")):
        shutil.copy2(file, copied / file.name)
    assert len(bets_store.read(path)) == 200
    bets_store.backup(copied / path.name, copied / "backup" / path.name)  # The backup alone undoes it as well.
    assert len(bets_store.read(copied / "backup" / path.name)) == 200


def test_the_backup_is_a_checked_copy_taken_beside_an_open_reader(path, tmp_path):
    bets_store.save(path, [COUPON], now=NOW)
    target = tmp_path / "copy" / "bets.sqlite3"
    with closing(sqlite3.connect(path)) as reader:
        reader.execute("BEGIN")
        reader.execute("SELECT * FROM entries").fetchone()
        bets_store.backup(path, target)
    assert bets_store.read(target) == bets_store.read(path)
    with closing(sqlite3.connect(target)) as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute("DELETE FROM entries")


def test_a_setting_is_kept_with_its_history(path):
    assert bets_store.setting((), "tax", "none") == "none"
    bets_store.save(path, [bets_store.setting_change((), "tax", "12")], now=NOW)
    entries = bets_store.read(path)
    assert bets_store.setting(entries, "tax", "none") == "12"
    assert bets_store.setting_change(entries, "tax", "12") is None
    assert bets_store.setting_change(entries, "tax", "none").replaces == 1
    assert json.loads(json.dumps(entries[0].body)) == {"value": "12"}
