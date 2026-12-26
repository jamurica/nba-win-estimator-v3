import csv
import json
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from nba_win_estimator.current_data import FINAL, SCHEDULED, GameObservation
from nba_win_estimator.features import FeatureRow, Fixture
from nba_win_estimator.forecast_ledger import (
    forecast_envelope,
    read_snapshot,
    record_update,
    settle_results,
)
from nba_win_estimator.members import BASE_MEMBERS
from nba_win_estimator.model_registry import (
    activate_model,
    load_ensemble_candidate,
    register_ensemble,
    rollback_ensemble,
)
from nba_win_estimator.v40_live import (
    COMPARISON_FILE,
    SLATE_FILE,
    EnsembleSlate,
    issue_candidate_rows,
    issue_shadow_rows,
    write_comparison_view,
    write_slate_view,
)
from nba_win_estimator.v40_model import V40Ensemble, V40Forecast, V40Prediction

DAY = date(2026, 12, 3)
TIP = datetime(2026, 12, 4, 1, tzinfo=UTC)
ISSUED = TIP - timedelta(hours=2)
VERSION = "v40-ensemble-20250413-0000000000000001"
VARIANTS = (*BASE_MEMBERS, "ensemble")


def _slate():
    fixture = Fixture("bdl:10", 2027, DAY, "BOS", "NYK")
    observation = GameObservation(fixture, SCHEDULED, TIP, ISSUED - timedelta(minutes=1), "a" * 64)
    candidate = SimpleNamespace(model_version=VERSION, parameters_sha256="b" * 64, members=BASE_MEMBERS)
    row = FeatureRow(fixture, {"home_elo": 1550, "away_elo": 1500, "elo_diff": 50}, 0.6)
    prediction = V40Prediction(116.0, 110.0, 0.6, {"home_points": {"80": (99.0, 127.0)}},
                               {"raw": None}, {"raw": 2.5})
    weights = {target: dict.fromkeys(VARIANTS[:-1], 0.25) for target in ("margin", "total")}
    value = V40Forecast(dict.fromkeys(VARIANTS, prediction), {}, weights, "equal")
    slate = EnsembleSlate(candidate, advanced_date=DAY - timedelta(days=1), forecasts={fixture.game_id: (row, value)})
    champion = {**forecast_envelope(observation, role="champion", version="v3", parameters_sha256="c" * 64,
                                    input_sha256="d" * 64, issued_at=ISSUED), "p_selected_home": 0.55,
                "p_elo": 0.6, "projected_home_points": 115, "projected_away_points": 112,
                "projected_margin": 3, "projected_total": 227}
    return observation, slate, champion


def _read(path):
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def test_ensemble_shadows_share_the_journal_and_compare_only_settled_common_games(tmp_path):
    observation, slate, champion = _slate()
    journal = tmp_path / "forecast_ledger.sqlite3"
    shadows = issue_shadow_rows(slate, [observation], issued_at=ISSUED, input_hash="d" * 64)
    settle_results(journal, observations=[observation], now=ISSUED)
    primary, _, _ = record_update(journal, provenance={}, forecasts=[champion], observations=(),
                                  generated_at=ISSUED, model="v3", season=2027, shadow_forecasts=shadows)
    before = read_snapshot(journal, now=ISSUED)
    write_slate_view(tmp_path, DAY, slate=slate, state="ready", message="", champion_rows=primary, shadows=shadows,
                     journal=before)
    display = {row["variant"]: row for row in _read(tmp_path / SLATE_FILE)[1:]}
    assert display["Champion"]["state"] == "Production"
    assert display["M3"]["margin_weight"] == "0.25"
    assert display["ensemble"]["home_points_80_high"] == "127.0"
    assert all(row["generated_at_utc"] < row["tipoff_utc"] for row in before.forecasts)
    assert issue_shadow_rows(slate, [observation], issued_at=TIP, input_hash="d" * 64) == []

    write_comparison_view(tmp_path, before, champion="v3", research=tmp_path / "absent.csv")
    assert all(row["games"] == "0" and row["mae_home_points"] == "" for row in _read(tmp_path / COMPARISON_FILE))
    final = GameObservation(observation.fixture, FINAL, TIP, TIP + timedelta(hours=3), "e" * 64, 120, 110)
    settle_results(journal, observations=[final], now=final.observed_at)
    settled = read_snapshot(journal, now=final.observed_at)
    assert before.forecasts == settled.forecasts
    assert len(settled.forecasts) == 6
    write_comparison_view(tmp_path, settled, champion="v3", research=tmp_path / "absent.csv")
    rows = {row["variant"]: row for row in _read(tmp_path / COMPARISON_FILE)}
    assert all(row["games"] == "1" for row in rows.values())
    assert float(rows["ensemble"]["mae_home_points"]) == 4
    assert float(rows["ensemble"]["coverage_home_points_80"]) == 1
    assert rows["Champion"]["coverage_home_points_80"] == ""
    assert rows["Elo"]["mae_home_points"] == "" and rows["Elo"]["model_version"] == "E0"
    assert rows["ensemble"]["ece"] == "" and rows["ensemble"]["roc_auc"] == ""


def test_candidate_rows_are_journaled_apart_and_change_no_active_row(tmp_path):
    observation, slate, champion = _slate()
    journal = tmp_path / "forecast_ledger.sqlite3"
    shadows = issue_shadow_rows(slate, [observation], issued_at=ISSUED, input_hash="d" * 64)
    assert issue_candidate_rows(slate, [observation], issued_at=ISSUED, input_hash="d" * 64) == []
    gate_version = "v40-ensemble-20261220-0000000000000002"
    row, value = slate.forecasts[observation.fixture.game_id]
    other = V40Prediction(118.0, 109.0, 0.64, {}, {"raw": None}, {"raw": 2.5})
    slate.gate = SimpleNamespace(model_version=gate_version, parameters_sha256="e" * 64)
    slate.gate_forecasts = {observation.fixture.game_id: (row, V40Forecast({"ensemble": other}, {}, value.weights,
                                                                           "equal"))}
    candidates = issue_candidate_rows(slate, [observation], issued_at=ISSUED, input_hash="d" * 64)
    assert len(candidates) == 1
    assert candidates[0]["forecast_role"] == "candidate" and candidates[0]["variant"] == "candidate"
    assert candidates[0]["model_version"] == gate_version and candidates[0]["active_model_version"] == VERSION
    assert candidates[0]["p_selected_home"] == 0.64 and candidates[0]["projected_total"] == 227.0
    assert issue_shadow_rows(slate, [observation], issued_at=ISSUED, input_hash="d" * 64) == shadows
    assert issue_candidate_rows(slate, [observation], issued_at=TIP, input_hash="d" * 64) == []
    record_update(journal, provenance={}, forecasts=[champion], observations=(), generated_at=ISSUED, model="v3",
                  season=2027, shadow_forecasts=[*shadows, *candidates])
    snapshot = read_snapshot(journal, now=ISSUED)
    assert {row["forecast_id"] for row in snapshot.candidate_forecasts} == {candidates[0]["forecast_id"]}
    assert all(row["model_version"] != gate_version for row in snapshot.forecasts)
    assert len(snapshot.forecasts) == 6


def test_missing_m3_uses_the_champion_without_inventing_an_ensemble(tmp_path):
    observation, slate, champion = _slate()
    _, forecast = next(iter(slate.forecasts.values()))
    for model in ("M3", "ensemble"):
        forecast.predictions.pop(model)
        forecast.unavailable[model] = "No verified possession inputs"
    shadows = issue_shadow_rows(slate, [observation], issued_at=ISSUED, input_hash="d" * 64)
    assert {row["variant"] for row in shadows} == {"M1", "M2", "M4"}
    write_slate_view(tmp_path, DAY, slate=slate, state="Fallback", message="", champion_rows=[champion],
                     shadows=shadows, journal=SimpleNamespace(forecasts=shadows))
    display = {row["variant"]: row for row in _read(tmp_path / SLATE_FILE)[1:]}
    assert display["Champion"]["state"] == "Fallback"
    assert display["ensemble"]["projected_total"] == ""
    assert display["ensemble"]["message"] == "No verified possession inputs"
    assert display["M1"]["total_weight"] == "0.25"


def test_shadow_registration_keeps_existing_activation_rules_and_verifies_artifact(tmp_path, monkeypatch):
    artifact = tmp_path / "artifact.json"
    artifact.write_bytes(b"ensemble parameters")

    def checked_load(path, *, expected_sha256):
        from hashlib import sha256

        if sha256(path.read_bytes()).hexdigest() != expected_sha256:
            raise ValueError("checksum mismatch")
        return SimpleNamespace(model_version=VERSION, training_cutoff=date(2025, 4, 13), trained_at_utc=ISSUED)

    monkeypatch.setattr(V40Ensemble, "load", checked_load)
    register_ensemble(tmp_path, artifact, reason="Controlled shadow trial", gate=False)
    registry = tmp_path / "models/v32/registry.json"
    manifest = json.loads(registry.read_bytes())
    assert manifest["decisions"] == [] and manifest["artifacts"] == {}
    assert load_ensemble_candidate(tmp_path, DAY, as_of=ISSUED).model_version == VERSION
    assert load_ensemble_candidate(tmp_path, DAY, as_of=ISSUED - timedelta(seconds=1)) is None
    with pytest.raises(ValueError, match="shadow evaluation only"):
        activate_model(tmp_path, VERSION, forecasts=[], results=[], approved=True, reason="Example")
    assert json.loads(registry.read_bytes()) == manifest
    (registry.parent / "artifacts" / f"{VERSION}.json").write_bytes(b"modified")
    with pytest.raises(ValueError, match="checksum"):
        load_ensemble_candidate(tmp_path, DAY, as_of=ISSUED)


def test_ensemble_shadow_rollback_restores_predecessor_and_keeps_production_decisions(tmp_path, monkeypatch):
    previous_version = "v40-ensemble-20250413-0000000000000000"

    def checked_load(path, *, expected_sha256):
        is_latest = path.read_text(encoding="utf-8") == "latest"
        return SimpleNamespace(model_version=VERSION if is_latest else previous_version, training_cutoff=date(2025, 4, 13),
                               trained_at_utc=ISSUED if is_latest else ISSUED - timedelta(days=1))

    monkeypatch.setattr(V40Ensemble, "load", checked_load)
    for tag in ("previous", "latest"):
        source = tmp_path / f"{tag}.json"
        source.write_text(tag, encoding="utf-8")
        register_ensemble(tmp_path, source, reason="Shadow-only calibration", gate=False)
    with pytest.raises(ValueError, match="explicit confirmation"):
        rollback_ensemble(tmp_path, DAY, approved=False, reason="Example", as_of=ISSUED)
    assert load_ensemble_candidate(tmp_path, DAY, as_of=ISSUED).model_version == VERSION
    moment = ISSUED + timedelta(minutes=1)
    assert rollback_ensemble(tmp_path, DAY, approved=True, reason="Restore prior candidate", as_of=moment) == previous_version
    assert load_ensemble_candidate(tmp_path, DAY, as_of=ISSUED).model_version == VERSION
    assert load_ensemble_candidate(tmp_path, DAY, as_of=moment).model_version == previous_version
    folder = tmp_path / "models/v32"
    registry = json.loads((folder / "registry.json").read_bytes())
    assert registry["decisions"] == [] and len(registry["ensembles"]) == 2
    assert (folder / "artifacts" / f"{VERSION}.json").read_text(encoding="utf-8") == "latest"


def test_a_candidate_that_fails_verification_never_blocks_the_active(tmp_path, monkeypatch):
    from nba_win_estimator import model_registry
    from nba_win_estimator.v40_live import open_ensemble

    active = SimpleNamespace(model_version=VERSION)

    def broken(*args, **kwargs):
        raise ValueError("checksum mismatch")

    monkeypatch.setattr(model_registry, "gate_candidate", broken)
    monkeypatch.setattr(model_registry, "active_ensemble", lambda *args, **kwargs: active)
    slate = open_ensemble(tmp_path, DAY, online=False)
    assert slate.candidate is active and slate.message == "" and slate.gate is None
    assert "not journaled" in slate.gate_message
    monkeypatch.setattr(model_registry, "active_ensemble", lambda *args, **kwargs: None)
    assert open_ensemble(tmp_path, DAY, online=False).message.startswith("No verified ensemble")


def test_an_unreadable_registry_while_explaining_a_missing_q1_model_is_reported(tmp_path, monkeypatch):
    from nba_win_estimator import model_registry
    from nba_win_estimator.q1_live import open_q1

    def broken(*args, **kwargs):
        raise ValueError("checksum mismatch")

    monkeypatch.setattr(model_registry, "active_q1_base", lambda *args, **kwargs: VERSION)
    monkeypatch.setattr(model_registry, "load_q1_model", lambda *args, **kwargs: None)
    monkeypatch.setattr(model_registry, "any_q1_model", broken)
    context = open_q1(tmp_path, DAY, [], None, as_of=ISSUED, online=False)
    assert "The registered Q1 model could not be verified." in context.messages
