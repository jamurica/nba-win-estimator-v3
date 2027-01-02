"""My bets: what is worth betting tonight, the coupons I really placed, what they earned and my balance.

The page only draws and saves what I type. Every number and every rule is in the modules coupons, portfolio, real_chance
and proposal of nba_win_estimator.app; what I save goes to data/bets/bets.sqlite3 and nowhere else.
"""

from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from math import ceil, floor
from uuid import uuid4

import altair as alt
import pandas as pd
import streamlit as st

from nba_win_estimator import (
    app_inputs,
    arbitrage,
    bets_store,
    line_value,
    market_store,
    market_values,
    odds_step,
    pregame,
)
from nba_win_estimator.app import (
    accounts,
    coupons,
    demo_bets,
    market_rows,
    notes,
    pinnacle,
    portfolio,
    promo_rows,
    promotion_tab,
    proposal,
    real_chance,
    runs,
    summary,
    tonight_picks,
    ui,
)
from nba_win_estimator.app.coupons import (
    ASK,
    LINES,
    OPEN,
    PAIR,
    PLAYER,
    PLAYER_NAME,
    PLAYERS,
    POSTPONED,
    PROMO,
    TEST,
    WINNER_NAME,
    WINNER_SIDES,
    Coupon,
    CouponError,
    Leg,
    Settled,
)
from nba_win_estimator.app.matchups_rows import LABELS
from nba_win_estimator.app.summary import CURRENCY, LOST, REFUNDED, WON
from nba_win_estimator.bets_store import BetsError, Change
from nba_win_estimator.closing_lines import MIN_DATES, READ_BLOCKS
from nba_win_estimator.current_data import utc_datetime
from nba_win_estimator.market_values import WINNER
from nba_win_estimator.promotions import BOOST, CASH, FREEBET, NO_TAX, REFUND
from nba_win_estimator.v40_daily_view import WARSAW

TONIGHT, ADD, PORTFOLIO, COUPONS, PAIRS, PROMOTIONS = "Tonight", "Add a coupon", "Portfolio", "My coupons", "Arbitrage", "Promotions"
OPEN_TAB, KEPT_TAB, FORM, NOTICE = "bets_tab", "bets_open_tab", "bets_form", "bets_notice"
KEEP = {"persist_state": "session"}  # A half-typed coupon survives a look at another tab or page.
DARK = st.context.theme.type == "dark"
INK = "#e8e6e1" if DARK else "#2b2a27"
GRID = "#8b8881"
PAID = "#e0834a" if DARK else "#b0591f"
CHART_HEIGHT = 280
CHOICES = "summary_choices"  # What the page Summary keeps of its own choices.
CARDS = 3  # Proposed coupons side by side.
TABLE_ROWS, TABLE_HEIGHT = 8, 560
SINGLE, DOUBLE = "Single", "Double"
SIDES = {"OVER": "Over", "UNDER": "Under"}
AUTOMATIC = "Automatic"
CHOSEN_BY = {TEST: WINNER_NAME, PLAYERS: "Player bet", PAIR: "Arbitrage pair", PROMO: "Promotion"}  # Else who chose it.
RESULTS = (AUTOMATIC, WON, LOST, REFUNDED, coupons.OTHER)
TAX_TEXT = "Copy the amount from the coupon, stake included. Tax is then already counted, whichever bookmaker you use."
UNSEEN = "This changes a balance that you confirmed, in a way you have not seen yet. Look at the change on the page, then save again."


def _money(value: int) -> str:
    """A profit or loss in grosz, with its sign."""
    return summary.money(value / 100)


def _plain(value: int) -> str:
    return f"{summary.MINUS if value < 0 else ''}{summary.plain(value / 100)}"


def _whole_pln(value: int) -> str:
    """Rounded down to whole PLN, as stakes are."""
    return _plain(value // 100 * 100)


def _coloured(value: int) -> str:
    text = _money(value)
    return f":{'blue' if value > 0 else 'orange'}[{text}]" if value else text


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def _whole(text: str) -> str:
    return text.replace(" ", summary.SPACE)


def _when(moment: datetime) -> str:
    local = moment.astimezone(WARSAW)
    return f"{summary.day_text(local.date())}, {local:%H:%M}"


def _exported(key: str) -> list[dict]:
    table = ui.table(key)
    return table.rows if ui.available(table, quiet=True) else []


def _save(changes: Sequence[Change], notice: str, *, seen: int | None = None, unseen: bool = False, form_done: bool = False, forget: str = "") -> None:
    """Save all of it or nothing, and say which. ``unseen``: it would change a confirmed balance in a new way.
    ``forget`` names what a saved form no longer needs."""
    if unseen:
        st.error(UNSEEN, title="Nothing was saved")
        return
    try:
        bets_store.save(path, changes, now=ui.now(), seen=seen)
    except BetsError as error:
        st.error(str(error), title="Nothing was saved")
        return
    if notice:
        st.session_state[NOTICE] = notice
    if form_done:
        _new_form()
    if forget:
        st.session_state.pop(forget, None)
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
    _new_form()["coupon"] = coupon.key
    _set_legs(coupon.legs, coupon.stake or coupon.promo["amount"], coupon.payout)
    if coupon.promo:
        _set_promo({**coupon.promo, "refund": None} if coupon.promo.get("refund") == coupon.stake else coupon.promo)


def _set_promo(promo: Mapping) -> None:
    """Mark the open form as a promotion of this kind."""
    st.session_state[_key("promo")] = True
    st.session_state[_key("promo_kind")] = promo["kind"]
    if promo["kind"] == REFUND:
        if promo["refund"] is not None:  # Empty: the whole stake, also after the stake is corrected.
            st.session_state[_key("refund")] = promo["refund"] / 100
        st.session_state[_key("refund_as")] = promo["refund_as"]


def _set_legs(legs: Sequence[Leg], stake: int | None = None, payout: int | None = None) -> None:
    st.session_state[_key("shape")] = DOUBLE if len(legs) > 1 else SINGLE
    for number, leg in enumerate(legs, 1):
        st.session_state[_key(f"date_{number}")] = date.fromisoformat(leg.game_date)
        st.session_state[_key(f"game_{number}")] = leg.fixture_id
        st.session_state[_key(f"market_{number}")] = leg.market
        st.session_state[_line_key(number, leg.fixture_id, leg.market) + "_side"] = leg.side
        if leg.market == PLAYER:
            st.session_state[_line_key(number, leg.fixture_id, leg.market) + "_player"] = leg.player["athlete_id"]
            st.session_state[_line_key(number, leg.fixture_id, leg.market) + "_statistic"] = leg.player["statistic"]
        if leg.market != WINNER:
            st.session_state[_line_key(number, leg.fixture_id, leg.market) + "_line"] = leg.line
    if stake is not None and payout is not None:
        st.session_state[_key("stake")] = stake / 100
        st.session_state[_key("payout")] = payout / 100
    st.session_state[OPEN_TAB] = ADD


# --- What a new entry changes in the past ----------------------------------------------------------------------


def _unseen(name: str, shown: tuple) -> bool:
    """Whether the page did not show exactly this the last time it was drawn, for example because another tab has saved
    something since. Then a click on Save was not about it."""
    before = st.session_state.get(f"bets_drawn_{name}", ())
    st.session_state[f"bets_drawn_{name}"] = shown
    return bool(shown) and shown != before


def _changes_box(changes: list[Change], name: str) -> tuple[list[Change], dict]:
    """Show which confirmed balances the entry touches, and add their new differences to what will be saved.

    The second part of the answer goes to ``_save`` as it is.
    """
    preview = portfolio.preview(entries, changes, scores, now)
    treatments = {}
    if touched := [(old, new) for old, new in preview.changes if new.outdated]:
        with st.container(border=True):
            st.markdown("**This is from before a balance you confirmed.** The money you saw then stays true, so only the "
                        "difference saved with it changes:")
            for old, new in touched:
                also = ", also because a result has changed since" if old.outdated else ""
                st.markdown(f"- {summary.day_text(coupons.nba_date(new.at))}: the difference was {_money(old.saved_difference)} and "
                            f"becomes **{_money(new.difference)}** ({_treatment_text(new.difference, new.treatment)}{also})")
                if new.difference and (old.outdated or not old.saved_difference):
                    treatments[new.key] = _treatment(f"{name}_{new.key}", new.difference, new.treatment)
            st.caption(f"Your balance now: {_plain(preview.balance_before)} before, {_plain(preview.balance_after)} after.")
    extra = portfolio.confirmation_changes(preview.after, treatments, [new.key for _, new in touched])
    unseen = _unseen(name, tuple((new.key, old.saved_difference, new.difference) for old, new in touched))
    return [*changes, *extra], {"seen": account.seen if extra else None, "unseen": unseen}


def _treatment_text(difference: int, treatment: str) -> str:
    if not difference:
        return "nothing left to explain"
    if treatment == portfolio.CORRECTION:
        return "a correction"
    return "money paid in" if difference > 0 else "money paid out"


def _treatment(key: str, difference: int, saved: str = portfolio.PAYMENT) -> str:
    names = {portfolio.PAYMENT: "Money I paid in" if difference > 0 else "Money I paid out",
             portfolio.CORRECTION: "A correction, I cannot explain it"}
    return st.radio(f"What is the difference of {_money(difference)}?", list(names), index=list(names).index(saved), format_func=names.get,
                    key=f"bets_treatment_{key}", horizontal=True, disabled=bool(blocked))


# --- Page ------------------------------------------------------------------------------------------------------

current = ui.page_header("My bets", "What is worth betting tonight, what you really bet, and what it gave you.")
path = bets_store.bets_path(current.data_dir)
try:
    entries = bets_store.read(path, read_only=current.demo)
except BetsError as error:
    st.error(str(error), title="Your bets cannot be read")
    st.stop()
blocked = notes.DEMO_INPUTS_TEXT if current.demo else ""
now = ui.now()
today = summary.nba_today(now)
_rows = _exported
if current.demo:
    example = st.segmented_control("Example", list(demo_bets.EXAMPLES), format_func=demo_bets.EXAMPLES.get, default=demo_bets.NO_EDGE,
                                   key="bets_example", help="Only on the Demo: see how the page answers with and without an edge.",
                                   **KEEP) or demo_bets.NO_EDGE
    _rows = demo_bets.reader(_exported, example)
scores = coupons.read_scores(_rows, coupons.player_results(current.data_dir, entries))
book = summary.read_book(_rows)
clv_rows = _rows("clv_lines")
account = portfolio.read_account(entries, scores)
wallet = portfolio.picture(account, today, now=now)
values = line_value.load()
default_odds = app_inputs.default_odds(current.data_dir)
typed_entries, unreadable = ui.market_entries(current)
if unreadable:
    st.warning(f"Your own odds cannot be read, so the default odds count. {unreadable}", icon=":material/warning:")
my_odds, usual_lines = market_rows.odds_for_lines(book.lines, typed_entries)
offers, my_books = ui.offers(current), pregame.chosen(typed_entries)


def _evening(choices: proposal.Choices | None = None) -> proposal.Evening:
    """The proposal for tonight, with the odds I typed and the day from which closing lines count."""
    start = odds_step.NEVER if unreadable else odds_step.start_date(typed_entries)
    return proposal.evening(book, clv_rows, entries, scores, now, values, choices=choices, start=start, my_odds=my_odds, usual=usual_lines,
                            offers=offers, typed=typed_entries)


if notice := st.session_state.pop(NOTICE, None):
    st.success(notice, icon=":material/check_circle:")
if OPEN_TAB not in st.session_state:  # Streamlit forgets the open tab on a visit to another page.
    st.session_state[OPEN_TAB] = st.session_state.get(KEPT_TAB, TONIGHT)
tonight_tab, add_tab, portfolio_tab, coupons_tab, pairs_tab, promotions_tab = st.tabs(
    [TONIGHT, ADD, PORTFOLIO, COUPONS, PAIRS, PROMOTIONS], key=OPEN_TAB, on_change="rerun")
st.session_state[KEPT_TAB] = st.session_state[OPEN_TAB]


# --- Tonight ---------------------------------------------------------------------------------------------------


def _setting_revision(name: str) -> int:
    """How often a setting was saved. A widget named after it starts anew with the stored value after every change, also
    one from another tab. Named after the value, it would find its old self again when I switch back."""
    entry = bets_store.latest(entries, bets_store.SETTING).get(name)
    return entry.revision if entry else 0


def _choices_box() -> tuple[proposal.Choices, st.delta_generator.DeltaGenerator]:
    """My choices, and the place under them for the tax of every line, which the page knows only after them."""
    stored = proposal.read_choices(entries, today)
    with st.container(border=True):
        left, middle, right = st.columns(3, gap="medium")
        with left:
            tax = st.segmented_control("Tax of a line without a known bookmaker", list(proposal.TAXES), format_func=proposal.TAXES.get, default=stored.tax,
                                       key=f"bets_tax_{_setting_revision(proposal.TAX)}", **KEEP) or stored.tax
            real = default_odds["full"] * proposal.KEEPS[tax]
            st.caption(f"10 {CURRENCY} at {default_odds['full']:.2f} pays {10 * real:.2f} {CURRENCY}, so the real odds are {real:.2f}.")
        with middle:
            mode = st.segmented_control("Choice for this evening", list(proposal.MODES), format_func=proposal.MODES.get,
                                        default=stored.mode, key=f"bets_mode_{today}_{_setting_revision(proposal.MODE)}",
                                        **KEEP) or stored.mode
            st.caption("At most one bet from each game." if mode == proposal.PER_GAME
                       else "Only the first bet of the order, and no double. Tomorrow it is Best per game again.")
        with right:
            fun = st.toggle("Fun plan", value=stored.fun, key=f"bets_fun_{_setting_revision(proposal.FUN_PLAN)}", **KEEP)
            st.caption("One small coupon when nothing has an edge: 1% of capital, at most one a night and three a week. It costs "
                       "money on average, and the page shows how much.")
        taxes = st.container()
    chosen = proposal.Choices(tax, mode, fun)
    if chosen != stored and not blocked:
        changes = [proposal.choice_change(entries, name, value, today) for name, value, before in (
            (proposal.TAX, tax, stored.tax), (proposal.MODE, mode, stored.mode), (proposal.FUN_PLAN, fun, stored.fun)) if value != before]
        _save([change for change in changes if change], "")
    return chosen, taxes


def _taxes_text(shown: proposal.Evening) -> None:
    """Which tax counts for which line of tonight, and the one question to Settings."""
    counts: dict[str, int] = {}
    for one in shown.compared.values():
        counts[one.book] = counts.get(one.book, 0) + 1
    if counts:
        st.caption("Each line takes the tax that Settings gives its bookmaker. Tonight: " + "; ".join(
            f"{summary.plural(count, 'line')}, {shown.tax_text(name)}{'' if name else ' as chosen here'}" for name, count in sorted(counts.items(), key=lambda one: (not one[0], one[0])))
            + "." + ("" if "" in counts else " So the choice of the tax above changes nothing tonight."))
    if shown.unsaid:
        names = " and ".join(shown.unsaid)
        st.info(f"Does {names} take 12% tax from your stake? Say it once in Settings, under \"Lines before the games\". Until then the page "
                "counts 12%.", icon=":material/help:")


def _look_text(name: str) -> str:
    return f"Without tax this would pay. Worth a look at {name}: type its line and odds on Inputs."


def _keep(shown: proposal.Evening) -> None:
    """Store what is shown, so that later the page knows what it said. Not while the exports are being written."""
    if blocked or runs.busy_reason(current.data_dir):
        return
    try:
        bets_store.save(path, proposal.store_changes(shown, entries), now=now)
    except bets_store.Changed:
        pass  # Another tab has just stored it.
    except BetsError as error:
        st.warning(f"This proposal could not be stored, so a coupon would count as your own choice. {error}")


def _fill_bet(body: dict, fun: bool) -> None:
    """Open the form with a proposed coupon: its games, markets, sides and lines. The stake and the payout stay empty,
    because the odds change until the bet is placed: they are copied from the bookmaker."""
    _new_form()["proposed"] = {"stake": body["stake"], "lowest_odds": None if fun else body["lowest_odds"]}
    _set_legs([coupons.leg_of(leg) for leg in body["legs"]])


def _fill_pick(line: summary.Line) -> None:
    """Open the form with one of tonight's picks; the stake and the payout stay empty."""
    _new_form()
    _set_legs([Leg(line.fixture_id, line.game_date, line.away, line.home, line.market, line.side, line.line, line.tipoff)])


def _to_portfolio() -> None:
    st.session_state[OPEN_TAB] = PORTFOLIO


def _old(seen: datetime | None) -> str:
    """The warning about prices that are older than ten minutes; empty for fresh ones."""
    if seen is None or now - seen <= pregame.OLD:
        return ""
    minutes = int((now - seen).total_seconds() // 60)
    age = f"{minutes} minutes" if minutes < 120 else f"{minutes // 60} hours"
    return f"These prices are from {seen.astimezone(WARSAW):%H:%M}, {age} ago. Fetch the lines again on Inputs, or look at your bookmaker for a typed one, before you bet."


def _better_text(line: summary.Line, side: str, shown: proposal.Evening) -> str:
    """Where my other account pays more for the same bet; empty when it does not."""
    one = shown.compared.get(line.key)
    if one is None or one.verdict in (pinnacle.GONE, pinnacle.CHANGED):
        return ""
    found = accounts.better(one, side, one.odds(side) or line.odds, offers, my_books, values[real_chance.GROUP[line.market]],
                            unknown_taxed=shown.choices.tax == proposal.TAX_12)
    if found is None:
        return ""
    tax = ", tax taken off" if found.taxed else ""
    return (f"**{found.book}** has {SIDES[side].lower()} {found.line:.1f} at {found.odds:.2f}: worth {100 * found.more:.1f} per 100 more than "
            f"your line{tax}.")


def _cost_text(chance: float, stake: int, payout: int, legs: Sequence[Leg], *, shown: float, fun: bool = False) -> str:
    """What the bet costs on average, beside its stake. ``chance`` is that of proposal.cost_chance. Where it is above the
    ``shown`` one, the sentence says so."""
    average = portfolio.average(chance, stake, payout, _push(legs))
    amount = _plain(abs(round(average)))
    if round(average) == 0:
        text = "On average this bet costs you nothing and brings you nothing."
    elif average < 0:
        text = f"On average this bet costs you about **{amount}**{f', at a {summary.percent(chance)} chance' if fun else ''}."
    else:
        text = f"On average this bet brings you about **{amount}**."
    if chance > shown + 0.005 and not fun:
        text += f" Your odds are below the usual ones, so this counts with a chance of {summary.percent(chance)}; the real chance stays the careful one."
    return text + (" On a whole line a push brings the stake back, and that is counted." if _push(legs) else "")


def _push(legs: Sequence[Leg]) -> float:
    return portfolio.push_chance(legs, {market: values[group].d for market, group in real_chance.GROUP.items()})


def _bet_card(bet: proposal.Bet, number: int, shown: proposal.Evening) -> None:
    with st.container(border=True, height="stretch"):
        kind = "Double" if len(bet.picks) > 1 else "Single"
        st.markdown(f"**{kind}{', for fun' if bet.fun else ''}** · stake")
        st.markdown(f"### {_plain(bet.stake)}")
        legs = [pick.leg(coupons.OWN) for pick in bet.picks]
        st.markdown(_cost_text(proposal.bet_cost_chance(bet, shown), bet.stake, bet.payout, legs, shown=bet.chance, fun=bet.fun))
        for pick in bet.picks:
            st.markdown(f"**{_whole(pick.text)}**  \n{_whole(pick.line.game)}, grade {pick.line.grade}")
            if pick.players:
                st.caption(f":material/person_alert: {pick.players}.")
            if text := "" if pick.chance.book else _better_text(pick.line, pick.line.side, shown):
                st.caption(f":material/compare_arrows: {text}")
        st.caption(f":material/storefront: {_capital(shown.tax_text(bet.book))}.")
        if name := "" if bet.fun else next(filter(None, map(shown.untaxed_at, bet.picks)), ""):
            st.caption(f":material/lightbulb: {_look_text(name)}")
        if text := _old(proposal.seen_at(shown, bet.picks)):
            st.warning(text, icon=":material/schedule:")
        lowest = "" if bet.fun else f"  \nSkip it below real odds of **{bet.lowest_odds:.2f}**"
        st.markdown(f"Pays if it wins: **{_plain(bet.payout)}**{lowest}")
        st.button("I placed this coupon", key=f"bets_place_{number}", on_click=_fill_bet, args=(bet.body, bet.fun), width="stretch",
                  type="secondary" if bet.fun else "primary", icon=":material/receipt_long:")


def _cards(bets: Sequence[proposal.Bet], shown: proposal.Evening) -> None:
    for start in range(0, len(bets), CARDS):
        for number, column in enumerate(st.columns(CARDS), start):
            if number < len(bets):
                with column:
                    _bet_card(bets[number], number, shown)


def _tonights_picks(shown: proposal.Evening, chosen: list[tonight_picks.Row]) -> None:
    """The A and B picks of the choice on the page, each with the button that opens the form."""
    st.markdown("## Tonight's picks")
    if not chosen:
        st.markdown("None of tonight's lines has grade A or B.")
        return
    for place, row in enumerate(chosen):
        line = row.line
        typed = row.pick.line.odds if row.pick and not row.pick.chance.book and row.pick.line.odds != line.odds else my_odds.get(line.key)
        with st.container(border=True):
            left, middle, right = st.columns([5, 4, 3], vertical_alignment="center")
            with left:
                st.markdown(f"**{_whole(line.market_pick)}**, grade **{line.grade}**  \n{_whole(line.game)}, "
                            f"{line.tipoff.astimezone(WARSAW):%H:%M}")
            with middle:
                st.markdown(f"My line {_whole(f'**{line.line:.1f}** at {typed or line.odds:.2f}')}{'' if typed else ' (default odds)'}  \n"
                            + (f"{_capital(shown.tax_text(shown.compared[line.key].book))}  \n" if line.key in shown.compared else "") +
                            f"Our number {'–' if row.number is None else f'**{row.number:.1f}**'}")
            with right:
                st.button("I bet this", key=f"bets_pick_{place}", on_click=_fill_pick, args=(line,), width="stretch",
                          icon=":material/receipt_long:", disabled=bool(row.closed), help=row.closed or None)
            if row.players:
                st.caption(f":material/person_alert: {row.players}.")
            if text := "" if row.closed else _better_text(line, line.side, shown):
                st.caption(f":material/compare_arrows: {text}")
            if name := shown.untaxed_at(row.pick) if row.pick and not row.closed else "":
                st.caption(f":material/lightbulb: {_look_text(name)}")
            if row.pick and row.pick.decision in (proposal.NOT_NOW["gone"], proposal.NOT_NOW["changed"]):
                st.caption(f":material/sync_problem: {row.pick.decision}.")
            if row.closed or (row.pick and row.pick.decision == proposal.HAVE):
                st.caption(f"{row.closed or proposal.HAVE}.")
    ui.q1_grades_note(any(row.line.market != "full" for row in chosen))


# --- Beside Pinnacle -------------------------------------------------------------------------------------------


def _gap_sizes(shown: proposal.Evening) -> str:
    """How large a gap has to be, at even odds of 1.85: when the learned share of it is real, and with the caution. Once for
    every tax that one of tonight's lines has."""
    odds, names = 1.85, {"full": "the total", "q1_total": "the Q1 total", "q1_home": "one team's Q1 line"}

    def sizes(tax: str, part: float) -> str:
        found = {name: pinnacle.needed_gap(odds * proposal.KEEPS[tax], part * shown.pinnacle_shares[real_chance.family(market)].t,
                                           values[real_chance.GROUP[market]]) for market, name in names.items()}
        return ", ".join(f"{'no gap is large enough' if size is None else f'{_need(size)} points'} for {name}" for name, size in found.items())

    shares = {share.t for share in shown.pinnacle_shares.values()}
    part = "half" if shares == {real_chance.T_START} else "the learned share"
    taxes = [tax for tax in proposal.TAXES if tax in {shown.tax_of(one.book) for one in shown.compared.values()}]
    name = {proposal.NO_TAX: "without tax" if len(taxes) > 1 else "", proposal.TAX_12: "after 12% tax"}
    return "How large must a gap be? " + " ".join(
        f"At even odds of {odds:.2f} {name[tax]}".rstrip() + f", if {part} of it is real: {sizes(tax, 1)}. The page asks for more, because the "
        f"largest gaps are often errors: {sizes(tax, pinnacle.CAUTION)}." for tax in taxes)


def _pinnacle_box(shown: proposal.Evening) -> None:
    """My lines of tonight beside Pinnacle's, large gaps first."""
    open_now = {key: one for key, one in shown.compared.items() if one.line.tipoff > now and not one.line.off}
    if not any(one.other is not None or one.verdict in (pinnacle.GONE, pinnacle.CHANGED) for one in open_now.values()):
        return
    st.markdown("## Your lines beside Pinnacle's")
    rows = [row for row in proposal.beside(shown, values) if row.compared.key in open_now]
    ready = [row for row in rows if row.pays and row.compared.verdict == pinnacle.USED]
    if not ready:
        st.markdown("No line of yours is far enough from Pinnacle tonight. That is the normal case.")
    if text := _old(min((moment for row in rows for moment in row.compared.times), default=None)):
        st.warning(text, icon=":material/schedule:")
    if rows:
        _pinnacle_table(rows[:TABLE_ROWS], shown)
        if len(rows) > TABLE_ROWS:
            with st.expander(f"{len(rows) - TABLE_ROWS} more with smaller gaps", key="bets_pinnacle_more"):
                _pinnacle_table(rows[TABLE_ROWS:], shown)
    for row in rows:
        if row.compared.verdict == pinnacle.CHECK:
            _pinnacle_check(row.compared)
    _not_compared(open_now.values())
    st.caption(f"{_gap_sizes(shown)} A side without grade A or B gets no stake here.")


def _pinnacle_table(rows: Sequence[pinnacle.Row], shown: proposal.Evening) -> None:
    graded = {(*pick.line.key, pick.line.side) for pick in shown.picks}

    def says(row: pinnacle.Row) -> str:
        one = row.compared
        if not one.side:
            return "No gap"
        name = f"{'**' if row.pays else ''}{SIDES[one.side]}, {abs(one.gap):.1f} points{'**' if row.pays else ''}"
        if one.verdict == pinnacle.CHECK:
            return f"{name}  \nLarge: check both first"
        if one.verdict == pinnacle.BARE:
            return f"{name}  \nType your odds first"
        extra = "" if not row.pays else f"  \nfrom odds of {real_chance.lowest_odds(row.chance):.2f}" + (
            "" if (*one.key, one.side) in graded else ", but no grade A or B")
        if untaxed := shown.untaxed_at(row):
            extra = f"  \nWithout tax it would pay: look at {untaxed}" + ("" if (*one.key, one.side) in graded else ", but no grade A or B")
        return f"{name}  \n{summary.percent(row.chance)}, needs {summary.percent(row.needed)}{extra}"

    def odds(first: float | None, second: float | None, missing: str) -> str:
        return missing if not first and not second else " / ".join(f"{one:.2f}" if one else "–" for one in (first, second))

    st.table(pd.DataFrame([{
        "Line": f"**{_whole(row.compared.line.game)}**  \n{real_chance.market_name(row.compared.line.market)}",
        "Yours": f"{row.compared.line.line:.1f}  \n{odds(row.compared.first, row.compared.second, 'odds not typed')}  \n"
                 f"{_capital(shown.tax_text(row.compared.book))}",
        "Pinnacle": f"{row.compared.other:.1f}  \n{odds(row.compared.other_first, row.compared.other_second, 'typed by you')}",
        "Pinnacle favours": says(row),
    } for row in rows]), hide_index=True, border="horizontal", alt="My lines of tonight beside Pinnacle's, large gaps first")
    assumed = [f"{row.compared.line.game}, {real_chance.market_name(row.compared.line.market)}: {row.compared.assumed}" for row in rows
               if row.compared.assumed]
    if assumed:
        st.caption(f"Assumed. {'; '.join(assumed)}." if len(assumed) < 4 else
                   f"For {len(assumed)} lines one or both of your odds are missing: equal sides are assumed to pay your default odds.")


def _pinnacle_check(one: pinnacle.Compared) -> None:
    """The button for a large gap: I have looked at both lines again."""
    line = one.line
    text = f"I checked both, {line.game} {real_chance.market_name(line.market)}: {line.line:.1f} and {one.other:.1f}"
    if not st.button(text, key=f"bets_pinnacle_check_{'|'.join(line.key)}", disabled=bool(blocked), icon=":material/rule:",
                     help=blocked or "A gap this large is often an old or a wrong price. Look at both bookmakers first."):
        return
    if one.other_first is None:  # Pinnacle's line was typed here.
        _save([_second_change(line, _typed_name(line), one.other, checked=True), real_chance.check_change(entries, line, ui.now())], "")
        return
    game = {"fixture_id": line.fixture_id, "game_date": line.game_date, "away_team_id": line.away, "home_team_id": line.home}
    try:
        market_store.save(market_store.store_path(current.data_dir),
                          [pregame.check_change(typed_entries, game, line.market, line.line, one.other)], now=ui.now())
    except (ValueError, OSError) as error:
        st.error(str(error), title="Nothing was saved")
        return
    st.rerun()


def _typed_name(line: summary.Line) -> str:
    """The name under which I typed Pinnacle's newest line."""
    return max((one for one in real_chance.read_seconds(entries, now) if (one.fixture_id, one.game_date, one.market) == line.key
                and pinnacle.is_pinnacle(one.book)), key=lambda one: one.typed_at).book


def _not_compared(found: Sequence[pinnacle.Compared]) -> None:
    """Why lines are missing in the table, and one button for typed lines that still stand."""
    found = list(found)
    why = {pinnacle.APART: "typed or fetched more than 10 minutes from Pinnacle's", pinnacle.GONE: "no longer shown by your bookmaker",
           pinnacle.CHANGED: "saved on Inputs but not imported yet", pinnacle.FAR: "too far from every line of Pinnacle, which counts only against your side",
           pinnacle.MISSING: "without a line of Pinnacle"}
    counts = [f"{sum(one.verdict == name for one in found)} {text}" for name, text in why.items() if any(one.verdict == name for one in found)]
    if counts:
        st.caption(f"Not compared: {'; '.join(counts)}.")
    old = [one for one in found if one.verdict == pinnacle.APART and not one.fetched and one.other_at and now - one.other_at <= real_chance.TOGETHER]
    still = [one.line for one in old]
    if old:
        st.markdown("Do these lines that you typed still stand, with the same odds? If not, type the new ones on Inputs.  \n" + "; ".join(
            f"{one.line.game} {real_chance.market_name(one.line.market)} **{one.line.line:.1f}**"
            + (f" at {one.first or 0:.2f} / {one.second or 0:.2f}".replace("0.00", "–") if one.first or one.second else ", odds not typed")
            for one in old))
    if still and st.button(f"My {summary.plural(len(still), 'typed line')} still {'stands' if len(still) == 1 else 'stand'}",
                           key="bets_pinnacle_still", disabled=bool(blocked), icon=":material/visibility:",
                           help=blocked or "Look at your bookmaker first. It stores the present time for these lines and their odds."):
        _save([real_chance.check_change(entries, line, ui.now()) for line in still], "")


def _pinnacle_learned(shown: proposal.Evening) -> None:
    st.markdown("#### Pinnacle")
    st.caption("How much of a gap to Pinnacle is taken for real: " + "; ".join(
        f"{real_chance.FAMILIES[share.family].lower()} {share.t:.2f} ({summary.plural(share.pairs, 'pair')}, next read at {share.next_at})"
        for share in shown.pinnacle_shares.values()) + ". Your closing line is Pinnacle's own, so these pairs show only whether Pinnacle moves "
        "towards your bookmaker, not that Pinnacle is right. They can only lower the share.")
    if rows := pinnacle.record(shown.past):
        st.table(pd.DataFrame([{"Lines with a gap": row.name, "Lines": str(row.games), "The favoured side won": f"{row.won} of {row.won + row.lost}",
                                "Share": "–" if row.share is None else summary.percent(row.share)} for row in rows]),
                 hide_index=True, border="horizontal", alt="How the sides that a gap to Pinnacle favoured ended")
        st.caption("Description only. No rule reads it.")


def _same_picks(shown: proposal.Evening, chosen: list[tonight_picks.Row]) -> None:
    """Whether Summary names the same picks, and why a proposed coupon may hold another one."""
    choices = st.session_state.get(CHOICES)
    view = summary.View(choices["strategy"], choices["stakes"], choices["team"], choices["product"]) if choices else summary.View()
    st.caption(tonight_picks.difference_text(shown.choices.mode, view))
    listed = {(row.line.key, row.line.side) for row in chosen}
    if any((pick.line.key, pick.line.side) not in listed for bet in shown.bets for pick in bet.picks):
        st.caption("The proposed coupon holds another pick than this list: it goes by the real chance first, and the list by the grade "
                   "and the cautious EV.")


def _picks_table(shown: proposal.Evening) -> None:
    st.caption("Tonight's A and B picks. The real chance comes from how your earlier lines moved before tipoff and from a second "
               "bookmaker, not from the model's own EV.")
    if shown.equal:
        st.markdown("Every pick starts at 50% until closing lines or a second bookmaker show more.")
    st.table(pd.DataFrame([{
        "Pick": f"{_whole(pick.line.game)}  \n**{_whole(pick.line.market_pick)}**", "Grade": f"**{pick.line.grade}**",
        **({} if shown.equal else {"Real chance": f"**{summary.percent(pick.chance.p)}**"}),
        "Odds": f"{pick.line.odds:.2f}{_odds_note(pick, shown)}  \n{_capital(shown.tax_text(pick.book))}",
        "Needed": summary.percent(pick.needed),
        "Second line": proposal.second_text(pick) or "–",
        "Decision": pick.decision + (f"  \n{pick.players}." if pick.players else ""),
    } for pick in shown.picks]), hide_index=True, border="horizontal", alt="Tonight's A and B picks with their chance and decision")


def _odds_note(pick: proposal.Pick, shown: proposal.Evening) -> str:
    """Whether the odds of a pick are mine, the default ones, or those that follow from the other side's."""
    one = shown.compared.get(pick.line.key)
    if not pick.chance.book and (pick.line.key in my_odds or one is not None and one.odds(pick.line.side)):
        return ""
    return " (from the other side)" if not pick.chance.book and one is not None and one.verdict in pinnacle.COUNTS and (
        one.first or one.second) else " (default)"


def _second_box(shown: proposal.Evening) -> None:
    """Another bookmaker's line for tonight's picks, saved as soon as it is typed."""
    picks = [pick for pick in shown.picks if proposal.can_type(pick)]
    if not picks:
        return
    st.markdown("#### A second bookmaker (optional)")
    st.caption("Check another bookmaker only for these picks, and only if you want to. The page names the better line. An empty "
               "field changes nothing. A gap counts only when both lines were typed at most 10 minutes apart.")
    known = bets_store.setting(entries, proposal.BOOKMAKER, "")
    name = st.text_input("Name of the other bookmaker", value=known, max_chars=40, width=320,
                         key=f"bets_book_{_setting_revision(proposal.BOOKMAKER)}",
                         placeholder="For example Betbook", disabled=bool(blocked), help=blocked or None).strip()
    if name != known and name and not blocked:
        _save([bets_store.setting_change(entries, proposal.BOOKMAKER, name)], "")
    seconds, saved = {one.key: one for one in real_chance.read_seconds(entries, now)}, bets_store.latest(entries, bets_store.LINE)
    for pick in picks:
        line = pick.line
        key = real_chance.second_key(*line.key, name)
        typed = seconds.get(key) if name else None
        with st.container(border=True):
            left, middle, right = st.columns([4, 3, 4], vertical_alignment="center")
            with left:
                st.markdown(f"**{_whole(line.game)}**  \n{_whole(line.market_pick)}")
                st.caption(f"Your line from {_when(_looked_at(line))}")
            with middle:
                field = f"bets_second_{key}_{saved[key].revision if key in saved else 0}"
                if typed is not None:
                    st.session_state.setdefault(field, typed.line)  # A field with a default value cannot be emptied.
                value = st.number_input(f"Line at {name or 'the other bookmaker'}", value=None, step=0.5, format="%.1f", key=field,
                                        placeholder=f"{line.line:.1f}", disabled=bool(blocked) or not name,
                                        help=blocked or (None if name else "Type the bookmaker's name first."))
            with right:
                _second_answer(pick, typed)
            if not blocked and value != (typed.line if typed else None):
                _save_second(line, name, value, typed)
    _learned(shown)


def _looked_at(line: summary.Line) -> datetime:
    """When my line was entered, or last confirmed."""
    entry = bets_store.latest(entries, bets_store.CHECK).get("|".join(line.key))
    if entry is None or entry.body["line"] != line.line:
        return line.entered
    return max(line.entered, utc_datetime(entry.body["at_utc"]))


def _second_change(line: summary.Line, name: str, value: float, *, checked: bool = False) -> Change:
    key = real_chance.second_key(*line.key, name)
    entry = bets_store.latest(entries, bets_store.LINE).get(key)
    return Change(bets_store.LINE, key, real_chance.second_body(line, name, value, ui.now(), checked=checked),
                  entry.revision if entry else 0)


def _save_second(line: summary.Line, name: str, value: float | None, typed: real_chance.SecondLine | None) -> None:
    if value is None:
        entry = bets_store.latest(entries, bets_store.LINE)[typed.key]
        _save([Change(bets_store.LINE, typed.key, {**entry.body, "removed": True}, entry.revision)], "")
        return
    try:
        change = _second_change(line, name, value)
    except CouponError as error:
        ui.errors_box("The second line is not saved", error.errors)
        return
    _save([change], "")


def _second_answer(pick: proposal.Pick, typed: real_chance.SecondLine | None) -> None:
    """What the second line says, and the button that confirms my own line or both."""
    line, key = pick.line, "|".join(pick.line.key)
    fresh = now - _looked_at(line) <= real_chance.TOGETHER
    if typed is None:
        if not fresh and st.button(f"My line is still {line.line:.1f}" + (f" at {my_odds[line.key]:.2f}" if line.key in my_odds else ""), key=f"bets_still_{key}", disabled=bool(blocked),
                                   help=blocked or "Look at your bookmaker first. It stores the present time for your line."):
            _save([real_chance.check_change(entries, line, ui.now())], "")
        return
    text = proposal.second_text(pick) if pick.chance.second == typed else f"{typed.book}: {typed.line:.1f}"
    st.markdown(text + (f". Counts as {pick.chance.from_gap:.2g} points" if pick.chance.second == typed and pick.chance.from_gap else ""))
    both = [_second_change(line, typed.book, typed.line, checked=True), real_chance.check_change(entries, line, ui.now())]
    if pick.chance.second == typed and pick.chance.verdict == real_chance.CHECK_BOTH:
        if st.button(f"I checked both: {line.line:.1f} and {typed.line:.1f}", key=f"bets_both_{key}", disabled=bool(blocked)):
            _save(both, "")
    elif not typed.matches(line.line, line.entered) and st.button(
            f"Both are still right: {line.line:.1f} and {typed.line:.1f}", key=f"bets_both_{key}", disabled=bool(blocked),
            help=blocked or "Look at both bookmakers first. It stores the present time for both lines."):
        _save(both, "")


def _learned(shown: proposal.Evening) -> None:
    shares = shown.shares.values()
    st.caption("How much of a gap counts: " + "; ".join(
        f"{real_chance.FAMILIES[share.family].lower()} {share.t:.2f} ({summary.plural(share.pairs, 'pair')}, next read at {share.next_at})"
        for share in shares) + ". It learns only from where your lines closed, never from wins and losses.")
    rows = [{"Lines": real_chance.FAMILIES[share.family], "Bookmaker": book, "Pairs": str(count),
             "The closing line went this share of the gap": f"{slope:.2f}"}
            for share in shares for book, (count, slope) in share.books.items()]
    if rows:
        with st.expander("Each bookmaker so far, description only", key="bets_books"):
            st.table(pd.DataFrame(rows), hide_index=True, border="horizontal", alt="Pairs of lines by bookmaker")


def _need(points: float) -> str:
    """Rounded up, and the move below it down, so that a full bar is never promised too early."""
    return f"{ceil(10 * points - 1e-6) / 10:.1f}"


def _distance_box(shown: proposal.Evening) -> None:
    st.markdown("#### How close is a confirmed edge?")
    st.caption("How far the lines moved your way between your entry and tipoff, on average, at the cautious end of the 99% range. "
               "The bar is full at the move that your real odds need. Each group is read at 100, 200, 300… lines with a closing line.")
    for column, row in zip(st.columns(3, gap="medium"), proposal.distances(shown, values, default_odds), strict=True):
        state = row.state
        with column:
            st.markdown(f"**{real_chance.GROUP_NAMES[state.group]}**")
            needed = row.single if row.possible or row.double is None else row.double
            st.progress(1.0 if not needed else min(1.0, state.move / needed), 
                        text=f"{floor(10 * state.move + 1e-6) / 10:.1f} of {_need(needed)} points")
            text = f"At real odds of {row.odds * proposal.KEEPS[row.tax]:.2f}, {proposal.TAXES[row.tax].lower()}."
            if row.double is not None:
                text = (f"A single needs {_need(row.single)}" + ("" if row.possible else ", more than the page ever counts")
                        + f"; each bet of a double needs {_need(row.double)}.")
            st.caption(f"{text} {summary.plural(state.closed, 'line')} with a closing line, " + (
                f"last read at {state.reading.lines}, next at {state.next_at}." if state.reading else f"first read at {state.next_at}."))
            if state.refused and (state.reading is None or state.reading.lines < max(state.refused)):
                st.caption(f":material/warning: Not read at {max(state.refused)}: fewer than {real_chance.COVERAGE:.0%} of the lines had a "
                           "closing line.")
            elif state.reading is not None and state.reading.low is None:
                st.caption(f":material/warning: Too few dates at {state.reading.lines} lines: a reading needs {MIN_DATES} NBA dates "
                           f"and {READ_BLOCKS} blocks of 14 days, so it counts as 0 points.")
            elif state.coverage is not None and state.coverage < real_chance.COVERAGE:
                st.caption(f":material/warning: {summary.percent(state.coverage)} of the lines got a closing line; a reading needs "
                           f"{real_chance.COVERAGE:.0%}.")


def _money_box(shown: proposal.Evening) -> None:
    if shown.money.capital is None:
        st.button("Start with your balance", key="bets_start", on_click=_to_portfolio, icon=":material/account_balance_wallet:",
                  help="Confirm the money at your bookmakers on the tab Portfolio. A stake can be counted only from it.")
        return
    left, right = st.columns(2)
    with left:
        st.metric("Capital", _whole_pln(shown.money.capital))
        st.caption(f"confirmed on {summary.day_text(coupons.nba_date(shown.money.confirmed.at))}, with the results since")
    with right:
        st.metric("Left this week", _whole_pln(shown.money.week_left))
        st.caption(f"of {_whole_pln(shown.money.week_limit)} ({shown.money.weekly_share:.0%}), until {summary.day_text(shown.money.week[1])}")
    if portfolio.confirmation_due(account, now) and account.started:
        st.info("A new week has begun: confirm your balance on the tab Portfolio. Stakes are counted from it.",
                icon=":material/event_repeat:")


def _tonight() -> None:
    with st.container():  # Written after the choices below it, which it needs.
        top = st.container()
        choices, taxes = _choices_box()
        shown = _evening(choices)
        with taxes:
            _taxes_text(shown)
        _keep(shown)
        with top:
            st.caption(f"{today:%A} {summary.day_text(today)}")
            if shown.bets:
                st.markdown(f"## {shown.headline}")
                st.markdown(shown.reason)
                _cards(shown.bets, shown)
            chosen = tonight_picks.rows(book, choices.mode, now, shown, tonight_picks.numbers(_rows("market_journal"), _rows("q1_journal")))
            if shown.state in (proposal.NO_GAMES, proposal.NO_LINES):
                st.markdown(f"## {shown.headline}")
                st.markdown(shown.reason)
            else:
                _tonights_picks(shown, chosen)
                if not shown.bets and shown.picks:
                    st.markdown(shown.advice)
                    st.caption(notes.NOTHING_TONIGHT_TEXT)
                if chosen:
                    _same_picks(shown, chosen)
            if shown.fun:
                st.subheader(f"Fun plan, {shown.fun_placed + 1} of {proposal.FUN_PER_WEEK} this week")
                _cards([shown.fun], shown)
            elif shown.fun_block:
                st.caption(f"The fun plan offers nothing: {shown.fun_block}.")
            _pinnacle_box(shown)
            _money_box(shown)
    with st.expander("How the stake is decided", key="bets_how", icon=":material/calculate:"):
        if shown.picks:
            _picks_table(shown)
            _second_box(shown)
        if shown.compared or shown.past:
            _pinnacle_learned(shown)
        _distance_box(shown)


if tonight_tab.open:
    with tonight_tab:
        _tonight()


# --- Add a coupon ----------------------------------------------------------------------------------------------


def _leg_fields(number: int, double: bool, first_day: date, dates: Sequence[date], saved: Sequence[Leg]) -> Leg | None:
    """The fields of one bet; None until a game is chosen. The games of the ``saved`` bets can always be chosen."""
    with st.container(border=True):
        if double:
            st.markdown(f"**Bet {number}**")
        day = first_day
        if number > 1:
            day = st.date_input("NBA date of this bet", value=first_day, min_value=dates[0], max_value=dates[-1],
                                key=_key(f"date_{number}"), format="YYYY-MM-DD", **KEEP)
        games = {leg.fixture_id: leg for leg in saved if leg.game_date == day.isoformat()}
        games |= {game.fixture_id: game for game in scores.games(day)}
        if not games:
            st.info(f"The exports have no game on {summary.day_text(day)}. Daily Update reads the schedule.",
                    icon=":material/event_busy:")
            return None

        def label(identifier: str) -> str:
            game = games[identifier]
            clock = f", {game.tipoff.astimezone(WARSAW):%H:%M}" if game.tipoff else ""
            fixture = scores.fixtures.get(identifier)
            off = ", postponed or moved" if fixture is None or fixture.off(day.isoformat()) else ""
            return f"{game.away} @ {game.home}{clock}{off}"

        left, right = st.columns(2)
        if st.session_state.get(_key(f"game_{number}")) not in games:
            st.session_state.pop(_key(f"game_{number}"), None)
        with left:
            chosen = st.selectbox("Game", list(games), index=None, format_func=label, key=_key(f"game_{number}"),
                                  placeholder="Choose a game", **KEEP)
        with right:
            market = st.selectbox("Market", [*summary.MARKET, WINNER, PLAYER],
                                  format_func=lambda key: {WINNER: WINNER_NAME, PLAYER: PLAYER_NAME}.get(key) or summary.MARKET[key].label,
                                  key=_key(f"market_{number}"), **KEEP)
        if chosen is None:
            return None
        game = games[chosen]
        if market == WINNER:
            teams = dict(zip(WINNER_SIDES, (game.home, game.away), strict=True))
            side = st.segmented_control("Team that wins", list(teams), format_func=teams.get, key=_line_key(number, chosen, market) + "_side",
                                        **KEEP)
            st.caption("Settled from the final score, overtime included. It is a test: it uses the same balance, but stands in a row of "
                       "its own and in no rate, proposal or simulation.")
            return Leg(chosen, day.isoformat(), game.away, game.home, market, side or "", coupons.WINNER_LINE, game.tipoff)
        if market == PLAYER:
            return _player_fields(_line_key(number, chosen, market), Leg(
                chosen, day.isoformat(), game.away, game.home, market, "", None, game.tipoff), saved)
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


def _player_fields(base: str, leg: Leg, saved: Sequence[Leg]) -> Leg:
    """The player, the statistic, the side and the line of a player bet."""
    listed = {one.player["athlete_id"]: (one.player["name"], one.player["team"]) for one in saved
              if one.market == PLAYER and (one.fixture_id, one.game_date) == (leg.fixture_id, leg.game_date)}
    listed |= coupons.listed_players(current.data_dir, leg.game_key)
    if not listed:
        st.info("No player list is saved for this game. Daily Update saves it before tipoff, for the page Matchups.",
                icon=":material/person_off:")
        return leg
    left, right = st.columns(2)
    with left:
        who = st.selectbox("Player", list(listed), index=None, key=base + "_player", placeholder="Choose a player",
                           format_func=lambda one: f"{listed[one][0]} ({listed[one][1]})", **KEEP)
        side = st.segmented_control("Side", list(SIDES), format_func=SIDES.get, key=base + "_side", **KEEP)
    with right:
        what = st.selectbox("Statistic", list(LABELS), format_func=LABELS.get, key=base + "_statistic", **KEEP)
        line = st.number_input("Line on the coupon", value=None, min_value=0.0, step=0.5, format="%.1f", key=base + "_line",
                               placeholder="For example 22.5", **KEEP)
    st.caption("Settled from the player results of the page Matchups. A player who did not play is void. It uses the same balance, but "
               "stands in a row of its own and in no strategy, rate, proposal or simulation.")
    name, team = listed.get(who, ("", ""))
    return replace(leg, side=side or "", line=line, player={"athlete_id": who, "name": name, "team": team, "statistic": what})


def _placed_fields(day: date, legs: Sequence[Leg], saved: Coupon | None) -> tuple[datetime | None, bool]:
    """When the coupon was placed: the offered time, or one I type. An estimate moves with the night of the coupon."""
    if saved and not (saved.estimated and legs and min(leg.game_date for leg in legs) != saved.night.isoformat()):
        moment, estimated = saved.placed_at, saved.estimated
    else:
        moment, estimated = coupons.default_placed(day, legs, scores, now)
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


def _promo_fields(stake: float | None) -> dict:
    """Whether the coupon uses an offer of the bookmaker, and how a loss ends then."""
    if not st.toggle("It is a promotion", key=_key("promo"), help="A freebet, higher odds, a refund or play without tax. It gets a row "
                     "of its own in the portfolio. The tab Promotions says what an offer is worth.", **KEEP):
        return {}
    kind = st.selectbox("Kind of promotion", list(promo_rows.MARKED), index=None, placeholder="Choose the kind", format_func=promo_rows.MARKED.get,
                        key=_key("promo_kind"), **KEEP) or ""
    if kind != REFUND:
        if kind == FREEBET:
            st.caption("Type the freebet and what the bookmaker pays when it wins, usually without the freebet itself. The coupon costs you nothing.")
        return {"kind": kind}
    left, right = st.columns(2)
    with left:
        refund = st.number_input(f"Comes back after a loss, {CURRENCY}", value=None, min_value=0.0, step=1.0, format="%.2f", key=_key("refund"),
                                 placeholder="The whole stake", **KEEP)
    with right:
        way = st.segmented_control("It comes back as", [CASH, FREEBET], format_func=promotion_tab.REFUNDS.get, default=FREEBET,
                                   key=_key("refund_as"), **KEEP) or FREEBET
    if way == FREEBET:
        st.caption("A freebet that comes back is no money yet. Add it as a coupon of its own when you use it.")
    return {"kind": kind, "refund": coupons.grosz(stake if refund is None else refund), "refund_as": way}


def _chance(legs: Sequence[Leg], missing: int, paid: int | None, pays: int | None, shown: proposal.Evening, tax: str) -> float | None:
    """The real chance of the coupon in the form; None while a game is missing, or for a bet on the winner or a player."""
    ready = bool(paid and pays and pays > paid > 0)
    return proposal.coupon_chance(legs, shown, values, usual_lines, default_odds, pays / paid if ready else None, tax) if legs and not missing else None


def _tax_field(legs: Sequence[Leg], shown: proposal.Evening, saved: Coupon | None, before: str) -> str:
    """The tax in the payout of the coupon. It starts from the bookmaker of my line and can be changed, because I may place the
    bet elsewhere. It says only what the odds before tax were; the payout itself is never changed."""
    tax, names = proposal.form_tax(legs, shown)
    if saved:
        tax, names = saved.tax or before, ""
    chosen = st.segmented_control("Tax in this payout", list(proposal.TAXES), format_func=proposal.TAXES.get, default=tax,
                                  key=_key(f"tax_{tax}"), **KEEP) or tax
    st.caption(f"Starts from your line at {names}. Change it when you place the bet at another bookmaker." if names else
               "As it was when you saved the coupon." if saved else "The bookmaker of this line is not known, so it starts from the choice on the tab Tonight.")
    return chosen


def _before_you_save(legs: list[Leg], chance: float | None, stake: float | None, payout: float | None, editing: Settled | None,
                     promo: Mapping) -> None:
    with st.container(border=True):
        st.markdown("**Before you save**")
        paid, pays = coupons.grosz(stake), coupons.grosz(payout)
        if promo.get("kind") == FREEBET:
            st.markdown("A freebet costs you nothing, so there are no odds to beat. What it is worth stands on the tab Promotions.")
            return
        if promo.get("kind") in (BOOST, NO_TAX):
            st.markdown("The payout already holds the offer, so it says nothing about the chance. What the offer is worth stands on the tab "
                        "Promotions, from the normal odds.")
            return
        ready = bool(paid and pays and pays > paid > 0)
        st.metric("Real odds", f"{pays / paid:.2f}" if ready else "–", help="The payout divided by the stake.")
        st.metric("It must win at least", summary.percent(paid / pays) if ready else "–",
                  help="Below this share of wins such coupons lose money.")
        st.metric("Real chance now", "–" if chance is None else summary.percent(chance),
                  help="A bet starts at half when the coupon pays the usual odds of its market or less. Higher odds mean that the "
                       "bookmaker gives your side less than half, so it starts lower. Your closing lines or a second bookmaker "
                       "can raise it; a worse line lowers it.")
        if chance:
            st.metric("Lowest real odds worth taking", f"{real_chance.lowest_odds(chance):.2f}",
                      help="Compare it with the real odds above: below it the coupon loses money on average.")
        if promo:
            st.caption("The chance and the odds are those of the bet alone. What the offer adds stands on the tab Promotions.")
        if paid and shown_week:
            before = editing.coupon.stake if editing and shown_week.week[0] <= editing.coupon.night <= shown_week.week[1] else 0
            used = shown_week.week_used - before + paid
            limit = shown_week.week_limit
            if shown_week.capital is not None and used > limit:
                st.warning(f"With it this NBA week has {_plain(used)} staked, above your limit of {_plain(limit)}.",
                           icon=":material/speed:")


def _stored_chance(made: Coupon, chance: float | None, before: Coupon | None) -> float | None:
    """The chance that is saved with a coupon on game lines. A correction of anything but the bet or its odds keeps the first one."""
    if made.kind != LINES:
        return None
    if before is not None and not before.promo and [(leg.bet, leg.line) for leg in before.legs] == [(leg.bet, leg.line) for leg in made.legs] \
            and (before.stake, before.payout) == (made.stake, made.payout):
        return before.chance
    return chance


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
        kept = editing.coupon.legs if editing else ()
        dates = sorted({*scores.dates, *(date.fromisoformat(leg.game_date) for leg in kept)})
        if not dates:
            st.info("No games yet. Daily Update reads the schedule; then you can add a coupon.", icon=":material/event_busy:")
        else:
            st.subheader("Copy it from the coupon")
            fields, aside = st.columns([5, 3], gap="large")
            with fields:
                first, last = dates[0], dates[-1]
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
                legs = [_leg_fields(number, shape == DOUBLE, day, dates, kept) for number in range(1, 3 if shape == DOUBLE else 2)]
                chosen = [leg for leg in legs if leg is not None]
                left, right = st.columns(2)
                with left:
                    stake = st.number_input(f"Stake, {CURRENCY}", value=None, min_value=0.0, step=1.0, format="%.2f",
                                            key=_key("stake"), placeholder="For example 10", **KEEP)
                with right:
                    payout = st.number_input(f"Coupon pays if it wins, {CURRENCY}", value=None, min_value=0.0, step=0.01,
                                             format="%.2f", key=_key("payout"), placeholder="For example 16.28", **KEEP)
                if proposed := form.get("proposed"):
                    lowest = "" if proposed["lowest_odds"] is None else f", at real odds of {proposed['lowest_odds']:.2f} or more"
                    st.caption(f"Proposed stake: {_plain(proposed['stake'])}{lowest}. Copy the stake and the payout from the bookmaker.")
                cost_line = st.empty()  # Written when the chance is known.
                st.caption(TAX_TEXT)
                evening, before = _evening(), proposal.tax_at(entries, editing.coupon.entered_at if editing else now)
                tax = _tax_field(chosen, evening, editing.coupon if editing else None, before) if chosen and all(
                    leg.market in summary.MARKET for leg in chosen) else before
                promo = _promo_fields(stake)
                placed_at, estimated = _placed_fields(day, chosen, editing.coupon if editing else None)
            legs = chosen
            missing = (2 if shape == DOUBLE else 1) - len(legs)
            shown_week = portfolio.picture(account, today, now=now) if portfolio.week_of(day) == portfolio.week_of(today) else None
            paid, pays = coupons.grosz(stake), coupons.grosz(payout)
            chance = None if promo.get("kind") in (FREEBET, BOOST, NO_TAX) else _chance(legs, missing, paid, pays, evening, tax)
            if chance is not None and not promo and paid and pays and pays > paid:
                counted = proposal.cost_chance(chance, proposal.usual_of(legs, evening, usual_lines, default_odds), pays / paid / proposal.KEEPS[tax])
                cost_line.markdown(_cost_text(counted, paid, pays, legs, shown=chance))
            with aside:
                _before_you_save(legs, chance, stake, payout, editing, promo)
            with fields:
                made, errors = None, []
                try:
                    made = coupons.make_coupon(form["coupon"] or form["token"], legs, stake, payout, placed_at,
                                               estimated=estimated, scores=scores, now=now, saved=kept, promo=promo)
                except CouponError as error:
                    errors = error.errors
                if missing:
                    made, errors = None, ["Choose a game for every bet", *(text for text in errors if "one bet, or two" not in text)]
                to_save, guard, sure = [], {}, True
                if made:
                    made = replace(made, pair=editing.coupon.pair if editing and not promo else {},
                                   chance=_stored_chance(made, chance, editing.coupon if editing else None),
                                   tax=tax if made.kind == LINES and tax != before else None)
                    # The Demo stores nothing, so there the proposal on the tab Tonight counts as stored.
                    made, why = proposal.with_origin(made, [*entries, *proposal.as_stored(evening, now)] if current.demo else entries)
                    st.caption(why)
                    change = Change(bets_store.COUPON, made.key, made.body(), editing.coupon.revision if editing else 0)
                    to_save, guard = _changes_box([change], form["token"])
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
                              "settles it.", form_done=True, **guard)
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
        "Reading": "None: a test" if group.name == portfolio.TEST else summary.VERDICTS[group.reading.state] if group.reading.read_at else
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
        to_save, guard = _changes_box([Change(bets_store.MONEY, uuid4().hex, body)], token)
        if st.button(f"Save: {way.lower()} {_plain(abs(body['amount']))}", disabled=bool(blocked), help=blocked or None):
            _save(to_save, f"Saved: {way.lower()} {_plain(abs(body['amount']))}. It counts for the size of stakes "
                  + ("from your next confirmed balance." if way == "Paid in" else "at once."), **guard)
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
            to_save, guard = _changes_box([Change(row[4], chosen, {"removed": True}, row[6])], f"remove_{chosen}")
            if st.button("Remove this entry", disabled=bool(blocked), help=blocked or None):
                _save(to_save, f"Removed: {names[chosen]}. It stays in the file as removed.", **guard)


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
                treatments[one.key] = _treatment(f"outdated_{one.key}", one.difference, one.treatment)
        unseen = _unseen("outdated", tuple((one.key, one.saved_difference, one.difference) for one in changed))
        if st.button("Save the new difference", disabled=bool(blocked), help=blocked or None):
            _save(portfolio.confirmation_changes(account, treatments), "The new difference is saved.", seen=account.seen, unseen=unseen)


def _kinds_table(kinds: list[portfolio.Kind]) -> None:
    """The profit apart for each kind of bet; the balance is shared."""
    st.table(pd.DataFrame([{
        "Kind of bet": f"**{kind.label}**", "Coupons": summary.plural(kind.count, "pair") if kind.name == PAIR else str(kind.count),
        "Settled": str(kind.settled), "Staked": _whole(_plain(kind.staked)), "Profit": _coloured(kind.profit),
    } for kind in kinds]), hide_index=True, border="horizontal", alt="The profit of each kind of bet")
    st.caption(f"One balance and one profit for all of them. Won, needed, the profit per 100 {CURRENCY} and the biggest drop above count "
               "only total and Q1 bets. A double with a player bet stands with the player bets, and a freebet has no stake of yours.")


def _cost_box(shown: portfolio.Picture, chances: Mapping[str, float]) -> None:
    """The profit of a chosen time, of which expected cost and of which luck."""
    day = shown.day
    times = {"This week": shown.week[0], "Last 30 days": day - timedelta(days=29), "All": None}
    with st.container(border=True):
        st.markdown("**Cost and luck**")
        chosen = st.segmented_control("Time", list(times), default="All", key="bets_cost_time", label_visibility="collapsed", **KEEP) or "All"
        found = portfolio.cost(shown.coupons, chances, times[chosen])
        if not found.coupons:
            st.caption("No total or Q1 coupon was won or lost in this time.")
            return
        columns = st.columns(3)
        columns[0].metric("Profit of these coupons", _money(found.profit))
        columns[1].metric("Of which expected cost" if found.expected <= 0 else "Of which expected gain", _money(round(found.expected)))
        columns[2].metric("Of which luck", _money(found.profit - round(found.expected)))
        st.markdown("The expected cost is what these coupons would bring on average at their real chances, and luck is everything above or below it.")
        st.caption(f"{summary.plural(found.coupons, 'total and Q1 coupon')}, won or lost." + (
            f" {found.without} of them {'has' if found.without == 1 else 'have'} no stored chance, from before v5.11.0 or typed without one: for "
            f"{'it' if found.without == 1 else 'them'} one half counts for every bet at your usual odds." if found.without else "")
            + " At odds below your usual ones a bet wins more often than one half, and that is counted here.")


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
    result, kinds = portfolio.tally(portfolio.proven(shown.coupons)), portfolio.kinds(shown.coupons)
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
    if any(kind.name != LINES for kind in kinds):
        _kinds_table(kinds)
    if result.doubles:
        st.caption(f"Won and needed mix singles with {summary.plural(result.doubles, 'double')}; the table below keeps them apart.")
    if days := portfolio.history(account, day):
        st.subheader("Balance and money paid in")
        _balance_chart(days)
        st.caption("The gap between the two lines is your profit or loss, and any correction. Topping up never looks like winning.")
    skipped = [one.as_of(day) for one in proposal.skipped(entries, account.coupons, scores, coupons.end_of(day) if past else now)
               if one.coupon.night <= day]
    if shown.coupons or skipped:
        st.subheader("You and the program")
        starts = proposal.starts([*shown.coupons, *skipped], entries, usual_lines, default_odds)
        _group_table(portfolio.compare(shown.coupons, skipped, starts))
        st.caption(f"The page compares a group with luck only from {summary.READ_EVERY} settled coupons, then at every further "
                   f"{summary.READ_EVERY}. Luck means a 50% chance for every bet, and less when the odds before tax are above "
                   "your usual ones, because the bookmaker then gives your side less. Refunds are in no rate. People remember winners more easily, so the table also shows the "
                   "profit without the coupons added later.")
        if portfolio.proven(shown.coupons):
            _cost_box(shown, proposal.cost_chances(shown.coupons, entries, usual_lines, default_odds))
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
    found = portfolio.season_range(shown, proposal.starts(shown.coupons, entries, usual_lines, default_odds))
    with st.container(border=True):
        st.markdown(f"**Where this may end on {summary.day_text(portfolio.season_end(shown.day))}**")
        if found is None:
            st.caption(f"From {portfolio.MIN_RECENT} coupons in the last {portfolio.RECENT_DAYS} days the page shows a range.")
            return
        st.markdown(f"### {_plain(found.low)} to {_plain(found.high)}")
        st.markdown(f"Nine times out of ten, if you go on as in the last {portfolio.RECENT_DAYS} days, about "
                    f"{summary.plural(found.coupons, 'more coupon')} at your stakes and real odds, and no bet has an edge: its "
                    "chance is 50%, or less when its odds are above your usual ones. The middle of the range is "
                    f"{_plain(found.middle)}. A simulation, not a forecast.")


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


def _chosen_by(coupon: Coupon) -> str:
    if coupon.promo:
        return f"Promotion: {promo_rows.MARKED[coupon.promo['kind']].lower()}"
    return CHOSEN_BY.get(coupon.kind) or coupons.ORIGINS[coupon.origin]


def _stake_text(coupon: Coupon) -> str:
    return _whole(f"freebet {_plain(coupon.promo['amount'])}" if coupon.free else _plain(coupon.stake))


def _coupon_table(rows: list[Settled]) -> None:
    st.table(pd.DataFrame([{
        "Date": one.coupon.night.isoformat().replace("-", "\u2011"),
        "Coupon": "  \n".join(f"{_whole(leg.game)}, {_whole(leg.pick)}" for leg in one.coupon.legs),
        "Chosen by": _chosen_by(one.coupon), "Stake": _stake_text(one.coupon),
        "Real odds": f"{one.coupon.odds:.2f}", "Result": _result_text(one),
        "Profit": _coloured(one.profit) if one.done else "–", "Marks": ", ".join(one.coupon.marks),
    } for one in rows]), hide_index=True, border="horizontal", alt="Your coupons, newest first",
        height=TABLE_HEIGHT if len(rows) > TABLE_ROWS else "content")


def _leg_text(leg: Leg, result: coupons.LegResult) -> str:
    points = f", {result.points:g} points" if result.points is not None else ""
    note = f" ({result.note})" if result.note else ""
    return f"{leg.game}, {leg.pick}: {result.state.lower()}{points}{note}"


def _pair_box(coupon: Coupon) -> None:
    """The other half of an arbitrage, and the way out when only one bet was placed."""
    other = coupons.other_half(coupon, [one.coupon for one in account.coupons])
    price = f"{coupon.pair.get('bookmaker') or 'no bookmaker typed'}, odds {coupon.pair['odds']:.2f}" + (", 12% tax" if coupon.pair["taxed"] else "")
    st.markdown(f"**Half of an arbitrage pair** at {price}. " + (
        f"The other half: {_whole(other.text)}, {_plain(other.stake)}." if other else "The other half is gone."))
    if st.checkbox("Only this one was placed", key=f"bets_half_{coupon.key}_{coupon.revision}", disabled=bool(blocked)):
        to_save, guard = _changes_box(coupons.single_changes(coupon, other), f"half_{coupon.key}")
        st.caption("It becomes an ordinary coupon, your own choice, and the other half is removed. Both stay in the file.")
        if st.button("Make it an ordinary coupon"):
            _save(to_save, "Saved as an ordinary coupon. The other half is removed.", **guard)


def _change_coupon(one: Settled) -> None:
    coupon = one.coupon
    with st.container(border=True):
        for leg, result in zip(coupon.legs, one.result.legs, strict=True):
            st.markdown(f"- {_leg_text(leg, result)}")
        estimate = " (estimated)" if coupon.estimated else ""
        st.caption(f"Placed {_when(coupon.placed_at)}{estimate}, entered {_when(coupon.entered_at)}, Poland time. Stake "
                   f"{_stake_text(coupon)}, pays {_plain(coupon.payout)}.")
        if coupon.promo.get("kind") == REFUND:
            back = _plain(coupon.promo["refund"])
            st.caption(f"After a loss {back} comes back in cash, and that is counted." if coupon.comes_back else
                       f"After a loss a freebet of {back} comes back. It is a coupon of its own when you use it.")
        if coupon.pair:
            _pair_box(coupon)
        if one.result.by_hand:
            st.caption(f"Set by hand. From the scores it would be: {one.result.automatic.state}.")
        token = f"bets_result_{coupon.key}_{one.manual_revision}"
        st.session_state.setdefault(token, one.result.chosen or AUTOMATIC)
        chosen = st.segmented_control("Result", RESULTS, key=token, help="Automatic follows the scores. A result by hand wins "
                                      "until you choose Automatic again.") or AUTOMATIC
        amount = None
        if chosen != AUTOMATIC:
            left, right = st.columns(2)
            offered = coupons.result_day(one, today)
            with left:
                on = st.date_input("NBA date of the result", value=offered, max_value=today, key=f"{token}_on",
                                   format="YYYY-MM-DD") or offered
            if chosen == coupons.OTHER:
                if one.result.chosen == coupons.OTHER:
                    st.session_state.setdefault(f"{token}_paid", one.result.paid / 100)
                with right:
                    amount = st.number_input(f"The bookmaker paid, {CURRENCY}", value=None, min_value=0.0, step=0.01, format="%.2f",
                                             key=f"{token}_paid", help="Everything that came back, stake included. 0 for nothing.")
        body, errors = {"withdrawn": True}, []
        if chosen != AUTOMATIC:
            try:
                body = coupons.result_body(coupon, chosen, on, now, amount, one.manual)
            except CouponError as error:
                body, errors = None, error.errors
        changed = body is not None and body != one.manual and (chosen != AUTOMATIC or one.result.by_hand)
        to_save, guard = _changes_box([Change(bets_store.RESULT, coupon.key, body, one.manual_revision)], token) if changed else ([], {})
        with st.container(horizontal=True):
            if st.button("Save the result", type="primary", disabled=bool(blocked) or not (changed or errors), help=blocked or None):
                if errors:
                    ui.errors_box("The result is not saved yet", errors)
                else:
                    _save(to_save, "The result follows the scores again." if chosen == AUTOMATIC else "Result saved by hand.", **guard)
            st.button("Correct the coupon", on_click=_fill, args=(coupon,), icon=":material/edit:", disabled=bool(blocked),
                      help=blocked or None)
        if st.checkbox("I want to remove this coupon: it was never placed", key=f"{token}_remove", disabled=bool(blocked)):
            other = coupons.other_half(coupon, [row.coupon for row in account.coupons])
            gone = coupons.single_changes(other, coupon) if other else [
                Change(bets_store.COUPON, coupon.key, {"removed": True}, coupon.revision)]
            to_save, guard = _changes_box(gone, f"{token}_gone")
            if st.button("Remove the coupon"):
                _save(to_save, "Coupon removed. It stays in the file as removed.", **guard)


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
            names = {one.coupon.key: f"{summary.day_text(one.coupon.night)}: {one.coupon.text}, {_stake_text(one.coupon)}" for one in mine}
            chosen = st.selectbox("Look at a coupon or change it", list(names), index=None, format_func=names.get, key="bets_chosen",
                                  placeholder="Choose a coupon", **KEEP)
            if found := next((one for one in mine if one.coupon.key == chosen), None):
                _change_coupon(found)


# --- Arbitrage -------------------------------------------------------------------------------------------------

IN_ALL, ONE_SIDE = "In all", "Fixed on one side"
CHECKS = ("Both odds still stand", "Both bookmakers count overtime the same way, and treat a postponed game the same way",
          "I place the second bet right after the first")


def _pair_key(name: str) -> str:
    if "arb_token" not in st.session_state:
        st.session_state["arb_token"] = uuid4().hex
    return f"arb_{st.session_state['arb_token']}_{name}"


def _typed(name: str) -> None:
    """Keep when the odds of a side were last typed."""
    st.session_state[_pair_key(f"at_{name}")] = ui.now()


def _typed_book(number: int) -> None:
    """The tax starts from the bookmaker I typed; it can still be changed."""
    if name := (st.session_state.get(_pair_key(f"book_{number}")) or "").strip():
        st.session_state[_pair_key(f"tax_{number}")] = my_books.takes_tax(name)


def _pair_side(number: int, name: str, lined: bool) -> tuple[arbitrage.Price | None, str]:
    with st.container(border=True):
        st.markdown(f"**{name}**")
        book = st.text_input("Bookmaker", key=_pair_key(f"book_{number}"), max_chars=40, placeholder="Optional", on_change=_typed_book, args=(number,),
                             help="The tax below starts from what Settings says about it.", **KEEP).strip()
        left, right = st.columns(2)
        with left:
            odds = st.number_input("Odds", value=None, min_value=1.0, step=0.01, format="%.2f", key=_pair_key(f"odds_{number}"),
                                   placeholder="For example 2.10", on_change=_typed, args=(number,), **KEEP)
        with right:
            line = st.number_input("Line", value=None, step=0.5, format="%.1f", key=_pair_key(f"line_{number}"),
                                   on_change=_typed, args=(number,), **KEEP) if lined else None
        taxed = st.toggle("12% tax is taken from the stake", key=_pair_key(f"tax_{number}"), **KEEP)
        if book and my_books.tax_of(book) is None:
            st.caption(f"Settings does not say whether {book} takes tax, so it starts with 12%.")
    if odds is None or (lined and line is None):
        return None, book
    return arbitrage.Price(odds, taxed, line, book), book


def _pair_result(found: arbitrage.Result, names: Sequence[str], books: Sequence[str]) -> None:
    first, second, third = st.columns(3)
    first.metric("Sum of 1/odds after tax", f"{found.total:.4f}", help="Only below 1 does a pair give a profit.", border=True)
    second.metric("Smaller profit", _money(found.profit), border=True, help="After rounding the stakes. It is the one that is sure.")
    third.metric("Of both stakes", f"{100 * found.percent:+.2f}%".replace("-", "\u2212"), border=True)
    st.table(pd.DataFrame([{
        "Side": f"**{name}**" + (f", {found.lines[place]:.1f}" if found.lines[place] is not None else ""), "Bookmaker": books[place] or "–",
        "Stake": _whole(_plain(found.stakes[place])), "Pays if it wins": _whole(_plain(found.payouts[place])),
        "Profit then": _coloured(found.profits[place]),
        "Lowest odds": "none" if found.lowest[place] is None else f"{found.lowest[place]:.2f}",
    } for place, name in enumerate(names)]), hide_index=True, border="horizontal", alt="Both stakes, payouts and profits")
    if found.kind == arbitrage.MIDDLE:
        outside = f"you {'win at least' if found.profit > 0 else 'lose up to'} **{_plain(abs(found.profit))}**"
        st.markdown(f"**A middle, not an arbitrage.** Between {found.lines[0]:g} and {found.lines[1]:g} points both bets win: "
                    f"**{_money(found.inside)}**. Outside it only one wins, and {outside}.")
    elif found.kind == arbitrage.NOTHING:
        st.markdown(f"**No arbitrage.** Whatever happens you would lose up to **{_plain(-found.profit)}**." if found.profit < 0 else
                    "**No arbitrage.** You would only get your stakes back.")
    elif found.profit <= 0:
        st.markdown("**The rounding takes the whole profit.** Choose a smaller step or a larger amount.")
    else:
        st.markdown(f"**An arbitrage.** Whoever wins, you get at least **{_plain(found.profit)}** more than you staked.")
    st.caption("\"Lowest odds\" is the lowest price of that side that still gives a profit beside the other one, before rounding.")
    if found.push:
        equal = "both bookmakers give the stakes back, so you win and lose nothing" if found.kind != arbitrage.MIDDLE else \
            "one bet is a push: that stake comes back, and the other bet wins"
        st.caption(f"On a whole line the points can equal it. Then {equal}. Check that a bookmaker with tax gives back the whole stake.")


def _found_pairs() -> None:
    """Real pairs between my accounts, best first."""
    if not my_books.further:
        st.markdown("A calculator. To let the page look for pairs, switch on a further bookmaker in Settings, under \"Lines before the games\".")
        return
    st.subheader("Pairs between your bookmakers now")
    names = {}
    for game in scores.games(today):
        one = {"fixture_id": game.fixture_id, "game_date": today.isoformat(), "away_team_id": game.away, "home_team_id": game.home,
               "tipoff": game.tipoff}
        names[market_store.game_key(one)] = one
    prices = accounts.rows(names.values(), typed_entries, offers, my_books, now)
    found = accounts.pairs(prices)
    where = " and ".join(sorted({price.bookmaker for price in prices})) or "your bookmakers"
    if not found:
        st.markdown(f"No pair between {where} wins on both sides now. That is the normal case." if prices else
                    "No prices of tonight's games yet. Fetch the lines on Inputs first.")
    else:
        if text := _old(min(price.at for pair in found for price in (pair.first, pair.second))):
            st.warning(text, icon=":material/schedule:")

        def cell(price: arbitrage.Quote) -> str:
            game = names[price.game]
            name = accounts.side_name(price.market, price.side, game["home_team_id"], game["away_team_id"], price.line)
            return f"**{name}** at {price.odds:.2f}  \n{price.bookmaker}{', 12% tax' if price.taxed else ''}, {price.at.astimezone(WARSAW):%H:%M}"

        st.table(pd.DataFrame([{
            "Game": f"**{names[pair.first.game]['away_team_id']} @ {names[pair.first.game]['home_team_id']}**  \n{market_values.NAMES[pair.first.market]}",
            "First bet": cell(pair.first), "Second bet": cell(pair.second), "Sure profit": f"**{100 * pair.margin:.1f}%**",
        } for pair in found[:TABLE_ROWS]]), hide_index=True, border="horizontal", alt="Pairs that win on both sides, best first")
        st.caption("Such a pair is often a price that is about to change. Look at both bookmakers, then use the calculator below for the stakes.")
    st.caption("Prices more than 10 minutes apart are not compared, and Pinnacle never takes part.")
    st.subheader("Calculator")


def _pair_tab() -> None:
    _found_pairs()
    games = {game.fixture_id: game for game in scores.games(today) if game.tipoff and game.tipoff > now}
    left, middle, right = st.columns(3)
    with left:
        market = st.selectbox("Market", [WINNER, *summary.MARKET], key=_pair_key("market"),
                              format_func=lambda one: "Winner" if one == WINNER else summary.MARKET[one].label, **KEEP)
    with middle:
        chosen = st.selectbox("Game (only to save it)", list(games), index=None, key=_pair_key("game"), placeholder="Optional",
                              format_func=lambda one: f"{games[one].away} @ {games[one].home}", **KEEP)
    with right:
        step = st.number_input(f"Round stakes to, {CURRENCY}", value=1.0, min_value=0.01, step=1.0, format="%.2f", key=_pair_key("step"), **KEEP)
    game = games.get(chosen)
    names = ((game.home, game.away) if game else ("Home team", "Away team")) if market == WINNER else ("Over", "Under")
    typed = [_side_in(column, number, name, market != WINNER) for number, (column, name) in enumerate(zip(st.columns(2), names, strict=True), 1)]
    left, middle, _ = st.columns(3)
    with left:
        way = st.segmented_control("I know", [IN_ALL, ONE_SIDE], default=IN_ALL, key=_pair_key("way"), **KEEP) or IN_ALL
        side = names.index(st.segmented_control("The side", names, default=names[0], key=_pair_key(f"fixed_{names[0]}"), **KEEP) or names[0])\
            if way == ONE_SIDE else 0
    with middle:
        amount = st.number_input(f"{'Both stakes together' if way == IN_ALL else 'Its stake'}, {CURRENCY}", value=100.0, min_value=0.0,
                                 step=10.0, format="%.2f", key=_pair_key("amount"), **KEEP)
    prices, books = [one for one, _ in typed], [book for _, book in typed]
    if None in prices:
        st.caption("Type the odds of both sides" + (" and both lines." if market != WINNER else "."))
        return
    try:
        cents = coupons.grosz(amount) or 0
        found = arbitrage.work_out(*prices, **({"amount": cents} if way == IN_ALL else {"fixed": (side, cents)}), step=coupons.grosz(step) or 0)
    except arbitrage.ArbitrageError as error:
        st.error(str(error), icon=":material/block:")
        return
    _pair_result(found, names, books)
    times = [st.session_state.get(_pair_key(f"at_{number}")) for number in (1, 2)]
    if arbitrage.apart(*times):
        st.warning("You typed the two odds more than 10 minutes apart. Look at both again before you bet.", icon=":material/schedule:")
    if found.kind == arbitrage.ARBITRAGE and found.profit > 0:
        _pair_save(found, prices, market, game)


def _side_in(column, number: int, name: str, lined: bool) -> tuple[arbitrage.Price | None, str]:
    with column:
        return _pair_side(number, name, lined)


def _pair_save(found: arbitrage.Result, prices: Sequence[arbitrage.Price], market: str, game: summary.Fixture | None) -> None:
    with st.container(border=True):
        st.markdown("**Save both bets as a pair**")
        sure = [st.checkbox(text, key=_pair_key(f"check_{place}")) for place, text in enumerate(CHECKS)]
        st.caption("It has its own row in the portfolio. It is neither the program's pick nor your own choice, and it never counts toward "
                   "an edge. Both stakes count in the limit of the week. If only one bet was placed, say so on the tab My coupons.")
        if game is None:
            st.caption("Choose one of tonight's games above to save it.")
        if not st.button("Save the pair", type="primary", icon=":material/save:", help=blocked or None,
                         disabled=bool(blocked) or game is None or not all(sure)):
            return
        sides = WINNER_SIDES if market == WINNER else tuple(SIDES)
        line = [coupons.WINNER_LINE if market == WINNER else price.line for price in prices]
        try:
            made = coupons.make_pair(st.session_state["arb_token"], [(
                Leg(game.fixture_id, game.game_date, game.away, game.home, market, sides[place], line[place], game.tipoff),
                found.stakes[place], found.payouts[place], {"bookmaker": price.bookmaker, "odds": price.odds, "taxed": price.taxed})
                for place, price in enumerate(prices)], scores=scores, now=ui.now())
        except CouponError as error:
            ui.errors_box("The pair is not saved yet", error.errors)
            return
        _save([Change(bets_store.COUPON, one.key, one.body()) for one in made], "Both bets saved as a pair. The next Daily Update after the "
              "game settles them.", forget="arb_token")


if pairs_tab.open:
    with pairs_tab:
        _pair_tab()


# --- Promotions ------------------------------------------------------------------------------------------------


def _fill_promo(leg: Leg | None, promo: Mapping) -> None:
    """Open the form for a coupon of an offer. The amounts are copied from the bookmaker."""
    _new_form()
    _set_legs([leg] if leg else [])
    _set_promo(promo)


if promotions_tab.open:
    with promotions_tab:
        promotion_tab.draw(promotion_tab.Around(
            {game.fixture_id: game for game in scores.games(today) if game.tipoff and game.tipoff > now and not scores.fixtures[game.fixture_id].off(
                today.isoformat())}, today.isoformat(), offers, default_odds, values, now, my_books, proposal.read_choices(entries, today).tax == proposal.TAX_12),
            _fill_promo, lambda leg: _fill_promo(leg, {"kind": coupons.COVER}))
