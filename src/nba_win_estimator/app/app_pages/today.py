"""Today: the forecasts of one NBA date, their fair odds, the priced total lines and Q1, one row per game."""

import pandas as pd
import streamlit as st

from nba_win_estimator import market_values
from nba_win_estimator.app import (
    evening,
    input_wizard,
    mark_box,
    market_rows,
    notes,
    player_rows,
    today_rows,
    ui,
    why_box,
)
from nba_win_estimator.app.dates import ARCHIVE, date_label, split_dates
from nba_win_estimator.members import BASE_MEMBERS, KNOWN_MEMBERS, STRENGTH_MEMBER, span
from nba_win_estimator.v40_daily_view import COMPONENTS, RANGE_METRICS

RANGE_LABELS = {"home": "home", "away": "away", "total": "total", "margin": "margin", "home_win": "home win"}
MODELS = ("Champion", *COMPONENTS, "ensemble")
ADVANCED = "today_advanced"  # One choice for both tabs, kept as long as the browser session.
INTERVALS = {"home_points": "Home points", "away_points": "Away points", "margin": "Home margin", "total": "Total"}

ui.page_header("Today", "Forecasts issued before tipoff, one row per game. NBA dates are US Eastern; tipoff is "
                        "Poland time.")
current = ui.paths()
evening.box(current)
daily = ui.table("daily_ensemble")
if not ui.available(daily):
    st.stop()
status = next((row for row in daily.rows if row.get("row_type") == "status"), None)
games = [row for row in daily.rows if row.get("row_type") == "game"]
moment = ui.now()
dates, archive = split_dates([*games, *([status] if status else [])], moment)
if not dates and not archive:
    st.info("No forecast has been issued yet. Run Daily Update.")
    st.stop()
day = ARCHIVE  # With no current date there is nothing to choose between: the archive opens on its newest date.
if dates:
    day = st.radio("NBA date", [*dates, *([ARCHIVE] if archive else [])], horizontal=True, key="today_date",
                   format_func=lambda value: date_label(value, moment))
if day == ARCHIVE:
    day = st.selectbox("Archive date", archive, key="today_archive_date")
if status and status.get("game_date") == day:
    ui.status_box((status.get("state") or "").capitalize(), status.get("message") or "")
    if status.get("box_scores_through"):
        st.caption(f"Team box scores through {status['box_scores_through']}.")
slate = sorted((row for row in games if row.get("game_date") == day), key=lambda row: row.get("tipoff_pl") or "")
if not slate:
    st.info("No forecast issued for this date.")
    st.stop()
if any(row.get("forecast_data_status") == "Stale" for row in slate) or (status or {}).get("state") == "Stale":
    ui.stale_note()

for row in slate:
    row["matchup"] = f"{row.get('away_team_id')} @ {row.get('home_team_id')}"
    row["wide_ranges"] = ", ".join(label for metric, label in RANGE_LABELS.items()
                                   if row.get(f"range_wide_{metric}") == "1")

q1 = ui.table("q1_forecasts")
q1_rows = [row for row in q1.rows if row.get("row_type") == "game" and row.get("game_date") == day] \
    if ui.available(q1, quiet=True) else []
q1_of = {row.get("fixture_id"): row for row in q1_rows}
entries, market_problem = ui.market_entries(current)
typed = {row["fixture_id"]: market_rows.values_of(entries, row) for row in slate}
default_odds = dict(zip(("full", "q1"), input_wizard.default_odds(current.data_dir), strict=True))


def _radar() -> None:
    """The games ahead where my bookmaker stands far from the others. It keeps its place, so no open tab is closed."""
    with st.container():
        if market_problem:
            st.error(market_problem, title="Your odds and market lines cannot be read")
        found, apart = market_rows.radar(slate, entries, moment, ui.offers(current, day))
        if found:
            st.info("\n".join(f"- {item.text}" for item in found) + f"\n\n{notes.RADAR_TEXT}", title="Line radar",
                    icon=":material/radar:")
        if apart:
            st.caption(f"Your line and the market line are from more than 10 minutes apart: {', '.join(apart)}. Confirm on Inputs that "
                       "both are current, or fetch tonight's lines again.")


_radar()


def _keep(key: str) -> None:
    st.session_state[ADVANCED] = bool(st.session_state[key])


def _advanced(tab: str) -> bool:
    """The switch between the short view and the full tables, the same in both tabs."""
    key = f"today_advanced_{tab}"
    st.session_state[key] = st.session_state.get(ADVANCED, False)
    return st.toggle("Advanced stats", key=key, on_change=_keep, args=(key,),
                     help="The full tables of Total lines and Q1: every price, probability, EV, reason, result and time.")


def _returns(rows: list[dict]) -> None:
    """Warn about players who may play their first game after a long absence."""
    found = [f"- {row['matchup']}: {text}" for row in rows
             if (text := (q1_of.get(row.get("fixture_id")) or {}).get("returning_players"))]
    if found:
        st.warning("\n".join(found) + f"\n\n{notes.RETURN_TOTAL_TEXT}", title="First game back",
                   icon=":material/personal_injury:")


def _short(rows: list[dict], alt: str) -> None:
    st.markdown(notes.SIGNAL_LINE)
    st.table(pd.DataFrame(today_rows.dimmed(rows)), hide_index=True, border="horizontal", alt=alt)
    st.caption(f"{notes.CAUTIOUS_EV_TEXT} The grade uses it. A grey row is a PASS, so no bet: its pick only says which way the model leans.")
    if any("EV at your odds" in row for row in rows):
        st.caption("**Your odds** are those you typed on Inputs, or your default. **EV at your odds** is the cautious EV at these odds, and "
                   "**Wins needed** how often such a bet has to win to break even. The stored signal and its grade do not change with them.")


def _my_odds(market: str) -> bool:
    """Whether odds of my own were typed for this market on this date. Without any, the tables stay as short as before."""
    return any(own.first or own.second for values in typed.values() for own in values.own.values() if own.market.startswith(market))


def _total_prices() -> dict[str, dict]:
    if not _my_odds("full"):
        return {}
    found = {}
    for row in slate:
        line, side = today_rows.number(row.get("market_line")), row.get("market_side")
        price = None if line is None or not side else market_rows.my_price(
            typed[row["fixture_id"]].own.get(market_values.key(row, "full")), line, side, default=default_odds["full"] or 1.85,
            stored_odds=today_rows.number(row.get("market_odds")), p_over=today_rows.number(row.get("market_p_over")),
            ev=today_rows.number(row.get("market_ev")), robust=today_rows.number(row.get("market_ev_robust")))
        found[row["fixture_id"]] = market_rows.price_cells(price)
    return found


def _q1_prices() -> dict[str, dict]:
    if not _my_odds("q1"):
        return {}
    journal, found = ui.table("q1_journal"), {}
    stored = {row.get("fixture_id"): row.get("odds") for row in sorted(
        journal.rows if ui.available(journal, quiet=True) else [], key=lambda row: int(row.get("revision") or 0))}
    for row in q1_rows:
        market, values = today_rows.best_q1(row), typed.get(row.get("fixture_id"))
        price = None if market is None else market_rows.my_price(
            values.own.get(market_values.key(row, market_rows.Q1_OF[market])) if values else None,
            today_rows.number(row[f"{market}_line"]), row[f"{market}_side"], default=default_odds["q1"] or 1.85,
            stored_odds=today_rows.number(stored.get(row.get("fixture_id"))), p_over=today_rows.number(row.get(f"{market}_p_over")),
            ev=today_rows.number(row.get(f"{market}_ev")), robust=today_rows.number(row.get(f"{market}_ev_robust")))
        found[row["fixture_id"]] = market_rows.price_cells(price)
    return found


def _reasons() -> dict[str, list[str]]:
    """Why our chance may be wrong, by fixture, from what the journal knew before tipoff."""
    journal, statuses = ui.table("q1_journal"), player_rows.stored_statuses()
    inputs = [row for row in journal.rows if row.get("game_date") == day] if ui.available(journal, quiet=True) else []
    return {row["fixture_id"]: market_rows.reasons_of(row, market_rows.sides_of(row, statuses, inputs, entries), entries) for row in slate}


reasons = _reasons()

forecasts, lines, q1_tab, winner_tab, detail = st.tabs(["Forecasts", "Total lines", "Q1", "Winner (Test)", "Game detail"])

with forecasts:
    ui.show(slate, {
        "tipoff_pl": "Tipoff", "matchup": "Game", "state": "State", "forecast_data_status": "Data status",
        "ensemble_home": "Home pts", "ensemble_away": "Away pts", "ensemble_total": "Total",
        "ensemble_margin": "Home margin", "ensemble_home_win": "Home win", "ensemble_fair_odds_home": "Fair odds home",
        "ensemble_fair_odds_away": "Fair odds away", "champion_home_win": "Champion home win",
        "champion_fair_odds_home": "Champion fair odds home", "champion_fair_odds_away": "Champion fair odds away",
        "range_inputs": "Member inputs", "wide_ranges": "Wide member range",
    }, formats={
        "ensemble_home": ui.POINTS, "ensemble_away": ui.POINTS, "ensemble_total": ui.POINTS,
        "ensemble_margin": ui.SIGNED, "ensemble_home_win": ui.PROBABILITY, "ensemble_fair_odds_home": ui.ODDS,
        "ensemble_fair_odds_away": ui.ODDS, "champion_home_win": ui.PROBABILITY,
        "champion_fair_odds_home": ui.ODDS, "champion_fair_odds_away": ui.ODDS,
    }, key="today_forecasts")
    st.caption("The ensemble columns are empty in a Fallback row, where only the Champion forecast was issued. A wide "
               "range means the member models (M1–M4, and M5b in a five-member ensemble) disagree by at least 10 "
               "points (team, margin), 15 points (total) or 0.15 (home win).")
    ui.fair_odds_note()

with lines:
    advanced = _advanced("lines")
    priced = [row for row in slate if row.get("market_line")]
    _returns(priced)
    if not advanced:
        if not priced:
            st.info("No total line is stored for this date. Enter lines on the Inputs page.")
        _short(today_rows.total_rows(slate, _total_prices()), "Each game with its points, its total line, the pick and the grade")
        if champion := today_rows.champion_only(slate):
            st.caption(f"Champion points, because no ensemble forecast was issued: {', '.join(champion)}.")
        if moved := today_rows.earlier_priced(slate):
            st.caption(f"Priced on an earlier forecast, with this total: {', '.join(moved)}. The pick and the EV stay as "
                       "they were stored; the points are the newest ones.")
    elif priced:
        prices = ui.t2_prices()
        st.subheader("Price (T2 shrink to line)")
        ui.show([{**row, **{f"t2_{key}": value for key, value in prices.get(row.get("fixture_id"), {}).items()}}
                 for row in priced], {
            "matchup": "Game", "market_line": "Total line", "t2_p_over": "P(over)", "t2_p_under": "P(under)",
            "t2_fair_odds_over": "Fair odds over", "t2_fair_odds_under": "Fair odds under",
            "t2_t2_status": "Price status", "t2_outcome": "Outcome", "t2_refit_note": "Note",
        }, formats={"market_line": ui.POINTS, "t2_p_over": ui.PROBABILITY, "t2_p_under": ui.PROBABILITY,
                    "t2_fair_odds_over": ui.ODDS, "t2_fair_odds_under": ui.ODDS}, key="today_t2")
        ui.t2_note()
        st.subheader("Model signal (unproven, tracked for CLV)")
        ui.show(priced, {
            "matchup": "Game", "market_line": "Total line", "market_odds": "Odds", "market_side": "Side",
            "market_p_over": "P(over)", "market_ev": "EV", "market_ev_robust": "EV robust",
            "market_tier": notes.TIER_LABEL, "market_tier_reason": "Reason", "market_status": "Line status",
            "market_result": "Result", "market_recorded_pl": "Recorded",
        }, formats={"market_line": ui.POINTS, "market_odds": ui.ODDS, "market_p_over": ui.PROBABILITY,
                    "market_ev": "%+.3f", "market_ev_robust": "%+.3f"}, key="today_lines")
        ui.tier_note()
    else:
        st.info("No total line is stored for this date. Enter lines on the Inputs page.")
        ui.tier_note()

with q1_tab:
    advanced = _advanced("q1")
    if q1_rows and not advanced:
        _short(today_rows.q1_rows(q1_rows, _q1_prices()), "Each game with its Q1 points and the best of its Q1 lines")
        st.caption("The pick is the best of the game's three Q1 lines: the highest grade, then the highest cautious EV, "
                   "then total, home, away. Game detail shows all three.")
        ui.q1_grades_note()
    elif q1_rows:
        ui.show(q1_rows, {
            "matchup": "Game", "tipoff_pl": "Tipoff", "source": "Base", "home_missing": "Home missing",
            "away_missing": "Away missing", "flag_status": "Flags", "offsets_home": "Home Q1",
            "offsets_away": "Away Q1", "offsets_total": "Total Q1",
            # Each Q1 line with the side its EV and tier refer to, and P(over), as exported.
            **{column: label for market in ("total", "home", "away") for column, label in (
                (f"{market}_line", f"{market.capitalize()} line"), (f"{market}_side", f"{market.capitalize()} side"),
                (f"{market}_p_over", f"{market.capitalize()} P(over)"), (f"{market}_ev", f"{market.capitalize()} EV"),
                (f"{market}_ev_robust", f"{market.capitalize()} EV robust"),
                (f"{market}_tier", f"{market.capitalize()} {notes.TIER_LABEL.lower()}"),
                (f"{market}_tier_reason", f"{market.capitalize()} reason"),
                (f"{market}_result", f"{market.capitalize()} result"))},
            "signal_status": "Status", "uncertain_players": "Uncertain players", "returning_players": "First game back",
        }, formats={"offsets_home": ui.POINTS, "offsets_away": ui.POINTS, "offsets_total": ui.POINTS,
                    **{f"{market}_line": ui.POINTS for market in ("total", "home", "away")},
                    **{f"{market}_p_over": ui.PROBABILITY for market in ("total", "home", "away")},
                    **{f"{market}_{ev}": "%+.3f" for market in ("total", "home", "away")
                       for ev in ("ev", "ev_robust")}}, key="today_q1", pinned=("matchup",))
        st.caption("Q1 points are the B0+offsets forecast for the stored missing-core flags (0, 1 or 2+).")
        st.info(notes.Q1_NO_T2_NOTE)
        ui.q1_grades_note()
        ui.tier_note()
    else:
        st.info("No Q1 forecast for this date.")

with winner_tab:
    st.markdown(notes.WINNER_TAB_TEXT)
    table = [line for row in slate for line in market_rows.winner_rows(
        row, typed[row["fixture_id"]].own.get(market_values.key(row, "winner")), reasons[row["fixture_id"]])]
    if table:
        st.table(pd.DataFrame(table), hide_index=True, border="horizontal",
                 alt="Each team with our chance, the bookmaker's odds and chance, the difference and the EV")
        st.caption("Our chance is the ensemble's, for the final score with overtime. The bookmaker's chance is that of your odds with the margin "
                   "removed in proportion. **Our error?** says Clean when none of the known reasons holds for either team, else Check. "
                   "There is no grade and no stake, and My bets never proposes a winner.")
    else:
        st.info("No ensemble forecast was issued for this date.")
    if not any(row["Your odds"] for row in table):
        st.info("No winner odds are typed for this date. They are optional: open the switch below the lines on Inputs.")
    state = ui.input_state(current)
    if ahead := [row for row in slate if (tipoff := market_rows.tipoff_of(row)) and tipoff > moment]:
        st.markdown(f"**{mark_box.LABEL}**", help="Mark a game, or a team until a date, before tipoff. It then counts as Check.")
        for row in ahead:
            mark_box.show(current, entries, row, key=f"winner_mark_{row['fixture_id']}", enabled=state.writable, now=moment,
                          label=row["matchup"])

with detail:
    choice = st.selectbox("Game", [row["matchup"] for row in slate], key="today_game")
    game = next(row for row in slate if row["matchup"] == choice)
    fixture = game.get("fixture_id")
    st.subheader("Models")
    models = [{"model": model, **{metric: game.get(f"{model.lower()}_{metric}")
                                  for metric in ("home", "away", "total", "margin", "home_win", "version")}}
              for model in MODELS if game.get(f"{model.lower()}_home") is not None]
    ui.show(models, {"model": "Model", "home": "Home pts", "away": "Away pts", "total": "Total",
                     "margin": "Home margin", "home_win": "Home win", "version": "Version"},
            formats={"home": ui.POINTS, "away": ui.POINTS, "total": ui.POINTS, "margin": ui.SIGNED,
                     "home_win": ui.PROBABILITY}, key="detail_models")
    ranges = [{"metric": RANGE_LABELS[metric], "low": game.get(f"range_min_{metric}"),
               "high": game.get(f"range_max_{metric}"), "wide": "Wide" if game.get(f"range_wide_{metric}") == "1"
               else ""} for metric in RANGE_METRICS]
    if any(row["low"] is not None for row in ranges):
        members = KNOWN_MEMBERS if game.get(f"{STRENGTH_MEMBER.lower()}_home") else BASE_MEMBERS
        st.caption(f"Range of {span(members)} ({game.get('range_inputs') or 'inputs unknown'})")
        ui.show(ranges, {"metric": "Metric", "low": "Lowest", "high": "Highest", "wide": "Spread"},
                formats={"low": "%.2f", "high": "%.2f"}, key="detail_ranges")
    slate_rows = ui.table("slate")
    ensemble = next((row for row in slate_rows.rows if row.get("fixture_id") == fixture
                     and row.get("variant") == "ensemble"), None) if ui.available(slate_rows, quiet=True) else None
    if ensemble:
        st.caption("Ensemble prediction intervals")
        ui.show([{"target": label, **{f"{level}_{bound}": ensemble.get(f"{target}_{level}_{bound}")
                                      for level in ("80", "95") for bound in ("low", "high")}}
                 for target, label in INTERVALS.items()],
                {"target": "Target", "80_low": "80% low", "80_high": "80% high", "95_low": "95% low",
                 "95_high": "95% high"},
                formats={f"{level}_{bound}": ui.POINTS for level in ("80", "95") for bound in ("low", "high")},
                key="detail_intervals")
    st.caption(f"Issued {game.get('issued_pl') or '–'} · schedule read {game.get('schedule_read_pl') or '–'} · "
               f"box scores through {game.get('box_scores_through') or '–'} · fusion {game.get('fusion') or '–'} · "
               f"fixture {fixture}")
    why_box.why_this(current, game)

    if reasons[fixture]:
        st.info("\n".join(f"- {text}" for text in reasons[fixture]) + "\n\nA note for the total and the Q1 lines too. It changes no "
                "forecast, price or grade.", title="Check: what our forecast may not know", icon=":material/visibility_off:")
    else:
        st.caption("**Clean**: none of the known reasons why our forecast may be wrong holds for this game.")
    st.subheader("Total line")
    if game.get("market_line"):
        price = ui.t2_prices().get(fixture) or {}
        if price.get("p_over"):
            st.write(f"Line {game['market_line']} · T2 P(over) **{float(price['p_over']):.1%}** · P(under) "
                     f"{float(price['p_under']):.1%} · fair odds {float(price['fair_odds_over']):.2f} over, "
                     f"{float(price['fair_odds_under']):.2f} under")
            if price.get("refit_note"):
                st.caption(price["refit_note"])
        else:
            st.write(f"Line {game['market_line']} · no T2 price ({price.get('t2_status') or 'not exported yet'})")
        st.caption(f"{notes.TIER_LABEL}: side {game.get('market_side') or '–'} · "
                   f"**{game.get('market_tier') or '–'}** · {game.get('market_tier_reason') or ''}")
    t2_ladder = ui.table("market_ladder_t2")
    t2_steps = [row for row in t2_ladder.rows if row.get("fixture_id") == fixture] \
        if ui.available(t2_ladder, quiet=True) else []
    ladder = ui.table("market_ladder")
    model_steps = [row for row in ladder.rows if row.get("fixture_id") == fixture] \
        if ui.available(ladder, quiet=True) else []
    if t2_steps:
        st.caption(notes.LADDER_T2_TEXT)
        ui.show(t2_steps, {"offset": "Offset", "line": "Line", "p_over": "P(over)", "p_under": "P(under)",
                           "p_push": "P(push)", "fair_odds_over": "Fair odds over",
                           "fair_odds_under": "Fair odds under"},
                formats={"offset": "%+.0f", "line": ui.POINTS, "p_over": ui.PROBABILITY, "p_under": ui.PROBABILITY,
                         "p_push": ui.PROBABILITY, "fair_odds_over": ui.ODDS, "fair_odds_under": ui.ODDS},
                key="detail_ladder")
    elif model_steps and not game.get("market_line"):
        st.caption(notes.LADDER_MODEL_TEXT)
        ui.show(model_steps, {"offset": "Offset", "line": "Line", "p_over": "P(over)", "p_under": "P(under)",
                              "p_push": "P(push)", "min_odds_over": "Min odds over",
                              "min_odds_under": "Min odds under"},
                formats={"offset": "%+.0f", "line": ui.POINTS, "p_over": ui.PROBABILITY, "p_under": ui.PROBABILITY,
                         "p_push": ui.PROBABILITY, "min_odds_over": ui.ODDS, "min_odds_under": ui.ODDS},
                key="detail_ladder")
    elif not game.get("market_line"):
        st.caption("No line and no ladder for this game.")
    else:
        st.caption("No T2 ladder: the stored line has no T2 price (see its status above), or the game has started.")
    flags = q1_of.get(fixture)
    depleted = notes.lineup_side(flags)
    if depleted:
        st.warning(notes.LINEUP_NOTE.format(side=depleted), icon=":material/groups:")
    _returns([game])
    why_box.what_if_box(current, game, flags)

    st.subheader("Q1")
    for text in today_rows.q1_lines(flags):
        st.markdown(f"- {text}")
    ui.q1_grades_note(any((flags or {}).get(f"{market}_tier") for market in ("total", "home", "away")))
    case_table = ui.table("q1_cases")
    cases = [row for row in case_table.rows if row.get("fixture_id") == fixture and row.get("game_date") == day] \
        if ui.available(case_table, quiet=True) else []
    if len(cases) > 1:
        shown, other_side = today_rows.case_rows(cases)
        st.markdown("**Possible lineups**")
        st.table(pd.DataFrame(shown), hide_index=True, border="horizontal",
                 alt="Each possible lineup with its Q1 points and the cautious EV of each stored line")
        st.caption(notes.CASES_TEXT + (f" Another case favours the other side here: {', '.join(other_side)}."
                                       if other_side else ""))
    scenarios = ui.table("q1_scenarios")
    grid = [row for row in scenarios.rows if row.get("fixture_id") == fixture] \
        if ui.available(scenarios, quiet=True) else []
    if grid:
        model = st.radio("Q1 model", sorted({row.get("model") or "" for row in grid}), horizontal=True,
                         key="detail_q1_model")
        cells = pd.DataFrame([row for row in grid if row.get("model") == model])
        cells["total_q1"] = pd.to_numeric(cells["total_q1"], errors="coerce")
        pivot = cells.pivot_table(index="home_missing", columns="away_missing", values="total_q1", aggfunc="first")
        pivot.index.name, pivot.columns.name = "Home missing", "Away missing"
        st.caption("Q1 total by missing-core flags (home rows, away columns)")
        st.dataframe(pivot.round(1), width="content")
    q1_ladder = ui.table("q1_ladder")
    q1_steps = [row for row in q1_ladder.rows if row.get("fixture_id") == fixture] \
        if ui.available(q1_ladder, quiet=True) else []
    if q1_steps:
        ui.show(q1_steps, {"market": "Market", "offset": "Offset", "line": "Line", "p_over": "P(over)",
                           "p_under": "P(under)", "min_odds_over": "Min odds over",
                           "min_odds_under": "Min odds under", "entered_line": "Entered line"},
                formats={"offset": "%+.0f", "line": ui.POINTS, "p_over": ui.PROBABILITY, "p_under": ui.PROBABILITY,
                         "min_odds_over": ui.ODDS, "min_odds_under": ui.ODDS, "entered_line": ui.POINTS},
                key="detail_q1_ladder")
    players = player_rows.game_players(game)
    if players:
        st.caption(f"Players of both teams with the status stored in the journal. {player_rows.CORE_NOTE}")
        ui.show(players, {"team": "Team", "player": "Player", "group": "Group", "status": "Stored status",
                          "detail": "Minutes or absence", "played": "Played", "through": "Box scores through"},
                key="detail_players", alt="The listed players of both teams with their stored status")
        for player in players:
            if player["back"]:
                st.caption(f"{player['player']} is {player['detail']}. This is only a note: no model knows about it.")
    if not (grid or q1_steps or players):
        st.caption("No Q1 forecast for this game.")
