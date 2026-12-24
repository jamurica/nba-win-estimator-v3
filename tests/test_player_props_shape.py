"""Synthetic checks of the P(over) shape study: absences, leakage, fitting order, proper distributions, rule, guard."""

import json
from dataclasses import replace
from datetime import date, timedelta

import numpy as np
import pytest
from test_player_props import KNOWN, league, rows_of, same, team_box

from nba_win_estimator import player_props_data as data
from nba_win_estimator import player_props_models as models
from nba_win_estimator import player_props_shape as shape
from nba_win_estimator import player_props_study as study
from nba_win_estimator.player_props_data import TeamBox, build_rows

SHAPE = (6.0, 0.64)


def listed(matches, reasons):
    """The last match with its home star on the bench: ``reasons`` True puts him in the box as available."""
    last = matches[-1]
    star = f"{last.home}0"
    box = last.boxes[last.home]
    benched = TeamBox(last.home, tuple(p for p in box.players if p.athlete != star),
                      frozenset({star}) if reasons else frozenset())
    return [*matches[:-1], replace(last, boxes=last.boxes | {last.home: benched})], last, star


# --- The new absence definition, leakage and date order --------------------------------------------------------


def test_only_a_reported_reason_counts_as_an_absence():
    assert all(data.is_available(r) for r in ("COACH'S DECISION", "Coach's Decision", "", None, "  "))
    assert not any(data.is_available(r) for r in ("REST", "LEFT ANKLE SPRAIN", "ILLNESS", "SUSPENDED BY LEAGUE",
                                                  "NOT WITH TEAM"))


def test_a_coachs_decision_counts_as_playing_and_changes_known_features_only():
    matches = league(absence=0.0)
    benched, last, star = listed(matches, True)
    everyone = rows_of(build_rows(matches), last.game_id)
    everyone = {k: v[everyone["athlete"] != star] for k, v in everyone.items()}
    old = rows_of(build_rows(benched), last.game_id)
    new = rows_of(build_rows(benched, coach_is_absence=False), last.game_id)
    mine = old["team"] == last.home
    assert (old["known_count"][mine] == 1).all() and (new["known_count"][mine] == 0).all()
    assert same(new, everyone, skip=("y", "minutes"))  # as if he had played
    assert same(old, new, skip=KNOWN)  # rows, targets and Basic features stay
    injured, last, _ = listed(matches, False)
    assert (rows_of(build_rows(injured, coach_is_absence=False), last.game_id)["known_count"][mine] == 1).all()
    # an available teammate who sat gets no row of his own
    assert star not in set(new["athlete"])


def test_target_game_statistics_and_same_date_games_never_enter():
    matches, last, _ = listed(league(), True)
    base = rows_of(build_rows(matches, coach_is_absence=False), last.game_id)
    changed = {t: replace(b, players=tuple(replace(p, minutes=40 - p.minutes / 2, stats=(50.0, 20.0, 20.0, 9.0, 90.0),
                                                   starter=not p.starter) for p in b.players))
               for t, b in matches[-1].boxes.items()}
    other = build_rows([*matches[:-1], replace(matches[-1], boxes=changed)], coach_is_absence=False)
    assert len(base["day"]) and same(base, rows_of(other, last.game_id))
    rng = np.random.default_rng(3)
    altered = [replace(m, boxes={t: team_box(t, rng) for t in m.boxes})
               if m.day == last.day and m.game_id != last.game_id else m for m in matches]
    assert same(base, rows_of(build_rows(altered, coach_is_absence=False), last.game_id), skip=())


def test_an_available_teammate_does_not_enter_the_history():
    matches = league(absence=0.0)
    benched, last, star = listed(matches, True)
    later = replace(last, game_id="later", day=last.day + timedelta(days=2),
                    boxes={t: team_box(t, np.random.default_rng(1)) for t in (last.home, last.away)})
    first = rows_of(build_rows([*benched, later], coach_is_absence=False), "later")
    second = rows_of(build_rows([*listed(matches, False)[0], later], coach_is_absence=False), "later")
    assert same(first, second, skip=())


def test_the_clean_season_needs_an_explicit_key(tmp_path):
    with pytest.raises(ValueError, match="reserved"):
        data.load_matches(tmp_path, 2027)


def test_current_games_stop_before_the_first_unfinished_date(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from nba_win_estimator import daily_forecast, source_state

    def row(day, state):
        game = SimpleNamespace(game_date=date(2026, 12, day))
        return SimpleNamespace(state=state, fixture=game, completed_game=lambda: game if state == "final" else None)

    found = [row(18, "final"), row(19, "postponed"), row(20, "final"), row(20, "scheduled"), row(21, "final")]
    monkeypatch.setattr(source_state, "read_catalogue", lambda *a: [])
    monkeypatch.setattr(source_state, "merge_windows", lambda *a: found)
    monkeypatch.setattr(source_state, "covered_through", lambda *a: date(2026, 12, 25))
    monkeypatch.setattr(daily_forecast, "_completed", lambda rows: [g for r in rows if (g := r.completed_game())])
    assert [g.game_date.day for g in data.current_games(tmp_path)] == [18]
    found[3] = row(20, "final")
    assert [g.game_date.day for g in data.current_games(tmp_path)] == [18, 20, 20, 21]
    monkeypatch.setattr(source_state, "covered_through", lambda *a: date(2026, 12, 20))  # a gap after the 20th
    assert [g.game_date.day for g in data.current_games(tmp_path)] == [18, 20, 20]


# --- Distributions and corrections -----------------------------------------------------------------------------


def drawn(n=40000, seed=0, kind="nb"):
    rng = np.random.default_rng(seed)
    mu = rng.uniform(6, 30, n)
    sigma = shape.spread(mu, SHAPE)
    if kind == "nb":
        size = models.nb_shape(mu, *SHAPE)
        return mu, rng.negative_binomial(size, size / (size + mu))
    return mu, np.maximum(0, np.rint(mu + sigma * rng.normal(size=n))).astype(int)  # symmetric, less skewed


@pytest.mark.parametrize("name", shape.CORRECTIONS)
def test_corrected_distributions_are_proper_and_p_over_falls_with_the_line(name):
    mu, y = drawn(kind="normal")
    fitted = shape.fit_correction(name, mu, y, SHAPE, 150)
    cdf = shape.apply_correction(name, fitted, np.asarray([0.02, 1.0, 6.0, 18.0, 45.0]), SHAPE, 150)
    assert (np.diff(cdf, axis=1) >= 0).all() and (cdf >= 0).all() and np.array_equal(cdf[:, -1], np.ones(5))
    lines = np.tile(np.arange(0.5, 40.5), (5, 1))
    p = shape.line_scores(cdf, np.zeros(5, dtype=int), lines)["p"]
    assert (np.diff(p, axis=1) <= 0).all() and (p[:, 0] <= 1).all()


@pytest.mark.parametrize("name", shape.CORRECTIONS)
def test_a_calibrated_forecast_stays_and_a_known_distortion_is_repaired(name):
    def gap(cdf, y):
        return shape.line_scores(cdf, y, shape.lines_around(cdf))["gap"].mean()

    for kind, before in (("nb", 0.0), ("normal", 0.03)):
        mu, y = drawn(kind=kind)
        fitted = shape.fit_correction(name, mu, y, SHAPE, 150)
        new_mu, new_y = drawn(kind=kind, seed=9)
        present = shape.present_cdf(new_mu, SHAPE, 150)
        corrected = shape.apply_correction(name, fitted, new_mu, SHAPE, 150)
        assert abs(gap(corrected, new_y)) < 0.008
        if before:
            assert gap(present, new_y) > before
        elif name == "S1":
            assert np.abs(corrected - present).max() < 0.02


def test_residual_curve_matches_a_direct_computation():
    mu, y = np.asarray([10.0, 20.0]), np.asarray([8, 25])
    curve = shape.fit_s2(mu, y, SHAPE)
    sigma = shape.spread(mu, SHAPE)
    at = 1.0
    direct = np.mean([np.clip(at * s + m - (k - 0.5), 0, 1) for m, k, s in zip(mu, y, sigma, strict=True)])
    assert np.interp(at, shape.GRID, curve) == pytest.approx(direct, abs=0.02)
    assert curve[0] == 0 and curve[-1] == 1


def test_lines_sit_around_the_models_own_median_and_skip_negative_ones():
    cdf = shape.present_cdf(np.asarray([3.0, 20.0]), SHAPE, 150)
    lines, median = shape.lines_around(cdf), shape.median_of(cdf)
    assert np.array_equal(lines - median[:, None], np.tile(shape.DISTANCES, (2, 1)))
    found = shape.line_scores(cdf, np.asarray([2, 25]), lines)
    assert found["usable"][1].all() and found["usable"][0].sum() == (lines[0] > 0).sum() < 6
    keep = found["usable"][0]
    p, over = found["p"][0][keep], found["over"][0][keep]
    assert found["loss"][0] == pytest.approx(-np.mean(np.where(over == 1, np.log(p), np.log(1 - p))))
    assert found["gap"][0] == pytest.approx(np.mean(over - p))
    x = np.arange(151)
    pmf = np.diff(cdf[1], prepend=0.0)
    assert found["p"][1][0] == pytest.approx(pmf[x > lines[1][0]].sum())


# --- Fitting order ---------------------------------------------------------------------------------------------


def frame(kind="normal", per_season=4000):
    parts = []
    for season in (2020, 2021, 2022, 2023, 2024):
        mu, y = drawn(per_season, seed=season, kind=kind)
        parts.append((np.full(per_season, season), mu, y))
    season, mu, y = (np.concatenate(v) for v in zip(*parts, strict=True))
    n = len(mu)
    day = np.asarray([date(int(s) - 1, 11, 1).toordinal() for s in season]) + np.arange(n) % per_season // 30
    counts = np.zeros((n, 5))
    counts[:, 0] = y
    return {"season": season, "y": counts, "day": day, "minutes": np.full(n, 30.0),
            "expected": 20 + np.arange(n) % 16 * 1.0, "start_share": np.ones(n), "known_count": np.zeros(n),
            "team_games": np.full(n, 20.0), "move": np.zeros(n)}, mu


def test_corrections_use_out_of_sample_forecasts_of_earlier_seasons_only():
    rows, mu = frame()
    base = shape.fit_cell(rows, mu, "PTS", SHAPE, 2023)
    for changed_season, equal in ((2020, True), (2022, False), (2023, True), (2024, True)):
        other = dict(rows)
        inside = rows["season"] == changed_season  # 2019-20 has no out-of-sample V3 forecast
        other["y"] = np.where(inside[:, None], rows["y"] + 6, rows["y"])
        again = shape.fit_cell(other, mu, "PTS", SHAPE, 2023)
        assert all(np.array_equal(base[n], again[n]) for n in shape.CORRECTIONS) is equal


def test_the_cause_names_skew_and_early_exits():
    def found(rows, mu):
        shapes = {2023: models.fit_dispersion(mu, rows["y"][:, 0])}
        return shape.cause(rows, mu, "PTS", shapes, shape.score_cell(rows, mu, "PTS", shapes, None))

    rows, mu = frame(per_season=20000)
    keep = rows["season"] == 2023
    rows, mu = {k: v[keep] for k, v in rows.items()}, mu[keep]
    first = found(rows, mu)
    assert first["reading"].startswith("skew") and first["gap"] > 0.02 and abs(first["simulated_gap"]) < 0.01
    assert first["mean_z3"] < first["implied_z3"] and first["early_exit_share"] == 0
    nb = models.nb_shape(mu, *SHAPE)
    rng = np.random.default_rng(4)
    left = rng.random(len(mu)) < 0.12
    counts = np.where(left, 0, rng.negative_binomial(nb, nb / (nb + mu)))
    rows["y"][:, 0], rows["minutes"] = counts, np.where(left, 3.0, 30.0)
    second = found(rows, mu * counts.sum() / mu.sum())
    assert second["reading"] == "early exits" and second["early_exit_share"] == pytest.approx(0.12, abs=0.01)


# --- Rule and stages -------------------------------------------------------------------------------------------


def result(name="S1", target="PTS", information="Basic", **changes):
    return {"information": information, "target": target, "correction": name, "difference": -0.001, "p": 0.0005,
            "gap": 0.010, "gap 20-24": 0.02, "gap 32+": -0.02, "crps_change": 0.001} | changes


def test_the_rule_at_its_limits():
    assert shape.decide([result()])["Basic"]["PTS"]["chosen"] == "S1"
    for change, failed in ((dict(p=0.05), "log loss"), (dict(difference=0.001), "log loss"), (dict(p=None), "log loss"),
                           (dict(gap=-0.0101), "average gap"), ({"gap 32+": -0.0201}, "group gaps"),
                           (dict(crps_change=0.0011), "CRPS")):
        entry = shape.decide([result(**change)])["Basic"]["PTS"]
        assert entry == {"chosen": None, "failed": {"S1": [failed]}}
    both = shape.decide([result("S2"), result("S1")])
    assert both["Basic"]["PTS"]["chosen"] == "S1"
    only = shape.decide([result("S1", gap=0.02), result("S2")])
    assert only["Basic"]["PTS"] == {"chosen": "S2", "failed": {"S1": ["average gap"]}}
    rows = [result(p=0.02), result("S2", p=0.02), result(target="PRA", p=0.02)]
    shape.decide(rows)
    assert [r["p_holm"] for r in rows] == pytest.approx([0.06, 0.06, 0.06]) and not any(r["accepted"] for r in rows)


def test_date_error_treats_a_date_as_one_observation():
    days = np.repeat(np.arange(200), 10)
    values = np.repeat(np.random.default_rng(0).normal(size=200), 10)
    assert shape.date_error(days, values) == pytest.approx(values.std() / np.sqrt(200), rel=1e-6)


def test_stages_reproduce_part_a_freeze_and_score_the_clean_test_once(monkeypatch, tmp_path):
    for name, value in (("AVERAGE_HALF_LIVES", (4, 30)), ("SHRINK_GAMES", (0, 10)), ("MATCHUP_GAMES", (25,)),
                        ("LEAVES", (4,)), ("ITERATIONS", (5, 10)), ("MIN_LEAF_ROWS", 20)):
        monkeypatch.setattr(models, name, value)
    monkeypatch.setattr(shape, "snapshot_hashes", lambda *a: {})
    monkeypatch.setattr(study, "snapshot_hashes", lambda *a: {})
    everything = league(range(2019, 2028), rounds=15)
    everything = [replace(m, boxes={t: replace(b, available=frozenset({f"{t}{k}" for k in range(4)} - b.names))
                                    for t, b in m.boxes.items()}) for m in everything]
    loaded = []

    def fake(data_dir, last_season, *, prospective=False):
        loaded.append((last_season, prospective))
        return [m for m in everything if m.season <= last_season], {"synthetic": True}

    monkeypatch.setattr(study, "load_matches", fake)
    monkeypatch.setattr(shape, "load_matches", fake)
    state = tmp_path / "data" / "exports" / "current" / "source_state_v32.json"
    state.parent.mkdir(parents=True)
    state.write_text("{}")
    common = ["--data-dir", str(tmp_path / "data")]
    part_a = tmp_path / "a" / "freeze.json"
    study.main(["develop", *common, "--cache", str(tmp_path / "cache_a"), "--output", str(part_a.parent)])
    loaded.clear()
    common += ["--cache", str(tmp_path / "cache"), "--part-a", str(part_a)]
    first, second = tmp_path / "develop", tmp_path / "clean"
    # the tiny league cannot reach the 0.5-point limit of the self-check, so only here the limit is lifted
    monkeypatch.setattr(shape, "cause", lambda *a: {"simulated_gap": 0.0})
    assert shape.main(["develop", *common, "--output", str(first)]) == 0
    assert loaded == [(2025, False), (2025, False)]
    assert "2025-26" not in (first / "primary.csv").read_text()
    assert all(season in (first / "gaps.csv").read_text() for season in ("2022-23", "2023-24", "2024-25"))
    freeze = first / "freeze.json"
    broken = tmp_path / "b" / "freeze.json"
    broken.parent.mkdir()
    for change, message in ((dict(code_sha256="0"), "code differs"), (dict(part_a_freeze_sha256="0"), "Part A freeze"),
                            (dict(development_scores_sha256="0"), "do not reproduce")):
        broken.write_text(json.dumps(json.loads(freeze.read_text()) | change))
        with pytest.raises(ValueError, match=message):
            shape.main(["clean", *common, "--freeze", str(broken), "--output", str(second)])
    assert shape.main(["clean", *common, "--freeze", str(freeze), "--output", str(second), "--check-only"]) == 0
    assert not second.exists() and not list(tmp_path.rglob("*_scored.json"))
    assert shape.main(["clean", *common, "--freeze", str(freeze), "--output", str(second)]) == 0
    text = (second / "primary.csv").read_text()
    assert "reused holdout" in text and "clean test" in text and "development" not in text
    with pytest.raises(ValueError, match="already been scored"):
        shape.main(["clean", *common, "--freeze", str(freeze), "--output", str(tmp_path / "again")])
    copy = tmp_path / "copied" / "freeze.json"
    copy.parent.mkdir()
    copy.write_text(freeze.read_text())
    with pytest.raises(ValueError, match="already been scored"):  # neither a copied freeze nor a new cache helps
        shape.main(["clean", "--data-dir", str(tmp_path / "data"), "--cache", str(tmp_path / "new"), "--part-a",
                    str(part_a), "--freeze", str(copy), "--output", str(tmp_path / "again")])
    changed = json.loads(part_a.read_text()) | {"development_crps_sha256": "0"}
    part_a.write_text(json.dumps(changed))
    with pytest.raises(ValueError, match="Part A does not reproduce"):
        shape.main(["develop", *common, "--output", str(tmp_path / "third")])
