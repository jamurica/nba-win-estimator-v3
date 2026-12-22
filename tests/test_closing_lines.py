"""Closing lines: the append-only journal table (schema 5), the closing-line import and closing line value (CLV)."""

import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, timedelta

import pytest

from nba_win_estimator.current_data import GameObservation
from nba_win_estimator.features import Fixture
from nba_win_estimator.forecast_ledger import (
    SCHEMA_VERSION,
    append_closing_records,
    fingerprint,
    fixture_key,
    migrate_ledger,
    read_snapshot,
    settle_results,
    utc_text,
)

DAY = date(2026, 12, 1)
TIP = datetime(2026, 12, 2, 1, tzinfo=UTC)
ISSUE = TIP - timedelta(hours=5)
FIXTURE = Fixture("bdl:700", 2027, DAY, "BOS", "PHI")
KEYS = {"fixture_id": FIXTURE.game_id, "game_date": DAY.isoformat(), "home_team_id": "BOS", "away_team_id": "PHI",
        "tipoff_utc": utc_text(TIP)}


def _observation(seen=ISSUE):
    return GameObservation(FIXTURE, "scheduled", TIP, seen, "a" * 64, None, None)


def _journal(ledger):
    settle_results(ledger, observations=[_observation()], now=ISSUE)


def _closing_row(market="total", line=221.5, revision=1, moment=TIP + timedelta(minutes=5)):
    row = {**KEYS, "fixture_key": fixture_key(KEYS), "market": market, "line": line, "source": "manual",
           "revision": revision, "recorded_at_utc": utc_text(moment), "reason": "new" if revision == 1 else "changed"}
    return {**row, "closing_id": fingerprint(row)}


def _v4(ledger):
    """The version-4 schema exactly as v4.6 wrote it: every table but the closing lines."""
    _journal(ledger)
    with closing(sqlite3.connect(ledger)) as conn, conn:
        for action in ("update", "delete"):
            conn.execute(f"DROP TRIGGER closing_lines_no_{action}")
        conn.execute("DROP TABLE closing_lines")
        conn.execute("PRAGMA user_version = 4")


# --- Journal table -------------------------------------------------------------------------------------------------


def test_v46_journal_reads_unchanged_and_gains_only_the_closing_table_with_a_pre_clv_backup(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    _v4(ledger)
    before = ledger.read_bytes()
    snapshot = read_snapshot(ledger, now=ISSUE + timedelta(minutes=1))
    assert snapshot.fixtures and snapshot.closing_lines == []
    assert ledger.read_bytes() == before  # Reading never migrates.

    backup = migrate_ledger(ledger, backup_dir=tmp_path / "protected")
    assert backup is not None and "_pre_clv_" in backup.name
    with closing(sqlite3.connect(backup)) as old, closing(sqlite3.connect(ledger)) as new:
        assert old.execute("PRAGMA user_version").fetchone() == (4,)
        assert new.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,) == (5,)
        old_tables = {name for (name,) in old.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        new_tables = {name for (name,) in new.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert new_tables - old_tables == {"closing_lines"}
        for table in sorted(old_tables - {"sqlite_sequence"}):
            query = f"SELECT COUNT(*) FROM {table}"
            assert old.execute(query).fetchone() == new.execute(query).fetchone()
    assert migrate_ledger(ledger, backup_dir=tmp_path / "protected") is None


def test_closing_lines_are_append_only_revisions_recorded_from_tipoff(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    _journal(ledger)
    first, moment = _closing_row(), TIP + timedelta(minutes=5)
    snapshot, outcome = append_closing_records(ledger, lambda _: ([first], "done"), now=moment)
    assert outcome == "done" and snapshot.closing_lines == [first]

    later = TIP + timedelta(hours=10)
    second = _closing_row(line=222.0, revision=2, moment=later)
    snapshot, _ = append_closing_records(ledger, lambda _: ([second], None), now=later)
    assert [row["revision"] for row in snapshot.closing_lines] == [1, 2]
    assert read_snapshot(ledger, now=moment).closing_lines == [first]  # A view as of a time sees only that time.

    with pytest.raises(ValueError, match="does not follow the stored history"):
        append_closing_records(ledger, lambda _: ([_closing_row(revision=2, moment=later)], None), now=later)
    early = TIP - timedelta(minutes=1)
    with pytest.raises(ValueError, match="at or after tipoff"):
        append_closing_records(ledger, lambda _: ([_closing_row(market="q1_total", moment=early)], None), now=early)
    tampered = {**_closing_row(market="q1_home", line=27.5), "line": 28.5}
    with pytest.raises(ValueError, match="does not match its content"):
        append_closing_records(ledger, lambda _: ([tampered], None), now=moment)

    with closing(sqlite3.connect(ledger)) as conn:
        for statement in ("DELETE FROM closing_lines", "UPDATE closing_lines SET payload = payload"):
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                conn.execute(statement)
            conn.rollback()
