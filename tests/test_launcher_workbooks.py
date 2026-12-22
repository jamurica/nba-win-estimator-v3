"""The launcher's workbook discovery, config, refresh scope and dry run, with stub Python and stub sync scripts.

Each test copies update_forecasts.ps1 and excel/launcher_workbooks.ps1 into a temporary root. Workbooks are synthetic
packages that hold only xl/workbook.xml, so no Excel is needed.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest

REPOSITORY = Path(__file__).resolve().parents[1]
POWERSHELL = shutil.which("powershell.exe")
pytestmark = pytest.mark.skipif(POWERSHELL is None, reason="Windows PowerShell is required")

Q1 = ["Guide", "Q1 Forecasts", "Q1 Inputs", "Q1 Control Panel", "Q1 Sources", "Q1 Helpers"]
V32 = ["Control Panel", "Results Input", "V32 Sources"]
V40 = [*V32, "V40 Sources"]
V41 = [*V40, "Market Lines", "V41 Sources"]
V42 = [*V41, "Q1 Inputs", "Q1 Sources"]
STUB_PYTHON = '''
import json
import os
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[2]
argv = sys.argv[1:]
with (root / "python.log").open("a", encoding="utf-8") as log:
    log.write(json.dumps(argv) + "\\n")
operation = os.environ.get("STUB_MENU_OPERATION", "daily") if argv[0] == "menu" else argv[0]
if "--sync-flag" in argv and operation != "key":
    Path(argv[argv.index("--sync-flag") + 1]).write_text(operation, encoding="ascii")
sys.exit(int(os.environ.get("STUB_EXIT", "0")))
'''
STUB_SYNC = r"""
param([string]$WorkbookPath, [string]$ExportsPath)
$name = [IO.Path]::GetFileName($WorkbookPath)
Add-Content -LiteralPath (Join-Path (Split-Path -Parent $PSScriptRoot) 'sync.log') -Value ('{0}|{1}' -f '%s', $name)
if ($name -like '*FAIL*') { throw 'stub refresh failure' }
if ($name -like '*V41*' -and $env:STUB_BACKUP) { [pscustomobject]@{Status='Refreshed'; Backup=$env:STUB_BACKUP} }
else { 'receipt' }
"""


def _book(path: Path, sheets: list[str]) -> None:
    entries = "".join(f'<sheet name="{name}" sheetId="{index}" r:id="rId{index}"/>' for index, name in enumerate(sheets, 1))
    workbook = ('<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                f"<sheets>{entries}</sheets></workbook>")
    path.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(path, "w") as package:
        package.writestr("xl/workbook.xml", workbook)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "excel").mkdir()
    shutil.copy2(REPOSITORY / "update_forecasts.ps1", tmp_path)
    shutil.copy2(REPOSITORY / "excel" / "launcher_workbooks.ps1", tmp_path / "excel")
    for product, script in (("full-game", "sync_excel_v32.ps1"), ("q1", "sync_excel_q1.ps1")):
        (tmp_path / "excel" / script).write_text(STUB_SYNC % product, encoding="utf-8")
    package = tmp_path / "src" / "nba_win_estimator"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "control_panel.py").write_text(STUB_PYTHON, encoding="utf-8")
    (tmp_path / "outputs").mkdir()
    return tmp_path


def _standard(root: Path) -> None:
    outputs = root / "outputs"
    _book(outputs / "NBA_Q1_Estimator_DAILY.xlsx", Q1)
    _book(outputs / "NBA_Win_Estimator_V41_DAILY.xlsx", V41)
    _book(outputs / "NBA_Win_Estimator_V40_DAILY.xlsx", V40)
    _book(outputs / "NBA_Win_Estimator_DAILY.xlsx", V32)


def _launch(root: Path, *arguments: str, python: str | None = None, env: dict | None = None):
    environment = {**os.environ, **(env or {})}
    process = subprocess.run(
        [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
         str(root / "update_forecasts.ps1"), "-PythonPath", python or sys.executable, *arguments],
        cwd=root, capture_output=True, encoding="utf-8", errors="replace", timeout=120, check=False, env=environment,
    )
    return process.returncode, process.stdout + process.stderr


def _calls(root: Path) -> list[list[str]]:
    log = root / "python.log"
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


def _synced(root: Path) -> list[str]:
    log = root / "sync.log"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


STATUSES = ("Will refresh ", "Refreshed ", "Skipped ", "Failed ")


def _line(output: str, name: str) -> str:
    """The one report line for a workbook: a status, the file name, its layout and the detail."""
    lines = [line.strip() for line in output.splitlines()
             if line.strip().startswith(STATUSES) and f" {name} " in f" {line.strip()} "]
    assert len(lines) == 1, (name, output)
    return lines[0]


def test_list_workbooks_recognises_every_layout_and_names_each_skip_reason_without_python(root):
    _standard(root)
    outputs = root / "outputs"
    _book(outputs / "NBA_Win_Estimator_V41_with_Q1_v42.xlsx", V42)
    _book(outputs / "NBA_Win_Estimator_V41_before_Q1.xlsx", V41)
    _book(outputs / "v42_layout.xlsx", V42)
    _book(outputs / "NBA_Win_Estimator_v3.1.xlsx", ["Dashboard", "Forecast Sources"])
    _book(outputs / "NBA_Win_Estimator_v3_Private.xlsx", ["Game Inputs", "Calculation", "Dashboard"])
    _book(outputs / "unrelated.xlsx", ["Sheet1"])
    _book(outputs / "backups" / "NBA_Win_Estimator_V41_DAILY.xlsx", V41)
    (outputs / "broken.xlsx").write_bytes(b"not a zip package")
    (outputs / "~$NBA_Win_Estimator_V41_DAILY.xlsx").write_bytes(b"lock")
    (outputs / "notes.csv").write_text("a,b\n", encoding="utf-8")

    code, output = _launch(root, "-ListWorkbooks", python=str(root / "missing-python.exe"))
    assert code == 0, output
    assert "Refresh scope: every enabled workbook, input workbooks first." in output
    assert "Primary full-game workbook: NBA_Win_Estimator_V41_DAILY.xlsx [V41]. Mode: ensemble (v4)." in output
    assert "Q1 workbook: NBA_Q1_Estimator_DAILY.xlsx [Q1 Points Estimator]." in output
    expected = {
        "NBA_Win_Estimator_V41_DAILY.xlsx": "[V41]  sync_excel_v32.ps1 (primary input workbook)",
        "NBA_Q1_Estimator_DAILY.xlsx": "[Q1 Points Estimator]  sync_excel_q1.ps1 (Q1 input workbook)",
        "NBA_Win_Estimator_V40_DAILY.xlsx": "[V40]  sync_excel_v32.ps1 (view-only refresh)",
        "NBA_Win_Estimator_DAILY.xlsx": "[v3.2]  sync_excel_v32.ps1 (view-only refresh)",
        "NBA_Win_Estimator_V41_with_Q1_v42.xlsx": "archived copy by name (*_with_Q1_v42*); v4.2 layout with Q1 sheets; "
                                                  "rebuild with build_excel_v41.ps1 and build_excel_q1.ps1",
        "NBA_Win_Estimator_V41_before_Q1.xlsx": "[V41]  archived copy by name (*_before_*)",
        "v42_layout.xlsx": "[v4.2 layout]  v4.2 layout with Q1 sheets",
        "NBA_Win_Estimator_v3.1.xlsx": "[v3.0/v3.1]  archived v3/v3.1 workflow; refresh in Excel with Data > Refresh All",
        "NBA_Win_Estimator_v3_Private.xlsx": "[v3.0/v3.1]  archived v3/v3.1 workflow",
        "unrelated.xlsx": "not a recognised workbook",
        "broken.xlsx": "not a readable workbook package",
        "~$NBA_Win_Estimator_V41_DAILY.xlsx": "Excel lock file",
        "notes.csv": "not an .xlsx workbook",
        "backups\\": "subfolder; never scanned",
    }
    for name, text in expected.items():
        line = _line(output, name)
        assert text in line, (name, line)
        assert line.startswith("Will refresh" if "workbook)" in text or "view-only" in text else "Skipped"), line
    assert not _calls(root) and not _synced(root)
    assert not (root / "data").exists()


def test_config_disables_workbooks_reports_missing_entries_and_rejects_malformed_files_before_the_operation(root):
    _standard(root)
    config = root / "launcher_workbooks.json"
    config.write_text(json.dumps({"workbooks": [
        {"file": "NBA_Win_Estimator_V40_DAILY.xlsx", "enabled": False},
        {"file": "NBA_Win_Estimator_DAILY.xlsx", "enabled": True},
        {"file": "Gone.xlsx", "enabled": True},
    ]}), encoding="utf-8")
    code, output = _launch(root, "-ListWorkbooks")
    assert code == 0, output
    assert "disabled in launcher_workbooks.json" in _line(output, "NBA_Win_Estimator_V40_DAILY.xlsx")
    assert _line(output, "NBA_Win_Estimator_DAILY.xlsx").startswith("Will refresh")
    assert "listed in launcher_workbooks.json but missing" in _line(output, "Gone.xlsx")

    malformed = {
        "{not json": "it is not JSON",
        '[{"file": "a.xlsx", "enabled": true}]': 'expected an object with "workbooks"',
        '{"workbooks": [], "extra": 1}': 'the only top-level key is "workbooks"',
        '{"workbooks": {"file": "a.xlsx"}}': '"workbooks" must be a list',
        '{"workbooks": [{"file": "excel/NBA_Win_Estimator_v4.1.xlsx", "enabled": true}]}': "without a folder",
        '{"workbooks": [{"file": "backups\\\\a.xlsx", "enabled": true}]}': "without a folder",
        '{"workbooks": [{"file": "a.xlsm", "enabled": true}]}': "without a folder",
        '{"workbooks": [{"file": "a.xlsx", "enabled": "no"}]}': "must be true or false",
        '{"workbooks": [{"file": "a.xlsx", "enabled": true, "path": "x"}]}': 'unknown key "path"',
        '{"workbooks": [{"file": "a.xlsx"}]}': 'needs "file" and "enabled"',
        '{"workbooks": [{"file": "a.xlsx", "enabled": true}, {"file": "A.xlsx", "enabled": false}]}': "listed twice",
    }
    for text, message in malformed.items():
        config.write_text(text, encoding="utf-8")
        code, output = _launch(root, "-Operation", "daily")
        assert code != 0 and "launcher_workbooks.json is not valid" in output and message in output, (text, output)
    assert not _calls(root) and not _synced(root)


def test_two_candidates_of_the_top_layout_stop_until_one_is_disabled_or_named(root):
    _standard(root)
    _book(root / "outputs" / "My_V41_copy.xlsx", V41)
    code, output = _launch(root, "-Operation", "daily")
    assert code != 0
    assert "Two enabled V41 workbooks: My_V41_copy.xlsx and NBA_Win_Estimator_V41_DAILY.xlsx" in output
    assert "Disable one in launcher_workbooks.json or pass -WorkbookPath." in output
    assert not _calls(root)

    code, output = _launch(root, "-ListWorkbooks", "-WorkbookPath", str(root / "outputs" / "My_V41_copy.xlsx"))
    assert code == 0, output
    assert "Primary full-game workbook: My_V41_copy.xlsx [V41]." in output
    assert "(view-only refresh)" in _line(output, "NBA_Win_Estimator_V41_DAILY.xlsx")

    (root / "launcher_workbooks.json").write_text(
        '{"workbooks": [{"file": "My_V41_copy.xlsx", "enabled": false}]}', encoding="utf-8")
    code, output = _launch(root, "-ListWorkbooks")
    assert code == 0 and "Primary full-game workbook: NBA_Win_Estimator_V41_DAILY.xlsx [V41]." in output

    _book(root / "outputs" / "Second_Q1.xlsx", Q1)
    code, output = _launch(root, "-ListWorkbooks")
    assert code != 0 and "Two enabled Q1 Points Estimator workbooks" in output and "-Q1WorkbookPath" in output


def test_each_operation_refreshes_its_scope_and_passes_both_input_workbooks(root):
    _standard(root)
    outputs = root / "outputs"
    code, output = _launch(root, "-Operation", "daily")
    assert code == 0, output
    argv = _calls(root)[-1]
    assert argv[0] == "daily" and "--ensemble" in argv and "--offline" not in argv
    assert argv[argv.index("--workbook") + 1] == str(outputs / "NBA_Win_Estimator_V41_DAILY.xlsx")
    assert argv[argv.index("--q1-workbook") + 1] == str(outputs / "NBA_Q1_Estimator_DAILY.xlsx")
    assert _synced(root) == ["full-game|NBA_Win_Estimator_V41_DAILY.xlsx", "q1|NBA_Q1_Estimator_DAILY.xlsx",
                             "full-game|NBA_Win_Estimator_DAILY.xlsx", "full-game|NBA_Win_Estimator_V40_DAILY.xlsx"]
    assert _line(output, "NBA_Win_Estimator_V40_DAILY.xlsx").startswith("Refreshed")
    assert list((root / "data" / "exports" / "current").glob("*.tmp")) == []

    expected = {
        "q1": ["q1|NBA_Q1_Estimator_DAILY.xlsx"],
        "train-q1": ["q1|NBA_Q1_Estimator_DAILY.xlsx"],
        "evaluate-q1": ["q1|NBA_Q1_Estimator_DAILY.xlsx"],
        "train": ["full-game|NBA_Win_Estimator_V41_DAILY.xlsx"],
        "market": ["full-game|NBA_Win_Estimator_V41_DAILY.xlsx"],
        "key": [],
    }
    for operation, books in expected.items():
        (root / "sync.log").unlink(missing_ok=True)
        code, output = _launch(root, "-Operation", operation)
        assert code == 0, (operation, output)
        assert _synced(root) == books, operation
        if books:
            assert "not in the refresh scope of " + operation in _line(output, "NBA_Win_Estimator_DAILY.xlsx")
    assert "--workbook" not in _calls(root)[-1]

    (root / "sync.log").unlink(missing_ok=True)
    code, output = _launch(root, "-Operation", "train-q1", "-Offline")
    assert code == 0 and "--offline" in _calls(root)[-1] and _synced(root) == ["q1|NBA_Q1_Estimator_DAILY.xlsx"]

    (root / "sync.log").unlink(missing_ok=True)
    code, output = _launch(root, "-Operation", "daily", "-SkipWorkbookSync")
    assert code == 0 and "--sync-flag" not in _calls(root)[-1] and not _synced(root)

    # A menu choice is known only after Python runs; the control panel writes it into the sync flag.
    code, output = _launch(root, "-Menu", env={"STUB_MENU_OPERATION": "evaluate-q1"})
    assert code == 0 and _calls(root)[-1][0] == "menu" and _synced(root) == ["q1|NBA_Q1_Estimator_DAILY.xlsx"]

    code, output = _launch(root, "-ListWorkbooks", "-Operation", "train-q1")
    assert "Refresh scope: the Q1 workbook only." in output
    assert _line(output, "NBA_Q1_Estimator_DAILY.xlsx").startswith("Will refresh")
    assert "not in the refresh scope of train-q1" in _line(output, "NBA_Win_Estimator_V41_DAILY.xlsx")


def test_one_failed_refresh_does_not_stop_the_others_and_the_launcher_fails_at_the_end(root):
    _standard(root)
    _book(root / "outputs" / "NBA_Win_Estimator_FAIL.xlsx", V32)
    code, output = _launch(root, "-Operation", "daily")
    assert code != 0
    assert _synced(root)[-1] == "full-game|NBA_Win_Estimator_V40_DAILY.xlsx"
    assert "stub refresh failure" in _line(output, "NBA_Win_Estimator_FAIL.xlsx")
    assert _line(output, "NBA_Win_Estimator_FAIL.xlsx").startswith("Failed")
    assert "Workbook refresh failed for NBA_Win_Estimator_FAIL.xlsx" in output

    (root / "sync.log").unlink()
    code, output = _launch(root, "-Operation", "daily", env={"STUB_EXIT": "1"})
    assert code != 0 and "Operation failed" in output and len(_synced(root)) == 5


def test_a_sync_that_adds_the_robust_pricing_layout_reports_the_kept_copy(root):
    _standard(root)
    kept = str(root / "outputs" / "backups" / "NBA_Win_Estimator_V41_DAILY_before_robust_pricing_20261220T120000Z.xlsx")
    code, output = _launch(root, "-Operation", "market", env={"STUB_BACKUP": kept})
    assert code == 0, output
    line = _line(output, "NBA_Win_Estimator_V41_DAILY.xlsx")
    assert line.startswith("Refreshed") and line.endswith(" s")
    assert "robust pricing layout added, previous copy kept as " + kept in line

    code, output = _launch(root, "-Operation", "market")
    assert "previous copy" not in _line(output, "NBA_Win_Estimator_V41_DAILY.xlsx")


def test_ensemble_mode_follows_the_layout_and_workbooks_outside_outputs_are_refused(root):
    _book(root / "outputs" / "Renamed.xlsx", V41)
    _book(root / "outputs" / "NBA_Win_Estimator_DAILY.xlsx", V32)
    code, output = _launch(root, "-Operation", "daily")
    assert code == 0, output
    argv = _calls(root)[-1]
    assert "--ensemble" in argv and argv[argv.index("--workbook") + 1].endswith("Renamed.xlsx")
    assert "--q1-workbook" not in argv

    (root / "outputs" / "Renamed.xlsx").unlink()
    code, output = _launch(root, "-Operation", "daily")
    assert code == 0 and "--ensemble" not in _calls(root)[-1]
    code, output = _launch(root, "-ListWorkbooks", "-Operation", "market")
    assert "Primary full-game workbook: none." in output

    _book(root / "excel" / "NBA_Win_Estimator_v4.1.xlsx", V41)
    code, output = _launch(root, "-ListWorkbooks", "-WorkbookPath", str(root / "excel" / "NBA_Win_Estimator_v4.1.xlsx"))
    assert code != 0 and "-WorkbookPath must be a workbook under outputs" in output
    code, output = _launch(root, "-ListWorkbooks", "-Q1WorkbookPath", str(root / "outputs" / "NBA_Win_Estimator_DAILY.xlsx"))
    assert code != 0 and "-Q1WorkbookPath must be a Q1 Points Estimator workbook" in output
    _book(root / "outputs" / "old" / "v42.xlsx", V42)
    code, output = _launch(root, "-ListWorkbooks", "-WorkbookPath", str(root / "outputs" / "old" / "v42.xlsx"))
    assert code != 0 and "v4.2 layout with Q1 sheets" in output


def _input_source(data: Path, text: str) -> None:
    (data / "inputs").mkdir(parents=True, exist_ok=True)
    (data / "inputs" / "input_source.json").write_text(text, encoding="utf-8")


def _app_notice(data: Path) -> str:
    return f"Input source: app ({data / 'inputs'}). Workbook input sheets were not read."


def test_app_input_source_opens_no_workbook_forces_ensemble_and_states_the_source(root):
    _standard(root)
    data = root / "data"
    _input_source(data, json.dumps({"format": 1, "input_source": "app"}))
    notice = _app_notice(data)

    code, output = _launch(root, "-ListWorkbooks")
    assert code == 0, output
    assert output.splitlines()[0] == notice
    assert "Mode: ensemble (v4)." in output
    for name in ("NBA_Win_Estimator_V41_DAILY.xlsx", "NBA_Q1_Estimator_DAILY.xlsx", "NBA_Win_Estimator_V40_DAILY.xlsx"):
        assert "(view-only refresh)" in _line(output, name)
    assert "input workbook)" not in output

    code, output = _launch(root, "-Operation", "daily")
    assert code == 0, output
    argv = _calls(root)[-1]
    assert "--workbook" not in argv and "--q1-workbook" not in argv and "--ensemble" in argv
    assert "--request" not in argv and "--confirm" not in argv
    lines = [line for line in output.splitlines() if line.strip()]
    assert lines[0] == notice and lines[-1] == notice and output.count(notice) == 2
    assert _synced(root) == ["full-game|NBA_Win_Estimator_V41_DAILY.xlsx", "q1|NBA_Q1_Estimator_DAILY.xlsx",
                             "full-game|NBA_Win_Estimator_DAILY.xlsx", "full-game|NBA_Win_Estimator_V40_DAILY.xlsx"]

    # A v3.2 workbook alone does not turn ensemble mode off: app inputs always use the v4 workflow.
    for name in ("NBA_Win_Estimator_V41_DAILY.xlsx", "NBA_Win_Estimator_V40_DAILY.xlsx"):
        (root / "outputs" / name).unlink()
    code, output = _launch(root, "-Operation", "rebuild")
    assert code == 0 and "--ensemble" in _calls(root)[-1]


def test_app_mode_skips_a_workbook_open_in_excel_even_the_primary_one(root):
    _standard(root)
    (root / "outputs" / "~$NBA_Win_Estimator_V41_DAILY.xlsx").write_bytes(b"lock")
    code, output = _launch(root, "-Operation", "market")
    assert code == 0 and _synced(root) == ["full-game|NBA_Win_Estimator_V41_DAILY.xlsx"], output  # Workbook mode.

    (root / "sync.log").unlink()
    _input_source(root / "data", json.dumps({"format": 1, "input_source": "app"}))
    code, output = _launch(root, "-Operation", "market")
    assert code == 0, output
    assert not _synced(root)
    assert "open in Excel; close it" in _line(output, "NBA_Win_Estimator_V41_DAILY.xlsx")


def test_request_and_confirm_are_passed_only_in_app_mode_and_only_where_they_apply(root):
    _standard(root)
    data = root / "data"
    request = root / "request.json"
    request.write_text('{"format": 1, "operation": "model"}', encoding="utf-8")

    code, output = _launch(root, "-Operation", "model", "-Request", str(request))
    assert code != 0 and "-Request is used only when the input source is the app" in output
    code, output = _launch(root, "-Operation", "full", "-Confirm")
    assert code != 0 and "-Confirm applies only to full, model and model-q1" in output
    assert not _calls(root)

    _input_source(data, json.dumps({"format": 1, "input_source": "app"}))
    code, output = _launch(root, "-Operation", "model", "-Request", str(request), "-Confirm")
    assert code == 0, output
    argv = _calls(root)[-1]
    assert argv[0] == "model" and argv[argv.index("--request") + 1] == str(request) and "--confirm" in argv

    calls = len(_calls(root))
    for arguments, message in (
        (("-Operation", "daily", "-Request", str(request), "-Confirm"), "-Confirm applies only"),
        (("-Operation", "model", "-Confirm"), "-Confirm applies only"),
        (("-Menu", "-Request", str(request), "-Confirm"), "-Confirm applies only"),
        (("-Operation", "model", "-Request", str(root / "missing.json")), "-Request must name an existing request"),
    ):
        code, output = _launch(root, *arguments)
        assert code != 0 and message in output, (arguments, output)
    assert len(_calls(root)) == calls


def test_an_invalid_input_source_file_stops_the_launcher_before_python(root):
    _standard(root)
    for text in ("{broken", '{"format": 1, "input_source": "excel"}', '{"input_source": "app"}', "[1]"):
        _input_source(root / "data", text)
        code, output = _launch(root, "-Operation", "daily")
        assert code != 0 and "input_source.json is not valid" in output, (text, output)
    assert not _calls(root) and not _synced(root)
    _input_source(root / "data", json.dumps({"format": 1, "input_source": "workbook"}))
    code, output = _launch(root, "-Operation", "daily")
    assert code == 0 and "--workbook" in _calls(root)[-1] and "Input source: app" not in output


def test_another_data_directory_uses_only_explicit_workbooks(root, tmp_path):
    _standard(root)
    data = tmp_path / "elsewhere"
    code, output = _launch(root, "-Operation", "daily", "-DataDirectory", str(data))
    assert code == 0, output
    assert "--workbook" not in _calls(root)[-1] and not _synced(root)
    code, output = _launch(root, "-Operation", "daily", "-DataDirectory", str(data),
                           "-Q1WorkbookPath", str(root / "outputs" / "NBA_Q1_Estimator_DAILY.xlsx"))
    assert code == 0 and _synced(root) == ["q1|NBA_Q1_Estimator_DAILY.xlsx"]
