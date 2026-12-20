import math
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest

from nba_win_estimator import bias_pricing
from nba_win_estimator.bias_pricing import (
    ENSEMBLE,
    GRID_POINTS,
    BiasBook,
    Error,
    Posterior,
    Prior,
    bias_settings,
    block_se,
    combine,
    current_evidence,
    median_se,
    previous_price,
    robust_price,
    season_priors,
)
from nba_win_estimator.forecast_ledger import LedgerSnapshot, utc_text
from nba_win_estimator.v40_model import empirical_line_probabilities

ODDS = 1.85
START = date(2026, 11, 1)


def _residuals(*, shift=0.0, count=291, sd=13.0, seed=3):
    values = np.sort(np.random.default_rng(seed).normal(0, sd, count))
    return values - np.median(values) + shift


def _tier(ev):
    return "A" if ev >= 0.05 else "B" if ev >= 0.02 else "PASS"


def _at(residuals, forecast, line):
    """Expected values at one exact bias."""
    return bias_pricing._price(empirical_line_probabilities(residuals, forecast, line), 0.0, forecast, line, ODDS, ODDS)


# --- The rule ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("line", [210.0, 214.5, 220.0, 221.5, 231.0])
def test_zero_bias_without_uncertainty_equals_the_previous_pricing(line):
    residuals = _residuals()
    robust = robust_price(residuals, 220.3, line, ODDS, ODDS, Posterior(0.0, 0.0))
    previous = previous_price(residuals, 220.3, line, ODDS, ODDS)
    for name, value in previous.items():
        assert robust[name] == (value if isinstance(value, str) else pytest.approx(value, abs=1e-9))
    assert robust["ev_robust"] == pytest.approx(previous["ev"], abs=1e-9)
    assert robust["fair_edge"] == pytest.approx(previous["fair_line"] - line)


def test_a_certain_bias_at_the_calibration_median_reproduces_the_previous_shift():
    residuals = _residuals(shift=-2.6)
    robust = robust_price(residuals, 223.5, 223.0, ODDS, ODDS, Posterior(-2.6, 0.0))
    previous = previous_price(residuals, 223.5, 223.0, ODDS, ODDS)
    assert robust["side"] == previous["side"]
    assert robust["p_over"] == pytest.approx(previous["p_over"])
    assert robust["fair_line"] == pytest.approx(previous["fair_line"])


def test_a_signal_created_by_the_shift_alone_falls_to_pass():
    # The forecast is on the OVER side; only the calibration shift made the line an UNDER signal.
    residuals = _residuals(shift=-2.6)
    previous = previous_price(residuals, 223.5, 223.0, ODDS, ODDS)
    assert previous["side"] == "UNDER" and _tier(previous["ev"]) != "PASS"
    robust = robust_price(residuals, 223.5, 223.0, ODDS, ODDS, Posterior(-1.0, 0.9))
    assert _tier(robust["ev_robust"]) == "PASS"


def test_a_strong_signal_on_the_forecast_side_survives():
    robust = robust_price(_residuals(shift=-2.6), 232.0, 222.5, ODDS, ODDS, Posterior(-1.0, 0.9))
    assert robust["side"] == "OVER" and _tier(robust["ev_robust"]) == "A"
    assert robust["ev_robust"] < robust["ev"]


def test_expected_value_is_monotone_in_the_bias():
    residuals = _residuals()
    prices = [_at(residuals, 220 + shift, 221.5) for shift in np.linspace(-6, 6, 49)]
    assert np.all(np.diff([row["ev_over"] for row in prices]) >= 0)
    assert np.all(np.diff([row["ev_under"] for row in prices]) <= 0)
    # The worst case is therefore the low end of the interval for OVER and the high end for UNDER.
    posterior = Posterior(0.0, 1.5)
    for forecast, end, side in ((232.0, 0, "OVER"), (210.0, 1, "UNDER")):
        robust = robust_price(residuals, forecast, 221.5, ODDS, ODDS, posterior)
        worst = _at(residuals, forecast + posterior.interval[end], 221.5)
        assert robust["side"] == side
        assert robust["ev_robust"] == pytest.approx(worst[f"ev_{side.lower()}"])


def test_residuals_are_centred_so_the_calibration_location_never_prices_a_line():
    posterior = Posterior(-0.5, 0.8)
    first, *others = [robust_price(_residuals(shift=shift), 220.3, 221.5, ODDS, ODDS, posterior)
                      for shift in (0.0, -9.0, 4.0)]
    for price in others:
        assert price["p_over"] == pytest.approx(first["p_over"])
        assert price["fair_line"] == pytest.approx(first["fair_line"])
        assert price["ev_robust"] == pytest.approx(first["ev_robust"])


def test_mixture_is_a_deterministic_21_point_average_with_a_median_fair_line():
    residuals, posterior = _residuals(), Posterior(-1.0, 2.0)
    assert len(posterior.grid) == GRID_POINTS and posterior.grid[10] == pytest.approx(-1.0)
    assert np.mean(posterior.grid) == pytest.approx(-1.0)
    price = robust_price(residuals, 220.0, 219.5, ODDS, ODDS, posterior)
    assert price == robust_price(residuals, 220.0, 219.5, ODDS, ODDS, posterior)
    expected = np.mean([empirical_line_probabilities(residuals, 220 + shift, 219.5) for shift in posterior.grid], axis=0)
    assert (price["p_over"], price["p_under"], price["p_push"]) == pytest.approx(tuple(expected))
    assert price["p_over"] + price["p_under"] + price["p_push"] == pytest.approx(1)
    assert price["fair_line"] == pytest.approx(220 + np.median(posterior.grid[:, None] + residuals[None, :]))
    assert price["min_odds"] == pytest.approx(1 / max(price["p_over"], price["p_under"]))


def test_credible_level_sets_the_interval_and_lowers_the_robust_value():
    assert Posterior(0.0, 1.0).interval == pytest.approx((-1.6449, 1.6449), abs=1e-4)
    narrow, wide = (robust_price(_residuals(), 230.0, 221.5, ODDS, ODDS, Posterior(0.0, 1.0, level))["ev_robust"]
                    for level in (0.80, 0.95))
    assert narrow > wide


# --- Prior, standard errors and posterior -----------------------------------------------------------------------


def test_drift_is_the_season_spread_beyond_sampling_error():
    medians = [1.0, -1.0, 3.0, -3.0]
    prior = Prior.from_seasons(medians, [0.5] * 4)
    spread = float(np.var(medians, ddof=1))
    assert prior.mean == 0 and prior.seasons == 4
    assert prior.tau ** 2 == pytest.approx(spread - 0.25)
    assert prior.se_mean ** 2 == pytest.approx(spread / 4)
    assert prior.variance == pytest.approx(prior.tau ** 2 + prior.se_mean ** 2)
    # Seasons closer together than their sampling error show no drift.
    quiet = Prior.from_seasons([0.1, -0.1, 0.05], [0.5] * 3)
    assert quiet.tau == 0 and quiet.se_mean ** 2 == pytest.approx(0.25 / 3)
    with pytest.raises(ValueError, match="two seasons"):
        Prior.from_seasons([1.0], [0.5])


def test_median_standard_error_is_never_below_the_formula_for_independent_games():
    normal = np.random.default_rng(1).normal(0, 16, 400)
    formula = math.sqrt(math.pi / 2) * normal.std(ddof=1) / 20
    assert median_se(normal) >= formula
    assert bias_pricing.MEDIAN_SE_FACTOR == pytest.approx(1.2533, abs=1e-4)
    # Many errors near the median make the bootstrap look too certain; the formula holds the floor.
    clustered = np.concatenate([np.linspace(-0.5, 0.5, 40), np.linspace(-40, -20, 20), np.linspace(20, 40, 20)])
    assert median_se(clustered) == pytest.approx(1.2533 * clustered.std(ddof=1) / math.sqrt(80), rel=1e-3)
    # Two separated groups make the median jump; the bootstrap is then the larger one.
    split = np.concatenate([np.full(15, -10.0), np.full(16, 10.0)])
    assert median_se(split) > 1.2533 * split.std(ddof=1) / math.sqrt(31) + 1


def test_block_bootstrap_uses_nba_dates_until_eight_fortnights_exist():
    values = list(np.random.default_rng(5).normal(0, 10, 120))
    assert block_se(values, [START + timedelta(days=index // 4) for index in range(120)])[1] == "NBA dates"
    assert block_se(values, [START + timedelta(days=index) for index in range(120)])[1] == "14-day blocks"


def test_current_standard_error_takes_the_larger_of_date_blocks_and_the_floor():
    def errors(values, per_day):
        return [Error((START + timedelta(days=index // per_day)).isoformat(), f"g{index:03d}", value)
                for index, value in enumerate(values)]

    # Games of one date that miss together carry less information than independent games.
    together = [10.0 if day % 2 else -10.0 for day in range(15) for _ in range(8)]
    evidence = current_evidence(errors(together, 8), min_games=30)
    assert evidence.se > median_se(together) and evidence.blocks == "NBA dates"
    # Dates that balance themselves look too certain; the independent-games floor applies.
    balanced = [sign * size for _ in range(15) for sign in (-1, 1) for size in (4.0, 12.0, 20.0)]
    evidence = current_evidence(errors(balanced, 6), min_games=30)
    assert block_se(balanced, [START + timedelta(days=index // 6) for index in range(90)])[0] < median_se(balanced)
    assert evidence.se == median_se(balanced)


def test_posterior_weights_by_precision_and_falls_back_to_the_prior():
    prior = Prior(-1.5, 0.8, 0.6, 7)
    evidence = current_evidence([Error((START + timedelta(days=index % 12)).isoformat(), f"g{index}", value)
                                 for index, value in enumerate(np.random.default_rng(2).normal(2, 16, 60))], min_games=30)
    posterior = combine(prior, evidence)
    before, now = 1 / prior.variance, 1 / evidence.se ** 2
    assert posterior.b_hat == pytest.approx((prior.mean * before + evidence.median * now) / (before + now))
    assert posterior.s == pytest.approx((before + now) ** -0.5) and posterior.s < math.sqrt(prior.variance)
    assert posterior.note == ""
    fields = posterior.fields()
    assert (fields["tau"], fields["current_games"], fields["credible_level"]) == (0.8, 60, 0.9)
    assert fields["low"] < posterior.b_hat < fields["high"]

    missing = combine(prior, current_evidence([], min_games=30))
    assert (missing.b_hat, missing.s) == (prior.mean, math.sqrt(prior.variance))
    assert missing.note == "Current bias missing: 0 of 30 settled games. The season prior is used alone."
    assert missing.fields()["current_bias"] is None and missing.fields()["note"] == missing.note


def test_committed_priors_cover_every_priced_family():
    priors = season_priors()
    assert set(priors) == {(ENSEMBLE, "total")} | {
        (family, target) for target in ("total", "home", "away")
        for family in ("q1/ridge", "q1/ensemble/b0", "q1/ensemble/b0_offsets", "q1/fallback_v3/b0",
                       "q1/fallback_v3/b0_offsets")}
    assert all(abs(prior.mean) < 5 and 0 < prior.variance < 9 for prior in priors.values())
    assert priors[(ENSEMBLE, "total")].seasons == 7


def test_settings_are_validated():
    assert bias_settings({}, "Market") == {"bias_min_games": 30, "credible_level": 0.9}
    assert bias_settings({"bias_min_games": "", "credible_level": None}, "Q1") == bias_settings({}, "Q1")
    assert bias_settings({"bias_min_games": 50.0, "credible_level": 0.8}, "Q1") == {"bias_min_games": 50,
                                                                                   "credible_level": 0.8}
    for controls, message in (({"bias_min_games": 9}, "Q1 minimum games"), ({"bias_min_games": 30.5}, "whole number"),
                              ({"bias_min_games": "30"}, "whole number"), ({"bias_min_games": True}, "whole number"),
                              ({"bias_min_games": math.nan}, "whole number"),
                              ({"credible_level": 0.4}, "between 50% and 99%"), ({"credible_level": 90}, "credible level"),
                              ({"credible_level": "0.9"}, "credible level")):
        with pytest.raises(ValueError, match=message):
            bias_settings(controls, "Q1")


# --- Evidence from the journal ----------------------------------------------------------------------------------


def _tip(day):
    return datetime(day.year, day.month, day.day, 23, tzinfo=UTC)


def _identity(name, day):
    return {"fixture_id": name, "game_date": day.isoformat(), "home_team_id": "BOS", "away_team_id": "PHI",
            "tipoff_utc": utc_text(_tip(day))}


def _game(index, error, *, day=None, fresh=True, hours=5, total=220.0, finished=True):
    """One ensemble forecast and, when finished, a final with the given signed error."""
    day = day or START + timedelta(days=index // 4)
    identity = _identity(f"g{index:03d}", day)
    forecast = {**identity, "variant": ENSEMBLE, "forecast_id": f"f{index:03d}", "projected_total": total,
                "generated_at_utc": utc_text(_tip(day) - timedelta(hours=hours)), "team_box_fresh": fresh}
    return forecast, {**identity, "home_score": total + error - 100, "away_score": 100} if finished else None


def _snapshot(games, *forecasts):
    return LedgerSnapshot([*(forecast for forecast, _ in games), *forecasts], [final for _, final in games if final],
                          [], [])


def test_current_bias_is_the_median_error_of_the_newest_pregame_forecast():
    games = [_game(index, 3.0 + index % 3) for index in range(40)]
    evidence = BiasBook(_snapshot(games)).evidence(ENSEMBLE)
    assert (evidence.games, evidence.median, evidence.stale_removed) == (40, 4.0, 0)
    assert (evidence.first, evidence.last) == ("2026-11-01", "2026-11-10")
    # Older forecasts are superseded, and one issued at tipoff never counts.
    older = [{**_game(index, 0, hours=9)[0], "forecast_id": f"old{index}", "projected_total": 150.0}
             for index in range(40)]
    late = [{**_game(index, 0, hours=0)[0], "forecast_id": f"late{index}", "projected_total": 290.0}
            for index in range(40)]
    assert BiasBook(_snapshot(games, *older, *late)).evidence(ENSEMBLE) == evidence


def test_stale_forecasts_leave_the_current_bias_and_the_removed_games_are_counted():
    games = [_game(index, 4.0) for index in range(36)]
    games += [_game(100 + index, -60.0, day=START, fresh=False) for index in range(5)]
    # The newest forecast of this game is stale, so its newest fresh one counts and the game stays.
    newer = {**_game(0, 0, hours=1, fresh=False)[0], "forecast_id": "stale-newer", "projected_total": 300.0}
    book = BiasBook(_snapshot(games, newer))
    evidence = book.evidence(ENSEMBLE)
    assert (evidence.games, evidence.median, evidence.stale_removed) == (36, 4.0, 5)
    assert book.posterior(ENSEMBLE).fields()["current_stale_removed"] == 5


def test_no_unfinished_game_enters_the_current_bias():
    known = [_game(index, 2.0) for index in range(32)]
    before = BiasBook(_snapshot(known)).posterior(ENSEMBLE)
    upcoming = [_game(500 + index, 80.0, day=START + timedelta(days=8), finished=False) for index in range(20)]
    assert BiasBook(_snapshot(known + upcoming)).posterior(ENSEMBLE) == before


def test_the_window_holds_the_last_thirty_nba_dates_and_needs_the_minimum_games():
    games = [_game(index, 10.0 if index < 10 else 1.0, day=START + timedelta(days=2 * index)) for index in range(40)]
    evidence = BiasBook(_snapshot(games), min_games=30).evidence(ENSEMBLE)
    assert (evidence.games, evidence.median, evidence.first) == (30, 1.0, "2026-11-21")
    short = BiasBook(_snapshot(games), min_games=31)
    assert short.evidence(ENSEMBLE).median is None
    assert short.posterior(ENSEMBLE).b_hat == season_priors()[(ENSEMBLE, "total")].mean
    assert "30 of 31" in short.posterior(ENSEMBLE).note


def test_each_q1_family_reads_its_own_forecasts():
    finals, results, forecasts, ridges, fixtures = [], [], [], [], []
    for index in range(32):
        day = START + timedelta(days=index // 4)
        identity = _identity(f"q{index:02d}", day)
        fixtures.append(identity)
        finals.append({**identity, "season_end_year": 2027, "home_score": 110, "away_score": 100})
        results.append({**identity, "source": "espn", "home_q1": 30, "away_q1": 25, "home_score": 110,
                        "away_score": 100, "q1_result_id": f"r{index}", "observed_at_utc": utc_text(_tip(day)),
                        "recorded_at_utc": utc_text(_tip(day))})
        for variant, source, home, rows in (("b0", "ensemble", 28.0, forecasts),
                                            ("b0_offsets", "ensemble", 27.0, forecasts),
                                            ("ridge", "standalone", 33.0, ridges)):
            rows.append({**identity, "variant": variant, "source": source, "forecast_id": f"{variant}{index}",
                         "generated_at_utc": utc_text(_tip(day) - timedelta(hours=4)), "projected_home_q1": home,
                         "projected_away_q1": 25.0, "projected_total_q1": home + 25, "team_box_fresh": True})
    book = BiasBook(LedgerSnapshot([], finals, fixtures, [], q1_forecasts=forecasts, q1_results=results,
                                   q1_model_forecasts=ridges))
    medians = {family: [book.evidence(family, target).median for target in ("total", "home", "away")]
               for family in ("q1/ensemble/b0", "q1/ensemble/b0_offsets", "q1/ridge")}
    assert medians == {"q1/ensemble/b0": [2.0, 2.0, 0.0], "q1/ensemble/b0_offsets": [3.0, 3.0, 0.0],
                       "q1/ridge": [-3.0, -3.0, 0.0]}
    assert book.evidence("q1/fallback_v3/b0", "total").games == 0
    with pytest.raises(ValueError, match="No season-bias prior"):
        book.posterior("q1/unknown/b0")
