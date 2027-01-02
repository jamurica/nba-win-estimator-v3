"""The second copy of the backup: checked, at most once a week, and nothing is ever deleted or overwritten."""

import hashlib
import json
from datetime import UTC, date, datetime, timedelta

import pytest

from nba_win_estimator import control_panel, market_store, second_copy
from nba_win_estimator.second_copy import CopyError

NOW = datetime(2026, 12, 29, 10, tzinfo=UTC)
WEEK = timedelta(days=7)


@pytest.fixture
def drive(tmp_path):
    (tmp_path / "project" / "data").mkdir(parents=True)
    (tmp_path / "drive").mkdir()
    return tmp_path / "drive"


@pytest.fixture
def folder(drive):
    return drive.parent / "project" / "data"


def backup(folder, name, content=b"journal"):
    made = folder / "backups" / f"journal_and_models_{name}"
    (made / "models").mkdir(parents=True)
    (made / "journal.sqlite3").write_bytes(content)
    (made / "models" / "a.json").write_bytes(b"{}")
    sums = {name: hashlib.sha256((made / name).read_bytes()).hexdigest() for name in ("journal.sqlite3", "models/a.json")}
    (made / "receipt.json").write_text(json.dumps({"sha256": sums, "problems": []}), encoding="utf-8")
    return made


def choose(folder, drive, now=NOW):
    path = market_store.store_path(folder)
    entries = market_store.read(path) if path.is_file() else ()
    market_store.save(path, [market_store.setting_change(entries, second_copy.FOLDER, str(drive) if drive else "")], now=now)


def tree(folder):
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def test_without_a_folder_nothing_happens(folder):
    backup(folder, "1")
    before = tree(folder)
    assert second_copy.step(folder, NOW) == {} and tree(folder) == before


def test_the_newest_backup_is_copied_and_checked_at_most_once_a_week(folder, drive):
    backup(folder, "1")
    new = backup(folder, "2")
    (folder / "backups" / "journal_and_models_3").mkdir()  # Without its receipt it is no backup.
    choose(folder, drive)
    assert "every checksum is right" in second_copy.step(folder, NOW)["second_copy"]
    assert tree(drive / new.name) == tree(new) and [path.name for path in drive.iterdir()] == [new.name]
    backup(folder, "4")
    assert second_copy.step(folder, NOW + WEEK - timedelta(minutes=1)) == {} and len(list(drive.iterdir())) == 1
    assert "journal_and_models_4" in second_copy.step(folder, NOW + WEEK)["second_copy"] and len(list(drive.iterdir())) == 2
    assert "already has the newest backup" in second_copy.step(folder, NOW + 2 * WEEK)["second_copy"]


def test_a_missing_drive_is_said_and_tried_again(folder, drive):
    backup(folder, "1")
    choose(folder, drive / "away")
    told = second_copy.step(folder, NOW)
    assert "is not there" in told["second_copy"] and not (drive / "away").exists()
    (drive / "away").mkdir()
    assert "saved in" in second_copy.step(folder, NOW + timedelta(days=1))["second_copy"]


def test_a_copy_that_differs_is_an_error_and_nothing_is_deleted(folder, drive, monkeypatch):
    new = backup(folder, "1")
    choose(folder, drive)
    monkeypatch.setattr(second_copy, "copyfile", lambda source, target: target.write_bytes(b"damaged"))
    told = second_copy.step(folder, NOW)
    assert "differ from the backup" in told["second_copy_error"]
    kept, = drive.iterdir()
    assert ".part-" in kept.name and not (drive / new.name).exists()
    monkeypatch.undo()
    assert "saved in" in second_copy.step(folder, NOW + timedelta(seconds=1))["second_copy"] and kept.is_dir()


def test_a_damaged_backup_is_not_passed_on(folder, drive):
    new = backup(folder, "1")
    (new / "journal.sqlite3").write_bytes(b"rotten")
    choose(folder, drive)
    assert "second_copy_error" in second_copy.step(folder, NOW)


def test_a_folder_of_that_name_is_never_overwritten(folder, drive):
    new = backup(folder, "1")
    (drive / new.name).mkdir()
    (drive / new.name / "mine.txt").write_text("keep")
    choose(folder, drive)
    second_copy.step(folder, NOW)
    assert (drive / new.name / "mine.txt").read_text() == "keep" and tree(drive / f"{new.name}-2") == tree(new)


def test_a_copy_that_is_there_already_is_not_made_twice(folder, drive):
    new = backup(folder, "1")
    second_copy.copy(new, drive, NOW)
    assert second_copy.copy(new, drive, NOW) == drive / new.name and len(list(drive.iterdir())) == 1


@pytest.mark.parametrize("name", ["../outside.txt", "C:/outside.txt"])
def test_a_receipt_cannot_lead_outside(folder, drive, name):
    new = backup(folder, "1")
    (new / "receipt.json").write_text(json.dumps({"sha256": {name: "0"}}), encoding="utf-8")
    with pytest.raises(CopyError):
        second_copy.copy(new, drive, NOW)
    assert not list(drive.iterdir())


def test_a_full_disk_is_said(folder, drive, monkeypatch):
    backup(folder, "1")
    choose(folder, drive)

    def full(source, target):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(second_copy, "copyfile", full)
    assert "No space left" in second_copy.step(folder, NOW)["second_copy_error"]


def test_the_folder_must_exist_and_stand_outside_the_project(folder, drive):
    assert second_copy.check_folder(f' "{drive}" ', folder) == str(drive) and second_copy.check_folder(" ", folder) == ""
    for wrong in ("backup", str(drive / "none"), str(folder), str(folder.parent)):
        with pytest.raises(CopyError):
            second_copy.check_folder(wrong, folder)
    assert second_copy.same_drive(str(drive), folder)


@pytest.mark.parametrize("operation", ["daily", "rebuild"])
def test_only_daily_update_copies_and_says_so(folder, drive, monkeypatch, operation):
    backup(folder, "1")
    choose(folder, drive)
    monkeypatch.setattr(control_panel, "run_pipeline", lambda *args, **more: {
        "message": "", "upcoming_forecasts": 0, "settled_forecasts": 0, "conflicts": 0, "manual_issues": 0})
    message, _ = control_panel._dispatch(folder, operation, date(2026, 12, 29), {}, [], confirmed=False)
    assert ("Second copy of" in message) == (operation == "daily") == bool(list(drive.iterdir()))


def test_a_copy_that_is_gone_is_made_again(folder, drive):
    new = backup(folder, "1")
    choose(folder, drive)
    second_copy.step(folder, NOW)
    (drive / new.name / "journal.sqlite3").unlink()  # Another stick with the same letter, or a file that was lost.
    assert "saved in" in second_copy.step(folder, NOW + WEEK)["second_copy"]
    assert "already has the newest backup" in second_copy.step(folder, NOW + 2 * WEEK)["second_copy"]


def test_a_backup_that_is_not_complete_is_not_praised(folder, drive):
    made = backup(folder, "1")
    receipt = json.loads((made / "receipt.json").read_text(encoding="utf-8"))
    (made / "receipt.json").write_text(json.dumps({**receipt, "problems": ["journal.sqlite3: not saved"]}), encoding="utf-8")
    choose(folder, drive)
    assert "is not complete: journal.sqlite3: not saved" in second_copy.step(folder, NOW)["second_copy"]


@pytest.mark.parametrize("sums", [{}, {"/outside.txt": "0"}, {"C:outside.txt": "0"}])
def test_a_receipt_without_files_or_with_a_root_is_refused(folder, drive, sums):
    made = backup(folder, "1")
    (made / "receipt.json").write_text(json.dumps({"sha256": sums}), encoding="utf-8")
    choose(folder, drive)
    assert "second_copy_error" in second_copy.step(folder, NOW) and not list(drive.iterdir())


def test_a_damaged_backup_leaves_no_half_copy_behind(folder, drive):
    made = backup(folder, "1")
    (made / "journal.sqlite3").write_bytes(b"rotten")
    choose(folder, drive)
    for day in range(3):
        assert "itself is damaged" in second_copy.step(folder, NOW + timedelta(days=day))["second_copy_error"]
    assert not list(drive.iterdir())


def test_the_long_form_of_a_windows_path_is_not_taken(folder):
    with pytest.raises(CopyError):
        second_copy.check_folder(f"\\\\?\\{folder}", folder)
