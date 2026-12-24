"""Synthetic checks of the recalibration study: mappings, shrink pricing, the w grid, the switch rule and alarms."""

import math
from datetime import date, timedelta

import numpy as np
import pytest
from scipy.special import ndtr

from nba_win_estimator import recalibration_study as study
from nba_win_estimator.recalibration_forecasts import Cache, Season, inputs_hash
from nba_win_estimator.v40_model import ScoreCalibration, empirical_line_probabilities


def _calibration(method: str = "normal", seed: int = 0) -> ScoreCalibration:
    rng = np.random.default_rng(seed)
    predictions = rng.normal(110, 5, size=(200, 2))
    actual = predictions + rng.normal(0, 10, size=(200, 2))
    return ScoreCalibration.fit(predictions, actual, method if method != "sigmoid" else "normal")


def test_block_normal_is_the_issued_normal_method():
    calibration = _calibration()
    margins = np.linspace(-20, 20, 9)
    values = study.a1_probabilities(margins, calibration, None, None)
    assert np.allclose(values["P0 Issued"], values["P1 Block normal"])
    expected = ndtr((margins + calibration.margin_bias) / calibration.margin_sigma)
    assert np.allclose(values["P1 Block normal"], expected)


def test_pooled_sigmoid_on_calibrated_data_has_slope_near_one():
    rng = np.random.default_rng(1)
    calibration = _calibration()
    margins = rng.normal(0, 8, 20000)
    truth = ndtr((margins + calibration.margin_bias) / calibration.margin_sigma)
    outcomes = (rng.random(20000) < truth).astype(float)
    sigmoid = study.pooled_sigmoid([(margins, calibration, outcomes)])
    assert abs(sigmoid.slope - 1) < 0.08 and abs(sigmoid.intercept) < 0.05


def test_pooled_normal_uses_mean_and_population_sd():
    bias, sigma = study.pooled_normal(np.array([0.0, 0.0, 0.0, 0.0]), np.array([1.0, 3.0, -1.0, 1.0]))
    assert bias == 1.0 and math.isclose(sigma, np.std([1.0, 3.0, -1.0, 1.0]))


def test_loglik_matrix_matches_the_production_empirical_rule():
    rng = np.random.default_rng(2)
    shape = rng.normal(1.5, 18, 300)
    lines = np.array([220.5, 221.0, 215.5, 230.0])
    forecasts = np.array([224.0, 218.0, 215.0, 236.5])
    over = np.array([True, False, True, False])
    grid = np.array([0.0, 0.37, 1.0])
    matrix = study.nopush_loglik_matrix(shape, forecasts - lines, lines, over, grid)
    centred = shape - np.median(shape)
    for i, line in enumerate(lines):
        for k, w in enumerate(grid):
            p_over, p_under, _ = empirical_line_probabilities(centred, line + w * (forecasts[i] - line), line)
            p = p_over / (p_over + p_under)
            assert math.isclose(matrix[i, k], math.log(p) if over[i] else math.log1p(-p), abs_tol=1e-12)


def test_zero_weight_gives_a_coin_flip_on_half_lines():
    shape = np.arange(-50.5, 51, dtype=float)  # symmetric, median 0, no residual at the median
    matrix = study.nopush_loglik_matrix(shape, np.array([7.0]), np.array([220.5]), np.array([True]), np.array([0.0]))
    assert math.isclose(matrix[0, 0], math.log(0.5), abs_tol=1e-12)


def test_fit_w_recovers_signal_and_ties_take_the_smaller_weight():
    rng = np.random.default_rng(3)
    n = 4000
    shape = rng.normal(0, 18, 500)
    gaps = rng.normal(0, 6, n)
    lines = np.full(n, 220.5)
    informative = (rng.normal(0, 18, n) + gaps) > 0
    noise = rng.random(n) < 0.5
    w_signal = study.fit_w([study.nopush_loglik_matrix(shape, gaps, lines, informative, study.W_GRID)])
    w_noise = study.fit_w([study.nopush_loglik_matrix(shape, gaps, lines, noise, study.W_GRID)])
    assert w_signal > 0.7 and w_noise < 0.3
    flat = np.zeros((3, len(study.W_GRID)))
    assert study.fit_w([flat]) == 0.0


def _row(variant, ll, ll_holm, brier):
    return {"variant": variant, "log_loss": {"difference": ll, "p_holm": ll_holm}, "brier": {"difference": brier}}


def test_switch_rule_requires_threshold_brier_and_holm():
    rows = [_row("A", -0.003, 0.01, 0.0), _row("B", -0.0019, 0.001, 0.0), _row("C", -0.01, 0.2, 0.0),
            _row("D", -0.01, 0.001, 0.0006)]
    summaries = {"A": {"log_loss": 0.60}, "B": {"log_loss": 0.601}, "C": {"log_loss": 0.59}, "D": {"log_loss": 0.59}}
    decision = study.decide(rows, summaries, "REF", ("B", "A", "C", "D"))
    assert decision["choice"] == "A" and decision["qualified"] == ["A"]
    none = study.decide(rows[1:3], summaries, "REF", ("B", "C"))
    assert none["choice"] == "REF"


def test_switch_rule_prefers_the_simpler_variant_within_the_tie_margin():
    rows = [_row("simple", -0.003, 0.01, 0.0), _row("complex", -0.0033, 0.01, 0.0)]
    summaries = {"simple": {"log_loss": 0.6003}, "complex": {"log_loss": 0.6000}}
    assert study.decide(rows, summaries, "REF", ("simple", "complex"))["choice"] == "simple"


def test_paired_difference_has_block_interval_and_p():
    start = date(2024, 10, 22)
    days = [start + timedelta(days=i // 5) for i in range(800)]
    first = np.full(800, 0.6)
    second = np.full(800, 0.7)
    result = study.paired(days, first, second)
    assert math.isclose(result["difference"], -0.1) and result["blocks"] >= 8
    assert result["ci"][1] < 0 and result["p"] == pytest.approx(1 / 2000)


def test_alarm_windows_and_episodes():
    start = date(2025, 1, 1)
    values = [(start + timedelta(days=i), 10.0 if i < 120 else 20.0) for i in range(200)]
    assert study.window_fires(values, start + timedelta(days=50), 10.0, 5.0) is None
    assert study.window_fires(values, start + timedelta(days=110), 10.0, 5.0) is False
    assert study.window_fires(values, start + timedelta(days=199), 10.0, 5.0) is True
    assert study.episodes([False, True, True, False, True]) == 2


def test_output_must_lie_outside_the_data_directory(tmp_path):
    with pytest.raises(ValueError, match="outside the data directory"):
        study.run(tmp_path, tmp_path / "out", None, study.datetime.now(study.UTC))


def test_season_cache_round_trip(tmp_path):
    value = Season(2024, "G", ["a", "b"], [date(2024, 1, 1), date(2024, 1, 2)], np.array([[100.0, 99.0], [90, 95]]),
                   {"ensemble": np.array([[101.0, 98.0], [np.nan, np.nan]])}, {"strategy": "shared"}, None, {"x": 1})
    cache = Cache(tmp_path, "code", "inputs")
    assert cache.get("G", 2024) is None
    cache.put(value)
    restored = cache.get("G", 2024)
    assert restored.game_ids == value.game_ids and restored.dates == value.dates
    assert np.array_equal(restored.available, np.array([True, False]))
    assert Cache(tmp_path, "other", "inputs").get("G", 2024) is None


def test_inputs_hash_changes_with_a_feature():
    class Game:
        def __init__(self, score):
            self.game_id, self.game_date, self.home_team_id, self.away_team_id = "g", date(2024, 1, 1), "BOS", "NYK"
            self.home_score, self.away_score, self.stage, self.neutral_site = score, 100, "regular", False

    class Row:
        def __init__(self, score, feature):
            self.game, self.features = Game(score), {"x": feature}

    assert inputs_hash([Row(101, 1.0)], {}) != inputs_hash([Row(101, 2.0)], {})


def test_provenance_sees_changes_in_src_and_tests_and_hashes_the_callers_file(tmp_path):
    import hashlib
    import subprocess

    package = tmp_path / "src" / "package"
    package.mkdir(parents=True)
    (tmp_path / "tests").mkdir()
    caller, check = package / "some_study.py", tmp_path / "tests" / "test_some.py"
    caller.write_text("A = 1\n")
    check.write_text("B = 1\n")

    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.org", *args], cwd=tmp_path, check=True,
                       capture_output=True)

    try:
        git("init")
        git("add", "src", "tests")
        git("commit", "-m", "start")
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git is not available")
    clean = study.provenance(caller)
    assert clean["git_dirty"] is False and len(clean["git_head"]) == 40
    assert clean["study_file"] == "some_study.py"
    assert clean["study_file_sha256"] == hashlib.sha256(caller.read_bytes()).hexdigest()
    (tmp_path / "notes.txt").write_text("outside src and tests")
    assert study.provenance(caller)["git_dirty"] is False
    check.write_text("B = 2\n")  # a change in tests only
    assert study.provenance(caller)["git_dirty"] is True
    check.write_text("B = 1\n")
    (package / "new_module.py").write_text("C = 1\n")  # an untracked file in src
    assert study.provenance(caller)["git_dirty"] is True


def test_provenance_does_not_call_an_unknown_state_clean(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    caller = tmp_path / "some_study.py"
    caller.write_text("A = 1\n")
    found = study.provenance(caller)
    assert found["git_head"] is None and found["git_dirty"] is None
