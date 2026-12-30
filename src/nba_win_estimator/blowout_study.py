"""The chance of a blowout from the bookmaker's handicap (Stage 23, Part G). Research only.

The design is the dated addition to docs/MATCHUPS_PROTOCOL.md. The margin of the favourite is a normal distribution
around a straight line of the handicap, fitted on the last seasons, so the chances of 15 and 20 points fit together.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from .market_history_metrics import block_bootstrap
from .matchups_models import LIMITS, blowout_chance

TUNING = tuple(range(2016, 2023))
DECISION = (2023, 2024, 2025)
HOLDOUT = 2026
WINDOWS = (3, 5, 8)
EVENTS = tuple((side, limit) for side in ("favourite", "any") for limit in LIMITS)
GROUPS = ((0, 3), (3.5, 7), (7.5, 12), (12.5, 15), (15.5, 18), (18.5, 99))
SUSPICIOUS = 0.05
CODE_FILES = ("blowout_study.py", "matchups_models.py", "market_history_metrics.py", "matchups_study.py", "market_history.py",
              "market_history_data.py", "daily_forecast.py", "handicap_data.py")
MARKER = "holdout_scored.json"


@dataclass(frozen=True, slots=True)
class Games:
    """Games with a handicap. ``margin`` and ``ours`` are seen from the favourite; a pick'em takes the home side."""

    ids: list[str]
    season: np.ndarray
    day: np.ndarray
    handicap: np.ndarray
    margin: np.ndarray

    def of(self, seasons: Sequence[int]) -> np.ndarray:
        return np.flatnonzero(np.isin(self.season, seasons))


@dataclass(frozen=True, slots=True)
class Line:
    """Margin of the favourite = start + slope * handicap + a normal error."""

    start: float
    slope: float
    sd: float

    def chance(self, handicap: np.ndarray | float, limit: int, side: str = "favourite") -> np.ndarray:
        from scipy.special import ndtr

        centre = self.start + self.slope * np.asarray(handicap, dtype=float)
        favourite = ndtr((centre - (limit - 0.5)) / self.sd)
        return favourite if side == "favourite" else favourite + ndtr((-(limit - 0.5) - centre) / self.sd)


def fit_line(handicap: np.ndarray, margin: np.ndarray) -> Line:
    x = np.column_stack([np.ones(len(handicap)), handicap])
    found = np.linalg.lstsq(x, margin, rcond=None)[0]
    error = margin - x @ found
    return Line(float(found[0]), float(found[1]), float(np.sqrt(error @ error / (len(margin) - 2))))


def load(data_dir: Path, last_season: int) -> tuple[Games, dict]:
    """Regular-season games at a home venue with a handicap; rows after ``last_season`` are dropped first."""
    from .daily_forecast import load_closed_history
    from .handicap_data import NEUTRAL
    from .market_history import load_snapshot
    from .market_history_data import join, read_dataset

    raw, _ = load_snapshot(data_dir)
    rows = [row for row in read_dataset(raw) if row.season_end_year <= last_season]
    history = [g for g in load_closed_history(data_dir, offline=True).games if g.season_end_year <= last_season]
    by_id = {g.game_id: g for g in history}
    canonical = {item["dataset_row"]: by_id[item["fixture_id"]] for item in join(rows, history)[0]}
    kept, other_score = [], 0
    for row in rows:
        game, line = canonical.get(row.row), row.market_home_margin
        neutral = game.neutral_site if game else (
            row.game_date, frozenset((row.home_team_id, row.away_team_id))) in NEUTRAL
        if not row.regular or neutral or line is None:
            continue
        if game and (game.home_score, game.away_score) != (row.home_score, row.away_score):
            other_score += 1
            continue
        sign = 1 if line >= 0 else -1
        kept.append((game.game_id if game else f"A:{row.row}", row.season_end_year, row.game_date.toordinal(), abs(line),
                     sign * (row.home_score - row.away_score)))
    kept.sort(key=lambda r: (r[2], r[0]))
    ids, *columns = zip(*kept, strict=True)
    return Games(list(ids), *(np.asarray(c) for c in columns)), {"rows": len(kept), "other_score": other_score}


def hit(games: Games, rows: np.ndarray, side: str, limit: int) -> np.ndarray:
    margin = games.margin[rows]
    return ((margin if side == "favourite" else np.abs(margin)) >= limit).astype(float)


def log_loss(p: np.ndarray, y: np.ndarray) -> np.ndarray:
    return -(y * np.log(p) + (1 - y) * np.log1p(-p))


def usable(games: Games, rows: np.ndarray, side: str) -> np.ndarray:
    """A favourite needs a handicap above 0."""
    return rows if side == "any" else rows[games.handicap[rows] > 0]


def handicap_chance(games: Games, rows: np.ndarray, window: int, side: str, limit: int) -> np.ndarray:
    out = np.empty(len(rows))
    for season in np.unique(games.season[rows]):
        earlier = games.of(range(season - window, season))
        line = fit_line(games.handicap[earlier], games.margin[earlier])
        here = games.season[rows] == season
        out[here] = line.chance(games.handicap[rows][here], limit, side)
    return out


def league_chance(games: Games, rows: np.ndarray, window: int, side: str, limit: int) -> np.ndarray:
    out = np.empty(len(rows))
    for season in np.unique(games.season[rows]):
        earlier = usable(games, games.of(range(season - window, season)), side)
        out[games.season[rows] == season] = hit(games, earlier, side, limit).mean()
    return out


def own_chance(margins: Mapping[str, Mapping], games: Games, rows: np.ndarray, toward: np.ndarray, side: str, limit: int
               ) -> np.ndarray:
    """The method of the page: the ensemble's margin plus its own stored errors, for one side or for both."""
    out = np.empty(len(rows))
    for number, (row, sign) in enumerate(zip(rows, toward, strict=True)):
        found = margins[games.ids[row]]
        if side == "any":
            out[number] = blowout_chance([found["margin"]], found["residuals"], limit)[0]
        else:
            simulated = sign * (found["margin"] + found["residuals"])
            out[number] = (np.sum(simulated >= limit - 0.5) + 0.5) / (len(simulated) + 1)
    return out


def directions(margins: Mapping[str, Mapping], games: Games, rows: np.ndarray) -> np.ndarray:
    """+1 when the home team is the favourite, read from the real margin seen from both sides."""
    actual = np.asarray([margins[games.ids[i]]["actual"] for i in rows])
    if not np.array_equal(np.abs(actual), np.abs(games.margin[rows])):
        raise ValueError("A stored forecast has another final score")
    return np.where(actual == games.margin[rows], 1, -1)


def mean_interval(days: np.ndarray, values: np.ndarray) -> dict:
    dates = [date.fromordinal(int(d)) for d in days]
    draws = block_bootstrap(dates, lambda index: float(values[index].mean()))
    low, high = np.quantile(draws, (0.025, 0.975))
    return {"difference": float(values.mean()), "low": float(low), "high": float(high)}


def compare(games: Games, rows: np.ndarray, margins: Mapping[str, Mapping], window: int) -> list[dict]:
    table = []
    for side, limit in EVENTS:
        chosen = usable(games, rows, side)
        y, days = hit(games, chosen, side, limit), games.day[chosen]
        p = {"handicap": handicap_chance(games, chosen, window, side, limit),
             "league": league_chance(games, chosen, window, side, limit),
             "ours": own_chance(margins, games, chosen, directions(margins, games, chosen), side, limit)}
        losses = {name: log_loss(q, y) for name, q in p.items()}
        table.append({"side": side, "limit": limit, "games": len(chosen), "real": float(y.mean()),
                      **{f"mean_{n}": float(q.mean()) for n, q in p.items()},
                      **{f"loss_{n}": float(v.mean()) for n, v in losses.items()},
                      "against_league": mean_interval(days, losses["handicap"] - losses["league"]),
                      "against_ours": mean_interval(days, losses["handicap"] - losses["ours"])})
    return table


def rule(table: Sequence[Mapping]) -> dict:
    """A limit passes when the handicap is better than both, for the favourite and for any team; both must pass."""
    passed = {str(limit): all(r[key]["high"] < 0 for r in table if r["limit"] == limit
                              for key in ("against_league", "against_ours")) for limit in LIMITS}
    return {"passed": passed, "use_handicap": all(passed.values())}


def not_worse(table: Sequence[Mapping]) -> bool:
    return all(r[key]["difference"] <= 0 for r in table for key in ("against_league", "against_ours"))


def fit_logistic(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Maximum likelihood by Newton steps."""
    b = np.zeros(x.shape[1])
    for _ in range(50):
        p = 1 / (1 + np.exp(-x @ b))
        step = np.linalg.solve((x * (p * (1 - p))[:, None]).T @ x, x.T @ (y - p))
        b += step
        if np.abs(step).max() < 1e-10:
            break
    return b


def larger_margin(games: Games, rows: np.ndarray, margins: Mapping[str, Mapping]) -> list[dict]:
    """Our margin beside the handicap, where it is the larger one: the coefficient of the difference."""
    rows = usable(games, rows, "favourite")
    toward = directions(margins, games, rows)
    ours = toward * np.asarray([margins[games.ids[i]]["margin"] for i in rows])
    gap = ours - games.handicap[rows]
    rows, gap = rows[gap > 0], gap[gap > 0]
    x = np.column_stack([np.ones(len(rows)), games.handicap[rows], gap])
    dates, out = [date.fromordinal(int(d)) for d in games.day[rows]], []
    for limit in LIMITS:
        y = hit(games, rows, "favourite", limit)
        draws = block_bootstrap(dates, lambda index, y=y: float(fit_logistic(x[index], y[index])[2]))
        low, high = np.quantile(draws, (0.025, 0.975))
        out.append({"limit": limit, "games": len(rows), "mean_gap": float(gap.mean()),
                    "coefficient": float(fit_logistic(x, y)[2]), "low": float(low), "high": float(high)})
    return out


def adds_something(rows: Sequence[Mapping]) -> bool:
    return all(r["low"] > 0 for r in rows)


def calibration(games: Games, rows: np.ndarray, window: int) -> list[dict]:
    """The chance from the handicap against what happened: the mean of real minus predicted with its interval."""
    out = []
    for side, limit in EVENTS:
        here = usable(games, rows, side)
        p, y = handicap_chance(games, here, window, side, limit), hit(games, here, side, limit)
        draws = block_bootstrap([date.fromordinal(int(d)) for d in games.day[here]], lambda i, gap=y - p: float(gap[i].mean()))
        low, high = np.quantile(draws, (0.025, 0.975))
        out.append({"side": side, "limit": limit, "games": len(here), "predicted": float(p.mean()), "real": float(y.mean()),
                    "difference": float((y - p).mean()), "low": float(low), "high": float(high)})
    return out


def described(games: Games, seasons: Sequence[int]) -> list[dict]:
    rows = games.of(seasons)
    out = []
    for low, high in GROUPS:
        here = rows[(games.handicap[rows] >= low) & (games.handicap[rows] <= high) & (games.handicap[rows] > 0)]
        if len(here):
            beyond = games.margin[here] - games.handicap[here]
            decided = beyond != 0
            out.append({"from": low, "to": high, "games": len(here), "share": len(here) / len(rows),
                        **{f"won_by_{limit}": float((games.margin[here] >= limit).mean()) for limit in LIMITS},
                        "covered": float((beyond[decided] > 0).mean()) if decided.any() else None})
    return out


def rarity(games: Games, seasons: Sequence[int]) -> dict[str, float]:
    """Share of games with a handicap of at least this many points."""
    values = games.handicap[games.of(seasons)]
    return {f"{h / 2:g}": float((values >= h / 2).mean()) for h in range(1, int(2 * values.max()) + 1)}


def tune(games: Games) -> tuple[int, dict[str, float]]:
    losses = {}
    for window in WINDOWS:
        losses[window] = sum(float(log_loss(handicap_chance(games, rows, window, side, limit),
                                            hit(games, rows, side, limit)).mean())
                             for side, limit in EVENTS for rows in [usable(games, games.of(TUNING), side)])
    return min(losses, key=lambda w: (losses[w], w)), {str(w): v for w, v in losses.items()}


# --- Runs --------------------------------------------------------------------------------------------------------


def code_hash() -> str:
    digest = hashlib.sha256()
    for name in CODE_FILES:
        digest.update(Path(__file__).with_name(name).read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()


def _margins(folder: Path, data_dir: Path, seasons: Sequence[int]) -> dict[str, dict]:
    from .daily_forecast import load_closed_history
    from .matchups_study import read_margins

    games = {g.game_id: g for g in load_closed_history(data_dir, offline=True).games if g.season_end_year in seasons}
    return {row["game_id"]: row for row in read_margins(folder, seasons, games)}


def _both(games: Games, margins: Mapping[str, Mapping], seasons: Sequence[int]) -> np.ndarray:
    rows = games.of(seasons)
    return rows[[games.ids[i] in margins for i in rows]]


def _write(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def develop(data_dir: Path, margins_dir: Path, output: Path) -> dict:
    output.mkdir(parents=True)
    code = code_hash()
    games, counts = load(data_dir, DECISION[-1])
    window, losses = tune(games)
    margins = _margins(margins_dir, data_dir, DECISION)
    rows = _both(games, margins, DECISION)
    table, larger = compare(games, rows, margins, window), larger_margin(games, rows, margins)
    report = {"games": counts, "window": window, "tuning": losses, "table": table, "rule": rule(table),
              "larger_margin": larger, "adds_something": adds_something(larger), "calibration": calibration(games, rows, window),
              "described": described(games, range(2008, DECISION[-1] + 1)),
              "suspicious": [r for r in table if r["against_league"]["difference"] < -SUSPICIOUS]}
    if code_hash() != code:
        raise SystemExit("The code changed during the run")
    _write(output / "develop.json", report)
    _write(output / "freeze.json", {"code": code, "window": window, "rule": report["rule"], "table": table})
    return report


def holdout(data_dir: Path, margins_dir: Path, freeze_path: Path, output: Path) -> dict:
    freeze, marker = json.loads(freeze_path.read_text(encoding="utf-8")), freeze_path.parent.parent / MARKER
    if marker.exists():
        raise SystemExit("2025-26 has already been scored")
    if freeze["code"] != code_hash():
        raise SystemExit("The code differs from the freeze")
    games, _ = load(data_dir, DECISION[-1])
    margins = _margins(margins_dir, data_dir, DECISION)
    if compare(games, _both(games, margins, DECISION), margins, freeze["window"]) != freeze["table"]:
        raise SystemExit("The decision scores were not reproduced")
    output.mkdir(parents=True)
    marker.write_text(json.dumps({"started_at": datetime.now(UTC).isoformat()}), encoding="utf-8")
    games, _ = load(data_dir, HOLDOUT)
    margins = _margins(margins_dir, data_dir, (HOLDOUT,))
    rows = _both(games, margins, (HOLDOUT,))
    table = compare(games, rows, margins, freeze["window"])
    latest = range(HOLDOUT + 1 - freeze["window"], HOLDOUT + 1)
    line = fit_line(games.handicap[games.of(latest)], games.margin[games.of(latest)])
    report = {"table": table, "not_worse": not_worse(table), "calibration": calibration(games, rows, freeze["window"]),
              "suspicious": [r for r in table if r["against_league"]["difference"] < -SUSPICIOUS],
              "larger_margin": larger_margin(games, rows, margins),
              "use_handicap": freeze["rule"]["use_handicap"] and not_worse(table),
              "page": {"seasons": list(latest), "games": len(games.of(latest)), "start": line.start, "slope": line.slope,
                       "sd": line.sd, "rarity": rarity(games, latest)},
              "described": described(games, range(2008, HOLDOUT + 1)), "described_season": described(games, (HOLDOUT,)),
              "largest": {str(s): int((games.handicap[games.of((s,))] >= 19.5).sum()) for s in range(2008, HOLDOUT + 1)}}
    _write(output / "holdout.json", report)
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("part", choices=("develop", "holdout"))
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--margins", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--freeze", type=Path)
    args = parser.parse_args(argv)
    if args.output.exists() or (args.part == "holdout" and args.freeze is None):
        parser.exit(1, "Give a new output folder, and --freeze for holdout\n")
    report = develop(args.data_dir, args.margins, args.output) if args.part == "develop" else holdout(
        args.data_dir, args.margins, args.freeze, args.output)
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
