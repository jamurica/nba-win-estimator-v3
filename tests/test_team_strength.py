"""Stage 11, Part A: the M5 filter and its study on synthetic games. No real data is read."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, replace
from datetime import date, timedelta
from types import SimpleNamespace

import numpy as np
import pytest

from nba_win_estimator import team_strength as ts
from nba_win_estimator import team_strength_study as study
from nba_win_estimator.v40_model import MODEL_NAMES, Fusion, _simplex


@dataclass(frozen=True)
class Game:
    game_id: str
    game_date: date
    season_end_year: int
    home_team_id: str
    away_team_id: str
    home_score: int = 110
    away_score: int = 105
    neutral_site: bool = False
    stage: str = "regular"


def calendar(seasons=(2019, 2020, 2021), days: int = 40, seed: int = 0) -> list[Game]:
    """Twenty teams play on most dates; scores come from fixed strengths."""
    rng = np.random.default_rng(seed)
    attack, defence = rng.normal(0, 4, ts.N), rng.normal(0, 4, ts.N)
    games = []
    for season in seasons:
        day = date(season - 1, 10, 20)
        for step in range(days):
            order = rng.permutation(ts.N)
            day += timedelta(days=1 + (step % 7 == 6))
            for slot in range(10):
                home, away = order[2 * slot], order[2 * slot + 1]
                shared = rng.normal(0, 5)
                scores = [round(110 + sign * 1.5 + attack[a] - defence[b] + shared + rng.normal(0, 9))
                          for sign, a, b in ((1, home, away), (-1, away, home))]
                games.append(Game(f"{season}{step:03d}{slot:02d}", day, season, ts.TEAMS[home], ts.TEAMS[away],
                                  *scores))
    return games


GAMES = calendar()
PARAMETERS = dict(ts.START)
FITTED = ts.Fit(PARAMETERS, [], {})
FITTED_B = ts.Fit(PARAMETERS, [0.5, -0.5, 0.1, -0.2, 0.3, -1.0, 0.2, 0.1, 0.0, 0.4, -0.3, 0.6], {})


def same(first: ts.Forecast, second: ts.Forecast) -> bool:
    return (math.isclose(first.home, second.home, abs_tol=1e-9) and math.isclose(first.away, second.away, abs_tol=1e-9)
            and np.allclose(first.covariance, second.covariance, atol=1e-9))


# --- Leakage and date order ------------------------------------------------------------------------------------


@pytest.mark.parametrize("schedule", [False, True])
def test_no_score_of_the_same_or_a_later_date_changes_a_forecast(schedule):
    target = next(g for g in GAMES if g.season_end_year == 2021 and g.game_id.startswith("2021020"))
    changed = [replace(g, home_score=60, away_score=170) if g.game_date >= target.game_date else g for g in GAMES]
    fitted = FITTED_B if schedule else FITTED
    before, after = (ts.forecast(ts.slates(games, ts.schedule_facts(games) if schedule else None), 2021, fitted)
                     for games in (GAMES, changed))
    today = [g.game_id for g in GAMES if g.game_date == target.game_date]
    assert len(today) == 10 and all(same(before[i], after[i]) for i in today)
    later = next(g.game_id for g in GAMES if g.game_date > target.game_date)
    assert not same(before[later], after[later])


def test_an_earlier_score_does_change_the_forecast():
    first = next(g for g in GAMES if g.season_end_year == 2021)
    changed = [replace(g, home_score=170) if g is first else g for g in GAMES]
    later = next(g.game_id for g in GAMES if g.season_end_year == 2021 and g.game_date > first.game_date
                 and first.home_team_id in (g.home_team_id, g.away_team_id))
    assert not same(ts.forecast(ts.slates(GAMES), 2021, FITTED)[later],
                    ts.forecast(ts.slates(changed), 2021, FITTED)[later])


def test_forecasts_do_not_need_the_later_games_or_the_input_order():
    cut = date(2020, 12, 1)
    whole = ts.forecast(ts.slates(GAMES, ts.schedule_facts(GAMES)), 2021, FITTED_B)
    short = [g for g in GAMES if g.game_date <= cut][::-1]
    part = ts.forecast(ts.slates(short, ts.schedule_facts(short)), 2021, FITTED_B)
    assert part and all(same(part[i], whole[i]) for i in part)


@pytest.mark.parametrize("schedule", [False, True])
def test_the_fit_ignores_the_forecast_season_and_later(schedule, monkeypatch):
    seen = []
    original = ts.run_filter

    def spy(p, data, *args, **kwargs):
        seen.append({slate.season for slate in data})
        return original(p, data, *args, **kwargs)

    monkeypatch.setattr(ts, "run_filter", spy)
    monkeypatch.setattr("scipy.optimize.minimize", lambda loss, x, jac, **k: SimpleNamespace(
        x=x, success=loss(x) < 1e9, message="", nit=0))
    games = calendar(days=12)
    changed = [replace(g, home_score=60) if g.season_end_year >= 2021 else g for g in games]
    fits = [ts.fit(ts.slates(value, ts.schedule_facts(value) if schedule else None), 2021)
            for value in (games, changed)]
    assert fits[0] == fits[1] and all(s == {2019, 2020} for s in seen)
    assert fits[0].audit["fit_seasons"] == [2019, 2020] and len(fits[0].effects) == (12 if schedule else 0)


def test_only_regular_season_scores_enter():
    extra = replace(GAMES[0], game_id="cup", stage="cup_final", game_date=date(2020, 12, 2), season_end_year=2021)
    assert "cup" not in {i for slate in ts.slates([*GAMES, extra]) for i in slate.ids}


# --- The filter ------------------------------------------------------------------------------------------------


def test_the_filter_equals_a_direct_gaussian_computation():
    """Three dates over two seasons: forecasts and likelihood from the joint normal distribution of everything."""
    games = [Game("1", date(2019, 1, 1), 2019, "BOS", "NYK", 120, 101), Game("2", date(2019, 1, 1), 2019, "LAL", "DEN", 99, 104),
             Game("3", date(2019, 1, 4), 2019, "NYK", "LAL", 111, 118), Game("4", date(2019, 11, 1), 2020, "DEN", "BOS", 90, 95),
             Game("5", date(2019, 11, 1), 2020, "NYK", "LAL", 101, 95, neutral_site=True)]
    p = PARAMETERS
    data = ts.slates(games)
    mean, start = ts._initial(p, 1)
    transition = np.eye(ts.STATES)
    covariances = [start]
    transitions = [transition]
    daily = np.diag([p["day_attack"] ** 2] * ts.N + [p["day_defence"] ** 2] * ts.N + [p["day_level"] ** 2, 0])
    yearly = np.diag([p["year_attack"] ** 2] * ts.N + [p["year_defence"] ** 2] * ts.N
                     + [p["year_level"] ** 2, p["year_home"] ** 2])
    shrink = np.diag([p["phi"]] * (2 * ts.N) + [1, 1])
    transitions += [np.eye(ts.STATES), shrink]
    noises = [None, 3 * daily, yearly]
    for step in (1, 2):
        covariances.append(transitions[step] @ covariances[-1] @ transitions[step].T + noises[step])
    designs = []
    for slate in data:
        n = len(slate.home)
        h = np.zeros((2 * n, ts.STATES))
        for i in range(n):
            for row, own, other in ((i, slate.home[i], slate.away[i]), (i + n, slate.away[i], slate.home[i])):
                h[row, own] += 1
                h[row, ts.N + other] -= 1
                h[row, ts.LEVEL] = 1
                h[row, ts.HOME] = slate.court[row]
        designs.append(h)
    means = [mean[:, 0], mean[:, 0], shrink @ mean[:, 0]]
    y = np.concatenate([slate.y for slate in data])
    centre = np.concatenate([h @ m for h, m in zip(designs, means, strict=True)])
    blocks = [[None] * 3 for _ in range(3)]
    for a in range(3):
        for b in range(a, 3):
            carry = np.eye(ts.STATES)
            for step in range(a + 1, b + 1):
                carry = transitions[step] @ carry
            blocks[a][b] = designs[a] @ covariances[a] @ carry.T @ designs[b].T
            blocks[b][a] = blocks[a][b].T
        n = len(data[a].home)
        noise = p["sigma"] ** 2 * (np.eye(2 * n) + p["r"] * (np.eye(2 * n, k=n) + np.eye(2 * n, k=-n)))
        blocks[a][a] = blocks[a][a] + noise
    joint = np.block(blocks)
    residual = y - centre
    sign, logdet = np.linalg.slogdet(joint)
    expected = -0.5 * (logdet + len(y) * math.log(2 * math.pi) + residual @ np.linalg.solve(joint, residual))
    likelihood, _, found = ts.run_filter(p, data, forecast_season=2020)
    assert sign > 0 and likelihood == pytest.approx(expected, abs=1e-8)
    known = sum(2 * len(s.home) for s in data[:2])
    gain = np.linalg.solve(joint[:known, :known], joint[:known, known:]).T
    last_mean = centre[known:] + gain @ residual[:known]
    last_cov = joint[known:, known:] - gain @ joint[:known, known:]
    n = len(data[2].home)
    for i, game_id in enumerate(data[2].ids):
        assert (found[game_id].home, found[game_id].away) == pytest.approx((last_mean[i], last_mean[i + n]), abs=1e-8)
        assert np.allclose(found[game_id].covariance, last_cov[np.ix_([i, i + n], [i, i + n])], atol=1e-8)


def test_schedule_effects_inside_the_likelihood_equal_a_grid_of_fixed_effects():
    games = calendar((2019,), days=25, seed=3)
    data = ts.slates(games, ts.schedule_facts(games))
    data = [replace_x(s, s.x[:, [3, 9]]) for s in data]  # own and opponent's travel
    best, effects, _ = ts.run_filter(PARAMETERS, data)
    for shift in ((0.1, 0), (0, 0.1), (-0.1, 0.1)):
        assert ts.run_filter(PARAMETERS, data, effects + np.asarray(shift))[0] < best
    assert ts.run_filter(PARAMETERS, data, effects)[0] == pytest.approx(best)


def replace_x(slate: ts.Slate, x: np.ndarray) -> ts.Slate:
    return replace(slate, x=x)


def test_effects_and_strengths_are_recovered_from_simulated_scores():
    games = calendar((2019, 2020), days=60, seed=5)
    facts = ts.schedule_facts(games)
    true = np.asarray([0, 0, 0, -1.5, 0, 0, 0, 0, 0, 1.0, 0, 0], dtype=float)
    moved = []
    for g in games:
        own = facts[g.game_id]
        home, away = np.concatenate([own[0], own[1]]) @ true, np.concatenate([own[1], own[0]]) @ true
        moved.append(replace(g, home_score=g.home_score + home, away_score=g.away_score + away))
    data = [replace_x(s, s.x[:, [3, 9]]) for s in ts.slates(moved, facts)]
    effects = ts.run_filter(PARAMETERS, data)[1]
    assert effects == pytest.approx([-1.5, 1.0], abs=0.6)


def test_the_likelihood_fit_finds_the_noise_of_a_simulation():
    games = calendar((2019,), days=30, seed=7)
    start = {**ts.START, "sigma": 8.0, "r": 0.0}
    found = ts.fit(ts.slates(games), 2020, start)
    assert found.audit["converged"]
    assert found.parameters["sigma"] == pytest.approx(math.sqrt(25 + 81), abs=0.8)
    assert found.parameters["r"] == pytest.approx(25 / 106, abs=0.09)
    assert found.audit["log_likelihood"] > ts.run_filter(start, ts.slates(games))[0]


def test_a_neutral_game_has_no_home_advantage():
    pair = [Game("a", date(2019, 1, 1), 2019, "BOS", "NYK"), Game("b", date(2019, 1, 1), 2019, "LAL", "DEN", neutral_site=True)]
    found = ts.run_filter(PARAMETERS, ts.slates(pair), forecast_season=2019)[2]
    assert found["a"].home - found["a"].away == pytest.approx(2.5) and found["b"].home == found["b"].away


# --- Schedule facts --------------------------------------------------------------------------------------------


def test_schedule_facts_on_a_hand_made_calendar():
    games = [Game("1", date(2020, 12, 22), 2021, "BOS", "NYK"), Game("2", date(2020, 12, 23), 2021, "DEN", "BOS"),
             Game("3", date(2020, 12, 25), 2021, "TOR", "BOS"), Game("4", date(2020, 12, 29), 2021, "LAL", "BOS", neutral_site=True),
             Game("5", date(2020, 12, 31), 2021, "UTA", "BOS"), Game("6", date(2020, 12, 31), 2021, "DEN", "LAL"),
             Game("7", date(2021, 10, 20), 2022, "TOR", "BOS")]
    facts = ts.schedule_facts(games)
    named = lambda i, side: dict(zip(ts.FACTS, facts[i][side], strict=True))  # noqa: E731
    assert named("1", 0) == {"No rest": 0, "Long rest": 1, "Games in 7 days": 0, "Travel": 0, "Time zones": 0, "Visitor at altitude": 0}
    assert named("1", 1)["Travel"] == pytest.approx(0.30, abs=0.02)  # New York to Boston
    second = named("2", 1)
    assert (second["No rest"], second["Games in 7 days"], second["Time zones"], second["Visitor at altitude"]) == (1, 1, 2, 1)
    assert second["Travel"] == pytest.approx(2.84, abs=0.05) and named("2", 0)["Visitor at altitude"] == 0
    third = named("3", 1)  # one day off, Denver to Tampa
    assert (third["No rest"], third["Long rest"], third["Games in 7 days"], third["Time zones"]) == (0, 0, 2, 2)
    assert third["Travel"] == pytest.approx(ts.distance(ts.CITIES["DEN"], ts.TAMPA))
    fourth = named("4", 1)
    assert (fourth["Long rest"], fourth["Games in 7 days"], fourth["Travel"], fourth["Time zones"]) == (1, 3, 0, 0)
    fifth = named("5", 1)  # home again after the neutral game; 22 December is nine days ago
    assert fifth["Games in 7 days"] == 2 + 0 and fifth["Travel"] == pytest.approx(ts.distance(ts.CITIES["BOS"], ts.CITIES["UTA"]))
    assert named("6", 0)["Long rest"] == 1 and named("6", 1)["Visitor at altitude"] == 1
    assert named("7", 1)["Long rest"] == 1 and named("7", 1)["Travel"] == pytest.approx(ts.distance(ts.CITIES["BOS"], ts.CITIES["TOR"]))


def test_games_of_the_date_itself_do_not_count():
    day = date(2020, 12, 22)
    games = [Game("1", day, 2021, "BOS", "NYK"), Game("2", day, 2021, "DEN", "LAL")]
    assert all(np.all(value[:, 2] == 0) for value in ts.schedule_facts(games).values())


def test_time_zones_follow_the_date():
    assert ts.zone_gap(ts.CITIES["PHX"], ts.CITIES["DEN"], date(2021, 1, 5)) == 0
    assert ts.zone_gap(ts.CITIES["PHX"], ts.CITIES["DEN"], date(2021, 4, 5)) == 1
    assert ts.zone_gap(ts.CITIES["BOS"], ts.CITIES["LAL"], date(2021, 1, 5)) == 3


def test_every_team_has_a_city():
    assert set(ts.CITIES) == set(ts.TEAMS) and len(ts.TEAMS) == 30


# --- Fusion ----------------------------------------------------------------------------------------------------


def members_and_scores(count: int = 4, games: int = 300, seed: int = 1) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    truth = rng.normal(112, 8, (games, 1, 2))
    return truth + rng.normal(0, np.arange(3, 3 + count)[None, :, None], (games, count, 2)), truth[:, 0] + rng.normal(0, 10, (games, 2))


def test_the_general_fusion_equals_production_for_four_members():
    points, actual = members_and_scores()
    for strategy in ("equal", "shared", "separate"):
        mine, theirs = study.fit_weights(strategy, points, actual), Fusion.fit(strategy, points, actual)
        assert mine[0].tolist() == list(theirs.margin) and mine[1].tolist() == list(theirs.total)
        assert np.array_equal(study.combine(mine, points), theirs.combine(points))
    design, target = points[:, :, 0], actual[:, 0]
    assert np.array_equal(study.simplex(design, target), _simplex(design, target))


def test_a_perfect_fifth_member_gets_the_weight_and_a_useless_one_does_not():
    points, actual = members_and_scores()
    rng = np.random.default_rng(2)
    for extra, low, high in ((actual + rng.normal(0, 0.1, actual.shape), 0.95, 1), (rng.normal(112, 60, actual.shape), 0, 0.05)):
        weights = study.fit_weights("separate", np.concatenate([points, extra[:, None]], axis=1), actual)
        assert all(w.sum() == pytest.approx(1) and low <= w[-1] <= high for w in weights)


def test_the_strategy_is_chosen_like_production():
    from nba_win_estimator.v40_experiment import _choose_fusion

    points, actual = members_and_scores(games=300, seed=4)
    days = [date(2022, 1, 1) + timedelta(days=i // 5) for i in range(300)]
    rows = [SimpleNamespace(game=SimpleNamespace(game_date=d, home_score=a[0], away_score=a[1], season_end_year=2022))
            for d, a in zip(days, actual, strict=True)]
    fusions, winner, _ = _choose_fusion(rows, points, sorted(set(days)))
    strategy, weights = study.choose_fusion(days, points, actual, sorted(set(days)))
    assert strategy == winner and weights[0].tolist() == list(fusions[winner].margin)


def test_the_fifth_member_is_matched_by_game_id():
    points = np.zeros((2, 4, 2))
    joined = study.with_member(points, ["b", "a"], {"a": np.asarray([1.0, 2.0]), "b": np.asarray([3.0, 4.0])})
    assert joined[:, 4].tolist() == [[3.0, 4.0], [1.0, 2.0]] and study.with_member(points, ["b", "a"], None) is points


def test_members_survive_the_cache_with_missing_points():
    value = study.Members(2022, [date(2021, 1, 1)], [date(2021, 3, 1)], ["a"], np.full((1, 4, 2), 1.1), ["b"],
                          np.full((1, 4, 2), 2.2), ["c"], np.where(np.arange(8).reshape(1, 4, 2) < 2, np.nan, 3.3))
    back = study.Members.from_json(json.loads(json.dumps(value.to_json())))
    assert back.test_ids == ["c"] and np.array_equal(back.test_points, value.test_points, equal_nan=True)
    assert back.weights_dates == value.weights_dates and np.array_equal(back.fusion_points, value.fusion_points)


# --- Rule and tables -------------------------------------------------------------------------------------------


def outcome(variant: str, log_loss: float, total: float, p: float = 0.01) -> list[dict]:
    return [{"variant": variant, "metric": "log loss", "difference": log_loss, "p_holm": p},
            {"variant": variant, "metric": "total MAE", "difference": total, "p_holm": p}]


@pytest.mark.parametrize(("log_loss", "total", "p", "passes"), [
    (-0.002, 0.10, 0.049, True), (-0.0019, 0.0, 0.01, False), (-0.002, 0.101, 0.01, False),
    (0.005, -0.05, 0.049, True), (0.0051, -0.05, 0.01, False), (0.0, -0.049, 0.01, False),
    (-0.01, -0.2, 0.05, False)])
def test_the_rule_at_its_limits(log_loss, total, p, passes):
    found = study.decide(outcome("M5a", log_loss, total, p) + outcome("M5b", 0.0, 0.0, 1.0))
    assert found["variants"]["M5a"]["worth_pursuing"] is passes and found["choice"] == ("M5a" if passes else None)


def test_the_simpler_variant_wins_when_both_pass():
    assert study.decide(outcome("M5a", -0.002, 0) + outcome("M5b", -0.004, 0))["choice"] == "M5a"
    assert study.decide(outcome("M5a", 0, 0) + outcome("M5b", -0.004, 0))["choice"] == "M5b"
    assert study.decide(outcome("M5a", 0, 0) + outcome("M5b", 0, 0))["choice"] is None


def test_a_large_gain_is_marked_suspicious():
    found = study.decide(outcome("M5a", -0.011, -0.31) + outcome("M5b", -0.01, -0.3))["variants"]
    assert found["M5a"]["suspicious"] == ["log loss", "total MAE"] and not found["M5b"]["suspicious"]


def frames(games: int = 600, better: float = 0.0, seed: int = 0) -> dict:
    rng = np.random.default_rng(seed)
    margin, total = rng.normal(2, 13, games), rng.normal(225, 18, games)
    win = (margin > 0).astype(float)
    base = 1 / (1 + np.exp(-margin * 0.05 - rng.normal(0, 0.3, games)))

    def model(shift: float) -> dict:
        return {"p": np.clip(base + shift * (win - base), 0.01, 0.99), "margin": margin * 0.3,
                "total": 225 + shift * (total - 225)}

    played = np.arange(games) % 80
    return {2023: {"season": 2023, "ids": [str(i) for i in range(games)],
                   "dates": [date(2022, 10, 20) + timedelta(days=i // 4) for i in range(games)], "win": win,
                   "margin": margin, "total": total, "played": played,
                   "early": played < 15,
                   "models": {study.PRESENT: model(0.0), f"{study.PRESENT} + M5a": model(better),
                              f"{study.PRESENT} + M5b": model(0.0)}}}


def test_the_primary_table_is_new_minus_present_with_holm_over_four():
    data = study.pooled(frames(better=0.05), (2023,))
    rows = study.primary_table(data, "pooled", "development", True)
    assert len(rows) == 4 and all("p_holm" in row for row in rows)
    first = rows[0]
    assert first["difference"] == pytest.approx(first["with_m5"] - first["present"]) and first["difference"] < 0
    found = study.decide(rows)
    assert found["choice"] == "M5a" and not found["variants"]["M5b"]["worth_pursuing"]
    assert "p_holm" not in study.primary_table(data, "x", "descriptive", False)[0]


def test_early_and_later_games_split_the_cohort():
    value = frames()
    early, later = (study.pooled(value, (2023,), part) for part in ("early", "later"))
    assert len(early["dates"]) + len(later["dates"]) == 600 and early["played"].max() == 14 == later["played"].min() - 1


def test_uncertainty_by_phase_counts_every_game_once():
    value = frames()
    for variant in study.VARIANTS:
        value[2023]["models"][variant] = value[2023]["models"][study.PRESENT] | {
            "margin_sd": np.full(600, 13.0), "total_sd": np.full(600, 18.0)}
    rows = [r for r in study.uncertainty_table(study.pooled(value, (2023,)), "x")
            if r["variant"] == "M5a" and r["target"] == "total"]
    assert rows[0]["games"] == 600 == sum(r["games"] for r in rows[1:])
    assert rows[0]["coverage_80"] == pytest.approx(0.8, abs=0.06) and rows[0]["sd_z"] == pytest.approx(1, abs=0.1)


def test_a_model_missing_in_one_season_is_left_out_of_the_pool():
    first, second = frames()[2023], frames(seed=1)[2023]
    second["models"] = {**second["models"], "v3": second["models"][study.PRESENT]}
    assert "v3" not in study.pooled({2022: first, 2023: second}, (2022, 2023))["models"]
    assert "v3" in study.pooled({2022: first, 2023: second}, (2023,))["models"]


def points_near(count: int, seed: int) -> np.ndarray:
    return np.random.default_rng(seed).normal(112, 9, (count, 2))


def test_the_gate_stops_on_any_difference():
    from nba_win_estimator.recalibration_forecasts import ReproductionError

    calibration = study.ScoreCalibration.fit(points_near(30, 0), points_near(30, 1), "normal")
    points = np.full((1, 4, 2), 110.0)
    members = study.Members(2022, [], [], [], points[:0], [], points[:0], ["a"], points)
    weights = (np.full(4, 0.25), np.full(4, 0.25))
    present = study.Ensemble(MODEL_NAMES, "equal", weights, calibration, points[:, 0])
    even = dict.fromkeys(MODEL_NAMES, 0.25)
    stored = SimpleNamespace(game_ids=["a"], points={**{n: points[:, 0] for n in MODEL_NAMES}, "ensemble": points[:, 0]},
                             fusion={"strategy": "equal", "margin": even, "total": even}, calibrated=lambda: calibration)
    assert study.gate_r0(members, present, stored)["passed"]
    for change in ({"fusion": {"strategy": "shared", "margin": even, "total": even}},
                   {"points": {**stored.points, "ensemble": points[:, 0] + 1e-8}}, {"game_ids": ["b"]}):
        with pytest.raises(ReproductionError):
            study.gate_r0(members, present, SimpleNamespace(**{**vars(stored), **change}))


def test_outputs_stay_outside_the_data_directory(tmp_path):
    arguments = ["--data-dir", str(tmp_path), "--stage10-cache", str(tmp_path)]
    with pytest.raises(ValueError, match="outside"):
        study.main([*arguments, "--cache", str(tmp_path / "c"), "--output", str(tmp_path / "o")])
