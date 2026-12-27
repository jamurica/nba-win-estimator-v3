"""One game that is missing, moved, unfinished or without a tipoff never stops the others.

Every test plays whole Daily Updates before, during and after the problem, with an ensemble Candidate being counted.
"""

import json
from datetime import date, datetime, timedelta

import pytest
from season_world import CANDIDATE, SeasonWorld

from nba_win_estimator import app_inputs, current_data, daily_forecast, forecast_ledger
from nba_win_estimator.app_inputs import RESULT_IDENTITY, read_fixtures, save_results
from nba_win_estimator.current_data import INACTIVE_STATES
from nba_win_estimator.daily_forecast import history_for_learning


@pytest.fixture
def world(tmp_path, monkeypatch):
    return SeasonWorld(tmp_path, monkeypatch)


def _days(first, last):
    day, end = date.fromisoformat(first), date.fromisoformat(last)
    while day <= end:
        yield day.isoformat()
        day += timedelta(days=1)


def _key(game):
    return f"bdl:{game.number}"


def _name(game, day=None):
    return f"{game.away} @ {game.home} ({day or game.day})"


def _cutoff(world):
    """The last game date a training started now would use."""
    return history_for_learning(world.path)[1].isoformat()


def _common(world):
    return int(world.table("ensemble_gate.csv")[0]["common_games"])


def _candidates(world, day):
    return {row["fixture_id"] for row in world.journal.candidate_forecasts
            if row["game_date"] == day and row["model_version"] == CANDIDATE}


def _type_score(world, game, home, away):
    fixtures = read_fixtures(world.path)
    row, = (row for row in fixtures.results.values() if row["fixture_id"] == _key(game))
    save_results(world.path, [{**{name: row[name] for name in RESULT_IDENTITY}, "fixture_key": row["fixture_key"],
                               "home_score": home, "away_score": away}], fixtures=fixtures)


def _ordinary(world, first, last):
    """Days without a word about any game. A game abroad has no ensemble forecast, which is a Review by itself."""
    for day in _days(first, last):
        abroad = {_key(game) for game in world.slate(day)
                  if day in ("2027-01-14", "2027-01-17") and {game.home, game.away} == {"NOP", "SAS"}}
        assert world.daily(day) == world.ids(day)
        assert world.status == ("Review" if abroad else "Success") and " @ " not in world.message, world.message
        assert _candidates(world, day) == world.ids(day) - abroad


def test_ordinary_days_with_two_games_abroad_stay_a_success(world):
    _ordinary(world, "2027-01-06", "2027-01-19")
    assert _cutoff(world) == "2027-01-18" and world.asked == []
    # 13 dates of five games are settled; the two games abroad have no ensemble forecast.
    assert _common(world) == 13 * 5 - 2


# --- N5: a neutral-site game that is postponed, cancelled or moved ---------------------------------------------------


@pytest.mark.parametrize("how", ["postponed", "canceled", "gone after it was postponed"])
def test_a_postponed_game_abroad_is_a_warning(world, how):
    _ordinary(world, "2027-01-12", "2027-01-13")
    game = world.find("2027-01-14", "NOP", "SAS")
    state = "canceled" if how == "canceled" else "postponed"
    game.fields = {"status_state": state, "postponed": state == "postponed"}
    for day in _days("2027-01-14", "2027-01-19"):
        if day == "2027-01-16" and how.startswith("gone"):
            game.listed = False
        assert world.daily(day) == world.ids(day, game)
        assert world.status == "Review" and _name(game) in world.message and "NEUTRAL_GAMES" in world.message
    assert _key(game) not in world.results() and world.asked == []
    assert _cutoff(world) == "2027-01-18" and _common(world) == 6 * 5 - 1 + 5 - 1


def test_a_game_abroad_that_is_moved_keeps_the_venue_of_the_provider(world, monkeypatch):
    _ordinary(world, "2027-01-12", "2027-01-13")
    game = world.find("2027-01-14", "NOP", "SAS")
    world.move(game, "2027-01-16")
    for day in _days("2027-01-14", "2027-01-19"):
        assert world.daily(day) == world.ids(day)
        assert world.status == "Review" and "NOP-SAS (2027-01-14)" in world.message
        assert ("2027-01-16" in world.message) == (day >= "2027-01-16") and "NEUTRAL_GAMES" in world.message
    fixture, = (row for row in world.journal.fixtures if row["fixture_id"] == _key(game))
    assert (fixture["game_date"], fixture["neutral_site"]) == ("2027-01-16", False)
    assert _key(game) in world.results() and _cutoff(world) == "2027-01-18"
    # The maintainer records what happened, and the warning ends.
    monkeypatch.setitem(current_data.SCHEDULE_EXCEPTIONS, (date(2027, 1, 14), frozenset({"NOP", "SAS"})), "moved")
    assert world.daily("2027-01-20") == world.ids("2027-01-20") and world.status == "Success", world.message


# --- N1: a game seen before is missing from a refreshed window --------------------------------------------------------


def test_a_missing_game_with_a_new_date_is_recorded_and_the_day_goes_on(world):
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-09")[-1]
    world.move(game, "2027-01-15")
    assert world.daily("2027-01-10") == world.ids("2027-01-10")
    assert world.asked == [game.number]
    assert _name(game, "2027-01-09") in world.message and "2027-01-15" in world.message
    fixture, = (row for row in world.journal.fixtures if row["fixture_id"] == _key(game))
    assert (fixture["game_date"], fixture["fixture_state"]) == ("2027-01-15", "scheduled")
    assert _cutoff(world) == "2027-01-09"
    _ordinary(world, "2027-01-11", "2027-01-16")  # It is forecast on its new date, and nobody asks again.
    assert world.asked == [game.number] and _key(game) in world.results()
    assert world.table("ensemble_gate.csv")[0]["dropped_games"] == "0"


def test_a_game_that_disappears_between_two_updates_of_one_day_is_asked_for(world):
    assert world.daily("2027-01-09") == world.ids("2027-01-09")
    game = world.slate("2027-01-09")[-1]
    world.move(game, "2027-01-15")
    assert world.daily("2027-01-09", hour=19) == world.ids("2027-01-09")
    assert world.asked == [game.number] and "2027-01-15" in world.message


@pytest.mark.parametrize("answer", ["BALLDONTLIE Games returned HTTP 404", "Could not retrieve a BALLDONTLIE game",
                                    {"home_team": {"id": 1, "abbreviation": "ATL"},
                                     "visitor_team": {"id": 2, "abbreviation": "BOS"}},
                                    {"status_state": "unknown"}, {"season": 2025}])
def test_a_missing_game_without_an_answer_is_left_out_until_it_is_settled(world, answer):
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = next(game for game in world.slate("2027-01-09") if {game.home, game.away} != {"ATL", "BOS"})
    game.listed, world.lookup[game.number] = False, answer
    before = _common(world)
    for number, day in enumerate(_days("2027-01-10", "2027-01-18"), start=1):
        assert world.daily(day) == world.ids(day)
        assert world.status == "Review" and _name(game) in world.message
        assert len(world.asked) == number  # One request at every Daily Update.
        assert _key(game) not in world.results()
        assert _cutoff(world) == "2027-01-08"  # Nothing after the gap is trained on.
    fixture, = (row for row in world.journal.fixtures if row["fixture_id"] == _key(game))
    assert (fixture["fixture_state"], fixture["last_known_state"]) == ("unknown", "scheduled")
    assert _common(world) == before + 4 + 5 * 8 - 2
    game.listed, world.lookup = True, {}  # The provider lists it again, with its result.
    world.move(game, "2027-01-19")
    assert world.daily("2027-01-19") == world.ids("2027-01-19") and world.status == "Success", world.message
    assert _cutoff(world) == "2027-01-18"


@pytest.mark.parametrize("ending", ["final", "postponed", "typed"])
def test_the_ways_a_missing_game_is_settled(world, ending):
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-09")[-1]
    game.listed, world.lookup[game.number] = False, "BALLDONTLIE Games returned HTTP 404"
    assert world.daily("2027-01-10") == world.ids("2027-01-10") and world.status == "Review"
    if ending == "typed":
        _type_score(world, game, 101, 99)
    else:
        world.lookup[game.number] = {} if ending == "final" else {"status_state": "postponed", "postponed": True}
    assert world.daily("2027-01-11") == world.ids("2027-01-11")
    _ordinary(world, "2027-01-12", "2027-01-13")
    assert _cutoff(world) == "2027-01-12"
    result = world.results().get(_key(game))
    if ending == "postponed":
        assert result is None
    else:
        home, away = map(sum, world.score(game))
        assert (result["home_score"], result["away_score"]) == ((101, 99) if ending == "typed" else (home, away))


def test_a_final_that_disappears_does_not_count_until_the_provider_has_it_again(world):
    _ordinary(world, "2027-01-08", "2027-01-10")
    game = world.slate("2027-01-09")[-1]
    assert _key(game) in world.results()
    game.listed, world.lookup[game.number] = False, "Could not retrieve a BALLDONTLIE game"
    for day in _days("2027-01-11", "2027-01-12"):
        assert world.daily(day) == world.ids(day)
        assert world.status == "Review" and _name(game) in world.message
        assert _key(game) not in world.results() and _cutoff(world) == "2027-01-08"
    game.listed = True
    _ordinary(world, "2027-01-13", "2027-01-13")
    assert _key(game) in world.results() and _cutoff(world) == "2027-01-12"


def test_a_game_listed_again_under_another_id_is_counted_once(world):
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-09")[-1]
    game.listed = False
    again = world.add(game.day, game.home, game.away, number=9000)
    assert world.daily("2027-01-10") == world.ids("2027-01-10")
    assert world.asked == [] and _name(game) in world.message
    _ordinary(world, "2027-01-11", "2027-01-11")
    assert _key(again) in world.results() and _key(game) not in world.results()
    assert not [row for row in world.table("results_queue.csv") if row["fixture_id"] == _key(game) and row["can_report"] == "True"]
    assert _cutoff(world) == "2027-01-10"


# --- N9: an earlier game that the provider never finishes --------------------------------------------------------------


@pytest.mark.parametrize("state", ["in_progress", "scheduled", "delayed", "suspended"])
@pytest.mark.parametrize("provider", ["agrees", "differs"])
def test_an_unfinished_game_waits_alone_and_takes_a_typed_score(world, state, provider):
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-09")[-1]
    game.fields = {"status_state": state, "home_team_score": 60, "visitor_team_score": 61}
    # Five hours after tipoff the game is named, with the time from which its score can be typed.
    assert world.daily("2027-01-10", hour=(game.tip + timedelta(hours=5)).hour) == world.ids("2027-01-10")
    opens = game.tip + timedelta(hours=6)
    assert world.status == "Review" and _name(game) in world.message and f"{opens:%H:%M} UTC" in world.message
    assert _cutoff(world) == "2027-01-08"
    row, = (row for row in world.table("results_queue.csv") if row["fixture_id"] == _key(game))
    assert (row["result_status"], row["can_report"]) == ("not_eligible", "False")
    for day in ("2027-01-11", "2027-01-12"):
        assert world.daily(day) == world.ids(day)
        assert world.status == "Review" and f"{_name(game)} has no final score yet; one can be typed on Results now" in world.message
        assert _key(game) not in world.results() and _cutoff(world) == "2027-01-08"
    home, away = map(sum, world.score(game))
    _type_score(world, game, home, away + (provider == "differs") * 40)
    assert world.run("manual") == 0
    assert world.results()[_key(game)]["result_status"] == "user_reported_final"
    _ordinary(world, "2027-01-13", "2027-01-13")
    assert _cutoff(world) == "2027-01-12"
    game.fields = {}  # The provider finishes it at last.
    assert world.daily("2027-01-15") == world.ids("2027-01-15")
    if provider == "agrees":
        assert world.status == "Success" and world.results()[_key(game)]["result_status"] == "api_confirmed"
        assert _cutoff(world) == "2027-01-14"
    else:
        conflict, = world.table("result_conflicts.csv")
        assert world.status == "Review" and _name(game) in world.message and conflict["fixture_id"] == _key(game)
        assert _key(game) not in world.results() and _cutoff(world) == "2027-01-08"
        forecast_ledger.resolve_result_conflict(world.exports / "forecast_ledger.sqlite3", conflict["conflict_id"],
                                                prefer="api", reason="checked")
        _ordinary(world, "2027-01-16", "2027-01-16")
        assert _cutoff(world) == "2027-01-15"


def test_tomorrows_forecasts_wait_for_the_games_of_today_but_not_for_one_that_hangs(world):
    _ordinary(world, "2027-01-08", "2027-01-09")
    hanging, *rest = world.slate("2027-01-10")
    hanging.tip -= timedelta(hours=7)  # An afternoon game that the provider never finishes.
    hanging.fields = {"status_state": "in_progress"}
    for game in rest:
        game.tip -= timedelta(hours=5)
    for moment, forecast in (("2027-01-10T23:00", set()), ("2027-01-11T04:00", world.ids("2027-01-11"))):
        before = len(world.journal.forecasts)
        world.at(moment)
        assert world.run("daily", "--date", "2027-01-11") == 0
        issued = {row["fixture_id"] for row in world.journal.forecasts[before:] if row["forecast_role"] == "champion"}
        assert issued == forecast and world.status == "Review"
        assert ("NBA result is pending" in world.message) == (not forecast)
    assert _name(hanging) in world.message and _cutoff(world) == "2027-01-09"
    # A game of today that is missing from the list does not hold back tomorrow's either.
    hanging.fields, rest[-1].listed = {}, False
    world.lookup[rest[-1].number] = "Could not retrieve a BALLDONTLIE game"
    world.at("2027-01-11T04:30")
    assert world.run("daily", "--date", "2027-01-11") == 0
    assert "pending" not in world.message and _name(rest[-1]) in world.message and _name(hanging) not in world.message


def test_a_score_typed_before_six_hours_is_refused(world):
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-09")[-1]
    game.fields = {"status_state": "in_progress"}
    opens = game.tip + timedelta(hours=6)
    world.at((opens - timedelta(minutes=5)).isoformat()[:16])
    assert world.run() == 0
    fixture, = (row for row in world.journal.fixtures if row["fixture_id"] == _key(game))
    entry = {**{name: fixture[name] for name in (*RESULT_IDENTITY, "fixture_key")}, "home_score": 100, "away_score": 90}
    for moment, refused in ((opens - timedelta(seconds=1), 1), (opens, 0)):
        settled = forecast_ledger.settle_results(world.exports / "forecast_ledger.sqlite3", manual_entries=[entry],
                                                 now=moment)
        assert len(settled.manual_issues) == refused
        assert (_key(game) in {row["fixture_id"] for row in settled.snapshot.results}) == (not refused)


# --- N10: a game without a valid tipoff time ---------------------------------------------------------------------------


@pytest.mark.parametrize("tipoff", [None, "TBD", "2027-01-12T01:00:00Z", "2027-01-10T05:00:00Z"])
def test_a_game_without_a_valid_tipoff_is_left_out(world, tipoff):
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-10")[-1]
    game.fields = {"datetime": tipoff}
    assert world.daily("2027-01-10") == world.ids("2027-01-10", game)
    assert world.status == "Review" and _name(game) in world.message and "tipoff" in world.message
    assert _candidates(world, "2027-01-10") == world.ids("2027-01-10", game)
    game.fields = {}
    _ordinary(world, "2027-01-11", "2027-01-12")
    assert _key(game) in world.results() and _cutoff(world) == "2027-01-11"
    assert _common(world) == 5 * 4 - 1


# --- The same rule for the other ways one row can be wrong ---------------------------------------------------------------


@pytest.mark.parametrize("fields", [{"postseason": True}, {"home_team": {"id": 2, "abbreviation": "ATL"}},
                                    {"status_state": "halftime"}, {"postponed": None}, {"season": 2025}])
def test_a_row_that_cannot_be_read_leaves_out_one_game(world, fields):
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-10")[-1]
    game.fields = fields
    for day in ("2027-01-10", "2027-01-11"):
        assert world.daily(day) == world.ids(day, game)
        assert world.status == "Review" and _key(game) in world.message
    assert _cutoff(world) == "2027-01-09" and _key(game) not in world.results()
    game.fields = {}
    _ordinary(world, "2027-01-12", "2027-01-12")
    assert _key(game) in world.results() and _cutoff(world) == "2027-01-11"


def test_a_final_score_without_two_different_numbers_is_left_out(world):
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-09")[-1]
    game.fields = {"home_team_score": 0, "visitor_team_score": 0}
    for day in ("2027-01-10", "2027-01-11"):
        assert world.daily(day) == world.ids(day)
        assert world.status == "Review" and _name(game) in world.message
        assert _cutoff(world) == "2027-01-08" and _key(game) not in world.results()


def test_a_final_before_its_tipoff_is_left_out(world):
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-09")[-1]
    game.fields = {"datetime": "2027-01-20T01:00:00Z"}
    assert world.daily("2027-01-10") == world.ids("2027-01-10")
    assert world.status == "Review" and _name(game) in world.message
    assert _cutoff(world) == "2027-01-08" and _key(game) not in world.results()


@pytest.mark.parametrize("state", ["unknown", "delayed", "suspended"])
def test_a_game_of_today_with_an_unclear_status_is_left_out(world, state):
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-10")[-1]
    game.fields = {"status_state": state}
    assert world.daily("2027-01-10") == world.ids("2027-01-10", game)
    assert world.status == "Review" and _name(game) in world.message


@pytest.mark.parametrize("scores", ["equal", "different"])
def test_a_game_listed_twice_is_forecast_and_counted_once(world, scores):
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-10")[-1]
    again = world.add(game.day, game.home, game.away, number=9000)
    again.tip, again.seed = game.tip, game.seed + (scores == "different")
    for day in ("2027-01-10", "2027-01-11"):
        assert world.daily(day) == world.ids(day, again)
        assert world.status == "Review" and _name(game) in world.message
    if scores == "equal":
        assert _key(game) in world.results() and _key(again) not in world.results()
        assert _cutoff(world) == "2027-01-10"
    else:  # Nobody can say which score is right.
        assert not {_key(game), _key(again)} & set(world.results()) and _cutoff(world) == "2027-01-09"


def test_a_final_that_is_taken_back_leaves_the_history_with_a_warning(world):
    _ordinary(world, "2027-01-08", "2027-01-10")
    first, second = world.slate("2027-01-09")[:2]
    first.fields = {"status_state": "in_progress"}
    second.fields = {"status_state": "postponed", "postponed": True}
    assert world.daily("2027-01-11") == world.ids("2027-01-11")
    assert world.status == "Review" and _name(first) in world.message and _name(second) in world.message
    assert not {_key(first), _key(second)} & set(world.results()) and _cutoff(world) == "2027-01-08"
    states = {row["fixture_id"]: row["fixture_state"] for row in world.journal.fixtures}
    assert states[_key(second)] in INACTIVE_STATES


# --- Found by the independent review: a wrong or doubled result --------------------------------------------------------


def _resolve(world, prefer):
    conflict, = world.table("result_conflicts.csv")
    forecast_ledger.resolve_result_conflict(world.exports / "forecast_ledger.sqlite3", conflict["conflict_id"],
                                            prefer=prefer, reason="checked")


def _withdraw(world, game, how):
    """The provider takes a final back, or no longer confirms it."""
    if how == "missing":
        game.listed, world.lookup[game.number] = False, "BALLDONTLIE Games returned HTTP 429"
    else:
        game.fields = {"status_state": how}


@pytest.mark.parametrize("how", ["in_progress", "scheduled", "missing"])
@pytest.mark.parametrize("decided", [True, False], ids=["decided", "open"])
def test_a_typed_score_does_not_return_when_the_differing_final_is_taken_back(world, how, decided):
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-09")[-1]
    game.fields = {"status_state": "in_progress"}
    assert world.daily("2027-01-10") == world.ids("2027-01-10")
    _type_score(world, game, 88, 131)  # Wrong.
    assert world.daily("2027-01-10", hour=18) and world.results()[_key(game)]["home_score"] == 88
    game.fields = {}
    assert world.daily("2027-01-11") == world.ids("2027-01-11") and world.table("result_conflicts.csv")
    if decided:
        _resolve(world, "api")
        _ordinary(world, "2027-01-12", "2027-01-12")
        assert world.results()[_key(game)]["home_score"] == sum(world.score(game)[0])
    _withdraw(world, game, how)
    for day in ("2027-01-13", "2027-01-14"):
        world.daily(day)
        assert world.status == "Review" and _name(game) in world.message, world.message
        assert _key(game) not in world.results() and _cutoff(world) == "2027-01-08"
    # The present conflict step settles it, for either score.
    _resolve(world, "manual")
    assert world.results()[_key(game)]["home_score"] == 88
    world.daily("2027-01-15")
    assert _name(game) not in world.message and _cutoff(world) == "2027-01-14"


def test_a_typed_game_that_returns_under_another_id_is_counted_once(world):
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-09")[-1]
    game.listed, world.lookup[game.number] = False, "BALLDONTLIE Games returned HTTP 404"
    assert world.daily("2027-01-10") == world.ids("2027-01-10")
    _type_score(world, game, 101, 99)
    assert world.daily("2027-01-11") == world.ids("2027-01-11") and _key(game) in world.results()
    again = world.add(game.day, game.home, game.away, number=9000)
    assert world.daily("2027-01-12") == world.ids("2027-01-12")
    assert _name(game) in world.message and _key(again) in world.message
    _ordinary(world, "2027-01-13", "2027-01-13")
    assert _key(again) in world.results() and _key(game) not in world.results()
    teams = {game.home, game.away}
    meetings = [row for row in world.table("elo_games.csv") if row["game_date"] == "2027-01-09"
                and {row["home_team_id"], row["away_team_id"]} == teams]
    assert len(meetings) == 1 and _cutoff(world) == "2027-01-12"


@pytest.mark.parametrize("day", ["2027-01-09", "2027-01-12"], ids=["at once", "after some days"])
def test_an_answer_about_a_game_that_is_listed_under_another_id_is_counted_once(world, day):
    _ordinary(world, "2027-01-07", "2027-01-08")
    game = world.slate("2027-01-08")[-1]
    game.listed = False
    again = world.add(date(2027, 1, 9), game.home, game.away, number=9000)
    again.seed = game.seed
    world.lookup[game.number] = {"date": "2027-01-09", "datetime": "2027-01-10T01:00:00Z"}
    assert world.daily(day) == world.ids(day)
    assert _name(game, "2027-01-08") in world.message
    if day == "2027-01-09":
        world.daily("2027-01-10")
    assert _key(again) in world.results() and _key(game) not in world.results()


@pytest.mark.parametrize("change", ["sides", "team", "date", "score"])
def test_a_verified_final_that_changes_is_named(world, change):
    _ordinary(world, "2027-01-08", "2027-01-10")

    def busy(team, day):
        return any(team in {row.home, row.away} for row in world.slate(day))

    game = next(row for row in world.slate("2027-01-09") if not busy(row.home, "2027-01-08") | busy(row.away, "2027-01-08"))
    old, home = _name(game), sum(world.score(game)[0])
    if change == "sides":
        game.home, game.away = game.away, game.home
    elif change == "team":
        game.home = next(team for team in current_data.SOURCE_TEAMS if not busy(team, "2027-01-09"))
    elif change == "date":
        world.move(game, "2027-01-08")
    else:
        game.fields = {"home_team_score": home + 1}
    assert world.daily("2027-01-11") == world.ids("2027-01-11")
    assert world.status == "Review" and old in world.message and "changed" in world.message, world.message
    _ordinary(world, "2027-01-12", "2027-01-12")  # Said once: nothing is left to settle.


def test_a_whole_slate_that_is_missing_is_asked_for_at_once(world):
    _ordinary(world, "2027-01-08", "2027-01-10")
    gone = [*world.slate("2027-01-09"), world.slate("2027-01-08")[-1]]
    for game in gone:
        game.listed = False
    assert world.daily("2027-01-11") == world.ids("2027-01-11")
    assert sorted(world.asked) == sorted(game.number for game in gone)
    assert {_key(game) for game in gone} <= set(world.results()) and _cutoff(world) == "2027-01-10"


def test_a_list_without_most_known_games_is_not_a_problem_of_one_game(world):
    """A read that lost whole weeks says nothing about single games: nothing is recorded, nothing is forecast."""
    _ordinary(world, "2027-01-06", "2027-01-10")
    known, lost = world.journal, [game for day in _days("2027-01-06", "2027-01-09") for game in world.slate(day)]
    for game in lost:
        game.listed = False
    world.at("2027-01-11T17:00")
    assert world.run() == 1 and world.status == "Error"
    assert "20 known games" in world.message and world.asked == []
    assert world.journal.results == known.results and len(world.journal.forecasts) == len(known.forecasts)
    for game in lost:
        game.listed = True
    _ordinary(world, "2027-01-12", "2027-01-12")


def test_a_final_without_a_tipoff_that_is_taken_back_leaves_the_history(world):
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-10")[-1]
    game.fields = {"datetime": None}
    world.daily("2027-01-10")
    _ordinary(world, "2027-01-11", "2027-01-11")
    assert _key(game) in world.results()
    game.fields = {"datetime": None, "status_state": "scheduled"}
    assert world.daily("2027-01-12") == world.ids("2027-01-12")
    assert world.status == "Review" and _name(game) in world.message and _key(game) not in world.results()


@pytest.mark.parametrize("wrong", [True, False], ids=["differs", "agrees"])
def test_a_typed_score_of_a_missing_game_is_still_compared_with_the_provider(world, wrong):
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-09")[-1]
    game.listed, world.lookup[game.number] = False, "BALLDONTLIE Games returned HTTP 404"
    world.daily("2027-01-10")
    home, away = map(sum, world.score(game))
    _type_score(world, game, home, away + 40 * wrong)
    _ordinary(world, "2027-01-11", "2027-01-11")  # The typed score counts; that nobody answers is no news.
    world.lookup = {}
    assert world.daily("2027-01-12") == world.ids("2027-01-12")
    if wrong:
        assert world.status == "Review" and _name(game) in world.message and world.table("result_conflicts.csv")
        assert _key(game) not in world.results()
    else:
        assert world.status == "Success", world.message
        assert world.results()[_key(game)]["result_status"] == "api_confirmed"


# --- Found by the independent review: one game that stops the others, or has no name -------------------------------------


@pytest.mark.parametrize("tipoff", ["0001-01-01T00:00:00Z", "9999-12-31T23:59:59Z", "1970-01-01T00:00:00Z"])
def test_an_impossible_tipoff_is_no_tipoff(world, tipoff):
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-10")[-1]
    game.fields = {"datetime": tipoff}
    assert world.daily("2027-01-10") == world.ids("2027-01-10", game)
    assert world.status == "Review" and f"{_name(game)} has no valid tipoff" in world.message
    assert world.run("rebuild") == 0


@pytest.mark.parametrize("fields", [{"home_team_score": [1]}, {"status_state": "x" * 200}, {"season": {"year": 2026}},
                                    {"id": None}, {"id": "1021"}, {"home_team": "ATL"}])
def test_a_row_with_an_odd_field_leaves_out_one_game(world, fields):
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-10")[-1]
    game.fields = {"status_state": "final", **fields}
    world.lookup[game.number] = "BALLDONTLIE Games returned HTTP 404"
    assert world.daily("2027-01-10") == world.ids("2027-01-10", game)
    assert world.status == "Review" and str(game.day) in world.message and "cannot be read" in world.message


def test_a_final_score_outside_all_numbers_is_left_out_and_a_whole_float_is_read(world):
    _ordinary(world, "2027-01-08", "2027-01-09")
    first, second = world.slate("2027-01-09")[:2]
    home, away = map(sum, world.score(second))
    first.fields = {"home_team_score": 10**10}
    second.fields = {"home_team_score": float(home), "visitor_team_score": float(away)}
    assert world.daily("2027-01-10") == world.ids("2027-01-10")
    assert world.status == "Review" and _name(first) in world.message and _name(second) not in world.message
    assert _key(first) not in world.results() and world.results()[_key(second)]["home_score"] == home


def test_a_game_repeated_in_the_list_is_read_once(world):
    """Two pages of the list can overlap while games are being finished: the later row is the newer one."""
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-09")[-1]
    twin = world.add(game.day, game.home, game.away, number=9000)
    twin.fields, twin.seed = {"id": game.number}, game.seed
    twin.number = game.number
    game.fields = {"status_state": "in_progress"}
    assert world.daily("2027-01-10") == world.ids("2027-01-10")
    assert world.status == "Success" and _key(game) in world.results()


def test_a_game_with_a_team_outside_the_nba_does_not_hold_back_training(world):
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.add(date(2027, 1, 10), "ATL", "BOS", number=9000)
    game.fields = {"home_team": {"id": 37, "abbreviation": "EAS"}, "visitor_team": {"id": 38, "abbreviation": "WES"}}
    assert world.daily("2027-01-10") == world.ids("2027-01-10", game)
    assert "WES @ EAS (2027-01-10)" in world.message and world.status == "Success"
    world.daily("2027-01-11")
    assert _cutoff(world) == "2027-01-10"
    world.daily("2027-01-19")
    assert "EAS" not in world.message and _cutoff(world) == "2027-01-18"


def test_an_unreadable_game_is_read_again_until_it_is_settled(world, monkeypatch):
    _ordinary(world, "2027-01-08", "2027-01-08")
    game, other = world.slate("2027-01-09")[-2:]
    game.fields = other.fields = {"season": 2025}
    for day in _days("2027-01-09", "2027-01-17"):  # Longer than the six days that every update reads again.
        world.daily(day)
        assert _name(game) in world.message and _name(other) in world.message and _cutoff(world) == "2027-01-08"
    game.fields = {}
    monkeypatch.setitem(current_data.SCHEDULE_EXCEPTIONS, (other.day, frozenset({other.home, other.away})), "cancelled")
    _ordinary(world, "2027-01-18", "2027-01-18")
    assert _key(game) in world.results() and _cutoff(world) == "2027-01-17"


def test_a_second_update_within_five_minutes_keeps_a_game_known_from_its_own_request(world):
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-10")[-1]
    world.daily("2027-01-09", hour=20)
    assert world.run("daily", "--date", "2027-01-10") == 0  # The game is in the journal now.
    game.listed = False
    assert world.daily("2027-01-10") == world.ids("2027-01-10") and world.asked == [game.number]
    world.at("2027-01-10T17:03")  # The list is less than five minutes old and is not read again.
    assert world.run() == 0
    assert {row["fixture_id"] for row in world.table("daily_forecasts.csv") if row["row_type"] == "forecast"} == (
        world.ids("2027-01-10"))


@pytest.mark.parametrize(("fields", "says"), [
    ({"status_state": "final", "home_team_score": 100, "visitor_team_score": 90}, "final"),
    ({"status_state": "in_progress"}, "in progress"),
    ({"status_state": "postponed", "postponed": True}, "postponed"), ({"status_state": "canceled"}, "called off"),
    ({"datetime": "2027-01-10T12:00:00Z", "status_state": "scheduled"}, "scheduled"),
], ids=["final", "in progress", "postponed", "canceled", "late"])
def test_every_game_of_today_without_a_forecast_is_named(world, fields, says):
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-10")[-1]
    game.fields = fields
    assert world.daily("2027-01-10") == world.ids("2027-01-10", game)
    assert _name(game) in world.message and says in world.message.replace("_", " "), world.message
    # A postponement is recorded news and nothing to look into.
    assert world.status == ("Success" if says in ("postponed", "called off") else "Review")


def test_a_game_that_began_today_needs_no_word(world):
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-10")[-1]
    game.tip = datetime.fromisoformat("2027-01-10T16:00:00+00:00")
    assert world.daily("2027-01-10") == world.ids("2027-01-10", game)
    assert world.status == "Success" and _name(game) not in world.message


@pytest.mark.parametrize("known", ["moved", "never listed"])
def test_an_opening_night_game_does_not_stop_the_season(world, known, monkeypatch):
    game = world.slate("2026-10-20")[-1]
    if known == "moved":
        game.day, game.tip = date(2026, 10, 23), game.tip + timedelta(days=3)
    else:
        game.listed = False
    assert world.daily("2027-01-08") == world.ids("2027-01-08")
    assert world.status == "Review" and "2026-10-20" in world.message and "SCHEDULE_EXCEPTIONS" in world.message
    monkeypatch.setitem(current_data.SCHEDULE_EXCEPTIONS, (date(2026, 10, 20), frozenset({game.home, game.away})), "moved")
    _ordinary(world, "2027-01-09", "2027-01-09")


def test_two_finals_of_one_meeting_are_settled_by_one_typed_score(world):
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-10")[-1]
    again = world.add(game.day, game.home, game.away, number=9000)
    again.tip, again.seed = game.tip, game.seed + 1
    for day in ("2027-01-10", "2027-01-11"):
        assert world.daily(day) == world.ids(day, again)
    _type_score(world, game, *map(sum, world.score(game)))
    world.daily("2027-01-12")
    assert _key(game) in world.results() and _key(again) not in world.results() and _cutoff(world) == "2027-01-11"
    _ordinary(world, "2027-01-17", "2027-01-17")  # Nothing left to look into once the date is not read again.


def test_a_game_of_today_without_a_tipoff_does_not_hold_back_tomorrow(world):
    _ordinary(world, "2027-01-08", "2027-01-09")
    open_time, *rest = world.slate("2027-01-10")
    open_time.fields = {"datetime": None, "status_state": "scheduled"}
    for game in rest:
        game.tip -= timedelta(hours=5)
    world.at("2027-01-11T04:00")
    before = len(world.journal.forecasts)
    assert world.run("daily", "--date", "2027-01-11") == 0
    issued = {row["fixture_id"] for row in world.journal.forecasts[before:] if row["forecast_role"] == "champion"}
    assert issued == world.ids("2027-01-11") and _name(open_time) in world.message


def test_an_exception_takes_effect_in_an_operation_without_a_download(world, monkeypatch):
    """The same read of the list then says something new about a game: the later record is the newer one."""
    _ordinary(world, "2027-01-08", "2027-01-09")
    games = world.slate("2027-01-09")
    for game in games:
        game.fields = {"status_state": "in_progress"}
    world.daily("2027-01-10")
    for game in games:
        monkeypatch.setitem(current_data.SCHEDULE_EXCEPTIONS, (game.day, frozenset({game.home, game.away})), "cancelled")
    assert world.run("rebuild") == 0
    states = {row["fixture_id"]: row["fixture_state"] for row in world.journal.fixtures}
    assert {states[_key(game)] for game in games} == {"canceled"} and world.status == "Success", world.message


def test_a_rejected_typed_score_is_never_taken_up_again_by_itself(world):
    """Typed four hours after tipoff, it does not count for an unfinished game, so each import would record it anew."""
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-09")[-1]
    assert world.at("2027-01-10T05:30").run("rebuild") == 0
    _type_score(world, game, 88, 131)
    assert world.run("manual") == 0 and world.results()[_key(game)]["home_score"] == 88
    world.daily("2027-01-10")
    _resolve(world, "api")
    game.fields = {"status_state": "in_progress"}
    for day in ("2027-01-11", "2027-01-12"):
        world.daily(day)
        assert _key(game) not in world.results() and "took back its final score" in world.message
        assert _name(game) in world.message and _cutoff(world) == "2027-01-08"
    _type_score(world, game, 97, 95)  # The maintainer types the right one now, and that counts.
    world.daily("2027-01-13")
    assert world.results()[_key(game)]["home_score"] == 97 and world.status == "Success", world.message


def test_every_missing_game_gets_its_turn(world):
    _ordinary(world, "2027-01-08", "2027-01-10")
    gone = [game for day in _days("2027-01-08", "2027-01-10") for game in world.slate(day)][:14]
    for game in gone:
        game.listed, world.lookup[game.number] = False, "BALLDONTLIE Games returned HTTP 404"
    assert world.daily("2027-01-11") == world.ids("2027-01-11")
    first, world.asked = world.asked, []
    assert len(first) == 12
    assert world.daily("2027-01-12") == world.ids("2027-01-12")
    assert set(world.asked[:2]) == {game.number for game in gone} - set(first) and len(world.asked) == 12


def test_a_pause_asked_for_by_the_provider_costs_no_forecast(world, monkeypatch):
    """Waiting for it would make the schedule too old for the forecasts of every game."""
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-09")[-1]
    game.listed = False
    monkeypatch.setattr(daily_forecast, "request_wait", lambda: timedelta(minutes=4))
    assert world.daily("2027-01-10") == world.ids("2027-01-10") and world.asked == []
    assert _name(game) in world.message and "asked for by its ID at the next update" in world.message
    monkeypatch.setattr(daily_forecast, "request_wait", timedelta)
    assert world.daily("2027-01-11") == world.ids("2027-01-11") and world.asked == [game.number]
    assert _key(game) in world.results() and _cutoff(world) == "2027-01-10"


# --- Found by the second independent review --------------------------------------------------------------------------


@pytest.mark.parametrize("how", ["in_progress", "missing"])
@pytest.mark.parametrize("decided", [True, False], ids=["decided", "open"])
def test_a_final_taken_back_a_second_time_is_a_new_question(world, how, decided):
    """A score typed after the first time answered that one only: the provider has repeated its own since."""
    _ordinary(world, "2027-01-08", "2027-01-10")
    game = world.slate("2027-01-09")[-1]
    game.fields = {"status_state": "in_progress"}
    world.daily("2027-01-11")
    _type_score(world, game, 97, 95)
    assert world.run("manual") == 0 and world.results()[_key(game)]["home_score"] == 97
    game.fields, game.listed, world.lookup = {}, True, {}
    world.daily("2027-01-12")
    assert _key(game) not in world.results()
    if decided:
        _resolve(world, "api")
    _withdraw(world, game, how)
    for hour in (17, 18):
        world.daily("2027-01-13", hour=hour)
        assert _key(game) not in world.results() and _name(game) in world.message and _cutoff(world) == "2027-01-08"
    _resolve(world, "manual")
    assert world.results()[_key(game)]["home_score"] == 97
    # The same again: the earlier decision answers nothing said after it.
    game.fields, game.listed, world.lookup = {}, True, {}
    world.daily("2027-01-14")
    if not decided:
        _resolve(world, "api")
    assert _key(game) in world.results() and world.results()[_key(game)]["home_score"] != 97
    _withdraw(world, game, how)
    world.daily("2027-01-15")
    assert _key(game) not in world.results() and len(world.table("result_conflicts.csv")) == 1


def test_a_game_known_only_from_its_own_request_is_asked_for_until_it_is_settled(world):
    """Also when its date is older than the days that every update reads again."""
    _ordinary(world, "2027-01-08", "2027-01-08")
    game = world.slate("2027-01-09")[-1]
    world.daily("2027-01-09")
    game.listed, world.lookup[game.number] = False, {"status_state": "in_progress"}
    for number, day in enumerate(_days("2027-01-10", "2027-01-18"), start=1):
        assert world.daily(day) == world.ids(day)
        assert len(world.asked) == number and _name(game) in world.message and _cutoff(world) == "2027-01-08"
    world.lookup = {}
    world.daily("2027-01-19")
    assert _key(game) in world.results() and _cutoff(world) == "2027-01-18"


@pytest.mark.parametrize("state", ["postponed", "canceled", "abandoned"])
def test_a_game_called_off_after_its_forecast_is_named_once(world, state):
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-09")[-1]
    game.fields = {"status_state": state, "postponed": state == "postponed"}
    assert world.daily("2027-01-10") == world.ids("2027-01-10")
    assert f"{_name(game)} was {'postponed' if state == 'postponed' else 'called off'}" in world.message
    _ordinary(world, "2027-01-11", "2027-01-11")
    assert _name(game) not in world.message and _cutoff(world) == "2027-01-10"


def test_what_is_said_once_is_not_lost_with_an_update_that_fails(world, monkeypatch):
    _ordinary(world, "2027-01-08", "2027-01-10")
    changed, taken_back, moved = world.slate("2027-01-09")[:3]
    changed.fields = {"home_team_score": sum(world.score(changed)[0]) + 1}
    taken_back.fields = {"status_state": "postponed", "postponed": True}
    old = _name(moved)
    world.move(moved, "2027-01-14")
    with monkeypatch.context() as patch:
        patch.setattr(daily_forecast, "build_elo_history", lambda *_args, **_kwargs: _raise(OSError("disk full")))
        world.at("2027-01-11T17:00")
        assert world.run() == 1
    assert world.daily("2027-01-11", hour=18) == world.ids("2027-01-11")
    assert f"{_name(changed)}: the provider changed this final" in world.message
    assert f"{_name(taken_back)} had a result and is now listed as postponed" in world.message
    assert f"{old} was moved to 2027-01-14" in world.message and world.status == "Review"
    _ordinary(world, "2027-01-12", "2027-01-12")
    assert not any(text in world.message for text in (_name(changed), _name(taken_back), old))


def _raise(error):
    raise error


def test_after_midnight_the_forecasts_wait_for_games_still_being_played(world):
    """An ordinary night on the West Coast: a forecast without its results would be the one that is evaluated."""
    _ordinary(world, "2027-01-08", "2027-01-10")
    late, hanging = world.slate("2027-01-10")[:2]
    late.tip, hanging.tip = (datetime.fromisoformat(f"2027-01-{moment}:00:00+00:00") for moment in ("11T03", "10T20"))
    hanging.fields = {"status_state": "in_progress"}
    before = len(world.journal.forecasts)
    world.at("2027-01-11T05:10")
    assert world.run() == 0 and len(world.journal.forecasts) == before
    assert world.message.count(f"1 earlier NBA result is pending: {_name(late)}") == 1 and world.status == "Review"
    assert _name(hanging) in world.message
    world.at("2027-01-11T07:00")  # The late one is over. The other hangs since the afternoon and holds nothing back.
    assert world.run() == 0
    issued = {row["fixture_id"] for row in world.journal.forecasts[before:] if row["forecast_role"] == "champion"}
    assert issued == world.ids("2027-01-11") and "pending" not in world.message and _name(hanging) in world.message


def test_a_result_without_a_tipoff_leaves_its_forecast_without_a_grade(world):
    """Moved to a day without a time, then played on its first date after all, still without a time."""
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-10")[-1]
    for other in world.slate("2027-01-09"):
        other.tip -= timedelta(hours=2)
    world.at("2027-01-10T04:30")
    assert world.run("daily", "--date", "2027-01-10") == 0
    day = game.day
    game.day, game.fields = date(2027, 1, 12), {"datetime": None, "status_state": "scheduled"}
    assert world.daily("2027-01-10") == world.ids("2027-01-10")
    game.day, game.fields = day, {"datetime": None}
    for later in ("2027-01-11", "2027-01-12"):
        assert world.daily(later) == world.ids(later)
        assert world.results()[_key(game)]["tipoff_utc"] is None and _cutoff(world) == str(day + (date.fromisoformat(
            later) - date(2027, 1, 11)))
    rows = [row for row in world.table("forecast_journal.csv") if row["fixture_id"] == _key(game)]
    assert rows and {(row["result_status"], row["actual_margin"], row["selected_for_metrics"]) for row in rows} == {
        ("fixture_revised", "", "0")}
    assert world.run("rebuild") == 0


def test_a_refresh_of_later_days_leaves_no_hole_in_the_season(world, monkeypatch):
    """The days between are read too: training would pass over games that nobody has ever seen."""
    _ordinary(world, "2027-01-07", "2027-01-07")
    for game in world.slate("2027-01-08"):
        game.tip = datetime.fromisoformat("2027-01-09T00:00:00+00:00")
    world.at("2027-01-09T04:30")
    assert world.run() == 0 and "2027-01-08" in {row["game_date"] for row in world.results().values()}
    monkeypatch.setattr(daily_forecast, "refresh_ranges", lambda first, last, _upper: [(2027, first, last)])
    world.at("2027-01-12T17:00")
    request = world.path / "request.json"
    request.write_text(json.dumps({"format": app_inputs.FORMAT, "operation": "force",
                                   "values": {"refresh_start": "2027-01-11", "refresh_end": "2027-01-11"}}))
    assert world.run("force", "--request", str(request)) == 0, world.output
    assert {row["game_date"] for row in world.results().values()} >= set(_days("2027-01-08", "2027-01-11"))
    assert _cutoff(world) == "2027-01-11"


def test_one_team_twice_on_a_date_is_named(world):
    """No team plays twice a day, so one of the two games is wrong. Nobody can say which, so both stay as listed."""
    _ordinary(world, "2027-01-08", "2027-01-09")
    first, second = world.slate("2027-01-10")[:2]
    second.home = first.home
    assert world.daily("2027-01-10") == world.ids("2027-01-10")
    assert f"{first.home} is listed twice on 2027-01-10" in world.message and world.status == "Review"
    assert _name(first) in world.message and _name(second) in world.message
    world.daily("2027-01-12")
    _ordinary(world, "2027-01-17", "2027-01-17")  # The date is no longer read, so nothing new can be said.


def test_a_known_game_with_a_team_from_outside_the_nba_is_asked_for_by_itself(world):
    """Its row says nothing about the game, so it counts as missing. A game that was never known needs no word."""
    _ordinary(world, "2027-01-08", "2027-01-08")
    game = world.slate("2027-01-09")[-1]
    world.daily("2027-01-09")
    game.fields = {"home_team": {"id": 3700, "abbreviation": "RMB", "full_name": "Real Madrid"}}
    for number, day in enumerate(_days("2027-01-10", "2027-01-17"), start=1):
        assert world.daily(day) == world.ids(day)
        assert len(world.asked) == number and _name(game) in world.message and _cutoff(world) == "2027-01-08"
    game.fields = {}
    world.daily("2027-01-18")
    assert _key(game) in world.results() and _cutoff(world) == "2027-01-17" and world.status == "Success"


def test_the_same_final_under_two_dates_is_named(world):
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-09")[-1]
    copy = world.add(date(2027, 1, 10), game.home, game.away, number=9000)
    copy.seed = game.seed
    for other in world.slate("2027-01-10"):
        if other is not copy and {other.home, other.away} & {game.home, game.away}:
            other.listed = False
    world.daily("2027-01-11")
    assert world.status == "Review" and f"{_name(game)} and {_name(copy)} have the same final score" in world.message


def test_a_score_typed_late_for_a_missing_game_is_compared_for_a_week(world):
    """The week counts from the day it was typed, also when the date of the game is no longer read by then."""
    _ordinary(world, "2027-01-05", "2027-01-05")
    game = world.slate("2027-01-06")[-1]
    world.daily("2027-01-06")
    game.listed, world.lookup[game.number] = False, "BALLDONTLIE Games returned HTTP 404"
    for day in _days("2027-01-07", "2027-01-12"):
        world.daily(day)
    _type_score(world, game, 101, 99)
    assert world.run("manual") == 0 and world.results()[_key(game)]["home_score"] == 101
    asked = []
    for day in _days("2027-01-13", "2027-01-20"):
        before = len(world.asked)
        _ordinary(world, day, day)
        asked.append(len(world.asked) - before)
    assert asked == [1] * 7 + [0]


def test_a_newer_reading_in_the_journal_leaves_out_that_game_only(world, monkeypatch):
    """Force Refresh recorded a new tipoff and failed; a Daily Update just after it still uses the older read."""
    _ordinary(world, "2027-01-08", "2027-01-10")
    game = world.slate("2027-01-10")[-1]
    game.tip += timedelta(minutes=30)
    monkeypatch.setattr(daily_forecast, "refresh_ranges", lambda first, last, _upper: [(2027, first, last)])
    request = world.path / "request.json"
    request.write_text(json.dumps({"format": app_inputs.FORMAT, "operation": "force",
                                   "values": {"refresh_start": "2027-01-10", "refresh_end": "2027-01-10"}}))
    with monkeypatch.context() as patch:
        patch.setattr(daily_forecast, "build_elo_history", lambda *_args, **_kwargs: _raise(OSError("disk full")))
        world.at("2027-01-10T17:01")
        assert world.run("force", "--request", str(request)) == 1
    world.at("2027-01-10T17:03")
    assert world.run() == 0
    issued = {row["fixture_id"] for row in world.table("daily_forecasts.csv") if row["fixture_id"]}
    assert issued == world.ids("2027-01-10", game) and world.status == "Review"
    assert f"{_name(game)} is left out: a newer reading" in world.message
    world.at("2027-01-10T17:08")
    assert world.run() == 0 and world.status == "Success"
    assert world.journal.forecasts[-1]["generated_at_utc"] > "2027-01-10T17:08" and _name(game) not in world.message


@pytest.mark.parametrize("row", [None, [], "ATL", 7])
def test_a_row_that_is_no_game_at_all_stops_nothing(world, row):
    _ordinary(world, "2027-01-08", "2027-01-09")
    world.odd_rows = [row]
    assert world.daily("2027-01-10") == world.ids("2027-01-10")
    assert world.status == "Review" and "cannot be read" in world.message
    world.odd_rows = []
    _ordinary(world, "2027-01-11", "2027-01-11")
    assert _cutoff(world) == "2027-01-10"


def test_data_status_names_every_game_that_was_called_off_or_moved(world):
    """The status line has room for six. The page has it for all."""
    _ordinary(world, "2027-01-08", "2027-01-09")
    today, earlier = world.slate("2027-01-10"), world.slate("2027-01-09")
    for game in today:
        game.fields = {"status_state": "postponed", "postponed": True}
    names = [*map(_name, today), *map(_name, earlier)]
    for game in earlier:
        world.move(game, "2027-01-20")
    assert world.daily("2027-01-10") == set() and "4 more games, see Data status" in world.message
    status = {row["item"]: row["value"] for row in world.table("control_status.csv")}
    assert all(name in status["Games Changed"] for name in names) and "Games To Check" not in status
    world.daily("2027-01-11")
    assert "Games Changed" not in {row["item"] for row in world.table("control_status.csv")}


@pytest.mark.parametrize("tipoff", [None, "2027-01-10T05:00:00Z", "2027-01-08T01:00:00Z"], ids=["none", "midnight", "earlier"])
def test_a_final_of_today_without_a_valid_tipoff_waits_for_the_end_of_its_date(world, tipoff):
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-10")[-1]
    game.fields = {"datetime": tipoff, "status_state": "final", "home_team_score": 101, "visitor_team_score": 99}
    assert world.daily("2027-01-10") == world.ids("2027-01-10", game)
    assert _key(game) not in world.results()
    assert world.status == "Review" and f"{_name(game)} is left out: the provider gives its status as final" in world.message
    _ordinary(world, "2027-01-11", "2027-01-11")
    assert world.results()[_key(game)]["home_score"] == 101


def test_a_game_of_today_with_a_recorded_exception_is_named(world, monkeypatch):
    _ordinary(world, "2027-01-08", "2027-01-09")
    game = world.slate("2027-01-10")[-1]
    monkeypatch.setitem(current_data.SCHEDULE_EXCEPTIONS, (game.day, frozenset({game.home, game.away})), "moved")
    assert world.daily("2027-01-10") == world.ids("2027-01-10", game)
    assert f"{_name(game)} is left out: recorded in SCHEDULE_EXCEPTIONS" in world.message and world.status == "Success"


def test_an_error_nobody_expected_is_recorded_as_an_error(world, monkeypatch):
    """Data status must not keep the status of an earlier run when an update dies."""
    _ordinary(world, "2027-01-08", "2027-01-08")
    with monkeypatch.context() as patch:
        patch.setattr(daily_forecast, "build_elo_history", lambda *_args, **_kwargs: _raise(TypeError("no tipoff")))
        world.at("2027-01-09T17:00")
        assert world.run() == 1
    assert world.status == "Error" and world.message == "Unexpected error, TypeError: no tipoff"
    assert "Traceback" in world.output and "build_elo_history" in world.output
    assert world.daily("2027-01-09", hour=18) == world.ids("2027-01-09") and world.status == "Success"
