"""Stage 8a, Part A: is knowing who plays worth points? Research only (docs/AVAILABILITY_PROTOCOL.md).

Features are changes of availability against the team's recent form, built from validated player boxes on NBA
dates strictly before the target date. Under the Tipoff information set the target game's participation list
(positive minutes) is the only target-game value used; under Day before no target-game value is used at all.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from bisect import bisect_left
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from .market_history_metrics import encompassing, holm, point_summary
from .q1_absence import CoreIndex
from .q1_data import TeamPlayers

RECENT_GAMES = 10
MINUTES_GAMES = 20
IMPACT_GAMES = 40
SHRINK_MINUTES = 300.0
RIDGE_GAMES = 100.0
CORE_CAP = 2
COVERAGE_MIN = 0.95
FIRST_FIT = 2021
DEVELOPMENT = (2023, 2024, 2025)
HOLDOUT = 2026
JOURNAL_SEASON = 2027
RETURN_GAMES = 10
RULE_DELTA = -0.05
RULE_P = 0.05
VARIANTS = ("V1 Core count", "V2 Minutes share", "V3 Value change")
SETS = ("Tipoff", "Day before")
TARGETS = ("margin", "total")
STAT_COLUMNS = (
    "points", "field_goals_made", "field_goals_attempted", "free_throws_made", "free_throws_attempted",
    "offensive_rebounds", "defensive_rebounds", "assists", "steals", "blocks", "turnovers", "fouls",
)
INJURY_WORDS = ("INJUR", "ILLNESS", "SORE", "SPRAIN", "STRAIN", "SURGERY", "KNEE", "ANKLE", "BACK", "HAMSTRING",
                "FOOT", "HIP", "CONCUSSION", "CONTUSION", "FRACTURE", "TEAR")


def period_label(season: int) -> str:
    return f"{season - 1}-{str(season)[-2:]}" + (" (reused holdout)" if season == HOLDOUT else "")


# --- Box-score values ------------------------------------------------------------------------------------------


def game_score(stats: Mapping[str, float | None]) -> float:
    """Hollinger's Game Score; NaN when any input is missing."""
    if any(stats.get(name) is None for name in STAT_COLUMNS):
        return math.nan
    s = {name: float(stats[name]) for name in STAT_COLUMNS}
    return (s["points"] + 0.4 * s["field_goals_made"] - 0.7 * s["field_goals_attempted"]
            - 0.4 * (s["free_throws_attempted"] - s["free_throws_made"]) + 0.7 * s["offensive_rebounds"]
            + 0.3 * s["defensive_rebounds"] + s["steals"] + 0.7 * s["assists"] + 0.7 * s["blocks"]
            - 0.4 * s["fouls"] - s["turnovers"])


def reason_group(reason: str | None) -> str:
    if reason is None or not str(reason).strip():
        return "missing"
    text = str(reason).upper()
    if "COACH" in text:
        return "coach's decision"
    if "SUSPEND" in text:
        return "suspension"
    if "REST" in text or "PERSONAL" in text:
        return "rest or personal"
    if any(word in text for word in INJURY_WORDS):
        return "injury or illness"
    return "other"


# --- Player index ----------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Appearance:
    day: date
    season: int
    game_id: str
    team: str
    minutes: float
    game_score: float


class PlayerIndex:
    """Chronological appearances per player and per team for cutoff queries (dates strictly before D)."""

    def __init__(self, boxes: Mapping[tuple[str, str], TeamPlayers],
                 scores: Mapping[tuple[str, str, str], float]) -> None:
        self.boxes = boxes
        self.core_index = CoreIndex(boxes)
        team_games: dict[str, list[TeamPlayers]] = defaultdict(list)
        apps: dict[str, list[Appearance]] = defaultdict(list)
        team_apps: dict[tuple[str, str], list[Appearance]] = defaultdict(list)
        members: dict[tuple[str, int], dict[str, date]] = defaultdict(dict)
        totals: dict[int, list[float]] = defaultdict(lambda: [0.0, 0.0])
        for box in sorted(boxes.values(), key=lambda item: (item.game_date, item.game_id, item.team_id)):
            team_games[box.team_id].append(box)
            for line in box.lines:
                if not line.played:
                    continue
                value = float(scores.get((box.game_id, box.team_id, line.athlete_id), math.nan))
                item = Appearance(box.game_date, box.season_end_year, box.game_id, box.team_id,
                                  float(line.minutes), value)
                apps[line.athlete_id].append(item)
                team_apps[(line.athlete_id, box.team_id)].append(item)
                members[(box.team_id, box.season_end_year)].setdefault(line.athlete_id, box.game_date)
                if math.isfinite(value):
                    totals[box.season_end_year][0] += value
                    totals[box.season_end_year][1] += float(line.minutes)
        self.team_games = dict(team_games)
        self.team_dates = {team: [box.game_date for box in games] for team, games in team_games.items()}
        self.apps = dict(apps)
        self.app_dates = {athlete: [item.day for item in items] for athlete, items in apps.items()}
        self.team_apps = dict(team_apps)
        self.team_app_dates = {key: [item.day for item in items] for key, items in team_apps.items()}
        self.members = dict(members)
        self.league_rate = {season: total / minutes for season, (total, minutes) in totals.items() if minutes > 0}

    def latest_team(self, athlete: str, before: date) -> str | None:
        position = bisect_left(self.app_dates.get(athlete, []), before)
        return self.apps[athlete][position - 1].team if position else None

    def recent(self, team: str, season: int, before: date) -> list[TeamPlayers]:
        """The team's last boxes of the season before the date, oldest first, at most RECENT_GAMES."""
        games = self.team_games.get(team, [])
        position = bisect_left(self.team_dates.get(team, []), before)
        chosen = []
        index = position - 1
        while index >= 0 and len(chosen) < RECENT_GAMES and games[index].season_end_year == season:
            chosen.append(games[index])
            index -= 1
        return list(reversed(chosen))

    def season_games_before(self, team: str, season: int, before: date) -> list[TeamPlayers]:
        games = self.team_games.get(team, [])
        position = bisect_left(self.team_dates.get(team, []), before)
        return [box for box in games[:position] if box.season_end_year == season]

    def pool(self, team: str, season: int, before: date) -> list[str]:
        candidates = set()
        for year in (season - 1, season):
            for athlete, first in self.members.get((team, year), {}).items():
                if first < before:
                    candidates.add(athlete)
        return sorted(athlete for athlete in candidates if self.latest_team(athlete, before) == team)

    def expected_minutes(self, athlete: str, team: str, season: int, before: date) -> float:
        items = self.team_apps.get((athlete, team), [])
        position = bisect_left(self.team_app_dates.get((athlete, team), []), before)
        chosen = []
        for item in reversed(items[:position]):
            if item.season < season - 1 or len(chosen) == MINUTES_GAMES:
                break
            chosen.append(item.minutes)
        return float(np.mean(chosen)) if chosen else 0.0

    def impact(self, athlete: str, season: int, before: date) -> float:
        mean = self.league_rate.get(season - 1)
        if mean is None:
            raise ValueError(f"No league Game Score rate for season {season - 1}")
        items = self.apps.get(athlete, [])
        position = bisect_left(self.app_dates.get(athlete, []), before)
        score = minutes = 0.0
        used = 0
        for item in reversed(items[:position]):
            if item.season < season - 1 or used == IMPACT_GAMES:
                break
            if not math.isfinite(item.game_score):
                continue
            score += item.game_score
            minutes += item.minutes
            used += 1
        return (score + SHRINK_MINUTES * mean) / (minutes + SHRINK_MINUTES)


# --- Features --------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class TeamFeatures:
    values: dict[str, dict[str, float]]  # information set -> variant -> value
    missing_core: dict[str, int]  # information set -> core players unavailable, capped (diagnostic level)
    recent_games: int
    returns: list[str] = field(default_factory=list)  # Tipoff: core players back after RETURN_GAMES or more
    unavailable_listed: int = 0  # Tipoff: recent-form players unavailable but listed in the box
    unavailable_unlisted: int = 0  # Tipoff: recent-form players unavailable and absent from the box


def team_features(index: PlayerIndex, season: int, day: date, team: str,
                  target_participants: set[str] | None, target_listed: set[str] | None) -> TeamFeatures:
    """Features of one team for one game. ``target_participants`` (positive minutes) feeds only Tipoff."""
    recent = index.recent(team, season, day)
    core = [player.athlete_id for player in index.core_index.core(team, season, day).players]
    previous = set(recent[-1].minutes()) if recent else None
    available: dict[str, Callable[[str], bool]] = {
        "Tipoff": lambda athlete: target_participants is not None and athlete in target_participants,
        "Day before": lambda athlete: previous is None or athlete in previous,
    }
    missing = {name: min(sum(not test(c) for c in core), CORE_CAP) for name, test in available.items()}
    if not recent:
        zero = {name: dict.fromkeys(VARIANTS, 0.0) for name in SETS}
        return TeamFeatures(zero, missing, 0)
    pool = index.pool(team, season, day)
    played = [set(box.minutes()) for box in recent]
    share = {athlete: sum(athlete in names for names in played) / len(recent) for athlete in pool}
    expected = {athlete: index.expected_minutes(athlete, team, season, day) for athlete in pool}
    value = {athlete: expected[athlete] * index.impact(athlete, season, day) for athlete in pool}
    recent_core = float(np.mean([min(sum(c not in names for c in core), CORE_CAP) for names in played]))
    denominator = sum(expected[a] * share[a] for a in pool)
    values = {}
    for name, test in available.items():
        flags = {athlete: float(test(athlete)) for athlete in pool}
        v1 = missing[name] - recent_core
        v2 = (sum(expected[a] * (share[a] - flags[a]) for a in pool) / denominator) if denominator > 0 else 0.0
        v3 = sum(value[a] * (flags[a] - share[a]) for a in pool)
        values[name] = {VARIANTS[0]: float(v1), VARIANTS[1]: float(v2), VARIANTS[2]: float(v3)}
    result = TeamFeatures(values, missing, len(recent))
    if target_participants is not None:
        for athlete in pool:
            if share[athlete] > 0 and athlete not in target_participants:
                if target_listed is not None and athlete in target_listed:
                    result.unavailable_listed += 1
                else:
                    result.unavailable_unlisted += 1
        if len(recent) == RETURN_GAMES:
            for athlete in pool:
                if athlete in target_participants and share[athlete] == 0 and _core_when_absence_began(
                        index, team, season, day, athlete):
                    result.returns.append(athlete)
    return result


def _core_when_absence_began(index: PlayerIndex, team: str, season: int, day: date, athlete: str) -> bool:
    games = index.season_games_before(team, season, day)
    first_missed = games[0] if games else None
    for position in range(len(games) - 1, -1, -1):
        if athlete in games[position].minutes():
            first_missed = games[position + 1] if position + 1 < len(games) else None
            break
    if first_missed is None:
        return False
    core = index.core_index.core(team, season, first_missed.game_date)
    return any(player.athlete_id == athlete for player in core.players)


def game_features(index: PlayerIndex, game, boxes: Mapping[tuple[str, str], TeamPlayers]) -> dict | None:
    """Both sides of one game; None when either team's target box is missing (outside the cohort)."""
    sides = {}
    for side, team in (("home", game.home_team_id), ("away", game.away_team_id)):
        box = boxes.get((game.game_id, team))
        if box is None:
            return None
        sides[side] = team_features(index, game.season_end_year, game.game_date, team,
                                    set(box.minutes()), {line.athlete_id for line in box.lines})
    return sides


def design(sides: Mapping[str, TeamFeatures], information: str, variant: str, target: str) -> float:
    home, away = sides["home"].values[information][variant], sides["away"].values[information][variant]
    return home - away if target == "margin" else home + away


# --- Ridge correction ------------------------------------------------------------------------------------------


def fit_beta(x: np.ndarray, residual: np.ndarray) -> float:
    """No-intercept ridge with lambda = RIDGE_GAMES * mean(x^2)."""
    x, residual = np.asarray(x, dtype=float), np.asarray(residual, dtype=float)
    if not len(x):
        raise ValueError("No fit games")
    squares = float(x @ x)
    if squares <= 0:
        return 0.0
    return float(x @ residual) / (squares + RIDGE_GAMES * squares / len(x))


def fit_seasons(season: int, usable: Sequence[int]) -> list[int]:
    return [j for j in usable if FIRST_FIT <= j < season]


# --- Statistics ------------------------------------------------------------------------------------------------


def paired(dates: Sequence[date], first: np.ndarray, second: np.ndarray) -> dict:
    from .recalibration_study import paired as _paired

    return _paired(dates, first, second)


def decide(rows: Sequence[Mapping]) -> dict:
    passing = [row["variant"] for row in rows
               if row["difference"] <= RULE_DELTA and row["p_holm"] is not None and row["p_holm"] < RULE_P]
    return {"passing": passing, "passes": bool(passing)}


def reading(tipoff: bool, day_before: bool) -> str:
    if day_before and not tipoff:
        return "suspicious: Day before passes while Tipoff fails; the reading is not applied"
    if day_before:
        return "Day before passes: a first version is possible without a new source"
    if tipoff:
        return "Tipoff passes and Day before fails: an injury-report source is needed"
    return "Tipoff fails: stop this direction"


# --- Study -----------------------------------------------------------------------------------------------------


@dataclass
class Frame:
    season: int
    ids: list[str]
    dates: list[date]
    margin: np.ndarray
    total: np.ndarray
    actual_margin: np.ndarray
    actual_total: np.ndarray
    x: dict[tuple[str, str, str], np.ndarray]  # (information, variant, target) -> values
    missing: dict[str, np.ndarray]  # information -> (n, 2) home and away missing-core levels

    def base(self, target: str) -> np.ndarray:
        return self.margin if target == "margin" else self.total

    def actual(self, target: str) -> np.ndarray:
        return self.actual_margin if target == "margin" else self.actual_total

    def select(self, keep: Sequence[int]) -> Frame:
        index = np.asarray(keep, dtype=int)
        return Frame(self.season, [self.ids[i] for i in index], [self.dates[i] for i in index],
                     self.margin[index], self.total[index], self.actual_margin[index], self.actual_total[index],
                     {key: value[index] for key, value in self.x.items()},
                     {key: value[index] for key, value in self.missing.items()})


def build_frame(season: int, ids: Sequence[str], dates: Sequence[date], margin, total, actual_margin, actual_total,
                features: Mapping[str, Mapping[str, TeamFeatures]]) -> Frame:
    keep = [i for i, game_id in enumerate(ids) if game_id in features]
    x = {(info, variant, target): np.asarray([design(features[ids[i]], info, variant, target) for i in keep])
         for info in SETS for variant in VARIANTS for target in TARGETS}
    missing = {info: np.asarray([(features[ids[i]]["home"].missing_core[info],
                                  features[ids[i]]["away"].missing_core[info]) for i in keep], dtype=float)
               for info in SETS}
    pick = np.asarray(keep, dtype=int)
    return Frame(season, [ids[i] for i in keep], [dates[i] for i in keep], np.asarray(margin, float)[pick],
                 np.asarray(total, float)[pick], np.asarray(actual_margin, float)[pick],
                 np.asarray(actual_total, float)[pick], x, missing)


def corrections(frames: Mapping[int, Frame], usable: Sequence[int], scored: Sequence[int]) -> tuple[dict, list[dict]]:
    """Corrected forecasts per scored season, each with betas fitted on earlier usable seasons only."""
    corrected: dict[tuple[int, str, str, str], np.ndarray] = {}
    betas = []
    for season in scored:
        earlier = fit_seasons(season, usable)
        for info in SETS:
            for variant in VARIANTS:
                for target in TARGETS:
                    key = (info, variant, target)
                    x = np.concatenate([frames[j].x[key] for j in earlier])
                    residual = np.concatenate([frames[j].actual(target) - frames[j].base(target) for j in earlier])
                    beta = fit_beta(x, residual)
                    corrected[(season, *key)] = frames[season].base(target) + beta * frames[season].x[key]
                    betas.append({"scored_season": period_label(season), "fit_seasons": earlier, "fit_games": len(x),
                                  "information": info, "variant": variant, "target": target, "beta": beta,
                                  "sd_x": float(x.std(ddof=1)) if len(x) > 1 else None})
    return corrected, betas


def _pooled(frames, seasons, corrected, info, variant, target):
    dates = [d for s in seasons for d in frames[s].dates]
    actual = np.concatenate([frames[s].actual(target) for s in seasons])
    base = np.concatenate([frames[s].base(target) for s in seasons])
    fixed = None if variant is None else np.concatenate([corrected[(s, info, variant, target)] for s in seasons])
    return dates, actual, base, fixed


def primary(frames, corrected, seasons: Sequence[int], label: str, role: str, decides: bool = True) -> list[dict]:
    rows = []
    for info in SETS:
        block = []
        for variant in VARIANTS:
            dates, actual, base, fixed = _pooled(frames, seasons, corrected, info, variant, "margin")
            result = paired(dates, np.abs(actual - fixed), np.abs(actual - base))
            block.append({"period": label, "role": role, "information": info, "variant": variant,
                          "games": len(actual), "plain_mae": float(np.mean(np.abs(actual - base))),
                          "corrected_mae": float(np.mean(np.abs(actual - fixed))),
                          "difference": result["difference"], "ci": result["ci"], "p": result["p"],
                          "blocks": result["blocks"]})
        for row, adjusted in zip(block, holm([row["p"] for row in block]), strict=True):
            if decides:  # Holm and the rule are defined only for pooled development
                row["p_holm"] = adjusted
                row["passes_rule"] = bool(row["difference"] <= RULE_DELTA and adjusted is not None and adjusted < RULE_P)
            else:
                row["p_holm_descriptive"] = adjusted
        rows += block
    return rows


def secondary(frames, corrected, seasons: Sequence[int], label: str, role: str) -> list[dict]:
    rows = []
    for target in TARGETS:
        dates, actual, base, _ = _pooled(frames, seasons, corrected, None, None, target)
        rows.append({"period": label, "role": role, "target": target, "information": "", "variant": "Plain ensemble",
                     "games": len(actual), **point_summary(actual, base)})
        for info in SETS:
            for variant in VARIANTS:
                dates, actual, base, fixed = _pooled(frames, seasons, corrected, info, variant, target)
                row = {"period": label, "role": role, "target": target, "information": info, "variant": variant,
                       "games": len(actual), **point_summary(actual, fixed)}
                if target == "total":
                    result = paired(dates, np.abs(actual - fixed), np.abs(actual - base))
                    row |= {"mae_difference": result["difference"], "mae_difference_ci": result["ci"]}
                rows.append(row)
    return rows


def missing_table(frames, seasons: Sequence[int], label: str) -> list[dict]:
    rows = []
    for info in SETS:
        missing = np.concatenate([frames[s].missing[info] for s in seasons])
        error = np.concatenate([frames[s].actual_margin - frames[s].margin for s in seasons])
        for home in range(CORE_CAP + 1):
            for away in range(CORE_CAP + 1):
                inside = (missing[:, 0] == home) & (missing[:, 1] == away)
                rows.append({"period": label, "information": info, "home_missing_core": ("0", "1", "2+")[home],
                             "away_missing_core": ("0", "1", "2+")[away], "games": int(inside.sum()),
                             "mean_signed_margin_error": float(error[inside].mean()) if inside.any() else None,
                             "margin_mae": float(np.abs(error[inside]).mean()) if inside.any() else None})
    return rows


def returns_table(frames, corrected, features, seasons: Sequence[int], label: str) -> list[dict]:
    """Team-perspective margin errors in team-games with a core player back after RETURN_GAMES or more."""
    picks = []
    for season in seasons:
        frame = frames[season]
        for i, game_id in enumerate(frame.ids):
            for side, sign in (("home", 1.0), ("away", -1.0)):
                if features[game_id][side].returns:
                    picks.append((season, i, sign))
    rows = []
    if not picks:
        return [{"period": label, "variant": "Plain ensemble", "team_games": 0}]
    actual = np.asarray([frames[s].actual_margin[i] * sign for s, i, sign in picks])
    base = np.asarray([frames[s].margin[i] * sign for s, i, sign in picks])
    rows.append({"period": label, "variant": "Plain ensemble", "team_games": len(picks),
                 "mean_signed_error": float((actual - base).mean()), "mae": float(np.abs(actual - base).mean())})
    for variant in VARIANTS:
        fixed = np.asarray([corrected[(s, "Tipoff", variant, "margin")][i] * sign for s, i, sign in picks])
        rows.append({"period": label, "variant": f"Tipoff {variant}", "team_games": len(picks),
                     "mean_signed_error": float((actual - fixed).mean()), "mae": float(np.abs(actual - fixed).mean())})
    return rows


def market_tables(frames, corrected, market: Mapping[str, tuple[float, float]], seasons: Sequence[int],
                  label: str) -> tuple[list[dict], list[dict]]:
    """Gap to the line and encompassing slopes on cohort games with a dataset A spread and total."""
    gaps, slopes = [], []
    for target in TARGETS:
        position = 0 if target == "margin" else 1
        chosen = [(s, i) for s in seasons for i, game_id in enumerate(frames[s].ids) if game_id in market]
        if not chosen:
            continue
        dates = [frames[s].dates[i] for s, i in chosen]
        actual = np.asarray([frames[s].actual(target)[i] for s, i in chosen])
        base = np.asarray([frames[s].base(target)[i] for s, i in chosen])
        line = np.asarray([market[frames[s].ids[i]][position] for s, i in chosen])
        line_mae, plain_mae = float(np.abs(actual - line).mean()), float(np.abs(actual - base).mean())
        gap = plain_mae - line_mae
        gaps.append({"period": label, "target": target, "information": "", "variant": "Plain ensemble",
                     "games": len(chosen), "line_mae": line_mae, "mae": plain_mae, "gap_to_line": gap,
                     "share_of_gap_closed": 0.0})
        slopes.append({"period": label, "target": target, "information": "", "variant": "Plain ensemble",
                       **encompassing(dates, actual, base, line)})
        for info in SETS:
            for variant in VARIANTS:
                fixed = np.asarray([corrected[(s, info, variant, target)][i] for s, i in chosen])
                mae = float(np.abs(actual - fixed).mean())
                gaps.append({"period": label, "target": target, "information": info, "variant": variant,
                             "games": len(chosen), "line_mae": line_mae, "mae": mae, "gap_to_line": mae - line_mae,
                             "share_of_gap_closed": (plain_mae - mae) / gap if gap > 0 else None})
                slopes.append({"period": label, "target": target, "information": info, "variant": variant,
                               **encompassing(dates, actual, fixed, line)})
    return gaps, slopes


# --- Loading ---------------------------------------------------------------------------------------------------


def player_scores(data_dir: Path, boxes: Mapping[tuple[str, str], TeamPlayers]) -> tuple[dict, dict]:
    """Game Score per (game ID, team, athlete) for validated boxes, and the raw-row coverage per season."""
    import duckdb

    from .q1_data import (
        _player_asset,
        _player_root,
        _read_player_manifest,
        _row_team,
        _snapshot_path,
    )

    root = _player_root(data_dir)
    by_season = defaultdict(list)
    for (game_id, team), box in boxes.items():
        by_season[box.season_end_year].append(box)
    scores, coverage = {}, {}
    columns = ("game_date", "team_id", "team_abbreviation", "athlete_id", "minutes", "did_not_play", "active",
               "reason", *STAT_COLUMNS)
    settings = {"autoinstall_known_extensions": "false", "autoload_known_extensions": "false", "threads": "1"}
    for season in sorted(by_season):
        manifest = _read_player_manifest(root, season)
        path = _snapshot_path(root, manifest["asset"]["sha256"], _player_asset(season))
        with duckdb.connect(":memory:", config=settings) as connection:
            fields = [row[0] for row in connection.execute("DESCRIBE FROM read_parquet(?)", [str(path)]).fetchall()]
            raw = connection.execute(f"SELECT {', '.join(columns)} FROM read_parquet(?)", [str(path)]).fetchall()
        keyed = {}
        counts = Counter()
        for values in raw:
            row = dict(zip(columns, values, strict=True))
            played = row["minutes"] is not None and row["minutes"] > 0
            counts[("played" if played else "dnp", reason_group(row["reason"]))] += 1
            counts[("active", str(row["active"]), "played" if played else "dnp")] += 1
            counts[("did_not_play", str(row["did_not_play"]))] += 1
            try:
                team = _row_team(row)
            except ValueError:
                continue
            if row["athlete_id"] is None:
                continue
            day = row["game_date"].isoformat() if hasattr(row["game_date"], "isoformat") else str(row["game_date"])[:10]
            keyed[(day, team, str(row["athlete_id"]))] = game_score(row)
        missing_scores = 0
        for box in by_season[season]:
            for line in box.lines:
                if line.played:
                    value = keyed.get((box.game_date.isoformat(), box.team_id, line.athlete_id), math.nan)
                    missing_scores += not math.isfinite(value)
                    scores[(box.game_id, box.team_id, line.athlete_id)] = value
        coverage[season] = {"fields": fields, "raw_rows": len(raw), "appearances_without_game_score": missing_scores,
                            "rows": {" | ".join(key): value for key, value in sorted(counts.items())}}
    return scores, coverage


def box_coverage(history, boxes) -> dict[int, dict]:
    result = defaultdict(lambda: {"games": 0, "team_games": 0, "valid_team_games": 0})
    for game in history:
        if game.stage != "regular" or game.neutral_site:
            continue
        item = result[game.season_end_year]
        item["games"] += 1
        item["team_games"] += 2
        item["valid_team_games"] += sum((game.game_id, team) in boxes for team in (game.home_team_id, game.away_team_id))
    for item in result.values():
        item["share"] = item["valid_team_games"] / item["team_games"] if item["team_games"] else 0.0
        item["usable"] = item["share"] >= COVERAGE_MIN
    return dict(result)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(data_dir: Path, forecast_cache: Path, output: Path, as_of: datetime) -> int:
    from .market_history import load_snapshot
    from .market_history_data import join, read_dataset
    from .q1_data import load_player_boxes, q1_labels
    from .recalibration_forecasts import (
        FIRST_SEASON,
        LAST_SEASON,
        Cache,
        code_hash,
        load_inputs,
    )
    from .recalibration_study import (
        _csv,
        date_interval,
        journal_rows,
        lines_frame,
        provenance,
        season_frame,
    )
    from .v31_experiment import _new_directory, _write_json
    from .v40_data import load_advanced

    data_dir, output = data_dir.resolve(), output.resolve()
    if output.is_relative_to(data_dir):
        raise ValueError("The output directory must lie outside the data directory")
    if output.exists():
        raise ValueError(f"{output} already exists")
    started = datetime.now(UTC)
    print("Loading inputs and the cached G_k forecasts", flush=True)
    inputs = load_inputs(data_dir)
    cache = Cache(forecast_cache, code_hash(), inputs.input_hash)
    g = {}
    for season in range(FIRST_SEASON, LAST_SEASON + 1):
        found = cache.get("G", season)
        if found is None:
            raise ValueError(f"G_{season} is not in the forecast cache {cache.folder}; nothing is refit here")
        g[season] = found
    history = inputs.history
    advanced = load_advanced(data_dir, history)
    labels, _ = q1_labels(data_dir, history, advanced)
    boxes, box_report = load_player_boxes(data_dir, history, advanced, labels)
    print("Player boxes:", len(boxes), flush=True)
    scores, raw_coverage = player_scores(data_dir, boxes)
    coverage = box_coverage(history, boxes)
    usable = [s for s in range(FIRST_FIT, LAST_SEASON + 1) if coverage.get(s, {}).get("usable")]
    dropped = [s for s in range(FIRST_FIT, LAST_SEASON + 1) if s not in usable]
    index = PlayerIndex(boxes, scores)
    games = {game.game_id: game for game in history}
    print("Building features", flush=True)
    features: dict[str, dict] = {}
    for season in usable:
        for game_id in g[season].game_ids:
            found = game_features(index, games[game_id], boxes)
            if found is not None:
                features[game_id] = found
    frames = {}
    cohort = {}
    for season in usable:
        frame = season_frame(g[season])
        frames[season] = build_frame(season, frame["ids"], frame["dates"], frame["margin"], frame["total"],
                                     frame["actual_margin"], frame["actual_total"], features)
        cohort[season] = {"g_games_with_forecast": len(frame["ids"]), "cohort_games": len(frames[season].ids),
                          "without_both_boxes": len(frame["ids"]) - len(frames[season].ids),
                          "first_game_of_season_side": sum(features[i][s].recent_games == 0
                                                           for i in frames[season].ids for s in ("home", "away"))}
    scored = [s for s in (*DEVELOPMENT, HOLDOUT) if s in usable and fit_seasons(s, usable)]
    development = [s for s in DEVELOPMENT if s in scored]
    corrected, betas = corrections(frames, usable, scored)
    print("Scoring", flush=True)
    primary_rows = primary(frames, corrected, development, "development pooled", "development")
    decisions = {info: decide([r for r in primary_rows if r["information"] == info]) for info in SETS}
    decision = {"rule": {"difference_at_most": RULE_DELTA, "holm_p_below": RULE_P}, "per_information_set": decisions,
                "reading": reading(decisions["Tipoff"]["passes"], decisions["Day before"]["passes"])}
    descriptive_primary = []
    for season in scored:
        role = "reused holdout" if season == HOLDOUT else "development"
        descriptive_primary += primary(frames, corrected, [season], period_label(season), role, decides=False)
    secondary_rows = secondary(frames, corrected, development, "development pooled", "development")
    for season in scored:
        secondary_rows += secondary(frames, corrected, [season], period_label(season),
                                    "reused holdout" if season == HOLDOUT else "development")
    periods = [("development pooled", development)] + ([(period_label(HOLDOUT), [HOLDOUT])] if HOLDOUT in scored else [])
    missing_rows = [row for label, seasons in periods for row in missing_table(frames, seasons, label)]
    return_rows = [row for label, seasons in periods for row in returns_table(frames, corrected, features, seasons, label)]
    raw, _ = load_snapshot(data_dir)
    joined, _ = join(read_dataset(raw), history)
    market_rows = {row["fixture_id"]: row for row in joined}
    line_frames = lines_frame(g, {s: season_frame(g[s]) for s in g}, joined, {})
    market = {}
    for season, value in line_frames.items():
        for game_id, line in zip(value["ids"], value["line"], strict=True):
            margin_line = market_rows[game_id]["market_home_margin"]
            if margin_line is not None:
                market[game_id] = (float(margin_line), float(line))
    gap_rows, slope_rows = [], []
    for label, seasons in periods:
        gaps, slopes = market_tables(frames, corrected, market, seasons, label)
        gap_rows += gaps
        slope_rows += slopes
    # 2026-27 journal, descriptive: the issued forecast as the base, betas fitted on 2021-2026.
    journal = data_dir / "exports" / "current" / "forecast_ledger.sqlite3"
    _, settled, _ = journal_rows(journal, as_of)
    journal_report = {"settled": len(settled)}
    journal_rows_out = []
    picked = []
    not_in_history_or_not_regular = without_both_boxes = 0
    for final, forecast in settled:
        game = games.get(final["fixture_id"])
        if game is None or game.stage != "regular" or game.neutral_site:
            not_in_history_or_not_regular += 1
            continue
        found = game_features(index, game, boxes)
        if found is None:
            without_both_boxes += 1
            continue
        features[game.game_id] = found
        picked.append((game, float(forecast["projected_margin"]), float(forecast["projected_total"])))
    journal_report |= {"with_both_boxes": len(picked),
                       "fixtures_not_in_history_or_not_regular": not_in_history_or_not_regular,
                       "fixtures_without_both_boxes": without_both_boxes}
    if picked:
        picked.sort(key=lambda item: (item[0].game_date, item[0].game_id))
        frame = build_frame(JOURNAL_SEASON, [p[0].game_id for p in picked], [p[0].game_date for p in picked],
                            [p[1] for p in picked], [p[2] for p in picked],
                            [p[0].home_score - p[0].away_score for p in picked],
                            [p[0].home_score + p[0].away_score for p in picked], features)
        earlier = fit_seasons(JOURNAL_SEASON, usable)
        for info in SETS:
            for variant in VARIANTS:
                for target in TARGETS:
                    key = (info, variant, target)
                    beta = fit_beta(np.concatenate([frames[j].x[key] for j in earlier]),
                                    np.concatenate([frames[j].actual(target) - frames[j].base(target) for j in earlier]))
                    fixed = frame.base(target) + beta * frame.x[key]
                    delta = np.abs(frame.actual(target) - fixed) - np.abs(frame.actual(target) - frame.base(target))
                    found = date_interval(delta, frame.dates)
                    journal_rows_out.append({"period": "2026-27 journal", "role": "descriptive", "information": info,
                                             "variant": variant, "target": target, "games": len(frame.ids),
                                             "plain_mae": float(np.abs(frame.actual(target) - frame.base(target)).mean()),
                                             "corrected_mae": float(np.abs(frame.actual(target) - fixed).mean()),
                                             "difference": float(delta.mean()),
                                             "ci_nba_dates": None if found is None else found["ci"], "beta": beta})
    edge = defaultdict(Counter)
    for season in usable:
        for game_id in frames[season].ids:
            for side in ("home", "away"):
                record = features[game_id][side]
                edge[season]["recent_form_players_unavailable_listed_in_box"] += record.unavailable_listed
                edge[season]["recent_form_players_unavailable_absent_from_box"] += record.unavailable_unlisted
                edge[season]["team_games_with_a_core_return"] += bool(record.returns)
    with _new_directory(output) as pending:
        _csv(pending / "coverage.csv", [{"season": s, **v} for s, v in sorted(coverage.items())])
        _csv(pending / "primary.csv", primary_rows + descriptive_primary)
        _csv(pending / "secondary.csv", secondary_rows)
        _csv(pending / "betas.csv", betas)
        _csv(pending / "missing_core.csv", missing_rows)
        _csv(pending / "returns.csv", return_rows)
        _csv(pending / "market_gap.csv", gap_rows)
        _csv(pending / "encompassing.csv", slope_rows)
        _csv(pending / "journal.csv", journal_rows_out or [{"period": "2026-27 journal", "games": 0}])
        _write_json(pending / "summary.json", {
            "started_utc": started.isoformat(), "as_of_utc": as_of.isoformat(), "provenance": provenance(__file__),
            "availability_study_sha256": _sha(Path(__file__)), "forecast_cache": str(cache.folder),
            "constants": {"recent_games": RECENT_GAMES, "minutes_games": MINUTES_GAMES, "impact_games": IMPACT_GAMES,
                          "shrink_minutes": SHRINK_MINUTES, "ridge_games": RIDGE_GAMES, "core_cap": CORE_CAP,
                          "coverage_min": COVERAGE_MIN, "return_games": RETURN_GAMES},
            "usable_seasons": usable, "dropped_seasons": dropped, "scored_seasons": scored,
            "development_seasons": development, "cohort": cohort, "decision": decision,
            "league_game_score_per_minute": index.league_rate, "raw_coverage": raw_coverage,
            "box_report": {s: {k: v for k, v in item.items() if k != "rejected"}
                           for s, item in box_report["seasons"].items()},
            "edge_counts": {s: dict(v) for s, v in edge.items()}, "journal": journal_report,
            "market_games": len(market),
        })
    print("Decision:", json.dumps(decision), flush=True)
    print("Written to", output, flush=True)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--forecast-cache", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--as-of", default="2026-12-22T15:30:00+00:00")
    args = parser.parse_args(argv)
    return run(args.data_dir, args.forecast_cache, args.output, datetime.fromisoformat(args.as_of))


if __name__ == "__main__":
    sys.exit(main())
