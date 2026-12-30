"""Made-up answers of the source before the games, in the form seen on 2026-12-30. Every price here is invented."""

from datetime import UTC, date, datetime, timedelta

from test_odds_source import Service, refusal

from nba_win_estimator import market_store, odds_step
from nba_win_estimator.market_store import SOURCE, Change

DAY = date(2026, 12, 29)
NOW = datetime(2026, 12, 29, 19, 41, tzinfo=UTC)  # 20:41 in Poland.
TIP = datetime(2026, 12, 30, 0, tzinfo=UTC)
MINUTE = timedelta(minutes=1)
PIN, FORTUNA, SUPERBET, STS = "pinnacle+30", "efortuna.pl", "superbet.pl", "sts.pl"
NAMES = {"BOS": "Boston Celtics", "PHI": "Philadelphia 76ers", "DEN": "Denver Nuggets", "UTA": "Utah Jazz", "MIA": "Miami Heat",
         "CHI": "Chicago Bulls"}
# Market numbers as the check stores them: market, line, outcome of the first side, of the second.
KINDS = {"full": 1, "q1_total": 2, "q1_home": 3, "q1_away": 4, "handicap": 5, "winner": 6}


def number(market, line):
    return str(KINDS[market] * 10000 + (0 if line is None else round(10 * line) % 10000))


LINES = {"full": [200 + half / 2 for half in range(90)], "q1_total": [48 + half / 2 for half in range(40)],
         "q1_home": [22 + half / 2 for half in range(20)], "q1_away": [22 + half / 2 for half in range(20)],
         "handicap": [half / 2 for half in range(-30, 31)], "winner": [None]}
MARKETS = {number(market, line): [market, line, f"{number(market, line)}1", f"{number(market, line)}2"]
           for market, lines in LINES.items() for line in lines}


def game(home, away, name=None, tip=TIP, day=DAY):
    return {"fixture_id": name or f"bdl:{home}", "game_date": day.isoformat(), "away_team_id": away, "home_team_id": home,
            "tipoff_utc": tip.isoformat()}


GAMES = [game("BOS", "PHI"), game("DEN", "UTA", tip=TIP + timedelta(hours=2))]


def side(price, *, active=True, main=False, changed=NOW - 5 * MINUTE):
    return {"players": {"0": {"active": active, "betslip": None, "changedAt": changed.isoformat().replace("+00:00", "Z"), "limit": None,
                              "playerName": None, "price": price, "mainLine": main}}}


def market(name, line, first, second, *, main=True, on=True, open=(True, True), changed=NOW - 5 * MINUTE):
    """One line of one market."""
    key = number(name, line)
    return key, {"marketActive": on, "outcomes": {
        f"{key}1": side(first, active=open[0], main=main, changed=changed), f"{key}2": side(second, active=open[1], main=main, changed=changed)}}


def evening(total=221.5, first=1.9, second=1.9):
    """All six markets of a game."""
    return [market("full", total, first, second), market("q1_total", 55.5, 1.88, 1.92), market("q1_home", 28.0, 1.85, 1.95),
            market("q1_away", 27.5, 1.9, 1.9), market("handicap", -4.5, 1.91, 1.89), market("winner", None, 1.55, 2.5)]


def offered(home, away, slug, markets, *, status=0, tip=TIP, suspended=False, number=None):
    """One game of the odds: without the names of the teams."""
    return {"fixtureId": number or f"id-{home}", "statusId": status, "hasOdds": True, "startTime": tip.isoformat().replace("+00:00", "Z"),
            "bookmakerOdds": {slug: {"bookmakerIsActive": True, "suspended": suspended, "markets": dict(markets)}} if markets is not None else {}}


def listed(home, away, *, tip=TIP, status=0, number=None):
    """One game of the list with the names."""
    return {"fixtureId": number or f"id-{home}", "tournamentName": "NBA", "tournamentId": 132, "statusId": status,
            "participant1Name": NAMES[home], "participant2Name": NAMES[away], "startTime": tip.isoformat(), "trueStartTime": None}


LIST = [listed("BOS", "PHI"), listed("DEN", "UTA", tip=TIP + timedelta(hours=2)),
        {**listed("BOS", "PHI", number="other"), "tournamentName": "NBA G League"}]


def source(odds, *, used=40, limit=250, games=LIST):
    """A made-up source: ``odds`` by bookmaker, a list of games, an error or anything else."""
    def answer(asked):
        found = odds.get(asked["bookmaker"], [])
        return found() if callable(found) else found
    return Service(**{"/v4/account": {"subscriptions": [{"request_limit": limit, "request_count": used}]},
                      "/v4/fixtures": games, "/v4/odds-by-tournaments": answer})


def both(slug, **changes):
    return [offered("BOS", "PHI", slug, evening(**changes)), offered("DEN", "UTA", slug, evening(229.5), tip=TIP + timedelta(hours=2))]


def ready(data_dir, *, book=FORTUNA, further="", allowed=(FORTUNA, SUPERBET), **settings):
    """The market file after a check of the source and with my settings."""
    from nba_win_estimator import pregame

    path = market_store.store_path(data_dir)
    plan = {PIN: odds_step.ALLOWED, STS: odds_step.REFUSED, **{slug: odds_step.ALLOWED for slug in allowed}}
    market_store.save(path, [Change(SOURCE, odds_step.CHECKED, {"passed": True, "at_utc": NOW.isoformat(), "lines": [], "markets": MARKETS,
                                                               "books": list(allowed), "plan": plan, "calls": 9})], now=NOW - timedelta(days=1))
    for name, value in {pregame.BOOK: book, pregame.FURTHER: further, **settings}.items():
        market_store.save(path, [market_store.setting_change(market_store.read(path), name, value)], now=NOW - timedelta(days=1))
    return path


__all__ = ["refusal"]
