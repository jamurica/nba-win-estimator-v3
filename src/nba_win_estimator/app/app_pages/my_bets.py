"""My bets: the coupons I really placed, what they earned and my balance.

The page only draws and saves what I type. Every number and every rule is in the modules coupons and portfolio of
nba_win_estimator.app; what I save goes to data/bets/bets.sqlite3 and nowhere else.
"""

from collections.abc import Sequence
from datetime import date, datetime, time
from uuid import uuid4

import altair as alt
import pandas as pd
import streamlit as st

from nba_win_estimator import bets_store
from nba_win_estimator.app import coupons, notes, portfolio, summary, ui
from nba_win_estimator.app.coupons import (
    ASK,
    OPEN,
    POSTPONED,
    Coupon,
    CouponError,
    Leg,
    Settled,
)
from nba_win_estimator.app.summary import CURRENCY, LOST, REFUNDED, WON
from nba_win_estimator.bets_store import BetsError, Change
from nba_win_estimator.v40_daily_view import WARSAW

ADD, PORTFOLIO, COUPONS = "Add a coupon", "Portfolio", "My coupons"
OPEN_TAB, KEPT_TAB, FORM, NOTICE = "bets_tab", "bets_open_tab", "bets_form", "bets_notice"
KEEP = {"persist_state": "session"}  # A half-typed coupon survives a look at another tab or page.
DARK = st.context.theme.type == "dark"
INK = "#e8e6e1" if DARK else "#2b2a27"
GRID = "#8b8881"
PAID = "#e0834a" if DARK else "#b0591f"
CHART_HEIGHT = 280
TABLE_ROWS, TABLE_HEIGHT = 8, 560
SINGLE, DOUBLE = "Single", "Double"
SIDES = {"OVER": "Over", "UNDER": "Under"}
AUTOMATIC = "Automatic"
RESULTS = (AUTOMATIC, WON, LOST, REFUNDED, coupons.OTHER)
TAX_TEXT = "Copy the amount from the coupon, stake included. Tax is then already counted, whichever bookmaker you use."


def _money(value: int) -> str:
    """A profit or loss in grosz, with its sign."""
    return summary.money(value / 100)


def _plain(value: int) -> str:
    return f"{summary.MINUS if value < 0 else ''}{summary.plain(value / 100)}"


def _coloured(value: int) -> str:
    text = _money(value)
    return f":{'blue' if value > 0 else 'orange'}[{text}]" if value else text


def _whole(text: str) -> str:
    return text.replace(" ", summary.SPACE)


def _when(moment: datetime) -> str:
    local = moment.astimezone(WARSAW)
    return f"{summary.day_text(local.date())}, {local:%H:%M}"


def _rows(key: str) -> list[dict]:
    table = ui.table(key)
    return table.rows if ui.available(table, quiet=True) else []


def _save(changes: Sequence[Change], notice: str, *, seen: int | None = None, form_done: bool = False) -> None:
    """Save all of it or nothing, and say which."""
    try:
        bets_store.save(path, changes, now=ui.now(), seen=seen)
    except BetsError as error:
        st.error(str(error), title="Nothing was saved")
        return
    st.session_state[NOTICE] = notice
    if form_done:
        _new_form()
    st.rerun()


# --- The form's state ------------------------------------------------------------------------------------------


def _new_form() -> dict:
    """An empty form. Its token becomes the coupon's key, so that a form sent twice is saved once."""
    st.session_state[FORM] = {"token": uuid4().hex, "coupon": None}
    return st.session_state[FORM]


def _form() -> dict:
    return st.session_state.get(FORM) or _new_form()


def _key(name: str) -> str:
    return f"bets_{_form()['token']}_{name}"


def _line_key(number: int, fixture_id: str, market: str) -> str:
    """The side and line start anew when another game or market is chosen."""
    return _key(f"{number}_{fixture_id}_{market}")


def _fill(coupon: Coupon) -> None:
    """Open the form with a saved coupon, to correct it."""
    form = _new_form()
    form["coupon"] = coupon.key
    st.session_state[_key("shape")] = DOUBLE if coupon.double else SINGLE
    for number, leg in enumerate(coupon.legs, 1):
        st.session_state[_key(f"date_{number}")] = date.fromisoformat(leg.game_date)
        st.session_state[_key(f"game_{number}")] = leg.fixture_id
        st.session_state[_key(f"market_{number}")] = leg.market
        st.session_state[_line_key(number, leg.fixture_id, leg.market) + "_side"] = leg.side
        st.session_state[_line_key(number, leg.fixture_id, leg.market) + "_line"] = leg.line
    st.session_state[_key("stake")] = coupon.stake / 100
    st.session_state[_key("payout")] = coupon.payout / 100
    st.session_state[OPEN_TAB] = ADD


# --- What a new entry changes in the past ----------------------------------------------------------------------


def _changes_box(changes: list[Change], name: str) -> tuple[list[Change], int | None]:
    """Show which confirmed balances the entry touches, and add their new differences to what will be saved."""
    preview = portfolio.preview(entries, changes, scores, now)
    treatments = {}
    if preview.changes:
        with st.container(border=True):
            st.markdown("**This is from before a balance you confirmed.** The money you saw then stays true, so only the "
                        "difference saved with it changes:")
            for old, new in preview.changes:
                st.markdown(f"- {summary.day_text(coupons.nba_date(new.at))}: the difference was {_money(old.difference)} and "
                            f"becomes **{_money(new.difference)}** ({_treatment_text(new.difference, new.treatment)})")
                if not old.difference:
                    treatments[new.key] = _treatment(f"{name}_{new.key}", new.difference)
            st.caption(f"Your balance now: {_plain(preview.balance_before)} before, {_plain(preview.balance_after)} after.")
    extra = portfolio.confirmation_changes(preview.after, treatments)
    return [*changes, *extra], account.seen if extra else None


def _treatment_text(difference: int, treatment: str) -> str:
    if not difference:
        return "nothing left to explain"
    if treatment == portfolio.CORRECTION:
        return "a correction"
    return "money paid in" if difference > 0 else "money paid out"


def _treatment(key: str, difference: int) -> str:
    names = {portfolio.PAYMENT: "Money I paid in" if difference > 0 else "Money I paid out",
             portfolio.CORRECTION: "A correction, I cannot explain it"}
    return st.radio(f"What is the difference of {_money(difference)}?", list(names), format_func=names.get,
                    key=f"bets_treatment_{key}", horizontal=True, disabled=bool(blocked))


# --- Page ------------------------------------------------------------------------------------------------------

current = ui.page_header("My bets", "The coupons you really placed, what they gave you and your balance.")
path = bets_store.bets_path(current.data_dir)
try:
    entries = bets_store.read(path, read_only=current.demo)
except BetsError as error:
    st.error(str(error), title="Your bets cannot be read")
    st.stop()
blocked = notes.DEMO_INPUTS_TEXT if current.demo else ""
now = ui.now()
today = summary.nba_today(now)
scores = coupons.read_scores(_rows)
book = summary.read_book(_rows)
account = portfolio.read_account(entries, scores)
wallet = portfolio.picture(account, today, now=now)

if notice := st.session_state.pop(NOTICE, None):
    st.success(notice, icon=":material/check_circle:")
if OPEN_TAB not in st.session_state:  # Streamlit forgets the open tab on a visit to another page.
    st.session_state[OPEN_TAB] = st.session_state.get(KEPT_TAB, ADD)
add_tab, portfolio_tab, coupons_tab = st.tabs([ADD, PORTFOLIO, COUPONS], key=OPEN_TAB, on_change="rerun")
st.session_state[KEPT_TAB] = st.session_state[OPEN_TAB]


# --- Add a coupon ----------------------------------------------------------------------------------------------


def _leg_fields(number: int, double: bool, first_day: date) -> Leg | None:
    """The fields of one bet; None until a game is chosen."""
    with st.container(border=True):
        if double:
            st.markdown(f"**Bet {number}**")
        day = first_day
        if number > 1:
            day = st.date_input("NBA date of this bet", value=first_day, min_value=scores.dates[0], max_value=scores.dates[-1],
                                key=_key(f"date_{number}"), format="YYYY-MM-DD", **KEEP)
        games = {game.fixture_id: game for game in scores.games(day)}
        if not games:
            st.info(f"The exports have no game on {summary.day_text(day)}. Daily Update reads the schedule.",
                    icon=":material/event_busy:")
            return None

        def label(identifier: str) -> str:
            game = games[identifier]
            clock = f", {game.tipoff.astimezone(WARSAW):%H:%M}" if game.tipoff else ""
            off = ", postponed or moved" if scores.fixtures[identifier].off(day.isoformat()) else ""
            return f"{game.away} @ {game.home}{clock}{off}"

        left, right = st.columns(2)
        if st.session_state.get(_key(f"game_{number}")) not in games:
            st.session_state.pop(_key(f"game_{number}"), None)
        with left:
            chosen = st.selectbox("Game", list(games), index=None, format_func=label, key=_key(f"game_{number}"),
                                  placeholder="Choose a game", **KEEP)
        with right:
            market = st.selectbox("Market", list(summary.MARKET), format_func=lambda key: summary.MARKET[key].label,
                                  key=_key(f"market_{number}"), **KEEP)
        if chosen is None:
            return None
        game = games[chosen]
        stored = next((line for line in book.lines if line.key == (chosen, day.isoformat(), market)), None)
        base = _line_key(number, chosen, market)
        for name, value in (("_side", stored.side if stored else None), ("_line", stored.line if stored else None)):
            if value is not None and base + name not in st.session_state:
                st.session_state[base + name] = value
        left, right = st.columns(2)
        with left:
            side = st.segmented_control("Side", list(SIDES), format_func=SIDES.get, key=base + "_side", **KEEP)
        with right:
            line = st.number_input("Line on the coupon", value=None, step=0.5, format="%.1f", key=base + "_line",
                                   placeholder="For example 224.5", **KEEP)
        if stored:
            st.caption(f"Filled with your stored line, {_whole(stored.pick)}. Type what is printed on the coupon if it differs.")
        return Leg(chosen, day.isoformat(), game.away, game.home, market, side or "", line, game.tipoff)


def _placed_fields(day: date, saved: Coupon | None) -> tuple[datetime | None, bool]:
    """When the coupon was placed: the offered time, or one I type."""
    moment, estimated = ((saved.placed_at, saved.estimated) if saved else coupons.default_placed(day, scores, now))
    text = ("just before that night's first tipoff, marked as estimated" if estimated else "now" if moment == now
            else "as you saved it")
    if not st.checkbox("I know another time when I placed it", key=_key("typed_time"), **KEEP):
        st.caption(f"Placed: {_when(moment)} Poland time, {text}.")
        return moment, estimated
    local = moment.astimezone(WARSAW)
    left, right = st.columns(2)
    with left:
        placed_day = st.date_input("Date, Poland", value=local.date(), key=_key("placed_day"), format="YYYY-MM-DD", **KEEP)
    with right:
        clock = st.time_input("Time, Poland", value=time(local.hour, local.minute), step=60, key=_key("placed_time"), **KEEP)
    if placed_day is None or clock is None:
        return None, False
    return datetime.combine(placed_day, clock, WARSAW), False


def _before_you_save(legs: list[Leg], stake: float | None, payout: float | None) -> None:
    with st.container(border=True):
        st.markdown("**Before you save**")
        paid, pays = coupons.grosz(stake), coupons.grosz(payout)
        ready = bool(paid and pays and pays > paid > 0)
        chance = 0.5 ** max(1, len(legs))
        st.metric("Real odds", f"{pays / paid:.2f}" if ready else "–", help="The payout divided by the stake.")
        st.metric("It must win at least", summary.percent(paid / pays) if ready else "–",
                  help="Below this share of wins such coupons lose money.")
        st.metric("Real chance now", summary.percent(chance), help="Half for every bet, until your closing lines show an edge.")
        if ready:
            average = chance * pays - paid
            st.markdown(f"At this chance such a coupon {'costs' if average < 0 else 'gives'} **{_plain(abs(round(average)))}** on "
                        "average.")
        if paid and shown_week:
            used = shown_week.week_used + paid
            limit = shown_week.week_limit
            if shown_week.capital is not None and used > limit:
                st.warning(f"With it this NBA week has {_plain(used)} staked, above your limit of {_plain(limit)}.",
                           icon=":material/speed:")


if add_tab.open:
    with add_tab:
        form = _form()
        editing = next((one for one in account.coupons if one.coupon.key == form["coupon"]), None) if form["coupon"] else None
        if form["coupon"] and editing is None:
            form = _new_form()  # It was removed in another tab.
        if editing:
            with st.container(horizontal=True, vertical_alignment="center"):
                st.info(f"You are correcting the coupon of {summary.day_text(editing.coupon.night)}. The earlier version stays "
                        "in the file.", icon=":material/edit:")
                st.button("Stop correcting", on_click=_new_form)
        if not scores.dates:
            st.info("No games yet. Daily Update reads the schedule; then you can add a coupon.", icon=":material/event_busy:")
        else:
            st.subheader("Copy it from the coupon")
            fields, aside = st.columns([5, 3], gap="large")
            with fields:
                first, last = scores.dates[0], scores.dates[-1]
                with st.container(horizontal=True, vertical_alignment="bottom"):
                    day = st.date_input("NBA date", value=min(max(today, first), last), min_value=first, max_value=last,
                                        key=_key("date_1"), format="YYYY-MM-DD", width=170,
                                        help="The date of the game in the United States. Choose a past date for a coupon you "
                                             "forgot to enter.", **KEEP)
                    shape = st.segmented_control("Coupon", [SINGLE, DOUBLE], key=_key("shape"), default=SINGLE, **KEEP) or SINGLE
                if day is None:
                    st.stop()
                if day < today:
                    st.caption("A past night: the coupon is settled at once and marked “added later”.")
                legs = [_leg_fields(number, shape == DOUBLE, day) for number in range(1, 3 if shape == DOUBLE else 2)]
                left, right = st.columns(2)
                with left:
                    stake = st.number_input(f"Stake, {CURRENCY}", value=None, min_value=0.0, step=1.0, format="%.2f",
                                            key=_key("stake"), placeholder="For example 10", **KEEP)
                with right:
                    payout = st.number_input(f"Coupon pays if it wins, {CURRENCY}", value=None, min_value=0.0, step=0.01,
                                             format="%.2f", key=_key("payout"), placeholder="For example 16.28", **KEEP)
                st.caption(TAX_TEXT)
                placed_at, estimated = _placed_fields(day, editing.coupon if editing else None)
            legs = [leg for leg in legs if leg is not None]
            missing = (2 if shape == DOUBLE else 1) - len(legs)
            shown_week = portfolio.picture(account, today, now=now) if portfolio.week_of(day) == portfolio.week_of(today) else None
            with aside:
                _before_you_save(legs, stake, payout)
            with fields:
                made, errors = None, []
                try:
                    made = coupons.make_coupon(form["coupon"] or form["token"], legs, stake, payout, placed_at,
                                               estimated=estimated, scores=scores, now=now)
                except CouponError as error:
                    errors = error.errors
                if missing:
                    made, errors = None, ["Choose a game for every bet", *(text for text in errors if "one bet, or two" not in text)]
                to_save, seen, sure = [], None, True
                if made:
                    change = Change(bets_store.COUPON, made.key, made.body(), editing.coupon.revision if editing else 0)
                    to_save, seen = _changes_box([change], form["token"])
                    if coupons.twins(made, [one.coupon for one in account.coupons]):
                        st.warning("You already saved a coupon with the same bets, stake and payout.", icon=":material/content_copy:")
                        sure = st.checkbox("This is another coupon", key=_key("sure"))
                if st.button("Save the correction" if editing else "Save the coupon", type="primary", icon=":material/save:",
                             disabled=bool(blocked), help=blocked or None):
                    if errors:
                        ui.errors_box("The coupon is not saved yet", errors)
                    elif not sure:
                        ui.errors_box("The coupon is not saved yet", ["Say that this is another coupon"])
                    else:
                        result = coupons.automatic(made, scores)
                        text = "Correction saved." if editing else "Coupon saved."
                        profit = f" {result.state}, {_money((result.paid or 0) - made.stake)}." if result.done else ""
                        _save(to_save, f"{text}{profit}" if result.done else f"{text} The next Daily Update after the game "
                              "settles it.", seen=seen, form_done=True)
                if blocked:
                    st.caption(blocked)


# --- Portfolio -------------------------------------------------------------------------------------------------


def _balance_chart(days: list[portfolio.Day]) -> None:
    rows = pd.DataFrame([{"Date": pd.Timestamp(row.day), "Balance": row.balance / 100, "Paid in, less paid out": row.paid / 100,
                          "Profit": row.profit / 100} for row in days])
    names = ["Balance", "Paid in, less paid out"]
    long = rows.melt(["Date", "Profit"], names, var_name="Line", value_name="Amount")
    axis = alt.X("Date:T", title=None, axis=alt.Axis(format="%-d %b", labelOverlap=True, grid=False, tickCount=6))
    amount = alt.Y("Amount:Q", title=CURRENCY, scale=alt.Scale(zero=False), axis=alt.Axis(format=",.0f", tickCount=5))
    colour = alt.Color("Line:N", scale=alt.Scale(domain=names, range=[INK, PAID]),
                       legend=alt.Legend(title=None, orient="top", symbolStrokeWidth=3, symbolSize=300))
    dash = alt.StrokeDash("Line:N", scale=alt.Scale(domain=names, range=[[1, 0], [6, 3]]), legend=None)
    lines = alt.Chart(long).mark_line(strokeWidth=2.5, interpolate="step-after").encode(x=axis, y=amount, color=colour,
                                                                                      strokeDash=dash)
    near = alt.selection_point(nearest=True, on="pointerover", fields=["Date"], empty=False)
    hover = alt.Chart(rows).mark_rule(color=GRID).encode(
        x=axis, opacity=alt.condition(near, alt.value(1), alt.value(0)),
        tooltip=[alt.Tooltip("Date:T", format="%-d %b %Y"), alt.Tooltip("Balance:Q", format=",.2f"),
                 alt.Tooltip("Paid in, less paid out:Q", format=",.2f"), alt.Tooltip("Profit:Q", format="+,.2f")]).add_params(near)
    st.altair_chart((lines + hover).properties(height=CHART_HEIGHT), width="stretch",
                    alt=f"The balance ends at {_plain(days[-1].balance)} and the money paid in at {_plain(days[-1].paid)}")


def _group_table(groups: list[portfolio.Group]) -> None:
    def per_100(tally: portfolio.Tally) -> str:
        return "–" if tally.per_100 is None else _whole(f"{summary.money(round(tally.per_100, 1))}")

    st.table(pd.DataFrame([{
        "Coupons": f"**{group.label}**", "Settled": str(group.all.settled), "Won": f"{group.all.won} of {group.all.decided}",
        "Needed": summary.percent(group.all.needed), f"Per 100 {CURRENCY} bet": per_100(group.all),
        "Profit": _coloured(group.all.profit), "Profit without those added later": _coloured(group.in_time.profit),
        "Reading": summary.VERDICTS[group.reading.state] if group.reading.read_at else
                   f"Too early: {group.all.settled} of {summary.READ_EVERY}",
    } for group in groups]), hide_index=True, border="horizontal", alt="Your coupons beside the program's picks")


def _confirm_box() -> None:
    first = not account.confirmations
    st.markdown(f"**{'Start with the money you have' if first else 'Confirm the balance every Sunday'}**")
    waiting = portfolio.in_the_way(account, now)
    if waiting:
        st.info("First these coupons need a sure result: " + "; ".join(one.coupon.text for one in waiting) + ". Otherwise a win "
                "that is already paid would be saved as money you paid in.", icon=":material/hourglass_empty:")
        return
    expected, staked = portfolio.expected(account, now)
    typed = st.number_input(f"Money at your bookmakers now, {CURRENCY}", value=None, min_value=0.0, step=1.0, format="%.2f",
                            key=f"bets_confirm_{account.seen}", help="The sum of what your accounts show, without the stakes of "
                                                                    "open coupons.")
    if not first:
        st.caption(f"The page expects {_plain(expected)}: balance {_plain(expected + staked)}, of which {_plain(staked)} is staked "
                   "on open coupons.")
    seen_money = coupons.grosz(typed)
    treatment, difference = portfolio.PAYMENT, 0
    if seen_money is not None:
        difference = seen_money - expected
        if first:
            st.markdown("It becomes your capital. Stakes are counted from the last confirmed balance.")
        elif difference:
            treatment = _treatment("new", difference)
        else:
            st.markdown("It agrees with your coupons.")
    if st.button("Confirm the balance", disabled=bool(blocked) or seen_money is None, help=blocked or None):
        body = portfolio.confirmation_body(now, seen_money, difference, treatment)
        text = "" if first or not difference else f" The difference of {_money(difference)} is saved as {_treatment_text(difference, treatment)}."
        _save([Change(bets_store.BALANCE, uuid4().hex, body)], f"Balance confirmed: {_plain(seen_money + staked)}.{text}",
              seen=account.seen)


def _payment_box() -> None:
    st.markdown("**Money paid in or out**")
    token = f"bets_pay_{account.seen}"
    left, right = st.columns(2)
    with left:
        way = st.segmented_control("What I did", ["Paid in", "Paid out"], default="Paid in", key=f"{token}_way") or "Paid in"
        amount = st.number_input(f"Amount, {CURRENCY}", value=None, min_value=0.0, step=1.0, format="%.2f", key=f"{token}_amount")
    with right:
        local = now.astimezone(WARSAW)
        day = st.date_input("Date, Poland", value=local.date(), max_value=local.date(), key=f"{token}_day", format="YYYY-MM-DD")
        clock = st.time_input("Time, Poland", value=time(local.hour, local.minute), step=60, key=f"{token}_time")
    if amount and day and clock:
        at = min(datetime.combine(day, clock, WARSAW).astimezone(now.tzinfo), now) if day == local.date() else \
            datetime.combine(day, clock, WARSAW)
        body = portfolio.payment_body(amount, out=way == "Paid out", at=at, now=now)
        to_save, seen = _changes_box([Change(bets_store.MONEY, uuid4().hex, body)], token)
        if st.button(f"Save: {way.lower()} {_plain(abs(body['amount']))}", disabled=bool(blocked), help=blocked or None):
            _save(to_save, f"Saved: {way.lower()} {_plain(abs(body['amount']))}. It counts for the size of stakes "
                  + ("from your next confirmed balance." if way == "Paid in" else "at once."), seen=seen)
    else:
        st.caption("A top-up raises the balance and the line of money paid in. It never counts as a win.")


def _money_entries() -> None:
    """Every payment and confirmation, newest first, and the way to take one back."""
    rows = [(one.at, "Paid in" if one.amount > 0 else "Paid out", _plain(abs(one.amount)), "", bets_store.MONEY, one.key, one.revision)
            for one in account.payments]
    rows += [(one.at, "Confirmed balance", _plain(one.balance),
              f"{_money(one.difference)}, {_treatment_text(one.difference, one.treatment)}" if one.difference else "agreed",
              bets_store.BALANCE, one.key, one.revision) for one in account.confirmations]
    if not rows:
        return
    rows.sort(key=lambda row: row[0], reverse=True)
    with st.expander("Payments and confirmed balances", key="bets_money_entries"):
        st.table(pd.DataFrame([{"When, Poland": _when(row[0]), "What": row[1], "Amount": row[2], "Difference": row[3]}
                               for row in rows]), hide_index=True, border="horizontal", alt="Payments and confirmations")
        names = {row[5]: f"{_when(row[0])}: {row[1].lower()} {row[2]}" for row in rows}
        chosen = st.selectbox("Remove a wrong entry", list(names), index=None, format_func=names.get, key="bets_remove_money",
                              placeholder="Choose an entry")
        if chosen:
            row = next(row for row in rows if row[5] == chosen)
            to_save, seen = _changes_box([Change(row[4], chosen, {"removed": True}, row[6])], f"remove_{chosen}")
            if st.button("Remove this entry", disabled=bool(blocked), help=blocked or None):
                _save(to_save, f"Removed: {names[chosen]}. It stays in the file as removed.", seen=seen)


def _outdated_box() -> None:
    changed = [one for one in account.confirmations if one.outdated]
    if not changed:
        return
    with st.container(border=True):
        st.warning("A result changed after you confirmed a balance. The money you saw stays true, so the difference is new.",
                   icon=":material/published_with_changes:")
        treatments = {}
        for one in changed:
            st.markdown(f"- {summary.day_text(coupons.nba_date(one.at))}: {_money(one.saved_difference)} when saved, "
                        f"**{_money(one.difference)}** now")
            if one.difference:
                treatments[one.key] = _treatment(f"outdated_{one.key}", one.difference)
        if st.button("Save the new difference", disabled=bool(blocked), help=blocked or None):
            _save(portfolio.confirmation_changes(account, treatments), "The new difference is saved.", seen=account.seen)


def _portfolio() -> None:
    first = min([one.coupon.placed_at for one in account.coupons] + [one.at for one in (*account.payments, *account.confirmations)],
                default=now)
    with st.container(horizontal=True, vertical_alignment="bottom"):
        day = st.date_input("As of the end of NBA date", value=today, min_value=min(coupons.nba_date(first), today),
                            max_value=today, key="bets_as_of", format="YYYY-MM-DD", width=210, **KEEP) or today
    past = day < today
    shown = portfolio.picture(account, day) if past else wallet
    if past:
        st.caption(f"How it was at the end of {summary.day_text(day)}, from everything you have entered by now.")
    if shown.added_later:
        st.caption(f"{summary.plural(shown.added_later, 'coupon')} of these {'was' if shown.added_later == 1 else 'were'} added later.")
    result = portfolio.tally(shown.coupons)
    st.metric("Balance", _plain(shown.balance))
    st.markdown(_balance_sentence(shown))
    columns = st.columns(4)
    with columns[0]:
        st.metric("Profit", _money(shown.profit))
        st.caption(f"{summary.money(round(result.per_100, 1))} per 100 {CURRENCY} bet" if result.per_100 is not None else "nothing settled yet")
    with columns[1]:
        st.metric("Coupons won", summary.percent(result.rate))
        st.caption(f"needed {summary.percent(result.needed)} at your real odds; {result.won} of {result.decided}"
                   if result.decided else "none settled yet")
    with columns[2]:
        st.metric("Biggest drop", _plain(result.drop))
        st.caption("of the profit, from its best point")
    with columns[3]:
        st.metric("Left this week" if not past else "Left that week", _plain(shown.week_left) if shown.capital is not None else "–")
        st.caption(f"of {_plain(shown.week_limit)} ({shown.weekly_share:.0%} of capital), "
                   f"{summary.day_text(shown.week[0])} to {summary.day_text(shown.week[1])}" if shown.capital is not None
                   else "confirm a balance first")
    if result.doubles:
        st.caption(f"Won and needed mix singles with {summary.plural(result.doubles, 'double')}; the table below keeps them apart.")
    if days := portfolio.history(account, day):
        st.subheader("Balance and money paid in")
        _balance_chart(days)
        st.caption("The gap between the two lines is your profit or loss, and any correction. Topping up never looks like winning.")
    if shown.coupons:
        st.subheader("You and the program")
        _group_table(portfolio.compare(shown.coupons, ()))
        st.caption(f"The page compares a group only from {summary.READ_EVERY} settled coupons, then at every further "
                   f"{summary.READ_EVERY}. Refunds are in no rate. People remember winners more easily, so the table also shows the "
                   "profit without the coupons added later.")
    if not past:
        _outdated_box()
        left, right = st.columns(2)
        with left, st.container(border=True, height="stretch"):
            _confirm_box()
        with right, st.container(border=True, height="stretch"):
            _payment_box()
        _money_entries()
    _range_box(shown)


def _balance_sentence(shown: portfolio.Picture) -> str:
    parts = [f"Paid in {_plain(shown.paid_in)}, paid out {_plain(shown.paid_out)}, profit {_money(shown.profit)}"]
    if shown.corrections:
        parts.append(f"corrections {_money(shown.corrections)}")
    text = ", ".join(parts) + "."
    if shown.open_stakes:
        text += f" {_plain(shown.open_stakes)} of it is staked on open coupons."
    if shown.confirmed:
        text += f" Last confirmed on {summary.day_text(coupons.nba_date(shown.confirmed.at))}."
    return text


def _range_box(shown: portfolio.Picture) -> None:
    found = portfolio.season_range(shown)
    with st.container(border=True):
        st.markdown(f"**Where this may end on {summary.day_text(portfolio.season_end())}**")
        if found is None:
            st.caption(f"From {portfolio.MIN_RECENT} coupons in the last {portfolio.RECENT_DAYS} days the page shows a range.")
            return
        st.markdown(f"### {_plain(found.low)} to {_plain(found.high)}")
        st.markdown(f"Nine times out of ten, if you go on as in the last {portfolio.RECENT_DAYS} days, about "
                    f"{summary.plural(found.coupons, 'more coupon')} at your stakes and real odds, and every bet has a 50% chance. The "
                    f"middle of the range is {_plain(found.middle)}. A simulation, not a forecast.")


if portfolio_tab.open:
    with portfolio_tab:
        if not (account.coupons or account.payments or account.confirmations):
            st.info("No capital yet. Enter the money you have at your bookmakers below; nothing is proposed without it.",
                    icon=":material/account_balance_wallet:")
            with st.container(border=True):
                _confirm_box()
        else:
            _portfolio()


# --- My coupons ------------------------------------------------------------------------------------------------


def _result_text(one: Settled) -> str:
    text = one.result.state
    if one.result.by_hand:
        text += ", by hand"
    return text


def _coupon_table(rows: list[Settled]) -> None:
    st.table(pd.DataFrame([{
        "Date": one.coupon.night.isoformat().replace("-", "\u2011"),
        "Coupon": "  \n".join(f"{_whole(leg.game)}, {_whole(leg.pick)}" for leg in one.coupon.legs),
        "Chosen by": coupons.ORIGINS[one.coupon.origin], "Stake": _whole(_plain(one.coupon.stake)),
        "Real odds": f"{one.coupon.odds:.2f}", "Result": _result_text(one),
        "Profit": _coloured(one.profit) if one.done else "–", "Marks": ", ".join(one.coupon.marks),
    } for one in rows]), hide_index=True, border="horizontal", alt="Your coupons, newest first",
        height=TABLE_HEIGHT if len(rows) > TABLE_ROWS else "content")


def _leg_text(leg: Leg, result: coupons.LegResult) -> str:
    points = f", {result.points:g} points" if result.points is not None else ""
    note = f" ({result.note})" if result.note else ""
    return f"{leg.game}, {leg.pick}: {result.state.lower()}{points}{note}"


def _change_coupon(one: Settled) -> None:
    coupon = one.coupon
    with st.container(border=True):
        for leg, result in zip(coupon.legs, one.result.legs, strict=True):
            st.markdown(f"- {_leg_text(leg, result)}")
        estimate = " (estimated)" if coupon.estimated else ""
        st.caption(f"Placed {_when(coupon.placed_at)}{estimate}, entered {_when(coupon.entered_at)}, Poland time. Stake "
                   f"{_plain(coupon.stake)}, pays {_plain(coupon.payout)}.")
        if one.result.by_hand:
            st.caption(f"Set by hand. From the scores it would be: {one.result.automatic.state}.")
        token = f"bets_result_{coupon.key}_{one.manual_revision}"
        st.session_state.setdefault(token, one.result.state if one.result.by_hand else AUTOMATIC)
        chosen = st.segmented_control("Result", RESULTS, key=token, help="Automatic follows the scores. A result by hand wins "
                                      "until you choose Automatic again.") or AUTOMATIC
        amount = None
        if chosen != AUTOMATIC:
            left, right = st.columns(2)
            last = min(today, max(date.fromisoformat(leg.game_date) for leg in coupon.legs))
            with left:
                on = st.date_input("NBA date of the result", value=one.result.on or last, max_value=today, key=f"{token}_on",
                                   format="YYYY-MM-DD") or last
            if chosen == coupons.OTHER:
                with right:
                    amount = st.number_input(f"The bookmaker paid, {CURRENCY}", value=None, min_value=0.0, step=0.01, format="%.2f",
                                             key=f"{token}_paid", help="Everything that came back, stake included. 0 for nothing.")
        body, errors = {"withdrawn": True}, []
        if chosen != AUTOMATIC:
            try:
                body = coupons.result_body(coupon, chosen, on, now, amount)
            except CouponError as error:
                body, errors = None, error.errors
        changed = body is not None and (chosen != AUTOMATIC or one.result.by_hand)
        to_save, seen = _changes_box([Change(bets_store.RESULT, coupon.key, body, one.manual_revision)], token) if changed else ([], None)
        with st.container(horizontal=True):
            if st.button("Save the result", type="primary", disabled=bool(blocked) or not (changed or errors), help=blocked or None):
                if errors:
                    ui.errors_box("The result is not saved yet", errors)
                else:
                    _save(to_save, "The result follows the scores again." if chosen == AUTOMATIC else "Result saved by hand.", seen=seen)
            st.button("Correct the coupon", on_click=_fill, args=(coupon,), icon=":material/edit:", disabled=bool(blocked),
                      help=blocked or None)
        if st.checkbox("I want to remove this coupon: it was never placed", key=f"{token}_remove", disabled=bool(blocked)):
            to_save, seen = _changes_box([Change(bets_store.COUPON, coupon.key, {"removed": True}, coupon.revision)], f"{token}_gone")
            if st.button("Remove the coupon"):
                _save(to_save, "Coupon removed. It stays in the file as removed.", seen=seen)


if coupons_tab.open:
    with coupons_tab:
        mine = sorted(account.coupons, key=lambda one: (one.coupon.night, one.coupon.placed_at, one.coupon.key), reverse=True)
        if not mine:
            st.info("No coupons yet. Add the first one you really placed on the tab Add a coupon.", icon=":material/receipt_long:")
        else:
            ask = [one for one in mine if one.result.state in (ASK, POSTPONED) or (one.result.state == OPEN and one.result.note)]
            if ask:
                st.warning("\n".join(f"- {summary.day_text(one.coupon.night)}, {one.coupon.text}: {one.result.note}" for one in ask),
                           title=f"{summary.plural(len(ask), 'coupon')} waiting for you", icon=":material/pending_actions:")
            st.subheader(f"{summary.plural(len(mine), 'coupon')}, newest first")
            _coupon_table(mine)
            st.caption("Results come from the final and first-quarter scores the program already has. Change one by hand when the "
                       "bookmaker settled it differently, for example after a postponed game.")
            names = {one.coupon.key: f"{summary.day_text(one.coupon.night)}: {one.coupon.text}, {_plain(one.coupon.stake)}" for one in mine}
            chosen = st.selectbox("Look at a coupon or change it", list(names), index=None, format_func=names.get, key="bets_chosen",
                                  placeholder="Choose a coupon", **KEEP)
            if found := next((one for one in mine if one.coupon.key == chosen), None):
                _change_coupon(found)
