"""Made-up price histories in the form of the download. No number here comes from a bookmaker."""

import gzip
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

START = datetime(2026, 11, 10, 0, 30, tzinfo=UTC)
PINNACLE, FORTUNA = "pinnacle+30", "efortuna.pl"
TYPES = {"full": ("totals", "result"), "q1_total": ("totals", "p1"), "q1_home": ("teamtotals-team1", "p1"),
         "q1_away": ("teamtotals-team2", "p1")}


def text(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def before(hours: float = 0, minutes: float = 0, seconds: float = 0, start: datetime = START) -> str:
    return text(start - timedelta(hours=hours, minutes=minutes, seconds=seconds))


def number(market: str, line: float) -> str:
    return str(10_000 * (1 + list(TYPES).index(market)) + int(line * 10))


def sides(market: str, line: float) -> tuple[str, str]:
    return number(market, line) + "1", number(market, line) + "2"


def catalogue(lines: dict[str, list[float]]) -> list[dict]:
    rows = []
    for market, values in lines.items():
        kind, period = TYPES[market]
        for line in values:
            over, under = sides(market, line)
            rows.append({"marketId": int(number(market, line)), "playerProp": False, "sportId": 11, "handicap": line, "period": period,
                         "marketType": kind, "outcomes": [{"outcomeId": int(over), "outcomeName": "Over"},
                                                          {"outcomeId": int(under), "outcomeName": "Under"}]})
    return rows


def game(name: str = "g1", start: datetime = START, real: datetime | None = None, home: str = "Boston Celtics",
         away: str = "Miami Heat") -> dict:
    return {"fixtureId": name, "startTime": text(start), "trueStartTime": text(real or start + timedelta(minutes=10)), "statusId": 2,
            "tournamentName": "NBA", "participant1Name": home, "participant2Name": away}


def rows(*values: tuple) -> list[list]:
    """(time, price) or (time, price, open)."""
    return [[one[0], one[1], one[2] if len(one) > 2 else True, None] for one in values]


def line(market: str, value: float, over: list[list] | None, under: list[list] | None) -> dict:
    """One market number with its two sides; None leaves a side out."""
    names = sides(market, value)
    return {number(market, value): {name: {"0": rows} for name, rows in zip(names, (over, under), strict=True) if rows is not None}}


def write(root: Path, games: list[dict], books: dict[str, dict[str, dict]], lines: dict[str, list[float]]) -> Path:
    """A folder as the download leaves it. ``books``: by game, then bookmaker, then market number."""
    def save(path: Path, body: object) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(gzip.compress(json.dumps(body).encode()))

    save(root / "markets.json.gz", catalogue(lines))
    save(root / "games" / "2026-11-10_2026-11-18.json.gz", games)
    for name, body in books.items():
        save(root / "history" / f"{name}.json.gz", {"fixture": {"fixtureId": name}, "asked": [], "books": body})
    return root
