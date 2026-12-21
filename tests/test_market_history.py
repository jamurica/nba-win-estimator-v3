"""Market benchmark on synthetic data: team map, sign convention, join, information test and tier backtest."""

import csv
import math
from dataclasses import replace
from datetime import date, timedelta

import numpy as np
import pytest

from nba_win_estimator.bias_pricing import (
    Error,
    Posterior,
    Prior,
    previous_price,
    robust_price,
)
from nba_win_estimator.data import Game
from nba_win_estimator.market_history_backtest import (
    PREVIOUS,
    ROBUST,
    SHIFT,
    RollingBias,
    edge_bucket,
    price_line,
    robust_empirical,
    robust_issued,
    robust_normal,
    settle,
    tier_summary,
)
from nba_win_estimator.market_history_data import (
    COLUMNS,
    TEAM_CODES,
    american_to_decimal,
    devig_proportional,
    favourite_covered,
    join,
    market_home_margin,
    q1_check,
    read_dataset,
    team_id,
    total_outcome,
    validate,
)
from nba_win_estimator.market_history_metrics import (
    block_bootstrap,
    encompassing,
    holm,
    interval,
    ols,
    paired_interval,
    segment_test,
    two_sided_p,
)
from nba_win_estimator.teams import TEAM_IDS
from nba_win_estimator.v40_model import ScoreCalibration, empirical_line_probabilities

START = date(2025, 10, 21)


# --- Team map and conventions ----------------------------------------------------------------------------------


def test_team_map_is_complete_and_fails_closed():
    assert len(TEAM_CODES) == 30
    assert set(TEAM_CODES.values()) == set(TEAM_IDS)
    assert {team_id(code) for code in ("gs", "no", "ny", "sa", "utah", "wsh")} == {"GSW", "NOP", "NYK", "SAS",
                                                                                  "UTA", "WAS"}
    assert team_id("bkn") == "BKN"
    for unknown in ("nj", "sea", "GSW", "gsw"):
        with pytest.raises(ValueError):
            team_id(unknown)


def test_market_home_margin_sign_convention():
    assert market_home_margin(5.5, "home") == 5.5
    assert market_home_margin(5.5, "away") == -5.5
    assert market_home_margin(0.0, "away") == 0
    assert market_home_margin(None, "home") is None
    with pytest.raises(ValueError):
        market_home_margin(-3.0, "home")


@pytest.mark.parametrize(("margin", "spread", "favoured", "expected"), [
    (10, 5.5, "home", 1), (3, 5.5, "home", 0), (-10, 5.5, "away", 1), (-3, 5.5, "away", 0),
    (-6, 6.0, "away", 2), (6, 6.0, "home", 2), (2, 0.0, "away", 0), (-2, 0.0, "away", 1),
])
def test_favourite_covered_reproduces_id_spread(margin, spread, favoured, expected):
    assert favourite_covered(margin, market_home_margin(spread, favoured), favoured) == expected


def test_total_outcome_reproduces_id_total():
    assert total_outcome(221, 220.5) == 1
    assert total_outcome(220, 220.5) == 0
    assert total_outcome(220, 220.0) == 2


def test_american_odds_and_proportional_devig():
    assert american_to_decimal(-110) == pytest.approx(1 + 100 / 110)
    assert american_to_decimal(150) == pytest.approx(2.5)
    with pytest.raises(ValueError):
        american_to_decimal(50)
    home, away = american_to_decimal(-150), american_to_decimal(130)
    p = devig_proportional(home, away)
    assert p == pytest.approx((1 / home) / (1 / home + 1 / away))
    assert devig_proportional(1.91, 1.91) == pytest.approx(0.5)


# --- Reading, validation and join ------------------------------------------------------------------------------


def _row(season, day, home, away, home_score, away_score, *, favoured="home", spread="3.5", total="220.5",
         regular="True", playoffs="False", ml_home="-150", ml_away="130"):
    quarters_home = [home_score // 4] * 3 + [home_score - 3 * (home_score // 4)]
    quarters_away = [away_score // 4] * 3 + [away_score - 3 * (away_score // 4)]
    margin = home_score - away_score
    line = market_home_margin(float(spread), favoured) if spread else None
    return {
        "season": season, "date": day, "regular": regular, "playoffs": playoffs, "away": away, "home": home,
        "score_away": away_score, "score_home": home_score,
        **{f"q{index + 1}_away": value for index, value in enumerate(quarters_away)}, "ot_away": 0,
        **{f"q{index + 1}_home": value for index, value in enumerate(quarters_home)}, "ot_home": 0,
        "whos_favored": favoured, "spread": spread, "total": total, "moneyline_away": ml_away,
        "moneyline_home": ml_home, "h2_spread": "", "h2_total": "",
        "id_spread": "" if line is None else favourite_covered(margin, line, favoured),
        "id_total": total_outcome(home_score + away_score, float(total)),
    }


def _write(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    return path


def test_read_and_validate_lists_every_exception(tmp_path):
    rows = [_row(2026, "2025-10-21", "bos", "ny", 110, 100), _row(2026, "2025-10-22", "gs", "lal", 99, 101,
                                                                     favoured="away", spread="")]
    rows[0]["id_total"] = 1  # 210 points against 220.5 is an under (0): this row disagrees.
    games = read_dataset(_write(tmp_path / "a.csv", rows))
    assert games[0].home_team_id == "BOS" and games[0].away_team_id == "NYK"
    assert games[0].market_home_margin == 3.5
    facts = validate(games)
    assert facts["issue_counts"] == {"id_total_disagrees": 1, "missing_spread": 1}
    assert facts["per_season"][2026]["with_spread"] == 1
    assert facts["per_season"][2026]["id_disagreements"] == 1
    assert facts["checks"]["id_disagreement_stop"]
    rows[0]["id_total"] = 0
    assert not validate(read_dataset(_write(tmp_path / "b.csv", rows)))["checks"]["id_disagreement_stop"]


def test_read_rejects_other_columns(tmp_path):
    path = tmp_path / "b.csv"
    path.write_text("season,date\n2026,2025-10-21\n", encoding="utf-8")
    with pytest.raises(ValueError, match="columns"):
        read_dataset(path)


def test_join_matches_reports_and_never_guesses(tmp_path):
    history = [
        Game("g1", 2026, date(2025, 10, 21), "BOS", "NYK", 110, 100),
        Game("g2", 2026, date(2025, 10, 21), "LAL", "GSW", 101, 99),
        Game("g3", 2026, date(2025, 10, 22), "MIA", "ORL", 95, 90),
        Game("g4", 2026, date(2025, 10, 23), "DEN", "UTA", 120, 100, True),
        Game("g5", 2026, date(2025, 10, 24), "PHX", "SAC", 100, 100 - 1),
    ]
    rows = [
        _row(2026, "2025-10-21", "bos", "ny", 110, 100),        # match
        _row(2026, "2025-10-21", "gs", "lal", 99, 101),          # home and away swapped
        _row(2026, "2025-10-23", "mia", "orl", 95, 90),          # wrong date
        _row(2026, "2025-10-23", "den", "utah", 120, 100),       # neutral site
        _row(2026, "2025-10-24", "phx", "sac", 101, 99),         # score conflict
        _row(2018, "2017-10-17", "bos", "cle", 99, 102),         # outside canonical coverage
    ]
    joined, audit = join(read_dataset(_write(tmp_path / "c.csv", rows)), history)
    assert [row["fixture_id"] for row in joined] == ["g1", "g4", "g5"]
    assert audit["outside_canonical_coverage"] == 1
    assert len(audit["dataset_rows_swapped_only"]) == 1 and len(audit["dataset_rows_unmatched"]) == 1
    assert {row["fixture_id"] for row in audit["canonical_unmatched"]} == {"g2", "g3"}
    assert [row["fixture_id"] for row in audit["neutral_joined"]] == ["g4"]
    assert [row["fixture_id"] for row in audit["score_disagreements"]] == ["g5"]
    first = joined[0]
    assert first["market_home_margin"] == 3.5 and first["p_home_devig"] == pytest.approx(
        devig_proportional(american_to_decimal(-150), american_to_decimal(130)))
    assert audit["per_season"][2026]["canonical_regular_unmatched"] == 2
    assert audit["stop"]


def test_q1_check_counts_matches_and_lists_mismatches():
    class Label:
        def __init__(self, home, away):
            self.home_q1, self.away_q1 = home, away

    joined = [{"fixture_id": f"g{index}", "season_end_year": 2025, "game_date": "2025-01-01", "home_team_id": "BOS",
               "away_team_id": "NYK", "stage": "regular", "dataset_home_q1": 30, "dataset_away_q1": 25}
              for index in range(3)]
    summary, mismatches = q1_check(joined, {"g0": Label(30, 25), "g1": Label(25, 30)})
    assert summary["per_season"][2025]["match"] == 1 and summary["per_season"][2025]["no_label"] == 1
    assert mismatches[0]["fixture_id"] == "g1" and mismatches[0]["swapped"]


# --- Metrics ---------------------------------------------------------------------------------------------------


def _dates(count, days=180):
    return [START + timedelta(days=int(index * days / count)) for index in range(count)]


def test_encompassing_recovers_a_known_slope():
    generator = np.random.default_rng(1)
    line = generator.normal(225, 8, 1000)
    model = line + generator.normal(0, 4, 1000)
    actual = line + 0.5 * (model - line) + generator.normal(0, 2, 1000)
    result = encompassing(_dates(1000), actual, model, line)
    assert result["beta"] == pytest.approx(0.5, abs=0.05)
    assert result["beta_ci"][0] > 0 and result["adds_information"]
    unrelated = encompassing(_dates(1000), line + generator.normal(0, 2, 1000), model, line)
    assert not unrelated["adds_information"]


def test_encompassing_without_variation_is_undefined():
    line = np.full(50, 220.0)
    assert ols(line - line, np.arange(50.0)) is None
    assert encompassing(_dates(50), np.arange(50.0), line, line)["beta"] is None


def test_block_bootstrap_draws_the_blocks_of_the_paired_interval():
    generator = np.random.default_rng(2)
    deltas = generator.normal(0.3, 1, 400)
    dates = _dates(400)
    reference = paired_interval(dates, deltas)
    draws = block_bootstrap(dates, lambda index: float(deltas[index].mean()))
    assert interval(draws) == pytest.approx(reference["confidence_interval_95"])
    assert block_bootstrap(_dates(100, days=30), lambda index: 0.0) is None


def test_segment_test_needs_eight_blocks_on_each_side():
    generator = np.random.default_rng(3)
    dates = _dates(400)
    line = generator.normal(225, 8, 400)
    model = line + generator.normal(0, 4, 400)
    actual = line + generator.normal(0, 10, 400)
    deltas = np.abs(actual - model) - np.abs(actual - line)
    spread_out = np.arange(400) % 3 == 0
    tested = segment_test(dates, spread_out, deltas, actual, model, line)
    assert tested["tested"] and tested["segment_blocks"] >= 8 and tested["complement_blocks"] >= 8
    assert tested["mae_gap_p"] is not None and tested["mae_gap_dropped_draws"] == 0
    at_the_end = np.arange(400) >= 360
    late = segment_test(dates, at_the_end, deltas, actual, model, line)
    assert not late["tested"] and late["segment_blocks"] < 8
    assert late["mae_gap"] is not None and late["mae_gap_p"] is None and late["beta_gap_ci"] is None
    assert holm([late["mae_gap_p"], tested["mae_gap_p"]])[0] is None


def test_two_sided_p_and_holm():
    assert two_sided_p(np.asarray([1.0] * 1999 + [-1.0])) == pytest.approx(0.001)
    assert two_sided_p(np.asarray([1.0] * 2000)) == pytest.approx(1 / 2000)
    assert holm([0.01, 0.04, None, 0.03]) == pytest.approx([0.03, 0.06, None, 0.06])
    assert holm([0.5, 0.2]) == pytest.approx([0.5, 0.4])


# --- Backtest --------------------------------------------------------------------------------------------------


RESIDUALS = np.sort(np.random.default_rng(3).normal(-1.0, 18.0, 400))


def test_backtest_uses_the_production_prices():
    posterior = Posterior(-1.2, 0.8)
    priced = price_line(RESIDUALS, 226.0, 221.5, 230.0, 1.91, posterior, 6.0)
    previous = previous_price(RESIDUALS, 226.0, 221.5, 1.91, 1.91)
    robust = robust_price(RESIDUALS, 226.0, 221.5, 1.91, 1.91, posterior)
    assert priced[PREVIOUS]["p_over"] == previous["p_over"] and priced[PREVIOUS]["ev"] == previous["ev"]
    assert priced[ROBUST]["p_over"] == robust["p_over"] and priced[ROBUST]["ev_robust"] == robust["ev_robust"]
    assert priced[ROBUST]["side"] == robust["side"]


def test_robust_with_a_certain_calibration_median_reproduces_the_previous_price():
    posterior = Posterior(float(np.median(RESIDUALS)), 0.0)
    priced = price_line(RESIDUALS, 224.0, 220.0, 219.0, 1.85, posterior, 20.0)
    for key in ("p_over", "p_under", "p_push", "side", "ev", "fair_line"):
        assert priced[ROBUST][key] == pytest.approx(priced[PREVIOUS][key])
    assert priced[ROBUST]["tier"] == priced[PREVIOUS]["tier"]


@pytest.mark.parametrize("line", [-7.5, -3.0, 0.0, 4.5])
def test_shifted_spread_prices_equal_the_direct_formula(line):
    forecast = -2.25
    shifted = price_line(RESIDUALS, forecast, line, -5.0, 1.91, Posterior(float(np.median(RESIDUALS)), 0.0), 3.0,
                         SHIFT)[PREVIOUS]
    simulated = forecast + RESIDUALS
    n = len(RESIDUALS)
    if (2 * line) % 2:
        over, under, push = (simulated > line).sum(), (simulated <= line).sum(), 0
    else:
        over, under = (simulated > line + 0.5).sum(), (simulated < line - 0.5).sum()
        push = n - over - under
    assert shifted["p_over"] == pytest.approx((over + 0.5) / (n + 1))
    assert shifted["p_under"] == pytest.approx((under + 0.5) / (n + 1))
    assert shifted["p_push"] == pytest.approx(push / (n + 1))
    assert shifted["fair_line"] == pytest.approx(forecast + np.median(RESIDUALS))
    assert shifted["p_over"] == pytest.approx(
        empirical_line_probabilities(RESIDUALS, forecast + 200, line + 200)[0])


def test_rolling_bias_ignores_the_priced_date_and_later():
    days = [START + timedelta(days=index) for index in range(40)]
    errors = [Error(day.isoformat(), f"{day}-{game}", 1.0) for day in days for game in range(3)]
    errors += [Error(days[35].isoformat(), "late", 1000.0)]
    rolling = RollingBias(days, errors)
    evidence = rolling.evidence(days[35])
    assert evidence.games == 90 and evidence.median == 1.0
    assert rolling.window(days[35])[-1] == days[34] and len(rolling.window(days[35])) == 30
    assert rolling.evidence(days[5]).median is None and rolling.evidence(days[5]).games == 15


def test_rolling_bias_counts_dates_without_forecasts():
    """Playoff dates fill the window without contributing games, as in the journal-based production rule."""
    days = [START + timedelta(days=index) for index in range(60)]
    errors = [Error(day.isoformat(), f"{day}", 2.0) for day in days[:20]]
    assert RollingBias(days, errors).evidence(days[59]).games == 0
    posterior = RollingBias(days, errors).posterior(Prior(-1.0, 1.0, 0.5, 5), days[59])
    assert posterior.b_hat == -1.0 and posterior.evidence.median is None


def test_settlement_tier_summary_and_edge_buckets():
    assert settle(225, 221.5, "OVER", 1.91) == ("WIN", pytest.approx(0.91))
    assert settle(225, 221.5, "UNDER", 1.91) == ("LOSS", -1.0)
    assert settle(220, 220.0, "OVER", 1.91) == ("PUSH", 0.0)
    assert settle(-8, -5.5, "UNDER", 1.85) == ("WIN", pytest.approx(0.85))
    lines = [{"result": "WIN", "profit": 0.91}] * 3 + [{"result": "LOSS", "profit": -1.0}] + [
        {"result": "PUSH", "profit": 0.0}]
    summary = tier_summary(lines)
    assert (summary["wins"], summary["losses"], summary["pushes"]) == (3, 1, 1)
    assert summary["hit_rate"] == 0.75 and summary["roi"] == pytest.approx((3 * 0.91 - 1) / 4)
    assert summary["hit_ci_low"] < 0.75 < summary["hit_ci_high"] and summary["small_sample"]
    assert [edge_bucket(value) for value in (0.5, -2.0, 4.0, -9.0)] == ["<2", "2-4", "4-6", ">=6"]


# --- Win probability (Q7) --------------------------------------------------------------------------------------


def _calibration(method):
    generator = np.random.default_rng(4)
    predicted_margin = generator.normal(2, 7, 400)
    actual_margin = predicted_margin + generator.normal(-0.5, 13, 400)
    total = generator.normal(225, 5, 400)
    predictions = np.column_stack(((total + predicted_margin) / 2, (total - predicted_margin) / 2))
    actual = np.column_stack(((total + actual_margin) / 2, (total - actual_margin) / 2))
    fitted = ScoreCalibration.fit(predictions, actual, "normal")
    assert fitted.sigmoid is not None
    return replace(fitted, method=method)


@pytest.mark.parametrize("method", ["sigmoid", "normal"])
def test_robust_issued_with_the_calibration_location_reproduces_the_issued_probability(method):
    calibration = _calibration(method)
    margins = np.linspace(-15, 15, 31)
    issued = calibration.probabilities(margins)
    same = robust_issued(calibration, margins, Posterior(calibration.margin_bias, 0.0))
    assert same == pytest.approx(issued, abs=1e-12)
    moved = robust_issued(calibration, margins, Posterior(calibration.margin_bias + 2.0, 0.0))
    assert moved == pytest.approx(calibration.probabilities(margins + 2.0), abs=1e-12)
    spread = robust_issued(calibration, margins, Posterior(calibration.margin_bias, 1.5))
    assert np.all(np.abs(spread - issued) < 0.02)


def test_robust_empirical_with_the_residual_median_reproduces_the_empirical_method():
    calibration = _calibration("normal")
    margins = np.linspace(-20, 20, 41)
    expected = calibration.probabilities(margins, method="empirical")
    posterior = Posterior(float(np.median(calibration.residual_margin)), 0.0)
    assert robust_empirical(calibration.residual_margin, margins, posterior) == pytest.approx(expected, abs=1e-12)


def test_robust_normal_with_no_bias_reproduces_the_v3_formula():
    margins = np.linspace(-12, 12, 25)
    sigma = 13.8066
    issued = [0.5 * math.erfc(value * -1 / (sigma * math.sqrt(2))) for value in margins]
    assert robust_normal(margins, sigma, Posterior(0.0, 0.0)) == pytest.approx(issued, abs=1e-15)
    assert np.all(robust_normal(margins, sigma, Posterior(1.0, 0.0)) > issued)
