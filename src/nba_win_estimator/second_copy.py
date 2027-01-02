"""A second copy of the newest backup in a folder on another drive, made by Daily Update at most once every 7 days.

It copies a backup that exists and makes none itself. Every file of the copy is read back and compared with the checksums
in the receipt of the backup. Nothing is ever deleted or overwritten, there or here: a copy that was interrupted keeps its
name with ``.part`` in it, and a folder of the same name with other content gets a second one beside it.
"""

import hashlib
import json
import os
from collections.abc import Sequence
from datetime import datetime, timedelta
from pathlib import Path, PureWindowsPath
from shutil import copyfile

from . import market_store
from .current_data import utc_datetime
from .market_store import STEP, Change, Entry, MarketError

FOLDER = "second_copy_folder"  # A setting in the market file; empty at the start.
LAST = "second_copy"
EVERY = timedelta(days=7)
RECEIPT = "receipt.json"


class CopyError(ValueError):
    """The copy was not made or is not complete; the text says why."""


def folder_of(entries: Sequence[Entry]) -> str:
    return str(market_store.setting(entries, FOLDER, "") or "")


def check_folder(text: str, data_dir: Path) -> str:
    """The folder as it is stored; CopyError when it cannot be used. Empty switches the copy off."""
    text = text.strip().strip('"')
    if not text:
        return ""
    path = Path(text)
    if text.startswith(("\\\\?\\", "\\\\.\\")) or not path.is_absolute():
        raise CopyError("Write the whole path, for example E:\\NBA backup")
    if not path.is_dir():
        raise CopyError(f"The folder {path} does not exist. Create it first, and connect the drive")
    data, project, real = Path(data_dir).resolve(), Path(data_dir).resolve().parent, path.resolve()
    if real == data or data in real.parents or real == project or project in real.parents:
        raise CopyError("This folder is inside the project. A second copy belongs on another drive")
    return str(path)


def same_drive(text: str, data_dir: Path) -> bool:
    """Whether the copy would be lost together with the original."""
    try:
        return os.stat(text).st_dev == os.stat(data_dir).st_dev
    except OSError:
        return False


def newest_backup(data_dir: Path) -> Path | None:
    """The newest folder of 9 Backup Database that has its receipt."""
    found = [path for path in (Path(data_dir) / "backups").glob("journal_and_models_*") if (path / RECEIPT).is_file()]
    return max(found, key=lambda path: path.name, default=None)


def _sum(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while part := stream.read(1 << 20):
            digest.update(part)
    return digest.hexdigest()


def _checksums(backup: Path) -> dict[str, str]:
    try:
        receipt = json.loads((backup / RECEIPT).read_bytes())
        found = {str(name): str(value) for name, value in receipt["sha256"].items()}
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise CopyError(f"The receipt of the backup {backup.name} cannot be read ({type(error).__name__})") from None
    if not found:
        raise CopyError(f"The receipt of the backup {backup.name} names no file. Make a new one with 9 Backup Database")
    if any(PureWindowsPath(name).drive or PureWindowsPath(name).root or ".." in PureWindowsPath(name).parts for name in found):
        raise CopyError(f"The receipt of the backup {backup.name} names a file outside of it")
    return {**found, RECEIPT: _sum(backup / RECEIPT)}


def _wrong(folder: Path, sums: dict[str, str]) -> list[str]:
    return [name for name, value in sums.items() if not (folder / name).is_file() or _sum(folder / name) != value]


def problems_of(backup: Path) -> list[str]:
    """What the backup itself could not save, in the words of its receipt."""
    try:
        found = json.loads((backup / RECEIPT).read_bytes()).get("problems") or []
    except (OSError, ValueError, AttributeError):
        return []
    return list(map(str, found)) if isinstance(found, list) else []


def is_there(backup: Path, folder: Path) -> bool:
    """Whether the folder still holds a right copy of this backup."""
    sums = _checksums(backup)
    return any(path.is_dir() and not _wrong(path, sums) for path in sorted(folder.glob(f"{backup.name}*")) if ".part" not in path.name)


def copy(backup: Path, folder: Path, now: datetime) -> Path:
    """Copy one backup and check every file. Returns where the copy is, also when a right one was there already."""
    sums = _checksums(backup)
    if wrong := _wrong(backup, sums):  # Looked at first, so that a damaged backup leaves no half copy behind every day.
        raise CopyError(f"The backup {backup.name} itself is damaged, first {wrong[0]}. Make a new one with 9 Backup Database")
    for number in range(1, 100):
        target = folder / (backup.name if number == 1 else f"{backup.name}-{number}")
        if not target.exists():
            break
        if target.is_dir() and not _wrong(target, sums):
            return target
    else:
        raise CopyError(f"{folder} already holds 99 copies with the name {backup.name}")
    part = folder / f"{target.name}.part-{now:%Y%m%dT%H%M%S}"
    part.mkdir()
    for name in sums:
        (part / name).parent.mkdir(parents=True, exist_ok=True)
        copyfile(backup / name, part / name)
    if wrong := _wrong(part, sums):
        raise CopyError(f"{len(wrong)} {'file' if len(wrong) == 1 else 'files'} of the second copy differ from the backup {backup.name}, first "
                        f"{wrong[0]}. The incomplete copy stays in {part}")
    part.rename(target)
    return target


def step(data_dir: Path, now: datetime) -> dict[str, str]:
    """The step of Daily Update: what it says under ``second_copy``, or what went wrong under ``second_copy_error``. It never
    raises."""
    path = market_store.store_path(data_dir)
    try:
        entries = market_store.read(path) if path.is_file() else ()
        text = folder_of(entries)
        if not text:
            return {}
        held, backup = market_store.latest(entries, STEP).get(LAST), newest_backup(data_dir)
        last = held.body if held is not None and held.body.get("folder") == text else {}
        if last and timedelta(0) <= now - utc_datetime(last["at_utc"]) < EVERY:
            return {}
        if backup is None:
            return {"second_copy": "There is no backup yet for the second copy. Run 9 Backup Database"}
        if not Path(text).is_dir():
            return {"second_copy": f"No second copy was made, because {text} is not there. Connect the drive; the next Daily Update tries again"}
        if backup.name == last.get("backup") and is_there(backup, Path(text)):
            return {"second_copy": f"The second copy already has the newest backup, {backup.name}. Make a new one with 9 Backup Database"}
        target = copy(backup, Path(text), now)
        market_store.save(path, [Change(STEP, LAST, {"at_utc": market_store.text(now), "folder": text, "backup": backup.name},
                                        held.revision if held else 0)], now=now)
        lacks = problems_of(backup)
        return {"second_copy": f"Second copy of {backup.name} saved in {target}, every checksum is right" + (
            f". But the backup itself is not complete: {'; '.join(lacks)}. Make a new one with 9 Backup Database" if lacks else "")}
    except CopyError as error:
        return {"second_copy_error": f"The second copy failed. {error}"}
    except (MarketError, OSError, ValueError, KeyError, TypeError) as error:
        return {"second_copy_error": f"The second copy failed. {error}"}
