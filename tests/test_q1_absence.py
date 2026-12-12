from datetime import date, timedelta

import pytest

from nba_win_estimator.data import Game
from nba_win_estimator.q1_absence import (
    CoreIndex,
    absence_diagnostics,
    absence_features,
    build_absences,
    core_rows,
    latest_core_rows,
)
from nba_win_estimator.q1_data import PlayerLine, TeamPlayers

START = date(2025, 10, 21)


def _box(game_id, day, team, minutes, *, season=2026, points=None):
    lines = tuple(PlayerLine(athlete, f"Player {athlete}", played or None, False,
                             None if not played else (points or {}).get(athlete, 2))
                  for athlete, played in sorted(minutes.items()))
    return TeamPlayers(game_id, day, season, team, "home", lines)


def _rotation(**overrides):
    base = {"p1": 36.0, "p2": 34.0, "p3": 32.0, "p4": 30.0, "p5": 28.0, "p6": 20.0, "p7": 12.0}
    return base | overrides


def _season(team="BOS", games=12, *, season=2026, start=START, rotation=None, prefix="g"):
    def minutes(index):
        if rotation is None:
            return _rotation()
        return rotation(index) if callable(rotation) else rotation

    return {(f"{prefix}{index}", team): _box(f"{prefix}{index}", start + timedelta(days=2 * index), team,
                                             minutes(index), season=season)
            for index in range(games)}


def test_core_is_top_five_minutes_over_last_ten_earlier_games():
    boxes = _season(rotation=lambda index: _rotation(p6=48.0) if index < 2 else _rotation())
    index = CoreIndex(boxes)
    core = index.core("BOS", 2026, START + timedelta(days=24))
    assert [player.athlete_id for player in core.players] == ["p1", "p2", "p3", "p4", "p5"]
    assert core.window_games == 10 and core.source == "current"
    assert core.window_start == START + timedelta(days=4) and core.window_end == START + timedelta(days=22)
    early = {player.athlete_id for player in index.core("BOS", 2026, START + timedelta(days=12)).players}
    assert "p6" in early and "p5" not in early


def test_same_day_and_later_games_do_not_change_the_core():
    boxes = _season(games=8)
    cutoff = START + timedelta(days=16)
    before = CoreIndex(boxes).core("BOS", 2026, cutoff)
    later = boxes | _season(games=4, start=cutoff, prefix="late", rotation=_rotation(p7=60.0, p6=58.0))
    after = CoreIndex(later).core("BOS", 2026, cutoff)
    assert after == before


def test_early_season_fills_the_window_from_the_previous_season():
    prior = _season(games=15, season=2025, start=date(2025, 1, 1), prefix="old",
                    rotation=_rotation(p7=40.0, p5=5.0))
    current = _season(games=2, prefix="new")
    index = CoreIndex(prior | current)
    core = index.core("BOS", 2026, START + timedelta(days=5))
    assert core.source == "mixed_prior" and core.window_games == 10
    assert core.window_start.year == 2025 and core.window_end == START + timedelta(days=2)
    assert "p7" in {player.athlete_id for player in core.players}
    opener = index.core("BOS", 2026, START)
    assert opener.source == "prior_only" and opener.window_games == 10
    assert CoreIndex(current).core("BOS", 2026, START + timedelta(days=5)).source == "current_short"


def test_player_last_seen_with_another_team_is_skipped():
    boxes = _season(games=10)
    moved = _box("trade", START + timedelta(days=21), "NYK", {"p1": 30.0})
    index = CoreIndex(boxes | {("trade", "NYK"): moved})
    core = index.core("BOS", 2026, START + timedelta(days=22))
    assert core.skipped_moved == ("p1",)
    assert [player.athlete_id for player in core.players] == ["p2", "p3", "p4", "p5", "p6"]
    assert "p1" in {player.athlete_id for player in index.core("BOS", 2026, START + timedelta(days=21)).players}


def _game(day, game_id="target"):
    return Game(game_id, 2026, day, "BOS", "NYK", 100, 90)


def test_missing_bucket_top_two_flag_and_minute_share():
    boxes = _season(games=10)
    day = START + timedelta(days=30)
    target = _box("target", day, "BOS", _rotation(p1=0.0, p3=0.0))
    absences, _ = build_absences([_game(day)], boxes | {("target", "BOS"): target})
    record = absences[("target", "home")]
    assert record.missing == ("p1", "p3") and record.bucket == 2 and record.top2_missing == 1
    total = 10 * sum(_rotation().values())
    assert record.missing_share == pytest.approx(10 * (36.0 + 32.0) / total)
    three = _box("target", day, "BOS", _rotation(p3=0.0, p4=0.0, p5=0.0))
    record = build_absences([_game(day)], boxes | {("target", "BOS"): three})[0][("target", "home")]
    assert (record.missing_core, record.bucket, record.top2_missing) == (3, 2, 0)


def test_missing_target_box_is_unknown_not_zero():
    day = START + timedelta(days=30)
    absences, _ = build_absences([_game(day)], _season(games=10))
    record = absences[("target", "home")]
    assert not record.known and record.bucket is None and record.missing_share is None
    assert absence_features(absences, "target")["home_missing_bucket"] is None
    assert absences[("target", "away")].core.source == "none"


def test_features_ignore_target_box_values_beyond_participation():
    boxes = _season(games=10)
    day = START + timedelta(days=30)
    quiet = _box("target", day, "BOS", _rotation(p2=0.0), points={"p1": 2})
    loud = _box("target", day, "BOS", _rotation(p2=0.0, p1=48.0, p6=1.0), points={"p1": 50, "p6": 30})
    first = absence_features(build_absences([_game(day)], boxes | {("target", "BOS"): quiet})[0], "target")
    second = absence_features(build_absences([_game(day)], boxes | {("target", "BOS"): loud})[0], "target")
    assert first == second and first["home_missing_core"] == 1


def test_exports_and_diagnostics_list_core_players_by_team_and_date():
    boxes = _season(games=10)
    day = START + timedelta(days=30)
    target = _box("target", day, "BOS", _rotation(p5=0.0))
    absences, index = build_absences([_game(day)], boxes | {("target", "BOS"): target})
    rows = core_rows([_game(day)], absences)
    assert [(row["rank"], row["athlete_id"], row["played_in_target"]) for row in rows][-1] == (5, "p5", 0)
    latest = latest_core_rows(index, ["BOS"], 2026, day + timedelta(days=1))
    assert latest[0]["played_in_target"] == "" and latest[0]["window_end"] == day.isoformat()
    report = absence_diagnostics([_game(day)], absences, index)
    assert report["buckets_regular_non_neutral"]["2026"] == {"0": 0, "1": 1, "2+": 0, "unknown": 1}
