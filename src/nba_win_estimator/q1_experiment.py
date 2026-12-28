"""Offline first-quarter research: chronological development folds, a frozen holdout and absence effects.

``develop`` reads only games before the first 2024-25 NBA date. It selects Ridge settings and feature sets on
the 2022-23 and 2023-24 folds, the B1 share prior on the frozen v3 Champion, the boosting gate and the B0+A
absence offsets, then freezes them in ``selection.json``. ``holdout`` checks that freeze, fits once on the dates
before 2024-25, estimates residual distributions on 2024-25 and reports 2025-26 and the observed 2026-27.
No v3 or v4 parameter is fitted. The v4 ensemble is the registered artifact, verified by its SHA-256.
"""

import argparse
import hashlib
import json
import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

import numpy as np
from sklearn.linear_model import Ridge

from .current_model import FrozenV3Model
from .daily_forecast import history_for_learning, load_frozen_model
from .data import Game
from .features import FeatureRow, Fixture
from .forecast_ledger import is_candidate, write_csv
from .model_registry import ensemble_versions, load_ensemble_version
from .modeling import TrainTransform, Vector
from .q1_absence import (
    CORE_COLUMNS,
    Absence,
    CoreIndex,
    absence_diagnostics,
    bucket_label,
    build_absences,
    core_rows,
    latest_core_rows,
)
from .q1_data import (
    Q1Label,
    download_player_boxes,
    load_player_boxes,
    player_box_provenance,
    q1_labels,
)
from .q1_features import SHARE_PRIOR_GRID, SHRINKAGE, build_q1_rows
from .q1_model import (
    ABLATION,
    ABSENCE_VARIANTS,
    COMPLEXITY,
    FEATURE_SETS,
    TARGETS,
    AbsenceOffsets,
    Q1Boost,
    Q1Ridge,
    coordinates,
    perspectives,
    point_metrics,
    q1_targets,
    rolling_average,
    scaled_league,
    scaled_team,
)
from .teams import TEAM_IDS
from .v31_experiment import _artifacts, _new_directory, _write_json
from .v40_data import load_advanced
from .v40_experiment import _block_interval, _phase, _pit_summary
from .v40_features import build_fixture_rows, build_matrix
from .v40_model import (
    ScoreCalibration,
    V40Ensemble,
    advanced_ready,
    eligible,
    member_points,
)

ENSEMBLE_VERSION = "v40-ensemble-20250413-462ab9a096eaaffe"
DEVELOPMENT_YEARS = (2023, 2024)
CALIBRATION_YEAR = 2025
REPORT_YEARS = (2026, 2027)
FIRST_V3_OUT_OF_SAMPLE_YEAR = 2023
RIDGE_ALPHAS = (1.0, 10.0, 100.0, 1000.0)
GBM_DEPTHS = (2, 3)
TIE_POINTS = 0.01
REPLAY_TOLERANCE = 1e-6
EFFECT_BOOTSTRAP = 500
EFFECT_BLOCK_DAYS = 14
SEED = 2027
VARIANTS = tuple(dict.fromkeys(ABLATION + ABSENCE_VARIANTS))
OPERATIONAL_ABSENCE = ("both_abs_bucket", "both_abs_bucket_top2")
V4_MODELS = ("B0", "B1", "B0+A")
PROTOCOL = {
    "name": "q1-phase-a", "version": 1, "population": "regular season, non-neutral, verified Q1 label",
    "development_years": list(DEVELOPMENT_YEARS), "calibration_year": CALIBRATION_YEAR,
    "report_years": list(REPORT_YEARS), "ensemble_version": ENSEMBLE_VERSION,
    "ridge_alphas": list(RIDGE_ALPHAS), "gbm_depths": list(GBM_DEPTHS), "tie_points": TIE_POINTS,
    "share_prior_grid": list(SHARE_PRIOR_GRID), "shrinkage": SHRINKAGE, "variants": list(VARIANTS),
    "operational_absence_variants": list(OPERATIONAL_ABSENCE), "selection_metric": "mean of home and away Q1 MAE",
    "gbm_gate": "selected Ridge beats B2 on the pooled folds with a 95% calendar-block CI below zero",
    "effect_bootstrap": {"replicates": EFFECT_BOOTSTRAP, "block_days": EFFECT_BLOCK_DAYS, "seed": SEED},
}
METRIC_COLUMNS = (*(f"{measure}_{target}" for target in TARGETS
                    for measure in ("mae", "rmse", "mean_signed_error")), "mean_score_mae")
COMPARISON_COLUMNS = ("cohort", "common_set", "phase", "model", "games", *METRIC_COLUMNS)
BOOTSTRAP_COLUMNS = ("cohort", "common_set", "model", "reference", "target", "games", "difference",
                     "ci_low", "ci_high", "blocks")
CALIBRATION_COLUMNS = ("model", "cohort", "common_set", "games", "calibration_games", "residual_sd_total",
                       "coverage_home_80", "coverage_home_95", "coverage_away_80", "coverage_away_95",
                       "coverage_total_80", "coverage_total_95", "pit_coverage_80", "pit_coverage_95",
                       "mean_signed_error_total", "predicted_push", "observed_push")
PIT_COLUMNS = ("model", "cohort", "common_set", "games", "bin", "bin_low", "bin_high", "count", "share",
               "expected_share")
EFFECT_COLUMNS = ("analysis", "model", "term", "bucket", "games", "estimate", "ci_low", "ci_high", "blocks", "note")
SCENARIO_COLUMNS = ("fixture_id", "game_date", "matchup", "model", "home_bucket", "away_bucket", "home_q1",
                    "away_q1", "total_q1", "observed_home_bucket", "observed_away_bucket")


@dataclass(frozen=True, slots=True)
class Inputs:
    history: list[Game]
    rows: list[FeatureRow]
    labels: dict[str, Q1Label]
    absences: dict[tuple[str, str], Absence]
    index: CoreIndex
    advanced: object
    frozen: FrozenV3Model
    calibration_start: date
    audit: dict


def _balldontlie_quarters(data_dir: Path) -> dict:
    folder = data_dir / "cache" / "balldontlie-nba-v1" / "snapshots"
    files = sorted(folder.glob("*.json")) if folder.is_dir() else []
    present = sum(b'"home_q1"' in path.read_bytes() for path in files)
    return {"snapshots": len(files), "snapshots_with_home_q1": present,
            "status": "gap" if not present else "present",
            "note": "The cached Games snapshots keep only allow-listed fields; no quarter scores to compare."
            if not present else "Quarter fields are cached but not cross-checked in Phase A."}


def prepare(data_dir: Path, *, development_only: bool, download: bool = False,
            refresh_season: int | None = None) -> Inputs:
    history, _, provenance = history_for_learning(data_dir)
    history = sorted(history, key=lambda game: (game.game_date, game.game_id))
    start = min(game.game_date for game in history if game.season_end_year == CALIBRATION_YEAR)
    if development_only:
        history = [game for game in history if game.game_date < start]
    seasons = {game.season_end_year for game in history}
    if download:
        download_player_boxes(data_dir, seasons)
    if refresh_season is not None:
        download_player_boxes(data_dir, [refresh_season], refresh=True)
    advanced = load_advanced(data_dir, history)
    labels, label_report = q1_labels(data_dir, history, advanced)
    boxes, box_report = load_player_boxes(data_dir, history, advanced, labels)
    frozen = load_frozen_model(data_dir)
    base = build_matrix(history, advanced.games, frozen.elo_config)
    absences, index = build_absences(history, boxes)
    rows = build_q1_rows(base, labels, absences)
    audit = {
        "history": {"games": len(history), "first_date": history[0].game_date.isoformat(),
                    "last_date": history[-1].game_date.isoformat(),
                    "archive_sha256": provenance.get("archive_sha256")},
        "q1_labels": label_report, "player_boxes": box_report,
        "player_box_snapshots": {year: manifest["asset"] for year, manifest in player_box_provenance(data_dir).items()
                                 if int(year) in seasons},
        "team_box_snapshots": advanced.summary["snapshots"], "absences": absence_diagnostics(history, absences, index),
        "balldontlie_quarter_scores": _balldontlie_quarters(data_dir),
        "v3_parameters_sha256": frozen.parameters_sha256,
    }
    return Inputs(history, rows, labels, absences, index, advanced, frozen, start, audit)


def _evaluation_rows(inputs: Inputs) -> list[FeatureRow]:
    return [row for row in inputs.rows if eligible(row) and row.game.game_id in inputs.labels]


def development_fingerprint(inputs: Inputs) -> str:
    """Hash every input of the development period, so the holdout can confirm the same evidence."""
    digest = hashlib.sha256()
    digest.update(inputs.frozen.parameters_sha256.encode())
    for row in inputs.rows:
        game = row.game
        if game.game_date >= inputs.calibration_start:
            continue
        label = inputs.labels.get(game.game_id)
        share = [row.features.get(f"{side}_missing_share") for side in ("home", "away")]
        item = [game.game_id, game.game_date.isoformat(), game.home_team_id, game.away_team_id, game.home_score,
                game.away_score, game.stage, game.neutral_site,
                None if label is None else [label.home_q1, label.away_q1],
                *[row.features.get(f"{side}_missing_core") for side in ("home", "away")],
                *[row.features.get(f"{side}_top2_missing") for side in ("home", "away")],
                *[None if value is None else round(value, 9) for value in share]]
        digest.update(json.dumps(item, separators=(",", ":")).encode() + b"\n")
    return digest.hexdigest()


def protocol_sha256() -> str:
    return hashlib.sha256(json.dumps(PROTOCOL, sort_keys=True).encode()).hexdigest()


def v3_points(frozen: FrozenV3Model, rows: Sequence[FeatureRow]) -> Vector:
    points = np.full((len(rows), 2), np.nan)
    if rows:
        forecasts = frozen.predict_many(rows)
        for index, (row, forecast) in enumerate(zip(rows, forecasts, strict=True)):
            if row.game.season_end_year >= FIRST_V3_OUT_OF_SAMPLE_YEAR:
                points[index] = (forecast.projected_home_points, forecast.projected_away_points)
    return points


def ensemble_points(ensemble: V40Ensemble, rows: Sequence[FeatureRow],
                    history: Sequence[Game] | None = None) -> Vector:
    """Fused v4 home and away points from stored parameters; unavailable without verified possession inputs.

    ``history`` holds the finished games M5b replays; an ensemble without M5b does not need it.
    """
    if not rows:
        return np.empty((0, 2))
    return ensemble.fusion.combine(np.stack(list(member_points(ensemble.models, rows, history).values()), axis=1))


def v4_out_of_sample_start(ensemble: V40Ensemble) -> date:
    return date.fromordinal(date.fromisoformat(ensemble.metadata["training"]["end"]).toordinal() + 1)


def v4_points(ensemble: V40Ensemble, rows: Sequence[FeatureRow], history: Sequence[Game] | None = None) -> Vector:
    start = v4_out_of_sample_start(ensemble)
    points = np.full((len(rows), 2), np.nan)
    chosen = [index for index, row in enumerate(rows) if row.game.game_date >= start]
    if chosen:
        points[chosen] = ensemble_points(ensemble, [rows[index] for index in chosen], history)
    return points


def replay_check(ensemble: V40Ensemble, rows: Sequence[FeatureRow], history: Sequence[Game] | None = None) -> dict:
    """Recompute the artifact's stored ensemble total residuals on its own calibration block."""
    start = v4_out_of_sample_start(ensemble)
    block = [row for row in rows if eligible(row) and start <= row.game.game_date <= ensemble.training_cutoff
             and advanced_ready(row)]
    stored = ensemble.calibrations["ensemble"].residual_total
    points = ensemble_points(ensemble, block, history)
    actual = np.asarray([row.game.home_score + row.game.away_score for row in block], dtype=np.float64)
    residuals = np.sort(actual - points.sum(axis=1))
    same = stored is not None and len(residuals) == len(stored)
    difference = float(np.max(np.abs(residuals - stored))) if same and len(residuals) else None
    return {"from": start.isoformat(), "through": ensemble.training_cutoff.isoformat(), "games": len(block),
            "stored_residuals": None if stored is None else len(stored), "max_abs_difference": difference,
            "identical": bool(same and difference is not None and difference < REPLAY_TOLERANCE)}


def recorded_replay(data_dir: Path, ensemble: V40Ensemble, history: Sequence[Game],
                    rows: Sequence[FeatureRow], current: Sequence[Game] | None = None) -> dict:
    """Replay the calibration block on the box-score snapshots recorded in the artifact.

    The box-score release revises old games, so a replay on the current files differs slightly from the stored
    residuals. With the recorded snapshots any difference is a real one. ``revision`` reports how far the current
    files, given as ``rows``, move the ensemble total of the same games. An artifact without recorded snapshots is
    checked on the current files.

    ``history`` holds the results of the training (``training_games.results_of_training``). When some were corrected
    since, ``current`` holds today's, those behind ``rows``, and ``revision`` covers both kinds of change.
    """
    snapshots = (ensemble.metadata.get("provenance") or {}).get("team_boxscores")
    if not snapshots:
        if current is not None:
            raise ValueError("The ensemble records no box scores, so it cannot be replayed on the results of its training")
        return {**replay_check(ensemble, rows, history), "box_scores": "current"}
    games = [game for game in history if game.game_date <= ensemble.training_cutoff]
    advanced = load_advanced(data_dir, games, recorded=snapshots)
    original = build_matrix(games, advanced.games, ensemble.elo_config)
    return {**replay_check(ensemble, original, games), "box_scores": "recorded",
            "revision": box_score_revision(ensemble, original, rows, games, current)}


def box_score_revision(ensemble: V40Ensemble, original: Sequence[FeatureRow], current: Sequence[FeatureRow],
                       history: Sequence[Game] | None = None, later: Sequence[Game] | None = None) -> dict:
    """Change of the ensemble total on the calibration block between two versions of the box scores.

    ``history`` holds the finished games behind ``original``; ``later`` those behind ``current`` when they differ.
    """
    start = v4_out_of_sample_start(ensemble)

    def block(rows: Sequence[FeatureRow]) -> dict[str, FeatureRow]:
        return {row.game.game_id: row for row in rows
                if eligible(row) and start <= row.game.game_date <= ensemble.training_cutoff and advanced_ready(row)}

    before, after = block(original), block(current)
    common = [key for key in before if key in after]
    later = history if later is None else later
    change = np.abs(ensemble_points(ensemble, [after[key] for key in common], later).sum(axis=1)
                    - ensemble_points(ensemble, [before[key] for key in common], history).sum(axis=1))
    return {"games": len(common), "changed_games": int((change >= REPLAY_TOLERANCE).sum()),
            "added_games": len(after.keys() - before.keys()), "removed_games": len(before.keys() - after.keys()),
            "max_abs_total": float(change.max()) if len(change) else 0.0,
            "mean_abs_total": float(change.mean()) if len(change) else 0.0}


def journal_check(data_dir: Path, inputs: Inputs) -> dict:
    """Compare replayed ensemble points with every stored pre-tipoff ensemble forecast in the journal."""
    path = data_dir / "exports" / "current" / "forecast_ledger.sqlite3"
    if not path.is_file():
        return {"status": "no journal"}
    by_id = {row.game.game_id: row for row in inputs.rows}
    result = {}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        for version in ensemble_versions(data_dir):
            records = [(fixture_id, payload) for fixture_id, payload in connection.execute(
                "SELECT fixture_id, payload FROM forecasts WHERE model_version = ?", (version,)).fetchall()
                if not is_candidate(json.loads(payload))]  # Candidate rows of the gate protocol are not ensemble rows
            if not records:
                continue
            ensemble = load_ensemble_version(data_dir, version)
            differences, future = [], 0
            for fixture_id, payload in records:
                body = json.loads(payload)
                row = by_id.get(fixture_id)
                if row is None:
                    fixture = Fixture(fixture_id, int(body["season_end_year"]), date.fromisoformat(body["game_date"]),
                                      body["home_team_id"], body["away_team_id"])
                    built = build_fixture_rows(inputs.history, [fixture], inputs.advanced.games, inputs.frozen.elo_config)
                    row, future = built[0], future + 1
                points = ensemble_points(ensemble, [row], inputs.history)[0]
                stored = np.asarray([body["projected_home_points"], body["projected_away_points"]], dtype=np.float64)
                differences.append(float(np.max(np.abs(points - stored))))
            result[version] = {"forecasts": len(records), "unplayed_fixtures": future,
                               "max_abs_difference": max(differences),
                               "within_0_01_points": sum(value < 0.01 for value in differences)}
    return result


def _pooled_mae(predictions: Sequence[Vector], actual: Sequence[Vector]) -> float:
    return point_metrics(np.concatenate(predictions), np.concatenate(actual))["mean_score_mae"]


def _per_game_abs(predicted: Vector, actual: Vector, target: str = "mean_score") -> Vector:
    errors = np.abs(coordinates(actual) - coordinates(predicted))
    if target == "mean_score":
        return errors[:, :2].mean(axis=1)
    return errors[:, TARGETS.index(target)]


def select_ridge(scores: Mapping[str, float]) -> str:
    """The simplest variant within ``TIE_POINTS`` of the best pooled MAE, lowest MAE among equals."""
    best = min(scores.values())
    close = [name for name in scores if scores[name] <= best + TIE_POINTS]
    return min(close, key=lambda name: (COMPLEXITY[name], scores[name]))


def select_operational(scores: Mapping[str, float]) -> str:
    """Use the live 0/1/2+ bucket; add the top-two flag only if it improves by more than ``TIE_POINTS``."""
    bucket, top2 = OPERATIONAL_ABSENCE
    return top2 if scores[top2] < scores[bucket] - TIE_POINTS else bucket


def development_folds(rows: Sequence[FeatureRow]) -> list[tuple[int, list[FeatureRow], list[FeatureRow]]]:
    """The expanding 2022-23 and 2023-24 folds: each test season is fitted on every earlier NBA date."""
    folds = []
    for year in DEVELOPMENT_YEARS:
        test = [row for row in rows if row.game.season_end_year == year]
        if not test:
            raise ValueError(f"The development fold {year} has no labelled games")
        train = [row for row in rows if row.game.game_date < test[0].game.game_date]
        folds.append((year, train, test))
    return folds


def ridge_alpha_scores(folds: Sequence[tuple[int, Sequence[FeatureRow], Sequence[FeatureRow]]],
                       labels: Mapping[str, Q1Label], variant: str) -> dict[float, float]:
    """Pooled mean home and away Q1 MAE of each Ridge alpha over the development folds."""
    actual = [q1_targets(test, labels) for _, _, test in folds]
    return {alpha: _pooled_mae([Q1Ridge.fit(train, labels, variant, alpha).predict(test) for _, train, test in folds],
                               actual)
            for alpha in RIDGE_ALPHAS}


def select_alpha(scores: Mapping[float, float]) -> float:
    """The Phase A alpha rule: the lowest pooled MAE, the first grid value among equals."""
    return min(RIDGE_ALPHAS, key=lambda alpha: scores[alpha])


def develop(inputs: Inputs) -> tuple[dict, list[dict]]:
    """Select every Phase A setting on the 2022-23 and 2023-24 folds and return the frozen selection."""
    rows = _evaluation_rows(inputs)
    if any(row.game.game_date >= inputs.calibration_start for row in rows):
        raise ValueError("Development must not read games from the calibration season or later")
    labels = inputs.labels
    folds = development_folds(rows)
    candidates: dict[str, list[Vector]] = {}
    actual, pooled_rows, v3 = [], [], []

    def add(name: str, value: Vector) -> None:
        candidates.setdefault(name, []).append(value)

    for _, train, test in folds:
        actual.append(q1_targets(test, labels))
        pooled_rows.extend(test)
        points = v3_points(inputs.frozen, test)
        v3.append(points)
        add("B2", rolling_average(test))
        add("B0-v3", scaled_league(test, points))
        for prior in SHARE_PRIOR_GRID:
            add(f"B1-v3[k={prior}]", scaled_team(test, points, prior))
        for variant in VARIANTS:
            for alpha in RIDGE_ALPHAS:
                add(f"Ridge[{variant}][alpha={alpha:g}]", Q1Ridge.fit(train, labels, variant, alpha).predict(test))
    pooled = {name: _pooled_mae(values, actual) for name, values in candidates.items()}
    alphas = {variant: min(RIDGE_ALPHAS, key=lambda alpha: pooled[f"Ridge[{variant}][alpha={alpha:g}]"])
              for variant in VARIANTS}
    variant_mae = {variant: pooled[f"Ridge[{variant}][alpha={alphas[variant]:g}]"] for variant in VARIANTS}
    share_prior = min(SHARE_PRIOR_GRID, key=lambda prior: pooled[f"B1-v3[k={prior}]"])
    selected = select_ridge({variant: variant_mae[variant] for variant in ABLATION})
    operational = select_operational(variant_mae)
    observed = np.concatenate(actual)
    ridge = np.concatenate(candidates[f"Ridge[{selected}][alpha={alphas[selected]:g}]"])
    deltas = _per_game_abs(ridge, observed) - _per_game_abs(np.concatenate(candidates["B2"]), observed)
    gate = _block_interval(pooled_rows, deltas, np.arange(len(pooled_rows)))
    passed = bool(gate and gate["confidence_interval_95"][1] < 0)
    depth = None
    if passed:
        for value in GBM_DEPTHS:
            for _, train, test in folds:
                add(f"GBM[{operational}][depth={value}]", Q1Boost.fit(train, labels, operational, value).predict(test))
            pooled[f"GBM[{operational}][depth={value}]"] = _pooled_mae(candidates[f"GBM[{operational}][depth={value}]"],
                                                                       actual)
        depth = min(GBM_DEPTHS, key=lambda value: pooled[f"GBM[{operational}][depth={value}]"])
    base = np.concatenate(candidates["B0-v3"])
    offsets = AbsenceOffsets.fit(pooled_rows, base, observed)
    candidates["B0+A-v3"] = [offsets.apply(test, values) for (_, _, test), values in zip(folds, candidates["B0-v3"],
                                                                                         strict=True)]
    pooled["B0+A-v3"] = _pooled_mae(candidates["B0+A-v3"], actual)
    comparison = []
    for name, values in candidates.items():
        for (year, _, test), predicted, observed_fold in zip(folds, values, actual, strict=True):
            comparison.append({"cohort": f"development_{year - 1}_{str(year)[-2:]}", "common_set": "all_eligible",
                               "phase": "all", "model": name, "games": len(test),
                               **point_metrics(predicted, observed_fold)})
        comparison.append({"cohort": "development_pooled", "common_set": "all_eligible", "phase": "all",
                           "model": name, "games": len(observed), **point_metrics(np.concatenate(values), observed)})
    selection = {
        "protocol": PROTOCOL, "protocol_sha256": protocol_sha256(), "input_sha256": development_fingerprint(inputs),
        "development_cutoff": inputs.calibration_start.isoformat(),
        "folds": [{"test_season_end_year": year, "fit_games": len(train), "fit_end": train[-1].game.game_date.isoformat(),
                   "test_games": len(test), "test_start": test[0].game.game_date.isoformat(),
                   "test_end": test[-1].game.game_date.isoformat()} for year, train, test in folds],
        "alphas": {variant: alphas[variant] for variant in VARIANTS},
        "variant_mean_score_mae": variant_mae, "ridge_selected": selected, "ridge_operational": operational,
        "b1_share_prior": share_prior,
        "b1_mean_score_mae": {str(prior): pooled[f"B1-v3[k={prior}]"] for prior in SHARE_PRIOR_GRID},
        "baseline_mean_score_mae": {name: pooled[name] for name in ("B2", "B0-v3", "B0+A-v3")},
        "gbm": {"gate": gate, "passed": passed, "variant": operational if passed else None, "depth": depth,
                "mean_score_mae": {str(value): pooled.get(f"GBM[{operational}][depth={value}]") for value in GBM_DEPTHS}},
        "absence_offsets": {"offsets": offsets.offsets, "intercept": offsets.intercept, "games": offsets.games,
                            "base": "B0-v3 residuals on the pooled development folds"},
    }
    return selection, comparison


def read_selection(directory: Path, inputs: Inputs) -> tuple[dict, str]:
    payload = (directory / "selection.json").read_bytes()
    selection = json.loads(payload)
    if not isinstance(selection, dict) or selection.get("protocol") != PROTOCOL \
            or selection.get("protocol_sha256") != protocol_sha256():
        raise ValueError("The development selection was made under a different protocol")
    if selection.get("artifacts") != _artifacts(directory, "selection.json"):
        raise ValueError("Development artifacts differ from the frozen selection")
    if selection.get("development_cutoff") != inputs.calibration_start.isoformat():
        raise ValueError("The calibration season start differs from the frozen selection")
    if selection.get("input_sha256") != development_fingerprint(inputs):
        raise ValueError("Development inputs changed after the selection was frozen")
    return selection, hashlib.sha256(payload).hexdigest()


def _cohort(row: FeatureRow) -> str:
    year = row.game.season_end_year
    if year == CALIBRATION_YEAR:
        return "calibration_2024_25"
    return "report_2025_26" if year == 2026 else "report_2026_27_seen"


def _absence_effects(rows: Sequence[FeatureRow], labels: Mapping[str, Q1Label], variant: str, alpha: float) -> list[dict]:
    """Ridge absence coefficients in points with a calendar-block bootstrap over the fit window."""
    model = Q1Ridge.fit(rows, labels, variant, alpha)
    point = model.effects()
    names = FEATURE_SETS[variant]
    values = perspectives(rows)
    matrix = np.asarray([[np.nan if item[name] is None else item[name] for name in names] for item in values],
                        dtype=np.float64)
    targets = q1_targets(rows, labels).ravel()
    blocks = np.repeat([row.game.game_date.toordinal() // EFFECT_BLOCK_DAYS for row in rows], 2)
    keys = np.unique(blocks)
    members = [np.flatnonzero(blocks == key) for key in keys]
    positions = [index for index, name in enumerate(names) if name in point]
    generator = np.random.default_rng(SEED)
    draws = []
    for _ in range(EFFECT_BOOTSTRAP):
        sample = np.concatenate([members[index] for index in generator.integers(len(keys), size=len(keys))])
        transform = TrainTransform.fit(matrix[sample])
        fitted = Ridge(alpha=alpha, solver="cholesky").fit(transform.apply(matrix[sample]), targets[sample])
        draws.append([fitted.coef_[index] / transform.scales[index] for index in positions])
    draws = np.asarray(draws)
    effect_names = [names[index] for index in positions]
    result = []
    for column, name in enumerate(effect_names):
        low, high = np.quantile(draws[:, column], [0.025, 0.975])
        flagged = int(np.sum(np.nan_to_num(matrix[:, names.index(name)]) > 0))
        result.append({"analysis": "ridge_coefficient", "model": f"Ridge[{variant}]", "term": name, "bucket": "",
                       "games": flagged, "estimate": point[name], "ci_low": float(low), "ci_high": float(high),
                       "blocks": len(keys),
                       "note": "points per unit; games counts team perspectives in the fit window with the input set"})
    for bucket, suffix in (("1", "missing_1"), ("2+", "missing_2plus")):
        own, opp = f"own_{suffix}", f"opp_{suffix}"
        if own in effect_names and opp in effect_names:
            combined = draws[:, effect_names.index(own)] + draws[:, effect_names.index(opp)]
            low, high = np.quantile(combined, [0.025, 0.975])
            result.append({"analysis": "ridge_total_effect", "model": f"Ridge[{variant}]", "term": "q1_total",
                           "bucket": bucket, "games": "", "estimate": point[own] + point[opp], "ci_low": float(low),
                           "ci_high": float(high), "blocks": len(keys),
                           "note": "Q1 total change when one team has this bucket and the other has none"})
    return result


def _bucket_residuals(rows: Sequence[FeatureRow], predicted: Vector, actual: Vector, model: str, cohort: str) -> list[dict]:
    """Mean team Q1 residual (actual minus predicted) by own and opponent bucket, with calendar-block CIs."""
    doubled = [row for row in rows for _ in range(2)]
    residuals = (actual - predicted).ravel()
    result = []
    for role, side_of in (("own", lambda side: side), ("opp", lambda side: "away" if side == "home" else "home")):
        buckets = np.asarray([
            -1 if (value := row.features.get(f"{side_of(side)}_missing_bucket")) is None else value
            for row in rows for side in ("home", "away")])
        for bucket in (0, 1, 2):
            indices = np.flatnonzero((buckets == bucket) & np.isfinite(residuals))
            interval = _block_interval(doubled, residuals, indices) if len(indices) else None
            result.append({"analysis": f"residual_by_{role}_bucket", "model": model, "term": cohort,
                           "bucket": bucket_label(bucket), "games": len(indices),
                           "estimate": float(residuals[indices].mean()) if len(indices) else None,
                           "ci_low": interval["confidence_interval_95"][0] if interval else None,
                           "ci_high": interval["confidence_interval_95"][1] if interval else None,
                           "blocks": interval["blocks"] if interval else None,
                           "note": "games counts team-games; team Q1 points, actual minus predicted"})
    return result


def _calibration_rows(name: str, calibration: ScoreCalibration, predicted: Vector, actual: Vector, cohort: str,
                      common_set: str, calibration_games: int) -> tuple[dict, list[dict]]:
    totals, observed = predicted.sum(axis=1), actual.sum(axis=1)
    intervals = calibration.intervals(predicted)
    pairs = coordinates(actual)
    # Interval coordinates follow v4: home, away, margin, total.
    covered = {(target, level): float(np.mean((intervals[:, j, i, 0] <= pairs[:, k]) & (pairs[:, k] <= intervals[:, j, i, 1])))
               for j, level in enumerate((80, 95)) for target, i, k in (("home", 0, 0), ("away", 1, 1), ("total", 3, 2))}
    pit = calibration.total_pit(totals, observed)
    summary = _pit_summary(pit, observed - totals)
    pushes = []
    for total, outcome in zip(totals, observed, strict=True):
        line = float(np.floor(calibration.fair_total(total) + 0.5))
        pushes.append((calibration.total_probabilities(total, line)[2], float(outcome == line)))
    push = np.asarray(pushes)
    row = {"model": name, "cohort": cohort, "common_set": common_set, "games": len(totals),
           "calibration_games": calibration_games, "residual_sd_total": float(np.std(calibration.residual_total)),
           **{f"coverage_{target}_{level}": value for (target, level), value in covered.items()},
           "pit_coverage_80": summary["coverage_80"], "pit_coverage_95": summary["coverage_95"],
           "mean_signed_error_total": summary["mean_signed_error"],
           "predicted_push": float(push[:, 0].mean()), "observed_push": float(push[:, 1].mean())}
    bins = [{"model": name, "cohort": cohort, "common_set": common_set, "games": len(totals),
             "expected_share": summary["expected_share"], **item} for item in summary["bins"]]
    return row, bins


def _scenarios(rows: Sequence[FeatureRow], models: Mapping[str, object], v4: Vector,
               offsets: AbsenceOffsets) -> list[dict]:
    """Home bucket x away bucket forecasts for the first three fixtures of the last report date."""
    available = [index for index, row in enumerate(rows) if np.all(np.isfinite(v4[index]))]
    if not available:
        return []
    last = max(rows[index].game.game_date for index in available)
    chosen = sorted((index for index in available if rows[index].game.game_date == last),
                    key=lambda index: rows[index].game.game_id)[:3]
    result = []
    for index in chosen:
        row = rows[index]
        for home in (0, 1, 2):
            for away in (0, 1, 2):
                features = dict(row.features)
                for side, bucket in (("home", home), ("away", away)):
                    features.update({f"{side}_missing_bucket": bucket, f"{side}_missing_core": bucket,
                                     f"{side}_top2_missing": 0, f"{side}_missing_share": None})
                scenario = replace(row, features=features)
                base = scaled_league([scenario], v4[index][None, :])
                predictions = {"B0": base, "B0+A": offsets.apply([scenario], base)}
                predictions.update({name: model.predict([scenario]) for name, model in models.items()})
                for name, value in predictions.items():
                    result.append({
                        "fixture_id": row.game.game_id, "game_date": row.game.game_date.isoformat(),
                        "matchup": f"{row.game.away_team_id} @ {row.game.home_team_id}", "model": name,
                        "home_bucket": bucket_label(home), "away_bucket": bucket_label(away),
                        "home_q1": float(value[0, 0]), "away_q1": float(value[0, 1]), "total_q1": float(value[0].sum()),
                        "observed_home_bucket": bucket_label(row.features.get("home_missing_bucket")),
                        "observed_away_bucket": bucket_label(row.features.get("away_missing_bucket")),
                    })
    return result


def holdout(inputs: Inputs, selection: dict, ensemble: V40Ensemble) -> dict:
    """Fit once before 2024-25, take residuals from 2024-25 and score the report seasons with frozen settings."""
    labels = inputs.labels
    rows = _evaluation_rows(inputs)
    fit_rows = [row for row in rows if row.game.game_date < inputs.calibration_start]
    scored = [row for row in rows if row.game.season_end_year in (CALIBRATION_YEAR, *REPORT_YEARS)]
    actual = q1_targets(scored, labels)
    v3, v4 = v3_points(inputs.frozen, scored), v4_points(ensemble, scored, inputs.history)
    alphas = selection["alphas"]
    ridges = {variant: Q1Ridge.fit(fit_rows, labels, variant, alphas[variant]) for variant in VARIANTS}
    offsets = AbsenceOffsets(selection["absence_offsets"]["offsets"], selection["absence_offsets"]["intercept"],
                             selection["absence_offsets"]["games"])
    prior = selection["b1_share_prior"]
    predictions = {"B0": scaled_league(scored, v4), "B1": scaled_team(scored, v4, prior)}
    predictions["B0+A"] = offsets.apply(scored, predictions["B0"])
    predictions["B0-v3"] = scaled_league(scored, v3)
    predictions["B1-v3"] = scaled_team(scored, v3, prior)
    predictions["B0+A-v3"] = offsets.apply(scored, predictions["B0-v3"])
    predictions["B2"] = rolling_average(scored)
    predictions.update({f"Ridge[{variant}]": model.predict(scored) for variant, model in ridges.items()})
    gbm = selection["gbm"]
    scenario_models = {f"Ridge[{selection['ridge_operational']}]": ridges[selection["ridge_operational"]]}
    if gbm["passed"]:
        boost = Q1Boost.fit(fit_rows, labels, gbm["variant"], gbm["depth"])
        predictions[f"GBM[{gbm['variant']}]"] = boost.predict(scored)
        scenario_models[f"GBM[{gbm['variant']}]"] = boost
    names = list(predictions)
    finite = {name: np.all(np.isfinite(value), axis=1) for name, value in predictions.items()}
    cohorts = np.asarray([_cohort(row) for row in scored])
    phases = np.asarray([_phase(row) for row in scored])
    sets = {
        "v4_common": (names, np.all([finite[name] for name in names], axis=0)),
        "all_eligible": ([name for name in names if name not in V4_MODELS],
                         np.all([finite[name] for name in names if name not in V4_MODELS], axis=0)),
    }
    calibration_mask = cohorts == "calibration_2024_25"
    calibrations, calibration_games = {}, {}
    for name, value in predictions.items():
        mask = calibration_mask & finite[name]
        calibrations[name] = ScoreCalibration.fit(value[mask], actual[mask], "normal")
        calibration_games[name] = int(mask.sum())
    report_cohorts = {"calibration_2024_25": calibration_mask, "report_2025_26": cohorts == "report_2025_26",
                      "report_2026_27_seen": cohorts == "report_2026_27_seen",
                      "report_all": np.isin(cohorts, ("report_2025_26", "report_2026_27_seen"))}
    comparison, bootstrap, calibration_rows, pit_rows = [], [], [], []
    for set_name, (members, common) in sets.items():
        reference = "B0" if set_name == "v4_common" else "B0-v3"
        for cohort, cohort_mask in report_cohorts.items():
            for phase in ("all", "early", "middle", "late"):
                mask = common & cohort_mask & (phases == phase if phase != "all" else True)
                indices = np.flatnonzero(mask)
                if not len(indices):
                    continue
                for name in members:
                    comparison.append({"cohort": cohort, "common_set": set_name, "phase": phase, "model": name,
                                       "games": len(indices), **point_metrics(predictions[name][indices], actual[indices])})
            indices = np.flatnonzero(common & cohort_mask)
            if cohort == "calibration_2024_25" or not len(indices):
                continue
            for name in members:
                if name != reference:
                    for target in ("mean_score", *TARGETS):
                        deltas = (_per_game_abs(predictions[name], actual, target)
                                  - _per_game_abs(predictions[reference], actual, target))
                        interval = _block_interval(scored, deltas, indices)
                        bootstrap.append({"cohort": cohort, "common_set": set_name, "model": name, "reference": reference,
                                          "target": target, "games": len(indices),
                                          "difference": float(deltas[indices].mean()),
                                          "ci_low": interval["confidence_interval_95"][0] if interval else None,
                                          "ci_high": interval["confidence_interval_95"][1] if interval else None,
                                          "blocks": interval["blocks"] if interval else None})
                row, bins = _calibration_rows(name, calibrations[name], predictions[name][indices], actual[indices],
                                              cohort, set_name, calibration_games[name])
                calibration_rows.append(row)
                pit_rows.extend(bins)
    report_mask = report_cohorts["report_all"]
    effects = _absence_effects(fit_rows, labels, selection["ridge_operational"], alphas[selection["ridge_operational"]])
    for share_variant in ("both_abs_share",):
        effects.extend(_absence_effects(fit_rows, labels, share_variant, alphas[share_variant]))
    for set_name, model in (("v4_common", "B0"), ("all_eligible", "B0-v3"),
                            ("v4_common", f"Ridge[{selection['ridge_selected']}]"),
                            ("v4_common", f"Ridge[{selection['ridge_operational']}]")):
        indices = np.flatnonzero(sets[set_name][1] & report_mask)
        effects.extend(_bucket_residuals([scored[index] for index in indices], predictions[model][indices],
                                         actual[indices], model, f"report_all|{set_name}"))
    accuracy = []
    buckets = np.asarray([[row.features.get(f"{side}_missing_bucket") for side in ("home", "away")] for row in scored],
                         dtype=object)
    known = np.asarray([None not in pair for pair in buckets])
    zero = known & np.asarray([pair[0] == 0 and pair[1] == 0 for pair in buckets])
    for set_name, (members, common) in sets.items():
        for group, mask in (("both_zero", zero), ("any_absence", known & ~zero), ("unknown", ~known)):
            indices = np.flatnonzero(common & report_mask & mask)
            if not len(indices):
                continue
            for name in members:
                accuracy.append({"cohort": "report_all", "common_set": set_name, "phase": group, "model": name,
                                 "games": len(indices), **point_metrics(predictions[name][indices], actual[indices])})
    scenario_rows = _scenarios([scored[index] for index in np.flatnonzero(report_mask)], scenario_models,
                               v4[report_mask], offsets)
    verdict = []
    for row in bootstrap:
        if row["cohort"] == "report_all" and row["common_set"] == "v4_common" and row["target"] in ("mean_score", "total"):
            verdict.append({**row, "beats_reference": bool(row["ci_high"] is not None and row["ci_high"] < 0),
                            "worse_than_reference": bool(row["ci_low"] is not None and row["ci_low"] > 0)})
    forecasts = []
    for index, row in enumerate(scored):
        item = {"fixture_id": row.game.game_id, "game_date": row.game.game_date.isoformat(),
                "season_end_year": row.game.season_end_year, "cohort": cohorts[index], "phase": phases[index],
                "home_team_id": row.game.home_team_id, "away_team_id": row.game.away_team_id,
                "home_q1": int(actual[index, 0]), "away_q1": int(actual[index, 1]),
                "total_q1": int(actual[index].sum()),
                **{f"{side}_{name}": row.features.get(f"{side}_{name}") for side in ("home", "away")
                   for name in ("missing_core", "missing_bucket", "top2_missing", "missing_share")},
                "v3_home_points": v3[index, 0], "v3_away_points": v3[index, 1],
                "v4_home_points": v4[index, 0], "v4_away_points": v4[index, 1],
                "v4_common": bool(sets["v4_common"][1][index])}
        for name, value in predictions.items():
            item.update({f"{name}|home": value[index, 0], f"{name}|away": value[index, 1],
                         f"{name}|total": value[index].sum()})
        forecasts.append({key: "" if isinstance(value, float) and not np.isfinite(value) else value
                          for key, value in item.items()})
    summary = {
        "fit": {"games": len(fit_rows), "start": fit_rows[0].game.game_date.isoformat(),
                "end": fit_rows[-1].game.game_date.isoformat()},
        "calibration": {"from": inputs.calibration_start.isoformat(), "games": calibration_games,
                        "v4_out_of_sample_from": v4_out_of_sample_start(ensemble).isoformat()},
        "report": {cohort: int(mask.sum()) for cohort, mask in report_cohorts.items()},
        "common_games": {cohort: {set_name: int((common & mask).sum()) for set_name, (_, common) in sets.items()}
                         for cohort, mask in report_cohorts.items()},
        "models": names, "ridge_selected": f"Ridge[{selection['ridge_selected']}]",
        "ridge_operational": f"Ridge[{selection['ridge_operational']}]", "verdict": verdict,
        "ridge_coefficients": {variant: model.model.parameters() for variant, model in ridges.items()},
    }
    return {"forecasts": forecasts, "comparison": comparison, "bootstrap": bootstrap, "calibration": calibration_rows,
            "pit": pit_rows, "effects": effects, "accuracy": accuracy, "scenarios": scenario_rows, "summary": summary,
            "forecast_columns": list(forecasts[0])}


def _publish_common(pending: Path, inputs: Inputs) -> None:
    _write_json(pending / "coverage.json", inputs.audit)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("develop", "holdout"))
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--output-dir", type=Path, default=None, help="Defaults to DATA_DIR/q1/exports")
    parser.add_argument("--download", action="store_true", help="Download missing player box seasons into data/q1")
    parser.add_argument("--refresh-season", type=int, help="Recheck one season's player box release")
    args = parser.parse_args(argv)
    output = args.output_dir or args.data_dir / "q1" / "exports"
    if args.command == "develop":
        inputs = prepare(args.data_dir, development_only=True, download=args.download,
                         refresh_season=args.refresh_season)
        selection, comparison = develop(inputs)
        with _new_directory(output / "development") as pending:
            write_csv(pending / "development_comparison.csv", COMPARISON_COLUMNS, comparison)
            _publish_common(pending, inputs)
            selection["artifacts"] = _artifacts(pending, "selection.json")
            _write_json(pending / "selection.json", selection)
        print(f"Selected Ridge[{selection['ridge_selected']}], operational Ridge[{selection['ridge_operational']}], "
              f"B1 prior {selection['b1_share_prior']}, GBM gate {'passed' if selection['gbm']['passed'] else 'closed'}.")
        print(f"Saved the frozen selection to {output / 'development' / 'selection.json'}")
        return
    inputs = prepare(args.data_dir, development_only=False, download=args.download,
                     refresh_season=args.refresh_season)
    selection, selection_sha = read_selection(output / "development", inputs)
    ensemble = load_ensemble_version(args.data_dir, ENSEMBLE_VERSION)
    if ensemble.elo_config != inputs.frozen.elo_config:
        raise ValueError("The registered ensemble uses a different Elo configuration")
    inputs.audit["v4_replay"] = {"artifact": ENSEMBLE_VERSION, "artifact_sha256": ensemble.parameters_sha256,
                                 "calibration_block": recorded_replay(args.data_dir, ensemble, inputs.history,
                                                                      inputs.rows),
                                 "journal": journal_check(args.data_dir, inputs)}
    result = holdout(inputs, selection, ensemble)
    result["summary"].update({"selection_sha256": selection_sha, "protocol_sha256": protocol_sha256()})
    last = inputs.history[-1].game_date
    next_day = date.fromordinal(last.toordinal() + 1)
    with _new_directory(output / "holdout") as pending:
        write_csv(pending / "forecasts.csv", tuple(result["forecast_columns"]), result["forecasts"])
        write_csv(pending / "comparison.csv", COMPARISON_COLUMNS, result["comparison"])
        write_csv(pending / "absence_accuracy.csv", COMPARISON_COLUMNS, result["accuracy"])
        write_csv(pending / "bootstrap.csv", BOOTSTRAP_COLUMNS, result["bootstrap"])
        write_csv(pending / "calibration.csv", CALIBRATION_COLUMNS, result["calibration"])
        write_csv(pending / "pit.csv", PIT_COLUMNS, result["pit"])
        write_csv(pending / "absence_effects.csv", EFFECT_COLUMNS, result["effects"])
        write_csv(pending / "scenarios.csv", SCENARIO_COLUMNS, result["scenarios"])
        write_csv(pending / "core_players.csv", CORE_COLUMNS, core_rows(inputs.history, inputs.absences))
        write_csv(pending / "core_players_latest.csv", CORE_COLUMNS,
                  latest_core_rows(inputs.index, TEAM_IDS, inputs.history[-1].season_end_year, next_day))
        _publish_common(pending, inputs)
        _write_json(pending / "summary.json", result["summary"])
    for row in result["summary"]["verdict"]:
        print(f"{row['model']} vs {row['reference']} ({row['target']}): {row['difference']:+.3f} "
              f"[{row['ci_low']}, {row['ci_high']}]")
    print(f"Saved the holdout report to {output / 'holdout'}")


if __name__ == "__main__":
    main()
