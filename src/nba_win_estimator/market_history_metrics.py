"""Point, information and probability metrics of the market benchmark, with calendar-block uncertainty.

Errors are actual minus forecast. Intervals resample non-overlapping 14-day calendar blocks with replacement, 2,000
times with seed 2027: the scheme of ``v40_experiment._block_interval``, which supplies the paired MAE intervals.
``block_bootstrap`` draws the same block indices for statistics that are not a mean of per-game values, such as the
encompassing slope or a segment-minus-complement difference.
"""

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date

import numpy as np

from .modeling import reliability_bins
from .v40_experiment import BOOTSTRAP_BLOCK_DAYS, BOOTSTRAP_TRIALS, _block_interval

SEED = 2027
MIN_BLOCKS = 8
PROBABILITY_CLIP = 1e-6


@dataclass(frozen=True, slots=True)
class _Game:
    game_date: date


@dataclass(frozen=True, slots=True)
class _Dated:
    """The attribute path ``_block_interval`` reads from a feature row."""

    game: _Game


def _dated(dates: Sequence[date]) -> list[_Dated]:
    return [_Dated(_Game(day)) for day in dates]


def paired_interval(dates: Sequence[date], deltas: np.ndarray) -> dict | None:
    """``v40_experiment._block_interval`` on per-game differences; None below 8 blocks."""
    return _block_interval(_dated(dates), np.asarray(deltas, dtype=float), np.arange(len(deltas)))


def blocks(dates: Sequence[date]) -> list[np.ndarray]:
    keys: dict[int, list[int]] = {}
    for index, day in enumerate(dates):
        keys.setdefault(day.toordinal() // BOOTSTRAP_BLOCK_DAYS, []).append(index)
    return [np.asarray(keys[key]) for key in sorted(keys)]


def block_bootstrap(dates: Sequence[date], statistic: Callable[[np.ndarray], float | None]) -> np.ndarray | None:
    """Statistic of each resample of whole blocks, with the block draws of ``_block_interval``; None below 8 blocks."""
    groups = blocks(dates)
    if len(groups) < MIN_BLOCKS:
        return None
    sampled = np.random.default_rng(SEED).integers(len(groups), size=(BOOTSTRAP_TRIALS, len(groups)))
    values = [statistic(np.concatenate([groups[index] for index in draw])) for draw in sampled]
    return np.asarray([np.nan if value is None else value for value in values], dtype=float)


def interval(values: np.ndarray | None) -> list[float] | None:
    if values is None:
        return None
    finite = values[np.isfinite(values)]
    return np.quantile(finite, [0.025, 0.975]).tolist() if len(finite) else None


def two_sided_p(values: np.ndarray | None) -> float | None:
    """2 x the smaller tail share at zero, floored at one resample."""
    if values is None:
        return None
    finite = values[np.isfinite(values)]
    if not len(finite):
        return None
    tail = min(np.mean(finite <= 0), np.mean(finite >= 0))
    return float(min(1.0, max(2 * tail, 1 / len(finite))))


def holm(p_values: Sequence[float | None]) -> list[float | None]:
    """Holm-adjusted p-values in the input order; None stays None."""
    present = [(value, index) for index, value in enumerate(p_values) if value is not None]
    adjusted: list[float | None] = [None] * len(p_values)
    running = 0.0
    for rank, (value, index) in enumerate(sorted(present)):
        running = max(running, min(1.0, (len(present) - rank) * value))
        adjusted[index] = running
    return adjusted


# --- Point accuracy --------------------------------------------------------------------------------------------


def point_summary(actual: np.ndarray, forecast: np.ndarray) -> dict:
    errors = actual - forecast
    return {"mae": float(np.mean(np.abs(errors))), "rmse": float(np.sqrt(np.mean(errors ** 2))),
            "mean_signed_error": float(np.mean(errors))}


def point_comparison(dates: Sequence[date], actual: np.ndarray, model: np.ndarray, line: np.ndarray) -> dict:
    """Model and line on the same games, with paired block intervals of the absolute and squared differences."""
    model_errors, line_errors = actual - model, actual - line
    absolute = np.abs(model_errors) - np.abs(line_errors)
    squared = model_errors ** 2 - line_errors ** 2
    mae = paired_interval(dates, absolute)
    mse = paired_interval(dates, squared)
    return {"games": len(actual), **{f"model_{key}": value for key, value in point_summary(actual, model).items()},
            **{f"line_{key}": value for key, value in point_summary(actual, line).items()},
            "mae_difference": float(absolute.mean()),
            "mae_difference_ci": None if mae is None else mae["confidence_interval_95"],
            "mse_difference": float(squared.mean()),
            "mse_difference_ci": None if mse is None else mse["confidence_interval_95"],
            "blocks": len(blocks(dates))}


# --- Encompassing regression -----------------------------------------------------------------------------------


def ols(x: np.ndarray, y: np.ndarray) -> tuple[float, float] | None:
    """Intercept and slope of y on x; None without variation in x."""
    if len(x) < 3:
        return None
    centred = x - x.mean()
    variance = float(centred @ centred)
    if variance <= 1e-12:
        return None
    slope = float(centred @ (y - y.mean())) / variance
    return float(y.mean() - slope * x.mean()), slope


def encompassing(dates: Sequence[date], actual: np.ndarray, model: np.ndarray, line: np.ndarray) -> dict:
    """(actual - line) on (model - line). A slope above 0 with its interval above 0: information beyond the line."""
    x, y = model - line, actual - line
    fitted = ols(x, y)
    if fitted is None:
        return {"games": len(x), "alpha": None, "beta": None, "beta_ci": None, "alpha_ci": None}
    draws_beta = block_bootstrap(dates, lambda index: (ols(x[index], y[index]) or (None, None))[1])
    draws_alpha = block_bootstrap(dates, lambda index: (ols(x[index], y[index]) or (None, None))[0])
    beta_ci = interval(draws_beta)
    return {"games": len(x), "alpha": fitted[0], "beta": fitted[1], "alpha_ci": interval(draws_alpha),
            "beta_ci": beta_ci, "beta_p": two_sided_p(draws_beta),
            "adds_information": bool(beta_ci is not None and fitted[1] > 0 and beta_ci[0] > 0),
            "sd_model_minus_line": float(x.std(ddof=1)), "blocks": len(blocks(dates))}


# --- Win probability -------------------------------------------------------------------------------------------


def probability_summary(observed: np.ndarray, probability: np.ndarray) -> dict:
    p = np.clip(np.asarray(probability, dtype=float), PROBABILITY_CLIP, 1 - PROBABILITY_CLIP)
    y = np.asarray(observed, dtype=float)
    bins = reliability_bins(y.astype(int), p)
    ece = sum(item["count"] * abs(item["mean_prediction"] - item["observed_rate"]) for item in bins if item["count"])
    return {"games": len(y), "brier": float(np.mean((p - y) ** 2)),
            "log_loss": float(np.mean(-y * np.log(p) - (1 - y) * np.log1p(-p))),
            "ece": float(ece / len(y)), "mean_p": float(p.mean()), "observed_rate": float(y.mean()),
            "reliability": bins}


def per_game_losses(observed: np.ndarray, probability: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    p = np.clip(np.asarray(probability, dtype=float), PROBABILITY_CLIP, 1 - PROBABILITY_CLIP)
    y = np.asarray(observed, dtype=float)
    return (p - y) ** 2, -y * np.log(p) - (1 - y) * np.log1p(-p)


def probability_difference(dates: Sequence[date], observed: np.ndarray, first: np.ndarray, second: np.ndarray) -> dict:
    """Brier and log-loss differences, first minus second, with paired block intervals."""
    brier_a, loss_a = per_game_losses(observed, first)
    brier_b, loss_b = per_game_losses(observed, second)
    brier, loss = paired_interval(dates, brier_a - brier_b), paired_interval(dates, loss_a - loss_b)
    return {"games": len(observed), "brier_difference": float(np.mean(brier_a - brier_b)),
            "brier_difference_ci": None if brier is None else brier["confidence_interval_95"],
            "log_loss_difference": float(np.mean(loss_a - loss_b)),
            "log_loss_difference_ci": None if loss is None else loss["confidence_interval_95"],
            "blocks": len(blocks(dates))}


def no_push_over_metrics(p_over: np.ndarray, p_under: np.ndarray, over: np.ndarray) -> dict:
    """Brier and log loss of p_over / (p_over + p_under) on non-push results, against 0.25 and ln 2."""
    if not len(over):
        return {"lines": 0}
    p = np.asarray(p_over) / (np.asarray(p_over) + np.asarray(p_under))
    summary = probability_summary(np.asarray(over, dtype=float), p)
    return {"lines": len(over), "brier": summary["brier"], "brier_baseline": 0.25, "log_loss": summary["log_loss"],
            "log_loss_baseline": math.log(2), "mean_p_over": summary["mean_p"], "over_rate": summary["observed_rate"],
            "reliability": summary["reliability"] if len(over) >= 100 else None}


def segment_test(dates: Sequence[date], inside: np.ndarray, deltas: np.ndarray, actual: np.ndarray,
                 model: np.ndarray, line: np.ndarray) -> dict:
    """Segment minus complement for the per-game MAE difference and for the encompassing slope.

    Tested only when at least 8 calendar blocks hold segment games and at least 8 hold complement games; otherwise
    the gaps are given without an interval or p-value and the row stays out of the Holm family.
    """
    inside = np.asarray(inside, dtype=bool)

    def mae_gap(index: np.ndarray) -> float | None:
        chosen = inside[index]
        if not chosen.any() or chosen.all():
            return None
        return float(deltas[index][chosen].mean() - deltas[index][~chosen].mean())

    def slope(index: np.ndarray) -> float | None:
        fitted = ols(model[index] - line[index], actual[index] - line[index])
        return None if fitted is None else fitted[1]

    def slope_gap(index: np.ndarray) -> float | None:
        chosen = inside[index]
        first, second = slope(index[chosen]), slope(index[~chosen])
        return None if first is None or second is None else first - second

    everything = np.arange(len(deltas))
    groups = blocks(dates)
    segment_blocks = sum(bool(inside[group].any()) for group in groups)
    complement_blocks = sum(bool((~inside[group]).any()) for group in groups)
    tested = min(segment_blocks, complement_blocks) >= MIN_BLOCKS
    mae_draws = block_bootstrap(dates, mae_gap) if tested else None
    slope_draws = block_bootstrap(dates, slope_gap) if tested else None

    def dropped(draws: np.ndarray | None) -> int | None:
        return None if draws is None else int((~np.isfinite(draws)).sum())

    return {"segment_blocks": segment_blocks, "complement_blocks": complement_blocks, "tested": tested,
            "mae_gap": mae_gap(everything), "mae_gap_ci": interval(mae_draws), "mae_gap_p": two_sided_p(mae_draws),
            "mae_gap_dropped_draws": dropped(mae_draws),
            "beta_gap": slope_gap(everything), "beta_gap_ci": interval(slope_draws),
            "beta_gap_p": two_sided_p(slope_draws), "beta_gap_dropped_draws": dropped(slope_draws)}
