"""One game that is missing, moved, unfinished or without a tipoff never stops the others.

Every test plays whole Daily Updates before, during and after the problem, with an ensemble Candidate being counted.
"""

from datetime import date, datetime, timedelta

import pytest
from season_world import CANDIDATE, SeasonWorld

from nba_win_estimator import current_data, forecast_ledger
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
    game.day, game.tip = date(2027, 1, 16), game.tip + timedelta(days=2)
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
    game.day, game.tip = date(2027, 1, 15), game.tip + timedelta(days=6)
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
    game.day, game.tip = date(2027, 1, 15), game.tip + timedelta(days=6)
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
    game.day, game.tip = date(2027, 1, 19), datetime.fromisoformat("2027-01-20T00:00:00+00:00")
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
        assert ("earlier NBA results are pending" in world.message) == (not forecast)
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
