"""My real coupons and what became of them. No Streamlit here.

A coupon has one bet, or two bets on different games. Its real odds are the possible payout, copied from the
bookmaker, divided by the stake, so a tax is already counted. Amounts are kept in whole grosz.

A coupon is settled when it is read, from the accepted full-game and Q1 scores in the exports, by the rule of the two
line journals: the points against the line on the coupon, and equal to the line is a push. Nothing is downloaded.
A result set by hand wins until it is withdrawn, and a corrected score changes automatic results only.
"""

import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from .. import bets_store, matchups_store
from ..bets_store import BetsError, Entry
from ..closing_lines import closing_value
from ..current_data import LEAGUE_ZONE, utc_datetime
from ..market_values import WINNER, settle
from ..matchups_data import TARGETS
from ..matchups_lines import HIGHEST_LINE
from ..promotions import BOOST, CASH, FREEBET, NO_TAX, REFUND
from .matchups_rows import LABELS
from .summary import (
    LOST,
    MARKET,
    MOVED,
    REFUNDED,
    WON,
    Fixture,
    _final_scores,
    _schedule,
    _verified,
)

PROGRAM, FUN, OWN = "program", "fun", "own"
ORIGINS = {PROGRAM: "The program", FUN: "Fun plan", OWN: "Your own choice"}
SIDES = ("OVER", "UNDER")
WINNER_SIDES = ("HOME", "AWAY")
WINNER_NAME = "Winner (test)"
# A bet on the winner is stored so that a version before v5.7.0, which knows no such market, still opens the file: its old
# fields name a game that no export has, so that version leaves it open and never settles it by a wrong rule.
WINNER_GAME, WINNER_LINE = "winner:", 0.5
PLAYER = "player"  # A bet on a player's statistic; stored in the same way for versions before v5.8.0.
PLAYER_GAME, PLAYER_NAME = "player:", "Player"
# A coupon of a promotion is stored in the same way for versions before v5.11.0. A freebet costs nothing, so its old fields
# hold the smallest amounts that those versions can read.
PROMO_GAME, COVER = "promo:", "cover"
PROMO_KINDS = (FREEBET, BOOST, REFUND, NO_TAX, COVER)
# What a coupon is about. Only game lines are in rates, readings, proposals and simulations.
LINES, TEST, PLAYERS, PAIR, PROMO = "lines", "winner", "players", "arbitrage", "promotion"
MAX_BETS = 2
GAME_TIME = timedelta(hours=2)  # The shortest time after tipoff at which a finished game counts as finished.
ESTIMATE = timedelta(minutes=1)  # An unknown placing time is this long before the night's first tipoff.

# What a bet or a coupon can be besides won, lost and refunded.
DID_NOT_PLAY = "Void"
OPEN, PUSH, CANCELLED, POSTPONED, ASK = "Open", "Push", "Cancelled", "Postponed", "Enter the paid amount"
OTHER = "Other amount"  # A result by hand with the amount that was paid.
BY_HAND = (WON, LOST, REFUNDED, OTHER)


class CouponError(BetsError):
    """Everything that is wrong with a typed coupon."""

    def __init__(self, errors: Sequence[str]):
        super().__init__("; ".join(errors))
        self.errors = list(errors)


def grosz(value: object) -> int | None:
    """A typed amount in PLN as whole grosz, or None when it is not an amount."""
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return round(number * 100) if math.isfinite(number) else None


def nba_date(moment: datetime) -> date:
    return moment.astimezone(LEAGUE_ZONE).date()


# --- Games and scores ------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Scores:
    """The games the exports know and their accepted points by market."""

    fixtures: Mapping[str, Fixture] = field(default_factory=dict)
    planned: Mapping[str, Mapping[str, Fixture]] = field(default_factory=dict)  # By date, also games moved away later.
    points: Mapping[tuple[str, str], float] = field(default_factory=dict)
    finals: Mapping[str, tuple[int, int]] = field(default_factory=dict)  # Home and away, overtime included.
    players: Mapping[str, Mapping[str, Sequence[float]]] = field(default_factory=dict)  # By game key and player.

    def games(self, day: date | str) -> list[Fixture]:
        """The games of an NBA date in tipoff order, with those that were moved away from it."""
        found = self.planned.get(str(day), {})
        return sorted(found.values(), key=lambda game: (game.tipoff or datetime.max.replace(tzinfo=UTC), game.fixture_id))

    def first_tipoff(self, day: date | str) -> datetime | None:
        """The first tipoff of a date among the games that were played or still are planned for it."""
        return min((game.tipoff for game in self.games(day)
                    if game.tipoff and not self.fixtures[game.fixture_id].off(str(day))), default=None)

    @property
    def dates(self) -> list[date]:
        return sorted(date.fromisoformat(day) for day in self.planned)


def read_scores(rows: Callable[[str], Iterable[Mapping]], players: Mapping[str, Mapping] | None = None) -> Scores:
    """Games and accepted scores from the exports, as the Summary page reads them. ``players`` comes from player_results."""
    queue, q1_results = list(rows("results_queue")), list(rows("q1_results"))
    fixtures, planned = _schedule(_verified(rows("control_status")), rows("journal_summary"), queue,
                                  rows("market_fixtures"))
    return Scores(fixtures, planned, _final_scores(queue, q1_results), final_pairs(queue), players or {})


def player_results(data_dir: Path, entries: Iterable[Entry]) -> dict[str, Mapping]:
    """What the players of my player bets did, from the results of the page Matchups. A file that cannot be read has none:
    the bet stays open, and the page Matchups says why."""
    keys = {leg.game_key for coupon in read_coupons(entries) for leg in coupon.legs if leg.market == PLAYER}
    if not keys:
        return {}
    try:
        found = matchups_store.read_latest(matchups_store.store_path(data_dir), matchups_store.RESULT, keys)
    except (matchups_store.MatchupsError, OSError):
        return {}
    return {key: entry.body["players"] for key, entry in found.items()}


def final_pairs(queue: Iterable[Mapping]) -> dict[str, tuple[int, int]]:
    """The accepted final score of each game, home first."""
    return {row["fixture_id"]: (int(float(row["actual_home_score"])), int(float(row["actual_away_score"]))) for row in queue
            if row.get("fixture_id") and row.get("tipoff_utc") and row.get("actual_home_score") not in (None, "")
            and row.get("actual_away_score") not in (None, "")}


# --- Coupons ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Leg:
    """One bet of a coupon, with the line printed on the coupon."""

    fixture_id: str
    game_date: str
    away: str
    home: str
    market: str
    side: str
    line: float
    tipoff: datetime | None = None
    origin: str = OWN
    shown: Mapping = field(default_factory=dict)  # The proposal's numbers for this bet when it was placed.
    player: Mapping = field(default_factory=dict)  # Of a player bet: athlete_id, name, team and statistic.

    @property
    def game_key(self) -> str:
        """The game as the page Matchups names it."""
        return matchups_store.game_key({"fixture_id": self.fixture_id, "game_date": self.game_date, "home_team_id": self.home,
                                        "away_team_id": self.away})

    @property
    def bet(self) -> tuple:
        """The same bet at any line."""
        return self.fixture_id, self.game_date, self.market, self.side, self.player.get("athlete_id"), self.player.get("statistic")

    @property
    def game(self) -> str:
        return f"{self.away} @ {self.home}"

    @property
    def pick(self) -> str:
        """For example "Q1 home: DEN Over 29.5"."""
        if self.market == WINNER:
            return f"Winner: {self.home if self.side == WINNER_SIDES[0] else self.away}"
        if self.market == PLAYER:
            return f"{self.player['name']}, {LABELS[self.player['statistic']].lower()}: {self.side.capitalize()} {self.line:.1f}"
        market = MARKET[self.market]
        team = {"home": f"{self.home} ", "away": f"{self.away} "}.get(market.side, "")
        return f"{market.short}: {team}{self.side.capitalize()} {self.line:.1f}"

    def body(self) -> dict:
        winner, player = self.market == WINNER, self.market == PLAYER
        old = ("full", "OVER", WINNER_LINE) if winner or player else (self.market, self.side, self.line)
        prefix = WINNER_GAME if winner else PLAYER_GAME if player else ""
        return {"fixture_id": f"{prefix}{self.fixture_id}", "game_date": self.game_date,
                "away": self.away, "home": self.home, "market": old[0], "side": old[1], "line": old[2],
                **({"winner": {"fixture_id": self.fixture_id, "side": self.side}} if winner else {}),
                **({"player": {**self.player, "fixture_id": self.fixture_id, "side": self.side, "line": self.line}} if player else {}),
                "tipoff_utc": bets_store.text(self.tipoff) if self.tipoff else None, "origin": self.origin,
                **({"shown": dict(self.shown)} if self.shown else {})}


def _apart(body: Mapping, mark: str) -> dict:
    """A stored bet on a game line that an older version leaves open, because its old field names no real game."""
    return {**body, "fixture_id": f"{mark}{body['fixture_id']}", "real_fixture_id": body["fixture_id"]}


def leg_of(body: Mapping) -> Leg:
    if real := body.get("player"):
        return Leg(real.get("real_fixture_id") or real["fixture_id"], body["game_date"], body["away"], body["home"], PLAYER, real["side"], float(real["line"]),
                   utc_datetime(body["tipoff_utc"]) if body.get("tipoff_utc") else None, body.get("origin", OWN), {},
                   {name: real[name] for name in ("athlete_id", "name", "team", "statistic")})
    real = body.get("winner")
    fixture_id, market, side = (real.get("real_fixture_id") or real["fixture_id"], WINNER, real["side"]) if real else (
        body.get("real_fixture_id") or body["fixture_id"], body["market"], body["side"])
    return Leg(fixture_id, body["game_date"], body["away"], body["home"], market, side,
               float(body["line"]), utc_datetime(body["tipoff_utc"]) if body.get("tipoff_utc") else None,
               body.get("origin", OWN), body.get("shown") or {})


def _promo_leg(body: dict) -> dict:
    """A bet of a promotion under a game that no export has, so that a version before v5.11.0 never settles it: it would use
    the rule of an ordinary bet. v5.10.1 reads a bet on the winner or on a player from a block of its own."""
    for name in ("winner", "player"):
        if name in body:
            real = body[name]["fixture_id"]
            return {**body, name: {**body[name], "fixture_id": PROMO_GAME + real, "real_fixture_id": real}}
    return _apart(body, PROMO_GAME)


@dataclass(frozen=True, slots=True)
class Coupon:
    key: str
    legs: tuple[Leg, ...]
    stake: int  # Grosz.
    payout: int  # Grosz: what the bookmaker pays if it wins, the stake included.
    placed_at: datetime
    estimated: bool = False  # I did not know when I placed it.
    entered_at: datetime | None = None  # When it was first typed.
    corrected_at: datetime | None = None
    revision: int = 0
    proposal: Mapping = field(default_factory=dict)  # Which proposal the bets were compared with.
    pair: Mapping = field(default_factory=dict)  # Of an arbitrage: its id, and the bookmaker, odds and tax of this side.
    promo: Mapping = field(default_factory=dict)  # Of a promotion: its kind, the freebet, and what comes back after a loss.
    chance: float | None = None  # The real chance that the page used when the coupon was saved.
    tax: str | None = None  # "none" or "12", when it is not the tax that the switch of My bets had then. Since v5.11.1.

    @property
    def night(self) -> date:
        """The NBA date of its first game: the coupon belongs to this night and week."""
        return min(date.fromisoformat(leg.game_date) for leg in self.legs)

    @property
    def double(self) -> bool:
        return len(self.legs) > 1

    @property
    def winner(self) -> bool:
        """Whether a bet on the winner is on it."""
        return any(leg.market == WINNER for leg in self.legs)

    @property
    def kind(self) -> str:
        """LINES, or what keeps it apart from them: a promotion, half of an arbitrage, a test on the winner, or a player bet."""
        return PROMO if self.promo else PAIR if self.pair else TEST if self.winner else PLAYERS if any(leg.market == PLAYER for leg in self.legs) else LINES

    @property
    def odds(self) -> float:
        """What 1 PLN pays. For a freebet, which has no stake of mine, it is the payout for 1 PLN of the freebet."""
        return self.payout / (self.stake or self.promo["amount"])

    @property
    def free(self) -> bool:
        """A freebet: nothing of mine is staked."""
        return self.promo.get("kind") == FREEBET

    @property
    def comes_back(self) -> int:
        """Grosz in cash that come back after a loss. A refund as a freebet is a coupon of its own later."""
        return self.promo.get("refund", 0) if self.promo.get("refund_as") == CASH else 0

    @property
    def origin(self) -> str:
        """Who chose it: a coupon of the program or of the fun plan has only its bets; anything else is my own."""
        origins = {leg.origin for leg in self.legs}
        return origins.pop() if len(origins) == 1 else OWN

    @property
    def first_tipoff(self) -> datetime | None:
        return min((leg.tipoff for leg in self.legs if leg.tipoff), default=None)

    @property
    def late(self) -> bool:
        """Added later: typed on a later NBA date than its first game."""
        return self.entered_at is not None and nba_date(self.entered_at) > self.night

    @property
    def after_tipoff(self) -> bool:
        return self.entered_at is not None and self.first_tipoff is not None and self.entered_at >= self.first_tipoff

    @property
    def corrected(self) -> bool:
        """Changed after its first game had begun, when a result could already be known."""
        return self.corrected_at is not None and self.first_tipoff is not None and self.corrected_at >= self.first_tipoff

    @property
    def marks(self) -> tuple[str, ...]:
        found = ["added later" if self.late else "typed after tipoff" if self.after_tipoff else ""]
        found += ["placing time estimated"] if self.estimated else []
        found += ["corrected after tipoff"] if self.corrected else []
        return tuple(filter(None, found))

    @property
    def text(self) -> str:
        return " + ".join(f"{leg.game}, {leg.pick}" for leg in self.legs)

    def body(self) -> dict:
        legs, real = [leg.body() for leg in self.legs], {}
        if self.promo:
            legs = [_promo_leg(one) for one in legs]
            real = {"promo": {**self.promo, "stake": self.stake, "payout": self.payout}}
        return {"legs": legs, "stake": self.stake or 1, "payout": self.payout if self.stake else max(2, self.payout), **real,
                "placed_at_utc": bets_store.text(self.placed_at), "placed_estimated": self.estimated,
                **({"proposal": dict(self.proposal)} if self.proposal else {}), **({"pair": dict(self.pair)} if self.pair else {}),
                **({} if self.chance is None else {"chance": round(self.chance, 6)}), **({} if self.tax is None else {"tax": self.tax})}


def read_coupons(entries: Iterable[Entry]) -> list[Coupon]:
    """My coupons as they are now, without the removed ones, in the order they were placed."""
    entries = list(entries)
    entered = bets_store.first_saved(entries, bets_store.COUPON)
    found = []
    for key, entry in bets_store.latest(entries, bets_store.COUPON).items():
        body = entry.body
        if body.get("removed"):
            continue
        promo = dict(body.get("promo") or {})
        found.append(Coupon(
            key, tuple(map(leg_of, body["legs"])), promo.pop("stake", body["stake"]), promo.pop("payout", body["payout"]),
            utc_datetime(body["placed_at_utc"]),
            body["placed_estimated"], entered[key], entry.recorded_at if entry.revision > 1 else None, entry.revision,
            body.get("proposal") or {}, body.get("pair") or {}, promo, body.get("chance"), body.get("tax")))
    return sorted(found, key=lambda coupon: (coupon.placed_at, coupon.entered_at, coupon.key))


def default_placed(day: date, legs: Sequence[Leg], scores: Scores, now: datetime) -> tuple[datetime, bool]:
    """The placing time offered for a coupon, and whether it is an estimate. ``day`` counts until a game is chosen.

    While all its games are still ahead it is now, also when another game of that night has begun. Later it is just
    before the first tipoff of the night of its first game, marked as estimated.
    """
    own = min((leg.tipoff for leg in legs if leg.tipoff), default=None)
    if own is not None and now < own:
        return now, False
    night = min((date.fromisoformat(leg.game_date) for leg in legs), default=day)
    first = min(filter(None, (scores.first_tipoff(night), own)), default=None)
    if first is None or now < first or (not legs and night >= nba_date(now)):
        return now, False
    return first - ESTIMATE, True


def line_error(line: object, market: str) -> str | None:
    try:
        closing_value(line, "total" if market == "full" else market)
    except (TypeError, ValueError) as error:
        return str(error)
    return None


def make_coupon(key: str, legs: Sequence[Leg], stake: object, payout: object, placed_at: datetime | None, *,
                estimated: bool, scores: Scores, now: datetime, saved: Sequence[Leg] = (), promo: Mapping | None = None) -> Coupon:
    """A checked coupon; ``CouponError`` lists everything that is wrong with it.

    ``saved`` are the bets of the coupon that is being corrected: their games are accepted even when the exports no
    longer have them on that date. ``promo`` marks a promotion: {"kind", "refund", "refund_as"}. For a freebet ``stake`` is
    the freebet, and the payout what the bookmaker then pays; the coupon itself costs nothing.
    """
    known = {(leg.fixture_id, leg.game_date): leg for leg in saved}
    errors, complete = [], []
    if not 1 <= len(legs) <= MAX_BETS:
        errors.append("A coupon has one bet, or two bets on different games")
    for number, leg in enumerate(legs, 1):
        name = f"Bet {number}: " if len(legs) > 1 else ""
        game = scores.planned.get(leg.game_date, {}).get(leg.fixture_id) or known.get((leg.fixture_id, leg.game_date))
        if game is None or (game.away, game.home) != (leg.away, leg.home):
            errors.append(f"{name}choose a game from the list")
            continue
        if leg.market == WINNER:
            if leg.side not in WINNER_SIDES:
                errors.append(f"{name}choose the team that wins")
            complete.append(replace(leg, line=WINNER_LINE, tipoff=game.tipoff))
            continue
        if leg.market == PLAYER:
            errors += [f"{name}{text}" for text in _player_errors(leg)]
            complete.append(replace(leg, tipoff=game.tipoff))
            continue
        if leg.market not in MARKET:
            errors.append(f"{name}choose a market")
        elif problem := line_error(leg.line, leg.market):
            errors.append(f"{name}{problem}")
        if leg.side not in SIDES:
            errors.append(f"{name}choose Over or Under")
        complete.append(replace(leg, tipoff=game.tipoff))
    if len({leg.fixture_id for leg in legs}) < len(legs):
        errors.append("Two bets from one game are not allowed on a coupon: they often win or lose together")
    paid, pays = grosz(stake), grosz(payout)
    promo = dict(promo or {})
    free = promo.get("kind") == FREEBET
    if paid is None or paid <= 0:
        errors.append("Enter the freebet" if free else "Enter the stake")
    if pays is None or pays <= 0:
        errors.append("Enter what the coupon pays if it wins")
    elif paid and pays <= paid and not free:
        errors.append("The payout must be higher than the stake: it includes the stake")
    if placed_at is None:
        errors.append("Enter when you placed the coupon")
    elif placed_at > now:
        errors.append("The coupon cannot be placed in the future")
    if promo:
        errors += _promo_errors(promo, paid)
    if errors:
        raise CouponError(errors)
    if promo:
        promo = {"kind": promo["kind"], "amount": paid, **({name: promo[name] for name in ("refund", "refund_as")}
                                                          if promo["kind"] == REFUND else {})}
    return Coupon(key, tuple(complete), 0 if free else paid, pays, placed_at, estimated, promo=promo)


def _promo_errors(promo: Mapping, paid: int | None) -> list[str]:
    if promo.get("kind") not in PROMO_KINDS:
        return ["Choose the kind of promotion"]
    if promo["kind"] != REFUND:
        return []
    refund = promo.get("refund")
    if promo.get("refund_as") not in (CASH, FREEBET):
        return ["Say whether the refund is cash or a freebet"]
    if not isinstance(refund, int) or refund <= 0:
        return ["Enter what comes back when the coupon loses"]
    return ["The refund cannot be more than the stake"] if paid and refund > paid else []


def _player_errors(leg: Leg) -> list[str]:
    errors = [] if leg.player.get("athlete_id") else ["choose a player"]
    if leg.player.get("statistic") not in TARGETS:
        errors.append("choose a statistic")
    if leg.line is None or not 0 < leg.line <= HIGHEST_LINE or not (2 * leg.line).is_integer():
        errors.append("the line of a player is a whole or half number above 0")
    return errors if leg.side in SIDES else [*errors, "choose Over or Under"]


def make_pair(token: str, sides: Sequence[tuple[Leg, int, int, Mapping]], *, scores: Scores, now: datetime) -> list[Coupon]:
    """Both bets of an arbitrage as two linked coupons. A side is its bet, stake and payout in grosz, and the bookmaker, odds
    and tax. They are placed now, one right after the other."""
    if len(sides) != 2 or len({(leg.fixture_id, leg.game_date, leg.market, leg.line) for leg, *_ in sides}) != 1\
            or len({leg.side for leg, *_ in sides}) != 2:
        raise CouponError(["An arbitrage has both sides of one market at the same line"])
    made = [replace(make_coupon(f"{token}-{number}", [leg], stake / 100, payout / 100, now, estimated=False, scores=scores, now=now),
                    pair={"id": token, "side": number, **price}) for number, (leg, stake, payout, price) in enumerate(sides, 1)]
    if any(coupon.first_tipoff is not None and now >= coupon.first_tipoff for coupon in made):
        raise CouponError(["The game has started"])
    return made


def other_half(coupon: Coupon, coupons: Iterable[Coupon]) -> Coupon | None:
    """The second coupon of an arbitrage."""
    return next((one for one in coupons if coupon.pair and one.pair.get("id") == coupon.pair["id"] and one.key != coupon.key), None)


def single_changes(kept: Coupon, other: Coupon | None) -> list[bets_store.Change]:
    """Only ``kept`` of an arbitrage was placed: it becomes an ordinary coupon, and the other one was never there."""
    gone = [bets_store.Change(bets_store.COUPON, other.key, {"removed": True}, other.revision)] if other else []
    return [bets_store.Change(bets_store.COUPON, kept.key, replace(kept, pair={}).body(), kept.revision), *gone]


def listed_players(data_dir: Path, game_key: str) -> dict[str, tuple[str, str]]:
    """The players of a game as the page Matchups saved them: name and team by player, in the order of that page."""
    try:
        entry = matchups_store.read_latest(matchups_store.store_path(data_dir), matchups_store.GAME, [game_key]).get(game_key)
    except (matchups_store.MatchupsError, OSError):
        return {}
    return {row["athlete_id"]: (row["athlete_name"], team["team"]) for team in entry.body["teams"].values()
            for row in team["players"] if row.get("athlete_id")} if entry else {}


def twins(coupon: Coupon, coupons: Iterable[Coupon]) -> list[Coupon]:
    """Coupons already saved with the same bets, stake and payout: probably the same one typed twice."""
    def bets(one: Coupon) -> set:
        return {(*leg.bet, leg.line) for leg in one.legs}

    return [one for one in coupons if one.key != coupon.key and not one.pair and bets(one) == bets(coupon)
            and (one.stake, one.payout, one.free) == (coupon.stake, coupon.payout, coupon.free)]


# --- Results ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LegResult:
    state: str  # WON, LOST, PUSH, CANCELLED, POSTPONED or OPEN
    points: float | None = None
    over_at: datetime | None = None  # When the game counts as finished.
    note: str = ""


@dataclass(frozen=True, slots=True)
class Result:
    """What became of a coupon."""

    state: str  # WON, LOST, REFUNDED, OPEN, POSTPONED or ASK
    paid: int | None = None  # Grosz that came back; None while it is open.
    on: date | None = None  # The NBA date the result belongs to.
    at: datetime | None = None  # The moment it counts from, to put it before or after a confirmed balance.
    by_hand: bool = False
    legs: tuple[LegResult, ...] = ()
    note: str = ""
    automatic: "Result | None" = None  # Under a result by hand: what the scores say.
    chosen: str = ""  # Under a result by hand: which one I chose, for example the amount that was paid.

    @property
    def done(self) -> bool:
        return self.paid is not None


def leg_result(leg: Leg, scores: Scores) -> LegResult:
    """One bet against the accepted points of its game, only while the game keeps its date and teams."""
    fixture = scores.fixtures.get(leg.fixture_id)
    if fixture is None:
        return LegResult(OPEN, note="the game is not in the exports")
    tipoff = fixture.tipoff if fixture.game_date == leg.game_date and fixture.tipoff else leg.tipoff
    over = (tipoff or datetime.combine(date.fromisoformat(leg.game_date), datetime.min.time(), LEAGUE_ZONE)
            + timedelta(hours=20)).astimezone(UTC) + GAME_TIME
    if (fixture.away, fixture.home) != (leg.away, leg.home):
        return LegResult(OPEN, note="the teams of this game were changed: set the result by hand")
    if fixture.state in ("canceled", "abandoned"):
        return LegResult(CANCELLED, over_at=over)
    if fixture.state in ("postponed", MOVED) or fixture.game_date != leg.game_date:
        return LegResult(POSTPONED, note="the game was postponed or moved: set the result by hand when the bookmaker "
                                         "settles it")
    if leg.market == WINNER:
        final = scores.finals.get(leg.fixture_id)
        if final is None:
            return LegResult(OPEN)
        state = {"WIN": WON, "LOSS": LOST, "PUSH": PUSH}[settle(WINNER, leg.side, None, *final)]
        return LegResult(state, None, over, f"final score {leg.away} {final[1]}, {leg.home} {final[0]}")
    if leg.market == PLAYER:
        return _player_result(leg, scores, over)
    points = scores.points.get((leg.fixture_id, leg.market))
    if points is None:
        missing = leg.market != "full" and (leg.fixture_id, "full") in scores.points
        return LegResult(OPEN, note="no accepted Q1 score is stored: set the result by hand" if missing else "")
    if points == leg.line:
        return LegResult(PUSH, points, over)
    return LegResult(WON if (points > leg.line) == (leg.side == "OVER") else LOST, points, over)


def _player_result(leg: Leg, scores: Scores, over: datetime) -> LegResult:
    """A player bet from the player results of the page Matchups. A player who did not play is void."""
    played = scores.players.get(leg.game_key)
    if played is None:
        ended = (leg.fixture_id, "full") in scores.points
        return LegResult(OPEN, note="the player results of this game are not stored: wait for the next Daily Update, or set the "
                                    "result by hand" if ended else "")
    row = played.get(leg.player["athlete_id"])
    if row is None:
        return LegResult(DID_NOT_PLAY, over_at=over, note=f"{leg.player['name']} did not play")
    value = float(row[1 + TARGETS.index(leg.player["statistic"])])
    if value == leg.line:
        return LegResult(PUSH, value, over)
    return LegResult(WON if (value > leg.line) == (leg.side == "OVER") else LOST, value, over)


def automatic(coupon: Coupon, scores: Scores) -> Result:
    """The result from the scores alone.

    One lost bet loses a double at once. A push or a cancelled game gives a single back its stake. In a double beside
    a won bet it changes the odds in a way only the bookmaker knows, so the paid amount is asked for. A result never
    counts from before the coupon was placed.
    """
    legs = tuple(leg_result(leg, scores) for leg in coupon.legs)
    rows = list(zip(coupon.legs, legs, strict=True))

    def ended(chosen: list, state: str, paid: int | None, pick: Callable) -> Result:
        leg, result = pick(chosen, key=lambda row: row[1].over_at)
        return Result(state, paid, max(date.fromisoformat(leg.game_date), nba_date(coupon.placed_at)),
                      max(result.over_at, coupon.placed_at), legs=legs)

    if lost := [row for row in rows if row[1].state == LOST]:
        return ended(lost, LOST, coupon.comes_back, min)
    notes = "; ".join(dict.fromkeys(leg.note for leg in legs if leg.note and leg.state not in (WON, LOST, PUSH)))
    if any(leg.state == POSTPONED for leg in legs):
        return Result(POSTPONED, legs=legs, note=notes)
    if any(leg.state == OPEN for leg in legs):
        return Result(OPEN, legs=legs, note=notes)
    if all(leg.state == WON for leg in legs):
        return ended(rows, WON, coupon.payout, max)
    if any(leg.state == WON for leg in legs):
        return replace(ended(rows, ASK, None, max), note="one bet was a push or void, or its game was cancelled: enter what the "
                                                         "bookmaker paid")
    return ended(rows, REFUNDED, coupon.stake, max)


def result_moment(coupon: Coupon, on: date, now: datetime) -> datetime:
    """The moment a result by hand counts from. On the date of a game it is that game's end, today it is now, and on
    another date the end of the NBA date. It is never before the coupon was placed."""
    ends = [leg.tipoff + GAME_TIME for leg in coupon.legs if leg.tipoff and leg.game_date == on.isoformat()
            and leg.tipoff + GAME_TIME <= now]
    return max(coupon.placed_at, max(ends) if ends else now if on == nba_date(now) else end_of(on))


def end_of(day: date) -> datetime:
    """The last second of an NBA date."""
    return datetime.combine(day + timedelta(days=1), datetime.min.time(), LEAGUE_ZONE).astimezone(UTC) - timedelta(seconds=1)


def result_day(one: "Settled", today: date) -> date:
    """The date offered for a result by hand: that of the present result, today for a game that was postponed or moved,
    else that of the last game."""
    if one.result.on is not None:
        return min(today, one.result.on)
    last = today if one.result.state == POSTPONED else max(date.fromisoformat(leg.game_date) for leg in one.coupon.legs)
    return min(today, max(last, nba_date(one.coupon.placed_at)))


def result_body(coupon: Coupon, result: str, on: date, now: datetime, paid: object = None,
                saved: Mapping | None = None) -> dict:
    """A result set by hand, checked. While its date stays that of the ``saved`` one, it counts from the same moment."""
    amount = grosz(paid)
    errors = []
    if result not in BY_HAND:
        errors.append("Choose a result")
    if result == OTHER and (amount is None or amount < 0):
        errors.append("Enter the amount the bookmaker paid, 0 or more")
    if on > nba_date(now):
        errors.append("The date of the result is in the future")
    elif on < nba_date(coupon.placed_at):
        errors.append("The date of the result is before the coupon was placed")
    if errors:
        raise CouponError(errors)
    same = saved and not saved.get("withdrawn") and saved["on"] == on.isoformat()
    return {"result": result, "on": on.isoformat(),
            "at_utc": saved["at_utc"] if same else bets_store.text(result_moment(coupon, on, now)),
            **({"paid": amount} if result == OTHER else {})}


def result_of(coupon: Coupon, manual: Mapping | None, scores: Scores) -> Result:
    """The result of a coupon: the one set by hand, else the one from the scores."""
    found = automatic(coupon, scores)
    if not manual or manual.get("withdrawn"):
        return found
    paid = {WON: coupon.payout, LOST: coupon.comes_back, REFUNDED: coupon.stake}.get(manual["result"], manual.get("paid"))
    state = WON if paid > coupon.stake else REFUNDED if paid == coupon.stake else LOST
    if coupon.promo and manual["result"] in (WON, LOST, REFUNDED):
        state = manual["result"]  # A lost freebet costs nothing and is no refund.
    elif coupon.free and not paid:
        state = LOST
    return Result(state, paid, date.fromisoformat(manual["on"]), utc_datetime(manual["at_utc"]), True, found.legs,
                  automatic=found, chosen=manual["result"])


@dataclass(frozen=True, slots=True)
class Settled:
    """A coupon with its result."""

    coupon: Coupon
    result: Result
    manual_revision: int = 0  # The newest revision of its result by hand, for the next one to replace.
    manual: Mapping | None = None  # That revision as it is stored.

    @property
    def done(self) -> bool:
        return self.result.done

    @property
    def profit(self) -> int:
        """Grosz won or lost; 0 while it is open."""
        return self.result.paid - self.coupon.stake if self.done else 0

    @property
    def decided(self) -> bool:
        """Won or lost, not refunded: only these count in rates and in the money staked."""
        return self.done and self.result.state != REFUNDED

    def as_of(self, day: date) -> "Settled":
        """The same coupon at the end of an NBA date: a later result is not there yet."""
        if self.result.on is not None and self.result.on > day:
            return replace(self, result=Result(OPEN))
        return self


def settle_all(entries: Iterable[Entry], scores: Scores) -> list[Settled]:
    entries = list(entries)
    manual = bets_store.latest(entries, bets_store.RESULT)
    return [Settled(coupon, result_of(coupon, entry.body if (entry := manual.get(coupon.key)) else None, scores),
                    entry.revision if entry else 0, entry.body if entry else None) for coupon in read_coupons(entries)]
