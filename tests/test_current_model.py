import hashlib
import json
from dataclasses import asdict, replace
from datetime import date
from statistics import NormalDist

import pytest

from nba_win_estimator.current_model import FrozenV3Model
from nba_win_estimator.data import Game
from nba_win_estimator.features import (
    EloConfig,
    FeatureRow,
    Fixture,
    build_features,
    build_fixture_features,
)


def _game(name, day, home="H", away="A", season=2027, *, neutral=False):
    return Game(name, season, date.fromisoformat(day), home, away, 110, 97, neutral)


def _fixture(game):
    return Fixture(
        game.game_id, game.season_end_year, game.game_date,
        game.home_team_id, game.away_team_id, game.neutral_site, game.stage,
    )


def test_resultless_replay_matches_historical_features_and_uses_earlier_dates_only():
    history = [
        _game("prior-season", "2026-03-01", season=2026),
        _game("same-date-a", "2026-11-03"),
        _game("same-date-b", "2026-11-03", "B", "H", neutral=True),
        _game("next", "2026-11-04"),
        _game("future", "2026-11-05"),
    ]
    fixtures = [_fixture(game) for game in history[1:4]]
    historical = build_features(history)
    forecast = build_fixture_features(reversed(history), reversed(fixtures))
    for row, original in zip(forecast, historical[1:4], strict=True):
        assert isinstance(row.game, Fixture)
        assert row.features == original.features
        assert row.elo_home_win_probability == original.elo_home_win_probability

    revised = [replace(game, home_score=89) if game.game_id == "same-date-a" else game for game in history]
    changed = build_fixture_features(revised, fixtures)
    assert changed[:2] == forecast[:2]
    assert changed[2] != forecast[2]
    assert forecast[2].features["home_games_played"] == 2
    assert not hasattr(forecast[0].game, "home_score")


def test_future_fixture_does_not_change_later_fixture_state():
    history = [_game("played", "2025-03-01", season=2025)]
    earlier = _fixture(_game("early", "2025-11-01", season=2026))
    later = _fixture(_game("late", "2026-11-01"))

    batch = build_fixture_features(history, [later, earlier])
    assert batch[1] == build_fixture_features(history, [later])[0]
    assert batch[0].features["home_points_for_last_5"] is None
    assert batch[1].features["home_elo"] > 1500


def test_resultless_replay_ignores_irrelevant_future_games_and_rejects_replayed_id():
    game = _game("fixture", "2026-11-02")
    forecast = _fixture(game)
    future = _game("irrelevant", "2026-11-05")
    assert build_fixture_features([future, future], [forecast]) == build_fixture_features([], [forecast])
    earlier = replace(game, game_date=date(2026, 11, 1))
    with pytest.raises(ValueError, match="already has a result"):
        build_fixture_features([earlier], [forecast])


def _linear(names, medians, centers, scales, coefficients, intercept):
    return {
        "input_features": names,
        "design_terms": [*names, *(name + "_missing" for name in names)],
        "medians": medians,
        "centers": centers,
        "scales": scales,
        "coefficients": coefficients,
        "intercept": intercept,
    }


@pytest.fixture
def parameters():
    margin_inputs = ["elo_diff", "form_margin_diff", "rest_diff"]
    return {
        "probability_model": "margin_normal",
        "sigmoid": None,
        "selection_sha256": "a" * 64,
        "elo": asdict(EloConfig()),
        "home_rate": 0.6,
        "baseline_margin": 2.0,
        "baseline_total": 215.0,
        "margin_residual_sigma": 12,
        "logistic_elo": _linear(["elo_diff"], [0], [0], [1], [1, 0], 0),
        "logistic_full": _linear(margin_inputs, [0, 0, 0], [0, 0, 0], [1, 1, 1], [0] * 6, 0),
        "ridge_margin": _linear(margin_inputs, [2, 10, 1], [0, 6, 2], [3, 2, 2], [1, 2, 3, 4, 5, 6], 1),
        "ridge_total": _linear(["prior_scoring_total"], [220], [210], [5], [4, 3], 210),
    }


def test_frozen_projection_preserves_missing_and_zero_and_exports_display_fields(parameters):
    fixture = Fixture("next", 2027, date(2026, 11, 5), "H", "A")
    row = FeatureRow(fixture, {
        "elo_diff": 6,
        "home_days_since_last_game": 2,
        "away_days_since_last_game": 2,
    }, 0.55)
    model = FrozenV3Model.from_parameters(parameters)
    result = model.predict(row)
    fields = result.excel_fields()

    assert model.predict_many([row]) == [result]
    assert result.projected_margin == 9
    assert result.projected_total == 221
    assert result.home_win_probability == pytest.approx(NormalDist().cdf(9 / 12))
    assert result.away_win_probability == 1 - result.home_win_probability
    assert result.projected_home_points == 115
    assert result.projected_away_points == 106
    assert fields["p_elo"] == 0.55
    assert fields["p_home_rate"] == 0.6
    assert fields["p_selected_home"] == fields["p_margin_normal"]
    assert fields["rest_diff"] == 0
    assert fields["form_margin_diff"] is None
    assert fields["prior_scoring_total"] is None
    assert "observed_home_points" not in fields


def test_loader_hashes_exact_bytes_and_validates_parameter_order(parameters, tmp_path):
    path = tmp_path / "model_parameters.json"
    payload = json.dumps(parameters, separators=(",", ":")).encode()
    path.write_bytes(payload)
    loaded = FrozenV3Model.load(path)
    assert loaded.parameters_sha256 == hashlib.sha256(payload).hexdigest()
    assert loaded.selection_sha256 == parameters["selection_sha256"]
    assert loaded.elo_config == EloConfig()

    parameters["ridge_margin"]["input_features"].reverse()
    with pytest.raises(ValueError, match="unexpected inputs"):
        FrozenV3Model.from_parameters(parameters)


def test_unsupported_model_or_bad_scales_fail(parameters):
    with pytest.raises(ValueError, match="margin_normal"):
        FrozenV3Model.from_parameters({**parameters, "probability_model": "elo"})
    parameters["ridge_total"]["scales"] = [0]
    with pytest.raises(ValueError, match="scales must be positive"):
        FrozenV3Model.from_parameters(parameters)
