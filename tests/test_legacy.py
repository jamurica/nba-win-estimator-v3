import math
import unittest

from nba_win_estimator.legacy import (
    AtsRecord,
    CalcYInputs,
    EfficiencyLeague,
    EfficiencyTeam,
    PpgTeam,
    PpgWeights,
    StrengthTeam,
    StrengthWeights,
    ats_lookup_corrected,
    ats_lookup_original,
    calc_y_corrected,
    calc_y_original,
    engine_a_original,
    engine_b_corrected,
    engine_b_original,
    engine_c_original,
)


class TestEngineA(unittest.TestCase):
    def test_power_rating_and_opponent_buckets_with_configured_prior(self):
        home = StrengthTeam(30, 20, 4, 5, {(17, 22): 0.6, (1, 5): 0.99})
        away = StrengthTeam(20, 30, 18, -5, {(1, 5): 0.3, (17, 22): 0.01})
        result = engine_a_original(home, away, 100, StrengthWeights(10, 0.5))

        self.assertAlmostEqual(result.home_strength, 0.5840990075722705)
        self.assertAlmostEqual(result.away_strength, 0.2498683271807982)
        self.assertAlmostEqual(result.home_win_probability, 0.7003859542594887)
        self.assertAlmostEqual(result.home_win_probability + result.away_win_probability, 1)
        self.assertAlmostEqual(result.home_adjusted_decimal_odds, 1.3785764586810223)
        self.assertAlmostEqual(result.away_adjusted_decimal_odds, 3.0805814262250872)

    def test_zero_rate_and_absent_opponent_bucket(self):
        away = StrengthTeam(1, 0, 6, 0.0, {(1, 5): 1.0})
        zero = StrengthTeam(1, 0, 5, 0.0, {(6, 10): 0.0})
        missing = StrengthTeam(1, 0, 5, 0.0, {(1, 5): 1.0})

        self.assertEqual(engine_a_original(zero, away, 100).home_win_probability, 0.0)
        self.assertEqual(engine_a_original(zero, away, 100).home_adjusted_decimal_odds, 40.0)
        self.assertIsNone(engine_a_original(missing, away, 100))

    def test_invalid_league_ppg_and_undefined_strength_normalization(self):
        home = StrengthTeam(0, 2, 1, 0.0, {(1, 5): 0.5})
        away = StrengthTeam(0, 3, 2, 0.0, {(1, 5): 0.5})
        self.assertIsNone(engine_a_original(home, away, 100))
        with self.assertRaises(ValueError):
            engine_a_original(home, away, 0)


class TestEngineB(unittest.TestCase):
    def setUp(self):
        self.home = EfficiencyTeam(98, 1.16, 1.04)
        self.away = EfficiencyTeam(106, 1.08, 1.18)
        self.league = EfficiencyLeague(1.12, 1.10, 1.10, 1.14)
        self.margins = (-12, -4, None, 4, 12)

    def test_original_and_corrected_controls(self):
        original = engine_b_original(self.home, self.away, self.league, self.margins)
        corrected = engine_b_corrected(self.home, self.away, self.league, self.margins)

        self.assertAlmostEqual(original.points.home, 122.47157894736843)
        self.assertAlmostEqual(original.points.away, 104.15127272727273)
        self.assertAlmostEqual(original.points.total, 226.62285167464114)
        self.assertEqual(corrected.points, original.points)
        self.assertAlmostEqual(original.away_minus_home, -18.320306220095702)
        self.assertEqual(corrected.home_minus_away, -original.away_minus_home)
        self.assertEqual(original.absolute_margin_sigma, 4.0)
        self.assertAlmostEqual(corrected.signed_margin_sigma, math.sqrt(80))
        self.assertAlmostEqual(original.favorite_win_probability, 0.9999976759711751)
        self.assertAlmostEqual(original.favorite_decimal_odds, 1.000002324034226)
        self.assertAlmostEqual(corrected.home_win_probability, 0.9797333471877077)
        self.assertEqual(corrected.away_win_probability, 1 - corrected.home_win_probability)

    def test_swapping_teams_and_league_splits_reverses_the_prediction(self):
        reverse_league = EfficiencyLeague(1.10, 1.12, 1.14, 1.10)
        result = engine_b_corrected(self.away, self.home, reverse_league, self.margins)

        self.assertAlmostEqual(result.home_minus_away, -18.320306220095702)
        self.assertAlmostEqual(result.home_win_probability, 0.02026665281229234)
        self.assertAlmostEqual(result.away_win_probability, 0.9797333471877077)

    def test_tied_prediction_and_zero_observed_margin(self):
        team = EfficiencyTeam(100, 1.1, 1.1)
        league = EfficiencyLeague(1.1, 1.1, 1.1, 1.1)
        result = engine_b_corrected(team, team, league, (-10, 0, 10))

        self.assertEqual(result.home_minus_away, 0)
        self.assertAlmostEqual(result.signed_margin_sigma, math.sqrt(200 / 3))
        self.assertEqual(result.home_win_probability, 0.5)
        self.assertEqual(result.away_win_probability, 0.5)

    def test_missing_and_zero_sigma_are_distinct(self):
        no_history = engine_b_original(self.home, self.away, self.league)
        zero_sigma = engine_b_corrected(self.home, self.away, self.league, (0, 0))

        self.assertIsNone(no_history.absolute_margin_sigma)
        self.assertIsNone(no_history.favorite_win_probability)
        self.assertIsNone(no_history.favorite_decimal_odds)
        self.assertEqual(zero_sigma.signed_margin_sigma, 0)
        self.assertIsNone(zero_sigma.home_win_probability)
        self.assertIsNone(zero_sigma.away_win_probability)
        self.assertIsNone(engine_b_corrected(EfficiencyTeam(98, None, 1.04), self.away, self.league))
        with self.assertRaises(ValueError):
            engine_b_corrected(self.home, self.away, self.league, (float("inf"),))


class TestEngineC(unittest.TestCase):
    def test_opponent_defense_and_double_exponents(self):
        home = PpgTeam(115, 120, 104, 99)
        away = PpgTeam(106, 103, 112, 118)
        result = engine_c_original(home, away, 100)
        first_powers = engine_c_original(home, away, 100, PpgWeights(1, 1, 1, 1))
        season_only = engine_c_original(home, away, 100, PpgWeights(1, 0, 1, 1))

        self.assertAlmostEqual(result.home_multiplier, 3.0876950819787807)
        self.assertAlmostEqual(result.away_multiplier, 1.2768077082688252)
        self.assertAlmostEqual(result.combined_multiplier, 3.9423928814542495)
        self.assertAlmostEqual(first_powers.home_multiplier, 1.15 * 1.20 * 1.12 * 1.18)
        self.assertAlmostEqual(first_powers.away_multiplier, 1.06 * 1.03 * 1.04 * 0.99)
        self.assertAlmostEqual(season_only.home_multiplier, 1.15 * 1.12)
        self.assertAlmostEqual(season_only.away_multiplier, 1.06 * 1.04)
        self.assertEqual(result.total_signal, "OVER")

    def test_threshold_missing_and_zero(self):
        team = PpgTeam(100, 100, 100, 100)
        self.assertEqual(engine_c_original(team, team, 100).total_signal, "OVER")
        self.assertIsNone(engine_c_original(team, PpgTeam(100, None, 100, 100), 100))

        zero = engine_c_original(team, PpgTeam(0, 100, 100, 100), 100)
        self.assertEqual(zero.combined_multiplier, 0.0)
        self.assertEqual(zero.total_signal, "UNDER")


class TestWorkbookRepairs(unittest.TestCase):
    def test_calc_y_grouping_and_input_domains(self):
        inputs = CalcYInputs(100, 120, 0.8, 1.2)
        self.assertAlmostEqual(calc_y_original(inputs), 0.5534545454545454)
        self.assertAlmostEqual(calc_y_corrected(inputs), 0.9818181818181819)
        self.assertEqual(calc_y_corrected(CalcYInputs(100, 120, 0.0, 0.0)), 0.0)
        self.assertIsNone(calc_y_corrected(CalcYInputs(100, None, 0.8, 1.2)))
        with self.assertRaises(ValueError):
            CalcYInputs(0, 120, 0.8, 1.2)

    def test_ats_separates_venue_role_and_missing_row(self):
        records = {
            ("H", "home", "favorite"): AtsRecord("7-3-0", 0.7),
            ("H", "home", "underdog"): AtsRecord("2-8-0", 0.2),
            ("A", "home", "favorite"): AtsRecord("9-1-0", 0.9),
            ("A", "home", "underdog"): AtsRecord("8-2-0", 0.8),
            ("A", "away", "favorite"): AtsRecord("6-4-0", 0.6),
            ("A", "away", "underdog"): AtsRecord("0-5-0", 0.0),
            ("A-NEXT", "away", "underdog"): AtsRecord("5-0-0", 1.0),
        }

        self.assertEqual(ats_lookup_original(records, "A", "underdog").cover_fraction, 0.8)
        self.assertEqual(ats_lookup_original(records, "A", "favorite").cover_fraction, 0.9)
        self.assertEqual(ats_lookup_corrected(records, "A", "away", "favorite").cover_fraction, 0.6)
        self.assertEqual(ats_lookup_corrected(records, "H", "home", "underdog").cover_fraction, 0.2)
        self.assertEqual(ats_lookup_corrected(records, "A", "away", "underdog"), AtsRecord("0-5-0", 0.0))
        self.assertIsNone(ats_lookup_corrected(records, "A-NE", "away", "underdog"))
        self.assertIsNone(ats_lookup_corrected(records, "H", "away", "favorite"))
        missing_dog = ats_lookup_original(records, "MISSING", "underdog")
        self.assertFalse(missing_dog.source_found)
        self.assertEqual(missing_dog.record, 0)
        self.assertEqual(missing_dog.cover_fraction, 0.0)
        self.assertIsNone(ats_lookup_original(records, "MISSING", "favorite").cover_fraction)


if __name__ == "__main__":
    unittest.main()
