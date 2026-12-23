"""The ensemble gate protocol: roles, decisions, Q1 pairing by base, the gate sample and the frozen verdict."""

import csv
import json
import sqlite3
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest

from nba_win_estimator import ensemble_gate, model_registry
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
from nba_win_estimator.forecast_ledger import LedgerSnapshot, read_snapshot
from nba_win_estimator.model_registry import (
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
                               trained_at_utc=datetime.fromisoformat(trained))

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
    monkeypatch.setattr(model_registry, "active_q1_base", lambda *args, **kwargs: LEGACY)
    monkeypatch.setattr(model_registry, "ensemble_roles", lambda *args, **kwargs: SimpleNamespace(candidate=FIRST))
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


def replace_fixture(snapshot, fixture_id, **changes):
    fixtures = [{**row, **changes} if row["fixture_id"] == fixture_id else row for row in snapshot.fixtures]
    return LedgerSnapshot(snapshot.forecasts, snapshot.results, fixtures, [],
                          candidate_forecasts=snapshot.candidate_forecasts)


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
