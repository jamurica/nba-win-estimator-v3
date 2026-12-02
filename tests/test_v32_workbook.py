import base64
import io
import re
import struct
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZipFile

from nba_win_estimator.workbook_input import (
    RESULT_HEADERS,
    RESULT_TABLE,
    read_workbook_inputs,
)

V32_WORKBOOK = Path(__file__).resolve().parents[1] / "excel" / "NBA_Win_Estimator_v3.2.xlsx"
V32_QUERIES = {
    "V32Journal", "V32EloDaily", "V32EloGames", "V32Learning", "V32Calibration", "V32Comparison",
    "V32Registry", "V32ControlStatus", "V32OperationLog", "V32Conflicts",
}
ORIGINAL_QUERIES = {
    "V3ForecastArchive", "V31DailyForecasts", "V31HistoricalReplay", "V31HistoryQuality", "V31LiveQuality",
}


def test_v32_demo_preserves_workbook_controls_and_keeps_edits_outside_queries():
    controls, scores = read_workbook_inputs(V32_WORKBOOK)
    assert scores == []
    assert controls["review_after"] == 100
    assert controls["train_after"] == 400
    assert controls["window"] == "Expanding"
    assert controls["model_family"] == "Ridge"
    assert controls["elo_variant"] == "E0"
    assert controls["auto_train"] == "Off"
    with ZipFile(V32_WORKBOOK) as workbook:
        assert workbook.testzip() is None
        manifest = ET.fromstring(workbook.read("xl/workbook.xml"))
        visible = {sheet.get("name") for sheet in manifest.findall(".//{*}sheet")
                   if sheet.get("state", "visible") == "visible"}
        assert {
            "Control Panel", "Daily Forecasts", "Dashboard", "Results Input", "Forecast Journal",
            "Elo Tracker", "Learning Monitor", "Model Registry", "Historical Replay", "Guide",
        } <= visible
        tables = {}
        for part in workbook.namelist():
            if re.fullmatch(r"xl/tables/table\d+\.xml", part):
                table = ET.fromstring(workbook.read(part))
                tables[table.get("name")] = table
        for name in V32_QUERIES:
            table = tables[name]
            assert table.get("tableType") == "queryTable"
            first, last = (int(re.search(r"\d+$", address)[0]) for address in table.get("ref").split(":"))
            assert last == first + 1
        editable = tables[RESULT_TABLE]
        assert editable.get("tableType") != "queryTable"
        columns = [column.get("name") for column in editable.findall(".//{*}tableColumn")]
        assert set(RESULT_HEADERS) <= set(columns)
        assert columns[5:7] == ["Home Score", "Away Score"]
        assert len([part for part in workbook.namelist() if re.fullmatch(r"xl/charts/chart\d+\.xml", part)]) == 3


def test_v32_demo_contains_only_local_unconfigured_queries():
    with ZipFile(V32_WORKBOOK) as workbook:
        assert not any(part.startswith(("xl/externalLinks/", "xl/model/")) or "vbaProject" in part
                       for part in workbook.namelist())
        connections = ET.fromstring(workbook.read("xl/connections.xml"))
        commands = {element.get("command") for element in connections.findall(".//{*}dbPr")}
        assert commands == {f"SELECT * FROM [{query}]" for query in V32_QUERIES | ORIGINAL_QUERIES}
        formulas = []
        for part in workbook.namelist():
            if part.endswith(".rels"):
                relationships = ET.fromstring(workbook.read(part))
                assert all(item.get("TargetMode") != "External" for item in relationships), part
            if re.fullmatch(r"customXml/item\d+\.xml", part):
                content = ET.fromstring(workbook.read(part))
                if content.tag == "{http://schemas.microsoft.com/DataMashup}DataMashup":
                    payload = base64.b64decode(content.text)
                    _, length = struct.unpack_from("<II", payload)
                    with ZipFile(io.BytesIO(payload[8:8 + length])) as mashup:
                        formulas.append(mashup.read("Formulas/Section1.m").decode("utf-8-sig"))
        assert len(formulas) == 1
        query = formulas[0]
        assert set(re.findall(r"(?m)^shared (\w+) =", query)) == V32_QUERIES | ORIGINAL_QUERIES
        assert query.count('Path = "",') == len(V32_QUERIES | (ORIGINAL_QUERIES - {"V3ForecastArchive"}))
        assert not re.search(r"\b(?:Web|Odbc|OleDb|Sql|SharePoint|Folder)\.", query)
        strings = workbook.read("xl/sharedStrings.xml").decode("utf-8")
        for content in (query, strings, workbook.read("xl/connections.xml").decode("utf-8")):
            assert not re.search(r"(?i)\b[A-Z]:[\\/](?:Users|Projekty_Repo)[\\/]", content)
            assert not re.search(r"\bbdl:\d+|\b538:20\d\d:", content)
