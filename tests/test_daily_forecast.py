import json
import sqlite3
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

from nba_win_estimator import daily_forecast
from nba_win_estimator.balldontlie import GameSnapshot
from nba_win_estimator.current_data import GameObservation, normalize_observation
from nba_win_estimator.data import DataValidationError
from nba_win_estimator.features import Fixture
from nba_win_estimator.forecast_ledger import record_update, utc_text

SLATE = date(2026, 12, 1)
ISSUED = datetime(2026, 12, 1, 21, tzinfo=UTC)
TIPOFF = datetime(2026, 12, 2, 1, tzinfo=UTC)
FIXTURE = Fixture("bdl:123", 2027, SLATE, "BOS", "PHI")


def test_resultless_scheduled_row_and_past_pending_gate():
    raw = {
        "id": 123,
        "date": SLATE.isoformat(),
        "season": 2026,
        "postseason": False,
        "postponed": False,
        "status_state": "scheduled",
        "datetime": utc_text(TIPOFF),
        "home_team": {"id": 2, "abbreviation": "BOS"},
        "visitor_team": {"id": 23, "abbreviation": "PHI"},
        "home_team_score": 0,
        "visitor_team_score": 0,
    }
    game = normalize_observation(
        raw, season=2027, start=SLATE, end=SLATE, observed_at=ISSUED,
        snapshot_sha256="b" * 64,
    )
    assert game.fixture == FIXTURE
    assert game.completed_game() is None
    assert game.home_score is None and game.away_score is None
    assert daily_forecast._upcoming([game], SLATE, ISSUED) == [game]
    assert daily_forecast._upcoming([game], SLATE, TIPOFF) == []
    with pytest.raises(DataValidationError, match="earlier NBA results are pending"):
        daily_forecast._upcoming([game], SLATE + timedelta(days=1), TIPOFF)


def _final_raw(**fields):
    return {
        "id": 123, "date": SLATE.isoformat(), "season": 2026, "postseason": False,
        "postponed": False, "status_state": "final", "datetime": utc_text(TIPOFF),
        "home_team": {"id": 2, "abbreviation": "BOS"},
        "visitor_team": {"id": 23, "abbreviation": "PHI"},
        "home_team_score": 112, "visitor_team_score": 104, **fields,
    }


@pytest.mark.parametrize(("fields", "expected"), [
    ({"home_q1": 30, "home_q2": 25, "home_q3": 30, "home_q4": 27,
      "visitor_q1": 24, "visitor_q2": 26, "visitor_q3": 26, "visitor_q4": 28}, (30, 24)),
    ({"home_q1": 25, "home_q2": 25, "home_q3": 25, "home_q4": 25, "home_ot1": 12,
      "visitor_q1": 24, "visitor_q2": 26, "visitor_q3": 25, "visitor_q4": 25, "visitor_ot1": 4},
     (25, 24)),
    ({}, None),
    ({"home_q1": 31, "home_q2": 25, "home_q3": 30, "home_q4": 27,
      "visitor_q1": 24, "visitor_q2": 26, "visitor_q3": 26, "visitor_q4": 28}, None),
    ({"home_q1": 30, "home_q2": 25, "home_q3": 30, "home_q4": 27,
      "visitor_q1": 24, "visitor_q2": 26, "visitor_q3": 26}, None),
    ({"home_q1": 30, "home_q2": 25, "home_q3": 30, "home_q4": 27, "home_ot1": 0,
      "visitor_q1": 24, "visitor_q2": 26, "visitor_q3": 26, "visitor_q4": 28}, None),
])
def test_final_period_scores_must_reconcile_with_the_final(fields, expected):
    game = normalize_observation(
        _final_raw(**fields), season=2027, start=SLATE, end=SLATE, observed_at=ISSUED,
        snapshot_sha256="b" * 64,
    )
    assert (game.home_score, game.away_score) == (112, 104)
    assert game.q1_score == expected


def test_month_boundary_cache_from_last_game_day_is_refreshed_once(tmp_path, monkeypatch):
    month_end = date(2026, 11, 30)
    window = daily_forecast._current_windows(date(2026, 12, 14))
    assert (date(2026, 11, 1), month_end, False) in window
    cache_reads = []

    def fetch(path, params, *, force_refresh=False, **kwargs):
        cache_reads.append(force_refresh)
        moment = "2026-12-14T20:00:00+00:00" if force_refresh else "2026-11-30T20:00:00+00:00"
        return GameSnapshot(path, path, (), {
            "extraction_started_at_utc": moment,
            "extraction_completed_at_utc": moment,
            "sha256": "a" * 64,
        })

    monkeypatch.setattr(daily_forecast, "fetch_games_snapshot", fetch)
    daily_forecast._read_window(
        tmp_path, 2027, date(2026, 11, 1), month_end,
        settled_by=datetime(2026, 12, 2, 5, tzinfo=UTC),
    )
    assert cache_reads == [False, True]


def test_previously_verified_finals_cannot_disappear(tmp_path):
    path = tmp_path / "live_quality.json"
    path.write_text(json.dumps({"current_season_final_ids": ["bdl:1", "bdl:2"]}))
    daily_forecast._validate_continuity(path, {"bdl:1", "bdl:2", "bdl:3"})
    with pytest.raises(DataValidationError, match="previously verified NBA finals"):
        daily_forecast._validate_continuity(path, {"bdl:2", "bdl:3"})


def test_store_forecast_once_and_track_reverted_final_without_editing_it(tmp_path):
    ledger = tmp_path / "ledger.sqlite3"
    forecast = {
        "forecast_id": "forecast-123",
        "fixture_id": FIXTURE.game_id,
        "model_version": "v3",
        "game_date": SLATE.isoformat(),
        "tipoff_utc": utc_text(TIPOFF),
        "generated_at_utc": utc_text(ISSUED),
        "home_team_id": "BOS",
        "away_team_id": "PHI",
        "p_selected_home": 0.6,
        "projected_margin": 7.0,
        "projected_total": 215.0,
    }

    def update(moment, forecasts=(), observations=()):
        return record_update(
            ledger, provenance={}, forecasts=list(forecasts), observations=observations,
            generated_at=moment, model="v3", season=2027,
        )

    first, quality, _ = update(ISSUED, [forecast])
    assert first == [forecast] and quality["covered_games"] == 0
    later = ISSUED + timedelta(minutes=5)
    repeated, _, _ = update(later, [{**forecast, "generated_at_utc": utc_text(later)}])
    assert repeated == first

    result = GameObservation(
        FIXTURE, "final", TIPOFF, TIPOFF + timedelta(hours=3), "a" * 64, 112, 103,
    )
    for outcome in (
        result,
        replace(result, observed_at=result.observed_at + timedelta(hours=1),
                snapshot_sha256="c" * 64, home_score=111),
        replace(result, observed_at=result.observed_at + timedelta(hours=2)),
    ):
        _, quality, paired = update(outcome.observed_at, observations=[outcome])
        assert quality["games"] == quality["covered_games"] == 1
        assert paired[0]["home_score"] == outcome.home_score
        assert paired[0]["generated_at_utc"] == forecast["generated_at_utc"]
    with sqlite3.connect(ledger) as connection:
        assert connection.execute("SELECT COUNT(*) FROM results").fetchone() == (3,)
        assert [json.loads(row[0]) for row in connection.execute(
            "SELECT payload FROM forecasts"
        )] == [forecast]


def test_market_exports_refresh_without_a_market_lines_payload(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(daily_forecast, "market_step",
                        lambda data, output, market, **_: calls.append(market) or {"market_lines_stored": 2})
    assert daily_forecast._market_status(tmp_path, tmp_path, None) == {"market_lines_stored": 2}
    assert calls == [None]

    def broken(*_args, **_kwargs):
        raise sqlite3.OperationalError("locked")

    monkeypatch.setattr(daily_forecast, "market_step", broken)
    failed = daily_forecast._market_status(tmp_path, tmp_path, {"entries": []})
    assert failed["market_line_issues"] == 1 and "locked" in failed["market_error"]
