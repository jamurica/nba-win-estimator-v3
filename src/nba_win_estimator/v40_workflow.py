"""Run versioned ensemble training from the existing Control Panel."""

import csv
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from .daily_forecast import CURRENT_OUTPUT, history_for_learning, load_frozen_model
from .forecast_ledger import read_snapshot, write_csv
from .model_registry import (
    BENCHMARK,
    ENSEMBLE_VERSION,
    register_ensemble,
    registry_rows,
)
from .v40_live import COMPARISON_COLUMNS, COMPONENTS, write_comparison_view

if TYPE_CHECKING:
    from .v40_model import V40Ensemble


def register_run(data_dir: Path, run: Path, *, reason: str) -> "V40Ensemble":
    with (run / "model_comparison.csv").open(encoding="utf-8", newline="") as stream:
        comparison = list(csv.DictReader(stream))
    candidate = register_ensemble(data_dir, run / "artifact.json", reason=reason)
    versions = {"v3": BENCHMARK, "elo": "E0", **{
        name: f"{candidate.model_version}-{name.lower()}" for name in COMPONENTS
    }}
    for row in comparison:
        row["model_version"] = versions.get(row["variant"], candidate.model_version)
    write_csv(data_dir / "exports/v40/comparisons" / f"{candidate.model_version}.csv", COMPARISON_COLUMNS, comparison)
    return candidate


def train_ensemble(data_dir: Path, day: date, *, window_seasons: int | None = None) -> str:
    from .v40_data import download_releases, load_advanced
    from .v40_experiment import fit_run
    from .v40_features import build_matrix

    history, _, provenance = history_for_learning(data_dir)
    history = [game for game in history if game.game_date < day]
    download_releases(data_dir, {game.season_end_year for game in history})
    data = load_advanced(data_dir, history)
    if not data.games:
        raise ValueError("Training requires verified team box scores and game durations")
    baseline = load_frozen_model(data_dir)
    now = datetime.now(UTC)
    has_ensemble = any(ENSEMBLE_VERSION.fullmatch(row["model_version"]) for row in registry_rows(data_dir))
    protocol = "v40-periodic" if has_ensemble else "v40-fixed"
    scope = data_dir / "exports/v40"
    output = scope / "runs" / now.strftime("%Y%m%dT%H%M%S%fZ")
    rows = build_matrix(history, data.games, baseline.elo_config)
    fit_run(rows, data.games, baseline, output, protocol=protocol,
            progress=lambda message: print(message, flush=True),
            train_window_seasons=window_seasons if has_ensemble else None, provenance={
                **provenance, "team_boxscores": data.summary["snapshots"], "coverage": data.summary["seasons"],
            })
    candidate = register_run(data_dir, output, reason=f"{protocol} shadow candidate")
    return f"Registered {candidate.model_version} for shadow forecasts. Report in {output.relative_to(data_dir)}"


def evaluate_ensemble(data_dir: Path, *, champion: str = BENCHMARK) -> str:
    output = data_dir / CURRENT_OUTPUT
    research = data_dir / "exports/v40/comparisons"
    write_comparison_view(output, read_snapshot(output / "forecast_ledger.sqlite3"), champion=champion, research=research)
    if any(research.glob("*.csv")):
        return "Updated retrospective and prospective model comparison"
    return "Updated prospective comparison. Train an ensemble candidate for the retrospective report."
