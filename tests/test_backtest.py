import csv
import json
from dataclasses import replace
from datetime import date

import pytest

from nba_win_estimator import backtest
from nba_win_estimator.backtest import (
    FrozenSelection,
    develop,
    run_holdout,
    select_probability_model,
    training_and_test_rows,
)
from nba_win_estimator.data import Game
from nba_win_estimator.features import build_features


@pytest.fixture
def games():
    return [
        Game(
            f"synthetic:{season}:{day}", season, date(season - 1, 10, day), "H", "A",
            home + (season - 2019), away,
        )
        for season in range(2019, 2024)
        for day, (home, away) in enumerate(
            ((106, 98), (96, 107), (120, 115), (101, 114), (110, 97), (100, 108)), 1
        )
    ]


def test_cohort_excludes_other_stages_but_histories_use_their_earlier_results(games):
    games = [
        replace(game, stage="play_in") if game.game_id == "synthetic:2021:1"
        else replace(game, neutral_site=True) if game.game_id == "synthetic:2021:2"
        else game
        for game in games
    ]
    games.append(Game("same-slate", 2021, date(2020, 10, 3), "B", "H", 122, 91))
    training, test = training_and_test_rows(build_features(games), 2021)

    assert {row.game.season_end_year for row in training} == {2019, 2020}
    assert all(row.game.season_end_year == 2021 for row in test)
    assert all(row.game.stage == "regular" and not row.game.neutral_site for row in test)
    assert max(row.game.game_date for row in training) < min(row.game.game_date for row in test)
    assert test[0].features["away_games_played"] == 2
    assert test[1].features["home_games_played"] == 2
    assert test[2].features["home_games_played"] == 4


def test_development_selection_is_isolated_from_holdout_and_preprocessing(games):
    changed = [
        replace(game, home_score=game.home_score + 250)
        if game.game_id == "synthetic:2023:1" else game
        for game in games
    ]
    run = develop(games)
    revised_development = develop(changed)
    assert run.selection.metadata() == revised_development.selection.metadata()
    assert run.metrics == revised_development.metrics
    assert set(run.metrics["folds"]) == {"2021", "2022"}
    assert run.metrics["folds"]["2021"]["training_seasons"] == [2019, 2020]
    assert run.metrics["folds"]["2022"]["training_seasons"] == [2019, 2020, 2021]

    first = run_holdout(games, run.selection)
    revised = run_holdout(changed, run.selection)
    assert first.parameters == revised.parameters
    assert first.forecasts[0].projected_total == revised.forecasts[0].projected_total
    assert first.forecasts[0].probabilities == revised.forecasts[0].probabilities
    assert first.forecasts[1].projected_total != revised.forecasts[1].projected_total
    assert first.metrics["training_seasons"] == [2019, 2020, 2021, 2022]
    for prediction in first.forecasts:
        row = prediction.csv_row()
        assert row["p_selected_away"] == 1 - row["p_selected_home"]
        assert row["projected_home_points"] - row["projected_away_points"] == pytest.approx(
            row["projected_margin"]
        )
        assert row["projected_home_points"] + row["projected_away_points"] == pytest.approx(
            row["projected_total"]
        )
    assert first.forecasts[0].csv_row()["rest_diff"] is None


def test_selection_tolerance_and_metadata_validation(games):
    loss = dict.fromkeys(backtest.PROBABILITY_MODELS, 0.8)
    loss.update(elo=0.6009, logistic_full=0.6)
    assert select_probability_model(loss) == "elo"

    selected = develop(games).selection
    metadata = json.loads(json.dumps(selected.metadata()))
    assert FrozenSelection.from_metadata(metadata) == selected
    metadata["protocol"]["holdout_season"] = 2022
    with pytest.raises(ValueError, match="protocol"):
        FrozenSelection.from_metadata(metadata)


def test_holdout_cli_scores_once_and_develop_reads_only_earlier_seasons(games, monkeypatch, tmp_path):
    seasons_read = []

    def snapshot(_path, seasons):
        seasons_read.append(seasons)
        return [game for game in games if game.season_end_year in seasons]

    monkeypatch.setattr(backtest, "_snapshot", snapshot)
    backtest.main(["develop", "--output-dir", str(tmp_path)])
    selection = tmp_path / "selection.json"
    backtest.main(["holdout", "--selection", str(selection)])
    with pytest.raises(SystemExit) as repeated:
        backtest.main(["holdout", "--selection", str(selection)])
    assert repeated.value.code == 1
    assert seasons_read == [(2019, 2020, 2021, 2022), (2019, 2020, 2021, 2022, 2023)]

    with (tmp_path / "holdout" / "games.csv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 6
    assert {row["season_end_year"] for row in rows} == {"2023"}
    assert rows[0]["information_cutoff"] == rows[0]["game_date"]
    assert rows[0]["rest_diff"] == ""
    assert all((tmp_path / "holdout" / name).is_file() for name in ("metrics.json", "model_parameters.json"))


def test_snapshot_rejects_an_unpinned_file(tmp_path):
    snapshot = tmp_path / "bad.csv"
    snapshot.write_text("unverified snapshot", encoding="utf-8")
    with pytest.raises(ValueError, match="checksum"):
        backtest._snapshot(snapshot, backtest.DEVELOPMENT_SEASONS)


def test_holdout_retry_after_publish_failure(games, monkeypatch, tmp_path):
    decision = tmp_path / "selection.json"
    decision.write_text(json.dumps(develop(games).selection.metadata()), encoding="utf-8")
    monkeypatch.setattr(backtest, "_snapshot", lambda _path, _seasons: games)
    original_write = backtest._write_json

    def fail_metrics(path, value):
        if path.name == "metrics.json":
            raise OSError("synthetic disk write failure")
        original_write(path, value)

    with monkeypatch.context() as failing:
        failing.setattr(backtest, "_write_json", fail_metrics)
        with pytest.raises(SystemExit) as failure:
            backtest.main(["holdout", "--selection", str(decision)])
        assert failure.value.code == 1
    assert set(tmp_path.iterdir()) == {decision}

    backtest.main(["holdout", "--selection", str(decision)])
    assert {path.name for path in (tmp_path / "holdout").iterdir()} == {
        "games.csv", "metrics.json", "model_parameters.json",
    }
