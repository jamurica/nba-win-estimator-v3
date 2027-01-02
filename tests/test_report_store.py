"""The reports that I took over: kept in full, never changed, in every backup, and no burden for the other tables."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest

from nba_win_estimator import market_store, report_store
from nba_win_estimator.report_store import Taken

AT = datetime(2026, 12, 29, 22, 30, tzinfo=UTC)
BODY = {"teams": {"BOS": "submitted"}, "rows": [], "players": {}, "names": {}}


def test_reports_come_back_in_order_and_the_same_one_is_kept_once(tmp_path):
    path = market_store.store_path(tmp_path)
    assert report_store.read(path) == ()
    one, two = Taken("2026-12-29", AT, AT, BODY), Taken("2026-12-29", AT + timedelta(hours=1), AT, {**BODY, "rows": [{"name": "Testman, Arvo"}]})
    for taken in (one, one, two):
        report_store.save(path, taken)
    report_store.save(path, Taken("2026-12-30", AT, AT, BODY))
    assert report_store.read(path, day="2026-12-29") == (one, two) and len(report_store.read(path, read_only=True)) == 3


def test_a_stored_report_cannot_be_changed_or_deleted(tmp_path):
    path = market_store.store_path(tmp_path)
    report_store.save(path, Taken("2026-12-29", AT, AT, BODY))
    with closing(sqlite3.connect(path)) as connection:
        for command in ("UPDATE reports SET body = ''", "DELETE FROM reports"):
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                connection.execute(command)


def test_the_other_tables_work_when_the_report_came_first(tmp_path):
    path = market_store.store_path(tmp_path)
    report_store.save(path, Taken("2026-12-29", AT, AT, BODY))
    assert list(market_store.read(path)) == []


def test_a_damaged_row_is_an_error_and_not_an_empty_list(tmp_path):
    path = market_store.store_path(tmp_path)
    report_store.save(path, Taken("2026-12-29", AT, AT, BODY))
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("INSERT INTO reports (game_date, report_at_utc, saved_at_utc, body) VALUES ('2026-12-29', 'x', 'y', '{')")
        connection.commit()
    with pytest.raises(market_store.MarketError, match="damaged"):
        report_store.read(path)


def test_a_row_without_its_parts_is_an_error_too(tmp_path):
    path = tmp_path / "market.sqlite3"
    now = datetime(2026, 12, 29, 22, tzinfo=UTC)
    report_store.save(path, report_store.Taken("2026-12-29", now, now, {}))
    with pytest.raises(market_store.MarketError, match="damaged"):
        report_store.read(path)
