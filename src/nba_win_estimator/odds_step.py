"""The closing lines that Daily Update fetches by itself, and the check that must pass before it may.

The step runs after every forecast and price of the update, only when it is switched on in Settings. It takes the priced
games of the last seven days that have no closing line yet, A and B first, oldest first, and stores the reference
bookmaker's last pregame line in the journal with its source, bookmaker and price time. A value typed by hand is never
replaced. Whatever fails is a warning and stops nothing.
"""

import sqlite3
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from . import closing_lines, market_store, market_values, odds_source
from .closing_lines import (
    MANUAL_SOURCE,
    WINDOW,
    ClosingImport,
    latest_closing,
    window_error,
)
from .current_data import DAY, INACTIVE_STATES, LEAGUE_ZONE, utc_datetime
from .forecast_ledger import (
    FIXTURE_KEYS,
    LedgerSnapshot,
    append_closing_records,
    fingerprint,
    fixture_key,
    read_snapshot,
    utc_text,
)
from .market_store import CLOSE, SOURCE, STEP, Change, Entry
from .market_values import FULL, HANDICAP, WINNER
from .odds_source import (
    REFERENCE,
    REFERENCE_NAME,
    Client,
    Close,
    GameError,
    OddsError,
    Quota,
)
from .v41_market import same_meeting

SWITCH, OWN_BOOK, START = "closing_step", "closing_own_book", "closing_start"  # Settings in the market file.
CHECKED, LAST = "check", "last"
RESERVE = 50  # Requests of the month that the step never uses.
GAMES_PER_RUN = 20
TRIES = 3  # A game without an answer is asked for on this many days.
NEVER = date.max  # The start of counting while the file that holds it cannot be read: no line counts, so nothing is concluded.
OVER = timedelta(hours=3)  # After tipoff, when a game has surely ended.
JOURNAL_MARKETS = {FULL: "total", "q1_total": "q1_total", "q1_home": "q1_home", "q1_away": "q1_away"}
CHECK_DAYS = 3
ALLOWED, REFUSED, UNKNOWN = "allowed", "refused", "unknown"
CHECK_GAMES = 3  # The check asks for the price history of so many games until one has it.


# --- Settings --------------------------------------------------------------------------------------------------


def check_of(entries: Iterable[Entry]) -> Mapping:
    """The result of the last check of the source; empty before the first."""
    entry = market_store.latest(entries, SOURCE).get(CHECKED)
    return entry.body if entry else {}


def passed(entries: Iterable[Entry]) -> bool:
    return bool(check_of(entries).get("passed"))


def own_books(entries: Iterable[Entry]) -> dict[str, str]:
    """The bookmakers to choose from: none, and those that the plan allowed in the last check. A check of v5.8.0 or
    earlier did not test the plan; its list was the live list of the source."""
    listed = check_of(entries).get("books") or ()
    return {slug: name for slug, name in odds_source.OWN_BOOKS.items() if not slug or slug in listed}


def plan_of(entries: Iterable[Entry]) -> dict[str, str]:
    """What the last check found out about each bookmaker: ``ALLOWED``, ``REFUSED`` or ``UNKNOWN``; empty before it."""
    return dict(check_of(entries).get("plan") or {})


def own_book(entries: Iterable[Entry]) -> str:
    """My own bookmaker as it is sent to the source; empty when the last check did not find the stored name."""
    entries = list(entries)
    stored = str(market_store.setting(entries, OWN_BOOK, "") or "")
    return stored if stored in own_books(entries) else ""


def switched_on(entries: Iterable[Entry]) -> bool:
    entries = list(entries)
    return bool(market_store.setting(entries, SWITCH, False)) and passed(entries)


def start_date(entries: Iterable[Entry]) -> date | None:
    """The NBA date from which closing lines count. Its first revision holds for good."""
    first = next((entry for entry in entries if entry.kind == market_store.SETTING and entry.key == START), None)
    return date.fromisoformat(first.body["value"]) if first else None


def counted_start(path: Path) -> date | None:
    """The start date for a reading of closing lines; ``NEVER`` while the file cannot be read."""
    try:
        return start_date(market_store.read(path))
    except (ValueError, OSError):
        return NEVER


def switch_changes(entries: Iterable[Entry], on: bool, now: datetime) -> list[Change]:
    """Switch the step on or off. The first time it is switched on, counting starts on the next NBA date."""
    entries = list(entries)
    if on and not passed(entries):
        raise market_store.MarketError("First run the check of the source on Operations. It has to pass")
    changes = [market_store.setting_change(entries, SWITCH, on)]
    if on and start_date(entries) is None:
        changes.append(market_store.setting_change(entries, START, (now.astimezone(LEAGUE_ZONE).date() + DAY).isoformat()))
    return changes


# --- The check -------------------------------------------------------------------------------------------------


def _yes(found: bool, name: str, detail: str = "") -> str:
    return f"{'Found' if found else 'NOT found'}: {name}{f' ({detail})' if detail else ''}"


@contextmanager
def _question(name: str) -> Iterator[None]:
    """Name the question whose answer failed."""
    try:
        yield
    except OddsError as error:
        raise type(error)(f"The question for {name} failed. {error}") from None
    except (KeyError, TypeError, AttributeError, ValueError):
        raise OddsError(f"The question for {name} failed. The answer has another form than documented") from None


def _clock(moment: datetime | None) -> str:
    return "unknown" if moment is None else f"{moment.astimezone(UTC):%Y-%m-%d %H:%M} UTC"


def _allowed(client: Client, slug: str, before: str | None) -> str:
    """Whether the plan allows the lines of a bookmaker before the games, from one question about tonight.

    Only a refusal says no, and only odds say yes. Anything else, such as a morning without odds, proves nothing: then
    the answer of an earlier check stays.
    """
    try:
        found = odds_source.has_odds(odds_source.before_games(client, slug), slug)
    except odds_source.RefusedError:
        return REFUSED
    except odds_source.QuotaError:
        raise
    except OddsError:
        found = False
    return ALLOWED if found else before or UNKNOWN


def _plan_text(slug: str, state: str) -> str:
    name = REFERENCE_NAME if slug == REFERENCE else odds_source.OWN_BOOKS[slug]
    return {ALLOWED: f"Your plan allows {name}", REFUSED: f"Your plan does NOT allow {name}, so it is not offered",
            UNKNOWN: f"Not known whether your plan allows {name}: the source had no odds of it. Check again when tonight's games have odds",
            }[state]


def check(data_dir: Path, output: Path, *, client: Client | None = None, now: datetime | None = None) -> tuple[str, dict]:
    """Ask the source about finished games and say what is there. Nothing goes to the journal.

    These questions count for the month: the bookmakers, the markets, the games, and one for each bookmaker by name.
    """
    moment = now or datetime.now(UTC)
    path = market_store.store_path(data_dir)
    entries = market_store.read(path)
    client = client or Client(odds_source.key())
    today = moment.astimezone(LEAGUE_ZONE).date()
    days = [today - number * DAY for number in range(1, CHECK_DAYS + 1)]
    lines, good = [], True
    with _question("the account"):
        plan = odds_source.quota(client.get("/v4/account"))
    lines.append(f"Requests this month: {plan.used} of {plan.limit} used")
    with _question("the bookmakers"):
        slugs = {str(row["slug"]) for row in client.get("/v4/bookmakers")}  # type: ignore[attr-defined]
    stored = str(market_store.setting(entries, OWN_BOOK, "") or "")
    own = stored if stored in slugs else ""
    with _question("the markets"):
        markets = odds_source.market_map(client.get("/v4/markets", sportId=odds_source.BASKETBALL))
    with _question("the games"):
        listed = odds_source.finished_games(client, days)
        games = odds_source.nba_games(listed)
    fixtures = {row["fixture_id"]: row for row in read_snapshot(output / "forecast_ledger.sqlite3", now=moment).results
                if row.get("tipoff_utc") and row["game_date"] in {day.isoformat() for day in days}}
    pairs = [(game, found) for game in sorted(fixtures.values(), key=lambda row: row["tipoff_utc"], reverse=True)
             if (found := odds_source.match(game, games))]
    lines.append(_yes(bool(games), "finished NBA games", f"{len(games)} in the last {CHECK_DAYS} days" if games else
                      f"the source lists {len(listed) or 'no'} finished basketball games for the last {CHECK_DAYS} days"
                      f"{', none of them NBA' if listed else ''}"))
    lines.append(_yes(bool(pairs) or not fixtures, "the same games as in the journal", f"{len(pairs)} of {len(fixtures)}"))
    good &= bool(pairs)
    kinds = {row[0] for row in markets.values()}
    prices, mine = {}, []
    for game, found in pairs[:CHECK_GAMES]:
        example = f"{game['away_team_id']} @ {game['home_team_id']}"
        with _question("the price history"):
            try:
                answer = odds_source.price_history(client, found, own)
                prices = {row.market: row for row in odds_source.closes(answer, REFERENCE, markets, found.cut)}
                reason = f"no closing price of {REFERENCE_NAME}"
            except GameError as error:
                reason = str(error)
            else:
                with suppress(KeyError, TypeError, AttributeError, ValueError):
                    mine = odds_source.closes(answer, own, markets, found.cut) if own else []
        if prices:
            break
        lines.append(_yes(False, f"the price history of {example}", reason))
    if prices:
        lines.append(f"Example game: {example}, planned start {_clock(found.start)}, real start {_clock(found.real_start)}")
        for name in market_values.MARKETS:
            row = prices.get(name)
            detail = "" if row is None else (f"{row.line:g}, " if row.line is not None else "") + f"{row.first:.2f} / {row.second:.2f}"
            lines.append(_yes(row is not None, f"closing {market_values.NAMES[name]} at {REFERENCE_NAME} for {example}", detail))
        if own:
            lines.append(_yes(bool(mine), f"prices of {odds_source.OWN_BOOKS.get(own, own)}, your own bookmaker"))
    good &= FULL in prices
    if stored and not own:
        lines.append(_yes(False, f"your stored bookmaker {stored}", "it is not asked for; choose again in Settings"))
    known = [slug for slug in odds_source.OWN_BOOKS if slug in slugs]
    lines.append(_yes(REFERENCE in slugs, f"{REFERENCE_NAME}, the reference bookmaker"))
    lines.append(_yes(bool(known), "Polish bookmakers", ", ".join(odds_source.OWN_BOOKS[slug] for slug in known)))
    before = plan_of(entries)
    plans = {slug: _allowed(client, slug, before.get(slug)) for slug in ([REFERENCE] if REFERENCE in slugs else []) + known}
    lines += [_plan_text(slug, state) for slug, state in plans.items()]
    good &= REFERENCE in slugs and FULL in kinds
    lines.append(f"This check used {client.counted} requests of the month")
    body = {"passed": good, "at_utc": utc_text(moment), "lines": lines, "markets": markets,
            "books": [slug for slug in known if plans[slug] == ALLOWED], "plan": plans, "calls": client.calls}
    held = market_store.latest(entries, SOURCE).get(CHECKED)
    month = market_store.latest(entries, SOURCE).get(_month(moment))
    market_store.save(path, [Change(SOURCE, CHECKED, body, held.revision if held else 0),
                             Change(SOURCE, _month(moment), {"limit": plan.limit, "used": plan.used + client.counted},
                                    month.revision if month else 0)], now=moment)
    verdict = "The source passed the check. You can switch the closing lines on in Settings" if good else \
        "The source did not pass the check, so the closing lines stay off"
    return f"{verdict}. " + ". ".join(lines), {} if good else {"odds_check_failed": True}


# --- The step --------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Wanted:
    """A finished game with a priced line that has no closing line yet."""

    game: Mapping
    tipoff: datetime
    graded: bool  # One of the missing lines has grade A or B.
    days_left: int


def wanted(snapshot: LedgerSnapshot, entries: Iterable[Entry], now: datetime) -> list[Wanted]:
    """The games to ask for, A and B first, then the oldest. Games asked for on three days in vain are left out."""
    states = {row["fixture_id"]: row.get("fixture_state") for row in snapshot.fixtures}
    tried = market_store.latest(entries, SOURCE)
    missing: dict[str, list[closing_lines.Case]] = {}
    for case in closing_lines.clv_cases(snapshot):
        if case.closing is None and case.tipoff + OVER <= now and window_error(case.tipoff, now) is None \
                and states.get(case.fixture["fixture_id"]) not in INACTIVE_STATES:
            missing.setdefault(market_store.game_key(case.fixture), []).append(case)
    found = []
    for key, cases in missing.items():
        before = tried.get(f"game|{key}")
        if before is not None and before.body["tries"] >= TRIES:
            continue
        found.append(Wanted(cases[0].fixture, cases[0].tipoff, any(
            case.sides[closing_lines.AS_RECORDED][1] in ("A", "B") for case in cases),
            max(0, (cases[0].tipoff + WINDOW - now).days)))
    return sorted(found, key=lambda one: (not one.graded, one.tipoff, one.game["fixture_id"]))


def plan_closings(snapshot: LedgerSnapshot, values: Iterable[tuple[Mapping, Close]], *,
                  recorded_at: datetime) -> tuple[list[dict], ClosingImport]:
    """The journal rows of the fetched lines. A market that has a line already, typed or fetched, keeps it."""
    fixtures = {row["fixture_id"]: row for row in snapshot.fixtures}
    latest, report, rows = latest_closing(snapshot.closing_lines), ClosingImport(), []
    for game, close in values:
        market = JOURNAL_MARKETS.get(close.market)
        fixture = fixtures.get(game["fixture_id"])
        if market is None or close.line is None or fixture is None or not same_meeting(game, fixture) \
                or window_error(utc_datetime(fixture["tipoff_utc"]), recorded_at):
            continue
        previous = latest.get((fixture["fixture_id"], market))
        if previous is not None and same_meeting(previous, fixture):
            continue
        try:
            line = closing_lines.closing_value(close.line, market)
        except ValueError:
            continue  # Outside the range of the market: probably another game or another market.
        row = {**{key: fixture[key] for key in FIXTURE_KEYS}, "fixture_key": fixture_key(fixture), "market": market,
               "line": line, "source": odds_source.SOURCE, "bookmaker": REFERENCE, "price_at_utc": utc_text(close.price_at),
               "odds_over": close.first, "odds_under": close.second, "revision": previous["revision"] + 1 if previous else 1,
               "recorded_at_utc": utc_text(recorded_at), "reason": "new"}
        rows.append({**row, "closing_id": fingerprint(row)})
        report.recorded += 1
    return rows, report


def _private(game: Mapping, close: Close, bookmaker: str, source: str) -> tuple[str, dict]:
    """A value for the market file: the handicap and the winner, and every market of my own bookmaker."""
    return f"{market_values.key(game, close.market)}|{source}", {
        **{name: game[name] for name in market_store.IDENTITY}, "market": close.market, "source": odds_source.SOURCE,
        "bookmaker": bookmaker, "line": close.line, "first": close.first, "second": close.second,
        "price_at_utc": utc_text(close.price_at)}


def _month(now: datetime) -> str:
    return f"requests|{now.astimezone(UTC):%Y-%m}"


def _fetch(client: Client, games: Sequence[Wanted], markets: Mapping, own: str) -> tuple[list, list, dict, str]:
    """The closing prices of the games: for the journal, for the market file, by game what happened, and why it stopped."""
    known = odds_source.nba_games(odds_source.finished_games(client, [date.fromisoformat(one.game["game_date"]) for one in games]))
    if not known:  # These games were played, so the list is at fault and no game uses up a try.
        return [], [], {}, "the source lists no finished NBA game for these days"
    journal, private, seen = [], [], {}
    for one in games:
        key = market_store.game_key(one.game)
        found = odds_source.match(one.game, known)
        if found is None:
            seen[key] = "the source has no such game, or it is in doubt"
            continue
        try:
            answer = odds_source.price_history(client, found, own)
            prices = odds_source.closes(answer, REFERENCE, markets, found.cut)
        except GameError as error:  # Only this game: the others may still have an answer.
            seen[key] = str(error)
            continue
        except OddsError as error:
            return journal, private, seen, str(error)
        except (KeyError, TypeError, AttributeError, ValueError):
            seen[key] = "its price history has another form than documented"
            continue
        try:
            mine = odds_source.closes(answer, own, markets, found.cut) if own else []
        except (KeyError, TypeError, AttributeError, ValueError):
            mine = []  # Only a description: it never costs the line of the reference bookmaker.
        journal += [(one.game, price) for price in prices]
        private += [_private(one.game, price, REFERENCE, odds_source.SOURCE) for price in prices
                    if price.market in (HANDICAP, WINNER)]
        private += [_private(one.game, price, own, f"own:{own}") for price in mine]
        seen[key] = "" if any(price.market in JOURNAL_MARKETS for price in prices) else f"no closing price of {REFERENCE_NAME}"
    return journal, private, seen, ""


def step(data_dir: Path, output: Path, *, client: Callable[[], Client] | None = None, now: datetime | None = None) -> dict:
    """Fetch the missing closing lines. It never raises: a failure is one sentence under ``odds_error``."""
    moment, path = now or datetime.now(UTC), market_store.store_path(data_dir)
    try:
        entries = market_store.read(path)
        if not switched_on(entries):
            return {}
    except (ValueError, OSError) as error:
        return {"odds_error": f"The closing lines were not fetched. {error}"}
    left: list[Wanted] = []
    try:
        ledger = output / "forecast_ledger.sqlite3"
        left = wanted(read_snapshot(ledger, now=moment), entries, moment)
        if not left:
            return _done(path, entries, moment, None, 0, [], "", {})
        api = client() if client else Client(odds_source.key())
        plan = odds_source.quota(api.get("/v4/account"))
        if plan.left <= RESERVE:
            text = f"only {plan.left} of {plan.limit} requests are left this month, and {RESERVE} stay in reserve"
            return _done(path, entries, moment, plan, 0, left, text, {})
        now_asked, later = left[:GAMES_PER_RUN], left[GAMES_PER_RUN:]
        journal, private, seen, problem = _fetch(api, now_asked, check_of(entries).get("markets") or {}, own_book(entries))
        # The answers are here: the time of storing is read again, because the calls took a while.
        moment = now or datetime.now(UTC)
        snapshot, report = append_closing_records(ledger, lambda known: plan_closings(known, journal, recorded_at=moment),
                                                  now=moment, backup_dir=data_dir / "backups")
        held = market_store.latest(entries, CLOSE)
        market_store.save(path, [Change(CLOSE, key, body, held[key].revision if key in held else 0)
                                 for key, body in private if key not in held], now=moment)
        closing_lines.write_clv_views(output, snapshot, now=moment, start=start_date(entries))
        keys = {market_store.game_key(one.game): one for one in now_asked}
        open_games = [one for key, one in keys.items() if seen.get(key) != ""] + later
        return _done(path, entries, moment, Quota(plan.limit, plan.used + 1), report.recorded, open_games, problem, seen)
    except (ValueError, OSError) as error:
        return _done(path, entries, moment, None, 0, left, str(error), {})
    except sqlite3.Error as error:
        return _done(path, entries, moment, None, 0, left, f"the journal could not be used ({error})", {})
    except (KeyError, TypeError, AttributeError) as error:
        text = f"an answer or a stored row has another form than expected ({type(error).__name__})"
        return _done(path, entries, moment, None, 0, left, text, {})


def _done(path: Path, entries: Sequence[Entry], now: datetime, plan: Quota | None, stored: int, left: Sequence[Wanted],
          problem: str, seen: Mapping[str, str]) -> dict:
    """Remember what the step did, for the page and for the next run, and say it in one sentence."""
    held = market_store.latest(entries, STEP).get(LAST)
    counted = market_store.latest(entries, SOURCE)
    changes = [Change(STEP, LAST, {
        "at_utc": utc_text(now), "stored": stored, "left": len(left), "problem": problem,
        "days_left": min((one.days_left for one in left), default=None)}, held.revision if held else 0)]
    if plan is not None:
        before = counted.get(_month(now))
        changes.append(Change(SOURCE, _month(now), {"limit": plan.limit, "used": plan.used}, before.revision if before else 0))
    day, given_up = now.astimezone(UTC).date().isoformat(), []
    for key, text in seen.items():
        name = f"game|{key}"
        before = counted.get(name)
        tries = before.body["tries"] if before else 0
        if before is None or before.body.get("day") != day:  # Several updates of one day are one try.
            tries += 1
        if text and tries >= TRIES:
            _, date_, away, home = key.split("|")
            given_up.append(f"{away} @ {home} ({date_})")
        changes.append(Change(SOURCE, name, {"tries": tries, "text": text, "day": day}, before.revision if before else 0))
    try:
        market_store.save(path, changes, now=now)
    except (ValueError, OSError) as error:
        problem = problem or str(error)
    games = f"{len(left)} finished {'game has' if len(left) == 1 else 'games have'} no closing line yet"
    if given_up:
        games += f". Not asked for again: {', '.join(given_up)}. You can type these lines within 7 days of the tipoff"
    if problem:
        return {"odds_error": f"The closing lines were not all fetched: {problem.rstrip('.')}{f'. {games}' if left else ''}"}
    if not stored and not left:
        return {}
    text = f"{stored} closing lines fetched"
    if plan is not None:
        text += f", {plan.used} of {plan.limit} requests used this month"
    return {"closing_lines_fetched": stored, "odds_message": f"{text}. {games}" if left else text}


__all__ = ["MANUAL_SOURCE", "check", "start_date", "step", "switch_changes", "switched_on", "wanted"]
