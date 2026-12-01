import base64
import io
import re
import struct
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZipFile

WORKBOOK = Path(__file__).resolve().parents[1] / "excel" / "NBA_Win_Estimator_v3.xlsx"
V31_WORKBOOK = WORKBOOK.with_name("NBA_Win_Estimator_v3.1.xlsx")


def test_published_workbook_package_and_saved_dashboard():
    with ZipFile(WORKBOOK) as workbook:
        assert workbook.testzip() is None
        manifest = ET.fromstring(workbook.read("xl/workbook.xml"))
        sheets = manifest.findall(".//{*}sheet")
        assert [node.get("name") for node in sheets if node.get("state", "visible") == "visible"] == [
            "Dashboard", "Guide", "Game Inputs", "Parameters", "Changelog"
        ]
        assert {node.get("name") for node in sheets if node.get("state") == "hidden"} == {
            "Data", "Calculation", "Teams"
        }
        validations = set()
        frozen_views = 0
        conditional_rules = 0
        for part in workbook.namelist():
            if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", part):
                worksheet = ET.fromstring(workbook.read(part))
                assert not any(cell.get("t") == "e" for cell in worksheet.findall(".//{*}c")), part
                validations.update(node.get("sqref") for node in worksheet.findall(".//{*}dataValidation"))
                frozen_views += sum(
                    pane.get("state") in {"frozen", "frozenSplit"} and pane.get("ySplit") == "4"
                    for pane in worksheet.findall(".//{*}pane")
                )
                conditional_rules += len(worksheet.findall(".//{*}cfRule"))
        assert {"B6", "B7", "B8"} <= validations
        assert frozen_views == 2
        assert conditional_rules == 2
        assert len([name for name in workbook.namelist() if re.fullmatch(r"xl/charts/chart\d+\.xml", name)]) == 1


def test_published_workbook_has_local_query_and_only_synthetic_rows():
    private_prefixes = ("xl/externalLinks/", "xl/embeddings/", "xl/media/", "xl/model/", "xl/persons/")
    with ZipFile(WORKBOOK) as workbook:
        assert not any(name.startswith(private_prefixes) or "vbaProject" in name for name in workbook.namelist())
        properties = ET.fromstring(workbook.read("docProps/core.xml"))
        for name in ("creator", "lastModifiedBy"):
            assert properties.findtext("{*}" + name, "").strip() in ("", "NBA Win Estimator")
        tables = {}
        formulas = []
        for part in workbook.namelist():
            if part.endswith(".rels"):
                relationships = ET.fromstring(workbook.read(part))
                assert all(item.get("TargetMode") != "External" for item in relationships), part
            if re.fullmatch(r"xl/tables/table\d+\.xml", part):
                table = ET.fromstring(workbook.read(part))
                tables[table.get("name")] = table
            if re.fullmatch(r"customXml/item\d+\.xml", part):
                item = ET.fromstring(workbook.read(part))
                if item.tag == "{http://schemas.microsoft.com/DataMashup}DataMashup":
                    # MS-QDEFF stores a little-endian version and ZIP length before the package.
                    payload = base64.b64decode(item.text)
                    _, length = struct.unpack_from("<II", payload)
                    with ZipFile(io.BytesIO(payload[8:8 + length])) as mashup:
                        formulas.append(mashup.read("Formulas/Section1.m").decode("utf-8-sig"))
        assert set(tables) == {"V3Synthetic", "V3ReplayRows", "V3CsvRows"}
        assert tables["V3Synthetic"].get("ref") == "A1:AB4"
        assert tables["V3ReplayRows"].get("ref") == "AD1:BE2"
        assert tables["V3CsvRows"].get("ref") == "BG1:CI2"
        assert tables["V3CsvRows"].find(".//{*}tableColumn[@name='loaded_source_path']") is not None
        assert tables["V3CsvRows"].get("tableType") == "queryTable"
        assert len(formulas) == 1
        query = formulas[0]
        assert all(name in query for name in ("V3ForecastArchive", "V3ArchiveCsvPath", "Excel.CurrentWorkbook", "File.Contents"))
        assert not re.search(r"\b(?:Web|Odbc|OleDb|Sql|SharePoint|Folder)\.", query)
        strings = workbook.read("xl/sharedStrings.xml").decode("utf-8")
        assert not re.search(r"(?i)\b[A-Z]:[\\/](?:Users|Projekty_Repo)[\\/]", strings + query)
        assert not re.search(r"\b538:20\d\d:", strings)


def test_v31_demo_workbook_has_local_connections_and_empty_live_sources():
    with ZipFile(V31_WORKBOOK) as workbook:
        assert workbook.testzip() is None
        manifest = ET.fromstring(workbook.read("xl/workbook.xml"))
        sheets = {sheet.get("name") for sheet in manifest.findall(".//{*}sheet")}
        assert {"Daily Forecasts", "History Quality", "Live Quality", "Dashboard", "Game Inputs"} <= sheets
        connections = ET.fromstring(workbook.read("xl/connections.xml"))
        commands = {
            entry.find("{*}dbPr").get("command"): entry.get("excludeFromRefreshAll")
            for entry in connections.findall("{*}connection")
        }
        sources = ("V3ForecastArchive", "V31DailyForecasts", "V31HistoricalReplay",
                   "V31HistoryQuality", "V31LiveQuality")
        assert set(commands) == {f"SELECT * FROM [{source}]" for source in sources}
        for part in workbook.namelist():
            if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", part):
                sheet = ET.fromstring(workbook.read(part))
                assert not any(cell.get("t") == "e" for cell in sheet.findall(".//{*}c")), part
            if re.fullmatch(r"xl/tables/table\d+\.xml", part):
                table = ET.fromstring(workbook.read(part))
                if table.get("name", "").startswith("V31"):
                    assert re.fullmatch(r"[A-Z]+1:[A-Z]+2", table.get("ref", "")), part
            if re.fullmatch(r"customXml/item\d+\.xml", part):
                item = ET.fromstring(workbook.read(part))
                if item.tag == "{http://schemas.microsoft.com/DataMashup}DataMashup":
                    payload = base64.b64decode(item.text)
                    _, length = struct.unpack_from("<II", payload)
                    with ZipFile(io.BytesIO(payload[8:8 + length])) as mashup:
                        query = mashup.read("Formulas/Section1.m").decode("utf-8-sig")
                    assert all(source in query for source in sources)
                    assert not re.search(r'(?i)"[A-Z]:[\\/](?:Users|Projekty_Repo)[\\/]', query)
                    assert not re.search(r"\b(?:Web|Odbc|OleDb|Sql|SharePoint|Folder)\.", query)
        strings = workbook.read("xl/sharedStrings.xml").decode("utf-8")
        assert "Current Forecast" in strings and "Historical Replay" in strings
        assert not re.search(r"(?i)\b[A-Z]:[\\/](?:Users|Projekty_Repo)[\\/]", strings)
        assert not re.search(r"\bbdl:\d+|\b538:20\d\d:", strings)
