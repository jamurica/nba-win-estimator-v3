"""Stage 8b, Part A2: an honest P(over) for points and PRA? Research only (docs/PLAYER_PROPS_SHAPE_PROTOCOL.md).

``develop`` looks for the cause of the P(over) gap, fits two corrections of V3's count distribution on earlier seasons
and applies the rule on 2022-23 to 2024-25. ``clean`` scores 2025-26 (reused) and 2026-27 (clean) once with exactly
that freeze and code. All lines are synthetic: nothing here is a betting edge.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from .market_history_metrics import holm
from .player_props_data import STATS, build_rows, load_matches, snapshot_hashes
from .player_props_models import (
    SEED,
    SETS,
    SUPPORT,
    chronological,
    crps,
    dispersions,
    distribution,
    fit_dispersion,
    stat,
)
from .player_props_study import (
    CODE_FILES,
    DEVELOPMENT,
    DEVELOPMENT_CHAIN,
    HOLDOUT,
    MARKER,
    block_test,
    claim_holdout,
    groups,
    over_table,
    period_label,
    pit_bins,
    report_period,
)

CLEAN = 2027
CORRECTED = ("PTS", "PRA")
CORRECTIONS = ("S1", "S2")  # the simpler one first
PRESENT = "Present V3"
DISTANCES = (-3.5, -1.5, -0.5, 0.5, 1.5, 3.5)
KNOTS = np.linspace(0, 1, 11)
GRID = np.round(np.arange(-1000, 2001) / 100, 2)
EARLY_EXIT = 0.5
RULE_P = 0.05
MAX_GAP = 0.010
MAX_GROUP_GAP = 0.020
MAX_CRPS = 0.001
CLIP = 1e-6
ROWS_AT_ONCE = 4096
FILES = (*CODE_FILES, "player_props_shape.py", "current_data.py", "daily_forecast.py", "source_state.py", "v40_data.py")
SPENT = "clean_test_scored.json"  # beside the Part A freeze, whatever cache is used

Shape = tuple[float, float]


# --- Distributions ---------------------------------------------------------------------------------------------


def spread(mu: np.ndarray, shape: Shape) -> np.ndarray:
    """sigma of present V3 at the expected value mu."""
    return np.sqrt(mu + shape[0] * mu ** shape[1])


def present_cdf(mu: np.ndarray, shape: Shape, top: int) -> np.ndarray:
    return np.minimum(np.cumsum(distribution(mu, *shape, top), axis=1), 1.0)


def pit_curve(cdf: np.ndarray, y: np.ndarray, levels: np.ndarray) -> np.ndarray:
    """Mean non-randomised PIT distribution function of counts at ``levels``."""
    index = np.arange(len(y))
    high = cdf[index, y]
    low = np.where(y > 0, cdf[index, np.maximum(y - 1, 0)], 0.0)
    width = np.maximum(high - low, 1e-12)
    return np.asarray([np.clip((u - low) / width, 0, 1).mean() for u in levels])


def fit_s1(mu: np.ndarray, y: np.ndarray, shape: Shape, top: int) -> np.ndarray:
    """The nine points of G: how often outcomes fell below each tenth of the forecast distribution."""
    return pit_curve(present_cdf(mu, shape, top), y, KNOTS[1:-1])


def apply_s1(points: np.ndarray, mu: np.ndarray, shape: Shape, top: int) -> np.ndarray:
    from scipy.interpolate import PchipInterpolator

    curve = PchipInterpolator(KNOTS, np.concatenate([[0.0], points, [1.0]]))
    cdf = np.clip(curve(present_cdf(mu, shape, top)), 0.0, 1.0)
    cdf[:, -1] = 1.0
    return np.maximum.accumulate(cdf, axis=1)


def fit_s2(mu: np.ndarray, y: np.ndarray, shape: Shape) -> np.ndarray:
    """H on GRID: the distribution function of standardised residuals, each count spread over (y - 0.5, y + 0.5)."""
    sigma, total = spread(mu, shape), np.zeros(len(GRID))
    for start in range(0, len(mu), ROWS_AT_ONCE):
        part = slice(start, start + ROWS_AT_ONCE)
        value = GRID[None, :] * sigma[part, None] + mu[part, None] - y[part, None] + 0.5
        total += np.clip(value, 0, 1).sum(axis=0)
    return total / len(mu)


def apply_s2(curve: np.ndarray, mu: np.ndarray, shape: Shape, top: int) -> np.ndarray:
    x = np.arange(top + 1, dtype=float)
    points = (x[None, :] + 0.5 - mu[:, None]) / spread(mu, shape)[:, None]
    cdf = np.interp(points, GRID, curve, left=0.0, right=1.0)
    cdf[:, -1] = 1.0
    return cdf


def fit_correction(name: str, mu: np.ndarray, y: np.ndarray, shape: Shape, top: int) -> np.ndarray:
    return fit_s1(mu, y, shape, top) if name == "S1" else fit_s2(mu, y, shape)


def apply_correction(name: str, fitted: np.ndarray, mu: np.ndarray, shape: Shape, top: int) -> np.ndarray:
    return apply_s1(fitted, mu, shape, top) if name == "S1" else apply_s2(fitted, mu, shape, top)


# --- Lines -----------------------------------------------------------------------------------------------------


def median_of(cdf: np.ndarray) -> np.ndarray:
    return np.argmax(cdf >= 0.5 - 1e-12, axis=1)


def lines_around(cdf: np.ndarray) -> np.ndarray:
    return median_of(cdf)[:, None] + np.asarray(DISTANCES)[None, :]


def line_scores(cdf: np.ndarray, y: np.ndarray, lines: np.ndarray) -> dict[str, np.ndarray]:
    """P(over) of one model on the lines, and the means per player-game over its positive lines."""
    usable = lines > 0
    floor = np.maximum(np.floor(lines).astype(int), 0)
    p = 1 - np.take_along_axis(cdf, floor, axis=1)
    over = (y[:, None] > lines).astype(float)
    clipped = np.clip(p, CLIP, 1 - CLIP)
    loss = -(over * np.log(clipped) + (1 - over) * np.log1p(-clipped))
    count = usable.sum(axis=1)

    def mean(values: np.ndarray) -> np.ndarray:
        return np.where(usable, values, 0.0).sum(axis=1) / count

    return {"p": p, "over": over, "usable": usable, "loss": mean(loss), "gap": mean(over - p),
            "over_rate": mean(over), "p_over": mean(p)}


def date_error(days: np.ndarray, values: np.ndarray) -> float:
    """Standard error of a mean with dates as clusters."""
    _, position = np.unique(days, return_inverse=True)
    return float(np.sqrt(np.sum(np.bincount(position, weights=values - values.mean()) ** 2)) / len(values))


# --- One target and information set ----------------------------------------------------------------------------


def earlier(rows: Mapping, season: int) -> np.ndarray:
    return (rows["season"] >= DEVELOPMENT_CHAIN[1]) & (rows["season"] < season)


def fit_cell(rows: Mapping, mu: np.ndarray, target: str, shape: Shape, season: int) -> dict[str, np.ndarray]:
    """Both corrections of one scored season, on the V3 forecasts of 2020-21 to the season before."""
    fit = earlier(rows, season)
    y = rows["y"][fit, stat(target)].astype(int)
    return {name: fit_correction(name, mu[fit], y, shape, SUPPORT[target]) for name in CORRECTIONS}


def score_cell(rows: Mapping, mu: np.ndarray, target: str, shapes: Mapping[int, Shape],
               fits: Mapping[int, Mapping[str, np.ndarray]] | None) -> dict:
    """Every model of one cell on ``rows``: distribution scores and the line scores the protocol asks for.

    Without ``fits`` only present V3 is scored, on its own lines.
    """
    y, top = rows["y"][:, stat(target)].astype(int), SUPPORT[target]
    names = (PRESENT, *CORRECTIONS) if fits else (PRESENT,)
    cdfs = {name: np.zeros((len(y), top + 1)) for name in names}
    for season, shape in shapes.items():
        own = rows["season"] == season
        cdfs[PRESENT][own] = present_cdf(mu[own], shape, top)
        for name in names[1:]:
            cdfs[name][own] = apply_correction(name, fits[season][name], mu[own], shape, top)
    result = {"y": y, "mu": mu, "models": {}, "lines": {}}
    x = np.arange(top + 1)
    for name, cdf in cdfs.items():
        low, high = (np.argmax(cdf >= level - 1e-12, axis=1) for level in (0.1, 0.9))
        index = np.arange(len(y))
        below = np.where(low > 0, cdf[index, np.maximum(low - 1, 0)], 0.0)
        result["models"][name] = {
            "crps": crps(cdf, y), "median": median_of(cdf), "mean": np.diff(cdf, axis=1, prepend=0.0) @ x,
            "inside": ((y >= low) & (y <= high)).astype(float), "expected_inside": cdf[index, high] - below,
            "pit": pit_bins(cdf, y)}
        lines = lines_around(cdf)
        result["lines"][(name, name)] = line_scores(cdf, y, lines)
        if name != PRESENT:
            result["lines"][(PRESENT, name)] = line_scores(cdfs[PRESENT], y, lines)
    return result


# --- Step 1: the cause -----------------------------------------------------------------------------------------


def implied_third_moment(mu: np.ndarray, shape: Shape, top: int) -> np.ndarray:
    x, out = np.arange(top + 1, dtype=float), np.zeros(len(mu))
    for start in range(0, len(mu), ROWS_AT_ONCE):
        part = slice(start, start + ROWS_AT_ONCE)
        z = (x[None, :] - mu[part, None]) / spread(mu[part], shape)[:, None]
        out[part] = np.sum(distribution(mu[part], *shape, top) * z ** 3, axis=1)
    return out


def in_sample_gap(mu: np.ndarray, y: np.ndarray, top: int) -> dict:
    """The gap after the mean is scaled to the outcomes and the dispersion refitted on the same rows."""
    scale = float(y.sum() / mu.sum())
    shape = fit_dispersion(mu * scale, y)
    cdf = present_cdf(mu * scale, shape, top)
    return {"rows": len(y), "scale": scale, "gap": float(line_scores(cdf, y, lines_around(cdf))["gap"].mean())}


def cause(rows: Mapping, mu: np.ndarray, target: str, shapes: Mapping[int, Shape], cell: Mapping) -> dict:
    """The six checks of step 1 for one target and information set."""
    y, top = cell["y"], SUPPORT[target]
    rng = np.random.default_rng(SEED)
    drawn = np.zeros(len(y), dtype=int)
    z, implied = np.zeros(len(y)), np.zeros(len(y))
    simulated = np.zeros(len(y))
    for season, shape in shapes.items():
        own = rows["season"] == season
        cdf = present_cdf(mu[own], shape, top)
        drawn[own] = np.minimum((cdf < rng.random(own.sum())[:, None]).sum(axis=1), top)
        simulated[own] = line_scores(cdf, drawn[own], lines_around(cdf))["gap"]
        z[own] = (y[own] - mu[own]) / spread(mu[own], shape)
        implied[own] = implied_third_moment(mu[own], shape, top)
    early = rows["minutes"] < EARLY_EXIT * rows["expected"]
    everything, without = in_sample_gap(mu, y, top), in_sample_gap(mu[~early], y[~early], top)
    fifth = np.minimum((np.argsort(np.argsort(mu, kind="stable"), kind="stable") * 5) // len(mu), 4)
    gap = cell["lines"][(PRESENT, PRESENT)]["gap"]
    removed = 1 - without["gap"] / everything["gap"] if everything["gap"] else 0.0
    skewed = float(np.mean(z ** 3)) < float(implied.mean())
    if target not in CORRECTED:
        reading = "calibrated in Part A, shown for contrast"
    elif removed > 0.5:
        reading = "early exits"
    elif skewed:
        reading = "skew: the outcomes are less skewed than the negative binomial"
    else:
        reading = "not identified"
    return {"target": target, "player_games": len(y), "gap": float(gap.mean()), "simulated_gap": float(simulated.mean()),
            "simulated_gap_error": date_error(rows["day"], simulated), "bias": float(np.mean(y - mu)),
            **{f"bias_fifth_{k + 1}": float(np.mean((y - mu)[fifth == k])) for k in range(5)},
            "mean_z2": float(np.mean(z ** 2)), "mean_z3": float(np.mean(z ** 3)),
            "implied_z3": float(implied.mean()), "early_exit_share": float(early.mean()),
            "in_sample_gap": everything["gap"], "in_sample_gap_without_early_exits": without["gap"],
            "removed_by_early_exits": removed, "reading": reading}


# --- Tables and the rule ---------------------------------------------------------------------------------------


def minute_groups(rows: Mapping) -> dict[str, np.ndarray]:
    return groups(rows)["expected minutes"]


def primary_rows(rows: Mapping, cells: Mapping, period: str, role: str) -> list[dict]:
    """Correction minus present V3 on the correction's own lines."""
    out = []
    for (information, target), cell in cells.items():
        if target not in CORRECTED:
            continue
        for name in CORRECTIONS:
            own, base = cell["lines"][(name, name)], cell["lines"][(PRESENT, name)]
            test = block_test(rows["day"], own["loss"] - base["loss"])
            score, before = (float(cell["models"][m]["crps"].mean()) for m in (name, PRESENT))
            row = {"period": period, "role": role, "information": information, "target": target, "correction": name,
                   "player_games": len(own["loss"]), "present_log_loss": float(base["loss"].mean()),
                   "log_loss": float(own["loss"].mean()), **test,
                   "date_error": date_error(rows["day"], own["loss"] - base["loss"]),
                   "over_rate": float(own["over_rate"].mean()), "p_over": float(own["p_over"].mean()),
                   "gap": float(own["gap"].mean()), "gap_error": date_error(rows["day"], own["gap"]),
                   "present_gap": float(base["gap"].mean()), "present_crps": before, "crps": score,
                   "crps_change": score / before - 1}
            for label, mask in minute_groups(rows).items():
                row[f"gap {label}"] = float(own["gap"][mask].mean()) if mask.any() else None
            out.append(row)
    return out


def checks(row: Mapping) -> dict[str, bool]:
    """The four conditions of the rule for one correction, target and information set."""
    found = [value for key, value in row.items() if key.startswith("gap ") and value is not None]
    return {"log loss": bool(row["difference"] < 0 and row["p_holm"] is not None and row["p_holm"] < RULE_P),
            "average gap": abs(row["gap"]) <= MAX_GAP, "group gaps": all(abs(v) <= MAX_GROUP_GAP for v in found),
            "CRPS": row["crps_change"] <= MAX_CRPS}


def decide(rows: Sequence[dict]) -> dict:
    """Apply the pre-registered rule on pooled development and add Holm p and the checks to the rows."""
    for row, adjusted in zip(rows, holm([row["p"] for row in rows]), strict=True):
        row["p_holm"] = adjusted
    decision: dict = {}
    for row in rows:
        passed = checks(row)
        row["accepted"] = all(passed.values())
        entry = decision.setdefault(row["information"], {}).setdefault(row["target"], {"chosen": None, "failed": {}})
        if row["accepted"]:
            entry["chosen"] = min([row["correction"], *([entry["chosen"]] if entry["chosen"] else [])],
                                  key=CORRECTIONS.index)
        else:
            entry["failed"][row["correction"]] = [name for name, ok in passed.items() if not ok]
    return decision


def gap_rows(rows: Mapping, cells: Mapping, period: str) -> list[dict]:
    """Actual and forecast over rate of every model on its own lines, by distance and by expected minutes."""
    out = []
    parts = {"all": np.ones(len(rows["day"]), dtype=bool), **minute_groups(rows)}
    for (information, target), cell in cells.items():
        for (name, around), found in cell["lines"].items():
            if name != around:
                continue
            for label, mask in parts.items():
                if not mask.any():
                    continue
                for position, distance in ((None, "all"), *enumerate(DISTANCES)):
                    if position is None:
                        over, p = found["over_rate"][mask], found["p_over"][mask]
                        lines = int(found["usable"][mask].sum())
                    else:
                        keep = mask & found["usable"][:, position]
                        over, p, lines = found["over"][keep, position], found["p"][keep, position], int(keep.sum())
                    if lines:
                        out.append({"period": period, "information": information, "target": target, "model": name,
                                    "expected_minutes": label, "distance": distance, "player_games": int(mask.sum()),
                                    "lines": lines, "over_rate": float(over.mean()), "p_over": float(p.mean()),
                                    "gap": float(over.mean() - p.mean())})
    return out


def reliability_rows(rows: Mapping, cells: Mapping, period: str) -> tuple[list[dict], list[dict]]:
    """Secondary scores per model, and P(over) in ten bins for everyone and for 32 or more expected minutes."""
    secondary, bins = [], []
    parts = {"all": np.ones(len(rows["day"]), dtype=bool), "32+": rows["expected"] >= 32}
    for (information, target), cell in cells.items():
        for name, model in cell["models"].items():
            found = cell["lines"][(name, name)]
            for label, mask in parts.items():
                keep = found["usable"] & mask[:, None]
                table, inside = over_table(found["p"][keep], found["over"][keep])
                where = {"period": period, "information": information, "target": target, "model": name,
                         "expected_minutes": label}
                bins += [where | row for row in inside]
                secondary.append(where | {
                    "player_games": int(mask.sum()), "crps": float(model["crps"][mask].mean()),
                    "mae_median": float(np.abs(cell["y"] - model["median"])[mask].mean()),
                    "mean_minus_actual": float((model["mean"] - cell["y"])[mask].mean()),
                    "coverage_80": float(model["inside"][mask].mean()),
                    "model_expected_coverage": float(model["expected_inside"][mask].mean()),
                    **{f"over_{key}": value for key, value in table.items()},
                    **({f"pit_{k + 1}": float(v) for k, v in enumerate(model["pit"])} if label == "all" else {})})
    return secondary, bins


def period_tables(rows: Mapping, means: Mapping, shapes: Mapping, fits: Mapping, seasons: Sequence[int], period: str,
                  role: str) -> dict:
    """Every table of one period; pooled and per season for the primary comparison."""
    keep = np.isin(rows["season"], seasons)
    chosen = {key: value[keep] for key, value in rows.items()}
    cells = {}
    for information in SETS:
        for target in STATS:
            cells[(information, target)] = score_cell(
                chosen, means[(information, "V3", target)][keep], target,
                {s: shapes[(information, "V3", target, s)] for s in seasons},
                {s: fits[(information, target, s)] for s in seasons} if target in CORRECTED else None)
    primary = primary_rows(chosen, cells, period, role)
    secondary, bins = reliability_rows(chosen, cells, period)
    return {"rows": chosen, "cells": cells, "primary": primary, "gaps": gap_rows(chosen, cells, period),
            "secondary": secondary, "reliability": bins}


def scores_hash(cells: Mapping) -> str:
    digest = hashlib.sha256()
    for key in sorted(cells):
        cell = cells[key]
        for name in sorted(cell["models"]):
            digest.update(np.round(cell["models"][name]["crps"], 9).tobytes())
            digest.update(np.round(cell["lines"][(name, name)]["loss"], 9).tobytes())
    return digest.hexdigest()


# --- Stages ----------------------------------------------------------------------------------------------------


def code_hash(folder: Path | None = None) -> str:
    folder = folder or Path(__file__).resolve().parent
    digest = hashlib.sha256()
    for name in FILES:
        digest.update((folder / name).read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()


def cached_rows(cache: Path, data_dir: Path, last_season: int, *, coach_is_absence: bool) -> tuple[dict, dict]:
    """Feature rows under one absence definition, cached by the data code, the snapshots and the last season."""
    module = (Path(__file__).resolve().parent / CODE_FILES[0]).read_bytes().replace(b"\r\n", b"\n")
    sources = json.dumps(snapshot_hashes(data_dir, last_season), sort_keys=True).encode()
    if last_season >= CLEAN:
        from .daily_forecast import CURRENT_OUTPUT
        from .source_state import STATE_FILE

        sources += (data_dir / CURRENT_OUTPUT / STATE_FILE).read_bytes()
    key = hashlib.sha256(module + sources).hexdigest()[:16]
    path = cache / f"rows_{last_season}_{'any' if coach_is_absence else 'reported'}_{key}.npz"
    if path.is_file():
        with np.load(path, allow_pickle=False) as found:
            rows = {name: found[name] for name in found.files}
        return rows, json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    matches, coverage = load_matches(data_dir, last_season, prospective=last_season >= CLEAN)
    rows = build_rows(matches, coach_is_absence=coach_is_absence)
    coverage = json.loads(json.dumps(coverage))
    coverage["last_game"] = max(m.day for m in matches).isoformat()
    coverage["last_game_with_box"] = max(m.day for m in matches if m.boxes).isoformat()
    cache.mkdir(parents=True, exist_ok=True)
    path.with_suffix(".json").write_text(json.dumps(coverage), encoding="utf-8")
    np.savez_compressed(path, **rows)
    return rows, coverage


def forecasts(rows: Mapping, settings: Mapping, seasons: Sequence[int], workers: int) -> tuple[dict, dict, dict]:
    """V3 means, the present dispersion per scored season, and both corrections per scored season."""
    means, _, _ = chronological(rows, settings, seasons, workers)
    means = {key: value for key, value in means.items() if key[1] == "V3"}
    scored = [s for s in seasons if s >= DEVELOPMENT[0]]
    shapes = dispersions(rows, means, scored, workers)
    fits = {(information, target, s): fit_cell(rows, means[(information, "V3", target)], target,
                                               shapes[(information, "V3", target, s)], s)
            for information in SETS for target in CORRECTED for s in scored}
    return means, shapes, fits


def definition_change(old_rows: Mapping, new_rows: Mapping, old: Mapping, new: Mapping, old_shapes: Mapping,
                      new_shapes: Mapping, seasons: Sequence[int], period: str) -> list[dict]:
    """CRPS of V3 Known absences under the new and the Part A definition of an absent teammate."""
    if not all(np.array_equal(old_rows[k], new_rows[k]) for k in ("game_id", "athlete", "y")):
        raise ValueError("The two definitions must give the same player-games")
    keep = np.isin(old_rows["season"], seasons)
    changed = old_rows["known_delta"] != new_rows["known_delta"]
    out = []
    for target in STATS:
        y, top, key = old_rows["y"][:, stat(target)].astype(int), SUPPORT[target], (SETS[1], "V3", target)
        values = []
        for means, shapes in ((old, old_shapes), (new, new_shapes)):
            score = np.zeros(len(y))
            for s in seasons:
                own = old_rows["season"] == s
                score[own] = crps(present_cdf(means[key][own], shapes[(*key, s)], top), y[own])
            values.append(score[keep])
        out.append({"period": period, "target": target, "player_games": int(keep.sum()),
                    "rows_with_changed_features": float(changed[keep].mean()), "old_crps": float(values[0].mean()),
                    "new_crps": float(values[1].mean()), "change": float(values[1].mean() / values[0].mean() - 1),
                    **block_test(old_rows["day"][keep], values[1] - values[0])})
    return out


def correction_rows(fits: Mapping, shapes: Mapping) -> list[dict]:
    """The nine points of S1 and the quantiles of S2's residual curve, per fit."""
    out = []
    for (information, target, season), found in fits.items():
        a, b = shapes[(information, "V3", target, season)]
        where = {"information": information, "target": target, "season": period_label(season), "a": a, "b": b}
        out.append(where | {"correction": "S1", **{f"at_{u:.1f}": float(v) for u, v in
                                                  zip(KNOTS[1:-1], found["S1"], strict=True)}})
        out.append(where | {"correction": "S2", **{f"at_{u:.1f}": float(np.interp(u, found["S2"], GRID))
                                                  for u in KNOTS[1:-1]}})
    return out


def write_output(output: Path, tables: Mapping[str, object]) -> None:
    from .recalibration_study import _csv
    from .v31_experiment import _new_directory, _write_json

    with _new_directory(output) as pending:
        for name, value in tables.items():
            (_write_json if name.endswith(".json") else _csv)(pending / name, value)


def season_tables(rows, means, shapes, fits, seasons, role) -> dict[str, list[dict]]:
    out = {"primary": [], "gaps": []}
    for season in seasons:
        found = period_tables(rows, means, shapes, fits, (season,), period_label(season), role)
        for name in out:
            out[name] += found[name]
    return out


def develop(data_dir: Path, cache: Path, part_a: Path, output: Path, workers: int = 1) -> dict:
    from .recalibration_study import provenance

    frozen = json.loads(part_a.read_text(encoding="utf-8"))
    settings = frozen["settings"]
    old_rows, _ = cached_rows(cache, data_dir, max(DEVELOPMENT), coach_is_absence=True)
    old_means, old_minutes, _ = chronological(old_rows, settings, DEVELOPMENT_CHAIN, workers)
    old_shapes = dispersions(old_rows, old_means, DEVELOPMENT, workers)
    again = report_period(old_rows, old_means, old_minutes, old_shapes, DEVELOPMENT, "development pooled",
                          "development", True)
    if again["crps_sha256"] != frozen["development_crps_sha256"]:
        raise ValueError("Part A does not reproduce")
    print("Part A reproduced", flush=True)
    rows, coverage = cached_rows(cache, data_dir, max(DEVELOPMENT), coach_is_absence=False)
    if rows["season"].max() > max(DEVELOPMENT):
        raise ValueError("A season after development was loaded")
    means, shapes, fits = forecasts(rows, settings, DEVELOPMENT_CHAIN, workers)
    tables = period_tables(rows, means, shapes, fits, DEVELOPMENT, "development pooled", "development")
    causes = []
    for (information, target), cell in tables["cells"].items():
        keep = np.isin(rows["season"], DEVELOPMENT)
        found = cause(tables["rows"], means[(information, "V3", target)][keep], target,
                      {s: shapes[(information, "V3", target, s)] for s in DEVELOPMENT}, cell)
        causes.append({"information": information} | found)
    if any(abs(row["simulated_gap"]) > 0.005 for row in causes):
        raise ValueError("Outcomes drawn from the forecast itself show a gap: the evaluation is wrong")
    decision = decide(tables["primary"])
    freeze = {"settings": settings, "part_a_freeze_sha256": hashlib.sha256(part_a.read_bytes()).hexdigest(),
              "code_sha256": code_hash(), "provenance": provenance(__file__), "decision": decision,
              "development_scores_sha256": scores_hash(tables["cells"]), "coverage": coverage,
              "created_utc": datetime.now(UTC).isoformat()}
    seasons = season_tables(rows, means, shapes, fits, DEVELOPMENT, "development")
    write_output(output, {
        "primary.csv": tables["primary"] + seasons["primary"],
        "cause.csv": causes, "gaps.csv": tables["gaps"] + seasons["gaps"], "secondary.csv": tables["secondary"],
        "reliability.csv": tables["reliability"], "corrections.csv": correction_rows(fits, shapes),
        "definition_change.csv": definition_change(old_rows, rows, old_means, means, old_shapes, shapes, DEVELOPMENT,
                                                   "development pooled"),
        "decision.json": decision, "freeze.json": freeze})
    print("Decision:", json.dumps(decision), flush=True)
    return tables | {"decision": decision}


def clean(data_dir: Path, cache: Path, part_a: Path, freeze_path: Path, output: Path, workers: int = 1,
          check_only: bool = False) -> None:
    """Score 2025-26 (reused) and 2026-27 (clean) once, with the code and the settings of the freeze.

    ``check_only`` stops before the scoring: it shows how complete the seasons are and no result.
    """
    from .recalibration_study import provenance

    freeze = json.loads(freeze_path.read_text(encoding="utf-8"))
    if freeze["code_sha256"] != code_hash():
        raise ValueError("The code differs from the frozen development run")
    if freeze["part_a_freeze_sha256"] != hashlib.sha256(part_a.read_bytes()).hexdigest():
        raise ValueError("The Part A freeze differs from the one of the development run")
    if any(json.loads(m.read_text(encoding="utf-8"))["status"] == "completed"
           for m in (freeze_path.with_name(MARKER), cache / MARKER, part_a.with_name(SPENT)) if m.exists()):
        raise ValueError("The clean test has already been scored")
    chain = (*DEVELOPMENT_CHAIN, HOLDOUT, CLEAN)
    rows, coverage = cached_rows(cache, data_dir, CLEAN, coach_is_absence=False)
    print("Coverage:", json.dumps({k: v for k, v in coverage.items() if k not in map(str, DEVELOPMENT_CHAIN)}),
          "player-games:", {int(s): int((rows["season"] == s).sum()) for s in np.unique(rows["season"])}, flush=True)
    if check_only:
        return
    means, shapes, fits = forecasts(rows, freeze["settings"], chain, workers)
    again = period_tables(rows, means, shapes, fits, DEVELOPMENT, "development pooled", "development")
    if scores_hash(again["cells"]) != freeze["development_scores_sha256"]:
        raise ValueError("The development scores do not reproduce; nothing was scored")
    print("Development reproduced; scoring 2025-26 and 2026-27 once", flush=True)
    markers = [*claim_holdout(freeze_path, cache, output), part_a.with_name(SPENT)]
    markers[-1].write_text(markers[0].read_text(encoding="utf-8"), encoding="utf-8")
    found = [period_tables(rows, means, shapes, fits, (s,), period_label(s), role)
             for s, role in ((HOLDOUT, "reused holdout"), (CLEAN, "clean test"))]
    write_output(output, {
        **{f"{name}.csv": [row for item in found for row in item[name]]
           for name in ("primary", "gaps", "secondary", "reliability")},
        "corrections.csv": correction_rows(fits, shapes),
        "summary.json": {"freeze": str(freeze_path), "decision": freeze["decision"], "coverage": coverage,
                         "code_sha256": freeze["code_sha256"], "provenance": provenance(__file__),
                         "player_games": {period_label(int(s)): int((rows["season"] == s).sum())
                                          for s in np.unique(rows["season"])}}})
    for marker in markers:
        body = json.loads(marker.read_text(encoding="utf-8"))
        marker.write_text(json.dumps(body | {"status": "completed", "completed_utc": datetime.now(UTC).isoformat()}),
                          encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    stages = parser.add_subparsers(dest="stage", required=True)
    for name in ("develop", "clean"):
        stage = stages.add_parser(name)
        for argument in ("--data-dir", "--cache", "--part-a", "--output", *(("--freeze",) if name == "clean" else ())):
            stage.add_argument(argument, type=Path, required=True)
        stage.add_argument("--workers", type=int, default=1, help="processes, at most one per target")
        if name == "clean":
            stage.add_argument("--check-only", action="store_true", help="show the coverage and score nothing")
    args = parser.parse_args(argv)
    data_dir, output, cache = args.data_dir.resolve(), args.output.resolve(), args.cache.resolve()
    if any(path.is_relative_to(data_dir) for path in (output, cache)):
        raise ValueError("Outputs and the cache must lie outside the data directory")
    if output.exists():
        raise ValueError(f"{output} already exists")
    from threadpoolctl import threadpool_limits

    with threadpool_limits(limits=1):  # one thread keeps the boosting bit-identical between the two stages
        if args.stage == "develop":
            develop(data_dir, cache, args.part_a.resolve(), output, args.workers)
        else:
            clean(data_dir, cache, args.part_a.resolve(), args.freeze.resolve(), output, args.workers, args.check_only)
            if args.check_only:
                return 0
    print("Written to", output, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
