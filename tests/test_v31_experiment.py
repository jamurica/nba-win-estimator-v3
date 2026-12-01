import csv
import hashlib
import json
from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from nba_win_estimator import daily_forecast
from nba_win_estimator.data import Game
from nba_win_estimator.features import build_features
from nba_win_estimator.v31_experiment import (
    BASELINE_MODEL,
    DEVELOPMENT_SEASONS,
    EXPANDED_MODELS,
    HISTORY_FORECAST_COLUMNS,
    HOLDOUT_SEASON,
    PPG_MODEL,
    PRIOR_MODEL,
    _expanded_inputs,
    _select_expanded,
    main,
    run_development,
    run_holdout,
)

AS_OF = datetime(2026, 12, 1, tzinfo=UTC)


def _game(name, season, day, home, away, *, neutral=False, stage="regular"):
    return Game(name, season, date(season - 1, 10, day), "H", "A", home, away, neutral, stage)


def test_ppg_venue_and_previous_season_inputs_respect_exclusive_dates():
    history = [
        _game("prior", 2020, 1, 100, 90),
        _game("opener", 2021, 1, 120, 100),
        _game("neutral", 2021, 2, 300, 200, neutral=True),
        _game("next", 2021, 3, 110, 108),
    ]
    inputs = _expanded_inputs(build_features(history))
    opening = inputs["opener"]
    assert opening.unweighted["form_margin_diff"] is None
    assert opening.unweighted["season_ppg_total"] is None
    assert opening.with_prior["form_margin_diff"] == 20
    assert opening.with_prior["prior_scoring_total"] == 190
    assert opening.early and opening.prior_used
    assert opening.with_prior["elo_diff"] == opening.unweighted["elo_diff"]
    assert opening.with_prior["rest_diff"] is None

    next_game = inputs["next"]
    assert next_game.unweighted["season_ppg_margin_diff"] == 120
    assert next_game.unweighted["season_ppg_total"] == 360
    assert next_game.unweighted["venue_margin_offset"] == -80
    assert next_game.unweighted["venue_total_offset"] == -140
    assert next_game.with_prior["form_margin_diff"] == 60
    assert next_game.with_prior["prior_scoring_total"] == 258

    changed = [replace(game, away_score=400) if game.game_id == "opener" else game for game in history]
    changed_inputs = _expanded_inputs(build_features(changed))
    assert changed_inputs["opener"] == opening
    assert changed_inputs["next"] != next_game


def test_weight_vanishes_after_five_games_and_cup_counts_as_state_only():
    history = [_game("prior", 2020, 1, 91, 100)]
    history.extend(_game(f"regular-{day}", 2021, day, 100 + day, 97) for day in range(1, 5))
    history.append(_game("cup", 2021, 5, 200, 125, stage="cup_final"))
    history.append(_game("next", 2021, 6, 121, 112))
    rows = build_features(history)
    sample = _expanded_inputs(rows)
    next_game = sample["next"]
    assert "cup" not in sample and rows[-1].features["home_games_played"] == 5
    assert next_game.unweighted["season_ppg_total"] == 199.5
    assert not next_game.early and not next_game.prior_used
    assert next_game.with_prior == next_game.unweighted


@pytest.fixture
def history():
    return [
        _game(f"{year}-{day}", year, day, home + year - 2019, away, neutral=day == 3, stage=stage)
        for year in range(2019, 2027)
        for day, (home, away, stage) in enumerate((
            (100, 110, "regular"), (108, 94, "regular"), (101, 105, "regular"),
            (114, 100, "cup_final"), (107, 111, "regular"), (116, 105, "regular"),
        ), start=1)
    ]


def _table(path):
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        return tuple(reader.fieldnames), list(reader)


def test_walk_forward_exports_exact_cohorts_and_immutable_holdout(history, tmp_path):
    selection = run_development(reversed(history), tmp_path, as_of_utc=AS_OF)
    development = tmp_path / "development"
    assert selection["selected_expanded"] in EXPANDED_MODELS
    assert not (tmp_path / "holdout").exists()
    _, dev_rows = _table(development / "history_forecasts.csv")
    assert {int(row["season_end_year"]) for row in dev_rows} == set(DEVELOPMENT_SEASONS)
    assert all(row["information_cutoff"] == row["game_date"] for row in dev_rows)

    initial_cohort = json.loads((development / "cohorts" / "2022.json").read_bytes())
    assert len(initial_cohort["training_game_ids"]) == 12
    assert initial_cohort["evaluation_game_ids"] == ["2022-1", "2022-2", "2022-5", "2022-6"]
    assert all(game_id[-1] not in "34" for game_id in initial_cohort["training_game_ids"])
    parameter_file = development / "parameters" / "2022" / f"{BASELINE_MODEL}.json"
    assert dev_rows[0]["model_parameters_sha256"] == hashlib.sha256(parameter_file.read_bytes()).hexdigest()

    receipt = run_holdout(history, tmp_path, as_of_utc=AS_OF)
    heldout = tmp_path / "holdout"
    assert receipt["evaluation_season"] == HOLDOUT_SEASON
    assert receipt["selected_expanded"] == selection["selected_expanded"]
    assert set(receipt["holdout_metrics"]) == {BASELINE_MODEL, selection["selected_expanded"]}
    assert receipt["holdout_metrics"][BASELINE_MODEL]["all"]["games"] == 4
    headers, rows = _table(heldout / "history_forecasts.csv")
    assert headers == HISTORY_FORECAST_COLUMNS
    assert len(rows) == len({row["game_id"] for row in rows}) == 20
    assert rows[:len(dev_rows)] == dev_rows
    assert all(int(row["train_through_season"]) < int(row["season_end_year"]) for row in rows)
    assert all(float(row["p_selected_home"]) + float(row["p_selected_away"]) == 1 for row in rows)
    assert [row["validation_role"] for row in rows].count("holdout") == 4
    _, baseline_quality = _table(heldout / "history_quality.csv")
    _, expanded = _table(heldout / "expanded_forecasts.csv")
    assert len(baseline_quality) == 5 and {row["model_version"] for row in baseline_quality} == {BASELINE_MODEL}
    assert {row["model_version"] for row in expanded if row["validation_role"] == "holdout"} == {
        selection["selected_expanded"]
    }

    saved_receipt = (heldout / "receipt.json").read_bytes()
    assert receipt["artifacts"]["history_forecasts.csv"] == hashlib.sha256(
        (heldout / "history_forecasts.csv").read_bytes()
    ).hexdigest()
    with pytest.raises(ValueError, match="already been published"):
        run_holdout(history, tmp_path)
    assert (heldout / "receipt.json").read_bytes() == saved_receipt


def test_holdout_rejects_revised_finals_and_tampered_development(history, tmp_path):
    run_development(history, tmp_path, as_of_utc=AS_OF)
    revised = [replace(game, away_score=130) if game.game_id == "2026-1" else game for game in history]
    with pytest.raises(ValueError, match="history differs"):
        run_holdout(revised, tmp_path)
    assert not (tmp_path / "holdout").exists()

    forecast_path = tmp_path / "development" / "history_forecasts.csv"
    forecast_path.write_bytes(forecast_path.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="artifacts differ"):
        run_holdout(history, tmp_path)
    assert list(tmp_path.iterdir()) == [tmp_path / "development"]


def test_development_selection_is_independent_of_holdout_scores(history, tmp_path):
    original = run_development(history, tmp_path / "original", as_of_utc=AS_OF)
    revised = [
        replace(game, home_score=170) if game.season_end_year == HOLDOUT_SEASON else game
        for game in history
    ]
    alternate = run_development(revised, tmp_path / "alternate", as_of_utc=AS_OF)
    assert original["input_sha256"] != alternate["input_sha256"]
    assert original["candidate_log_loss"] == alternate["candidate_log_loss"]
    assert original["selected_expanded"] == alternate["selected_expanded"]
    assert original["artifacts"] == alternate["artifacts"]


def test_selection_favors_unweighted_within_prespecified_tolerance():
    assert _select_expanded({PPG_MODEL: 0.6408, PRIOR_MODEL: 0.64}) == PPG_MODEL
    assert _select_expanded({PPG_MODEL: 0.6412, PRIOR_MODEL: 0.64}) == PRIOR_MODEL


def test_experiment_cli_loads_only_offline_cached_history(history, monkeypatch, tmp_path):
    calls = []

    def cached_history(path, *, offline):
        calls.append((path, offline))
        return daily_forecast.HistoryInputs(history, [])

    monkeypatch.setattr(daily_forecast, "load_closed_history", cached_history)
    main(["develop", "--data-dir", str(tmp_path)])
    main(["holdout", "--data-dir", str(tmp_path)])
    assert calls == [(tmp_path, True), (tmp_path, True)]
    assert (tmp_path / "exports" / "v31" / "holdout" / "receipt.json").is_file()
