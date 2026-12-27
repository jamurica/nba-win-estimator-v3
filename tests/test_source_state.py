from datetime import date

import pytest

from nba_win_estimator import source_state
from nba_win_estimator.balldontlie import GameSnapshot
from nba_win_estimator.data import DataValidationError
from nba_win_estimator.source_state import current_season, merge_windows

DAY = date(2026, 12, 1)


def _snapshot(tmp_path, moment, rows):
    return GameSnapshot(tmp_path / "games.json", tmp_path / f"{moment[:13]}.json", tuple(rows), {
        "sha256": "d" * 64,
        "extraction_completed_at_utc": moment,
        "request_parameters": {"seasons[]": [2026], "start_date": "2026-11-30", "end_date": "2026-12-02"},
    })


def _game(state, home=110, away=104):
    return {
        "id": 123,
        "date": DAY.isoformat(),
        "season": 2026,
        "postseason": False,
        "postponed": state == "postponed",
        "status_state": state,
        "datetime": "2026-12-02T01:00:00+00:00",
        "home_team": {"id": 2, "abbreviation": "BOS"},
        "visitor_team": {"id": 23, "abbreviation": "PHI"},
        "home_team_score": home,
        "visitor_team_score": away,
    }


@pytest.mark.parametrize("state", ["scheduled", "in_progress", "final"])
def test_additive_snapshot_prevents_active_fixture_from_disappearing(tmp_path, state):
    prior = _snapshot(tmp_path, "2026-12-02T12:00:00+00:00", [_game(state)])
    refresh = _snapshot(tmp_path, "2026-12-02T13:00:00+00:00", [])
    with pytest.raises(DataValidationError, match="bdl:123 is absent"):
        merge_windows([prior, refresh], 2027)


def test_snapshot_recognizes_official_correction_and_rejects_retraction(tmp_path):
    prior = _snapshot(tmp_path, "2026-12-02T12:00:00+00:00", [_game("final")])
    corrected = _snapshot(tmp_path, "2026-12-02T13:00:00+00:00", [_game("final", home=111)])
    retracted = _snapshot(tmp_path, "2026-12-02T14:00:00+00:00", [_game("in_progress")])
    actual, = merge_windows([prior, corrected], 2027)
    assert actual.completed_game().home_score == 111
    with pytest.raises(DataValidationError, match="changed fixture identity or final status"):
        merge_windows([prior, corrected, retracted], 2027)


def test_the_running_season_keeps_each_problem_with_its_game(tmp_path):
    def read(hour, *rows):
        return _snapshot(tmp_path, f"2026-12-02T{hour}:00:00+00:00", rows)

    good, other = _game("final"), {**_game("final"), "id": 124, "home_team": {"id": 1, "abbreviation": "ATL"},
                                   "visitor_team": {"id": 3, "abbreviation": "BKN"}}
    season = current_season([read(12, good, other), read(13, other)])
    assert [row.fixture.game_id for row in season.rows] == ["bdl:124"]  # The journal judges the missing one.
    assert season.newest_window(DAY).observed_at.hour == 13 and season.newest_window(date(2026, 12, 9)) is None

    season = current_season([read(12, good, other), read(13, _game("in_progress"), other)])
    assert {row.fixture.game_id: row.state for row in season.rows} == {"bdl:123": "in_progress", "bdl:124": "final"}

    broken = {**good, "home_team": {"id": 1, "abbreviation": "BOS"}}
    season = current_season([read(12, good, other), read(13, broken, other)])
    assert [row.fixture.game_id for row in season.rows] == ["bdl:124"]
    assert season.unreadable["bdl:123"].name == "PHI @ BOS (2026-12-01)" and season.unreadable["bdl:123"].reason
    assert not current_season([read(12, broken, other), read(13, good, other)]).unreadable  # Readable again.

    # Every row unreadable is a change of the provider's format, not one odd game.
    with pytest.raises(DataValidationError, match="None of the 3 listed games could be read"):
        current_season([read(12, *({**good, "id": number, "season": None} for number in (1, 2, 3)))])


def test_invalid_forced_window_is_discarded_before_touching_the_live_cache(tmp_path, monkeypatch):
    cache = tmp_path / source_state.SOURCE_CACHE
    cache.mkdir(parents=True)
    original = cache / "original.json"
    original.write_bytes(b"checked history")
    prior = _snapshot(cache, "2026-12-02T12:00:00+00:00", [_game("final")])

    def download(stage, season, start, end, *, force):
        assert stage.parent == cache and force
        snapshot = _snapshot(stage, "2026-12-02T13:00:00+00:00", [])
        snapshot.path.write_bytes(b"incomplete replacement")
        return snapshot

    def verify(snapshots, day):
        assert day == DAY
        merge_windows(snapshots, 2027)
        pytest.fail("A replacement missing a known final must be rejected")

    monkeypatch.setattr(source_state, "_download", download)
    monkeypatch.setattr(source_state, "verify_catalogue", verify)
    with pytest.raises(DataValidationError, match="bdl:123 is absent"):
        source_state.force_catalogue(tmp_path, [prior], [(2027, DAY, DAY)], DAY)
    assert list(cache.iterdir()) == [original]
    assert original.read_bytes() == b"checked history"
