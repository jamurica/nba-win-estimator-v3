from datetime import UTC, date, datetime, time, timedelta

import pytest

from nba_win_estimator import q1_comparison
from nba_win_estimator.forecast_ledger import LedgerSnapshot, utc_text
from nba_win_estimator.q1_comparison import (
    FAIL,
    FEW_BLOCKS,
    FEW_GAMES,
    NO_CHALLENGER,
    PASS,
    PROMOTION_COLUMNS,
    ComparisonCase,
    GateSettings,
    comparison_cases,
    comparison_rows,
    gate_settings,
    promotion_evidence,
    promotion_rows,
)

VERSION = "q1-ridge-20261120-" + "a" * 16
NEWER = "q1-ridge-20261201-" + "b" * 16
CUTOFF = date(2026, 11, 20)
START = date(2026, 11, 22)
ACTUAL = (28, 26)
AS_OF = datetime(2027, 6, 1, tzinfo=UTC)


def _projection(errors):
    home, away = ACTUAL[0] - errors[0], ACTUAL[1] - errors[1]
    return {"projected_home_q1": home, "projected_away_q1": away, "projected_total_q1": home + away}


def _games(count, *, days, active, challenger, b0=None, flags=("0", "0"), version=VERSION, start=START,
           late_ridge=(), no_ridge=(), prefix="g"):
    """Settled games spread evenly over ``days``; each error function maps a game index to (home, away) errors."""
    fixtures, forecasts, ridges, accepted = [], [], [], {}
    for index in range(count):
        day = start + timedelta(days=index * days // count)
        tip = datetime.combine(day, time(1), UTC) + timedelta(days=1)
        fixture = {"fixture_id": f"{prefix}{index}", "game_date": day.isoformat(), "home_team_id": "BOS",
                   "away_team_id": "PHI", "tipoff_utc": utc_text(tip)}
        fixtures.append(fixture)
        issued = utc_text(tip - timedelta(hours=5))
        accepted[fixture["fixture_id"]] = {**fixture, "home_q1": ACTUAL[0], "away_q1": ACTUAL[1],
                                           "total_q1": sum(ACTUAL), "q1_status": "Accepted"}
        forecasts.append({**fixture, "variant": "b0", "forecast_id": f"b{prefix}{index}", "generated_at_utc": issued,
                          **_projection((b0 or active)(index))})
        forecasts.append({**fixture, "variant": "b0_offsets", "forecast_id": f"o{prefix}{index}",
                          "generated_at_utc": issued, "home_missing": flags[0], "away_missing": flags[1],
                          **_projection(active(index))})
        if index in no_ridge:
            continue
        stamp = utc_text(tip + timedelta(minutes=1)) if index in late_ridge else issued
        ridges.append({**fixture, "variant": "ridge", "model_version": version, "forecast_id": f"r{prefix}{index}",
                       "generated_at_utc": stamp, **_projection(challenger(index))})
    return fixtures, forecasts, ridges, accepted


def _snapshot(*batches):
    fixtures, forecasts, ridges, accepted = [], [], [], {}
    for batch in batches:
        fixtures += batch[0]
        forecasts += batch[1]
        ridges += batch[2]
        accepted |= batch[3]
    return LedgerSnapshot([], [], fixtures, [], q1_forecasts=forecasts, q1_model_forecasts=ridges), accepted


@pytest.fixture
def outcomes(monkeypatch):
    holder = {}
    monkeypatch.setattr(q1_comparison, "q1_outcomes", lambda snapshot: (holder["accepted"], []))
    return holder


def _evaluate(outcomes, snapshot, accepted, *, settings=GateSettings(100, 0.05), active="B0",
              challengers=((VERSION, CUTOFF),)):
    outcomes["accepted"] = accepted
    rows = promotion_rows(snapshot, list(challengers), active, settings, as_of=AS_OF)
    return {(row["challenger_model_version"], row["target"]): row for row in rows}


def test_gate_settings_use_defaults_and_reject_values_outside_the_ranges():
    assert gate_settings({}) == GateSettings(300, 0.05)
    assert gate_settings({"min_games": 500.0, "margin": 0.1}) == GateSettings(500, 0.1)
    for controls, message in (({"min_games": 99}, "whole number from 100 to 5000"),
                              ({"min_games": 5001}, "whole number"), ({"min_games": 300.5}, "whole number"),
                              ({"min_games": True}, "whole number"), ({"min_games": "300"}, "whole number"),
                              ({"margin": 0.005}, "between 0.01 and 0.50"), ({"margin": 0.6}, "between 0.01"),
                              ({"margin": "0.05"}, "between 0.01")):
        with pytest.raises(ValueError, match=message):
            gate_settings(controls)


def test_comparison_uses_common_prospective_games_and_splits_flag_groups():
    zero = _games(3, days=3, active=lambda i: (1, -1), challenger=lambda i: (2, 0), b0=lambda i: (3, 3),
                  no_ridge={1}, late_ridge={2})
    absent = _games(2, days=2, active=lambda i: (-1, -1), challenger=lambda i: (0, 0), flags=("1", "0"), prefix="a")
    blank = _games(1, days=1, active=lambda i: (2, 2), challenger=lambda i: (2, 2), flags=(None, "0"), prefix="u")
    snapshot, accepted = _snapshot(zero, absent, blank)
    cases = comparison_cases(snapshot, accepted)
    # A game without a Challenger forecast, or with one issued after tipoff, is not a common game.
    assert sorted(case.actual["fixture_id"] for case in cases) == ["a0", "a1", "g0", "u0"]
    assert {case.actual["fixture_id"]: case.group for case in cases} == {
        "g0": "0/0", "a0": "Any absence", "a1": "Any absence", "u0": "Unconfirmed"}
    rows = {(row["window"], row["flag_group"], row["target"]): row for row in comparison_rows(cases, as_of=AS_OF)}
    total = rows[("all", "All", "total")]
    assert (total["games"], total["observations"], total["challenger_versions"]) == (4, 4, VERSION)
    # Errors are actual minus forecast: B0 +6 on g0; B0+offsets 0, -2, -2, +4; Challenger +2, 0, 0, +4.
    assert total["offsets_mae"] == pytest.approx(2.0) and total["offsets_mean_error"] == pytest.approx(0.0)
    assert total["challenger_mae"] == pytest.approx(1.5) and total["challenger_mse"] == pytest.approx(5.0)
    team = rows[("all", "0/0", "team")]
    assert (team["games"], team["observations"], team["b0_mae"], team["offsets_mae"]) == (1, 2, 3.0, 1.0)
    assert rows[("last_30", "Any absence", "home")]["challenger_mae"] == 0
    assert rows[("all", "All", "total")]["sample_note"] == "Small sample: 4"
    assert rows[("all", "All", "total")]["line_observations"] == 0


def test_line_columns_score_every_model_on_the_same_games():
    day = date(2026, 12, 1)
    tip = datetime(2026, 12, 2, 1, tzinfo=UTC)

    def case(name, lines, challenger):
        actual = {"fixture_id": name, "home_q1": 30, "away_q1": 24, "total_q1": 54}
        forecasts = {"b0": {"home": 28, "away": 25, "total": 53}, "offsets": {"home": 29, "away": 25, "total": 54},
                     "challenger": challenger}
        return ComparisonCase(tip, day, "0/0", actual, forecasts, lines, VERSION)

    cases = [case("x", {"total": 52.5, "home": None, "away": None}, {"home": 31, "away": 24, "total": 55}),
             case("y", {}, {"home": 20, "away": 20, "total": 40})]
    rows = {(row["window"], row["flag_group"], row["target"]): row for row in comparison_rows(cases, as_of=AS_OF)}
    total = rows[("all", "All", "total")]
    assert (total["line_observations"], total["line_mae"], total["line_mean_error"]) == (1, 1.5, 1.5)
    assert (total["b0_mae_line_games"], total["offsets_mae_line_games"], total["challenger_mae_line_games"]) == (
        1.0, 0.0, 1.0)
    assert total["challenger_mae"] == pytest.approx((1 + 14) / 2)
    assert rows[("all", "All", "team")]["line_observations"] == 0


def test_gate_passes_when_both_upper_bounds_are_below_the_margin(outcomes):
    snapshot, accepted = _snapshot(_games(160, days=160, active=lambda i: (1 + i % 3, -(1 + i % 2)),
                                          challenger=lambda i: (1 + i % 3, -(1 + i % 2))))
    rows = _evaluate(outcomes, snapshot, accepted)
    team, total = rows[(VERSION, "team")], rows[(VERSION, "total")]
    assert (team["games"], team["target_status"], team["gate_status"], team["passed"]) == (160, PASS, PASS, 1)
    assert team["blocks"] >= 8 and team["point_difference"] == 0 and team["ci_high"] == 0
    assert total["target_status"] == PASS and total["min_games"] == 100 and total["margin"] == 0.05
    evidence = promotion_evidence(list(rows.values()), VERSION)
    assert evidence["passed"] is True and evidence["reasons"] == []
    assert evidence["targets"]["team"]["games"] == 160 and evidence["active_model"] == "B0"


def test_gate_reads_the_upper_bound_and_not_the_average(outcomes):
    # The Challenger is 0.02 worse on average, inside the margin, but the errors of single games vary far more.
    noise = [6, -6, 5, -5, 4, -4, 7, -7]
    snapshot, accepted = _snapshot(_games(160, days=160, active=lambda i: (8, 8),
                                          challenger=lambda i: (8.02 + noise[i * 5 % 8], 8.02 + noise[i * 5 % 8])))
    team = _evaluate(outcomes, snapshot, accepted)[(VERSION, "team")]
    assert team["point_difference"] == pytest.approx(0.02) and team["ci_high"] > 0.05
    assert (team["target_status"], team["passed"]) == (FAIL, 0)


def test_gate_fails_on_team_mae_when_only_the_total_is_unchanged(outcomes):
    snapshot, accepted = _snapshot(_games(160, days=160, active=lambda i: (1 + i % 2, 1 + i % 2),
                                          challenger=lambda i: (3 + i % 2, -1 + i % 2)))
    rows = _evaluate(outcomes, snapshot, accepted)
    team, total = rows[(VERSION, "team")], rows[(VERSION, "total")]
    assert team["target_status"] == FAIL and team["point_difference"] == pytest.approx(0.5)
    assert total["target_status"] == PASS and total["point_difference"] == 0
    assert team["gate_status"] == FAIL and team["passed"] == 0
    evidence = promotion_evidence(list(rows.values()), VERSION)
    assert evidence["passed"] is False
    assert evidence["reasons"] == ["Mean team Q1 MAE: upper 95% bound +0.500 is not below +0.05"]


def test_gate_fails_on_total_mae_when_team_errors_are_equal(outcomes):
    sign = [1, -1]
    snapshot, accepted = _snapshot(_games(160, days=160, active=lambda i: (2 * sign[i % 2], -2 * sign[i % 2]),
                                          challenger=lambda i: (2 * sign[i % 2], 2 * sign[i % 2])))
    rows = _evaluate(outcomes, snapshot, accepted)
    assert rows[(VERSION, "team")]["target_status"] == PASS
    assert rows[(VERSION, "total")]["target_status"] == FAIL
    assert rows[(VERSION, "total")]["point_difference"] == pytest.approx(4.0)
    assert rows[(VERSION, "team")]["gate_status"] == FAIL


def test_gate_needs_n_games_after_the_cutoff_and_eight_blocks(outcomes):
    before = _games(40, days=20, active=lambda i: (1, 1), challenger=lambda i: (1, 1), start=CUTOFF - timedelta(days=19),
                    prefix="old")
    after = _games(160, days=160, active=lambda i: (1, 1), challenger=lambda i: (1, 1))
    snapshot, accepted = _snapshot(before, after)
    rows = _evaluate(outcomes, snapshot, accepted, settings=GateSettings(300, 0.05))
    team = rows[(VERSION, "team")]
    # Games on or before the training cutoff never count.
    assert (team["games"], team["target_status"], team["gate_status"], team["passed"]) == (160, FEW_GAMES, FEW_GAMES, 0)
    assert team["reasons"].startswith("Mean team Q1 MAE: 160 games, need 300")
    crowded, accepted = _snapshot(_games(160, days=40, active=lambda i: (1, 1), challenger=lambda i: (1, 1)))
    rows = _evaluate(outcomes, crowded, accepted)
    team = rows[(VERSION, "team")]
    assert team["blocks"] < 8 and team["ci_high"] is None
    assert (team["target_status"], team["gate_status"]) == (FEW_BLOCKS, FEW_BLOCKS)
    assert f"calendar blocks, need {q1_comparison.MIN_BLOCKS}" in team["reasons"]


def test_gate_compares_each_challenger_with_the_active_model_as_issued(outcomes):
    old = _games(160, days=160, active=lambda i: (3, 3), challenger=lambda i: (1, 1))
    new = _games(160, days=160, active=lambda i: (3, 3), challenger=lambda i: (2, 2), version=NEWER)
    for row in new[2]:
        row["forecast_id"] = "n" + row["forecast_id"]
    snapshot, accepted = _snapshot(old, new)
    snapshot = LedgerSnapshot([], [], old[0], [], q1_forecasts=old[1], q1_model_forecasts=[*old[2], *new[2]])
    rows = _evaluate(outcomes, snapshot, old[3], active=VERSION,
                     challengers=((VERSION, CUTOFF), (NEWER, date(2026, 11, 21))))
    # The active Challenger is never a candidate; the newer one is scored against its forecasts, not B0+offsets.
    assert {key[0] for key in rows} == {NEWER}
    assert rows[(NEWER, "total")]["point_difference"] == pytest.approx(2.0)
    assert rows[(NEWER, "total")]["active_model"] == VERSION


def test_promotion_rows_report_invalid_settings_and_a_missing_challenger(outcomes):
    outcomes["accepted"] = {}
    snapshot = LedgerSnapshot([], [], [], [])
    invalid = promotion_rows(snapshot, [(VERSION, CUTOFF)], "B0", None, as_of=AS_OF, error="Bad margin")
    assert invalid[0]["gate_status"] == "Invalid gate settings: Bad margin" and invalid[0]["passed"] == 0
    empty = promotion_rows(snapshot, [], "B0", GateSettings(), as_of=AS_OF)
    assert empty[0]["gate_status"] == NO_CHALLENGER
    assert set(invalid[0]) <= set(PROMOTION_COLUMNS) and set(empty[0]) <= set(PROMOTION_COLUMNS)
    with pytest.raises(ValueError, match="Run 18 Evaluate Q1 Models"):
        promotion_evidence(empty, VERSION)
