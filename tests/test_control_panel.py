import csv
from datetime import date

import pytest

from nba_win_estimator import app_inputs, control_panel


def test_full_refresh_requires_explicit_confirmation(tmp_path, monkeypatch, capsys):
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
