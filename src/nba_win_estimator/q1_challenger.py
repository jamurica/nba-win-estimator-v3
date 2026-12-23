"""The Q1 Challenger: a standalone Ridge on full-game, first-quarter and absence-bucket features.

The Challenger predicts home and away Q1 points from the stacked team and opponent perspectives of Phase A
(feature set ``both_abs_bucket``). It does not scale a full-game forecast, so it never needs a refit when the
ensemble or the full-game Champion changes. It exists for independence from the full-game models, not because
it beat B0: in Phase A its difference from B0 was -0.015 points, 95% CI [-0.036, +0.006].

Alpha is selected on the Phase A development folds only (2022-23 and 2023-24, expanding, games before the first
2024-25 NBA date) with the Phase A grid and metric, and must equal the frozen Phase A choice. The final fit uses
every eligible labelled game through the training cutoff. Pricing residuals come from season-ahead refits: for
each season from 2024-25, a fit on all earlier NBA dates predicts that season's games through the cutoff. Those
residuals use absence buckets read from target-game minutes, a best case; live forecasts use manual flags, so
live errors may be somewhat larger than the stored residuals suggest.

Live, a blank flag counts as bucket 0 and the bucket terms are never missing, so a flag change shifts the
forecast by fixed, additive bucket effects, exactly like B0+offsets.
"""

import argparse
import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from itertools import groupby
from pathlib import Path

import numpy as np

from .current_data import LEAGUE_ZONE, SUPPORTED_SEASON, utc_datetime
from .data import Game
from .features import EloConfig, FeatureRow, Fixture
from .forecast_ledger import canonical_json, fingerprint, utc_text
from .modeling import LinearModel, TrainTransform, Vector
from .q1_data import Q1Label
from .q1_experiment import (
    CALIBRATION_YEAR,
    DEVELOPMENT_YEARS,
    RIDGE_ALPHAS,
    development_folds,
    ridge_alpha_scores,
    select_alpha,
)
from .q1_features import SHRINKAGE, Q1History
from .q1_model import BUCKET_TERMS, FEATURE_SETS, Q1Ridge, perspectives, q1_targets
from .q1_operational import MIN_RESIDUAL_GAMES, TARGETS, residual_sets, team_offsets

CHALLENGER_FORMAT = 1
CHALLENGER_KIND = "q1-ridge"
VARIANT = "both_abs_bucket"
FIRST_RESIDUAL_YEAR = CALIBRATION_YEAR
SOURCE = "standalone"
POPULATION = "regular season, non-neutral, verified ESPN Q1 label"
SELECTION_METRIC = "mean of home and away Q1 MAE"
RESIDUAL_METHOD = ("season-ahead expanding refits: each season from 2024-25 is predicted by a fit on every "
                   "earlier NBA date, with the selected alpha")
RESIDUAL_BUCKETS = "absence buckets read from target-game minutes (a best case; live forecasts use manual flags)"
BLANK_FLAG_RULE = "a blank flag counts as bucket 0; the bucket terms are never missing in a live forecast"


def feature_version() -> str:
    """Hash of everything that defines a feature value: names, perspectives and Q1 state shrinkage."""
    return fingerprint({
        "variant": VARIANT, "features": list(FEATURE_SETS[VARIANT]), "shrinkage": SHRINKAGE,
        "perspectives": "q1_model.perspectives: home attack, then away attack",
        "base_rows": "v40_features fixture rows with the frozen v3 Elo configuration",
    })


def _ordered(rows: Sequence[FeatureRow]) -> list[FeatureRow]:
    return sorted(rows, key=lambda row: (row.game.game_date, row.game.game_id))


def _fold_summary(folds) -> list[dict]:
    return [{"test_season_end_year": year, "fit_games": len(train), "fit_end": train[-1].game.game_date.isoformat(),
             "test_games": len(test), "test_start": test[0].game.game_date.isoformat(),
             "test_end": test[-1].game.game_date.isoformat()} for year, train, test in folds]


def _season_ahead(rows: Sequence[FeatureRow], labels: Mapping[str, Q1Label], alpha: float) -> tuple[dict, list[dict]]:
    """Residuals of each season from 2024-25 predicted by a fit on every earlier NBA date."""
    predicted, actual, seasons = [], [], []
    for year in sorted({row.game.season_end_year for row in rows if row.game.season_end_year >= FIRST_RESIDUAL_YEAR}):
        test = [row for row in rows if row.game.season_end_year == year]
        train = [row for row in rows if row.game.game_date < test[0].game.game_date]
        model = Q1Ridge.fit(train, labels, VARIANT, alpha)
        predicted.append(model.predict(test))
        actual.append(q1_targets(test, labels))
        seasons.append({"season_end_year": year, "fit_games": len(train), "fit_end": train[-1].game.game_date.isoformat(),
                        "games": len(test), "from": test[0].game.game_date.isoformat(),
                        "through": test[-1].game.game_date.isoformat()})
    games = sum(item["games"] for item in seasons)
    if games < MIN_RESIDUAL_GAMES:
        raise ValueError(f"The Q1 Challenger needs at least {MIN_RESIDUAL_GAMES} residual games, found {games}")
    sets = residual_sets(np.concatenate(predicted), np.concatenate(actual))
    return {"method": RESIDUAL_METHOD, "buckets": RESIDUAL_BUCKETS, "games": games, "seasons": seasons, **sets}, seasons


def bucket_effects(model: LinearModel) -> dict[str, float]:
    """Points per bucket indicator, undoing the training standardization; additive because buckets are 0 or 1."""
    return {name: float(model.coefficients[model.names.index(name)] / model.transform.scales[model.names.index(name)])
            for name in BUCKET_TERMS}


def fit_challenger(
    rows: Sequence[FeatureRow], labels: Mapping[str, Q1Label], *, development_end: date, cutoff: date,
    phase_a: Mapping | None, provenance: dict, trained_at: datetime, elo_config: Mapping,
) -> dict:
    """Select alpha on the development folds, refit through ``cutoff`` and return the artifact.

    ``rows`` are eligible labelled rows. Selection reads only rows dated before ``development_end``, the first
    2024-25 NBA date; nothing after ``cutoff`` is read at all.
    """
    rows = _ordered(rows)
    if not rows:
        raise ValueError("The Q1 Challenger fit has no eligible labelled games")
    if any(row.game.game_date > cutoff for row in rows):
        raise ValueError("The Q1 Challenger fit received a game after its training cutoff")
    if any(row.game.game_id not in labels for row in rows):
        raise ValueError("Every Q1 Challenger training game needs a verified Q1 label")
    development = [row for row in rows if row.game.game_date < development_end]
    folds = development_folds(development)
    if any(row.game.game_date >= development_end for _, train, test in folds for row in (*train, *test)):
        raise ValueError("Q1 Challenger selection must not read games from 2024-25 or later")
    scores = ridge_alpha_scores(folds, labels, VARIANT)
    alpha = select_alpha(scores)
    selection = {
        "metric": SELECTION_METRIC, "grid": list(RIDGE_ALPHAS), "rule": "lowest pooled MAE, first grid value among equals",
        "development_years": list(DEVELOPMENT_YEARS), "development_end": development_end.isoformat(),
        "folds": _fold_summary(folds), "pooled_mean_score_mae": {f"{key:g}": value for key, value in scores.items()},
        "selected_alpha": alpha,
    }
    if phase_a is not None:
        expected = float(phase_a["alpha"])
        selection["phase_a"] = {
            "alpha": expected, "mean_score_mae": phase_a.get("mean_score_mae"),
            "folds": phase_a.get("folds"), "selection_sha256": phase_a.get("selection_sha256"),
            "folds_match": phase_a.get("folds") == selection["folds"] if phase_a.get("folds") is not None else None,
            "mae_difference": None if phase_a.get("mean_score_mae") is None else
            float(scores[alpha] - float(phase_a["mean_score_mae"])),
        }
        if alpha != expected:
            raise ValueError(f"The Q1 Challenger selected alpha {alpha:g}, but Phase A froze {expected:g}. "
                             "The fit stopped for review.")
    final = Q1Ridge.fit(rows, labels, VARIANT, alpha)
    residuals, _ = _season_ahead(rows, labels, alpha)
    seasons = {str(year): sum(row.game.season_end_year == year for row in rows)
               for year in sorted({row.game.season_end_year for row in rows})}
    body = {
        "format": CHALLENGER_FORMAT, "kind": CHALLENGER_KIND, "training_cutoff": cutoff.isoformat(),
        "trained_at_utc": utc_text(trained_at), "feature_set": VARIANT, "features": list(FEATURE_SETS[VARIANT]),
        "feature_version": feature_version(), "shrinkage": SHRINKAGE, "alpha": alpha, "selection": selection,
        "training": {"from": rows[0].game.game_date.isoformat(), "through": rows[-1].game.game_date.isoformat(),
                     "games": len(rows), "seasons": seasons, "population": POPULATION},
        "parameters": final.model.parameters(), "bucket_effects": bucket_effects(final.model),
        "blank_flag_rule": BLANK_FLAG_RULE, "residuals": residuals, "elo_config": dict(elo_config),
        "independence": "reads no full-game model artifact; Elo uses the frozen v3 configuration only",
        "provenance": provenance,
    }
    return {**body, "model_version": artifact_version(body)}


def artifact_version(body: Mapping) -> str:
    stamp = date.fromisoformat(body["training_cutoff"]).strftime("%Y%m%d")
    return f"{CHALLENGER_KIND}-{stamp}-{fingerprint(dict(body))[:16]}"


def artifact_bytes(artifact: Mapping) -> bytes:
    return (canonical_json(dict(artifact)) + "\n").encode()


def _floats(values, label: str) -> np.ndarray:
    array = np.asarray(values, dtype=np.float64)
    if array.ndim != 1 or not np.all(np.isfinite(array)):
        raise ValueError(f"Invalid Q1 Challenger values: {label}")
    return array


@dataclass(frozen=True, slots=True)
class Q1Challenger:
    """A verified Ridge Challenger artifact."""

    model_version: str
    parameters_sha256: str
    training_cutoff: date
    trained_at_utc: datetime
    alpha: float
    model: LinearModel
    effects: dict[str, float]
    residuals: dict[str, np.ndarray]
    elo_config: EloConfig
    artifact: dict

    @classmethod
    def from_bytes(cls, payload: bytes, *, expected_sha256: str | None = None) -> "Q1Challenger":
        digest = hashlib.sha256(payload).hexdigest()
        if expected_sha256 is not None and digest != expected_sha256:
            raise ValueError("Q1 Challenger artifact checksum mismatch")
        try:
            artifact = json.loads(payload)
            body = {key: value for key, value in artifact.items() if key != "model_version"}
            if (artifact.get("format") != CHALLENGER_FORMAT or artifact.get("kind") != CHALLENGER_KIND
                    or artifact.get("model_version") != artifact_version(body)):
                raise ValueError("Invalid Q1 Challenger artifact identity")
            if (artifact.get("feature_set") != VARIANT or artifact.get("features") != list(FEATURE_SETS[VARIANT])
                    or artifact.get("feature_version") != feature_version()):
                raise ValueError("The Q1 Challenger was fitted with a different feature definition")
            cutoff = date.fromisoformat(artifact["training_cutoff"])
            trained = utc_datetime(artifact["trained_at_utc"])
            if cutoff > trained.astimezone(LEAGUE_ZONE).date():
                raise ValueError("Q1 Challenger trained before its training cutoff")
            parameters = artifact["parameters"]
            names = tuple(parameters["input_features"])
            if names != FEATURE_SETS[VARIANT] or parameters["design_terms"] != [
                    *names, *(f"{name}_missing" for name in names)]:
                raise ValueError("Invalid Q1 Challenger design")
            transform = TrainTransform(_floats(parameters["medians"], "medians"),
                                       _floats(parameters["centers"], "centers"),
                                       _floats(parameters["scales"], "scales"))
            coefficients = _floats(parameters["coefficients"], "coefficients")
            if (len(transform.medians) != len(names) or len(coefficients) != 2 * len(names)
                    or np.any(transform.scales <= 0)):
                raise ValueError("Invalid Q1 Challenger parameters")
            model = LinearModel(names, transform, float(_floats([parameters["intercept"]], "intercept")[0]),
                                coefficients)
            effects = bucket_effects(model)
            stored = artifact["bucket_effects"]
            if set(stored) != set(BUCKET_TERMS) or any(abs(effects[name] - stored[name]) > 1e-9 for name in effects):
                raise ValueError("Q1 Challenger bucket effects differ from its coefficients")
            residuals = {}
            for target in TARGETS:
                values = _floats(artifact["residuals"][target], target)
                if len(values) < MIN_RESIDUAL_GAMES or np.any(np.diff(values) < 0):
                    raise ValueError("Invalid Q1 Challenger residual distribution")
                if abs(float(values.mean()) - float(artifact["residuals"]["mean"][target])) > 1e-6:
                    raise ValueError("Q1 Challenger residual mean differs from its distribution")
                residuals[target] = values
            elo = EloConfig(**artifact["elo_config"])
            alpha = float(artifact["alpha"])
        except (KeyError, TypeError, AttributeError, json.JSONDecodeError):
            raise ValueError("Invalid Q1 Challenger artifact") from None
        return cls(artifact["model_version"], digest, cutoff, trained, alpha, model, effects, residuals, elo, artifact)

    @classmethod
    def load(cls, path: Path, *, expected_sha256: str | None = None) -> "Q1Challenger":
        return cls.from_bytes(path.read_bytes(), expected_sha256=expected_sha256)

    def predict(self, rows: Sequence[FeatureRow]) -> Vector:
        """Home and away Q1 points for rows whose bucket features are already set."""
        if not rows:
            return np.empty((0, 2))
        return self.model.predict(perspectives(rows)).reshape(-1, 2)

    def base(self, rows: Sequence[FeatureRow]) -> Vector:
        """The forecast with both buckets at 0, the starting point that flags shift additively."""
        return self.predict([FeatureRow(row.game, {**row.features, "home_missing_bucket": 0, "away_missing_bucket": 0},
                                        row.elo_home_win_probability) for row in rows])

    def shifts(self, home: int | None, away: int | None) -> tuple[float, float]:
        """Home and away shifts for the flagged buckets; a blank flag counts as bucket 0."""
        return team_offsets(self.effects, home, away)

    def distribution(self, source: str, variant: str, target: str) -> np.ndarray | None:
        """Its own residuals; the base-source and variant arguments keep the pricing interface of B0."""
        return self.residuals.get(target)

    def matches(self, source: str, base_version: str | None) -> bool:
        return True


def feature_sha256(row: FeatureRow) -> str:
    """Fingerprint of a fixture's predictor values with both buckets at 0."""
    values = perspectives([FeatureRow(row.game, {**row.features, "home_missing_bucket": 0, "away_missing_bucket": 0},
                                      row.elo_home_win_probability)])
    names = FEATURE_SETS[VARIANT]
    return fingerprint({"features": [[None if item[name] is None else round(float(item[name]), 9) for name in names]
                                     for item in values]})


def live_rows(history: Sequence[Game], fixtures: Sequence[Fixture], advanced: Mapping | None,
              labels: Mapping[str, Q1Label], elo: EloConfig) -> list[FeatureRow]:
    """Pregame rows for upcoming fixtures: full-game state from strictly earlier finals and Q1 state from labelled
    games on earlier NBA dates of the current and previous season. Both buckets start at 0."""
    from .v40_features import build_fixture_rows

    rows = sorted(build_fixture_rows(history, fixtures, advanced, elo),
                  key=lambda row: (row.game.game_date, row.game.game_id))
    output = []
    for day, group in groupby(rows, key=lambda row: row.game.game_date):
        slate = list(group)
        years = {row.game.season_end_year for row in slate}
        state = Q1History()
        earlier = sorted((game for game in history if game.game_date < day
                          and min(years) - 1 <= game.season_end_year <= max(years)),
                         key=lambda game: (game.game_date, game.game_id))
        for _, played in groupby(earlier, key=lambda game: game.game_date):
            state.replay_day(list(played), labels)
        for row in slate:
            output.append(FeatureRow(row.game, {**row.features, **state.snapshot(row.game),
                                                "home_missing_bucket": 0, "away_missing_bucket": 0},
                                     row.elo_home_win_probability))
    return output


# --- Real-data fit --------------------------------------------------------------------------------------------


def _phase_a(data_dir: Path) -> dict:
    path = data_dir / "q1" / "exports" / "development" / "selection.json"
    if not path.is_file():
        raise ValueError("The Phase A selection is missing, so the Challenger alpha cannot be checked")
    payload = path.read_bytes()
    selection = json.loads(payload)
    return {"alpha": selection["alphas"][VARIANT], "mean_score_mae": selection["variant_mean_score_mae"][VARIANT],
            "folds": selection["folds"], "selection_sha256": hashlib.sha256(payload).hexdigest(),
            "input_sha256": selection["input_sha256"]}


def fit_from_data(data_dir: Path, *, through: date | None = None, download: bool = True,
                  reason: str = "Q1 Challenger fit", now: datetime | None = None) -> dict:
    """Fit on every eligible labelled game through the latest completed date and register the shadow model."""
    from .model_registry import (
        active_q1,
        active_q1_base,
        load_q1_model,
        register_q1_challenger,
    )
    from .q1_data import download_player_boxes
    from .q1_experiment import development_fingerprint, prepare
    from .v40_model import eligible

    moment = now or datetime.now(UTC)
    today = moment.astimezone(LEAGUE_ZONE).date()
    phase_a = _phase_a(data_dir)
    if download:
        download_player_boxes(data_dir, [SUPPORTED_SEASON], refresh=True)
    inputs = prepare(data_dir, development_only=False, download=download)
    labelled = [row for row in inputs.rows if eligible(row) and row.game.game_id in inputs.labels]
    cutoff = through or max(row.game.game_date for row in labelled)
    if cutoff >= today:
        raise ValueError("The Q1 Challenger training cutoff must be a completed NBA date before today")
    rows = [row for row in labelled if row.game.game_date <= cutoff]
    development_input = development_fingerprint(inputs)
    provenance = {
        "history": inputs.audit["history"],
        "q1_labels": {year: {key: report.get(key) for key in ("labelled_games", "schedule_sha256", "schedule_version",
                                                              "latest_labelled_date")}
                      for year, report in inputs.audit["q1_labels"].items()},
        "player_box_snapshots": {year: {key: asset.get(key) for key in ("sha256", "version", "asset_updated_at_utc")}
                                 for year, asset in inputs.audit["player_box_snapshots"].items()},
        "elo_from_frozen_v3_parameters_sha256": inputs.frozen.parameters_sha256,
        "phase_a": {"selection_sha256": phase_a["selection_sha256"], "input_sha256": phase_a["input_sha256"],
                    "development_input_sha256": development_input,
                    "development_inputs_unchanged": development_input == phase_a["input_sha256"]},
        "reason": reason,
    }
    artifact = fit_challenger(rows, inputs.labels, development_end=inputs.calibration_start, cutoff=cutoff,
                              phase_a=phase_a, provenance=provenance, trained_at=moment,
                              elo_config=asdict(inputs.frozen.elo_config))
    model = register_q1_challenger(data_dir, artifact_bytes(artifact), reason=reason)
    champion = load_q1_model(data_dir, today, as_of=moment, base_version=active_q1_base(data_dir, today, as_of=moment))
    return {
        "model_version": model.model_version, "artifact_sha256": model.parameters_sha256,
        "training_cutoff": cutoff.isoformat(), "games": len(rows), "alpha": artifact["alpha"],
        "selection": artifact["selection"], "residual_games": artifact["residuals"]["games"],
        "residual_seasons": artifact["residuals"]["seasons"], "residual_sd": artifact["residuals"]["sd"],
        "residual_mean": artifact["residuals"]["mean"], "bucket_effects": artifact["bucket_effects"],
        "development_inputs_unchanged": provenance["phase_a"]["development_inputs_unchanged"],
        "active_q1": active_q1(data_dir),
        "b0_champion": None if champion is None else {
            "model_version": champion.model_version, "training_cutoff": champion.training_cutoff.isoformat(),
            "games": champion.artifact["games"],
            "residual_games": {name: entry["games"] for name, entry in champion.artifact["residuals"].items()},
            "base_versions": {name: entry["base_version"] for name, entry in champion.artifact["residuals"].items()},
        },
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("fit",))
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--through", type=date.fromisoformat, help="Last NBA date to fit (default: latest labelled)")
    parser.add_argument("--offline", action="store_true", help="Use only player box snapshots already in data/q1")
    parser.add_argument("--reason", default="Q1 Challenger fit")
    args = parser.parse_args(argv)
    result = fit_from_data(args.data_dir, through=args.through, download=not args.offline, reason=args.reason)
    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()
