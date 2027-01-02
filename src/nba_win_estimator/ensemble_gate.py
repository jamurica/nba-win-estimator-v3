"""The ensemble activation gate of docs/ENSEMBLE_GATE_PROTOCOL.md.

A Candidate is judged once, on the first 300 common fresh settled games (extended to the end of that NBA date and
to at least 20 NBA dates), against the Active ensemble. The verdict is frozen in the registry and never recomputed.
Before it, only the progress is exported: no metric of the Candidate.
"""

import csv
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np

from .current_data import INACTIVE_STATES, utc_datetime
from .forecast_ledger import LedgerSnapshot, accepted_in_time, utc_text, write_csv
from .freshness import FreshnessIndex
from .game_problems import game_name

GATE_FILE = "ensemble_gate.csv"
SAMPLE_GAMES = 300
MINIMUM_DATES = 20
LOG_LOSS_LIMIT = 0.010
TOTAL_MAE_LIMIT = 0.30
RESAMPLES = 2000
SEED = 2027
CLIP = 1e-6
DROP_AFTER = timedelta(hours=72)
TOO_EARLY = "Too early"
GATE_COLUMNS = (
    "active_model_version", "candidate_model_version", "state", "verdict", "common_games", "needed_games",
    "nba_dates", "needed_dates", "dropped_games", "stale_games", "pending_games", "first_game_date",
    "last_game_date", "sample_end_date", "gate_start_utc", "log_loss_difference", "log_loss_upper",
    "log_loss_limit", "total_mae_difference", "total_mae_upper", "total_mae_limit", "candidate_log_loss",
    "elo_log_loss", "reasons", "q1_ready", "evaluated_at_utc", "as_of_utc",
)


def log_losses(probability: Sequence[float], home_win: Sequence[bool]) -> np.ndarray:
    p = np.clip(np.asarray(probability, dtype=np.float64), CLIP, 1 - CLIP)
    y = np.asarray(home_win, dtype=bool)
    return -np.where(y, np.log(p), np.log1p(-p))


def sample_end(days: Sequence[date]) -> tuple[int, date] | None:
    """The size and last NBA date of the sample of games ordered by tip-off, or None while it is too small.

    The sample ends on the NBA date of the 300th game, takes every game of that date, and extends until it covers
    at least 20 NBA dates.
    """
    if len(days) < SAMPLE_GAMES:
        return None
    end = days[SAMPLE_GAMES - 1]
    distinct = sorted(set(days))
    if sum(day <= end for day in distinct) < MINIMUM_DATES:
        if len(distinct) < MINIMUM_DATES:
            return None
        end = distinct[MINIMUM_DATES - 1]
    return sum(day <= end for day in days), end


def date_bootstrap(days: Sequence[date], *values: np.ndarray, resamples: int = RESAMPLES,
                   seed: int = SEED) -> list[tuple[float, float]]:
    """Two-sided 95% percentile intervals of each game-weighted mean, resampling whole NBA dates together."""
    keys = sorted(set(days))
    index = {day: i for i, day in enumerate(keys)}
    groups = np.asarray([index[day] for day in days])
    counts = np.bincount(groups, minlength=len(keys)).astype(float)
    draws = np.random.default_rng(seed).integers(0, len(keys), size=(resamples, len(keys)))
    weight = counts[draws].sum(axis=1)
    output = []
    for value in values:
        sums = np.bincount(groups, weights=np.asarray(value, dtype=float), minlength=len(keys))
        means = sums[draws].sum(axis=1) / weight
        low, high = np.percentile(means, [2.5, 97.5])
        output.append((float(low), float(high)))
    return output


def gate_verdict(days: Sequence[date], active_ll: np.ndarray, candidate_ll: np.ndarray, elo_ll: np.ndarray,
                 active_ae: np.ndarray, candidate_ae: np.ndarray, *, resamples: int = RESAMPLES,
                 seed: int = SEED) -> dict:
    """Pass when every loss is a finite number, both upper 95% bounds are within the limits and the Candidate is not
    worse than Elo."""
    finite = all(np.isfinite(values).all() for values in (active_ll, candidate_ll, elo_ll, active_ae, candidate_ae))
    d_ll = np.asarray(candidate_ll) - np.asarray(active_ll)
    d_ae = np.asarray(candidate_ae) - np.asarray(active_ae)
    (ll_low, ll_high), (ae_low, ae_high) = date_bootstrap(days, d_ll, d_ae, resamples=resamples, seed=seed)
    candidate, elo = float(np.mean(candidate_ll)), float(np.mean(elo_ll))
    reasons = [] if finite else ["a loss is not a finite number"]
    if ll_high > LOG_LOSS_LIMIT:
        reasons.append(f"log-loss difference upper bound {ll_high:+.4f} above +{LOG_LOSS_LIMIT:.3f}")
    if ae_high > TOTAL_MAE_LIMIT:
        reasons.append(f"total-MAE difference upper bound {ae_high:+.3f} above +{TOTAL_MAE_LIMIT:.2f}")
    if candidate > elo:
        reasons.append(f"Candidate log loss {candidate:.4f} above Elo {elo:.4f}")
    return {
        "passed": not reasons, "games": len(days), "nba_dates": len(set(days)),
        "first_game_date": min(days).isoformat(), "last_game_date": max(days).isoformat(),
        "log_loss_difference": float(d_ll.mean()), "log_loss_interval": [ll_low, ll_high],
        "total_mae_difference": float(d_ae.mean()), "total_mae_interval": [ae_low, ae_high],
        "active_log_loss": float(np.mean(active_ll)), "candidate_log_loss": candidate, "elo_log_loss": elo,
        "active_total_mae": float(np.mean(active_ae)), "candidate_total_mae": float(np.mean(candidate_ae)),
        "limits": {"log_loss": LOG_LOSS_LIMIT, "total_mae": TOTAL_MAE_LIMIT}, "resamples": resamples, "seed": seed,
        "reasons": reasons or ["passed"],
    }


@dataclass(frozen=True, slots=True)
class GateGame:
    fixture_id: str
    game_date: date
    tipoff: datetime
    status: str  # "common", "stale", "dropped" or "pending"
    active: dict
    candidate: dict
    result: dict | None


def _issued(row: Mapping) -> datetime:
    return utc_datetime(row["generated_at_utc"])


def _same_update(active: Mapping, candidate: Mapping) -> bool:
    """Whether one update issued both: the same inputs for the same schedule entry."""
    return bool(active.get("input_sha256")) and all(
        active.get(key) == candidate.get(key) for key in ("input_sha256", "schedule_revision_sha256"))


def _by_fixture(rows) -> dict[str, list[dict]]:
    """The prospective forecasts made before the tip-off they name, oldest first."""
    found: dict[str, list[dict]] = {}
    for row in rows:
        if row.get("forecast_kind", "prospective") == "prospective" and _issued(row) < utc_datetime(row["tipoff_utc"]):
            found.setdefault(row["fixture_id"], []).append(row)
    return {key: sorted(rows, key=lambda row: (row["generated_at_utc"], row["forecast_id"]))
            for key, rows in found.items()}


def _newest(actives: Sequence[dict], candidates: Sequence[dict], start: datetime,
            played: datetime | None) -> tuple[dict, dict] | None:
    """The newest forecast of each ensemble issued from ``start`` and before the game began, or None without a pair.

    The journal keeps a forecast that a later update repeats unchanged under its first time. So a forecast of the
    Active from before ``start`` was issued again from ``start`` on when the Candidate has one of the same update.
    A game that began before its scheduled time ends the forecasts there; without a pair before it, the last pair
    before the scheduled time is returned, which ``gate_games`` drops.
    """
    def pair(limit: datetime | None) -> tuple[dict, dict] | None:
        later = [row for row in candidates if _issued(row) >= start and (limit is None or _issued(row) < limit)]
        earlier = [row for row in actives if (limit is None or _issued(row) < limit) and (
            _issued(row) >= start or any(_same_update(row, other) for other in later))]
        return (earlier[-1], later[-1]) if earlier and later else None

    return pair(played) or pair(None)


def _same_game(forecast: Mapping, other: Mapping) -> bool:
    return all(forecast.get(key) == other.get(key) for key in ("game_date", "home_team_id", "away_team_id"))


def gate_games(snapshot: LedgerSnapshot, active: str, candidate: str, start: datetime, *,
               now: datetime, ledger: Path | None = None) -> list[GateGame]:
    """Every regular-season home-venue game with forecasts of both versions issued from ``start``, classified.

    The newest forecast of each before tip-off is used. A postponed, cancelled or moved game, and one without an
    accepted result 72 hours after its forecast tip-off, is dropped; it never holds the verdict back beyond that, and
    a result that comes later does not bring it back. ``ledger`` is the journal that tells when a result was accepted.
    """
    actives = _by_fixture(row for row in snapshot.forecasts
                          if row.get("variant") == "ensemble" and row["model_version"] == active)
    candidates = _by_fixture(row for row in snapshot.candidate_forecasts if row["model_version"] == candidate)
    fixtures = {row["fixture_id"]: row for row in snapshot.fixtures}
    results = {row["fixture_id"]: row for row in snapshot.results}
    freshness = FreshnessIndex(snapshot)
    pairs = {}
    for fixture_id in sorted(set(actives) & set(candidates)):
        played = (results.get(fixture_id) or {}).get("tipoff_utc")
        pair = _newest(actives[fixture_id], candidates[fixture_id], start, utc_datetime(played) if played else None)
        if pair is not None:
            pairs[fixture_id] = pair
    deadlines = {key: utc_datetime(first["tipoff_utc"]) + DROP_AFTER for key, (first, _) in pairs.items()
                 if key in results}
    overdue = {key: deadline for key, deadline in deadlines.items() if deadline <= now}
    late = set(overdue) - accepted_in_time(ledger, snapshot.results, overdue, now=now) if ledger is not None and overdue else set()
    games = []
    for fixture_id, (first, second) in pairs.items():
        fixture, result = fixtures.get(fixture_id, {}), results.get(fixture_id)
        if (result or fixture).get("stage", "regular") != "regular" or (result or fixture).get("neutral_site"):
            continue
        tipoff = utc_datetime(first["tipoff_utc"])
        moved = not (_same_game(first, second) and (not fixture or _same_game(first, fixture))
                     and (result is None or _same_game(first, result)))
        if result is not None and not moved and result.get("tipoff_utc"):
            moved = not max(utc_datetime(first["generated_at_utc"]), utc_datetime(second["generated_at_utc"])) \
                < utc_datetime(result["tipoff_utc"])
        if moved or fixture_id in late or fixture.get("fixture_state") in INACTIVE_STATES:
            status = "dropped"
        elif result is not None:
            stale = freshness.is_stale(first) or freshness.is_stale({**second, "variant": "ensemble"})
            status = "stale" if stale else "common"
        elif now >= tipoff + DROP_AFTER:
            status = "dropped"
        else:
            status = "pending"
        games.append(GateGame(fixture_id, date.fromisoformat(first["game_date"]), tipoff, status, first, second,
                              result))
    return sorted(games, key=lambda game: (game.tipoff, game.fixture_id))


def evaluate(games: Sequence[GateGame]) -> tuple[dict, dict | None]:
    """Progress counts, and the evidence once the sample is complete (None before)."""
    common = [game for game in games if game.status == "common"]
    counts = {
        "common_games": len(common), "nba_dates": len({game.game_date for game in common}),
        "dropped_games": sum(game.status == "dropped" for game in games),
        "stale_games": sum(game.status == "stale" for game in games),
        "pending_games": sum(game.status == "pending" for game in games),
        "first_game_date": common[0].game_date.isoformat() if common else None,
        "last_game_date": common[-1].game_date.isoformat() if common else None,
    }
    found = sample_end([game.game_date for game in common])
    if found is None:
        return counts, None
    size, end = found
    if any(game.status == "pending" and game.game_date <= end for game in games):
        return {**counts, "sample_end_date": end.isoformat()}, None
    chosen = [game for game in common if game.game_date <= end]
    won = [game.result["home_score"] > game.result["away_score"] for game in chosen]
    actual = np.asarray([game.result["home_score"] + game.result["away_score"] for game in chosen], dtype=float)
    losses = (
        log_losses([game.active["p_selected_home"] for game in chosen], won),
        log_losses([game.candidate["p_selected_home"] for game in chosen], won),
        log_losses([game.active["p_elo"] for game in chosen], won),
        np.abs(actual - np.asarray([game.active["projected_total"] for game in chosen], dtype=float)),
        np.abs(actual - np.asarray([game.candidate["projected_total"] for game in chosen], dtype=float)),
    )
    broken = [game for game, *values in zip(chosen, *losses, strict=True) if not np.isfinite(values).all()]
    if broken:
        # A technical fault, not a verdict on the Candidate: nothing is recorded, and another one may be trained.
        names = "; ".join(game_name(game.active["home_team_id"], game.active["away_team_id"], game.game_date)
                          for game in broken[:5])
        raise ValueError(f"No verdict: the loss of {len(broken)} of {len(chosen)} games is not a finite number "
                         f"({names}{' and more' if len(broken) > 5 else ''})")
    evidence = gate_verdict([game.game_date for game in chosen], *losses)
    evidence.update(sample_end_date=end.isoformat(), dropped_games=counts["dropped_games"],
                    stale_games=counts["stale_games"], fixture_ids=[game.fixture_id for game in chosen])
    return {**counts, "sample_end_date": end.isoformat()}, evidence


def _last_problem(path: Path, active: str, candidate: str) -> str:
    """The reason in the present export, if it is about the same counting pair of versions."""
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            row = next(csv.DictReader(stream), {})
    except (OSError, ValueError, csv.Error):
        return ""
    same = (row.get("active_model_version"), row.get("candidate_model_version")) == (active, candidate)
    return row.get("reasons") or "" if same and row.get("verdict") == TOO_EARLY else ""


def gate_step(data_dir: Path, output: Path, snapshot: LedgerSnapshot, day: date, *, now: datetime,
              problem: str | None = "") -> dict:
    """Evaluate the counting Candidate once its sample is complete, freeze the verdict and export the progress.

    ``problem`` says why this update could not journal the Candidate; it is shown until the verdict. None means that
    this update issued no forecasts: the reason of the last one that did stays.
    """
    from .model_registry import (
        FIRST_ENSEMBLE,
        NO_LONGER_VALID,
        PASS_NO_LONGER_VALID,
        ensemble_roles,
        has_q1_for_base,
        record_gate_verdict,
    )

    roles = ensemble_roles(data_dir, day, as_of=now)
    row = {"active_model_version": roles.active, "candidate_model_version": roles.candidate,
           "needed_games": SAMPLE_GAMES, "needed_dates": MINIMUM_DATES, "log_loss_limit": LOG_LOSS_LIMIT,
           "total_mae_limit": TOTAL_MAE_LIMIT, "as_of_utc": utc_text(now)}
    status = {}
    if roles.candidate is None:
        row.update(state="No Candidate")
    else:
        row.update(state=roles.state, gate_start_utc=utc_text(roles.gate_start),
                   q1_ready=int(has_q1_for_base(data_dir, roles.candidate)))
        verdict = roles.verdict
        if verdict is None and roles.active is not None:
            ledger = output / "forecast_ledger.sqlite3"
            counts, evidence = evaluate(gate_games(snapshot, roles.active, roles.candidate, roles.gate_start, now=now,
                                                   ledger=ledger if ledger.is_file() else None))
            row.update(counts)
            if evidence is not None:
                verdict = record_gate_verdict(data_dir, day, roles.candidate,
                                              {**evidence, "active_model_version": roles.active}, as_of=now)
                row.update(state="Eligible" if verdict["passed"] else "Failed")
                status["ensemble_gate_verdict"] = "Pass" if verdict["passed"] else "Fail"
        elif verdict is None:
            row.update(reasons="No ensemble was ever Active, so there is nothing to compare this one with. 16 Fit Q1 Model "
                               "and then 8 Change Active Model make it the first one" if roles.state == FIRST_ENSEMBLE
                       else "No Active ensemble to compare with")
        if verdict is None:
            row.update(verdict="No gate" if roles.state == FIRST_ENSEMBLE else TOO_EARLY)
            if problem is None and roles.active is not None:
                problem = _last_problem(output / GATE_FILE, roles.active, roles.candidate)
            if problem:
                row.update(reasons=problem)
        else:
            row.update(
                verdict="Pass" if verdict["passed"] else "Fail", common_games=verdict["games"],
                nba_dates=verdict["nba_dates"], dropped_games=verdict.get("dropped_games"),
                stale_games=verdict.get("stale_games"), first_game_date=verdict["first_game_date"],
                last_game_date=verdict["last_game_date"], sample_end_date=verdict.get("sample_end_date"),
                log_loss_difference=verdict["log_loss_difference"], log_loss_upper=verdict["log_loss_interval"][1],
                total_mae_difference=verdict["total_mae_difference"],
                total_mae_upper=verdict["total_mae_interval"][1], candidate_log_loss=verdict["candidate_log_loss"],
                elo_log_loss=verdict["elo_log_loss"], reasons=". ".join(verdict["reasons"]),
                evaluated_at_utc=verdict["evaluated_at_utc"],
            )
            if row["state"] == NO_LONGER_VALID:
                row.update(verdict=PASS_NO_LONGER_VALID.split(":")[0], reasons=PASS_NO_LONGER_VALID)
    write_csv(output / GATE_FILE, GATE_COLUMNS, [row])
    status.update(ensemble_gate_state=row["state"], ensemble_gate_games=row.get("common_games"))
    return status
