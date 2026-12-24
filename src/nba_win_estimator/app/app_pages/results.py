"""Results: manual final scores for games the API has not settled or where the sources disagree.

Save checks every score with the manual import's rules and writes data/inputs/results.json; clearing both scores of
a row removes it. Import Manual Results on the Operations page records them, and Daily Update reads them too.
"""

import math

import pandas as pd
import streamlit as st

from nba_win_estimator import app_inputs
from nba_win_estimator.app import runs, ui
from nba_win_estimator.app.dates import newest_first
from nba_win_estimator.forecast_ledger import MANUAL_MAX_SCORE

READ_ONLY = ("NBA date", "Game", "Tipoff UTC", "Status", "Recorded score", "Source", "Conflict", "Issue")


def _score(value: object) -> int | float | None:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if math.isnan(number):
        return None
    return int(number) if number.is_integer() else number


def _true(value: object) -> bool:
    return str(value).strip().lower() in ("1", "true", "yes")


current = ui.page_header("Results", "Final scores you enter for games the API has not settled, or where the API and "
                                    "a saved score disagree.")
state = ui.input_state(current)
ui.input_banner(state)
if notice := st.session_state.pop("results_notice", None):
    st.success(notice, icon=":material/check_circle:")

fixtures = app_inputs.read_fixtures(current.data_dir)
try:
    saved = app_inputs.load_results(current.data_dir)
except ValueError as error:
    st.error(f"The saved scores could not be read: {error}")
    saved = {}
issues: dict[str, list[str]] = {}
manual_issues = ui.table("manual_issues")
if ui.available(manual_issues, quiet=True):
    for row in manual_issues.rows:
        if row.get("fixture_key") and row.get("message"):
            issues.setdefault(row["fixture_key"], []).append(row["message"])

queue = newest_first(sorted((row for key, row in fixtures.results.items() if _true(row.get("can_report"))
                             or row.get("conflict_id") or key in saved or key in issues),
                            key=lambda row: (row.get("tipoff_utc") or "", row["fixture_key"])))
orphans = [row for key, row in saved.items() if key not in fixtures.results]
if not queue:
    st.info("No game needs a manual score now. Games appear here when the API has not settled them after tipoff "
            "or when a result conflict is open.")
else:
    version = st.session_state.setdefault("results_version", 0)
    key = f"results_{version}"
    frame = pd.DataFrame([{
        "NBA date": row.get("game_date"), "Game": f"{row.get('away_team_id')} @ {row.get('home_team_id')}",
        "Tipoff UTC": (row.get("tipoff_utc") or "").replace("T", " ")[:16],
        "Home score": _score((saved.get(row["fixture_key"]) or {}).get("home_score")),
        "Away score": _score((saved.get(row["fixture_key"]) or {}).get("away_score")),
        "Status": row.get("result_status"),
        "Recorded score": (f"{row['actual_home_score']}–{row['actual_away_score']}"
                           if row.get("actual_home_score") and row.get("actual_away_score") else ""),
        "Source": row.get("result_source"), "Conflict": row.get("conflict_id"),
        "Issue": "; ".join(issues.get(row["fixture_key"], [])),
    } for row in queue], index=[row["fixture_key"] for row in queue])  # Typed scores follow the games.
    for column in ("Home score", "Away score"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    score = st.column_config.NumberColumn(min_value=0, max_value=MANUAL_MAX_SCORE, step=1, format="%d")
    edited = st.data_editor(frame, key=key, hide_index=True, num_rows="fixed", width="stretch",
                            column_config={"Home score": score, "Away score": score,
                                           "Recorded score": st.column_config.TextColumn(help="Home–away")},
                            disabled=True if not state.writable else list(READ_ONLY))
    unsaved = bool((st.session_state.get(key) or {}).get("edited_rows"))
    with st.container(horizontal=True):
        save = st.button("Save", type="primary", icon=":material/save:", disabled=not state.writable or not unsaved)
        start = st.button("Import Manual Results", icon=":material/upload:", disabled=not state.writable or unsaved,
                          help="Save the changes first." if unsaved else "Runs Import Manual Results now.")
    if save:
        rows = [{**{name: queued.get(name) for name in app_inputs.RESULT_IDENTITY}, "fixture_key": queued["fixture_key"],
                 "home_score": _score(row["Home score"]), "away_score": _score(row["Away score"])}
                for queued, (_, row) in zip(queue, edited.iterrows(), strict=True)]
        try:
            record = app_inputs.save_results(current.data_dir, rows, fixtures=fixtures)
        except app_inputs.InputError as error:
            ui.errors_box("Nothing was saved", error.errors)
        else:
            st.session_state["results_version"] = version + 1
            st.session_state["results_notice"] = (f"Saved {len(record['results'])} scores. Import Manual Results "
                                                  "records them; Daily Update reads them as well.")
            st.rerun()
    if start:
        problems = ui.start_job(current, [runs.Step("manual")], "Import Manual Results")
        if problems:
            ui.errors_box("Import Manual Results did not start", problems)
        else:
            st.rerun()
    st.caption(f"Enter whole scores from 0 to {MANUAL_MAX_SCORE}; a tie is refused. Clear both scores of a row to "
               "remove it. Open conflicts are settled with Resolve Result Conflict on the Operations page.")
if orphans:
    st.warning(f"{len(orphans)} saved scores belong to games the results queue no longer lists. They are not "
               "submitted, and the next save removes them: "
               + ", ".join(f"{row.get('away_team_id')} @ {row.get('home_team_id')} ({row.get('game_date')})"
                           for row in orphans), title="Saved scores outside the queue")
