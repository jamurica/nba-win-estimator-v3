"""Shared display helpers of the app pages: cached reads, tables, banners and notes.

The helpers select, rename and format columns. They never derive a forecast, a metric or a price; those come from the
exports.
"""

from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

import pandas as pd
import streamlit as st

from ..v41_market import SMALL_SAMPLE
from . import data, notes
from .paths import AppPaths, from_environment

POINTS, PROBABILITY, ODDS, SIGNED, COUNT = "%.1f", "percent", "%.2f", "%+.1f", "%d"


def paths() -> AppPaths:
    return from_environment()


def stamp(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_mtime_ns, stat.st_size


@st.cache_data(show_spinner=False, max_entries=128)
def _load(data_dir: str, demo: bool, key: str, stamp: tuple[int, int] | None) -> data.Table:
    return data.read_table(AppPaths(Path(data_dir), demo), key)


def table(key: str) -> data.Table:
    """A registered export, read again only when the file changes."""
    current = paths()
    return _load(str(current.data_dir), current.demo, key, stamp(data.path_of(current, key)))


def available(table: data.Table, *, quiet: bool = False) -> bool:
    """Say when an export is missing, unreadable or older than its writer; True when it has rows to show."""
    if table.state == data.MISSING:
        if not quiet:
            st.info(f"{table.title}: `{table.path.name}` is not there yet. The pipeline writes it on its next run.")
        return False
    if table.state == data.UNREADABLE:
        st.error(f"{table.title}: `{table.path.name}` could not be read. {table.error}")
        return False
    if table.missing_columns and not quiet:
        st.caption(f"{table.title}: this export predates {len(table.missing_columns)} newer columns "
                   f"({', '.join(table.missing_columns[:4])}{', …' if len(table.missing_columns) > 4 else ''}). "
                   "They appear after the next run.")
    return bool(table.rows)


def frame(rows: Iterable[Mapping], columns: Mapping[str, str], numeric: Iterable[str] = ()) -> pd.DataFrame:
    """The chosen export columns under display labels, with the numeric ones parsed."""
    output = pd.DataFrame([{label: row.get(source) for source, label in columns.items()} for row in rows],
                          columns=list(columns.values()))
    for source in numeric:
        label = columns[source]
        output[label] = pd.to_numeric(output[label], errors="coerce")
    return output


def show(rows: Sequence[Mapping], columns: Mapping[str, str], *, formats: Mapping[str, str] | None = None,
         height: int | None = None, key: str | None = None) -> None:
    """Show rows as a table. ``formats`` maps a source column to a number format and makes it numeric."""
    formats = dict(formats or {})
    output = frame(rows, columns, numeric=formats)
    config = {columns[source]: st.column_config.NumberColumn(format=fmt) for source, fmt in formats.items()}
    st.dataframe(output, hide_index=True, column_config=config, width="stretch", key=key,
                 **({"height": height} if height else {}))


def page_header(title: str, caption: str = "") -> AppPaths:
    current = paths()
    st.title(title)
    if caption:
        st.caption(caption)
    if current.demo:
        st.warning(notes.DEMO_TEXT)
    return current


def tier_note() -> None:
    st.info(notes.TIER_NOTE)


def fair_odds_note() -> None:
    st.caption(notes.FAIR_ODDS_TEXT)


def stale_note() -> None:
    st.warning(notes.STALE_TEXT)


def small_sample(settled: object) -> str:
    count = data.number(settled)
    return "Preliminary" if count is not None and count < SMALL_SAMPLE else ""


def status_box(state: str | None, message: str) -> None:
    """A slate or operation status in the colour the workbooks used: red for errors and stale data."""
    text = f"**{state or 'Unknown'}**. {message}" if message else f"**{state or 'Unknown'}**"
    lowered = (state or "").lower()
    if lowered in {"error", "stale"}:
        st.error(text)
    elif lowered in {"fallback", "review", "partial"}:
        st.warning(text)
    elif lowered in {"ready", "success", "issued"}:
        st.success(text)
    else:
        st.info(text)


def rows_where(table: data.Table, **conditions: str | None) -> list[dict]:
    return [row for row in table.rows if all(row.get(name) == value for name, value in conditions.items())]
