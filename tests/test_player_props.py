"""Synthetic checks of the player props study: leakage, dates, trades, eligibility, fitting order, distributions."""

import json
import math
from dataclasses import replace
from datetime import date, timedelta

import numpy as np
import pytest

from nba_win_estimator import player_props_data as data
from nba_win_estimator import player_props_models as models
from nba_win_estimator import player_props_study as study
from nba_win_estimator.market_history_metrics import holm
from nba_win_estimator.player_props_data import Match, PlayerGame, TeamBox, build_rows

TEAMS = ("AAA", "BBB", "CCC", "DDD")
POSITION = ("G", "G", "F", "F", "C", "G", "F", "C", "G")
MINUTES = (36, 34, 32, 30, 28, 24, 22, 18, 12)
KNOWN = ("known_delta", "known_same", "known_surplus", "known_count", "known_minutes")


def player(athlete: str, slot: int, rng, minutes: float | None = None) -> PlayerGame:
    played = float(minutes if minutes is not None else max(4, round(MINUTES[slot] + rng.normal(0, 4))))
    level = 1.3 - 0.08 * slot
    points = float(rng.poisson(0.5 * level * played))
    rebounds = float(rng.poisson((0.3 if POSITION[slot] == "C" else 0.13) * played))
    assists = float(rng.poisson((0.18 if POSITION[slot] == "G" else 0.07) * played))
    return PlayerGame(athlete, POSITION[slot], played, slot < 5,
                      (points, rebounds, assists, float(rng.poisson(0.04 * played)), points + rebounds + assists),
                      0.42 * played + rng.normal(0, 0.5))


def team_box(team: str, rng, out=(), extra=()) -> TeamBox:
    players = [player(f"{team}{slot}", slot, rng) for slot in range(len(MINUTES)) if f"{team}{slot}" not in out]
    return TeamBox(team, tuple(players + list(extra)))


def league(seasons=range(2019, 2022), rounds: int = 24, seed: int = 1, absence: float = 0.08) -> list[Match]:
    """Two games per date, every second day, with random absences."""
    rng = np.random.default_rng(seed)
    pairs = [(("AAA", "BBB"), ("CCC", "DDD")), (("AAA", "CCC"), ("BBB", "DDD")), (("DDD", "AAA"), ("CCC", "BBB"))]
    matches = []
    for season in seasons:
        for turn in range(rounds):
            day = date(season - 1, 10, 25) + timedelta(days=2 * turn)
            for home, away in pairs[turn % 3]:
                out = {f"{t}{s}" for t in (home, away) for s in range(len(MINUTES)) if rng.random() < absence}
                boxes = {t: team_box(t, rng, out) for t in (home, away)}
                matches.append(Match(f"{season}-{turn:03d}-{home}", day, season, home, away, True, boxes))
    return matches


def rows_of(rows, game_id):
    keep = rows["game_id"] == game_id
    return {key: value[keep] for key, value in rows.items()}


def same(first, second, skip=("y", "minutes")) -> bool:
    return all(np.array_equal(first[k], second[k]) for k in first if k not in skip)


# --- Leakage and date order ------------------------------------------------------------------------------------


def test_target_game_minutes_and_statistics_never_change_a_feature():
    matches = league()
    base = build_rows(matches)
    last = matches[-1]
    changed = {}
    for team, box in last.boxes.items():
        changed[team] = TeamBox(team, tuple(replace(p, minutes=48.0 - p.minutes / 2, stats=(99.0, 40.0, 30.0, 9.0, 169.0),
                                                    starter=not p.starter, possessions=50.0) for p in box.players))
    other = build_rows([*matches[:-1], replace(last, boxes=changed)])
    first, second = rows_of(base, last.game_id), rows_of(other, last.game_id)
    assert len(first["day"]) > 5
    assert same(first, second)
    assert not np.array_equal(first["y"], second["y"])


def test_teammate_participation_changes_known_absences_only():
    matches = league(absence=0.0)
    last = matches[-1]
    team = last.home
    base = rows_of(build_rows(matches), last.game_id)
    without = TeamBox(team, tuple(p for p in last.boxes[team].players if p.athlete != f"{team}0"))
    other = rows_of(build_rows([*matches[:-1], replace(last, boxes=last.boxes | {team: without})]), last.game_id)
    keep = base["athlete"] != f"{team}0"
    base = {k: v[keep] for k, v in base.items()}
    assert same(base, other, skip=("y", "minutes", *KNOWN))
    mine = other["team"] == team
    assert (other["known_delta"][mine] > 0).all() and (other["known_count"][mine] == 1).all()
    assert np.array_equal(base["known_delta"][~mine], other["known_delta"][~mine])


def test_only_earlier_dates_enter_and_same_date_games_do_not_see_each_other():
    matches = league()
    target = matches[-4]
    base = rows_of(build_rows(matches), target.game_id)
    assert len(base["day"])
    assert same(base, rows_of(build_rows([m for m in matches if m.day <= target.day]), target.game_id), skip=())
    rng = np.random.default_rng(5)
    altered = [replace(m, boxes={t: team_box(t, rng) for t in m.boxes})
               if m.day == target.day and m.game_id != target.game_id else m for m in matches]
    assert same(base, rows_of(build_rows(altered), target.game_id), skip=())
    assert same(base, rows_of(build_rows(list(reversed(matches))), target.game_id), skip=())


def test_deep_reserves_do_not_count_as_absent_teammates():
    matches = league(absence=0.0)
    last = matches[-1]
    team = last.home
    without = TeamBox(team, tuple(p for p in last.boxes[team].players if p.athlete != f"{team}8"))
    rows = rows_of(build_rows([*matches[:-1], replace(last, boxes=last.boxes | {team: without})]), last.game_id)
    assert (rows["known_count"][rows["team"] == team] == 0).all()


# --- Eligibility, absences and trades --------------------------------------------------------------------------


def test_eligibility_uses_pregame_data_only():
    matches = league(absence=0.0)
    last = matches[-1]
    team = last.home
    rng = np.random.default_rng(3)
    early_exit = player(f"{team}0", 0, rng, minutes=2.0)
    bench_star = player(f"{team}8", 8, rng, minutes=45.0)
    kept = tuple(p for p in last.boxes[team].players if p.athlete not in (f"{team}0", f"{team}8"))
    rookie = player("ROOKIE", 1, rng, minutes=40.0)
    box = TeamBox(team, (*kept, early_exit, bench_star, rookie))
    rows = rows_of(build_rows([*matches[:-1], replace(last, boxes=last.boxes | {team: box})]), last.game_id)
    names = set(rows["athlete"])
    assert f"{team}0" in names  # an early injury stays in
    assert f"{team}8" not in names and "ROOKIE" not in names
    assert (rows["expected"] >= data.MIN_EXPECTED).all()


def test_absence_and_return_have_opposite_signs():
    rng = np.random.default_rng(2)
    history = league(range(2019, 2021), absence=0.0)
    star = "AAA0"

    def season(out_first: bool, turns: int = 11):
        found = []
        for turn in range(turns):
            missing = {star} if out_first == (turn < turns - 1) else set()
            boxes = {"AAA": team_box("AAA", rng, missing), "BBB": team_box("BBB", rng)}
            found.append(Match(f"x{turn:02d}", date(2020, 11, 1) + timedelta(days=turn), 2021, "AAA", "BBB", True, boxes))
        return rows_of(build_rows([*history, *found]), f"x{turns - 1:02d}")

    absent, back = season(False), season(True)
    pick = lambda rows: (rows["team"] == "AAA") & (rows["athlete"] != star)  # noqa: E731
    assert (absent["known_delta"][pick(absent)] > 25).all()
    assert (back["known_delta"][pick(back)] < -25).all()
    # a guard's absence counts as same-position only for guards
    guards = pick(absent) & (absent["position"] == 0)
    assert (absent["known_same"][guards] > 25).all()
    assert (absent["known_same"][pick(absent) & (absent["position"] != 0)] == 0).all()


def test_traded_player_keeps_history_and_restarts_references():
    rng = np.random.default_rng(4)
    matches = league(range(2019, 2021), absence=0.0)
    moved, first = "AAA1", 12
    games = []
    for turn in range(16):
        there = turn >= first
        a = team_box("AAA", rng, {moved} if there else ())
        b = team_box("BBB", rng, {"BBB0"} if turn == first else (), [player(moved, 1, rng)] if there else ())
        games.append(Match(f"t{turn:02d}", date(2020, 11, 1) + timedelta(days=turn), 2021, "AAA", "BBB", True,
                           {"AAA": a, "BBB": b}))
    rows = build_rows([*matches, *games])

    def row(game: str, athlete: str):
        keep = (rows["game_id"] == game) & (rows["athlete"] == athlete)
        assert keep.sum() == 1
        return {k: v[keep][0] for k, v in rows.items()}

    debut, later = row("t12", moved), row("t14", moved)
    assert debut["team"] == "BBB" and debut["move"] == 1 and debut["team_appearances"] == 0
    assert debut["season_games"] == 12  # history follows him
    assert debut["known_delta"] == 0 and debut["known_count"] == 0  # no reference game with the new team yet
    assert row("t12", "BBB1")["known_delta"] > 25  # his new teammates do see BBB0 missing
    assert later["known_delta"] < 0  # BBB0 missed one of the reference games and plays
    # the old team misses him at first, and he is no longer its teammate after his first game elsewhere
    assert row("t12", "AAA2")["known_count"] == 1
    assert row("t13", "AAA2")["known_count"] == 0


def test_rates_are_pace_adjusted_and_matchup_factors_shrink_to_one():
    rows = build_rows(league())
    opening = rows["team_games"] == 0
    assert opening.any()
    for games in models.MATCHUP_GAMES:
        assert np.allclose(models.pace_factor(rows, games)[opening], 1.0)
        assert np.allclose(models.opponent_factor(rows, "PTS", games)[opening], 1.0)
    loose = np.abs(models.opponent_factor(rows, "PTS", 10) - 1).mean()
    assert np.abs(models.opponent_factor(rows, "PTS", 100) - 1).mean() < loose


def test_exponential_average_matches_a_direct_computation():
    matches = league(absence=0.2)
    rows = build_rows(matches)
    i = len(rows["day"]) - 1
    athlete, day = rows["athlete"][i], rows["day"][i]
    points = [p.stats[0] for m in sorted(matches, key=lambda m: m.day) for b in m.boxes.values() for p in b.players
              if p.athlete == athlete and m.day.toordinal() < day]
    w = 0.5 ** (np.arange(len(points)) / 8)
    recent = np.asarray(points[::-1])
    expected = (w @ recent + 10 * np.mean(points[-82:])) / (w.sum() + 10)
    assert models.baseline_mean(rows, "PTS", 8, 10)[i] == pytest.approx(expected)


def test_credibility_recovers_the_variance_ratio():
    rng = np.random.default_rng(0)
    groups = []
    for _ in range(400):
        level = rng.normal(0.5, 0.1)
        x = rng.uniform(15, 35, size=60)
        groups.append((x, level * x + rng.normal(0, np.sqrt(0.8 * x))))
    assert data.credibility(groups) == pytest.approx(0.8 / 0.01, rel=0.2)


def test_position_groups_and_reserved_season(tmp_path):
    assert [data.position_group(p) for p in ("PG", "SG", "G", "SF", "PF", "F", "C", None)] == list("GGGFFFCF")
    with pytest.raises(ValueError, match="reserved"):
        data.load_matches(tmp_path, 2027)


# --- Distributions ---------------------------------------------------------------------------------------------


def test_distributions_sum_to_one_with_the_intended_mean_and_variance():
    mu = np.asarray([0.05, 0.8, 4.0, 12.0, 27.0, 38.0])
    pmf = models.distribution(mu, 0.4, 1.4, 150)
    x = np.arange(151)
    assert np.allclose(pmf.sum(axis=1), 1.0, atol=1e-12) and (pmf >= 0).all()
    assert np.allclose(pmf @ x, mu, rtol=1e-3)
    assert np.allclose(pmf @ x ** 2 - (pmf @ x) ** 2, mu + 0.4 * mu ** 1.4, rtol=5e-3)


def test_crps_and_pit_match_direct_computations():
    pmf = models.distribution(np.asarray([3.0, 9.0]), 0.3, 1.2, 60)
    y = np.asarray([5, 2])
    x = np.arange(61)
    pairs = np.abs(x[:, None] - x[None, :])
    direct = [p @ np.abs(x - k) - 0.5 * p @ pairs @ p for p, k in zip(pmf, y, strict=True)]
    cdf = np.cumsum(pmf, axis=1)
    assert np.allclose(models.crps(cdf, y), direct)
    assert study.pit_bins(cdf, y).sum() == pytest.approx(1.0)
    rng = np.random.default_rng(1)
    mu = rng.uniform(4, 20, 20000)
    a, b = 0.3, 1.3
    n = mu ** 2 / (a * mu ** b)
    drawn = rng.negative_binomial(n, n / (n + mu))
    bins = study.pit_bins(np.cumsum(models.distribution(mu, a, b, 150), axis=1), drawn)
    assert np.abs(bins - 0.1).max() < 0.01
    mu = rng.uniform(4, 20, 200000)  # at 20,000 rows the estimate itself has a standard error of 2%
    n = mu ** 2 / (a * mu ** b)
    fitted = models.fit_dispersion(mu, rng.negative_binomial(n, n / (n + mu)))
    assert fitted[0] * 12 ** fitted[1] == pytest.approx(a * 12 ** b, rel=0.03)


# --- Fitting order ---------------------------------------------------------------------------------------------


@pytest.fixture
def small(monkeypatch):
    monkeypatch.setattr(models, "AVERAGE_HALF_LIVES", (4, 30))
    monkeypatch.setattr(models, "SHRINK_GAMES", (0, 10))
    monkeypatch.setattr(models, "RATE_HALF_LIVES", data.RATE_HALF_LIVES)
    monkeypatch.setattr(models, "MATCHUP_GAMES", (25,))
    monkeypatch.setattr(models, "LEAVES", (4,))
    monkeypatch.setattr(models, "ITERATIONS", (5, 10))
    monkeypatch.setattr(models, "MIN_LEAF_ROWS", 20)


def scrambled(rows, seasons):
    """Other actual counts and minutes in the given seasons, features unchanged."""
    changed = dict(rows)
    inside = np.isin(rows["season"], seasons)
    changed["y"] = np.where(inside[:, None], rows["y"][:, ::-1] * 2 + 3, rows["y"])
    changed["minutes"] = np.where(inside, 41 - rows["minutes"] / 2, rows["minutes"])
    return changed


def test_tuning_reads_only_the_tuning_seasons(small):
    rows = build_rows(league(range(2019, 2025), rounds=15))
    settings, _ = models.tune_boosting(rows, models.tune_averages(rows)[0])
    other = scrambled(rows, (2023, 2024))
    again, _ = models.tune_boosting(other, models.tune_averages(other)[0])
    assert settings == again
    early = scrambled(rows, (2020, 2021, 2022))
    first = models.tune_averages(rows)[1][0]["value"]
    assert models.tune_averages(early)[1][0]["value"] != first


def test_fits_and_dispersions_use_earlier_seasons_only(small):
    rows = build_rows(league(range(2019, 2025), rounds=15))
    settings, _ = models.tune_boosting(rows, models.tune_averages(rows)[0])
    seasons = (2020, 2021, 2022, 2023, 2024)
    means, minutes, fits = models.chronological(rows, settings, seasons)
    shapes = models.dispersions(rows, means, (2023,))
    other = scrambled(rows, (2023, 2024))
    means2, minutes2, _ = models.chronological(other, settings, seasons)
    shapes2 = models.dispersions(other, means2, (2023,))
    now = rows["season"] == 2023
    later = rows["season"] == 2024
    for key, mu in means.items():
        if key[0] == "Oracle":
            continue
        assert np.array_equal(mu[now], means2[key][now]), key
        assert shapes[(*key, 2023)] == shapes2[(*key, 2023)], key
    assert np.array_equal(minutes["M2"][now], minutes2["M2"][now])
    assert not np.array_equal(means[("Basic", "V3", "PTS")][later], means2[("Basic", "V3", "PTS")][later])
    assert all(max(f["fit_seasons"]) < f["season"] for f in fits)


def test_basic_models_ignore_the_absence_features(small):
    rows = build_rows(league(range(2019, 2024), rounds=15))
    settings, _ = models.tune_boosting(rows, models.tune_averages(rows)[0])
    blind = {k: (v * 0 + 7 if k in KNOWN else v) for k, v in rows.items()}
    seasons = (2020, 2021, 2022, 2023)
    first, second = (models.chronological(r, settings, seasons)[0] for r in (rows, blind))
    for key in first:
        if key[0] == "Basic":
            assert np.array_equal(first[key], second[key], equal_nan=True), key
    assert not np.array_equal(first[("Known absences", "V2", "PTS")], second[("Known absences", "V2", "PTS")],
                              equal_nan=True)


def test_redistribution_recovers_a_known_effect():
    rng = np.random.default_rng(0)
    n = 5000
    delta = rng.choice([0.0, 20.0, 40.0, -20.0], n)
    minutes = rng.uniform(20, 36, n)
    rows = {"known_delta": delta, "known_same": np.zeros(n),
            "minutes": minutes + 0.1 * delta + rng.normal(0, 5, n)}
    gamma = models.fit_minutes(rows, minutes, np.ones(n, dtype=bool))
    assert gamma[0] == pytest.approx(0.1, abs=0.01) and abs(gamma[2]) < 0.02
    v = rng.normal(0, 0.05, n)
    mu = rng.uniform(5, 25, n)
    assert models.fit_surplus(rng.poisson(mu * np.exp(0.8 * v)), mu, v) == pytest.approx(0.8, abs=0.2)


# --- Rule, tests and stages ------------------------------------------------------------------------------------


def row(information, variant, target, change, p_holm):
    return {"information": information, "variant": variant, "target": target, "primary": target in data.PRIMARY,
            "change": change, "p_holm": p_holm}


def test_the_rule_needs_two_primary_targets_with_size_and_significance():
    rows = [row("Basic", "V1", "PTS", -0.012, 0.01), row("Basic", "V1", "REB", -0.009, 0.001),
            row("Basic", "V1", "AST", -0.02, 0.06), row("Basic", "V1", "3PM", -0.05, 0.001),
            row("Known absences", "V2", "PTS", -0.01, 0.049), row("Known absences", "V2", "REB", -0.03, 0.01),
            row("Known absences", "V2", "AST", 0.01, 1.0)]
    found = study.decide(rows)
    assert found["per_information_set"]["Basic"]["V1"] == {"targets_passed": ["PTS"], "worth_pursuing": False}
    assert found["per_information_set"]["Known absences"]["V2"]["worth_pursuing"]
    assert "Known absences only" in found["reading"]
    assert "stop" in study.decide(rows[:4])["reading"]
    assert study.decide([row("Basic", "V3", "PTS", -0.2, 0.01)])["suspiciously_large"] == ["Basic V3 PTS"]


def test_block_test_matches_the_project_bootstrap():
    from nba_win_estimator.market_history_metrics import paired_interval

    rng = np.random.default_rng(0)
    days = np.sort(rng.integers(738000, 738300, 900))
    delta = rng.normal(-0.02, 0.4, 900)
    found = study.block_test(days, delta)
    project = paired_interval([date.fromordinal(int(d)) for d in days], delta)
    assert found["ci"] == pytest.approx(project["confidence_interval_95"])
    assert found["blocks"] == project["blocks"]
    assert study.block_test(days[:50], delta[:50])["p"] is None
    assert holm([0.01, 0.04, 0.03]) == pytest.approx([0.03, 0.06, 0.06])


def test_stages_freeze_guard_and_single_holdout(small, monkeypatch, tmp_path):
    everything = league(range(2019, 2027), rounds=15)
    loaded = []

    def fake(data_dir, last_season):
        loaded.append(last_season)
        return [m for m in everything if m.season <= last_season], {"synthetic": True}

    monkeypatch.setattr(study, "load_matches", fake)
    cache, first, second = tmp_path / "cache", tmp_path / "develop", tmp_path / "holdout"
    arguments = ["--data-dir", str(tmp_path / "data"), "--cache", str(cache)]
    assert study.main(["develop", *arguments, "--output", str(first)]) == 0
    assert loaded == [2025]
    freeze = first / "freeze.json"
    seasons = {line.split(",")[0] for line in (first / "population.csv").read_text().splitlines()[1:]}
    assert "2025-26" not in seasons and "2024-25" in seasons
    broken = tmp_path / "other" / "freeze.json"
    broken.parent.mkdir()
    broken.write_text(json.dumps(json.loads(freeze.read_text()) | {"code_sha256": "0" * 64}))
    with pytest.raises(ValueError, match="code differs"):
        study.main(["holdout", *arguments, "--freeze", str(broken), "--output", str(second)])
    assert study.main(["holdout", *arguments, "--freeze", str(freeze), "--output", str(second)]) == 0
    text = (second / "primary.csv").read_text()
    assert "2025-26" in text and "development" not in text
    # neither the same freeze, nor a copy of it, nor a rebuilt one can score again
    copied = tmp_path / "copy" / "freeze.json"
    copied.parent.mkdir()
    copied.write_text(freeze.read_text())
    for path in (freeze, copied):
        with pytest.raises(ValueError, match="already been scored"):
            study.main(["holdout", *arguments, "--freeze", str(path), "--output", str(tmp_path / "again")])
    assert not (tmp_path / "again").exists()
    with pytest.raises(ValueError, match="outside the data"):
        study.main(["develop", *arguments, "--output", str(tmp_path / "data" / "x")])


def test_a_failed_scoring_can_restart_only_with_the_same_freeze(tmp_path):
    cache, freeze, other = tmp_path / "cache", tmp_path / "a" / "freeze.json", tmp_path / "b" / "freeze.json"
    for path in (cache, freeze.parent, other.parent):
        path.mkdir()
    freeze.write_text("{}")
    other.write_text('{"x": 1}')
    output = tmp_path / "out"
    study.claim_holdout(freeze, cache, output)
    study.claim_holdout(freeze, cache, output)  # stopped before writing: nothing was shown
    with pytest.raises(ValueError, match="already been scored"):
        study.claim_holdout(other, cache, output)
    output.mkdir()
    with pytest.raises(ValueError, match="already been scored"):
        study.claim_holdout(freeze, cache, tmp_path / "elsewhere")


def test_provenance_sees_the_whole_worktree():
    import subprocess
    from pathlib import Path

    folder = Path(study.__file__).parent
    files = subprocess.run(["git", "ls-files", "--", ":/src", ":/tests"], cwd=folder, capture_output=True, text=True)
    if files.returncode:
        pytest.skip("not a git checkout")
    assert "test_backtest.py" in files.stdout
    assert study.provenance()["git_head"]


def test_error_split_adds_up():
    rows = build_rows(league(range(2019, 2022)))
    minutes = models.expected_minutes(rows, 8, 10)
    star = models.per_minute(rows, "PTS", 40, 25)
    y = rows["y"][:, 0]
    first, second = (rows["minutes"] - minutes) * star, y - rows["minutes"] * star
    assert np.allclose(first + second, y - minutes * star)
    assert math.isclose(np.mean((y - minutes * star) ** 2),
                        np.mean(first ** 2) + np.mean(second ** 2) + 2 * np.mean(first * second), rel_tol=1e-9)
