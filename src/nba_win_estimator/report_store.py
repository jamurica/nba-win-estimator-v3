"""Every injury report that I took over: its time, what it said, and the statuses that were saved from it.

The table ``reports`` stands in the same private file as the typed odds, ``data/market/market.sqlite3``, so every backup has
it. Older versions of the app never read it. It is append-only, and two triggers refuse anything else. One row is one report
for one NBA date. Its body holds

- ``teams``: for each team of tonight how the report had it (``submitted``, ``waiting``, ``empty``, ``absent``);
- ``rows``: each player it named, with status, reason and the listed player he was taken for, or an empty text;
- ``players``: by fixture, side and player the saved status and whether it is mine (``hand``) or that of the report;
- ``names``: what I answered about a name that was not clear.
"""

import json
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .current_data import utc_datetime
from .demo_guard import refuse_on_demo
from .market_store import MarketError, _connect, _json, _plain, text

_SCHEMA = """
CREATE TABLE reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    game_date TEXT NOT NULL,
    report_at_utc TEXT NOT NULL,
    saved_at_utc TEXT NOT NULL,
    body TEXT NOT NULL
)
"""


_PARTS = {"teams": dict, "rows": list, "players": dict, "names": dict}  # What every stored report has.


@dataclass(frozen=True, slots=True)
class Taken:
    """One report that was taken over."""

    day: str
    at: datetime  # The time printed on it.
    saved_at: datetime
    body: Mapping


def _has_table(connection: sqlite3.Connection) -> bool:
    return connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'reports'").fetchone() is not None


def read(path: Path, *, day: str | None = None, read_only: bool = False) -> tuple[Taken, ...]:
    """Every report, or those of one NBA date, in the order they were taken over."""
    if not path.is_file():
        return ()
    try:
        with closing(_connect(path, "ro" if read_only else "rw")) as connection:
            if not _has_table(connection):
                return ()
            found = connection.execute(f"SELECT game_date, report_at_utc, saved_at_utc, body FROM reports {'WHERE game_date = ? ' if day else ''}"
                                       "ORDER BY id", (day,) if day else ()).fetchall()
    except sqlite3.Error as error:
        raise _plain(path, error) from error
    try:
        taken = tuple(Taken(date, utc_datetime(at), utc_datetime(saved), json.loads(body)) for date, at, saved, body in found)
        if any(not isinstance(one.body[name], kind) for one in taken for name, kind in _PARTS.items()):
            raise TypeError("a part of it has another form")
        return taken
    except (ValueError, TypeError, KeyError) as error:
        raise MarketError(f"A stored injury report in {path.name} is damaged") from error


def save(path: Path, taken: Taken) -> None:
    """Append one report. The same one with the same content is not saved twice."""
    refuse_on_demo()
    row = taken.day, text(taken.at), text(taken.saved_at), _json(taken.body)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with closing(_connect(path, "rwc")) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                if not _has_table(connection):
                    connection.execute(_SCHEMA)
                    for action in ("UPDATE", "DELETE"):
                        connection.execute(f"CREATE TRIGGER reports_no_{action.lower()} BEFORE {action} ON reports "
                                           "BEGIN SELECT RAISE(ABORT, 'reports is append-only'); END")
                last = connection.execute("SELECT report_at_utc, body FROM reports WHERE game_date = ? ORDER BY id DESC LIMIT 1",
                                          (taken.day,)).fetchone()
                if last != (row[1], row[3]):
                    connection.execute("INSERT INTO reports (game_date, report_at_utc, saved_at_utc, body) VALUES (?, ?, ?, ?)", row)
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
    except sqlite3.Error as error:
        raise _plain(path, error) from error
