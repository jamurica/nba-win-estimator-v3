"""Chronological score-only experiment and fold-specific historical exports."""

import argparse
import csv
import hashlib
import json
import shutil
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from itertools import groupby
from math import erfc, isfinite, sqrt
from pathlib import Path
from uuid import uuid4

import numpy as np
from sklearn.linear_model import Ridge

from .backtest import SIMPLICITY_TOLERANCE, ForecastFold
from .data import Game
from .features import EloConfig, FeatureRow, build_features
from .forecast_ledger import (
    QUALITY_COLUMNS,
    canonical_json,
    fingerprint,
    score_quality,
    utc_text,
    write_csv,
)
from .modeling import (
    PREDICTOR_NAMES,
    PROBABILITY_MODELS,
    RIDGE_ALPHA,
    TOTAL_FEATURES,
    WIN_FEATURES,
    LinearModel,
    predictor_values,
)

FIRST_SEASON = 2019
DEVELOPMENT_SEASONS = (2022, 2023, 2024, 2025)
HOLDOUT_SEASON = 2026
HISTORY_STAGES = ("regular", "play_in", "playoffs", "cup_final")
BASELINE_MODEL = "v3-score-only-refit"
PPG_MODEL = "v31-ppg-venue"
PRIOR_MODEL = "v31-ppg-venue-prior"
EXPANDED_MODELS = (PPG_MODEL, PRIOR_MODEL)
EXPANDED_WIN_FEATURES = (*WIN_FEATURES, "season_ppg_margin_diff", "venue_margin_offset")
EXPANDED_TOTAL_FEATURES = (*TOTAL_FEATURES, "season_ppg_total", "venue_total_offset")
EXTRA_FEATURES = (*EXPANDED_WIN_FEATURES[len(WIN_FEATURES):], *EXPANDED_TOTAL_FEATURES[len(TOTAL_FEATURES):])
FORM_WINDOW = 5

HISTORY_FORECAST_COLUMNS = (
    "game_id", "season_end_year", "game_date", "information_cutoff", "home_team_id", "away_team_id",
    "observed_home_points", "observed_away_points", "observed_home_win", "observed_margin", "observed_total",
    *(f"p_{name}" for name in PROBABILITY_MODELS), "p_selected_home", "p_selected_away",
    "baseline_margin", "baseline_total", "projected_margin", "projected_total",
    "projected_home_points", "projected_away_points", *PREDICTOR_NAMES,
    "model_version", "validation_role", "train_through_season", "matchup", "model_parameters_sha256",
)
EXPANDED_FORECAST_COLUMNS = (
    *HISTORY_FORECAST_COLUMNS, *EXTRA_FEATURES, "early_season", "previous_season_used",
)


def _protocol() -> dict:
    return {
        "format": 1,
        "first_season": FIRST_SEASON,
        "development_seasons": list(DEVELOPMENT_SEASONS),
        "holdout_season": HOLDOUT_SEASON,
        "training": "expanding strictly earlier seasons",
        "evaluation": "non-neutral regular games",
        "information_cutoff": "exclusive league date",
        "history_stages": list(HISTORY_STAGES),
        "elo": asdict(EloConfig()),
        "baseline_model": BASELINE_MODEL,
        "expanded_models": list(EXPANDED_MODELS),
        "margin_features": list(EXPANDED_WIN_FEATURES),
        "total_features": list(EXPANDED_TOTAL_FEATURES),
        "season_ppg": "points for and against in earlier regular games, including neutral",
        "venue_offsets": "same venue paired scoring levels minus all-venue scoring levels; exclude neutral",
        "opening_prior": "regular-season team points for and against from previous season; max(5-n,0)",
        "form_window": FORM_WINDOW,
        "ridge_alpha": RIDGE_ALPHA,
        "probability": "normal CDF of predicted margin divided by training-residual population sigma",
        "selection_metric": "pooled development log loss",
        "unweighted_simplicity_tolerance": SIMPLICITY_TOLERANCE,
        "unavailable_inputs": ["ORTG", "DRTG", "Pace"],
    }


def _eligible(game: Game) -> bool:
    return game.stage == "regular" and not game.neutral_site


def _history(games: Iterable[Game]) -> list[Game]:
    history = sorted(
        (game for game in games if FIRST_SEASON <= game.season_end_year <= HOLDOUT_SEASON),
        key=lambda game: (game.game_date, game.game_id),
    )
    if len({game.game_id for game in history}) != len(history):
        raise ValueError("Historical game IDs must be unique")
    seasons = {game.season_end_year for game in history if _eligible(game)}
    if seasons != set(range(FIRST_SEASON, HOLDOUT_SEASON + 1)):
        raise ValueError("The experiment needs regular-game coverage for each season from 2019 to 2026")
    return history


def _input_fingerprint(history: Sequence[Game]) -> str:
    digest = hashlib.sha256()
    for game in history:
        digest.update((canonical_json({**asdict(game), "game_date": game.game_date.isoformat()}) + "\n").encode())
    return digest.hexdigest()


@dataclass(slots=True)
class _Points:
    games: int = 0
    scored: int = 0
    allowed: int = 0

    def add(self, scored: int, allowed: int) -> None:
        self.games += 1
        self.scored += scored
        self.allowed += allowed

    def average(self) -> tuple[float, float]:
        return self.scored / self.games, self.allowed / self.games


type _Means = tuple[float, float]
type _ScoreHistory = dict[tuple[int, str, str], _Points]


def _mean(history: _ScoreHistory, season: int, team: str, venue: str = "all") -> _Means | None:
    points = history.get((season, team, venue))
    return points.average() if points else None


def _pair(home: _Means | None, away: _Means | None) -> tuple[float | None, float | None]:
    if home is None or away is None:
        return None, None
    return (home[0] - home[1]) - (away[0] - away[1]), sum((*home, *away)) / 2


def _offset(venue: float | None, overall: float | None) -> float | None:
    return None if venue is None or overall is None else venue - overall


def _opening_means(
    row: FeatureRow, side: str, previous: _Means | None
) -> tuple[_Means | None, bool, bool]:
    features = row.features
    count = int(features[f"{side}_games_played"])
    scored = features[f"{side}_points_for_last_5"]
    allowed = features[f"{side}_points_against_last_5"]
    current = (scored, allowed) if scored is not None and allowed is not None else None
    opening = count < FORM_WINDOW
    if not opening or previous is None:
        return current, opening, False
    if current is None:
        return previous, True, True
    weight = FORM_WINDOW - count
    return (
        (count * current[0] + weight * previous[0]) / FORM_WINDOW,
        (count * current[1] + weight * previous[1]) / FORM_WINDOW,
    ), True, True


@dataclass(frozen=True, slots=True)
class _ExpandedInputs:
    unweighted: dict[str, float | None]
    with_prior: dict[str, float | None]
    early: bool
    prior_used: bool


def _expanded_inputs(rows: Iterable[FeatureRow]) -> dict[str, _ExpandedInputs]:
    history: _ScoreHistory = {}
    expanded: dict[str, _ExpandedInputs] = {}
    for _, daily in groupby(rows, key=lambda row: row.game.game_date):
        slate = list(daily)
        for row in slate:
            game = row.game
            if not _eligible(game):
                continue
            year, home, away = game.season_end_year, game.home_team_id, game.away_team_id
            season_margin, season_total = _pair(_mean(history, year, home), _mean(history, year, away))
            venue_margin, venue_total = _pair(
                _mean(history, year, home, "home"), _mean(history, year, away, "away")
            )
            home_form, home_opening, home_used = _opening_means(row, "home", _mean(history, year - 1, home))
            away_form, away_opening, away_used = _opening_means(row, "away", _mean(history, year - 1, away))
            prior_margin, prior_total = _pair(home_form, away_form)
            unweighted = {
                **predictor_values(row),
                "season_ppg_margin_diff": season_margin,
                "venue_margin_offset": _offset(venue_margin, season_margin),
                "season_ppg_total": season_total,
                "venue_total_offset": _offset(venue_total, season_total),
            }
            prior_used = home_used or away_used
            with_prior = (
                {**unweighted, "form_margin_diff": prior_margin, "prior_scoring_total": prior_total}
                if prior_used else unweighted
            )
            expanded[game.game_id] = _ExpandedInputs(
                unweighted, with_prior, home_opening or away_opening, prior_used
            )
        for row in slate:
            game = row.game
            if game.stage != "regular":
                continue
            year = game.season_end_year
            for venue, team, scored, allowed in (
                ("home", game.home_team_id, game.home_score, game.away_score),
                ("away", game.away_team_id, game.away_score, game.home_score),
            ):
                history.setdefault((year, team, "all"), _Points()).add(scored, allowed)
                if not game.neutral_site:
                    history.setdefault((year, team, venue), _Points()).add(scored, allowed)
    return expanded


def _expanded_fit(
    train: Sequence[FeatureRow],
    test: Sequence[FeatureRow],
    inputs: dict[str, _ExpandedInputs],
    model: str,
) -> tuple[dict, list[dict]]:
    def values(row: FeatureRow) -> dict[str, float | None]:
        source = inputs[row.game.game_id]
        return source.with_prior if model == PRIOR_MODEL else source.unweighted

    train_values = [values(row) for row in train]
    test_values = [values(row) for row in test]
    observed_margin = np.asarray([row.game.point_margin for row in train], dtype=np.float64)
    observed_total = np.asarray([row.game.home_score + row.game.away_score for row in train], dtype=np.float64)
    margin = LinearModel.fit(
        train_values, EXPANDED_WIN_FEATURES, observed_margin, Ridge(alpha=RIDGE_ALPHA, solver="svd")
    )
    total = LinearModel.fit(
        train_values, EXPANDED_TOTAL_FEATURES, observed_total, Ridge(alpha=RIDGE_ALPHA, solver="svd")
    )
    sigma = float(np.std(observed_margin - margin.predict(train_values)))
    if not isfinite(sigma) or sigma <= 0:
        raise ValueError("Expanded margin residuals require positive training dispersion")
    scale = -1 / (sigma * sqrt(2))
    forecasts = []
    for row, features, predicted_margin, predicted_total in zip(
        test, test_values, margin.predict(test_values).tolist(), total.predict(test_values).tolist(), strict=True
    ):
        probability = 0.5 * erfc(predicted_margin * scale)
        source = inputs[row.game.game_id]
        forecasts.append({
            **features,
            "p_margin_normal": probability,
            "p_selected_home": probability,
            "p_selected_away": 1 - probability,
            "projected_margin": predicted_margin,
            "projected_total": predicted_total,
            "projected_home_points": (predicted_total + predicted_margin) / 2,
            "projected_away_points": (predicted_total - predicted_margin) / 2,
            "early_season": source.early,
            "previous_season_used": model == PRIOR_MODEL and source.prior_used,
        })
    return {
        "ridge_margin": margin.parameters(),
        "ridge_total": total.parameters(),
        "margin_residual_sigma": sigma,
    }, forecasts


def _write_json(path: Path, value: dict) -> str:
    payload = (json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return hashlib.sha256(payload).hexdigest()


def _read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def _artifacts(directory: Path, excluded: str) -> dict[str, str]:
    return {
        path.relative_to(directory).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(directory.rglob("*")) if path.is_file() and path.name != excluded
    }


@contextmanager
def _new_directory(destination: Path) -> Iterator[Path]:
    if destination.exists():
        raise ValueError(f"{destination.name} results have already been published")
    destination.parent.mkdir(parents=True, exist_ok=True)
    pending = destination.with_name(f".{destination.name}-{uuid4().hex}")
    pending.mkdir()
    try:
        yield pending
        pending.rename(destination)
    finally:
        if pending.is_dir():
            shutil.rmtree(pending)


def _quality(rows: list[dict], timestamp: str, *, year: int | None = None) -> dict:
    results = [{"home_score": row["observed_home_points"], "away_score": row["observed_away_points"]} for row in rows]
    return {
        "cohort": rows[0]["validation_role"],
        "season_end_year": year,
        "model_version": rows[0]["model_version"],
        "games": len(rows),
        "covered_games": len(rows),
        "as_of_utc": timestamp,
        **score_quality(rows, results),
    }


def _fold_exports(
    history: Sequence[Game], years: tuple[int, ...], expanded_models: tuple[str, ...], output: Path, timestamp: str
) -> tuple[dict[str, list[dict]], dict[str, list[dict]]]:
    rows = build_features(game for game in history if game.stage in HISTORY_STAGES)
    inputs = _expanded_inputs(rows)
    all_predictions: dict[str, list[dict]] = {model: [] for model in (BASELINE_MODEL, *expanded_models)}
    all_quality: dict[str, list[dict]] = {model: [] for model in all_predictions}
    for year in years:
        fold = ForecastFold.fit(rows, year)
        role = "holdout" if year == HOLDOUT_SEASON else "development"
        cohort = {
            "training_game_ids": [row.game.game_id for row in fold.training_rows],
            "evaluation_game_ids": [row.game.game_id for row in fold.test_rows],
            "training_games": len(fold.training_rows),
            "evaluation_games": len(fold.test_rows),
        }
        cohort_sha = _write_json(output / "cohorts" / f"{year}.json", cohort)
        provenance = {
            "validation_role": role,
            "train_through_season": max(row.game.season_end_year for row in fold.training_rows),
        }
        cohort_fields = {
            **provenance,
            "evaluation_season": year,
            "cohort_sha256": cohort_sha,
            "probability_model": "margin_normal",
            "sigmoid": None,
            "elo": asdict(EloConfig()),
        }
        baseline = [row.csv_row() for row in fold.game_forecasts(fold.forecasts.probabilities["margin_normal"])]
        for row in baseline:
            row.update(
                provenance,
                matchup=f"{row['away_team_id']} @ {row['home_team_id']}",
                early_season=inputs[row["game_id"]].early,
            )

        for model in all_predictions:
            if model == BASELINE_MODEL:
                parameters, predictions = fold.suite.parameters(), baseline
            else:
                parameters, added = _expanded_fit(fold.training_rows, fold.test_rows, inputs, model)
                predictions = [
                    {**row, **extra, "p_logistic_elo": None, "p_logistic_full": None}
                    for row, extra in zip(baseline, added, strict=True)
                ]
            parameter_sha = _write_json(
                output / "parameters" / str(year) / f"{model}.json",
                {**parameters, **cohort_fields, "model_version": model},
            )
            for row in predictions:
                row.update(model_version=model, model_parameters_sha256=parameter_sha)
            all_predictions[model].extend(predictions)
            all_quality[model].append(_quality(predictions, timestamp, year=year))
    return all_predictions, all_quality


def _summary(predictions: dict[str, list[dict]], quality: dict[str, list[dict]], timestamp: str) -> dict:
    summaries = {}
    for model, rows in predictions.items():
        early = [row for row in rows if row.get("early_season")]
        feature_names = PREDICTOR_NAMES if model == BASELINE_MODEL else (*PREDICTOR_NAMES, *EXTRA_FEATURES)
        summaries[model] = {
            "all": _quality(rows, timestamp),
            "folds": quality[model],
            "early_season": _quality(early, timestamp) if early else None,
            "previous_season_used_games": sum(bool(row.get("previous_season_used")) for row in rows),
            "observed_predictors": {name: sum(row[name] is not None for row in rows) for name in feature_names},
        }
    return summaries


def _export_tables(
    output: Path, predictions: dict[str, list[dict]], quality: dict[str, list[dict]], *, earlier: Path | None = None
) -> None:
    for name, columns, rows in (
        ("history_forecasts.csv", HISTORY_FORECAST_COLUMNS, predictions[BASELINE_MODEL]),
        ("history_quality.csv", QUALITY_COLUMNS, quality[BASELINE_MODEL]),
        ("expanded_forecasts.csv", EXPANDED_FORECAST_COLUMNS, [
            row for model, model_rows in predictions.items() if model != BASELINE_MODEL for row in model_rows
        ]),
        ("expanded_quality.csv", QUALITY_COLUMNS, [
            row for model, model_rows in quality.items() if model != BASELINE_MODEL for row in model_rows
        ]),
    ):
        if earlier is not None:
            rows = _read_csv(earlier / name) + rows
        write_csv(output / name, columns, rows)


def _select_expanded(losses: dict[str, float]) -> str:
    if set(losses) != set(EXPANDED_MODELS) or not all(isfinite(loss) and loss >= 0 for loss in losses.values()):
        raise ValueError("Frozen experiment needs valid pooled development losses for both expanded candidates")
    cutoff = min(losses.values()) + SIMPLICITY_TOLERANCE
    return next(model for model in EXPANDED_MODELS if losses[model] <= cutoff)


def run_development(
    games: Iterable[Game], output_dir: str | Path, *, as_of_utc: datetime | None = None
) -> dict:
    """Score only 2022–25, freeze the protocol, inputs and selected expanded case."""
    history = _history(games)
    digest = _input_fingerprint(history)
    timestamp = utc_text(as_of_utc if as_of_utc is not None else datetime.now(UTC))
    destination = Path(output_dir) / "development"
    with _new_directory(destination) as pending:
        development = [game for game in history if game.season_end_year < HOLDOUT_SEASON]
        forecasts, quality = _fold_exports(development, DEVELOPMENT_SEASONS, EXPANDED_MODELS, pending, timestamp)
        _export_tables(pending, forecasts, quality)
        metrics = _summary(forecasts, quality, timestamp)
        _write_json(pending / "metrics.json", metrics)
        losses = {model: metrics[model]["all"]["log_loss"] for model in EXPANDED_MODELS}
        selection = {
            "protocol": _protocol(),
            "protocol_sha256": fingerprint(_protocol()),
            "input_sha256": digest,
            "candidate_log_loss": losses,
            "selected_expanded": _select_expanded(losses),
            "artifacts": _artifacts(pending, "selection.json"),
        }
        _write_json(pending / "selection.json", selection)
    return selection


def run_holdout(
    games: Iterable[Game], output_dir: str | Path, *, as_of_utc: datetime | None = None
) -> dict:
    """Score 2026 once against the unchanged development inputs and decision."""
    directory = Path(output_dir)
    earlier = directory / "development"
    with _new_directory(directory / "holdout") as pending:
        payload = (earlier / "selection.json").read_bytes()
        selection = json.loads(payload)
        if not isinstance(selection, dict) or (
            selection.get("protocol") != _protocol()
            or selection.get("protocol_sha256") != fingerprint(_protocol())
        ):
            raise ValueError("Frozen experiment protocol does not match this run")
        losses = selection.get("candidate_log_loss")
        if not isinstance(losses, dict) or selection.get("selected_expanded") != _select_expanded(losses):
            raise ValueError("Frozen expanded decision does not match development losses")
        if selection.get("artifacts") != _artifacts(earlier, "selection.json"):
            raise ValueError("Development artifacts differ from the frozen selection")
        metrics = json.loads((earlier / "metrics.json").read_bytes())
        if losses != {model: metrics[model]["all"]["log_loss"] for model in EXPANDED_MODELS}:
            raise ValueError("Frozen expanded decision does not match the saved development metrics")
        history = _history(games)
        if selection.get("input_sha256") != _input_fingerprint(history):
            raise ValueError("Game history differs from the frozen experiment input")
        timestamp = utc_text(as_of_utc if as_of_utc is not None else datetime.now(UTC))
        chosen = selection["selected_expanded"]
        forecasts, quality = _fold_exports(history, (HOLDOUT_SEASON,), (chosen,), pending, timestamp)
        _export_tables(pending, forecasts, quality, earlier=earlier)
        metrics = _summary(forecasts, quality, timestamp)
        _write_json(pending / "metrics.json", metrics)
        receipt = {
            "completed_at_utc": timestamp,
            "evaluation_season": HOLDOUT_SEASON,
            "input_sha256": selection["input_sha256"],
            "protocol_sha256": selection["protocol_sha256"],
            "selection_sha256": hashlib.sha256(payload).hexdigest(),
            "selected_expanded": chosen,
            "artifacts": _artifacts(pending, "receipt.json"),
            "holdout_metrics": metrics,
        }
        _write_json(pending / "receipt.json", receipt)
    return receipt


def main(argv: list[str] | None = None) -> None:
    from .balldontlie import BallDontLieError
    from .daily_forecast import load_closed_history

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("develop", "holdout"))
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--output-dir", type=Path, help="Defaults to <data-dir>/exports/v31")
    args = parser.parse_args(argv)
    output = args.output_dir or args.data_dir / "exports" / "v31"
    try:
        history = load_closed_history(args.data_dir, offline=True).games
        if args.stage == "develop":
            result = run_development(history, output)
            print(json.dumps({
                "selected_expanded": result["selected_expanded"],
                "selection_file": str(output / "development" / "selection.json"),
            }))
        else:
            result = run_holdout(history, output)
            print(json.dumps({
                "selected_expanded": result["selected_expanded"],
                "receipt_file": str(output / "holdout" / "receipt.json"),
            }))
    except (OSError, ValueError, BallDontLieError) as error:
        parser.exit(1, f"v3.1 experiment failed. {error}\n")


if __name__ == "__main__":
    main()
