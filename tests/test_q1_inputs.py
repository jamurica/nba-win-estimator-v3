import csv
from datetime import UTC, datetime, timedelta

import pytest
from q1_synthetic import (
    FINAL_SEEN,
    HISTORY,
    ISSUE,
    LABELS,
    MAIN,
    OTHER,
    base_row,
    final,
    observation,
    synthetic_payload,
)

from nba_win_estimator import control_panel
from nba_win_estimator.forecast_ledger import q1_outcomes, read_snapshot, settle_results
from nba_win_estimator.model_registry import register_q1_model
from nba_win_estimator.q1_comparison import GateSettings
from nba_win_estimator.q1_live import (
    Q1Context,
    api_reports,
    base_rows,
    issue_q1,
    record_q1,
)
from nba_win_estimator.q1_market import Q1Settings


def test_q1_settings_are_validated_and_blank_ones_use_defaults():
    controls = {"odds": 1.9, "a_ev": 0.06, "b_ev": None, "require_confirmed": "Off", "conflict_id": None,
                "conflict_preference": None, "min_games": 400, "margin": None, "model_id": None, "reason": None,
                "bias_min_games": None, "credible_level": None}
    payload = control_panel.q1_payload({"controls": controls, "entries": []})
    assert payload["settings"] == Q1Settings(1.9, 0.06, 0.02, False)
    assert payload["gate"] == GateSettings(400, 0.05) and "gate_error" not in payload
    settings = control_panel.q1_payload({"controls": {"bias_min_games": 45, "credible_level": 0.95},
                                         "entries": []})["settings"]
    assert (settings.bias_min_games, settings.credible_level) == (45, 0.95)
    payload = control_panel.q1_payload({"controls": {"credible_level": 90}, "entries": []})
    assert payload["error"] == "Q1 settings: Q1 credible level must be between 50% and 99%"


def test_invalid_q1_settings_are_reported_and_the_gate_keeps_its_own_error():
    assert control_panel.q1_payload(None) is None
    invalid = control_panel.q1_payload({"controls": {"require_confirmed": "Maybe"}, "entries": [{"total_line": 54}]})
    assert invalid == {"error": "Q1 settings: Q1 require confirmed flags must be On or Off", "entries": [],
                       "gate": GateSettings()}
    gate = control_panel.q1_payload({"controls": {"margin": 0.9}, "entries": []})
    assert gate["settings"] == Q1Settings()
    assert gate["gate_error"] == "Q1 gate settings: Q1 non-inferiority margin must be between 0.01 and 0.50 points"


def test_the_menu_lists_the_q1_operations(monkeypatch, capsys):
    for number, operation in (("15", "q1"), ("16", "fit-q1"), ("17", "train-q1"), ("18", "evaluate-q1"),
                              ("19", "model-q1")):
        monkeypatch.setattr("builtins.input", lambda *_, number=number: number)
        assert control_panel._select_menu() == operation
    assert "NBA Win Estimator v4.1 \u00b7 Q1 Points Estimator v1.0" in capsys.readouterr().out


def test_daily_update_receives_validated_q1_inputs(tmp_path, monkeypatch):
    received = {}

    def pipeline(data, slate, *, operation, dates, manual_entries, settings):
        received.update(settings)
        return {"upcoming_forecasts": 0, "settled_forecasts": 0, "conflicts": 0, "manual_issues": 0,
                "q1_inputs_recorded": 2, "q1_input_issues": 1}

    monkeypatch.setattr(control_panel, "run_pipeline", pipeline)
    q1 = {"controls": {}, "entries": [{"fixture_id": "SYNTH-01", "total_line": 54.5}]}
    message, _ = control_panel._dispatch(tmp_path, "daily", MAIN.game_date, {"_ensemble": True, "_q1": q1}, [],
                                         confirmed=False)
    assert received["q1"] == {"settings": Q1Settings(), "entries": q1["entries"], "gate": GateSettings()}
    assert "2 Q1 input revisions recorded, 1 Q1 input issues" in message
    received.clear()
    control_panel._dispatch(tmp_path, "manual", MAIN.game_date, {"_ensemble": True, "_q1": q1}, [], confirmed=False)
    assert "q1" not in received


def _journal_with_forecasts(data_dir):
    output = data_dir / control_panel.CURRENT_OUTPUT
    output.mkdir(parents=True)
    ledger = output / "forecast_ledger.sqlite3"
    model = register_q1_model(data_dir, synthetic_payload(), reason="Synthetic test")
    settle_results(ledger, observations=[observation(MAIN), observation(OTHER)], now=ISSUE)
    issue_q1(ledger, Q1Context(model=model, labels=LABELS), upcoming=[observation(MAIN), observation(OTHER)],
             bases=base_rows([base_row(MAIN), base_row(OTHER)], []), history=HISTORY, issued_at=ISSUE)
    return output, ledger


def test_import_q1_inputs_operation_records_revisions_and_reports_status(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    output, ledger = _journal_with_forecasts(data_dir)
    moment = ISSUE + timedelta(minutes=5)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment

    monkeypatch.setattr(control_panel, "datetime", Clock)
    with pytest.raises(ValueError, match="needs the inputs saved in the app"):
        control_panel._dispatch(data_dir, "q1", MAIN.game_date, {"_ensemble": True, "_q1": None}, [],
                                confirmed=False)
    entries = [{"row": 6, "fixture_id": MAIN.game_id, "game_date": "2026-12-01", "away_team_id": "PHI",
                "home_team_id": "BOS", "home_missing": "1", "away_missing": 0, "total_line": 50.5},
               {"row": 7, "fixture_id": OTHER.game_id, "game_date": "2026-12-01", "away_team_id": "BOS",
                "home_team_id": "NYK", "total_line": 50.5}]
    controls = {"_ensemble": True, "_q1": {"controls": {}, "entries": entries}}
    assert control_panel.run_operation(data_dir, "q1", day=MAIN.game_date, controls=controls, entries=[]) == 0
    snapshot = read_snapshot(ledger, now=moment)
    assert [row["fixture_id"] for row in snapshot.q1_inputs] == [MAIN.game_id]
    with (output / "control_status.csv").open(newline="") as handle:
        status = {row["item"]: row["value"] for row in csv.DictReader(handle)}
    assert status["Operation Status"] == "Review" and not any(item.startswith("Q1") for item in status)
    with (output / "q1_control_status.csv").open(newline="") as handle:
        status = {row["item"]: row["value"] for row in csv.DictReader(handle)}
    assert (status["Last Q1 Operation"], status["Operation Status"]) == ("Import Q1 Inputs", "Review")
    assert (status["Q1 Inputs Recorded"], status["Q1 Input Issues"]) == ("1", "1")
    assert status["B0 Model"].startswith("q1-b0-") and status["Q1 Status"] == "Ready"
    assert (status["Active Q1 Model"], status["Q1 Gate Status"]) == ("B0", "No Q1 Challenger is registered")
    assert status["Message"] == "1 Q1 input revisions recorded, 1 input issues, 0 settled Q1 lines"
    with (output / "q1_issues.csv").open(newline="") as handle:
        assert [row["message"] for row in csv.DictReader(handle)] == [
            "Fixture date or teams differ from the verified schedule"]


def test_resolve_operation_applies_a_q1_conflict_decision(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    _, ledger = _journal_with_forecasts(data_dir)
    settle_results(ledger, observations=[final()], now=FINAL_SEEN)
    espn = {**api_reports([final()])[0], "source": "espn", "home_q1": 29}
    record_q1(ledger, reports=[*api_reports([final()]), espn], now=FINAL_SEEN + timedelta(minutes=5))
    _, conflicts = q1_outcomes(read_snapshot(ledger, now=FINAL_SEEN + timedelta(minutes=5)))
    calls = []
    monkeypatch.setattr(control_panel, "run_pipeline", lambda *args, **kwargs: calls.append(kwargs["operation"]) or {
        "upcoming_forecasts": 0, "settled_forecasts": 0, "conflicts": 0, "manual_issues": 0})
    monkeypatch.setattr(control_panel, "resolve_result_conflict", lambda *args, **kwargs: calls.append("v32"))
    q1 = {"controls": {"conflict_id": conflicts[0]["conflict_id"], "conflict_preference": "BALLDONTLIE"},
          "entries": []}
    control_panel._dispatch(data_dir, "resolve", MAIN.game_date,
                            {"_ensemble": True, "_q1": q1, "reason": "Checked the box score"}, [], confirmed=False)
    assert calls == ["offline"]
    accepted, conflicts = q1_outcomes(read_snapshot(ledger, now=datetime.now(UTC)))
    assert conflicts == [] and accepted[MAIN.game_id]["q1_status"] == "Resolved (BALLDONTLIE)"
