import csv
from datetime import UTC, date, datetime

import pytest

from nba_win_estimator import app_inputs, control_panel, model_registry


def _clock(monkeypatch, moment):
    """The panel reads this time as now, so no test depends on the day it runs."""
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment.astimezone(tz)

    monkeypatch.setattr(control_panel, "datetime", Clock)


SUMMER, WINTER = datetime(2027, 7, 20, 16, tzinfo=UTC), datetime(2026, 12, 2, 16, tzinfo=UTC)


@pytest.mark.parametrize("operation", [name for name in control_panel.OPERATIONS if name != "key"])  # The key has no date.
def test_after_the_season_only_operations_without_a_slate_run(tmp_path, monkeypatch, capsys, operation):
    app_inputs.write_source(tmp_path)
    monkeypatch.setattr(control_panel, "_app_controls", lambda *_: ({}, []))
    monkeypatch.setattr(control_panel, "estimate_full_requests", lambda *_: 44)
    monkeypatch.setattr(control_panel, "read_catalogue", lambda *_: [])
    ran = []
    monkeypatch.setattr(control_panel, "run_operation", lambda data, name, **options: ran.append((name, options["day"])) or 0)
    arguments = [operation, "--data-dir", str(tmp_path)]
    _clock(monkeypatch, SUMMER)
    all_year = {"backup", "rebuild", "evaluate", "evaluate-ensemble", "evaluate-q1", "odds-check"}
    if operation in all_year:
        with pytest.raises(SystemExit) as ended:
            control_panel.main(arguments)
        assert ended.value.code == 0 and ran == [(operation, date(2027, 7, 20))]
    else:
        with pytest.raises((SystemExit, ValueError)) as ended:
            control_panel.main(arguments)
        assert not ran and (isinstance(ended.value, ValueError) or ended.value.code)
    # Another date than today or tomorrow is refused for every operation, also in the season.
    _clock(monkeypatch, WINTER)
    with pytest.raises((SystemExit, ValueError)):
        control_panel.main([*arguments, "--date", "2026-12-09"])
    assert len(ran) == (operation in all_year)


@pytest.mark.parametrize("operation", ["daily", "rebuild"])
def test_daily_update_repeats_what_an_interrupted_run_left(tmp_path, monkeypatch, operation):
    (tmp_path / control_panel.CURRENT_OUTPUT).mkdir(parents=True)
    result = {"upcoming_forecasts": 3, "settled_forecasts": 1, "conflicts": 0, "manual_issues": 0}
    monkeypatch.setattr(control_panel, "run_pipeline", lambda *args, **kwargs: dict(result))
    left = "Left by an interrupted run: 1 half-written file (old.csv.tmp). Nothing was deleted"
    statuses = []
    for controls in ({}, {"_leftovers": left}):
        assert control_panel.run_operation(tmp_path, operation, day=date(2026, 12, 1), controls=controls, entries=[]) == 0
        with (tmp_path / control_panel.CURRENT_OUTPUT / "operation_log.csv").open(encoding="utf-8-sig", newline="") as handle:
            statuses.append(list(csv.DictReader(handle))[0])  # The newest run stands first.
    assert left not in statuses[0]["message"] and (left in statuses[1]["message"]) is (operation == "daily")
    assert statuses[0]["status"] == statuses[1]["status"]  # A note only: the update itself is as good as without it.


def test_full_refresh_requires_explicit_confirmation(tmp_path, monkeypatch, capsys):
    _clock(monkeypatch, WINTER)
    monkeypatch.setattr(control_panel, "read_catalogue", lambda *_: [])
    monkeypatch.setattr(control_panel, "estimate_full_requests", lambda *_: 44)
    monkeypatch.setattr("builtins.input", lambda *_: "")
    app_inputs.write_source(tmp_path)
    before = sorted(tmp_path.rglob("*"))
    args = ["full", "--data-dir", str(tmp_path)]
    control_panel.main(args)
    assert "Estimated BALLDONTLIE requests 44" in capsys.readouterr().out
    assert sorted(tmp_path.rglob("*")) == before

    calls = []
    monkeypatch.setattr("builtins.input", lambda *_: "FULL")

    def run(data, operation, **kwargs):
        calls.append((data, operation, kwargs["confirmed"]))
        return 0

    monkeypatch.setattr(control_panel, "run_operation", run)
    with pytest.raises(SystemExit) as result:
        control_panel.main(args)
    assert result.value.code == 0
    assert calls == [(tmp_path, "full", True)]


def test_forced_range_uses_only_saved_ordered_dates(tmp_path, monkeypatch):
    start = date(2026, 11, 25)
    end = date(2026, 11, 29)
    day = date(2026, 12, 1)

    def pipeline(data, slate, *, operation, dates, manual_entries, settings):
        assert (data, slate, operation, dates, manual_entries) == (tmp_path, day, "force", (start, end), ())
        assert settings["auto_train"] is False
        return {"upcoming_forecasts": 0, "settled_forecasts": 1, "conflicts": 0, "manual_issues": 0}

    monkeypatch.setattr(control_panel, "run_pipeline", pipeline)
    message, info = control_panel._dispatch(
        tmp_path, "force", day, {"refresh_start": start.isoformat(), "refresh_end": end.isoformat()}, [],
        confirmed=False,
    )
    assert "1 settled" in message and info["settled_forecasts"] == 1


@pytest.mark.parametrize("problem", ["", "M5b could not be computed. The Candidate is not journaled in this update."])
def test_a_candidate_that_was_not_journaled_is_named_and_marks_the_update_for_review(tmp_path, monkeypatch, problem):
    (tmp_path / control_panel.CURRENT_OUTPUT).mkdir(parents=True)
    result = {"upcoming_forecasts": 3, "settled_forecasts": 1, "conflicts": 0, "manual_issues": 0,
              "ensemble_status": "3 ensemble shadow forecasts. 0 fallback games.", "ensemble_fallback_games": 0,
              **({"ensemble_candidate_problem": problem} if problem else {})}
    monkeypatch.setattr(control_panel, "run_pipeline", lambda *args, **kwargs: dict(result))
    assert control_panel.run_operation(tmp_path, "daily", day=date(2026, 12, 1), controls={}, entries=[]) == 0
    with (tmp_path / control_panel.CURRENT_OUTPUT / "operation_log.csv").open(encoding="utf-8-sig", newline="") as handle:
        logged = list(csv.DictReader(handle))[-1]
    assert logged["status"] == ("Review" if problem else "Success")
    assert (f"Candidate: {problem}" in logged["message"]) == bool(problem) and ("Candidate" in logged["message"]) == bool(problem)


def _status(folder, name="control_status.csv"):
    with (folder / control_panel.CURRENT_OUTPUT / name).open(encoding="utf-8-sig", newline="") as handle:
        return {row["item"]: row["value"] for row in csv.DictReader(handle)}


def _operations(tmp_path, monkeypatch, *results):
    """Run one Daily Update per result and return the status files after each."""
    (tmp_path / control_panel.CURRENT_OUTPUT).mkdir(parents=True)
    common = {"upcoming_forecasts": 3, "settled_forecasts": 1, "conflicts": 0, "manual_issues": 0}
    for result in results:
        monkeypatch.setattr(control_panel, "run_pipeline", lambda *args, _result=result, **kwargs: {**common, **_result})
        assert control_panel.run_operation(tmp_path, "daily", day=date(2026, 12, 1), controls={}, entries=[]) == 0
        yield _status(tmp_path), _status(tmp_path, "q1_control_status.csv")


def test_a_q1_error_leaves_data_status_with_the_next_finished_q1_step(tmp_path, monkeypatch):
    clean = {"q1_inputs_recorded": 0, "q1_message": "", "q1_input_issues": 0}
    failed = {"q1_input_issues": 1, "q1_error": "The Q1 step failed. A damaged file"}
    seen = [q1["Q1 Status"] for _, q1 in _operations(tmp_path, monkeypatch, clean, failed, clean, failed)]
    assert seen == ["Ready", failed["q1_error"], "Ready", failed["q1_error"]]
    # A Q1 operation that is no Q1 step, such as a fit, does not say that the step works again.
    monkeypatch.setattr(control_panel, "_dispatch", lambda *args, **kwargs: ("Fitted", {"q1_model": "q1-b0"}))
    control_panel.run_operation(tmp_path, "fit-q1", day=date(2026, 12, 1), controls={}, entries=[])
    assert _status(tmp_path, "q1_control_status.csv")["Q1 Status"] == failed["q1_error"]


def test_data_status_names_the_active_ensemble_and_the_candidate(tmp_path, monkeypatch):
    first, second = "v40-ensemble-20261214-0000000000000001", "v40-ensemble-20270215-0000000000000002"

    def rows(*pairs):
        # A Ridge candidate has the status Candidate too; it is not the ensemble Candidate.
        return [{"model_version": "v3-ridge-1", "status": "Candidate"},
                *({"model_version": version, "status": status} for version, status in pairs)]

    results = [{"ensemble_status": "3 forecasts", **model_registry.ensemble_names(rows(*pairs))} for pairs in (
        [(first, "Active ensemble")], [(first, "Active ensemble"), (second, "Candidate")],
        [(first, "Retired"), (second, "Active ensemble")], [(first, "Retired")])]
    # The control file of v5.4.0 and earlier kept the Active ensemble under this key.
    results.insert(0, {"ensemble_status": "3 forecasts", "ensemble_candidate": first})
    seen = [(status["Active Ensemble"], status["Ensemble Candidate"]) for status, _ in _operations(
        tmp_path, monkeypatch, *({**result, "q1_message": ""} for result in results))]
    assert seen == [(first, ""), (first, "None"), (first, f"{second} (Candidate)"), (second, "None"), ("None", "None")]


def test_provider_failure_preserves_last_good_and_survives_offline_status(tmp_path, monkeypatch):
    output = tmp_path / control_panel.CURRENT_OUTPUT
    output.mkdir(parents=True)
    previous = output / "daily_forecasts.csv"
    recorded = b"row_type,update_state,source_observed_at_utc\nstatus,ready,2026-12-01T22:00:00+00:00\n"
    previous.write_bytes(recorded)
    secret = "test-do-not-print"
    monkeypatch.setenv(control_panel.API_KEY_ENV, secret)

    def dispatch(data, operation, day, controls, entries, *, confirmed):
        if operation == "force":
            raise ValueError(f"Provider rejected {secret}")
        return "Offline rebuild complete", {"source_through": "2026-12-01"}

    monkeypatch.setattr(control_panel, "_dispatch", dispatch)
    args = {"day": date(2026, 12, 1), "controls": {}, "entries": []}
    assert control_panel.run_operation(tmp_path, "force", **args) == 1
    assert (output / "daily_forecasts_last_good.csv").read_bytes() == recorded
    assert "error" in previous.read_text()
    assert control_panel.run_operation(tmp_path, "rebuild", **args) == 0
    with (output / "control_status.csv").open(newline="") as handle:
        status = {row["item"]: row["value"] for row in csv.DictReader(handle)}
    assert status["Data Completeness"] == "Stale"
    assert secret not in (output / "operation_log.csv").read_text()


def test_only_a_run_that_wrote_the_trial_records_clears_their_failure(tmp_path):
    import json
    import time

    from nba_win_estimator.balldontlie import RequestUsage

    def held(details):
        control_panel._record(tmp_path, "Backup Database", "Success", "Done", RequestUsage(), time.monotonic(), details, {})
        return json.loads((tmp_path / "control_details.json").read_bytes())

    assert held({"rare_error": "Not written"})["rare_error"]
    assert "rare_error" in held({"backup_problems": []})
    values = held({"rare_written": True})
    assert "rare_error" not in values and "rare_written" not in values
