"""Lines, flags and closing lines of a game whose tipoff or date changes.

A closing line belongs to the game by date and teams. A new tipoff on the same date keeps it; a new date starts again.
"""

import csv
from dataclasses import replace
from datetime import timedelta

import pytest
import test_q1_market as q1_case
import test_v41_market as market_case
from q1_synthetic import ISSUE as Q1_ISSUE
from q1_synthetic import MAIN, base_row, entry, observation
from test_v41_market import DAY, FIXTURE, ISSUE, TIP

from nba_win_estimator import closing_lines, v41_market
from nba_win_estimator.closing_lines import clv_cases, import_closing_lines
from nba_win_estimator.forecast_ledger import read_snapshot, settle_results, utc_text
from nba_win_estimator.q1_live import Q1Context, base_rows, issue_q1
from nba_win_estimator.q1_market import settle_q1
from nba_win_estimator.v41_market import evaluation_rows, fixture_rows, settle

pytestmark = pytest.mark.usefixtures("certain_bias")
MINUTE = timedelta(minutes=1)
NEW_DAY = DAY + timedelta(days=6)
NEW_TIP = TIP + timedelta(days=6)


def _seen(ledger, moment, *, tip=TIP, day=DAY, state="scheduled", scores=(None, None)):
    """The provider's list, read at ``moment``."""
    game = market_case._observation(seen=moment, tip=tip, fixture=replace(FIXTURE, game_date=day), state=state,
                                    scores=scores)
    return settle_results(ledger, observations=[game], now=moment)


def _close(ledger, line, moment, *, day=DAY, market="total"):
    row = {"fixture_id": FIXTURE.game_id, "game_date": day.isoformat(), "away_team_id": "PHI", "home_team_id": "BOS",
           "market": market, "line": line, "row": 1}
    return import_closing_lines(ledger, [row], now=moment)


def _kinds(ledger, moment):
    return {item.line["revision"]: item.kind for item in settle(read_snapshot(ledger, now=moment))}


# --- N4: the seven days are for typing a closing line, not for a stored one ---------------------------------------------


def test_a_stored_closing_line_is_no_issue_after_the_seven_days(tmp_path):
    ledger = market_case._journal(tmp_path)
    assert _close(ledger, 221.5, TIP + 60 * MINUTE)[1].recorded == 1
    for moment in (TIP + timedelta(days=7, hours=1), TIP + timedelta(days=30)):
        _, report = _close(ledger, 221.5, moment)
        assert (report.recorded, report.unchanged, report.issues) == (0, 1, [])
    _, report = _close(ledger, 222.5, TIP + timedelta(days=8))  # A new value comes too late, and that is an issue.
    assert "up to 7 days after tipoff" in report.issues[0]["message"] and not report.recorded


@pytest.mark.parametrize("state", ["postponed", "unknown"])
def test_a_stored_closing_line_is_no_issue_when_the_game_is_listed_otherwise_later(tmp_path, state):
    ledger = market_case._journal(tmp_path)
    _close(ledger, 221.5, TIP + 60 * MINUTE)
    _seen(ledger, TIP + timedelta(days=1), state=state)
    assert _close(ledger, 221.5, TIP + timedelta(days=2))[1].issues == []


# --- N13: a new tipoff on the same date ---------------------------------------------------------------------------------


@pytest.mark.parametrize("shift", [30, -25])
@pytest.mark.parametrize("typed", ["before the change is read", "after it"])
def test_a_moved_tipoff_does_not_lose_the_closing_line(tmp_path, shift, typed):
    ledger = market_case._journal(tmp_path)
    market_case._import(ledger, [market_case._entry(218.5)], ISSUE + 10 * MINUTE)
    tip, read = TIP + shift * MINUTE, TIP + 120 * MINUTE
    if typed.startswith("before"):
        assert _close(ledger, 221.5, TIP + 60 * MINUTE)[1].recorded == 1
        _seen(ledger, read, tip=tip, state="in_progress")
    else:
        _seen(ledger, read, tip=tip, state="in_progress")
        assert _close(ledger, 221.5, read + MINUTE)[1].recorded == 1
    snapshot, report = _close(ledger, 221.5, read + 2 * MINUTE)
    assert (report.recorded, report.unchanged, report.issues) == (0, 1, [])
    case, = clv_cases(snapshot)
    assert case.clv() == 3.0 and case.tipoff == tip
    listed, = closing_lines.fixture_rows(snapshot, [case], now=read)
    assert listed["closing_total"] == 221.5 and listed["open_until_utc"] == utc_text(tip + timedelta(days=7))
    final = _seen(ledger, TIP + timedelta(hours=4), tip=tip, state="final", scores=(115, 110)).snapshot
    case, = clv_cases(final)
    assert case.clv() == 3.0 and [item.kind for item in settle(final)] == ["graded"]


def test_a_line_is_late_by_the_real_tipoff(tmp_path):
    ledger = market_case._journal(tmp_path)
    market_case._import(ledger, [market_case._entry(218.5)], TIP - 10 * MINUTE)
    assert _kinds(ledger, TIP) == {1: "pending"}
    _seen(ledger, TIP + 60 * MINUTE, tip=TIP - 25 * MINUTE, state="in_progress")  # It had begun before the line.
    snapshot, _ = _close(ledger, 221.5, TIP + 70 * MINUTE)
    assert _kinds(ledger, TIP + 80 * MINUTE) == {1: "identity"} and clv_cases(snapshot) == []


def test_a_line_called_late_is_stored_again_when_the_game_has_not_begun(tmp_path):
    ledger = market_case._journal(tmp_path)
    market_case._import(ledger, [market_case._entry(218.5)], TIP + 5 * MINUTE)
    assert _kinds(ledger, TIP + 6 * MINUTE) == {1: "late"}
    tip = TIP + 40 * MINUTE
    _seen(ledger, TIP + 8 * MINUTE, tip=tip)
    market_case._issue(ledger, TIP + 9 * MINUTE, tip=tip)
    snapshot, report = market_case._import(ledger, [market_case._entry(218.5)], TIP + 10 * MINUTE)
    assert report.recorded == 1 and _kinds(ledger, TIP + 11 * MINUTE) == {1: "late", 2: "pending"}
    assert snapshot.market_signals[-1]["tier"] == "A" and not snapshot.market_lines[-1]["late"]
    _, report = market_case._import(ledger, [market_case._entry(218.5)], TIP + 12 * MINUTE)
    assert (report.recorded, report.unchanged) == (0, 1)
    _, report = market_case._import(ledger, [market_case._entry(218.5)], tip + MINUTE)
    assert (report.recorded, report.unchanged) == (0, 1)  # In time once, it stays so.


# --- N19: a new date is a new entry ------------------------------------------------------------------------------------


def test_a_total_line_does_not_count_for_a_new_date_and_can_be_typed_again(tmp_path):
    ledger = market_case._journal(tmp_path)
    market_case._import(ledger, [market_case._entry(218.5)], ISSUE + 10 * MINUTE)
    _seen(ledger, ISSUE + 60 * MINUTE, state="postponed")
    assert _kinds(ledger, ISSUE + 61 * MINUTE) == {1: "pending"}  # Off, but no new date yet: as before.
    now = NEW_TIP - timedelta(hours=6)
    _seen(ledger, now, tip=NEW_TIP, day=NEW_DAY)
    snapshot = read_snapshot(ledger, now=now)
    assert _kinds(ledger, now) == {1: "identity"}
    listed, = v41_market.fixture_rows(snapshot, now=now)
    assert (listed["stored_line"], listed["revision"], listed["status"]) == (None, None, "No line stored")
    assert v41_market.daily_market_fields(snapshot) == {}
    assert v41_market.t2_ladder_rows(snapshot, settle(snapshot), v41_market.T2Pricer(None), now=now) == []

    market_case._issue(ledger, now + MINUTE, fixture=replace(FIXTURE, game_date=NEW_DAY), tip=NEW_TIP)
    same = market_case._entry(218.5, game_date=NEW_DAY.isoformat())
    snapshot, report = market_case._import(ledger, [same], now + 2 * MINUTE)
    assert report.recorded == 1 and snapshot.market_lines[-1]["reason"] == "new"
    assert snapshot.market_lines[-1]["revision"] == 2 and snapshot.market_signals[-1]["tier"] == "A"
    assert _kinds(ledger, now + 3 * MINUTE) == {1: "superseded", 2: "pending"}
    listed, = v41_market.fixture_rows(snapshot, now=now)
    assert listed["stored_line"] == 218.5
    assert market_case._import(ledger, [same], now + 4 * MINUTE)[1].unchanged == 1
    final = _seen(ledger, NEW_TIP + timedelta(hours=4), tip=NEW_TIP, day=NEW_DAY, state="final", scores=(115, 110)).snapshot
    graded, = (item for item in settle(final) if item.kind == "graded")
    assert graded.line["revision"] == 2 and graded.result == "WIN"
    row = next(row for row in evaluation_rows(settle(final), as_of=NEW_TIP) if row["segment"] == "All lines")
    assert (row["lines"], row["settled"], row["identity_excluded"]) == (1, 1, 0)


def test_the_closing_line_of_the_old_date_does_not_count_for_the_new_one(tmp_path):
    ledger = market_case._journal(tmp_path)
    market_case._import(ledger, [market_case._entry(218.5)], ISSUE + 10 * MINUTE)
    _close(ledger, 221.5, TIP + 60 * MINUTE)  # Typed although the game was called off at tipoff.
    now = NEW_TIP - timedelta(hours=6)
    _seen(ledger, now, tip=NEW_TIP, day=NEW_DAY)
    market_case._issue(ledger, now + MINUTE, fixture=replace(FIXTURE, game_date=NEW_DAY), tip=NEW_TIP)
    snapshot, _ = market_case._import(ledger, [market_case._entry(218.5, game_date=NEW_DAY.isoformat())], now + 2 * MINUTE)
    case, = clv_cases(snapshot)
    assert case.closing is None
    snapshot, report = _close(ledger, 221.5, NEW_TIP + MINUTE, day=NEW_DAY)  # The same number for the new date.
    assert report.recorded == 1 and snapshot.closing_lines[-1]["revision"] == 2
    case, = clv_cases(snapshot)
    assert case.clv() == 3.0


def test_flags_and_q1_lines_do_not_count_for_a_new_date(tmp_path):
    ledger = q1_case._issued(tmp_path)
    typed = {"home_missing": "2+", "away_missing": "0", "total_line": 54.5}
    snapshot, _ = q1_case._import(ledger, [entry(MAIN, **typed)])
    assert snapshot.q1_inputs[-1]["flag_status"] == "confirmed"
    moved = replace(MAIN, game_date=MAIN.game_date + timedelta(days=6))
    tip, now = observation(MAIN).tipoff_utc + timedelta(days=6), Q1_ISSUE + timedelta(days=6)
    seen = replace(observation(MAIN), fixture=moved, tipoff_utc=tip, observed_at=now)
    settle_results(ledger, observations=[seen], now=now)
    assert [item.kind for item in settle_q1(read_snapshot(ledger, now=now))] == ["identity"]
    base = {**base_row(MAIN), "game_date": moved.game_date.isoformat(), "tipoff_utc": utc_text(tip)}
    issue_q1(ledger, Q1Context(model=q1_case.MODEL, labels=q1_case.LABELS), upcoming=[seen],
             bases=base_rows([base], []), history=q1_case.HISTORY, issued_at=now + MINUTE)
    snapshot = read_snapshot(ledger, now=now + MINUTE)
    offsets = next(row for row in reversed(snapshot.q1_forecasts) if row["variant"] == "b0_offsets")
    assert (offsets["game_date"], offsets["home_missing"], offsets["input_id"]) == (moved.game_date.isoformat(), None, None)
    again = entry(MAIN, home_missing="2+", game_date=moved.game_date.isoformat())
    snapshot, report = q1_case.import_q1_inputs(ledger, [again], q1_case.Q1Settings(), load=q1_case.load,
                                                now=now + 2 * MINUTE)
    stored = snapshot.q1_inputs[-1]
    assert report.recorded == 1 and (stored["revision"], stored["reason"]) == (2, "new")
    # Only what was typed for this date: the old away flag and the old line are not carried over.
    assert (stored["home_missing"], stored["away_missing"], stored["total_line"]) == ("2+", None, None)
    assert {item.entry["revision"]: item.kind for item in settle_q1(snapshot)} == {1: "superseded", 2: "pending"}


def test_the_daily_view_shows_a_line_only_beside_the_date_it_was_typed_for(tmp_path):
    ledger = market_case._journal(tmp_path)
    market_case._import(ledger, [market_case._entry(218.5)], ISSUE + 10 * MINUTE)
    now = NEW_TIP - timedelta(hours=6)
    _seen(ledger, now, tip=NEW_TIP, day=NEW_DAY)

    def shown():
        market_case.write_daily_ensemble_view(tmp_path, read_snapshot(ledger, now=now + MINUTE))
        with (tmp_path / market_case.DAILY_ENSEMBLE_FILE).open(encoding="utf-8", newline="") as stream:
            return [(row["game_date"], row["market_line"]) for row in csv.DictReader(stream)]

    assert shown() == [(DAY.isoformat(), "218.5")]  # The saved forecast of the old date keeps its own line.
    market_case._issue(ledger, now + MINUTE, fixture=replace(FIXTURE, game_date=NEW_DAY), tip=NEW_TIP)
    assert shown() == [(NEW_DAY.isoformat(), "")]


def test_the_listing_names_a_line_that_came_after_the_one_in_time(tmp_path):
    """The line stored in time stays the one that counts, and the late one is not hidden (N17)."""
    ledger = market_case._journal(tmp_path)
    market_case._import(ledger, [market_case._entry(218.5)], ISSUE + 10 * MINUTE)
    snapshot, _ = market_case._import(ledger, [market_case._entry(222.5)], TIP + MINUTE)
    row, = fixture_rows(snapshot, now=TIP + MINUTE)
    assert row["stored_line"] == 218.5
    assert row["status"].endswith("; line 222.5 came after tipoff (r2) and does not count")
