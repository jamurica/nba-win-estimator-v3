"""The lines of the evening with one click: what is asked, what is taken and what is left out. No Streamlit.

One request per bookmaker brings the odds of every game that has some, and one more per NBA date the names of the teams.
Nothing here is fetched by itself, and nothing here becomes my line: a fetched line only fills empty fields, and I save
them. A failure is one sentence and stops nothing else.

The time that counts for a fetched line is the time of fetching, so the lines of one click always stand together. The
source also says when a price last changed; an old change is no old price.
"""

import calendar
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from . import market_store, market_values, odds_source, odds_step, pregame_store
from .current_data import LEAGUE_ZONE, utc_datetime
from .demo_guard import DemoIsReadOnly, refuse_on_demo
from .market_store import CHECKED, SOURCE, Change, Entry, MarketError
from .market_values import FULL, HANDICAP, MARKETS, WINNER, Other, Values
from .odds_source import (
    OWN_BOOKS,
    REFERENCE,
    REFERENCE_NAME,
    Client,
    OddsError,
    SourceGame,
)
from .pregame_store import FETCH, GAMES, LINES, Row

BOOK, FURTHER, HAND, TAXED = "pregame_book", "pregame_further", "pregame_hand", "pregame_taxed"  # Settings.
UNTAXED = "pregame_untaxed"  # Since v5.11.1: the bookmakers of which I said that they take no tax. Older versions do not read it.
HAND_START = "Betclic"  # At which bookmaker I bet when I type a line myself. The source does not cover it.
TAX_FREE = HAND_START  # It starts without tax; every other bookmaker waits for my answer.
AGAIN = timedelta(minutes=3)  # A second click within this time uses the stored answer.
OLD = market_values.TOGETHER  # From this age a page asks for a new fetch before a bet.
LISTS = 2  # The list of games is asked for once per date, and once more when it misses one of my games.
RESERVE = odds_step.RESERVE
LEFT_OUT = "left out"
UNAVAILABLE = "suspended"
CLOSED = "closed"  # In the stored lines of a game: the markets whose marked main line could not be bet on.


# --- Settings --------------------------------------------------------------------------------------------------


def book_name(slug: str) -> str:
    return REFERENCE_NAME if slug == REFERENCE else OWN_BOOKS.get(slug, slug) if slug else ""


@dataclass(frozen=True, slots=True)
class Chosen:
    """Which bookmakers the button asks, and who I bet with when I type a line by hand."""

    book: str = ""  # Slug of the one bookmaker of my lines; empty while I type them by hand.
    further: str = ""
    hand: str = HAND_START
    taxed: tuple[str, ...] = ()  # Names of the bookmakers that take 12% tax from the stake.
    untaxed: tuple[str, ...] = ()  # Names of those that take none.

    @property
    def slugs(self) -> tuple[str, ...]:
        """Mine first, then the reference, then the further one."""
        return tuple(dict.fromkeys(filter(None, (self.book, REFERENCE, self.further))))

    @property
    def mine(self) -> str:
        """The name of the bookmaker that my lines come from."""
        return book_name(self.book) or self.hand

    def tax_of(self, name: str) -> bool | None:
        """Whether a bookmaker takes the tax; None while I have not said it."""
        asked = name.casefold()
        if asked in {one.casefold() for one in self.taxed}:
            return True
        return False if asked in {one.casefold() for one in (*self.untaxed, TAX_FREE)} else None

    def takes_tax(self, name: str) -> bool:
        """Whether the tax is counted: also while I have not said it, because a bet should not look better than it is."""
        return self.tax_of(name) is not False


def chosen(entries: Iterable[Entry]) -> Chosen:
    """The settings, without a bookmaker that the last check no longer allows."""
    entries = list(entries)
    allowed = odds_step.own_books(entries) if odds_step.plan_of(entries) else {}
    read = lambda name: str(market_store.setting(entries, name, "") or "")  # noqa: E731
    book, further = (slug if slug in allowed else "" for slug in (read(BOOK), read(FURTHER)))
    return Chosen(book, "" if further == book else further, read(HAND) or HAND_START,
                  *(tuple(market_store.setting(entries, name, ()) or ()) for name in (TAXED, UNTAXED)))


# --- One answer of the source ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Quote:
    """One line of one market at one bookmaker, with both odds. The first side is over or the home team."""

    line: float | None
    first: float
    second: float
    main: bool = False
    age: int | None = None  # Minutes since the newer of the two odds was set, at the time of fetching.

    @property
    def over(self) -> float:
        """The bookmaker's chance of the first side, with the margin taken out in proportion."""
        return market_values.fair_chances(self.first, self.second)[0]

    def body(self) -> list:
        return [self.line, self.first, self.second, int(self.main), self.age]


def quote_of(body: Sequence) -> Quote:
    return Quote(body[0], body[1], body[2], bool(body[3]), body[4])


def main_quote(quotes: Iterable[Quote]) -> Quote | None:
    """The main line of a market. With no mark, or with several, the one whose two odds are closest to each other."""
    quotes = list(quotes)
    marked = [quote for quote in quotes if quote.main] or quotes
    return min(marked, key=lambda quote: (round(abs(quote.first - quote.second), 6), quote.line or 0.0), default=None)


def _side(outcomes: Mapping, number: str) -> tuple[float, bool, datetime | None] | None:
    """The open price of one outcome."""
    player = ((outcomes.get(number) or {}).get("players") or {}).get("0")
    if not isinstance(player, Mapping) or player.get("active") is not True:
        return None
    price = odds_source._number(player.get("price"))
    if price is None or not market_values.LOWEST_ODDS <= price <= market_values.HIGHEST_ODDS:
        return None
    try:
        changed = utc_datetime(str(player["changedAt"]))
    except (KeyError, ValueError):
        changed = None
    return price, player.get("mainLine") is True, changed


def lines_of(book: Mapping, markets: Mapping[str, Sequence], at: datetime) -> dict[str, list[Quote]]:
    """Every line of the program's markets that can be bet on both sides now. A market of another form is left out."""
    found: dict[str, dict[float | None, Quote]] = {}
    for number, value in (book.get("markets") or {}).items():
        if number not in markets or not isinstance(value, Mapping) or value.get("marketActive") is not True:
            continue
        market, line, one, two = markets[number]
        try:
            first, second = (_side(value.get("outcomes") or {}, outcome) for outcome in (one, two))
            if first is None or second is None:
                continue
            line = None if market == WINNER else market_values.check_line(float(line), market)
        except (AttributeError, TypeError, ValueError):
            continue
        newest = max(filter(None, (first[2], second[2])), default=None)
        quote = Quote(line, first[0], second[0], first[1] or second[1],
                      None if newest is None else max(0, int((at - newest).total_seconds() // 60)))
        held = found.setdefault(market, {})
        # Two numbers for the same line: the marked one, else the one with the smaller margin.
        if line not in held or (quote.main, -market_values.implied_sum(quote.first, quote.second)) > (
                held[line].main, -market_values.implied_sum(held[line].first, held[line].second)):
            held[line] = quote
    return {market: sorted(held.values(), key=lambda quote: quote.line or 0.0) for market, held in found.items()}


def closed_mains(book: Mapping, markets: Mapping[str, Sequence], found: Mapping[str, Sequence[Quote]]) -> list[str]:
    """The markets whose marked main line cannot be bet on now. A bookmaker closes it while it moves, so none of the other
    lines takes its place: they may stand far away."""
    marked = set()
    for number, value in (book.get("markets") or {}).items():
        if number not in markets or not isinstance(value, Mapping):
            continue
        outcomes = value.get("outcomes")
        for outcome in (outcomes.values() if isinstance(outcomes, Mapping) else ()):
            players = outcome.get("players") if isinstance(outcome, Mapping) else None
            player = players.get("0") if isinstance(players, Mapping) else None
            if isinstance(player, Mapping) and player.get("mainLine") is True:
                marked.add(markets[number][0])
    return [market for market in MARKETS if market in marked and not any(quote.main for quote in found.get(market, ()))]


# --- A fetch ---------------------------------------------------------------------------------------------------


class NoListError(OddsError):
    """The list of games has no NBA game for the date."""


@dataclass(frozen=True, slots=True)
class Answer:
    """How one bookmaker was asked."""

    bookmaker: str
    at: datetime
    games: int = 0
    problem: str = ""
    reused: bool = False


@dataclass(frozen=True, slots=True)
class Fetched:
    """What a click did."""

    answers: tuple[Answer, ...] = ()
    left_out: tuple[str, ...] = ()  # My games that were not matched, with the reason.
    left: int | None = None  # Requests of the month after this click.
    evenings: int | None = None
    problem: str = ""  # Why nothing was asked, or why it stopped.

    @property
    def text(self) -> str:
        """The result in plain words."""
        parts = []
        for one in self.answers:
            name = book_name(one.bookmaker)
            when = f"{poland(one.at)}{', the stored answer' if one.reused else ''}"
            parts.append(f"{name}: {one.problem}" if one.problem else f"{name}: {_games(one.games)}, {when}")
        return ". ".join(parts)


def _games(count: int) -> str:
    return "no odds yet" if not count else f"{count} {'game' if count == 1 else 'games'}"


def poland(moment: datetime) -> str:
    from zoneinfo import ZoneInfo

    return f"{moment.astimezone(ZoneInfo('Europe/Warsaw')):%H:%M}"


def open_client() -> Client:
    """A client with my key: of this process, else of the Windows user, for an app that was started before it was set."""
    try:
        key = odds_source.key()
    except OddsError:
        from .launcher import user_variable

        key = user_variable(odds_source.KEY_ENV)
        if not key:
            raise
    return Client(key)


def days_left(now: datetime) -> int:
    """The days of the month still to come, today included, in UTC like the month of the source."""
    today = now.astimezone(UTC)
    return calendar.monthrange(today.year, today.month)[1] - today.day + 1


def free(left: int, now: datetime) -> int:
    """What the evening may use: the closing lines go first, with the reserve and one request for each day of the month."""
    return max(0, left - RESERVE - days_left(now))


def evenings(left: int, asks: int, now: datetime) -> int:
    """For how many evenings with one fetch the requests suffice."""
    return free(left, now) // (asks + 1)


def known_left(entries: Iterable[Entry], now: datetime) -> int | None:
    """The requests left this month as the last answer said; None when none was seen this month."""
    entry = market_store.latest(entries, SOURCE).get(odds_step._month(now))
    return None if entry is None else max(0, entry.body["limit"] - entry.body["used"])


def fetch(data_dir: Path, games: Sequence[Mapping], day: str, *, client: Callable[[], Client] | None = None,
          clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> Fetched:
    """Ask for the odds of my games of one NBA date and store every line that was shown. It never raises.

    ``clock`` is read after every answer: a line counts from the moment it had arrived.
    """
    path = market_store.store_path(data_dir)
    try:
        refuse_on_demo()
    except DemoIsReadOnly as error:
        return Fetched(problem=str(error))
    try:
        entries = market_store.read(path)
        rows = pregame_store.read(path, day=day)
        markets = odds_step.check_of(entries).get("markets") or {}
        if not markets:
            return Fetched(problem="First run Check Closing Line Source on Operations: it stores the markets of the source")
        wanted = chosen(entries).slugs
        reused = {row.bookmaker: row for row in rows if row.kind == FETCH and not row.body.get("problem")
                  and timedelta(0) <= clock() - row.at < AGAIN}
        asked = [slug for slug in wanted if slug not in reused]
        answers = {slug: Answer(slug, row.at, row.body["games"], reused=True) for slug, row in reused.items() if slug in wanted}
        left_out = tuple(text for slug, row in reused.items() if slug in wanted for text in row.body.get(LEFT_OUT, ()))
        if not asked:
            left = known_left(entries, clock())
            return Fetched(tuple(answers[slug] for slug in wanted), tuple(dict.fromkeys(left_out)), left,
                           None if left is None else evenings(left, len(wanted), clock()))
        api = (client or open_client)()
        plan = odds_source.quota(api.get("/v4/account"))
        lists = [row for row in rows if row.kind == GAMES]
        known = _source_games(lists[-1].body) if lists else []
        needs = not lists or len(lists) < LISTS and any(odds_source.match(game, known) is None for game in games)
        cost, spare = len(asked) + needs, free(plan.left, clock())
        if spare < cost:
            return Fetched(tuple(answers.values()), left_out, plan.left, 0, problem=(
                f"{plan.left} of {plan.limit} requests are left this month. {RESERVE} stay in reserve and {days_left(clock())} for the "
                f"closing lines of the days to come, so {'none is' if not spare else f'only {spare} are'} free and this fetch needs {cost}"))
    except (ValueError, OSError) as error:
        return Fetched(problem=str(error).rstrip("."))
    except (KeyError, TypeError, AttributeError) as error:
        return Fetched(problem=f"a stored row has another form than expected ({type(error).__name__})")
    stored: list[Row] = []
    problem, missed = "", list(left_out)
    try:
        if needs:
            try:
                known, body = _list(api, date.fromisoformat(day))
            except (odds_source.GameError, odds_source.AnswerError, NoListError):
                if not lists:
                    raise
                body = lists[-1].body  # The stored list still serves my other games. It counts as the second one of the date.
            stored.append(Row(GAMES, day, clock(), "", "", body))
        for slug in asked:
            answer, lines, out = _ask(api, slug, games, known, markets, clock)
            answers[slug] = answer
            stored += [Row(LINES, day, answer.at, slug, key, body) for key, body in lines.items()]
            stored.append(Row(FETCH, day, answer.at, slug, "", {"games": answer.games, "problem": answer.problem, LEFT_OUT: out}))
            missed += out
    except OddsError as error:
        problem = str(error).rstrip(".")
    except (KeyError, TypeError, AttributeError, ValueError):
        problem = "the answer of the source has another form than documented"
    used = plan.used + api.counted
    try:
        pregame_store.save(path, stored)
        name = odds_step._month(clock())
        held = market_store.latest(market_store.read(path), SOURCE).get(name)
        market_store.save(path, [Change(SOURCE, name, {"limit": plan.limit, "used": used}, held.revision if held else 0)], now=clock())
    except (MarketError, OSError) as error:
        problem = problem or str(error).rstrip(".")
        if not _held(path, stored):
            answers = {slug: one for slug, one in answers.items() if one.reused}
    left = max(0, plan.limit - used)
    return Fetched(tuple(answers[slug] for slug in wanted if slug in answers), tuple(dict.fromkeys(missed)), left,
                   evenings(left, len(wanted), clock()), problem)


def _held(path: Path, rows: Sequence[Row]) -> bool:
    """Whether the fetched lines were saved although a later step failed."""
    try:
        return not rows or rows[-1].at in {row.at for row in pregame_store.read(path, day=rows[-1].day)}
    except (MarketError, OSError):
        return False


def _list(api: Client, day: date) -> tuple[list[SourceGame], list]:
    """The games of one NBA date with the names of the teams."""
    start, end = odds_source.window([day])
    try:
        answer = api.get("/v4/fixtures", sportId=odds_source.BASKETBALL, **{"from": start, "to": end})
    except odds_source.NoGamesError:
        answer = []
    found = [game for game in odds_source.nba_games(answer, finished=False) if game.day == day]
    if not found:
        raise NoListError("The source lists no NBA game for this date")
    return found, [[game.id, game.home, game.away, game.start.isoformat()] for game in found]


def _source_games(body: Iterable[Sequence]) -> list[SourceGame]:
    found = []
    for number, home, away, start in body:
        moment = utc_datetime(start)
        found.append(SourceGame(number, moment.astimezone(LEAGUE_ZONE).date(), home, away, moment, None))
    return found


def _ask(api: Client, slug: str, games: Sequence[Mapping], known: Sequence[SourceGame], markets: Mapping,
         clock: Callable[[], datetime]) -> tuple[Answer, dict[str, dict], list[str]]:
    """The lines of one bookmaker for my games. Its refusal, or a wrong answer, costs only this bookmaker."""
    try:
        answer = odds_source.before_games(api, slug)
    except odds_source.RefusedError:
        return Answer(slug, clock(), problem="your plan does not allow this bookmaker. Run the check of the source again"), {}, []
    except (odds_source.GameError, odds_source.AnswerError) as error:
        return Answer(slug, clock(), problem=str(error).rstrip(".")), {}, []
    at = clock()
    offered: dict[str, list[Mapping]] = {}
    for row in answer:
        offered.setdefault(str(row.get("fixtureId")), []).append(row)
    lines, out, taken = {}, [], {}
    for game in games:
        name = f"{game['away_team_id']} @ {game['home_team_id']}"
        found = odds_source.match(game, known)
        if found is None:
            out.append(f"{name}: the source has no such game, or it is in doubt")
            continue
        if found.id in taken:  # Two games of mine for one of the source: neither is certain.
            lines.pop(taken[found.id], None)
            out.append(f"{name}: the source has one game for two of yours")
            continue
        taken[found.id] = market_store.game_key(game)
        rows = offered.get(found.id, [])
        if not rows:
            continue  # No odds of this game yet: nothing is in doubt.
        if len(rows) > 1:
            out.append(f"{name}: the source has it twice")
            continue
        reason, body = _game_lines(rows[0], slug, game, found, markets, at)
        if reason:
            out.append(f"{name}, {book_name(slug)}: {reason}")
        if body:
            lines[market_store.game_key(game)] = body
    return Answer(slug, at, len(lines)), lines, out


def _game_lines(row: Mapping, slug: str, game: Mapping, found: SourceGame, markets: Mapping, at: datetime) -> tuple[str, dict]:
    """Why a game is left out, or its lines in the form they are stored."""
    try:
        start = utc_datetime(str(row["startTime"]))
        book = (row.get("bookmakerOdds") or {}).get(slug)
        if row.get("statusId") != odds_source.UPCOMING or min(start, utc_datetime(game["tipoff_utc"])) <= at:
            return "the game has started or is off", {}
        if odds_source.match(game, [replace(found, start=start, day=start.astimezone(LEAGUE_ZONE).date())]) is None:
            return "its start does not fit your schedule", {}
        if not isinstance(book, Mapping):
            return "", {}
        if book.get("suspended") is not False or book.get("bookmakerIsActive") is False:
            return UNAVAILABLE, {}
        lines = lines_of(book, markets, at)
        closed = closed_mains(book, markets, lines)
    except (KeyError, TypeError, AttributeError, ValueError):
        return "its odds have another form than documented", {}
    body = {market: [quote.body() for quote in lines[market]] for market in MARKETS if market in lines}
    reason = f"closed for the moment: {', '.join(market_values.NAMES[market] for market in closed)}" if closed else ""
    return reason, {**body, **({CLOSED: closed} if closed and body else {})}


# --- What was shown last ---------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Offer:
    """What one bookmaker showed at one fetch, by game key and market."""

    bookmaker: str
    at: datetime
    day: str  # The NBA date that was asked about.
    games: Mapping[str, Mapping[str, tuple[Quote, ...]]] = field(default_factory=dict)
    closed: Mapping[str, frozenset[str]] = field(default_factory=dict)  # By game the markets whose main line was closed.

    @property
    def name(self) -> str:
        return book_name(self.bookmaker)

    @property
    def label(self) -> str:
        """For example "Fortuna, 20:41"."""
        return f"{self.name}, {poland(self.at)}"

    def quotes(self, game: str, market: str) -> tuple[Quote, ...]:
        return self.games.get(game, {}).get(market, ())

    def main(self, game: str, market: str) -> Quote | None:
        """The main line; None while the bookmaker has it closed."""
        return None if market in self.closed.get(game, ()) else main_quote(self.quotes(game, market))

    def at_line(self, game: str, market: str, line: float | None) -> Quote | None:
        """The odds of exactly this line."""
        return next((quote for quote in self.quotes(game, market) if quote.line == line), None)

    def nearest(self, game: str, market: str, line: float) -> Quote | None:
        """The line nearest to mine; of two equally near the one with the closer odds. None while the main line is closed."""
        if market in self.closed.get(game, ()):
            return None
        return min(self.quotes(game, market), key=lambda quote: (abs(quote.line - line), abs(quote.first - quote.second)), default=None)


def offers(rows: Iterable[Row]) -> list[Offer]:
    """Every fetch that was answered, oldest first."""
    rows = list(rows)
    lines: dict[tuple[str, datetime, str], dict] = {}
    closed: dict[tuple[str, datetime, str], dict] = {}
    for row in rows:
        if row.kind == LINES:
            name = row.bookmaker, row.at, row.day
            lines.setdefault(name, {})[row.game] = {
                market: tuple(map(quote_of, quotes)) for market, quotes in row.body.items() if market != CLOSED}
            if row.body.get(CLOSED):
                closed.setdefault(name, {})[row.game] = frozenset(row.body[CLOSED])
    return [Offer(name[0], name[1], name[2], lines.get(name, {}), closed.get(name, {})) for row in rows
            for name in [(row.bookmaker, row.at, row.day)] if row.kind == FETCH and not row.body.get("problem")]


def of_day(found: Iterable[Offer], game: Mapping) -> list[Offer]:
    """The fetches about the date of a game: one about another date says nothing of it."""
    return [one for one in found if one.day == str(game["game_date"])]


def newest(found: Iterable[Offer], bookmaker: str, before: datetime | None = None) -> Offer | None:
    """The last answered fetch of a bookmaker, before a moment when one is given."""
    return max((one for one in found if one.bookmaker == bookmaker and (before is None or one.at < before)),
               key=lambda one: one.at, default=None)


# --- Filling empty fields --------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Fill:
    """What a fetch puts into the empty fields of one game, and what it does not touch."""

    offer: Offer
    quotes: Mapping[str, Quote] = field(default_factory=dict)  # By market: the line and both odds to fill in.
    moved: Mapping[str, tuple[float, Quote]] = field(default_factory=dict)  # A saved line, and the main line shown now.


def fill_of(offer: Offer, game: Mapping, lines: Mapping[str, float | None], values: Values, markets: Iterable[str]) -> Fill:
    """``lines`` are my saved or imported lines by market, ``values`` what is saved beside them, ``markets`` those I may type.

    A field with a value is never filled over. A saved line whose odds are empty gets the odds of the same line only. A
    line that I saved after this fetch has not moved: the fetch is the older of the two.
    """
    name, quotes, moved = market_store.game_key(game), {}, {}
    for market in markets:
        quote, own = offer.main(name, market), values.own.get(market_values.key(game, market))
        if quote is None:
            continue
        line = lines.get(market)
        fits = own is not None and own.line == line
        odds = fits and (own.first is not None or own.second is not None)
        if market == WINNER:
            if not odds:
                quotes[market] = quote
        elif line is None:
            quotes[market] = quote
        elif line != quote.line:
            if not fits or offer.at >= own.line_at:
                moved[market] = line, quote
        elif not odds:
            quotes[market] = quote
    return Fill(offer, quotes, moved)


# --- My line, and the market line it is compared with ----------------------------------------------------------


def origin(offer: Offer) -> dict[str, str]:
    """What is stored with a line of mine that a fetch brought."""
    return {"source": odds_source.SOURCE, "book": offer.bookmaker, "at_utc": market_store.text(offer.at)}


def typed_origin(entries: Iterable[Entry]) -> dict[str, str]:
    return {"source": market_values.MANUAL, "book": chosen(entries).hand}


def confirmed(values: Values, found: Sequence[Offer], game: Mapping, before: datetime | None = None, *,
              main_only: bool = True) -> Values:
    """My fetched lines with the time at which their bookmaker last showed them.

    A line that a later fetch still shows is as good as looked at again. ``main_only``: only while it is still the main
    line, for a comparison of bare lines. A line typed by hand is confirmed by nobody but me.
    """
    name, own, found = market_store.game_key(game), {}, of_day(found, game)
    for key, mine in values.own.items():
        market = mine.market
        if mine.source == odds_source.SOURCE and key == market_values.key(game, market):
            for offer in found:
                if offer.bookmaker != mine.book or offer.at <= mine.line_at or before is not None and offer.at >= before:
                    continue
                shown = offer.main(name, market) if main_only else offer.at_line(name, market, mine.line)
                if shown is not None and shown.line == mine.line:
                    mine = replace(mine, line_at=offer.at)
        own[key] = mine
    return Values(own, dict(values.other), dict(values.first_other))


def check_change(entries: Iterable[Entry], game: Mapping, market: str, mine: float, other: float) -> Change:
    """The change that stores that I looked at my line and at Pinnacle's again because of a large gap."""
    name = market_values.key(game, market)
    entry = market_store.latest(entries, CHECKED).get(name)
    return Change(CHECKED, name, {**{one: game.get(one) for one in market_store.IDENTITY}, "market": market, "line": mine,
                                  "other": other}, entry.revision if entry else 0)


def is_checked(entries: Iterable[Entry], game: Mapping, market: str, mine: float | None, other: float,
               since: datetime | None = None) -> bool:
    """Whether I looked at exactly these two lines, after ``since`` when it is given: where odds belong to the comparison, a
    look says nothing about odds that came later."""
    entry = market_store.latest(entries, CHECKED).get(market_values.key(game, market))
    return entry is not None and (entry.body["line"], entry.body["other"]) == (mine, other) and (
        since is None or entry.recorded_at >= since)


def with_reference(values: Values, found: Sequence[Offer], game: Mapping, entries: Iterable[Entry],
                   before: datetime | None = None) -> Values:
    """The typed market lines, and Pinnacle's main line of the total and the handicap where I typed none.

    docs/RARE_SITUATIONS_PROTOCOL.md, change of 2026-12-30: the last fetch before tipoff counts. ``entries`` hold my
    checks of large gaps, also only those from before it.
    """
    values = confirmed(values, found, game, before)
    offer = newest(of_day(found, game), REFERENCE, before)
    if offer is None:
        return values
    name, checks = market_store.game_key(game), market_values.before(entries, before)
    for market in (FULL, HANDICAP):
        key, quote = market_values.key(game, market), offer.main(name, market)
        if key not in values.other and quote is not None:
            mine = values.own[key].line if key in values.own else None
            values.other[key] = Other(market, quote.line, None, mine, None, is_checked(checks, game, market, mine, quote.line),
                                      offer.at, 0, odds_source.SOURCE)
    return values


__all__ = ["Answer", "Fetched", "Offer", "Quote", "chosen", "confirmed", "fetch", "main_quote", "newest",
           "offers", "with_reference"]
