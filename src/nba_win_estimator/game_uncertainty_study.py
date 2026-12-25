"""Stage 4, Part A: can we tell before a game that its forecast is less certain? Research only.

U0 is the present constant spread, U1 a conformal spread by pre-registered groups and U2 a scale model of the absolute
error. The mean forecast is the same in all of them. Both variants are fitted on the season-ahead errors of earlier
seasons only. See docs/GAME_UNCERTAINTY_PROTOCOL.md.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from bisect import bisect_left
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from .market_history_metrics import holm, per_game_losses, probability_summary
from .v40_model import MODEL_NAMES

FIRST_FIT = 2021
DEVELOPMENT = (2023, 2024, 2025)
HOLDOUT = 2026
SCORED = (*DEVELOPMENT, HOLDOUT)
SEASONS = tuple(range(FIRST_FIT, HOLDOUT + 1))
TARGETS = ("total", "margin")
Q1 = "Q1 total"
U0, R, U1, U2 = "U0 constant", "R pooled constant", "U1 groups", "U2 scale model"
VARIANTS = (U1, U2)
LEVELS = (80, 95)
EARLY_GAMES, LATE_GAMES = 15, 54
MIN_CELL = 250
INPUTS = ("Disagreement", "Early", "Late", "Expected total", "Absolute expected margin", "Back-to-back teams")
TRAITS = (("Early games", "Later games"), ("High disagreement", "Low disagreement"),
          ("Core player missing", "No core player missing"))
GAIN, HARM, RULE_P, COVERAGE = -0.005, 0.001, 0.05, (0.77, 0.83)
SUSPICIOUS = -0.03
Q1_COVERAGE = 0.95


def period_label(season: int) -> str:
    return f"{season - 1}-{str(season)[-2:]}" + (" (reused holdout)" if season == HOLDOUT else "")


# --- Distributions ---------------------------------------------------------------------------------------------


def conformal_quantile(scores: np.ndarray, level: int) -> float:
    """The ceil(level (n + 1))-th smallest score; the largest one when the sample is too small for the level."""
    rank = math.ceil(level * (len(scores) + 1) / 100 - 1e-9)
    return float(np.sort(scores)[min(rank, len(scores)) - 1])


def crps(atoms: np.ndarray, u: np.ndarray) -> np.ndarray:
    """CRPS of the equally weighted sorted atoms at every u: E|X - u| - E|X - X'| / 2."""
    n = len(atoms)
    sums = np.concatenate([[0.0], np.cumsum(atoms)])
    below = np.searchsorted(atoms, u, side="right")
    first = (u * below - sums[below] + (sums[-1] - sums[below]) - u * (n - below)) / n
    spread = 2 * float((2 * np.arange(1, n + 1) - n - 1) @ atoms) / n ** 2
    return first - spread / 2


@dataclass(frozen=True, slots=True)
class Spread:
    """Predictive distributions of many games: centre + scale * atoms of the game's group."""

    centre: np.ndarray
    scale: np.ndarray
    group: np.ndarray  # index into atoms
    atoms: list[np.ndarray]  # sorted, one array per group
    offsets: list[dict[int, tuple[float, float]]]  # interval ends per group and level, before scaling

    def crps(self, y: np.ndarray) -> np.ndarray:
        out = np.empty(len(y))
        for index, atoms in enumerate(self.atoms):
            inside = self.group == index
            out[inside] = self.scale[inside] * crps(atoms, ((y - self.centre) / self.scale)[inside])
        return out

    def interval(self, level: int) -> tuple[np.ndarray, np.ndarray]:
        ends = np.asarray([offsets[level] for offsets in self.offsets])[self.group]
        return self.centre + self.scale * ends[:, 0], self.centre + self.scale * ends[:, 1]

    def above_zero(self) -> np.ndarray:
        """Smoothed probability of a positive result, as the ensemble's empirical method."""
        out = np.empty(len(self.centre))
        for index, atoms in enumerate(self.atoms):
            inside = self.group == index
            count = len(atoms) - np.searchsorted(atoms, (-self.centre / self.scale)[inside], side="right")
            out[inside] = (count + 0.5) / (len(atoms) + 1)
        return out

    @property
    def mean(self) -> np.ndarray:
        return self.centre + self.scale * np.asarray([atoms.mean() for atoms in self.atoms])[self.group]


def symmetric(scores: np.ndarray) -> tuple[np.ndarray, dict[int, tuple[float, float]]]:
    ends = {level: conformal_quantile(scores, level) for level in LEVELS}
    return np.sort(np.concatenate([-scores, scores])), {level: (-value, value) for level, value in ends.items()}


def constant(forecast: np.ndarray, residuals: np.ndarray, offsets: Mapping[int, tuple[float, float]]) -> Spread:
    """U0: the forecast plus the stored errors of the calibration block, as issued."""
    return Spread(forecast, np.ones(len(forecast)), np.zeros(len(forecast), dtype=int), [np.sort(residuals)],
                  [dict(offsets)])


# --- Games -----------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Games:
    """Pregame inputs, results and centres of one season for one target."""

    season: int
    ids: list[str]
    dates: list[date]
    y: np.ndarray
    forecast: np.ndarray
    centre_error: float  # c_k: mean error on the ensemble's own calibration block
    disagreement: np.ndarray
    early: np.ndarray
    late: np.ndarray
    missing: np.ndarray
    expected_total: np.ndarray
    absolute_margin: np.ndarray
    rest: np.ndarray

    @property
    def centre(self) -> np.ndarray:
        return self.forecast + self.centre_error

    @property
    def score(self) -> np.ndarray:
        return np.abs(self.y - self.centre)

    @property
    def inputs(self) -> np.ndarray:
        return np.column_stack([self.disagreement, self.early, self.late, self.expected_total, self.absolute_margin,
                                self.rest]).astype(float)


def stack(games: Sequence[Games], name: str) -> np.ndarray:
    return np.concatenate([getattr(value, name) for value in games])


def earlier(games: Mapping[int, Games], season: int) -> list[Games]:
    """The fit games of a season: every earlier season from 2020-21 on."""
    return [games[j] for j in sorted(games) if j < season]


# --- U1 and R --------------------------------------------------------------------------------------------------


def merged_groups(counts: Mapping[tuple[bool, bool, bool], int], minimum: int = MIN_CELL) -> dict[tuple, tuple]:
    """Cell (early, high, missing) -> group key after the pre-registered merging."""
    parts = {}
    for early in (True, False):
        found = {}
        for high in (True, False):
            pair = [(early, high, missing) for missing in (True, False)]
            joined = min(counts.get(cell, 0) for cell in pair) < minimum
            for cell in pair:
                found[cell] = (early, high, None) if joined else cell
        sizes: dict[tuple, int] = {}
        for cell, key in found.items():
            sizes[key] = sizes.get(key, 0) + counts.get(cell, 0)
        if min(sizes.values()) < minimum:
            found = dict.fromkeys(found, (early, None, None))
        parts[early] = found
    totals = [sum(counts.get(cell, 0) for cell in parts[early]) for early in (True, False)]
    if min(totals) < minimum:
        return {cell: (None, None, None) for part in parts.values() for cell in part}
    return parts[True] | parts[False]


def group_name(key: tuple) -> str:
    if key == (None, None, None):
        return "All games"
    names = [pair[0] if value else pair[1] for pair, value in zip(TRAITS, key, strict=True) if value is not None]
    return ", ".join([names[0], *(name.lower() for name in names[1:])])


def boundary(fit: Sequence[Games]) -> float:
    return float(np.median(stack(fit, "disagreement")))


def cells(games: Games, limit: float) -> list[tuple[bool, bool, bool]]:
    return [(bool(a), bool(b > limit), bool(c)) for a, b, c in
            zip(games.early, games.disagreement, games.missing, strict=True)]


def fit_groups(fit: Sequence[Games], test: Games, single: bool = False) -> tuple[Spread, list[dict]]:
    """U1, or R with ``single``: the absolute errors of the fit games of the game's group, on both sides."""
    limit = boundary(fit)
    past = [cell for value in fit for cell in cells(value, limit)]
    scores = stack(fit, "score")
    counts = {cell: past.count(cell) for cell in set(past)}
    keys = {cell: (None, None, None) for a in (True, False) for b in (True, False) for c in (True, False)
            for cell in [(a, b, c)]} if single else merged_groups(counts)
    order = list(dict.fromkeys(keys.values()))
    member = np.asarray([order.index(keys[cell]) for cell in past])
    built = [symmetric(scores[member == index]) for index in range(len(order))]
    spread = Spread(test.centre, np.ones(len(test.ids)),
                    np.asarray([order.index(keys[cell]) for cell in cells(test, limit)], dtype=int),
                    [atoms for atoms, _ in built], [offsets for _, offsets in built])
    audit = [{"group": group_name(key), "fit_games": int((member == index).sum()), "disagreement_boundary": limit,
              "mean_absolute_error": float(scores[member == index].mean()),
              **{f"half_width_{level}": built[index][1][level][1] for level in LEVELS}}
             for index, key in enumerate(order)]
    return spread, audit


# --- U2 --------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ScaleModel:
    low: np.ndarray
    high: np.ndarray
    centre: np.ndarray
    width: np.ndarray
    coefficients: np.ndarray  # intercept first, standardised inputs

    @classmethod
    def fit(cls, x: np.ndarray, scores: np.ndarray) -> ScaleModel:
        """Gamma regression with a log link by Newton's method; the objective is convex."""
        centre, width = x.mean(axis=0), x.std(axis=0)
        width = np.where(width > 0, width, 1.0)
        design = np.column_stack([np.ones(len(x)), (x - centre) / width])
        b = np.zeros(design.shape[1])
        b[0] = math.log(scores.mean())
        for _ in range(100):
            ratio = scores / np.exp(design @ b)
            step = np.linalg.lstsq(design.T @ (design * ratio[:, None]), design.T @ (ratio - 1), rcond=None)[0]
            b = b + step
            if np.abs(step).max() < 1e-10:
                return cls(x.min(axis=0), x.max(axis=0), centre, width, b)
        raise ValueError("The scale model did not converge")

    def predict(self, x: np.ndarray) -> np.ndarray:
        x = np.clip(x, self.low, self.high)
        return np.exp(self.coefficients[0] + ((x - self.centre) / self.width) @ self.coefficients[1:])


def fit_scale(fit: Sequence[Games], test: Games) -> tuple[Spread, dict]:
    x, scores = np.concatenate([value.inputs for value in fit]), stack(fit, "score")
    model = ScaleModel.fit(x, scores)
    atoms, offsets = symmetric(scores / model.predict(x))
    spread = Spread(test.centre, model.predict(test.inputs), np.zeros(len(test.ids), dtype=int), [atoms], [offsets])
    return spread, {"fit_games": len(scores), "intercept": float(model.coefficients[0]),
                    **{name: float(value) for name, value in zip(INPUTS, model.coefficients[1:], strict=True)},
                    **{f"sd of {name}": float(value) for name, value in zip(INPUTS, model.width, strict=True)}}


# --- The core-player trait -------------------------------------------------------------------------------------


def core_missing(index, team: str, season: int, day: date) -> int:
    """Core players of the team who did not play in its previous game of the season ("Day before" of Stage 8a).

    The previous game is the last one with a valid player box.
    """
    position = bisect_left(index.team_dates.get(team, []), day)
    if not position or index.team_games[team][position - 1].season_end_year != season:
        return 0
    played = index.team_games[team][position - 1].minutes()
    return sum(player.athlete_id not in played for player in index.core(team, season, day).players)


# --- Scoring ---------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class Scored:
    """Per-game results of one season and target for every distribution."""

    season: int
    games: Games
    high: np.ndarray
    spreads: dict[str, Spread]
    values: dict[str, dict[str, np.ndarray]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        y = self.games.y
        for name, spread in self.spreads.items():
            item = {"crps": spread.crps(y)}
            for level in LEVELS:
                low, high = spread.interval(level)
                miss = np.maximum(low - y, 0) + np.maximum(y - high, 0)
                item |= {f"width {level}": high - low, f"inside {level}": ((y >= low) & (y <= high)).astype(float),
                         f"score {level}": high - low + miss * 2 / (1 - level / 100)}
            self.values[name] = item


def score_season(games: Mapping[int, Games], season: int, present: Spread) -> tuple[Scored, dict]:
    test, fit = games[season], earlier(games, season)
    reference, _ = fit_groups(fit, test, single=True)
    grouped, groups = fit_groups(fit, test)
    scaled, coefficients = fit_scale(fit, test)
    high = test.disagreement > boundary(fit)
    return (Scored(season, test, high, {U0: present, R: reference, U1: grouped, U2: scaled}),
            {"groups": groups, "coefficients": coefficients})


@dataclass(frozen=True, slots=True)
class Pool:
    dates: list[date]
    masks: dict[str, np.ndarray]
    cell: list[str]
    error: np.ndarray
    season: np.ndarray
    values: dict[str, dict[str, np.ndarray]]


def pool(scored: Sequence[Scored]) -> Pool:
    def join(pick) -> np.ndarray:
        return np.concatenate([pick(value) for value in scored])

    masks = {"All games": np.ones(sum(len(s.games.ids) for s in scored), dtype=bool)}
    traits = (join(lambda s: s.games.early), join(lambda s: s.high), join(lambda s: s.games.missing))
    for (yes, no), trait in zip(TRAITS, traits, strict=True):
        masks |= {yes: trait.astype(bool), no: ~trait.astype(bool)}
    names = list(scored[0].values)
    return Pool([d for s in scored for d in s.games.dates], masks,
                [group_name((bool(a), bool(b), bool(c))) for a, b, c in zip(*traits, strict=True)],
                join(lambda s: s.games.score), np.concatenate([np.full(len(s.games.ids), s.season) for s in scored]),
                {n: {m: join(lambda s, n=n, m=m: s.values[n][m]) for m in scored[0].values[n]} for n in names})


def compare(dates: Sequence[date], first: np.ndarray, second: np.ndarray) -> dict:
    from .recalibration_study import paired

    return paired(dates, first, second)


def primary_table(pools: Mapping[str, Pool], period: str, role: str, decides: bool) -> list[dict]:
    rows = []
    for variant in VARIANTS:
        for target, data in pools.items():
            own, base, reference = (data.values[n]["crps"] for n in (variant, U0, R))
            against_r = compare(data.dates, own, reference)
            coverage = {name: float(data.values[variant]["inside 80"][mask].mean())
                        for name, mask in data.masks.items() if mask.any()}
            rows.append({
                "period": period, "role": role, "variant": variant, "target": target, "games": len(data.dates),
                "u0_crps": float(base.mean()), "crps": float(own.mean()), **compare(data.dates, own, base),
                "relative_change": float((own - base).mean() / base.mean()),
                "versus_r": against_r["difference"] / float(reference.mean()), "versus_r_ci": against_r["ci"],
                "versus_r_p": against_r["p"], **{f"coverage 80: {name}": value for name, value in coverage.items()}})
    if decides:
        for row, adjusted in zip(rows, holm([row["p"] for row in rows]), strict=True):
            row["p_holm"] = adjusted
    return rows


def decide(rows: Sequence[Mapping]) -> dict:
    """The pre-registered rule: a clear CRPS gain on one target, no harm on the other, honest coverage everywhere."""
    names = [name for pair in TRAITS for name in pair]
    found = {}
    for variant in VARIANTS:
        own = {row["target"]: row for row in rows if row["variant"] == variant}
        gains = [t for t in TARGETS if own[t]["relative_change"] <= GAIN and own[t]["p_holm"] is not None
                 and own[t]["p_holm"] < RULE_P]
        harmless = {t: own[t]["relative_change"] <= HARM for t in TARGETS}
        outside = [f"{t}: {name} {own[t][f'coverage 80: {name}']:.3f}" for t in TARGETS for name in names
                   if not COVERAGE[0] <= own[t][f"coverage 80: {name}"] <= COVERAGE[1]]
        allowed = [t for t in gains if all(harmless[other] for other in TARGETS if other != t)]
        found[variant] = {
            "gain": gains, "harm": [t for t in TARGETS if not harmless[t]], "coverage_outside": outside,
            "worth_pursuing": bool(allowed) and not outside,
            "better_than_r": [t for t in allowed if own[t]["versus_r"] < 0 and own[t]["versus_r_p"] is not None
                              and own[t]["versus_r_p"] < RULE_P],
            "suspicious": [t for t in TARGETS if own[t]["relative_change"] < SUSPICIOUS]}
    passing = [v for v in VARIANTS if found[v]["worth_pursuing"]]
    if not passing:
        reading = "no variant passes: stop this direction"
    elif found[passing[0]]["better_than_r"]:
        reading = f"{passing[0]} is worth pursuing"
    else:
        reading = f"{passing[0]} passes, but not by telling games apart: R, one spread from more past errors, does as well"
    return {"variants": found, "choice": passing[0] if passing else None, "reading": reading}


def reference_table(pools: Mapping[str, Pool], period: str) -> list[dict]:
    rows = []
    for target, data in pools.items():
        own, base = data.values[R]["crps"], data.values[U0]["crps"]
        rows.append({"period": period, "target": target, "games": len(data.dates), "u0_crps": float(base.mean()),
                     "r_crps": float(own.mean()), "relative_change": float((own - base).mean() / base.mean()),
                     **compare(data.dates, own, base)})
    return rows


def interval_table(pools: Mapping[str, Pool], period: str) -> list[dict]:
    """Width, score and coverage over all games, per trait and per cell."""
    rows = []
    for target, data in pools.items():
        chosen = [("group", name, mask) for name, mask in data.masks.items()]
        labels = np.asarray(data.cell)
        chosen += [("cell", name, labels == name) for name in sorted(set(data.cell))]
        for kind, name, mask in chosen:
            if not mask.any():
                continue
            for variant, value in data.values.items():
                rows.append({"period": period, "target": target, "kind": kind, "group": name, "variant": variant,
                             "games": int(mask.sum()), "mean_absolute_error": float(data.error[mask].mean()),
                             "crps": float(value["crps"][mask].mean()),
                             **{f"{part} {level}": float(value[f"{part} {level}"][mask].mean())
                                for level in LEVELS for part in ("width", "inside", "score")}})
    return rows


def _ranks(values: np.ndarray) -> np.ndarray:
    from scipy.stats import rankdata

    return rankdata(values)


def fifth_table(pools: Mapping[str, Pool], period: str) -> list[dict]:
    """Games sorted by the width of their interval within each season, in fifths."""
    rows = []
    for target, data in pools.items():
        for variant in VARIANTS:
            width = data.values[variant]["width 80"]
            fifth = np.empty(len(width), dtype=int)
            for season in np.unique(data.season):
                inside = np.flatnonzero(data.season == season)
                order = inside[np.lexsort((inside, width[inside]))]
                fifth[order] = np.arange(len(order)) * 5 // len(order)
            correlation = float(np.corrcoef(_ranks(width), _ranks(data.error))[0, 1])
            within = float(np.mean([np.corrcoef(_ranks(width[data.season == s]), _ranks(data.error[data.season == s]))[0, 1]
                                    for s in np.unique(data.season)]))
            for number in range(5):
                mask = fifth == number
                rows.append({"period": period, "target": target, "variant": variant, "fifth": number + 1,
                             "games": int(mask.sum()), "mean_width_80": float(width[mask].mean()),
                             "mean_absolute_error": float(data.error[mask].mean()),
                             "u0_coverage_80": float(data.values[U0]["inside 80"][mask].mean()),
                             "coverage_80": float(data.values[variant]["inside 80"][mask].mean()),
                             "rank_correlation_pooled": correlation, "rank_correlation_within_season": within})
    return rows


def probability_table(scored: Sequence[Scored], issued: Mapping[int, np.ndarray],
                      period: str) -> tuple[list[dict], list[dict]]:
    """P(home win) from each margin distribution against the issued probability and U0's own share."""
    dates = [d for s in scored for d in s.games.dates]
    win = np.concatenate([(s.games.y > 0).astype(float) for s in scored])
    names = {"Issued": np.concatenate([issued[s.season] for s in scored])}
    names |= {n: np.concatenate([s.spreads[n].above_zero() for s in scored]) for n in (U0, R, U1, U2)}
    loss = {n: per_game_losses(win, p)[1] for n, p in names.items()}
    rows, bins = [], []
    for name, p in names.items():
        summary = probability_summary(win, p)
        row = {"period": period, "probability": name, **{k: v for k, v in summary.items() if k != "reliability"}}
        for label, base in (("issued", "Issued"), ("u0", U0)):
            if name != base:
                found = compare(dates, loss[name], loss[base])
                row |= {f"versus_{label}": found["difference"], f"versus_{label}_ci": found["ci"],
                        f"versus_{label}_p": found["p"]}
        rows.append(row)
        bins += [{"period": period, "probability": name, **item} for item in summary["reliability"] if item["count"]]
    return rows, bins


def example_rows(scored: Scored, names: Mapping[str, str]) -> list[dict]:
    """The games at the 10th and the 90th percentile of U2's width."""
    width = scored.values[U2]["width 80"]
    order = np.lexsort((np.arange(len(width)), width))
    rows = []
    for label, share in (("certain", 0.1), ("uncertain", 0.9)):
        i = int(order[round(share * (len(order) - 1))])
        row = {"example": label, "game_id": scored.games.ids[i], "date": scored.games.dates[i].isoformat(),
               "game": names[scored.games.ids[i]], "forecast_total": float(scored.games.forecast[i]),
               "actual_total": float(scored.games.y[i])}
        for name in (U0, U1, U2):
            for level in LEVELS:
                low, high = scored.spreads[name].interval(level)
                row |= {f"{name} {level} low": float(low[i]), f"{name} {level} high": float(high[i])}
        rows.append(row | dict(zip(INPUTS, map(float, scored.games.inputs[i]), strict=True)))
    return rows


# --- Inputs ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Loaded:
    g: dict
    games: dict[str, dict[int, Games]]
    present: dict[str, dict[int, Spread]]
    issued: dict[int, np.ndarray]
    names: dict[str, str]
    checks: dict


def season_games(season: int, target: str, value, rows: Mapping[str, object], missing: Mapping[str, bool],
                 share: Mapping[str, float] | None = None, q1: Mapping[str, float] | None = None,
                 centre_error: float | None = None) -> tuple[Games, np.ndarray]:
    """Arrays of one season; also the positions of the games inside G_k."""
    mask = value.available if q1 is None else value.available & np.asarray([i in q1 for i in value.game_ids])
    keep = np.flatnonzero(mask)
    ids = [value.game_ids[i] for i in keep]
    points = value.points["ensemble"][keep]
    members = np.stack([value.points[name][keep] for name in MODEL_NAMES], axis=1)
    total, margin = points.sum(axis=1), points[:, 0] - points[:, 1]
    spread = members[:, :, 0] - members[:, :, 1] if target == "margin" else members.sum(axis=2)
    actual = value.actual[keep]
    played = [(rows[i].features["home_games_played"] or 0, rows[i].features["away_games_played"] or 0) for i in ids]
    lowest = np.asarray([min(pair) for pair in played])
    calibration = value.calibrated()
    if target == Q1:
        factor = np.asarray([share[i] for i in ids])
        forecast, y, expected = total * factor, np.asarray([q1[i] for i in ids], dtype=float), total * factor
    else:
        forecast = margin if target == "margin" else total
        y = actual[:, 0] - actual[:, 1] if target == "margin" else actual.sum(axis=1)
        expected = total
        centre_error = calibration.margin_bias if target == "margin" else calibration.total_bias
    return Games(season, ids, [value.dates[i] for i in keep], y, forecast, centre_error, spread.std(axis=1),
                 lowest < EARLY_GAMES, lowest >= LATE_GAMES, np.asarray([missing[i] for i in ids]), expected,
                 np.abs(margin),
                 np.asarray([sum(rows[i].features[f"{side}_back_to_back"] or 0 for side in ("home", "away"))
                             for i in ids], dtype=float)), keep


def issued_offsets(calibration, target: str) -> dict[int, tuple[float, float]]:
    position = {"margin": 2, "total": 3}[target]
    return {level: tuple(calibration.offsets[index][position]) for index, level in enumerate(LEVELS)}


def last_third(games: Games) -> np.ndarray:
    dates = sorted(set(games.dates))
    start = dates[2 * len(dates) // 3]
    return np.asarray([day >= start for day in games.dates])


def stored_forecasts(data_dir: Path, stage10: Path, history: Sequence, ensemble) -> tuple[dict, dict]:
    """The season-ahead forecasts G_k of the Stage 10 cache, after the checks that they may be used here.

    The cache must come from this code, G_2026 must equal the frozen artifact and every score must equal the history.
    """
    from .recalibration_forecasts import ReproductionError, Season, code_hash, gate_r1
    from .recalibration_study import BENCHMARK

    if f"code-{code_hash()}_" not in f"{stage10.name}":
        raise ReproductionError(f"The Stage 10 cache {stage10.name} was not written by this code ({code_hash()})")
    g = {s: Season.from_json(json.loads((stage10 / f"G_{s}.json").read_text(encoding="utf-8"))) for s in SEASONS}
    checks = {"code_hash": code_hash(), "R1": gate_r1(g[HOLDOUT], ensemble, data_dir / BENCHMARK / "games.csv")}
    scores = {game.game_id: (game.home_score, game.away_score) for game in history}
    for season, value in g.items():
        wrong = [i for i, pair in zip(value.game_ids, value.actual, strict=True) if scores.get(i) != tuple(pair)]
        if wrong:
            raise ReproductionError(f"{len(wrong)} final scores of {season} differ from the history")
    return g, checks


def load(data_dir: Path, stage10: Path) -> Loaded:
    from .daily_forecast import load_closed_history
    from .model_registry import load_ensemble_version
    from .q1_absence import CoreIndex
    from .q1_data import load_player_boxes, q1_labels
    from .q1_features import build_q1_rows
    from .recalibration_forecasts import FIXED_VERSION
    from .v40_data import load_advanced
    from .v40_features import build_matrix

    history = sorted(load_closed_history(data_dir, offline=True).games, key=lambda x: (x.game_date, x.game_id))
    if max(game.season_end_year for game in history) != HOLDOUT:
        raise ValueError("The history must end with 2025-26")
    ensemble = load_ensemble_version(data_dir, FIXED_VERSION)
    g, checks = stored_forecasts(data_dir, stage10, history, ensemble)
    advanced = load_advanced(data_dir, history, recorded=ensemble.metadata["provenance"]["team_boxscores"])
    labels, _ = q1_labels(data_dir, history, advanced)
    boxes, _ = load_player_boxes(data_dir, history, advanced, labels)
    rows = {row.game.game_id: row for row in
            build_q1_rows(build_matrix(history, advanced.games, ensemble.elo_config), labels)}
    index = CoreIndex(boxes)
    wanted = [i for value in g.values() for i in value.game_ids]
    missing = {}
    for i in wanted:
        game = rows[i].game
        missing[i] = any(core_missing(index, team, game.season_end_year, game.game_date) > 0
                         for team in (game.home_team_id, game.away_team_id))
    games: dict[str, dict[int, Games]] = {target: {} for target in TARGETS}
    present: dict[str, dict[int, Spread]] = {target: {} for target in TARGETS}
    issued = {}
    for season, value in g.items():
        calibration = value.calibrated()
        for target in TARGETS:
            games[target][season], keep = season_games(season, target, value, rows, missing)
            residuals = calibration.residual_margin if target == "margin" else calibration.residual_total
            present[target][season] = constant(games[target][season].forecast, residuals,
                                               issued_offsets(calibration, target))
        pair = value.points["ensemble"][keep]
        issued[season] = calibration.probabilities(pair[:, 0] - pair[:, 1])
    share = {i: rows[i].features["league_q1_share"] for i in wanted}
    q1 = {i: labels[i].home_q1 + labels[i].away_q1 for i in wanted if i in labels and share[i] is not None}
    checks["q1_label_share"] = {period_label(s): float(np.mean([i in q1 for i in value.game_ids]))
                                for s, value in g.items()}
    if min(checks["q1_label_share"].values()) >= Q1_COVERAGE:
        games[Q1], present[Q1] = {}, {}
        for season, value in g.items():
            residuals = None
            if season > FIRST_FIT:
                before = games[Q1][season - 1]
                residuals = (before.y - before.forecast)[last_third(before)]
            games[Q1][season], _ = season_games(season, Q1, value, rows, missing, share, q1,
                                                0.0 if residuals is None else float(residuals.mean()))
            if residuals is not None:
                offsets = {level: tuple(np.quantile(residuals, ((100 - level) / 200, (100 + level) / 200),
                                                    method="inverted_cdf").tolist()) for level in LEVELS}
                present[Q1][season] = constant(games[Q1][season].forecast, residuals, offsets)
    checks["boxes"] = len(boxes)
    names = {i: f"{rows[i].game.away_team_id} at {rows[i].game.home_team_id}" for i in wanted}
    return Loaded(g, games, present, issued, names, checks)


# --- Study -----------------------------------------------------------------------------------------------------


def run(data_dir: Path, stage10: Path, output: Path) -> dict:
    from .recalibration_study import _csv, provenance
    from .v31_experiment import _new_directory, _write_json

    started = datetime.now(UTC)
    loaded = load(data_dir, stage10)
    print("Checks passed:", loaded.checks["code_hash"], flush=True)
    scored: dict[str, dict[int, Scored]] = {}
    groups, coefficients = [], []
    for target, games in loaded.games.items():
        scored[target] = {}
        for season in SCORED:
            scored[target][season], audit = score_season(games, season, loaded.present[target][season])
            groups += [{"target": target, "season": period_label(season), **row} for row in audit["groups"]]
            coefficients.append({"target": target, "season": period_label(season), **audit["coefficients"]})
    tables: dict[str, list[dict]] = {name: [] for name in (
        "primary", "reference", "intervals", "fifths", "probabilities", "reliability", "q1")}
    periods = [("development pooled", DEVELOPMENT), *((period_label(s), (s,)) for s in SCORED)]
    decision = {}
    for period, seasons in periods:
        pools = {t: pool([scored[t][s] for s in seasons]) for t in TARGETS}
        role = "reused holdout" if seasons == (HOLDOUT,) else "development"
        rows = primary_table(pools, period, role, seasons == DEVELOPMENT)
        if seasons == DEVELOPMENT:
            decision = decide(rows)
        tables["primary"] += rows
        tables["reference"] += reference_table(pools, period)
        tables["intervals"] += interval_table(pools, period)
        tables["fifths"] += fifth_table(pools, period)
        found, bins = probability_table([scored["margin"][s] for s in seasons], loaded.issued, period)
        tables["probabilities"] += found
        tables["reliability"] += bins
        if Q1 in scored:
            quarter = {Q1: pool([scored[Q1][s] for s in seasons])}
            tables["q1"] += primary_table(quarter, period, "descriptive", False)
            tables["reference"] += reference_table(quarter, period)
            tables["intervals"] += interval_table(quarter, period)
            tables["fifths"] += fifth_table(quarter, period)
    with _new_directory(output) as pending:
        for name, rows in tables.items():
            if rows:
                _csv(pending / f"{name}.csv", rows)
        _csv(pending / "groups.csv", groups)
        _csv(pending / "coefficients.csv", coefficients)
        _csv(pending / "example.csv", example_rows(scored["total"][DEVELOPMENT[-1]], loaded.names))
        _write_json(pending / "summary.json", {
            "started_utc": started.isoformat(), "provenance": provenance(__file__), "stage10_cache": stage10.name,
            "checks": loaded.checks, "decision": decision, "q1_included": Q1 in scored,
            "games": {period_label(s): len(loaded.games["total"][s].ids) for s in SEASONS}})
    print("Decision:", json.dumps(decision), flush=True)
    return decision


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for name in ("--data-dir", "--stage10-cache", "--output"):
        parser.add_argument(name, type=Path, required=True)
    args = parser.parse_args(argv)
    data_dir, output = args.data_dir.resolve(), args.output.resolve()
    if output.is_relative_to(data_dir):
        raise ValueError("The output directory must lie outside the data directory")
    if output.exists():
        raise ValueError(f"{output} already exists")
    run(data_dir, args.stage10_cache.resolve(), output)
    print("Written to", output, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
