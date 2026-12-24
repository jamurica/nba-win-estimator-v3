import csv
from datetime import date

import pytest

from nba_win_estimator import control_panel
from nba_win_estimator.v41_market import MarketSettings


def test_blank_market_settings_use_defaults_and_invalid_ones_are_reported():
    controls = dict.fromkeys(("odds", "a_ev", "b_ev", "max_range", "bias_min_games", "credible_level"))
    assert control_panel.market_payload({"controls": controls, "entries": []})["settings"] == MarketSettings()
    controls = {"odds": 1.9, "a_ev": 0.06, "b_ev": None, "max_range": 12, "bias_min_games": 40, "credible_level": 0.8}
    assert control_panel.market_payload({"controls": controls, "entries": []})["settings"] == MarketSettings(
        1.9, 0.06, 0.02, 12, 40, 0.8)
    invalid = control_panel.market_payload({"controls": {"odds": 0.5}, "entries": [{"line": 210.5}]})
    assert invalid == {"error": "Market settings: Default O/U odds must be between 1.01 and 10", "entries": []}
    assert control_panel.market_payload(None) is None


def test_the_menu_lists_import_market_lines(monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda *_: "14")
    assert control_panel._select_menu() == "market"
    assert control_panel.MENU_TITLE in capsys.readouterr().out


def test_daily_update_receives_validated_market_lines(tmp_path, monkeypatch):
    received = {}

    def pipeline(data, slate, *, operation, dates, manual_entries, settings):
        received.update(settings)
        return {"upcoming_forecasts": 0, "settled_forecasts": 0, "conflicts": 0, "manual_issues": 0,
                "market_lines_recorded": 2, "market_line_issues": 1}

    monkeypatch.setattr(control_panel, "run_pipeline", pipeline)
    market = {"controls": {}, "entries": [{"fixture_id": "SYNTH-01", "line": 214.5}]}
    message, _ = control_panel._dispatch(tmp_path, "daily", date(2026, 12, 1),
                                         {"_ensemble": True, "_market": market}, [], confirmed=False)
    assert received["market"] == {"settings": MarketSettings(), "entries": market["entries"]}
    assert "2 market line revisions recorded, 1 line issues" in message
    received.clear()
    control_panel._dispatch(tmp_path, "daily", date(2026, 12, 1), {"_ensemble": False, "_market": market}, [],
                            confirmed=False)
    assert "market" not in received


def test_closing_lines_typed_in_the_app_travel_with_the_market_payload(tmp_path, monkeypatch):
    received = {}

    def pipeline(data, slate, *, operation, dates, manual_entries, settings):
        received.update(settings)
        return {"upcoming_forecasts": 0, "settled_forecasts": 0, "conflicts": 0, "manual_issues": 0,
                "market_lines_recorded": 0, "market_line_issues": 0, "closing_lines_recorded": 2,
                "closing_line_issues": 1}

    monkeypatch.setattr(control_panel, "run_pipeline", pipeline)
    closing = [{"fixture_id": "SYNTH-01", "market": "total", "line": 216.5}]
    market = {"controls": {}, "entries": []}
    message, _ = control_panel._dispatch(tmp_path, "daily", date(2026, 12, 1),
                                         {"_ensemble": True, "_market": market, "_closing": closing}, [],
                                         confirmed=False)
    assert received["market"] == {"settings": MarketSettings(), "entries": [], "closing": closing}
    assert "2 closing lines recorded, 1 closing-line issues" in message


def test_import_market_lines_needs_the_app_inputs_and_reports_issues(tmp_path, monkeypatch):
    day = date(2026, 12, 1)
    with pytest.raises(ValueError, match="needs the inputs saved in the app"):
        control_panel._dispatch(tmp_path, "market", day, {"_ensemble": True, "_market": None}, [], confirmed=False)
    with pytest.raises(ValueError, match="Default O/U odds"):
        control_panel._dispatch(tmp_path, "market", day,
                                {"_ensemble": True, "_market": {"controls": {"odds": 20}, "entries": []}}, [],
                                confirmed=False)
    calls = []
    monkeypatch.setattr(control_panel, "market_step", lambda data, output, market, **_: calls.append(market) or {
        "market_lines_recorded": 1, "market_lines_repaired": 0, "market_line_issues": 1,
        "market_lines_stored": 3, "settled_market_lines": 2})
    monkeypatch.setattr(control_panel, "write_daily_ensemble_view", lambda *args: calls.append("view"))
    controls = {"_ensemble": True, "_market": {"controls": {}, "entries": []}}
    assert control_panel.run_operation(tmp_path, "market", day=day, controls=controls, entries=[]) == 0
    assert calls == [{"settings": MarketSettings(), "entries": []}, "view"]
    with (tmp_path / control_panel.CURRENT_OUTPUT / "control_status.csv").open(newline="") as handle:
        status = {row["item"]: row["value"] for row in csv.DictReader(handle)}
    assert status["Operation Status"] == "Review"
    assert (status["Market Lines Recorded"], status["Market Line Issues"], status["Settled Market Lines"]) == ("1", "1", "2")
