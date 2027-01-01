"""The file behind the Matchups page: the player forecasts before each game, what the players did, and my player lines.

``data/matchups/matchups.sqlite3`` is separate from the forecast journal and only this module writes it. One append-only
table holds every entry as a numbered revision of its ``kind`` and ``key``. A new forecast of the same game, a corrected
line and a withdrawal are new revisions; nothing is ever updated or deleted, and two triggers refuse it. Older versions
of the app never look into the folder, so they work with the same data directory as before.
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

FOLDER, FILE = "matchups", "matchups.sqlite3"
VERSION = 1
TIMEOUT = 10.0  # Seconds to wait for a save of the page or for a backup.

GAME, RESULT, LINE, EVALUATION = "game", "result", "line", "evaluation"
KINDS = (GAME, RESULT, LINE, EVALUATION)
IDENTITY = ("fixture_id", "game_date", "home_team_id", "away_team_id")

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


class MatchupsError(ValueError):
    """The file cannot be read or written; the text says why in plain words."""


class Changed(MatchupsError):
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
    return data_dir / FOLDER / FILE


def game_key(game: Mapping) -> str:
    """The same game in every version of the app: fixture, NBA date and both teams."""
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
            raise MatchupsError(f"{path.name} was written by a newer version of the app (format {version}). Update the "
                                "app; nothing was changed.")
    except BaseException:
        connection.close()
        raise
    return connection


def _plain(path: Path, error: sqlite3.Error) -> MatchupsError:
    if "locked" in str(error) or "busy" in str(error):
        return MatchupsError("The file with the player forecasts is busy. Wait a moment and try again; nothing was saved.")
    return MatchupsError(f"The file with the player forecasts {path} could not be used: {error}")


def _entry(row: Sequence) -> Entry:
    return Entry(row[0], row[1], row[2], row[3], utc_datetime(row[4]), json.loads(row[5]))


def _has_table(connection: sqlite3.Connection) -> bool:
    return connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'entries'").fetchone() is not None


def read(path: Path, kind: str, keys: Iterable[str] | None = None) -> tuple[Entry, ...]:
    """Every revision of one kind in the order it was saved, of the given keys only when there are any.

    The file is opened for writing although nothing is written: SQLite must be able to undo a save that a crash cut
    short.
    """
    query = f"SELECT {_COLUMNS} FROM entries WHERE kind = ?"
    if keys is None:
        rows = _rows(path, query, [(kind,)])
    else:
        rows = _rows(path, f"{query} AND key = ?", [(kind, key) for key in sorted(set(keys))])
    return tuple(sorted(map(_entry, rows), key=lambda entry: entry.id))


def _rows(path: Path, query: str, arguments: Iterable[tuple]) -> list[tuple]:
    if not path.is_file():
        return []
    try:
        with closing(_connect(path, "rw")) as connection:
            if not _has_table(connection):
                return []
            return [row for values in arguments for row in connection.execute(query, values)]
    except sqlite3.Error as error:
        raise _plain(path, error) from error


def read_keys(path: Path, kind: str) -> set[str]:
    """The keys of one kind without their bodies, which are large for whole games."""
    return {row[0] for row in _rows(path, "SELECT DISTINCT key FROM entries WHERE kind = ?", [(kind,)])}


def read_latest(path: Path, kind: str, keys: Iterable[str]) -> dict[str, Entry]:
    """The newest revision of the given keys. The earlier revisions are not read."""
    query = f"SELECT {_COLUMNS} FROM entries WHERE kind = ? AND key = ? ORDER BY revision DESC LIMIT 1"
    return {row[2]: _entry(row) for row in _rows(path, query, [(kind, key) for key in sorted(set(keys))])}


def latest(entries: Iterable[Entry]) -> dict[str, Entry]:
    """The newest revision of every key."""
    return {entry.key: entry for entry in sorted(entries, key=lambda entry: entry.revision)}


def before(entries: Iterable[Entry], moments: Mapping[str, datetime]) -> dict[str, Entry]:
    """The last revision of every key saved before its moment, for example before tipoff."""
    return latest(entry for entry in entries if entry.key in moments and entry.recorded_at < moments[entry.key])


def _create(connection: sqlite3.Connection) -> None:
    connection.execute(_SCHEMA)
    for action in ("UPDATE", "DELETE"):
        connection.execute(f"CREATE TRIGGER entries_no_{action.lower()} BEFORE {action} ON entries "
                           "BEGIN SELECT RAISE(ABORT, 'entries is append-only'); END")
    connection.execute(f"PRAGMA user_version = {VERSION}")


def save(path: Path, changes: Iterable[Change], *, now: datetime) -> tuple[Entry, ...]:
    """Append all ``changes`` in one transaction, or none. An entry equal to the newest revision is not saved again.

    Returns what was added.
    """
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
            raise Changed("This entry was changed in another tab. Look at it again; nothing was saved.")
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
                raise MatchupsError(f"The backup of {source.name} did not pass its check")
    except sqlite3.Error as error:
        raise _plain(source, error) from error
