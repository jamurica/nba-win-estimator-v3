"""First-quarter baselines, Ridge and boosting models on stacked team and opponent perspectives."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
from sklearn.linear_model import Ridge

from .features import FeatureRow
from .modeling import LinearModel, Vector
from .q1_data import Q1Label
from .q1_features import share
from .v40_model import Boosting

SIDES = ("home", "away")
TEAM_FG_TERMS = (
    "points_for_season", "points_against_season", "points_for_venue", "points_against_venue",
    "rolling_10_points_for", "rolling_10_points_against", "ewma_points_for", "ewma_points_against",
    "elo", "sos_elo", "win_pct_season", "point_margin_season", "pace_48_season", "pace_48_recent",
    "off_rating_season", "off_rating_recent", "def_rating_season", "def_rating_recent", "efg_rate_recent",
    "turnover_rate_recent", "offensive_rebound_rate_recent", "free_throw_rate_recent",
)
TEAM_Q1_TERMS = (
    "q1_for_season", "q1_against_season", "q1_for_venue", "q1_against_venue", "q1_for_rolling",
    "q1_against_rolling", "q1_share_for", "q1_share_against",
)
CONTEXT_TERMS = ("days_since_last_game", "back_to_back")


def _paired(terms: Sequence[str]) -> tuple[str, ...]:
    return tuple(f"{prefix}_{term}" for prefix in ("team", "opponent") for term in terms)


CONTEXT = ("is_home", "neutral_site", "elo_edge", *_paired(CONTEXT_TERMS))
FULL_GAME = ("league_points", "league_pace_48", "league_off_rating", *_paired(TEAM_FG_TERMS))
FIRST_QUARTER = ("league_q1_points", "league_q1_venue", "league_q1_share", *_paired(TEAM_Q1_TERMS))
ABSENCE_SETS = {
    "bucket": ("own_missing_1", "own_missing_2plus", "opp_missing_1", "opp_missing_2plus"),
    "share": ("own_missing_share", "opp_missing_share"),
    "bucket_share": ("own_missing_1", "own_missing_2plus", "opp_missing_1", "opp_missing_2plus",
                     "own_missing_share", "opp_missing_share"),
    "bucket_top2": ("own_missing_1", "own_missing_2plus", "opp_missing_1", "opp_missing_2plus",
                    "own_top2_missing", "opp_top2_missing"),
}
BASE = CONTEXT + FULL_GAME + FIRST_QUARTER
FEATURE_SETS = {
    "fg": CONTEXT + FULL_GAME,
    "q1": CONTEXT + FIRST_QUARTER,
    "both": BASE,
    **{f"both_abs_{name}": BASE + terms for name, terms in ABSENCE_SETS.items()},
}
ABLATION = ("fg", "q1", "both", "both_abs_bucket")
ABSENCE_VARIANTS = tuple(f"both_abs_{name}" for name in ABSENCE_SETS)
COMPLEXITY = {"fg": 1, "q1": 1, "both": 2, **dict.fromkeys(ABSENCE_VARIANTS, 3)}
BUCKET_TERMS = ABSENCE_SETS["bucket"]


def perspectives(rows: Sequence[FeatureRow]) -> list[dict[str, float | int | None]]:
    """Two predictor dicts per fixture: the home team's attack, then the away team's attack."""
    values = []
    for row in rows:
        features = row.features
        neutral = bool(row.game.neutral_site)
        for side, opponent in (SIDES, SIDES[::-1]):
            own_elo, other_elo = features.get(f"{side}_elo"), features.get(f"{opponent}_elo")
            item = {
                "is_home": int(side == "home" and not neutral), "neutral_site": int(neutral),
                "elo_edge": None if own_elo is None or other_elo is None else own_elo - other_elo,
                "league_points": features.get("league_points"), "league_pace_48": features.get("league_pace_48"),
                "league_off_rating": features.get("league_off_rating"),
                "league_q1_points": features.get("league_q1_points"),
                "league_q1_venue": features.get(f"league_q1_{side}"),
                "league_q1_share": features.get("league_q1_share"),
            }
            for prefix, orientation in (("team", side), ("opponent", opponent)):
                for term in TEAM_FG_TERMS + TEAM_Q1_TERMS + CONTEXT_TERMS:
                    item[f"{prefix}_{term}"] = features.get(f"{orientation}_{term}")
            for prefix, orientation in (("own", side), ("opp", opponent)):
                bucket = features.get(f"{orientation}_missing_bucket")
                item[f"{prefix}_missing_1"] = None if bucket is None else int(bucket == 1)
                item[f"{prefix}_missing_2plus"] = None if bucket is None else int(bucket == 2)
                item[f"{prefix}_top2_missing"] = features.get(f"{orientation}_top2_missing")
                item[f"{prefix}_missing_share"] = features.get(f"{orientation}_missing_share")
            values.append(item)
    return values


def q1_targets(rows: Sequence[FeatureRow], labels: Mapping[str, Q1Label]) -> Vector:
    return np.asarray([(labels[row.game.game_id].home_q1, labels[row.game.game_id].away_q1) for row in rows],
                      dtype=np.float64).reshape(-1, 2)


@dataclass(frozen=True, slots=True)
class Q1Ridge:
    variant: str
    alpha: float
    model: LinearModel

    @classmethod
    def fit(cls, rows: Sequence[FeatureRow], labels: Mapping[str, Q1Label], variant: str, alpha: float) -> "Q1Ridge":
        if len(rows) < 40:
            raise ValueError("A Q1 fit requires at least 40 labelled games")
        targets = q1_targets(rows, labels).ravel()
        estimator = Ridge(alpha=alpha, solver="cholesky")
        return cls(variant, alpha, LinearModel.fit(perspectives(rows), FEATURE_SETS[variant], targets, estimator))

    def predict(self, rows: Sequence[FeatureRow]) -> Vector:
        if not rows:
            return np.empty((0, 2))
        return self.model.predict(perspectives(rows)).reshape(-1, 2)

    def effects(self) -> dict[str, float]:
        """Points per unit change of each absence input, undoing the training standardization."""
        names = self.model.names
        return {name: float(self.model.coefficients[index] / self.model.transform.scales[index])
                for index, name in enumerate(names) if name.startswith(("own_", "opp_"))}


@dataclass(frozen=True, slots=True)
class Q1Boost:
    variant: str
    depth: int
    model: Boosting

    @classmethod
    def fit(cls, rows: Sequence[FeatureRow], labels: Mapping[str, Q1Label], variant: str, depth: int) -> "Q1Boost":
        targets = q1_targets(rows, labels).ravel()
        return cls(variant, depth, Boosting.fit(perspectives(rows), FEATURE_SETS[variant], targets, depth))

    def predict(self, rows: Sequence[FeatureRow]) -> Vector:
        if not rows:
            return np.empty((0, 2))
        return self.model.predict(perspectives(rows)).reshape(-1, 2)


def _feature(rows: Sequence[FeatureRow], name: str) -> Vector:
    return np.asarray([np.nan if (value := row.features.get(name)) is None else value for row in rows],
                      dtype=np.float64)


def scaled_league(rows: Sequence[FeatureRow], points: Vector) -> Vector:
    """B0: the earlier-date league Q1 share of game points times each full-game point forecast."""
    return points * _feature(rows, "league_q1_share")[:, None]


def team_shares(rows: Sequence[FeatureRow], prior: float) -> Vector:
    """B1 shares: league share plus the attacking team's and the opponent's shrunk deviations."""
    result = np.full((len(rows), 2), np.nan)
    for index, row in enumerate(rows):
        values = row.features
        league, points = values.get("league_q1_share"), values.get("league_points_per_team")
        if league is None or points is None:
            continue
        for column, (side, opponent) in enumerate((SIDES, SIDES[::-1])):
            attack = share(values[f"{side}_q1_sum_for"], values[f"{side}_pts_sum_for"], prior, league, points)
            defense = share(values[f"{opponent}_q1_sum_against"], values[f"{opponent}_pts_sum_against"],
                            prior, league, points)
            result[index, column] = league + (attack - league) + (defense - league)
    return result


def scaled_team(rows: Sequence[FeatureRow], points: Vector, prior: float) -> Vector:
    return points * team_shares(rows, prior)


def rolling_average(rows: Sequence[FeatureRow]) -> Vector:
    """B2: league venue Q1 points plus shrunk rolling attack and opponent defence deviations."""
    league = _feature(rows, "league_q1_points")
    columns = []
    for side, opponent in (SIDES, SIDES[::-1]):
        attack = _feature(rows, f"{side}_q1_for_rolling")
        defense = _feature(rows, f"{opponent}_q1_against_rolling")
        columns.append(_feature(rows, f"league_q1_{side}") + (attack - league) + (defense - league))
    return np.column_stack(columns)


@dataclass(frozen=True, slots=True)
class AbsenceOffsets:
    """B0+A: fixed point offsets by own and opponent missing-core bucket, added to a scaled forecast.

    The fitted intercept is a diagnostic of the base model's level error and is never added; the operational
    model in ``q1_operational`` keeps the same rule.
    """

    offsets: dict[str, float]
    intercept: float
    games: int

    @classmethod
    def fit(cls, rows: Sequence[FeatureRow], base: Vector, actual: Vector) -> "AbsenceOffsets":
        values = perspectives(rows)
        residuals = (actual - base).ravel()
        design, target = [], []
        for item, residual in zip(values, residuals, strict=True):
            if np.isfinite(residual) and all(item[name] is not None for name in BUCKET_TERMS):
                design.append([1.0, *(item[name] for name in BUCKET_TERMS)])
                target.append(residual)
        if len(target) < 40:
            raise ValueError("Absence offsets require at least 40 team perspectives with known buckets")
        coefficients = np.linalg.lstsq(np.asarray(design, dtype=np.float64), np.asarray(target), rcond=None)[0]
        return cls(dict(zip(BUCKET_TERMS, map(float, coefficients[1:]), strict=True)), float(coefficients[0]),
                   len(target) // 2)

    def apply(self, rows: Sequence[FeatureRow], base: Vector) -> Vector:
        shifts = np.asarray([sum(self.offsets[name] * (item[name] or 0) for name in BUCKET_TERMS)
                             for item in perspectives(rows)]).reshape(-1, 2)
        return base + shifts


TARGETS = ("home", "away", "total")


def coordinates(pairs: Vector) -> Vector:
    return np.column_stack((pairs, pairs.sum(axis=1)))


def point_metrics(predicted: Vector, actual: Vector) -> dict[str, float]:
    """MAE, RMSE and mean signed error (actual minus predicted) for home, away and total Q1 points."""
    if not len(actual):
        return {}
    errors = coordinates(actual) - coordinates(predicted)
    result = {}
    for index, target in enumerate(TARGETS):
        column = errors[:, index]
        result[f"mae_{target}"] = float(np.abs(column).mean())
        result[f"rmse_{target}"] = float(np.sqrt((column ** 2).mean()))
        result[f"mean_signed_error_{target}"] = float(column.mean())
    result["mean_score_mae"] = (result["mae_home"] + result["mae_away"]) / 2
    return result
