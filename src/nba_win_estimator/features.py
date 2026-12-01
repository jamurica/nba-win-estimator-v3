"""Pregame features from completed games, with one information cutoff per date."""

from collections import defaultdict, deque
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from itertools import groupby
from math import isfinite

from .data import Game

TEAM_FEATURES = (
    "elo",
    "games_played",
    "win_pct_last_5",
    "points_for_last_5",
    "points_against_last_5",
    "point_margin_last_5",
    "days_since_last_game",
    "back_to_back",
)
FEATURE_NAMES = ("elo_diff", "neutral_site") + tuple(
    f"{side}_{name}" for side in ("home", "away") for name in TEAM_FEATURES
)


@dataclass(frozen=True, slots=True)
class EloConfig:
    """Elo uses a 400-point scale and updates by K times outcome minus expectation."""

    initial_rating: float = 1500.0
    k_factor: float = 20.0
    home_advantage: float = 100.0
    season_carryover: float = 0.75

    def __post_init__(self) -> None:
        if not all(
            isfinite(value)
            for value in (self.initial_rating, self.k_factor, self.home_advantage)
        ):
            raise ValueError("Elo settings must be finite")
        if self.k_factor < 0 or self.home_advantage < 0:
            raise ValueError("Elo K and home advantage must be nonnegative")
        if not 0 <= self.season_carryover <= 1:
            raise ValueError("Elo season carryover must be between zero and one")


@dataclass(frozen=True, slots=True)
class FeatureRow:
    game: Game
    features: dict[str, int | float | None]
    elo_home_win_probability: float


@dataclass(slots=True)
class _TeamHistory:
    games_played: int = 0
    last_game_date: date | None = None
    recent_scores: deque[tuple[int, int]] = field(default_factory=lambda: deque(maxlen=5))

    def record(self, game_date: date, points_for: int, points_against: int) -> None:
        self.games_played += 1
        self.last_game_date = game_date
        self.recent_scores.append((points_for, points_against))

    def features(
        self, side: str, day: date, rating: float
    ) -> dict[str, int | float | None]:
        days = (day - self.last_game_date).days if self.last_game_date else None
        values: dict[str, int | float | None] = {
            "elo": rating,
            "games_played": self.games_played,
            "win_pct_last_5": None,
            "points_for_last_5": None,
            "points_against_last_5": None,
            "point_margin_last_5": None,
            "days_since_last_game": days,
            "back_to_back": None if days is None else int(days == 1),
        }
        count = len(self.recent_scores)
        if count:
            points_for = sum(scored for scored, _ in self.recent_scores) / count
            points_against = sum(allowed for _, allowed in self.recent_scores) / count
            values.update(
                win_pct_last_5=sum(scored > allowed for scored, allowed in self.recent_scores)
                / count,
                points_for_last_5=points_for,
                points_against_last_5=points_against,
                point_margin_last_5=points_for - points_against,
            )
        return {f"{side}_{name}": value for name, value in values.items()}


def build_features(games: Iterable[Game], config: EloConfig = EloConfig()) -> list[FeatureRow]:
    """Build ordered features using prior dates only.

    Results update Elo after the entire date group is emitted. Elo carries
    forward across seasons with shrinkage toward the initial rating. Form,
    counts and rest start fresh each season. Form averages use at most five
    completed games and are missing until a result is available.
    """
    ordered_games = sorted(games, key=lambda game: (game.game_date, game.game_id))
    if len({game.game_id for game in ordered_games}) != len(ordered_games):
        raise ValueError("Game IDs must be unique")
    ratings: dict[str, float] = defaultdict(lambda: config.initial_rating)
    history: dict[str, _TeamHistory] = defaultdict(_TeamHistory)
    feature_rows: list[FeatureRow] = []
    previous_season: int | None = None

    for day, date_games in groupby(ordered_games, key=lambda game: game.game_date):
        slate = list(date_games)
        season = slate[0].season_end_year
        if any(game.season_end_year != season for game in slate):
            raise ValueError(f"Games on {day} belong to multiple seasons")
        if previous_season is not None and season != previous_season:
            if season < previous_season:
                raise ValueError("Seasons must progress in chronological order")
            carryover = config.season_carryover ** (season - previous_season)
            for team, rating in ratings.items():
                ratings[team] = config.initial_rating + carryover * (rating - config.initial_rating)
            history.clear()
        previous_season = season

        day_rows: list[FeatureRow] = []
        for game in slate:
            home = game.home_team_id
            away = game.away_team_id
            difference = ratings[home] - ratings[away]
            adjusted = difference if game.neutral_site else difference + config.home_advantage
            factor = 10 ** (-abs(adjusted) / 400)
            probability = (1 if adjusted >= 0 else factor) / (1 + factor)
            values = {
                "elo_diff": difference,
                "neutral_site": int(game.neutral_site),
                **history[home].features("home", day, ratings[home]),
                **history[away].features("away", day, ratings[away]),
            }
            day_rows.append(FeatureRow(game, values, probability))

        feature_rows.extend(day_rows)
        day_updates: dict[str, float] = defaultdict(float)
        for row in day_rows:
            game = row.game
            delta = config.k_factor * (game.home_win - row.elo_home_win_probability)
            day_updates[game.home_team_id] += delta
            day_updates[game.away_team_id] -= delta
            history[game.home_team_id].record(day, game.home_score, game.away_score)
            history[game.away_team_id].record(day, game.away_score, game.home_score)
        for team, update in day_updates.items():
            ratings[team] += update
    return feature_rows
