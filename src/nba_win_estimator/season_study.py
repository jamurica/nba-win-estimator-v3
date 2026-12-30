"""Which strength simulates the rest of a season best (Stage 23, Part A). Research only, see docs/SEASON_PROTOCOL.md."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from .data import Game
from .season_simulation import (
    BASELINE,
    ELO,
    SIMULATIONS,
    STRENGTH,
    Remaining,
    Season,
    Strengths,
    baseline,
    elo,
    elo_ratings,
    quantile_range,
    record,
    simulate,
    strength,
)
from .team_strength import INDEX, TEAMS, Fit, N

SEED = 2027
TUNING = (2014, 2015, 2016, 2017, 2018, 2019, 2022)
DECISION = (2023, 2024, 2025)
HOLDOUT = 2026
SHORTENED = {2012: "66 games from 25 December", 2020: "stopped in March, 64 to 75 games", 2021: "72 games"}
FIRST_CANONICAL, FIRST_PLAY_IN = 2019, 2022
REPLAYS = ((12, 1), (1, 1), (2, 1), (3, 1))
GRID = {
    BASELINE: tuple((float(k),) for k in (4, 8, 16, 24, 32, 48)),
    ELO: tuple((float(s), float(w)) for s in (0, 30, 60, 90) for w in (0, 5, 10, 15)),
    STRENGTH: tuple((k,) for k in (1.0, 1.5, 2.0, 3.0)),
}
CANDIDATES = (BASELINE, ELO, STRENGTH)
TOLERANCE = 0.01
RESAMPLES = 5000
SHORT_RANGE = 0.05
CODE_FILES = ("season_study.py", "season_simulation.py", "season_rules.py", "team_strength.py", "features.py", "strength_member.py",
              "daily_forecast.py", "market_history.py", "market_history_data.py", "handicap_data.py")
MARKER = "holdout_scored.json"


# --- Data --------------------------------------------------------------------------------------------------------


def load_games(data_dir: Path, last_season: int) -> list[Game]:
    """Dataset A before 2018-19 and the closed history from then on; nothing after ``last_season``."""
    from .daily_forecast import load_closed_history
    from .handicap_data import NEUTRAL
    from .market_history_data import read_dataset

    source = next((data_dir / "market_history" / "raw").glob("*.csv"))
    games = [Game(f"A:{g.row}", g.season_end_year, g.game_date, g.home_team_id, g.away_team_id, g.home_score,
                  g.away_score, (g.game_date, frozenset((g.home_team_id, g.away_team_id))) in NEUTRAL, g.stage)
             for g in read_dataset(source) if g.season_end_year < FIRST_CANONICAL and g.stage != "neither"]
    games += [g for g in load_closed_history(data_dir, offline=True).games if g.season_end_year <= last_season]
    return sorted(games, key=lambda g: (g.game_date, g.game_id))


def replay_day(season: int, month: int, day: int) -> date:
    return date(season - 1 if month > 8 else season, month, day)


def fits_of(games: Sequence[Game], wanted: Sequence[tuple[int, int]], workers: int, cache: Path | None = None
            ) -> dict[tuple[int, int], Fit]:
    """M5b for each (first season, season): fitted on every season from the first to the one before, all at once.

    ``cache`` keeps a finished fit under a hash of its games and of the filter's code, so that a second run is quick.
    """
    jobs, found = {}, {}
    code = Path(__file__).with_name("team_strength.py").read_bytes().replace(b"\r\n", b"\n")
    for first, season in wanted:
        own = [g for g in games if first <= g.season_end_year < season]
        path = cache and cache / f"{hashlib.sha256(code + repr((season, own)).encode()).hexdigest()}.json"
        if path and path.is_file():
            body = json.loads(path.read_text(encoding="utf-8"))
            found[first, season] = Fit(body["parameters"], body["effects"], body["audit"])
        else:
            jobs[first, season] = own, season, path
    if jobs:
        with ProcessPoolExecutor(min(workers, len(jobs))) as pool:  # The longest first, so that none is left alone.
            order = sorted(jobs, key=lambda key: -len(jobs[key][0]))
            found |= dict(zip(order, pool.map(_fit_one, *zip(*(jobs[key] for key in order), strict=True)), strict=True))
    return found


def _fit_one(games: list[Game], season: int, path: Path | None) -> Fit:
    from threadpoolctl import threadpool_limits

    from .team_strength import fit, schedule_facts, slates

    with threadpool_limits(limits=1):
        found = fit(slates(games, schedule_facts(games)), season)
    if not found.audit["converged"]:
        raise ValueError(f"The M5b fit for {season} did not converge")
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        _write(path, found.to_json())
    return found


def home_share(games: Iterable[Game], season: int) -> float:
    earlier = [g.home_win for g in games if g.season_end_year < season and g.stage == "regular" and not g.neutral_site]
    return float(np.mean(earlier))


def candidate(name: str, values: Sequence[float], games: Sequence[Game], future: Sequence[Game], season: int, day: date,
              fitted: Fit | None) -> Strengths:
    """The strength on ``day``. ``games`` may hold later results: everything from ``day`` on is dropped first."""
    known = [g for g in games if g.game_date < day]
    if name == BASELINE:
        return baseline(record(known, season), values[0], home_share(known, season))
    if name == ELO:
        return elo(elo_ratings(known, season), *values)
    return strength(known, future, season, day, fitted, values[0])


# --- Replays -----------------------------------------------------------------------------------------------------


def crps(simulated: np.ndarray, real: np.ndarray) -> np.ndarray:
    """CRPS of whole numbers from the simulated distribution, one value per team."""
    top = max(int(simulated.max()), int(real.max())) + 1
    steps = np.arange(top)
    below = (simulated[:, :, None] <= steps).mean(axis=0)
    return ((below - (real[:, None] <= steps)) ** 2).sum(axis=1)


def truth(games: Sequence[Game], season: int) -> dict[str, np.ndarray]:
    """Real final wins, playoff teams and, in the present format, the places 1 to 6 and 7 to 10."""
    from .season_rules import standings

    own = [g for g in games if g.season_end_year == season]
    wins = record(own, season)
    playoffs = np.zeros(N, dtype=bool)
    for g in own:
        if g.stage == "playoffs":
            playoffs[[INDEX[g.home_team_id], INDEX[g.away_team_id]]] = True
    points = np.zeros(N)
    for g in own:
        if g.stage == "regular":
            points[INDEX[g.home_team_id]] += g.point_margin
            points[INDEX[g.away_team_id]] -= g.point_margin
    place = standings(wins[None], np.random.default_rng(SEED), points).place[0]
    return {"wins": wins.sum(axis=1), "playoffs": playoffs, "top6": place <= 6, "play_in": (place > 6) & (place <= 10)}


def replay(name: str, values: Sequence[float], games: Sequence[Game], season: int, day: date, fitted: Fit | None,
           simulations: int = SIMULATIONS, places: bool = False) -> Season:
    future = [_unplayed(g) for g in games if g.season_end_year == season and g.stage == "regular" and g.game_date >= day]
    known = [g for g in games if g.game_date < day]
    strengths = candidate(name, values, known, future, season, day, fitted)
    rng = np.random.default_rng([SEED, season, day.toordinal()])
    return simulate(strengths, record(known, season), Remaining.of(future, day), rng, simulations=simulations,
                    places=places)


def _unplayed(game: Game) -> Game:
    """The same game without its result, so that a use of it could only give a missing number."""
    return Game(game.game_id, game.season_end_year, game.game_date, game.home_team_id, game.away_team_id, float("nan"),
                float("nan"), game.neutral_site, game.stage)


def score(name: str, values: Sequence[float], games: Sequence[Game], season: int, fitted: Fit | None,
          simulations: int = SIMULATIONS, places: bool = True) -> list[dict]:
    """One row per team and replay date."""
    real, rows = truth(games, season), []
    for month, number in REPLAYS:
        day = replay_day(season, month, number)
        found = replay(name, values, games, season, day, fitted, simulations, places)
        won = found.won
        low, high = quantile_range(won)
        inside = ((won >= low) & (won <= high)).mean(axis=0)
        loss = crps(won, real["wins"])
        mean = won.mean(axis=0)
        columns = {}
        if places and season >= FIRST_PLAY_IN:
            into = sum((found.post.seeds[side][:, :, None] == np.arange(N)).any(axis=1) for side in ("East", "West"))
            place = found.table.place
            columns = {"p_playoffs": into.mean(axis=0), "p_top6": (place <= 6).mean(axis=0),
                       "p_play_in": ((place > 6) & (place <= 10)).mean(axis=0)}
        for i, team in enumerate(TEAMS):
            rows.append({"candidate": name, "season": season, "date": day.isoformat(), "team": team,
                         "wins": int(real["wins"][i]), "mean": float(mean[i]), "low": int(low[i]), "high": int(high[i]),
                         "promised": float(inside[i]), "held": bool(low[i] <= real["wins"][i] <= high[i]),
                         "crps": float(loss[i]), **{k: float(v[i]) for k, v in columns.items()},
                         **({f"y_{k}": bool(real[k][i]) for k in ("playoffs", "top6", "play_in")} if columns else {})})
    return rows


def _score_job(arguments: tuple) -> list[dict]:
    return score(*arguments)


def run_jobs(jobs: Sequence[tuple], workers: int) -> list[list[dict]]:
    with ProcessPoolExecutor(workers) as pool:
        return list(pool.map(_score_job, jobs))


# --- Tables and the rule -----------------------------------------------------------------------------------------


def summary(rows: Sequence[Mapping]) -> dict:
    error = np.asarray([r["mean"] - r["wins"] for r in rows])
    out = {"rows": len(rows), "mae": float(np.abs(error).mean()), "rmse": float(np.sqrt((error ** 2).mean())),
           "bias": float(error.mean()), "crps": float(np.mean([r["crps"] for r in rows])),
           "held": float(np.mean([r["held"] for r in rows])), "promised": float(np.mean([r["promised"] for r in rows]))}
    graded = [r for r in rows if "p_playoffs" in r]
    for key, constant in (("playoffs", 16 / 30), ("top6", 12 / 30), ("play_in", 8 / 30)):
        if graded:
            y = np.asarray([r[f"y_{key}"] for r in graded], dtype=float)
            out[f"brier_{key}"] = float(((np.asarray([r[f"p_{key}"] for r in graded]) - y) ** 2).mean())
            out[f"brier_{key}_constant"] = float(((constant - y) ** 2).mean())
    return out


def intervals(rows: Mapping[str, Sequence[Mapping]]) -> dict:
    """95% bootstrap over team-seasons: MAE and held share per candidate, and the differences of MAE and Brier score."""
    names = list(rows)
    keys = sorted({(r["season"], r["team"]) for r in rows[names[0]]})
    where = {key: i for i, key in enumerate(keys)}

    def table(name: str, value) -> np.ndarray:
        found = np.zeros((len(keys), len(REPLAYS)))
        seen = np.zeros(len(keys), dtype=int)
        for r in rows[name]:
            i = where[r["season"], r["team"]]
            found[i, seen[i]] = value(r)
            seen[i] += 1
        return found.mean(axis=1)

    rng = np.random.default_rng(SEED)
    pick = rng.integers(0, len(keys), (RESAMPLES, len(keys)))
    error = {n: table(n, lambda r: abs(r["mean"] - r["wins"])) for n in names}
    brier = {n: table(n, lambda r: (r["p_playoffs"] - r["y_playoffs"]) ** 2) for n in names}
    held = {n: table(n, lambda r: r["held"]) for n in names}

    def interval(values: np.ndarray) -> list[float]:
        return [float(values.mean()), *map(float, np.quantile(values[pick].mean(axis=1), (0.025, 0.975)))]

    out = {f"mae {n}": interval(error[n]) for n in names} | {f"held {n}": interval(held[n]) for n in names}
    out |= {f"brier {n}": interval(brier[n]) for n in names}
    for first, second in ((ELO, BASELINE), (STRENGTH, BASELINE), (STRENGTH, ELO)):
        out[f"mae {first} - {second}"] = interval(error[first] - error[second])
        out[f"brier {first} - {second}"] = interval(brier[first] - brier[second])
    return out


def decide(mae: Mapping[str, float]) -> dict:
    """The rule of the protocol: the lower error, Elo when it is within 1%, the baseline when neither beats it."""
    simple = mae[ELO] <= mae[STRENGTH] * (1 + TOLERANCE)
    if simple and mae[STRENGTH] < mae[BASELINE] <= mae[ELO]:
        simple = False  # The simple one is preferred only when it beats the baseline itself.
    best = ELO if simple else STRENGTH
    beats = min(mae[ELO], mae[STRENGTH]) < mae[BASELINE]
    return {"strength": best, "beats_baseline": beats, "shown": best if beats else BASELINE}


def tables(rows: Mapping[str, Sequence[Mapping]]) -> dict:
    out = {}
    for name, found in rows.items():
        out[name] = {"all": summary(found)}
        out[name] |= {str(s): summary([r for r in found if r["season"] == s]) for s in sorted({r["season"] for r in found})}
        out[name] |= {f"from {m:02d}-{d:02d}": summary([r for r in found if r["date"][5:] == f"{m:02d}-{d:02d}"])
                      for m, d in REPLAYS}
    return out


def suspicious(found: Mapping[str, Mapping]) -> list[str]:
    base = found[BASELINE]["all"]["mae"]
    return [f"{n}: MAE below 60% of the baseline" for n in (ELO, STRENGTH) if found[n]["all"]["mae"] < 0.6 * base] + [
        f"{n}: the range never fails" for n in CANDIDATES if found[n]["all"]["held"] == 1]


# --- Runs --------------------------------------------------------------------------------------------------------


def code_hash() -> str:
    digest = hashlib.sha256()
    for name in CODE_FILES:
        digest.update(Path(__file__).with_name(name).read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()


def _write(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def _digest(rows: object) -> str:
    return hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


def packaged_fits(seasons: Iterable[int]) -> dict[int, Fit]:
    """The production fits, for the seasons they serve."""
    from .strength_member import FIT_SEASONS, StrengthMember

    member = StrengthMember.packaged()
    return {s: member.season_fit(s) for s in seasons if s in FIT_SEASONS}


def _games_for(name: str, games: Sequence[Game]) -> list[Game]:
    """The decision seasons: the baseline takes its home share from all earlier seasons, the others start in 2018-19."""
    return list(games) if name == BASELINE else [g for g in games if g.season_end_year >= FIRST_CANONICAL]


def develop(data_dir: Path, output: Path, workers: int, cache: Path | None = None) -> dict:
    output.mkdir(parents=True)
    code = code_hash()  # Before the first number; compared again at the end.
    games = load_games(data_dir, DECISION[-1])
    first = games[0].season_end_year
    new_fits = packaged_fits(DECISION)
    old, new = [(first, s) for s in TUNING], [(FIRST_CANONICAL, s) for s in DECISION if s not in new_fits]
    fitted = fits_of(games, old + new, workers, cache)
    old_fits = {s: fitted[f, s] for f, s in old}
    new_fits |= {s: fitted[f, s] for f, s in new}
    print("fits ready", flush=True)
    jobs = [(name, values, games, season, old_fits[season] if name == STRENGTH else None, SIMULATIONS, False)
            for name in CANDIDATES for values in GRID[name] for season in TUNING]
    tuning, chosen = {}, {}
    for job, rows in zip(jobs, run_jobs(jobs, workers), strict=True):
        tuning.setdefault(job[0], {}).setdefault(job[1], []).extend(rows)
    for name in CANDIDATES:
        losses = {values: float(np.mean([r["crps"] for r in rows])) for values, rows in tuning[name].items()}
        chosen[name] = min(losses, key=lambda v: (losses[v], v))
        tuning[name] = [{"values": list(v), "crps": loss, **{k: summary(tuning[name][v])[k] for k in ("mae", "held", "promised")}}
                        for v, loss in losses.items()]
    print("tuned", chosen, flush=True)
    jobs = [(n, chosen[n], _games_for(n, games), s, new_fits[s] if n == STRENGTH else None) for n in CANDIDATES for s in DECISION]
    rows: dict[str, list] = {}
    for job, found in zip(jobs, run_jobs(jobs, workers), strict=True):
        rows.setdefault(job[0], []).extend(found)
    result = tables(rows)
    decision = decide({n: result[n]["all"]["mae"] for n in CANDIDATES})
    shown = result[decision["shown"]]["all"]
    decision["range_note"] = shown["held"] < shown["promised"] - SHORT_RANGE
    edges = {n: {which: [v == c for v, c in zip(chosen[n], GRID[n][index], strict=True)]
                 for which, index in (("lowest", 0), ("highest", -1))} for n in CANDIDATES}
    if code_hash() != code:
        raise SystemExit("The code changed during the run")
    report = {"tuning": tuning, "chosen": {n: list(v) for n, v in chosen.items()}, "edges": edges, "tables": result,
              "intervals": intervals(rows), "decision": decision, "suspicious": suspicious(result),
              "fits": {str(s): f.to_json() for s, f in (old_fits | new_fits).items()}}
    _write(output / "develop.json", report)
    _write(output / "rows.json", rows)
    new_fits |= packaged_fits((HOLDOUT,))
    freeze = {"code": code, "chosen": report["chosen"], "decision": decision, "rows": _digest(rows),
              "fits": {str(s): f.to_json() for s, f in new_fits.items()}, "simulations": SIMULATIONS}
    _write(output / "freeze.json", freeze)
    return report


def holdout(data_dir: Path, freeze_path: Path, output: Path, workers: int) -> dict:
    """Score 2025-26 once, after the decision scores have been repeated exactly."""
    freeze = json.loads(freeze_path.read_text(encoding="utf-8"))
    marker = freeze_path.parent.parent / MARKER  # One for all freezes beside each other.
    if marker.exists():
        raise SystemExit("2025-26 has already been scored")
    if freeze["code"] != code_hash():
        raise SystemExit("The code differs from the freeze")
    output.mkdir(parents=True)
    fits = {int(s): Fit(body["parameters"], body["effects"], body["audit"]) for s, body in freeze["fits"].items()}
    earlier = load_games(data_dir, DECISION[-1])
    jobs = [(n, tuple(freeze["chosen"][n]), _games_for(n, earlier), s, fits[s] if n == STRENGTH else None)
            for n in CANDIDATES for s in DECISION]
    rows: dict[str, list] = {}
    for job, found in zip(jobs, run_jobs(jobs, workers), strict=True):
        rows.setdefault(job[0], []).extend(found)
    if _digest(rows) != freeze["rows"]:
        raise SystemExit("The decision scores were not reproduced")
    marker.write_text(json.dumps({"started_at": datetime.now(UTC).isoformat()}), encoding="utf-8")
    games = load_games(data_dir, HOLDOUT)
    jobs = [(n, tuple(freeze["chosen"][n]), _games_for(n, games), HOLDOUT, fits[HOLDOUT] if n == STRENGTH else None) for n in CANDIDATES]
    last = {job[0]: found for job, found in zip(jobs, run_jobs(jobs, workers), strict=True)}
    found = tables(last)
    report = {"tables": found, "intervals": intervals(last), "suspicious": suspicious(found)}
    _write(output / "holdout.json", report)
    _write(output / "rows.json", last)
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("part", choices=("develop", "holdout"))
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--freeze", type=Path)
    parser.add_argument("--cache", type=Path, help="A folder for finished M5b fits")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args(argv)
    if args.output.exists():
        parser.exit(1, f"{args.output} already exists\n")
    if args.part == "develop":
        report = develop(args.data_dir, args.output, args.workers, args.cache)
        print(json.dumps({k: report[k] for k in ("chosen", "edges", "decision", "intervals", "suspicious")}, indent=1))
    else:
        if args.freeze is None:
            parser.exit(1, "holdout needs --freeze\n")
        report = holdout(args.data_dir, args.freeze, args.output, args.workers)
        print(json.dumps(report["intervals"], indent=1))
    print(json.dumps({n: t["all"] for n, t in report["tables"].items()}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
