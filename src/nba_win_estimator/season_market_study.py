"""Is a strength from closing handicaps better for Season in View (Stage 24B, Part A)? Research only.

docs/SEASON_PROTOCOL.md, "Stage 24B", fixes everything. The replays, scores and real seasons are those of season_study.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from . import season_study as study
from .data import Game
from .season_market import (
    MARKET,
    MEAN,
    Handicap,
    halves,
    ratings,
    sigma_of,
    strength,
)
from .season_simulation import (
    BASELINE,
    SIMULATIONS,
    Remaining,
    baseline,
    quantile_range,
    record,
    simulate,
)
from .team_strength import TEAMS, N

GAMES_OF_BASELINE = 8.0
GRID = tuple((float(s), w) for s in (0, 1, 2, 3, 4) for w in (0.0, 0.5, 1.0, 1.5))
SUPPORT = tuple(s for s in range(2009, 2023) if s not in study.SHORTENED)
PINNACLE_SEASONS = tuple(s for s in SUPPORT if s <= 2018)
NAMES = (BASELINE, MARKET, MEAN)
# The pooled scores of the baseline in the result of Stage 23, which this study has to repeat.
KNOWN = {"mae": 3.69, "crps": 2.556, "held": 0.786}
CODE_FILES = (*study.CODE_FILES, "season_market.py", "season_market_study.py")
MARKER = "market_holdout_scored.json"


# --- Data --------------------------------------------------------------------------------------------------------


def load_handicaps(data_dir: Path, games: Sequence[Game], last_season: int) -> list[Handicap]:
    """The handicaps of dataset A on the regular-season games of ``games``, with the venue of those games."""
    from .market_history_data import read_dataset

    known = {(g.game_date, g.home_team_id, g.away_team_id): g for g in games if g.stage == "regular"}
    source = next((data_dir / "market_history" / "raw").glob("*.csv"))
    found = []
    for row in read_dataset(source):
        game = known.get((row.game_date, row.home_team_id, row.away_team_id))
        if row.season_end_year <= last_season and game is not None and row.market_home_margin is not None:
            found.append(Handicap(row.game_date, row.home_team_id, row.away_team_id, row.market_home_margin, game.neutral_site))
    return found


def with_pinnacle(data_dir: Path, folder: Path, handicaps: Sequence[Handicap]) -> tuple[list[Handicap], int]:
    """The same with Pinnacle's handicap of dataset B where it has a correct row, and how many those are."""
    from . import handicap_data

    games, lines, _, _ = handicap_data.load(data_dir, folder)
    wrong = handicap_data.wrong_rows(lines)
    theirs = {games[place].key: float(line) for place, book, line, why in zip(lines.game, lines.book, lines.line, wrong, strict=True)
              if book == handicap_data.PINNACLE and place >= 0 and not why}
    found = [Handicap(one.game_date, one.home, one.away, theirs.get((one.game_date, one.home, one.away), one.margin), one.neutral)
             for one in handicaps]
    return found, sum((one.game_date, one.home, one.away) in theirs for one in handicaps)


def sigma_before(games: Sequence[Game], handicaps: Sequence[Handicap], season: int) -> float:
    """The spread of real margins around the handicaps of all earlier seasons."""
    lines = {(one.game_date, one.home, one.away): one.margin for one in handicaps}
    pairs = [(g.home_score - g.away_score, lines[key]) for g in games if g.season_end_year < season and g.stage == "regular"
             and (key := (g.game_date, g.home_team_id, g.away_team_id)) in lines]
    return sigma_of(*zip(*pairs, strict=True))


# --- Replays -----------------------------------------------------------------------------------------------------


def replays(games: Sequence[Game], handicaps: Sequence[Handicap], season: int, values: Sequence[float], *, names: Sequence[str] = NAMES,
            places: bool = True, simulations: int = SIMULATIONS) -> dict[str, list[dict]]:
    """One row per candidate, team and replay date. Everything from the replay date on is dropped before a strength is made."""
    real, sigma, rows = study.truth(games, season), sigma_before(games, handicaps, season), defaultdict(list)
    for month, number in study.REPLAYS:
        day = study.replay_day(season, month, number)
        future = [study._unplayed(g) for g in games if g.season_end_year == season and g.stage == "regular" and g.game_date >= day]
        known = [g for g in games if g.game_date < day]
        wins, remaining = record(known, season), Remaining.of(future, day)

        def run(strengths):
            rng = np.random.default_rng([study.SEED, season, day.toordinal()])
            return simulate(strengths, wins, remaining, rng, simulations=simulations, places=places)

        found = {}
        present = baseline(wins, GAMES_OF_BASELINE, study.home_share(known, season))
        if BASELINE in names or MEAN in names:
            found[BASELINE] = run(present)
        rated = ratings([one for one in handicaps if one.game_date < day], day)
        found[MARKET] = run(present if rated is None else strength(rated, *values, sigma))
        if MEAN in names:
            found[MEAN] = halves(found[BASELINE], found[MARKET])
        for name in names:
            rows[name] += _rows(name, found[name], real, season, day, places, 0 if rated is None else rated.games)
    return rows


def _rows(name: str, found, real: Mapping, season: int, day: date, places: bool, used: int) -> list[dict]:
    won = found.won
    low, high = quantile_range(won)
    inside, loss, mean = ((won >= low) & (won <= high)).mean(axis=0), study.crps(won, real["wins"]), won.mean(axis=0)
    columns = {}
    if places and season >= study.FIRST_PLAY_IN:
        into = sum((found.post.seeds[side][:, :, None] == np.arange(N)).any(axis=1) for side in ("East", "West"))
        place = found.table.place
        columns = {"p_playoffs": into.mean(axis=0), "p_top6": (place <= 6).mean(axis=0), "p_play_in": ((place > 6) & (place <= 10)).mean(axis=0)}
    return [{"candidate": name, "season": season, "date": day.isoformat(), "team": team, "wins": int(real["wins"][i]),
             "mean": float(mean[i]), "low": int(low[i]), "high": int(high[i]), "promised": float(inside[i]),
             "held": bool(low[i] <= real["wins"][i] <= high[i]), "crps": float(loss[i]), "handicaps": used,
             **{k: float(v[i]) for k, v in columns.items()},
             **({f"y_{k}": bool(real[k][i]) for k in ("playoffs", "top6", "play_in")} if columns else {})}
            for i, team in enumerate(TEAMS)]


def _job(arguments: tuple) -> dict[str, list[dict]]:
    games, handicaps, season, values, names, places = arguments
    return replays(games, handicaps, season, values, names=names, places=places)


def run_jobs(jobs: Sequence[tuple], workers: int) -> list[dict[str, list[dict]]]:
    with ProcessPoolExecutor(workers) as pool:
        return list(pool.map(_job, jobs))


def joined(parts: Sequence[Mapping[str, list[dict]]]) -> dict[str, list[dict]]:
    return {name: [row for part in parts for row in part[name]] for name in parts[0]}


# --- Tables and the rule -----------------------------------------------------------------------------------------


def differences(rows: Mapping[str, Sequence[Mapping]]) -> dict[str, list[float]]:
    """95% bootstrap over team-seasons of the MAE of each new strength less that of the baseline."""
    def errors(name: str) -> np.ndarray:
        by = defaultdict(list)
        for r in rows[name]:
            by[r["season"], r["team"]].append(abs(r["mean"] - r["wins"]))
        return np.asarray([np.mean(by[key]) for key in sorted(by)])

    base = errors(BASELINE)
    pick = np.random.default_rng(study.SEED).integers(0, len(base), (study.RESAMPLES, len(base)))
    out = {}
    for name in (MARKET, MEAN):
        gap = errors(name) - base
        out[name] = [float(gap.mean()), *map(float, np.quantile(gap[pick].mean(axis=1), (0.025, 0.975)))]
    return out


def decide(tables: Mapping[str, Mapping]) -> dict:
    """The rule: a lower MAE and a range that held at least as often, then the lowest MAE; else the present strength."""
    base = tables[BASELINE]["all"]
    allowed = [n for n in (MARKET, MEAN) if tables[n]["all"]["mae"] < base["mae"] and tables[n]["all"]["held"] >= base["held"]]
    return {"allowed": allowed, "shown": min(allowed, key=lambda n: tables[n]["all"]["mae"], default=BASELINE)}


def suspicious(tables: Mapping[str, Mapping]) -> list[str]:
    base = tables[BASELINE]["all"]["mae"]
    return [f"{n}: MAE below 60% of the baseline" for n in (MARKET, MEAN) if tables[n]["all"]["mae"] < 0.6 * base] + [
        f"{n}: the range never fails" for n in NAMES if tables[n]["all"]["held"] == 1]


# --- Runs --------------------------------------------------------------------------------------------------------


def code_hash() -> str:
    digest = hashlib.sha256()
    for name in CODE_FILES:
        digest.update(Path(__file__).with_name(name).read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()


def develop(data_dir: Path, folder: Path | None, output: Path, workers: int) -> dict:
    output.mkdir(parents=True)
    code = code_hash()
    games = study.load_games(data_dir, study.DECISION[-1])
    handicaps = load_handicaps(data_dir, games, study.DECISION[-1])
    jobs = [(games, handicaps, season, values, (MARKET,), False) for values in GRID for season in study.TUNING]
    losses: dict[tuple, list[dict]] = defaultdict(list)
    for job, part in zip(jobs, run_jobs(jobs, workers), strict=True):
        losses[job[3]] += part[MARKET]
    tuning = [{"values": list(v), **{k: study.summary(rows)[k] for k in ("crps", "mae", "held", "promised")}} for v, rows in losses.items()]
    chosen = tuple(min(tuning, key=lambda row: (row["crps"], row["values"]))["values"])
    parts = run_jobs([(games, handicaps, s, chosen, NAMES, True) for s in (*study.DECISION, *SUPPORT)], workers)
    rows, older = joined(parts[:len(study.DECISION)]), joined(parts[len(study.DECISION):])
    tables = study.tables(rows)
    report = {"tuning": tuning, "chosen": list(chosen), "edges": [[v == GRID[0][i], v == GRID[-1][i]] for i, v in enumerate(chosen)],
              "tables": tables, "differences": differences(rows), "decision": decide(tables), "suspicious": suspicious(tables),
              "support": study.tables(older), "support_differences": differences(older),
              "sigma": {str(s): sigma_before(games, handicaps, s) for s in (*SUPPORT, *study.DECISION, study.HOLDOUT)},
              "fallbacks": sum(r["handicaps"] == 0 for r in (*rows[MARKET], *older[MARKET])),
              "baseline_repeated": {k: [tables[BASELINE]["all"][k], v] for k, v in KNOWN.items()}}
    if folder is not None:
        pinnacle, count = with_pinnacle(data_dir, folder, handicaps)
        again = joined(run_jobs([(games, pinnacle, s, chosen, NAMES, True) for s in PINNACLE_SEASONS], workers))
        report["pinnacle"] = {"handicaps": count, "tables": study.tables(again), "differences": differences(again),
                              "same_seasons": study.tables(
                                  {n: [r for r in older[n] if r["season"] in PINNACLE_SEASONS] for n in NAMES})}
    if code_hash() != code:
        raise SystemExit("The code changed during the run")
    study._write(output / "develop.json", report)
    study._write(output / "rows.json", rows)
    study._write(output / "freeze.json", {"code": code, "chosen": list(chosen), "decision": report["decision"], "rows": study._digest(rows)})
    return report


def holdout(data_dir: Path, freeze_path: Path, output: Path, workers: int) -> dict:
    """Score 2025-26 once, after the decision scores have been repeated exactly. It decides nothing."""
    freeze = json.loads(freeze_path.read_text(encoding="utf-8"))
    marker = freeze_path.parent.parent / MARKER
    if marker.exists():
        raise SystemExit("2025-26 has already been scored")
    if freeze["code"] != code_hash():
        raise SystemExit("The code differs from the freeze")
    output.mkdir(parents=True)
    chosen = tuple(freeze["chosen"])
    games = study.load_games(data_dir, study.DECISION[-1])
    handicaps = load_handicaps(data_dir, games, study.DECISION[-1])
    rows = joined(run_jobs([(games, handicaps, s, chosen, NAMES, True) for s in study.DECISION], workers))
    if study._digest(rows) != freeze["rows"]:
        raise SystemExit("The decision scores were not reproduced")
    marker.write_text(json.dumps({"started_at": datetime.now(UTC).isoformat()}), encoding="utf-8")
    games = study.load_games(data_dir, study.HOLDOUT)
    last = replays(games, load_handicaps(data_dir, games, study.HOLDOUT), study.HOLDOUT, chosen)
    tables = study.tables(last)
    report = {"tables": tables, "differences": differences(last), "suspicious": suspicious(tables)}
    study._write(output / "holdout.json", report)
    study._write(output / "rows.json", last)
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("part", choices=("develop", "holdout"))
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--dataset-b", type=Path, help="The folder with the files of dataset B, for the support with Pinnacle")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--freeze", type=Path)
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args(argv)
    if args.output.exists():
        parser.exit(1, f"{args.output} already exists\n")
    if args.part == "develop":
        report = develop(args.data_dir, args.dataset_b, args.output, args.workers)
    elif args.freeze is None:
        parser.exit(1, "holdout needs --freeze\n")
    else:
        report = holdout(args.data_dir, args.freeze, args.output, args.workers)
    print(json.dumps({k: v for k, v in report.items() if k not in ("tables", "support", "tuning", "pinnacle")}, indent=1))
    print(json.dumps({n: t["all"] for n, t in report["tables"].items()}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
