"""Store issued forecasts and final-score observations in separate append-only tables."""

import csv
import hashlib
import io
import json
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from .backtest import _binary_metrics, _point_metrics
from .current_data import GameObservation
from .data import _atomic_write

QUALITY_COLUMNS = (
    "cohort", "season_end_year", "model_version", "games", "covered_games", "log_loss", "brier",
    "accuracy", "ece_10", "margin_mae", "margin_rmse", "total_mae", "total_rmse",
    "mean_home_probability", "actual_home_rate", "as_of_utc",
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS updates (
    generated_at TEXT PRIMARY KEY,
    provenance TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS forecasts (
    forecast_id TEXT PRIMARY KEY,
    fixture_id TEXT NOT NULL,
    model_version TEXT NOT NULL,
    generated_at TEXT NOT NULL,
    tipoff TEXT NOT NULL,
    payload TEXT NOT NULL,
    CHECK (generated_at < tipoff)
);
CREATE INDEX IF NOT EXISTS forecasts_fixture ON forecasts (fixture_id, generated_at);
CREATE TABLE IF NOT EXISTS results (
    result_id TEXT PRIMARY KEY,
    fixture_id TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS results_fixture ON results (fixture_id, observed_at);
"""


def canonical_json(value: dict) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def fingerprint(value: dict) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def utc_text(moment: datetime) -> str:
    if moment.utcoffset() is None:
        raise ValueError("A timezone offset is required")
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


def write_csv(path: Path, columns: tuple[str, ...], rows: Iterable[dict]) -> None:
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    _atomic_write(path, buffer.getvalue().encode("utf-8"))


def score_quality(predictions: list[dict], results: list[dict]) -> dict:
    """Score paired observations already checked for fixture and outcome integrity."""
    probability = np.array([row["p_selected_home"] for row in predictions])
    home = np.array([row["home_score"] for row in results])
    away = np.array([row["away_score"] for row in results])
    win = home > away
    margin = _point_metrics(home - away, np.array([row["projected_margin"] for row in predictions]))
    total = _point_metrics(home + away, np.array([row["projected_total"] for row in predictions]))
    return {
        **_binary_metrics(win, probability),
        "margin_mae": margin["mae"],
        "margin_rmse": margin["rmse"],
        "total_mae": total["mae"],
        "total_rmse": total["rmse"],
        "mean_home_probability": float(probability.mean()),
        "actual_home_rate": float(win.mean()),
    }


def _result_record(observation: GameObservation) -> dict:
    fixture = observation.fixture
    return {
        "fixture_id": fixture.game_id,
        "game_date": fixture.game_date.isoformat(),
        "season_end_year": fixture.season_end_year,
        "home_team_id": fixture.home_team_id,
        "away_team_id": fixture.away_team_id,
        "tipoff_utc": utc_text(observation.tipoff_utc) if observation.tipoff_utc else None,
        "observed_at_utc": utc_text(observation.observed_at),
        "snapshot_sha256": observation.snapshot_sha256,
        "home_score": observation.home_score,
        "away_score": observation.away_score,
    }


def _latest_results(connection: sqlite3.Connection) -> list[dict]:
    rows = connection.execute(
        """SELECT payload FROM (
            SELECT payload, ROW_NUMBER() OVER (
                PARTITION BY fixture_id ORDER BY observed_at DESC, result_id DESC
            ) AS position FROM results
        ) WHERE position = 1"""
    )
    return [json.loads(payload) for (payload,) in rows]


def _monitor(
    connection: sqlite3.Connection, model: str, now: str, season: int
) -> tuple[dict, list[dict]]:
    launch, = connection.execute("SELECT MIN(generated_at) FROM updates").fetchone()
    final_games = [
        row for row in _latest_results(connection)
        if row["tipoff_utc"] and launch <= row["tipoff_utc"] < now
    ]
    predictions: dict[str, list[dict]] = {}
    for (payload,) in connection.execute(
        """SELECT payload FROM forecasts
        WHERE model_version = ? ORDER BY generated_at, forecast_id""",
        (model,),
    ):
        row = json.loads(payload)
        predictions.setdefault(row["fixture_id"], []).append(row)
    paired_forecasts = []
    paired_results = []
    for result in final_games:
        for forecast in predictions.get(result["fixture_id"], ()):
            if (
                forecast["generated_at_utc"] < result["tipoff_utc"]
                and forecast["game_date"] == result["game_date"]
                and forecast["home_team_id"] == result["home_team_id"]
                and forecast["away_team_id"] == result["away_team_id"]
            ):
                paired_forecasts.append(forecast)
                paired_results.append(result)
                break
    summary = {
        "cohort": "Live since first update",
        "season_end_year": season,
        "model_version": model,
        "games": len(final_games),
        "covered_games": len(paired_forecasts),
        "as_of_utc": now,
    }
    if paired_forecasts:
        summary.update(score_quality(paired_forecasts, paired_results))
    return summary, [{
        **result,
        "forecast_id": forecast["forecast_id"],
        "generated_at_utc": forecast["generated_at_utc"],
        "model_version": forecast["model_version"],
        "p_selected_home": forecast["p_selected_home"],
        "projected_margin": forecast["projected_margin"],
        "projected_total": forecast["projected_total"],
    } for forecast, result in zip(paired_forecasts, paired_results, strict=True)]


def record_update(
    ledger: Path,
    *,
    provenance: dict,
    forecasts: list[dict],
    observations: Iterable[GameObservation],
    generated_at: datetime,
    model: str,
    season: int,
) -> tuple[list[dict], dict, list[dict]]:
    """Commit first, return the persisted forecasts and current monitoring view."""
    ledger.parent.mkdir(parents=True, exist_ok=True)
    now = utc_text(generated_at)
    with closing(sqlite3.connect(ledger, timeout=30)) as connection, connection:
        connection.executescript(_SCHEMA)
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "INSERT INTO updates VALUES (?, ?) ON CONFLICT DO NOTHING",
            (now, canonical_json(provenance)),
        )
        launch, = connection.execute("SELECT MIN(generated_at) FROM updates").fetchone()
        latest = {row["fixture_id"]: row for row in _latest_results(connection)}
        for observation in observations:
            if observation.state != "final" or observation.tipoff_utc is None:
                continue
            result = _result_record(observation)
            if not (launch <= result["tipoff_utc"] < result["observed_at_utc"] <= now):
                continue
            old = latest.get(result["fixture_id"])
            if old is not None and (
                old["observed_at_utc"] >= result["observed_at_utc"]
                or all(
                    old[key] == value for key, value in result.items()
                    if key not in {"observed_at_utc", "snapshot_sha256"}
                )
            ):
                continue
            result_id = fingerprint(result)
            connection.execute(
                "INSERT INTO results VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (result_id, result["fixture_id"], result["observed_at_utc"], canonical_json(result)),
            )
            latest[result["fixture_id"]] = result
        persisted = []
        for row in forecasts:
            if row["generated_at_utc"] != now or row["model_version"] != model:
                raise ValueError("Forecast issuance does not match the update")
            connection.execute(
                "INSERT INTO forecasts VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (row["forecast_id"], row["fixture_id"], row["model_version"], now,
                 row["tipoff_utc"], canonical_json(row)),
            )
            payload, = connection.execute(
                "SELECT payload FROM forecasts WHERE forecast_id = ?", (row["forecast_id"],)
            ).fetchone()
            persisted.append(json.loads(payload))
        quality, paired = _monitor(connection, model, now, season)
    return persisted, quality, paired
