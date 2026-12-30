"""Stage 22: synthetic leagues only."""

import json
from dataclasses import replace
from datetime import date, timedelta

import numpy as np
import pytest

from nba_win_estimator import player_value_data as d
from nba_win_estimator import player_value_models as m
from nba_win_estimator import player_value_study as s
from nba_win_estimator.player_props_data import Match, PlayerGame, TeamBox

TEAMS = ("AAA", "BBB", "CCC", "DDD", "EEE", "FFF")
STAR = "AAA0"
ROUNDS = [((0, 1), (2, 3), (4, 5)), ((2, 0), (4, 1), (5, 3)), ((0, 3), (1, 5), (2, 4)), ((4, 0), (3, 1), (5, 2)),
          ((0, 5), (1, 2), (3, 4))]


def league(seasons=(2019, 2020), rounds=60, star=12.0, sits=lambda i: i % 3 == 0, seed=1, change=None):
    """Six teams of ten. Every margin is the sum of the players' true values times minutes; the star sits by rule."""
    rng = np.random.default_rng(seed)
    truth = {f"{t}{i}": float(rng.normal(0, 2)) for t in TEAMS for i in range(10)}
    truth[STAR] = star
    matches, scores, extra = [], {}, {}
    for season in seasons:
        for i in range(rounds):
            day = date(season - 1, 11, 1) + timedelta(days=2 * i)
            for h, a in ROUNDS[i % 5]:
                home, away = TEAMS[h], TEAMS[a]
                boxes, level = {}, 0.0
                for team, sign in ((home, 1), (away, -1)):
                    names = [f"{team}{j}" for j in range(10 if i % 6 == 1 else 9)]  # The tenth man plays little.
                    if team == "AAA" and sits(i):
                        names.remove(STAR)
                    minutes = np.clip(rng.normal([34, 32, 30, 28, 26, 22, 20, 18, 16, 14][-len(names):], 3), 4, 44)
                    minutes *= 240 / minutes.sum()
                    level += sign * sum(truth[n] * x / 48 for n, x in zip(names, minutes, strict=True))
                    boxes[team] = names, minutes
                margin = int(round(level + 2 + rng.normal(0, 4))) or 1
                game = f"{season}-{i:03d}-{home}"
                match, more = make(game, day, season, home, away, boxes, rng, truth)
                if change:
                    match, margin, more = change(match, margin, more)
                matches.append(match)
                scores[game] = 100 + max(margin, 0), 100 + max(-margin, 0), False
                extra |= more
    return d.assemble(matches, scores, extra), truth


def make(game, day, season, home, away, boxes, rng, truth):
    teams, more = {}, {}
    for team, (names, minutes) in boxes.items():
        players = []
        for name, played in zip(names, minutes, strict=True):
            good = 1 + truth[name] / 30
            rates = np.round(rng.poisson(np.array([.5 * good, .4, .15, .1, .03, .12, .1, .03, .02, .05, .08]) * played), 0)
            players.append(PlayerGame(name, "GFC"[int(name[3]) % 3], float(played), True,
                                      (float(rates[0]), 0.0, 0.0, 0.0, 0.0), played * 100 / 240))
            more[(game, team, name)] = rates.tolist(), float(rates[0])
        teams[team] = TeamBox(team, tuple(players))
    return Match(game, day, season, home, away, True, teams), more


@pytest.fixture(scope="module")
def world():
    data, truth = league()
    walked = d.walk(data)
    return data, walked, m.games_of(walked), truth


def values_of(data, walked, games):
    return s.all_values(data, walked, games, m.BoxSettings(240, 500, 0.1), m.PlusMinusSettings(365, 25))


def test_a_planted_star_is_recovered(world):
    data, walked, games, truth = world
    values = values_of(data, walked, games)
    star, last = data.athletes.index(STAR), len(data.dates) - 1
    plus = values.matrix[s.PLUS][last]
    assert np.argmax(plus) == star
    average = np.mean(list(truth.values()))
    assert plus[star] == pytest.approx(truth[STAR] - average, abs=3.5)
    # Without him the strength falls, and the fall is about his value times his minutes.
    rows = [t for t in walked.team_games.values() if t.team == "AAA" and t.fixture.season == 2020 and t.fixture.number > 90]
    lost = [s.losses(t, values.matrix[s.PLUS], 1.0, walked.pace[t.fixture.number])[0][
        [int(t.pool[q]) for q in t.eight].index(star)] for t in rows if star in t.pool[t.eight]]
    assert 4 < np.mean(lost) < 11
    own, _ = s.own_forecasts(np.diff(-games.strength(np.nan_to_num(values.matrix[s.PLUS]), 0))[:, 0], games.margin,
                             np.where(games.number > 90, 2021, 2020), [2021])
    late = games.number > 90
    assert np.corrcoef(own[late], games.margin[late])[0, 1] > 0.6


def test_later_and_same_date_games_change_nothing(world):
    data, walked, games, _ = world
    cut = data.dates[80]

    def other(match, margin, more):
        if match.day < cut:
            return match, margin, more
        # From the date on: other margins, minutes and statistics, the same names.
        teams = {t: TeamBox(t, tuple(replace(p, minutes=48 - p.minutes, stats=(9.0,) * 5, possessions=3.0)
                                     for p in b.players)) for t, b in match.boxes.items()}
        return replace(match, boxes=teams), -3 * margin, {k: ([5.0] * 11, 7.0) for k in more}

    changed, _ = league(change=other)
    again = d.walk(changed)
    fewer = m.games_of(again)
    first, second = values_of(data, walked, games), values_of(changed, again, fewer)
    for name in (s.REFERENCE, s.PLUS):
        np.testing.assert_allclose(first.matrix[name][60:81], second.matrix[name][60:81], atol=1e-9)
    # The box weights of 2019-20 come from 2018-19 alone, so they agree too.
    np.testing.assert_allclose(first.box.weights[2020], second.box.weights[2020])
    np.testing.assert_allclose(first.matrix[s.BOX][60:81], second.matrix[s.BOX][60:81], atol=1e-5)
    for key, item in walked.team_games.items():
        if item.fixture.day <= cut:
            twin = again.team_games[key]
            np.testing.assert_array_equal(item.plays, twin.plays)
            np.testing.assert_allclose(item.minutes, twin.minutes)
            np.testing.assert_allclose(item.delta, twin.delta)
            assert item.eight == twin.eight and item.alternative == twin.alternative
            assert all(np.array_equal(a.minutes, b.minutes) for a, b in zip(item.recent, twin.recent, strict=True))


def test_the_plus_minus_value_is_a_weighted_ridge_toward_the_box_value(world):
    from sklearn.linear_model import Ridge

    data, *_ = world
    prior = np.random.default_rng(0).normal(0, 1, (len(data.dates), len(data.athletes)))
    found = m.plus_minus_values(data, prior, [m.PlusMinusSettings(100, 30)])[0]
    for number in (1, 45, 110):
        past = [f for f in data.fixtures if f.number < number]
        x = np.zeros((len(past), len(data.athletes)))
        for row, f in enumerate(past):
            x[row, f.boxes[f.home].players] = f.boxes[f.home].minutes / 48
            x[row, f.boxes[f.away].players] = -f.boxes[f.away].minutes / 48
        y = np.array([100 * f.margin / f.possessions for f in past])
        weight = np.array([2 ** (-(data.dates[number] - f.day).days / 100) for f in past])
        model = Ridge(alpha=30, solver="cholesky").fit(x, y - x @ prior[number], sample_weight=weight)
        np.testing.assert_allclose(found[number], prior[number] + model.coef_, atol=1e-5)


def test_few_minutes_pull_toward_the_replacement_player():
    replacement, good = np.full(11, 2.0), np.full(11, 10.0)
    little = m.shrunk_rates(good * 0.5, np.array(50.0), replacement, 1000)
    much = m.shrunk_rates(good * 50, np.array(5000.0), replacement, 1000)
    assert np.all(little < 3) and np.all(much > 8)
    data, _ = league(seasons=(2019,))
    low = {i for i in range(len(data.athletes))} - {
        i for i in range(len(data.athletes)) if sum(b.minutes[b.players == i].sum() for f in data.fixtures
                                                    for b in f.boxes.values()) >= 500}
    assert low and m.replacement_rates(data)[2020].shape == (11,)


# --- Who plays -------------------------------------------------------------------------------------------------


def small(lineups, season=2020, available=None, seasons=None):
    """One pair of teams; ``lineups`` lists who plays for AAA in each game (None: no valid box)."""
    rng, matches, scores, extra = np.random.default_rng(0), [], {}, {}
    truth = defaultdict_zero()
    for i, names in enumerate(lineups):
        day, year = date(2018, 11, 1) + timedelta(days=i), (seasons or {}).get(i, 2019)
        boxes = {"BBB": ([f"BBB{j}" for j in range(8)], np.full(8, 30.0))}
        if names is not None:
            boxes["AAA"] = (list(names), np.linspace(40, 20, len(names)) * 240 / np.linspace(40, 20, len(names)).sum())
        match, more = make(f"g{i:02d}", day, year, "AAA", "BBB", boxes, rng, truth)
        if available and i in available:
            match.boxes["AAA"] = replace(match.boxes["AAA"], available=frozenset(available[i]))
        matches.append(match)
        scores[f"g{i:02d}"] = 101, 100, False
        extra |= more
    return d.assemble(matches, scores, extra)


def defaultdict_zero():
    from collections import defaultdict

    return defaultdict(float)


NINE = [f"AAA{j}" for j in range(9)]


def names_playing(data, item, row):
    return {data.athletes[p] for p in item.pool[item.plays[row]]}


def test_the_three_sets_and_an_available_player_without_minutes():
    ten = [*NINE, "AAA9"]
    data = small([ten] * 6 + [[n for n in ten if n not in ("AAA0", "AAA9")], [n for n in ten if n not in ("AAA1", "AAA2")]],
                 available={7: {"AAA2"}})
    item = d.walk(data).team_games[("g07", 0)]
    listed = {data.athletes[p] for p in item.pool[item.eight]}
    assert {"AAA0", "AAA1", "AAA2"} <= listed and "AAA9" not in listed
    typed, tipoff, before = (names_playing(data, item, k) for k in range(3))
    # AAA1 is Out; AAA2 is listed with a coach's decision; AAA9 did not play the last game, so nobody expects him.
    assert "AAA1" not in typed and {"AAA0", "AAA2"} <= typed and "AAA9" not in typed
    assert tipoff == set(ten) - {"AAA1", "AAA2"}
    assert before == set(ten) - {"AAA0", "AAA9"}
    assert item.missing(item.core, True) == 1 and item.missing(item.core, False) == 2
    for row in range(3):
        assert item.lineups[row].sum() == pytest.approx(5)


def test_a_traded_player_changes_the_pool_with_his_first_game():
    data = small([NINE] * 6 + [NINE[1:]] * 3)
    moved = data.matches[7].boxes["BBB"]
    players = (replace(moved.players[0], athlete="AAA0"), *moved.players[1:])
    data.matches[7].boxes["BBB"] = TeamBox("BBB", players)
    items = d.walk(data).team_games
    star = data.athletes.index("AAA0")
    assert star in items[("g07", 0)].pool and star not in items[("g07", 1)].pool
    assert star not in items[("g08", 0)].pool and star in items[("g08", 1)].pool


def test_a_return_after_a_long_absence():
    data = small([NINE] * 5 + [NINE[1:]] * 12 + [NINE] * 3)
    items = d.walk(data).team_games
    star = data.athletes.index("AAA0")
    back = items[("g17", 0)]
    assert star not in back.pool[back.eight]
    assert "AAA0" not in names_playing(data, back, 0) and "AAA0" in names_playing(data, back, 1)
    # From his second game on he counts for everybody, and the strength is above that of the last ten games.
    second = items[("g18", 0)]
    assert "AAA0" in names_playing(data, second, 0)
    values = np.zeros((len(data.dates), len(data.athletes)))
    values[:, star] = 10
    games = m.games_of(d.walk(data))
    at = games.ids.index
    assert games.change(values, 0)[at("g18"), 0] > 0 and games.change(values, 1)[at("g17"), 0] > 0
    assert games.change(values, 0)[at("g17"), 0] == 0  # Nobody knew, and he is in none of the last ten games.
    assert games.change(values, 0)[at("g05"), 0] < 0  # The first game without him.


def test_a_missing_box_leaves_the_game_out_and_the_others_in():
    data = small([NINE] * 4 + [None] + [NINE] * 3)
    walked = d.walk(data)
    games = m.games_of(walked)
    assert "g04" not in games.ids and "g05" in games.ids
    assert len(walked.team_games[("g05", 0)].recent) == 4
    equations = m.NormalEquations(len(data.athletes))
    equations.add(data.fixtures[4])
    assert not equations.a.any()


def test_the_minutes_of_an_absent_player_go_to_the_others(world):
    data, walked, *_ = world
    gamma = np.array([0.03, 0.03, -0.02])
    for item in list(walked.team_games.values())[100:140]:
        lineups = d.redistribute(item, gamma)
        assert np.allclose(lineups.sum(axis=1), 5)
        gone = item.eight[0]
        assert lineups[d.FULL + 1, gone] == 0
        others = [p for p in item.eight if p != gone]
        assert (lineups[d.FULL + 1, others] > lineups[d.FULL, others]).all()


def test_the_alternative_core_counts_minutes_per_game_played():
    lineups = [NINE] * 10
    data = small([NINE[1:]] * 6 + lineups[:4])  # AAA0 has the most minutes per game, but only four games.
    index = d.core_index(data.matches)
    item = d.walk(data).team_games[("g09", 0)]
    star = [data.athletes[p] for p in item.pool].index("AAA0")
    assert star in item.alternative and star not in item.core
    assert index.latest_team_before("AAA0", data.dates[9]) == "AAA"


# --- Statistics and rules --------------------------------------------------------------------------------------


def test_rules():
    rows = [{"p": 0.01, "ci": [-0.02, -0.001], "difference": -0.01}, {"p": 0.04, "ci": [-0.02, -0.001], "difference": -0.01},
            {"p": 0.5, "ci": [-0.02, 0.01], "difference": -0.01}]
    s.family(rows)
    assert [r["p_holm"] for r in rows] == pytest.approx([0.03, 0.08, 0.5])
    assert s.passes(rows[0], None) and s.passes(rows[0], {"difference": 0.0})
    assert not s.passes(rows[0], {"difference": 0.001}) and not s.passes(rows[1], None) and not s.passes(rows[2], None)
    assert [s.tier(x) for x in (3.5, 3.49, 2.0, 1.0, 0.99, -1)] == [1, 2, 2, 3, 4, 4]


def test_fits_use_earlier_seasons_only():
    rng = np.random.default_rng(0)
    season = np.repeat([2020, 2021, 2022], 200)
    x, noise = rng.normal(size=600), rng.normal(size=600)
    y = 3 * x + noise
    first, fits = s.own_forecasts(x, y, season, [2021, 2022])
    y2 = np.where(season >= 2022, -50.0, y)
    second, again = s.own_forecasts(x, y2, season, [2021, 2022])
    np.testing.assert_allclose(first[200:], second[200:])
    assert fits[2022][1] == pytest.approx(3, abs=0.2) and np.isnan(first[:200]).all()


def test_fusion_finds_the_weights_and_the_online_method_sees_only_the_past():
    rng = np.random.default_rng(3)
    z = np.column_stack([np.ones(40000), rng.normal(size=(40000, 2))])
    won = (rng.random(40000) < 1 / (1 + np.exp(-(0.1 + 0.9 * z[:, 1] + 0.3 * z[:, 2])))).astype(float)
    assert s.logistic(z, won) == pytest.approx([0.1, 0.9, 0.3], abs=0.05)
    assert s._held(z, won)[2] == pytest.approx(0.3, abs=0.05)
    number = np.arange(40000) // 10
    chance, path = s.online(z, won, number, 0.003)
    assert path[0].tolist() == [0, 1, 0] and path[-5000:, 2].mean() == pytest.approx(0.3, abs=0.1)
    won[20000:] = 1 - won[20000:]
    again, _ = s.online(z, won, number, 0.003)
    np.testing.assert_array_equal(chance[:20010], again[:20010])
    assert (chance[20010:] != again[20010:]).any()


def test_the_star_test_finds_first_games_and_covers():
    data = small([NINE] * 20 + [NINE[1:]] * 3 + [NINE] * 2)
    walked = d.walk(data)
    games = m.games_of(walked)
    reference = m.reference_values(data)
    reference = replace(reference, impact=np.where(np.asarray(data.athletes) == "AAA0", 9.0, 0.1) * np.ones((len(data.dates), 1)))
    values = s.Values({s.REFERENCE: reference.value}, reference, None, None)
    spread = np.full(len(games.ids), 0.5)  # AAA wins every game by 1 and covers; BBB covers at 1.5.
    at = games.ids.index
    spread[at("g20")], spread[at("g22")] = 1.5, 1.0
    inputs = s.Inputs(data, walked, games, None, spread, None, None)
    found = s.absences(inputs, values, s.REFERENCE)
    assert [(a.game, a.side, a.missed, a.covered) for a in found] == [
        (at("g20"), 0, 1, 1.0), (at("g21"), 0, 2, 0.0), (at("g22"), 0, 3, 0.5)]
    many = [replace(found[0], day=date(2019, 1, 1) + timedelta(days=i), covered=float(i % 4 > 0)) for i in range(200)]
    row = s.cover_row(many, "all", "1")
    assert row["share"] == pytest.approx(0.75) and row["passes_5_percent"]
    twins = [replace(r, day=date(2019, 1, 1) + timedelta(days=i // 50)) for i, r in enumerate(many)]
    assert s.cover_row(twins, "all", "1")["error"] != pytest.approx(row["error"])


def test_a_second_star_is_an_event_while_the_first_is_still_away():
    lineups = [NINE] * 20 + [NINE[1:]] * 2 + [NINE[2:]] * 2 + [NINE] * 2
    data = small(lineups)
    walked = d.walk(data)
    games, reference = m.games_of(walked), m.reference_values(data)
    level = np.array([{"AAA0": 9.0, "AAA1": 5.0}.get(a, 0.1) for a in data.athletes])
    # The first star is no longer the best from his second missed game on.
    impact = np.stack([np.where(np.asarray(data.athletes) == "AAA0", 0.1, level) if i >= 21 else level
                       for i in range(len(data.dates))])
    values = s.Values({}, replace(reference, impact=impact), None, None)
    found = s.absences(s.Inputs(data, walked, games, None, np.full(len(games.ids), 0.5), None, None), values, s.REFERENCE)
    at = games.ids.index
    assert sorted((a.game, a.missed) for a in found) == sorted([
        (at("g20"), 1), (at("g21"), 2), (at("g22"), 3), (at("g23"), 4), (at("g22"), 1), (at("g23"), 2)])


def test_players_without_games_change_no_value(world):
    """The final stage knows the players of later seasons: the frozen scores must not move."""
    data, walked, games, _ = world
    more = replace(data, athletes=[*data.athletes, *(f"ZZZ{i}" for i in range(120))], names=[*data.names, *["new"] * 120])
    n = len(data.athletes)
    first, second = values_of(data, walked, games), values_of(more, walked, games)
    for name in s.VALUES:
        np.testing.assert_allclose(second.matrix[name][:, :n], first.matrix[name], rtol=0, atol=1e-12)
    assert s.same_scores({"a": 1.0}, {"a": 1.0 + 5e-7}) and not s.same_scores({"a": 1.0}, {"a": 1.00001})
    assert not s.same_scores({"a": 1.0}, {"b": 1.0})


def test_offsets_leave_the_intercept_out():
    counts = np.array([[0, 1], [2, 0], [0, 0], [1, 3]] * 50)
    x = s.buckets(counts)
    assert x[:4].tolist() == [[0, 0, 1, 0], [1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 0, 1]]
    residual = 5 + (x @ np.array([-1.0, -2.0, 0.5, 1.0])).reshape(-1, 2)
    np.testing.assert_allclose(s.offsets(x, residual, np.ones(200, dtype=bool)), [-1, -2, 0.5, 1], atol=1e-9)


def test_the_final_stage_refuses_changed_code_and_a_second_run(tmp_path):
    freeze = tmp_path / "freeze.json"
    freeze.write_text(json.dumps({"code_sha256": "other"}), encoding="utf-8")
    with pytest.raises(ValueError, match="differs"):
        s.final(tmp_path, tmp_path, tmp_path / "out", freeze, None, print)
    freeze.write_text(json.dumps({"code_sha256": s.code_hash(), "margins_sha256": {}, "boxes_sha256": {}}), encoding="utf-8")
    for k in range(2021, 2027):
        (tmp_path / f"G_{k}.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="forecasts or the boxes"):
        s.final(tmp_path, tmp_path, tmp_path / "out", freeze, None, print)
    (tmp_path / "holdout_scored.json").write_text(json.dumps({"status": "finished"}), encoding="utf-8")
    with pytest.raises(ValueError, match="already"):
        s.final(tmp_path, tmp_path, tmp_path / "out", freeze, None, print)
