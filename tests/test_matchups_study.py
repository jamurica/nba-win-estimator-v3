"""Synthetic checks of the matchups study: leakage, dates, trades, positions, ranges, chances, the rules and the guard."""

import json
from dataclasses import replace
from datetime import date, timedelta

import numpy as np
import pytest
from test_player_props import (
    MINUTES,
    POSITION,
    TEAMS,
    league,
    player,
    rows_of,
    same,
    team_box,
)

from nba_win_estimator import matchups_data as data
from nba_win_estimator import matchups_models as models
from nba_win_estimator import matchups_study as study
from nba_win_estimator.player_props_data import Match, TeamBox, build_rows

SETTINGS = {"minutes": {"half_life": 2, "kappa": 0}, "targets": {
    slot: {"half_life": 4, "kappa": 3, "rate_half_life": 10, "matchup_games": 10,
           "boosting": {"Known absences": {"leaves": 4, "iterations": 5}}} for slot in data.SLOT.values()}}


def built(matches):
    rows, _ = data.build(matches)
    return rows


@pytest.fixture(scope="module")
def plain():
    """The usual fictional league and its rows, built once."""
    matches = league()
    return matches, built(matches)


def unlabelled(box: TeamBox, athlete: str) -> TeamBox:
    players = tuple(data.BoxPlayer(p.athlete, p.position, p.minutes, p.starter, p.stats, p.possessions, p.athlete != athlete)
                    for p in box.players)
    return TeamBox(box.team, players, box.available)


# --- Rows, leakage and dates -----------------------------------------------------------------------------------


def test_every_input_of_stage_8b_is_unchanged(plain):
    matches, new = plain
    old = build_rows(matches, coach_is_absence=False)
    assert all(np.array_equal(old[key], new[key]) for key in old)


def test_the_target_game_never_changes_an_input(plain):
    matches, rows = plain
    base = rows_of(rows, matches[-1].game_id)
    changed = {t: replace(b, players=tuple(replace(p, minutes=40 - p.minutes / 2, stats=(50.0, 20.0, 20.0, 9.0, 9.0),
                                                   starter=not p.starter) for p in b.players))
               for t, b in matches[-1].boxes.items()}
    other = rows_of(built([*matches[:-1], replace(matches[-1], boxes=changed)]), matches[-1].game_id)
    assert len(base["day"]) and same(base, other) and not np.array_equal(base["y"], other["y"])


def test_games_of_one_date_do_not_see_each_other(plain):
    matches, rows = plain
    target, rng = matches[-1], np.random.default_rng(3)
    base = rows_of(rows, target.game_id)
    altered = [replace(m, boxes={t: team_box(t, rng) for t in m.boxes})
               if m.day == target.day and m.game_id != target.game_id else m for m in matches]
    assert same(base, rows_of(built(altered), target.game_id), skip=())
    later = [m for m in matches if m.day <= matches[-5].day]
    assert same(rows_of(rows, later[-1].game_id), rows_of(built(later), later[-1].game_id), skip=())


def test_what_was_expected_uses_the_rates_before_that_game():
    """The allowed production of a defence rises with a monster game, what was expected of the players does not."""
    matches = league(range(2019, 2021), absence=0.0)
    season = [m for m in matches if m.season == 2020]
    first, second = season[0], next(m for m in season[2:] if season[0].home in (m.home, m.away))
    team = first.home
    monster = replace(first.boxes[team], players=tuple(replace(p, stats=(60.0, 1.0, 1.0, 0.0, 0.0))
                                                       for p in first.boxes[team].players))

    def defence(items):
        _, state = data.build(items)
        return state.defence(first.away)

    upto = [m for m in matches if m.day <= first.day]
    plain = defence(upto)
    changed = defence([replace(m, boxes=m.boxes | {team: monster}) if m is first else m for m in upto])
    assert np.array_equal(plain.expected, changed.expected) and changed.actual[0] > plain.actual[0]
    assert second.day > first.day


def test_a_new_season_starts_without_a_defence(plain):
    matches, rows = plain
    opening = rows["day"] == min(m.day for m in matches if m.season == 2021).toordinal()
    assert opening.any() and (rows["defence_games"][opening] == 0).all()
    assert np.allclose(models.position_factor(rows, SETTINGS, "PTS", 500, 2000)[opening], 1.0)
    assert (models.raw_table(rows, "PTS")[opening] == 1).all()


def test_a_traded_player_keeps_his_rate_and_counts_for_the_new_opponents():
    matches = league(range(2019, 2021), absence=0.0)
    star, new_team = "AAA0", "BBB"
    turn = len(matches) - 8
    moved = []
    for i, match in enumerate(matches):
        boxes = dict(match.boxes)
        if i >= turn:
            if "AAA" in boxes:
                boxes["AAA"] = replace(boxes["AAA"], players=tuple(p for p in boxes["AAA"].players if p.athlete != star))
            if new_team in boxes:
                boxes[new_team] = replace(boxes[new_team], players=(*boxes[new_team].players,
                                                                    player(star, 0, np.random.default_rng(i))))
        moved.append(replace(match, boxes=boxes))
    rows = built(moved)
    his = (rows["athlete"] == star) & (rows["season"] == 2020)
    games = {m.game_id: m for m in moved}
    assert set(rows["team"][his]) == {"AAA", new_team}
    for team, game_id, count in zip(rows["team"][his], rows["game_id"][his], rows["defence_games"][his], strict=True):
        opponent = next(t for t in (games[game_id].home, games[game_id].away) if t != team)
        earlier = sum(opponent in (m.home, m.away) for m in moved
                      if m.season == 2020 and m.day < games[game_id].day)
        assert count == earlier  # The defence is that of tonight's opponent, whatever team he plays for.


def test_a_player_without_a_position_gets_the_overall_factor():
    matches = league()
    star, team = f"{matches[-1].home}0", matches[-1].home
    items = [replace(m, boxes={t: unlabelled(b, star) if t == team else b for t, b in m.boxes.items()}) for m in matches]
    rows = rows_of(built(items), matches[-1].game_id)
    his = rows["athlete"] == star
    assert his.any() and (rows["labelled"][his] == 0).all() and (rows["labelled"][~his] == 1).all()
    position = models.position_factor(rows, SETTINGS, "PTS", 500, 2000)
    overall = models.overall_adjusted(rows, SETTINGS, "PTS", 500)
    assert np.allclose(position[his], overall[his]) and not np.allclose(position[~his], overall[~his])
    # He still counts toward what the opponent allowed overall.
    _, state = data.build(items)
    faced = state.defence(next(t for t in TEAMS if t != team))
    assert faced.actual[0] > faced.actual_by[:, 0].sum()


def test_an_opponent_without_games_changes_nothing():
    state = data.MatchupState(100.0)
    state.open_season(2020)
    found = data.defence_inputs(state, "AAA", 1)
    assert found["defence_games"] == 0 and not found["position_actual"].any() and not found["raw_league"].any()


# --- The factors -----------------------------------------------------------------------------------------------


def weak_against_centres(boost: float = 1.6, seed: int = 4) -> list[Match]:
    """Team CCC lets centres score more than they do elsewhere."""
    rng, matches = np.random.default_rng(seed), []
    for match in league(range(2019, 2022), rounds=40, seed=seed):
        boxes = {}
        for team, box in match.boxes.items():
            opponent = match.away if team == match.home else match.home
            players = [replace(p, stats=(float(rng.poisson(p.stats[0] * boost)), *p.stats[1:]))
                       if opponent == "CCC" and p.position == "C" else p for p in box.players]
            boxes[team] = replace(box, players=tuple(players))
        matches.append(replace(match, boxes=boxes))
    return matches


def test_a_planted_weakness_against_one_position_is_found():
    matches = weak_against_centres()
    rows, games = built(matches), {m.game_id: m for m in matches}
    opponent = np.asarray([games[g].away if t == games[g].home else games[g].home
                           for g, t in zip(rows["game_id"], rows["team"], strict=True)])
    late = (rows["season"] == 2021) & (rows["defence_games"] >= 25)
    factor = models.position_factor(rows, SETTINGS, "PTS", 100, 100)
    centre = rows["position"] == 2
    against = factor[late & centre & (opponent == "CCC")].mean()
    assert against > 1.15
    assert against > factor[late & ~centre & (opponent == "CCC")].mean() + 0.1
    assert against > factor[late & centre & (opponent != "CCC")].mean() + 0.1
    # A strong prior pulls the position back to the overall factor, and that one to 1.
    overall = models.overall_adjusted(rows, SETTINGS, "PTS", 100)
    assert np.allclose(models.position_factor(rows, SETTINGS, "PTS", 100, 1e12), overall)
    assert np.allclose(models.overall_adjusted(rows, SETTINGS, "PTS", 1e12), 1.0)


def test_weak_opponents_do_not_make_a_good_defence():
    """A defence that met only low scorers looks good in the raw table and average after the adjustment."""
    rng = np.random.default_rng(6)
    matches = []
    for match in league(range(2019, 2022), rounds=60, seed=6):
        boxes = {t: replace(b, players=tuple(replace(p, stats=(float(rng.poisson(0.2 * p.minutes)), *p.stats[1:]))
                                             for p in b.players)) if t == "AAA" else b for t, b in match.boxes.items()}
        if match.season == 2021 and "AAA" not in boxes:
            continue  # In the last season everybody meets only AAA.
        matches.append(replace(match, boxes=boxes))
    rows = built(matches)
    own = (rows["season"] == 2021) & (rows["defence_games"] >= 15) & (rows["team"] == "AAA")
    raw = models.raw_table(rows, "PTS")[own].mean()
    adjusted = models.position_factor(rows, SETTINGS, "PTS", 100, 100)[own].mean()
    assert raw < 0.9 and abs(adjusted - 1) < 0.07


def test_the_displayed_change_is_against_a_normal_game_of_the_own_team():
    rows = {"league_pace": np.array([100.0]), "own_pace_sum": np.array([1040.0]), "own_pace_games": np.array([10]),
            "other_pace_sum": np.array([980.0]), "other_pace_games": np.array([10])}
    own, other = (1040 + 1000) / 20 / 100, (980 + 1000) / 20 / 100
    change = models.displayed_change(rows, SETTINGS, "PTS", np.array([1.05]))
    assert change[0] == pytest.approx((own + other - 1) / own * 1.05 - 1)


# --- Ranges and chances ----------------------------------------------------------------------------------------


def test_the_range_is_the_whole_number_range_closest_to_80_percent():
    pmf = np.array([[0.05, 0.10, 0.20, 0.30, 0.20, 0.10, 0.05]])
    low, high, p = models.displayed_range(np.cumsum(pmf, axis=1))
    assert (low[0], high[0]) == (1, 4) and p[0] == pytest.approx(0.80)  # [2, 5] ties: the lower start wins.
    pmf = np.array([[0.02, 0.09, 0.22, 0.34, 0.22, 0.09, 0.02]])
    low, high, p = models.displayed_range(np.cumsum(pmf, axis=1))
    assert (low[0], high[0]) == (2, 4) and p[0] == pytest.approx(0.78)
    low, high, p = models.displayed_range(np.array([[0.97, 1.0]]))
    assert (low[0], high[0]) == (0, 0) and p[0] == pytest.approx(0.97)


def test_a_calibrated_forecast_holds_about_80_percent():
    rng = np.random.default_rng(1)
    mean = rng.uniform(6, 30, 6000)
    size = mean ** 2 / (0.5 * mean ** 1.4)
    y = rng.negative_binomial(size, size / (size + mean))
    low, high, p = models.ranges_of(mean, 0.5, 1.4, "PTS")
    held = np.mean((y >= low) & (y <= high))
    assert held == pytest.approx(p.mean(), abs=0.015) and p.mean() == pytest.approx(0.80, abs=0.01)


def test_the_chance_of_a_blowout_rounds_margins_and_counts_both_sides():
    residuals = np.array([-20.0, -9.6, 0.0, 9.4, 9.6])
    # Forecast 5: simulated margins -15, -4.6, 5, 14.4 and 14.6; two of them round to 15 or more.
    assert models.blowout_chance([5.0], residuals, 15)[0] == pytest.approx(2.5 / 6)
    assert models.blowout_chance([5.0], residuals, 20)[0] == pytest.approx(0.5 / 6)
    assert models.blowout_chance([5.0], residuals, 15)[0] == models.blowout_chance([-5.0], -residuals, 15)[0]


def test_the_four_cases_and_the_difference():
    columns = {"spread": np.array([13.0, -13.0, 12.5, 4.0, -2.0]), "ours": np.array([12.5, -6.0, 3.0, 14.0, 3.0])}
    assert study.case_of(columns).tolist() == ["both", "only the bookmaker", "only the bookmaker", "only our model",
                                               "neither"]
    assert study.difference(columns).tolist() == [0.5, 7.0, 9.5, -10.0, 5.0]


# --- The rules -------------------------------------------------------------------------------------------------


def rule_rows(**overrides) -> list[dict]:
    rows = []
    for target in study.TARGETS:
        for own, base in study.COMPARISONS:
            row = {"target": target, "forecast": own, "against": base, "ci": [-0.004, -0.001], "p": 0.001,
                   "difference": -0.002}
            rows.append(row | overrides.get(target, {}).get(base if own == study.POSITION else "", {}))
    return rows


def test_the_position_rule_needs_both_comparisons_and_holm():
    decision = study.position_rule(rule_rows())
    assert all(row["accepted"] for row in decision.values())
    one = study.position_rule(rule_rows(PTS={study.ADJUSTED: {"ci": [-0.004, 0.0], "p": 0.05}}))
    assert not one["PTS"]["accepted"] and one["REB"]["accepted"]
    weak = {study.V1: {"p": 0.02, "ci": [-0.003, -0.0001]}}
    three = study.position_rule(rule_rows(PTS=weak, REB=weak, AST=weak))
    assert not any(three[t]["accepted"] for t in study.PRIMARY)  # 0.02 times 3 is above 0.05.
    assert three["3PM"]["accepted"]  # Secondary statistics stand on their own.


def test_2025_26_can_only_take_the_factor_away():
    rows = rule_rows()
    assert study.not_against(rows, "PTS")
    rows[1]["difference"] = 0.0001
    assert not study.not_against(rows, "PTS") and study.not_against(rows, "REB")


def test_a_simpler_model_within_the_limit_wins():
    base = {t: 1.0 for t in study.TARGETS}
    crps = {"V1p": base, "V3": {t: 0.9801 for t in base}, "V3p": {t: 0.98 for t in base}}
    assert study.choose_model(crps)["chosen"] == "V3" and study.choose_model(crps)["best"] == "V3p"
    assert study.choose_model(crps | {"V3": base | {"PTS": 0.99}})["chosen"] == "V3p"
    assert study.choose_model({m: base for m in study.MODELS})["chosen"] == "V1p"


def test_the_rule_of_the_chances():
    good = [{"limit": n, "ci": [-0.02, -0.01], "gap": 0.02, "difference": -0.01} for n in study.LIMITS]
    assert study.chance_rule(good) == {15: True, 20: True}
    assert study.chance_rule([good[0] | {"gap": 0.021}, good[1]]) == {15: False, 20: True}
    assert study.chance_rule(good, [good[0] | {"gap": -0.05}, good[1]]) == {15: False, 20: True}


def test_the_poisson_fit_finds_a_planted_effect():
    rng = np.random.default_rng(8)
    x, mean = rng.normal(0, 1, (20000, 2)), rng.uniform(5, 25, 20000)
    found = study.fit_poisson(rng.poisson(mean * np.exp(x @ [0.05, -0.02])).astype(float), mean, x)
    assert found == pytest.approx([0.05, -0.02], abs=0.006)


def test_a_correction_is_fitted_on_earlier_seasons_only():
    matches = league(range(2019, 2024), rounds=16)
    rows = built(matches)
    margins = np.random.default_rng(1).normal(0, 8, len(rows["day"]))
    columns = {"ours": margins, "spread": margins + 1, "final": margins}
    mean = np.maximum(rows["season_stats"][:, 0], 1.0)
    shapes = {2023: (0.5, 1.3)}
    job = study.correction_job(rows, "PTS", columns, mean, shapes, (2023,))
    altered = {**rows, "y": np.where((rows["season"] == 2023)[:, None], rows["y"] + 5, rows["y"])}
    again = study.correction_job(altered, "PTS", columns, mean, shapes, (2023,))
    assert job["coefficients"] == again["coefficients"]
    assert np.isfinite(job["B1"][rows["season"] == 2023]).any() and np.isnan(job["B1"][rows["season"] < 2023]).all()


def test_block_slope_finds_the_slope_and_its_interval():
    rng = np.random.default_rng(3)
    days, x = np.repeat(np.arange(280), 20), rng.normal(0, 1, 5600)
    y = 2 + 0.8 * x + rng.normal(0, 0.5, 5600)
    found = study.block_slope(days, x, y)
    assert [found["slope"], found["intercept"]] == pytest.approx(np.polyfit(x, y, 1).tolist())
    assert found["ci"][0] < 0.8 < found["ci"][1]
    assert study.block_slope(days[:100], x[:100], x[:100])["ci"] is None


def test_the_boosting_of_a_season_uses_earlier_seasons_only():
    matches = league(range(2019, 2023), rounds=30)
    rows = built(matches)
    first = study.boosting_job(rows, "PTS", SETTINGS, (2021, 2022), None)
    altered = {**rows, "y": np.where((rows["season"] == 2022)[:, None], rows["y"] * 3, rows["y"])}
    second = study.boosting_job(altered, "PTS", SETTINGS, (2021, 2022), None)
    assert all(np.array_equal(first[k], second[k], equal_nan=True) for k in first)
    assert np.isnan(first["known"][rows["season"] == 2020]).all()


def test_the_lineups_differ_only_in_the_absence_inputs():
    matches = league(absence=0.0)
    last = matches[-1]
    star = f"{last.home}0"
    without = replace(last.boxes[last.home],
                      players=tuple(p for p in last.boxes[last.home].players if p.athlete != star))
    rows = rows_of(built([*matches[:-1], replace(last, boxes=last.boxes | {last.home: without})]), last.game_id)
    mine = rows["team"] == last.home
    assert (rows["known_count"][mine] == 1).all() and (rows["recent_count"][mine] == 0).all()
    usual, recent = data.without_absences(rows), data.under_lineup(rows, "recent")
    assert not usual["known_delta"].any() and np.array_equal(recent["known_delta"], rows["recent_delta"])
    assert np.array_equal(usual["last_minutes"], rows["last_minutes"])


# --- The guard of the holdout ----------------------------------------------------------------------------------


def test_the_holdout_refuses_another_code_and_a_second_time(tmp_path, monkeypatch):
    freeze = tmp_path / "freeze.json"
    freeze.write_text(json.dumps({"code_sha256": "other"}), encoding="utf-8")
    with pytest.raises(ValueError, match="differs from the frozen"):
        study.holdout(tmp_path, tmp_path, tmp_path / "cache", freeze, tmp_path / "out")
    freeze.write_text(json.dumps({"code_sha256": study.code_hash()}), encoding="utf-8")
    (tmp_path / study.MARKER).write_text(json.dumps({"status": "completed"}), encoding="utf-8")
    with pytest.raises(ValueError, match="already been scored"):
        study.holdout(tmp_path, tmp_path, tmp_path / "cache", freeze, tmp_path / "out")


def test_outputs_stay_outside_the_data(tmp_path):
    arguments = ["develop"]
    for name in ("--data-dir", "--props-freeze", "--props-a2", "--margins", "--cache"):
        arguments += [name, str(tmp_path)]
    with pytest.raises(ValueError, match="outside the data"):
        study.main([*arguments, "--output", str(tmp_path / "out")])


def test_the_fictional_league_has_the_shape_the_tests_rely_on():
    assert len(POSITION) == len(MINUTES) and set(POSITION) == {"G", "F", "C"}
    assert league()[0].day == date(2018, 10, 25) and league()[2].day - league()[0].day == timedelta(days=2)
