"""Season in View: the rest of the season simulated once a day, and later what the season really gave."""

from datetime import date
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from nba_win_estimator import season_store, season_view
from nba_win_estimator.app import season_rows, summary, ui
from nba_win_estimator.app.season_rows import MEASURES, NAMES, SIDES

DARK = st.context.theme.type == "dark"
# Colours and dashes together, so that the teams stay apart without colour too.
LOOK = (("#e8e6e1" if DARK else "#2b2a27", [1, 0]), ("#2fb3a3" if DARK else "#008573", [6, 3]),
        ("#a583e0" if DARK else "#7a4bb8", [2, 2]), ("#e0834a" if DARK else "#b0591f", [8, 3, 2, 3]))
MOST_TEAMS = len(LOOK)


@st.cache_data(show_spinner="Reading the saved simulations…", max_entries=4)
def _saved(path: str, read_only: bool, stamp: object) -> tuple[list[dict], dict, dict]:
    days, outcomes, strengths = ({key: entry.body for key, entry in season_store.read(Path(path), kind, read_only=read_only).items()}
                                 for kind in (season_store.DAY, season_store.OUTCOME, season_store.STRENGTH_OF_DAY))
    return season_rows.shown(days.values(), strengths), outcomes, strengths


current = ui.page_header("Season in View", "The rest of the season, played many times from the records of the morning.")
path = season_store.store_path(current.data_dir)
try:
    days, outcomes, strengths = _saved(str(path), current.demo, ui.stamp(path))
except season_store.SeasonError as error:
    st.error(str(error), title="The simulations cannot be read")
    st.stop()
if not days:
    st.info("Nothing is saved yet. Daily Update simulates the season once per NBA date, from the day after opening night. It needs the "
            "season schedule, which comes with the box scores of the ensemble, and all results of the night before.",
            icon=":material/calendar_month:")
    st.stop()

season = max(body["season"] for body in days)
days = [body for body in days if body["season"] == season]
dates = {body["day"]: body for body in days}
with st.container(horizontal=True, vertical_alignment="bottom"):
    chosen = st.selectbox("Saved date", list(reversed(dates)), format_func=summary.day_text, key="season_day", width=200)
body = dates[chosen]
st.caption(f"The morning of {summary.day_text(body['day'])}: {body['played']} games played, {body['remaining']} left, "
           + f"{body['simulations']:,}".replace(",", summary.SPACE) + " simulations.")
market = body["method"] == "market_mean"
st.markdown(season_rows.strength_text(body, strengths.get(season_store.day_key(season, chosen))))
if market:
    st.info("**Nobody checks who is injured.** Neither are trades, rest or a team that stops trying looked at; they are in it only as "
            "far as the handicaps of the last weeks moved with them. The strength of a team is drawn anew in every simulation, because "
            f"nobody knows it exactly.\n\n{season_rows.STARS}", icon=":material/healing:")
else:
    st.info("**Injuries are not in it.** Neither are trades, rest or a team that stops trying. The strength of a team comes from its "
            f"results alone and is drawn anew in every simulation, because nobody knows it exactly.{season_rows.MOVES.get(body['method'], '')}",
            icon=":material/healing:")
for text in season_rows.problems(body):
    st.warning(text, icon=":material/event_busy:")

# --- The two conferences -------------------------------------------------------------------------------------------

for side, tab in zip(SIDES, st.tabs(list(SIDES), key="season_side"), strict=True):
    with tab:
        st.table(pd.DataFrame(season_rows.table(body, side)), hide_index=True, border="horizontal",
                 alt=f"The {side} with expected records and chances")
st.caption("*Expected* is the average final record. In 8 of 10 simulations the wins, and the place, were inside their range. "
           "*Playoffs* counts the teams that come through the play-in too. A chance is a share of the simulations, so it is never "
           "shown as 0% or 100%.")
if held := season_view.MEAN_RANGE_NOTE if market else season_view.RANGE_NOTE:
    st.caption(held)
st.caption(season_view.TESTED_NOTE)

# --- Tonight -------------------------------------------------------------------------------------------------------

teams = sorted(body["teams"])
st.subheader("Tonight's games that matter for a team")
team = st.selectbox("Team", teams, key="season_team", width=160)
measure, games = season_rows.swings(body, team)
if not body["tonight_games"]:
    st.caption("No game of the regular season was planned for this date.")
elif not games:
    st.caption(f"No game of this date moves the chances of {team} by one point of a percent or more.")
else:
    st.table(pd.DataFrame([{
        "Game": f"**{game.game}**", "If the home team wins": season_rows.percent(game.if_home),
        "If the visitor wins": season_rows.percent(game.if_away), "Difference": f"{100 * game.size:.0f} points",
    } for game in games]), hide_index=True, border="horizontal", alt=f"Tonight's games by their effect on {team}")
    st.caption(f"{team}: the chance of {'the playoffs' if measure == 'playoffs' else 'the top 6'} after each result, in the same "
               "simulated seasons. Differences below one point are left out.")

# --- Over time -----------------------------------------------------------------------------------------------------

st.subheader("Over time")
left, right = st.columns([3, 2])
with left:
    shown = st.multiselect("Teams", teams, default=[team], max_selections=MOST_TEAMS, key="season_teams")
with right:
    value = st.selectbox("What", list(MEASURES), format_func=MEASURES.get, index=list(MEASURES).index("playoffs"),
                         key="season_measure")
if not shown:
    st.caption("Choose a team.")
elif len(days) < 2:
    st.caption("The chart needs two saved dates. Earlier dates are not worked out afterwards.")
else:
    rows = pd.DataFrame(season_rows.series(days, shown, value))
    rows["Date"] = pd.to_datetime(rows["Date"])
    chance = value in NAMES
    rows["Text"] = [season_rows.percent(one) if chance else f"{one:.1f}" for one in rows["Value"]]
    look = {"domain": shown, "range": [colour for colour, _ in LOOK[:len(shown)]]}
    axis = alt.Y("Value:Q", title=MEASURES[value], scale=alt.Scale(domain=[0, 1]) if chance else alt.Scale(zero=False),
                 axis=alt.Axis(format=".0%" if chance else ".0f", tickCount=5))
    legend = alt.Legend(title=None, orient="top", symbolStrokeWidth=3, symbolSize=300)
    chart = alt.Chart(rows).mark_line(strokeWidth=2.5, point=len(days) < 15).encode(
        x=alt.X("Date:T", title=None, axis=alt.Axis(format="%-d %b", labelOverlap=True, grid=False, tickCount=6)), y=axis,
        color=alt.Color("Team:N", scale=alt.Scale(**look), legend=legend),
        strokeDash=alt.StrokeDash("Team:N", scale=alt.Scale(domain=shown, range=[dash for _, dash in LOOK[:len(shown)]]),
                                  legend=legend),
        tooltip=["Team:N", alt.Tooltip("Date:T", format="%-d %b %Y"),
                 alt.Tooltip("Text:N", title=MEASURES[value])])
    st.altair_chart(chart.properties(height=300), width="stretch", alt=f"{MEASURES[value]} of {', '.join(shown)} by date")
    st.caption(f"One point per saved date, from {summary.day_text(days[0]['day'])}. A date without a Daily Update has none."
               + "".join(f" From {summary.day_text(day)} on another strength is used, so a step there can come from the method."
                         for day in season_rows.changed(days)[-1:]))

# --- How it works, and the end ------------------------------------------------------------------------------------

with st.expander("How it works", icon=":material/calculate:", key="season_how"):
    st.markdown(
        f"- **Strength**: {season_rows.STRENGTHS[body['method']]}, the choice of a test on earlier seasons "
        f"(docs/SEASON_PROTOCOL.md).{season_rows.WHY_MARKET if market else season_rows.WHY_SIMPLE if body['method'] == 'baseline' else ''}\n"
        "- **Format of this season**: places 1 to 6 go to the playoffs, 7 to 10 to the play-in. Every series is a best of seven "
        "with the home games 2-2-1-1-1.\n"
        "- **Ties** are broken by the official rules of the NBA: head-to-head, the division, the records in the division and the "
        "conference, and the records against the teams in the running for the playoffs.\n"
        "- **Simplified**: a simulated game has a winner and no score. Where the rules would come to the point difference, a "
        "draw decides, until every game of the regular season has really been played.\n"
        "- The title and the conference titles could not be tested: one season has one champion.")
if outcome := outcomes.get(str(season)):
    st.subheader("After the season")
    if (found := season_rows.evaluated(days, outcome)) is None:
        st.caption("No date was saved before the end of the regular season, so there is nothing to compare.")
    else:
        st.markdown(f"The expected wins of {summary.plural(found['dates'], 'saved date')} missed the real ones by "
                    f"**{found['error']:.1f}** on average, and **{found['held']:.0%}** of the 80% ranges held.")
        st.table(pd.DataFrame(found["rows"]), hide_index=True, border="horizontal", alt="The saved chances against the season")
        st.caption("Lower is better. All dates are looks at the same 30 teams, so this is one season and not many: it can show a "
                   "large fault, and no small one.")
else:
    end = season_view.CALENDARS[season].regular_end
    st.caption(f"From {summary.day_text(max(end, date.fromisoformat(days[-1]['day'])))} on, once every result is in, this page "
               "also compares the saved chances with what happened.")
