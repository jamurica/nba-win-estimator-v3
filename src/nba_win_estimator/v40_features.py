"""Season, scoring and possession features reproduced at each prior NBA date cutoff."""

from collections import deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import groupby
from statistics import fmean

from .data import Game
from .features import (
    EloConfig,
    FeatureRow,
    Fixture,
    RatingMultiplier,
    build_features,
    build_fixture_features,
)
from .v40_data import TeamGamePair

SIDES = ("home", "away")
SCORE_NAMES = ("points_for", "points_against", "win_pct", "point_margin")
FORM_WINDOWS = (5, 10, 15)
FORM_EWMA_SPAN = 10
PACE_NAMES = ("pace_48", "off_rating", "def_rating", "net_rating")
FACTOR_NAMES = ("efg_rate", "turnover_rate", "offensive_rebound_rate", "free_throw_rate")
ADVANCED_NAMES = PACE_NAMES + FACTOR_NAMES
ADVANCED_WINDOW = 10
SEASON_PRIOR_GAMES = 8
VENUE_PRIOR_GAMES = 5
LEAGUE_PRIOR_GAMES = 50
ADVANCED_MIN_GAMES = 3
ADVANCED_MAX_GAP = 2


def _teams(names: Iterable[str]) -> tuple[str, ...]:
    fields = tuple(names)
    return tuple(f"{side}_{name}" for side in SIDES for name in fields)


SCORING_FEATURES = ("league_points",) + _teams(
    f"{name}_{split}" for name in SCORE_NAMES[:2] for split in ("season", "venue")
)
STRENGTH_FEATURES = ("elo_diff",) + _teams((
    "elo", "sos_elo", "win_pct_season", "point_margin_season", "win_pct_venue", "point_margin_venue",
))
FORM_FEATURES = _teams((
    "win_pct_last_5", "points_for_last_5", "points_against_last_5", "point_margin_last_5",
    *(f"rolling_{window}_{name}" for window in FORM_WINDOWS for name in SCORE_NAMES),
    *(f"ewma_{name}" for name in SCORE_NAMES),
))
PACE_FEATURES = ("league_pace_48", "league_off_rating") + _teams(
    f"{name}_{split}" for name in PACE_NAMES for split in ("season", "recent")
)
FOUR_FACTORS_FEATURES = _teams(f"{name}_{split}" for name in FACTOR_NAMES for split in ("season", "recent"))
ADVANCED_FEATURES = PACE_FEATURES + FOUR_FACTORS_FEATURES + ("advanced_ready",) + _teams((
    "advanced_games", "advanced_gap",
))
CONTEXT_FEATURES = ("neutral_site",) + _teams(("games_played", "days_since_last_game", "back_to_back"))
V40_FEATURES = SCORING_FEATURES + STRENGTH_FEATURES + FORM_FEATURES + ADVANCED_FEATURES + CONTEXT_FEATURES


type StatValues = tuple[int | float | None, ...]
type Pregame = dict[str, int | float | None]


class _Averages:
    def __init__(self, width: int) -> None:
        self.sums = [0.0] * width
        self.counts = [0] * width

    def record(self, values: StatValues) -> None:
        for index, value in enumerate(values):
            if value is not None:
                self.sums[index] += value
                self.counts[index] += 1

    def values(self, prior: "_Averages", weight: int) -> StatValues:
        result = []
        for current_sum, current_count, prior_sum, prior_count in zip(
            self.sums, self.counts, prior.sums, prior.counts, strict=True,
        ):
            count = min(weight, prior_count)
            adjusted = current_sum + (count * prior_sum / prior_count if count else 0)
            sample = current_count + count
            result.append(adjusted / sample if sample else None)
        return tuple(result)


def _fields(side: str, names: tuple[str, ...], values: StatValues, prefix: str = "", suffix: str = "") -> Pregame:
    return {f"{side}_{prefix}{name}{suffix}": value for name, value in zip(names, values, strict=True)}


def _sample_averages(samples: Sequence[StatValues], empty: StatValues) -> StatValues:
    if not samples:
        return empty
    result = []
    for column in zip(*samples, strict=True):
        values = [value for value in column if value is not None]
        result.append(fmean(values) if values else None)
    return tuple(result)


def _advanced_values(pair: TeamGamePair, side: str) -> StatValues:
    own, opponent = (pair.home, pair.away) if side == "home" else (pair.away, pair.home)
    own_possessions = own.estimated_possessions
    opponent_possessions = opponent.estimated_possessions
    attack = 100 * own.points / own_possessions
    defense = 100 * opponent.points / opponent_possessions
    rebound_chances = own.oreb + opponent.dreb
    return (
        pair.pace_48, attack, defense, attack - defense,
        (own.fgm + 0.5 * own.fg3m) / own.fga, own.total_turnovers / own_possessions,
        own.oreb / rebound_chances if rebound_chances else None, own.fta / own.fga,
    )


@dataclass(slots=True)
class _TeamState:
    season: _Averages = field(default_factory=lambda: _Averages(len(SCORE_NAMES)))
    venue: dict[str, _Averages] = field(default_factory=lambda: {side: _Averages(len(SCORE_NAMES)) for side in SIDES})
    opponent: _Averages = field(default_factory=lambda: _Averages(1))
    box: _Averages = field(default_factory=lambda: _Averages(len(ADVANCED_NAMES)))
    recent: deque[StatValues] = field(default_factory=lambda: deque(maxlen=max(FORM_WINDOWS)))
    recent_box: deque[StatValues | None] = field(default_factory=lambda: deque(maxlen=ADVANCED_WINDOW))
    ewma: StatValues | None = None
    advanced_gap: int = 0

    def record(
        self, points: int, opponent_points: int, side: str, neutral: bool, opponent_elo: float,
        pair: TeamGamePair | None,
    ) -> StatValues | None:
        vector = (points, opponent_points, int(points > opponent_points), points - opponent_points)
        self.season.record(vector)
        if not neutral:
            self.venue[side].record(vector)
        self.opponent.record((opponent_elo,))
        self.recent.append(vector)
        alpha = 2 / (FORM_EWMA_SPAN + 1)
        self.ewma = vector if self.ewma is None else tuple(
            alpha * new + (1 - alpha) * old for new, old in zip(vector, self.ewma, strict=True)
        )
        advanced = _advanced_values(pair, side) if pair is not None else None
        self.recent_box.append(advanced)
        if advanced is None:
            self.advanced_gap += 1
        else:
            self.box.record(advanced)
            self.advanced_gap = 0
        return advanced

    def features(self, side: str, prior: "_TeamState") -> Pregame:
        box_season = self.box.values(prior.box, SEASON_PRIOR_GAMES)
        box_recent = _sample_averages([values for values in self.recent_box if values is not None], box_season)
        support = self.box.counts[0] + min(SEASON_PRIOR_GAMES, prior.box.counts[0])
        values = {
            **_fields(side, SCORE_NAMES, self.season.values(prior.season, SEASON_PRIOR_GAMES), suffix="_season"),
            **_fields(side, SCORE_NAMES, self.venue[side].values(prior.venue[side], VENUE_PRIOR_GAMES), suffix="_venue"),
            **_fields(side, ADVANCED_NAMES, box_season, suffix="_season"),
            **_fields(side, ADVANCED_NAMES, box_recent, suffix="_recent"),
            **_fields(side, SCORE_NAMES, self.ewma or (None,) * len(SCORE_NAMES), prefix="ewma_"),
            f"{side}_sos_elo": self.opponent.values(prior.opponent, SEASON_PRIOR_GAMES)[0],
            f"{side}_advanced_games": support,
            f"{side}_advanced_gap": self.advanced_gap if support else None,
        }
        history = list(self.recent)
        for window in FORM_WINDOWS:
            means = _sample_averages(history[-window:], (None,) * len(SCORE_NAMES))
            values.update(_fields(side, SCORE_NAMES, means, prefix=f"rolling_{window}_"))
        return values


@dataclass(slots=True)
class _SeasonState:
    teams: dict[str, _TeamState] = field(default_factory=dict)
    league: _Averages = field(default_factory=lambda: _Averages(3))
    empty_team: _TeamState = field(default_factory=_TeamState)

    def __getitem__(self, team: str) -> _TeamState:
        return self.teams.get(team, self.empty_team)

    def team(self, team: str) -> _TeamState:
        if team not in self.teams:
            self.teams[team] = _TeamState()
        return self.teams[team]


class _FeatureHistory:
    def __init__(self, advanced: Mapping[str, TeamGamePair]) -> None:
        self.advanced = advanced
        self.current_year: int | None = None
        self.current = _SeasonState()
        self.previous = _SeasonState()
        self.empty = _SeasonState()

    def snapshot[Matchup: (Game, Fixture)](self, row: FeatureRow[Matchup]) -> FeatureRow[Matchup]:
        game = row.game
        year = game.season_end_year
        if self.current_year == year:
            season, prior = self.current, self.previous
        elif self.current_year == year - 1:
            season, prior = self.empty, self.current
        else:
            season, prior = self.empty, self.empty
        league_points, league_pace, league_offense = season.league.values(prior.league, LEAGUE_PRIOR_GAMES)
        values = {
            **row.features,
            **season[game.home_team_id].features("home", prior[game.home_team_id]),
            **season[game.away_team_id].features("away", prior[game.away_team_id]),
            "league_points": league_points, "league_pace_48": league_pace, "league_off_rating": league_offense,
        }
        values["advanced_ready"] = int(all(
            values[f"{side}_advanced_games"] >= ADVANCED_MIN_GAMES
            and values[f"{side}_advanced_gap"] <= ADVANCED_MAX_GAP for side in SIDES
        ))
        return FeatureRow(game, values, row.elo_home_win_probability)

    def replay_day(self, rows: list[FeatureRow[Game]]) -> None:
        year = rows[0].game.season_end_year
        if self.current_year != year:
            self.previous = self.current if self.current_year == year - 1 else self.empty
            self.current = _SeasonState()
            self.current_year = year
        for row in rows:
            game = row.game
            pair = self.advanced.get(game.game_id)
            if pair is not None and (not pair.matches(game) or pair.possessions is None):
                pair = None
            home = self.current.team(game.home_team_id).record(
                game.home_score, game.away_score, "home", game.neutral_site, row.features["away_elo"], pair,
            )
            away = self.current.team(game.away_team_id).record(
                game.away_score, game.home_score, "away", game.neutral_site, row.features["home_elo"], pair,
            )
            league_pace = pair.pace_48 if pair else None
            league_offense = fmean((home[1], away[1])) if pair else None
            self.current.league.record(((game.home_score + game.away_score) / 2, league_pace, league_offense))


def build_matrix(
    games: Iterable[Game], advanced: Mapping[str, TeamGamePair] | None = None, config: EloConfig = EloConfig(),
    *, rating_multiplier: RatingMultiplier | None = None,
) -> list[FeatureRow[Game]]:
    """Generate every slate's feature rows before processing any result from that date."""
    base = build_features(games, config, rating_multiplier=rating_multiplier)
    state = _FeatureHistory(advanced or {})
    result = []
    for _, rows in groupby(base, key=lambda row: row.game.game_date):
        slate = list(rows)
        result.extend(state.snapshot(row) for row in slate)
        state.replay_day(slate)
    return result


def build_fixture_rows(
    history: Iterable[Game], fixtures: Iterable[Fixture], advanced: Mapping[str, TeamGamePair] | None = None,
    config: EloConfig = EloConfig(), *, rating_multiplier: RatingMultiplier | None = None,
) -> list[FeatureRow[Fixture]]:
    """Use the same state and definitions for known fixtures with strictly earlier finals."""
    fixtures = list(fixtures)
    if not fixtures:
        return []
    last_fixture = max(fixture.game_date for fixture in fixtures)
    games = [game for game in history if game.game_date < last_fixture]
    base = build_fixture_features(games, fixtures, config, rating_multiplier=rating_multiplier)
    results = build_features(games, config, rating_multiplier=rating_multiplier)
    result_days = groupby(results, key=lambda row: row.game.game_date)
    pending = next(result_days, None)
    state = _FeatureHistory(advanced or {})
    forecast = []
    for day, slate in groupby(base, key=lambda row: row.game.game_date):
        while pending is not None and pending[0] < day:
            state.replay_day(list(pending[1]))
            pending = next(result_days, None)
        forecast.extend(state.snapshot(row) for row in slate)
    return forecast
