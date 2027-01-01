import csv
import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

from nba_win_estimator.current_data import GameObservation
from nba_win_estimator.features import Fixture
from nba_win_estimator.forecast_ledger import (
    _JOURNAL_SCHEMA,
    _JOURNAL_TABLES,
    _SCHEMA,
    SCHEMA_VERSION,
    _create,
    _fixture_record,
    append_market_records,
    canonical_json,
    earliest_forecasts,
    fingerprint,
    fixture_key,
    migrate_ledger,
    read_snapshot,
    record_update,
    resolve_result_conflict,
    results_queue,
    settle_results,
    utc_text,
)
from nba_win_estimator.journal_views import (
    QUEUE_COLUMNS,
    RESULT_VIEW_COLUMNS,
    SCHEDULE_CHANGES_FILE,
    write_journal_views,
)

DAY = date(2026, 12, 1)
TIP = datetime(2026, 12, 2, 2, tzinfo=UTC)
ISSUE = TIP - timedelta(hours=5)
MATURE = TIP + timedelta(hours=4)
FIXTURE = Fixture("bdl:123", 2027, DAY, "BOS", "PHI")


def observation(state="scheduled", *, seen=ISSUE, fixture=FIXTURE, tip=TIP, scores=None):
    return GameObservation(fixture, state, tip, seen, "a" * 64, *(scores or (None, None)))


def manual(home=103, away=100, **changes):
    identity = {
        "fixture_id": FIXTURE.game_id,
        "game_date": DAY.isoformat(),
        "home_team_id": "BOS",
        "away_team_id": "PHI",
        "tipoff_utc": utc_text(TIP),
    }
    return {
        **identity, "fixture_key": fixture_key(identity),
        "home_score": home, "away_score": away, **changes,
    }


def forecast(identifier="v3-f1", version="v3", moment=ISSUE, **changes):
    return {
        **{key: manual()[key] for key in ("fixture_id", "game_date", "home_team_id", "away_team_id", "tipoff_utc")},
        "forecast_id": identifier,
        "model_version": version,
        "generated_at_utc": utc_text(moment),
        "p_selected_home": 0.63,
        "projected_margin": 6.0,
        "projected_total": 211.0,
        **changes,
    }


def issue(ledger, rows, moment=ISSUE, shadow=()):
    return record_update(
        ledger, provenance={}, forecasts=rows, observations=(), generated_at=moment,
        model="v3", season=2027, shadow_forecasts=shadow,
    )


def test_v31_migration_backup_and_immutable_payloads(tmp_path):
    ledger = tmp_path / "existing.sqlite3"
    payload = json.dumps(forecast(), indent=4)
    with closing(sqlite3.connect(ledger)) as conn, conn:
        conn.executescript(_SCHEMA)
        conn.execute("INSERT INTO forecasts VALUES (?, ?, ?, ?, ?, ?)",
                     ("v3-f1", FIXTURE.game_id, "v3", utc_text(ISSUE), utc_text(TIP), payload))
        conn.execute("INSERT INTO updates VALUES (?, ?)", (utc_text(ISSUE), '{"original":true}'))
    assert read_snapshot(ledger, now=ISSUE).forecasts == [forecast()]
    backup_path = migrate_ledger(ledger, backup_dir=tmp_path / "protected")
    assert backup_path and backup_path.is_file()
    with closing(sqlite3.connect(backup_path)) as backup, closing(sqlite3.connect(ledger)) as conn:
        assert backup.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert backup.execute("PRAGMA user_version").fetchone() == (0,)
        assert conn.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,)
        for db in (backup, conn):
            assert db.execute("SELECT payload FROM forecasts").fetchone() == (payload,)
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("UPDATE forecasts SET payload = '{}'")
        conn.rollback()
    assert migrate_ledger(ledger, backup_dir=tmp_path / "protected") is None


def test_manual_result_from_known_schedule_is_idempotent_and_api_confirms(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    settle_results(ledger, observations=[observation()], now=ISSUE)
    issue(ledger, [forecast()])
    pending = read_snapshot(ledger, now=MATURE)
    row, = results_queue(pending, now=MATURE)
    assert row["fixture_key"] == manual()["fixture_key"]
    assert (row["fixture_state"], row["result_status"], row["can_report"]) == ("scheduled", "awaiting_result", True)
    manual_report = settle_results(ledger, manual_entries=[manual()], now=MATURE)
    later = MATURE + timedelta(minutes=5)
    repeated = settle_results(ledger, manual_entries=[manual()], now=later)
    assert manual_report.manual_issues == repeated.manual_issues == []
    assert repeated.snapshot.results == manual_report.snapshot.results
    result, = repeated.snapshot.results
    assert (result["result_status"], result["result_source"]) == ("user_reported_final", "manual")
    game, = repeated.games
    assert (game.home_score, game.away_score, game.game_date) == (103, 100, DAY)
    confirmed = settle_results(
        ledger, observations=[observation("final", seen=later, scores=(103, 100))], now=later,
    )
    official, = confirmed.snapshot.results
    assert (official["result_status"], official["result_source"]) == ("api_confirmed", "balldontlie")
    assert confirmed.games == manual_report.games
    assert confirmed.snapshot.forecasts == [forecast()]
    with closing(sqlite3.connect(ledger)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM results").fetchone() == (2,)


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        (manual(home=103.5), "positive whole numbers"),
        (manual(home=0), "positive whole numbers"),
        (manual(home=251), "require an official result"),
        (manual(home=True), "positive whole numbers"),
        (manual(home=100), "cannot be tied"),
        (manual(away=None), "positive whole numbers"),
        (manual(game_date="2026-12-02"), "identity differs"),
        (manual(home_team_id="PHI", away_team_id="BOS"), "identity differs"),
        (manual(fixture_id="bdl:456"), "not in the schedule"),
        (manual(fixture_key="bad"), "identity differs"),
    ],
)
def test_manual_validation_keeps_local_date_roles_and_scores_bound_to_fixture(tmp_path, entry, message):
    ledger = tmp_path / "journal.sqlite3"
    settle_results(ledger, observations=[observation()], now=ISSUE)
    result = settle_results(ledger, manual_entries=[entry], now=MATURE)
    assert not result.games
    assert message in result.manual_issues[0]["message"]


@pytest.mark.parametrize("state", ["scheduled", "in_progress", "postponed", "abandoned", "delayed"])
def test_fresh_unfinished_state_blocks_reports_even_after_nominal_tipoff(tmp_path, state):
    ledger = tmp_path / "journal.sqlite3"
    existing = settle_results(
        ledger, observations=[observation(state, seen=MATURE)], manual_entries=[manual()], now=MATURE,
    )
    off = state in ("postponed", "abandoned")
    assert not existing.games
    assert ("postponed or cancelled" if off else "six hours after") in existing.manual_issues[0]["message"]
    queue, = results_queue(existing.snapshot, now=MATURE)
    assert queue["fixture_state"] == state and not queue["can_report"]
    late = TIP + timedelta(hours=6)
    assert queue["report_opens_utc"] == (None if off else utc_text(late))
    # Six hours after tipoff the same saved score is taken, unless the game is off.
    for moment, accepted in ((late - timedelta(seconds=1), 0), (late, 0 if off else 1), (late + timedelta(hours=1), 0 if off else 1)):
        assert len(settle_results(ledger, manual_entries=[manual()], now=moment).games) == accepted


def test_a_score_typed_before_the_provider_showed_the_game_unfinished_counts_again_after_six_hours(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    settle_results(ledger, observations=[observation()], now=ISSUE)
    assert len(settle_results(ledger, manual_entries=[manual()], now=MATURE).games) == 1  # Not read since tipoff.
    live = observation("in_progress", seen=TIP + timedelta(hours=5))
    waiting = settle_results(ledger, observations=[live], manual_entries=[manual()], now=TIP + timedelta(hours=5))
    assert not waiting.games and not waiting.manual_issues
    assert len(settle_results(ledger, manual_entries=[manual()], now=TIP + timedelta(hours=6)).games) == 1
    assert len(settle_results(ledger, now=TIP + timedelta(hours=7)).games) == 1


def test_unknown_status_does_not_clear_a_known_postponement(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    postponed = observation("postponed", seen=TIP + timedelta(minutes=5))
    ambiguous = replace(postponed, state="unknown", observed_at=MATURE)
    state = settle_results(
        ledger, observations=[postponed, ambiguous], manual_entries=[manual()], now=MATURE,
    )
    assert not state.games
    assert "postponed or cancelled" in state.manual_issues[0]["message"]
    assert state.snapshot.fixtures[0]["fixture_state"] == "unknown"


def test_pregame_and_immature_manual_guard_and_duplicate_rows(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    settle_results(ledger, observations=[observation()], now=ISSUE)
    early = settle_results(ledger, manual_entries=[manual()], now=ISSUE)
    assert "verified past tipoff" in early.manual_issues[0]["message"]
    new = settle_results(ledger, manual_entries=[manual()], now=TIP + timedelta(hours=1))
    assert "three hours" in new.manual_issues[0]["message"]
    duplicates = settle_results(ledger, manual_entries=[manual(), manual(104)], now=MATURE)
    assert not duplicates.games
    assert all("Multiple result entries" in row["message"] for row in duplicates.manual_issues)


def test_api_can_record_real_history_before_any_forecast_and_reject_pre_tip_finals(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    assert not settle_results(ledger, observations=[observation("final", seen=ISSUE, scores=(107, 101))], now=ISSUE).games
    assert not read_snapshot(ledger, now=MATURE).results
    restored = settle_results(
        ledger, observations=[observation("final", seen=MATURE, scores=(107, 101))], now=MATURE,
    )
    assert len(restored.games) == 1
    assert not restored.snapshot.forecasts


def test_kickoff_revision_keeps_disagreement_visible_until_specific_decision(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    settle_results(ledger, observations=[observation()], now=ISSUE)
    issue(ledger, [forecast()])
    settle_results(ledger, manual_entries=[manual()], now=MATURE)
    revised_tip = TIP + timedelta(minutes=10)
    later = MATURE + timedelta(minutes=15)
    disagreement = settle_results(
        ledger, observations=[observation("final", seen=later, tip=revised_tip, scores=(102, 101))],
        manual_entries=[manual()], now=later,
    )
    assert not disagreement.manual_issues
    assert not disagreement.games
    row, = disagreement.snapshot.conflicts
    queue, = results_queue(disagreement.snapshot, now=later)
    assert queue["result_status"] == "conflict" and not queue["can_report"]
    resolve_result_conflict(ledger, row["conflict_id"], prefer="api", reason="Verified official score", now=later)
    official = read_snapshot(ledger, now=later)
    assert not official.conflicts
    [(issued, actual)] = earliest_forecasts(official.forecasts, official.results)
    assert issued == forecast()
    assert actual["tipoff_utc"] == utc_text(revised_tip)
    assert actual["home_score"] == 102
    with pytest.raises(ValueError, match="resolved or stale"):
        resolve_result_conflict(ledger, row["conflict_id"], prefer="manual", reason="Repeat decision", now=later)
    corrected = settle_results(
        ledger, observations=[observation("final", seen=later + timedelta(minutes=10),
                                         tip=revised_tip, scores=(105, 101))],
        now=later + timedelta(minutes=10),
    )
    new_conflict, = corrected.snapshot.conflicts
    assert new_conflict["conflict_id"] != row["conflict_id"]
    assert corrected.snapshot.forecasts == [forecast()]
    with closing(sqlite3.connect(ledger)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM results").fetchone() == (3,)
        assert conn.execute("SELECT COUNT(*) FROM result_resolutions").fetchone() == (1,)


def test_shadow_issuance_and_earliest_selection_require_pre_tipoff_matching_orientation(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    shadow = forecast("candidate-f1", "candidate")
    issue(ledger, [forecast()], shadow=[shadow])
    later = ISSUE + timedelta(minutes=30)
    issue(ledger, [forecast("v3-f2", moment=later)], moment=later)
    with pytest.raises(ValueError, match="pre-tipoff"):
        issue(ledger, [forecast("late", moment=TIP)], moment=TIP)
    settled = settle_results(
        ledger, observations=[observation("final", seen=MATURE, scores=(107, 101))], now=MATURE,
    )
    blocked = [
        forecast("reconstructed", moment=ISSUE - timedelta(days=1), forecast_kind="historical"),
        forecast("wrong-order", moment=ISSUE - timedelta(minutes=1), home_team_id="PHI", away_team_id="BOS"),
        forecast("late", version="late", moment=TIP),
    ]
    pairs = earliest_forecasts([*settled.snapshot.forecasts, *blocked], settled.snapshot.results)
    assert [row["forecast_id"] for row, _ in pairs] == ["candidate-f1", "v3-f1"]


def _v40_journal(ledger):
    """Create the version-1 schema exactly as v4.0 wrote it, with one observation and one forecast."""
    row = _fixture_record(observation())
    with closing(sqlite3.connect(ledger)) as conn, conn:
        _create(conn, _SCHEMA + _JOURNAL_SCHEMA, _JOURNAL_TABLES)
        conn.execute("PRAGMA user_version = 1")
        conn.execute("INSERT INTO updates VALUES (?, ?)", (utc_text(ISSUE), "{}"))
        conn.execute("INSERT INTO forecasts VALUES (?, ?, ?, ?, ?, ?)",
                     ("v3-f1", FIXTURE.game_id, "v3", utc_text(ISSUE), utc_text(TIP), canonical_json(forecast())))
        conn.execute("INSERT INTO fixture_observations VALUES (?, ?, ?, ?)",
                     (fingerprint(row), FIXTURE.game_id, row["source_observed_at_utc"], canonical_json(row)))


def _line(revision=1, line=210.5, moment=ISSUE + timedelta(minutes=1)):
    row = {"fixture_id": FIXTURE.game_id, "revision": revision, "line": line, "recorded_at_utc": utc_text(moment)}
    return {**row, "line_id": fingerprint(row)}


def _signal(line, moment=ISSUE + timedelta(minutes=1)):
    row = {"line_id": line["line_id"], "status": "Priced", "computed_at_utc": utc_text(moment)}
    return {**row, "signal_id": fingerprint(row)}


def test_v40_journal_reads_unchanged_and_migrates_additively_with_a_backup(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    _v40_journal(ledger)
    before = read_snapshot(ledger, now=ISSUE)
    assert before.fixtures and before.forecasts == [forecast()]
    assert before.market_lines == before.market_signals == []
    backup_path = migrate_ledger(ledger, backup_dir=tmp_path / "protected")
    assert backup_path is not None and "_pre_v41_" in backup_path.name
    with closing(sqlite3.connect(backup_path)) as backup, closing(sqlite3.connect(ledger)) as conn:
        assert backup.execute("PRAGMA user_version").fetchone() == (1,)
        assert conn.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,) == (5,)
        for table in sorted(_JOURNAL_TABLES):
            query = f"SELECT COUNT(*) FROM {table}"
            assert backup.execute(query).fetchone() == conn.execute(query).fetchone()
        tables = {name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert {"market_lines", "market_signals", "q1_forecasts", "q1_inputs", "q1_results",
                "q1_model_forecasts"} <= tables
        assert not {"market_lines", "market_signals", "q1_forecasts"} & {
            name for (name,) in backup.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    after = read_snapshot(ledger, now=ISSUE)
    assert (after.forecasts, after.fixtures) == (before.forecasts, before.fixtures)
    assert migrate_ledger(ledger, backup_dir=tmp_path / "protected") is None
    assert len(list((tmp_path / "protected").iterdir())) == 1


def test_market_records_append_in_revision_order_and_stay_immutable(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    settle_results(ledger, observations=[observation()], now=ISSUE)
    moment = ISSUE + timedelta(minutes=1)
    first = _line(moment=moment)
    snapshot, outcome = append_market_records(
        ledger, lambda view: ([first], [_signal(first, moment)], len(view.fixtures)), now=moment)
    assert outcome == 1
    assert snapshot.market_lines == [first] and snapshot.market_signals == [_signal(first, moment)]
    later = moment + timedelta(minutes=1)
    for rows, message in (
        ([_line(revision=3, moment=later)], "revision"),
        ([_line(revision=1, moment=later)], "revision"),
        ([{**_line(revision=2, moment=later), "line": 212.5}], "does not match its content"),
        ([_line(revision=2, moment=moment)], "revision"),
    ):
        with pytest.raises(ValueError, match=message):
            append_market_records(ledger, lambda view, rows=rows: (rows, [], None), now=later)
    orphan = _signal(_line(revision=9, moment=later), later)
    with pytest.raises(sqlite3.IntegrityError):
        append_market_records(ledger, lambda view: ([], [orphan], None), now=later)
    second = _line(revision=2, line=212.0, moment=later)
    snapshot, _ = append_market_records(ledger, lambda view: ([second], [], None), now=later)
    assert [row["revision"] for row in snapshot.market_lines] == [1, 2]
    assert read_snapshot(ledger, now=moment).market_lines == [first]
    with closing(sqlite3.connect(ledger)) as conn:
        for table in ("market_lines", "market_signals"):
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                conn.execute(f"DELETE FROM {table}")
            conn.rollback()


def test_incomplete_market_schema_is_refused(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    settle_results(ledger, observations=[observation()], now=ISSUE)
    with closing(sqlite3.connect(ledger)) as conn, conn:
        conn.execute("DROP TRIGGER market_signals_no_delete")
        conn.execute("DROP TABLE market_signals")
    with pytest.raises(ValueError, match="incomplete"):
        migrate_ledger(ledger)


NEXT_DAY = replace(FIXTURE, game_date=DAY + timedelta(days=4))
NEXT_TIP = TIP + timedelta(days=4)


def _at(hours, state="scheduled", **changes):
    return observation(state, seen=ISSUE + timedelta(hours=hours), **changes)


def _moved(hours, state="scheduled", **changes):
    return _at(hours, state, fixture=NEXT_DAY, tip=NEXT_TIP, **changes)


FINAL = {"scores": (103, 100)}


@pytest.mark.parametrize(("reads", "expected"), [
    # Scheduled, live and final are one status, from the first read on.
    ([_at(0), _at(1), _at(6, "in_progress"), _at(9, "final", **FINAL)], 0),
    # A postponement counts from the first read that shows it, however often the schedule was read again.
    ([_at(0), _at(2, "postponed"), _at(3, "postponed"), _at(30, "postponed")], 2),
    # The new date that follows it is the same change, also after the game was played.
    ([_at(0), _at(2, "postponed"), _moved(30)], 2),
    ([_at(0), _at(2, "postponed"), _moved(30), _moved(110, "final", **FINAL)], 2),
    ([_at(0), _moved(4), _moved(110, "final", **FINAL)], 4),
    # Back on at the old date in between: only the last change counts.
    ([_at(0), _at(1, "postponed"), _at(2), _at(4, "postponed")], 4),
    ([_at(0), _moved(1), _at(2), _moved(4)], 4),
    # An unknown state proves nothing: the game may still be on.
    ([_at(0), _at(1, "postponed"), _at(2, "unknown"), _at(4, "postponed")], 4),
])
def test_the_journal_gives_the_first_read_of_the_present_status(tmp_path, reads, expected):
    ledger = tmp_path / "journal.sqlite3"
    for read in reads:
        settle_results(ledger, observations=[read], now=read.observed_at)
    snapshot = read_snapshot(ledger, now=ISSUE + timedelta(days=9))
    assert snapshot.status_first_seen == {FIXTURE.game_id: utc_text(ISSUE + timedelta(hours=expected))}
    # A read of the past knows only what the journal held then.
    assert read_snapshot(ledger, now=ISSUE).status_first_seen == {FIXTURE.game_id: utc_text(ISSUE)}


def test_a_game_known_only_from_an_old_forecast_was_first_seen_when_that_was_issued(tmp_path):
    ledger = tmp_path / "existing.sqlite3"
    with closing(sqlite3.connect(ledger)) as conn, conn:
        conn.executescript(_SCHEMA)
        conn.execute("INSERT INTO forecasts VALUES (?, ?, ?, ?, ?, ?)",
                     ("v3-f1", FIXTURE.game_id, "v3", utc_text(ISSUE), utc_text(TIP), json.dumps(forecast())))
    assert read_snapshot(ledger, now=MATURE).status_first_seen == {FIXTURE.game_id: utc_text(ISSUE)}
    for read, expected in ((_at(1), 0), (_at(3, "postponed"), 3)):
        settle_results(ledger, observations=[read], now=read.observed_at)
        assert read_snapshot(ledger, now=MATURE).status_first_seen == {
            FIXTURE.game_id: utc_text(ISSUE + timedelta(hours=expected))}


@pytest.mark.parametrize(("reads", "expected"), [
    ([_at(0), _at(1), _at(9, "final", **FINAL)], {}),
    ([_at(0), _at(2, "postponed"), _at(3, "postponed")], {DAY: 2}),
    # A second postponement, of the new date, does not touch the time at which the first evening was off.
    ([_at(0), _at(2, "postponed"), _moved(30), _moved(90, "postponed")], {DAY: 2, NEXT_DAY.game_date: 90}),
    ([_at(0), _moved(4), _moved(110, "final", **FINAL)], {DAY: 4}),
    # Back on the old date: it has not left it. Off once more: from that read on.
    ([_at(0), _at(1, "postponed"), _at(2)], {}),
    ([_at(0), _at(1, "postponed"), _at(2), _at(4, "postponed")], {DAY: 4}),
    ([_at(0), _moved(1), _at(2)], {NEXT_DAY.game_date: 2}),
    # An unknown state proves nothing, and a game first seen as postponed was never planned.
    ([_at(0), _at(1, "unknown")], {}), ([_at(0, "postponed")], {})])
def test_the_journal_gives_the_time_a_game_left_each_of_its_dates(tmp_path, reads, expected):
    ledger = tmp_path / "journal.sqlite3"
    for read in reads:
        settle_results(ledger, observations=[read], now=read.observed_at)
    now = ISSUE + timedelta(days=9)
    snapshot = read_snapshot(ledger, now=now)
    times = {(FIXTURE.game_id, day.isoformat()): utc_text(ISSUE + timedelta(hours=hours)) for day, hours in expected.items()}
    assert snapshot.dates_left == times
    assert read_snapshot(ledger, now=ISSUE).dates_left == {}  # A read of the past knows only what was known then.
    write_journal_views(tmp_path, snapshot, now, [])
    with (tmp_path / SCHEDULE_CHANGES_FILE).open(encoding="utf-8", newline="") as stream:
        assert [tuple(row) for row in csv.reader(stream)] == [
            ("fixture_id", "game_date", "left_first_seen_utc"), *((*key, seen) for key, seen in sorted(times.items()))]


def test_a_final_on_another_date_shows_the_change_without_a_stored_read_of_the_schedule(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    settle_results(ledger, observations=[_moved(110, "final", **FINAL)], now=ISSUE + timedelta(hours=110))
    with closing(sqlite3.connect(ledger)) as conn, conn:
        conn.execute("INSERT INTO forecasts VALUES (?, ?, ?, ?, ?, ?)",
                     ("v3-f1", FIXTURE.game_id, "v3", utc_text(ISSUE), utc_text(TIP), json.dumps(forecast())))
        for (trigger,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'fixture_observations'").fetchall():
            conn.execute(f"DROP TRIGGER {trigger}")  # Only here: the journal itself is append-only.
        conn.execute("DELETE FROM fixture_observations")
    snapshot = read_snapshot(ledger, now=ISSUE + timedelta(days=9))
    assert snapshot.dates_left == {(FIXTURE.game_id, DAY.isoformat()): utc_text(ISSUE + timedelta(hours=110))}
    assert snapshot.status_first_seen == {FIXTURE.game_id: utc_text(ISSUE + timedelta(hours=110))}


def test_the_results_queue_ends_with_the_first_read_and_the_opening_time(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    played = replace(FIXTURE, game_id="bdl:124", home_team_id="NYK", away_team_id="LAL")
    for reads in ([_at(0), _at(0, fixture=played)], [_at(2, "postponed")],
                  [_at(9, "postponed"), _at(9, "final", fixture=played, **FINAL)]):
        settle_results(ledger, observations=reads, now=reads[0].observed_at)
    now = ISSUE + timedelta(hours=10)
    snapshot = read_snapshot(ledger, now=now)
    write_journal_views(tmp_path, snapshot, now, [])
    with (tmp_path / "results_queue.csv").open(encoding="utf-8", newline="") as stream:
        header, *rows = csv.reader(stream)
    assert header == [*QUEUE_COLUMNS, "actual_home_score", "actual_away_score", "result_source", "status_first_seen_utc",
                      "report_opens_utc"]
    assert tuple(header) == RESULT_VIEW_COLUMNS
    assert {row[0]: row[-2] for row in rows} == {
        "bdl:123": utc_text(ISSUE + timedelta(hours=2)), "bdl:124": utc_text(ISSUE)}
    assert not any("status_first_seen_utc" in row for row in (*snapshot.fixtures, *snapshot.results))
