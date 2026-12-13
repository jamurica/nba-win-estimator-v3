"""Date-grouped first-quarter state: Q1 points for and against, venue splits and Q1 shares of game points.

Every value for NBA date D comes from labelled games on earlier dates. Team values shrink toward the league
value with a fixed number of pseudo-games. League values blend the current season with the previous season,
which enters with at most ``LEAGUE_PRIOR_TEAM_GAMES`` pseudo-observations.
"""

from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from itertools import groupby

from .data import Game
from .features import FeatureRow
from .q1_absence import Absence, absence_features
from .q1_data import Q1Label

SIDES = ("home", "away")
Q1_SEASON_PRIOR = 8
Q1_VENUE_PRIOR = 5
Q1_ROLLING_PRIOR = 5
Q1_ROLLING_WINDOW = 10
Q1_SHARE_PRIOR = 20
SHARE_PRIOR_GRID = (10, 20, 40)
LEAGUE_PRIOR_TEAM_GAMES = 100
SHRINKAGE = {
    "season_q1_points_pseudo_games": Q1_SEASON_PRIOR, "venue_q1_points_pseudo_games": Q1_VENUE_PRIOR,
    "rolling_q1_points_pseudo_games": Q1_ROLLING_PRIOR, "rolling_window_games": Q1_ROLLING_WINDOW,
    "q1_share_pseudo_games_feature": Q1_SHARE_PRIOR, "q1_share_pseudo_games_grid_b1": list(SHARE_PRIOR_GRID),
    "league_prior_team_games_from_previous_season": LEAGUE_PRIOR_TEAM_GAMES,
}
TEAM_Q1_TERMS = (
    "q1_for_season", "q1_against_season", "q1_for_venue", "q1_against_venue", "q1_for_rolling",
    "q1_against_rolling", "q1_share_for", "q1_share_against",
)
LEAGUE_Q1_TERMS = ("league_q1_points", "league_q1_home", "league_q1_away", "league_q1_share")
RAW_TERMS = ("q1_games", "q1_sum_for", "q1_sum_against", "pts_sum_for", "pts_sum_against")


def shrink(total: float, count: int, prior: float, target: float | None) -> float | None:
    """Mean of ``count`` observations plus ``prior`` pseudo-observations at ``target``."""
    if target is None:
        return total / count if count else None
    return (total + prior * target) / (count + prior)


def share(q1: float, points: float, prior: float, league_share: float | None, league_points: float | None) -> float | None:
    """Ratio of sums with ``prior`` pseudo-games scoring ``league_points`` at the league Q1 share."""
    if league_share is None or league_points is None:
        return q1 / points if points else None
    return (q1 + prior * league_share * league_points) / (points + prior * league_points)


@dataclass(slots=True)
class _Sums:
    q1_for: float = 0.0
    q1_against: float = 0.0
    pts_for: float = 0.0
    pts_against: float = 0.0
    games: int = 0

    def add(self, q1_for: int, q1_against: int, pts_for: int, pts_against: int) -> None:
        self.q1_for += q1_for
        self.q1_against += q1_against
        self.pts_for += pts_for
        self.pts_against += pts_against
        self.games += 1


@dataclass(slots=True)
class _Team:
    season: _Sums = field(default_factory=_Sums)
    venue: dict[str, _Sums] = field(default_factory=lambda: {side: _Sums() for side in SIDES})
    recent: deque[tuple[int, int]] = field(default_factory=lambda: deque(maxlen=Q1_ROLLING_WINDOW))


@dataclass(slots=True)
class _League:
    q1: float = 0.0
    points: float = 0.0
    team_games: int = 0
    side_q1: dict[str, float] = field(default_factory=lambda: dict.fromkeys(SIDES, 0.0))
    side_games: dict[str, int] = field(default_factory=lambda: dict.fromkeys(SIDES, 0))

    def values(self, prior: "_League") -> dict[str, float | None]:
        def blend(total, count, prior_total, prior_count):
            weight = min(LEAGUE_PRIOR_TEAM_GAMES, prior_count)
            adjusted = total + (weight * prior_total / prior_count if weight else 0)
            sample = count + weight
            return adjusted / sample if sample else None

        q1 = blend(self.q1, self.team_games, prior.q1, prior.team_games)
        points = blend(self.points, self.team_games, prior.points, prior.team_games)
        result = {
            "league_q1_points": q1, "league_points_per_team": points,
            "league_q1_share": q1 / points if q1 is not None and points else None,
        }
        for side in SIDES:
            result[f"league_q1_{side}"] = blend(self.side_q1[side], self.side_games[side],
                                                prior.side_q1[side], prior.side_games[side])
        return result


@dataclass(slots=True)
class _Season:
    teams: dict[str, _Team] = field(default_factory=dict)
    league: _League = field(default_factory=_League)

    def team(self, team: str) -> _Team:
        if team not in self.teams:
            self.teams[team] = _Team()
        return self.teams[team]


class Q1History:
    """Replay labelled games by NBA date and expose pregame Q1 values for any later matchup."""

    def __init__(self) -> None:
        self.year: int | None = None
        self.current = _Season()
        self.previous = _Season()

    def _seasons(self, year: int) -> tuple[_Season, _Season]:
        if self.year == year:
            return self.current, self.previous
        if self.year == year - 1:
            return _Season(), self.current
        return _Season(), _Season()

    def snapshot(self, game: Game) -> dict[str, float | int | None]:
        season, prior = self._seasons(game.season_end_year)
        league = season.league.values(prior.league)
        values: dict[str, float | int | None] = dict(league)
        for side, opposite in (SIDES, SIDES[::-1]):
            team = season.teams.get(getattr(game, f"{side}_team_id"), _Team())
            total = team.season
            venue = team.venue[side]
            recent_for = sum(item[0] for item in team.recent)
            recent_against = sum(item[1] for item in team.recent)
            base = league["league_q1_points"]
            values.update({
                f"{side}_q1_for_season": shrink(total.q1_for, total.games, Q1_SEASON_PRIOR, base),
                f"{side}_q1_against_season": shrink(total.q1_against, total.games, Q1_SEASON_PRIOR, base),
                f"{side}_q1_for_venue": shrink(venue.q1_for, venue.games, Q1_VENUE_PRIOR, league[f"league_q1_{side}"]),
                f"{side}_q1_against_venue": shrink(venue.q1_against, venue.games, Q1_VENUE_PRIOR,
                                                   league[f"league_q1_{opposite}"]),
                f"{side}_q1_for_rolling": shrink(recent_for, len(team.recent), Q1_ROLLING_PRIOR, base),
                f"{side}_q1_against_rolling": shrink(recent_against, len(team.recent), Q1_ROLLING_PRIOR, base),
                f"{side}_q1_share_for": share(total.q1_for, total.pts_for, Q1_SHARE_PRIOR,
                                              league["league_q1_share"], league["league_points_per_team"]),
                f"{side}_q1_share_against": share(total.q1_against, total.pts_against, Q1_SHARE_PRIOR,
                                                  league["league_q1_share"], league["league_points_per_team"]),
                f"{side}_q1_games": total.games, f"{side}_q1_sum_for": total.q1_for,
                f"{side}_q1_sum_against": total.q1_against, f"{side}_pts_sum_for": total.pts_for,
                f"{side}_pts_sum_against": total.pts_against,
            })
        return values

    def replay_day(self, games: Sequence[Game], labels: Mapping[str, Q1Label]) -> None:
        if not games:
            return
        year = games[0].season_end_year
        if any(game.season_end_year != year for game in games):
            raise ValueError(f"Games on {games[0].game_date} belong to multiple seasons")
        if self.year != year:
            self.previous = self.current if self.year == year - 1 else _Season()
            self.current = _Season()
            self.year = year
        for game in games:
            label = labels.get(game.game_id)
            if label is None:
                continue
            league = self.current.league
            for side, q1_for, q1_against, pts_for, pts_against in (
                ("home", label.home_q1, label.away_q1, game.home_score, game.away_score),
                ("away", label.away_q1, label.home_q1, game.away_score, game.home_score),
            ):
                team = self.current.team(getattr(game, f"{side}_team_id"))
                team.season.add(q1_for, q1_against, pts_for, pts_against)
                team.recent.append((q1_for, q1_against))
                league.q1 += q1_for
                league.points += pts_for
                league.team_games += 1
                if not game.neutral_site:
                    team.venue[side].add(q1_for, q1_against, pts_for, pts_against)
                    league.side_q1[side] += q1_for
                    league.side_games[side] += 1


def build_q1_rows(
    rows: Sequence[FeatureRow], labels: Mapping[str, Q1Label],
    absences: Mapping[tuple[str, str], Absence] | None = None,
) -> list[FeatureRow]:
    """Add Q1 state (and, when given, missing-core flags) to date-ordered v4.0 feature rows."""
    dates = [row.game.game_date for row in rows]
    if dates != sorted(dates):
        raise ValueError("Q1 features require rows ordered by NBA date")
    state = Q1History()
    result = []
    for _, group in groupby(rows, key=lambda row: row.game.game_date):
        slate = list(group)
        for row in slate:
            values = {**row.features, **state.snapshot(row.game)}
            if absences is not None:
                values.update(absence_features(absences, row.game.game_id))
            result.append(FeatureRow(row.game, values, row.elo_home_win_probability))
        state.replay_day([row.game for row in slate], labels)
    return result
