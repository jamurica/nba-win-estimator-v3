"""Robust pricing in stored signals: both methods, repriced revisions and the evaluation by method."""

import csv
from datetime import UTC, datetime, timedelta

import pytest
import test_q1_market as q1_case
import test_v41_market as market_case
from q1_synthetic import ISSUE as Q1_ISSUE
from q1_synthetic import MAIN, entry

from nba_win_estimator import bias_pricing, q1_market, v41_market
from nba_win_estimator.bias_pricing import METHOD, PREVIOUS_METHOD, Prior, season_priors
from nba_win_estimator.forecast_ledger import fingerprint
from nba_win_estimator.q1_market import Q1Settings, q1_settings, settle_q1
from nba_win_estimator.v41_market import (
    MarketSettings,
    evaluation_rows,
    market_settings,
    settle,
)

AS_OF = datetime(2026, 12, 12, tzinfo=UTC)
ROBUST_LABEL, PREVIOUS_LABEL = "Robust bias v1", "Calibration median"
NEW_FIELDS = ("method", "bias", "shadow", "ev_robust", "fair_edge")


def _old_payload(signal):
    """A signal as stored before the robust method existed."""
    body = {key: value for key, value in signal.items() if key not in (*NEW_FIELDS, "signal_id")}
    if body.get("markets"):
        body["markets"] = {name: priced and {key: value for key, value in priced.items() if key not in NEW_FIELDS}
                           for name, priced in body["markets"].items()}
    return {**body, "signal_id": fingerprint(body)}


@pytest.fixture
def old_method(monkeypatch):
    """Price with the method of earlier versions until ``undo`` is called."""
    for module, name in ((v41_market, "price_line"), (q1_market, "price_input")):
        current = getattr(module, name)
        monkeypatch.setattr(module, name,
                            lambda *args, _price=current, **options: _old_payload(_price(*args, **options)))
    return monkeypatch


# --- Full-game lines ---------------------------------------------------------------------------------------------


def test_a_priced_line_stores_both_methods_and_the_bias_behind_the_tier(tmp_path):
    ledger = market_case._journal(tmp_path)
    moment = market_case.ISSUE + timedelta(minutes=5)
    snapshot, _ = market_case._import(ledger, [market_case._entry(218.5)], moment)
    signal, = snapshot.market_signals
    prior = season_priors()[("ensemble", "total")]
    bias, shadow = signal["bias"], signal["shadow"]
    assert (signal["method"], shadow["method"]) == (METHOD, PREVIOUS_METHOD)
    assert (bias["b_hat"], bias["tau"], bias["current_games"]) == (prior.mean, prior.tau, 0)
    assert bias["note"].startswith("Current bias missing: 0 of 30 settled games")
    assert signal["fair_edge"] == pytest.approx(signal["fair_line"] - 218.5)
    assert signal["ev_robust"] < signal["ev"]
    # The tier follows the robust EV; the shadow keeps the earlier result, with its own tier.
    assert (signal["tier"], shadow["tier"]) == ("PASS", "A")
    assert shadow["p_over"] == 12.5 / 22 and shadow["side"] == "OVER"
    assert signal["thresholds"]["bias_min_games"] == 30 and signal["thresholds"]["credible_level"] == 0.9
    v41_market.write_market_views(tmp_path, snapshot, now=moment, load=market_case.loader())
    with (tmp_path / v41_market.JOURNAL_FILE).open(encoding="utf-8", newline="") as stream:
        row, = csv.DictReader(stream)
    assert (row["method"], row["shadow_method"], row["shadow_tier"]) == (ROBUST_LABEL, PREVIOUS_LABEL, "A")
    assert float(row["bias"]) == prior.mean and float(row["ev_robust"]) == signal["ev_robust"]
    fields = v41_market.daily_market_fields(snapshot)[market_case.FIXTURE.game_id]
    assert set(fields) == set(v41_market.MARKET_COLUMNS)
    assert (fields["market_method"], fields["market_bias_note"]) == (ROBUST_LABEL, bias["note"])


def test_the_grade_follows_the_careful_expected_value(tmp_path, monkeypatch):
    """The bias is zero on average but uncertain: the average EV says A, the careful EV of the same price does not."""
    priors = {key: Prior(0.0, 2.5, 0.0, 7) for key in season_priors()}
    monkeypatch.setattr(bias_pricing, "season_priors", lambda: priors)
    snapshot, _ = market_case._import(market_case._journal(tmp_path), [market_case._entry(217.5)],
                                      market_case.ISSUE + timedelta(minutes=5))
    signal, = snapshot.market_signals
    assert signal["ev"] > signal["thresholds"]["a_ev"] and signal["ev_robust"] < signal["thresholds"]["b_ev"]
    assert signal["tier"] == "PASS"


def test_an_unchanged_line_with_the_earlier_method_is_repriced_once(tmp_path, old_method):
    ledger = market_case._journal(tmp_path)

    def typed(minutes):
        return market_case._import(ledger, [market_case._entry(218.5)], market_case.ISSUE + timedelta(minutes=minutes))

    snapshot, _ = typed(5)
    earlier, = snapshot.market_signals
    assert "method" not in earlier and earlier["tier"]
    # Reading an earlier signal shows the method it was priced with and no bias.
    shown = v41_market.journal_rows(settle(snapshot))[0]
    assert (shown["method"], shown["bias"], shown["ev_robust"]) == (PREVIOUS_LABEL, None, None)
    old_method.undo()
    snapshot, report = typed(6)
    assert (report.recorded, report.repriced, report.repaired) == (1, 1, 0)
    assert [(row["revision"], row["reason"]) for row in snapshot.market_lines] == [(1, "new"), (2, "repriced")]
    assert snapshot.market_signals[0] == earlier and snapshot.market_signals[1]["method"] == METHOD
    assert snapshot.market_signals[1]["line_id"] == snapshot.market_lines[1]["line_id"]
    assert [item.kind for item in settle(snapshot)] == ["superseded", "pending"]
    _, report = typed(7)
    assert (report.recorded, report.unchanged, report.repriced) == (0, 1, 0)


def test_a_line_is_not_repriced_after_tipoff(tmp_path, old_method):
    ledger = market_case._journal(tmp_path)
    market_case._import(ledger, [market_case._entry(218.5)], market_case.ISSUE + timedelta(minutes=5))
    old_method.undo()
    snapshot, report = market_case._import(ledger, [market_case._entry(218.5)], market_case.TIP)
    assert (report.recorded, report.unchanged, len(snapshot.market_lines)) == (0, 1, 1)


def test_both_methods_are_graded_on_the_same_lines():
    snapshot = market_case._synthetic([("A", "OVER", 210.5, 215, False), ("B", "UNDER", 210.5, 215, False),
                                       ("PASS", "OVER", 210.5, 205, False), ("A", "OVER", 210.5, None, False)])
    for index, (side, tier) in enumerate((("UNDER", "A"), ("UNDER", "PASS"), ("UNDER", "A"))):
        # The last line was priced before the second method existed and enters only the recorded rows.
        snapshot.market_signals[index].update(method=METHOD, shadow={
            "method": PREVIOUS_METHOD, "side": side, "tier": tier, "p_over": 0.4, "p_under": 0.6, "p_push": 0.0})
    rows = {(row["method"], row["window"], row["segment"]): row
            for row in evaluation_rows(settle(snapshot), as_of=AS_OF)}
    recorded, robust, previous = (rows[(name, "all", "All lines")]
                                  for name in ("As recorded", ROBUST_LABEL, PREVIOUS_LABEL))
    assert (recorded["lines"], robust["lines"], previous["lines"]) == (4, 3, 3)
    assert (robust["wins"], robust["losses"]) == (1, 2) and (previous["wins"], previous["losses"]) == (1, 2)
    assert robust["profit_units"] == pytest.approx(0.85 - 2)
    assert [rows[(name, "all", "A")]["settled"] for name in (ROBUST_LABEL, PREVIOUS_LABEL)] == [1, 2]
    assert rows[(PREVIOUS_LABEL, "all", "A")]["wins"] == 1 and rows[(ROBUST_LABEL, "all", "A")]["wins"] == 1
    assert (ROBUST_LABEL, "last_30", "A") not in rows
    for row in snapshot.market_signals:
        row.pop("shadow", None)
    assert {row["method"] for row in evaluation_rows(settle(snapshot), as_of=AS_OF)} == {"As recorded"}


def test_the_ladder_uses_the_bias_and_the_settings(tmp_path, monkeypatch):
    ledger = market_case._journal(tmp_path)
    moment = market_case.ISSUE + timedelta(minutes=5)
    load = market_case.loader(**{market_case.VERSION: market_case.Artifact()})
    snapshot, _ = market_case._import(ledger, [market_case._entry(218.5)], moment)
    priors = {key: Prior(-3.0, 0.0, 0.0, 7) for key in season_priors()}
    monkeypatch.setattr(bias_pricing, "season_priors", lambda: priors)
    ladder = v41_market.ladder_rows(snapshot, now=moment, load=load)
    assert ladder[3]["fair_line"] == pytest.approx(217.0) and ladder[3]["line"] == 217.0
    assert ladder[3]["p_over"] == pytest.approx(10.5 / 22)

    asked = []
    real = v41_market.BiasBook
    monkeypatch.setattr(v41_market, "BiasBook", lambda *args, **options: (asked.append(options), real(*args, **options))[1])
    v41_market.write_market_views(tmp_path, snapshot, now=moment, load=load,
                                  settings=MarketSettings(bias_min_games=77, credible_level=0.75))
    assert asked and all((options["min_games"], options["level"]) == (77, 0.75) for options in asked)


def test_bias_settings_reach_both_products():
    assert (MarketSettings().bias_min_games, MarketSettings().credible_level) == (30, 0.9)
    assert market_settings({"bias_min_games": 40, "credible_level": 0.8}).credible_level == 0.8
    assert q1_settings({"bias_min_games": 40, "credible_level": 0.8}).bias_min_games == 40
    with pytest.raises(ValueError, match="Market minimum games"):
        market_settings({"bias_min_games": 5})
    with pytest.raises(ValueError, match="Q1 credible level"):
        q1_settings({"credible_level": 1})


# --- Q1 lines ----------------------------------------------------------------------------------------------------


def _q1_typed(ledger, minutes, **values):
    values = values or {"home_missing": 0, "away_missing": 0, "total_line": 50.5, "home_line": 27.5}
    return q1_market.import_q1_inputs(ledger, [entry(MAIN, **values)], Q1Settings(), load=q1_case.load,
                                      now=Q1_ISSUE + timedelta(minutes=minutes))


def test_q1_markets_store_both_methods_and_their_own_bias(tmp_path):
    ledger = q1_case._issued(tmp_path)
    snapshot, _ = _q1_typed(ledger, 5)
    signal, = snapshot.q1_signals
    for target in ("total", "home"):
        priced = signal["markets"][target]
        assert priced["bias"]["b_hat"] == season_priors()[("q1/ensemble/b0_offsets", target)].mean
        assert priced["shadow"]["method"] == PREVIOUS_METHOD and priced["ev_robust"] < priced["ev"]
    assert signal["method"] == METHOD and signal["markets"]["away"] is None
    row, = q1_market.journal_rows(settle_q1(snapshot))
    assert set(row) <= set(q1_market.JOURNAL_COLUMNS)
    assert (row["pricing_method"], row["shadow_method"]) == (ROBUST_LABEL, PREVIOUS_LABEL)
    assert row["total_bias"] == signal["markets"]["total"]["bias"]["b_hat"] and row["away_bias"] is None
    assert row["bias_note"].startswith("Current bias missing")
    shown = q1_market.forecast_rows(snapshot, settle_q1(snapshot), {}, now=Q1_ISSUE + timedelta(minutes=6))
    game = next(item for item in shown if item.get("fixture_id") == MAIN.game_id)
    assert game["total_ev_robust"] == signal["markets"]["total"]["ev_robust"]


def test_q1_inputs_with_the_earlier_method_are_repriced_once(tmp_path, old_method):
    ledger = q1_case._issued(tmp_path)
    snapshot, _ = _q1_typed(ledger, 5)
    earlier, = snapshot.q1_signals
    assert "method" not in earlier["markets"]["total"]
    shown, = q1_market.journal_rows(settle_q1(snapshot))
    assert (shown["pricing_method"], shown["shadow_method"], shown["total_bias"]) == (PREVIOUS_LABEL, None, None)
    old_method.undo()
    snapshot, report = _q1_typed(ledger, 6)
    assert (report.recorded, report.repriced, report.repaired) == (1, 1, 0)
    assert [row["reason"] for row in snapshot.q1_inputs] == ["new", "repriced"]
    assert snapshot.q1_signals[0] == earlier and snapshot.q1_signals[1]["method"] == METHOD
    _, report = _q1_typed(ledger, 7)
    assert (report.recorded, report.unchanged) == (0, 1)


def test_q1_flags_without_lines_have_nothing_to_reprice(tmp_path, old_method):
    ledger = q1_case._issued(tmp_path)
    _q1_typed(ledger, 5, home_missing=0, away_missing=0)
    old_method.undo()
    _, report = _q1_typed(ledger, 6, home_missing=0, away_missing=0)
    assert (report.recorded, report.unchanged, report.repriced) == (0, 1, 0)


def test_q1_methods_are_graded_on_the_same_lines(tmp_path):
    ledger = q1_case._issued(tmp_path)
    _q1_typed(ledger, 5)
    settled = settle_q1(q1_case._settled(ledger))
    # Give the shadow the other side of the total line: it loses where the recorded side wins.
    total = settled[0].signal["markets"]["total"]
    other = "UNDER" if total["side"] == "OVER" else "OVER"
    total["shadow"].update(side=other, tier="A")
    rows = {(row["method"], row["market"], row["flag_group"], row["segment"]): row
            for row in q1_market.market_evaluation_rows(settled, as_of=AS_OF) if row["window"] == "all"}
    robust, previous = (rows[(name, "Total", "All", "All lines")] for name in (ROBUST_LABEL, PREVIOUS_LABEL))
    assert (robust["settled"], previous["settled"]) == (1, 1)
    assert robust["wins"] + previous["wins"] == 1 and previous["losses"] == robust["wins"]
    assert rows[(PREVIOUS_LABEL, "Total", "All", "A")]["settled"] == 1
    assert (ROBUST_LABEL, "Total", "0/0", "A") not in rows
    assert rows[("As recorded", "All", "All", "All lines")]["lines"] == 2
