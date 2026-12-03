import json
from datetime import date
from hashlib import sha256

import pytest

from nba_win_estimator.data import Game
from nba_win_estimator.v40_data import (
    MANIFEST_VERSION,
    _asset_url,
    _bytes,
    _duration,
    _manifest_path,
    _pilot_extraction,
    _season_matches,
    _verify_linescores,
    download_releases,
    load_advanced,
)


def _rows(*, team_turnovers="2"):
    common = {
        "game_id": "1111", "season": "2026", "season_type": "2", "game_date": "2025-11-12",
        "game_date_time": "2025-11-13T01:00:00Z", "field_goals_attempted": "90",
        "three_point_field_goals_made": "10", "three_point_field_goals_attempted": "30",
        "free_throws_made": "20", "free_throws_attempted": "24", "offensive_rebounds": "11",
        "defensive_rebounds": "35", "turnovers": "10", "team_turnovers": team_turnovers,
        "total_turnovers": "12",
    }
    return [
        {
            **common, "team_home_away": "home", "team_id": "9", "team_abbreviation": "GS",
            "opponent_team_id": "2", "opponent_team_abbreviation": "BOS", "team_score": "110",
            "opponent_team_score": "106", "team_winner": "true", "field_goals_made": "40",
        },
        {
            **common, "team_home_away": "away", "team_id": "2", "team_abbreviation": "BOS",
            "opponent_team_id": "9", "opponent_team_abbreviation": "GS", "team_score": "106",
            "opponent_team_score": "110", "team_winner": "false", "field_goals_made": "38",
        },
    ]


def _fixture(*, swapped=False, home_score=110):
    teams = ("BOS", "GSW") if swapped else ("GSW", "BOS")
    return Game("verified:0", 2026, date(2025, 11, 12), *teams, home_score, 106)


def _schedule():
    return {
        "status_type_completed": True, "game_date": date(2025, 11, 12), "home_id": 9, "away_id": 2,
        "home_score": 110, "away_score": 106, "format_regulation_periods": 4, "status_period": 5,
        "home_linescores": "[{'value': 26} {'value': 26} {'value': 26} {'value': 26} {'value': 6}]",
        "away_linescores": "[{'value': 26} {'value': 26} {'value': 26} {'value': 26} {'value': 2}]",
    }


def _matches(game, rows=None):
    assets = {kind: {"sha256": letter * 64} for kind, letter in (("boxes", "a"), ("schedule", "b"))}
    return _season_matches(2026, [game], _rows() if rows is None else rows, {"1111": _schedule()}, assets)


def test_espn_identity_score_and_overtime_verify_at_nba_eastern_date():
    matches, coverage = _matches(_fixture())
    game = matches["verified:0"]
    assert game.game_date == date(2025, 11, 12)
    assert game.espn_tipoff_utc.date() == date(2025, 11, 13)
    assert game.duration_minutes == 53
    assert game.possessions == pytest.approx(101.56)
    assert game.pace_48 == pytest.approx(101.56 * 48 / 53)
    assert game.home_efficiency * game.possessions == pytest.approx(110)
    assert game.away_efficiency * game.possessions == pytest.approx(106)
    assert coverage["verified_overtime_games"] == 1
    assert coverage["ready_regular_games"] == 1


def test_wrong_home_away_score_and_duplicate_ids_are_quarantined():
    assert _matches(_fixture(swapped=True))[1]["issues"] == {"home_away_disagreement": 1}
    assert _matches(_fixture(home_score=111))[1]["issues"] == {"espn_final_score_disagreement": 1}
    repeated = _rows() + [{**row, "game_id": "2222"} for row in _rows()]
    result, report = _matches(_fixture(), repeated)
    assert not result
    assert report["issues"] == {"multiple_espn_ids_for_score_fixture": 1}


def test_inconsistent_component_drops_possession_target_and_retains_box_score():
    result, report = _matches(_fixture(), _rows(team_turnovers="-2"))
    assert result["verified:0"].possessions is None
    assert result["verified:0"].home_efficiency is None
    assert report["matched_games"] == 1
    assert report["turnover_evidence"] == {"negative_team_turnovers": 2}
    assert report["without_possessions_game_ids"] == ["verified:0"]


def test_duration_evidence_rejects_bad_linescores_and_accepts_tagged_old_clock():
    schedule = _schedule()
    assert _duration(schedule, _fixture()) == (53, "espn_period_and_linescores")
    schedule["away_linescores"] = schedule["home_linescores"]
    assert _duration(schedule, _fixture()) == (None, "linescore_could_not_confirm_period")
    for key in ("home_linescores", "away_linescores"):
        del schedule[key]
    assert _duration(schedule, _fixture()) == (53, "espn_final_period_only")
    assert not _verify_linescores("[{'value': 5, 'period': True}]", 1, 5)


def test_missing_source_and_corrupt_local_manifest(tmp_path):
    baseline = load_advanced(tmp_path, [_fixture()])
    assert baseline.latest_game_date is None
    assert baseline.summary["seasons"]["2026"]["missing_game_ids"] == ["verified:0"]
    path = _manifest_path(tmp_path / "v40", 2026)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({
        "version": MANIFEST_VERSION, "season_end_year": 2026,
        "assets": {
            "boxes": {"asset_name": "team_box_2026.csv", "url": _asset_url("boxes", 2026), "sha256": "untrusted"},
            "schedule": {},
        },
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid asset checksum"):
        load_advanced(tmp_path, [_fixture()])


def test_failed_refresh_leaves_previous_manifest_unchanged(tmp_path, monkeypatch):
    from nba_win_estimator import v40_data

    path = _manifest_path(tmp_path / "v40", 2026)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"previous private pointer")
    monkeypatch.setattr(v40_data, "_release_metadata", lambda kind: {"kind": kind})

    def fail_schedule(root, metadata, kind, season):
        if kind == "schedule":
            raise ValueError("bad checksum for schedule")
        return {"sha256": "a" * 64}

    monkeypatch.setattr(v40_data, "_save_asset", fail_schedule)
    with pytest.raises(ValueError, match="bad checksum"):
        download_releases(tmp_path, [2026], refresh=True)
    assert path.read_bytes() == b"previous private pointer"


def test_cached_source_requires_an_offset_on_both_receipt_timestamps(tmp_path):
    content = b"verified asset bytes"
    checksum = sha256(content).hexdigest()
    name = "team_box_2026.csv"
    snapshots = tmp_path / "snapshots"
    snapshots.mkdir()
    (snapshots / f"{checksum}-{name}").write_bytes(content)
    receipt = {"asset_name": name, "url": _asset_url("boxes", 2026), "sha256": checksum, "bytes": len(content),
               "asset_updated_at_utc": "2026-11-30T12:00:00Z"}
    with pytest.raises(ValueError, match="extracted_at_utc"):
        _bytes(tmp_path, receipt, "boxes", 2026)
    receipt["extracted_at_utc"] = "2026-12-01T12:00:00"
    with pytest.raises(ValueError, match="extracted_at_utc"):
        _bytes(tmp_path, receipt, "boxes", 2026)
    receipt["extracted_at_utc"] += "Z"
    assert _bytes(tmp_path, receipt, "boxes", 2026) == content


def test_optional_pilot_receipt_with_missing_timestamp_can_be_ignored(tmp_path):
    asset = tmp_path / "team_box_2026.csv"
    receipt = asset.with_suffix(".json")
    checksum = "1" * 64
    receipt.write_text(json.dumps({"sha256": checksum}), encoding="utf-8")
    assert _pilot_extraction(tmp_path, asset, "boxes", checksum) is None
    receipt.write_text(json.dumps({"sha256": checksum, "extraction_at_utc": "2026-12-01T14:00:00+01:00"}),
                       encoding="utf-8")
    assert _pilot_extraction(tmp_path, asset, "boxes", checksum) == "2026-12-01T13:00:00+00:00"
