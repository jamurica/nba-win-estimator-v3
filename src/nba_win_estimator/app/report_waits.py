"""The teams of an evening without a complete injury report: which I wait for, and which need me now.

Nothing here draws or saves. A team with a flag, saved or in the journal, asks for nothing: I checked it, or a report did.
Every other team of a game to come is one of two things. *Wait*: its report is expected by a time that is still to come.
*Needs you*: that time has passed, or the game starts within 90 minutes. The expected time comes from ``report_times``.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from nba_win_estimator import report_times
from nba_win_estimator.app import input_rows
from nba_win_estimator.current_data import utc_datetime
from nba_win_estimator.injury_report import EMPTY, SUBMITTED
from nba_win_estimator.player_status import SIDES
from nba_win_estimator.report_store import Taken
from nba_win_estimator.v40_daily_view import WARSAW

WAIT, NEEDS = "Wait", "Needs you"
NEEDS_BADGE, WAIT_BADGE = f":orange-badge[:material/priority_high: {NEEDS}]", f":gray-badge[:material/hourglass_empty: {WAIT}]"
FRESH = timedelta(minutes=30)  # A report this old may have a newer one that names the team.
IN_IT = (SUBMITTED, "looked", "open")  # The report has the team, and still it is not saved as checked.


def clock(moment: datetime, now: datetime) -> str:
    """A time in Poland, with its date when that is not today."""
    local = moment.astimezone(WARSAW)
    return f"{local:%H:%M}" + ("" if local.date() == now.astimezone(WARSAW).date() else f" on {local.day} {local:%B}")


@dataclass(frozen=True, slots=True)
class Waiting:
    """One team without a complete report."""

    fixture_id: str
    side: str
    team: str
    game: str
    by: datetime  # When its report is expected.
    needs_me: bool
    why: str  # What is known of its report.
    when: str  # The expected time, and the start of the game when that is near.
    advice: str = ""  # What to do now.

    @property
    def badge(self) -> str:
        return NEEDS_BADGE if self.needs_me else WAIT_BADGE

    @property
    def text(self) -> str:
        return f"{self.why}, {self.when}." + (f" {self.advice}." if self.advice else "")


def teams(day: str, games: Iterable[Mapping], now: datetime, *, states: Mapping[str, str] | None, at: datetime | None,
          done: Callable[[Mapping, str], bool], before: frozenset[str] = frozenset()) -> list[Waiting]:
    """The teams that are not checked, those that need me first. ``states`` says how the report of the time ``at`` had each
    team, and is None when none was read. ``done`` tells a team with a flag. ``before`` played on the date before."""
    found = []
    for game in games:
        if not input_rows.ahead(game, now):
            continue
        tipoff, home, away = utc_datetime(str(game["tipoff_utc"])), game["home_team_id"], game["away_team_id"]
        for side in reversed(SIDES):  # The away team first, as in the report.
            if done(game, side):
                continue
            team = game[f"{side}_team_id"]
            by = report_times.expected(date.fromisoformat(day), tipoff, home, away, second_day=team in before)
            state = None if states is None else states.get(team, "")
            inside = state in IN_IT  # No other time is expected: the team has reported.
            needs, late = inside or report_times.needs_me(now, tipoff, by), now >= by
            when = [] if inside else [f"{'it was ' if late else ''}expected by {clock(by, now)}"]
            if needs and tipoff - now <= report_times.NEAR:
                when.append(f"and the game starts at {clock(tipoff, now)}")
            found.append(Waiting(game["fixture_id"], side, team, f"{away} @ {home}", by, needs, _why(state, at, now),
                                 " ".join(when) or "but it is not saved as checked", _advice(needs, inside, at, now)))
    return sorted(found, key=lambda one: not one.needs_me)


def _why(state: str | None, at: datetime | None, now: datetime) -> str:
    if state is None or at is None:
        return "no report read yet"
    report = f"the report of {clock(at, now)}"
    return f"named in {report}" if state in IN_IT else f"without any player in {report}" if state == EMPTY else f"not submitted in {report}"


def _advice(needs: bool, inside: bool, at: datetime | None, now: datetime) -> str:
    if not needs:
        return ""
    if inside:
        return "Read that report again and answer its question, or check by hand"
    if at is None:
        return "Read the report, or check by hand"
    return "Read a newer report, or check by hand" if now - at > FRESH else "Check by hand"


def of_report(taken: Sequence[Taken], day: str) -> tuple[Mapping[str, str] | None, datetime | None]:
    """How the last report that I took over for this date had each team, and its time."""
    last = next((one for one in reversed(taken) if one.day == day), None)
    return (last.body["teams"], last.at) if last else (None, None)


def read_again(waiting: Iterable[Waiting], now: datetime) -> str:
    """From when on a newer report is worth a look: the earliest expected time of a team I wait for."""
    waiting = [one for one in waiting if not one.needs_me]
    if not waiting:
        return ""
    first = min(one.by for one in waiting)
    names = ", ".join(one.team for one in waiting if one.by == first)
    return f"A newer report is worth reading from {clock(first, now)} on: {names} {'is' if ',' not in names else 'are'} expected by then."


def expected_range(waiting: Sequence[Waiting], now: datetime) -> str:
    """One sentence for a date without any report: when the reports are expected."""
    if not waiting:
        return ""
    first, last = min(one.by for one in waiting), max(one.by for one in waiting)
    return f"No report of this date is read yet. The teams are expected to submit by {clock(first, now)}" + (
        f", the last one by {clock(last, now)}." if last != first else ".")


def grouped(waiting: Sequence[Waiting]) -> list[str]:
    """One text for each thing that is true of one team or of both teams of a game."""
    found: dict[str, list[str]] = {}
    for one in waiting:
        found.setdefault(f"{one.why}, {one.when}", []).append(one.team)
    return [f"{' and '.join(names)}: {text}" for text, names in found.items()]
