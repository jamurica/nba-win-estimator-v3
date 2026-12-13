import csv
from datetime import date, timedelta

import pytest
from q1_synthetic import (
    CHAMPION,
    ENSEMBLE,
    FINAL_SEEN,
    HISTORY,
    ISSUE,
    LABELS,
    MAIN,
    NEUTRAL,
    OTHER,
    TIP,
    base_row,
    final,
    observation,
    scheduled,
    synthetic_payload,
)

from nba_win_estimator.data import Game
from nba_win_estimator.forecast_ledger import read_snapshot, settle_results, utc_text
from nba_win_estimator.model_registry import register_q1_model
from nba_win_estimator.q1_absence import CoreIndex
from nba_win_estimator.q1_data import PlayerLine, Q1Label, TeamPlayers
from nba_win_estimator.q1_live import (
    CORE_COLUMNS,
    Q1Context,
    api_reports,
    base_rows,
    core_lists,
    espn_reports,
    issue_q1,
    q1_step,
    record_q1,
)
from nba_win_estimator.q1_market import Q1Settings
from nba_win_estimator.q1_operational import Q1Model

MODEL = Q1Model.from_bytes(synthetic_payload())


def _issue(ledger, bases, *, moment=ISSUE, model=MODEL, labels=LABELS):
    context = Q1Context(model=model, labels=labels)
    return issue_q1(ledger, context, upcoming=[observation(item, seen=moment) for item in (MAIN, OTHER, NEUTRAL)],
                    bases=bases, history=HISTORY, issued_at=moment)


def test_base_rows_prefer_this_updates_ensemble_and_fall_back_to_the_champion():
    champion = [base_row(MAIN), base_row(OTHER)]
    ensemble = [base_row(MAIN, ensemble=True), {**base_row(OTHER, ensemble=True), "variant": "Elo"}]
    bases = base_rows(champion, ensemble)
    assert {key: source for key, (source, _) in bases.items()} == {MAIN.game_id: "ensemble",
                                                                   OTHER.game_id: "fallback_v3"}
    assert bases[MAIN.game_id][1]["model_version"] == ENSEMBLE


def test_issuance_scales_points_by_the_league_share_and_marks_the_source(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    scheduled(ledger)
    bases = base_rows([base_row(item) for item in (MAIN, OTHER, NEUTRAL)], [base_row(MAIN, ensemble=True)])
    status = _issue(ledger, bases)
    assert (status["q1_forecasts_issued"], status["q1_fallback_forecasts"]) == (2, 1)
    snapshot = read_snapshot(ledger, now=ISSUE)
    rows = {(row["fixture_id"], row["variant"]): row for row in snapshot.q1_forecasts}
    assert set(rows) == {(fixture.game_id, variant) for fixture in (MAIN, OTHER) for variant in ("b0", "b0_offsets")}
    b0 = rows[(MAIN.game_id, "b0")]
    assert b0["league_q1_share"] == pytest.approx(0.25)
    assert (b0["projected_home_q1"], b0["projected_away_q1"], b0["projected_total_q1"]) == pytest.approx(
        (28.75, 27.5, 56.25))
    assert (b0["source"], b0["base_model_version"]) == ("ensemble", ENSEMBLE)
    assert rows[(OTHER.game_id, "b0")]["source"] == "fallback_v3"
    assert rows[(OTHER.game_id, "b0")]["base_model_version"] == CHAMPION
    # Without flags B0+offsets is exactly B0 and is marked unconfirmed; no intercept is added.
    offsets = rows[(MAIN.game_id, "b0_offsets")]
    assert offsets["flag_status"] == "unconfirmed" and offsets["input_id"] is None
    assert (offsets["projected_home_q1"], offsets["projected_away_q1"]) == (b0["projected_home_q1"],
                                                                            b0["projected_away_q1"])
    assert offsets["generated_at_utc"] == b0["generated_at_utc"] == utc_text(ISSUE)
    # A repeated update adds nothing; a neutral-site fixture never gets a Q1 forecast.
    _issue(ledger, bases)
    assert len(read_snapshot(ledger, now=ISSUE).q1_forecasts) == 4


def test_issuance_without_a_model_or_a_league_share_stores_nothing(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    scheduled(ledger)
    bases = base_rows([base_row(MAIN)], [])
    assert _issue(ledger, bases, model=None)["q1_forecasts_issued"] == 0
    status = _issue(ledger, bases, labels={})
    assert status["q1_forecasts_issued"] == 0
    assert status["q1_skipped"] == [{"fixture_id": MAIN.game_id, "message": "No verified league Q1 share is available"},
                                    {"fixture_id": OTHER.game_id, "message": "No full-game forecast in this update"}]
    assert read_snapshot(ledger, now=ISSUE).q1_forecasts == []


def test_q1_scores_from_both_sources_are_recorded_once_for_tracked_fixtures(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    scheduled(ledger)
    _issue(ledger, base_rows([base_row(MAIN)], []))
    settle_results(ledger, observations=[final(), final(OTHER, (100, 99), ((25, 25, 25, 25), (20, 30, 25, 24)))],
                   now=FINAL_SEEN)
    api = api_reports([final(), final(OTHER, (100, 99), ((25, 25, 25, 25), (20, 30, 25, 24))),
                       observation(MAIN, "final", FINAL_SEEN, (112, 104))])
    assert [(row["fixture_id"], row["home_q1"], row["away_q1"]) for row in api] == [
        (MAIN.game_id, 30, 25), (OTHER.game_id, 25, 20)]
    context = Q1Context(labels={MAIN.game_id: Q1Label(MAIN.game_id, 29, 25, (29, 28, 28, 27), (25, 26, 27, 26),
                                                      "espn9", "schedule_identity", "1" * 64)},
                        label_observed={2027: utc_text(FINAL_SEEN + timedelta(hours=1))})
    game = Game(MAIN.game_id, 2027, MAIN.game_date, "BOS", "PHI", 112, 104)
    espn = espn_reports(context, [game])
    assert [(row["source"], row["home_q1"]) for row in espn] == [("espn", 29)]
    moment = FINAL_SEEN + timedelta(hours=2)
    snapshot, status = record_q1(ledger, reports=[*api, *espn], now=moment)
    # OTHER has no Q1 forecast or input, so its score is not stored.
    assert status["q1_results_recorded"] == 2
    assert {(row["fixture_id"], row["source"]) for row in snapshot.q1_results} == {
        (MAIN.game_id, "balldontlie"), (MAIN.game_id, "espn")}
    _, again = record_q1(ledger, reports=[*api, *espn], now=moment + timedelta(minutes=1))
    assert again["q1_results_recorded"] == 0
    # A report observed after the transaction is never stored.
    late = [{**api[0], "home_q1": 31, "observed_at_utc": utc_text(moment + timedelta(hours=1))}]
    _, status = record_q1(ledger, reports=late, now=moment + timedelta(minutes=2))
    assert status["q1_results_recorded"] == 0


def _box(game_id, day, team, side, minutes):
    lines = tuple(PlayerLine(f"{team}{index}", f"{team} Player {index}", value, index < 5, 10)
                  for index, value in enumerate(minutes))
    return TeamPlayers(game_id, day, 2027, team, side, lines)


def test_core_lists_use_player_boxes_from_earlier_dates_only(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    scheduled(ledger)
    boxes = {}
    for index in range(6):
        day = date(2026, 11, 20) + timedelta(days=index)
        boxes[(f"g{index}", "BOS")] = _box(f"g{index}", day, "BOS", "home", [36, 34, 32, 30, 28, 10])
    # A box on the fixture's own date never enters its core list.
    boxes[("same", "BOS")] = _box("same", MAIN.game_date, "BOS", "home", [0, 0, 0, 0, 0, 48])
    context = Q1Context(index=CoreIndex(boxes), boxes_through="2026-11-25")
    rows, names = core_lists(context, read_snapshot(ledger, now=ISSUE), now=ISSUE)
    home = [row for row in rows if row["fixture_id"] == MAIN.game_id and row["side"] == "home"]
    assert [row["athlete_name"] for row in home] == [f"BOS Player {index}" for index in range(5)]
    assert home[0]["window_games"] == 6 and home[0]["boxes_through"] == "2026-11-25"
    assert names[(MAIN.game_id, "home")].startswith("BOS Player 0, BOS Player 1")
    assert names[(MAIN.game_id, "away")] == ""
    assert not any(row["fixture_id"] == NEUTRAL.game_id for row in rows)
    assert core_lists(Q1Context(), read_snapshot(ledger, now=ISSUE), now=ISSUE) == ([], {})


def test_q1_step_imports_inputs_and_writes_every_export(tmp_path):
    data_dir = tmp_path / "data"
    output = tmp_path / "out"
    output.mkdir()
    ledger = output / "forecast_ledger.sqlite3"
    model = register_q1_model(data_dir, synthetic_payload(), reason="Synthetic test")
    scheduled(ledger)
    issued = _issue(ledger, base_rows([base_row(MAIN), base_row(OTHER)], []), model=model)
    entries = [{"row": 1, "fixture_id": MAIN.game_id, "game_date": "2026-12-01", "away_team_id": "PHI",
                "home_team_id": "BOS", "home_missing": "1", "away_missing": 0, "total_line": 50.5},
               {"row": 2, "fixture_id": "bdl:999", "game_date": "2026-12-01", "away_team_id": "PHI",
                "home_team_id": "BOS", "home_missing": "0"}]
    status = q1_step(data_dir, output, Q1Context(model=model), q1={"settings": Q1Settings(), "entries": entries},
                     observations=[], games=[], issued=issued, now=ISSUE + timedelta(minutes=5))
    assert (status["q1_inputs_recorded"], status["q1_input_issues"], status["q1_forecasts_issued"]) == (1, 1, 2)
    assert status["q1_model"] == model.model_version
    for name in ("q1_forecasts.csv", "q1_fixtures.csv", "q1_issues.csv", "q1_journal.csv", "q1_point_evaluation.csv",
                 "q1_market_evaluation.csv", "q1_results.csv", "q1_scenarios.csv", "q1_ladder.csv",
                 "q1_core_players.csv"):
        assert (output / name).is_file(), name
    with (output / "q1_core_players.csv").open(encoding="utf-8") as stream:
        assert tuple(next(csv.reader(stream))) == CORE_COLUMNS
    with (output / "q1_issues.csv").open(encoding="utf-8") as stream:
        issues = list(csv.DictReader(stream))
    assert [row["message"] for row in issues] == ["Fixture ID is not in the schedule"]
    with (output / "q1_forecasts.csv").open(encoding="utf-8") as stream:
        games = [row for row in csv.DictReader(stream) if row["row_type"] == "game"]
    shown = {row["fixture_id"]: row for row in games}
    assert set(shown) == {MAIN.game_id, OTHER.game_id}
    assert (shown[MAIN.game_id]["home_missing"], shown[MAIN.game_id]["flag_status"]) == ("1", "confirmed")
    assert shown[MAIN.game_id]["priced_variant"] == "b0_offsets" and shown[MAIN.game_id]["total_tier"] == "A"
    assert shown[OTHER.game_id]["flag_status"] == "unconfirmed" and shown[OTHER.game_id]["total_line"] == ""
    with (output / "q1_scenarios.csv").open(encoding="utf-8") as stream:
        scenarios = [row for row in csv.DictReader(stream) if row["fixture_id"] == MAIN.game_id]
    assert len(scenarios) == 9
    assert [row["entered"] for row in scenarios].count("Yes") == 1
    chosen = next(row for row in scenarios if row["entered"] == "Yes")
    assert (chosen["home_missing"], chosen["away_missing"]) == ("1", "0")
    with (output / "q1_ladder.csv").open(encoding="utf-8") as stream:
        ladder = list(csv.DictReader(stream))
    assert [int(row["offset"]) for row in ladder] == [-3, -2, -1, 0, 1, 2, 3]
    assert {row["market"] for row in ladder} == {"Q1 total"}


def test_tipoff_after_issuance_time_is_required(tmp_path):
    ledger = tmp_path / "journal.sqlite3"
    scheduled(ledger)
    status = _issue(ledger, base_rows([base_row(MAIN)], []), moment=TIP)
    assert status["q1_forecasts_issued"] == 0


# --- The Q1 Challenger -----------------------------------------------------------------------------------------


def _challenger_context(monkeypatch, *, model=MODEL, features=None):
    from q1_synthetic import challenger_feature, challenger_model

    from nba_win_estimator import q1_live

    rows = features if features is not None else {item.game_id: challenger_feature(item) for item in (MAIN, OTHER, NEUTRAL)}
    monkeypatch.setattr(q1_live, "challenger_features", lambda context, history, upcoming: rows)
    return Q1Context(model=model, challenger=challenger_model(), labels=LABELS)


def _issue_with(ledger, context, *, moment=ISSUE):
    return issue_q1(ledger, context, upcoming=[observation(item, seen=moment) for item in (MAIN, OTHER, NEUTRAL)],
                    bases=base_rows([base_row(MAIN), base_row(OTHER)], []), history=HISTORY, issued_at=moment)


def test_daily_issuance_stores_b0_offsets_and_the_challenger_at_one_time(tmp_path, monkeypatch):
    ledger = tmp_path / "journal.sqlite3"
    scheduled(ledger)
    context = _challenger_context(monkeypatch)
    status = _issue_with(ledger, context)
    assert (status["q1_forecasts_issued"], status["q1_challenger_issued"]) == (2, 2)
    snapshot = read_snapshot(ledger, now=ISSUE)
    ridges = {row["fixture_id"]: row for row in snapshot.q1_model_forecasts}
    assert set(ridges) == {MAIN.game_id, OTHER.game_id}
    stamps = {row["generated_at_utc"] for row in (*snapshot.q1_forecasts, *snapshot.q1_model_forecasts)}
    assert stamps == {utc_text(ISSUE)}
    ridge = ridges[MAIN.game_id]
    assert (ridge["variant"], ridge["source"], ridge["model_version"]) == ("ridge", "standalone",
                                                                         context.challenger.model_version)
    assert ridge["flag_status"] == "unconfirmed" and ridge["input_id"] is None
    assert (ridge["projected_home_q1"], ridge["projected_away_q1"]) == (ridge["base_home_q1"], ridge["base_away_q1"])
    assert ridge["projected_total_q1"] == pytest.approx(ridge["base_home_q1"] + ridge["base_away_q1"])
    # The Challenger reads no full-game forecast: nothing of the base rows is stored in its row.
    assert not any(key.startswith("base_model") or key == "league_q1_share" for key in ridge)
    _issue_with(ledger, context)
    assert len(read_snapshot(ledger, now=ISSUE).q1_model_forecasts) == 2


def test_a_challenger_failure_never_blocks_b0_and_the_challenger_needs_no_b0(tmp_path, monkeypatch):
    from nba_win_estimator import q1_live

    ledger = tmp_path / "journal.sqlite3"
    scheduled(ledger)
    context = _challenger_context(monkeypatch)

    def broken(context, history, upcoming):
        raise ValueError("synthetic feature failure")

    monkeypatch.setattr(q1_live, "challenger_features", broken)
    status = _issue_with(ledger, context)
    assert (status["q1_forecasts_issued"], status["q1_challenger_issued"]) == (2, 0)
    assert "Q1 Challenger forecasts were not issued. synthetic feature failure" in context.message
    other = tmp_path / "other.sqlite3"
    scheduled(other)
    status = _issue_with(other, _challenger_context(monkeypatch, model=None))
    assert (status["q1_forecasts_issued"], status["q1_challenger_issued"]) == (0, 2)
    third = tmp_path / "third.sqlite3"
    scheduled(third)
    missing = _issue_with(third, _challenger_context(monkeypatch, features={}))
    assert {row["message"] for row in missing["q1_skipped"]} == {"No Q1 Challenger features in this update"}


def _loader(*models):
    known = {model.model_version: model for model in models}

    def load(version):
        if version not in known:
            raise ValueError("Unknown Q1 model")
        return known[version]

    return load


def test_an_input_import_reissues_the_challenger_with_the_new_flags(tmp_path, monkeypatch):
    from nba_win_estimator.q1_market import import_q1_inputs

    ledger = tmp_path / "journal.sqlite3"
    scheduled(ledger)
    context = _challenger_context(monkeypatch)
    _issue_with(ledger, context)
    challenger = context.challenger
    moment = ISSUE + timedelta(minutes=5)
    entries = [{"row": 1, "fixture_id": MAIN.game_id, "game_date": "2026-12-01", "away_team_id": "PHI",
                "home_team_id": "BOS", "home_missing": "1", "away_missing": "2+", "total_line": 50.5}]
    snapshot, report = import_q1_inputs(ledger, entries, Q1Settings(), load=_loader(MODEL, challenger), now=moment)
    assert report.recorded == 1
    rows = sorted((row for row in snapshot.q1_model_forecasts if row["fixture_id"] == MAIN.game_id),
                  key=lambda row: row["generated_at_utc"])
    parent, child = rows
    assert child["generated_at_utc"] == utc_text(moment) and child["parent_forecast_id"] == parent["forecast_id"]
    assert (child["home_missing"], child["away_missing"], child["flag_status"]) == ("1", "2+", "confirmed")
    home_shift, away_shift = challenger.shifts(1, 2)
    assert child["projected_home_q1"] == pytest.approx(parent["base_home_q1"] + home_shift)
    assert child["projected_away_q1"] == pytest.approx(parent["base_away_q1"] + away_shift)
    assert child["input_id"] == snapshot.q1_inputs[-1]["input_id"]
    # B0 stays the active model, so B0+offsets prices the line; the Challenger is recorded alongside.
    signal = snapshot.q1_signals[-1]
    assert (signal["priced_variant"], signal["active_q1_model"]) == ("b0_offsets", "B0")
    assert signal["ridge"][challenger.model_version]["total"] == pytest.approx(child["projected_total_q1"])
    assert signal["ridge_forecast_ids"] == [child["forecast_id"]]


def test_a_promoted_challenger_prices_lines_with_its_own_forecast_and_residuals(tmp_path, monkeypatch):
    from nba_win_estimator.q1_market import PRICED, import_q1_inputs

    ledger = tmp_path / "journal.sqlite3"
    scheduled(ledger)
    context = _challenger_context(monkeypatch)
    _issue_with(ledger, context)
    challenger = context.challenger
    entries = [{"row": 1, "fixture_id": MAIN.game_id, "game_date": "2026-12-01", "away_team_id": "PHI",
                "home_team_id": "BOS", "home_missing": "0", "away_missing": "0", "total_line": 50.5}]
    snapshot, _ = import_q1_inputs(ledger, entries, Q1Settings(), load=_loader(MODEL, challenger),
                                   now=ISSUE + timedelta(minutes=5), active=challenger.model_version)
    signal = snapshot.q1_signals[-1]
    assert (signal["priced_variant"], signal["status"], signal["q1_model_version"]) == (
        "ridge", PRICED, challenger.model_version)
    total = signal["markets"]["total"]
    child = max((row for row in snapshot.q1_model_forecasts if row["fixture_id"] == MAIN.game_id),
                key=lambda row: row["generated_at_utc"])
    assert total["forecast"] == pytest.approx(child["projected_total_q1"])
    assert total["p_over"] is not None and total["fair_line"] is not None


def test_q1_step_writes_challenger_columns_scenarios_and_the_comparison_exports(tmp_path, monkeypatch):
    from q1_synthetic import challenger_payload

    from nba_win_estimator.model_registry import register_q1_challenger
    from nba_win_estimator.q1_comparison import COMPARISON_COLUMNS, PROMOTION_COLUMNS

    data_dir = tmp_path / "data"
    output = tmp_path / "out"
    output.mkdir()
    ledger = output / "forecast_ledger.sqlite3"
    model = register_q1_model(data_dir, synthetic_payload(), reason="Synthetic test")
    challenger = register_q1_challenger(data_dir, challenger_payload(), reason="Synthetic shadow")
    scheduled(ledger)
    context = _challenger_context(monkeypatch, model=model)
    issued = _issue_with(ledger, context)
    status = q1_step(data_dir, output, context, q1={"settings": Q1Settings(), "entries": []}, observations=[],
                     games=[], issued=issued, now=ISSUE + timedelta(minutes=5))
    assert (status["q1_challenger"], status["q1_challenger_issued"]) == (challenger.model_version, 2)
    assert status["q1_gate_status"] == "Insufficient games" and status["q1_active_model"] == "B0"
    with (output / "q1_forecasts.csv").open(encoding="utf-8") as stream:
        shown = {row["fixture_id"]: row for row in csv.DictReader(stream) if row["row_type"] == "game"}
    assert shown[MAIN.game_id]["challenger_model_version"] == challenger.model_version
    assert shown[MAIN.game_id]["active_q1_model"] == "B0" and shown[MAIN.game_id]["challenger_total"] != ""
    with (output / "q1_scenarios.csv").open(encoding="utf-8") as stream:
        scenarios = [row for row in csv.DictReader(stream) if row["fixture_id"] == MAIN.game_id]
    assert [row["model"] for row in scenarios].count("Challenger") == 9
    assert [row["model"] for row in scenarios].count("B0+offsets") == 9
    for name, columns in (("q1_model_comparison.csv", COMPARISON_COLUMNS), ("q1_promotion.csv", PROMOTION_COLUMNS)):
        with (output / name).open(encoding="utf-8") as stream:
            assert tuple(next(csv.reader(stream))) == columns
    with (output / "q1_model_registry.csv").open(encoding="utf-8") as stream:
        registry = {row["model_version"]: row["status"] for row in csv.DictReader(stream)}
    assert registry == {model.model_version: "Q1 Champion", challenger.model_version: "Q1 challenger (shadow)"}


def test_challenger_features_build_pregame_rows_with_both_buckets_at_zero():
    from q1_synthetic import challenger_model

    from nba_win_estimator.q1_live import challenger_features

    context = Q1Context(challenger=challenger_model(), labels=LABELS)
    rows = challenger_features(context, HISTORY, [observation(MAIN), observation(OTHER)])
    assert set(rows) == {MAIN.game_id, OTHER.game_id}
    assert all(row.features["home_missing_bucket"] == row.features["away_missing_bucket"] == 0 for row in rows.values())
    assert rows[MAIN.game_id].features["league_q1_share"] == pytest.approx(0.25)
    forecast = context.challenger.base([rows[MAIN.game_id]])[0]
    assert all(10 < value < 45 for value in forecast)
    assert challenger_features(Q1Context(labels=LABELS), HISTORY, [observation(MAIN)]) == {}
