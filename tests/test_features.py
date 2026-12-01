import unittest
from dataclasses import replace
from datetime import date

from nba_win_estimator.data import Game
from nba_win_estimator.features import FEATURE_NAMES, EloConfig, build_features


def game(
    identifier: str,
    day: int,
    home: str = "BOS",
    away: str = "PHI",
    home_score: int = 105,
    away_score: int = 90,
    neutral: bool = False,
) -> Game:
    return Game(identifier, 2019, date(2018, 10, day), home, away, home_score, away_score, neutral)


class FeatureTests(unittest.TestCase):
    def test_same_day_results_cannot_change_any_same_day_inputs(self):
        first = game("a", 16)
        same_day = game("b", 16, away="NYK")
        next_day = game("c", 17)
        original = build_features([next_day, same_day, first])
        perturbed = build_features([next_day, same_day, replace(first, home_score=89)])
        self.assertEqual([row.game.game_id for row in original], ["a", "b", "c"])
        for before, after in zip(original[:2], perturbed[:2], strict=True):
            self.assertEqual(before.features, after.features)
            self.assertEqual(before.elo_home_win_probability, after.elo_home_win_probability)
        self.assertNotEqual(original[2].features, perturbed[2].features)
        self.assertNotEqual(original[2].elo_home_win_probability, perturbed[2].elo_home_win_probability)
        self.assertEqual(original[2].features["home_games_played"], 2)
        self.assertEqual(original[2].features["home_back_to_back"], 1)

    def test_initial_state_home_advantage_and_season_carryover(self):
        first = game("a", 16, neutral=True)
        neutral = build_features([first])[0]
        self.assertEqual(neutral.elo_home_win_probability, 0.5)
        self.assertEqual(tuple(neutral.features), FEATURE_NAMES)
        self.assertEqual(neutral.features["neutral_site"], 1)
        self.assertEqual(neutral.features["home_games_played"], 0)
        self.assertIsNone(neutral.features["home_win_pct_last_5"])
        self.assertIsNone(neutral.features["home_days_since_last_game"])
        next_season = replace(game("b", 17), season_end_year=2020, game_date=date(2019, 10, 22))
        end = build_features([first, next_season], EloConfig(season_carryover=0.5))[1]
        self.assertEqual(end.features["home_elo"], 1505)
        self.assertEqual(end.features["away_elo"], 1495)
        self.assertEqual(end.features["home_games_played"], 0)
        self.assertIsNone(end.features["home_point_margin_last_5"])
        self.assertGreater(end.elo_home_win_probability, 0.5)

    def test_rolling_points_include_only_five_previous_games(self):
        games = [game(str(day), day, home_score=100 + day) for day in range(16, 23)]
        latest = build_features(games)[-1].features
        self.assertEqual(latest["home_points_for_last_5"], 119)
        self.assertEqual(latest["home_points_against_last_5"], 90)
        self.assertEqual(latest["home_point_margin_last_5"], 29)
        self.assertEqual(latest["away_point_margin_last_5"], -29)
        self.assertEqual(latest["home_win_pct_last_5"], 1)
        self.assertEqual(latest["away_win_pct_last_5"], 0)
        self.assertEqual(latest["home_games_played"], 6)
        self.assertEqual(latest["home_days_since_last_game"], 1)

    def test_duplicate_game_ids_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "unique"):
            build_features([game("same", 16), game("same", 17)])
