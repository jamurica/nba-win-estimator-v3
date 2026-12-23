import json
import math
from datetime import date

import numpy as np
import pytest

from nba_win_estimator import total_shrink
from nba_win_estimator.bias_pricing import minimum_odds
from nba_win_estimator.recalibration_study import nopush_loglik_matrix
from nba_win_estimator.total_shrink import (
    REFIT_DUE,
    ShrinkSetting,
    season_of,
    setting,
    shrink_price,
    shrink_probabilities,
)
from nba_win_estimator.v40_model import empirical_line_probabilities


def _study_formula(shape, forecast, line, w):
    """The T2 formula as the Stage 10 study wrote it before it moved into production."""
    centred = shape - np.median(shape)
    return empirical_line_probabilities(centred, line + w * (forecast - line), line)


def test_production_equals_the_study_formula_on_random_inputs():
    rng = np.random.default_rng(10)
    for _ in range(200):
        shape = rng.normal(rng.uniform(-3, 3), rng.uniform(8, 20), size=int(rng.integers(30, 400)))
        forecast = float(rng.uniform(200, 245))
        line = float(rng.integers(400, 490)) / 2  # half and whole lines
        w = float(rng.choice([0.0, 0.03, 0.19, 0.5, 1.0]))
        assert shrink_probabilities(shape, forecast, line, w) == _study_formula(shape, forecast, line, w)


def test_production_matches_the_studys_vectorised_likelihood():
    rng = np.random.default_rng(27)
    shape = rng.normal(1.5, 14.0, size=301)
    forecasts = rng.uniform(205, 240, size=60)
    lines = rng.integers(410, 480, size=60) / 2
    over = rng.random(60) < 0.5
    grid = np.array([0.0, 0.03, 0.1, 0.19, 0.6, 1.0])
    matrix = nopush_loglik_matrix(shape, forecasts - lines, lines, over, grid)
    for i in range(len(lines)):
        for j, w in enumerate(grid):
            p_over, p_under, _ = shrink_probabilities(shape, float(forecasts[i]), float(lines[i]), float(w))
            p = p_over / (p_over + p_under)
            expected = math.log(p) if over[i] else math.log1p(-p)
            assert matrix[i, j] == pytest.approx(expected, abs=1e-12)


def test_zero_weight_ignores_the_forecast_and_one_follows_it():
    shape = np.linspace(-20, 20, 81)
    assert shrink_probabilities(shape, 250.0, 220.5, 0.0) == shrink_probabilities(shape, 190.0, 220.5, 0.0)
    assert shrink_probabilities(shape, 250.0, 220.5, 1.0) == empirical_line_probabilities(shape, 250.0, 220.5)


def test_main_line_moves_the_centre_for_alternative_lines():
    shape = np.linspace(-20, 20, 81)
    main = shrink_probabilities(shape, 230.0, 220.5, 0.5)
    alternative = shrink_probabilities(shape, 230.0, 224.5, 0.5, main_line=220.5)
    assert alternative == empirical_line_probabilities(shape, 225.25, 224.5)
    assert alternative[0] < main[0]


def test_price_carries_fair_odds_and_no_side_or_expected_value():
    shape = np.linspace(-15, 15, 61)
    price = shrink_price(shape, 226.0, 221.0, 0.03)
    assert set(price) == {"p_over", "p_under", "p_push", "fair_odds_over", "fair_odds_under", "fair_line", "w"}
    assert price["p_push"] > 0
    assert price["fair_odds_over"] == minimum_odds(price["p_over"], price["p_push"])
    assert price["fair_odds_under"] == minimum_odds(price["p_under"], price["p_push"])
    assert price["fair_line"] == pytest.approx(221.0 + 0.03 * 5.0)
    assert math.isclose(price["p_over"] + price["p_under"] + price["p_push"], 1.0)


def test_committed_setting_is_the_approved_weight():
    body = json.loads(total_shrink.SETTING_FILE.read_text(encoding="utf-8"))
    assert body["w"] == 0.03
    assert body["season_end_year"] == 2027
    assert body["fit"]["lines"] == 5942
    assert body["fit"]["interval_95"] == [0.0, 0.19]
    current = setting()
    assert (current.w, current.season_end_year, current.season_label()) == (0.03, 2027, "2026-27")


def test_refit_due_only_after_the_fitted_season():
    fitted = ShrinkSetting(0.03, 2027, "T2 shrink to line", "shrink-to-line-v1")
    assert fitted.refit_note(None) == ""
    assert fitted.refit_note(2026) == ""
    assert fitted.refit_note(2027) == ""
    assert fitted.refit_note(2028) == REFIT_DUE.format(season="2026-27")


@pytest.mark.parametrize(("day", "season"), [
    ("2026-10-21", 2027), ("2026-12-23", 2027), ("2027-04-12", 2027), ("2027-06-15", 2027),
    ("2027-08-01", 2028), (date(2027, 10, 20), 2028),
])
def test_season_of(day, season):
    assert season_of(day) == season
