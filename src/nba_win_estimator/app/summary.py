"""The calculations of the Summary page: which lines count, which ones a strategy bets, and what they would have earned.

Everything is read from the exports. The lines, results and prices are those of the Evaluation page: the last valid
line before tipoff, as recorded, on fresh data, at the stored odds. A push returns the stake. No tax. Nothing here
prices a line or changes a grade, and no choice looks at a result. This module does not import Streamlit.

A choice uses only what was known before the first tipoff of its NBA date. A game postponed or moved later keeps its
bet, which is then a refund. Its line gives way to another only if the exports show that the change was known by then.
"""

import math
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta

from ..current_data import INACTIVE_STATES, LEAGUE_ZONE, utc_datetime
from ..freshness import STALE, STALE_DATA
from ..q1_market import CONFIRMED
from ..total_shrink import season_of
from ..v40_daily_view import WARSAW
from .notes import lineup_side

CURRENCY = "PLN"
GRADES = ("A", "B", "PASS")
DEFAULT_STAKES = {"A": 100, "B": 100, "PASS": 0}
MAX_STAKE = 300
Z = 2.576  # Two-sided 99%: for the coin-flip range and for the verdict.
READ_EVERY = 100  # The verdict is read at this many settled bets, then at every further multiple.
OLD_LINE = timedelta(hours=6)  # From this age Tonight asks to check the line again. Display only.

WON, LOST, REFUNDED = "Won", "Lost", "Refunded"
RESULTS = {"WIN": WON, "LOSS": LOST, "PUSH": REFUNDED}


# --- Markets ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Market:
    """One kind of line. To add one, add an entry to MARKETS; its place there is the last tie-break."""

    key: str
    label: str
    short: str
    product: str  # "full" or "q1": the market filter.
    source: str  # The export it is read from: "market_journal" or "q1_journal".
    prefix: str = ""  # Before the column names of a journal that keeps several markets in one row.
    side: str = ""  # "home" or "away" for a line on one team, else "".


MARKETS = (
    Market("full", "Full-game total", "Full game", "full", "market_journal"),
    Market("q1_total", "Q1 total", "Q1 total", "q1", "q1_journal", "total_"),
    Market("q1_home", "Q1 home", "Q1 home", "q1", "q1_journal", "home_", "home"),
    Market("q1_away", "Q1 away", "Q1 away", "q1", "q1_journal", "away_", "away"),
)
MARKET = {market.key: market for market in MARKETS}
ORDER = {market.key: index for index, market in enumerate(MARKETS)}
PRODUCTS = {"all": "All", "full": "Full game", "q1": "First quarter"}
PERIODS = {"season": "Season", "d30": "30 days", "d7": "7 days"}
PERIOD_DAYS = {"d30": 30, "d7": 7}
# The notes the two journals write for a valid line that waits for its result.
WAITING = ("Awaiting final", "Awaiting Q1 result")
MOVED = "fixture_revised"  # The state the forecast journal gives a game whose date or teams changed.
OFF_STATES = INACTIVE_STATES | {MOVED}


# --- Lines -----------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Line:
    """One graded line: the revision that Evaluation uses for its game and market."""

    fixture_id: str
    game_date: str
    away: str
    home: str
    market: str
    line: float
    side: str  # OVER or UNDER
    odds: float
    grade: str
    ev_robust: float | None
    tipoff: datetime
    stored: datetime  # When this revision was stored.
    entered: datetime  # When this line value was entered: a new price of the same line does not change it.
    result: str | None = None  # Won, Lost or Refunded; None while it waits.
    points: float | None = None
    flags: str = ""  # Q1 lines: confirmed, partial or unconfirmed.
    off: bool = False  # The game was postponed or moved to another date: a bet on it is a refund.
    known_off: bool = False  # And that was known before the first tipoff of the date: no bet at all.

    @property
    def game(self) -> str:
        return f"{self.away} @ {self.home}"

    @property
    def team(self) -> str:
        """The team of a one-team line, else ''."""
        side = MARKET[self.market].side
        return {"home": self.home, "away": self.away}.get(side, "")

    @property
    def pick(self) -> str:
        return f"{self.team + ' ' if self.team else ''}{self.side.capitalize()} {self.line:.1f}"

    @property
    def settled(self) -> bool:
        return self.result is not None

    @property
    def void(self) -> bool:
        """Refunded because the game was not played on its date. Evaluation has no such result, so it is counted
        apart from the settled bets."""
        return self.off and self.result is None


@dataclass(frozen=True, slots=True)
class Uncounted:
    """A stored line that is no bet on this page, and why."""

    fixture_id: str
    game_date: str
    away: str
    home: str
    market: str
    reason: str


@dataclass(frozen=True, slots=True)
class Fixture:
    fixture_id: str
    game_date: str
    away: str
    home: str
    tipoff: datetime | None
    state: str = ""
    seen: datetime | None = None  # When the schedule was last read with this date and state.

    def off(self, game_date: str) -> bool:
        """Not played on this date: postponed, or moved after a line was stored."""
        return self.state in OFF_STATES or self.game_date != game_date


@dataclass(frozen=True, slots=True)
class Book:
    """Everything the page reads."""

    lines: tuple[Line, ...] = ()
    uncounted: tuple[Uncounted, ...] = ()
    fixtures: Mapping[str, Fixture] = field(default_factory=dict)
    flags: Mapping[str, Mapping] = field(default_factory=dict)  # Stored missing-core flags by fixture.
    stale: frozenset[str] = frozenset()  # Fixtures whose shown forecast is stale.
    slots: Mapping[str, Mapping[str, Fixture]] = field(default_factory=dict)  # By date, each game once planned for it.

    @property
    def nights(self) -> dict[str, tuple[datetime, frozenset[str]]]:
        """For each NBA date its first tipoff, and the games known by then to be postponed or moved.

        Every game once planned for the date counts, with or without a line. One that is off stops counting only if
        the schedule was read with that change before the first tipoff of the others and of its own.
        """
        planned: dict[str, dict[str, datetime]] = defaultdict(dict)
        for line in self.lines:
            planned[line.game_date][line.fixture_id] = line.tipoff
        for day, games in self.slots.items():
            planned[day].update({key: row.tipoff for key, row in games.items() if row.tipoff is not None})
        for key, row in self.fixtures.items():
            if row.tipoff is not None:
                planned[row.game_date][key] = row.tipoff
        nights = {}
        for day, games in planned.items():
            known: set[str] = set()
            while True:
                first = min((tipoff for key, tipoff in games.items() if key not in known), default=None)
                found = {key for key in games if key not in known and key in self.fixtures
                         and self.fixtures[key].off(day) and self.fixtures[key].seen is not None
                         and (first is None or self.fixtures[key].seen < first)}
                if not found:
                    break
                known |= found
            nights[day] = first if first is not None else max(games.values()), frozenset(known)
        return nights

    @property
    def first_tipoffs(self) -> dict[str, datetime]:
        return {day: first for day, (first, _) in self.nights.items()}

    @property
    def teams(self) -> list[str]:
        return sorted({team for row in self.lines for team in (row.away, row.home)})


def _number(value: object) -> float | None:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _poland(value: str | None) -> datetime | None:
    """The moment of an exported Poland time, in UTC. The exports carry no offset, so a time in the hour that the
    autumn clock change repeats is read as the first of the two."""
    try:
        return datetime.fromisoformat(value).replace(tzinfo=WARSAW).astimezone(UTC) if value else None
    except ValueError:
        return None


def _revision(row: Mapping) -> float:
    return _number(row.get("revision")) or 0.0


def _odds(row: Mapping, market: Market, side: str) -> float | None:
    if market.source == "market_journal":
        return _number(row.get("odds_over" if side == "OVER" else "odds_under"))
    return _number(row.get("odds"))


def _entered(revisions: Sequence[Mapping], chosen: Mapping, column: str) -> datetime | None:
    """When the line of ``chosen`` was first entered: the oldest of the revisions in a row with the same value."""
    value, moment = _number(chosen.get(column)), _poland(chosen.get("recorded_pl"))
    earlier = [row for row in revisions if _revision(row) < _revision(chosen)]
    for row in sorted(earlier, key=_revision, reverse=True):
        if _number(row.get(column)) != value:
            break
        moment = _poland(row.get("recorded_pl")) or moment
    return moment


def _journal_lines(rows: Iterable[Mapping], markets: Sequence[Market],
                   fixtures: Mapping[str, Fixture]) -> tuple[list[Line], list[Uncounted]]:
    lines, uncounted = [], []
    by_game: dict[tuple[str, str], list[Mapping]] = defaultdict(list)
    for row in rows:
        if row.get("fixture_id"):
            by_game[row["fixture_id"], row["game_date"]].append(row)
    for (fixture_id, game_date), revisions in by_game.items():
        newest = max(revisions, key=_revision)
        off = fixture_id in fixtures and fixtures[fixture_id].off(game_date)
        # The journal gives one revision per game a settled or waiting note; the others are late, replaced or moved.
        valid = next((row for row in revisions if row.get("used_in_evaluation") == "Yes"
                      or str(row.get("evaluation_note") or "").startswith(WAITING)), None)
        if valid is None and off:
            # Once the game has a new date the journal drops the line of the old one. It was the line of that evening.
            valid = max((row for row in revisions if row.get("late") != "Yes"), key=_revision, default=None)
        for market in markets:
            column = f"{market.prefix}line"
            row = valid if valid is not None else newest
            if _number(row.get(column)) is None:
                continue
            identity = (fixture_id, row["game_date"], row["away_team_id"], row["home_team_id"], market.key)
            note = str(row.get("evaluation_note") or "")
            side = row.get(f"{market.prefix}side")
            stale = STALE in note or STALE in str(row.get("status") or "")
            odds = _odds(row, market, side) if side else None
            tipoff, stored = _poland(row.get("tipoff_pl")), _poland(row.get("recorded_pl"))
            if valid is None or stale or not side or odds is None or tipoff is None or stored is None:
                reason = ("Stale data" if stale else (note.split(". ")[0] or "Not graded") if valid is None
                          else "No forecast to grade it with")
                uncounted.append(Uncounted(*identity, reason))
                continue
            result = RESULTS.get(row.get(f"{market.prefix}result") or "")
            if row.get("used_in_evaluation") == "Yes" and result is None:
                continue  # A finished line without a result is in no Evaluation count either.
            grade = row.get(f"{market.prefix}tier")
            lines.append(Line(
                *identity, line=_number(row.get(column)), side=side, odds=odds,
                grade=grade if grade in GRADES else "PASS", ev_robust=_number(row.get(f"{market.prefix}ev_robust")),
                tipoff=tipoff, stored=stored, entered=_entered(revisions, row, column) or stored, result=result,
                points=_number(row.get("final_total" if market.source == "market_journal"
                                       else f"{market.prefix}actual")),
                flags=str(row.get("flag_status") or "").lower(),
                off=off and row.get("used_in_evaluation") != "Yes"))
    return lines, uncounted


def _schedule(verified: datetime | None, *sources: Iterable[Mapping],
              ) -> tuple[dict[str, Fixture], dict[str, dict[str, Fixture]]]:
    """Every known game as the last source that has it describes it, and all its dates in the sources.

    Only the results queue says when each game was read. For the others it was no later than ``verified``, the last
    read of the schedule.
    """
    fixtures: dict[str, Fixture] = {}
    slots: dict[str, dict[str, Fixture]] = defaultdict(dict)
    for row in (row for source in sources for row in source):
        if not (row.get("fixture_id") and row.get("game_date")):
            continue
        read = row.get("source_observed_at_utc") if row.get("fixture_state") else None
        before = fixtures.get(row["fixture_id"])
        fixture = Fixture(
            row["fixture_id"], row["game_date"], row.get("away_team_id") or "", row.get("home_team_id") or "",
            utc_datetime(row["tipoff_utc"]) if row.get("tipoff_utc") else None,
            MOVED if row.get("result_status") == MOVED else row.get("fixture_state") or row.get("result_status") or "",
            utc_datetime(read) if read else verified)
        if (before and before.seen and fixture.seen
                and (before.game_date, before.state) == (fixture.game_date, fixture.state)):
            fixture = replace(fixture, seen=min(before.seen, fixture.seen))
        fixtures[row["fixture_id"]] = slots[row["game_date"]][row["fixture_id"]] = fixture
    return fixtures, dict(slots)


def _verified(rows: Iterable[Mapping]) -> datetime | None:
    """When the schedule was last read from the provider."""
    value = next((row.get("value") for row in rows if row.get("item") == "Last Verified API Update UTC"), None)
    try:
        return utc_datetime(value) if value else None
    except ValueError:
        return None


def read_book(rows: Callable[[str], Iterable[Mapping]]) -> Book:
    """Build the book from the exports. ``rows`` gives the rows of an export by its key, empty when it is missing."""
    # The forecast journal knows only the games with a forecast, as they were then. The results queue has every game
    # whose tipoff has passed, and the line listing the coming ones, both with the present date, tipoff and state.
    fixtures, slots = _schedule(_verified(rows("control_status")), rows("journal_summary"), rows("results_queue"),
                                rows("market_fixtures"))
    lines, uncounted = [], []
    for source in dict.fromkeys(market.source for market in MARKETS):
        found, left = _journal_lines(rows(source), [market for market in MARKETS if market.source == source], fixtures)
        lines += found
        uncounted += left
    book = Book(
        tuple(sorted(lines, key=_time_order)), tuple(uncounted), fixtures,
        {row["fixture_id"]: row for row in rows("q1_forecasts") if row.get("row_type") == "game"},
        frozenset(row["fixture_id"] for row in rows("daily_ensemble")
                  if row.get("fixture_id") and row.get("forecast_data_status") == STALE_DATA), slots)
    nights = book.nights
    return replace(book, lines=tuple(replace(line, known_off=line.off and line.fixture_id in nights[line.game_date][1])
                                     for line in book.lines))


def _time_order(line: Line) -> tuple:
    return line.game_date, line.tipoff, line.fixture_id, ORDER[line.market]


# --- The view: filters, stakes and strategy --------------------------------------------------------------------

EVERY, BEST_GAME, BEST_DAY = "every", "game", "day"
STRATEGIES = {EVERY: "Every pick", BEST_GAME: "Best per game", BEST_DAY: "Best per day"}
MAIN_STRATEGY = BEST_GAME
ALL_TEAMS = "all"


@dataclass(frozen=True, slots=True)
class View:
    """What the reader chose."""

    strategy: str = MAIN_STRATEGY
    stakes: Mapping[str, float] = field(default_factory=lambda: dict(DEFAULT_STAKES))
    team: str = ALL_TEAMS
    product: str = "all"
    period: str = "season"

    @property
    def main_rules(self) -> bool:
        """The main strategy and the default stakes, whatever the filters."""
        return self.strategy == MAIN_STRATEGY and all(self.stakes.get(grade, 0) == stake
                                                      for grade, stake in DEFAULT_STAKES.items())

    @property
    def is_main(self) -> bool:
        """The one view that gets a verdict."""
        return self.main_rules and (self.team, self.product, self.period) == (ALL_TEAMS, "all", "season")


def in_scope(line: Line | Uncounted, team: str = ALL_TEAMS, product: str = "all") -> bool:
    """Whether a line passes the team and market filters. A team has the totals of its games and its own line."""
    market = MARKET[line.market]
    if product != "all" and market.product != product:
        return False
    if team == ALL_TEAMS:
        return True
    return team == {"home": line.home, "away": line.away}[market.side] if market.side else team in (line.away, line.home)


def season(lines: Iterable[Line], today: date) -> int:
    """The season the page shows: that of the newest line, so that the summer keeps the finished one."""
    return max((season_of(line.game_date) for line in lines), default=season_of(today))


def in_period(lines: Sequence[Line], period: str, today: date) -> list[Line]:
    """The lines of the season, or of the last 30 or 7 NBA dates up to today."""
    current = season(lines, today)
    chosen = [line for line in lines if season_of(line.game_date) == current]
    if period not in PERIOD_DAYS:
        return chosen
    first = (today - timedelta(days=PERIOD_DAYS[period] - 1)).isoformat()
    return [line for line in chosen if first <= line.game_date <= today.isoformat()]


def select(lines: Sequence[Line], view: View, today: date) -> list[Line]:
    return [line for line in in_period(lines, view.period, today) if in_scope(line, view.team, view.product)]


def markets_of(view: View) -> list[Market]:
    """The markets the filters leave. With a team chosen, its own Q1 line is the home or the away one, never both."""
    return [market for market in MARKETS if view.product in ("all", market.product)]


# --- Strategies ------------------------------------------------------------------------------------------------


def rank(line: Line) -> tuple:
    """The order of the picks, best first: grade, robust EV, the fixed market order. The rest only breaks ties
    between games. A line without a robust EV (an older pricing method) comes after those that have one."""
    robust = line.ev_robust
    return (GRADES.index(line.grade), robust is None, -(robust or 0.0), ORDER[line.market], line.tipoff,
            line.fixture_id)


def choose(lines: Iterable[Line], stakes: Mapping[str, float], strategy: str,
           first_tipoffs: Mapping[str, datetime]) -> list[Line]:
    """The bets a strategy places among ``lines``, in time order. It never looks at a result: lines that still wait
    for theirs compete too, so a missing score cannot move a bet to another line. Neither can a game postponed after
    the choice: its bet stays and is a refund. Only a game known to be off before the first tipoff takes no part."""
    staked = [line for line in lines if stakes.get(line.grade, 0) > 0 and not line.known_off]
    if strategy == EVERY:
        return sorted(staked, key=_time_order)
    if strategy == BEST_DAY:
        staked = [line for line in staked
                  if line.stored < min(line.tipoff, first_tipoffs.get(line.game_date, line.tipoff))]
    best: dict[tuple, Line] = {}
    for line in sorted(staked, key=rank):
        best.setdefault((line.game_date,) if strategy == BEST_DAY else (line.game_date, line.fixture_id), line)
    return sorted(best.values(), key=_time_order)


def per_game(view: View) -> list[str]:
    """The markets in which one game can give a bet with the present filters, by name."""
    names, one_team = [], False
    for market in markets_of(view):
        if market.side and view.team != ALL_TEAMS:
            if not one_team:
                names.append(f"Q1 {view.team}")
            one_team = True
        else:
            names.append(market.label if market.side or market.product == "q1" else "full-game total")
    return names


def strategy_text(view: View) -> str:
    if view.strategy == BEST_GAME:
        return "One bet per game: the highest grade, then the highest robust EV, then a fixed order of markets."
    if view.strategy == BEST_DAY:
        return ("One bet per NBA date, chosen in the same order among all its games. Only lines stored before the "
                "first tipoff of that night count.")
    names = per_game(view)
    count = (f"With these filters a game can give one bet: {names[0]}." if len(names) == 1
             else f"With these filters a game can give up to {len(names)} bets: {', '.join(names)}.")
    return f"Every line with a stake is a separate bet. {count}"


# --- What the bets earned --------------------------------------------------------------------------------------


def gain(line: Line, stake: float) -> float:
    """The realised profit of a finished bet."""
    if line.result == WON:
        return stake * (line.odds - 1)
    return -stake if line.result == LOST else 0.0


@dataclass(frozen=True, slots=True)
class Day:
    game_date: str
    profit: float  # Since the start, at the end of this date.
    low: float
    high: float
    bets: int


@dataclass(frozen=True, slots=True)
class Track:
    """The settled bets of one view and what coin flips at the same stakes and odds would give."""

    won: int = 0
    lost: int = 0
    refunded: int = 0
    waiting: int = 0
    void: int = 0  # Refunded because the game was postponed or moved. Not in the settled count.
    profit: float = 0.0
    staked: float = 0.0  # Refunded stakes are left out, as on the Evaluation page.
    coin: float = 0.0  # The mean profit of coin flips.
    variance: float = 0.0
    drop: float = 0.0  # The biggest fall from the best point so far, counted day by day.
    break_even: float | None = None  # The win rate at which equal stakes at these odds earn nothing.
    equal_stakes: bool = True
    equal_odds: bool = True
    days: tuple[Day, ...] = ()

    @property
    def settled(self) -> int:
        return self.won + self.lost + self.refunded

    @property
    def decided(self) -> int:
        return self.won + self.lost

    @property
    def win_rate(self) -> float | None:
        return self.won / self.decided if self.decided else None

    @property
    def per_100(self) -> float | None:
        return 100 * self.profit / self.staked if self.staked else None

    @property
    def coin_per_100(self) -> float | None:
        return 100 * self.coin / self.staked if self.staked else None

    @property
    def low(self) -> float:
        return self.coin - Z * math.sqrt(self.variance)

    @property
    def high(self) -> float:
        return self.coin + Z * math.sqrt(self.variance)


def track(bets: Iterable[Line], stakes: Mapping[str, float]) -> Track:
    """Follow the chosen bets date by date.

    A coin-flip bet wins with probability 0.5 at its stored odds, so its profit has the mean s(o/2 - 1) and the
    standard deviation s o/2. Bets on one game are taken to win or lose together: their deviations add up before
    they are squared, which makes the range wider.
    """
    bets = sorted(bets, key=_time_order)
    finished = [line for line in bets if line.settled]
    by_day: dict[str, list[Line]] = defaultdict(list)
    for line in finished:
        by_day[line.game_date].append(line)
    profit = coin = variance = peak = drop = 0.0
    days = []
    for day, members in by_day.items():
        games: dict[str, float] = defaultdict(float)
        for line in members:
            stake = stakes[line.grade]
            profit += gain(line, stake)
            if line.result != REFUNDED:
                coin += stake * (line.odds / 2 - 1)
                games[line.fixture_id] += stake * line.odds / 2
        variance += sum(value * value for value in games.values())
        peak = max(peak, profit)
        drop = max(drop, peak - profit)
        half = Z * math.sqrt(variance)
        days.append(Day(day, profit, coin - half, coin + half, len(members)))
    decided = [line for line in finished if line.result != REFUNDED]
    return Track(
        won=sum(line.result == WON for line in finished), lost=sum(line.result == LOST for line in finished),
        refunded=len(finished) - len(decided), waiting=sum(not line.settled and not line.void for line in bets),
        void=sum(line.void for line in bets), profit=profit,
        staked=sum(stakes[line.grade] for line in decided), coin=coin, variance=variance, drop=drop,
        break_even=len(decided) / sum(line.odds for line in decided) if decided else None,
        equal_stakes=len({stakes[line.grade] for line in decided}) < 2,
        equal_odds=len({line.odds for line in decided}) < 2, days=tuple(days))


# --- The verdict -----------------------------------------------------------------------------------------------

TOO_EARLY, BETTER, INSIDE, WORSE = "too early", "better", "inside", "worse"
VERDICTS = {
    TOO_EARLY: "Too early to say", BETTER: "Better than luck usually gives", INSIDE: "No sign of skill so far",
    WORSE: "Worse than luck usually gives",
}


@dataclass(frozen=True, slots=True)
class Verdict:
    state: str
    settled: int  # Settled bets now.
    read_at: int = 0  # Settled bets at the reading; 0 when there is none yet.
    profit: float = 0.0
    low: float = 0.0
    high: float = 0.0

    @property
    def next_reading(self) -> int:
        return (self.settled // READ_EVERY + 1) * READ_EVERY

    @property
    def supports(self) -> bool:
        """Whether the live record speaks for the picks: better than luck and in profit. Coin flips lose, so after
        many bets a result can be better than luck and still lose money."""
        return self.state == BETTER and self.profit > 0


def read_verdict(bets: Iterable[Line], stakes: Mapping[str, float]) -> Verdict:
    """Compare the first 100, 200, 300... settled bets, in tipoff order, with the coin-flip range. Between two
    readings the verdict stays as it was, so it cannot be caught at a good moment."""
    settled = sorted((line for line in bets if line.settled), key=_time_order)
    read_at = len(settled) // READ_EVERY * READ_EVERY
    if not read_at:
        return Verdict(TOO_EARLY, len(settled))
    then = track(settled[:read_at], stakes)
    state = BETTER if then.profit > then.high else WORSE if then.profit < then.low else INSIDE
    return Verdict(state, len(settled), read_at, then.profit, then.low, then.high)


def main_verdict(book: Book, today: date) -> Verdict:
    """The verdict of the main view, whatever is chosen on the page."""
    view = View()
    return read_verdict(choose(select(book.lines, view, today), view.stakes, view.strategy, book.first_tipoffs),
                        view.stakes)


# --- Grades ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class GradeCell:
    grade: str
    won: int
    lost: int
    break_even: float | None

    @property
    def rate(self) -> float | None:
        return self.won / (self.won + self.lost) if self.won + self.lost else None


def grade_table(lines: Sequence[Line], view: View) -> dict[str, list[GradeCell]]:
    """Win rate of every finished pick by grade and market, whatever the stakes and the strategy.

    The two one-team markets share one column, as on the Evaluation page.
    """
    columns: dict[str, list[str]] = {}
    for market in markets_of(view):
        name = market.label if not market.side else "Q1, one team" if view.team == ALL_TEAMS else f"Q1, {view.team}"
        columns.setdefault(name, []).append(market.key)
    table = {}
    for name, keys in columns.items():
        table[name] = []
        for grade in GRADES:
            decided = [line for line in lines if line.market in keys and line.grade == grade
                       and line.result in (WON, LOST)]
            won = sum(line.result == WON for line in decided)
            table[name].append(GradeCell(grade, won, len(decided) - won,
                                         len(decided) / sum(line.odds for line in decided) if decided else None))
    return table


# --- Tonight ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TonightRow:
    line: Line
    chosen: bool
    stake: float
    tipoff: datetime
    checks: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Tonight:
    game_date: str
    games: int  # Games of the date that are not postponed.
    rows: tuple[TonightRow, ...] = ()
    uncounted: tuple[Uncounted, ...] = ()
    graded: int = 0  # Graded lines that pass the filters, listed or not.

    @property
    def bets(self) -> list[TonightRow]:
        return [row for row in self.rows if row.chosen]

    @property
    def open_bets(self) -> list[TonightRow]:
        """The bets without a result or a refund: only these can still win or lose."""
        return [row for row in self.bets if not row.line.settled and not row.line.void]

    @property
    def stake(self) -> float:
        return sum(row.stake for row in self.open_bets)

    @property
    def all_win(self) -> float:
        return sum(row.stake * (row.line.odds - 1) for row in self.open_bets)

    @property
    def shared_games(self) -> list[str]:
        """The games with more than one bet."""
        games = Counter((row.line.fixture_id, row.line.game) for row in self.open_bets)
        return sorted(game for (_, game), bets in games.items() if bets > 1)


def age_text(age: timedelta) -> str:
    minutes = max(0, int(age.total_seconds() // 60))
    if minutes < 60:
        return f"{minutes} min ago"
    hours = minutes // 60
    if hours < 48:
        return f"{hours} hour{'' if hours == 1 else 's'} ago"
    return f"{hours // 24} days ago"


def checks(line: Line, book: Book, now: datetime) -> tuple[str, ...]:
    """What to look at before a bet, only from facts the exports have."""
    found = []
    fixture = book.fixtures.get(line.fixture_id)
    tipoff = (fixture.tipoff if fixture else None) or line.tipoff
    if line.settled:
        return ("Finished: see Every bet",)
    if line.void:
        return ("The game was postponed or moved: a bet on it is a refund",)
    if tipoff <= now:
        found.append("The game has started, too late to bet")
    if line.fixture_id in book.stale:
        found.append("The forecast uses stale data")
    flags = book.flags.get(line.fixture_id)
    if MARKET[line.market].product == "full":
        side = lineup_side(flags)
        if side:
            found.append(f"Two or more core players of {side} are missing; this forecast does not know it")
        elif str((flags or {}).get("flag_status") or "").lower() != CONFIRMED:
            found.append("Missing players were not entered for both teams")
    elif line.flags != CONFIRMED:
        found.append("Missing players were not entered for both teams")
    age = now - line.entered
    found.append(f"Line entered {age_text(age)}{', check it again' if age >= OLD_LINE else ''}")
    return tuple(found)


def nba_today(now: datetime) -> date:
    return now.astimezone(LEAGUE_ZONE).date()


def tonight(book: Book, view: View, now: datetime) -> Tonight:
    """The bets of the current NBA date by the chosen rules, and the graded lines that were not chosen."""
    day = nba_today(now).isoformat()

    games = {row.fixture_id for row in book.fixtures.values() if not row.off(day)}
    games |= {row.fixture_id for row in (*book.lines, *book.uncounted)
              if row.game_date == day and row.fixture_id not in book.fixtures}
    dated = [line for line in book.lines if line.game_date == day and in_scope(line, view.team, view.product)]
    lines = [line for line in dated if not line.known_off]
    called_off = [Uncounted(line.fixture_id, day, line.away, line.home, line.market,
                            "Postponed or moved before the first tipoff") for line in dated if line.known_off]
    chosen = set(choose(lines, view.stakes, view.strategy, book.first_tipoffs))
    rows = []
    for line in lines:
        if line in chosen or line.grade != "PASS" or view.stakes.get(line.grade, 0) > 0:
            fixture = None if line.off else book.fixtures.get(line.fixture_id)
            rows.append(TonightRow(line, line in chosen, view.stakes[line.grade] if line in chosen else 0.0,
                                   (fixture.tipoff if fixture else None) or line.tipoff, checks(line, book, now)))
    rows.sort(key=lambda row: (not row.chosen, row.tipoff, rank(row.line)))
    return Tonight(day, len(games), tuple(rows), (*called_off, *(
        row for row in book.uncounted if row.game_date == day and row.fixture_id in games
        and in_scope(row, view.team, view.product))), len(lines))


# --- Sentences -------------------------------------------------------------------------------------------------

SPACE, MINUS = "\u00a0", "\u2212"


def _amount(value: float) -> str:
    """Whole amounts without decimals, others with two."""
    size = abs(value)
    text = f"{size:,.0f}" if abs(size - round(size)) < 0.005 else f"{size:,.2f}"
    return text.replace(",", SPACE)


def money(value: float) -> str:
    """A profit or a loss, always with its sign."""
    sign = "" if abs(value) < 0.005 else "+" if value > 0 else MINUS
    return f"{sign}{_amount(value)}{SPACE}{CURRENCY}"


def plain(value: float) -> str:
    return f"{_amount(value)}{SPACE}{CURRENCY}"


def percent(value: float | None) -> str:
    return "–" if value is None else f"{100 * value:.1f}%"


def day_text(day: str | date) -> str:
    moment = date.fromisoformat(day) if isinstance(day, str) else day
    return f"{moment.day} {moment:%b %Y}"


def plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def result_sentence(result: Track) -> str:
    """The profit in one plain sentence."""
    if not result.settled:
        return "No settled bet matches your choices here."
    text = f"{result.won} of {plural(result.decided, 'bet')} won"
    text += f", {result.refunded} refunded" if result.refunded else ""
    text += f", {result.void} refunded because the game was postponed or moved. " if result.void else ". "
    if not result.decided:
        return "Every stake came back."
    if not result.equal_stakes:
        return text + "Your stakes differ, so the profit depends on which bets won."
    needed = math.ceil(result.break_even * result.decided - 1e-9)
    if not result.equal_odds and (result.won >= needed) != (result.profit > -0.005):
        return text + "The odds differ, so the profit depends on which bets won."
    if result.profit > 0.005:
        return text + "That was enough to make money at these odds."
    if result.profit < -0.005:
        return (text + f"That was too few to make money: at these odds about {plural(needed, 'win')} "
                       f"{'was' if needed == 1 else 'were'} needed.")
    return text + "That was just enough to break even."


def verdict_sentence(verdict: Verdict) -> str:
    """Why the main view reads as it does."""
    if verdict.state == TOO_EARLY:
        return (f"There {'is' if verdict.settled == 1 else 'are'} {plural(verdict.settled, 'settled bet')} so far. The "
                f"first reading is at {READ_EVERY}; before that, a good or bad run says very little.")
    place = {BETTER: "above that range", WORSE: "below that range", INSIDE: "inside that range"}[verdict.state]
    text = (f"Read at {verdict.read_at} settled bets: coin flips would usually end between {money(round(verdict.low))} "
            f"and {money(round(verdict.high))}. The picks ended at {money(verdict.profit)}, {place}. The next reading is at "
            f"{verdict.next_reading} settled bets.")
    if verdict.state == BETTER and not verdict.supports:
        text += " They still lost money: coin flips lose too, because of the bookmaker's margin."
    return text


def real_money_sentence(verdict: Verdict) -> str:
    """The one sentence of Tonight on betting real money."""
    if verdict.supports:
        return ("Past tests did not support betting real money. The live record is now better than luck usually gives, "
                "but luck alone can do that too.")
    live = {
        TOO_EARLY: f"the live record is too short to judge ({verdict.settled} of {READ_EVERY} settled bets)",
        INSIDE: "the live record looks the same as coin flips",
        WORSE: "the live record is worse than coin flips usually give",
        BETTER: "the live record still loses money",
    }[verdict.state]
    return f"Past tests do not support betting real money, and {live}."
