"""The week in review: Monday to Sunday of NBA dates. No Streamlit here.

It describes one week from what is stored and judges nothing. A miss is shown with stored facts only, never with a reason.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from .. import closing_lines
from ..current_data import utc_datetime
from ..demo_guard import refuse_on_demo
from ..forecast_ledger import CLOSING_MARKETS
from ..matchups_lines import MOVED, VOID
from ..player_status import OUT
from ..team_trends import Played
from . import coupons as coupon_rules
from . import notes, portfolio
from .summary import (
    CURRENCY,
    LOST,
    MARKET,
    OFF_STATES,
    REFUNDED,
    WON,
    Book,
    _number,
    day_text,
    money,
    plural,
)

MISSES = 5
BLOWOUT = 20  # A final margin that the page calls a blowout.
LATE = timedelta(hours=24)  # A result first seen this long after tipoff came late.
OUT_NAMES = 6  # At most this many names per team.
ERRORS = (("market_journal", "", "ensemble_total", "final_total", "full"), ("q1_journal", "total_", "total_forecast", "total_actual", "q1_total"),
          ("q1_journal", "home_", "home_forecast", "home_actual", "q1_home"), ("q1_journal", "away_", "away_forecast", "away_actual", "q1_away"))
LABELS = {label: market for market, label in closing_lines.MARKET_LABELS.items()}  # Of clv_lines.csv.
CLOSING_TITLES = {"total": "total", "q1_total": "Q1 total", "q1_home": "Q1 home", "q1_away": "Q1 away"}
WARNING = "This week shows what happened and what is still missing. It is far too short to judge the model: that needs hundreds of games."


@dataclass(frozen=True, slots=True)
class Week:
    first: date

    @property
    def last(self) -> date:
        return self.first + timedelta(days=6)

    def __contains__(self, day: object) -> bool:
        return self.first.isoformat() <= str(day) <= self.last.isoformat()

    @property
    def text(self) -> str:
        return f"{day_text(self.first)} to {day_text(self.last)}"


def week_of(day: date) -> Week:
    return Week(day - timedelta(days=day.weekday()))


@dataclass(frozen=True, slots=True)
class Error:
    """The average distance from the real points of our number and of the line, on the same games."""

    market: str
    games: int
    ours: float
    line: float


@dataclass(frozen=True, slots=True)
class Miss:
    game_date: str
    game: str
    forecast: float
    line: float
    real: float
    facts: tuple[str, ...]

    @property
    def size(self) -> float:
        return self.real - self.forecast


@dataclass(frozen=True, slots=True)
class Open:
    """Something I have not typed. ``days`` is how many are left for it; None when it is too late."""

    text: str
    days: int | None


@dataclass(frozen=True, slots=True)
class Review:
    week: Week
    games: int = 0  # Finished ones.
    errors: tuple[Error, ...] = ()
    misses: tuple[Miss, ...] = ()
    picks: tuple[tuple[str, int, int, int, int], ...] = ()  # Grade, won, lost, refunded, waiting.
    coupons: tuple[portfolio.Kind, ...] = ()
    open_coupons: int = 0
    closing: tuple[tuple[str, int, int], ...] = ()  # Market, lines, those with a closing line.
    todo: tuple[Open, ...] = ()
    gone: tuple[str, ...] = ()  # What can no longer be typed.

    @property
    def empty(self) -> bool:
        return not (self.games or self.errors or any(sum(row[1:]) for row in self.picks) or self.coupons or self.closing or self.todo or self.gone)


@dataclass(frozen=True, slots=True)
class Sources:
    """Everything the review reads, so that it can be tested without files."""

    book: Book
    rows: Mapping[str, Sequence[Mapping]]  # Exports by key.
    coupons: Sequence[coupon_rules.Settled] = ()
    played: Sequence[Played] = ()
    statuses: Mapping[tuple[str, str], Mapping[str, Sequence[str]]] = field(default_factory=dict)  # Out by game and team.
    player_lines: Sequence[Mapping] = ()


def errors_of(sources: Sources, week: Week) -> list[Error]:
    found = []
    for table, prefix, forecast, actual, market in ERRORS:
        rows = [values for row in _used(sources, table, week) if None not in (
            values := (_number(row.get(forecast)), _number(row.get(f"{prefix}line")), _number(row.get(actual))))]
        if rows:
            found.append(Error(market, len(rows), sum(abs(real - ours) for ours, _, real in rows) / len(rows),
                               sum(abs(real - line) for _, line, real in rows) / len(rows)))
    return found


def _used(sources: Sources, table: str, week: Week) -> list[Mapping]:
    return [row for row in sources.rows.get(table, ()) if row.get("used_in_evaluation") == "Yes" and row.get("game_date") in week]


def misses_of(sources: Sources, week: Week) -> list[Miss]:
    """The largest errors of our full-game total among the games of the table above it."""
    found = []
    for row in _used(sources, "market_journal", week):
        values = _number(row.get("ensemble_total")), _number(row.get("line")), _number(row.get("final_total"))
        if None not in values:
            found.append(Miss(row["game_date"], f"{row['away_team_id']} @ {row['home_team_id']}", *values, facts_of(sources, row)))
    return sorted(found, key=lambda one: (-abs(one.size), one.game_date, one.game))[:MISSES]


def facts_of(sources: Sources, row: Mapping) -> tuple[str, ...]:
    """What is stored about a game that ended far from our number."""
    facts, home, away = [], row["home_team_id"], row["away_team_id"]
    played = next((game for game in sources.played if (game.day.isoformat(), game.home, game.away) == (row["game_date"], home, away)), None)
    queue = next((one for one in sources.rows.get("results_queue", ()) if one.get("fixture_id") == row["fixture_id"]), {})
    scores = (played.home_points, played.away_points) if played else (_number(queue.get("actual_home_score")), _number(queue.get("actual_away_score")))
    if played and played.overtimes:
        facts.append("overtime" if played.overtimes == 1 else f"{played.overtimes} overtimes")
    if None not in scores and abs(scores[0] - scores[1]) >= BLOWOUT:
        facts.append(f"a blowout: {home if scores[0] > scores[1] else away} by {abs(scores[0] - scores[1]):.0f}")
    out = sources.statuses.get((row["fixture_id"], row["game_date"]), {})
    for team in (away, home):
        if names := list(out.get(team, ())):
            more = f" and {len(names) - OUT_NAMES} more" if len(names) > OUT_NAMES else ""
            facts.append(f"{team} without {', '.join(names[:OUT_NAMES])}{more}")
    seen, tipoff = queue.get("status_first_seen_utc"), queue.get("tipoff_utc")
    if seen and tipoff and utc_datetime(seen) - utc_datetime(tipoff) > LATE:
        facts.append(f"the result came {(utc_datetime(seen) - utc_datetime(tipoff)).total_seconds() / 3600:.0f} hours after tipoff")
    return tuple(facts)


def out_players(entries: Iterable) -> dict[tuple[str, str], dict[str, list[str]]]:
    """Who was marked Out when the page Matchups last saved a game before its tipoff."""
    found: dict[tuple[str, str], tuple[int, dict]] = {}
    for entry in entries:
        body = entry.body
        if entry.recorded_at >= utc_datetime(body["tipoff_utc"]):
            continue
        key = body["fixture_id"], body["game_date"]
        if key not in found or entry.revision > found[key][0]:
            found[key] = entry.revision, {team["team"]: [row["athlete_name"] for row in team["players"] if row.get("status") == OUT]
                                          for team in body["teams"].values()}
    return {key: teams for key, (_, teams) in found.items()}


def _days_left(tipoff: datetime, now: datetime) -> int:
    """Whole days until the seven days for a closing line are over."""
    return max(0, (tipoff + closing_lines.WINDOW - now).days)


def _closing(sources: Sources, week: Week, now: datetime) -> tuple[list[tuple[str, int, int]], list[Open], list[str]]:
    """The closing lines of my priced lines: how many there are, which are missing, and which are too late."""
    counts = {market: [0, 0] for market in CLOSING_MARKETS}
    todo, late = [], 0
    open_games: dict[tuple[str, str], list[str]] = {}
    # Every priced line, also of old weeks. The list of games for typing holds only the last seven days.
    for row in sources.rows.get("clv_lines", ()):
        game, market = sources.book.fixtures.get(row.get("fixture_id")), LABELS.get(row.get("market"))
        if row.get("game_date") not in week or market is None or game is None or game.game_date != row["game_date"] \
                or game.tipoff is None or game.state in OFF_STATES:
            continue
        counts[market][0] += 1
        if _number(row.get("closing_line")) is not None:
            counts[market][1] += 1
        elif now >= game.tipoff:
            if closing_lines.window_error(game.tipoff, now):
                late += 1
            else:
                open_games.setdefault((game.game_date, game.fixture_id), []).append(market)
    for (day, fixture_id), markets in sorted(open_games.items()):
        game = sources.book.fixtures[fixture_id]
        names = ", ".join(CLOSING_TITLES[market] for market in CLOSING_MARKETS if market in markets)
        todo.append(Open(f"{day_text(day)}, {game.away} @ {game.home}: closing {names}", _days_left(game.tipoff, now)))
    gone = [f"{plural(late, 'closing line')}: more than 7 days have passed since tipoff"] if late else []
    return [(CLOSING_TITLES[market], *values) for market, values in counts.items() if values[0]], todo, gone


def _never_typed(sources: Sources, week: Week, now: datetime) -> tuple[list[Open], list[str]]:
    """Games without my total or Q1 lines. A line counts only when it was stored before tipoff."""
    held = {(row.fixture_id, row.game_date, row.market) for row in (*sources.book.lines, *sources.book.uncounted)}
    ahead, late = [], {"a total line": 0, "a Q1 line": 0}
    for game in sorted(sources.book.fixtures.values(), key=lambda one: (one.game_date, one.fixture_id)):
        if game.game_date not in week or game.state in OFF_STATES or game.tipoff is None:
            continue
        missing = [name for name, markets in (("a total line", ("full",)), ("a Q1 line", ("q1_total", "q1_home", "q1_away")))
                   if not any((game.fixture_id, game.game_date, market) in held for market in markets)]
        if missing and now < game.tipoff:
            ahead.append(Open(f"{day_text(game.game_date)}, {game.away} @ {game.home}: {' and '.join(missing)}, until tipoff",
                              (game.tipoff - now).days))
        elif missing:
            for name in missing:
                late[name] += 1
    return ahead, [f"{plural(count, 'game')} without {name}" for name, count in late.items() if count]


def review(sources: Sources, week: Week, now: datetime) -> Review:
    picks = []
    for grade in ("A", "B"):
        rows = [line for line in sources.book.lines if line.grade == grade and line.game_date in week]
        picks.append((grade, sum(line.result == WON for line in rows), sum(line.result == LOST for line in rows),
                      sum(line.result == REFUNDED or line.void for line in rows), sum(line.result is None and not line.void for line in rows)))
    mine = [one for one in sources.coupons if one.coupon.night.isoformat() in week]
    closing, todo, gone = _closing(sources, week, now)
    for row in sources.player_lines:
        if row["game_date"] not in week or row["closing"] is not None or row.get("real") in (VOID, MOVED) \
                or now < (tipoff := utc_datetime(row["tipoff_utc"])):
            continue
        if closing_lines.window_error(tipoff, now) is None:
            todo.append(Open(f"{day_text(row['game_date'])}, {row['athlete_name']}: closing player line", _days_left(tipoff, now)))
    ahead, never = _never_typed(sources, week, now)
    asked = [one for one in mine if one.result.state in (coupon_rules.ASK, coupon_rules.POSTPONED)
             or one.result.state == coupon_rules.OPEN and one.result.note]
    if asked:
        todo.append(Open(f"{plural(len(asked), 'coupon')} waiting for a result by hand, on the page My bets", None))
    finished = {(game.day, game.home) for game in sources.played if game.day.isoformat() in week} or {
        (row["game_date"], row["home_team_id"]) for row in sources.rows.get("results_queue", ())
        if row.get("game_date") in week and row.get("actual_home_score") not in (None, "")}
    return Review(week, len(finished), tuple(errors_of(sources, week)), tuple(misses_of(sources, week)), tuple(picks),
                  tuple(portfolio.kinds(mine)), sum(not one.done for one in mine), tuple(closing),
                  tuple(sorted(todo, key=lambda one: (one.days is None, one.days or 0, one.text))) + tuple(ahead), (*never, *gone))


# --- Words and the file --------------------------------------------------------------------------------------------------


def error_rows(found: Review) -> list[dict]:
    return [{"Market": MARKET[one.market].label, "Games": str(one.games), "Our average error": f"{one.ours:.1f}",
             "Average error of the line": f"{one.line:.1f}"} for one in found.errors]


def miss_rows(found: Review) -> list[dict]:
    return [{"Date": one.game_date, "Game": one.game, "Our total": f"{one.forecast:.1f}", "Line": f"{one.line:.1f}", "Real": f"{one.real:.0f}",
             "Miss": f"{one.size:+.1f}".replace("-", "\u2212"), "Stored facts": "; ".join(one.facts) or "nothing special is stored"}
            for one in found.misses]


def pick_rows(found: Review) -> list[dict]:
    return [{"Grade": grade, "Won": str(won), "Lost": str(lost), "Refunded": str(back), "Waiting": str(waiting)}
            for grade, won, lost, back, waiting in found.picks]


def coupon_rows(found: Review) -> list[dict]:
    return [{"Kind of bet": kind.label, "Coupons": plural(kind.count, "pair") if kind.name == coupon_rules.PAIR else str(kind.count),
             "Settled": str(kind.settled), "Staked": f"{kind.staked / 100:,.2f} {CURRENCY}", "Profit": money(kind.profit / 100)}
            for kind in found.coupons]


def closing_rows(found: Review) -> list[dict]:
    return [{"Market": name[0].upper() + name[1:], "Your lines": str(lines), "With a closing line": str(closed)} for name, lines, closed in found.closing]


def days_text(one: Open) -> str:
    return "" if one.days is None else "last day" if one.days == 0 else f"{plural(one.days, 'day')} left"


def _table(rows: Sequence[Mapping]) -> list[str]:
    if not rows:
        return ["None."]
    heads = list(rows[0])
    return ["| " + " | ".join(heads) + " |", "|" + "---|" * len(heads),
            *("| " + " | ".join(str(row[name]).replace("|", "/").replace("\u00a0", " ") for name in heads) + " |" for row in rows)]


def markdown(found: Review, made: datetime) -> str:
    """The review as a file for myself. It holds my coupons, so it belongs in the private outputs folder."""
    parts = [("Average error", _table(error_rows(found))), ("The five largest misses of our totals", _table(miss_rows(found))),
             ("Picks", [*_table(pick_rows(found)), "", notes.Q1_GRADES_TEXT]), ("My coupons", _table(coupon_rows(found))), ("Closing lines", _table(closing_rows(found))),
             ("Still to type", [f"- {one.text}{f' ({days_text(one)})' if days_text(one) else ''}" for one in found.todo] or ["Nothing."]),
             ("Too late", [f"- {text}" for text in found.gone] or ["Nothing."])]
    lines = [f"# NBA week {found.week.text}", "", WARNING, "", f"{plural(found.games, 'finished game')}. Made on {made:%Y-%m-%d %H:%M} Poland time. "
             "Private: it holds your own coupons.", ""]
    for title, body in parts:
        lines += [f"## {title}", "", *body, ""]
    return "\n".join(lines)


def save(folder: Path, found: Review, made: datetime) -> Path:
    """Write the review as a new file. An earlier file of the same week is never replaced."""
    refuse_on_demo()
    folder.mkdir(parents=True, exist_ok=True)
    text, number = markdown(found, made), 1
    while True:
        path = folder / f"week_{found.week.first}_to_{found.week.last}{'' if number == 1 else f'_{number}'}.md"
        try:
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL), "w", encoding="utf-8", newline="\n") as file:
                file.write(text)
            return path
        except FileExistsError:
            number += 1
