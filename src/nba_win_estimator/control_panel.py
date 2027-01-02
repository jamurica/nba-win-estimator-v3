"""Run one operation with the inputs saved in the app, and record its status.

``launcher.py`` is the entry point: it holds the launcher lock and then calls ``main`` here.
"""

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import time
import traceback
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from shutil import copy2, rmtree
from urllib.parse import quote_plus
from zipfile import BadZipFile

from . import (
    app_inputs,
    bets_store,
    market_store,
    matchups_store,
    season_store,
    second_copy,
)
from .backtest import _write_json
from .balldontlie import API_KEY_ENV, RequestUsage, _locked, track_requests
from .current_data import CALENDARS, DAY, LEAGUE_ZONE, SUPPORTED_SEASON
from .daily_forecast import (
    CURRENT_OUTPUT,
    MODEL_PARAMETERS,
    history_for_learning,
    load_frozen_model,
    mark_daily_stale,
    run_pipeline,
)
from .data import held_exports, write_held
from .forecast_ledger import (
    _sqlite_backup,
    read_snapshot,
    resolve_q1_conflict,
    resolve_result_conflict,
    utc_text,
    write_csv,
)
from .game_problems import listing
from .journal_views import CONTROL_COLUMNS, OPERATION_COLUMNS
from .learning_monitor import write_learning_exports
from .matchups_live import step as matchups_step
from .members import DEFAULT_RECIPE, RECIPES
from .model_registry import (
    ENSEMBLE_VERSION,
    PROMOTION_GATE_COLUMNS,
    PROMOTION_GATE_FILE,
    REGISTRY_COLUMNS,
    REGISTRY_DIR,
    activate_ensemble,
    activate_model,
    ensemble_names,
    has_q1_for_base,
    promotion_gate_rows,
    registered_files,
    registry_rows,
    rollback_active_ensemble,
    rollback_model,
    train_challenger,
)
from .odds_source import KEY_ENV as ODDS_KEY_ENV
from .odds_step import check as check_odds_source
from .q1_comparison import gate_settings
from .q1_market import q1_settings
from .rare import write_views as write_rare_views
from .source_state import estimate_full_requests, read_catalogue
from .training_games import ConfirmationNeeded
from .v40_daily_view import write_daily_ensemble_view
from .v40_live import mark_slate_stale
from .v41_market import counted_from, market_settings, market_step

OPERATIONS = {
    "daily": "Daily Update",
    "manual": "Import Manual Results",
    "force": "Force API Refresh",
    "full": "Full Data Refresh",
    "rebuild": "Rebuild Team Ratings",
    "train": "Train New Model",
    "evaluate": "Evaluate Models",
    "model": "Change Active Model",
    "backup": "Backup Database",
    "resolve": "Resolve Result Conflict",
    "key": "Check API Key",
    "train-ensemble": "Train Ensemble Candidate",
    "evaluate-ensemble": "Evaluate Ensemble Models",
    "market": "Import Market Lines",
    "q1": "Import Q1 Inputs",
    "fit-q1": "Fit Q1 Model",
    "train-q1": "Train Q1 Challenger",
    "evaluate-q1": "Evaluate Q1 Models",
    "model-q1": "Change Active Q1 Model",
    "odds-check": "Check Closing Line Source",
}
ENSEMBLE_OPERATIONS = {"train-ensemble", "evaluate-ensemble"}
MARKET_OPERATIONS = {"market"}
Q1_OPERATIONS = {"q1", "fit-q1", "train-q1", "evaluate-q1", "model-q1"}
Q1_GATE_OPERATIONS = {"evaluate-q1", "model-q1"}
MENU_TITLE = "NBA Win Estimator"
NO_MARKET_INPUTS = "Import Market Lines needs the inputs saved in the app"
NO_Q1_INPUTS = "Import Q1 Inputs needs the inputs saved in the app"
DATA_REFRESH_OPERATIONS = {OPERATIONS[operation] for operation in ("daily", "force", "full")}
# These take their parameters from a per-run request the app writes.
APP_ONLY_OPERATIONS = ("model", "model-q1", "force", "resolve")
# These read what is stored and need no slate, so they also run before opening night and after 1 July.
ALL_YEAR_OPERATIONS = {"backup", "rebuild", "evaluate", "evaluate-ensemble", "evaluate-q1", "odds-check"}
Q1_LABELS = {OPERATIONS[operation] for operation in Q1_OPERATIONS}


def _integer(values: dict, key: str, default: int | None, *, lower: int, upper: int) -> int | None:
    value = values.get(key)
    if value in (None, ""):
        return default
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError(f"{key.replace('_', ' ').capitalize()} must be an integer from {lower} to {upper}")
    return value


def _refresh_date(value: object) -> date:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Enter a complete date")
    return date.fromisoformat(value.strip())


def training_settings(values: dict) -> dict:
    """Validate the controls the launcher actually supports."""
    settings = {
        "start_season": _integer(values, "start_season", None, lower=2019, upper=SUPPORTED_SEASON),
        "end_season": _integer(values, "end_season", None, lower=2019, upper=SUPPORTED_SEASON),
        "review_after": _integer(values, "review_after", 100, lower=1, upper=10000),
        "train_after": _integer(values, "train_after", 400, lower=1, upper=10000),
    }
    if settings["review_after"] > settings["train_after"]:
        raise ValueError("The review threshold must not exceed the training threshold")
    if settings["start_season"] and settings["end_season"] and settings["start_season"] > settings["end_season"]:
        raise ValueError("Select ordered season end years")
    window = values.get("window") or "Expanding"
    auto = values.get("auto_train") or "Off"
    if window not in {"Expanding", "Rolling"} or auto not in {"On", "Off"}:
        raise ValueError("Select Expanding or Rolling and Auto Train On or Off")
    if (values.get("elo_variant") or "E0") != "E0" or (values.get("model_family") or "Ridge") != "Ridge":
        raise ValueError("E0 and Ridge are the verified training options")
    settings.update(
        window_seasons=_integer(values, "rolling_seasons", 4, lower=1, upper=9) if window == "Rolling" else None,
        elo_variant="E0", auto_train=auto == "On",
    )
    return settings


def market_payload(market: dict | None) -> dict | None:
    """Validate saved market controls; an invalid value is reported without blocking Daily Update."""
    if market is None:
        return None
    try:
        return {"settings": market_settings(market.get("controls")), "entries": market.get("entries", [])}
    except ValueError as error:
        return {"error": f"Market settings: {error}", "entries": []}


def q1_payload(q1: dict | None) -> dict | None:
    """Validate saved Q1 controls; an invalid value is reported without blocking Daily Update.

    Pricing settings and gate settings are validated separately: invalid gate settings stop only Evaluate Q1
    Models and Change Active Q1 Model.
    """
    if q1 is None:
        return None
    controls = q1.get("controls") or {}
    try:
        payload = {"settings": q1_settings(controls), "entries": q1.get("entries", [])}
    except ValueError as error:
        payload = {"error": f"Q1 settings: {error}", "entries": []}
    try:
        payload["gate"] = gate_settings(controls)
    except ValueError as error:
        payload["gate_error"] = f"Q1 gate settings: {error}"
    return payload


def _q1_context(data_dir: Path, day: date, moment: datetime):
    """The registered Q1 models without labels or player boxes, for imports and evaluations."""
    from .model_registry import (
        active_q1,
        load_q1_challenger,
        load_q1_model,
        pricing_base,
    )
    from .q1_live import Q1Context, unfitted

    context = Q1Context()
    try:
        context.base = pricing_base(data_dir, day, as_of=moment)  # First: it holds also when the model file is damaged.
        context.model = load_q1_model(data_dir, day, as_of=moment)
        context.unfitted = unfitted(context.model, context.base)
    except (OSError, ValueError):
        context.messages.append("The registered Q1 model could not be verified.")
    try:
        context.challenger = load_q1_challenger(data_dir, day, as_of=moment)
    except (OSError, ValueError):
        context.messages.append("The registered Q1 Challenger could not be verified.")
    try:
        context.active = active_q1(data_dir)
    except (OSError, ValueError) as error:
        context.messages.append(f"The active Q1 model could not be read; B0 prices the lines. {error}")
    return context


def evaluate_q1(data_dir: Path, day: date, q1: dict | None, *, now: datetime | None = None) -> dict:
    """Rewrite every Q1 export from a read-only journal view: no Q1 score, input or forecast is recorded."""
    from .q1_comparison import GateSettings, write_comparison
    from .q1_live import stored_core
    from .q1_market import payload_settings, registry_loader, write_q1_views

    moment = now or datetime.now(UTC)
    output = data_dir / CURRENT_OUTPUT
    snapshot = read_snapshot(output / "forecast_ledger.sqlite3", now=moment)
    context = _q1_context(data_dir, day, moment)
    counts = write_q1_views(output, snapshot, now=moment, load=registry_loader(data_dir), core=stored_core(output),
                            message=context.message, active=context.active, settings=payload_settings(q1),
                            base=context.base, start=counted_from(data_dir))
    gate = (q1 or {}).get("gate") or GateSettings()
    counts.update(write_comparison(output, snapshot, data_dir, now=moment, gate=gate))
    return {**counts, "q1_model": context.model.model_version if context.model else "",
            "q1_challenger": context.challenger.model_version if context.challenger else "",
            "q1_message": context.message, "q1_min_games": gate.min_games, "q1_margin": gate.margin}


def _q1_reason(q1_controls: dict, controls: dict, default: str) -> str:
    return _scrub(str(q1_controls.get("reason") or controls.get("reason") or "")).strip() or default


def _write_q1_registry(data_dir: Path) -> None:
    from .model_registry import Q1_REGISTRY_COLUMNS, q1_registry_rows
    from .q1_comparison import REGISTRY_FILE

    write_csv(data_dir / CURRENT_OUTPUT / REGISTRY_FILE, Q1_REGISTRY_COLUMNS, q1_registry_rows(data_dir))


def _q1_operation(data_dir: Path, operation: str, day: date, q1: dict | None, controls: dict,
                  *, confirmed: bool) -> tuple[str, dict]:
    """Import typed Q1 inputs offline; fit B0 or train the Challenger; evaluate; or change the active Q1 model."""
    from .q1_live import q1_step

    output = data_dir / CURRENT_OUTPUT
    q1_controls = (controls.get("_q1") or {}).get("controls") or {}
    if operation in Q1_GATE_OPERATIONS and (q1 or {}).get("gate_error"):
        raise ValueError(q1["gate_error"])
    if operation == "fit-q1":
        from .q1_operational import fit_from_data

        fitted = fit_from_data(data_dir, reason=_q1_reason(q1_controls, controls, "Operational Q1 fit"),
                               download=not controls.get("_offline"),
                               accepted=str(q1_controls.get("accept") or controls.get("accept") or ""))
        _write_q1_registry(data_dir)
        sources = ", ".join(f"{name} {games}" for name, games in fitted["residual_sources"].items())
        message = (f'{fitted["model_version"]} registered with {fitted["games"]} games through '
                   f'{fitted["training_cutoff"]}. Residual games: {sources}')
        if fitted["skipped_sources"]:
            message += ". Not priced: " + ", ".join(fitted["skipped_sources"])
        revision = (fitted.get("replay") or {}).get("revision")
        if fitted.get("confirmed"):
            message += f'. Confirmed: {". ".join(fitted["confirmed"])}'
        elif revision and revision["changed_games"]:
            message += (f'. Later box-score revisions move {revision["changed_games"]} of {revision["games"]} ensemble '
                        f'totals, by at most {revision["max_abs_total"]:.4f} points')
        return message + ". Run Daily Update to issue Q1 forecasts with it.", {"q1_model": fitted["model_version"]}
    if operation == "train-q1":
        from .q1_challenger import fit_from_data as train_challenger_q1

        trained = train_challenger_q1(data_dir, reason=_q1_reason(q1_controls, controls, "Q1 Challenger training"),
                                      download=not controls.get("_offline"))
        _write_q1_registry(data_dir)
        message = (f'{trained["model_version"]} registered as a shadow Challenger with {trained["games"]} games '
                   f'through {trained["training_cutoff"]}, alpha {trained["alpha"]:g}, '
                   f'{trained["residual_games"]} season-ahead residual games. Active Q1 model: '
                   f'{trained["active_q1"]}. Run Daily Update to issue Challenger forecasts.')
        return message, {"q1_challenger": trained["model_version"], "q1_active_model": trained["active_q1"]}
    if operation == "evaluate-q1":
        result = evaluate_q1(data_dir, day, q1)
        message = (f'{result["q1_comparison_games"]} common Q1 games scored. Gate: {result["q1_gate_status"]} '
                   f'(N {result["q1_min_games"]}, M {result["q1_margin"]:g})')
        return message, result
    if operation == "model-q1":
        return _change_q1_model(data_dir, day, q1, q1_controls, controls, confirmed=confirmed)
    if q1 is None:
        raise ValueError(NO_Q1_INPUTS)
    if q1.get("error"):
        raise ValueError(q1["error"])
    moment = datetime.now(UTC)
    context = _q1_context(data_dir, day, moment)
    result = q1_step(data_dir, output, context, q1=q1, observations=(), games=(), issued=None, now=moment,
                     backup_dir=data_dir / "backups")
    result.update(matchups_step(data_dir, output, build=False))  # Newly typed statuses change the player forecasts.
    result.update(write_rare_views(data_dir, output))
    message = (f'{result["q1_inputs_recorded"]} Q1 input revisions recorded, {result["q1_input_issues"]} input '
               f'issues, {result["q1_settled_lines"]} settled Q1 lines')
    return message + _failed_steps(result), result


def _change_q1_model(data_dir: Path, day: date, q1: dict | None, q1_controls: dict, controls: dict,
                     *, confirmed: bool) -> tuple[str, dict]:
    """Activate a Challenger that passes the non-inferiority gate now, or roll back to the previous Q1 Champion."""
    from .model_registry import activate_q1_model, rollback_q1_model
    from .q1_comparison import (
        GateSettings,
        promotion_evidence,
        promotion_rows,
        registered_challengers,
    )

    model_id = str(q1_controls.get("model_id") or "").strip()
    reason = _q1_reason(q1_controls, controls, "")
    if not reason:
        raise ValueError("Enter a Q1 operation reason before changing the active Q1 model")
    if model_id.upper() == "ROLLBACK":
        row = rollback_q1_model(data_dir, approved=confirmed, reason=reason)
    else:
        moment = datetime.now(UTC)
        gate = (q1 or {}).get("gate") or GateSettings()
        challengers, active, _ = registered_challengers(data_dir)
        snapshot = read_snapshot(data_dir / CURRENT_OUTPUT / "forecast_ledger.sqlite3", now=moment)
        evidence = promotion_evidence(promotion_rows(snapshot, challengers, active, gate, as_of=moment), model_id)
        row = activate_q1_model(data_dir, model_id, evidence=evidence, approved=confirmed, reason=reason)
    result = evaluate_q1(data_dir, day, q1)
    return f'Active Q1 model is now {row["model_version"]}. Run Daily Update to price lines with it.', result


def backup_bundle(data_dir: Path) -> Path:
    """Copy the journal, the models, the app's inputs, my bets, the player forecasts and the season simulation to a new
    folder under data/backups, with checksums.

    The inputs are the JSON files under data/inputs: the input source, the settings, the lines and flags of each
    NBA date and the manual scores. A data directory without data/inputs is backed up without them, and one without
    data/bets/bets.sqlite3, data/matchups/matchups.sqlite3, data/market/market.sqlite3 or data/season/season.sqlite3
    without that file. Every registered model file is compared with its registered checksum; the receipt lists what is missing or damaged under ``problems``, a private
    file that could not be copied too, and everything else is saved all the same. If a step fails, the new folder is
    removed again, so every folder this writes has a receipt.
    """
    ledger = data_dir / CURRENT_OUTPUT / "forecast_ledger.sqlite3"
    started = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    backup = data_dir / "backups" / f"journal_and_models_{started}"
    backup.mkdir(parents=True, exist_ok=False)
    try:
        copied = [_sqlite_backup(ledger, backup / ledger.name)]
        inputs = app_inputs.inputs_dir(data_dir)
        files = [data_dir / MODEL_PARAMETERS, *(data_dir / REGISTRY_DIR).rglob("*.json"),
                 *(sorted(inputs.rglob("*.json")) if inputs.is_dir() else ())]
        for source in files:
            if not source.is_file():
                continue
            target = backup / source.relative_to(data_dir)
            target.parent.mkdir(parents=True, exist_ok=True)
            copy2(source, target)
            copied.append(target)
        problems = []
        for source, store in ((bets_store.bets_path(data_dir), bets_store),
                              (matchups_store.store_path(data_dir), matchups_store),
                              (market_store.store_path(data_dir), market_store),
                              (season_store.store_path(data_dir), season_store)):
            if not source.is_file():
                continue
            target = backup / source.relative_to(data_dir)
            try:
                store.backup(source, target)
                copied.append(target)
            except ValueError as error:  # One damaged private file must not cost the backup of the journal.
                rmtree(target.parent, ignore_errors=True)
                problems.append(f"{source.relative_to(data_dir).as_posix()}: not saved. {error}")
        checksums = {file.relative_to(backup).as_posix(): hashlib.sha256(file.read_bytes()).hexdigest()
                     for file in copied}
        _write_json(backup / "receipt.json", {
            "created_at_utc": utc_text(datetime.now(UTC)), "sha256": checksums,
            "problems": [*_model_problems(data_dir, checksums), *problems],
        })
    except BaseException:
        # A failed backup leaves no folder that could be mistaken for a backup; the folder was created above.
        rmtree(backup, ignore_errors=True)
        raise
    return backup


def _model_problems(data_dir: Path, saved: Mapping[str, str]) -> list[str]:
    """Which registered model files the backup lacks, or holds with another content than was registered."""
    problems = [] if MODEL_PARAMETERS in saved else [f"{MODEL_PARAMETERS} is missing"]
    registry, artifacts = (REGISTRY_DIR / "registry.json").as_posix(), f"{REGISTRY_DIR.as_posix()}/artifacts/"
    if registry not in saved:
        # Without any model file nothing was ever registered: the data directory holds only the v3 benchmark.
        return [*problems, f"{registry} is missing"] if any(name.startswith(artifacts) for name in saved) else problems
    try:
        registered = registered_files(data_dir)
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        return [*problems, f"{registry} is damaged ({error})"]
    return [*problems, *(f"{name} is {'damaged' if name in saved else 'missing'}"
                         for name, checksum in registered.items() if saved.get(name) != checksum)]


def _backup(data_dir: Path) -> tuple[str, dict]:
    folder = backup_bundle(data_dir)
    problems = json.loads((folder / "receipt.json").read_bytes())["problems"]
    if not problems:
        return f"Verified backup saved in {folder.relative_to(data_dir)}", {}
    return (f"Backup saved in {folder.relative_to(data_dir)}, but it is not complete: {'; '.join(problems)}. "
            "Everything else is in it. Restore the missing file from an earlier backup", {"backup_problems": problems})


def _scrub(message: str) -> str:
    for name in (API_KEY_ENV, ODDS_KEY_ENV):
        if key := os.environ.get(name, "").strip():
            message = message.replace(key, "[redacted]").replace(quote_plus(key), "[redacted]")
    return message


def _record(output: Path, label: str, status: str, message: str, usage: RequestUsage,
            started: float, details: dict | None, held: dict[Path, bytes]) -> None:
    """Store how the operation ended and print it. ``held`` holds the exports another program has open."""
    locked = write_held(held)
    if locked:
        message, status = message.rstrip(".") + _locked_text(locked), "Error" if status == "Error" else "Review"
    log_path = output / "operations_log.json"
    entries = json.loads(log_path.read_bytes())["operations"] if log_path.is_file() else []
    entry = {
        "completed_at_utc": utc_text(datetime.now(UTC)), "operation": label, "status": status,
        "message": _scrub(message), "api_attempts": usage.attempts, "cache_hits": usage.cache_hits,
        "rate_limited": usage.rate_limited, "elapsed_seconds": round(time.monotonic() - started, 2),
    }
    entries = [entry, *entries[:49]]
    _write_json(log_path, {"operations": entries})
    write_csv(output / "operation_log.csv", OPERATION_COLUMNS, entries)
    prior = output / "control_details.json"
    values = json.loads(prior.read_bytes()) if prior.is_file() else {}
    if details:
        if "q1_inputs_recorded" in details:  # A finished Q1 step: an earlier failure is over.
            values.pop("q1_error", None)
        for name in FAILED_STEPS if label == OPERATIONS["daily"] else ("rare_error",) if "rare_written" in details else ():
            values.pop(name, None)  # This run did these steps again, so an earlier failure is over.
        values.update({name: value for name, value in details.items() if name != "rare_written"})
    answered = label == OPERATIONS["train"] and status != "Error" and values.pop("training_question", None) is not None
    if label in DATA_REFRESH_OPERATIONS:
        values["refresh_stale"] = status == "Error" or bool(details and details.get("message"))
    if details or answered or label in DATA_REFRESH_OPERATIONS:
        _write_json(prior, values)
    model = values.get("model", {})
    latest_training = values.get("latest_training", model)
    learning = values.get("learning", {})
    completeness = "Stale" if values.get("refresh_stale") else (
        "Check conflicts or pending earlier results" if values.get("conflicts") or values.get("message") or (
            values.get("game_warnings")) else
        "Verified through " + values["source_through"] if values.get("source_through") else "No verified update"
    )
    summary = {
        "Last Operation": label,
        "Operation Status": status,
        "Message": entry["message"],
        "Active Model": model.get("model_version", "v3"),
        "Last Training UTC": latest_training.get("trained_at_utc"),
        "Training Games": latest_training.get("observations"),
        "Last Trained Model": latest_training.get("model_version"),
        "Active Model Training Games": model.get("observations"),
        "New Eligible Training Games": learning.get("new_eligible_history"),
        "New Settled Champion Forecasts": learning.get("new_settlements"),
        "Issued Forecasts": values.get("issued_forecasts"),
        "Settled Forecasts": values.get("settled_forecasts"),
        "Last Verified API Update UTC": values.get("results_and_schedule_observed_at_utc"),
        "Requests This Operation": usage.attempts,
        "HTTP 429 This Operation": usage.rate_limited,
        "Elo Through NBA Date": values.get("elo_through"),
        "Data Completeness": completeness,
        "Result Conflicts": values.get("conflicts"),
        "Training Readiness": (
            "Candidate training threshold reached" if learning.get("historical_training_due") else
            "Review due" if learning.get("historical_review_due") or learning.get("review_due") else
            "Collecting eligible games"
        ),
    }
    if values.get("game_warnings"):
        summary["Games To Check"] = "; ".join(values["game_warnings"])
    if values.get("game_notes"):
        summary["Games Changed"] = "; ".join(values["game_notes"])
    # Up to v5.4.0 the name of the Active ensemble was kept under "ensemble_candidate".
    active_ensemble = values.get("active_ensemble", values.get("ensemble_candidate"))
    if values.get("ensemble_status") or active_ensemble:
        summary.update({
            "Ensemble Status": values.get("ensemble_status"),
            "Active Ensemble": active_ensemble or "None",
            "Ensemble Candidate": values.get("gate_candidate"),
            "Ensemble Forecasts On Slate": values.get("ensemble_forecasts"),
            "Fallback Games On Slate": values.get("ensemble_fallback_games"),
            "Team Box Scores Through NBA Date": values.get("advanced_through_nba_date"),
            "Team Box Score Snapshot Observed UTC": values.get("advanced_observed_at_utc"),
            "Team Box Score Freshness": values.get("team_box_status"),
            "New Eligible Ensemble Training Games": values.get("ensemble_new_eligible_games"),
            "Ensemble Training Readiness": values.get("ensemble_training_readiness"),
        })
    if "market_lines_stored" in values or "market_line_issues" in values:
        summary.update({
            "Market Lines Recorded": values.get("market_lines_recorded"),
            "Market Line Issues": values.get("market_line_issues"),
            "Settled Market Lines": values.get("settled_market_lines"),
            "Stale Market Lines": values.get("stale_market_lines"),
        })
    write_csv(output / "control_status.csv", CONTROL_COLUMNS, [
        {"item": label, "value": value} for label, value in summary.items()
    ])
    if label in Q1_LABELS or (details and any(key.startswith("q1_") for key in details)):
        q1_summary = {
            "Last Q1 Operation": label,
            "Operation Status": status,
            "Message": entry["message"],
            "Active Q1 Model": values.get("q1_active_model") or "B0",
            "B0 Model": values.get("q1_model") or "None registered",
            "Q1 Challenger": values.get("q1_challenger") or "None registered",
            "Q1 Status": values.get("q1_error") or values.get("q1_message") or "Ready",
            "Q1 Forecasts On Slate": values.get("q1_forecasts_issued"),
            "Q1 Fallback Forecasts": values.get("q1_fallback_forecasts"),
            "Challenger Forecasts On Slate": values.get("q1_challenger_issued"),
            "Q1 Inputs Recorded": values.get("q1_inputs_recorded"),
            "Q1 Input Issues": values.get("q1_input_issues"),
            "Q1 Inputs With Stale Forecasts": values.get("q1_stale_inputs"),
            "Settled Q1 Lines": values.get("q1_settled_lines"),
            "Q1 Result Conflicts": values.get("q1_conflicts"),
            "Core Lists Through NBA Date": values.get("q1_core_through"),
            "Team Box Score Freshness": values.get("team_box_status"),
            "Common Q1 Games Scored": values.get("q1_comparison_games"),
            "Q1 Gate Status": values.get("q1_gate_status"),
        }
        write_csv(output / "q1_control_status.csv", CONTROL_COLUMNS, [
            {"item": key, "value": value} for key, value in q1_summary.items()
        ])
    text = entry["message"]
    if late := [path for path in write_held(held) if path not in locked]:
        # The files that store this message could not be written: at least the line on the screen names them.
        text, status = text.rstrip(".") + _locked_text(late), "Error" if status == "Error" else "Review"
    print(f"{status} | {text} | API requests {usage.attempts}")


FAILED_STEPS = ("drift_error", "ensemble_gate_error", "t2_error", "matchups_error", "notes_error", "odds_error",
                "season_error", "rare_error", "second_copy_error",  # Steps that fail without stopping an update.
                "training_question")  # No failure: what Daily Update by itself left for me to decide.


def _failed_steps(result: Mapping) -> str:
    return "".join(f". {result[name]}" for name in FAILED_STEPS if result.get(name))


def _locked_text(paths: Iterable[Path]) -> str:
    """Name the exports another program has open. The journal holds everything they show."""
    names = [path.name for path in paths]
    if not names:
        return ""
    several = len(names) > 1
    return (f". Not written, because another program has {'them' if several else 'it'} open: {', '.join(names)}. "
            f"Close {'them' if several else 'it'} there and run the operation again. The journal is complete")


def _dispatch(data_dir: Path, operation: str, day: date, controls: dict, entries: list[dict],
              *, confirmed: bool) -> tuple[str, dict]:
    settings = training_settings(controls)
    settings["ensemble_enabled"] = controls.get("_ensemble", False)
    market = market_payload(controls.get("_market")) if settings["ensemble_enabled"] else None
    if market is not None and controls.get("_closing"):
        market["closing"] = list(controls["_closing"])
    q1 = q1_payload(controls.get("_q1"))
    if market is not None and operation == "daily":
        settings["market"] = market
    if q1 is not None and operation == "daily" and settings["ensemble_enabled"]:
        settings["q1"] = q1
    output = data_dir / CURRENT_OUTPUT
    ledger = output / "forecast_ledger.sqlite3"
    if operation == "odds-check":
        return check_odds_source(data_dir, output)
    if operation in Q1_OPERATIONS:
        return _q1_operation(data_dir, operation, day, q1, controls, confirmed=confirmed)
    if operation in MARKET_OPERATIONS:
        if market is None:
            raise ValueError(NO_MARKET_INPUTS)
        if market.get("error"):
            raise ValueError(market["error"])
        result = market_step(data_dir, output, market, backup_dir=data_dir / "backups")
        result.update(write_rare_views(data_dir, output))
        write_daily_ensemble_view(output, read_snapshot(ledger))
        message = (f'{result["market_lines_recorded"]} market line revisions recorded, '
                   f'{result["market_line_issues"]} line issues, {result["settled_market_lines"]} settled lines')
        if result.get("closing_lines_recorded") or result.get("closing_line_issues"):
            message += (f'. {result.get("closing_lines_recorded", 0)} closing lines recorded, '
                        f'{result.get("closing_line_issues", 0)} closing-line issues')
        return message + _failed_steps(result), result
    if operation in {"daily", "manual", "force", "full", "rebuild", "resolve"}:
        q1_conflict = str(((controls.get("_q1") or {}).get("controls") or {}).get("conflict_id") or "").strip()
        if operation == "resolve" and q1_conflict:
            # A filled Q1 conflict ID selects a Q1 source decision; the full-game conflict cells are not used.
            q1_controls = controls["_q1"]["controls"]
            resolve_q1_conflict(ledger, q1_conflict, prefer=str(q1_controls.get("conflict_preference") or ""),
                                reason=_q1_reason(q1_controls, controls, ""))
        elif operation == "resolve":
            resolve_result_conflict(
                ledger, str(controls.get("conflict_id") or ""),
                prefer=str(controls.get("conflict_preference") or "").lower(),
                reason=_scrub(str(controls.get("reason") or "")),
            )
        dates = None
        if operation == "force":
            dates = tuple(_refresh_date(controls.get(name)) for name in ("refresh_start", "refresh_end"))
        if operation == "full" and not confirmed:
            raise ValueError("Full Data Refresh requires confirmation after the page estimate")
        if controls.get("_unattended"):  # Nobody is there: a training that is due becomes a question.
            settings.update(auto_train=False, auto_train_ask=bool(settings.get("auto_train")))
        result = run_pipeline(
            data_dir, day, operation=operation if operation in {"daily", "force", "full"} else "offline",
            dates=dates, manual_entries=entries if operation in {"daily", "manual"} else (),
            settings=settings,
        )
        if operation == "daily":
            result.update(second_copy.step(data_dir, datetime.now(UTC)))
        message = result.get("message") or (
            f'{result["upcoming_forecasts"]} upcoming, {result["settled_forecasts"]} settled, '
            f'{result["conflicts"]} conflicts, {result["manual_issues"]} input issues'
        )
        for kind in ("game_warnings", "game_notes"):
            if result.get(kind):
                message += ". " + listing(result[kind])
        if result.get("learning_notice"):
            message += ". " + result["learning_notice"]
        if result.get("ensemble_status") and result["ensemble_status"] != result.get("message"):
            message += ". " + result["ensemble_status"]
        if result.get("ensemble_candidate_problem"):
            message += ". Candidate: " + result["ensemble_candidate_problem"]
        message += _failed_steps(result)
        for text in (*result.get("roster_ended", ()), result.get("odds_message"), result.get("second_copy")):
            message = f"{message.rstrip('.')}. {text}" if text else message
        if result.get("market_error"):
            message += ". " + result["market_error"]
        elif result.get("market_lines_recorded") or result.get("market_line_issues"):
            message += (f'. {result.get("market_lines_recorded", 0)} market line revisions recorded, '
                        f'{result.get("market_line_issues", 0)} line issues')
        if result.get("closing_lines_recorded") or result.get("closing_line_issues"):
            message += (f'. {result.get("closing_lines_recorded", 0)} closing lines recorded, '
                        f'{result.get("closing_line_issues", 0)} closing-line issues')
        if result.get("q1_error"):
            message += ". " + result["q1_error"]
        elif result.get("q1_inputs_recorded") or result.get("q1_input_issues"):
            message += (f'. {result.get("q1_inputs_recorded", 0)} Q1 input revisions recorded, '
                        f'{result.get("q1_input_issues", 0)} Q1 input issues')
        if operation == "daily" and controls.get("_leftovers"):
            message = f'{message.rstrip(".")}. {controls["_leftovers"]}'
        if operation in {"force", "full"}:
            message += ". Run Daily Update to issue new forecasts."
        return message, result
    if operation == "backup":
        return _backup(data_dir)

    frozen = load_frozen_model(data_dir)
    details = {}
    if operation in ENSEMBLE_OPERATIONS:
        from .v40_workflow import evaluate_ensemble, train_ensemble

        current = registry_rows(data_dir, frozen_v3=frozen)
        champion = next(row["model_version"] for row in current if row["is_active"])
        if operation == "train-ensemble":
            notice = train_ensemble(data_dir, day, window_seasons=settings["window_seasons"],
                                    recipe=str(controls.get("recipe") or DEFAULT_RECIPE),
                                    reason=_scrub(str(controls.get("reason") or "")).strip(),
                                    accepted=str(controls.get("accept") or ""))
            evaluate_ensemble(data_dir, champion=champion)
        else:
            notice = evaluate_ensemble(data_dir, champion=champion)
    elif operation == "model":
        model_id = str(controls.get("model_id") or "").strip()
        reason = _scrub(str(controls.get("reason") or ""))
        if model_id.upper() in {"ROLLBACK SHADOW", "ROLLBACK SHADOW WITHOUT Q1"}:
            without_q1 = model_id.upper().endswith("WITHOUT Q1")
            version = rollback_active_ensemble(data_dir, day, approved=confirmed, reason=reason,
                                               without_q1=without_q1)
            notice = f"Active ensemble restored to {version}" if version else "No Active ensemble after rollback"
            if version and without_q1 and not has_q1_for_base(data_dir, version):
                notice += ". Q1 has no forecasts and no prices until 16 Fit Q1 Model fits a B0 on this base"
            details.update(ensemble_status=notice)
        elif ENSEMBLE_VERSION.fullmatch(model_id):
            activate_ensemble(data_dir, model_id, day, approved=confirmed, reason=reason)
            notice = f"{model_id} is the Active ensemble for future forecasts"
            details.update(ensemble_status=notice)
        elif model_id.upper() == "ROLLBACK":
            rollback_model(data_dir, approved=confirmed, reason=reason)
            notice = "Model selection updated for future forecasts"
        else:
            journal = read_snapshot(ledger)
            activate_model(data_dir, model_id, forecasts=journal.forecasts, results=journal.results,
                           approved=confirmed, reason=reason)
            notice = "Model selection updated for future forecasts"
    else:
        games, cutoff, provenance = history_for_learning(data_dir)
        if operation == "train":
            candidate = train_challenger(
                data_dir, games, training_cutoff=cutoff, start_season=settings["start_season"],
                end_season=settings["end_season"], window_seasons=settings["window_seasons"],
                elo_variant=settings["elo_variant"], provenance=provenance,
                reason=_scrub(str(controls.get("reason") or "")).strip() or "Manual candidate training",
            )
            samples = candidate["training"]["observations"]
            notice = f'{candidate["model_version"]} registered with {samples} training games'
            if candidate["validation"].get("observations", 0) < 100:
                notice += ". Small validation sample. Treat scores as preliminary."
            journal = read_snapshot(ledger)
            prior_registry = registry_rows(data_dir, frozen_v3=frozen)
            details["learning"] = write_learning_exports(
                output, forecasts=journal.forecasts, results=journal.results, as_of=datetime.now(UTC),
                champion_version=next(row["model_version"] for row in prior_registry if row["is_active"]),
                training_cutoff=candidate["training"]["cutoff"], review_after=settings["review_after"],
                train_after=settings["train_after"], history=games,
            )
        else:
            from .v32_experiment import evaluate_models

            evaluate_models(data_dir, games, frozen, through=cutoff, provenance=provenance)
            notice = "Chronological model comparison saved under data/exports/v32"
    registry = registry_rows(data_dir, frozen_v3=frozen)
    write_csv(output / "model_registry.csv", REGISTRY_COLUMNS, registry)
    journal = read_snapshot(ledger)
    write_csv(output / PROMOTION_GATE_FILE, PROMOTION_GATE_COLUMNS, promotion_gate_rows(
        data_dir, forecasts=journal.forecasts, results=journal.results, as_of=datetime.now(UTC)))
    return notice, {
        **details, **ensemble_names(registry), "model": next(row for row in registry if row["is_active"]),
        "latest_training": max(registry, key=lambda row: row.get("trained_at_utc") or ""),
    }


def _menu_title() -> str:
    title = MENU_TITLE
    try:
        title.encode(getattr(sys.stdout, "encoding", None) or "utf-8")
    except (UnicodeEncodeError, LookupError):
        title = title.replace("\u00b7", "-")
    return title


def _select_menu() -> str | None:
    print(_menu_title())
    choices = list(OPERATIONS)
    for index, code in enumerate(choices, start=1):
        note = " (start it from the app)" if code in APP_ONLY_OPERATIONS else ""
        print(f"  {index:2}  {OPERATIONS[code]}{note}")
    print("   0  Exit")
    try:
        selected = int(input("Choose an operation [1] ").strip() or "1")
    except (ValueError, EOFError):
        raise ValueError("Enter the operation number from the menu") from None
    if not 0 <= selected <= len(choices):
        raise ValueError("Enter the operation number from the menu")
    return choices[selected - 1] if selected else None


def run_operation(data_dir: Path, operation: str, *, day: date, controls: dict,
                  entries: list[dict], confirmed: bool = False) -> int:
    started = time.monotonic()
    output = data_dir / CURRENT_OUTPUT
    with _locked(output / "update.lock"), track_requests() as usage, held_exports() as held:
        try:
            message, details = _dispatch(data_dir, operation, day, controls, entries, confirmed=confirmed)
        except Exception as error:
            expected = isinstance(error, (OSError, sqlite3.Error, ValueError, BadZipFile))
            if not expected:  # A fault in the code. Its place is for the run log, its status for everyone.
                print(_scrub(traceback.format_exc()), file=sys.stderr)
            if OPERATIONS[operation] in DATA_REFRESH_OPERATIONS:
                mark_daily_stale(output, day)
                if controls.get("_ensemble"):
                    mark_slate_stale(output, day)
            details = {"ensemble_status": "Stale. See the latest operation error."} if controls.get("_ensemble") and (
                OPERATIONS[operation] in DATA_REFRESH_OPERATIONS
            ) else None
            message = str(error) if expected else f"Unexpected error, {type(error).__name__}: {error}"
            if isinstance(error, ConfirmationNeeded):
                _write_json(output / app_inputs.CONFIRMATION_FILE, {
                    "format": app_inputs.FORMAT, "operation": operation, "code": error.code, "lines": error.lines,
                    "asked_at_utc": utc_text(datetime.now(UTC))})
            _record(output, OPERATIONS[operation], "Error", message, usage, started, details, held)
            return 1
        review = ("message", "conflicts", "manual_issues", "learning_notice", "ensemble_fallback_games",
                  "market_line_issues", "closing_line_issues", "q1_input_issues", "q1_conflicts", "q1_error",
                  "team_box_stale", "ensemble_candidate_problem", "game_warnings", "backup_problems", "odds_check_failed",
                  *FAILED_STEPS)
        status = "Review" if any(details.get(key) for key in review) else "Success"
        if app_inputs.open_confirmation(data_dir, operation):  # Answered: this operation has ended without it.
            _write_json(output / app_inputs.CONFIRMATION_FILE, {"format": app_inputs.FORMAT, "operation": ""})
        _record(output, OPERATIONS[operation], status, message, usage, started, details, held)
    return 0


def _app_controls(data_dir: Path, operation: str, request: dict | None) -> tuple[dict, list[dict]]:
    """The app's saved inputs, with the per-run parameters of the request."""
    if operation in APP_ONLY_OPERATIONS and request is None:
        raise ValueError(f"{OPERATIONS[operation]} takes its parameters from the app: start it from the app")
    if request is not None:
        if request.get("operation") != operation:
            raise ValueError("The operation request was written for another operation")
        app_inputs.validate_request(data_dir, request)
    controls, entries, market, q1 = app_inputs.read_app_inputs(data_dir, request)
    closing = app_inputs.read_closing_entries(data_dir)
    controls.update(_ensemble=True, _market=market, _q1=q1, _closing=closing)
    print(f"Input source: app ({app_inputs.inputs_dir(data_dir)}). Read {len(market['entries'])} total lines, "
          f"{len(q1['entries'])} Q1 input rows, {len(closing)} closing lines and {len(entries)} final scores.")
    return controls, entries


def main(argv: list[str], *, chosen: Callable[[str], None] = lambda operation: None, leftovers: str = "") -> None:
    """Run the operation of ``argv``. ``chosen`` hears the operation, which a menu choice decides only here. ``leftovers``
    is what the launcher found of an interrupted run; Daily Update repeats it in its summary."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("menu", *OPERATIONS), nargs="?", default="daily")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--offline", action="store_true",
                        help="Fit Q1 models from the player-box snapshots already saved, without downloading")
    parser.add_argument("--unattended", action="store_true", help="Daily Update by itself: train and confirm nothing")
    parser.add_argument("--date", type=date.fromisoformat, help="NBA Eastern date")
    parser.add_argument("--confirm", action="store_true", help="Confirm an explicitly requested full refresh or model change")
    parser.add_argument("--request", type=Path, help="Per-run parameters written by the local app")
    parser.add_argument("--recipe", choices=tuple(RECIPES),
                        help="Members of a new ensemble: five (M1-M4 and M5b, the default) or four (M1-M4)")
    parser.add_argument("--reason", help="Why a model is trained, for the model registry")
    parser.add_argument("--accept", help="The code of the list the last run showed, to confirm it")
    args = parser.parse_args(argv)
    try:
        if app_inputs.input_source(args.data_dir) != app_inputs.APP:
            raise ValueError("The input source is not the app. Switch it on the app's Data status page")
        request = app_inputs.read_request(args.request) if args.request else None
        operation = _select_menu() if args.operation == "menu" else args.operation
        if operation is None:
            return
        if args.unattended and operation != "daily":
            raise ValueError("Only Daily Update can run by itself")
        chosen(operation)
        if operation == "key":
            print("BALLDONTLIE key is configured." if os.environ.get(API_KEY_ENV, "").strip()
                  else "BALLDONTLIE key is missing.")
            return
        controls, entries = _app_controls(args.data_dir, operation, request)
        controls["_offline"] = args.offline
        controls["_unattended"] = args.unattended
        controls["_leftovers"] = leftovers
        controls["recipe"] = args.recipe or ((request or {}).get("values") or {}).get("recipe")
        controls.update({key: value for key, value in (("reason", args.reason), ("accept", args.accept)) if value})
        today = datetime.now(UTC).astimezone(LEAGUE_ZONE).date()
        day = args.date or today
        in_season = CALENDARS[SUPPORTED_SEASON].opening_day <= day <= date(SUPPORTED_SEASON, 7, 1)
        if not today <= day <= today + DAY or not (in_season or operation in ALL_YEAR_OPERATIONS):
            raise ValueError("Select today or tomorrow on the verified NBA Eastern calendar")
        confirmed = args.confirm
        if request is not None and operation in app_inputs.CONFIRMATION_WORDS:
            # The app asks for the typed word; it is checked here again, with the launcher's -Confirm.
            confirmed = args.confirm and request.get("confirmation") == app_inputs.CONFIRMATION_WORDS[operation]
            if not confirmed:
                print(f"Operation cancelled. Type {app_inputs.CONFIRMATION_WORDS[operation]} in the app to confirm.")
                raise SystemExit(1)
        if operation == "full":
            prior = read_catalogue(args.data_dir, args.data_dir / CURRENT_OUTPUT)
            estimate = estimate_full_requests(prior, day)
            print(f"Estimated BALLDONTLIE requests {estimate}. At 15-second spacing allow roughly {estimate / 4:.0f} minutes.")
            if not confirmed:
                confirmed = input("Type FULL to confirm ").strip() == "FULL"
        if operation == "model" and not confirmed:
            print(f'Confirm model selection {_scrub(str(controls.get("model_id") or "").strip()) or "(missing)"}')
            confirmed = input("Type CONFIRM to apply the model selection ").strip() == "CONFIRM"
        if operation == "model-q1" and not confirmed:
            selected = str(((controls.get("_q1") or {}).get("controls") or {}).get("model_id") or "").strip()
            print(f'Confirm Q1 model selection {_scrub(selected) or "(missing)"}')
            confirmed = input("Type CONFIRM to apply the Q1 model selection ").strip() == "CONFIRM"
        if operation in {"full", "model", "model-q1"} and not confirmed:
            print("Operation cancelled.")
            return
        result = run_operation(args.data_dir, operation, day=day, controls=controls,
                               entries=entries, confirmed=confirmed)
        raise SystemExit(result)
    except (OSError, sqlite3.Error, ValueError, BadZipFile, EOFError) as error:
        parser.exit(1, f"Control Panel error. {_scrub(str(error))}\n")


if __name__ == "__main__":
    sys.exit("Start operations with: python -m nba_win_estimator.launcher --operation CODE, or --menu")
