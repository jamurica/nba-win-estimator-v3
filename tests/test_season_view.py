"""Season in View: the simulation, the daily save and what the page says. A small invented league only."""

import sqlite3
from collections import Counter
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest

from nba_win_estimator import (
    season_rules,
    season_simulation,
    season_store,
    season_study,
    season_view,
)
from nba_win_estimator.app import season_rows
from nba_win_estimator.app.demo_season_view import SEASON, _league
from nba_win_estimator.data import Game
from nba_win_estimator.season_simulation import BASELINE, ELO, STRENGTH, Remaining
from nba_win_estimator.team_strength import INDEX, N

DAY = date(2026, 2, 1)
NOW = datetime(2026, 2, 1, 15, tzinfo=UTC)


@pytest.fixture(scope="module")
def league():
    """An invented season, and a season before it: Elo and the home share need one."""
    played, planned, _ = _league(date(2026, 7, 1))
    before = [Game(f"B{g.game_id}", SEASON - 1, g.game_date.replace(year=g.game_date.year - 1) if g.game_date.month != 2 or g.game_date.day != 29
                   else date(g.game_date.year - 1, 2, 28), g.home_team_id, g.away_team_id, g.home_score, g.away_score) for g in played]
    return sorted(before, key=lambda g: (g.game_date, g.game_id)), played, planned


def _body(league, day=DAY, method=BASELINE, planned=None, played=None, **options):
    before, own, plan = league
    options = {"simulations": 400, "swing_simulations": 200, **options}
    return season_view.day_body([*before, *(own if played is None else played)], plan if planned is None else planned, SEASON, day,
                                method=method, **options)


def test_the_page_uses_the_choice_of_the_study():
    assert season_view.METHOD == BASELINE and season_view.SETTINGS[BASELINE] == (8.0,)
    assert "72%" in season_view.RANGE_NOTE


@pytest.mark.parametrize("method", [BASELINE, ELO])
def test_the_numbers_of_a_date_fit_together(league, method):
    body = _body(league, method=method)
    teams = body["teams"]
    assert body["played"] + body["remaining"] == 1230 and not body["missing"] and not body["overdue"]
    assert sum(row["wins"] for row in teams.values()) == pytest.approx(1230, abs=0.2)
    for name, total in (("top6", 12), ("play_in", 8), ("playoffs", 16), ("conference", 2), ("title", 1)):
        assert sum(row[name] for row in teams.values()) == pytest.approx(total, abs=0.01)
    assert all(row["low"] <= row["wins"] <= row["high"] and row["games"] == 82 for row in teams.values())
    assert len(body["tonight"]) == body["tonight_games"] > 0


def test_later_results_never_change_a_saved_date(league):
    _, own, _ = league
    future = [replace(g, home_score=g.away_score + 1, away_score=g.home_score) if g.game_date >= DAY else g for g in own]
    assert _body(league) == _body(league, played=future) == _body(league, played=[g for g in own if g.game_date < DAY])


def test_a_strong_team_is_found_and_a_strength_is_never_certain():
    wins = np.full((N, N), 1)
    np.fill_diagonal(wins, 0)
    best, worst = INDEX["OKC"], INDEX["WAS"]
    wins[best], wins[:, best] = 2, 0
    wins[:, worst], wins[worst] = 2, 0
    wins[best, best] = wins[worst, worst] = 0
    games = [season_view.Planned(f"G{i}", 2026, DAY + timedelta(days=i), "OKC", "WAS") for i in range(20)]
    found = season_simulation.simulate(season_simulation.baseline(wins, 8, 0.55), wins, Remaining.of(games, DAY), np.random.default_rng(1),
                                       simulations=4000)
    won = found.won[:, best] - wins[best].sum()
    share = won.mean() / 20
    assert share > 0.95
    level = np.full(N, 1500.0)
    fixed, drawn = (season_simulation.simulate(season_simulation.elo(level, error, 0), wins, Remaining.of(games, DAY), np.random.default_rng(1),
                                               simulations=4000, places=False).won[:, best].std() for error in (0, 90))
    assert drawn > 1.3 * fixed


def test_a_neutral_game_has_no_home_edge_and_a_week_moves_the_strengths():
    wins = np.zeros((N, N), dtype=int)
    for neutral, expected in ((False, 0.64), (True, 0.5)):
        games = Remaining.of([season_view.Planned("G", 2026, DAY, "BOS", "NYK", neutral)], DAY)
        found = season_simulation.simulate(season_simulation.elo(np.full(N, 1500.0), 0, 0), wins, games, np.random.default_rng(3),
                                           simulations=20_000, places=False)
        assert found.home_won.mean() == pytest.approx(expected, abs=0.012)


def _finished(league):
    _, own, _ = league
    return [g for g in own if g.stage == "regular"]


def test_a_team_already_in_or_out_has_no_chance_left_to_move(league):
    """On the last day nearly every place is fixed; the simulation says so and the page still avoids 0% and 100%."""
    last = max(g.game_date for g in league[1])
    teams = _body(league, day=last)["teams"]
    assert {row["title"] for row in teams.values()} != {0.0}
    settled = [row for row in teams.values() if row["top6"] in (0.0, 1.0)]
    assert len(settled) >= 20
    assert season_rows.percent(0.0) == "below 1%" and season_rows.percent(0.004) == "below 1%" and "100%" not in season_rows.percent(1.0)
    assert season_rows.percent(0.374) == "37%"


def test_a_finished_season_gives_its_real_table(league):
    own = _finished(league)
    body = season_view.outcome_body([*own], SEASON)
    wins = Counter(g.home_team_id if g.home_score > g.away_score else g.away_team_id for g in own)
    assert {team: row["wins"] for team, row in body["teams"].items()} == dict(wins)
    assert body["teams"]["BOS"]["playoffs"] is None  # No playoff game is known, so nothing is said.
    assert season_view.outcome_body(own[:-1], SEASON) is None
    done = season_view.evaluation([_body(league)], body)
    assert done["dates"] == 1 and 0 <= done["held"] <= 1 and "title" not in done["chances"]
    assert season_view.evaluation([], body) is None


def test_missing_and_moved_games_are_named_and_never_invented(league):
    _, own, plan = league
    lost = [g for g in plan if g.game_date > DAY and "BOS" in (g.home_team_id, g.away_team_id)][:2]
    body = _body(league, planned=[g for g in plan if g not in lost])
    assert body["missing"]["BOS"] == 2 and sum(body["missing"].values()) == 4
    assert body["teams"]["BOS"]["games"] == 80 and any("BOS" in text for text in season_rows.problems(body))
    late = next(g for g in own if g.game_date < DAY)
    body = _body(league, played=[g for g in own if g.game_id != late.game_id])
    assert body["overdue"] == [{"home": late.home_team_id, "away": late.away_team_id, "planned": late.game_date.isoformat()}]
    assert body["remaining"] == _body(league)["remaining"] + 1
    moved = [replace(g, game_date=g.game_date + timedelta(days=3)) if g.game_id == late.game_id else g for g in own]
    assert _body(league, played=moved)["remaining"] == _body(league)["remaining"]
    with pytest.raises(ValueError):
        _body(league, planned=[*plan, replace(plan[-1], game_id="more", game_date=DAY + timedelta(days=60))])


def test_the_games_of_tonight_change_a_chance_in_the_right_direction(league):
    body = _body(league, swing_simulations=600)
    for game in body["tonight"]:
        home = game["teams"][game["home"]]
        assert home[0] >= home[1] and home[2] >= home[3]
    assert _body(league, deadline=0.0)["tonight"] == []


# --- The step ------------------------------------------------------------------------------------------------------


def _step(tmp_path, league, monkeypatch, day=DAY, planned=None, **more):
    before, own, plan = league
    monkeypatch.setattr(season_view, "read_schedule", lambda *_: (plan if planned is None else planned, ""))
    monkeypatch.setattr(season_view, "SIMULATIONS", 200)
    monkeypatch.setattr(season_view, "day_body", lambda *args, **options: _small(*args, **options))
    return season_view.season_step(tmp_path, [*before, *own], day=day, now=NOW, season=SEASON, **more)


_real = season_view.day_body


def _small(*args, **options):
    return _real(*args, **{**options, "simulations": 100, "swing_simulations": 50})


def test_a_date_is_saved_once_and_a_second_run_changes_nothing(tmp_path, league, monkeypatch):
    path = season_store.store_path(tmp_path)
    first = _step(tmp_path, league, monkeypatch)
    assert first["season_view"] == f"Season in View saved for {DAY}" and "season_error" not in first
    saved = path.read_bytes()
    assert "season_view" not in _step(tmp_path, league, monkeypatch) and path.read_bytes() == saved
    _step(tmp_path, league, monkeypatch, day=DAY + timedelta(days=1))
    assert list(season_store.read(path, season_store.DAY)) == [season_store.day_key(SEASON, DAY + timedelta(days=i)) for i in (0, 1)]


def test_a_date_waits_for_the_results_of_the_night_before(tmp_path, league, monkeypatch):
    path = season_store.store_path(tmp_path)
    status = _step(tmp_path, league, monkeypatch, complete=False)
    assert "season_view" not in status and "season_error" not in status and season_store.read(path, season_store.DAY) == {}
    assert _step(tmp_path, league, monkeypatch)["season_view"] == f"Season in View saved for {DAY}"


@pytest.mark.parametrize("error", [RuntimeError, AttributeError, MemoryError])
def test_no_kind_of_failure_reaches_the_update(tmp_path, league, monkeypatch, error):
    def broken(*_, **__):
        raise error("broken")

    monkeypatch.setattr(season_view, "read_schedule", broken)
    monkeypatch.setattr(season_view, "_save_parts", broken)
    assert "broken" in season_view.season_step(tmp_path, league[0] + league[1], day=DAY, now=NOW, season=SEASON)["season_error"]


def test_a_postponed_game_with_a_new_date_counts_once(league):
    _, own, plan = league
    old, other = plan[-1], next(game for game in plan if not {game.home_team_id, game.away_team_id} & {plan[-1].home_team_id, plan[-1].away_team_id})
    new = replace(old, game_id="999999", game_date=old.game_date + timedelta(days=2))
    with pytest.raises(season_view.ScheduleError, match="more than 82"):
        season_view.rest_of([*plan, new], own, DAY)
    called_off = {old.game_id, other.game_id}  # The other one has no new date yet, so it stays.
    assert season_view.without_replaced([*plan, new], called_off) == [*(game for game in plan if game is not old), new]
    assert season_view.without_replaced(plan, called_off) == list(plan)


def test_a_failure_becomes_one_sentence_and_never_an_error(tmp_path, league, monkeypatch):
    def broken(*_):
        raise season_view.ScheduleError("no schedule")

    monkeypatch.setattr(season_view, "read_schedule", broken)
    status = season_view.season_step(tmp_path, league[0] + league[1], day=DAY, now=NOW, season=SEASON)
    assert "no schedule" in status["season_error"] and not season_store.store_path(tmp_path).exists()
    season_store.store_path(tmp_path).parent.mkdir(parents=True)
    season_store.store_path(tmp_path).write_bytes(b"not a database, but long enough to be read as one" * 20)
    assert "season_error" in _step(tmp_path, league, monkeypatch)


def test_a_schedule_that_was_never_downloaded_is_no_failure_but_a_damaged_one_is(tmp_path, league):
    history = league[0] + league[1]
    status = season_view.season_step(tmp_path, history, day=DAY, now=NOW, season=SEASON)
    assert "season_error" not in status and "season_view" not in status
    manifest = tmp_path / "v40/manifests" / f"{SEASON}.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("{}", encoding="utf-8")
    assert "schedule" in season_view.season_step(tmp_path, history, day=DAY, now=NOW, season=SEASON)["season_error"]


def test_nothing_is_saved_outside_the_season(tmp_path, league, monkeypatch):
    status = _step(tmp_path, league, monkeypatch, day=date(2026, 8, 1))
    assert "season_view" not in status


def test_the_store_only_appends(tmp_path):
    path = season_store.store_path(tmp_path)
    assert season_store.read(path, season_store.DAY) == {} and season_store.save(path, [], now=NOW) == 0
    season_store.save(path, [(season_store.DAY, "a", {"x": 1})], now=NOW)
    assert season_store.save(path, [(season_store.DAY, "a", {"x": 1})], now=NOW) == 0
    season_store.save(path, [(season_store.DAY, "a", {"x": 2})], now=NOW)
    entry = season_store.read(path, season_store.DAY)["a"]
    assert (entry.revision, entry.body) == (2, {"x": 2})
    with sqlite3.connect(path) as connection:
        for statement in ("UPDATE entries SET body = '{}'", "DELETE FROM entries"):
            with pytest.raises(sqlite3.Error):
                connection.execute(statement)
    connection.close()
    with pytest.raises(ValueError):
        season_store.save(path, [("other", "a", {})], now=NOW)


# --- The study -----------------------------------------------------------------------------------------------------


def test_the_rule_prefers_the_simple_strength_only_when_it_beats_the_baseline():
    def decide(base, elo, m5b):
        return season_study.decide({BASELINE: base, ELO: elo, STRENGTH: m5b})["shown"]

    assert decide(4.0, 3.03, 3.0) == ELO and decide(4.0, 3.04, 3.0) == STRENGTH
    assert decide(3.0, 3.2, 3.1) == BASELINE and decide(3.01, 3.02, 3.0) == STRENGTH


def test_the_crps_is_the_distance_for_a_sure_forecast():
    sure = np.full((10, 1), 41)
    assert season_study.crps(sure, np.asarray([44]))[0] == pytest.approx(3)
    assert season_study.crps(np.asarray([[40], [42]]), np.asarray([41]))[0] == pytest.approx(0.5)


def test_a_replay_gets_the_calendar_without_results(league):
    before, own, _ = league
    games = [*before, *own]
    turned = [replace(g, home_score=g.away_score + 1, away_score=g.home_score) if g.game_date >= DAY and g.season_end_year == SEASON else g
              for g in games]
    for method, values in ((BASELINE, (8.0,)), (ELO, (60.0, 15.0))):
        first, second = (season_study.replay(method, values, g, SEASON, DAY, None, 100) for g in (games, turned))
        assert (first.wins == second.wins).all()
    assert season_rules.GAMES == 82
