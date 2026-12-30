"""The order of a conference, the play-in and the playoff bracket, for many simulated seasons at once.

The rules are those of docs/SEASON_PROTOCOL.md, read on nba.com on 2026-12-30. Every array has one row per simulation;
teams are positions in ``TEAMS``. ``wins[s, i, j]`` is the number of games team i won against team j.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from .team_strength import INDEX, TEAMS, N

DIVISIONS = {
    "Atlantic": "BOS BKN NYK PHI TOR", "Central": "CHI CLE DET IND MIL", "Southeast": "ATL CHA MIA ORL WAS",
    "Northwest": "DEN MIN OKC POR UTA", "Pacific": "GSW LAC LAL PHX SAC", "Southwest": "DAL HOU MEM NOP SAS",
}
CONFERENCES = {"East": ("Atlantic", "Central", "Southeast"), "West": ("Northwest", "Pacific", "Southwest")}
DIVISION = np.empty(N, dtype=int)
for _number, _teams in enumerate(DIVISIONS.values()):
    DIVISION[[INDEX[team] for team in _teams.split()]] = _number
EAST = np.flatnonzero(DIVISION < 3)
WEST = np.flatnonzero(DIVISION >= 3)
GAMES = 82
DIRECT, LAST = 6, 10  # Places 1 to 6 go to the playoffs, places 7 to 10 to the play-in.
HOME_PATTERN = (True, True, False, False, True, False, True)  # 2-2-1-1-1, seen from the team with home court.
EPS = 1e-9

TWO = ("head", "division", "division_record", "conference", "own", "other", "points", "draw")
MORE = ("division", "head", "division_record", "conference", "own", "points", "draw")
FOR_DIVISION_TWO = tuple(name for name in TWO if name != "division")  # The winner of the division is what is asked.
FOR_DIVISION_MORE = tuple(name for name in MORE if name != "division")

type Chance = Callable[[np.ndarray, np.ndarray], np.ndarray]  # (home team, visitor) per simulation: chance at home


def conference_of(team: str) -> str:
    return "East" if DIVISION[INDEX[team]] < 3 else "West"


def _share(won: np.ndarray, games: np.ndarray) -> np.ndarray:
    """Winning share; without a game the criterion cannot separate, so everyone has the same value."""
    return np.divide(won, games, out=np.full(np.broadcast_shapes(won.shape, games.shape), 0.5), where=games > 0)


def _break_ties(rank: np.ndarray, teams: np.ndarray, wins: np.ndarray, values: dict[str, np.ndarray],
                two: tuple[str, ...], more: tuple[str, ...]) -> np.ndarray:
    """Places 0, 1, 2... of ``teams``. ``rank`` counts the teams with a better record; equal ranks are ties.

    One criterion after the other is applied to every tied group. Whenever it separates some of a group, those still
    tied start again from the first criterion of a tie of their size.
    """
    rank = rank.copy()
    step = np.zeros_like(rank)
    own = wins[:, teams[:, None], teams[None, :]].astype(float)
    division = DIVISION[teams]
    same = division[:, None] == division[None, :]
    todo = np.arange(len(rank))
    others = ~np.eye(len(teams), dtype=bool)
    while True:
        tied = (rank[todo][:, :, None] == rank[todo][:, None, :]) & others
        keep = tied.any(axis=(1, 2))
        todo, tied = todo[keep], tied[keep]
        if not len(todo):
            return rank
        size = tied.sum(axis=2) + 1
        value = np.zeros(size.shape)
        for group, names in ((size == 2, two), (size > 2, more)):
            for number, name in enumerate(names):
                here = group & (step[todo] == number)
                if not here.any():
                    continue
                if name == "head":
                    won = (own[todo] * tied).sum(axis=2)
                    lost = (own[todo].transpose(0, 2, 1) * tied).sum(axis=2)
                    found = _share(won, won + lost)
                elif name == "division_record":
                    together = (~tied | same).all(axis=2)
                    found = np.where(together, values[name][todo][:, teams], 0.0)
                else:
                    found = values[name][todo][:, teams]
                value[here] = found[here]
        # After the last criterion two teams would stay tied for ever; the order of the list ends that.
        value = np.where(step[todo] >= np.where(size == 2, len(two), len(more)), -np.arange(len(teams), dtype=float), value)
        better = tied & (value[:, None, :] > value[:, :, None] + EPS)
        worse = tied & (value[:, None, :] < value[:, :, None] - EPS)
        split = (better | worse).any(axis=2)
        split = split | (tied & split[:, None, :]).any(axis=2)
        rank[todo] += better.sum(axis=2)
        step[todo] = np.where(split, 0, step[todo] + 1)


@dataclass(frozen=True, slots=True)
class Table:
    """``place[s, team]`` from 1 to 15 in the own conference, and the share of games won."""

    place: np.ndarray
    share: np.ndarray
    won: np.ndarray


def standings(wins: np.ndarray, rng: np.random.Generator, points: np.ndarray | None = None) -> Table:
    """The final places. ``points`` is the real point difference per team; without it the draw decides that step."""
    wins = np.asarray(wins)
    lost = wins.transpose(0, 2, 1)
    won, games = wins.sum(axis=2), wins.sum(axis=2) + lost.sum(axis=2)
    share = _share(won, games)
    east = DIVISION < 3
    conference = east[:, None] == east[None, :]
    division = DIVISION[:, None] == DIVISION[None, :]
    draw = rng.random(won.shape)

    def record(against: np.ndarray) -> np.ndarray:
        """Share of wins against a set of teams: (30, 30), or (simulations, 30) when it differs by simulation."""
        if against.shape == (N, N):
            w, x = np.einsum("sij,ij->si", wins, against), np.einsum("sij,ij->si", lost, against)
        else:
            w, x = np.einsum("sij,sj->si", wins, against), np.einsum("sij,sj->si", lost, against)
        return _share(w, w + x)

    eligible = np.zeros(share.shape, dtype=bool)
    for side in (EAST, WEST):
        tenth = -np.sort(-share[:, side], axis=1)[:, LAST - 1]
        eligible[:, side] = share[:, side] >= tenth[:, None] - EPS
    in_east = east[None, :]
    from_east, from_west = record((eligible & in_east).astype(int)), record((eligible & ~in_east).astype(int))
    values = {
        "division_record": record(division.astype(int)), "conference": record(conference.astype(int)),
        "own": np.where(in_east, from_east, from_west), "other": np.where(in_east, from_west, from_east),
        "points": np.zeros(share.shape) if points is None else np.broadcast_to(points, share.shape).astype(float),
        "draw": draw,
    }
    winners = np.zeros(share.shape)
    for number in range(len(DIVISIONS)):
        teams = np.flatnonzero(DIVISION == number)
        rank = _better(share[:, teams])
        rank = _break_ties(rank, teams, wins, values, FOR_DIVISION_TWO, FOR_DIVISION_MORE)
        winners[:, teams] = rank == 0
    values["division"] = winners
    place = np.empty(share.shape, dtype=int)
    for side in (EAST, WEST):
        place[:, side] = 1 + _break_ties(_better(share[:, side]), side, wins, values, TWO, MORE)
    return Table(place, share, won)


def _better(share: np.ndarray) -> np.ndarray:
    return (share[:, None, :] > share[:, :, None] + EPS).sum(axis=2)


@dataclass(frozen=True, slots=True)
class Known:
    """Results of the postseason so far: ``wins[i, j]`` = games team i won against team j."""

    play_in: np.ndarray
    playoffs: np.ndarray

    @classmethod
    def nothing(cls) -> Known:
        return cls(np.zeros((N, N), dtype=int), np.zeros((N, N), dtype=int))


@dataclass(frozen=True, slots=True)
class Postseason:
    """One team per row and simulation. ``seeds[side]`` holds the eight playoff teams in the order of their places."""

    seeds: dict[str, np.ndarray]
    champions: dict[str, np.ndarray]
    title: np.ndarray


def _by_place(table: Table, side: np.ndarray) -> np.ndarray:
    return side[np.argsort(table.place[:, side], axis=1)]


def _one_game(home: np.ndarray, away: np.ndarray, chance: Chance, known: np.ndarray, rng: np.random.Generator):
    """(winner, loser) of a play-in game, from its real result where it has been played."""
    won = rng.random(len(home)) < chance(home, away)
    won = np.where(known[home, away] > 0, True, np.where(known[away, home] > 0, False, won))
    return np.where(won, home, away), np.where(won, away, home)


def _series(first: np.ndarray, second: np.ndarray, chance: Chance, known: np.ndarray, rng: np.random.Generator
            ) -> np.ndarray:
    """The winner of a best of seven; ``first`` has home court. Games already played keep their winner."""
    a, b = known[first, second].astype(int), known[second, first].astype(int)
    played = a + b
    at_home, away = chance(first, second), 1 - chance(second, first)
    for number, home in enumerate(HOME_PATTERN):
        open_game = (number >= played) & (a < 4) & (b < 4)
        won = rng.random(len(first)) < (at_home if home else away)
        a += open_game & won
        b += open_game & ~won
    return np.where(a > b, first, second)


def postseason(table: Table, wins: np.ndarray, chance: Chance, rng: np.random.Generator, known: Known | None = None
               ) -> Postseason:
    known = known or Known.nothing()
    seeds, champions = {}, {}
    rows = np.arange(len(table.place))
    for name, side in (("East", EAST), ("West", WEST)):
        order = _by_place(table, side)
        seventh, loser = _one_game(order[:, 6], order[:, 7], chance, known.play_in, rng)
        winner, _ = _one_game(order[:, 8], order[:, 9], chance, known.play_in, rng)
        eighth, _ = _one_game(loser, winner, chance, known.play_in, rng)
        teams = np.column_stack([order[:, :DIRECT], seventh, eighth])
        seeds[name] = teams

        def play(x: np.ndarray, y: np.ndarray, teams: np.ndarray = teams) -> np.ndarray:
            """A series between two places; the winner keeps his place, and the higher place has home court."""
            high, low = np.minimum(x, y), np.maximum(x, y)
            best = _series(teams[rows, high], teams[rows, low], chance, known.playoffs, rng)
            return np.where(best == teams[rows, high], high, low)

        at = [np.full(len(rows), number) for number in range(8)]
        upper = play(play(at[0], at[7]), play(at[3], at[4]))
        lower = play(play(at[1], at[6]), play(at[2], at[5]))
        champions[name] = teams[rows, play(upper, lower)]
    east, west = champions["East"], champions["West"]
    difference = table.share[rows, east] - table.share[rows, west]
    head = wins[rows, east, west].astype(int) - wins[rows, west, east]
    east_home = np.where(np.abs(difference) > EPS, difference > 0,
                         np.where(head != 0, head > 0, rng.random(len(rows)) < 0.5))
    title = _series(np.where(east_home, east, west), np.where(east_home, west, east), chance, known.playoffs, rng)
    return Postseason(seeds, champions, title)


def team_names(positions: np.ndarray) -> list[str]:
    return [TEAMS[int(position)] for position in positions]
