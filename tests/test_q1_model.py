from datetime import date, timedelta

import numpy as np
import pytest

from nba_win_estimator.data import Game
from nba_win_estimator.features import FeatureRow
from nba_win_estimator.q1_data import Q1Label
from nba_win_estimator.q1_model import (
    AbsenceOffsets,
    Q1Ridge,
    perspectives,
    point_metrics,
    q1_targets,
    rolling_average,
    scaled_league,
    scaled_team,
    team_shares,
)

DAY = date(2025, 11, 1)


def _row(index=0, *, home_bucket=0, away_bucket=0, neutral=False, **extra):
    game = Game(f"g{index}", 2026, DAY + timedelta(days=index // 5), "BOS", "NYK", 110, 100, neutral_site=neutral)
    features = {
        "home_elo": 1550.0, "away_elo": 1500.0, "league_q1_share": 0.25, "league_points_per_team": 112.0,
        "league_q1_points": 28.0, "league_q1_home": 28.5, "league_q1_away": 27.5,
        "home_q1_for_rolling": 30.0, "away_q1_against_rolling": 29.0,
        "away_q1_for_rolling": 26.0, "home_q1_against_rolling": 27.0,
        "home_q1_sum_for": 300.0, "home_pts_sum_for": 1100.0, "away_q1_sum_against": 290.0,
        "away_pts_sum_against": 1150.0, "away_q1_sum_for": 260.0, "away_pts_sum_for": 1080.0,
        "home_q1_sum_against": 270.0, "home_pts_sum_against": 1060.0,
        "home_missing_bucket": home_bucket, "away_missing_bucket": away_bucket,
        "home_top2_missing": int(bool(home_bucket)), "away_top2_missing": 0,
        "home_missing_share": 0.1 * (home_bucket or 0), "away_missing_share": 0.0,
    }
    return FeatureRow(game, features | extra, 0.6)


def test_perspectives_orient_team_opponent_and_absence_dummies():
    home, away = perspectives([_row(home_bucket=2, away_bucket=None, home_q1_for_season=31.0)])
    assert home["is_home"] == 1 and away["is_home"] == 0 and home["elo_edge"] == 50.0 and away["elo_edge"] == -50.0
    assert home["team_q1_for_season"] == 31.0 and away["opponent_q1_for_season"] == 31.0
    assert (home["own_missing_1"], home["own_missing_2plus"], home["opp_missing_1"]) == (0, 1, None)
    assert (away["opp_missing_2plus"], away["own_missing_2plus"]) == (1, None)
    assert home["league_q1_venue"] == 28.5 and away["league_q1_venue"] == 27.5
    neutral = perspectives([_row(neutral=True)])
    assert neutral[0]["is_home"] == 0 and neutral[0]["neutral_site"] == 1


def test_scaling_baselines_use_league_and_team_shares():
    rows = [_row()]
    points = np.asarray([[112.0, 104.0]])
    assert scaled_league(rows, points) == pytest.approx(points * 0.25)
    attack = (300 + 20 * 0.25 * 112) / (1100 + 20 * 112)
    defense = (290 + 20 * 0.25 * 112) / (1150 + 20 * 112)
    assert team_shares(rows, 20)[0, 0] == pytest.approx(attack + defense - 0.25)
    assert scaled_team(rows, points, 20)[0, 0] == pytest.approx(112 * (attack + defense - 0.25))
    assert np.isnan(scaled_team([_row(league_q1_share=None)], points, 20)).all()


def test_rolling_baseline_adds_attack_and_opponent_defence_deviations():
    assert rolling_average([_row()])[0] == pytest.approx([28.5 + 2 + 1, 27.5 - 2 - 1])


def test_absence_offsets_recover_planted_bucket_effects():
    rows, base, actual = [], [], []
    generator = np.random.default_rng(1)
    for index in range(240):
        home, away = index % 3, (index // 3) % 3
        rows.append(_row(index, home_bucket=home, away_bucket=away))
        base.append([29.0, 28.0])
        shift = {0: 0.0, 1: -1.0, 2: -2.5}
        actual.append([29.0 + 0.5 + shift[home] + 0.6 * (away > 0) + generator.normal(0, 0.01),
                       28.0 + 0.5 + shift[away] + 0.6 * (home > 0) + generator.normal(0, 0.01)])
    offsets = AbsenceOffsets.fit(rows, np.asarray(base), np.asarray(actual))
    assert offsets.offsets["own_missing_1"] == pytest.approx(-1.0, abs=0.01)
    assert offsets.offsets["own_missing_2plus"] == pytest.approx(-2.5, abs=0.01)
    assert offsets.offsets["opp_missing_2plus"] == pytest.approx(0.6, abs=0.01)
    assert offsets.intercept == pytest.approx(0.5, abs=0.01)
    shifted = offsets.apply([_row(home_bucket=2, away_bucket=None)], np.asarray([[29.0, 28.0]]))
    assert shifted[0] == pytest.approx([29.0 - 2.5, 28.0 + 0.6], abs=0.02)


def test_point_metrics_use_actual_minus_predicted():
    metrics = point_metrics(np.asarray([[30.0, 25.0], [20.0, 30.0]]), np.asarray([[32.0, 25.0], [20.0, 26.0]]))
    assert metrics["mae_home"] == 1.0 and metrics["mae_away"] == 2.0 and metrics["mae_total"] == 3.0
    assert metrics["mean_signed_error_home"] == 1.0 and metrics["mean_signed_error_away"] == -2.0
    assert metrics["rmse_total"] == pytest.approx(np.sqrt((4 + 16) / 2)) and metrics["mean_score_mae"] == 1.5


def test_ridge_absence_effect_is_reported_in_points():
    rows, labels = [], {}
    for index in range(400):
        home, away = index % 3, (index // 3) % 3
        row = _row(index, home_bucket=home, away_bucket=away)
        rows.append(row)
        labels[row.game.game_id] = Q1Label(row.game.game_id, 30 - 2 * (home > 0), 28 - 2 * (away > 0),
                                           (0,), (0,), "1", "schedule_identity", "0" * 64)
    model = Q1Ridge.fit(rows, labels, "both_abs_bucket", 1.0)
    effects = model.effects()
    assert effects["own_missing_1"] == pytest.approx(-2.0, abs=0.05)
    assert effects["own_missing_2plus"] == pytest.approx(-2.0, abs=0.05)
    assert abs(effects["opp_missing_1"]) < 0.05
    assert model.predict(rows[:1]).shape == (1, 2)
    assert q1_targets(rows[:1], labels).tolist() == [[30.0, 28.0]]
