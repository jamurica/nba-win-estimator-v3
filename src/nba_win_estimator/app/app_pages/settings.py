"""Settings: training, pricing, the Q1 gate, the links of the app, my weekly limit, the closing lines by themselves, the lines
before the games, Daily Update by itself and the second copy of the backup.

Each block is saved on its own with the validators the control panel applies; a blank field uses the default. The
weekly limit of My bets is kept in the bets file, because versions before that page would drop it from the settings.
"""

import math
from collections.abc import Mapping

import streamlit as st

from nba_win_estimator import (
    app_inputs,
    auto_daily,
    bets_store,
    market_store,
    odds_source,
    odds_step,
    pregame,
    second_copy,
)
from nba_win_estimator.app import notes, portfolio, runs, ui
from nba_win_estimator.bias_pricing import CREDIBLE_LEVEL, MIN_GAMES
from nba_win_estimator.current_data import SUPPORTED_SEASON
from nba_win_estimator.q1_comparison import GateSettings
from nba_win_estimator.q1_market import Q1Settings
from nba_win_estimator.v41_market import MarketSettings

INTEGER, DECIMAL, CHOICE, TEXT, LINK = "integer", "decimal", "choice", "text", "link"
MARKET, Q1, GATE = MarketSettings(), Q1Settings(), GateSettings()
# Block, key, label, kind, default shown, choices or (step, format), help.
FIELDS = {
    "training": (
        ("start_season", "Training start season", INTEGER, "earliest", (1, "%d"),
         f"Season end year, 2019 to {SUPPORTED_SEASON}."),
        ("end_season", "Training end season", INTEGER, "latest", (1, "%d"), "Season end year."),
        ("window", "Training window", CHOICE, "Expanding", ("Expanding", "Rolling"), ""),
        ("rolling_seasons", "Rolling seasons", INTEGER, 4, (1, "%d"), "Used with the rolling window, 1 to 9."),
        ("elo_variant", "Elo variant", CHOICE, "E0", ("E0",), "E0 is the verified option."),
        ("model_family", "Model family", CHOICE, "Ridge", ("Ridge",), "Ridge is the verified option."),
        ("review_after", "Review after settled games", INTEGER, 100, (1, "%d"), "1 to 10000."),
        ("train_after", "Train after settled games", INTEGER, 400, (1, "%d"), "1 to 10000, not below review."),
        ("auto_train", "Auto train", CHOICE, "Off", ("On", "Off"), ""),
    ),
    "market": (
        ("odds", "Default odds of a total line", DECIMAL, MARKET.odds, (0.01, "%.2f"), "1.01 to 10."),
        ("a_ev", "Model signal A minimum EV", DECIMAL, MARKET.a_ev, (0.005, "%.3f"), "0 ≤ B ≤ A < 1."),
        ("b_ev", "Model signal B minimum EV", DECIMAL, MARKET.b_ev, (0.005, "%.3f"), "0 ≤ B ≤ A < 1."),
        ("max_range", "Model signal A maximum model range", DECIMAL, MARKET.max_range, (0.5, "%.1f"), "0 to 60 points."),
        ("bias_min_games", "Minimum games for the current bias", INTEGER, MIN_GAMES, (1, "%d"), ""),
        ("credible_level", "Credible level", DECIMAL, CREDIBLE_LEVEL, (0.01, "%.2f"), ""),
    ),
    "q1": (
        ("odds", "Default odds of a Q1 line", DECIMAL, Q1.odds, (0.01, "%.2f"), "1.01 to 10."),
        ("a_ev", "Q1 model signal A minimum EV", DECIMAL, Q1.a_ev, (0.005, "%.3f"), "0 ≤ B ≤ A < 1."),
        ("b_ev", "Q1 model signal B minimum EV", DECIMAL, Q1.b_ev, (0.005, "%.3f"), "0 ≤ B ≤ A < 1."),
        ("require_confirmed", "Price only confirmed flags", CHOICE, "On" if Q1.require_confirmed else "Off",
         ("On", "Off"), "On: a line of a game with a blank flag still gets probabilities, but never more than PASS."),
        ("bias_min_games", "Q1 minimum games for the current bias", INTEGER, MIN_GAMES, (1, "%d"), ""),
        ("credible_level", "Q1 credible level", DECIMAL, CREDIBLE_LEVEL, (0.01, "%.2f"), ""),
        ("min_games", "Q1 promotion minimum games", INTEGER, GATE.min_games, (1, "%d"),
         "Gate: 100 to 5000. Used by Evaluate Q1 Models and Change Active Q1 Model."),
        ("margin", "Q1 non-inferiority margin (points)", DECIMAL, GATE.margin, (0.01, "%.2f"),
         "Gate: 0.01 to 0.50 points."),
    ),
    "app": (
        ("injury_report_url", "NBA injury report link", TEXT, app_inputs.INJURY_REPORT_URL, None,
         "Shown on each game of the Inputs page. An https:// address; change it if the NBA moves the report."),
        *((name, f"Checking by hand, link {number}", LINK, app_inputs.HAND_LINK_PROPOSALS[name], None,
           "Opens beside a team without a complete report. The app reads nothing from it. {team} becomes the short name that ESPN gives "
           "the team. Empty the field and the link is gone.") for number, name in enumerate(app_inputs.HAND_LINKS, 1)),
    ),
}
TITLES = {"training": "Training", "market": "Total-line pricing", "q1": "Q1 pricing and promotion gate",
          "app": "Links"}
# The titles inside a sentence.
LOWER = {"training": "training", "market": "total-line pricing", "q1": "Q1 pricing and promotion gate",
         "app": "link"}


def _number(value: object, kind: str) -> int | float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if math.isnan(number):
        return None
    return int(number) if kind == INTEGER and number.is_integer() else number


def _choice(value: object) -> str:
    if value is True:
        return "On"
    if value is False:
        return "Off"
    return "" if value is None else str(value).strip()


def _field(block: str, field: tuple, saved: Mapping, *, disabled: bool) -> object:
    key, label, kind, default, extra, help_text = field
    widget_key = f"setting_{block}_{key}_{version}"
    hint = f"Blank uses the default: {default}." + (f" {help_text}" if help_text else "")
    if kind == LINK:  # An empty field is an answer here: no link.
        return st.text_input(label, value=default if saved.get(key) is None else str(saved[key]), key=widget_key, disabled=disabled,
                             max_chars=app_inputs.URL_LIMIT, help=help_text)
    if kind == TEXT:
        value = saved.get(key)
        return st.text_input(label, value="" if value is None else str(value), key=widget_key, disabled=disabled,
                             placeholder=f"Default {default}", max_chars=app_inputs.URL_LIMIT, help=hint) or None
    if kind == CHOICE:
        value = _choice(saved.get(key))
        options = ["", *extra] + ([value] if value and value not in extra else [])
        return st.selectbox(label, options, index=options.index(value), key=widget_key, disabled=disabled,
                            format_func=lambda option: option or f"Default ({default})", help=hint) or None
    step, number_format = extra
    value = _number(saved.get(key), kind)
    if saved.get(key) is not None and value is None:
        st.caption(f"{label}: the saved value {saved.get(key)!r} is not a number.")
    if kind == INTEGER:
        return st.number_input(label, value=value, step=step, format=number_format, key=widget_key,
                               disabled=disabled, placeholder=f"Default {default}", help=hint)
    return st.number_input(label, value=None if value is None else float(value), step=step, format=number_format,
                           key=widget_key, disabled=disabled, placeholder=f"Default {default}", help=hint)


current = ui.page_header("Settings", "Training, pricing and Q1 gate settings.")
state = ui.input_state(current)
ui.input_banner(state)
if notice := st.session_state.pop("settings_notice", None):
    st.success(notice, icon=":material/check_circle:")
try:
    settings = app_inputs.load_settings(current.data_dir)
    stored = (app_inputs.inputs_dir(current.data_dir) / app_inputs.SETTINGS_FILE).is_file()
except ValueError as error:
    st.error(f"The saved settings could not be read: {error}")
    st.stop()
try:
    record = app_inputs.source_record(current.data_dir)
except ValueError:
    record = {}
copied = record.get("settings_copied_from") or {}
if copied.get("workbooks"):
    st.caption("First copied from " + ", ".join(f"`{name}`" for name in copied["workbooks"] if name)
               + f" when the input source was switched ({record.get('changed_at_utc') or 'time unknown'}).")
elif not stored:
    st.caption("No settings are saved in the app yet: every value uses its default.")

version = st.session_state.setdefault("settings_version", 0)
for block, fields in FIELDS.items():
    with st.form(f"settings_form_{block}", border=True):
        st.subheader(TITLES[block])
        values = {}
        columns = st.columns(3)
        for index, field in enumerate(fields):
            with columns[index % 3]:
                values[field[0]] = _field(block, field, settings[block], disabled=not state.writable)
        submitted = st.form_submit_button(f"Save {LOWER[block]}", type="primary", icon=":material/save:",
                                          disabled=not state.writable)
    if submitted:
        try:
            app_inputs.save_settings(current.data_dir, {**settings, block: values})
        except app_inputs.InputError as error:
            ui.errors_box("Nothing was saved", error.errors)
        else:
            st.session_state["settings_version"] = version + 1
            st.session_state["settings_notice"] = (f"Saved the {LOWER[block]} settings. They apply from the "
                                                   "next operation.")
            st.rerun()
st.caption("New total and Q1 line revisions store the default odds and model-signal thresholds in force when they are "
           "imported; earlier revisions keep theirs. Training settings apply to Train New Model and Daily Update. The "
           "training window, Expanding or Rolling with its number of seasons, also shapes **12 Train Ensemble "
           "Candidate**; the start and end season do not.")

with st.form("settings_form_bets", border=True):
    st.subheader("My bets")
    bets_path = bets_store.bets_path(current.data_dir)
    problem = notes.DEMO_INPUTS_TEXT if current.demo else ""
    try:
        bets = bets_store.read(bets_path, read_only=current.demo)
    except bets_store.BetsError as error:
        bets, problem = (), str(error)
        st.error(problem)
    locked = bool(problem) or not state.writable
    low, high = portfolio.WEEKLY_RANGE
    share = bets_store.setting(bets, portfolio.WEEKLY_LIMIT, portfolio.WEEKLY_DEFAULT)
    percent = st.number_input("Weekly limit, % of capital", min_value=100 * low, max_value=100 * high, value=round(100 * share, 1),
                              step=0.5, format="%.1f", key="setting_bets_weekly_limit", disabled=locked, width=260,
                              help=f"All stakes of one NBA week, Sunday to Saturday. {100 * low:.0f} to {100 * high:.0f}, "
                                   f"default {100 * portfolio.WEEKLY_DEFAULT:.0f}. It applies at once to the page My bets.")
    if st.form_submit_button("Save the weekly limit", type="primary", icon=":material/save:", disabled=locked):
        change = bets_store.setting_change(bets, portfolio.WEEKLY_LIMIT, round(percent / 100, 4))
        try:
            bets_store.save(bets_path, [change] if change else [], now=ui.now())
        except bets_store.BetsError as error:
            ui.errors_box("Nothing was saved", [str(error)])
        else:
            st.session_state["settings_notice"] = f"The weekly limit is {percent:g}% of the capital."
            st.rerun()

with st.container(border=True):
    st.subheader("Closing lines by themselves")
    entries, problem = ui.market_entries(current)
    if problem:
        st.error(problem)
    st.markdown("After its forecasts, Daily Update can fetch the closing lines of finished games from OddsPapi, a free source, up to 7 days "
                f"after tipoff. The number that counts is always that of **{odds_source.REFERENCE_NAME}**: its last price before the planned start. "
                "A line you typed yourself wins. "
                "The switch opens only after the check of the source has passed.")
    checked, on = odds_step.check_of(entries), odds_step.switched_on(entries)
    if not checked:
        st.info("1. Create a free account at OddsPapi.\n2. Save the key as the Windows user variable `" + odds_source.KEY_ENV + "`.\n"
                "3. Run **Check Closing Line Source** on Operations, under Maintenance.", title="Not checked yet", icon=":material/key:")
    else:
        (st.success if checked.get("passed") else st.warning)(
            "\n".join(f"- {line}" for line in checked.get("lines", ())),
            title=f"The check of {str(checked.get('at_utc') or '')[:10]} {'passed' if checked.get('passed') else 'did not pass'}")
    locked = not state.writable or bool(problem)
    book = str(market_store.setting(entries, odds_step.OWN_BOOK, "") or "")
    offered = odds_step.own_books(entries)
    chosen = st.selectbox("Your own bookmaker, stored beside it as a description", list(offered),
                          index=list(offered).index(book) if book in offered else 0, format_func=offered.get, key="setting_closing_book", disabled=locked, width=420)
    st.caption("Only bookmakers that your plan allowed in the last check are offered. Betclic is not covered by the source. That changes nothing for the "
               f"reading, which always uses {odds_source.REFERENCE_NAME}.")
    if book not in offered:
        st.warning(f"The stored bookmaker *{book}* was not allowed by the last check, so it is not asked for. Choose again and save.")
    wanted = st.toggle("Fetch closing lines in Daily Update", value=on, key="setting_closing_switch",
                       disabled=locked or not (checked.get("passed") or on))
    start = odds_step.start_date(entries)
    if start:
        st.caption(f"Closing lines count from NBA date **{start}**. This date was stored when the step was first switched on and never moves.")
    else:
        st.caption("When you switch it on for the first time, counting starts on the next NBA date, for My bets and for the reading on "
                   "Evaluation. That date is stored once and never moves.")
    if st.button("Save the closing lines settings", type="primary", icon=":material/save:", key="setting_closing_save", disabled=locked):
        try:
            changes = [market_store.setting_change(entries, odds_step.OWN_BOOK, chosen)] if chosen != book else []
            changes += odds_step.switch_changes(entries, wanted, ui.now()) if wanted != on else []
            market_store.save(market_store.store_path(current.data_dir), changes, now=ui.now())
        except (market_store.MarketError, OSError) as error:
            ui.errors_box("Nothing was saved", [str(error)])
        else:
            st.session_state["settings_notice"] = f"Saved. Daily Update {'fetches' if wanted else 'does not fetch'} closing lines."
            st.rerun()

def _tax_answers(used: list[str], set_now: pregame.Chosen) -> tuple[list[str], list[str]]:
    """One question for each bookmaker that I use or have answered for. The answers as they are stored: who takes tax and who
    does not. An open question is stored nowhere, and until it is answered 12% counts."""
    try:
        bets = bets_store.read(bets_store.bets_path(current.data_dir), read_only=current.demo)
    except bets_store.BetsError:
        bets = []
    lines = [pregame.book_name(str(entry.body.get("book") or "")) for entry in market_store.latest(entries, market_store.OWN).values()]
    asked = [*used, str(bets_store.setting(bets, "bookmaker", "") or ""), *sorted(set(lines)), *set_now.taxed, *set_now.untaxed]
    places = {name.casefold(): name for name in reversed(asked) if name and "pinnacle" not in name.casefold()}
    st.markdown("**Tax on your stake**")
    st.caption("Each line on My bets takes the tax of its bookmaker. While a question is open, 12% counts.")
    answers = {True: [], False: []}
    options = {True: "12% tax", False: "No tax"}
    for name in sorted(places.values(), key=str.casefold):
        answer = st.segmented_control(f"{name}{'' if set_now.tax_of(name) is not None else ': does it take tax?'}", list(options), format_func=options.get,
                                      default=set_now.tax_of(name), key=f"setting_pregame_tax_{name}", disabled=locked)
        if answer is not None and not (answer is False and name.casefold() == pregame.TAX_FREE.casefold()):
            answers[answer].append(name)
    return answers[True], answers[False]


with st.container(border=True):
    st.subheader("Lines before the games")
    st.markdown("A button on Inputs can fetch the lines and the exact odds of the evening from the same source. They fill empty fields; you save "
                "them. Choose **one** bookmaker for your lines and keep it. The page never takes the better of two for a pick: choosing "
                "after seeing the pick would spoil every later reading of your lines.")
    set_now, plans = pregame.chosen(entries), odds_step.plan_of(entries)
    if not plans:
        st.info("Run **Check Closing Line Source** on Operations first. It tests with one request each which bookmakers your plan allows, and "
                "only those are offered here.", icon=":material/key:")
    elif refused := [odds_source.OWN_BOOKS[slug] for slug, answer in plans.items() if answer == odds_step.REFUSED and slug in odds_source.OWN_BOOKS]:
        st.caption(f"Your plan does not allow {', '.join(refused)}.")
    names = {slug: name for slug, name in odds_step.own_books(entries).items() if slug and plans}
    left, right = st.columns(2)
    with left:
        mine = st.selectbox("My lines come from", ["", *names], index=["", *names].index(set_now.book), key="setting_pregame_book",
                            format_func=lambda slug: names.get(slug, "Typed by hand"), disabled=locked)
    with right:
        others = ["", *(slug for slug in names if slug != mine)]
        further = st.selectbox("Further bookmaker", others, index=others.index(set_now.further) if set_now.further in others else 0,
                               key=f"setting_pregame_further_{mine}", format_func=lambda slug: names.get(slug, "None"), disabled=locked,
                               help="Your other account. My bets then says where a bet has the better line or odds, and the tab Arbitrage "
                                    "compares both. It never changes which line is yours, and it costs one more request for each fetch.")
    hand = st.text_input("Where I bet when I type a line by hand", value=set_now.hand, max_chars=40, key="setting_pregame_hand", disabled=locked, width=420,
                         help="It is stored with each line that you type, so that Evaluation can describe your lines by bookmaker.").strip()
    taxed, untaxed = _tax_answers([hand, names.get(mine, ""), names.get(further, "")], set_now)
    if st.button("Save the settings for lines before the games", type="primary", icon=":material/save:", key="setting_pregame_save", disabled=locked):
        wanted_values = {pregame.BOOK: mine, pregame.FURTHER: further, pregame.HAND: hand or pregame.HAND_START, pregame.TAXED: taxed,
                         pregame.UNTAXED: untaxed}
        stored_values = {pregame.BOOK: set_now.book, pregame.FURTHER: set_now.further, pregame.HAND: set_now.hand, pregame.TAXED: list(set_now.taxed),
                         pregame.UNTAXED: list(set_now.untaxed)}
        try:
            market_store.save(market_store.store_path(current.data_dir), [market_store.setting_change(entries, name, value)
                              for name, value in wanted_values.items() if value != stored_values[name]], now=ui.now())
        except (market_store.MarketError, OSError) as error:
            ui.errors_box("Nothing was saved", [str(error)])
        else:
            st.session_state["settings_notice"] = ("Saved. " + (f"Your lines come from {names[mine]}." if mine else "You type your lines by hand."))
            st.rerun()


def _save_settings(wanted: Mapping[str, object], notice: str) -> None:
    """Save those settings of the market file that differ from what is stored."""
    try:
        market_store.save(market_store.store_path(current.data_dir), [market_store.setting_change(entries, name, value)
                          for name, value in wanted.items() if value != market_store.setting(entries, name)], now=ui.now())
    except (market_store.MarketError, OSError) as error:
        ui.errors_box("Nothing was saved", [str(error)])
        return
    st.session_state["settings_notice"] = notice
    st.rerun()


with st.container(border=True):
    st.subheader("Daily Update by itself")
    st.markdown("Windows can start Daily Update once a day. When the computer is off at that time, it starts once as soon as the computer is on "
                "again. The app creates no task: you run the commands below yourself, once. The switch decides whether the task does anything. A run by itself trains nothing, activates nothing and confirms "
                "nothing. A question waits for you at the top of Today.")
    was_on, was_at = auto_daily.switched_on(entries), auto_daily.start_time(entries)
    left, right = st.columns(2, vertical_alignment="bottom")
    with left:
        by_itself = st.toggle("Let the Windows task run Daily Update", value=was_on, key="setting_auto_switch", disabled=locked)
    with right:
        typed_time = st.text_input("Time in Poland", value=was_at, max_chars=5, key="setting_auto_time", disabled=locked, width=160,
                                   help="The task has its own time. After a change here create the task again with the new command.")
    for note in auto_daily.notes(current.data_dir, entries, ui.now()):
        st.caption(note.text)
    try:
        at, wrong = auto_daily.check_time(typed_time), ""
    except ValueError as error:
        at, wrong = was_at, str(error)
        st.warning(f"{wrong}.")
    with st.expander("Commands for PowerShell", icon=":material/terminal:"):
        st.caption("Open PowerShell from the Start menu, without administrator rights, and paste one block at a time. "
                   "To change the time, remove the task and create it again.")
        for title, command in auto_daily.commands("C:\\path\\to\\nba-win-estimator" if current.demo else str(runs.launcher_root()), at).items():
            st.markdown(f"**{title}**")
            st.code(command, language="powershell", wrap_lines=True)
    if st.button("Save Daily Update by itself", type="primary", icon=":material/save:", key="setting_auto_save", disabled=locked or bool(wrong)):
        _save_settings({auto_daily.SWITCH: by_itself, auto_daily.TIME: at} if by_itself or was_on or at != was_at else {},
                       f"Saved. Daily Update by itself is {f'on for {at}' if by_itself else 'off'}.")

with st.container(border=True):
    st.subheader("A second copy of the backup")
    st.markdown("Daily Update can copy the newest backup of operation **9 Backup Database** to a folder on another drive, at most once every "
                "7 days, and compares every checksum. It deletes nothing, there or here. Without the drive it says so and goes on.")
    folder = second_copy.folder_of(entries)
    typed_folder = st.text_input("Folder on another drive", value=folder, max_chars=240, key="setting_copy_folder", disabled=locked,
                                 placeholder="Empty: no second copy. Example: E:\\NBA backup")
    if folder and second_copy.same_drive(folder, current.data_dir):
        st.warning("This folder is on the same drive as the original. If the drive fails, both are lost.")
    held = market_store.latest(entries, market_store.STEP).get(second_copy.LAST)
    if held is not None:
        st.caption(f"Last copy: {held.body['backup']}, {held.body['at_utc'][:10]}, in {held.body['folder']}.")
    if st.button("Save the folder", type="primary", icon=":material/save:", key="setting_copy_save", disabled=locked):
        try:
            wanted_folder = second_copy.check_folder(typed_folder, current.data_dir)
        except second_copy.CopyError as error:
            ui.errors_box("Nothing was saved", [str(error)])
        else:
            _save_settings({second_copy.FOLDER: wanted_folder} if wanted_folder != folder else {},
                           f"Saved. The second copy goes to {wanted_folder}." if wanted_folder else "Saved. No second copy is made.")
