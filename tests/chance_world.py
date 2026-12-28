"""Fictional lines, closing lines and proposals for the tests of the chance and the proposal of My bets."""

import random
from collections.abc import Iterable
from datetime import date, datetime, timedelta

from bets_world import TEAMS, at

from nba_win_estimator import bets_store
from nba_win_estimator.app import real_chance
from nba_win_estimator.app.summary import Book, Fixture, Line
from nba_win_estimator.freshness import FRESH_DATA
from nba_win_estimator.v40_daily_view import WARSAW

NIGHT = "2027-02-10"  # A Wednesday; its NBA week began on Sunday, 7 February.
TIP, NOW = at(NIGHT, "19:00"), at(NIGHT, "17:00")
LABELS = {"full": "Total", "q1_total": "Q1 total", "q1_home": "Q1 home", "q1_away": "Q1 away"}


def poland(moment: datetime | None) -> str | None:
    return moment.astimezone(WARSAW).replace(tzinfo=None).isoformat(timespec="seconds") if moment else None


def line(number: int = 0, market: str = "full", side: str = "OVER", value: float = 220.5, *, odds: float = 1.95,
         grade: str = "A", ev: float | None = 0.02, tipoff: datetime = TIP, stored: datetime | None = None, day: str = NIGHT,
         flags: str = "confirmed", **more) -> Line:
    stored = stored or tipoff - timedelta(hours=3)
    return Line(f"bdl:{number}", day, TEAMS[number * 2 % 12], TEAMS[(number * 2 + 1) % 12], market, value, side, odds, grade, ev,
                tipoff, stored, stored, flags="" if market == "full" else flags, **more)


def book(*lines: Line, games: int = 0, **more) -> Book:
    """A book with these lines, their games and ``games`` more without a line."""
    fixtures = {one.fixture_id: Fixture(one.fixture_id, one.game_date, one.away, one.home, one.tipoff, "scheduled") for one in lines}
    for number in range(20, 20 + games):
        fixtures[f"bdl:{number}"] = Fixture(f"bdl:{number}", NIGHT, "ATL", "BOS", TIP, "scheduled")
    return Book(tuple(lines), fixtures=fixtures, **more)


def clv_row(name: str, day: date, clv: float | None, *, market: str = "full", side: str = "OVER", value: float = 220.5,
            tier: str = "A", status: str = FRESH_DATA, closed: datetime | None = None) -> dict:
    """A row of clv_lines.csv; ``clv`` None has no closing line. It was entered on the morning after the game."""
    tipoff = at(day.isoformat(), "19:00")
    closing = None if clv is None else value + clv if side == "OVER" else value - clv
    return {"fixture_id": name, "game_date": day.isoformat(), "tipoff_pl": poland(tipoff), "market": LABELS[market],
            "data_status": status, "line": str(value), "side": side, "tier": tier,
            "closing_line": "" if closing is None else str(closing),
            "closing_recorded_pl": "" if closing is None else poland(closed or tipoff + timedelta(hours=14))}


def season(count: int, mean: float, *, market: str = "full", first: date = date(2026, 10, 25), per_day: int = 2,
           spread: float = 0.5, seed: int = 1) -> list[dict]:
    """``count`` lines on following dates whose closing line value is ``mean`` give or take ``spread``."""
    rng = random.Random(seed)
    return [clv_row(f"{market}:{number}", first + timedelta(days=number // per_day), mean + rng.choice((-spread, spread)),
                    market=market, side=rng.choice(("OVER", "UNDER"))) for number in range(count)]


def entry(number: int, kind: str, key: str, body: dict, when: datetime, revision: int = 1) -> bets_store.Entry:
    return bets_store.Entry(number, kind, key, revision, when, body)


class Memory:
    """A bets file in memory that takes the changes the modules make."""

    def __init__(self) -> None:
        self.entries: tuple[bets_store.Entry, ...] = ()

    def save(self, changes: Iterable[bets_store.Change], when: datetime) -> None:
        for change in changes:
            held = bets_store.latest(self.entries, change.kind).get(change.key)
            assert change.replaces == (held.revision if held else 0)
            self.entries += (entry(len(self.entries) + 1, change.kind, change.key, change.body, when, change.replaces + 1),)

    def second(self, mine: Line, book_name: str, value: float, when: datetime, *, checked: bool = False) -> None:
        body = real_chance.second_body(mine, book_name, value, when, checked=checked)
        key = real_chance.second_key(*mine.key, book_name)
        held = bets_store.latest(self.entries, bets_store.LINE).get(key)
        self.save([bets_store.Change(bets_store.LINE, key, body, held.revision if held else 0)], when)
