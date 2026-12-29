"""Closing lines: the append-only journal table (schema 5), the closing-line import and closing line value (CLV)."""

import math
import sqlite3
import statistics
from contextlib import closing
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest

from nba_win_estimator import closing_lines as cl
from nba_win_estimator.bias_pricing import METHOD, PREVIOUS_METHOD
from nba_win_estimator.current_data import GameObservation, utc_datetime
from nba_win_estimator.features import Fixture
from nba_win_estimator.forecast_ledger import (
    SCHEMA_VERSION,
    LedgerSnapshot,
    append_closing_records,
    fingerprint,
    fixture_key,
    migrate_ledger,
    read_snapshot,
    settle_results,
    utc_text,
)
from nba_win_estimator.freshness import STALE
from nba_win_estimator.v41_market import MarketSettings, plan_import, wilson_interval

DAY = date(2026, 12, 1)
TIP = datetime(2026, 12, 2, 1, tzinfo=UTC)
ISSUE = TIP - timedelta(hours=5)
FIXTURE = Fixture("bdl:700", 2027, DAY, "BOS", "PHI")
KEYS = {"fixture_id": FIXTURE.game_id, "game_date": DAY.isoformat(), "home_team_id": "BOS", "away_team_id": "PHI",
        "tipoff_utc": utc_text(TIP)}


def _observation(seen=ISSUE):
    return GameObservation(FIXTURE, "scheduled", TIP, seen, "a" * 64, None, None)


def _journal(ledger):
    settle_results(ledger, observations=[_observation()], now=ISSUE)


def _closing_row(market="total", line=221.5, revision=1, moment=TIP + timedelta(minutes=5)):
    row = {**KEYS, "fixture_key": fixture_key(KEYS), "market": market, "line": line, "source": "manual",
           "revision": revision, "recorded_at_utc": utc_text(moment), "reason": "new" if revision == 1 else "changed"}
    return {**row, "closing_id": fingerprint(row)}


def _v4(ledger):
    """The version-4 schema exactly as v4.6 wrote it: every table but the closing lines."""
    _journal(ledger)
    with closing(sqlite3.connect(ledger)) as conn, conn:
        for action in ("update", "delete"):
            conn.execute(f"DROP TRIGGER closing_lines_no_{action}")
        conn.execute("DROP TABLE closing_lines")
        conn.execute("PRAGMA user_version = 4")


# --- Journal table -------------------------------------------------------------------------------------------------


def test_v46_journal_reads_unchanged_and_gains_only_the_closing_table_with_a_pre_clv_backup(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    _v4(ledger)
    before = ledger.read_bytes()
    snapshot = read_snapshot(ledger, now=ISSUE + timedelta(minutes=1))
    assert snapshot.fixtures and snapshot.closing_lines == []
    assert ledger.read_bytes() == before  # Reading never migrates.

    backup = migrate_ledger(ledger, backup_dir=tmp_path / "protected")
    assert backup is not None and "_pre_clv_" in backup.name
    with closing(sqlite3.connect(backup)) as old, closing(sqlite3.connect(ledger)) as new:
        assert old.execute("PRAGMA user_version").fetchone() == (4,)
        assert new.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,) == (5,)
        old_tables = {name for (name,) in old.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        new_tables = {name for (name,) in new.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert new_tables - old_tables == {"closing_lines"}
        for table in sorted(old_tables - {"sqlite_sequence"}):
            query = f"SELECT COUNT(*) FROM {table}"
            assert old.execute(query).fetchone() == new.execute(query).fetchone()
    assert migrate_ledger(ledger, backup_dir=tmp_path / "protected") is None


def test_closing_lines_are_append_only_revisions_recorded_from_tipoff(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    _journal(ledger)
    first, moment = _closing_row(), TIP + timedelta(minutes=5)
    snapshot, outcome = append_closing_records(ledger, lambda _: ([first], "done"), now=moment)
    assert outcome == "done" and snapshot.closing_lines == [first]

    later = TIP + timedelta(hours=10)
    second = _closing_row(line=222.0, revision=2, moment=later)
    snapshot, _ = append_closing_records(ledger, lambda _: ([second], None), now=later)
    assert [row["revision"] for row in snapshot.closing_lines] == [1, 2]
    assert read_snapshot(ledger, now=moment).closing_lines == [first]  # A view as of a time sees only that time.

    with pytest.raises(ValueError, match="does not follow the stored history"):
        append_closing_records(ledger, lambda _: ([_closing_row(revision=2, moment=later)], None), now=later)
    early = TIP - timedelta(minutes=1)
    with pytest.raises(ValueError, match="at or after tipoff"):
        append_closing_records(ledger, lambda _: ([_closing_row(market="q1_total", moment=early)], None), now=early)
    tampered = {**_closing_row(market="q1_home", line=27.5), "line": 28.5}
    with pytest.raises(ValueError, match="does not match its content"):
        append_closing_records(ledger, lambda _: ([tampered], None), now=moment)

    with closing(sqlite3.connect(ledger)) as conn:
        for statement in ("DELETE FROM closing_lines", "UPDATE closing_lines SET payload = payload"):
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                conn.execute(statement)
            conn.rollback()


# --- Typed closing lines and their import --------------------------------------------------------------------------


def _entry(market="total", line=221.5, **changes):
    return {"fixture_id": FIXTURE.game_id, "game_date": DAY.isoformat(), "away_team_id": "PHI",
            "home_team_id": "BOS", "market": market, "line": line, "row": 1, **changes}


def test_closing_values_use_the_priced_line_validators_of_each_market():
    assert cl.closing_value(221.5, "total") == 221.5 and cl.closing_value(54.5, "q1_total") == 54.5
    assert cl.closing_value(27, "q1_home") == 27.0
    for value, market, message in ((221.3, "total", "multiple of 0.5"), (90.5, "total", "between 100 and 350"),
                                   (95.5, "q1_total", "between 30 and 90"), (55.5, "q1_away", "between 10 and 50"),
                                   (None, "q1_home", "Enter the Q1 home closing line"),
                                   (221.5, "spread", "Unknown closing-line market")):
        with pytest.raises(ValueError, match=message):
            cl.closing_value(value, market)


def test_a_closing_line_is_taken_from_tipoff_for_seven_days_and_corrections_add_revisions(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    _journal(ledger)
    for moment, message in ((TIP - timedelta(minutes=1), "from tipoff"),
                            (TIP + timedelta(days=7, seconds=1), "up to 7 days after tipoff")):
        snapshot, report = cl.import_closing_lines(ledger, [_entry()], now=moment)
        assert report.recorded == 0 and snapshot.closing_lines == []
        assert report.issues[0]["message"].startswith("Closing total line: ") and message in report.issues[0]["message"]

    at_tip = TIP
    snapshot, report = cl.import_closing_lines(ledger, [_entry(), _entry("q1_total", 54.5), _entry("q1_home", None)],
                                               now=at_tip)
    assert report.recorded == 2 and not report.issues
    stored = {row["market"]: row for row in snapshot.closing_lines}
    assert stored["total"]["source"] == "manual" and stored["total"]["recorded_at_utc"] == utc_text(at_tip)
    assert stored["total"]["revision"] == 1 and stored["total"]["reason"] == "new"

    later = TIP + timedelta(days=6)
    snapshot, report = cl.import_closing_lines(ledger, [_entry(), _entry("q1_total", 55.0)], now=later)
    assert report.recorded == 1 and report.unchanged == 1
    latest = cl.latest_closing(snapshot.closing_lines)
    assert latest[(FIXTURE.game_id, "q1_total")]["revision"] == 2 and latest[(FIXTURE.game_id, "q1_total")]["line"] == 55
    assert latest[(FIXTURE.game_id, "q1_total")]["reason"] == "changed"

    _, report = cl.import_closing_lines(ledger, [_entry(line=221.3), _entry("q1_total", home_team_id="NYK"),
                                                 _entry("q1_home", fixture_id="bdl:missing"), _entry("q1_away"),
                                                 _entry("q1_away", 26.5)], now=later)
    messages = [issue["message"] for issue in report.issues]
    assert "Closing total line: A market total line must be a positive multiple of 0.5" in messages
    assert any("differ from the verified schedule" in message for message in messages)
    assert any("not in the schedule" in message for message in messages)
    assert messages.count("Closing Q1 away line: Several closing lines refer to this fixture and market") == 2


def test_a_priced_line_typed_after_tipoff_is_still_stored_late_and_left_out_of_clv(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    _journal(ledger)
    snapshot = read_snapshot(ledger, now=TIP + timedelta(minutes=5))
    lines, signals, report = plan_import(snapshot, [{**_entry(), "line": 220.5}], MarketSettings(),
                                         recorded_at=TIP + timedelta(minutes=5), load=lambda version: None)
    assert report.recorded == 1 and lines[0]["late"] is True
    assert signals[0]["tier"] == "PASS" and signals[0]["tier_reason"] == "Recorded at or after tipoff"
    late = LedgerSnapshot([], [], snapshot.fixtures, [], lines, signals)
    assert cl.clv_cases(late) == []
    # That line has no price. A priced one typed late, for a total or for Q1, stays out just the same.
    fixture = _fixture(1, DAY)
    tip = datetime.fromisoformat(fixture["tipoff_utc"])
    priced = {"total": {"status": "Priced", "line": 54.5, "side": "OVER", "tier": "A", "method": METHOD}}
    closings = [_close(fixture, "total", 222.5), _close(fixture, "q1_total", 55.5)]
    for moment, count in ((tip - timedelta(minutes=1), 2), (tip + timedelta(minutes=1), 0)):
        typed = _snapshot([(fixture, 220.5, "OVER", "A", {})], closings, [(fixture, priced)])
        for row in (*typed.market_lines, *typed.q1_inputs):
            row.update(recorded_at_utc=utc_text(moment), late=moment >= tip)
        assert len(cl.clv_cases(typed)) == count


# --- CLV ---------------------------------------------------------------------------------------------------------


def _fixture(number: int, day: date) -> dict:
    tip = datetime.combine(day + timedelta(days=1), datetime.min.time(), UTC) + timedelta(minutes=30)
    return {"fixture_id": f"F{number}", "game_date": day.isoformat(), "home_team_id": "BOS", "away_team_id": "PHI",
            "tipoff_utc": utc_text(tip), "fixture_state": "scheduled"}


def _market(fixture, line, side, tier, *, shadow=None, status="Priced", revision=1):
    row = {**{key: fixture[key] for key in KEYS}, "revision": revision, "late": False, "line": line,
           "odds_over": 1.85, "odds_under": 1.85,
           "recorded_at_utc": utc_text(utc_datetime(fixture["tipoff_utc"]) - timedelta(hours=3))}
    row["line_id"] = fingerprint(row)
    signal = {"line_id": row["line_id"], "status": status, "side": side, "tier": tier, "method": METHOD,
              "shadow": {"method": PREVIOUS_METHOD, "side": shadow[0], "tier": shadow[1]} if shadow else None}
    return row, signal


def _close(fixture, market, line, revision=1):
    row = {**{key: fixture[key] for key in KEYS}, "market": market, "line": line, "revision": revision,
           "source": "manual", "recorded_at_utc": fixture["tipoff_utc"]}
    return {**row, "closing_id": fingerprint(row)}


def _snapshot(markets, closings=(), q1=(), results=()):
    fixtures = {row["fixture_id"]: row for row in [*(item[0] for item in markets), *(item[0] for item in q1)]}
    lines, signals = [], []
    for fixture, line, side, tier, options in markets:
        row, signal = _market(fixture, line, side, tier, **options)
        lines.append(row)
        signals.append(signal)
    inputs, q1_signals = [], []
    for fixture, priced in q1:
        entry = {**{key: fixture[key] for key in KEYS}, "revision": 1, "late": False,
                 "recorded_at_utc": utc_text(utc_datetime(fixture["tipoff_utc"]) - timedelta(hours=3))}
        entry["input_id"] = fingerprint(entry)
        inputs.append(entry)
        q1_signals.append({"input_id": entry["input_id"], "status": "Priced", "markets": priced})
    return LedgerSnapshot([], list(results), list(fixtures.values()), [], lines, signals, q1_inputs=inputs,
                          q1_signals=q1_signals, closing_lines=list(closings))


def test_clv_is_closing_minus_line_for_over_and_line_minus_closing_for_under():
    assert cl.clv_points("OVER", 220.5, 222.5) == 2.0 and cl.clv_points("UNDER", 220.5, 222.5) == -2.0
    assert cl.clv_points("UNDER", 220.5, 218.0) == 2.5 and cl.clv_points("OVER", 54.5, 54.5) == 0.0
    with pytest.raises(ValueError):
        cl.clv_points(None, 220.5, 222.5)


def test_cases_score_lines_with_a_closing_line_and_count_the_others():
    over, under, zero, open_line, pushed = (_fixture(n, DAY) for n in range(1, 6))
    final = {**{key: pushed[key] for key in KEYS}, "home_score": 110, "away_score": 110}
    snapshot = _snapshot(
        [(over, 220.5, "OVER", "A", {}), (under, 220.5, "UNDER", "B", {}), (zero, 215.5, "OVER", "PASS", {}),
         (open_line, 230.5, "UNDER", "A", {}), (pushed, 220.0, "OVER", "A", {})],
        [_close(over, "total", 222.5), _close(under, "total", 219.0), _close(under, "total", 222.5, revision=2),
         _close(zero, "total", 215.5), _close(pushed, "total", 221.0)],
        results=[final])
    cases = {case.fixture["fixture_id"]: case for case in cl.clv_cases(snapshot)}
    assert cases["F1"].clv() == 2.0
    assert cases["F2"].clv() == -2.0  # The latest revision counts.
    assert cases["F3"].clv() == 0.0 and cases["F4"].clv() is None
    assert cases["F5"].clv() == 1.0  # The game pushed on the line; CLV does not depend on the result.

    rows = cl.evaluation_rows(list(cases.values()), as_of=TIP)
    every = {(row["market"], row["method"], row["segment"]): row for row in rows if row["data_status"] == "Fresh"}
    a = every[("Total", "As recorded", "A")]
    assert (a["lines"], a["with_close"], a["without_close"]) == (3, 2, 1)
    assert a["mean_clv"] == 1.5 and a["positive"] == 2 and a["positive_share"] == 1.0
    both = every[("Total", "As recorded", "A+B")]
    assert (both["lines"], both["with_close"], both["positive"], both["negative"]) == (4, 3, 2, 1)
    passed = every[("Total", "As recorded", "PASS")]
    assert passed["zero"] == 1 and passed["zero_share"] == 1.0 and passed["positive_share"] == 0.0
    assert (passed["positive_low95"], passed["positive_high95"]) == wilson_interval(0, 1)
    assert every[("Q1 total", "As recorded", "A")]["lines"] == 0


def test_methods_tiers_markets_and_stale_lines_are_kept_apart():
    first, second, third = (_fixture(n, DAY) for n in range(1, 4))
    snapshot = _snapshot(
        [(first, 220.5, "OVER", "A", {"shadow": ("UNDER", "B")}),
         (second, 210.5, "UNDER", "PASS", {"status": STALE})],
        [_close(first, "total", 223.5), _close(second, "total", 208.5), _close(third, "q1_total", 56.5),
         _close(third, "q1_home", 29.0)],
        q1=[(third, {"total": {"line": 55.5, "side": "OVER", "tier": "B", "method": METHOD,
                               "shadow": {"method": PREVIOUS_METHOD, "side": "OVER", "tier": "PASS"}},
                     "home": {"line": 28.5, "side": "UNDER", "tier": "PASS"}, "away": None})])
    cases = cl.clv_cases(snapshot)
    assert [(case.fixture["fixture_id"], case.market, case.stale) for case in cases] == [
        ("F1", "total", False), ("F2", "total", True), ("F3", "q1_total", False), ("F3", "q1_home", False)]
    first_case = cases[0]
    assert first_case.clv("As recorded") == first_case.clv("Robust bias v1") == 3.0
    assert first_case.clv("Calibration median") == -3.0
    rows = {(row["data_status"], row["market"], row["method"], row["segment"]): row
            for row in cl.evaluation_rows(cases, as_of=TIP)}
    assert rows[("Fresh", "Total", "Calibration median", "B")]["mean_clv"] == -3.0
    assert rows[("Fresh", "Total", "Calibration median", "A")]["lines"] == 0
    assert rows[("Stale", "Total", "As recorded", "PASS")]["mean_clv"] == 2.0
    assert rows[("Fresh", "Total", "As recorded", "PASS")]["lines"] == 0  # Stale lines stay out of Fresh rows.
    assert ("Stale", "Total", "Robust bias v1", "A") not in rows
    assert rows[("Fresh", "Q1 total", "As recorded", "B")]["mean_clv"] == 1.0
    assert rows[("Fresh", "Q1 total", "Calibration median", "PASS")]["mean_clv"] == 1.0
    assert rows[("Fresh", "Q1 home", "As recorded", "PASS")]["mean_clv"] == -0.5
    lines = cl.line_rows(cases)
    assert {row["market"] for row in lines} == {"Total", "Q1 total", "Q1 home"}
    assert next(row for row in lines if row["fixture_id"] == "F1")["previous_clv"] == -3.0


def _cases(values, days, *, tier="A", market="total"):
    """Lines of 220.5 priced OVER; each closing line is entered at its tipoff."""
    output = []
    for index, (value, day) in enumerate(zip(values, days, strict=True)):
        fixture = _fixture(index, day)
        output.append(cl.Case(fixture, market, utc_datetime(fixture["tipoff_utc"]), 220.5, fixture["tipoff_utc"],
                              False, {"As recorded": ("OVER", tier)}, (_revision(fixture, value),)))
    return output


def _revision(fixture, value, revision=1, *, after=timedelta(0)):
    return {"line": 220.5 + value, "revision": revision,
            "recorded_at_utc": utc_text(utc_datetime(fixture["tipoff_utc"]) + after)}


def _primary(rows):
    return next(row for row in rows if row["primary"] == "Yes")


def test_the_interval_resamples_blocks_or_nba_dates_and_needs_twenty_dates():
    start = date(2026, 10, 21)
    assert cl.mean_interval([1.0] * 19, [start + timedelta(days=day) for day in range(19)]) is None
    dates = cl.mean_interval([1.0, 2.0] * 10, [start + timedelta(days=day) for day in range(20)])
    assert dates["unit"] == "NBA dates" and dates["groups"] == 20 and dates["low"] <= 1.5 <= dates["high"]
    blocks = cl.mean_interval([1.0] * 120, [start + timedelta(days=day) for day in range(120)])
    assert blocks["unit"] == "14-day blocks" and blocks["groups"] >= 8 and blocks["low"] == blocks["high"] == 1.0


def _by_hand(values, keys, quantile):
    """One of the two intervals of a reading, step by step: the ends of mean ± quantile × standard error between groups."""
    mean, groups = sum(values) / len(values), {}
    for key, value in zip(keys, values, strict=True):
        groups.setdefault(key, []).append(value)
    count = len(groups)
    squares = sum((sum(members) - mean * len(members)) ** 2 for members in groups.values())
    reach = quantile * math.sqrt(count / (count - 1) * squares) / len(values)
    return mean - reach, mean + reach


def _season(random, dates, *, fortnight=0.0):
    """Lines of unequal nights; ``fortnight`` is the spread that all lines of a 14-day block share."""
    values, days = [], []
    for index in range(dates):
        day = date(2026, 10, 21) + timedelta(days=index)
        shared = fortnight * math.sin(1.7 * (day.toordinal() // 14))
        for _ in range(int(random.integers(1, 9))):
            values.append(round(2 * (0.4 + shared + random.normal(0, 2))) / 2)
            days.append(day)
    return values, days


# t(0.995) from a printed table, by the number of groups.
T_995 = {3: 9.9248, 4: 5.8409, 5: 4.6041, 6: 4.0321, 20: 2.8609, 30: 2.7564, 41: 2.7045, 61: 2.6603}


@pytest.mark.parametrize(("dates", "fortnight"), [(30, 0.0), (41, 0.0), (61, 0.0), (41, 3.0), (61, 3.0)])
def test_a_reading_takes_the_wider_of_the_intervals_by_dates_and_by_blocks(dates, fortnight):
    wider_blocks = set()
    for seed in range(20):
        values, days = _season(np.random.default_rng(seed), dates, fortnight=fortnight)
        blocks = [day.toordinal() // 14 for day in days]
        by_date = _by_hand(values, days, T_995[dates])
        by_block = _by_hand(values, blocks, T_995[len(set(blocks))])
        found = cl.reading_interval(values, days)
        assert found["low"] == pytest.approx(min(by_date[0], by_block[0]), abs=1e-3)
        assert found["high"] == pytest.approx(max(by_date[1], by_block[1]), abs=1e-3)
        for low, high in (by_date, by_block):  # Never narrower than either of the two.
            assert found["low"] <= low + 1e-3 and found["high"] >= high - 1e-3
        wider_blocks.add(by_block[0] < by_date[0])
    assert True in wider_blocks and (fortnight > 0 or False in wider_blocks)


def test_equal_groups_give_the_textbook_interval_of_their_means():
    start = date.fromordinal(date(2026, 10, 21).toordinal() // 14 * 14)  # The first day of a block.
    random, days, values = np.random.default_rng(4), [], []
    for index in range(56):  # Four full blocks, three lines every day.
        days += [start + timedelta(days=index)] * 3
        values += random.normal(0.3 + index // 14, 1.0, 3).tolist()
    means = [statistics.mean(values[first:first + 42]) for first in range(0, 168, 42)]
    reach = T_995[4] * statistics.stdev(means) / math.sqrt(4)
    found = cl.reading_interval(values, days)
    assert (found["low"], found["high"]) == pytest.approx(
        (statistics.mean(means) - reach, statistics.mean(means) + reach), abs=1e-3)


def test_a_reading_needs_twenty_dates_and_three_blocks():
    start = date.fromordinal(date(2026, 10, 21).toordinal() // 14 * 14)

    def found(offsets):
        return cl.reading_interval([1.0 + index % 2 for index, _ in enumerate(offsets)],
                                   [start + timedelta(days=day) for day in offsets])

    assert found([]) is None
    assert found([*range(18), 28] * 6) is None  # Three blocks, but 19 dates.
    assert found([*range(20)] * 5) is None and found([*range(28)] * 4) is None  # Enough dates in two blocks.
    assert found([*range(19), 28] * 5) is not None  # 20 dates and three blocks.


def test_a_hundred_lines_on_too_few_dates_say_so_and_give_no_edge():
    start = date.fromordinal(date(2026, 10, 21).toordinal() // 14 * 14)
    days = [start + timedelta(days=index // 5) for index in range(100)]  # 20 dates in two blocks.
    row = _primary(cl.evaluation_rows(_cases([1.0, 2.0] * 50, days), as_of=TIP))
    assert row["reading"] == "Too few dates" and row["reading_lines"] == 100 and row["next_reading_lines"] == 200
    assert row["reading_mean_clv"] == 1.5 and row["reading_low99"] is None and row["reading_high99"] is None


def test_only_the_primary_row_reads_and_it_needs_one_hundred_lines():
    start = date(2026, 10, 21)
    days = [start + timedelta(days=index // 3) for index in range(99)]
    early = cl.evaluation_rows(_cases([1.0] * 99, days), as_of=TIP)
    assert _primary(early)["reading"] == "Too early"
    assert (_primary(early)["market"], _primary(early)["method"], _primary(early)["segment"]) == (
        "Total", "As recorded", "A+B")
    assert "Preliminary: 99 lines" in _primary(early)["sample_note"]
    assert [row for row in early if row["reading"] and row["primary"] != "Yes"] == []

    days = [start + timedelta(days=index // 4) for index in range(120)]  # 30 NBA dates, under 8 blocks.
    edge = _primary(cl.evaluation_rows(_cases([1.0, 2.0, 0.0, 1.5] * 30, days), as_of=TIP))
    assert edge["reading"] == "Edge indicated" and edge["interval_unit"] == "NBA dates" and edge["reading_low99"] > 0
    flat = _primary(cl.evaluation_rows(_cases([1.0, -1.0, 0.5, -0.5, 0.25] * 24, days), as_of=TIP))
    assert flat["reading"] == "No edge indicated" and flat["reading_low99"] < 0 < flat["reading_high99"]
    few = _primary(cl.evaluation_rows(_cases([1.0] * 120, [start] * 120), as_of=TIP))
    assert few["reading"] == "Too few dates" and few["mean_clv_low95"] is None
    assert "No interval below 20 NBA dates" in few["sample_note"]
    q1 = cl.evaluation_rows(_cases([1.0, 2.0, 0.0, 1.5] * 30, days, market="q1_total"), as_of=TIP)
    assert next(row for row in q1 if row["market"] == "Q1 total" and row["segment"] == "A+B")["reading"] == ""


def _days(count, per_day=4):
    return [date(2026, 10, 21) + timedelta(days=index // per_day) for index in range(count)]


def test_the_reading_is_made_at_each_hundred_lines_and_stays_in_between():
    values = [1.0, 2.0, 0.0, 1.5] * 25 + [-3.0] * 100
    names = ("reading", "reading_lines", "next_reading_lines", "reading_at_utc", "reading_mean_clv", "reading_low99")
    states = {count: {name: _primary(cl.evaluation_rows(_cases(values[:count], _days(count)), as_of=TIP)).get(name)
                      for name in names} for count in (99, 100, 101, 199, 200)}
    assert (states[99]["reading"], states[99]["reading_lines"], states[99]["next_reading_lines"]) == ("Too early", 0, 100)
    assert states[99]["reading_at_utc"] is None
    assert states[100]["reading"] == "Edge indicated" and states[100]["reading_mean_clv"] == 1.125
    assert states[100] == states[101] == states[199]  # 99 lines that lost to the close do not change it yet.
    assert states[199]["next_reading_lines"] == 200
    assert (states[200]["reading"], states[200]["reading_lines"]) == ("No edge indicated", 200)
    assert states[200]["reading_mean_clv"] == pytest.approx((1.125 - 3) / 2)
    today = _primary(cl.evaluation_rows(_cases(values[:199], _days(199)), as_of=TIP))
    assert today["with_close"] == 199 and today["mean_clv"] < 0  # The daily figures go on.


def test_the_reading_uses_the_two_sided_99_percent_interval():
    # A mean about 2.2 standard errors above zero: the 95% interval clears zero, the 99% interval does not.
    random = np.random.default_rng(3)
    noise = random.normal(size=100)
    values = (noise - noise.mean()) / noise.std() + 0.22
    row = _primary(cl.evaluation_rows(_cases(values.tolist(), _days(100, 2)), as_of=TIP))
    assert row["mean_clv_low95"] > 0 > row["reading_low99"] and row["reading"] == "No edge indicated"
    expected = cl.reading_interval(values.tolist(), _days(100, 2))
    assert (row["reading_low99"], row["reading_high99"]) == pytest.approx((expected["low"], expected["high"]))


def test_the_reading_takes_the_lines_in_the_order_their_closing_lines_were_entered():
    cases = _cases([1.0] * 101, _days(101))
    late = replace(cases[0], history=(_revision(cases[0].fixture, -200.0, after=timedelta(days=60)),))
    row = _primary(cl.evaluation_rows([late, *cases[1:]], as_of=TIP))
    assert row["reading_mean_clv"] == 1.0 and row["mean_clv"] < 0  # The late one waits for the next reading.
    assert row["reading_at_utc"] == cases[100].history[0]["recorded_at_utc"]


def test_a_closing_line_corrected_after_a_reading_enters_at_the_next_one():
    def row(count, after):
        cases = _cases([1.0] * count, _days(count))
        first = cases[0]
        cases[0] = replace(first, history=(*first.history, _revision(first.fixture, 51.0, 2, after=after)))
        return _primary(cl.evaluation_rows(cases, as_of=TIP))

    assert row(100, timedelta(days=60))["reading_mean_clv"] == 1.0  # Corrected after the reading.
    assert row(100, timedelta(days=60))["mean_clv"] == 1.5
    assert row(100, timedelta(days=3))["reading_mean_clv"] == 1.5  # Corrected before it.
    assert row(200, timedelta(days=30))["reading_mean_clv"] == 1.25


def test_the_history_of_a_closing_line_holds_its_revisions_in_order_and_only_of_this_meeting():
    game = _fixture(1, DAY)
    other = {**game, "game_date": (DAY - timedelta(days=5)).isoformat()}
    snapshot = _snapshot([(game, 220.5, "OVER", "A", {})], [
        _close(game, "total", 223.5, revision=3), _close(other, "total", 210.5), _close(game, "total", 222.5, revision=2)])
    case, = cl.clv_cases(snapshot)
    assert [row["line"] for row in case.history] == [222.5, 223.5] and case.closing["line"] == 223.5


def test_the_closing_listing_keeps_priced_games_until_seven_days_after_tipoff():
    old, recent, upcoming = _fixture(1, DAY - timedelta(days=9)), _fixture(2, DAY - timedelta(days=3)), _fixture(3, DAY)
    snapshot = _snapshot([(old, 220.5, "OVER", "A", {}), (recent, 221.5, "UNDER", "PASS", {}),
                          (upcoming, 222.5, "OVER", "B", {})], [_close(recent, "total", 220.0)])
    rows = cl.fixture_rows(snapshot, cl.clv_cases(snapshot), now=datetime.combine(DAY, datetime.min.time(), UTC))
    assert [row["fixture_id"] for row in rows] == ["F2", "F3"]
    assert rows[0]["closing_total"] == 220.0 and rows[0]["total_side"] == "UNDER" and "Total 220 (r1)" in rows[0]["status"]
    assert rows[1]["status"] == "No closing line stored" and rows[1]["open_until_utc"]
