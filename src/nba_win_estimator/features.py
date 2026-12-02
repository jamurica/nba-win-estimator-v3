"""Pregame features from completed games, with one information cutoff per date."""

from collections import defaultdict, deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date
from itertools import groupby
from math import isfinite

from .data import Game

type RatingMultiplier = Callable[[Game, float], float]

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
class Fixture:
    """The known matchup metadata without a result or a publication timestamp."""

    game_id: str
    season_end_year: int
    game_date: date
    home_team_id: str
    away_team_id: str
    neutral_site: bool = False
    stage: str = "regular"


@dataclass(frozen=True, slots=True)
class FeatureRow[Matchup: (Game, Fixture) = Game]:
    game: Matchup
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


def _ordered[Matchup: (Game, Fixture)](games: Iterable[Matchup]) -> list[Matchup]:
    ordered = sorted(games, key=lambda game: (game.game_date, game.game_id))
    if len({game.game_id for game in ordered}) != len(ordered):
        raise ValueError("Game IDs must be unique")
    return ordered


def _slate_season(slate: list[Game] | list[Fixture]) -> int:
    season = slate[0].season_end_year
    if any(game.season_end_year != season for game in slate):
        raise ValueError(f"Games on {slate[0].game_date} belong to multiple seasons")
    return season


class _PregameState:
    def __init__(self, config: EloConfig, rating_multiplier: RatingMultiplier | None = None) -> None:
        self.config = config
        self.rating_multiplier = rating_multiplier
        self.ratings: dict[str, float] = defaultdict(lambda: config.initial_rating)
        self.history: dict[str, _TeamHistory] = defaultdict(_TeamHistory)
        self.empty_history = _TeamHistory()
        self.season: int | None = None

    def _carry(self, rating: float, season: int) -> float:
        if self.season is None or season == self.season:
            return rating
        if season < self.season:
            raise ValueError("Seasons must progress in chronological order")
        carryover = self.config.season_carryover ** (season - self.season)
        return self.config.initial_rating + carryover * (rating - self.config.initial_rating)

    def enter_season(self, season: int) -> None:
        if self.season is not None and season != self.season:
            for team, rating in self.ratings.items():
                self.ratings[team] = self._carry(rating, season)
            self.history.clear()
        self.season = season

    def _elo(self, game: Game | Fixture) -> tuple[float, float, float]:
        home = self._carry(
            self.ratings.get(game.home_team_id, self.config.initial_rating), game.season_end_year
        )
        away = self._carry(
            self.ratings.get(game.away_team_id, self.config.initial_rating), game.season_end_year
        )
        difference = home - away
        adjusted = difference if game.neutral_site else difference + self.config.home_advantage
        factor = 10 ** (-abs(adjusted) / 400)
        probability = (1 if adjusted >= 0 else factor) / (1 + factor)
        return home, away, probability

    def snapshot[Matchup: (Game, Fixture)](self, game: Matchup) -> FeatureRow[Matchup]:
        home, away, probability = self._elo(game)
        histories = self.history if game.season_end_year == self.season else {}
        values = {
            "elo_diff": home - away,
            "neutral_site": int(game.neutral_site),
            **histories.get(game.home_team_id, self.empty_history).features("home", game.game_date, home),
            **histories.get(game.away_team_id, self.empty_history).features("away", game.game_date, away),
        }
        return FeatureRow(game, values, probability)

    def apply_results(
        self, probabilities: Iterable[tuple[Game, float]], *, game_deltas: dict[str, float] | None = None
    ) -> None:
        day_updates: dict[str, float] = defaultdict(float)
        for game, probability in probabilities:
            delta = self.config.k_factor * (game.home_win - probability)
            if self.rating_multiplier is not None:
                multiplier = self.rating_multiplier(game, probability)
                if not isfinite(multiplier) or multiplier < 0:
                    raise ValueError("An Elo update multiplier must be finite and nonnegative")
                delta *= multiplier
            if game_deltas is not None:
                game_deltas[game.game_id] = delta
            day_updates[game.home_team_id] += delta
            day_updates[game.away_team_id] -= delta
            self.history[game.home_team_id].record(game.game_date, game.home_score, game.away_score)
            self.history[game.away_team_id].record(game.game_date, game.away_score, game.home_score)
        for team, update in day_updates.items():
            self.ratings[team] += update

    def replay_day(self, slate: list[Game]) -> None:
        self.enter_season(_slate_season(slate))
        self.apply_results((game, self._elo(game)[2]) for game in slate)


def build_features(
    games: Iterable[Game],
    config: EloConfig = EloConfig(),
    *,
    rating_multiplier: RatingMultiplier | None = None,
) -> list[FeatureRow]:
    """Build date-grouped historical features and update histories after each slate."""
    state = _PregameState(config, rating_multiplier)
    feature_rows: list[FeatureRow] = []
    for _, date_games in groupby(_ordered(games), key=lambda game: game.game_date):
        slate = list(date_games)
        state.enter_season(_slate_season(slate))
        day_rows = [state.snapshot(game) for game in slate]
        feature_rows.extend(day_rows)
        state.apply_results((row.game, row.elo_home_win_probability) for row in day_rows)
    return feature_rows


def build_fixture_features(
    history: Iterable[Game],
    fixtures: Iterable[Fixture],
    config: EloConfig = EloConfig(),
    *,
    rating_multiplier: RatingMultiplier | None = None,
) -> list[FeatureRow[Fixture]]:
    """Score ordered fixtures with results from strictly earlier league dates.

    The caller limits history to final results already available at its cutoff.
    Fixture snapshots leave history unchanged, including across season breaks.
    """
    ordered = _ordered(fixtures)
    if not ordered:
        return []

    last_date = ordered[-1].game_date
    past = _ordered(game for game in history if game.game_date < last_date)
    result_dates = groupby(past, key=lambda game: game.game_date)
    pending = next(result_dates, None)
    state = _PregameState(config, rating_multiplier)
    rows: list[FeatureRow[Fixture]] = []
    played_ids: set[str] = set()
    for day, date_fixtures in groupby(ordered, key=lambda fixture: fixture.game_date):
        while pending is not None and pending[0] < day:
            result_slate = list(pending[1])
            state.replay_day(result_slate)
            played_ids.update(game.game_id for game in result_slate)
            pending = next(result_dates, None)

        slate = list(date_fixtures)
        _slate_season(slate)
        if any(fixture.game_id in played_ids for fixture in slate):
            raise ValueError("A fixture already has a result from an earlier date")
        rows.extend(state.snapshot(fixture) for fixture in slate)
    return rows
