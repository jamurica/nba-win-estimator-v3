import hashlib
import json
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest
from test_v40_model import _sample

from nba_win_estimator.features import EloConfig, FeatureRow, Fixture
from nba_win_estimator.v40_model import (
    ARTIFACT_SCHEMA,
    MARKET_TOTALS_UNAVAILABLE,
    MODEL_NAMES,
    BaseModel,
    Fusion,
    MarketTotalsUnavailable,
    ScoreCalibration,
    V40Ensemble,
    _artifact_bytes,
    make_artifact,
)


def _calibration(totals=range(-10, 11)):
    """Constant predictions with known total residuals."""
    shifts = np.asarray(list(totals), dtype=np.float64)
    predicted = np.full((len(shifts), 2), 100.0)
    actual = predicted + np.column_stack((shifts, np.zeros_like(shifts)))
    return ScoreCalibration.fit(predicted, actual, "normal")


def _artifact():
    rows, labels = _sample()
    models = {
        name: BaseModel.fit(name, rows, labels, 2 if name == "M4" else 10, ("elo_diff", "home_pace_48_season"))
        for name in MODEL_NAMES
    }
    forecasts = np.stack([models[name].predict(rows) for name in MODEL_NAMES], axis=1)
    actual = np.array([[row.game.home_score, row.game.away_score] for row in rows], dtype=np.float64)
    fusion = Fusion.fit("separate", forecasts, actual)
    calibrations = {name: ScoreCalibration.fit(forecasts[:, index], actual, "normal")
                    for index, name in enumerate(MODEL_NAMES)}
    calibrations["ensemble"] = ScoreCalibration.fit(fusion.combine(forecasts), actual, "normal")
    cutoff = rows[-1].game.game_date
    metadata = {"training": {"cutoff": cutoff.isoformat()}, "elo": asdict(EloConfig()),
                "trained_at_utc": datetime(2026, 12, 3, tzinfo=UTC).isoformat()}
    return rows, make_artifact(metadata, models, fusion, calibrations), calibrations


def _with_version(body: dict) -> bytes:
    fingerprint = hashlib.sha256(_artifact_bytes(body)).hexdigest()[:16]
    cutoff = date.fromisoformat(body["metadata"]["training"]["cutoff"])
    return _artifact_bytes({"model_version": f"v40-ensemble-{cutoff:%Y%m%d}-{fingerprint}", **body})


def _as_schema_one(artifact: bytes) -> bytes:
    """Rebuild the same parameters exactly as the v4.0 code serialized them."""
    body = json.loads(artifact)
    body.pop("model_version")
    body["schema"] = 1
    del body["members"]
    for calibration in body["calibrations"].values():
        del calibration["residual_total"], calibration["total_bias"], calibration["residual_pairs"]
    return _with_version(body)


def _as_schema_two(artifact: bytes) -> bytes:
    """Rebuild the same parameters exactly as the v4.1 to v5.0 code serialized them."""
    body = json.loads(artifact)
    body.pop("model_version")
    body["schema"] = 2
    del body["members"]
    for calibration in body["calibrations"].values():
        del calibration["residual_pairs"]
    return _with_version(body)


@pytest.mark.parametrize("schema", [2, 3])
def test_artifacts_store_sorted_total_residuals_and_their_mean(schema):
    rows, artifact, fitted = _artifact()
    artifact = _as_schema_two(artifact) if schema == 2 else artifact
    restored = V40Ensemble.from_bytes(artifact, expected_sha256=hashlib.sha256(artifact).hexdigest())
    assert restored.schema == schema and ARTIFACT_SCHEMA == 3 and restored.supports_market_totals
    for name, calibration in restored.calibrations.items():
        assert calibration.supports_market_totals
        assert np.all(np.diff(calibration.residual_total) >= 0)
        np.testing.assert_array_equal(calibration.residual_total, fitted[name].residual_total)
        assert calibration.total_bias == pytest.approx(calibration.residual_total.mean())
        assert len(calibration.residual_total) == len(calibration.residual_margin) == len(rows)
    ensemble = fitted["ensemble"]
    assert replace(ensemble, residual_total=None, total_bias=None).parameters().keys() == (
        ensemble.parameters().keys() - {"residual_total", "total_bias"})


def test_schema_two_artifact_forecasts_and_prices_exactly_as_before():
    rows, artifact, _ = _artifact()
    old = _as_schema_two(artifact)
    current = V40Ensemble.from_bytes(artifact, expected_sha256=hashlib.sha256(artifact).hexdigest())
    previous = V40Ensemble.from_bytes(old, expected_sha256=hashlib.sha256(old).hexdigest())
    assert previous.schema == 2 and previous.members == current.members == MODEL_NAMES
    inputs = [FeatureRow(Fixture("future-demo", 2025, rows[-1].game.game_date + timedelta(days=1), "BOS", "PHI"),
                         rows[-1].features, 0.5)]
    assert previous.predict_many(inputs) == current.predict_many(inputs)
    for name in (*MODEL_NAMES, "ensemble"):
        assert previous.calibrations[name].residual_pairs is None
        for line in (205.5, 214, 230.5):
            assert (previous.calibrations[name].total_probabilities(214.0, line)
                    == current.calibrations[name].total_probabilities(214.0, line))


def test_schema_one_artifact_forecasts_exactly_as_before_without_market_probabilities():
    rows, artifact, _ = _artifact()
    legacy = _as_schema_one(artifact)
    current = V40Ensemble.from_bytes(artifact, expected_sha256=hashlib.sha256(artifact).hexdigest())
    previous = V40Ensemble.from_bytes(legacy, expected_sha256=hashlib.sha256(legacy).hexdigest())
    assert previous.schema == 1 and not previous.supports_market_totals
    assert previous.model_version != current.model_version
    fixture = Fixture("future-demo", 2025, rows[-1].game.game_date + timedelta(days=1), "BOS", "PHI")
    inputs = [FeatureRow(fixture, rows[-1].features, 0.5),
              FeatureRow(fixture, {**rows[-1].features, "advanced_ready": 0}, 0.5)]
    for old, new in zip(previous.predict_many(inputs), current.predict_many(inputs), strict=True):
        assert old.predictions == new.predictions and old.unavailable == new.unavailable
    with pytest.raises(MarketTotalsUnavailable, match=MARKET_TOTALS_UNAVAILABLE):
        previous.calibrations["ensemble"].total_probabilities(220.0, 220.5)
    with pytest.raises(MarketTotalsUnavailable):
        previous.calibrations["ensemble"].fair_total(220.0)

    mixed = json.loads(legacy)
    mixed.pop("model_version")
    mixed["calibrations"]["M1"] = json.loads(artifact)["calibrations"]["M1"]
    for schema in (1, 2, 3, 4):
        payload = _with_version({**mixed, "schema": schema})
        with pytest.raises(ValueError, match="schema|metadata"):
            V40Ensemble.from_bytes(payload, expected_sha256=hashlib.sha256(payload).hexdigest())


def test_half_point_and_integer_lines_use_smoothed_empirical_counts():
    calibration = _calibration()  # Simulated totals run from 190 to 210 around a 200-point forecast.
    over, under, push = calibration.total_probabilities(200.0, 200.5)
    assert (over, under, push) == (10.5 / 22, 11.5 / 22, 0.0)
    over, under, push = calibration.total_probabilities(200.0, 200)
    assert (over, under, push) == (10.5 / 22, 10.5 / 22, 1 / 22)
    assert calibration.fair_total(200.0) == 200.0
    assert calibration.fair_total(205.3) == pytest.approx(205.3)
    underestimates = _calibration(range(0, 21))  # Actual totals ran 0 to 20 points above the forecasts.
    assert underestimates.fair_total(200.0) == 210.0
    assert underestimates.total_probabilities(200.0, 205.5)[0] == 15.5 / 22


@pytest.mark.parametrize("line", [120, 120.5, 300, 300.5, 205.0, 199.5])
def test_probabilities_sum_to_one_and_stay_inside_the_unit_interval(line):
    over, under, push = _calibration().total_probabilities(200.0, line)
    assert over + under + push == pytest.approx(1)
    assert 0 < over < 1 and 0 < under < 1 and 0 <= push < 1


def test_extreme_lines_keep_a_half_count_on_the_empty_side():
    calibration = _calibration()
    assert calibration.total_probabilities(200.0, 300.5)[0] == 0.5 / 22
    assert calibration.total_probabilities(200.0, 120)[1] == 0.5 / 22


@pytest.mark.parametrize("line", [0, -210.5, 210.25, float("nan"), float("inf")])
def test_invalid_market_lines_are_rejected(line):
    with pytest.raises(ValueError, match="multiple of 0.5"):
        _calibration().total_probabilities(200.0, line)
