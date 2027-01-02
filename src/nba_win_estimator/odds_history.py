"""Downloaded price histories: what each bookmaker offered at any moment before a game. Read only, no network.

A folder holds ``markets.json.gz``, ``games/*.json.gz`` and ``history/<fixture>.json.gz`` with
``books[bookmaker][market][outcome][player] = [[time, price, open, largest stake], ...]``. A price holds until the next row.
Every line is a market of its own. Player markets are not read here.

The prices are private: this module returns them, and nothing in the repository may hold one.

    python -m nba_win_estimator.odds_history --history <folder> --output <private folder outside the repository>

writes one compact file per game, so that the study does not read the large files again.
"""

import argparse
import gzip
import json
import os
import pickle
from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np

from . import odds_source
from .current_data import utc_datetime
from .market_store import MarketError
from .market_values import FULL, Q1, check_line
from .odds_source import LAST_HOUR, SAME_MOMENT, SourceGame

MARKETS = (FULL, *Q1)  # Those that the gap rule compares.
WORKERS = 6


def load(path: Path) -> object:
    with gzip.open(path, "rt", encoding="utf-8") as file:
        return json.load(file)


def read_markets(root: Path) -> dict[str, list]:
    """The markets of the gap rule by their number: market, line, outcome of over, outcome of under."""
    found = odds_source.market_map(load(root / "markets.json.gz"))
    kept = {}
    for number, (market, line, over, under) in found.items():
        if market not in MARKETS:
            continue
        try:
            kept[number] = [market, check_line(line, market), over, under]
        except (MarketError, ValueError):  # A line that the program would not accept either.
            continue
    return kept


def read_games(root: Path) -> list[SourceGame]:
    """Every finished NBA game of the download, oldest first. A postponed game is there once, at the time it was played."""
    rows = [row for path in sorted((root / "games").glob("*.json.gz")) for row in load(path)]
    games = {game.id: game for game in odds_source.nba_games(rows)}
    return sorted(games.values(), key=lambda game: (game.start, game.id))


@dataclass(frozen=True, slots=True)
class Side:
    """The prices of one side of one line, oldest first."""

    at: np.ndarray  # Seconds since 1970, UTC.
    price: np.ndarray
    open: np.ndarray

    def state(self, moments: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Price and whether it could be bet at each moment: the last row at or before it."""
        place = np.searchsorted(self.at, moments, side="right") - 1
        known = place >= 0
        return np.where(known, self.price[place], np.nan), known & self.open[place]


def side_of(rows: object, before: float) -> Side | None:
    """The rows of one side from before a moment, in either order of time. Unreadable rows are left out."""
    found = []
    for row in rows if isinstance(rows, list) else ():
        try:
            at, price = utc_datetime(str(row[0])).timestamp(), odds_source._number(row[1])
            active = row[2] is True
        except (ValueError, TypeError, IndexError):
            continue
        if at < before:
            found.append((at, price or 0.0, active and price is not None and price > 1))
    if not found:
        return None
    if found[0][0] > found[-1][0]:  # Newest first. Rows of one moment keep the order in which they happened.
        found.reverse()
    found.sort(key=lambda row: row[0])
    return Side(*(np.asarray(values) for values in zip(*found, strict=True)))


@dataclass(frozen=True, slots=True)
class Quotes:
    """All lines of one market at one bookmaker at several moments: arrays of lines x moments."""

    lines: np.ndarray
    first: np.ndarray
    second: np.ndarray
    open: np.ndarray  # Both sides could be bet.

    @property
    def main(self) -> np.ndarray:
        """The place of the main line at each moment: the open line whose two odds are closest to each other, of equal ones
        the lowest, as ``pregame.main_quote`` takes it without a mark. -1 when nothing is open."""
        apart = np.where(self.open, np.round(np.abs(self.first - self.second), 6), np.inf)
        return np.where(self.open.any(axis=0), apart.argmin(axis=0), -1)

    def nearest(self, line: np.ndarray) -> np.ndarray:
        """The place of the open line nearest to ``line`` at each moment, of two equally near the one with the closer odds,
        as ``pregame.Offer.nearest``. -1 when nothing is open."""
        away = np.where(self.open, np.round(np.abs(self.lines[:, None] - line), 6), np.inf)
        apart = np.where(self.open & (away == away.min(axis=0)), np.abs(self.first - self.second), np.inf)
        return np.where(self.open.any(axis=0), apart.argmin(axis=0), -1)

    def at(self, place: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Line and both odds of one place per moment; NaN where it is -1."""
        columns, known = np.arange(len(place)), place >= 0
        return tuple(np.where(known, values, np.nan) for values in (
            self.lines[place], self.first[place, columns], self.second[place, columns]))

    def over(self) -> np.ndarray:
        """The chance of over of every line with the margin taken out in proportion."""
        return fair_over(self.first, self.second)


def fair_over(first: np.ndarray, second: np.ndarray) -> np.ndarray:
    """``market_values.fair_chances`` for arrays: the chance of the first side."""
    with np.errstate(divide="ignore", invalid="ignore"):
        return 1 / first / (1 / first + 1 / second)


@dataclass(frozen=True, slots=True)
class Ladder:
    """Every line of one market at one bookmaker with its prices before the start, lowest line first."""

    lines: np.ndarray
    first: tuple[Side, ...]
    second: tuple[Side, ...]

    def quotes(self, moments: np.ndarray) -> Quotes:
        moments = np.asarray(moments, dtype=float)
        one, two = ([side.state(moments) for side in sides] for sides in (self.first, self.second))
        return Quotes(self.lines, np.stack([row[0] for row in one]), np.stack([row[0] for row in two]),
                      np.stack([a[1] & b[1] for a, b in zip(one, two, strict=True)]))

    @property
    def moments(self) -> np.ndarray:
        """Every moment at which something changed."""
        return np.unique(np.concatenate([side.at for side in (*self.first, *self.second)]))

    def closing(self, cut: float) -> Quotes | None:
        """The lines that could be bet until the last minute before ``cut``, with their last prices, as one moment.

        The rule of ``odds_source.closes``: a line counts while both sides are open, the last such moment must lie within
        an hour of ``cut``, and lines taken down within a minute of the last one count with it.
        """
        until, one, two = (np.full(len(self.lines), np.nan) for _ in range(3))
        for place, (first, second) in enumerate(zip(self.first, self.second, strict=True)):
            moments = np.unique(np.concatenate([first.at, second.at]))
            moments = moments[moments < cut]
            if not len(moments):
                continue
            (a, a_open), (b, b_open) = first.state(moments), second.state(moments)
            both = np.flatnonzero(a_open & b_open)
            if len(both):
                last = both[-1]
                until[place] = moments[last + 1] if last + 1 < len(moments) else cut
                one[place], two[place] = a[last], b[last]
        late = until >= cut - LAST_HOUR.total_seconds()
        if not late.any():
            return None
        kept = late & (until >= np.nanmax(until) - SAME_MOMENT.total_seconds())
        return Quotes(self.lines, one[:, None], two[:, None], kept[:, None])


def ladders(book: Mapping, markets: Mapping[str, Sequence], before: float) -> dict[str, Ladder]:
    """The ladders of one bookmaker for one game from prices before a moment. A line that never had two sides is left out."""
    found: dict[str, dict[float, tuple[Side, Side]]] = {}
    for number, outcomes in book.items() if isinstance(book, Mapping) else ():
        if number not in markets or not isinstance(outcomes, Mapping):
            continue
        market, line, over, under = markets[number]
        sides = [side_of((outcomes.get(name) or {}).get("0"), before) for name in (over, under)]
        if None not in sides:
            held = found.setdefault(market, {})
            if line in held:
                raise ValueError(f"Two market numbers for one {market} line")
            held[line] = tuple(sides)
    return {market: Ladder(np.asarray(sorted(lines), dtype=float), *zip(*(lines[line] for line in sorted(lines)), strict=True))
            for market, lines in found.items()}


@dataclass(frozen=True, slots=True)
class GameHistory:
    """One game with the ladders of each bookmaker, by bookmaker and market."""

    game: SourceGame
    books: Mapping[str, Mapping[str, Ladder]]

    @property
    def cut(self) -> float:
        """The planned start, or the real one when that is earlier. No price from this moment on is kept."""
        return self.game.cut.timestamp()


def read_history(root: Path, game: SourceGame, markets: Mapping[str, Sequence]) -> GameHistory | None:
    """The history of a game; None when the download has none."""
    path = root / "history" / f"{game.id}.json.gz"
    if not path.is_file():
        return None
    books = load(path).get("books") or {}
    return GameHistory(game, {name: ladders(book, markets, game.cut.timestamp()) for name, book in books.items()})


# --- The private cache -----------------------------------------------------------------------------------------


def _plain(history: GameHistory) -> dict:
    """Only arrays and texts, so that a file does not depend on where the classes live."""
    def sides(rows: Iterable[Side]) -> list[tuple]:
        return [(side.at, side.price, side.open) for side in rows]

    game = history.game
    return {"game": (game.id, game.day, game.home, game.away, game.start, game.real_start),
            "books": {name: {market: (one.lines, sides(one.first), sides(one.second)) for market, one in book.items()}
                      for name, book in history.books.items()}}


def _store(job: tuple[Path, SourceGame, dict, Path]) -> bool:
    root, game, markets, output = job
    history = read_history(root, game, markets)
    if history is None:
        return False
    path = output / f"{game.day.isoformat()}_{game.id}.pkl"
    path.write_bytes(pickle.dumps(_plain(history), protocol=pickle.HIGHEST_PROTOCOL))
    return True


def in_repository(path: Path) -> bool:
    """Whether a folder lies inside a Git working tree, where a price must never be written."""
    return any((parent / ".git").exists() for parent in (path.resolve(), *path.resolve().parents))


def build_cache(root: Path, output: Path, workers: int = WORKERS) -> tuple[int, int]:
    """One file per game in ``output``. Returns the games and those with a history."""
    if in_repository(output):
        raise ValueError("Prices may not be written inside a repository")
    output.mkdir(parents=True, exist_ok=True)
    markets, games = read_markets(root), read_games(root)
    with ProcessPoolExecutor(workers) as pool:
        stored = sum(pool.map(_store, [(root, game, markets, output) for game in games], chunksize=16))
    return len(games), stored


def read_cache(path: Path) -> GameHistory:
    """A file that ``build_cache`` wrote on this computer."""
    body = pickle.loads(path.read_bytes())
    return GameHistory(SourceGame(*body["game"]), {name: {
        market: Ladder(lines, *(tuple(Side(*side) for side in sides) for sides in (first, second)))
        for market, (lines, first, second) in book.items()} for name, book in body["books"].items()})


def cached(output: Path, first: date = date.min, last: date = date.max) -> list[Path]:
    """The stored games of these NBA dates, oldest first."""
    return [path for path in sorted(output.glob("*.pkl")) if first.isoformat() <= path.name[:10] <= last.isoformat()]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--history", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=min(WORKERS, os.cpu_count() or 1))
    args = parser.parse_args(argv)
    games, stored = build_cache(args.history, args.output, args.workers)
    print(f"{games} finished games, {stored} with a history")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
