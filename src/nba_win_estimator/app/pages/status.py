"""Data status: the last operations, completeness and freshness, the exports, the journal and the backups."""

import streamlit as st

from nba_win_estimator.app import data, ui

current = ui.page_header("Data status", "What the last launcher operations did and how current the data is.")
if data.launcher_running(current):
    st.warning("A launcher operation is running now. Its results appear when it finishes.")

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
