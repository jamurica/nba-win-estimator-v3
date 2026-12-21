"""Out-of-sample forecasts for the market benchmark, replayed from frozen parameters without any refit.

The v4 ensemble is the fixed-protocol artifact ``v40-ensemble-20250413-462ab9a096eaaffe``; its feature rows use the
team box-score snapshots recorded in the artifact, so the replay reproduces the stored retrospective evaluation.
The v3 Champion is the frozen v3 fit. Elo is the fixed E0 configuration. Every replay is checked against stored
results before it is used.

The margin season table (decision D2) reruns the season-ahead recipe of ``bias_drift`` for the home margin. It refits
M2 and M3 on strictly earlier NBA dates only to measure how the median margin error moves between seasons; nothing
is registered or written outside the benchmark export.
"""

import csv
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np

from .bias_drift import ENSEMBLE_SETTINGS, _summary
from .bias_pricing import Prior, read_table
from .current_model import FrozenV3Model
from .features import FeatureRow
from .v40_experiment import BatchPrediction, _batch, _metrics
from .v40_model import MODEL_NAMES, BaseModel, V40Ensemble, advanced_ready, eligible

ENSEMBLE_VERSION = "v40-ensemble-20250413-462ab9a096eaaffe"
REPORT_SEASON = 2026
REFERENCE_SEASON = 2025
V3_SEASONS = (2023, 2024, 2025, 2026)
FIRST_PRIOR_SEASON = 2021
COMPARISON = Path("exports/v40/comparisons") / f"{ENSEMBLE_VERSION}.csv"
V32_RUN = Path("exports/v32/evaluations/8f66dccf171a75c8f4d0")
V3_GAMES = Path("exports/modeling/holdout/games.csv")
GATE_TOLERANCE = 1e-9
PRIOR_TOLERANCE = 0.01
GATE_METRICS = ("games", "mean_score_mae", "mae_margin", "rmse_margin", "bias_margin", "mae_total", "rmse_total",
                "bias_total", "brier_score", "log_loss")


class ReproductionError(RuntimeError):
    """A replay did not reproduce stored results: the benchmark stops."""


def _read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


@dataclass(frozen=True, slots=True)
class Replay:
    """Eligible rows in date order with every model's forecast; NaN marks an unavailable forecast."""

    rows: list[FeatureRow]
    points: dict[str, np.ndarray]
    probability: dict[str, np.ndarray]
    ensemble: V40Ensemble
    frozen: FrozenV3Model
    checks: dict

    def index(self) -> dict[str, int]:
        return {row.game.game_id: position for position, row in enumerate(self.rows)}


def recorded_rows(data_dir: Path, history: Sequence, ensemble: V40Ensemble) -> list[FeatureRow]:
    """Feature rows on the box-score snapshots recorded with the artifact (as ``q1_experiment.recorded_replay``)."""
    from .v40_data import load_advanced
    from .v40_features import build_matrix

    snapshots = (ensemble.metadata.get("provenance") or {}).get("team_boxscores")
    if not snapshots:
        raise ReproductionError("The ensemble artifact records no box-score snapshots")
    advanced = load_advanced(data_dir, history, recorded=snapshots)
    return build_matrix(history, advanced.games, ensemble.elo_config)


def replay(data_dir: Path, history: Sequence, current_rows: Sequence[FeatureRow]) -> Replay:
    from .daily_forecast import load_frozen_model
    from .model_registry import load_ensemble_version

    ensemble = load_ensemble_version(data_dir, ENSEMBLE_VERSION)
    frozen = load_frozen_model(data_dir)
    rows = sorted((row for row in recorded_rows(data_dir, history, ensemble) if eligible(row)),
                  key=lambda row: (row.game.game_date, row.game.game_id))
    points = {name: model.predict(rows) for name, model in ensemble.models.items()}
    points["ensemble"] = ensemble.fusion.combine(np.stack([points[name] for name in MODEL_NAMES], axis=1))
    v3 = frozen.predict_many(rows)
    points["v3"] = np.asarray([(item.projected_home_points, item.projected_away_points) for item in v3])
    probability = {"v3": np.asarray([item.home_win_probability for item in v3]),
                   "elo": np.asarray([row.elo_home_win_probability for row in rows])}
    for name in (*MODEL_NAMES, "ensemble"):
        batch = _batch(points[name], ensemble.calibrations[name])
        probability[name] = batch.probabilities
    checks = {"ensemble": ensemble_gate(data_dir, ensemble, rows, points, probability),
              "v3": v3_gate(data_dir, rows, points, probability),
              "elo": elo_gate(data_dir, rows),
              "box_score_revision": revision(ensemble, rows, current_rows)}
    return Replay(rows, points, probability, ensemble, frozen, checks)


def _out_of_sample(ensemble: V40Ensemble, rows: Sequence[FeatureRow], season: int) -> np.ndarray:
    return np.asarray([row.game.season_end_year == season and row.game.game_date > ensemble.training_cutoff
                       for row in rows])


def ensemble_gate(data_dir: Path, ensemble: V40Ensemble, rows: Sequence[FeatureRow], points: Mapping,
                  probability: Mapping) -> dict:
    """Recompute the stored 2025-26 comparison rows of the ensemble, M1-M4 and v3 on the same games."""
    stored = {row["variant"]: row for row in _read_csv(data_dir / COMPARISON)
              if row["cohort"] == "retrospective_2025_26" and row["phase"] == "all"}
    actual = np.asarray([(row.game.home_score, row.game.away_score) for row in rows], dtype=float)
    season = _out_of_sample(ensemble, rows, REPORT_SEASON)
    indices = np.flatnonzero(season & np.all(np.isfinite(points["ensemble"]), axis=1))
    result = {}
    for name in (*MODEL_NAMES, "ensemble", "v3"):
        batch = BatchPrediction(points[name], probability[name])
        metrics, _ = _metrics(actual, batch, indices)
        metrics["games"] = len(indices)
        differences = {key: abs(float(metrics[key]) - float(stored[name][key])) for key in GATE_METRICS}
        result[name] = {"games": len(indices), "max_abs_difference": max(differences.values()),
                        "differences": differences}
    worst = max(item["max_abs_difference"] for item in result.values())
    if worst >= GATE_TOLERANCE:
        raise ReproductionError(f"The ensemble replay differs from the stored comparison by {worst}")
    return {"stored": COMPARISON.as_posix(), "tolerance": GATE_TOLERANCE, "models": result, "passed": True}


def v3_gate(data_dir: Path, rows: Sequence[FeatureRow], points: Mapping, probability: Mapping) -> dict:
    """Frozen v3 per-season metrics against the v3.2 evaluation and per-game 2022-23 forecasts against v3."""
    stored = {int(row["season_end_year"]): row for row in _read_csv(data_dir / V32_RUN / "metrics.csv")
              if row["model_version"] == "frozen_v3"}
    seasons = {}
    actual = np.asarray([(row.game.home_score, row.game.away_score) for row in rows], dtype=float)
    for season in V3_SEASONS:
        chosen = np.flatnonzero([row.game.season_end_year == season for row in rows])
        observed = (actual[chosen, 0] > actual[chosen, 1]).astype(float)
        p = probability["v3"][chosen]
        margin = points["v3"][chosen, 0] - points["v3"][chosen, 1]
        total = points["v3"][chosen].sum(axis=1)
        values = {
            "games": len(chosen),
            "log_loss": float(np.mean(-observed * np.log(p) - (1 - observed) * np.log1p(-p))),
            "brier": float(np.mean((p - observed) ** 2)),
            "margin_mae": float(np.mean(np.abs(margin - (actual[chosen, 0] - actual[chosen, 1])))),
            "total_mae": float(np.mean(np.abs(total - actual[chosen].sum(axis=1)))),
        }
        differences = {key: abs(value - float(stored[season][key])) for key, value in values.items()}
        seasons[season] = {**values, "max_abs_difference": max(differences.values())}
    by_id = {row.game.game_id: position for position, row in enumerate(rows)}
    per_game = []
    for item in _read_csv(data_dir / V3_GAMES):
        position = by_id[item["game_id"]]
        margin = points["v3"][position, 0] - points["v3"][position, 1]
        per_game.append(max(abs(margin - float(item["projected_margin"])),
                            abs(points["v3"][position].sum() - float(item["projected_total"])),
                            abs(probability["v3"][position] - float(item["p_selected_home"]))))
    worst = max(max(item["max_abs_difference"] for item in seasons.values()), max(per_game))
    if worst >= 1e-6:
        raise ReproductionError(f"The frozen v3 replay differs from stored results by {worst}")
    return {"seasons": seasons, "games_2022_23": len(per_game), "max_abs_difference_2022_23": max(per_game),
            "tolerance": 1e-6, "passed": True}


def elo_gate(data_dir: Path, rows: Sequence[FeatureRow]) -> dict:
    stored = {row["game_id"]: float(row["p_home_win"]) for row in _read_csv(data_dir / V32_RUN / "rating_replay.csv")
              if row["rating_variant"] == "E0"}
    differences = [abs(row.elo_home_win_probability - stored[row.game.game_id])
                   for row in rows if row.game.game_id in stored]
    worst = max(differences)
    if worst >= 1e-9:
        raise ReproductionError(f"Elo differs from the stored E0 replay by {worst}")
    return {"games": len(differences), "max_abs_difference": worst, "passed": True}


def revision(ensemble: V40Ensemble, recorded: Sequence[FeatureRow], current: Sequence[FeatureRow]) -> dict:
    """How far the current box-score files move the 2025-26 ensemble forecasts (diagnostic only)."""
    after = {row.game.game_id: row for row in current if eligible(row)}
    before = [row for row in recorded if row.game.season_end_year == REPORT_SEASON and advanced_ready(row)
              and row.game.game_id in after and advanced_ready(after[row.game.game_id])]

    def ensemble_points(rows):
        stack = np.stack([ensemble.models[name].predict(rows) for name in MODEL_NAMES], axis=1)
        return ensemble.fusion.combine(stack)

    old = ensemble_points(before)
    new = ensemble_points([after[row.game.game_id] for row in before])
    total, margin = np.abs(new.sum(1) - old.sum(1)), np.abs((new[:, 0] - new[:, 1]) - (old[:, 0] - old[:, 1]))
    return {"games": len(before), "changed_total": int((total > 1e-6).sum()), "max_abs_total": float(total.max()),
            "mean_abs_total": float(total.mean()), "max_abs_margin": float(margin.max()),
            "mean_abs_margin": float(margin.mean())}


# --- Season-ahead margin medians (decision D2) -----------------------------------------------------------------


def margin_season_table(rows: Sequence[FeatureRow], labels: Mapping, ensemble: V40Ensemble,
                        frozen: FrozenV3Model) -> dict:
    """Median margin errors (actual minus forecast) per season from season-ahead refits, before 2025-26 only.

    ``rows`` are built on the current box-score files, as ``bias_drift`` does. The ensemble refits must reproduce
    the committed total medians of ``season_bias.json`` within 0.01 points.
    """
    ordered = sorted((row for row in rows if eligible(row)), key=lambda row: (row.game.game_date, row.game.game_id))
    weights = dict(zip(MODEL_NAMES, ensemble.fusion.margin, strict=True))
    if ensemble.fusion.margin != ensemble.fusion.total or abs(sum(weights[n] for n in ENSEMBLE_SETTINGS) - 1) > 1e-6:
        raise ReproductionError("The margin weights are not the shared M2/M3 weights of the season refits")
    committed = {row["season_end_year"]: row for row in read_table()["families"]["ensemble"]["total"]}
    table: dict[str, list[dict]] = {"ensemble": [], "v3": [], "ensemble_total_check": []}
    for season in range(FIRST_PRIOR_SEASON, REPORT_SEASON):
        test = [row for row in ordered if row.game.season_end_year == season]
        train = [row for row in ordered if row.game.game_date < test[0].game.game_date]
        ready = [row for row in test if advanced_ready(row)]
        points = sum(weights[name] * BaseModel.fit(name, train, labels, tuning).predict(ready)
                     for name, tuning in ENSEMBLE_SETTINGS.items())
        actual = np.asarray([(row.game.home_score, row.game.away_score) for row in ready], dtype=float)
        last = ready[-1].game.game_date.isoformat()
        table["ensemble"].append(_summary(season, (actual[:, 0] - actual[:, 1]) - (points[:, 0] - points[:, 1]), last))
        total = _summary(season, actual.sum(axis=1) - points.sum(axis=1), last)
        total["committed_median"] = committed[season]["median"]
        total["difference"] = abs(total["median"] - committed[season]["median"])
        table["ensemble_total_check"].append(total)
        if season >= V3_SEASONS[0]:
            forecasts = frozen.predict_many(test)
            margin = np.asarray([item.projected_margin for item in forecasts])
            observed = np.asarray([row.game.home_score - row.game.away_score for row in test], dtype=float)
            table["v3"].append(_summary(season, observed - margin, test[-1].game.game_date.isoformat()))
    worst = max(row["difference"] for row in table["ensemble_total_check"])
    table["total_gate"] = {"max_abs_difference": worst, "tolerance": PRIOR_TOLERANCE, "passed": worst <= PRIOR_TOLERANCE}
    if worst > PRIOR_TOLERANCE:
        raise ReproductionError(f"The season refits differ from season_bias.json totals by {worst:.4f} points")
    return table


def prior(seasons: Sequence[Mapping], before: int) -> Prior | None:
    """The prior from season medians strictly before ``before``; None with fewer than two seasons."""
    chosen = [row for row in seasons if row["season_end_year"] < before]
    if len(chosen) < 2:
        return None
    return Prior.from_seasons([row["median"] for row in chosen], [row["se"] for row in chosen])


def total_prior_rows(before: int = REPORT_SEASON) -> list[dict]:
    return [row for row in read_table()["families"]["ensemble"]["total"] if row["season_end_year"] < before]


def prior_fields(value: Prior | None, seasons: Sequence[Mapping], before: int) -> dict:
    if value is None:
        return {"available": False}
    used = [row["season_end_year"] for row in seasons if row["season_end_year"] < before]
    return {"available": True, "mean": value.mean, "tau": value.tau, "se_mean": value.se_mean,
            "sd": value.variance ** 0.5, "seasons": used}


def team_game_numbers(history: Sequence) -> dict[tuple[str, str], tuple[int, int]]:
    """(fixture, team) -> (game number, season total) among regular-season games, from the season schedule."""
    by_team: dict[tuple[int, str], list] = {}
    for game in sorted(history, key=lambda game: (game.game_date, game.game_id)):
        if game.stage != "regular":
            continue
        for team in (game.home_team_id, game.away_team_id):
            by_team.setdefault((game.season_end_year, team), []).append(game.game_id)
    result = {}
    for (_, team), games in by_team.items():
        for number, game_id in enumerate(games, start=1):
            result[(game_id, team)] = (number, len(games))
    return result


def first_date(rows: Sequence[FeatureRow], season: int) -> date:
    return min(row.game.game_date for row in rows if row.game.season_end_year == season)
