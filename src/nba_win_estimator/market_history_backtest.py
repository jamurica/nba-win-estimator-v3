"""Historical replay of the v4.1 line pricing and tiers on market lines of unknown timing.

Both methods run exactly as the production code: ``bias_pricing.previous_price`` (calibration residuals as they
are) and ``bias_pricing.robust_price`` with a posterior from ``combine``. The tier is ``v41_market.assign_tier``.
The current bias b_cur of a priced game uses only errors of games on the last 30 NBA dates with any completed game
strictly before that game's date, so no result of the priced date or later enters. Prices are assumed: the dataset
has none.

Spread lines are priced as P(home margin > line). The production functions accept only positive lines, so forecast
and line are both shifted by ``SHIFT`` points: an integer shift keeps the half-point and push structure and leaves
every probability unchanged.
"""

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date

import numpy as np

from .bias_pricing import (
    CREDIBLE_LEVEL,
    MIN_GAMES,
    WINDOW_DATES,
    Error,
    Evidence,
    Posterior,
    Prior,
    combine,
    current_evidence,
    previous_price,
    robust_price,
)
from .v40_model import ScoreCalibration
from .v41_market import MarketSettings, assign_tier, wilson_interval

SHIFT = 100.0
ASSUMED_ODDS = (1.91, 1.85)
PREVIOUS, ROBUST = "Calibration median", "Robust bias v1"
SEGMENTS = ("All lines", "A", "B", "A+B", "PASS")
EDGE_BUCKETS = (("<2", 0.0, 2.0), ("2-4", 2.0, 4.0), ("4-6", 4.0, 6.0), (">=6", 6.0, math.inf))


# --- Current bias from earlier dates ---------------------------------------------------------------------------


@dataclass
class RollingBias:
    """b_cur for any date from errors on the last 30 NBA dates with any completed game strictly before it.

    ``result_dates`` are the NBA dates of every completed canonical game (all stages, as the journal results the
    production ``BiasBook`` reads); ``errors`` come only from games with a forecast of the priced family.
    """

    result_dates: Sequence[date]
    errors: Sequence[Error]
    min_games: int = MIN_GAMES
    _dates: list[date] = field(init=False)
    _by_date: dict[str, list[Error]] = field(init=False)
    _cache: dict[date, Evidence] = field(init=False)

    def __post_init__(self) -> None:
        self._dates = sorted(set(self.result_dates))
        self._by_date = {}
        for error in self.errors:
            self._by_date.setdefault(error.game_date, []).append(error)
        self._cache = {}

    def window(self, day: date) -> list[date]:
        return [item for item in self._dates if item < day][-WINDOW_DATES:]

    def evidence(self, day: date) -> Evidence:
        if day not in self._cache:
            chosen = [error for item in self.window(day) for error in self._by_date.get(item.isoformat(), [])]
            self._cache[day] = current_evidence(chosen, min_games=self.min_games)
        return self._cache[day]

    def posterior(self, prior: Prior, day: date, level: float = CREDIBLE_LEVEL) -> Posterior:
        return combine(prior, self.evidence(day), level)


def bias_source(posterior: Posterior) -> str:
    return "b_cur" if posterior.evidence is not None and posterior.evidence.median is not None else "prior alone"


# --- Pricing and settlement ------------------------------------------------------------------------------------


def settle(actual: float, line: float, side: str, odds: float) -> tuple[str, float]:
    """WIN, LOSS or PUSH for the chosen side, OVER meaning actual above the line, with flat-stake profit."""
    if actual == line:
        return "PUSH", 0.0
    won = actual > line if side == "OVER" else actual < line
    return ("WIN", odds - 1) if won else ("LOSS", -1.0)


def price_line(residuals: np.ndarray, forecast: float, line: float, actual: float, odds: float,
               posterior: Posterior, model_range: float | None, shift: float = 0.0) -> dict:
    """Both methods on one line at one assumed price, settled against the actual value."""
    settings = MarketSettings(odds=odds)
    moved_forecast, moved_line = forecast + shift, line + shift
    priced = {PREVIOUS: previous_price(residuals, moved_forecast, moved_line, odds, odds),
              ROBUST: robust_price(residuals, moved_forecast, moved_line, odds, odds, posterior)}
    result = {}
    for method, price in priced.items():
        tier_ev = price["ev"] if method == PREVIOUS else price["ev_robust"]
        tier, reason = assign_tier(tier_ev, model_range, settings)
        outcome, profit = settle(actual, line, price["side"], odds)
        agrees = (price["side"] == "OVER" and forecast > line) or (price["side"] == "UNDER" and forecast < line)
        result[method] = {
            "p_over": price["p_over"], "p_under": price["p_under"], "p_push": price["p_push"],
            "side": price["side"], "ev": price["ev"], "ev_robust": price.get("ev_robust"),
            "fair_line": price["fair_line"] - shift, "tier": tier, "tier_reason": reason, "result": outcome,
            "profit": profit, "side_agrees_with_forecast": agrees,
        }
    return result


def edge_bucket(edge: float) -> str:
    size = abs(edge)
    return next(label for label, low, high in EDGE_BUCKETS if low <= size < high)


def in_segment(tier: str, segment: str) -> bool:
    return segment == "All lines" or tier == segment or (segment == "A+B" and tier in ("A", "B"))


def tier_summary(lines: Sequence[Mapping]) -> dict:
    """Counts, hit rate with Wilson 95% interval and ROI over wins plus losses (the v4.1 definition)."""
    wins = sum(line["result"] == "WIN" for line in lines)
    losses = sum(line["result"] == "LOSS" for line in lines)
    pushes = sum(line["result"] == "PUSH" for line in lines)
    profit = float(sum(line["profit"] for line in lines))
    low, high = wilson_interval(wins, wins + losses)
    return {"lines": len(lines), "wins": wins, "losses": losses, "pushes": pushes,
            "hit_rate": wins / (wins + losses) if wins + losses else None, "hit_ci_low": low, "hit_ci_high": high,
            "profit": profit, "roi": profit / (wins + losses) if wins + losses else None,
            "small_sample": wins + losses < 30}


# --- Win probability under an uncertain margin bias (Q7) -------------------------------------------------------


def robust_issued(calibration: ScoreCalibration, margins: np.ndarray, posterior: Posterior) -> np.ndarray:
    """The issued method averaged over the bias grid: the margin moves by b_j - b_cal.

    ``b_cal`` is the stored ``margin_bias``, the location the issued normal or sigmoid probability already holds
    (``Φ((m + margin_bias) / σ)`` before the sigmoid). With s = 0 and b = b_cal this is the issued probability.
    """
    shifts = posterior.grid - calibration.margin_bias
    return np.mean([calibration.probabilities(np.asarray(margins) + shift) for shift in shifts], axis=0)


def robust_empirical(residual_margin: np.ndarray, margins: np.ndarray, posterior: Posterior) -> np.ndarray:
    """Mean over the bias grid of (#{m + b_j + r0_i > 0} + 0.5) / (n + 1), r0 the median-centred residuals."""
    shape = np.sort(np.asarray(residual_margin, dtype=float))
    shape = shape - np.median(shape)
    n = len(shape)
    values = [(n - np.searchsorted(shape, -(np.asarray(margins) + shift), side="right") + 0.5) / (n + 1)
              for shift in posterior.grid]
    return np.mean(values, axis=0)


def robust_normal(margins: np.ndarray, sigma: float, posterior: Posterior) -> np.ndarray:
    """The v3 normal probability averaged over the bias grid, with the frozen model's own formula."""
    scale = -1 / (sigma * math.sqrt(2))
    return np.mean([0.5 * np.vectorize(math.erfc)((np.asarray(margins) + shift) * scale) for shift in posterior.grid],
                   axis=0)


def posteriors_by_date(dates: Sequence[date], make: Callable[[date], Posterior]) -> dict[date, Posterior]:
    return {day: make(day) for day in sorted(set(dates))}
