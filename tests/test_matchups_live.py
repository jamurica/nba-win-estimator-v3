"""The daily step of the Matchups page on a fictional league: the stored model, lineups, forecasts, results, failures."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest
from test_player_props import TEAMS, league, player, same

from nba_win_estimator import (
    app_inputs,
    forecast_ledger,
    matchups_store,
    player_props_data,
)
from nba_win_estimator import matchups_data as data
from nba_win_estimator import matchups_live as live
from nba_win_estimator import matchups_models as models
from nba_win_estimator import matchups_player_model as stored
from nba_win_estimator.app import matchups_rows
from nba_win_estimator.matchups_store import EVALUATION, GAME, RESULT, game_key
from nba_win_estimator.player_props_models import fit_boosting

SEASON = 2022
SHAPES = dict.fromkeys(data.TARGETS, (0.5, 1.3))


@pytest.fixture(scope="module")
def matches():
    return league(range(2019, SEASON + 1), rounds=20)


@pytest.fixture(scope="module")
def model_dir(matches, tmp_path_factory):
    """The model of the fictional 2021-22 season, built in steps as Daily Update does."""
    folder = tmp_path_factory.mktemp("model")
    with pytest.MonkeyPatch.context() as patch:
        _finished(patch, matches)
        steps, ticks = [], iter(range(0, 10_000, 20))
        while True:  # Every reading of this clock is 20 seconds later: two steps of a run fit into 45 seconds.
            now = stored.prepare(folder, budget=45, season=SEASON, clock=lambda: float(next(ticks)))
            steps.append(now.done)
            if now.ready:
                break
        assert len(steps) > 3 and steps == sorted(set(steps))
    return folder


def _finished(patch, matches) -> None:
    patch.setattr(stored, "finished_games", lambda data_dir, season: [
        SimpleNamespace(home_score=100 + i % 25, away_score=100, stage="regular", neutral_site=False, season_end_year=season)
        for i, m in enumerate(matches) if m.season == season])
    patch.setattr(stored, "season_matches", lambda data_dir, games, season: [m for m in matches if m.season == season])


@pytest.fixture
def model(model_dir, monkeypatch):
    monkeypatch.setattr(live, "SHAPES", SHAPES)
    monkeypatch.setattr(live, "RANGES", ("PTS", "REB"))
    monkeypatch.setattr(live, "CHANCES", (20,))
    return stored.load_model(model_dir, SEASON)


# --- The stored model ------------------------------------------------------------------------------------------


def test_the_stored_state_gives_the_same_rows(matches, model):
    direct, _ = data.build(matches, first_target=SEASON)
    restored, _ = data.build([m for m in matches if m.season == SEASON], first_target=SEASON, state=model.state())
    assert len(direct["day"]) and same(direct, restored, skip=())


def test_the_stored_trees_are_those_of_the_study(matches, model):
    rows, _ = data.build([m for m in matches if m.season < SEASON])
    for target in ("PTS", "STOCKS"):
        own = stored.SETTINGS["targets"][data.SLOT[target]]["boosting"][stored.KNOWN]
        x, first = stored.fit_inputs(rows, target)
        fitted = fit_boosting(x, rows["y"][:, models.column(target)], first, own["leaves"], own["iterations"])
        assert np.allclose(model.trees[target].predict(x), fitted.predict(x), rtol=1e-12, atol=0)


def test_a_finished_model_replaces_its_steps_and_a_damaged_one_is_refused(model_dir, model, tmp_path):
    path = stored.model_path(model_dir, SEASON)
    assert [p.name for p in path.parent.iterdir()] == [path.name] and stored.progress(model_dir, SEASON).ready
    copy = stored.model_path(tmp_path, SEASON)
    assert stored.load_model(tmp_path, SEASON) is None and not stored.progress(tmp_path, SEASON).done
    found = dict(np.load(path, allow_pickle=False))
    found["gamma"] = found["gamma"] + 1
    copy.parent.mkdir(parents=True)
    with copy.open("wb") as stream:
        np.savez(stream, **found)
    with pytest.raises(stored.ModelError, match="damaged"):
        stored.load_model(tmp_path, SEASON)
    copy.write_bytes(path.read_bytes()[:20_000])  # A copy that was cut short.
    with pytest.raises(stored.ModelError, match=f"{path.name} cannot be read"):
        stored.load_model(tmp_path, SEASON)
    copy.write_bytes(b"nothing")
    with pytest.raises(stored.ModelError, match="cannot be read"):
        stored.load_model(tmp_path, SEASON)


# --- Lineups ---------------------------------------------------------------------------------------------------


def listed(team: str, **other) -> list[dict]:
    rows = [{"athlete_id": f"{team}{i}", "athlete_name": f"{team} {i}", "player_group": "core" if i < 5 else "rotation"}
            for i in range(8)]
    return [*rows, *other.get("more", [])]


def typed(team: str, more=(), **statuses) -> list[dict]:
    rows = [*listed(team), *more]
    return [{**row, "status": statuses.get(row["athlete_id"], live.player_status.default_status(row)),
             "clicked": row["athlete_id"] in statuses} for row in rows]


AWAY = {"athlete_id": "AAA8", "athlete_name": "AAA 8", "player_group": "long_absence", "missed_games": 14}


def test_statuses_decide_and_the_last_game_fills_the_rest():
    recent = {"AAA0", "AAA1", "AAA8", "AAAx"}
    nobody = live.lineup(listed("AAA"), [], recent)
    assert not nobody.typed and nobody.playing == recent
    side = live.lineup(listed("AAA", more=[AWAY]), typed("AAA", [AWAY], AAA0="Out", AAA3="Uncertain"), recent)
    assert side.typed and side.uncertain == {"AAA3"}
    # Out, uncertain and the long absence are left out; Available counts even after a missed game; AAAx is not listed.
    assert side.playing == {"AAA1", "AAA2", "AAA4", "AAA5", "AAA6", "AAA7", "AAAx"}
    assert live.statuses_of(side.players) == [["AAA 0", "Out"], ["AAA 3", "Uncertain"]]
    back = live.lineup(listed("AAA", more=[AWAY]), typed("AAA", [AWAY], AAA8="Available"), recent)
    assert "AAA8" in back.playing


@pytest.mark.parametrize("missed", ["n/a", "nan", "", "9.5"])
def test_a_long_absence_with_an_unreadable_number_is_kept_without_a_number(missed):
    away = {**AWAY, "missed_games": missed}
    side = live.lineup(listed("AAA", more=[away]), typed("AAA", [away], AAA8="Available"), {"AAA0"})
    player = next(row for row in side.players if row["athlete_id"] == "AAA8")
    assert "AAA8" in side.playing and player["missed_games"] is None
    assert "after a number of missed games that cannot be read" in matchups_rows.returning({**player, "status": "Available"})


def test_statuses_saved_by_name_find_their_player():
    names = [{**row, "athlete_id": None} for row in typed("AAA", AAA0="Out")]
    side = live.lineup(listed("AAA"), names, {"AAA0", "AAA1"})
    assert "AAA0" not in side.playing and side.players[0]["status"] == "Out"


# --- One game --------------------------------------------------------------------------------------------------


def body_of(model, matches, statuses=None, target=None, margin=6.0, more=()):
    target = target or [m for m in matches if m.season == SEASON][-1]
    state = stored.replay(model.state(), [m for m in matches if m.season == SEASON], target.day)
    game = {"fixture_id": target.game_id, "game_date": target.day.isoformat(), "home_team_id": target.home,
            "away_team_id": target.away, "tipoff_utc": f"{target.day}T23:00:00+00:00", "margin": margin, "ensemble": "e"}
    sides = {side: live.lineup(listed(team, more=more if team == target.home else ()),
                               (statuses or {}).get(side, []), state.team(team).recent[-1] if state.team(team).recent else ())
             for side, team in (("home", target.home), ("away", target.away))}
    return live.game_body(model, state, game, sides, np.linspace(-30, 30, 61), "2022-01-01"), target, state


def forecast(body, side, place, case="forecast"):
    return body["teams"][side]["players"][place][case]


def test_the_saved_forecast_is_the_studys_forecast(matches, model):
    """With the real lineup typed, every number equals V3 with known absences on the row of the study."""
    body, target, state = body_of(model, matches)
    row, = data.player_rows(state, target, target.home, [f"{target.home}0"], {"known": target.boxes[target.home].names})
    out = {f"{target.home}{i}": "Out" for i in range(8) if f"{target.home}{i}" not in target.boxes[target.home].names}
    recent = state.team(target.home).recent[-1]
    body, *_ = body_of(model, matches, {"home": typed(target.home, **out)})
    arrays = data.stack([row])
    x, first = stored.fit_inputs(arrays, "PTS")
    if (f"{target.home}8" in recent) == (f"{target.home}8" in target.boxes[target.home].names):
        assert forecast(body, "home", 0)["statistics"]["PTS"]["mean"] == pytest.approx(
            float((model.trees["PTS"].predict(x) * first)[0]), abs=0.001)


def test_the_parts_add_up_to_the_forecast(matches, model):
    body, target, _ = body_of(model, matches, {"home": typed([m for m in matches][-1].home, **{f"{matches[-1].home}1": "Out"})})
    checked = 0
    for team in body["teams"].values():
        for row in team["players"]:
            for found in row.get("forecast", {}).get("statistics", {}).values():
                assert found["average"] + sum(found["moved"].values()) == pytest.approx(found["mean"], abs=0.005)
                checked += 1
    assert checked >= 40
    points, assists = (forecast(body, "home", 0)["statistics"][t] for t in ("PTS", "AST"))
    assert points["low"] <= points["mean"] <= points["high"] and "low" not in assists


def test_out_gives_no_forecast_and_changes_the_teammates(matches, model):
    home = matches[-1].home
    plain, *_ = body_of(model, matches, {"home": typed(home)})
    without, *_ = body_of(model, matches, {"home": typed(home, **{f"{home}0": "Out"})})
    row = without["teams"]["home"]["players"][0]
    assert row["without"] == "out" and "forecast" not in row and row["averages"]["season"]["games"]
    assert forecast(without, "home", 1) != forecast(plain, "home", 1)
    assert forecast(without, "home", 1)["minutes"] != forecast(plain, "home", 1)["minutes"]
    assert without["teams"]["away"] == plain["teams"]["away"]


def test_uncertain_shows_both_cases(matches, model):
    home = matches[-1].home
    plays, *_ = body_of(model, matches, {"home": typed(home)})
    out, *_ = body_of(model, matches, {"home": typed(home, **{f"{home}0": "Out"})})
    open_, *_ = body_of(model, matches, {"home": typed(home, **{f"{home}0": "Uncertain"})})
    assert forecast(open_, "home", 1) == forecast(plays, "home", 1)
    assert forecast(open_, "home", 1, "other_case") == forecast(out, "home", 1)
    assert forecast(open_, "home", 0) == forecast(plays, "home", 0) and "other_case" not in open_["teams"]["home"]["players"][0]
    both, *_ = body_of(model, matches, {"home": typed(home, **{f"{home}0": "Uncertain", f"{home}1": "Uncertain"})})
    assert forecast(both, "home", 0, "other_case") != forecast(both, "home", 0)
    alone, *_ = body_of(model, matches, {"home": typed(home, **{f"{home}1": "Out"})})
    assert forecast(both, "home", 0, "other_case") == forecast(alone, "home", 0)


def test_players_the_study_does_not_cover_get_averages_only(matches, model):
    unknown = {"athlete_id": "new", "athlete_name": "New", "player_group": "rotation"}
    body, *_ = body_of(model, matches, more=[unknown])
    rows = {row["athlete_id"]: row for row in body["teams"]["home"]["players"]}
    assert rows["new"]["without"] == "unknown" and "averages" not in rows["new"]
    low = [row for row in rows.values() if row.get("averages") and row["averages"]["last10"]["minutes"] < 20]
    assert low and all(row["without"] == "minutes" for row in low)


def test_the_position_table_shows_one_change_for_a_team(matches, model):
    body, target, state = body_of(model, matches)
    change = body["teams"]["home"]["positions"]["change"]
    assert set(change) == set(data.TARGETS)
    for found in change.values():
        assert (1 + found["pace"]) * (1 + found["opponent"]) - 1 == pytest.approx(found["change"], abs=2e-4)
    row, = data.player_rows(state, target, target.home, [f"{target.home}0"], {"known": ()})
    rows = data.stack([row])
    expected = models.displayed_change(rows, stored.SETTINGS, "PTS", models.overall_v1(rows, stored.SETTINGS, "PTS"))[0]
    assert change["PTS"]["change"] == pytest.approx(expected, abs=1e-4)
    allowed = body["teams"]["home"]["positions"]["allowed"]
    assert allowed["C"]["REB"] > allowed["C"]["AST"] and body["teams"]["home"]["positions"]["games"] == 19


def test_a_team_without_games_shows_no_change(matches, model):
    first = next(m for m in matches if m.season == SEASON)
    body, *_ = body_of(model, matches, target=first)
    positions = body["teams"]["home"]["positions"]
    assert positions["games"] == 0 and all(found["change"] == 0 for found in positions["change"].values())
    assert body["teams"]["home"]["players"][0]["averages"]["season"] is None


def test_only_a_chance_that_passed_is_ours(matches, model):
    body, *_ = body_of(model, matches, margin=18.0)
    assert body["chances"]["15"]["ours"] is False and body["chances"]["15"]["chance"] == body["chances"]["15"]["league"]
    assert body["chances"]["20"]["ours"] and body["chances"]["20"]["chance"] != body["chances"]["20"]["league"]
    body, *_ = body_of(model, matches, margin=None)
    assert not body["chances"]["20"]["ours"]


# --- The whole step --------------------------------------------------------------------------------------------


@pytest.fixture
def world(model, model_dir, matches, tmp_path, monkeypatch):
    """A data folder with two games tonight. ``now`` and ``finished`` can be moved by a test."""
    import shutil

    shutil.copytree(model_dir / "matchups", tmp_path / "matchups")
    target = max(m.day for m in matches)
    tonight = [m for m in matches if m.day == target]
    tipoff = datetime(target.year, target.month, target.day, 23, tzinfo=UTC)
    box = SimpleNamespace(dir=tmp_path, now=tipoff - timedelta(hours=5), tonight=tonight, tipoff=tipoff, inputs={},
                          finished=[m for m in matches if m.season == SEASON and m.day < target])
    rows = [{"fixture_id": m.game_id, "game_date": m.day.isoformat(), "home_team_id": m.home, "away_team_id": m.away,
             "tipoff_utc": tipoff.isoformat(), "margin": 4.0, "ensemble": "e"} for m in tonight]
    box.keys = [game_key(row) for row in rows]
    monkeypatch.setattr(live, "SUPPORTED_SEASON", SEASON)
    monkeypatch.setattr(live, "load_model", lambda folder: stored.load_model(folder, SEASON))
    monkeypatch.setattr(live, "progress", lambda folder: stored.progress(folder, SEASON))
    monkeypatch.setattr(live, "season_matches", lambda folder, games, season: list(box.finished))
    monkeypatch.setattr(player_props_data, "current_games", lambda folder: [])
    box.fixtures = [{**r, "stage": "regular", "neutral_site": False, "season_end_year": SEASON,
                     "fixture_state": "scheduled"} for r in rows]
    monkeypatch.setattr(live, "missing_boxes", lambda folder: [])
    monkeypatch.setattr(live, "games_ahead", lambda output: [dict(r) for r in rows])
    monkeypatch.setattr(forecast_ledger, "read_snapshot", lambda path: SimpleNamespace(fixtures=box.fixtures))
    monkeypatch.setattr(live, "_residuals", lambda folder, versions: {"e": np.linspace(-30, 30, 61)})
    box.lists = [{**item, "fixture_id": m.game_id, "game_date": m.day.isoformat(), "side": side} for m in tonight
                 for side, team in (("home", m.home), ("away", m.away)) for item in listed(team)]
    monkeypatch.setattr(live.q1_live, "stored_lists", lambda output: box.lists)
    monkeypatch.setattr(app_inputs, "load_games", lambda folder, day: box.inputs)
    box.run = lambda: live.step(tmp_path, tmp_path, build=False, moment=lambda: box.now)
    box.read = lambda kind: matchups_store.read(matchups_store.store_path(tmp_path), kind)
    return box


def test_forecasts_are_saved_before_the_game_and_only_when_something_changed(world):
    assert world.run() == {} and [e.key for e in world.read(GAME)] == sorted(world.keys)
    assert world.run() == {} and len(world.read(GAME)) == 2
    home, game = world.tonight[0].home, world.tonight[0]
    world.inputs = {game.game_id: {"fixture_id": game.game_id, "game_date": game.day.isoformat(), "home_team_id": game.home,
                                   "away_team_id": game.away, "home_checked": True,
                                   "home_players": typed(home, **{f"{home}0": "Out"})}}
    assert world.run() == {}
    entries = [e for e in world.read(GAME) if e.key == world.keys[0]]
    assert [e.revision for e in entries] == [1, 2] and len(world.read(GAME)) == 3
    assert entries[1].body["teams"]["home"]["statuses"] == [[f"{home} 0", "Out"]]
    assert entries[1].body["method"] == stored.METHOD and all(e.recorded_at < world.tipoff for e in entries)
    world.now = world.tipoff
    assert world.run() == {} and len(world.read(GAME)) == 3


def test_a_game_of_the_same_date_changes_nothing(world):
    """Even when the other game of the date is already finished, its box does not enter."""
    world.run()
    world.finished.append(world.tonight[1])
    world.run()
    entries = [e for e in world.read(GAME) if e.key == world.keys[0]]
    assert len(entries) == 1 or entries[0].body["teams"] == entries[1].body["teams"]


@pytest.mark.parametrize("change", [
    {"fixture_state": "postponed"}, {"fixture_state": "in_progress"}, {"game_date": "2027-04-01"},
    {"tipoff_utc": "2020-01-01T00:00:00+00:00"}, {"tipoff_utc": None}, {"neutral_site": True}, {"stage": "postseason"},
    {"season_end_year": SEASON - 1}])
def test_the_journal_decides_whether_a_game_is_still_ahead(world, change):
    """The export keeps the tipoff of the day a forecast was issued, also for a moved or postponed game."""
    world.fixtures[0].update(change)
    assert world.run() == {} and {e.key for e in world.read(GAME)} == {world.keys[1]}


def test_a_later_tipoff_of_the_journal_is_saved(world):
    later = (world.tipoff + timedelta(hours=2)).isoformat()
    world.fixtures[0]["tipoff_utc"] = later
    world.now = world.tipoff + timedelta(hours=1)
    world.run()
    entry, = world.read(GAME)
    assert entry.body["tipoff_utc"] == later


@pytest.mark.parametrize("status", ["Out", "Uncertain"])
def test_a_typed_status_counts_after_the_player_left_the_list(world, status):
    game = world.tonight[0]
    world.inputs = {game.game_id: {"fixture_id": game.game_id, "game_date": game.day.isoformat(), "home_team_id": game.home,
                                   "away_team_id": game.away, "home_checked": True,
                                   "home_players": typed(game.home, **{f"{game.home}0": status})}}
    world.run()
    world.lists = [row for row in world.lists if row["athlete_id"] != f"{game.home}0"]
    world.run()
    first, second = (e.body["teams"]["home"] for e in world.read(GAME) if e.key == world.keys[0])
    assert first["statuses"] == second["statuses"] == [[f"{game.home} 0", status]] and first["given"] == second["given"]
    forecasts = [{row["athlete_id"]: row.get("forecast") for row in team["players"]} for team in (first, second)]
    assert forecasts[0] == forecasts[1]


def test_only_forecasts_of_the_present_method_are_evaluated(world, monkeypatch):
    world.run()
    world.finished.extend(world.tonight)
    world.now = world.tipoff + timedelta(hours=14)
    monkeypatch.setattr(live, "METHOD", "matchups-2")
    world.run()
    evaluation = world.read(EVALUATION)[-1].body
    assert evaluation["method"] == "matchups-2" and evaluation["player_games"] == 0 and not evaluation["rows"]


def test_without_the_older_boxes_nothing_fails(world, monkeypatch):
    monkeypatch.setattr(live, "progress", lambda folder: stored.Progress(0, 13))
    monkeypatch.setattr(live, "missing_boxes", lambda folder: [2019])
    monkeypatch.setattr(live, "prepare", lambda *_, **__: pytest.fail("the build must not start"))
    assert live.step(world.dir, world.dir, build=True, moment=lambda: world.now) == {} and world.read(GAME) == ()


def test_a_traded_player_is_forecast_for_his_new_team(world):
    game = world.tonight[0]
    star, old = f"{game.home}0", game.home
    new = game.away
    moved = []
    for number, match in enumerate(world.finished):
        boxes = dict(match.boxes)
        if number >= len(world.finished) - 6:
            if old in boxes:
                boxes[old] = replace(boxes[old], players=tuple(p for p in boxes[old].players if p.athlete != star))
            if new in boxes:
                boxes[new] = replace(boxes[new], players=(*boxes[new].players, player(star, 0, np.random.default_rng(number))))
        moved.append(replace(match, boxes=boxes))
    world.finished = moved
    world.lists = [row for row in world.lists if row["athlete_id"] != star] + [
        {"athlete_id": star, "athlete_name": star, "player_group": "core", "fixture_id": game.game_id,
         "game_date": game.day.isoformat(), "side": "away"}]
    assert world.run() == {}
    body = next(e.body for e in world.read(GAME) if e.key == world.keys[0])
    row = next(row for row in body["teams"]["away"]["players"] if row["athlete_id"] == star)
    assert row["forecast"]["statistics"]["PTS"]["mean"] > 0 and row["averages"]["appearances"] > 20


def test_results_and_the_evaluation_follow(world):
    world.run()
    game = world.tonight[0]
    absent = f"{game.home}1"
    box = game.boxes[game.home]
    played = replace(game, boxes=game.boxes | {game.home: replace(box, players=tuple(p for p in box.players
                                                                                   if p.athlete != absent))})
    world.finished.append(played)
    world.now = world.tipoff + timedelta(hours=14)
    assert world.run() == {}
    result, = world.read(RESULT)
    assert result.key == world.keys[0] and absent not in result.body["players"]
    body = next(e.body for e in world.read(GAME) if e.key == world.keys[0])
    expected = [abs(result.body["players"][row["athlete_id"]][1] - row["forecast"]["statistics"]["PTS"]["mean"])
                for team in body["teams"].values() for row in team["players"]
                if "forecast" in row and row["athlete_id"] in result.body["players"]]
    evaluation = world.read(EVALUATION)[-1].body
    assert evaluation["player_games"] == len(expected) and not evaluation["enough"]
    assert evaluation["rows"][0]["forecast_error"] == pytest.approx(np.mean(expected), abs=1e-3)
    world.run()
    assert len(world.read(RESULT)) == 1 and len(world.read(EVALUATION)) == 1


def test_a_failure_becomes_a_sentence(world, monkeypatch):
    def broken(*_):
        raise RuntimeError("no boxes")

    monkeypatch.setattr(live, "season_matches", broken)
    assert "no boxes" in world.run()["matchups_error"] and world.read(GAME) == ()


def test_nothing_is_saved_while_the_model_is_being_built(world, monkeypatch):
    monkeypatch.setattr(live, "progress", lambda folder: stored.Progress(3, 13))
    assert world.run() == {} and world.read(GAME) == ()


def test_a_long_build_leaves_no_time_for_forecasts(world, monkeypatch):
    ticks = iter((0.0, 26.0))
    monkeypatch.setattr(live, "prepare", lambda *args, **options: None)
    assert live.step(world.dir, world.dir, build=True, moment=lambda: world.now, clock=lambda: next(ticks)) == {}
    assert world.read(GAME) == ()


def test_games_ahead_come_from_the_daily_export(tmp_path):
    from nba_win_estimator import v40_daily_view

    row = {"row_type": "game", "game_date": "2027-01-10", "tipoff_pl": "2027-01-11T01:00:00", "home_team_id": "BOS",
           "away_team_id": "NYK", "fixture_id": "bdl:1", "ensemble_margin": "5.25", "ensemble_version": "v"}
    forecast_ledger.write_csv(tmp_path / v40_daily_view.DAILY_ENSEMBLE_FILE, v40_daily_view.DAILY_ENSEMBLE_COLUMNS,
                              [row, {**row, "row_type": "status"}, {**row, "tipoff_pl": "2027-01-10T01:00:00"}])
    games = live.games_ahead(tmp_path)
    assert [(g["fixture_id"], g["margin"], g["ensemble"]) for g in games] == [("bdl:1", 5.25, "v")] * 2
    assert live.games_ahead(tmp_path / "nothing") == []


def test_the_fictional_league_is_the_one_the_tests_expect(matches):
    assert set(TEAMS) == {m.home for m in matches} | {m.away for m in matches} and matches[-1].day > date(SEASON - 1, 11, 1)


def test_the_import_of_statuses_names_a_failed_step_and_keeps_its_own_result(monkeypatch, tmp_path):
    from nba_win_estimator import control_panel

    counts = {"q1_inputs_recorded": 3, "q1_input_issues": 0, "q1_settled_lines": 1}
    monkeypatch.setattr(control_panel, "_q1_context", lambda *_: None)
    monkeypatch.setattr(live.q1_live, "q1_step", lambda *_, **__: dict(counts))
    monkeypatch.setattr(control_panel, "matchups_step", lambda *_, **options: {"matchups_error": f"Not saved {options}"})
    text, result = control_panel._q1_operation(tmp_path, "q1", date(2027, 1, 10), {"controls": {}}, {}, confirmed=False)
    assert text == "3 Q1 input revisions recorded, 0 input issues, 1 settled Q1 lines. Not saved {'build': False}"
    assert {name: result[name] for name in counts} == counts


def test_a_box_with_a_missing_statistic_costs_one_team_game_only(monkeypatch, tmp_path):
    """One bad row of the source must not switch the page off for the season."""
    import duckdb

    from nba_win_estimator import q1_data, v40_data

    day, path = date(2026, 11, 3), tmp_path / "boxes.parquet"
    columns = (*player_props_data.COLUMNS, "steals", "blocks", "reason")
    rows = [(day, 0, team, f"{team}{i}", "G", 30, 20, 5, 4, 2, 15, 4, 1, 2, None if (team, i) == ("AAA", 3) else 1, 1, None)
            for team in ("AAA", "BBB") for i in range(6)]
    with duckdb.connect() as connection:
        connection.execute("CREATE TABLE p (" + ", ".join(
            f"{name} {'DATE' if name == 'game_date' else 'VARCHAR' if name in ('team_abbreviation', 'athlete_id', 'athlete_position_abbreviation', 'reason') else 'DOUBLE'}"
            for name in columns) + ")")
        connection.executemany(f"INSERT INTO p VALUES ({', '.join('?' * len(columns))})", rows)
        connection.execute(f"COPY p TO '{path.as_posix()}' (FORMAT parquet)")
    lines = {team: SimpleNamespace(lines=[SimpleNamespace(played=True, athlete_id=f"{team}{i}", minutes=30, points=20,
                                                          starter=i < 5) for i in range(6)]) for team in ("AAA", "BBB")}
    monkeypatch.setattr(q1_data, "_player_manifest_path", lambda *_: path)
    monkeypatch.setattr(q1_data, "_read_player_manifest", lambda *_: {"asset": {"sha256": "x"}})
    monkeypatch.setattr(q1_data, "_snapshot_path", lambda *_: path)
    monkeypatch.setattr(q1_data, "_row_team", lambda row: row["team_abbreviation"])
    monkeypatch.setattr(q1_data, "q1_labels", lambda *_: (None, None))
    monkeypatch.setattr(q1_data, "load_player_boxes", lambda *_: ({("g", team): box for team, box in lines.items()}, None))
    monkeypatch.setattr(v40_data, "load_advanced", lambda *_: None)
    game = SimpleNamespace(game_id="g", game_date=day, season_end_year=2027, home_team_id="AAA", away_team_id="BBB",
                           stage="regular", neutral_site=False)
    match, = stored.season_matches(tmp_path, [game], 2027)
    assert set(match.boxes) == {"BBB"} and match.boxes["BBB"].players[0].stats == (20, 5, 4, 2, 2)
