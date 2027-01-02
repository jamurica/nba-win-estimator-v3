"""The app entry script: page navigation and the sidebar. Run it with ``python -m nba_win_estimator.app``."""

from pathlib import Path

import streamlit as st

from nba_win_estimator import app_inputs, run_state
from nba_win_estimator.app import notes, runs, ui
from nba_win_estimator.app.paths import AppPaths

PAGES = Path(__file__).resolve().parent / "app_pages"
POLL_SECONDS = 2


def _page(name: str, title: str, icon: str, help_text: str, **options) -> st.Page:
    return st.Page(PAGES / f"{name}.py", title=title, icon=icon, help=help_text, **options)


def _minutes(run: dict) -> str:
    seconds = runs.elapsed_seconds(run)
    return "–" if seconds is None else f"{int(seconds // 60)} min {int(seconds % 60):02d} s"


def _last_run(current: AppPaths) -> None:
    recent = runs.recent_runs(current.data_dir, limit=1)
    if not recent:
        return
    run = recent[0]
    status = run.get("status") or "Unknown"
    result = runs.outcome(current.data_dir, run)
    text = f"**{run.get('label')}**: {status}" + (f", exit code {run['exit_code']}" if run.get("exit_code") else "")
    if status == runs.SUCCESS:
        st.success(text, icon=":material/check_circle:")
    else:
        st.error(text, icon=":material/error:")
    with st.expander("Last run", expanded=status != runs.SUCCESS):
        st.caption(f"Started {run.get('started_at_utc')} · {_minutes(run)}")
        for line in [*result["status_lines"], *result["error_lines"]]:
            st.caption(line)
        log = ui.table("operation_log")
        if log.rows:
            newest = max(log.rows, key=lambda row: row.get("completed_at_utc") or "")
            st.caption(f"Operation log: {newest.get('operation')} · {newest.get('status')} · {newest.get('message')}")


def run_panel(current: AppPaths) -> None:
    """Follow the running operation; when it ends, show its outcome and read the exports again."""
    run = runs.current_run(current.data_dir)
    outside = run_state.launcher_running(current.data_dir)

    @st.fragment(run_every=POLL_SECONDS if run or outside else None)
    def panel() -> None:
        run = runs.current_run(current.data_dir)
        outside = run_state.launcher_running(current.data_dir)
        if run is not None:
            st.session_state["watched_run"] = run.get("run_id") or True
            steps = run.get("steps") or []
            started = [step for step in steps if step.get("started_at_utc")]
            step = started[-1]["operation"] if started else None
            st.info(f"**{run.get('label') or 'An operation'}** is running · {_minutes(run)}"
                    + (f" · step {len(started)} of {len(steps)}: {step}" if step else ""),
                    icon=":material/hourglass_top:")
            tail = runs.log_tail(current.data_dir, run, 12)
            if tail:
                st.code(tail, language=None, wrap_lines=True)
            return
        if outside:
            st.session_state["watched_run"] = True
            st.warning(f"{runs.OUTSIDE}{runs.outside_operation(current.data_dir)}. The pages show the exports as "
                       "they are now.", icon=":material/hourglass_top:")
            return
        if st.session_state.pop("watched_run", None):
            st.cache_data.clear()
            st.rerun()  # The whole app reads the new exports, and the panel stops polling.
        _last_run(current)

    panel()


current = ui.paths()
st.set_page_config(page_title="NBA Win Estimator", layout="wide")
navigation = st.navigation({
    "View": [
        _page("today", "Today", ":material/today:", "Forecasts, fair odds, total lines and Q1 of one NBA date.",
              default=True),
        _page("matchups", "Matchups", ":material/compare_arrows:",
              "How a game should change both teams, the forecast of one player, and the chance of a blowout."),
        _page("summary", "Summary", ":material/account_balance_wallet:",
              "What the picks would have earned, the strategies and tonight's bets."),
        _page("my_bets", "My bets", ":material/receipt_long:",
              "Tonight's proposal, the coupons you really placed and your balance."),
        _page("journal", "Journal", ":material/menu_book:", "Every issued forecast and its result."),
        _page("evaluation", "Evaluation", ":material/analytics:",
              "Settled lines, closing line value, calibration, model comparison, your own views and the historical replay."),
        _page("models", "Models", ":material/model_training:", "The model registry and the promotion gates."),
        _page("teams", "Teams", ":material/groups:", "Elo ratings by date."),
        _page("season", "Season in View", ":material/calendar_month:",
              "The rest of the season simulated: expected records, places, the playoffs and the title."),
        _page("status", "Data status", ":material/monitor_heart:",
              "The last operations, freshness, exports, journal, backups and the input source."),
    ],
    "Enter": [
        _page("inputs", "Inputs", ":material/edit_note:",
              "Total lines, missing-core flags and Q1 lines for today and tomorrow."),
        _page("my_view", "My view", ":material/psychology:",
              "What you think of a game before it starts, also when you do not bet."),
        _page("results", "Results", ":material/scoreboard:", "Manual final scores and open result conflicts."),
        _page("settings", "Settings", ":material/tune:", "Training, pricing and Q1 gate settings."),
    ],
    "Run": [
        _page("operations", "Operations", ":material/play_circle:", "Start launcher operations and follow runs."),
    ],
}, expanded=True)  # Otherwise Streamlit folds the last pages away from the thirteenth page on.
with st.sidebar:
    st.caption("Demo data" if current.demo else f"Data directory: `{current.data_dir}`")
    if run_started := st.session_state.pop("run_started", None):
        st.toast(f"Started {run_started}. The sidebar follows the run.", icon=":material/play_circle:")
    if not current.demo:
        run_panel(current)
    state = ui.input_state(current)
    if state.source is None:
        st.error(state.error, icon=":material/error:")
    else:
        st.caption(notes.APP_SOURCE_TEXT if state.source == app_inputs.APP else notes.READ_ONLY_TEXT)
navigation.run()
