"""The strength from stored handicaps: what counts as one, when it is used, and that it never changes the save beside it."""

from datetime import UTC, date, datetime, timedelta

import pytest

from nba_win_estimator import (
    market_store,
    pregame_store,
    season_live,
    season_store,
    season_view,
)
from nba_win_estimator.app import season_rows
from nba_win_estimator.app.demo_season_view import SEASON, _league
from nba_win_estimator.market_store import CLOSE, Change
from nba_win_estimator.odds_source import REFERENCE, SOURCE
from nba_win_estimator.pregame_store import FETCH, LINES, Row
from nba_win_estimator.season_market import MEAN

DAY = date(2026, 2, 1)
NOW = datetime(2026, 2, 1, 15, tzinfo=UTC)


@pytest.fixture(scope="module")
def league():
    return _league(DAY + timedelta(days=5))


def _name(game) -> str:
    return f"bdl:{game.game_id}|{game.game_date}|{game.away_team_id}|{game.home_team_id}"


def _close(game, line, *, source=SOURCE, bookmaker=REFERENCE, **more) -> Change:
    return Change(CLOSE, f"{_name(game)}|handicap|{source}",
                  {"market": "handicap", "line": line, "first": 1.9, "second": 1.9, "source": source, "bookmaker": bookmaker, **more})


def _fetched(game, line, *, hours=2, bookmaker=REFERENCE) -> list[Row]:
    at = datetime.combine(game.game_date, datetime.min.time(), UTC) + timedelta(hours=hours)
    day = game.game_date.isoformat()
    return [Row(LINES, day, at, bookmaker, _name(game), {"handicap": [[line, 1.9, 1.9, 1, 3], [line - 3, 2.6, 1.5, 0, 3]]}),
            Row(FETCH, day, at, bookmaker, "", {})]


def _found(folder, games) -> dict:
    return {one.home + one.away: one.margin for one in season_live.stored_handicaps(folder, games)}


def test_the_closing_price_wins_over_the_last_fetch_and_nothing_else_counts(tmp_path, league):
    path, games = market_store.store_path(tmp_path), league[0][:6]
    names = [game.home_team_id + game.away_team_id for game in games]
    pregame_store.save(path, [*_fetched(games[0], -4.5), *_fetched(games[0], -5.5, hours=3), *_fetched(games[1], 2.5, hours=4),
                              *_fetched(games[2], -9.5, bookmaker="bet365")])
    market_store.save(path, [_close(games[1], 3.5), _close(games[3], -1.5), _close(games[4], -8.5, source="manual", bookmaker=""),
                             _close(games[5], -2.5, withdrawn=True)], now=NOW)
    # A line of -5.5 means that the home team gives 5.5 points. The second fetch is the later one; the close beats both.
    assert _found(tmp_path, games) == {names[0]: 5.5, names[1]: -3.5, names[3]: 1.5}
    assert _found(tmp_path / "nothing", games) == {}


def _with_lines(folder, games, strength=lambda game: 3.5) -> None:
    market_store.save(market_store.store_path(folder), [_close(game, -strength(game)) for game in games], now=NOW)


def _step(folder, league, monkeypatch, **more):
    real = season_view.day_body
    monkeypatch.setattr(season_view, "read_schedule", lambda *_: (league[1], "read"))
    monkeypatch.setattr(season_view, "day_body", lambda *args, **options: real(*args, **{**options, "simulations": 200, "swing_simulations": 100}))
    status = season_view.season_step(folder, league[0], day=DAY, now=NOW, season=SEASON, **more)
    path = season_store.store_path(folder)
    monkeypatch.undo()
    return status, season_store.read(path, season_store.DAY), season_store.read(path, season_store.STRENGTH_OF_DAY)


def test_without_enough_handicaps_the_present_strength_stays_and_says_why(tmp_path, league, monkeypatch):
    status, days, found = _step(tmp_path, league, monkeypatch)
    (body,), (strength,) = ([entry.body for entry in one.values()] for one in (days, found))
    assert "season_error" not in status and not strength["used"] and strength["handicaps"] == 0 and len(strength["few"]) == 30
    assert "teams" not in strength and season_rows.shown([body], {key: entry.body for key, entry in found.items()}) == [body]
    text = season_rows.strength_text(body, strength)
    assert "share of games won alone" in text and "at least 5 handicaps" in text and "none was stored" in text
    assert "before the market strength existed" in season_rows.strength_text(body, None)


def test_one_team_with_four_handicaps_is_enough_to_keep_the_present_strength(league):
    games = [season_live.Handicap(game.game_date, game.home_team_id, game.away_team_id, 1.0) for game in league[0]
             if DAY - timedelta(days=30) <= game.game_date < DAY]
    own = [one for one in games if "ATL" in (one.home, one.away)]
    assert season_live.market_strength(games, DAY) is not None and season_live.coverage(games, DAY)["few"] == {}
    fewer = [one for one in games if one not in own[4:]]
    assert season_live.market_strength(fewer, DAY) is None and season_live.coverage(fewer, DAY)["few"]["ATL"] == 4
    assert "had fewer, and" in season_live.why_not(season_live.coverage(fewer, DAY))


def test_with_handicaps_the_day_has_the_mean_and_the_old_save_is_the_same(tmp_path, league, monkeypatch):
    plain = _step(tmp_path / "a", league, monkeypatch)[1]
    # The market calls ATL the best team by 20 points, whatever its results were.
    _with_lines(tmp_path / "b", [game for game in league[0] if game.game_date < DAY],
                lambda game: 20.0 * ((game.home_team_id == "ATL") - (game.away_team_id == "ATL")) + 2.5)
    status, days, found = _step(tmp_path / "b", league, monkeypatch)
    key = season_store.day_key(SEASON, DAY)
    body, strength = days[key].body, found[key].body
    assert body == plain[key].body and "season_error" not in status
    assert strength["used"] and strength["method"] == MEAN and strength["settings"] == [8.0, 2.0, 1.0, season_live.SIGMA]
    assert strength["teams"]["ATL"]["wins"] > body["teams"]["ATL"]["wins"] + 3
    assert sum(row["wins"] for row in strength["teams"].values()) == pytest.approx(1230, abs=0.2)
    assert sum(row["playoffs"] for row in strength["teams"].values()) == pytest.approx(16, abs=0.01)
    assert strength["tonight_games"] == len(strength["tonight"]) == body["tonight_games"]
    (page,) = season_rows.shown([body], {key: strength})
    assert page is strength and "market" in season_rows.strength_text(page, strength)
    # A second run on the same date saves nothing.
    assert _step(tmp_path / "b", league, monkeypatch)[1:] == (days, found)


def test_a_damaged_file_of_odds_costs_only_the_market_part(tmp_path, league, monkeypatch):
    path = market_store.store_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"not a database, but long enough to be read as one" * 20)
    status, days, found = _step(tmp_path, league, monkeypatch)
    strength = next(iter(found.values())).body
    assert len(days) == 1 and "season_error" not in status and not strength["used"] and strength["problem"]
    assert "could not be used" in season_rows.strength_text(next(iter(days.values())).body, strength)


def test_a_step_in_the_chart_is_named(league):
    days = [{"day": "2026-01-01", "method": "baseline"}, {"day": "2026-01-02", "method": MEAN}, {"day": "2026-01-03", "method": MEAN}]
    assert season_rows.changed(days) == ["2026-01-02"] and season_rows.changed(days[1:]) == []


def test_the_mean_of_tonight_is_of_the_games_that_both_have():
    one = [{"home": "A", "away": "B", "teams": {"ATL": [0.2, 0.1, 0.4, 0.3]}}, {"home": "C", "away": "D", "teams": {"ATL": [1, 1, 1, 1]}}]
    two = [{"home": "A", "away": "B", "teams": {"ATL": [0.4, 0.1, 0.2, 0.3]}}]
    assert season_view.mean_swings([one, two]) == [{"home": "A", "away": "B", "teams": {"ATL": [0.3, 0.1, 0.3, 0.3]}}]
    assert season_view.mean_swings([one]) == [{**row, "teams": {"ATL": [round(float(v), 4) for v in row["teams"]["ATL"]]}} for row in one]
