"""Stage 5: the starter-bench gap and first-quarter points, on synthetic data. No real data is read."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from types import SimpleNamespace

import numpy as np
import pytest

from nba_win_estimator import q1_starters_study as study
from nba_win_estimator.data import Game
from nba_win_estimator.market_history_metrics import paired_interval
from nba_win_estimator.q1_data import PlayerLine, TeamPlayers

START = date(2023, 10, 20)


def box(day: date, starters: float = 15, bench: float = 5, team: str = "BOS", season: int = 2024, side: str = "home",
        swap: bool = False) -> TeamPlayers:
    """Five starters with 36 minutes and five bench players with 12; the values are points per player."""
    lines = [PlayerLine(str(i), f"P{i}", 36.0 if i < 5 else 12.0, (i < 5) != swap, starters if i < 5 else bench)
             for i in range(10)]
    lines.append(PlayerLine("99", "Did not play", None, False, None))
    return TeamPlayers(f"{day}-{team}", day, season, team, side, tuple(lines))


def points(value: TeamPlayers) -> dict:
    return {line.athlete_id: line.points for line in value.lines}


def previous_season(gap: float = 2.0, team: str = "NYK") -> TeamPlayers:
    """A season whose league gap is known: the starters score ``gap`` more per 36 minutes than the bench."""
    return box(date(2023, 1, 10), 12 + gap, 4, team=team, season=2023)


# --- The gap ---------------------------------------------------------------------------------------------------


def test_raw_gap_is_starters_minus_bench_per_36_minutes():
    # Starters 75 points in 180 minutes, bench 25 in 60: both 15 per 36.
    assert study.unit_sums(box(START), points(box(START))).tolist() == [75, 180, 25, 60]
    assert float(study.raw_gap([75, 180, 25, 60])) == pytest.approx(0)
    assert float(study.raw_gap([100, 180, 25, 60])) == pytest.approx(5)
    assert np.isnan(study.raw_gap([75, 180, 0, 0]))


def test_shrinkage_toward_the_league_gap_of_the_season_before():
    games = [box(START + timedelta(days=2 * i), 20) for i in range(12)]  # raw gap 5
    index = study.GapIndex([previous_season(2.0), *games], points)
    assert index.league[2023] == pytest.approx(2)
    assert index.gap("BOS", 2024, START) == pytest.approx(2)  # no game yet
    assert index.gap("BOS", 2024, START + timedelta(days=1)) == pytest.approx((1 * 5 + 5 * 2) / 6)
    assert index.gap("BOS", 2024, START + timedelta(days=60)) == pytest.approx((10 * 5 + 5 * 2) / 15)


def test_the_window_holds_the_last_ten_games_of_the_season():
    old = [box(START + timedelta(days=i), 40) for i in range(5)]
    recent = [box(START + timedelta(days=10 + i), 20) for i in range(10)]
    index = study.GapIndex([previous_season(), *old, *recent], points)
    assert len(index.window("BOS", 2024, START + timedelta(days=60))) == 10
    assert index.gap("BOS", 2024, START + timedelta(days=60)) == pytest.approx((10 * 5 + 5 * 2) / 15)
    assert index.window("BOS", 2025, START + timedelta(days=400)) == []


def test_the_window_sums_minutes_and_does_not_average_games():
    short = TeamPlayers("short", START, 2024, "BOS", "home", (PlayerLine("1", "A", 10.0, True, 20),
                                                              PlayerLine("2", "B", 10.0, False, 0)))
    index = study.GapIndex([previous_season(), short, box(START + timedelta(days=1))], points)
    raw = 36 * (95 / 190 - 25 / 70)
    assert index.gap("BOS", 2024, START + timedelta(days=5)) == pytest.approx((2 * raw + 5 * 2) / 7)


def test_games_on_or_after_the_date_never_change_a_gap():
    day = START + timedelta(days=10)
    past = [box(START + timedelta(days=i), 18) for i in range(6)]
    base = study.GapIndex([previous_season(), *past], points).gap("BOS", 2024, day)
    for later in (day, day + timedelta(days=1)):
        index = study.GapIndex([previous_season(), *past, box(later, 60, 0)], points)
        assert index.gap("BOS", 2024, day) == base


def test_the_lineup_of_the_target_game_is_never_used():
    day = START + timedelta(days=10)
    past = [box(START + timedelta(days=i), 18) for i in range(6)]
    found = [study.GapIndex([previous_season(), *past, target], points).gap("BOS", 2024, day)
             for target in (box(day), box(day, swap=True))]
    assert found[0] == found[1]


def test_earlier_games_count_as_they_were_started_then():
    day = START + timedelta(days=10)
    first = study.GapIndex([previous_season(), box(START, 20)], points).gap("BOS", 2024, day)
    second = study.GapIndex([previous_season(), box(START, 20, swap=True)], points).gap("BOS", 2024, day)
    assert first == pytest.approx((5 + 10) / 6) and second == pytest.approx((-5 + 10) / 6)


def test_a_box_without_plus_minus_leaves_the_sums_but_keeps_its_place_in_the_window():
    def values(item: TeamPlayers) -> dict:
        found = points(item)
        return found | {"3": None} if item.game_date == START + timedelta(days=5) else found

    games = [box(START + timedelta(days=i), 20) for i in range(12)]
    index = study.GapIndex([previous_season(), *games], values)
    assert len(index.window("BOS", 2024, START + timedelta(days=60))) == 9
    assert index.gap("BOS", 2024, START + timedelta(days=60)) == pytest.approx((9 * 5 + 5 * 2) / 14)


def test_plus_minus_text():
    assert [study.parse_plus_minus(v) for v in ("+7", "-12", "0", None, "", "--")] == [7, -12, 0, None, None, None]


# --- Frames, sides and the fit ---------------------------------------------------------------------------------


def test_frame_puts_every_team_on_its_side():
    day = START + timedelta(days=20)
    boxes = [previous_season(), box(START, 20, team="BOS"), box(START, 10, team="PHI")]
    before = study.GapIndex(boxes, points)
    # The boxes of the target game itself are known to the index and must stay outside the frame.
    index = study.GapIndex([*boxes, box(day, 60, 0, team="BOS"), box(day, 0, 60, team="PHI")], points)
    rows = {i: SimpleNamespace(game=Game(i, 2024, day, "BOS", "PHI", 110, 100),
                               features={"league_q1_share": None if i == "c" else 0.25}) for i in "abcd"}
    labels = {i: SimpleNamespace(home_q1=31, away_q1=22) for i in "abc"}
    value = SimpleNamespace(season=2024, game_ids=list("abcd"), available=np.asarray([True, False, True, True]),
                            points={"ensemble": np.asarray([[120.0, 100.0]] * 4)})
    frame = study.build_frame(value, rows, labels, {study.POINTS: index}, lambda game: False)
    assert frame.ids == ["a"]  # b has no forecast, c no league share, d no label
    assert frame.b0.tolist() == [[30, 25]] and frame.residual.tolist() == [[1, -3]]
    home, away = before.gap("BOS", 2024, day), before.gap("PHI", 2024, day)
    assert home > away and frame.gaps[study.POINTS].tolist() == [[home, away]]
    assert study.design(frame.gaps[study.POINTS]).tolist() == [[1, home, away], [1, away, home]]


def world(own: float = 0.0, other: float = 0.0, games: int = 1200, noise: float = 6.0, level: float = 0.4,
          ) -> dict[int, study.Frame]:
    """Seasons whose Q1 points follow B0 + level + own * gap + other * opponent gap + noise."""
    frames = {}
    for season in study.SEASONS:
        rng = np.random.default_rng(season)
        gaps = rng.normal(1.0, 2.0, (games, 2))
        b0 = rng.normal(28, 1, (games, 2))
        y = b0 + level + own * gaps + other * gaps[:, ::-1] + rng.normal(0, noise, (games, 2))
        dates = [date(season - 1, 10, 20) + timedelta(days=i // 8) for i in range(games)]
        teams = [(f"T{a}", f"T{b}") for a, b in rng.integers(0, 15, (games, 2)) * [1, 1] + [0, 15]]
        frames[season] = study.Frame(season, [f"{season}-{i}" for i in range(games)], dates, teams, y, b0,
                                     {name: gaps for name in study.VARIANTS}, rng.random(games) < 0.4)
    return frames


def result(frames) -> tuple[list[dict], dict]:
    scored = {s: study.score(frames, s)[0] for s in study.DEVELOPMENT}
    rows = study.comparison_rows(list(scored.values()), "development pooled", "development")
    for season, value in scored.items():
        rows += study.comparison_rows([value], study.period_label(season), "development")
    return rows, study.decide(rows)


def test_own_and_opponent_coefficients_are_recovered():
    found = study.fit(list(world(0.5, -0.3, noise=0.5).values()), study.POINTS)
    assert found.coefficients == pytest.approx([0.4, 0.5, -0.3], abs=0.03)
    assert found.shift(np.asarray([[2.0, 1.0]]))[0] == pytest.approx([1.1, 0.3], abs=0.1)


def test_no_result_of_the_season_or_later_changes_its_coefficients():
    frames = world(0.5)
    _, first = study.score(frames, 2024)
    changed = {s: replace(f, y=f.y + 50 * f.gaps[study.POINTS] * (s >= 2024)) for s, f in frames.items()}
    _, second = study.score(changed, 2024)
    assert np.array_equal(first[study.POINTS].coefficients, second[study.POINTS].coefficients)
    assert first[study.POINTS].constant == second[study.POINTS].constant
    _, third = study.score(changed | {2022: replace(frames[2022], y=frames[2022].y + 1)}, 2024)
    assert third[study.POINTS].constant > first[study.POINTS].constant
    with pytest.raises(ValueError, match="No earlier season"):
        study.score(frames, study.FIRST_FIT)


def test_a_planted_effect_is_found():
    rows, decision = result(world(0.6, 0.3))
    assert decision["go_on"] and decision["ci"][1] < 0 and all(v < 0 for v in decision["seasons"].values())
    primary = rows[0]
    assert (primary["variant"], primary["target"], primary["group"]) == (study.POINTS, study.TEAM, "all games")
    assert primary["model_mae"] - primary["reference_mae"] == pytest.approx(primary["difference"])


def test_a_zero_effect_is_not_found():
    _, decision = result(world())
    assert not decision["go_on"] and abs(decision["difference"]) < 0.01


def test_a_level_error_does_not_count_as_a_gain():
    rows, decision = result(world(level=3.0))
    assert rows[0]["b0_mae"] - rows[0]["reference_mae"] > 0.3
    assert not decision["go_on"] and abs(decision["difference"]) < 0.01


def test_the_error_of_a_game_is_the_mean_of_its_teams_or_that_of_the_total():
    residual = np.asarray([[3.0, -5.0]])
    assert study.game_errors(residual, 0.0, study.TEAM).tolist() == [4]
    assert study.game_errors(residual, 0.0, study.TOTAL).tolist() == [2]
    assert study.game_errors(residual, np.asarray([[1.0, 1.0]]), study.TEAM).tolist() == [4]


# --- The rule --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("upper, seasons, expected", [
    (-0.001, (-0.1, -0.1, 0.2), True), (0.0, (-0.1, -0.1, -0.1), False), (-0.001, (-0.1, 0.0, 0.2), False),
    (None, (-0.1, -0.1, -0.1), False),
])
def test_the_rule_at_its_limits(upper, seasons, expected):
    assert study.passes(upper, seasons) is expected


def test_the_decision_ignores_the_secondary_rows_and_the_holdout():
    rows, decision = result(world(0.6, 0.3))
    changed = [row if (row["variant"], row["target"], row["group"]) == (study.POINTS, study.TEAM, "all games")
               else row | {"difference": 9.0, "ci": [8.0, 10.0]} for row in rows]
    changed += [rows[0] | {"period": study.period_label(study.HOLDOUT), "difference": 9.0}]
    assert study.decide(changed) == decision


def test_three_better_seasons_are_not_enough_when_the_interval_reaches_zero():
    def primary(period: str, difference: float, ci: list[float]) -> dict:
        return {"period": period, "variant": study.POINTS, "target": study.TEAM, "group": "all games",
                "difference": difference, "ci": ci}

    seasons = [primary(study.period_label(s), -0.01, [-0.02, 0.0]) for s in study.DEVELOPMENT]
    assert not study.decide([primary("development pooled", -0.01, [-0.03, 0.01]), *seasons])["go_on"]
    assert study.decide([primary("development pooled", -0.01, [-0.03, -0.001]), *seasons])["go_on"]


# --- Detectable effect and stability ---------------------------------------------------------------------------


def test_the_fast_interval_equals_the_shared_one():
    dates = [START + timedelta(days=i // 5) for i in range(900)]
    delta = np.random.default_rng(1).normal(0, 1, 900)
    assert study.BlockMean(dates).interval(delta) == pytest.approx(
        paired_interval(dates, delta)["confidence_interval_95"], abs=1e-12)


def test_the_simulation_ignores_a_real_link_and_finds_a_large_planted_one():
    rows = study.detectable(world(3.0), effects=(0.0, 3.0), simulations=30)
    assert rows[0]["pass_rate"] <= 0.2 and rows[1]["pass_rate"] == 1
    assert study.smallest_detectable(rows) == 3.0 and study.smallest_detectable(rows[:1]) is None


def test_effects_are_points_per_standard_deviation():
    rows = [row for row in study.effect_rows(world(0.5, -0.3, noise=1.0)) if row["variant"] == study.POINTS]
    assert [row["points_per_sd"] for row in rows] == pytest.approx([1.0, -0.6], abs=0.06)
    assert rows[0]["points_per_sd_ci"][0] < rows[0]["points_per_sd"] < rows[0]["points_per_sd_ci"][1]


def test_stability_tells_a_team_property_from_noise():
    frames = world()
    chosen = [frames[s] for s in study.DEVELOPMENT]
    strength = {f"T{i}": i / 5 for i in range(30)}
    rng = np.random.default_rng(3)
    stable = study.halves(chosen, lambda f, g, s: np.asarray([strength[f.teams[g][s]] + rng.normal(0, 1), 1.0]))
    noise = study.halves(chosen, lambda f, g, s: np.asarray([rng.normal(0, 1), 1.0]))
    high, low = study.stability_row("stable", stable), study.stability_row("noise", noise)
    assert high["team_seasons"] == 90 and high["team_games"] == 7200
    assert high["correlation"] > 0.95 and high["ci_teams"][0] > 0.9
    assert abs(low["correlation"]) < 0.3


def test_a_season_shift_alone_gives_no_stability():
    frames = world()
    rng = np.random.default_rng(4)
    data = study.halves([frames[s] for s in study.DEVELOPMENT],
                        lambda f, g, s: np.asarray([10.0 * f.season + rng.normal(0, 1), 1.0]))
    assert abs(data.correlation(np.arange(len(data.dates)))) < 0.3


def test_games_are_numbered_in_date_order_and_can_be_left_out():
    frames = world(games=40)
    skipped = frames[2023].ids[0]
    data = study.halves([frames[2023]], lambda f, g, s: None if f.ids[g] == skipped else np.asarray([1.0, 1.0]))
    assert len(data.dates) == 78
    for unit in np.unique(data.unit):
        inside = data.unit == unit
        assert data.odd[inside].tolist() == [i % 2 for i in range(1, inside.sum() + 1)]
        days = [day for day, keep in zip(data.dates, inside, strict=True) if keep]
        assert days == sorted(days)


def test_stability_takes_the_own_and_the_opponents_residuals():
    frames = world(games=600)
    for season, frame in frames.items():
        strength = np.asarray([[int(team[1:]) for team in pair] for pair in frame.teams], dtype=float)
        # Every team scores by its number; what it concedes has no pattern of its own.
        frames[season] = replace(frame, y=frame.b0 + strength + np.random.default_rng(season).normal(0, 1, (600, 2)))
    boxes = [previous_season(), box(START)]
    indexes = {name: study.GapIndex(boxes, points) for name in study.VARIANTS}
    ids = {name: index.sums for name, index in indexes.items()}
    rng = np.random.default_rng(5)
    for sums in ids.values():
        for season in study.DEVELOPMENT:
            for game, pair in zip(frames[season].ids, frames[season].teams, strict=True):
                for team in pair:
                    sums[(game, team)] = rng.uniform(50, 100, 4)
    own, conceded = study.stability(frames, indexes)[2:]
    assert own["measure"].startswith("own") and conceded["measure"].startswith("opponents")
    # Home teams are T0 to T14 and away teams T15 to T29, so the average opponent differs only between the two halves.
    assert own["correlation"] > 0.99
    assert conceded["correlation"] < own["correlation"]
