"""The ensemble gate protocol: roles, decisions, Q1 pairing by base, the gate sample and the frozen verdict."""

import csv
import json
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from season_world import ACTIVE, CANDIDATE, SeasonWorld

from nba_win_estimator import daily_forecast, ensemble_gate, model_registry
from nba_win_estimator.app_inputs import request_errors
from nba_win_estimator.daily_forecast import CURRENT_OUTPUT, LearningGames
from nba_win_estimator.ensemble_gate import (
    DROP_AFTER,
    GATE_FILE,
    LOG_LOSS_LIMIT,
    TOTAL_MAE_LIMIT,
    date_bootstrap,
    evaluate,
    gate_games,
    gate_step,
    gate_verdict,
    log_losses,
    sample_end,
)
from nba_win_estimator.forecast_ledger import (
    LedgerSnapshot,
    accepted_in_time,
    read_snapshot,
    utc_text,
    write_csv,
)
from nba_win_estimator.model_registry import (
    REGISTRY_COLUMNS,
    activate_ensemble,
    active_ensemble,
    ensemble_roles,
    gate_candidate,
    load_q1_model,
    record_gate_verdict,
    register_ensemble,
    rollback_active_ensemble,
)
from nba_win_estimator.v40_model import V40Ensemble

DAY = date(2026, 12, 20)
NOW = datetime(2026, 12, 19, 12, tzinfo=UTC)
LEGACY = "v40-ensemble-20261214-0000000000000001"
FIRST = "v40-ensemble-20261218-0000000000000002"
SECOND = "v40-ensemble-20261219-0000000000000003"
PASSED = {"passed": True, "games": 300, "reasons": ["passed"]}


@pytest.fixture
def registry(tmp_path, monkeypatch):
    """A registry with one legacy ensemble (the initial Active) and a helper to register gated ones."""

    def load(path, *, expected_sha256):
        version, trained = path.read_text(encoding="utf-8").split("|")
        return SimpleNamespace(model_version=version, training_cutoff=date(2026, 12, 13),
                               trained_at_utc=datetime.fromisoformat(trained), parameters_sha256="a" * 64,
                               members=("M1", "M2", "M3", "M4"),
                               metadata={"features": ["M1", "M2", "M3", "M4"], "validation": {},
                                         "training": {"start": "2018-10-16", "end": "2026-04-12", "observations": 9000,
                                                      "start_season": 2019, "end_season": 2026}})

    monkeypatch.setattr(V40Ensemble, "load", load)
    bases = {}
    monkeypatch.setattr(model_registry, "_b0_bases", lambda folder, manifest: bases)

    def add(version, moment, *, gate=True):
        source = tmp_path / f"{version}.src"
        source.write_text(f"{version}|{moment.isoformat()}", encoding="utf-8")
        register_ensemble(tmp_path, source, reason="test", gate=gate, registered_at=moment)

    add(LEGACY, NOW - timedelta(days=5), gate=False)
    return SimpleNamespace(path=tmp_path, add=add, bases=bases)


def _manifest(path):
    return json.loads((path / "models/v32/registry.json").read_bytes())


def test_a_gated_registration_becomes_the_candidate_and_never_goes_live(registry):
    assert active_ensemble(registry.path, DAY, as_of=NOW).model_version == LEGACY
    registry.add(FIRST, NOW)
    roles = ensemble_roles(registry.path, DAY, as_of=NOW + timedelta(minutes=1))
    assert (roles.active, roles.candidate, roles.state) == (LEGACY, FIRST, "Counting")
    assert roles.statuses == {LEGACY: "Active ensemble", FIRST: "Candidate"}
    assert roles.gate_start == NOW and roles.journals_candidate
    assert active_ensemble(registry.path, DAY, as_of=NOW + timedelta(days=3)).model_version == LEGACY
    assert model_registry.load_ensemble_candidate(registry.path, DAY, as_of=NOW + timedelta(days=3)).model_version == LEGACY
    entry = _manifest(registry.path)["ensembles"][FIRST]
    assert entry["gate"] == "v1" and entry["registered_at_utc"].startswith("2026-12-19T12:00")


def test_one_candidate_at_a_time(registry):
    registry.add(FIRST, NOW)
    registry.add(SECOND, NOW + timedelta(hours=1))
    roles = ensemble_roles(registry.path, DAY, as_of=NOW + timedelta(hours=2))
    assert (roles.candidate, roles.statuses[FIRST]) == (SECOND, "Superseded")
    assert roles.gate_start == NOW + timedelta(hours=1)


def test_activation_needs_approval_a_passed_verdict_and_a_q1_model_on_the_base(registry):
    registry.add(FIRST, NOW)
    moment = NOW + timedelta(days=10)
    with pytest.raises(ValueError, match="explicit confirmation"):
        activate_ensemble(registry.path, FIRST, DAY, approved=False, reason="r", as_of=moment)
    with pytest.raises(ValueError, match="Counting"):
        activate_ensemble(registry.path, FIRST, DAY, approved=True, reason="r", as_of=moment)
    record_gate_verdict(registry.path, DAY, FIRST, PASSED, as_of=moment)
    with pytest.raises(ValueError, match="one gate verdict"):
        record_gate_verdict(registry.path, DAY, FIRST, {"passed": False}, as_of=moment)
    with pytest.raises(ValueError, match="Fit Q1 Model"):
        activate_ensemble(registry.path, FIRST, DAY, approved=True, reason="r", as_of=moment)
    registry.bases[FIRST] = ["q1-b0-20261218-0000000000000002"]
    with pytest.raises(ValueError, match="Candidate to activate"):
        activate_ensemble(registry.path, LEGACY, DAY, approved=True, reason="r", as_of=moment)
    row = activate_ensemble(registry.path, FIRST, DAY, approved=True, reason="Passed its gate", as_of=moment)
    assert (row["previous_version"], row["evidence"]["passed"]) == (LEGACY, True)
    after = ensemble_roles(registry.path, DAY, as_of=moment + timedelta(seconds=1))
    assert (after.active, after.candidate, after.active_since) == (FIRST, None, moment)
    assert after.statuses == {LEGACY: "Retired", FIRST: "Active ensemble"}
    # Before the decision the earlier Active still holds: readers resolve the role as of their time.
    assert active_ensemble(registry.path, DAY, as_of=moment - timedelta(seconds=1)).model_version == LEGACY


def test_a_failed_candidate_stops_journaling_and_cannot_be_activated(registry):
    registry.add(FIRST, NOW)
    moment = NOW + timedelta(days=10)
    record_gate_verdict(registry.path, DAY, FIRST, {"passed": False, "reasons": ["worse"]}, as_of=moment)
    registry.bases[FIRST] = ["q1"]
    roles = ensemble_roles(registry.path, DAY, as_of=moment)
    assert roles.state == "Failed" and not roles.journals_candidate
    assert gate_candidate(registry.path, DAY, as_of=moment)[0] is None
    with pytest.raises(ValueError, match="Failed"):
        activate_ensemble(registry.path, FIRST, DAY, approved=True, reason="r", as_of=moment)


def test_rollback_restores_the_previous_active_and_needs_its_q1_model_or_a_notice(registry):
    registry.add(FIRST, NOW)
    decided = NOW + timedelta(days=10)
    record_gate_verdict(registry.path, DAY, FIRST, PASSED, as_of=decided)
    registry.bases[FIRST] = ["q1-first"]
    activate_ensemble(registry.path, FIRST, DAY, approved=True, reason="r", as_of=decided)
    later = decided + timedelta(days=1)
    with pytest.raises(ValueError, match="WITHOUT Q1"):
        rollback_active_ensemble(registry.path, DAY, approved=True, reason="r", as_of=later)
    assert rollback_active_ensemble(registry.path, DAY, approved=True, reason="Back", as_of=later,
                                    without_q1=True) == LEGACY
    roles = ensemble_roles(registry.path, DAY, as_of=later)
    assert (roles.active, roles.candidate, roles.active_since) == (LEGACY, None, later)
    assert roles.statuses[FIRST] == "Retired" and not roles.can_roll_back
    with pytest.raises(ValueError, match="no previous Active"):
        rollback_active_ensemble(registry.path, DAY, approved=True, reason="r", as_of=later + timedelta(1))


def test_a_change_of_the_active_restarts_the_candidates_count(registry):
    registry.add(FIRST, NOW)
    registry.bases[LEGACY] = ["q1-legacy"]
    previous = "v40-ensemble-20261213-0000000000000000"
    registry.add(previous, NOW - timedelta(days=6), gate=False)  # An older earlier entry to roll back to.
    registry.bases[previous] = ["q1-previous"]
    change = NOW + timedelta(days=2)
    assert rollback_active_ensemble(registry.path, DAY, approved=True, reason="r", as_of=change) == previous
    roles = ensemble_roles(registry.path, DAY, as_of=change)
    assert (roles.active, roles.candidate, roles.gate_start) == (previous, FIRST, change)


def test_q1_model_is_chosen_by_base_and_never_from_another_base(tmp_path, monkeypatch):
    models = [SimpleNamespace(model_version=f"q1-b0-2026121{i}-000000000000000{i}", training_cutoff=date(2026, 12, 10),
                              trained_at_utc=NOW - timedelta(days=5 - i), bases={"ensemble": (base, "")})
              for i, base in ((1, LEGACY), (2, FIRST))]
    monkeypatch.setattr(model_registry, "_q1_entries", lambda manifest: {m.model_version: {} for m in models})
    monkeypatch.setattr(model_registry, "_read_q1", lambda folder, version, entry: next(
        m for m in models if m.model_version == version))
    monkeypatch.setattr(model_registry, "Q1_VERSION", SimpleNamespace(fullmatch=lambda version: True))
    assert load_q1_model(tmp_path, DAY, as_of=NOW).model_version == models[1].model_version  # Newest, any base.
    assert load_q1_model(tmp_path, DAY, as_of=NOW, base_version=LEGACY).model_version == models[0].model_version
    assert load_q1_model(tmp_path, DAY, as_of=NOW, base_version=SECOND) is None


def test_the_q1_registry_marks_the_b0_fitted_for_the_candidate(tmp_path, monkeypatch):
    artifact = {"training": {"from": "2023-10-24", "through": "2026-12-10"}, "games": 3000,
                "residuals": {"ensemble": {"games": 1200}}}
    models = [SimpleNamespace(model_version=f"q1-b0-2026121{i}-000000000000000{i}", training_cutoff=date(2026, 12, 10),
                              trained_at_utc=NOW - timedelta(days=5 - i), bases={"ensemble": (base, "")},
                              artifact=artifact, parameters_sha256="a" * 64)
              for i, base in ((1, LEGACY), (2, FIRST), (3, SECOND))]
    monkeypatch.setattr(model_registry, "_read_manifest", lambda folder: {})
    monkeypatch.setattr(model_registry, "_q1_entries", lambda manifest: {m.model_version: {"reason": "r"} for m in models})
    monkeypatch.setattr(model_registry, "_q1_state", lambda manifest, entries: model_registry.Q1_B0)
    monkeypatch.setattr(model_registry, "_read_q1", lambda folder, version, entry: next(
        m for m in models if m.model_version == version))
    monkeypatch.setattr(model_registry, "ensemble_roles", lambda *args, **kwargs: SimpleNamespace(
        candidate=FIRST, active=LEGACY, q1_by_base=True, unproven=frozenset()))
    monkeypatch.setattr(model_registry, "_q1_rule", lambda *args: (True, LEGACY, frozenset()))
    statuses = {row["model_version"]: row["status"] for row in model_registry.q1_registry_rows(tmp_path)}
    assert list(statuses.values()) == ["Q1 Champion", "B0 for the Candidate", "Superseded"]


# --- The gate itself ---------------------------------------------------------------------------------------------


def _days(counts):
    start = date(2027, 1, 1)
    return [start + timedelta(days=i) for i, count in enumerate(counts) for _ in range(count)]


def test_sample_ends_on_the_date_of_the_300th_game_and_covers_20_dates():
    assert sample_end(_days([10] * 29)) is None
    days = _days([10] * 31)
    assert sample_end(days) == (300, date(2027, 1, 30))
    days = _days([10] * 29 + [15, 4])  # The 300th game falls on a date with 15 games: all of them count.
    assert sample_end(days) == (305, date(2027, 1, 30))
    big = _days([20] * 25)  # 300 games after 15 dates: extended to the 20th date.
    assert sample_end(big) == (400, date(2027, 1, 20))
    assert sample_end(_days([40] * 10)) is None


def test_bootstrap_resamples_whole_dates_and_is_reproducible():
    days = _days([5] * 40)
    values = np.random.default_rng(1).normal(size=len(days))
    first = date_bootstrap(days, values)
    assert first == date_bootstrap(days, values)
    low, high = first[0]
    assert low < values.mean() < high
    constant = date_bootstrap(days, np.ones(len(days)))[0]
    assert constant == pytest.approx((1.0, 1.0))


def test_the_verdict_reads_the_upper_end_of_a_95_percent_interval():
    days, spread = _days([1] * 400), np.where(np.arange(400) % 2, 1.0, -1.0)  # A standard error of 1 / 20 = 0.05.
    low, high = date_bootstrap(days, spread)[0]
    assert (low, high) == pytest.approx((-1.96 * 0.05, 1.96 * 0.05), rel=0.06)  # The 90% bound would be 1.645 x 0.05.
    # 1.8 standard errors below the limit: a 95% interval refuses this Candidate, a 90% interval would pass it.
    level, elo, errors = np.full(400, 0.6), np.full(400, 0.9), np.full(400, 14.0)
    step = LOG_LOSS_LIMIT / 4
    worse = gate_verdict(days, level, level + LOG_LOSS_LIMIT - 1.8 * step + step * 20 * spread, elo, errors, errors)
    assert not worse["passed"] and worse["log_loss_difference"] == pytest.approx(LOG_LOSS_LIMIT - 1.8 * step)
    better = gate_verdict(days, level, level + LOG_LOSS_LIMIT - 2.2 * step + step * 20 * spread, elo, errors, errors)
    assert better["passed"]
    step = TOTAL_MAE_LIMIT / 4
    worse = gate_verdict(days, level, level, elo, errors, errors + TOTAL_MAE_LIMIT - 1.8 * step + step * 20 * spread)
    assert not worse["passed"] and "total-MAE" in worse["reasons"][0]


def test_the_verdict_waits_for_a_game_of_the_sample_without_a_result():
    start = date(2026, 12, 20)
    plan = [(start + timedelta(days=i), "final", True) for i in range(31) for _ in range(10)]
    # One game on the last date of the sample is still open, another one after it.
    last, after = start + timedelta(days=29), start + timedelta(days=30)
    begun = datetime.combine(last, datetime.min.time(), UTC) + timedelta(days=1, hours=12)
    waiting = gate_games(_snapshot([*plan, (last, "scheduled", True)]), LEGACY, FIRST, NOW, now=begun)
    counts, evidence = evaluate(waiting)
    assert evidence is None and (counts["pending_games"], counts["common_games"]) == (1, 310)
    dropped = gate_games(_snapshot([*plan, (last, "scheduled", True)]), LEGACY, FIRST, NOW, now=begun + timedelta(days=3))
    assert evaluate(dropped)[1]["games"] == 300 and evaluate(dropped)[0]["dropped_games"] == 1
    later = gate_games(_snapshot([*plan, (after, "scheduled", True)]), LEGACY, FIRST, NOW, now=begun)
    assert evaluate(later)[1]["games"] == 300  # Only games up to the last date of the sample hold it back.


def test_verdict_passes_an_equal_candidate_and_fails_each_condition():
    days = _days([10] * 30)
    rng = np.random.default_rng(3)
    active = rng.uniform(0.5, 0.8, len(days))
    elo = active + 0.02
    errors = rng.uniform(0, 20, len(days))
    passed = gate_verdict(days, active, active, elo, errors, errors)
    assert passed["passed"] and passed["reasons"] == ["passed"]
    worse = gate_verdict(days, active, active + 2 * LOG_LOSS_LIMIT, elo + 1, errors, errors)
    assert not worse["passed"] and "log-loss" in worse["reasons"][0]
    wide = gate_verdict(days, active, active, elo, errors, errors + 2 * TOTAL_MAE_LIMIT)
    assert not wide["passed"] and "total-MAE" in wide["reasons"][0]
    elo_only = gate_verdict(days, active, active, active - 0.01, errors, errors)
    assert not elo_only["passed"] and elo_only["reasons"] == [elo_only["reasons"][0]] and "Elo" in elo_only["reasons"][0]


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
@pytest.mark.parametrize("place", range(5))
def test_a_loss_that_is_not_a_finite_number_never_passes(value, place):
    days = _days([10] * 30)
    series = [np.full(300, 0.6), np.full(300, 0.55), np.full(300, 0.7), np.full(300, 14.0), np.full(300, 13.0)]
    assert gate_verdict(days, *series)["passed"]
    series[place] = np.where(np.arange(300) == 7, value, series[place])
    with np.errstate(invalid="ignore"):
        verdict = gate_verdict(days, *series)
    assert not verdict["passed"] and verdict["reasons"] != ["passed"]


@pytest.mark.parametrize(("rows", "field"), [
    ("forecasts", "p_selected_home"), ("forecasts", "p_elo"), ("forecasts", "projected_total"),
    ("candidate_forecasts", "p_selected_home"), ("candidate_forecasts", "projected_total")])
def test_a_missing_number_gives_no_verdict_and_names_the_game(registry, tmp_path, rows, field):
    registry.add(FIRST, NOW)
    start = date(2026, 12, 20)
    snapshot = _snapshot([(start + timedelta(days=i), "final", True) for i in range(31) for _ in range(10)])
    getattr(snapshot, rows)[7][field] = float("nan")
    moment = datetime(2027, 1, 25, tzinfo=UTC)
    with pytest.raises(ValueError, match=r"No verdict: the loss of 1 of 300 games is not a finite number "
                                         r"\(NYK @ BOS \(2026-12-20\)\)"):
        gate_step(registry.path, tmp_path, snapshot, DAY, now=moment)
    assert ensemble_roles(registry.path, DAY, as_of=moment).state == "Counting"  # The Candidate has no verdict.
    with pytest.raises(ValueError, match="not finite"):
        record_gate_verdict(registry.path, DAY, FIRST, {**PASSED, "log_loss_interval": [0.0, float("nan")]}, as_of=moment)


def _row(fixture, day, tipoff, issued, *, version, role="ensemble", p=0.6, total=220.0, fresh=True):
    return {"fixture_id": fixture, "game_date": day.isoformat(), "home_team_id": "BOS", "away_team_id": "NYK",
            "tipoff_utc": tipoff.isoformat(), "generated_at_utc": issued.isoformat(), "forecast_id": f"{fixture}{role}",
            "model_version": version, "variant": role, "forecast_role": role, "forecast_kind": "prospective",
            "p_selected_home": p, "p_elo": 0.55, "projected_total": total, "team_box_fresh": fresh}


def _snapshot(games, *, settled=True, start=None):
    forecasts, candidates, results, fixtures = [], [], [], []
    for index, (day, state, fresh) in enumerate(games):
        fixture, tipoff = f"g{index}", datetime(day.year, day.month, day.day, 23, tzinfo=UTC)
        issued = tipoff - timedelta(hours=3)
        forecasts.append(_row(fixture, day, tipoff, issued, version=LEGACY))
        candidates.append(_row(fixture, day, tipoff, issued, version=FIRST, role="candidate", p=0.62, fresh=fresh))
        identity = {"fixture_id": fixture, "game_date": day.isoformat(), "home_team_id": "BOS", "away_team_id": "NYK",
                    "stage": "regular", "neutral_site": False, "tipoff_utc": tipoff.isoformat()}
        fixtures.append({**identity, "fixture_state": state})
        if settled and state == "final":
            results.append({**identity, "home_score": 112 if index % 2 else 100, "away_score": 105})
    return LedgerSnapshot(forecasts, results, fixtures, [], candidate_forecasts=candidates)


def test_postponed_moved_and_late_games_are_dropped_and_counted():
    day = date(2027, 1, 5)
    snapshot = _snapshot([(day, "final", True), (day, "postponed", True), (day, "final", False),
                          (day + timedelta(days=1), "scheduled", True)])
    tip = datetime(2027, 1, 6, 23, tzinfo=UTC)
    games = gate_games(snapshot, LEGACY, FIRST, NOW, now=tip + timedelta(hours=1))
    assert [game.status for game in games] == ["common", "dropped", "stale", "pending"]
    games = gate_games(snapshot, LEGACY, FIRST, NOW, now=tip + DROP_AFTER)
    assert games[-1].status == "dropped"
    moved = replace_fixture(snapshot, "g0", game_date="2027-01-09")
    assert gate_games(moved, LEGACY, FIRST, NOW, now=tip)[0].status == "dropped"
    # Forecasts issued before the gate start never count.
    assert not gate_games(snapshot, LEGACY, FIRST, datetime(2027, 1, 7, tzinfo=UTC), now=tip)


def test_a_game_that_begins_early_counts_with_the_forecasts_made_before_it():
    day, tip = date(2027, 1, 5), datetime(2027, 1, 5, 23, tzinfo=UTC)
    snapshot = _snapshot([(day, "final", True)])
    for rows, version, role in ((snapshot.forecasts, LEGACY, "ensemble"), (snapshot.candidate_forecasts, FIRST, "candidate")):
        rows.append({**_row("g0", day, tip, tip - timedelta(minutes=10), version=version, role=role, p=0.9),
                     "forecast_id": f"late-{role}"})
    after = tip + timedelta(hours=5)
    game, = gate_games(snapshot, LEGACY, FIRST, NOW, now=after)
    assert game.status == "common" and game.active["p_selected_home"] == game.candidate["p_selected_home"] == 0.9
    snapshot.results[0]["tipoff_utc"] = (tip - timedelta(minutes=30)).isoformat()
    game, = gate_games(snapshot, LEGACY, FIRST, NOW, now=after)  # The last forecasts came 20 minutes after the start.
    assert game.status == "common" and (game.active["p_selected_home"], game.candidate["p_selected_home"]) == (0.6, 0.62)
    snapshot.results[0]["tipoff_utc"] = (tip - timedelta(hours=4)).isoformat()
    game, = gate_games(snapshot, LEGACY, FIRST, NOW, now=after)
    assert game.status == "dropped"  # No forecast was made before it began.


def test_a_forecast_repeated_by_the_first_update_after_the_start_counts():
    day, tip = date(2027, 1, 5), datetime(2027, 1, 5, 23, tzinfo=UTC)
    start = tip - timedelta(hours=2)
    snapshot = _snapshot([(day, "final", True)])
    active, candidate = snapshot.forecasts[0], snapshot.candidate_forecasts[0]
    candidate["generated_at_utc"] = (start + timedelta(minutes=30)).isoformat()
    same = {"input_sha256": "a" * 64, "schedule_revision_sha256": "b" * 64}
    active.update(same)
    candidate.update(same)
    game, = gate_games(snapshot, LEGACY, FIRST, start, now=tip + timedelta(hours=5))
    assert game.status == "common" and game.active is active
    for key in same:  # Another input or schedule entry: the Active's forecast is from before the start only.
        candidate[key] = "c" * 64
        assert not gate_games(snapshot, LEGACY, FIRST, start, now=tip + timedelta(hours=5))
        candidate[key] = same[key]
    candidate["generated_at_utc"] = active["generated_at_utc"]
    assert not gate_games(snapshot, LEGACY, FIRST, start, now=tip + timedelta(hours=5))


def replace_fixture(snapshot, fixture_id, **changes):
    fixtures = [{**row, **changes} if row["fixture_id"] == fixture_id else row for row in snapshot.fixtures]
    return LedgerSnapshot(snapshot.forecasts, snapshot.results, fixtures, [],
                          candidate_forecasts=snapshot.candidate_forecasts)


@pytest.fixture
def world(tmp_path, monkeypatch):
    return SeasonWorld(tmp_path, monkeypatch)


def _statuses(world):
    now = datetime.fromisoformat(world.clock.moment.isoformat())
    return {game.fixture_id: game.status for game in gate_games(
        world.journal, ACTIVE, CANDIDATE, datetime(2027, 1, 5, 12, tzinfo=UTC), now=now,
        ledger=world.exports / "forecast_ledger.sqlite3")}


@pytest.mark.parametrize(("arrives", "status"), [("2027-01-08", "common"), ("2027-01-09", "dropped")])
def test_a_result_that_comes_after_72_hours_does_not_bring_a_game_back(world, arrives, status):
    """The updates run at 17:00, 65 to 67 hours after the tip-off on the third day and 89 to 91 on the fourth."""
    game, *others = world.slate("2027-01-05")
    world.daily("2027-01-05")
    game.fields = {"status_state": "in_progress", "home_team_score": 90, "visitor_team_score": 88}
    for day in ("2027-01-06", "2027-01-07", "2027-01-08", "2027-01-09", "2027-01-10"):
        game.fields = {} if day >= arrives else game.fields
        world.daily(day)
        found = _statuses(world)
        assert found[f"bdl:{game.number}"] == ("pending" if day < arrives and day < "2027-01-09" else status)
        assert all(found[f"bdl:{other.number}"] == "common" for other in others)
    assert world.table("ensemble_gate.csv")[0]["dropped_games"] == str(int(status == "dropped"))


def test_a_result_in_dispute_at_72_hours_is_no_accepted_result(world):
    disputed, corrected, *_ = world.slate("2027-01-05")
    for day in ("2027-01-05", "2027-01-06"):
        world.daily(day)
    ledger, key = world.exports / "forecast_ledger.sqlite3", f"bdl:{disputed.number}"
    deadline = disputed.tip + DROP_AFTER
    # A corrected score was accepted all along; a final that was taken back at 72 hours was not.
    row = world.row(corrected)
    corrected.fields = {"home_team_score": row["home_team_score"] + 1, "home_q4": row["home_q4"] + 1}
    disputed.fields = {"status_state": "in_progress"}
    for day in ("2027-01-07", "2027-01-08", "2027-01-09"):
        disputed.fields = {} if day == "2027-01-09" else disputed.fields
        world.daily(day)
    assert key in {row["fixture_id"] for row in world.journal.results}
    now = datetime(2027, 1, 10, tzinfo=UTC)
    games = {f"bdl:{game.number}": game.tip + DROP_AFTER for game in world.slate("2027-01-05")}
    results = world.journal.results
    assert set(games) - accepted_in_time(ledger, results, games, now=now) == {key}
    for moment in (deadline, deadline - timedelta(days=2, hours=12), deadline + timedelta(days=1)):
        assert (key in accepted_in_time(ledger, results, {key: moment}, now=now)) == (
            key in {row["fixture_id"] for row in read_snapshot(ledger, now=moment).results})
    assert _statuses(world)[key] == "dropped" and _statuses(world)[f"bdl:{corrected.number}"] == "common"


def test_the_verdict_waits_for_pending_games_up_to_the_sample_date():
    start = date(2027, 1, 1)
    games = [(start + timedelta(days=i), "final", True) for i in range(30) for _ in range(10)]
    snapshot = _snapshot(games + [(start + timedelta(days=30), "final", True)] * 5)
    complete = gate_games(snapshot, LEGACY, FIRST, NOW, now=datetime(2027, 3, 1, tzinfo=UTC))
    counts, evidence = evaluate(complete)
    assert counts["common_games"] == 305 and evidence["games"] == 300 and evidence["nba_dates"] == 30
    waiting = _snapshot(games[:-1] + [(start + timedelta(days=29), "scheduled", True)])
    counts, evidence = evaluate(gate_games(waiting, LEGACY, FIRST, NOW, now=datetime(2027, 1, 31, tzinfo=UTC)))
    assert evidence is None and counts["pending_games"] == 1


def test_gate_step_is_blind_before_the_verdict_and_freezes_it(registry, tmp_path):
    registry.add(FIRST, NOW)
    registry.bases[FIRST] = ["q1"]
    start = date(2026, 12, 20)
    few = _snapshot([(start + timedelta(days=i), "final", True) for i in range(5) for _ in range(10)])
    status = gate_step(registry.path, tmp_path, few, DAY, now=datetime(2026, 12, 26, tzinfo=UTC))
    with (tmp_path / GATE_FILE).open(encoding="utf-8", newline="") as stream:
        row, = csv.DictReader(stream)
    assert (row["state"], row["verdict"], row["common_games"], row["q1_ready"]) == ("Counting", "Too early", "50", "1")
    for metric in ("log_loss_difference", "log_loss_upper", "total_mae_difference", "candidate_log_loss",
                   "elo_log_loss"):
        assert row[metric] == ""  # Blinding: no metric of the Candidate before the verdict.
    assert status["ensemble_gate_state"] == "Counting"
    enough = _snapshot([(start + timedelta(days=i), "final", True) for i in range(31) for _ in range(10)])
    moment = datetime(2027, 1, 25, tzinfo=UTC)
    status = gate_step(registry.path, tmp_path, enough, DAY, now=moment)
    verdict = _manifest(registry.path)["ensemble_gate_verdicts"][FIRST]
    assert status["ensemble_gate_verdict"] == ("Pass" if verdict["passed"] else "Fail") and verdict["games"] == 300
    gate_step(registry.path, tmp_path, few, DAY, now=moment + timedelta(days=1))  # Never recomputed.
    assert _manifest(registry.path)["ensemble_gate_verdicts"][FIRST] == verdict


def _gate_row(folder):
    with (folder / GATE_FILE).open(encoding="utf-8", newline="") as stream:
        row, = csv.DictReader(stream)
    return row


def test_the_reason_for_missing_candidate_rows_stays_until_the_next_update_with_forecasts(registry, tmp_path):
    registry.add(FIRST, NOW)
    few = _snapshot([(date(2026, 12, 20), "final", True)] * 3)
    moment = datetime(2026, 12, 22, tzinfo=UTC)

    def update(message, forecasting):
        slate = SimpleNamespace(gate_message=message)
        status = daily_forecast._gate_status(registry.path, tmp_path, few, DAY, slate, forecasting=forecasting)
        return status.get("ensemble_candidate_problem"), _gate_row(tmp_path)["reasons"]

    assert update("M5b failed.", True) == ("M5b failed.", "M5b failed.")
    assert update("", False) == (None, "M5b failed.")  # Rebuild, Manual Results, Force and Resolve issue nothing.
    assert update("Not verified.", False) == ("Not verified.", "Not verified.")
    assert update("", True) == (None, "")  # This update journaled the Candidate again.
    assert update("", False) == (None, "")
    update("M5b failed.", True)
    registry.add(SECOND, NOW + timedelta(hours=1))
    gate_step(registry.path, tmp_path, few, DAY, now=moment, problem=None)
    row = _gate_row(tmp_path)
    assert (row["candidate_model_version"], row["reasons"]) == (SECOND, "")  # Never the reason of another Candidate.


def test_the_app_can_activate_the_candidate_right_after_the_update_that_gave_the_verdict(
        registry, tmp_path, monkeypatch):
    moment = datetime(2027, 1, 25, tzinfo=UTC)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment

    monkeypatch.setattr(daily_forecast, "datetime", Clock)
    monkeypatch.setattr(model_registry, "datetime", Clock)
    registry.add(FIRST, NOW)
    output = tmp_path / CURRENT_OUTPUT
    start = date(2026, 12, 20)
    games = _snapshot([(start + timedelta(days=i), "final", True) for i in range(31) for _ in range(10)])
    for row in games.results:
        row["home_score"] = 112  # Every home win suits the Candidate best, so the gate passes.
    output.mkdir(parents=True)
    write_csv(output / "model_registry.csv", REGISTRY_COLUMNS, model_registry.registry_rows(tmp_path))
    ask = {"operation": "model", "values": {"model_id": FIRST, "reason": "The gate passed"}, "confirmation": "CONFIRM"}
    assert request_errors(tmp_path, ask)
    status = daily_forecast._gate_status(tmp_path, output, games, DAY, SimpleNamespace(gate_message=""), forecasting=True)
    assert status["ensemble_gate_verdict"] == "Pass"
    assert (status["active_ensemble"], status["gate_candidate"]) == (LEGACY, f"{FIRST} (Eligible)")
    assert request_errors(tmp_path, ask) == []


def test_log_losses_clip_certain_probabilities():
    losses = log_losses([0.0, 1.0, 0.5], [True, True, False])
    assert np.isfinite(losses).all() and losses[1] == pytest.approx(1e-6, rel=1e-3) and losses[2] == pytest.approx(
        np.log(2))


# --- The journal keeps Candidate rows away from every reader ------------------------------------------------------


def test_candidate_rows_never_reach_any_reader(tmp_path):
    from test_t2_exports import _clv_journal

    from nba_win_estimator.drift_warnings import write_drift_warnings
    from nba_win_estimator.journal_views import write_journal_views
    from nba_win_estimator.v40_daily_view import write_daily_ensemble_view
    from nba_win_estimator.v40_live import write_comparison_view
    from nba_win_estimator.v41_market import write_market_views

    ledger, load = _clv_journal(tmp_path)
    moment = datetime(2026, 12, 2, 6, tzinfo=UTC)
    plain = read_snapshot(ledger, now=moment)
    ensemble = max((row for row in plain.forecasts if row.get("variant") == "ensemble"),
                   key=lambda row: row["generated_at_utc"])
    issued = datetime.fromisoformat(ensemble["generated_at_utc"]) + timedelta(minutes=1)
    candidate = {**ensemble, "forecast_role": "candidate", "variant": "candidate", "model_version": FIRST,
                 "forecast_id": "c" * 64, "generated_at_utc": issued.isoformat(), "p_selected_home": 0.99,
                 "projected_total": 260.0, "ensemble_model_version": FIRST}
    with sqlite3.connect(ledger) as connection:
        connection.execute("INSERT INTO forecasts VALUES (?, ?, ?, ?, ?, ?)", (
            candidate["forecast_id"], candidate["fixture_id"], FIRST, candidate["generated_at_utc"],
            candidate["tipoff_utc"], json.dumps(candidate)))
    connection.close()
    mixed = read_snapshot(ledger, now=moment)
    assert mixed.forecasts == plain.forecasts and [row["forecast_id"] for row in mixed.candidate_forecasts] == ["c" * 64]
    for name, snapshot in (("plain", plain), ("mixed", mixed)):
        out = tmp_path / name
        out.mkdir()
        write_market_views(out, snapshot, now=moment, load=load)
        write_daily_ensemble_view(out, snapshot)
        write_drift_warnings(out, snapshot, ensemble["model_version"], as_of=moment)
        write_journal_views(out, snapshot, moment, [])
        write_comparison_view(out, snapshot, champion="v3", research=out / "none")
    names = sorted(path.name for path in (tmp_path / "plain").iterdir())
    assert names == sorted(path.name for path in (tmp_path / "mixed").iterdir())
    for name in names:
        assert (tmp_path / "plain" / name).read_bytes() == (tmp_path / "mixed" / name).read_bytes(), name
        assert FIRST not in (tmp_path / "mixed" / name).read_text(encoding="utf-8"), name


def test_gate_module_constants_match_the_protocol():
    assert (ensemble_gate.SAMPLE_GAMES, ensemble_gate.MINIMUM_DATES, LOG_LOSS_LIMIT, TOTAL_MAE_LIMIT) == (
        300, 20, 0.010, 0.30)
    assert (ensemble_gate.RESAMPLES, ensemble_gate.SEED, DROP_AFTER) == (2000, 2027, timedelta(hours=72))


# --- Review fixes: Q1 rule until the first decision, a pass only against its Active, minor points ----------------


OTHER = "v40-ensemble-20261210-000000000000000a"


def _q1_models(monkeypatch, specs):
    """Registered B0 models of the given bases and fit times, for load_q1_model and q1_registry_rows."""
    artifact = {"training": {"from": "2023-10-24", "through": "2026-12-10"}, "games": 3000,
                "residuals": {"ensemble": {"games": 1200}}}
    models = [SimpleNamespace(model_version=f"q1-b0-20261210-{index:016x}", training_cutoff=date(2026, 12, 10),
                              trained_at_utc=trained, bases={} if base is None else {"ensemble": (base, "")},
                              artifact=artifact, parameters_sha256="a" * 64)
              for index, (base, trained) in enumerate(specs, start=1)]
    monkeypatch.setattr(model_registry, "_q1_entries", lambda manifest: {m.model_version: {"reason": "r"} for m in models})
    monkeypatch.setattr(model_registry, "_read_q1", lambda folder, version, entry: next(
        m for m in models if m.model_version == version))
    monkeypatch.setattr(model_registry, "Q1_VERSION", SimpleNamespace(fullmatch=lambda version: True))
    return models


def _newest_any_base(path, moment):
    """The rule of the code before v4.9.0: the newest B0 whatever its base."""
    return model_registry._latest_q1(path, model_registry.Q1_VERSION, DAY, moment)


@pytest.mark.parametrize("newest_base", [OTHER, None])
def test_upgrading_keeps_the_newest_q1_model_whatever_its_base(registry, monkeypatch, newest_base):
    models = _q1_models(monkeypatch, [(LEGACY, NOW - timedelta(days=3)), (newest_base, NOW - timedelta(days=1))])
    chosen = load_q1_model(registry.path, DAY, as_of=NOW)
    assert chosen is models[1] and chosen is _newest_any_base(registry.path, NOW)  # Q1 forecasts do not change.
    assert model_registry.active_q1_base(registry.path, DAY, as_of=NOW) is None
    rows = {row["model_version"]: row["status"] for row in model_registry.q1_registry_rows(registry.path)}
    assert rows[models[1].model_version] == "Q1 Champion"


@pytest.mark.parametrize("offset", [timedelta(seconds=-1), timedelta(0), timedelta(hours=1)])
def test_a_candidate_q1_model_is_never_used_before_its_activation(registry, monkeypatch, offset):
    registry.add(FIRST, NOW)
    fitted = NOW + timedelta(days=9)
    decided = NOW + timedelta(days=10)
    record_gate_verdict(registry.path, DAY, FIRST, PASSED, as_of=fitted - timedelta(hours=2))
    # One run of 16 with an Eligible Candidate fits both bases; the Candidate's B0 is one second earlier.
    active_b0, candidate_b0 = _q1_models(monkeypatch, [(LEGACY, fitted), (FIRST, fitted + offset)])
    registry.bases[FIRST] = [candidate_b0.model_version]
    for moment in (fitted + timedelta(hours=2), decided - timedelta(seconds=1)):
        assert load_q1_model(registry.path, DAY, as_of=moment) is active_b0
    rows = {row["model_version"]: row["status"] for row in model_registry.q1_registry_rows(registry.path)}
    assert (rows[active_b0.model_version], rows[candidate_b0.model_version]) == ("Q1 Champion", "B0 for the Candidate")
    activate_ensemble(registry.path, FIRST, DAY, approved=True, reason="Passed", as_of=decided)
    assert load_q1_model(registry.path, DAY, as_of=decided + timedelta(seconds=1)) is candidate_b0
    assert load_q1_model(registry.path, DAY, as_of=decided - timedelta(seconds=1)) is active_b0


def test_a_rollback_under_the_protocol_switches_q1_to_the_base_rule(registry, monkeypatch):
    registry.add(OTHER, NOW - timedelta(days=9), gate=False)
    on_legacy, on_other = _q1_models(monkeypatch, [(LEGACY, NOW - timedelta(days=4)), (OTHER, NOW - timedelta(days=8))])
    registry.bases.update({OTHER: [on_other.model_version]})
    assert load_q1_model(registry.path, DAY, as_of=NOW) is on_legacy
    moment = NOW + timedelta(hours=1)
    assert rollback_active_ensemble(registry.path, DAY, approved=True, reason="Back", as_of=moment) == OTHER
    assert _manifest(registry.path)["ensemble_rollbacks"][-1]["gate"] == "v1"
    assert load_q1_model(registry.path, DAY, as_of=moment) is on_other  # Now by the base of the restored Active.
    assert ensemble_roles(registry.path, DAY, as_of=moment).statuses[LEGACY] == "Rejected"


def test_two_q1_fits_of_one_run_have_an_unambiguous_order(tmp_path, monkeypatch):
    from nba_win_estimator import (
        q1_experiment,
        q1_operational,
        training_games,
        v40_model,
    )

    frozen = SimpleNamespace(elo_config="E0", parameters_sha256="f" * 64)
    row = SimpleNamespace(game=SimpleNamespace(game_id="g1", game_date=date(2026, 12, 10), season_end_year=2027))
    inputs = SimpleNamespace(rows=[row], labels={"g1": None}, frozen=frozen, history=[], audit={
        "history": {}, "q1_labels": {}, "player_box_snapshots": {}})
    active = SimpleNamespace(model_version=LEGACY, parameters_sha256="1" * 64, elo_config="E0")
    candidate = SimpleNamespace(model_version=FIRST, parameters_sha256="2" * 64, elo_config="E0")
    fits = []
    monkeypatch.setattr(q1_experiment, "prepare", lambda *args, **kwargs: inputs)
    monkeypatch.setattr(q1_experiment, "recorded_replay", lambda *args: {"identical": True})
    monkeypatch.setattr(training_games, "results_of_training", lambda *args: training_games.TrainedResults([]))
    given = []
    monkeypatch.setattr(q1_experiment, "v4_points", lambda ensemble, rows, history=None: (
        given.append(history), np.zeros((len(rows), 2)))[1])
    monkeypatch.setattr(q1_experiment, "v3_points", lambda frozen, rows: np.zeros((len(rows), 2)))
    monkeypatch.setattr(v40_model, "eligible", lambda row: True)
    monkeypatch.setattr(v40_model, "advanced_ready", lambda row: True)
    monkeypatch.setattr(model_registry, "active_ensemble", lambda *args, **kwargs: active)
    monkeypatch.setattr(model_registry, "gate_candidate", lambda *args, **kwargs: (
        candidate, SimpleNamespace(state="Eligible", can_activate=True)))
    monkeypatch.setattr(model_registry, "load_models", lambda *args, **kwargs: SimpleNamespace(champion=SimpleNamespace(
        model_version="v3", parameters_sha256="3" * 64, training_cutoff=date(2022, 4, 10))))
    monkeypatch.setattr(q1_operational, "_champion_points", lambda *args: np.zeros((1, 2)))
    monkeypatch.setattr(q1_operational, "league_share", lambda *args: {"share": 0.25})
    monkeypatch.setattr(q1_operational, "artifact_bytes", lambda artifact: b"{}")

    def fit(rows, labels, *, sources, trained_at, **kwargs):
        fits.append((sources[0].base_version, trained_at))
        return {"offsets": {"values": {}}, "residuals": {}, "skipped_sources": []}

    monkeypatch.setattr(q1_operational, "fit_q1_model", fit)
    monkeypatch.setattr(model_registry, "register_q1_model", lambda data_dir, payload, *, reason: SimpleNamespace(
        model_version=f"q1-{len(fits)}", parameters_sha256="4" * 64))
    moment = datetime(2026, 12, 20, 15, tzinfo=UTC)
    result = q1_operational.fit_from_data(tmp_path, download=False, now=moment)
    assert fits == [(LEGACY, moment), (FIRST, moment - timedelta(seconds=1))]
    assert result["candidate_fit"]["model_version"] == "q1-2"
    # M5b replays every finished game, so the replay of both ensembles gets all of them and not only the rows.
    assert len(given) == 2 and all(history is inputs.history for history in given)


def test_a_pass_counts_only_against_the_active_it_was_measured_against(registry, tmp_path):
    from nba_win_estimator.model_registry import PASS_NO_LONGER_VALID

    registry.add(OTHER, NOW - timedelta(days=9), gate=False)
    registry.bases.update({OTHER: ["q1-other"], FIRST: ["q1-first"]})
    registry.add(FIRST, NOW)
    passed = NOW + timedelta(days=10)
    days = _days([10] * 30)
    losses = np.full(300, 0.6)
    evidence = gate_verdict(days, losses, losses, losses + 0.1, np.full(300, 14.0), np.full(300, 14.0))
    assert evidence["passed"]
    verdict = record_gate_verdict(registry.path, DAY, FIRST, evidence, as_of=passed)
    assert verdict["active_model_version"] == LEGACY
    assert ensemble_roles(registry.path, DAY, as_of=passed).state == "Eligible"
    changed = passed + timedelta(hours=1)
    rollback_active_ensemble(registry.path, DAY, approved=True, reason="Back", as_of=changed)
    roles = ensemble_roles(registry.path, DAY, as_of=changed)
    assert (roles.active, roles.state, roles.statuses[FIRST]) == (OTHER, "No longer valid", "No longer valid")
    assert not roles.journals_candidate and gate_candidate(registry.path, DAY, as_of=changed)[0] is None
    with pytest.raises(ValueError, match="Pass no longer valid"):
        activate_ensemble(registry.path, FIRST, DAY, approved=True, reason="r", as_of=changed)
    gate_step(registry.path, tmp_path, _snapshot([]), DAY,
              now=changed)
    with (tmp_path / GATE_FILE).open(encoding="utf-8", newline="") as stream:
        row, = csv.DictReader(stream)
    assert (row["state"], row["verdict"], row["reasons"]) == ("No longer valid", "Pass no longer valid",
                                                              PASS_NO_LONGER_VALID)


def test_a_failed_candidate_is_never_reopened(registry):
    registry.add(OTHER, NOW - timedelta(days=9), gate=False)
    registry.bases[OTHER] = ["q1-other"]
    registry.add(FIRST, NOW)
    failed = NOW + timedelta(days=10)
    record_gate_verdict(registry.path, DAY, FIRST, {"passed": False, "reasons": ["worse"]}, as_of=failed)
    rollback_active_ensemble(registry.path, DAY, approved=True, reason="Back", as_of=failed + timedelta(hours=1))
    assert ensemble_roles(registry.path, DAY, as_of=failed + timedelta(hours=2)).state == "Failed"


def test_a_verdict_measured_against_another_active_is_refused(registry):
    registry.add(FIRST, NOW)
    with pytest.raises(ValueError, match="another Active"):
        record_gate_verdict(registry.path, DAY, FIRST, {**PASSED, "active_model_version": OTHER},
                            as_of=NOW + timedelta(days=10))


def test_the_research_journal_check_skips_candidate_rows(tmp_path, monkeypatch):
    from nba_win_estimator import q1_experiment
    from nba_win_estimator.forecast_ledger import record_update

    folder = tmp_path / "exports" / "current"
    folder.mkdir(parents=True)
    ledger = folder / "forecast_ledger.sqlite3"
    issued = datetime(2026, 12, 19, 18, tzinfo=UTC)
    row = {"fixture_id": "bdl:1", "season_end_year": 2027, "game_date": "2026-12-20", "home_team_id": "BOS",
           "away_team_id": "NYK", "tipoff_utc": "2026-12-21T00:30:00Z", "forecast_role": "candidate",
           "variant": "candidate", "model_version": FIRST, "generated_at_utc": "2026-12-19T18:00:00.000000+00:00",
           "forecast_id": "c" * 64, "forecast_kind": "prospective"}
    record_update(ledger, provenance={}, forecasts=[], observations=(), generated_at=issued, model="v3", season=2027,
                  shadow_forecasts=[row])

    def never(*args):
        raise AssertionError("a Candidate row was read as an ensemble forecast")

    monkeypatch.setattr(q1_experiment, "ensemble_versions", lambda data_dir: (FIRST,))
    monkeypatch.setattr(q1_experiment, "load_ensemble_version", never)
    assert q1_experiment.journal_check(tmp_path, SimpleNamespace(rows=[])) == {}


def test_training_backtests_use_only_games_before_the_training_date_and_are_written_once(tmp_path, monkeypatch):
    from nba_win_estimator import v40_data, v40_experiment, v40_features, v40_workflow

    day = date(2026, 12, 20)
    games = [SimpleNamespace(game_date=day - timedelta(days=1), season_end_year=2027),
             SimpleNamespace(game_date=day, season_end_year=2027),
             SimpleNamespace(game_date=day + timedelta(days=1), season_end_year=2027)]
    seen, written = {}, []
    monkeypatch.setattr(v40_workflow, "learning_games", lambda data_dir: LearningGames(games, [], [], {}))
    monkeypatch.setattr(v40_workflow, "load_frozen_model", lambda data_dir: SimpleNamespace(elo_config="E0"))
    monkeypatch.setattr(v40_workflow, "ensemble_protocol", lambda data_dir: "v40-fixed")
    monkeypatch.setattr(v40_data, "download_releases", lambda *args, **kwargs: None)
    monkeypatch.setattr(v40_data, "load_advanced", lambda data_dir, history: SimpleNamespace(
        games={"g": 1}, summary={"snapshots": {}, "seasons": {}}))
    monkeypatch.setattr(v40_features, "build_matrix", lambda history, labels, config: seen.setdefault("history", history))
    monkeypatch.setattr(v40_experiment, "fit_run", lambda *args, **kwargs: seen.update(kwargs))
    monkeypatch.setattr(v40_workflow, "check_closed_games", lambda history: ["a corrected game"])
    monkeypatch.setattr(v40_workflow, "register_run", lambda data_dir, run, *, reason: written.append(reason) or
                        SimpleNamespace(model_version=FIRST, members=seen["members"]))
    monkeypatch.setattr(v40_workflow, "write_total_calibration_view", lambda *args: None)
    assert "(5 members: M1–M4 and M5b)" in v40_workflow.train_ensemble(tmp_path, day)
    assert seen["provenance"]["corrected_closed_games"] == ["a corrected game"]
    assert [game.game_date for game in seen["history"]] == [day - timedelta(days=1)]
    assert len(written) == 1
    assert "(4 members: M1–M4)" in v40_workflow.train_ensemble(tmp_path, day, recipe="four", reason="A new season")
    assert written == ["v40-fixed shadow candidate", "A new season"]  # A typed reason reaches the registry.
    assert "corrected_closed_games" not in seen["provenance"]
    with pytest.raises(ValueError, match="recipe"):
        v40_workflow.train_ensemble(tmp_path, day, recipe="six")
    assert len(written) == 2
    # The training-run comparison and PIT files are written by register_run only, which training alone calls.
    source = (Path(v40_workflow.__file__).parent).glob("*.py")
    writers = [path.name for path in source if "register_run(" in path.read_text(encoding="utf-8")]
    assert writers == ["v40_workflow.py"]


def test_with_no_active_ensemble_after_a_protocol_decision_no_q1_model_is_in_force(registry, monkeypatch):
    on_legacy, = _q1_models(monkeypatch, [(LEGACY, NOW - timedelta(days=3))])
    assert load_q1_model(registry.path, DAY, as_of=NOW) is on_legacy
    moment = NOW + timedelta(hours=1)
    assert rollback_active_ensemble(registry.path, DAY, approved=True, reason="Back", as_of=moment) is None
    assert load_q1_model(registry.path, DAY, as_of=moment) is None  # Not the B0 of the rolled-back ensemble.
    statuses = [row["status"] for row in model_registry.q1_registry_rows(registry.path)]
    assert "Q1 Champion" not in statuses


def test_a_pass_without_its_active_on_record_is_not_valid(registry):
    registry.add(FIRST, NOW)
    registry.bases[FIRST] = ["q1-first"]
    folder = registry.path / model_registry.REGISTRY_DIR
    manifest = _manifest(registry.path)
    passed = NOW + timedelta(days=10)
    manifest["ensemble_gate_verdicts"] = {FIRST: {"passed": True, "evaluated_at_utc": utc_text(passed)}}
    model_registry._write_manifest(folder, manifest)
    assert ensemble_roles(registry.path, DAY, as_of=passed).state == "No longer valid"
    with pytest.raises(ValueError, match="Pass no longer valid"):
        activate_ensemble(registry.path, FIRST, DAY, approved=True, reason="r", as_of=passed)
    manifest["ensemble_decisions"] = [{"action": "activate", "previous_version": LEGACY, "model_version": FIRST,
                                       "reason": "r", "decided_at_utc": utc_text(passed),
                                       "evidence": {"passed": True}}]
    model_registry._write_manifest(folder, manifest)
    with pytest.raises(ValueError, match="another Active"):
        ensemble_roles(registry.path, DAY, as_of=passed)


def test_an_unreadable_q1_rule_marks_no_b0_in_force(registry, monkeypatch):
    _q1_models(monkeypatch, [(LEGACY, NOW - timedelta(days=3))])

    def unreadable(*args):
        raise ValueError("unreadable")

    monkeypatch.setattr(model_registry, "_q1_rule", unreadable)
    statuses = [row["status"] for row in model_registry.q1_registry_rows(registry.path)]
    assert "Q1 Champion" not in statuses


# --- The first ensemble of an installation (v5.11.0) ---------------------------------------------------------------


@pytest.fixture
def new_registry(registry):
    """The same helpers on a registry in which no ensemble was registered yet."""
    path = registry.path / "models/v32/registry.json"
    manifest = json.loads(path.read_bytes())
    manifest["ensembles"] = {}
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return registry


def test_the_first_ensemble_of_an_installation_becomes_active_after_a_confirmation(new_registry):
    registry = new_registry
    registry.add(FIRST, NOW)
    moment = NOW + timedelta(hours=1)
    roles = ensemble_roles(registry.path, DAY, as_of=moment)
    assert (roles.active, roles.candidate, roles.state) == (None, FIRST, "First ensemble")
    assert roles.journals_candidate and roles.can_activate
    with pytest.raises(ValueError, match="explicit confirmation"):
        activate_ensemble(registry.path, FIRST, DAY, approved=False, reason="r", as_of=moment)
    with pytest.raises(ValueError, match="Fit Q1 Model"):
        activate_ensemble(registry.path, FIRST, DAY, approved=True, reason="r", as_of=moment)
    registry.bases[FIRST] = ["q1"]
    row = activate_ensemble(registry.path, FIRST, DAY, approved=True, reason="The first one", as_of=moment)
    assert row["evidence"]["exception"] == "first-ensemble-v1" and row["evidence"]["games"] == 0
    after = ensemble_roles(registry.path, DAY, as_of=moment + timedelta(seconds=1))
    assert (after.active, after.candidate, after.q1_by_base) == (FIRST, None, True)
    # It had no gate, so the one verdict of the season is still there, and the next ensemble has to pass the gate.
    assert model_registry.season_candidates(registry.path, 2027, as_of=moment + timedelta(days=1)) == []
    registry.add(SECOND, moment + timedelta(days=1))
    later = moment + timedelta(days=2)
    registry.bases[SECOND] = ["q1"]
    assert ensemble_roles(registry.path, DAY, as_of=later).state == "Counting"
    with pytest.raises(ValueError, match="Counting"):
        activate_ensemble(registry.path, SECOND, DAY, approved=True, reason="r", as_of=later)


def test_the_exception_never_returns_after_a_rollback(new_registry):
    registry = new_registry
    registry.add(FIRST, NOW)
    registry.bases.update({FIRST: ["q1"], SECOND: ["q1"]})
    activate_ensemble(registry.path, FIRST, DAY, approved=True, reason="r", as_of=NOW + timedelta(hours=1))
    assert rollback_active_ensemble(registry.path, DAY, approved=True, reason="r", as_of=NOW + timedelta(hours=2)) is None
    registry.add(SECOND, NOW + timedelta(hours=3))
    roles = ensemble_roles(registry.path, DAY, as_of=NOW + timedelta(hours=4))
    assert (roles.active, roles.state) == (None, "Counting")
    with pytest.raises(ValueError, match="Counting"):
        activate_ensemble(registry.path, SECOND, DAY, approved=True, reason="r", as_of=NOW + timedelta(hours=4))


def test_the_exception_never_applies_beside_an_earlier_ensemble(registry):
    registry.add(FIRST, NOW)
    registry.bases[FIRST] = ["q1"]
    # Also not when the earlier one was rolled back: it was Active once.
    rollback_active_ensemble(registry.path, DAY, approved=True, reason="r", as_of=NOW + timedelta(hours=1))
    roles = ensemble_roles(registry.path, DAY, as_of=NOW + timedelta(hours=2))
    assert (roles.active, roles.state) == (None, "Counting")
    with pytest.raises(ValueError, match="Counting"):
        activate_ensemble(registry.path, FIRST, DAY, approved=True, reason="r", as_of=NOW + timedelta(hours=2))
    path = registry.path / "models/v32/registry.json"
    manifest = json.loads(path.read_bytes())
    manifest["ensemble_decisions"] = [{
        "action": "activate", "previous_version": None, "model_version": FIRST, "reason": "r",
        "decided_at_utc": utc_text(NOW + timedelta(hours=3)), "evidence": dict(model_registry.FIRST_EVIDENCE)}]
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="another one was Active"):
        ensemble_roles(registry.path, DAY, as_of=NOW + timedelta(hours=4))


def test_operation_8_offers_the_first_ensemble(tmp_path):
    output = tmp_path / CURRENT_OUTPUT
    output.mkdir(parents=True)
    write_csv(output / "model_registry.csv", REGISTRY_COLUMNS,
              [{"model_version": FIRST, "status": "First ensemble", "is_active": 0}])
    request = {"operation": "model", "values": {"model_id": FIRST, "reason": "The first one"}, "confirmation": "CONFIRM"}
    assert request_errors(tmp_path, request) == []
    assert request_errors(tmp_path, {**request, "confirmation": "yes"}) == ["Type CONFIRM to confirm"]
