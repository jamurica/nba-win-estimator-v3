"""The order of a conference, the play-in and the bracket, on invented leagues."""

import numpy as np
import pytest

from nba_win_estimator import season_rules as rules
from nba_win_estimator.season_rules import DIVISION, EAST, WEST, Known, Table
from nba_win_estimator.team_strength import INDEX, TEAMS, N

ALWAYS_HOME = lambda home, away: np.ones(len(home))  # noqa: E731


def _rng(seed=1):
    return np.random.default_rng(seed)


def _level() -> np.ndarray:
    """Every pair split its games, so every team is tied with every other one."""
    same = DIVISION[:, None] == DIVISION[None, :]
    wins = np.where(same, 2, 1)
    np.fill_diagonal(wins, 0)
    return wins


def _beat(wins, winner, loser, games=1):
    """Turn lost games of ``winner`` against ``loser`` into won ones."""
    wins[INDEX[winner], INDEX[loser]] += games
    wins[INDEX[loser], INDEX[winner]] -= games


def _order(wins, side=EAST, points=None, seed=1) -> list[str]:
    place = rules.standings(wins[None], _rng(seed), points).place[0]
    return [TEAMS[i] for i in sorted(side, key=lambda i: place[i])]


def _above(wins, first, second, points=None, side=EAST) -> bool:
    """Whether the answer is the same for many draws, so no draw decided it."""
    found = {_order(wins, side, points, seed).index(first) < _order(wins, side, points, seed).index(second) for seed in range(12)}
    assert len(found) == 1, "a draw decided"
    return found.pop()


def _lift(wins, team, games):
    """Wins against the far end of the other conference, which change no criterion among the teams of a tie."""
    for other in (WEST if INDEX[team] in EAST else EAST)[:games]:
        _beat(wins, team, TEAMS[other])


def test_two_teams_are_separated_by_their_own_games_first():
    wins = _level()
    _beat(wins, "BOS", "MIA")  # BOS won the season series ...
    _beat(wins, "MIA", "DET")  # ... and both have the same record.
    _beat(wins, "DET", "BOS")
    for team in ("BOS", "MIA"):
        _lift(wins, team, 5)
    assert _above(wins, "BOS", "MIA")


def test_a_division_winner_goes_first_when_the_series_was_even():
    wins = _level()
    for team, lift in (("BOS", 5), ("PHI", 6), ("MIA", 5)):  # PHI wins the division of BOS, MIA its own.
        _lift(wins, team, lift)
    assert _above(wins, "MIA", "BOS")


def test_the_division_record_counts_only_inside_one_division():
    wins = _level()
    _lift(wins, "NYK", 8)  # The division winner, so that criterion does not separate.
    for team in ("BOS", "PHI"):
        _lift(wins, team, 4)
    _beat(wins, "BOS", "TOR")
    _beat(wins, "MIL", "BOS")
    assert _above(wins, "BOS", "PHI")


def test_the_conference_record_comes_next():
    wins = _level()
    for team in ("NYK", "CLE"):
        _lift(wins, team, 8)
    _lift(wins, "BOS", 4)
    _lift(wins, "CHI", 5)
    _beat(wins, "BOS", "WAS")
    assert _above(wins, "BOS", "CHI")


def test_the_point_difference_decides_when_all_else_is_equal_and_else_a_draw():
    wins = _level()
    points = np.zeros(N)
    points[INDEX["CHA"]] = 5
    assert _order(wins, points=points)[0] == "CHA"
    assert len({_order(wins, seed=seed)[0] for seed in range(20)}) > 3


def test_three_teams_compare_the_games_among_them_and_the_rest_start_again():
    wins = _level()
    for division in ("NYK", "CLE", "ATL"):  # Three division winners out of the way.
        _lift(wins, division, 10)
    for team in ("BOS", "CHI", "MIA"):
        _lift(wins, team, 4)
    _beat(wins, "BOS", "CHI")
    _beat(wins, "BOS", "MIA")
    for other in ("TOR", "BKN"):
        _beat(wins, other, "BOS")
    for team, other in (("CHI", "IND"), ("MIA", "ORL")):
        _beat(wins, team, other)
    points = np.zeros(N)
    points[INDEX["MIA"]] = 9  # Between CHI and MIA everything is equal down to this.
    order = [team for team in _order(wins, points=points) if team in ("BOS", "CHI", "MIA")]
    assert order == ["BOS", "MIA", "CHI"]


def test_a_cycle_of_wins_ends():
    wins = _level()
    for first, second in (("BOS", "CHI"), ("CHI", "MIA"), ("MIA", "BOS")):
        _beat(wins, first, second)
    assert sorted(_order(wins)) == sorted(TEAMS[i] for i in EAST)


def test_teams_without_a_game_are_ordered_too():
    place = rules.standings(np.zeros((3, N, N), dtype=int), _rng()).place
    assert all(sorted(row[side]) == list(range(1, 16)) for row in place for side in (EAST, WEST))


# --- Play-in and bracket ------------------------------------------------------------------------------------------


def _table() -> Table:
    place = np.zeros((1, N), dtype=int)
    for side in (EAST, WEST):
        place[0, side] = np.arange(1, 16)
    share = 1 - place / 20
    share[0, WEST] -= 0.001  # The East has home court in the Finals.
    return Table(place, share, (share * 82).astype(int))


def _post(chance=ALWAYS_HOME, known=None):
    return rules.postseason(_table(), np.zeros((1, N, N), dtype=int), chance, _rng(), known)


def test_the_play_in_gives_two_places():
    seeds = _post().seeds["East"][0]
    # Home teams win: 7 beats 8, 9 beats 10, and the loser 8 is at home against 9.
    assert list(seeds) == list(EAST[:8])
    away = _post(lambda home, _: np.zeros(len(home))).seeds["East"][0]
    # Visitors win: 8 beats 7, 10 beats 9, then 10 wins at 7.
    assert list(away[6:]) == [EAST[7], EAST[9]]


def test_the_favourites_go_through_the_bracket_of_the_nba():
    met = []

    def chance(home, away):
        met.append((int(home[0]), int(away[0])))
        return (home < away).astype(float) if (home[0] in EAST) == (away[0] in EAST) else np.isin(home, EAST).astype(float)

    found = _post(chance)
    pairs = {tuple(sorted((list(EAST).index(a) + 1, list(EAST).index(b) + 1))) for a, b in met if a in EAST and b in EAST}
    assert {(1, 8), (4, 5), (2, 7), (3, 6), (1, 4), (2, 3), (1, 2)} <= pairs
    assert found.champions["East"][0] == EAST[0] and found.champions["West"][0] == WEST[0] and found.title[0] == EAST[0]


def test_home_court_follows_the_pattern_of_the_nba():
    # Only the home team ever wins, so the team with home court takes the seventh game.
    first, second = np.asarray([0]), np.asarray([1])
    known = np.zeros((N, N), dtype=int)
    assert rules._series(first, second, ALWAYS_HOME, known, _rng())[0] == 0
    known[1, 0] = 1  # It lost its first home game, and now the other team needs only its own three.
    assert rules._series(first, second, ALWAYS_HOME, known, _rng())[0] == 1


def test_played_games_of_the_postseason_stay_as_they_were():
    known = Known.nothing()
    known.play_in[EAST[7], EAST[6]] = 1  # 8 won at 7.
    known.playoffs[EAST[3], EAST[4]] = 0
    known.playoffs[EAST[4], EAST[3]] = 4  # 5 has already beaten 4.
    found = _post(known=known)
    assert found.seeds["East"][0][6] == EAST[7] and found.seeds["East"][0][7] == EAST[6]
    known.playoffs[EAST[4], EAST[0]] = known.playoffs[EAST[4], EAST[1]] = 4
    assert _post(known=known).champions["East"][0] == EAST[4]


def test_the_chances_of_the_postseason_add_up():
    table = rules.standings(np.broadcast_to(_level(), (4000, N, N)), _rng())
    found = rules.postseason(table, np.zeros((4000, N, N), dtype=int), lambda home, _: np.full(len(home), 0.5), _rng())
    assert np.bincount(found.title, minlength=N).sum() == 4000
    assert np.bincount(found.title, minlength=N) / 4000 == pytest.approx(np.full(N, 1 / 30), abs=0.015)
    assert all(len(set(row)) == 8 for side in ("East", "West") for row in found.seeds[side][:50])
