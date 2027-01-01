"""The strength from handicaps: known strengths come back, nothing later is read, and the rule of the protocol."""

from datetime import date, timedelta

import numpy as np
import pytest

from nba_win_estimator import season_market as market
from nba_win_estimator.season_market_study import decide
from nba_win_estimator.season_simulation import Remaining, baseline, simulate
from nba_win_estimator.team_strength import INDEX, TEAMS, N

DAY = date(2031, 1, 1)
TRUE = np.linspace(-9, 9, N)


def handicaps(days: int = 30, home: float = 2.5, noise: float = 0.0) -> list[market.Handicap]:
    """Fifteen games on every day before DAY, drawn again each day."""
    rng, found = np.random.default_rng(5), []
    for back in range(1, days + 1):
        order = rng.permutation(N)
        for a, b in zip(order[:15], order[15:], strict=True):
            neutral = back == 3
            margin = TRUE[a] - TRUE[b] + (0 if neutral else home) + noise * rng.standard_normal()
            found.append(market.Handicap(DAY - timedelta(days=back), TEAMS[a], TEAMS[b], margin, neutral))
    return found


def test_exact_handicaps_give_back_the_strengths_and_the_home_advantage():
    found = market.ratings(handicaps(), DAY)
    assert found.points == pytest.approx(TRUE, abs=1e-6)
    assert found.home == pytest.approx(2.5) and found.games == 450
    assert found.points.sum() == pytest.approx(0, abs=1e-6)


def test_a_handicap_of_today_later_or_older_than_thirty_days_changes_nothing():
    rows = handicaps()
    wrong = [market.Handicap(DAY + timedelta(days=n), TEAMS[0], TEAMS[1], 50.0) for n in (0, 1, 9, -31, -40)]
    assert np.array_equal(market.ratings(rows, DAY).points, market.ratings([*rows, *wrong], DAY).points)
    last = market.Handicap(DAY - timedelta(days=30), TEAMS[0], TEAMS[1], 50.0)
    assert not np.allclose(market.ratings(rows, DAY).points, market.ratings([*rows, last], DAY).points)


def test_a_game_of_thirty_days_ago_weighs_half_of_one_of_today():
    """Two teams that met twice with other handicaps, each beside a full table of even games."""
    even = [market.Handicap(one.game_date, one.home, one.away, 0.0, True) for one in handicaps(5)]
    def level(back: int) -> float:
        rows = [*even, market.Handicap(DAY - timedelta(days=back), TEAMS[0], TEAMS[1], 1.0, True)]
        weights = [0.5 ** ((DAY - one.game_date).days / 30) for one in rows]
        x = np.zeros((len(rows), N))
        for place, one in enumerate(rows):
            x[place, INDEX[one.home]], x[place, INDEX[one.away]] = 1, -1
        y = np.asarray([one.margin for one in rows])
        w = np.diag(weights)
        expected = np.linalg.pinv(x.T @ w @ x) @ x.T @ w @ y
        found = market.ratings(rows, DAY).points
        assert found == pytest.approx(expected, abs=1e-9)
        return found[0]
    assert level(1) > level(30) > 0


def test_fewer_than_five_handicaps_of_one_team_give_no_strength():
    rows = handicaps(5)
    assert market.ratings(rows, DAY) is not None
    assert market.counts(market.window(rows, DAY)).tolist() == [5] * N
    assert market.ratings(rows[:-1], DAY) is None and market.ratings([], DAY) is None


def season(strengths, simulations: int = 2000):
    games = [(a, b) for a in range(N) for b in range(N) if a != b]
    remaining = Remaining(tuple(map(str, range(len(games)))), np.asarray([a for a, _ in games]), np.asarray([b for _, b in games]),
                          np.zeros(len(games), dtype=int), np.zeros(len(games), dtype=bool))
    return simulate(strengths, np.zeros((N, N), dtype=int), remaining, np.random.default_rng(1), simulations=simulations)


def test_the_chance_of_a_win_follows_the_handicap_and_the_mean_lies_between_both():
    from scipy.special import ndtr

    strong = season(market.strength(market.ratings(handicaps(), DAY), 0.0, 0.0, 12.0))
    margins = TRUE[:, None] - TRUE[None, :]
    chances = ndtr((margins + 2.5) / 12) + ndtr((margins - 2.5) / 12)
    np.fill_diagonal(chances, 0)
    assert strong.won.mean(axis=0) == pytest.approx(chances.sum(axis=1), abs=0.5)
    even = season(baseline(np.zeros((N, N), dtype=int), 8.0, 0.55))
    both = market.halves(even, strong)
    assert len(both.won) == 2000
    assert both.won.mean(axis=0) == pytest.approx((even.won[:1000].mean(axis=0) + strong.won[:1000].mean(axis=0)) / 2)
    assert np.array_equal(both.table.place[1000:], strong.table.place[:1000])
    assert np.array_equal(both.post.seeds["East"][:1000], even.post.seeds["East"][:1000])
    assert np.array_equal(both.post.title[1000:], strong.post.title[:1000])


@pytest.mark.parametrize(("market_row", "mean_row", "shown"), [
    ((3.5, 0.79), (3.6, 0.80), "market"), ((3.5, 0.77), (3.6, 0.80), "market_mean"), ((3.5, 0.77), (3.8, 0.80), "baseline"),
    ((3.7, 0.79), (3.7, 0.90), "baseline"), ((3.6, 0.786), (3.5, 0.786), "market_mean")])
def test_a_new_strength_needs_a_lower_error_and_a_range_that_holds_as_often(market_row, mean_row, shown):
    rows = {"baseline": (3.7, 0.786), "market": market_row, "market_mean": mean_row}
    assert decide({name: {"all": {"mae": mae, "held": held}} for name, (mae, held) in rows.items()})["shown"] == shown
