from datetime import date

import numpy as np
import pytest

from nba_win_estimator.data import Game
from nba_win_estimator.features import FeatureRow
from nba_win_estimator.modeling import (
    TrainTransform,
    predictor_values,
    reliability_bins,
)


def test_training_only_imputation_scaling_and_explicit_missing_indicator():
    training = np.asarray([[10.0, np.nan], [14.0, np.nan], [np.nan, np.nan]])
    transform = TrainTransform.fit(training)

    assert transform.medians == pytest.approx([12.0, 0.0])
    assert transform.centers == pytest.approx([12.0, 0.0])
    assert transform.scales == pytest.approx([np.sqrt(8 / 3), 1.0])
    test = transform.apply(np.asarray([[np.nan, 0.0], [1e6, np.nan]]))
    assert test[0] == pytest.approx([0, 0, 1, 0])
    assert test[1] == pytest.approx([(1e6 - 12) / np.sqrt(8 / 3), 0, 0, 1])
    assert transform.medians == pytest.approx([12.0, 0.0])


def test_predictors_keep_missing_inputs_and_cap_each_side_of_rest():
    game = Game("synthetic-game", 2021, date(2020, 11, 1), "H", "A", 100, 91)
    row = FeatureRow(game, {
        "elo_diff": 0,
        "home_point_margin_last_5": 8,
        "home_days_since_last_game": 20,
        "away_days_since_last_game": 2,
        "home_points_for_last_5": 117,
        "home_points_against_last_5": 109,
        "away_points_for_last_5": 110,
        "away_points_against_last_5": 110,
    }, 0.64)

    assert predictor_values(row) == {
        "elo_diff": 0,
        "form_margin_diff": None,
        "rest_diff": 5,
        "prior_scoring_total": 223,
    }
    assert predictor_values(FeatureRow(game, {}, 0.64)) == dict.fromkeys(predictor_values(row))


def test_reliability_uses_equal_width_bins_and_includes_one():
    bins = reliability_bins([0, 1, 0, 1], [0, 0.1, 0.94, 1])

    assert len(bins) == 10
    assert bins[0]["count"] == 1
    assert bins[1]["count"] == 1
    assert bins[2]["mean_prediction"] is None
    assert bins[9]["count"] == 2
    assert bins[9]["mean_prediction"] == pytest.approx(0.97)
    assert bins[9]["observed_rate"] == 0.5
