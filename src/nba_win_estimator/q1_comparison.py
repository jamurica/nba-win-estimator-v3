"""Prospective comparison of the Q1 models and the non-inferiority gate for a Q1 Challenger.

The comparison scores B0, B0+offsets, the Challenger and the typed line on common prospective games: an accepted
Q1 score and all three forecasts issued before tipoff. Errors are actual minus forecast. The line columns cover
games with a typed line, and the ``_line_games`` columns score each model on exactly those games.

A game counts as stale when any compared forecast was built on stale team box scores. Headline rows and the gate use
fresh games only and report how many stale games they leave out; stale games have their own comparison rows.

The gate compares one Challenger with the active Q1 model as issued (B0+offsets for B0, or the active
Challenger's own forecast) on shared settled games after the Challenger's training cutoff, with flags pooled. For
mean team Q1 MAE and for Q1 total MAE, the per-game difference is Challenger minus active model; the upper bound
of its paired 14-day calendar-block bootstrap 95% interval must be below +M points. The gate needs at least N
games and 8 blocks. It only reports evidence: activation is a separate, explicitly confirmed decision.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np

from .current_data import utc_datetime
from .forecast_ledger import LedgerSnapshot, q1_outcomes, utc_text, write_csv
from .freshness import FRESH_DATA, STALE_DATA, FreshnessIndex
from .q1_market import (
    ACTIVE_B0,
    FLAG_GROUPS,
    MARKETS,
    POINT_TARGETS,
    WINDOWS,
    _note,
    _set_errors,
    flag_group,
    latest_forecast,
    latest_ridge,
    settle_q1,
)

COMPARISON_FILE = "q1_model_comparison.csv"
PROMOTION_FILE = "q1_promotion.csv"
REGISTRY_FILE = "q1_model_registry.csv"
MODELS = ("b0", "offsets", "challenger")
MODEL_NAMES = {"b0": "B0", "offsets": "B0+offsets", "challenger": "Challenger"}
COMPARISON_COLUMNS = (
    "data_status", "window", "flag_group", "target", "games", "stale_games", "observations",
    *(f"{model}_{name}" for model in MODELS for name in ("mae", "rmse", "mse", "mean_error")),
    "line_observations", "line_mae", "line_rmse", "line_mse", "line_mean_error",
    *(f"{model}_{name}_line_games" for model in MODELS for name in ("mae", "rmse", "mse")),
    "challenger_versions", "sample_note", "as_of_utc",
)
GATE_TARGETS = ("team", "total")
GATE_LABELS = {"team": "Mean team Q1 MAE", "total": "Q1 total MAE"}
PROMOTION_COLUMNS = (
    "challenger_model_version", "training_cutoff", "active_model", "target", "games", "stale_games", "blocks", "min_games",
    "min_blocks", "margin", "challenger_mae", "active_mae", "point_difference", "ci_low", "ci_high", "block_days",
    "simulations", "target_status", "gate_status", "passed", "reasons", "as_of_utc",
)
MIN_BLOCKS = 8
PASS, FAIL = "Pass", "Fail"
FEW_GAMES, FEW_BLOCKS = "Insufficient games", "Insufficient blocks"
NO_CHALLENGER = "No Q1 Challenger is registered"


# --- Gate settings ---------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class GateSettings:
    """Q1 promotion minimum games (N) and Q1 non-inferiority margin (M, points)."""

    min_games: int = 300
    margin: float = 0.05


def gate_settings(controls: Mapping | None) -> GateSettings:
    """Validate the Q1 Control Panel gate parameters; blank cells use the defaults."""
    controls = controls or {}
    defaults = GateSettings()
    raw = controls.get("min_games")
    games: Any = defaults.min_games if raw in (None, "") else raw
    if isinstance(games, bool) or not isinstance(games, int | float) or not float(games).is_integer() \
            or not 100 <= games <= 5000:
        raise ValueError("Q1 promotion minimum games must be a whole number from 100 to 5000")
    raw = controls.get("margin")
    margin: Any = defaults.margin if raw in (None, "") else raw
    if isinstance(margin, bool) or not isinstance(margin, int | float) or not 0.01 <= margin <= 0.50:
        raise ValueError("Q1 non-inferiority margin must be between 0.01 and 0.50 points")
    return GateSettings(int(games), float(margin))


# --- Common prospective games ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ComparisonCase:
    tipoff: datetime
    game_date: date
    group: str
    actual: dict
    forecasts: dict[str, dict]
    lines: dict
    challenger_version: str
    stale: bool = False


def _projection(row: Mapping) -> dict:
    return {"home": row["projected_home_q1"], "away": row["projected_away_q1"], "total": row["projected_total_q1"]}


def _lines(snapshot: LedgerSnapshot, accepted: Mapping[str, dict]) -> dict[str, dict]:
    chosen = {item.entry["fixture_id"]: item for item in settle_q1(snapshot, accepted) if item.kind == "evaluated"}
    return {fixture: {market: item.entry.get(f"{market}_line") for market in MARKETS}
            for fixture, item in chosen.items()}


def comparison_cases(snapshot: LedgerSnapshot, accepted: Mapping[str, dict] | None = None) -> list[ComparisonCase]:
    """Accepted Q1 scores with B0, B0+offsets and a Challenger forecast, each the latest issued before tipoff."""
    accepted = q1_outcomes(snapshot)[0] if accepted is None else accepted
    lines = _lines(snapshot, accepted)
    freshness = FreshnessIndex(snapshot)
    cases = []
    for fixture_id, outcome in accepted.items():
        before = utc_datetime(outcome["tipoff_utc"])
        rows = [row for row in snapshot.q1_forecasts if row["fixture_id"] == fixture_id]
        b0 = latest_forecast(rows, outcome, "b0", before)
        ridge = latest_ridge(snapshot, outcome, before)
        if b0 is None or ridge is None:
            continue
        offsets = latest_forecast(rows, outcome, "b0_offsets", before) or b0
        cases.append(ComparisonCase(
            before, date.fromisoformat(outcome["game_date"]),
            flag_group(offsets.get("home_missing"), offsets.get("away_missing")), outcome,
            {"b0": _projection(b0), "offsets": _projection(offsets), "challenger": _projection(ridge)},
            lines.get(fixture_id, {}), ridge["model_version"],
            any(freshness.is_stale(row) for row in (b0, offsets, ridge)),
        ))
    return sorted(cases, key=lambda case: (case.tipoff, case.actual["fixture_id"]))


def _markets(target: str) -> tuple[str, ...]:
    return ("home", "away") if target == "team" else (target,)


def comparison_rows(cases: Sequence[ComparisonCase], *, as_of: datetime) -> list[dict]:
    """MAE, RMSE, MSE and mean error of each model and the line, per window, flag group and target.

    Rows with data status Fresh are the headline. Stale games, when there are any, have cumulative rows of their own.
    """
    stale = [case for case in cases if case.stale]
    return [*_comparison_rows([case for case in cases if not case.stale], stale, FRESH_DATA, WINDOWS, as_of),
            *(_comparison_rows(stale, stale, STALE_DATA, (None,), as_of) if stale else ())]


def _comparison_rows(cases: Sequence[ComparisonCase], stale: Sequence[ComparisonCase], status: str,
                     windows: Sequence[int | None], as_of: datetime) -> list[dict]:
    stamp = utc_text(as_of)
    output = []
    for group in FLAG_GROUPS:
        members = [case for case in cases if group == "All" or case.group == group]
        left_out = sum(group == "All" or case.group == group for case in stale)
        for window in windows:
            recent = members if window is None else members[-window:]
            for target in POINT_TARGETS:
                markets = _markets(target)
                row: dict[str, Any] = {
                    "data_status": status, "stale_games": left_out if window is None else None,
                    "window": "all" if window is None else f"last_{window}", "flag_group": group, "target": target,
                    "games": len(recent), "observations": len(recent) * len(markets),
                    "challenger_versions": "; ".join(sorted({case.challenger_version for case in recent})),
                    "sample_note": _note(len(recent), window), "as_of_utc": stamp,
                }
                for model in MODELS:
                    _set_errors(row, model, [case.actual[f"{market}_q1"] - case.forecasts[model][market]
                                             for case in recent for market in markets])
                lined = [(case, market) for case in recent for market in markets
                         if case.lines.get(market) is not None]
                row["line_observations"] = len(lined)
                _set_errors(row, "line", [case.actual[f"{market}_q1"] - case.lines[market] for case, market in lined])
                for model in MODELS:
                    _set_errors(row, model, [case.actual[f"{market}_q1"] - case.forecasts[model][market]
                                             for case, market in lined], suffix="_line_games")
                output.append(row)
    return output


# --- Non-inferiority gate --------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class GateCase:
    game_date: date
    actual: dict
    challenger: dict
    active: dict
    stale: bool = False


def gate_cases(snapshot: LedgerSnapshot, version: str, cutoff: date, active: str,
               accepted: Mapping[str, dict] | None = None) -> list[GateCase]:
    """Settled games after ``cutoff`` with this Challenger's forecast and the active model's forecast as issued,
    both issued before tipoff. A case is stale when either forecast used stale team box scores."""
    accepted = q1_outcomes(snapshot)[0] if accepted is None else accepted
    freshness = FreshnessIndex(snapshot)
    cases = []
    for fixture_id, outcome in accepted.items():
        day = date.fromisoformat(outcome["game_date"])
        if day <= cutoff:
            continue
        before = utc_datetime(outcome["tipoff_utc"])
        mine = latest_ridge(snapshot, outcome, before, version)
        if active == ACTIVE_B0:
            rows = [row for row in snapshot.q1_forecasts if row["fixture_id"] == fixture_id]
            other = latest_forecast(rows, outcome, "b0_offsets", before) or latest_forecast(rows, outcome, "b0", before)
        else:
            other = latest_ridge(snapshot, outcome, before, active)
        if mine is None or other is None:
            continue
        cases.append(GateCase(day, outcome, _projection(mine), _projection(other),
                              freshness.is_stale(mine) or freshness.is_stale(other)))
    return sorted(cases, key=lambda case: (case.game_date, case.actual["fixture_id"]))


def _absolute(case: GateCase, kind: str, target: str) -> float:
    forecast = getattr(case, kind)
    markets = _markets(target)
    return sum(abs(case.actual[f"{market}_q1"] - forecast[market]) for market in markets) / len(markets)


def gate_target(cases: Sequence[GateCase], target: str, settings: GateSettings) -> dict:
    """Point difference (Challenger minus active), its block-bootstrap interval and the target status."""
    from .v40_experiment import BOOTSTRAP_BLOCK_DAYS, BOOTSTRAP_TRIALS, _block_interval

    mine = np.asarray([_absolute(case, "challenger", target) for case in cases], dtype=float)
    other = np.asarray([_absolute(case, "active", target) for case in cases], dtype=float)
    deltas = mine - other
    rows = [SimpleNamespace(game=SimpleNamespace(game_date=case.game_date)) for case in cases]
    interval = _block_interval(rows, deltas, np.arange(len(cases))) if cases else None
    blocks = len({case.game_date.toordinal() // BOOTSTRAP_BLOCK_DAYS for case in cases})
    result = {
        "target": target, "games": len(cases), "blocks": blocks, "min_games": settings.min_games,
        "min_blocks": MIN_BLOCKS, "margin": settings.margin,
        "challenger_mae": float(mine.mean()) if cases else None, "active_mae": float(other.mean()) if cases else None,
        "point_difference": float(deltas.mean()) if cases else None, "ci_low": None, "ci_high": None,
        "block_days": BOOTSTRAP_BLOCK_DAYS, "simulations": BOOTSTRAP_TRIALS,
    }
    if interval is not None:
        result.update(ci_low=interval["confidence_interval_95"][0], ci_high=interval["confidence_interval_95"][1])
    label = GATE_LABELS[target]
    if len(cases) < settings.min_games:
        result.update(target_status=FEW_GAMES, reason=f"{label}: {len(cases)} games, need {settings.min_games}")
    elif interval is None:
        result.update(target_status=FEW_BLOCKS, reason=f"{label}: {blocks} calendar blocks, need {MIN_BLOCKS}")
    elif result["ci_high"] < settings.margin:
        result.update(target_status=PASS, reason="")
    else:
        result.update(target_status=FAIL, reason=f"{label}: upper 95% bound {result['ci_high']:+.3f} is not below "
                                                 f"{settings.margin:+.2f}")
    return result


def _gate_status(targets: Sequence[dict]) -> str:
    statuses = [row["target_status"] for row in targets]
    for status in (FEW_GAMES, FEW_BLOCKS, FAIL):
        if status in statuses:
            return status
    return PASS


def promotion_rows(snapshot: LedgerSnapshot, challengers: Sequence[tuple[str, date]], active: str,
                   settings: GateSettings | None, *, as_of: datetime, error: str = "") -> list[dict]:
    """Gate evidence for each registered Challenger that is not the active model, one row per gate target."""
    stamp = utc_text(as_of)
    if settings is None:
        return [{"active_model": active, "gate_status": f"Invalid gate settings: {error}", "passed": 0,
                 "reasons": error, "as_of_utc": stamp}]
    candidates = [(version, cutoff) for version, cutoff in challengers if version != active]
    if not candidates:
        return [{"active_model": active, "min_games": settings.min_games, "min_blocks": MIN_BLOCKS,
                 "margin": settings.margin, "gate_status": NO_CHALLENGER, "passed": 0, "as_of_utc": stamp}]
    accepted = q1_outcomes(snapshot)[0]
    output = []
    for version, cutoff in candidates:
        shared = gate_cases(snapshot, version, cutoff, active, accepted)
        cases = [case for case in shared if not case.stale]
        targets = [gate_target(cases, target, settings) for target in GATE_TARGETS]
        status = _gate_status(targets)
        reasons = "; ".join(row["reason"] for row in targets if row["reason"])
        for row in targets:
            output.append({
                "challenger_model_version": version, "training_cutoff": cutoff.isoformat(), "active_model": active,
                **{key: value for key, value in row.items() if key != "reason"},
                "stale_games": len(shared) - len(cases), "gate_status": status,
                "passed": int(status == PASS), "reasons": reasons, "as_of_utc": stamp,
            })
    return output


def promotion_evidence(rows: Sequence[Mapping], version: str) -> dict:
    """The decision record for one Challenger: N, M, games, differences, intervals, blocks and the result."""
    mine = [row for row in rows if row.get("challenger_model_version") == version]
    if not mine:
        raise ValueError(f"No Q1 gate evidence for {version}. Run 18 Evaluate Q1 Models first.")
    first = mine[0]
    return {
        "challenger_model_version": version, "active_model": first["active_model"],
        "training_cutoff": first["training_cutoff"], "min_games": first["min_games"],
        "min_blocks": first["min_blocks"], "margin": first["margin"], "gate_status": first["gate_status"],
        "passed": first["gate_status"] == PASS,
        "reasons": [reason for reason in str(first.get("reasons") or "").split("; ") if reason],
        "targets": {row["target"]: {key: row[key] for key in (
            "games", "stale_games", "blocks", "challenger_mae", "active_mae", "point_difference", "ci_low", "ci_high",
            "block_days", "simulations", "target_status")} for row in mine},
        "as_of_utc": first["as_of_utc"],
    }


# --- Exports ---------------------------------------------------------------------------------------------------


def registered_challengers(data_dir: Path) -> tuple[list[tuple[str, date]], str, list[dict]]:
    """Verified Challengers with their training cutoffs, the active Q1 model and the Q1 registry rows."""
    from .model_registry import Q1_B0, active_q1, q1_registry_rows

    registry = q1_registry_rows(data_dir)
    try:
        active = active_q1(data_dir)
    except (OSError, ValueError):
        active = Q1_B0
    challengers = [(row["model_version"], date.fromisoformat(row["training_cutoff"])) for row in registry
                   if row["kind"] == "Ridge Challenger" and row["status"] != "Unavailable"]
    return challengers, active, registry


def write_comparison(output: Path, snapshot: LedgerSnapshot, data_dir: Path, *, now: datetime,
                     gate: GateSettings | None = None, gate_error: str = "") -> dict:
    """Write the Q1 model comparison, the gate evidence and the Q1 model registry; return their counts."""
    from .model_registry import Q1_REGISTRY_COLUMNS

    challengers, active, registry = registered_challengers(data_dir)
    settings = None if gate_error else gate or GateSettings()
    cases = comparison_cases(snapshot)
    promotion = promotion_rows(snapshot, challengers, active, settings, as_of=now, error=gate_error)
    write_csv(output / COMPARISON_FILE, COMPARISON_COLUMNS, comparison_rows(cases, as_of=now))
    write_csv(output / PROMOTION_FILE, PROMOTION_COLUMNS, promotion)
    write_csv(output / REGISTRY_FILE, Q1_REGISTRY_COLUMNS, registry)
    return {"q1_comparison_games": sum(not case.stale for case in cases),
            "q1_comparison_stale_games": sum(case.stale for case in cases), "q1_gate_status": promotion[0].get("gate_status", ""),
            "q1_active_model": active}
