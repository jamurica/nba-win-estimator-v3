import csv
import json
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta

import numpy as np

from nba_win_estimator import v40_experiment
from nba_win_estimator.current_model import FrozenV3Forecast
from nba_win_estimator.data import Game
from nba_win_estimator.features import EloConfig, FeatureRow


@dataclass(frozen=True)
class Possessions:
    possessions: float
    home_efficiency: float
    away_efficiency: float


class FrozenBenchmark:
    elo_config = EloConfig()

    def predict_many(self, rows):
        return [FrozenV3Forecast({}, {"margin_normal": 0.6}, 4, 220, 4, 220) for _ in rows]


def _synthetic_protocol_history():
    rows = []
    labels = {}
    date_counts = {2019: 15, 2020: 15, 2021: 15, 2022: 15, 2023: 16, 2024: 16, 2025: 45, 2026: 5}
    for season, count in date_counts.items():
        for day in range(count):
            for slot in range(4):
                points = (90 + (slot * 6 + day * 2 + season) % 38,
                          92 + (slot * 8 + day * 7 + season * 2) % 41)
                home, away = points
                home += int(home == away)
                fixture = f"synthetic-{season}-{day}-{slot}"
                game_date = date(season - 1, 10, 10) + timedelta(days=day)
                game = Game(fixture, season, game_date, "BOS", "PHI", home, away)
                pace = 90 + day % 10
                labels[fixture] = Possessions(pace, home / pace, away / pace)
                rows.append(FeatureRow(game, {
                    "elo_diff": (slot + day % 6) * 25 - 90, "advanced_ready": 1,
                    "league_pace_48": 98, "league_off_rating": 110,
                    "home_pace_48_season": pace, "away_pace_48_season": pace + 2,
                    "home_off_rating_season": 105, "away_off_rating_season": 102,
                    "home_def_rating_season": 110, "away_def_rating_season": 111,
                }, 0.5))
    return rows, labels


def _read_metrics(path):
    with path.open(newline="", encoding="utf-8") as file:
        return {(row["cohort"], row["variant"], row["phase"]): row for row in csv.DictReader(file)}


def test_fusion_calibration_and_replay_stay_label_isolated(tmp_path, monkeypatch):
    rows, labels = _synthetic_protocol_history()
    monkeypatch.setattr(v40_experiment, "TUNING_GRID", {"M1": (10,), "M2": (40,), "M3": (25,), "M4": (2,)})
    monkeypatch.setattr(v40_experiment, "_features", lambda: (("elo_diff", "home_pace_48_season"), {}))
    model = FrozenBenchmark()
    moment = datetime(2026, 12, 3, 12, tzinfo=UTC)
    original = v40_experiment.fit_run(rows, labels, model, tmp_path / "original", as_of=moment)
    revised_rows = [replace(row, game=replace(row.game, home_score=row.game.home_score + 40))
                    if row.game.season_end_year == 2026 else row for row in rows]
    changed = v40_experiment.fit_run(revised_rows, labels, model, tmp_path / "changed", as_of=moment)
    assert original.parameters_sha256 == changed.parameters_sha256
    assert original.model_version == changed.model_version
    summary = json.loads((tmp_path / "original" / "summary.json").read_bytes())
    assert all(fold["fit_end"] < fold["oos_from"] for fold in summary["fusion"]["folds"])
    assert summary["fusion"]["folds"][-1]["oos_through"] < summary["calibration"]["from"]
    assert original.training_cutoff.isoformat() == summary["calibration"]["through"]
    assert summary["metadata"]["training"]["end"] < summary["calibration"]["from"]
    key = ("retrospective_2025_26", "ensemble", "all")
    before = _read_metrics(tmp_path / "original" / "model_comparison.csv")
    after = _read_metrics(tmp_path / "changed" / "model_comparison.csv")
    assert before[key]["games"] == after[key]["games"] == "20"
    assert before[key]["mae_home_points"] != after[key]["mae_home_points"]
    assert before["retrospective_2025_26", "elo", "all"]["mae_home_points"] == ""

    pit = summary["evaluation"]["total_calibration"]
    assert set(pit) == {"retrospective_2025_26"}
    cohort = pit["retrospective_2025_26"]
    assert cohort["games"] == 20 and len(cohort["bins"]) == v40_experiment.PIT_BINS
    assert sum(item["count"] for item in cohort["bins"]) == 20
    assert 0 <= cohort["coverage_95"] <= 1 and cohort["coverage_80"] <= cohort["coverage_95"]
    revised = json.loads((tmp_path / "changed" / "summary.json").read_bytes())["evaluation"]["total_calibration"]
    shifted = revised["retrospective_2025_26"]["mean_signed_error"] - cohort["mean_signed_error"]
    assert abs(shifted - 40) < 1e-9
    with (tmp_path / "original" / v40_experiment.TOTAL_CALIBRATION_FILE).open(newline="", encoding="utf-8") as file:
        exported = list(csv.DictReader(file))
    assert [int(row["bin"]) for row in exported] == list(range(1, 11))
    assert {row["model_version"] for row in exported} == {original.model_version}


def test_total_pit_pools_retrospective_cohorts_only():
    shifts = np.arange(-10.0, 11.0)  # Calibration total residuals from -10 to +10 points.
    predicted = np.full((len(shifts), 2), 100.0)
    calibration = v40_experiment.ScoreCalibration.fit(
        predicted, predicted + np.column_stack((shifts, np.zeros_like(shifts))), "normal")
    points = np.array([[100.0, 100.0]] * 6)
    actual = np.array([[100.0, 100.0], [105.0, 100.0], [95.0, 100.0], [100.0, 100.0], [120.0, 120.0], [0.0, 0.0]])
    cohorts = ["retrospective_2025_26"] * 2 + ["retrospective_2026_27_seen"] * 2 + ["replay_after_freeze_2026_27"] * 2
    common = np.array([True, True, True, False, True, True])
    summary = v40_experiment._total_calibration(calibration, points, actual, cohorts, common)
    assert set(summary) == {"retrospective_2025_26", "retrospective_2026_27_seen", "retrospective_all"}
    assert summary["retrospective_all"]["games"] == 3
    assert summary["retrospective_2026_27_seen"]["mean_signed_error"] == -5
    assert summary["retrospective_2025_26"]["coverage_95"] == 1.0
    np.testing.assert_allclose(calibration.total_pit(points[:3].sum(axis=1), actual[:3].sum(axis=1)),
                               [11.5 / 22, 16.5 / 22, 6.5 / 22])
    legacy = replace(calibration, residual_total=None, total_bias=None)
    assert v40_experiment._total_calibration(legacy, points, actual, cohorts, common) == {}


def test_first_market_capable_candidate_reruns_the_fixed_protocol(monkeypatch, tmp_path):
    from nba_win_estimator import v40_workflow

    class Stored:
        def __init__(self, capable):
            self.supports_market_totals = capable

    registered = {}
    monkeypatch.setattr(v40_workflow, "ensemble_versions", lambda data: tuple(registered))
    monkeypatch.setattr(v40_workflow, "load_ensemble_version", lambda data, version: registered[version])
    assert v40_workflow.ensemble_protocol(tmp_path) == "v40-fixed"
    registered["v40-ensemble-20250413-aaaaaaaaaaaaaaaa"] = Stored(False)
    assert v40_workflow.ensemble_protocol(tmp_path) == "v40-fixed"
    registered["v40-ensemble-20250413-bbbbbbbbbbbbbbbb"] = Stored(True)
    assert v40_workflow.ensemble_protocol(tmp_path) == "v40-periodic"


def test_total_calibration_view_collects_registered_versions(tmp_path):
    from nba_win_estimator.forecast_ledger import write_csv
    from nba_win_estimator.v40_live import (
        TOTAL_CALIBRATION_COLUMNS,
        TOTAL_CALIBRATION_VIEW,
        write_total_calibration_view,
    )

    research = tmp_path / "research"
    write_total_calibration_view(tmp_path, research)
    with (tmp_path / TOTAL_CALIBRATION_VIEW).open(newline="", encoding="utf-8") as file:
        assert next(csv.reader(file)) == list(TOTAL_CALIBRATION_COLUMNS)
    for version in ("b", "a"):
        write_csv(research / f"{version}.csv", TOTAL_CALIBRATION_COLUMNS,
                  [{"cohort": "retrospective_2025_26", "model_version": version, "bin": 1}])
    write_total_calibration_view(tmp_path, research)
    with (tmp_path / TOTAL_CALIBRATION_VIEW).open(newline="", encoding="utf-8") as file:
        assert [row["model_version"] for row in csv.DictReader(file)] == ["a", "b"]
