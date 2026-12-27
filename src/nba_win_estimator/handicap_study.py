"""Stage 16: can the side that covers the handicap be chosen better than by chance? Research only.

Part A corrects the line with a model, Part B reads the winner's odds as a handicap, Part C follows bookmakers that
stand apart, Part D describes the present models. The rules are in docs/HANDICAP_PROTOCOL.md. Lines are home margins.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from .handicap_data import (
    BOOKS,
    CONTRADICTION_P,
    CONTRADICTION_POINTS,
    CONTRADICTS,
    MIN_OTHERS,
    PINNACLE,
    Game,
    Lines,
    by_earlier_seasons,
    median_of_others,
    power,
    proportional,
    winner_probability,
    wrong_rows,
)
from .handicap_data import load as load_lines
from .handicap_model import (
    FIRST_FORECAST,
    VARIANTS,
    corrections,
    cover_chance,
    features,
    walk_forward,
)
from .market_history_metrics import (
    MIN_BLOCKS,
    blocks,
    encompassing,
    holm,
    interval,
    point_comparison,
    two_sided_p,
)
from .v40_experiment import BOOTSTRAP_TRIALS

SEED = 2027
A_DEVELOPMENT, A_CONFIRMATION = tuple(range(2013, 2023)), tuple(range(2023, 2027))
B_DEVELOPMENT, B_CONFIRMATION = tuple(range(2009, 2016)), tuple(range(2016, 2019))
REPLICATION = tuple(range(2019, 2024))
DESCRIBED = tuple(range(2008, 2023))
DEVELOPMENT, CONFIRMATION, BOTH = "development", "confirmation", "both"
PERIODS = {DEVELOPMENT: B_DEVELOPMENT, CONFIRMATION: B_CONFIRMATION, BOTH: B_DEVELOPMENT + B_CONFIRMATION}
DENSITY_PERIODS = {"all seasons": range(2008, 2027), "2007-08 to 2011-12": range(2008, 2013),
                   "2012-13 to 2016-17": range(2013, 2018), "2017-18 to 2021-22": range(2018, 2023),
                   "2022-23 to 2025-26": range(2023, 2027)}
ODDS = (1.85, 1.91)
PRICE_PER_POINT = 0.033
GAPS, PRIMARY_GAP, LARGE_GAP = (0.5, 1.0, 1.5, 2.0), 1.0, 3.0
LEVEL = 0.05
SUSPICIOUS_LOG_LOSS, SUSPICIOUS_WIN_RATE, SUSPICIOUS_BETS = -0.003, 0.55, 300


# --- Statistics ------------------------------------------------------------------------------------------------


def slope(s: np.ndarray) -> np.ndarray:
    """Least-squares slope with an intercept from the sums of 1, x, y, xx and xy."""
    n, x, y, xx, xy = s
    return (xy - x * y / n) / (xx - x * x / n)


def ratio(s: np.ndarray) -> np.ndarray:
    return s[0] / s[1]


def estimate(days: Sequence[date], columns: Sequence[np.ndarray], statistic: Callable) -> dict:
    """A statistic of sums over games, with whole 14-day blocks resampled as in ``block_bootstrap``."""
    groups = blocks(days)
    sums = np.stack([[column[index].sum() for index in groups] for column in columns])
    with np.errstate(divide="ignore", invalid="ignore"):
        value = float(statistic(sums.sum(axis=1)))
        if len(groups) < MIN_BLOCKS or not math.isfinite(value):
            return {"value": value if math.isfinite(value) else None, "ci": None, "p": None, "p5": None, "p95": None,
                    "se": None}
        sampled = np.random.default_rng(SEED).integers(len(groups), size=(BOOTSTRAP_TRIALS, len(groups)))
        draws = statistic(sums[:, sampled].sum(axis=2))
    finite = draws[np.isfinite(draws)]
    return {"value": value, "ci": interval(draws), "p": two_sided_p(draws), "p5": float(np.quantile(finite, LEVEL)),
            "p95": float(np.quantile(finite, 1 - LEVEL)), "se": float(finite.std())}


@dataclass(frozen=True, slots=True)
class Cohort:
    """The games of one period, whose dates form the blocks. ``where`` maps a game to its place, or -1."""

    days: list[date]
    where: np.ndarray

    @classmethod
    def of(cls, games: Sequence[Game], chosen: np.ndarray) -> Cohort:
        """``chosen`` holds positions of games, in any order and with repeats."""
        places = np.unique(chosen)
        where = np.full(len(games) + 1, -1)
        where[places] = np.arange(len(places))
        return cls([games[i].day for i in places], where)

    def sums(self, game: np.ndarray, *values: np.ndarray) -> list[np.ndarray]:
        index = self.where[game]
        if np.any(index < 0):
            raise ValueError("A row lies outside the cohort")
        return [np.bincount(index, np.broadcast_to(v, len(index)).astype(float), len(self.days)) for v in values]


def slope_estimate(cohort: Cohort, game: np.ndarray, x: np.ndarray, y: np.ndarray, origin: bool = False) -> dict:
    found = estimate(cohort.days, cohort.sums(game, x * y, x * x), ratio) if origin else \
        estimate(cohort.days, cohort.sums(game, np.ones(len(x)), x, y, x * x, x * y), slope)
    return {"rows": len(x), "games": len(np.unique(game)), "sd_x": float(x.std()) if len(x) else None,
            **{("slope" if k == "value" else k): v for k, v in found.items()}}


@dataclass(frozen=True, slots=True)
class Bets:
    """One row per bet: the margin by which it won (0 is a push), decimal odds and the price's own chance."""

    game: np.ndarray
    won_by: np.ndarray
    odds: np.ndarray
    fair: np.ndarray  # chance of the side in the bookmaker's prices without the margin

    def take(self, keep: np.ndarray) -> Bets:
        return Bets(self.game[keep], self.won_by[keep], self.odds[keep], self.fair[keep])

    @property
    def profit(self) -> np.ndarray:
        return np.where(self.won_by > 0, self.odds - 1, np.where(self.won_by < 0, -1.0, 0.0))


def bet_table(cohort: Cohort, bets: Bets) -> dict:
    """Win rate, wins above the price's own chance and return per 100 staked, with block intervals."""
    won, lost = bets.won_by > 0, bets.won_by < 0
    decided = won | lost
    row = {"bets": len(won), "won": int(won.sum()), "lost": int(lost.sum()), "pushes": int((~decided).sum()),
           "mean_odds": float(bets.odds.mean()) if len(won) else None}
    if not decided.any():
        return row
    fair = np.where(decided, bets.fair, 0.0)
    known = bool(np.all(np.isfinite(fair)))
    parts = cohort.sums(bets.game, won, decided, np.where(decided, won - fair, 0.0) if known else 0.0, bets.profit, 1.0)
    for name, columns, scale in (("win_rate", parts[:2], 1), ("above_price", (parts[2], parts[1]), 1),
                                 ("return", parts[3:], 100)):
        if name == "above_price" and not known:
            continue
        found = estimate(cohort.days, columns, lambda s, scale=scale: scale * ratio(s))
        row |= {name: found["value"], f"{name}_ci": found["ci"], f"{name}_p5": found["p5"], f"{name}_se": found["se"]}
        if name == "above_price":
            row["above_price_p"] = found["p"]
    return row


def one_per_game(game: np.ndarray, score: np.ndarray, book: np.ndarray) -> np.ndarray:
    """Position of the highest score of each game; ties go to the first bookmaker in the fixed order."""
    order = np.lexsort((book, -np.round(score, 9), game))
    return order[np.flatnonzero(np.diff(game[order], prepend=-2))]


def above(found: Mapping, key: str = "ci") -> bool:
    return found.get(key) is not None and found[key][0] > 0


def label(season: int) -> str:
    return f"{season - 1}-{str(season)[-2:]}"


# --- Part A: a model that corrects the line --------------------------------------------------------------------


def log_loss(chance: np.ndarray, covered: np.ndarray) -> np.ndarray:
    return -np.log(np.where(covered, chance, 1 - chance))


def score_a(games: Sequence[Game], places: np.ndarray, seasons: np.ndarray, y: np.ndarray, scored: Sequence[int],
            shift: Mapping[int, np.ndarray], errors: Mapping[int, np.ndarray]) -> tuple[dict, list[dict]]:
    """Log loss against a coin and the bets of one variant on some seasons."""
    game = np.concatenate([places[seasons == s] for s in scored])
    result = np.concatenate([y[seasons == s] for s in scored])
    move = np.concatenate([shift[s] for s in scored])
    chance = np.concatenate([cover_chance(shift[s], errors[s]) for s in scored])
    cohort, decided = Cohort.of(games, game), result != 0
    gain = log_loss(chance[decided], result[decided] > 0) - math.log(2)
    found = estimate(cohort.days, cohort.sums(game[decided], gain, 1.0), ratio)
    row = {"games": len(game), "pushes": int((~decided).sum()), "typical_correction": float(np.sqrt(np.mean(move ** 2))),
           "typical_distance_from_half": float(np.sqrt(np.mean((chance - 0.5) ** 2))),
           "log_loss_difference": found["value"], "ci": found["ci"], "p": found["p"], "p95": found["p95"],
           "slope": slope_estimate(cohort, game, move, result)["slope"]}
    side = np.where(chance >= 0.5, 1, -1)
    best, bets = np.maximum(chance, 1 - chance), []
    for odds in ODDS:
        keep = best * odds > 1
        chosen = Bets(game, result * side, np.full(len(game), odds), np.full(len(game), 0.5)).take(keep)
        bets.append({"odds": odds, **bet_table(cohort, chosen)})
    return row, bets


def part_a(games: Sequence[Game], workers: int) -> dict:
    """Development of both variants; the confirmation is computed only for a variant that passes."""
    x_all = features(games)
    places = np.asarray([i for i, g in enumerate(games) if g.in_cohort])
    seasons = np.asarray([games[i].season for i in places])
    x, y = x_all[places], np.asarray([games[i].margin - games[i].line for i in places], dtype=float)
    if not np.all(np.isfinite(x)):
        raise ValueError("A cohort game lacks a feature")
    first = range(FIRST_FORECAST, A_DEVELOPMENT[-1] + 1)
    known = seasons <= A_DEVELOPMENT[-1]
    forecasts = walk_forward(x[known], y[known], seasons[known], {v: first for v in VARIANTS}, workers)
    rows, bets, choices = [], [], []
    for variant in VARIANTS:
        shift, errors, chosen = corrections(variant, forecasts, y[known], seasons[known], A_DEVELOPMENT)
        choices += chosen
        row, own = score_a(games, places, seasons, y, A_DEVELOPMENT, shift, errors)
        rows.append({"period": DEVELOPMENT, "variant": variant, **row})
        bets += [{"period": DEVELOPMENT, "variant": variant, **b} for b in own]
    choice = choose_a(rows)
    passed, worth = False, False
    if choice is not None:
        later = walk_forward(x, y, seasons, {choice: A_CONFIRMATION}, workers)
        everything = {k: v for k, v in forecasts.items() if k[0] == choice} | later
        shift, errors, chosen = corrections(choice, everything, y, seasons, A_DEVELOPMENT + A_CONFIRMATION)
        choices += [c for c in chosen if c["season"] in A_CONFIRMATION]
        for period, own in ((CONFIRMATION, A_CONFIRMATION), (BOTH, A_DEVELOPMENT + A_CONFIRMATION)):
            row, found = score_a(games, places, seasons, y, own, shift, errors)
            rows.append({"period": period, "variant": choice, **row})
            bets += [{"period": period, "variant": choice, **b} for b in found]
        passed = rows[-2]["p95"] < 0
        worth = passed and worth_building([b for b in bets if b["variant"] == choice and b["odds"] == ODDS[0]])
    return {"rows": rows, "bets": bets, "choices": choices, "cover": cover_rates(games, x_all),
            "decision": {"passes on development": choice, "confirmation scored": choice is not None,
                         "adds information": passed, "worth building": worth}}


def choose_a(rows: Sequence[dict]) -> str | None:
    """The variant with the lower development log loss among those that pass."""
    for row, adjusted in zip(rows, holm([row["p"] for row in rows]), strict=True):
        row["p_holm"] = adjusted
        row["passes"] = bool(row["ci"] is not None and row["ci"][1] < 0 and adjusted < LEVEL)
    passing = [row for row in rows if row["passes"]]
    return min(passing, key=lambda row: row["log_loss_difference"])["variant"] if passing else None


def worth_building(bets: Sequence[Mapping]) -> bool:
    """A positive return on confirmation and an interval above 0 over both periods."""
    by_period = {row["period"]: row for row in bets}
    late, both = by_period.get(CONFIRMATION, {}), by_period.get(BOTH, {})
    return bool((late.get("return") or 0) > 0 and above(both, "return_ci"))


def cover_rates(games: Sequence[Game], x: np.ndarray) -> list[dict]:
    """Cover rates by back-to-back, altitude and size of the favourite. Nothing is chosen from them."""
    places = np.asarray([i for i, g in enumerate(games) if g.in_cohort and g.season in DESCRIBED])
    y = np.asarray([games[i].margin - games[i].line for i in places], dtype=float)
    home_b2b, away_b2b, high, line = (x[places, j] for j in (2, 3, 10, 11))
    size, favourite = np.abs(line), np.sign(line)
    cohort = Cohort.of(games, places)
    groups = [("home side, only the home team plays back-to-back", (home_b2b == 1) & (away_b2b == 0), 1),
              ("home side, only the visitor plays back-to-back", (home_b2b == 0) & (away_b2b == 1), 1),
              ("home side, both play back-to-back", (home_b2b == 1) & (away_b2b == 1), 1),
              ("home side, Denver or Utah against a visitor from elsewhere", high == 1, 1)]
    groups += [(f"favourite by {name}", (size >= low) & (size <= top), favourite) for name, low, top in (
        ("0.5 to 3", 0.5, 3), ("3.5 to 6.5", 3.5, 6.5), ("7 to 9.5", 7, 9.5), ("10 or more", 10, 99))]
    rows = []
    for name, inside, sign in groups:
        won_by = (y * sign)[inside]
        won, decided = won_by > 0, won_by != 0
        found = estimate(cohort.days, cohort.sums(places[inside], won, decided), lambda s: ratio(s) - 0.5)
        rows.append({"group": name, "games": int(inside.sum()), "pushes": int((~decided).sum()),
                     "cover_rate": 0.5 + found["value"], "ci": [0.5 + v for v in found["ci"]], "p": found["p"]})
    for row, adjusted in zip(rows, holm([row["p"] for row in rows]), strict=True):
        row["p_holm"] = adjusted
    return rows


# --- Part B: the winner's odds against the handicap ------------------------------------------------------------


def scored_margin(games: Sequence[Game]) -> np.ndarray:
    """Final home margin per game, nan outside the cohort; the last place stands for games of 2006-07."""
    return np.asarray([g.margin if g.in_cohort else np.nan for g in games] + [np.nan], dtype=float)


def lines_of_a(games: Sequence[Game]) -> Lines:
    """Dataset A as one bookmaker without handicap prices."""
    places = np.asarray([i for i, g in enumerate(games) if g.in_cohort and g.odds_home is not None], dtype=int)
    empty = np.full(len(places), np.nan)
    return Lines("handicap", np.asarray([games[i].season for i in places]), places, np.zeros(len(places), dtype=int),
                 np.asarray([games[i].line for i in places]), empty, empty,
                 np.asarray([games[i].odds_home for i in places]), np.asarray([games[i].odds_away for i in places]), places)


@dataclass(frozen=True, slots=True)
class Pairs:
    """Handicap rows with the same bookmaker's winner's odds: ``d`` = implied minus offered handicap."""

    lines: Lines
    line: np.ndarray  # the offered line, moved by its own price in the price-adjusted version
    chance: np.ndarray  # home win, margin removed
    d: np.ndarray
    usable: np.ndarray


def pair_up(lines: Lines, ok: np.ndarray, method=proportional, adjust: bool = False, keep_contradictions: bool = False
            ) -> Pairs:
    chance = winner_probability(lines, method)
    line = lines.line
    if adjust:
        line = line + (proportional(lines.first, lines.second) - 0.5) / PRICE_PER_POINT
    usable = ok & np.isfinite(chance) & np.isfinite(line)
    sign_ok = ~(((chance >= CONTRADICTION_P) & (lines.line <= 0)) | ((chance <= 1 - CONTRADICTION_P) & (lines.line >= 0)))
    curve, _ = by_earlier_seasons(lines.season, lines.book, usable & sign_ok, chance, line, 0.5)
    d = curve - line
    if not keep_contradictions:
        usable = usable & sign_ok & ~(np.abs(d) >= CONTRADICTION_POINTS)
    return Pairs(lines, line, chance, d, usable)


def earlier_slopes(season: np.ndarray, x: np.ndarray, y: np.ndarray, usable: np.ndarray, scored: Sequence[int]) -> dict:
    """Slope of y on x over all earlier seasons, held between 0 and 1."""
    out = {}
    for s in scored:
        keep = usable & (season < s)
        a, b = x[keep], y[keep]
        value = float(slope(np.asarray([len(a), a.sum(), b.sum(), a @ a, a @ b]))) if len(a) > 2 else 0.0
        out[s] = {"raw": value, "used": min(1.0, max(0.0, value)), "rows": int(keep.sum())}
    return out


def handicap_bets(pairs: Pairs, result: np.ndarray, scored: Sequence[int], weights: Mapping[int, float],
                  odds: float | None = None) -> Bets:
    """The side ``d`` points to when its expected value is above 0, one per game."""
    lines = pairs.lines
    y = result[lines.game] - lines.line
    known = pairs.usable & np.isfinite(y) & np.isfinite(pairs.d)
    chance = np.full(len(y), np.nan)
    for season in scored:
        rows = known & (lines.season == season)
        errors = y[pairs.usable & np.isfinite(y) & (lines.season < season)]
        chance[rows] = cover_chance(weights[season] * np.abs(pairs.d[rows]), errors)
    home = pairs.d > 0
    price = np.where(home, lines.first, lines.second) if odds is None else np.full(len(y), odds)
    fair = proportional(lines.first, lines.second) if odds is None else np.full(len(y), 0.5)
    value = chance * price - 1
    rows = np.flatnonzero(np.isfinite(value) & (value > 0) & (pairs.d != 0))
    rows = rows[one_per_game(lines.game[rows], value[rows], lines.book[rows])] if len(rows) else rows
    return Bets(lines.game[rows], np.where(home, y, -y)[rows], price[rows], np.where(home, fair, 1 - fair)[rows])


def winner_rows(pairs: Pairs) -> np.ndarray:
    """Chance of a home win implied by the handicap minus the chance in the winner's odds."""
    lines = pairs.lines
    implied, _ = by_earlier_seasons(lines.season, lines.book, pairs.usable, lines.line, pairs.chance, 0.0)
    return implied - pairs.chance


def winner_bets(pairs: Pairs, e: np.ndarray, result: np.ndarray, scored: Sequence[int], weights: Mapping[int, float]
                ) -> Bets:
    lines = pairs.lines
    margin, home = result[lines.game], e > 0
    weight = np.asarray([weights.get(s, np.nan) for s in lines.season.tolist()])
    chance = pairs.chance + weight * e
    price = np.where(home, lines.win_home, lines.win_away)
    value = np.where(home, chance, 1 - chance) * price - 1
    rows = np.flatnonzero(pairs.usable & np.isfinite(margin) & np.isfinite(value) & (value > 0) & (e != 0)
                          & np.isin(lines.season, list(scored)))
    rows = rows[one_per_game(lines.game[rows], value[rows], lines.book[rows])] if len(rows) else rows
    return Bets(lines.game[rows], np.where(home, margin, -margin)[rows], price[rows],
                np.where(home, pairs.chance, 1 - pairs.chance)[rows])


def part_b(games: Sequence[Game], lines: Lines, reason: np.ndarray) -> dict:
    """``reason`` comes from ``wrong_rows``: one version of the slope takes the contradicting rows back."""
    result, ok = scored_margin(games), reason == ""
    rows, bets, weights = [], [], []

    def study(name: str, pairs: Pairs, periods: Mapping[str, Sequence[int]], reverse: bool = False) -> None:
        own = pairs.lines
        x = winner_rows(pairs) if reverse else pairs.d
        margin = result[own.game]
        y = np.where(np.isfinite(margin), margin > 0, np.nan) - pairs.chance if reverse else margin - pairs.line
        usable = pairs.usable & np.isfinite(x) & np.isfinite(y)
        for period, seasons in periods.items():
            keep = usable & np.isin(own.season, list(seasons))
            cohort = Cohort.of(games, own.game[keep])
            rows.append({"version": name, "period": period, **slope_estimate(cohort, own.game[keep], x[keep], y[keep])})
        if name not in (PRIMARY_B, REPLICATED, REVERSED):
            return
        scored = tuple(sorted({s for seasons in periods.values() for s in seasons}))
        fitted = earlier_slopes(own.season, x, y, usable, scored)
        weights.extend({"version": name, "season": label(s), **value} for s, value in fitted.items())
        for kind, used in (("weight from earlier seasons", {s: v["used"] for s, v in fitted.items()}),
                           ("full weight", dict.fromkeys(scored, 1.0))):
            for odds in ODDS if name == REPLICATED else (None,):
                chosen = winner_bets(pairs, x, result, scored, used) if reverse else \
                    handicap_bets(pairs, result, scored, used, odds)
                for period, seasons in periods.items():
                    cohort = Cohort.of(games, own.game[usable & np.isin(own.season, list(seasons))])
                    inside = np.isin([games[i].season for i in chosen.game], list(seasons)) if len(chosen.game) else \
                        np.zeros(0, dtype=bool)
                    bets.append({"version": name, "weight": kind, "odds": odds or "real", "period": period,
                                 **bet_table(cohort, chosen.take(inside))})

    primary = pair_up(lines, ok)
    study(PRIMARY_B, primary, PERIODS)
    study("price-adjusted", pair_up(lines, ok, adjust=True), PERIODS)
    study("margin removed by the power method", pair_up(lines, ok, method=power), PERIODS)
    study("with rows that contradict the winner's odds", pair_up(lines, ok | (reason == CONTRADICTS),
                                                                keep_contradictions=True), PERIODS)
    own = lines_of_a(games)
    study(REPLICATED, pair_up(own, np.ones(len(own.line), dtype=bool)), {"2018-19 to January 2023": REPLICATION})
    study(REVERSED, primary, PERIODS, reverse=True)
    return {"rows": rows, "bets": bets, "weights": weights, "decision": decide_b(rows, bets)}


PRIMARY_B, REPLICATED, REVERSED = "primary", "dataset A", "the handicap corrects the winner's odds"


def decide_b(rows: Sequence[Mapping], bets: Sequence[Mapping]) -> dict:
    own = {row["period"]: row for row in rows if row["version"] == PRIMARY_B}
    development, confirmation = above(own[DEVELOPMENT]), (own[CONFIRMATION]["p5"] or 0) > 0
    passed = development and confirmation
    chosen = [b for b in bets if b["version"] == PRIMARY_B and b["weight"] == "weight from earlier seasons"]
    return {"passes on development": development, "passes on confirmation": confirmation, "adds information": passed,
            "worth building": passed and worth_building(chosen)}


# --- Part C: a bookmaker that stands apart ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Gaps:
    """Usable rows of one market with the median of the others and the final margin or total."""

    lines: Lines
    median: np.ndarray
    result: np.ndarray

    @property
    def gap(self) -> np.ndarray:
        return self.lines.line - self.median


def gaps_of(games: Sequence[Game], lines: Lines, ok: np.ndarray) -> Gaps:
    median, count = median_of_others(lines, ok)
    result = np.asarray([(g.points if lines.market == "total" else g.margin) if g.in_cohort else np.nan for g in games]
                        + [np.nan], dtype=float)[lines.game]
    keep = ok & (count >= MIN_OTHERS) & np.isfinite(result) & np.isin(lines.season, PERIODS[BOTH])
    return Gaps(lines.take(keep), median[keep], result[keep])


def gap_bets(found: Gaps, smallest: float, below: float = math.inf) -> Bets:
    """The side the gap favours at the bookmaker's own line and price, one per game."""
    lines, size = found.lines, np.abs(found.gap)
    rows = np.flatnonzero((size >= smallest) & (size < below))
    rows = rows[one_per_game(lines.game[rows], size[rows], lines.book[rows])] if len(rows) else rows
    first = found.gap[rows] < 0  # a lower line than the others: the home side, or the over
    y, fair = found.result[rows] - lines.line[rows], proportional(lines.first[rows], lines.second[rows])
    return Bets(lines.game[rows], np.where(first, y, -y), np.where(first, lines.first[rows], lines.second[rows]),
                np.where(first, fair, 1 - fair))


def reality(games: Sequence[Game], found: Gaps) -> list[dict]:
    """How far to move from the own line towards the other one: t in own + t x (other - own)."""
    rows, lines = [], found.lines

    def add(name: str, period: str, game, own, other, result) -> None:
        cohort = Cohort.of(games, game)
        rows.append({"market": lines.market, "case": name, "period": period,
                     **slope_estimate(cohort, game, other - own, result - own, origin=True)})

    size = np.abs(found.gap)
    for period, seasons in PERIODS.items():
        inside = np.isin(lines.season, seasons)
        for name, keep in (("median of the others, all gaps", size >= 0),
                           ("median of the others, gaps below 3", size < LARGE_GAP),
                           ("median of the others, gaps of 1 or more", size >= PRIMARY_GAP),
                           ("median of the others, gaps of 1 to below 3", (size >= PRIMARY_GAP) & (size < LARGE_GAP))):
            rows_ = keep & inside
            add(name, period, lines.game[rows_], lines.line[rows_], found.median[rows_], found.result[rows_])
    own, other = two_of_each(lines.game, np.random.default_rng(SEED))
    add("two random bookmakers", BOTH, lines.game[own], lines.line[own], lines.line[other], found.result[own])
    first, second = all_pairs(lines.game)
    for book, name in enumerate(BOOKS):
        for against, keep in (("any other bookmaker", lines.book[first] == book),
                              (BOOKS[PINNACLE], (lines.book[first] == book) & (lines.book[second] == PINNACLE))):
            if against == name:
                continue
            a, b = first[keep], second[keep]
            add(f"{name} against {against}", BOTH, lines.game[a], lines.line[a], lines.line[b], found.result[a])
    a, b = (part[(lines.book[first] != PINNACLE) & (lines.book[second] == PINNACLE)] for part in (first, second))
    add(f"any bookmaker against {BOOKS[PINNACLE]}", BOTH, lines.game[a], lines.line[a], lines.line[b], found.result[a])
    return rows


def two_of_each(game: np.ndarray, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    """Two different random rows of every game that has at least two, in random order."""
    order = np.lexsort((rng.random(len(game)), game))
    place = np.arange(len(game)) - np.searchsorted(game[order], game[order])
    first, second = order[place == 0], order[place == 1]
    first = first[np.isin(game[first], game[second])]
    return first, second


def all_pairs(game: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Every ordered pair of different rows of the same game."""
    first, second = [], []
    order = np.argsort(game, kind="stable")
    for rows in np.split(order, np.flatnonzero(np.diff(game[order])) + 1):
        a, b = np.meshgrid(rows, rows, indexing="ij")
        keep = a != b
        first.append(a[keep])
        second.append(b[keep])
    return np.concatenate(first), np.concatenate(second)


def part_c(games: Sequence[Game], markets: Mapping[str, tuple[Lines, np.ndarray]]) -> dict:
    bets, moves, apart = [], [], []
    for market, (lines, ok) in markets.items():
        found = gaps_of(games, lines, ok)
        for period, seasons in PERIODS.items():
            inside = np.isin(found.lines.season, seasons)
            part = Gaps(found.lines.take(inside), found.median[inside], found.result[inside])
            cohort = Cohort.of(games, part.lines.game)
            for smallest in GAPS:
                for below, name in ((math.inf, "all"), (LARGE_GAP, "without gaps of 3 or more")):
                    bets.append({"market": market, "gap": smallest, "rows": name, "period": period,
                                 "primary": smallest == PRIMARY_GAP, **bet_table(cohort, gap_bets(part, smallest, below))})
        wide = np.abs(found.gap) >= PRIMARY_GAP
        apart += [{"market": market, "bookmaker": name, "rows": int((found.lines.book == b).sum()),
                   "gaps of 1 or more": int((wide & (found.lines.book == b)).sum())} for b, name in enumerate(BOOKS)]
        moves += reality(games, found)
    return {"bets": bets, "t": moves, "apart": apart, "density": densities(games), "decision": decide_c(bets, markets)}


def decide_c(bets: Sequence[dict], markets: Sequence[str]) -> dict:
    """Both markets on development with Holm, then confirmation, each also without gaps of 3 points or more."""
    def pick(market: str, period: str, rows: str) -> dict:
        return next(b for b in bets if b["market"] == market and b["period"] == period and b["rows"] == rows
                    and b["gap"] == PRIMARY_GAP)

    kinds = ("all", "without gaps of 3 or more")
    for rows in kinds:
        own = [pick(m, DEVELOPMENT, rows) for m in markets]
        for row, adjusted in zip(own, holm([row.get("above_price_p") for row in own]), strict=True):
            row["above_price_p_holm"] = adjusted
    out = {}
    for market in markets:
        development = all(above(pick(market, DEVELOPMENT, r), "above_price_ci")
                          and pick(market, DEVELOPMENT, r)["above_price_p_holm"] < LEVEL for r in kinds)
        confirmation = all((pick(market, CONFIRMATION, r).get("above_price_p5") or 0) > 0 for r in kinds)
        chosen = [b for b in bets if b["market"] == market and b["gap"] == PRIMARY_GAP and b["rows"] == "all"]
        out[market] = {"passes on development": development, "passes on confirmation": confirmation,
                       "adds information": development and confirmation,
                       "worth building": development and confirmation and worth_building(chosen)}
    return out


def density(distance: np.ndarray, width: float) -> np.ndarray:
    """Share of each game that lies within ``width`` of the line; the edge counts half."""
    size = np.abs(distance)
    return np.where(size < width, 1.0, np.where(size == width, 0.5, 0.0)) / (2 * width)


def densities(games: Sequence[Game]) -> list[dict]:
    """How much one point of line changes the chance near the line."""
    rows = []
    places = np.asarray([i for i, g in enumerate(games) if g.in_cohort])
    season = np.asarray([games[i].season for i in places])
    for market in ("handicap", "total"):
        line = np.asarray([games[i].line if market == "handicap" else games[i].total for i in places], dtype=float)
        y = np.asarray([games[i].margin if market == "handicap" else games[i].points for i in places]) - line
        cuts = (("0 to 4.5", 0, 4.5), ("5 to 9.5", 5, 9.5), ("10 or more", 10, 99)) if market == "handicap" else (
            ("below 200", 0, 199.5), ("200 to 219.5", 200, 219.5), ("220 or more", 220, 999))
        groups = [(name, np.isin(season, list(own))) for name, own in DENSITY_PERIODS.items()]
        groups += [(f"line {name}", (np.abs(line) >= low) & (np.abs(line) <= top)) for name, low, top in cuts]
        for name, inside in groups:
            if not inside.any():
                continue
            cohort = Cohort.of(games, places[inside])
            row = {"market": market, "group": name, "games": int(inside.sum()), "sd": float(y[inside].std()),
                   "mean_absolute": float(np.abs(y[inside]).mean())}
            for width in (5.0, 3.0):
                found = estimate(cohort.days, cohort.sums(places[inside], density(y[inside], width), 1.0), ratio)
                row |= {f"per_point_{width:.0f}": found["value"], f"per_point_{width:.0f}_ci": found["ci"]}
            rows.append(row)
    return rows


# --- Part D: the present models --------------------------------------------------------------------------------


def saved_forecasts(data_dir: Path, stage10: Path, stage11_cache: Path) -> tuple[dict, dict, dict]:
    """Margin forecasts by game of the present ensemble, with M5b and with the correction that knows who played.

    Rebuilds only the last step of each stage from its cached fits; a missing or different cache stops the study.
    """
    from . import availability_study as a8
    from . import team_strength_study as s11
    from .q1_data import load_player_boxes, q1_labels
    from .recalibration_forecasts import Season
    from .recalibration_study import season_frame
    from .team_strength import Fit, schedule_facts, slates
    from .v40_data import load_advanced

    inputs = s11.load_inputs(data_dir)
    by_id = {row.game.game_id: row for row in inputs.rows}
    g = {s: Season.from_json(json.loads((stage10 / f"G_{s}.json").read_text(encoding="utf-8")))
         for s in range(2021, 2027)}
    members_key = f"{s11.code_hash(s11.CODE_FILES[1:6])}_{s11.inputs_hash(inputs.rows, inputs.labels)}"
    m5_key = f"{s11.code_hash(s11.CODE_FILES[:1])}_{s11.games_hash(inputs.history)}"
    data = slates(inputs.history, schedule_facts(inputs.history))

    def cached(name: str) -> dict:
        return json.loads((stage11_cache / name).read_text(encoding="utf-8"))

    fits = {("M5b", s): Fit(**cached(f"M5b_{s}_{m5_key}.json")) for s in range(2021, 2027)}
    points = {i: np.asarray([f.home, f.away]) for i, f in s11.m5_forecasts({"M5b": data}, fits)["M5b"].items()}
    plain, with_m5b = {}, {}
    for season in range(2022, 2027):
        members = s11.Members.from_json(cached(f"members_{season}_{members_key}.json"))
        present = s11.build_ensemble(members, by_id)
        s11.gate_r0(members, present, g[season])
        joint = s11.build_ensemble(members, by_id, points, "M5b")
        for target, value in ((plain, present.points), (with_m5b, joint.points)):
            target |= {i: float(p[0] - p[1]) for i, p in zip(members.test_ids, value, strict=True) if np.all(np.isfinite(p))}

    advanced = load_advanced(data_dir, inputs.history)
    labels, _ = q1_labels(data_dir, inputs.history, advanced)
    boxes, _ = load_player_boxes(data_dir, inputs.history, advanced, labels)
    index = a8.PlayerIndex(boxes, a8.player_scores(data_dir, boxes)[0])
    games = {game.game_id: game for game in inputs.history}
    frames = {}
    for season in range(2021, 2027):
        frame = season_frame(g[season])
        found = {i: a8.game_features(index, games[i], boxes) for i in frame["ids"]}
        frames[season] = a8.build_frame(season, frame["ids"], frame["dates"], frame["margin"], frame["total"],
                                        frame["actual_margin"], frame["actual_total"],
                                        {i: f for i, f in found.items() if f is not None})
    fixed, _ = a8.corrections(frames, sorted(frames), range(2023, 2027))
    lineup = {i: float(v) for s in range(2023, 2027)
              for i, v in zip(frames[s].ids, fixed[(s, "Tipoff", "V3 Value change", "margin")], strict=True)}
    return plain, with_m5b, lineup


def part_d(games: Sequence[Game], plain: Mapping, with_m5b: Mapping, lineup: Mapping) -> list[dict]:
    rows = []
    known = [g for g in games if g.in_cohort and g.fixture_id in lineup and g.fixture_id in with_m5b]
    for period, seasons in (("2022-23 to 2024-25", (2023, 2024, 2025)), ("2025-26", (2026,))):
        chosen = [g for g in known if g.season in seasons]
        days = [g.day for g in chosen]
        actual, line = (np.asarray([getattr(g, name) for g in chosen], dtype=float) for name in ("margin", "line"))
        for name, forecasts in (("present ensemble", plain), ("with M5b", with_m5b), ("knows who played", lineup)):
            value = np.asarray([forecasts[g.fixture_id] for g in chosen])
            found, weight = point_comparison(days, actual, value, line), encompassing(days, actual, value, line)
            rows.append({"period": period, "model": name, "games": len(chosen), "mae": found["model_mae"],
                         "line_mae": found["line_mae"], "difference": found["mae_difference"],
                         "difference_ci": found["mae_difference_ci"], "weight": weight["beta"],
                         "weight_ci": weight["beta_ci"]})
    return rows


def check_part_d(rows: Sequence[Mapping], games: Sequence[Game], with_m5b: Mapping, stage8a: Path, stage11: Path) -> dict:
    """The present and lineup rows equal Stage 8a, and M5b on all games of 2025-26 equals Stage 11."""
    import csv

    def table(path: Path) -> list[dict]:
        with path.open(encoding="utf-8", newline="") as stream:
            return list(csv.DictReader(stream))

    worst = 0.0
    slopes, gaps = table(stage8a / "encompassing.csv"), table(stage8a / "market_gap.csv")
    for row in rows:
        if row["model"] == "with M5b":
            continue
        kind = ("", "Plain ensemble") if row["model"] == "present ensemble" else ("Tipoff", "V3 Value change")
        period = "2025-26" if row["period"] == "2025-26" else "development pooled"
        for source, stored, own in ((slopes, "beta", "weight"), (gaps, "mae", "mae"), (gaps, "line_mae", "line_mae")):
            other = next(r for r in source if r["period"].startswith(period) and r["target"] == "margin"
                         and (r["information"], r["variant"]) == kind)
            worst = max(worst, abs(float(other[stored]) - row[own]))
            if int(other["games"]) != row["games"]:
                raise ValueError(f"Games differ from Stage 8a: {other['games']} and {row['games']}")
    chosen = [g for g in games if g.in_cohort and g.season == 2026 and g.fixture_id in with_m5b]
    mae = float(np.mean([abs(g.margin - with_m5b[g.fixture_id]) for g in chosen]))
    other = next(r for r in table(stage11 / "market.csv") if r["period"].startswith("2025-26") and r["target"] == "margin"
                 and r["model"] == "Ensemble + M5b")
    worst = max(worst, abs(float(other["mae"]) - mae))
    result = {"largest_difference": worst, "games_2025_26": len(chosen), "stage11_games": int(other["games"])}
    if worst > 1e-9 or len(chosen) != int(other["games"]):
        raise ValueError(f"Part D differs from the earlier stages: {result}")
    return result


# --- Study -----------------------------------------------------------------------------------------------------


def suspicious(tables: Mapping[str, Sequence[Mapping]]) -> list[str]:
    """Everything that is too good to be believed without a search for leakage and data errors.

    Bets on the winner have uneven odds, so their win rate says nothing by itself and is not flagged.
    """
    found = []
    for table, rows in tables.items():
        for row in rows:
            where = ", ".join([table, *(str(v) for k, v in row.items() if k in (
                "variant", "version", "weight", "market", "gap", "rows", "period", "odds") and v is not None)])
            if above(row, "return_ci"):
                found.append(f"{where}: return above 0")
            if row.get("bets", 0) >= SUSPICIOUS_BETS and row.get("win_rate", 0) > SUSPICIOUS_WIN_RATE \
                    and row.get("version") != REVERSED:
                found.append(f"{where}: win rate {row['win_rate']:.3f}")
            if row.get("log_loss_difference") is not None and row["log_loss_difference"] < SUSPICIOUS_LOG_LOSS:
                found.append(f"{where}: log loss {row['log_loss_difference']:.4f}")
    return found


def usable_rows(handicaps: Lines, totals: Lines) -> tuple[np.ndarray, np.ndarray, list[dict]]:
    """Rows that break no rule. A handicap 4 points or more from its own winner's odds is wrong too."""
    reasons = {"handicap": wrong_rows(handicaps), "total": wrong_rows(totals)}
    ok = reasons["handicap"] == ""
    far = pair_up(handicaps, ok, keep_contradictions=True)
    reasons["handicap"][ok & (np.abs(far.d) >= CONTRADICTION_POINTS)] = "4 points or more from the winner's odds"
    rows = [{"market": market, "reason": name or "usable", "rows": count,
             "rows of 2006-07": int((reason[lines.season == 2007] == name).sum())}
            for (market, reason), lines in zip(reasons.items(), (handicaps, totals), strict=True)
            for name, count in Counter(reason.tolist()).items()]
    return reasons["handicap"] == "", reasons["total"] == "", rows


def compare_datasets(games: Sequence[Game], markets: Mapping[str, tuple[Lines, np.ndarray]]) -> list[dict]:
    """Line of dataset A minus the median of dataset B on common games, by season. No result is read."""
    rows = []
    for market, (lines, ok) in markets.items():
        for season in range(2008, 2019):
            own = np.flatnonzero(ok & (lines.season == season))
            gaps = []
            for part in np.split(own, np.flatnonzero(np.diff(lines.game[own])) + 1):
                game = games[lines.game[part[0]]]
                line = game.line if market == "handicap" else game.total
                if line is not None:
                    gaps.append(line - float(np.median(lines.line[part])))
            gap = np.asarray(gaps)
            rows.append({"market": market, "season": label(season), "games": len(gap), "mean": float(gap.mean()),
                         "mean_absolute": float(np.abs(gap).mean()), "same": float((gap == 0).mean()),
                         "1 point or more": float((np.abs(gap) >= 1).mean())})
    return rows


def run(args: argparse.Namespace) -> dict:
    from .recalibration_study import _csv, provenance
    from .v31_experiment import _new_directory, _write_json

    started = datetime.now(UTC)
    games, handicaps, totals, counts = load_lines(args.data_dir, args.dataset_b)
    ok_h, ok_t, wrong = usable_rows(handicaps, totals)
    markets = {"handicap": (handicaps, ok_h), "total": (totals, ok_t)}
    agreement = compare_datasets(games, markets)
    print("Lines compared; now reading results", flush=True)
    c = part_c(games, markets)
    b = part_b(games, handicaps, wrong_rows(handicaps))
    print("Parts B and C done", flush=True)
    a = part_a(games, args.workers)
    print("Part A done", flush=True)
    saved = saved_forecasts(args.data_dir, args.stage10_cache, args.stage11_cache)
    d = part_d(games, *saved)
    check = check_part_d(d, games, saved[1], args.stage8a, args.stage11)
    decision = {"A": a["decision"], "B": b["decision"], "C": c["decision"]}
    flags = suspicious({"A": a["rows"], "A bets": a["bets"], "B bets": b["bets"], "C bets": c["bets"]})
    with _new_directory(args.output) as pending:
        for name, rows in {
            "a_scores": a["rows"], "a_bets": a["bets"], "a_choices": a["choices"], "a_cover_rates": a["cover"],
            "b_slopes": b["rows"], "b_bets": b["bets"], "b_weights": b["weights"], "c_bets": c["bets"], "c_t": c["t"],
            "c_density": c["density"], "c_apart": c["apart"], "d_models": d, "wrong_rows": wrong,
            "datasets_compared": agreement}.items():
            _csv(pending / f"{name}.csv", rows)
        _write_json(pending / "summary.json", {
            "started_utc": started.isoformat(), "provenance": provenance(__file__), "counts": counts,
            "cohort": {label(s): n for s, n in sorted(Counter(g.season for g in games if g.in_cohort).items())},
            "decision": decision, "suspicious": flags, "part_d_check": check})
    print("Decision:", json.dumps(decision), flush=True)
    print("Suspicious:", json.dumps(flags), flush=True)
    return decision


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for name in ("--data-dir", "--dataset-b", "--stage8a", "--stage10-cache", "--stage11-cache", "--stage11", "--output"):
        parser.add_argument(name, type=Path, required=True)
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args(argv)
    for name in ("data_dir", "dataset_b", "stage8a", "stage10_cache", "stage11_cache", "stage11", "output"):
        setattr(args, name, getattr(args, name).resolve())
    if args.output.is_relative_to(args.data_dir):
        raise ValueError("The output directory must lie outside the data directory")
    if args.output.exists():
        raise ValueError(f"{args.output} already exists")
    from threadpoolctl import threadpool_limits

    with threadpool_limits(limits=1):
        run(args)
    print("Written to", args.output, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
