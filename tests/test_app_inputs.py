"""The app's input store: validation reuse, atomic writes, refusal while running, and the workbook readers' shapes.

Every fixture, team pairing and score here is fictional.
"""

import json
import os
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from nba_win_estimator import app_inputs, closing_lines
from nba_win_estimator.forecast_ledger import QUEUE_COLUMNS, fixture_key, write_csv
from nba_win_estimator.journal_views import CONFLICT_COLUMNS, RESULT_VIEW_COLUMNS
from nba_win_estimator.q1_market import FIXTURE_COLUMNS as Q1_FIXTURE_COLUMNS
from nba_win_estimator.q1_market import RESULT_COLUMNS as Q1_RESULT_COLUMNS
from nba_win_estimator.q1_market import flag_value
from nba_win_estimator.v41_market import FIXTURE_COLUMNS as MARKET_FIXTURE_COLUMNS
from nba_win_estimator.workbook_input import (
    RESULT_HEADERS,
    read_market_inputs,
    read_q1_workbook,
    read_workbook_inputs,
)

REPOSITORY = Path(__file__).resolve().parents[1]
V41_DEMO = REPOSITORY / "excel" / "NBA_Win_Estimator_v4.1.xlsx"
Q1_DEMO = REPOSITORY / "excel" / "NBA_Q1_Estimator_v1.0.xlsx"
DAY = "2026-12-01"
TOMORROW = "2026-12-02"
GAMES = (
    ("SYNTH-11", DAY, "AAA", "BBB", "2026-12-02T00:30:00+00:00"),
    ("SYNTH-12", DAY, "CCC", "DDD", "2026-12-02T03:00:00+00:00"),
    ("SYNTH-13", TOMORROW, "EEE", "FFF", "2026-12-03T00:30:00+00:00"),
)
PAST = {"fixture_id": "SYNTH-01", "game_date": "2026-11-29", "home_team_id": "GGG", "away_team_id": "HHH",
        "tipoff_utc": "2026-11-30T00:30:00+00:00"}


def _identity(game):
    return dict(zip(("fixture_id", "game_date", "away_team_id", "home_team_id", "tipoff_utc"), game, strict=True))


@pytest.fixture
def data_dir(tmp_path):
    out = tmp_path / "exports" / "current"
    out.mkdir(parents=True)
    write_csv(out / "market_fixtures.csv", MARKET_FIXTURE_COLUMNS,
              [{**_identity(game), "fixture_state": "scheduled", "status": "No line stored"} for game in GAMES])
    # SYNTH-12 is not eligible for Q1 inputs (a neutral site, say), so the Q1 export leaves it out.
    write_csv(out / "q1_fixtures.csv", Q1_FIXTURE_COLUMNS,
              [{**_identity(game), "status": "No Q1 inputs stored"} for game in GAMES if game[0] != "SYNTH-12"])
    write_csv(out / "results_queue.csv", RESULT_VIEW_COLUMNS,
              [{**PAST, "fixture_key": fixture_key(PAST), "result_status": "awaiting_result", "can_report": True}])
    write_csv(out / "model_registry.csv", ("model_version", "status", "is_active"),
              [{"model_version": "v3", "status": "Benchmark", "is_active": 1},
               {"model_version": "synthetic-candidate", "status": "Candidate", "is_active": 0},
               {"model_version": "synthetic-active-ensemble", "status": "Active ensemble", "is_active": 0},
               {"model_version": "v40-ensemble-20261218-0000000000000002", "status": "Candidate", "is_active": 0},
               {"model_version": "v40-ensemble-20261219-0000000000000003", "status": "Eligible", "is_active": 0}])
    write_csv(out / "q1_model_registry.csv", ("model_version", "is_active"),
              [{"model_version": "synthetic-b0", "is_active": 1}, {"model_version": "synthetic-ridge", "is_active": 0}])
    write_csv(out / "result_conflicts.csv", CONFLICT_COLUMNS, [{"conflict_id": "c-full", **PAST}])
    write_csv(out / "q1_results.csv", Q1_RESULT_COLUMNS, [{"fixture_id": "SYNTH-01", "conflict_id": "c-q1"}])
    return tmp_path


def _row(game, **values):
    return {**{key: value for key, value in _identity(game).items() if key != "tipoff_utc"}, **values}


def test_input_source_defaults_to_the_workbooks_and_rejects_an_invalid_file(data_dir):
    assert app_inputs.input_source(data_dir) == "workbook"
    path = data_dir / "inputs" / "input_source.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"format": 1, "input_source": "excel"}), encoding="utf-8")
    with pytest.raises(ValueError, match="input_source"):
        app_inputs.input_source(data_dir)
    path.write_text("{broken", encoding="utf-8")
    with pytest.raises(ValueError, match="could not be read"):
        app_inputs.input_source(data_dir)
    app_inputs.set_input_source(data_dir, "app")
    assert app_inputs.input_source(data_dir) == "app"


def test_games_are_validated_with_the_import_validators_and_nothing_is_written_on_any_error(data_dir):
    first, second, _ = GAMES
    with pytest.raises(app_inputs.InputError) as raised:
        app_inputs.save_games(data_dir, DAY, [
            _row(first, line=221.3, home_missing="3 players"),
            _row(second, total_line=55.5),
        ])
    errors = raised.value.errors
    assert any("multiple of 0.5" in error for error in errors)
    assert any("Q1 inputs cover regular-season games" in error for error in errors)
    assert not (data_dir / "inputs").exists()

    with pytest.raises(app_inputs.InputError, match="between 30 and 90"):
        app_inputs.save_games(data_dir, DAY, [_row(first, total_line=120)])
    with pytest.raises(app_inputs.InputError, match="differ from the fixture export"):
        app_inputs.save_games(data_dir, DAY, [{**_row(first), "home_team_id": "ZZZ", "line": 220}])
    with pytest.raises(app_inputs.InputError, match="not listed in the fixture exports"):
        app_inputs.save_games(data_dir, DAY, [{**_row(first), "fixture_id": "SYNTH-99", "line": 220}])

    record = app_inputs.save_games(data_dir, DAY, [
        _row(first, line=221.5, notes="opening", home_missing=2, away_missing="0", total_line=54.0, home_line=27.5),
        _row(second, line=float("nan"), notes=""),
    ])
    saved, = record["games"]
    assert saved["home_missing"] == "2+" and saved["away_missing"] == "0" and saved["away_line"] is None
    assert app_inputs.load_games(data_dir, DAY)["SYNTH-11"]["line"] == 221.5
    assert not list((data_dir / "inputs" / "games").glob("*.tmp"))


def test_saving_is_refused_while_an_operation_runs(data_dir):
    runs = data_dir / "app" / "runs"
    runs.mkdir(parents=True)
    (runs / "active.json").write_text(json.dumps({"run_id": "x", "pid": os.getpid(), "label": "Daily Update"}),
                                      encoding="utf-8")
    with pytest.raises(app_inputs.InputError, match="Daily Update started from the app is running"):
        app_inputs.save_games(data_dir, DAY, [_row(GAMES[0], line=220.5)])
    with pytest.raises(app_inputs.InputError):
        app_inputs.save_settings(data_dir, app_inputs.empty_settings())
    with pytest.raises(app_inputs.InputError):
        app_inputs.set_input_source(data_dir, "app")
    # A run whose process has ended no longer blocks saving.
    (runs / "active.json").write_text(json.dumps({"run_id": "x", "pid": 2 ** 30}), encoding="utf-8")
    app_inputs.save_games(data_dir, DAY, [_row(GAMES[0], line=220.5)])


def test_settings_use_the_control_panel_validators(data_dir):
    settings = app_inputs.empty_settings()
    settings["training"].update(review_after=500, train_after=400)
    settings["market"]["odds"] = 15
    settings["q1"]["margin"] = 0.9
    with pytest.raises(app_inputs.InputError) as raised:
        app_inputs.save_settings(data_dir, settings)
    assert len(raised.value.errors) == 3
    assert "must not exceed the training threshold" in raised.value.errors[0]
    with pytest.raises(app_inputs.InputError, match="Unknown market setting"):
        app_inputs.save_settings(data_dir, {"market": {"per_game_odds": 2.0}})
    settings = app_inputs.empty_settings()
    settings["training"].update(window="Rolling", rolling_seasons=3.0, auto_train="On")
    settings["market"].update(odds=1.9, b_ev="")
    app_inputs.save_settings(data_dir, settings)
    loaded = app_inputs.load_settings(data_dir)
    assert loaded["training"]["rolling_seasons"] == 3 and loaded["market"]["b_ev"] is None


def test_results_reuse_the_manual_score_checks(data_dir):
    key = fixture_key(PAST)
    with pytest.raises(app_inputs.InputError, match="cannot be tied"):
        app_inputs.save_results(data_dir, [{**PAST, "fixture_key": key, "home_score": 101, "away_score": 101}])
    with pytest.raises(app_inputs.InputError, match="above 250"):
        app_inputs.save_results(data_dir, [{**PAST, "fixture_key": key, "home_score": 301, "away_score": 99}])
    with pytest.raises(app_inputs.InputError, match="not in the results queue"):
        app_inputs.save_results(data_dir, [{**PAST, "fixture_key": "other", "home_score": 101, "away_score": 99}])
    app_inputs.save_results(data_dir, [{**PAST, "fixture_key": key, "home_score": 101.0, "away_score": 99}])
    assert app_inputs.load_results(data_dir)[key]["home_score"] == 101
    app_inputs.save_results(data_dir, [{**PAST, "fixture_key": key, "home_score": None, "away_score": None}])
    assert app_inputs.load_results(data_dir) == {}


def test_app_inputs_have_exactly_the_workbook_readers_shapes(data_dir):
    first, second, third = GAMES
    app_inputs.save_games(data_dir, DAY, [_row(first, line=221.0, notes="n", home_missing="1", total_line=54.5),
                                          _row(second, line=219.5)])
    app_inputs.save_games(data_dir, TOMORROW, [_row(third, away_line=26.5, q1_notes="late news")])
    app_inputs.save_results(data_dir, [{**PAST, "fixture_key": fixture_key(PAST), "home_score": 110,
                                        "away_score": 104}])
    controls, entries, market, q1 = app_inputs.read_app_inputs(data_dir)

    workbook_controls, _ = read_workbook_inputs(V41_DEMO)
    workbook_market = read_market_inputs(V41_DEMO)
    workbook_q1 = read_q1_workbook(Q1_DEMO)
    assert controls.keys() == workbook_controls.keys()
    assert market.keys() == workbook_market.keys() and market["controls"].keys() == workbook_market["controls"].keys()
    assert q1.keys() == workbook_q1.keys() and q1["controls"].keys() == workbook_q1["controls"].keys()
    for ours, theirs in ((market["entries"], workbook_market["entries"]), (q1["entries"], workbook_q1["entries"])):
        assert ours and all(row.keys() == theirs[0].keys() for row in ours)
    assert set(entries[0]) == set(RESULT_HEADERS.values())

    assert [row["fixture_id"] for row in market["entries"]] == ["SYNTH-11", "SYNTH-12"]
    assert market["entries"][0]["line"] == 221 and type(market["entries"][0]["line"]) is int
    assert [row["fixture_id"] for row in q1["entries"]] == ["SYNTH-11", "SYNTH-13"]
    assert q1["entries"][1]["notes"] == "late news" and q1["entries"][1]["home_missing"] is None
    assert entries[0]["fixture_key"] == fixture_key(entries[0])


def test_only_fixtures_listed_by_the_exports_are_submitted(data_dir):
    app_inputs.save_games(data_dir, DAY, [_row(GAMES[0], line=221.5), _row(GAMES[1], line=219.5)])
    out = data_dir / "exports" / "current"
    write_csv(out / "market_fixtures.csv", MARKET_FIXTURE_COLUMNS,
              [{**_identity(GAMES[0]), "away_team_id": "ZZZ"}])  # The fixture changed; SYNTH-12 left the window.
    _, _, market, _ = app_inputs.read_app_inputs(data_dir)
    assert market["entries"] == []


def test_a_request_fills_the_operation_keys_of_the_right_block(data_dir):
    controls, _, _, q1 = app_inputs.read_app_inputs(data_dir, {
        "operation": "resolve", "values": {"target": "q1", "conflict_id": "c-q1",
                                           "conflict_preference": "ESPN", "reason": "Checked the box score"}})
    assert controls["conflict_id"] is None
    assert q1["controls"]["conflict_id"] == "c-q1" and q1["controls"]["reason"] == "Checked the box score"
    controls, _, _, q1 = app_inputs.read_app_inputs(data_dir, {
        "operation": "force", "values": {"refresh_start": "2026-11-20", "refresh_end": "2026-11-25"}})
    assert (controls["refresh_start"], controls["refresh_end"]) == ("2026-11-20", "2026-11-25")
    assert q1["controls"]["model_id"] is None


@pytest.mark.parametrize(("request_value", "message"), [
    ({"operation": "drop-tables"}, "Unknown operation"),
    ({"operation": "model", "values": {"model_id": "made-up", "reason": "x"}}, "registered model"),
    ({"operation": "model", "values": {"model_id": "v3", "reason": "x"}}, "registered model"),
    ({"operation": "model", "values": {"model_id": "synthetic-active-ensemble", "reason": "x"}}, "registered model"),
    ({"operation": "model", "values": {"model_id": "v40-ensemble-20261218-0000000000000002", "reason": "x"}},
     "registered model"),
    ({"operation": "model", "values": {"model_id": "synthetic-candidate", "reason": ""}}, "Enter a reason"),
    ({"operation": "model", "values": {"model_id": "ROLLBACK", "reason": "r" * 501}}, "at most 500"),
    ({"operation": "model-q1", "values": {"model_id": "synthetic-b0", "reason": "x"}}, "registered Q1 model"),
    ({"operation": "force", "values": {"refresh_start": "2026-11-25", "refresh_end": "2026-11-20"}}, "not be after"),
    ({"operation": "force", "values": {"refresh_start": "2026-11-25", "refresh_end": "2027-01-20"}}, "future"),
    ({"operation": "force", "values": {"refresh_start": "yesterday", "refresh_end": "2026-11-20"}}, "complete"),
    ({"operation": "resolve", "values": {"target": "full", "conflict_id": "c-q1", "conflict_preference": "api",
                                         "reason": "x"}}, "open conflict"),
    ({"operation": "resolve", "values": {"target": "q1", "conflict_id": "c-q1", "conflict_preference": "api",
                                         "reason": "x"}}, "BALLDONTLIE or ESPN"),
    ({"operation": "daily", "values": {"model_id": "v3"}}, "does not take"),
    ({"operation": "full", "confirmation": "yes"}, "Type FULL"),
    ({"operation": "train", "values": {"reason": 5}}, "must be text"),
])
def test_requests_are_rejected_before_a_run_starts(data_dir, request_value, message):
    request = {"format": 1, **request_value}
    with pytest.raises(app_inputs.InputError, match=message):
        app_inputs.validate_request(data_dir, request, today=date(2026, 12, 1))


def test_valid_requests_pass(data_dir):
    for request in (
        {"operation": "model", "values": {"model_id": "synthetic-candidate", "reason": "Gate passed"},
         "confirmation": "CONFIRM"},
        {"operation": "model", "values": {"model_id": "ROLLBACK SHADOW", "reason": "Back"}},
        {"operation": "model", "values": {"model_id": "ROLLBACK SHADOW WITHOUT Q1", "reason": "Back"}},
        {"operation": "model", "values": {"model_id": "v40-ensemble-20261219-0000000000000003", "reason": "Passed"},
         "confirmation": "CONFIRM"},
        {"operation": "model-q1", "values": {"model_id": "synthetic-ridge", "reason": "Gate passed"}},
        {"operation": "resolve", "values": {"target": "full", "conflict_id": "c-full", "conflict_preference": "manual",
                                            "reason": "Official box score"}},
        {"operation": "force", "values": {"refresh_start": "2026-11-20", "refresh_end": "2026-11-30"}},
        {"operation": "full", "confirmation": "FULL"},
        {"operation": "daily"},
    ):
        app_inputs.validate_request(data_dir, {"format": 1, **request}, today=date(2026, 12, 1))


def test_settings_are_copied_once_from_the_workbooks_and_never_lines_or_flags(data_dir):
    copied = app_inputs.copy_workbook_settings(V41_DEMO, Q1_DEMO)
    assert copied["training"]["review_after"] == 100 and copied["market"]["odds"] == 1.85
    assert copied["q1"]["min_games"] == 300 and "model_id" not in copied["q1"]
    record = app_inputs.set_input_source(data_dir, "app", settings=copied,
                                         copied_from={"workbook": V41_DEMO.name, "q1_workbook": Q1_DEMO.name})
    assert record["settings_copied_from"]["workbook"] == V41_DEMO.name
    assert app_inputs.load_settings(data_dir) == copied
    assert not (data_dir / "inputs" / "games").exists() and not (data_dir / "inputs" / "results.json").exists()

    changed = app_inputs.load_settings(data_dir)
    changed["market"]["odds"] = 1.9
    app_inputs.save_settings(data_dir, changed)
    app_inputs.set_input_source(data_dir, "workbook")
    app_inputs.set_input_source(data_dir, "app", settings=copied)  # Saved settings are kept: the copy is one-time.
    assert app_inputs.load_settings(data_dir)["market"]["odds"] == 1.9
    differences = app_inputs.settings_differences(app_inputs.load_settings(data_dir), copied)
    assert differences == [{"block": "market", "setting": "odds", "app": 1.9, "workbook": 1.85}]


def test_workbook_candidates_rank_layouts_and_skip_archived_copies(tmp_path):
    from test_launcher_workbooks import Q1, V32, V41, V42, _book

    _book(tmp_path / "NBA_Win_Estimator_DAILY.xlsx", V32)
    _book(tmp_path / "NBA_Win_Estimator_V41_DAILY.xlsx", V41)
    _book(tmp_path / "NBA_Win_Estimator_V41_before_Q1.xlsx", V41)
    _book(tmp_path / "v42.xlsx", V42)
    _book(tmp_path / "NBA_Q1_Estimator_DAILY.xlsx", Q1)
    candidates = app_inputs.workbook_candidates(tmp_path)
    assert [path.name for path in candidates["full"]] == ["NBA_Win_Estimator_V41_DAILY.xlsx",
                                                          "NBA_Win_Estimator_DAILY.xlsx"]
    assert [path.name for path in candidates["q1"]] == ["NBA_Q1_Estimator_DAILY.xlsx"]


def test_queue_columns_carry_the_identity_the_results_need():
    assert set(app_inputs.RESULT_IDENTITY) <= set(QUEUE_COLUMNS)


def _closing_listing(data_dir, *games):
    write_csv(data_dir / "exports" / "current" / closing_lines.FIXTURES_FILE, closing_lines.FIXTURE_COLUMNS,
              [{**_identity(game), "fixture_state": "scheduled", "total_line": 221.5, "total_side": "OVER"}
               for game in games])


def test_closing_lines_are_saved_from_tipoff_for_seven_days_for_listed_games_only(data_dir):
    first, second, _ = GAMES
    _closing_listing(data_dir, first)
    tipoff = datetime(2026, 12, 2, 0, 30, tzinfo=UTC)
    row = _row(first, closing_line=223.5, closing_q1_total=56.5)
    with pytest.raises(app_inputs.InputError, match="can be entered from tipoff"):
        app_inputs.save_games(data_dir, DAY, [row], now=tipoff - timedelta(minutes=1))
    with pytest.raises(app_inputs.InputError, match="up to 7 days after tipoff"):
        app_inputs.save_games(data_dir, DAY, [row], now=tipoff + timedelta(days=7, minutes=1))
    with pytest.raises(app_inputs.InputError, match="Closing lines are taken for games with a priced line"):
        app_inputs.save_games(data_dir, DAY, [_row(second, closing_line=219.5)], now=tipoff)
    with pytest.raises(app_inputs.InputError, match="between 30 and 90"):
        app_inputs.save_games(data_dir, DAY, [_row(first, closing_q1_total=95.5)], now=tipoff)

    app_inputs.save_games(data_dir, DAY, [_row(first, line=221.5, closing_line=None)], now=tipoff - timedelta(hours=2))
    # After the date, Daily Update lists the game for closing lines only; its saved line is kept as it was.
    write_csv(data_dir / "exports" / "current" / "market_fixtures.csv", MARKET_FIXTURE_COLUMNS, [])
    record = app_inputs.save_games(data_dir, DAY, [row | {"line": 221.5}], now=tipoff + timedelta(hours=3))
    saved, = record["games"]
    assert saved["line"] == 221.5 and saved["closing_line"] == 223.5 and saved["closing_q1_home"] is None
    with pytest.raises(app_inputs.InputError, match="not listed for market lines"):
        app_inputs.save_games(data_dir, DAY, [row | {"line": 222.5}], now=tipoff + timedelta(hours=3))

    entries = app_inputs.read_closing_entries(data_dir)
    assert [(entry["market"], entry["line"], entry["row"]) for entry in entries] == [
        ("total", 223.5, 1), ("q1_total", 56.5, 2)]
    assert entries[0]["fixture_id"] == "SYNTH-11" and entries[0]["home_team_id"] == "BBB"
    # The priced-line readers are unchanged and no longer submit the line of the game the listing dropped.
    _, _, market, _ = app_inputs.read_app_inputs(data_dir)
    assert market["entries"] == []
    _closing_listing(data_dir)
    assert app_inputs.read_closing_entries(data_dir) == []


@pytest.mark.parametrize("out", range(6))
def test_the_flag_from_ticked_players_is_the_stored_flag_rule(data_dir, out):
    names = [f"Player {index}" for index in range(out)]
    assert app_inputs.flag_from_ticks(names) == flag_value(out) == ("0", "1", "2+", "2+", "2+", "2+")[out]
    app_inputs.save_games(data_dir, DAY, [_row(GAMES[0], home_checked=True, home_out=names)])
    saved = app_inputs.load_games(data_dir, DAY)["SYNTH-11"]
    assert (saved["home_missing"], saved["home_out"], saved["home_checked"]) == (flag_value(out), names, True)
    assert saved["away_missing"] is None and "away_out" not in saved
    _, _, _, q1 = app_inputs.read_app_inputs(data_dir)
    entry, = q1["entries"]
    assert (entry["home_missing"], entry["away_missing"]) == (flag_value(out), None)


def test_ticks_check_a_side_and_must_agree_with_a_typed_flag(data_dir):
    game = GAMES[0]
    record = app_inputs.save_games(data_dir, DAY, [_row(game, away_out=["Player 1"], total_line=54.5)])
    assert record["games"][0]["away_missing"] == "1" and record["games"][0]["away_checked"] is True
    for row, message in ((_row(game, home_checked=True, home_out=["A"], home_missing="0"), "does not match"),
                         (_row(game, home_out=["A", "A"]), "distinct names"),
                         (_row(game, home_out=[f"P{index}" for index in range(6)]), "At most 5"),
                         (_row(game, home_out="A, B"), "list of names"),
                         (_row(game, home_checked="yes"), "on or off")):
        with pytest.raises(app_inputs.InputError, match=message):
            app_inputs.save_games(data_dir, DAY, [row])
    # Neither checked nor ticked: a flag typed in the table is kept as before, and none is made up.
    record = app_inputs.save_games(data_dir, DAY, [_row(game, home_missing="2+", total_line=54.5)])
    assert record["games"][0]["home_missing"] == "2+" and record["games"][0]["away_missing"] is None
    assert "home_checked" not in record["games"][0]


def test_save_game_replaces_one_game_and_keeps_the_others(data_dir):
    first, second, _ = GAMES
    app_inputs.save_games(data_dir, DAY, [_row(first, line=221.5), _row(second, line=219.5, notes="kept")])
    app_inputs.save_game(data_dir, DAY, _row(first, line=222.5))
    saved = app_inputs.load_games(data_dir, DAY)
    assert saved["SYNTH-11"]["line"] == 222.5 and saved["SYNTH-12"]["line"] == 219.5
    assert saved["SYNTH-12"]["notes"] == "kept"
    with pytest.raises(app_inputs.InputError, match="multiple of 0.5"):
        app_inputs.save_game(data_dir, DAY, _row(second, line=219.3))
    assert app_inputs.load_games(data_dir, DAY)["SYNTH-12"]["line"] == 219.5
    app_inputs.save_game(data_dir, DAY, _row(first))  # Nothing left: the game is removed, the other stays.
    assert list(app_inputs.load_games(data_dir, DAY)) == ["SYNTH-12"]


def test_the_injury_report_link_is_an_app_setting_never_compared_with_the_workbooks(data_dir):
    settings = app_inputs.empty_settings()
    assert app_inputs.injury_report_url(settings) == app_inputs.INJURY_REPORT_URL
    for url in ("http://example.org/report", "example.org", "https://", "https://x" * 100):
        settings["app"]["injury_report_url"] = url
        with pytest.raises(app_inputs.InputError, match="injury report link"):
            app_inputs.save_settings(data_dir, settings)
    settings["app"]["injury_report_url"] = "https://official.nba.com/nba-injury-report-2027-28-season/"
    app_inputs.save_settings(data_dir, settings)
    loaded = app_inputs.load_settings(data_dir)
    assert app_inputs.injury_report_url(loaded) == "https://official.nba.com/nba-injury-report-2027-28-season/"
    assert app_inputs.settings_differences(loaded, app_inputs.empty_settings()) == []
