"""What a training uses and leaves out, the season rule, and results corrected after a training."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
from season_world import CANDIDATE, SeasonWorld
from test_ensemble_gate import DAY, FIRST, NOW, PASSED, SECOND
from test_ensemble_gate import registry as registry  # noqa: F401 (pytest fixture)

from nba_win_estimator import (
    app_inputs,
    model_registry,
    q1_experiment,
    q1_operational,
    training_games,
    v40_workflow,
)
from nba_win_estimator.daily_forecast import LearningGames, learning_games
from nba_win_estimator.data import Game
from nba_win_estimator.model_registry import record_gate_verdict, season_candidates
from nba_win_estimator.training_games import (
    SEASON_RULE,
    ConfirmationNeeded,
    ResultChanges,
    TrainedResults,
    check_changes,
    check_training,
    confirm_changes,
    result_changes,
    results_of_training,
    trained_games,
    training_check,
)

START = date(2026, 11, 1)
TEAMS = ("BOS", "PHI", "NYK", "MIA", "CHI", "DET", "LAL", "DEN")
GAMES = [Game(f"g{number}", 2027, START + timedelta(days=number), TEAMS[number], TEAMS[number + 1], 110, 100 + number)
         for number in range(7)]


@pytest.fixture
def world(tmp_path, monkeypatch):
    return SeasonWorld(tmp_path, monkeypatch)


# --- The dates of a training ----------------------------------------------------------------------------------------


def _found(waiting=(), left_out=()):
    return LearningGames(GAMES, list(left_out), list(waiting), {})


def test_a_training_names_its_last_date_its_reason_and_the_games_it_leaves_out(tmp_path, capsys):
    whole = training_check(tmp_path, _found())
    assert whole.lines() == ["Training data through 2026-11-07"] and whole.code == "" and not whole.refused
    check_training(whole, accepted="", reason="")
    assert capsys.readouterr().out.splitlines() == ["Training data through 2026-11-07", SEASON_RULE]

    late = replace(GAMES[0], game_id="late", game_date=date(2026, 11, 9))
    cut = training_check(tmp_path, _found([(date(2026, 11, 8), "PHI @ BOS (2026-11-08): no accepted final score")], [late]))
    with pytest.raises(ConfirmationNeeded) as asked:
        check_training(cut, accepted="", reason="")
    printed = capsys.readouterr().out
    for text in ("Training data through 2026-11-07", "first game without an accepted result",
                 "PHI @ BOS (2026-11-08): no accepted final score", "left out (1): PHI @ BOS (2026-11-09)"):
        assert text in printed and text in str(asked.value)
    assert f"--accept {asked.value.code}" in str(asked.value)
    check_training(cut, accepted=asked.value.code, reason="")  # Exactly this list was confirmed.
    other = training_check(tmp_path, _found([(date(2026, 11, 8), "PHI @ BOS (2026-11-08): an open result conflict")], [late]))
    with pytest.raises(ConfirmationNeeded):
        check_training(other, accepted=asked.value.code, reason="")


def test_one_candidate_per_season_gets_a_verdict(registry):  # noqa: F811
    moment = NOW + timedelta(days=10)
    registry.add(FIRST, NOW)
    counting = training_check(registry.path, _found(), now=moment)
    assert FIRST in counting.replaces and "starts again at zero" in counting.replaces and counting.code
    with pytest.raises(ValueError, match="Enter that technical reason"):
        check_training(counting, accepted=counting.code, reason="")
    with pytest.raises(ConfirmationNeeded):
        check_training(counting, accepted="", reason="the files were damaged")
    check_training(counting, accepted=counting.code, reason="the files were damaged")

    registry.add(SECOND, NOW + timedelta(days=1))  # Allowed: the first one had no verdict.
    for passed in (False, True):
        manifest = model_registry._read_manifest(registry.path / model_registry.REGISTRY_DIR)
        manifest.pop("ensemble_gate_verdicts", None)
        model_registry._write_manifest(registry.path / model_registry.REGISTRY_DIR, manifest)
        record_gate_verdict(registry.path, DAY, SECOND, {**PASSED, "passed": passed}, as_of=moment)
        judged = training_check(registry.path, _found(), now=moment)
        assert SECOND in judged.refused and ("Pass" if passed else "Fail") in judged.refused
        with pytest.raises(ValueError, match="One Candidate per season gets a verdict") as stopped:
            check_training(judged, accepted=judged.code, reason="another try")
        assert not isinstance(stopped.value, ConfirmationNeeded)  # Nothing can confirm this away.
    # The season turns on 1 August.
    assert [row["model_version"] for row in season_candidates(registry.path, 2027, as_of=moment)] == [FIRST, SECOND]
    # A pass of last season is not lost without a word, but a new season needs no technical reason.
    after = training_check(registry.path, _found(), now=datetime(2027, 10, 1, tzinfo=UTC))
    assert not after.refused and not after.technical and f"{SECOND}, the Candidate of an earlier season, passed" in after.replaces
    with pytest.raises(ConfirmationNeeded, match="earlier season"):
        check_training(after, accepted="", reason="")
    check_training(after, accepted=after.code, reason="")


def test_a_candidate_that_counts_into_the_next_season_gets_the_verdict_of_that_season(registry):  # noqa: F811
    registry.add(FIRST, NOW)
    autumn = datetime(2027, 11, 20, tzinfo=UTC)
    counting = training_check(registry.path, _found(), now=autumn)
    assert f"{FIRST}, the Candidate of an earlier season, is still counting" in counting.replaces and counting.code
    assert not counting.technical and not counting.refused
    record_gate_verdict(registry.path, date(2027, 11, 20), FIRST, {**PASSED, "passed": False}, as_of=autumn)
    judged = training_check(registry.path, _found(), now=autumn + timedelta(days=1))
    assert FIRST in judged.refused and "Fail" in judged.refused
    spring, later = datetime(2027, 6, 1, tzinfo=UTC), datetime(2028, 9, 1, tzinfo=UTC)
    assert not training_check(registry.path, _found(), now=later).refused
    assert season_candidates(registry.path, 2027, as_of=spring)[0]["model_version"] == FIRST


def test_the_reason_and_the_confirmation_reach_the_operation_and_an_open_question_is_kept(world, monkeypatch):
    seen = []

    def step(name):
        def run(*args, reason="", accepted="", **options):
            seen.append((name, reason, accepted))
            if not accepted:
                raise ConfirmationNeeded("Not started: confirm it", "0123abcd", ["one", "two"])
            return "Registered" if name == "train" else {
                "model_version": "q1", "games": 1, "training_cutoff": "2027-01-05", "residual_sources": {}, "skipped_sources": [],
                "confirmed": ["one", "two"]}
        return run

    monkeypatch.setattr(v40_workflow, "train_ensemble", step("train"))
    monkeypatch.setattr(v40_workflow, "evaluate_ensemble", lambda *args, **options: "")
    monkeypatch.setattr(q1_operational, "fit_from_data", step("fit"))
    world.daily("2027-01-05")
    for operation, name in (("train-ensemble", "train"), ("fit-q1", "fit")):
        assert world.run(operation, *(["--reason", "a new season"] if name == "train" else [])) == 1
        asked = app_inputs.open_confirmation(world.path, operation)
        assert world.status == "Error" and (asked["code"], asked["lines"]) == ("0123abcd", ["one", "two"])
        assert world.run(operation, "--accept", asked["code"]) == 0, world.output
        assert app_inputs.open_confirmation(world.path, operation) == {}  # Answered.
    assert [row[0::2] for row in seen] == [("train", ""), ("train", "0123abcd"), ("fit", ""), ("fit", "0123abcd")]
    assert seen[0][1] == "a new season" and seen[1][1] == ""
    assert "Confirmed: one. two" in world.message


# --- Results corrected after a training ------------------------------------------------------------------------------


def test_a_game_is_its_date_and_teams_and_only_a_few_corrected_ones_are_allowed():
    corrected = [replace(game, home_score=game.home_score + 2, game_id=f"new-{game.game_id}") for game in GAMES]
    assert not result_changes(GAMES, [replace(game, game_id="other") for game in GAMES])
    five = result_changes(GAMES, [*corrected[:5], *GAMES[5:]])
    assert len(five.corrected) == 5 and five.allowed
    assert five.corrected[0] == "PHI @ BOS (2026-11-01), 100-110 at the training, 100-112 now"
    six = result_changes(GAMES, [*corrected[:6], *GAMES[6:]])
    assert len(six.corrected) == 6 and not six.allowed
    missing, added = result_changes(GAMES, GAMES[1:]), result_changes(GAMES[1:], GAMES)
    assert missing.missing == added.added == ("PHI @ BOS (2026-11-01)",) and not missing.allowed and not added.allowed
    assert result_changes(GAMES, [replace(GAMES[0], neutral_site=True), *GAMES[1:]]).corrected[0].endswith("neutral site now")
    check_changes("v40", five)
    for changes, text in ((six, "Corrected since the training (6)"), (missing, "Missing now (1)"),
                          (added, "Added since the training (1)")):
        with pytest.raises(ValueError, match="differ too much") as stopped:
            check_changes("v40", changes)
        assert text in str(stopped.value) and "At most 5" in str(stopped.value)


def test_corrected_games_are_named_with_their_effect_until_this_list_is_confirmed():
    changes = result_changes(GAMES, [replace(GAMES[0], home_score=112), *GAMES[1:]])
    effect = {"games": 400, "changed_games": 12, "added_games": 0, "removed_games": 0, "max_abs_total": 0.25,
              "mean_abs_total": 0.004}
    assert confirm_changes([("v40", ResultChanges(), effect)], "") == []
    with pytest.raises(ConfirmationNeeded) as asked:
        confirm_changes([("v40", changes, effect)], "")
    for text in ("PHI @ BOS (2026-11-01), 100-110 at the training, 100-112 now",
                 "12 of its 400 calibration totals change", "0.004 points on average", "0.250 at most"):
        assert text in str(asked.value) and any(text in line for line in asked.value.lines)
    assert confirm_changes([("v40", changes, effect)], asked.value.code) == asked.value.lines
    with pytest.raises(ConfirmationNeeded):
        confirm_changes([("v40", changes, {**effect, "changed_games": 13})], asked.value.code)


def _trained(world, moment=None):
    """An ensemble trained now on the stored results, as far as its record of them goes."""
    found = learning_games(world.path)
    return found.games, SimpleNamespace(model_version="v40-ensemble-test", training_cutoff=found.through, metadata={
        "provenance": found.provenance, "input_as_of_utc": (moment or world.clock.moment).isoformat()})


def test_the_results_of_a_training_are_rebuilt_after_a_correction(world):
    for day in ("2027-01-05", "2027-01-06", "2027-01-07"):
        world.daily(day)
    world.at("2027-01-07T18:00")
    games, ensemble = _trained(world)
    assert trained_games(world.path, ensemble) == games
    same = results_of_training(world.path, ensemble, games)
    assert not same.changes and same.games == games and not same.problem

    changed = world.slate("2027-01-06")[0]
    row = world.row(changed)
    changed.fields = {"home_team_score": row["home_team_score"] + 1, "home_q4": row["home_q4"] + 1}
    world.daily("2027-01-08")
    world.daily("2027-01-09")
    now = learning_games(world.path).games
    today = {game.game_id: game for game in now}
    assert today[f"bdl:{changed.number}"].home_score == row["home_team_score"] + 1
    assert trained_games(world.path, ensemble) == games  # Still the results of the training.
    found = results_of_training(world.path, ensemble, now)
    assert found.games == games and len(found.changes.corrected) == 1 and found.changes.allowed
    assert f"{changed.away} @ {changed.home} (2027-01-06)" in found.changes.corrected[0]

    # A record that does not fit the journal is no proof: today's results are used, and the replay then decides.
    ensemble.metadata["provenance"] = {**ensemble.metadata["provenance"], "result_ids": ["x"]}
    unknown = results_of_training(world.path, ensemble, now)
    assert unknown.problem and not unknown.changes and [game.game_id for game in unknown.games] == [
        game.game_id for game in now if game.game_date <= ensemble.training_cutoff]


def test_an_unsettled_game_cuts_the_training_there_and_names_everything_after_it(world):
    hangs = world.slate("2027-01-06")[1]
    hangs.fields = {"status_state": "in_progress", "home_team_score": 90, "visitor_team_score": 88}
    for day in ("2027-01-05", "2027-01-06", "2027-01-07", "2027-01-08"):
        world.daily(day)
    found = learning_games(world.path)
    assert found.through == date(2027, 1, 5)
    (when, text), = found.waiting
    assert when == date(2027, 1, 6) and f"{hangs.away} @ {hangs.home} (2027-01-06): no accepted final score" == text
    assert {game.game_id for game in found.left_out} == (world.ids("2027-01-06", hangs) | world.ids("2027-01-07"))
    check = training_check(world.path, found)
    assert check.span.through == date(2027, 1, 5) and len(check.span.left_out) == 9
    assert CANDIDATE in check.replaces  # The world has one that is still counting.


# --- 16 Fit Q1 Model -------------------------------------------------------------------------------------------------


@pytest.fixture
def fit(tmp_path, monkeypatch):
    """The Q1 fit with an Active and a passed Candidate; ``fit.changes`` says how today's results differ from each."""
    import numpy as np

    from nba_win_estimator import v40_model

    state = SimpleNamespace(changes={}, identical={}, registered=[], replayed=[])
    row = SimpleNamespace(game=SimpleNamespace(game_id="g1", game_date=date(2026, 12, 10), season_end_year=2027))
    inputs = SimpleNamespace(rows=[row], labels={"g1": None}, history=GAMES, audit={
        "history": {}, "q1_labels": {}, "player_box_snapshots": {}},
        frozen=SimpleNamespace(elo_config="E0", parameters_sha256="f" * 64))
    active, candidate = (SimpleNamespace(model_version=version, parameters_sha256="1" * 64, elo_config="E0",
                                         training_cutoff=GAMES[-1].game_date) for version in ("active", "candidate"))
    trained = [replace(GAMES[0], home_score=90), *GAMES[1:]]

    def results(data_dir, ensemble, history):
        changes = state.changes.get(ensemble.model_version, ResultChanges())
        return TrainedResults(trained if changes else list(history), changes)

    def replay(data_dir, ensemble, history, rows, current=None):
        state.replayed.append((ensemble.model_version, history, current))
        return {"identical": state.identical.get(ensemble.model_version, True), "revision": {
            "games": 400, "changed_games": 3, "added_games": 0, "removed_games": 0, "max_abs_total": 0.5,
            "mean_abs_total": 0.01}}

    monkeypatch.setattr(q1_experiment, "prepare", lambda *args, **kwargs: inputs)
    monkeypatch.setattr(q1_experiment, "recorded_replay", replay)
    monkeypatch.setattr(training_games, "results_of_training", results)
    for name in ("v4_points", "v3_points"):
        monkeypatch.setattr(q1_experiment, name, lambda *args: np.zeros((1, 2)))
    monkeypatch.setattr(v40_model, "eligible", lambda row: True)
    monkeypatch.setattr(v40_model, "advanced_ready", lambda row: True)
    monkeypatch.setattr(model_registry, "active_ensemble", lambda *args, **kwargs: active)
    monkeypatch.setattr(model_registry, "gate_candidate", lambda *args, **kwargs: (
        candidate, SimpleNamespace(state="Eligible", can_activate=True)))
    monkeypatch.setattr(model_registry, "load_models", lambda *args, **kwargs: SimpleNamespace(champion=SimpleNamespace(
        model_version="v3", parameters_sha256="3" * 64, training_cutoff=date(2022, 4, 10))))
    monkeypatch.setattr(q1_operational, "_champion_points", lambda *args: np.zeros((1, 2)))
    monkeypatch.setattr(q1_operational, "league_share", lambda *args: {"share": 0.25})
    monkeypatch.setattr(q1_operational, "artifact_bytes", lambda artifact: b"{}")
    monkeypatch.setattr(q1_operational, "fit_q1_model", lambda *args, sources, **kwargs: state.registered.append(
        sources[0].base_version) or {"offsets": {"values": {}}, "residuals": {}, "skipped_sources": []})
    monkeypatch.setattr(model_registry, "register_q1_model", lambda *args, **kwargs: SimpleNamespace(
        model_version="q1", parameters_sha256="4" * 64))
    state.run = lambda accepted="": q1_operational.fit_from_data(tmp_path, download=False, now=NOW, accepted=accepted)
    state.trained = trained
    return state


def test_a_corrected_result_is_replayed_on_the_old_one_and_needs_a_confirmation(fit):
    fit.changes["candidate"] = result_changes(fit.trained, GAMES)
    with pytest.raises(ConfirmationNeeded) as asked:
        fit.run()
    assert fit.registered == [] and all("candidate: " in line for line in asked.value.lines)
    # The Active trained before that game is untouched: it is replayed on today's results, the other one on its own.
    assert fit.replayed == [("active", GAMES, None), ("candidate", fit.trained, GAMES)]
    done = fit.run(asked.value.code)
    assert fit.registered == ["active", "candidate"] and done["confirmed"] == asked.value.lines
    assert done["candidate_fit"]["replay"]["corrected_games"] == [
        "PHI @ BOS (2026-11-01), 100-90 at the training, 100-110 now"]


def test_an_ordinary_fit_asks_nothing(fit):
    assert fit.run()["confirmed"] == [] and fit.registered == ["active", "candidate"]


def test_a_game_that_lost_its_result_is_named_instead_of_every_later_one(fit, monkeypatch):
    waiting = [(GAMES[0].game_date, "PHI @ BOS (2026-11-01): open result conflict"),
               (GAMES[-1].game_date + timedelta(days=1), "MIA @ CHI: no accepted final score")]
    monkeypatch.setattr(training_games, "learning_games", lambda data_dir: SimpleNamespace(waiting=waiting))
    fit.changes["candidate"] = ResultChanges(missing=tuple("abcdefgh"))
    with pytest.raises(ValueError, match=r"1 game from before the training of candidate has no accepted result now: PHI "
                                         r"@ BOS \(2026-11-01\): open result conflict\. Settle this first"):
        fit.run()
    waiting.pop(0)  # Nothing to settle before the training: the games are really missing.
    with pytest.raises(ValueError, match="differ too much"):
        fit.run()
    assert fit.registered == []


def test_too_many_changes_or_a_real_difference_stop_before_anything_is_registered(fit):
    fit.changes["candidate"] = ResultChanges(corrected=tuple("abcdef"))
    with pytest.raises(ValueError, match="differ too much"):
        fit.run()
    fit.changes.clear()
    fit.identical["candidate"] = False
    with pytest.raises(ValueError, match="replay of candidate does not reproduce"):
        fit.run()
    assert fit.registered == []
