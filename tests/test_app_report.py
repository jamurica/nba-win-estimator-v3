"""The injury report on Inputs: nothing is saved before I have seen it, and what is saved is what I saw."""

import csv
import io
from datetime import datetime, timedelta

import pytest
from report_world import HEAD, game, page, report

st = pytest.importorskip("streamlit")
from test_app_input_pages import (  # noqa: E402, F401
    _button,
    _clear_saved,
    _open,
    _texts,
    app_dir,
)

from nba_win_estimator import app_inputs, injury_report, market_store, report_store  # noqa: E402
from nba_win_estimator.app import finder, report_box, runs, ui  # noqa: E402
from nba_win_estimator.app.demo import AS_OF, SLATE_DAY  # noqa: E402
from nba_win_estimator.app.paths import DEMO_ENV  # noqa: E402
from nba_win_estimator.forecast_ledger import write_csv  # noqa: E402

FIRST, SECOND = "SYNTH-03", "SYNTH-04"  # DAL @ DEN, MIA @ CHI.
NOW = datetime.fromisoformat(AS_OF)  # 1:00 PM Eastern.
DATE = "01/17/2026"
NAMES = {"DAL": ("Arvo", "Testman"), "DEN": ("Bruno", "Sample"), "MIA": ("Cedric", "Muster"), "CHI": ("Dario", "Probe")}
LETTERS = "Alfa Berta Cora Dora Emil Fritz Gustav Heino Ida".split()


def name(team, rank, *, turned=True):
    """An invented name: each player of a team has a family name of his own."""
    last = f"{NAMES[team][1]}{LETTERS[rank - 1].lower()}"
    return f"{last}, {NAMES[team][0]}" if turned else f"{NAMES[team][0]} {last}"


@pytest.fixture
def world(app_dir, monkeypatch):  # noqa: F811
    _clear_saved(app_dir)
    path = app_inputs.exports_dir(app_dir) / "q1_player_list.csv"
    rows = list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig"))))
    for row in rows:
        if row["team_id"] in NAMES:
            row["athlete_name"] = name(row["team_id"], int(row["rank"]), turned=False)
    write_csv(path, tuple(rows[0]), rows)
    return app_dir


@pytest.fixture
def bare(world):
    """The same evening with nothing in the journal either, so that a team without a report is open."""
    for file, emptied in (("q1_fixtures.csv", False), ("market_fixtures.csv", False), ("q1_journal.csv", True), ("market_journal.csv", True)):
        path = app_inputs.exports_dir(world) / file
        rows = list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig"))))
        write_csv(path, tuple(rows[0]), [] if emptied else [{key: "" if key.startswith("stored_") else value for key, value in row.items()} for row in rows])
    st.cache_data.clear()
    return world


def text(at="01/17/26 12:30 PM", *, second=True, **teams):
    said = {"DAL": [(name("DAL", 2), "Out", "Knee; Sprain")], "DEN": [(name("DEN", 1), "Questionable", "Hip; Soreness")],
            "MIA": [(name("MIA", 3), "Out", "Rest")], "CHI": "NOT YET SUBMITTED", **teams}
    games = [game("DAL", "DEN", day=DATE, DAL=said["DAL"], DEN=said["DEN"])]
    if second:
        games.append(game("MIA", "CHI", day=DATE, MIA=said["MIA"], CHI=said["CHI"]))
    return report(*games, at=at)


def read(app, words):
    number = app.session_state[f"report_round_{SLATE_DAY}"] if f"report_round_{SLATE_DAY}" in app.session_state else 0
    app.text_area(key=f"report_text_{SLATE_DAY}_{number}").set_value(words)
    _button(app, f"report_read_{SLATE_DAY}").click().run()
    assert not app.exception, [error.value for error in app.exception]
    return app


def button(app):
    return next(one for one in app.button if (one.key or "").startswith(f"report_take_{SLATE_DAY}_"))


def take(app):
    button(app).click().run()
    assert not app.exception, [error.value for error in app.exception]
    return app


def saved(folder):
    return app_inputs.load_games(folder, SLATE_DAY)


def statuses(folder, fixture, side):
    return {row["athlete_name"]: row["status"] for row in saved(folder)[fixture].get(f"{side}_players") or []}


def stored(folder):
    return report_store.read(market_store.store_path(folder))


def files(folder):
    return {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def test_reading_shows_everything_and_saves_nothing(bare):
    world = bare
    before = files(world)
    app = read(_open("inputs"), text())
    words = _texts(app)
    assert "12:30 PM Eastern (18:30 in Poland)" in words and "Nothing of it is saved yet" in words
    assert ":gray-badge[:material/hourglass_empty: Wait] **CHI** (MIA @ CHI): not submitted in the report of 18:30, expected by 20:00." in words
    assert "ticks Absences checked for DAL, DEN, MIA" in words
    assert f"{name('DEN', 8, turned=False)} (DEN, Out)" in words and "Is that right?" in words
    assert files(world) == before


def test_one_button_saves_the_preview_and_ticks_the_teams_that_submitted(bare):
    world = bare
    app = take(read(_open("inputs"), text()))
    first, second = saved(world)[FIRST], saved(world)[SECOND]
    assert first["away_checked"] and first["home_checked"] and second["away_checked"] and not second.get("home_checked")
    assert statuses(world, FIRST, "away")[name("DAL", 2, turned=False)] == "Out"
    assert statuses(world, FIRST, "home")[name("DEN", 1, turned=False)] == "Uncertain"
    assert statuses(world, FIRST, "home")[name("DEN", 8, turned=False)] == "Available"  # Out after two missed games until now.
    assert statuses(world, FIRST, "away")[name("DAL", 9, turned=False)] == "Out"  # A long absence stays.
    assert first["away_out"] == [name("DAL", 2, turned=False)]
    row, = stored(world)
    assert row.body["teams"] == {"DAL": "submitted", "DEN": "submitted", "MIA": "submitted", "CHI": "waiting"}
    assert [one["reason"] for one in row.body["rows"]] == ["Knee; Sprain", "Hip; Soreness", "Rest"]
    assert "Took over the report" in _texts(app) and "not submitted in the report of 18:30" in _texts(app)


def test_the_result_is_the_same_as_setting_the_statuses_by_hand(world):
    take(read(_open("inputs"), text()))
    by_report = saved(world)
    _clear_saved(world)
    games = {one["fixture_id"]: one for one in app_inputs.read_fixtures(world).q1.values() if one["fixture_id"] in (FIRST, SECOND)}
    wanted = {name("DAL", 2, turned=False): "Out", name("DEN", 1, turned=False): "Uncertain", name("DEN", 8, turned=False): "Available",
              name("MIA", 3, turned=False): "Out", name("MIA", 7, turned=False): "Available"}
    app = _open("inputs")
    assert app.session_state is not None
    people = []
    for fixture, one in by_report.items():
        for side in ("home", "away"):
            for player in one.get(f"{side}_players") or []:
                start = {**player, "status": wanted.get(player["athlete_name"], "Out" if player["player_group"] == "long_absence" else "Available")}
                people.append(finder.Found(fixture, side, games[fixture][f"{side}_team_id"], "", start))
    rows = finder.rows_to_save(games, {}, people, {one.key: one.player["status"] for one in people}, every_team=False)
    app_inputs.save_games(world, SLATE_DAY, rows, fixtures=app_inputs.read_fixtures(world), now=NOW, opened={})
    assert saved(world) == by_report


def test_a_second_click_saves_nothing_twice(world):
    app = read(_open("inputs"), text())
    first = button(app)
    first.click()
    app.run()
    before = files(world)
    app.run()
    other = read(_open("inputs"), text())  # A second window with the same report.
    assert "Nothing is new since the last report" in _texts(other)
    take(other)
    assert len(stored(world)) == 1 and saved(world)[FIRST] == app_inputs.load_games(world, SLATE_DAY)[FIRST]
    assert {path for path in files(world)} == set(before)


def test_a_change_behind_the_preview_makes_its_button_void(world):
    app = read(_open("inputs"), text())
    other = _open("inputs")
    take(read(other, text(at="01/17/26 12:45 PM", DAL=[(name("DAL", 2), "Available", "Knee")])))
    after = files(world)
    take(app)
    assert files(world) == after
    assert "older than the last one" in _texts(app) or "Something changed after you saw this preview" in _texts(app)


def test_a_typed_field_has_to_be_saved_first(world):
    app = _open("inputs")
    field = next(item for item in app.text_input if (item.key or "").endswith("_line"))
    field.set_value("221.5").run()
    app = read(app, text())
    assert button(app).disabled and "Save or discard it first" in _texts(app)


def test_my_own_lines_and_odds_stay(world):
    row = {**{field: app_inputs.read_fixtures(world).market[FIRST].get(field) for field in app_inputs.IDENTITY}, "line": 221.5, "total_line": 55.5}
    app_inputs.save_games(world, SLATE_DAY, [row], fixtures=app_inputs.read_fixtures(world), now=NOW)
    take(read(_open("inputs"), text()))
    assert (saved(world)[FIRST]["line"], saved(world)[FIRST]["total_line"]) == (221.5, 55.5)


@pytest.mark.parametrize(("words", "why"), [
    ("Hello", "is missing"),
    (text(at="01/16/26 12:30 PM"), ""),
    (text(at="01/17/26 01:30 PM"), ""),
    (text().replace("Current Status", "Now"), "layout"),
    (text().replace("Page 1 of 1", "Page 1 of 2"), "Page 2 of 2 is missing"),
])
def test_what_cannot_be_used_is_refused_with_a_sentence(world, words, why):
    before = files(world)
    app = read(_open("inputs"), words)
    assert app.error and "Nothing was saved" in _texts(app) and why in _texts(app)
    assert not any((one.key or "").startswith("report_take_") for one in app.button) and files(world) == before


def test_an_older_report_is_refused_and_the_next_one_shows_what_is_new(world):
    app = take(read(_open("inputs"), text()))
    app = read(app, text(at="01/17/26 12:15 PM"))
    assert app.error and "older" in _texts(app)
    app = read(app, text(at="01/17/26 12:45 PM", CHI=[(name("CHI", 1), "Out", "Rest")]))
    table = app.dataframe[0].value
    assert list(table["Player"])[0] == name("CHI", 1, turned=False)
    assert name("DAL", 2, turned=False) not in list(table["Player"])
    take(app)
    assert saved(world)[SECOND]["home_checked"] and len(stored(world)) == 2


def test_two_pages_and_a_name_over_two_lines(world):
    first = [f"{DATE} 07:00 (ET) DAL@DEN Dallas Mavericks Testmanberta,", "Arvo Out Knee; Sprain",
             f"Denver Nuggets {name('DEN', 1)} Questionable Hip;"]
    second = ["Soreness", f"{DATE} 07:30 (ET) MIA@CHI Miami Heat {name('MIA', 3)} Out Rest", "Chicago Bulls NOT YET SUBMITTED"]
    words = page(1, 2, *first, at="01/17/26 12:30 PM") + "\n" + page(2, 2, *second, at="01/17/26 12:30 PM", head=HEAD)
    take(read(_open("inputs"), words))
    assert statuses(world, FIRST, "away")[name("DAL", 2, turned=False)] == "Out"
    assert stored(world)[0].body["rows"][1]["reason"] == "Hip; Soreness"


def test_a_question_is_answered_on_the_page(world):
    app = read(_open("inputs"), text(DAL=[("Testmanberta, Arvid", "Out", "Knee")]))
    assert "waits for your answer" in _texts(app)
    choice = next(one for one in app.segmented_control if one.key.startswith(f"report_answer_{SLATE_DAY}_name|"))
    choice.set_value("demo-DAL-2").run()
    take(app)
    assert statuses(world, FIRST, "away")[name("DAL", 2, turned=False)] == "Out"
    assert stored(world)[0].body["names"] == {"DAL|Testmanberta, Arvid": {"is": "demo-DAL-2", "of": ["demo-DAL-2"]}}


def test_nothing_can_be_taken_over_while_an_operation_runs(world, monkeypatch):
    app = read(_open("inputs"), text())
    monkeypatch.setattr(runs, "busy_reason", lambda *args, **more: "An operation is running")
    app.run()
    assert button(app).disabled


def test_when_the_record_cannot_be_written_the_page_says_so(world, monkeypatch):
    def broken(*args):
        raise market_store.MarketError("The disk is full.")
    monkeypatch.setattr(report_store, "save", broken)
    app = take(read(_open("inputs"), text()))
    assert saved(world)[FIRST]["away_checked"] and "not that they came from this report" in _texts(app)


def test_a_file_is_read_in_the_same_way(world, monkeypatch):
    monkeypatch.setattr(injury_report, "read_pdf", lambda content: injury_report.read_text(content.decode()))
    app = _open("inputs")
    app.file_uploader(key=f"report_file_{SLATE_DAY}_0").upload("report.pdf", text().encode(), "application/pdf").run()
    assert not app.exception
    take(app)
    assert statuses(world, FIRST, "away")[name("DAL", 2, turned=False)] == "Out"


def test_a_game_that_began_is_not_touched(world, monkeypatch):
    late = datetime.fromisoformat(app_inputs.read_fixtures(world).q1[FIRST]["tipoff_utc"]) + timedelta(minutes=1)
    app = read(_open("inputs"), text())
    monkeypatch.setattr(ui, "now", lambda: late)
    before = files(world)
    shown = [one for one in app.button if (one.key or "").startswith("report_take_")]
    shown[0].click().run()
    assert not app.exception and files(world) == before


def test_the_demo_shows_a_made_up_report_and_saves_nothing(app_dir, monkeypatch):  # noqa: F811
    monkeypatch.setenv(DEMO_ENV, "1")
    before = files(app_dir)
    app = _open("inputs")
    _button(app, f"report_demo_{SLATE_DAY}").click().run()
    assert not app.exception and "Nothing of it is saved yet" in _texts(app) and button(app).disabled
    assert files(app_dir) == before


def test_the_program_downloads_nothing_from_the_nba():
    for module in (injury_report, report_box, report_store):
        words = open(module.__file__, encoding="utf-8").read()
        assert not any(part in words for part in ("urllib", "requests", "http.client", "urlopen"))


def test_a_new_name_that_is_not_listed_is_said_openly(world):
    app = take(read(_open("inputs"), text()))
    read(app, text("01/17/26 12:45 PM", DAL=[(name("DAL", 2), "Out", "Knee; Sprain"), ("Fremdling, Otto", "Out", "Hip")]))
    words = _texts(app)
    assert "New in this report, and not among your listed players" in words and "Fremdling, Otto (DAL, Out)" in words
    assert "Nothing is new" not in words


def test_a_file_taken_out_again_takes_its_preview_with_it(world, monkeypatch):
    monkeypatch.setattr(report_box.st, "session_state", {f"report_{SLATE_DAY}": "the report", f"report_problem_{SLATE_DAY}": "a problem", "file": None})
    report_box._dropped(SLATE_DAY, "file")
    assert report_box.st.session_state == {"file": None}


def test_a_damaged_record_is_a_sentence_and_not_a_crash(world):
    report_store.save(market_store.store_path(world), report_store.Taken(SLATE_DAY, NOW, NOW, {}))
    app = _open("inputs")
    assert not app.exception and any("damaged" in error.value for error in app.error)


# --- A team that has not submitted -----------------------------------------------------------------------------


CHI_KEY = f"report_hand_{SLATE_DAY}_{SECOND}_home"


def at(monkeypatch, minutes):
    """Move the clock of the page to so many minutes after 1:00 PM Eastern, 19:00 in Poland."""
    monkeypatch.setattr(ui, "now", lambda: NOW + timedelta(minutes=minutes))


def links(app):
    return [element.proto.url for element in app.get("link_button") if "nba.com" not in element.proto.url]


def check_by_hand(app, status="Uncertain"):
    """Chicago's first player gets a status in the game that the button opened."""
    _button(app, CHI_KEY).click().run()
    assert not app.exception and app.session_state[f"wizard_step_{SLATE_DAY}"] == 1
    choice = next(one for one in app.segmented_control if one.key.startswith(f"wizard_{SLATE_DAY}_") and one.key.endswith("home_status_demo-CHI-1"))
    choice.set_value(status).run()
    next(one for one in app.button if one.label == "Save and next").click().run()
    assert not app.exception
    return app


def test_the_button_opens_the_players_with_the_two_links_and_one_sentence(bare):
    app = take(read(_open("inputs"), text()))
    assert links(app) == []  # Dallas and Denver are checked.
    _button(app, CHI_KEY).click().run()
    assert links(app) == ["https://www.espn.com/nba/team/injuries/_/name/chi", "https://www.sofascore.com/"]
    assert "best set to *Uncertain*, unless the player is surely out" in _texts(app)
    assert any(f".st-key-team_{SLATE_DAY}_home" in one.proto.body for one in app.get("html"))
    app.run()
    assert not any("scrollIntoView" in one.proto.body for one in app.get("html"))  # The page moves once.


def test_a_typed_field_has_to_be_saved_before_another_game_opens(bare):
    app = take(read(_open("inputs"), text()))
    next(item for item in app.text_input if (item.key or "").endswith("_line")).set_value("221.5").run()
    assert _button(app, CHI_KEY).disabled


def test_checked_by_hand_first_and_then_named_by_a_newer_report(bare, monkeypatch):
    app = check_by_hand(take(read(_open("inputs"), text())))
    assert saved(bare)[SECOND]["home_checked"] and statuses(bare, SECOND, "home")[name("CHI", 1, turned=False)] == "Uncertain"
    assert "Every team is checked" in _texts(app) and not any((one.key or "") == CHI_KEY for one in app.button)
    assert "MIA @ CHI**: no report" not in _texts(_open("today")) and "CHI: " not in _texts(_open("today"))
    at(monkeypatch, 30)
    app = read(app, text(at="01/17/26 01:15 PM", CHI=[(name("CHI", 1), "Out", "Rest")]))
    row = next(one for _, one in app.dataframe[0].value.iterrows() if one["Player"] == name("CHI", 1, turned=False))
    assert (row["Now"], row["By the report"], row["After the button"]) == ("Uncertain", "Out", "→ Out")
    assert row["Note"] == "Yours, saved at 19:00, is older than this report"
    take(app)
    assert statuses(bare, SECOND, "home")[name("CHI", 1, turned=False)] == "Out"


def test_checked_by_hand_after_the_time_of_the_report_stays_mine(bare, monkeypatch):
    app = take(read(_open("inputs"), text()))
    at(monkeypatch, 30)
    app = read(check_by_hand(app), text(at="01/17/26 01:15 PM", CHI=[(name("CHI", 1), "Out", "Rest")]))
    row = next(one for _, one in app.dataframe[0].value.iterrows() if one["Player"] == name("CHI", 1, turned=False))
    assert (row["Now"], row["By the report"], row["After the button"]) == ("Uncertain", "Out", "Uncertain")
    assert "yours is Uncertain, the report says Out" in _texts(app)
    take(app)
    assert statuses(bare, SECOND, "home")[name("CHI", 1, turned=False)] == "Uncertain"


def test_a_team_checked_by_hand_that_is_still_missing_in_the_next_report_asks_for_nothing(bare, monkeypatch):
    app = check_by_hand(take(read(_open("inputs"), text())))
    at(monkeypatch, 120)
    app = read(app, text(at="01/17/26 02:45 PM"))
    assert "Needs you" not in _texts(app) and "nothing is needed: CHI" in _texts(app)
    take(app)
    assert statuses(bare, SECOND, "home")[name("CHI", 1, turned=False)] == "Uncertain"


def test_one_team_submitted_and_the_other_overdue(bare, monkeypatch):
    app = take(read(_open("inputs"), text()))
    assert "worth reading from 20:00 on: CHI is expected by then" in _texts(app)
    at(monkeypatch, 61)
    app.run()
    assert "Needs you] **CHI** (MIA @ CHI): not submitted in the report of 18:30, it was expected by 20:00. Read a newer report" in _texts(app)
    today = _open("today")
    words = _texts(today)
    assert words.index("Needs you") < words.index("a result")
    assert "**MIA @ CHI**: no total line, no Q1 lines; CHI: not submitted in the report of 18:30, it was expected by 20:00" in words
    hand = _button(today, f"evening_{SECOND}_open")
    assert hand.label == "Check by hand"
    hand.click().run()
    assert not today.exception and today.session_state[f"wizard_step_{SLATE_DAY}"] == 1
    assert "https://www.sofascore.com/" in links(today)


def test_without_any_report_the_box_says_when_they_are_expected(bare):
    assert "No report of this date is read yet. The teams are expected to submit by 20:00, the last one by 21:00." in _texts(_open("inputs"))


def test_a_second_day_of_a_back_to_back_comes_from_the_games_of_the_day_before(bare):
    from nba_win_estimator.app import input_wizard

    path = app_inputs.exports_dir(bare) / "results_queue.csv"
    rows = list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig"))))
    write_csv(path, tuple(rows[0]), [*rows, {**rows[0], "fixture_id": "SYNTH-99", "game_date": "2026-01-16", "home_team_id": "CHI", "away_team_id": "ATL"}])
    st.cache_data.clear()
    context = input_wizard.Context(None, None, app_inputs.read_fixtures(bare), SLATE_DAY, {}, None, None, {}, NOW, None)
    assert context.played_before() == {"CHI", "ATL"}


def test_no_page_for_checking_by_hand_is_read_by_the_program():
    from nba_win_estimator import report_times
    from nba_win_estimator.app import report_waits

    for module in (report_times, report_waits):
        words = open(module.__file__, encoding="utf-8").read()
        assert not any(part in words for part in ("urllib", "requests", "http.client", "urlopen"))
