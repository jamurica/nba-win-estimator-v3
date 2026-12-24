"""Stage 11, Part A: does a dynamic team-strength model (M5) improve the ensemble? Research only.

The present ensemble G_k of Stage 10 is rebuilt with the production functions and must reproduce the stored forecasts.
The same steps are then repeated with M5a or M5b as a fifth member. Development is 2021-22 to 2024-25; 2025-26 is the
reused holdout; 2026-27 is not read. See docs/TEAM_STRENGTH_PROTOCOL.md.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np
from scipy.optimize import minimize
from scipy.special import ndtr

from .market_history_metrics import (
    encompassing,
    holm,
    per_game_losses,
    probability_summary,
)
from .recalibration_forecasts import (
    FIXED_VERSION,
    GATE_TOLERANCE,
    TUNING,
    ReproductionError,
    Season,
    gate_r1,
    season_dates,
)
from .team_strength import FACTS, Z80, Fit, fit, forecast, schedule_facts, slates
from .v40_model import (
    MODEL_NAMES,
    STRATEGIES,
    ScoreCalibration,
    _from_margin_total,
    advanced_ready,
    eligible,
    score_coordinates,
)

DEVELOPMENT = (2022, 2023, 2024, 2025)
HOLDOUT = 2026
SCORED = (*DEVELOPMENT, HOLDOUT)
M5_SEASONS = (2021, *SCORED)
VARIANTS = ("M5a", "M5b")
PRESENT = "Ensemble"
METRICS = ("log loss", "total MAE")
RULE_P = 0.05
GAIN = {"log loss": -0.002, "total MAE": -0.05}
HARM = {"log loss": 0.005, "total MAE": 0.10}
SUSPICIOUS = {"log loss": -0.010, "total MAE": -0.30}
EARLY_GAMES = 15
PHASES = (("games 1-15", 0, 15), ("games 16-27", 15, 27), ("games 28-54", 27, 54), ("games 55-82", 54, 999))
CODE_FILES = ("team_strength.py", "team_strength_study.py", "recalibration_forecasts.py", "v40_experiment.py",
              "v40_model.py", "modeling.py", "market_history_metrics.py", "features.py", "v40_features.py",
              "v40_data.py", "teams.py")


def period_label(season: int) -> str:
    return f"{season - 1}-{str(season)[-2:]}" + (" (reused holdout)" if season == HOLDOUT else "")


# --- Fusion for any number of members --------------------------------------------------------------------------


def simplex(design: np.ndarray, target: np.ndarray) -> np.ndarray:
    """``v40_model._simplex`` for any number of columns: non-negative weights that sum to 1, least squares."""
    errors = design - target[:, None]
    quadratic = errors.T @ errors / len(errors)
    quadratic /= max(float(np.max(np.diag(quadratic))), 1)
    count = design.shape[1]
    start = np.full(count, 1 / count)
    optimum = minimize(
        lambda w: w @ quadratic @ w, start, jac=lambda w: 2 * quadratic @ w, bounds=[(0, 1)] * count,
        constraints=[{"type": "eq", "fun": lambda w: w.sum() - 1, "jac": lambda w: np.ones_like(w)}],
        method="SLSQP", options={"ftol": 1e-10, "maxiter": 200})
    if not optimum.success or abs(optimum.x.sum() - 1) > 1e-8:
        raise ValueError(f"Simplex weight fit failed: {optimum.message}")
    weights = np.maximum(optimum.x, 0)
    return weights / weights.sum()


def fit_weights(strategy: str, points: np.ndarray, actual: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Margin and total weights, as ``v40_model.Fusion.fit``. ``points`` is (game, member, side)."""
    if not (np.all(np.isfinite(points)) and np.all(np.isfinite(actual))):
        raise ValueError("Weight fitting requires finite forecasts of every member")
    margin, total = points[:, :, 0] - points[:, :, 1], points.sum(axis=2)
    outcomes = score_coordinates(actual)
    if strategy == "equal":
        weights = np.full(points.shape[1], 1 / points.shape[1])
        return weights, weights
    if strategy == "shared":
        weights = simplex(np.concatenate((margin, total)), outcomes[:, 2:].T.ravel())
        return weights, weights
    return simplex(margin, outcomes[:, 2]), simplex(total, outcomes[:, 3])


def combine(weights: tuple[np.ndarray, np.ndarray], points: np.ndarray) -> np.ndarray:
    return _from_margin_total((points[:, :, 0] - points[:, :, 1]) @ weights[0], points.sum(axis=2) @ weights[1])


def choose_fusion(dates: Sequence[date], points: np.ndarray, actual: np.ndarray,
                  weights_dates: Sequence[date]) -> tuple[str, tuple[np.ndarray, np.ndarray]]:
    """The strategy choice of ``v40_experiment._choose_fusion``, then the weights on the whole fusion block."""
    from .v40_experiment import FUSION_TIE_POINTS

    split = weights_dates[2 * len(weights_dates) // 3]
    first = np.asarray([day < split for day in dates])
    if min(int(first.sum()), int((~first).sum())) < 20:
        raise ValueError("Fusion selection requires distinct earlier fit and later score blocks")
    losses = {name: float(np.abs(combine(fit_weights(name, points[first], actual[first]), points[~first])
                                 - actual[~first]).mean()) for name in STRATEGIES}
    best = min(losses.values())
    winner = next(name for name in STRATEGIES if losses[name] <= best + FUSION_TIE_POINTS)
    return winner, fit_weights(winner, points, actual)


# --- M1-M4 on the fusion block, the calibration block and the season -------------------------------------------


@dataclass(frozen=True, slots=True)
class Members:
    """Out-of-sample points of M1-M4 behind one G_k, by game ID."""

    season: int
    weights_dates: list[date]
    calibration_dates: list[date]
    fusion_ids: list[str]
    fusion_points: np.ndarray  # (game, member, side)
    block_ids: list[str]
    block_points: np.ndarray
    test_ids: list[str]
    test_points: np.ndarray

    def to_json(self) -> dict:
        return {"season": self.season, **{n: [d.isoformat() for d in getattr(self, n)]
                                          for n in ("weights_dates", "calibration_dates")},
                **{n: getattr(self, n) for n in ("fusion_ids", "block_ids", "test_ids")},
                **{n: np.where(np.isfinite(getattr(self, n)), getattr(self, n), None).tolist()
                   for n in ("fusion_points", "block_points", "test_points")}}

    @classmethod
    def from_json(cls, body: dict) -> Members:
        return cls(body["season"], *([date.fromisoformat(d) for d in body[n]]
                                     for n in ("weights_dates", "calibration_dates")),
                   *(value for part in ("fusion", "block", "test")
                     for value in (body[f"{part}_ids"], np.asarray(body[f"{part}_points"], dtype=float))))


def member_forecasts(rows: Sequence, labels: Mapping, season: int) -> Members:
    """The steps of ``recalibration_forecasts.emulate_g`` with every intermediate forecast kept."""
    from .v40_experiment import (
        Protocol,
        _features,
        _fit_models,
        _fusion_samples,
        _on_dates,
        _train_rows,
    )

    dates = tuple(season_dates(rows, season - 1))
    split = 2 * len(dates) // 3
    if split < 30 or len(dates) - split < 15:
        raise ValueError("Separate fusion and calibration require at least 45 eligible NBA dates")
    protocol = Protocol("v40-fixed-emulated", (), dates[:split], dates[split:], None)
    prior = [row for row in rows if row.game.game_date <= protocol.cutoff]
    features, _ = _features()
    fusion_rows, fusion_points, _ = _fusion_samples(prior, labels, protocol, TUNING, features)
    models = _fit_models(_train_rows(prior, protocol.calibration_dates[0], None), labels, TUNING, features)
    block = [row for row in _on_dates(prior, protocol.calibration_dates) if advanced_ready(row)]
    test = [row for row in rows if row.game.season_end_year == season]

    def predict(chosen: Sequence) -> np.ndarray:
        return np.stack([models[name].predict(chosen) for name in MODEL_NAMES], axis=1)

    return Members(season, list(protocol.weights_dates), list(protocol.calibration_dates),
                   [r.game.game_id for r in fusion_rows], fusion_points, [r.game.game_id for r in block],
                   predict(block), [r.game.game_id for r in test], predict(test))


# --- One ensemble ----------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Ensemble:
    names: tuple[str, ...]
    strategy: str
    weights: tuple[np.ndarray, np.ndarray]
    calibration: ScoreCalibration
    points: np.ndarray  # (game, side) of the season

    @property
    def probability(self) -> np.ndarray:
        out = np.full(len(self.points), np.nan)
        known = np.all(np.isfinite(self.points), axis=1)
        out[known] = self.calibration.probabilities(self.points[known, 0] - self.points[known, 1])
        return out


def with_member(points: np.ndarray, ids: Sequence[str], extra: Mapping[str, np.ndarray] | None) -> np.ndarray:
    if extra is None:
        return points
    return np.concatenate([points, np.asarray([extra[i] for i in ids])[:, None, :]], axis=1)


def calibrate(by_id: Mapping[str, object], ids: Sequence[str], points: np.ndarray,
              dates: Sequence[date]) -> ScoreCalibration:
    """Production's calibration with its choice of the probability method on the block."""
    from .v40_experiment import _calibrate

    return _calibrate([by_id[i] for i in ids], points, dates)[0]


def build_ensemble(members: Members, by_id: Mapping[str, object], extra: Mapping[str, np.ndarray] | None = None,
                   name: str | None = None) -> Ensemble:
    """Fusion and calibration on season k - 1 and forecasts of season k, with M5 as a fifth member if given."""
    def actual(ids: Sequence[str]) -> np.ndarray:
        return np.asarray([(by_id[i].game.home_score, by_id[i].game.away_score) for i in ids], dtype=float)

    fusion = with_member(members.fusion_points, members.fusion_ids, extra)
    strategy, weights = choose_fusion([by_id[i].game.game_date for i in members.fusion_ids], fusion,
                                      actual(members.fusion_ids), members.weights_dates)
    block = combine(weights, with_member(members.block_points, members.block_ids, extra))
    return Ensemble((*MODEL_NAMES, *((name,) if extra is not None else ())), strategy, weights,
                    calibrate(by_id, members.block_ids, block, members.calibration_dates),
                    combine(weights, with_member(members.test_points, members.test_ids, extra)))


def gate_r0(members: Members, present: Ensemble, stored: Season) -> dict:
    """The four-member path reproduces the G_k of Stage 10: points, weights, strategy and calibration."""
    if members.test_ids != stored.game_ids:
        raise ReproductionError(f"R0: the games of {members.season} differ from Stage 10")

    def gap(first: np.ndarray, second: np.ndarray) -> float:
        if not np.array_equal(np.isfinite(first), np.isfinite(second)):
            return float("inf")
        return float(np.nanmax(np.abs(first - second)))

    mine, theirs = present.calibration, stored.calibrated()
    worst = {
        "members": max(gap(members.test_points[:, i], stored.points[n]) for i, n in enumerate(MODEL_NAMES)),
        "ensemble": gap(present.points, stored.points["ensemble"]),
        "weights": max(abs(present.weights[j][i] - stored.fusion[part][n]) for j, part in enumerate(("margin", "total"))
                       for i, n in enumerate(MODEL_NAMES)),
        "calibration": max(abs(mine.margin_bias - theirs.margin_bias), abs(mine.margin_sigma - theirs.margin_sigma),
                           gap(mine.residual_margin, theirs.residual_margin),
                           gap(mine.residual_total, theirs.residual_total)),
        "sigmoid": 0.0 if mine.sigmoid is None and theirs.sigmoid is None
        else float("inf") if mine.sigmoid is None or theirs.sigmoid is None
        else max(abs(mine.sigmoid.intercept - theirs.sigmoid.intercept), abs(mine.sigmoid.slope - theirs.sigmoid.slope))}
    result = {"season": members.season, "games": len(members.test_ids), **worst,
              "strategy": present.strategy == stored.fusion["strategy"], "method": mine.method == theirs.method}
    result["passed"] = result["strategy"] and result["method"] and max(worst.values()) <= GATE_TOLERANCE
    if not result["passed"]:
        raise ReproductionError(f"R0 failed: {result}")
    return result


# --- Statistics ------------------------------------------------------------------------------------------------


def compare(dates: Sequence[date], first: np.ndarray, second: np.ndarray) -> dict:
    from .recalibration_study import paired

    return paired(dates, first, second)


def pooled(frames: Mapping[int, dict], seasons: Sequence[int], mask: str | None = None) -> dict:
    """Per-game arrays of several seasons. Every forecast is a dictionary with p, margin and total."""
    def join(pick):
        return np.concatenate([pick(frames[s]) for s in seasons])

    keep = np.ones(sum(len(frames[s]["ids"]) for s in seasons), dtype=bool)
    if mask is not None:
        keep = join(lambda f: f["early"]) == (mask == "early")
    names = [n for n in frames[seasons[0]]["models"] if all(n in frames[s]["models"] for s in seasons)]
    return {"dates": [d for d, k in zip([d for s in seasons for d in frames[s]["dates"]], keep, strict=True) if k],
            "ids": [i for i, k in zip([i for s in seasons for i in frames[s]["ids"]], keep, strict=True) if k],
            **{key: join(lambda f, key=key: f[key])[keep] for key in ("win", "margin", "total", "played")},
            "models": {n: {part: join(lambda f, n=n, part=part: f["models"][n][part])[keep]
                           for part in frames[seasons[0]]["models"][n]} for n in names}}


def losses(data: Mapping, name: str) -> dict[str, np.ndarray]:
    model = data["models"][name]
    return {"log loss": per_game_losses(data["win"], model["p"])[1], "total MAE": np.abs(data["total"] - model["total"]),
            "margin MAE": np.abs(data["margin"] - model["margin"])}


def primary_table(data: Mapping, period: str, role: str, decides: bool) -> list[dict]:
    """The ensemble with M5 minus the present ensemble on both primary metrics."""
    base = losses(data, PRESENT)
    rows = []
    for variant in VARIANTS:
        own = losses(data, f"{PRESENT} + {variant}")
        for metric in METRICS:
            rows.append({"period": period, "role": role, "variant": variant, "metric": metric,
                         "games": len(data["dates"]), "present": float(base[metric].mean()),
                         "with_m5": float(own[metric].mean()), **compare(data["dates"], own[metric], base[metric])})
    if decides:
        for row, adjusted in zip(rows, holm([row["p"] for row in rows]), strict=True):
            row["p_holm"] = adjusted
    return rows


def decide(rows: Sequence[Mapping]) -> dict:
    """The pre-registered rule: a clear gain on one primary metric without harm on the other."""
    found = {}
    for variant in VARIANTS:
        own = {row["metric"]: row for row in rows if row["variant"] == variant}
        gains = {m: own[m]["difference"] <= GAIN[m] and own[m]["p_holm"] is not None and own[m]["p_holm"] < RULE_P
                 for m in METRICS}
        harmless = {m: own[m]["difference"] <= HARM[m] for m in METRICS}
        found[variant] = {
            "gain": [m for m in METRICS if gains[m]], "harm": [m for m in METRICS if not harmless[m]],
            "worth_pursuing": bool((gains["log loss"] and harmless["total MAE"])
                                   or (gains["total MAE"] and harmless["log loss"])),
            "suspicious": [m for m in METRICS if own[m]["difference"] < SUSPICIOUS[m]]}
    passing = [v for v in VARIANTS if found[v]["worth_pursuing"]]
    return {"variants": found, "choice": passing[0] if passing else None,
            "reading": f"{passing[0]} is worth pursuing" if passing else "no variant passes: stop this direction"}


def model_table(data: Mapping, period: str) -> tuple[list[dict], list[dict]]:
    """Every model and ensemble on the same games: point errors, probability scores and reliability."""
    rows, bins = [], []
    for name in data["models"]:
        model = data["models"][name]
        row = {"period": period, "model": name, "games": len(data["dates"])}
        summary = probability_summary(data["win"], model["p"])
        row |= {k: v for k, v in summary.items() if k not in ("games", "reliability")}
        if np.all(np.isfinite(model["margin"])):
            margin, total = data["margin"] - model["margin"], data["total"] - model["total"]
            row |= {"margin_mae": float(np.abs(margin).mean()), "margin_bias": float(margin.mean()),
                    "total_mae": float(np.abs(total).mean()), "total_bias": float(total.mean())}
        rows.append(row)
        bins += [{"period": period, "model": name, **item} for item in summary["reliability"] if item["count"]]
    return rows, bins


def alone_table(data: Mapping, period: str, others: Sequence[str]) -> list[dict]:
    """M5 alone minus each other single model, paired on the same games."""
    rows = []
    for variant in VARIANTS:
        own = losses(data, variant)
        for name in others:
            if name not in data["models"]:
                continue
            other = losses(data, name)
            for metric in ("log loss", "margin MAE", "total MAE"):
                if np.all(np.isfinite(other[metric])):
                    rows.append({"period": period, "variant": variant, "against": name, "metric": metric,
                                 "games": len(data["dates"]), **compare(data["dates"], own[metric], other[metric])})
    return rows


def correlation_table(data: Mapping, period: str) -> list[dict]:
    names = (*MODEL_NAMES, *VARIANTS)
    rows = []
    for target in ("margin", "total"):
        errors = np.stack([data[target] - data["models"][n][target] for n in names])
        matrix = np.corrcoef(errors)
        rows += [{"period": period, "target": target, "model": n, **{m: float(matrix[i, j]) for j, m in enumerate(names)}}
                 for i, n in enumerate(names)]
    return rows


def market_table(data: Mapping, market: Mapping[str, tuple[float, float]], period: str) -> list[dict]:
    """Gap to the line and the encompassing slope of every ensemble and of M5 alone."""
    keep = np.asarray([i in market for i in data["ids"]])
    dates = [d for d, k in zip(data["dates"], keep, strict=True) if k]
    lines = np.asarray([market[i] for i in data["ids"] if i in market])
    rows = []
    for position, target in enumerate(("margin", "total")):
        actual, line = data[target][keep], lines[:, position]
        for name in (PRESENT, *(f"{PRESENT} + {v}" for v in VARIANTS), *VARIANTS):
            value = data["models"][name][target][keep]
            found = encompassing(dates, actual, value, line)
            mae, line_mae = float(np.abs(actual - value).mean()), float(np.abs(actual - line).mean())
            rows.append({"period": period, "target": target, "model": name, "games": len(dates), "mae": mae,
                         "line_mae": line_mae, "gap_to_line": mae - line_mae, "slope": found["beta"],
                         "slope_ci": found["beta_ci"]})
    return rows


def uncertainty_table(data: Mapping, period: str) -> list[dict]:
    """Coverage of M5's own 80% interval and its standardised errors by season phase."""
    rows = []
    for variant in VARIANTS:
        model = data["models"][variant]
        for label, low, high in (("all", 0, 999), *PHASES):
            inside = (data["played"] >= low) & (data["played"] < high)
            if not inside.any():
                continue
            for target in ("margin", "total"):
                z = ((data[target] - model[target]) / model[f"{target}_sd"])[inside]
                rows.append({"period": period, "variant": variant, "target": target, "phase": label,
                             "games": int(inside.sum()), "mean_sd": float(model[f"{target}_sd"][inside].mean()),
                             "coverage_80": float(np.mean(np.abs(z) <= Z80)), "mean_z": float(z.mean()),
                             "sd_z": float(z.std())})
    return rows


# --- Inputs and parallel work ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Inputs:
    history: list
    rows: list
    labels: Mapping
    ensemble: object


def load_inputs(data_dir: Path) -> Inputs:
    """``recalibration_forecasts.load_inputs`` on the closed seasons 2018-19 to 2025-26 only."""
    from .daily_forecast import load_closed_history
    from .model_registry import load_ensemble_version
    from .v40_data import load_advanced
    from .v40_features import build_matrix

    history = sorted(load_closed_history(data_dir, offline=True).games, key=lambda g: (g.game_date, g.game_id))
    if max(game.season_end_year for game in history) != HOLDOUT:
        raise ValueError("The history must end with 2025-26")
    ensemble = load_ensemble_version(data_dir, FIXED_VERSION)
    advanced = load_advanced(data_dir, history, recorded=ensemble.metadata["provenance"]["team_boxscores"])
    rows = sorted((row for row in build_matrix(history, advanced.games, ensemble.elo_config) if eligible(row)),
                  key=lambda row: (row.game.game_date, row.game.game_id))
    return Inputs(history, rows, advanced.games, ensemble)


def _digest(*parts: bytes) -> str:
    digest = hashlib.sha256()
    for part in parts:
        digest.update(part)
    return digest.hexdigest()[:16]


def code_hash(names: Sequence[str] = CODE_FILES) -> str:
    folder = Path(__file__).resolve().parent
    return _digest(*((folder / name).read_bytes().replace(b"\r\n", b"\n") for name in names))


_SHARED: dict[str, tuple] = {}


def _start(*shared) -> None:
    from threadpoolctl import threadpool_limits

    threadpool_limits(limits=1)
    _SHARED["values"] = shared


def _members_job(season: int) -> Members:
    rows, labels = _SHARED["values"]
    return member_forecasts(rows, labels, season)


def _fit_job(variant: str, season: int) -> Fit:
    return fit(_SHARED["values"][0][variant], season)


def cached(folder: Path, names: Mapping, restore, job, shared: tuple, workers: int) -> dict:
    """Run ``job`` for every missing file of ``names`` (key -> file name) in parallel and store each result."""
    folder.mkdir(parents=True, exist_ok=True)
    missing = [key for key, name in names.items() if not (folder / name).is_file()]
    if missing:
        with ProcessPoolExecutor(min(workers, len(missing)), initializer=_start, initargs=shared) as pool:
            jobs = {key: pool.submit(job, *(key if isinstance(key, tuple) else (key,))) for key in missing}
            for key, future in jobs.items():
                path = folder / names[key]
                path.with_suffix(".tmp").write_text(json.dumps(future.result().to_json()), encoding="utf-8")
                path.with_suffix(".tmp").replace(path)
                print("Done:", names[key], flush=True)
    return {key: restore(json.loads((folder / name).read_text(encoding="utf-8"))) for key, name in names.items()}


def games_hash(history: Sequence) -> str:
    return _digest(json.dumps([[g.game_id, g.game_date.isoformat(), g.season_end_year, g.home_team_id, g.away_team_id,
                                g.home_score, g.away_score, bool(g.neutral_site), g.stage] for g in history]).encode())


def inputs_hash(rows: Sequence, labels: Mapping) -> str:
    """The values M1-M4 are fitted on: every feature row and every box-score label."""
    return _digest(*(repr(row).encode() for row in rows), *(repr((k, labels[k])).encode() for k in sorted(labels)))


# --- Study -----------------------------------------------------------------------------------------------------


def m5_forecasts(data: Mapping[str, Sequence], fits: Mapping[tuple[str, int], Fit]) -> dict[str, dict]:
    """Forecasts of every season with the parameters fitted before that same season, by variant and game ID."""
    found: dict[str, dict] = {variant: {} for variant in data}
    for (variant, season), fitted in fits.items():
        if fitted.audit["season"] != season or max(fitted.audit["fit_seasons"]) >= season:
            raise ValueError(f"{variant} for {season} was fitted on {fitted.audit['fit_seasons']}")
        found[variant] |= forecast(data[variant], season, fitted)
    return found


def frame_of(members: Members, by_id: Mapping, ensembles: Mapping[str, Ensemble], singles: Mapping[str, dict],
             season: int) -> dict:
    """Per-game arrays of one season on the games with a complete present ensemble."""
    keep = np.all(np.isfinite(ensembles[PRESENT].points), axis=1)
    ids = [i for i, k in zip(members.test_ids, keep, strict=True) if k]
    rows = [by_id[i] for i in ids]
    home, away = (np.asarray([getattr(r.game, f"{side}_score") for r in rows], dtype=float) for side in ("home", "away"))
    played = np.asarray([min(r.features["home_games_played"] or 0, r.features["away_games_played"] or 0) for r in rows])
    models = {}
    for name, value in ensembles.items():
        points = value.points[keep]
        models[name] = {"p": value.probability[keep], "margin": points[:, 0] - points[:, 1],
                        "total": points.sum(axis=1)}
    for name, value in singles.items():
        models[name] = {part: np.asarray(array, dtype=float)[keep] for part, array in value.items()}
    return {"season": season, "ids": ids, "dates": [r.game.game_date for r in rows],
            "win": (home > away).astype(float), "margin": home - away, "total": home + away, "played": played,
            "early": played < EARLY_GAMES, "models": models}


def single_models(members: Members, by_id: Mapping, m5: Mapping[str, Mapping], v3, season: int) -> dict[str, dict]:
    """M1-M5, Elo and v3 alone. M1-M5 are calibrated on the block of season k - 1, as in production."""
    out = {}

    def add(name: str, points: np.ndarray, block: np.ndarray, sds: np.ndarray | None = None) -> None:
        calibration = calibrate(by_id, members.block_ids, block, members.calibration_dates)
        known = np.all(np.isfinite(points), axis=1)
        p = np.full(len(points), np.nan)
        p[known] = calibration.probabilities(points[known, 0] - points[known, 1])
        out[name] = {"p": p, "margin": points[:, 0] - points[:, 1], "total": points.sum(axis=1)}
        if sds is not None:
            out[name] |= {"margin_sd": sds[:, 0], "total_sd": sds[:, 1]}
            out[f"{name} own normal"] = out[name] | {"p": ndtr(out[name]["margin"] / sds[:, 0])}

    for i, name in enumerate(MODEL_NAMES):
        add(name, members.test_points[:, i], members.block_points[:, i])
    for name, forecasts in m5.items():
        def points(ids, forecasts=forecasts):
            return np.asarray([(forecasts[i].home, forecasts[i].away) for i in ids])

        add(name, points(members.test_ids), points(members.block_ids),
            np.asarray([(forecasts[i].margin_sd, forecasts[i].total_sd) for i in members.test_ids]))
    empty = np.full(len(members.test_ids), np.nan)
    out["Elo"] = {"p": np.asarray([by_id[i].elo_home_win_probability for i in members.test_ids]), "margin": empty,
                  "total": empty}
    if season >= 2023:  # v3 was fitted on seasons up to 2021-22
        out["v3"] = {"p": np.asarray([v3[i].home_win_probability for i in members.test_ids]),
                     "margin": np.asarray([v3[i].projected_home_points - v3[i].projected_away_points
                                           for i in members.test_ids]),
                     "total": np.asarray([v3[i].projected_home_points + v3[i].projected_away_points
                                          for i in members.test_ids])}
    return out


def market_lines(data_dir: Path, history: Sequence, stored: Mapping[int, Season]) -> dict[str, tuple[float, float]]:
    """Home margin and total of dataset A on the total-line cohort of Stage 10 (A2)."""
    from .market_history import load_snapshot
    from .market_history_data import join, read_dataset
    from .recalibration_study import lines_frame, season_frame

    raw, _ = load_snapshot(data_dir)
    joined, _ = join(read_dataset(raw), history)
    by_id = {row["fixture_id"]: row for row in joined}
    found = {}
    for value in lines_frame(stored, {s: season_frame(g) for s, g in stored.items()}, joined, {}).values():
        for game_id, line in zip(value["ids"], value["line"], strict=True):
            if by_id[game_id]["market_home_margin"] is not None:
                found[game_id] = (float(by_id[game_id]["market_home_margin"]), float(line))
    return found


def parameter_rows(fits: Mapping[tuple[str, int], Fit]) -> list[dict]:
    rows = []
    for (variant, season), value in sorted(fits.items()):
        row = {"variant": variant, "season": period_label(season), "fit_games": value.audit["fit_games"],
               "converged": value.audit["converged"], "at_bound": value.audit["at_bound"],
               "log_likelihood": value.audit["log_likelihood"], **value.parameters}
        for i, coefficient in enumerate(value.effects):
            side = "own points" if i < len(FACTS) else "opponent's points"
            row[f"{FACTS[i % len(FACTS)]}: {side}"] = coefficient
        rows.append(row)
    return rows


def run(data_dir: Path, stage10: Path, cache: Path, output: Path, workers: int) -> dict:
    from .daily_forecast import load_frozen_model
    from .recalibration_study import _csv, provenance
    from .v31_experiment import _new_directory, _write_json

    started = datetime.now(UTC)
    inputs = load_inputs(data_dir)
    by_id = {row.game.game_id: row for row in inputs.rows}
    print("Games:", len(inputs.history), "eligible rows:", len(inputs.rows), flush=True)
    key = f"{code_hash(CODE_FILES[1:6])}_{inputs_hash(inputs.rows, inputs.labels)}"
    members = cached(cache, {s: f"members_{s}_{key}.json" for s in SCORED}, Members.from_json, _members_job,
                     (inputs.rows, inputs.labels), workers)
    present = {s: build_ensemble(members[s], by_id) for s in SCORED}
    stored = {s: Season.from_json(json.loads((stage10 / f"G_{s}.json").read_text(encoding="utf-8"))) for s in SCORED}
    gates = {"R0": [gate_r0(members[s], present[s], stored[s]) for s in SCORED]}
    from .recalibration_study import BENCHMARK

    gates["R1"] = gate_r1(stored[HOLDOUT], inputs.ensemble, data_dir / BENCHMARK / "games.csv")
    print("Gates R0 and R1 passed", flush=True)
    data = {"M5a": slates(inputs.history), "M5b": slates(inputs.history, schedule_facts(inputs.history))}
    key = f"{code_hash(CODE_FILES[:1])}_{games_hash(inputs.history)}"
    fits = cached(cache, {(v, s): f"{v}_{s}_{key}.json" for v in VARIANTS for s in reversed(M5_SEASONS)},
                  lambda body: Fit(**body), _fit_job, (data,), workers)
    m5 = m5_forecasts(data, fits)
    points = {v: {i: np.asarray([f.home, f.away]) for i, f in m5[v].items()} for v in VARIANTS}
    print("M5 forecasts:", {v: len(m5[v]) for v in VARIANTS}, flush=True)
    v3 = dict(zip([r.game.game_id for r in inputs.rows], load_frozen_model(data_dir).predict_many(inputs.rows),
                  strict=True))
    frames, weights = {}, []
    for season in SCORED:
        ensembles = {PRESENT: present[season]} | {
            f"{PRESENT} + {v}": build_ensemble(members[season], by_id, points[v], v) for v in VARIANTS}
        for name, value in ensembles.items():
            for part, values in zip(("margin", "total"), value.weights, strict=True):
                weights.append({"season": period_label(season), "ensemble": name, "strategy": value.strategy,
                                "probability_method": value.calibration.method, "part": part,
                                **dict(zip(value.names, map(float, values), strict=True))})
        frames[season] = frame_of(members[season], by_id, ensembles,
                                  single_models(members[season], by_id, m5, v3, season), season)
    market = market_lines(data_dir, inputs.history, stored)
    label = "development pooled"
    development = pooled(frames, DEVELOPMENT)
    primary = primary_table(development, label, "development", True)
    decision = decide(primary)
    tables: dict[str, list[dict]] = {name: [] for name in (
        "models", "reliability", "alone", "correlations", "market", "uncertainty", "early")}
    others = (*MODEL_NAMES, "Elo", "v3")
    recent = tuple(s for s in DEVELOPMENT if s >= 2023)
    for period, seasons in ((label, DEVELOPMENT), ("development 2022-23 to 2024-25", recent),
                            *((period_label(s), (s,)) for s in SCORED)):
        chosen = pooled(frames, seasons)
        rows, bins = model_table(chosen, period)
        tables["models"] += rows
        if seasons in (DEVELOPMENT, (HOLDOUT,)):
            tables["reliability"] += bins
            tables["correlations"] += correlation_table(chosen, period)
            tables["market"] += market_table(chosen, market, period)
            tables["uncertainty"] += uncertainty_table(chosen, period)
            tables["alone"] += alone_table(chosen, period, others)
            for part in ("early", "later"):
                name = f"{period}, {'first 15 games' if part == 'early' else 'later games'}"
                found = pooled(frames, seasons, part)
                tables["early"] += primary_table(found, name, "descriptive", False)
        elif seasons == recent:
            tables["alone"] += alone_table(chosen, period, ("v3",))
        if len(seasons) == 1:
            primary += primary_table(chosen, period, "reused holdout" if seasons == (HOLDOUT,) else "development",
                                     False)
    with _new_directory(output) as pending:
        _csv(pending / "primary.csv", primary)
        for name, rows in tables.items():
            _csv(pending / f"{name}.csv", rows)
        _csv(pending / "weights.csv", weights)
        _csv(pending / "parameters.csv", parameter_rows(fits))
        _write_json(pending / "summary.json", {
            "started_utc": started.isoformat(), "provenance": provenance(__file__), "code_sha256": code_hash(),
            "games_sha256": games_hash(inputs.history), "last_game": inputs.history[-1].game_date.isoformat(),
            "gates": gates, "decision": decision, "market_games": len(market),
            "games": {period_label(s): len(frames[s]["ids"]) for s in SCORED},
            "early_games": {period_label(s): int(frames[s]["early"].sum()) for s in SCORED}})
    print("Decision:", json.dumps(decision), flush=True)
    return decision


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for name in ("--data-dir", "--stage10-cache", "--cache", "--output"):
        parser.add_argument(name, type=Path, required=True)
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args(argv)
    data_dir, output, cache = args.data_dir.resolve(), args.output.resolve(), args.cache.resolve()
    if any(path.is_relative_to(data_dir) for path in (output, cache)):
        raise ValueError("Outputs and the cache must lie outside the data directory")
    if output.exists():
        raise ValueError(f"{output} already exists")
    from threadpoolctl import threadpool_limits

    with threadpool_limits(limits=1):
        run(data_dir, args.stage10_cache.resolve(), cache, output, args.workers)
    print("Written to", output, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
