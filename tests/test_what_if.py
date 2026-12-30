"""What if: the stored price comes back at its own line and odds, other values use the same functions, nothing is saved."""

from datetime import timedelta

import pytest
import test_v41_market as market_case
from test_player_status import (
    MODEL,
    UNCERTAIN,
    _import,
    _issued,
    _signal,
    _typed,
    player,
)

from nba_win_estimator import v41_market, what_if
from nba_win_estimator.app import why
from nba_win_estimator.what_if import FULL, TrialError

FIELDS = ("p_over", "p_under", "side", "ev", "ev_robust", "tier", "tier_reason")


def _full(tmp_path):
    ledger = market_case._journal(tmp_path)
    snapshot, _ = market_case._import(ledger, [market_case._entry(218.5)], market_case.ISSUE + timedelta(minutes=5))
    return ledger, snapshot.market_signals[0], what_if.full_base(ledger, market_case.FIXTURE.game_id, 218.5, market_case.loader(
        **{market_case.VERSION: market_case.Artifact()}))


def test_the_stored_total_comes_back_at_its_own_line_and_odds(tmp_path):
    ledger, signal, base = _full(tmp_path)
    before = ledger.read_bytes()
    price = what_if.try_line(base, base.line, what_if.stored_odds(base))
    assert {name: price[name] for name in FIELDS} == {name: signal[name] for name in FIELDS}
    assert ledger.read_bytes() == before


def test_another_line_and_other_odds_move_the_price_the_right_way(tmp_path):
    ledger, signal, base = _full(tmp_path)
    lower, higher = what_if.try_line(base, 214.5, 1.85), what_if.try_line(base, 222.5, 1.85)
    assert lower["p_over"] > signal["p_over"] > higher["p_over"]
    better = what_if.try_line(base, 218.5, 2.4)
    assert better["ev_robust"] > signal["ev_robust"] and better["p_over"] == signal["p_over"]
    # The same functions as the stored price: a line typed there gives the same answer.
    snapshot, _ = market_case._import(ledger, [market_case._entry(214.5)], market_case.ISSUE + timedelta(minutes=9))
    stored = snapshot.market_signals[-1]
    assert stored["p_over"] == lower["p_over"] and stored["ev_robust"] == lower["ev_robust"] and stored["tier"] == lower["tier"]


@pytest.mark.parametrize(("line", "odds"), [(None, 1.85), (218.3, 1.85), (20, 1.85), (218.5, 1.0), (218.5, "x")])
def test_a_wrong_value_is_refused_in_words(tmp_path, line, odds):
    with pytest.raises(TrialError):
        what_if.try_line(_full(tmp_path)[2], line, odds)


def test_no_stored_price_means_no_trial(tmp_path):
    ledger = market_case._journal(tmp_path)
    with pytest.raises(TrialError, match="no stored price"):
        what_if.full_base(ledger, market_case.FIXTURE.game_id, 218.5, market_case.loader())
    assert what_if.q1_bases(ledger, market_case.FIXTURE.game_id, lambda _: MODEL) == {}
    assert what_if.q1_bases(tmp_path / "none.sqlite3", "x", lambda _: MODEL) == {}


@pytest.mark.parametrize("home", [(), (player("a", UNCERTAIN),)])
def test_a_q1_price_keeps_its_possible_lineups(tmp_path, home):
    ledger = _issued(tmp_path)
    _import(ledger, _typed(home=list(home)))
    stored = _signal(ledger)
    bases = what_if.q1_bases(ledger, stored["fixture_id"], lambda _: MODEL)
    assert set(bases) == {"total", "home", "away"} and (len(stored.get("cases") or ()) > 1) == bool(home)
    for market, base in bases.items():
        price, own = what_if.try_line(base, base.line, what_if.stored_odds(base)), stored["markets"][market]
        assert {name: price[name] for name in FIELDS} == {name: own[name] for name in FIELDS}
        assert what_if.try_line(base, base.line + 3, base.odds_over)["p_over"] < own["p_over"]


def test_the_demo_trial_is_the_stored_price_at_its_own_values():
    stored = {"line": 224.5, "odds": 1.85, "p_over": 0.6, "p_under": 0.4, "ev": 0.11, "ev_robust": 0.09, "side": "OVER", "tier": "A",
              "tier_reason": "Demo reason"}
    assert why.demo_trial(FULL, stored, 224.5, 1.85) == stored
    moved = why.demo_trial(FULL, stored, 230.5, 1.85)
    assert moved["side"] == "UNDER" and moved["p_over"] == pytest.approx(0.4)
    back = {**stored, "tier": "PASS", "tier_reason": "Demo player returns after 24 missed games"}
    assert why.demo_trial("total", back, 220.5, 1.85)["tier"] == "PASS"
    assert v41_market.PRICED == "Priced"
