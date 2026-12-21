"""Kaggle dataset A: market lines of unknown timing, read, validated and joined to the canonical fixtures.

The dataset gives one spread and one total per game, quarter scores and, until January 2023, moneylines. The
bookmaker and the time of each line are unknown, so every line is called a "market line of unknown timing". The
``h2_*`` columns have an unclear meaning and are never read. Research only: nothing here touches the journal, the
registry or a workbook.
"""

import csv
import hashlib
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .teams import TEAM_IDS

DATASET = {
    "name": "Kaggle dataset A",
    "kaggle_slug": "cviaxmiwnptr/nba-betting-data-october-2007-to-june-2024",
    "kaggle_url": "https://www.kaggle.com/datasets/cviaxmiwnptr/nba-betting-data-october-2007-to-june-2024",
    "file_name": "nba_2008-2026.csv",
    "kaggle_version": 4,
    "licence": "CC0 1.0 Universal (public domain dedication)",
    "licence_url": "https://creativecommons.org/publicdomain/zero/1.0/",
    "line_timing": "market line of unknown timing (bookmaker and opening or closing time unknown)",
}
LINE_LABEL = "market line of unknown timing"
EXPECTED_ROWS = 24_440
EXPECTED_SEASONS = tuple(range(2008, 2027))
FIRST_CANONICAL_SEASON = 2019
LAST_DATASET_SEASON = 2026
FIRST_Q1_SEASON = 2020
STOP_SHARE = 0.005
COLUMNS = (
    "season", "date", "regular", "playoffs", "away", "home", "score_away", "score_home",
    *(f"q{quarter}_away" for quarter in range(1, 5)), "ot_away",
    *(f"q{quarter}_home" for quarter in range(1, 5)), "ot_home",
    "whos_favored", "spread", "total", "moneyline_away", "moneyline_home", "h2_spread", "h2_total",
    "id_spread", "id_total",
)
# The dataset's lower-case codes; only these six differ from the canonical IDs beyond case.
TEAM_CODES = {code.lower(): code for code in TEAM_IDS} | {
    "gs": "GSW", "no": "NOP", "ny": "NYK", "sa": "SAS", "utah": "UTA", "wsh": "WAS",
}
for _code in ("gsw", "nop", "nyk", "sas", "uta", "was"):
    TEAM_CODES.pop(_code)


def team_id(code: str) -> str:
    """Map a dataset team code to the canonical ID; an unknown code stops the ingest."""
    try:
        return TEAM_CODES[code]
    except KeyError:
        raise ValueError(f"Unknown team code in dataset A: {code!r}") from None


def _int(value: str) -> int | None:
    return None if value in ("", None) else int(float(value))


def _float(value: str) -> float | None:
    return None if value in ("", None) else float(value)


def _flag(value: str) -> bool:
    if value not in ("True", "False"):
        raise ValueError(f"Invalid boolean {value!r}")
    return value == "True"


@dataclass(frozen=True, slots=True)
class MarketGame:
    """One dataset row with canonical team IDs."""

    row: int
    season_end_year: int
    game_date: date
    home_team_id: str
    away_team_id: str
    home_score: int
    away_score: int
    regular: bool
    playoffs: bool
    home_periods: tuple[int, ...]
    away_periods: tuple[int, ...]
    whos_favored: str
    spread: float | None
    total: float | None
    moneyline_home: int | None
    moneyline_away: int | None
    id_spread: int | None
    id_total: int | None

    @property
    def market_home_margin(self) -> float | None:
        return market_home_margin(self.spread, self.whos_favored)

    @property
    def stage(self) -> str:
        return "regular" if self.regular else "playoffs" if self.playoffs else "neither"


def read_dataset(path: Path) -> list[MarketGame]:
    """Read every row; the column set must be exactly the documented one."""
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if tuple(reader.fieldnames or ()) != COLUMNS:
            raise ValueError(f"Dataset A columns differ from the documented set: {reader.fieldnames}")
        games = []
        for index, item in enumerate(reader, start=2):
            favoured = item["whos_favored"]
            if favoured not in ("home", "away"):
                raise ValueError(f"Row {index}: whos_favored must be home or away, not {favoured!r}")
            games.append(MarketGame(
                index, int(item["season"]), date.fromisoformat(item["date"]), team_id(item["home"]),
                team_id(item["away"]), int(item["score_home"]), int(item["score_away"]), _flag(item["regular"]),
                _flag(item["playoffs"]),
                tuple(int(item[f"q{quarter}_home"]) for quarter in range(1, 5)) + (int(item["ot_home"]),),
                tuple(int(item[f"q{quarter}_away"]) for quarter in range(1, 5)) + (int(item["ot_away"]),),
                favoured, _float(item["spread"]), _float(item["total"]), _int(item["moneyline_home"]),
                _int(item["moneyline_away"]), _int(item["id_spread"]), _int(item["id_total"]),
            ))
    return games


# --- Conventions -----------------------------------------------------------------------------------------------


def market_home_margin(spread: float | None, favoured: str) -> float | None:
    """The line's home-minus-away margin: +spread when the home team is favoured, otherwise -spread."""
    if spread is None:
        return None
    if spread < 0:
        raise ValueError("Dataset A spreads are absolute values")
    return spread if favoured == "home" else -spread


def favourite_covered(home_margin: int, line_margin: float, favoured: str) -> int:
    """The dataset's id_spread from a final margin: 0 not covered, 1 covered, 2 push."""
    if home_margin == line_margin:
        return 2
    home_covers = home_margin > line_margin
    return int(home_covers if favoured == "home" else not home_covers)


def total_outcome(total_points: int, line: float) -> int:
    """The dataset's id_total: 0 under, 1 over, 2 push."""
    return 2 if total_points == line else int(total_points > line)


def american_to_decimal(moneyline: int) -> float:
    if moneyline == 0 or -100 < moneyline < 100:
        raise ValueError(f"Invalid American moneyline {moneyline}")
    return 1 + (moneyline / 100 if moneyline > 0 else 100 / -moneyline)


def devig_proportional(home_odds: float, away_odds: float) -> float:
    """Home win probability with the margin removed in proportion to the implied probabilities."""
    home, away = 1 / home_odds, 1 / away_odds
    return home / (home + away)


# --- Validation of the documented facts ------------------------------------------------------------------------


def validate(games: Sequence[MarketGame]) -> dict:
    """Check the facts the dataset is documented to have; every exception is listed, nothing is dropped here."""
    seasons: dict[int, list[MarketGame]] = defaultdict(list)
    for game in games:
        seasons[game.season_end_year].append(game)
    per_season = {}
    for season, rows in sorted(seasons.items()):
        priced = [row for row in rows if row.moneyline_home is not None and row.moneyline_away is not None]
        per_season[season] = {
            "games": len(rows), "first_date": min(row.game_date for row in rows).isoformat(),
            "last_date": max(row.game_date for row in rows).isoformat(),
            "stages": dict(Counter(row.stage for row in rows)),
            "with_spread": sum(row.spread is not None for row in rows),
            "with_total": sum(row.total is not None for row in rows),
            "with_moneylines": len(priced),
            "last_moneyline_date": max((row.game_date for row in priced), default=None),
            "pickem": sum(row.spread == 0 for row in rows),
        }
        if per_season[season]["last_moneyline_date"] is not None:
            per_season[season]["last_moneyline_date"] = per_season[season]["last_moneyline_date"].isoformat()
    issues: dict[str, list[dict]] = defaultdict(list)
    disagreeing: Counter = Counter()
    for game in games:
        before = len(issues.get("id_spread_disagrees", ())) + len(issues.get("id_total_disagrees", ()))
        where = {"row": game.row, "date": game.game_date.isoformat(), "home": game.home_team_id,
                 "away": game.away_team_id}
        if sum(game.home_periods) != game.home_score or sum(game.away_periods) != game.away_score:
            issues["periods_do_not_sum_to_final"].append(where)
        if game.spread is None:
            issues["missing_spread"].append(where)
        elif game.id_spread is None:
            issues["missing_id_spread"].append(where)
        elif favourite_covered(game.home_score - game.away_score, game.market_home_margin,
                               game.whos_favored) != game.id_spread:
            issues["id_spread_disagrees"].append({**where, "id_spread": game.id_spread,
                                                  "spread": game.spread, "favoured": game.whos_favored})
        if game.total is None:
            issues["missing_total"].append(where)
        elif game.id_total is None:
            issues["missing_id_total"].append(where)
        elif total_outcome(game.home_score + game.away_score, game.total) != game.id_total:
            issues["id_total_disagrees"].append({**where, "id_total": game.id_total, "total": game.total})
        if len(issues.get("id_spread_disagrees", ())) + len(issues.get("id_total_disagrees", ())) > before:
            disagreeing[game.season_end_year] += 1
        if game.regular and game.playoffs:
            issues["both_regular_and_playoffs"].append(where)
    for season, item in per_season.items():
        item["id_disagreements"] = disagreeing[season]
        item["id_disagreement_share"] = disagreeing[season] / item["games"]
    checks = {
        "rows": len(games), "rows_expected": EXPECTED_ROWS, "rows_ok": len(games) == EXPECTED_ROWS,
        "seasons": sorted(seasons), "seasons_ok": tuple(sorted(seasons)) == EXPECTED_SEASONS,
        "team_codes": len({game.home_team_id for game in games} | {game.away_team_id for game in games}),
        "favoured_values": dict(Counter(game.whos_favored for game in games)),
        "id_disagreement_stop": any(item["id_disagreement_share"] > STOP_SHARE for season, item in per_season.items()
                                    if FIRST_CANONICAL_SEASON <= season <= LAST_DATASET_SEASON),
    }
    return {"checks": checks, "per_season": per_season,
            "issue_counts": {name: len(rows) for name, rows in issues.items()}, "issues": dict(issues)}


# --- Join to the canonical fixtures ----------------------------------------------------------------------------


def _key(game_date: date, home: str, away: str) -> tuple[date, str, str]:
    return game_date, home, away


def join(games: Sequence[MarketGame], history: Iterable) -> tuple[list[dict], dict]:
    """Join dataset rows to canonical games by NBA date, home and away team, from 2018-19 through 2025-26.

    Rows of earlier seasons are outside canonical coverage. A row that matches only with home and away swapped is
    reported and not joined. Every joined row carries both scores and an agreement flag.
    """
    canonical = [game for game in history if FIRST_CANONICAL_SEASON <= game.season_end_year <= LAST_DATASET_SEASON]
    index: dict[tuple, list] = defaultdict(list)
    for game in canonical:
        index[_key(game.game_date, game.home_team_id, game.away_team_id)].append(game)
    if any(len(items) > 1 for items in index.values()):
        raise ValueError("Two canonical games share a date and both teams")
    joined, unmatched, swapped, outside = [], [], [], 0
    used: dict[str, int] = {}
    for row in games:
        if row.season_end_year < FIRST_CANONICAL_SEASON:
            outside += 1
            continue
        found = index.get(_key(row.game_date, row.home_team_id, row.away_team_id))
        if not found:
            where = {"row": row.row, "season": row.season_end_year, "date": row.game_date.isoformat(),
                     "home": row.home_team_id, "away": row.away_team_id, "stage": row.stage}
            if index.get(_key(row.game_date, row.away_team_id, row.home_team_id)):
                swapped.append(where)
            else:
                unmatched.append(where)
            continue
        game = found[0]
        if game.game_id in used:
            raise ValueError(f"Dataset rows {used[game.game_id]} and {row.row} join the same fixture")
        used[game.game_id] = row.row
        joined.append(_joined(row, game))
    missing = [game for game in canonical if game.game_id not in used]
    per_season = {}
    for season in range(FIRST_CANONICAL_SEASON, LAST_DATASET_SEASON + 1):
        regular = [game for game in canonical if game.season_end_year == season and game.stage == "regular"]
        lost = [game for game in missing if game.season_end_year == season and game.stage == "regular"]
        rows = [row for row in joined if row["season_end_year"] == season]
        share = len(lost) / len(regular) if regular else 0.0
        per_season[season] = {
            "canonical_games": sum(game.season_end_year == season for game in canonical),
            "canonical_regular": len(regular), "joined": len(rows), "canonical_regular_unmatched": len(lost),
            "unmatched_share": share, "neutral_joined": sum(row["neutral_site"] for row in rows),
            "score_disagreements": sum(not row["score_agrees"] for row in rows),
            "stage_disagreements": sum(not row["stage_agrees"] for row in rows),
            "stop": share > STOP_SHARE,
        }
    audit = {
        "outside_canonical_coverage": outside, "joined": len(joined),
        "dataset_rows_unmatched": unmatched, "dataset_rows_swapped_only": swapped,
        "canonical_unmatched": [{"fixture_id": game.game_id, "season": game.season_end_year,
                                 "date": game.game_date.isoformat(), "home": game.home_team_id,
                                 "away": game.away_team_id, "stage": game.stage, "neutral_site": game.neutral_site}
                                for game in missing],
        "per_season": per_season,
        "neutral_joined": [{"fixture_id": row["fixture_id"], "date": row["game_date"], "home": row["home_team_id"],
                            "away": row["away_team_id"], "stage": row["stage"]}
                           for row in joined if row["neutral_site"]],
        "score_disagreements": [{key: row[key] for key in ("fixture_id", "game_date", "home_team_id", "away_team_id",
                                                             "home_score", "away_score", "dataset_home_score",
                                                             "dataset_away_score")}
                                for row in joined if not row["score_agrees"]],
        "stage_disagreements": [{key: row[key] for key in ("fixture_id", "game_date", "stage", "dataset_stage")}
                                for row in joined if not row["stage_agrees"]],
    }
    audit["stop"] = any(item["stop"] for item in per_season.values())
    return joined, audit


def _stage_agrees(canonical: str, dataset: str) -> bool:
    if canonical == "regular":
        return dataset == "regular"
    if canonical == "playoffs":
        return dataset == "playoffs"
    return dataset == "neither" or (canonical == "cup_final" and dataset in ("regular", "neither"))


def _joined(row: MarketGame, game) -> dict:
    decimal_home = decimal_away = p_home = None
    if row.moneyline_home is not None and row.moneyline_away is not None:
        decimal_home, decimal_away = american_to_decimal(row.moneyline_home), american_to_decimal(row.moneyline_away)
        p_home = devig_proportional(decimal_home, decimal_away)
    return {
        "fixture_id": game.game_id, "season_end_year": game.season_end_year, "game_date": game.game_date.isoformat(),
        "home_team_id": game.home_team_id, "away_team_id": game.away_team_id, "stage": game.stage,
        "neutral_site": bool(game.neutral_site), "home_score": game.home_score, "away_score": game.away_score,
        "dataset_row": row.row, "dataset_stage": row.stage, "dataset_home_score": row.home_score,
        "dataset_away_score": row.away_score,
        "score_agrees": (row.home_score, row.away_score) == (game.home_score, game.away_score),
        "stage_agrees": _stage_agrees(game.stage, row.stage),
        "whos_favored": row.whos_favored, "spread": row.spread, "market_home_margin": row.market_home_margin,
        "market_total": row.total, "moneyline_home": row.moneyline_home, "moneyline_away": row.moneyline_away,
        "decimal_home": decimal_home, "decimal_away": decimal_away, "p_home_devig": p_home,
        "id_spread": row.id_spread, "id_total": row.id_total,
        "dataset_home_q1": row.home_periods[0], "dataset_away_q1": row.away_periods[0],
    }


JOINED_COLUMNS = (
    "fixture_id", "season_end_year", "game_date", "home_team_id", "away_team_id", "stage", "neutral_site",
    "home_score", "away_score", "dataset_row", "dataset_stage", "dataset_home_score", "dataset_away_score",
    "score_agrees", "stage_agrees", "whos_favored", "spread", "market_home_margin", "market_total",
    "moneyline_home", "moneyline_away", "decimal_home", "decimal_away", "p_home_devig", "id_spread", "id_total",
    "dataset_home_q1", "dataset_away_q1",
)


def q1_check(joined: Sequence[Mapping], labels: Mapping) -> tuple[dict, list[dict]]:
    """Dataset Q1 scores against the verified ESPN labels, 2019-20 through 2025-26."""
    per_season: dict[int, Counter] = defaultdict(Counter)
    mismatches = []
    for row in joined:
        season = row["season_end_year"]
        if season < FIRST_Q1_SEASON:
            continue
        label = labels.get(row["fixture_id"])
        if label is None:
            per_season[season]["no_label"] += 1
            continue
        same = (row["dataset_home_q1"], row["dataset_away_q1"]) == (label.home_q1, label.away_q1)
        per_season[season]["match" if same else "mismatch"] += 1
        if not same:
            mismatches.append({"fixture_id": row["fixture_id"], "game_date": row["game_date"],
                               "home_team_id": row["home_team_id"], "away_team_id": row["away_team_id"],
                               "stage": row["stage"], "dataset_home_q1": row["dataset_home_q1"],
                               "dataset_away_q1": row["dataset_away_q1"], "espn_home_q1": label.home_q1,
                               "espn_away_q1": label.away_q1,
                               "swapped": (row["dataset_home_q1"], row["dataset_away_q1"])
                               == (label.away_q1, label.home_q1)})
    summary = {}
    for season, counts in sorted(per_season.items()):
        compared = counts["match"] + counts["mismatch"]
        summary[season] = {**counts, "compared": compared,
                           "match_rate": counts["match"] / compared if compared else None}
    total = sum(item["compared"] for item in summary.values())
    matched = sum(item.get("match", 0) for item in summary.values())
    return {"per_season": summary, "compared": total, "match": matched,
            "match_rate": matched / total if total else None}, mismatches


Q1_MISMATCH_COLUMNS = ("fixture_id", "game_date", "home_team_id", "away_team_id", "stage", "dataset_home_q1",
                       "dataset_away_q1", "espn_home_q1", "espn_away_q1", "swapped")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()
