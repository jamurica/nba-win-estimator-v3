import csv
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zipfile import ZipFile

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
from test_v41_inputs import MAIN as SPREADSHEET
from test_v41_inputs import PACKAGE, RELS, _sheet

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
from nba_win_estimator.workbook_input import Q1_HEADERS, read_q1_workbook

REPOSITORY = Path(__file__).resolve().parents[1]
CONTROLS = {"Q1PDefaultOdds": "$N$30", "Q1PTierAEv": "$N$31", "Q1PTierBEv": "$N$32",
            "Q1PRequireConfirmed": "$N$33", "Q1PConflictId": "$N$34", "Q1PConflictPreference": "$N$35",
            "Q1PPromotionMinGames": "$N$36", "Q1PNonInferiorityMargin": "$N$37", "Q1PSelectedModel": "$N$38",
            "Q1POperationReason": "$N$39"}


def _q1_workbook(path, rows, *, control_values=None, names=CONTROLS):
    """A minimal Q1 Points Estimator package: the Q1 Control Panel and the editable Q1 Inputs table.
    Fictional fixtures only."""
    headers = [*Q1_HEADERS, "Tipoff (PL)", "Stored", "Status", "Home Core Players", "Away Core Players"]
    columns = "ABCDEFGHIJKLMNO"
    sheet_rows = {5: dict(zip(columns, headers, strict=True))}
    for offset, values in enumerate(rows):
        sheet_rows[6 + offset] = dict(zip(columns, values, strict=False))
    last = 5 + max(len(rows), 1)
    table_columns = "".join(f'<tableColumn id="{index}" name="{name}"/>'
                            for index, name in enumerate(headers, start=1))
    table = (f'<table xmlns="{SPREADSHEET}" id="1" name="Q1PInputs" displayName="Q1PInputs" ref="A5:O{last}">'
             f'<tableColumns count="{len(headers)}">{table_columns}</tableColumns></table>')
    defined = "<definedNames>" + "".join(
        f"<definedName name=\"{name}\">'Q1 Control Panel'!{cell}</definedName>" for name, cell in names.items()
    ) + "</definedNames>"
    values = control_values or {30: {"N": 1.9}, 31: {"N": 0.06}, 32: {}, 33: {"N": "Off"},
                                34: {"N": "abc"}, 35: {"N": "ESPN"}, 36: {"N": 400}, 37: {}, 38: {"N": "ROLLBACK"},
                                39: {"N": "Checked"}}
    workbook = (f'<workbook xmlns="{SPREADSHEET}" xmlns:r="{RELS}"><sheets>'
                '<sheet name="Q1 Control Panel" sheetId="1" r:id="rId1"/>'
                '<sheet name="Q1 Inputs" sheetId="2" r:id="rId2"/></sheets>' + defined + "</workbook>")
    with ZipFile(path, "w") as package:
        package.writestr("xl/workbook.xml", workbook)
        package.writestr("xl/_rels/workbook.xml.rels",
                         f'<Relationships xmlns="{PACKAGE}">'
                         '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/>'
                         '<Relationship Id="rId2" Target="worksheets/sheet2.xml"/></Relationships>')
        package.writestr("xl/worksheets/sheet1.xml", _sheet(values))
        package.writestr("xl/worksheets/sheet2.xml", _sheet(sheet_rows, table=True))
        package.writestr("xl/worksheets/_rels/sheet2.xml.rels",
                         f'<Relationships xmlns="{PACKAGE}"><Relationship Id="rT" Target="../tables/table1.xml"/>'
                         "</Relationships>")
        package.writestr("xl/tables/table1.xml", table)
    return path


def test_q1_inputs_read_flags_lines_controls_and_invalid_cells(tmp_path):
    workbook = _q1_workbook(tmp_path / "q1.xlsx", [
        ("SYNTH-01", 46357, "AAA", "BBB", 0, "2+", 54.5, 28, None, "starter out"),
        ("SYNTH-02", 46357, "CCC", "DDD", None, None, None, None, None, "only a note"),
        ("SYNTH-03", "2026-12-01", "EEE", "FFF", "=1", None, 55, None, None, "=NOTE()"),
        ("SYNTH-04", "not a date", "GGG", "HHH", None, 1, None, None, "27,5", None),
    ])
    q1 = read_q1_workbook(workbook)
    assert q1["controls"] == {"odds": 1.9, "a_ev": 0.06, "b_ev": None, "require_confirmed": "Off",
                              "conflict_id": "abc", "conflict_preference": "ESPN", "min_games": 400, "margin": None,
                              "model_id": "ROLLBACK", "reason": "Checked", "days_ahead": None,
                              "bias_min_games": None, "credible_level": None}
    first, formula, text = q1["entries"]
    assert first == {"fixture_id": "SYNTH-01", "game_date": "2026-12-01", "away_team_id": "AAA",
                     "home_team_id": "BBB", "home_missing": 0, "away_missing": "2+", "total_line": 54.5,
                     "home_line": 28, "away_line": None, "notes": "starter out", "row": 6}
    assert formula["entry_error"] and formula["notes"] == "" and formula["row"] == 8
    assert text["away_line"] == "27,5" and text["game_date"] == "A formula or error value"
    payload = control_panel.q1_payload(q1)
    assert payload["settings"] == Q1Settings(1.9, 0.06, 0.02, False)
    assert payload["gate"] == GateSettings(400, 0.05) and "gate_error" not in payload


def test_q1_bias_settings_are_read_and_validated(tmp_path):
    names = {**CONTROLS, "Q1PBiasMinGames": "$N$41", "Q1PBiasCredibleLevel": "$N$42"}
    workbook = _q1_workbook(tmp_path / "q1.xlsx", [], names=names, control_values={41: {"N": 45}, 42: {"N": 0.95}})
    settings = control_panel.q1_payload(read_q1_workbook(workbook))["settings"]
    assert (settings.bias_min_games, settings.credible_level) == (45, 0.95)
    payload = control_panel.q1_payload({"controls": {"credible_level": 90}, "entries": []})
    assert payload["error"] == "Q1 settings: Q1 credible level must be between 50% and 99%"


def test_q1_inputs_window_setting_is_read_and_validated(tmp_path):
    names = {**CONTROLS, "Q1PInputDaysAhead": "$N$40"}
    workbook = _q1_workbook(tmp_path / "q1.xlsx", [], names=names, control_values={40: {"N": 3}})
    q1 = read_q1_workbook(workbook)
    assert q1["controls"]["days_ahead"] == 3
    assert control_panel.q1_payload(q1)["settings"].days_ahead == 3
    assert control_panel.q1_payload({"controls": {}, "entries": []})["settings"].days_ahead == 1
    for value in (8, 1.5, -1, "two"):
        payload = control_panel.q1_payload({"controls": {"days_ahead": value}, "entries": []})
        assert payload["error"].startswith("Q1 settings: ")
        assert "Q1 Inputs NBA dates ahead" in payload["error"]


def test_other_workbooks_and_invalid_q1_controls(tmp_path):
    with pytest.raises(ValueError, match="Q1 Points Estimator workbook"):
        read_q1_workbook(REPOSITORY / "excel" / "NBA_Win_Estimator_v4.0.xlsx")
    missing = {name: cell for name, cell in CONTROLS.items() if name != "Q1PNonInferiorityMargin"}
    with pytest.raises(ValueError, match="missing its control Q1PNonInferiorityMargin"):
        read_q1_workbook(_q1_workbook(tmp_path / "missing.xlsx", [], names=missing))
    assert control_panel.q1_payload(None) is None
    invalid = control_panel.q1_payload({"controls": {"require_confirmed": "Maybe"}, "entries": [{"total_line": 54}]})
    assert invalid == {"error": "Q1 settings: Q1 require confirmed flags must be On or Off", "entries": [],
                       "gate": GateSettings()}
    gate = control_panel.q1_payload({"controls": {"margin": 0.9}, "entries": []})
    assert gate["settings"] == Q1Settings()
    assert gate["gate_error"] == "Q1 gate settings: Q1 non-inferiority margin must be between 0.01 and 0.50 points"


def test_menu_lists_q1_operations_only_for_the_ensemble_workflow(monkeypatch, capsys):
    for number, operation in (("15", "q1"), ("16", "fit-q1"), ("17", "train-q1"), ("18", "evaluate-q1"),
                              ("19", "model-q1")):
        monkeypatch.setattr("builtins.input", lambda *_, number=number: number)
        assert control_panel._select_menu(ensemble=True) == operation
    assert "NBA Win Estimator v4.1 \u00b7 Q1 Points Estimator v1.0" in capsys.readouterr().out
    monkeypatch.setattr("builtins.input", lambda *_: "15")
    with pytest.raises(ValueError, match="operation number"):
        control_panel._select_menu(ensemble=False)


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
    with pytest.raises(ValueError, match="Q1 Points Estimator workbook"):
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
