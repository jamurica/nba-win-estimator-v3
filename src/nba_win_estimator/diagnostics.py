"""Summarize uncertainty and draw diagnostics for the frozen holdout."""

import argparse
import csv
import io
import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

import numpy as np
from numpy.typing import ArrayLike

from .data import _atomic_write

DEFAULT_PREDICTIONS = Path("data/exports/modeling/holdout/games.csv")
BLOCK_DAYS = 14
RESAMPLES = 2_000
SEED = 2026


@dataclass(frozen=True, slots=True)
class BlockInterval:
    difference: float
    lower: float | None
    upper: float | None
    blocks: int


def paired_block_interval(
    dates: Sequence[date],
    differences: ArrayLike,
    *,
    block_days: int = BLOCK_DAYS,
    resamples: int = RESAMPLES,
    seed: int = SEED,
) -> BlockInterval:
    """Resample paired game losses in nonoverlapping calendar blocks of one season."""
    differences = np.asarray(differences, dtype=np.float64)
    if differences.ndim != 1 or not len(dates) or differences.size != len(dates):
        raise ValueError("Provide one loss difference for each game date")
    if not np.all(np.isfinite(differences)) or block_days < 1 or resamples < 1:
        raise ValueError("Loss differences must be finite and bootstrap settings positive")

    first_date = min(dates)
    block_ids = [(day - first_date).days // block_days for day in dates]
    _, assignments = np.unique(block_ids, return_inverse=True)
    block_sizes = np.bincount(assignments)
    block_sums = np.bincount(assignments, weights=differences)
    blocks = block_sizes.size
    difference = float(differences.mean())
    if blocks < 2:
        return BlockInterval(difference, None, None, blocks)

    draws = np.random.default_rng(seed).integers(blocks, size=(resamples, blocks))
    means = block_sums[draws].sum(axis=1) / block_sizes[draws].sum(axis=1)
    lower, upper = np.quantile(means, [0.025, 0.975])
    return BlockInterval(difference, float(lower), float(upper), blocks)


def _column(rows: list[dict[str, str]], name: str) -> np.ndarray:
    values = np.asarray([float(row[name]) for row in rows])
    if not np.all(np.isfinite(values)):
        raise ValueError(f"Holdout column {name} has a nonfinite value")
    return values


def _win_losses(outcomes: np.ndarray, probability: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    if np.any((probability < 0) | (probability > 1)):
        raise ValueError("Holdout win probabilities must be in [0, 1]")
    epsilon = np.finfo(np.float64).eps
    clipped = np.clip(probability, epsilon, 1 - epsilon)
    log_loss = -np.where(outcomes == 1, np.log(clipped), np.log1p(-clipped))
    return log_loss, (probability - outcomes) ** 2


def summarize_uncertainty(rows: list[dict[str, str]]) -> dict:
    """Calculate selected-minus-reference loss intervals from paired holdout rows."""
    seasons = {int(row["season_end_year"]) for row in rows}
    if len(seasons) != 1:
        raise ValueError("Block diagnostics require holdout predictions from one season")
    dates = [date.fromisoformat(row["game_date"]) for row in rows]
    outcomes = _column(rows, "observed_home_win")
    if not np.isin(outcomes, [0, 1]).all():
        raise ValueError("Holdout win outcomes must be binary")
    selected = _win_losses(outcomes, _column(rows, "p_selected_home"))
    comparisons: dict[str, dict] = {}
    for reference in ("elo", "home_rate"):
        losses = _win_losses(outcomes, _column(rows, f"p_{reference}"))
        for metric, estimate, baseline in zip(("log_loss", "brier"), selected, losses, strict=True):
            comparisons[f"selected_vs_{reference}_{metric}"] = asdict(
                paired_block_interval(dates, estimate - baseline)
            )
    point_errors = {}
    for target in ("margin", "total"):
        actual = _column(rows, f"observed_{target}")
        ridge_residual = _column(rows, f"projected_{target}") - actual
        baseline_residual = _column(rows, f"baseline_{target}") - actual
        comparisons[f"ridge_{target}_vs_mean_mae"] = asdict(
            paired_block_interval(dates, np.abs(ridge_residual) - np.abs(baseline_residual))
        )
        point_errors[target] = {
            "ridge_bias": float(ridge_residual.mean()),
            "mean_baseline_bias": float(baseline_residual.mean()),
            "ridge_absolute_error_p90": float(np.quantile(np.abs(ridge_residual), 0.9)),
        }

    return {
        "season_end_year": seasons.pop(),
        "games": len(rows),
        "block_days": BLOCK_DAYS,
        "resamples": RESAMPLES,
        "seed": SEED,
        "confidence_level": 0.95,
        "difference_direction": "evaluated model loss minus reference loss",
        "comparisons": comparisons,
        "point_errors": point_errors,
    }


def _save_figure(figure, path: Path) -> None:
    with io.BytesIO() as image:
        figure.savefig(image, format="png", dpi=150, metadata={"Software": "NBA Win Estimator"})
        _atomic_write(path, image.getvalue())


def write_figures(rows: list[dict[str, str]], directory: Path) -> None:
    """Render aggregate plots without storing game-level predictions in the images."""
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    from matplotlib.ticker import PercentFormatter

    from .modeling import reliability_bins

    outcomes = _column(rows, "observed_home_win")
    win_series = (
        ("p_selected_home", "Selected model", "#224c86", "o"),
        ("p_elo", "Elo", "#077767", "s"),
        ("p_home_rate", "Training home win rate", "#526173", "D"),
    )
    style = {
        "text.color": "#18283c",
        "axes.labelcolor": "#18283c",
        "axes.titlecolor": "#18283c",
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.axisbelow": True,
        "axes.grid": True,
        "grid.color": "#dbe1e9",
        "grid.linewidth": 0.6,
        "legend.frameon": False,
        "font.size": 10,
    }
    with plt.rc_context(style):
        figure, (calibration, distribution) = plt.subplots(
            1, 2, figsize=(10.5, 4.5), layout="constrained"
        )
        figure.suptitle("Home win probability calibration", fontsize=16, fontweight="bold")
        calibration.plot([0, 1], [0, 1], color="#6e7784", linestyle="--", linewidth=1)
        plotted = []
        for key, label, color, marker in win_series:
            probability = _column(rows, key)
            if any(np.array_equal(probability, other) for other in plotted):
                continue
            plotted.append(probability)
            bins = [entry for entry in reliability_bins(outcomes, probability) if entry["count"]]
            calibration.plot(
                [entry["mean_prediction"] for entry in bins],
                [entry["observed_rate"] for entry in bins],
                label=label,
                color=color,
                marker=marker,
                markersize=4,
                linewidth=1.5,
            )
            if key != "p_home_rate":
                distribution.hist(
                    probability,
                    bins=np.linspace(0, 1, 11),
                    histtype="step",
                    label=label,
                    color=color,
                    linewidth=1.7,
                    weights=np.full(probability.size, 1 / probability.size),
                )
        calibration.set(
            xlabel="Mean forecast", ylabel="Observed home win rate", xlim=(0, 1), ylim=(0, 1)
        )
        distribution.set(xlabel="Forecast probability", ylabel="Share of games", xlim=(0, 1))
        for axis in (calibration, distribution):
            axis.xaxis.set_major_formatter(PercentFormatter(1))
            axis.yaxis.set_major_formatter(PercentFormatter(1))
            axis.legend(loc="best", fontsize=8)
        _save_figure(figure, directory / "holdout_calibration.png")
        plt.close(figure)

        figure, axes = plt.subplots(1, 2, figsize=(10.5, 4.5), layout="constrained")
        figure.suptitle("Point forecast errors", fontsize=16, fontweight="bold")
        for axis, target, label in zip(
            axes, ("margin", "total"), ("Point margin", "Total points"), strict=True
        ):
            actual = _column(rows, f"observed_{target}")
            ridge = _column(rows, f"projected_{target}") - actual
            baseline = _column(rows, f"baseline_{target}") - actual
            bins = np.histogram_bin_edges(np.concatenate([ridge, baseline]), bins=24)
            axis.hist(
                baseline, bins=bins, histtype="step", color="#526173", label="Training mean", linewidth=1.5
            )
            axis.hist(
                ridge, bins=bins, histtype="step", color="#224c86", label="Ridge", linewidth=1.8
            )
            axis.axvline(0, color="#6e7784", linestyle="--", linewidth=1)
            axis.set(title=label, xlabel="Forecast minus result (points)", ylabel="Games")
            axis.legend(loc="best", fontsize=8)
        _save_figure(figure, directory / "holdout_point_errors.png")
        plt.close(figure)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--predictions", type=Path, default=DEFAULT_PREDICTIONS)
    parser.add_argument("--output", type=Path, help="Uncertainty JSON beside the predictions by default")
    parser.add_argument("--figures-dir", type=Path, help="Directory for aggregate PNG figures")
    arguments = parser.parse_args(argv)
    output = arguments.output or arguments.predictions.with_name("uncertainty.json")
    if output.resolve() == arguments.predictions.resolve():
        parser.error("The uncertainty report path must differ from the predictions path")
    with arguments.predictions.open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))
    report = summarize_uncertainty(rows)
    _atomic_write(output, (json.dumps(report, indent=2) + "\n").encode("utf-8"))
    if arguments.figures_dir:
        write_figures(rows, arguments.figures_dir)


if __name__ == "__main__":
    main()
