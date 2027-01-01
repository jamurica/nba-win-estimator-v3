import dataclasses
import math
from datetime import timedelta

import numpy as np
import pytest
from q1_synthetic import (
    FINAL_SEEN,
    HISTORY,
    ISSUE,
    LABELS,
    MAIN,
    OTHER,
    TIP,
    base_row,
    entry,
    final,
    observation,
    scheduled,
    synthetic_payload,
)

from nba_win_estimator.bias_pricing import Posterior
from nba_win_estimator.forecast_ledger import (
    q1_outcomes,
    read_snapshot,
    resolve_q1_conflict,
    settle_results,
    utc_text,
)
from nba_win_estimator.q1_comparison import comparison_cases
from nba_win_estimator.q1_live import (
    Q1Context,
    api_reports,
    base_rows,
    issue_q1,
    record_q1,
)
from nba_win_estimator.q1_market import (
    LATE,
    PRICED,
    Q1Settings,
    _price_market,
    assign_q1_tier,
    flag_group,
    flag_status,
    flag_value,
    import_q1_inputs,
    journal_rows,
    market_evaluation_rows,
    point_cases,
    point_evaluation_rows,
    q1_line,
    q1_settings,
    result_rows,
    results_rows,
    settle_q1,
)
from nba_win_estimator.q1_operational import Q1Model

pytestmark = pytest.mark.usefixtures("certain_bias")
MODEL = Q1Model.from_bytes(synthetic_payload())


def load(version):
    if version != MODEL.model_version:
        raise ValueError("Unknown Q1 model")
    return MODEL


def _issued(tmp_path, bases=None):
    ledger = tmp_path / "journal.sqlite3"
    scheduled(ledger)
    bases = bases or base_rows([base_row(MAIN), base_row(OTHER)], [base_row(MAIN, ensemble=True)])
    issue_q1(ledger, Q1Context(model=MODEL, labels=LABELS), upcoming=[observation(MAIN), observation(OTHER)],
             bases=bases, history=HISTORY, issued_at=ISSUE)
    return ledger


def _import(ledger, entries, *, minutes=5, settings=None):
    return import_q1_inputs(ledger, entries, settings or Q1Settings(), load=load,
                            now=ISSUE + timedelta(minutes=minutes))


def test_flags_lines_and_settings_are_validated():
    assert [flag_value(value) for value in (0, 1, 2, 7, "0", " 2+ ", "3", None, "", 1.0)] == [
        "0", "1", "2+", "2+", "0", "2+", "2+", None, None, "1"]
    for bad in (-1, 1.5, "x", True, "1+"):
        with pytest.raises(ValueError, match="0, 1 or 2\\+"):
            flag_value(bad)
    assert (flag_status("0", "1"), flag_status(None, "1"), flag_status(None, None)) == (
        "confirmed", "partial", "unconfirmed")
    assert (flag_group("0", "0"), flag_group("0", "2+"), flag_group("1", None)) == (
        "0/0", "Any absence", "Unconfirmed")
    assert (q1_line(56.5, "total"), q1_line(27, "home"), q1_line(None, "away"), q1_line(" ", "total")) == (
        56.5, 27.0, None, None)
    for value, market, message in ((29.5, "total", "between 30 and 90"), (50.5, "home", "between 10 and 50"),
                                   (55.25, "total", "multiple of 0.5"), ("27", "away", "Enter a number")):
        with pytest.raises(ValueError, match=message):
            q1_line(value, market)
    assert q1_settings({}) == Q1Settings(1.85, 0.05, 0.02, True)
    assert q1_settings({"odds": 1.9, "a_ev": 0.06, "b_ev": 0.03, "require_confirmed": "Off"}) == Q1Settings(
        1.9, 0.06, 0.03, False)
    for controls, message in (({"odds": 1.0}, "between 1.01 and 10"), ({"a_ev": 0.01}, "B <= A"),
                              ({"require_confirmed": "maybe"}, "On or Off"), ({"odds": "x"}, "Enter a number")):
        with pytest.raises(ValueError, match=message):
            q1_settings(controls)


def test_whole_number_lines_push_and_half_lines_do_not():
    residuals = np.array([-2.0, -1.0, 0.0, 1.0, 2.0])
    whole = _price_market(56.0, 1.85, 56.0, residuals, late=False, confirmed=True, settings=Q1Settings(),
                          posterior=Posterior(0.0, 0.0))
    assert (whole["p_over"], whole["p_under"], whole["p_push"]) == pytest.approx((2.5 / 6, 2.5 / 6, 1 / 6))
    assert whole["ev"] == pytest.approx(2.5 / 6 * 1.85 - 5 / 6)
    assert whole["min_odds"] == pytest.approx((5 / 6) / (2.5 / 6)) and whole["tier"] == "PASS"
    half = _price_market(55.5, 1.85, 56.0, residuals, late=False, confirmed=True, settings=Q1Settings(),
                          posterior=Posterior(0.0, 0.0))
    assert half["p_push"] == 0 and half["side"] == "OVER"
    assert half["p_over"] == pytest.approx(3.5 / 6) and half["fair_line"] == pytest.approx(56.0)
    unpriced = _price_market(55.5, 1.85, 56.0, None, late=False, confirmed=True, settings=Q1Settings(),
                          posterior=Posterior(0.0, 0.0))
    assert (unpriced["side"], unpriced["tier"], unpriced["edge"]) == (None, "PASS", 0.5)


def test_tiers_follow_ev_and_cap_unconfirmed_flags():
    settings = Q1Settings()
    assert assign_q1_tier(0.06, settings, late=False, confirmed=True) == ("A", "EV meets tier A")
    assert assign_q1_tier(0.03, settings, late=False, confirmed=True) == ("B", "EV meets tier B")
    assert assign_q1_tier(0.01, settings, late=False, confirmed=True)[0] == "PASS"
    assert assign_q1_tier(0.06, settings, late=False, confirmed=False) == (
        "PASS", "Tier A EV, but both missing-core flags are not entered")
    assert assign_q1_tier(0.06, Q1Settings(require_confirmed=False), late=False, confirmed=False)[0] == "A"
    assert assign_q1_tier(0.5, settings, late=True, confirmed=True) == ("PASS", "Recorded at or after tipoff")
    assert assign_q1_tier(None, settings, late=False, confirmed=True)[0] == "PASS"


def test_confirmed_flags_price_with_offsets_and_partial_flags_with_b0(tmp_path):
    ledger = _issued(tmp_path)
    snapshot, report = _import(ledger, [entry(home_missing="1", away_missing=0, total_line=50.5, home_line=27.5),
                                        entry(OTHER, row=2, away_missing="2+", total_line=50.5)])
    assert (report.recorded, report.issues) == (2, [])
    signals = {row["fixture_id"]: row for row in snapshot.q1_signals}
    main, other = signals[MAIN.game_id], signals[OTHER.game_id]
    assert (main["status"], main["priced_variant"], main["source"]) == (PRICED, "b0_offsets", "ensemble")
    assert (other["status"], other["priced_variant"], other["source"]) == (PRICED, "b0", "fallback_v3")
    shift = MODEL.shifts(1, 0)
    assert main["b0_offsets"]["home"] == pytest.approx(28.75 + shift[0])
    assert main["markets"]["total"]["forecast"] == pytest.approx(56.25 + sum(shift))
    assert main["markets"]["total"]["side"] == "OVER" and main["markets"]["total"]["tier"] == "A"
    assert main["markets"]["away"] is None
    # The partial flags still enter OTHER's B0+offsets forecast, but pricing uses B0 and the tier is capped.
    assert other["markets"]["total"]["forecast"] == pytest.approx(56.25)
    assert other["markets"]["total"]["ev"] > 0.05 and other["markets"]["total"]["tier"] == "PASS"
    offsets = [row for row in snapshot.q1_forecasts if row["variant"] == "b0_offsets" and row["input_id"]]
    assert {row["fixture_id"]: row["flag_status"] for row in offsets} == {MAIN.game_id: "confirmed",
                                                                          OTHER.game_id: "partial"}
    assert all(row["generated_at_utc"] == snapshot.q1_inputs[0]["recorded_at_utc"] for row in offsets)
    # With the rule off the same EV reaches tier A.
    snapshot, _ = _import(ledger, [entry(OTHER, total_line=51)], minutes=6,
                          settings=Q1Settings(require_confirmed=False))
    latest = max((row for row in snapshot.q1_signals if row["fixture_id"] == OTHER.game_id),
                 key=lambda row: row["computed_at_utc"])
    assert latest["markets"]["total"]["tier"] == "A"


def test_revisions_keep_blank_cells_and_ignore_note_only_changes(tmp_path):
    ledger = _issued(tmp_path)
    _import(ledger, [entry(home_missing="1", away_missing="0", total_line=50.5, notes="first")])
    # A row with only a note is not submitted; re-entering the stored values adds no revision either.
    snapshot, report = _import(ledger, [entry(notes="only a note")], minutes=6)
    assert (report.recorded, report.unchanged, len(snapshot.q1_inputs)) == (0, 0, 1)
    snapshot, report = _import(ledger, [entry(home_missing=1, notes="same values")], minutes=6)
    assert (report.recorded, report.unchanged, len(snapshot.q1_inputs)) == (0, 1, 1)
    snapshot, report = _import(ledger, [entry(away_missing="2+")], minutes=7)
    assert report.recorded == 1
    latest = max(snapshot.q1_inputs, key=lambda row: row["revision"])
    assert (latest["revision"], latest["reason"], latest["home_missing"], latest["away_missing"],
            latest["total_line"]) == (2, "changed", "1", "2+", 50.5)
    _, report = _import(ledger, [entry(home_missing="x"), entry(OTHER, row=2, total_line=50.5),
                                 entry(OTHER, row=3, total_line=51.5)], minutes=8)
    assert [issue["message"] for issue in report.issues] == [
        "Enter 0, 1 or 2+ for missing core players", "Multiple Q1 input rows refer to this fixture",
        "Multiple Q1 input rows refer to this fixture"]
    snapshot, report = _import(ledger, [{**entry(total_line=52), "home_team_id": "NYK"}], minutes=9)
    assert [issue["message"] for issue in report.issues] == ["Fixture date or teams differ from the verified schedule"]
    assert len(snapshot.q1_inputs) == 2


def test_unpriced_revision_is_repaired_once_the_model_prices_it(tmp_path):
    ledger = _issued(tmp_path)
    snapshot, _ = import_q1_inputs(ledger, [entry(total_line=50.5)], Q1Settings(),
                                   load=lambda version: (_ for _ in ()).throw(ValueError("missing")),
                                   now=ISSUE + timedelta(minutes=5))
    assert snapshot.q1_signals[0]["status"] == "Q1 model unavailable"
    snapshot, report = _import(ledger, [entry(total_line=50.5)], minutes=6)
    assert (report.recorded, report.repaired) == (1, 1)
    assert [row["reason"] for row in snapshot.q1_inputs] == ["new", "repaired"]
    _, report = _import(ledger, [entry(total_line=50.5)], minutes=7)
    assert (report.recorded, report.unchanged) == (0, 1)


def test_base_version_mismatch_withholds_probabilities(tmp_path):
    bases = base_rows([base_row(MAIN)], [base_row(MAIN, ensemble=True, version="v40-ensemble-20270101-ffffffffffffffff")])
    ledger = _issued(tmp_path, bases)
    snapshot, _ = _import(ledger, [entry(home_missing=0, away_missing=0, total_line=50.5)])
    signal = snapshot.q1_signals[0]
    assert signal["status"] == "Refit the Q1 model for v40-ensemble-20270101-ffffffffffffffff"
    market = signal["markets"]["total"]
    assert (market["p_over"], market["side"], market["tier"]) == (None, None, "PASS")


def _settled(ledger, sources=(("balldontlie", None),)):
    settle_results(ledger, observations=[final()], now=FINAL_SEEN)
    reports = []
    for source, q1 in sources:
        report = api_reports([final()])[0]
        if source == "espn":
            report = {**report, "source": "espn", "home_q1": q1[0], "away_q1": q1[1]}
        reports.append(report)
    return record_q1(ledger, reports=reports, now=FINAL_SEEN + timedelta(minutes=5))[0]


def test_settlement_grades_the_latest_timely_revision_and_excludes_late_inputs(tmp_path):
    ledger = _issued(tmp_path)
    _import(ledger, [entry(home_missing="1", away_missing="0", total_line=50.5, home_line=27.5)])
    later = TIP + timedelta(minutes=1)
    snapshot, report = import_q1_inputs(ledger, [entry(total_line=60.5)], Q1Settings(), load=load, now=later)
    late = max(snapshot.q1_inputs, key=lambda row: row["revision"])
    assert late["late"] and report.recorded == 1
    late_signal = next(row for row in snapshot.q1_signals if row["input_id"] == late["input_id"])
    assert late_signal["status"] == LATE and late_signal["markets"]["total"]["tier"] == "PASS"
    assert not any(row["generated_at_utc"] >= late["recorded_at_utc"] for row in snapshot.q1_forecasts)

    snapshot = _settled(ledger)
    accepted, conflicts = q1_outcomes(snapshot)
    assert accepted[MAIN.game_id]["q1_status"] == "BALLDONTLIE only" and conflicts == []
    settled = {(item.entry["fixture_id"], item.entry["revision"]): item for item in settle_q1(snapshot)}
    chosen, excluded = settled[(MAIN.game_id, 1)], settled[(MAIN.game_id, 2)]
    assert (chosen.kind, excluded.kind, excluded.note) == ("evaluated", "late", "Recorded at or after tipoff")
    total = chosen.markets["total"]
    assert (total["actual"], total["result"], total["profit"]) == (55, "WIN", pytest.approx(0.85))
    home = chosen.markets["home"]
    side = chosen.signal["markets"]["home"]["side"]
    assert home["result"] == ("WIN" if side == "OVER" else "LOSS")

    journal = {row["revision"]: row for row in journal_rows(settle_q1(snapshot))}
    assert (journal[1]["used_in_evaluation"], journal[2]["used_in_evaluation"], journal[2]["late"]) == (
        "Yes", "No", "Yes")
    cases = point_cases(snapshot, accepted, settle_q1(snapshot))
    assert [(case.group, case.lines["total"]) for case in cases] == [("Any absence", 50.5)]
    rows = {(row["window"], row["flag_group"], row["target"]): row
            for row in point_evaluation_rows(cases, as_of=FINAL_SEEN)}
    total_row = rows[("all", "All", "total")]
    shift = sum(MODEL.shifts(1, 0))
    assert total_row["b0_mae"] == pytest.approx(1.25) and total_row["b0_mean_error"] == pytest.approx(-1.25)
    assert total_row["offsets_mae"] == pytest.approx(abs(55 - 56.25 - shift))
    assert (total_row["line_mae"], total_row["line_observations"]) == (pytest.approx(4.5), 1)
    assert (total_row["b0_mse"], total_row["line_mse"]) == (pytest.approx(1.25 ** 2), pytest.approx(4.5 ** 2))
    assert total_row["b0_mae_line_games"] == pytest.approx(1.25)
    assert total_row["offsets_rmse_line_games"] == pytest.approx(abs(55 - 56.25 - shift))
    team = rows[("all", "All", "team")]
    assert team["observations"] == 2 and team["line_observations"] == 1
    # Only the home line was typed, so the like-for-like team comparison uses the home side alone.
    assert team["b0_mae_line_games"] == pytest.approx(abs(30 - 28.75))
    assert team["b0_mae"] == pytest.approx((abs(30 - 28.75) + abs(25 - 27.5)) / 2)
    assert rows[("all", "0/0", "total")]["games"] == 0
    assert rows[("last_30", "All", "total")]["sample_note"] == "Small sample: 1. Window not yet full (1/30)"

    market = {(row["window"], row["market"], row["flag_group"], row["segment"]): row
              for row in market_evaluation_rows(settle_q1(snapshot), as_of=FINAL_SEEN)
              if row["method"] == "As recorded"}
    overall = market[("all", "All", "All", "All lines")]
    assert (overall["lines"], overall["settled"], overall["late_excluded"], overall["pending"]) == (2, 2, 0, 0)
    assert overall["probability_lines"] == 2 and overall["brier_baseline"] == 0.25
    assert overall["log_loss_baseline"] == pytest.approx(math.log(2))
    tier_a = market[("all", "Total", "Any absence", "A")]
    assert (tier_a["settled"], tier_a["wins"], tier_a["hit_rate"], tier_a["roi"]) == (1, 1, 1.0, pytest.approx(0.85))
    assert tier_a["hit_rate_low95"] < 1.0
    assert market[("all", "All", "Unconfirmed", "All lines")]["settled"] == 0


def test_only_late_inputs_are_counted_as_excluded(tmp_path):
    ledger = _issued(tmp_path)
    import_q1_inputs(ledger, [entry(total_line=50.5)], Q1Settings(), load=load, now=TIP + timedelta(minutes=1))
    snapshot = _settled(ledger)
    settled = settle_q1(snapshot)
    assert [item.kind for item in settled] == ["late"]
    overall = next(row for row in market_evaluation_rows(settled, as_of=FINAL_SEEN)
                   if (row["window"], row["market"], row["flag_group"], row["segment"]) == ("all", "All", "All",
                                                                                            "All lines"))
    assert (overall["lines"], overall["late_excluded"]) == (0, 1)
    # Without a timely input the fixture still enters the point evaluation as unconfirmed.
    cases = point_cases(snapshot, q1_outcomes(snapshot)[0], settled)
    assert [(case.group, case.lines) for case in cases] == [("Unconfirmed", {})]


def test_disagreeing_q1_sources_leave_lines_pending_until_resolved(tmp_path):
    ledger = _issued(tmp_path)
    _import(ledger, [entry(home_missing=0, away_missing=0, total_line=54)])
    snapshot = _settled(ledger, (("balldontlie", None), ("espn", (29, 25))))
    accepted, conflicts = q1_outcomes(snapshot)
    assert accepted == {} and len(conflicts) == 1
    assert [item.kind for item in settle_q1(snapshot)] == ["pending"]
    shown = results_rows(snapshot, accepted, conflicts)
    assert (shown[0]["q1_status"], shown[0]["conflict_id"]) == ("Open conflict", conflicts[0]["conflict_id"])
    assert (shown[0]["balldontlie_home_q1"], shown[0]["espn_home_q1"]) == (30, 29)
    moment = FINAL_SEEN + timedelta(minutes=10)
    resolve_q1_conflict(ledger, conflicts[0]["conflict_id"], prefer="espn", reason="Box score checked", now=moment)
    snapshot = read_snapshot(ledger, now=moment)
    item, = settle_q1(snapshot)
    assert item.kind == "evaluated" and item.markets["total"]["actual"] == 54
    assert item.markets["total"]["result"] == "PUSH" and item.markets["total"]["profit"] == 0


def test_quarter_scores_of_another_final_are_named_and_change_no_count(tmp_path):
    ledger = _issued(tmp_path)
    _import(ledger, [entry(home_missing=0, away_missing=0, total_line=54)])
    snapshot = _settled(ledger)
    assert [item.note for item in settle_q1(snapshot)] == ["Settled"]
    # The accepted final is another one, for example a typed score that was chosen in a conflict.
    other = dataclasses.replace(snapshot, results=[{**row, "home_score": row["home_score"] + 2} for row in snapshot.results])
    accepted, conflicts = q1_outcomes(other)
    item, = settle_q1(other)
    assert (accepted, conflicts, item.kind, item.used) == ({}, [], "pending", False)
    assert item.note == "Awaiting Q1 result. Not counted: the quarter scores belong to another final score"
    row, = results_rows(other, accepted, conflicts)
    assert (row["q1_status"], row["home_q1"]) == ("Not counted: the quarter scores belong to another final score", None)
    # Without a final, and without quarter scores, the note is the plain one.
    for waiting in (dataclasses.replace(snapshot, results=[]), dataclasses.replace(other, q1_results=[])):
        assert [item.note for item in settle_q1(waiting)] == ["Awaiting Q1 result"]


def test_q1_input_window_follows_nba_dates_and_skips_ineligible_fixtures():
    from datetime import UTC, datetime

    from test_v41_market import WINDOW_FIXTURES, WINDOW_NOW, _window_fixture

    from nba_win_estimator.forecast_ledger import LedgerSnapshot
    from nba_win_estimator.q1_market import fixture_rows, payload_settings

    cup = _window_fixture("w-neutral", "2026-12-16", "2026-12-16T23:00:00Z", neutral_site=True)
    snapshot = LedgerSnapshot([], [], [*WINDOW_FIXTURES, cup], [])
    assert [row["fixture_id"] for row in fixture_rows(snapshot, [], now=WINDOW_NOW)] == ["w-2300", "w-0100"]
    assert [row["fixture_id"] for row in fixture_rows(snapshot, [], now=datetime(2026, 12, 17, 12, tzinfo=UTC))] == [
        "w-next", "w-after"]
    assert payload_settings(None) == payload_settings({"error": "Q1 settings: bad"}) == Q1Settings()
    assert payload_settings({"settings": Q1Settings(bias_min_games=45)}).bias_min_games == 45


def test_a_final_without_a_valid_tipoff_grades_no_q1_line(tmp_path):
    """Nobody can say what came before such a game began, so it waits, as a total line does. It stops nothing."""
    ledger = _issued(tmp_path)
    _import(ledger, [entry(total_line=50.5)])
    snapshot = _settled(ledger)
    assert set(q1_outcomes(snapshot)[0]) == {MAIN.game_id}
    unknown = dataclasses.replace(snapshot, results=[{**row, "tipoff_utc": None} for row in snapshot.results])
    accepted, conflicts = q1_outcomes(unknown)
    assert (accepted, conflicts) == ({}, []) and [item.kind for item in settle_q1(unknown)] == ["pending"]
    assert point_cases(unknown, accepted, settle_q1(unknown)) == [] == comparison_cases(unknown)
    assert results_rows(unknown, accepted, conflicts)[0]["q1_status"] == "Final score pending"


def test_an_unchanged_q1_score_is_stored_again_for_a_corrected_date(tmp_path):
    snapshot = _settled(_issued(tmp_path))
    report = {**snapshot.q1_results[0], "observed_at_utc": utc_text(FINAL_SEEN + timedelta(hours=1))}
    assert result_rows(snapshot, [report], now=FINAL_SEEN + timedelta(hours=2)) == []
    moved = dataclasses.replace(snapshot, fixtures=[
        {**row, "game_date": "2027-02-01"} if row["fixture_id"] == MAIN.game_id else row for row in snapshot.fixtures])
    row, = result_rows(moved, [report], now=FINAL_SEEN + timedelta(hours=2))
    assert (row["game_date"], row["home_q1"], row["away_q1"]) == ("2027-02-01", report["home_q1"], report["away_q1"])
