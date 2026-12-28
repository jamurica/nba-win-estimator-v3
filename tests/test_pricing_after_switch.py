"""After an activation or a rollback only the newest forecast of the Active ensemble prices a new line (N22, N25)."""

import csv
from dataclasses import replace
from datetime import timedelta

import pytest
import q1_synthetic as q1
import test_v41_market as total
from test_ensemble_gate import DAY, FIRST, LEGACY, NOW, PASSED
from test_ensemble_gate import registry as registry  # noqa: F401 (pytest fixture)
from test_player_status import OUT, UNCERTAIN, player

from nba_win_estimator import model_registry, q1_live, q1_market, v41_market
from nba_win_estimator.forecast_ledger import read_snapshot
from nba_win_estimator.model_registry import (
    activate_ensemble,
    pricing_base,
    record_gate_verdict,
    rollback_active_ensemble,
)
from nba_win_estimator.q1_operational import Q1Model
from nba_win_estimator.v41_market import MarketSettings

pytestmark = pytest.mark.usefixtures("certain_bias")
OLD, NEW = total.VERSION, "v40-ensemble-20260218-bbbbbbbbbbbbbbbb"
MINUTE = timedelta(minutes=1)


def test_the_rule_starts_with_the_first_decision_and_follows_the_active_ensemble(registry):  # noqa: F811
    moment = NOW + timedelta(days=10)
    registry.add(FIRST, NOW)
    registry.bases.update({FIRST: ["q1-first"], LEGACY: ["q1-legacy"]})
    record_gate_verdict(registry.path, DAY, FIRST, PASSED, as_of=moment)
    assert pricing_base(registry.path, DAY, as_of=moment) is None  # Before a decision nothing changes.
    activate_ensemble(registry.path, FIRST, DAY, approved=True, reason="Passed", as_of=moment)
    assert pricing_base(registry.path, DAY, as_of=moment + MINUTE) == FIRST
    assert pricing_base(registry.path, DAY, as_of=moment - MINUTE) is None
    rollback_active_ensemble(registry.path, DAY, approved=True, reason="Back", as_of=moment + 2 * MINUTE)
    assert pricing_base(registry.path, DAY, as_of=moment + 3 * MINUTE) == LEGACY


# --- Total lines ---------------------------------------------------------------------------------------------------


@pytest.fixture
def journal(tmp_path):
    """The old ensemble forecast the game at 14:00 and the new one, active for a while, at 15:00."""
    ledger = tmp_path / "journal.sqlite3"
    total.settle_results(ledger, observations=[total._observation()], now=total.SEEN)
    total._issue(ledger, total.ISSUE, version=OLD)
    total._issue(ledger, total.ISSUE + 60 * MINUTE, version=NEW, totals={**total.TOTALS, "ensemble": 228.0})
    return ledger


LOAD = total.loader(**{OLD: total.Artifact(), NEW: total.Artifact()})


def _line(ledger, value, minutes, active):
    snapshot, report = v41_market.import_market_lines(
        ledger, [total._entry(value)], MarketSettings(), load=LOAD, now=total.ISSUE + minutes * MINUTE, active=active)
    return snapshot, report, [row["ensemble_model_version"] for row in snapshot.market_signals]


@pytest.mark.parametrize(("active", "version"), [(None, NEW), (NEW, NEW), (OLD, OLD)])
def test_the_newest_forecast_of_the_active_ensemble_prices_a_total_line(journal, active, version):
    snapshot, report, versions = _line(journal, 221.5, 90, active)
    assert (report.recorded, versions) == (1, [version]) and not report.issues
    signal, = snapshot.market_signals
    assert signal["status"] == v41_market.PRICED and signal["ensemble_total"] == (228.0 if version == NEW else 220.0)
    assert signal["totals"]["M1"] == 218.0 and signal["model_range"] is not None  # Its own components came with it.
    ladder = v41_market.ladder_rows(snapshot, now=total.ISSUE + 91 * MINUTE, load=LOAD, active=active)
    assert {row["ensemble_model_version"] for row in ladder} == {version}


def test_a_total_line_waits_for_the_first_forecast_of_the_active_ensemble(journal):
    third = "v40-ensemble-20260301-cccccccccccccccc"
    snapshot, _, _ = _line(journal, 221.5, 90, None)
    before = snapshot.market_lines, snapshot.market_signals
    snapshot, report, _ = _line(journal, 222.5, 95, third)
    issue, = report.issues
    assert issue["message"].startswith("Run Daily Update first") and third in issue["message"]
    assert (snapshot.market_lines, snapshot.market_signals) == before and report.recorded == 0
    assert not v41_market.ladder_rows(snapshot, now=total.ISSUE + 96 * MINUTE, load=LOAD, active=third)
    snapshot, report, _ = _line(journal, 221.5, 97, third)  # The stored line stays as it is, without a word.
    assert not report.issues and report.unchanged == 1 and (snapshot.market_lines, snapshot.market_signals) == before
    _, report, _ = _line(journal, 222.5, 98, "")
    assert "No ensemble is Active" in report.issues[0]["message"]
    # Once the update has issued it, the same line is stored and priced.
    total._issue(journal, total.ISSUE + 100 * MINUTE, version=third)
    load = total.loader(**{OLD: total.Artifact(), NEW: total.Artifact(), third: total.Artifact()})
    snapshot, report = v41_market.import_market_lines(journal, [total._entry(222.5)], MarketSettings(), load=load,
                                                      now=total.ISSUE + 101 * MINUTE, active=third)
    assert report.recorded == 1 and snapshot.market_signals[-1]["ensemble_model_version"] == third
    # After the tip-off no update can help: the line is stored as late, as always.
    snapshot, report, _ = _line(journal, 223.5, 400, "v40-ensemble-20260302-dddddddddddddddd")
    assert report.recorded == 1 and snapshot.market_lines[-1]["late"] and snapshot.market_signals[-1]["tier"] == "PASS"


def test_a_game_without_any_forecast_is_stored_unpriced_as_before(tmp_path):
    ledger = total._journal(tmp_path, issue=False)
    snapshot, report, _ = _line(ledger, 221.5, 5, NEW)
    assert report.recorded == 1 and not report.issues
    assert snapshot.market_signals[0]["status"] == v41_market.NO_FORECAST


def test_the_file_of_alternative_lines_follows_the_active_ensemble(tmp_path, journal):
    snapshot = read_snapshot(journal, now=total.ISSUE + 90 * MINUTE)
    for active, version in ((None, NEW), (OLD, OLD)):
        v41_market.write_market_views(tmp_path, snapshot, now=total.ISSUE + 91 * MINUTE, load=LOAD, active=active)
        with (tmp_path / v41_market.LADDER_FILE).open(encoding="utf-8", newline="") as stream:
            assert {row["ensemble_model_version"] for row in csv.DictReader(stream)} == {version}


# --- Q1 lines and possible lineups ---------------------------------------------------------------------------------


def _model(version, ensemble):
    payload = q1.synthetic_payload()
    model = Q1Model.from_bytes(payload)
    return replace(model, model_version=version, bases={**model.bases, "ensemble": (ensemble, q1.ENSEMBLE_SHA)})


FIRST_Q1 = _model("q1-b0-20261101-aaaaaaaaaaaaaaaa", q1.ENSEMBLE)
OTHER_ENSEMBLE = "v40-ensemble-20261115-eeeeeeeeeeeeeeee"
SECOND_Q1 = _model("q1-b0-20261115-bbbbbbbbbbbbbbbb", OTHER_ENSEMBLE)


def _load(version):
    return {model.model_version: model for model in (FIRST_Q1, SECOND_Q1)}[version]


@pytest.fixture
def q1_journal(tmp_path):
    """Both Q1 models forecast the slate, the one on the other ensemble last. OTHER uses the fallback of v3."""
    ledger = tmp_path / "q1.sqlite3"
    q1.scheduled(ledger)
    for model, version, minutes, home in ((FIRST_Q1, q1.ENSEMBLE, 0, 115.0), (SECOND_Q1, OTHER_ENSEMBLE, 30, 131.0)):
        q1_live.issue_q1(ledger, q1_live.Q1Context(model=model, labels=q1.LABELS), history=q1.HISTORY,
                         upcoming=[q1.observation(q1.MAIN), q1.observation(q1.OTHER)], issued_at=q1.ISSUE + minutes * MINUTE,
                         bases=q1_live.base_rows([q1.base_row(q1.MAIN), q1.base_row(q1.OTHER)],
                                                 [q1.base_row(q1.MAIN, ensemble=True, version=version, home=home)]))
    return ledger


def _q1_import(ledger, base, *, minutes=60, fixture=q1.MAIN, players=None, **values):
    typed = {"home_missing": "0", "away_missing": "0", "total_line": 54.5, **values}
    return q1_market.import_q1_inputs(ledger, [q1.entry(fixture, **typed, **({"players": players} if players else {}))],
                                      q1_market.Q1Settings(), load=_load, now=q1.ISSUE + minutes * MINUTE, base=base)


@pytest.mark.parametrize(("base", "model"), [(None, SECOND_Q1), (OTHER_ENSEMBLE, SECOND_Q1), (q1.ENSEMBLE, FIRST_Q1)])
@pytest.mark.parametrize("fixture", [q1.MAIN, q1.OTHER])
def test_the_newest_q1_forecast_on_the_active_ensemble_prices_a_q1_line(q1_journal, base, model, fixture):
    snapshot, report = _q1_import(q1_journal, base, fixture=fixture)
    signal, = snapshot.q1_signals
    assert report.recorded == 1 and signal["q1_model_version"] == model.model_version
    assert signal["source"] == ("ensemble" if fixture is q1.MAIN else "fallback_v3")
    now = q1.ISSUE + 61 * MINUTE
    settled = q1_market.settle_q1(snapshot)
    shown = {row["fixture_id"]: row for row in q1_market.forecast_rows(
        snapshot, settled, {}, now=now, base=base, load=_load) if row["row_type"] == "game"}
    assert shown[fixture.game_id]["q1_model_version"] == model.model_version
    assert shown[fixture.game_id]["offsets_total"] == pytest.approx(signal["b0_offsets"]["total"])
    scenarios = q1_market.scenario_rows(snapshot, now=now, load=_load, base=base)
    assert {row["q1_model_version"] for row in scenarios if row["fixture_id"] == fixture.game_id} == {model.model_version}
    ladder = q1_market.ladder_rows(snapshot, settled, now=now, load=_load, base=base)
    assert ladder and all(row["fair_line"] == pytest.approx(signal["b0_offsets"]["total"], abs=1.5) for row in ladder)


def test_a_q1_row_prices_only_when_its_full_game_points_are_of_the_active_ensemble_too(q1_journal):
    snapshot = read_snapshot(q1_journal, now=q1.ISSUE + MINUTE)
    rows = snapshot.q1_forecasts
    fixture = next(row for row in snapshot.fixtures if row["fixture_id"] == q1.MAIN.game_id)
    options = {"base": q1.ENSEMBLE, "load": _load}
    assert q1_market.pricing_b0(rows, fixture, q1.ISSUE + MINUTE, **options)["source"] == "ensemble"
    moved = [{**row, "base_model_version": OTHER_ENSEMBLE} for row in rows]
    assert q1_market.pricing_b0(moved, fixture, q1.ISSUE + MINUTE, **options) is None


def test_every_possible_lineup_is_priced_with_the_forecast_of_the_active_ensemble(q1_journal):
    snapshot, _ = _q1_import(q1_journal, q1.ENSEMBLE, players={"home": [player("u0", UNCERTAIN)]})
    signal, = snapshot.q1_signals
    b0 = signal["b0"]["total"]
    assert signal["q1_model_version"] == FIRST_Q1.model_version and len(signal["cases"]) == 2
    assert signal["cases"][0]["points"]["total"] == pytest.approx(signal["b0_offsets"]["total"])
    shift = sum(FIRST_Q1.shifts(1, 0))
    assert signal["cases"][1]["points"]["total"] == pytest.approx(b0 + shift)
    assert b0 == pytest.approx(0.25 * (115 + 110))  # Not the 131 points of the other ensemble.


def test_nothing_of_a_q1_entry_is_stored_before_the_active_ensemble_has_a_forecast(q1_journal):
    third = "v40-ensemble-20261120-ffffffffffffffff"
    before = read_snapshot(q1_journal, now=q1.ISSUE + 59 * MINUTE)
    for minutes, base, text in ((60, third, "Run Daily Update first"), (61, "", "No ensemble is Active")):
        snapshot, report = _q1_import(q1_journal, base, minutes=minutes, players={"home": [player("u0", OUT)]})
        assert report.recorded == 0 and report.issues[0]["message"].startswith(text)
        assert (snapshot.q1_inputs, snapshot.q1_signals, snapshot.player_statuses, len(snapshot.q1_forecasts)) == (
            [], [], [], len(before.q1_forecasts))
    snapshot, _ = _q1_import(q1_journal, q1.ENSEMBLE, minutes=62)
    stored = snapshot.q1_inputs, snapshot.q1_signals
    snapshot, report = _q1_import(q1_journal, third, minutes=63)  # Stored and unchanged: it stays, without a word.
    assert (snapshot.q1_inputs, snapshot.q1_signals) == stored and report.unchanged == 1 and not report.issues


def test_a_q1_entry_names_the_fit_when_the_active_ensemble_has_no_q1_model(q1_journal):
    third = "v40-ensemble-20261120-ffffffffffffffff"
    assert q1_live.unfitted(None, third).startswith("Run 16 Fit Q1 Model and then Daily Update first")
    assert q1_live.unfitted(FIRST_Q1, third) == q1_live.unfitted(None, None) == q1_live.unfitted(None, "") == ""
    _, report = q1_market.import_q1_inputs(
        q1_journal, [q1.entry(q1.MAIN, home_missing="0", away_missing="0", total_line=54.5)], q1_market.Q1Settings(), load=_load,
        now=q1.ISSUE + 60 * MINUTE, base=third, unfitted=q1_live.unfitted(None, third))
    assert report.recorded == 0 and report.issues[0]["message"] == q1_live.unfitted(None, third)


# --- The operations ask the registry --------------------------------------------------------------------------------


def test_both_import_steps_follow_the_registry(tmp_path, monkeypatch, journal):
    monkeypatch.setattr(model_registry, "pricing_base", lambda *args, **kwargs: "v40-ensemble-20260301-cccccccccccccccc")
    output = tmp_path / "exports" / "current"
    output.mkdir(parents=True)
    (output / "forecast_ledger.sqlite3").write_bytes(journal.read_bytes())
    moment = total.ISSUE + 90 * MINUTE
    result = v41_market.market_step(tmp_path, output, {"settings": MarketSettings(), "entries": [total._entry(221.5)]},
                                    now=moment)
    assert (result["market_lines_recorded"], result["market_line_issues"], result["market_lines_stored"]) == (0, 1, 0)
    with (output / v41_market.ISSUES_FILE).open(encoding="utf-8", newline="") as stream:
        assert [row["message"][:22] for row in csv.DictReader(stream)] == ["Run Daily Update first"]
    from nba_win_estimator import control_panel

    assert control_panel._q1_context(tmp_path, DAY, moment).base == "v40-ensemble-20260301-cccccccccccccccc"


def test_a_damaged_q1_model_does_not_let_another_ensemble_price(tmp_path, monkeypatch, q1_journal):
    from nba_win_estimator import control_panel

    def damaged(*args, **kwargs):
        raise ValueError("checksum")

    third, moment = "v40-ensemble-20261120-ffffffffffffffff", q1.ISSUE + 60 * MINUTE
    monkeypatch.setattr(model_registry, "pricing_base", lambda *args, **kwargs: third)
    monkeypatch.setattr(model_registry, "load_q1_model", damaged)
    for context in (control_panel._q1_context(tmp_path, DAY, moment),
                    q1_live.open_q1(tmp_path, DAY, (), None, as_of=moment, online=False)):
        assert context.base == third and context.model is None and not context.unfitted
        assert "could not be verified" in context.message


def test_the_import_and_the_update_both_know_that_a_q1_fit_is_missing(tmp_path, monkeypatch, q1_journal):
    from nba_win_estimator import control_panel

    third = "v40-ensemble-20261120-ffffffffffffffff"
    monkeypatch.setattr(model_registry, "pricing_base", lambda *args, **kwargs: third)
    output = tmp_path / "exports" / "current"
    output.mkdir(parents=True)
    (output / "forecast_ledger.sqlite3").write_bytes(q1_journal.read_bytes())
    moment = q1.ISSUE + 60 * MINUTE
    context = control_panel._q1_context(tmp_path, DAY, moment)  # This folder has no Q1 model at all.
    assert context.unfitted == q1_live.unfitted(None, third)
    assert q1_live.open_q1(tmp_path, DAY, (), None, as_of=moment, online=False).unfitted == context.unfitted
    entry = q1.entry(q1.MAIN, home_missing="0", away_missing="0", total_line=54.5)
    result = q1_live.q1_step(tmp_path, output, context, q1={"settings": q1_market.Q1Settings(), "entries": [entry]},
                             observations=(), games=(), issued=None, now=moment)
    assert result["q1_inputs_recorded"] == 0
    with (output / q1_market.ISSUES_FILE).open(encoding="utf-8", newline="") as stream:
        assert [row["message"] for row in csv.DictReader(stream)] == [context.unfitted]
