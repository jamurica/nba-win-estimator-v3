"""Fictional games, scores and coupons for the tests of the My bets page."""

from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta

from nba_win_estimator import bets_store
from nba_win_estimator.app import coupons
from nba_win_estimator.app.coupons import Coupon, Leg, Scores
from nba_win_estimator.current_data import LEAGUE_ZONE

TEAMS = ("ATL", "BOS", "CHI", "DEN", "GSW", "IND", "LAL", "MIA", "NYK", "OKC", "PHX", "UTA")


def at(day: str, clock: str = "12:00") -> datetime:
    """A US Eastern time as a moment in UTC."""
    return datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=LEAGUE_ZONE).astimezone(UTC)


class World:
    """Exports of a few made-up games. ``rows`` answers like the app's reader."""

    def __init__(self) -> None:
        self.queue: list[dict] = []
        self.fixtures: list[dict] = []
        self.q1: list[dict] = []
        self.tables: dict[str, list[dict]] = {}

    def game(self, number: int, day: str, clock: str = "19:00", *, state: str = "scheduled", final: tuple | None = None,
             q1: tuple | None = None) -> str:
        """Add or replace a game: number 0 is ATL @ BOS, 1 is CHI @ DEN and so on."""
        identifier = f"bdl:{number}"
        away, home = TEAMS[number * 2 % 12], TEAMS[(number * 2 + 1) % 12]
        for table in (self.queue, self.fixtures, self.q1):
            table[:] = [row for row in table if row["fixture_id"] != identifier]
        row = {"fixture_id": identifier, "game_date": day, "away_team_id": away, "home_team_id": home,
               "tipoff_utc": bets_store.text(at(day, clock)), "fixture_state": "final" if final else state}
        if final:
            self.queue.append({**row, "result_status": "api_confirmed", "actual_home_score": str(final[0]),
                               "actual_away_score": str(final[1])})
        else:
            self.fixtures.append(row)
        if q1:
            self.q1.append({"fixture_id": identifier, "game_date": day, "home_q1": str(q1[0]), "away_q1": str(q1[1]),
                            "total_q1": str(sum(q1))})
        return identifier

    def rows(self, key: str) -> list[dict]:
        return {"results_queue": self.queue, "market_fixtures": self.fixtures, "q1_results": self.q1,
                **self.tables}.get(key, [])

    @property
    def scores(self) -> Scores:
        return coupons.read_scores(self.rows)

    def leg(self, number: int, day: str, market: str = "full", side: str = "OVER", line: float = 220.5, **more) -> Leg:
        game = self.scores.planned[day][f"bdl:{number}"]
        return Leg(game.fixture_id, day, game.away, game.home, market, side, line, **more)


class Bets:
    """The entries of a bets file, kept in memory or in ``path``."""

    def __init__(self, world: World, path=None) -> None:
        self.world, self.path = world, path
        self.memory: tuple[bets_store.Entry, ...] = ()

    @property
    def entries(self) -> tuple[bets_store.Entry, ...]:
        return bets_store.read(self.path) if self.path else self.memory

    def save(self, changes: Iterable[bets_store.Change], now: datetime, **options) -> None:
        if self.path:
            bets_store.save(self.path, changes, now=now, **options)
            return
        for change in changes:
            self.memory += (bets_store.Entry(len(self.memory) + 1, change.kind, change.key, change.replaces + 1, now,
                                             change.body),)

    def coupon(self, key: str, legs: Iterable[Leg], stake: float = 10, payout: float = 18.5, *, placed: datetime,
               now: datetime | None = None, estimated: bool = False) -> Coupon:
        now = now or placed
        made = coupons.make_coupon(key, tuple(legs), stake, payout, placed, estimated=estimated, scores=self.world.scores,
                                   now=now)
        self.save([bets_store.Change(bets_store.COUPON, key, made.body())], now)
        return made

    def result(self, key: str, result: str, on: str, now: datetime, paid: object = None) -> None:
        coupon = next(one for one in coupons.read_coupons(self.entries) if one.key == key)
        revision = bets_store.latest(self.entries, bets_store.RESULT).get(key)
        self.save([bets_store.Change(bets_store.RESULT, key, coupons.result_body(
            coupon, result, date.fromisoformat(on), now, paid), revision.revision if revision else 0)], now)

    def withdraw(self, key: str, now: datetime) -> None:
        revision = bets_store.latest(self.entries, bets_store.RESULT)[key].revision
        self.save([bets_store.Change(bets_store.RESULT, key, {"withdrawn": True}, revision)], now)


def later(moment: datetime, **delta) -> datetime:
    return moment + timedelta(**delta)
