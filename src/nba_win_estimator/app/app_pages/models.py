"""Models: the full-game and Q1 registries, their promotion gates and training readiness."""

import streamlit as st

from nba_win_estimator.app import data, notes, ui
from nba_win_estimator.members import listed_members, recipe_label

current = ui.page_header("Models", "The Champion issues the production forecast; Challengers and the Active "
                                   "ensemble run in the shadow, and an ensemble Candidate is journaled beside them "
                                   "until its gate verdict. Change Active Model and Change Active Q1 Model change the "
                                   "active models.")
full, q1 = st.tabs(["Full game", "Q1"])

with full:
    registry = ui.table("model_registry")
    recipes: dict[str, str] = {}
    if ui.available(registry):
        recipes = {row.get("model_version") or "": recipe_label(listed_members(row.get("features")))
                   for row in registry.rows}
        ui.show([{**row, "recipe": recipes[row.get("model_version") or ""]} for row in registry.rows], {
            "model_version": "Model", "status": "Status", "is_active": "Active", "recipe": "Ensemble recipe",
            "trained_at_utc": "Trained UTC",
            "training_start": "Training start", "training_end": "Training end", "observations": "Games",
            "elo_variant": "Elo", "validation_log_loss": "Validation log loss", "validation_brier": "Validation Brier",
            "reason": "Reason",
        }, formats={"validation_log_loss": "%.4f", "validation_brier": "%.4f"}, key="models_registry")
    st.subheader("Ensemble gate")
    ensemble = ui.table("ensemble_gate")
    if ui.available(ensemble, quiet=ensemble.state == data.MISSING) and ensemble.rows:
        row = ensemble.rows[0]
        state, verdict = row.get("state") or "–", row.get("verdict") or "–"
        def version(column: str) -> str:
            name = row.get(column) or ""
            return f"`{name or '–'}`" + (f" ({recipes[name]})" if recipes.get(name) else "")

        st.markdown(f"**Active ensemble:** {version('active_model_version')} · "
                    f"**Candidate:** {version('candidate_model_version')}")
        cols = st.columns(4)
        cols[0].metric("State", state)
        cols[1].metric("Common games", f"{row.get('common_games') or 0} / {row.get('needed_games') or '–'}")
        cols[2].metric("NBA dates", f"{row.get('nba_dates') or 0} / {row.get('needed_dates') or '–'}")
        cols[3].metric("Verdict", verdict)
        if verdict == "Pass":
            st.success(f"**Gate passed.** The Candidate is Eligible: 8 Change Active Model can activate it"
                       f"{'' if str(row.get('q1_ready')) == '1' else ' once 16 Fit Q1 Model has fitted Q1 on its base'}.",
                       icon=":material/check_circle:")
        elif state == "No longer valid":
            st.warning(f"**{row.get('reasons') or 'Pass no longer valid: the Active ensemble changed.'}** "
                       "The Active ensemble stays.", icon=":material/block:")
        elif verdict == "Fail":
            st.warning(f"**Gate failed.** {row.get('reasons') or ''} The Active ensemble stays.",
                       icon=":material/block:")
        elif state == "No Candidate":
            st.info("No Candidate. 12 Train Ensemble Candidate registers one.", icon=":material/info:")
        elif state == "First ensemble":
            st.info(f"**The first ensemble.** {row.get('reasons') or ''}.", icon=":material/info:")
        else:
            st.info(f"**{state}.** {verdict}: the Candidate is journaled beside the Active and judged once its "
                    "sample is complete.", icon=":material/hourglass_top:")
            if row.get("reasons"):
                st.warning(f"**The last update did not journal the Candidate.** {row['reasons']}",
                           icon=":material/warning:")
        ui.show(ensemble.rows, {
            "active_model_version": "Active ensemble", "candidate_model_version": "Candidate", "state": "State",
            "verdict": "Verdict", "common_games": "Common games", "needed_games": "Needed",
            "nba_dates": "NBA dates", "needed_dates": "Needed dates", "dropped_games": "Dropped",
            "stale_games": "Stale", "pending_games": "Pending", "first_game_date": "From",
            "last_game_date": "To", "sample_end_date": "Sample ends", "gate_start_utc": "Counting since UTC",
            "log_loss_difference": "Log-loss difference", "log_loss_upper": "Upper bound",
            "log_loss_limit": "Limit", "total_mae_difference": "Total-MAE difference",
            "total_mae_upper": "Upper bound (MAE)", "total_mae_limit": "Limit (MAE)",
            "candidate_log_loss": "Candidate log loss", "elo_log_loss": "Elo log loss", "q1_ready": "Q1 ready",
            "reasons": "Reasons", "evaluated_at_utc": "Evaluated UTC",
        }, formats={"log_loss_difference": "%+.4f", "log_loss_upper": "%+.4f", "log_loss_limit": "%.3f",
                    "total_mae_difference": "%+.2f", "total_mae_upper": "%+.2f", "total_mae_limit": "%.2f",
                    "candidate_log_loss": "%.4f", "elo_log_loss": "%.4f"}, key="models_ensemble_gate")
        st.caption("Written by Daily Update: after 8 Change Active Model or 16 Fit Q1 Model this box shows the new state "
                   "from the next one on.")
        st.caption(notes.ENSEMBLE_GATE_TEXT)
    elif ensemble.state == data.MISSING:
        st.caption("The ensemble gate appears after the next Daily Update.")
    st.subheader("Promotion gate")
    gate = ui.table("promotion_gate")
    if ui.available(gate, quiet=gate.state == data.MISSING):
        ui.show(gate.rows, {
            "model_version": "Candidate", "champion_version": "Against", "paired_games": "Common games",
            "minimum_games": "Required", "passed": "Passes", "reasons": "Why not", "candidate_log_loss":
            "Candidate log loss", "champion_log_loss": "Champion log loss", "elo_log_loss": "Elo log loss",
            "candidate_brier": "Candidate Brier", "champion_brier": "Champion Brier",
            "candidate_margin_mae": "Candidate margin MAE", "champion_margin_mae": "Champion margin MAE",
            "evaluated_at_utc": "Evaluated UTC",
        }, formats={"candidate_log_loss": "%.4f", "champion_log_loss": "%.4f", "elo_log_loss": "%.4f",
                    "candidate_brier": "%.4f", "champion_brier": "%.4f", "candidate_margin_mae": "%.2f",
                    "champion_margin_mae": "%.2f"}, key="models_gate")
        st.caption("A candidate needs at least 100 common prospective games, both outcomes, a log loss that beats the "
                   "Champion by 0.001 and matches Elo, and no Brier, ECE or MAE worsening beyond the limits.")
    elif gate.state == data.MISSING:
        st.caption("The gate appears after the next Daily Update or model operation.")
    readiness = data.read_json(current.export("learning_status.json"))
    if readiness:
        st.subheader("Training readiness")
        cols = st.columns(4)
        cols[0].metric("New settled forecasts", readiness.get("new_settlements", "–"))
        cols[1].metric("Review after", readiness.get("review_after", "–"))
        cols[2].metric("Train after", readiness.get("train_after", "–"))
        cols[3].metric("Training cutoff", readiness.get("training_cutoff") or "–")
        if readiness.get("training_due"):
            st.warning("Training is due.")
        elif readiness.get("review_due"):
            st.info("A review is due.")
    st.subheader("Drift warnings")
    drift = ui.table("drift_warnings")
    if ui.available(drift, quiet=drift.state == data.MISSING):
        for row in drift.rows:
            state = row.get("state") or "–"
            text = f"**{row.get('check')}: {state}.** {row.get('explanation') or ''}"
            if state == "Warning":
                st.warning(text, icon=":material/warning:")
            else:
                st.info(text, icon=":material/monitoring:")
            if row.get("note"):
                st.info(f"**{row.get('check')}: note.** {row['note']}", icon=":material/info:")
        ui.show(drift.rows, {
            "check": "Check", "state": "State", "value": "Value", "limit": "Limit", "games": "Games",
            "needed": "Needed", "first_game": "From", "last_game": "To", "model_version": "Ensemble version",
            "reference": "Reference",
        }, formats={"value": "%.4f", "limit": "%.4f", "games": ui.COUNT, "needed": ui.COUNT}, key="models_drift")
        st.caption(notes.DRIFT_TEXT)
    elif drift.state == data.MISSING:
        st.caption("Drift warnings appear after the next Daily Update.")

with q1:
    registry = ui.table("q1_model_registry")
    if ui.available(registry):
        ui.show(registry.rows, {
            "model_version": "Model", "kind": "Kind", "status": "Status", "is_active": "Active",
            "trained_at_utc": "Trained UTC", "training_start": "Training start", "training_end": "Training end",
            "games": "Games", "alpha": "Alpha", "reason": "Reason",
        }, key="models_q1_registry")
    promotion = ui.table("q1_promotion")
    if ui.available(promotion, quiet=True):
        st.subheader("Q1 promotion gate")
        ui.show(promotion.rows, {column: column.replace("_", " ").capitalize() for column in promotion.header},
                key="models_q1_gate")
