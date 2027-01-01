"""The private file of everything typed beside the lines: odds, the winner, the handicap, market lines, marks, roster changes.

``data/market/market.sqlite3`` is separate from the forecast journal and only this module writes it. One append-only
table holds every entry as a numbered revision of its ``kind`` and ``key``, with the time it was saved. A correction, an
end and a withdrawal are new revisions; nothing is ever updated or deleted, and two triggers refuse it. Older versions of
the app never look into the folder, so they work with the same data directory as before.
"""

import json
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .current_data import utc_datetime
from .demo_guard import refuse_on_demo

FOLDER, FILE = "market", "market.sqlite3"
VERSION = 1
TIMEOUT = 10.0  # Seconds to wait for a save of another tab or for a backup.

OWN, OTHER, CLOSE = "own", "other", "close"  # My bookmaker, the market line, closing values.
MARK, ROSTER, FACTS = "mark", "roster", "facts"
SETTING, DISMISSED, SOURCE, STEP = "setting", "dismissed", "source", "step"
CHECKED = "checked"  # I looked at my line and at a fetched one again because of a large gap.
KINDS = (OWN, OTHER, CLOSE, MARK, ROSTER, FACTS, SETTING, DISMISSED, SOURCE, STEP, CHECKED)
IDENTITY = ("fixture_id", "game_date", "away_team_id", "home_team_id")

_COLUMNS = "id, kind, key, revision, recorded_at_utc, body"
_SCHEMA = """
CREATE TABLE entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    key TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    recorded_at_utc TEXT NOT NULL,
    body TEXT NOT NULL,
    UNIQUE (kind, key, revision)
)
"""


class MarketError(ValueError):
    """The file cannot be read or written, or a value is wrong; the text says why in plain words."""


class Changed(MarketError):
    """Another tab saved something in the meantime."""


@dataclass(frozen=True, slots=True)
class Entry:
    id: int
    kind: str
    key: str
    revision: int
    recorded_at: datetime
    body: Mapping


@dataclass(frozen=True, slots=True)
class Change:
    """A new revision. ``replaces`` is the revision the writer saw, 0 for a new entry."""

    kind: str
    key: str
    body: Mapping
    replaces: int = 0


def store_path(data_dir: Path) -> Path:
    return Path(data_dir) / FOLDER / FILE


def game_key(game: Mapping) -> str:
    """One game on one NBA date: a game moved to another date is another key, so nothing typed counts for it."""
    return "|".join(str(game.get(name) or "") for name in IDENTITY)


def text(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


def _json(body: Mapping) -> str:
    return json.dumps(body, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


def _connect(path: Path, mode: str) -> sqlite3.Connection:
    connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode={mode}", uri=True, timeout=TIMEOUT, isolation_level=None)
    try:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version > VERSION:
            raise MarketError(f"{path.name} was written by a newer version of the app (format {version}). Update the app; "
                              "nothing was changed.")
    except BaseException:
        connection.close()
        raise
    return connection


def _plain(path: Path, error: sqlite3.Error) -> MarketError:
    if "locked" in str(error) or "busy" in str(error):
        return MarketError("The file with your odds is busy. Wait a moment and try again; nothing was saved.")
    return MarketError(f"The file with your odds {path} could not be used: {error}")


def _entry(row: Sequence) -> Entry:
    try:
        return Entry(row[0], row[1], row[2], row[3], utc_datetime(row[4]), json.loads(row[5]))
    except (ValueError, TypeError) as error:
        raise MarketError(f"A row of the file with your odds is damaged ({row[0]}, {row[1]})") from error


def _has_table(connection: sqlite3.Connection) -> bool:
    return connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'entries'").fetchone() is not None


def read(path: Path, *, read_only: bool = False) -> tuple[Entry, ...]:
    """Every revision in the order it was saved; nothing when there is no file yet.

    The file is opened for writing although nothing is written: SQLite must be able to undo a save that a crash cut
    short. The Demo asks for ``read_only``.
    """
    if not path.is_file():
        return ()
    try:
        with closing(_connect(path, "ro" if read_only else "rw")) as connection:
            if not _has_table(connection):
                return ()
            return tuple(map(_entry, connection.execute(f"SELECT {_COLUMNS} FROM entries ORDER BY id")))
    except sqlite3.Error as error:
        raise _plain(path, error) from error


def read_or_empty(path: Path, *, read_only: bool = False) -> tuple[Entry, ...]:
    """The entries, or nothing when the file cannot be read: for a reader that must go on, where another one says so."""
    try:
        return read(path, read_only=read_only)
    except (MarketError, OSError):
        return ()


def latest(entries: Iterable[Entry], kind: str) -> dict[str, Entry]:
    """The newest revision of every key of one kind."""
    return {entry.key: entry for entry in sorted((entry for entry in entries if entry.kind == kind),
                                                 key=lambda entry: entry.revision)}


def setting(entries: Iterable[Entry], name: str, default: object = None) -> object:
    entry = latest(entries, SETTING).get(name)
    return default if entry is None else entry.body.get("value")


def setting_change(entries: Iterable[Entry], name: str, value: object) -> Change:
    entry = latest(entries, SETTING).get(name)
    return Change(SETTING, name, {"value": value}, entry.revision if entry else 0)


def _create(connection: sqlite3.Connection) -> None:
    connection.execute(_SCHEMA)
    for action in ("UPDATE", "DELETE"):
        connection.execute(f"CREATE TRIGGER entries_no_{action.lower()} BEFORE {action} ON entries "
                           "BEGIN SELECT RAISE(ABORT, 'entries is append-only'); END")
    connection.execute(f"PRAGMA user_version = {VERSION}")


def save(path: Path, changes: Iterable[Change], *, now: datetime) -> tuple[Entry, ...]:
    """Append all ``changes`` in one transaction, or none. An entry equal to the newest revision is not saved again."""
    changes = list(changes)
    if not changes:
        return ()
    refuse_on_demo()
    if unknown := {change.kind for change in changes} - set(KINDS):
        raise ValueError(f"Unknown kind of entry: {sorted(unknown)}")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with closing(_connect(path, "rwc")) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                saved = _append(connection, changes, now)
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
    except sqlite3.Error as error:
        raise _plain(path, error) from error
    return saved


def _append(connection: sqlite3.Connection, changes: Sequence[Change], now: datetime) -> tuple[Entry, ...]:
    if not _has_table(connection):
        _create(connection)
    saved = []
    for change in changes:
        newest = connection.execute(f"SELECT {_COLUMNS} FROM entries WHERE kind = ? AND key = ? ORDER BY revision DESC "
                                    "LIMIT 1", (change.kind, change.key)).fetchone()
        revision, body = newest[3] if newest else 0, _json(change.body)
        if newest and newest[5] == body:
            continue
        if revision != change.replaces:
            raise Changed("This was changed in another tab. Look at it again; nothing was saved.")
        cursor = connection.execute(
            "INSERT INTO entries (kind, key, revision, recorded_at_utc, body) VALUES (?, ?, ?, ?, ?)",
            (change.kind, change.key, revision + 1, text(now), body))
        saved.append(_entry((cursor.lastrowid, change.kind, change.key, revision + 1, text(now), body)))
    return tuple(saved)


def create(path: Path, entries: Iterable[Entry]) -> None:
    """A new file with these entries and their own times, for the Demo. An existing file is left as it is."""
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(_connect(path, "rwc")) as connection:
        connection.execute("BEGIN IMMEDIATE")
        _create(connection)
        connection.executemany(
            "INSERT INTO entries (kind, key, revision, recorded_at_utc, body) VALUES (?, ?, ?, ?, ?)",
            [(entry.kind, entry.key, entry.revision, text(entry.recorded_at), _json(entry.body)) for entry in entries])
        connection.execute("COMMIT")


def backup(source: Path, target: Path) -> None:
    """Copy the file with SQLite's own backup and check the copy."""
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with closing(_connect(source, "rw")) as origin, closing(sqlite3.connect(target)) as copy:
            origin.backup(copy)
            if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise MarketError(f"The backup of {source.name} did not pass its check")
    except sqlite3.Error as error:
        raise _plain(source, error) from error
