"""When a team is expected to hand in its injury report for a game, by the rules of the NBA. No network, no Streamlit.

Source: https://www.nba.com/injury-report, season 2026-27, read on 2027-01-02. On the day of a game a team reports

- between 11 a.m. and 1 p.m. local time;
- between 8 and 10 a.m. local time when the game begins at 5 p.m. local time or earlier;
- by 1 p.m. local time on the second day of a back-to-back, also when that game begins early.

The page does not say whose local time is meant. So the time is worked out for the home cities of both teams, each by its
own clock, and the later one counts. The place of a game on a neutral court changes nothing. Teams are often late, so this
is an *expected* time and never a promise. The page also names 5 p.m. of the day before; that is not used here.
"""

from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .team_strength import CITIES

REPORT_BY = time(13)
EARLY_REPORT_BY, EARLY_GAME = time(10), time(17)
NEAR = timedelta(minutes=90)  # From here on I look myself, whatever was expected.
NOT_PLAYED = ("postponed", "canceled", "abandoned")


def expected(day: date, tipoff: datetime, home: str, away: str, *, second_day: bool = False) -> datetime:
    """The end of the time in which a team of this game should report. ``day`` is the NBA date, and ``second_day`` says
    whether the team also played on the date before."""
    ends = []
    for team in (home, away):
        zone = ZoneInfo(CITIES[team][2])
        early = tipoff <= datetime.combine(day, EARLY_GAME, zone)
        ends.append(datetime.combine(day, EARLY_REPORT_BY if early and not second_day else REPORT_BY, zone).astimezone(UTC))
    return max(ends)


def needs_me(now: datetime, tipoff: datetime, by: datetime) -> bool:
    """Whether the report is overdue, or the game so near that waiting is no longer wise."""
    return now >= by or tipoff - now <= NEAR


def played_before(day: date, games: Iterable[Mapping]) -> frozenset[str]:
    """The teams with a game on the date before, by the games that the program knows."""
    before = (day - timedelta(days=1)).isoformat()
    return frozenset(str(game[f"{side}_team_id"]) for game in games
                     if game.get("game_date") == before and game.get("fixture_state") not in NOT_PLAYED for side in ("home", "away"))
