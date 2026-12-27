"""Games and bookmaker lines for the handicap study (Stage 16). Research only, see docs/HANDICAP_PROTOCOL.md.

Dataset A gives one line of unknown source per game, dataset B the lines and prices of ten named bookmakers. Neither
has a time stamp. Handicaps are stored as the home margin they imply: +7.5 means that the home team gives 7.5 points.
Nothing in this module looks at who won or covered; the final scores are only read and checked against each other.
"""

from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from .market_history_data import american_to_decimal, read_dataset, sha256
from .market_history_data import join as join_canonical

DATASET_B = {
    "name": "Kaggle dataset B",
    "kaggle_slug": "ehallmar/nba-historical-stats-and-betting-data",
    "kaggle_url": "https://www.kaggle.com/datasets/ehallmar/nba-historical-stats-and-betting-data",
    "licence": "not verified by the maintainer; raw rows stay local",
    "archive_sha256": "9f8546195539588c38c5bd71d2fb13de96db1da1359d6e8b311715853147b4dd",
    "line_timing": "no time stamps",
}
FILES = {
    "nba_betting_money_line.csv": "a5c6c8adba3c38e4760f1babebca807f4ca147809d90f45d27cfe203664a3662",
    "nba_betting_spread.csv": "2be5d5834a4ecb2a4df5e44dc942679a9b08458d16a03169c193b1e43e77c40b",
    "nba_betting_totals.csv": "6b7a005dfa6c05aa697268c9d46c5ca7a538476c6589daea7f1cb1735e265c85",
    "nba_games_all.csv": "d0c34fafba78b4b6521be2fb11bdd0d9795905c314174e2a5bb6296bb2972b04",
}
# NBA team numbers run from 1610612737 in this order. Moved clubs keep their number (Seattle is OKC, New Jersey BKN).
_CODES = ("ATL BOS CLE NOP CHI DAL DEN GSW HOU LAC LAL MIA MIL MIN BKN NYK ORL IND PHI PHX POR SAC SAS OKC TOR UTA MEM "
          "WAS DET CHA").split()
TEAM_NUMBERS = {str(1610612737 + i): code for i, code in enumerate(_CODES)}
# The fixed order that also breaks ties between bookmakers. Sportsbetting repeats BetOnline line for line and is left out.
BOOKS = ("Pinnacle Sports", "5Dimes", "Bookmaker", "BetOnline", "Bovada", "JustBet", "Intertops", "YouWager", "Heritage")
CLONE = "Sportsbetting"
PINNACLE = BOOKS.index("Pinnacle Sports")
FIRST_SEASON_A, FIRST_CANONICAL = 2008, 2019
# Regular-season games away from the home venue before 2018-19, by date and pair. The canonical history marks later ones.
NEUTRAL = {(date.fromisoformat(day), frozenset(pair.split())) for day, pair in (
    ("2011-03-04", "BKN TOR"), ("2011-03-05", "BKN TOR"), ("2013-01-17", "DET NYK"), ("2014-01-16", "ATL BKN"),
    ("2014-11-12", "MIN HOU"), ("2015-01-15", "MIL NYK"), ("2015-12-03", "SAC BOS"), ("2016-01-14", "ORL TOR"),
    ("2017-01-12", "PHX DAL"), ("2017-01-12", "DEN IND"), ("2017-01-14", "PHX SAS"), ("2017-12-07", "BKN OKC"),
    ("2017-12-09", "BKN MIA"), ("2018-01-11", "PHI BOS"))}

MIN_OTHERS = 3  # other bookmakers needed for a median
BOOK_MARGIN = (1.0, 1.10)  # sum of the two implied probabilities
TOTAL_RANGE = (150.0, 260.0)  # full game; totals of one half are far below
REVERSED_GAP, REVERSED_FIT = 3.0, 1.5
CONTRADICTION_P, CONTRADICTION_POINTS = 0.60, 4.0
MIN_CURVE_ROWS = 500


# --- Games -----------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Game:
    """One game of dataset A. ``line`` is the home margin of the handicap; odds are decimal."""

    season: int
    day: date
    home: str
    away: str
    home_score: int
    away_score: int
    regular: bool
    neutral: bool
    score_check: str  # agrees, differs or no second source
    line: float | None
    total: float | None
    odds_home: float | None
    odds_away: float | None
    fixture_id: str | None  # canonical game ID from 2018-19

    @property
    def key(self) -> tuple[date, str, str]:
        return self.day, self.home, self.away

    @property
    def margin(self) -> int:
        return self.home_score - self.away_score

    @property
    def points(self) -> int:
        return self.home_score + self.away_score

    @property
    def in_cohort(self) -> bool:
        """Regular season, home venue, a handicap and no contradicting final score."""
        return self.regular and not self.neutral and self.line is not None and self.score_check != "differs"


def _rows(path: Path) -> Iterable[dict]:
    with path.open(encoding="utf-8", newline="") as stream:
        yield from csv.DictReader(stream)


def read_scores_b(folder: Path) -> tuple[dict, set, dict]:
    """Final scores of dataset B by (date, home, away), scores without a date, and every regular-season game ID.

    Dataset B leaves the date of every October game empty. Those scores are matched by season, teams and score only.
    """
    sides: dict[str, dict[str, dict]] = defaultdict(dict)
    for row in _rows(folder / "nba_games_all.csv"):
        if row["season_type"] in ("Regular Season", "Playoffs") \
                and int(row["season_year"]) >= 2006 and row["team_id"] in TEAM_NUMBERS:
            sides[row["game_id"]]["home" if row["is_home"] == "t" else "away"] = row
    scores, undated, ids = {}, set(), {}
    for game_id, both in sides.items():
        if len(both) != 2:
            continue
        home, away = both["home"], both["away"]
        season, teams = int(home["season_year"]) + 1, (TEAM_NUMBERS[home["team_id"]], TEAM_NUMBERS[away["team_id"]])
        score = (int(float(home["pts"])), int(float(away["pts"]))) if home["pts"] and away["pts"] else None
        if not home["game_date"]:
            undated.add((season, teams, score))
            continue
        key = (date.fromisoformat(home["game_date"]), *teams)
        if score is not None:
            scores[key] = score
        if home["season_type"] == "Regular Season":
            ids[game_id] = (key, season)
    return scores, undated, ids


def build_games(rows: Sequence, history: Iterable, scores_b: Mapping, undated: set = frozenset()) -> list[Game]:
    """Dataset A in date order, checked against dataset B before 2018-19 and the canonical history from then on."""
    joined, _ = join_canonical(rows, history)
    canonical = {row["dataset_row"]: row for row in joined}
    games = []
    for row in rows:
        key = (row.game_date, row.home_team_id, row.away_team_id)
        known = canonical.get(row.row)
        if row.season_end_year >= FIRST_CANONICAL:
            neutral = known["neutral_site"] if known else False
            check = "no second source" if known is None else "agrees" if known["score_agrees"] else "differs"
        else:
            neutral = (row.game_date, frozenset(key[1:])) in NEUTRAL
            own = (row.home_score, row.away_score)
            other = scores_b.get(key)
            if other is None and (row.season_end_year, key[1:], own) in undated:
                other = own
            check = "no second source" if other is None else "agrees" if other == own else "differs"
        priced = row.moneyline_home is not None and row.moneyline_away is not None
        games.append(Game(
            row.season_end_year, *key, row.home_score, row.away_score, row.regular, bool(neutral), check,
            row.market_home_margin, row.total, american_to_decimal(row.moneyline_home) if priced else None,
            american_to_decimal(row.moneyline_away) if priced else None, known["fixture_id"] if known else None))
    games.sort(key=lambda g: g.key)
    if len({g.key for g in games}) != len(games):
        raise ValueError("Two rows of dataset A share a date and both teams")
    return games


# --- Prices ----------------------------------------------------------------------------------------------------


def decimal(prices: Sequence[float]) -> np.ndarray:
    """Decimal odds from American prices; a value between -100 and 100 is not a price and becomes nan."""
    value = np.asarray(prices, dtype=float)
    out = np.full(len(value), np.nan)
    up, down = value >= 100, value <= -100
    out[up], out[down] = 1 + value[up] / 100, 1 - 100 / value[down]
    return out


def proportional(first: np.ndarray, second: np.ndarray) -> np.ndarray:
    """Probability of the first outcome with the bookmaker's margin removed in proportion."""
    return (1 / first) / (1 / first + 1 / second)


def power(first: np.ndarray, second: np.ndarray) -> np.ndarray:
    """The same with both implied probabilities raised to one power that makes them sum to 1."""
    a, b = 1 / np.asarray(first, dtype=float), 1 / np.asarray(second, dtype=float)
    low, high = np.full(len(a), 0.2), np.full(len(a), 5.0)
    for _ in range(60):
        middle = (low + high) / 2
        over = a ** middle + b ** middle > 1
        low, high = np.where(over, middle, low), np.where(over, high, middle)
    return np.where(np.isfinite(a + b), a ** ((low + high) / 2), np.nan)


# --- Lines of dataset B ----------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Lines:
    """Rows of one market as parallel arrays. ``first`` prices home or over, ``second`` prices away or under."""

    market: str
    season: np.ndarray
    game: np.ndarray  # position in the list of games; -1 for 2006-07, which dataset A does not cover
    book: np.ndarray
    line: np.ndarray
    first: np.ndarray
    second: np.ndarray
    win_home: np.ndarray  # the same bookmaker's odds on the winner; nan when missing
    win_away: np.ndarray
    group: np.ndarray  # one number per game, also for 2006-07

    def take(self, keep: np.ndarray) -> Lines:
        return Lines(self.market, *(getattr(self, name)[keep] for name in LINE_FIELDS))


LINE_FIELDS = ("season", "game", "book", "line", "first", "second", "win_home", "win_away", "group")


def read_lines(folder: Path, games: Sequence[Game], ids: Mapping) -> tuple[Lines, Lines, dict]:
    """Handicaps and totals of the nine separate bookmakers on regular-season games.

    In every row the first side is the visitor. ``price1`` of a total belongs to the over: bookmakers with a higher
    total charge less for it. A pair of sides that do not match gets the line nan and is dropped as wrong later.
    """
    where = {game.key: i for i, game in enumerate(games)}
    books = {name: i for i, name in enumerate(BOOKS)}
    groups = {game_id: i for i, game_id in enumerate(sorted(ids))}
    counts: Counter = Counter()

    def chosen(name: str) -> list[dict]:
        found = []
        for row in _rows(folder / name):
            if row["book_name"] != CLONE and row["game_id"] in ids:
                found.append(row)
        return found

    winner = {(row["game_id"], row["book_name"]): (float(row["price2"]), float(row["price1"]))
              for row in chosen("nba_betting_money_line.csv")}

    def build(market: str, name: str, one: str, two: str, sign: int, first: str, second: str) -> Lines:
        rows = chosen(name)
        a, b = (np.asarray([float(r[c]) for r in rows]) for c in (one, two))
        prices = np.asarray([winner.get((r["game_id"], r["book_name"]), (np.nan, np.nan)) for r in rows])
        found = Lines(
            market, np.asarray([ids[r["game_id"]][1] for r in rows]),
            np.asarray([where.get(ids[r["game_id"]][0], -1) for r in rows]),
            np.asarray([books[r["book_name"]] for r in rows]), np.where(a == sign * b, a, np.nan),
            decimal([float(r[first]) for r in rows]), decimal([float(r[second]) for r in rows]),
            decimal(prices[:, 0]), decimal(prices[:, 1]), np.asarray([groups[r["game_id"]] for r in rows]))
        lost = (found.game < 0) & (found.season >= FIRST_SEASON_A)
        counts[f"{market} rows"], counts[f"{market} rows without a game in dataset A"] = len(rows), int(lost.sum())
        order = np.lexsort((found.book, found.group))
        return found.take(order[~lost[order]])

    handicaps = build("handicap", "nba_betting_spread.csv", "spread1", "spread2", -1, "price2", "price1")
    totals = build("total", "nba_betting_totals.csv", "total1", "total2", 1, "price1", "price2")
    return handicaps, totals, dict(counts)


# --- Wrong rows ------------------------------------------------------------------------------------------------


def median_of_others(lines: Lines, usable: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Median line of the other usable bookmakers of the same game, and how many there are."""
    middle, count = np.full(len(lines.line), np.nan), np.zeros(len(lines.line), dtype=int)
    edges = np.flatnonzero(np.diff(lines.group, prepend=-1, append=-1))
    for start, stop in zip(edges[:-1], edges[1:], strict=True):
        rows = np.arange(start, stop)[usable[start:stop]]
        values = lines.line[rows]
        for row in range(start, stop):
            others = values[rows != row]
            count[row] = len(others)
            if len(others):
                middle[row] = np.median(others)
    return middle, count


def bad_margin(first: np.ndarray, second: np.ndarray) -> np.ndarray:
    total = 1 / first + 1 / second
    return ~((total >= BOOK_MARGIN[0]) & (total <= BOOK_MARGIN[1]))


CONTRADICTS = "contradicts the winner's odds"


def wrong_rows(lines: Lines) -> np.ndarray:
    """The first rule each row breaks, or an empty string. Results are not used."""
    reason = np.full(len(lines.line), "", dtype=object)

    def mark(name: str, broken: np.ndarray) -> None:
        reason[(reason == "") & broken] = name

    mark("the two sides do not match", ~np.isfinite(lines.line))
    mark("impossible prices", bad_margin(lines.first, lines.second))
    if lines.market == "total":
        mark("impossible total", ~((lines.line >= TOTAL_RANGE[0]) & (lines.line <= TOTAL_RANGE[1])))
        return reason
    middle, count = median_of_others(lines, reason == "")
    mark("reversed sign", (count >= 2) & (np.abs(lines.line - middle) >= REVERSED_GAP)
         & (np.abs(-lines.line - middle) <= REVERSED_FIT))
    p = winner_probability(lines)
    mark(CONTRADICTS, ((p >= CONTRADICTION_P) & (lines.line <= 0))
         | ((p <= 1 - CONTRADICTION_P) & (lines.line >= 0)))
    return reason


def winner_probability(lines: Lines, method=proportional) -> np.ndarray:
    """The home team's chance from the same bookmaker's odds on the winner; nan when missing or impossible."""
    p = method(lines.win_home, lines.win_away)
    return np.where(bad_margin(lines.win_home, lines.win_away), np.nan, p)


# --- The winner's odds as a handicap ---------------------------------------------------------------------------


def fit_curve(x: np.ndarray, y: np.ndarray, centre: float):
    """Rising curve of y on x, the same for home and away: every row also enters mirrored.

    ``centre`` is 0.5 when x is a probability and y a handicap, 0 when x is a handicap and y a probability.
    """
    from sklearn.isotonic import IsotonicRegression

    other = 0.5 - centre
    return IsotonicRegression(out_of_bounds="clip").fit(np.concatenate([x, 2 * centre - x]),
                                                        np.concatenate([y, 2 * other - y]))


def by_earlier_seasons(season: np.ndarray, book: np.ndarray, usable: np.ndarray, x: np.ndarray, y: np.ndarray,
                       centre: float) -> tuple[np.ndarray, dict]:
    """Curve value of every row from earlier seasons of the same bookmaker, or of all when it has too few rows."""
    out, used = np.full(len(x), np.nan), {}
    for s in sorted(set(season.tolist())):
        earlier = usable & (season < s)
        if earlier.sum() < MIN_CURVE_ROWS:
            continue
        pooled = fit_curve(x[earlier], y[earlier], centre)
        for b in sorted(set(book[season == s].tolist())):
            own = earlier & (book == b)
            enough = own.sum() >= MIN_CURVE_ROWS
            rows = (season == s) & (book == b) & np.isfinite(x)
            if rows.any():
                out[rows] = (fit_curve(x[own], y[own], centre) if enough else pooled).predict(x[rows])
            used[(s, b)] = int(own.sum()) if enough else "pooled"
    return out, used


# --- Loading ---------------------------------------------------------------------------------------------------


def check_files(folder: Path) -> dict[str, str]:
    found = {name: sha256(folder / name) for name in FILES}
    if found != FILES:
        raise ValueError("A file of dataset B differs from the recorded checksum")
    return found


def write_manifest(folder: Path, archive: Path) -> Path:
    """Record source, dates and checksums next to the extracted files of dataset B."""
    found = sha256(archive)
    if found != DATASET_B["archive_sha256"]:
        raise ValueError("The archive differs from the recorded checksum")
    path = folder / "manifest.json"
    body = {**DATASET_B, "archive_size": archive.stat().st_size,
            "archive_modified": datetime.fromtimestamp(archive.stat().st_mtime, UTC).isoformat(),
            "extracted_utc": datetime.now(UTC).isoformat(), "files": check_files(folder)}
    path.write_text(json.dumps(body, indent=2), encoding="utf-8")
    return path


def load(data_dir: Path, folder: Path) -> tuple[list[Game], Lines, Lines, dict]:
    """Games of dataset A with checked scores and the lines of dataset B."""
    from .daily_forecast import load_closed_history
    from .market_history import load_snapshot

    check_files(folder)
    raw, _ = load_snapshot(data_dir)
    scores, undated, ids = read_scores_b(folder)
    games = build_games(read_dataset(raw), load_closed_history(data_dir, offline=True).games, scores, undated)
    handicaps, totals, counts = read_lines(folder, games, ids)
    return games, handicaps, totals, counts
