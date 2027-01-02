"""One click on Inputs: empty fields filled from my bookmaker, saved in one step, and what I typed always kept."""

import csv
import io
from datetime import datetime, timedelta

import pytest

st = pytest.importorskip("streamlit")
from pregame_world import (  # noqa: E402
    FORTUNA,
    PIN,
    SUPERBET,
    evening,
    offered,
    ready,
    refusal,
    source,
)
from test_app_input_pages import (  # noqa: E402, F401
    _button,
    _clear_saved,
    _open,
    _status,
    _texts,
    _wizard,
    app_dir,
    started,
)

from nba_win_estimator import (  # noqa: E402
    app_inputs,
    market_store,
    market_values,
    odds_source,
    odds_step,
    pregame,
    pregame_store,
)
from nba_win_estimator.app import extra_inputs, fetch_box, ui  # noqa: E402
from nba_win_estimator.app.demo import AS_OF, SLATE_DAY  # noqa: E402
from nba_win_estimator.forecast_ledger import write_csv  # noqa: E402

FIRST, SECOND = "SYNTH-03", "SYNTH-04"
NOW = datetime.fromisoformat(AS_OF)
MINUTE = timedelta(minutes=1)
CODE = {code: name.title() for name, code in reversed(odds_source.TEAMS.items())}


@pytest.fixture
def world(app_dir, monkeypatch):  # noqa: F811
    """The Demo's evening without saved lines, my settings and a made-up source."""
    _clear_saved(app_dir)
    market_store.store_path(app_dir).unlink()
    for file in ("market_fixtures.csv", "q1_fixtures.csv"):  # Nothing is imported yet for tonight.
        path = app_inputs.exports_dir(app_dir) / file
        rows = list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig"))))
        write_csv(path, tuple(rows[0]), [{name: "" if name.startswith("stored_") else value for name, value in row.items()} for row in rows])
    ready(app_dir)
    games = app_inputs.read_fixtures(app_dir).market
    made = World(app_dir, [games[FIRST], games[SECOND]], monkeypatch)
    made.shows()
    return made


class World:
    def __init__(self, folder, games, monkeypatch):
        self.folder, self.games, self.patch, self.now = folder, games, monkeypatch, NOW
        self.at(0)

    def at(self, minutes):
        self.now = NOW + minutes * MINUTE
        self.patch.setattr(ui, "now", lambda moment=self.now: moment)

    def shows(self, totals=(221.5, 214.0), pin=(221.5, 214.0), **odds):
        def rows(slug, lines):
            return [offered(game["home_team_id"], game["away_team_id"], slug, evening(line, **odds), tip=datetime.fromisoformat(game["tipoff_utc"]))
                    for game, line in zip(self.games, lines, strict=True)]
        self.answer({FORTUNA: rows(FORTUNA, totals), PIN: rows(PIN, pin), SUPERBET: rows(SUPERBET, totals)})

    def answer(self, odds):
        listed = [{"fixtureId": f"id-{game['home_team_id']}", "tournamentName": "NBA", "statusId": 0, "startTime": game["tipoff_utc"],
                   "participant1Name": CODE[game["home_team_id"]], "participant2Name": CODE[game["away_team_id"]]} for game in self.games]
        self.service = source(odds, games=listed)
        self.patch.setattr(fetch_box, "CLIENT", self.service.client)

    def fetch(self, app=None):
        app = app or _open("inputs")
        _button(app, f"fetch_{SLATE_DAY}").click().run()
        assert not app.exception, [error.value for error in app.exception]
        return app

    @property
    def saved(self):
        return app_inputs.load_games(self.folder, SLATE_DAY)

    @property
    def entries(self):
        return market_store.read(market_store.store_path(self.folder))

    def own(self, market, fixture=0):
        return market_values.read_values(self.entries).own.get(market_values.key(self.games[fixture], market))


def _field(fixture, name, version):
    return _wizard(SLATE_DAY, version, fixture, name)


def _version(app):
    key = f"wizard_version_{SLATE_DAY}"
    return app.session_state[key] if key in app.session_state else 0


def _value(app, name, fixture=FIRST):
    key = _field(fixture, name, _version(app))
    return next(item.value for item in (*app.text_input, *app.number_input) if item.key == key)


def _save_all(app):
    _button(app, f"fetch_save_{SLATE_DAY}").click().run()
    assert not app.exception and not app.error, [item.value for item in app.error]
    return app


def test_a_fetch_fills_every_empty_field_and_saves_nothing(world):
    before = world.saved
    app = world.fetch()
    assert [_value(app, name) for name in ("line", "total_line", "home_line", "away_line", "handicap_line")] == ["221.5", "55.5", "28.0", "27.5", "-4.5"]
    assert [_value(app, name) for name in ("full_first", "full_second", "q1_home_first", "winner_first", "winner_second", "handicap_first")] == [
        1.9, 1.9, 1.85, 1.55, 2.5, 1.91]
    clock = pregame.poland(NOW)
    text = _texts(app)
    assert f"Fortuna, {clock}" in text and "The empty fields of 2 games were filled" in text and "Nothing is saved yet" in text
    assert world.saved == before and world.own("full") is None
    assert "207 requests are left this month" in text and "more evenings with one fetch" in text


def test_one_click_saves_the_lines_of_all_games_and_touches_nothing_else(world, started):  # noqa: F811
    app = world.fetch()
    world.at(7)
    app = _save_all(app)
    first, second = world.saved[FIRST], world.saved[SECOND]
    assert (first["line"], first["total_line"], first["home_line"], first["away_line"], second["line"]) == (221.5, 55.5, 28.0, 27.5, 214.0)
    assert not any(first.get(f"{side}_{name}") for side in ("home", "away") for name in ("missing", "checked", "out", "players"))
    assert started == []  # Import now stays my own click.
    for market in market_values.MARKETS:
        own = world.own(market)
        assert (own.source, own.book, own.line_at) == ("oddspapi", FORTUNA, NOW) and own.first
    text = _texts(app)
    assert "Saved the lines of 2 games" in text and "q1 home 28.0 · 1.85 / 1.95" in text and "Import now records them" in text
    assert "Nothing is saved yet" not in text and _value(app, "line") == "221.5"


def test_statuses_and_ticks_that_are_saved_stay_as_they_are(world):
    app = _open("inputs")
    side = next(side for side in ("home", "away") if any(f"{side}_status" in (item.key or "") for item in app.button_group))
    app.checkbox(key=_wizard(SLATE_DAY, 0, FIRST, f"{side}_checked")).check().run()
    _button(app, _wizard(SLATE_DAY, 0, FIRST, "save")).click().run()
    kept = {name: value for name, value in world.saved[FIRST].items() if name.startswith(("home_", "away_")) and not name.endswith("_line")}
    assert kept[f"{side}_checked"]
    _save_all(world.fetch(_open("inputs")))
    after = world.saved[FIRST]
    assert {name: after[name] for name in kept} == kept and after["line"] == 221.5


def test_what_i_typed_and_saved_before_a_fetch_is_never_overwritten(world):
    app = _open("inputs")
    app.text_input(key=_field(FIRST, "line", 0)).set_value("219.5").run()
    app.text_input(key=_field(FIRST, "total_line", 0)).set_value("55.5").run()
    _button(app, _field(FIRST, "save", 0)).click().run()
    app = _save_all(world.fetch(_open("inputs")))
    assert world.saved[FIRST]["line"] == 219.5 and world.own("full").first is None and world.own("full").source == "manual"
    # The odds of the very line I typed were empty, so they are filled; my other line keeps no odds of another one.
    assert (world.own("q1_total").line, world.own("q1_total").first) == (55.5, 1.88)
    assert world.saved[SECOND]["line"] == 214.0
    assert "Total you saved 219.5, Fortuna has **221.5**" in _texts(app)


def test_an_unsaved_value_survives_a_fetch_and_is_saved_before_the_others(world):
    app = _open("inputs")
    app.text_input(key=_field(FIRST, "line", 0)).set_value("219.5").run()
    app = world.fetch(app)
    assert _value(app, "line") == "219.5" and _value(app, "total_line") == "55.5"  # The empty field beside it is filled.
    assert _button(app, f"fetch_save_{SLATE_DAY}").disabled and "Save it first" in _texts(app)
    _button(app, _field(FIRST, "save", _version(app))).click().run()
    assert world.saved[FIRST]["line"] == 219.5 and world.saved[FIRST]["total_line"] == 55.5
    assert (world.own("full").source, world.own("full").book, world.own("full").first) == ("manual", "Betclic", None)
    assert world.own("q1_total").book == FORTUNA
    _save_all(app)
    assert world.saved[FIRST]["line"] == 219.5 and world.saved[SECOND]["line"] == 214.0


def test_a_line_typed_over_a_fetched_one_takes_its_odds_away(world):
    app = world.fetch()
    app.text_input(key=_field(FIRST, "line", _version(app))).set_value("223").run()
    assert _value(app, "line") == "223.5" and _value(app, "full_first") is None and _value(app, "full_second") is None
    app.number_input(key=_field(FIRST, "full_first", _version(app))).set_value(1.9).run()  # Betclic's own odds, by chance the same.
    _button(app, _field(FIRST, "save", _version(app))).click().run()
    own = world.own("full")
    assert (own.line, own.first, own.second, own.source, own.book, own.line_at) == (223.5, 1.9, None, "manual", "Betclic", NOW)
    # The same for a line that was saved before.
    _save_all(app)
    app = _open("inputs")
    version = _version(app)
    app.text_input(key=_field(FIRST, "total_line", version)).set_value("57.5").run()
    _button(app, _field(FIRST, "save", version)).click().run()
    assert (world.own("q1_total").line, world.own("q1_total").first, world.own("q1_total").book) == (57.5, None, "Betclic")


def test_folded_fields_drop_the_odds_of_a_line_typed_over_too(world):
    app = _save_all(world.fetch())
    app.toggle(key=f"{extra_inputs.OPEN}_{SLATE_DAY}_{FIRST}").set_value(False).run()
    app.text_input(key=_field(FIRST, "line", _version(app))).set_value("223").run()
    app.toggle(key=f"{extra_inputs.OPEN}_{SLATE_DAY}_{FIRST}").set_value(True).run()
    assert _value(app, "full_first") is None and _value(app, "q1_home_first") == 1.85
    app.toggle(key=f"{extra_inputs.OPEN}_{SLATE_DAY}_{FIRST}").set_value(False).run()
    _button(app, _field(FIRST, "save", _version(app))).click().run()
    assert (world.own("full").line, world.own("full").first, world.own("full").book) == (223.5, None, "Betclic")


def test_one_typed_odd_keeps_the_whole_market_out_of_the_fetch(world):
    app = _open("inputs")
    app.toggle(key=f"{extra_inputs.OPEN}_{SLATE_DAY}_{FIRST}").set_value(True).run()
    app.number_input(key=_field(FIRST, "winner_first", 0)).set_value(1.6).run()
    app = world.fetch(app)
    assert (_value(app, "winner_first"), _value(app, "winner_second"), _value(app, "line")) == (1.6, None, "221.5")


def test_a_later_fetch_never_moves_a_saved_line_and_the_new_one_is_a_click(world):
    app = _save_all(world.fetch())
    saved, own = world.saved, world.own("full")
    world.at(40)
    world.shows(totals=(223.0, 214.0), pin=(223.5, 214.0))
    app = world.fetch(app)
    assert world.saved == saved and world.own("full") == own and _value(app, "line") == "221.5"
    text = _texts(app)
    assert "Total was 221.5, now **223.0**" in text and "would become the closing line" in text and "Nothing is saved yet" not in text
    _button(app, f"fetch_use_{SLATE_DAY}_{FIRST}").click().run()
    assert not app.exception and world.saved[FIRST]["line"] == 223.0 and world.saved[SECOND]["line"] == 214.0
    assert (world.own("full").line, world.own("full").line_at) == (223.0, NOW + 40 * MINUTE)
    assert "Total was" not in _texts(app)


def test_a_line_that_the_journal_holds_is_a_saved_line_too(world):
    """A row typed on another computer, or a file that was moved: an empty field means "keep the stored line"."""
    held = {market_values.FULL: 220.5}
    game = world.games[0]
    world.fetch()
    offer = pregame.newest(pregame.offers(pregame_store.read(market_store.store_path(world.folder))), FORTUNA)
    lines = fetch_box._own_lines(game, {}, held, market_values.Values())
    fill = pregame.fill_of(offer, game, lines, market_values.Values(), market_values.MARKETS)
    assert "full" not in fill.quotes and fill.moved["full"][0] == 220.5 and fill.quotes["q1_total"].line == 55.5


def test_the_table_shows_the_same_filled_values_and_saves_them(world):
    app = world.fetch()
    app.radio(key=f"inputs_mode_{SLATE_DAY}").set_value("Table").run()
    frame = next(item.value for item in app.dataframe if "Total line" in item.value.columns)
    assert list(frame["Total line"])[:2] == ["221.5", "214.0"]
    _button(app, f"save_{SLATE_DAY}").click().run()
    assert not app.exception and not app.error, [item.value for item in app.error]
    assert world.saved[FIRST]["line"] == 221.5 and world.saved[SECOND]["line"] == 214.0
    assert world.own("full").book == FORTUNA and world.own("winner", 1).first == 1.55
    assert not world.saved[FIRST].get("home_checked")


def test_a_failure_is_one_sentence_and_the_page_goes_on(world):
    world.answer({FORTUNA: lambda: refusal(500), PIN: []})
    app = world.fetch()
    assert "The lines were not all fetched: Fortuna: The source answered with error 500" in _texts(app)
    version = _version(app)
    app.text_input(key=_field(FIRST, "line", version)).set_value("219.5").run()
    _button(app, _field(FIRST, "save", version)).click().run()
    assert world.saved[FIRST]["line"] == 219.5


def test_a_gap_of_three_points_is_confirmed_on_the_page(world):
    world.shows(pin=(226.0, 214.0))
    app = _save_all(world.fetch())
    assert "yours 221.5, Pinnacle 226.0" in _texts(app)
    next(item for item in app.button if item.key.startswith("fetch_checked_")).click().run()
    assert "yours 221.5, Pinnacle 226.0" not in _texts(app) and any(entry.kind == market_store.CHECKED for entry in world.entries)


def test_settings_offer_only_allowed_bookmakers_and_keep_one_for_my_lines(world):
    app = _open("settings")
    mine = app.selectbox(key="setting_pregame_book")
    assert mine.options == ["Typed by hand", "Superbet", "Fortuna"] and mine.value == FORTUNA and "does not allow STS" in _texts(app)
    mine.set_value(SUPERBET).run()
    assert app.selectbox(key=f"setting_pregame_further_{SUPERBET}").options == ["None", "Fortuna"]
    app.selectbox(key=f"setting_pregame_further_{SUPERBET}").set_value(FORTUNA).run()
    tax = {name: app.button_group(key=f"setting_pregame_tax_{name}") for name in ("Betclic", "Fortuna", "Superbet")}
    assert [one.value for one in tax.values()] == [False, None, None] and "Fortuna: does it take tax?" in {one.label for one in tax.values()}
    tax["Superbet"].set_value(True)
    _button(app, "setting_pregame_save").click().run()
    chosen = pregame.chosen(world.entries)
    assert (chosen.book, chosen.further, chosen.hand, chosen.taxed, chosen.untaxed) == (SUPERBET, FORTUNA, "Betclic", ("Superbet",), ())
    assert not app.exception and [chosen.tax_of(name) for name in tax] == [False, None, True]  # An open question stays open.


def test_settings_without_a_tested_plan_ask_for_the_check(world):
    old = {**odds_step.check_of(world.entries)}
    old.pop("plan")
    held = market_store.latest(world.entries, market_store.SOURCE)[odds_step.CHECKED]
    market_store.save(market_store.store_path(world.folder), [market_store.Change(market_store.SOURCE, odds_step.CHECKED, old, held.revision)], now=NOW)
    app = _open("settings")
    assert app.selectbox(key="setting_pregame_book").options == ["Typed by hand"] and "tests with one request each" in _texts(app)


# --- What the review of v5.9.0 found -----------------------------------------------------------------------------


def test_the_odds_of_an_old_line_never_come_back(world):
    """Any other field touched after the line was typed over: the odds stay empty."""
    app = _save_all(world.fetch())
    version = _version(app)
    world.at(60)
    app.text_input(key=_field(FIRST, "line", version)).set_value("223").run()
    app.text_input(key=_field(FIRST, "handicap_line", version)).set_value("-6").run()
    for note in ("a", "b"):
        app.text_input(key=_field(FIRST, "notes", version)).set_value(note).run()
        assert [_value(app, name) for name in ("full_first", "full_second", "handicap_first", "handicap_second")] == [None] * 4
    _button(app, _field(FIRST, "save", version)).click().run()
    assert not app.error and (world.own("full").line, world.own("full").first, world.own("full").book) == (223.5, None, "Betclic")
    assert (world.own("handicap").line, world.own("handicap").first) == (-6.5, None)


@pytest.mark.parametrize("saved", [True, False])
def test_a_fetched_line_can_be_emptied(world, saved):
    app = _save_all(world.fetch()) if saved else world.fetch()
    version = _version(app)
    app.text_input(key=_field(FIRST, "line", version)).set_value("").run()
    app.text_input(key=_field(FIRST, "notes", version)).set_value("no total here").run()
    assert _value(app, "line") == "" and _value(app, "full_first") is None
    _button(app, _field(FIRST, "save", version)).click().run()
    assert not app.error and world.saved[FIRST]["line"] is None and world.saved[FIRST]["total_line"] == 55.5


def test_an_odd_that_i_changed_first_goes_with_its_old_line_only_where_it_was_fetched(world):
    app = world.fetch()
    version = _version(app)
    app.number_input(key=_field(FIRST, "full_first", version)).set_value(1.95).run()
    app.text_input(key=_field(FIRST, "line", version)).set_value("223").run()
    assert (_value(app, "full_first"), _value(app, "full_second")) == (1.95, None)


def test_a_new_fetch_replaces_what_the_last_one_put_into_the_fields(world):
    """With something unsaved the fields are not drawn anew. An old fetched line must not pass for one that I typed now."""
    app = world.fetch()
    version = _version(app)
    app.text_input(key=_field(FIRST, "notes", version)).set_value("mine").run()
    app.text_input(key=_field(FIRST, "home_line", version)).set_value("29.5").run()
    world.at(20)
    world.shows(totals=(223.0, 214.0))
    app = world.fetch(app)
    assert [_value(app, name) for name in ("line", "notes", "home_line")] == ["223.0", "mine", "29.5"]
    _button(app, _field(FIRST, "save", _version(app))).click().run()
    assert not app.error, [item.value for item in app.error]
    own = world.own("full")
    assert (own.line, own.first, own.source, own.book, own.line_at) == (223.0, 1.9, "oddspapi", FORTUNA, NOW + 20 * MINUTE)
    assert world.saved[FIRST]["home_line"] == 29.5 and world.own("q1_home") is None  # Typed without odds.


def test_a_fetch_in_another_tab_leaves_my_fields_with_their_own_origin(world):
    app = world.fetch()
    world.at(20)
    world.shows(totals=(223.0, 214.0))
    world.fetch()  # Another tab.
    app.text_input(key=_field(FIRST, "notes", _version(app))).set_value("x").run()
    assert _value(app, "line") == "221.5"
    _button(app, _field(FIRST, "save", _version(app))).click().run()
    own = world.own("full")
    assert (own.line, own.source, own.book, own.line_at) == (221.5, "oddspapi", FORTUNA, NOW)


def test_a_click_during_the_fetch_does_not_lose_its_answer(world, monkeypatch):
    """Streamlit stops the script at its next call when something is clicked; the answer is there on the next run."""
    from streamlit.runtime.scriptrunner import get_script_run_ctx
    from streamlit.runtime.scriptrunner_utils.script_requests import RerunData

    whole, stops = pregame.fetch, [True]

    def interrupted(*args, **more):
        done = whole(*args, **more)
        if stops:
            stops.clear()
            context = get_script_run_ctx()
            context.script_requests.request_rerun(RerunData(query_string="", page_script_hash=context.page_script_hash))
        return done

    monkeypatch.setattr(pregame, "fetch", interrupted)
    app = world.fetch()
    app.run()
    assert _value(app, "line") == "221.5" and "The empty fields of 2 games were filled" in _texts(app) and len(world.service.asked) == 4


def test_a_busy_market_file_is_not_called_saved(world, monkeypatch):
    app = world.fetch()
    monkeypatch.setattr(extra_inputs.market_store, "save", lambda *_, **__: (_ for _ in ()).throw(market_store.MarketError("The file is busy")))
    _button(app, f"fetch_save_{SLATE_DAY}").click().run()
    said = " ".join(item.value for item in app.success)
    assert "without their odds" in said and "total 221.5" in said and "1.90" not in said and "winner" not in said
    assert "The file is busy" in _texts(app) or any("busy" in item.value for item in (*app.error, *app.warning))


def test_saving_lines_does_not_renew_the_time_of_the_player_statuses(world):
    app = _open("inputs")
    side = next(side for side in ("home", "away") if any(f"{side}_status" in (item.key or "") for item in app.button_group))
    app.checkbox(key=_wizard(SLATE_DAY, 0, FIRST, f"{side}_checked")).check().run()
    _button(app, _wizard(SLATE_DAY, 0, FIRST, "save")).click().run()
    typed = world.saved[FIRST]["saved_at_utc"]
    world.at(30)
    _save_all(world.fetch(_open("inputs")))
    assert world.saved[FIRST]["line"] == 221.5 and world.saved[FIRST]["saved_at_utc"] == typed != world.saved[SECOND]["saved_at_utc"]
