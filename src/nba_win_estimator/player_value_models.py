"""Stage 22, Part A: the value of a player, from earlier games only (docs/PLAYER_VALUE_PROTOCOL.md, A1).

Every value matrix has one row per date and one column per player: the value on the morning of that date, in points per
100 possessions against a league-average player.
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from itertools import groupby

import numpy as np
from scipy.linalg import cho_factor, cho_solve

from .availability_study import IMPACT_GAMES, SHRINK_MINUTES
from .player_value_data import RATES, Data, Fixture, Walk

REPLACEMENT_MINUTES = 500.0
FIRST_WEIGHT_DAY = date(2019, 1, 1)
HOME_PENALTY = 1e-6


def by_date(data: Data) -> Iterator[tuple[int, list[Fixture]]]:
    for number, group in groupby(data.fixtures, key=lambda f: f.number):
        yield number, list(group)


def decay(earlier: date, later: date, half_life: float) -> float:
    return 2.0 ** (-(later - earlier).days / half_life)


def court_possessions(fixture: Fixture, minutes: np.ndarray) -> np.ndarray:
    """Possessions of a player: his minutes times the pace of the game per minute."""
    return minutes * fixture.pace / 48.0


# --- Reference: Game Score of Stage 8a -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Reference:
    impact: np.ndarray  # Game Score per minute, shrunk: the i of Stage 8a
    mean: np.ndarray  # league mean behind it, per date

    @property
    def value(self) -> np.ndarray:
        return (self.impact - self.mean[:, None]) * 48.0


def reference_values(data: Data) -> Reference:
    n = len(data.athletes)
    score, minutes = np.zeros(n), np.zeros(n)
    past: list[deque] = [deque() for _ in range(n)]
    totals: dict[int, list[float]] = defaultdict(lambda: [0.0, 0.0])
    impact, means = np.zeros((len(data.dates), n)), np.zeros(len(data.dates))
    season = None
    for number, today in by_date(data):
        if today[0].season != season:
            season = today[0].season
            for i, games in enumerate(past):  # Only this season and the one before.
                while games and games[0][0] < season - 1:
                    _, s, m = games.popleft()
                    score[i] -= s
                    minutes[i] -= m
        basis = totals.get(season - 1) or totals[season]
        means[number] = basis[0] / basis[1] if basis[1] else 0.0
        impact[number] = (score + SHRINK_MINUTES * means[number]) / (minutes + SHRINK_MINUTES)
        for fixture in today:
            for box in fixture.boxes.values():
                for i, s, m in zip(box.players, box.scores, box.minutes, strict=True):
                    if not np.isfinite(s):
                        continue
                    totals[season][0] += s
                    totals[season][1] += m
                    past[i].append((season, s, m))
                    score[i] += s
                    minutes[i] += m
                    if len(past[i]) > IMPACT_GAMES:
                        _, old, less = past[i].popleft()
                        score[i] -= old
                        minutes[i] -= less
    return Reference(impact, means)


# --- Box value -------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RateHistory:
    """Weighted counts and possessions of every player on the morning of every date."""

    counts: np.ndarray  # (date, player, rate)
    possessions: np.ndarray  # (date, player)


def rate_history(data: Data, half_life: float, last: int | None = None) -> RateHistory:
    last = len(data.dates) if last is None else last
    n = len(data.athletes)
    counts, possessions = np.zeros((n, len(RATES))), np.zeros(n)
    history = RateHistory(np.zeros((last, n, len(RATES)), dtype=np.float32), np.zeros((last, n), dtype=np.float32))
    before = None
    for number, today in by_date(data):
        if number >= last:
            break
        day = data.dates[number]
        if before is not None:
            factor = decay(before, day, half_life)
            counts *= factor
            possessions *= factor
        before = day
        history.counts[number], history.possessions[number] = counts, possessions
        for fixture in today:
            for box in fixture.boxes.values():
                counts[box.players] += box.stats
                possessions[box.players] += court_possessions(fixture, box.minutes)
    return history


def replacement_rates(data: Data) -> dict[int, np.ndarray]:
    """By season: the rates per 100 possessions of players under 500 minutes in the season before."""
    counts: dict[int, np.ndarray] = defaultdict(lambda: np.zeros((len(data.athletes), len(RATES))))
    sums: dict[int, np.ndarray] = defaultdict(lambda: np.zeros((len(data.athletes), 2)))
    for fixture in data.fixtures:
        for box in fixture.boxes.values():
            counts[fixture.season][box.players] += box.stats
            sums[fixture.season][box.players, 0] += court_possessions(fixture, box.minutes)
            sums[fixture.season][box.players, 1] += box.minutes
    found = {}
    for season in counts:
        few = sums[season][:, 1] < REPLACEMENT_MINUTES
        found[season] = 100.0 * counts[season][few].sum(axis=0) / sums[season][few, 0].sum()
    first = min(found)
    return {first: found[first], **{season + 1: rates for season, rates in found.items()}}


def shrunk_rates(counts: np.ndarray, possessions: np.ndarray, replacement: np.ndarray, extra: float) -> np.ndarray:
    """Per 100 possessions with ``extra`` possessions of a replacement player added."""
    return (100.0 * counts + extra * replacement) / (possessions[..., None] + extra)


def league_rates(counts: np.ndarray, possessions: np.ndarray, replacement: np.ndarray) -> np.ndarray:
    total = float(possessions.sum(dtype=float))  # Also the same when later seasons add players without games.
    return 100.0 * counts.sum(axis=0, dtype=float) / total if total > 0 else replacement


@dataclass(frozen=True, slots=True)
class Lineups:
    """Player minutes over 48 of many team-games in one flat list, for sums of any value."""

    row: np.ndarray
    date: np.ndarray
    player: np.ndarray
    share: np.ndarray
    rows: int

    def total(self, values: np.ndarray) -> np.ndarray:
        """The sum of value times share of every team-game; ``values`` is (date, player) or (date, player, rate)."""
        found = values[self.date, self.player]
        if found.ndim == 1:
            return np.bincount(self.row, weights=found * self.share, minlength=self.rows)
        return np.stack([np.bincount(self.row, weights=found[:, s] * self.share, minlength=self.rows)
                         for s in range(found.shape[1])], axis=1)


def _flat(parts: Sequence[tuple[int, int, np.ndarray, np.ndarray]], rows: int) -> Lineups:
    parts = [p for p in parts if len(p[2])]
    if not parts:
        empty = np.zeros(0, dtype=int)
        return Lineups(empty, empty, empty, np.zeros(0), rows)
    return Lineups(np.concatenate([np.full(len(p), r) for r, _, p, _ in parts]),
                   np.concatenate([np.full(len(p), d) for _, d, p, _ in parts]),
                   np.concatenate([p for _, _, p, _ in parts]), np.concatenate([s for _, _, _, s in parts]), rows)


@dataclass(frozen=True, slots=True)
class Games:
    """Target games with both boxes. Every pair of columns is home and away."""

    ids: list[str]
    fixtures: list[Fixture]
    season: np.ndarray
    number: np.ndarray  # date index
    margin: np.ndarray
    total: np.ndarray
    per_100: np.ndarray  # home margin per 100 possessions
    pace: np.ndarray  # league pace of the morning over 100
    today: tuple[Lineups, ...]  # one per set, rows are 2 * game + side
    recent: Lineups
    has_recent: np.ndarray

    def strength(self, values: np.ndarray, information: int) -> np.ndarray:
        """Points per game above an average team, (game, side)."""
        return self.today[information].total(values).reshape(-1, 2) * self.pace[:, None]

    def change(self, values: np.ndarray, information: int) -> np.ndarray:
        """Strength today minus the mean strength behind the last ten games, at today's values."""
        before = self.recent.total(values).reshape(-1, 2) * self.pace[:, None]
        return np.where(self.has_recent, self.strength(values, information) - before, 0.0)


def games_of(walk: Walk, sets: int = 3) -> Games:
    both = sorted({g for g, s in walk.team_games if s == 0 and walk.team_games[(g, 0)].fixture.complete and (g, 1) in walk.team_games},
                  key=lambda g: (walk.team_games[(g, 0)].fixture.day, g))
    items = [walk.team_games[(g, s)] for g in both for s in (0, 1)]
    fixtures = [walk.team_games[(g, 0)].fixture for g in both]
    today = tuple(_flat([(r, t.fixture.number, t.pool[t.plays[k]], t.lineups[k][t.plays[k]])
                         for r, t in enumerate(items)], len(items)) for k in range(sets))
    recent = _flat([(r, t.fixture.number, box.players, box.share / len(t.recent))
                    for r, t in enumerate(items) for box in t.recent], len(items))
    number = np.asarray([f.number for f in fixtures])
    margin = np.asarray([f.margin for f in fixtures], dtype=float)
    return Games(both, fixtures, np.asarray([f.season for f in fixtures]), number, margin,
                 np.asarray([f.home_score + f.away_score for f in fixtures], dtype=float),
                 100.0 * margin / np.asarray([f.possessions for f in fixtures]), walk.pace[number] / 100.0, today, recent,
                 np.asarray([bool(t.recent) for t in items]).reshape(-1, 2))


@dataclass(frozen=True, slots=True)
class BoxSettings:
    half_life: float
    minutes: float
    penalty: float


def ridge(x: np.ndarray, y: np.ndarray, penalty: float) -> np.ndarray:
    """Coefficients on the original scale; predictors standardised, the intercept free, the penalty times the games."""
    centre, spread = x.mean(axis=0), x.std(axis=0)
    spread = np.where(spread > 0, spread, 1.0)
    z = (x - centre) / spread
    beta = np.linalg.solve(z.T @ z + penalty * len(y) * np.eye(x.shape[1]), z.T @ (y - y.mean()))
    return beta / spread


@dataclass(frozen=True, slots=True)
class BoxModel:
    settings: BoxSettings
    weights: dict[int, np.ndarray]  # by season, fitted on earlier seasons
    values: np.ndarray  # NaN before the first fit


def rates_matrix(data: Data, history: RateHistory, replacement: Mapping[int, np.ndarray], minutes: float,
                 pace: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Shrunk rates (date, player, rate) and the league rates (date, rate)."""
    dates, seasons = history.counts.shape[0], data.seasons
    rates = np.zeros_like(history.counts)
    league = np.zeros((dates, len(RATES)))
    for d in range(dates):
        rho = replacement[int(seasons[d])]
        rates[d] = shrunk_rates(history.counts[d], history.possessions[d], rho, minutes * pace[d] / 48.0)
        league[d] = league_rates(history.counts[d], history.possessions[d], rho)
    return rates, league


def box_model(data: Data, games: Games, rates: np.ndarray, league: np.ndarray, settings: BoxSettings,
              sums: np.ndarray | None = None) -> BoxModel:
    """``sums``: team sums of the rates on the morning of each game, when already computed."""
    dates = rates.shape[0]
    if sums is None:
        sums = games.today[0].total(rates).reshape(-1, 2, len(RATES))
    x = sums[:, 0] - sums[:, 1]
    late = np.asarray([f.day >= FIRST_WEIGHT_DAY for f in games.fixtures])
    seasons = data.seasons[:dates]
    values, weights = np.full(rates.shape[:2], np.nan), {}
    for season in sorted(set(seasons.tolist()))[1:]:
        fit = late & (games.season < season)
        if not fit.any():
            continue
        weights[season] = ridge(x[fit], games.per_100[fit], settings.penalty)
        for d in np.flatnonzero(seasons == season):
            values[d] = (rates[d] - league[d]) @ weights[season]
    return BoxModel(settings, weights, values)


# --- Plus-minus value ------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PlusMinusSettings:
    half_life: float
    penalty: float


class NormalEquations:
    """Weighted cross products of the games so far; the last column is home advantage."""

    def __init__(self, players: int) -> None:
        self.n = players
        self.a = np.zeros((players + 1, players + 1))
        self.c = np.zeros(players + 1)

    def age(self, factor: float) -> None:
        self.a *= factor
        self.c *= factor

    def add(self, fixture: Fixture) -> None:
        if not fixture.complete:
            return
        home, away = fixture.boxes[fixture.home], fixture.boxes[fixture.away]
        index = np.concatenate([home.players, away.players, [self.n]])
        x = np.concatenate([home.minutes / 48.0, -away.minutes / 48.0, [0.0 if fixture.neutral else 1.0]])
        self.a[np.ix_(index, index)] += np.outer(x, x)
        self.c[index] += x * (100.0 * fixture.margin / fixture.possessions)

    def solve(self, prior: np.ndarray, penalty: float) -> np.ndarray:
        """The prior plus the ridge deviation of every player with a game."""
        active = np.append(np.flatnonzero(np.diag(self.a)[:-1] > 0), self.n)
        values = prior.copy()
        if len(active) == 1:
            return values
        a = self.a[np.ix_(active, active)]
        start = np.append(prior[active[:-1]], 0.0)
        right = self.c[active] - a @ start
        a[np.diag_indices_from(a)] += np.append(np.full(len(active) - 1, penalty), HOME_PENALTY)
        values[active[:-1]] += cho_solve(cho_factor(a, lower=True, overwrite_a=True, check_finite=False), right,
                                         check_finite=False)[:-1]
        return values


def plus_minus_values(data: Data, prior: np.ndarray, settings: Sequence[PlusMinusSettings]) -> list[np.ndarray]:
    """One matrix per setting; all settings share the half-life."""
    half_life = settings[0].half_life
    if any(s.half_life != half_life for s in settings):
        raise ValueError("One half-life per call")
    dates = prior.shape[0]
    values = [np.full(prior.shape, np.nan) for _ in settings]
    equations, before = NormalEquations(len(data.athletes)), None
    for number, today in by_date(data):
        if number >= dates:
            break
        day = data.dates[number]
        if before is not None:
            equations.age(decay(before, day, half_life))
        before = day
        if np.isfinite(prior[number]).all():
            for out, s in zip(values, settings, strict=True):
                out[number] = equations.solve(prior[number], s.penalty)
        for fixture in today:
            equations.add(fixture)
    return values


# --- Values from a part of a season alone ----------------------------------------------------------------------


def isolated_values(data: Data, fixtures: Sequence[Fixture], day: date, box: BoxModel, plus: PlusMinusSettings,
                    replacement: np.ndarray, reference_mean: float) -> tuple[dict[str, np.ndarray], np.ndarray]:
    """The three values on ``day`` as if only these games had ever been played, and the minutes in them."""
    n, season = len(data.athletes), fixtures[0].season
    counts, possessions, minutes = np.zeros((n, len(RATES))), np.zeros(n), np.zeros(n)
    score, scored, played = np.zeros(n), np.zeros(n), np.zeros(n, dtype=int)
    equations = NormalEquations(n)
    for fixture in sorted(fixtures, key=lambda f: (f.day, f.game_id), reverse=True):
        weight = decay(fixture.day, day, box.settings.half_life)
        for b in fixture.boxes.values():
            counts[b.players] += weight * b.stats
            possessions[b.players] += weight * court_possessions(fixture, b.minutes)
            minutes[b.players] += b.minutes
            use = np.isfinite(b.scores) & (played[b.players] < IMPACT_GAMES)
            score[b.players[use]] += b.scores[use]
            scored[b.players[use]] += b.minutes[use]
            played[b.players[use]] += 1
    before = None
    for fixture in sorted(fixtures, key=lambda f: (f.day, f.game_id)):
        if before is not None:
            equations.age(decay(before, fixture.day, plus.half_life))
        before = fixture.day
        equations.add(fixture)
    equations.age(decay(before, day, plus.half_life))
    pace = float(np.mean([f.pace for f in fixtures if f.boxes]))
    rates = shrunk_rates(counts, possessions, replacement, box.settings.minutes * pace / 48.0)
    own = (rates - league_rates(counts, possessions, replacement)) @ box.weights[season]
    impact = (score + SHRINK_MINUTES * reference_mean) / (scored + SHRINK_MINUTES)
    return {"reference": (impact - reference_mean) * 48.0, "box": own,
            "plus-minus": equations.solve(own, plus.penalty)}, minutes
