from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

from nba_win_estimator.data import Game
from nba_win_estimator.features import Fixture, build_features
from nba_win_estimator.v40_data import BoxScore, TeamGamePair
from nba_win_estimator.v40_features import (
    V40_FEATURES,
    build_fixture_rows,
    build_matrix,
)


def _game(index, *, season=2026, offset=None, home=110, away=106, neutral=False):
    day = date(season - 1, 11, 1) + timedelta(days=index if offset is None else offset)
    return Game(f"verified:{season}:{index}", season, day, "GSW", "BOS", home, away, neutral)


def _fixture(game):
    return Fixture(game.game_id, game.season_end_year, game.game_date, game.home_team_id, game.away_team_id)


def _box(game):
    common = (40, 90, 10, 30, 20, 24, 11, 30, 10, 2, 12)
    return TeamGamePair(
        game.game_id, game.game_date, BoxScore(game.home_team_id, game.home_score, *common),
        BoxScore(game.away_team_id, game.away_score, *common), 53, "espn_period_and_linescores", "1111",
        datetime.combine(game.game_date, datetime.min.time(), tzinfo=UTC), "a" * 64, "b" * 64,
    )


def test_historical_and_fixture_rows_share_strict_day_cutoff_and_preserve_elo():
    games = [_game(0), _game(1), _game(2), _game(3), _game(4, offset=3), _game(5)]
    boxes = {game.game_id: _box(game) for game in games}
    rows = build_matrix(reversed(games), boxes)
    baseline = build_features(games)
    assert all(
        actual.elo_home_win_probability == legacy.elo_home_win_probability
        and all(actual.features[name] == value for name, value in legacy.features.items())
        for actual, legacy in zip(rows, baseline, strict=True)
    )
    assert set(rows[3].features) == set(V40_FEATURES)
    assert rows[3].features == rows[4].features
    assert rows[3].features["advanced_ready"] == 1
    assert rows[3].features["home_off_rating_season"] == pytest.approx(100 * 110 / 101.56)
    assert rows[3].features["away_def_rating_recent"] == pytest.approx(100 * 110 / 101.56)
    assert rows[3].features["home_pace_48_season"] == pytest.approx(48 * 101.56 / 53)
    assert rows[3].features["home_offensive_rebound_rate_season"] == pytest.approx(11 / 41)
    assert rows[3].features["home_efg_rate_recent"] == pytest.approx(45 / 90)
    assert rows[3].features["home_turnover_rate_recent"] == pytest.approx(12 / 101.56)
    assert rows[3].features["home_free_throw_rate_season"] == pytest.approx(24 / 90)
    fixtures = [_fixture(game) for game in games[3:]]
    assert [row.features for row in build_fixture_rows(games, fixtures, boxes)] == [row.features for row in rows[3:]]

    changed = replace(games[3], away_score=120)
    new_games = [*games[:3], changed, *games[4:]]
    updated = build_matrix(new_games, {**boxes, changed.game_id: _box(changed)})
    assert [row.features for row in updated[:5]] == [row.features for row in rows[:5]]
    assert updated[5].features != rows[5].features


def test_new_season_shrinks_means_and_excludes_neutral_game_from_venue():
    history = [_game(0, home=100), _game(1, home=90, neutral=True), _game(2, home=110)]
    first = _game(0, season=2027, home=130)
    second = _game(1, season=2027)
    rows = build_matrix(history + [first, second])
    opener, next_game = [row.features for row in rows[-2:]]
    assert opener["home_points_for_season"] == 100
    assert opener["home_points_for_venue"] == 105
    assert opener["home_rolling_10_points_for"] is None
    assert next_game["home_points_for_season"] == pytest.approx((130 + 300) / 4)
    assert next_game["home_points_for_venue"] == pytest.approx((130 + 210) / 3)
    assert next_game["home_rolling_10_points_for"] == 130
    assert build_fixture_rows(history, [_fixture(first)])[0].features == opener


def test_missing_new_team_stats_age_out_readiness_without_imputing_a_target():
    games = [_game(i) for i in range(7)]
    boxes = {game.game_id: _box(game) for game in games[:3]}
    rows = build_matrix(games, boxes)
    assert [row.features["advanced_ready"] for row in rows] == [0, 0, 0, 1, 1, 1, 0]
    assert rows[-1].features["home_advanced_gap"] == 3
    assert rows[-1].features["away_advanced_games"] == 3
    assert build_matrix(games)[-1].features["league_pace_48"] is None


# --- Single inputs, computed by hand -------------------------------------------------------------------------------


def test_back_to_back_means_the_day_before_and_nothing_else():
    games = [_game(0, offset=0), _game(1, offset=1), _game(2, offset=3), _game(3, offset=6)]
    rows = build_features(games)
    assert [row.features["home_back_to_back"] for row in rows] == [None, 1, 0, 0]
    assert [row.features["away_back_to_back"] for row in build_matrix(games)] == [None, 1, 0, 0]


def test_the_defensive_rating_counts_the_points_per_possession_of_the_opponent():
    """The two teams do not have the same number of possessions, so the wrong divisor would show."""
    games = [_game(0), _game(1)]
    pair = _box(games[0])
    fast = replace(pair, away=replace(pair.away, fga=pair.away.fga + 8))
    own, other = fast.home.estimated_possessions, fast.away.estimated_possessions
    assert other > own + 5
    row = build_matrix(games, {games[0].game_id: fast})[1].features
    assert row["home_def_rating_season"] == pytest.approx(100 * 106 / other)
    assert row["home_off_rating_season"] == pytest.approx(100 * 110 / own)
    assert row["away_def_rating_season"] == pytest.approx(100 * 110 / own)


def test_the_form_average_weights_the_newest_game_with_two_elevenths():
    games = [_game(0, home=100), _game(1, home=122), _game(2, home=100), _game(3)]
    rows = build_matrix(games)
    assert rows[0].features["home_ewma_points_for"] is None and rows[1].features["home_ewma_points_for"] == 100
    second = 122 * 2 / 11 + 100 * 9 / 11
    assert rows[2].features["home_ewma_points_for"] == pytest.approx(second)  # 104, a span of 10 games.
    assert rows[3].features["home_ewma_points_for"] == pytest.approx(100 * 2 / 11 + second * 9 / 11)
