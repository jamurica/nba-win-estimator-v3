"""Team trends: counts against the lines, points without lines, our own error, and how common a streak is by luck."""

from datetime import date, timedelta
from pathlib import Path

import pytest

from nba_win_estimator import team_trends as trends
from nba_win_estimator.app import trend_rows as show
from nba_win_estimator.team_trends import FULL, MINE, REFERENCE, Lined, Played


def _lined(number, line, points, *, home="BOS", away="NYK", market=FULL, source=MINE):
    return Lined((date(2026, 12, 1) + timedelta(days=number)).isoformat(), f"G{number}", home, away, market, line, points, source)


def test_over_under_and_push_are_counted_for_both_teams():
    rows = [_lined(1, 220.5, 230), _lined(2, 221.0, 221), _lined(3, 220.5, 200)]
    for team in ("BOS", "NYK"):
        found = trends.record(trends.of_team(rows, team, FULL))
        assert (found.over, found.under, found.push, found.games) == (1, 1, 1, 3)
        assert found.distance == pytest.approx((9.5 + 0 - 20.5) / 3)
        assert not found.enough and found.over_share is None and found.luck is None
    assert trends.of_team(rows, "LAL", FULL) == []


def test_a_team_line_belongs_to_one_team():
    rows = [_lined(1, 28.5, 31, market="q1_home"), _lined(1, 27.5, 20, market="q1_away")]
    home, away = (trends.record(trends.of_team(rows, team, trends.Q1_TEAM)) for team in ("BOS", "NYK"))
    assert (home.over, home.under, away.over, away.under) == (1, 0, 0, 1)


def test_ten_lines_give_a_share_and_how_common_it_is_by_luck():
    found = trends.record([_lined(i, 220.5, 230 if i < 8 else 210) for i in range(10)])
    assert found.enough and found.over_share == pytest.approx(0.8)
    assert found.luck == trends.by_luck(8, 10) == pytest.approx(2 * 56 / 1024)
    assert trends.by_luck(7, 10) == pytest.approx(0.34375) and trends.by_luck(5, 10) == 1.0


def _closing(fixture, market, line, **more):
    return {"fixture_id": fixture, "market": market, "line": line, "game_date": "2026-12-05", "home_team_id": "BOS", "away_team_id": "NYK",
            "source": "OddsPapi: pinnacle", "revision": 1, "recorded_at_utc": "2026-12-06T10:00:00+00:00", **more}


def test_a_closing_line_stands_in_only_where_i_have_none_and_is_marked():
    mine = [_lined(1, 220.5, 230)]
    points = {("G1", FULL): 230, ("G9", FULL): 215, ("G9", "q1_total"): 55}
    rows = trends.with_reference(mine, [_closing("G1", "total", 222.0), _closing("G9", "total", 218.0), _closing("G8", "total", 218.0)], points)
    assert [(row.fixture_id, row.source) for row in rows] == [("G1", MINE), ("G9", REFERENCE)]
    found = trends.record(rows)
    assert (found.mine, found.reference) == (1, 1) and show._source(found) == "1 yours, 1 closing"
    typed = _closing("G9", "total", 218.0, source=trends.MANUAL_SOURCE)
    assert trends.with_reference(mine, [typed], points) == mine


def _played(number, home, away, points, q1=None):
    return Played(date(2026, 11, 1) + timedelta(days=number), home, away, *points, *(q1 or (None, None)), 0 if q1 else None)


def test_averages_are_apart_at_home_and_away_and_the_league_is_the_measure():
    games = [_played(1, "BOS", "NYK", (120, 100), (30, 20)), _played(2, "NYK", "BOS", (110, 90), (28, 22)), _played(3, "BOS", "NYK", (100, 101))]
    home, away = trends.averages(games, "BOS", trends.HOME), trends.averages(games, "BOS", trends.AWAY)
    assert (home.games, home.scored, home.allowed, home.q1_games, home.q1) == (2, 110, 100.5, 1, 30)
    assert (away.games, away.scored, away.q1_share) == (1, 90, pytest.approx(22 / 90))
    rows = show.points_rows(games, ["BOS", "LAL"], trends.ALL)
    assert [(row["team"], row["games"]) for row in rows] == [("League", 3), ("BOS", 3)]
    assert rows[0]["scored"] == rows[0]["allowed"] and trends.averages([], "BOS") is None


def test_our_own_error_is_from_the_view_of_each_team():
    rows = [{"fixture_id": "G1", "game_date": "2026-12-01", "home_team_id": "BOS", "away_team_id": "NYK", "projected_home_points": 110.0,
             "projected_away_points": 105.0}, {"fixture_id": "G2", "game_date": "2026-12-02", "home_team_id": "BOS", "away_team_id": "NYK",
                                               "projected_home_points": 110.0, "projected_away_points": 105.0}]
    found = trends.misses(rows, {"G1": (118, 103)})
    assert (found["BOS"].games, found["BOS"].own, found["BOS"].allowed, found["BOS"].total) == (1, 8, -2, 6)
    assert (found["NYK"].own, found["NYK"].allowed) == (-2, 8)
    assert show.miss_rows(found)[0]["total"] is None  # Below ten games only the number.
    assert trends.misses(rows, {"G1": (118, 103)}, "2027-01-01") == {}


def test_the_streak_check_counts_only_earlier_games_of_the_season():
    start = date(2020, 11, 1)
    games = [(2021, start + timedelta(days=i), "BOS", "NYK", 230.0, 220.0) for i in range(12)]
    found = trends.streak_check(games)
    # Games 11 and 12, each for both teams; the first ten have no ten games before them.
    assert (found["team_games"], found["after_overs"], found["over_after_overs"], found["after_unders"]) == (4, 4, 1.0, 0)
    assert trends.streak_check([(2020 + i // 6, *game[1:]) for i, game in enumerate(games)])["team_games"] == 0  # Two seasons of six games.


def test_the_trends_are_read_by_no_forecast_price_or_strategy():
    package = Path(trends.__file__).parent
    readers = {path.name for path in package.rglob("*.py") if "team_trends" in path.read_text(encoding="utf-8") and path.name != "team_trends.py"}
    assert readers == {"teams.py", "trend_rows.py", "demo_trends.py", "season_facts.py", "week.py"}
    text = (package / "app" / "trend_rows.py").read_text(encoding="utf-8")
    assert "tier" not in text and "ev_robust" not in text
