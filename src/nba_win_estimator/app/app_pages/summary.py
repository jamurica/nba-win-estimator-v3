"""Summary: what the model's picks would have earned, how the strategies compare and tonight's bets.

The page only draws. Every number and every rule is in nba_win_estimator.app.summary, computed from the exports.
"""

from collections.abc import Iterable
from dataclasses import replace
from datetime import date, timedelta

import altair as alt
import pandas as pd
import streamlit as st

from nba_win_estimator import bets_store, matchups_lines, matchups_store
from nba_win_estimator.app import (
    coupons,
    demo_bets,
    matchups_rows,
    notes,
    player_summary,
    portfolio,
    proposal,
    season_facts,
    summary,
    today_rows,
    tonight_picks,
    ui,
    week,
)
from nba_win_estimator.app.summary import (
    ALL_TEAMS,
    CURRENCY,
    GRADES,
    MAX_STAKE,
    STRATEGIES,
)
from nba_win_estimator.v40_daily_view import WARSAW

TONIGHT, RESULTS, STRATEGY_TAB, BETS, WEEK = "Tonight", "Results", "Strategies", "Every bet", "Week in review"
GAME_LINES, PLAYER_PART = "Game lines", "Players"
CHOICES, OPEN_TAB = "summary_choices", "summary_tab"  # The choices live as long as the browser session.
DARK = st.context.theme.type == "dark"
INK = "#e8e6e1" if DARK else "#2b2a27"
GREY, GRID = ("#a3a19b", "#8b8881") if DARK else ("#62605b", "#8b8881")
BAND = "#2c4a66" if DARK else "#c9dcf0"
GAIN, LOSS = ("#5fa3ea", "#e0834a") if DARK else ("#1f5fa8", "#b0591f")
# Not the colours of a gain and a loss: the strategies are not ranked. The dashes tell them apart too.
STRATEGY_LOOK = {"every": ("#2fb3a3" if DARK else "#008573", [6, 3]), "game": (INK, [1, 0]),
                 "day": ("#a583e0" if DARK else "#7a4bb8", [2, 2])}
CHART_HEIGHT = 300
HYPHEN = "\u2011"  # Never at the end of a line, so that a date stays in one piece.
TABLE_ROWS, TABLE_HEIGHT = 8, 318  # The bet tables show about eight rows and scroll.
TONIGHT_HEIGHT = 720  # The same for the rows of Tonight, which are several lines high because of their checks.
OLDER_TEXT = ("*EV, older method*: these lines were stored before the cautious EV existed. The column shows their stored "
              "plain EV, and nothing is calculated afterwards.")
EV_HELP = f"{notes.CAUTIOUS_EV_TEXT} {OLDER_TEXT}"
EARLIER_TEXT = ("*Earlier version of the line*: a newer version was stored after the first tipoff of the night, so Best per "
                "day uses the version stored before it, with its own side, grade and odds.")


def _saved() -> dict:
    return st.session_state.setdefault(CHOICES, {
        "strategy": summary.MAIN_STRATEGY, "team": ALL_TEAMS, "product": "all", "period": "season",
        "stakes": dict(summary.DEFAULT_STAKES)})


def _keep(name: str, key: str) -> None:
    """Save a widget's value. Clicking the active button of a group clears it; then the old choice stays."""
    if st.session_state.get(key) is not None:
        _saved()[name] = st.session_state[key]


def _keep_stake(grade: str, key: str) -> None:
    if st.session_state.get(key) is not None:
        _saved()["stakes"][grade] = int(st.session_state[key])


def _set_stake(grade: str, value: int) -> None:
    _saved()["stakes"][grade] = value


def _main_rules() -> None:
    _saved().update(strategy=summary.MAIN_STRATEGY, stakes=dict(summary.DEFAULT_STAKES))


def _segmented(label: str, name: str, options: dict[str, str], *, hidden: bool = False, disabled: bool = False,
               help_text: str | None = None) -> None:
    key = f"summary_{name}"
    st.session_state[key] = _saved()[name]
    st.segmented_control(label, list(options), format_func=options.get, key=key, on_change=_keep, args=(name, key),
                         disabled=disabled, help=help_text, label_visibility="collapsed" if hidden else "visible")


def _stake(grade: str) -> None:
    slider, number = f"summary_slider_{grade}", f"summary_number_{grade}"
    st.session_state[slider] = st.session_state[number] = _saved()["stakes"][grade]
    st.slider(f"Stake on grade {grade}", 0, MAX_STAKE, step=10, format=f"%d {CURRENCY}", key=slider,
              on_change=_keep_stake, args=(grade, slider))
    with st.container(horizontal=True, vertical_alignment="center"):
        for value in (0, 100):
            st.button(str(value), key=f"summary_set_{grade}_{value}", on_click=_set_stake, args=(grade, value),
                      help=f"Stake {value} {CURRENCY} on grade {grade}")
        st.number_input(f"Stake on grade {grade} in {CURRENCY}", 0, MAX_STAKE, step=10, key=number, width=130,
                        on_change=_keep_stake, args=(grade, number), label_visibility="collapsed")
        st.markdown(CURRENCY, width="content")


def _coloured(value: float, text: str) -> str:
    return f":{'blue' if value > 0.005 else 'orange'}[{text}]" if abs(value) > 0.005 else text


def _per_100(value: float | None) -> str:
    return "–" if value is None else f"{'+' if value > 0.05 else summary.MINUS if value < -0.05 else ''}{abs(value):.1f} {CURRENCY}"


def _date_axis() -> alt.X:
    return alt.X("Date:T", title=None, axis=alt.Axis(format="%-d %b", labelOverlap=True, grid=False, tickCount=6))


def _money_axis() -> alt.Y:
    return alt.Y("Profit:Q", title=f"Profit, {CURRENCY}", axis=alt.Axis(format=",.0f", tickCount=5))


def _curve(result: summary.Track) -> pd.DataFrame:
    """The profit after each NBA date, from zero on the day before the first bet."""
    start = date.fromisoformat(result.days[0].game_date) - timedelta(days=1)
    return pd.DataFrame([{"Date": pd.Timestamp(start), "Profit": 0.0, "Low": 0.0, "High": 0.0, "Bets": 0}] + [
        {"Date": pd.Timestamp(day.game_date), "Profit": day.profit, "Low": day.low, "High": day.high, "Bets": day.bets}
        for day in result.days])


def _profit_chart(result: summary.Track) -> None:
    rows = _curve(result)
    base = alt.Chart(rows).encode(x=_date_axis())
    near = alt.selection_point(nearest=True, on="pointerover", fields=["Date"], empty=False)
    band = base.mark_area(color=BAND, opacity=0.75).encode(y=alt.Y("Low:Q", title=f"Profit, {CURRENCY}"), y2="High:Q")
    zero = alt.Chart(pd.DataFrame({"Profit": [0]})).mark_rule(color=GRID).encode(y="Profit:Q")
    line = base.mark_line(color=INK, strokeWidth=2.5).encode(y=_money_axis())
    hover = base.mark_rule(color=GRID).encode(
        opacity=alt.condition(near, alt.value(1), alt.value(0)),
        tooltip=[alt.Tooltip("Date:T", format="%-d %b %Y"), alt.Tooltip("Profit:Q", title=f"Profit, {CURRENCY}", format="+,.2f"),
                 alt.Tooltip("Low:Q", title=f"Coin flips, low, {CURRENCY}", format="+,.0f"),
                 alt.Tooltip("High:Q", title=f"Coin flips, high, {CURRENCY}", format="+,.0f"),
                 alt.Tooltip("Bets:Q", title="Settled bets that day")]).add_params(near)
    st.altair_chart((band + zero + line + hover).properties(height=CHART_HEIGHT), width="stretch",
                    alt=f"Profit over time, ending at {summary.money(result.profit)}")


def _grade_chart(name: str, cells: list[summary.GradeCell]) -> None:
    """Win rate per grade as bars from 0 to 100%, with a mark at the rate needed to break even."""
    rows = pd.DataFrame([{
        "Grade": cell.grade, "Win rate": cell.rate or 0.0, "Needed": cell.break_even,
        "Side": "enough" if cell.rate is not None and cell.rate >= (cell.break_even or 1) else "too few",
        "Text": f"{summary.percent(cell.rate)}  ({cell.won} won, {cell.lost} lost)",
    } for cell in cells])
    grade = alt.Y("Grade:N", sort=list(GRADES), title=None, axis=alt.Axis(ticks=False, domain=False, labelPadding=8),
                  scale=alt.Scale(paddingInner=0.6, paddingOuter=0.5))
    rate = alt.X("Win rate:Q", title=None, scale=alt.Scale(domain=[0, 1]),
                 axis=alt.Axis(format="%", values=[0, 0.5, 1], grid=False))
    bars = alt.Chart(rows).mark_bar(cornerRadiusEnd=3).encode(
        x=rate, y=grade, color=alt.Color("Side:N", legend=None, scale=alt.Scale(domain=["enough", "too few"],
                                                                                 range=[GAIN, LOSS])),
        tooltip=["Grade:N", "Text:N", alt.Tooltip("Needed:Q", title="Needed to break even", format=".1%")])
    mark = alt.Chart(rows).mark_tick(color=INK, thickness=2, height=24).encode(x="Needed:Q", y=grade)
    text = alt.Chart(rows).mark_text(align="left", baseline="bottom", dy=-13, color=INK, fontSize=13).encode(
        x=alt.value(0), y=grade, text="Text:N")
    st.markdown(f"**{name}**")
    st.altair_chart((bars + mark + text).properties(height=210), width="stretch", alt=f"{name}: " + "; ".join(
        f"grade {cell.grade} {summary.percent(cell.rate)}, {cell.won} won, {cell.lost} lost" for cell in cells))


def _strategy_chart(results: dict[str, summary.Track]) -> None:
    rows = pd.concat([_curve(result).assign(Strategy=STRATEGIES[name]) for name, result in results.items()
                      if result.days])
    names = list(STRATEGIES.values())
    near = alt.selection_point(nearest=True, on="pointerover", fields=["Date"], empty=False)
    look = alt.Scale(domain=names, range=[STRATEGY_LOOK[name][0] for name in STRATEGIES])
    dash = alt.Scale(domain=names, range=[STRATEGY_LOOK[name][1] for name in STRATEGIES])
    legend = alt.Legend(title=None, orient="top", symbolStrokeWidth=3, symbolSize=300, columns=2)
    lines = alt.Chart(rows).mark_line(strokeWidth=2.5).encode(
        x=_date_axis(), y=_money_axis(), color=alt.Color("Strategy:N", scale=look, legend=legend),
        strokeDash=alt.StrokeDash("Strategy:N", scale=dash, legend=legend))
    zero = alt.Chart(pd.DataFrame({"Profit": [0]})).mark_rule(color=GRID).encode(y="Profit:Q")
    points = alt.Chart(rows).mark_circle(size=70).encode(
        x=_date_axis(), y=_money_axis(), color=alt.Color("Strategy:N", scale=look, legend=None),
        opacity=alt.condition(near, alt.value(1), alt.value(0)),
        tooltip=["Strategy:N", alt.Tooltip("Date:T", format="%-d %b %Y"),
                 alt.Tooltip("Profit:Q", title=f"Profit, {CURRENCY}", format="+,.2f")]).add_params(near)
    st.altair_chart((zero + lines + points).properties(height=CHART_HEIGHT), width="stretch",
                    alt="Profit over time: " + ", ".join(f"{STRATEGIES[name]} ends at {summary.money(result.profit)}"
                                                         for name, result in results.items()))


def _whole(text: str) -> str:
    """The same text, never broken into two lines."""
    return text.replace(" ", summary.SPACE)


def _bets_table(lines: list[summary.Line], stakes: dict, key: str, alt: str) -> None:
    """The given bets, newest first, about eight rows high. The numbers stay numbers, so that a click on a column
    head sorts them; only their text is formatted."""
    frame = pd.DataFrame([{
        "Date": line.game_date, "Game": line.game, "Pick": line.market_pick + (" *" if line.earlier else ""),
        "Grade": line.grade, "Cautious EV": line.shown_ev, "Result": summary.outcome(line),
        "Profit": summary.profit(line, stakes),
    } for line in lines])
    # Fixed widths: the grid would size a column by the bare number and cut the text. Together they fit 820 pixels, the
    # content of a 1280-pixel window.
    widths = {"Date": 88, "Game": 92, "Pick": 170, "Grade": 56, "Cautious EV": _ev_width(lines),
              "Result": 165 if any(line.void for line in lines) else 80, "Profit": 80}
    st.dataframe(_ev_marked(frame, lines).format(summary.money, na_rep="", subset=["Profit"]), hide_index=True,
                 width="stretch", height=TABLE_HEIGHT if len(frame) > TABLE_ROWS else "content", key=key, alt=alt,
                 column_config={name: st.column_config.Column(width=width, help=EV_HELP if name == "Cautious EV" else None)
                                for name, width in widths.items()})
    _bet_notes(lines)
    ui.q1_grades_note(_has_q1(lines))


def _has_q1(lines: Iterable[summary.Line]) -> bool:
    return any(summary.MARKET[line.market].product != "full" for line in lines)


def _tonight_profit(row: summary.TonightRow) -> str:
    earned = summary.profit(row.line, view.stakes) if row.chosen else None
    return "not bet" if not row.chosen else "–" if earned is None else summary.money(earned)


def _ev_width(lines: list[summary.Line]) -> int:
    return 168 if any(line.older_method for line in lines) else 95


def _ev_marked(frame: pd.DataFrame, lines: list[summary.Line]):
    """The table with its EV column as text: signed, and marked where the line is from before the robust EV."""
    frame["Cautious EV"] = pd.to_numeric(frame["Cautious EV"])
    old = [index for index, line in enumerate(lines) if line.older_method]
    styled = frame.style.format(today_rows.signed_ev, na_rep="", subset=["Cautious EV"])
    return styled.format(lambda value: f"{today_rows.signed_ev(value)} ({today_rows.OLDER_EV})",
                         subset=pd.IndexSlice[old, ["Cautious EV"]]) if old else styled


def _bet_notes(lines: list[summary.Line]) -> None:
    if any(line.older_method for line in lines):
        st.caption(OLDER_TEXT)
    if any(line.earlier for line in lines):
        st.caption(f"\\* {EARLIER_TEXT}")


# --- Header, filters and rules --------------------------------------------------------------------------------

current = ui.page_header("Summary", "What the model's picks would have earned if you had followed them. Nothing here "
                                    "was really bet.")


def _rows(key: str) -> list[dict]:
    table = ui.table(key)
    return table.rows if ui.available(table, quiet=True) else []


def _my_coupons() -> tuple[list[coupons.Settled], str]:
    """My coupons with their results, and why they cannot be read."""
    try:
        entries = bets_store.read(bets_store.bets_path(current.data_dir), read_only=current.demo)
    except bets_store.BetsError as error:
        return [], str(error)
    rows = demo_bets.reader(_rows, st.session_state.get("bets_example") or demo_bets.NO_EDGE) if current.demo else _rows
    return coupons.settle_all(entries, coupons.read_scores(rows, coupons.player_results(current.data_dir, entries))), ""


def _player_lines() -> list[dict]:
    try:
        return matchups_lines.read_table(current.data_dir)
    except matchups_store.MatchupsError as error:
        st.error(str(error))
        return []


def _players() -> None:
    """My player bets and lines, apart from every count of the game lines."""
    st.caption("Player bets and player lines, apart from everything on Game lines. They have no grade and no strategy.")
    settled, problem = _my_coupons()
    if problem:
        st.error(problem, title="Your bets cannot be read")
    mine = [one for one in settled if one.coupon.kind == coupons.PLAYERS]
    st.subheader("Your player coupons")
    if not mine:
        st.caption("None yet. Add one on My bets with the market Player.")
    else:
        kind, = portfolio.kinds(mine)
        st.markdown(f"{summary.plural(kind.count, 'coupon')}, {kind.settled} settled, profit **{summary.money(kind.profit / 100)}**.")
        st.table(pd.DataFrame([{
            "Date": one.coupon.night.isoformat().replace("-", HYPHEN),
            "Coupon": "  \n".join(f"{_whole(leg.game)}, {leg.pick}" for leg in one.coupon.legs),
            "Stake": summary.plain(one.coupon.stake / 100), "Real odds": f"{one.coupon.odds:.2f}", "Result": one.result.state,
            "Profit": summary.money(one.profit / 100) if one.done else "–",
        } for one in reversed(mine)]), hide_index=True, border="horizontal", alt="Your player coupons, newest first")
        st.caption("A double with a player bet is here as a whole.")
    lines = _player_lines()
    st.subheader("Your player lines")
    if not lines:
        st.caption("None yet. Type them on the page Matchups.")
    else:
        ui.show(matchups_rows.line_rows(list(reversed(lines))), {
            "date": "NBA date", "game": "Game", "player": "Player", "statistic": "Statistic", "line": "Line", "closing": "Closing line",
            "forecast": "Forecast", "real": "What he did"},
            formats={"line": ui.POINTS, "forecast": ui.POINTS, "closing": ui.POINTS}, key="summary_player_lines",
            alt="Your player lines with closing lines, forecasts and results, newest first")
        closed = sum(row["closing"] is not None for row in lines)
        st.caption(f"{closed} of {summary.plural(len(lines), 'line')} with a closing line.")
    st.subheader("Forecast against result")
    if rows := player_summary.statistic_rows(lines):
        st.table(pd.DataFrame(rows), hide_index=True, border="horizontal", alt="Average errors on your player lines by statistic")
        st.caption("Average distance from what the player did, on your finished lines whose player played and had a forecast.")
    try:
        entry = matchups_store.latest(matchups_store.read(matchups_store.store_path(current.data_dir), matchups_store.EVALUATION)).get("players")
    except matchups_store.MatchupsError:
        entry = None
    if rows := player_summary.all_forecasts(entry.body if entry else None):
        st.table(pd.DataFrame(rows), hide_index=True, border="horizontal", alt="Average errors of all player forecasts by statistic")
        st.caption(f"All player forecasts of this method, with or without a line of yours: {entry.body['player_games']} player games.")
    if not lines and not entry:
        st.caption("Nothing is finished yet.")


area = st.segmented_control("Show", [GAME_LINES, PLAYER_PART], default=GAME_LINES, key="summary_area", label_visibility="collapsed") or GAME_LINES
if area == PLAYER_PART:
    _players()
    st.stop()
book = summary.read_book(_rows)
now = ui.now()
today = summary.nba_today(now)
if not book.lines and not book.uncounted:
    st.info("No line is stored yet. Enter lines on the Inputs page and import them; the bets and their results "
            "appear here.", icon=":material/edit_note:")

saved = _saved()
if saved["team"] != ALL_TEAMS and saved["team"] not in book.teams:
    saved["team"] = ALL_TEAMS
if OPEN_TAB not in st.session_state:  # Streamlit forgets the open tab on a visit to another page.
    st.session_state[OPEN_TAB] = saved.get("tab", RESULTS)
on_tonight = st.session_state[OPEN_TAB] == TONIGHT
with st.container(horizontal=True, vertical_alignment="bottom"):
    st.session_state["summary_team"] = saved["team"]
    st.selectbox("Team", [ALL_TEAMS, *book.teams], key="summary_team", width=180, on_change=_keep,
                 args=("team", "summary_team"), format_func=lambda team: "All teams" if team == ALL_TEAMS else team,
                 help="The full-game and Q1 totals of the team's games and its own Q1 line, home or away as it "
                      "played. Never the opponent's line.")
    _segmented("Market", "product", summary.PRODUCTS)
    _segmented("Period", "period", summary.PERIODS, disabled=on_tonight,
               help_text="NBA dates up to today. Tonight always shows the current NBA date.")
with st.container(border=True):
    _segmented("How you bet", "strategy", STRATEGIES)
    view = summary.View(saved["strategy"], dict(saved["stakes"]), saved["team"], saved["product"], saved["period"])
    st.caption(summary.strategy_text(view))
    for column, grade in zip(st.columns(len(GRADES), gap="large"), GRADES, strict=True):
        with column:
            _stake(grade)
    if not view.main_rules:
        with st.container(horizontal=True, vertical_alignment="center"):
            st.warning(notes.SUMMARY_CHANGED_TEXT, icon=":material/info:", width=560)
            st.button("Back to main rules", key="summary_reset", on_click=_main_rules)

no_stake = not any(view.stakes.values())
picks = summary.select(book.lines, view, today)
verdict = summary.main_verdict(book, today)
tonight, results, strategies, bets, weekly = st.tabs([TONIGHT, RESULTS, STRATEGY_TAB, BETS, WEEK], key=OPEN_TAB,
                                             on_change="rerun")
saved["tab"] = st.session_state[OPEN_TAB]


def _my_bets_mode() -> str:
    """The choice for this evening on My bets; its main rule when nothing is chosen or the file cannot be read."""
    try:
        entries = bets_store.read(bets_store.bets_path(current.data_dir), read_only=current.demo)
    except bets_store.BetsError:
        return proposal.PER_GAME
    return proposal.read_choices(entries, today).mode


def _nothing_settled() -> None:
    if no_stake:
        st.info("Every stake is 0, so there is no bet. Set a stake above.", icon=":material/payments:")
    else:
        st.info("No settled bet matches your choices yet. Bets appear here once their games have a result.",
                icon=":material/hourglass_empty:")


# --- Tonight ---------------------------------------------------------------------------------------------------

if tonight.open:
    with tonight:
        night = summary.tonight(book, view, now)
        st.caption(f"NBA date {summary.day_text(night.game_date)}, by your rules")
        if not night.games and not night.rows:
            st.markdown("## No games tonight")
            st.caption("No game of this NBA date is in the exports. Daily Update reads the schedule.")
        else:
            count = len(night.open_bets)
            st.markdown("## " + (f"{summary.plural(count, 'bet')} tonight" if count
                                 else "No open bet left tonight" if night.bets else "No bet tonight"))
        st.markdown(summary.real_money_sentence(verdict))
        if (night.games or night.rows) and no_stake:
            st.info("Every stake is 0, so nothing is bet. Set a stake above.", icon=":material/payments:")
        elif night.games and not night.graded:
            st.info("No graded line for tonight with these filters. Enter lines on the Inputs page and import them.",
                    icon=":material/edit_note:")
        elif night.games and not night.bets:
            st.info(f"{summary.plural(night.graded, 'graded line')} tonight, but none that your rules bet. PASS means "
                    "the model sees no reason to bet.", icon=":material/do_not_disturb_on:")
        if night.open_bets:
            for column, (label, value) in zip(st.columns(3), (
                    ("At stake", summary.plain(night.stake)), ("If all win", summary.money(night.all_win)),
                    ("If all lose", summary.money(-night.stake))), strict=True):
                column.metric(label, value)
        if len(night.bets) > len(night.open_bets):
            finished = len(night.bets) - len(night.open_bets)
            st.caption(f"{summary.plural(finished, 'bet')} of tonight already finished or refunded and left out of these "
                       "amounts.")
        if night.shared_games:
            st.info(f"More than one bet on the same game: {', '.join(night.shared_games)}. Such bets often win or lose "
                    "together, so the risk is larger than it looks.", icon=":material/link:")
        if night.rows:
            st.subheader("Tonight's graded picks")
            st.table(pd.DataFrame([{
                "Your bet": f"**{summary.plain(row.stake)}**" if row.chosen else "not chosen",
                "Date": row.line.game_date.replace("-", HYPHEN),
                "Game": f"{_whole(row.line.game)}, {row.tipoff.astimezone(WARSAW):%H:%M}",
                "Pick": f"{_whole(summary.MARKET[row.line.market].short)}: {_whole(row.line.pick)} "
                        f"{_whole(f'at {row.line.odds:.2f}')}",
                "Grade": row.line.grade,
                "Cautious EV": today_rows.cautious_ev(row.line.ev_robust, row.line.ev),
                "Result": summary.outcome(row.line), "Profit": _tonight_profit(row),
                "Check first": ". ".join(row.checks) + ".",
            } for row in night.rows]), hide_index=True, alt="Tonight's graded picks, the chosen bets first",
                height=TONIGHT_HEIGHT if len(night.rows) > TABLE_ROWS else "content")
            st.caption("Times are Poland time; odds are the stored ones. PASS picks are listed only when you stake "
                       f"them. {notes.CAUTIOUS_EV_TEXT}")
            ui.q1_grades_note(_has_q1(row.line for row in night.rows))
            if any(row.line.older_method for row in night.rows):
                st.caption(OLDER_TEXT)
            st.caption(tonight_picks.difference_text(_my_bets_mode(), view))
        if night.uncounted:
            st.caption("Stored lines that are not bets here: " + "; ".join(
                f"{row.away} @ {row.home}, {summary.MARKET[row.market].short} ({row.reason})" for row in night.uncounted)
                + ".")
        st.caption(notes.SUMMARY_PAST_TESTS)

# --- Results ---------------------------------------------------------------------------------------------------

if results.open:
    with results:
        chosen = summary.bets(book, view, today)
        result = summary.track(chosen, view.stakes)
        if not result.settled:
            _nothing_settled()
        else:
            st.caption(f"{'Loss' if result.profit < 0 else 'Profit'} with your rules, "
                       f"{summary.plural(result.settled, 'settled bet')}")
            st.markdown(f"# {_coloured(result.profit, summary.money(result.profit))}")
            st.markdown(summary.result_sentence(result))
            left, middle, right = st.columns(3)
            with left:
                st.metric("Win rate", summary.percent(result.win_rate))
                st.caption(f"needs about {summary.percent(result.break_even)} to break even"
                           f"{'' if result.equal_odds else ', on average: the odds differ'}" if result.equal_stakes
                           else "your stakes differ, so there is no single rate to break even")
            with middle:
                st.metric(f"Return per 100 {CURRENCY} staked", _per_100(result.per_100))
                st.caption(f"coin flips at the same odds: {_per_100(result.coin_per_100)}; "
                           f"{summary.plain(result.staked)} staked")
            with right:
                st.metric("Biggest drop", summary.plain(result.drop))
                st.caption("from the best point, day by day")
        if listed := summary.finished(chosen):
            st.subheader("The bets behind these numbers")
            _bets_table(listed, view.stakes, "summary_results_bets", "The bets behind the numbers above, newest first")
        if result.waiting:
            st.caption(f"Without a result yet, and in none of these numbers: {summary.plural(result.waiting, 'bet')}.")
        if result.settled:
            st.subheader("Profit over time")
            _profit_chart(result)
            st.caption("The line is your result. Shaded: where about 99 of 100 runs of coin-flip bets with the same "
                       "stakes and odds would be. Bets on one game are taken to win or lose together.")
        st.subheader("How often did each grade win?")
        if any(line.settled for line in picks):
            table = summary.grade_table(picks, view)
            for column, (name, cells) in zip(st.columns(len(table), gap="medium"), table.items(), strict=True):
                with column:
                    _grade_chart(name, cells)
            st.caption("Every finished pick, whatever your stakes and strategy. The upright mark is the win rate needed "
                       "to break even at the stored odds. Refunds are left out.")
            ui.q1_grades_note(_has_q1(picks))
        else:
            st.caption("No finished pick matches the filters yet.")
        with st.container(border=True):
            st.subheader("Can this be trusted yet?")
            if view.is_main:
                st.markdown(f"**{summary.VERDICTS[verdict.state]}**")
                st.markdown(summary.verdict_sentence(verdict))
            else:
                st.markdown("**This view only describes**")
                st.markdown(notes.SUMMARY_DESCRIBES_TEXT)
                if view.team != ALL_TEAMS:
                    st.markdown("With 30 teams to choose from, a few always look good by luck alone.")
            st.markdown(notes.SUMMARY_GRADES_TEXT)

# --- Strategies ------------------------------------------------------------------------------------------------

if strategies.open:
    with strategies:
        st.subheader("Three ways to choose, side by side")
        st.markdown(notes.SUMMARY_SCOREBOARD_TEXT)
        placed = {name: summary.bets(book, replace(view, strategy=name), today) for name in STRATEGIES}
        runs = {name: summary.track(lines, view.stakes) for name, lines in placed.items()}
        if not any(run.settled for run in runs.values()):
            _nothing_settled()
        else:
            st.table(pd.DataFrame([{
                "Strategy": f"**{_whole(STRATEGIES[name])}**", "Settled bets": str(run.settled),
                "Win rate": summary.percent(run.win_rate),
                f"Return per 100 {CURRENCY}": f"**{_whole(_per_100(run.per_100))}**",
                f"Coin flips per 100 {CURRENCY}": _whole(_per_100(run.coin_per_100)),
                "Profit": summary.money(run.profit), "Biggest drop": summary.plain(run.drop),
            } for name, run in runs.items()]), hide_index=True,
                alt="The three strategies with the present filters and stakes")
            st.caption(f"Compare the return per 100 {CURRENCY}, not the profit: a strategy with more bets puts more "
                       "money at risk, so it wins or loses more.")
            st.subheader("The bets of one strategy")
            if saved.get("listed_for") != view.strategy:  # Start with the strategy chosen above, and follow it.
                saved["listed"] = saved["listed_for"] = view.strategy
            _segmented("The strategy to list", "listed", STRATEGIES, hidden=True)
            if listed := summary.finished(placed[saved["listed"]]):
                _bets_table(listed, view.stakes, "summary_strategy_bets",
                            f"The bets of {STRATEGIES[saved['listed']]}, newest first")
                if void := runs[saved["listed"]].void:
                    st.caption(f"The list also holds {summary.plural(void, 'bet')} refunded because the game was postponed "
                               "or moved. The settled bets above leave such refunds out.")
            else:
                st.caption("This strategy has no finished bet with these filters.")
            st.subheader("Profit over time, side by side")
            _strategy_chart(runs)
        st.caption(notes.SUMMARY_PAST_TESTS)

# --- Every bet -------------------------------------------------------------------------------------------------

if bets.open:
    with bets:
        mine = set(summary.bets(book, view, today))
        finished = [line for line in summary.with_bets(picks, mine) if line.settled or line.void]
        if not finished:
            _nothing_settled()
        else:
            placed = sum(line in mine for line in finished)
            st.subheader(f"{summary.plural(placed, 'bet')} from {summary.plural(len(finished), 'finished pick')}")
            grades = {"All": "All grades", **{grade: grade for grade in GRADES}}
            _saved().setdefault("grade", "All")
            _segmented("Grade", "grade", grades, hidden=True)
            shown = [line for line in reversed(finished) if saved["grade"] in ("All", line.grade)]
            ui.show([{
                "date": line.game_date, "game": line.game, "market": summary.MARKET[line.market].short,
                "grade": line.grade, "ev": line.shown_ev, "pick": line.pick, "odds": line.odds, "points": line.points,
                "result": line.result or
                ("Refunded, game postponed" if line in mine else "Game postponed"),
                "bet": summary.plain(view.stakes[line.grade]) if line in mine else "not bet",
                "profit": summary.money(summary.gain(line, view.stakes[line.grade])) if line in mine else "not bet",
                "note": "Earlier version of the line" if line.earlier else None,
            } for line in shown], {
                "date": "NBA date", "game": "Game", "market": "Market", "grade": "Grade", "ev": "Cautious EV",
                "pick": "Pick", "odds": "Odds",
                "points": "Points scored", "result": "Result", "bet": "Your bet", "profit": "Profit",
                **({"note": "Note"} if any(line.earlier for line in shown) else {}),
            }, formats={"odds": ui.ODDS, "points": "%.0f"}, key="summary_bets", pinned=("date",), height=560,
                alt="Finished picks, newest first, with the bets the strategy skipped marked",
                style=lambda frame: _ev_marked(frame, shown), helps={"ev": EV_HELP},
                widths={"ev": _ev_width(shown)})
            st.caption("Newest first. *not bet* marks the finished picks that your strategy or your stakes skipped. A "
                       "refunded bet gives the stake back. *Refunded, game postponed* means that the game was postponed "
                       "or moved after the choice; such a bet is not counted as settled.")
            ui.q1_grades_note(_has_q1(shown))
            if any(line.older_method for line in shown):
                st.caption(OLDER_TEXT)
            if any(line.earlier for line in shown):
                st.caption(EARLIER_TEXT)

# --- Week in review --------------------------------------------------------------------------------------------


def _week_table(title: str, rows: list[dict], empty: str) -> None:
    st.subheader(title)
    if rows:
        st.table(pd.DataFrame(rows), hide_index=True, border="horizontal", alt=title)
    else:
        st.caption(empty)


def _week() -> None:
    day = st.date_input("Any day of the week", value=today - timedelta(days=1), max_value=today, key="summary_week", format="YYYY-MM-DD",
                        width=210, help="NBA dates, Monday to Sunday.") or today - timedelta(days=1)
    chosen = week.week_of(day)
    st.markdown(f"## {chosen.text}")
    st.markdown(f"**{week.WARNING}**")
    settled, problem = _my_coupons()
    if problem:
        st.error(problem, title="Your bets cannot be read")
    rows = demo_bets.reader(_rows, demo_bets.NO_EDGE) if current.demo else _rows
    try:
        saved_games = matchups_store.read(matchups_store.store_path(current.data_dir), matchups_store.GAME)
    except matchups_store.MatchupsError:
        saved_games = ()
    found = week.review(week.Sources(
        book, {key: list(rows(key)) for key in ("market_journal", "q1_journal", "results_queue", "clv_lines")}, settled,
        [] if current.demo else season_facts.played(current, chosen.last)[0], week.out_players(saved_games), _player_lines()), chosen, now)
    st.caption("The filters, the stakes and the strategy above do not change this tab.")
    if found.empty:
        st.info("Nothing is stored for this week.", icon=":material/event_busy:")
        return
    st.caption(f"{summary.plural(found.games, 'finished game')} in this week.")
    _week_table("Average error", week.error_rows(found), "No finished game with your line and our forecast.")
    if found.errors:
        st.caption("Points between the real number and ours, and between the real number and the line, on the same games.")
    _week_table("The five largest misses of our totals", week.miss_rows(found), "No finished game with your line and our forecast.")
    if found.misses:
        st.caption("The facts are what the app has stored about the game. They are not an explanation.")
    _week_table("Picks", week.pick_rows(found), "")
    ui.q1_grades_note(_has_q1(line for line in book.lines if line.game_date in chosen and line.grade in ("A", "B")))
    _week_table("Your coupons", week.coupon_rows(found), "No coupon in this week.")
    if found.open_coupons:
        st.caption(f"{summary.plural(found.open_coupons, 'coupon')} without a result yet.")
    _week_table("Closing lines", week.closing_rows(found), "None of your lines of this week can have a closing line yet.")
    st.subheader("Still to type")
    st.markdown("\n".join(f"- {one.text}{f' (**{week.days_text(one)}**)' if week.days_text(one) else ''}" for one in found.todo) or "Nothing.")
    if found.gone:
        st.caption(f"Too late: {'; '.join(found.gone)}.")
    if st.button("Save as a file", icon=":material/save:", disabled=current.demo, help=notes.DEMO_INPUTS_TEXT if current.demo else None):
        try:
            target = week.save(current.data_dir.parent / "outputs", found, now.astimezone(WARSAW))
        except OSError as error:
            st.error(f"The file could not be written: {error}")
        else:
            st.success(f"Saved as {target.name} in the outputs folder. It holds your own coupons, so keep it private.")


if weekly.open:
    with weekly:
        _week()
