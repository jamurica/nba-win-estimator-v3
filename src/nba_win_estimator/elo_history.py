"""Export an auditable day-by-day view of the existing Elo replay."""

import hashlib
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from itertools import groupby

from .data import Game
from .features import EloConfig, _ordered, _PregameState, _slate_season
from .forecast_ledger import canonical_json, fingerprint
from .teams import TEAM_IDS

ELO_DAILY_COLUMNS = (
    "game_date", "team_id", "season_end_year", "elo_before", "elo_after", "elo_change",
    "games_on_date", "games_played_before", "games_played_after", "win_pct_last_5_after",
    "points_for_last_5_after", "points_against_last_5_after", "point_margin_last_5_after",
    "season_reset_change", "as_of_utc", "data_sha256", "source_version", "elo_config_sha256",
)
ELO_GAME_COLUMNS = (
    "fixture_id", "game_date", "season_end_year", "home_team_id", "away_team_id",
    "elo_home_before", "elo_away_before", "elo_home_after_day", "elo_away_after_day",
    "elo_home_change", "elo_away_change", "p_elo", "result_source", "result_id",
    "snapshot_sha256", "as_of_utc", "data_sha256", "source_version", "elo_config_sha256",
)

_DAY = timedelta(days=1)


@dataclass(frozen=True, slots=True)
class EloHistory:
    daily: list[dict]
    games: list[dict]
    metadata: dict


def _result_provenance(game: Game, sources: Mapping) -> dict:
    row = sources.get(game.game_id, {})
    return {
        "result_source": row.get("result_source", "balldontlie" if game.game_id.startswith("bdl:") else "irw"),
        "result_id": row.get("result_id"),
        "snapshot_sha256": row.get("snapshot_sha256"),
    }


def _data_digest(games: Iterable[Game], sources: Mapping) -> str:
    digest = hashlib.sha256()
    for game in games:
        digest.update((canonical_json({
            **asdict(game),
            "game_date": game.game_date.isoformat(),
            **_result_provenance(game, sources),
        }) + "\n").encode())
    return digest.hexdigest()


def build_elo_history(
    games: Iterable[Game],
    config: EloConfig = EloConfig(),
    *,
    through: date | None = None,
    provenance: Mapping | None = None,
    season_openings: Mapping[date, int] | None = None,
) -> EloHistory:
    """Replay finals once and export each team's state before and after each Eastern day.

    The per-game change is that game's contribution to the simultaneous close.
    Season carryover is applied at the opening slate before its games are scored.
    """
    ordered = _ordered(games)
    if through is not None:
        ordered = [game for game in ordered if game.game_date <= through]
    elif ordered:
        through = ordered[-1].game_date
    details = provenance or {}
    sources = details.get("result_sources", {})
    config_values = asdict(config)
    common = {
        "as_of_utc": details.get("as_of_utc"),
        "source_version": details.get("source_version"),
        "data_sha256": _data_digest(ordered, sources),
        "elo_config_sha256": fingerprint(config_values),
    }
    metadata = {**common, "elo_config": config_values, "team_count": len(TEAM_IDS)}
    if through is None:
        return EloHistory([], [], metadata)
    if any(not {game.home_team_id, game.away_team_id} <= TEAM_IDS for game in ordered):
        raise ValueError("Elo history requires canonical NBA team identifiers")
    teams = sorted(TEAM_IDS)
    groups = groupby(ordered, key=lambda game: game.game_date)
    slate = next(groups, None)
    first = ordered[0].game_date if ordered else through
    openings = season_openings or {}
    day = first
    state = _PregameState(config)
    daily, by_game = [], []
    while day <= through:
        prior_ratings = {team: state.ratings.get(team, config.initial_rating) for team in teams}
        day_games = []
        if day in openings:
            state.enter_season(openings[day])
        if slate is not None and slate[0] == day:
            day_games = list(slate[1])
            state.enter_season(_slate_season(day_games))
            slate = next(groups, None)
        opening = {team: state.ratings.get(team, config.initial_rating) for team in teams}
        opening_counts = {
            team: state.history.get(team, state.empty_history).games_played for team in teams
        }
        counts = Counter(team for game in day_games for team in (game.home_team_id, game.away_team_id))
        pregame = [state.snapshot(game) for game in day_games]
        deltas: dict[str, float] = {}
        state.apply_results(
            ((row.game, row.elo_home_win_probability) for row in pregame), game_deltas=deltas,
        )
        stamp = {"game_date": day.isoformat(), "season_end_year": state.season, **common}
        for row in pregame:
            game = row.game
            home, away = game.home_team_id, game.away_team_id
            by_game.append({
                **stamp,
                "fixture_id": game.game_id,
                "home_team_id": home,
                "away_team_id": away,
                "elo_home_before": row.features["home_elo"],
                "elo_away_before": row.features["away_elo"],
                "elo_home_after_day": state.ratings[home],
                "elo_away_after_day": state.ratings[away],
                "elo_home_change": deltas[game.game_id],
                "elo_away_change": -deltas[game.game_id],
                "p_elo": row.elo_home_win_probability,
                **_result_provenance(game, sources),
            })
        for team in teams:
            after = state.ratings.get(team, config.initial_rating)
            history = state.history.get(team, state.empty_history)
            form = history.features("team", day, after)
            daily.append({
                **stamp,
                "team_id": team,
                "elo_before": opening[team],
                "elo_after": after,
                "elo_change": after - opening[team],
                "games_on_date": counts[team],
                "games_played_before": opening_counts[team],
                "games_played_after": history.games_played,
                "win_pct_last_5_after": form["team_win_pct_last_5"],
                "points_for_last_5_after": form["team_points_for_last_5"],
                "points_against_last_5_after": form["team_points_against_last_5"],
                "point_margin_last_5_after": form["team_point_margin_last_5"],
                "season_reset_change": opening[team] - prior_ratings[team],
            })
        day += _DAY
    return EloHistory(
        daily, by_game,
        {**metadata, "first_league_date": first.isoformat(), "last_league_date": through.isoformat()},
    )
