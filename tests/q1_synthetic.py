"""Synthetic first-quarter rows, labels and operational artifacts for tests. No real data is read."""

from datetime import UTC, date, datetime, timedelta

import numpy as np

from nba_win_estimator.data import Game
from nba_win_estimator.features import FeatureRow
from nba_win_estimator.q1_data import Q1Label
from nba_win_estimator.q1_operational import BasePoints, artifact_bytes, fit_q1_model

TRUE_OFFSETS = {"own_missing_1": -0.3, "own_missing_2plus": -0.9, "opp_missing_1": 0.2, "opp_missing_2plus": 0.4}
SHARE = 0.245
ENSEMBLE = "v40-ensemble-20261101-0123456789abcdef"
ENSEMBLE_SHA = "e" * 64
CHAMPION = "v3"
CHAMPION_SHA = "c" * 64
TRAINED = datetime(2026, 12, 1, 12, tzinfo=UTC)


def synthetic_rows(games: int = 1200, *, seed: int = 7, season_shift: float = 0.0,
                   noise: float = 5.0) -> tuple[list[FeatureRow], dict[str, Q1Label], np.ndarray]:
    """Rows over 2024-25 and 2025-26 with known bucket effects; each season's Q1 level is shifted apart."""
    generator = np.random.default_rng(seed)
    rows, labels, points = [], {}, []
    half = games // 2
    for index in range(games):
        season = 2025 if index < half else 2026
        day = date(2024, 10, 22) + timedelta(days=index // 8) if index < half else date(2025, 10, 21) + timedelta(
            days=(index - half) // 8)
        home_bucket, away_bucket = (int(value) for value in generator.choice(3, size=2, p=(0.5, 0.35, 0.15)))
        home_points, away_points = 114 + generator.normal(0, 3), 111 + generator.normal(0, 3)
        shift = season_shift if season == 2026 else -season_shift

        def effect(own: int, other: int) -> float:
            return (TRUE_OFFSETS["own_missing_1"] * (own == 1) + TRUE_OFFSETS["own_missing_2plus"] * (own == 2)
                    + TRUE_OFFSETS["opp_missing_1"] * (other == 1) + TRUE_OFFSETS["opp_missing_2plus"] * (other == 2))

        home_q1 = max(0, round(SHARE * home_points + effect(home_bucket, away_bucket) + shift
                               + generator.normal(0, noise)))
        away_q1 = max(0, round(SHARE * away_points + effect(away_bucket, home_bucket) + shift
                               + generator.normal(0, noise)))
        game_id = f"syn:{index}"
        game = Game(game_id, season, day, "BOS", "PHI", 110 + index % 7, 100 + index % 5)
        rows.append(FeatureRow(game, {"league_q1_share": SHARE, "home_missing_bucket": home_bucket,
                                      "away_missing_bucket": away_bucket}, 0.5))
        labels[game_id] = Q1Label(game_id, home_q1, away_q1, (home_q1, 25, 25, 25), (away_q1, 25, 25, 25),
                                  f"espn{index}", "schedule_identity", "0" * 64)
        points.append((home_points, away_points))
    return rows, labels, np.asarray(points)


def synthetic_artifact(*, games: int = 1200, ensemble: str = ENSEMBLE, champion: str = CHAMPION,
                       trained: datetime = TRAINED, seed: int = 7) -> dict:
    rows, labels, points = synthetic_rows(games, seed=seed)
    cutoff = rows[-1].game.game_date
    return fit_q1_model(
        rows, labels, offset_base=points,
        sources=[BasePoints("ensemble", ensemble, ENSEMBLE_SHA, points),
                 BasePoints("fallback_v3", champion, CHAMPION_SHA, points)],
        cutoff=cutoff, share_reference={"league_q1_share": SHARE}, provenance={"synthetic": True},
        trained_at=trained,
    )


def synthetic_payload(**options) -> bytes:
    return artifact_bytes(synthetic_artifact(**options))
