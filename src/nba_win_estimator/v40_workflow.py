"""Run versioned ensemble training from the existing Control Panel."""

import csv
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from .daily_forecast import CURRENT_OUTPUT, learning_games, load_frozen_model
from .forecast_ledger import read_snapshot, write_csv
from .members import (
    DEFAULT_RECIPE,
    STRENGTH_MEMBER,
    recipe_label,
    recipe_members,
    recipe_notice,
)
from .model_registry import (
    BENCHMARK,
    ensemble_versions,
    load_ensemble_version,
    register_ensemble,
)
from .v40_live import (
    COMPARISON_COLUMNS,
    TOTAL_CALIBRATION_COLUMNS,
    write_comparison_view,
    write_total_calibration_view,
)

if TYPE_CHECKING:
    from .data import Game
    from .v40_model import V40Ensemble

RESEARCH = Path("exports/v40")
TOTAL_CALIBRATION_RESEARCH = RESEARCH / "total_calibration"
NAMED_IN_ERROR = 10  # Games of each kind in the status message; the run log names all of them.


def register_run(data_dir: Path, run: Path, *, reason: str) -> "V40Ensemble":
    with (run / "model_comparison.csv").open(encoding="utf-8", newline="") as stream:
        comparison = list(csv.DictReader(stream))
    candidate = register_ensemble(data_dir, run / "artifact.json", reason=reason)
    versions = {"v3": BENCHMARK, "elo": "E0", **{
        name: f"{candidate.model_version}-{name.lower()}" for name in candidate.members
    }}
    for row in comparison:
        row["model_version"] = versions.get(row["variant"], candidate.model_version)
    write_csv(data_dir / RESEARCH / "comparisons" / f"{candidate.model_version}.csv", COMPARISON_COLUMNS, comparison)
    pit = run / "total_calibration.csv"
    if pit.is_file():
        with pit.open(encoding="utf-8", newline="") as stream:
            write_csv(data_dir / TOTAL_CALIBRATION_RESEARCH / f"{candidate.model_version}.csv",
                      TOTAL_CALIBRATION_COLUMNS, list(csv.DictReader(stream)))
    return candidate


def ensemble_protocol(data_dir: Path) -> str:
    """Rerun the fixed protocol until a registered artifact stores total residuals, then fit periodically.

    The first O/U-capable candidate then keeps 2025-26 and the observed 2026-27 games out of sample, so the
    retrospective PIT of its total distribution is an honest diagnostic.
    """
    for version in ensemble_versions(data_dir):
        try:
            if load_ensemble_version(data_dir, version).supports_market_totals:
                return "v40-periodic"
        except (OSError, ValueError):
            continue
    return "v40-fixed"


def check_closed_games(history: Sequence["Game"]) -> list[str]:
    """Compare the finished seasons with those M5b was fitted on, before a five-member training.

    The maintainer's rule: up to MAX_CORRECTED_GAMES corrected games give a note and are returned. More of them, or a
    game that is missing or was added, stop the training.
    """
    from .strength_member import MAX_CORRECTED_GAMES, game_changes

    changes = game_changes(history)
    if changes.allowed:
        if changes.corrected:
            print("Note: training continues, and the parameters of M5b stay as they are. Finished games corrected since "
                  f"M5b was fitted ({len(changes.corrected)}, at most {MAX_CORRECTED_GAMES} are allowed): "
                  f"{'; '.join(changes.corrected)}.", flush=True)
        return list(changes.corrected)
    print("The finished seasons differ from those M5b was fitted on:", *changes.lines(), sep="\n", flush=True)
    raise ValueError(
        f"Training stopped before it began: the finished seasons differ too much from those M5b was fitted on. "
        f"{'. '.join(changes.lines(NAMED_IN_ERROR))}. At most {MAX_CORRECTED_GAMES} corrected games are allowed, and none "
        "missing or added. Check the game data first. Four members can be trained without this check: --recipe four"
    )


def train_ensemble(data_dir: Path, day: date, *, window_seasons: int | None = None,
                   recipe: str = DEFAULT_RECIPE, reason: str = "", accepted: str = "") -> str:
    """Train with five members (M1-M4 and M5b), or with four when that recipe is chosen.

    First it prints the last date it uses, the games it leaves out and why. Leaving games out, or replacing a Candidate
    that is still counting, needs ``accepted``: the code of what was shown. ``reason`` goes to the registry.
    """
    from .training_games import check_training, training_check, without_boxes
    from .v40_data import download_releases, load_advanced
    from .v40_experiment import fit_run
    from .v40_features import build_matrix

    members = recipe_members(recipe)
    print(recipe_notice(recipe), flush=True)
    found = learning_games(data_dir)
    check_training(training_check(data_dir, found), accepted=accepted, reason=reason)
    history, provenance = [game for game in found.games if game.game_date < day], found.provenance
    if STRENGTH_MEMBER in members:
        provenance = {**provenance, "corrected_closed_games": check_closed_games(history)}
    download_releases(data_dir, {game.season_end_year for game in history})
    data = load_advanced(data_dir, history)
    if not data.games:
        raise ValueError("Training requires verified team box scores and game durations")
    if waiting := without_boxes(data.summary["seasons"], history):
        print(f"Finished games of this season without team box scores ({len(waiting)}), used with their score only: "
              f"{'; '.join(waiting)}.", flush=True)
    baseline = load_frozen_model(data_dir)
    now = datetime.now(UTC)
    protocol = ensemble_protocol(data_dir)
    periodic = protocol == "v40-periodic"
    output = data_dir / RESEARCH / "runs" / now.strftime("%Y%m%dT%H%M%S%fZ")
    rows = build_matrix(history, data.games, baseline.elo_config)
    fit_run(rows, data.games, baseline, output, protocol=protocol, members=members, history=history,
            progress=lambda message: print(message, flush=True),
            train_window_seasons=window_seasons if periodic else None, provenance={
                **provenance, "team_boxscores": data.summary["snapshots"], "coverage": data.summary["seasons"],
            })
    candidate = register_run(data_dir, output, reason=reason or f"{protocol} shadow candidate")
    write_total_calibration_view(data_dir / CURRENT_OUTPUT, data_dir / TOTAL_CALIBRATION_RESEARCH)
    return (f"Registered {candidate.model_version} ({recipe_label(candidate.members)}) for shadow forecasts, trained on "
            f"games through {max(game.game_date for game in history)}. "
            f"Report in {output.relative_to(data_dir)}")


def evaluate_ensemble(data_dir: Path, *, champion: str = BENCHMARK) -> str:
    output = data_dir / CURRENT_OUTPUT
    research = data_dir / RESEARCH / "comparisons"
    write_comparison_view(output, read_snapshot(output / "forecast_ledger.sqlite3"), champion=champion, research=research)
    write_total_calibration_view(output, data_dir / TOTAL_CALIBRATION_RESEARCH)
    if any(research.glob("*.csv")):
        return "Updated retrospective and prospective model comparison"
    return "Updated prospective comparison. Train an ensemble candidate for the retrospective report."
