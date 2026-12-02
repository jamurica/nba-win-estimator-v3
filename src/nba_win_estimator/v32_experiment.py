"""Chronological research on team strength and periodic Ridge refits."""

import json
from collections import defaultdict, deque
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, date, datetime
from itertools import groupby, product
from math import log, log1p, log10
from pathlib import Path
from time import perf_counter

import numpy as np

from .backtest import _binary_metrics
from .balldontlie import _locked
from .current_data import LEAGUE_ZONE
from .current_model import FrozenV3Model
from .data import Game
from .features import EloConfig, FeatureRow, build_features
from .forecast_ledger import fingerprint, score_quality, utc_text, write_csv
from .modeling import Forecasts, LinearModel, ModelSuite, _logistic, _sigmoid
from .v31_experiment import (
    HISTORY_STAGES,
    PPG_MODEL,
    _artifacts,
    _eligible,
    _expanded_fit,
    _expanded_inputs,
    _input_fingerprint,
    _new_directory,
    _write_json,
)

DEVELOPMENT_SEASONS = (2023, 2024, 2025)
ROLLOVER_TEST_SEASONS = (2026, 2027)
ELO_GRID = tuple(product((10, 20, 30), (60, 100), (0.55, 0.75)))
HYBRID_FORMS = ("form_5_diff", "form_10_diff", "form_15_diff", "form_ema_diff")
HYBRID_STATIC = ("elo_diff", "season_win_rate_diff", "season_margin_diff", "sos_diff")
PERIODIC_GAMES = 400
ROLLING_SEASONS = 3

METRIC_COLUMNS = (
    "validation_role", "season_end_year", "model_version", "games", "first_game_date",
    "last_game_date", "fixture_set_sha256", "initial_training_observations", "initial_training_end", "fit_count",
    "log_loss", "brier", "accuracy", "roc_auc", "ece_10", "margin_mae", "margin_rmse",
    "total_mae", "total_rmse", "elapsed_seconds", "forecast_kind",
)
RATING_COLUMNS = (
    "game_id", "game_date", "season_end_year", "stage", "home_team_id", "away_team_id",
    "rating_variant", "home_elo", "away_elo", "elo_diff", "hybrid_matchup_logit",
    "p_home_win", "forecast_kind",
)


def _protocol() -> dict:
    return {
        "format": 1,
        "development_seasons": list(DEVELOPMENT_SEASONS),
        "comparison_seasons": list(ROLLOVER_TEST_SEASONS),
        "season_2026": "historical season already studied in v3.1",
        "season_2027": "reserved current-season retrospective replay, never issued predictions",
        "cohort": "common non-neutral regular-season fixtures, features from earlier NBA dates",
        "source_requirements": "verified final scores, venue and chronology, no advanced statistics or API calls",
        "scoring": "rating-only forecasts produce win probabilities; full models also project margin and total",
        "e0": asdict(EloConfig()),
        "e1_grid": [list(setting) for setting in ELO_GRID],
        "e1_selection": "development pooled log loss, prefer E0 on ties",
        "e2": {
            "base": "E1", "margin_cap": 40, "normalization_margin": 10,
            "multiplier_bounds": [0.35, 1.8],
            "favorite_correction": "2.2 / max(1, 2.2 + 0.001 * winner adjusted Elo difference)",
            "ablation": "remove favorite correction",
        },
        "e3": {
            "base": "E1", "estimator": "standardized Logistic Regression C=1",
            "features": list(HYBRID_STATIC),
            "form_variants": list(HYBRID_FORMS), "ema_half_life_games": 5,
            "training": "fit on prior seasons for every scored season and Ridge training logit",
            "ablation": ["drop form", "drop strength of schedule"],
        },
        "periodic_games": PERIODIC_GAMES,
        "rolling_seasons": ROLLING_SEASONS,
        "rolling_window": "include the current partial season within the window",
        "fit_schedule": "refit at first league day after threshold using earlier outcomes only",
    }


def margin_multiplier(game: Game, pregame_home_probability: float, *, correct_favorite: bool = True) -> float:
    """Scale the classic residual by bounded margin, with optional winner-strength correction."""
    weight = log1p(min(abs(game.point_margin), 40)) / log(11)
    if correct_favorite:
        p = min(1 - 1e-8, max(1e-8, pregame_home_probability))
        winner_adjusted_diff = (1 if game.home_win else -1) * 400 * log10(p / (1 - p))
        weight *= 2.2 / max(1, 2.2 + 0.001 * winner_adjusted_diff)
    return min(1.8, max(0.35, weight))


def _probability_metrics(rows: list[FeatureRow], probability: Iterable[float]) -> dict:
    observed = np.asarray([row.game.home_win for row in rows], dtype=np.float64)
    return _binary_metrics(observed, np.asarray(tuple(probability), dtype=np.float64))


def _development(rows: Iterable[FeatureRow]) -> list[FeatureRow]:
    return [row for row in rows if row.game.season_end_year in DEVELOPMENT_SEASONS and _eligible(row.game)]


def _select_elo(history: list[Game]) -> tuple[EloConfig, list[dict]]:
    choices = []
    for k_factor, home_advantage, season_carryover in ELO_GRID:
        config = EloConfig(k_factor=k_factor, home_advantage=home_advantage, season_carryover=season_carryover)
        sample = _development(build_features(history, config))
        metrics = _probability_metrics(sample, (row.elo_home_win_probability for row in sample))
        choices.append((config, {"configuration": asdict(config), "games": len(sample), **metrics}))
    config, _ = min(choices, key=lambda pair: (pair[1]["log_loss"], pair[0] != EloConfig()))
    return config, [metrics for _, metrics in choices]


@dataclass(slots=True)
class _SeasonTeam:
    margins: deque[int] = field(default_factory=lambda: deque(maxlen=15))
    games: int = 0
    wins: int = 0
    margin_sum: float = 0.0
    opponent_elo_sum: float = 0.0
    form_ema: float | None = None

    def observe(self, margin: int, opponent_elo: float) -> None:
        self.games += 1
        self.wins += int(margin > 0)
        self.margin_sum += margin
        self.opponent_elo_sum += opponent_elo
        self.margins.append(margin)
        keep = 0.5 ** (1 / 5)
        self.form_ema = margin if self.form_ema is None else keep * self.form_ema + (1 - keep) * margin

    def snapshot(self) -> dict[str, float | None]:
        if not self.games:
            return {name: None for name in (*HYBRID_FORMS, *HYBRID_STATIC[1:])}
        margins = list(self.margins)
        return {
            **{f"form_{size}_diff": sum(margins[-size:]) / min(len(margins), size) for size in (5, 10, 15)},
            "form_ema_diff": self.form_ema,
            "season_win_rate_diff": self.wins / self.games,
            "season_margin_diff": self.margin_sum / self.games,
            "sos_diff": self.opponent_elo_sum / self.games,
        }


def _hybrid_inputs(rows: list[FeatureRow]) -> dict[str, dict[str, float | None]]:
    state = defaultdict(_SeasonTeam)
    values = {}
    for _, date_rows in groupby(rows, key=lambda row: row.game.game_date):
        slate = [row for row in date_rows if row.game.stage == "regular"]
        for row in slate:
            game = row.game
            home = state[game.season_end_year, game.home_team_id].snapshot()
            away = state[game.season_end_year, game.away_team_id].snapshot()
            values[game.game_id] = {
                "elo_diff": row.features["elo_diff"],
                **{name: value - away[name] if value is not None and away[name] is not None else None
                   for name, value in home.items()},
            }
        for row in slate:
            game = row.game
            state[game.season_end_year, game.home_team_id].observe(game.point_margin, row.features["away_elo"])
            state[game.season_end_year, game.away_team_id].observe(-game.point_margin, row.features["home_elo"])
    return values


def _historical_hybrid(
    rows: list[FeatureRow], inputs: dict[str, dict], names: tuple[str, ...],
) -> dict[str, tuple[float, float]]:
    """Generate each season's hybrid score with a predictor fit through the preceding season."""
    eligible = [row for row in rows if _eligible(row.game)]
    earlier: list[FeatureRow] = []
    output = {}
    for _, season_rows in groupby(eligible, key=lambda row: row.game.season_end_year):
        current = list(season_rows)
        if earlier and earlier[-1].game.game_date >= current[0].game.game_date:
            raise ValueError("Season-separated hybrid fitting requires earlier chronological dates")
        observed = np.asarray([row.game.home_win for row in earlier], dtype=np.float64)
        if len(np.unique(observed)) == 2:
            model = LinearModel.fit(
                [inputs[row.game.game_id] for row in earlier], names, observed, _logistic(1.0)
            )
            logits = model.predict([inputs[row.game.game_id] for row in current])
            output.update({
                row.game.game_id: (float(logit), float(probability))
                for row, logit, probability in zip(current, logits, _sigmoid(logits), strict=True)
            })
        earlier.extend(current)
    return output


def _hybrid_metrics(
    scores: dict[str, tuple[float, float]], sample: list[FeatureRow],
) -> dict:
    if not sample or any(row.game.game_id not in scores for row in sample):
        raise ValueError("Each development season needs an earlier cohort for hybrid fitting")
    return _probability_metrics(sample, (scores[row.game.game_id][1] for row in sample))


def _select_hybrid(rows: list[FeatureRow]) -> tuple[str, dict, dict]:
    inputs = _hybrid_inputs(rows)
    sample = _development(rows)
    candidates = {}
    for form in HYBRID_FORMS:
        scores = _historical_hybrid(rows, inputs, (*HYBRID_STATIC, form))
        candidates[form] = _hybrid_metrics(scores, sample)
    selected = min(HYBRID_FORMS, key=lambda form: candidates[form]["log_loss"])
    names = (*HYBRID_STATIC, selected)
    ablation = {}
    for dropped in ("sos_diff", selected):
        scores = _historical_hybrid(rows, inputs, tuple(name for name in names if name != dropped))
        ablation[dropped] = _hybrid_metrics(scores, sample)
    correlations = []
    for idx, left in enumerate(names):
        for right in names[idx + 1:]:
            records = (inputs[row.game.game_id] for row in sample)
            pairs = [
                (record[left], record[right]) for record in records
                if record[left] is not None and record[right] is not None
            ]
            if len(pairs) > 2 and all(np.std(column) > 0 for column in zip(*pairs, strict=True)):
                correlations.append({
                    "left": left, "right": right, "games": len(pairs),
                    "pearson": float(np.corrcoef(np.asarray(pairs).T)[0, 1]),
                })
    return selected, {"forms": candidates, "ablation": ablation}, {"development_correlations": correlations}


def _projected(values: Forecasts) -> list[dict]:
    return [
        {"p_selected_home": float(probability), "projected_margin": float(margin), "projected_total": float(total)}
        for probability, margin, total in zip(
            values.probabilities["margin_normal"], values.projected_margin, values.projected_total, strict=True,
        )
    ]


def _periodic(
    earlier: list[FeatureRow], test: list[FeatureRow], *, window: int | None,
) -> tuple[list[dict], list[dict]]:
    history = earlier.copy()
    forecasts, schedule = [], []
    model = None
    since_fit = 0
    for day, date_rows in groupby(test, key=lambda row: row.game.game_date):
        slate = list(date_rows)
        if model is None or since_fit >= PERIODIC_GAMES:
            start_season = slate[0].game.season_end_year - window + 1 if window else 0
            cohort = [row for row in history if start_season <= row.game.season_end_year]
            if not cohort:
                raise ValueError(f"No earlier training games fall inside the periodic window before {day}")
            if cohort[-1].game.game_date >= day:
                raise ValueError("Periodic fitting cannot use outcomes from the upcoming slate")
            model = ModelSuite.fit(cohort)
            schedule.append({
                "first_forecast_date": day.isoformat(),
                "training_start": cohort[0].game.game_date.isoformat(),
                "training_end": cohort[-1].game.game_date.isoformat(),
                "training_observations": len(cohort),
                "training_sha256": _input_fingerprint([row.game for row in cohort]),
            })
            since_fit = 0
        forecasts.extend(_projected(model.predict(slate)))
        history.extend(slate)
        since_fit += len(slate)
    return forecasts, schedule


def _fold_metrics(
    year: int, variants: dict[str, dict[str, FeatureRow]], chron: list[FeatureRow],
    expanded: dict, frozen_v3: FrozenV3Model,
) -> tuple[list[dict], dict]:
    test = [row for row in chron if row.game.season_end_year == year]
    earlier = [row for row in chron if row.game.game_date < test[0].game.game_date]
    outcome = [{"home_score": row.game.home_score, "away_score": row.game.away_score} for row in test]
    role = ("development" if year in DEVELOPMENT_SEASONS else "prior_v31_test_retrospective"
            if year == 2026 else "current_season_retrospective")
    common = {
        "validation_role": role,
        "season_end_year": year,
        "games": len(test),
        "first_game_date": test[0].game.game_date.isoformat(),
        "last_game_date": test[-1].game.game_date.isoformat(),
        "fixture_set_sha256": fingerprint({"ids": [row.game.game_id for row in test]}),
        "forecast_kind": "historical_replay",
    }
    results = []
    schedules = {}
    for name, by_id in variants.items():
        fold_train = [by_id[row.game.game_id] for row in earlier]
        fold_test = [by_id[row.game.game_id] for row in test]
        results.append({
            **common, "model_version": f"rating_{name}",
            **_probability_metrics(test, (row.elo_home_win_probability for row in fold_test)),
        })
        started = perf_counter()
        predictions = _projected(ModelSuite.fit(fold_train).predict(fold_test))
        results.append({
            **common, "model_version": f"ridge_{name}", "fit_count": 1,
            "initial_training_end": fold_train[-1].game.game_date.isoformat(),
            "initial_training_observations": len(fold_train),
            "elapsed_seconds": perf_counter() - started,
            **score_quality(predictions, outcome),
        })
    started = perf_counter()
    frozen = [forecast.excel_fields() for forecast in frozen_v3.predict_many(test)]
    results.append({
        **common, "model_version": "frozen_v3", "fit_count": 0,
        "elapsed_seconds": perf_counter() - started, **score_quality(frozen, outcome),
    })
    started = perf_counter()
    _, points = _expanded_fit(earlier, test, expanded, PPG_MODEL)
    results.append({
        **common, "model_version": PPG_MODEL, "fit_count": 1,
        "initial_training_end": earlier[-1].game.game_date.isoformat(),
        "initial_training_observations": len(earlier),
        "elapsed_seconds": perf_counter() - started, **score_quality(points, outcome),
    })
    for label, window in (("periodic_expanding", None), ("periodic_rolling", ROLLING_SEASONS)):
        started = perf_counter()
        predictions, schedule = _periodic(earlier, test, window=window)
        schedules[label] = schedule
        results.append({
            **common, "model_version": label, "fit_count": len(schedule),
            "initial_training_end": schedule[0]["training_end"],
            "initial_training_observations": schedule[0]["training_observations"],
            "elapsed_seconds": perf_counter() - started,
            **score_quality(predictions, outcome),
        })
    return results, schedules


def _evaluate(history: list[Game], frozen_v3: FrozenV3Model) -> tuple[dict, list[dict]]:
    development = [game for game in history if game.season_end_year <= max(DEVELOPMENT_SEASONS)]
    if not {game.season_end_year for game in development if _eligible(game)}.intersection(DEVELOPMENT_SEASONS):
        raise ValueError("Verified regular-season development history is required")
    chosen_elo, grid = _select_elo(development)
    e1_development = build_features(development, chosen_elo)
    e2_development = build_features(development, chosen_elo, rating_multiplier=margin_multiplier)
    e2_uncorrected = build_features(
        development, chosen_elo,
        rating_multiplier=lambda game, probability: margin_multiplier(game, probability, correct_favorite=False),
    )
    e2_comparison = {}
    for label, rows in (("corrected", e2_development), ("without_favorite_correction", e2_uncorrected)):
        sample = _development(rows)
        e2_comparison[label] = _probability_metrics(sample, (row.elo_home_win_probability for row in sample))
    form, hybrid_development, correlations = _select_hybrid(e1_development)

    timings, variants = {}, {}
    for name, config, multiplier in (
        ("E0", EloConfig(), None), ("E1", chosen_elo, None), ("E2", chosen_elo, margin_multiplier),
    ):
        started = perf_counter()
        variants[name] = {row.game.game_id: row for row in build_features(
            history, config, rating_multiplier=multiplier,
        )}
        timings[name] = perf_counter() - started
    started = perf_counter()
    e1 = list(variants["E1"].values())
    hybrid = _historical_hybrid(e1, _hybrid_inputs(e1), (*HYBRID_STATIC, form))
    variants["E3"] = {
        key: replace(variants["E1"][key], features={**variants["E1"][key].features, "elo_diff": logit},
                     elo_home_win_probability=probability)
        for key, (logit, probability) in hybrid.items()
    }
    timings["E3"] = perf_counter() - started
    classic = list(variants["E0"].values())
    expanded = _expanded_inputs(classic)
    # Full Ridge fits share the same earlier dates for every variant. The warm-up season
    # is used to fit E3 but has no cross-fitted hybrid output and is excluded here.
    chron = [row for row in classic if row.game.game_id in hybrid and _eligible(row.game)]
    available = {row.game.season_end_year for row in chron}
    years = sorted(available.intersection((*DEVELOPMENT_SEASONS, *ROLLOVER_TEST_SEASONS)))
    if not years:
        raise ValueError("The study has no common chronological evaluation games")
    if not any(row.game.season_end_year < years[0] for row in chron):
        raise ValueError("A common earlier training cohort is required for every comparison fold")
    evaluation, schedules = [], {}
    for year in years:
        metrics, schedule = _fold_metrics(year, variants, chron, expanded, frozen_v3)
        evaluation.extend(metrics)
        schedules[str(year)] = schedule
    history_rows = [{
        "game_id": row.game.game_id,
        "game_date": row.game.game_date.isoformat(),
        "season_end_year": row.game.season_end_year,
        "stage": row.game.stage,
        "home_team_id": row.game.home_team_id,
        "away_team_id": row.game.away_team_id,
        "rating_variant": version,
        "home_elo": row.features["home_elo"] if version != "E3" else None,
        "away_elo": row.features["away_elo"] if version != "E3" else None,
        "elo_diff": row.features["elo_diff"] if version != "E3" else None,
        "hybrid_matchup_logit": row.features["elo_diff"] if version == "E3" else None,
        "p_home_win": row.elo_home_win_probability,
        "forecast_kind": "historical_replay",
    } for version, by_id in variants.items() for row in by_id.values()]
    return {
        "selected_elo": asdict(chosen_elo),
        "selected_hybrid_form": form,
        "development": {"elo_grid": grid, "E2": e2_comparison, "E3": hybrid_development, **correlations},
        "metrics": evaluation,
        "periodic_schedule": schedules,
        "rating_replay_seconds": timings,
        "quality_claim": "Retrospective results only. Prospective acceptance is separate.",
    }, history_rows


def evaluate_models(
    data_dir: Path, games: Iterable[Game], frozen_v3: FrozenV3Model, *, through: date | None = None,
    output_dir: Path | None = None, as_of: datetime | None = None, provenance: dict | None = None,
) -> dict:
    """Publish a private, content-addressed evaluation without changing the model registry."""
    moment = as_of or datetime.now(UTC)
    timestamp = utc_text(moment)
    league_today = moment.astimezone(LEAGUE_ZONE).date()
    cutoff = through or league_today
    if type(cutoff) is not date or cutoff > league_today:
        raise ValueError("Evaluation cutoff must be an NBA league date through today")
    history = sorted(
        (game for game in games if game.game_date <= cutoff and game.stage in HISTORY_STAGES),
        key=lambda game: (game.game_date, game.game_id),
    )
    if not history or any(
        type(game.home_score) is not int or type(game.away_score) is not int
        or min(game.home_score, game.away_score) <= 0 or game.home_score == game.away_score
        or game.home_team_id == game.away_team_id
        for game in history
    ):
        raise ValueError("Evaluation requires verified completed games")
    protocol = _protocol()
    identity = {
        "protocol_sha256": fingerprint(protocol),
        "input_sha256": _input_fingerprint(history),
        "source_provenance_sha256": fingerprint(provenance or {}),
        "frozen_model_sha256": frozen_v3.parameters_sha256,
        "through": history[-1].game_date.isoformat(),
    }
    folder = output_dir if output_dir is not None else data_dir / "exports/v32/evaluations"
    destination = folder / fingerprint(identity)[:20]
    with _locked(folder / "evaluation.lock"):
        if destination.exists():
            saved = json.loads((destination / "receipt.json").read_bytes())
            if any(saved.get(key) != value for key, value in identity.items()) or (
                saved.get("artifacts") != _artifacts(destination, "receipt.json")
            ):
                raise ValueError("The existing evaluation receipt or historical export failed verification")
            return {**saved, "directory": str(destination)}
        evaluated, ratings = _evaluate(history, frozen_v3)
        report = {
            **identity, **evaluated, "as_of_utc": timestamp, "status": "complete",
            "protocol": protocol, "source_games": len(history),
            "provenance": provenance or {},
        }
        with _new_directory(destination) as pending:
            write_csv(pending / "metrics.csv", METRIC_COLUMNS, report["metrics"])
            write_csv(pending / "rating_replay.csv", RATING_COLUMNS, ratings)
            report["artifacts"] = _artifacts(pending, "receipt.json")
            _write_json(pending / "receipt.json", report)
    return {**report, "directory": str(destination)}
