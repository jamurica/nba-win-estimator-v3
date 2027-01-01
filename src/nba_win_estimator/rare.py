"""The trial records without stakes: three rare situations and the winner test, as docs/RARE_SITUATIONS_PROTOCOL.md fixes them.

Every case is derived when the exports are written, from what was saved before tipoff (``market_store``), the forecasts
and the accepted scores of the journal. Nothing is recorded by hand and nothing is stored as a case, so a correction of
a score or a closing value corrects the record too. No case is a proposal and none enters another count of the program.
"""

import sqlite3
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from math import log
from pathlib import Path

from . import (
    app_inputs,
    game_notes,
    market_store,
    market_values,
    odds_source,
    pregame,
    pregame_store,
    roster,
)
from .closing_lines import MANUAL_SOURCE, reading_interval
from .current_data import INACTIVE_STATES, utc_datetime
from .forecast_ledger import LedgerSnapshot, read_snapshot, utc_text, write_csv
from .game_notes import CHECK, CLEAN, Side
from .market_store import CHECKED, CLOSE, FACTS, IDENTITY, OTHER, OWN, Entry
from .market_values import FULL, HANDICAP, LOSS, PUSH, WIN, WINNER, Values
from .player_status import SIDES, WITHDRAWN
from .v41_market import _poland

R1, R2, R3 = "R1", "R2", "R3"
RULES = {R1: "Total far from the market line", R2: "Handicap far from the market line", R3: "Long shot that we rate"}
MARKET_OF = {R1: FULL, R2: HANDICAP}
UNITS = {R1: "points", R2: "points", R3: "percentage points"}
LONG_ODDS, FAIR_ODDS = 5.00, 3.50
READ_EVERY = 50
TESTS = 3
RULE_LEVEL = 1 - 0.01 / TESTS / 2  # The t quantile of a two-sided 99.67% interval.
MOVES, NOT_SHOWN, TOO_FEW, TOO_EARLY = "Line moves the side's way", "Not shown", "Not enough dates", "Too early"
WINNER_GAMES = 300
GOOD_EV = 0.10
ROWS = (("EV above 0", 0.0), ("EV of at least 10%", GOOD_EV))
ALL = "All"
VERSIONS = (ALL, CLEAN, CHECK)
OPEN, UNCHECKED = "Open", "Not checked"
TYPED_LINE = "typed"
SMALL = 1e-9

CASES_FILE = "rare_cases.csv"
CASES_COLUMNS = (
    "rule", *IDENTITY, "matchup", "tipoff_pl", "side", "my_line", "market_line", "gap", "odds", "default_odds",
    "fair_odds", "state", "result", "profit", "closing", "movement", "closing_first_at_utc", "closing_source",
    "market_source",
)
SUMMARY_FILE = "rare_evaluation.csv"
SUMMARY_COLUMNS = (
    "rule", "name", "cases", "not_checked", "open", "won", "lost", "push", "needed", "profit", "mean_profit",
    "with_close", "mean_movement", "unit", "reading", "reading_cases", "reading_mean", "reading_low", "reading_high",
    "next_reading_cases", "as_of_utc",
)
WINNER_FILE = "winner_games.csv"
WINNER_COLUMNS = (
    *IDENTITY, "matchup", "tipoff_pl", "home_odds", "away_odds", "home_chance", "book_home_chance", "ev_home", "ev_away",
    "verdict", "reasons", "home_score", "away_score", "winner", "closing_home_odds", "closing_away_odds",
)
WINNER_SUMMARY_FILE = "winner_evaluation.csv"
WINNER_SUMMARY_COLUMNS = (
    "part", "row", "version", "games", "bets", "won", "real_share", "our_chance", "book_chance", "profit", "mean_profit",
    "our_log_loss", "book_log_loss", "log_loss_difference", "log_loss_low", "log_loss_high", "our_brier", "book_brier",
    "brier_difference", "brier_low", "brier_high", "note", "as_of_utc",
)


@dataclass(frozen=True, slots=True)
class Case:
    """One game that met a rule at tipoff, or a gap of 3 points or more whose lines were not checked."""

    rule: str
    game: Mapping
    tipoff: datetime
    side: str
    odds: float
    default_odds: bool
    my_line: float | None = None
    market_line: float | None = None
    fair_odds: float | None = None
    checked: bool = True
    result: str | None = None
    closings: tuple[tuple[datetime, float, str], ...] = ()  # When a movement was known, the movement and its source.
    closing: float | None = None
    market_source: str = ""  # Of the market line of R1 and R2: typed, or Pinnacle since the change of 2026-12-30.

    @property
    def profit(self) -> float | None:
        return None if self.result is None else market_values.profit(self.result, self.odds)

    @property
    def movement(self) -> float | None:
        return self.closings[-1][1] if self.closings else None

    def movement_at(self, moment: datetime) -> float:
        return [value for at, value, _ in self.closings if at <= moment][-1]


@dataclass(frozen=True, slots=True)
class WinnerGame:
    """One game with the odds of both teams and our forecast, both from before tipoff."""

    game: Mapping
    tipoff: datetime
    home_odds: float
    away_odds: float
    chance: float  # Ours, of the home team.
    book: float  # The bookmaker's, of the home team, without the margin.
    reasons: tuple[str, ...] = ()
    score: tuple[int, int] | None = None
    closing: tuple[float, float] | None = None

    @property
    def verdict(self) -> str:
        return game_notes.verdict(self.reasons)

    @property
    def home_won(self) -> bool | None:
        return None if self.score is None else self.score[0] > self.score[1]

    def side(self, home: bool) -> tuple[float, float, float]:
        """Our chance, the bookmaker's chance and the odds of one side."""
        return (self.chance, self.book, self.home_odds) if home else (1 - self.chance, 1 - self.book, self.away_odds)

    def ev(self, home: bool) -> float:
        chance, _, odds = self.side(home)
        return market_values.expected(chance, odds)


@dataclass(slots=True)
class Known:
    """Everything the records are read from."""

    snapshot: LedgerSnapshot
    entries: Sequence[Entry]
    odds: float  # The default odds of today, for a case without typed ones and without a line in the journal.
    now: datetime
    offers: Sequence[pregame.Offer] = ()  # What the bookmakers showed at every fetch before the games.
    finals: dict[str, dict] = field(default_factory=dict)
    forecasts: dict[str, list[dict]] = field(default_factory=dict)
    by_game: dict[str, list[Entry]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.finals = {row["fixture_id"]: row for row in self.snapshot.results if row.get("tipoff_utc")}
        for row in self.snapshot.forecasts:
            if row.get("variant") == "ensemble":
                self.forecasts.setdefault(row["fixture_id"], []).append(row)
        for entry in self.entries:
            if entry.kind in (OWN, OTHER, CLOSE, FACTS, CHECKED):
                self.by_game.setdefault("|".join(entry.key.split("|")[:4]), []).append(entry)


def usual_odds(known: Known, game: Mapping, tipoff: datetime) -> float:
    """The default odds in force before tipoff: those stored with the total line of the game, else those of today."""
    rows = [row for row in known.snapshot.market_lines if _same_game(row, game) and utc_datetime(row["recorded_at_utc"]) < tipoff]
    return float(max(rows, key=lambda row: row["revision"])["odds_over"]) if rows else known.odds


def _same_game(row: Mapping, game: Mapping) -> bool:
    return all(str(row.get(name)) == str(game.get(name)) for name in IDENTITY)


def games_of(known: Known) -> list[tuple[dict, datetime, tuple[int, int] | None]]:
    """The games something was typed for, which kept their date and were not called off: identity, tipoff and score."""
    fixtures = {row["fixture_id"]: row for row in known.snapshot.fixtures}
    found = []
    for entries in known.by_game.values():
        typed = next((entry.body for entry in entries if entry.kind in (OWN, OTHER)), None)
        if typed is None:
            continue
        final = known.finals.get(typed["fixture_id"])
        fixture = final or fixtures.get(typed["fixture_id"])
        if fixture is None or not _same_game(fixture, typed) or not fixture.get("tipoff_utc") \
                or fixture.get("fixture_state") in INACTIVE_STATES:
            continue
        score = (int(final["home_score"]), int(final["away_score"])) if final else None
        found.append(({name: typed[name] for name in IDENTITY}, utc_datetime(fixture["tipoff_utc"]), score))
    return sorted(found, key=lambda row: (row[1], row[0]["fixture_id"]))


def our_chance(known: Known, game: Mapping, tipoff: datetime) -> float | None:
    """The home win probability of the last ensemble forecast issued before tipoff."""
    rows = [row for row in known.forecasts.get(game["fixture_id"], ()) if _same_game(row, game)
            and utc_datetime(row["generated_at_utc"]) < tipoff and row.get("p_selected_home") is not None]
    return float(max(rows, key=lambda row: row["generated_at_utc"])["p_selected_home"]) if rows else None


# --- R1 to R3 --------------------------------------------------------------------------------------------------


def _movements(known: Known, game: Mapping, market: str, value: Callable[[Mapping], float | None],
               ) -> tuple[tuple[datetime, float, str], ...]:
    """Every movement that was known after tipoff, by the time it was entered. A value typed by hand wins."""
    rows: list[tuple[datetime, str, Mapping | None]] = []
    if market == FULL:
        rows = [(utc_datetime(row["recorded_at_utc"]), row["source"], row) for row in
                sorted(known.snapshot.closing_lines, key=lambda row: row["revision"])
                if row["market"] == "total" and _same_game(row, game)]
    else:
        prefix = f"{market_values.key(game, market)}|"
        rows = [(entry.recorded_at, entry.key.removeprefix(prefix), None if entry.body.get("withdrawn") else entry.body)
                for entry in known.by_game.get(market_store.game_key(game), ()) if entry.kind == CLOSE
                and entry.key.startswith(prefix) and "|own:" not in entry.key]
    held: dict[str, Mapping | None] = {}
    found: list[tuple[datetime, float, str]] = []
    for at, source, body in rows:
        held[source] = body
        alive = {name: row for name, row in held.items() if row is not None}
        if not alive:
            found = []
            continue
        chosen = MANUAL_SOURCE if MANUAL_SOURCE in alive else next(iter(alive))
        moved = value(alive[chosen])
        if moved is not None:
            found.append((at, moved, chosen))
    return tuple(found)


def _line_case(known: Known, rule: str, game: Mapping, tipoff: datetime, score: tuple[int, int] | None,
               values: Values) -> Case | None:
    market = MARKET_OF[rule]
    own = values.own.get(market_values.key(game, market))
    gap = market_values.gap_of(own, values.other.get(market_values.key(game, market)))
    if gap is None or not gap.shown:
        return None
    typed = own.odds(gap.side)
    closings = _movements(known, game, market, lambda row: None if row.get("line") is None else
                          market_values.movement(market, gap.side, gap.mine, row["line"]))
    moved = closings[-1][1] if closings else None
    first = gap.side == market_values.SIDES[market][0]
    source = odds_source.REFERENCE_NAME if gap.source else TYPED_LINE
    return Case(rule, game, tipoff, gap.side, typed or usual_odds(known, game, tipoff), typed is None, gap.mine, gap.line,
                checked=not gap.unchecked,
                result=market_values.settle(market, gap.side, gap.mine, *score) if score else None, closings=closings,
                closing=None if moved is None else gap.mine + (moved if first == (market == FULL) else -moved),
                market_source=source)


def _long_shot(known: Known, game: Mapping, tipoff: datetime, score: tuple[int, int] | None, values: Values) -> Case | None:
    own = values.own.get(market_values.key(game, WINNER))
    chance = our_chance(known, game, tipoff)
    if own is None or chance is None:
        return None
    for side, odds, ours in (("HOME", own.first, chance), ("AWAY", own.second, 1 - chance)):
        if odds is None or ours <= 0 or odds < LONG_ODDS - SMALL or 1 / ours > FAIR_ODDS + SMALL:
            continue
        place = 0 if side == "HOME" else 1
        before = market_values.fair_chances(own.first, own.second)

        def moved(row: Mapping, place: int = place, before: tuple | None = before) -> float | None:
            after = market_values.fair_chances(row.get("first"), row.get("second"))
            return None if before is None or after is None else 100 * (after[place] - before[place])

        closings = _movements(known, game, WINNER, moved)
        return Case(R3, game, tipoff, side, odds, False, fair_odds=1 / ours,
                    result=market_values.settle(WINNER, side, None, *score) if score else None, closings=closings,
                    closing=100 * before[place] + closings[-1][1] if closings and before else None)
    return None  # Both sides at once is impossible: the two fair odds of 3.50 would need chances of 57%.


def cases(known: Known) -> list[Case]:
    """The cases of all three rules in tipoff order, games still to be played included only once they have begun."""
    found = []
    for game, tipoff, score in games_of(known):
        if tipoff > known.now:
            continue
        entries = known.by_game[market_store.game_key(game)]
        values = pregame.with_reference(market_values.read_values(market_values.before(entries, tipoff)), known.offers, game,
                                        entries, tipoff)
        found += [_line_case(known, rule, game, tipoff, score, values) for rule in (R1, R2)]
        found.append(_long_shot(known, game, tipoff, score, values))
    return [case for case in found if case is not None]


def reading(found: Sequence[Case]) -> dict:
    """The reading of one rule at its last full fifty of cases with a closing value."""
    closed = sorted((case for case in found if case.closings), key=lambda case: (
        case.closings[0][0], case.tipoff, case.game["fixture_id"]))
    count = len(closed) // READ_EVERY * READ_EVERY
    result = {"reading": TOO_EARLY, "reading_cases": count, "next_reading_cases": count + READ_EVERY}
    if not count:
        return result
    chosen = closed[:count]
    moment = chosen[-1].closings[0][0]
    values = [case.movement_at(moment) for case in chosen]
    interval = reading_interval(values, [date.fromisoformat(case.game["game_date"]) for case in chosen], RULE_LEVEL)
    return {**result, "reading": TOO_FEW if interval is None else MOVES if interval["low"] > 0 else NOT_SHOWN,
            "reading_mean": sum(values) / count, "reading_low": interval["low"] if interval else None,
            "reading_high": interval["high"] if interval else None}


def summary_rows(found: Sequence[Case], now: datetime) -> list[dict]:
    rows = []
    for rule, name in RULES.items():
        mine = [case for case in found if case.rule == rule]
        real = [case for case in mine if case.checked]
        settled = [case for case in real if case.result is not None]
        decided = [case for case in settled if case.result != PUSH]
        moved = [case.movement for case in real if case.movement is not None]
        profit = sum(case.profit for case in settled)
        rows.append({
            "rule": rule, "name": name, "cases": len(real), "not_checked": len(mine) - len(real),
            "open": len(real) - len(settled), "won": sum(case.result == WIN for case in settled),
            "lost": sum(case.result == LOSS for case in settled), "push": len(settled) - len(decided),
            "needed": sum(1 / case.odds for case in decided) / len(decided) if decided else None,
            "profit": profit if settled else None, "mean_profit": profit / len(settled) if settled else None,
            "with_close": len(moved), "mean_movement": sum(moved) / len(moved) if moved else None, "unit": UNITS[rule],
            **reading(real), "as_of_utc": utc_text(now)})
    return rows


def _matchup(game: Mapping) -> str:
    return f"{game['away_team_id']} @ {game['home_team_id']}"


def case_rows(found: Sequence[Case]) -> list[dict]:
    rows = [{
        "rule": case.rule, **case.game, "matchup": _matchup(case.game), "tipoff_pl": _poland(utc_text(case.tipoff)),
        "side": case.side, "my_line": case.my_line, "market_line": case.market_line,
        "gap": None if case.my_line is None else round(case.market_line - case.my_line, 1), "odds": case.odds,
        "default_odds": "Yes" if case.default_odds else "", "fair_odds": case.fair_odds,
        "state": UNCHECKED if not case.checked else OPEN if case.result is None else "Settled",
        "result": case.result, "profit": case.profit, "closing": case.closing, "movement": case.movement,
        "closing_first_at_utc": utc_text(case.closings[0][0]) if case.closings else None,
        "closing_source": case.closings[-1][2] if case.closings else None, "market_source": case.market_source or None,
    } for case in found]
    return sorted(rows, key=lambda row: (row["game_date"], row["fixture_id"], row["rule"]), reverse=True)


# --- The winner ------------------------------------------------------------------------------------------------


def journal_sides(known: Known, game: Mapping, tipoff: datetime) -> dict[str, Side]:
    """What the journal knew of both teams before tipoff: whether they were checked, and the statuses."""
    snapshot, sides = known.snapshot, {}
    inputs = [row for row in snapshot.q1_inputs if _same_game(row, game) and not row["late"]
              and utc_datetime(row["recorded_at_utc"]) < tipoff]
    newest = max(inputs, key=lambda row: row["revision"], default={})
    changes, day = roster.items(known.entries, tipoff), date.fromisoformat(game["game_date"])
    for side in SIDES:
        team, players = game[f"{side}_team_id"], {}
        for row in snapshot.player_statuses:
            if _same_game(row, game) and row["team_id"] == team and not row["late"] \
                    and utc_datetime(row["recorded_at_utc"]) < tipoff:
                players[row["athlete_name"]] = row
        listed = [row for row in players.values() if row["status"] != WITHDRAWN]
        flag = newest.get(f"{side}_missing")
        sides[side] = Side(team, flag is not None, tuple(roster.apply(listed, changes, team, day)), flag)
    return sides


def facts_before(entries: Iterable[Entry], game: Mapping, moment: datetime | None) -> Mapping | None:
    """The facts about a game as they were saved before ``moment``."""
    key = market_store.game_key(game)
    found = [entry for entry in entries if entry.kind == FACTS and entry.key == key
             and (moment is None or entry.recorded_at < moment)]
    return found[-1].body if found else None


def winner_games(known: Known) -> list[WinnerGame]:
    """The games of the winner test, in tipoff order, once they have begun."""
    found = []
    for game, tipoff, score in games_of(known):
        rows = known.by_game[market_store.game_key(game)]
        own = market_values.read_values(market_values.before(rows, tipoff)).own.get(market_values.key(game, WINNER))
        chance = our_chance(known, game, tipoff)
        book = market_values.fair_chances(own.first, own.second) if own else None
        if tipoff > known.now or book is None or chance is None:
            continue
        closing = market_values.closings(rows, game, WINNER)
        found.append(WinnerGame(
            game, tipoff, own.first, own.second, chance, book[0],
            tuple(game_notes.reasons(game, journal_sides(known, game, tipoff), facts_before(rows, game, tipoff),
                                     known.entries, tipoff)), score,
            (closing.first, closing.second) if closing else None))
    return found


def winner_rows(found: Sequence[WinnerGame]) -> list[dict]:
    return sorted(({
        **row.game, "matchup": _matchup(row.game), "tipoff_pl": _poland(utc_text(row.tipoff)), "home_odds": row.home_odds,
        "away_odds": row.away_odds, "home_chance": row.chance, "book_home_chance": row.book, "ev_home": row.ev(True),
        "ev_away": row.ev(False), "verdict": row.verdict, "reasons": "; ".join(row.reasons),
        "home_score": row.score[0] if row.score else None, "away_score": row.score[1] if row.score else None,
        "winner": None if row.score is None else row.game["home_team_id" if row.home_won else "away_team_id"],
        "closing_home_odds": row.closing[0] if row.closing else None,
        "closing_away_odds": row.closing[1] if row.closing else None,
    } for row in found), key=lambda row: (row["game_date"], row["fixture_id"]), reverse=True)


def _log_loss(chance: float, won: bool) -> float:
    return -log(max(chance if won else 1 - chance, 1e-12))


def _difference(ours: Sequence[float], book: Sequence[float], days: Sequence[date]) -> tuple[dict | None, float]:
    values = [one - other for one, other in zip(ours, book, strict=True)]
    return reading_interval(values, days), sum(values) / len(values)


def _version(found: Sequence[WinnerGame], version: str) -> list[WinnerGame]:
    return [row for row in found if row.score is not None and version in (ALL, row.verdict)]


def _winner_note(games: int) -> str:
    return "" if games >= WINNER_GAMES else f"No conclusion below {WINNER_GAMES} games ({games} so far)"


def winner_summary(found: Sequence[WinnerGame], now: datetime) -> list[dict]:
    """Both chances on the same games, then the paper record at one unit, each for all, Clean and Check games."""
    stamp, output = utc_text(now), []
    for version in VERSIONS:
        rows = _version(found, version)
        row = {"part": "chances", "row": "Our chance and the bookmaker's", "version": version, "games": len(rows),
               "note": _winner_note(len(rows)), "as_of_utc": stamp}
        if rows:
            days = [date.fromisoformat(item.game["game_date"]) for item in rows]
            for name, score in (("log_loss", _log_loss), ("brier", lambda chance, won: (chance - won) ** 2)):
                ours, book = ([score(value, item.home_won) for value, item in zip(chances, rows, strict=True)]
                              for chances in ([item.chance for item in rows], [item.book for item in rows]))
                interval, mean = _difference(ours, book, days)
                row.update({f"our_{name}": sum(ours) / len(ours), f"book_{name}": sum(book) / len(book),
                            f"{name}_difference": mean, f"{name}_low": interval["low"] if interval else None,
                            f"{name}_high": interval["high"] if interval else None})
        output.append(row)
    for label, limit in ROWS:
        for version in VERSIONS:
            rows = _version(found, version)
            bets = [(item.side(home), item.home_won == home) for item in rows for home in (True, False)
                    if (item.ev(home) > SMALL if limit == 0 else item.ev(home) >= limit - SMALL)]
            count = len(bets)
            profit = sum(odds - 1 if won else -1.0 for (_, _, odds), won in bets)
            output.append({
                "part": "paper", "row": label, "version": version, "games": len(rows), "bets": count,
                "won": sum(won for _, won in bets), "real_share": sum(won for _, won in bets) / count if count else None,
                "our_chance": sum(ours for (ours, _, _), _ in bets) / count if count else None,
                "book_chance": sum(book for (_, book, _), _ in bets) / count if count else None,
                "profit": profit if count else None, "mean_profit": profit / count if count else None,
                "note": _winner_note(len(rows)), "as_of_utc": stamp})
    return output


# --- Exports ---------------------------------------------------------------------------------------------------


def write_views(data_dir: Path, output: Path, *, now: datetime | None = None) -> dict:
    """Write the four exports. It never raises: a failure is one sentence under ``rare_error``."""
    moment = now or datetime.now(UTC)
    try:
        path = market_store.store_path(data_dir)
        entries = market_store.read(path)
        snapshot = read_snapshot(output / "forecast_ledger.sqlite3", now=moment) if entries else LedgerSnapshot([], [], [], [])
        known = Known(snapshot, entries, app_inputs.default_odds(data_dir)["full"], moment,
                      pregame.offers(pregame_store.read(path)))
        found, games = cases(known), winner_games(known)
        write_csv(output / CASES_FILE, CASES_COLUMNS, case_rows(found))
        write_csv(output / SUMMARY_FILE, SUMMARY_COLUMNS, summary_rows(found, moment))
        write_csv(output / WINNER_FILE, WINNER_COLUMNS, winner_rows(games))
        write_csv(output / WINNER_SUMMARY_FILE, WINNER_SUMMARY_COLUMNS, winner_summary(games, moment))
        return {"rare_written": True}
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error) as error:
        return {"rare_error": f"The rare situations and the winner test were not written. {error}"}
