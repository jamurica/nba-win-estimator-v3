import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, timedelta

import pytest

from nba_win_estimator.current_data import GameObservation
from nba_win_estimator.features import Fixture
from nba_win_estimator.forecast_ledger import (
    _JOURNAL_SCHEMA,
    _JOURNAL_TABLES,
    _MARKET_SCHEMA,
    _MARKET_TABLES,
    _Q1_MODEL_TABLES,
    _Q1_TABLES,
    _SCHEMA,
    SCHEMA_VERSION,
    Q1Records,
    _create,
    append_market_records,
    append_q1_records,
    canonical_json,
    fingerprint,
    migrate_ledger,
    q1_outcomes,
    read_snapshot,
    resolve_q1_conflict,
    settle_results,
    utc_text,
)

DAY = date(2026, 12, 1)
TIP = datetime(2026, 12, 2, 1, tzinfo=UTC)
ISSUE = TIP - timedelta(hours=5)
FINAL_SEEN = TIP + timedelta(hours=4)
FIXTURE = Fixture("bdl:500", 2027, DAY, "BOS", "PHI")


def _observation(state="scheduled", seen=ISSUE, scores=(None, None)):
    return GameObservation(FIXTURE, state, TIP, seen, "a" * 64, *scores)


def _settled(ledger, scores=(112, 104)):
    settle_results(ledger, observations=[_observation()], now=ISSUE)
    return settle_results(ledger, observations=[_observation("final", FINAL_SEEN, scores)], now=FINAL_SEEN)


def _result(source, home_q1, away_q1, *, scores=(112, 104), observed=FINAL_SEEN, recorded=FINAL_SEEN):
    row = {
        "fixture_id": FIXTURE.game_id, "game_date": DAY.isoformat(), "home_team_id": "BOS", "away_team_id": "PHI",
        "tipoff_utc": utc_text(TIP), "source": source, "home_q1": home_q1, "away_q1": away_q1,
        "home_score": scores[0], "away_score": scores[1], "observed_at_utc": utc_text(observed),
        "recorded_at_utc": utc_text(recorded),
    }
    return {**row, "q1_result_id": fingerprint(row)}


def _append_results(ledger, rows, moment):
    return append_q1_records(ledger, lambda view: (Q1Records(results=rows), None), now=moment)[0]


def _v41_journal(ledger):
    """The version-2 schema exactly as v4.1 wrote it, with one market line."""
    settle_results(ledger, observations=[_observation()], now=ISSUE)
    with closing(sqlite3.connect(ledger)) as conn, conn:
        for table in sorted(_Q1_TABLES | _Q1_MODEL_TABLES | {"closing_lines"}):
            for action in ("update", "delete"):
                conn.execute(f"DROP TRIGGER {table}_no_{action}")
        for table in ("q1_result_resolutions", "q1_signals", "q1_inputs", "q1_forecasts", "q1_results",
                      "q1_model_forecasts", "closing_lines"):
            conn.execute(f"DROP TABLE {table}")
        conn.execute("PRAGMA user_version = 2")
    moment = ISSUE + timedelta(minutes=1)
    row = {"fixture_id": FIXTURE.game_id, "revision": 1, "line": 210.5, "recorded_at_utc": utc_text(moment)}
    line = {**row, "line_id": fingerprint(row)}
    # Append directly, as v4.1 did, without triggering the version-3 migration.
    with closing(sqlite3.connect(ledger)) as conn, conn:
        conn.execute("INSERT INTO market_lines VALUES (?, ?, ?, ?, ?)",
                     (line["line_id"], FIXTURE.game_id, 1, utc_text(moment), canonical_json(line)))
    return line


def test_v41_journal_migrates_to_q1_schema_with_a_verified_backup(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    line = _v41_journal(ledger)
    with closing(sqlite3.connect(ledger)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone() == (2,)
    before = read_snapshot(ledger, now=ISSUE + timedelta(minutes=5))
    assert before.market_lines == [line] and before.q1_forecasts == before.q1_results == []

    backup = migrate_ledger(ledger, backup_dir=tmp_path / "protected")
    assert backup is not None and "_pre_v42_" in backup.name
    with closing(sqlite3.connect(backup)) as old, closing(sqlite3.connect(ledger)) as new:
        assert old.execute("PRAGMA user_version").fetchone() == (2,)
        assert new.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,) == (5,)
        for table in sorted(_JOURNAL_TABLES | _MARKET_TABLES):
            query = f"SELECT COUNT(*) FROM {table}"
            assert old.execute(query).fetchone() == new.execute(query).fetchone()
        tables = {name for (name,) in new.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert _Q1_TABLES | _Q1_MODEL_TABLES | {"closing_lines"} <= tables
        assert not _Q1_TABLES & {name for (name,) in old.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    after = read_snapshot(ledger, now=ISSUE + timedelta(minutes=5))
    assert (after.forecasts, after.fixtures, after.market_lines) == (before.forecasts, before.fixtures, [line])
    assert migrate_ledger(ledger, backup_dir=tmp_path / "protected") is None
    assert len(list((tmp_path / "protected").iterdir())) == 1
    # Version 4.1 code paths still append market records to the migrated journal.
    moment = ISSUE + timedelta(minutes=10)
    row = {"fixture_id": FIXTURE.game_id, "revision": 2, "line": 212.0, "recorded_at_utc": utc_text(moment)}
    snapshot, _ = append_market_records(ledger, lambda view: ([{**row, "line_id": fingerprint(row)}], [], None),
                                        now=moment)
    assert [item["revision"] for item in snapshot.market_lines] == [1, 2]


def test_version_one_journal_gains_market_and_q1_tables(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    with closing(sqlite3.connect(ledger)) as conn, conn:
        _create(conn, _SCHEMA + _JOURNAL_SCHEMA, _JOURNAL_TABLES)
        conn.execute("PRAGMA user_version = 1")
    backup = migrate_ledger(ledger, backup_dir=tmp_path / "protected")
    assert "_pre_v41_" in backup.name
    with closing(sqlite3.connect(ledger)) as conn:
        tables = {name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert _MARKET_TABLES | _Q1_TABLES | _Q1_MODEL_TABLES | {"closing_lines"} <= tables


def test_incomplete_or_unknown_q1_schema_is_refused(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    with closing(sqlite3.connect(ledger)) as conn, conn:
        _create(conn, _SCHEMA + _JOURNAL_SCHEMA + _MARKET_SCHEMA, _JOURNAL_TABLES | _MARKET_TABLES)
        conn.execute("CREATE TABLE q1_forecasts (forecast_id TEXT)")
        conn.execute("PRAGMA user_version = 2")
    with pytest.raises(ValueError, match="incomplete"):
        migrate_ledger(ledger)
    future = tmp_path / "future.sqlite3"
    with closing(sqlite3.connect(future)) as conn, conn:
        conn.execute("CREATE TABLE updates (generated_at TEXT)")
        conn.execute("PRAGMA user_version = 6")
    with pytest.raises(ValueError, match="supported forecast journal schema"):
        migrate_ledger(future)


def _forecast(variant="b0", moment=ISSUE, **changes):
    row = {
        "fixture_id": FIXTURE.game_id, "variant": variant, "model_version": "q1-b0-20261130-0123456789abcdef",
        "generated_at_utc": utc_text(moment), "tipoff_utc": utc_text(TIP), "projected_total_q1": 57.0, **changes,
    }
    return {**row, "forecast_id": fingerprint(row)}


def _input(revision=1, moment=ISSUE + timedelta(minutes=1), **changes):
    row = {"fixture_id": FIXTURE.game_id, "revision": revision, "recorded_at_utc": utc_text(moment),
           "home_missing": "1", "away_missing": "0", **changes}
    return {**row, "input_id": fingerprint(row)}


def test_q1_records_append_once_in_order_and_stay_immutable(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    settle_results(ledger, observations=[_observation()], now=ISSUE)
    first = _forecast()
    snapshot, _ = append_q1_records(ledger, lambda view: (Q1Records(forecasts=[first]), None), now=ISSUE)
    again, _ = append_q1_records(ledger, lambda view: (Q1Records(forecasts=[first]), None), now=ISSUE)
    assert snapshot.q1_forecasts == again.q1_forecasts == [first]
    moment = ISSUE + timedelta(minutes=1)
    entry = _input(moment=moment)
    signal_row = {"input_id": entry["input_id"], "computed_at_utc": utc_text(moment), "status": "Priced"}
    signal = {**signal_row, "signal_id": fingerprint(signal_row)}
    offsets = _forecast("b0_offsets", moment, input_id=entry["input_id"])
    snapshot, _ = append_q1_records(
        ledger, lambda view: (Q1Records(forecasts=[offsets], inputs=[entry], signals=[signal]), None), now=moment)
    assert snapshot.q1_inputs == [entry] and snapshot.q1_signals == [signal]
    assert [row["variant"] for row in snapshot.q1_forecasts] == ["b0", "b0_offsets"]
    assert read_snapshot(ledger, now=ISSUE).q1_inputs == []

    later = moment + timedelta(minutes=1)
    for records, message in (
        (Q1Records(inputs=[_input(revision=3, moment=later)]), "revision"),
        (Q1Records(inputs=[{**_input(revision=2, moment=later), "home_missing": "2+"}]), "does not match its content"),
        (Q1Records(forecasts=[_forecast(moment=later, tipoff_utc=utc_text(later))]), "before tipoff"),
        (Q1Records(forecasts=[_forecast(moment=moment)]), "before tipoff"),
        (Q1Records(forecasts=[_forecast("b1", later)]), "before tipoff"),
        (Q1Records(results=[_result("manual", 30, 25, recorded=later)]), "source"),
        (Q1Records(results=[_result("espn", 30, 25, observed=later + timedelta(seconds=1), recorded=later)]),
         "observed after"),
    ):
        with pytest.raises(ValueError, match=message):
            append_q1_records(ledger, lambda view, records=records: (records, None), now=later)
    orphan_row = {"input_id": "0" * 64, "computed_at_utc": utc_text(later)}
    with pytest.raises(sqlite3.IntegrityError):
        append_q1_records(ledger, lambda view: (Q1Records(signals=[{**orphan_row, "signal_id": fingerprint(orphan_row)}]),
                                                None), now=later)
    with closing(sqlite3.connect(ledger)) as conn:
        triggers = {name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")}
        assert {f"{table}_no_{action}" for table in _Q1_TABLES for action in ("update", "delete")} <= triggers
        for table in ("q1_forecasts", "q1_inputs", "q1_signals"):
            for statement in (f"DELETE FROM {table}", f"UPDATE {table} SET payload = payload"):
                with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                    conn.execute(statement)
                conn.rollback()


def _v42_journal(ledger):
    """The version-3 schema exactly as v4.2 wrote it: Q1 tables without the Q1 model forecasts."""
    settle_results(ledger, observations=[_observation()], now=ISSUE)
    with closing(sqlite3.connect(ledger)) as conn, conn:
        for table in ("q1_model_forecasts", "closing_lines"):
            for action in ("update", "delete"):
                conn.execute(f"DROP TRIGGER {table}_no_{action}")
            conn.execute(f"DROP TABLE {table}")
        conn.execute("PRAGMA user_version = 3")
    first = _forecast()
    with closing(sqlite3.connect(ledger)) as conn, conn:
        conn.execute("INSERT INTO q1_forecasts VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (first["forecast_id"], FIXTURE.game_id, "b0", first["model_version"], utc_text(ISSUE),
                      utc_text(TIP), canonical_json(first)))
    return first


def _ridge(moment=ISSUE, **changes):
    row = {"fixture_id": FIXTURE.game_id, "variant": "ridge", "model_version": "q1-ridge-20261130-0123456789abcdef",
           "generated_at_utc": utc_text(moment), "tipoff_utc": utc_text(TIP), "projected_total_q1": 56.0, **changes}
    return {**row, "forecast_id": fingerprint(row)}


def test_reading_a_v42_journal_never_migrates_it(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    first = _v42_journal(ledger)
    before = ledger.read_bytes()
    snapshot = read_snapshot(ledger, now=ISSUE + timedelta(minutes=5))
    assert snapshot.q1_forecasts == [first] and snapshot.q1_model_forecasts == []
    assert ledger.read_bytes() == before
    with closing(sqlite3.connect(ledger)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone() == (3,)


def test_v42_journal_gains_only_the_q1_model_and_closing_tables_with_a_pre_q1v1_backup(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    first = _v42_journal(ledger)
    backup = migrate_ledger(ledger, backup_dir=tmp_path / "protected")
    assert backup is not None and "_pre_q1v1_" in backup.name
    with closing(sqlite3.connect(backup)) as old, closing(sqlite3.connect(ledger)) as new:
        assert old.execute("PRAGMA user_version").fetchone() == (3,)
        assert new.execute("PRAGMA user_version").fetchone() == (5,)
        old_tables = {name for (name,) in old.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        new_tables = {name for (name,) in new.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert new_tables - old_tables == {"q1_model_forecasts", "closing_lines"}
        for table in sorted(old_tables - {"sqlite_sequence"}):
            query = f"SELECT COUNT(*) FROM {table}"
            assert old.execute(query).fetchone() == new.execute(query).fetchone()
    assert read_snapshot(ledger, now=ISSUE + timedelta(minutes=5)).q1_forecasts == [first]
    assert migrate_ledger(ledger, backup_dir=tmp_path / "protected") is None


def test_q1_model_forecasts_append_once_and_stay_immutable(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    settle_results(ledger, observations=[_observation()], now=ISSUE)
    ridge = _ridge()
    snapshot, _ = append_q1_records(ledger, lambda view: (Q1Records(model_forecasts=[ridge]), None), now=ISSUE)
    again, _ = append_q1_records(ledger, lambda view: (Q1Records(model_forecasts=[ridge]), None), now=ISSUE)
    assert snapshot.q1_model_forecasts == again.q1_model_forecasts == [ridge] and snapshot.q1_forecasts == []
    later = ISSUE + timedelta(minutes=1)
    for row in (_ridge(later, variant="b0"), _ridge(later, tipoff_utc=utc_text(later)), _ridge(ISSUE)):
        with pytest.raises(ValueError, match="before tipoff"):
            append_q1_records(ledger, lambda view, row=row: (Q1Records(model_forecasts=[row]), None), now=later)
    with closing(sqlite3.connect(ledger)) as conn:
        for statement in ("DELETE FROM q1_model_forecasts", "UPDATE q1_model_forecasts SET payload = payload"):
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                conn.execute(statement)
            conn.rollback()


@pytest.mark.parametrize(("sources", "expected"), [
    ((("balldontlie", 30, 25),), ("BALLDONTLIE only", 30, 25)),
    ((("espn", 28, 27),), ("ESPN only", 28, 27)),
    ((("balldontlie", 30, 25), ("espn", 30, 25)), ("Confirmed", 30, 25)),
])
def test_q1_outcome_from_one_or_two_agreeing_sources(tmp_path, sources, expected):
    ledger = tmp_path / "journal.sqlite3"
    _settled(ledger)
    moment = FINAL_SEEN + timedelta(minutes=5)
    snapshot = _append_results(ledger, [_result(source, home, away, recorded=moment)
                                        for source, home, away in sources], moment)
    accepted, conflicts = q1_outcomes(snapshot)
    assert conflicts == []
    row = accepted[FIXTURE.game_id]
    assert (row["q1_status"], row["home_q1"], row["away_q1"], row["total_q1"]) == (*expected, sum(expected[1:]))


def test_q1_disagreement_stays_open_until_a_decision(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    _settled(ledger)
    moment = FINAL_SEEN + timedelta(minutes=5)
    snapshot = _append_results(ledger, [_result("balldontlie", 30, 25, recorded=moment),
                                        _result("espn", 29, 25, recorded=moment)], moment)
    accepted, conflicts = q1_outcomes(snapshot)
    assert accepted == {} and len(conflicts) == 1
    conflict = conflicts[0]
    assert (conflict["balldontlie_home_q1"], conflict["espn_home_q1"]) == (30, 29)
    with pytest.raises(ValueError, match="BALLDONTLIE or ESPN"):
        resolve_q1_conflict(ledger, conflict["conflict_id"], prefer="api", reason="Checked", now=moment)
    with pytest.raises(ValueError, match="stale"):
        resolve_q1_conflict(ledger, "0" * 64, prefer="espn", reason="Checked", now=moment)
    decided = moment + timedelta(minutes=1)
    resolve_q1_conflict(ledger, conflict["conflict_id"], prefer="ESPN", reason="Box score checked", now=decided)
    accepted, conflicts = q1_outcomes(read_snapshot(ledger, now=decided))
    assert conflicts == [] and accepted[FIXTURE.game_id]["q1_status"] == "Resolved (ESPN)"
    assert accepted[FIXTURE.game_id]["home_q1"] == 29
    # The decision applies to that exact pair; a corrected observation reopens the comparison.
    corrected = decided + timedelta(minutes=1)
    _append_results(ledger, [_result("balldontlie", 31, 25, observed=corrected, recorded=corrected)], corrected)
    _, conflicts = q1_outcomes(read_snapshot(ledger, now=corrected))
    assert len(conflicts) == 1 and conflicts[0]["conflict_id"] != conflict["conflict_id"]
    with pytest.raises(ValueError, match="stale"):
        resolve_q1_conflict(ledger, conflict["conflict_id"], prefer="espn", reason="Again", now=corrected)


def test_q1_source_with_a_different_final_is_ignored_and_no_final_means_no_outcome(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    settle_results(ledger, observations=[_observation()], now=ISSUE)
    moment = FINAL_SEEN
    snapshot = _append_results(ledger, [_result("balldontlie", 30, 25, recorded=moment)], moment)
    assert q1_outcomes(snapshot) == ({}, [])
    _settled(ledger)
    later = FINAL_SEEN + timedelta(minutes=5)
    snapshot = _append_results(ledger, [_result("espn", 28, 27, scores=(112, 105), recorded=later)], later)
    accepted, conflicts = q1_outcomes(snapshot)
    assert conflicts == [] and accepted[FIXTURE.game_id]["q1_status"] == "BALLDONTLIE only"
