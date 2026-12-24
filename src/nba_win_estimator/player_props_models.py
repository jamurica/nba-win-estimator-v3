"""Stage 8b, Part A: count distributions, CRPS, the baseline and V1-V3. Research only.

Everything works on the arrays of ``player_props_data.build_rows``. Actual minutes and counts are read only to fit
on earlier seasons and to score. See docs/PLAYER_PROPS_PROTOCOL.md.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from .player_props_data import (
    AVERAGE_HALF_LIVES,
    HALF_LIVES,
    RATE_HALF_LIVES,
    STATS,
)

TUNING = (2020, 2021, 2022)
FIRST_TARGET = 2020
FIRST_CHRONOLOGICAL = 2021
SHRINK_GAMES = (0, 3, 10, 30, 100)
MATCHUP_GAMES = (10, 25, 50, 100)
LEAVES = (4, 8, 16)
ITERATIONS = (50, 100, 200, 400)
LEARNING_RATE = 0.05
MIN_LEAF_ROWS = 100
SEED = 2027
MINUTES_RANGE = (5.0, 44.0)
SUPPORT = {"PTS": 150, "PRA": 150, "REB": 60, "AST": 60, "3PM": 60}
SETS = ("Basic", "Known absences")
MU_FLOOR = 0.02
CHUNK = 8192

Rows = Mapping[str, np.ndarray]


# --- One process per target ------------------------------------------------------------------------------------

_SHARED: dict[str, Rows] = {}


def _start_worker(rows: Rows) -> None:
    from threadpoolctl import threadpool_limits

    threadpool_limits(limits=1)  # one thread keeps the boosting bit-identical between runs
    _SHARED["rows"] = rows


def _call(function: Callable, target: str, arguments: tuple):
    return function(_SHARED["rows"], target, *arguments)


def per_target(function: Callable, rows: Rows, *arguments, workers: int = 1) -> list:
    """``function(rows, target, *arguments)`` for every target, in the order of STATS."""
    if workers <= 1:
        return [function(rows, target, *arguments) for target in STATS]
    with ProcessPoolExecutor(min(workers, len(STATS)), initializer=_start_worker, initargs=(rows,)) as pool:
        return [job.result() for job in [pool.submit(_call, function, target, arguments) for target in STATS]]


# --- Count distribution ----------------------------------------------------------------------------------------


def nb_shape(mu: np.ndarray, a: float, b: float) -> np.ndarray:
    """Negative binomial size n for the variance mu + a * mu^b."""
    return np.minimum(mu ** 2 / (a * mu ** b), 1e7)


def nb_log_pmf(x: np.ndarray, mu: np.ndarray, a: float, b: float) -> np.ndarray:
    from scipy.special import gammaln

    n = nb_shape(mu, a, b)
    return (gammaln(x + n) - gammaln(n) - gammaln(x + 1) + n * (np.log(n) - np.log(n + mu))
            + x * (np.log(mu) - np.log(n + mu)))


def distribution(mu: np.ndarray, a: float, b: float, top: int) -> np.ndarray:
    """P(X = 0..top) per row; the mass above ``top`` is added to the last value."""
    mu = np.maximum(np.asarray(mu, dtype=float), MU_FLOOR)[:, None]
    pmf = np.exp(nb_log_pmf(np.arange(top + 1, dtype=float)[None, :], mu, a, b))
    pmf[:, -1] += np.maximum(0.0, 1.0 - pmf.sum(axis=1))
    return pmf


def crps(cdf: np.ndarray, y: np.ndarray) -> np.ndarray:
    steps = np.arange(cdf.shape[1])[None, :] >= np.asarray(y)[:, None]
    return np.sum((cdf - steps) ** 2, axis=1)


def crps_of(mu: np.ndarray, y: np.ndarray, a: float, b: float, top: int) -> np.ndarray:
    return np.concatenate([crps(np.cumsum(distribution(mu[i:i + CHUNK], a, b, top), axis=1), y[i:i + CHUNK])
                           for i in range(0, len(mu), CHUNK)])


def fit_dispersion(mu: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    """Maximum likelihood a and b of the variance mu + a * mu^b."""
    from scipy.optimize import minimize

    mu = np.maximum(np.asarray(mu, dtype=float), MU_FLOOR)
    y = np.asarray(y, dtype=float)

    def loss(theta: np.ndarray) -> float:
        return -float(np.mean(nb_log_pmf(y, mu, math.exp(theta[0]), theta[1])))

    found = minimize(loss, np.asarray([-1.0, 1.3]), method="Nelder-Mead", bounds=[(-12, 5), (0, 3)],
                     options={"xatol": 1e-3, "fatol": 1e-8, "maxiter": 400})
    return float(math.exp(found.x[0])), float(found.x[1])


# --- Baseline and V1 -------------------------------------------------------------------------------------------


def stat(target: str) -> int:
    return STATS.index(target)


def shrunk_average(weighted_sum: np.ndarray, weight: np.ndarray, long_mean: np.ndarray, kappa: float) -> np.ndarray:
    return (weighted_sum + kappa * long_mean) / (weight + kappa)


def baseline_mean(rows: Rows, target: str, half_life: int, kappa: float) -> np.ndarray:
    h, s = HALF_LIVES.index(half_life), stat(target)
    return shrunk_average(rows["ew_stats"][:, h, s], rows["weight"][:, h], rows["long_stats"][:, s], kappa)


def expected_minutes(rows: Rows, half_life: int, kappa: float) -> np.ndarray:
    h = HALF_LIVES.index(half_life)
    return shrunk_average(rows["ew_minutes"][:, h], rows["weight"][:, h], rows["long_minutes"], kappa)


def rate(rows: Rows, target: str, half_life: int) -> np.ndarray:
    h, s = HALF_LIVES.index(half_life), stat(target)
    k = rows["prior_k"][:, s]
    return (rows["ew_stats"][:, h, s] + k * rows["prior_rate"][:, s]) / (rows["ew_exposure"][:, h] + k)


def pace_factor(rows: Rows, games: float) -> np.ndarray:
    level = rows["league_pace"]
    own = (rows["own_pace_sum"] + games * level) / (rows["own_pace_games"] + games)
    other = (rows["other_pace_sum"] + games * level) / (rows["other_pace_games"] + games)
    return (own + other - level) / level


def opponent_factor(rows: Rows, target: str, games: float) -> np.ndarray:
    return (rows["allowed_games"][:, stat(target)] + games) / (rows["faced_games"] + games)


def per_minute(rows: Rows, target: str, half_life: int, games: float) -> np.ndarray:
    """r* = r * P * O of V1."""
    return rate(rows, target, half_life) * pace_factor(rows, games) * opponent_factor(rows, target, games)


# --- V2 --------------------------------------------------------------------------------------------------------


def minutes_design(rows: Rows, minutes: np.ndarray) -> np.ndarray:
    delta = rows["known_delta"]
    return np.column_stack([delta, rows["known_same"], delta * (minutes - 28.0) / 10.0])


def fit_minutes(rows: Rows, minutes: np.ndarray, fit: np.ndarray) -> np.ndarray:
    design = minutes_design(rows, minutes)[fit]
    return np.linalg.lstsq(design, (rows["minutes"] - minutes)[fit], rcond=None)[0]


def redistributed_minutes(rows: Rows, minutes: np.ndarray, gamma: np.ndarray) -> np.ndarray:
    return np.clip(minutes + minutes_design(rows, minutes) @ gamma, *MINUTES_RANGE)


def surplus(rows: Rows, target: str, half_life: int) -> np.ndarray:
    return rows["known_surplus"][:, RATE_HALF_LIVES.index(half_life), stat(target)]


def fit_surplus(y: np.ndarray, mu: np.ndarray, v: np.ndarray) -> float:
    """One-parameter Poisson regression of y on v with offset log(mu)."""
    delta = 0.0
    for _ in range(50):
        fitted = mu * np.exp(delta * v)
        information = float(fitted @ v ** 2)
        if information <= 0:
            return 0.0
        step = float((y - fitted) @ v) / information
        delta += step
        if abs(step) < 1e-9:
            break
    return delta


# --- V3 --------------------------------------------------------------------------------------------------------


def features(rows: Rows, target: str, settings: Mapping, information: str) -> np.ndarray:
    own, minutes = settings["targets"][target], settings["minutes"]
    s = stat(target)
    m = expected_minutes(rows, minutes["half_life"], minutes["kappa"])
    r = rate(rows, target, own["rate_half_life"])
    p, o = pace_factor(rows, own["matchup_games"]), opponent_factor(rows, target, own["matchup_games"])
    columns = [
        m * r * p * o, baseline_mean(rows, target, own["half_life"], own["kappa"]), rows["long_stats"][:, s],
        rows["season_stats"][:, s], rows["last10_stats"][:, s], m, rows["expected"], rows["long_minutes"],
        rows["last_minutes"], rows["sd_minutes"], r, p, o, rows["home"], rows["rest"], rows["days_out"],
        rows["team_games"], rows["season_games"], rows["team_appearances"], rows["start_share"], rows["position"],
        rows["team_share"],
    ]
    if information == SETS[1]:
        columns += [rows["known_delta"], rows["known_same"], surplus(rows, target, own["rate_half_life"]),
                    rows["known_count"], rows["known_minutes"]]
    return np.column_stack(columns)


def fit_boosting(x: np.ndarray, y: np.ndarray, exposure: np.ndarray, leaves: int, iterations: int):
    """Poisson boosting of y with offset log(exposure), written as y / exposure with weights."""
    from sklearn.ensemble import HistGradientBoostingRegressor

    model = HistGradientBoostingRegressor(
        loss="poisson", learning_rate=LEARNING_RATE, max_leaf_nodes=leaves, max_iter=iterations,
        min_samples_leaf=MIN_LEAF_ROWS, early_stopping=False, random_state=SEED)
    return model.fit(x, y / exposure, sample_weight=exposure)


# --- Tuning (seasons 2020-2022 only) ---------------------------------------------------------------------------


def take(rows: Rows, mask: np.ndarray) -> dict[str, np.ndarray]:
    return {key: value[mask] for key, value in rows.items()}


def in_sample_crps(mu: np.ndarray, y: np.ndarray, target: str) -> float:
    a, b = fit_dispersion(mu, y)
    return float(crps_of(mu, y, a, b, SUPPORT[target]).mean())


def _best(grid: Sequence[Mapping], key: str) -> Mapping:
    """The first grid row with the lowest value."""
    return min(grid, key=lambda row: row[key])


def _tune_target(rows: Rows, target: str, minutes: np.ndarray) -> tuple[dict, list[dict]]:
    y = rows["y"][:, stat(target)]
    grid = [{"step": "baseline", "target": target, "half_life": h, "kappa": k,
             "value": in_sample_crps(baseline_mean(rows, target, h, k), y, target)}
            for h in AVERAGE_HALF_LIVES for k in SHRINK_GAMES]
    base = _best(grid, "value")
    log = [row | {"chosen": row is base} for row in grid]
    grid = [{"step": "V1", "target": target, "rate_half_life": h, "matchup_games": g,
             "value": in_sample_crps(minutes * per_minute(rows, target, h, g), y, target)}
            for h in RATE_HALF_LIVES for g in MATCHUP_GAMES]
    one = _best(grid, "value")
    log += [row | {"chosen": row is one} for row in grid]
    return {"half_life": base["half_life"], "kappa": base["kappa"], "rate_half_life": one["rate_half_life"],
            "matchup_games": one["matchup_games"]}, log


def tune_averages(rows: Rows, workers: int = 1) -> tuple[dict, list[dict]]:
    """Minutes, baseline and V1 settings from the tuning seasons."""
    rows = take(rows, np.isin(rows["season"], TUNING))
    grid = [{"step": "minutes", "target": "", "half_life": h, "kappa": k,
             "value": float(np.mean((rows["minutes"] - expected_minutes(rows, h, k)) ** 2))}
            for h in AVERAGE_HALF_LIVES for k in SHRINK_GAMES]
    best = _best(grid, "value")
    log = [row | {"chosen": row is best} for row in grid]
    settings = {"minutes": {"half_life": best["half_life"], "kappa": best["kappa"]}, "targets": {}}
    minutes = expected_minutes(rows, best["half_life"], best["kappa"])
    for target, (own, more) in zip(STATS, per_target(_tune_target, rows, minutes, workers=workers), strict=True):
        settings["targets"][target] = own
        log += more
    return settings, log


def v1_mean(rows: Rows, target: str, settings: Mapping) -> np.ndarray:
    own, minutes = settings["targets"][target], settings["minutes"]
    return (expected_minutes(rows, minutes["half_life"], minutes["kappa"])
            * per_minute(rows, target, own["rate_half_life"], own["matchup_games"]))


def _tune_boosting_target(rows: Rows, target: str, settings: Mapping) -> tuple[dict, list[dict]]:
    y, base = rows["y"][:, stat(target)], v1_mean(rows, target, settings)
    chosen, log = {}, []
    for information in SETS:
        x = features(rows, target, settings, information)
        grid = []
        for leaves in LEAVES:
            means = {n: [] for n in ITERATIONS}
            observed = []
            for season in TUNING[1:]:
                fit, score = rows["season"] < season, rows["season"] == season
                model = fit_boosting(x[fit], y[fit], base[fit], leaves, max(ITERATIONS))
                observed.append(y[score])
                for step, values in enumerate(model.staged_predict(x[score]), start=1):
                    if step in means:
                        means[step].append(values * base[score])
            truth = np.concatenate(observed)
            grid += [{"step": "V3", "target": target, "information": information, "leaves": leaves,
                      "iterations": n, "value": in_sample_crps(np.concatenate(means[n]), truth, target)}
                     for n in ITERATIONS]
        best = _best(grid, "value")
        log += [row | {"chosen": row is best} for row in grid]
        chosen[information] = {"leaves": best["leaves"], "iterations": best["iterations"]}
    return chosen, log


def tune_boosting(rows: Rows, settings: dict, workers: int = 1) -> tuple[dict, list[dict]]:
    """Leaves and iterations per target and information set: fit 2020, score 2021; fit 2020-21, score 2022."""
    rows = take(rows, np.isin(rows["season"], TUNING))
    log = []
    found = per_target(_tune_boosting_target, rows, settings, workers=workers)
    targets = {}
    for target, (chosen, more) in zip(STATS, found, strict=True):
        targets[target] = settings["targets"][target] | {"boosting": chosen}
        log += more
    return settings | {"targets": targets}, log


# --- Chronological forecasts -----------------------------------------------------------------------------------


def _target_means(rows: Rows, target: str, settings: Mapping, later: Sequence[int], minutes: np.ndarray,
                  gammas: Mapping[int, np.ndarray]) -> tuple[dict, list[dict]]:
    season = rows["season"]
    own, s = settings["targets"][target], stat(target)
    y = rows["y"][:, s]
    star = per_minute(rows, target, own["rate_half_life"], own["matchup_games"])
    first = minutes * star
    means = {(SETS[0], "Baseline", target): baseline_mean(rows, target, own["half_life"], own["kappa"]),
             (SETS[0], "Season average", target): rows["season_stats"][:, s],
             (SETS[0], "Last-10 average", target): rows["last10_stats"][:, s],
             (SETS[0], "V1", target): first,
             ("Oracle", "V1 with actual minutes", target): rows["minutes"] * star}
    v = surplus(rows, target, own["rate_half_life"])
    two, fits = np.full(len(season), np.nan), []
    for j in later:
        fit, score = season < j, season == j
        base = redistributed_minutes(rows, minutes, gammas[j]) * star
        delta = fit_surplus(y[fit], base[fit], v[fit])
        two[score] = (base * np.exp(delta * v))[score]
        fits.append({"season": j, "target": target, "fit_seasons": sorted({int(i) for i in season[fit]}),
                     "fit_rows": int(fit.sum()), "gamma_all": float(gammas[j][0]), "gamma_same": float(gammas[j][1]),
                     "gamma_minutes": float(gammas[j][2]), "delta": delta})
    means[(SETS[1], "V2", target)] = two
    for information in SETS:
        x = features(rows, target, settings, information)
        chosen = own["boosting"][information]
        three = np.full(len(season), np.nan)
        for j in later:
            fit, score = season < j, season == j
            model = fit_boosting(x[fit], y[fit], first[fit], chosen["leaves"], chosen["iterations"])
            three[score] = model.predict(x[score]) * first[score]
        means[(information, "V3", target)] = three
    return means, fits


def chronological(rows: Rows, settings: Mapping, seasons: Sequence[int],
                  workers: int = 1) -> tuple[dict, dict, list[dict]]:
    """Mean forecasts keyed by (information set, model, target), V2 minutes, and the fitted coefficients.

    The baseline, the references and V1 have nothing fitted on the target counts beyond the frozen settings. V2 and
    V3 of season j are fitted on seasons 2020 to j - 1.
    """
    season = rows["season"]
    minutes = expected_minutes(rows, settings["minutes"]["half_life"], settings["minutes"]["kappa"])
    later = [s for s in seasons if s >= FIRST_CHRONOLOGICAL]
    second = np.full(len(season), np.nan)
    gammas = {}
    for j in later:
        gammas[j] = fit_minutes(rows, minutes, season < j)
        second[season == j] = redistributed_minutes(rows, minutes, gammas[j])[season == j]
    means: dict[tuple[str, str, str], np.ndarray] = {}
    fits = []
    for found, more in per_target(_target_means, rows, settings, later, minutes, gammas, workers=workers):
        means |= found
        fits += more
    return means, {"M": minutes, "M2": second}, fits


def _target_dispersions(rows: Rows, target: str, means: Mapping, scored: Sequence[int]) -> dict:
    y, result = rows["y"][:, stat(target)], {}
    for key, mu in means.items():
        if key[2] != target:
            continue
        for season in scored:
            fit = (rows["season"] >= FIRST_CHRONOLOGICAL) & (rows["season"] < season)
            if not fit.any() or not np.isfinite(mu[fit]).all():
                raise ValueError(f"No earlier forecasts to fit the dispersion of {key} for {season}")
            result[(*key, season)] = fit_dispersion(mu[fit], y[fit])
    return result


def dispersions(rows: Rows, means: Mapping, scored: Sequence[int],
                workers: int = 1) -> dict[tuple, tuple[float, float]]:
    """(a, b) per model key and scored season, fitted on the model's own forecasts of 2021 to season - 1."""
    slim = {"season": rows["season"], "y": rows["y"]}
    result = {}
    for found in per_target(_target_dispersions, slim, means, scored, workers=workers):
        result |= found
    return result
