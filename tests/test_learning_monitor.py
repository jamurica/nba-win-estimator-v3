import csv
from datetime import UTC, date, datetime, timedelta

import pytest

from nba_win_estimator.data import Game
from nba_win_estimator.forecast_ledger import utc_text
from nba_win_estimator.learning_monitor import (
    compare_prospective_models,
    learning_readiness,
    promotion_evidence,
    write_learning_exports,
)

TIP = datetime(2026, 12, 2, 1, tzinfo=UTC)


def _result(idx, *, home_score=110, away_score=100):
    tipoff = TIP + timedelta(days=idx)
    return {
        "fixture_id": f"game-{idx}",
        "game_date": (tipoff - timedelta(hours=5)).date().isoformat(),
        "home_team_id": "BOS",
        "away_team_id": "PHI",
        "tipoff_utc": utc_text(tipoff),
        "observed_at_utc": utc_text(tipoff + timedelta(hours=3)),
        "home_score": home_score,
        "away_score": away_score,
    }


def _forecast(result, *, version="v3", p=0.8, margin=6, total=200, hours_before=4, tag=""):
    tipoff = datetime.fromisoformat(result["tipoff_utc"])
    return {
        **{key: result[key] for key in ("fixture_id", "game_date", "home_team_id", "away_team_id", "tipoff_utc")},
        "forecast_id": f"{result['fixture_id']}-{version}-{tag}",
        "generated_at_utc": utc_text(tipoff - timedelta(hours=hours_before)),
        "model_version": version,
        "p_selected_home": p,
        "p_elo": 0.53,
        "projected_margin": margin,
        "projected_total": total,
        "elo_diff": 9.0,
        "form_margin_diff": 2.0,
        "rest_diff": 0.0,
        "prior_scoring_total": None,
    }


def _read(path):
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def test_learning_exports_use_original_earliest_forecasts_and_real_settlements(tmp_path):
    a = _result(0)
    b = _result(1, home_score=90)
    unforecasted = _result(2)
    pending = _result(3)
    projected = [
        _forecast(a), _forecast(b, p=0.6, margin=5, total=210),
        _forecast(b, p=0.1, hours_before=1, tag="later"),
        _forecast(pending), _forecast(a, version="challenger", p=0.9),
        {**_forecast(unforecasted), "forecast_kind": "historical_replay"},
        _forecast(unforecasted, hours_before=-1, tag="too-late"),
    ]
    now = TIP + timedelta(days=3, hours=1)
    readiness = write_learning_exports(
        tmp_path, forecasts=projected, results=[a, b, unforecasted, pending], as_of=now,
        champion_version="v3", review_after=1, train_after=3,
    )
    rows = _read(tmp_path / "learning_monitor.csv")
    summary, = [row for row in rows if row["model_version"] == "v3" and row["window"] == "all"]
    assert summary["issued_forecasts"] == "4"
    assert summary["forecast_fixtures"] == "3"
    assert summary["settled_forecasts"] == "2"
    assert summary["eligible_finals"] == "3"
    assert float(summary["coverage"]) == pytest.approx(2 / 3)
    assert float(summary["brier"]) == pytest.approx(0.20)
    assert float(summary["accuracy"]) == 0.5
    assert float(summary["margin_mae"]) == pytest.approx(9.5)
    assert float(summary["margin_bias"]) == pytest.approx(5.5)
    assert float(summary["total_bias"]) == pytest.approx(5.0)
    assert float(summary["feature_completeness"]) == 0.75
    assert summary["ece_10"] == ""
    assert len(rows) == 8
    assert _read(tmp_path / "learning_calibration.csv") == []
    assert readiness["new_settlements"] == 2
    assert readiness["review_due"] and not readiness["training_due"]
    comparison = _read(tmp_path / "learning_comparison.csv")
    assert {row["model_version"] for row in comparison} == {"v3", "challenger", "elo_baseline"}
    assert {row["paired_games"] for row in comparison} == {"1"}
    elo, = [row for row in comparison if row["model_version"] == "elo_baseline"]
    assert elo["margin_mae"] == ""


def test_readiness_distinguishes_history_and_prospective_after_requested_cutoff():
    a, b = _result(0), _result(1)
    history = [
        Game("old", 2027, date(2026, 12, 1), "BOS", "PHI", 110, 97),
        Game("new", 2027, date(2026, 12, 2), "PHI", "BOS", 101, 100),
        Game("neutral", 2027, date(2026, 12, 2), "BOS", "PHI", 110, 97, True),
        Game("future", 2027, date(2026, 12, 20), "BOS", "PHI", 110, 97),
    ]
    status = learning_readiness(
        [_forecast(a), _forecast(b)], [a, b], champion_version="v3",
        training_cutoff="2026-12-01", review_after=1, train_after=2,
        as_of=TIP + timedelta(days=2), history=history,
    )
    assert status["new_settlements"] == 1
    assert status["new_eligible_history"] == 1
    assert status["review_due"] and status["historical_review_due"]
    assert not status["training_due"] and not status["historical_training_due"]
    with pytest.raises(ValueError, match="thresholds"):
        learning_readiness([], [], champion_version="v3", review_after=20, train_after=10)


def test_calibration_and_promotion_are_paired_and_enforce_training_cutoff(tmp_path):
    results = [_result(idx, home_score=110 if idx % 2 == 0 else 90) for idx in range(101)]
    forecasts = [
        _forecast(result, version=version, p=probability, margin=result["home_score"] - 100,
                  total=result["home_score"] + 100)
        for result in results
        for version, probability in (
            ("v3", 0.53),
            ("challenge", 0.99 if result["home_score"] > 100 else 0.01),
        )
    ]
    moment = TIP + timedelta(days=102)
    evidence = promotion_evidence(
        forecasts, results, champion_version="v3", challenger_version="challenge", as_of=moment,
        training_cutoff=date(2026, 12, 1), trained_at=TIP - timedelta(days=10),
    )
    assert evidence["paired_games"] == 100
    assert evidence["passed"]
    # Better than the Champion, but worse than Elo on the same games: no promotion.
    strong = [{**forecast, "p_elo": 0.995 if forecast["projected_total"] > 200 else 0.005} for forecast in forecasts]
    behind = promotion_evidence(
        strong, results, champion_version="v3", challenger_version="challenge", as_of=moment,
        training_cutoff=date(2026, 12, 1), trained_at=TIP - timedelta(days=10),
    )
    assert behind["reasons"] == ["Log Loss must beat the champion by 0.001 and match or beat Elo"]
    poorly_calibrated = [
        {**forecast, "p_selected_home": 0.85 if forecast["p_selected_home"] > 0.5 else 0.15}
        if forecast["model_version"] == "challenge" else forecast
        for forecast in forecasts
    ]
    calibration_gate = promotion_evidence(
        poorly_calibrated, results, champion_version="v3", challenger_version="challenge", as_of=moment,
        training_cutoff=date(2026, 12, 1), trained_at=TIP - timedelta(days=10),
    )
    assert not calibration_gate["passed"] and any("ece_10" in reason for reason in calibration_gate["reasons"])
    insufficient = promotion_evidence(
        forecasts, results, champion_version="v3", challenger_version="challenge", as_of=moment,
        training_cutoff=date(2026, 12, 2), trained_at=TIP - timedelta(days=10),
    )
    assert insufficient["paired_games"] == 99 and not insufficient["passed"]
    comparison = compare_prospective_models(
        forecasts, results, champion_version="v3", challenger_version="challenge", as_of=moment,
        trained_at=TIP + timedelta(days=100, hours=1),
    )
    assert comparison["paired_games"] == 0
    write_learning_exports(tmp_path, forecasts=forecasts, results=results, as_of=moment, champion_version="v3")
    rows = _read(tmp_path / "learning_monitor.csv")
    selected, = [row for row in rows if row["model_version"] == "challenge" and row["window"] == "last_100"]
    assert selected["roc_auc"] == "1.0"
    assert float(selected["ece_10"]) == pytest.approx(0.01)
    bins = _read(tmp_path / "learning_calibration.csv")
    challenge_bins = [row for row in bins if row["model_version"] == "challenge" and row["window"] == "last_100"]
    assert sum(int(row["count"]) for row in challenge_bins) == 100
