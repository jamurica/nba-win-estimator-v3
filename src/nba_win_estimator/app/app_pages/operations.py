"""Operations: every launcher operation, started from the app as a detached run.

Operations that only read or import start on one click. Training, fitting, a forced refresh and a conflict
resolution open a step where the values are entered and the start is explicit. Full Data Refresh and the two model
changes need a typed word; Python checks it again before anything changes. Every value is validated before the run
starts, and a second run is refused while one is running.
"""

from datetime import timedelta

import streamlit as st

from nba_win_estimator import app_inputs
from nba_win_estimator.app import evening, notes, runs, ui
from nba_win_estimator.app.dates import newest_first
from nba_win_estimator.control_panel import CURRENT_OUTPUT, OPERATIONS
from nba_win_estimator.members import DEFAULT_RECIPE, RECIPES
from nba_win_estimator.source_state import estimate_full_requests, read_catalogue
from nba_win_estimator.training_games import SEASON_RULE

DIRECT = {
    "Imports": ("market", "q1"),
    "Evaluations": ("evaluate", "evaluate-ensemble", "evaluate-q1"),
    "Maintenance": ("rebuild", "backup", "key", "odds-check"),
}
EXPLICIT = ("train", "train-ensemble", "fit-q1", "train-q1", "force", "resolve")
TYPED = ("full", "model", "model-q1")
ICONS = {"daily": ":material/today:", "manual": ":material/scoreboard:", "market": ":material/upload:",
         "q1": ":material/upload:", "evaluate": ":material/analytics:", "evaluate-ensemble": ":material/analytics:",
         "evaluate-q1": ":material/analytics:", "rebuild": ":material/build:", "backup": ":material/backup:",
         "key": ":material/key:", "odds-check": ":material/price_check:", "train": ":material/model_training:",
         "train-ensemble": ":material/model_training:", "fit-q1": ":material/model_training:",
         "train-q1": ":material/model_training:", "force": ":material/sync:", "resolve": ":material/rule:",
         "full": ":material/warning:", "model": ":material/swap_horiz:", "model-q1": ":material/swap_horiz:"}
DESCRIPTIONS = {
    "daily": "Reads the schedule and new results, settles finished games and issues today's or tomorrow's forecasts.",
    "manual": "Records the scores saved on the Results page.",
    "market": "Records the total lines saved on the Inputs page.",
    "q1": "Records the flags and Q1 lines saved on the Inputs page.",
    "evaluate": "Runs the offline study of rating variants and refit rules on past seasons. No page shows it, and no model "
                "changes.",
    "evaluate-ensemble": "Compares the ensemble with its member models on settled games.",
    "evaluate-q1": "Runs the Q1 promotion gate with the gate settings.",
    "rebuild": "Rebuilds the team ratings from the verified results.",
    "backup": "Saves a verified copy of the journal, the models and your inputs (data/inputs) with checksums in "
              "a new folder under data/backups. It does not copy the API cache or the box scores.",
    "key": "Checks only that the BALLDONTLIE API key is set. It sends no request, so it cannot tell whether the "
           "key works.",
    "odds-check": "Asks the source of the closing lines about finished games and says in plain words "
                  "what it has, and with one request for each bookmaker which ones your plan allows: Settings offers only "
                  "those. It writes nothing to the journal. It must pass before Settings can switch the closing lines on.",
    "train": "Trains a new candidate model with the training settings. It never becomes active by itself.",
    "train-ensemble": "Trains a new ensemble and registers it as the Candidate. It can take a long time and never "
                      "becomes active by itself.",
    "fit-q1": "Fits the Q1 model on the stored Q1 history. First it replays the ensemble on the results it was trained "
              "on.",
    "train-q1": "Trains a Q1 Challenger. It never becomes active by itself.",
    "force": "Downloads the results of a date range again from the API.",
    "resolve": "Settles an open result conflict with the score of the source you choose.",
    "full": "Downloads every supported season again from the API.",
    "model": "Makes another registered model the active Champion, activates an ensemble Candidate whose gate "
             "passed, or rolls back.",
    "model-q1": "Makes the Q1 Challenger the active Q1 model, or rolls back.",
}


def _title(operation: str) -> str:
    return OPERATIONS[operation]


def _start(steps: list[runs.Step], label: str) -> None:
    problems = ui.start_job(ui.paths(), steps, label)
    if problems:
        ui.errors_box(f"{label} did not start", problems)
    else:
        st.rerun()


def _reason(key: str, *, required: bool) -> str:
    text = st.text_area("Reason" if required else "Reason (optional)", key=key, max_chars=app_inputs.REASON_LIMIT,
                        help="Recorded with the operation in the journal and the registry.")
    return (text or "").strip()


def _rows(key: str) -> list[dict]:
    table = ui.table(key)
    return table.rows if ui.available(table, quiet=True) else []


def _active(value: object) -> bool:
    return str(value) in ("1", "True", "true")


def _bullets(lines) -> str:
    return "\n".join(f"- {line}" for line in lines)


def _training_step(current, values: dict[str, str]) -> bool:
    """What a training started now would use, leave out and replace. True when nothing here stops the start."""
    st.caption(SEASON_RULE)
    if current.demo:
        return False
    check, problem = ui.training_preview(current)
    if check is None:
        st.warning(f"The last date of the training data cannot be shown: {problem}. The operation checks it again and "
                   "says why when it stops.")
        return True
    st.markdown(f"**Training data through {check.span.through}**")
    window = app_inputs.load_settings(current.data_dir)["training"]
    if window.get("window") == "Rolling":
        st.warning(f"The Settings page says Rolling, {window.get('rolling_seasons') or 4} seasons. This training follows it "
                   "too. An Expanding window uses every season since 2018–19.", title="Rolling window")
    if check.span.waiting:
        st.warning(f"{check.span.reason}\n\n{_bullets(check.span.waiting)}\n\nRun Daily Update first. Settle what is "
                   "left on the Results page, or with Resolve Result Conflict.", title="The training stops early")
        with st.expander(f"Finished games left out: {len(check.span.left_out)}", expanded=len(check.span.left_out) <= 10):
            st.markdown(_bullets(check.span.left_out) or "None.")
    if check.refused:
        st.error(check.refused, title="No other Candidate in this season")
        return False
    if check.replaces:
        ask = " Enter the technical reason below." if check.technical else ""
        st.warning(f"{check.replaces}.{ask}", title="This replaces a Candidate")
        if check.technical and not values.get("reason"):
            return False
    if check.code:
        if not st.checkbox("I have read this and want to train now", key=f"dialog_accept_{check.code}"):
            return False
        values["accept"] = check.code
    return True


def _corrected_step(current, values: dict[str, str]) -> None:
    """The corrected games the last Q1 fit stopped with, to be confirmed for the next one."""
    asked = app_inputs.open_confirmation(current.data_dir, "fit-q1")
    if asked:
        st.warning(f"{_bullets(asked['lines'])}\n\nThe ensemble stays as it was trained. The Q1 model is fitted on the "
                   "results of today.", title="Results were corrected after the training")
        if st.checkbox("I confirm these corrected games", key=f"dialog_accept_{asked['code']}"):
            values["accept"] = asked["code"]
        st.caption("Without the tick the operation compares the results again and stops with the present list.")


@st.dialog("Start an operation", width="large")
def operation_dialog(operation: str) -> None:
    current = ui.paths()
    state = ui.input_state(current)
    st.subheader(_title(operation))
    st.write(DESCRIPTIONS[operation])
    if not state.writable:
        st.warning(state.blocked)
    values: dict[str, str] = {}
    step_options: dict = {}
    ready = state.writable
    word = app_inputs.CONFIRMATION_WORDS.get(operation)

    if operation in ("train", "train-ensemble", "fit-q1", "train-q1"):
        if operation in runs.OFFLINE_OPERATIONS:
            step_options["offline"] = st.checkbox("Offline", key=f"dialog_offline_{operation}",
                                                  help="Use the stored data only; no API request is made.")
        if operation == "train-ensemble":
            values["recipe"] = st.radio("Recipe", tuple(RECIPES), format_func=notes.RECIPE_LABELS.get,
                                        index=tuple(RECIPES).index(DEFAULT_RECIPE), key="dialog_recipe")
            st.caption(notes.RECIPE_TEXT)
        below = st.container()
        reason = _reason(f"dialog_reason_{operation}", required=False)
        if reason:
            values["reason"] = reason
        with below:
            if operation == "train-ensemble":
                ready = _training_step(current, values) and ready
            elif operation == "fit-q1":
                _corrected_step(current, values)
    elif operation == "force":
        today = ui.league_today()
        left, right = st.columns(2)
        start = left.date_input("Start date", value=today - timedelta(days=1), max_value=today, key="dialog_start")
        end = right.date_input("End date", value=today, max_value=today, key="dialog_end")
        values = {"refresh_start": start.isoformat() if start else "", "refresh_end": end.isoformat() if end else ""}
    elif operation == "resolve":
        conflicts = [("full", row) for row in newest_first(_rows("result_conflicts")) if row.get("conflict_id")]
        conflicts += [("q1", row) for row in _rows("q1_results") if row.get("conflict_id")]
        if not conflicts:
            st.info("No result conflict is open.")
            ready = False
        else:
            def label(item: tuple[str, dict]) -> str:
                target, row = item
                if target == "full":
                    return (f"Full game · {row.get('away_team_id')} @ {row.get('home_team_id')} {row.get('game_date')}"
                            f" · API {row.get('api_home_score')}–{row.get('api_away_score')}, manual "
                            f"{row.get('manual_home_score')}–{row.get('manual_away_score')}")
                return (f"Q1 · {row.get('matchup')} {row.get('game_date')} · BALLDONTLIE "
                        f"{row.get('balldontlie_home_q1')}–{row.get('balldontlie_away_q1')}, ESPN "
                        f"{row.get('espn_home_q1')}–{row.get('espn_away_q1')}")

            target, row = st.selectbox("Conflict", conflicts, format_func=label, key="dialog_conflict")
            preferences = app_inputs.FULL_PREFERENCES if target == "full" else app_inputs.Q1_PREFERENCES
            preference = st.radio("Keep the score of", preferences, horizontal=True, key=f"dialog_pref_{target}",
                                  format_func=lambda value: {"api": "the API", "manual": "the manual entry"}.get(
                                      value, value))
            values = {"target": target, "conflict_id": row["conflict_id"], "conflict_preference": preference,
                      "reason": _reason("dialog_reason_resolve", required=True)}
    elif operation == "full":
        try:
            estimate = estimate_full_requests(read_catalogue(current.data_dir, current.data_dir / CURRENT_OUTPUT),
                                              ui.league_today())
            st.warning(f"Estimated BALLDONTLIE requests: **{estimate}**. At 15-second spacing allow roughly "
                       f"**{estimate / 4:.0f} minutes**.", title="Long download")
        except (OSError, ValueError) as error:
            st.warning(f"The request estimate is not available: {error}")
    elif operation in ("model", "model-q1"):
        registry = _rows("model_registry" if operation == "model" else "q1_model_registry")
        rollback = app_inputs.FULL_ROLLBACK if operation == "model" else app_inputs.Q1_ROLLBACK
        active = [row["model_version"] for row in registry if _active(row.get("is_active"))]
        gated = {version for row in _rows("ensemble_gate") if operation == "model"
                 for version in (row.get("active_model_version"), row.get("candidate_model_version")) if version}
        ensembles = {row["model_version"]: row.get("status") for row in registry
                     if str(row.get("model_version") or "").startswith("v40-ensemble-")
                     or row.get("model_version") in gated}
        # An ensemble is offered only while its gate passed, or as the first one; the operation checks it again.
        choices = [row["model_version"] for row in registry
                   if row.get("model_version") and not _active(row.get("is_active"))
                   and (row.get("status") in app_inputs.ENSEMBLE_READY if row["model_version"] in ensembles
                        else row.get("status") != "Active ensemble")] + list(rollback)
        waiting = [f"{version} ({status})" for version, status in ensembles.items()
                   if status not in ("Active ensemble", *app_inputs.ENSEMBLE_READY) and operation == "model"
                   and version in gated]
        live = [version for version, status in ensembles.items() if status == "Active ensemble"]
        st.caption(f"Active now: {', '.join(active) or 'none recorded'}."
                   + (f" Active ensemble: {', '.join(live)}." if operation == "model" and live else ""))
        if waiting:
            st.caption(f"Not offered: {', '.join(waiting)}. Only a Candidate whose gate passed can be activated.")
        model = st.selectbox("Model", choices, key=f"dialog_model_{operation}")
        if operation == "model" and model in ensembles:
            gate = [row for row in _rows("ensemble_gate") if row.get("candidate_model_version") == model]
            columns = {"state": "State", "verdict": "Verdict", "common_games": "Common games",
                       "needed_games": "Needed", "nba_dates": "NBA dates", "needed_dates": "Needed dates",
                       "log_loss_upper": "Log-loss upper bound", "total_mae_upper": "Total-MAE upper bound",
                       "candidate_log_loss": "Candidate log loss", "elo_log_loss": "Elo log loss",
                       "q1_ready": "Q1 ready", "reasons": "Reasons", "evaluated_at_utc": "Evaluated UTC"}
        elif operation == "model":
            gate = [row for row in _rows("promotion_gate") if row.get("model_version") == model]
            columns = {"paired_games": "Paired games", "minimum_games": "Minimum", "passed": "Passed",
                       "reasons": "Reasons", "champion_log_loss": "Champion log loss",
                       "candidate_log_loss": "Candidate log loss", "evaluated_at_utc": "Evaluated UTC"}
        else:
            gate = [row for row in _rows("q1_promotion") if row.get("challenger_model_version") == model]
            columns = {"target": "Target", "games": "Games", "min_games": "Minimum", "challenger_mae": "Challenger MAE",
                       "active_mae": "Active MAE", "ci_low": "CI low", "ci_high": "CI high",
                       "gate_status": "Gate", "reasons": "Reasons", "as_of_utc": "As of UTC"}
        if model in rollback:
            st.caption("A rollback returns to the previous active model; the gate does not apply.")
            if model.startswith("ROLLBACK SHADOW"):
                st.caption(notes.ENSEMBLE_ROLLBACK_NOTE)
        elif model in ensembles and operation == "model":
            if gate and gate[0].get("verdict") == "Pass":
                st.caption("The gate passed. Activation makes this Candidate the Active ensemble for future "
                           "forecasts; it needs a Q1 model fitted on its base (16 Fit Q1 Model).")
            elif ensembles[model] == "First ensemble":
                st.info("No ensemble was ever active here, so there is nothing to compare this one with and no gate runs. "
                        "It becomes the Active ensemble when you confirm. It needs a Q1 model fitted on its base first "
                        "(16 Fit Q1 Model). Every later ensemble has to pass the gate.")
            else:
                st.info("Only a Candidate whose gate passed can be activated; the operation refuses any other "
                        "ensemble.")
            if gate:
                ui.show(gate, columns, key="dialog_gate_ensemble")
        elif gate:
            st.caption("Promotion gate evidence from the last evaluation. The operation applies the gate again.")
            ui.show(gate, columns, key=f"dialog_gate_{operation}")
        else:
            st.info("No promotion gate evidence for this model yet. Run the evaluation first; the operation refuses "
                    "a model that has not passed the gate.")
        values = {"model_id": model or "", "reason": _reason(f"dialog_reason_{operation}", required=True)}

    if operation in ("model", "model-q1", "resolve") and not values.get("reason"):
        ready = False
    if word:
        typed = st.text_input(f"Type {word} to confirm", key=f"dialog_word_{operation}", max_chars=20)
        ready = ready and typed.strip() == word
    request = None
    if operation in app_inputs.REQUEST_FIELDS and (values or operation in runs.REQUEST_OPERATIONS):
        request = {"operation": operation, "values": values, **({"confirmation": word} if word else {})}
    if st.button(f"Start {_title(operation)}", type="primary", disabled=not ready, icon=ICONS[operation],
                 key=f"dialog_start_{operation}"):
        _start([runs.Step(operation, request=request, values=values, **step_options)], _title(operation))


current = ui.page_header("Operations", "Every launcher operation. A run continues when the page is closed; the "
                                       "sidebar follows it.")
state = ui.input_state(current)
ui.input_banner(state)
ui.leftovers_box(current)
evening.box(current)
disabled = not state.writable

st.subheader("Daily")
today = ui.league_today()
with st.container(horizontal=True, vertical_alignment="bottom"):
    day = st.selectbox("NBA date", [today.isoformat(), (today + timedelta(days=1)).isoformat()],
                       format_func=lambda value: f"{value} ({'today' if value == today.isoformat() else 'tomorrow'})",
                       key="operations_day", disabled=disabled, width=260)
    if st.button(_title("daily"), type="primary", icon=ICONS["daily"], disabled=disabled,
                 help=DESCRIPTIONS["daily"]):
        _start([runs.Step("daily", game_date=day)], _title("daily"))
    if st.button("Import now", icon=":material/upload:", disabled=disabled,
                 help="Import Market Lines, then Import Q1 Inputs, as one run."):
        _start([runs.Step("market"), runs.Step("q1")], "Import now")
    if st.button(_title("manual"), icon=ICONS["manual"], disabled=disabled, help=DESCRIPTIONS["manual"]):
        _start([runs.Step("manual")], _title("manual"))

for group, operations in DIRECT.items():
    st.subheader(group)
    with st.container(horizontal=True):
        for operation in operations:
            if st.button(_title(operation), icon=ICONS[operation], disabled=disabled, help=DESCRIPTIONS[operation],
                         key=f"direct_{operation}"):
                _start([runs.Step(operation)], _title(operation))

st.subheader("Training and corrections")
st.caption("These open a step where you enter the values and start the run.")
with st.container(horizontal=True):
    for operation in EXPLICIT:
        st.button(_title(operation), icon=ICONS[operation], disabled=disabled, help=DESCRIPTIONS[operation],
                  key=f"open_{operation}", on_click=operation_dialog, args=(operation,))

st.subheader("Typed confirmation")
st.caption("Full Data Refresh needs FULL typed; the model changes need CONFIRM. Python checks the word again.")
with st.container(horizontal=True):
    for operation in TYPED:
        st.button(_title(operation), icon=ICONS[operation], disabled=disabled, help=DESCRIPTIONS[operation],
                  key=f"open_{operation}", on_click=operation_dialog, args=(operation,))

st.subheader("Recent runs")
recent = [] if current.demo else runs.recent_runs(current.data_dir, limit=20)
if not recent:
    st.caption("No run has been started from the app yet.")
else:
    for run in recent:
        seconds = runs.elapsed_seconds(run)
        run["elapsed"] = None if seconds is None else round(seconds / 60, 1)
        run["operations"] = " → ".join(step.get("operation", "") for step in run.get("steps") or [])
    ui.show(recent, {"started_at_utc": "Started UTC", "label": "Run", "operations": "Operations",
                     "status": "Status", "exit_code": "Exit code", "elapsed": "Minutes",
                     "run_id": "Run ID"},
            formats={"elapsed": "%.1f"}, key="operations_runs")
    chosen = st.selectbox("Log of run", recent, key="operations_log",
                          format_func=lambda run: f"{run.get('started_at_utc')} · {run.get('label')} · "
                                                  f"{run.get('status')}")
    if chosen:
        st.code(runs.log_tail(current.data_dir, chosen, 400) or "(empty log)", language=None)
        st.caption(f"Full log: data/app/runs/{chosen.get('run_id')}/output.log")
