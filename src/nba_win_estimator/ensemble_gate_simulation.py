"""Research: how often the ensemble gate passes an equal Candidate, and how much worse a Candidate may be.

Read-only. It uses the Stage 10 season emulations (G_k: the fixed recipe, F_k: the alternative recipe) of the
development seasons. The per-game difference F_k - G_k, centred per season, plays an equal Candidate against G_k as
the Active ensemble; Elo is replayed on the same history. Every NBA date is a gate start, and the gate rule is
applied exactly as coded in :mod:`ensemble_gate` (sample, date bootstrap, limits and the Elo condition).

Two different recipes differ more than two fits of the same recipe, so a same-recipe retrain is likely to pass more
often than the equal Candidate simulated here, and a real degradation is likely to be detected at least as well.
"""

import argparse
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from .ensemble_gate import (
    LOG_LOSS_LIMIT,
    TOTAL_MAE_LIMIT,
    gate_verdict,
    log_losses,
    sample_end,
)
from .recalibration_forecasts import Season

DEVELOPMENT = (2021, 2022, 2023, 2024, 2025)
LOG_LOSS_SHIFTS = tuple(round(0.0005 * i, 4) for i in range(25))  # 0 ... 0.012
TOTAL_MAE_SHIFTS = tuple(round(0.02 * i, 2) for i in range(21))  # 0 ... 0.40


@dataclass(frozen=True, slots=True)
class Paired:
    """The games of one development season with both recipes, in date order."""

    season: int
    days: list[date]
    active_ll: np.ndarray
    candidate_ll: np.ndarray  # equal Candidate: active plus the centred difference
    elo_ll: np.ndarray
    active_ae: np.ndarray
    candidate_ae: np.ndarray
    recipe_ll: np.ndarray  # uncentred F_k, for reference
    recipe_ae: np.ndarray


def load_seasons(cache: Path, seasons: Sequence[int] = DEVELOPMENT) -> tuple[dict, dict]:
    def read(kind: str, season: int) -> Season:
        return Season.from_json(json.loads((cache / f"{kind}_{season}.json").read_text(encoding="utf-8")))

    return {s: read("G", s) for s in seasons}, {s: read("F", s) for s in seasons}


def replay_elo(data_dir: Path) -> dict[str, float]:
    """Elo home-win probabilities by game id, replayed with the fixed artifact's Elo settings (read-only)."""
    from .daily_forecast import history_for_learning
    from .features import build_features
    from .model_registry import load_ensemble_version
    from .recalibration_forecasts import FIXED_VERSION

    history, _, _ = history_for_learning(data_dir)
    config = load_ensemble_version(data_dir, FIXED_VERSION).elo_config
    return {row.game.game_id: float(row.elo_home_win_probability) for row in build_features(history, config)}


def pair(g: Season, f: Season, elo: Mapping[str, float]) -> Paired:
    """Both recipes on the games each forecast, with the G_k block-normal calibration for both (as Stage 10 A4)."""
    index = {game_id: i for i, game_id in enumerate(f.game_ids)}
    order = [i for i, game_id in enumerate(g.game_ids)
             if g.available[i] and game_id in index and game_id in elo
             and np.all(np.isfinite(f.points["ensemble"][index[game_id]]))]
    order.sort(key=lambda i: (g.dates[i], g.game_ids[i]))
    other = [index[g.game_ids[i]] for i in order]
    actual = g.actual[order]
    gp, fp = g.points["ensemble"][order], f.points["ensemble"][other]
    won = actual[:, 0] > actual[:, 1]
    calibration = g.calibrated()
    g_ll = log_losses(calibration.probabilities(gp[:, 0] - gp[:, 1], method="normal"), won)
    f_ll = log_losses(calibration.probabilities(fp[:, 0] - fp[:, 1], method="normal"), won)
    g_ae, f_ae = np.abs(actual.sum(1) - gp.sum(1)), np.abs(actual.sum(1) - fp.sum(1))
    d_ll, d_ae = f_ll - g_ll, f_ae - g_ae
    return Paired(g.season, [g.dates[i] for i in order], g_ll, g_ll + d_ll - d_ll.mean(),
                  log_losses([elo[g.game_ids[i]] for i in order], won), g_ae, g_ae + d_ae - d_ae.mean(), f_ll, f_ae)


def windows(paired: Paired) -> list[tuple[date, int, int]]:
    """(start date, first index, sample size) of every NBA-date start whose sample completes within the season."""
    found = []
    for start in sorted(set(paired.days)):
        first = paired.days.index(start)
        end = sample_end(paired.days[first:])
        if end is not None:
            found.append((start, first, end[0]))
    return found


def _verdict(paired: Paired, first: int, size: int, *, ll_shift: float = 0.0, ae_shift: float = 0.0,
             recipe: bool = False) -> dict:
    window = slice(first, first + size)
    candidate_ll = (paired.recipe_ll if recipe else paired.candidate_ll)[window] + ll_shift
    candidate_ae = (paired.recipe_ae if recipe else paired.candidate_ae)[window] + ae_shift
    return gate_verdict(paired.days[window], paired.active_ll[window], candidate_ll, paired.elo_ll[window],
                        paired.active_ae[window], candidate_ae)


def _conditions(verdict: dict) -> dict:
    ll = verdict["log_loss_interval"][1] <= LOG_LOSS_LIMIT
    ae = verdict["total_mae_interval"][1] <= TOTAL_MAE_LIMIT
    elo = verdict["candidate_log_loss"] <= verdict["elo_log_loss"]
    return {"log_loss": ll, "total_mae": ae, "elo": elo, "passed": verdict["passed"],
            "elo_only_failure": ll and ae and not elo}


def _crossing(shifts: Sequence[float], rates: Sequence[float], level: float) -> float | None:
    """The smallest shift at which the pass rate falls to ``level`` (linear interpolation), or None."""
    for (x0, r0), (x1, r1) in zip(zip(shifts, rates, strict=True), zip(shifts[1:], rates[1:], strict=True)):
        if r0 > level >= r1:
            return float(x0 + (r0 - level) / (r0 - r1) * (x1 - x0))
    return 0.0 if rates and rates[0] <= level else None


def simulate(paired: Sequence[Paired]) -> dict:
    starts = [(p, first, size, start) for p in paired for start, first, size in windows(p)]
    rows = []
    for p, first, size, start in starts:
        verdict = _verdict(p, first, size)
        recipe = _verdict(p, first, size, recipe=True)
        ll_width = verdict["log_loss_interval"][1] - verdict["log_loss_interval"][0]
        ae_width = verdict["total_mae_interval"][1] - verdict["total_mae_interval"][0]
        rows.append({"season": p.season, "start": start.isoformat(), "games": verdict["games"],
                     "nba_dates": verdict["nba_dates"], **_conditions(verdict),
                     "log_loss_difference": verdict["log_loss_difference"],
                     "log_loss_upper": verdict["log_loss_interval"][1], "log_loss_se": ll_width / 3.92,
                     "total_mae_difference": verdict["total_mae_difference"],
                     "total_mae_upper": verdict["total_mae_interval"][1], "total_mae_se": ae_width / 3.92,
                     "candidate_log_loss": verdict["candidate_log_loss"], "elo_log_loss": verdict["elo_log_loss"],
                     "recipe_passed": recipe["passed"]})
    share = {key: float(np.mean([row[key] for row in rows]))
             for key in ("log_loss", "total_mae", "elo", "passed", "elo_only_failure", "recipe_passed")}
    by_season = {}
    for season in sorted({row["season"] for row in rows}):
        chosen = [row for row in rows if row["season"] == season]
        by_season[season] = {"starts": len(chosen), "passed": float(np.mean([r["passed"] for r in chosen])),
                             "elo": float(np.mean([r["elo"] for r in chosen]))}
    sweeps = {}
    for name, shifts, keyword in (("log_loss", LOG_LOSS_SHIFTS, "ll_shift"), ("total_mae", TOTAL_MAE_SHIFTS, "ae_shift")):
        rates = [float(np.mean([_verdict(p, first, size, **{keyword: shift})["passed"]
                                for p, first, size, _ in starts])) for shift in shifts]
        sweeps[name] = {"shifts": list(shifts), "pass_rate": rates,
                        "shift_at_50_percent": _crossing(shifts, rates, 0.5),
                        "shift_at_20_percent": _crossing(shifts, rates, 0.2)}
    return {"starts": len(rows), "share": share, "by_season": by_season, "sweeps": sweeps,
            "optimism": optimism(paired), "rows": rows}


def optimism(paired: Sequence[Paired]) -> dict:
    """Spread of the means of non-overlapping gate samples against the median bootstrap standard error."""
    means = {"log_loss": [], "total_mae": []}
    errors = {"log_loss": [], "total_mae": []}
    for p in paired:
        first = 0
        while (end := sample_end(p.days[first:])) is not None:
            verdict = _verdict(p, first, end[0])
            for key, interval in (("log_loss", "log_loss_interval"), ("total_mae", "total_mae_interval")):
                means[key].append(verdict[f"{key}_difference"])
                errors[key].append((verdict[interval][1] - verdict[interval][0]) / 3.92)
            first += end[0]
    output = {}
    for key in means:
        spread = float(np.std(means[key], ddof=1)) if len(means[key]) > 1 else None
        median = float(np.median(errors[key])) if errors[key] else None
        output[key] = {"windows": len(means[key]), "spread_of_means": spread, "median_bootstrap_se": median,
                       "ratio": spread / median if spread is not None and median else None}
    return output


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cache", type=Path, required=True, help="Stage 10 season-emulation cache folder")
    parser.add_argument("--data-dir", type=Path, required=True, help="data folder to replay Elo from (read-only)")
    parser.add_argument("--output", type=Path, required=True, help="new folder for the results")
    arguments = parser.parse_args(argv)
    folder = arguments.output / f"gate_sim-{datetime.now(UTC):%Y%m%dT%H%M%SZ}"
    folder.mkdir(parents=True, exist_ok=False)
    g, f = load_seasons(arguments.cache)
    elo = replay_elo(arguments.data_dir)
    paired = [pair(g[s], f[s], elo) for s in DEVELOPMENT]
    result = simulate(paired)
    result["games_by_season"] = {p.season: len(p.days) for p in paired}
    rows = result.pop("rows")
    (folder / "summary.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    with (folder / "starts.csv").open("w", encoding="utf-8", newline="") as handle:
        handle.write(",".join(rows[0]) + "\n")
        for row in rows:
            handle.write(",".join(str(value) for value in row.values()) + "\n")
    print(json.dumps({key: value for key, value in result.items() if key != "sweeps"}, indent=2))
    print(folder)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
