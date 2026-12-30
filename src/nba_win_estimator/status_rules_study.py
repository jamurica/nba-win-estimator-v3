"""Two counts from past seasons behind the statuses on the Inputs page (Stage 21, G4 and G5). Research only.

**Next game.** A player of the eight missed the last 1, 2, 3 or 4 and more games of his team. How often does he miss the
next one too? Rule, fixed before the first run: a player is preselected as Out from the smallest number of missed games
at which at least 60% also miss the next game, among the eight and among the core five.

**Returns.** A long absence ends. Rule, fixed before the first run: the first game back caps the Q1 lines at PASS only when
the player averaged at least 24 minutes over his last 10 appearances before the absence. The old rule, a cap for
everybody, stays when the lighter group has a clearly larger Q1 error than games without a return: the lower end of the
95% interval of the difference (whole NBA dates resampled) is above 0 for the Q1 points of his team or for the Q1 total.

The Q1 forecast is the league share times the points of the present ensemble, with offsets for missing core players that
are fitted on earlier seasons only. Run it on a copy of the data:

    python -m nba_win_estimator.status_rules_study --data-dir COPY --margins FOLDER --output NEW_FOLDER
"""

import argparse
import json
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from pathlib import Path

import numpy as np

from .player_status import CORE_SIZE, LIST_SIZE, long_absences, minutes_before
from .q1_absence import CoreIndex
from .v41_market import wilson_interval

COUNTS = (1, 2, 3, 4)  # The last one means four and more.
NEEDED = 0.60
FULL_CAP_MINUTES = 24.0
TRIALS, SEED = 2000, 2027


def missed_in_a_row(index: CoreIndex, team: str, season: int, before: date, athlete: str) -> int:
    """The latest games of the team in this season, one after another, that the player missed."""
    missed = 0
    for box in reversed([box for box in index.team_games.get(team, []) if box.season_end_year == season
                         and box.game_date < before]):
        if athlete in box.minutes():
            break
        missed += 1
    return missed


def next_game_rows(index: CoreIndex, seasons: Iterable[int]) -> list[dict]:
    """Per season, group and number of missed games: how many players, and how many missed the next game too."""
    seasons = set(seasons)
    counts: dict[tuple, list[int]] = defaultdict(lambda: [0, 0])
    for team, games in index.team_games.items():
        for box in games:
            if box.season_end_year not in seasons:
                continue
            played = box.minutes()
            for player in index.core(team, box.season_end_year, box.game_date, LIST_SIZE).players:
                missed = missed_in_a_row(index, team, box.season_end_year, box.game_date, player.athlete_id)
                if not missed:
                    continue
                for group in ("eight", *(("core",) if player.rank <= CORE_SIZE else ())):
                    for season in (box.season_end_year, 0):  # 0: all seasons together.
                        cell = counts[(season, group, min(missed, COUNTS[-1]))]
                        cell[0] += 1
                        cell[1] += player.athlete_id not in played
    output = []
    for (season, group, missed), (players, again) in sorted(counts.items()):
        low, high = wilson_interval(again, players)
        output.append({"season": season or "all", "group": group, "missed": missed, "players": players,
                       "missed_next": again, "share": again / players, "low95": low, "high95": high})
    return output


def preselect_from(rows: Sequence[Mapping]) -> int | None:
    """The smallest number of missed games from which the share is at least 60% in both groups, and stays there."""
    shares = {(row["group"], row["missed"]): row["share"] for row in rows if row["season"] == "all"}
    good = [count for count in COUNTS if all(shares.get((group, count), 0.0) >= NEEDED for group in ("eight", "core"))]
    return next((count for count in good if all(later in good for later in COUNTS if later >= count)), None)


def return_rows(index: CoreIndex, seasons: Iterable[int]) -> list[dict]:
    """The first games back after a long absence that really were played."""
    seasons, output = set(seasons), []
    for team, games in sorted(index.team_games.items()):
        for box in games:
            if box.season_end_year not in seasons:
                continue
            played = box.minutes()
            for item in long_absences(index, team, box.season_end_year, box.game_date):
                if item.returned_on is None and item.athlete_id in played:
                    output.append({"game_id": box.game_id, "game_date": box.game_date, "season": box.season_end_year,
                                   "team": team, "missed": item.missed_games, "minutes": played[item.athlete_id],
                                   "before": minutes_before(index, item.athlete_id, item.first_missed)})
    return output


def difference(first: np.ndarray, first_days: Sequence[date], second: np.ndarray, second_days: Sequence[date]) -> dict:
    """Mean of the first group minus the mean of the second, with a 95% interval over whole NBA dates."""
    days = sorted({*first_days, *second_days})
    place = {day: number for number, day in enumerate(days)}

    def sums(values: np.ndarray, own: Sequence[date]) -> tuple[np.ndarray, np.ndarray]:
        where = [place[day] for day in own]
        return (np.bincount(where, weights=values, minlength=len(days)), np.bincount(where, minlength=len(days)))

    (a, na), (b, nb) = sums(first, first_days), sums(second, second_days)
    drawn = np.random.default_rng(SEED).integers(len(days), size=(TRIALS, len(days)))
    counts = na[drawn].sum(axis=1)
    kept = counts > 0
    means = a[drawn].sum(axis=1)[kept] / counts[kept] - (b[drawn].sum(axis=1) / nb[drawn].sum(axis=1))[kept]
    low, high = np.quantile(means, [0.025, 0.975]).tolist()
    return {"difference": float(first.mean() - second.mean()), "low95": low, "high95": high}


def clearly_larger(rows: Sequence[Mapping]) -> bool:
    return any(row["low95"] > 0 for row in rows if row["group"] == "lighter")


def q1_residuals(data_dir: Path, margins: Path, history: Sequence, index: CoreIndex, seasons: Sequence[int]) -> dict:
    """Actual less forecast Q1 points of both teams by game, for the seasons after the first."""
    from .player_value_study import least_squares, read_forecasts, read_q1

    scores = {game.game_id: (game.home_score, game.away_score) for game in history}
    points, _ = read_forecasts(margins, seasons, scores)
    labels, shares = read_q1(data_dir, history)
    rows = []
    for game in history:
        if game.game_id not in points or game.game_id not in labels or game.game_id not in shares \
                or game.stage != "regular" or game.neutral_site:
            continue
        missing = [index.absence(game, side).missing_core for side in ("home", "away")]
        if None in missing:
            continue
        for side in (0, 1):
            own, other = (min(missing[side], 2), min(missing[1 - side], 2))
            rows.append((game.game_id, game.season_end_year, side,
                         labels[game.game_id][side] - shares[game.game_id] * points[game.game_id][side],
                         [float(own == 1), float(own == 2), float(other == 1), float(other == 2)]))
    season = np.asarray([row[1] for row in rows])
    left, x = np.asarray([row[3] for row in rows]), np.asarray([row[4] for row in rows])
    output: dict[str, list[float]] = {}
    for year in sorted(set(seasons))[1:]:
        fit, use = season < year, season == year
        base = np.column_stack([np.ones(fit.sum()), x[fit]])
        beta = least_squares(base, left[fit])[1:]  # The intercept is left out, as in the production model.
        for number in np.flatnonzero(use):
            output.setdefault(rows[number][0], [np.nan, np.nan])[rows[number][2]] = float(left[number] - x[number] @ beta)
    return output


def error_rows(returns: Sequence[Mapping], residuals: Mapping[str, Sequence[float]], games: Mapping) -> list[dict]:
    """The Q1 error of the first games back, by group, against games without a return."""
    with_return = {row["game_id"] for row in returns}
    ordinary = [game for game in residuals if game not in with_return]
    plain = np.abs(np.asarray([residuals[game] for game in ordinary]))
    total = np.abs(np.asarray([sum(residuals[game]) for game in ordinary]))
    days = [games[game].game_date for game in ordinary]
    output = []
    for group, chosen in (("full", [r for r in returns if r["before"] >= FULL_CAP_MINUTES]),
                          ("lighter", [r for r in returns if r["before"] < FULL_CAP_MINUTES])):
        used = [row for row in chosen if row["game_id"] in residuals]
        if not used:
            continue
        own = np.asarray([abs(residuals[row["game_id"]][0 if games[row["game_id"]].home_team_id == row["team"] else 1])
                          for row in used])
        both = np.asarray([abs(sum(residuals[row["game_id"]])) for row in used])
        when = [row["game_date"] for row in used]
        for measure, values, base, base_days in (
                ("Q1 points of his team", own, plain.ravel(), [day for day in days for _ in (0, 1)]),
                ("Q1 total", both, total, days)):
            output.append({"group": group, "measure": measure, "returns": len(used), "error": float(values.mean()),
                           "ordinary_games": len(ordinary), "ordinary_error": float(base.mean()),
                           **difference(values, when, base, base_days)})
    return output


def run(data_dir: Path, margins: Path, output: Path, first: int, last: int) -> dict:
    from .player_props_data import closed_games, current_games
    from .q1_data import load_player_boxes, q1_labels
    from .v40_data import load_advanced

    history = closed_games(data_dir, last) + (current_games(data_dir) if last > 2026 else [])
    advanced = load_advanced(data_dir, history)
    labels, _ = q1_labels(data_dir, history, advanced)
    boxes, _ = load_player_boxes(data_dir, history, advanced, labels)
    index = CoreIndex(boxes)
    seasons = range(first, last + 1)
    following = next_game_rows(index, seasons)
    returns = return_rows(index, seasons)
    stored = [int(path.stem.split("_")[1]) for path in sorted(margins.glob("G_*.json"))]
    errors = error_rows([row for row in returns if row["season"] in stored[1:]],
                        q1_residuals(data_dir, margins, history, index, stored),
                        {game.game_id: game for game in history})
    groups = [{"group": name, "returns": len(rows), "median_minutes_first_game":
               float(np.median([row["minutes"] for row in rows])) if rows else None,
               "mean_minutes_first_game": float(np.mean([row["minutes"] for row in rows])) if rows else None,
               "mean_minutes_before": float(np.mean([row["before"] for row in rows])) if rows else None}
              for name, rows in (("full", [r for r in returns if r["before"] >= FULL_CAP_MINUTES]),
                                 ("lighter", [r for r in returns if r["before"] < FULL_CAP_MINUTES]))]
    summary = {"seasons": [first, last], "next_game": following, "preselect_from": preselect_from(following),
               "returns": groups, "q1_error": errors, "keep_old_cap": clearly_larger(errors)}
    output.mkdir(parents=True)
    (output / "summary.json").write_text(json.dumps(summary, indent=1, default=str) + "\n", encoding="utf-8")
    return summary


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--margins", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--first", type=int, default=2020)
    parser.add_argument("--last", type=int, default=2027)
    options = parser.parse_args(argv)
    print(json.dumps(run(options.data_dir, options.margins, options.output, options.first, options.last), indent=1,
                     default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
