"""Data status: the last operations, completeness and freshness, the exports, the journal and the backups."""

from pathlib import Path
from zipfile import BadZipFile

import streamlit as st

from nba_win_estimator import app_inputs
from nba_win_estimator.app import data, notes, runs, ui

BLOCK_TITLES = {"training": "Training", "market": "Total-line pricing", "q1": "Q1", "app": "Links"}


def _name(path: Path | None) -> str:
    return path.name if path else "None"


@st.cache_data(show_spinner=False, max_entries=8)
def _read_settings(full: str | None, q1: str | None, stamps: tuple) -> dict:
    return app_inputs.copy_workbook_settings(Path(full) if full else None, Path(q1) if q1 else None)


def _workbook_settings(full: Path | None, q1: Path | None) -> dict:
    """The settings of the workbooks, read again only when a file changes."""
    return _read_settings(str(full) if full else None, str(q1) if q1 else None,
                          tuple(ui.stamp(path) if path else None for path in (full, q1)))


def _setting_rows(settings: dict) -> list[dict]:
    return [{"block": BLOCK_TITLES[block], "setting": key, "value": value}
            for block, values in settings.items() for key, value in values.items() if value is not None]


def _switch_to_app(current, allowed: bool) -> None:
    candidates = app_inputs.workbook_candidates(current.data_dir.parent / "outputs")
    saved = (app_inputs.inputs_dir(current.data_dir) / app_inputs.SETTINGS_FILE).is_file()
    st.write("After the switch the launcher reads lines, flags, scores and settings from `data/inputs`, never from "
             "the workbook input sheets, and refreshes the workbooks as view-only copies. Lines, flags and scores "
             "are not copied: enter the current ones on the Inputs and Results pages.")
    preview = None
    if saved:
        st.caption("Settings are already saved in the app (`data/inputs/settings.json`). They are kept and no "
                   "workbook is read.")
    else:
        left, right = st.columns(2)
        full = left.selectbox("Copy the settings of the workbook", [None, *candidates["full"]], format_func=_name,
                              index=1 if candidates["full"] else 0, key="switch_full", disabled=not allowed)
        q1 = right.selectbox("and of the Q1 workbook", [None, *candidates["q1"]], format_func=_name,
                             index=1 if candidates["q1"] else 0, key="switch_q1", disabled=not allowed)
        if not candidates["full"] and not candidates["q1"]:
            st.caption("No input workbook was found in `outputs`; every setting will use its default.")
        try:
            preview = _workbook_settings(full, q1)
        except (OSError, ValueError, KeyError, BadZipFile) as error:
            st.error(f"The workbook settings could not be read: {error}")
            return
        st.caption("These settings are copied once. Blank settings use their defaults.")
        ui.show(_setting_rows(preview), {"block": "Block", "setting": "Setting", "value": "Value"},
                key="switch_preview")
    if st.button("Switch to the app", type="primary", icon=":material/swap_horiz:", disabled=not allowed,
                 key="switch_to_app"):
        names = [path.name for path in (full, q1) if path] if preview is not None else []
        try:
            app_inputs.set_input_source(current.data_dir, app_inputs.APP, settings=preview,
                                        copied_from={"workbooks": names} if preview is not None else None)
        except (app_inputs.InputError, ValueError, OSError) as error:
            ui.errors_box("The input source was not switched", getattr(error, "errors", [str(error)]))
        else:
            st.rerun()


def _switch_to_workbooks(current, allowed: bool) -> None:
    candidates = app_inputs.workbook_candidates(current.data_dir.parent / "outputs")
    full = candidates["full"][0] if candidates["full"] else None
    q1 = candidates["q1"][0] if candidates["q1"] else None
    st.write("After the switch the launcher reads the workbook input sheets and control panels again. Values "
             "saved in the app stay in `data/inputs` but are not read.")
    if full is None and q1 is None:
        st.warning("No input workbook was found in `outputs`. After the switch the launcher has no workbook to read "
                   "inputs and settings from. Build or restore the workbooks first.", title="No input workbook")
    else:
        try:
            differences = app_inputs.settings_differences(app_inputs.load_settings(current.data_dir),
                                                          _workbook_settings(full, q1))
        except (OSError, ValueError, KeyError, BadZipFile) as error:
            st.error(f"The settings could not be compared: {error}")
        else:
            st.caption(f"Compared with `{_name(full)}` and `{_name(q1)}`, the workbooks the launcher reads. A blank "
                       "workbook value means its cell is empty and the default applies.")
            if differences:
                st.warning(f"{len(differences)} settings differ. The workbook values apply again after the switch.",
                           title="Settings that change")
                ui.show([{**row, "block": BLOCK_TITLES[row["block"]]} for row in differences],
                        {"block": "Block", "setting": "Setting", "app": "App (now)", "workbook": "Workbook (after)"},
                        key="switch_differences")
            else:
                st.caption("The app and the workbooks hold the same settings.")
    checked = st.checkbox("I have checked the settings that change", key="switch_checked", disabled=not allowed)
    if st.button("Switch to the workbooks", icon=":material/swap_horiz:", disabled=not (allowed and checked),
                 key="switch_to_workbooks"):
        try:
            app_inputs.set_input_source(current.data_dir, app_inputs.WORKBOOK)
        except (app_inputs.InputError, ValueError, OSError) as error:
            ui.errors_box("The input source was not switched", getattr(error, "errors", [str(error)]))
        else:
            st.rerun()


current = ui.page_header("Data status", "What the last launcher operations did and how current the data is.")
if data.launcher_running(current):
    st.warning("A launcher operation is running now. Its results appear when it finishes.")

st.subheader("Input source")
state = ui.input_state(current)
busy = None if current.demo else runs.busy_reason(current.data_dir)
allowed = not current.demo and not busy
if state.source is None:
    st.error(state.error, title="Input source file is not valid")
    record = {}
else:
    record = app_inputs.source_record(current.data_dir)
    source_text = "the app (`data/inputs`)" if state.source == app_inputs.APP else "the workbooks"
    st.write(f"The launcher reads its inputs from **{source_text}**."
             + (f" Switched {record['changed_at_utc']}." if record.get("changed_at_utc") else ""))
if current.demo:
    st.caption(notes.DEMO_INPUTS_TEXT)
elif busy:
    st.caption(f"The input source cannot be switched now. {busy}")
if state.source == app_inputs.APP:
    with st.expander("Switch back to the workbooks"):
        _switch_to_workbooks(current, allowed)
else:
    with st.expander("Switch to the app", expanded=state.source is None):
        _switch_to_app(current, allowed)

full_status = ui.table("control_status")
q1_status = ui.table("q1_control_status")
left, right = st.columns(2)
with left:
    st.subheader("Full game")
    if ui.available(full_status):
        items = data.key_values(full_status)
        ui.status_box(items.get("Operation Status"), f"{items.get('Last Operation', '')}: {items.get('Message', '')}")
        freshness = items.get("Team Box Score Freshness", "")
        if freshness and freshness != "Fresh" and freshness != "Not checked":
            ui.stale_note()
        ui.show([{"item": key, "value": value} for key, value in items.items()], {"item": "Item", "value": "Value"},
                key="status_full")
with right:
    st.subheader("Q1")
    if ui.available(q1_status):
        items = data.key_values(q1_status)
        ui.status_box(items.get("Operation Status"),
                      f"{items.get('Last Q1 Operation', '')}: {items.get('Message', '')}")
        ui.show([{"item": key, "value": value} for key, value in items.items()], {"item": "Item", "value": "Value"},
                key="status_q1")

st.subheader("Operation log")
log = ui.table("operation_log")
if ui.available(log):
    ui.show(log.rows, {"completed_at_utc": "Completed UTC", "operation": "Operation", "status": "Status",
                       "message": "Message", "api_attempts": "API requests", "rate_limited": "HTTP 429",
                       "elapsed_seconds": "Seconds"}, formats={"elapsed_seconds": "%.1f"}, key="status_log")

st.subheader("Journal")
health = data.journal_health(current.journal)
if health["state"] == data.OK:
    cols = st.columns(4)
    cols[0].metric("Schema version", health["schema_version"],
                   help=f"This code expects version {health['expected_schema_version']}.")
    cols[1].metric("Forecasts", health["tables"].get("forecasts", 0))
    cols[2].metric("Results", health["tables"].get("results", 0))
    cols[3].metric("Market lines", health["tables"].get("market_lines", 0))
    if health["schema_version"] != health["expected_schema_version"]:
        st.error("The journal schema differs from the one this code expects. Run Daily Update before relying on it.")
    st.caption(f"Latest forecast {health.get('latest_forecast_utc') or '–'} · latest result "
               f"{health.get('latest_result_utc') or '–'} · opened read-only.")
elif health["state"] == data.MISSING:
    st.info("No journal yet. Daily Update creates it.")
else:
    st.error(f"The journal could not be read: {health.get('error')}")

st.subheader("Exports")
inventory = data.export_inventory(current)
missing = [row for row in inventory if row["state"] != data.OK]
if missing:
    st.caption(f"{len(missing)} of {len(inventory)} exports are not there yet or could not be read.")
ui.show(inventory, {"export": "Export", "file": "File", "state": "State", "modified_utc": "Modified UTC",
                    "size_bytes": "Bytes", "missing_columns": "Columns an older export lacks"},
        formats={"size_bytes": "%d"}, key="status_exports")

st.subheader("Backups")
saved = data.backups(current)
if saved:
    ui.show(saved, {"backup": "Backup", "created_utc": "Created UTC", "modified_utc": "Modified UTC",
                    "receipt": "Receipt"}, key="status_backups")
else:
    st.caption("No backup folder yet. Operation 9 Backup Database writes one.")
