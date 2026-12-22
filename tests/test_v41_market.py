import csv
import math
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest

from nba_win_estimator import closing_lines, v41_market
from nba_win_estimator.bias_pricing import expected_value, minimum_odds
from nba_win_estimator.current_data import GameObservation
from nba_win_estimator.features import Fixture
from nba_win_estimator.forecast_ledger import (
    LedgerSnapshot,
    forecast_envelope,
    read_snapshot,
    record_update,
    settle_results,
)
from nba_win_estimator.v40_daily_view import (
    DAILY_ENSEMBLE_COLUMNS,
    DAILY_ENSEMBLE_FILE,
    write_daily_ensemble_view,
)
from nba_win_estimator.v40_model import MARKET_TOTALS_UNAVAILABLE, ScoreCalibration
from nba_win_estimator.v41_market import (
    MARKET_COLUMNS,
    NO_FORECAST,
    PRICED,
    RETRAIN,
    MarketSettings,
    assign_tier,
    calibration_rows,
    evaluation_rows,
    import_market_lines,
    ladder_rows,
    market_line,
    market_settings,
    settle,
    write_market_views,
)

pytestmark = pytest.mark.usefixtures("certain_bias")
DAY = date(2026, 12, 1)
TIP = datetime(2026, 12, 2, 1, tzinfo=UTC)
SEEN = TIP - timedelta(hours=8)
ISSUE = TIP - timedelta(hours=6)
FIXTURE = Fixture("bdl:900", 2027, DAY, "BOS", "PHI")
VERSION = "v40-ensemble-20250413-aaaaaaaaaaaaaaaa"
TOTALS = {"Champion": 215.0, "M1": 218.0, "M2": 220.0, "M3": 222.0, "M4": 225.0, "ensemble": 220.0}


def _calibration():
    """Total residuals from -10 to +10: 21 simulated totals around each forecast, so n + 1 = 22."""
    shifts = np.arange(-10.0, 11.0)
    predicted = np.full((len(shifts), 2), 100.0)
    return ScoreCalibration.fit(predicted, predicted + np.column_stack((shifts, np.zeros_like(shifts))), "normal")


class Artifact:
    def __init__(self, schema=2, digest="a" * 64):
        self.schema, self.parameters_sha256 = schema, digest
        calibration = _calibration()
        if schema < 2:
            from dataclasses import replace

            calibration = replace(calibration, residual_total=None, total_bias=None)
        self.calibrations = {name: calibration for name in ("M1", "M2", "M3", "M4", "ensemble")}

    @property
    def supports_market_totals(self):
        return self.schema >= 2


def loader(**artifacts):
    def load(version):
        if version not in artifacts:
            raise ValueError("Unknown registered ensemble")
        return artifacts[version]
    return load


def _observation(seen=SEEN, state="scheduled", scores=(None, None), fixture=FIXTURE, tip=TIP):
    return GameObservation(fixture, state, tip, seen, "b" * 64, *scores)


def _issue(ledger, moment, *, version=VERSION, digest="a" * 64, totals=TOTALS, fixture=FIXTURE, tip=TIP, extra=None):
    observation = _observation(fixture=fixture, tip=tip)

    def row(role, model_version, total, **extra):
        return {
            **forecast_envelope(observation, role=role, version=model_version, parameters_sha256=digest,
                                input_sha256=f"{moment:%H%M%S}".ljust(64, "c"), issued_at=moment),
            "p_selected_home": 0.55, "projected_home_points": total / 2, "projected_away_points": total / 2,
            "projected_margin": 0.0, "projected_total": total, **extra,
        }

    weights = {"margin": {"M1": 0.5, "M2": 0.5, "M3": 0.0, "M4": 0.0},
               "total": {"M1": 0.4, "M2": 0.0, "M3": 0.6, "M4": 0.0}}
    shadows = [row("challenger", version, totals["ensemble"], variant="ensemble", ensemble_model_version=version,
                   ensemble_weights=weights)]
    shadows += [row("component", f"{version}-{name.lower()}", totals[name], variant=name,
                    ensemble_model_version=version, ensemble_weights=weights)
                for name in ("M1", "M2", "M3", "M4") if totals.get(name) is not None]
    shadows = [{**shadow, **(extra or {})} for shadow in shadows]
    champion = row("champion", "v3", totals["Champion"])
    record_update(ledger, provenance={}, forecasts=[champion], observations=(), generated_at=moment,
                  model="v3", season=2027, shadow_forecasts=shadows)


def _journal(tmp_path, *, issue=True):
    ledger = tmp_path / "journal.sqlite3"
    settle_results(ledger, observations=[_observation()], now=SEEN)
    if issue:
        _issue(ledger, ISSUE)
    return ledger


def _entry(line, **changes):
    return {"fixture_id": FIXTURE.game_id, "game_date": DAY.isoformat(), "away_team_id": "PHI",
            "home_team_id": "BOS", "line": line, "notes": "", "row": 6, **changes}


def _import(ledger, entries, moment, settings=MarketSettings(), load=None):
    return import_market_lines(ledger, entries, settings, load=load or loader(**{VERSION: Artifact()}), now=moment)


def test_status_text_matches_the_model_error():
    assert RETRAIN == MARKET_TOTALS_UNAVAILABLE


def test_expected_value_and_break_even_odds_return_the_stake_on_a_push():
    assert expected_value(0.5, 0.0, 2.0) == 0
    assert expected_value(0.6, 0.0, 1.85) == pytest.approx(0.6 * 1.85 - 1)
    p_side, p_push = 10.5 / 22, 1 / 22
    assert minimum_odds(p_side, p_push) == pytest.approx(2.0)
    assert expected_value(p_side, p_push, 2.0) == pytest.approx(0.0)
    assert minimum_odds(0.5, 0.0) == 2.0


@pytest.mark.parametrize(("ev", "spread", "late", "tier"), [
    (0.05, 15.0, False, "A"),
    (0.05, 15.01, False, "B"),
    (0.05, None, False, "B"),
    (0.0499, 0.0, False, "B"),
    (0.02, 40.0, False, "B"),
    (0.0199, 0.0, False, "PASS"),
    (None, 0.0, False, "PASS"),
    (0.30, 0.0, True, "PASS"),
])
def test_tier_thresholds_and_disagreement_only_downgrades(ev, spread, late, tier):
    assert assign_tier(ev, spread, MarketSettings(), late=late)[0] == tier


def test_market_settings_and_line_validation():
    assert market_settings({"odds": None, "a_ev": "", "b_ev": None}) == MarketSettings()
    assert market_settings({"odds": 1.9, "a_ev": 0.06, "b_ev": 0.03, "max_range": 12}).odds == 1.9
    for controls, message in (({"odds": 1.0}, "odds"), ({"odds": "1,85"}, "number"),
                              ({"a_ev": 0.01, "b_ev": 0.02}, "B <= A"), ({"max_range": 61}, "range"),
                              ({"odds": True}, "number")):
        with pytest.raises(ValueError, match=message):
            market_settings(controls)
    assert market_line(210) == 210.0 and market_line(210.5) == 210.5
    for value in (210.25, 0, -210.5, True, "210.5", 2105, math.nan, math.inf):
        with pytest.raises(ValueError):
            market_line(value)


def test_revisions_are_appended_only_for_new_changed_or_late_lines(tmp_path):
    ledger = _journal(tmp_path)
    snapshot, report = _import(ledger, [_entry(218.5, notes=" opening ")], ISSUE + timedelta(minutes=10))
    (line,), (signal,) = snapshot.market_lines, snapshot.market_signals
    assert (line["revision"], line["reason"], line["source"], line["late"]) == (1, "new", "manual", False)
    assert (line["odds_over"], line["odds_under"], line["notes"]) == (1.85, 1.85, "opening")
    assert report.recorded == 1 and not report.issues
    assert signal["status"] == PRICED and signal["line_id"] == line["line_id"]
    assert (signal["p_over"], signal["p_under"], signal["p_push"]) == pytest.approx((12.5 / 22, 9.5 / 22, 0.0))
    assert signal["side"] == "OVER" and signal["ev"] == pytest.approx(12.5 / 22 * 1.85 - 1)
    assert signal["edge_pts"] == 1.5 and signal["fair_line"] == 220.0
    assert signal["model_range"] == 10.0 and signal["agree_count"] == 3
    assert signal["weighted_components"] == ["M1", "M3"] and signal["tier"] == "A"
    assert signal["component_p_over"]["M4"] == 17.5 / 22

    snapshot, report = _import(ledger, [_entry(218.5, notes="changed note only")], ISSUE + timedelta(minutes=20))
    assert len(snapshot.market_lines) == 1 and report.unchanged == 1
    snapshot, report = _import(ledger, [_entry(None), _entry("")], ISSUE + timedelta(minutes=25))
    assert len(snapshot.market_lines) == 1 and report.recorded == 0 and not report.issues
    snapshot, _ = _import(ledger, [_entry(220)], ISSUE + timedelta(minutes=30))
    changed = snapshot.market_lines[-1]
    assert (changed["revision"], changed["reason"]) == (2, "changed")
    integer = snapshot.market_signals[-1]
    assert (integer["p_over"], integer["p_under"], integer["p_push"]) == pytest.approx((10.5 / 22, 10.5 / 22, 1 / 22))
    assert integer["min_odds"] == pytest.approx(2.0) and integer["tier"] == "PASS"

    snapshot, _ = _import(ledger, [_entry(221.5)], TIP)
    late = snapshot.market_lines[-1]
    assert late["late"] and late["revision"] == 3
    assert snapshot.market_signals[-1]["tier"] == "PASS"
    settled = {item.line["revision"]: item for item in settle(snapshot)}
    assert settled[2].kind == "pending" and settled[1].note == "Superseded by revision 2"
    assert settled[3].kind == "late"


def test_line_pairs_with_the_latest_forecast_issued_before_it_was_recorded(tmp_path):
    ledger = _journal(tmp_path)
    second = ISSUE + timedelta(hours=1)
    _issue(ledger, second, totals={**TOTALS, "ensemble": 230.0})
    snapshot, _ = _import(ledger, [_entry(218.5)], second)  # Recorded at the same instant: not before it.
    first_signal = snapshot.market_signals[-1]
    assert first_signal["ensemble_total"] == 220.0
    assert first_signal["forecast_generated_at_utc"] == ISSUE.isoformat(timespec="microseconds")
    snapshot, _ = _import(ledger, [_entry(219.5)], second + timedelta(seconds=1))
    assert snapshot.market_signals[-1]["ensemble_total"] == 230.0


def test_missing_probabilities_are_repaired_once_an_ou_capable_forecast_exists(tmp_path):
    ledger = _journal(tmp_path, issue=False)
    artifacts = {VERSION: Artifact(schema=1), "v40-ensemble-20250413-bbbbbbbbbbbbbbbb": Artifact(digest="d" * 64)}
    snapshot, _ = _import(ledger, [_entry(218.5)], ISSUE - timedelta(minutes=5), load=loader(**artifacts))
    assert snapshot.market_signals[-1]["status"] == NO_FORECAST
    assert snapshot.market_signals[-1]["side"] is None
    _issue(ledger, ISSUE)
    snapshot, report = _import(ledger, [_entry(218.5)], ISSUE + timedelta(minutes=1), load=loader(**artifacts))
    legacy = snapshot.market_signals[-1]
    assert report.repaired == 0 and report.unchanged == 1 and len(snapshot.market_lines) == 1
    snapshot, report = _import(ledger, [_entry(219.5)], ISSUE + timedelta(minutes=2), load=loader(**artifacts))
    legacy = snapshot.market_signals[-1]
    assert legacy["status"] == RETRAIN and legacy["tier"] == "PASS" and legacy["side"] == "OVER"
    _issue(ledger, ISSUE + timedelta(minutes=3), version="v40-ensemble-20250413-bbbbbbbbbbbbbbbb", digest="d" * 64)
    snapshot, report = _import(ledger, [_entry(219.5)], ISSUE + timedelta(minutes=4), load=loader(**artifacts))
    repaired = snapshot.market_lines[-1]
    assert (repaired["revision"], repaired["reason"], report.repaired) == (3, "repaired", 1)
    assert snapshot.market_signals[-1]["status"] == PRICED
    snapshot, report = _import(ledger, [_entry(219.5)], ISSUE + timedelta(minutes=5), load=loader(**artifacts))
    assert len(snapshot.market_lines) == 3 and report.unchanged == 1


def test_a_changed_artifact_checksum_is_never_priced(tmp_path):
    ledger = _journal(tmp_path)
    snapshot, _ = _import(ledger, [_entry(218.5)], ISSUE + timedelta(minutes=1),
                          load=loader(**{VERSION: Artifact(digest="e" * 64)}))
    assert snapshot.market_signals[-1]["status"] == v41_market.ARTIFACT_UNAVAILABLE


@pytest.mark.parametrize(("entries", "message"), [
    ([_entry(218.5, fixture_id="bdl:404")], "not in the schedule"),
    ([_entry(218.5), _entry(219.5)], "Multiple market lines"),
    ([_entry(218.5, home_team_id="PHI", away_team_id="BOS")], "differ from the verified schedule"),
    ([_entry(218.5, game_date="2026-12-02")], "differ from the verified schedule"),
    ([_entry(218.25)], "multiple of 0.5"),
    ([_entry("A formula or error value", entry_error="A formula or error value")], "formula"),
])
def test_invalid_entries_are_reported_without_storing_anything(tmp_path, entries, message):
    ledger = _journal(tmp_path)
    snapshot, report = _import(ledger, entries, ISSUE + timedelta(minutes=1))
    assert not snapshot.market_lines and report.recorded == 0
    assert report.issues and all(message in issue["message"] for issue in report.issues)


def _synthetic(results):
    """Build a journal view directly: each item is (tier, side, line, final total or None, late)."""
    lines, signals, finals = [], [], []
    start = datetime(2026, 11, 1, 0, 30, tzinfo=UTC)
    for index, (tier, side, line, total, late) in enumerate(results):
        tip = (start + timedelta(days=index)).isoformat(timespec="microseconds")
        identity = {"fixture_id": f"f{index:03d}", "game_date": (DAY + timedelta(days=index)).isoformat(),
                    "home_team_id": "BOS", "away_team_id": "PHI", "tipoff_utc": tip}
        recorded = (start + timedelta(days=index, hours=1 if late else -2)).isoformat(timespec="microseconds")
        line_row = {**identity, "line": line, "odds_over": 1.85, "odds_under": 1.85, "revision": 1,
                    "recorded_at_utc": recorded, "late": late, "line_id": f"line{index}"}
        p_over = 0.6 if side == "OVER" else 0.4
        lines.append(line_row)
        signals.append({"line_id": f"line{index}", "status": PRICED if side else NO_FORECAST, "side": side,
                        "tier": tier, "ensemble_total": line + (3 if side == "OVER" else -3) if side else None,
                        "p_over": p_over if side else None, "p_under": 1 - p_over if side else None,
                        "p_push": 0.0 if side else None})
        if total is not None:
            finals.append({**identity, "home_score": total - 100, "away_score": 100})
    return LedgerSnapshot([], finals, [], [], lines, signals)


def _row(rows, window, segment):
    return next(row for row in rows if row["window"] == window and row["segment"] == segment)


def test_settlement_metrics_rolling_windows_and_small_sample_notes():
    games = [("A", "OVER", 210.5, 215, False)] * 7 + [("A", "OVER", 210.5, 205, False)] * 3
    games += [("B", "UNDER", 210.0, 210, False), ("PASS", "UNDER", 210.5, 200, False)]
    games += [("PASS", None, 210.5, 230, False), ("A", "OVER", 210.5, None, False), ("A", "OVER", 210.5, 230, True)]
    rows = evaluation_rows(settle(_synthetic(games)), as_of=datetime(2026, 12, 12, tzinfo=UTC))
    a = _row(rows, "all", "A")
    assert (a["lines"], a["settled"], a["pending"], a["wins"], a["losses"], a["pushes"]) == (11, 10, 1, 7, 3, 0)
    assert a["hit_rate"] == 0.7
    assert a["hit_rate_low95"] == pytest.approx(0.3968, abs=1e-4)
    assert a["hit_rate_high95"] == pytest.approx(0.8922, abs=1e-4)
    assert a["profit_units"] == pytest.approx(7 * 0.85 - 3) and a["roi"] == pytest.approx((7 * 0.85 - 3) / 10)
    assert a["ensemble_total_mae"] == pytest.approx(np.mean([abs(215 - 213.5)] * 7 + [abs(205 - 213.5)] * 3))
    assert a["line_mean_error"] == pytest.approx((7 * 4.5 - 3 * 5.5) / 10)
    assert a["brier_over"] == pytest.approx((7 * 0.16 + 3 * 0.36) / 10) and a["brier_baseline"] == 0.25
    assert a["log_loss_baseline"] == pytest.approx(math.log(2))
    assert "Small sample" in a["sample_note"]
    b = _row(rows, "all", "B")
    assert (b["settled"], b["pushes"], b["profit_units"], b["roi"], b["probability_games"]) == (1, 1, 0.0, None, 0)
    both = _row(rows, "all", "A+B")
    assert both["settled"] == 11 and both["pushes"] == 1
    every = _row(rows, "all", "All lines")
    assert (every["lines"], every["settled"], every["no_forecast"], every["late_excluded"]) == (14, 12, 1, 1)
    passed = _row(rows, "all", "PASS")
    assert (passed["settled"], passed["wins"], passed["no_forecast"]) == (1, 1, 1)
    assert _row(rows, "last_30", "A")["sample_note"].endswith("Window not yet full (10/30)")

    many = [("A", "OVER", 210.5, 215 if index % 3 else 205, False) for index in range(105)]
    settled = settle(_synthetic(many))
    rolling = evaluation_rows(settled, as_of=datetime(2026, 12, 12, tzinfo=UTC))
    assert _row(rolling, "last_30", "A")["settled"] == 30 and _row(rolling, "last_100", "A")["settled"] == 100
    assert _row(rolling, "all", "A")["sample_note"] == ""
    assert not calibration_rows(settled[:99], as_of=datetime(2026, 12, 12, tzinfo=UTC))
    bins = calibration_rows(settled, as_of=datetime(2026, 12, 12, tzinfo=UTC))
    assert len(bins) == 10 and sum(row["games"] for row in bins) == 105
    assert bins[6]["games"] == 105 and bins[6]["observed_over_rate"] == pytest.approx(70 / 105)


def test_identity_change_and_late_revisions_are_excluded_from_evaluation():
    snapshot = _synthetic([("A", "OVER", 210.5, 215, False)])
    final = {**snapshot.results[0], "home_team_id": "PHI", "away_team_id": "BOS"}
    item, = settle(LedgerSnapshot([], [final], [], [], snapshot.market_lines, snapshot.market_signals))
    assert item.kind == "identity" and not item.used
    rows = evaluation_rows([item], as_of=datetime(2026, 12, 12, tzinfo=UTC))
    assert _row(rows, "all", "All lines")["identity_excluded"] == 1


def test_market_step_reports_settings_errors_and_unregistered_artifacts(tmp_path):
    output = tmp_path / "exports" / "current"
    output.mkdir(parents=True)
    ledger = output / "forecast_ledger.sqlite3"
    settle_results(ledger, observations=[_observation()], now=SEEN)
    _issue(ledger, ISSUE)
    moment = ISSUE + timedelta(minutes=5)
    failed = v41_market.market_step(tmp_path, output, {"error": "Market settings: bad odds"}, now=moment)
    assert failed == {"market_lines_recorded": 0, "market_lines_repaired": 0, "market_lines_repriced": 0,
                      "market_line_issues": 1, "closing_lines_recorded": 0, "closing_line_issues": 0,
                      "market_lines_stored": 0, "settled_market_lines": 0, "stale_market_lines": 0,
                      "closing_lines_stored": 0, "clv_lines_scored": 0}
    with (output / v41_market.ISSUES_FILE).open(encoding="utf-8", newline="") as stream:
        assert [row["message"] for row in csv.DictReader(stream)] == ["Market settings: bad odds"]
    payload = {"settings": MarketSettings(), "entries": [_entry(218.5), _entry(219.5, fixture_id="bdl:404")]}
    result = v41_market.market_step(tmp_path, output, payload, now=moment)
    assert (result["market_lines_recorded"], result["market_line_issues"], result["market_lines_stored"]) == (1, 1, 1)
    signal, = read_snapshot(ledger, now=moment).market_signals
    assert signal["status"] == v41_market.ARTIFACT_UNAVAILABLE and signal["tier"] == "PASS"
    for name in (v41_market.EVALUATION_FILE, v41_market.CALIBRATION_FILE, v41_market.JOURNAL_FILE,
                 v41_market.FIXTURES_FILE, v41_market.LADDER_FILE, v41_market.ISSUES_FILE,
                 closing_lines.FIXTURES_FILE, closing_lines.LINES_FILE, closing_lines.EVALUATION_FILE):
        assert (output / name).is_file()

    # Closing lines typed in the app are imported first, even while the market settings are invalid.
    closing = [{**_entry(None), "market": "total", "line": 220.5}, {**_entry(None), "market": "q1_home", "line": 9.5}]
    after = v41_market.market_step(tmp_path, output, {"error": "Market settings: bad odds", "closing": closing},
                                   now=TIP + timedelta(hours=1))
    assert (after["closing_lines_recorded"], after["closing_line_issues"], after["market_line_issues"]) == (1, 1, 1)
    stored, = read_snapshot(ledger, now=TIP + timedelta(hours=1)).closing_lines
    assert (stored["market"], stored["line"], stored["source"]) == ("total", 220.5, "manual")
    with (output / v41_market.ISSUES_FILE).open(encoding="utf-8", newline="") as stream:
        assert [row["message"] for row in csv.DictReader(stream)] == [
            "Market settings: bad odds", "Closing Q1 home line: The Home Q1 line must be between 10 and 50"]


def test_ladder_daily_columns_and_exports(tmp_path):
    ledger = _journal(tmp_path)
    load = loader(**{VERSION: Artifact()})
    _import(ledger, [_entry(218.5)], ISSUE + timedelta(minutes=10), load=load)
    snapshot = read_snapshot(ledger, now=ISSUE + timedelta(minutes=15))
    ladder = ladder_rows(snapshot, now=ISSUE + timedelta(minutes=15), load=load)
    assert [row["line"] for row in ladder] == [214.0, 216.0, 218.0, 220.0, 222.0, 224.0, 226.0]
    middle = ladder[3]
    assert (middle["p_over"], middle["p_push"], middle["market_line"]) == pytest.approx((10.5 / 22, 1 / 22, 218.5))
    assert middle["min_odds_over"] == pytest.approx(2.0)
    assert not ladder_rows(snapshot, now=TIP, load=load)

    counts = write_market_views(tmp_path, snapshot, now=ISSUE + timedelta(minutes=15), load=load)
    assert counts == {"market_lines_stored": 1, "settled_market_lines": 0, "stale_market_lines": 0,
                      "closing_lines_stored": 0, "clv_lines_scored": 0}
    with (tmp_path / v41_market.JOURNAL_FILE).open(encoding="utf-8", newline="") as stream:
        journal, = csv.DictReader(stream)
    assert journal["evaluation_note"] == "Awaiting final" and journal["tier"] == "A"
    assert (journal["late"], journal["used_in_evaluation"]) == ("No", "No")
    with (tmp_path / v41_market.FIXTURES_FILE).open(encoding="utf-8", newline="") as stream:
        fixture, = csv.DictReader(stream)
    assert fixture["stored_line"] == "218.5" and fixture["status"] == "Stored r1: A"

    start = DAILY_ENSEMBLE_COLUMNS.index(MARKET_COLUMNS[0])
    assert DAILY_ENSEMBLE_COLUMNS[start - 2:start] == ("fixture_id", "message")
    assert DAILY_ENSEMBLE_COLUMNS[start:start + len(MARKET_COLUMNS)] == MARKET_COLUMNS
    write_daily_ensemble_view(tmp_path, snapshot)
    with (tmp_path / DAILY_ENSEMBLE_FILE).open(encoding="utf-8", newline="") as stream:
        row, = csv.DictReader(stream)
    assert row["fixture_id"] == FIXTURE.game_id and row["market_line"] == "218.5"
    assert row["market_tier"] == "A" and row["market_agree"] == "3" and row["market_side"] == "OVER"
    assert row["market_weighted_components"] == "M1, M3"

    settle_results(ledger, observations=[_observation(TIP + timedelta(hours=3), "final", (112, 110))],
                   now=TIP + timedelta(hours=3))
    final = read_snapshot(ledger, now=TIP + timedelta(hours=3))
    item, = settle(final)
    assert (item.kind, item.final_total, item.result, item.profit) == ("graded", 222, "WIN", pytest.approx(0.85))


def test_market_step_without_a_market_sheet_refreshes_exports_and_keeps_issues(tmp_path):
    output = tmp_path / "exports" / "current"
    output.mkdir(parents=True)
    ledger = output / "forecast_ledger.sqlite3"
    settle_results(ledger, observations=[_observation()], now=SEEN)
    _issue(ledger, ISSUE)
    moment = ISSUE + timedelta(minutes=5)
    payload = {"settings": MarketSettings(), "entries": [_entry(218.5), _entry(219.5, fixture_id="bdl:404")]}
    v41_market.market_step(tmp_path, output, payload, now=moment)
    issues = (output / v41_market.ISSUES_FILE).read_bytes()
    for name in (v41_market.JOURNAL_FILE, v41_market.FIXTURES_FILE, v41_market.EVALUATION_FILE):
        (output / name).write_text("stale\n", encoding="utf-8")

    result = v41_market.market_step(tmp_path, output, None, now=moment + timedelta(minutes=5))
    assert result == {"market_lines_recorded": 0, "market_lines_repaired": 0, "market_lines_repriced": 0,
                      "market_lines_stored": 1,
                      "settled_market_lines": 0, "stale_market_lines": 0,
                      "closing_lines_stored": 0, "clv_lines_scored": 0}
    assert (output / v41_market.ISSUES_FILE).read_bytes() == issues
    with (output / v41_market.JOURNAL_FILE).open(encoding="utf-8", newline="") as stream:
        journal, = csv.DictReader(stream)
    assert journal["line"] == "218.5"
    for name in (v41_market.FIXTURES_FILE, v41_market.EVALUATION_FILE):
        assert (output / name).read_text(encoding="utf-8") != "stale\n"
    assert len(read_snapshot(ledger, now=moment).market_lines) == 1


def _window_fixture(fixture_id, game_date, tipoff, **extra):
    return {"fixture_id": fixture_id, "game_date": game_date, "away_team_id": "AAA", "home_team_id": "BBB",
            "tipoff_utc": tipoff, "fixture_state": "scheduled", "stage": "regular", "neutral_site": False, **extra}


# Fictional slate. On 15 December 10:00 UTC it is 05:00 in New York, so the current NBA date is 15 December.
WINDOW_NOW = datetime(2026, 12, 15, 10, tzinfo=UTC)
WINDOW_FIXTURES = [
    _window_fixture("w-late", "2026-12-14", "2026-12-15T03:30:00Z"),  # an earlier NBA date: hidden
    _window_fixture("w-next", "2026-12-17", "2026-12-18T00:30:00Z"),  # no games on 16 December
    _window_fixture("w-0100", "2026-12-15", "2026-12-16T00:00:00Z"),  # 01:00 in Poland, same slate
    _window_fixture("w-2300", "2026-12-15", "2026-12-15T22:00:00Z"),  # 23:00 in Poland
    _window_fixture("w-after", "2026-12-18", "2026-12-19T00:00:00Z"),
    _window_fixture("w-early", "2026-12-14", "2026-12-15T00:00:00Z"),
]


def test_input_window_lists_the_current_nba_date_and_tomorrow_by_tipoff():
    snapshot = LedgerSnapshot([], [], WINDOW_FIXTURES, [])

    def shown(now):
        return [row["fixture_id"] for row in v41_market.fixture_rows(snapshot, now=now)]

    assert shown(WINDOW_NOW) == ["w-2300", "w-0100"]
    # After the last game of the slate has started, the slate stays until the NBA date changes in New York.
    assert shown(datetime(2026, 12, 16, 4, 59, tzinfo=UTC)) == ["w-2300", "w-0100"]
    # Tomorrow's games are listed when the journal holds them, after a run with -GameDate set to tomorrow.
    assert shown(datetime(2026, 12, 16, 15, tzinfo=UTC)) == ["w-next"]
    assert shown(datetime(2026, 12, 17, 15, tzinfo=UTC)) == ["w-next", "w-after"]


def test_input_window_uses_the_league_date_when_a_fixture_has_no_game_date():
    undated = _window_fixture("w-undated", "", "2026-12-16T00:00:00Z")
    assert v41_market.nba_date(undated) == "2026-12-15"
    assert v41_market.input_dates(WINDOW_NOW) == {"2026-12-15", "2026-12-16"}
    assert v41_market.input_dates(datetime(2026, 12, 15, 4, 59, tzinfo=UTC)) == {"2026-12-14", "2026-12-15"}


def test_market_step_lists_the_same_dates_whatever_the_saved_settings(tmp_path):
    output = tmp_path / "exports" / "current"
    output.mkdir(parents=True)
    ledger = output / "forecast_ledger.sqlite3"
    settle_results(ledger, observations=[_observation()], now=SEEN)
    same_day = SEEN + timedelta(hours=1)
    next_day = datetime(2026, 12, 2, 6, tzinfo=UTC)  # 01:00 in New York: the fixture's NBA date has passed

    def shown(market, moment):
        v41_market.market_step(tmp_path, output, market, now=moment)
        with (output / v41_market.FIXTURES_FILE).open(encoding="utf-8", newline="") as stream:
            return [row["fixture_id"] for row in csv.DictReader(stream)]

    assert shown({"settings": MarketSettings(), "entries": []}, same_day) == [FIXTURE.game_id]
    assert shown({"error": "Market settings: bad", "entries": []}, same_day) == [FIXTURE.game_id]
    assert shown(None, same_day) == [FIXTURE.game_id]
    assert shown({"settings": MarketSettings(), "entries": []}, next_day) == []
