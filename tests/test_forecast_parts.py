"""Why this forecast: the parts add up to the stored forecast, a linear model is explained exactly, and M5b is split."""

import hashlib
from datetime import timedelta
from types import SimpleNamespace

import numpy as np
import pytest
from season_world import frozen_model
from test_strength_member import _five, _load, _member
from test_v41_model_totals import _artifact

from nba_win_estimator import forecast_parts as parts
from nba_win_estimator import strength_parts
from nba_win_estimator.app import why
from nba_win_estimator.features import FeatureRow, Fixture
from nba_win_estimator.forecast_parts import (
    DEFENCE,
    FORM,
    GROUPS,
    OFFENCE,
    OTHER,
    REST,
    STRENGTH,
    PartsError,
)
from nba_win_estimator.members import STRENGTH_MEMBER
from nba_win_estimator.strength_member import StrengthMember
from nba_win_estimator.v40_model import V40Ensemble


def _champion(**inputs):
    model = frozen_model()
    raw = {"elo_diff": 60.0, "form_margin_diff": -4.0, "rest_diff": 2.0, "prior_scoring_total": 231.0, **inputs}
    margin, total = float(model._suite.margin.predict([raw])[0]), float(model._suite.total.predict([raw])[0])
    return {"model_version": "v3", "model_parameters_sha256": model.parameters_sha256, "raw_predictors": raw, "projected_margin": margin,
            "projected_total": total}, model


def test_a_linear_model_is_explained_exactly():
    row, model = _champion()
    found = parts.champion_parts(row, model, 112.0)
    # Coefficients of the synthetic model: 1 per 30 Elo, 2 per 9 points of form, 0.3 per 2 days of rest, 4 per 5 points.
    assert found.margin[STRENGTH] == pytest.approx(60 / 30) and found.margin[FORM] == pytest.approx(-4 * 2 / 9)
    assert found.margin[REST] == pytest.approx(0.3) and found.total[FORM] == pytest.approx((231 - 224) * 4 / 5)
    assert found.sums == pytest.approx((row["projected_margin"], row["projected_total"]), abs=1e-9)
    assert found.total[STRENGTH] == pytest.approx(0, abs=1e-9) and parts.shown_total(found)[OTHER] == pytest.approx(5.6)


def _ensemble_row(model, rows, history=None):
    fixture = Fixture("next", 2025, rows[-1].game.game_date + timedelta(days=1), "BOS", "PHI")
    features = {**rows[-1].features, "elo_diff": 45.0, "league_points": 110.0}
    forecast, = model.predict_many([FeatureRow(fixture, features, 0.5)], history) if history else model.predict_many(
        [FeatureRow(fixture, features, 0.5)])
    common = {"home_team_id": "BOS", "away_team_id": "PHI", "generated_at_utc": "2026-12-01T12:00:00+00:00", "game_date": "2026-12-01"}
    points = {name: {**common, "variant": name, "forecast_id": name, "model_version": f"{model.model_version}-{name.lower()}",
                     "projected_home_points": value.projected_home_points, "projected_away_points": value.projected_away_points,
                     "raw_predictors": value.raw_predictors} for name, value in forecast.predictions.items()}
    value = forecast.predictions["ensemble"]
    return {**points["ensemble"], "model_version": model.model_version, "pregame_features": features,
            "projected_margin": value.projected_margin, "projected_total": value.projected_total}, points, fixture


def test_the_parts_of_an_ensemble_add_up_and_never_change():
    rows, payload, _ = _artifact()
    model = V40Ensemble.from_bytes(payload, expected_sha256=hashlib.sha256(payload).hexdigest())
    row, _, _ = _ensemble_row(model, rows)
    first, second = (parts.ensemble_parts(row, model) for _ in range(2))
    assert first == second and first.sums == pytest.approx((row["projected_margin"], row["projected_total"]), abs=1e-9)
    assert set(first.margin) == set(first.total) == set(GROUPS)


def test_an_average_game_has_no_parts():
    rows, payload, _ = _artifact()
    model = V40Ensemble.from_bytes(payload, expected_sha256=hashlib.sha256(payload).hexdigest())
    row, _, _ = _ensemble_row(model, rows)
    average = parts.reference(model.models["M4"].terms[0].names, model.models["M4"].terms[0].medians)
    found = parts.ensemble_parts({**row, "pregame_features": average}, model, average=average)
    assert all(value == pytest.approx(0, abs=1e-9) for side in (found.margin, found.total) for value in side.values())


def test_the_dynamic_strength_is_split_when_its_parts_were_saved(monkeypatch):
    rows, history, payload, *_ = _five("equal")  # A fitted weight of M5b is zero here, give or take the rounding of the processor.
    model = _load(payload)
    row, points, fixture = _ensemble_row(model, rows, history)
    stored = points[STRENGTH_MEMBER]
    monkeypatch.setattr(StrengthMember, "packaged", classmethod(lambda cls: _member(seasons=(2025,))))
    saved = strength_parts.parts_of([stored], history, 2025, fixture.game_date)
    split = saved[STRENGTH_MEMBER]
    assert sum(split["margin"].values()) == pytest.approx(stored["projected_home_points"] - stored["projected_away_points"], abs=1e-9)
    assert {OFFENCE, DEFENCE, REST} < set(split["margin"])
    whole, whole_note = parts.ensemble_parts(row, model, None, stored), "M5b"
    apart = parts.ensemble_parts(row, model, split, stored)
    for found in (whole, apart):
        assert found.sums == pytest.approx((row["projected_margin"], row["projected_total"]), abs=1e-6)
    assert any(whole_note in note for note in whole.notes) and not apart.notes
    # Parts that do not fit the stored points are never used, and none are saved.
    wrong = {**split, "margin": {**split["margin"], REST: 5.0}}
    assert parts.ensemble_parts(row, model, wrong, stored) == whole
    assert strength_parts.parts_of([{**stored, "projected_home_points": 140.0}], history, 2025, fixture.game_date) == {}
    with pytest.raises(PartsError, match="M5b is missing"):
        parts.ensemble_parts(row, model)


def test_parts_are_refused_when_they_do_not_belong_to_the_stored_forecast():
    row, model = _champion()
    margin, total = row["projected_margin"], row["projected_total"]
    assert parts.explain_champion([row], "v3", margin, total, lambda _: model).sums[0] == pytest.approx(margin)
    with pytest.raises(PartsError, match="no forecast with these numbers"):
        parts.explain_champion([row], "v3", margin + 1, total, lambda _: model)
    with pytest.raises(PartsError, match="other parameters"):
        parts.explain_champion([{**row, "model_parameters_sha256": "0" * 64}], "v3", margin, total, lambda _: model)
    with pytest.raises(PartsError, match="do not add up"):
        parts.checked(parts.champion_parts(row, model), {**row, "projected_total": total + 0.001})
    with pytest.raises(PartsError, match="not stored"):
        parts.champion_parts({"projected_margin": 1.0}, model)


def test_the_shown_numbers_still_add_up_after_rounding():
    rng = np.random.default_rng(4)
    for _ in range(300):
        start, *values = rng.normal(0, 5, 8)
        given = dict(zip(GROUPS, values, strict=True))
        first, found = parts.rounded(start, given)
        assert round(first + sum(found.values()), 1) == pytest.approx(round(start + sum(values), 1), abs=0.11)
        assert max(abs(first - start), *(abs(found[name] - given[name]) for name in GROUPS)) < 0.1 + 1e-9


def test_the_words_are_about_the_model_and_name_no_cause():
    row, model = _champion()
    table, sentence = why.tables(parts.champion_parts(row, model, 112.0))
    assert sentence == "In the model, strength adds 2.0 points to the home margin, and everything together adds 5.6 points to the total."
    assert "takes 3.0 points off the total" in why.tables(why.demo_parts(2.4, 221.0))[1]
    assert "because" not in (sentence + why.PARTS_TEXT).lower()
    assert table[0]["Part"] == "Average game" and table[-1]["Home margin"] == f"**{why.signed(row['projected_margin'])}**"
    shown = why.demo_parts(6.3, 231.7)
    assert shown.sums == pytest.approx((6.3, 231.7))


def test_only_todays_forecasts_of_m5b_are_read(tmp_path):
    assert strength_parts.m5b_rows(tmp_path / "missing.sqlite3", SimpleNamespace(isoformat=lambda: "2026-12-01")) == []
