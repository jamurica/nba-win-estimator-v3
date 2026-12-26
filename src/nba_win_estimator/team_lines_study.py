"""Stage 12, Part A: implied team lines, their grades and simple ways of choosing bets. Research only.

The home and away lines are computed from one total and one spread of unknown timing; they are not a bookmaker's own
team lines, and every price is assumed. Forecasts are the season-ahead ensemble forecasts G_k of Stage 10. Pricing,
bias, grading, settlement and the bootstrap are the existing functions. See docs/TEAM_LINES_PROTOCOL.md.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from .bias_pricing import Error, Prior, read_table, robust_price
from .market_history_backtest import RollingBias, bias_source, settle
from .market_history_metrics import (
    block_bootstrap,
    blocks,
    holm,
    interval,
    point_comparison,
    two_sided_p,
)
from .q1_market import Q1Settings, assign_q1_tier
from .recalibration_study import (
    W_GRID,
    W_WIDE,
    errors_of,
    fit_w,
    nopush_loglik_matrix,
    paired,
    w_interval,
)
from .team_strength_study import _SHARED, _start
from .v41_market import MarketSettings, assign_tier, wilson_interval

SEASONS = (2021, 2022, 2023, 2024, 2025, 2026)
DEVELOPMENT = (2023, 2024, 2025)
HOLDOUT = 2026
SCORED = (*DEVELOPMENT, HOLDOUT)
POOLED = "development pooled"
MARKETS = ("total", "home", "away")  # also the order that breaks a tie between two lines of one game
TEAM = "team lines"
GROUPS = {TEAM: ("home", "away"), "home": ("home",), "away": ("away",), "total": ("total",)}
ODDS = (1.85, 1.91)
PRIMARY_ODDS = 1.85
TIERS = {"A": ("A",), "B": ("B",), "A+B": ("A", "B"), "PASS": ("PASS",)}
S0, S1, S2, S3 = "S0 random line", "S1 every pick", "S2 best per game", "S3 best per night"
PAIRS = ((S2, S0), (S1, S0), (S3, S0), (S2, S1), (S3, S2))
DRAWS, SEED = 1000, 2027
POWER = 2.8  # 1.96 + 0.84: found by a two-sided 5% test in 80% of samples
TOLERANCE = 1e-9
SUSPICIOUS_LOG_LOSS = -0.005


def period_label(season: int) -> str:
    return f"{season - 1}-{str(season)[-2:]}" + (" (reused holdout)" if season == HOLDOUT else "")


PERIODS = ((POOLED, DEVELOPMENT), *((period_label(season), (season,)) for season in SCORED))


def role(seasons: Sequence[int]) -> str:
    return "reused holdout" if HOLDOUT in seasons else "development"


# --- Implied lines ---------------------------------------------------------------------------------------------


def implied_lines(total: np.ndarray, margin: np.ndarray) -> dict[str, np.ndarray]:
    """Exact home and away lines from the total and the home margin line (positive when the home team is favoured)."""
    total, margin = np.asarray(total, dtype=float), np.asarray(margin, dtype=float)
    if np.any((2 * total) % 1) or np.any((2 * margin) % 1):
        raise ValueError("Totals and spreads must be multiples of 0.5")
    return {"home": (total + margin) / 2, "away": (total - margin) / 2}


def graded_line(exact: np.ndarray) -> np.ndarray:
    """The nearest half point. A quarter point lies between two of them: take the one that ends in .5."""
    exact = np.asarray(exact, dtype=float)
    return np.where((2 * exact) % 1 == 0, exact, np.floor(exact) + 0.5)


# --- One season of lines ---------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SeasonLines:
    """The three lines of every game of one season with what is needed to grade them, by market."""

    season: int
    ids: list[str]
    dates: list[date]
    exact: dict[str, np.ndarray]
    line: dict[str, np.ndarray]
    forecast: dict[str, np.ndarray]
    actual: dict[str, np.ndarray]
    model_range: np.ndarray  # five models, total only
    shape: dict[str, np.ndarray]  # errors on the calibration block of season k - 1
    errors: dict[str, list[Error]]  # every game of the season with a forecast, for the current bias
    prior: dict[str, Prior | None]


def prior_table(refits: Mapping[int, object]) -> dict[int, dict[str, dict]]:
    """Season medians of the refits F_k for the total and each side, in the form of ``season_bias.json``."""
    from .bias_drift import _summary

    table = {}
    for season, value in refits.items():
        keep = value.available
        error = (value.actual - value.points["ensemble"])[keep]
        total = value.actual[keep].sum(axis=1) - value.points["ensemble"][keep].sum(axis=1)
        last = max(day for day, k in zip(value.dates, keep, strict=True) if k).isoformat()
        table[season] = {market: _summary(season, values, last) for market, values in
                         zip(MARKETS, (total, error[:, 0], error[:, 1]), strict=True)}
    return table


def prior_before(table: Mapping[int, Mapping[str, Mapping]], market: str, season: int) -> Prior | None:
    """The production prior from the refits of earlier seasons only; None with fewer than two."""
    rows = [table[j][market] for j in sorted(table) if j < season]
    return Prior.from_seasons([r["median"] for r in rows], [r["se"] for r in rows]) if len(rows) >= 2 else None


# --- Added information -----------------------------------------------------------------------------------------


def log_likelihoods(value: SeasonLines, markets: Sequence[str], grid: np.ndarray) -> tuple[np.ndarray, list[date]]:
    """No-push log likelihood of the T2 rule per line and weight, with the dates of those lines."""
    parts, dates = [], []
    for market in markets:
        line, actual = value.line[market], value.actual[market]
        keep = actual != line
        parts.append(nopush_loglik_matrix(value.shape[market], (value.forecast[market] - line)[keep], line[keep],
                                          (actual > line)[keep], grid))
        dates += [day for day, k in zip(value.dates, keep, strict=True) if k]
    return np.concatenate(parts), dates


def information(data: Mapping[int, SeasonLines]) -> tuple[list[dict], list[dict]]:
    """Log loss of P(over) at the season-ahead weight against 0.5, and the weights with their intervals."""
    scores, weights = [], []
    for group, markets in GROUPS.items():
        narrow = {s: log_likelihoods(data[s], markets, W_GRID) for s in SEASONS}
        wide = {s: log_likelihoods(data[s], markets, W_WIDE) for s in SEASONS}

        def weigh(label: str, use: str, seasons: Sequence[int], narrow=narrow, wide=wide, group=group) -> float:
            dates = [day for s in seasons for day in narrow[s][1]]
            first, second = (np.concatenate([part[s][0] for s in seasons]) for part in (narrow, wide))
            low, high = w_interval(second, dates, W_WIDE)
            weights.append({"group": group, "fitted on": label, "use": use, "lines": len(dates),
                            "w": fit_w([first]), "w_ci": w_interval(first, dates, W_GRID),
                            "w_unconstrained": fit_w([second], W_WIDE), "w_unconstrained_ci": [low, high],
                            "log_loss_w0": -float(first[:, 0].mean()), "log_loss_w1": -float(first[:, -1].mean()),
                            "detectable_w": POWER * (high - low) / (2 * 1.959964)})
            return weights[-1]["w"]

        weigh(POOLED, "decision", DEVELOPMENT)
        weigh("2020-21 to 2024-25", "as Stage 10", [s for s in SEASONS if s < HOLDOUT])
        loss, used = {}, {}
        for season in SCORED:
            earlier = [s for s in SEASONS if s < season]
            used[season] = weigh(f"2020-21 to {period_label(earlier[-1])}", f"scores {period_label(season)}", earlier)
            loss[season] = -narrow[season][0][:, int(np.flatnonzero(used[season] == W_GRID)[0])]
        for label, seasons in PERIODS:
            own = np.concatenate([loss[s] for s in seasons])
            found = paired([day for s in seasons for day in narrow[s][1]], own, np.full(len(own), math.log(2)))
            scores.append({"period": label, "role": role(seasons), "group": group, "lines": len(own),
                           "w": [used[s] for s in seasons], "log_loss": float(own.mean()), "coin_flip": math.log(2),
                           **found})
    return scores, weights


def accuracy(data: Mapping[int, SeasonLines]) -> list[dict]:
    """Ensemble points and exact implied lines as forecasts of the same points."""
    rows = []
    for label, seasons in PERIODS:
        for group, markets in GROUPS.items():
            def join(name: str, seasons=seasons, markets=markets) -> np.ndarray:
                return np.concatenate([getattr(data[s], name)[m] for s in seasons for m in markets])

            dates = [day for s in seasons for _ in markets for day in data[s].dates]
            rows.append({"period": label, "role": role(seasons), "group": group,
                         **point_comparison(dates, join("actual"), join("forecast"), join("exact"))})
    return rows


# --- Grades ----------------------------------------------------------------------------------------------------


def grade_market(value: SeasonLines, market: str, result_dates: Sequence[date],
                 prices: Sequence[float] = ODDS) -> list[dict]:
    """Every line of one market and season at every price, graded and settled as production does."""
    rolling = RollingBias(result_dates, value.errors[market])
    rows = []
    for i, game_id in enumerate(value.ids):
        forecast, line, actual = (float(part[market][i]) for part in (value.forecast, value.line, value.actual))
        posterior = rolling.posterior(value.prior[market], value.dates[i])
        spread = float(value.model_range[i]) if np.isfinite(value.model_range[i]) else None
        for odds in prices:
            price = robust_price(value.shape[market], forecast, line, odds, odds, posterior)
            if market == "total":
                tier, _ = assign_tier(price["ev_robust"], spread, MarketSettings(odds=odds))
            else:
                tier, _ = assign_q1_tier(price["ev_robust"], Q1Settings(odds=odds, require_confirmed=False),
                                         late=False, confirmed=True)
            result, profit = settle(actual, line, price["side"], odds)
            rows.append({"season": value.season, "date": value.dates[i], "fixture_id": game_id, "market": market,
                         "odds": odds, "exact": float(value.exact[market][i]), "line": line, "forecast": forecast,
                         "actual": actual, "p_over": price["p_over"], "p_under": price["p_under"],
                         "p_push": price["p_push"], "side": price["side"], "ev": price["ev"],
                         "ev_robust": price["ev_robust"], "tier": tier, "result": result, "profit": profit,
                         "b_hat": posterior.b_hat, "s": posterior.s, "bias_source": bias_source(posterior)})
    return rows


def _grade_job(season: int, market: str) -> list[dict]:
    data, result_dates = _SHARED["values"]
    return grade_market(data[season], market, result_dates)


def grade_all(data: Mapping[int, SeasonLines], result_dates: Sequence[date], workers: int) -> list[dict]:
    chosen = {season: data[season] for season in SCORED}
    with ProcessPoolExecutor(workers, initializer=_start, initargs=(chosen, result_dates)) as pool:
        jobs = [pool.submit(_grade_job, season, market) for season in SCORED for market in MARKETS]
        return [row for job in jobs for row in job.result()]


def check_stage10(rows: Sequence[Mapping], path: Path) -> dict:
    """The total grades equal ``T0 Robust bias v1`` of Stage 10, line by line."""
    with path.open(encoding="utf-8", newline="") as stream:
        stored = {(int(r["season"]), r["fixture_id"], float(r["odds"])): r for r in csv.DictReader(stream)
                  if r["variant"] == "T0 Robust bias v1"}
    own = {(r["season"], r["fixture_id"], r["odds"]): r for r in rows if r["market"] == "total"}
    result: dict = {"lines": len(own), "stage10_lines": len(stored), "max_abs_difference": 0.0, "mismatches": 0}
    if set(own) == set(stored):
        for key, row in own.items():
            other = stored[key]
            gap = max(abs(row[name] - float(other[name])) for name in ("p_over", "p_under", "ev_robust", "profit"))
            result["max_abs_difference"] = max(result["max_abs_difference"], gap)
            result["mismatches"] += any(row[name] != other[name] for name in ("side", "tier", "result"))
    result["passed"] = set(own) == set(stored) and not result["mismatches"] \
        and result["max_abs_difference"] <= TOLERANCE
    if not result["passed"]:
        raise RuntimeError(f"The total grades differ from Stage 10: {result}")
    return result


def check_weights(scores: Sequence[Mapping], weights: Sequence[Mapping], run: Path) -> dict:
    """The weight and the log loss of the total equal T2 of Stage 10."""
    stored = json.loads((run / "summary.json").read_text(encoding="utf-8"))["a2"]
    with (run / "a2_summary.csv").open(encoding="utf-8", newline="") as stream:
        losses = [float(r["log_loss"]) for r in csv.DictReader(stream) if r["variant"] == "T2 Shrink to line"]
    own = [r for r in scores if r["group"] == "total"]
    final = next(r for r in weights if r["group"] == "total" and r["use"] == "as Stage 10")
    result = {"w": own[0]["w"] + own[-1]["w"], "max_log_loss_difference":
              max(abs(a["log_loss"] - b) for a, b in zip(own, losses, strict=True))}
    result["passed"] = (result["w"] == [stored["weights"][str(s)]["w"] for s in SCORED]
                        and final["w_unconstrained_ci"] == stored["w_report"]["w_unconstrained_interval"]
                        and result["max_log_loss_difference"] <= TOLERANCE)
    if not result["passed"]:
        raise RuntimeError(f"The weight of the total differs from Stage 10: {result}")
    return result


# --- Bets per game and their block statistics ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Cohort:
    """Every game of a period, with or without a bet, so that all rows share the same blocks and draws."""

    ids: list[str]
    dates: list[date]

    def positions(self) -> dict[str, int]:
        return {game_id: i for i, game_id in enumerate(self.ids)}


@dataclass(frozen=True, slots=True)
class Tally:
    """Bets, wins, losses and profit per game of a cohort. For S0 these are means over the draws."""

    bets: np.ndarray
    won: np.ndarray
    lost: np.ndarray
    profit: np.ndarray


def tally(rows: Sequence[Mapping], cohort: Cohort) -> Tally:
    where = cohort.positions()
    parts = np.zeros((4, len(cohort.ids)))
    for row in rows:
        i = where[row["fixture_id"]]
        parts[:, i] += (1, row["result"] == "WIN", row["result"] == "LOSS", row["profit"])
    return Tally(*parts)


def ratio(top: float, bottom: float) -> float | None:
    return float(top / bottom) if bottom > 0 else None


def difference(first: float | None, second: float | None) -> float | None:
    return None if first is None or second is None else first - second


def resample(dates: Sequence[date], columns: Sequence[np.ndarray],
             statistic: Callable[[np.ndarray], float | None]) -> np.ndarray | None:
    """``block_bootstrap`` of a statistic of sums: the sums per block are resampled instead of the games."""
    groups = blocks(dates)
    sums = np.stack([[column[index].sum() for index in groups] for column in columns])
    return block_bootstrap([dates[index[0]] for index in groups], lambda index: statistic(sums[:, index].sum(axis=1)))


def estimate(dates: Sequence[date], columns: Sequence[np.ndarray],
             statistic: Callable[[np.ndarray], float | None]) -> dict:
    draws = resample(dates, columns, statistic)
    finite = None if draws is None else draws[np.isfinite(draws)]
    return {"value": statistic(np.asarray([column.sum() for column in columns])), "ci": interval(draws),
            "p": two_sided_p(draws), "se": float(finite.std()) if finite is not None and len(finite) else None}


def win_rate(sums: np.ndarray) -> float | None:
    return ratio(sums[0], sums[0] + sums[1])


def per_100(sums: np.ndarray) -> float | None:
    value = ratio(sums[0], sums[1])
    return None if value is None else 100 * value


def win_estimate(cohort: Cohort, bets: Tally) -> dict:
    return estimate(cohort.dates, (bets.won, bets.lost), win_rate)


def return_estimate(cohort: Cohort, bets: Tally) -> dict:
    return estimate(cohort.dates, (bets.profit, bets.bets), per_100)


def return_gap(cohort: Cohort, first: Tally, second: Tally) -> dict:
    return estimate(cohort.dates, (first.profit, first.bets, second.profit, second.bets),
                    lambda s: difference(per_100(s[:2]), per_100(s[2:])))


def win_gap(cohort: Cohort, first: Tally, second: Tally) -> dict:
    return estimate(cohort.dates, (first.won, first.lost, second.won, second.lost),
                    lambda s: difference(win_rate(s[:2]), win_rate(s[2:])))


def summarise(cohort: Cohort, bets: Tally) -> dict:
    won, lost, count = (float(part.sum()) for part in (bets.won, bets.lost, bets.bets))
    rate, value = win_estimate(cohort, bets), return_estimate(cohort, bets)
    whole = all(number.is_integer() for number in (won, lost))
    return {"bets": count, "won": won, "lost": lost, "pushes": count - won - lost, "win_rate": rate["value"],
            "win_rate_ci": rate["ci"], "win_rate_wilson": list(wilson_interval(int(won), int(won + lost))) if whole
            else None, "win_rate_se": rate["se"], "profit": float(bets.profit.sum()), "return_per_100": value["value"],
            "return_ci": value["ci"], "return_p": value["p"], "return_se": value["se"]}


def cohort_of(data: Mapping[int, SeasonLines], seasons: Sequence[int]) -> Cohort:
    return Cohort([i for s in seasons for i in data[s].ids], [day for s in seasons for day in data[s].dates])


def grade_table(rows: Sequence[Mapping], data: Mapping[int, SeasonLines]) -> list[dict]:
    table = []
    for label, seasons in PERIODS:
        cohort = cohort_of(data, seasons)
        for odds in ODDS:
            inside = [r for r in rows if r["season"] in seasons and r["odds"] == odds]
            for group, markets in GROUPS.items():
                for tier, names in TIERS.items():
                    chosen = [r for r in inside if r["market"] in markets and r["tier"] in names]
                    table.append({"period": label, "role": role(seasons), "odds": odds, "break_even": 1 / odds,
                                  "group": group, "tier": tier, **summarise(cohort, tally(chosen, cohort))})
    return table


def rounding_table(rows: Sequence[Mapping], data: Mapping[int, SeasonLines]) -> list[dict]:
    """How often and how far the tie rule moved a line, and the A+B result of the lines it left alone."""
    table = []
    for label, seasons in PERIODS:
        cohort = cohort_of(data, seasons)
        for group in (TEAM, "home", "away"):
            shift = np.concatenate([data[s].line[m] - data[s].exact[m] for s in seasons for m in GROUPS[group]])
            row = {"period": label, "group": group, "lines": len(shift), "moved_up": int((shift > 0).sum()),
                   "moved_down": int((shift < 0).sum()), "not_moved": int((shift == 0).sum()),
                   "mean_shift": float(shift.mean())}
            for odds in ODDS:
                chosen = [r for r in picks(rows, seasons, odds) if r["market"] in GROUPS[group]
                          and r["line"] == r["exact"]]
                found = summarise(cohort, tally(chosen, cohort))
                row |= {f"{name} not moved, {odds}": found[name] for name in
                        ("bets", "win_rate", "win_rate_ci", "return_per_100", "return_ci")}
            table.append(row)
    return table


# --- Strategies ------------------------------------------------------------------------------------------------


def picks(rows: Sequence[Mapping], seasons: Sequence[int], odds: float) -> list[Mapping]:
    """The universe: every line graded A or B at one price."""
    return [r for r in rows if r["season"] in seasons and r["odds"] == odds and r["tier"] in ("A", "B")]


def order(row: Mapping) -> tuple:
    """Highest grade, then highest robust EV, then total before home before away, then the lower game ID."""
    return row["tier"] != "A", -round(row["ev_robust"], 9), MARKETS.index(row["market"]), row["fixture_id"]


def best(rows: Sequence[Mapping], per: str) -> list[Mapping]:
    """The first line in ``order`` of each game (``fixture_id``) or each NBA date (``date``)."""
    groups: dict = {}
    for row in rows:
        groups.setdefault(row[per], []).append(row)
    return [min(groups[key], key=order) for key in sorted(groups)]


@dataclass(frozen=True, slots=True)
class RandomLine:
    """S0: one random A or B line per game. Arrays are (draw, game)."""

    ids: list[str]
    dates: list[date]
    won: np.ndarray
    lost: np.ndarray
    profit: np.ndarray

    @classmethod
    def draw(cls, rows: Sequence[Mapping], draws: int = DRAWS, seed: int = SEED) -> RandomLine:
        games: dict[tuple, list[Mapping]] = {}
        for row in rows:
            games.setdefault((row["date"], row["fixture_id"]), []).append(row)
        keys = sorted(games)
        lines = [sorted(games[key], key=lambda r: MARKETS.index(r["market"])) for key in keys]
        chosen = np.random.default_rng(seed).integers([len(x) for x in lines], size=(draws, len(lines)))
        value = np.zeros((3, len(lines), len(MARKETS)))
        for i, group in enumerate(lines):
            for j, row in enumerate(group):
                value[:, i, j] = row["result"] == "WIN", row["result"] == "LOSS", row["profit"]
        return cls([key[1] for key in keys], [key[0] for key in keys],
                   *(part[np.arange(len(lines)), chosen] for part in value))

    def within(self, ids: set[str]) -> RandomLine:
        keep = np.asarray([i in ids for i in self.ids], dtype=bool)
        return RandomLine([i for i in self.ids if i in ids],
                          [d for d, k in zip(self.dates, keep, strict=True) if k],
                          *(part[:, keep] for part in (self.won, self.lost, self.profit)))

    def tally(self, cohort: Cohort) -> Tally:
        where = cohort.positions()
        index = [where[i] for i in self.ids]
        parts = np.zeros((4, len(cohort.ids)))
        for part, value in zip(parts, (np.ones(len(index)), *(x.mean(axis=0) for x in
                                                              (self.won, self.lost, self.profit))), strict=True):
            part[index] = value
        return Tally(*parts)


def grouped_sums(keys: Sequence, profit: np.ndarray) -> tuple[list, np.ndarray]:
    """Profit per distinct key in ascending order; ``profit`` is (path, bet)."""
    order_ = sorted(set(keys))
    index = {key: i for i, key in enumerate(order_)}
    sums = np.zeros((len(profit), len(order_)))
    np.add.at(sums.T, [index[key] for key in keys], profit.T)
    return order_, sums


def largest_drop(dates: Sequence[date], profit: np.ndarray) -> np.ndarray:
    """Per path, the largest fall of the running profit from its highest point so far, measured after each night."""
    if not len(dates):
        return np.zeros(len(profit))
    _, nights = grouped_sums(dates, profit)
    running = np.concatenate([np.zeros((len(nights), 1)), np.cumsum(nights, axis=1)], axis=1)
    return (np.maximum.accumulate(running, axis=1) - running).max(axis=1)


def worst_month(dates: Sequence[date], profit: np.ndarray) -> tuple[list[str], np.ndarray]:
    """Per path, the calendar month with the lowest profit and that profit."""
    if not len(dates):
        return [""] * len(profit), np.zeros(len(profit))
    months, sums = grouped_sums([f"{day:%Y-%m}" for day in dates], profit)
    return [months[i] for i in sums.argmin(axis=1)], sums.min(axis=1)


def path_fields(dates: Sequence[date], profit: np.ndarray) -> dict:
    """Drop and worst month of one path, or their means over the draws of S0."""
    months, worst = worst_month(dates, profit)
    common = max(sorted(set(months)), key=months.count)
    return {"largest_drop": float(largest_drop(dates, profit).mean()), "worst_month": common,
            "worst_month_profit": float(worst.mean()),
            "worst_month_bets": sum(f"{day:%Y-%m}" == common for day in dates)}


def strategies(rows: Sequence[Mapping], data: Mapping[int, SeasonLines],
               draws: int = DRAWS) -> tuple[list[dict], list[dict]]:
    """Every strategy per period and price, and the pairs of the protocol."""
    table, pairs = [], []
    for odds in ODDS:
        random_line = RandomLine.draw(picks(rows, SCORED, odds), draws)
        for label, seasons in PERIODS:
            cohort, universe = cohort_of(data, seasons), picks(rows, seasons, odds)
            control = random_line.within(set(cohort.ids))
            chosen = {S1: universe, S2: best(universe, "fixture_id"), S3: best(universe, "date")}
            tallies = {S0: control.tally(cohort)} | {name: tally(bets, cohort) for name, bets in chosen.items()}
            head = {"period": label, "role": role(seasons), "odds": odds}
            for name, bets in tallies.items():
                path = path_fields(control.dates, control.profit) if name == S0 else path_fields(
                    [r["date"] for r in chosen[name]], np.asarray([[r["profit"] for r in chosen[name]]]))
                table.append({**head, "strategy": name, "break_even": 1 / odds, "games": int((bets.bets > 0).sum()),
                              **summarise(cohort, bets), **path})
            for first, second in PAIRS:
                pairs.append({**head, "comparison": f"{first} minus {second}", "primary": label == POOLED
                              and odds == PRIMARY_ODDS and (first, second) == PAIRS[0],
                              **return_gap(cohort, tallies[first], tallies[second])})
    own = [row for row in table if row["period"] == POOLED]
    for row, adjusted in zip(own, holm([row["return_p"] for row in own]), strict=True):
        row["return_p_holm"] = adjusted
    return table, pairs


def terciles(rows: Sequence[Mapping], data: Mapping[int, SeasonLines]) -> tuple[list[dict], list[dict]]:
    """Win rate and return by robust EV within A+B. The cut points come from pooled development at each price."""
    table, gaps = [], []
    names = ("lowest", "middle", "highest")
    for odds in ODDS:
        cuts = np.quantile([r["ev_robust"] for r in picks(rows, DEVELOPMENT, odds)], [1 / 3, 2 / 3])
        for label, seasons in PERIODS:
            cohort, tallies = cohort_of(data, seasons), {}
            universe = picks(rows, seasons, odds)
            third = np.searchsorted(cuts, [r["ev_robust"] for r in universe], side="right")
            head = {"period": label, "role": role(seasons), "odds": odds}
            for number, name in enumerate(names):
                chosen = [r for r, t in zip(universe, third, strict=True) if t == number]
                tallies[name] = tally(chosen, cohort)
                table.append({**head, "tercile": name, "ev_from": None if number == 0 else float(cuts[number - 1]),
                              "ev_below": None if number == 2 else float(cuts[number]),
                              **{f"{m} lines": sum(r["market"] == m for r in chosen) for m in MARKETS},
                              **summarise(cohort, tallies[name])})
            for measure, gap in (("win rate", win_gap), ("return per 100", return_gap)):
                gaps.append({**head, "comparison": f"highest minus lowest EV tercile, {measure}",
                             **gap(cohort, tallies["highest"], tallies["lowest"])})
    return table, gaps


def adjust(rows: Sequence[dict]) -> None:
    """Holm over the 13 descriptive comparisons on pooled development; the primary one stays outside."""
    family = [row for row in rows if row["period"] == POOLED and not row.get("primary")]
    for row, adjusted in zip(family, holm([row["p"] for row in family]), strict=True):
        row["p_holm"] = adjusted


# --- How the three results of one game move together -----------------------------------------------------------


def independent_bets(keys: Sequence, profit: np.ndarray) -> float | None:
    """The number of independent bets with the same uncertainty of the mean, when bets with one key move together."""
    centred = profit - profit.mean()
    _, sums = grouped_sums(keys, centred[None, :])
    clustered = float((sums ** 2).sum())
    return None if clustered <= 0 else float(len(profit) * (centred ** 2).sum() / clustered)


def together(rows: Sequence[Mapping], data: Mapping[int, SeasonLines]) -> list[dict]:
    table = []
    for label, seasons in PERIODS:
        gap = {m: np.concatenate([data[s].actual[m] - data[s].exact[m] for s in seasons]) for m in MARKETS}
        for odds in ODDS:
            universe = picks(rows, seasons, odds)
            by_game: dict[str, dict[str, Mapping]] = {}
            for row in universe:
                by_game.setdefault(row["fixture_id"], {})[row["market"]] = row
            for first, second in (("total", "home"), ("total", "away"), ("home", "away")):
                both = [(g[first], g[second]) for g in by_game.values() if first in g and second in g]
                profit = np.asarray([[a["profit"], b["profit"]] for a, b in both]).reshape(-1, 2)
                varied = len(both) > 1 and np.all(profit.std(axis=0) > 0)
                table.append({
                    "period": label, "odds": odds, "pair": f"{first} and {second}", "games": len(gap[first]),
                    "correlation of result minus line": float(np.corrcoef(gap[first], gap[second])[0, 1]),
                    "games with both A or B": len(both),
                    "same direction": ratio(sum(a["side"] == b["side"] for a, b in both), len(both)),
                    "correlation of profits": float(np.corrcoef(profit.T)[0, 1]) if varied else None,
                    "both won": ratio(sum(a["result"] == b["result"] == "WIN" for a, b in both), len(both)),
                    "both lost": ratio(sum(a["result"] == b["result"] == "LOSS" for a, b in both), len(both))})
            profit = np.asarray([row["profit"] for row in universe])
            counts = [len(g) for g in by_game.values()]
            table.append({
                "period": label, "odds": odds, "pair": "all A or B lines", "games": len(gap["total"]), "bets": len(profit),
                "games with a bet": len(by_game), **{f"games with {n}": counts.count(n) for n in (1, 2, 3)},
                "independent bets, games": independent_bets([r["fixture_id"] for r in universe], profit),
                "independent bets, 14-day blocks": independent_bets(
                    [r["date"].toordinal() // 14 for r in universe], profit)})
    return table


# --- Decisions -------------------------------------------------------------------------------------------------


def above(ci: Sequence[float] | None) -> bool:
    return ci is not None and ci[0] > 0


def below(ci: Sequence[float] | None) -> bool:
    return ci is not None and ci[1] < 0


def suspicious_returns(tables: Mapping[str, Sequence[Mapping]]) -> list[str]:
    """Every reported return whose interval is above 0, in any table: a possible leak to look into."""
    names = ("period", "odds", "strategy", "group", "tier", "tercile")
    return [", ".join([table, *(str(row[name]) for name in names if name in row), key])
            for table, rows in tables.items() for row in rows for key, value in row.items()
            if key.startswith("return_ci") and above(value)]


def decide(scores: Sequence[Mapping], weights: Sequence[Mapping], table: Sequence[Mapping],
           comparisons: Sequence[Mapping], others: Mapping[str, Sequence[Mapping]] | None = None) -> dict:
    """The three pre-registered rules on pooled development. ``others`` only feeds the suspicion check."""
    score = next(r for r in scores if r["period"] == POOLED and r["group"] == TEAM)
    weight = next(r for r in weights if r["use"] == "decision" and r["group"] == TEAM)
    primary = [r for r in comparisons if r.get("primary")]
    if len(primary) != 1:
        raise ValueError("Exactly one primary comparison is expected")
    primary = primary[0]
    own = [r for r in table if r["period"] == POOLED]
    return {
        "1 the forecast adds information": above(weight["w_unconstrained_ci"]) and below(score["ci"]),
        "1 details": {"w": weight["w_unconstrained"], "w_ci": weight["w_unconstrained_ci"],
                      "log_loss_difference": score["difference"], "log_loss_ci": score["ci"]},
        "2 the ranking helps": above(primary["ci"]),
        "2 details": {name: primary[name] for name in ("comparison", "value", "ci", "p", "se")},
        "3 profitable": {f"{r['strategy']} at {r['odds']}": above(r["return_ci"]) for r in own},
        "suspicious": {"log loss": bool(score["difference"] < SUSPICIOUS_LOG_LOSS),
                       "returns": suspicious_returns({"strategies": table, **(others or {})})}}


def detectable(scores: Sequence[Mapping], weights: Sequence[Mapping], grades: Sequence[Mapping],
               table: Sequence[Mapping], comparisons: Sequence[Mapping]) -> list[dict]:
    """The smallest true effect that a two-sided 5% test finds in 80% of such samples."""
    rows = []
    for label, _ in PERIODS:
        def add(what: str, se: float | None, unit: str, label=label) -> None:
            rows.append({"period": label, "effect": what, "unit": unit,
                         "smallest_detectable": None if se is None else POWER * se})

        for r in comparisons:
            if r["period"] == label and r["odds"] == PRIMARY_ODDS:
                add(r["comparison"], r["se"], "win rate" if r["comparison"].endswith("win rate") else "per 100 staked")
        for r in table:
            if r["period"] == label and r["odds"] == PRIMARY_ODDS:
                add(f"return of {r['strategy']}", r["return_se"], "per 100 staked")
        for r in grades:
            if r["period"] == label and r["odds"] == PRIMARY_ODDS and r["tier"] == "A+B":
                add(f"win rate of A+B, {r['group']}", r["win_rate_se"], "win rate")
        for r in scores:
            if r["period"] == label and r["ci"] is not None:
                add(f"log loss, {r['group']}", (r["ci"][1] - r["ci"][0]) / (2 * 1.959964), "log loss")
    rows += [{"period": r["fitted on"], "effect": f"w, {r['group']}", "unit": "weight",
              "smallest_detectable": r["detectable_w"]} for r in weights if r["use"] == "decision"]
    return rows


# --- Inputs ----------------------------------------------------------------------------------------------------


def block_errors(members, present, by_id: Mapping[str, object]) -> dict[str, np.ndarray]:
    """Home and away errors of the rebuilt ensemble on its calibration block, in the order of the block."""
    from .team_strength_study import combine as fuse

    points = fuse(present.weights, members.block_points)
    actual = np.asarray([(by_id[i].game.home_score, by_id[i].game.away_score) for i in members.block_ids], dtype=float)
    return {"home": actual[:, 0] - points[:, 0], "away": actual[:, 1] - points[:, 1]}


def season_lines(season: int, stored, frame: Mapping, lines: Mapping, margins: Mapping[str, float],
                 shapes: Mapping[str, np.ndarray], table: Mapping) -> SeasonLines:
    """Lines, forecasts and results of the Stage 10 cohort of one season."""
    where = {game_id: i for i, game_id in enumerate(stored.game_ids)}
    index = [where[i] for i in lines["ids"]]
    points, actual = stored.points["ensemble"][index], stored.actual[index]
    exact = {"total": np.asarray(lines["line"], dtype=float)}
    exact |= implied_lines(exact["total"], np.asarray([margins[i] for i in lines["ids"]]))
    keep = stored.available
    ids, dates = ([x for x, k in zip(part, keep, strict=True) if k] for part in (stored.game_ids, stored.dates))
    errors = {"total": errors_of(frame)}
    for j, side in enumerate(("home", "away")):
        errors[side] = errors_of({"dates": dates, "ids": ids, "actual_total": stored.actual[keep][:, j],
                                  "total": stored.points["ensemble"][keep][:, j]})
    return SeasonLines(
        season, list(lines["ids"]), list(lines["dates"]), exact, {m: graded_line(v) for m, v in exact.items()},
        {"total": lines["forecast"], "home": points[:, 0], "away": points[:, 1]},
        {"total": lines["actual"], "home": actual[:, 0], "away": actual[:, 1]}, lines["range"],
        {"total": lines["shape_block"], **shapes}, errors, {m: prior_before(table, m, season) for m in MARKETS})


def load(data_dir: Path, stage10: Path, cache: Path, workers: int) -> tuple[dict[int, SeasonLines], list[date], dict]:
    from .daily_forecast import load_frozen_model
    from .game_uncertainty_study import stored_forecasts
    from .market_history import load_snapshot
    from .market_history_data import join, read_dataset
    from .recalibration_forecasts import ReproductionError, Season, gate_d2
    from .recalibration_study import lines_frame, season_frame
    from .team_strength_study import (
        Members,
        _members_job,
        build_ensemble,
        cached,
        code_hash,
        gate_r0,
        inputs_hash,
        load_inputs,
    )

    inputs = load_inputs(data_dir)
    by_id = {row.game.game_id: row for row in inputs.rows}
    g, checks = stored_forecasts(data_dir, stage10, inputs.history, inputs.ensemble)
    refits = {s: Season.from_json(json.loads((stage10 / f"F_{s}.json").read_text(encoding="utf-8"))) for s in SEASONS}
    checks["D2"] = gate_d2(refits)
    table = prior_table(refits)
    committed = {row["season_end_year"]: row for row in read_table()["families"]["ensemble"]["total"]}
    if any(table[s]["total"] != committed[s] for s in SEASONS):
        raise ReproductionError("The total rows of the prior differ from season_bias.json")
    checks["prior_rows"] = table
    key = f"{code_hash()}_{inputs_hash(inputs.rows, inputs.labels)}"
    members = cached(cache, {s: f"members_{s}_{key}.json" for s in SEASONS}, Members.from_json, _members_job,
                     (inputs.rows, inputs.labels), workers)
    checks["R0"], shapes = [], {}
    for season in SEASONS:
        present = build_ensemble(members[season], by_id)
        checks["R0"].append(gate_r0(members[season], present, g[season]))
        shapes[season] = block_errors(members[season], present, by_id)
        stored = g[season].calibrated()
        worst = max(np.abs(np.sort(shapes[season]["home"] + sign * shapes[season]["away"]) - residuals).max()
                    for sign, residuals in ((1, stored.residual_total), (-1, stored.residual_margin)))
        if worst > TOLERANCE:
            raise ReproductionError(f"The home and away block errors of {season} differ from the stored ones: {worst}")
    points = load_frozen_model(data_dir).predict_many(inputs.rows)
    v3 = {row.game.game_id: float(p.projected_home_points + p.projected_away_points)
          for row, p in zip(inputs.rows, points, strict=True) if row.game.season_end_year >= 2023}
    raw, _ = load_snapshot(data_dir)
    joined, _ = join(read_dataset(raw), inputs.history)
    margins = {row["fixture_id"]: row["market_home_margin"] for row in joined}
    frames = {s: season_frame(value) for s, value in g.items()}
    lines = lines_frame(g, frames, joined, v3)
    data = {s: season_lines(s, g[s], frames[s], lines[s], margins, shapes[s], table) for s in SEASONS}
    return data, sorted({game.game_date for game in inputs.history}), checks


# --- Study -----------------------------------------------------------------------------------------------------


def run(data_dir: Path, stage10: Path, stage10_run: Path, cache: Path, output: Path, workers: int) -> dict:
    from .recalibration_study import _csv, _plain, provenance
    from .v31_experiment import _new_directory, _write_json

    started = datetime.now(UTC)
    data, result_dates, checks = load(data_dir, stage10, cache, workers)
    print("Checks R0, R1, D2 and the prior passed", flush=True)
    rows = grade_all(data, result_dates, workers)
    checks["stage10_grades"] = check_stage10(rows, stage10_run / "a2_lines.csv")
    print("Total grades equal Stage 10:", checks["stage10_grades"], flush=True)
    scores, weights = information(data)
    checks["stage10_weights"] = check_weights(scores, weights, stage10_run)
    print("Weights of the total equal Stage 10", flush=True)
    table, comparisons = strategies(rows, data)
    tercile_rows, gaps = terciles(rows, data)
    comparisons += gaps
    adjust(comparisons)
    grades = grade_table(rows, data)
    rounding = rounding_table(rows, data)
    decision = decide(scores, weights, table, comparisons,
                      {"grades": grades, "terciles": tercile_rows, "rounding": rounding})
    priors = [{"season": period_label(s), "market": m, "prior_mean": p.mean, "tau": p.tau, "se_mean": p.se_mean,
               "seasons": p.seasons} for s in SCORED for m in MARKETS if (p := data[s].prior[m]) is not None]
    with _new_directory(output) as pending:
        for name, content in (("accuracy", accuracy(data)), ("information", scores), ("weights", weights),
                              ("grades", grades), ("rounding", rounding), ("strategies", table),
                              ("comparisons", comparisons), ("terciles", tercile_rows),
                              ("together", together(rows, data)), ("priors", priors), ("lines", rows),
                              ("detectable", detectable(scores, weights, grades, table, comparisons))):
            _csv(pending / f"{name}.csv", content)
        _write_json(pending / "summary.json", _plain({
            "started_utc": started.isoformat(), "provenance": provenance(__file__), "stage10_cache": stage10.name,
            "stage10_run": stage10_run.name, "checks": checks, "decision": decision,
            "games": {period_label(s): len(data[s].ids) for s in SEASONS}, "last_result_date": result_dates[-1]}))
    print("Decision:", json.dumps(_plain(decision)), flush=True)
    return decision


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for name in ("--data-dir", "--stage10-cache", "--stage10-run", "--cache", "--output"):
        parser.add_argument(name, type=Path, required=True)
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args(argv)
    data_dir, cache, output = args.data_dir.resolve(), args.cache.resolve(), args.output.resolve()
    if any(path.is_relative_to(data_dir) for path in (cache, output)):
        raise ValueError("Outputs and the cache must lie outside the data directory")
    if output.exists():
        raise ValueError(f"{output} already exists")
    run(data_dir, args.stage10_cache.resolve(), args.stage10_run.resolve(), cache, output, args.workers)
    print("Written to", output, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
