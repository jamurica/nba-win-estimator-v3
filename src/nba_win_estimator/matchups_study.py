"""Stage 20: defence by position, the player forecast to show, and blowouts. Research only.

``develop`` tunes on 2019-20 to 2021-22, applies the rules of docs/MATCHUPS_PROTOCOL.md on 2022-23 to 2024-25 and
writes ``freeze.json``. It drops every later game. ``holdout`` scores 2025-26 once with exactly that freeze and code and
adds 2026-27 as a report. There are no player lines here, and no result is a betting edge.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from .market_history_metrics import MIN_BLOCKS, holm, interval
from .matchups_data import SLOT, TARGETS, build, load, under_lineup, without_absences
from .matchups_models import (
    LIMITS,
    SUPPORT,
    blowout_chance,
    boosting_inputs,
    column,
    displayed_change,
    minutes_of,
    overall_adjusted,
    overall_v1,
    own_pace,
    own_settings,
    position_factor,
    ranges_of,
    rate_of,
    raw_table,
    without_opponent,
)
from .player_props_data import PRIMARY, closed_games, snapshot_hashes
from .player_props_models import (
    CHUNK,
    FIRST_CHRONOLOGICAL,
    SETS,
    TUNING,
    _tune_boosting_target,
    _tune_target,
    crps_of,
    distribution,
    fit_boosting,
    fit_dispersion,
    fit_minutes,
    in_sample_crps,
    redistributed_minutes,
    take,
)
from .player_props_shape import date_error
from .player_props_study import (
    BLOCK_DAYS,
    RESAMPLES,
    SEED,
    block_test,
    claim_holdout,
    period_label,
)

DEVELOPMENT = (2023, 2024, 2025)
CHAIN = (2020, 2021, 2022, *DEVELOPMENT)
HOLDOUT, CURRENT = 2026, 2027
KNOWN = SETS[1]
SECONDARY = ("3PM", "STOCKS")
MULTIPLES = (0.25, 0.5, 1.0, 2.0, 4.0)
OPPONENT_BASE = {"PTS": 500, "REB": 500, "AST": 200, "3PM": 100, "STOCKS": 100}
POSITION_BASE = {"PTS": 2000, "REB": 2000, "AST": 1000, "3PM": 500, "STOCKS": 500}
NONE, V1, ADJUSTED, POSITION, RAW = "No opponent", "Overall V1", "Overall adjusted", "Position", "Raw position table"
COMPARISONS = ((POSITION, V1), (POSITION, ADJUSTED), (ADJUSTED, V1), (V1, NONE), (ADJUSTED, NONE), (RAW, V1))
EDGES = (-0.08, -0.05, -0.03, -0.01, 0.01, 0.03, 0.05, 0.08)
HONEST = (0.75, 1.25)
RULE_P, SIMPLER, SUSPICIOUS = 0.05, 0.003, -0.01
MODELS = ("V1p", "V3", "V3p")  # The simplest first.
RANGE_LIMITS = (0.77, 0.83)
BLOWOUT_LINE = 12.5
CASES = ("both", "only the bookmaker", "only our model", "neither")
GAP_DEVELOPMENT, GAP_HOLDOUT = 0.02, 0.04
CORRECTIONS = ("B1", "B2")
TOLERANCE = 1e-9
CODE_FILES = ("matchups_data.py", "matchups_models.py", "matchups_study.py", "player_props_data.py",
              "player_props_models.py", "player_props_study.py", "player_props_shape.py", "market_history_metrics.py",
              "market_history_data.py", "market_history.py", "recalibration_forecasts.py", "q1_data.py")
MARKER = "holdout_scored.json"

Rows = Mapping[str, np.ndarray]
Shape = tuple[float, float]


# --- Work on several processes ---------------------------------------------------------------------------------

_SHARED: dict[str, Rows] = {}


def _start(rows: Rows) -> None:
    from threadpoolctl import threadpool_limits

    threadpool_limits(limits=1)  # One thread keeps the boosting bit-identical between runs.
    _SHARED["rows"] = rows


def _call(function: Callable, arguments: tuple):
    return function(_SHARED["rows"], *arguments)


def spread_out(function: Callable, rows: Rows, jobs: Sequence[tuple], workers: int) -> list:
    """``function(rows, *job)`` for every job, in order."""
    if workers <= 1:
        return [function(rows, *job) for job in jobs]
    with ProcessPoolExecutor(min(workers, len(jobs)), initializer=_start, initargs=(rows,)) as pool:
        return [found.result() for found in [pool.submit(_call, function, job) for job in jobs]]


# --- Scores ----------------------------------------------------------------------------------------------------


def actual(rows: Rows, target: str) -> np.ndarray:
    return rows["y"][:, column(target)]


def shapes_of(rows: Rows, mean: np.ndarray, target: str, scored: Sequence[int]) -> dict[int, Shape]:
    """a and b of each scored season, fitted on the model's own forecasts of 2020-21 to the season before."""
    y, found = actual(rows, target), {}
    for season in scored:
        fit = (rows["season"] >= FIRST_CHRONOLOGICAL) & (rows["season"] < season)
        if not fit.any() or not np.isfinite(mean[fit]).all():
            raise ValueError(f"No earlier forecasts to fit the spread of {target} for {season}")
        found[season] = fit_dispersion(mean[fit], y[fit])
    return found


def scores_of(rows: Rows, mean: np.ndarray, target: str, shapes: Mapping[int, Shape]) -> np.ndarray:
    """CRPS of every row of the scored seasons, nan elsewhere."""
    out = np.full(len(mean), np.nan)
    for season, (a, b) in shapes.items():
        own = np.flatnonzero(rows["season"] == season)
        if len(own):
            out[own] = crps_of(mean[own], actual(rows, target)[own].astype(int), a, b, SUPPORT[target])
    return out


def evaluate(rows: Rows, target: str, means: Mapping[str, np.ndarray], scored: Sequence[int]) -> dict:
    """Shapes and CRPS of several forecasts of one statistic."""
    shapes = {name: shapes_of(rows, mean, target, scored) for name, mean in means.items()}
    return {"mean": dict(means), "shape": shapes,
            "crps": {name: scores_of(rows, mean, target, shapes[name]) for name, mean in means.items()}}


def block_slope(days: np.ndarray, x: np.ndarray, y: np.ndarray, w: np.ndarray | None = None) -> dict:
    """Weighted least squares of y on x with an intercept, and the block interval of the slope."""
    w = np.ones(len(x)) if w is None else w
    keys, place = np.unique(np.asarray(days) // BLOCK_DAYS, return_inverse=True)
    sums = np.stack([np.bincount(place, weights=v) for v in (w, w * x, w * y, w * x * x, w * x * y)])

    def slope(s: np.ndarray) -> np.ndarray:
        return (s[0] * s[4] - s[1] * s[2]) / (s[0] * s[3] - s[1] ** 2)

    total = sums.sum(axis=1)
    b = float(slope(total))
    result = {"slope": b, "intercept": float((total[2] - b * total[1]) / total[0]), "ci": None, "blocks": len(keys)}
    if len(keys) >= MIN_BLOCKS:
        sampled = np.random.default_rng(SEED).integers(len(keys), size=(RESAMPLES, len(keys)))
        result["ci"] = interval(slope(sums[:, sampled].sum(axis=2)))
    return result


def compare(rows: Rows, own: np.ndarray, base: np.ndarray, mask: np.ndarray) -> dict:
    """CRPS of one forecast minus another on the same player-games."""
    delta = (own - base)[mask]
    return {"player_games": int(mask.sum()), "base_crps": float(base[mask].mean()), "crps": float(own[mask].mean()),
            "change": float(own[mask].mean() / base[mask].mean() - 1), **block_test(rows["day"][mask], delta),
            "date_error": date_error(rows["day"][mask], delta)}


def below_zero(test: Mapping) -> bool:
    return test["ci"] is not None and test["ci"][1] < 0


# --- A1: defence by position -----------------------------------------------------------------------------------


def tune_units(rows: Rows, settings: Mapping, target: str) -> tuple[float, float, list[dict]]:
    """n1 of the overall factor and then n2 of the position factor, on 2019-20 to 2021-22."""
    rows = take(rows, np.isin(rows["season"], TUNING))
    base, y = without_opponent(rows, settings, target), actual(rows, target)
    log, chosen = [], []
    for step, units in ((ADJUSTED, OPPONENT_BASE[target]), (POSITION, POSITION_BASE[target])):
        grid = [units * m for m in MULTIPLES]
        values = []
        for value in grid:
            factor = (overall_adjusted(rows, settings, target, value) if step == ADJUSTED
                      else position_factor(rows, settings, target, chosen[0], value))
            values.append(in_sample_crps(base * factor, y, SLOT[target]))
        best = int(np.argmin(values))
        chosen.append(grid[best])
        log += [{"target": target, "step": step, "units": u, "crps": v, "chosen": i == best,
                 "edge": i == best and i in (0, len(grid) - 1)} for i, (u, v) in enumerate(zip(grid, values, strict=True))]
    return chosen[0], chosen[1], log


def factors_of(rows: Rows, settings: Mapping, target: str, units: tuple[float, float]) -> dict[str, np.ndarray]:
    return {NONE: np.ones(len(rows["day"])), V1: overall_v1(rows, settings, target),
            ADJUSTED: overall_adjusted(rows, settings, target, units[0]),
            POSITION: position_factor(rows, settings, target, *units), RAW: raw_table(rows, target)}


def position_job(rows: Rows, target: str, settings: Mapping, units: tuple[float, float] | None,
                 scored: Sequence[int]) -> dict:
    log: list[dict] = []
    if units is None:
        first, second, log = tune_units(rows, settings, target)
        units = first, second
    base = without_opponent(rows, settings, target)
    factors = factors_of(rows, settings, target, units)
    return {"units": units, "log": log, "factors": factors,
            **evaluate(rows, target, {name: base * factor for name, factor in factors.items()}, scored)}


def position_table(rows: Rows, found: Mapping[str, Mapping], mask: np.ndarray, period: str) -> list[dict]:
    return [{"period": period, "target": target, "primary": target in PRIMARY, "forecast": own, "against": base,
             **compare(rows, found[target]["crps"][own], found[target]["crps"][base], mask)}
            for target in TARGETS for own, base in COMPARISONS]


def position_rule(table: Sequence[dict]) -> dict[str, dict]:
    """Points 1 and 2 of the rule on pooled development. Adds the deciding p values to the rows."""
    tests = {target: [row for row in table if row["target"] == target and row["forecast"] == POSITION]
             for target in TARGETS}
    larger = {t: None if any(r["p"] is None for r in rows) else max(r["p"] for r in rows) for t, rows in tests.items()}
    adjusted = dict(zip(PRIMARY, holm([larger[t] for t in PRIMARY]), strict=True))
    decision = {}
    for target, rows in tests.items():
        intervals = all(below_zero(row) for row in rows)
        p = adjusted.get(target)
        for row in rows:
            row["p_rule"] = p if target in PRIMARY else larger[target]
        decision[target] = {
            "primary": target in PRIMARY, "intervals_below_zero": intervals, "p_holm": p,
            "accepted": bool(intervals and (target not in PRIMARY or (p is not None and p < RULE_P)))}
    return decision


def not_against(table: Sequence[Mapping], target: str) -> bool:
    """Point 3: in 2025-26 neither mean difference is above 0."""
    return all(row["difference"] <= 0 for row in table if row["target"] == target and row["forecast"] == POSITION)


def worth_table(rows: Rows, found: Mapping[str, Mapping], settings: Mapping, mask: np.ndarray, period: str) -> list[dict]:
    """What a factor is worth in the statistic itself, also with the actual minutes."""
    out = []
    share = rows["minutes"] / minutes_of(rows, settings)
    for target in TARGETS:
        y, mean = actual(rows, target), found[target]["mean"]
        for own, base in ((V1, NONE), (ADJUSTED, NONE), (POSITION, ADJUSTED), (POSITION, V1), (RAW, V1)):
            shift = np.abs(mean[own] - mean[base])[mask]
            row = {"period": period, "target": target, "forecast": own, "against": base,
                   "mean_forecast": float(mean[own][mask].mean()), "mean_shift": float(shift.mean()),
                   "shift_95": float(np.quantile(shift, 0.95))}
            for name, scale in (("", 1.0), ("_actual_minutes", share)):
                gain = (np.abs(y - mean[base] * scale) - np.abs(y - mean[own] * scale))[mask]
                test = block_test(rows["day"][mask], gain)
                row[f"mae{name}"] = float(np.abs(y - mean[own] * scale)[mask].mean())
                row[f"mae_gain{name}"], row[f"mae_gain{name}_ci"] = test["difference"], test["ci"]
            out.append(row)
    return out


def honest_table(rows: Rows, factors: Mapping[str, np.ndarray], settings: Mapping, mask: np.ndarray,
                 period: str) -> tuple[list[dict], list[dict]]:
    """Displayed percentage against what really happened, in groups and as a slope."""
    groups, slopes = [], []
    for target in TARGETS:
        change = displayed_change(rows, settings, target, factors[target])[mask]
        normal = (minutes_of(rows, settings) * rate_of(rows, settings, target) * own_pace(rows, settings, target))[mask]
        y, label = actual(rows, target)[mask], np.digitize(change, EDGES)
        for group in range(len(EDGES) + 1):
            own = label == group
            if own.any():
                groups.append({
                    "period": period, "target": target, "from": EDGES[group - 1] if group else None,
                    "to": EDGES[group] if group < len(EDGES) else None, "player_games": int(own.sum()),
                    "displayed": float(np.average(change[own], weights=normal[own])),
                    "actual": float(y[own].sum() / normal[own].sum() - 1)})
        test = block_slope(rows["day"][mask], change, y / normal, normal)
        inside = test["ci"] is not None and test["ci"][0] <= 1 <= test["ci"][1]
        slopes.append({"period": period, "target": target, **test, "level": test["intercept"] - 1,
                       "honest": bool(inside or HONEST[0] <= test["slope"] <= HONEST[1])})
    return groups, slopes


# --- A2: the player forecast -----------------------------------------------------------------------------------


def boosting_job(rows: Rows, target: str, settings: Mapping, seasons: Sequence[int],
                 factor: np.ndarray | None) -> dict[str, np.ndarray]:
    """V3 with known absences, each season fitted on the seasons before it, under the three lineups."""
    slot, own = SLOT[target], own_settings(settings, target)
    first = without_opponent(rows, settings, target) * overall_v1(rows, settings, target)
    y, season, chosen = actual(rows, target), rows["season"], own["boosting"][KNOWN]
    inputs = {name: boosting_inputs(view, settings, target, KNOWN, factor)
              for name, view in (("known", rows), ("usual", without_absences(rows)),
                                 ("recent", under_lineup(rows, "recent")))}
    out = {name: np.full(len(season), np.nan) for name in inputs}
    for j in seasons:
        fit, score = season < j, season == j
        if j < FIRST_CHRONOLOGICAL or not score.any():
            continue
        model = fit_boosting(inputs["known"][fit], y[fit], first[fit], chosen["leaves"], chosen["iterations"])
        for name, x in inputs.items():
            out[name][score] = model.predict(x[score]) * first[score]
    if slot not in settings["targets"]:
        raise ValueError(f"No settings for {target}")
    return out


def score_job(rows: Rows, target: str, means: Mapping[str, np.ndarray], scored: Sequence[int]) -> dict:
    return evaluate(rows, target, means, scored)


def lineup_job(rows: Rows, target: str, mean: np.ndarray, shapes: Mapping[int, Shape]) -> np.ndarray:
    return scores_of(rows, mean, target, shapes)


def choose_model(crps: Mapping[str, Mapping[str, float]]) -> dict:
    """``crps[model][target]`` on pooled development. One model for all statistics; a close simpler one wins."""
    relative = {m: float(np.mean([crps[m][t] / crps["V1p"][t] for t in PRIMARY])) for m in MODELS}
    best = min(MODELS, key=lambda m: relative[m])
    chosen = next(m for m in MODELS if all(crps[m][t] <= crps[best][t] * (1 + SIMPLER) for t in PRIMARY))
    return {"relative_crps": relative, "best": best, "chosen": chosen}


def range_table(rows: Rows, chosen: Mapping[str, Mapping], limits: Mapping[str, Sequence[float]], seasons: Sequence[int],
                period: str) -> list[dict]:
    """How often the displayed range and the usual 10% to 90% interval hold, overall and by size of the forecast."""
    out = []
    for target in TARGETS:
        mean, y = chosen[target]["mean"], actual(rows, target)
        parts = []
        for season in seasons:
            own = np.flatnonzero(rows["season"] == season)
            a, b = chosen[target]["shape"][season]
            low, high, p = ranges_of(mean[own], a, b, target)
            usual = []
            for start in range(0, len(own), CHUNK):
                cdf = np.cumsum(distribution(mean[own[start:start + CHUNK]], a, b, SUPPORT[target]), axis=1)
                usual.append(np.stack([np.argmax(cdf >= q - 1e-12, axis=1) for q in (0.1, 0.9)], axis=1))
            usual = np.concatenate(usual)
            fifth = np.digitize(mean[own], limits[target])
            parts.append(np.column_stack([fifth, (y[own] >= low) & (y[own] <= high), p, high - low + 1,
                                          (y[own] >= usual[:, 0]) & (y[own] <= usual[:, 1]), rows["day"][own]]))
        table = np.concatenate(parts)
        for group in ("all", *range(len(limits[target]) + 1)):
            own = table if group == "all" else table[table[:, 0] == group]
            if len(own):
                out.append({"period": period, "target": target, "forecast_fifth": group if group == "all" else group + 1,
                            "player_games": len(own), "held": float(own[:, 1].mean()),
                            "held_error": date_error(own[:, 5], own[:, 1]), "forecast_probability": float(own[:, 2].mean()),
                            "mean_width": float(own[:, 3].mean()), "usual_interval_held": float(own[:, 4].mean())})
    return out


# --- A3: blowouts ----------------------------------------------------------------------------------------------


def read_margins(folder: Path, seasons: Iterable[int], games: Mapping[str, object]) -> list[dict]:
    """The emulated season-ahead forecasts G_k on eligible games, with the errors each ensemble had stored."""
    from .recalibration_forecasts import Season

    out = []
    for k in seasons:
        season = Season.from_json(json.loads((folder / f"G_{k}.json").read_text(encoding="utf-8")))
        residuals = np.asarray(season.calibration["residual_margin"], dtype=float)
        for game_id, ready, points, real in zip(season.game_ids, season.available, season.points["ensemble"],
                                                season.actual, strict=True):
            game = games[game_id]
            if (game.home_score, game.away_score) != tuple(real):
                raise ValueError(f"The stored forecast of {game_id} has another final score")
            if ready and game.stage == "regular" and not game.neutral_site:
                out.append({"game_id": game_id, "day": game.game_date.toordinal(), "season": k,
                            "margin": float(points[0] - points[1]), "actual": int(real[0] - real[1]),
                            "residuals": residuals})
    return out


def read_journal_margins(data_dir: Path, games: Mapping[str, object]) -> list[dict]:
    """The Active ensemble's last margin before tipoff of finished 2026-27 games, from the journal of the copy."""
    from .current_data import utc_datetime
    from .daily_forecast import CURRENT_OUTPUT
    from .forecast_ledger import read_snapshot
    from .model_registry import load_ensemble_version

    snapshot = read_snapshot(data_dir / CURRENT_OUTPUT / "forecast_ledger.sqlite3")
    residuals: dict[str, np.ndarray] = {}
    latest: dict[str, dict] = {}
    for row in snapshot.forecasts:
        if row.get("variant") == "ensemble" and row.get("tipoff_utc") and row.get("projected_home_points") is not None \
                and utc_datetime(row["generated_at_utc"]) < utc_datetime(row["tipoff_utc"]):
            latest[row["fixture_id"]] = row
    out = []
    for fixture_id, row in latest.items():
        game = games.get(fixture_id)
        if game is None or game.season_end_year != CURRENT or game.stage != "regular" or game.neutral_site:
            continue
        version = row["model_version"]
        if version not in residuals:
            residuals[version] = np.asarray(
                load_ensemble_version(data_dir, version).calibrations["ensemble"].residual_margin)
        out.append({"game_id": fixture_id, "day": game.game_date.toordinal(), "season": CURRENT,
                    "margin": float(row["projected_home_points"]) - float(row["projected_away_points"]),
                    "actual": game.home_score - game.away_score, "residuals": residuals[version]})
    return sorted(out, key=lambda r: (r["day"], r["game_id"]))


def read_spreads(data_dir: Path, games: Iterable, last_season: int) -> dict[str, float]:
    """The market's home margin of dataset A by game. Rows of later seasons are dropped before anything else."""
    from .market_history import load_snapshot
    from .market_history_data import join, read_dataset

    raw, _ = load_snapshot(data_dir)
    rows = [row for row in read_dataset(raw) if row.season_end_year <= last_season]
    lines = {row.row: row.market_home_margin for row in rows}
    joined, _ = join(rows, games)
    return {item["fixture_id"]: float(lines[item["dataset_row"]]) for item in joined
            if lines[item["dataset_row"]] is not None}


def league_shares(games: Iterable, season: int) -> dict[int, float]:
    """The share of blowouts in all earlier seasons from 2018-19."""
    margins = np.asarray([abs(g.home_score - g.away_score) for g in games
                          if g.season_end_year < season and g.stage == "regular" and not g.neutral_site])
    return {limit: float(np.mean(margins >= limit)) for limit in LIMITS}


def chance_tables(margins: Sequence[Mapping], games: Sequence, seasons: Sequence[int],
                  period: str) -> tuple[list[dict], list[dict]]:
    chosen = [row for row in margins if row["season"] in seasons]
    days, real = np.asarray([r["day"] for r in chosen]), np.asarray([abs(r["actual"]) for r in chosen])
    shares = {season: league_shares(games, season) for season in seasons}
    table, bins = [], []
    for limit in LIMITS:
        p = np.asarray([blowout_chance([r["margin"]], r["residuals"], limit)[0] for r in chosen])
        constant = np.asarray([shares[r["season"]][limit] for r in chosen])
        hit = (real >= limit).astype(float)

        def loss(q: np.ndarray, hit: np.ndarray = hit) -> np.ndarray:
            return -(hit * np.log(q) + (1 - hit) * np.log1p(-q))

        test = block_test(days, loss(p) - loss(constant))
        table.append({"period": period, "limit": limit, "games": len(p), "mean_chance": float(p.mean()),
                      "real_share": float(hit.mean()), "share_error": date_error(days, hit),
                      "gap": float(p.mean() - hit.mean()), "constant": float(constant.mean()),
                      "log_loss": float(loss(p).mean()), "constant_log_loss": float(loss(constant).mean()), **test,
                      "brier": float(np.mean((p - hit) ** 2)), "constant_brier": float(np.mean((constant - hit) ** 2)),
                      "lowest": float(p.min()), "highest": float(p.max())})
        order = np.argsort(p, kind="stable")
        for number, part in enumerate(np.array_split(order, 10), start=1):
            if len(part):
                bins.append({"period": period, "limit": limit, "tenth": number, "games": len(part),
                             "mean_chance": float(p[part].mean()), "real_share": float(hit[part].mean())})
    return table, bins


def chance_rule(development: Sequence[Mapping], holdout: Sequence[Mapping] | None = None) -> dict[int, bool]:
    passed = {r["limit"]: bool(below_zero(r) and abs(r["gap"]) <= GAP_DEVELOPMENT) for r in development}
    for row in holdout or ():
        passed[row["limit"]] = bool(passed[row["limit"]] and row["difference"] <= 0 and abs(row["gap"]) <= GAP_HOLDOUT)
    return passed


def game_columns(rows: Rows, margins: Sequence[Mapping], spreads: Mapping[str, float]) -> dict[str, np.ndarray]:
    """Our margin, the spread and the final margin from the side of each player's team; nan when unknown."""
    ours, real = {r["game_id"]: r["margin"] for r in margins}, {r["game_id"]: r["actual"] for r in margins}
    side = np.where(rows["home"] == 1, 1.0, -1.0)

    def pick(source: Mapping) -> np.ndarray:
        return side * np.asarray([source.get(g, np.nan) for g in rows["game_id"].tolist()], dtype=float)

    return {"ours": pick(ours), "spread": pick(spreads), "final": pick(real)}


def difference(columns: Mapping[str, np.ndarray]) -> np.ndarray:
    """|spread| minus our margin in the direction of the spread's favourite; 0 when the spread names no favourite."""
    spread = columns["spread"]
    return np.where(spread == 0, 0.0, np.abs(spread) - columns["ours"] * np.sign(spread))


def case_of(columns: Mapping[str, np.ndarray]) -> np.ndarray:
    book, model = (np.abs(columns[k]) >= BLOWOUT_LINE for k in ("spread", "ours"))
    return np.select([book & model, book, model], CASES[:3], CASES[3])


def residuals_of(rows: Rows, chosen: Mapping[str, Mapping], second: np.ndarray) -> dict[str, np.ndarray]:
    return {"minutes": rows["minutes"] - second, **{t: actual(rows, t) - chosen[t]["mean"] for t in PRIMARY}}


def case_tables(rows: Rows, columns: Mapping[str, np.ndarray], errors: Mapping[str, np.ndarray], seasons: Sequence[int],
                period: str) -> tuple[list[dict], list[dict]]:
    """Actual minus forecast of starters in the four cases, by real outcome, and the slopes on the numbers."""
    keep = np.isin(rows["season"], seasons) & (rows["start_share"] >= 0.5) & np.isfinite(columns["ours"]) \
        & np.isfinite(columns["spread"]) & np.isfinite(errors["PTS"])
    case, final = case_of(columns), np.abs(columns["final"])
    favourite, underdog = columns["spread"] > 0, columns["spread"] < 0  # A spread of 0 has neither.
    sides = (("favourite", favourite), ("underdog", underdog))
    groups = [("case", name, case == name) for name in CASES]
    groups += [("starters of", who, own) for who, own in sides]
    groups += [(f"case, {who}", name, (case == name) & own) for name in CASES for who, own in sides]
    groups += [("final margin", "under 15", final < 15), ("final margin", "15 or more", final >= 15),
               ("final margin", "20 or more", final >= 20)]
    table = []
    for kind, name, own in groups:
        mask = keep & own
        if not mask.any():
            table.append({"period": period, "group": kind, "value": name, "games": 0, "player_games": 0})
            continue
        row = {"period": period, "group": kind, "value": name, "games": len(np.unique(rows["game_id"][mask])),
               "player_games": int(mask.sum())}
        for key, error in errors.items():
            test = block_test(rows["day"][mask], error[mask])
            row |= {key: test["difference"], f"{key}_ci": test["ci"]}
        table.append(row)
    gap, slopes = difference(columns), []
    for name, x in (("difference", gap), ("|spread|", np.abs(columns["spread"])), ("|our margin|", np.abs(columns["ours"]))):
        for who, own in (("all", keep), ("favourite", keep & favourite), ("underdog", keep & underdog)):
            for key, error in errors.items():
                test = block_slope(rows["day"][own], x[own], error[own])
                slopes.append({"period": period, "number": name, "starters": who, "forecast": key,
                               "player_games": int(own.sum()), "per_5_points": 5 * test["slope"],
                               "ci": None if test["ci"] is None else [5 * v for v in test["ci"]]})
    return table, slopes


def fit_poisson(y: np.ndarray, mean: np.ndarray, x: np.ndarray) -> np.ndarray:
    """Coefficients c of a Poisson regression of y with mean ``mean * exp(x c)`` and no intercept."""
    c = np.zeros(x.shape[1])
    for _ in range(50):
        fitted = mean * np.exp(x @ c)
        step = np.linalg.solve((x * fitted[:, None]).T @ x + 1e-9 * np.eye(len(c)), x.T @ (y - fitted))
        c += step
        if np.abs(step).max() < 1e-10:
            break
    return c


def correction_inputs(name: str, columns: Mapping[str, np.ndarray], fit: np.ndarray) -> np.ndarray:
    """Centred numbers with separate terms for the favourite and the underdog."""
    numbers = {"B1": [np.abs(columns["ours"])], "B2": [np.abs(columns["spread"]), difference(columns)]}[name]
    favourite = columns["ours" if name == "B1" else "spread"] > 0
    return np.column_stack([(x - x[fit].mean()) * own for x in numbers for own in (favourite, ~favourite)])


def correction_job(rows: Rows, target: str, columns: Mapping[str, np.ndarray], mean: np.ndarray,
                   shapes: Mapping[int, Shape], scored: Sequence[int]) -> dict:
    """The two blowout corrections on starters, each season fitted on the forecasts before it."""
    y = actual(rows, target)
    usable = (rows["start_share"] >= 0.5) & np.isfinite(columns["ours"]) & np.isfinite(columns["spread"]) \
        & np.isfinite(mean)
    out = {"base": np.full(len(y), np.nan), **{name: np.full(len(y), np.nan) for name in CORRECTIONS}, "coefficients": []}
    for season in scored:
        fit, own = usable & (rows["season"] < season), usable & (rows["season"] == season)
        if not own.any():
            continue
        a, b = shapes[season]
        out["base"][own] = crps_of(mean[own], y[own].astype(int), a, b, SUPPORT[target])
        for name in CORRECTIONS:
            x = correction_inputs(name, columns, fit)
            c = fit_poisson(y[fit], mean[fit], x[fit])
            changed = mean[own] * np.exp(x[own] @ c)
            out[name][own] = crps_of(changed, y[own].astype(int), a, b, SUPPORT[target])
            out["coefficients"].append({"target": target, "correction": name, "season": season,
                                        **{f"c{i + 1}": float(v) for i, v in enumerate(c)}})
    return out


def correction_table(rows: Rows, found: Mapping[str, Mapping], seasons: Sequence[int], period: str) -> list[dict]:
    keep = np.isin(rows["season"], seasons)
    out = []
    for name in CORRECTIONS:
        for target in PRIMARY:
            mask = keep & np.isfinite(found[target]["base"])
            if mask.any():
                out.append({"period": period, "correction": name, "target": target,
                            **compare(rows, found[target][name], found[target]["base"], mask)})
    return out


def correction_rule(development: Sequence[dict], holdout: Sequence[Mapping] | None = None) -> dict[str, dict[str, bool]]:
    for row, p in zip(development, holm([row["p"] for row in development]), strict=True):
        row["p_holm"] = p
    passed = {name: {} for name in CORRECTIONS}
    for row in development:
        passed[row["correction"]][row["target"]] = bool(below_zero(row) and row["p_holm"] < RULE_P)
    for row in holdout or ():
        passed[row["correction"]][row["target"]] &= row["difference"] <= 0
    return passed


# --- Stages ----------------------------------------------------------------------------------------------------


def code_hash(folder: Path | None = None) -> str:
    folder, digest = folder or Path(__file__).resolve().parent, hashlib.sha256()
    for name in CODE_FILES:
        digest.update((folder / name).read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()


def cached_rows(cache: Path, data_dir: Path, last_season: int) -> tuple[dict[str, np.ndarray], dict]:
    """Rows and coverage, cached by the code that builds them and the sources."""
    folder, digest = Path(__file__).resolve().parent, hashlib.sha256()
    for name in ("matchups_data.py", "player_props_data.py"):
        digest.update((folder / name).read_bytes().replace(b"\r\n", b"\n"))
    digest.update(json.dumps(snapshot_hashes(data_dir, last_season), sort_keys=True).encode())
    if last_season >= CURRENT:
        from .daily_forecast import CURRENT_OUTPUT
        from .source_state import STATE_FILE

        digest.update((data_dir / CURRENT_OUTPUT / STATE_FILE).read_bytes())
    path = cache / f"matchup_rows_{last_season}_{digest.hexdigest()[:16]}.npz"
    if path.is_file():
        with np.load(path, allow_pickle=False) as found:
            return {k: found[k] for k in found.files}, json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    matches, coverage = load(data_dir, last_season)
    rows, _ = build(matches)
    coverage = json.loads(json.dumps(coverage)) | {"last_game": max(m.day for m in matches).isoformat()}
    cache.mkdir(parents=True, exist_ok=True)
    path.with_suffix(".json").write_text(json.dumps(coverage), encoding="utf-8")
    np.savez(path, **rows)
    return rows, coverage


def games_of(data_dir: Path, last_season: int) -> list:
    from .player_props_data import current_games

    games = closed_games(data_dir, min(last_season, HOLDOUT))
    return games + (current_games(data_dir) if last_season >= CURRENT else [])


def stocks_settings(rows: Rows, settings: Mapping) -> tuple[dict, list[dict]]:
    """The settings of STOCKS, tuned as every statistic of Stage 8b was."""
    slot = SLOT["STOCKS"]
    rows = take(rows, np.isin(rows["season"], TUNING))
    own, log = _tune_target(rows, slot, minutes_of(rows, settings))
    base = {**settings, "targets": {**settings["targets"], slot: own}}
    boosting, more = _tune_boosting_target(rows, slot, base)
    base["targets"][slot] = own | {"boosting": boosting}
    return base, [row | {"target": "STOCKS"} for row in log + more]


def check_props(rows: Rows, found: Mapping[str, Mapping], reference: Path) -> list[dict]:
    """V3 with known absences must repeat the development CRPS of Stage 8b, Part A2."""
    import csv

    with (reference / "secondary.csv").open(encoding="utf-8", newline="") as stream:
        stored = {row["target"]: row for row in csv.DictReader(stream)
                  if row["information"] == KNOWN and row["model"] == "Present V3" and row["expected_minutes"] == "all"}
    keep, out = np.isin(rows["season"], DEVELOPMENT), []
    for target in TARGETS[:-1]:
        mine, theirs = float(found[target]["crps"]["V3"][keep].mean()), float(stored[target]["crps"])
        out.append({"target": target, "crps": mine, "stage_8b_a2": theirs})
        if int(stored[target]["player_games"]) != keep.sum() or abs(mine - theirs) > TOLERANCE:
            raise ValueError(f"V3 of {target} does not repeat Stage 8b: {mine} against {theirs}")
    return out


def analyse(rows: Rows, games: Sequence, margins: Sequence[Mapping], spreads: Mapping[str, float], settings: Mapping,
            units: Mapping[str, tuple] | None, seasons: Sequence[int], accepted: Mapping[str, bool] | None,
            workers: int) -> dict:
    """Every forecast and score up to the last season. ``units`` and ``accepted`` are None while developing."""
    scored = [s for s in seasons if s >= DEVELOPMENT[0]]
    position = dict(zip(TARGETS, spread_out(
        position_job, rows, [(t, settings, None if units is None else tuple(units[t]), scored) for t in TARGETS],
        workers), strict=True))
    print("A1 forecasts done", flush=True)
    keep = np.isin(rows["season"], DEVELOPMENT)
    table = position_table(rows, position, keep, "development pooled")
    decision = position_rule(table)
    now = {t: decision[t]["accepted"] for t in TARGETS}
    if accepted is not None and now != dict(accepted):
        raise ValueError("The position rule gives another answer than the frozen run")
    jobs = [(t, settings, seasons, None) for t in TARGETS]
    jobs += [(t, settings, seasons, position[t]["factors"][POSITION]) for t in TARGETS if now[t]]
    found = spread_out(boosting_job, rows, jobs, workers)
    plain = dict(zip(TARGETS, found, strict=False))
    more = dict(zip([t for t in TARGETS if now[t]], found[len(TARGETS):], strict=True))
    means = {t: {"V1p": position[t]["mean"][POSITION if now[t] else V1], "V3": plain[t]["known"],
                 "V3p": more.get(t, plain[t])["known"]} for t in TARGETS}
    players = dict(zip(TARGETS, spread_out(score_job, rows, [(t, means[t], scored) for t in TARGETS], workers), strict=True))
    print("A2 forecasts done", flush=True)
    minutes, second = minutes_of(rows, settings), np.full(len(rows["day"]), np.nan)
    for j in [s for s in seasons if s >= FIRST_CHRONOLOGICAL]:
        own = rows["season"] == j
        second[own] = redistributed_minutes(rows, minutes, fit_minutes(rows, minutes, rows["season"] < j))[own]
    return {"position": position, "table": table, "decision": decision, "players": players, "plain": plain, "more": more,
            "minutes": {"M": minutes, "M2": second}, "columns": game_columns(rows, margins, spreads)}


def chosen_forecast(run: Mapping, model: str, allowed: Mapping[str, bool] | None = None) -> dict[str, dict]:
    """The chosen model per statistic; a position factor that 2025-26 rejects falls back to the model without it."""
    out = {}
    for target in TARGETS:
        name = model
        if allowed is not None and not allowed[target] and model == "V3p":
            name = "V3"
        found = run["players"][target]
        if allowed is not None and not allowed[target] and model == "V1p":
            found, name = run["position"][target], V1
        out[target] = {"name": name, **{key: found[key][name] for key in ("mean", "shape", "crps")}}
    return out


def player_table(rows: Rows, run: Mapping, seasons: Sequence[int], period: str) -> list[dict]:
    keep = np.isin(rows["season"], seasons)
    out = []
    for target in TARGETS:
        found = run["players"][target]
        for model in MODELS:
            y, mean = actual(rows, target)[keep], found["mean"][model][keep]
            out.append({"period": period, "target": target, "model": model,
                        **compare(rows, found["crps"][model], found["crps"]["V1p"], keep),
                        "mae": float(np.abs(y - mean).mean()), "bias": float((y - mean).mean())})
        for name in ("season_stats", "last10_stats"):
            mean = rows[name][keep, column(target)]
            out.append({"period": period, "target": target, "model": name, "player_games": int(keep.sum()),
                        "mae": float(np.abs(actual(rows, target)[keep] - mean).mean()),
                        "bias": float((actual(rows, target)[keep] - mean).mean())})
    actual_minutes = rows["minutes"][keep]
    for name, values in (("M (V1)", run["minutes"]["M"]), ("M2", run["minutes"]["M2"]), ("last 10", rows["expected"])):
        out.append({"period": period, "target": "minutes", "model": name, "player_games": int(keep.sum()),
                    "mae": float(np.abs(actual_minutes - values[keep]).mean()),
                    "bias": float((actual_minutes - values[keep]).mean())})
    return out


def lineup_table(rows: Rows, run: Mapping, chosen: Mapping[str, Mapping], seasons: Sequence[int], period: str,
                 workers: int) -> list[dict]:
    """The chosen V3 when nothing is typed, under two assumptions, with the shapes of the forecast itself."""
    keep, jobs, names = np.isin(rows["season"], seasons), [], []
    for target in TARGETS:
        source = run["more"].get(target, run["plain"][target]) if chosen[target]["name"] == "V3p" else run["plain"][target]
        shapes = {s: chosen[target]["shape"][s] for s in seasons}
        for lineup in ("known", "usual", "recent"):
            names.append((target, lineup))
            jobs.append((target, source[lineup], shapes))
    scores = dict(zip(names, spread_out(lineup_job, rows, jobs, workers), strict=True))
    return [{"period": period, "target": target, "lineup": lineup,
             **compare(rows, scores[(target, lineup)], scores[(target, "known")], keep)} for target, lineup in names]


def choose_lineup(table: Sequence[Mapping]) -> str:
    def relative(name: str) -> float:
        return float(np.mean([r["change"] for r in table if r["lineup"] == name and r["target"] in PRIMARY]))

    return min(("usual", "recent"), key=relative)


def used_factor(run: Mapping, allowed: Mapping[str, bool]) -> dict[str, np.ndarray]:
    return {t: run["position"][t]["factors"][POSITION if allowed[t] else V1] for t in TARGETS}


def scores_hash(run: Mapping, rows: Rows) -> str:
    keep, digest = np.isin(rows["season"], DEVELOPMENT), hashlib.sha256()
    for part in ("position", "players"):
        for target in TARGETS:
            for name in sorted(run[part][target]["crps"]):
                digest.update(np.round(run[part][target]["crps"][name][keep], 9).tobytes())
    return digest.hexdigest()


def inputs_hash(margins_dir: Path, spreads: Mapping[str, float], games: Iterable) -> str:
    """The stored margins and the spreads of the seasons up to development."""
    last, digest = max(DEVELOPMENT), hashlib.sha256()
    for season in range(FIRST_CHRONOLOGICAL, last + 1):
        digest.update((margins_dir / f"G_{season}.json").read_bytes())
    early = {g.game_id for g in games if g.season_end_year <= last}
    digest.update(json.dumps(sorted((k, v) for k, v in spreads.items() if k in early)).encode())
    return digest.hexdigest()


def as_shown(rows: Rows, run: Mapping, chosen: Mapping[str, Mapping], lineup: str, frozen: Mapping, seasons: Sequence[int],
             period: str) -> list[dict]:
    """How often the ranges hold when nothing is typed and the default lineup stands in for the known absences."""
    means = {t: run["more"].get(t, run["plain"][t]) if chosen[t]["name"] == "V3p" else run["plain"][t] for t in TARGETS}
    return range_table(rows, {t: chosen[t] | {"mean": means[t][lineup]} for t in TARGETS}, frozen["fifths"], seasons, period)


def period_tables(rows: Rows, games: Sequence, margins: Sequence[Mapping], run: Mapping, settings: Mapping, frozen: Mapping,
                  allowed: Mapping[str, bool], seasons: Sequence[int], period: str, workers: int) -> dict:
    """Every table of one period, apart from the pooled position table that decides."""
    chosen = chosen_forecast(run, frozen["model"], allowed)
    keep = np.isin(rows["season"], seasons)
    groups, slopes = honest_table(rows, used_factor(run, allowed), settings, keep, period)
    chances, bins = chance_tables(margins, games, seasons, period)
    tables = {"worth": worth_table(rows, run["position"], settings, keep, period), "honest": groups, "honest_slopes": slopes,
              "players": player_table(rows, run, seasons, period),
              "ranges": range_table(rows, chosen, frozen["fifths"], seasons, period), "chances": chances, "chance_bins": bins}
    tables["lineups"] = lineup_table(rows, run, chosen, seasons, period, workers) if frozen["model"] != "V1p" else []
    return tables


def blowout_tables(rows: Rows, run: Mapping, chosen: Mapping[str, Mapping], seasons: Sequence[int], scored: Sequence[int],
                   periods: Mapping[str, Sequence[int]], workers: int) -> dict:
    """The four cases and the slopes per period, and the two corrections."""
    errors = residuals_of(rows, chosen, run["minutes"]["M2"])
    cases, slopes = [], []
    for period, chosen_seasons in periods.items():
        table, more = case_tables(rows, run["columns"], errors, chosen_seasons, period)
        cases, slopes = cases + table, slopes + more
    found = dict(zip(PRIMARY, spread_out(correction_job, rows, [
        (t, run["columns"], chosen[t]["mean"], chosen[t]["shape"], scored) for t in PRIMARY], workers), strict=True))
    return {"cases": cases, "case_slopes": slopes, "corrections": found,
            "coefficients": [row for t in PRIMARY for row in found[t]["coefficients"]]}


def write_output(output: Path, tables: Mapping[str, object]) -> None:
    from .recalibration_study import _csv
    from .v31_experiment import _new_directory, _write_json

    with _new_directory(output) as pending:
        for name, value in tables.items():
            (_write_json if name.endswith(".json") else _csv)(pending / name, value)


def _csvs(tables: Mapping[str, list]) -> dict[str, list]:
    return {f"{name}.csv": rows for name, rows in tables.items() if rows}


def suspicions(position: Sequence[Mapping], corrections: Sequence[Mapping]) -> list[str]:
    return [f"{row.get('forecast', row.get('correction'))} {row['target']}: {row['change']:.4f}"
            for row in (*[r for r in position if r["forecast"] == POSITION], *corrections) if row["change"] < SUSPICIOUS]


def develop(data_dir: Path, props_freeze: Path, props_a2: Path, margins_dir: Path, cache: Path, output: Path,
            workers: int = 1) -> dict:
    from .recalibration_study import provenance

    last = max(DEVELOPMENT)
    rows, coverage = cached_rows(cache, data_dir, last)
    if rows["season"].max() > last:
        raise ValueError("A season after development was loaded")
    print("Player-games:", len(rows["day"]), flush=True)
    props = json.loads(props_freeze.read_text(encoding="utf-8"))["settings"]
    settings, tuning = stocks_settings(rows, props)
    print("STOCKS tuned", json.dumps(settings["targets"][SLOT["STOCKS"]]), flush=True)
    games = games_of(data_dir, last)
    margins = read_margins(margins_dir, range(FIRST_CHRONOLOGICAL, last + 1), {g.game_id: g for g in games})
    spreads = read_spreads(data_dir, games, last)
    run = analyse(rows, games, margins, spreads, settings, None, CHAIN, None, workers)
    repeated = check_props(rows, run["players"], props_a2)
    print("Stage 8b repeated", flush=True)
    keep = np.isin(rows["season"], DEVELOPMENT)
    model = choose_model({m: {t: float(run["players"][t]["crps"][m][keep].mean()) for t in TARGETS} for m in MODELS})
    chosen = chosen_forecast(run, model["chosen"])
    accepted = {t: run["decision"][t]["accepted"] for t in TARGETS}
    frozen = {"settings": settings, "units": {t: list(run["position"][t]["units"]) for t in TARGETS}, "accepted": accepted,
              "model": model["chosen"], "model_choice": model,
              "fifths": {t: np.quantile(chosen[t]["mean"][keep], (0.2, 0.4, 0.6, 0.8)).tolist() for t in TARGETS}}
    tables = period_tables(rows, games, margins, run, settings, frozen, accepted, DEVELOPMENT, "development pooled", workers)
    frozen["lineup"] = choose_lineup(tables["lineups"]) if tables["lineups"] else "usual"
    if tables["lineups"]:
        tables["ranges_nothing_typed"] = as_shown(rows, run, chosen, frozen["lineup"], frozen, DEVELOPMENT, "development pooled")
    blowouts = blowout_tables(rows, run, chosen, CHAIN, DEVELOPMENT, {"2020-21 to 2024-25": CHAIN[1:]}, workers)
    corrections = correction_table(rows, blowouts.pop("corrections"), DEVELOPMENT, "development pooled")
    frozen["corrections"] = correction_rule(corrections)
    frozen["chances"] = {str(k): v for k, v in chance_rule(tables["chances"]).items()}
    seasons = [row for s in DEVELOPMENT for row in position_table(rows, run["position"], rows["season"] == s,
                                                                  period_label(s))]
    freeze = {**frozen, "position_rule": run["decision"], "suspicious": suspicions(run["table"], corrections),
              "code_sha256": code_hash(), "development_scores_sha256": scores_hash(run, rows),
              "development_inputs_sha256": inputs_hash(margins_dir, spreads, games),
              "props_freeze_sha256": hashlib.sha256(props_freeze.read_bytes()).hexdigest(),
              "margins_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(margins_dir.glob("G_*.json"))
                                 if int(p.stem[2:]) <= last},
              "coverage": coverage, "provenance": provenance(__file__), "created_utc": datetime.now(UTC).isoformat()}
    write_output(output, {
        "position.csv": run["table"] + seasons, **_csvs(tables), **_csvs(blowouts), "corrections.csv": corrections,
        "tuning.csv": tuning, "units.csv": [row for t in TARGETS for row in run["position"][t]["log"]],
        "repeated.csv": repeated, "freeze.json": freeze})
    print("Decision:", json.dumps({k: freeze[k] for k in ("accepted", "model", "lineup", "corrections", "chances",
                                                          "suspicious")}), flush=True)
    return freeze


def holdout(data_dir: Path, margins_dir: Path, cache: Path, freeze_path: Path, output: Path, workers: int = 1) -> dict:
    """Score 2025-26 once with the settings and the code of the freeze, and add 2026-27 as a report."""
    from .recalibration_study import provenance

    freeze = json.loads(freeze_path.read_text(encoding="utf-8"))
    if freeze["code_sha256"] != code_hash():
        raise ValueError("The code differs from the frozen development run")
    if any(json.loads(m.read_text(encoding="utf-8"))["status"] == "completed"
           for m in (freeze_path.with_name(MARKER), cache / MARKER) if m.exists()):
        raise ValueError("The holdout has already been scored")
    rows, coverage = cached_rows(cache, data_dir, CURRENT)
    settings, chain = freeze["settings"], (*CHAIN, HOLDOUT, CURRENT)
    games = games_of(data_dir, CURRENT)
    by_id = {g.game_id: g for g in games}
    margins = read_margins(margins_dir, range(FIRST_CHRONOLOGICAL, HOLDOUT + 1), by_id)
    margins += read_journal_margins(data_dir, by_id)
    spreads = read_spreads(data_dir, games, HOLDOUT)
    if inputs_hash(margins_dir, spreads, games) != freeze["development_inputs_sha256"]:
        raise ValueError("The margins or the spreads differ from the frozen development run")
    run = analyse(rows, games, margins, spreads, settings, freeze["units"], chain, freeze["accepted"], workers)
    if scores_hash(run, rows) != freeze["development_scores_sha256"]:
        raise ValueError("The development scores do not repeat; the holdout was not scored")
    print("Development repeated; scoring 2025-26 once", flush=True)
    markers = claim_holdout(freeze_path, cache, output)
    label = period_label(HOLDOUT)
    position = position_table(rows, run["position"], rows["season"] == HOLDOUT, label)
    allowed = {t: bool(freeze["accepted"][t] and not_against(position, t)) for t in TARGETS}
    position += position_table(rows, run["position"], rows["season"] == CURRENT, period_label(CURRENT))
    chosen = chosen_forecast(run, freeze["model"], allowed)
    parts = [period_tables(rows, games, margins, run, settings, freeze, allowed, (s,), period_label(s), workers)
             for s in (HOLDOUT, CURRENT)]
    tables = {name: parts[0][name] + parts[1][name] for name in parts[0]}
    if tables["lineups"]:
        tables["ranges_nothing_typed"] = [row for s in (HOLDOUT, CURRENT) for row in as_shown(
            rows, run, chosen, freeze["lineup"], freeze, (s,), period_label(s))]
    blowouts = blowout_tables(rows, run, chosen, chain, (*DEVELOPMENT, HOLDOUT), {label: (HOLDOUT,)}, workers)
    found = blowouts.pop("corrections")
    corrections = correction_table(rows, found, (HOLDOUT,), label)
    final = {
        "position": allowed, "model": {t: chosen[t]["name"] for t in TARGETS}, "lineup": freeze["lineup"],
        "ranges": {r["target"]: bool(RANGE_LIMITS[0] <= r["held"] <= RANGE_LIMITS[1]) for r in parts[0]["ranges"]
                   if r["forecast_fifth"] == "all"},
        "chances": {str(k): v and freeze["chances"][str(k)] for k, v in _holdout_chances(parts[0]["chances"]).items()},
        "corrections": {name: {t: bool(ok and next(r for r in corrections if r["correction"] == name and r["target"] == t)
                                       ["difference"] <= 0) for t, ok in found.items()}
                        for name, found in freeze["corrections"].items()}}
    write_output(output, {
        "position.csv": position, **_csvs(tables), **_csvs(blowouts), "corrections.csv": corrections,
        "summary.json": {"final": final, "shapes": {t: {str(s): [float(v) for v in chosen[t]["shape"][s]]
                                                        for s in (HOLDOUT, CURRENT)} for t in TARGETS}, "freeze": str(freeze_path), "code_sha256": freeze["code_sha256"],
                         "margins_sha256": hashlib.sha256((margins_dir / f"G_{HOLDOUT}.json").read_bytes()).hexdigest(),
                         "coverage": coverage, "provenance": provenance(__file__)}})
    for marker in markers:
        body = json.loads(marker.read_text(encoding="utf-8"))
        marker.write_text(json.dumps(body | {"status": "completed", "completed_utc": datetime.now(UTC).isoformat()}),
                          encoding="utf-8")
    print("Final:", json.dumps(final), flush=True)
    return final


def _holdout_chances(rows: Sequence[Mapping]) -> dict[int, bool]:
    return {row["limit"]: bool(row["difference"] <= 0 and abs(row["gap"]) <= GAP_HOLDOUT) for row in rows}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    stages = parser.add_subparsers(dest="stage", required=True)
    for name in ("develop", "holdout"):
        stage = stages.add_parser(name)
        for argument in ("--data-dir", "--props-freeze", "--props-a2", "--margins", "--cache", "--output",
                         *(("--freeze",) if name == "holdout" else ())):
            stage.add_argument(argument, type=Path, required=True)
        stage.add_argument("--workers", type=int, default=1, help="processes")
    args = parser.parse_args(argv)
    data_dir, output, cache = args.data_dir.resolve(), args.output.resolve(), args.cache.resolve()
    if any(path.is_relative_to(data_dir) for path in (output, cache)):
        raise ValueError("Outputs and the cache must lie outside the data directory")
    if output.exists():
        raise ValueError(f"{output} already exists")
    from threadpoolctl import threadpool_limits

    with threadpool_limits(limits=1):
        if args.stage == "develop":
            develop(data_dir, args.props_freeze.resolve(), args.props_a2.resolve(), args.margins.resolve(), cache, output,
                    args.workers)
        else:
            holdout(data_dir, args.margins.resolve(), cache, args.freeze.resolve(), output, args.workers)
    print("Written to", output, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
