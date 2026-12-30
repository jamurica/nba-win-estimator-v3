"""The chance of a blowout from a typed handicap, and the study behind it, on synthetic games."""

from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from nba_win_estimator import blowout_study as study
from nba_win_estimator import handicap_blowout as blowout
from nba_win_estimator import market_store, market_values
from nba_win_estimator.app import matchups_rows

TIPOFF = datetime(2026, 12, 20, 0, tzinfo=UTC)
GAME = {"fixture_id": "g1", "game_date": "2026-12-19", "home_team_id": "DEN", "away_team_id": "DAL",
        "tipoff_utc": TIPOFF.isoformat()}


def save(path, change, moment):
    market_store.save(path, [change], now=moment)


def test_both_chances_come_from_one_distribution():
    for size in (0, 0.5, 4.5, 12.5, 22, 30):
        fifteen, twenty = (blowout.chance(size, limit) for limit in blowout.LIMITS)
        assert 0 < twenty < fifteen < 1
        assert blowout.chance(size, 15, either=True) > fifteen
        line = study.Line(blowout.START, blowout.SLOPE, blowout.SPREAD)
        assert blowout.chance(size, 20, either=True) == pytest.approx(float(line.chance(size, 20, "any")))
    assert blowout.chance(15, 15) > blowout.chance(5, 15)


def test_the_newest_handicap_before_tipoff_counts_and_mine_comes_first(tmp_path):
    path = tmp_path / "market.sqlite3"

    def found():
        return blowout.typed_handicap(market_store.read(path), GAME, TIPOFF)

    assert found() is None
    early = TIPOFF - timedelta(hours=5)
    save(path, market_values.other_change(market_store.read(path), GAME, market_values.HANDICAP, 3.5, None, None, None, now=early), early)
    assert (found().side, found().size, found().market) == ("away", 3.5, True)
    save(path, market_values.own_change(market_store.read(path), GAME, market_values.HANDICAP, -12.5, None, None), early)
    assert (found().side, found().size, found().market) == ("home", 12.5, False)
    save(path, market_values.own_change(market_store.read(path), GAME, market_values.HANDICAP, -20, None, None), TIPOFF)
    assert found().size == 12.5  # At tipoff it is too late.


def test_the_sentences_say_how_rare_it_is_and_keep_our_margin_a_fact():
    typed = blowout.Typed(-12.5, False)
    assert matchups_rows.handicap_text(GAME, typed) == "DEN \u221212.5"
    assert "about 1 game in 12 since 2007-08, about 1 game in 7 in the last three seasons" in matchups_rows.rare_text(typed)
    assert "less than 1 game in 2,000" in matchups_rows.rare_text(blowout.Typed(30, False))
    assert "2.5 points less than the handicap" in matchups_rows.beside_text({**GAME, "margin": 10.0}, typed)
    assert "14.5 points less" in matchups_rows.beside_text({**GAME, "margin": 2.0}, blowout.Typed(12.5, False))
    even = blowout.Typed(0, False)
    assert even.side is None and matchups_rows.handicap_text(GAME, even) == "Even" and not matchups_rows.rare_text(even)


# --- The study --------------------------------------------------------------------------------------------------------


def league(seasons=range(2010, 2016), games=600, seed=3):
    """Margins that follow the handicap with a normal error, so the method must find them again."""
    rng = np.random.default_rng(seed)
    n = len(seasons) * games
    handicap = rng.integers(1, 30, n) / 2
    season = np.repeat(list(seasons), games)
    day = np.concatenate([np.sort(rng.integers(0, 160, games)) + 730000 + 365 * i for i in range(len(seasons))])
    return study.Games([f"g{i}" for i in range(n)], season, day, handicap, np.rint(handicap + rng.normal(0, 12, n)))


def test_the_fit_finds_a_known_line_and_a_window_uses_earlier_seasons_only():
    games = league()
    line = study.fit_line(games.handicap, games.margin)
    assert (line.slope, line.sd) == (pytest.approx(1, abs=0.06), pytest.approx(12, abs=0.5))
    rows = games.of([2014])
    before = study.handicap_chance(games, rows, 3, "favourite", 15)
    later = games.season >= 2014
    changed = study.Games(games.ids, games.season, games.day, games.handicap, np.where(later, 99, games.margin))
    assert np.array_equal(before, study.handicap_chance(changed, rows, 3, "favourite", 15))
    assert np.array_equal(study.league_chance(games, rows, 3, "any", 20), study.league_chance(changed, rows, 3, "any", 20))


def test_a_pick_em_has_no_favourite():
    games = study.Games(["a", "b"], np.array([2014, 2014]), np.array([1, 2]), np.array([0.0, 4.0]), np.array([-18, 18]))
    rows = np.array([0, 1])
    assert list(study.usable(games, rows, "favourite")) == [1] and list(study.usable(games, rows, "any")) == [0, 1]
    assert list(study.hit(games, rows, "any", 15)) == [1, 1] and list(study.hit(games, rows, "favourite", 15)) == [0, 1]


def test_the_rule_needs_both_limits():
    def row(side, limit, high):
        return {"side": side, "limit": limit, "against_league": {"difference": -0.01, "low": -0.02, "high": high},
                "against_ours": {"difference": -0.01, "low": -0.02, "high": -0.001}}

    good = [row(side, limit, -0.001) for side, limit in study.EVENTS]
    assert study.rule(good)["use_handicap"]
    assert not study.rule([*good[:3], row(*study.EVENTS[3], 0.001)])["use_handicap"]
