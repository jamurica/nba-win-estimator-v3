from datetime import UTC, date, datetime, timedelta

import pytest

from nba_win_estimator import model_registry
from nba_win_estimator.current_model import FrozenV3Model
from nba_win_estimator.data import Game
from nba_win_estimator.features import Fixture, build_fixture_features
from nba_win_estimator.forecast_ledger import utc_text
from nba_win_estimator.model_registry import (
    PROMOTION_GATE_COLUMNS,
    REGISTRY_DIR,
    activate_model,
    load_models,
    model_input_audit,
    promotion_gate_rows,
    registry_rows,
    reject_model,
    rollback_model,
    train_challenger,
)

CUTOFF = date(2026, 12, 1)
TRAINED = datetime(2026, 12, 2, 19, tzinfo=UTC)


def _history():
    return [
        Game(f"{year}-{offset}", year, date(year - 1, 11, 1) + timedelta(days=offset),
             "BOS" if offset % 2 == 0 else "PHI", "PHI" if offset % 2 == 0 else "BOS",
             101 + (offset * 13 + year) % 27, 98 + (offset * 7) % 31)
        for year in (2025, 2026, 2027) for offset in range(24)
        if 101 + (offset * 13 + year) % 27 != 98 + (offset * 7) % 31
    ]


@pytest.fixture
def candidate(tmp_path):
    artifact = train_challenger(
        tmp_path, _history(), training_cutoff=CUTOFF, start_season=2025, end_season=2027,
        window_seasons=2, trained_at=TRAINED, provenance={"snapshot": "demo-synthetic"},
    )
    return artifact, FrozenV3Model.from_parameters(artifact["parameters"])


def test_candidate_reloads_with_exact_parameters_and_maintains_original_champion(tmp_path, candidate):
    artifact, benchmark = candidate
    selection = load_models(tmp_path, benchmark)
    assert selection.champion is benchmark
    assert selection.last_training_cutoff == CUTOFF
    model, = selection.challengers
    assert model.model_version == artifact["model_version"]
    assert model.parameters_sha256 == artifact["parameters_sha256"]
    assert artifact["training"]["start_season"] == 2026
    assert artifact["training"]["end_season"] == 2027
    validation = artifact["validation"]
    assert validation["training_end"] < validation["validation_start"]
    assert [row["status"] for row in registry_rows(tmp_path)] == ["Benchmark", "Candidate"]

    fixture = Fixture("scheduled", 2027, date(2026, 12, 5), "BOS", "PHI")
    rows = build_fixture_features(_history(), [fixture])
    assert model.predict_many(rows) == benchmark.predict_many(rows)
    predictors = model.predict_many(rows)[0].predictors
    audit = model_input_audit(model, {**predictors, "rest_diff": 0.0, "elo_diff": None})
    assert "elo_diff" in audit["missing_predictors"]
    assert audit["imputed_predictors"]["elo_diff"] == artifact["parameters"]["ridge_margin"]["medians"][0]
    assert audit["model_input_values"]["rest_diff"] == 0
    with pytest.raises(ValueError, match="training cutoff"):
        model.predict_many(build_fixture_features(_history(), [
            Fixture("at-cutoff", 2027, CUTOFF, "BOS", "PHI")
        ]))
    assert load_models(tmp_path, benchmark, slate_date=CUTOFF).challengers == ()


def test_train_order_and_future_games_do_not_change_artifact(tmp_path, candidate):
    original, _ = candidate
    games = [*_history(), Game("future", 2027, CUTOFF + timedelta(days=1), "BOS", "PHI", 999, 112)]
    replay = train_challenger(
        tmp_path, reversed(games), training_cutoff=CUTOFF, start_season=2025, end_season=2027,
        window_seasons=2, trained_at=TRAINED, provenance={"snapshot": "demo-synthetic"},
    )
    assert replay == original
    assert len(registry_rows(tmp_path)) == 2
    with pytest.raises(ValueError, match="Only verified E0"):
        train_challenger(tmp_path, games, training_cutoff=CUTOFF, elo_variant="E3", trained_at=TRAINED)


def test_tampered_artifact_never_replaces_champion_or_loads_as_shadow(tmp_path, candidate):
    artifact, benchmark = candidate
    path = tmp_path / REGISTRY_DIR / "artifacts" / f"{artifact['model_version']}.json"
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="Artifact checksum mismatch"):
        load_models(tmp_path, benchmark)


def _prospective_data(version):
    results, forecasts = [], []
    for index in range(100):
        tip = TRAINED + timedelta(days=index + 1)
        home, away = (110, 100) if index % 2 == 0 else (91, 100)
        fixture = {
            "fixture_id": f"settled-{index}", "game_date": (tip - timedelta(hours=5)).date().isoformat(),
            "home_team_id": "BOS", "away_team_id": "PHI", "tipoff_utc": utc_text(tip),
        }
        results.append({
            **fixture, "observed_at_utc": utc_text(tip + timedelta(hours=3)),
            "home_score": home, "away_score": away,
        })
        for model, p in (("v3", 0.53), (version, 0.99 if home > away else 0.01)):
            forecasts.append({
                **fixture, "forecast_id": f"{fixture['fixture_id']}-{model}",
                "model_version": model, "generated_at_utc": utc_text(tip - timedelta(hours=2)),
                "p_selected_home": p, "p_elo": 0.54, "projected_margin": home - away + 1,
                "projected_total": home + away + 1,
            })
    return forecasts, results


def test_activation_requires_user_approval_and_paired_evidence_and_supports_rollback(tmp_path, candidate):
    artifact, benchmark = candidate
    version = artifact["model_version"]
    now = TRAINED + timedelta(days=101)
    forecasts, results = _prospective_data(version)
    with pytest.raises(ValueError, match="explicit user approval"):
        activate_model(tmp_path, version, forecasts=forecasts, results=results, approved=False,
                       reason="Synthetic test", as_of=now)
    with pytest.raises(ValueError, match="100 common"):
        activate_model(tmp_path, version, forecasts=forecasts, results=results[:-1], approved=True,
                       reason="Synthetic test", as_of=now)
    assert load_models(tmp_path, benchmark).champion is benchmark

    decision = activate_model(tmp_path, version, forecasts=forecasts, results=results, approved=True,
                              reason="Synthetic test", as_of=now)
    assert decision["evidence"]["paired_games"] == 100
    current = load_models(tmp_path, benchmark)
    assert current.champion.model_version == version
    assert current.challengers == (benchmark,)
    assert registry_rows(tmp_path)[1]["status"] == "Active"
    restored = rollback_model(tmp_path, approved=True, reason="Synthetic rollback", as_of=now + timedelta(seconds=1))
    assert restored["model_version"] == "v3"
    assert load_models(tmp_path, benchmark).champion is benchmark
    # A second rollback never brings the removed model back: there is nothing before the first activation.
    with pytest.raises(ValueError, match="No previous approved champion"):
        rollback_model(tmp_path, approved=True, reason="Once more", as_of=now + timedelta(seconds=2))
    assert load_models(tmp_path, benchmark).champion is benchmark


def test_a_second_rollback_of_the_champion_goes_one_activation_further_back():
    rows = [{"action": action, "previous_champion": before, "model_version": after} for action, before, after in (
        ("activate", "v3", "A"), ("activate", "A", "B"), ("rollback", "B", "A"))]
    assert model_registry._before_activation(rows[:2], start="v3") == "A"
    assert model_registry._before_activation(rows, start="v3") == "v3"


def test_rejected_candidate_is_kept_for_audit_and_removed_from_shadow_selection(tmp_path, candidate):
    artifact, benchmark = candidate
    version = artifact["model_version"]
    reject_model(tmp_path, version, reason="Synthetic rejection", as_of=TRAINED)
    assert load_models(tmp_path, benchmark).challengers == ()
    assert registry_rows(tmp_path)[1]["status"] == "Rejected"
    with pytest.raises(ValueError, match="eligible candidate"):
        activate_model(tmp_path, version, forecasts=[], results=[], approved=True, reason="Synthetic reject")


def test_promotion_gate_export_reports_the_activation_evidence_without_applying_it(tmp_path, candidate):
    artifact, benchmark = candidate
    version = artifact["model_version"]
    now = TRAINED + timedelta(days=101)
    forecasts, results = _prospective_data(version)
    row, = promotion_gate_rows(tmp_path, forecasts=forecasts, results=results, as_of=now)
    assert set(row) <= set(PROMOTION_GATE_COLUMNS)
    assert (row["model_version"], row["champion_version"], row["paired_games"]) == (version, "v3", 100)
    assert row["passed"] == 1 and row["reasons"] == "" and row["minimum_games"] == 100
    assert row["candidate_log_loss"] < row["champion_log_loss"] and row["elo_log_loss"] is not None
    short, = promotion_gate_rows(tmp_path, forecasts=forecasts, results=results[:-1], as_of=now)
    assert short["passed"] == 0 and "100 common" in short["reasons"]
    # Reporting the gate never changes the active model; an activated or rejected model has no gate row.
    assert load_models(tmp_path, benchmark).champion is benchmark
    activate_model(tmp_path, version, forecasts=forecasts, results=results, approved=True,
                   reason="Synthetic test", as_of=now)
    assert promotion_gate_rows(tmp_path, forecasts=forecasts, results=results, as_of=now) == []