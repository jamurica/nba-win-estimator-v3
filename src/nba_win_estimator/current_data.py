"""Reconcile BALLDONTLIE game observations with the pinned v3 history."""

from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .data import DataValidationError, Game
from .features import Fixture
from .teams import TEAM_IDS, team_id

LEAGUE_ZONE = ZoneInfo("America/New_York")
CALENDAR_VERSION = "nba-calendar-2026-12-01"
CLOSED_SEASONS = (2024, 2025, 2026)
SUPPORTED_SEASON = 2027
DAY = timedelta(days=1)
FINAL = "final"
SCHEDULED = "scheduled"
INACTIVE_STATES = frozenset({"postponed", "canceled", "abandoned"})
MAX_SCORE = 2_147_483_647  # The most the journal can keep.
GAME_STATES = INACTIVE_STATES | {FINAL, SCHEDULED, "in_progress", "delayed", "suspended", "unknown"}

# Keep IDs stable across feeds. BALLDONTLIE assigns integer IDs from Atlanta to Washington.
SOURCE_TEAMS = (
    "ATL BOS BKN CHA CHI CLE DAL DEN DET GSW HOU IND LAC LAL MEM "
    "MIA MIL MIN NOP NYK OKC ORL PHI PHX POR SAC SAS TOR UTA WAS"
).split()


@dataclass(frozen=True, slots=True)
class SeasonCalendar:
    opening_day: date
    regular_end: date
    play_in_start: date
    playoffs_start: date
    last_game: date | None
    cup_final: date


def _calendar(*dates: str) -> SeasonCalendar:
    return SeasonCalendar(*(date.fromisoformat(day) if day else None for day in dates))


# NBA schedule releases and Official NBA Guide, cited in docs/DATA_SOURCES.md.
CALENDARS = {
    2024: _calendar("2023-10-24", "2024-04-14", "2024-04-16", "2024-04-20",
                    "2024-06-17", "2023-12-09"),
    2025: _calendar("2024-10-22", "2025-04-13", "2025-04-15", "2025-04-19",
                    "2025-06-22", "2024-12-17"),
    2026: _calendar("2025-10-21", "2026-04-12", "2026-04-14", "2026-04-18",
                    "2026-06-13", "2025-12-16"),
    2027: _calendar("2026-10-20", "2027-04-11", "2027-04-13", "2027-04-17",
                    "", "2026-12-11"),
}
NEUTRAL_GAMES = {
    (date.fromisoformat(day), frozenset(teams.split()))
    for day, teams in (
        ("2023-11-09", "ATL ORL"),
        ("2023-12-07", "IND MIL"),
        ("2023-12-07", "LAL NOP"),
        ("2024-01-11", "BKN CLE"),
        ("2024-11-02", "MIA WAS"),
        ("2024-12-14", "ATL MIL"),
        ("2024-12-14", "HOU OKC"),
        ("2025-01-23", "IND SAS"),
        ("2025-01-25", "IND SAS"),
        ("2025-11-01", "DAL DET"),
        ("2025-12-13", "NYK ORL"),
        ("2025-12-13", "SAS OKC"),
        ("2026-01-15", "MEM ORL"),
        ("2026-01-18", "MEM ORL"),
        ("2026-10-23", "HOU SAS"),
        ("2026-11-07", "DEN IND"),
        ("2027-01-14", "NOP SAS"),
        ("2027-01-17", "NOP SAS"),
    )
}
# Games announced for a date and not played on it, recorded by hand: {(date, teams): MOVED or CANCELLED}. An entry ends
# the warning about a neutral-site game, settles a game the provider no longer lists or never finishes, and lets a
# finished season pass its check with 81 games for the two teams of a cancelled game. A neutral-site game with a new
# date at a neutral site also gets its new date in NEUTRAL_GAMES. docs/MAINTENANCE_GUIDE.md
MOVED, CANCELLED = "moved", "cancelled"
SCHEDULE_EXCEPTIONS: dict[tuple[date, frozenset[str]], str] = {}
RECORDED = "recorded in SCHEDULE_EXCEPTIONS"


@dataclass(frozen=True, slots=True)
class GameObservation:
    fixture: Fixture
    state: str
    tipoff_utc: datetime | None
    observed_at: datetime
    snapshot_sha256: str
    home_score: int | None = None
    away_score: int | None = None
    home_periods: tuple[int, ...] | None = None
    away_periods: tuple[int, ...] | None = None
    problem: str = ""  # Why this is not the provider's present word on the game; journaled only when there is one.

    @property
    def q1_score(self) -> tuple[int, int] | None:
        """Return the provider's first-quarter score when it reconciles with the final."""
        if self.state != FINAL or self.home_periods is None or self.away_periods is None:
            return None
        return self.home_periods[0], self.away_periods[0]

    def completed_game(self) -> Game | None:
        if self.state != FINAL:
            return None
        fixture = self.fixture
        return Game(
            fixture.game_id, fixture.season_end_year, fixture.game_date,
            fixture.home_team_id, fixture.away_team_id, self.home_score, self.away_score,
            fixture.neutral_site, fixture.stage, fixture.stage,
        )


def final_periods(raw: dict, side: str, final: int) -> tuple[int, ...] | None:
    """Return a side's period scores only when all quarters exist and sum to the final score.

    The provider lists three overtimes at most. A longer game, a missing quarter or a sum that
    disagrees with the final leaves the periods unknown rather than failing the result.
    """
    quarters = [raw.get(f"{side}_q{number}") for number in range(1, 5)]
    overtimes = [raw.get(f"{side}_ot{number}") for number in range(1, 4)]
    values = quarters + [value for value in overtimes if value is not None]
    if any(type(value) is not int or value < 0 for value in values) or sum(values) != final:
        return None
    return tuple(values)


def utc_datetime(value: str) -> datetime:
    moment = datetime.fromisoformat(value)
    if moment.utcoffset() is None:
        raise ValueError("An offset is required on a timestamp")
    return moment.astimezone(UTC)


def valid_tipoff(tipoff: datetime | None, day: date) -> datetime | None:
    """A tipoff on the game's own Eastern date. Midnight there is how a schedule writes that the time is open."""
    if tipoff is None or not 2000 <= tipoff.year <= 2100:
        return None
    local = tipoff.astimezone(LEAGUE_ZONE)
    return tipoff if local.date() == day and local.time() != time.min else None


def _tipoff(value: object) -> datetime | None:
    """The time in the provider's row. The game stays without one, and gets no forecast."""
    try:
        tipoff = utc_datetime(value) if value else None
    except (TypeError, ValueError, OverflowError):
        return None
    return tipoff if tipoff is not None and 2000 <= tipoff.year <= 2100 else None


def _canonical_team(team: dict) -> str:
    number = team["id"]
    if type(number) is not int or not 1 <= number <= len(SOURCE_TEAMS):
        raise ValueError("Unknown BALLDONTLIE team ID")
    canonical = SOURCE_TEAMS[number - 1]
    if team_id(team["abbreviation"]) != canonical:
        raise ValueError("Team ID and abbreviation disagree")
    return canonical


def _stage(day: date, calendar: SeasonCalendar) -> str:
    if day == calendar.cup_final:
        return "cup_final"
    if day <= calendar.regular_end:
        return "regular"
    if calendar.play_in_start <= day < calendar.playoffs_start:
        return "play_in"
    if day >= calendar.playoffs_start:
        return "playoffs"
    raise ValueError("Game date falls between the regular season and play-in")


def normalize_observation(
    raw: dict,
    *,
    season: int,
    start: date,
    end: date,
    observed_at: datetime,
    snapshot_sha256: str,
) -> GameObservation:
    """Keep schedule identity and final observations distinct in the normalized feed."""
    identifier = raw.get("id")
    try:
        calendar = CALENDARS[season]
        if type(identifier) is not int or identifier <= 0 or raw["season"] != season - 1:
            raise ValueError("Invalid game ID or source season")
        day = date.fromisoformat(raw["date"])
        if not (start <= day <= end and day >= calendar.opening_day):
            raise ValueError("Game date falls outside the requested competition dates")
        stage = _stage(day, calendar)
        if raw["postseason"] is not (stage == "playoffs"):
            raise ValueError("Source postseason flag disagrees with the verified calendar")
        cup_stage = raw.get("ist_stage")
        if cup_stage == "Championship" and stage != "cup_final":
            raise ValueError("Source Cup championship disagrees with the verified calendar")
        home, away = (_canonical_team(raw[key]) for key in ("home_team", "visitor_team"))
        if home == away:
            raise ValueError("Home and away must be different teams")
        neutral = stage == "cup_final" or (day, frozenset({home, away})) in NEUTRAL_GAMES
        if (
            season <= 2026 and cup_stage in {"East Semifinal", "West Semifinal"}
            and not neutral
        ):
            raise ValueError("Source NBA Cup semifinal is missing a neutral-site match")
        state = raw["status_state"]
        if state not in GAME_STATES or type(raw["postponed"]) is not bool:
            raise ValueError("Unknown source game status")
        if raw["postponed"] and state not in INACTIVE_STATES:
            raise ValueError("Postponement disagrees with game status")
        tipoff = _tipoff(raw.get("datetime"))
        if state == FINAL:
            home_score, away_score = (raw[key] for key in ("home_team_score", "visitor_team_score"))
            if (
                any(type(score) is not int or not 0 < score <= MAX_SCORE for score in (home_score, away_score))
                or home_score == away_score
            ):
                raise ValueError("Final score must be positive and unequal")
            home_periods = final_periods(raw, "home", home_score)
            away_periods = final_periods(raw, "visitor", away_score)
            if home_periods is None or away_periods is None or len(home_periods) != len(away_periods):
                home_periods = away_periods = None
        else:
            home_score = away_score = None
            home_periods = away_periods = None
        return GameObservation(
            Fixture(f"bdl:{identifier}", season, day, home, away, neutral, stage),
            state, tipoff, observed_at, snapshot_sha256, home_score, away_score,
            home_periods, away_periods,
        )
    except (KeyError, TypeError, ValueError) as error:
        game_label = identifier if type(identifier) is int else "unknown"
        reason = f"the field {error} is missing" if isinstance(error, KeyError) else error
        raise DataValidationError(f"Invalid BALLDONTLIE game {game_label}: {reason}") from None


def validate_final_history(games: Iterable[Game], season: int) -> None:
    """Require the full regular-season schedule and all postseason rounds."""
    games = list(games)
    calendar = CALENDARS[season]
    regular_by_team = Counter(
        team for game in games if game.stage == "regular"
        for team in (game.home_team_id, game.away_team_id)
    )
    exceptions = {key: what for key, what in SCHEDULE_EXCEPTIONS.items()
                  if calendar.opening_day <= key[0] <= calendar.regular_end}
    cancelled = Counter(team for (_, teams), what in exceptions.items() if what == CANCELLED for team in teams)
    expected = {team: 82 - cancelled[team] for team in TEAM_IDS}
    if regular_by_team != expected:
        counts = ", ".join(
            f"{team}={regular_by_team[team]}" for team in sorted(TEAM_IDS)
            if regular_by_team[team] != expected[team]
        )
        raise DataValidationError(
            f"Season {season} regular-season coverage differs from 82: {counts}. Record a cancelled game in "
            "SCHEDULE_EXCEPTIONS (current_data.py)"
        )
    play_in = [game for game in games if game.stage == "play_in"]
    if len(play_in) != 6 or len({
        team for game in play_in for team in (game.home_team_id, game.away_team_id)
    }) != 8:
        raise DataValidationError(f"Season {season} is missing the complete play-in")
    winners = defaultdict(Counter)
    for game in games:
        if game.stage == "playoffs":
            matchup = frozenset({game.home_team_id, game.away_team_id})
            winners[matchup][game.home_team_id if game.home_win else game.away_team_id] += 1
    if (
        len(winners) != 15
        or any(max(series.values()) != 4 or sum(series.values()) > 7 for series in winners.values())
        or max(game.game_date for game in games) != calendar.last_game
    ):
        raise DataValidationError(f"Season {season} is missing the complete playoff bracket")
    if sum(game.stage == "cup_final" for game in games) != 1:
        raise DataValidationError(f"Season {season} is missing the NBA Cup championship game")
    expected_neutral = {
        key for key in NEUTRAL_GAMES if calendar.opening_day <= key[0] <= calendar.regular_end and key not in exceptions
    }
    found_neutral = {
        (game.game_date, frozenset({game.home_team_id, game.away_team_id}))
        for game in games if game.stage == "regular" and game.neutral_site
    }
    if found_neutral != expected_neutral:
        names = ", ".join(sorted(f"{'-'.join(sorted(teams))} ({day})" for day, teams in found_neutral ^ expected_neutral))
        raise DataValidationError(
            f"Season {season} is missing a verified neutral-site matchup: {names}. Correct NEUTRAL_GAMES, or record "
            "a moved or cancelled game in SCHEDULE_EXCEPTIONS (current_data.py)"
        )


def reconcile_observations(observations: Iterable[GameObservation]) -> list[GameObservation]:
    """Retain the latest report for a stable provider ID and reject duplicate matchups."""
    latest: dict[str, GameObservation] = {}
    for game in observations:
        old = latest.get(game.fixture.game_id)
        if old is not None:
            if game.observed_at == old.observed_at and game != old:
                raise DataValidationError(f"Conflicting source observations for {game.fixture.game_id}")
            if game.observed_at <= old.observed_at:
                continue
        latest[game.fixture.game_id] = game
    matchups = set()
    for game in latest.values():
        if game.state in INACTIVE_STATES:
            continue
        fixture = game.fixture
        key = (fixture.game_date, frozenset({fixture.home_team_id, fixture.away_team_id}))
        if key in matchups:
            raise DataValidationError(f"Multiple game IDs for a matchup on {fixture.game_date}")
        matchups.add(key)
    return sorted(latest.values(), key=lambda game: (game.fixture.game_date, game.fixture.game_id))


def validate_live_history(games: Iterable[tuple[date, frozenset[str]]], cutoff: date) -> str:
    """Check that the season is read from its opening slate on. ``games`` are the dates and teams of every known game.

    Without any game of that slate the start of the season is missing, which is an error. Another number of games than
    the three announced is said, until a moved or cancelled one is recorded.
    """
    opening = CALENDARS[SUPPORTED_SEASON].opening_day
    if cutoff <= opening:
        return ""
    known = {key for key in games if key[0] == opening}
    recorded = {key for key in SCHEDULE_EXCEPTIONS if key[0] == opening}
    if not known | recorded:
        raise DataValidationError("Current history is missing the NBA opening slate")
    found, expected = len(known - recorded), 3 - len(recorded)
    return "" if found == expected else (
        f"The opening slate of {opening} has {found} known games instead of {expected}. Record a moved or cancelled "
        "game in SCHEDULE_EXCEPTIONS (current_data.py)")
