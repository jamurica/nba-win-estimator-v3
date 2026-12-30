"""The Matchups page and its Evaluation section on the Demo and on a data folder of its own."""

import json
import shutil
from datetime import datetime, timedelta

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest

from nba_win_estimator import matchups_lines, matchups_store
from nba_win_estimator.app import demo, matchups_rows
from nba_win_estimator.app.main import __file__ as MAIN
from nba_win_estimator.app.paths import DATA_DIR_ENV, DEMO_ENV
from nba_win_estimator.matchups_store import GAME, LINE
from nba_win_estimator.player_status import LONG_ABSENCE

AS_OF = datetime.fromisoformat(demo.AS_OF)


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    path = tmp_path_factory.mktemp("demo")
    demo.write_demo(path)
    return path


def opened(monkeypatch, folder, page="matchups", demo_mode="1"):
    monkeypatch.setenv(DATA_DIR_ENV, str(folder))
    monkeypatch.setenv(DEMO_ENV, demo_mode)
    app = AppTest.from_file(MAIN, default_timeout=60).run()
    app.switch_page(f"app_pages/{page}.py").run()
    assert not app.exception, app.exception
    return app


def texts(app) -> str:
    return "\n".join(str(item.value) for kind in (app.markdown, app.caption, app.info, app.warning, app.error) for item in kind)


def pick(app, label, value):
    next(box for box in app.selectbox if box.label == label).set_value(value).run()
    assert not app.exception, app.exception
    return app


def test_the_page_shows_the_game_the_positions_and_a_player(monkeypatch, folder):
    app = opened(monkeypatch, folder)
    assert [m.label for m in app.metric] == ["Handicap", "DEN wins by 15 or more", "DEN wins by 20 or more", "Our margin"]
    assert app.metric[0].value == "DEN \u22124.5" and app.metric[3].value.startswith(("DEN by", "DAL by"))
    assert "A handicap of \u22124.5 or more: 65% of games since 2007-08" in texts(app)
    assert "no reason to bet on or against the favourite" in texts(app)
    away, home = app.dataframe[0].value, app.dataframe[1].value
    assert list(away["Position"]) == ["Guards", "Forwards", "Centres", "Whole team"] and list(away.columns[1:]) == [
        "PTS", "REB", "AST", "3PM"]
    assert (away.iloc[:, 1:].nunique() == 1).all() and not away.equals(home)
    assert matchups_rows.POSITION_TEXT in texts(app) and matchups_rows.BLOWOUT_TEXT in texts(app)
    player = app.dataframe[2].value
    assert list(player["Statistic"]) == [*matchups_rows.LABELS.values(), "Minutes"]
    moved = next(table.value for table in app.dataframe if "Step" in table.value)
    assert moved["Step"].iloc[0].startswith("Average") and moved["Step"].iloc[-1] == "Forecast"


def test_the_advanced_switch_adds_the_parts(monkeypatch, folder):
    app = opened(monkeypatch, folder)
    before = len(app.dataframe)
    app.toggle[0].set_value(True).run()
    assert not app.exception and len(app.dataframe) == before + 4
    assert list(app.dataframe[1].value["Part"]) == ["Pace", "Opponent", "Together"]
    assert list(app.dataframe[2].value) == ["Position", "PTS", "REB", "AST", "3PM"]


def test_statuses_change_what_a_player_shows(monkeypatch, folder):
    app = opened(monkeypatch, folder)  # DAL @ DEN: two players of DEN are out, one of DAL may return.
    pick(app, "Player", "demo-DAL-9")
    assert "comes back after 24 missed games" in texts(app) and "DAL: Demo player DAL-9 uncertain." in texts(app)
    next(radio for radio in app.radio if radio.label == "Team").set_value("DEN").run()
    pick(app, "Player", "demo-DEN-1")
    assert matchups_rows.WITHOUT["out"] in texts(app)
    pick(app, "Game", "MIA @ CHI")
    next(radio for radio in app.radio if radio.label == "Team").set_value("MIA").run()
    pick(app, "Player", "demo-MIA-1")
    assert "Demo player MIA-2 plays" in texts(app) and "Demo player MIA-2 does not play" in texts(app)
    pick(app, "Player", "demo-MIA-2")
    assert "He plays. If he does not, there is no forecast" in texts(app)


def test_a_finished_game_shows_what_my_lines_became(monkeypatch, folder):
    app = opened(monkeypatch, folder)
    app.radio[0].set_value("Archive").run()
    pick(app, "Game", "NYK @ BOS")
    assert "This game has started" in texts(app)
    lines = app.dataframe[-1].value
    assert set(lines["What he did"]) >= {"Void, did not play"} and lines["Closing line"].notna().all()
    assert not {"EV", "Grade", "Pick", "P(over)", "Side"} & set(lines.columns)


def test_nothing_can_be_saved_on_the_demo(monkeypatch, folder):
    app = opened(monkeypatch, folder)
    assert all(button.disabled for button in app.button if button.label == "Save line")


def test_the_demo_parts_add_up_and_its_players_are_invented(folder):
    entries = matchups_store.read(matchups_store.store_path(folder), GAME)
    assert len(entries) == 4
    for entry in entries:
        for team in entry.body["teams"].values():
            for player in team["players"]:
                assert player["athlete_name"].startswith("Demo player")
                assert player["status"] != "Available" or player["player_group"] != LONG_ABSENCE or "forecast" in player
                for found in player.get("forecast", {}).get("statistics", {}).values():
                    assert found["average"] + sum(found["moved"].values()) == pytest.approx(found["mean"], abs=0.01)


def test_evaluation_has_one_small_section(monkeypatch, folder):
    app = opened(monkeypatch, folder, "evaluation")
    assert "Players" in [tab.label for tab in app.tabs]
    assert "No conclusion below 500 player-games" in texts(app)


# --- A data folder of its own ------------------------------------------------------------------------------------


@pytest.fixture
def private(folder, tmp_path, monkeypatch):
    """The Demo's files read as private data, at the Demo's time."""
    path = tmp_path / "data"
    shutil.copytree(folder, path)
    from nba_win_estimator.app import ui

    monkeypatch.setattr(ui, "now", lambda: AS_OF)
    return path


def test_a_line_is_saved_corrected_and_withdrawn_on_the_page(monkeypatch, private):
    app = opened(monkeypatch, private, demo_mode="0")
    path = matchups_store.store_path(private)
    before = len(matchups_store.read(path, LINE))
    for value in (24.5, 25.5):
        app.selectbox(key="matchups_line_player").set_value("demo-DAL-2")
        app.selectbox(key="matchups_line_statistic").set_value("PTS")
        app.number_input(key="matchups_line_value").set_value(value)
        next(button for button in app.button if button.label == "Save line").click().run()
        assert not app.exception and not app.error, [e.value for e in app.error]
    entries = matchups_store.read(path, LINE)
    assert len(entries) == before + 2 and [e.revision for e in entries[-2:]] == [1, 2]
    row = next(row for row in matchups_lines.read_table(private) if row["key"] == entries[-1].key)
    assert row["line"] == 25.5 and row["forecast"]
    app.selectbox(key=f"matchups_pick_{row['game_key']}").set_value(row["key"]).run()
    app.button(key="matchups_change").click().run()
    assert not app.exception and row["key"] not in {r["key"] for r in matchups_lines.read_table(private)}


def test_a_line_goes_to_the_chosen_player_when_the_list_changes_meanwhile(monkeypatch, private):
    """An operation saves another order of the players between opening the page and Save line."""
    app = opened(monkeypatch, private, demo_mode="0")
    path = matchups_store.store_path(private)
    app.selectbox(key="matchups_line_player").set_value("demo-DAL-2")
    app.number_input(key="matchups_line_value").set_value(20.5)
    entry = next(e for e in matchups_store.read(path, GAME) if "DAL" in e.key)
    body = json.loads(json.dumps(entry.body))
    body["teams"]["away"]["players"].reverse()
    matchups_store.save(path, [matchups_store.Change(GAME, entry.key, body, entry.revision)], now=AS_OF)
    next(button for button in app.button if button.label == "Save line").click().run()
    assert not app.exception and matchups_store.read(path, LINE)[-1].body["athlete_name"] == "Demo player DAL-2"


def test_a_busy_file_is_a_message_and_not_an_error_page(monkeypatch, private):
    app = opened(monkeypatch, private, demo_mode="0")

    def busy(*_):
        raise matchups_store.MatchupsError("The file with the player forecasts is busy.")

    monkeypatch.setattr(matchups_lines, "read_table", busy)
    app.run()
    assert not app.exception and "is busy" in texts(app)


def test_changed_statuses_are_named(monkeypatch, private):
    app = opened(monkeypatch, private, demo_mode="0")  # On the Demo, a change of DEN waits for its import.
    assert "have changed since" in texts(app)
    pick(app, "Game", "MIA @ CHI")
    assert "have changed since" not in texts(app)
    path = next((private / "inputs" / "games").glob(f"*{demo.SLATE_DAY}*"))
    saved = path.read_text(encoding="utf-8")
    assert '"Uncertain"' in saved
    path.write_text(saved.replace('"Uncertain"', '"Out"'), encoding="utf-8")
    app.run()
    assert "have changed since" in texts(app)


def test_without_a_model_the_page_says_how_far_it_is(monkeypatch, private):
    from nba_win_estimator import matchups_player_model

    matchups_store.store_path(private).unlink()
    app = opened(monkeypatch, private, demo_mode="0")  # The Demo folder has no player boxes.
    assert "8 of them are not on this computer: 2018-19" in texts(app) and not app.metric
    monkeypatch.setattr(matchups_player_model, "missing_boxes", lambda folder: [])
    assert "step 0 of 13" in texts(opened(monkeypatch, private, demo_mode="0"))
    assert "No finished game with a saved player forecast" in texts(opened(monkeypatch, private, "evaluation", "0"))


def test_a_file_of_a_newer_version_is_named(monkeypatch, private):
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(matchups_store.store_path(private))) as connection:
        connection.execute("PRAGMA user_version = 9")
    assert "newer version" in texts(opened(monkeypatch, private, demo_mode="0"))


def test_the_sentences_of_a_range_and_a_share():
    statistics = {t: {"low": 1} for t in matchups_rows.LABELS}
    assert "No range" not in matchups_rows.range_text({"forecast": {"statistics": statistics}})
    statistics["AST"] = {}
    assert "No range for assists" in matchups_rows.range_text({"forecast": {"statistics": statistics}})
    shares = {limit: {"chance": 0.2, "league": 0.2, "ours": False} for limit in ("15", "20")}
    assert "20 or more would be" not in matchups_rows.league_text(shares)
    shares["20"] = {"chance": 0.31, "league": 0.2, "ours": True}
    assert "20 or more would be 31%" in matchups_rows.league_text(shares)
    assert matchups_rows.percent(0.041) == "+4%" and matchups_rows.percent(-0.001) == "0%"
    assert timedelta(0) == AS_OF - AS_OF
