"""The file of the Matchups page and my player lines: append-only, refused after tipoff, void when nobody played."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest

from nba_win_estimator import matchups_lines, matchups_store
from nba_win_estimator.matchups_store import GAME, LINE, RESULT, Change

NOW = datetime(2027, 1, 10, 18, tzinfo=UTC)
TIPOFF = NOW + timedelta(hours=6)
GAME_ROW = {"fixture_id": "bdl:1", "game_date": "2027-01-10", "home_team_id": "BOS", "away_team_id": "NYK",
            "tipoff_utc": TIPOFF.isoformat()}
KEY = matchups_store.game_key(GAME_ROW)
PLAYER = {"athlete_id": "7", "athlete_name": "Player Seven"}


def body(mean: float = 20.0) -> dict:
    forecast = {"minutes": 30.0, "statistics": {t: {"mean": mean, "sd": 5.0} for t in ("PTS", "REB", "AST", "3PM", "STOCKS")}}
    return {**GAME_ROW, "teams": {"home": {"team": "BOS", "players": [{**PLAYER, "forecast": forecast}]},
                                  "away": {"team": "NYK", "players": []}}}


def played(**players) -> dict:
    return {"game_date": "2027-01-10", "players": players}


def path_of(tmp_path):
    return matchups_store.store_path(tmp_path)


def test_revisions_are_added_and_never_changed(tmp_path):
    path = path_of(tmp_path)
    assert matchups_store.read(path, GAME) == ()
    assert len(matchups_store.save(path, [Change(GAME, KEY, {"a": 1})], now=NOW)) == 1
    assert matchups_store.save(path, [Change(GAME, KEY, {"a": 1}, 1)], now=NOW) == ()  # Nothing new, nothing saved.
    matchups_store.save(path, [Change(GAME, KEY, {"a": 2}, 1)], now=NOW + timedelta(minutes=1))
    assert [(e.revision, e.body["a"]) for e in matchups_store.read(path, GAME, [KEY])] == [(1, 1), (2, 2)]
    with pytest.raises(matchups_store.Changed):
        matchups_store.save(path, [Change(GAME, KEY, {"a": 3}, 1)], now=NOW)
    with closing(sqlite3.connect(path)) as connection:
        for statement in ("UPDATE entries SET body = '{}'", "DELETE FROM entries"):
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                connection.execute(statement)


def test_one_bad_change_saves_nothing(tmp_path):
    path = path_of(tmp_path)
    with pytest.raises(matchups_store.Changed):
        matchups_store.save(path, [Change(GAME, "x", {"a": 1}), Change(GAME, "y", {"a": 1}, 4)], now=NOW)
    assert matchups_store.read(path, GAME) == ()


def test_a_newer_file_is_refused(tmp_path):
    path = path_of(tmp_path)
    matchups_store.save(path, [Change(GAME, KEY, {})], now=NOW)
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA user_version = 2")
    with pytest.raises(matchups_store.MatchupsError, match="newer version"):
        matchups_store.read(path, GAME)


def test_the_last_forecast_before_tipoff_counts(tmp_path):
    path = path_of(tmp_path)
    matchups_store.save(path, [Change(GAME, KEY, {"a": 1})], now=NOW)
    matchups_store.save(path, [Change(GAME, KEY, {"a": 2}, 1)], now=TIPOFF + timedelta(minutes=1))
    assert matchups_store.before(matchups_store.read(path, GAME), {KEY: TIPOFF})[KEY].body == {"a": 1}


def test_a_line_is_entered_corrected_and_closed(tmp_path):
    path = path_of(tmp_path)
    matchups_store.save(path, [Change(GAME, KEY, body())], now=NOW - timedelta(hours=1))
    matchups_lines.enter(tmp_path, GAME_ROW, PLAYER, "PTS", 21.5, 1.9, None, now=NOW)
    matchups_lines.enter(tmp_path, GAME_ROW, PLAYER, "PTS", 22.5, 1.9, 1.85, now=NOW + timedelta(minutes=5))
    row, = matchups_lines.read_table(tmp_path)
    assert (row["line"], row["odds_under"], row["forecast"], row["real"], row["pair"]) == (22.5, 1.85, 20.0, "Waiting", False)
    assert len(matchups_store.read(path, LINE)) == 2 and row["typed_at"] == NOW + timedelta(minutes=5)
    with pytest.raises(matchups_lines.LineError, match="from tipoff"):
        matchups_lines.close(tmp_path, row["key"], 23.5, now=NOW)
    matchups_lines.close(tmp_path, row["key"], 23.5, now=TIPOFF + timedelta(hours=3))
    matchups_store.save(path, [Change(RESULT, KEY, played(**{"7": [31.0, 25.0, 4.0, 3.0, 2.0, 1.0]}))],
                        now=TIPOFF + timedelta(hours=9))
    row, = matchups_lines.read_table(tmp_path)
    assert (row["closing"], row["real"], row["pair"]) == (23.5, 25.0, True)
    assert row["typed_at"] == NOW + timedelta(minutes=5)  # The closing line does not move that moment.
    assert set(row).isdisjoint({"grade", "tier", "ev", "p_over", "side"})


def test_a_player_who_did_not_play_is_void(tmp_path):
    path = path_of(tmp_path)
    matchups_store.save(path, [Change(GAME, KEY, body())], now=NOW - timedelta(hours=1))
    matchups_lines.enter(tmp_path, GAME_ROW, PLAYER, "REB", 5.5, None, None, now=NOW)
    key = matchups_lines.line_key(GAME_ROW, "7", "REB")
    matchups_lines.close(tmp_path, key, 5.5, now=TIPOFF + timedelta(hours=1))
    matchups_store.save(path, [Change(RESULT, KEY, played(**{"8": [30.0, 1.0, 1.0, 1.0, 1.0, 1.0]}))], now=TIPOFF)
    row, = matchups_lines.read_table(tmp_path)
    assert row["real"] == matchups_lines.VOID and not row["pair"]


def test_a_forecast_saved_after_the_line_forms_no_pair(tmp_path):
    path = path_of(tmp_path)
    matchups_lines.enter(tmp_path, GAME_ROW, PLAYER, "PTS", 21.5, None, None, now=NOW)
    matchups_store.save(path, [Change(GAME, KEY, body())], now=NOW + timedelta(hours=1))
    matchups_lines.close(tmp_path, matchups_lines.line_key(GAME_ROW, "7", "PTS"), 22.5, now=TIPOFF + timedelta(hours=1))
    matchups_store.save(path, [Change(RESULT, KEY, played(**{"7": [30.0, 1.0, 1.0, 1.0, 1.0, 1.0]}))], now=TIPOFF)
    row, = matchups_lines.read_table(tmp_path)
    assert row["forecast"] == 20.0 and not row["pair"]


@pytest.mark.parametrize("line, over, under, text", [
    (None, None, None, "Enter the line"), (21.3, None, None, "whole or half"), (0, None, None, "above 0"),
    (21.5, 1.0, None, "over odds"), (21.5, 1.9, 0.5, "under odds")])
def test_wrong_values_are_refused(tmp_path, line, over, under, text):
    with pytest.raises(matchups_lines.LineError, match=text):
        matchups_lines.enter(tmp_path, GAME_ROW, PLAYER, "PTS", line, over, under, now=NOW)
    assert not path_of(tmp_path).exists()


def test_nothing_is_entered_after_tipoff_and_a_line_can_be_withdrawn_before(tmp_path):
    with pytest.raises(matchups_lines.LineError, match="has started"):
        matchups_lines.enter(tmp_path, GAME_ROW, PLAYER, "PTS", 21.5, None, None, now=TIPOFF)
    matchups_lines.enter(tmp_path, GAME_ROW, PLAYER, "PTS", 21.5, None, None, now=NOW)
    key = matchups_lines.line_key(GAME_ROW, "7", "PTS")
    with pytest.raises(matchups_lines.LineError, match="has started"):
        matchups_lines.withdraw(tmp_path, key, now=TIPOFF)
    matchups_lines.withdraw(tmp_path, key, now=NOW + timedelta(hours=1))
    assert matchups_lines.read_table(tmp_path) == [] and len(matchups_store.read(path_of(tmp_path), LINE)) == 2
    with pytest.raises(matchups_lines.LineError, match="not saved"):
        matchups_lines.close(tmp_path, key, 21.5, now=TIPOFF + timedelta(hours=1))


def test_the_backup_is_a_checked_copy(tmp_path):
    path = path_of(tmp_path)
    matchups_store.save(path, [Change(GAME, KEY, body())], now=NOW)
    matchups_store.backup(path, tmp_path / "copy" / "file.sqlite3")
    assert matchups_store.read(tmp_path / "copy" / "file.sqlite3", GAME) == matchups_store.read(path, GAME)


def test_keys_and_newest_revisions_are_read_without_the_rest(tmp_path):
    path = path_of(tmp_path)
    assert matchups_store.read_keys(path, GAME) == set() and matchups_store.read_latest(path, GAME, [KEY]) == {}
    matchups_store.save(path, [Change(GAME, KEY, {"a": 1}), Change(GAME, "other", {"b": 1})], now=NOW)
    matchups_store.save(path, [Change(GAME, KEY, {"a": 2}, 1)], now=NOW)
    assert matchups_store.read_keys(path, GAME) == {KEY, "other"} and matchups_store.read_keys(path, LINE) == set()
    found = matchups_store.read_latest(path, GAME, [KEY, "missing"])
    assert {key: (entry.revision, entry.body) for key, entry in found.items()} == {KEY: (2, {"a": 2})}


def test_a_game_played_on_another_date_is_named_and_forms_no_pair(tmp_path):
    path = path_of(tmp_path)
    matchups_lines.enter(tmp_path, GAME_ROW, PLAYER, "PTS", 21.5, None, None, now=NOW)
    moved = matchups_store.game_key({**GAME_ROW, "game_date": "2027-03-30"})
    matchups_store.save(path, [Change(RESULT, moved, played(**{"7": [30.0, 1.0, 1.0, 1.0, 1.0, 1.0]}))], now=TIPOFF)
    row, = matchups_lines.read_table(tmp_path)
    assert row["real"] == matchups_lines.MOVED and not row["pair"]


def test_a_line_follows_the_tipoff_its_game_has_now(tmp_path):
    path, later = path_of(tmp_path), TIPOFF + timedelta(hours=2)
    matchups_lines.enter(tmp_path, GAME_ROW, PLAYER, "PTS", 21.5, None, None, now=NOW)
    matchups_store.save(path, [Change(GAME, KEY, {**body(), "tipoff_utc": later.isoformat()})], now=NOW)
    key = matchups_lines.line_key(GAME_ROW, "7", "PTS")
    with pytest.raises(matchups_lines.LineError, match="from tipoff"):
        matchups_lines.close(tmp_path, key, 22.5, now=TIPOFF + timedelta(minutes=30))
    matchups_lines.withdraw(tmp_path, key, now=TIPOFF + timedelta(minutes=30))
    assert matchups_lines.read_table(tmp_path) == []
