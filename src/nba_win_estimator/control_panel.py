"""Run the workbook's saved settings through one serialized local control panel."""

import argparse
import hashlib
import json
import os
import sqlite3
import time
from datetime import UTC, date, datetime
from pathlib import Path
from shutil import copy2
from zipfile import BadZipFile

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
from .forecast_ledger import (
    _sqlite_backup,
    read_snapshot,
    resolve_q1_conflict,
    resolve_result_conflict,
    utc_text,
    write_csv,
)
from .journal_views import CONTROL_COLUMNS, OPERATION_COLUMNS
from .learning_monitor import write_learning_exports
from .model_registry import (
    REGISTRY_COLUMNS,
    REGISTRY_DIR,
    activate_model,
    registry_rows,
    rollback_ensemble,
    rollback_model,
    train_challenger,
)
from .q1_market import q1_settings
from .source_state import estimate_full_requests, read_catalogue
from .v40_daily_view import write_daily_ensemble_view
from .v40_live import mark_slate_stale
from .v41_market import market_settings, market_step
from .workbook_input import (
    excel_date,
    read_market_inputs,
    read_q1_inputs,
    read_workbook_inputs,
)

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
}
ENSEMBLE_OPERATIONS = {"train-ensemble", "evaluate-ensemble"}
MARKET_OPERATIONS = {"market"}
Q1_OPERATIONS = {"q1", "fit-q1"}
DATA_REFRESH_OPERATIONS = {OPERATIONS[operation] for operation in ("daily", "force", "full")}


def _integer(values: dict, key: str, default: int | None, *, lower: int, upper: int) -> int | None:
    value = values.get(key)
    if value in (None, ""):
        return default
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError(f"{key.replace('_', ' ').capitalize()} must be an integer from {lower} to {upper}")
    return value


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
    """Validate saved Q1 controls; an invalid value is reported without blocking Daily Update."""
    if q1 is None:
        return None
    try:
        return {"settings": q1_settings(q1.get("controls")), "entries": q1.get("entries", [])}
    except ValueError as error:
        return {"error": f"Q1 settings: {error}", "entries": []}


def _q1_operation(data_dir: Path, operation: str, day: date, q1: dict | None, controls: dict) -> tuple[str, dict]:
    """Import typed Q1 inputs offline, or fit and register a new operational Q1 model."""
    from .model_registry import load_q1_model
    from .q1_live import Q1Context, q1_step
    from .q1_operational import fit_from_data

    output = data_dir / CURRENT_OUTPUT
    if operation == "fit-q1":
        reason = _scrub(str(controls.get("reason") or "")) or "Operational Q1 fit"
        fitted = fit_from_data(data_dir, reason=reason)
        frozen = load_frozen_model(data_dir)
        write_csv(output / "model_registry.csv", REGISTRY_COLUMNS, registry_rows(data_dir, frozen_v3=frozen))
        sources = ", ".join(f"{name} {games}" for name, games in fitted["residual_sources"].items())
        message = (f'{fitted["model_version"]} registered with {fitted["games"]} games through '
                   f'{fitted["training_cutoff"]}. Residual games: {sources}')
        if fitted["skipped_sources"]:
            message += ". Not priced: " + ", ".join(fitted["skipped_sources"])
        return message + ". Run Daily Update to issue Q1 forecasts with it.", {"q1_model": fitted["model_version"]}
    if q1 is None:
        raise ValueError("Import Q1 Inputs needs the v4.2 workbook with the Q1 Inputs sheet")
    if q1.get("error"):
        raise ValueError(q1["error"])
    moment = datetime.now(UTC)
    try:
        context = Q1Context(model=load_q1_model(data_dir, day, as_of=moment))
    except (OSError, ValueError):
        context = Q1Context(messages=["The registered Q1 model could not be verified."])
    result = q1_step(data_dir, output, context, q1=q1, observations=(), games=(), issued=None, now=moment,
                     backup_dir=data_dir / "backups")
    message = (f'{result["q1_inputs_recorded"]} Q1 input revisions recorded, {result["q1_input_issues"]} input '
               f'issues, {result["q1_settled_lines"]} settled Q1 lines')
    return message, result


def backup_bundle(data_dir: Path) -> Path:
    ledger = data_dir / CURRENT_OUTPUT / "forecast_ledger.sqlite3"
    started = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    backup = data_dir / "backups" / f"journal_and_models_{started}"
    backup.mkdir(parents=True, exist_ok=False)
    copied = [_sqlite_backup(ledger, backup / ledger.name)]
    models = [data_dir / MODEL_PARAMETERS, *(data_dir / REGISTRY_DIR).rglob("*.json")]
    for model in models:
        if not model.is_file():
            continue
        target = backup / model.relative_to(data_dir)
        target.parent.mkdir(parents=True, exist_ok=True)
        copy2(model, target)
        copied.append(target)
    _write_json(backup / "receipt.json", {
        "created_at_utc": utc_text(datetime.now(UTC)),
        "sha256": {file.relative_to(backup).as_posix(): hashlib.sha256(file.read_bytes()).hexdigest()
                   for file in copied},
    })
    return backup


def _scrub(message: str) -> str:
    key = os.environ.get(API_KEY_ENV, "").strip()
    return message.replace(key, "[redacted]") if key else message


def _record(output: Path, label: str, status: str, message: str, usage: RequestUsage,
            started: float, details: dict | None) -> None:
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
        values.update(details)
    if label in DATA_REFRESH_OPERATIONS:
        values["refresh_stale"] = status == "Error" or bool(details and details.get("message"))
    if details or label in DATA_REFRESH_OPERATIONS:
        _write_json(prior, values)
    model = values.get("model", {})
    latest_training = values.get("latest_training", model)
    learning = values.get("learning", {})
    completeness = "Stale" if values.get("refresh_stale") else (
        "Check conflicts or pending earlier results" if values.get("conflicts") or values.get("message") else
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
    if values.get("ensemble_status") or values.get("ensemble_candidate"):
        summary.update({
            "Ensemble Status": values.get("ensemble_status"),
            "Ensemble Candidate": values.get("ensemble_candidate"),
            "Ensemble Forecasts On Slate": values.get("ensemble_forecasts"),
            "Fallback Games On Slate": values.get("ensemble_fallback_games"),
            "Team Box Scores Through NBA Date": values.get("advanced_through_nba_date"),
            "Team Box Score Snapshot Observed UTC": values.get("advanced_observed_at_utc"),
            "New Eligible Ensemble Training Games": values.get("ensemble_new_eligible_games"),
            "Ensemble Training Readiness": values.get("ensemble_training_readiness"),
        })
    if "market_lines_stored" in values or "market_line_issues" in values:
        summary.update({
            "Market Lines Recorded": values.get("market_lines_recorded"),
            "Market Line Issues": values.get("market_line_issues"),
            "Settled Market Lines": values.get("settled_market_lines"),
        })
    if "q1_model" in values or "q1_input_issues" in values:
        summary.update({
            "Q1 Model": values.get("q1_model") or "None registered",
            "Q1 Status": values.get("q1_error") or values.get("q1_message") or "Ready",
            "Q1 Forecasts On Slate": values.get("q1_forecasts_issued"),
            "Q1 Fallback Forecasts": values.get("q1_fallback_forecasts"),
            "Q1 Inputs Recorded": values.get("q1_inputs_recorded"),
            "Q1 Input Issues": values.get("q1_input_issues"),
            "Settled Q1 Lines": values.get("q1_settled_lines"),
            "Q1 Result Conflicts": values.get("q1_conflicts"),
            "Core Lists Through NBA Date": values.get("q1_core_through"),
        })
    write_csv(output / "control_status.csv", CONTROL_COLUMNS, [
        {"item": label, "value": value} for label, value in summary.items()
    ])
    print(f'{status} | {entry["message"]} | API requests {usage.attempts}')


def _dispatch(data_dir: Path, operation: str, day: date, controls: dict, entries: list[dict],
              *, confirmed: bool) -> tuple[str, dict]:
    settings = training_settings(controls)
    settings["ensemble_enabled"] = controls.get("_ensemble", False)
    market = market_payload(controls.get("_market")) if settings["ensemble_enabled"] else None
    q1 = q1_payload(controls.get("_q1")) if settings["ensemble_enabled"] else None
    if market is not None and operation == "daily":
        settings["market"] = market
    if q1 is not None and operation == "daily":
        settings["q1"] = q1
    output = data_dir / CURRENT_OUTPUT
    ledger = output / "forecast_ledger.sqlite3"
    if operation in Q1_OPERATIONS:
        return _q1_operation(data_dir, operation, day, q1, controls)
    if operation in MARKET_OPERATIONS:
        if market is None:
            raise ValueError("Import Market Lines needs the v4.1 workbook with the Market Lines sheet")
        if market.get("error"):
            raise ValueError(market["error"])
        result = market_step(data_dir, output, market, backup_dir=data_dir / "backups")
        write_daily_ensemble_view(output, read_snapshot(ledger))
        message = (f'{result["market_lines_recorded"]} market line revisions recorded, '
                   f'{result["market_line_issues"]} line issues, {result["settled_market_lines"]} settled lines')
        return message, result
    if operation in {"daily", "manual", "force", "full", "rebuild", "resolve"}:
        q1_conflict = str(((controls.get("_q1") or {}).get("controls") or {}).get("conflict_id") or "").strip()
        if operation == "resolve" and q1_conflict:
            # A filled Q1 conflict ID selects a Q1 source decision; the full-game conflict cells are not used.
            q1_controls = controls["_q1"]["controls"]
            resolve_q1_conflict(ledger, q1_conflict, prefer=str(q1_controls.get("conflict_preference") or ""),
                                reason=_scrub(str(controls.get("reason") or "")))
        elif operation == "resolve":
            resolve_result_conflict(
                ledger, str(controls.get("conflict_id") or ""),
                prefer=str(controls.get("conflict_preference") or "").lower(),
                reason=_scrub(str(controls.get("reason") or "")),
            )
        dates = None
        if operation == "force":
            dates = tuple(date.fromisoformat(excel_date(controls.get(name)))
                          for name in ("refresh_start", "refresh_end"))
        if operation == "full" and not confirmed:
            raise ValueError("Full Data Refresh requires confirmation after the page estimate")
        result = run_pipeline(
            data_dir, day, operation=operation if operation in {"daily", "force", "full"} else "offline",
            dates=dates, manual_entries=entries if operation in {"daily", "manual"} else (),
            settings=settings,
        )
        message = result.get("message") or (
            f'{result["upcoming_forecasts"]} upcoming, {result["settled_forecasts"]} settled, '
            f'{result["conflicts"]} conflicts, {result["manual_issues"]} input issues'
        )
        if result.get("learning_notice"):
            message += ". " + result["learning_notice"]
        if result.get("ensemble_status"):
            message += ". " + result["ensemble_status"]
        if result.get("market_error"):
            message += ". " + result["market_error"]
        elif result.get("market_lines_recorded") or result.get("market_line_issues"):
            message += (f'. {result.get("market_lines_recorded", 0)} market line revisions recorded, '
                        f'{result.get("market_line_issues", 0)} line issues')
        if result.get("q1_error"):
            message += ". " + result["q1_error"]
        elif result.get("q1_inputs_recorded") or result.get("q1_input_issues"):
            message += (f'. {result.get("q1_inputs_recorded", 0)} Q1 input revisions recorded, '
                        f'{result.get("q1_input_issues", 0)} Q1 input issues')
        if operation in {"force", "full"}:
            message += ". Run Daily Update to issue new forecasts."
        return message, result
    if operation == "backup":
        return f"Verified backup saved in {backup_bundle(data_dir).relative_to(data_dir)}", {}

    frozen = load_frozen_model(data_dir)
    details = {}
    if operation in ENSEMBLE_OPERATIONS:
        from .v40_workflow import evaluate_ensemble, train_ensemble

        current = registry_rows(data_dir, frozen_v3=frozen)
        champion = next(row["model_version"] for row in current if row["is_active"])
        if operation == "train-ensemble":
            notice = train_ensemble(data_dir, day, window_seasons=settings["window_seasons"])
            evaluate_ensemble(data_dir, champion=champion)
        else:
            notice = evaluate_ensemble(data_dir, champion=champion)
    elif operation == "model":
        model_id = str(controls.get("model_id") or "").strip()
        reason = _scrub(str(controls.get("reason") or ""))
        if model_id.upper() == "ROLLBACK SHADOW":
            version = rollback_ensemble(data_dir, day, approved=confirmed, reason=reason)
            notice = f"Ensemble shadow restored to {version}" if version else "Ensemble shadow paused after rollback"
            details.update(ensemble_candidate=version or "", ensemble_status=notice)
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
                elo_variant=settings["elo_variant"], reason="Manual candidate training", provenance=provenance,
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
    return notice, {
        **details, "model": next(row for row in registry if row["is_active"]),
        "latest_training": max(registry, key=lambda row: row.get("trained_at_utc") or ""),
    }


def _select_menu(*, ensemble: bool = False) -> str | None:
    print("NBA Win Estimator v4.2" if ensemble else "NBA Win Estimator v3.2")
    choices = [operation for operation in OPERATIONS
               if ensemble or operation not in ENSEMBLE_OPERATIONS | MARKET_OPERATIONS | Q1_OPERATIONS]
    for index, code in enumerate(choices, start=1):
        print(f"  {index:2}  {OPERATIONS[code]}")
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
    with _locked(output / "update.lock"), track_requests() as usage:
        try:
            message, details = _dispatch(data_dir, operation, day, controls, entries, confirmed=confirmed)
        except (OSError, sqlite3.Error, ValueError, BadZipFile) as error:
            if OPERATIONS[operation] in DATA_REFRESH_OPERATIONS:
                mark_daily_stale(output, day)
                if controls.get("_ensemble"):
                    mark_slate_stale(output, day)
            details = {"ensemble_status": "Stale. See the latest operation error."} if controls.get("_ensemble") and (
                OPERATIONS[operation] in DATA_REFRESH_OPERATIONS
            ) else None
            _record(output, OPERATIONS[operation], "Error", str(error), usage, started, details)
            return 1
        review = ("message", "conflicts", "manual_issues", "learning_notice", "ensemble_fallback_games",
                  "market_line_issues", "q1_input_issues", "q1_conflicts", "q1_error")
        status = "Review" if any(details.get(key) for key in review) else "Success"
        _record(output, OPERATIONS[operation], status, message, usage, started, details)
    return 0


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("menu", *OPERATIONS), nargs="?", default="daily")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--workbook", type=Path)
    parser.add_argument("--sync-flag", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--date", type=date.fromisoformat, help="NBA Eastern date")
    parser.add_argument("--ensemble", action="store_true", help="Use the local v4 shadow-forecast workflow")
    parser.add_argument("--confirm", action="store_true", help="Confirm an explicitly requested full refresh or model change")
    args = parser.parse_args(argv)
    try:
        operation = _select_menu(ensemble=args.ensemble) if args.operation == "menu" else args.operation
        if operation is None:
            return
        if operation == "key":
            print("BALLDONTLIE key is configured." if os.environ.get(API_KEY_ENV, "").strip()
                  else "BALLDONTLIE key is missing.")
            return
        controls, entries = read_workbook_inputs(args.workbook) if args.workbook else ({}, [])
        controls["_ensemble"] = args.ensemble
        controls["_market"] = read_market_inputs(args.workbook) if args.workbook and args.ensemble else None
        controls["_q1"] = read_q1_inputs(args.workbook) if args.workbook and args.ensemble else None
        today = datetime.now(UTC).astimezone(LEAGUE_ZONE).date()
        day = args.date or today
        if not today <= day <= today + DAY or not CALENDARS[SUPPORTED_SEASON].opening_day <= day <= date(SUPPORTED_SEASON, 7, 1):
            raise ValueError("Select today or tomorrow on the verified NBA Eastern calendar")
        confirmed = args.confirm
        if operation == "full":
            prior = read_catalogue(args.data_dir, args.data_dir / CURRENT_OUTPUT)
            estimate = estimate_full_requests(prior, day)
            print(f"Estimated BALLDONTLIE requests {estimate}. At 15-second spacing allow roughly {estimate / 4:.0f} minutes.")
            if not confirmed:
                confirmed = input("Type FULL to confirm ").strip() == "FULL"
        if operation == "model" and not confirmed:
            print(f'Confirm model selection {_scrub(str(controls.get("model_id") or "").strip()) or "(missing)"}')
            confirmed = input("Type CONFIRM to apply the model selection ").strip() == "CONFIRM"
        if operation in {"full", "model"} and not confirmed:
            print("Operation cancelled.")
            return
        result = run_operation(args.data_dir, operation, day=day, controls=controls,
                               entries=entries, confirmed=confirmed)
        if args.sync_flag is not None:
            args.sync_flag.touch(exist_ok=False)
        raise SystemExit(result)
    except (OSError, sqlite3.Error, ValueError, BadZipFile, EOFError) as error:
        parser.exit(1, f"Control Panel error. {_scrub(str(error))}\n")


if __name__ == "__main__":
    main()
