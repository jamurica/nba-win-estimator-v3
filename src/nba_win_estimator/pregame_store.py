"""Every line that a fetch before the games brought, as the bookmakers showed it. No line of mine is kept here.

The table ``quotes`` stands in the same private file as the typed odds, ``data/market/market.sqlite3``, so every backup
has it. Older versions of the app never read it. It is append-only, and two triggers refuse anything else. One row is one
of three things:

- ``games``: the games of an NBA date at the source, with the names that the odds do not carry;
- ``fetch``: one bookmaker was asked at one time, and how it went;
- ``lines``: what that bookmaker showed for one of my games: ``{market: [[line, over or home, under or away, main, age]]}``,
  where the age is how many minutes ago the newer of the two odds was set.
"""

import json
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .current_data import utc_datetime
from .market_store import MarketError, _connect, _json, _plain, text

GAMES, FETCH, LINES = "games", "fetch", "lines"
_SCHEMA = """
CREATE TABLE quotes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL CHECK (kind IN ('games', 'fetch', 'lines')),
    game_date TEXT NOT NULL,
    fetched_at_utc TEXT NOT NULL,
    bookmaker TEXT NOT NULL,
    game TEXT NOT NULL,
    body TEXT NOT NULL,
    UNIQUE (kind, game_date, fetched_at_utc, bookmaker, game)
)
"""


@dataclass(frozen=True, slots=True)
class Row:
    kind: str
    day: str  # The NBA date.
    at: datetime  # When the answer had arrived.
    bookmaker: str
    game: str  # market_store.game_key of my game; empty for the other two kinds.
    body: object


def _has_table(connection: sqlite3.Connection) -> bool:
    return connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'quotes'").fetchone() is not None


def read(path: Path, *, day: str | None = None, read_only: bool = False) -> tuple[Row, ...]:
    """Every row, or those of one NBA date, in the order they were saved."""
    if not path.is_file():
        return ()
    try:
        with closing(_connect(path, "ro" if read_only else "rw")) as connection:
            if not _has_table(connection):
                return ()
            found = connection.execute(
                "SELECT kind, game_date, fetched_at_utc, bookmaker, game, body FROM quotes "
                f"{'WHERE game_date = ? ' if day else ''}ORDER BY id", (day,) if day else ()).fetchall()
    except sqlite3.Error as error:
        raise _plain(path, error) from error
    try:
        return tuple(Row(kind, date, utc_datetime(at), book, game, json.loads(body)) for kind, date, at, book, game, body in found)
    except (ValueError, TypeError) as error:
        raise MarketError(f"A fetched line in {path.name} is damaged") from error


def save(path: Path, rows: Iterable[Row]) -> None:
    """Append all rows in one transaction, or none."""
    rows = [(row.kind, row.day, text(row.at), row.bookmaker, row.game, _json(row.body)) for row in rows]
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with closing(_connect(path, "rwc")) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                if not _has_table(connection):
                    connection.execute(_SCHEMA)
                    for action in ("UPDATE", "DELETE"):
                        connection.execute(f"CREATE TRIGGER quotes_no_{action.lower()} BEFORE {action} ON quotes "
                                           "BEGIN SELECT RAISE(ABORT, 'quotes is append-only'); END")
                connection.executemany("INSERT INTO quotes (kind, game_date, fetched_at_utc, bookmaker, game, body) "
                                       "VALUES (?, ?, ?, ?, ?, ?)", rows)
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
    except sqlite3.Error as error:
        raise _plain(path, error) from error
