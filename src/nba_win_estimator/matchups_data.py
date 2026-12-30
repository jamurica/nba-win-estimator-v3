"""Player rows with pregame inputs and the defence of each opponent by position (docs/MATCHUPS_PROTOCOL.md).

The state before a date, the player histories and every input of Stage 8b come from ``player_props_data`` unchanged.
This module adds what each opponent allowed to guards, forwards and centres, next to what those players were expected
to produce from their own rate, minutes and pace. As there, every row of a date is built before the date's boxes are
added, and only the names of the lineup enter, never a minute or a statistic of the target game.

STOCKS (steals + blocks) take the place of PRA in the statistics, so all other numbers stay those of Stage 8b.
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from itertools import groupby
from pathlib import Path

import numpy as np

from .player_props_data import (
    FIRST_TARGET,
    FORM_GAMES,
    LONG_GAMES,
    POSITIONS,
    RATE_HALF_LIVES,
    SEASON_MIN_GAMES,
    STATS,
    TEAMMATE_EXPECTED,
    Match,
    PlayerGame,
    PlayerState,
    State,
    TeamBox,
    game_pace,
    is_eligible,
    shrunk_rates,
)

TARGETS = ("PTS", "REB", "AST", "3PM", "STOCKS")
SLOT = dict(zip(TARGETS, STATS, strict=True))  # The name under which the Stage 8b functions know each statistic.
ABSENCE_INPUTS = ("delta", "same", "surplus", "count", "minutes")
_STATISTICS, _RATES, _GROUPS = len(STATS), len(RATE_HALF_LIVES), len(POSITIONS)


@dataclass(frozen=True, slots=True)
class BoxPlayer(PlayerGame):
    labelled: bool = True  # False when the source gives no position; ``position`` is then only a placeholder.


# --- The defence of each team ----------------------------------------------------------------------------------


@dataclass(slots=True)
class Defence:
    """What a team allowed this season, over all positions and by position, and what was expected from those players."""

    games: int = 0
    actual: np.ndarray = field(default_factory=lambda: np.zeros(_STATISTICS))
    expected: np.ndarray = field(default_factory=lambda: np.zeros((_RATES, _STATISTICS)))
    actual_by: np.ndarray = field(default_factory=lambda: np.zeros((_GROUPS, _STATISTICS)))
    expected_by: np.ndarray = field(default_factory=lambda: np.zeros((_GROUPS, _RATES, _STATISTICS)))


class MatchupState(State):
    """The Stage 8b state with the defences and the players without a position label."""

    def __init__(self, first_pace: float) -> None:
        super().__init__(first_pace)
        self.defences: dict[str, Defence] = {}
        self.league_by = np.zeros((_GROUPS, _STATISTICS))
        self.league_games = 0
        self.unlabelled: set[str] = set()

    def open_season(self, season: int) -> None:
        if self.season != season:
            self.defences, self.league_by, self.league_games = {}, np.zeros((_GROUPS, _STATISTICS)), 0
        super().open_season(season)

    def defence(self, team: str) -> Defence:
        return self.defences.setdefault(team, Defence())

    def add_day(self, matches: Sequence[Match]) -> None:
        if self.prior is not None:  # Without an earlier season there is no expected rate, and no target either.
            level = self.league_pace()
            for match in matches:
                self._add_defences(match, level)
        for match in matches:
            for box in match.boxes.values():
                for item in box.players:
                    (self.unlabelled.discard if getattr(item, "labelled", True) else self.unlabelled.add)(item.athlete)
        super().add_day(matches)

    def _add_defences(self, match: Match, level: float) -> None:
        if not match.boxes:
            return
        pace = game_pace(match.boxes.values())
        for team, box in match.boxes.items():
            defence = self.defence(match.away if team == match.home else match.home)
            defence.games += 1
            self.league_games += 1
            for item in box.players:
                player = self.players.get(item.athlete)
                known = player is not None and bool(player.minutes)
                rates = shrunk_rates(player, self.prior) if known else self.prior.rate[item.position]
                expected, actual = item.minutes * pace / level * rates, np.asarray(item.stats)
                defence.actual += actual
                defence.expected += expected
                if getattr(item, "labelled", True):
                    group = POSITIONS.index(item.position)
                    defence.actual_by[group] += actual
                    defence.expected_by[group] += expected
                    self.league_by[group] += actual


def defence_inputs(state: MatchupState, opponent: str, group: int | None) -> dict[str, np.ndarray | float]:
    """What an opponent allowed so far, to everybody and to one position (None: no label, nothing by position)."""
    defence, games = state.defence(opponent), state.league_games
    nothing = group is None
    return {
        "defence_games": float(defence.games), "defence_actual": defence.actual.copy(),
        "defence_expected": defence.expected.copy(),
        "position_actual": np.zeros(_STATISTICS) if nothing else defence.actual_by[group].copy(),
        "position_expected": np.zeros((_RATES, _STATISTICS)) if nothing else defence.expected_by[group].copy(),
        "raw_allowed": np.zeros(_STATISTICS) if nothing or not defence.games
        else defence.actual_by[group] / defence.games,
        "raw_league": np.zeros(_STATISTICS) if nothing or not games else state.league_by[group] / games,
    }


# --- Rows ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Mates:
    """The rotation teammates of one team before a date (Stage 8b: latest appearance for the team, e of 15 or more)."""

    athletes: tuple[str, ...]
    expected: np.ndarray
    position: np.ndarray
    surplus: np.ndarray  # rate above the league average, (teammate, rate half-life, statistic)

    @classmethod
    def of(cls, state: State, team: str, season: int) -> Mates:
        found = [(a, state.players[a]) for a in sorted(state.members[team])
                 if state.players[a].seasons[-1] >= season - 1 and state.players[a].expected >= TEAMMATE_EXPECTED]
        surplus = [shrunk_rates(p, state.prior) - state.prior.overall for _, p in found]
        return cls(tuple(a for a, _ in found), np.asarray([p.expected for _, p in found]),
                   np.asarray([p.position for _, p in found], dtype=object),
                   np.asarray(surplus).reshape(len(found), _RATES, _STATISTICS))


def absence_inputs(mates: Mates, athlete: str, position: str, reference: Sequence[frozenset[str]],
                   playing: Collection[str], overall: np.ndarray) -> dict[str, float | np.ndarray]:
    """The five absence inputs of Stage 8b for one player under a lineup of names."""
    count = len(mates.athletes)
    change, missing = np.zeros(count), np.zeros(count, dtype=bool)
    if reference and count:
        plays = np.asarray([float(a in playing) for a in mates.athletes])
        shares = np.asarray([sum(a in names for names in reference) / len(reference) for a in mates.athletes])
        others = np.asarray([a != athlete for a in mates.athletes], dtype=bool)
        change = np.where(others, shares - plays, 0.0)
        missing = others & (shares > 0) & (plays == 0)
    vacated = mates.expected * change
    same = mates.position == position if count else np.zeros(0, dtype=bool)
    return {"delta": float(vacated.sum()), "same": float(vacated[same].sum()) if count else 0.0,
            "surplus": np.einsum("m,mhs->hs", vacated, mates.surplus) / (240 * overall),
            "count": float(missing.sum()), "minutes": float(mates.expected[missing].sum()) if count else 0.0}


def _move(player: PlayerState, team: str, season: int) -> int:
    from .player_props_data import _move as original

    return original(player, team, season)


def player_rows(state: MatchupState, match: Match, team: str, athletes: Iterable[str],
                lineups: Mapping[str, Collection[str]]) -> list[dict]:
    """Pregame rows of the eligible ``athletes`` of a team, with the absence inputs of every named lineup.

    A lineup is the set of teammates who play, by name only. The inputs of the lineup "known" carry the names of Stage
    8b (``known_delta``, ...), and every value equals ``player_props_data.team_rows``.
    """
    prior, season = state.prior, match.season
    opponent = match.away if team == match.home else match.home
    own, other = state.team(team), state.team(opponent)
    pace_level = state.league_pace()
    league_rate, league_possessions = state.league_rates()
    mates = Mates.of(state, team, season)
    rest = 10 if own.last_day is None else min(10, (match.day - own.last_day).days)
    allowed, faced = other.allowed / (league_rate * league_possessions), other.faced / league_possessions
    defences: dict[int | None, dict] = {}
    rows = []
    for athlete in sorted(athletes):
        player = state.players.get(athlete)
        if not is_eligible(player):
            continue
        stats = np.asarray(player.stats[-LONG_GAMES:])
        first = bisect_left(player.seasons, season)
        season_games = len(player.seasons) - first
        long_stats = stats.mean(axis=0)
        reference = [player.names[i] for i in range(first, len(player.seasons)) if player.teams[i] == team][-FORM_GAMES:]
        group = None if athlete in state.unlabelled else POSITIONS.index(player.position)
        if group not in defences:
            defences[group] = defence_inputs(state, opponent, group)
        row = {
            "game_id": match.game_id, "day": match.day.toordinal(), "season": season, "athlete": athlete, "team": team,
            "weight": player.weight.copy(), "ew_minutes": player.ew_minutes.copy(),
            "ew_exposure": player.ew_exposure.copy(), "ew_stats": player.ew_stats.copy(),
            "long_stats": long_stats, "long_minutes": float(np.mean(player.minutes[-LONG_GAMES:])),
            "season_stats": (np.mean(np.asarray(player.stats[first:]), axis=0)
                             if season_games >= SEASON_MIN_GAMES else long_stats),
            "last10_stats": stats[-FORM_GAMES:].mean(axis=0),
            "expected": player.expected, "last_minutes": player.minutes[-1],
            "sd_minutes": float(np.std(player.minutes[-FORM_GAMES:])),
            "prior_rate": prior.rate[player.position], "prior_k": prior.credibility[player.position],
            "league_pace": pace_level, "own_pace_sum": own.pace_sum, "own_pace_games": own.pace_games,
            "other_pace_sum": other.pace_sum, "other_pace_games": other.pace_games,
            "allowed_games": allowed, "faced_games": faced,
            "home": float(team == match.home), "rest": float(rest),
            "days_out": float(min(60, (match.day - player.days[-1]).days)), "team_games": float(own.games),
            "season_games": float(season_games), "team_appearances": float(min(LONG_GAMES, player.teams.count(team))),
            "start_share": float(np.mean(player.starts[-FORM_GAMES:])),
            "position": float(POSITIONS.index(player.position)),
            "team_share": float(np.mean([athlete in names for names in own.recent])) if own.recent else 0.0,
            "move": _move(player, team, season), "labelled": float(group is not None), **defences[group],
        }
        for name, playing in lineups.items():
            found = absence_inputs(mates, athlete, player.position, reference, playing, prior.overall)
            row.update({f"{name}_{key}": value for key, value in found.items()})
        rows.append(row)
    return rows


def under_lineup(rows: Mapping[str, np.ndarray], name: str) -> dict[str, np.ndarray]:
    """The rows with the absence inputs of another lineup in the place the Stage 8b functions read."""
    return {**rows, **{f"known_{key}": rows[f"{name}_{key}"] for key in ABSENCE_INPUTS}}


def without_absences(rows: Mapping[str, np.ndarray]) -> dict[str, np.ndarray]:
    """The rows when every teammate plays as often as in the reference games."""
    return {**rows, **{f"known_{key}": np.zeros_like(rows[f"known_{key}"]) for key in ABSENCE_INPUTS}}


def stack(rows: Sequence[Mapping]) -> dict[str, np.ndarray]:
    return {key: np.asarray([row[key] for row in rows]) for key in rows[0]}


def first_pace(matches: Iterable[Match]) -> float:
    """The mean pace of the first season, which has no earlier one."""
    matches = sorted(matches, key=lambda m: (m.day, m.game_id))
    return float(np.mean([game_pace(m.boxes.values()) for m in matches
                          if m.season == matches[0].season and m.boxes]))


def build(matches: Sequence[Match], first_target: int = FIRST_TARGET, *,
          state: MatchupState | None = None) -> tuple[dict[str, np.ndarray] | None, MatchupState]:
    """All population rows in date order with ``y`` and ``minutes`` attached afterwards, and the state at the end.

    Lineups: "known" is who appeared, with a coach's decision or a missing reason counted as available (Stage 8b, Part
    A2); "recent" is who appeared in the team's last game.
    """
    ordered = sorted(matches, key=lambda m: (m.day, m.game_id))
    state = state or MatchupState(first_pace(ordered))
    rows: list[dict] = []
    for _, group in groupby(ordered, key=lambda m: m.day):
        today = list(group)
        state.open_season(today[0].season)
        for match in today:
            if not match.target or match.season < first_target:
                continue
            for team in (match.home, match.away):
                box = match.boxes.get(team)
                if box is None:
                    continue
                outcome, recent = {p.athlete: p for p in box.players}, state.team(team).recent
                lineups = {"known": box.names | box.available, "recent": recent[-1] if recent else frozenset()}
                for row in player_rows(state, match, team, box.names, lineups):
                    item = outcome[row["athlete"]]
                    rows.append(row | {"y": np.asarray(item.stats), "minutes": item.minutes})
        state.add_day(today)
    return (stack(rows) if rows else None), state


# --- Loading ---------------------------------------------------------------------------------------------------


def extra_columns(path: Path) -> dict[tuple[str, str, str], tuple[float, bool]]:
    """Steals + blocks, and whether a position is given, by (date, team, player) for everybody with minutes."""
    import duckdb

    from .q1_data import _row_team

    settings = {"autoinstall_known_extensions": "false", "autoload_known_extensions": "false", "threads": "1"}
    with duckdb.connect(":memory:", config=settings) as connection:
        found = connection.execute(
            "SELECT game_date, team_id, team_abbreviation, athlete_id, steals, blocks, athlete_position_abbreviation "
            "FROM read_parquet(?) WHERE minutes > 0 AND athlete_id IS NOT NULL", [str(path)]).fetchall()
    output = {}
    for day, number, abbreviation, athlete, steals, blocks, label in found:
        try:
            team = _row_team({"team_id": number, "team_abbreviation": abbreviation})
        except ValueError:
            continue
        if steals is None or blocks is None:
            raise ValueError(f"Missing steals or blocks on {day}")
        output[(str(day)[:10], team, str(athlete))] = float(steals) + float(blocks), bool(str(label or "").strip())
    return output


def with_stocks(match: Match, extra: Mapping[tuple[str, str, str], tuple[float, bool]]) -> Match:
    """The match with steals + blocks in the last place of the statistics and the label flag of each player."""
    boxes = {}
    for team, box in match.boxes.items():
        players = []
        for item in box.players:
            stocks, labelled = extra[(match.day.isoformat(), team, item.athlete)]
            players.append(BoxPlayer(item.athlete, item.position, item.minutes, item.starter,
                                     (*item.stats[:-1], stocks), item.possessions, labelled))
        boxes[team] = TeamBox(team, tuple(players), box.available)
    return replace(match, boxes=boxes)


def load(data_dir: Path, last_season: int) -> tuple[list[Match], dict]:
    """The validated matches of Stage 8b with steals + blocks. No file of a later season is opened."""
    from .player_props_data import load_matches
    from .q1_data import (
        _player_asset,
        _player_root,
        _read_player_manifest,
        _snapshot_path,
    )

    matches, coverage = load_matches(data_dir, last_season, prospective=last_season > 2026)
    root, extra = _player_root(data_dir), {}
    for season in coverage:
        digest = _read_player_manifest(root, season)["asset"]["sha256"]
        extra |= extra_columns(_snapshot_path(root, digest, _player_asset(season)))
    return [with_stocks(match, extra) for match in matches], coverage


def last_day(matches: Iterable[Match]) -> date:
    return max(match.day for match in matches)
