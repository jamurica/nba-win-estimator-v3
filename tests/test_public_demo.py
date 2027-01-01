"""The Demo for a web host: it opens every page, and whatever a stranger presses, nothing is saved, fetched or run."""

import hashlib
import os
import tomllib
from datetime import UTC, datetime
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
import streamlit as st  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

from nba_win_estimator import (  # noqa: E402
    app_inputs,
    bets_store,
    market_store,
    matchups_store,
    pregame,
)
from nba_win_estimator.app import notes, runs, week  # noqa: E402
from nba_win_estimator.app.paths import DATA_DIR_ENV, DEMO_ENV  # noqa: E402
from nba_win_estimator.demo_guard import REFUSED, DemoIsReadOnly  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ENTRY = ROOT / "public_demo" / "streamlit_app.py"
PAGES = {path.stem: path for path in (ROOT / "src" / "nba_win_estimator" / "app" / "app_pages").glob("[a-z]*.py")}
NOW = datetime(2026, 1, 17, 18, tzinfo=UTC)


def _tree(root: Path) -> dict:
    return {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob("*")) if path.is_file()}


@pytest.fixture
def private(tmp_path, monkeypatch):
    """A private data directory named in the environment, which the public Demo has to ignore."""
    folder = tmp_path / "private"
    (folder / "exports" / "current").mkdir(parents=True)
    monkeypatch.setenv(DATA_DIR_ENV, str(folder))
    monkeypatch.setenv(DEMO_ENV, "0")
    monkeypatch.delenv("BALLDONTLIE_API_KEY", raising=False)
    st.cache_resource.clear()
    yield folder
    st.cache_resource.clear()


def _open(page: str) -> AppTest:
    app = AppTest.from_file(str(ENTRY), default_timeout=60).run()
    if page != "today":
        app.switch_page(os.path.relpath(PAGES[page], ENTRY.parent)).run()
    return app


@pytest.mark.parametrize("page", sorted(PAGES))
def test_no_button_of_the_public_demo_saves_fetches_or_starts_anything(private, monkeypatch, page):
    started = []
    monkeypatch.setattr(runs, "_spawn", lambda *arguments: started.append(arguments))
    app = _open(page)
    assert not app.exception, [error.value for error in app.exception]
    assert notes.DEMO_TEXT in [warning.value for warning in app.warning]
    folder = Path(os.environ[DATA_DIR_ENV])
    assert folder != private and os.environ[DEMO_ENV] == "1"
    before = _tree(folder)
    titles = [title.value for title in app.title]
    for index in range(len(app.button)):
        fresh = _open(page)
        assert [title.value for title in fresh.title] == titles
        button = fresh.button[index]
        button.proto.disabled = False  # A hostile browser presses disabled buttons too.
        button.click().run()
        assert all(REFUSED in error.value for error in fresh.exception), [error.value for error in fresh.exception]
    assert _tree(folder) == before
    assert started == [] and _tree(private) == {}


def test_every_way_to_store_or_start_something_is_refused_on_the_demo(tmp_path, monkeypatch):
    monkeypatch.setenv(DEMO_ENV, "1")
    calls = (
        lambda: app_inputs.save_settings(tmp_path, {}),
        lambda: app_inputs.save_games(tmp_path, "2026-01-17", []),
        lambda: app_inputs.save_results(tmp_path, []),
        lambda: app_inputs.set_input_source(tmp_path, app_inputs.APP),
        lambda: bets_store.save(tmp_path / "bets.sqlite3", [bets_store.Change(bets_store.SETTING, "a", {"value": 1})], now=NOW),
        lambda: market_store.save(tmp_path / "market.sqlite3", [market_store.setting_change((), "a", 1)], now=NOW),
        lambda: matchups_store.save(tmp_path / "m.sqlite3", [matchups_store.Change(matchups_store.KINDS[0], "a", {"value": 1})], now=NOW),
        lambda: week.save(tmp_path / "outputs", None, NOW),
        lambda: runs.start_run(tmp_path, [runs.Step("backup")], label="Backup"),
    )
    for call in calls:
        with pytest.raises(DemoIsReadOnly):
            call()

    def no_client():
        raise AssertionError("The Demo asked for a connection")

    assert pregame.fetch(tmp_path, [], "2026-01-17", client=no_client).problem == REFUSED
    assert _tree(tmp_path) == {}


def test_the_host_installs_the_packages_of_the_app():
    extras = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    wanted = [name for name in extras["dependencies"] if "sys_platform" not in name]
    wanted += [*extras["optional-dependencies"]["ensemble"], *extras["optional-dependencies"]["app"]]
    lines = (ROOT / "public_demo" / "requirements.txt").read_text(encoding="utf-8").splitlines()
    assert sorted(line for line in lines if line and not line.startswith("#")) == sorted(wanted)
