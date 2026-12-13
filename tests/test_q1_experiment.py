import json
from dataclasses import dataclass, replace
from datetime import date, timedelta
from functools import cache

import numpy as np
import pytest

from nba_win_estimator import q1_experiment
from nba_win_estimator.data import Game
from nba_win_estimator.features import FeatureRow
from nba_win_estimator.q1_data import Q1Label
from nba_win_estimator.q1_experiment import (
    Inputs,
    _calibration_rows,
    _cohort,
    develop,
    development_fingerprint,
    holdout,
    read_selection,
    select_operational,
    select_ridge,
    v4_points,
)
from nba_win_estimator.q1_features import build_q1_rows
from nba_win_estimator.q1_model import Q1Ridge
from nba_win_estimator.v40_model import MODEL_NAMES, ScoreCalibration

TEAMS = ("BOS", "NYK", "MIA", "ATL", "CHI", "DET")


@dataclass(frozen=True)
class Projection:
    projected_home_points: float
    projected_away_points: float


class FrozenStub:
    parameters_sha256 = "f" * 64

    def predict_many(self, rows):
        return [Projection(112.0 + row.features["home_elo"] / 1000, 108.0) for row in rows]


class ComponentStub:
    def predict(self, rows):
        return np.asarray([[113.0, 109.0 - row.features["away_elo"] / 1000] for row in rows]).reshape(-1, 2)


class FusionStub:
    def combine(self, stack):
        return stack.mean(axis=1)


@dataclass(frozen=True)
class EnsembleStub:
    models: dict
    fusion: FusionStub
    metadata: dict


ENSEMBLE = EnsembleStub(dict.fromkeys(MODEL_NAMES, ComponentStub()), FusionStub(),
                        {"training": {"end": "2024-12-31"}})


def _season_games(year):
    games = []
    start = date(year - 1, 10, 20)
    for day in range(60):
        for slot in range(3):
            home, away = TEAMS[(day + slot) % 6], TEAMS[(day + 2 * slot + 3) % 6]
            if home == away:
                away = TEAMS[(TEAMS.index(home) + 1) % 6]
            games.append(Game(f"s{year}-{day}-{slot}", year, start + timedelta(days=2 * day), home, away, 0, 0))
    return games


OWN_EFFECT = {0: 0.0, 1: -1.0, 2: -2.5}


@cache
def _synthetic():
    """Eight seasons of fixtures; each team loses 1 or 2.5 Q1 points with 1 or 2+ missing core players."""
    generator = np.random.default_rng(11)
    games, labels, rows = [], {}, []
    for year in range(2020, 2028):
        for index, game in enumerate(_season_games(year)):
            buckets = tuple(int(value) for value in generator.choice(3, size=2, p=(0.55, 0.3, 0.15)))
            noise = generator.integers(-5, 6, size=2)
            home_q1 = int(round(29 + noise[0] + OWN_EFFECT[buckets[0]]))
            away_q1 = int(round(27 + noise[1] + OWN_EFFECT[buckets[1]]))
            game = replace(game, home_score=4 * home_q1 + 3, away_score=4 * away_q1 + 1)
            games.append(game)
            labels[game.game_id] = Q1Label(game.game_id, home_q1, away_q1, (home_q1,), (away_q1,), str(index),
                                           "schedule_identity", "0" * 64)
            rows.append(FeatureRow(game, {
                "home_elo": 1500.0 + 10 * TEAMS.index(game.home_team_id), "away_elo": 1500.0,
                "home_games_played": index // 6, "away_games_played": index // 6,
                "home_missing_bucket": buckets[0], "away_missing_bucket": buckets[1],
                "home_missing_core": buckets[0], "away_missing_core": buckets[1],
                "home_top2_missing": int(buckets[0] == 2), "away_top2_missing": 0,
                "home_missing_share": 0.1 * buckets[0], "away_missing_share": 0.1 * buckets[1],
            }, 0.5))
    built = build_q1_rows(rows, labels)
    start = min(game.game_date for game in games if game.season_end_year == 2025)
    return games, built, labels, start


def _inputs(*, development_only):
    games, rows, labels, start = _synthetic()
    if development_only:
        rows = [row for row in rows if row.game.game_date < start]
        games = [game for game in games if game.game_date < start]
    return Inputs(games, rows, labels, {}, None, None, FrozenStub(), start, {"synthetic": True})


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(q1_experiment, "EFFECT_BOOTSTRAP", 20)
    monkeypatch.setattr(q1_experiment, "GBM_DEPTHS", (2,))


def test_development_folds_fit_only_on_earlier_dates(monkeypatch, fast):
    seen = []
    original = Q1Ridge.fit.__func__

    def recording(cls, rows, labels, variant, alpha):
        seen.append(max(row.game.game_date for row in rows))
        return original(cls, rows, labels, variant, alpha)

    monkeypatch.setattr(q1_experiment.Q1Ridge, "fit", classmethod(recording))
    inputs = _inputs(development_only=True)
    selection, comparison = develop(inputs)
    starts = {fold["test_season_end_year"]: date.fromisoformat(fold["test_start"]) for fold in selection["folds"]}
    assert max(seen) < starts[2024] and min(seen) < starts[2023]
    assert all(date.fromisoformat(fold["fit_end"]) < date.fromisoformat(fold["test_start"])
               for fold in selection["folds"])
    assert {row["cohort"] for row in comparison} == {"development_2022_23", "development_2023_24", "development_pooled"}
    assert selection["ridge_operational"] in ("both_abs_bucket", "both_abs_bucket_top2")
    assert set(selection["absence_offsets"]["offsets"]) == {"own_missing_1", "own_missing_2plus",
                                                           "opp_missing_1", "opp_missing_2plus"}
    leaking = replace(inputs, rows=_inputs(development_only=False).rows)
    with pytest.raises(ValueError, match="must not read games from the calibration season"):
        develop(leaking)


def test_boosting_runs_only_when_ridge_clearly_beats_b2(monkeypatch, fast):
    inputs = _inputs(development_only=True)
    selection, _ = develop(inputs)
    gbm = selection["gbm"]
    assert gbm["gate"]["confidence_interval_95"][1] < 0 and gbm["passed"]
    assert gbm["variant"] == selection["ridge_operational"] and gbm["depth"] == 2
    monkeypatch.setattr(q1_experiment, "_block_interval", lambda rows, deltas, indices: None)
    closed, comparison = develop(inputs)
    assert not closed["gbm"]["passed"] and closed["gbm"]["depth"] is None
    assert not any(row["model"].startswith("GBM") for row in comparison)


def test_ridge_choice_prefers_simpler_variant_within_tolerance():
    assert select_ridge({"fg": 4.700, "q1": 4.705, "both": 4.695, "both_abs_bucket": 4.692}) == "fg"
    assert select_ridge({"fg": 4.75, "q1": 4.72, "both": 4.70, "both_abs_bucket": 4.692}) == "both"
    assert select_ridge({"fg": 4.75, "q1": 4.72, "both": 4.70, "both_abs_bucket": 4.68}) == "both_abs_bucket"
    assert select_operational({"both_abs_bucket": 4.70, "both_abs_bucket_top2": 4.695}) == "both_abs_bucket"
    assert select_operational({"both_abs_bucket": 4.70, "both_abs_bucket_top2": 4.68}) == "both_abs_bucket_top2"


def _freeze(tmp_path, fast):
    selection, _ = develop(_inputs(development_only=True))
    folder = tmp_path / "development"
    folder.mkdir()
    (folder / "development_comparison.csv").write_text("frozen\n", encoding="utf-8")
    selection["artifacts"] = q1_experiment._artifacts(folder, "selection.json")
    (folder / "selection.json").write_text(json.dumps(selection), encoding="utf-8")
    return folder


def test_frozen_selection_rejects_tampering_and_changed_inputs(tmp_path, fast):
    folder = _freeze(tmp_path, fast)
    full = _inputs(development_only=False)
    assert development_fingerprint(full) == development_fingerprint(_inputs(development_only=True))
    selection, digest = read_selection(folder, full)
    assert len(digest) == 64 and selection["development_cutoff"] == full.calibration_start.isoformat()
    labels = dict(full.labels)
    first = next(iter(labels))
    labels[first] = replace(labels[first], home_q1=labels[first].home_q1 + 1)
    with pytest.raises(ValueError, match="inputs changed"):
        read_selection(folder, replace(full, labels=labels))
    (folder / "development_comparison.csv").write_text("edited\n", encoding="utf-8")
    with pytest.raises(ValueError, match="artifacts differ"):
        read_selection(folder, full)
    body = json.loads((folder / "selection.json").read_text(encoding="utf-8"))
    body["protocol"] = {**body["protocol"], "tie_points": 0.5}
    (folder / "selection.json").write_text(json.dumps(body), encoding="utf-8")
    with pytest.raises(ValueError, match="different protocol"):
        read_selection(folder, full)


def test_holdout_fits_before_calibration_and_keeps_v4_out_of_sample(tmp_path, fast):
    selection, _ = develop(_inputs(development_only=True))
    inputs = _inputs(development_only=False)
    result = holdout(inputs, selection, ENSEMBLE)
    summary = result["summary"]
    assert date.fromisoformat(summary["fit"]["end"]) < inputs.calibration_start
    assert summary["calibration"]["v4_out_of_sample_from"] == "2025-01-01"
    early = [row for row in result["forecasts"] if row["game_date"] < "2025-01-01"]
    assert early and all(row["B0|home"] == "" for row in early)
    assert all(row["Ridge[q1]|home"] != "" for row in result["forecasts"])
    assert summary["calibration"]["games"]["B0"] < summary["calibration"]["games"]["B0-v3"]
    assert {row["cohort"] for row in result["comparison"]} == {
        "calibration_2024_25", "report_2025_26", "report_2026_27_seen", "report_all"}
    assert {row["reference"] for row in result["bootstrap"]} == {"B0", "B0-v3"}
    assert any(row["analysis"] == "ridge_total_effect" for row in result["effects"])
    assert summary["verdict"] and all(row["reference"] == "B0" for row in summary["verdict"])
    scenarios = [row for row in result["scenarios"] if row["fixture_id"] == result["scenarios"][0]["fixture_id"]]
    b0 = {row["total_q1"] for row in scenarios if row["model"] == "B0"}
    shifted = {(row["home_bucket"], row["away_bucket"]): row["total_q1"] for row in scenarios if row["model"] == "B0+A"}
    assert len(b0) == 1 and len(shifted) == 9 and len(set(shifted.values())) > 1


def test_absence_effects_recover_the_synthetic_shift_deterministically(fast):
    rows = q1_experiment._evaluation_rows(_inputs(development_only=True))
    labels = _synthetic()[2]
    first = q1_experiment._absence_effects(rows, labels, "both_abs_bucket", 10.0)
    assert first == q1_experiment._absence_effects(rows, labels, "both_abs_bucket", 10.0)
    effects = {(row["analysis"], row["term"], row["bucket"]): row for row in first}
    for term, expected in (("own_missing_1", -1.0), ("own_missing_2plus", -2.5),
                           ("opp_missing_1", 0.0), ("opp_missing_2plus", 0.0)):
        row = effects[("ridge_coefficient", term, "")]
        assert row["estimate"] == pytest.approx(expected, abs=0.6)
        assert row["ci_low"] <= row["estimate"] <= row["ci_high"]
    total = effects[("ridge_total_effect", "q1_total", "2+")]
    assert total["estimate"] == pytest.approx(effects[("ridge_coefficient", "own_missing_2plus", "")]["estimate"]
                                              + effects[("ridge_coefficient", "opp_missing_2plus", "")]["estimate"])


def test_calibration_summary_reports_coverage_pit_and_push():
    generator = np.random.default_rng(3)
    predictions = np.full((400, 2), 28.0)
    actual = np.round(predictions + generator.normal(0, 6, size=(400, 2)))
    calibration = ScoreCalibration.fit(predictions[:200], actual[:200], "normal")
    row, bins = _calibration_rows("B0", calibration, predictions[200:], actual[200:], "report_all", "v4_common", 200)
    assert 0.7 < row["coverage_total_80"] <= 1 and 0.88 < row["coverage_total_95"] <= 1
    assert len(bins) == 10 and sum(item["count"] for item in bins) == 200
    totals = actual[200:].sum(axis=1)
    line = np.floor(calibration.fair_total(56.0) + 0.5)
    assert row["observed_push"] == pytest.approx(np.mean(totals == line))
    assert 0 < row["predicted_push"] < 0.2
    assert row["mean_signed_error_total"] == pytest.approx(float(np.mean(totals - 56.0)))


def test_cohorts_and_v4_window():
    games, rows, _, _ = _synthetic()
    assert {_cohort(row) for row in rows if row.game.season_end_year >= 2025} == {
        "calibration_2024_25", "report_2025_26", "report_2026_27_seen"}
    sample = [row for row in rows if row.game.season_end_year == 2025]
    points = v4_points(ENSEMBLE, sample)
    before = np.asarray([row.game.game_date < date(2025, 1, 1) for row in sample])
    assert np.isnan(points[before]).all() and np.isfinite(points[~before]).all()
