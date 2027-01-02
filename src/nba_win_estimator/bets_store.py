"""The private file behind the My bets page: my coupons, their results, my money and what the page showed me.

``data/bets/bets.sqlite3`` is separate from the forecast journal and only this module writes it. One append-only table
holds every entry as a numbered revision of its ``kind`` and ``key``. A correction, a withdrawal and a removal are new
revisions; nothing is ever updated or deleted, and two triggers refuse it.

A save is one transaction. It names the revision that each entry replaces, so a second browser tab with an older page
is told that something changed instead of overwriting it, and the same form sent twice is saved once. The programs
before this page never look into the folder.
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

FOLDER, FILE = "bets", "bets.sqlite3"
VERSION = 1
TIMEOUT = 10.0  # Seconds to wait for a save of another tab or for a backup.

COUPON, RESULT, MONEY, BALANCE = "coupon", "result", "money", "balance"
LINE, CHECK, PROPOSAL, READING, SETTING = "line", "check", "proposal", "reading", "setting"
VIEW = "view"  # My own view of a game before tipoff. Versions before v5.11.0 never look at this kind.
KINDS = (COUPON, RESULT, MONEY, BALANCE, LINE, CHECK, PROPOSAL, READING, SETTING, VIEW)
ACCOUNT = (COUPON, RESULT, MONEY, BALANCE)  # What the balance is computed from.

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


class BetsError(ValueError):
    """The bets file cannot be read or written; the text says why in plain words."""


class Changed(BetsError):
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
    """A new revision. ``replaces`` is the revision the page showed, 0 for a new entry."""

    kind: str
    key: str
    body: Mapping
    replaces: int = 0


def bets_path(data_dir: Path) -> Path:
    return data_dir / FOLDER / FILE


def text(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


def _json(body: Mapping) -> str:
    return json.dumps(body, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


def _connect(path: Path, mode: str) -> sqlite3.Connection:
    connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode={mode}", uri=True, timeout=TIMEOUT, isolation_level=None)
    try:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version > VERSION:
            raise BetsError(f"{path.name} was written by a newer version of the app (format {version}). Update the app; "
                            "nothing was changed.")
    except BaseException:
        connection.close()
        raise
    return connection


def _plain(path: Path, error: sqlite3.Error) -> BetsError:
    if "locked" in str(error) or "busy" in str(error):
        return BetsError("The bets file is busy. Wait a moment and try again; nothing was saved.")
    return BetsError(f"The bets file {path} could not be used: {error}")


def _entry(row: Sequence) -> Entry:
    return Entry(row[0], row[1], row[2], row[3], utc_datetime(row[4]), json.loads(row[5]))


def read(path: Path, *, read_only: bool = False) -> tuple[Entry, ...]:
    """Every entry in the order it was saved; empty when there is no file yet.

    The file is opened for writing unless ``read_only`` is set, although nothing is written: SQLite must be able to
    undo a save that a crash cut short.
    """
    if not path.is_file():
        return ()
    try:
        with closing(_connect(path, "ro" if read_only else "rw")) as connection:
            if not _has_table(connection):
                return ()
            return tuple(map(_entry, connection.execute(
                "SELECT id, kind, key, revision, recorded_at_utc, body FROM entries ORDER BY id")))
    except sqlite3.Error as error:
        raise _plain(path, error) from error


def _has_table(connection: sqlite3.Connection) -> bool:
    return connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'entries'").fetchone() is not None


def _create(connection: sqlite3.Connection) -> None:
    connection.execute(_SCHEMA)
    for action in ("UPDATE", "DELETE"):
        connection.execute(f"CREATE TRIGGER entries_no_{action.lower()} BEFORE {action} ON entries "
                           "BEGIN SELECT RAISE(ABORT, 'entries is append-only'); END")
    connection.execute(f"PRAGMA user_version = {VERSION}")


def save(path: Path, changes: Iterable[Change], *, now: datetime, seen: int | None = None) -> tuple[Entry, ...]:
    """Append all ``changes`` or none.

    ``seen`` is the newest account entry (``account_id``) that the page was drawn with. Give it when what is saved
    depends on all coupons and payments, as a confirmed balance does: then a newer one refuses the save.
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
                saved = _append(connection, changes, now, seen)
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
    except sqlite3.Error as error:
        raise _plain(path, error) from error
    return saved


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


def _append(connection: sqlite3.Connection, changes: Sequence[Change], now: datetime,
            seen: int | None) -> tuple[Entry, ...]:
    if not _has_table(connection):
        _create(connection)
    saved, repeated = [], 0
    for change in changes:
        latest = connection.execute(
            "SELECT id, kind, key, revision, recorded_at_utc, body FROM entries WHERE kind = ? AND key = ? "
            "ORDER BY revision DESC LIMIT 1", (change.kind, change.key)).fetchone()
        revision, body = latest[3] if latest else 0, _json(change.body)
        if revision == change.replaces + 1 and latest[5] == body:
            saved.append(_entry(latest))  # The same form sent twice.
            repeated += 1
            continue
        if revision != change.replaces:
            raise Changed("This entry was changed in another tab. Look at it again; nothing was saved.")
        saved.append((change.kind, change.key, revision + 1, text(now), body))
    if repeated == len(changes):
        return tuple(saved)
    if seen is not None and _account_id(connection) != seen:
        raise Changed("Your coupons or payments were changed in another tab. Check the numbers again; nothing was saved.")
    for index, row in enumerate(saved):
        if not isinstance(row, Entry):
            cursor = connection.execute(
                "INSERT INTO entries (kind, key, revision, recorded_at_utc, body) VALUES (?, ?, ?, ?, ?)", row)
            saved[index] = _entry((cursor.lastrowid, *row))
    return tuple(saved)


def _account_id(connection: sqlite3.Connection) -> int:
    marks = ", ".join("?" * len(ACCOUNT))
    return connection.execute(f"SELECT COALESCE(MAX(id), 0) FROM entries WHERE kind IN ({marks})", ACCOUNT).fetchone()[0]


def account_id(entries: Iterable[Entry]) -> int:
    return max((entry.id for entry in entries if entry.kind in ACCOUNT), default=0)


def latest(entries: Iterable[Entry], kind: str) -> dict[str, Entry]:
    """The newest revision of every entry of one kind, by key, in the order they were first saved."""
    found: dict[str, Entry] = {}
    for entry in entries:
        if entry.kind == kind and (entry.key not in found or entry.revision > found[entry.key].revision):
            found[entry.key] = entry
    return found


def first_saved(entries: Iterable[Entry], kind: str) -> dict[str, datetime]:
    """When each entry of a kind was first saved: a correction does not change it."""
    return {entry.key: entry.recorded_at for entry in entries if entry.kind == kind and entry.revision == 1}


def setting(entries: Iterable[Entry], name: str, default):
    """The value of a setting in force after ``entries``."""
    entry = latest(entries, SETTING).get(name)
    return default if entry is None else entry.body["value"]


def setting_change(entries: Iterable[Entry], name: str, value) -> Change | None:
    """The change that stores a setting, or None when it already has this value."""
    entry = latest(entries, SETTING).get(name)
    if entry is not None and entry.body["value"] == value:
        return None
    return Change(SETTING, name, {"value": value}, entry.revision if entry else 0)


def backup(source: Path, target: Path) -> None:
    """A checked copy of the bets file, taken while the app may be using it."""
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with closing(_connect(source, "rw")) as original, closing(sqlite3.connect(target)) as copied:
            original.backup(copied)
            if copied.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise BetsError("The copy of the bets file failed its integrity check")
            if _has_table(copied):
                copied.execute("SELECT COUNT(*) FROM entries").fetchone()
    except sqlite3.Error as error:
        raise _plain(source, error) from error
