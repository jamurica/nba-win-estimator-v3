from datetime import UTC, date, datetime, timedelta

import pytest
from q1_synthetic import HISTORY, LABELS, MAIN, base_row, entry, scheduled
from q1_synthetic import ISSUE as Q1_ISSUE
from q1_synthetic import TIP as Q1_TIP
from q1_synthetic import observation as q1_observation
from test_q1_comparison import _evaluate, _games
from test_q1_comparison import _snapshot as _q1_snapshot
from test_q1_market import MODEL, _settled, load
from test_v40_live import DAY, ISSUED, TIP, _read, _slate
from test_v41_market import (
    ISSUE,
    VERSION,
    Artifact,
    _entry,
    _issue,
    _journal,
    _synthetic,
    loader,
)

from nba_win_estimator import q1_comparison
from nba_win_estimator.current_data import FINAL, GameObservation
from nba_win_estimator.data import Game
from nba_win_estimator.forecast_ledger import (
    LedgerSnapshot,
    q1_outcomes,
    read_snapshot,
    record_update,
    settle_results,
)
from nba_win_estimator.freshness import STALE, FreshnessIndex, assess, warning
from nba_win_estimator.q1_comparison import comparison_cases, comparison_rows
from nba_win_estimator.q1_live import Q1Context, base_rows, issue_q1
from nba_win_estimator.q1_market import (
    Q1Settings,
    import_q1_inputs,
    market_evaluation_rows,
    point_cases,
    point_evaluation_rows,
    settle_q1,
)
from nba_win_estimator.v40_live import (
    COMPARISON_FILE,
    issue_shadow_rows,
    write_comparison_view,
)
from nba_win_estimator.v41_market import (
    PRICED,
    MarketSettings,
    evaluation_rows,
    import_market_lines,
    ladder_rows,
    settle,
)

SLATE = date(2026, 12, 4)
AS_OF = datetime(2026, 12, 12, tzinfo=UTC)


def _game(identifier, day):
    return Game(identifier, 2027, day, "BOS", "PHI", 110, 100)


def _fields(fresh):
    return {"team_box_fresh": fresh, "team_box_expected_date": "2026-11-30",
            "team_box_missing_games": [] if fresh else ["bdl:1"]}


# --- The check --------------------------------------------------------------------------------------------------


def test_fresh_needs_every_game_of_the_latest_completed_date():
    history = [_game("a", date(2026, 12, 1)), _game("b", date(2026, 12, 3)), _game("c", date(2026, 12, 3))]
    fresh = assess(history, {"a", "b", "c"}, SLATE)
    assert fresh == {"team_box_fresh": True, "team_box_expected_date": "2026-12-03", "team_box_missing_games": []}
    assert warning(fresh, "2026-12-03") == ""
    # One game of the date is missing: the box scores reach the date, but not all of it.
    partial = assess(history, {"a", "b"}, SLATE)
    assert partial["team_box_fresh"] is False and partial["team_box_missing_games"] == ["c"]
    assert warning(partial, "2026-12-03") == (
        "Stale team box scores: 1 game of 2026-12-03 missing, box scores reach 2026-12-03. "
        "Lines are not priced until a later Daily Update has them")
    assert "2 games of 2026-12-03 missing, box scores reach 2026-12-01" in warning(
        assess(history, {"a"}, SLATE), "2026-12-01")
    # An older gap does not matter, and nothing is expected before the first game.
    assert assess(history, {"b", "c"}, SLATE)["team_box_fresh"] is True
    assert assess(history, set(), date(2026, 12, 1)) == {} and warning({}, "") == ""


def test_days_without_games_before_the_slate_are_not_stale():
    history = [_game("a", date(2026, 12, 1))]
    assert assess(history, {"a"}, SLATE) == {"team_box_fresh": True, "team_box_expected_date": "2026-12-01",
                                             "team_box_missing_games": []}
    # Games of the slate date itself are never expected.
    assert assess([*history, _game("today", SLATE)], {"a"}, SLATE)["team_box_fresh"] is True


def test_older_forecasts_compare_their_box_score_date_with_the_latest_result():
    ensemble = {"fixture_id": "x", "forecast_id": "e", "variant": "ensemble", "game_date": "2026-12-04",
                "generated_at_utc": "2026-12-04T10:00:00+00:00", "advanced_through_nba_date": "2026-12-01"}
    results = [{"fixture_id": day, "game_date": day} for day in ("2026-12-01", "2026-12-03", "2026-12-05")]
    index = FreshnessIndex(LedgerSnapshot([ensemble], results, [], []))
    assert index.is_stale(ensemble) and index.is_stale_id("e") and not index.is_stale_id("unknown")
    assert not index.is_stale({**ensemble, "advanced_through_nba_date": "2026-12-03"})
    assert index.is_stale({**ensemble, "variant": "M3", "advanced_through_nba_date": ""})
    # Stored freshness fields take precedence over the date comparison.
    assert not index.is_stale({**ensemble, "team_box_fresh": True})
    # Older Q1 forecasts take the answer of the ensemble forecast they were issued with.
    b0 = {"variant": "b0", "source": "ensemble", "base_forecast_id": "e"}
    ridge = {"variant": "ridge", "fixture_id": "x", "generated_at_utc": "2026-12-04T10:30:00+00:00"}
    assert index.is_stale(b0) and index.is_stale(ridge)
    assert not index.is_stale({**b0, "source": "fallback_v3"}) and not index.is_stale({**b0, "base_forecast_id": "?"})
    assert not index.is_stale({**ridge, "generated_at_utc": "2026-12-04T09:00:00+00:00"})
    # The Champion reads final scores only.
    assert not index.is_stale({"forecast_role": "champion", "game_date": "2026-12-04"}) and not index.is_stale(None)


# --- Full-game lines, evaluation and model comparison ------------------------------------------------------------


def test_a_stale_forecast_withholds_probabilities_until_a_fresh_one_repairs_the_line(tmp_path):
    ledger, artifacts = _journal(tmp_path, issue=False), loader(**{VERSION: Artifact()})
    _issue(ledger, ISSUE, extra=_fields(False))

    def typed(minutes):
        return import_market_lines(ledger, [_entry(210.5)], MarketSettings(), load=artifacts,
                                   now=ISSUE + timedelta(minutes=minutes))

    snapshot, _ = typed(5)
    signal, = snapshot.market_signals
    assert (signal["status"], signal["tier"], signal["tier_reason"]) == (STALE, "PASS", STALE)
    assert signal["p_over"] is None and signal["ev"] is None and signal["fair_line"] is None
    assert signal["edge_pts"] == 9.5 and signal["side"] == "OVER"
    assert not ladder_rows(snapshot, now=ISSUE + timedelta(minutes=5), load=artifacts)
    # The same stale forecast does not repair the line; the next fresh one does.
    _, report = typed(6)
    assert (report.repaired, report.unchanged) == (0, 1)
    _issue(ledger, ISSUE + timedelta(hours=1), extra=_fields(True))
    snapshot, report = typed(65)
    assert report.repaired == 1 and snapshot.market_lines[-1]["reason"] == "repaired"
    assert snapshot.market_signals[-1]["status"] == PRICED and snapshot.market_signals[-1]["tier"] != "PASS"


def test_stale_lines_are_reported_apart_from_the_headline_metrics():
    snapshot = _synthetic([("A", "OVER", 210.5, 215, False), ("B", "OVER", 210.5, 205, False),
                           ("PASS", "OVER", 210.5, 205, False)])
    snapshot.market_signals[2]["status"] = STALE
    settled = settle(snapshot)
    assert [(item.stale, item.used) for item in settled] == [(False, True), (False, True), (True, False)]
    assert settled[2].note == "Settled. Stale team box scores: reported separately"
    rows = {(row["data_status"], row["window"], row["segment"]): row for row in evaluation_rows(settled, as_of=AS_OF)}
    headline, apart = rows[("Fresh", "all", "All lines")], rows[("Stale", "all", "All lines")]
    assert (headline["settled"], headline["wins"], headline["losses"], headline["stale_excluded"]) == (2, 1, 1, 1)
    assert (apart["settled"], apart["losses"]) == (1, 1)
    assert (rows[("Fresh", "all", "PASS")]["settled"], rows[("Fresh", "all", "PASS")]["stale_excluded"]) == (0, 1)
    assert ("Stale", "last_30", "All lines") not in rows
    assert {row["data_status"] for row in evaluation_rows(settled[:2], as_of=AS_OF)} == {"Fresh"}


def test_the_model_comparison_scores_stale_games_in_their_own_cohort(tmp_path):
    observation, slate, champion = _slate()
    slate.freshness = assess([_game("a", DAY - timedelta(days=1))], set(), DAY)
    assert slate.stale_warning.startswith("Stale team box scores: 1 game of 2026-12-02 missing")
    journal = tmp_path / "forecast_ledger.sqlite3"
    shadows = issue_shadow_rows(slate, [observation], issued_at=ISSUED, input_hash="d" * 64)
    assert all(row["team_box_fresh"] is False and row["team_box_missing_games"] == ["a"] for row in shadows)
    settle_results(journal, observations=[observation], now=ISSUED)
    record_update(journal, provenance={}, forecasts=[champion], observations=(), generated_at=ISSUED, model="v3",
                  season=2027, shadow_forecasts=shadows)
    final = GameObservation(observation.fixture, FINAL, TIP, TIP + timedelta(hours=3), "e" * 64, 120, 110)
    settle_results(journal, observations=[final], now=final.observed_at)
    write_comparison_view(tmp_path, read_snapshot(journal, now=final.observed_at), champion="v3",
                          research=tmp_path / "absent.csv")
    rows = {(row["cohort"], row["variant"]): row for row in _read(tmp_path / COMPARISON_FILE)}
    common, apart = rows[("Prospective common games", "ensemble")], rows[("Prospective stale games", "ensemble")]
    assert (common["games"], common["stale_games"], common["mae_home_points"]) == ("0", "1", "")
    assert apart["games"] == "1" and float(apart["mae_home_points"]) == 4
    assert ("Prospective stale games", "Champion") in rows


# --- Q1 lines, evaluations and the promotion gate ----------------------------------------------------------------


def _q1_issue(ledger, moment, fresh, *, home=115.0):
    issue_q1(ledger, Q1Context(model=MODEL, labels=LABELS, freshness=_fields(fresh)), upcoming=[q1_observation(MAIN)],
             bases=base_rows([base_row(MAIN)], [base_row(MAIN, ensemble=True, home=home)]), history=HISTORY,
             issued_at=moment)


def _q1_typed(ledger, minutes):
    return import_q1_inputs(ledger, [entry(home_missing=0, away_missing=0, total_line=50.5)], Q1Settings(), load=load,
                            now=Q1_ISSUE + timedelta(minutes=minutes))


def test_q1_lines_on_a_stale_forecast_pass_and_are_evaluated_apart(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    scheduled(ledger)
    _q1_issue(ledger, Q1_ISSUE, False)
    snapshot, _ = _q1_typed(ledger, 5)
    signal = snapshot.q1_signals[-1]
    market = signal["markets"]["total"]
    assert signal["status"] == STALE
    assert (market["p_over"], market["tier"], market["tier_reason"]) == (None, "PASS", STALE)
    assert all(row["team_box_fresh"] is False for row in snapshot.q1_forecasts)

    snapshot = _settled(ledger)
    settled = settle_q1(snapshot)
    assert settled[0].stale
    cases = point_cases(snapshot, q1_outcomes(snapshot)[0], settled)
    points = {(row["data_status"], row["window"], row["flag_group"], row["target"]): row
              for row in point_evaluation_rows(cases, as_of=Q1_TIP)}
    headline, apart = points[("Fresh", "all", "All", "total")], points[("Stale", "all", "All", "total")]
    assert (headline["games"], headline["stale_games"], apart["games"]) == (0, 1, 1)
    lines = {(row["data_status"], row["window"], row["market"], row["flag_group"], row["segment"]): row
             for row in market_evaluation_rows(settled, as_of=Q1_TIP)}
    headline, apart = (lines[(status, "all", "All", "All", "All lines")] for status in ("Fresh", "Stale"))
    assert (headline["lines"], headline["stale_excluded"], headline["late_excluded"]) == (0, 1, 0)
    assert apart["lines"] == 1


def test_a_fresh_q1_forecast_repairs_the_unchanged_line(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    scheduled(ledger)
    _q1_issue(ledger, Q1_ISSUE, False)
    _q1_typed(ledger, 5)
    _, report = _q1_typed(ledger, 6)
    assert report.repaired == 0
    _q1_issue(ledger, Q1_ISSUE + timedelta(hours=1), True, home=116.0)
    snapshot, report = _q1_typed(ledger, 65)
    assert report.repaired == 1 and snapshot.q1_signals[-1]["status"] == PRICED


def test_stale_games_leave_the_q1_comparison_and_the_promotion_gate(monkeypatch):
    fresh = _games(160, days=160, active=lambda i: (1, 1), challenger=lambda i: (1, 1))
    stale = _games(10, days=10, active=lambda i: (9, 9), challenger=lambda i: (0, 0), prefix="s")
    # One stale forecast is enough to make the paired game stale.
    for row in stale[2]:
        row["team_box_fresh"] = False
    snapshot, accepted = _q1_snapshot(fresh, stale)
    rows = {(row["data_status"], row["window"], row["flag_group"], row["target"]): row
            for row in comparison_rows(comparison_cases(snapshot, accepted), as_of=AS_OF)}
    headline, apart = rows[("Fresh", "all", "All", "total")], rows[("Stale", "all", "All", "total")]
    assert (headline["games"], headline["stale_games"], headline["offsets_mae"]) == (160, 10, pytest.approx(2))
    assert (apart["games"], apart["offsets_mae"]) == (10, pytest.approx(18))

    holder = {}
    monkeypatch.setattr(q1_comparison, "q1_outcomes", lambda snapshot: (holder["accepted"], []))
    for row in _evaluate(holder, snapshot, accepted).values():
        assert (row["games"], row["stale_games"], row["point_difference"]) == (160, 10, 0)
