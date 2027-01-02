"""Refresh verified results and issue new forecasts with the approved model."""

import argparse
import csv
import json
import sqlite3
from calendar import monthrange
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

from .backtest import (
    DEFAULT_SNAPSHOT,
    HISTORY_STAGES,
    SNAPSHOT_SHA256,
    _snapshot,
    _write_json,
)
from .balldontlie import (
    MAX_CHECKPOINT_AGE,
    BallDontLieError,
    GameSnapshot,
    _locked,
    fetch_games_snapshot,
    request_wait,
    track_requests,
)
from .current_data import (
    CALENDAR_VERSION,
    CALENDARS,
    CLOSED_SEASONS,
    DAY,
    FINAL,
    GAME_STATES,
    INACTIVE_STATES,
    LEAGUE_ZONE,
    SUPPORTED_SEASON,
    GameObservation,
    normalize_observation,
    reconcile_observations,
    utc_datetime,
    validate_final_history,
    validate_live_history,
)
from .current_model import FrozenV3Model
from .data import DEFAULT_SEASONS, DataValidationError, Game, write_export
from .drift_warnings import DRIFT_COLUMNS, DRIFT_FILE, write_drift_warnings
from .elo_history import ELO_DAILY_COLUMNS, ELO_GAME_COLUMNS, build_elo_history
from .ensemble_gate import gate_step
from .features import build_fixture_features
from .forecast_ledger import (
    QUALITY_COLUMNS,
    LedgerSnapshot,
    fair_odds_fields,
    fingerprint,
    forecast_envelope,
    meeting,
    read_snapshot,
    record_update,
    settle_results,
    utc_text,
    write_csv,
)
from .game_problems import (
    MAX_QUESTIONS,
    QUESTION_TIME,
    AskLater,
    before_gap,
    complete_season,
    game_name,
    known_games,
    provider_answer,
    review_games,
    season_fixtures,
    slate_games,
    unsettled,
)
from .journal_views import write_journal_views
from .learning_monitor import write_learning_exports
from .matchups_live import step as matchups_step
from .model_registry import (
    PROMOTION_GATE_COLUMNS,
    PROMOTION_GATE_FILE,
    REGISTRY_COLUMNS,
    ensemble_names,
    load_models,
    model_input_audit,
    promotion_gate_rows,
    registry_rows,
    train_challenger,
)
from .odds_step import step as odds_step
from .q1_live import Q1Context, base_rows, issue_q1, open_q1, q1_step
from .rare import write_views as write_rare_views
from .season_players import write_ahead
from .season_view import season_step
from .source_state import (
    SOURCE_CACHE,
    VerifiedSources,
    adopt_catalogue,
    covered_through,
    force_catalogue,
    incremental_snapshot,
    interval,
    last_review,
    manifest_references,
    matchup,
    read_catalogue,
    refresh_ranges,
    snapshot_time,
    verify_catalogue,
)
from .v40_daily_view import write_daily_ensemble_view
from .v40_live import (
    EnsembleSlate,
    issue_candidate_rows,
    issue_shadow_rows,
    open_ensemble,
    predict_slate,
    write_comparison_view,
    write_slate_view,
    write_total_calibration_view,
)
from .v41_market import market_step

CURRENT_OUTPUT = "exports/current"
MODEL_PARAMETERS = "exports/modeling/holdout/model_parameters.json"
MODEL_SHA256 = "8195bbdd44a0bdbb1483f811aad10ed9983e48ca7364d39dad300c3247934459"
RECENT_SNAPSHOT = timedelta(minutes=5)
MUTABLE_HISTORY = timedelta(days=14)
FORECAST_COLUMNS = (
    "row_type", "update_state", "message", "game_date", "fixture_id", "matchup",
    "season_end_year", "home_team_id", "away_team_id", "tipoff_utc", "generated_at_utc",
    "source_observed_at_utc", "feature_cutoff_utc", "model_version", "forecast_id",
    "p_home_rate", "p_elo", "p_logistic_elo", "p_logistic_full", "p_margin_normal",
    "p_selected_home", "p_selected_away", "baseline_margin", "baseline_total", "projected_margin",
    "projected_total", "projected_home_points", "projected_away_points", "elo_diff",
    "form_margin_diff", "rest_diff", "prior_scoring_total",
)  # Fixed: the v3.1 workbook query requires exactly these columns. Fair odds are in the journal and v4 views.


@dataclass(frozen=True, slots=True)
class HistoryInputs:
    games: list[Game]
    snapshots: list[GameSnapshot]


def _read_window(
    cache: Path,
    season: int,
    start: date,
    end: date,
    *,
    offline: bool = False,
    mutable: bool = False,
    settled_by: datetime | None = None,
) -> tuple[list[GameObservation], GameSnapshot]:
    params = {
        "seasons[]": [season - 1],
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
    }
    checkpoint_age = int(RECENT_SNAPSHOT.total_seconds()) if mutable else MAX_CHECKPOINT_AGE
    snapshot = fetch_games_snapshot(
        cache, params, offline=offline, max_checkpoint_age=checkpoint_age
    )
    if mutable:
        settled_by = datetime.now(UTC) - RECENT_SNAPSHOT
    if not offline and settled_by and _extraction_start(snapshot) < settled_by:
        snapshot = fetch_games_snapshot(
            cache, params, force_refresh=True, max_checkpoint_age=checkpoint_age
        )
        if not mutable and _extraction_start(snapshot) < settled_by:
            raise DataValidationError("NBA result snapshot predates the end of its coverage window")
    observed_at = _extraction_time(snapshot)
    normalized = [
        normalize_observation(
            row, season=season, start=start, end=end, observed_at=observed_at,
            snapshot_sha256=snapshot.manifest["sha256"],
        )
        for row in snapshot.games
    ]
    return reconcile_observations(normalized), snapshot


def _extraction_time(snapshot: GameSnapshot) -> datetime:
    return utc_datetime(snapshot.manifest["extraction_completed_at_utc"])


def _extraction_start(snapshot: GameSnapshot) -> datetime:
    return utc_datetime(snapshot.manifest["extraction_started_at_utc"])


def _completed(observations: Iterable[GameObservation]) -> list[Game]:
    return [result for row in observations if (result := row.completed_game()) is not None]


def _compare_overlap(cache: Path, games: list[Game], *, offline: bool) -> GameSnapshot:
    finish = max(game.game_date for game in games)
    # Cross-check the full five-game 2023 Finals at the end of the pinned archive.
    start = date(2023, 6, 1)
    snapshot = fetch_games_snapshot(
        cache, {"seasons[]": [2022], "start_date": start.isoformat(), "end_date": finish.isoformat()},
        offline=offline,
    )
    expected = {
        (game.game_date.isoformat(), game.home_team_id, game.away_team_id,
         game.home_score, game.away_score)
        for game in games if start <= game.game_date <= finish
    }
    try:
        actual = {
            (row["date"], row["home_team"]["abbreviation"], row["visitor_team"]["abbreviation"],
             row["home_team_score"], row["visitor_team_score"])
            for row in snapshot.games if row["status_state"] == FINAL and row["postseason"] is True
        }
    except (KeyError, TypeError):
        raise DataValidationError("Invalid source payload for the 2023 Finals comparison") from None
    if len(actual) != 5 or len(snapshot.games) != 5 or expected != actual:
        raise DataValidationError("BALLDONTLIE scores disagree with the v3 archive in the 2023 Finals")
    return snapshot


def load_closed_history(data_dir: Path, *, offline: bool = False) -> HistoryInputs:
    """Verify every completed season since the original v3 Elo start date."""
    cache = data_dir / SOURCE_CACHE
    original = _snapshot(data_dir / DEFAULT_SNAPSHOT.relative_to("data"), DEFAULT_SEASONS)
    history = [game for game in original if game.stage in HISTORY_STAGES]
    snapshots = [_compare_overlap(cache, history, offline=offline)]
    for season in CLOSED_SEASONS:
        calendar = CALENDARS[season]
        observations, snapshot = _read_window(
            cache, season, calendar.opening_day, calendar.last_game, offline=offline
        )
        games = _completed(observations)
        validate_final_history(games, season)
        history.extend(games)
        snapshots.append(snapshot)
    return HistoryInputs(history, snapshots)


def _current_windows(slate_date: date) -> list[tuple[date, date, bool]]:
    start = CALENDARS[SUPPORTED_SEASON].opening_day
    windows = []
    while True:
        month_end = start.replace(day=monthrange(start.year, start.month)[1])
        if month_end > slate_date - MUTABLE_HISTORY:
            break
        windows.append((start, month_end, False))
        start = month_end + DAY
    return [*windows, (start, slate_date, True)]


def _load_current(data_dir: Path, slate_date: date) -> tuple[list[GameObservation], list[GameSnapshot]]:
    observations = []
    snapshots = []
    for start, end, mutable in _current_windows(slate_date):
        settled_by = None if mutable else datetime.combine(end + 2 * DAY, time.min, LEAGUE_ZONE)
        window, snapshot = _read_window(
            data_dir / SOURCE_CACHE, SUPPORTED_SEASON, start, end,
            mutable=mutable, settled_by=settled_by,
        )
        observations.extend(window)
        snapshots.append(snapshot)
    return reconcile_observations(observations), snapshots


def _provenance(
    snapshots: list[GameSnapshot], model: FrozenV3Model, day: date, generated_at: datetime
) -> dict:
    return {
        "calendar_version": CALENDAR_VERSION,
        "archive_sha256": SNAPSHOT_SHA256,
        "source_manifests": [{
            "manifest": snapshot.manifest_path.name,
            "sha256": snapshot.manifest["sha256"],
            "extraction_completed_at_utc": snapshot.manifest["extraction_completed_at_utc"],
        } for snapshot in snapshots],
        "model_version": model.model_version,
        "model_parameters_sha256": model.parameters_sha256,
        "model_selection_sha256": model.selection_sha256,
        "league_date": day.isoformat(),
        "generated_at_utc": utc_text(generated_at),
    }


def _status_row(
    day: date, state: str, message: str, attempted_at: datetime, observed_at: str = ""
) -> dict:
    return {
        "row_type": "status",
        "update_state": state,
        "message": message,
        "game_date": day.isoformat(),
        "generated_at_utc": utc_text(attempted_at),
        "source_observed_at_utc": observed_at,
    }


def _last_source_time(path: Path) -> str:
    if not path.is_file():
        return ""
    with path.open(encoding="utf-8", newline="") as stream:
        row = next(csv.DictReader(stream), {})
    return row.get("source_observed_at_utc", "")


def _validate_continuity(path: Path, known_ids: set[str]) -> None:
    """Every final of the last update must still be known, listed or in the journal, or data was lost."""
    if not path.is_file():
        return
    previous = json.loads(path.read_bytes())
    missing = set(previous.get("current_season_final_ids", ())) - known_ids
    if missing:
        raise DataValidationError(f"{len(missing)} previously verified NBA finals are absent")


def load_frozen_model(data_dir: Path) -> FrozenV3Model:
    model = FrozenV3Model.load(data_dir / MODEL_PARAMETERS)
    if model.parameters_sha256 != MODEL_SHA256:
        raise ValueError("Frozen model parameter checksum differs from the v3 benchmark")
    return model


def _archive(data_dir: Path) -> list[Game]:
    games = _snapshot(data_dir / DEFAULT_SNAPSHOT.relative_to("data"), DEFAULT_SEASONS)
    return [game for game in games if game.stage in HISTORY_STAGES]


def _catalogue(data_dir: Path, output: Path, *, offline: bool) -> list[GameSnapshot]:
    prior = read_catalogue(data_dir, output)
    if any(covered_through(prior, year) < CALENDARS[year].last_game for year in CLOSED_SEASONS):
        baseline = load_closed_history(data_dir, offline=offline)
        prior = [item for item in baseline.snapshots if interval(item)[0] in CLOSED_SEASONS] + prior
    return prior


def _get_sources(
    data_dir: Path, output: Path, day: date, operation: str, dates: tuple[date, date] | None,
) -> tuple[VerifiedSources, GameSnapshot | None]:
    prior = _catalogue(data_dir, output, offline=operation == "offline")
    previous_day = covered_through(prior, SUPPORTED_SEASON)
    if operation == "daily":
        fresh = incremental_snapshot(data_dir / SOURCE_CACHE, prior, day)
        return verify_catalogue([*prior, fresh], day), fresh
    if operation == "full":
        left = CALENDARS[min(CLOSED_SEASONS)].opening_day
        return force_catalogue(data_dir, prior, refresh_ranges(left, day, day), day), None
    if operation == "force" and dates is not None:
        if dates[0] > previous_day:  # The days between too: training would pass over games that nobody has seen.
            dates = max(previous_day, CALENDARS[SUPPORTED_SEASON].opening_day), dates[1]
        ranges = refresh_ranges(*dates, day)
        if not ranges:
            raise DataValidationError("No verified NBA season overlaps the selected dates")
        return force_catalogue(data_dir, prior, ranges, min(day, previous_day)), None
    if operation != "offline":
        raise ValueError("Select a supported data operation")
    if previous_day < CALENDARS[SUPPORTED_SEASON].opening_day:
        raise DataValidationError("A daily update must populate the current season cache first")
    return verify_catalogue(prior, min(previous_day, day)), None


def _issue_rows(model, role: str, model_rows, predictions, upcoming, *, now: datetime, input_hash: str) -> list[dict]:
    scheduled = []
    by_id = {row.fixture.game_id: row for row in upcoming}
    for row, prediction in zip(model_rows, predictions, strict=True):
        fixture = row.game
        observation = by_id[fixture.game_id]
        if observation.tipoff_utc <= now:
            continue
        scheduled.append({
            **forecast_envelope(observation, role=role, version=model.model_version,
                                parameters_sha256=model.parameters_sha256, input_sha256=input_hash, issued_at=now),
            "home_elo": row.features["home_elo"],
            "away_elo": row.features["away_elo"],
            "pregame_features": row.features,
            "raw_predictors": prediction.predictors,
            **model_input_audit(model, prediction.predictors),
            **prediction.excel_fields(),
            **fair_odds_fields(prediction.excel_fields()),
        })
    return scheduled


def _questions(cache: Path, fresh: GameSnapshot | None):
    """Ask the provider for single games: some in one operation, and only while the schedule read stays fresh."""
    asked = 0

    def ask(row: dict) -> GameObservation:
        nonlocal asked
        # An answer that asks for a pause would make the schedule too old for every game.
        late = fresh is not None and datetime.now(UTC) + request_wait() - _extraction_start(fresh) > QUESTION_TIME
        if asked >= MAX_QUESTIONS or late:
            raise AskLater
        asked += 1
        return provider_answer(cache, row)

    return ask


@dataclass(frozen=True, slots=True)
class LearningGames:
    """The finished games of the NBA dates before today, cut at the first game without an accepted result."""

    games: list[Game]  # What a training uses.
    left_out: list[Game]  # Finished games from the date of the first such game on.
    waiting: list[tuple[date, str]]  # Each game without an accepted result: its date, its name and why.
    provenance: dict

    @property
    def through(self) -> date:
        return max(game.game_date for game in self.games)


def finished_games(
    data_dir: Path, sources: VerifiedSources, ledger: LedgerSnapshot, day: date,
) -> tuple[list[Game], list[tuple[date, str]]]:
    """Every game before ``day`` with a result the sources and the journal agree on, and the games without one."""
    listed = {row.fixture.game_id: row for row in sources.season.rows}
    by_id = {game.game_id: game for game in _completed(listed.values())}
    for row in ledger.fixtures:
        # Also a final that the journal does not accept, such as one the provider no longer confirms.
        newer = listed.get(row["fixture_id"])
        if newer is None or newer.observed_at <= utc_datetime(row["source_observed_at_utc"]):
            by_id.pop(row["fixture_id"], None)
    for row in ledger.results:
        by_id[row["fixture_id"]] = Game(
            row["fixture_id"], row["season_end_year"], date.fromisoformat(row["game_date"]),
            row["home_team_id"], row["away_team_id"], row["home_score"], row["away_score"],
            bool(row["neutral_site"]), row["stage"], row["stage"],
        )
    disputed = {row["fixture_id"] for row in ledger.conflicts}
    for fixture_id in disputed:
        by_id.pop(fixture_id, None)
    counted = {meeting(row): row["fixture_id"] for row in ledger.results}  # One meeting never counts under two IDs.
    by_id = {key: game for key, game in by_id.items() if counted.get(
        (game.game_date.isoformat(), frozenset({game.home_team_id, game.away_team_id})), key) == key}
    settled = {(game.game_date, frozenset({game.home_team_id, game.away_team_id})) for game in by_id.values()}

    def why(fixture_id: str) -> str:
        return "an open result conflict" if fixture_id in disputed else "no accepted final score"

    waiting = {bad.name: (bad.day, "the provider's entry cannot be read") for bad in sources.season.unreadable.values()
               if not bad.foreign and bad.fixture_id not in by_id and bad.meeting not in settled}
    for row in listed.values():
        game = row.fixture
        if game.game_date < day and row.state not in INACTIVE_STATES and matchup(row) not in settled:
            waiting[game_name(game.home_team_id, game.away_team_id, game.game_date)] = game.game_date, why(game.game_id)
    for row in unsettled(ledger, day):
        if row["fixture_id"] not in by_id:
            waiting[game_name(row["home_team_id"], row["away_team_id"], row["game_date"])] = (
                date.fromisoformat(row["game_date"]), why(row["fixture_id"]))
    games = _archive(data_dir) + _completed(sources.closed) + [
        game for game in by_id.values() if game.game_date < day
    ]
    return games, sorted((when, f"{name}: {reason}") for name, (when, reason) in waiting.items())


def learning_games(data_dir: Path) -> LearningGames:
    """Replay verified scores for training without obtaining or issuing a forecast.

    Training stops before the first game without an accepted result.
    """
    output = data_dir / CURRENT_OUTPUT
    now = datetime.now(UTC)
    day = now.astimezone(LEAGUE_ZONE).date()
    sources, _ = _get_sources(data_dir, output, day, "offline", None)
    ledger = read_snapshot(output / "forecast_ledger.sqlite3", now=now)
    finished, waiting = finished_games(data_dir, sources, ledger, day)
    waiting = [item for item in waiting if item[0] < day]
    games = before_gap(finished, (when for when, _ in waiting))
    used = {game.game_id for game in games}
    return LearningGames(games, [game for game in finished if game.game_id not in used], waiting, {
        "archive_sha256": SNAPSHOT_SHA256,
        "source_manifests": manifest_references(sources.snapshots),
        "result_ids": [row["result_id"] for row in ledger.results if row["game_date"] < day.isoformat()],
    })


def history_for_learning(data_dir: Path) -> tuple[list[Game], date, dict]:
    """The games of ``learning_games`` that a training uses, their last date and where they come from."""
    found = learning_games(data_dir)
    return found.games, found.through, found.provenance


def run_pipeline(
    data_dir: Path, day: date, *,
    operation: str = "daily", dates: tuple[date, date] | None = None,
    manual_entries: Iterable[dict] = (), settings: dict | None = None,
) -> dict:
    """Settle, replay and export with one journal and an external operation lock."""
    settings = settings or {}
    output = data_dir / CURRENT_OUTPUT
    journal = output / "forecast_ledger.sqlite3"
    frozen = load_frozen_model(data_dir)
    pinned_history = _archive(data_dir)
    selection = load_models(data_dir, frozen, slate_date=day)
    ensemble_slate = open_ensemble(data_dir, day, online=operation == "daily") if settings.get("ensemble_enabled") else None
    sources, fresh = _get_sources(data_dir, output, day, operation, dates)
    before = read_snapshot(journal)
    reviewed = last_review(output)
    told = read_snapshot(journal, now=reviewed) if reviewed else before
    current, game_notes = complete_season(
        sources.season, before,
        ask=_questions(data_dir / SOURCE_CACHE, fresh) if operation in {"daily", "force", "full"} else None,
    )
    now = datetime.now(UTC)
    api_finals = {row.fixture.game_id for row in current if row.state == FINAL}
    _validate_continuity(output / "live_quality.json", {row.fixture.game_id for row in current} | {
        row["fixture_id"] for row in before.fixtures})
    settlement = settle_results(
        journal, observations=current, manual_entries=manual_entries, now=now,
        backup_dir=data_dir / "backups",
    )
    history = pinned_history + _completed(sources.closed) + [
        game for game in settlement.games if game.season_end_year == SUPPORTED_SEASON
    ]
    review = review_games(sources.season, current, told, settlement.snapshot, day, now)
    eligible_history = before_gap(history, review.gaps)
    candidate = None
    learning_notice = ""
    training_question = ""
    if operation == "daily":
        if settings.get("auto_train_ask") and (waiting := _training_due(eligible_history, day, selection, settings)):
            training_question = (f"Auto train is on and {waiting} new games are there, but Daily Update by itself never trains. "
                                 "Start Daily Update or Train New Model yourself on Operations")
        try:
            candidate = _auto_train(data_dir, eligible_history, day, selection, settings, sources, settlement.snapshot)
        except (ValueError, OSError) as error:
            learning_notice = f"Candidate training failed. {error}"
    if candidate is not None:
        selection = load_models(data_dir, frozen, slate_date=day)
    model = selection.champion
    source_receipt = max((snapshot_time(item) for item in sources.snapshots), default=None)
    result_sources = {
        row.fixture.game_id: {
            "result_source": "balldontlie",
            "snapshot_sha256": row.snapshot_sha256,
        } for row in sources.closed
    }
    result_sources.update({row["fixture_id"]: row for row in settlement.snapshot.results})
    timeline = build_elo_history(
        history, model.elo_config, through=day,
        provenance={"as_of_utc": utc_text(now), "source_version": CALENDAR_VERSION, "result_sources": result_sources},
        season_openings={calendar.opening_day: year for year, calendar in CALENDARS.items()},
    )
    write_csv(output / "elo_daily.csv", ELO_DAILY_COLUMNS, timeline.daily)
    write_csv(output / "elo_games.csv", ELO_GAME_COLUMNS, timeline.games)
    _write_json(output / "elo_provenance.json", timeline.metadata)

    persisted = []
    ensemble_shadows = []
    candidate_rows = []
    q1_context = None
    q1_issued = None
    reason = ""
    provenance = _provenance(sources.snapshots, model, day, now)
    if fresh is not None:
        observed_at = _extraction_time(fresh)
        try:
            if not now - RECENT_SNAPSHOT <= _extraction_start(fresh) <= observed_at <= now:
                raise DataValidationError("Latest schedule snapshot is too old for issuing forecasts")
            if review.playing:
                # The first forecast of a game is the one that is evaluated, so it waits for the results it needs.
                raise DataValidationError(
                    f"{len(review.playing)} earlier NBA {'result is' if len(review.playing) == 1 else 'results are'} "
                    f"pending: {', '.join(review.playing[:3])}{' and others' if len(review.playing) > 3 else ''}")
            opening = validate_live_history(
                ((date.fromisoformat(row["game_date"]), frozenset({row["home_team_id"], row["away_team_id"]}))
                 for row in season_fixtures(settlement.snapshot)), day)
            upcoming, left_out, off = slate_games(current, day, now)
            upcoming, older = known_games(upcoming, settlement.snapshot)
            review.warnings.extend([*left_out, *older, *filter(None, [opening])])
            review.notes.extend(off)
        except DataValidationError as error:
            reason = str(error)
        else:
            rows = build_fixture_features(history, [row.fixture for row in upcoming], model.elo_config)
            models = [(model, "champion"), *(
                (other, "benchmark" if other.model_version == frozen.model_version else "challenger")
                for other in selection.challengers
            )]
            predictions = [(other, role, other.predict_many(rows)) for other, role in models]
            if ensemble_slate is not None:
                predict_slate(ensemble_slate, data_dir, history, upcoming, day)
                q1_context = _open_q1(data_dir, day, history, ensemble_slate, online=operation == "daily")
            issued_at = datetime.now(UTC)
            provenance = _provenance(sources.snapshots, model, day, issued_at)
            provenance["resolved_result_ids"] = [row["result_id"] for row in settlement.snapshot.results]
            input_hash = fingerprint({
                "calendar_version": CALENDAR_VERSION, "archive_sha256": SNAPSHOT_SHA256,
                "source_sha256": [row["sha256"] for row in provenance["source_manifests"]],
                "resolved_result_ids": provenance["resolved_result_ids"], "journal_format": 32,
            })
            forecasts, *shadows = [
                _issue_rows(other, role, rows, values, upcoming, now=issued_at, input_hash=input_hash)
                for other, role, values in predictions
            ]
            if ensemble_slate is not None:
                try:
                    ensemble_shadows = issue_shadow_rows(ensemble_slate, upcoming, issued_at=issued_at, input_hash=input_hash)
                except ValueError:
                    ensemble_slate.message = "The ensemble prediction could not be issued. Showing the scores-only fallback."
                try:
                    # The gate Candidate is journaled apart: it never prices, never bases Q1, never shows.
                    candidate_rows = issue_candidate_rows(ensemble_slate, upcoming, issued_at=issued_at,
                                                          input_hash=input_hash)
                except (ValueError, KeyError):
                    ensemble_slate.gate_message = "The Candidate rows could not be issued; they are not journaled."
                provenance["ensemble"] = {
                    "shadow_forecasts": len(ensemble_shadows), "status": ensemble_slate.message,
                    "source_references": ensemble_slate.source_references, **ensemble_slate.metadata(),
                }
                if ensemble_slate.gate is not None:
                    provenance["ensemble"].update(candidate_model_version=ensemble_slate.gate.model_version,
                                                  candidate_forecasts=len(candidate_rows),
                                                  candidate_status=ensemble_slate.gate_message)
            persisted, quality, paired = record_update(
                journal, provenance=provenance, forecasts=forecasts, observations=(),
                generated_at=issued_at, model=model.model_version, season=SUPPORTED_SEASON,
                shadow_forecasts=[*(row for batch in shadows for row in batch), *ensemble_shadows, *candidate_rows],
            )
            if q1_context is not None:
                # Q1 forecasts share the full-game issuance time and scale this update's points.
                try:
                    q1_issued = issue_q1(journal, q1_context, upcoming=upcoming,
                                         bases=base_rows(persisted, ensemble_shadows), history=history,
                                         issued_at=issued_at, backup_dir=data_dir / "backups")
                except (OSError, ValueError, KeyError, sqlite3.Error) as error:
                    q1_context.messages.append(f"Q1 forecasts were not issued. {error}")
            _write_json(output / "live_quality.json", {
                "summary": quality, "paired_results": paired, "latest_update": provenance,
                "history_games": len(history), "current_season_final_ids": sorted(api_finals),
                "status_counts": {key: sum(row.state == key for row in current) for key in GAME_STATES},
            })
            write_csv(output / "live_quality.csv", QUALITY_COLUMNS, [quality])
        state = "error" if reason else "ready" if persisted else "no_upcoming"
        message = reason or (f"{len(persisted)} upcoming NBA games" if persisted else "No upcoming NBA games")
        _write_daily(output, day, state, message, observed_at, persisted)

    market_status = _market_status(data_dir, output, settings.get("market")) if ensemble_slate is not None else {}
    if ensemble_slate is not None:
        # Q1 scores, typed Q1 inputs and Q1 exports never block the full-game update.
        try:
            q1_context = q1_context or _open_q1(data_dir, day, history, ensemble_slate, online=operation == "daily")
            market_status.update(q1_step(
                data_dir, output, q1_context, q1=settings.get("q1"), observations=current,
                games=[game for game in history if game.season_end_year == SUPPORTED_SEASON], issued=q1_issued,
                now=datetime.now(UTC), backup_dir=data_dir / "backups",
            ))
        except (OSError, ValueError, KeyError, sqlite3.Error) as error:
            market_status.update(q1_input_issues=1, q1_error=f"The Q1 step failed. {error}")
    snapshot = read_snapshot(journal)
    status = write_journal_views(output, snapshot, datetime.now(UTC), settlement.manual_issues)
    status.update(market_status)
    learning = write_learning_exports(
        output, forecasts=snapshot.forecasts, results=snapshot.results, as_of=datetime.now(UTC),
        champion_version=model.model_version, training_cutoff=selection.last_training_cutoff,
        review_after=settings.get("review_after", 100), train_after=settings.get("train_after", 400),
        history=eligible_history,
    )
    registry = registry_rows(data_dir, frozen_v3=frozen)
    write_csv(output / "model_registry.csv", REGISTRY_COLUMNS, registry)
    write_csv(output / PROMOTION_GATE_FILE, PROMOTION_GATE_COLUMNS, promotion_gate_rows(
        data_dir, forecasts=snapshot.forecasts, results=snapshot.results, as_of=datetime.now(UTC)))
    if ensemble_slate is not None:
        if fresh is not None:
            ensemble_games = sum(row["variant"] == "ensemble" for row in ensemble_shadows)
            fallback_games = len(persisted) - ensemble_games
            view_state = "Fallback" if fallback_games else state
            view_message = reason or ensemble_slate.message or f"{ensemble_games} ensemble shadow forecasts. {fallback_games} fallback games."
            stale_boxes = ensemble_slate.stale_warning if ensemble_games else ""
            if stale_boxes:
                view_message = f"{view_message.rstrip('.')}. {stale_boxes}"
            write_slate_view(output, day, slate=ensemble_slate, state=view_state, message=view_message,
                             champion_rows=persisted, shadows=ensemble_shadows, journal=snapshot)
            status.update(ensemble_forecasts=ensemble_games, ensemble_fallback_games=fallback_games,
                          ensemble_status=view_message, team_box_stale=bool(stale_boxes),
                          team_box_status=stale_boxes or ("Fresh" if ensemble_slate.freshness else "Not checked"),
                          **ensemble_slate.metadata())
        write_daily_ensemble_view(output, snapshot)
        live = ensemble_slate.candidate.model_version if ensemble_slate.candidate is not None else None
        roles = ensemble_slate.gate_roles
        try:
            # Only forecasts of the Active issued since it became Active count; the count restarts at a change.
            write_drift_warnings(output, snapshot, live, as_of=datetime.now(UTC),
                                 since=getattr(roles, "active_since", None))
        except (ValueError, KeyError, TypeError, ArithmeticError) as error:
            # Warnings only: a failed check leaves its file empty and never stops the update.
            write_csv(output / DRIFT_FILE, DRIFT_COLUMNS, [])
            status["drift_error"] = f"The drift warnings were not computed. {error}"
        status.update(ensemble_names(registry))
        status.update(_gate_status(data_dir, output, snapshot, day, ensemble_slate,
                                   forecasting=fresh is not None and not reason, frozen=frozen))
        write_comparison_view(output, snapshot, champion=model.model_version,
                              research=data_dir / "exports/v40/comparisons")
        write_total_calibration_view(output, data_dir / "exports/v40/total_calibration")
        if ensemble_slate.candidate is not None:
            cutoff = ensemble_slate.candidate.training_cutoff
            new_games = sum(cutoff < game.game_date < day and game.stage == "regular"
                            and not game.neutral_site for game in eligible_history)
            status.update(
                ensemble_training_cutoff=cutoff.isoformat(),
                ensemble_new_eligible_games=new_games,
                ensemble_training_readiness=(
                    "Candidate training threshold reached" if new_games >= settings.get("train_after", 400) else
                    "Review due" if new_games >= settings.get("review_after", 100) else "Collecting eligible games"
                ),
            )
    adopt_catalogue(output, sources, reviewed_at=now)
    if operation == "daily" and ensemble_slate is not None:
        # Last, on its own file: whatever happens here changes no other forecast. It never raises.
        status.update(matchups_step(data_dir, output, build=True))
        write_ahead(data_dir, output, SUPPORTED_SEASON, today=day, now=datetime.now(UTC))
        # The closing lines come after every forecast and price of this update. It never raises either.
        status.update(odds_step(data_dir, output))
    if operation == "daily":
        # The season simulation is last: its own file, once per date, and never an error for the update.
        # It waits for the results that the forecasts wait for, because a date is saved only once.
        status.update(season_step(data_dir, history, day=day, complete=fresh is not None and not reason))
    if ensemble_slate is not None:
        status.update(write_rare_views(data_dir, output))
    active = next(row for row in registry if row["is_active"])
    return {
        **status, "learning": learning, "model": active, "upcoming_forecasts": len(persisted),
        "latest_training": max(registry, key=lambda row: row.get("trained_at_utc") or ""),
        "results_and_schedule_observed_at_utc": utc_text(source_receipt) if source_receipt else "",
        "elo_through": max(game.game_date for game in history).isoformat(),
        "history_games": len(history), "source_through": sources.covered_through.isoformat(),
        "message": reason, "candidate": candidate, "learning_notice": learning_notice,
        **({"training_question": training_question} if training_question else {}),
        "game_warnings": review.warnings, "game_notes": [*game_notes, *review.notes],
    }


def _gate_status(data_dir: Path, output: Path, snapshot: LedgerSnapshot, day: date, slate: EnsembleSlate, *,
                 forecasting: bool, frozen: FrozenV3Model | None = None) -> dict:
    """The gate step of this update, and why it did not journal the Candidate, for the status line and Models.

    An update that issues no forecasts says nothing new about the Candidate, so the earlier reason stays on Models.
    """
    status, problem = {}, slate.gate_message
    try:
        status.update(gate_step(data_dir, output, snapshot, day, now=datetime.now(UTC),
                                problem=problem if problem or forecasting else None))
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        status["ensemble_gate_error"] = f"The ensemble gate was not evaluated, so Models shows the earlier count. {error}"
    if "ensemble_gate_verdict" in status:
        # This update exported the registry before the verdict, and activation reads the Candidate's status from it.
        registry = registry_rows(data_dir, frozen_v3=frozen)
        write_csv(output / "model_registry.csv", REGISTRY_COLUMNS, registry)
        status.update(ensemble_names(registry))
    if problem:
        status["ensemble_candidate_problem"] = problem
    return status


def _market_status(data_dir: Path, output: Path, market: dict | None) -> dict:
    """Record typed lines after this update's forecasts, so they pair with them, and refresh the market exports.

    The exports are rewritten on every ensemble update, also when the workbook has no Market Lines sheet, because
    settlement and evaluation follow the journal rather than the workbook.
    """
    try:
        return market_step(data_dir, output, market, backup_dir=data_dir / "backups")
    except (OSError, ValueError, sqlite3.Error) as error:
        return {"market_line_issues": 1, "market_error": f"Market lines were not imported. {error}"}


def _open_q1(data_dir: Path, day: date, history: list[Game], slate, *, online: bool) -> Q1Context:
    try:
        return open_q1(data_dir, day, history, slate.prepared, as_of=datetime.now(UTC), online=online)
    except (OSError, ValueError, KeyError) as error:
        return Q1Context(messages=[f"Q1 inputs could not be read. {error}"])


def _training_due(history, day, selection, settings) -> int:
    """The new games for a training, or 0 while the threshold is not reached."""
    last = selection.last_training_cutoff
    start = settings.get("start_season") or 2019
    end = settings.get("end_season") or SUPPORTED_SEASON
    newly_eligible = sum(
        game.stage == "regular" and not game.neutral_site and game.game_date < day
        and start <= game.season_end_year <= end
        and (last is None or game.game_date > last)
        for game in history
    )
    return newly_eligible if newly_eligible >= settings.get("train_after", 400) else 0


def _auto_train(data_dir, history, day, selection, settings, sources, snapshot):
    if not settings.get("auto_train") or not _training_due(history, day, selection, settings):
        return None
    return train_challenger(
        data_dir, history, training_cutoff=max(game.game_date for game in history if game.game_date < day),
        start_season=settings.get("start_season"), end_season=settings.get("end_season"),
        window_seasons=settings.get("window_seasons"), elo_variant=settings.get("elo_variant", "E0"),
        reason="Automatic shadow candidate after configured threshold",
        provenance={"source_manifests": manifest_references(sources.snapshots),
                    "resolved_result_ids": [row["result_id"] for row in snapshot.results]},
    )["model_version"]


def _write_daily(output: Path, day: date, state: str, message: str, observed: datetime, rows: list[dict]) -> None:
    path = output / "daily_forecasts.csv"
    if state == "error" and path.is_file():
        old = path.read_bytes()
        with path.open(encoding="utf-8", newline="") as stream:
            if next(csv.DictReader(stream), {}).get("update_state") == "ready":
                write_export(output / "daily_forecasts_last_good.csv", old)
    status = _status_row(day, state, message, datetime.now(UTC), utc_text(observed))
    write_csv(path, FORECAST_COLUMNS, [status, *rows])


def mark_daily_stale(output: Path, day: date) -> None:
    path = output / "daily_forecasts.csv"
    previous = _last_source_time(path)
    if path.is_file() and previous:
        with path.open(encoding="utf-8", newline="") as stream:
            if next(csv.DictReader(stream), {}).get("update_state") == "ready":
                write_export(output / "daily_forecasts_last_good.csv", path.read_bytes())
    status = _status_row(day, "error", "Update failed. Last verified journal retained.", datetime.now(UTC), previous)
    write_csv(path, FORECAST_COLUMNS, [status])


def refresh(data_dir: Path, day: date | None = None) -> tuple[int, str]:
    output = data_dir / CURRENT_OUTPUT
    now = datetime.now(UTC)
    today = now.astimezone(LEAGUE_ZONE).date()
    day = day or today
    start = CALENDARS[SUPPORTED_SEASON].opening_day
    if not (today <= day <= today + DAY):
        raise ValueError("Select today or tomorrow on the NBA Eastern calendar")
    if not start <= day <= date(SUPPORTED_SEASON, 7, 1):
        raise ValueError("The live season is outside the verified NBA calendar")
    with _locked(output / "update.lock"):
        try:
            with track_requests():
                result = run_pipeline(data_dir, day)
        except (OSError, sqlite3.Error, ValueError, BallDontLieError):
            mark_daily_stale(output, day)
            raise
    return result["upcoming_forecasts"], result["results_and_schedule_observed_at_utc"]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--date", type=date.fromisoformat, help="NBA Eastern calendar date")
    args = parser.parse_args(argv)
    try:
        count, observed_at = refresh(args.data_dir, args.date)
    except (OSError, sqlite3.Error, ValueError, BallDontLieError) as error:
        parser.exit(1, f"Forecast update failed. {error}\n")
    print(json.dumps({"upcoming_forecasts": count, "results_and_schedule_observed_at_utc": observed_at}))


if __name__ == "__main__":
    main()
