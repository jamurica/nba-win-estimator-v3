import hashlib
import json
from dataclasses import replace
from datetime import date, timedelta

import numpy as np
import pytest
from q1_synthetic import (
    CHAMPION,
    ENSEMBLE,
    TRAINED,
    TRUE_OFFSETS,
    synthetic_artifact,
    synthetic_payload,
    synthetic_rows,
)

from nba_win_estimator.data import Game
from nba_win_estimator.features import Fixture
from nba_win_estimator.forecast_ledger import canonical_json
from nba_win_estimator.model_registry import (
    REGISTRY_DIR,
    load_q1_model,
    load_q1_version,
    q1_registry_rows,
    register_q1_model,
    registry_rows,
)
from nba_win_estimator.q1_data import Q1Label
from nba_win_estimator.q1_features import Q1History
from nba_win_estimator.q1_operational import (
    BUCKET_TERMS,
    MIN_RESIDUAL_GAMES,
    BasePoints,
    Q1Model,
    artifact_bytes,
    bucket_value,
    fit_offsets,
    fit_q1_model,
    league_share,
    team_offsets,
)

OFFSETS = {"own_missing_1": -0.25, "own_missing_2plus": -0.8, "opp_missing_1": 0.1, "opp_missing_2plus": 0.3}


@pytest.mark.parametrize(("home", "away", "expected"), [
    (0, 0, (0.0, 0.0)),
    (None, None, (0.0, 0.0)),
    (None, 2, (0.3, -0.8)),
    (1, 0, (-0.25, 0.1)),
    (2, 1, (-0.8 + 0.1, -0.25 + 0.3)),
    (2, 2, (-0.5, -0.5)),
])
def test_offsets_apply_per_own_and_opponent_bucket_without_an_intercept(home, away, expected):
    assert team_offsets(OFFSETS, home, away) == pytest.approx(expected)


def test_bucket_labels_map_to_indices_and_blank_is_unconfirmed():
    assert [bucket_value(label) for label in ("0", "1", "2+", "", None)] == [0, 1, 2, None, None]
    with pytest.raises(ValueError, match="bucket"):
        bucket_value("3")


def test_shrunk_offsets_recover_bucket_effects_and_season_shift_stays_in_intercepts():
    rows, labels, points = synthetic_rows(8000, season_shift=1.5, noise=4.0)
    actual = np.asarray([(labels[row.game.game_id].home_q1, labels[row.game.game_id].away_q1) for row in rows])
    base = points * 0.245
    buckets = [(row.features["home_missing_bucket"], row.features["away_missing_bucket"]) for row in rows]
    seasons = [row.game.season_end_year for row in rows]
    fitted = fit_offsets(actual - base, buckets, seasons)
    for name in BUCKET_TERMS:
        assert fitted["values"][name] == pytest.approx(TRUE_OFFSETS[name], abs=0.2)
        assert abs(fitted["values"][name]) <= abs(fitted["unshrunk"][name]) + 1e-12
        assert fitted["standard_errors"][name] > 0
    intercepts = fitted["season_intercepts_not_applied"]
    assert intercepts["2026"] - intercepts["2025"] == pytest.approx(3.0, abs=0.3)
    assert fitted["perspectives"] == 2 * len(rows) and fitted["penalty"] == pytest.approx(
        fitted["residual_sd"] ** 2 / 0.25)
    # A tighter prior pulls every offset toward zero.
    tight = fit_offsets(actual - base, buckets, seasons, prior_sd=0.05)
    assert all(abs(tight["values"][name]) < abs(fitted["values"][name]) for name in BUCKET_TERMS)
    with pytest.raises(ValueError, match="at least"):
        fit_offsets(actual[:10] - base[:10], buckets[:10], seasons[:10])


def test_unknown_buckets_and_missing_bases_are_left_out_of_the_offset_fit():
    rows, labels, points = synthetic_rows(600)
    actual = np.asarray([(labels[row.game.game_id].home_q1, labels[row.game.game_id].away_q1) for row in rows])
    buckets = [(row.features["home_missing_bucket"], row.features["away_missing_bucket"]) for row in rows]
    buckets[0] = (None, 1)
    residuals = actual - points * 0.245
    residuals[1] = np.nan
    fitted = fit_offsets(residuals, buckets, [row.game.season_end_year for row in rows])
    assert fitted["games"] == len(rows) - 2


def test_artifact_roundtrip_keeps_b0_unchanged_and_residuals_priced_by_source():
    artifact = synthetic_artifact()
    assert artifact["bias_correction"].startswith("none")
    payload = artifact_bytes(artifact)
    model = Q1Model.from_bytes(payload, expected_sha256=hashlib.sha256(payload).hexdigest())
    assert model.model_version == artifact["model_version"]
    assert model.model_version.startswith(f"q1-b0-{model.training_cutoff:%Y%m%d}-")
    assert model.shifts(0, 0) == model.shifts(None, None) == (0.0, 0.0)
    assert model.matches("ensemble", ENSEMBLE) and model.matches("fallback_v3", CHAMPION)
    assert not model.matches("ensemble", "v40-ensemble-20270101-ffffffffffffffff")
    totals = model.distribution("ensemble", "b0", "total")
    assert len(totals) == artifact["residuals"]["ensemble"]["games"] and np.all(np.diff(totals) >= 0)
    assert artifact["residuals"]["ensemble"]["b0"]["mean"]["total"] == pytest.approx(float(totals.mean()))
    # The intercept is diagnostic only: changing it neither alters the shifts nor survives verification.
    tampered = json.loads(payload)
    tampered["offsets"]["season_intercepts_not_applied"]["2026"] += 5
    with pytest.raises(ValueError, match="identity"):
        Q1Model.from_bytes((canonical_json(tampered) + "\n").encode())
    with pytest.raises(ValueError, match="checksum"):
        Q1Model.from_bytes(payload, expected_sha256="0" * 64)


def test_fit_rejects_future_rows_and_skips_short_sources():
    rows, labels, points = synthetic_rows(600)
    cutoff = rows[-1].game.game_date
    short = points.copy()
    short[MIN_RESIDUAL_GAMES - 1:] = np.nan
    artifact = fit_q1_model(rows, labels, offset_base=points, cutoff=cutoff, share_reference={}, provenance={},
                            trained_at=TRAINED, sources=[BasePoints("ensemble", ENSEMBLE, "e", short),
                                                         BasePoints("fallback_v3", CHAMPION, "c", points)])
    assert set(artifact["residuals"]) == {"fallback_v3"} and "ensemble" in artifact["skipped_sources"]
    with pytest.raises(ValueError, match="after its training cutoff"):
        fit_q1_model(rows, labels, offset_base=points, cutoff=cutoff - timedelta(days=1), share_reference={},
                     provenance={}, trained_at=TRAINED, sources=[])
    with pytest.raises(ValueError, match="enough games"):
        fit_q1_model(rows, labels, offset_base=points, cutoff=cutoff, share_reference={}, provenance={},
                     trained_at=TRAINED, sources=[BasePoints("ensemble", ENSEMBLE, "e", short)])


def test_registry_family_is_separate_versioned_and_checksummed(tmp_path):
    folder = tmp_path / REGISTRY_DIR
    folder.mkdir(parents=True)
    v41_manifest = {"format": 1, "artifacts": {}, "decisions": [],
                    "ensembles": {ENSEMBLE: {"sha256": "a" * 64, "reason": "Shadow"}}}
    (folder / "registry.json").write_text(canonical_json(v41_manifest) + "\n", encoding="utf-8")
    first = register_q1_model(tmp_path, synthetic_payload(), reason="First fit")
    later_payload = synthetic_payload(trained=TRAINED + timedelta(days=3), seed=8)
    second = register_q1_model(tmp_path, later_payload, reason="Refit")
    assert register_q1_model(tmp_path, later_payload, reason="Again").model_version == second.model_version
    manifest = json.loads((folder / "registry.json").read_bytes())
    assert manifest["ensembles"] == v41_manifest["ensembles"] and manifest["artifacts"] == {}
    assert set(manifest["q1_models"]) == {first.model_version, second.model_version}
    assert manifest["q1_models"][first.model_version]["reason"] == "First fit"

    slate = first.training_cutoff + timedelta(days=1)
    assert load_q1_model(tmp_path, slate, as_of=TRAINED + timedelta(days=1)).model_version == first.model_version
    assert load_q1_model(tmp_path, slate, as_of=TRAINED + timedelta(days=4)).model_version == second.model_version
    assert load_q1_model(tmp_path, first.training_cutoff, as_of=TRAINED + timedelta(days=4)) is None
    assert load_q1_version(tmp_path, first.model_version).parameters_sha256 == first.parameters_sha256

    assert not any(row["model_version"].startswith("q1-") for row in registry_rows(tmp_path))
    rows = q1_registry_rows(tmp_path)
    assert {row["status"] for row in rows} == {"Q1 Champion", "Superseded"} and {row["kind"] for row in rows} == {"B0"}
    champion, = (row for row in rows if row["is_active"])
    assert champion["model_version"] == second.model_version and champion["status"] == "Q1 Champion"

    artifact = folder / "artifacts" / f"{first.model_version}.json"
    artifact.write_bytes(artifact.read_bytes().replace(b'"format":1', b'"format":1 '))
    with pytest.raises(ValueError, match="checksum"):
        load_q1_version(tmp_path, first.model_version)
    assert any(row["status"] == "Unavailable" for row in q1_registry_rows(tmp_path))
    with pytest.raises(ValueError, match="Unknown registered Q1"):
        load_q1_version(tmp_path, "q1-b0-20260101-0000000000000000")


def _label(game_id, home, away):
    return Q1Label(game_id, home, away, (home,), (away,), "e", "schedule_identity", "0" * 64)


def test_league_share_uses_earlier_dates_and_at_most_100_previous_team_games():
    history, labels = [], {}
    for index in range(80):  # 160 team-games in 2025-26 at a 0.25 share
        game = Game(f"p{index}", 2026, date(2025, 11, 1) + timedelta(days=index // 4), "BOS", "PHI", 100, 100)
        history.append(game)
        labels[game.game_id] = _label(game.game_id, 25, 25)
    for index in range(10):  # 20 team-games in 2026-27 at a 0.30 share
        game = Game(f"c{index}", 2027, date(2026, 10, 21) + timedelta(days=index // 5), "BOS", "PHI", 100, 100)
        history.append(game)
        labels[game.game_id] = _label(game.game_id, 30, 30)
    old = Game("old", 2024, date(2023, 11, 1), "BOS", "PHI", 100, 100)
    same_day = Game("same", 2027, date(2026, 10, 25), "BOS", "PHI", 100, 100)
    labels.update({"old": _label("old", 90, 90), "same": _label("same", 90, 90)})
    fixture = Fixture("next", 2027, date(2026, 10, 25), "BOS", "PHI")
    result = league_share([*history, old, same_day], labels, fixture)
    expected = (20 * 30 + 100 * 25) / (20 * 100 + 100 * 100)
    assert result["league_q1_share"] == pytest.approx(expected)
    assert (result["season_team_games"], result["previous_season_weight_team_games"]) == (20, 100)
    assert result["labels_through"] == "2026-10-22"
    state = Q1History()
    for day in sorted({game.game_date for game in history}):
        state.replay_day([game for game in history if game.game_date == day], labels)
    assert state.snapshot(fixture)["league_q1_share"] == pytest.approx(result["league_q1_share"])
    unlabelled = league_share([replace(game, game_id=f"u{game.game_id}") for game in history], labels, fixture)
    assert unlabelled["league_q1_share"] is None and unlabelled["labels_through"] is None
