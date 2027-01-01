"""The file behind Season in View: the simulated chances of every day and what the season really gave.

``data/season/season.sqlite3`` is separate from the forecast journal and only the season step writes it. One append-only
table holds every entry as a numbered revision of its ``kind`` and ``key``; nothing is ever updated or deleted, and two
triggers refuse it. Older versions of the app never look into the folder, so they work with the same data directory.
"""

import json
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from contextlib import closing
from datetime import datetime
from pathlib import Path

from .current_data import utc_datetime
from .market_store import Change, Entry, _create, _has_table, _json, text

FOLDER, FILE = "season", "season.sqlite3"
VERSION = 1
TIMEOUT = 10.0  # Seconds to wait for a backup.

DAY, OUTCOME, SPLIT = "day", "outcome", "split"  # Chances of a date, the real end, the parts of an M5b forecast.
# The same date with the strength of the market in it, or why not. Versions before v5.11.0 never look at this kind.
STRENGTH_OF_DAY = "strength"
KINDS = (DAY, OUTCOME, SPLIT, STRENGTH_OF_DAY)
_COLUMNS = "id, kind, key, revision, recorded_at_utc, body"

__all__ = ("Change", "Entry", "SeasonError")


class SeasonError(ValueError):
    """The file cannot be read or written; the text says why in plain words."""


def store_path(data_dir: Path) -> Path:
    return Path(data_dir) / FOLDER / FILE


def day_key(season: int, day: object) -> str:
    return f"{season}|{day}"


def _connect(path: Path, mode: str) -> sqlite3.Connection:
    connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode={mode}", uri=True, timeout=TIMEOUT, isolation_level=None)
    try:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version > VERSION:
            raise SeasonError(f"{path.name} was written by a newer version of the app (format {version}). Update the app; "
                              "nothing was changed.")
    except BaseException:
        connection.close()
        raise
    return connection


def _plain(path: Path, error: sqlite3.Error) -> SeasonError:
    if "locked" in str(error) or "busy" in str(error):
        return SeasonError("The file with the season simulation is busy. Try again in a moment; nothing was saved.")
    return SeasonError(f"The file with the season simulation {path} could not be used: {error}")


def _entry(row: Sequence) -> Entry:
    try:
        return Entry(row[0], row[1], row[2], row[3], utc_datetime(row[4]), json.loads(row[5]))
    except (ValueError, TypeError) as error:
        raise SeasonError(f"A row of the file with the season simulation is damaged ({row[0]}, {row[1]})") from error


def read(path: Path, kind: str, *, read_only: bool = False) -> dict[str, Entry]:
    """The newest revision of every key of one kind, in the order of the keys; nothing when there is no file yet."""
    if not path.is_file():
        return {}
    try:
        with closing(_connect(path, "ro" if read_only else "rw")) as connection:
            if not _has_table(connection):
                return {}
            rows = connection.execute(f"SELECT {_COLUMNS} FROM entries WHERE kind = ? ORDER BY key, revision", (kind,))
            return {row[2]: _entry(row) for row in rows}
    except sqlite3.Error as error:
        raise _plain(path, error) from error


def has(path: Path, kind: str, key: str) -> bool:
    """Whether a key is saved, without reading what it holds."""
    if not path.is_file():
        return False
    try:
        with closing(_connect(path, "rw")) as connection:
            return _has_table(connection) and connection.execute(
                "SELECT 1 FROM entries WHERE kind = ? AND key = ? LIMIT 1", (kind, key)).fetchone() is not None
    except sqlite3.Error as error:
        raise _plain(path, error) from error


def save(path: Path, changes: Iterable[tuple[str, str, Mapping]], *, now: datetime) -> int:
    """Append a new revision of each (kind, key, body) that differs from the newest one; all of them or none."""
    changes = list(changes)
    if unknown := {kind for kind, _, _ in changes} - set(KINDS):
        raise ValueError(f"Unknown kind of entry: {sorted(unknown)}")
    if not changes:
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    saved = 0
    try:
        with closing(_connect(path, "rwc")) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                if not _has_table(connection):
                    _create(connection)
                for kind, key, body in changes:
                    newest = connection.execute("SELECT revision, body FROM entries WHERE kind = ? AND key = ? "
                                                "ORDER BY revision DESC LIMIT 1", (kind, key)).fetchone()
                    if newest and newest[1] == _json(body):
                        continue
                    connection.execute(
                        "INSERT INTO entries (kind, key, revision, recorded_at_utc, body) VALUES (?, ?, ?, ?, ?)",
                        (kind, key, newest[0] + 1 if newest else 1, text(now), _json(body)))
                    saved += 1
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
    except sqlite3.Error as error:
        raise _plain(path, error) from error
    return saved


def create(path: Path, entries: Iterable[tuple[str, str, datetime, Mapping]]) -> None:
    """A new file with these entries and their own times, for the Demo. An existing file is left as it is."""
    if path.exists():
        return
    for kind, key, moment, body in entries:
        save(path, [(kind, key, body)], now=moment)


def backup(source: Path, target: Path) -> None:
    """Copy the file with SQLite's own backup and check the copy."""
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with closing(_connect(source, "rw")) as origin, closing(sqlite3.connect(target)) as copy:
            origin.backup(copy)
            if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise SeasonError(f"The backup of {source.name} did not pass its check")
    except sqlite3.Error as error:
        raise _plain(source, error) from error
