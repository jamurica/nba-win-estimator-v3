"""Manual closing lines and closing line value (CLV) of the priced total and Q1 lines.

The closing line is the bookmaker's last pregame line of a market, not a live line. The user enters it at or after
tipoff, up to seven days later. Each value is stored as an immutable revision in the journal's ``closing_lines`` table
with the import time and the source ``manual``; a correction adds the next revision and the latest one counts. It
belongs to the game by date and teams: a new tipoff on the same date keeps it, a new date needs its own.

CLV is measured in points for each priced line: closing minus priced line for an OVER, priced minus closing line for an
UNDER. A positive value means the side beat the close. It needs no game result, so it gathers evidence far faster
than hit rate or return. The lines are the ones evaluation uses (the latest valid revision before tipoff that has a
side); a line without a closing line is counted, not scored.

The evaluation reports, per data status, market, pricing method and tier, the mean CLV with a bootstrap interval, the
share of positive CLV with a Wilson interval and the share at zero. These figures follow every import and describe.

One row is pre-registered as the primary reading: Total, As recorded, Fresh, A+B. Only that row can read "Edge
indicated"; every other row is descriptive, because reading many rows would find edges by chance. Since 2026-12-28 it is
read only at 100, 200, 300... lines with a closing line and keeps its last reading in between. Reading the 95% interval
after every import, as before, showed an edge in 14 to 20% of simulated seasons without one. Since 2026-12-29 a reading
uses ``reading_interval``: the wider of two 99% intervals, one by NBA dates and one by 14-day blocks. A reading takes the first 100, 200, 300... lines in the order their closing lines were first entered, with
the values stored at that moment, so it can be recomputed from the journal at any time; a closing line corrected later
enters at the next reading.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from math import sqrt
from pathlib import Path

import numpy as np

from .bias_pricing import (
    BLOCK_DAYS,
    BOOTSTRAP_SEED,
    BOOTSTRAP_TRIALS,
    CASES_METHOD,
    METHOD,
    METHOD_LABELS,
    MIN_BLOCKS,
    PREVIOUS_METHOD,
)
from .bias_pricing import by_method as _by_method
from .current_data import INACTIVE_STATES, utc_datetime
from .forecast_ledger import (
    CLOSING_MARKETS,
    FIXTURE_KEYS,
    LedgerSnapshot,
    append_closing_records,
    fingerprint,
    fixture_key,
    utc_text,
    write_csv,
)
from .freshness import FRESH_DATA, STALE_DATA
from .q1_market import q1_line
from .v41_market import (
    AS_RECORDED,
    EVALUATED,
    _poland,
    market_line,
    same_meeting,
    wilson_interval,
)

MARKET_LABELS = {"total": "Total", "q1_total": "Q1 total", "q1_home": "Q1 home", "q1_away": "Q1 away"}
# The app's saved field of each closing market.
ENTRY_FIELDS = {"total": "closing_line", "q1_total": "closing_q1_total", "q1_home": "closing_q1_home",
                "q1_away": "closing_q1_away"}
MANUAL_SOURCE = "manual"
WINDOW = timedelta(days=7)
SEGMENTS = ("A", "B", "A+B", "PASS")
METHODS = (AS_RECORDED, METHOD_LABELS[METHOD], METHOD_LABELS[PREVIOUS_METHOD], METHOD_LABELS[CASES_METHOD])
MIN_DATES = 20
PRIMARY = {"data_status": FRESH_DATA, "market": MARKET_LABELS["total"], "method": AS_RECORDED, "segment": "A+B"}
READ_EVERY = 100  # Lines with a closing line between two readings, and before the first one.
READ_LEVEL = 0.995  # Of the t quantile: a two-sided 99% interval.
READ_BLOCKS = 3  # 14-day blocks that a reading needs, besides ``MIN_DATES`` NBA dates.
EDGE, NO_EDGE, TOO_EARLY, TOO_FEW = "Edge indicated", "No edge indicated", "Too early", "Too few dates"
BLOCKS_UNIT, DATES_UNIT = "14-day blocks", "NBA dates"
ZERO = 1e-9

ISSUE_PREFIX = "Closing"
FIXTURES_FILE = "closing_fixtures.csv"
FIXTURE_COLUMNS = (
    "fixture_id", "game_date", "away_team_id", "home_team_id", "tipoff_utc", "tipoff_pl", "fixture_state",
    *(f"{market}_{name}" for market in CLOSING_MARKETS for name in ("line", "side")),
    *(f"closing_{market}" for market in CLOSING_MARKETS), "open_until_utc", "open_until_pl", "status",
)
LINES_FILE = "clv_lines.csv"
LINE_COLUMNS = (
    "fixture_id", "game_date", "matchup", "tipoff_pl", "market", "data_status", "recorded_pl", "line", "side", "tier",
    "closing_line", "closing_revision", "closing_recorded_pl", "clv", "robust_side", "robust_tier", "robust_clv",
    "previous_side", "previous_tier", "previous_clv",
)
EVALUATION_FILE = "clv_evaluation.csv"
EVALUATION_COLUMNS = (
    "data_status", "market", "method", "segment", "lines", "with_close", "without_close", "mean_clv",
    "mean_clv_low95", "mean_clv_high95", "interval_unit", "interval_groups", "positive", "zero", "negative",
    "positive_share", "positive_low95", "positive_high95", "zero_share", "negative_share", "primary", "reading",
    "reading_lines", "reading_at_utc", "reading_mean_clv", "reading_low99", "reading_high99", "next_reading_lines",
    "sample_note", "as_of_utc",
)


# --- Typed values --------------------------------------------------------------------------------------------------


def closing_value(value: object, market: str) -> float:
    """A closing line on the half-point grid and in the range of the market's priced lines."""
    if market not in CLOSING_MARKETS:
        raise ValueError(f"Unknown closing-line market {market!r}")
    if market == "total":
        return market_line(value)
    line = q1_line(value, market.removeprefix("q1_"))
    if line is None:
        raise ValueError(f"Enter the {MARKET_LABELS[market]} closing line")
    return line


def window_error(tipoff: datetime, moment: datetime) -> str | None:
    """Why a closing line cannot be recorded at ``moment``, or None: it is open from tipoff for seven days."""
    if moment < tipoff:
        return f"A closing line can be entered from tipoff ({_poland(utc_text(tipoff))[:16].replace('T', ' ')} Poland time)"
    if moment > tipoff + WINDOW:
        return "A closing line can be entered up to 7 days after tipoff"
    return None


# --- Import --------------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class ClosingImport:
    recorded: int = 0
    unchanged: int = 0
    issues: list[dict] = field(default_factory=list)


def latest_closing(rows: Iterable[Mapping]) -> dict[tuple[str, str], dict]:
    """The newest stored revision per fixture and market."""
    latest: dict[tuple[str, str], dict] = {}
    for row in rows:
        key = (row["fixture_id"], row["market"])
        if key not in latest or row["revision"] > latest[key]["revision"]:
            latest[key] = dict(row)
    return latest


def plan_closing_import(snapshot: LedgerSnapshot, entries: Iterable[Mapping], *,
                        recorded_at: datetime) -> tuple[list[dict], ClosingImport]:
    """Validate typed closing lines, one entry per fixture and market, and return the new revisions.

    A value equal to the latest revision is unchanged, however long ago it was stored and whatever became of the game;
    a different value is the next revision, from tipoff for seven days.
    """
    stamp = utc_text(recorded_at)
    entries = [entry for entry in entries if entry.get("line") not in (None, "")]
    counts: dict[tuple, int] = {}
    for entry in entries:
        key = (entry.get("fixture_id"), entry.get("market"))
        counts[key] = counts.get(key, 0) + 1
    fixtures = {row["fixture_id"]: row for row in snapshot.fixtures}
    latest = latest_closing(snapshot.closing_lines)
    report, rows = ClosingImport(), []
    for entry in entries:
        identifier, market = entry.get("fixture_id"), entry.get("market")
        try:
            if counts[(identifier, market)] > 1:
                raise ValueError("Several closing lines refer to this fixture and market")
            fixture = fixtures.get(identifier)
            if fixture is None:
                raise ValueError("Fixture ID is not in the schedule")
            if any(str(entry.get(key) or "").strip() != str(fixture[key]) for key in
                   ("game_date", "away_team_id", "home_team_id")):
                raise ValueError("Fixture date or teams differ from the verified schedule")
            value = closing_value(entry["line"], market)
            previous = latest.get((identifier, market))
            known = previous is not None and same_meeting(previous, fixture)
            if known and previous["line"] == value:
                report.unchanged += 1
                continue
            if not fixture.get("tipoff_utc"):
                raise ValueError("Fixture has no verified tipoff")
            if fixture.get("fixture_state") in INACTIVE_STATES:
                raise ValueError("Fixture is postponed or canceled")
            problem = window_error(utc_datetime(fixture["tipoff_utc"]), recorded_at)
            if problem:
                raise ValueError(problem)
            row = {
                **{key: fixture[key] for key in FIXTURE_KEYS}, "fixture_key": fixture_key(fixture), "market": market,
                "line": value, "source": MANUAL_SOURCE, "revision": previous["revision"] + 1 if previous else 1,
                "recorded_at_utc": stamp, "reason": "changed" if known else "new",
            }
            row["closing_id"] = fingerprint(row)
            rows.append(row)
            report.recorded += 1
        except (ValueError, KeyError, TypeError) as error:
            message = str(error) if isinstance(error, ValueError) else "Invalid fixture or closing-line fields"
            report.issues.append({"fixture_id": identifier, "row": entry.get("row"),
                                  "message": f"{issue_label(market)}: {message}"})
    return rows, report


def issue_label(market: object) -> str:
    """The prefix of a closing-line issue, such as "Closing Q1 total line"."""
    name = {"total": "total", "q1_total": "Q1 total", "q1_home": "Q1 home", "q1_away": "Q1 away"}.get(str(market))
    return f"{ISSUE_PREFIX} {name} line" if name else f"{ISSUE_PREFIX} line"


def import_closing_lines(ledger: Path, entries: Iterable[Mapping], *, now: datetime,
                         backup_dir: Path | None = None) -> tuple[LedgerSnapshot, ClosingImport]:
    entries = list(entries)
    return append_closing_records(ledger, lambda snapshot: plan_closing_import(snapshot, entries, recorded_at=now),
                                  now=now, backup_dir=backup_dir)


# --- Priced lines and their CLV ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Case:
    """One priced line that enters evaluation, with its closing line if one is stored."""

    fixture: dict
    market: str
    tipoff: datetime
    line: float
    recorded_at: str
    stale: bool
    sides: dict  # Method label -> (side, tier); As recorded always, the two named methods when both are stored.
    history: tuple[dict, ...] = ()  # Every revision of its closing line, oldest first.

    @property
    def closing(self) -> dict | None:
        """The newest revision."""
        return self.history[-1] if self.history else None

    @property
    def game_date(self) -> date:
        return date.fromisoformat(self.fixture["game_date"])

    def clv(self, method: str = AS_RECORDED) -> float | None:
        if self.closing is None or method not in self.sides:
            return None
        return clv_points(self.sides[method][0], self.line, self.closing["line"])

    @property
    def closed_at(self) -> datetime:
        """When a closing line was first entered."""
        return utc_datetime(self.history[0]["recorded_at_utc"])

    def clv_at(self, moment: datetime) -> float:
        """The CLV as recorded with the closing line stored at ``moment``."""
        known = [row for row in self.history if utc_datetime(row["recorded_at_utc"]) <= moment]
        return clv_points(self.sides[AS_RECORDED][0], self.line, known[-1]["line"])


def clv_points(side: str, line: float, closing: float) -> float:
    """Closing minus priced line for an OVER, priced minus closing line for an UNDER: positive beat the close."""
    if side == "OVER":
        return float(closing) - float(line)
    if side == "UNDER":
        return float(line) - float(closing)
    raise ValueError(f"Unknown side {side!r}")


def _sides(priced: Mapping, methods: Sequence[str] = (METHOD, PREVIOUS_METHOD)) -> dict:
    sides = {AS_RECORDED: (priced["side"], priced.get("tier") or "PASS")}
    if priced.get("shadow"):
        for method in methods:
            try:
                chosen = _by_method(priced, method)
            except (KeyError, ValueError):
                continue
            if chosen.get("side"):
                sides[METHOD_LABELS[method]] = (chosen["side"], chosen.get("tier") or "PASS")
    return sides


def clv_cases(snapshot: LedgerSnapshot) -> list[Case]:
    """Every priced total and Q1 line that evaluation uses and that has a side, in tipoff order."""
    from .q1_market import settle_q1
    from .v41_market import settle

    closings: dict[tuple[str, str], list[dict]] = {}
    for row in sorted(snapshot.closing_lines, key=lambda row: row["revision"]):
        closings.setdefault((row["fixture_id"], row["market"]), []).append(dict(row))
    schedule = {row["fixture_id"]: row for row in snapshot.fixtures}
    cases = []
    for item in settle(snapshot):
        if item.kind not in EVALUATED or not item.signal.get("side"):
            continue
        cases.append(_case(item.line, "total", item.line["line"], item.line["recorded_at_utc"], item.stale,
                           _sides(item.signal), closings, schedule))
    revisions = [item for item in settle_q1(snapshot) if item.kind in ("evaluated", "pending")]
    # The player cases price Q1 lines only, so their method has no rows for totals and none before the first such line.
    methods = [METHOD, PREVIOUS_METHOD]
    if any(priced and priced.get("cases_method") == CASES_METHOD for item in revisions
           for priced in (item.signal.get("markets") or {}).values()):
        methods.append(CASES_METHOD)
    for revision in revisions:
        for name, priced in (revision.signal.get("markets") or {}).items():
            if not priced or not priced.get("side"):
                continue
            cases.append(_case(revision.entry, f"q1_{name}", priced["line"], revision.entry["recorded_at_utc"],
                               revision.stale, _sides(priced, methods), closings, schedule))
    return sorted(cases, key=lambda case: (case.tipoff, case.fixture["fixture_id"], CLOSING_MARKETS.index(case.market)))


def _case(row: Mapping, market: str, line: float, recorded_at: str, stale: bool, sides: dict,
          closings: Mapping[tuple[str, str], Sequence[dict]], schedule: Mapping[str, Mapping]) -> Case:
    """``schedule`` gives the present tipoff of the game: the line keeps the one it was stored with."""
    fixture = {key: row[key] for key in FIXTURE_KEYS}
    present = schedule.get(fixture["fixture_id"])
    if present is not None and present.get("tipoff_utc") and same_meeting(row, present):
        fixture["tipoff_utc"] = present["tipoff_utc"]
    history = tuple(closings.get((fixture["fixture_id"], market), ()))
    if history and not same_meeting(history[-1], fixture):
        history = ()
    history = tuple(row for row in history if same_meeting(row, fixture))
    return Case(fixture, market, utc_datetime(fixture["tipoff_utc"]), float(line), recorded_at, bool(stale), sides,
                history)


# --- Evaluation ----------------------------------------------------------------------------------------------------


def mean_interval(values: Sequence[float], days: Sequence[date]) -> dict | None:
    """95% bootstrap interval of the mean, resampling whole calendar groups with the unit used.

    It describes the daily figures and decides nothing; ``reading_interval`` is the one that is read.

    From 8 groups of 14 days the groups are 14-day blocks; below that, whole NBA dates, as ``bias_pricing.block_se``
    does. With fewer than 20 NBA dates there is no interval. 2,000 resamples with seed 2027.
    """
    if not values:
        return None
    fortnights = [day.toordinal() // BLOCK_DAYS for day in days]
    if len(set(fortnights)) >= MIN_BLOCKS:
        keys, unit = fortnights, BLOCKS_UNIT
    elif len(set(days)) >= MIN_DATES:
        keys, unit = [day.toordinal() for day in days], DATES_UNIT
    else:
        return None
    totals: dict[int, float] = {}
    counts: dict[int, int] = {}
    for key, value in zip(keys, values, strict=True):
        totals[key] = totals.get(key, 0.0) + float(value)
        counts[key] = counts.get(key, 0) + 1
    order = sorted(totals)
    sums, sizes = np.asarray([totals[key] for key in order]), np.asarray([counts[key] for key in order])
    sampled = np.random.default_rng(BOOTSTRAP_SEED).integers(len(order), size=(BOOTSTRAP_TRIALS, len(order)))
    means = sums[sampled].sum(axis=1) / sizes[sampled].sum(axis=1)
    low, high = np.quantile(means, [0.025, 0.975]).tolist()
    return {"low": low, "high": high, "unit": unit, "groups": len(order)}


def _group_error(values: np.ndarray, keys: Sequence[int]) -> tuple[float, int]:
    """The standard error of the mean with whole groups of lines as the independent units, and the number of groups."""
    _, group = np.unique(keys, return_inverse=True)
    sums = np.bincount(group, weights=values - values.mean())  # Sum of the group minus the mean times its lines.
    groups = len(sums)
    return sqrt(groups / (groups - 1) * float(sums @ sums)) / len(values), groups


def reading_interval(values: Sequence[float], days: Sequence[date], level: float = READ_LEVEL) -> dict | None:
    """The 99% interval of a reading of the mean closing line value, for the Evaluation page and for My bets.

    Two intervals are computed, one with NBA dates as groups and one with 14-day blocks: mean plus or minus
    t(0.995, G - 1) times the standard error between the G groups. The lower low end and the higher high end count. Lines
    of one date move together, and so may neighbouring dates; the blocks see the second, and the t quantile allows for
    how few they are. None with fewer than 20 dates or 3 blocks. ``level`` is the t quantile; only the three rare rules
    of docs/RARE_SITUATIONS_PROTOCOL.md take a higher one.
    """
    from scipy.stats import t

    dates = [day.toordinal() for day in days]
    blocks = [day // BLOCK_DAYS for day in dates]
    if len(set(dates)) < MIN_DATES or len(set(blocks)) < READ_BLOCKS:
        return None
    array = np.asarray(values, dtype=float)
    mean, reach = float(array.mean()), 0.0
    for keys in (dates, blocks):
        error, groups = _group_error(array, keys)
        reach = max(reach, float(t.ppf(level, groups - 1)) * error)
    return {"low": mean - reach, "high": mean + reach}


def _metrics(cases: Sequence[Case], method: str) -> dict:
    scored = [(case.clv(method), case.game_date) for case in cases if case.clv(method) is not None]
    values = [value for value, _ in scored]
    count = len(values)
    positive = sum(value > ZERO for value in values)
    zero = sum(abs(value) <= ZERO for value in values)
    negative = count - positive - zero
    low, high = wilson_interval(positive, count)
    interval = mean_interval(values, [day for _, day in scored])
    return {
        "lines": len(cases), "with_close": count, "without_close": len(cases) - count,
        "mean_clv": sum(values) / count if count else None,
        "mean_clv_low95": interval["low"] if interval else None,
        "mean_clv_high95": interval["high"] if interval else None,
        "interval_unit": interval["unit"] if interval else None,
        "interval_groups": interval["groups"] if interval else None,
        "positive": positive, "zero": zero, "negative": negative,
        "positive_share": positive / count if count else None, "positive_low95": low, "positive_high95": high,
        "zero_share": zero / count if count else None, "negative_share": negative / count if count else None,
    }


def _in_segment(tier: str, segment: str) -> bool:
    return tier == segment or (segment == "A+B" and tier in ("A", "B"))


def _note(metrics: Mapping) -> str:
    notes = []
    if metrics["with_close"] < READ_EVERY:
        notes.append(f"Preliminary: {metrics['with_close']} lines with a closing line")
    if metrics["with_close"] and metrics["mean_clv_low95"] is None:
        notes.append(f"No interval below {MIN_DATES} NBA dates")
    return ". ".join(notes)


def reading(cases: Sequence[Case]) -> dict:
    """The pre-registered reading of the primary row, from ``cases``, the lines of that row.

    It is made at each full hundred of lines with a closing line, and the last one stays until the next.
    """
    closed = sorted((case for case in cases if case.history),
                    key=lambda case: (case.closed_at, case.tipoff, case.fixture["fixture_id"], case.market))
    count = len(closed) // READ_EVERY * READ_EVERY
    result = {"reading": TOO_EARLY, "reading_lines": count, "next_reading_lines": count + READ_EVERY}
    if not count:
        return result
    chosen = closed[:count]
    moment = chosen[-1].closed_at
    values = [case.clv_at(moment) for case in chosen]
    interval = reading_interval(values, [case.game_date for case in chosen])
    words = TOO_FEW if interval is None else EDGE if interval["low"] > 0 else NO_EDGE
    return {**result, "reading": words, "reading_at_utc": utc_text(moment),
            "reading_mean_clv": sum(values) / count, "reading_low99": interval["low"] if interval else None,
            "reading_high99": interval["high"] if interval else None}


def evaluation_rows(cases: Sequence[Case], *, as_of: datetime, start: date | None = None) -> list[dict]:
    """CLV per data status, market, method and tier. Only the primary row carries a reading.

    Rows with data status Fresh cover lines priced from fresh forecasts; lines priced from stale ones have rows of
    their own when there are any. The two named methods cover the lines that store both.
    """
    stamp = utc_text(as_of)
    fresh, stale = [case for case in cases if not case.stale], [case for case in cases if case.stale]
    output = []
    for status, members in ((FRESH_DATA, fresh), (STALE_DATA, stale)):
        if status == STALE_DATA and not members:
            continue
        methods = [method for method in METHODS
                   if method == AS_RECORDED or any(method in case.sides for case in members)]
        for market in CLOSING_MARKETS:
            for method in methods:
                if method == METHOD_LABELS[CASES_METHOD] and market == "total":
                    continue
                eligible = [case for case in members if case.market == market and method in case.sides]
                for segment in SEGMENTS:
                    chosen = [case for case in eligible if _in_segment(case.sides[method][1], segment)]
                    metrics = _metrics(chosen, method)
                    row = {"data_status": status, "market": MARKET_LABELS[market], "method": method,
                           "segment": segment, **metrics, "sample_note": _note(metrics), "as_of_utc": stamp}
                    primary = all(row[key] == value for key, value in PRIMARY.items())
                    row.update(primary="Yes" if primary else "", **(
                        reading([case for case in chosen if start is None or case.game_date >= start]) if primary
                        else {"reading": ""}))
                    output.append(row)
    return output


def line_rows(cases: Sequence[Case]) -> list[dict]:
    """One row per priced line, newest first, with its closing line and the CLV of each method."""
    rows = []
    for case in cases:
        closing = case.closing or {}
        row = {
            **{key: case.fixture[key] for key in ("fixture_id", "game_date")},
            "matchup": f"{case.fixture['away_team_id']} @ {case.fixture['home_team_id']}",
            "tipoff_pl": _poland(case.fixture["tipoff_utc"]), "market": MARKET_LABELS[case.market],
            "data_status": STALE_DATA if case.stale else FRESH_DATA, "recorded_pl": _poland(case.recorded_at),
            "line": case.line, "side": case.sides[AS_RECORDED][0], "tier": case.sides[AS_RECORDED][1],
            "closing_line": closing.get("line"), "closing_revision": closing.get("revision"),
            "closing_recorded_pl": _poland(closing.get("recorded_at_utc")), "clv": case.clv(),
        }
        for prefix, method in (("robust", METHOD), ("previous", PREVIOUS_METHOD)):
            side, tier = case.sides.get(METHOD_LABELS[method], (None, None))
            row.update({f"{prefix}_side": side, f"{prefix}_tier": tier,
                        f"{prefix}_clv": case.clv(METHOD_LABELS[method])})
        rows.append(row)
    return sorted(rows, key=lambda row: (row["tipoff_pl"], row["fixture_id"]), reverse=True)


def fixture_rows(snapshot: LedgerSnapshot, cases: Sequence[Case], *, now: datetime) -> list[dict]:
    """Fixtures with a priced line whose closing-line window has not ended: upcoming games and the last 7 days."""
    states = {row["fixture_id"]: row.get("fixture_state") for row in snapshot.fixtures}
    stored = latest_closing(snapshot.closing_lines)
    by_fixture: dict[str, list[Case]] = {}
    for case in cases:
        if case.tipoff + WINDOW >= now and states.get(case.fixture["fixture_id"]) not in INACTIVE_STATES:
            by_fixture.setdefault(case.fixture["fixture_id"], []).append(case)
    output = []
    for priced in by_fixture.values():
        fixture = priced[0].fixture
        row = {**{key: fixture[key] for key in ("fixture_id", "game_date", "away_team_id", "home_team_id",
                                                 "tipoff_utc")},
               "tipoff_pl": _poland(fixture["tipoff_utc"]), "fixture_state": states.get(fixture["fixture_id"]),
               "open_until_utc": utc_text(priced[0].tipoff + WINDOW),
               "open_until_pl": _poland(utc_text(priced[0].tipoff + WINDOW))}
        for case in priced:
            row.update({f"{case.market}_line": case.line, f"{case.market}_side": case.sides[AS_RECORDED][0]})
        held = []
        for market in CLOSING_MARKETS:
            closing = stored.get((fixture["fixture_id"], market))
            if closing is not None and same_meeting(closing, fixture):
                row[f"closing_{market}"] = closing["line"]
                held.append(f"{MARKET_LABELS[market]} {closing['line']:g} (r{closing['revision']})")
        row["status"] = ("Closing lines stored: " + ", ".join(held)) if held else "No closing line stored"
        output.append(row)
    return sorted(output, key=lambda row: (row["tipoff_utc"], row["fixture_id"]))


def write_clv_views(output: Path, snapshot: LedgerSnapshot, *, now: datetime, start: date | None = None) -> dict:
    """Write the closing-line listing, the CLV of each priced line and the CLV evaluation; return the counts.

    ``start`` is the first NBA date whose lines enter the reading (docs/METHODOLOGY.md). None reads every line.
    """
    cases = clv_cases(snapshot)
    write_csv(output / FIXTURES_FILE, FIXTURE_COLUMNS, fixture_rows(snapshot, cases, now=now))
    write_csv(output / LINES_FILE, LINE_COLUMNS, line_rows(cases))
    write_csv(output / EVALUATION_FILE, EVALUATION_COLUMNS, evaluation_rows(cases, as_of=now, start=start))
    return {"closing_lines_stored": len(snapshot.closing_lines),
            "clv_lines_scored": sum(case.clv() is not None for case in cases)}
