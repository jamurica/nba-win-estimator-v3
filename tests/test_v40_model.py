import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest

from nba_win_estimator.data import Game
from nba_win_estimator.features import EloConfig, FeatureRow, Fixture
from nba_win_estimator.v40_model import (
    MODEL_NAMES,
    BaseModel,
    Fusion,
    ScoreCalibration,
    V40Ensemble,
    make_artifact,
)


@dataclass(frozen=True)
class ObservedPossessions:
    possessions: float
    home_efficiency: float
    away_efficiency: float


def _sample():
    rows = []
    labels = {}
    for index in range(84):
        day = date(2024, 10, 10) + timedelta(days=index)
        home, away = 90 + index % 20, 85 + (index * 7) % 39
        if home == away:
            home += 1
        game = Game(f"demo-{index}", 2025, day, "BOS", "PHI", home, away)
        pace = 90 + (index % 10)
        labels[game.game_id] = ObservedPossessions(pace, home / pace, away / pace)
        features = {"elo_diff": (index % 4) * 70 - 90, "advanced_ready": 1, "league_off_rating": 111,
                    "league_pace_48": 98, "home_pace_48_season": pace, "away_pace_48_season": pace + 2,
                    "home_off_rating_season": 105, "away_off_rating_season": 102,
                    "home_def_rating_season": 110, "away_def_rating_season": 111}
        rows.append(FeatureRow(game, features, 0.53))
    return rows, labels


def test_fusion_separate_recovers_margin_and_total_and_preserves_score_identities():
    actual = np.array([[110, 93], [105, 121], [102, 99], [114, 110]], dtype=np.float64)
    m1 = actual + 15
    m2 = actual + [12, -12]
    m3 = actual + [30, 2]
    m4 = actual + [25, 3]
    forecasts = np.stack((m1, m2, m3, m4), axis=1)
    fit = Fusion.fit("separate", forecasts, actual)
    assert fit.margin[0] == pytest.approx(1, abs=1e-5)
    assert fit.total[1] == pytest.approx(1, abs=1e-5)
    for vector in (fit.margin, fit.total):
        assert sum(vector) == pytest.approx(1)
        assert min(vector) >= 0
    np.testing.assert_allclose(fit.combine(forecasts), actual, atol=1e-4)
    restored = Fusion.restore("separate", fit.parameters())
    assert restored == fit
    bad = fit.parameters()
    bad["total"]["M1"] = -0.5
    with pytest.raises(ValueError, match="fusion weights"):
        Fusion.restore("separate", bad)


def test_prediction_intervals_carry_covariance_between_the_scores():
    predicted = np.repeat([[106.0, 98.0]], 45, axis=0)
    shifts = np.linspace(-11, 12, 45)
    actual = predicted + shifts[:, None]
    calibration = ScoreCalibration.fit(predicted, actual, "normal")
    estimated = calibration.intervals(predicted[:1])[0]
    assert calibration.home_away_residual_correlation == pytest.approx(1)
    assert (estimated[:, 2, :] == 8).all()  # Identical errors cancel in the margin.
    np.testing.assert_allclose(np.diff(estimated[:, 3, :]), 2 * np.diff(estimated[:, 0, :]))
    assert calibration.probabilities(np.array([-35.0, 0.0, 35.0]), method="empirical").tolist() == sorted(
        calibration.probabilities(np.array([-35.0, 0.0, 35.0]), method="empirical").tolist())


def test_v40_artifact_round_trip_and_missing_advanced_inputs():
    rows, labels = _sample()
    models = {
        name: BaseModel.fit(name, rows, labels, 2 if name == "M4" else 10, ("elo_diff", "home_pace_48_season"))
        for name in MODEL_NAMES
    }
    forecasts = np.stack([models[name].predict(rows) for name in MODEL_NAMES], axis=1)
    actual = np.array([[row.game.home_score, row.game.away_score] for row in rows])
    fusion = Fusion.fit("shared", forecasts, actual)
    calibrations = {name: ScoreCalibration.fit(forecasts[:, index], actual, "normal")
                    for index, name in enumerate(MODEL_NAMES)}
    calibrations["ensemble"] = ScoreCalibration.fit(fusion.combine(forecasts), actual, "normal")
    cutoff = rows[-1].game.game_date
    metadata = {"training": {"cutoff": cutoff.isoformat()}, "elo": asdict(EloConfig()),
                "trained_at_utc": datetime(2026, 12, 3, tzinfo=UTC).isoformat()}
    artifact = make_artifact(metadata, models, fusion, calibrations)
    digest = hashlib.sha256(artifact).hexdigest()
    restored = V40Ensemble.from_bytes(artifact, expected_sha256=digest)
    day = cutoff + timedelta(days=1)
    fixture = Fixture("future-demo", 2025, day, "BOS", "PHI")
    features = rows[-1].features
    complete, incomplete, closed = restored.predict_many([
        FeatureRow(fixture, features, 0.5),
        FeatureRow(fixture, {**features, "advanced_ready": 0}, 0.5),
        rows[-1],
    ])
    assert set(complete.predictions) == {*MODEL_NAMES, "ensemble"}
    assert set(incomplete.predictions) == {"M1", "M2", "M4"}
    assert set(incomplete.unavailable) == {"M3", "ensemble"}
    assert not closed.predictions and len(closed.unavailable) == 5
    assert incomplete.weights == complete.weights == fusion.parameters()
    assert "rest_diff" in complete.predictions["M1"].imputed_predictors
    ensemble = complete.predictions["ensemble"]
    assert ensemble.projected_margin == ensemble.projected_home_points - ensemble.projected_away_points
    assert ensemble.projected_total == ensemble.projected_home_points + ensemble.projected_away_points
    assert ensemble.home_win_probability + ensemble.away_win_probability == pytest.approx(1)
    assert "M2.home.offense_BOS" in ensemble.raw_predictors
    body = json.loads(artifact)
    body["fusion"]["total"]["M1"] = 0.8
    with pytest.raises(ValueError, match="SHA-256"):
        V40Ensemble.from_bytes(json.dumps(body).encode(), expected_sha256=digest)


def test_m3_rejects_mismatched_labels_with_genuine_frame_types():
    rows, labels = _sample()
    labels[rows[0].game.game_id] = ObservedPossessions(90, 1.8, 1.5)
    with pytest.raises(ValueError, match="agree with the corresponding final scores"):
        BaseModel.fit("M3", rows, labels, 10)


def test_the_sigmoid_probability_is_the_logistic_curve_of_the_normal_one():
    generator = np.random.default_rng(2)
    margins = generator.normal(0, 8, 400)
    predicted = np.column_stack([110 + margins / 2, 110 - margins / 2])
    actual = np.column_stack([np.round(110 + margins / 2 + generator.normal(0, 9, 400)) + 0.5,
                              np.round(110 - margins / 2 + generator.normal(0, 9, 400))])
    fitted = ScoreCalibration.fit(predicted, actual, "sigmoid")
    normal = fitted.probabilities(np.array([-9.0, 0.0, 4.0]), method="normal")
    link = fitted.sigmoid
    expected = 1 / (1 + np.exp(-(link.intercept + link.slope * np.log(normal / (1 - normal)))))
    assert fitted.probabilities(np.array([-9.0, 0.0, 4.0])) == pytest.approx(expected)
    assert np.abs(expected - normal).max() > 1e-3
