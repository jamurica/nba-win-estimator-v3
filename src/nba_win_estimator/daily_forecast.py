"""Refresh local results and issue NBA forecasts with the frozen v3 model."""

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
    SCHEDULED,
    SUPPORTED_SEASON,
    GameObservation,
    normalize_observation,
    reconcile_observations,
    utc_datetime,
    validate_final_history,
    validate_live_history,
)
from .current_model import FrozenV3Model
from .data import DEFAULT_SEASONS, DataValidationError, Game
from .features import build_fixture_features
from .forecast_ledger import (
    QUALITY_COLUMNS,
    fingerprint,
    record_update,
    utc_text,
    write_csv,
)

SOURCE_CACHE = "cache/balldontlie-nba-v1"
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
)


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


def _matchup(observation: GameObservation) -> str:
    fixture = observation.fixture
    return f"{fixture.game_date} {fixture.away_team_id} @ {fixture.home_team_id} [{fixture.game_id}]"


def _upcoming(
    observations: list[GameObservation], day: date, checked_at: datetime
) -> list[GameObservation]:
    """Use only the requested slate's future scheduled games with verified tipoff times."""
    pending = [
        row for row in observations
        if row.fixture.game_date < day and row.state not in INACTIVE_STATES | {FINAL}
    ]
    if pending:
        raise DataValidationError(
            f"{len(pending)} earlier NBA results are pending ({pending[0].fixture.game_date})"
        )
    slate = [row for row in observations if row.fixture.game_date == day]
    if any(row.state == "unknown" for row in slate):
        raise DataValidationError("NBA slate contains an unknown game status")
    upcoming = []
    for row in slate:
        if row.state != SCHEDULED:
            continue
        tipoff = row.tipoff_utc
        if tipoff is None or tipoff.astimezone(LEAGUE_ZONE).date() != day:
            raise DataValidationError(f"Missing or invalid tipoff time for {row.fixture.game_id}")
        if checked_at < tipoff:
            upcoming.append(row)
    return sorted(upcoming, key=lambda row: (row.tipoff_utc, row.fixture.game_id))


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


def _validate_continuity(path: Path, final_ids: set[str]) -> None:
    if not path.is_file():
        return
    previous = json.loads(path.read_bytes())
    missing = set(previous.get("current_season_final_ids", ())) - final_ids
    if missing:
        raise DataValidationError(f"{len(missing)} previously verified NBA finals are absent")


def _refresh(data_dir: Path, day: date, output: Path) -> tuple[int, str]:
    model = FrozenV3Model.load(data_dir / MODEL_PARAMETERS)
    if model.parameters_sha256 != MODEL_SHA256:
        raise ValueError("Frozen model parameter checksum differs from the v3 benchmark")
    closed = load_closed_history(data_dir)
    observations, snapshots = _load_current(data_dir, day)
    now = datetime.now(UTC)
    source_time = _extraction_time(snapshots[-1])
    if not now - RECENT_SNAPSHOT <= _extraction_start(snapshots[-1]) <= source_time <= now:
        raise DataValidationError("Latest schedule snapshot is too old for issuing forecasts")
    upcoming = _upcoming(observations, day, now)
    validate_live_history(observations, day)
    current_finals = _completed(row for row in observations if row.fixture.game_date < day)
    final_ids = {row.fixture.game_id for row in observations if row.state == FINAL}
    _validate_continuity(output / "live_quality.json", final_ids)
    model_rows = build_fixture_features(
        [*closed.games, *current_finals],
        [row.fixture for row in upcoming],
        model.elo_config,
    )
    predictions = model.predict_many(model_rows)
    generated_at = datetime.now(UTC)
    checked_at = utc_text(generated_at)
    observed_at = utc_text(source_time)
    provenance = _provenance([*closed.snapshots, *snapshots], model, day, generated_at)
    input_hash = fingerprint({
        "calendar_version": CALENDAR_VERSION,
        "archive_sha256": SNAPSHOT_SHA256,
        "source_sha256": [row["sha256"] for row in provenance["source_manifests"]],
    })
    by_id = {row.fixture.game_id: row for row in upcoming}
    scheduled = []
    for row, prediction in zip(model_rows, predictions, strict=True):
        fixture = row.game
        observation = by_id[fixture.game_id]
        if observation.tipoff_utc <= generated_at:
            continue
        revision = {
            "fixture_id": fixture.game_id,
            "game_date": day.isoformat(),
            "home_team_id": fixture.home_team_id,
            "away_team_id": fixture.away_team_id,
            "tipoff_utc": utc_text(observation.tipoff_utc),
        }
        identity = {
            "schedule_revision_sha256": fingerprint(revision),
            "model_parameters_sha256": model.parameters_sha256,
            "input_sha256": input_hash,
        }
        scheduled.append({
            "row_type": "forecast",
            "update_state": "ready",
            **revision,
            **identity,
            "forecast_id": fingerprint(identity),
            "matchup": _matchup(observation),
            "season_end_year": fixture.season_end_year,
            "source_observed_at_utc": observed_at,
            "feature_cutoff_utc": observed_at,
            "generated_at_utc": checked_at,
            "model_version": model.model_version,
            **prediction.excel_fields(),
        })
    persisted, quality, paired = record_update(
        output / "forecast_ledger.sqlite3", provenance=provenance,
        forecasts=scheduled, observations=observations, generated_at=generated_at,
        model=model.model_version, season=SUPPORTED_SEASON,
    )
    count = len(persisted)
    state = "ready" if count else "no_upcoming"
    message = f"{count} upcoming NBA games" if count else "No upcoming NBA games on this date"
    status = _status_row(day, state, message, generated_at, observed_at)
    _write_json(output / "live_quality.json", {
        "summary": quality, "paired_results": paired, "latest_update": provenance,
        "history_games": len(closed.games) + len(current_finals),
        "current_season_final_ids": sorted(final_ids),
        "status_counts": {key: sum(row.state == key for row in observations) for key in GAME_STATES},
    })
    write_csv(output / "live_quality.csv", QUALITY_COLUMNS, [quality])
    write_csv(output / "daily_forecasts.csv", FORECAST_COLUMNS, [status, *persisted])
    return count, observed_at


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
            return _refresh(data_dir, day, output)
        except (OSError, sqlite3.Error, ValueError, BallDontLieError):
            daily = output / "daily_forecasts.csv"
            status = _status_row(
                day, "error", "Update failed. Run the updater and review its status.",
                datetime.now(UTC), _last_source_time(daily),
            )
            write_csv(daily, FORECAST_COLUMNS, [status])
            raise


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
