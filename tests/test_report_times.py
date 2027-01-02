"""When a report is expected, and whether I wait for a team or look myself."""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from nba_win_estimator import app_inputs, report_times
from nba_win_estimator.injury_report import EMPTY, SUBMITTED, WAITING
from nba_win_estimator.report_store import Taken
from nba_win_estimator.teams import TEAM_IDS

waits = pytest.importorskip("nba_win_estimator.app.report_waits", reason="needs the extra app")

DAY = date(2027, 1, 12)
POLAND = ZoneInfo("Europe/Warsaw")
EAST, CENTRAL, MOUNTAIN, PACIFIC = map(ZoneInfo, ("America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles"))


def tip(hour, minute=0, zone=EAST, day=DAY):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone)


def poland(home, away, tipoff, *, day=DAY, second_day=False):
    return f"{report_times.expected(day, tipoff, home, away, second_day=second_day).astimezone(POLAND):%d %H:%M}"


@pytest.mark.parametrize(("home", "away", "tipoff", "by"), [
    ("BOS", "NYK", tip(19), "12 19:00"),
    ("BOS", "CHI", tip(19), "12 20:00"),  # The later one of the two cities, also when it is the visitor's.
    ("DEN", "DAL", tip(19, zone=MOUNTAIN), "12 21:00"),
    ("LAL", "BOS", tip(19, zone=PACIFIC), "12 22:00"),
    ("PHX", "DEN", tip(19, zone=MOUNTAIN), "12 21:00"),
])
def test_four_time_zones(home, away, tipoff, by):
    assert poland(home, away, tipoff) == by


def test_an_early_game_is_due_early():
    assert poland("NYK", "BOS", tip(15)) == "12 16:00"
    assert poland("NYK", "BOS", tip(17)) == "12 16:00" and poland("NYK", "BOS", tip(17, 1)) == "12 19:00"
    assert poland("LAL", "GSW", tip(12, 30, PACIFIC)) == "12 19:00"
    assert poland("NYK", "LAL", tip(19)) == "12 19:00"  # 4 p.m. in Los Angeles: 10 a.m. there is 1 p.m. in New York.


def test_the_second_day_of_a_back_to_back_has_its_own_time():
    assert poland("NYK", "BOS", tip(15), second_day=True) == "12 19:00"
    assert poland("NYK", "BOS", tip(19), second_day=True) == "12 19:00"
    games = [{"game_date": "2027-01-11", "home_team_id": "NYK", "away_team_id": "MIA"},
             {"game_date": "2027-01-11", "home_team_id": "BOS", "away_team_id": "LAL", "fixture_state": "postponed"},
             {"game_date": "2027-01-10", "home_team_id": "CHI", "away_team_id": "DET"}]
    assert report_times.played_before(DAY, games) == {"NYK", "MIA"}


def test_a_neutral_court_uses_the_home_cities_of_both_teams():
    berlin = tip(20, zone=ZoneInfo("Europe/Berlin"))  # 2 p.m. in Orlando and 1 p.m. in Memphis, so 10 a.m. counts.
    assert poland("ORL", "MEM", berlin) == "12 17:00"


@pytest.mark.parametrize(("day", "by"), [
    (date(2027, 3, 13), "13 19:00"), (date(2027, 3, 14), "14 18:00"), (date(2027, 3, 27), "27 18:00"), (date(2027, 3, 28), "28 19:00"),
    (date(2026, 10, 24), "24 19:00"), (date(2026, 10, 25), "25 18:00"), (date(2026, 10, 31), "31 18:00"), (date(2026, 11, 1), "01 19:00"),
])
def test_both_changes_to_summer_and_winter_time(day, by):
    assert poland("NYK", "BOS", tip(19, day=day), day=day) == by


def test_a_game_after_midnight_belongs_to_its_own_date():
    late = tip(0, 30, day=date(2027, 1, 13))  # Half past midnight in New York, still the NBA date of the 12th.
    assert poland("LAL", "NYK", late) == "12 22:00"


def test_every_team_has_a_city():
    assert set(report_times.CITIES) >= TEAM_IDS


# --- Wait or act -----------------------------------------------------------------------------------------------

GAMES = [{"fixture_id": "G1", "home_team_id": "CHI", "away_team_id": "MIA", "tipoff_utc": tip(20).astimezone(UTC).isoformat()},
         {"fixture_id": "G2", "home_team_id": "LAL", "away_team_id": "BOS", "tipoff_utc": tip(22).astimezone(UTC).isoformat()}]


def pl(hour, minute=0, day=12):
    return datetime(2027, 1, day, hour, minute, tzinfo=POLAND)


def see(now, *, states=None, at=None, done=(), **more):
    found = waits.teams("2027-01-12", GAMES, now, states=states, at=at, done=lambda game, side: game[f"{side}_team_id"] in done, **more)
    return {one.team: one for one in found}


def test_without_a_report_i_wait_until_the_expected_time():
    found = see(pl(18))
    assert list(found) == ["MIA", "CHI", "BOS", "LAL"] and not any(one.needs_me for one in found.values())
    assert found["CHI"].text == "no report read yet, expected by 20:00."
    assert waits.expected_range(list(found.values()), pl(18)) == (
        "No report of this date is read yet. The teams are expected to submit by 20:00, the last one by 22:00.")


def test_what_is_overdue_stands_first():
    found = see(pl(21), states={"MIA": SUBMITTED, "CHI": WAITING, "BOS": WAITING, "LAL": EMPTY}, at=pl(18, 30), done={"MIA"})
    assert [(one.team, one.needs_me) for one in found.values()] == [("CHI", True), ("BOS", False), ("LAL", False)]
    assert found["CHI"].text == "not submitted in the report of 18:30, it was expected by 20:00. Read a newer report, or check by hand."
    assert found["LAL"].text == "without any player in the report of 18:30, expected by 22:00."


def test_right_after_a_report_without_the_team_only_my_own_look_is_left():
    assert see(pl(20, 10), states={"CHI": WAITING}, at=pl(20, 5))["CHI"].text.endswith("it was expected by 20:00. Check by hand.")


def test_exactly_at_the_expected_time_and_exactly_ninety_minutes_before():
    assert not see(pl(19, 59))["CHI"].needs_me and see(pl(20))["CHI"].needs_me
    early = [{**GAMES[0], "home_team_id": "LAL", "away_team_id": "GSW", "tipoff_utc": tip(17, 1, PACIFIC).isoformat()}]
    at = tip(17, 1, PACIFIC)
    look = lambda now: waits.teams("2027-01-12", early, now, states=None, at=None, done=lambda *_: False, before=frozenset())[0]  # noqa: E731
    assert look(at - timedelta(minutes=90)).needs_me
    noon = [{**GAMES[0], "home_team_id": "NYK", "away_team_id": "BOS", "tipoff_utc": tip(13).isoformat()}]  # Second day: due at the start itself.
    look = lambda now: waits.teams("2027-01-12", noon, now, states=None, at=None, done=lambda *_: False, before=frozenset({"NYK"}))  # noqa: E731
    mine = {one.team: one for one in look(tip(11, 29))}
    assert mine["BOS"].needs_me and not mine["NYK"].needs_me
    near = {one.team: one for one in look(tip(11, 30))}["NYK"]
    assert near.needs_me and near.text == "no report read yet, expected by 19:00 and the game starts at 19:00. Read the report, or check by hand."


def test_after_midnight_in_poland_the_expected_time_keeps_its_date():
    assert see(pl(1, 30, 13), states={"LAL": WAITING}, at=pl(21), done={"CHI", "MIA", "BOS"})["LAL"].text.startswith(
        "not submitted in the report of 21:00 on 12 January, it was expected by 22:00 on 12 January")


def test_a_game_that_began_and_a_checked_team_ask_for_nothing():
    assert set(see(pl(3, 0, 13))) == {"BOS", "LAL"}
    assert see(pl(21), done={"MIA", "CHI", "BOS", "LAL"}) == {}


def test_a_team_in_the_report_that_is_not_saved_as_checked_needs_me():
    one = see(pl(18, 40), states={"CHI": "open"}, at=pl(18, 30))["CHI"]
    assert one.needs_me and one.text == ("named in the report of 18:30, but it is not saved as checked. "
                                         "Read that report again and answer its question, or check by hand.")


def test_a_team_that_the_report_does_not_name_is_not_taken_for_submitted():
    assert see(pl(18, 40), states={}, at=pl(18, 30))["CHI"].text == "not submitted in the report of 18:30, expected by 20:00."


def test_a_newer_report_is_worth_reading_from_the_first_expected_time_on():
    found = list(see(pl(18), states={}, at=pl(17), done={"MIA"}).values())
    assert waits.read_again(found, pl(18)) == "A newer report is worth reading from 20:00 on: CHI is expected by then."
    assert waits.read_again(see(pl(23), states={}, at=pl(17)).values(), pl(23)) == ""


def test_the_last_report_of_the_date_counts():
    taken = [Taken("2027-01-12", pl(16), pl(16), {"teams": {"CHI": WAITING}}), Taken("2027-01-12", pl(19), pl(19), {"teams": {"CHI": SUBMITTED}}),
             Taken("2027-01-13", pl(20), pl(20), {"teams": {}})]
    assert waits.of_report(taken, "2027-01-12") == ({"CHI": SUBMITTED}, pl(19)) and waits.of_report((), "2027-01-12") == (None, None)


# --- The links ---------------------------------------------------------------------------------------------------


def test_the_links_follow_the_team_and_can_be_emptied():
    settings = app_inputs.empty_settings()
    assert app_inputs.hand_links(settings, "UTA") == [
        ("espn.com", "https://www.espn.com/nba/team/injuries/_/name/utah"), ("sofascore.com", "https://www.sofascore.com/")]
    settings["app"].update(hand_link_1="", hand_link_2="")
    assert app_inputs.hand_links(settings, "UTA") == []


def test_a_link_must_be_https(tmp_path):
    settings = app_inputs.empty_settings()
    settings["app"]["hand_link_1"] = "http://example.org"
    with pytest.raises(app_inputs.InputError, match="checking by hand must be an https"):
        app_inputs.save_settings(tmp_path, settings)
    settings["app"]["hand_link_1"] = " "
    app_inputs.save_settings(tmp_path, settings)
    assert app_inputs.load_settings(tmp_path)["app"] == {"injury_report_url": None, "hand_link_1": "", "hand_link_2": None}
