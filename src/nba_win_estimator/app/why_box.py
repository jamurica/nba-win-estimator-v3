"""Why this forecast, and What if: two parts of Game detail that only read."""

from collections.abc import Mapping

import pandas as pd
import streamlit as st

from .. import forecast_parts, season_store, what_if
from ..current_model import FrozenV3Model
from ..daily_forecast import MODEL_PARAMETERS
from ..v41_market import registry_loader as ensembles
from . import ui, why
from .paths import AppPaths
from .today_rows import number

_PROBLEMS = (OSError, ValueError, KeyError, TypeError, AttributeError, ArithmeticError)


@st.cache_resource(show_spinner="Loading the model…", max_entries=2)
def _loaders(data_dir: str, stamp: object) -> tuple:
    from pathlib import Path

    from ..q1_market import registry_loader

    folder = Path(data_dir)
    return ensembles(folder), registry_loader(folder), lambda version: FrozenV3Model.load(folder / MODEL_PARAMETERS)


def _load(current: AppPaths) -> tuple:
    return _loaders(str(current.data_dir), ui.stamp(current.data_dir / MODEL_PARAMETERS))


@st.cache_data(show_spinner=False, max_entries=32)
def _parts(_current: AppPaths, data_dir: str, stamp: object, saved: object, fixture: str, model: str, version: str, margin: float,
           total: float) -> forecast_parts.Parts:
    rows = forecast_parts.journal_rows(_current.journal, fixture)
    load, _, champion = _load(_current)
    if model == "Champion":
        return forecast_parts.explain_champion(rows, version, margin, total, champion)
    kept = season_store.read(season_store.store_path(_current.data_dir), season_store.SPLIT, read_only=True)
    return forecast_parts.explain_ensemble(rows, version, margin, total, load, lambda key: kept[key].body if key in kept else None)


def why_this(current: AppPaths, game: Mapping) -> None:
    """The parts of the stored forecast of the ensemble or of the Champion."""
    st.subheader("Why this forecast")
    known = [model for model in why.LABELS if number(game.get(f"{model.lower()}_margin")) is not None]
    if not known:
        st.caption("No forecast is stored for this game.")
        return
    model = st.segmented_control("Model", known, default=known[0], key="why_model", label_visibility="collapsed") or known[0]
    margin, total = (number(game[f"{model.lower()}_{name}"]) for name in ("margin", "total"))
    try:
        parts = why.demo_parts(margin, total) if current.demo else _parts(
            current, str(current.data_dir), ui.stamp(current.journal), ui.stamp(season_store.store_path(current.data_dir)),
            game["fixture_id"], model, str(game.get(f"{model.lower()}_version") or ""), margin, total)
    except forecast_parts.PartsError as error:
        st.caption(f"{error}.")
        return
    except _PROBLEMS as error:
        st.caption(f"This forecast cannot be split: {error}")
        return
    rows, sentence = why.tables(parts)
    st.markdown(sentence)
    st.table(pd.DataFrame(rows), hide_index=True, border="horizontal", width="content",
             alt="The parts of the forecast in points of the home margin and of the total")
    st.caption(" ".join((why.PARTS_TEXT, *why.notes(parts))))


def _demo_prices(game: Mapping, q1: Mapping, odds: object) -> dict[str, dict]:
    found = {}
    for market, row, prefix in ((what_if.FULL, game, "market"), *((name, q1, name) for name in what_if.MARKETS)):
        values = {name: number(row.get(f"{prefix}_{name}")) for name in ("line", "p_over", "ev", "ev_robust")}
        if None not in values.values():
            price = number(game.get("market_odds")) if market == what_if.FULL else number(odds)
            found[market] = {**values, "p_under": 1 - values["p_over"], "odds": price or 1.85, "side": row.get(f"{prefix}_side"),
                             "tier": row.get(f"{prefix}_tier"), "tier_reason": row.get(f"{prefix}_tier_reason")}
    return found


def _bases(current: AppPaths, game: Mapping) -> dict[str, what_if.Base]:
    """The stored prices of a game that can be worked out again."""
    ensemble, q1, _ = _load(current)
    found = {}
    if (line := number(game.get("market_line"))) is not None:
        try:
            found[what_if.FULL] = what_if.full_base(current.journal, game["fixture_id"], line, ensemble)
        except what_if.TrialError:
            pass
    return found | what_if.q1_bases(current.journal, game["fixture_id"], q1)


def what_if_box(current: AppPaths, game: Mapping, q1: Mapping | None) -> None:
    """Another line and other odds for a stored price, at once and without saving anything."""
    st.subheader("What if")
    fixture = game["fixture_id"]
    try:
        bases = _demo_prices(game, q1 or {}, 1.85) if current.demo else _bases(current, game)
    except _PROBLEMS as error:
        st.caption(f"The stored prices cannot be read for a trial: {error}")
        return
    if not bases:
        st.caption("There is no stored price of the present method to try from. Type a line on Inputs first.")
        return
    st.info(why.TRIAL_TEXT, icon=":material/science:")
    with st.container(horizontal=True, vertical_alignment="bottom"):
        market = st.selectbox("Stored line", list(bases), format_func=why.TARGETS.get, key=f"trial_market_{fixture}", width=220)
        base = bases[market]
        stored = base if current.demo else base.stored
        own_line = base["line"] if current.demo else base.line
        own_odds = base["odds"] if current.demo else what_if.stored_odds(base)
        # The stored numbers are in the keys, so a newly stored line starts a new trial.
        key = f"{fixture}_{market}_{own_line}_{own_odds}"
        line = st.number_input("Line to try", value=float(own_line), step=0.5, format="%.1f", key=f"trial_line_{key}", width=150)
        odds = st.number_input("Odds to try", value=float(own_odds), min_value=1.01, max_value=100.0, step=0.01, format="%.2f",
                               key=f"trial_odds_{key}", width=150)
    line, odds = round(line * 2) / 2, round(odds, 4)
    rows = [why.price_row("Stored", stored, own_line, own_odds)]
    problem = ""
    try:
        price = why.demo_trial(market, base, line, odds) if current.demo else what_if.try_line(base, line, odds)
    except _PROBLEMS as error:
        problem = str(error)
    else:
        rows.append(why.price_row("Trial", price, line, odds))
    st.table(pd.DataFrame(rows), hide_index=True, border="horizontal", alt="The stored price and the trial side by side")
    if problem:
        st.warning(problem, icon=":material/edit_off:")
    elif market == what_if.FULL and "t2_p_over" in price:
        st.caption(f"The published price (T2) at the trial line: over {price['t2_p_over']:.1%}, under {price['t2_p_under']:.1%}.")
