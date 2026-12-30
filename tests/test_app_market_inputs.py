"""What Inputs takes beside the lines: odds, winner, handicap, market line, marks, the player search and roster changes."""

from datetime import datetime, timedelta

import pytest

st = pytest.importorskip("streamlit")
from test_app_input_pages import (  # noqa: E402, F401
    _button,
    _clear_saved,
    _open,
    _texts,
    _wizard,
    app_dir,
    started,
)

from nba_win_estimator import app_inputs, market_store, market_values, roster  # noqa: E402
from nba_win_estimator.app import ui  # noqa: E402
from nba_win_estimator.app.demo import AS_OF, SLATE_DAY  # noqa: E402
from nba_win_estimator.app.finder import plain  # noqa: E402

FIRST, SECOND = "SYNTH-03", "SYNTH-04"
NOW = datetime.fromisoformat(AS_OF)


def _entries(folder):
    return market_store.read(market_store.store_path(folder))


def _values(folder):
    return market_values.read_values(_entries(folder))


def _game(folder, fixture=FIRST):
    return app_inputs.read_fixtures(folder).market[fixture]


def _opened(app):
    toggle = next(item for item in app.toggle if item.key.startswith("extra_fields_"))
    toggle.set_value(True).run()
    assert not app.exception, [error.value for error in app.exception]
    return app


def _save(app, fixture=FIRST, version=0):
    _button(app, _wizard(SLATE_DAY, version, fixture, "save")).click().run()
    assert not app.exception and not app.error, [item.value for item in app.error]
    return app


def _field(fixture, name, version=0):
    return _wizard(SLATE_DAY, version, fixture, name)


def test_a_whole_number_becomes_a_half_point_at_once_and_a_typed_decimal_stays_whole(app_dir):  # noqa: F811
    _clear_saved(app_dir)
    app = _open("inputs")
    app.text_input(key=_field(FIRST, "line")).set_value("221").run()
    assert app.text_input(key=_field(FIRST, "line")).value == "221.5"
    assert "Will be saved: **221.5**" in _texts(app)
    app.text_input(key=_field(FIRST, "total_line")).set_value("55.0").run()
    assert app.text_input(key=_field(FIRST, "total_line")).value == "55.0"
    _save(app)
    saved = app_inputs.load_games(app_dir, SLATE_DAY)[FIRST]
    assert saved["line"] == 221.5 and saved["total_line"] == 55.0
    app = _open("inputs")  # Opened again, a whole line stays whole.
    assert app.text_input(key=_field(FIRST, "total_line")).value == "55.0"


def test_text_that_is_no_number_saves_nothing(app_dir):  # noqa: F811
    before = app_inputs.load_games(app_dir, SLATE_DAY)
    app = _open("inputs")
    app.text_input(key=_field(FIRST, "line")).set_value("22x").run()
    _button(app, _field(FIRST, "save")).click().run()
    assert app.error and app_inputs.load_games(app_dir, SLATE_DAY) == before


def test_the_extra_fields_are_folded_away_and_the_page_remembers_that_they_were_opened(app_dir):  # noqa: F811
    app = _open("inputs")
    assert not any("winner" in (item.key or "") for item in app.number_input)
    _opened(app)
    assert any("winner" in (item.key or "") for item in app.number_input)
    again = _open("inputs")
    assert any("winner" in (item.key or "") for item in again.number_input)


def test_odds_winner_handicap_and_market_line_are_saved_with_the_game(app_dir):  # noqa: F811
    app = _opened(_open("inputs"))
    for name, value in (("full_first", 1.91), ("full_second", 1.89), ("winner_first", 1.5), ("winner_second", 2.6),
                        ("handicap_first", 1.9), ("market_full", 228.0), ("books_full", 8), ("market_handicap", -6.5)):
        app.number_input(key=_field(FIRST, name)).set_value(value)
    app.text_input(key=_field(FIRST, "handicap_line")).set_value("-4").run()
    assert app.text_input(key=_field(FIRST, "handicap_line")).value == "-4.5"
    _save(app)
    values, game = _values(app_dir), _game(app_dir)
    own = {market: values.own[market_values.key(game, market)] for market in ("full", "winner", "handicap")}
    assert (own["full"].line, own["full"].first, own["full"].second) == (225.5, 1.91, 1.89)
    assert (own["winner"].line, own["winner"].first, own["winner"].second) == (None, 1.5, 2.6)
    assert (own["handicap"].line, own["handicap"].first, own["handicap"].second) == (-4.5, 1.9, 1.9)
    other = values.other[market_values.key(game, "full")]
    assert (other.line, other.books, other.own_line) == (228.0, 8, 225.5)  # The market line stays a whole number.
    # The two lines were typed far apart in time, so without a confirmation there is no comparison.
    assert values.other[market_values.key(game, "handicap")].line == -6.5
    # The forecast side is untouched: the saved row holds the same names as before.
    assert "winner" not in str(app_inputs.load_games(app_dir, SLATE_DAY)[FIRST])


def test_odds_outside_the_usual_sum_ask_for_a_look(app_dir):  # noqa: F811
    app = _opened(_open("inputs"))
    app.number_input(key=_field(FIRST, "full_first")).set_value(2.2)
    app.number_input(key=_field(FIRST, "full_second")).set_value(2.1).run()
    assert "Below 100%" in _texts(app)


def test_a_changed_line_drops_the_odds_of_the_old_one_while_the_fields_are_folded(app_dir):  # noqa: F811
    app = _open("inputs")
    app.text_input(key=_field(FIRST, "line")).set_value("230.5").run()
    _save(app)
    own = _values(app_dir).own[market_values.key(_game(app_dir), "full")]
    assert (own.line, own.first, own.second) == (230.5, None, None)
    assert "no longer used" in _texts(app)


def test_far_lines_ask_for_a_check_before_they_count(app_dir):  # noqa: F811
    app = _opened(_open("inputs"))
    app.number_input(key=_field(FIRST, "market_full")).set_value(229.5).run()
    app.checkbox(key=_field(FIRST, "both_now")).check().run()
    assert "3 points apart or more" in _texts(app)
    _save(app)
    values, name = _values(app_dir), market_values.key(_game(app_dir), "full")
    gap = market_values.gap_of(values.own[name], values.other[name])
    assert gap.shown and gap.unchecked and gap.side == "OVER" and gap.size == 4.0


def test_a_mark_is_one_click_and_can_be_taken_back(app_dir):  # noqa: F811
    app = _open("inputs")
    _button(app, f"{_field(FIRST, 'mark')}_reason_2").click().run()
    entries = [entry for entry in _entries(app_dir) if entry.kind == market_store.MARK]
    assert [entry.body["reason"] for entry in entries] == ["resting players"] and entries[0].body["active"]
    _button(app, f"{_field(FIRST, 'mark')}_remove_{entries[0].key}").click().run()
    assert not [entry for entry in _entries(app_dir) if entry.kind == market_store.MARK][-1].body["active"]


def test_another_tab_that_saved_odds_is_never_overwritten(app_dir):  # noqa: F811
    app = _opened(_open("inputs"))
    app.number_input(key=_field(FIRST, "winner_first")).set_value(1.7).run()
    game, entries = _game(app_dir), _entries(app_dir)
    change = market_values.own_change(entries, game, "winner", None, 1.6, 2.4)
    market_store.save(market_store.store_path(app_dir), [change], now=NOW)
    _button(app, _field(FIRST, "save")).click().run()
    assert not app.exception and "but not the odds" in "".join(str(item.value) for item in app.error)
    own = _values(app_dir).own[market_values.key(game, "winner")]
    assert (own.first, own.second) == (1.6, 2.4)


def test_the_table_takes_the_same_extra_fields(app_dir):  # noqa: F811
    app = _opened(_open("inputs"))
    app.radio(key=f"inputs_mode_{SLATE_DAY}").set_value("Table").run()
    app.session_state[f"inputs_extra_{SLATE_DAY}_0"] = {
        "edited_rows": {1: {"Home wins": 1.95, "Away wins": 1.92, "Home handicap": "2"}}, "added_rows": [], "deleted_rows": []}
    app.run()
    _button(app, f"save_{SLATE_DAY}").click().run()
    assert not app.exception and not app.error, [item.value for item in app.error]
    values, game = _values(app_dir), _game(app_dir, SECOND)
    own = values.own[market_values.key(game, "winner")]
    assert (own.first, own.second) == (1.95, 1.92)
    assert values.own[market_values.key(game, "handicap")].line == 2.5


def test_the_open_table_keeps_the_odds_that_stand_in_it_and_refuses_a_closing_value_too_early(app_dir):  # noqa: F811
    app = _opened(_open("inputs"))
    app.radio(key=f"inputs_mode_{SLATE_DAY}").set_value("Table").run()
    edit = lambda name, row: app.session_state.__setitem__(  # noqa: E731
        f"{name}_{SLATE_DAY}_{app.session_state[f'inputs_version_{SLATE_DAY}'] if f'inputs_version_{SLATE_DAY}' in app.session_state else 0}",
        {"edited_rows": {1: row}, "added_rows": [], "deleted_rows": []})
    edit("inputs", {"Total line": "226.5"})
    edit("inputs_extra", {"Total over": 1.88, "Total under": 1.92})
    app.run()
    _button(app, f"save_{SLATE_DAY}").click().run()
    edit("inputs", {"Total line": "227.5"})  # Only the line: the odds beside it are visible, so they are saved with it.
    app.run()
    _button(app, f"save_{SLATE_DAY}").click().run()
    assert not app.exception and not app.error, [item.value for item in app.error]
    own = _values(app_dir).own[market_values.key(_game(app_dir, SECOND), "full")]
    assert (own.line, own.first, own.second) == (227.5, 1.88, 1.92)
    before = len(_entries(app_dir))
    edit("inputs_extra", {"Closing odds home": 1.95, "Closing odds away": 1.92})
    app.run()
    _button(app, f"save_{SLATE_DAY}").click().run()
    assert app.error and len(_entries(app_dir)) == before


# --- The search ------------------------------------------------------------------------------------------------


def test_names_are_compared_without_accents_and_case():
    assert plain("Nikola JOKIĆ") == "nikola jokic" and plain("Luka Dončić") == "luka doncic"


def test_a_player_is_found_by_a_part_of_his_name_and_his_status_saved(app_dir):  # noqa: F811
    _clear_saved(app_dir)
    app = _open("inputs")
    app.text_input(key=f"finder_{SLATE_DAY}").set_value("chi-4").run()
    control = next(item for item in app.button_group if (item.key or "").startswith(f"finder_{SLATE_DAY}_") and "CHI-4" in item.key)
    control.set_value("Out").run()
    assert "Set here, not saved yet" in "".join(item.proto.title for item in app.info)
    _button(app, f"finder_save_{SLATE_DAY}").click().run()
    assert not app.exception and not app.error
    saved = app_inputs.load_games(app_dir, SLATE_DAY)
    row = saved[SECOND]
    # CHI-2 is out by a roster change, so the flag counts two; the other team stays unchecked.
    assert row["home_checked"] and row["home_missing"] == "2+" and not row.get("away_checked")
    assert FIRST not in saved
    assert app.text_input(key=f"finder_{SLATE_DAY}").value == ""  # Ready for the next name.


def test_every_team_can_be_marked_as_checked_with_the_statuses_shown(app_dir):  # noqa: F811
    _clear_saved(app_dir)
    app = _open("inputs")
    app.text_input(key=f"finder_{SLATE_DAY}").set_value("mia-1").run()
    next(item for item in app.button_group if "MIA-1" in (item.key or "") and item.key.startswith("finder_")).set_value("Uncertain").run()
    _button(app, f"finder_every_{SLATE_DAY}").click().run()
    saved = app_inputs.load_games(app_dir, SLATE_DAY)
    assert all(saved[fixture][f"{side}_checked"] for fixture in (FIRST, SECOND) for side in ("home", "away"))
    assert saved[SECOND]["away_missing"] == "0"  # Uncertain counts as playing in the flag.


def test_a_player_without_a_listing_is_named(app_dir):  # noqa: F811
    app = _open("inputs")
    app.text_input(key=f"finder_{SLATE_DAY}").set_value("BOS-3").run()
    assert "Not listed, so no status is needed" in _texts(app) and "no game on this date" in _texts(app)
    app.text_input(key=f"finder_{SLATE_DAY}").set_value("Nobody Such").run()
    assert "Nobody with this name" in _texts(app)


# --- Roster changes --------------------------------------------------------------------------------------------


def _pick(app, name, value):
    app.selectbox(key=next(item.key for item in app.selectbox if (item.key or "").startswith("roster_") and item.key.endswith(name))
                  ).select(value).run()
    assert not app.exception, [error.value for error in app.exception]


def _bodies(folder):
    return {item.athlete_name: item for item in roster.items(_entries(folder))}


def test_a_trade_is_entered_team_first_and_writes_both_sides(app_dir):  # noqa: F811
    app = _open("inputs")
    _pick(app, "_team", "DEN")
    _pick(app, "_player_DEN", "demo-DEN-2")
    assert not any((item.key or "").endswith("_new_team") for item in app.selectbox)  # Only what the choice needs.
    _pick(app, "_action", "traded")
    _pick(app, "_new_team", "LAL")
    _button(app, "roster_save").click().run()
    item = _bodies(app_dir)["Demo player DEN-2"]
    assert (item.team, item.other_team, item.action) == ("DEN", "LAL", "traded")
    assert (item.old_team, item.new_team) == ("DEN", "LAL")
    # He is out in tonight's game at once, with the reason, and still in the list of the core five.
    assert "traded" in _texts(app).lower()


def test_several_rows_are_saved_together(app_dir):  # noqa: F811
    app = _open("inputs")
    for player in ("DEN-2", "DEN-3"):
        _pick(app, "_team", "DEN")
        _pick(app, "_player_DEN", f"demo-{player}")
        _pick(app, "_action", "waived")
        if player == "DEN-2":
            _button(app, "roster_more").click().run()
            assert "Demo player DEN-2" not in _bodies(app_dir)
    _button(app, "roster_save").click().run()
    assert {"Demo player DEN-2", "Demo player DEN-3"} <= set(_bodies(app_dir))


def test_a_new_name_can_be_signed_and_an_entry_ended(app_dir):  # noqa: F811
    app = _open("inputs")
    _pick(app, "_team", "DEN")
    _pick(app, "_action", "signed")
    _pick(app, "_signed", "Another player, type the name")
    app.text_input(key=next(item.key for item in app.text_input if (item.key or "").endswith("_new_name"))).set_value("Demo Rookie").run()
    _button(app, "roster_save").click().run()
    assert _bodies(app_dir)["Demo Rookie"].new_team == "DEN"
    end = next(item for item in app.button if (item.key or "").startswith("roster_end_demo-out"))
    end.click().run()
    assert _bodies(app_dir)["Demo player CHI-2"].ended == NOW.date()
    assert len([entry for entry in _entries(app_dir) if entry.key == "demo-out"]) == 2  # Every version stays.


def test_a_move_seen_in_the_box_scores_is_proposed_and_confirmed(app_dir):  # noqa: F811
    app = _open("inputs")
    assert "**Demo player MIA-10** has played for MIA since 2026-01-09, before for NYK" in _texts(app)
    _button(app, "roster_yes_demo-MIA-10").click().run()
    item = _bodies(app_dir)["Demo player MIA-10"]
    assert (item.team, item.new_team, str(item.start)) == ("NYK", "MIA", "2026-01-09")
    assert not any(button.key == "roster_yes_demo-MIA-10" for button in app.button)


def test_the_search_fills_in_the_team_and_the_player(app_dir):  # noqa: F811
    app = _open("inputs")
    app.text_input(key=next(item.key for item in app.text_input if (item.key or "").startswith("roster_") and item.key.endswith("_search"))
                   ).set_value("lal-3").run()
    next(item for item in app.button if (item.key or "").endswith("hit_demo-LAL-3")).click().run()
    assert next(item.value for item in app.selectbox if (item.key or "").endswith("_team") and item.key.startswith("roster_")) == "LAL"
    assert next(item.value for item in app.selectbox if (item.key or "").endswith("_player_LAL")) == "demo-LAL-3"


def test_a_day_without_games_offers_the_next_one(app_dir, started, monkeypatch):  # noqa: F811
    monkeypatch.setattr(ui, "now", lambda: NOW + timedelta(days=1))
    app = _open("inputs")
    assert "**2026-01-19** (9 games)" in _texts(app)
    _button(app, "inputs_next_day").click().run()
    assert [(step.operation, step.game_date) for step in started[0]["steps"]] == [("daily", "2026-01-19")]
