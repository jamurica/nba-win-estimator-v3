"""The control panel reads its inputs only from the app's store under data/inputs.

Every fixture and model name here is fictional.
"""

import json
from datetime import UTC, datetime

import pytest
from test_app_inputs import DAY, GAMES, PAST, _row
from test_app_inputs import data_dir as data_dir  # noqa: F401 (pytest fixture)

from nba_win_estimator import app_inputs, control_panel
from nba_win_estimator.current_data import LEAGUE_ZONE
from nba_win_estimator.forecast_ledger import fixture_key

TODAY = datetime.now(UTC).astimezone(LEAGUE_ZONE).date()


@pytest.fixture
def calls(monkeypatch):
    seen = []

    def run(data, operation, **kwargs):
        seen.append({"data": data, "operation": operation, **kwargs})
        return 0

    monkeypatch.setattr(control_panel, "run_operation", run)
    monkeypatch.setattr(control_panel, "CALENDARS", {control_panel.SUPPORTED_SEASON: _Calendar()})
    return seen


class _Calendar:
    opening_day = TODAY.replace(year=TODAY.year - 1)


@pytest.fixture
def app_dir(data_dir):  # noqa: F811
    app_inputs.set_input_source(data_dir, "app")
    return data_dir


def _request(tmp_path, **request):
    path = tmp_path / f"request_{len(list(tmp_path.glob('request_*.json')))}.json"
    path.write_text(json.dumps({"format": 1, **request}), encoding="utf-8")
    return str(path)


def _main(*argv):
    with pytest.raises(SystemExit) as result:
        control_panel.main(list(argv))
    return result.value.code


def test_no_operation_runs_unless_the_app_is_the_input_source(data_dir, calls, capsys):  # noqa: F811
    assert _main("daily", "--data-dir", str(data_dir)) == 1
    path = data_dir / "inputs" / "input_source.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"format": 1, "input_source": "workbook"}), encoding="utf-8")
    assert _main("daily", "--data-dir", str(data_dir)) == 1
    assert "Switch it on the app's Data status page" in capsys.readouterr().err
    assert not calls and json.loads(path.read_text(encoding="utf-8"))["input_source"] == "workbook"


def test_the_store_reaches_the_operation(app_dir, calls, capsys):
    first, second, _ = GAMES
    app_inputs.save_games(app_dir, DAY, [_row(first, line=221.5, home_missing="0", away_missing="1"),
                                         _row(second, line=219.0)])
    app_inputs.save_results(app_dir, [{**PAST, "fixture_key": fixture_key(PAST), "home_score": 108,
                                       "away_score": 99}])
    assert _main("daily", "--data-dir", str(app_dir)) == 0
    call, = calls
    controls = call["controls"]
    assert controls["_ensemble"] is True
    assert [entry["line"] for entry in controls["_market"]["entries"]] == [221.5, 219]
    assert controls["_q1"]["entries"][0]["away_missing"] == "1"
    assert call["entries"][0]["home_score"] == 108
    assert "Input source: app (" in capsys.readouterr().out


@pytest.mark.parametrize("operation", ["model", "model-q1", "force", "resolve"])
def test_the_console_refuses_parameter_operations_from_the_console(app_dir, calls, capsys, operation):
    assert _main(operation, "--data-dir", str(app_dir)) == 1
    assert "start it from the app" in capsys.readouterr().err
    assert not calls


def test_the_menu_marks_and_refuses_app_only_operations(app_dir, calls, capsys, monkeypatch):
    choices = [code for code in control_panel.OPERATIONS]
    monkeypatch.setattr("builtins.input", lambda *_: str(choices.index("force") + 1))
    assert _main("menu", "--data-dir", str(app_dir)) == 1
    output = capsys.readouterr()
    assert "Force API Refresh (start it from the app)" in output.out and "start it from the app" in output.err
    assert not calls


def test_app_requests_need_the_typed_word_and_the_launcher_confirmation(app_dir, calls, capsys, tmp_path, monkeypatch):
    monkeypatch.setattr(control_panel, "read_catalogue", lambda *_: [])
    monkeypatch.setattr(control_panel, "estimate_full_requests", lambda *_: 12)
    monkeypatch.setattr("builtins.input", lambda *_: pytest.fail("no console prompt for an app request"))
    full = _request(tmp_path, operation="full", confirmation="FULL")
    assert _main("full", "--data-dir", str(app_dir), "--request", full) == 1  # No --confirm from the launcher.
    assert "Operation cancelled. Type FULL in the app" in capsys.readouterr().out
    assert _main("full", "--data-dir", str(app_dir), "--request", _request(tmp_path, operation="full"), "--confirm") == 1
    assert not calls
    assert _main("full", "--data-dir", str(app_dir), "--request", full, "--confirm") == 0
    assert calls[-1]["operation"] == "full" and calls[-1]["confirmed"] is True

    model = _request(tmp_path, operation="model", confirmation="CONFIRM",
                     values={"model_id": "synthetic-candidate", "reason": "Gate passed"})
    assert _main("model", "--data-dir", str(app_dir), "--request", model, "--confirm") == 0
    assert calls[-1]["controls"]["model_id"] == "synthetic-candidate" and calls[-1]["controls"]["reason"] == "Gate passed"


def test_app_requests_are_validated_again_before_the_operation(app_dir, calls, capsys, tmp_path):
    bad = _request(tmp_path, operation="model", confirmation="CONFIRM", values={"model_id": "made-up", "reason": "x"})
    assert _main("model", "--data-dir", str(app_dir), "--request", bad, "--confirm") == 1
    assert "registered model" in capsys.readouterr().err
    other = _request(tmp_path, operation="daily")
    assert _main("evaluate", "--data-dir", str(app_dir), "--request", other) == 1
    assert "another operation" in capsys.readouterr().err
    resolve = _request(tmp_path, operation="resolve", values={"target": "q1", "conflict_id": "c-q1",
                                                              "conflict_preference": "ESPN", "reason": "Box score"})
    assert _main("resolve", "--data-dir", str(app_dir), "--request", resolve) == 0
    q1_controls = calls[-1]["controls"]["_q1"]["controls"]
    assert q1_controls["conflict_id"] == "c-q1" and calls[-1]["controls"]["conflict_id"] is None


def test_the_recipe_of_a_new_ensemble_comes_from_the_command_or_the_app(app_dir, calls, tmp_path, monkeypatch):
    from nba_win_estimator import v40_workflow

    train = ("train-ensemble", "--data-dir", str(app_dir))
    request = _request(tmp_path, operation="train-ensemble", values={"recipe": "four", "reason": "M5b has a problem"})
    assert _main(*train) == _main(*train, "--recipe", "four") == _main(*train, "--request", request) == 0
    assert [call["controls"]["recipe"] for call in calls] == [None, "four", "four"]
    seen = []
    monkeypatch.setattr(control_panel, "load_frozen_model", lambda data_dir: None)
    monkeypatch.setattr(control_panel, "registry_rows", lambda data_dir, frozen_v3: [{"model_version": "v3", "is_active": 1}])
    monkeypatch.setattr(v40_workflow, "train_ensemble", lambda *args, recipe, **options: seen.append(recipe) or "Registered")
    monkeypatch.setattr(v40_workflow, "evaluate_ensemble", lambda *args, **options: "")
    monkeypatch.setattr(control_panel, "write_csv", lambda *args: None)
    monkeypatch.setattr(control_panel, "promotion_gate_rows", lambda *args, **options: [])
    for call in calls:
        control_panel._dispatch(app_dir, "train-ensemble", TODAY, call["controls"], [], confirmed=False)
    assert seen == ["five", "four", "four"]  # Five members unless four were chosen.
