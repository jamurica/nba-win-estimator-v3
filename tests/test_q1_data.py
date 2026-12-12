import json
from datetime import date
from hashlib import sha256

import pytest

from nba_win_estimator import q1_data
from nba_win_estimator.data import Game
from nba_win_estimator.q1_data import (
    _player_manifest_path,
    _player_url,
    download_player_boxes,
    season_labels,
    season_player_boxes,
)

DAY = date(2025, 11, 12)


def _game(*, swapped=False, home_score=110, away_score=106, stage="regular"):
    home, away = ("BOS", "GSW") if swapped else ("GSW", "BOS")
    return Game("verified:0", 2026, DAY, home, away, home_score, away_score, stage=stage)


def _schedule(home="[{'value': 30} {'value': 26} {'value': 26} {'value': 22} {'value': 6}]",
              away="[{'value': 24} {'value': 26} {'value': 26} {'value': 28} {'value': 2}]", period=5):
    return {"1111": {
        "status_type_completed": True, "game_date": DAY, "home_id": 9, "away_id": 2,
        "home_score": 110, "away_score": 106, "format_regulation_periods": 4, "status_period": period,
        "home_linescores": home, "away_linescores": away,
    }}


def _labels(game=None, schedules=None, box_ids=None):
    return season_labels(2026, [game or _game()], _schedule() if schedules is None else schedules,
                         {} if box_ids is None else box_ids, "b" * 64)


def test_q1_label_reads_first_period_and_keeps_every_period():
    labels, summary = _labels(box_ids={"verified:0": "1111"})
    label = labels["verified:0"]
    assert (label.home_q1, label.away_q1, label.total_q1) == (30, 24, 54)
    assert label.home_periods == (30, 26, 26, 22, 6) and sum(label.away_periods) == 106
    assert label.join == "team_box_espn_id" and summary["labelled_overtime_games"] == 1
    assert _labels()[0]["verified:0"].join == "schedule_identity"


def test_tagged_period_entries_are_ordered_and_parsed():
    tagged = ("[{'value': 30.0, 'period': 1.0}\n {'value': 26.0, 'period': 2.0}\n {'value': 26.0, 'period': 3.0}"
              "\n {'value': 22.0, 'period': 4.0}\n {'value': 6.0, 'period': 5.0}]")
    labels, _ = _labels(schedules=_schedule(home=tagged))
    assert labels["verified:0"].home_q1 == 30


@pytest.mark.parametrize("schedules, reason", [
    (_schedule(home="[{'value': 31} {'value': 26} {'value': 26} {'value': 22} {'value': 6}]"),
     "linescore_could_not_confirm_period"),
    (_schedule(home="[{'value': 36} {'value': 26} {'value': 26} {'value': 22}]"), "linescore_could_not_confirm_period"),
    (_schedule(period=3), "invalid_espn_final_period"),
    ({}, "no_schedule_row"),
])
def test_invalid_linescores_and_missing_rows_are_excluded(schedules, reason):
    labels, summary = _labels(schedules=schedules)
    assert labels == {} and summary["issues"] == {reason: 1}


def test_orientation_score_and_identity_conflicts_are_excluded():
    assert _labels(_game(swapped=True))[1]["issues"] == {"home_away_disagreement": 1}
    assert _labels(_game(home_score=111))[1]["issues"] == {"schedule_identity_or_status_mismatch": 1}
    assert _labels(box_ids={"verified:0": "2222"})[1]["issues"] == {"espn_id_conflict": 1}
    duplicate = _schedule() | {"3333": _schedule()["1111"]}
    assert _labels(schedules=duplicate)[1]["issues"] == {"ambiguous_schedule_rows": 1}


def test_snapshot_without_linescore_columns_has_no_labels():
    schedules = _schedule()
    for key in ("home_linescores", "away_linescores"):
        del schedules["1111"][key]
    labels, summary = _labels(schedules=schedules)
    assert labels == {} and summary["issues"] == {"no_linescores_in_snapshot": 1}


def _player(athlete, team, side, minutes, points, *, starter=False, dnp=False):
    number, abbreviation = {"GSW": (9, "GS"), "BOS": (2, "BOS")}[team]
    return {
        "game_id": 1111, "season": 2026, "season_type": 2, "game_date": DAY, "athlete_id": athlete,
        "athlete_display_name": f"Player {athlete}", "team_id": number, "team_abbreviation": abbreviation,
        "home_away": side, "minutes": minutes, "points": points, "starter": starter, "did_not_play": dnp,
        "team_score": 110 if team == "GSW" else 106,
    }


def _team_rows(team, side, total):
    rows = [_player(100 * (side == "home") + index, team, side, 40.0, 0, starter=True) for index in range(1, 6)]
    rows[0]["points"] = total
    rows.append(_player(100 * (side == "home") + 9, team, side, None, None, dnp=True))
    return rows


def _boxes(rows):
    return season_player_boxes(2026, [_game()], rows, {"verified:0": "1111"})


def test_player_boxes_validate_both_teams_and_record_participation():
    boxes, summary = _boxes(_team_rows("GSW", "home", 110) + _team_rows("BOS", "away", 106))
    home = boxes[("verified:0", "GSW")]
    assert home.side == "home" and len(home.minutes()) == 5 and summary["valid_team_games"] == 2
    assert not [line for line in home.lines if line.athlete_id == "109"][0].played


@pytest.mark.parametrize("change, reason", [
    (lambda rows: rows[0].update(points=109), "player_points_disagree_with_score"),
    (lambda rows: rows[1].update(starter=False), "starter_count"),
    (lambda rows: rows[5].update(minutes=3.0), "did_not_play_with_minutes"),
    (lambda rows: rows[1].update(athlete_id=rows[0]["athlete_id"]), "duplicate_athlete"),
    (lambda rows: rows[2].update(minutes=None), "missing_minutes_or_points"),
    (lambda rows: rows[2].update(home_away="away"), "home_away_role_disagreement"),
])
def test_invalid_team_player_boxes_are_excluded_by_reason(change, reason):
    home = _team_rows("GSW", "home", 110)
    change(home)
    boxes, summary = _boxes(home + _team_rows("BOS", "away", 106))
    assert ("verified:0", "GSW") not in boxes and ("verified:0", "BOS") in boxes
    assert summary["issues"] == {reason: 1}


def test_bench_rows_without_minutes_and_placeholder_rows_are_normalized():
    home = _team_rows("GSW", "home", 110)
    home.append(_player(150, "GSW", "home", None, 0))
    home.append(_player(None, "GSW", "home", None, 0) | {"athlete_display_name": None})
    boxes, summary = _boxes(home + _team_rows("BOS", "away", 106))
    assert "150" not in boxes[("verified:0", "GSW")].minutes()
    assert summary["normalized_rows"] == {"bench_rows_without_minutes_treated_as_dnp": 1,
                                          "placeholder_rows_without_athlete": 1}


def test_missing_and_foreign_team_rows_are_reported():
    foreign = [_player(700, "GSW", "home", 10.0, 0) | {"team_id": 3, "team_abbreviation": "NO"}]
    boxes, summary = _boxes(_team_rows("GSW", "home", 110) + foreign)
    assert list(boxes) == [("verified:0", "GSW")]
    assert summary["issues"] == {"missing_team_rows": 1} and summary["foreign_team_groups"] == 1


def _parquet(path, season):
    duckdb = pytest.importorskip("duckdb")
    rows = [_player(index, "GSW", "home", 40.0, 22, starter=True) | {"season": season} for index in range(1, 6)]
    columns = list(rows[0])
    with duckdb.connect(":memory:") as connection:
        connection.execute(f"CREATE TABLE boxes ({', '.join(f'{name} VARCHAR' for name in columns)})")
        connection.executemany(f"INSERT INTO boxes VALUES ({', '.join('?' for _ in columns)})",
                               [[None if row[name] is None else str(row[name]) for name in columns] for row in rows])
        connection.execute(f"COPY boxes TO '{path.as_posix()}' (FORMAT PARQUET)")
    return path.read_bytes()


def _release(content, season, *, digest=None):
    return {"tag_name": q1_data.PLAYER_TAG, "assets": [{
        "name": f"player_box_{season}.parquet", "digest": digest or f"sha256:{sha256(content).hexdigest()}",
        "size": len(content), "browser_download_url": _player_url(season), "state": "uploaded", "id": 7,
        "updated_at": "2026-12-12T01:00:00Z",
    }], "html_url": f"https://github.com/{q1_data.REPOSITORY}/releases/tag/{q1_data.PLAYER_TAG}"}


def test_download_writes_only_content_addressed_q1_snapshots_with_provenance(tmp_path, monkeypatch):
    content = _parquet(tmp_path / "source.parquet", 2026)
    calls = []

    def fake_get(url, *, is_json=False):
        calls.append(url)
        return json.dumps(_release(content, 2026)).encode() if is_json else content

    monkeypatch.setattr(q1_data, "_get", fake_get)
    data = tmp_path / "data"
    manifest = download_player_boxes(data, [2026])[2026]
    asset = manifest["asset"]
    assert asset["version"] == f"{q1_data.PLAYER_TAG}/7" and asset["sha256"] == sha256(content).hexdigest()
    assert (data / "q1" / asset["snapshot"]).read_bytes() == content
    assert {path.relative_to(data).parts[0] for path in data.rglob("*") if path.is_file()} == {"q1"}
    assert download_player_boxes(data, [2026])[2026] == manifest and len(calls) == 2
    (data / "q1" / asset["snapshot"]).write_bytes(content + b"x")
    with pytest.raises(ValueError, match="failed verification"):
        download_player_boxes(data, [2026])


def test_download_rejects_a_checksum_that_differs_from_github(tmp_path, monkeypatch):
    content = _parquet(tmp_path / "source.parquet", 2026)
    monkeypatch.setattr(q1_data, "_get", lambda url, *, is_json=False: json.dumps(
        _release(content, 2026, digest="sha256:" + "0" * 64)).encode() if is_json else content)
    with pytest.raises(ValueError, match="checksum mismatch"):
        download_player_boxes(tmp_path / "data", [2026])
    assert not _player_manifest_path(tmp_path / "data" / "q1", 2026).exists()
