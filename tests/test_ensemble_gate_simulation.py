from datetime import date, timedelta

import numpy as np

from nba_win_estimator.ensemble_gate_simulation import (
    Paired,
    _crossing,
    simulate,
    windows,
)


def _paired(shift_ll: float = 0.0, games_per_day: int = 8, days: int = 70) -> Paired:
    rng = np.random.default_rng(1)
    n = games_per_day * days
    day_list = [date(2023, 11, 1) + timedelta(days=i // games_per_day) for i in range(n)]
    active = rng.uniform(0.4, 0.8, n)
    noise = rng.normal(0, 0.01, n)
    ae = rng.uniform(0, 20, n)
    return Paired(2023, day_list, active, active + noise - noise.mean() + shift_ll, active + 0.05, ae, ae.copy(),
                  active + noise, ae.copy())


def test_windows_start_on_every_date_with_a_complete_sample():
    paired = _paired()
    found = windows(paired)
    assert found[0] == (date(2023, 11, 1), 0, 304)  # 300 games end on day 38; that day's games are kept
    assert all(size >= 300 and len(set(paired.days[first:first + size])) >= 20 for _, first, size in found)
    assert len(found) == 70 - 38 + 1


def test_crossing_interpolates_the_first_fall_below_a_level():
    assert _crossing([0, 1, 2], [0.9, 0.6, 0.2], 0.5) == 1.25
    assert _crossing([0, 1], [0.4, 0.1], 0.5) == 0.0
    assert _crossing([0, 1], [0.9, 0.8], 0.5) is None


def test_an_equal_candidate_passes_and_a_much_worse_one_fails():
    equal = simulate([_paired()])
    assert equal["share"]["passed"] == 1.0 and equal["share"]["elo_only_failure"] == 0.0
    assert equal["sweeps"]["log_loss"]["pass_rate"][-1] == 0.0
    worse = simulate([_paired(shift_ll=0.02)])
    assert worse["share"]["log_loss"] == 0.0 and worse["share"]["passed"] == 0.0
