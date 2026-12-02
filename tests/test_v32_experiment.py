import csv
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from nba_win_estimator import v32_experiment as experiment
from nba_win_estimator.current_model import FrozenV3Model
from nba_win_estimator.data import Game
from nba_win_estimator.features import EloConfig, build_features
from nba_win_estimator.modeling import ModelSuite

THROUGH = date(2026, 11, 18)
AS_OF = datetime(2026, 11, 19, 13, tzinfo=UTC)
TEAMS = ("BOS", "PHI", "NYK", "TOR")


def _games() -> list[Game]:
    games = []
    for year in range(2020, 2028):
        for index in range(24):
            home, away = TEAMS[(index + index // 4) % 4], TEAMS[(index + index // 4 + 1 + index % 2) % 4]
            home_score = 92 + (index * 13 + year) % 43
            away_score = 97 + (index * 7) % 23
            games.append(Game(
                f"{year}-{index:02}", year, date(year - 1, 11, 1) + timedelta(days=index),
                home, away, home_score + int(home_score == away_score), away_score,
            ))
    return games


def _frozen(games: list[Game]) -> FrozenV3Model:
    params = ModelSuite.fit(build_features(game for game in games if game.season_end_year <= 2022)).parameters()
    return FrozenV3Model.from_parameters({
        **params, "probability_model": "margin_normal", "sigmoid": None,
        "selection_sha256": "1" * 64, "elo": asdict(EloConfig()),
    })


def test_study_uses_common_folds_and_only_earlier_outcomes(tmp_path, monkeypatch):
    monkeypatch.setattr(experiment, "PERIODIC_GAMES", 5)
    games = _games()
    frozen = _frozen(games)
    options = {"through": THROUGH, "as_of": AS_OF, "provenance": {"source": "synthetic test"}}
    study = experiment.evaluate_models(tmp_path, reversed(games), frozen, **options)
    directory = Path(study["directory"])
    assert directory.parent == tmp_path / "exports/v32/evaluations"
    assert study["through"] == THROUGH.isoformat()
    assert study["frozen_model_sha256"] == frozen.parameters_sha256
    expected_models = {
        *(f"rating_E{version}" for version in range(4)), *(f"ridge_E{version}" for version in range(4)),
        "frozen_v3", experiment.PPG_MODEL, "periodic_expanding", "periodic_rolling",
    }
    for year in (2023, 2024, 2025, 2026, 2027):
        fold = [row for row in study["metrics"] if row["season_end_year"] == year]
        assert {row["model_version"] for row in fold} == expected_models
        assert len({row["fixture_set_sha256"] for row in fold}) == 1
        assert {row["games"] for row in fold} == ({18} if year == 2027 else {24})
        assert all(row.get("initial_training_end", "") < row["first_game_date"] for row in fold)
        assert {row["forecast_kind"] for row in fold} == {"historical_replay"}
    for year, schedules in study["periodic_schedule"].items():
        expanding = schedules["periodic_expanding"]
        rolling = schedules["periodic_rolling"]
        assert len(expanding) == len(rolling) > 1
        assert [row["first_forecast_date"] for row in expanding] == [row["first_forecast_date"] for row in rolling]
        assert all(row["training_end"] < row["first_forecast_date"] for row in (*expanding, *rolling))
        assert date.fromisoformat(rolling[0]["training_start"]).year >= int(year) - 3
    assert any(row["validation_role"] == "prior_v31_test_retrospective" for row in study["metrics"])
    assert any(row["validation_role"] == "current_season_retrospective" for row in study["metrics"])
    with (directory / "rating_replay.csv").open(newline="", encoding="utf-8") as stream:
        ratings = list(csv.DictReader(stream))
    assert {row["rating_variant"] for row in ratings} == {"E0", "E1", "E2", "E3"}
    assert all(row["game_date"] <= THROUGH.isoformat() for row in ratings)
    assert all(row["hybrid_matchup_logit"] and not row["home_elo"] for row in ratings if row["rating_variant"] == "E3")
    assert experiment.evaluate_models(tmp_path, games, frozen, **options) == study

    (directory / "metrics.csv").write_bytes(b"edited")
    with pytest.raises(ValueError, match="failed verification"):
        experiment.evaluate_models(tmp_path, games, frozen, **options)


def test_holdout_result_cannot_change_development_recipe_or_same_day_predictors():
    games = _games()
    original = games[-1]
    twin = replace(games[-2], game_id=f"{original.game_id}-twin", game_date=original.game_date)
    games.append(twin)
    edited = [replace(game, home_score=game.home_score + 51) if game == original else game for game in games]
    frozen = _frozen(games)
    reference, reference_ratings = experiment._evaluate(games, frozen)
    changed, changed_ratings = experiment._evaluate(edited, frozen)
    for key in ("selected_elo", "selected_hybrid_form", "development"):
        assert reference[key] == changed[key]
    assert reference_ratings == changed_ratings

    elo = EloConfig(**reference["selected_elo"])
    x_base = experiment._hybrid_inputs(build_features(games, elo))
    x_edited = experiment._hybrid_inputs(build_features(edited, elo))
    assert x_base == x_edited
    home_win = replace(original, home_score=120, away_score=105)
    away_win = replace(original, home_score=105, away_score=120)
    uncorr = experiment.margin_multiplier(home_win, 0.75, correct_favorite=False)
    assert experiment.margin_multiplier(home_win, 0.75) < uncorr
    assert experiment.margin_multiplier(away_win, 0.75) > uncorr
