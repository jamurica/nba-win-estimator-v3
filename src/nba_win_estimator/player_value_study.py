"""Stage 22, Part A: player value, absences and the winner. Research only (docs/PLAYER_VALUE_PROTOCOL.md).

``develop`` opens nothing later than 2024-25 and writes a freeze file. ``final`` scores 2025-26 once and then reports
2026-27. Nothing is written to the data directory.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from scipy.special import expit, logit
from scipy.stats import norm

from .availability_study import COVERAGE_MIN, fit_beta
from .market_history_metrics import (
    block_bootstrap,
    blocks,
    holm,
    interval,
    per_game_losses,
)
from .player_value_data import (
    CORE_SIZE,
    FULL,
    SEASON_APPEARANCES,
    SETS,
    Data,
    TeamGame,
    Walk,
)
from .player_value_models import (
    BoxModel,
    BoxSettings,
    Games,
    PlusMinusSettings,
    Reference,
    box_model,
    games_of,
    isolated_values,
    plus_minus_values,
    rate_history,
    rates_matrix,
    reference_values,
    replacement_rates,
)

FIRST_FORECAST, FIRST_OWN = 2021, 2020
TUNING, DECISION, HOLDOUT, CURRENT = (2021, 2022), (2023, 2024, 2025), 2026, 2027
BOX_GRID = [BoxSettings(h, k, p) for h in (120, 240, 480) for k in (250, 500, 1000) for p in (0.01, 0.1, 1.0)]
PLUS_HALF_LIVES, PLUS_PENALTIES = (180, 365, 730), (25, 50, 100, 200, 400)
RATES_ONLINE = (0.0003, 0.001, 0.003, 0.01, 0.03)
REFERENCE, BOX, PLUS = "reference", "box", "plus-minus"
VALUES = (REFERENCE, BOX, PLUS)
CORRECTION, OWN = "correction", "own model"
FORMS = (CORRECTION, OWN)
COMBINATIONS = [(v, f) for v in (BOX, PLUS) for f in FORMS]
TIERS = (3.5, 2.0, 1.0)
GAPS = (0.05, 0.10, 0.15)
ODDS = (1.85, 1.91)
DETECTABLE = 2.8
SUSPICIOUS_LOSS, SUSPICIOUS_Q1 = -0.010, -0.05
STAR_SEASONS = tuple(range(2019, 2027))
ALPHA = 0.05
WALK_FILES = ("player_value_data.py", "player_props_data.py", "availability_study.py", "q1_absence.py", "q1_data.py",
              "q1_features.py", "v40_data.py", "v40_features.py")
CODE_FILES = ("player_value_models.py", "player_value_study.py", *WALK_FILES, "market_history.py", "market_history_data.py",
              "market_history_metrics.py", "matchups_study.py", "modeling.py", "player_props_study.py",
              "recalibration_forecasts.py", "recalibration_study.py", "v40_experiment.py", "v40_model.py")
SCORE_TOLERANCE = 1e-6
EVEN = np.linspace(-5, 5, 101)  # Expected margins around an even game.


def label(season: int) -> str:
    return f"{season - 1}-{str(season)[-2:]}"


# --- Inputs ----------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class Forecasts:
    """The present ensemble on the target games; NaN where there is none."""

    margin: np.ndarray
    total: np.ndarray
    points: np.ndarray  # (game, side)
    chance: dict[int, Callable[[np.ndarray], np.ndarray]]  # stored win calibration by season


@dataclass(slots=True)
class Inputs:
    data: Data
    walk: Walk
    games: Games
    base: Forecasts
    spread: np.ndarray  # home margin of the market line
    q1: np.ndarray  # (game, side), NaN without a verified label
    q1_base: np.ndarray  # B0


def attach(games: Games, found: Mapping[str, tuple[float, float]], chance: Mapping) -> Forecasts:
    points = np.asarray([found.get(g, (np.nan, np.nan)) for g in games.ids], dtype=float)
    return Forecasts(points[:, 0] - points[:, 1], points.sum(axis=1), points, dict(chance))


def read_forecasts(folder: Path, seasons: Sequence[int], scores: Mapping[str, tuple[int, int]]) -> tuple[dict, dict]:
    from .recalibration_forecasts import Season

    points, chance = {}, {}
    for k in seasons:
        season = Season.from_json(json.loads((folder / f"G_{k}.json").read_text(encoding="utf-8")))
        chance[k] = season.calibrated().probabilities
        for game, ready, pair, real in zip(season.game_ids, season.available, season.points["ensemble"], season.actual,
                                           strict=True):
            if scores[game] != tuple(real):
                raise ValueError(f"The stored forecast of {game} has another final score")
            if ready:
                points[game] = (float(pair[0]), float(pair[1]))
    return points, chance


def read_spreads(data_dir: Path, history: Sequence, last: int) -> dict[str, float]:
    from .market_history import load_snapshot
    from .market_history_data import join, read_dataset

    raw, _ = load_snapshot(data_dir)
    rows = [row for row in read_dataset(raw) if row.season_end_year <= last]
    joined, _ = join(rows, [game for game in history if game.season_end_year <= last])
    return {row["fixture_id"]: float(row["market_home_margin"]) for row in joined
            if row["score_agrees"] and row["market_home_margin"] is not None}


def read_q1(data_dir: Path, history: Sequence) -> tuple[dict[str, tuple[int, int]], dict[str, float]]:
    """Verified first-quarter points and the league share of the first quarter from earlier dates."""
    from .model_registry import load_ensemble_version
    from .q1_data import q1_labels
    from .q1_features import build_q1_rows
    from .recalibration_forecasts import FIXED_VERSION
    from .v40_data import load_advanced
    from .v40_features import build_matrix

    history = sorted(history, key=lambda g: (g.game_date, g.game_id))
    ensemble = load_ensemble_version(data_dir, FIXED_VERSION)
    advanced = load_advanced(data_dir, history)
    labels, _ = q1_labels(data_dir, history, advanced)
    rows = build_q1_rows(build_matrix(history, advanced.games, ensemble.elo_config), labels)
    return ({g: (v.home_q1, v.away_q1) for g, v in labels.items()},
            {r.game.game_id: float(r.features["league_q1_share"]) for r in rows
             if r.features["league_q1_share"] is not None})


def assemble_inputs(data: Data, walk: Walk, points: Mapping, chance: Mapping, spreads: Mapping[str, float],
                    q1: Mapping[str, tuple[int, int]], shares: Mapping[str, float]) -> Inputs:
    games = games_of(walk)
    base = attach(games, points, chance)
    share = np.asarray([shares.get(g, np.nan) for g in games.ids])
    return Inputs(data, walk, games, base, np.asarray([spreads.get(g, np.nan) for g in games.ids]),
                  np.asarray([q1.get(g, (np.nan, np.nan)) for g in games.ids], dtype=float),
                  base.points * share[:, None])


# --- Tuning ----------------------------------------------------------------------------------------------------


def least_squares(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    return np.linalg.lstsq(np.column_stack([np.ones(len(y)), x]), y, rcond=None)[0]


def own_forecasts(x: np.ndarray, y: np.ndarray, season: np.ndarray, scored: Sequence[int]) -> tuple[np.ndarray, dict]:
    """h + b x fitted on every season from 2019-20 to the one before."""
    out, fits = np.full(len(y), np.nan), {}
    for k in scored:
        fit, own = (season >= FIRST_OWN) & (season < k), season == k
        fits[k] = least_squares(x[fit], y[fit])
        out[own] = fits[k][0] + fits[k][1] * x[own]
    return out, fits


def tuning_error(games: Games, values: np.ndarray) -> float:
    use = games.season <= TUNING[-1]
    strength = games.strength(np.nan_to_num(values), 0)
    forecast, _ = own_forecasts((strength[:, 0] - strength[:, 1])[use], games.margin[use], games.season[use], TUNING)
    scored = np.isin(games.season[use], TUNING)
    return float(np.mean((games.margin[use] - forecast)[scored] ** 2))


def until(games: Games, dates: int) -> Games:
    """The games before a date index, so that a value matrix can stop there."""
    from dataclasses import replace

    keep = int(np.searchsorted(games.number, dates))

    def cut(lineups):
        use = lineups.row < 2 * keep
        return replace(lineups, row=lineups.row[use], date=lineups.date[use], player=lineups.player[use],
                       share=lineups.share[use], rows=2 * keep)

    return Games(games.ids[:keep], games.fixtures[:keep], games.season[:keep], games.number[:keep], games.margin[:keep],
                 games.total[:keep], games.per_100[:keep], games.pace[:keep], tuple(cut(t) for t in games.today),
                 cut(games.recent), games.has_recent[:keep])


def _tune_plus(data: Data, games: Games, prior: np.ndarray, half_life: float) -> list[dict]:
    settings = [PlusMinusSettings(half_life, p) for p in PLUS_PENALTIES]
    return [{"step": "plus-minus", "half_life": half_life, "penalty": s.penalty, "value": tuning_error(games, v)}
            for s, v in zip(settings, plus_minus_values(data, prior, settings), strict=True)]


def tune(data: Data, walk: Walk, games: Games, workers: int = 1) -> tuple[BoxSettings, PlusMinusSettings, list[dict]]:
    dates = int(np.flatnonzero(data.seasons <= TUNING[-1])[-1]) + 1
    early, replacement = until(games, dates), replacement_rates(data)
    log, best = [], None
    for half_life in dict.fromkeys(s.half_life for s in BOX_GRID):
        history = rate_history(data, half_life, dates)
        for minutes in dict.fromkeys(s.minutes for s in BOX_GRID):
            rates, league = rates_matrix(data, history, replacement, minutes, walk.pace)
            sums = early.today[0].total(rates).reshape(-1, 2, rates.shape[2])
            for s in BOX_GRID:
                if (s.half_life, s.minutes) != (half_life, minutes):
                    continue
                model = box_model(data, early, rates, league, s, sums)
                row = {"step": "box", "half_life": half_life, "minutes": minutes, "penalty": s.penalty,
                       "value": tuning_error(early, model.values)}
                log.append(row)
                if best is None or row["value"] < best[0]:
                    best = row["value"], s, model.values
    box = best[1]
    if workers > 1:
        with ProcessPoolExecutor(min(workers, len(PLUS_HALF_LIVES))) as pool:
            jobs = [pool.submit(_tune_plus, data, early, best[2], h) for h in PLUS_HALF_LIVES]
            rows = [row for job in jobs for row in job.result()]
    else:
        rows = [row for h in PLUS_HALF_LIVES for row in _tune_plus(data, early, best[2], h)]
    chosen = min(rows, key=lambda r: r["value"])
    plus = PlusMinusSettings(chosen["half_life"], chosen["penalty"])
    for row in log + rows:
        row["chosen"] = row is chosen or (row["step"] == "box" and BoxSettings(
            row["half_life"], row["minutes"], row["penalty"]) == box)
    edges = {"box": (BOX_GRID[0], BOX_GRID[-1]), "plus": (PLUS_HALF_LIVES, PLUS_PENALTIES)}
    at_edge = [name for name, value, limits in (
        ("box half-life", box.half_life, (edges["box"][0].half_life, edges["box"][1].half_life)),
        ("box minutes", box.minutes, (edges["box"][0].minutes, edges["box"][1].minutes)),
        ("box penalty", box.penalty, (edges["box"][0].penalty, edges["box"][1].penalty)),
        ("plus-minus half-life", plus.half_life, (PLUS_HALF_LIVES[0], PLUS_HALF_LIVES[-1])),
        ("plus-minus penalty", plus.penalty, (PLUS_PENALTIES[0], PLUS_PENALTIES[-1]))) if value in limits]
    log += rows
    log.append({"step": "at the edge of its grid", "value": None, "chosen": ", ".join(at_edge) or "none"})
    return box, plus, log


@dataclass(slots=True)
class Values:
    matrix: dict[str, np.ndarray]
    reference: Reference
    box: BoxModel
    plus: PlusMinusSettings


def all_values(data: Data, walk: Walk, games: Games, box: BoxSettings, plus: PlusMinusSettings) -> Values:
    reference = reference_values(data)
    rates, league = rates_matrix(data, rate_history(data, box.half_life), replacement_rates(data), box.minutes, walk.pace)
    model = box_model(data, games, rates, league, box)
    return Values({REFERENCE: reference.value, BOX: model.values, PLUS: plus_minus_values(data, model.values, [plus])[0]},
                  reference, model, plus)


# --- Comparisons -----------------------------------------------------------------------------------------------


def compare(dates: Sequence, first: np.ndarray, second: np.ndarray) -> dict:
    """Mean of first - second with the block interval, p and 2.8 standard errors."""
    from .recalibration_study import paired

    found = paired(dates, first, second)
    delta = first - second
    draws = block_bootstrap(dates, lambda index: float(delta[index].mean()))
    return {"games": len(delta), "new": float(first.mean()), "present": float(second.mean()), **found,
            "detectable": None if draws is None else DETECTABLE * float(draws.std())}


def family(rows: Sequence[dict]) -> None:
    for row, adjusted in zip(rows, holm([row["p"] for row in rows]), strict=True):
        row["p_holm"] = adjusted


def passes(row: Mapping, later: Mapping | None) -> bool:
    """Interval below 0 and Holm p below 0.05, and 2025-26 not above 0 once it is known."""
    first = row["ci"] is not None and row["ci"][1] < 0 and row["p_holm"] is not None and row["p_holm"] < ALPHA
    return bool(first and (later is None or later["difference"] <= 0))


def log_loss(won: np.ndarray, chance: np.ndarray) -> np.ndarray:
    return per_game_losses(won, chance)[1]


# --- A2: strength of the team that plays -----------------------------------------------------------------------


@dataclass(slots=True)
class Forms:
    """New margins and totals by (value, form); before a first fit they equal the present ensemble."""

    margin: dict[tuple[str, str], np.ndarray]
    total: dict[tuple[str, str], np.ndarray]
    slope: dict[str, dict[int, float]]  # b of the own margin model
    coefficients: list[dict]


def forms(inputs: Inputs, values: Values, information: int, seasons: Sequence[int]) -> Forms:
    games, base = inputs.games, inputs.base
    out = Forms({}, {}, {}, [])
    ready = np.isfinite(base.margin)
    for name in VALUES:
        matrix = np.nan_to_num(values.matrix[name])
        today, change = games.strength(matrix, information), games.change(matrix, information)
        for target, actual, present in (("margin", games.margin, base.margin), ("total", games.total, base.total)):
            sign = -1.0 if target == "margin" else 1.0
            x, level = change[:, 0] + sign * change[:, 1], today[:, 0] + sign * today[:, 1]
            corrected, mixed = present.copy(), present.copy()
            own, fits = own_forecasts(level, actual, games.season, seasons)
            for k in seasons:
                fit = ready & (games.season >= FIRST_FORECAST) & (games.season < k)
                now = games.season == k
                if not fit.any():
                    continue
                beta = fit_beta(x[fit], (actual - present)[fit])
                corrected[now] += beta * x[now]
                gap = (own - present)[fit]
                weight = float(np.clip(gap @ (actual - present)[fit] / (gap @ gap), 0.0, 1.0))
                mixed[now] += weight * (own - present)[now]
                out.coefficients.append({"set": SETS[information], "value": name, "target": target, "season": label(k),
                                         "beta": beta, "x_sd": float(x[fit].std()), "own_level": float(fits[k][0]),
                                         "own_slope": float(fits[k][1]), "weight": weight})
            chosen = out.margin if target == "margin" else out.total
            chosen[(name, CORRECTION)], chosen[(name, OWN)] = corrected, mixed
            if target == "margin":
                out.slope[name] = {k: float(v[1]) for k, v in fits.items()}
    return out


def chance_of(base: Forecasts, season: np.ndarray, margin: np.ndarray) -> np.ndarray:
    out = np.full(len(margin), np.nan)
    for k, calibrated in base.chance.items():
        use = (season == k) & np.isfinite(margin)
        if use.any():
            out[use] = calibrated(margin[use])
    return out


def buckets(counts: np.ndarray) -> np.ndarray:
    """Two rows per game: own 1, own 2+, opponent 1, opponent 2+."""
    own, other = counts.reshape(-1), counts[:, ::-1].reshape(-1)
    return np.column_stack([own == 1, own >= 2, other == 1, other >= 2]).astype(float)


def offsets(x: np.ndarray, residual: np.ndarray, fit: np.ndarray) -> np.ndarray:
    """Least squares with an intercept that is not used, as in production. ``fit`` marks games."""
    rows = np.repeat(fit, 2)
    return least_squares(x[rows], residual.reshape(-1)[rows])[1:]


def missing_counts(inputs: Inputs, pick: Callable[[TeamGame], Sequence[int]], typed: bool) -> np.ndarray:
    return np.asarray([[inputs.walk.team_games[(g, s)].missing(pick(inputs.walk.team_games[(g, s)]), typed)
                        for s in (0, 1)] for g in inputs.games.ids]).reshape(-1, 2)


def q1_errors(inputs: Inputs, values: Values, seasons: Sequence[int]) -> dict[str, np.ndarray]:
    """Mean absolute error of the two teams' Q1 points, with the value or with the number of missing players."""
    games = inputs.games
    residual = inputs.q1 - inputs.q1_base
    ready = np.isfinite(residual).all(axis=1)
    designs = {"count": buckets(missing_counts(inputs, lambda t: t.core, True))}
    for name in VALUES:
        change = games.change(np.nan_to_num(values.matrix[name]), 0)
        designs[name] = np.column_stack([change.reshape(-1), change[:, ::-1].reshape(-1)])
    out = {"none": np.abs(residual).mean(axis=1), **{n: np.full(len(residual), np.nan) for n in designs}}
    for name, x in designs.items():
        for k in seasons:
            fit = ready & (games.season >= FIRST_FORECAST) & (games.season < k)
            if fit.any():
                now = games.season == k
                shift = (x @ offsets(x, residual, fit)).reshape(-1, 2)
                out[name][now] = np.abs(residual - shift).mean(axis=1)[now]
    return out


def a2(inputs: Inputs, values: Values, made: Mapping[int, Forms], scored: Sequence[int]) -> dict:
    """Every comparison with the present ensemble, by period; the rule reads only the pooled decision seasons."""
    games, base = inputs.games, inputs.base
    ready, won = np.isfinite(base.margin), (games.margin > 0).astype(float)
    dates = np.asarray([f.day for f in games.fixtures], dtype=object)
    q1 = q1_errors(inputs, values, scored)
    present = log_loss(won, np.where(ready, chance_of(base, games.season, base.margin), 0.5))
    periods = {"decision": np.isin(games.season, DECISION), **{label(k): games.season == k for k in scored}}
    rows = []
    for period, mask in periods.items():
        use = ready & mask
        if not use.any():
            continue
        for information, name in enumerate(SETS):
            for value in VALUES:
                for form in FORMS:
                    margin, total = made[information].margin[(value, form)], made[information].total[(value, form)]
                    head = {"period": period, "set": name, "value": value, "form": form}
                    loss = log_loss(won[use], chance_of(base, games.season, margin)[use])
                    rows.append({**head, "measure": "log loss", **compare(list(dates[use]), loss, present[use])})
                    for measure, new, old, real in (("margin MAE", margin, base.margin, games.margin),
                                                    ("total MAE", total, base.total, games.total)):
                        rows.append({**head, "measure": measure, **compare(
                            list(dates[use]), np.abs(real - new)[use], np.abs(real - old)[use])})
        quarter = use & np.isfinite(q1["count"]) & np.isfinite(q1["none"])
        for value in VALUES:
            rows.append({"period": period, "set": SETS[0], "value": value, "form": "in Q1", "measure": "Q1 team MAE",
                         **compare(list(dates[quarter]), q1[value][quarter], q1["count"][quarter])})
        rows.append({"period": period, "set": SETS[0], "value": "count", "form": "against no flags",
                     "measure": "Q1 team MAE", **compare(list(dates[quarter]), q1["count"][quarter], q1["none"][quarter])})

    def pick(period: str, measure: str, value: str, form: str) -> dict | None:
        return next((r for r in rows if (r["period"], r["set"], r["measure"], r["value"], r["form"])
                     == (period, SETS[0], measure, value, form)), None)

    primary = [pick("decision", "log loss", v, f) for v, f in COMBINATIONS]
    secondary = [pick("decision", m, v, f) for m in ("margin MAE", "total MAE") for v, f in COMBINATIONS]
    secondary += [pick("decision", "Q1 team MAE", v, "in Q1") for v in (BOX, PLUS)]
    decided = {}
    for name, group in (("primary", primary), ("secondary", secondary)):
        family(group)
        for row in group:
            later = pick(label(HOLDOUT), row["measure"], row["value"], row["form"])
            row["family"], row["passes"] = name, passes(row, later)
        decided[name] = [f"{r['measure']}: {r['value']}, {r['form']}" for r in group if r["passes"]]
    order = sorted(primary, key=lambda r: r["new"])
    accepted = next(((r["value"], r["form"]) for r in order if r["passes"]), None)
    return {"rows": rows, "passed": decided, "accepted": accepted, "best": (order[0]["value"], order[0]["form"]),
            "suspicious": [f"A2 {r['period']}: {r['set']}, {r['value']}, {r['form']} {r['difference']:+.4f}" for r in rows
                           if r["measure"] == "log loss" and r["difference"] < SUSPICIOUS_LOSS],
            "holdout_known": HOLDOUT in scored}


# --- A3: fusion with the market --------------------------------------------------------------------------------


def logistic(x: np.ndarray, y: np.ndarray, start: np.ndarray | None = None) -> np.ndarray:
    """Unpenalised logistic regression by Newton steps; ``x`` holds its own constant."""
    theta = np.zeros(x.shape[1]) if start is None else start.copy()
    for _ in range(50):
        p = expit(x @ theta)
        step = np.linalg.solve((x * (p * (1 - p))[:, None]).T @ x, x.T @ (y - p))
        theta += step
        if np.abs(step).max() < 1e-10:
            return theta
    raise ValueError("The logistic regression did not converge")


def market_chance(inputs: Inputs, seasons: Sequence[int]) -> tuple[np.ndarray, dict]:
    """The home chance from the spread, by a curve of all earlier seasons."""
    games, curves = inputs.games, {}
    out, known = np.full(len(games.ids), np.nan), np.isfinite(inputs.spread)
    x = np.column_stack([np.ones(len(known)), np.nan_to_num(inputs.spread)])
    won = (games.margin > 0).astype(float)
    for k in seasons:
        fit, now = known & (games.season < k), known & (games.season == k)
        curves[k] = logistic(x[fit], won[fit])
        out[now] = expit(x[now] @ curves[k])
    return out, curves


def online(z: np.ndarray, won: np.ndarray, number: np.ndarray, rate: float) -> tuple[np.ndarray, np.ndarray]:
    """Online gradient descent on the log loss from (0, 1, 0), one step per date. Returns chances and weights."""
    theta, chance, path = np.array([0.0, 1.0, 0.0]), np.zeros(len(won)), np.zeros((len(won), 3))
    for d in np.unique(number):
        now = number == d
        path[now] = theta
        chance[now] = expit(z[now] @ theta)
        theta = theta + rate * (z[now].T @ (won[now] - chance[now]))
    return chance, path


def a3(inputs: Inputs, margin: np.ndarray, scored: Sequence[int], name: str) -> dict:
    games = inputs.games
    seasons = [k for k in sorted(set(games.season.tolist())) if k >= FIRST_FORECAST]
    market, curves = market_chance(inputs, seasons)
    ours = chance_of(inputs.base, games.season, margin)
    use = np.isfinite(market) & np.isfinite(ours)
    season, number = games.season[use], games.number[use]
    dates = np.asarray([f.day for f in games.fixtures], dtype=object)[use]
    won, market, ours = (games.margin > 0).astype(float)[use], market[use], ours[use]
    z = np.column_stack([np.ones(len(won)), logit(market), logit(ours)])
    fixed, weights = np.full(len(won), np.nan), []
    for k in scored:
        fit, now = season < k, season == k
        theta = logistic(z[fit], won[fit])
        fixed[now] = expit(z[now] @ theta)
        weights.append({"forecast": name, "season": label(k), "fit_games": int(fit.sum()), "a": theta[0],
                        "market": theta[1], "ours": theta[2]})
    tuning = np.isin(season, TUNING)
    speeds = []
    for rate in RATES_ONLINE:
        chance, _ = online(z, won, number, rate)
        speeds.append({"forecast": name, "rate": rate, "value": float(log_loss(won, chance)[tuning].mean())})
    best = min(speeds, key=lambda r: r["value"])
    for row in speeds:
        row["chosen"] = row is best
    adapting, path = online(z, won, number, best["rate"])
    losses = {"market": log_loss(won, market), "ours": log_loss(won, ours), "fixed": log_loss(won, np.nan_to_num(fixed, nan=0.5)),
              "adapting": log_loss(won, adapting)}
    periods = {"decision": np.isin(season, DECISION), **{label(k): season == k for k in scored}}
    rows, answers = [], []
    for period, mask in periods.items():
        if not mask.any():
            continue
        for new, old in (("fixed", "market"), ("adapting", "fixed"), ("adapting", "market"), ("ours", "market")):
            rows.append({"forecast": name, "period": period, "comparison": f"{new} minus {old}",
                         **compare(list(dates[mask]), losses[new][mask], losses[old][mask])})
        for free in (True, False):  # Beside the market with its own weight, and with that weight held at 1.
            theta, ci = _weights(dates[mask], z[mask], won[mask], free)
            answers.append({"forecast": name, "period": period, "market_weight_free": free, "games": int(mask.sum()),
                            "market": theta[1], "market_ci": ci[1], "ours": theta[2], "ours_ci": ci[2]})
    found = {"weights": weights, "speeds": speeds, "comparisons": rows, "answer_1": answers,
             "gaps": gap_table(name, periods, dates, won, market, ours),
             "path": [{"forecast": name, "season": label(k), "first_market": path[season == k][0, 1],
                       "first_ours": path[season == k][0, 2], "last_market": path[season == k][-1, 1],
                       "last_ours": path[season == k][-1, 2]} for k in seasons if (season == k).any()]}
    for comparison in ("fixed minus market", "adapting minus fixed"):
        main = next(r for r in rows if r["period"] == "decision" and r["comparison"] == comparison)
        later = next((r for r in rows if r["period"] == label(HOLDOUT) and r["comparison"] == comparison), None)
        main["p_holm"] = main["p"]  # One comparison.
        main["passes"] = passes(main, later)
        found[comparison] = main["passes"]
    found["suspicious"] = [f"A3 {r['period']}: {name}, {r['comparison']} {r['difference']:+.4f}" for r in rows
                           if r["comparison"] != "ours minus market" and r["difference"] < SUSPICIOUS_LOSS]
    found["at_edge"] = best["rate"] in (RATES_ONLINE[0], RATES_ONLINE[-1])
    return found


def _weights(dates, z: np.ndarray, won: np.ndarray, free: bool) -> tuple[np.ndarray, list]:
    if free:
        theta = logistic(z, won)
        draws = np.asarray([logistic(z[i], won[i], theta) for i in _resamples(list(dates))])
    else:
        theta = _held(z, won)
        draws = np.asarray([_held(z[i], won[i]) for i in _resamples(list(dates))])
    return theta, [interval(draws[:, j]) for j in range(3)]


def _held(z: np.ndarray, won: np.ndarray) -> np.ndarray:
    """a and c with the logit of the market as an offset of weight 1."""
    x, theta = z[:, [0, 2]], np.zeros(2)
    for _ in range(50):
        p = expit(z[:, 1] + x @ theta)
        step = np.linalg.solve((x * (p * (1 - p))[:, None]).T @ x, x.T @ (won - p))
        theta += step
        if np.abs(step).max() < 1e-10:
            break
    return np.array([theta[0], 1.0, theta[1]])


def _resamples(dates: Sequence, trials: int = 2000) -> list[np.ndarray]:
    """The block draws of ``market_history_metrics.block_bootstrap``."""
    groups = blocks(dates)
    draws = np.random.default_rng(2027).integers(len(groups), size=(trials, len(groups)))
    return [np.concatenate([groups[i] for i in draw]) for draw in draws]


def gap_table(name: str, periods: Mapping[str, np.ndarray], dates, won, market, ours) -> list[dict]:
    """For the side we like more than the market: our chance, the market's and the real share."""
    gap = ours - market
    home = gap > 0
    size, real = np.abs(gap), np.where(home, won, 1 - won)
    mine, theirs = np.where(home, ours, 1 - ours), np.where(home, market, 1 - market)
    bands = [(f"{100 * g:.0f} or more", size >= g) for g in GAPS]
    bands += [("5 to 10", (size >= 0.05) & (size < 0.10)), ("10 to 15", (size >= 0.10) & (size < 0.15))]
    rows = []
    for period, mask in periods.items():
        for band, inside in bands:
            use = mask & inside
            if not use.any():
                continue
            draws = block_bootstrap(list(dates[use]), lambda i, r=real[use]: float(r[i].mean()))
            share = float(real[use].mean())
            rows.append({"forecast": name, "period": period, "gap": band, "games": int(use.sum()),
                         "our_chance": float(mine[use].mean()), "market_chance": float(theirs[use].mean()),
                         "real_share": share, "real_ci": interval(draws),
                         "closer": "ours" if abs(share - mine[use].mean()) < abs(share - theirs[use].mean()) else "market"})
    return rows


# --- A4: the first game without a star -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Absence:
    season: int
    day: object
    game: int  # position in Games
    side: int
    missed: int  # 1 for the first game without him
    covered: float  # 1 when the opponent covered, 0.5 for a push


def best_player(item: TeamGame, values: Values, name: str) -> int | None:
    """Position in the pool of the highest value times expected minutes with 15 appearances this season."""
    d = item.fixture.number
    if name == REFERENCE or item.fixture.season == STAR_SEASONS[0]:
        worth = values.reference.impact[d, item.pool] * item.expected_8a
    else:
        worth = values.matrix[name][d, item.pool] * item.minutes
    worth = np.where(item.appearances >= SEASON_APPEARANCES, worth, -np.inf)
    return int(np.argmax(worth)) if len(worth) and np.isfinite(worth).any() else None


def absences(inputs: Inputs, values: Values, name: str) -> list[Absence]:
    games, found = inputs.games, []
    position = {g: i for i, g in enumerate(games.ids)}
    schedule: dict[tuple[int, str], list] = defaultdict(list)
    for f in inputs.data.fixtures:
        for team in (f.home, f.away):
            if team in f.boxes:
                schedule[(f.season, team)].append(f)

    def opponent_ready(item: TeamGame) -> bool:
        other = inputs.walk.team_games.get((item.fixture.game_id, 1 - item.side))
        best = None if other is None else best_player(other, values, name)
        return best is not None and bool(other.appeared[best])

    def record(item: TeamGame, missed: int) -> None:
        i = position.get(item.fixture.game_id)
        if i is None or not np.isfinite(inputs.spread[i]) or not opponent_ready(item):
            return
        edge = (games.margin[i] - inputs.spread[i]) * (1 if item.side == 1 else -1)
        found.append(Absence(item.fixture.season, item.fixture.day, i, item.side, missed,
                             0.5 if edge == 0 else float(edge > 0)))

    for (_season, team), played in schedule.items():
        away: dict[int, int] = {}  # Stars whose absence is open, with the games they missed.
        for f in played:
            item = inputs.walk.team_games.get((f.game_id, 0 if team == f.home else 1)) if f.target else None
            here = set(f.boxes[team].players.tolist())
            for star in list(away):  # Back, or his latest appearance was for another team.
                if star in here or (item is not None and star not in item.pool):
                    del away[star]
                else:
                    away[star] += 1
                    if item is not None:
                        record(item, away[star])
            if item is None:
                continue
            best = best_player(item, values, name)
            if best is not None and item.in_previous[best] and not item.appeared[best]:
                away[int(item.pool[best])] = 1
                record(item, 1)
    return found


def cover_row(rows: Sequence[Absence], period: str, group: str) -> dict:
    """The share of covers without pushes, one-sided against 50%, with the variance clustered by date."""
    used = [r for r in rows if r.covered != 0.5]
    out = {"period": period, "games_missed": group, "events": len(rows), "pushes": len(rows) - len(used)}
    if len(used) < 2:
        return out
    y = np.asarray([r.covered for r in used])
    _, cluster = np.unique([r.day.toordinal() for r in used], return_inverse=True)
    share, dates = float(y.mean()), int(cluster.max()) + 1
    sums = np.bincount(cluster, weights=y - share)
    error = math.sqrt(float(sums @ sums) * dates / max(1, dates - 1)) / len(y)
    z = (share - 0.5) / error if error > 0 else math.nan
    return out | {"covers": int(y.sum()), "share": share, "error": error, "z": z, "p_one_sided": float(norm.sf(z)),
                  "ci": [share - 1.96 * error, share + 1.96 * error],
                  "passes_5_percent": bool(norm.sf(z) < ALPHA)}


def a4(inputs: Inputs, values: Values, name: str, reveal: bool) -> list[dict]:
    """The one test. Without ``reveal`` only the number of events is given."""
    rows = [r for r in absences(inputs, values, name) if r.season in STAR_SEASONS]
    first = [r for r in rows if r.missed == 1]
    if not reveal:
        return [{"value": name, "period": label(k), "games_missed": "1", "events": sum(r.season == k for r in first)}
                for k in STAR_SEASONS if k <= DECISION[-1]]
    out = [cover_row(first, "all seasons", "1")]
    out += [cover_row([r for r in first if r.season == k], label(k), "1") for k in STAR_SEASONS]
    for group, low, high in (("2", 2, 2), ("3 to 5", 3, 5), ("6 or later", 6, 999)):
        out.append(cover_row([r for r in rows if low <= r.missed <= high], "all seasons", group))
    for row in out:
        row |= {"value": name, **{f"needed_at_{o}": 1 / o for o in ODDS}}
    return out


# --- A5: tiers -------------------------------------------------------------------------------------------------


def losses(item: TeamGame, values: np.ndarray, slope: float, pace: float) -> tuple[np.ndarray, np.ndarray]:
    """Points of margin lost without each of the eight, and without each pair of the core five."""
    strength = item.lineups[FULL:] @ np.nan_to_num(values[item.fixture.number, item.pool]) * slope * pace / 100.0
    lost = strength[0] - strength[1:]
    return lost[:len(item.eight)], lost[len(item.eight):]


def tier(lost: float) -> int:
    """1 to 3, or 4 for none."""
    return next((i for i, limit in enumerate(TIERS, start=1) if lost >= limit), 4)


def even_chance_lost(calibrated: Callable[[np.ndarray], np.ndarray], lost: float) -> float:
    """The mean over expected margins from -5 to 5, because a stored calibration can be a step function."""
    return float(np.mean(calibrated(EVEN) - calibrated(EVEN - lost)))


def a5(inputs: Inputs, values: Values, name: str, slope: Mapping[int, float], seasons: Sequence[int]) -> dict:
    games, base = inputs.games, inputs.base
    matrix = values.matrix[name]
    found: dict[int, list[tuple[TeamGame, np.ndarray, np.ndarray, int]]] = defaultdict(list)
    for i, g in enumerate(games.ids):
        k = int(games.season[i])
        if k in seasons:
            for side in (0, 1):
                item = inputs.walk.team_games[(g, side)]
                found[k].append((item, *losses(item, matrix, slope[k], inputs.walk.pace[item.fixture.number]), i))
    counts, stars, calm, errors = [], [], [], {
        "one tier 1": [], "one tier 1, no other core player": [], "two lower core": []}
    for k, items in found.items():
        core = np.concatenate([lost[:CORE_SIZE] for _, lost, _, _ in items])
        typical = float(np.median(core))
        tiers = np.concatenate([[tier(v) for v in lost] for _, lost, _, _ in items])
        before: dict[tuple[str, int], int] = {}
        changed = seen = 0
        for item, lost, pairs, i in items:
            own = [tier(v) for v in lost]
            for q, t in zip(item.eight, own, strict=True):
                key = (item.team, int(item.pool[q]))
                if key in before:
                    seen += 1
                    changed += before[key] != t
                before[key] = t
            for q in [j for j, t in enumerate(own) if t == 1]:
                rivals = [p for (a, b), p in zip(item.pairs, pairs, strict=True) if q not in (a, b)
                          and own[a] != 1 and own[b] != 1]
                stars.append((k, item.fixture.day, lost[q], float(np.mean(np.asarray(rivals) < lost[q])) if rivals else np.nan,
                              float(lost[q] > 2 * typical)))
            gone = [j for j, q in enumerate(item.eight) if item.out[q] and item.recent_share[q] >= 0.5]
            top, lower = [j for j in gone if own[j] == 1], [j for j in gone if own[j] != 1 and j < CORE_SIZE]
            sign = 1 if item.side == 0 else -1
            if np.isfinite(base.margin[i]):
                error = sign * (games.margin[i] - base.margin[i])
                if len(top) == 1:
                    for case in ("one tier 1", *(() if lower else ("one tier 1, no other core player",))):
                        errors[case].append((k, item.fixture.day, error, lost[top[0]]))
                elif len(lower) == 2 and not top:
                    pair = item.pairs.index((lower[0], lower[1]))
                    errors["two lower core"].append((k, item.fixture.day, error, pairs[pair]))
        counts.append({"value": name, "season": label(k), "team_games": len(items), "median_core_loss": typical,
                       **{f"tier_{t}_per_team": float((tiers == t).sum() / len(items)) for t in (1, 2, 3, 4)},
                       "tier_changes_from_game_to_game": changed / seen if seen else None,
                       "chance_lost_at": {str(v): even_chance_lost(base.chance[k], v) for v in (*TIERS, 5.0, 7.0)}})
    answers = []
    for period, chosen in (("all", list(found)), *((label(k), [k]) for k in found)):
        rows = [s for s in stars if s[0] in chosen]
        if rows:
            days = [r[1] for r in rows]
            pairs_won, twice = np.asarray([r[3] for r in rows]), np.asarray([r[4] for r in rows])
            some = np.isfinite(pairs_won)
            answers.append({
                "value": name, "period": period, "tier_1_team_games": len(rows), "mean_loss": float(np.mean([r[2] for r in rows])),
                "share_of_own_pairs_worth_less": float(pairs_won[some].mean()) if some.any() else None,
                "share_ci": interval(block_bootstrap([d for d, s in zip(days, some, strict=True) if s],
                                                     lambda i, v=pairs_won[some]: float(v[i].mean()))) if some.any() else None,
                "above_twice_a_median_starter": float(twice.mean()),
                "twice_ci": interval(block_bootstrap(days, lambda i, v=twice: float(v[i].mean())))})
    real = []
    for case, rows in errors.items():
        if rows:
            days, e = [r[1] for r in rows], np.asarray([r[2] for r in rows])
            real.append({"value": name, "case": case, "team_games": len(rows), "mean_error_of_ensemble": float(e.mean()),
                         "ci": interval(block_bootstrap(days, lambda i, v=e: float(v[i].mean()))),
                         "loss_by_value": float(np.mean([r[3] for r in rows]))})
    return {"counts": counts, "answers": answers, "real": real, "calm": calm}


# --- A6: who counts as a core player ---------------------------------------------------------------------------


def a6(inputs: Inputs, scored: Sequence[int]) -> dict:
    games = inputs.games
    residual = inputs.q1 - inputs.q1_base
    ready = np.isfinite(residual).all(axis=1)
    fit = ready & np.isin(games.season, TUNING)
    dates = np.asarray([f.day for f in games.fixtures], dtype=object)
    counts = {"present": missing_counts(inputs, lambda t: t.core, False),
              "alternative": missing_counts(inputs, lambda t: t.alternative, False)}
    left, coefficients = {"no flags": residual}, []
    for name, missing in counts.items():
        x = buckets(missing)
        found = offsets(x, residual, fit)
        left[name] = residual - (x @ found).reshape(-1, 2)
        coefficients.append({"list": name, "fit_games": int(fit.sum()),
                             **dict(zip(("own_1", "own_2plus", "opponent_1", "opponent_2plus"), found.tolist(), strict=True))})
    measures = {"Q1 total MAE": lambda e: np.abs(e.sum(axis=1)), "Q1 team MAE": lambda e: np.abs(e).mean(axis=1)}
    flags = {name: np.minimum(c, 2) for name, c in counts.items()}
    differ = (flags["present"] != flags["alternative"]).any(axis=1)
    rows = []
    for period, mask in {"decision": np.isin(games.season, DECISION), **{label(k): games.season == k for k in scored}}.items():
        for measure, error in measures.items():
            for group, inside in (("all games", ready & mask), ("flags differ", ready & mask & differ)):
                if inside.sum() < 2:
                    continue
                for new, old in (("alternative", "present"), ("present", "no flags"), ("alternative", "no flags")):
                    rows.append({"period": period, "measure": measure, "group": group, "comparison": f"{new} minus {old}",
                                 **compare(list(dates[inside]), error(left[new])[inside], error(left[old])[inside])})

    def pick(period: str, measure: str) -> dict | None:
        return next((r for r in rows if (r["period"], r["measure"], r["group"], r["comparison"])
                     == (period, measure, "all games", "alternative minus present")), None)

    main = [pick("decision", m) for m in measures]
    family(main)
    for row in main:
        row["passes"] = passes(row, pick(label(HOLDOUT), row["measure"]))
    better = any(r["passes"] for r in main) and all(
        r["difference"] <= 0 and (pick(label(HOLDOUT), r["measure"]) or r)["difference"] <= 0 for r in main)
    lists = []
    for k in [*TUNING, *scored]:
        items = [inputs.walk.team_games[(g, s)] for g, y in zip(games.ids, games.season, strict=True) if y == k for s in (0, 1)]
        apart = np.asarray([len(set(t.core) - set(t.alternative)) for t in items])
        old = {}
        for name, take in (("present", lambda t: t.core), ("alternative", lambda t: t.alternative)):
            gone = [(t, p) for t in items for p in take(t) if not t.appeared[p]]
            long = sum(len(t.recent) >= 5 and not any(t.pool[p] in b.players for b in t.recent[-5:]) for t, p in gone)
            old |= {f"{name}_missing": len(gone), f"{name}_missing_5_or_more": long}
        lists.append({"season": label(k), "team_games": len(items), "lists_differ": float((apart > 0).mean()),
                      "mean_players_apart": float(apart.mean()), "flags_differ_share_of_games":
                          float(differ[games.season == k].mean()), **old})
    return {"rows": rows, "coefficients": coefficients, "lists": lists, "recommended": bool(better),
            "suspicious": [r["measure"] for r in main if r["difference"] < SUSPICIOUS_Q1]}


# --- A1: are the values sensible? ------------------------------------------------------------------------------


def weighted_correlation(x: np.ndarray, y: np.ndarray, w: np.ndarray) -> float:
    x, y = x - np.average(x, weights=w), y - np.average(y, weights=w)
    return float((w * x * y).sum() / math.sqrt((w * x * x).sum() * (w * y * y).sum()))


def _with_players(players: np.ndarray, x: np.ndarray, y: np.ndarray, w: np.ndarray) -> dict:
    """Correlation and slope, with an interval that resamples whole players."""
    names, code = np.unique(players, return_inverse=True)
    draws = np.random.default_rng(2027).integers(len(names), size=(1000, len(names)))
    found = [weighted_correlation(x, y, w * np.bincount(d, minlength=len(names))[code]) for d in draws]
    centred = x - np.average(x, weights=w)
    return {"rows": len(x), "players": len(names), "correlation": weighted_correlation(x, y, w),
            "ci": interval(np.asarray(found)), "slope": float((w * centred * y).sum() / (w * centred ** 2).sum())}


def a1(data: Data, values: Values, seasons: Sequence[int]) -> dict:
    replacement = replacement_rates(data)
    extremes, halves, months = [], defaultdict(list), defaultdict(list)
    for k in [s for s in sorted(set(data.seasons.tolist())) if s >= FIRST_OWN]:
        fixtures = [f for f in data.fixtures if f.season == k and f.boxes]
        minutes = np.zeros(len(data.athletes))
        for f in fixtures:
            for b in f.boxes.values():
                minutes[b.players] += b.minutes
        last = fixtures[-1].number
        regular = np.flatnonzero(minutes >= 1000)
        for name in VALUES:
            order = regular[np.argsort(-values.matrix[name][last, regular], kind="stable")]
            for side, chosen in (("best", order[:20]), ("worst", order[::-1][:20])):
                extremes += [{"season": label(k), "value": name, "side": side, "place": i, "player": data.names[p],
                              "points_per_100": float(values.matrix[name][last, p]), "minutes": float(minutes[p])}
                             for i, p in enumerate(chosen, start=1)]
        if k not in seasons:
            continue
        mean = float(values.reference.mean[fixtures[0].number])
        regular_games = [f for f in fixtures if f.target]
        middle = regular_games[len(regular_games) // 2].day
        first, second = [f for f in regular_games if f.day < middle], [f for f in regular_games if f.day >= middle]

        def alone(chosen, k=k, mean=mean):
            return isolated_values(data, chosen, chosen[-1].day, values.box, values.plus, replacement[k], mean)

        (one, m1), (two, m2) = alone(first), alone(second)
        both = np.flatnonzero((m1 >= 250) & (m2 >= 250))
        for name in VALUES:
            halves[name].append((both, one[name][both], two[name][both], np.minimum(m1, m2)[both]))
        by_month = defaultdict(list)
        for f in regular_games:
            by_month[(f.day.year, f.day.month)].append(f)
        for month, chosen in by_month.items():
            if month == min(by_month):
                continue
            here, played = alone(chosen)
            some = np.flatnonzero(played >= 150)
            for known in VALUES:
                for later in VALUES:
                    months[(known, later)].append((some, values.matrix[known][chosen[0].number, some], here[later][some],
                                                   played[some]))
    join = lambda parts: [np.concatenate([p[i] for p in parts]) for i in range(4)]  # noqa: E731
    return {"extremes": extremes, "halves": [{"value": n, **_with_players(*join(p))} for n, p in halves.items()],
            "months": [{"known": a, "month_alone": b, **_with_players(*join(p))} for (a, b), p in months.items()]}


# --- Stages ----------------------------------------------------------------------------------------------------


def code_hash(folder: Path | None = None) -> str:
    folder, digest = folder or Path(__file__).resolve().parent, hashlib.sha256()
    for name in CODE_FILES:
        digest.update((folder / name).read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()


def available_without_minutes(inputs: Inputs) -> list[dict]:
    """How often a player of the eight had no minutes but does not count as Out."""
    rows = []
    for k in sorted(set(inputs.games.season.tolist())):
        items = [inputs.walk.team_games[(g, s)] for g, y in zip(inputs.games.ids, inputs.games.season, strict=True)
                 if y == k for s in (0, 1)]
        idle = [int((~t.appeared[t.eight]).sum()) for t in items]
        out = [int(t.out[t.eight].sum()) for t in items]
        rows.append({"season": label(k), "team_games": len(items), "without_minutes_per_team": float(np.mean(idle)),
                     "out_per_team": float(np.mean(out)), "available_without_minutes_per_team": float(np.mean(idle) - np.mean(out)),
                     "players_outside_the_pool_per_team": float(np.mean([t.outside for t in items]))})
    return rows


def analyse(inputs: Inputs, values: Values, scored: Sequence[int], *, reveal: bool, tell: Callable = print) -> dict:
    """Every table of the study. ``scored`` ends with 2025-26 only in the final stage."""
    every = [k for k in sorted(set(inputs.games.season.tolist())) if k >= FIRST_FORECAST]
    made = {i: forms(inputs, values, i, every) for i in range(len(SETS))}
    tell("A2")
    two = a2(inputs, values, made, scored)
    accepted, name = two["accepted"], REFERENCE if two["accepted"] is None else two["accepted"][0]
    tell(f"Accepted so far: {accepted}; lowest log loss: {two['best']}")
    three = [a3(inputs, inputs.base.margin if accepted is None else made[0].margin[accepted], scored,
                "present ensemble" if accepted is None else " / ".join(accepted))]
    if accepted is None:
        three.append(a3(inputs, made[0].margin[two["best"]], scored, " / ".join(two["best"]) + " (not accepted)"))
    tell("A3")
    five = [a5(inputs, values, n, made[0].slope[n], [k for k in scored if k in (*DECISION, HOLDOUT)])
            for n in dict.fromkeys([name, PLUS])]
    tell("A5")
    six = a6(inputs, [k for k in scored if k not in TUNING])
    one = a1(inputs.data, values, DECISION)
    tell("A6 and A1")
    return {"a1": one, "a2": two, "coefficients": [c for f in made.values() for c in f.coefficients], "a3": three,
            "a4": a4(inputs, values, name, reveal), "a5": five, "a6": six, "used": name, "available": available_without_minutes(inputs),
            "forms": made}


def tables_of(found: Mapping, log: Sequence[dict]) -> dict[str, list]:
    three, five = found["a3"], found["a5"]
    return {"tuning": log, "extremes": found["a1"]["extremes"], "halves": found["a1"]["halves"],
            "months": found["a1"]["months"], "strength": found["a2"]["rows"], "coefficients": found["coefficients"],
            "available": found["available"], "stars": found["a4"], "core_errors": found["a6"]["rows"],
            "core_offsets": found["a6"]["coefficients"], "core_lists": found["a6"]["lists"],
            **{f"fusion_{k}": [r for t in three for r in t[k]] for k in ("weights", "speeds", "comparisons", "answer_1", "gaps",
                                                                         "path")},
            **{f"tiers_{k}": [{**r, "accepted": found["a2"]["accepted"] is not None and r["value"] == found["used"]}
                              for t in five for r in t[k]] for k in ("counts", "answers", "real")}}


def decisions_of(found: Mapping) -> dict:
    two, six = found["a2"], found["a6"]
    return {"primary_passed": two["passed"]["primary"], "secondary_passed": two["passed"]["secondary"],
            "accepted": two["accepted"], "lowest_log_loss": two["best"],
            "fusion": {t["weights"][0]["forecast"]: {
                "decides": i == 0, **{k: t[k] for k in ("fixed minus market", "adapting minus fixed")},
                "adapting_minus_market": next(r["difference"] for r in t["comparisons"] if (r["period"], r["comparison"])
                                              == ("decision", "adapting minus market")),
                "speed_at_the_edge_of_its_grid": t["at_edge"]} for i, t in enumerate(found["a3"])},
            "core_alternative_recommended": six["recommended"], "suspicious": [*two["suspicious"], *(x for t in found["a3"] for x in t["suspicious"]), *six["suspicious"]],
            "holdout_known": two["holdout_known"]}


def frozen_scores(two: Mapping) -> dict[str, float]:
    """Every A2 comparison of the decision seasons."""
    return {" | ".join((r["period"], r["set"], r["value"], r["form"], r["measure"])): r["difference"]
            for r in two["rows"] if r["period"] in ("decision", *map(label, DECISION))}


def same_scores(first: Mapping[str, float], second: Mapping[str, float]) -> bool:
    return first.keys() == second.keys() and all(abs(first[k] - second[k]) <= SCORE_TOLERANCE for k in first)


def margin_hashes(margins: Path) -> dict[str, str]:
    """The files of the season-ahead forecasts. 2025-26 is hashed and not read."""
    return {f"G_{k}.json": hashlib.sha256((margins / f"G_{k}.json").read_bytes()).hexdigest()
            for k in range(FIRST_FORECAST, HOLDOUT + 1)}


def write_output(output: Path, tables: Mapping[str, list], summary: Mapping) -> None:
    from .recalibration_study import _csv
    from .v31_experiment import _new_directory, _write_json

    with _new_directory(output) as pending:
        for name, rows in tables.items():
            if rows:
                keys = list(dict.fromkeys(k for row in rows for k in row))
                _csv(pending / f"{name}.csv", [{k: row.get(k) for k in keys} for row in rows])
        _write_json(pending / "summary.json", summary)


def gather(data_dir: Path, margins: Path, last: int, cache: Path | None, tell: Callable) -> tuple[Inputs, dict]:
    """The inputs up to a season, kept in the cache of this worktree by the code and the sources."""
    import pickle

    from .player_props_data import snapshot_hashes
    from .player_value_data import load, walk, with_next_day

    sources = json.dumps(snapshot_hashes(data_dir, last), sort_keys=True).encode()
    folder = Path(__file__).resolve().parent
    code = b"".join((folder / n).read_bytes().replace(b"\r\n", b"\n") for n in WALK_FILES)
    path = None if cache is None else cache / f"walk_{last}_{hashlib.sha256(sources + code).hexdigest()[:16]}.pkl"
    if path is not None and path.is_file():
        with path.open("rb") as stream:
            data, history, coverage, walked, q1, shares = pickle.load(stream)
    else:
        data, history, coverage = load(data_dir, last, tell)
        if last > HOLDOUT:
            data = with_next_day(data)
        walked = walk(data)
        q1, shares = read_q1(data_dir, history)
        if path is not None:
            cache.mkdir(parents=True, exist_ok=True)
            with path.open("wb") as stream:
                pickle.dump((data, history, coverage, walked, q1, shares), stream, protocol=5)
    for season, row in coverage.items():
        share = row["target_team_games_with_box"] / (2 * row["target_games"])
        if FIRST_FORECAST <= season <= HOLDOUT and share < COVERAGE_MIN:
            raise ValueError(f"{season} has valid boxes for only {share:.1%} of its team-games")
    scores = {g.game_id: (g.home_score, g.away_score) for g in history}
    seasons = [k for k in range(FIRST_FORECAST, min(last, HOLDOUT) + 1)]
    points, chance = read_forecasts(margins, seasons, scores)
    spreads = read_spreads(data_dir, history, min(last, HOLDOUT))
    tell(f"Inputs to {last} ready")
    return assemble_inputs(data, walked, points, chance, spreads, q1, shares), coverage


def develop(data_dir: Path, margins: Path, output: Path, cache: Path | None, workers: int, tell: Callable) -> dict:
    from .player_props_data import snapshot_hashes
    from .recalibration_study import provenance

    inputs, coverage = gather(data_dir, margins, DECISION[-1], cache, tell)
    box, plus, log = tune(inputs.data, inputs.walk, inputs.games, workers)
    tell(f"Tuned: {box}, {plus}")
    values = all_values(inputs.data, inputs.walk, inputs.games, box, plus)
    found = analyse(inputs, values, [TUNING[-1], *DECISION], reveal=False, tell=tell)
    decisions = decisions_of(found)
    freeze = {"code_sha256": code_hash(), "development_scores": frozen_scores(found["a2"]),
              "box": [box.half_life, box.minutes, box.penalty], "plus": [plus.half_life, plus.penalty],
              "margins_sha256": margin_hashes(margins), "boxes_sha256": snapshot_hashes(data_dir, HOLDOUT),
              "decisions_before_2025_26": decisions}
    summary = {"stage": "develop", "finished_utc": datetime.now(UTC).isoformat(), "provenance": provenance(__file__),
               "decisions": decisions, "gammas": {str(k): v.tolist() for k, v in inputs.walk.gammas.items()},
               "box_weights": {str(k): v.tolist() for k, v in values.box.weights.items()},
               "coverage": coverage, "games": len(inputs.games.ids)}
    write_output(output, tables_of(found, log), summary)
    (output / "freeze.json").write_text(json.dumps(freeze, indent=2), encoding="utf-8")
    tell("Decisions: " + json.dumps(decisions))
    return freeze


def final(data_dir: Path, margins: Path, output: Path, freeze_path: Path, cache: Path | None, tell: Callable) -> dict:
    from .player_props_data import snapshot_hashes
    from .player_props_study import MARKER, claim_holdout
    from .recalibration_study import provenance

    freeze = json.loads(freeze_path.read_text(encoding="utf-8"))
    if freeze["code_sha256"] != code_hash():
        raise ValueError("The code differs from the frozen one")
    guard = cache or freeze_path.parent
    if any((folder / MARKER).exists() and json.loads((folder / MARKER).read_text(encoding="utf-8"))["status"] != "started"
           for folder in (freeze_path.parent, guard)):
        raise ValueError("2025-26 has already been scored")
    if freeze["margins_sha256"] != margin_hashes(margins) or freeze["boxes_sha256"] != snapshot_hashes(data_dir, HOLDOUT):
        raise ValueError("The forecasts or the boxes differ from the frozen ones")
    inputs, coverage = gather(data_dir, margins, CURRENT, cache, tell)
    box, plus = BoxSettings(*freeze["box"]), PlusMinusSettings(*freeze["plus"])
    values = all_values(inputs.data, inputs.walk, inputs.games, box, plus)
    every = [k for k in sorted(set(inputs.games.season.tolist())) if k >= FIRST_FORECAST]
    again = a2(inputs, values, {i: forms(inputs, values, i, every) for i in range(len(SETS))}, [TUNING[-1], *DECISION])
    if not same_scores(frozen_scores(again), freeze["development_scores"]):
        raise ValueError("The decision seasons no longer give the frozen scores; 2025-26 was not scored")
    tell("The decision seasons give the frozen scores")
    markers = claim_holdout(freeze_path, guard, output)
    found = analyse(inputs, values, [TUNING[-1], *DECISION, HOLDOUT], reveal=True, tell=tell)
    decisions = decisions_of(found)
    name = REFERENCE if decisions["accepted"] is None else decisions["accepted"][0]
    tables = tables_of(found, []) | {
        "journal": journal_report(data_dir, inputs, values, found["forms"]),
        "present": [r for n in dict.fromkeys([name, PLUS]) for r in present_list(inputs, values, n, found["forms"][0].slope[n])]}
    summary = {"stage": "final", "finished_utc": datetime.now(UTC).isoformat(), "provenance": provenance(__file__),
               "decisions": decisions, "coverage": coverage, "games": len(inputs.games.ids),
               "box_weights": {str(k): v.tolist() for k, v in values.box.weights.items()}}
    write_output(output, tables, summary)
    for marker in markers:
        marker.write_text(json.dumps(json.loads(marker.read_text(encoding="utf-8")) | {"status": "finished"}), encoding="utf-8")
    tell("Decisions: " + json.dumps(decisions))
    return decisions


def journal_report(data_dir: Path, inputs: Inputs, values: Values, made: Mapping[int, Forms]) -> list[dict]:
    """2026-27, a report: the forecasts issued before tipoff, with coefficients of 2020-21 to 2025-26."""
    from .matchups_study import read_journal_margins

    games, played = inputs.games, {f.game_id: f for f in inputs.data.fixtures}

    class _Game:  # The three fields read_journal_margins looks at.
        def __init__(self, f):
            self.season_end_year, self.game_date, self.home_score, self.away_score = f.season, f.day, f.home_score, f.away_score
            self.stage, self.neutral_site = "regular" if f.target else "other", f.neutral

    issued = {r["game_id"]: r["margin"] for r in read_journal_margins(data_dir, {g: _Game(f) for g, f in played.items()})}
    use = np.asarray([y == CURRENT and g in issued for g, y in zip(games.ids, games.season, strict=True)])
    if not use.any():
        return [{"games": 0}]
    margin = np.asarray([issued.get(g, np.nan) for g in games.ids])
    dates = [f.day for f, u in zip(games.fixtures, use, strict=True) if u]
    won, chance = (games.margin > 0).astype(float)[use], inputs.base.chance[HOLDOUT]
    rows = []
    for information, name in enumerate(SETS):
        for value in VALUES:
            matrix = np.nan_to_num(values.matrix[value])
            change, today = games.change(matrix, information), games.strength(matrix, information)
            c = next(r for r in made[information].coefficients if (r["value"], r["target"], r["season"])
                     == (value, "margin", label(CURRENT)))
            own = c["own_level"] + c["own_slope"] * (today[:, 0] - today[:, 1])
            for form, new in ((CORRECTION, margin + c["beta"] * (change[:, 0] - change[:, 1])),
                              (OWN, margin + c["weight"] * (own - margin))):
                loss = compare(dates, log_loss(won, chance(new[use])), log_loss(won, chance(margin[use])))
                error = compare(dates, np.abs(games.margin - new)[use], np.abs(games.margin - margin)[use])
                rows.append({"set": name, "value": value, "form": form, "games": int(use.sum()),
                             "log_loss_difference": loss["difference"], "log_loss_ci": loss["ci"], "present_log_loss": loss["present"],
                             "margin_mae_difference": error["difference"], "margin_mae_ci": error["ci"]})
    return rows


def present_list(inputs: Inputs, values: Values, name: str, slope: Mapping[int, float], count: int = 40) -> list[dict]:
    """The players whose absence costs most on the day after the last game of the copy."""
    rows = []
    for (g, _), item in inputs.walk.team_games.items():
        if g not in inputs.data.ahead:
            continue
        lost, _ = losses(item, values.matrix[name], slope[item.fixture.season], inputs.walk.pace[item.fixture.number])
        for j, q in enumerate(item.eight):
            p = int(item.pool[q])
            rows.append({"value": name, "player": inputs.data.names[p], "team": item.team, "tier": tier(lost[j]),
                         "points_lost": float(lost[j]), "chance_lost": even_chance_lost(inputs.base.chance[HOLDOUT], float(lost[j])),
                         "points_per_100": float(values.matrix[name][item.fixture.number, p]),
                         "expected_minutes": float(item.minutes[q]), "mean_of_last_ten": float(item.expected[q]),
                         "core_five": j < CORE_SIZE, "in_last_game": bool(item.in_previous[q])})
    rows = sorted(rows, key=lambda r: -r["points_lost"])[:count]
    return [{"place": i, **r} for i, r in enumerate(rows, start=1)]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("stage", choices=("develop", "final"))
    for name in ("--data-dir", "--margins", "--output"):
        parser.add_argument(name, type=Path, required=True)
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--freeze", type=Path)
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args(argv)
    data_dir, output = args.data_dir.resolve(), args.output.resolve()
    if output.is_relative_to(data_dir) or (args.cache is not None and args.cache.resolve().is_relative_to(data_dir)):
        raise ValueError("Outputs and the cache must lie outside the data directory")
    if output.exists():
        raise ValueError(f"{output} already exists")
    started = datetime.now(UTC)

    def tell(text: str) -> None:
        print(f"{(datetime.now(UTC) - started).total_seconds():6.1f} s  {text}", flush=True)

    if args.stage == "develop":
        develop(data_dir, args.margins, output, args.cache, args.workers, tell)
    else:
        if args.freeze is None:
            raise ValueError("The final stage needs --freeze")
        final(data_dir, args.margins, output, args.freeze, args.cache, tell)
    return 0


if __name__ == "__main__":
    sys.exit(main())
