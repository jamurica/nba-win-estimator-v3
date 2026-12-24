"""Run the pre-registered recalibration study (docs/RECALIBRATION_PROTOCOL.md) and write its tables.

The study reads a copy of the data directory, including its forecast journal, and writes a new output directory
outside it. Development and selection use only the seasons 2020-21 to 2024-25. 2025-26 is the reused holdout: it
confirms and never changes a choice. 2026-27 rows from the journal are descriptive.
"""

import argparse
import json
import math
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np
from scipy.special import ndtr

from .bias_pricing import (
    CREDIBLE_LEVEL,
    Error,
    Prior,
    combine,
    expected_value,
    read_table,
    robust_price,
)
from .market_history_backtest import RollingBias, settle, tier_summary
from .market_history_metrics import (
    block_bootstrap,
    blocks,
    holm,
    no_push_over_metrics,
    paired_interval,
    per_game_losses,
    probability_summary,
    two_sided_p,
)
from .modeling import SigmoidCalibration
from .recalibration_forecasts import (
    Cache,
    Season,
    build_seasons,
    code_hash,
    gate_d2,
    gate_r1,
    load_inputs,
)
from .total_shrink import shrink_probabilities
from .v40_model import (
    MODEL_NAMES,
    PROBABILITY_FLOOR,
    ScoreCalibration,
)
from .v41_market import MarketSettings, assign_tier, market_line

HOLDOUT = 2026
LAST_DEVELOPMENT = 2025
BENCHMARK = Path("market_history/exports/benchmark-20261221T203343Z")
LIVE_VERSION = "v40-ensemble-20261214-bc9417aa897115b5"
JOURNAL_SEASON = 2027
LOGLOSS_THRESHOLD = 0.002
BRIER_TOLERANCE = 0.0005
TIE = 0.0005
ALPHA = 0.05
ODDS = (1.91, 1.85)
STRICT_LEVEL = 0.95
W_GRID = np.round(np.arange(0, 101) / 100, 2)
W_WIDE = np.round(np.arange(-100, 201) / 100, 2)
Z_ALARM = 2.576
ALARM_WINDOW = 100
SIZING_GAMES = (100, 150, 200, 300, 400, 600)
P_NAMES = ("P0 Issued", "P1 Block normal", "P2 Pooled sigmoid", "P3 Pooled normal")
P_PREFERENCE = ("P1 Block normal", "P3 Pooled normal", "P2 Pooled sigmoid")
T_NAMES = ("T0 Robust bias v1", "T1 Zero-centred prior", "T2 Shrink to line", "T3 Pooled shape")
T_PREFERENCE = ("T1 Zero-centred prior", "T2 Shrink to line", "T3 Pooled shape")
REUSED = "reused holdout"


def _plain(value):
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(item) for item in value]
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def role(season: int) -> str:
    return REUSED if season == HOLDOUT else "development" if season <= LAST_DEVELOPMENT else "descriptive"


def clip(p) -> np.ndarray:
    return np.clip(np.asarray(p, dtype=float), PROBABILITY_FLOOR, 1 - PROBABILITY_FLOOR)


# --- A1 mappings -----------------------------------------------------------------------------------------------


def block_normal_input(margins, calibration: ScoreCalibration) -> np.ndarray:
    return ndtr((np.asarray(margins) + calibration.margin_bias) / calibration.margin_sigma)


def pooled_sigmoid(earlier: Sequence[tuple[np.ndarray, ScoreCalibration, np.ndarray]]) -> SigmoidCalibration:
    """(a, b) of sigmoid(a + b logit Φ((m + b_cal)/σ_cal)) on earlier seasons, each with its own block values."""
    inputs = np.concatenate([block_normal_input(m, c) for m, c, _ in earlier])
    outcomes = np.concatenate([y for _, _, y in earlier])
    return SigmoidCalibration.fit(clip(inputs), outcomes)


def pooled_normal(earlier_margins: np.ndarray, earlier_actual: np.ndarray) -> tuple[float, float]:
    residuals = np.asarray(earlier_actual) - np.asarray(earlier_margins)
    return float(residuals.mean()), float(residuals.std())


def a1_probabilities(margins, calibration: ScoreCalibration, sigmoid: SigmoidCalibration | None,
                     normal: tuple[float, float] | None) -> dict[str, np.ndarray]:
    values = {"P0 Issued": calibration.probabilities(margins),
              "P1 Block normal": calibration.probabilities(margins, method="normal")}
    if sigmoid is not None:
        values["P2 Pooled sigmoid"] = clip(sigmoid.apply(clip(block_normal_input(margins, calibration))))
    if normal is not None:
        values["P3 Pooled normal"] = clip(ndtr((np.asarray(margins) + normal[0]) / normal[1]))
    return values


# --- Paired comparisons and the decision rule ------------------------------------------------------------------


def paired(dates: Sequence[date], first: np.ndarray, second: np.ndarray) -> dict:
    """Mean of first - second with the block interval and the two-sided block p-value."""
    delta = np.asarray(first, dtype=float) - np.asarray(second, dtype=float)
    ci = paired_interval(dates, delta)
    draws = block_bootstrap(dates, lambda index: float(delta[index].mean()))
    return {"difference": float(delta.mean()), "ci": None if ci is None else ci["confidence_interval_95"],
            "p": two_sided_p(draws), "blocks": len(blocks(dates))}


def compare(dates, observed, variants: Mapping[str, np.ndarray], reference: str, names: Sequence[str]) -> list[dict]:
    rows = []
    brier_ref, loss_ref = per_game_losses(observed, variants[reference])
    for name in names:
        brier, loss = per_game_losses(observed, variants[name])
        rows.append({"comparison": f"{name} minus {reference}", "variant": name,
                     "log_loss": paired(dates, loss, loss_ref), "brier": paired(dates, brier, brier_ref)})
    for row, adjusted in zip(rows, holm([row["log_loss"]["p"] for row in rows]), strict=True):
        row["log_loss"]["p_holm"] = adjusted
    return rows


def decide(rows: Sequence[Mapping], summaries: Mapping[str, Mapping], reference: str,
           preference: Sequence[str]) -> dict:
    """The pre-registered switch rule on pooled development results."""
    qualified, reasons = [], {}
    for row in rows:
        why = []
        if not row["log_loss"]["difference"] < -LOGLOSS_THRESHOLD:
            why.append(f"log-loss difference {row['log_loss']['difference']:+.5f} not below -{LOGLOSS_THRESHOLD}")
        if not row["brier"]["difference"] <= BRIER_TOLERANCE:
            why.append(f"Brier difference {row['brier']['difference']:+.5f} above +{BRIER_TOLERANCE}")
        if row["log_loss"]["p_holm"] is None or not row["log_loss"]["p_holm"] < ALPHA:
            why.append(f"Holm p {row['log_loss']['p_holm']} not below {ALPHA}")
        reasons[row["variant"]] = why or ["qualifies"]
        if not why:
            qualified.append(row["variant"])
    if not qualified:
        return {"choice": reference, "qualified": [], "reasons": reasons}
    best = min(summaries[name]["log_loss"] for name in qualified)
    near = [name for name in preference if name in qualified and summaries[name]["log_loss"] <= best + TIE]
    return {"choice": near[0], "qualified": qualified, "reasons": reasons}


# --- A1 --------------------------------------------------------------------------------------------------------


def season_frame(value: Season) -> dict:
    mask = value.available
    points = value.points["ensemble"][mask]
    actual = value.actual[mask]
    return {"ids": [i for i, keep in zip(value.game_ids, mask, strict=True) if keep],
            "dates": [d for d, keep in zip(value.dates, mask, strict=True) if keep],
            "margin": points[:, 0] - points[:, 1], "total": points.sum(axis=1),
            "actual_margin": actual[:, 0] - actual[:, 1], "actual_total": actual.sum(axis=1),
            "home_win": (actual[:, 0] > actual[:, 1]).astype(float),
            "models": {name: value.points[name][mask] for name in MODEL_NAMES}}


def a1(g: Mapping[int, Season], frames: Mapping[int, dict], c4_ids: set[str]) -> dict:
    seasons = sorted(g)
    fitted, per_game = {}, {}
    for season in seasons[1:]:
        earlier = [j for j in seasons if j < season and j <= LAST_DEVELOPMENT]
        sigmoid = pooled_sigmoid([(frames[j]["margin"], g[j].calibrated(), frames[j]["home_win"]) for j in earlier])
        normal = pooled_normal(np.concatenate([frames[j]["margin"] for j in earlier]),
                               np.concatenate([frames[j]["actual_margin"] for j in earlier]))
        frame = frames[season]
        keep = np.asarray([season != HOLDOUT or i in c4_ids for i in frame["ids"]])
        probabilities = a1_probabilities(frame["margin"][keep], g[season].calibrated(), sigmoid, normal)
        fitted[season] = {"fit_seasons": earlier, "sigmoid": {"intercept": sigmoid.intercept, "slope": sigmoid.slope},
                          "pooled_bias": normal[0], "pooled_sigma": normal[1],
                          "block": {"method": g[season].calibrated().method,
                                    "margin_bias": g[season].calibrated().margin_bias,
                                    "margin_sigma": g[season].calibrated().margin_sigma,
                                    "sigmoid": g[season].calibration["sigmoid"],
                                    "block_games": g[season].audit["block_games"],
                                    "from": g[season].audit["block_from"], "through": g[season].audit["block_through"]}}
        per_game[season] = {"dates": [d for d, k in zip(frame["dates"], keep, strict=True) if k],
                            "y": frame["home_win"][keep], "p": probabilities}
    development = [s for s in per_game if s <= LAST_DEVELOPMENT]
    summaries, comparisons = [], []

    def evaluate(label: str, chosen: Sequence[int]) -> tuple[dict, list[dict]]:
        dates = [d for s in chosen for d in per_game[s]["dates"]]
        y = np.concatenate([per_game[s]["y"] for s in chosen])
        variants = {name: np.concatenate([per_game[s]["p"][name] for s in chosen]) for name in P_NAMES}
        table = {name: probability_summary(y, values) for name, values in variants.items()}
        for name, summary in table.items():
            summaries.append({"period": label, "role": role(max(chosen)), "variant": name,
                              **{k: v for k, v in summary.items() if k != "reliability"},
                              "reliability": summary["reliability"]})
        rows = compare(dates, y, variants, "P0 Issued", P_NAMES[1:])
        for row in rows:
            comparisons.append({"period": label, "role": role(max(chosen)), **row})
        return table, rows

    pooled_table, pooled_rows = evaluate(f"development pooled {development[0]}-{development[-1]}", development)
    for season in development:
        evaluate(f"{season - 1}-{str(season)[-2:]}", [season])
    if HOLDOUT in per_game:
        evaluate(f"{HOLDOUT - 1}-{str(HOLDOUT)[-2:]} ({REUSED})", [HOLDOUT])
    decision = decide(pooled_rows, pooled_table, "P0 Issued", P_PREFERENCE)
    return {"fitted": fitted, "summaries": summaries, "comparisons": comparisons, "decision": decision,
            "development_seasons": development, "per_game": per_game}


# --- A1 on the journal (descriptive) ---------------------------------------------------------------------------


def _moment(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def journal_rows(journal: Path, as_of: datetime) -> tuple[list[dict], list[tuple[dict, dict]], object]:
    """Ensemble forecasts, and settled games with their newest fresh ensemble forecast before tipoff (Stage 3)."""
    from .forecast_ledger import read_snapshot
    from .freshness import FreshnessIndex

    snapshot = read_snapshot(journal, now=as_of)
    fresh = FreshnessIndex(snapshot)
    ensemble = [row for row in snapshot.forecasts if row.get("variant") == "ensemble"
                and row.get("forecast_kind", "prospective") == "prospective"]
    finals = {row["fixture_id"]: row for row in snapshot.results
              if row.get("tipoff_utc") and row.get("result_status") != "conflict"
              and _moment(row["tipoff_utc"]) < _moment(row["observed_at_utc"]) <= as_of}
    by_fixture: dict[str, list[dict]] = {}
    for row in ensemble:
        by_fixture.setdefault(row["fixture_id"], []).append(row)
    settled = []
    for fixture, final in finals.items():
        rows = by_fixture.get(fixture, [])
        if not rows:
            continue
        tipoff = min(_moment(final["tipoff_utc"]), *(_moment(r["tipoff_utc"]) for r in rows))
        valid = [r for r in rows if _moment(r["generated_at_utc"]) < tipoff and not fresh.is_stale(r)]
        if valid:
            settled.append((final, max(valid, key=lambda r: (_moment(r["generated_at_utc"]), r["forecast_id"]))))
    return ensemble, settled, fresh


def date_interval(values: np.ndarray, days: Sequence[date]) -> dict | None:
    """Whole NBA dates resampled, only with at least 20 dates (the CLV rule)."""
    if len(set(days)) < 20:
        return None
    sums, counts = {}, {}
    for day, value in zip(days, values, strict=True):
        sums[day] = sums.get(day, 0.0) + float(value)
        counts[day] = counts.get(day, 0) + 1
    order = sorted(sums)
    totals, sizes = np.asarray([sums[k] for k in order]), np.asarray([counts[k] for k in order])
    sampled = np.random.default_rng(2027).integers(len(order), size=(2000, len(order)))
    means = totals[sampled].sum(axis=1) / sizes[sampled].sum(axis=1)
    return {"ci": np.quantile(means, [0.025, 0.975]).tolist(), "unit": "NBA dates", "groups": len(order)}


def a1_live(data_dir: Path, journal: Path, as_of: datetime, final: Mapping) -> dict:
    from .model_registry import load_ensemble_version

    ensemble, settled, _ = journal_rows(journal, as_of)
    sigmoid = SigmoidCalibration(final["sigmoid"]["intercept"], final["sigmoid"]["slope"])
    normal = (final["pooled_bias"], final["pooled_sigma"])
    artifacts = {}

    def variants(rows: Sequence[dict]) -> dict[str, np.ndarray]:
        out = {name: [] for name in P_NAMES}
        for row in rows:
            version = row["model_version"]
            if version not in artifacts:
                artifacts[version] = load_ensemble_version(data_dir, version).calibrations["ensemble"]
            values = a1_probabilities(np.asarray([float(row["projected_margin"])]), artifacts[version], sigmoid, normal)
            out["P0 Issued"].append(float(row["p_selected_home"]))
            for name in P_NAMES[1:]:
                out[name].append(float(values[name][0]))
        return {name: np.asarray(v) for name, v in out.items()}

    newest: dict[str, dict] = {}
    for row in ensemble:
        if row["model_version"] != LIVE_VERSION:
            continue
        held = newest.get(row["fixture_id"])
        if held is None or (row["generated_at_utc"], row["forecast_id"]) > (held["generated_at_utc"], held["forecast_id"]):
            newest[row["fixture_id"]] = row
    live = list(newest.values())
    change = []
    if live:
        values = variants(live)
        stored = values["P0 Issued"]
        recomputed = artifacts[LIVE_VERSION].probabilities(np.asarray([float(r["projected_margin"]) for r in live]))
        for name in P_NAMES:
            delta = np.abs(values[name] - stored)
            change.append({"variant": name, "forecasts": len(live), "mean_abs_change": float(delta.mean()),
                           "max_abs_change": float(delta.max()), "share_above_0_9": float(np.mean(values[name] > 0.9)),
                           "share_below_0_1": float(np.mean(values[name] < 0.1)),
                           "min_p": float(values[name].min()), "max_p": float(values[name].max())})
        reproduction = float(np.max(np.abs(recomputed - stored)))
    else:
        reproduction = None
    scored = []
    if settled:
        values = variants([row for _, row in settled])
        y = np.asarray([float(f["home_score"] > f["away_score"]) for f, _ in settled])
        days = [date.fromisoformat(f["game_date"]) for f, _ in settled]
        for name in P_NAMES:
            summary = probability_summary(y, values[name])
            entry = {"variant": name, "role": "descriptive (2026-27 journal, periodic protocol)",
                     **{k: v for k, v in summary.items() if k != "reliability"}}
            if name != "P0 Issued":
                _, loss = per_game_losses(y, values[name])
                _, base = per_game_losses(y, values["P0 Issued"])
                entry["log_loss_difference"] = float((loss - base).mean())
                entry["log_loss_difference_interval"] = date_interval(loss - base, days)
            scored.append(entry)
        versions = Counter(row["model_version"] for _, row in settled)
    else:
        versions = Counter()
    return {"live_version": LIVE_VERSION, "live_method": artifacts.get(LIVE_VERSION).method if live else None,
            "live_issued_reproduction_max_abs": reproduction, "live_change": change, "settled_scoring": scored,
            "settled_games": len(settled), "settled_versions": dict(versions)}


# --- A2 --------------------------------------------------------------------------------------------------------


def nopush_loglik_matrix(shape: np.ndarray, gaps: np.ndarray, lines: np.ndarray, over: np.ndarray,
                         grid: np.ndarray) -> np.ndarray:
    """Per-line no-push log likelihood of T2 for each w (lines x grid); the empirical rule of v4.1."""
    r = np.sort(np.asarray(shape, dtype=float) - np.median(shape))
    n = len(r)
    shift = np.outer(gaps, grid)  # w (F - L)
    half = (2 * lines) % 2 == 1
    over_count = np.where(half[:, None], n - np.searchsorted(r, -shift, side="right"),
                          n - np.searchsorted(r, 0.5 - shift, side="right"))
    under_count = np.where(half[:, None], n - over_count, np.searchsorted(r, -0.5 - shift, side="left"))
    p_over, p_under = (over_count + 0.5) / (n + 1), (under_count + 0.5) / (n + 1)
    p = p_over / (p_over + p_under)
    return np.where(over[:, None], np.log(p), np.log1p(-p))


def fit_w(matrices: Sequence[np.ndarray], grid: np.ndarray = W_GRID) -> float:
    total = sum(matrix.sum(axis=0) for matrix in matrices)
    return float(grid[int(np.argmax(total))])


def w_interval(matrix: np.ndarray, dates: Sequence[date], grid: np.ndarray) -> list[float] | None:
    groups = blocks(dates)
    if len(groups) < 8:
        return None
    sums = np.stack([matrix[index].sum(axis=0) for index in groups])
    sampled = np.random.default_rng(2027).integers(len(groups), size=(2000, len(groups)))
    picks = grid[np.argmax(sums[sampled].sum(axis=1), axis=1)]
    return np.quantile(picks, [0.025, 0.975]).tolist()


def lines_frame(g: Mapping[int, Season], frames: Mapping[int, dict], joined: Sequence[Mapping],
                v3_totals: Mapping[str, float]) -> dict[int, dict]:
    market = {row["fixture_id"]: row for row in joined}
    out = {}
    for season, frame in frames.items():
        keep, line_values = [], []
        for index, game_id in enumerate(frame["ids"]):
            row = market.get(game_id)
            if row is None or not row["score_agrees"] or row["market_total"] is None or row["spread"] is None:
                continue
            try:
                market_line(row["market_total"])
            except ValueError:
                continue
            keep.append(index)
            line_values.append(float(row["market_total"]))
        keep = np.asarray(keep, dtype=int)
        models = np.stack([frame["models"][name][keep].sum(axis=1) for name in MODEL_NAMES], axis=1)
        v3 = np.asarray([v3_totals.get(frame["ids"][i], np.nan) for i in keep])
        five = np.column_stack((v3, models))
        ranges = np.where(np.all(np.isfinite(five), axis=1), np.nanmax(five, axis=1) - np.nanmin(five, axis=1), np.nan)
        out[season] = {"ids": [frame["ids"][i] for i in keep], "dates": [frame["dates"][i] for i in keep],
                       "forecast": frame["total"][keep], "actual": frame["actual_total"][keep],
                       "line": np.asarray(line_values), "range": ranges,
                       "shape_block": g[season].calibrated().residual_total}
    return out


def errors_of(frame: Mapping) -> list[Error]:
    return [Error(day.isoformat(), game_id, float(actual - forecast)) for day, game_id, actual, forecast in
            zip(frame["dates"], frame["ids"], frame["actual_total"], frame["total"], strict=True)]


def prior_before(season: int) -> Prior | None:
    rows = [row for row in read_table()["families"]["ensemble"]["total"] if row["season_end_year"] < season]
    if len(rows) < 2:
        return None
    return Prior.from_seasons([row["median"] for row in rows], [row["se"] for row in rows])


def price_season(lines: Mapping, frame: Mapping, pooled_shape: np.ndarray, w: float, result_dates: Sequence[date],
                 odds: float, level: float = CREDIBLE_LEVEL) -> dict[str, list[dict]]:
    """Every A2 variant on every line of one season at one price."""
    prior = prior_before(lines["season"])
    zero = replace(prior, mean=0.0)
    rolling = RollingBias(result_dates, errors_of(frame))
    settings = MarketSettings(odds=odds)
    out = {name: [] for name in T_NAMES}
    shape_block = lines["shape_block"]
    for i, game_id in enumerate(lines["ids"]):
        day = lines["dates"][i]
        forecast, line, actual, model_range = (float(lines["forecast"][i]), float(lines["line"][i]),
                                               float(lines["actual"][i]), lines["range"][i])
        model_range = None if not np.isfinite(model_range) else float(model_range)
        evidence = rolling.evidence(day)
        priced = {}
        for name, chosen_prior, shape in (("T0 Robust bias v1", prior, shape_block),
                                          ("T1 Zero-centred prior", zero, shape_block),
                                          ("T3 Pooled shape", zero, pooled_shape)):
            posterior = combine(chosen_prior, evidence, level)
            price = robust_price(shape, forecast, line, odds, odds, posterior)
            priced[name] = {**price, "tier_ev": price["ev_robust"], "b_hat": posterior.b_hat, "s": posterior.s,
                            "bias_source": "b_cur" if evidence.median is not None else "prior alone"}
        p_over, p_under, p_push = shrink_probabilities(shape_block, forecast, line, w)
        ev_over, ev_under = expected_value(p_over, p_push, odds), expected_value(p_under, p_push, odds)
        side = "OVER" if ev_over > ev_under else "UNDER" if ev_under > ev_over else (
            "OVER" if forecast >= line else "UNDER")
        priced["T2 Shrink to line"] = {"p_over": p_over, "p_under": p_under, "p_push": p_push, "side": side,
                                       "ev": ev_over if side == "OVER" else ev_under, "ev_robust": None,
                                       "tier_ev": ev_over if side == "OVER" else ev_under, "w": w}
        for name, price in priced.items():
            tier, reason = assign_tier(price["tier_ev"], model_range, settings)
            result, profit = settle(actual, line, price["side"], odds)
            out[name].append({"season": lines["season"], "fixture_id": game_id, "date": day, "line": line,
                              "forecast": forecast, "actual": actual, "model_range": model_range, "odds": odds,
                              "variant": name, "p_over": price["p_over"], "p_under": price["p_under"],
                              "p_push": price["p_push"], "side": price["side"], "ev": price["ev"],
                              "ev_robust": price.get("ev_robust"), "tier": tier, "tier_reason": reason,
                              "result": result, "profit": profit, "b_hat": price.get("b_hat"), "s": price.get("s"),
                              "bias_source": price.get("bias_source"), "w": price.get("w")})
    return out


def nopush(rows: Sequence[Mapping]) -> tuple[list[date], np.ndarray, np.ndarray, np.ndarray]:
    settled = [row for row in rows if row["actual"] != row["line"]]
    dates = [row["date"] for row in settled]
    over = np.asarray([row["actual"] > row["line"] for row in settled], dtype=float)
    p = clip([row["p_over"] / (row["p_over"] + row["p_under"]) for row in settled])
    return dates, over, p, np.asarray([row["p_over"] for row in settled])


def a2(g, frames, lines, result_dates) -> dict:
    seasons = sorted(lines)
    for season in seasons:
        lines[season]["season"] = season
    matrices = {}
    for season in seasons:
        item = lines[season]
        over = item["actual"] > item["line"]
        keep = item["actual"] != item["line"]
        matrices[season] = {grid_name: nopush_loglik_matrix(item["shape_block"], (item["forecast"] - item["line"])[keep],
                                                            item["line"][keep], over[keep], grid)
                            for grid_name, grid in (("constrained", W_GRID), ("wide", W_WIDE))}
        matrices[season]["dates"] = [d for d, k in zip(item["dates"], keep, strict=True) if k]
    development = [s for s in seasons if s <= LAST_DEVELOPMENT and prior_before(s) is not None
                   and any(j < s for j in seasons)]
    scored = development + ([HOLDOUT] if HOLDOUT in seasons else [])
    weights, priced = {}, {odds: {} for odds in ODDS}
    strict = {}
    for season in scored:
        earlier = [j for j in seasons if j < season and j <= LAST_DEVELOPMENT]
        w = fit_w([matrices[j]["constrained"] for j in earlier])
        weights[season] = {"fit_seasons": earlier, "w": w,
                           "w_unconstrained": fit_w([matrices[j]["wide"] for j in earlier], W_WIDE)}
        pooled_shape = np.concatenate([frames[j]["actual_total"] - frames[j]["total"] for j in earlier])
        for odds in ODDS:
            priced[odds][season] = price_season(lines[season], frames[season], pooled_shape, w, result_dates, odds)
        strict[season] = price_season(lines[season], frames[season], pooled_shape, w, result_dates, ODDS[1],
                                      STRICT_LEVEL)
    final_fit = [j for j in seasons if j <= LAST_DEVELOPMENT]
    final_matrix = np.concatenate([matrices[j]["constrained"] for j in final_fit])
    final_wide = np.concatenate([matrices[j]["wide"] for j in final_fit])
    final_dates = [d for j in final_fit for d in matrices[j]["dates"]]
    w_report = {"fit_seasons": final_fit, "lines": len(final_dates), "w": fit_w([final_matrix]),
                "w_unconstrained": fit_w([final_wide], W_WIDE),
                "w_interval": w_interval(final_matrix, final_dates, W_GRID),
                "w_unconstrained_interval": w_interval(final_wide, final_dates, W_WIDE),
                "loglik_profile": {f"{w:.2f}": float(final_matrix[:, k].mean()) for k, w in enumerate(W_GRID)
                                   if k % 10 == 0}}
    lo = w_report["w_unconstrained_interval"]
    w_report["reading"] = ("w ≈ 0: the model adds nothing to the line" if lo is not None and lo[0] <= 0 else
                           "w interval excludes 0")
    summaries, comparisons = [], []

    def evaluate(label: str, chosen: Sequence[int]) -> tuple[dict, list[dict]]:
        by_variant = {name: [row for s in chosen for row in priced[1.91][s][name]] for name in T_NAMES}
        dates, over, _, _ = nopush(by_variant[T_NAMES[0]])
        variants = {name: nopush(rows)[2] for name, rows in by_variant.items()}
        table = {}
        for name, rows in by_variant.items():
            settled = [row for row in rows if row["actual"] != row["line"]]
            metrics = no_push_over_metrics(np.asarray([r["p_over"] for r in settled]),
                                           np.asarray([r["p_under"] for r in settled]), over)
            table[name] = {"log_loss": metrics["log_loss"], "brier": metrics["brier"]}
            summaries.append({"period": label, "role": role(max(chosen)), "variant": name, **metrics})
        rows = compare(dates, over, variants, T_NAMES[0], T_NAMES[1:])
        for row in rows:
            comparisons.append({"period": label, "role": role(max(chosen)), **row})
        return table, rows

    pooled_table, pooled_rows = evaluate(f"development pooled {development[0]}-{development[-1]}", development)
    for season in development:
        evaluate(f"{season - 1}-{str(season)[-2:]}", [season])
    if HOLDOUT in priced[1.91]:
        evaluate(f"{HOLDOUT - 1}-{str(HOLDOUT)[-2:]} ({REUSED})", [HOLDOUT])
    decision = decide(pooled_rows, pooled_table, T_NAMES[0], T_PREFERENCE)
    return {"development_seasons": development, "weights": weights, "w_report": w_report, "summaries": summaries,
            "comparisons": comparisons, "decision": decision, "priced": priced, "strict": strict}


def gate_r2(priced_2026: Sequence[Mapping], backtest_csv: Path) -> dict:
    import csv

    with backtest_csv.open(encoding="utf-8", newline="") as stream:
        stored = {row["fixture_id"]: row for row in csv.DictReader(stream)
                  if row["target"] == "total" and row["method"] == "Robust bias v1" and float(row["odds"]) == 1.91}
    worst, mismatched = 0.0, []
    for row in priced_2026:
        other = stored[row["fixture_id"]]
        worst = max(worst, abs(row["p_over"] - float(other["p_over"])), abs(row["p_under"] - float(other["p_under"])),
                    abs(row["ev_robust"] - float(other["ev_robust"])))
        if row["side"] != other["side"] or row["tier"] != other["tier"]:
            mismatched.append(row["fixture_id"])
    result = {"lines": len(priced_2026), "stored": len(stored), "max_abs_difference": worst,
              "side_or_tier_mismatches": len(mismatched), "tolerance": 1e-9}
    result["passed"] = len(priced_2026) == len(stored) and worst <= 1e-9 and not mismatched
    if not result["passed"]:
        raise RuntimeError(f"R2 failed: {result}")
    return result


# --- A3 --------------------------------------------------------------------------------------------------------

SEGMENTS = ("All lines", "A", "B", "A+B", "PASS")


def in_segment(tier: str, segment: str) -> bool:
    return segment == "All lines" or tier == segment or (segment == "A+B" and tier in ("A", "B"))


def a3(result: Mapping) -> dict:
    rows, clv = [], []
    development = result["development_seasons"]
    for odds in ODDS:
        for name in T_NAMES:
            periods = [(f"development pooled {development[0]}-{development[-1]}", development)]
            periods += [(f"{s - 1}-{str(s)[-2:]}", [s]) for s in development]
            if HOLDOUT in result["priced"][odds]:
                periods.append((f"{HOLDOUT - 1}-{str(HOLDOUT)[-2:]} ({REUSED})", [HOLDOUT]))
            for label, chosen in periods:
                lines = [row for s in chosen for row in result["priced"][odds][s][name]]
                for segment in SEGMENTS:
                    summary = tier_summary([row for row in lines if in_segment(row["tier"], segment)])
                    rows.append({"odds": odds, "odds_note": "assumed price", "break_even": 1 / odds,
                                 "variant": name, "period": label, "role": role(max(chosen)),
                                 "segment": segment, **summary})
            for season in sorted(result["priced"][odds]):
                lines = result["priced"][odds][season][name]
                clv.append({"odds": odds, "variant": name, "season": season, "role": role(season),
                            "lines": len(lines), "a_lines": sum(r["tier"] == "A" for r in lines),
                            "b_lines": sum(r["tier"] == "B" for r in lines),
                            "ab_lines": sum(r["tier"] in ("A", "B") for r in lines)})
    strict = []
    for season, priced in sorted(result["strict"].items()):
        for name in ("T0 Robust bias v1", "T1 Zero-centred prior", "T3 Pooled shape"):
            lines = priced[name]
            summary = tier_summary([row for row in lines if row["tier"] in ("A", "B")])
            strict.append({"odds": ODDS[1], "credible_level": STRICT_LEVEL, "variant": name, "season": season,
                           "role": role(season), "a_lines": sum(r["tier"] == "A" for r in lines),
                           "b_lines": sum(r["tier"] == "B" for r in lines), "ab_hit_rate_descriptive": summary["hit_rate"],
                           "ab_hit_ci_descriptive": [summary["hit_ci_low"], summary["hit_ci_high"]]})
    overlap = []
    for odds in ODDS:
        for season in sorted(result["priced"][odds]):
            base = {r["fixture_id"]: r for r in result["priced"][odds][season][T_NAMES[0]]}
            for name in T_NAMES[1:]:
                both = sum(base[r["fixture_id"]]["tier"] in ("A", "B") and r["tier"] in ("A", "B")
                           and base[r["fixture_id"]]["side"] == r["side"] for r in result["priced"][odds][season][name])
                overlap.append({"status": "supplementary", "odds": odds, "season": season, "variant": name,
                                "ab_lines_shared_with_T0_same_side": both})
    return {"tiers": rows, "clv_ab_counts": clv, "stricter": strict, "overlap_with_t0": overlap}


# --- A4 --------------------------------------------------------------------------------------------------------


def a4(g: Mapping[int, Season], f: Mapping[int, Season], journal: Path, as_of: datetime) -> dict:
    sizing = []
    development = [s for s in sorted(g) if s <= LAST_DEVELOPMENT and s in f]
    for games in SIZING_GAMES:
        widths = {"total_mae": [], "log_loss": []}
        units = Counter()
        blocks: list[int] = []
        for season in development:
            gs, fs = g[season], f[season]
            index = {game_id: i for i, game_id in enumerate(fs.game_ids)}
            calibration = gs.calibrated()
            order = [i for i, game_id in enumerate(gs.game_ids) if gs.available[i] and game_id in index
                     and np.all(np.isfinite(fs.points["ensemble"][index[game_id]]))]
            for start in range(0, len(order) - games + 1, 100):
                chosen = order[start:start + games]
                other = [index[gs.game_ids[i]] for i in chosen]
                actual = gs.actual[chosen]
                gp, fp = gs.points["ensemble"][chosen], fs.points["ensemble"][other]
                d_mae = np.abs(actual.sum(1) - fp.sum(1)) - np.abs(actual.sum(1) - gp.sum(1))
                y = (actual[:, 0] > actual[:, 1]).astype(float)
                pg = calibration.probabilities(gp[:, 0] - gp[:, 1], method="normal")
                pf = calibration.probabilities(fp[:, 0] - fp[:, 1], method="normal")
                d_ll = per_game_losses(y, pf)[1] - per_game_losses(y, pg)[1]
                days = [gs.dates[i] for i in chosen]
                fortnights = {day.toordinal() // 14 for day in days}
                blocks.append(len(fortnights))
                for key, delta in (("total_mae", d_mae), ("log_loss", d_ll)):
                    if len(fortnights) >= 8:
                        ci = paired_interval(days, delta)["confidence_interval_95"]
                        unit = "14-day blocks"
                    else:
                        found = date_interval(delta, days)
                        if found is None:
                            continue
                        ci, unit = found["ci"], "NBA dates"
                    widths[key].append((ci[1] - ci[0]) / 2)
                    units[unit] += 1
        sizing.append({"games": games, "windows": len(widths["total_mae"]),
                       "total_mae_half_width_median": float(np.median(widths["total_mae"])) if widths["total_mae"] else None,
                       "log_loss_half_width_median": float(np.median(widths["log_loss"])) if widths["log_loss"] else None,
                       "units": dict(units),
                       "median_14_day_blocks": float(np.median(blocks)) if blocks else None})
    ensemble, settled, fresh = journal_rows(journal, as_of)
    by_fixture: dict[str, set] = {}
    for row in ensemble:
        if (row["tipoff_utc"][:10] >= "2026-12-15" and _moment(row["generated_at_utc"]) < _moment(row["tipoff_utc"])
                and not fresh.is_stale(row)):
            by_fixture.setdefault(row["fixture_id"], set()).add(row["model_version"])
    common = sum(LIVE_VERSION in versions and len(versions) > 1 for versions in by_fixture.values())
    return {"sizing": sizing, "sizing_note": "paired G_k minus F_k per-game differences in development seasons; "
            "windows of N consecutive games every 100 games; log loss uses the block normal of G_k for both",
            "journal": {"fixtures_with_fresh_ensemble_forecasts_tipoff_from_2026-12-15_utc": len(by_fixture),
                        "fixtures_with_bc9417_and_another_version": common,
                        "settled_fixtures_with_bc9417_and_another_version": sum(
                            final["fixture_id"] in by_fixture and LIVE_VERSION in by_fixture[final["fixture_id"]]
                            and len(by_fixture[final["fixture_id"]]) > 1 for final, _ in settled),
                        "versions": dict(Counter(v for versions in by_fixture.values() for v in versions))}}


# --- A5 --------------------------------------------------------------------------------------------------------


def episodes(flags: Sequence[bool]) -> int:
    return sum(1 for i, flag in enumerate(flags) if flag and (i == 0 or not flags[i - 1]))


def alarm_rows(label: str, season_role: str, days: Sequence[date], fires: Mapping[str, list]) -> list[dict]:
    rows = []
    for name, values in fires.items():
        evaluated = [(day, flag) for day, flag in zip(days, values, strict=True) if flag is not None]
        flags = [flag for _, flag in evaluated]
        first = next((day for day, flag in evaluated if flag), None)
        rows.append({"period": label, "role": season_role, "alarm": name, "dates_evaluated": len(evaluated),
                     "dates_firing": int(sum(flags)), "share_firing": (sum(flags) / len(flags)) if flags else None,
                     "episodes": episodes(flags), "first_firing": first})
    return rows


def bias_fires(rolling: RollingBias, day: date, prior: Prior | None) -> bool | None:
    evidence = rolling.evidence(day)
    if prior is None or evidence.median is None:
        return None
    return bool(abs(evidence.median - prior.mean) > Z_ALARM * math.sqrt(prior.variance + evidence.se ** 2))


def window_fires(values: Sequence[tuple[date, float]], day: date, reference: float, sd: float) -> bool | None:
    earlier = [value for when, value in values if when < day][-ALARM_WINDOW:]
    if len(earlier) < ALARM_WINDOW:
        return None
    return bool(np.mean(earlier) > reference + Z_ALARM * sd / math.sqrt(ALARM_WINDOW))


def a5(g, frames, a1_result, a2_choice: str, result_dates, journal: Path, as_of: datetime) -> dict:
    rows, references = [], {}
    choice = a1_result["decision"]["choice"]
    probability_names = ["P0 Issued"] + ([choice] if choice != "P0 Issued" else [])
    seasons = sorted(frames)
    for season in seasons[1:]:
        earlier = [j for j in seasons if j < season and j <= LAST_DEVELOPMENT]
        abs_errors = np.concatenate([np.abs(frames[j]["actual_total"] - frames[j]["total"]) for j in earlier])
        reference = {"seasons": earlier, "total_mae": float(abs_errors.mean()), "total_abs_sd": float(abs_errors.std(ddof=1))}
        frame = frames[season]
        days = sorted(set(frame["dates"]))
        fires: dict[str, list] = {}
        prior = prior_before(season)
        rolling = RollingBias(result_dates, errors_of(frame))
        fires["total bias (T0 prior)"] = [bias_fires(rolling, d, prior) for d in days]
        fires["total bias (zero-centred prior, supplementary)"] = [bias_fires(rolling, d, None if prior is None else
                                                               replace(prior, mean=0.0)) for d in days]
        errors = sorted(zip(frame["dates"], np.abs(frame["actual_total"] - frame["total"])), key=lambda x: x[0])
        fires["total MAE (100 games)"] = [window_fires(errors, d, reference["total_mae"], reference["total_abs_sd"])
                                          for d in days]
        for name in probability_names:
            earlier_losses = []
            for j in earlier:
                if j in a1_result["per_game"]:
                    earlier_losses.append(per_game_losses(a1_result["per_game"][j]["y"],
                                                          a1_result["per_game"][j]["p"][name])[1])
                else:  # the first season has no pooled variants: its own issued mapping
                    p = g[j].calibrated().probabilities(frames[j]["margin"])
                    earlier_losses.append(per_game_losses(frames[j]["home_win"], p)[1] if name == "P0 Issued" else
                                          np.empty(0))
            pooled = np.concatenate(earlier_losses)
            if not len(pooled):
                continue
            current = a1_result["per_game"].get(season)
            if current is None:
                continue
            losses = per_game_losses(current["y"], current["p"][name])[1]
            values = sorted(zip(current["dates"], losses), key=lambda x: x[0])
            reference[f"log_loss {name}"] = float(pooled.mean())
            reference[f"log_loss_sd {name}"] = float(pooled.std(ddof=1))
            fires[f"log loss (100 games, {name})"] = [window_fires(values, d, float(pooled.mean()),
                                                                   float(pooled.std(ddof=1))) for d in days]
        references[season] = reference
        rows += alarm_rows(f"{season - 1}-{str(season)[-2:]}", role(season), days, fires)
    # 2026-27 journal, descriptive: production prior, reference from G_2021-G_2026.
    _, settled, _ = journal_rows(journal, as_of)
    if settled:
        last = [j for j in seasons]
        abs_errors = np.concatenate([np.abs(frames[j]["actual_total"] - frames[j]["total"]) for j in last])
        issued = np.concatenate([per_game_losses(frames[j]["home_win"],
                                                 g[j].calibrated().probabilities(frames[j]["margin"]))[1]
                                 for j in last])
        errors = [Error(f["game_date"], f["fixture_id"], float(f["home_score"] + f["away_score"]
                                                                - float(r["projected_total"]))) for f, r in settled]
        days = sorted({date.fromisoformat(f["game_date"]) for f, _ in settled})
        rolling = RollingBias(result_dates, errors)
        production = prior_before(JOURNAL_SEASON)  # rows before 2026-27 only
        values = sorted((date.fromisoformat(f["game_date"]), abs(e.value)) for (f, _), e in zip(settled, errors, strict=True))
        y = np.asarray([float(f["home_score"] > f["away_score"]) for f, _ in settled])
        p = np.asarray([float(r["p_selected_home"]) for _, r in settled])
        losses = sorted(zip([date.fromisoformat(f["game_date"]) for f, _ in settled], per_game_losses(y, p)[1]))
        fires = {"total bias (production prior)": [bias_fires(rolling, d, production) for d in days],
                 "total bias (zero-centred prior, supplementary)": [bias_fires(rolling, d, replace(production, mean=0.0)) for d in days],
                 "total MAE (100 games)": [window_fires(values, d, float(abs_errors.mean()), float(abs_errors.std(ddof=1)))
                                           for d in days],
                 "log loss (100 games, P0 Issued)": [window_fires(losses, d, float(issued.mean()),
                                                                  float(issued.std(ddof=1))) for d in days]}
        rows += alarm_rows("2026-27 journal", "descriptive", days, fires)
    return {"rows": rows, "references": references, "a2_choice_for_bias_alarm": a2_choice}


# --- Orchestration ---------------------------------------------------------------------------------------------


def provenance(study_file: str | Path) -> dict:
    """The git commit, whether src or tests differ from it, and a hash of the calling study's file.

    The pathspecs start at the root of the worktree, because git runs in the folder of ``study_file``. ``git_dirty`` is
    None when git cannot tell.
    """
    import hashlib
    import subprocess

    here = Path(study_file).resolve()

    def git(*args: str) -> str | None:
        try:
            return subprocess.run(["git", *args], cwd=here.parent, capture_output=True, text=True,
                                  check=True).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            return None

    status = git("status", "--porcelain", "--", ":/src", ":/tests")
    return {"git_head": git("rev-parse", "HEAD"), "git_dirty": None if status is None else bool(status),
            "study_file": here.name, "study_file_sha256": hashlib.sha256(here.read_bytes()).hexdigest()}


def _csv(path: Path, rows: Sequence[Mapping]) -> None:
    from .forecast_ledger import write_csv

    columns = tuple(dict.fromkeys(key for row in rows for key in row)) or ("empty",)
    cells = [{key: (json.dumps(_plain(value)) if isinstance(value, list | dict) else _plain(value))
              for key, value in row.items()} for row in rows]
    write_csv(path, columns, cells)


def _flatten(rows: Sequence[Mapping]) -> list[dict]:
    out = []
    for row in rows:
        flat = {}
        for key, value in row.items():
            if isinstance(value, dict) and key in ("log_loss", "brier"):
                for inner, item in value.items():
                    flat[f"{key}_{inner}"] = item
            elif key != "reliability":
                flat[key] = value
        out.append(flat)
    return out


def run(data_dir: Path, output: Path, cache_root: Path | None, as_of: datetime) -> int:
    from .daily_forecast import load_frozen_model
    from .market_history import load_snapshot
    from .market_history_data import join, read_dataset
    from .market_history_forecasts import elo_gate, v3_gate
    from .v31_experiment import _new_directory, _write_json

    data_dir, output = data_dir.resolve(), output.resolve()
    if output.is_relative_to(data_dir):
        raise ValueError("The output directory must lie outside the data directory")
    if output.exists():
        raise ValueError(f"{output} already exists")
    started = datetime.now(UTC)
    inputs = load_inputs(data_dir)
    cache = Cache(cache_root, code_hash(), inputs.input_hash)
    g, f, dropped = build_seasons(inputs, cache)
    gates = {"R1": gate_r1(g[HOLDOUT], inputs.ensemble, data_dir / BENCHMARK / "games.csv"), "D2": gate_d2(f)}
    frozen = load_frozen_model(data_dir)
    v3 = frozen.predict_many(inputs.rows)
    points = {"v3": np.asarray([(item.projected_home_points, item.projected_away_points) for item in v3])}
    probability = {"v3": np.asarray([item.home_win_probability for item in v3])}
    gates["R3"] = {"v3": v3_gate(data_dir, inputs.rows, points, probability), "elo": elo_gate(data_dir, inputs.rows)}
    v3_totals = {row.game.game_id: float(points["v3"][i].sum()) for i, row in enumerate(inputs.rows)
                 if row.game.season_end_year >= 2023}
    print("Gates R1, D2 and R3 passed")
    frames = {season: season_frame(value) for season, value in g.items()}
    raw, _ = load_snapshot(data_dir)
    joined, _ = join(read_dataset(raw), inputs.history)
    lines = lines_frame(g, frames, joined, v3_totals)
    c4 = set(lines[HOLDOUT]["ids"])
    if len(c4) != 1222:
        raise RuntimeError(f"The 2025-26 line cohort has {len(c4)} games, not C4's 1,222")
    result_dates = sorted({game.game_date for game in inputs.history})
    first = a1(g, frames, c4)
    print("A1 done:", first["decision"]["choice"])
    second = a2(g, frames, lines, result_dates)
    gates["R2"] = gate_r2(second["priced"][1.91][HOLDOUT]["T0 Robust bias v1"], data_dir / BENCHMARK / "backtest_lines.csv")
    print("A2 done:", second["decision"]["choice"], "; R2 passed")
    third = a3(second)
    journal = data_dir / "exports" / "current" / "forecast_ledger.sqlite3"
    final_season = max(first["fitted"])
    live = a1_live(data_dir, journal, as_of, first["fitted"][final_season])
    fourth = a4(g, f, journal, as_of)
    fifth = a5(g, frames, first, second["decision"]["choice"], result_dates, journal, as_of)
    with _new_directory(output) as pending:
        _csv(pending / "a1_summary.csv", [{k: v for k, v in r.items() if k != "reliability"} for r in first["summaries"]])
        _csv(pending / "a1_reliability.csv", [{"period": r["period"], "variant": r["variant"], **item}
                                              for r in first["summaries"] for item in r["reliability"]])
        _csv(pending / "a1_comparisons.csv", _flatten(first["comparisons"]))
        _csv(pending / "a1_live_change.csv", live["live_change"])
        _csv(pending / "a1_journal_scoring.csv", live["settled_scoring"])
        _csv(pending / "a2_summary.csv", [{k: v for k, v in r.items() if k != "reliability"} for r in second["summaries"]])
        _csv(pending / "a2_reliability.csv", [{"period": r["period"], "variant": r["variant"], **item}
                                              for r in second["summaries"] for item in (r.get("reliability") or [])])
        _csv(pending / "a2_comparisons.csv", _flatten(second["comparisons"]))
        _csv(pending / "a2_lines.csv", [row for odds in ODDS for s in second["priced"][odds]
                                        for name in T_NAMES for row in second["priced"][odds][s][name]])
        _csv(pending / "a3_tiers.csv", third["tiers"])
        _csv(pending / "a3_clv_ab_counts.csv", third["clv_ab_counts"])
        _csv(pending / "a3_stricter.csv", third["stricter"])
        _csv(pending / "a3_overlap.csv", third["overlap_with_t0"])
        _csv(pending / "a4_sizing.csv", fourth["sizing"])
        _csv(pending / "a5_alarms.csv", fifth["rows"])
        _write_json(pending / "summary.json", _plain({
            "started_utc": started.isoformat(), "as_of_utc": as_of.isoformat(), "code_hash": code_hash(),
            "provenance": provenance(__file__),
            "input_hash": inputs.input_hash, "cache": None if cache.folder is None else str(cache.folder),
            "gates": gates, "dropped_seasons": dropped,
            "seasons": {s: {"games": len(v.game_ids), "available": int(v.available.sum()), **v.audit,
                            "fusion": v.fusion} for s, v in g.items()},
            "a1": {"fitted": first["fitted"], "decision": first["decision"],
                   "development_seasons": first["development_seasons"]},
            "a1_live": {k: v for k, v in live.items() if k not in ("live_change", "settled_scoring")},
            "a2": {"decision": second["decision"], "development_seasons": second["development_seasons"],
                   "weights": second["weights"], "w_report": second["w_report"]},
            "a4": {"journal": fourth["journal"], "sizing_note": fourth["sizing_note"]},
            "a5": {"references": fifth["references"], "a2_choice": fifth["a2_choice_for_bias_alarm"]},
            "line_cohort": {s: len(v["ids"]) for s, v in lines.items()},
        }))
    print(f"Written to {output}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True, help="A copy of the data directory")
    parser.add_argument("--output", type=Path, required=True, help="A new directory outside the data directory")
    parser.add_argument("--cache", type=Path, help="Folder for per-season forecasts, so a rerun resumes")
    parser.add_argument("--as-of", help="UTC time of the journal view (default: now)")
    args = parser.parse_args(argv)
    as_of = datetime.fromisoformat(args.as_of) if args.as_of else datetime.now(UTC)
    if as_of.utcoffset() is None:
        raise SystemExit("--as-of needs a time zone")
    return run(args.data_dir, args.output, args.cache, as_of)


if __name__ == "__main__":
    raise SystemExit(main())
