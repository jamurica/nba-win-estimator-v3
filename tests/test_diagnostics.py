from datetime import date, timedelta

import pytest

from nba_win_estimator.diagnostics import paired_block_interval, summarize_uncertainty


def test_paired_blocks_keep_same_day_games_together_and_weight_game_means():
    start = date(2022, 10, 18)
    dates = [start, start, start + timedelta(days=14)]
    result = paired_block_interval(dates, [-1.0, -3.0, 4.0])

    assert result.blocks == 2
    assert result.difference == pytest.approx(0.0)
    assert result.lower == pytest.approx(-2.0)
    assert result.upper == pytest.approx(4.0)


def test_missing_block_support_and_nonfinite_losses_are_explicit():
    start = date(2022, 10, 18)
    result = paired_block_interval([start, start + timedelta(days=13)], [0.1, 0.3])

    assert result.blocks == 1
    assert result.difference == pytest.approx(0.2)
    assert result.lower is None and result.upper is None
    with pytest.raises(ValueError, match="finite"):
        paired_block_interval([start], [float("nan")])


def test_uncertainty_compares_identical_forecasts_and_paired_point_errors():
    row = {
        "season_end_year": "2023",
        "game_date": "2022-10-18",
        "observed_home_win": "1",
        "p_selected_home": "0.7",
        "p_elo": "0.7",
        "p_home_rate": "0.6",
        "observed_margin": "5",
        "observed_total": "201",
        "projected_margin": "4",
        "projected_total": "200",
        "baseline_margin": "3",
        "baseline_total": "205",
    }
    later_outcome = {**row, "game_date": "2022-11-18", "observed_home_win": "0"}
    comparisons = summarize_uncertainty([row, later_outcome])["comparisons"]

    assert comparisons["selected_vs_elo_log_loss"]["difference"] == 0.0
    assert comparisons["selected_vs_elo_brier"]["lower"] == 0.0
    assert comparisons["ridge_margin_vs_mean_mae"]["difference"] == -1.0
    assert comparisons["ridge_total_vs_mean_mae"]["difference"] == -3.0
