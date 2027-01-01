import json
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest
from q1_synthetic import CHALLENGER_EFFECTS, challenger_rows, synthetic_payload

from nba_win_estimator import model_registry, q1_challenger
from nba_win_estimator.data import Game
from nba_win_estimator.features import EloConfig, FeatureRow, Fixture
from nba_win_estimator.model_registry import (
    Q1_B0,
    REGISTRY_DIR,
    activate_q1_model,
    active_q1,
    load_q1_challenger,
    load_q1_model,
    load_q1_version,
    q1_registry_rows,
    register_q1_challenger,
    register_q1_model,
    rollback_q1_model,
)
from nba_win_estimator.q1_challenger import (
    VARIANT,
    Q1Challenger,
    artifact_bytes,
    feature_sha256,
    fit_challenger,
    live_rows,
)
from nba_win_estimator.q1_data import Q1Label
from nba_win_estimator.q1_experiment import (
    RIDGE_ALPHAS,
    development_folds,
    ridge_alpha_scores,
    select_alpha,
)
from nba_win_estimator.q1_model import Q1Ridge, point_metrics, q1_targets

DEVELOPMENT_END = date(2024, 10, 20)
TRAINED = datetime(2026, 12, 20, 12, tzinfo=UTC)


@pytest.fixture(scope="module")
def fitted():
    rows, labels = challenger_rows()
    cutoff = rows[-1].game.game_date
    artifact = fit_challenger(rows, labels, development_end=DEVELOPMENT_END, cutoff=cutoff, phase_a=None,
                              provenance={"synthetic": True}, trained_at=TRAINED, elo_config={})
    return rows, labels, artifact


def test_selection_reads_only_development_folds_and_nothing_after_the_cutoff(monkeypatch):
    rows, labels = challenger_rows(per_season=120)
    seen = []

    def spy(folds, labels, variant):
        seen.extend(row.game.game_date for _, train, test in folds for row in (*train, *test))
        assert variant == VARIANT
        return ridge_alpha_scores(folds, labels, variant)

    monkeypatch.setattr(q1_challenger, "ridge_alpha_scores", spy)
    cutoff = rows[-1].game.game_date
    fit_challenger(rows, labels, development_end=DEVELOPMENT_END, cutoff=cutoff, phase_a=None, provenance={},
                   trained_at=TRAINED, elo_config={})
    assert seen and max(seen) < DEVELOPMENT_END
    assert {year for year in (2023, 2024)} <= {row.game.season_end_year for row in rows if row.game.game_date in seen}
    with pytest.raises(ValueError, match="after its training cutoff"):
        fit_challenger(rows, labels, development_end=DEVELOPMENT_END, cutoff=cutoff - timedelta(days=1),
                       phase_a=None, provenance={}, trained_at=TRAINED, elo_config={})


def test_alpha_follows_the_phase_a_rule_and_a_different_phase_a_alpha_stops_the_fit(fitted):
    rows, labels, artifact = fitted
    development = [row for row in rows if row.game.game_date < DEVELOPMENT_END]
    folds = development_folds(development)
    assert [year for year, _, _ in folds] == [2023, 2024]
    assert all(max(row.game.game_date for row in train) < min(row.game.game_date for row in test)
               for _, train, test in folds)
    expected = {}
    for alpha in RIDGE_ALPHAS:
        predicted = np.concatenate([Q1Ridge.fit(train, labels, VARIANT, alpha).predict(test) for _, train, test in folds])
        actual = np.concatenate([q1_targets(test, labels) for _, _, test in folds])
        expected[alpha] = point_metrics(predicted, actual)["mean_score_mae"]
    assert artifact["alpha"] == min(RIDGE_ALPHAS, key=expected.get) == select_alpha(expected)
    assert artifact["selection"]["pooled_mean_score_mae"] == {f"{key:g}": value for key, value in expected.items()}
    other = next(alpha for alpha in RIDGE_ALPHAS if alpha != artifact["alpha"])
    with pytest.raises(ValueError, match="Phase A froze"):
        fit_challenger(rows, labels, development_end=DEVELOPMENT_END, cutoff=rows[-1].game.game_date,
                       phase_a={"alpha": other}, provenance={}, trained_at=TRAINED, elo_config={})
    same = fit_challenger(rows, labels, development_end=DEVELOPMENT_END, cutoff=rows[-1].game.game_date,
                          phase_a={"alpha": artifact["alpha"], "folds": artifact["selection"]["folds"],
                                   "mean_score_mae": expected[artifact["alpha"]]},
                          provenance={"synthetic": True}, trained_at=TRAINED, elo_config={})
    assert same["selection"]["phase_a"]["folds_match"] is True
    assert same["selection"]["phase_a"]["mae_difference"] == pytest.approx(0.0)


def test_residuals_are_season_ahead_and_buckets_recover_the_true_effects(fitted):
    rows, _, artifact = fitted
    residuals = artifact["residuals"]
    assert [item["season_end_year"] for item in residuals["seasons"]] == [2025, 2026, 2027]
    assert all(item["fit_end"] < item["from"] for item in residuals["seasons"])
    assert residuals["games"] == sum(row.game.season_end_year >= 2025 for row in rows)
    assert len(residuals["total"]) == residuals["games"] and residuals["total"] == sorted(residuals["total"])
    for name, value in CHALLENGER_EFFECTS.items():
        assert artifact["bucket_effects"][name] == pytest.approx(value, abs=0.6)
    assert artifact["training"]["games"] == len(rows) and artifact["kind"] == "q1-ridge"


def test_artifact_is_checksummed_versioned_and_rejects_changed_features(fitted):
    _, _, artifact = fitted
    payload = artifact_bytes(artifact)
    model = Q1Challenger.from_bytes(payload)
    assert model.model_version.startswith(f"q1-ridge-{artifact['training_cutoff'].replace('-', '')}-")
    assert model.alpha == artifact["alpha"] and model.parameters_sha256 == __import__("hashlib").sha256(payload).hexdigest()
    with pytest.raises(ValueError, match="checksum"):
        Q1Challenger.from_bytes(payload, expected_sha256="0" * 64)
    changed = dict(artifact, features=artifact["features"][:-1])
    with pytest.raises(ValueError):
        Q1Challenger.from_bytes(artifact_bytes(changed))
    tampered = json.loads(payload)
    tampered["bucket_effects"]["own_missing_1"] += 1
    with pytest.raises(ValueError):
        Q1Challenger.from_bytes(artifact_bytes(tampered))


def test_bucket_effects_are_additive_and_a_blank_flag_counts_as_zero(fitted):
    rows, _, artifact = fitted
    model = Q1Challenger.from_bytes(artifact_bytes(artifact))
    row = rows[-1]
    base = model.base([row])[0]
    for home in (None, 0, 1, 2):
        for away in (None, 0, 1, 2):
            flagged = FeatureRow(row.game, {**row.features, "home_missing_bucket": home or 0,
                                            "away_missing_bucket": away or 0}, 0.5)
            direct = model.predict([flagged])[0]
            shift = np.asarray(model.shifts(home, away))
            assert direct == pytest.approx(base + shift, abs=1e-9)
    assert model.shifts(None, None) == (0.0, 0.0)
    assert model.distribution("ensemble", "b0", "total") is model.residuals["total"]
    assert feature_sha256(row) == feature_sha256(FeatureRow(row.game, {**row.features, "home_missing_bucket": 2}, 0.5))


def test_live_rows_use_only_earlier_dates_and_start_at_bucket_zero():
    day = date(2026, 12, 1)
    history, labels = [], {}
    for index in range(30):
        game_day = day - timedelta(days=30 - index)
        game = Game(f"g{index}", 2027, game_day, "BOS" if index % 2 else "NYK", "PHI" if index % 2 else "MIA",
                    110 + index % 5, 100 + index % 3)
        history.append(game)
        labels[game.game_id] = Q1Label(game.game_id, 28, 24, (28,), (24,), "e", "schedule_identity", "0" * 64)
    fixture = Fixture("bdl:1", 2027, day, "BOS", "PHI")
    rows = live_rows(history, [fixture], None, labels, EloConfig())
    same_day = Game("late", 2027, day, "BOS", "PHI", 150, 60)
    later = live_rows([*history, same_day], [fixture], None,
                      {**labels, "late": Q1Label("late", 50, 5, (50,), (5,), "e", "schedule_identity", "0" * 64)},
                      EloConfig())
    assert rows[0].features == later[0].features
    assert rows[0].features["home_missing_bucket"] == rows[0].features["away_missing_bucket"] == 0
    total = sum(game.home_score + game.away_score for game in history)
    assert rows[0].features["league_q1_share"] == pytest.approx(52 * len(history) / total)


def test_registry_keeps_b0_and_the_challenger_apart_and_gates_activation(tmp_path, fitted):
    _, _, artifact = fitted
    b0 = register_q1_model(tmp_path, synthetic_payload(), reason="B0 fit")
    challenger = register_q1_challenger(tmp_path, artifact_bytes(artifact), reason="Shadow Challenger")
    slate = max(b0.training_cutoff, challenger.training_cutoff) + timedelta(days=1)
    moment = TRAINED + timedelta(days=1)
    assert load_q1_model(tmp_path, slate, as_of=moment).model_version == b0.model_version
    assert load_q1_challenger(tmp_path, slate, as_of=moment).model_version == challenger.model_version
    assert load_q1_version(tmp_path, challenger.model_version).alpha == artifact["alpha"]
    with pytest.raises(ValueError, match="Invalid Q1 model"):
        register_q1_model(tmp_path, artifact_bytes(artifact), reason="Wrong family")
    rows = {row["model_version"]: row for row in q1_registry_rows(tmp_path)}
    assert rows[b0.model_version]["status"] == "Q1 Champion" and rows[b0.model_version]["is_active"] == 1
    assert rows[challenger.model_version]["status"] == "Q1 challenger (shadow)"
    assert rows[challenger.model_version]["alpha"] == artifact["alpha"]
    assert active_q1(tmp_path) == Q1_B0

    evidence = {"challenger_model_version": challenger.model_version, "passed": False, "reasons": ["Too few games"]}
    with pytest.raises(ValueError, match="explicit confirmation"):
        activate_q1_model(tmp_path, challenger.model_version, evidence=evidence, approved=False, reason="Try")
    with pytest.raises(ValueError, match="Too few games"):
        activate_q1_model(tmp_path, challenger.model_version, evidence=evidence, approved=True, reason="Try")
    with pytest.raises(ValueError, match="No previous"):
        rollback_q1_model(tmp_path, approved=True, reason="Nothing to undo")
    passed = {**evidence, "passed": True, "reasons": []}
    activate_q1_model(tmp_path, challenger.model_version, evidence=passed, approved=True, reason="Gate passed",
                      as_of=moment)
    assert active_q1(tmp_path) == challenger.model_version
    rows = {row["model_version"]: row for row in q1_registry_rows(tmp_path)}
    assert rows[challenger.model_version]["status"] == "Q1 Champion" and rows[b0.model_version]["is_active"] == 0
    rollback_q1_model(tmp_path, approved=True, reason="Back to B0", as_of=moment + timedelta(hours=1))
    assert active_q1(tmp_path) == Q1_B0
    manifest = json.loads((tmp_path / REGISTRY_DIR / "registry.json").read_bytes())
    assert [row["action"] for row in manifest["q1_decisions"]] == ["activate", "rollback"]
    assert manifest["q1_decisions"][0]["evidence"]["passed"] is True
    # A second rollback has nothing left to undo: it must not bring the removed Challenger back without a gate.
    with pytest.raises(ValueError, match="No previous"):
        rollback_q1_model(tmp_path, approved=True, reason="Once more", as_of=moment + timedelta(hours=2))
    assert active_q1(tmp_path) == Q1_B0


@pytest.mark.parametrize(("history", "expected"), [
    ("", None), ("+a", "B0"), ("+a -B0", None), ("+a +b", "a"), ("+a +b -a", "B0"), ("+a +b -a -B0", None),
    ("+a -B0 +b", "B0"), ("+a -B0 +b -B0", None),
    # A history of v5.9.1 in which the second rollback brought the Challenger back stays readable.
    ("+a -B0 -a", "B0"), ("+a -B0 -a -B0", None)])
def test_a_rollback_undoes_the_activation_still_in_force(history, expected):
    rows = [{"action": "activate" if step[0] == "+" else "rollback", "model_version": step[1:]} for step in history.split()]
    assert model_registry._before_activation(rows, start="B0") == expected
