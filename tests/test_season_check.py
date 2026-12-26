"""The check of a finished season, with the exceptions recorded by hand."""

from dataclasses import replace
from datetime import date, timedelta

import pytest

from nba_win_estimator import current_data
from nba_win_estimator.current_data import (
    CALENDARS,
    CANCELLED,
    MOVED,
    NEUTRAL_GAMES,
    TEAM_IDS,
    validate_final_history,
)
from nba_win_estimator.data import DataValidationError, Game

SEASON = 2027
CALENDAR = CALENDARS[SEASON]
PARIS = (date(2027, 1, 14), frozenset({"NOP", "SAS"}))
TEAMS = sorted(TEAM_IDS)
LAST = date(2027, 6, 17)


@pytest.fixture(autouse=True)
def _finished(monkeypatch):
    """The code update after a season enters the date of its last game."""
    monkeypatch.setitem(CALENDARS, SEASON, replace(CALENDAR, last_game=LAST))


def _game(day, home, away, *, stage="regular", neutral=False, home_win=True):
    return Game(f"g{day}{home}{away}", SEASON, day, home, away, 110 if home_win else 100, 105, neutral, stage, stage)


def _season():
    """A complete season: 82 games a team with the listed games abroad, play-in, 15 series and the Cup final."""
    abroad = [_game(day, *sorted(teams), neutral=True) for day, teams in sorted(NEUTRAL_GAMES, key=str)
              if CALENDAR.opening_day <= day <= CALENDAR.regular_end]
    owed = {team: 82 for team in TEAMS}
    for game in abroad:
        owed[game.home_team_id] -= 1
        owed[game.away_team_id] -= 1
    games, day = list(abroad), CALENDAR.opening_day
    while any(owed.values()):
        # The two teams that owe the most games meet, one meeting a date.
        home, away = sorted(owed, key=lambda team: -owed[team])[:2]
        games.append(_game(day, home, away))
        owed[home] -= 1
        owed[away] -= 1
        day = day + timedelta(days=1) if day < CALENDAR.regular_end else CALENDAR.opening_day
    later = CALENDAR.regular_end + timedelta(days=2)
    games += [_game(later, *pair, stage="play_in") for pair in zip(TEAMS[:4], TEAMS[4:8], strict=True)]
    games += [_game(later + timedelta(days=1), *pair, stage="play_in") for pair in (TEAMS[:2], TEAMS[2:4])]
    for number in range(15):
        games += [_game(LAST - timedelta(days=turn), TEAMS[number], TEAMS[number + 15], stage="playoffs")
                  for turn in range(4)]
    return [*games, _game(date(2026, 12, 15), "ATL", "BOS", stage="cup_final", neutral=True)]


def _paris(games):
    return next(game for game in games if (game.game_date, frozenset({game.home_team_id, game.away_team_id})) == PARIS)


def test_a_complete_season_passes():
    validate_final_history(_season(), SEASON)


@pytest.mark.parametrize("neutral", [False, True])
def test_a_moved_game_abroad_passes_once_it_is_recorded(monkeypatch, neutral):
    games = _season()
    game = _paris(games)
    day = date(2027, 2, 2)
    moved = [*(row for row in games if row is not game), replace(game, game_date=day, neutral_site=neutral)]
    with pytest.raises(DataValidationError, match=r"NOP-SAS \(2027-01-14\).*SCHEDULE_EXCEPTIONS"):
        validate_final_history(moved, SEASON)
    monkeypatch.setitem(current_data.SCHEDULE_EXCEPTIONS, PARIS, MOVED)
    if neutral:  # A new date abroad also needs its place in the list of games abroad.
        with pytest.raises(DataValidationError, match=r"NOP-SAS \(2027-02-02\)"):
            validate_final_history(moved, SEASON)
        monkeypatch.setattr(current_data, "NEUTRAL_GAMES", NEUTRAL_GAMES | {(day, PARIS[1])})
    validate_final_history(moved, SEASON)


def test_a_cancelled_game_leaves_its_teams_with_81_games(monkeypatch):
    games = _season()
    short = [row for row in games if row is not _paris(games)]
    with pytest.raises(DataValidationError, match="differs from 82: NOP=81, SAS=81.*SCHEDULE_EXCEPTIONS"):
        validate_final_history(short, SEASON)
    monkeypatch.setitem(current_data.SCHEDULE_EXCEPTIONS, PARIS, CANCELLED)
    validate_final_history(short, SEASON)
    with pytest.raises(DataValidationError, match="NOP=82, SAS=82"):
        validate_final_history(games, SEASON)  # The entry is wrong when the game was played.


def test_an_entry_for_one_season_does_not_touch_another(monkeypatch):
    monkeypatch.setitem(current_data.SCHEDULE_EXCEPTIONS, (date(2025, 1, 14), PARIS[1]), CANCELLED)
    validate_final_history(_season(), SEASON)
