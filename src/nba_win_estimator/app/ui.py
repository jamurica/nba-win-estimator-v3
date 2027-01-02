"""Shared display helpers of the app pages: cached reads, tables, banners and notes.

The helpers select, rename and format columns. They never derive a forecast, a metric or a price; those come from the
exports.
"""

import sqlite3
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from .. import app_inputs, market_store, pregame, pregame_store, run_state
from ..current_data import LEAGUE_ZONE
from ..daily_forecast import CURRENT_OUTPUT, learning_games
from ..model_registry import REGISTRY_DIR
from ..total_shrink import setting as shrink_setting
from ..training_games import TrainingCheck, training_check
from ..v40_daily_view import WARSAW as WARSAW
from ..v41_market import SMALL_SAMPLE
from . import data, notes, runs
from .paths import AppPaths, from_environment

LEFTOVERS_SHOWN = 8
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
         height: int | None = None, key: str | None = None, pinned: Iterable[str] = (),
         alt: str | None = None, style: Callable[[pd.DataFrame], object] | None = None,
         helps: Mapping[str, str] | None = None, widths: Mapping[str, int] | None = None) -> None:
    """Show rows as a table. ``formats`` maps a source column to a number format and makes it numeric; ``pinned``
    source columns stay visible while the table scrolls sideways. ``style`` turns the finished frame into a styled one,
    and ``helps`` and ``widths`` give source columns a help text and a width in pixels."""
    formats = dict(formats or {})
    output = frame(rows, columns, numeric=formats)
    helps, widths, pinned = helps or {}, widths or {}, set(pinned)
    config = {}
    for source in {*formats, *pinned, *helps, *widths}:
        settings = {"help": helps.get(source), "width": widths.get(source), "pinned": source in pinned or None}
        config[columns[source]] = (st.column_config.NumberColumn(format=formats[source], **settings) if source in formats
                                   else st.column_config.Column(**settings))
    st.dataframe(style(output) if style else output, hide_index=True, column_config=config, width="stretch", key=key,
                 **({"height": height} if height else {}), **({"alt": alt} if alt else {}))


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


def q1_grades_note(shown: bool = True) -> None:
    """The sentence beside every place that shows a grade of a Q1 line."""
    if shown:
        st.caption(notes.Q1_GRADES_TEXT)


def t2_note() -> None:
    st.info(notes.T2_NOTE.format(w=shrink_setting().w))


def t2_prices() -> dict[str, dict]:
    """The T2 price of the line shown for each fixture (market_t2.csv), keyed by fixture ID."""
    prices = table("market_t2")
    if not available(prices, quiet=True):
        return {}
    return {row["fixture_id"]: row for row in prices.rows if row.get("shown") == "Yes"}


def fair_odds_note() -> None:
    st.caption(notes.FAIR_ODDS_TEXT)


def stale_note() -> None:
    st.warning(notes.STALE_TEXT)


def small_sample(settled: object) -> str:
    count = data.number(settled)
    return "Preliminary" if count is not None and count < SMALL_SAMPLE else ""


def status_box(state: str | None, message: str) -> None:
    """A slate or operation status in its colour: red for errors and stale data."""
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


@dataclass(frozen=True, slots=True)
class InputState:
    """Whether the input pages may save and start runs, and why not."""

    source: str | None  # "workbook", "app", or None when input_source.json is invalid
    error: str = ""
    blocked: str = ""  # Why nothing can be saved or started now; empty when it can.

    @property
    def writable(self) -> bool:
        return not self.blocked


def input_state(current: AppPaths) -> InputState:
    """The input source and whether saving is allowed: never on the Demo, only from the app, never during a run."""
    try:
        source = app_inputs.input_source(current.data_dir)
    except ValueError as error:
        return InputState(None, str(error), f"{error}. Choose the input source again on the Data status page.")
    if current.demo:
        return InputState(source, blocked=notes.DEMO_INPUTS_TEXT)
    if source != app_inputs.APP:
        return InputState(source, blocked=notes.WORKBOOK_SOURCE_TEXT)
    reason = runs.busy_reason(current.data_dir)
    return InputState(source, blocked=reason or "")


def input_banner(state: InputState) -> None:
    """Say why a page is view-only: the Demo, the old input source, an invalid source file or a running operation."""
    if state.source is None:
        st.error(state.blocked, title="Input source file is not valid")
    elif state.blocked and state.source == app_inputs.APP and not paths().demo:
        st.warning(state.blocked, icon=":material/hourglass_top:")
    elif state.blocked:
        st.info(state.blocked, icon=":material/visibility:")


def errors_box(title: str, errors: Sequence[str]) -> None:
    st.error("\n".join(f"- {error}" for error in errors), title=title)


def now() -> datetime:
    """The time that decides the current NBA dates and the closing-line window: the Demo's own time on the Demo."""
    if paths().demo:
        from .demo import AS_OF

        return datetime.fromisoformat(AS_OF)
    return datetime.now(UTC)


def league_today() -> date:
    return datetime.now(UTC).astimezone(LEAGUE_ZONE).date()


@st.cache_data(show_spinner="Reading the stored results", ttl=300)
def _training_check(data_dir: str, day: date, stamps: tuple):
    path = Path(data_dir)
    return training_check(path, learning_games(path))


def training_preview(current: AppPaths) -> tuple[TrainingCheck | None, str]:
    """What 12 Train Ensemble Candidate would use now, or None and why that cannot be told."""
    output = current.data_dir / CURRENT_OUTPUT
    files = (output / "forecast_ledger.sqlite3", output / "operations_log.json",
             current.data_dir / REGISTRY_DIR / "registry.json")
    try:
        return _training_check(str(current.data_dir), league_today(), tuple(stamp(path) for path in files)), ""
    except (OSError, ValueError, KeyError, sqlite3.Error) as error:
        return None, str(error) or type(error).__name__


def leftovers_box(current: AppPaths) -> None:
    """What an interrupted run left behind. The app only shows it; it never deletes anything."""
    if current.demo or runs.busy_reason(current.data_dir):
        return
    found = run_state.leftovers(current.data_dir)
    if not found:
        return
    base = current.data_dir.parent
    lines = [f"- `{path.relative_to(base) if path.is_relative_to(base) else path}`: {text}"
             for path, text in ((item.path, item.text) for item in found[:LEFTOVERS_SHOWN])]
    if len(found) > LEFTOVERS_SHOWN:
        lines.append(f"- and {len(found) - LEFTOVERS_SHOWN} more")
    st.warning("\n".join(lines) + "\n\nNothing is deleted automatically, and none of this blocks a new run.",
               title="Left by an interrupted run")


def start_job(current: AppPaths, steps: Sequence[runs.Step], label: str) -> list[str]:
    """Start a run; an empty list on success, otherwise every reason it was refused."""
    try:
        runs.start_run(current.data_dir, steps, label=label)
    except runs.RunRefused as error:
        return error.errors
    except OSError as error:
        return [f"The run could not start: {error}"]
    st.session_state["run_started"] = label
    st.cache_data.clear()
    return []


@st.cache_data(show_spinner=False, max_entries=8)
def _offers(path: str, day: str | None, demo: bool, stamps: tuple) -> list[pregame.Offer]:
    return pregame.offers(pregame_store.read(Path(path), day=day, read_only=demo))


def offers(current: AppPaths, day: str | None = None) -> list[pregame.Offer]:
    """What the bookmakers showed at every fetch before the games, of one NBA date or of all. Nothing when the file
    cannot be read: ``market_entries`` says so."""
    path = market_store.store_path(current.data_dir)
    try:
        return _offers(str(path), day, current.demo, (stamp(path), stamp(path.with_name(f"{path.name}-journal"))))
    except (ValueError, OSError):
        return []


def market_entries(current: AppPaths) -> tuple[tuple[market_store.Entry, ...], str]:
    """Everything typed beside the lines, and why it could not be read. A damaged file never stops a page."""
    try:
        return market_store.read(market_store.store_path(current.data_dir), read_only=current.demo), ""
    except (ValueError, OSError) as error:
        return (), str(error)
