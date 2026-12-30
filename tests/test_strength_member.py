"""M5b as the fifth member: artifact schema 3, training, live forecasts, failures and blinding. Synthetic data only."""

import csv
import hashlib
import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest
from test_team_strength import FITTED_B, PARAMETERS, calendar
from test_v40_experiment import FrozenBenchmark, _synthetic_protocol_history
from test_v40_live import DAY, ISSUED, _read, _slate
from test_v41_model_totals import (
    _artifact,
    _as_schema_one,
    _as_schema_two,
    _with_version,
)

from nba_win_estimator import (
    q1_experiment,
    strength_member,
    v40_experiment,
    v40_workflow,
    v41_market,
)
from nba_win_estimator import team_strength as ts
from nba_win_estimator.bias_pricing import Posterior
from nba_win_estimator.daily_forecast import LearningGames
from nba_win_estimator.data import Game
from nba_win_estimator.features import FeatureRow, Fixture
from nba_win_estimator.forecast_ledger import (
    fingerprint,
    read_snapshot,
    record_update,
    settle_results,
)
from nba_win_estimator.members import (
    BASE_MEMBERS,
    KNOWN_MEMBERS,
    STRENGTH_MEMBER,
    StrengthError,
    check_members,
    forecast_members,
    listed_members,
    recipe_label,
    recipe_members,
)
from nba_win_estimator.strength_member import FACT_KEYS, StrengthMember
from nba_win_estimator.v40_daily_view import (
    DAILY_ENSEMBLE_COLUMNS,
    DAILY_ENSEMBLE_FILE,
    STRENGTH_COLUMNS,
    mark_daily_ensemble_stale,
    write_daily_ensemble_view,
)
from nba_win_estimator.v40_live import (
    COMPARISON_FILE,
    SLATE_FILE,
    issue_candidate_rows,
    issue_shadow_rows,
    predict_slate,
    write_comparison_view,
    write_slate_view,
)
from nba_win_estimator.v40_model import (
    MODEL_NAMES,
    BaseModel,
    Fusion,
    ScoreCalibration,
    V40Ensemble,
    V40Forecast,
    V40Prediction,
    make_artifact,
)

GAMES = [Game(g.game_id, g.season_end_year, g.game_date, g.home_team_id, g.away_team_id, g.home_score, g.away_score)
         for g in calendar(days=25)]


def _member(seasons=(2020, 2021), **changes) -> StrengthMember:
    fits = {str(season): {"parameters": dict(PARAMETERS), "effects": [value * (1 + 0.1 * index) for value in FITTED_B.effects],
                          "fit_seasons": list(range(2019, season))} for index, season in enumerate(seasons)}
    body = {"format": 1, "kind": "team-strength-m5b", "facts": list(ts.FACTS), "closed_games_sha256": "0" * 64,
            "fits": fits, **changes}
    return StrengthMember.restore({**body, "sha256": fingerprint(body)})


MEMBER = _member()


def _fixture(game: Game) -> Fixture:
    return Fixture(game.game_id, game.season_end_year, game.game_date, game.home_team_id, game.away_team_id,
                   game.neutral_site, game.stage)


def _points(value) -> tuple[float, float]:
    return value.home, value.away


# --- The committed parameters ------------------------------------------------------------------------------------


def test_the_packaged_parameters_are_pinned_and_never_fitted_on_the_season_they_serve(monkeypatch):
    member = StrengthMember.packaged()
    assert tuple(member.fits) == strength_member.FIT_SEASONS
    for season, fitted in member.fits.items():
        assert fitted.audit["fit_seasons"] == list(range(2019, season))
    production = member.season_fit(2027)
    assert production.audit["fit_seasons"][-1] == 2026
    assert member.season_fit(2030) is production and member.season_fit(2026) is not production
    with pytest.raises(ValueError, match="no parameters fitted before season"):
        member.season_fit(2024)
    monkeypatch.setattr(strength_member, "PARAMETERS_SHA256", "0" * 64)
    with pytest.raises(ValueError, match="pinned checksum"):
        StrengthMember.packaged()


@pytest.mark.parametrize("change", [
    lambda body: body["fits"]["2021"]["effects"].pop(),
    lambda body: body["fits"]["2021"]["parameters"].update(sigma=99.0),
    lambda body: body["fits"]["2021"]["parameters"].pop("phi"),
    lambda body: body["fits"]["2021"].update(fit_seasons=[2019, 2020, 2021]),  # Its own season: leakage.
    lambda body: body.update(facts=["No rest"]),
    lambda body: body.update(fits={}),
])
def test_changed_or_leaking_parameters_are_refused(change):
    body = json.loads(json.dumps(MEMBER.parameters()))
    change(body)
    with pytest.raises(ValueError, match="checksum"):
        StrengthMember.restore(body)
    body.pop("sha256")
    with pytest.raises((ValueError, KeyError)):
        StrengthMember.restore({**body, "sha256": fingerprint(body)})


# --- The finished games behind the fit ----------------------------------------------------------------------------


def test_the_committed_fingerprints_cover_every_game_of_the_fit_and_are_pinned(monkeypatch):
    found = strength_member.fitted_games()
    assert list(found) == list(range(2019, 2027))
    assert sum(map(len, found.values())) == StrengthMember.packaged().body["closed_games"]
    monkeypatch.setattr(strength_member, "GAMES_SHA256", "0" * 64)
    with pytest.raises(ValueError, match="pinned checksum"):
        strength_member.fitted_games()


@pytest.fixture
def fitted(monkeypatch):
    """The synthetic calendar as the games of the fit, plus one game of the season to forecast."""
    games = [game for game in GAMES if game.season_end_year == GAMES[0].season_end_year]
    stored = strength_member.game_fingerprints(games)
    monkeypatch.setattr(strength_member, "fitted_games", lambda: {
        int(season): {text[i:i + 8]: text[i + 8:i + 16] for i in range(0, len(text), 16)}
        for season, text in stored.items()})
    return games, [*games, Game("new", 2027, date(2026, 12, 1), "BOS", "NYK", 120, 90)]


def _corrected(history, count):
    return [replace(game, home_score=game.home_score + 1) if index < count else game
            for index, game in enumerate(history)]


def test_corrected_missing_and_added_games_are_told_apart_and_named(fitted):
    games, history = fitted
    first = games[0]
    name = f"{first.game_date} {first.away_team_id} at {first.home_team_id}"
    assert strength_member.game_changes(history) == strength_member.GameChanges()  # The present season does not count.
    assert strength_member.game_changes([replace(first, game_id="other"), *history[1:]]).corrected == ()
    change = strength_member.game_changes(_corrected(history, 1))
    assert change.corrected == (f"{name}, now {first.away_team_id} {first.away_score}, "
                                f"{first.home_team_id} {first.home_score + 1}",) and change.allowed
    assert strength_member.game_changes([replace(first, neutral_site=True), *history[1:]]).corrected
    change = strength_member.game_changes(history[1:])
    assert (change.corrected, change.missing, change.added, change.allowed) == ((), (name,), (), False)
    extra = replace(first, game_id="extra", game_date=first.game_date - timedelta(days=1))
    change = strength_member.game_changes([extra, *history])
    assert (change.missing, change.added, change.allowed) == (
        (), (f"{extra.game_date} {first.away_team_id} at {first.home_team_id}",), False)
    moved = strength_member.game_changes([extra, *history[1:]])
    assert len(moved.missing) == len(moved.added) == 1 and not moved.corrected
    with pytest.raises(ValueError, match="twice"):
        strength_member.game_changes([first, *history])


@pytest.mark.parametrize(("count", "allowed"), [(0, True), (1, True), (5, True), (6, False), (12, False)])
def test_training_continues_with_a_note_only_up_to_five_corrected_games(fitted, capsys, count, allowed):
    games, history = fitted
    changed = _corrected(history, count)
    names = [f"{game.game_date} {game.away_team_id} at {game.home_team_id}" for game in games[:count]]
    if allowed:
        assert len(v40_workflow.check_closed_games(changed)) == count
    else:
        with pytest.raises(ValueError, match="stopped before it began") as stopped:
            v40_workflow.check_closed_games(changed)
        message = str(stopped.value)
        assert f"Corrected since the fit ({count})" in message and "--recipe four" in message
        assert sum(name in message for name in names) == min(count, 10) and ("2 more" in message) == (count == 12)
    printed = capsys.readouterr().out
    assert all(name in printed for name in names)  # The run log names every game.
    assert printed.startswith("Note: training continues") if allowed and count else True
    assert bool(printed) == bool(count)


@pytest.mark.parametrize("change", ["missing", "added"])
def test_a_missing_or_added_finished_game_stops_a_five_member_training_before_it_starts(
        fitted, monkeypatch, tmp_path, capsys, change):
    from nba_win_estimator import v40_data

    games, history = fitted
    extra = replace(games[0], game_id="extra", game_date=games[0].game_date - timedelta(days=1))
    changed = history[1:] if change == "missing" else [extra, *history]

    class Reached(Exception):
        pass

    def reached(*args, **kwargs):
        raise Reached

    monkeypatch.setattr(v40_workflow, "learning_games", lambda data_dir: LearningGames(changed, [], [], {}))
    monkeypatch.setattr(v40_data, "download_releases", reached)
    day = date(2027, 2, 20)
    with pytest.raises(ValueError, match="Missing now \\(1\\)" if change == "missing" else "Added since the fit \\(1\\)"):
        v40_workflow.train_ensemble(tmp_path, day)
    assert list(tmp_path.iterdir()) == []
    with pytest.raises(Reached):  # Four members do not use M5b, so its games do not matter.
        v40_workflow.train_ensemble(tmp_path, day, recipe="four")
    assert "(the default)" in capsys.readouterr().out


@pytest.mark.parametrize("recipe", ["five", "four"])
def test_the_recipe_and_the_way_to_four_members_are_printed_before_anything_else(monkeypatch, tmp_path, capsys, recipe):
    def stop(data_dir):
        raise RuntimeError("the history")

    monkeypatch.setattr(v40_workflow, "learning_games", stop)
    with pytest.raises(RuntimeError, match="the history"):
        v40_workflow.train_ensemble(tmp_path, DAY, **({} if recipe == "five" else {"recipe": recipe}))
    first, second = capsys.readouterr().out.splitlines()
    assert first == ("Recipe: 5 members: M1–M4 and M5b (the default)" if recipe == "five"
                     else "Recipe: 4 members: M1–M4 (chosen instead of the default five)")
    assert "Four members" in second and second.endswith("--operation train-ensemble --recipe four")


# --- Leakage, dates and unusual games ------------------------------------------------------------------------------


def test_operation_12_hands_m5b_every_finished_game(monkeypatch, tmp_path):
    """M5b replays all games, also those M1 to M4 leave out, so it must not get the games with box scores only."""
    class Stop(Exception):
        pass

    def fit_run(rows, games, baseline, output, *, history, members, **options):
        raise Stop(history, games, members)

    matched = {"g1": "box scores"}
    monkeypatch.setattr(v40_workflow, "learning_games", lambda data_dir: LearningGames(GAMES, [], [], {}))
    monkeypatch.setattr(v40_workflow, "check_closed_games", lambda history: [])
    monkeypatch.setattr("nba_win_estimator.v40_data.download_releases", lambda *args, **options: None)
    monkeypatch.setattr("nba_win_estimator.v40_data.load_advanced", lambda data_dir, history: SimpleNamespace(
        games=matched, summary={"seasons": {}, "snapshots": {}}))
    monkeypatch.setattr(v40_workflow, "load_frozen_model", lambda data_dir: SimpleNamespace(elo_config="E0"))
    monkeypatch.setattr(v40_workflow, "ensemble_protocol", lambda data_dir: "v40-periodic")
    monkeypatch.setattr("nba_win_estimator.v40_features.build_matrix", lambda history, games, config: [])
    monkeypatch.setattr(v40_experiment, "fit_run", fit_run)
    with pytest.raises(Stop) as stopped:
        v40_workflow.train_ensemble(tmp_path, date(2027, 2, 15), recipe="five")
    history, games, members = stopped.value.args
    assert history == GAMES and games is matched and STRENGTH_MEMBER in members


def test_a_fixture_gets_the_forecast_its_finished_game_gets_in_the_replay():
    days = sorted({game.game_date for game in GAMES if game.season_end_year == 2021})
    replay = MEMBER.forecasts(GAMES, [game for game in GAMES if game.season_end_year == 2021])
    for day in (days[0], days[7], days[-1]):
        slate = [game for game in GAMES if game.game_date == day]
        live = MEMBER.forecasts([game for game in GAMES if game.game_date < day], [_fixture(game) for game in slate])
        assert len(live) == len(slate) == 10
        for game in slate:
            assert _points(live[game.game_id]) == pytest.approx(_points(replay[game.game_id]), abs=1e-12)


def test_no_result_of_the_same_or_a_later_date_reaches_a_fixture():
    day = sorted({game.game_date for game in GAMES if game.season_end_year == 2021})[12]
    fixtures = [_fixture(game) for game in GAMES if game.game_date == day]
    clean = MEMBER.forecasts([game for game in GAMES if game.game_date < day], fixtures)
    extreme = [replace(game, home_score=250, away_score=40) if game.game_date >= day else game for game in GAMES]
    leaky = MEMBER.forecasts(extreme, fixtures)  # A history that holds the fixtures' own and later results.
    assert {key: _points(value) for key, value in leaky.items()} == {key: _points(value) for key, value in clean.items()}
    earlier = [replace(game, home_score=250) if game.game_date == day - timedelta(days=1) else game for game in GAMES]
    assert MEMBER.forecasts(earlier, fixtures).keys() == clean.keys()
    assert any(_points(MEMBER.forecasts(earlier, fixtures)[key]) != _points(clean[key]) for key in clean) or not any(
        game.game_date == day - timedelta(days=1) for game in GAMES)


def test_a_postponed_game_counts_for_nothing_until_it_is_played():
    day = sorted({game.game_date for game in GAMES if game.season_end_year == 2021})[12]
    before = [game for game in GAMES if game.game_date < day]
    postponed = before[-1]
    fixture = Fixture("next", 2021, day, postponed.home_team_id, postponed.away_team_id)
    played = MEMBER.forecasts(before, [fixture])["next"]
    without = MEMBER.forecasts(before[:-1], [fixture])["next"]
    assert played.facts[0, FACT_KEYS.index("games_in_7_days")] == without.facts[
        0, FACT_KEYS.index("games_in_7_days")] + 1
    assert _points(played) != _points(without)


def test_a_neutral_site_gives_no_home_advantage_to_the_state_or_the_forecast():
    day = sorted({game.game_date for game in GAMES if game.season_end_year == 2021})[12]
    before = [game for game in GAMES if game.game_date < day]
    game = next(game for game in GAMES if game.game_date == day)
    home, neutral = (MEMBER.forecasts(before, [replace(_fixture(game), neutral_site=neutral)])[game.game_id]
                     for neutral in (False, True))
    assert home.home - home.away > neutral.home - neutral.away
    assert not neutral.facts[:, FACT_KEYS.index("travel")].any()


def test_missing_history_and_broken_inputs_raise_a_clear_error():
    row = FeatureRow(_fixture(GAMES[-1]), {}, 0.5)
    with pytest.raises(StrengthError, match="none were given"):
        MEMBER.predict([row], None)
    with pytest.raises(StrengthError, match="could not be computed"):
        MEMBER.forecasts(GAMES[:-10], [replace(_fixture(GAMES[-1]), home_team_id="XXX")])
    with pytest.raises(StrengthError, match="no parameters"):
        _member(seasons=(2022,)).forecasts(GAMES[:-10], [_fixture(GAMES[-1])])


# --- Members and artifacts -----------------------------------------------------------------------------------------


def test_the_member_list_and_its_texts():
    assert recipe_members("five") == KNOWN_MEMBERS and recipe_members("four") == BASE_MEMBERS == MODEL_NAMES
    assert recipe_label(KNOWN_MEMBERS) == "5 members: M1–M4 and M5b" and recipe_label(BASE_MEMBERS) == "4 members: M1–M4"
    assert listed_members("M1, M2, M3, M4, M5b") == KNOWN_MEMBERS and listed_members("elo_diff, M1x") == ()
    assert forecast_members(None) == forecast_members({"variant": "ensemble"}) == BASE_MEMBERS
    for names in ((), ("M1",), ("M2", "M1"), ("M1", "M1"), ("M1", "M2", "M9")):
        with pytest.raises(ValueError, match="Unsupported ensemble members"):
            check_members(names)
    with pytest.raises(ValueError, match="recipe"):
        recipe_members("six")


def _five(strategy="separate"):
    """A five-member artifact on the synthetic games of the artifact tests, BOS against PHI on every date."""
    rows, four, _ = _artifact()
    history = [row.game for row in rows]
    base = V40Ensemble.from_bytes(four, expected_sha256=hashlib.sha256(four).hexdigest())
    strength = _member(seasons=(2025,), **{})
    models = {**base.models, STRENGTH_MEMBER: strength}
    points = np.stack([*(model.predict(rows) for model in base.models.values()), strength.predict(rows, history)], axis=1)
    actual = np.array([[game.home_score, game.away_score] for game in history], dtype=float)
    fusion = Fusion.fit(strategy, points, actual, KNOWN_MEMBERS)
    calibrations = {name: ScoreCalibration.fit(points[:, index], actual, "normal")
                    for index, name in enumerate(KNOWN_MEMBERS)}
    calibrations["ensemble"] = ScoreCalibration.fit(fusion.combine(points), actual, "normal")
    payload = make_artifact(base.metadata, models, fusion, calibrations)
    return rows, history, payload, fusion, points, actual


def _load(payload: bytes) -> V40Ensemble:
    return V40Ensemble.from_bytes(payload, expected_sha256=hashlib.sha256(payload).hexdigest())


@pytest.mark.parametrize("strategy", ["equal", "shared", "separate"])
def test_a_five_member_artifact_round_trips_and_fuses_all_five(strategy):
    rows, history, payload, fusion, points, actual = _five(strategy)
    ensemble = _load(payload)
    assert ensemble.schema == 3 and ensemble.members == KNOWN_MEMBERS and ensemble.supports_market_totals
    assert ensemble.fusion == fusion and set(fusion.parameters()["total"]) == set(KNOWN_MEMBERS)
    assert sum(fusion.margin) == pytest.approx(1) and sum(fusion.total) == pytest.approx(1)
    if strategy == "equal":
        assert fusion.margin == (0.2,) * 5
    fixture = Fixture("next", 2025, history[-1].game_date + timedelta(days=1), "BOS", "PHI")
    forecast, = ensemble.predict_many([FeatureRow(fixture, rows[-1].features, 0.5)], history)
    assert set(forecast.predictions) == {*KNOWN_MEMBERS, "ensemble"}
    for part, weights in fusion.parameters().items():
        expected = sum(weights[name] * getattr(forecast.predictions[name], f"projected_{part}") for name in KNOWN_MEMBERS)
        assert getattr(forecast.predictions["ensemble"], f"projected_{part}") == pytest.approx(expected, abs=1e-9)
    assert set(forecast.predictions[STRENGTH_MEMBER].raw_predictors) == {
        f"{side}.{name}" for side in ("home", "away") for name in FACT_KEYS}


def test_the_paired_residuals_are_stored_by_game_and_checked():
    rows, history, payload, fusion, points, actual = _five()
    body = json.loads(payload)
    for name, index in (("M1", 0), (STRENGTH_MEMBER, 4)):
        np.testing.assert_allclose(body["calibrations"][name]["residual_pairs"], actual - points[:, index], atol=1e-12)
    np.testing.assert_allclose(body["calibrations"]["ensemble"]["residual_pairs"], actual - fusion.combine(points),
                               atol=1e-12)
    body.pop("model_version")
    first, second = body["calibrations"]["ensemble"]["residual_pairs"][:2]
    first[0], second[0] = second[0], first[0]  # The home residuals of two games swapped: no longer paired by game.
    with pytest.raises(ValueError, match="paired residuals"):
        _load(_with_version(body))


@pytest.mark.parametrize("change", [
    lambda body: body.pop("members"),
    lambda body: body.update(members=list(BASE_MEMBERS)),  # A five-member artifact never loads as a four-member one.
    lambda body: body["models"].pop(STRENGTH_MEMBER),
    lambda body: body["calibrations"].pop(STRENGTH_MEMBER),
    lambda body: body["fusion"]["total"].pop(STRENGTH_MEMBER),
    lambda body: body["calibrations"]["M2"].pop("residual_pairs"),
    lambda body: body.update(schema=2),
    lambda body: body["models"][STRENGTH_MEMBER]["fits"]["2025"]["parameters"].update(phi=0.5),
])
def test_an_incomplete_or_relabelled_five_member_artifact_is_refused(change):
    body = json.loads(_five()[2])
    body.pop("model_version")
    change(body)
    with pytest.raises(ValueError):
        _load(_with_version(body))


def test_every_schema_with_four_members_gives_the_same_forecasts_without_a_history():
    rows, artifact, _ = _artifact()
    fixture = Fixture("next", 2025, rows[-1].game.game_date + timedelta(days=1), "BOS", "PHI")
    inputs = [FeatureRow(fixture, rows[-1].features, 0.5)]
    models = [_load(payload) for payload in (_as_schema_one(artifact), _as_schema_two(artifact), artifact)]
    assert [model.schema for model in models] == [1, 2, 3] and {model.members for model in models} == {BASE_MEMBERS}
    first, *others = (model.predict_many(inputs) for model in models)
    assert all(other == first for other in others)
    assert models[2].predict_many(inputs, [row.game for row in rows]) == first


def test_a_five_member_ensemble_never_forecasts_with_four(monkeypatch):
    rows, history, payload, *_ = _five()
    ensemble = _load(payload)
    fixture = Fixture("next", 2025, history[-1].game_date + timedelta(days=1), "BOS", "PHI")
    inputs = [FeatureRow(fixture, rows[-1].features, 0.5)]
    with pytest.raises(StrengthError, match="none were given"):
        ensemble.predict_many(inputs)
    monkeypatch.setattr(StrengthMember, "forecasts", lambda *args: {})
    with pytest.raises(StrengthError, match="no forecast for 1 of 1"):
        ensemble.predict_many(inputs, history)
    monkeypatch.setattr(StrengthMember, "forecasts", lambda self, history, fixtures: {
        fixture.game_id: SimpleNamespace(home=float("nan"), away=105.0) for fixture in fixtures})
    with pytest.raises(StrengthError, match="no forecast for some of 1"):
        ensemble.predict_many(inputs, history)


# --- Training ------------------------------------------------------------------------------------------------------


def _train(monkeypatch, tmp_path, rows, labels, name, **options):
    monkeypatch.setattr(v40_experiment, "TUNING_GRID", {"M1": (10,), "M2": (40,), "M3": (25,), "M4": (2,)})
    monkeypatch.setattr(v40_experiment, "_features", lambda: (("elo_diff", "home_pace_48_season"), {}))
    monkeypatch.setattr(StrengthMember, "packaged", classmethod(lambda cls: _member(seasons=(2025, 2026))))
    return v40_experiment.fit_run(rows, labels, FrozenBenchmark(), tmp_path / name,
                                  as_of=datetime(2026, 12, 3, 12, tzinfo=UTC), **options)


def test_training_adds_m5b_to_the_same_windows_and_leaves_m1_to_m4_as_they_were(tmp_path, monkeypatch):
    rows, labels = _synthetic_protocol_history()
    history = [row.game for row in rows]
    four = _train(monkeypatch, tmp_path, rows, labels, "four")
    five = _train(monkeypatch, tmp_path, rows, labels, "five", members=KNOWN_MEMBERS, history=history)
    assert four.schema == five.schema == 3 and four.members == BASE_MEMBERS and five.members == KNOWN_MEMBERS
    assert four.model_version != five.model_version and "strength" not in four.metadata
    for name in BASE_MEMBERS:
        assert four.models[name].parameters() == five.models[name].parameters()
        assert four.calibrations[name].parameters() == five.calibrations[name].parameters()
    summaries = [json.loads((tmp_path / name / "summary.json").read_bytes()) for name in ("four", "five")]
    assert summaries[0]["calibration"]["from"] == summaries[1]["calibration"]["from"]
    assert summaries[0]["fusion"]["folds"] == summaries[1]["fusion"]["folds"]
    assert five.metadata["strength"]["window_fit_seasons"] == {"2025": list(range(2019, 2025))}
    # The invented seasons are not the closed seasons the parameters were fitted on, and the artifact says so.
    assert five.metadata["strength"]["same_closed_games_as_the_fit"] is False
    monkeypatch.setattr(v40_experiment, "closed_games_sha256", lambda games: MEMBER.body["closed_games_sha256"])
    same = _train(monkeypatch, tmp_path, rows, labels, "same", members=KNOWN_MEMBERS, history=history)
    assert same.metadata["strength"]["same_closed_games_as_the_fit"] is True
    with (tmp_path / "five" / "model_comparison.csv").open(encoding="utf-8", newline="") as stream:
        assert {STRENGTH_MEMBER, *BASE_MEMBERS, "ensemble"} <= {row["variant"] for row in csv.DictReader(stream)}


def test_results_after_the_calibration_window_never_reach_a_five_member_artifact(tmp_path, monkeypatch):
    rows, labels = _synthetic_protocol_history()
    changed = [replace(row, game=replace(row.game, home_score=row.game.home_score + 40))
               if row.game.season_end_year == 2026 else row for row in rows]
    first, second = (_train(monkeypatch, tmp_path, value, labels, name, members=KNOWN_MEMBERS,
                            history=[row.game for row in value]) for name, value in (("one", rows), ("two", changed)))
    assert first.fusion == second.fusion
    assert first.calibrations["ensemble"].parameters() == second.calibrations["ensemble"].parameters()


def test_the_q1_replay_of_a_five_member_base_uses_only_earlier_results(tmp_path, monkeypatch):
    rows, labels = _synthetic_protocol_history()
    history = [row.game for row in rows]
    fit = Fusion.fit.__func__  # Equal weights, so that M5b counts for a fifth of every forecast.
    monkeypatch.setattr(Fusion, "fit", classmethod(
        lambda cls, strategy, points, actual, names=MODEL_NAMES: fit(cls, "equal", points, actual, names)))
    five = _train(monkeypatch, tmp_path, rows, labels, "five", members=KNOWN_MEMBERS, history=history)
    check = q1_experiment.replay_check(five, rows, history)
    assert check["identical"] and check["games"] == check["stored_residuals"] > 0
    start = q1_experiment.v4_out_of_sample_start(five)
    chosen = [row for row in rows if row.game.game_date >= start]
    day = chosen[len(chosen) // 2].game.game_date

    def points(changed):  # The features of the rows stay, only the finished games M5b replays change.
        later = [replace(game, home_score=game.home_score + 40) if changed(game) else game for game in history]
        return q1_experiment.v4_points(five, chosen, later)

    before, upto = points(lambda game: False), np.array([row.game.game_date <= day for row in chosen])
    after = points(lambda game: game.game_date >= day)
    assert np.isfinite(before).all() and np.array_equal(before[upto], after[upto])
    assert not np.array_equal(before[~upto], after[~upto])
    assert not np.array_equal(before, points(lambda game: game.game_date < start))
    with pytest.raises(StrengthError):
        q1_experiment.v4_points(five, chosen)


def test_the_q1_experiment_hands_m5b_the_finished_games(monkeypatch):
    class Stop(Exception):
        pass

    def points(ensemble, rows, history=None):
        raise Stop(history)

    monkeypatch.setattr(q1_experiment, "_evaluation_rows", lambda inputs: [])
    monkeypatch.setattr(q1_experiment, "q1_targets", lambda rows, labels: None)
    monkeypatch.setattr(q1_experiment, "v3_points", lambda frozen, rows: None)
    monkeypatch.setattr(q1_experiment, "v4_points", points)
    inputs = SimpleNamespace(labels={}, history=["every finished game"], frozen=None, calibration_start=None)
    with pytest.raises(Stop) as stopped:
        q1_experiment.holdout(inputs, {}, None)
    assert stopped.value.args[0] is inputs.history


def test_training_with_m5b_needs_the_finished_games(tmp_path, monkeypatch):
    rows, labels = _synthetic_protocol_history()
    with pytest.raises(ValueError, match="finished games"):
        _train(monkeypatch, tmp_path, rows, labels, "none", members=KNOWN_MEMBERS)
    with pytest.raises(ValueError, match="M1-M4"):
        _train(monkeypatch, tmp_path, rows, labels, "few", members=("M1", "M5b"), history=[])


# --- Daily Update, journal and exports -----------------------------------------------------------------------------


def _five_slate():
    observation, slate, champion = _slate()
    fixture = observation.fixture.game_id
    row, value = slate.forecasts[fixture]
    strength = V40Prediction(119.0, 108.0, 0.66, {}, {"home.travel": 1.25}, {})
    weights = {target: dict.fromkeys(KNOWN_MEMBERS, 0.2) for target in ("margin", "total")}
    names = (*KNOWN_MEMBERS, "ensemble")
    predictions = {name: strength if name == STRENGTH_MEMBER else value.predictions["ensemble"] for name in names}
    return observation, slate, champion, row, V40Forecast(predictions, {}, weights, "equal")


def _journal(folder, champion, shadows):
    record_update(folder / "forecast_ledger.sqlite3", provenance={}, forecasts=[champion], observations=(),
                  generated_at=ISSUED, model="v3", season=2027, shadow_forecasts=shadows)
    return read_snapshot(folder / "forecast_ledger.sqlite3", now=ISSUED)


def _views(folder, slate, champion, shadows, snapshot):
    write_slate_view(folder, DAY, slate=slate, state="ready", message="", champion_rows=[champion], shadows=shadows,
                     journal=snapshot)
    write_daily_ensemble_view(folder, snapshot)
    with (folder / DAILY_ENSEMBLE_FILE).open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        return list(reader), tuple(reader.fieldnames)


def test_a_five_member_active_shows_m5b_in_every_view(tmp_path):
    observation, slate, champion, row, value = _five_slate()
    slate.candidate.members = KNOWN_MEMBERS
    slate.forecasts = {observation.fixture.game_id: (row, value)}
    settle_results(tmp_path / "forecast_ledger.sqlite3", observations=[observation], now=ISSUED)
    shadows = issue_shadow_rows(slate, [observation], issued_at=ISSUED, input_hash="d" * 64)
    assert [item["variant"] for item in shadows] == [*KNOWN_MEMBERS, "ensemble"]
    assert next(item for item in shadows if item["variant"] == STRENGTH_MEMBER)["model_version"].endswith("-m5b")
    snapshot = _journal(tmp_path, champion, shadows)
    games, header = _views(tmp_path, slate, champion, shadows, snapshot)
    assert header == (*DAILY_ENSEMBLE_COLUMNS, *STRENGTH_COLUMNS)
    game = games[-1]
    assert (game["m5b_home"], game["range_max_home"], game["range_inputs"]) == ("119.0", "119.0", "Complete")
    assert game["total_weights"] == "M1 20.0%, M2 20.0%, M3 20.0%, M4 20.0%, M5b 20.0%"
    assert {item["variant"] for item in _read(tmp_path / SLATE_FILE)[1:]} == {"Champion", *KNOWN_MEMBERS, "ensemble"}
    write_comparison_view(tmp_path, snapshot, champion="v3", research=tmp_path / "absent")
    assert STRENGTH_MEMBER in {item["variant"] for item in _read(tmp_path / COMPARISON_FILE)}
    mark_daily_ensemble_stale(tmp_path, DAY, "The update failed")
    assert next(item for item in _read(tmp_path / DAILY_ENSEMBLE_FILE) if item["row_type"] == "game")["m5b_home"] == "119.0"


def test_a_five_member_candidate_changes_no_view_and_m5b_alone_stays_in_its_journal_row(tmp_path):
    observation, slate, champion, row, value = _five_slate()
    settle_results(tmp_path / "forecast_ledger.sqlite3", observations=[observation], now=ISSUED)
    slate.gate = SimpleNamespace(model_version="v40-ensemble-20261220-0000000000000002", parameters_sha256="e" * 64,
                                 members=KNOWN_MEMBERS)
    slate.gate_forecasts = {observation.fixture.game_id: (row, value)}
    shadows = issue_shadow_rows(slate, [observation], issued_at=ISSUED, input_hash="d" * 64)
    candidate, = issue_candidate_rows(slate, [observation], issued_at=ISSUED, input_hash="d" * 64)
    alone = candidate["member_forecasts"][STRENGTH_MEMBER]
    assert (alone["projected_total"], alone["p_selected_home"]) == (227.0, 0.66)
    snapshot = _journal(tmp_path, champion, [*shadows, candidate])
    assert snapshot.candidate_forecasts[0]["member_forecasts"] == candidate["member_forecasts"]
    games, header = _views(tmp_path, slate, champion, shadows, snapshot)
    write_comparison_view(tmp_path, snapshot, champion="v3", research=tmp_path / "absent")
    assert header == DAILY_ENSEMBLE_COLUMNS and games[-1]["range_inputs"] == "Complete"
    for path in tmp_path.glob("*.csv"):
        text = path.read_text(encoding="utf-8")
        assert "M5b" not in text and "m5b" not in text and slate.gate.model_version not in text, path.name


def test_a_four_member_candidate_row_has_no_new_field():
    observation, slate, champion = _slate()
    slate.gate = SimpleNamespace(model_version="v40-ensemble-20261220-0000000000000002", parameters_sha256="e" * 64)
    slate.gate_forecasts = dict(slate.forecasts)
    candidate, = issue_candidate_rows(slate, [observation], issued_at=ISSUED, input_hash="d" * 64)
    assert "member_forecasts" not in candidate


def test_a_game_no_ensemble_forecasts_does_not_cost_the_other_games_their_candidate_rows():
    # A neutral-site game has no ensemble forecast. Before v5.1.0 it left the whole date without Candidate rows.
    observation, slate, _ = _slate()
    neutral = replace(observation, fixture=replace(observation.fixture, game_id="bdl:9", home_team_id="DEN",
                                                   away_team_id="IND", neutral_site=True))
    empty = V40Forecast({}, dict.fromkeys((*BASE_MEMBERS, "ensemble"), "Outside the cohort"), {}, "equal")
    slate.forecasts["bdl:9"] = (FeatureRow(neutral.fixture, {}, 0.6), empty)
    slate.gate = SimpleNamespace(model_version="v40-ensemble-20261220-0000000000000002", parameters_sha256="e" * 64)
    slate.gate_forecasts = dict(slate.forecasts)
    rows = issue_candidate_rows(slate, [neutral, observation], issued_at=ISSUED, input_hash="d" * 64)
    assert [row["fixture_id"] for row in rows] == [observation.fixture.game_id]


class _Broken:
    def __init__(self, version, error=None, members=KNOWN_MEMBERS):
        self.model_version, self.parameters_sha256, self.elo_config = version, "a" * 64, "E0"
        self.error, self.members, self.seen = error, members, None

    def predict_many(self, rows, history=None):
        self.seen = history
        if self.error:
            raise self.error
        prediction = V40Prediction(116.0, 110.0, 0.6, {}, {}, {})
        return [V40Forecast({"ensemble": prediction}, {}, {}, "equal") for _ in rows]


@pytest.fixture
def live(monkeypatch):
    from nba_win_estimator import v40_data, v40_features

    observation, slate, _ = _slate()
    slate.forecasts = {}
    manifest = {"assets": {"team": {"sha256": "b" * 64, "extracted_at_utc": "2026-12-03T10:00:00+00:00"}}}
    monkeypatch.setattr(v40_data, "load_advanced", lambda data_dir, history: SimpleNamespace(
        latest_game_date=DAY - timedelta(days=1), games={"g": 1}, summary={"snapshots": {2027: manifest}}))
    monkeypatch.setattr(v40_features, "build_fixture_rows", lambda history, fixtures, games, config: [
        FeatureRow(fixture, {}, 0.6) for fixture in fixtures])
    monkeypatch.setattr("nba_win_estimator.v40_live.assess", lambda *args: {})
    monkeypatch.setattr("nba_win_estimator.v40_live.datetime", SimpleNamespace(now=lambda zone: ISSUED))
    yesterday = Game("y", 2027, DAY - timedelta(days=1), "BOS", "PHI", 110, 100)
    same_day = Game("s", 2027, DAY, "LAL", "PHX", 110, 100)
    return observation, slate, [yesterday, same_day]


def test_an_m5b_failure_of_the_candidate_is_named_and_leaves_the_active_alone(live, tmp_path):
    observation, slate, history = live
    slate.candidate, slate.gate = _Broken("active", members=BASE_MEMBERS), _Broken("gate", StrengthError("M5b failed."))
    predict_slate(slate, tmp_path, history, [observation], DAY)
    assert slate.message == "" and len(slate.forecasts) == 1 and slate.gate_forecasts == {}
    assert slate.gate_message == "M5b failed. The Candidate is not journaled in this update."
    assert issue_candidate_rows(slate, [observation], issued_at=ISSUED, input_hash="d" * 64) == []
    assert [game.game_id for game in slate.gate.seen or []] == [game.game_id for game in slate.candidate.seen] == ["y"]


def test_an_m5b_failure_of_the_active_falls_back_to_the_champion_with_its_reason(live, tmp_path):
    observation, slate, history = live
    slate.candidate, slate.gate = _Broken("active", StrengthError("M5b failed.")), _Broken("gate")
    predict_slate(slate, tmp_path, history, [observation], DAY)
    assert slate.forecasts == {} and slate.gate_forecasts == {}
    assert slate.message == "M5b failed. No ensemble forecast was issued. Showing the scores-only fallback."
    assert slate.gate_message == "The Active ensemble has no forecast, so the Candidate is not journaled in this update."
    assert issue_shadow_rows(slate, [observation], issued_at=ISSUED, input_hash="d" * 64) == []


def test_the_candidate_is_named_when_the_box_scores_or_the_active_are_the_cause(live, tmp_path, monkeypatch):
    from nba_win_estimator import v40_data

    def unavailable(data_dir, history):
        raise OSError

    observation, slate, history = live
    slate.candidate, slate.gate = None, _Broken("gate")
    predict_slate(slate, tmp_path, history, [observation], DAY)
    assert slate.gate_message == "There is no verified Active ensemble, so the Candidate is not journaled in this update."
    slate.candidate, slate.gate_message = _Broken("active", members=BASE_MEMBERS), ""
    predict_slate(slate, tmp_path, history, [], DAY)
    assert slate.gate_message == ""  # No game to forecast is no problem.
    monkeypatch.setattr(v40_data, "load_advanced", unavailable)
    predict_slate(slate, tmp_path, history, [observation], DAY)
    assert slate.gate_forecasts == {} and slate.gate.seen is None
    assert slate.gate_message == ("The team box scores are not available, so the Candidate is not journaled in this "
                                  "update.")


# --- Prices --------------------------------------------------------------------------------------------------------


def test_the_tier_rule_keeps_its_five_models_under_a_five_member_active():
    assert v41_market.FIVE_MODELS == ("Champion", "M1", "M2", "M3", "M4")
    totals = {"Champion": 215.0, "M1": 218.0, "M2": 220.0, "M3": 222.0, "M4": 225.0, "M5b": 260.0, "ensemble": 224.0}
    shifts = np.arange(-10.0, 11.0)
    predicted = np.full((len(shifts), 2), 100.0)
    calibration = ScoreCalibration.fit(predicted, predicted + np.column_stack((shifts, np.zeros_like(shifts))), "normal")
    model = SimpleNamespace(schema=3, parameters_sha256="a" * 64, supports_market_totals=True,
                            calibrations=dict.fromkeys((*KNOWN_MEMBERS, "ensemble"), calibration))

    def bundle(names, weight):
        weights = {"total": dict.fromkeys(names, weight)}
        return {name: {"projected_total": totals[name], "forecast_id": name, "ensemble_model_version": "v",
                       "generated_at_utc": ISSUED.isoformat(), "model_parameters_sha256": "a" * 64,
                       "ensemble_weights": weights} for name in ("Champion", *names, "ensemble")}

    line = {"line": 221.5, "late": False, "line_id": "l", "fixture_id": "f", "odds_over": 1.9, "odds_under": 1.9,
            "recorded_at_utc": ISSUED.isoformat()}
    four, five = (v41_market.price_line(line, bundle(names, 1 / len(names)), lambda version: model,
                                        v41_market.MarketSettings(), posterior=lambda: Posterior(0.0, 0.0))
                  for names in (BASE_MEMBERS, KNOWN_MEMBERS))
    assert set(four["component_p_over"]) == set(BASE_MEMBERS) and four["weighted_components"] == list(BASE_MEMBERS)
    assert set(five["component_p_over"]) == set(KNOWN_MEMBERS) and five["weighted_components"] == list(KNOWN_MEMBERS)
    for key in ("model_range", "agree_count", "tier", "tier_reason", "totals", "p_over", "ev", "ev_robust"):
        assert four[key] == five[key], key


def test_the_base_models_are_untouched_by_the_new_member():
    assert set(v40_experiment.TUNING_GRID) == set(BASE_MEMBERS)
    with pytest.raises(KeyError):
        BaseModel.restore(STRENGTH_MEMBER, {})
    assert date(2026, 12, 3) == DAY
