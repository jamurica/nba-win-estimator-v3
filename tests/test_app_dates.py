"""The date rule of the Inputs and Today pages: current dates first, older dates in the archive."""

from datetime import datetime

from nba_win_estimator.app.dates import date_label, newest_first, split_dates

MONDAY, TUESDAY, WEDNESDAY = "2026-01-12", "2026-01-13", "2026-01-14"


def _game(day: str, tipoff: str) -> dict:
    return {"game_date": day, "tipoff_utc": tipoff}


# Tipoffs of a Tuesday slate: 7 pm and 10 pm US Eastern, which are 1 am and 4 am on Wednesday in Poland.
EARLY, LATE = _game(TUESDAY, "2026-01-14T00:00:00+00:00"), _game(TUESDAY, "2026-01-14T03:00:00+00:00")
PAST = _game(MONDAY, "2026-01-13T00:30:00+00:00")
NEXT = _game(WEDNESDAY, "2026-01-15T00:00:00+00:00")


def _split(moment: str, *games: dict) -> tuple[list[str], list[str]]:
    return split_dates(games, datetime.fromisoformat(moment))


def test_games_today_and_tomorrow_open_on_today():
    assert _split("2026-01-13T18:00:00+00:00", PAST, NEXT, LATE, EARLY) == ([TUESDAY, WEDNESDAY], [MONDAY])


def test_today_stays_the_default_until_its_last_game_tips_off():
    assert _split("2026-01-14T01:00:00+00:00", PAST, EARLY, LATE, NEXT)[0] == [TUESDAY, WEDNESDAY]
    # At its tipoff a game has started: tomorrow becomes the default, today stays a current date.
    assert _split("2026-01-14T03:00:00+00:00", PAST, EARLY, LATE, NEXT) == ([WEDNESDAY, TUESDAY], [MONDAY])
    assert _split("2026-01-14T03:00:00+00:00", PAST, EARLY, LATE) == ([TUESDAY], [MONDAY])


def test_a_day_without_games_opens_on_the_next_date_with_one():
    assert _split("2026-01-13T18:00:00+00:00", PAST, NEXT) == ([WEDNESDAY], [MONDAY])
    # A later date with a game still to come is current as well.
    assert _split("2026-01-12T12:00:00+00:00", NEXT) == ([WEDNESDAY], [])


def test_only_past_dates_leave_no_current_date_and_the_newest_first():
    older = _game("2026-01-10", "2026-01-11T00:00:00+00:00")
    assert _split("2026-01-16T18:00:00+00:00", older, NEXT, PAST) == ([], [WEDNESDAY, MONDAY, "2026-01-10"])
    assert _split("2026-01-16T18:00:00+00:00") == ([], [])


def test_a_tipoff_after_midnight_in_poland_belongs_to_the_nba_date():
    # 00:30 on Wednesday in Poland is still Tuesday in the NBA: the slate has not started.
    moment = datetime.fromisoformat("2026-01-13T23:30:00+00:00")
    poland = [{"game_date": TUESDAY, "tipoff_pl": "2026-01-14T01:00:00"}, PAST]
    assert split_dates(poland, moment) == ([TUESDAY], [MONDAY])
    assert date_label(TUESDAY, moment) == "2026-01-13 (today)"
    assert date_label(WEDNESDAY, moment) == "2026-01-14 (tomorrow)"
    assert date_label(MONDAY, moment) == MONDAY
    # A minute after 1 am in Poland the game has started, and Tuesday is still NBA today.
    later = [*poland, NEXT]
    assert split_dates(later, datetime.fromisoformat("2026-01-14T00:01:00+00:00"))[0] == [WEDNESDAY, TUESDAY]


def test_a_date_without_a_game_or_tipoff_is_listed_but_never_the_default():
    status = {"row_type": "status", "game_date": TUESDAY}
    assert _split("2026-01-13T18:00:00+00:00", status, NEXT) == ([WEDNESDAY, TUESDAY], [])
    assert _split("2026-01-13T18:00:00+00:00", {**status, "tipoff_pl": "soon"}, {"game_date": None}) == ([TUESDAY], [])


def test_newest_first_keeps_the_order_within_a_date():
    rows = [{"game_date": MONDAY, "id": 1}, {"game_date": TUESDAY, "id": 2}, {"game_date": TUESDAY, "id": 3}]
    assert [row["id"] for row in newest_first(rows)] == [2, 3, 1]
