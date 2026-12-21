"""The app entry script: page navigation and the sidebar. Run it with ``python -m nba_win_estimator.app``."""

from pathlib import Path

import streamlit as st

from nba_win_estimator.app import data, notes
from nba_win_estimator.app.ui import paths

PAGES = Path(__file__).resolve().parent / "pages"

st.set_page_config(page_title="NBA Win Estimator", layout="wide")
navigation = st.navigation([
    st.Page(PAGES / "today.py", title="Today", default=True),
    st.Page(PAGES / "journal.py", title="Journal"),
    st.Page(PAGES / "evaluation.py", title="Evaluation"),
    st.Page(PAGES / "models.py", title="Models"),
    st.Page(PAGES / "teams.py", title="Teams"),
    st.Page(PAGES / "status.py", title="Data status"),
])
current = paths()
with st.sidebar:
    st.caption("Demo data" if current.demo else f"Data directory: `{current.data_dir}`")
    if data.launcher_running(current):
        st.warning("A launcher operation is running. The pages show the exports as they are now.")
    st.caption(notes.READ_ONLY_TEXT)
navigation.run()
