"""Season-ahead emulation of the fixed v4 protocol for the recalibration study (docs/RECALIBRATION_PROTOCOL.md).

For each season k, G_k reruns the fixed protocol as it would have run before season k:

- season k - 1 supplies the fusion dates (first two thirds) and the calibration block (last third);
- the hyperparameters are frozen at the fixed artifact's values;
- fusion, models and calibrations are refit on earlier dates only, with the production functions of
  ``v40_experiment``.

The existing minimums are never relaxed: a season that fails one is dropped. F_k is the ``bias_drift`` recipe (M2 and
M3 with the frozen shared weights, trained on every date before season k), used only to size the ensemble gate.

Each finished season is written to a cache keyed by the hash of the code and of the inputs, so an interrupted run
resumes without refitting it. Nothing is registered and nothing is written to the data directory.
"""

import hashlib
import json
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np

from .v40_model import (
    MODEL_NAMES,
    BaseModel,
    ScoreCalibration,
    advanced_ready,
    eligible,
)

FIXED_VERSION = "v40-ensemble-20250413-462ab9a096eaaffe"
TUNING = {"M1": 10, "M2": 160, "M3": 100, "M4": 2}
F_SETTINGS = {"M2": 160, "M3": 100}
FIRST_SEASON = 2021
LAST_SEASON = 2026
GATE_TOLERANCE = 1e-9
BENCHMARK_GAMES = 1222  # cohort C4 of the market benchmark
PRIOR_TOLERANCE = 0.01
CODE_FILES = ("recalibration_forecasts.py", "v40_experiment.py", "v40_model.py", "modeling.py")


class ReproductionError(RuntimeError):
    """A gate failed: the study stops."""


# --- Inputs and hashes -----------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Inputs:
    history: list
    rows: list  # eligible feature rows in date order, on the recorded box-score snapshots
    labels: Mapping  # possession labels of the same snapshots
    ensemble: object  # the fixed artifact
    input_hash: str


def code_hash() -> str:
    folder = Path(__file__).parent
    digest = hashlib.sha256()
    for name in CODE_FILES:
        digest.update(name.encode())
        digest.update((folder / name).read_bytes())
    return digest.hexdigest()[:16]


def _row_record(row) -> list:
    game = row.game
    features = {key: (None if value is None or (isinstance(value, float) and not math.isfinite(value)) else value)
                for key, value in sorted(row.features.items())}
    return [game.game_id, game.game_date.isoformat(), game.home_team_id, game.away_team_id, game.home_score,
            game.away_score, game.stage, bool(game.neutral_site), features]


def _label_record(game_id: str, label) -> list:
    return [game_id, label.possessions, label.home_efficiency, label.away_efficiency]


def inputs_hash(rows: Sequence, labels: Mapping) -> str:
    digest = hashlib.sha256()
    for row in rows:
        digest.update(json.dumps(_row_record(row), sort_keys=True, default=str).encode())
    for game_id in sorted(labels):
        digest.update(json.dumps(_label_record(game_id, labels[game_id]), default=str).encode())
    digest.update(json.dumps({"tuning": TUNING, "f_settings": F_SETTINGS}, sort_keys=True).encode())
    return digest.hexdigest()[:16]


def load_inputs(data_dir: Path) -> Inputs:
    """History and feature rows on the snapshots recorded with the fixed artifact (as the market benchmark)."""
    from .daily_forecast import history_for_learning
    from .model_registry import load_ensemble_version
    from .v40_data import load_advanced
    from .v40_features import build_matrix

    history, _, _ = history_for_learning(data_dir)
    history = sorted(history, key=lambda game: (game.game_date, game.game_id))
    ensemble = load_ensemble_version(data_dir, FIXED_VERSION)
    snapshots = (ensemble.metadata.get("provenance") or {}).get("team_boxscores")
    if not snapshots:
        raise ReproductionError("The fixed artifact records no box-score snapshots")
    advanced = load_advanced(data_dir, history, recorded=snapshots)
    rows = sorted((row for row in build_matrix(history, advanced.games, ensemble.elo_config) if eligible(row)),
                  key=lambda row: (row.game.game_date, row.game.game_id))
    return Inputs(history, rows, advanced.games, ensemble, inputs_hash(rows, advanced.games))


# --- One emulated season ---------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Season:
    """Forecasts of one season with the fusion and ensemble calibration that produced them."""

    season: int
    kind: str  # "G" or "F"
    game_ids: list[str]
    dates: list[date]
    actual: np.ndarray  # (n, 2) home and away points
    points: dict[str, np.ndarray]  # model -> (n, 2), NaN when unavailable
    fusion: dict | None
    calibration: dict | None  # ScoreCalibration.parameters() of the ensemble
    audit: dict

    @property
    def available(self) -> np.ndarray:
        return np.all(np.isfinite(self.points["ensemble"]), axis=1)

    def calibrated(self) -> ScoreCalibration:
        return ScoreCalibration.restore(self.calibration)

    def to_json(self) -> dict:
        return {"season": self.season, "kind": self.kind, "game_ids": self.game_ids,
                "dates": [day.isoformat() for day in self.dates], "actual": self.actual.tolist(),
                "points": {name: [[None if not math.isfinite(x) else x for x in pair] for pair in value.tolist()]
                           for name, value in self.points.items()},
                "fusion": self.fusion, "calibration": self.calibration, "audit": self.audit}

    @classmethod
    def from_json(cls, body: dict) -> "Season":
        def array(values):
            return np.asarray([[np.nan if x is None else x for x in pair] for pair in values], dtype=float)

        return cls(body["season"], body["kind"], body["game_ids"], [date.fromisoformat(d) for d in body["dates"]],
                   np.asarray(body["actual"], dtype=float), {name: array(v) for name, v in body["points"].items()},
                   body["fusion"], body["calibration"], body["audit"])


def season_dates(rows: Sequence, season: int) -> list[date]:
    return sorted({row.game.game_date for row in rows if row.game.season_end_year == season})


def emulate_g(rows: Sequence, labels: Mapping, season: int) -> Season:
    """The fixed protocol with fusion season k - 1 and frozen hyperparameters; production minimums apply."""
    from .v40_experiment import (
        Protocol,
        _calibrate_all,
        _choose_fusion,
        _features,
        _fit_models,
        _fusion_samples,
        _on_dates,
        _train_rows,
    )

    dates = tuple(season_dates(rows, season - 1))
    split = 2 * len(dates) // 3
    if split < 30 or len(dates) - split < 15:
        raise ValueError("Separate fusion and calibration require at least 45 eligible NBA dates")
    protocol = Protocol("v40-fixed-emulated", (), dates[:split], dates[split:], None)
    prior = [row for row in rows if row.game.game_date <= protocol.cutoff]
    features, _ = _features()
    fusion_rows, fusion_points, folds = _fusion_samples(prior, labels, protocol, TUNING, features)
    fusions, selected, fusion_summary = _choose_fusion(fusion_rows, fusion_points, protocol.weights_dates)
    model_fit = _train_rows(prior, protocol.calibration_dates[0], None)
    models = _fit_models(model_fit, labels, TUNING, features)
    calibration_rows = _on_dates(prior, protocol.calibration_dates)
    calibrations, _, calibration_summary = _calibrate_all(calibration_rows, models, fusions,
                                                          protocol.calibration_dates, selected)
    test = [row for row in rows if row.game.season_end_year == season]
    points = {name: models[name].predict(test) for name in MODEL_NAMES}
    points["ensemble"] = fusions[selected].combine(np.stack([points[name] for name in MODEL_NAMES], axis=1))
    fusion = fusions[selected]
    audit = {"fusion_season": season - 1, "fusion_from": dates[0].isoformat(),
             "block_from": protocol.calibration_dates[0].isoformat(), "block_through": protocol.cutoff.isoformat(),
             "block_dates": len(protocol.calibration_dates),
             "block_games": int(sum(advanced_ready(row) for row in calibration_rows)),
             "model_fit_games": len(model_fit), "model_fit_end": model_fit[-1].game.game_date.isoformat(),
             "fusion_folds": folds, "fusion_strategy": selected,
             "fusion_selection": fusion_summary["nested_selection_mean_score_mae"],
             "calibration_method": calibration_summary[selected]["method"],
             "calibration_selection": calibration_summary[selected]["selection_metrics"],
             "test_games": len(test)}
    return Season(season, "G", [row.game.game_id for row in test], [row.game.game_date for row in test],
                  np.asarray([(row.game.home_score, row.game.away_score) for row in test], dtype=float), points,
                  {"strategy": fusion.strategy, **fusion.parameters()}, calibrations["ensemble"].parameters(), audit)


def emulate_f(rows: Sequence, labels: Mapping, season: int, weights: Mapping[str, float]) -> Season:
    """The bias_drift recipe: M2 and M3 with the frozen shared weights, trained on every date before season k."""
    test = [row for row in rows if row.game.season_end_year == season]
    train = [row for row in rows if row.game.game_date < test[0].game.game_date]
    points = sum(weights[name] * BaseModel.fit(name, train, labels, tuning).predict(test)
                 for name, tuning in F_SETTINGS.items())
    points = np.where(np.asarray([advanced_ready(row) for row in test])[:, None], points, np.nan)
    return Season(season, "F", [row.game.game_id for row in test], [row.game.game_date for row in test],
                  np.asarray([(row.game.home_score, row.game.away_score) for row in test], dtype=float),
                  {"ensemble": points}, None, None, {"train_games": len(train)})


# --- Cache -----------------------------------------------------------------------------------------------------


class Cache:
    """One JSON file per season and kind, under a folder named by the code and input hashes."""

    def __init__(self, root: Path | None, code: str, inputs: str) -> None:
        self.folder = None if root is None else Path(root) / f"code-{code}_inputs-{inputs}"

    def get(self, kind: str, season: int) -> Season | None:
        if self.folder is None or not (path := self.folder / f"{kind}_{season}.json").is_file():
            return None
        return Season.from_json(json.loads(path.read_text(encoding="utf-8")))

    def put(self, value: Season) -> None:
        if self.folder is None:
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / f"{value.kind}_{value.season}.json"
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(value.to_json()), encoding="utf-8")
        temporary.replace(path)


def build_seasons(inputs: Inputs, cache: Cache, progress: Callable[[str], None] = print) -> tuple[dict, dict, dict]:
    """G_k and F_k for every season; seasons failing a protocol minimum are dropped and recorded."""
    weights = dict(zip(MODEL_NAMES, inputs.ensemble.fusion.total, strict=True))
    if abs(sum(weights[name] for name in F_SETTINGS) - 1) > 1e-6:
        raise ReproductionError("The fixed total weights include a model outside the F recipe")
    g_seasons, f_seasons, dropped = {}, {}, {}
    for season in range(FIRST_SEASON, LAST_SEASON + 1):
        cached = cache.get("G", season)
        if cached is not None:
            g_seasons[season] = cached
            progress(f"G_{season}: reused from the cache")
        else:
            try:
                progress(f"G_{season}: fitting the fixed protocol on season {season - 1}")
                g_seasons[season] = emulate_g(inputs.rows, inputs.labels, season)
                cache.put(g_seasons[season])
            except ValueError as error:
                dropped[season] = str(error)
                progress(f"G_{season}: dropped ({error})")
        cached = cache.get("F", season)
        if cached is None:
            progress(f"F_{season}: fitting M2 and M3 before the season")
            cached = emulate_f(inputs.rows, inputs.labels, season, weights)
            cache.put(cached)
        f_seasons[season] = cached
    starts = [season for season in range(FIRST_SEASON, LAST_SEASON + 1) if season in g_seasons]
    contiguous = {}
    for season in range(starts[0], LAST_SEASON + 1):
        if season not in g_seasons:
            break
        contiguous[season] = g_seasons[season]
    for season in set(g_seasons) - set(contiguous):
        dropped[season] = "After a dropped season"
    return contiguous, f_seasons, dropped


# --- Gates -----------------------------------------------------------------------------------------------------


def _read_csv(path: Path) -> list[dict]:
    import csv

    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def gate_r1(g2026: Season, ensemble, games_csv: Path) -> dict:
    """G_2026 reproduces the fixed artifact: fusion, calibration and the benchmark's 2025-26 forecasts."""
    stored_fusion = {"strategy": ensemble.fusion.strategy, **ensemble.fusion.parameters()}
    fusion_diff = max(abs(g2026.fusion[part][name] - stored_fusion[part][name])
                      for part in ("margin", "total") for name in MODEL_NAMES)
    stored = ensemble.calibrations["ensemble"]
    mine = g2026.calibrated()
    calibration_diffs = {
        "margin_bias": abs(mine.margin_bias - stored.margin_bias),
        "margin_sigma": abs(mine.margin_sigma - stored.margin_sigma),
        "sigmoid_intercept": abs(mine.sigmoid.intercept - stored.sigmoid.intercept) if mine.sigmoid else math.inf,
        "sigmoid_slope": abs(mine.sigmoid.slope - stored.sigmoid.slope) if mine.sigmoid else math.inf,
        "residual_margin": float(np.max(np.abs(mine.residual_margin - stored.residual_margin))),
        "residual_total": float(np.max(np.abs(mine.residual_total - stored.residual_total))),
    }
    benchmark = {row["fixture_id"]: row for row in _read_csv(games_csv) if row["season"] == "2026"}
    if len(benchmark) != BENCHMARK_GAMES:
        raise ReproductionError(f"R1: the benchmark export holds {len(benchmark)} 2025-26 games, not {BENCHMARK_GAMES}")
    index = {game_id: position for position, game_id in enumerate(g2026.game_ids)}
    probability = mine.probabilities(g2026.points["ensemble"][:, 0] - g2026.points["ensemble"][:, 1])
    forecast_diff = 0.0
    for fixture, row in benchmark.items():
        position = index[fixture]
        pair = g2026.points["ensemble"][position]
        forecast_diff = max(forecast_diff, abs(pair[0] - pair[1] - float(row["ensemble_margin"])),
                            abs(pair.sum() - float(row["ensemble_total"])),
                            abs(probability[position] - float(row["p_ensemble"])))
    worst = max(fusion_diff, *calibration_diffs.values(), forecast_diff)
    result = {"strategy_matches": g2026.fusion["strategy"] == stored_fusion["strategy"],
              "method_matches": mine.method == stored.method, "fusion_max_abs": fusion_diff,
              "calibration_max_abs": calibration_diffs, "benchmark_games": len(benchmark),
              "forecast_max_abs": forecast_diff, "tolerance": GATE_TOLERANCE}
    result["passed"] = bool(result["strategy_matches"] and result["method_matches"] and worst <= GATE_TOLERANCE)
    if not result["passed"]:
        raise ReproductionError(f"R1 failed: {result}")
    return result


def gate_d2(f_seasons: Mapping[int, Season]) -> dict:
    from .bias_pricing import read_table

    committed = {row["season_end_year"]: row["median"] for row in read_table()["families"]["ensemble"]["total"]}
    rows = []
    for season, value in sorted(f_seasons.items()):
        mask = np.all(np.isfinite(value.points["ensemble"]), axis=1)
        median = float(np.median(value.actual[mask].sum(axis=1) - value.points["ensemble"][mask].sum(axis=1)))
        rows.append({"season": season, "median": median, "committed": committed[season],
                     "difference": abs(round(median, 4) - committed[season])})
    worst = max(row["difference"] for row in rows)
    result = {"seasons": rows, "max_abs_difference": worst, "tolerance": PRIOR_TOLERANCE,
              "passed": worst <= PRIOR_TOLERANCE}
    if not result["passed"]:
        raise ReproductionError(f"D2 failed: {result}")
    return result
