"""What goes wrong inside an operation is named, and a file that another program holds does not stop it."""

import errno
import json
import sys
import threading
import time
from pathlib import Path

import pytest
from season_world import SeasonWorld

from nba_win_estimator import control_panel, daily_forecast, data, v41_market
from nba_win_estimator.forecast_ledger import write_csv

DAY = "2027-01-08"


@pytest.fixture
def world(tmp_path, monkeypatch):
    return SeasonWorld(tmp_path, monkeypatch)


def _raise(error):
    def fail(*args, **options):
        raise error
    return fail


def test_only_an_update_with_forecasts_says_something_new_about_the_candidate(world, monkeypatch):
    """The gate step keeps the earlier reason when the operation issued no forecasts, so it has to be told."""
    told, real = [], daily_forecast._gate_status
    monkeypatch.setattr(daily_forecast, "_gate_status", lambda *args, forecasting, **options: (
        told.append(forecasting), real(*args, forecasting=forecasting, **options))[1])
    world.daily("2027-01-08")
    world.run("rebuild")
    monkeypatch.setattr(daily_forecast, "validate_live_history", _raise(data.DataValidationError("An invented gap")))
    world.run()
    assert told == [True, False, False]


@pytest.fixture
def locks(monkeypatch):
    """File names that another program holds: Windows refuses to replace them. Each may be let go after some tries."""
    held, replace = {}, Path.replace

    def refuse(self, target):
        name = Path(target).name
        if held.get(name, 0) > 0:
            held[name] -= 1
            raise PermissionError(errno.EACCES, "Access is denied", str(self), 5, str(target))
        return replace(self, target)

    monkeypatch.setattr(Path, "replace", refuse)
    monkeypatch.setattr(data, "LOCK_WAIT_SECONDS", 0.2, raising=False)
    return held


ALWAYS = 10**9


# --- N50: a failed drift check, gate or T2 step ----------------------------------------------------------------------


@pytest.mark.parametrize(("module", "name", "says"), [
    (daily_forecast, "write_drift_warnings", "The drift warnings were not computed"),
    (daily_forecast, "gate_step", "The ensemble gate was not evaluated"),
    (v41_market, "write_t2_views", "The T2 prices were not exported"),
])
def test_a_failed_step_turns_the_update_into_a_review_and_is_named(world, monkeypatch, module, name, says):
    world.daily("2027-01-06")
    assert world.daily("2027-01-07") == world.ids("2027-01-07") and world.status == "Success"

    def fail(*args, **kwargs):
        raise ValueError("a made-up fault")

    with monkeypatch.context() as patch:
        patch.setattr(module, name, fail)
        assert world.daily(DAY) == world.ids(DAY)  # The forecasts are issued all the same.
        assert world.status == "Review" and says in world.message and "a made-up fault" in world.message
        if name == "write_t2_views":
            assert world.run("market") == 0 and world.status == "Review" and says in world.message
    assert world.daily("2027-01-09") == world.ids("2027-01-09")
    assert world.status == "Success" and says not in world.message  # Only while it fails.


# --- N18: an export that another program has open ---------------------------------------------------------------------


def test_a_file_that_is_let_go_within_a_moment_is_written(tmp_path, locks):
    path = tmp_path / "view.csv"
    write_csv(path, ("a",), [{"a": 1}])
    locks["view.csv"] = 2
    write_csv(path, ("a",), [{"a": 2}])
    assert path.read_text(encoding="utf-8") == "a\n2\n"


def test_a_file_that_stays_locked_is_named(tmp_path, locks):
    path = tmp_path / "view.csv"
    locks["view.csv"] = ALWAYS
    with pytest.raises(PermissionError, match="view.csv.*another program") as raised:
        write_csv(path, ("a",), [{"a": 1}])
    assert "Errno" not in str(raised.value) and not list(tmp_path.glob("*.tmp"))


def test_an_open_export_neither_stops_the_forecasts_nor_stays_unnamed(tmp_path_factory, world, monkeypatch, locks):
    """Every kind of export: a view written before the forecasts, the slate itself, and a file written last."""
    world.daily("2027-01-06")
    world.daily("2027-01-07")
    before = {name: (world.exports / name).read_bytes() for name in ("forecast_journal.csv", "daily_forecasts.csv")}
    held = ("results_queue.csv", "forecast_journal.csv", "daily_forecasts.csv", "market_journal.csv",
            "model_registry.csv", "live_quality.json")
    locks.update(dict.fromkeys(held, ALWAYS))
    assert world.daily(DAY) == world.ids(DAY)
    assert world.status == "Review" and all(name in world.message for name in held), world.message
    assert "Close" in world.message and "drift_warnings.csv" not in world.message
    assert all((world.exports / name).read_bytes() == content for name, content in before.items())
    assert {row["game_date"] for row in world.table("daily_ensemble_forecasts.csv")} >= {DAY}  # The others are new.
    journal = world.journal

    locks.clear()
    world.daily(DAY, hour=18)  # The next update writes them.
    assert world.status == "Success" and "results_queue.csv" not in world.message
    assert (world.exports / "forecast_journal.csv").read_bytes() != before["forecast_journal.csv"]

    # The journal is the one of a computer without a locked file.
    free = SeasonWorld(tmp_path_factory.mktemp("free"), monkeypatch)
    for day in ("2027-01-06", "2027-01-07", DAY):
        free.daily(day)
    for part in ("forecasts", "results", "fixtures"):
        assert getattr(journal, part) == getattr(free.journal, part), part


def test_an_export_let_go_during_the_update_is_written_at_its_end(world, locks):
    world.daily("2027-01-06")
    locks["results_queue.csv"] = 8  # More tries than one write makes.
    world.daily("2027-01-07")
    assert world.status == "Success" and "results_queue.csv" not in world.message
    assert all(row["actual_home_score"] for row in world.table("results_queue.csv") if row["game_date"] == "2027-01-06")


def test_a_locked_status_file_is_named_on_the_last_line_of_the_run(world, locks):
    """The message itself is stored in these files, so the line that the app and the console show names them."""
    world.daily("2027-01-06")
    locks.update({"control_status.csv": ALWAYS, "operation_log.csv": ALWAYS})
    assert world.daily("2027-01-07") == world.ids("2027-01-07")
    last = world.output.strip().splitlines()[-1]
    assert last.startswith("Review | ") and "control_status.csv" in last and "operation_log.csv" in last


def test_an_error_is_recorded_although_an_export_is_locked(world, locks):
    world.daily("2027-01-06")
    locks.update({"daily_forecasts.csv": ALWAYS, "operation_log.csv": ALWAYS})
    world.at("2027-01-07T17:00")
    world.patch.setattr(control_panel, "run_pipeline", lambda *args, **kwargs: (_ for _ in ()).throw(ValueError("no answer")))
    assert world.run() == 1
    assert world.status == "Error" and "no answer" in world.message and "daily_forecasts.csv" in world.message


@pytest.mark.skipif(sys.platform != "win32", reason="Only Windows refuses to replace an open file")
def test_a_file_opened_by_a_real_program(tmp_path):
    path = tmp_path / "view.csv"
    write_csv(path, ("a",), [{"a": 1}])
    stream = path.open(encoding="utf-8")
    threading.Timer(0.3, stream.close).start()
    write_csv(path, ("a",), [{"a": 2}])  # It waits for the reader.
    assert stream.closed and path.read_text(encoding="utf-8") == "a\n2\n"
    with path.open(encoding="utf-8"), pytest.raises(PermissionError, match="another program"):
        started = time.monotonic()
        write_csv(path, ("a",), [{"a": 3}])
    assert time.monotonic() - started < 10


# --- N21: a backup that lacks a registered model file -----------------------------------------------------------------


def _backup(world, day="2027-01-06"):
    world.at(f"{day}T19:00")
    assert world.run("backup") == 0
    folder = max((world.path / "backups").glob("journal_and_models_*"))
    return folder, json.loads((folder / "receipt.json").read_text(encoding="utf-8"))


@pytest.fixture
def complete(world, monkeypatch):
    """A season whose frozen v3 parameters are in place, as every real data directory has them."""
    path = world.path / control_panel.MODEL_PARAMETERS
    path.parent.mkdir(parents=True)
    path.write_text("{}", encoding="utf-8")
    world.daily("2027-01-06")
    return world


def test_a_complete_backup_is_verified(complete):
    folder, receipt = _backup(complete)
    assert complete.status == "Success" and complete.message.startswith("Verified backup saved in ")
    assert receipt["problems"] == [] and len(list((folder / control_panel.REGISTRY_DIR / "artifacts").iterdir())) == 2


@pytest.mark.parametrize("fault", ["missing", "damaged", "parameters", "registry"])
def test_a_backup_says_which_registered_model_file_is_missing(complete, fault):
    folder = complete.path / control_panel.REGISTRY_DIR
    first, second = sorted((folder / "artifacts").iterdir())
    if fault == "missing":
        first.unlink()
        lacks = f"{first.name} is missing"
    elif fault == "damaged":
        first.write_bytes(first.read_bytes() + b" ")
        lacks = f"{first.name} is damaged"
    elif fault == "parameters":
        (complete.path / control_panel.MODEL_PARAMETERS).unlink()
        lacks = "model_parameters.json is missing"
    else:
        (folder / "registry.json").unlink()
        lacks = "registry.json is missing"
    saved, receipt = _backup(complete)
    assert complete.status == "Review" and "Verified" not in complete.message
    assert lacks in complete.message and any(lacks in problem for problem in receipt["problems"])
    # What is there is saved all the same.
    assert (saved / control_panel.REGISTRY_DIR / "artifacts" / second.name).is_file()
    assert any(name.startswith("forecast_ledger.sqlite3/") for name in receipt["sha256"])
