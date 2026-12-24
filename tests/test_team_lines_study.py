"""Stage 12, Part A: implied team lines, grades and strategies on synthetic games. No real data is read."""

from __future__ import annotations

import csv
import json
import math
from dataclasses import replace
from datetime import date, timedelta
from types import SimpleNamespace

import numpy as np
import pytest

from nba_win_estimator import bias_pricing
from nba_win_estimator import team_lines_study as study
from nba_win_estimator.bias_pricing import Prior, median_se
from nba_win_estimator.market_history_data import market_home_margin
from nba_win_estimator.market_history_metrics import block_bootstrap, paired_interval
from nba_win_estimator.recalibration_study import W_GRID
from nba_win_estimator.total_shrink import shrink_probabilities

PRIOR = Prior(0.5, 1.0, 0.5, 3)


@pytest.fixture(autouse=True)
def _short_bias_bootstrap(monkeypatch):
    """The standard error of the current bias from fewer draws: the same path, much faster."""
    monkeypatch.setattr(bias_pricing, "BOOTSTRAP_TRIALS", 50)


def season(year: int = 2024, days: int = 130, games: int = 5, seed: int | None = None, skill: float = 0.0,
           prior: Prior | None = PRIOR) -> study.SeasonLines:
    """Games on every date. With ``skill`` 1 the forecast knows what the line does not."""
    rng = np.random.default_rng(year if seed is None else seed)
    count = days * games
    dates = [date(year - 1, 10, 24) + timedelta(days=i // games) for i in range(count)]
    ids = [f"{year}-{i:05d}" for i in range(count)]
    total, margin = np.round(2 * rng.normal(225, 6, count)) / 2, np.round(2 * rng.normal(2, 6, count)) / 2
    exact = {"total": total, **study.implied_lines(total, margin)}
    hidden = rng.normal(0, 4, (count, 2))
    points = np.round(np.column_stack([exact["home"], exact["away"]]) + hidden + rng.normal(0, 11, (count, 2)))
    model = np.column_stack([exact["home"], exact["away"]]) + skill * hidden + rng.normal(0, 2, (count, 2))
    actual = {"total": points.sum(axis=1), "home": points[:, 0], "away": points[:, 1]}
    forecast = {"total": model.sum(axis=1), "home": model[:, 0], "away": model[:, 1]}
    shape = {m: rng.normal(0, 16 if m == "total" else 11, 300) for m in study.MARKETS}
    errors = {m: [study.Error(d.isoformat(), i, float(a - f)) for d, i, a, f in
                  zip(dates, ids, actual[m], forecast[m], strict=True)] for m in study.MARKETS}
    return study.SeasonLines(year, ids, dates, exact, {m: study.graded_line(v) for m, v in exact.items()}, forecast,
                             actual, rng.uniform(5, 20, count), shape, errors, dict.fromkeys(study.MARKETS, prior))


def with_results(value: study.SeasonLines, chosen: np.ndarray, points: float) -> study.SeasonLines:
    """The same season with other final scores in the chosen games."""
    actual = {m: np.where(chosen, points * (2 if m == "total" else 1), value.actual[m]) for m in study.MARKETS}
    errors = {m: [replace(e, value=float(a - f)) for e, a, f in
                  zip(value.errors[m], actual[m], value.forecast[m], strict=True)] for m in study.MARKETS}
    return replace(value, actual=actual, errors=errors)


def bet(game: str = "g1", market: str = "total", tier: str = "A", ev: float = 0.06, result: str = "WIN",
        day: date = date(2024, 1, 1), odds: float = 1.85, side: str = "OVER") -> dict:
    return {"season": 2024, "fixture_id": game, "date": day, "market": market, "tier": tier, "ev_robust": ev,
            "odds": odds, "result": result, "profit": {"WIN": odds - 1, "LOSS": -1.0, "PUSH": 0.0}[result],
            "side": side, "line": 110.5, "exact": 110.5}


# --- Implied lines and rounding --------------------------------------------------------------------------------


def test_a_home_favourite_gets_the_higher_team_line():
    favourite = market_home_margin(6.5, "home")
    lines = study.implied_lines(np.asarray([220.5]), np.asarray([favourite]))
    assert (lines["home"][0], lines["away"][0]) == (113.5, 107.0)
    lines = study.implied_lines(np.asarray([220.5]), np.asarray([market_home_margin(6.5, "away")]))
    assert (lines["home"][0], lines["away"][0]) == (107.0, 113.5)


def test_the_implied_lines_give_back_the_total_and_the_margin():
    rng = np.random.default_rng(0)
    total, margin = np.round(2 * rng.normal(225, 8, 500)) / 2, np.round(2 * rng.normal(0, 8, 500)) / 2
    lines = study.implied_lines(total, margin)
    assert np.array_equal(lines["home"] + lines["away"], total)
    assert np.array_equal(lines["home"] - lines["away"], margin)


@pytest.mark.parametrize("bad", [(220.25, 3.0), (220.0, 3.1)])
def test_lines_off_the_half_point_grid_stop_the_study(bad):
    with pytest.raises(ValueError, match="multiples"):
        study.implied_lines(np.asarray([bad[0]]), np.asarray([bad[1]]))


@pytest.mark.parametrize(("exact", "graded"), [
    (112.0, 112.0), (112.25, 112.5), (112.5, 112.5), (112.75, 112.5), (113.0, 113.0), (99.75, 99.5)])
def test_a_quarter_point_goes_to_the_neighbour_that_ends_in_a_half(exact, graded):
    assert study.graded_line(np.asarray([exact]))[0] == graded


def test_rounding_moves_lines_by_a_quarter_at_most_and_not_to_one_side():
    exact = np.arange(80, 140, 0.25)
    shift = study.graded_line(exact) - exact
    assert set(np.unique(shift)) == {-0.25, 0.0, 0.25} and shift.sum() == 0


# --- Time order ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("market", study.MARKETS)
def test_no_result_of_the_date_or_later_enters_a_grade(market):
    value = season(days=70)
    day = value.dates[-1] - timedelta(days=10)
    later = np.asarray([d >= day for d in value.dates])
    names = ("p_over", "p_under", "side", "ev", "ev_robust", "tier", "b_hat", "s")
    before, after = ([{n: r[n] for n in (*names, "date", "odds")} for r in study.grade_market(v, market, v.dates)]
                     for v in (value, with_results(value, later, 160.0)))
    upto = [i for i, row in enumerate(before) if row["date"] <= day]
    assert len(upto) > 500 and all(before[i] == after[i] for i in upto)
    assert before[-1]["b_hat"] != after[-1]["b_hat"]


def test_an_earlier_result_does_change_a_grade():
    value = season(days=70)
    earlier = np.asarray([d < value.dates[-1] for d in value.dates])
    first, second = (study.grade_market(v, "home", v.dates)[-1] for v in (value, with_results(value, earlier, 160.0)))
    assert first["b_hat"] != second["b_hat"] and first["bias_source"] == "b_cur"


def test_the_prior_and_the_weight_use_earlier_seasons_only():
    data = {s: season(s, days=110, games=2) for s in study.SEASONS}
    changed = {s: with_results(v, np.ones(len(v.ids), dtype=bool), 150.0) if s >= 2025 else v for s, v in data.items()}
    first, second = (study.information(d) for d in (data, changed))
    for group in study.GROUPS:
        used = [next(r["w"] for r in part[0] if r["group"] == group and r["period"] == "2024-25")
                for part in (first, second)]
        assert used[0] == used[1]
    rows = {s: {"home": {"median": float(s), "se": 0.5}} for s in study.SEASONS}
    assert study.prior_before(rows, "home", 2023).mean == 2021.5
    assert study.prior_before(rows, "home", 2024).seasons == 3
    assert study.prior_before(rows, "home", 2022) is None


def test_the_prior_table_holds_the_median_error_of_each_side():
    rng = np.random.default_rng(2)
    points, actual = rng.normal(110, 5, (300, 2)), np.round(rng.normal(112, 12, (300, 2)))
    points[0] = np.nan
    keep = np.isfinite(points[:, 0])
    refit = SimpleNamespace(available=keep, actual=actual, points={"ensemble": points},
                            dates=[date(2021, 1, 1) + timedelta(days=i // 5) for i in range(300)])
    row = study.prior_table({2021: refit})[2021]
    errors = (actual - points)[keep]
    assert row["home"]["median"] == round(float(np.median(errors[:, 0])), 4)
    assert row["away"]["se"] == round(median_se(errors[:, 1]), 4)
    assert row["total"]["median"] == round(float(np.median(errors.sum(axis=1))), 4) and row["total"]["games"] == 299


# --- Added information -----------------------------------------------------------------------------------------


def test_the_log_likelihood_is_that_of_the_t2_price():
    value = season(days=10)
    matrix, dates = study.log_likelihoods(value, ("home", "away"), W_GRID)
    k, expected = 0, []
    for market in ("home", "away"):
        for i in range(len(value.ids)):
            line, actual = value.line[market][i], value.actual[market][i]
            if actual == line:
                continue
            over, under, _ = shrink_probabilities(value.shape[market], value.forecast[market][i], line, 0.3)
            expected.append(math.log((over if actual > line else under) / (over + under)))
            k += 1
    assert len(dates) == k == len(matrix)
    assert np.allclose(matrix[:, 30], expected)


def test_a_forecast_with_skill_passes_rule_one_and_noise_does_not():
    empty = [{"primary": True, "comparison": "x", "value": 0.0, "ci": [-1, 1], "p": 1.0, "se": 1.0}]
    for skill, passes in ((1.0, True), (0.0, False)):
        data = {s: season(s, days=150, games=4, skill=skill) for s in study.SEASONS}
        scores, weights = study.information(data)
        found = study.decide(scores, weights, [], empty)
        assert found["1 the forecast adds information"] is passes
        assert (found["1 details"]["w"] > 0.5) is passes


# --- Grades and settlement -------------------------------------------------------------------------------------


def test_accuracy_measures_the_exact_line_and_not_the_graded_one():
    data = {}
    for s in study.SCORED:
        value = season(s, days=30, games=2)
        value = replace(value, exact=value.exact | {"home": np.floor(value.exact["home"]) + 0.25})
        value = replace(value, line={m: study.graded_line(v) for m, v in value.exact.items()})
        data[s] = replace(value, actual=value.actual | {"home": value.exact["home"] + 1.0})
    found = {r["group"]: r for r in study.accuracy(data) if r["period"] == study.POOLED}
    assert found["home"]["line_mae"] == pytest.approx(1.0) and found["home"]["line_mean_signed_error"] == pytest.approx(1.0)


def test_only_the_total_uses_the_model_range():
    value = replace(season(days=60, skill=1.0), model_range=np.full(300, 99.0))
    tiers = {m: {r["tier"] for r in study.grade_market(value, m, value.dates)} for m in ("total", "home")}
    assert "A" not in tiers["total"] and "B" in tiers["total"] and "A" in tiers["home"]


def test_thresholds_are_five_and_two_percent():
    value = season(days=60, skill=1.0)
    for market in ("home", "away"):
        for row in study.grade_market(value, market, value.dates):
            ev = row["ev_robust"]
            assert row["tier"] == ("A" if ev >= 0.05 - 1e-9 else "B" if ev >= 0.02 - 1e-9 else "PASS")


def test_a_push_returns_the_stake_and_counts_as_a_bet():
    value = season(days=60)
    line = {**value.line, "home": np.full(300, 110.0)}
    actual = {**value.actual, "home": np.where(np.arange(300) % 3 == 0, 110.0, 120.0)}
    rows = [r for r in study.grade_market(replace(value, line=line, actual=actual), "home", value.dates)
            if r["odds"] == 1.85]
    pushes = [r for r in rows if r["result"] == "PUSH"]
    assert len(pushes) == 100 and all(r["profit"] == 0 for r in pushes)
    assert all(r["profit"] in (0.85, -1.0) or math.isclose(r["profit"], 0.85) for r in rows if r["result"] != "PUSH")
    cohort = study.Cohort(value.ids, value.dates)
    found = study.summarise(cohort, study.tally(rows, cohort))
    assert found["bets"] == 300 and found["pushes"] == 100 and found["won"] + found["lost"] == 200
    assert math.isclose(found["return_per_100"], 100 * found["profit"] / 300)
    assert math.isclose(found["win_rate"], found["won"] / 200)


def test_a_difference_from_stage_10_stops_the_study(tmp_path):
    value = season(days=40)
    rows = study.grade_market(value, "total", value.dates)
    names = ("season", "fixture_id", "odds", "p_over", "p_under", "ev_robust", "side", "tier", "result", "profit")
    stored = [{n: r[n] for n in names} | {"variant": "T0 Robust bias v1"} for r in rows]

    def write(content):
        path = tmp_path / "a2_lines.csv"
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, (*names, "variant"))
            writer.writeheader()
            writer.writerows([*content, stored[0] | {"variant": "T1 Zero-centred prior", "tier": "?"}])
        return path

    found = study.check_stage10(rows, write(stored))
    assert found["passed"] and found["lines"] == 400 and found["max_abs_difference"] == 0
    for wrong in ({"tier": "?"}, {"side": "?"}, {"ev_robust": stored[5]["ev_robust"] + 1e-6}):
        with pytest.raises(RuntimeError, match="differ from Stage 10"):
            study.check_stage10(rows, write([*stored[:5], stored[5] | wrong, *stored[6:]]))
    with pytest.raises(RuntimeError, match="differ from Stage 10"):
        study.check_stage10(rows, write(stored[:-1]))


# --- Strategies ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("lines", "expected"), [
    ([("total", "B", 0.04), ("home", "A", 0.05), ("away", "B", 0.049)], "home"),  # the grade comes first
    ([("total", "B", 0.09), ("home", "A", 0.05)], "home"),  # a total B with a wide model range
    ([("total", "A", 0.06), ("home", "A", 0.08), ("away", "A", 0.07)], "home"),  # then the robust EV
    ([("away", "A", 0.06), ("home", "A", 0.06), ("total", "A", 0.06)], "total"),  # then total,
    ([("away", "B", 0.03), ("home", "B", 0.03)], "home"),  # home, away
])
def test_the_best_line_of_a_game(lines, expected):
    rows = [bet(market=m, tier=t, ev=e) for m, t, e in lines]
    for order in (rows, rows[::-1]):
        assert [r["market"] for r in study.best(order, "fixture_id")] == [expected]


def test_one_bet_per_game_and_per_night():
    value = season(days=60, skill=0.5)
    rows = [r for m in study.MARKETS for r in study.grade_market(value, m, value.dates)]
    universe = study.picks(rows, (2024,), 1.85)
    games, nights = study.best(universe, "fixture_id"), study.best(universe, "date")
    assert len({r["fixture_id"] for r in universe}) == len(games) == len({r["fixture_id"] for r in games})
    assert len({r["date"] for r in universe}) == len(nights) == len({r["date"] for r in nights})
    assert {id(r) for r in nights} <= {id(r) for r in games} <= {id(r) for r in universe}
    assert all(r["tier"] in ("A", "B") and r["odds"] == 1.85 for r in universe)


def test_a_tie_of_two_games_on_one_night_goes_to_the_lower_id():
    rows = [bet("g2"), bet("g1"), bet("g3", ev=0.0600000000001)]
    assert study.best(rows, "date")[0]["fixture_id"] == "g1"


def test_a_random_line_is_one_line_per_game_with_equal_chances():
    rows = [bet("g1", "total", result="WIN"), bet("g1", "home", result="LOSS"), bet("g1", "away", result="PUSH"),
            bet("g2", "home", result="WIN")]
    found = study.RandomLine.draw(rows, 30000, 1)
    cohort = study.Cohort(["g0", "g1", "g2"], [date(2024, 1, 1)] * 3)
    bets = found.tally(cohort)
    assert bets.bets.tolist() == [0, 1, 1] and found.profit.shape == (30000, 2)
    assert abs(bets.won[1] - 1 / 3) < 0.01 and abs(bets.lost[1] - 1 / 3) < 0.01 and bets.won[2] == 1
    assert abs(bets.profit[1] - (0.85 - 1) / 3) < 0.01
    assert np.array_equal(found.profit, study.RandomLine.draw(rows[::-1], 30000, 1).profit)


def test_a_period_takes_its_games_from_the_same_draws():
    rows = [bet(f"g{i}", m, result=r, day=date(2024, 1, 1 + i)) for i in range(6)
            for m, r in (("total", "WIN"), ("home", "LOSS"))]
    everything = study.RandomLine.draw(rows, 50)
    part = everything.within({"g1", "g4"})
    assert part.ids == ["g1", "g4"] and np.array_equal(part.profit, everything.profit[:, [1, 4]])


def test_drop_and_worst_month_by_hand():
    days = [date(2024, 1, 1), date(2024, 1, 1), date(2024, 1, 2), date(2024, 2, 1), date(2024, 2, 2)]
    profit = np.asarray([[-1.0, 2.0, -1.0, -1.0, 0.5], [-1.0, -1.0, 3.0, -0.5, -0.5]])
    # First path after each night: 1, 0, -1, -0.5. Second path starts with a loss of 2 from zero.
    assert study.largest_drop(days, profit).tolist() == [2.0, 2.0]
    months, worst = study.worst_month(days, profit)
    assert months == ["2024-02", "2024-02"] and worst.tolist() == [-0.5, -1.0]
    fields = study.path_fields(days, profit)
    assert fields["largest_drop"] == 2 and fields["worst_month_profit"] == -0.75 and fields["worst_month_bets"] == 2


def test_the_order_of_games_within_a_night_does_not_change_the_drop():
    days = [date(2024, 1, 1)] * 3
    assert study.largest_drop(days, np.asarray([[-1.0, -1.0, 5.0], [5.0, -1.0, -1.0]])).tolist() == [0.0, 0.0]


# --- Statistics ------------------------------------------------------------------------------------------------


def test_block_sums_give_the_bootstrap_of_the_existing_functions():
    rng = np.random.default_rng(5)
    dates = [date(2024, 1, 1) + timedelta(days=int(i)) for i in np.sort(rng.integers(0, 200, 700))]
    first, second = rng.normal(0, 1, 700), rng.normal(0.1, 1, 700)
    ones = np.ones(700)
    found = study.estimate(dates, (first, ones, second, ones), lambda s: s[0] / s[1] - s[2] / s[3])
    assert np.allclose(found["ci"], paired_interval(dates, first - second)["confidence_interval_95"])
    direct = block_bootstrap(dates, lambda index: float(first[index].sum() / (1 + np.abs(second[index]).sum())))
    mine = study.resample(dates, (first, np.abs(second)), lambda s: s[0] / (1 + s[1]))
    assert np.allclose(direct, mine)


def test_the_strategy_tables_agree_with_a_direct_count():
    data = {s: season(s, days=112, games=3, skill=0.3) for s in study.SCORED}
    rows = [r for s in study.SCORED for m in study.MARKETS for r in study.grade_market(data[s], m, data[s].dates)]
    table, pairs = study.strategies(rows, data, draws=200)
    own = {(r["period"], r["odds"], r["strategy"]): r for r in table}
    for odds in study.ODDS:
        universe = study.picks(rows, study.DEVELOPMENT, odds)
        every = own[study.POOLED, odds, study.S1]
        assert every["bets"] == len(universe)
        assert math.isclose(every["return_per_100"], 100 * sum(r["profit"] for r in universe) / len(universe))
        games = own[study.POOLED, odds, study.S2]
        assert games["bets"] == own[study.POOLED, odds, study.S0]["bets"] == len({r["fixture_id"] for r in universe})
        assert sum(own[study.period_label(s), odds, study.S2]["bets"] for s in study.DEVELOPMENT) == games["bets"]
    primary = [r for r in pairs if r["primary"]]
    assert len(primary) == 1 and primary[0]["odds"] == 1.85 and primary[0]["period"] == study.POOLED
    assert math.isclose(primary[0]["value"], own[study.POOLED, 1.85, study.S2]["return_per_100"]
                        - own[study.POOLED, 1.85, study.S0]["return_per_100"])
    tercile_rows, gaps = study.terciles(rows, data)
    assert sum(r["bets"] for r in tercile_rows if r["period"] == study.POOLED and r["odds"] == 1.85) \
        == own[study.POOLED, 1.85, study.S1]["bets"]
    comparisons = pairs + gaps
    study.adjust(comparisons)
    assert sum("p_holm" in r for r in comparisons) == 13 and "p_holm" not in primary[0]
    assert sum("return_p_holm" in r for r in table) == 8
    grades = {(r["period"], r["odds"], r["group"], r["tier"]): r for r in study.grade_table(rows, data)}
    home, away, both = (grades[study.POOLED, 1.85, g, "A+B"]["bets"] for g in ("home", "away", study.TEAM))
    assert home + away == both and both + grades[study.POOLED, 1.85, "total", "A+B"]["bets"] == len(
        study.picks(rows, study.DEVELOPMENT, 1.85))
    assert all(sum(grades[p, 1.85, g, t]["bets"] for t in ("A+B", "PASS")) ==
               len(study.GROUPS[g]) * len(study.cohort_of(data, s).ids) for p, s in study.PERIODS for g in study.GROUPS)


def planted(good: str) -> tuple[list[dict], dict]:
    """Every game has a strong and a weak line; the one named wins 65% of the time and the other 45%."""
    rng, rows, ids, dates = np.random.default_rng(3), [], [], []
    for i in range(3000):
        year = 2023 + i // 1000
        day = date(year - 1, 10, 24) + timedelta(days=(i % 1000) // 7)
        ids.append(f"{i:05d}")
        dates.append(day)
        for name, market, level in (("strong", "home", 0.12), ("weak", "total", 0.03)):
            ev = level + rng.uniform(-0.009, 0.009)
            won = rng.random() < (0.65 if name == good else 0.45)
            rows += [bet(ids[-1], market, "A" if ev > 0.05 else "B", ev, "WIN" if won else "LOSS", day, odds)
                     | {"season": year} for odds in study.ODDS]
    data = {s: SimpleNamespace(ids=[x for x, d in zip(ids, dates, strict=True) if d.year + (d.month > 8) == s],
                               dates=[d for d in dates if d.year + (d.month > 8) == s]) for s in study.SCORED}
    return rows, data


@pytest.mark.parametrize(("good", "helps"), [("strong", True), ("weak", False)])
def test_a_planted_ranking_reaches_rule_two(good, helps):
    rows, data = planted(good)
    table, pairs = study.strategies(rows, data, draws=100)
    primary = next(r for r in pairs if r["primary"])
    assert study.above(primary["ci"]) is helps and study.below(primary["ci"]) is not helps
    _, gaps = study.terciles(rows, data)
    top = next(r for r in gaps if r["period"] == study.POOLED and r["comparison"].endswith("win rate"))
    assert (top["value"] > 0) is helps


def test_the_tercile_cut_points_come_from_development_only():
    data = {s: season(s, days=30, games=2) for s in study.SCORED}
    rows = []
    for s in study.SCORED:
        for i, game in enumerate(data[s].ids):
            for odds in study.ODDS:  # the holdout has far higher values, which must not move the cut points
                rows.append(bet(game, ev=(1.0 if s == study.HOLDOUT else 0.05) + i / 1000, day=data[s].dates[i],
                                odds=odds) | {"season": s})
    table, _ = study.terciles(rows, data)
    cuts = {(r["ev_below"], r["ev_from"]) for r in table if r["tercile"] == "middle"}
    expected = np.quantile([r["ev_robust"] for r in rows if r["season"] != study.HOLDOUT], [1 / 3, 2 / 3])
    assert len(cuts) == 1 and next(iter(cuts)) == pytest.approx((expected[1], expected[0]))
    last = {r["tercile"]: r["bets"] for r in table if r["period"] == study.period_label(study.HOLDOUT)
            and r["odds"] == study.PRIMARY_ODDS}
    assert last == {"lowest": 0, "middle": 0, "highest": len(data[study.HOLDOUT].ids)}


def test_independent_bets_count_copies_once():
    rng = np.random.default_rng(1)
    profit = rng.choice([0.85, -1.0], 2000)
    assert abs(study.independent_bets(list(range(2000)), profit) - 2000) < 1e-6
    twice = study.independent_bets([i // 2 for i in range(4000)], np.repeat(profit, 2))
    assert abs(twice - 2000) < 1e-6


def test_the_two_team_results_add_up_to_the_total():
    data = {s: season(s, days=60) for s in study.SCORED}
    rows = [r for s in study.SCORED for m in study.MARKETS for r in study.grade_market(data[s], m, data[s].dates)]
    table = study.together(rows, data)
    found = {r["pair"]: r for r in table if r["period"] == study.POOLED and r["odds"] == 1.85}
    assert found["total and home"]["correlation of result minus line"] > 0.5
    assert abs(found["home and away"]["correlation of result minus line"]) < 0.1
    every = found["all A or B lines"]
    assert sum(every[f"games with {n}"] * n for n in (1, 2, 3)) == every["bets"]
    assert every["independent bets, games"] <= every["bets"] * 1.2


# --- Decision rules --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("w_ci", "loss_ci", "passes"), [
    ([0.01, 0.4], [-0.01, -0.001], True), ([0.0, 0.4], [-0.01, -0.001], False), ([0.01, 0.4], [-0.01, 0.0], False),
    ([-0.4, -0.01], [-0.01, -0.001], False), (None, [-0.01, -0.001], False)])
def test_rule_one_needs_both_intervals(w_ci, loss_ci, passes):
    scores = [{"period": study.POOLED, "group": study.TEAM, "ci": loss_ci, "difference": -0.004},
              {"period": study.POOLED, "group": "home", "ci": [-1, -0.5], "difference": -0.7}]
    weights = [{"use": "decision", "group": study.TEAM, "w_unconstrained": 0.2, "w_unconstrained_ci": w_ci},
               {"use": "as Stage 10", "group": study.TEAM, "w_unconstrained": 0.9, "w_unconstrained_ci": [0.8, 1.0]}]
    comparisons = [{"primary": True, "comparison": "x", "value": 1.0, "ci": [0.0, 2.0], "p": 0.05, "se": 1.0},
                   {"primary": False, "comparison": "y", "value": 1.0, "ci": [1.0, 2.0], "p": 0.01, "se": 1.0}]
    table = [{"period": study.POOLED, "strategy": n, "odds": 1.85, "return_ci": ci} for n, ci in
             ((study.S1, [0.0, 5.0]), (study.S2, [0.1, 5.0]), (study.S3, None))]
    found = study.decide(scores, weights, table, comparisons)
    assert found["1 the forecast adds information"] is passes
    assert found["2 the ranking helps"] is False  # an interval that touches 0 is not above it
    assert list(found["3 profitable"].values()) == [False, True, False]
    assert found["suspicious"]["log loss"] is False
    assert found["suspicious"]["returns"] == [f"strategies, {study.POOLED}, 1.85, {study.S2}, return_ci"]


def test_the_suspicion_check_reads_every_table_with_returns():
    head = {"period": study.POOLED, "odds": 1.91}
    tables = {"grades": [head | {"group": "away", "tier": "B", "return_ci": [0.5, 9.0]},
                         head | {"group": "away", "tier": "A", "return_ci": [0.0, 9.0]}],
              "terciles": [head | {"tercile": "highest", "return_ci": [-1.0, 9.0]},
                           head | {"tercile": "middle", "return_ci": None}],
              "rounding": [{"period": study.POOLED, "group": "home", "return_ci not moved, 1.85": [2.0, 3.0]}]}
    assert study.suspicious_returns(tables) == [
        f"grades, {study.POOLED}, 1.91, away, B, return_ci", f"rounding, {study.POOLED}, home, return_ci not moved, 1.85"]


def test_exactly_one_primary_comparison_is_required():
    row = {"period": study.POOLED, "group": study.TEAM, "ci": [0, 1], "difference": 0.0}
    weight = {"use": "decision", "group": study.TEAM, "w_unconstrained": 0.0, "w_unconstrained_ci": [0, 1]}
    with pytest.raises(ValueError, match="primary"):
        study.decide([row], [weight], [], [])


# --- Inputs ----------------------------------------------------------------------------------------------------


def test_season_lines_join_by_game_id_and_keep_the_sides_apart():
    stored = SimpleNamespace(
        game_ids=["a", "b", "c"], dates=[date(2024, 1, 1), date(2024, 1, 2), date(2024, 1, 3)],
        points={"ensemble": np.asarray([[110.0, 100.0], [np.nan, np.nan], [105.0, 108.0]])},
        actual=np.asarray([[120.0, 90.0], [1.0, 2.0], [100.0, 111.0]]), available=np.asarray([True, False, True]))
    frame = {"dates": [date(2024, 1, 1), date(2024, 1, 3)], "ids": ["a", "c"], "actual_total": np.asarray([210.0, 211.0]),
             "total": np.asarray([210.0, 213.0])}
    lines = {"ids": ["c"], "dates": [date(2024, 1, 3)], "line": np.asarray([212.5]), "forecast": np.asarray([213.0]),
             "actual": np.asarray([211.0]), "range": np.asarray([4.0]), "shape_block": np.zeros(3)}
    table = {s: {m: {"median": 0.0, "se": 1.0} for m in study.MARKETS} for s in (2021, 2022, 2024)}
    found = study.season_lines(2024, stored, frame, lines, {"c": -4.0, "a": 9.0},
                               {"home": np.ones(3), "away": np.full(3, 2.0)}, table)
    assert [found.shape[m][0] for m in study.MARKETS] == [0.0, 1.0, 2.0]
    assert (found.exact["home"][0], found.exact["away"][0]) == (104.25, 108.25)
    assert (found.line["home"][0], found.line["away"][0]) == (104.5, 108.5)
    assert (found.forecast["home"][0], found.actual["away"][0]) == (105.0, 111.0)
    assert [e.value for e in found.errors["home"]] == [10.0, -5.0] and [e.value for e in found.errors["away"]] == [-10.0, 3.0]
    assert [e.value for e in found.errors["total"]] == [0.0, -2.0] and found.prior["home"].seasons == 2


def test_the_block_errors_are_actual_minus_forecast_of_each_side():
    points = np.asarray([[[110.0, 100.0], [114.0, 104.0]]])  # one game, two models: 112 and 102 at equal weights
    members = SimpleNamespace(block_ids=["a"], block_points=points)
    present = SimpleNamespace(weights=(np.asarray([0.5, 0.5]), np.asarray([0.5, 0.5])))
    game = SimpleNamespace(game=SimpleNamespace(home_score=120, away_score=95))
    found = study.block_errors(members, present, {"a": game})
    assert (found["home"].tolist(), found["away"].tolist()) == ([8.0], [-7.0])


def test_the_weights_of_the_total_are_checked_against_stage_10(tmp_path):
    scores = [{"group": "total", "w": w, "log_loss": 0.69} for w in ([0.0, 0.0, 0.03], [0.0], [0.0], [0.03], [0.03])]
    weights = [{"group": "total", "use": "as Stage 10", "w_unconstrained_ci": [-0.06, 0.19]}]
    body = {"a2": {"weights": {"2023": {"w": 0.0}, "2024": {"w": 0.0}, "2025": {"w": 0.03}, "2026": {"w": 0.03}},
                   "w_report": {"w_unconstrained_interval": [-0.06, 0.19]}}}
    (tmp_path / "summary.json").write_text(json.dumps(body), encoding="utf-8")
    text = "variant,log_loss\n" + "T2 Shrink to line,0.69\nT0 Robust bias v1,0.7\n" * 5
    (tmp_path / "a2_summary.csv").write_text(text, encoding="utf-8")
    assert study.check_weights(scores, weights, tmp_path)["passed"]
    with pytest.raises(RuntimeError, match="differs from Stage 10"):
        study.check_weights([*scores[:-1], scores[-1] | {"w": [0.05]}], weights, tmp_path)


def test_outputs_stay_outside_the_data_directory(tmp_path):
    arguments = ["--data-dir", str(tmp_path), "--stage10-cache", str(tmp_path), "--stage10-run", str(tmp_path)]
    with pytest.raises(ValueError, match="outside"):
        study.main([*arguments, "--cache", str(tmp_path.parent / "cache"), "--output", str(tmp_path / "out")])
