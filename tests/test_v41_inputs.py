import csv
from datetime import date
from pathlib import Path
from zipfile import ZipFile

import pytest

from nba_win_estimator import control_panel
from nba_win_estimator.v41_market import MarketSettings
from nba_win_estimator.workbook_input import read_market_inputs

REPOSITORY = Path(__file__).resolve().parents[1]
MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
RELS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE = "http://schemas.openxmlformats.org/package/2006/relationships"


def _cell(reference, value):
    if value is None:
        return ""
    if isinstance(value, str) and value.startswith("="):
        return f'<c r="{reference}"><f>{value[1:]}</f><v>0</v></c>'
    if isinstance(value, str):
        return f'<c r="{reference}" t="inlineStr"><is><t>{value}</t></is></c>'
    return f'<c r="{reference}"><v>{value}</v></c>'


def _sheet(rows, table=False):
    body = "".join(
        f'<row r="{number}">' + "".join(_cell(f"{column}{number}", value) for column, value in cells.items()) + "</row>"
        for number, cells in sorted(rows.items())
    )
    part = '<tableParts count="1"><tablePart r:id="rT"/></tableParts>' if table else ""
    return f'<worksheet xmlns="{MAIN}" xmlns:r="{RELS}"><sheetData>{body}</sheetData>{part}</worksheet>'


def _synthetic_workbook(path, lines, *, controls=True):
    """A minimal package with a Control Panel and the editable Market Lines table. Fictional fixtures only."""
    headers = ["Fixture ID", "NBA Date", "Away", "Home", "Market Total Line", "Notes", "Tipoff (PL)",
               "Stored Line", "Status"]
    rows = {5: dict(zip("ABCDEFGHI", headers, strict=True))}
    for offset, values in enumerate(lines):
        rows[6 + offset] = dict(zip("ABCDEF", values, strict=False))
    last = 5 + max(len(lines), 1)
    columns = "".join(f'<tableColumn id="{index}" name="{name}"/>' for index, name in enumerate(headers, start=1))
    table = (f'<table xmlns="{MAIN}" id="1" name="V41MarketLines" displayName="V41MarketLines" ref="A5:I{last}">'
             f'<tableColumns count="{len(headers)}">{columns}</tableColumns></table>')
    names = ("<definedNames>"
             "<definedName name=\"V41DefaultOdds\">'Control Panel'!$N$20</definedName>"
             "<definedName name=\"V41TierAEv\">'Control Panel'!$N$21</definedName>"
             "<definedName name=\"V41TierBEv\">'Control Panel'!$N$22</definedName>"
             "<definedName name=\"V41TierMaxRange\">'Control Panel'!$N$23</definedName>"
             "<definedName name=\"V41BiasMinGames\">'Control Panel'!$N$30</definedName>"
             "<definedName name=\"V41BiasCredibleLevel\">'Control Panel'!$N$31</definedName>"
             "</definedNames>") if controls else ""
    workbook = (f'<workbook xmlns="{MAIN}" xmlns:r="{RELS}"><sheets>'
                '<sheet name="Control Panel" sheetId="1" r:id="rId1"/>'
                '<sheet name="Market Lines" sheetId="2" r:id="rId2"/></sheets>' + names + "</workbook>")
    with ZipFile(path, "w") as package:
        package.writestr("xl/workbook.xml", workbook)
        package.writestr("xl/_rels/workbook.xml.rels",
                         f'<Relationships xmlns="{PACKAGE}">'
                         '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/>'
                         '<Relationship Id="rId2" Target="worksheets/sheet2.xml"/></Relationships>')
        package.writestr("xl/worksheets/sheet1.xml", _sheet({20: {"N": 1.9}, 21: {"N": 0.06}, 22: {}, 23: {"N": 12},
                                                             30: {"N": 40}, 31: {"N": 0.8}}))
        package.writestr("xl/worksheets/sheet2.xml", _sheet(rows, table=True))
        package.writestr("xl/worksheets/_rels/sheet2.xml.rels",
                         f'<Relationships xmlns="{PACKAGE}"><Relationship Id="rT" Target="../tables/table1.xml"/>'
                         "</Relationships>")
        package.writestr("xl/tables/table1.xml", table)
    return path


def test_market_inputs_read_typed_lines_controls_and_invalid_cells(tmp_path):
    workbook = _synthetic_workbook(tmp_path / "market.xlsx", [
        ("SYNTH-01", 46357, "AAA", "BBB", 214.5, "opening"),
        ("SYNTH-02", 46357, "CCC", "DDD", None, "no line yet"),
        ("SYNTH-03", "2026-12-01", "EEE", "FFF", "=210+0.5", "=NOTE()"),
        ("SYNTH-04", "not a date", "GGG", "HHH", "210,5", None),
    ])
    market = read_market_inputs(workbook)
    assert market["controls"] == {"odds": 1.9, "a_ev": 0.06, "b_ev": None, "max_range": 12,
                                  "bias_min_games": 40, "credible_level": 0.8}
    first, formula, text = market["entries"]
    assert first == {"fixture_id": "SYNTH-01", "game_date": "2026-12-01", "away_team_id": "AAA",
                     "home_team_id": "BBB", "line": 214.5, "notes": "opening", "row": 6}
    assert formula["entry_error"] and formula["notes"] == "" and formula["row"] == 8
    assert text["line"] == "210,5" and text["game_date"] == "A formula or error value"
    assert control_panel.market_payload(market)["settings"] == MarketSettings(1.9, 0.06, 0.02, 12, 40, 0.8)


def test_workbooks_without_market_lines_or_controls():
    assert read_market_inputs(REPOSITORY / "excel" / "NBA_Win_Estimator_v4.0.xlsx") is None


def test_missing_market_controls_use_defaults(tmp_path):
    market = read_market_inputs(_synthetic_workbook(tmp_path / "plain.xlsx", [], controls=False))
    assert market == {"controls": dict.fromkeys(("odds", "a_ev", "b_ev", "max_range", "bias_min_games",
                                                "credible_level")), "entries": []}
    assert control_panel.market_payload(market)["settings"] == MarketSettings()
    invalid = control_panel.market_payload({"controls": {"odds": 0.5}, "entries": [{"line": 210.5}]})
    assert invalid == {"error": "Market settings: Default O/U odds must be between 1.01 and 10", "entries": []}
    assert control_panel.market_payload(None) is None


def test_menu_lists_import_market_lines_only_for_the_ensemble_workflow(monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda *_: "14")
    assert control_panel._select_menu(ensemble=True) == "market"
    assert control_panel.MENU_TITLE in capsys.readouterr().out
    with pytest.raises(ValueError, match="operation number"):
        control_panel._select_menu(ensemble=False)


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


def test_import_market_lines_needs_the_v41_workbook_and_reports_issues(tmp_path, monkeypatch):
    day = date(2026, 12, 1)
    with pytest.raises(ValueError, match="v4.1 workbook"):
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
