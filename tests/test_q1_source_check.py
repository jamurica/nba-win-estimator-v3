import hashlib
import json
from pathlib import Path

import pytest

from nba_win_estimator import q1_source_check
from nba_win_estimator.q1_data import Q1Label

TEAMS = {1: "ATL", 2: "BOS", 4: "CHA", 7: "DAL", 8: "DEN", 15: "MEM", 17: "MIL", 30: "WAS"}


def _game(identifier: int, home: int, away: int, home_periods: list | None, away_periods: list | None,
          *, state: str = "final", day: str = "2026-12-10") -> dict:
    game = {"id": identifier, "date": day, "datetime": f"{day}T23:00:00.000Z", "season": 2026, "postseason": False,
            "postponed": False, "ist_stage": None, "status_state": state,
            "home_team": {"id": home, "abbreviation": TEAMS.get(home, "XXX")},
            "visitor_team": {"id": away, "abbreviation": TEAMS.get(away, "XXX")}}
    for side, periods in (("home", home_periods), ("visitor", away_periods)):
        values = list(periods or [None] * 4)
        for number in range(1, 5):
            game[f"{side}_q{number}"] = values[number - 1]
        for number in range(1, 4):
            game[f"{side}_ot{number}"] = values[3 + number] if len(values) > 3 + number else None
        game[f"{side}_team_score"] = sum(values) if periods and state == "final" else None
    return game


def _snapshot(data: Path, games: list[dict], completed: str, *, start: str = "2026-12-04") -> str:
    root = data / "cache" / "balldontlie-nba-v1"
    (root / "snapshots").mkdir(parents=True, exist_ok=True)
    (root / "manifests").mkdir(parents=True, exist_ok=True)
    content = json.dumps({"data": games}).encode()
    checksum = hashlib.sha256(content).hexdigest()
    (root / "snapshots" / f"{checksum}.json").write_bytes(content)
    manifest = {"sha256": checksum, "extraction_completed_at_utc": completed, "game_count": len(games),
                "request_parameters": {"start_date": start, "end_date": "2026-12-10"}}
    (root / "manifests" / f"{hashlib.sha256(completed.encode()).hexdigest()}.json").write_text(
        json.dumps(manifest), encoding="utf-8")
    return checksum


def _files(folder: Path) -> dict:
    return {path: (path.stat().st_size, path.stat().st_mtime_ns) for path in folder.rglob("*")}


@pytest.fixture
def labels(monkeypatch):
    calls = []

    def fake(data_dir, games, advanced):
        games = list(games)
        calls.append(([game.game_id for game in games], dict(advanced.games)))
        known = {"bdl:1": (28, 21), "bdl:2": (30, 19)}
        return {game.game_id: Q1Label(game.game_id, *known[game.game_id], (0,), (0,), "espn", "schedule_identity", "x")
                for game in games if game.game_id in known}, {"2027": {}}

    monkeypatch.setattr(q1_source_check, "q1_labels", fake)
    return calls


def test_check_reports_fields_period_sums_and_the_espn_cross_check_without_writing(tmp_path, labels, capsys):
    games = [
        _game(1, 15, 17, [28, 39, 31, 38], [21, 22, 37, 23]),
        _game(2, 30, 4, [33, 25, 17, 15], [19, 24, 29, 24]),
        {**_game(3, 2, 1, [30, 30, 30, 30], [25, 25, 25, 25]), "home_team_score": 121},
        _game(4, 8, 7, [25, 25, 25, 25, 10], [24, 26, 25, 25, 8]),
        _game(5, 1, 2, None, None, state="scheduled"),
        _game(6, 99, 2, [20, 20, 20, 20], [21, 21, 21, 21]),
    ]
    _snapshot(tmp_path, [games[0]], "2026-12-09T20:00:00+00:00")
    checksum = _snapshot(tmp_path, games, "2026-12-10T20:00:00+00:00")
    before = _files(tmp_path)

    result = q1_source_check.check(tmp_path)
    assert result["sha256"] == checksum and result["extracted_at_utc"] == "2026-12-10T20:00:00+00:00"
    assert result["fields"] == [*q1_source_check.QUARTER_FIELDS, *q1_source_check.OVERTIME_FIELDS]
    assert result["games"] == 6 and result["finals"] == 5 and result["finals_reconciled"] == 4
    assert result["unreconciled"] == [3]
    assert (result["non_finals"], result["non_finals_null_home_q1"]) == (1, 1)
    assert result["not_normalised"] == [6]
    assert result["overlap"] == 2 and [item["fixture_id"] for item in result["matches"]] == ["bdl:1"]
    assert result["mismatches"] == [{"fixture_id": "bdl:2", "balldontlie": (33, 19), "espn": (30, 19)}]
    assert result["without_espn"] == ["bdl:4"]
    assert labels == [(["bdl:1", "bdl:2", "bdl:4"], {})]

    q1_source_check.main(["--data-dir", str(tmp_path)])
    text = capsys.readouterr().out
    assert text.startswith("#### BALLDONTLIE quarter-field check")
    assert f"SHA-256 `{checksum}`, extracted 2026-12-10T20:00:00+00:00, game dates 2026-12-04 to 2026-12-10" in text
    assert "Final games: 5. Periods sum to both final scores in 4; not reconciled: 3." in text
    assert "Games not yet final: 1, of which 1 have a null `home_q1`." in text
    assert "2 overlapping, 1 match, 1 differ." in text
    assert "bdl:2: BALLDONTLIE 33-19, ESPN 30-19 (home-away)." in text
    assert _files(tmp_path) == before


def test_snapshot_selection_and_errors(tmp_path, labels, capsys):
    with pytest.raises(SystemExit) as stopped:
        q1_source_check.main(["--data-dir", str(tmp_path)])
    assert stopped.value.code == 1 and "No cached BALLDONTLIE Games snapshot" in capsys.readouterr().err

    first = _snapshot(tmp_path, [_game(1, 15, 17, [28, 39, 31, 38], [21, 22, 37, 23])], "2026-12-09T20:00:00+00:00")
    _snapshot(tmp_path, [_game(5, 1, 2, None, None, state="scheduled")], "2026-12-10T20:00:00+00:00")
    assert q1_source_check.check(tmp_path, first[:8])["finals"] == 1
    assert q1_source_check.check(tmp_path)["finals"] == 0
    with pytest.raises(ValueError, match="matches 0 cached snapshots"):
        q1_source_check.check(tmp_path, "ffffffffff")

    (tmp_path / "cache" / "balldontlie-nba-v1" / "snapshots" / f"{first}.json").write_bytes(b'{"data": []}')
    with pytest.raises(ValueError, match="does not match its SHA-256"):
        q1_source_check.check(tmp_path, first[:8])
