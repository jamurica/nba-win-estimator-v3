from dataclasses import replace
from datetime import date

import pytest

from nba_win_estimator.data import Game
from nba_win_estimator.elo_history import (
    ELO_DAILY_COLUMNS,
    ELO_GAME_COLUMNS,
    build_elo_history,
)
from nba_win_estimator.features import (
    EloConfig,
    Fixture,
    build_features,
    build_fixture_features,
)
from nba_win_estimator.teams import TEAM_IDS


def game(identifier, day, home, away, home_score=111, away_score=103, season=2027):
    return Game(identifier, season, date.fromisoformat(day), home, away, home_score, away_score)


def indexed(rows):
    return {(row["game_date"], row["team_id"]): row for row in rows}


def test_daily_history_includes_nonplayers_off_days_and_the_exact_shared_replay():
    games = [
        game("bdl:3", "2026-11-28", "CHI", "BOS"),
        game("bdl:1", "2026-11-25", "BOS", "PHI"),
        game("bdl:2", "2026-11-25", "LAL", "BOS", 100, 107),
    ]
    provenance = {
        "as_of_utc": "2026-11-29T02:05:00+00:00",
        "source_version": "test-version",
        "result_sources": {"bdl:1": {
            "result_source": "manual", "result_id": "result-1", "snapshot_sha256": "a" * 64,
        }},
    }
    replay = build_elo_history(games, through=date(2026, 11, 29), provenance=provenance)
    day_team = indexed(replay.daily)
    assert len(replay.daily) == 5 * len(TEAM_IDS)
    assert set(replay.daily[0]) == set(ELO_DAILY_COLUMNS)
    assert set(replay.games[0]) == set(ELO_GAME_COLUMNS)
    assert replay.metadata["team_count"] == 30
    assert replay.metadata["last_league_date"] == "2026-11-29"
    first = day_team["2026-11-25", "BOS"]
    assert first["games_on_date"] == 2 and first["games_played_after"] == 2
    assert first["elo_before"] == 1500
    assert first["elo_change"] == pytest.approx(
        replay.games[0]["elo_home_change"] + replay.games[1]["elo_away_change"]
    )
    assert first["win_pct_last_5_after"] == 1
    assert day_team["2026-11-25", "DEN"]["elo_after"] == 1500
    assert day_team["2026-11-26", "BOS"]["elo_after"] == first["elo_after"]
    assert day_team["2026-11-26", "BOS"]["games_on_date"] == 0
    assert replay.games[0]["result_source"] == "manual"
    for origin, audit in zip(build_features(games), replay.games, strict=True):
        assert origin.game.game_id == audit["fixture_id"]
        assert origin.features["home_elo"] == audit["elo_home_before"]
        assert origin.features["away_elo"] == audit["elo_away_before"]
        assert origin.elo_home_win_probability == audit["p_elo"]
    assert build_elo_history(list(reversed(games)), through=date(2026, 11, 29), provenance=provenance) == replay


def test_season_carryover_is_identified_separately_and_corrections_change_only_replay():
    old = game("bdl:1", "2025-06-22", "OKC", "IND", season=2025)
    new = game("bdl:2", "2025-10-21", "OKC", "HOU", season=2026)
    baseline = build_elo_history([old, new])
    corrected = build_elo_history([replace(old, home_score=103, away_score=111), new])
    old_close = indexed(baseline.daily)["2025-06-22", "OKC"]["elo_after"]
    opening = indexed(baseline.daily)["2025-10-21", "OKC"]
    assert opening["elo_before"] == 1500 + EloConfig().season_carryover * (old_close - 1500)
    assert opening["season_reset_change"] == opening["elo_before"] - old_close
    assert opening["games_played_before"] == 0
    assert corrected.games[0]["elo_home_before"] == baseline.games[0]["elo_home_before"]
    assert corrected.games[1]["elo_home_before"] < baseline.games[1]["elo_home_before"]
    assert corrected.metadata["data_sha256"] != baseline.metadata["data_sha256"]


def test_experiment_rating_hook_is_date_exclusive():
    games = [
        game("bdl:1", "2026-11-25", "BOS", "PHI"),
        game("bdl:2", "2026-11-25", "CHI", "BOS"),
        game("bdl:3", "2026-11-26", "BOS", "DEN"),
    ]
    baseline = build_features(games)
    doubled = build_features(games, rating_multiplier=lambda _game, _probability: 2)
    assert doubled[:2] == baseline[:2]
    assert doubled[-1].features["home_elo"] == pytest.approx(
        1500 + 2 * (baseline[-1].features["home_elo"] - 1500)
    )


def test_opening_day_without_a_final_matches_the_pregame_rating():
    history = [game("bdl:1", "2025-06-22", "OKC", "IND", season=2025)]
    opening = date(2025, 10, 21)
    replay = build_elo_history(history, through=opening, season_openings={opening: 2026})
    fixture = Fixture("bdl:2", 2026, opening, "OKC", "HOU")
    expected, = build_fixture_features(history, [fixture])
    team = indexed(replay.daily)[opening.isoformat(), "OKC"]
    assert team["elo_before"] == team["elo_after"] == expected.features["home_elo"]
    assert team["season_reset_change"] != 0 and team["games_played_before"] == 0
