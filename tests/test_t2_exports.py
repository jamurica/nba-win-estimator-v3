"""T2 shrink to line at export time: stored signals, existing exports and the closing-line value stay unchanged."""

import csv
import hashlib
import math
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
import test_v41_market as market_case
from test_v41_market import (
    ISSUE,
    TIP,
    VERSION,
    Artifact,
    _entry,
    _import,
    _journal,
    _observation,
    loader,
)

from nba_win_estimator import closing_lines, v41_market
from nba_win_estimator.forecast_ledger import (
    LedgerSnapshot,
    fingerprint,
    read_snapshot,
    settle_results,
)
from nba_win_estimator.total_shrink import REFIT_DUE, ShrinkSetting, setting
from nba_win_estimator.v41_market import (
    ARTIFACT_UNAVAILABLE,
    PRICED,
    T2Pricer,
    evaluation_rows,
    ladder_rows,
    settle,
    t2_evaluation_rows,
    t2_ladder_rows,
    t2_rows,
    write_market_views,
)

pytestmark = pytest.mark.usefixtures("certain_bias")

# Computed at 00be959, before T2 existed, with the same three imports. A change to how lines are priced or stored
# changes these identifiers.
GOLDEN_SIGNAL_IDS = (
    "f7d399b12358b208461bd3aef080f4b408e2fbd984460c6a5341e2c241da167b",
    "ab2a4a12707fd4f03c708fa19bb161b57c7ea003415079d0620b17202a045459",
    "78be71c6acda77076bc50c0dde29d692fd3e2dedc066cc0706d8915d040f1e56",
)
GOLDEN_FINGERPRINTS = (
    "f59bafbe4e65cd05a8bc757f87adf5e8fd1544ed4c85b5ed3681a6878c9dd17b",
    "73ae6d488390a66ad7180a877342e4f70eef44bb2af0807840d6e76831ea0e8b",
    "0a49ea96a116dbbb00b133695cc0451b11af0dcb0142a7d374675cf5e868ce77",
)
SIGNAL_KEYS = {
    "agree_count", "artifact_schema", "bias", "component_p_over", "computed_at_utc", "edge_pts",
    "ensemble_model_version", "ensemble_total", "ev", "ev_over", "ev_robust", "ev_under", "fair_edge", "fair_line",
    "fixture_id", "forecast_generated_at_utc", "forecast_id", "line_id", "method", "min_odds", "model_range",
    "p_over", "p_push", "p_under", "shadow", "side", "signal_id", "status", "thresholds", "tier", "tier_reason",
    "totals", "weighted_components",
}
T2_FILES = (v41_market.T2_FILE, v41_market.T2_EVALUATION_FILE, v41_market.LADDER_T2_FILE)


def _three_lines(tmp_path):
    ledger = _journal(tmp_path)
    load = loader(**{VERSION: Artifact()})
    for minutes, line in ((10, 218.5), (20, 222.0), (30, 214.5)):
        _import(ledger, [_entry(line)], ISSUE + timedelta(minutes=minutes), load=load)
    return ledger, load


def _read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def test_stored_signals_match_the_golden_identifiers(tmp_path):
    ledger, _ = _three_lines(tmp_path)
    signals = read_snapshot(ledger, now=ISSUE + timedelta(minutes=40)).market_signals
    assert tuple(signal["signal_id"] for signal in signals) == GOLDEN_SIGNAL_IDS
    assert tuple(fingerprint(signal) for signal in signals) == GOLDEN_FINGERPRINTS
    assert all(set(signal) == SIGNAL_KEYS and signal["tier"] == "A" for signal in signals)


def test_t2_price_of_a_stored_line():
    # Residuals -10..10 (median 0), ensemble 220, line 218.5, w 0.03: the centre is 218.545, so 11 of 21 are over.
    snapshot = market_case._synthetic([("A", "OVER", 218.5, 222, False)])
    signal = {**snapshot.market_signals[0], "ensemble_total": 220.0, "ensemble_model_version": VERSION}
    item, = settle(LedgerSnapshot([], snapshot.results, [], [], snapshot.market_lines, [signal]))
    row, = t2_rows([item], T2Pricer(loader(**{VERSION: Artifact()})))
    assert (row["t2_status"], row["shown"], row["outcome"], row["final_total"]) == (PRICED, "Yes", "OVER", 222)
    assert (row["p_over"], row["p_under"], row["p_push"]) == pytest.approx((11.5 / 22, 10.5 / 22, 0.0))
    assert row["fair_odds_over"] == pytest.approx(22 / 11.5) and row["fair_odds_under"] == pytest.approx(22 / 10.5)
    assert row["fair_line"] == pytest.approx(218.545) and row["w"] == setting().w == 0.03
    assert row["method"] == "T2 shrink to line" and row["refit_note"] == ""
    assert "side" not in row and "tier" not in row and "ev" not in row


def test_t2_needs_a_stored_price_and_the_artifact():
    snapshot = market_case._synthetic([("A", "OVER", 218.5, None, False), ("PASS", None, 210.5, None, False)])
    items = settle(snapshot)  # The synthetic signals name no ensemble version: the artifact cannot be loaded.
    rows = {row["line_id"]: row for row in t2_rows(items, T2Pricer(loader(**{VERSION: Artifact()})))}
    assert rows["line0"]["t2_status"] == ARTIFACT_UNAVAILABLE and rows["line0"].get("p_over") is None
    assert rows["line1"]["t2_status"] == v41_market.NO_FORECAST and rows["line1"].get("p_over") is None


def test_refit_due_after_the_fitted_season():
    snapshot = market_case._synthetic([("A", "OVER", 218.5, None, False)])
    signal = {**snapshot.market_signals[0], "ensemble_model_version": VERSION}
    item, = settle(LedgerSnapshot([], [], [], [], snapshot.market_lines, [signal]))
    earlier = ShrinkSetting(0.03, 2026, "T2 shrink to line", "shrink-to-line-v1")
    row, = t2_rows([item], T2Pricer(loader(**{VERSION: Artifact()}), earlier))
    assert row["refit_note"] == REFIT_DUE.format(season="2025-26") and row["w"] == 0.03


def test_t2_ladder_centres_on_the_stored_line_and_the_model_ladder_is_unchanged(tmp_path):
    ledger = _journal(tmp_path)
    load = loader(**{VERSION: Artifact()})
    moment = ISSUE + timedelta(minutes=15)
    before = read_snapshot(ledger, now=moment)
    assert not t2_ladder_rows(before, settle(before), T2Pricer(load), now=moment)  # No line stored: no T2 ladder.
    _import(ledger, [_entry(218.5)], ISSUE + timedelta(minutes=10), load=load)
    snapshot = read_snapshot(ledger, now=moment)
    settled = settle(snapshot)
    pricer = T2Pricer(load)
    ladder = t2_ladder_rows(snapshot, settled, pricer, now=moment)
    assert [row["line"] for row in ladder] == [212.5, 214.5, 216.5, 218.5, 220.5, 222.5, 224.5]
    assert {row["main_line"] for row in ladder} == {218.5}
    shown = next(row for row in t2_rows(settled, pricer) if row["shown"] == "Yes")
    middle = ladder[3]
    for key in ("p_over", "p_under", "p_push", "fair_odds_over", "fair_odds_under", "fair_line"):
        assert middle[key] == shown[key]
    assert [row["p_over"] for row in ladder] == sorted((row["p_over"] for row in ladder), reverse=True)
    assert not t2_ladder_rows(snapshot, settled, pricer, now=TIP)

    write_market_views(tmp_path, snapshot, now=moment, load=load)
    model = _read(tmp_path / v41_market.LADDER_FILE)
    assert list(model[0]) == list(v41_market.LADDER_COLUMNS) and "basis" not in model[0]
    assert len(model) == len(ladder_rows(snapshot, now=moment, load=load))
    assert len(_read(tmp_path / v41_market.LADDER_T2_FILE)) == 7


def test_t2_skips_another_artifact_and_a_moved_fixture(tmp_path):
    ledger = _journal(tmp_path)
    load = loader(**{VERSION: Artifact()})
    moment = ISSUE + timedelta(minutes=15)
    _import(ledger, [_entry(218.5)], ISSUE + timedelta(minutes=10), load=load)
    snapshot = read_snapshot(ledger, now=moment)
    settled = settle(snapshot)
    signal = settled[0].signal
    other = T2Pricer(load, hashes={signal["forecast_id"]: "0" * 64})  # Same version name, other parameters.
    assert other.price(settled[0].line, signal) == (ARTIFACT_UNAVAILABLE, None)
    stored = {row["forecast_id"]: row["model_parameters_sha256"] for row in snapshot.forecasts}
    assert T2Pricer(load, hashes=stored).price(settled[0].line, signal)[0] == PRICED
    moved = [replace(item, kind="identity") for item in settled]
    assert t2_ladder_rows(snapshot, settled, T2Pricer(load), now=moment)
    assert not t2_ladder_rows(snapshot, moved, T2Pricer(load), now=moment)


def test_a_t2_error_never_blocks_the_other_exports(tmp_path, monkeypatch):
    ledger, load = _clv_journal(tmp_path)
    moment = TIP + timedelta(hours=4)
    snapshot = read_snapshot(ledger, now=moment)
    expected = tmp_path / "expected"
    expected.mkdir()
    counts = write_market_views(expected, snapshot, now=moment, load=load)

    def fail(*args, **kwargs):
        raise ValueError("no residuals")

    monkeypatch.setattr(v41_market, "write_t2_views", fail)
    failed = tmp_path / "failed"
    failed.mkdir()
    result = write_market_views(failed, snapshot, now=moment, load=load)
    assert result == {**counts, "t2_error": "The T2 prices were not exported. no residuals"}
    for name in T2_FILES:
        assert (failed / name).read_text(encoding="utf-8").count("\n") == 1  # The header only.
    for path in expected.iterdir():
        if path.name not in T2_FILES:
            assert (failed / path.name).read_bytes() == path.read_bytes(), path.name


def test_t2_evaluation_scores_the_same_lines_as_the_stored_price():
    games = [("A", "OVER", 210.5, 215 if index % 3 else 205, False) for index in range(40)]
    games += [("B", "UNDER", 210.0, 210, False), ("PASS", None, 210.5, 230, False)]
    snapshot = market_case._synthetic(games)
    signals = [{**signal, "ensemble_model_version": VERSION} for signal in snapshot.market_signals]
    settled = settle(replace(snapshot, market_signals=signals))
    as_of = datetime(2026, 12, 12, tzinfo=UTC)
    stored = next(row for row in evaluation_rows(settled, as_of=as_of)
                  if (row["method"], row["window"], row["segment"]) == ("As recorded", "all", "All lines"))
    rows = {row["window"]: row for row in t2_evaluation_rows(settled, T2Pricer(loader(**{VERSION: Artifact()})),
                                                             as_of=as_of)}
    every = rows["all"]
    assert every["probability_games"] == stored["probability_games"] == 40
    assert every["t0_brier_over"] == pytest.approx(stored["brier_over"])
    assert every["t0_log_loss_over"] == pytest.approx(stored["log_loss_over"])
    assert (every["brier_baseline"], every["log_loss_baseline"]) == (0.25, pytest.approx(math.log(2)))
    # Forecast 213.5 on line 210.5 with w 0.03: centre 210.59, so the 11 residuals above -0.09 are over.
    p = 11.5 / 22
    over = sum(1 for index in range(40) if index % 3)
    assert every["t2_brier_over"] == pytest.approx((over * (1 - p) ** 2 + (40 - over) * p ** 2) / 40)
    assert every["t2_log_loss_over"] == pytest.approx(-(over * math.log(p) + (40 - over) * math.log(1 - p)) / 40)
    assert rows["last_30"]["probability_games"] == 30 and rows["last_100"]["sample_note"].endswith("(40/100)")


def _clv_journal(tmp_path):
    """Three stored revisions, a closing line and the final: every market and closing-line export has rows."""
    ledger, load = _three_lines(tmp_path)
    closing_lines.import_closing_lines(ledger, [{**_entry(None), "market": "total", "line": 216.5}],
                                       now=TIP + timedelta(minutes=5))
    settle_results(ledger, observations=[_observation(TIP + timedelta(hours=3), "final", (112, 110))],
                   now=TIP + timedelta(hours=3))
    return ledger, load


def test_existing_exports_and_the_journal_are_identical_with_and_without_t2(tmp_path, monkeypatch):
    ledger, load = _clv_journal(tmp_path)
    digest = hashlib.sha256(ledger.read_bytes()).hexdigest()
    moment = TIP + timedelta(hours=4)
    snapshot = read_snapshot(ledger, now=moment)
    with_t2, without = tmp_path / "with", tmp_path / "without"
    with_t2.mkdir()
    without.mkdir()
    counts = write_market_views(with_t2, snapshot, now=moment, load=load)
    monkeypatch.setattr(v41_market, "write_t2_views", lambda *args, **kwargs: None)
    assert write_market_views(without, snapshot, now=moment, load=load) == counts
    names = sorted(path.name for path in without.iterdir())
    assert names and sorted(path.name for path in with_t2.iterdir()) == sorted((*names, *T2_FILES))
    for name in names:
        assert (with_t2 / name).read_bytes() == (without / name).read_bytes(), name
    assert _read(without / closing_lines.LINES_FILE) and _read(without / v41_market.JOURNAL_FILE)
    assert hashlib.sha256(ledger.read_bytes()).hexdigest() == digest
    assert counts["clv_lines_scored"] == 1
    graded = [row for row in _read(with_t2 / v41_market.T2_FILE) if row["shown"] == "Yes"]
    assert len(graded) == 1 and graded[0]["outcome"] == "OVER" and graded[0]["line"] == "214.5"
