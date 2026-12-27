"""Part A of the handicap study: features, walk-forward corrections of the line and the chance of a cover.

The target is result minus line. Every forecast of a season is fitted on earlier seasons, and every feature uses
earlier NBA dates only. Research only, see docs/HANDICAP_PROTOCOL.md.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from itertools import groupby

import numpy as np

from .handicap_data import Game
from .team_strength import ALTITUDE, city, distance, zone_gap

SEATTLE = (47.62, -122.35, "America/Los_Angeles")
FORM_GAMES, REST_CAP = 10, 4
ELO_START, ELO_K, ELO_HOME, ELO_KEPT, ELO_PER_POINT = 1500.0, 20.0, 100.0, 0.75, 28.0
FEATURES = (
    "home rest days", "visitor rest days", "home back-to-back", "visitor back-to-back", "home games in 7 days",
    "visitor games in 7 days", "home travel", "visitor travel", "home time zones", "visitor time zones",
    "visitor at altitude", "line", "size of the line", "home favourite", "phase", "Elo minus line", "home form",
    "visitor form")
FIRST_FIT, FIRST_FORECAST = 2009, 2011  # the first season fitted on and the first one forecast
RIDGE = (100_000.0, 10_000.0, 1_000.0, 100.0)  # the simpler setting first: it wins a tie
DEPTHS, TREES = (1, 2, 3), (25, 100, 300)
BOOSTING = tuple((depth, trees) for depth in DEPTHS for trees in TREES)
A1, A2 = "A1 ridge", "A2 boosting"
VARIANTS = {A1: RIDGE, A2: BOOSTING}
SEED = 2027


def venue(team: str, season: int) -> tuple[float, float, str]:
    return SEATTLE if team == "OKC" and season == 2008 else city(team, season)


def elo_update(home: float, away: float, margin: int, neutral: bool) -> float:
    """Points moved from the visitor to the home team, with FiveThirtyEight's margin multiplier."""
    gap = home - away + (0.0 if neutral else ELO_HOME)
    winner_gap = gap if margin > 0 else -gap
    multiplier = (abs(margin) + 3) ** 0.8 / (7.5 + 0.006 * winner_gap)
    return ELO_K * multiplier * (float(margin > 0) - 1 / (1 + 10 ** (-gap / 400)))


def features(games: Sequence[Game]) -> np.ndarray:
    """One row per game in the order of ``games``, which must be sorted by date. Rows without a line hold nan."""
    if any(a.day > b.day for a, b in zip(games, games[1:], strict=False)):
        raise ValueError("Games must be in date order")
    rating: dict[str, float] = defaultdict(lambda: ELO_START)
    season_of: dict[str, int] = {}
    played: dict[tuple[int, str], list] = defaultdict(list)
    position: dict[tuple[int, str], tuple] = {}
    form: dict[tuple[int, str], list[float]] = defaultdict(list)
    regular: dict[tuple[int, str], int] = defaultdict(int)
    out = np.full((len(games), len(FEATURES)), np.nan)
    for day, group in groupby(range(len(games)), key=lambda i: games[i].day):
        today = list(group)
        for i in today:
            game = games[i]
            season, here = game.season, venue(game.home, game.season)
            sides = []
            for team in (game.home, game.away):
                key = (season, team)
                if season_of.get(team, season) != season:
                    rating[team] = ELO_KEPT * rating[team] + (1 - ELO_KEPT) * ELO_START
                season_of[team] = season
                dates = played[key]
                gap = (day - dates[-1]).days if dates else REST_CAP
                last = position.get(key, venue(team, season))
                sides.append((min(gap, REST_CAP), float(gap == 1), sum((day - d).days <= 7 for d in dates[-7:]),
                              0.0 if game.neutral else distance(last, here),
                              0.0 if game.neutral else zone_gap(last, here, day), sum(form[key][-FORM_GAMES:]) / FORM_GAMES))
            if game.line is None:
                continue
            home, away = sides
            line = game.line
            elo = (rating[game.home] - rating[game.away] + (0.0 if game.neutral else ELO_HOME)) / ELO_PER_POINT
            high = game.home in ALTITUDE and game.away not in ALTITUDE and not game.neutral
            phase = (regular[(season, game.home)] + regular[(season, game.away)]) / 2 / 82
            pairs = [value for pair in zip(home[:5], away[:5], strict=True) for value in pair]
            out[i] = (*pairs, float(high), line, abs(line), 0.5 * (np.sign(line) + 1), phase, elo - line, home[5], away[5])
        for i in today:
            game = games[i]
            moved = elo_update(rating[game.home], rating[game.away], game.margin, game.neutral)
            rating[game.home] += moved
            rating[game.away] -= moved
            for team, sign in ((game.home, 1), (game.away, -1)):
                key = (game.season, team)
                played[key].append(day)
                regular[key] += game.regular
                position[key] = venue(team if game.neutral else game.home, game.season)
                if game.line is not None:
                    form[key].append(sign * (game.margin - game.line))
    return out


# --- Corrections -----------------------------------------------------------------------------------------------


def ridge_forecasts(x: np.ndarray, y: np.ndarray, new: np.ndarray) -> dict[float, np.ndarray]:
    """Ridge without a free constant: the constant is penalised too, so a strong penalty returns the line."""
    centre, spread = x.mean(axis=0), x.std(axis=0)
    spread = np.where(spread > 0, spread, 1.0)
    a, b = (np.column_stack([np.ones(len(part)), (part - centre) / spread]) for part in (x, new))
    return {penalty: b @ np.linalg.solve(a.T @ a + penalty * np.eye(a.shape[1]), a.T @ y) for penalty in RIDGE}


def boosting_forecasts(x: np.ndarray, y: np.ndarray, new: np.ndarray, depth: int) -> dict[tuple, np.ndarray]:
    """Small trees that start at a correction of 0, read at each number of trees of the grid."""
    from sklearn.ensemble import GradientBoostingRegressor

    model = GradientBoostingRegressor(init="zero", learning_rate=0.03, subsample=0.5, min_samples_leaf=200,
                                      max_depth=depth, n_estimators=max(TREES), random_state=SEED).fit(x, y)
    return {(depth, i + 1): value for i, value in enumerate(model.staged_predict(new)) if i + 1 in TREES}


_SHARED: dict[str, tuple] = {}


def _start(*shared) -> None:
    from threadpoolctl import threadpool_limits

    threadpool_limits(limits=1)
    _SHARED["values"] = shared


def _job(variant: str, season: int, depth: int | None) -> dict:
    x, y, seasons = _SHARED["values"]
    fit, new = (seasons >= FIRST_FIT) & (seasons < season), seasons == season
    return ridge_forecasts(x[fit], y[fit], x[new]) if variant == A1 else boosting_forecasts(x[fit], y[fit], x[new], depth)


def walk_forward(x: np.ndarray, y: np.ndarray, seasons: np.ndarray, wanted: Mapping[str, Sequence[int]],
                 workers: int = 1) -> dict[tuple, np.ndarray]:
    """Forecasts of every setting for the wanted seasons, each fitted on 2008-09 to the season before."""
    jobs = [(variant, season, depth) for variant, own in wanted.items() for season in own
            for depth in ((None,) if variant == A1 else DEPTHS)]
    found: dict[tuple, np.ndarray] = {}
    if workers == 1:
        _start(x, y, seasons)
        results = [_job(*job) for job in jobs]
    else:
        with ProcessPoolExecutor(workers, initializer=_start, initargs=(x, y, seasons)) as pool:
            results = [future.result() for future in [pool.submit(_job, *job) for job in jobs]]
    for (variant, season, _), result in zip(jobs, results, strict=True):
        found |= {(variant, setting, season): value for setting, value in result.items()}
    return found


def corrections(variant: str, forecasts: Mapping[tuple, np.ndarray], y: np.ndarray, seasons: np.ndarray,
                scored: Sequence[int]) -> tuple[dict[int, np.ndarray], dict[int, np.ndarray], list[dict]]:
    """Per scored season: the correction with the setting chosen on earlier seasons, and that setting's earlier errors."""
    chosen, errors, choices = {}, {}, []
    for season in scored:
        earlier = range(FIRST_FORECAST, season)
        actual = np.concatenate([y[seasons == j] for j in earlier])
        value = {s: np.concatenate([forecasts[(variant, s, j)] for j in earlier]) for s in VARIANTS[variant]}
        loss = {s: float(np.mean((actual - v) ** 2)) for s, v in value.items()}
        best = min(loss, key=loss.get)  # the first of equal settings, and simpler settings come first
        chosen[season], errors[season] = forecasts[(variant, best, season)], actual - value[best]
        choices.append({"variant": variant, "season": season, "setting": str(best), "mean_squared_error": loss[best],
                        "line_only": float(np.mean(actual ** 2)), "earlier_games": len(actual)})
    return chosen, errors, choices


def cover_chance(shift: np.ndarray, errors: np.ndarray) -> np.ndarray:
    """Chance that ``shift`` plus an earlier error is above 0, for games without a push.

    Errors enter with both signs, so a shift of 0 gives 0.5, and each covers +-0.5 because scores are whole numbers.
    """
    values, counts = np.unique(np.concatenate([errors, -np.asarray(errors)]), return_counts=True)
    shift = np.asarray(shift, dtype=float)
    out = np.empty(len(shift))
    for start in range(0, len(shift), 500):
        part = shift[start:start + 500, None]
        out[start:start + 500] = np.clip(part + values + 0.5, 0, 1) @ counts / counts.sum()
    return out
