"""Stage 4, Part A: spreads that depend on the game, on synthetic data. No real data is read."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from types import SimpleNamespace

import numpy as np
import pytest

from nba_win_estimator import game_uncertainty_study as study
from nba_win_estimator.q1_absence import CoreIndex
from nba_win_estimator.q1_data import PlayerLine, TeamPlayers


def season(year: int, games: int = 1200, seed: int | None = None, effect: float = 0.5) -> study.Games:
    """Errors grow with the disagreement of the models by a known rule."""
    rng = np.random.default_rng(year if seed is None else seed)
    disagreement = rng.gamma(4, 0.5, games)
    played = np.arange(games) * 82 // games
    sd = 14 * np.exp(effect * (disagreement - 2))
    forecast = rng.normal(225, 8, games)
    return study.Games(year, [f"{year}-{i}" for i in range(games)],
                       [date(year - 1, 10, 20) + timedelta(days=i // 8) for i in range(games)],
                       forecast + 1.5 + rng.normal(0, sd), forecast, 1.5, disagreement, played < 15, played >= 54,
                       rng.random(games) < 0.4, forecast, np.abs(rng.normal(0, 6, games)),
                       rng.integers(0, 3, games).astype(float))


def world(effect: float = 0.5) -> dict[int, study.Games]:
    return {year: season(year, effect=effect) for year in range(2021, 2027)}


def present(games: study.Games, residuals: np.ndarray | None = None) -> study.Spread:
    found = np.random.default_rng(9).normal(1.5, 16, 400) if residuals is None else residuals
    found = found - found.mean() + games.centre_error
    return study.constant(games.forecast, found, {80: tuple(np.quantile(found, (0.1, 0.9))),
                                                  95: tuple(np.quantile(found, (0.025, 0.975)))})


# --- Leakage and date order ------------------------------------------------------------------------------------


def test_no_result_of_the_season_or_later_changes_its_distributions():
    games = world()
    first, _ = study.score_season(games, 2024, present(games[2024]))
    changed = {y: replace(value, y=value.y + 500 * (y >= 2024)) for y, value in games.items()}
    second, _ = study.score_season(changed, 2024, present(games[2024]))
    for name in (study.R, study.U1, study.U2):
        for level in study.LEVELS:
            assert all(np.array_equal(a, b) for a, b in zip(first.spreads[name].interval(level),
                                                            second.spreads[name].interval(level), strict=True))
    assert np.array_equal(first.high, second.high)


def test_an_earlier_result_does_change_them():
    games = world()
    first, _ = study.score_season(games, 2024, present(games[2024]))
    changed = games | {2022: replace(games[2022], y=games[2022].y * 1.2)}
    second, _ = study.score_season(changed, 2024, present(games[2024]))
    for name in (study.R, study.U1, study.U2):
        assert not np.array_equal(first.spreads[name].interval(80)[1], second.spreads[name].interval(80)[1])
    assert [g.season for g in study.earlier(games, 2024)] == [2021, 2022, 2023]


def box(day: date, players: list[str], year: int = 2023, team: str = "BOS") -> TeamPlayers:
    lines = tuple(PlayerLine(name, name, 30.0 - i, i < 5, 10) for i, name in enumerate(players))
    return TeamPlayers(f"{day}", day, year, team, "home", lines)


def index_of(*boxes: TeamPlayers) -> CoreIndex:
    return CoreIndex({(value.game_id, value.team_id): value for value in boxes})


def test_the_core_player_trait_reads_only_earlier_boxes():
    names = ["a", "b", "c", "d", "e", "f"]
    past = [box(date(2022, 11, day), names) for day in range(1, 7)]
    target = date(2022, 11, 20)
    base = index_of(*past)
    assert study.core_missing(base, "BOS", 2023, target) == 0
    later = index_of(*past, box(target, ["x", "y"]), box(date(2022, 11, 22), ["x", "y"]))
    assert study.core_missing(later, "BOS", 2023, target) == 0
    without = index_of(*past, box(date(2022, 11, 18), names[2:5]))
    assert study.core_missing(without, "BOS", 2023, target) == 2
    assert study.core_missing(without, "BOS", 2023, date(2022, 11, 18)) == 0


def test_a_missing_previous_box_falls_back_to_the_last_valid_one():
    names = ["a", "b", "c", "d", "e", "f"]
    boxes = [box(date(2022, 11, day), names) for day in range(1, 7)] + [box(date(2022, 11, 8), names[1:])]
    assert study.core_missing(index_of(*boxes), "BOS", 2023, date(2022, 11, 12)) == 1  # the box of 10 November is absent


def test_the_first_game_of_a_season_has_nobody_missing():
    old = index_of(*(box(date(2022, 3, day), ["a", "b", "c", "d", "e"], 2022) for day in range(1, 5)),
                   box(date(2022, 4, 1), ["c", "d", "e"], 2022))
    assert study.core_missing(old, "BOS", 2023, date(2022, 10, 20)) == 0
    assert study.core_missing(old, "BOS", 2022, date(2022, 4, 3)) == 2


# --- Distributions ---------------------------------------------------------------------------------------------


def test_crps_equals_the_direct_computation():
    rng = np.random.default_rng(1)
    atoms = np.sort(rng.normal(0, 10, 57))
    for u in (-40.0, float(atoms[3]), 0.3, 25.0, 60.0):
        direct = np.abs(atoms - u).mean() - np.abs(atoms[:, None] - atoms[None, :]).mean() / 2
        assert study.crps(atoms, np.asarray([u]))[0] == pytest.approx(direct, abs=1e-10)


def test_a_scaled_distribution_scales_its_crps_and_interval():
    atoms, offsets = study.symmetric(np.random.default_rng(2).gamma(2, 5, 300))
    y = np.asarray([110.0, 95.0])
    spread = study.Spread(np.asarray([100.0, 100.0]), np.asarray([2.0, 0.5]), np.zeros(2, dtype=int), [atoms], [offsets])
    direct = [study.crps(np.sort(100 + s * atoms), np.asarray([v]))[0] for s, v in zip((2.0, 0.5), y, strict=True)]
    assert spread.crps(y) == pytest.approx(direct, abs=1e-9)
    low, high = spread.interval(80)
    assert (high - low)[0] == pytest.approx(4 * (high - low)[1]) and low + high == pytest.approx([200, 200])


def test_the_conformal_quantile_keeps_its_promise():
    assert study.conformal_quantile(np.arange(1, 10), 80) == 8  # ceil(0.8 * 10)
    assert study.conformal_quantile(np.arange(1, 6), 95) == 5
    rng = np.random.default_rng(3)
    hits = [abs(rng.normal()) <= study.conformal_quantile(np.abs(rng.normal(size=30)), 80) for _ in range(4000)]
    assert 0.785 <= np.mean(hits) <= 0.835


def test_every_distribution_has_the_same_mean():
    games = world()
    scored, _ = study.score_season(games, 2025, present(games[2025]))
    for name in (study.U0, study.R, study.U1, study.U2):
        assert scored.spreads[name].mean == pytest.approx(games[2025].forecast + 1.5, abs=1e-9)


def test_the_win_probability_is_the_smoothed_share_above_zero():
    spread = study.Spread(np.asarray([1.0, -30.0]), np.ones(2), np.zeros(2, dtype=int), [np.asarray([-3.0, -1.0, 0.0, 4.0])],
                          [{80: (0, 0), 95: (0, 0)}])
    assert spread.above_zero() == pytest.approx([2.5 / 5, 0.5 / 5])  # -3+1 and -1+1 = 0 are not wins


# --- Groups ----------------------------------------------------------------------------------------------------


CELLS = [(a, b, c) for a in (True, False) for b in (True, False) for c in (True, False)]


def test_full_cells_stay_apart():
    assert study.merged_groups(dict.fromkeys(CELLS, 250)) == {cell: cell for cell in CELLS}


def test_a_small_core_cell_joins_its_pair_only():
    counts = dict.fromkeys(CELLS, 300) | {(False, True, True): 249}
    found = study.merged_groups(counts)
    assert found[(False, True, True)] == found[(False, True, False)] == (False, True, None)
    assert found[(False, False, True)] == (False, False, True) and found[(True, True, True)] == (True, True, True)


def test_a_small_group_after_the_first_step_joins_its_season_part():
    counts = dict.fromkeys(CELLS, 300) | {(True, True, True): 100, (True, True, False): 140}
    found = study.merged_groups(counts)
    assert {found[cell] for cell in CELLS if cell[0]} == {(True, None, None)}
    assert found[(False, True, True)] == (False, True, True)


def test_a_small_season_part_joins_everything():
    counts = dict.fromkeys(CELLS, 300) | {cell: 60 for cell in CELLS if cell[0]}
    assert set(study.merged_groups(counts).values()) == {(None, None, None)}
    assert study.merged_groups({}) == dict.fromkeys(CELLS, (None, None, None))


def test_groups_are_split_at_the_median_of_the_fit_games():
    games = world()
    fit = study.earlier(games, 2024)
    limit = study.boundary(fit)
    assert limit == np.median(np.concatenate([games[y].disagreement for y in (2021, 2022, 2023)]))
    spread, audit = study.fit_groups(fit, games[2024])
    assert sum(row["fit_games"] for row in audit) == 3600 and min(row["fit_games"] for row in audit) >= study.MIN_CELL
    width = spread.interval(80)[1] - spread.interval(80)[0]
    high = games[2024].disagreement > limit
    assert width[high].min() > width[~high].max()


def test_group_names():
    assert study.group_name((True, False, None)) == "Early games, low disagreement"
    assert study.group_name((False, None, None)) == "Later games" and study.group_name((None, None, None)) == "All games"


# --- Scale model -----------------------------------------------------------------------------------------------


def test_a_known_scale_model_is_recovered():
    rng = np.random.default_rng(4)
    x = rng.normal(3, 2, (6000, 2))
    m = np.exp(2.0 + 0.2 * (x[:, 0] - 3))
    model = study.ScaleModel.fit(x, np.abs(rng.normal(0, m / np.sqrt(2 / np.pi))))
    assert model.coefficients == pytest.approx([2.0, 0.4, 0.0], abs=0.04)
    ratio = np.abs(rng.normal(0, m / np.sqrt(2 / np.pi))) / model.predict(x)
    assert ratio.mean() == pytest.approx(1, abs=0.04)


def test_inputs_outside_the_fitted_range_use_its_edge():
    x = np.column_stack([np.linspace(0, 1, 50), np.zeros(50)])
    model = study.ScaleModel.fit(x, 1 + np.linspace(0, 1, 50))
    assert model.predict(np.asarray([[9.0, 0.0]])) == model.predict(np.asarray([[1.0, 0.0]]))
    assert np.all(np.isfinite(model.predict(np.asarray([[0.5, 7.0]]))))  # a constant input has no effect


# --- Rule and tables -------------------------------------------------------------------------------------------


def outcome(variant: str, target: str, change: float, p: float = 0.01, coverage: float = 0.8, r: float = -0.004,
            r_p: float = 0.01, low: str | None = None) -> dict:
    names = [name for pair in study.TRAITS for name in pair]
    return {"variant": variant, "target": target, "relative_change": change, "p_holm": p, "versus_r": r, "versus_r_p": r_p,
            **{f"coverage 80: {name}": 0.7699 if name == low else coverage for name in names}}


def rows(first: dict, second: dict, others: float = 0.0) -> list[dict]:
    return [first, second, *(outcome(study.U2, t, others, 1.0) for t in study.TARGETS)]


@pytest.mark.parametrize(("total", "margin", "extra", "passes"), [
    (-0.005, 0.001, {}, True), (-0.0049, 0.0, {}, False), (-0.02, 0.0011, {}, False), (0.0, -0.005, {}, True),
    (-0.005, 0.0, {"p": 0.05}, False), (-0.02, 0.0, {"low": "Early games"}, False),
    (-0.02, 0.0, {"coverage": 0.77}, True), (-0.02, 0.0, {"coverage": 0.8301}, False)])
def test_the_rule_at_its_limits(total, margin, extra, passes):
    found = study.decide(rows(outcome(study.U1, "total", total, **extra), outcome(study.U1, "margin", margin, **extra)))
    assert found["variants"][study.U1]["worth_pursuing"] is passes
    assert found["choice"] == (study.U1 if passes else None)


def test_coverage_of_the_other_target_counts_too():
    found = study.decide(rows(outcome(study.U1, "total", -0.02), outcome(study.U1, "margin", 0.0, low="Later games")))
    assert not found["variants"][study.U1]["worth_pursuing"]
    assert found["variants"][study.U1]["coverage_outside"] == ["margin: Later games 0.770"]


def test_a_gain_from_the_larger_sample_is_named():
    same = study.decide(rows(outcome(study.U1, "total", -0.02, r=0.0, r_p=1.0), outcome(study.U1, "margin", 0.0)))
    assert same["choice"] == study.U1 and "not by telling games apart" in same["reading"]
    better = study.decide(rows(outcome(study.U1, "total", -0.02), outcome(study.U1, "margin", 0.0)))
    assert better["reading"] == f"{study.U1} is worth pursuing"
    large = study.decide(rows(outcome(study.U1, "total", -0.031), outcome(study.U1, "margin", 0.0)))
    assert large["variants"][study.U1]["suspicious"] == ["total"]


def pools(effect: float) -> dict[str, study.Pool]:
    games = world(effect)
    scored = [study.score_season(games, y, present(games[y]))[0] for y in study.DEVELOPMENT]
    return dict.fromkeys(study.TARGETS, study.pool(scored))


def test_a_real_effect_is_found_and_no_effect_is_not():
    strong = study.primary_table(pools(0.5), "x", "development", True)
    assert len(strong) == 4 and all(row["relative_change"] < -0.005 and row["versus_r"] < 0 for row in strong)
    assert strong[0]["difference"] == pytest.approx(strong[0]["crps"] - strong[0]["u0_crps"])
    none = study.primary_table(pools(0.0), "x", "development", True)
    assert all(abs(row["versus_r"]) < 0.003 for row in none)
    assert "p_holm" not in study.primary_table(pools(0.0), "x", "descriptive", False)[0]


@pytest.mark.parametrize("trait", ["early", "missing", "rest"])
def test_a_planted_effect_of_each_kind_reaches_the_rule(trait):
    """Errors made 60% (or, for rest, 35% per team) larger by one trait only: the variants that use it must gain.

    The coverage condition is not asked here: a correct model can still miss its limits by chance.
    """
    games = world(0.0)
    for year, value in games.items():
        size = 1.35 ** value.rest if trait == "rest" else np.where(getattr(value, trait), 1.6, 1.0)
        games[year] = replace(value, y=value.centre + (value.y - value.centre) * size)
    block = games[2022]
    scored = [study.score_season(games, y, present(games[y], block.y - block.forecast))[0] for y in study.DEVELOPMENT]
    rows = study.primary_table(dict.fromkeys(study.TARGETS, study.pool(scored)), "x", "development", True)
    found = study.decide(rows)["variants"]
    using = {"early": (study.U1, study.U2), "missing": (study.U1,), "rest": (study.U2,)}[trait]
    for variant in study.VARIANTS:
        gain = next(row["versus_r"] for row in rows if row["variant"] == variant)
        assert (gain < -0.004) == (variant in using), (variant, gain)
        assert bool(found[variant]["better_than_r"]) == (variant in using), found[variant]


def test_tables_count_every_game_once():
    data = pools(0.5)
    fifths = [r for r in study.fifth_table(data, "x") if r["variant"] == study.U2 and r["target"] == "total"]
    assert sum(r["games"] for r in fifths) == 3600
    assert [r["mean_absolute_error"] for r in fifths] == sorted(r["mean_absolute_error"] for r in fifths)
    table = [r for r in study.interval_table(data, "x") if r["variant"] == study.U1 and r["target"] == "total"]
    assert sum(r["games"] for r in table if r["kind"] == "cell") == 3600 == table[0]["games"]
    for yes, no in study.TRAITS:
        assert sum(r["games"] for r in table if r["group"] in (yes, no) and r["kind"] == "group") == 3600


def test_the_example_games_follow_the_rule():
    games = world()
    scored, _ = study.score_season(games, 2025, present(games[2025]))
    found = study.example_rows(scored, {i: "NYK at BOS" for i in games[2025].ids})
    width = np.sort(scored.values[study.U2]["width 80"])
    for row, share in zip(found, (0.1, 0.9), strict=True):
        own = row[f"{study.U2} 80 high"] - row[f"{study.U2} 80 low"]
        assert own == pytest.approx(width[round(share * (len(width) - 1))])


def test_the_probability_table_compares_with_both_references():
    games = {y: replace(v, y=v.y - 225, forecast=(v.forecast - 225)) for y, v in world().items()}
    scored = [study.score_season(games, y, present(games[y]))[0] for y in study.DEVELOPMENT]
    issued = {y: np.full(1200, 0.55) for y in study.DEVELOPMENT}
    table, bins = study.probability_table(scored, issued, "x")
    named = {row["probability"]: row for row in table}
    assert list(named) == ["Issued", study.U0, study.R, study.U1, study.U2]
    assert named[study.U2]["versus_issued"] == pytest.approx(named[study.U2]["log_loss"] - named["Issued"]["log_loss"])
    assert "versus_issued" not in named["Issued"] and bins


# --- Inputs ----------------------------------------------------------------------------------------------------


def test_season_games_read_only_what_they_should():
    points = np.asarray([[112.0, 108.0], [np.nan, np.nan], [100.0, 104.0]])
    members = {n: points + shift for n, shift in zip(study.MODEL_NAMES, (0, 1, 2, 3), strict=True)}
    value = SimpleNamespace(
        game_ids=["a", "b", "c"], dates=[date(2023, 1, 1)] * 3, actual=np.asarray([[120.0, 100], [1, 2], [90, 99]]),
        points=members | {"ensemble": points}, available=np.asarray([True, False, True]),
        calibrated=lambda: SimpleNamespace(margin_bias=0.7, total_bias=-1.2))
    rows = {i: SimpleNamespace(features={"home_games_played": h, "away_games_played": a, "home_back_to_back": 1,
                                         "away_back_to_back": None}) for i, h, a in (("a", 14, 30), ("b", 1, 1), ("c", 54, 55))}
    missing = {"a": True, "b": False, "c": False}
    total, keep = study.season_games(2023, "total", value, rows, missing)
    margin, _ = study.season_games(2023, "margin", value, rows, missing)
    assert total.ids == ["a", "c"] and keep.tolist() == [0, 2]
    assert total.y.tolist() == [220, 189] and margin.y.tolist() == [20, -9]
    assert total.centre.tolist() == pytest.approx([218.8, 202.8]) and margin.centre.tolist() == pytest.approx([4.7, -3.3])
    assert total.early.tolist() == [True, False] and total.late.tolist() == [False, True] and total.rest.tolist() == [1, 1]
    assert total.disagreement == pytest.approx([2 * np.std([0, 1, 2, 3])] * 2) and margin.disagreement == pytest.approx([0, 0])
    quarter, _ = study.season_games(2023, study.Q1, value, rows, missing, {"a": 0.25, "c": 0.26}, {"a": 60}, 0.5)
    assert quarter.ids == ["a"] and quarter.forecast.tolist() == [55] and quarter.centre.tolist() == [55.5]


def test_the_last_third_follows_the_dates():
    games = season(2023)
    mask = study.last_third(games)
    dates = sorted(set(games.dates))
    assert {d for d, m in zip(games.dates, mask, strict=True) if m} == set(dates[2 * len(dates) // 3:])


def test_outputs_stay_outside_the_data_directory(tmp_path):
    with pytest.raises(ValueError, match="outside"):
        study.main(["--data-dir", str(tmp_path), "--stage10-cache", str(tmp_path), "--output", str(tmp_path / "o")])
