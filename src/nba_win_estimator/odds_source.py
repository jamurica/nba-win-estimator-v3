"""OddsPapi, the source of the closing lines and of the lines before a game: requests, markets and the number that is taken. Read only.

Documentation: https://oddspapi-v4.mintlify.site/en/docs/ ; terms: https://oddspapi.io/en/legal/terms ; plan:
https://oddspapi.io/en/pricing (free: 250 requests a month). One call is one request, also a failed one; the price
history of a finished game and the account are not counted. Read on 2026-12-30.

The key travels in the address, because the service reads no header. So no address, no request and no answer of an
error page is ever put into a text: every failure is one of the sentences below.

The real answers were seen on 2026-12-30: a finished game always says ``hasOdds`` false although its price history is
there, and an empty list of games comes as error 404 with the code ``FIXTURE_NOT_FOUND``.
"""

import http.client
import json
import math
import os
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .current_data import LEAGUE_ZONE, utc_datetime
from .market_values import FULL, HANDICAP, WINNER

SOURCE = "oddspapi"
KEY_ENV = "ODDSPAPI_API_KEY"
HOST = "https://api.oddspapi.io"
REFERENCE = "pinnacle+30"  # Pinnacle, whose market is the sharpest the source covers. Fixed before the first value.
REFERENCE_NAME = "Pinnacle"
OWN_BOOKS = {"": "None", "sts.pl": "STS", "superbet.pl": "Superbet", "efortuna.pl": "Fortuna"}  # Betclic is not covered.
BASKETBALL = 11
NBA = 132  # The competition at the source, seen on 2026-12-30.
UPCOMING, FINISHED = 0, 2
TIMEOUT = 30
MAX_BYTES = 64 * 1024 * 1024
WAITS = {"/v4/historical-odds": 3.1}  # Seconds between two calls of one endpoint, as documented.
WAIT = 0.6
NOT_COUNTED = ("/v4/account", "/v4/historical-odds")  # Every other call is one request of the month.
LONGEST_RETRY = 10.0  # Seconds. When the source asks for a longer pause, the run stops.
NO_GAMES = "FIXTURE_NOT_FOUND"
RESTRICTED = "RESTRICTED_ACCESS"
LAST_HOUR = timedelta(minutes=60)  # An older last price is no closing price.
SAME_MOMENT = timedelta(seconds=60)  # Lines of one market are taken down one after another.
TIPOFF_SLACK = timedelta(hours=3)

# Market type, period and outcome names of each market of the program.
WANTED = {("totals", "result"): FULL, ("totals", "p1"): "q1_total", ("teamtotals-team1", "p1"): "q1_home",
          ("teamtotals-team2", "p1"): "q1_away", ("spreads", "result"): HANDICAP, ("moneyline", "result"): WINNER}
OUTCOMES = {"over": 0, "under": 1, "1": 0, "2": 1, "home": 0, "away": 1}
TEAMS = {
    "atlanta hawks": "ATL", "boston celtics": "BOS", "brooklyn nets": "BKN", "charlotte hornets": "CHA",
    "chicago bulls": "CHI", "cleveland cavaliers": "CLE", "dallas mavericks": "DAL", "denver nuggets": "DEN",
    "detroit pistons": "DET", "golden state warriors": "GSW", "houston rockets": "HOU", "indiana pacers": "IND",
    "los angeles clippers": "LAC", "la clippers": "LAC", "los angeles lakers": "LAL", "la lakers": "LAL",
    "memphis grizzlies": "MEM", "miami heat": "MIA", "milwaukee bucks": "MIL", "minnesota timberwolves": "MIN",
    "new orleans pelicans": "NOP", "new york knicks": "NYK", "oklahoma city thunder": "OKC", "orlando magic": "ORL",
    "philadelphia 76ers": "PHI", "phoenix suns": "PHX", "portland trail blazers": "POR", "sacramento kings": "SAC",
    "san antonio spurs": "SAS", "toronto raptors": "TOR", "utah jazz": "UTA", "washington wizards": "WAS",
}
NBA_TEAMS = tuple(sorted(set(TEAMS.values())))


class OddsError(ValueError):
    """Why the source gave nothing, in plain words and without the address."""


class GameError(OddsError):
    """This one question has no usable answer; the next one may have."""


class NoGamesError(GameError):
    """The source has no game that fits the question."""


class RefusedError(OddsError):
    """The plan does not allow what was asked for."""


class AnswerError(OddsError):
    """The source failed at this one question or answered in another form; the next question may get an answer."""


class QuotaError(OddsError):
    """The month's requests are used up."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


_REASONS = {400: "it did not accept the question", 401: "it does not accept the key", 403: "the plan does not allow this",
            404: "it does not have this", 429: "it asked to slow down or the month's requests are used up"}


@dataclass(slots=True)
class Client:
    """Calls the source one by one, with the documented waits, and counts what was sent."""

    key: str = field(repr=False)
    open: Callable | None = None
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    calls: int = 0
    counted: int = 0  # Of them those that use up a request of the month.
    refused: set[str] = field(default_factory=set)  # Bookmakers that the plan refused in this run.
    _last: dict[str, float] = field(default_factory=dict)

    def get(self, path: str, **params: object) -> object:
        """One answer. When the source asks for a short pause, it is asked once more after it."""
        content, pause = self._ask(path, params, True)
        if pause is not None:
            self.sleep(pause)
            content, _ = self._ask(path, params, False)
        if len(content) > MAX_BYTES:
            raise GameError("The answer of the source is too large")
        try:
            return json.loads(content)
        except (ValueError, RecursionError):
            raise GameError("The answer of the source could not be read") from None

    def _ask(self, path: str, params: Mapping[str, object], may_wait: bool) -> tuple[bytes, float | None]:
        """The answer, or the seconds to wait before the same question."""
        wait = WAITS.get(path, WAIT)
        if path in self._last and (left := self._last[path] + wait - self.clock()) > 0:
            self.sleep(left)
        self._last[path] = self.clock()
        self.calls += 1
        self.counted += path not in NOT_COUNTED
        request = Request(f"{HOST}{path}?{urlencode({**params, 'apiKey': self.key})}",
                          headers={"Accept": "application/json", "User-Agent": "python-client"})
        opener = self.open or build_opener(ProxyHandler({}), _NoRedirect()).open
        try:
            with opener(request, timeout=TIMEOUT) as response:
                return response.read(MAX_BYTES + 1), None
        except HTTPError as error:
            with error:
                (code, pause), status = _error_body(error), error.code
            if code == "REQUEST_LIMIT_EXCEEDED":
                raise QuotaError("The source says that this month's requests are used up") from None
            if status == 429 and may_wait and pause is not None and 0 <= pause <= LONGEST_RETRY:
                return b"", pause
            if status == 404 and code == NO_GAMES:
                raise NoGamesError("The source has no such game") from None
            kind = RefusedError if status == 403 or code == RESTRICTED else GameError if status in (400, 404, 422) else (
                AnswerError if status >= 500 else OddsError)
            raise kind(f"The source answered with error {status}: {_REASONS.get(status, 'it has a problem')}") from None
        except (URLError, http.client.HTTPException, OSError):
            raise OddsError("The source could not be reached") from None


def _error_body(error: HTTPError) -> tuple[str, float | None]:
    """The code of an error and the pause in seconds that it asks for."""
    try:
        body = json.loads(error.read(65536))["error"]
        wait = _number(body.get("retryMs"))
        return str(body.get("code") or "")[:60], None if wait is None else wait / 1000
    except (ValueError, KeyError, TypeError, AttributeError, OSError, http.client.HTTPException):
        return "", None


def key() -> str:
    """The key of this process, which the launcher takes from the Windows user variable."""
    found = os.environ.get(KEY_ENV, "").strip()
    if not found:
        raise OddsError(f"No key is stored. Create the Windows user variable {KEY_ENV}, as in the user guide")
    return found


# --- Account, games and markets --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Quota:
    limit: int
    used: int

    @property
    def left(self) -> int:
        return max(0, self.limit - self.used)


def quota(answer: object) -> Quota:
    """The month's limit and count of the plan, the tightest one when there are several."""
    rows = answer.get("subscriptions") if isinstance(answer, Mapping) else answer
    rows = rows if isinstance(rows, list) else [answer]
    found = [Quota(int(row["request_limit"]), int(row["request_count"])) for row in rows if isinstance(row, Mapping)
             and _whole(row.get("request_limit")) and _whole(row.get("request_count"))]
    if not found:
        raise OddsError("The source did not say how many requests are left")
    return min(found, key=lambda one: one.left)


def _whole(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


@dataclass(frozen=True, slots=True)
class SourceGame:
    """One NBA game of the source."""

    id: str
    day: date  # US Eastern.
    home: str
    away: str
    start: datetime
    real_start: datetime | None

    @property
    def cut(self) -> datetime:
        """The planned start, or the real one when that is earlier. Only prices from before this moment count: the source
        records the real start late, so a live price could stand before it."""
        return min(self.start, self.real_start or self.start)


def finished_games(client: Client, days: Sequence[date]) -> list:
    """The finished basketball games of these NBA dates, of every league; empty when the source has none.

    ``hasOdds`` is not asked for: it is false for every finished game.
    """
    start, end = window(days)
    try:
        answer = client.get("/v4/fixtures", sportId=BASKETBALL, statusId=FINISHED, **{"from": start, "to": end})
    except NoGamesError:
        return []
    if not isinstance(answer, list):
        raise OddsError("The list of games has another form than documented")
    return answer


def before_games(client: Client, bookmaker: str) -> list[Mapping]:
    """The NBA games that one bookmaker has odds for, as the source answers: one request. The names of the teams are not
    in this answer. Its documentation shows one game without a list around it, so both forms are read."""
    try:
        answer = client.get("/v4/odds-by-tournaments", tournamentIds=NBA, bookmaker=bookmaker)
    except NoGamesError:
        return []
    rows = [answer] if isinstance(answer, Mapping) and answer.get("fixtureId") else answer
    if not isinstance(rows, list) or not all(isinstance(row, Mapping) for row in rows):
        raise AnswerError("The odds of the evening have another form than documented")
    return rows


def has_odds(rows: Iterable[Mapping], bookmaker: str) -> bool:
    """Whether at least one game of such an answer holds a market of the bookmaker."""
    books = [row.get("bookmakerOdds") for row in rows]
    mine = [book.get(bookmaker) for book in books if isinstance(book, Mapping)]
    return any(isinstance(one, Mapping) and one.get("markets") for one in mine)


def price_history(client: Client, game: SourceGame, own: str) -> object:
    """The price history of a game at the reference bookmaker and at my own.

    A bookmaker outside the plan makes the whole answer empty or ends it with error 403. So an answer without prices is
    asked for once more without my own bookmaker, which is only a description. A refused one is not tried again.
    """
    if own and own not in client.refused:
        try:
            answer = client.get("/v4/historical-odds", fixtureId=game.id, bookmakers=f"{REFERENCE},{own}")
            if not isinstance(answer, Mapping) or answer.get("bookmakers"):
                return answer
        except GameError:
            pass
        except RefusedError:
            client.refused.add(own)
    return client.get("/v4/historical-odds", fixtureId=game.id, bookmakers=REFERENCE)


def nba_games(answer: object, *, finished: bool = True) -> list[SourceGame]:
    """The NBA games of an answer of /v4/fixtures, only the finished ones unless told otherwise. Teams that are not known
    by their full name are left out."""
    if not isinstance(answer, list):
        raise OddsError("The list of games has another form than documented")
    found = []
    for row in answer:
        if not isinstance(row, Mapping) or str(row.get("tournamentName") or "").strip().casefold() != "nba" \
                or finished and row.get("statusId") != FINISHED:
            continue
        home, away = (TEAMS.get(str(row.get(name) or "").strip().casefold()) for name in ("participant1Name", "participant2Name"))
        try:
            start = utc_datetime(str(row["startTime"]))
            real = utc_datetime(str(row["trueStartTime"])) if row.get("trueStartTime") else None
        except (KeyError, ValueError):
            continue
        if home and away and row.get("fixtureId"):
            found.append(SourceGame(str(row["fixtureId"]), start.astimezone(LEAGUE_ZONE).date(), home, away, start, real))
    return found


def match(game: Mapping, found: Iterable[SourceGame]) -> SourceGame | None:
    """The one game with both teams, the US Eastern date and a tipoff near ours; None in any doubt."""
    rows = [row for row in found if (row.home, row.away) == (game["home_team_id"], game["away_team_id"])
            and row.day.isoformat() == str(game["game_date"])]
    if len(rows) != 1:
        return None
    ours = utc_datetime(game["tipoff_utc"])
    return rows[0] if all(abs(moment - ours) <= TIPOFF_SLACK for moment in (rows[0].start, rows[0].real_start or ours)) else None


def market_map(answer: object) -> dict[str, list]:
    """The markets of the program by their number at the source: ``[market, line, outcome of the first side, of the
    second]``. Every line is a market of its own there; a winner market with a draw is left out."""
    if not isinstance(answer, list):
        raise OddsError("The list of markets has another form than documented")
    found = {}
    for row in answer:
        if not isinstance(row, Mapping) or row.get("playerProp") or row.get("sportId") != BASKETBALL:
            continue
        market = WANTED.get((str(row.get("marketType") or "").casefold(), str(row.get("period") or "").casefold()))
        sides: dict[int, str] = {}
        outcomes = row.get("outcomes") or []
        for outcome in outcomes:
            place = OUTCOMES.get(str(outcome.get("outcomeName") or "").strip().casefold())
            if place is not None:
                sides[place] = str(outcome.get("outcomeId"))
        if market is None or len(sides) != 2 or len(outcomes) != 2:
            continue
        line = None if market == WINNER else _number(row.get("handicap"))
        if market == WINNER or line is not None and (2 * line).is_integer():
            found[str(row["marketId"])] = [market, line, sides[0], sides[1]]
    return found


def _number(value: object) -> float | None:
    try:
        found = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return found if math.isfinite(found) else None


# --- Which number is the closing line --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Close:
    """The last pregame price of one market at one bookmaker."""

    market: str
    line: float | None
    first: float
    second: float
    price_at: datetime  # When the newer of its two prices was set.


def _entries(outcome: object) -> list[tuple[datetime, float, bool]]:
    rows = []
    for values in ((outcome or {}).get("players") or {}).values() if isinstance(outcome, Mapping) else ():
        for row in values if isinstance(values, list) else ():
            price = _number(row.get("price"))
            try:
                at = utc_datetime(str(row["createdAt"]))
            except (KeyError, ValueError, TypeError):
                continue
            rows.append((at, price or 0.0, bool(row.get("active")) and price is not None and price > 1))
    return sorted(rows, key=lambda row: row[0])  # The documentation names both orders.


def _last_open(first: Sequence[tuple], second: Sequence[tuple], cut: datetime) -> tuple[datetime, float, float, datetime] | None:
    """Until when, before ``cut``, both sides could be bet, with the prices of that moment and the time they were set."""
    moments = sorted({row[0] for row in (*first, *second) if row[0] < cut})
    found = None
    for place, moment in enumerate(moments):
        states = [next((row for row in reversed(rows) if row[0] <= moment), None) for rows in (first, second)]
        if all(state is not None and state[2] for state in states):
            until = moments[place + 1] if place + 1 < len(moments) else cut
            found = until, states[0][1], states[1][1], max(state[0] for state in states)
    return found


def closes(answer: object, bookmaker: str, markets: Mapping[str, Sequence], cut: datetime) -> list[Close]:
    """The closing price of every market at one bookmaker, from the price history of a game.

    The last prices before ``cut`` count, never a live one. Of the lines that could be bet until the last minute, the
    main one has the two odds closest to each other. A market whose last price is more than an hour older than ``cut``
    has none.
    """
    books = answer.get("bookmakers") if isinstance(answer, Mapping) else None
    if not isinstance(books, Mapping):
        raise GameError("The price history has another form than documented")
    offered = (books.get(bookmaker) or {}).get("markets") or {}
    by_market: dict[str, list[tuple[datetime, Close]]] = {}
    for number, value in offered.items():
        if number not in markets:
            continue
        market, line, one, two = markets[number]
        outcomes = value.get("outcomes") or {}
        last = _last_open(_entries(outcomes.get(one)), _entries(outcomes.get(two)), cut)
        if last is not None and cut - last[0] <= LAST_HOUR:
            by_market.setdefault(market, []).append((last[0], Close(market, line, last[1], last[2], last[3])))
    found = []
    for rows in by_market.values():
        newest = max(until for until, _ in rows)
        near = [close for until, close in rows if newest - until <= SAME_MOMENT]
        found.append(min(near, key=lambda close: (round(abs(close.first - close.second), 6), -close.price_at.timestamp(),
                                                  close.line or 0.0)))
    return found


def window(days: Sequence[date]) -> tuple[str, str]:
    """The start and end of a question for games of these NBA dates, in UTC."""
    start = datetime.combine(min(days), datetime.min.time(), LEAGUE_ZONE)
    end = datetime.combine(max(days) + timedelta(days=1), datetime.min.time(), LEAGUE_ZONE) + timedelta(hours=6)
    return tuple(moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") for moment in (start, end))  # type: ignore[return-value]
