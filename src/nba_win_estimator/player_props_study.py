"""Stage 8b, Part A: can player props be forecast better than by simple averages? Research only.

``develop`` tunes on 2019-20 to 2021-22, scores 2022-23 to 2024-25 and writes ``freeze.json``. It never loads a
later game. ``holdout`` scores 2025-26 once with exactly that freeze and that code. See
docs/PLAYER_PROPS_PROTOCOL.md. There are no market prop lines here, and no result is a betting edge.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from .market_history_metrics import MIN_BLOCKS, holm, interval, two_sided_p
from .player_props_data import (
    EARLY_GAMES,
    PRIMARY,
    STATS,
    build_rows,
    load_matches,
    snapshot_hashes,
)
from .player_props_models import (
    CHUNK,
    SETS,
    SUPPORT,
    chronological,
    crps,
    dispersions,
    distribution,
    stat,
    tune_averages,
    tune_boosting,
)

DEVELOPMENT = (2023, 2024, 2025)
HOLDOUT = 2026
DEVELOPMENT_CHAIN = (2020, 2021, 2022, *DEVELOPMENT)
BLOCK_DAYS = 14
RESAMPLES = 2000
SEED = 2027
RULE_CHANGE = -0.01
RULE_P = 0.05
RULE_TARGETS = 2
SUSPICIOUS = -0.10
LINE_OFFSETS = (-1.5, -0.5, 0.5, 1.5)
BASELINE = (SETS[0], "Baseline")
VARIANTS = {SETS[0]: ("V1", "V3"), SETS[1]: ("V2", "V3")}
REFERENCES = ((SETS[0], "Season average"), (SETS[0], "Last-10 average"))
ORACLE = ("Oracle", "V1 with actual minutes")
CODE_FILES = ("player_props_data.py", "player_props_models.py", "player_props_study.py", "market_history_metrics.py",
              "q1_data.py")
MARKER = "holdout_scored.json"
LINE_LABEL = "synthetic line around the baseline median, not a market line"


def period_label(season: int) -> str:
    return f"{season - 1}-{str(season)[-2:]}"


# --- Statistics ------------------------------------------------------------------------------------------------


def block_test(days: np.ndarray, delta: np.ndarray) -> dict:
    """Mean, 95% interval and two-sided p over 14-day blocks, with the draws of ``market_history_metrics``."""
    keys, position = np.unique(np.asarray(days) // BLOCK_DAYS, return_inverse=True)
    result = {"difference": float(np.mean(delta)), "ci": None, "p": None, "blocks": len(keys)}
    if len(keys) < MIN_BLOCKS:
        return result
    totals = np.bincount(position, weights=delta)
    counts = np.bincount(position)
    sampled = np.random.default_rng(SEED).integers(len(keys), size=(RESAMPLES, len(keys)))
    draws = totals[sampled].sum(axis=1) / counts[sampled].sum(axis=1)
    return result | {"ci": interval(draws), "p": two_sided_p(draws)}


def pit_bins(cdf: np.ndarray, y: np.ndarray, bins: int = 10) -> np.ndarray:
    """Non-randomised PIT histogram for counts (Czado, Gneiting and Held 2009): shares that sum to 1."""
    index = np.arange(len(y))
    high = cdf[index, y]
    low = np.where(y > 0, cdf[index, np.maximum(y - 1, 0)], 0.0)
    edges = np.linspace(0, 1, bins + 1)[None, :]
    width = np.maximum(high - low, 1e-12)[:, None]
    filled = np.clip((edges - low[:, None]) / width, 0, 1)
    filled[:, -1] = 1.0
    return np.diff(filled, axis=1).mean(axis=0)


def over_table(p: np.ndarray, over: np.ndarray) -> tuple[dict, list[dict]]:
    """Brier score, log loss and calibration of P(over) with the reliability bins."""
    clipped = np.clip(p, 1e-6, 1 - 1e-6)
    label = np.minimum((p * 10).astype(int), 9)
    bins = []
    for k in range(10):
        inside = label == k
        if inside.any():
            bins.append({"bin": f"{k / 10:.1f}-{(k + 1) / 10:.1f}", "lines": int(inside.sum()),
                         "mean_p_over": float(p[inside].mean()), "over_rate": float(over[inside].mean())})
    error = sum(b["lines"] * abs(b["mean_p_over"] - b["over_rate"]) for b in bins) / len(p)
    return {"lines": len(p), "brier": float(np.mean((p - over) ** 2)),
            "log_loss": float(-np.mean(over * np.log(clipped) + (1 - over) * np.log1p(-clipped))),
            "calibration_error": float(error), "mean_p_over": float(p.mean()), "over_rate": float(over.mean())}, bins


# --- Scores per player-game ------------------------------------------------------------------------------------


def score_model(rows: Mapping, mean: np.ndarray, shapes: Mapping[int, tuple[float, float]], target: str,
                lines: np.ndarray | None) -> dict:
    """CRPS, median, 80% interval, PIT and P(over) of one model on its scored rows (``shapes`` per season)."""
    n = len(mean)
    y = rows["y"][:, stat(target)].astype(int)
    out = {"crps": np.zeros(n), "median": np.zeros(n), "inside": np.zeros(n), "expected_inside": np.zeros(n),
           "mu": np.asarray(mean, dtype=float), "y": y}
    if lines is not None:
        out["p_over"] = np.zeros((n, lines.shape[1]))
    pit = np.zeros(10)
    for season, (a, b) in shapes.items():
        chosen = np.flatnonzero(rows["season"] == season)
        for start in range(0, len(chosen), CHUNK):
            part = chosen[start:start + CHUNK]
            pmf = distribution(mean[part], a, b, SUPPORT[target])
            cdf = np.cumsum(pmf, axis=1)
            out["crps"][part] = crps(cdf, y[part])
            low, middle, high = (np.argmax(cdf >= level - 1e-12, axis=1) for level in (0.1, 0.5, 0.9))
            out["median"][part] = middle
            out["inside"][part] = (y[part] >= low) & (y[part] <= high)
            index = np.arange(len(part))
            below = np.where(low > 0, cdf[index, np.maximum(low - 1, 0)], 0.0)
            out["expected_inside"][part] = cdf[index, high] - below
            pit += pit_bins(cdf, y[part]) * len(part)
            if lines is not None:
                floor = np.floor(lines[part]).astype(int)
                for column in range(lines.shape[1]):
                    usable = floor[:, column] >= 0
                    out["p_over"][part, column] = np.where(
                        usable, 1 - cdf[index, np.maximum(floor[:, column], 0)], np.nan)
    out["pit"] = pit / n
    return out


def score_all(rows: Mapping, means: Mapping, shapes: Mapping, seasons: Sequence[int]) -> tuple[dict, dict]:
    """Scores of every model on the player-games of ``seasons``; the baseline median sets the synthetic lines."""
    keep = np.isin(rows["season"], seasons)
    chosen = {key: value[keep] for key, value in rows.items()}
    scores = {}
    for target in STATS:
        def run(key, lines, target=target):
            return score_model(chosen, means[(*key, target)][keep], {s: shapes[(*key, target, s)] for s in seasons},
                               target, lines)

        median = run(BASELINE, None)["median"]
        lines = median[:, None] + np.asarray(LINE_OFFSETS)[None, :]
        names = [BASELINE, *REFERENCES, *((i, v) for i in SETS for v in VARIANTS[i]), ORACLE]
        for key in names:
            scores[(*key, target)] = run(key, lines)
        scores[("lines", target)] = lines
    return chosen, scores


# --- Tables ----------------------------------------------------------------------------------------------------


def primary_table(rows: Mapping, scores: Mapping, period: str, role: str, decides: bool,
                  mask: np.ndarray | None = None) -> list[dict]:
    """CRPS of every variant minus the baseline with block intervals and Holm within each information set."""
    mask = np.ones(len(rows["day"]), dtype=bool) if mask is None else mask
    out = []
    for information in SETS:
        block = []
        for target in STATS:
            base = scores[(*BASELINE, target)]["crps"][mask]
            for variant in VARIANTS[information]:
                own = scores[(information, variant, target)]["crps"][mask]
                test = block_test(rows["day"][mask], own - base)
                block.append({"period": period, "role": role, "information": information, "variant": variant,
                              "target": target, "primary": target in PRIMARY, "player_games": int(mask.sum()),
                              "baseline_crps": float(base.mean()), "crps": float(own.mean()),
                              "change": float(own.mean() / base.mean() - 1), **test})
        family = [row for row in block if row["primary"]]
        for row, adjusted in zip(family, holm([row["p"] for row in family]), strict=True):
            row["p_holm" if decides else "p_holm_descriptive"] = adjusted
        for row, adjusted in zip(block, holm([row["p"] for row in block]), strict=True):
            row["p_holm_five_targets"] = adjusted
        if decides:
            for row in family:
                row["passes_target"] = passes(row)
        out += block
    return out


def passes(row: Mapping) -> bool:
    return bool(row["change"] <= RULE_CHANGE and row["p_holm"] is not None and row["p_holm"] < RULE_P)


def decide(rows: Sequence[Mapping]) -> dict:
    """The pre-registered rule on pooled development rows."""
    result = {}
    for information in SETS:
        found = {}
        for variant in VARIANTS[information]:
            hits = [r["target"] for r in rows if r["information"] == information and r["variant"] == variant
                    and r["primary"] and passes(r)]
            found[variant] = {"targets_passed": hits, "worth_pursuing": len(hits) >= RULE_TARGETS}
        result[information] = found
    basic, known = (any(v["worth_pursuing"] for v in result[i].values()) for i in SETS)
    if basic:
        reading = "a variant passes in Basic: a first version is possible without absences"
    elif known:
        reading = "a variant passes in Known absences only: useful only with absences entered before the forecast"
    else:
        reading = "no variant passes: stop this direction"
    suspicious = [f"{r['information']} {r['variant']} {r['target']}" for r in rows
                  if r["primary"] and r["change"] < SUSPICIOUS]
    return {"per_information_set": result, "reading": reading, "suspiciously_large": suspicious}


def secondary_table(rows: Mapping, scores: Mapping, period: str) -> tuple[list[dict], list[dict], list[dict]]:
    out, pits, reliability = [], [], []
    for target in STATS:
        lines = scores[("lines", target)]
        for key, value in scores.items():
            if key[0] == "lines" or key[2] != target:
                continue
            y = value["y"]
            positive = lines > 0
            over = (y[:, None] > lines)[positive].astype(float)
            table, bins = over_table(value["p_over"][positive], over)
            name = {"period": period, "target": target, "information": key[0], "model": key[1]}
            out.append(name | {
                "player_games": len(y), "crps": float(value["crps"].mean()),
                "mae_median": float(np.abs(y - value["median"]).mean()), "bias_mean": float((y - value["mu"]).mean()),
                "coverage_80": float(value["inside"].mean()),
                "model_expected_coverage": float(value["expected_inside"].mean()),
                **{f"over_{k}": v for k, v in table.items()}})
            pits.append(name | {f"bin_{i + 1}": float(v) for i, v in enumerate(value["pit"])})
            reliability += [name | {"line_type": LINE_LABEL} | b for b in bins]
    return out, pits, reliability


def groups(rows: Mapping) -> dict[str, dict[str, np.ndarray]]:
    e, move = rows["expected"], rows["move"]
    return {
        "expected minutes": {"20-24": e < 24, "24-28": (e >= 24) & (e < 28), "28-32": (e >= 28) & (e < 32),
                             "32+": e >= 32},
        "role": {"starter": rows["start_share"] >= 0.5, "bench": rows["start_share"] < 0.5},
        "missing teammates": {"none": rows["known_count"] == 0, "at least one": rows["known_count"] > 0},
        "season phase": {f"team games 1-{EARLY_GAMES}": rows["team_games"] < EARLY_GAMES,
                         "later": rows["team_games"] >= EARLY_GAMES},
        "new team": {"after an in-season trade": move == 1, "after an offseason move": move == 2, "neither": move == 0},
    }


def group_table(rows: Mapping, scores: Mapping, period: str) -> list[dict]:
    out = []
    for name, parts in groups(rows).items():
        for part, mask in parts.items():
            if not mask.any():
                continue
            for target in STATS:
                base = scores[(*BASELINE, target)]
                row = {"period": period, "group": name, "value": part, "target": target,
                       "player_games": int(mask.sum()), "baseline_crps": float(base["crps"][mask].mean()),
                       "baseline_bias": float((base["y"] - base["mu"])[mask].mean())}
                for information in SETS:
                    for variant in VARIANTS[information]:
                        own = scores[(information, variant, target)]
                        row[f"{information} {variant} change"] = float(
                            own["crps"][mask].mean() / base["crps"][mask].mean() - 1)
                        row[f"{information} {variant} bias"] = float((own["y"] - own["mu"])[mask].mean())
                out.append(row)
    return out


def information_value(rows: Mapping, scores: Mapping, period: str) -> list[dict]:
    """V3 with known absences minus V3 without them."""
    out = []
    for target in STATS:
        known, basic = (scores[(i, "V3", target)]["crps"] for i in (SETS[1], SETS[0]))
        out.append({"period": period, "target": target, "comparison": "V3 Known absences minus V3 Basic",
                    "change": float(known.mean() / basic.mean() - 1), **block_test(rows["day"], known - basic)})
    return out


def error_split(rows: Mapping, minutes: Mapping[str, np.ndarray], scores: Mapping, period: str) -> list[dict]:
    """y - M r* = (m - M) r* + (y - m r*) for V1, and the oracle that knows the actual minutes."""
    out = []
    actual, m = rows["minutes"], minutes["M"]
    for target in STATS:
        one, oracle, base = (scores[(*k, target)] for k in ((SETS[0], "V1"), ORACLE, BASELINE))
        star = one["mu"] / m
        first, second = (actual - m) * star, one["y"] - actual * star
        total = float(np.mean((one["y"] - one["mu"]) ** 2))
        out.append({"period": period, "target": target, "player_games": len(m), "mse_v1": total,
                    "share_minutes": float(np.mean(first ** 2)) / total,
                    "share_rate": float(np.mean(second ** 2)) / total,
                    "share_cross": float(2 * np.mean(first * second)) / total,
                    "crps_baseline": float(base["crps"].mean()), "crps_v1": float(one["crps"].mean()),
                    "crps_oracle_minutes": float(oracle["crps"].mean()),
                    "oracle_change_vs_baseline": float(oracle["crps"].mean() / base["crps"].mean() - 1),
                    "mae_v1": float(np.abs(one["y"] - one["median"]).mean()),
                    "mae_oracle_minutes": float(np.abs(oracle["y"] - oracle["median"]).mean())})
    return out


def minutes_table(rows: Mapping, minutes: Mapping[str, np.ndarray], period: str) -> list[dict]:
    actual, missing = rows["minutes"], rows["known_count"] > 0
    out = []
    for label, mask in (("all", np.ones(len(actual), dtype=bool)), ("missing teammates", missing),
                        ("no missing teammates", ~missing)):
        for name, values in (("last-10 mean", rows["expected"]), ("M (V1)", minutes["M"]), ("M2 (V2)", minutes["M2"])):
            error = (actual - values)[mask]
            out.append({"period": period, "rows": label, "player_games": int(mask.sum()), "forecast": name,
                        "mae": float(np.abs(error).mean()), "rmse": float(np.sqrt(np.mean(error ** 2))),
                        "bias": float(error.mean())})
    return out


# --- Stages ----------------------------------------------------------------------------------------------------


def code_hash(folder: Path | None = None) -> str:
    folder = folder or Path(__file__).resolve().parent
    digest = hashlib.sha256()
    for name in CODE_FILES:
        digest.update((folder / name).read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()


def provenance() -> dict:
    """The commit of the study's worktree, and whether its source or tests differ from it."""
    def git(*arguments: str) -> str | None:
        try:
            return subprocess.run(["git", *arguments], cwd=Path(__file__).resolve().parent, capture_output=True,
                                  text=True, check=True).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            return None

    status = git("status", "--porcelain", "--", ":/src", ":/tests")
    return {"git_head": git("rev-parse", "HEAD"), "git_dirty": None if status is None else bool(status)}


def claim_holdout(freeze_path: Path, cache: Path, output: Path) -> list[Path]:
    """Mark the holdout as started, beside the freeze and in the cache, or refuse.

    One completed scoring blocks every later one, also from a copied or rebuilt freeze. A run that stopped before it
    wrote its output showed no result, so only the same freeze may start again after it.
    """
    digest = hashlib.sha256(freeze_path.read_bytes()).hexdigest()
    markers = [freeze_path.with_name(MARKER), cache / MARKER]
    for marker in markers:
        if not marker.exists():
            continue
        found = json.loads(marker.read_text(encoding="utf-8"))
        if found["status"] != "started" or found["freeze_sha256"] != digest or Path(found["output"]).exists():
            raise ValueError("The holdout has already been scored")
    body = {"status": "started", "freeze_sha256": digest, "output": str(output),
            "started_utc": datetime.now(UTC).isoformat()}
    for marker in markers:
        marker.write_text(json.dumps(body), encoding="utf-8")
    return markers


def cached_rows(cache: Path, data_dir: Path, last_season: int) -> tuple[dict[str, np.ndarray], dict]:
    """Feature rows, cached by the hash of the data module, the box snapshots and the last season."""
    module = (Path(__file__).resolve().parent / CODE_FILES[0]).read_bytes().replace(b"\r\n", b"\n")
    snapshots = json.dumps(snapshot_hashes(data_dir, last_season), sort_keys=True).encode()
    path = cache / f"rows_{last_season}_{hashlib.sha256(module + snapshots).hexdigest()[:16]}.npz"
    if path.is_file():
        with np.load(path, allow_pickle=False) as found:
            rows = {key: found[key] for key in found.files}
        return rows, json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    matches, coverage = load_matches(data_dir, last_season)
    print("Matches:", len(matches), flush=True)
    rows = build_rows(matches)
    cache.mkdir(parents=True, exist_ok=True)
    path.with_suffix(".json").write_text(json.dumps(coverage), encoding="utf-8")
    np.savez_compressed(path, **rows)
    return rows, json.loads(json.dumps(coverage))


def report_period(rows, means, minutes, shapes, seasons: Sequence[int], period: str, role: str, decides: bool) -> dict:
    """Every table of the protocol for one period, and per season when the period has several."""
    chosen, scores = score_all(rows, means, shapes, seasons)
    keep = np.isin(rows["season"], seasons)
    kept = {name: value[keep] for name, value in minutes.items()}
    primary = primary_table(chosen, scores, period, role, decides)
    decision = decide(primary) if decides else None
    if len(seasons) > 1:
        for season in seasons:
            primary += primary_table(chosen, scores, period_label(season), role, False, chosen["season"] == season)
    secondary, pits, reliability = secondary_table(chosen, scores, period)
    return {"primary": primary, "decision": decision, "secondary": secondary, "pit": pits, "reliability": reliability,
            "groups": group_table(chosen, scores, period), "information": information_value(chosen, scores, period),
            "error_split": error_split(chosen, kept, scores, period),
            "minutes": minutes_table(chosen, kept, period),
            "crps_sha256": hashlib.sha256(b"".join(
                np.round(scores[k]["crps"], 9).tobytes() for k in sorted(k for k in scores if k[0] != "lines"))
            ).hexdigest()}


def population(rows: Mapping) -> list[dict]:
    return [{"season": period_label(int(s)), "player_games": int((rows["season"] == s).sum()),
             "players": len(np.unique(rows["athlete"][rows["season"] == s])),
             "games": len(np.unique(rows["game_id"][rows["season"] == s])),
             "with_missing_teammate": int(((rows["season"] == s) & (rows["known_count"] > 0)).sum()),
             "after_in_season_trade": int(((rows["season"] == s) & (rows["move"] == 1)).sum()),
             "after_offseason_move": int(((rows["season"] == s) & (rows["move"] == 2)).sum())}
            for s in np.unique(rows["season"])]


def write_output(output: Path, tables: Mapping, extra: Mapping[str, object]) -> None:
    from .recalibration_study import _csv
    from .v31_experiment import _new_directory, _write_json

    with _new_directory(output) as pending:
        for name in ("primary", "secondary", "pit", "reliability", "groups", "information", "error_split", "minutes"):
            _csv(pending / f"{name}.csv", tables[name])
        for name, value in extra.items():
            if name.endswith(".json"):
                _write_json(pending / name, value)
            else:
                _csv(pending / name, value)


def develop(data_dir: Path, cache: Path, output: Path, workers: int = 1) -> dict:
    rows, coverage = cached_rows(cache, data_dir, max(DEVELOPMENT))
    if rows["season"].max() > max(DEVELOPMENT):
        raise ValueError("A season after development was loaded")
    print("Player-games:", len(rows["day"]), flush=True)
    settings, log = tune_averages(rows, workers)
    print("Averages tuned", flush=True)
    settings, more = tune_boosting(rows, settings, workers)
    print("Boosting tuned:", json.dumps(settings), flush=True)
    means, minutes, fits = chronological(rows, settings, DEVELOPMENT_CHAIN, workers)
    shapes = dispersions(rows, means, DEVELOPMENT, workers)
    tables = report_period(rows, means, minutes, shapes, DEVELOPMENT, "development pooled", "development", True)
    freeze = {"settings": settings, "code_sha256": code_hash(), "provenance": provenance(),
              "development_crps_sha256": tables["crps_sha256"], "coverage": coverage,
              "created_utc": datetime.now(UTC).isoformat()}
    write_output(output, tables, {
        "tuning.csv": log + more, "coefficients.csv": fits, "population.csv": population(rows),
        "dispersion.csv": [{"information": k[0], "model": k[1], "target": k[2], "season": k[3], "a": v[0], "b": v[1]}
                           for k, v in shapes.items()],
        "decision.json": tables["decision"], "freeze.json": freeze})
    print("Decision:", json.dumps(tables["decision"]), flush=True)
    return tables


def holdout(data_dir: Path, cache: Path, freeze_path: Path, output: Path, workers: int = 1) -> dict:
    """Score 2025-26 once: the same code and settings as the freeze, and never a second time."""
    freeze = json.loads(freeze_path.read_text(encoding="utf-8"))
    if freeze["code_sha256"] != code_hash():
        raise ValueError("The code differs from the frozen development run")
    if any(json.loads(m.read_text(encoding="utf-8"))["status"] == "completed"
           for m in (freeze_path.with_name(MARKER), cache / MARKER) if m.exists()):
        raise ValueError("The holdout has already been scored")
    rows, coverage = cached_rows(cache, data_dir, HOLDOUT)
    settings = freeze["settings"]
    means, minutes, fits = chronological(rows, settings, (*DEVELOPMENT_CHAIN, HOLDOUT), workers)
    shapes = dispersions(rows, means, (*DEVELOPMENT, HOLDOUT), workers)
    again = report_period(rows, means, minutes, shapes, DEVELOPMENT, "development pooled", "development", True)
    if again["crps_sha256"] != freeze["development_crps_sha256"]:
        raise ValueError("The development scores do not reproduce; the holdout was not scored")
    print("Development reproduced; scoring 2025-26 once", flush=True)
    markers = claim_holdout(freeze_path, cache, output)
    tables = report_period(rows, means, minutes, shapes, (HOLDOUT,), period_label(HOLDOUT), "holdout", False)
    write_output(output, tables, {
        "coefficients.csv": fits, "population.csv": population(rows),
        "dispersion.csv": [{"information": k[0], "model": k[1], "target": k[2], "season": k[3], "a": v[0], "b": v[1]}
                           for k, v in shapes.items()],
        "summary.json": {"freeze": str(freeze_path), "code_sha256": freeze["code_sha256"], "provenance": provenance(),
                         "coverage": coverage}})
    for marker in markers:
        body = json.loads(marker.read_text(encoding="utf-8"))
        marker.write_text(json.dumps(body | {"status": "completed", "completed_utc": datetime.now(UTC).isoformat()}),
                          encoding="utf-8")
    return tables


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    stages = parser.add_subparsers(dest="stage", required=True)
    for name in ("develop", "holdout"):
        stage = stages.add_parser(name)
        stage.add_argument("--data-dir", type=Path, required=True)
        stage.add_argument("--cache", type=Path, required=True)
        stage.add_argument("--output", type=Path, required=True)
        stage.add_argument("--workers", type=int, default=1, help="processes, at most one per target")
        if name == "holdout":
            stage.add_argument("--freeze", type=Path, required=True)
    args = parser.parse_args(argv)
    data_dir, output = args.data_dir.resolve(), args.output.resolve()
    for path in (output, args.cache.resolve()):
        if path.is_relative_to(data_dir):
            raise ValueError("Outputs and the cache must lie outside the data directory")
    if output.exists():
        raise ValueError(f"{output} already exists")
    from threadpoolctl import threadpool_limits

    with threadpool_limits(limits=1):  # one thread keeps the boosting bit-identical between the two stages
        if args.stage == "develop":
            develop(data_dir, args.cache.resolve(), output, args.workers)
        else:
            holdout(data_dir, args.cache.resolve(), args.freeze.resolve(), output, args.workers)
    print("Written to", output, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
