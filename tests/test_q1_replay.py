"""The Q1 fit checks the ensemble against the box-score snapshots recorded in its artifact."""

from dataclasses import dataclass, replace
from datetime import date, timedelta
from types import SimpleNamespace

import numpy as np
import pytest
from test_v40_data import _fixture, _rows, _schedule

from nba_win_estimator import q1_experiment, v40_data
from nba_win_estimator.data import Game
from nba_win_estimator.features import FeatureRow
from nba_win_estimator.q1_experiment import recorded_replay
from nba_win_estimator.v40_data import load_advanced

START = date(2026, 11, 1)
HISTORY = [Game(f"g{index}", 2027, START + timedelta(days=index), "BOS", "PHI", 110 + index % 7, 100 + index % 5)
           for index in range(30)]
CUTOFF = HISTORY[19].game_date


@dataclass
class Ensemble:
    metadata: dict
    calibrations: dict
    training_cutoff: date = CUTOFF
    elo_config: object = None


def _matrix(games, pace, config=None):
    """Rows whose only feature is the pace taken from the box scores."""
    return [FeatureRow(game, {"pace": pace[game.game_id]}, 0.5) for game in games if game.game_id in pace]


def _points(ensemble, rows, history=None):
    return np.asarray([[row.features["pace"], row.features["pace"]] for row in rows], dtype=float).reshape(-1, 2)


@pytest.fixture
def boxes(monkeypatch):
    """Paces per snapshot version: the release later revised two games of the block."""
    original = {game.game_id: 105.0 + index for index, game in enumerate(HISTORY)}
    versions = {"original": original, "revised": {**original, "g3": 108.25, "g25": 10.0, "g7": 111.999}}

    def load(data_dir, games, *, recorded=None):
        return SimpleNamespace(games=versions[(recorded or {"2027": "revised"})["2027"]])

    monkeypatch.setattr(q1_experiment, "load_advanced", load)
    monkeypatch.setattr(q1_experiment, "build_matrix", _matrix)
    monkeypatch.setattr(q1_experiment, "ensemble_points", _points)
    monkeypatch.setattr(q1_experiment, "eligible", lambda row: True)
    monkeypatch.setattr(q1_experiment, "advanced_ready", lambda row: True)
    return versions


def _ensemble(boxes, *, provenance=True, shift=0.0):
    errors = np.sort([game.home_score + game.away_score - 2 * boxes["original"][game.game_id]
                      for game in HISTORY[:20]])
    errors[4] += shift
    metadata = {"training": {"end": (START - timedelta(days=1)).isoformat()}}
    if provenance:
        metadata["provenance"] = {"team_boxscores": {"2027": "original"}}
    return Ensemble(metadata, {"ensemble": SimpleNamespace(residual_total=errors)})


def test_replay_passes_on_the_recorded_snapshots_and_reports_the_revision(tmp_path, boxes):
    current = _matrix(HISTORY, boxes["revised"])
    ensemble = _ensemble(boxes)
    assert not q1_experiment.replay_check(ensemble, current)["identical"]
    result = recorded_replay(tmp_path, ensemble, HISTORY, current)
    assert result["identical"] and result["max_abs_difference"] == 0 and result["box_scores"] == "recorded"
    # The revised game after the cutoff is outside the block.
    assert result["revision"] == {"games": 20, "changed_games": 2, "added_games": 0, "removed_games": 0,
                                  "max_abs_total": pytest.approx(0.5), "mean_abs_total": pytest.approx(0.502 / 20)}


def test_a_real_replay_difference_still_fails(tmp_path, boxes):
    current = _matrix(HISTORY, boxes["original"])
    result = recorded_replay(tmp_path, _ensemble(boxes, shift=1e-4), HISTORY, current)
    assert not result["identical"] and result["max_abs_difference"] == pytest.approx(1e-4)
    assert result["revision"]["changed_games"] == 0


def test_an_artifact_without_recorded_snapshots_uses_the_current_files(tmp_path, boxes):
    ensemble = _ensemble(boxes, provenance=False)
    passed = recorded_replay(tmp_path, ensemble, HISTORY, _matrix(HISTORY, boxes["original"]))
    assert passed["identical"] and passed["box_scores"] == "current" and "revision" not in passed
    assert not recorded_replay(tmp_path, ensemble, HISTORY, _matrix(HISTORY, boxes["revised"]))["identical"]


def test_recorded_manifests_replace_the_current_ones(tmp_path, monkeypatch):
    seen = []

    def content(root, asset, kind, season):
        seen.append(asset["sha256"])
        return b""

    monkeypatch.setattr(v40_data, "_bytes", content)
    monkeypatch.setattr(v40_data, "_csv_rows", lambda raw: _rows())
    monkeypatch.setattr(v40_data, "_schedules", lambda path, season: {"1111": _schedule()})
    recorded = {"2026": {"assets": {"boxes": {"sha256": "a" * 64}, "schedule": {"sha256": "b" * 64}}}}
    game = _fixture()
    # No current manifest exists, and a season the artifact did not record stays without box scores.
    advanced = load_advanced(tmp_path, [game, replace(game, game_id="old", season_end_year=2025,
                                                      game_date=date(2024, 11, 12))], recorded=recorded)
    assert seen == ["a" * 64, "b" * 64] and set(advanced.games) == {"verified:0"}
    assert advanced.summary["snapshots"] == recorded
    assert load_advanced(tmp_path, [game]).games == {}
