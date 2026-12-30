"""Matchups: how a game should change both teams, the forecast of one player, the chance of a blowout and my player lines."""

from datetime import date

import pandas as pd
import streamlit as st

from nba_win_estimator import (
    app_inputs,
    handicap_blowout,
    matchups_lines,
    matchups_store,
    roster,
)
from nba_win_estimator.app import matchups_rows as show
from nba_win_estimator.app import notes, ui
from nba_win_estimator.app.dates import ARCHIVE, date_label, split_dates
from nba_win_estimator.current_data import utc_datetime
from nba_win_estimator.matchups_data import TARGETS
from nba_win_estimator.matchups_player_model import missing_boxes, progress
from nba_win_estimator.player_status import player_key

STRONG = 0.08  # A change of 8% has the darkest background.

current = ui.page_header("Matchups", "How much a game should change both teams and their players, saved before tipoff. "
                                     "This is research: no number here is a bet or a betting edge.")
moment, path = ui.now(), matchups_store.store_path(current.data_dir)


@st.cache_data(show_spinner=False, max_entries=64)
def _entries(file: str, kind: str, keys: tuple[str, ...] | None, stamp: tuple[int, int] | None):
    return matchups_store.read(path, kind, keys)


def entries(kind: str, *keys: str) -> tuple[matchups_store.Entry, ...]:
    return _entries(str(path), kind, keys or None, ui.stamp(path))


def _shade(frame: pd.DataFrame, columns: list[str]):
    """The size of a change as the strength of one colour, the same for more and for less."""
    def cell(value: float) -> str:
        return f"background-color: rgba(110, 120, 190, {min(abs(value) / STRONG, 1) * 0.55:.2f})"

    return frame.style.map(cell, subset=columns).format(show.percent, subset=columns)


# --- The date and the game, as on Today ---------------------------------------------------------------------------

daily = ui.table("daily_ensemble")
if not ui.available(daily):
    st.stop()
games = [row for row in daily.rows if row.get("row_type") == "game"]
dates, archive = split_dates(games, moment)
if not dates and not archive:
    st.info("No forecast has been issued yet. Run Daily Update.")
    st.stop()
day = ARCHIVE
if dates:
    day = st.radio("NBA date", [*dates, *([ARCHIVE] if archive else [])], horizontal=True, key="matchups_date",
                   format_func=lambda value: date_label(value, moment))
if day == ARCHIVE:
    day = st.selectbox("Archive date", archive, key="matchups_archive_date")
slate = sorted((row for row in games if row.get("game_date") == day), key=lambda row: row.get("tipoff_pl") or "")
if not slate:
    st.info("No forecast issued for this date.")
    st.stop()
titles = {f"{row['away_team_id']} @ {row['home_team_id']}": row for row in slate}
chosen = titles[st.selectbox("Game", list(titles), key="matchups_game")]
key = matchups_store.game_key(chosen)
try:
    saved = entries(matchups_store.GAME, key)
    result = matchups_store.latest(entries(matchups_store.RESULT, key)).get(key)
except matchups_store.MatchupsError as error:
    st.error(str(error))
    st.stop()
last = matchups_store.before(saved, {key: utc_datetime(saved[-1].body["tipoff_utc"])}).get(key) if saved else None
if last is None:
    now = progress(current.data_dir)
    if not now.ready and not current.demo and (missing := missing_boxes(current.data_dir)):
        st.info(f"Player forecasts need the player box scores of earlier seasons, and {len(missing)} of them are not on this "
                f"computer: {', '.join(f'{year - 1}-{year % 100:02d}' for year in missing)}.", title="No player forecasts",
                icon=":material/inventory_2:")
    elif not now.ready and not current.demo:
        st.info(f"The player model of this season is being prepared: step {now.done} of {now.steps}. Every Daily Update "
                "goes on with it for up to 40 seconds. The guide shows how to finish it at once.",
                title="Not ready yet", icon=":material/hourglass_top:")
    else:
        st.info("No matchup is saved for this game. Daily Update saves the regular-season games of its date before tipoff.")
    st.stop()
game = last.body
changes, _ = ui.market_entries(current)
tipoff = utc_datetime(game["tipoff_utc"])
typed = roster.seen_row(app_inputs.load_games(current.data_dir, day).get(chosen["fixture_id"]) or {}, changes, moment, tipoff)
teams = {chosen["home_team_id"], chosen["away_team_id"]}
news = [item for item in roster.items(changes) if item.saved_at > last.recorded_at and item.holds(date.fromisoformat(day))
        and teams & {item.old_team, item.new_team}]
if moment < tipoff and (news or any(
        show.changed_statuses(game["teams"][side], app_inputs.side_players(typed, side)) for side in ("home", "away"))):
    st.warning("The statuses or the roster changes on the Inputs page have changed since these numbers were saved. Run 15 Import Q1 Inputs or "
               "Daily Update to use them.", icon=":material/sync_problem:")

# --- The game and a blowout ---------------------------------------------------------------------------------------

st.subheader("Game and blowout")
typed_line = handicap_blowout.typed_handicap(changes, chosen, tipoff)
if typed_line is None:
    margin, fifteen, twenty = st.columns(3)
else:
    favourite, fifteen, twenty, margin = st.columns(4)
    favourite.metric("Market handicap" if typed_line.market else "Handicap", show.handicap_text(chosen, typed_line), border=True,
                     height="stretch", help="As typed on the Inputs page before tipoff.")
for column, limit in ((fifteen, 15), (twenty, 20)):
    if typed_line is None:
        name, value = f"Won by {limit} or more", game["chances"][str(limit)]["league"]
        why = "The share of all games since 2018-19, either team."
    else:
        either = typed_line.side is None
        name = f"{'Won' if either else chosen[f'{typed_line.side}_team_id'] + ' wins'} by {limit} or more"
        value = handicap_blowout.chance(typed_line.size, limit, either=either)
        why = f"Either team: {handicap_blowout.chance(typed_line.size, limit, either=True):.0%}."
    column.metric(name, f"{value:.0%}", border=True, height="stretch", help=why)
margin.metric("Our margin", show.margin_text(game), border=True, height="stretch",
              help="The ensemble's margin when these numbers were saved.")
if typed_line is None:
    st.caption(show.league_text(game["chances"]))
else:
    st.markdown(" ".join(text for text in (show.rare_text(typed_line), show.beside_text(game, typed_line)) if text))
    st.caption(show.HANDICAP_NOTE)
st.markdown(show.BLOWOUT_TEXT)

# --- Positions ------------------------------------------------------------------------------------------------------

st.subheader("Positions")
advanced = st.toggle("Advanced stats", key="matchups_advanced", help="Pace and opponent apart, and what the opponent allowed.")
for side, column in zip(("away", "home"), st.columns(2), strict=True):
    team = game["teams"][side]
    with column:
        other = game["teams"]["home" if side == "away" else "away"]["team"]
        st.markdown(f"**{team['team']}** against {other}")
        rows = pd.DataFrame(show.position_rows(team))
        st.dataframe(_shade(rows, list(rows)[1:]), hide_index=True, width="stretch",
                     alt=f"The expected change of each position of {team['team']} against its normal game, in percent")
        if advanced:
            parts = pd.DataFrame(show.part_rows(team))
            st.dataframe(parts.style.format(lambda value: show.percent(value, 1), subset=list(parts)[1:]), hide_index=True,
                         width="stretch", alt=f"Pace and opponent apart for {team['team']}")
            st.caption(f"What {other} allowed per game to each position, with the league in brackets, over "
                       f"{team['positions']['games']} games. These raw numbers made forecasts worse in the study.")
            st.dataframe(pd.DataFrame(show.allowed_rows(team)), hide_index=True, width="stretch",
                         alt=f"What {other} allowed to each position per game, next to the league average")
st.caption(show.POSITION_TEXT)

# --- One player -----------------------------------------------------------------------------------------------------

st.subheader("Player")
names = {game["teams"][side]["team"]: side for side in ("away", "home")}
left, right = st.columns([1, 3], vertical_alignment="bottom")
with left:
    team = game["teams"][names[st.radio("Team", list(names), horizontal=True, key=f"matchups_team_{key}")]]
if not team["players"]:
    st.info("No player list was there when these numbers were saved.")
else:
    with right:
        # The options are players, not places: an operation can save another order while the page is open.
        people = {player_key(row): row for row in team["players"]}
        player = people[st.selectbox("Player", list(people), key=f"matchups_player_{key}_{team['team']}",
                                     format_func=lambda who: show.player_label(people[who]))]
    st.caption(show.lineup_text(team))
    if text := show.returning(player):
        st.warning(text, title="Back from a long absence", icon=":material/personal_injury:")
    formats = {name: st.column_config.NumberColumn(format="%.1f") for name in ("Forecast", "Season average", "Last 10")}
    if "forecast" not in player:
        st.info(show.WITHOUT[player["without"]])
        if player.get("averages"):
            st.dataframe(pd.DataFrame(show.player_rows(player, "none")), hide_index=True, width="stretch",
                         column_config=formats, alt=f"The averages of {player['athlete_name']}")
    else:
        cases = [("forecast", None)]
        if "other_case" in player:
            cases = list(zip(("forecast", "other_case"), show.case_names(player, team), strict=True))
        elif player["status"] == show.UNCERTAIN:
            cases = [("forecast", "He plays. If he does not, there is no forecast")]
        for case, name in cases:
            if name:
                st.markdown(f"**{name}**")
            st.dataframe(pd.DataFrame(show.player_rows(player, case)), hide_index=True, width="stretch",
                         column_config=formats, alt=f"The forecast of {player['athlete_name']} next to his averages")
        if text := show.range_text(player):
            st.caption(text)
        with st.expander("What moved the forecast"):
            for case, name in cases:
                if name and len(cases) > 1:
                    st.markdown(f"**{name}**")
                st.dataframe(pd.DataFrame(show.moved_rows(player, case)), hide_index=True, width="stretch",
                             alt=f"The steps from the average of {player['athlete_name']} to his forecast")
            st.caption("In units of each statistic. The position of the defence is not a step, because it did not pass its "
                       "test. \"Other inputs\" is what the model adds beyond the simple formula. For steals + blocks the "
                       "opponent mattered about 1.3 times as much as the pace and opponent steps say.")
st.caption(f"Saved {last.recorded_at.astimezone(ui.WARSAW):%Y-%m-%d %H:%M} Poland time · player boxes through "
           f"{game['boxes_through'] or '–'} · method {game['method']}")

# --- My player lines ------------------------------------------------------------------------------------------------

st.subheader("My player lines")
st.caption("Optional. A line stands next to the forecast and nothing else: no grade, no expected value, no side. The lines "
           f"are read after {matchups_lines.FIRST_READING} pairs of a line and its closing line, by the rule written down "
           "before the first one.")
writable = not current.demo
if not writable:
    st.info(notes.DEMO_INPUTS_TEXT, icon=":material/visibility:")


def _saved(message: str) -> None:
    st.toast(message, icon=":material/check_circle:")


if moment >= utc_datetime(game["tipoff_utc"]):
    st.caption("This game has started, so no new line can be entered for it.")
else:
    listed = {row["athlete_id"]: (row, side) for side in game["teams"].values() for row in side["players"]
              if row.get("athlete_id")}
    with st.form(f"matchups_line_{key}", clear_on_submit=True):
        first, second = st.columns(2)
        with first:
            who = st.selectbox("Player", list(listed), index=None, key="matchups_line_player", disabled=not writable,
                               format_func=lambda i: f"{listed[i][0]['athlete_name']} ({listed[i][1]['team']})")
        with second:
            what = st.selectbox("Statistic", TARGETS, format_func=show.LABELS.get, key="matchups_line_statistic",
                                disabled=not writable)
        one, two, three = st.columns(3)
        line = one.number_input("Line", value=None, min_value=0.0, step=0.5, format="%.1f", key="matchups_line_value",
                                disabled=not writable)
        over = two.number_input("Over odds", value=None, min_value=1.0, step=0.01, format="%.2f", key="matchups_line_over",
                                disabled=not writable)
        under = three.number_input("Under odds", value=None, min_value=1.0, step=0.01, format="%.2f",
                                   key="matchups_line_under", disabled=not writable)
        if st.form_submit_button("Save line", icon=":material/save:", disabled=not writable):
            try:
                if who not in listed:
                    raise matchups_lines.LineError("Choose a player")
                matchups_lines.enter(current.data_dir, game, listed[who][0], what, line, over, under, now=ui.now())
            except ValueError as error:
                st.error(str(error))
            else:
                _saved("Line saved")
    st.caption("Typing the same player and statistic again corrects the line. The earlier entry stays in the file.")

try:
    rows = matchups_lines.read_table(current.data_dir)
except matchups_store.MatchupsError as error:
    st.error(str(error))
    st.stop()
if rows:
    shown = st.radio("Show", ["This game", "All lines"], horizontal=True, key="matchups_lines_shown")
    part = [row for row in rows if shown == "All lines" or row["game_key"] == key]
    ui.show(show.line_rows(part), {
        "date": "NBA date", "game": "Game", "player": "Player", "statistic": "Statistic", "line": "Line", "over": "Over odds",
        "under": "Under odds", "forecast": "Forecast", "closing": "Closing line", "real": "What he did",
    }, formats={"line": ui.POINTS, "over": ui.ODDS, "under": ui.ODDS, "forecast": ui.POINTS, "closing": ui.POINTS},
        key="matchups_lines", alt="My player lines next to the forecasts, the closing lines and what the players did")
    st.caption(f"{sum(row['pair'] for row in rows)} of {matchups_lines.FIRST_READING} pairs for the first reading. A pair is "
               "a line with a closing line, a forecast saved before it, and a player who played.")
    mine = {row["key"]: row for row in rows if row["game_key"] == key}
    if mine and writable:
        started = moment >= utc_datetime(game["tipoff_utc"])
        with st.expander("Enter a closing line" if started else "Withdraw a line"):
            picked = mine[st.selectbox("Line", list(mine), key=f"matchups_pick_{key}", format_func=lambda i: (
                f"{mine[i]['athlete_name']}, {show.LABELS[mine[i]['statistic']]} {mine[i]['line']:g}"))]
            closing = st.number_input("Closing line", value=picked["closing"], min_value=0.0, step=0.5, format="%.1f",
                                      key=f"matchups_closing_{picked['key']}") if started else None
            if st.button("Save closing line" if started else "Withdraw this line", key="matchups_change"):
                try:
                    if started:
                        matchups_lines.close(current.data_dir, picked["key"], closing, now=ui.now())
                    else:
                        matchups_lines.withdraw(current.data_dir, picked["key"], now=ui.now())
                except ValueError as error:
                    st.error(str(error))
                else:
                    _saved("Closing line saved" if started else "Line withdrawn")
                    st.rerun()
else:
    st.caption("No player line is saved yet.")
