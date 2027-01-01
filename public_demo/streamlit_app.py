"""The Demo for a web host such as Streamlit Community Cloud: ``streamlit run public_demo/streamlit_app.py``.

It writes the invented Demo data to a temporary folder once per server start and then shows the normal app on it. It
never looks for a private data directory, needs no key and no network, and every save, download and operation is refused.
On your own computer use ``python -m nba_win_estimator.app --demo`` instead.
"""

import os
import runpy
import sys
import tempfile
from pathlib import Path

import streamlit as st

SOURCE = Path(__file__).resolve().parents[1] / "src"
if str(SOURCE) not in sys.path:
    sys.path.insert(0, str(SOURCE))

from nba_win_estimator.app.demo import write_demo  # noqa: E402
from nba_win_estimator.app.paths import DATA_DIR_ENV, DEMO_ENV  # noqa: E402


@st.cache_resource(show_spinner="Writing the Demo data")
def demo_folder() -> str:
    """One folder for all visitors: nobody can change it."""
    folder = Path(tempfile.mkdtemp(prefix="nba_app_demo_"))
    write_demo(folder)
    return str(folder)


os.environ.update({DATA_DIR_ENV: demo_folder(), DEMO_ENV: "1"})
runpy.run_path(str(SOURCE / "nba_win_estimator" / "app" / "main.py"), run_name="__main__")
