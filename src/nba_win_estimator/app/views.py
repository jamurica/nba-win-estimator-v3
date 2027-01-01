"""What I think of a game before it starts, also when I do not bet, and how good that was. No Streamlit here.

A view is my side of one line, my chance for it and a reason. It is kept in the bets file under a kind of its own, which
versions before v5.11.0 never look at. Every change is a new revision, and only what was saved before tipoff counts. No
proposal, stake or forecast reads it.

The rule of the reading is fixed in docs/METHODOLOGY.md, "My own view", before the first view was written: no verdict
below 100 views with a result, then at the first 100, 200, 300... the 99% interval of the closing-line readings.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime

from .. import bets_store, market_store, market_values
from ..bets_store import READING, VIEW, BetsError, Change, Entry
from ..closing_lines import reading_interval
from ..current_data import utc_datetime
from ..market_values import SIDES, WINNER
from .coupons import Scores, line_error
from .summary import MARKET, MARKETS, Fixture, Line, _number

REASONS = {"absence": "Absence", "rotation": "Rotation or minutes", "tired": "Tired team", "style": "Style of play", "form": "Form",
           "line": "The line looks wrong", "feeling": "Feeling", "other": "Other"}
VIEW_MARKETS = (*(market.key for market in MARKETS), WINNER)
LOWEST, HIGHEST = 1, 99  # Percent: nobody is certain before a game.
NOTE_LIMIT = 300
READ_EVERY = 100
READ_KEY = "view"  # Of a stored reading: "view:100" holds the names of its views.
SMALL = 1e-9

WAITING, OFF, PUSH, RIGHT, WRONG = "Waiting", "Does not count: postponed or moved", "Push", "Right", "Wrong"
TOO_EARLY, BETTER, WORSE, NO_DIFFERENCE, FEW_DATES = "early", "better", "worse", "none", "dates"


class ViewError(BetsError):
    """Everything that is wrong with a typed view."""

    def __init__(self, errors: Sequence[str]):
        super().__init__("; ".join(errors))
        self.errors = list(errors)


@dataclass(frozen=True, slots=True)
class View:
    """One view as it stands."""

    fixture_id: str
    game_date: str
    away: str
    home: str
    market: str
    side: str
    line: float | None  # None for the winner.
    chance: float  # Mine, for my side.
    reason: str
    note: str
    shown: bool  # The program's pick and grade were in sight when I wrote it, or before.
    tipoff: datetime
    line_chance: float | None  # That of the line for my side.
    line_source: str
    saved_at: datetime
    revision: int

    @property
    def key(self) -> str:
        return view_key(self.fixture_id, self.game_date, self.market)

    @property
    def game(self) -> str:
        return f"{self.away} @ {self.home}"

    @property
    def text(self) -> str:
        """For example "Q1 home: DEN Over 29.5"."""
        if self.market == WINNER:
            return f"Winner: {self.home if self.side == 'HOME' else self.away}"
        market = MARKET[self.market]
        team = {"home": f"{self.home} ", "away": f"{self.away} "}.get(market.side, "")
        return f"{market.short}: {team}{self.side.capitalize()} {self.line:.1f}"


def view_key(fixture_id: str, game_date: str, market: str) -> str:
    return "|".join((fixture_id, game_date, market))


def _view(entry: Entry) -> View:
    body = entry.body
    return View(body["fixture_id"], body["game_date"], body["away"], body["home"], body["market"], body["side"], body["line"],
                float(body["chance"]), body["reason"], body.get("note") or "", bool(body["shown"]), utc_datetime(body["tipoff_utc"]),
                body.get("line_chance"), body.get("line_source") or "", entry.recorded_at, entry.revision)


# --- Writing ----------------------------------------------------------------------------------------------------------


def closed(game: Fixture, day: str, now: datetime) -> str:
    """Why no view can be written for a game any more; empty while it can."""
    if game.off(day):
        return "The game was postponed or moved"
    if game.tipoff is None:
        return "The start of the game is not known"
    return "The game has started, so your view is locked" if now >= game.tipoff else ""


def change(entries: Iterable[Entry], game: Fixture, day: str, market: str, *, side: str, line: float | None, percent: float | None,
           reason: str | None, now: datetime, note: str = "", shown: bool = False, line_chance: float | None = None,
           line_source: str = "") -> Change | None:
    """The new revision of a view, checked; None when it says the same as the last one. ``ViewError`` lists what is wrong.

    That the program's pick was in sight once stays true in every later revision.
    """
    errors = [text] if (text := closed(game, day, now)) else []
    if market not in VIEW_MARKETS:
        errors.append("choose a market")
    elif side not in SIDES[market]:
        errors.append("Choose your side")
    if market in MARKET and (problem := line_error(line, market)):
        errors.append(problem)
    if percent is None or not LOWEST <= percent <= HIGHEST:
        errors.append(f"Your chance is a number from {LOWEST} to {HIGHEST} percent")
    if reason not in REASONS:
        errors.append("Choose a reason")
    if errors:
        raise ViewError(errors)
    key = view_key(game.fixture_id, day, market)
    held = bets_store.latest(entries, VIEW).get(key)
    seen = shown or any(entry.body.get("shown") for entry in entries if entry.kind == VIEW and entry.key == key)
    body = {"fixture_id": game.fixture_id, "game_date": day, "away": game.away, "home": game.home, "market": market, "side": side,
            "line": None if market == WINNER else float(line), "chance": round(percent / 100, 4), "reason": reason,
            "note": note.strip()[:NOTE_LIMIT], "shown": seen, "tipoff_utc": bets_store.text(game.tipoff),
            "line_chance": None if line_chance is None else round(line_chance, 6), "line_source": line_source}
    same = held is not None and all(held.body.get(name) == body[name] for name in ("side", "line", "chance", "reason", "note", "shown"))
    return None if same else Change(VIEW, key, body, held.revision if held else 0)


def withdrawal(entries: Iterable[Entry], game: Fixture, day: str, market: str, now: datetime) -> Change:
    """Take a view back before the game. Every revision stays in the file."""
    if text := closed(game, day, now):
        raise ViewError([text])
    key = view_key(game.fixture_id, day, market)
    held = bets_store.latest(entries, VIEW).get(key)
    if held is None:
        raise ViewError(["There is no view to take back"])
    return Change(VIEW, key, {**held.body, "removed": True}, held.revision)


# --- Reading back -----------------------------------------------------------------------------------------------------


def read(entries: Iterable[Entry], fixtures: Mapping[str, Fixture]) -> list[View]:
    """The views that count, in the order of the games: of each the last revision from before tipoff.

    The start known now counts as well as the one known when I saved. A game that began earlier than planned locks the view
    at its real start as far as the schedule has it.
    """
    last: dict[str, Entry] = {}
    for entry in entries:
        if entry.kind != VIEW:
            continue
        starts = [utc_datetime(entry.body["tipoff_utc"])]
        game = fixtures.get(entry.body["fixture_id"])
        if game is not None and game.tipoff is not None and game.game_date == entry.body["game_date"]:
            starts.append(game.tipoff)
        if entry.recorded_at < min(starts) and (entry.key not in last or entry.revision > last[entry.key].revision):
            last[entry.key] = entry
    found = [_view(entry) for entry in last.values() if not entry.body.get("removed")]
    return sorted(found, key=lambda view: (view.tipoff, view.key))


def result(view: View, scores: Scores) -> str:
    """Whether my side won. A game that was postponed or moved does not count, and a push says nothing."""
    game = scores.fixtures.get(view.fixture_id)
    if game is not None and (game.off(view.game_date) or (game.away, game.home) != (view.away, view.home)):
        return OFF
    if view.market == WINNER:
        final = scores.finals.get(view.fixture_id)
        if final is None:
            return WAITING
        value = float(final[0] - final[1])
    else:
        points = scores.points.get((view.fixture_id, view.market))
        if points is None:
            return WAITING
        value = points - view.line
    if abs(value) < SMALL:
        return PUSH
    return RIGHT if (value > 0) == (view.side == SIDES[view.market][0]) else WRONG


def closing(view: View, lines: Mapping[tuple[str, str, str], float], entries: Sequence[market_store.Entry]) -> float | None:
    """How far the closing line went my way: in points, and in chance for the winner. None without a closing line.

    ``lines`` holds the closing lines of the totals and the first quarter by game, date and market.
    """
    if view.market != WINNER:
        end = lines.get((view.fixture_id, view.game_date, view.market))
        return None if end is None else (end - view.line) * (1 if view.side == "OVER" else -1)
    game = {"fixture_id": view.fixture_id, "game_date": view.game_date, "away_team_id": view.away, "home_team_id": view.home}
    found = market_values.closings(entries, game, WINNER)
    fair = market_values.fair_chances(found.first, found.second) if found else None
    if fair is None or view.line_chance is None:
        return None
    return fair[0 if view.side == "HOME" else 1] - view.line_chance


def closing_lines_of(rows: Iterable[Mapping]) -> dict[tuple[str, str, str], float]:
    """The closing line of every game and market in the closing-line export."""
    names = {"Total": "full", "Q1 total": "q1_total", "Q1 home": "q1_home", "Q1 away": "q1_away"}
    return {(row["fixture_id"], row["game_date"], names[row["market"]]): value for row in rows
            if row.get("market") in names and (value := _number(row.get("closing_line"))) is not None}


@dataclass(frozen=True, slots=True)
class Judged:
    """A view with what became of it."""

    view: View
    result: str
    moved: float | None = None

    @property
    def decided(self) -> bool:
        return self.result in (RIGHT, WRONG)

    @property
    def compared(self) -> bool:
        return self.decided and self.view.line_chance is not None

    def brier(self, chance: float) -> float:
        """The squared distance of a chance from what happened."""
        return (chance - (self.result == RIGHT)) ** 2

    @property
    def difference(self) -> float:
        """My Brier score less that of the line; below 0 mine was closer."""
        return self.brier(self.view.chance) - self.brier(self.view.line_chance)


def judge(views: Iterable[View], scores: Scores, lines: Mapping[tuple[str, str, str], float],
          entries: Sequence[market_store.Entry] = ()) -> list[Judged]:
    return [Judged(view, result(view, scores), closing(view, lines, entries)) for view in views]


@dataclass(frozen=True, slots=True)
class Reading:
    """Me against the line at the first 100, 200, 300... views with a result and a chance of the line."""

    state: str = TOO_EARLY
    read_at: int = 0
    mean: float | None = None
    low: float | None = None
    high: float | None = None
    fresh: Mapping[int, tuple[str, ...]] = None  # Readings that are not stored yet: the names of their views.


def reading(judged: Sequence[Judged], entries: Iterable[Entry] = ()) -> Reading:
    """The last reading. The views of a reading are stored by name, so a result that comes late changes none of them."""
    found = [one for one in judged if one.compared]
    by_key = {one.view.key: one for one in found}
    stored = {int(key.split(":")[1]): entry.body["keys"] for key, entry in bets_store.latest(entries, READING).items()
              if key.startswith(f"{READ_KEY}:")}
    fresh = {count: tuple(one.view.key for one in found[:count]) for count in range(READ_EVERY, len(found) + 1, READ_EVERY) if count not in stored}
    counts = sorted({*stored, *fresh})
    if not counts:
        return Reading(fresh={})
    last = counts[-1]
    chosen = [by_key[key] for key in (stored.get(last) or fresh[last]) if key in by_key]
    values = [one.difference for one in chosen]
    mean = sum(values) / len(values) if values else None
    ends = reading_interval(values, [date.fromisoformat(one.view.game_date) for one in chosen]) if values else None
    if ends is None:
        return Reading(FEW_DATES, last, mean, fresh=fresh)
    state = BETTER if ends["high"] < 0 else WORSE if ends["low"] > 0 else NO_DIFFERENCE
    return Reading(state, last, mean, ends["low"], ends["high"], fresh)


def reading_changes(found: Reading) -> list[Change]:
    return [Change(READING, f"{READ_KEY}:{count}", {"keys": list(keys)}) for count, keys in (found.fresh or {}).items()]


@dataclass(frozen=True, slots=True)
class Group:
    """Counts of some views. Only numbers: a group of its own never gets a verdict."""

    views: int = 0
    decided: int = 0
    right: int = 0
    expected: float | None = None  # The mean of my chances of the decided ones.
    compared: int = 0
    mine: float | None = None  # Brier scores of the compared ones.
    line: float | None = None
    closed: int = 0
    toward: int = 0
    away: int = 0

    @property
    def same(self) -> int:
        return self.closed - self.toward - self.away


def group(judged: Iterable[Judged]) -> Group:
    judged = [one for one in judged if one.result != OFF]
    decided, compared = [one for one in judged if one.decided], [one for one in judged if one.compared]
    moved = [one.moved for one in judged if one.moved is not None]
    mean = lambda values: sum(values) / len(values) if values else None  # noqa: E731
    return Group(len(judged), len(decided), sum(one.result == RIGHT for one in decided), mean([one.view.chance for one in decided]),
                 len(compared), mean([one.brier(one.view.chance) for one in compared]),
                 mean([one.brier(one.view.line_chance) for one in compared]), len(moved), sum(one > SMALL for one in moved),
                 sum(one < -SMALL for one in moved))


def by_reason(judged: Iterable[Judged]) -> list[tuple[str, Group]]:
    judged = list(judged)
    return [(REASONS[name], found) for name in REASONS if (found := group(one for one in judged if one.view.reason == name)).views]


# --- What the page offers ---------------------------------------------------------------------------------------------


def line_for(day: str, game: Fixture, market: str, stored: Iterable[Line], own: Mapping[str, market_values.Own], main: float | None) -> float | None:
    """The line to start from: my stored one, else the one I typed, else Pinnacle's main line."""
    if market == WINNER:
        return None
    key = (game.fixture_id, day, market)
    if found := next((line for line in stored if line.key == key), None):
        return found.line
    mine = own.get(market_values.key(identity(game, day), market))
    return mine.line if mine is not None and mine.line is not None else main


def identity(game: Fixture, day: str) -> dict:
    return {"fixture_id": game.fixture_id, "game_date": day, "away_team_id": game.away, "home_team_id": game.home}


def percent(value: float) -> str:
    return f"{100 * value:.0f}%"
