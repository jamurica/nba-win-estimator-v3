"""Q1 operations 17-19 of the control panel: train the Challenger, evaluate, and change the active Q1 model."""

import csv
import hashlib
import json
import sqlite3
from contextlib import closing

from q1_synthetic import (
    HISTORY,
    ISSUE,
    LABELS,
    MAIN,
    OTHER,
    base_row,
    challenger_payload,
    observation,
    synthetic_payload,
)

from nba_win_estimator import control_panel, q1_comparison
from nba_win_estimator.forecast_ledger import settle_results
from nba_win_estimator.model_registry import (
    REGISTRY_DIR,
    active_q1,
    register_q1_challenger,
    register_q1_model,
)
from nba_win_estimator.q1_comparison import (
    COMPARISON_COLUMNS,
    PROMOTION_COLUMNS,
    GateSettings,
)
from nba_win_estimator.q1_live import Q1Context, base_rows, issue_q1


def _journal(data_dir):
    output = data_dir / control_panel.CURRENT_OUTPUT
    output.mkdir(parents=True)
    ledger = output / "forecast_ledger.sqlite3"
    model = register_q1_model(data_dir, synthetic_payload(), reason="Synthetic B0")
    settle_results(ledger, observations=[observation(MAIN), observation(OTHER)], now=ISSUE)
    issue_q1(ledger, Q1Context(model=model, labels=LABELS), upcoming=[observation(MAIN), observation(OTHER)],
             bases=base_rows([base_row(MAIN), base_row(OTHER)], []), history=HISTORY, issued_at=ISSUE)
    return output, ledger


def _schema3(ledger):
    """Turn a fresh journal back into the schema-3 layout that v4.2 wrote."""
    with closing(sqlite3.connect(ledger)) as connection, connection:
        for table in ("q1_model_forecasts", "closing_lines"):
            for action in ("update", "delete"):
                connection.execute(f"DROP TRIGGER {table}_no_{action}")
            connection.execute(f"DROP TABLE {table}")
        connection.execute("PRAGMA user_version = 3")


def _status(output):
    with (output / "q1_control_status.csv").open(newline="", encoding="utf-8") as handle:
        return {row["item"]: row["value"] for row in csv.DictReader(handle)}


def _run(data_dir, operation, q1=None, *, confirmed=False, offline=False):
    controls = {"_ensemble": True, "_q1": q1, "_offline": offline}
    return control_panel.run_operation(data_dir, operation, day=MAIN.game_date, controls=controls, entries=[],
                                       confirmed=confirmed)


def test_train_q1_registers_a_shadow_challenger_offline_and_leaves_b0_active(tmp_path, monkeypatch):
    from nba_win_estimator import q1_challenger

    data_dir = tmp_path / "data"
    output, _ = _journal(data_dir)
    calls = []

    def fit(data, *, reason, download):
        calls.append((reason, download))
        model = register_q1_challenger(data, challenger_payload(), reason=reason)
        return {"model_version": model.model_version, "games": 840, "training_cutoff": "2026-11-20", "alpha": 1000.0,
                "residual_games": 360, "active_q1": active_q1(data)}

    monkeypatch.setattr(q1_challenger, "fit_from_data", fit)
    q1 = {"controls": {"reason": "First Challenger"}, "entries": []}
    assert _run(data_dir, "train-q1", q1, offline=True) == 0
    assert calls == [("First Challenger", False)]
    status = _status(output)
    assert status["Last Q1 Operation"] == "Train Q1 Challenger" and status["Operation Status"] == "Success"
    assert "registered as a shadow Challenger with 840 games through 2026-11-20, alpha 1000" in status["Message"]
    assert status["Active Q1 Model"] == "B0" and status["Q1 Challenger"].startswith("q1-ridge-")
    with (output / "q1_model_registry.csv").open(newline="", encoding="utf-8") as handle:
        assert {row["status"] for row in csv.DictReader(handle)} == {"Q1 Champion", "Q1 challenger (shadow)"}


def test_evaluate_q1_reads_a_schema3_journal_without_changing_it(tmp_path):
    data_dir = tmp_path / "data"
    output, ledger = _journal(data_dir)
    register_q1_challenger(data_dir, challenger_payload(), reason="Synthetic shadow")
    _schema3(ledger)
    digest = hashlib.sha256(ledger.read_bytes()).hexdigest()
    neighbours = sorted(path.name for path in output.iterdir())
    assert _run(data_dir, "evaluate-q1") == 0
    assert hashlib.sha256(ledger.read_bytes()).hexdigest() == digest
    with closing(sqlite3.connect(ledger.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (3,)
    assert not any(path.name.startswith("forecast_ledger.sqlite3-") for path in output.iterdir())
    assert not (data_dir / "backups").exists()
    created = sorted(set(path.name for path in output.iterdir()) - set(neighbours))
    assert {"q1_forecasts.csv", "q1_model_comparison.csv", "q1_promotion.csv", "q1_model_registry.csv",
            "q1_control_status.csv"} <= set(created)
    for name, columns in (("q1_model_comparison.csv", COMPARISON_COLUMNS), ("q1_promotion.csv", PROMOTION_COLUMNS)):
        with (output / name).open(encoding="utf-8") as handle:
            assert tuple(next(csv.reader(handle))) == columns
    status = _status(output)
    assert status["Q1 Gate Status"] == "Insufficient games" and status["Common Q1 Games Scored"] == "0"
    assert "Gate: Insufficient games (N 300, M 0.05)" in status["Message"]


def test_invalid_gate_settings_stop_only_evaluate_and_change_model(tmp_path):
    data_dir = tmp_path / "data"
    output, _ = _journal(data_dir)
    q1 = {"controls": {"margin": 0.9, "model_id": "ROLLBACK", "reason": "Test"}, "entries": []}
    assert _run(data_dir, "evaluate-q1", q1) == 1
    assert _status(output)["Message"].startswith("Q1 gate settings: Q1 non-inferiority margin")
    assert _run(data_dir, "model-q1", q1, confirmed=True) == 1
    assert _run(data_dir, "q1", q1) == 0
    with (output / "q1_promotion.csv").open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert rows[0]["gate_status"].startswith("Invalid gate settings: Q1 gate settings: Q1 non-inferiority margin")


def test_change_active_q1_model_needs_confirmation_a_reason_and_a_passing_gate(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    output, _ = _journal(data_dir)
    challenger = register_q1_challenger(data_dir, challenger_payload(), reason="Synthetic shadow")
    version = challenger.model_version
    q1 = {"controls": {"model_id": version, "reason": "Gate review", "min_games": 100}, "entries": []}
    assert _run(data_dir, "model-q1", q1, confirmed=False) == 1
    assert "requires explicit confirmation" in _status(output)["Message"]
    assert _run(data_dir, "model-q1", {**q1, "controls": {**q1["controls"], "reason": ""}}, confirmed=True) == 1
    assert "Enter a Q1 operation reason" in _status(output)["Message"]
    assert _run(data_dir, "model-q1", q1, confirmed=True) == 1
    assert _status(output)["Message"].startswith("Q1 activation gate failed. Mean team Q1 MAE: 0 games, need 100")
    assert active_q1(data_dir) == "B0"
    seen = []

    def passing(rows, model_version):
        seen.append(rows[0]["min_games"])
        return {"challenger_model_version": model_version, "passed": True, "reasons": [], "min_games": 100,
                "margin": 0.05, "targets": {}}

    monkeypatch.setattr(q1_comparison, "promotion_evidence", passing)
    assert _run(data_dir, "model-q1", q1, confirmed=True) == 0
    assert seen == [100] and active_q1(data_dir) == version
    assert _status(output)["Active Q1 Model"] == version
    rollback = {"controls": {"model_id": "ROLLBACK", "reason": "Back to B0"}, "entries": []}
    assert _run(data_dir, "model-q1", rollback, confirmed=True) == 0
    assert active_q1(data_dir) == "B0"
    manifest = json.loads((data_dir / REGISTRY_DIR / "registry.json").read_bytes())
    assert [row["action"] for row in manifest["q1_decisions"]] == ["activate", "rollback"]
    assert manifest["q1_decisions"][0]["evidence"]["min_games"] == 100


def test_gate_parameters_come_from_the_q1_control_panel(tmp_path):
    payload = control_panel.q1_payload({"controls": {"min_games": 1000, "margin": 0.1}, "entries": []})
    assert payload["gate"] == GateSettings(1000, 0.1)
    data_dir = tmp_path / "data"
    output, _ = _journal(data_dir)
    register_q1_challenger(data_dir, challenger_payload(), reason="Synthetic shadow")
    assert _run(data_dir, "evaluate-q1", {"controls": {"min_games": 1000, "margin": 0.1}, "entries": []}) == 0
    with (output / "q1_promotion.csv").open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert {(row["min_games"], row["margin"]) for row in rows} == {("1000", "0.1")}

