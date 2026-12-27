"""Keep the problem of one game with that game.

A game that is missing from the provider's list, unfinished, unreadable, without a tipoff or not at its neutral site is
left out or marked, and named at every Daily Update until it is settled. The other games get their forecasts. A game
without an accepted result never enters the history, and training stops before its date.

The journal is the memory: it keeps every game that was ever listed, so a game that disappears from a newer read of its
date is noticed, whatever happened to the older read.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from .balldontlie import BallDontLieError, fetch_game
from .current_data import (
    CALENDARS,
    FINAL,
    INACTIVE_STATES,
    NEUTRAL_GAMES,
    RECORDED,
    SCHEDULE_EXCEPTIONS,
    SCHEDULED,
    SUPPORTED_SEASON,
    GameObservation,
    normalize_observation,
    utc_datetime,
    valid_tipoff,
)
from .data import DataValidationError
from .features import Fixture
from .forecast_ledger import (
    API_RESULT,
    MANUAL_RESULT,
    LedgerSnapshot,
    _fixture_record,
    _tipoff,
    manual_opens,
    meeting,
)
from .source_state import TWICE, CurrentSeason, Window, matchup, one_game_per_matchup

UNKNOWN = "unknown"
MAX_QUESTIONS = 12  # Requests for single games in one operation, 15 seconds apart.
QUESTION_TIME = timedelta(minutes=3, seconds=30)  # Since the schedule was read; forecasts need it at most 5 minutes old.
MAX_NEWLY_MISSING = 15  # The games of a full NBA date. A list without more known games than that is incomplete.
ASK_TYPED = timedelta(days=7)  # How long a missing game with a typed score is still asked for, to compare the two.
PLAYING_TIME = timedelta(hours=4)  # From tipoff. A game that takes longer hangs and holds no forecast of the next day back.
LATE_START = timedelta(hours=3)  # From when a game that is still listed as scheduled after its tipoff is named.
MISSING = "is missing from the provider's list"
NEXT_TIME = "it is asked for by its ID at the next update"


class AskLater(DataValidationError):
    """This operation has no more time or requests for single games."""


@dataclass(slots=True)
class GameNotes:
    """What an update says about single games. ``warnings`` ask for a look; ``notes`` only tell what was recorded."""

    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    gaps: list[date] = field(default_factory=list)  # Dates of games without an accepted result.
    playing: list[str] = field(default_factory=list)  # Earlier games still being played, or to be played, as planned.


def game_name(home: str, away: str, day: date | str) -> str:
    return f"{away} @ {home} ({day})"


def _name(row: dict) -> str:
    return game_name(row["home_team_id"], row["away_team_id"], row["game_date"])


def _named(row: GameObservation) -> str:
    return game_name(row.fixture.home_team_id, row.fixture.away_team_id, row.fixture.game_date)


def season_fixtures(snapshot: LedgerSnapshot) -> list[dict]:
    return [row for row in snapshot.fixtures if row["season_end_year"] == SUPPORTED_SEASON]


def unsettled(snapshot: LedgerSnapshot, day: date) -> list[dict]:
    """Games before ``day`` that were to be played and have no accepted result."""
    accepted = {meeting(row) for row in snapshot.results}
    return [row for row in season_fixtures(snapshot) if row["game_date"] < day.isoformat()
            and row["fixture_state"] not in INACTIVE_STATES and meeting(row) not in accepted]


def before_gap[Row](games: Iterable[Row], gaps: Iterable[date]) -> list[Row]:
    """The history for training: everything before the first game without an accepted result."""
    first = min(gaps, default=None)
    return [game for game in games if first is None or game.game_date < first]


# --- Games missing from the provider's list ---------------------------------------------------------------------------


def _observation(row: dict, state: str, observed_at: datetime, sha256: str, problem: str) -> GameObservation:
    fixture = Fixture(row["fixture_id"], row["season_end_year"], date.fromisoformat(row["game_date"]),
                      row["home_team_id"], row["away_team_id"], bool(row["neutral_site"]), row["stage"])
    tipoff = utc_datetime(row["tipoff_utc"]) if row["tipoff_utc"] else None
    return GameObservation(fixture, state, tipoff, observed_at, sha256, problem=problem)


def _missing(season: CurrentSeason, snapshot: LedgerSnapshot) -> tuple[list[tuple[dict, Window, dict | None]], list[dict]]:
    """Journaled games that the newest read of their date does not list.

    First those to ask for, with that read and the typed score that counts for them: new ones, those not asked for last
    time, the others, and last those with a typed score. An earlier game that has no final score yet is always among
    them. Then the games the journal knows from a later answer than that read.
    """
    listed = {row.fixture.game_id for row in season.rows}
    typed = {row["fixture_id"]: row for row in snapshot.results if row["result_source"] == MANUAL_RESULT}
    found, later = [], []
    for row in season_fixtures(snapshot):
        window = season.newest_window(date.fromisoformat(row["game_date"]))
        if row["fixture_id"] in listed or row["fixture_state"] in INACTIVE_STATES or window is None:
            continue
        waits = row["fixture_state"] != FINAL and row["game_date"] < season.windows[-1].end.isoformat()
        if waits or row.get("source_problem") or window.observed_at > utc_datetime(row["source_observed_at_utc"]):
            found.append((row, window, typed.get(row["fixture_id"])))
        elif row["fixture_state"] != FINAL:
            later.append(row)

    def turn(item: tuple[dict, Window, dict | None]) -> int:
        problem = item[0].get("source_problem", "")
        return 3 if item[2] else 0 if not problem else 1 if problem.endswith(NEXT_TIME) else 2

    return sorted(found, key=turn), later


def provider_answer(cache: Path, row: dict) -> GameObservation:
    """Ask the provider for one game. An answer that does not say what became of it is an error."""
    answer = fetch_game(cache, int(row["fixture_id"].removeprefix("bdl:")))
    game = normalize_observation(
        answer.game, season=SUPPORTED_SEASON, start=CALENDARS[SUPPORTED_SEASON].opening_day,
        end=date(SUPPORTED_SEASON, 7, 31), observed_at=answer.observed_at, snapshot_sha256=answer.sha256)
    if {game.fixture.home_team_id, game.fixture.away_team_id} != {row["home_team_id"], row["away_team_id"]}:
        raise DataValidationError("the answer names other teams")
    if game.state == UNKNOWN:
        raise DataValidationError("the answer gives no status")
    return game


def complete_season(
    season: CurrentSeason, snapshot: LedgerSnapshot, *, ask: Callable[[dict], GameObservation] | None = None,
) -> tuple[list[GameObservation], list[str]]:
    """The listed games, and each missing one as the provider answers for it or as an unverified game.

    ``ask`` is None when nothing may be downloaded. An unverified game keeps its last known state in the journal and
    is never taken as played. A typed score of a missing game keeps counting while nobody says anything else.
    """
    rows, notes, questions = list(season.rows), [], []
    active = {matchup(row): row for row in season.rows if row.state not in INACTIVE_STATES}
    unreadable = {bad.meeting: bad for bad in season.unreadable.values() if bad.teams}
    missing, later = _missing(season, snapshot)
    for row, window, typed in missing:
        key = date.fromisoformat(row["game_date"]), frozenset({row["home_team_id"], row["away_team_id"]})
        if key in SCHEDULE_EXCEPTIONS:
            state, problem = "canceled", RECORDED
        elif (other := active.get(key)) is not None:
            state, problem = "canceled", f"the provider lists it as {other.fixture.game_id} now"
            notes.append(f"{_name(row)}: {problem}. Earlier forecasts and lines of {row['fixture_id']} stay without a result")
        elif (bad := season.unreadable.get(row["fixture_id"]) or unreadable.get(key)) is not None and not bad.foreign:
            state, problem = UNKNOWN, f"cannot be read ({bad.reason})"
        else:
            questions.append((row, window, typed))
            continue
        if state != UNKNOWN or typed is None:
            rows.append(_observation(row, state, window.observed_at, window.sha256, problem))
    if (new := sum(not row.get("source_problem") for row, _, typed in questions if typed is None)) > MAX_NEWLY_MISSING:
        raise DataValidationError(
            f"The provider's list leaves out {new} known games, so it is incomplete and was not used. Try again later")
    answered = {row["fixture_id"] for row in later}
    rows.extend(_observation(row, row["fixture_state"], utc_datetime(row["source_observed_at_utc"]),
                             row["snapshot_sha256"], "") for row in later)
    for row, window, typed in questions:
        if typed is not None and (ask is None
                                  or season.windows[-1].observed_at - utc_datetime(typed["observed_at_utc"]) > ASK_TYPED):
            continue
        problem = row.get("source_problem") or MISSING
        if ask is not None:
            try:
                answer = ask(row)
            except AskLater:
                problem = f"{MISSING}; {NEXT_TIME}"
            except (BallDontLieError, DataValidationError, OSError) as error:
                problem = f"{MISSING}, and the request for this game did not help ({error})"
            else:
                rows.append(answer)
                answered.add(answer.fixture.game_id)
                same_date = answer.fixture.game_date.isoformat() == row["game_date"]
                if same_date and answer.state not in {row["fixture_state"], *INACTIVE_STATES}:
                    notes.append(f"{_name(row)} {MISSING}; asked for it alone, the provider says: "
                                 + answer.state.replace("_", " "))  # Said once; the next answers may repeat it.
                continue
        if typed is None:
            rows.append(_observation(row, UNKNOWN, window.observed_at, window.sha256, problem))
    return one_game_per_matchup(rows, answered=answered), notes


# --- What to say ------------------------------------------------------------------------------------------------------


def slate_games(observations: Iterable[GameObservation], day: date, checked_at: datetime,
                ) -> tuple[list[GameObservation], list[str], list[str]]:
    """The games of ``day`` that can be forecast now, and why another one is left out, as warnings and as notes.

    A game that began or ended after its tipoff needs no word, and one with another problem has its own.
    """
    upcoming, warnings, notes = [], [], []
    for row in observations:
        if row.fixture.game_date != day or row.problem:
            if row.fixture.game_date == day and row.problem == RECORDED:
                notes.append(f"{_named(row)} is left out: {RECORDED}")
            continue
        tipoff, state = valid_tipoff(row.tipoff_utc, day), row.state.replace("_", " ")
        if row.state in INACTIVE_STATES:
            notes.append(f"{_named(row)} {_off(row.state)} and gets no forecast")
        elif row.state == SCHEDULED and tipoff is None:
            warnings.append(f"{_named(row)} has no valid tipoff time and is left out")
        elif row.state == SCHEDULED and checked_at < tipoff:
            upcoming.append(row)
        elif row.state == SCHEDULED and checked_at >= tipoff + LATE_START:
            warnings.append(f"{_named(row)} is left out: the provider still lists it as scheduled for "
                            f"{tipoff:%Y-%m-%d %H:%M} UTC")
        elif row.state == UNKNOWN or (row.state != SCHEDULED and tipoff is not None and checked_at < tipoff) or (
                row.state not in {SCHEDULED, "in_progress"} and tipoff is None):
            warnings.append(f"{_named(row)} is left out: the provider gives its status as {state}")
    return sorted(upcoming, key=lambda row: (row.tipoff_utc, row.fixture.game_id)), warnings, notes


def known_games(upcoming: Iterable[GameObservation], snapshot: LedgerSnapshot) -> tuple[list[GameObservation], list[str]]:
    """The upcoming games that the journal knows as they are here, and those with a newer reading that differs."""
    keys = {row["fixture_id"]: (row["fixture_key"], row["fixture_state"]) for row in snapshot.fixtures}
    agreed, warnings = [], []
    for row in upcoming:
        if keys.get(row.fixture.game_id) == (_fixture_record(row)["fixture_key"], row.state):
            agreed.append(row)
        else:
            warnings.append(f"{_named(row)} is left out: a newer reading of it differs. Run Daily Update again in five minutes")
    return agreed, warnings


def _off(state: str) -> str:
    return f"was {'postponed' if state == 'postponed' else 'called off'}"


def _playing(row: dict, now: datetime) -> bool:
    """Whether a game that the provider lists is still to be played, or being played for no longer than usual."""
    tipoff = _tipoff(row)
    return not row.get("source_problem") and row["fixture_state"] != FINAL and tipoff is not None and (
        now < tipoff + PLAYING_TIME)


def _waiting(row: dict, now: datetime) -> str:
    """Why an earlier game has no accepted result, and what settles it."""
    name, opens = _name(row), manual_opens(row)
    if row.get("source_problem"):
        return f"{name} {row['source_problem']}. It does not count as played"
    if row["fixture_state"] == FINAL and _tipoff(row) is None:
        return f"{name}: the provider lists a final score without a valid tipoff time. It counts once its date is over"
    if row["fixture_state"] == FINAL:
        return f"{name}: the provider lists a final score before the scheduled tipoff. It does not count"
    if opens is None:
        return f"{name} was called off, and the provider's present status is unclear"
    typing = "can be typed on Results now" if opens <= now else f"can be typed on Results from {opens:%Y-%m-%d %H:%M} UTC"
    return f"{name} has no final score yet; one {typing}"


def neutral_warnings(snapshot: LedgerSnapshot, day: date) -> list[str]:
    """Neutral-site games up to ``day`` that are not on the schedule of their date."""
    fixtures, warnings = season_fixtures(snapshot), []
    dates: dict[frozenset[str], dict[str, dict]] = {}
    for row in sorted(fixtures, key=lambda row: row["fixture_state"] not in INACTIVE_STATES):
        dates.setdefault(frozenset({row["home_team_id"], row["away_team_id"]}), {})[row["game_date"]] = row
    for key in sorted(NEUTRAL_GAMES, key=lambda key: key[0]):
        when, teams = key
        if not CALENDARS[SUPPORTED_SEASON].opening_day <= when <= day or key in SCHEDULE_EXCEPTIONS:
            continue
        meetings = dates.get(teams, {})
        row = meetings.get(when.isoformat())
        if row is not None and row["fixture_state"] not in INACTIVE_STATES:
            continue
        name = _name(row) if row is not None else f"{'-'.join(sorted(teams))} ({when})"
        text = f"{name}: this neutral-site game is not played on its date. Check NEUTRAL_GAMES"
        later = next((meetings[other] for other in sorted(meetings) if other > when.isoformat()
                      and (date.fromisoformat(other), teams) not in NEUTRAL_GAMES
                      and meetings[other]["fixture_state"] not in INACTIVE_STATES), None)
        if later is not None:
            text += (f": the teams also meet on {later['game_date']}, which counts as a home game of "
                     f"{later['home_team_id']} as the provider lists it")
        warnings.append(text)
    return warnings


def _conflict(row: dict) -> str:
    if row["fixture_state"] != FINAL:
        return f"{_name(row)}: the provider took back its final score, and the typed one differs from it. Resolve the conflict"
    return f"{_name(row)}: the typed score and the provider's differ. Resolve the conflict"


def _one_team_twice(season: CurrentSeason, snapshot: LedgerSnapshot) -> list[str]:
    """No team plays twice on one date, so one of its two games is wrong. Said while the date is still read."""
    games: dict[tuple[str, str], list[str]] = {}
    for row in season_fixtures(snapshot):
        if row["fixture_state"] not in INACTIVE_STATES and not row.get("source_problem"):
            for team in (row["home_team_id"], row["away_team_id"]):
                games.setdefault((row["game_date"], team), []).append(_name(row))
    return [f"{team} is listed twice on {day}: {' and '.join(names)}. One of them is wrong, and both count as listed"
            for (day, team), names in games.items() if len(names) > 1 and season.just_read(date.fromisoformat(day))]


def _same_final_twice(season: CurrentSeason, snapshot: LedgerSnapshot) -> list[str]:
    """Two teams with the same score on neighbouring dates: the provider may hold one game under two IDs and dates."""
    seen: dict[frozenset, dict] = {}
    texts = []
    for row in sorted(snapshot.results, key=lambda row: row["game_date"]):
        key = frozenset({(row["home_team_id"], row["home_score"]), (row["away_team_id"], row["away_score"])})
        day, old = date.fromisoformat(row["game_date"]), seen.get(key)
        if old is not None and day - date.fromisoformat(old["game_date"]) <= timedelta(days=2) and season.just_read(day):
            texts.append(f"{_name(old)} and {_name(row)} have the same final score. One may be a copy of the other; both count")
        seen[key] = row
    return texts


def _schedule_changes(before: LedgerSnapshot, after: LedgerSnapshot, day: date) -> list[str]:
    """Known games with a new date, and those called off, since the last update. One of ``day`` has its own word."""
    texts, known = [], {row["fixture_id"]: row for row in season_fixtures(before)}
    for row in season_fixtures(after):
        old = known.get(row["fixture_id"])
        if old is not None and old["game_date"] != row["game_date"]:
            texts.append(f"{_name(old)} was moved to {row['game_date']}")
        elif old is not None and not row.get("source_problem") and row["fixture_state"] in INACTIVE_STATES and (
                old["fixture_state"] not in INACTIVE_STATES and row["game_date"] != day.isoformat()):
            texts.append(f"{_name(row)} {_off(row['fixture_state'])}")
    return texts


def _changed_finals(before: LedgerSnapshot, after: LedgerSnapshot) -> list[str]:
    """Finals of the provider that say something else now than in the last update. The newer one counts."""
    def score(row: dict) -> str:
        return f"{row['away_team_id']} {row['away_score']}, {row['home_team_id']} {row['home_score']}"

    texts, now = [], {row["fixture_id"]: row for row in after.results if row["result_source"] == API_RESULT}
    keys = "game_date", "home_team_id", "away_team_id", "home_score", "away_score"
    for old in before.results:
        new = now.get(old["fixture_id"])
        if new is not None and old["result_source"] == API_RESULT and any(old[key] != new[key] for key in keys):
            texts.append(f"{_name(old)}: the provider changed this final, from {score(old)} to {_name(new)} {score(new)}. "
                         "The newer one counts now")
    return texts


def review_games(
    season: CurrentSeason, current: Iterable[GameObservation], before: LedgerSnapshot, after: LedgerSnapshot,
    day: date, now: datetime,
) -> GameNotes:
    """Everything an update has to say about single games, from the journal of the last update and the present one."""
    found, named = GameNotes(), set()
    conflicts = {row["fixture_id"]: row for row in after.conflicts}
    for row in unsettled(after, day):
        found.gaps.append(date.fromisoformat(row["game_date"]))
        named.add(row["fixture_id"])
        if _playing(row, now):
            found.playing.append(_name(row))
            continue
        found.warnings.append(_conflict(conflicts[row["fixture_id"]]) if row["fixture_id"] in conflicts
                              else _waiting(row, now))
    accepted = {row["fixture_id"] for row in after.results}
    settled = {meeting(row) for row in after.results}
    for row in season_fixtures(after):
        if row["fixture_id"] not in named and meeting(row) not in settled and row.get("source_problem") and (
                row["fixture_state"] not in INACTIVE_STATES and row["game_date"] == day.isoformat()):
            named.add(row["fixture_id"])
            found.warnings.append(f"{_name(row)} {row['source_problem']}. It is left out")
    told = settled | {meeting(row) for row in season_fixtures(after) if row["fixture_id"] in named}
    for bad in season.unreadable.values():
        text = f"{bad.name}, {bad.fixture_id}, cannot be read ({bad.reason}). It is left out"
        if bad.foreign:
            if season.just_read(bad.day):
                found.notes.append(f"{bad.name} is no game between two NBA teams and is left out")
        elif bad.fixture_id not in named | accepted and (bad.day.isoformat(), bad.teams) not in told:
            found.gaps.append(bad.day)
            named.add(bad.fixture_id)
            found.warnings.append(text)
    for row in current:
        if row.problem.startswith(TWICE) and row.state in INACTIVE_STATES and season.just_read(row.fixture.game_date):
            found.warnings.append(f"{_named(row)}: {row.problem}")
    found.warnings.extend([*_one_team_twice(season, after), *_same_final_twice(season, after)])
    found.warnings.extend(_changed_finals(before, after))
    found.notes.extend(_schedule_changes(before, after, day))
    states = {row["fixture_id"]: row["fixture_state"] for row in after.fixtures}
    for row in before.results:
        if row["season_end_year"] == SUPPORTED_SEASON and row["fixture_id"] not in accepted | named | set(conflicts):
            found.warnings.append(f"{_name(row)} had a result and is now listed as {states.get(row['fixture_id'])}. "
                                  "The result no longer counts")
    found.warnings.extend(neutral_warnings(after, day))
    return found


def listing(texts: list[str], limit: int = 6) -> str:
    """The sentences for a status line, with the number of those left out."""
    shown = [text.rstrip(".") for text in texts[:limit]]
    if len(texts) > limit:
        shown.append(f"and {len(texts) - limit} more games, see Data status")
    return ". ".join(shown)
