import csv
from copy import deepcopy
from datetime import date

from nba_win_estimator.forecast_ledger import LedgerSnapshot, write_csv
from nba_win_estimator.v40_daily_view import (
    DAILY_ENSEMBLE_FILE,
    RANGE_THRESHOLDS,
    SLATE_FILE,
    mark_daily_ensemble_stale,
    model_ranges,
    write_daily_ensemble_view,
)
from nba_win_estimator.v40_live import SLATE_COLUMNS


def _forecast(fixture, model, issued, *, start="2026-12-04T00:30:00+00:00", day="2026-12-03", candidate="v4-a"):
    version = "v3" if model == "Champion" else candidate if model == "ensemble" else f"{candidate}-{model.lower()}"
    return {
        "row_type": "forecast", "fixture_id": fixture, "game_date": day,
        "home_team_id": "BOS", "away_team_id": "NYK", "tipoff_utc": start,
        "variant": model, "forecast_role": "champion" if model == "Champion" else "component",
        "forecast_id": f"{fixture}:{version}:{issued}", "model_version": version, "generated_at_utc": issued,
        "source_observed_at_utc": issued, "projected_home_points": 113.0, "projected_away_points": 113.0,
        "projected_margin": 0.0, "projected_total": 226.0, "p_selected_home": 0.5,
    }


def _csv(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def test_daily_view_uses_current_slate_and_retains_coherent_saved_bundles(tmp_path):
    early = "2026-12-03T14:00:00+00:00"
    late = "2026-12-03T20:00:00+00:00"
    history = [
        _forecast("saved", "Champion", early),
        _forecast("saved", "M3", early),
        _forecast("saved", "ensemble", early),
        _forecast("saved", "Champion", late),
        _forecast("saved", "M2", late, candidate="v4-b"),
        {**_forecast("saved", "M1", late, candidate="v4-b"), "home_team_id": "NYK", "away_team_id": "BOS"},
    ]
    day, tip = "2026-10-24", "2026-10-24T23:30:00+00:00"
    issued = "2026-10-24T19:00:00+00:00"
    champions = [_forecast(fixture, "Champion", issued, day=day, start=tip) for fixture in ("one", "two")]
    history += champions
    latest = "2026-10-24T20:00:00+00:00"
    current = [*champions, _forecast("one", "ensemble", latest, day=day, start=tip)]
    for model in ("M1", "M2", "M3", "M4"):
        current.append({**_forecast("one", model, latest, day=day, start=tip), "margin_weight": 0.25, "total_weight": 0.25})
    current += [
        _forecast("one", "M4", issued, day=day, start=tip, candidate="v4-old"),
        {**_forecast("two", "M3", latest, day=day, start=tip), "row_type": "availability"},
    ]
    write_csv(tmp_path / SLATE_FILE, SLATE_COLUMNS, [
        {"row_type": "status", "game_date": day, "state": "Fallback", "message": "Test slate"}, *current,
    ])
    original = deepcopy(history)
    write_daily_ensemble_view(tmp_path, LedgerSnapshot(history, [], [], []))
    status, *rows = _csv(tmp_path / DAILY_ENSEMBLE_FILE)
    by_id = {row["fixture_id"]: row for row in rows}

    assert history == original
    assert status["game_date"] == day
    assert len(rows) == len(by_id) == 3
    assert by_id["one"]["tipoff_pl"] == "2026-10-25T01:30:00"
    assert by_id["one"]["m4_version"] == "v4-a-m4"
    assert by_id["one"]["ensemble_margin"] == "0.0" and by_id["one"]["state"] == "Issued"
    assert by_id["one"]["margin_weights"] == "M1 25.0%, M2 25.0%, M3 25.0%, M4 25.0%"
    assert by_id["two"]["state"] == "Fallback" and by_id["two"]["ensemble_home"] == by_id["two"]["m3_home"] == ""
    assert by_id["saved"]["tipoff_pl"] == "2026-12-04T01:30:00"
    assert by_id["saved"]["state"] == "Issued history" and by_id["saved"]["m2_version"] == "v4-b-m2"
    assert by_id["saved"]["m3_home"] == by_id["saved"]["ensemble_home"] == by_id["saved"]["m1_home"] == ""
    assert (by_id["one"]["range_inputs"], by_id["one"]["range_min_total"], by_id["one"]["range_wide_total"]) == (
        "Complete", "226.0", "0")
    assert by_id["saved"]["range_inputs"] == "Partial (1/4)" and by_id["two"]["range_inputs"] == "Unavailable"
    # Without these forecasts in the journal there is no data status; a Champion fallback never has one.
    assert by_id["one"]["forecast_data_status"] == by_id["two"]["forecast_data_status"] == ""


def test_stale_slate_labels_saved_forecasts_and_excludes_late_issuance(tmp_path):
    early = "2026-12-03T20:00:00+00:00"
    history = [
        _forecast("ok", "Champion", early),
        _forecast("ok", "ensemble", early),
        _forecast("late", "Champion", "2026-12-04T00:30:00+00:00"),
    ]
    write_csv(tmp_path / SLATE_FILE, SLATE_COLUMNS, [
        {"row_type": "status", "game_date": "2026-12-03", "state": "Stale", "message": "Update failed"},
    ])
    write_daily_ensemble_view(tmp_path, LedgerSnapshot(history, [], [], []))
    status, fixture = _csv(tmp_path / DAILY_ENSEMBLE_FILE)
    assert status["state"] == "Stale"
    assert fixture["fixture_id"] == "ok" and fixture["state"] == "Issued history"
    mark_daily_ensemble_stale(tmp_path, date(2026, 12, 4), "No connection")
    status, preserved = _csv(tmp_path / DAILY_ENSEMBLE_FILE)
    assert status["game_date"] == "2026-12-04" and status["message"] == "No connection"
    assert preserved == fixture


def test_model_ranges_follow_the_v40_sheet_rules():
    full = {f"{model}_{metric}": value for model, base in (("m1", 100.0), ("m2", 104.0), ("m3", 110.0), ("m4", 101.0))
            for metric, value in (("home", base), ("away", base - 5), ("total", 2 * base - 5),
                                  ("margin", 5.0), ("home_win", 0.5))}
    ranges = model_ranges(full)
    assert (ranges["range_min_home"], ranges["range_max_home"], ranges["range_inputs"]) == (100.0, 110.0, "Complete")
    # A width equal to the threshold is wide, as the sheet's rounded comparison was; a smaller one is not.
    assert ranges["range_wide_home"] == ranges["range_wide_away"] == 1
    assert ranges["range_wide_total"] == 1 and ranges["range_wide_margin"] == ranges["range_wide_home_win"] == 0
    assert RANGE_THRESHOLDS == {"home": 10.0, "away": 10.0, "total": 15.0, "margin": 10.0, "home_win": 0.15}
    nearly = model_ranges({**full, "m3_home_win": 0.65 - 1e-12})
    assert nearly["range_wide_home_win"] == 1  # Rounded to ten places, as in the sheet.
    # A model counts towards Complete only with every metric; CSV text values are parsed.
    partial = model_ranges({**{key: str(value) for key, value in full.items()}, "m4_margin": ""})
    assert partial["range_inputs"] == "Partial (3/4)" and partial["range_max_home"] == 110.0
    empty = model_ranges({})
    assert empty["range_inputs"] == "Unavailable" and empty["range_min_total"] is None
    assert empty["range_wide_total"] is None