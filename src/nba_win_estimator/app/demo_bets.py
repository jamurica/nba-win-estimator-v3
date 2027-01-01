"""The fictional coupons, payments and closing lines behind the My bets page of the Demo.

``write`` makes the Demo's own bets file from lines of the fictional season. ``reader`` adds what only this page needs to
the rows of the Demo exports: the scores of the season's games, and closing lines for the example chosen on the page. The
exports themselves stay as they were. Nothing here is a real bet, line, bookmaker or result.
"""

import math
import random
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

from .. import arbitrage, bets_store
from ..bets_store import Change, Entry
from ..current_data import LEAGUE_ZONE
from ..freshness import FRESH_DATA
from ..market_values import WINNER
from ..promotions import CASH, FREEBET, REFUND
from ..v40_daily_view import WARSAW
from . import portfolio, proposal, views
from .coupons import (
    FUN,
    LINES,
    OWN,
    PLAYER,
    PROGRAM,
    REFUNDED,
    WINNER_LINE,
    Coupon,
    Leg,
    Scores,
    make_coupon,
    make_pair,
    nba_date,
    read_scores,
    result_body,
)
from .real_chance import second_key
from .summary import _poland, nba_today

type Rows = Callable[[str], Iterable[Mapping]]

NO_EDGE, EDGE = "none", "edge"
EXAMPLES = {NO_EDGE: "No edge (today)", EDGE: "Edge confirmed"}
SEED = 42
FIRST_NIGHT = date(2025, 11, 23)  # A Sunday: the day the fictional balance starts.
FORGOTTEN = date(2025, 12, 30)  # The night of the coupon that was typed two days later.
CHANCES_FROM = datetime(2025, 12, 8, tzinfo=WARSAW)  # Coupons before it have no stored chance, as those from before v5.11.0.
START, TOP_UP, BOOK = 800, 200, "Betbook"
MARKETS = {"full": ("Total", ""), "q1_total": ("Q1 total", "total_"), "q1_home": ("Q1 home", "home_"),
           "q1_away": ("Q1 away", "away_")}
# By example and market: fictional lines added to those of the season, and how far the lines moved the picks' way.
CLOSING = {NO_EDGE: {"full": (0, 0.2, 1.6), "q1_total": (45, 0.15, 0.9), "q1_home": (15, 0.1, 0.7), "q1_away": (15, 0.1, 0.7)},
           EDGE: {"full": (40, 4.4, 1.6), "q1_total": (45, 2.1, 0.9), "q1_home": (15, 0.9, 0.7), "q1_away": (15, 0.9, 0.7)}}
PLAYED, PAIRED = "SYNTH-01", "SYNTH-S180"  # Games of the player bets and of the arbitrage pair.
POSTPONED = "SYNTH-P01"  # A game of the fictional schedule that was not played.
POSTPONED_ROW = {"fixture_id": POSTPONED, "game_date": "2026-01-13", "away_team_id": "MIA", "home_team_id": "BOS",
                 "tipoff_utc": "2026-01-14T00:30:00+00:00", "fixture_state": "postponed", "result_status": "postponed"}


# --- Rows for the page -----------------------------------------------------------------------------------------


def _used(rows: Iterable[Mapping]) -> list[Mapping]:
    return [row for row in rows if row.get("used_in_evaluation") == "Yes"]


def _queue(total_rows: Iterable[Mapping]) -> list[dict]:
    """The finished games of the season as the results queue lists them."""
    found = []
    for row in _used(total_rows):
        total = int(float(row["final_total"]))
        found.append({"fixture_id": row["fixture_id"], "game_date": row["game_date"], "away_team_id": row["away_team_id"],
                      "home_team_id": row["home_team_id"], "tipoff_utc": bets_store.text(_poland(row["tipoff_pl"])),
                      "fixture_state": "final", "result_status": "final", "actual_home_score": total - total // 2,
                      "actual_away_score": total // 2})
    return [*found, POSTPONED_ROW]


def _q1_results(q1_rows: Iterable[Mapping]) -> list[dict]:
    return [{"fixture_id": row["fixture_id"], "game_date": row["game_date"], "home_q1": row["home_actual"],
             "away_q1": row["away_actual"], "total_q1": row["total_actual"]} for row in _used(q1_rows)]


def _closing_lines(total_rows: Iterable[Mapping], q1_rows: Iterable[Mapping], example: str) -> list[dict]:
    """Closing lines for the graded lines of the season and for some more, by example."""
    draw, sources, rows = random.Random(SEED), {"full": _used(total_rows)}, []
    sources.update({market: _used(q1_rows) for market in MARKETS if market != "full"})
    for market, (label, prefix) in MARKETS.items():
        more, mean, spread = CLOSING[example][market]
        lines = [(row["fixture_id"], row["game_date"], row["tipoff_pl"], float(row[f"{prefix}line"]), row[f"{prefix}side"],
                  row[f"{prefix}tier"]) for row in sources[market] if row[f"{prefix}tier"] in ("A", "B")]
        lines += [(f"SYNTH-C{number:03d}", *lines[number][1:]) for number in range(more)]
        for fixture_id, game_date, tipoff, line, side, tier in lines:
            moved = math.floor(2 * draw.gauss(mean, spread) + 0.5) / 2
            closed = draw.random() < 0.93
            entered = (datetime.fromisoformat(str(tipoff)) + timedelta(hours=14)).isoformat(timespec="seconds")
            rows.append({"fixture_id": fixture_id, "game_date": game_date, "tipoff_pl": tipoff, "market": label,
                         "data_status": FRESH_DATA, "line": line, "side": side, "tier": tier,
                         "closing_line": line + (moved if side == "OVER" else -moved) if closed else "",
                         "closing_recorded_pl": entered if closed else ""})
    return rows


def reader(rows: Rows, example: str) -> Rows:
    """The Demo's rows as this page reads them."""
    def read(key: str) -> list[Mapping]:
        if key == "clv_lines":
            return _closing_lines(rows("market_journal"), rows("q1_journal"), example)
        extra = {"results_queue": lambda: _queue(rows("market_journal")), "q1_results": lambda: _q1_results(rows("q1_journal"))}
        found = list(rows(key))
        if key in extra:
            known = {row["fixture_id"] for row in found}
            found += [row for row in extra[key]() if row["fixture_id"] not in known]
        return found

    return read


# --- The bets file ---------------------------------------------------------------------------------------------


class _File:
    """The entries as they are saved one after another."""

    def __init__(self, scores: Scores) -> None:
        self.scores, self.entries = scores, []

    def save(self, kind: str, key: str, body: Mapping, moment: datetime, replaces: int = 0) -> None:
        change = Change(kind, key, body, replaces)
        self.entries.append(Entry(len(self.entries) + 1, change.kind, change.key, replaces + 1, moment, change.body))

    def confirm(self, day: date, unexplained: int = 0, treatment: str = portfolio.PAYMENT) -> None:
        moment = datetime(day.year, day.month, day.day, 6, 0, tzinfo=LEAGUE_ZONE)
        account = portfolio.read_account(self.entries, self.scores)
        expected, _ = portfolio.expected(account, moment)
        self.save(bets_store.BALANCE, f"demo-balance-{day}", portfolio.confirmation_body(moment, expected + unexplained, unexplained,
                                                                                      treatment), moment)


def _legs(total_rows: Iterable[Mapping], q1_rows: Iterable[Mapping]) -> dict[date, list[tuple[Leg, str, float, datetime]]]:
    """The season's lines by date: the bet, its grade, its odds and when the line was stored."""
    found: dict[date, list] = {}
    for market, (_, prefix) in MARKETS.items():
        for row in _used(total_rows if market == "full" else q1_rows):
            stored, tipoff = _poland(row["recorded_pl"]), _poland(row["tipoff_pl"])
            if stored >= tipoff:
                continue
            leg = Leg(row["fixture_id"], row["game_date"], row["away_team_id"], row["home_team_id"], market, row[f"{prefix}side"],
                      float(row[f"{prefix}line"]), tipoff)
            found.setdefault(date.fromisoformat(row["game_date"]), []).append(
                (leg, row[f"{prefix}tier"], float(row["odds_over"] if market == "full" else row["odds"]), stored))
    return dict(sorted(found.items()))


def _proposal(night: date, legs: Sequence[tuple[Leg, str, float, datetime]], stake: int, odds: float) -> dict:
    """What the program would have shown on a fictional evening with one confirmed edge."""
    chance = round(1.06 / odds, 4)
    picks = [replace(leg, origin=PROGRAM, shown={
        "my_line": leg.line, "odds": price, "grade": grade, "chance": chance if place == 0 else 0.5, "needed": round(1 / price, 6),
        "decision": proposal.BET if place == 0 else proposal.NO_EDGE, "book": "", "players": ""}).body()
        for place, (leg, grade, price, _) in enumerate(legs)]
    bet = {"legs": picks[:1], "stake": stake, "payout": round(stake * odds), "odds": odds, "chance": chance,
           "lowest_odds": math.ceil(100 / chance) / 100}
    return {"night": night.isoformat(), "headline": "One single tonight", "tax": proposal.NO_TAX, "mode": proposal.PER_GAME,
            "bets": [bet], "fun": None, "picks": picks}


def entries(total_rows: Sequence[Mapping], q1_rows: Sequence[Mapping], now: datetime) -> list[Entry]:
    """Eight fictional weeks: proposals I took or skipped, own choices, the fun plan, payments and confirmed balances."""
    source = {"market_journal": total_rows, "q1_journal": q1_rows}
    rows = reader(lambda key: source.get(key, ()), NO_EDGE)
    scores, draw = read_scores(rows), random.Random(SEED)
    lines, events = _legs(total_rows, q1_rows), []

    def coupon(leg: Leg | Sequence[Leg], stake: int, odds: float, placed: datetime, *, origin: str, entered: datetime | None = None,
               proposed: Mapping | None = None) -> Coupon:
        legs = tuple(replace(one, origin=origin) for one in ([leg] if isinstance(leg, Leg) else leg))
        made = Coupon(f"demo-{legs[0].fixture_id}-{legs[0].market}", legs, stake, round(stake * odds), placed,
                      estimated=entered is not None, proposal=dict(proposed or {}),
                      chance=None if placed < CHANCES_FROM or legs[0].market == WINNER else round(min(0.5, 0.5 * 1.85 / odds) if len(legs) == 1 else 0.25, 4))
        events.append((entered or placed, bets_store.COUPON, made.key, made.body()))
        return made

    nights = [night for night in lines if night >= FIRST_NIGHT]
    for night in nights:
        graded = [row for row in lines[night] if row[1] in ("A", "B")]
        rest = [row for row in lines[night] if row[1] == "PASS"]
        action, stake = draw.random(), 100 * draw.randint(5, 9)
        forgotten = night == FORGOTTEN
        if action < 0.42 and graded and not forgotten:
            leg, _, odds, stored = graded[0]
            events.append((stored + timedelta(minutes=10), bets_store.PROPOSAL, night.isoformat(),
                           _proposal(night, graded, stake, odds)))
            if draw.random() < 0.6:
                shown = _proposal(night, graded, stake, odds)["picks"][0]["shown"]
                coupon(replace(leg, shown=shown), stake, odds, stored + timedelta(minutes=25), origin=PROGRAM,
                       proposed={"night": night.isoformat(), "revision": 1})
        elif (action < 0.62 or forgotten) and rest:
            leg, _, _, stored = rest[draw.randrange(len(rest))]
            coupon(leg, 100 * draw.randint(4, 12), draw.choice((1.72, 1.8, 1.9, 2.05)),
                   scores.first_tipoff(night) - timedelta(minutes=1) if forgotten else stored + timedelta(minutes=40), origin=OWN,
                   entered=stored + timedelta(days=2) if forgotten else None)
        elif action < 0.70 and graded:
            leg, _, odds, stored = graded[0]
            coupon(leg, 800, odds, stored + timedelta(minutes=30), origin=FUN)
    # A test on the winner, settled from the final score, and a double of my own, taxed, and a coupon on the game that was not played.
    tested = next(row for row in lines[nights[-9]] if row[0].market == "full")
    coupon(replace(tested[0], market=WINNER, side="AWAY", line=WINNER_LINE), 400, 3.1, tested[3] + timedelta(hours=1), origin=OWN)
    pair = [row for row in lines[nights[-12]] if row[0].market == "full"][:2]
    coupon([row[0] for row in pair], 500, 1.85 ** 2 * 0.88, pair[-1][3] + timedelta(hours=1), origin=OWN)
    game = scores.fixtures[POSTPONED]
    coupon(Leg(game.fixture_id, game.game_date, game.away, game.home, "full", "UNDER", 221.5, game.tipoff), 500, 1.85,
           game.tipoff - timedelta(hours=5), origin=OWN)

    events += [(made.placed_at, bets_store.COUPON, made.key, made.body()) for made in _apart(scores, total_rows)]
    events.append((datetime(2025, 12, 20, 12, 0, tzinfo=WARSAW), bets_store.MONEY, "demo-topup",
                   portfolio.payment_body(TOP_UP, out=False, at=datetime(2025, 12, 20, 12, 0, tzinfo=WARSAW), now=now)))
    file, sunday = _File(scores), FIRST_NIGHT
    events.sort(key=lambda event: (event[0], event[1], event[2]))
    while sunday <= nba_today(now):
        while events and nba_date(events[0][0]) < sunday:
            moment, kind, key, body = events.pop(0)
            file.save(kind, key, body, moment)
        first, slip = sunday == FIRST_NIGHT, sunday == date(2025, 12, 14)
        file.confirm(sunday, 100 * START if first else -350 if slip else 0, portfolio.CORRECTION if slip else portfolio.PAYMENT)
        sunday += timedelta(days=7)
    for moment, kind, key, body in events:
        file.save(kind, key, body, moment)
    _by_hand(file, now)
    _second_lines(file, rows, now)
    _views(file, lines, now)
    return file.entries


def _apart(scores: Scores, total_rows: Iterable[Mapping]) -> list[Coupon]:
    """Two player bets, an arbitrage pair and two promotions, which count in no strategy. One of the two players did not play."""
    row = next(row for row in total_rows if row["fixture_id"] == PLAYED)
    found = []
    home, away, tipoff = row["home_team_id"], row["away_team_id"], _poland(row["tipoff_pl"])
    for team, number, statistic, line in ((home, 1, "PTS", 18.5), (away, 7, "REB", 3.5)):
        player = {"athlete_id": f"demo-{team}-{number}", "name": f"Demo player {team}-{number}", "team": team, "statistic": statistic}
        found.append(Coupon(f"demo-player-{team}", (Leg(PLAYED, row["game_date"], away, home, PLAYER, "OVER", line, tipoff, player=player),),
                      600, round(600 * 1.87 * 0.88), tipoff - timedelta(hours=5)))
    game = scores.fixtures[PAIRED]
    prices = arbitrage.Price(2.12, False, 236.5, BOOK), arbitrage.Price(2.04, False, 236.5, "Demo Bets")
    stakes = arbitrage.work_out(*prices, amount=2_000)
    for name, promo, side, stake, payout in (("SYNTH-S150", {"kind": FREEBET}, "OVER", 50, 79.50),
                                             ("SYNTH-S165", {"kind": REFUND, "refund": 2_000, "refund_as": CASH}, "UNDER", 20, 37)):
        one = scores.fixtures[name]
        moment = one.tipoff - timedelta(hours=4)
        found.append(make_coupon(f"demo-promo-{promo['kind']}", (Leg(name, one.game_date, one.away, one.home, "full", side, 224.5, one.tipoff),), stake, payout,
                                 moment, estimated=False, scores=scores, now=moment, promo=promo))
    return found + make_pair("demo-pair", [
            (Leg(PAIRED, game.game_date, game.away, game.home, "full", side, price.line, game.tipoff), stake, payout,
             {"bookmaker": price.bookmaker, "odds": price.odds, "taxed": price.taxed})
            for side, price, stake, payout in zip(("OVER", "UNDER"), prices, stakes.stakes, stakes.payouts, strict=True)],
            scores=scores, now=game.tipoff - timedelta(hours=3))


def _by_hand(file: _File, now: datetime) -> None:
    """One result set by hand: the bookmaker gave the stake back."""
    account = portfolio.read_account(file.entries, file.scores)
    last = [one.coupon for one in account.coupons if one.done and one.coupon.origin == OWN and not one.coupon.double and one.coupon.kind == LINES][-1]
    moment = min(now, last.placed_at + timedelta(days=1))
    file.save(bets_store.RESULT, last.key, result_body(last, REFUNDED, last.night, moment), moment)


def _second_lines(file: _File, rows: Rows, now: datetime) -> None:
    """Lines of a second bookmaker for some earlier picks, and one for a pick of tonight."""
    draw = random.Random(SEED + 1)
    file.save(bets_store.SETTING, proposal.BOOKMAKER, {"value": BOOK}, now - timedelta(days=60))

    def second(row: Mapping, market: str, mine: float, side: str, gap: float, typed: datetime, tipoff: datetime) -> None:
        file.save(bets_store.LINE, second_key(row["fixture_id"], row["game_date"], market, BOOK), {
            "fixture_id": row["fixture_id"], "game_date": row["game_date"], "market": market, "book": BOOK, "line": mine + gap,
            "typed_at_utc": bets_store.text(typed), "my_line": mine, "my_side": side,
            "my_line_at_utc": bets_store.text(typed - timedelta(minutes=3)), "tipoff_utc": bets_store.text(tipoff),
            "checked": False}, typed)

    for row in rows("clv_lines"):
        market = {label: key for key, (label, _) in MARKETS.items()}[row["market"]]
        moved = float(row["closing_line"]) - row["line"] if row["closing_line"] != "" else 0.0
        if moved and draw.random() < 0.12 and not row["fixture_id"].startswith("SYNTH-C"):
            gap = math.copysign(min(2.5 if market == "full" else 1.0, max(0.5, math.floor(2 * abs(moved) * draw.uniform(1.2, 2.2)) / 2)), moved)
            tipoff = _poland(row["tipoff_pl"])
            second(row, market, row["line"], row["side"], gap, tipoff - timedelta(hours=7), tipoff)
    for row in rows("q1_journal"):
        if row["game_date"] == nba_today(now).isoformat() and row["home_tier"] in ("A", "B"):
            second(row, "q1_home", float(row["home_line"]), row["home_side"], -0.5 if row["home_side"] == "OVER" else 0.5,
                   _poland(row["recorded_pl"]) + timedelta(minutes=3), _poland(row["tipoff_pl"]))
            break


def _views(file: _File, lines: Mapping[date, list[tuple[Leg, str, float, datetime]]], now: datetime) -> None:
    """My own views of some games, also of games without a bet, and one for tonight."""
    draw = random.Random(SEED + 2)
    tonight = [row for row in lines.get(nba_today(now), ()) if row[0].market == "full"][:1]
    for night, rows in lines.items():
        for leg, _, _, stored in tonight if night == nba_today(now) else rows:
            game = file.scores.fixtures.get(leg.fixture_id)
            if game is None or game.tipoff is None or night != nba_today(now) and draw.random() > 0.06:
                continue
            home, away = file.scores.finals.get(leg.fixture_id, (1, 0))
            winner = leg.market == "full" and home != away and draw.random() < 0.3
            market, side = (WINNER, draw.choice(("HOME", "AWAY"))) if winner else (leg.market, draw.choice(("OVER", "UNDER")))
            moment = min(now, game.tipoff - timedelta(hours=3))
            fair = None if winner else 0.5
            change = views.change((), game, leg.game_date, market, side=side, line=None if winner else leg.line, percent=draw.randint(51, 68),
                                  reason=draw.choice(list(views.REASONS)), now=moment, shown=draw.random() < 0.25, line_chance=fair,
                                  line_source="" if winner else "one half, because no odds of this line are stored")
            file.save(change.kind, change.key, change.body, moment)


def write(path: Path, total_rows: Sequence[Mapping], q1_rows: Sequence[Mapping], now: datetime) -> None:
    """The Demo's bets file. An existing file is never replaced."""
    bets_store.create(path, entries(total_rows, q1_rows, now))


