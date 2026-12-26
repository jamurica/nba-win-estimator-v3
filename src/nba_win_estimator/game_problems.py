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
    LEAGUE_ZONE,
    NEUTRAL_GAMES,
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
from .forecast_ledger import MANUAL_RESULT, LedgerSnapshot, manual_opens
from .source_state import CurrentSeason, matchup

UNKNOWN = "unknown"
MAX_QUESTIONS = 4  # Requests for single games in one operation, 15 seconds apart.
QUESTION_TIME = timedelta(minutes=2)  # After the schedule was read; forecasts need it to be at most 5 minutes old.
MISSING = "is missing from the provider's list"


@dataclass(slots=True)
class GameNotes:
    """What an update says about single games. ``warnings`` ask for a look; ``notes`` only tell what was recorded."""

    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    gaps: list[date] = field(default_factory=list)  # Dates of games without an accepted result.
    playing: list[date] = field(default_factory=list)  # Of these, games of today that are not over yet.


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
    accepted = {row["fixture_id"] for row in snapshot.results}
    return [row for row in season_fixtures(snapshot) if row["game_date"] < day.isoformat()
            and row["fixture_state"] not in INACTIVE_STATES and row["fixture_id"] not in accepted]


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


def _missing(season: CurrentSeason, snapshot: LedgerSnapshot) -> list[tuple[dict, object]]:
    """Journaled games that a newer read of their date does not list, with that read; the longest unasked first."""
    listed = {row.fixture.game_id for row in season.rows}
    typed = {row["fixture_id"] for row in snapshot.results if row["result_source"] == MANUAL_RESULT}
    found = []
    for row in season_fixtures(snapshot):
        if row["fixture_id"] in listed | typed or row["fixture_state"] in INACTIVE_STATES:
            continue
        window = season.newest_window(date.fromisoformat(row["game_date"]))
        if window is not None and (row.get("source_problem")
                                   or window.observed_at > utc_datetime(row["source_observed_at_utc"])):
            found.append((row, window))
    return found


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
    is never taken as played.
    """
    rows, notes = list(season.rows), []
    active = {matchup(row): row for row in season.rows if row.state not in INACTIVE_STATES}
    for row, window in _missing(season, snapshot):
        name, key = _name(row), (date.fromisoformat(row["game_date"]), frozenset({row["home_team_id"], row["away_team_id"]}))
        state, problem = UNKNOWN, row.get("source_problem") or MISSING
        if key in SCHEDULE_EXCEPTIONS:
            state, problem = "canceled", "recorded in SCHEDULE_EXCEPTIONS"
        elif (other := active.get(key)) is not None:
            state, problem = "canceled", f"the provider lists it as {other.fixture.game_id} now"
            notes.append(f"{name}: {problem}. Earlier forecasts and lines of {row['fixture_id']} stay without a result")
        elif (bad := season.unreadable.get(row["fixture_id"])) is not None:
            problem = f"cannot be read ({bad.reason})"
        elif ask is not None:
            try:
                answer = ask(row)
            except (BallDontLieError, DataValidationError, OSError) as error:
                problem = f"{MISSING}, and the request for this game did not help ({error})"
            else:
                rows.append(answer)
                if (answer.state, answer.fixture.game_date.isoformat()) != (row["fixture_state"], row["game_date"]):
                    notes.append(_answer_note(name, row, answer))  # Said once; the next answers may repeat it.
                continue
        rows.append(_observation(row, state, window.observed_at, window.sha256, problem))
    return rows, notes


def _answer_note(name: str, row: dict, answer: GameObservation) -> str:
    if answer.fixture.game_date.isoformat() != row["game_date"]:
        return f"{name} was moved to {answer.fixture.game_date}"
    if answer.state in INACTIVE_STATES:
        return f"{name} was {'postponed' if answer.state == 'postponed' else 'called off'}"
    return f"{name} {MISSING}; asked for it alone, the provider says: {answer.state.replace('_', ' ')}"


# --- What to say ------------------------------------------------------------------------------------------------------


def slate_games(observations: Iterable[GameObservation], day: date, checked_at: datetime,
                ) -> tuple[list[GameObservation], list[str]]:
    """The games of ``day`` that can be forecast now, and why another one that has not started is left out."""
    upcoming, warnings = [], []
    for row in observations:
        if row.fixture.game_date != day or row.problem or row.state in INACTIVE_STATES | {FINAL}:
            continue
        tipoff = valid_tipoff(row.tipoff_utc, day)
        if row.state == SCHEDULED and tipoff is None:
            warnings.append(f"{_named(row)} has no valid tipoff time and is left out")
        elif row.state == SCHEDULED:
            if checked_at < tipoff:
                upcoming.append(row)
        elif row.state == UNKNOWN or (row.state != "in_progress" and (tipoff is None or checked_at < tipoff)):
            warnings.append(f"{_named(row)} is left out: the provider gives its status as {row.state}")
    return sorted(upcoming, key=lambda row: (row.tipoff_utc, row.fixture.game_id)), warnings


def _playing(row: dict, now: datetime) -> bool:
    """Whether a game that the provider lists is still to be played or finished in the usual time."""
    opens = manual_opens(row)
    return not row.get("source_problem") and row["fixture_state"] != FINAL and opens is not None and opens > now


def _waiting(row: dict, now: datetime) -> str:
    """Why an earlier game has no accepted result, and what settles it."""
    name, opens = _name(row), manual_opens(row)
    if row.get("source_problem"):
        return f"{name} {row['source_problem']}. It does not count as played"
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


def review_games(
    season: CurrentSeason, before: LedgerSnapshot, after: LedgerSnapshot, day: date, now: datetime,
) -> GameNotes:
    """Everything an update has to say about single games, from the journal before and after its observations."""
    found, named = GameNotes(), set()
    conflicts = {row["fixture_id"] for row in after.conflicts}
    today = now.astimezone(LEAGUE_ZONE).date().isoformat()
    for row in unsettled(after, day):
        found.gaps.append(date.fromisoformat(row["game_date"]))
        named.add(row["fixture_id"])
        if row["game_date"] >= today and _playing(row, now):
            found.playing.append(found.gaps[-1])
            continue
        found.warnings.append(f"{_name(row)}: the typed score and the provider's differ. Resolve the conflict"
                              if row["fixture_id"] in conflicts else _waiting(row, now))
    accepted = {row["fixture_id"] for row in after.results}
    for row in season_fixtures(after):
        if row["fixture_id"] not in named | accepted and row.get("source_problem") and (
                row["fixture_state"] not in INACTIVE_STATES and row["game_date"] == day.isoformat()):
            named.add(row["fixture_id"])
            found.warnings.append(f"{_name(row)} {row['source_problem']}. It is left out")
    for bad in season.unreadable.values():
        if bad.fixture_id not in named | accepted:
            found.gaps.append(bad.day)
            named.add(bad.fixture_id)
            found.warnings.append(f"{bad.name}, {bad.fixture_id}, cannot be read ({bad.reason}). It is left out")
    for row in season.rows:
        if row.problem.startswith("the provider lists it twice") and row.state in INACTIVE_STATES:
            found.warnings.append(f"{_named(row)}: {row.problem}")
    states = {row["fixture_id"]: row["fixture_state"] for row in after.fixtures}
    for row in before.results:
        if row["season_end_year"] == SUPPORTED_SEASON and row["fixture_id"] not in accepted | named | conflicts:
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
