"""Data status: the last operations, completeness and freshness, the exports, the journal and the backups."""

import streamlit as st

from nba_win_estimator import app_inputs
from nba_win_estimator.app import data, notes, runs, ui


def _switch_to_app(current, allowed: bool) -> None:
    saved = (app_inputs.inputs_dir(current.data_dir) / app_inputs.SETTINGS_FILE).is_file()
    st.write("Version 5 reads lines, flags, scores and settings only from the app (`data/inputs`). Until you press the "
             "button, no operation runs and the input pages are view-only. No workbook is opened, changed or deleted.")
    if saved:
        st.caption("Settings are already saved in the app (`data/inputs/settings.json`). They are kept.")
    else:
        st.warning("No settings are saved in the app: every value will use its default. Settings that exist only in a "
                   "workbook are not copied. Enter them on the Settings page after the switch, or switch in version "
                   "4.9.1 first, which copies them.", title="Settings start from their defaults")
    if st.button("Use the app as the input source", type="primary", icon=":material/swap_horiz:", disabled=not allowed,
                 key="switch_to_app"):
        try:
            app_inputs.set_input_source(current.data_dir, app_inputs.APP)
        except (app_inputs.InputError, ValueError, OSError) as error:
            ui.errors_box("The input source was not switched", getattr(error, "errors", [str(error)]))
        else:
            st.rerun()


current = ui.page_header("Data status", "What the last launcher operations did and how current the data is.")
if data.launcher_running(current):
    st.warning("A launcher operation is running now. Its results appear when it finishes.")
ui.leftovers_box(current)

st.subheader("Input source")
state = ui.input_state(current)
busy = None if current.demo else runs.busy_reason(current.data_dir)
allowed = not current.demo and not busy
if state.source == app_inputs.APP:
    record = app_inputs.source_record(current.data_dir)
    st.write("Operations read their inputs from **the app** (`data/inputs`)."
             + (f" Switched {record['changed_at_utc']}." if record.get("changed_at_utc") else ""))
else:
    if state.source is None:
        st.error(state.error, title="Input source file is not valid")
    else:
        st.error("The app is not the input source yet: `data/inputs/input_source.json` names the workbooks or is "
                 "missing. No operation runs until you switch.", title="Switch the input source")
    if busy:
        st.caption(f"The input source cannot be switched now. {busy}")
    _switch_to_app(current, allowed)
if current.demo:
    st.caption(notes.DEMO_INPUTS_TEXT)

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
