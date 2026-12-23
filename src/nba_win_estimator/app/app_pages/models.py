"""Models: the full-game and Q1 registries, their promotion gates and training readiness."""

import streamlit as st

from nba_win_estimator.app import data, notes, ui

current = ui.page_header("Models", "The Champion issues the production forecast; Challengers and the ensemble are "
                                   "evaluated in the shadow. Change Active Model and Change Active Q1 Model change "
                                   "the active model.")
full, q1 = st.tabs(["Full game", "Q1"])

with full:
    registry = ui.table("model_registry")
    if ui.available(registry):
        ui.show(registry.rows, {
            "model_version": "Model", "status": "Status", "is_active": "Active", "trained_at_utc": "Trained UTC",
            "training_start": "Training start", "training_end": "Training end", "observations": "Games",
            "elo_variant": "Elo", "validation_log_loss": "Validation log loss", "validation_brier": "Validation Brier",
            "reason": "Reason",
        }, formats={"validation_log_loss": "%.4f", "validation_brier": "%.4f"}, key="models_registry")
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
