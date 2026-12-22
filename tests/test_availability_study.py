"""Synthetic checks of the availability study: leakage, date order, information sets, trades, returns, fitting."""

import math
from dataclasses import replace
from datetime import date, timedelta

import numpy as np
import pytest

from nba_win_estimator.availability_study import (
    RIDGE_GAMES,
    VARIANTS,
    Frame,
    PlayerIndex,
    corrections,
    decide,
    fit_beta,
    game_score,
    reading,
    reason_group,
    team_features,
)
from nba_win_estimator.q1_data import PlayerLine, TeamPlayers

START = date(2022, 10, 20)
SEASON = 2023


def box(game: int, team: str, minutes: dict[str, float], season: int = SEASON, day: date | None = None) -> TeamPlayers:
    """A team box; players with 0 minutes are listed as did-not-play."""
    lines = []
    for position, (athlete, played) in enumerate(sorted(minutes.items())):
        lines.append(PlayerLine(athlete, athlete, played if played > 0 else None, position < 5,
                                10 if played > 0 else None))
    when = day or START + timedelta(days=2 * game)
    return TeamPlayers(f"g{game}", when, season, team, "home", tuple(lines))


def roster(prefix: str, extra: dict[str, float] | None = None) -> dict[str, float]:
    base = {f"{prefix}{i}": 36.0 - 3 * i for i in range(1, 9)}
    return base | (extra or {})


def scores_for(boxes) -> dict:
    return {(item.game_id, item.team_id, line.athlete_id): float(line.minutes) * (0.8 if line.athlete_id.endswith("1")
                                                                                 else 0.4)
            for item in boxes for line in item.lines if line.played}


def previous_season() -> list[TeamPlayers]:
    """A few games of the prior season so the league Game Score rate exists."""
    return [box(100 + i, "X", roster("x"), season=SEASON - 1, day=date(2022, 3, 1) + timedelta(days=i))
            for i in range(3)]


def index_of(boxes: list[TeamPlayers]) -> PlayerIndex:
    keyed = {(item.game_id, item.team_id): item for item in boxes}
    return PlayerIndex(keyed, scores_for(boxes))


def features(boxes, game: int, team: str = "X", participants=None):
    index = index_of(boxes)
    target = next(item for item in boxes if item.game_id == f"g{game}" and item.team_id == team)
    played = set(target.minutes()) if participants is None else participants
    return team_features(index, SEASON, target.game_date, team, played, {line.athlete_id for line in target.lines})


def test_target_game_statistics_never_change_features():
    boxes = previous_season() + [box(g, "X", roster("x")) for g in range(12)]
    base = features(boxes, 11)
    changed = boxes[:-1] + [box(11, "X", {athlete: 5.0 for athlete in roster("x")})]  # same players, other minutes
    assert features(changed, 11).values == base.values


def test_only_earlier_dates_enter():
    boxes = previous_season() + [box(g, "X", roster("x")) for g in range(12)]
    base = features(boxes, 8)
    later = boxes + [box(g, "X", roster("x", {"x9": 30.0})) for g in range(12, 20)]
    later += [box(8, "Y", roster("y"), day=boxes[-4].game_date)]  # another team on the target date
    assert features(later, 8).values == base.values


def test_day_before_ignores_target_participation_and_tipoff_uses_it():
    boxes = previous_season() + [box(g, "X", roster("x")) for g in range(12)]
    full = features(boxes, 11)
    without_star = features(boxes, 11, participants=set(roster("x")) - {"x1"})
    assert without_star.values["Day before"] == full.values["Day before"]
    assert without_star.values["Tipoff"] != full.values["Tipoff"]


def test_absence_and_return_have_opposite_signs():
    regular = [box(g, "X", roster("x")) for g in range(12)]
    absent = features(previous_season() + regular, 11, participants=set(roster("x")) - {"x1"})
    assert absent.values["Tipoff"][VARIANTS[0]] > 0
    assert absent.values["Tipoff"][VARIANTS[1]] > 0
    assert absent.values["Tipoff"][VARIANTS[2]] < 0
    star_out = [box(g, "X", roster("x") | {"x1": 0.0}) for g in range(5, 16)]
    back = previous_season() + regular[:5] + star_out + [box(16, "X", roster("x"))]
    returned = features(back, 16)
    assert returned.values["Tipoff"][VARIANTS[2]] > 0
    assert returned.values["Tipoff"][VARIANTS[1]] < 0
    assert returned.values["Day before"][VARIANTS[2]] == pytest.approx(0.0)


def test_core_return_after_ten_missed_games_is_flagged():
    games = [box(g, "X", roster("x")) for g in range(6)]
    games += [box(g, "X", roster("x") | {"x1": 0.0}) for g in range(6, 16)]
    games += [box(16, "X", roster("x"))]
    record = features(previous_season() + games, 16)
    assert record.returns == ["x1"]
    short = [box(g, "X", roster("x")) for g in range(6)] + [box(g, "X", roster("x") | {"x1": 0.0})
                                                           for g in range(6, 14)] + [box(14, "X", roster("x"))]
    assert features(previous_season() + short, 14).returns == []


def test_traded_player_moves_pool_at_his_first_game_for_the_new_team():
    x_games = [box(g, "X", roster("x", {"t1": 30.0})) for g in range(6)]
    y_games = [box(g, "Y", roster("y"), day=START + timedelta(days=2 * g + 1)) for g in range(6)]
    trade_day = START + timedelta(days=13)
    y_after = [box(6, "Y", roster("y", {"t1": 20.0}), day=trade_day),
               box(7, "Y", roster("y", {"t1": 22.0}), day=trade_day + timedelta(days=2))]
    x_after = [box(8, "X", roster("x"), day=trade_day + timedelta(days=3))]
    index = index_of(previous_season() + x_games + y_games + y_after + x_after)
    before_first_y_game = trade_day
    assert "t1" in index.pool("X", SEASON, before_first_y_game)
    assert "t1" not in index.pool("Y", SEASON, before_first_y_game)
    later = trade_day + timedelta(days=3)
    assert "t1" not in index.pool("X", SEASON, later)
    assert "t1" in index.pool("Y", SEASON, later)
    assert index.expected_minutes("t1", "Y", SEASON, later) == pytest.approx(21.0)


def test_first_game_of_season_has_zero_features():
    boxes = previous_season() + [box(0, "X", roster("x"))]
    record = features(boxes, 0)
    assert record.recent_games == 0
    assert all(value == 0.0 for values in record.values.values() for value in values.values())


def frame(season: int, x: np.ndarray, residual: np.ndarray) -> Frame:
    n = len(x)
    keys = {(info, variant, target): x for info in ("Tipoff", "Day before") for variant in VARIANTS
            for target in ("margin", "total")}
    return Frame(season, [f"{season}-{i}" for i in range(n)], [date(season - 1, 11, 1) + timedelta(days=i % 150)
                                                               for i in range(n)],
                 np.zeros(n), np.full(n, 220.0), residual, 220.0 + residual, keys,
                 {"Tipoff": np.zeros((n, 2)), "Day before": np.zeros((n, 2))})


def test_fit_uses_earlier_seasons_only():
    rng = np.random.default_rng(1)
    frames = {s: frame(s, rng.normal(size=300), rng.normal(size=300)) for s in range(2021, 2026)}
    _, betas = corrections(frames, list(frames), [2023])
    poisoned = dict(frames)
    for season in (2023, 2024, 2025):
        poisoned[season] = replace(frames[season], actual_margin=frames[season].actual_margin + 50 * frames[season].x[
            ("Tipoff", VARIANTS[0], "margin")])
    _, again = corrections(poisoned, list(poisoned), [2023])
    assert [row["beta"] for row in betas] == [row["beta"] for row in again]
    assert betas[0]["fit_seasons"] == [2021, 2022]


def test_ridge_beta_and_rule():
    x = np.asarray([1.0, -1.0, 2.0, -2.0])
    residual = 3 * x
    squares = float(x @ x)
    assert fit_beta(x, residual) == pytest.approx(3 * squares / (squares + RIDGE_GAMES * squares / 4))
    assert fit_beta(np.zeros(3), np.ones(3)) == 0.0
    rows = [{"variant": "a", "difference": -0.06, "p_holm": 0.01}, {"variant": "b", "difference": -0.04, "p_holm": 0.001},
            {"variant": "c", "difference": -0.2, "p_holm": 0.2}]
    assert decide(rows)["passing"] == ["a"]
    assert reading(False, False).startswith("Tipoff fails")
    assert reading(True, False).startswith("Tipoff passes")
    assert reading(True, True).startswith("Day before passes")
    assert reading(False, True).startswith("suspicious")


def test_game_score_and_reason_groups():
    stats = dict.fromkeys(("points", "field_goals_made", "field_goals_attempted", "free_throws_made",
                           "free_throws_attempted", "offensive_rebounds", "defensive_rebounds", "assists", "steals",
                           "blocks", "turnovers", "fouls"), 0)
    assert game_score(stats | {"points": 10, "field_goals_made": 4, "field_goals_attempted": 8}) == pytest.approx(
        10 + 1.6 - 5.6)
    assert math.isnan(game_score(stats | {"assists": None}))
    assert reason_group("COACH'S DECISION") == "coach's decision"
    assert reason_group("LEFT ANKLE SPRAIN") == "injury or illness"
    assert reason_group("SUSPENDED BY LEAGUE") == "suspension"
    assert reason_group(None) == "missing"


def test_truncated_index_and_stripped_target_give_the_same_features():
    """Only earlier boxes and target participation matter, also with a prior-season core fill."""
    prior = [box(200 + i, "X", roster("x", {"p9": 33.0}), season=SEASON - 1, day=date(2022, 3, 1) + timedelta(days=i))
             for i in range(12)]
    current = [box(g, "X", roster("x") | {"x2": 0.0}) for g in range(3)]
    target = box(3, "X", roster("x") | {"x3": 0.0, "dnp1": 0.0})
    later = [box(g, "X", roster("x", {"x9": 40.0})) for g in range(4, 9)]
    full = index_of(prior + current + [target] + later)
    stripped_target = TeamPlayers(target.game_id, target.game_date, target.season_end_year, target.team_id, "home",
                                  tuple(PlayerLine(line.athlete_id, line.athlete_id, 1.0, False, 0)
                                        for line in target.lines if line.played))
    truncated = index_of(prior + current + [stripped_target])
    played = set(target.minutes())
    first = team_features(full, SEASON, target.game_date, "X", played, {line.athlete_id for line in target.lines})
    second = team_features(truncated, SEASON, target.game_date, "X", set(stripped_target.minutes()),
                           set(stripped_target.minutes()))
    assert full.core_index.core("X", SEASON, target.game_date).source == "mixed_prior"
    assert first.values == second.values
    assert first.missing_core == second.missing_core
