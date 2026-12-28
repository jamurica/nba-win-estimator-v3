"""Price points lines when the bias of the forecast is uncertain.

A forecast's errors have a shape and a location. The shape comes from the calibration residuals of the matching
cohort, centred on their median. The location, the bias b, is never read from the calibration window: a short window
can sit entirely inside one phase of a season. It is estimated from two sources instead:

- a prior from season-ahead refits: the mean of their season medians, with the drift between seasons (tau) and the
  standard error of that mean as its variance;
- the median signed error (actual minus forecast) of settled live forecasts over the last 30 NBA dates.

Their normal, inverse-variance posterior gives b_hat and s. Probabilities average the outcome forecast + b + residual
over 21 fixed quantiles of the posterior, so they are deterministic. The side maximizes the averaged expected value;
the tier uses the lower expected value of that side at the two ends of the credible interval of b. A signal therefore
needs an edge that holds for every plausible bias. METHODOLOGY.md has the formulas and the rationale.
"""

import json
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from functools import cache
from pathlib import Path
from statistics import NormalDist
from typing import Any

import numpy as np

from .current_data import utc_datetime
from .forecast_ledger import LedgerSnapshot, q1_outcomes
from .freshness import FreshnessIndex
from .v40_model import empirical_fair_line, empirical_line_probabilities

METHOD = "robust-bias-v1"
PREVIOUS_METHOD = "calibration-median"
# The first method over every lineup an uncertain player leaves open. Only Q1 lines with an uncertain or a returning
# player carry this name; without one both methods are the same, to the last digit. It is stored as "cases_method"
# beside "method", which names the price of the main case, so that v5.2 can still read a journal with such lines.
CASES_METHOD = "robust-bias-cases-v1"
METHOD_LABELS = {METHOD: "Robust bias v1", PREVIOUS_METHOD: "Calibration median",
                 CASES_METHOD: "Robust bias v1 with player cases"}
GRID_POINTS = 21
WINDOW_DATES = 30
MIN_GAMES = 30
MIN_GAMES_LIMITS = (10, 1000)
CREDIBLE_LEVEL = 0.90
CREDIBLE_LIMITS = (0.50, 0.99)
MEDIAN_SE_FACTOR = math.sqrt(math.pi / 2)  # SE(median) / SE(mean) for normal errors, about 1.2533.
BOOTSTRAP_TRIALS = 2000
BOOTSTRAP_SEED = 2027
BLOCK_DAYS = 14
MIN_BLOCKS = 8
TOLERANCE = 1e-9
TABLE = Path(__file__).with_name("season_bias.json")
CURRENT_MISSING = "Current bias missing: {games} of {needed} settled games. The season prior is used alone."


# --- Settings --------------------------------------------------------------------------------------------------


def bias_settings(controls: Mapping, label: str) -> dict:
    """Validated minimum games for the current bias and credible level; blank cells use the defaults."""
    games = controls.get("bias_min_games")
    if games in (None, ""):
        games = MIN_GAMES
    low, high = MIN_GAMES_LIMITS
    if isinstance(games, bool) or not isinstance(games, int | float) or not math.isfinite(games) \
            or not float(games).is_integer() or not low <= games <= high:
        raise ValueError(f"{label} minimum games for the current bias must be a whole number from {low} to {high}")
    level = controls.get("credible_level")
    if level in (None, ""):
        level = CREDIBLE_LEVEL
    floor, ceiling = CREDIBLE_LIMITS
    if isinstance(level, bool) or not isinstance(level, int | float) or not floor <= level <= ceiling:
        raise ValueError(f"{label} credible level must be between {floor:.0%} and {ceiling:.0%}")
    return {"bias_min_games": int(games), "credible_level": float(level)}


# --- Standard errors of a median -------------------------------------------------------------------------------


def median_se(values: Sequence[float]) -> float:
    """Standard error of the median of independent games.

    The larger of the normal formula 1.2533 x sd / sqrt(n) and a bootstrap of the median. The bootstrap alone is too
    small when many errors happen to lie close to the median.
    """
    sample = np.asarray(values, dtype=float)
    if len(sample) < 2:
        raise ValueError("The standard error of a median needs at least two games")
    formula = MEDIAN_SE_FACTOR * float(sample.std(ddof=1)) / math.sqrt(len(sample))
    generator = np.random.default_rng(BOOTSTRAP_SEED)
    draws = np.median(generator.choice(sample, (BOOTSTRAP_TRIALS, len(sample))), axis=1)
    return max(formula, float(draws.std()))


def block_se(values: Sequence[float], days: Sequence[date]) -> tuple[float, str]:
    """Bootstrap standard error of the median over calendar blocks, with the block unit used.

    Games of one NBA date are resampled together. From 8 blocks of 14 days the blocks are 14 days long; the 30-date
    evidence window spans fewer, so it uses NBA dates.
    """
    fortnights = [day.toordinal() // BLOCK_DAYS for day in days]
    wide = len(set(fortnights)) >= MIN_BLOCKS
    keys = fortnights if wide else [day.toordinal() for day in days]
    groups: dict[int, list[float]] = {}
    for key, value in zip(keys, values, strict=True):
        groups.setdefault(key, []).append(value)
    blocks = [np.asarray(groups[key], dtype=float) for key in sorted(groups)]
    generator = np.random.default_rng(BOOTSTRAP_SEED)
    draws = [np.median(np.concatenate([blocks[index] for index in chosen]))
             for chosen in generator.integers(len(blocks), size=(BOOTSTRAP_TRIALS, len(blocks)))]
    return float(np.std(draws)), "14-day blocks" if wide else "NBA dates"


# --- Prior from season-ahead refits ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Prior:
    """Location prior of one model family and target."""

    mean: float
    tau: float
    se_mean: float
    seasons: int

    @property
    def variance(self) -> float:
        return self.tau ** 2 + self.se_mean ** 2

    @classmethod
    def from_seasons(cls, medians: Sequence[float], errors: Sequence[float]) -> "Prior":
        """Method of moments: the spread of the season medians minus the part explained by sampling."""
        values = np.asarray(medians, dtype=float)
        if len(values) < 2 or len(values) != len(errors):
            raise ValueError("A bias prior needs at least two seasons with standard errors")
        sampling = float(np.mean(np.square(errors)))
        drift = max(0.0, float(values.var(ddof=1)) - sampling)
        return cls(float(values.mean()), math.sqrt(drift), math.sqrt((drift + sampling) / len(values)), len(values))


def read_table(path: Path = TABLE) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


@cache
def season_priors() -> dict[tuple[str, str], Prior]:
    """Priors per family and target from the committed season-bias table (see bias_drift)."""
    return {(family, target): Prior.from_seasons([row["median"] for row in seasons], [row["se"] for row in seasons])
            for family, targets in read_table()["families"].items() for target, seasons in targets.items()}


# --- Current evidence and posterior ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Evidence:
    """Median signed error of recent settled forecasts. ``median`` is None below the minimum number of games."""

    games: int
    needed: int
    stale_removed: int = 0
    median: float | None = None
    se: float | None = None
    blocks: str = ""
    first: str = ""
    last: str = ""


@dataclass(frozen=True, slots=True)
class Error:
    """One settled game: actual minus forecast."""

    game_date: str
    fixture_id: str
    value: float


def current_evidence(errors: Iterable[Error], *, min_games: int, stale_removed: int = 0) -> Evidence:
    """Median signed error and its standard error, never below that of independent games."""
    rows = sorted(errors, key=lambda row: (row.game_date, row.fixture_id))
    if len(rows) < min_games:
        return Evidence(len(rows), min_games, stale_removed)
    values = [row.value for row in rows]
    spread, blocks = block_se(values, [date.fromisoformat(row.game_date) for row in rows])
    return Evidence(len(rows), min_games, stale_removed, float(np.median(values)), max(spread, median_se(values)),
                    blocks, rows[0].game_date, rows[-1].game_date)


@dataclass(frozen=True, slots=True)
class Posterior:
    """Normal posterior of the bias: actual points are expected at the forecast plus b."""

    b_hat: float
    s: float
    level: float = CREDIBLE_LEVEL
    prior: Prior | None = None
    evidence: Evidence | None = None

    @property
    def interval(self) -> tuple[float, float]:
        reach = NormalDist().inv_cdf((1 + self.level) / 2) * self.s
        return self.b_hat - reach, self.b_hat + reach

    @property
    def grid(self) -> np.ndarray:
        """21 equally likely values: the posterior quantiles at (i - 0.5) / 21."""
        normal = NormalDist()
        return np.asarray([self.b_hat + self.s * normal.inv_cdf((index + 0.5) / GRID_POINTS)
                           for index in range(GRID_POINTS)])

    @property
    def note(self) -> str:
        if self.evidence is None or self.evidence.median is not None:
            return ""
        return CURRENT_MISSING.format(games=self.evidence.games, needed=self.evidence.needed)

    def fields(self) -> dict:
        """The estimate as stored with every priced line."""
        low, high = self.interval
        body: dict[str, Any] = {"b_hat": self.b_hat, "s": self.s, "credible_level": self.level, "low": low,
                                "high": high, "note": self.note}
        if self.prior is not None:
            body.update(prior_mean=self.prior.mean, tau=self.prior.tau, prior_se_mean=self.prior.se_mean,
                        prior_seasons=self.prior.seasons)
        if self.evidence is not None:
            body.update(current_bias=self.evidence.median, current_se=self.evidence.se,
                        current_games=self.evidence.games, current_min_games=self.evidence.needed,
                        current_blocks=self.evidence.blocks, current_from=self.evidence.first,
                        current_through=self.evidence.last, current_stale_removed=self.evidence.stale_removed)
        return body


def combine(prior: Prior, evidence: Evidence | None, level: float = CREDIBLE_LEVEL) -> Posterior:
    """Inverse-variance weighting; without current evidence, or with a certain prior, the posterior is the prior."""
    if evidence is None or evidence.median is None or evidence.se is None or prior.variance == 0:
        return Posterior(prior.mean, math.sqrt(prior.variance), level, prior, evidence)
    if evidence.se == 0:
        return Posterior(evidence.median, 0.0, level, prior, evidence)
    before, now = 1 / prior.variance, 1 / evidence.se ** 2
    return Posterior((prior.mean * before + evidence.median * now) / (before + now), math.sqrt(1 / (before + now)),
                     level, prior, evidence)


# --- Pricing ---------------------------------------------------------------------------------------------------


def expected_value(p_side: float, p_push: float, odds: float) -> float:
    """Flat one-unit stake: a win pays odds - 1, a push returns the stake and a loss costs it."""
    return p_side * odds - (1 - p_push)


def minimum_odds(p_side: float, p_push: float) -> float:
    """Decimal odds at which the expected value is zero."""
    return (1 - p_push) / p_side


def mixture_probabilities(residuals, forecast: float, line: float, posterior: Posterior) -> tuple[float, float, float]:
    """P(over), P(under) and P(push) averaged over the posterior of the bias."""
    shape = np.asarray(residuals, dtype=float)
    shape = shape - np.median(shape)
    values = np.mean([empirical_line_probabilities(shape, forecast + shift, line) for shift in posterior.grid], axis=0)
    return float(values[0]), float(values[1]), float(values[2])


def mixture_fair_line(residuals, forecast: float, posterior: Posterior) -> float:
    """The median of the mixture."""
    shape = np.asarray(residuals, dtype=float)
    shape = shape - np.median(shape)
    return float(forecast + np.median(posterior.grid[:, None] + shape[None, :]))


def _side(ev_over: float, ev_under: float, forecast: float, line: float) -> str:
    if abs(ev_over - ev_under) > TOLERANCE:
        return "OVER" if ev_over > ev_under else "UNDER"
    return "OVER" if forecast >= line else "UNDER"


def _price(probabilities: tuple[float, float, float], fair: float, forecast: float, line: float, odds_over: float,
           odds_under: float) -> dict:
    p_over, p_under, p_push = probabilities
    ev_over = expected_value(p_over, p_push, odds_over)
    ev_under = expected_value(p_under, p_push, odds_under)
    side = _side(ev_over, ev_under, forecast, line)
    over = side == "OVER"
    return {"p_over": p_over, "p_under": p_under, "p_push": p_push, "ev_over": ev_over, "ev_under": ev_under,
            "side": side, "ev": ev_over if over else ev_under,
            "min_odds": minimum_odds(p_over if over else p_under, p_push), "fair_line": fair}


def previous_price(residuals, forecast: float, line: float, odds_over: float, odds_under: float) -> dict:
    """The method used before: calibration residuals as they are, with their median as an exact bias."""
    return _price(empirical_line_probabilities(residuals, forecast, line), empirical_fair_line(residuals, forecast),
                  forecast, line, odds_over, odds_under)


def robust_price(residuals, forecast: float, line: float, odds_over: float, odds_under: float,
                 posterior: Posterior) -> dict:
    """Price one line under the posterior of the bias. ``ev_robust`` is the worse end of the credible interval."""
    price = _price(mixture_probabilities(residuals, forecast, line, posterior),
                   mixture_fair_line(residuals, forecast, posterior), forecast, line, odds_over, odds_under)
    odds = odds_over if price["side"] == "OVER" else odds_under
    return {**price, "ev_robust": robust_value(residuals, forecast, line, odds, posterior, price["side"]),
            "fair_edge": price["fair_line"] - line}


def robust_value(residuals, forecast: float, line: float, odds: float, posterior: Posterior, side: str) -> float:
    """The robust EV of one side: its lower expected value at the two ends of the credible interval."""
    shape = np.asarray(residuals, dtype=float)
    shape = shape - np.median(shape)
    bounds = []
    for shift in posterior.interval:
        p_over, p_under, p_push = empirical_line_probabilities(shape, forecast + shift, line)
        bounds.append(expected_value(p_over if side == "OVER" else p_under, p_push, odds))
    return min(bounds)


def unchanged_reason(status: str | None, method: str | None, priced: str) -> str | None:
    """Why an unchanged line may get a new revision: it had no price, or an earlier method priced it."""
    if status != priced:
        return "repaired"
    return None if method == METHOD else "repriced"


def by_method(priced: Mapping, method: str) -> dict:
    """A stored price as one of the methods it holds. The shadow has no robust EV.

    A line priced over player cases also holds the grade of its main case, which is the plain method. A line without
    an uncertain player has the same price under both.
    """
    if priced.get("cases_method") and method == METHOD:
        return {**priced, **priced["main"], "cases_method": None}
    if priced.get("method") == method or (priced.get("method"), method) == (METHOD, CASES_METHOD):
        return dict(priced)
    if priced["shadow"]["method"] != method:
        raise ValueError(f"No stored price for the method {method}")
    return {**priced, "ev_robust": None, **priced["shadow"]}


# --- Evidence from the journal ---------------------------------------------------------------------------------

ENSEMBLE = "ensemble"
TOTAL = "total"
Q1_TARGETS = ("total", "home", "away")


def q1_family(source: str, variant: str) -> str:
    """The bias family of a Q1 forecast: the Challenger, or a B0 variant with its full-game base source."""
    return "q1/ridge" if variant == "ridge" else f"q1/{source}/{variant}"


def _identity(row: Mapping) -> tuple:
    return row["game_date"], row["home_team_id"], row["away_team_id"]


class BiasBook:
    """Posteriors per family and target from one journal view; each is computed once.

    The journal view holds only results recorded by the pricing time, so no later game can enter.
    """

    def __init__(self, snapshot: LedgerSnapshot, *, min_games: int = MIN_GAMES, level: float = CREDIBLE_LEVEL,
                 freshness: FreshnessIndex | None = None) -> None:
        self.snapshot = snapshot
        self.min_games, self.level = min_games, level
        self.freshness = freshness or FreshnessIndex(snapshot)
        # Games inside a model's calibration window count: the window supplies the shape only.
        self.dates = set(sorted({row["game_date"] for row in snapshot.results})[-WINDOW_DATES:])
        self._evidence: dict[str, dict[str, Evidence]] = {}
        self._posteriors: dict[tuple[str, str], Posterior] = {}

    def _forecasts(self, family: str) -> Iterable[dict]:
        if family == ENSEMBLE:
            return (row for row in self.snapshot.forecasts if row.get("variant") == ENSEMBLE
                    and row.get("forecast_kind", "prospective") == "prospective")
        if family == "q1/ridge":
            return self.snapshot.q1_model_forecasts
        return (row for row in self.snapshot.q1_forecasts if q1_family(row["source"], row["variant"]) == family)

    def _collect(self, family: str) -> dict[str, Evidence]:
        if family == ENSEMBLE:
            outcomes = {row["fixture_id"]: row for row in self.snapshot.results}
        else:
            outcomes = q1_outcomes(self.snapshot)[0]
        newest: dict[str, dict] = {}
        seen = set()
        for row in self._forecasts(family):
            outcome = outcomes.get(row["fixture_id"])
            if outcome is None or outcome["game_date"] not in self.dates or not outcome.get("tipoff_utc") \
                    or _identity(row) != _identity(outcome):
                continue
            issued = utc_datetime(row["generated_at_utc"])
            if issued >= min(utc_datetime(row["tipoff_utc"]), utc_datetime(outcome["tipoff_utc"])):
                continue
            seen.add(row["fixture_id"])
            if self.freshness.is_stale(row):
                continue
            held = newest.get(row["fixture_id"])
            if held is None or (issued, row["forecast_id"]) > (utc_datetime(held["generated_at_utc"]),
                                                               held["forecast_id"]):
                newest[row["fixture_id"]] = row
        # A game with only stale forecasts does not count.
        removed = len(seen) - len(newest)
        errors: dict[str, list[Error]] = {target: [] for target in ((TOTAL,) if family == ENSEMBLE else Q1_TARGETS)}
        for fixture_id, row in newest.items():
            outcome = outcomes[fixture_id]
            for target, rows in errors.items():
                value = (outcome["home_score"] + outcome["away_score"] - float(row["projected_total"])
                         if family == ENSEMBLE else outcome[f"{target}_q1"] - float(row[f"projected_{target}_q1"]))
                rows.append(Error(outcome["game_date"], fixture_id, value))
        return {target: current_evidence(rows, min_games=self.min_games, stale_removed=removed)
                for target, rows in errors.items()}

    def evidence(self, family: str, target: str = TOTAL) -> Evidence:
        if family not in self._evidence:
            self._evidence[family] = self._collect(family)
        return self._evidence[family][target]

    def posterior(self, family: str, target: str = TOTAL) -> Posterior:
        key = family, target
        if key not in self._posteriors:
            prior = season_priors().get(key)
            if prior is None:
                raise ValueError(f"No season-bias prior for {family} {target}")
            self._posteriors[key] = combine(prior, self.evidence(family, target), self.level)
        return self._posteriors[key]
