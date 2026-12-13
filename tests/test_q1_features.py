from datetime import date, timedelta

import pytest

from nba_win_estimator.data import Game
from nba_win_estimator.features import FeatureRow
from nba_win_estimator.q1_data import Q1Label
from nba_win_estimator.q1_features import (
    LEAGUE_PRIOR_TEAM_GAMES,
    Q1_SEASON_PRIOR,
    Q1_SHARE_PRIOR,
    Q1History,
    build_q1_rows,
    share,
    shrink,
)

DAY = date(2025, 11, 1)


def _game(game_id, day, home="BOS", away="NYK", scores=(110, 100), *, season=2026, neutral=False):
    return Game(game_id, season, day, home, away, *scores, neutral_site=neutral)


def _label(game, home_q1, away_q1):
    return Q1Label(game.game_id, home_q1, away_q1, (home_q1,), (away_q1,), "1", "schedule_identity", "0" * 64)


def _rows(games):
    return [FeatureRow(game, {"marker": index}, 0.5) for index, game in enumerate(games)]


def test_shrinkage_adds_league_pseudo_games():
    assert shrink(60.0, 2, 8, 28.0) == pytest.approx((60 + 8 * 28) / 10)
    assert shrink(60.0, 2, 8, None) == 30.0
    assert shrink(0.0, 0, 8, None) is None
    assert share(30.0, 100.0, 20, 0.25, 110.0) == pytest.approx((30 + 20 * 0.25 * 110) / (100 + 20 * 110))
    assert share(30.0, 100.0, 20, None, None) == pytest.approx(0.3)


def test_results_on_the_same_date_are_hidden_until_the_next_date():
    first = _game("a", DAY)
    same_day = _game("b", DAY, home="MIA", away="BOS")
    later = _game("c", DAY + timedelta(days=1))
    labels = {game.game_id: _label(game, 30, 20) for game in (first, same_day, later)}
    rows = build_q1_rows(_rows([first, same_day, later]), labels)
    assert rows[0].features["home_q1_games"] == 0 and rows[1].features["away_q1_games"] == 0
    assert rows[0].features["league_q1_points"] is None and rows[0].features["marker"] == 0
    assert rows[2].features["home_q1_games"] == 2 and rows[2].features["away_q1_games"] == 1
    assert rows[2].features["league_q1_points"] == pytest.approx(25.0)
    with pytest.raises(ValueError, match="ordered by NBA date"):
        build_q1_rows(_rows([later, first]), labels)


def test_team_values_shrink_toward_league_and_venue_excludes_neutral_games():
    state = Q1History()
    home = _game("a", DAY, scores=(120, 100))
    neutral = _game("b", DAY + timedelta(days=1), home="BOS", away="MIA", scores=(100, 90), neutral=True)
    state.replay_day([home], {"a": _label(home, 34, 22)})
    state.replay_day([neutral], {"b": _label(neutral, 26, 30)})
    values = state.snapshot(_game("next", DAY + timedelta(days=3)))
    league = (34 + 22 + 26 + 30) / 4
    assert values["league_q1_points"] == pytest.approx(league)
    assert values["league_q1_home"] == pytest.approx(34.0) and values["league_q1_away"] == pytest.approx(22.0)
    assert values["home_q1_for_season"] == pytest.approx((60 + Q1_SEASON_PRIOR * league) / (2 + Q1_SEASON_PRIOR))
    assert values["home_q1_for_venue"] == pytest.approx((34 + 5 * 34.0) / 6)
    league_share = (34 + 22 + 26 + 30) / (120 + 100 + 100 + 90)
    expected = share(60.0, 220.0, Q1_SHARE_PRIOR, league_share, 410 / 4)
    assert values["league_q1_share"] == pytest.approx(league_share)
    assert values["home_q1_share_for"] == pytest.approx(expected)
    assert (values["home_q1_sum_for"], values["home_pts_sum_for"]) == (60.0, 220.0)


def test_unlabelled_games_leave_q1_state_unchanged_and_seasons_restart():
    state = Q1History()
    game = _game("a", DAY)
    state.replay_day([game], {})
    assert state.snapshot(_game("b", DAY + timedelta(days=1)))["home_q1_games"] == 0
    state.replay_day([game], {"a": _label(game, 30, 20)})
    following = state.snapshot(_game("c", date(2026, 10, 25), season=2027))
    assert following["home_q1_games"] == 0
    prior_games = min(LEAGUE_PRIOR_TEAM_GAMES, 2)
    assert prior_games == 2 and following["league_q1_points"] == pytest.approx(25.0)
    assert state.snapshot(_game("d", date(2027, 10, 25), season=2028))["league_q1_points"] is None
