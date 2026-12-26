"""Stage 5: does the gap between a team's starters and its bench explain first-quarter points? Research only.

The base forecast is B0, the league Q1 share times the season-ahead ensemble points. The gap of a team comes from its
last ten games before the date, with the starters of those games. The box of the target game never enters.
See docs/Q1_STARTERS_PROTOCOL.md.
"""

from __future__ import annotations

import argparse
import json
import sys
from bisect import bisect_left
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from .market_history_metrics import SEED, block_bootstrap, blocks, interval
from .q1_data import TeamPlayers
from .q1_features import shrink
from .v40_experiment import BOOTSTRAP_TRIALS

FIRST_FIT = 2021
DEVELOPMENT = (2023, 2024, 2025)
HOLDOUT = 2026
SCORED = (*DEVELOPMENT, HOLDOUT)
SEASONS = tuple(range(FIRST_FIT, HOLDOUT + 1))
WINDOW = 10
PRIOR_GAMES = 5
PER_MINUTES = 36
COVERAGE_MIN = 0.95
POINTS, PLUS_MINUS = "points", "plus-minus"
VARIANTS = (POINTS, PLUS_MINUS)
TEAM, TOTAL = "team Q1 points", "Q1 total"
SEASONS_NEEDED = 2
SUSPICIOUS = -0.05
EFFECTS = tuple(round(0.1 * step, 1) for step in range(11))
SIMULATIONS = 500
POWER = 0.8


def period_label(season: int) -> str:
    return f"{season - 1}-{str(season)[-2:]}" + (" (reused holdout)" if season == HOLDOUT else "")


# --- The gap ---------------------------------------------------------------------------------------------------


def unit_sums(box: TeamPlayers, values: Mapping[str, float | None]) -> np.ndarray | None:
    """Starters' value and minutes, then the bench's; None when a player with minutes has no value."""
    sums = np.zeros(4)
    for line in box.lines:
        if not line.played:
            continue
        value = values.get(line.athlete_id)
        if value is None:
            return None
        sums[0 if line.starter else 2] += value
        sums[1 if line.starter else 3] += line.minutes
    return sums


def raw_gap(sums: np.ndarray) -> np.ndarray:
    """Starters minus bench per 36 minutes; NaN without minutes of one of them."""
    sums = np.asarray(sums, dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        gap = PER_MINUTES * (sums[..., 0] / sums[..., 1] - sums[..., 2] / sums[..., 3])
    return np.where((sums[..., 1] > 0) & (sums[..., 3] > 0), gap, np.nan)


class GapIndex:
    """Starter and bench sums of every valid box, for queries on dates strictly before a game."""

    def __init__(self, boxes: Iterable[TeamPlayers], values: Callable[[TeamPlayers], Mapping[str, float | None]]):
        games: dict[str, list[tuple[date, int, np.ndarray | None]]] = defaultdict(list)
        league: dict[int, np.ndarray] = defaultdict(lambda: np.zeros(4))
        self.sums: dict[tuple[str, str], np.ndarray | None] = {}
        for box in sorted(boxes, key=lambda item: (item.game_date, item.game_id, item.team_id)):
            sums = unit_sums(box, values(box))
            self.sums[(box.game_id, box.team_id)] = sums
            games[box.team_id].append((box.game_date, box.season_end_year, sums))
            if sums is not None:
                league[box.season_end_year] = league[box.season_end_year] + sums
        self.games = dict(games)
        self.dates = {team: [day for day, _, _ in items] for team, items in games.items()}
        self.league = {season: float(raw_gap(sums)) for season, sums in league.items()}

    def window(self, team: str, season: int, before: date) -> list[np.ndarray]:
        """The usable sums among the team's last ten boxes of the season before the date."""
        stop = bisect_left(self.dates.get(team, []), before)
        last = [sums for _, year, sums in self.games.get(team, [])[max(0, stop - WINDOW):stop] if year == season]
        return [sums for sums in last if sums is not None]

    def gap(self, team: str, season: int, before: date) -> float:
        """The raw gap of the window, shrunk toward the league gap of the season before."""
        found = self.window(team, season, before)
        raw = float(raw_gap(np.sum(found, axis=0))) if found else np.nan
        count = len(found) if np.isfinite(raw) else 0
        return shrink(count * raw if count else 0.0, count, PRIOR_GAMES, self.league[season - 1])


# --- Games of one season ---------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Frame:
    """The games of one season; two columns are always home and away."""

    season: int
    ids: list[str]
    dates: list[date]
    teams: list[tuple[str, str]]
    y: np.ndarray
    b0: np.ndarray
    gaps: dict[str, np.ndarray]
    missing: np.ndarray

    @property
    def residual(self) -> np.ndarray:
        return self.y - self.b0


def design(gaps: np.ndarray) -> np.ndarray:
    """Two rows per game, the home team's and then the away team's: 1, own gap, opponent's gap."""
    own, other = gaps.reshape(-1), gaps[:, ::-1].reshape(-1)
    return np.column_stack([np.ones(len(own)), own, other])


def earlier(frames: Mapping[int, Frame], season: int) -> list[Frame]:
    """The fit games of a season: every earlier season from 2020-21 on."""
    found = [frames[j] for j in sorted(frames) if j < season]
    if not found:
        raise ValueError(f"No earlier season to fit {season}")
    return found


def least_squares(x: np.ndarray, residual: np.ndarray) -> np.ndarray:
    return np.linalg.lstsq(x, residual, rcond=None)[0]


@dataclass(frozen=True, slots=True)
class Fit:
    constant: float  # a0 of the reference
    coefficients: np.ndarray  # a, b1, b2

    def shift(self, gaps: np.ndarray) -> np.ndarray:
        return (design(gaps) @ self.coefficients).reshape(-1, 2)


def fit(frames: Sequence[Frame], variant: str) -> Fit:
    x = np.concatenate([design(frame.gaps[variant]) for frame in frames])
    residual = np.concatenate([frame.residual.reshape(-1) for frame in frames])
    return Fit(float(residual.mean()), least_squares(x, residual))


def game_errors(residual: np.ndarray, shift, target: str) -> np.ndarray:
    """Absolute error per game: the mean over the two teams, or that of the total."""
    left = residual - shift
    return np.abs(left).mean(axis=1) if target == TEAM else np.abs(left.sum(axis=1))


@dataclass(frozen=True, slots=True)
class Scored:
    season: int
    dates: list[date]
    missing: np.ndarray
    errors: dict[str, dict[str, np.ndarray]]  # target -> "b0", "reference" or variant -> per game


def score(frames: Mapping[int, Frame], season: int) -> tuple[Scored, dict[str, Fit]]:
    frame = frames[season]
    fits = {variant: fit(earlier(frames, season), variant) for variant in VARIANTS}
    errors = {}
    for target in (TEAM, TOTAL):
        errors[target] = {"b0": game_errors(frame.residual, 0.0, target),
                          "reference": game_errors(frame.residual, fits[POINTS].constant, target),
                          **{v: game_errors(frame.residual, fits[v].shift(frame.gaps[v]), target) for v in VARIANTS}}
    return Scored(season, frame.dates, frame.missing, errors), fits


# --- Comparison and rule ---------------------------------------------------------------------------------------


def comparison_rows(scored: Sequence[Scored], period: str, role: str) -> list[dict]:
    from .recalibration_study import paired

    dates = np.asarray([day for value in scored for day in value.dates], dtype=object)
    missing = np.concatenate([value.missing for value in scored])
    groups = {"all games": np.ones(len(dates), dtype=bool), "core player missing": missing,
              "no core player missing": ~missing}
    rows = []
    for variant in VARIANTS:
        for target in (TEAM, TOTAL):
            found = {name: np.concatenate([value.errors[target][name] for value in scored])
                     for name in ("b0", "reference", variant)}
            for group, mask in groups.items():
                if not mask.any() or (group != "all games" and target == TOTAL):
                    continue
                rows.append({"period": period, "role": role, "variant": variant, "target": target, "group": group,
                             "games": int(mask.sum()), "b0_mae": float(found["b0"][mask].mean()),
                             "reference_mae": float(found["reference"][mask].mean()),
                             "model_mae": float(found[variant][mask].mean()),
                             **paired(list(dates[mask]), found[variant][mask], found["reference"][mask])})
    return rows


def passes(upper: float | None, seasons: Sequence[float]) -> bool:
    """The rule: the interval of the pooled difference below 0, and a gain in at least two seasons."""
    return upper is not None and upper < 0 and sum(value < 0 for value in seasons) >= SEASONS_NEEDED


def decide(rows: Sequence[Mapping]) -> dict:
    def primary(period: str) -> Mapping:
        found = [row for row in rows if (row["period"], row["variant"], row["target"], row["group"])
                 == (period, POINTS, TEAM, "all games")]
        if len(found) != 1:
            raise ValueError(f"Expected one primary row for {period}")
        return found[0]

    pooled = primary("development pooled")
    seasons = {period_label(s): primary(period_label(s))["difference"] for s in DEVELOPMENT}
    go = passes(None if pooled["ci"] is None else pooled["ci"][1], list(seasons.values()))
    return {"difference": pooled["difference"], "ci": pooled["ci"], "seasons": seasons, "go_on": go,
            "suspicious": pooled["difference"] < SUSPICIOUS,
            "reading": "the gap improves the Q1 forecast: go on" if go else "the rule is not met: close the topic"}


# --- Size of the effect ----------------------------------------------------------------------------------------


def effect_rows(frames: Mapping[int, Frame]) -> list[dict]:
    """b1 and b2 on all development games, in points per standard deviation of the gap."""
    chosen = [frames[s] for s in DEVELOPMENT]
    dates = [day for frame in chosen for day in frame.dates]
    residual = np.concatenate([frame.residual for frame in chosen])
    rows = []
    for variant in VARIANTS:
        gaps = np.concatenate([frame.gaps[variant] for frame in chosen])
        spread = float(gaps.std())

        def coefficient(index: np.ndarray, position: int, gaps=gaps) -> float:
            return float(least_squares(design(gaps[index]), residual[index].reshape(-1))[position])

        everything = np.arange(len(gaps))
        for position, name in ((1, "own gap"), (2, "opponent gap")):
            value = coefficient(everything, position)
            ci = interval(block_bootstrap(dates, lambda index, p=position: coefficient(index, p)))
            rows.append({"variant": variant, "gap": name, "games": len(gaps), "gap_mean": float(gaps.mean()),
                         "gap_sd": spread, "coefficient": value, "coefficient_ci": ci, "points_per_sd": value * spread,
                         "points_per_sd_ci": None if ci is None else [bound * spread for bound in ci]})
    return rows


class BlockMean:
    """The upper and lower 95% limits of ``paired_interval`` for many difference vectors on the same dates."""

    def __init__(self, dates: Sequence[date]) -> None:
        self.groups = blocks(dates)
        self.label = np.empty(len(dates), dtype=int)
        for number, members in enumerate(self.groups):
            self.label[members] = number
        size = len(self.groups)
        draws = np.random.default_rng(SEED).integers(size, size=(BOOTSTRAP_TRIALS, size))
        self.weights = np.stack([np.bincount(draw, minlength=size) for draw in draws]).astype(float)
        self.counts = self.weights @ np.asarray([len(members) for members in self.groups], dtype=float)

    def interval(self, delta: np.ndarray) -> list[float]:
        totals = np.bincount(self.label, weights=delta, minlength=len(self.groups))
        return np.quantile(self.weights @ totals / self.counts, [0.025, 0.975]).tolist()


def detectable(frames: Mapping[int, Frame], effects: Sequence[float] = EFFECTS,
               simulations: int = SIMULATIONS) -> list[dict]:
    """How often the rule passes when d points per standard deviation of the own gap are planted."""
    used = {s: frame for s, frame in frames.items() if s <= max(DEVELOPMENT)}
    gaps = {s: frame.gaps[POINTS] for s, frame in used.items()}
    pooled = np.concatenate([gaps[s] for s in DEVELOPMENT])
    centre, spread = pooled.mean(), pooled.std()
    boot = BlockMean([day for s in DEVELOPMENT for day in used[s].dates])
    past = {s: [j for j in sorted(used) if j < s] for s in DEVELOPMENT}
    solve = {s: np.linalg.pinv(np.concatenate([design(gaps[j]) for j in past[s]])) for s in DEVELOPMENT}
    passed, gains = np.zeros(len(effects)), np.zeros(len(effects))
    rng = np.random.default_rng(SEED)
    for _ in range(simulations):
        shuffled = {s: frame.residual[rng.permutation(len(frame.ids))] for s, frame in used.items()}
        for number, effect in enumerate(effects):
            planted = {s: value + effect * (gaps[s] - centre) / spread for s, value in shuffled.items()}
            deltas = []
            for s in DEVELOPMENT:
                before = np.concatenate([planted[j].reshape(-1) for j in past[s]])
                found = Fit(float(before.mean()), solve[s] @ before)
                deltas.append(game_errors(planted[s], found.shift(gaps[s]), TEAM)
                              - game_errors(planted[s], found.constant, TEAM))
            delta = np.concatenate(deltas)
            passed[number] += passes(boot.interval(delta)[1], [float(value.mean()) for value in deltas])
            gains[number] += delta.mean()
    return [{"points_per_sd": effect, "simulations": simulations, "pass_rate": passed[number] / simulations,
             "mean_mae_difference": gains[number] / simulations} for number, effect in enumerate(effects)]


def smallest_detectable(rows: Sequence[Mapping]) -> float | None:
    return next((row["points_per_sd"] for row in rows if row["pass_rate"] >= POWER), None)


# --- Test 1: stability -----------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Halves:
    """One item per team and game: its team-season, whether its number is odd, and the sums behind the statistic."""

    dates: list[date]
    unit: np.ndarray
    odd: np.ndarray
    sums: np.ndarray  # four columns for a gap, value and count for a mean
    teams: list[tuple[int, str]]  # season and team of every unit

    def correlation(self, index: np.ndarray, units: np.ndarray | None = None) -> float | None:
        """Pearson correlation of the odd and even values after subtracting each season's mean."""
        cell = self.unit[index] * 2 + self.odd[index]
        sums = np.stack([np.bincount(cell, weights=column[index], minlength=2 * len(self.teams))
                         for column in self.sums.T], axis=1)
        if sums.shape[1] == 4:
            values = raw_gap(sums)
        else:
            values = np.divide(sums[:, 0], sums[:, 1], out=np.full(len(sums), np.nan), where=sums[:, 1] > 0)
        pairs = values.reshape(-1, 2)
        seasons = np.asarray([season for season, _ in self.teams])
        if units is not None:
            pairs, seasons = pairs[units], seasons[units]
        keep = np.isfinite(pairs).all(axis=1)
        pairs, seasons = pairs[keep], seasons[keep]
        for season in np.unique(seasons):
            pairs[seasons == season] -= pairs[seasons == season].mean(axis=0)
        if len(pairs) < 3 or (pairs.std(axis=0) <= 1e-12).any():
            return None
        return float(np.corrcoef(pairs.T)[0, 1])


def halves(frames: Sequence[Frame], pick: Callable[[Frame, int, int], np.ndarray | None]) -> Halves:
    """``pick(frame, game, side)`` gives the sums of one team-game, or None when it does not count."""
    items: dict[tuple[int, str], list[tuple[date, np.ndarray]]] = defaultdict(list)
    for frame in frames:
        for game, pair in enumerate(frame.teams):
            for side, team in enumerate(pair):
                sums = pick(frame, game, side)
                if sums is not None:
                    items[(frame.season, team)].append((frame.dates[game], sums))
    teams = sorted(items)
    dates, unit, odd, sums = [], [], [], []
    for number, key in enumerate(teams):
        for position, (day, value) in enumerate(sorted(items[key], key=lambda item: item[0]), start=1):
            dates.append(day)
            unit.append(number)
            odd.append(position % 2)
            sums.append(value)
    return Halves(dates, np.asarray(unit), np.asarray(odd), np.asarray(sums, dtype=float), teams)


def stability_row(name: str, data: Halves) -> dict:
    everything = np.arange(len(data.dates))
    members = defaultdict(list)
    for number, (_, team) in enumerate(data.teams):
        members[team].append(number)
    names = sorted(members)
    draws = np.random.default_rng(SEED).integers(len(names), size=(BOOTSTRAP_TRIALS, len(names)))
    by_team = [data.correlation(everything, np.concatenate([members[names[i]] for i in draw])) for draw in draws]
    return {"measure": name, "team_seasons": len(data.teams), "team_games": len(data.dates),
            "correlation": data.correlation(everything),
            "ci_calendar_blocks": interval(block_bootstrap(data.dates, data.correlation)),
            "ci_teams": interval(np.asarray([np.nan if value is None else value for value in by_team]))}


def stability(frames: Mapping[int, Frame], indexes: Mapping[str, GapIndex]) -> list[dict]:
    chosen = [frames[s] for s in DEVELOPMENT]

    def gap(variant: str):
        return lambda frame, game, side: indexes[variant].sums.get((frame.ids[game], frame.teams[game][side]))

    def mean(offset: int):
        return lambda frame, game, side: np.asarray([frame.residual[game, (side + offset) % 2], 1.0])

    return [stability_row("starter-bench gap, points", halves(chosen, gap(POINTS))),
            stability_row("starter-bench gap, plus-minus", halves(chosen, gap(PLUS_MINUS))),
            stability_row("own Q1 points minus B0", halves(chosen, mean(0))),
            stability_row("opponents' Q1 points minus B0", halves(chosen, mean(1)))]


# --- Inputs ----------------------------------------------------------------------------------------------------


def parse_plus_minus(value) -> int | None:
    """The source stores signed text such as "+7"."""
    try:
        return int(str(value).strip())
    except ValueError:
        return None


def read_plus_minus(data_dir: Path, boxes: Mapping[tuple[str, str], TeamPlayers]) -> dict[tuple[str, str], dict]:
    """Plus-minus per (game ID, team) and athlete, from the snapshots behind the validated boxes."""
    import duckdb

    from .q1_data import (
        _player_asset,
        _player_root,
        _read_player_manifest,
        _row_team,
        _snapshot_path,
    )

    root = _player_root(data_dir)
    columns = ("game_date", "team_id", "team_abbreviation", "athlete_id", "plus_minus")
    settings = {"autoinstall_known_extensions": "false", "autoload_known_extensions": "false", "threads": "1"}
    ids = {(box.game_date.isoformat(), box.team_id): key for key, box in boxes.items()}
    found: dict[tuple[str, str], dict] = defaultdict(dict)
    for season in sorted({box.season_end_year for box in boxes.values()}):
        manifest = _read_player_manifest(root, season)
        path = _snapshot_path(root, manifest["asset"]["sha256"], _player_asset(season))
        with duckdb.connect(":memory:", config=settings) as connection:
            raw = connection.execute(f"SELECT {', '.join(columns)} FROM read_parquet(?)", [str(path)]).fetchall()
        for values in raw:
            row = dict(zip(columns, values, strict=True))
            try:
                key = ids.get((str(row["game_date"])[:10], _row_team(row)))
            except ValueError:
                continue
            if key is not None and row["athlete_id"] is not None:
                found[key][str(row["athlete_id"])] = parse_plus_minus(row["plus_minus"])
    return dict(found)


def coverage_rows(history: Sequence, boxes: Mapping, labels: Mapping, plus: GapIndex,
                  plus_minus: Mapping[tuple[str, str], Mapping]) -> list[dict]:
    """Regular-season games at a home venue: valid boxes, usable plus-minus and Q1 labels per season."""
    rows = []
    for season in range(FIRST_FIT - 1, HOLDOUT + 1):
        games = [g for g in history if g.season_end_year == season and g.stage == "regular" and not g.neutral_site]
        keys = [(g, team, sign) for g in games for team, sign in ((g.home_team_id, 1), (g.away_team_id, -1))]
        valid = [(g, team, sign) for g, team, sign in keys if (g.game_id, team) in boxes]
        usable = [(g, team, sign) for g, team, sign in valid if plus.sums[(g.game_id, team)] is not None]
        # The plus-minus of a team's players adds up to five times its margin.
        agree = [sum(plus_minus[(g.game_id, team)][line.athlete_id] for line in boxes[(g.game_id, team)].lines
                     if line.played) == 5 * sign * (g.home_score - g.away_score) for g, team, sign in usable]
        box_share, label_share = len(valid) / len(keys), sum(g.game_id in labels for g in games) / len(games)
        rows.append({"season": period_label(season), "games": len(games), "valid_box_share": box_share,
                     "plus_minus_share": len(usable) / len(keys), "plus_minus_adds_up_share": float(np.mean(agree)),
                     "q1_label_share": label_share, "usable": min(box_share, label_share) >= COVERAGE_MIN,
                     "league_gap_points": None, "league_gap_plus_minus": plus.league.get(season)})
    return rows


def build_frame(value, rows: Mapping[str, object], labels: Mapping[str, object], indexes: Mapping[str, GapIndex],
                missing: Callable[[object], bool]) -> Frame:
    """The cohort of one season: a complete G_k, a league share from earlier dates and a verified Q1 label."""
    keep = [i for i, game_id in enumerate(value.game_ids) if value.available[i] and game_id in labels
            and rows[game_id].features["league_q1_share"] is not None]
    ids = [value.game_ids[i] for i in keep]
    games = [rows[i].game for i in ids]
    if any(game.stage != "regular" or game.neutral_site for game in games):
        raise ValueError("The cohort holds only regular-season games at a home venue")
    share = np.asarray([rows[i].features["league_q1_share"] for i in ids])
    gaps = {name: np.asarray([[index.gap(team, value.season, game.game_date)
                               for team in (game.home_team_id, game.away_team_id)] for game in games])
            for name, index in indexes.items()}
    return Frame(value.season, ids, [game.game_date for game in games],
                 [(game.home_team_id, game.away_team_id) for game in games],
                 np.asarray([(labels[i].home_q1, labels[i].away_q1) for i in ids], dtype=float),
                 value.points["ensemble"][keep] * share[:, None], gaps, np.asarray([missing(game) for game in games]))


@dataclass(frozen=True, slots=True)
class Loaded:
    frames: dict[int, Frame]
    indexes: dict[str, GapIndex]
    coverage: list[dict]
    checks: dict


def load(data_dir: Path, stage10: Path) -> Loaded:
    from .daily_forecast import load_closed_history
    from .game_uncertainty_study import core_missing, stored_forecasts
    from .model_registry import load_ensemble_version
    from .q1_absence import CoreIndex
    from .q1_data import load_player_boxes, q1_labels
    from .q1_features import build_q1_rows
    from .recalibration_forecasts import FIXED_VERSION
    from .v40_data import load_advanced
    from .v40_features import build_matrix

    history = sorted(load_closed_history(data_dir, offline=True).games, key=lambda x: (x.game_date, x.game_id))
    if max(game.season_end_year for game in history) != HOLDOUT:
        raise ValueError("The history must end with 2025-26")
    ensemble = load_ensemble_version(data_dir, FIXED_VERSION)
    g, checks = stored_forecasts(data_dir, stage10, history, ensemble)
    advanced = load_advanced(data_dir, history, recorded=ensemble.metadata["provenance"]["team_boxscores"])
    labels, _ = q1_labels(data_dir, history, advanced)
    boxes, _ = load_player_boxes(data_dir, history, advanced, labels)
    rows = {row.game.game_id: row for row in
            build_q1_rows(build_matrix(history, advanced.games, ensemble.elo_config), labels)}
    plus_minus = read_plus_minus(data_dir, boxes)
    indexes = {POINTS: GapIndex(boxes.values(), lambda box: {line.athlete_id: line.points for line in box.lines}),
               PLUS_MINUS: GapIndex(boxes.values(), lambda box: plus_minus.get((box.game_id, box.team_id), {}))}
    coverage = coverage_rows(history, boxes, labels, indexes[PLUS_MINUS], plus_minus)
    for season, row in zip(range(FIRST_FIT - 1, HOLDOUT + 1), coverage, strict=True):
        row["league_gap_points"] = indexes[POINTS].league.get(season)
    core = CoreIndex(boxes)

    def missing(game) -> bool:
        return any(core_missing(core, team, game.season_end_year, game.game_date) > 0
                   for team in (game.home_team_id, game.away_team_id))

    usable = {s for s, row in zip(range(FIRST_FIT - 1, HOLDOUT + 1), coverage, strict=True) if row["usable"]}
    frames = {s: build_frame(value, rows, labels, indexes, missing) for s, value in g.items() if s in usable}
    checks["games"] = {period_label(s): {"forecast": len(value.game_ids), "used": len(frames[s].ids) if s in frames else 0}
                       for s, value in g.items()}
    return Loaded(frames, indexes, coverage, checks)


# --- Study -----------------------------------------------------------------------------------------------------


def run(data_dir: Path, stage10: Path, output: Path) -> dict:
    from .recalibration_study import _csv, provenance
    from .v31_experiment import _new_directory, _write_json

    started = datetime.now(UTC)
    loaded = load(data_dir, stage10)
    frames = loaded.frames
    if set(SEASONS) - set(frames):
        raise ValueError(f"Seasons without enough coverage: {sorted(set(SEASONS) - set(frames))}")
    print("Checks passed:", loaded.checks["code_hash"], flush=True)
    scored, coefficients = {}, []
    for season in SCORED:
        scored[season], fits = score(frames, season)
        coefficients += [{"season": period_label(season), "variant": variant, "fit_games": sum(
            len(frame.ids) for frame in earlier(frames, season)), "reference_a0": found.constant,
            **dict(zip(("a", "b1_own", "b2_opponent"), map(float, found.coefficients), strict=True))}
            for variant, found in fits.items()]
    rows = comparison_rows([scored[s] for s in DEVELOPMENT], "development pooled", "development")
    for season in SCORED:
        rows += comparison_rows([scored[season]], period_label(season),
                                "reused holdout" if season == HOLDOUT else "development")
    decision = decide(rows)
    power = detectable(frames)
    tables = {"comparison": rows, "coefficients": coefficients, "effects": effect_rows(frames), "power": power,
              "stability": stability(frames, loaded.indexes), "coverage": loaded.coverage}
    with _new_directory(output) as pending:
        for name, table in tables.items():
            _csv(pending / f"{name}.csv", table)
        _write_json(pending / "summary.json", {
            "started_utc": started.isoformat(), "provenance": provenance(__file__), "stage10_cache": stage10.name,
            "checks": loaded.checks, "decision": decision, "smallest_detectable_points_per_sd": smallest_detectable(power),
            "false_alarm_rate": power[0]["pass_rate"]})
    print("Decision:", json.dumps(decision), flush=True)
    return decision


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for name in ("--data-dir", "--stage10-cache", "--output"):
        parser.add_argument(name, type=Path, required=True)
    args = parser.parse_args(argv)
    data_dir, output = args.data_dir.resolve(), args.output.resolve()
    if output.is_relative_to(data_dir):
        raise ValueError("The output directory must lie outside the data directory")
    if output.exists():
        raise ValueError(f"{output} already exists")
    run(data_dir, args.stage10_cache.resolve(), output)
    print("Written to", output, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
