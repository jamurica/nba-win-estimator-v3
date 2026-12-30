"""The player model behind the Matchups page: V3 of Stage 8b with known absences, fitted on the finished seasons.

It is built on this computer from the player boxes the app already holds, once per season, and kept as one checked file
under ``data/matchups/model``. Building it takes longer than a Daily Update may, so it is split into steps: one per
finished season and one per statistic. Every finished step is stored, and the next run goes on from there.

The settings are those of the study (docs/MATCHUPS_PROTOCOL.md). The file holds plain arrays, never a pickled object:
the trees are read by ``Trees``, whose predictions are compared with scikit-learn's own before a fit is stored.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import zlib
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from itertools import groupby
from pathlib import Path
from zipfile import BadZipFile

import numpy as np

from .current_data import SUPPORTED_SEASON
from .matchups_data import (
    SLOT,
    TARGETS,
    BoxPlayer,
    MatchupState,
    first_pace,
    player_rows,
    stack,
)
from .matchups_models import (
    LIMITS,
    boosting_inputs,
    minutes_of,
    overall_v1,
    without_opponent,
)
from .player_props_data import (
    COLUMNS,
    FIRST_TARGET,
    POSITIONS,
    Match,
    PlayerState,
    Prior,
    TeamBox,
    is_available,
    position_group,
)
from .player_props_models import SETS, fit_boosting, fit_minutes

METHOD = "matchups-1"  # A new name for every change of a formula, a setting or a stored field.
KNOWN = SETS[1]
FOLDER = Path("matchups") / "model"
FIRST_SEASON = FIRST_TARGET - 1


def _boosting(leaves: int, iterations: int) -> dict:
    return {KNOWN: {"leaves": leaves, "iterations": iterations}}


# The frozen settings of Stage 8b, and those of STOCKS tuned in this study. PRA is the place of STOCKS.
SETTINGS = {
    "minutes": {"half_life": 2, "kappa": 0},
    "targets": {
        "PTS": {"half_life": 4, "kappa": 3, "rate_half_life": 10, "matchup_games": 10, "boosting": _boosting(16, 100)},
        "REB": {"half_life": 4, "kappa": 3, "rate_half_life": 20, "matchup_games": 10, "boosting": _boosting(4, 200)},
        "AST": {"half_life": 4, "kappa": 3, "rate_half_life": 10, "matchup_games": 25, "boosting": _boosting(4, 200)},
        "3PM": {"half_life": 8, "kappa": 3, "rate_half_life": 20, "matchup_games": 25, "boosting": _boosting(4, 200)},
        "PRA": {"half_life": 8, "kappa": 10, "rate_half_life": 40, "matchup_games": 25, "boosting": _boosting(4, 100)},
    },
}
# Not needed for a fit: the parts of the study that did not pass, and names.
_LEFT_OUT = ("defence_", "position_", "raw_", "recent_", "game_id", "athlete", "team", "labelled")
_KEPT = ("team_games", "team_appearances", "team_share")


class ModelError(ValueError):
    """The player model cannot be built or read; the text says why."""


# --- Matches of one season -------------------------------------------------------------------------------------


def finished_games(data_dir: Path, season: int) -> list:
    """The games of one finished season, as ``player_props_data.closed_games`` reads all of them."""
    from .current_data import CALENDARS, CLOSED_SEASONS
    from .daily_forecast import (
        SOURCE_CACHE,
        _archive,
        _completed,
        _read_window,
        validate_final_history,
    )

    if season not in CLOSED_SEASONS:
        return [game for game in _archive(data_dir) if game.season_end_year == season]
    calendar = CALENDARS[season]
    observations, _ = _read_window(data_dir / SOURCE_CACHE, season, calendar.opening_day, calendar.last_game, offline=True)
    games = _completed(observations)
    validate_final_history(games, season)
    return games


def missing_boxes(data_dir: Path, season: int = SUPPORTED_SEASON) -> list[int]:
    """The seasons before ``season`` whose player boxes the model needs and this computer does not have."""
    from .q1_data import _player_manifest_path, _player_root

    return [year for year in range(FIRST_SEASON, season)
            if not _player_manifest_path(_player_root(data_dir), year).is_file()]


def season_matches(data_dir: Path, games: Iterable, season: int) -> list[Match]:
    """The validated matches of one season with steals + blocks, as ``matchups_data.load`` builds them for all.

    A team box with a missing statistic counts as no box, so one bad row of the source costs one game and not the season.
    """
    import duckdb

    from .q1_data import (
        _player_asset,
        _player_manifest_path,
        _player_root,
        _read_player_manifest,
        _row_team,
        _snapshot_path,
        load_player_boxes,
        q1_labels,
    )
    from .v40_data import load_advanced

    games = [game for game in games if game.season_end_year == season]
    root = _player_root(data_dir)
    if not games:
        return []
    if not _player_manifest_path(root, season).is_file():
        raise ModelError(f"The player boxes of {season - 1}-{season % 100:02d} are not on this computer")
    advanced = load_advanced(data_dir, games)
    labels, _ = q1_labels(data_dir, games, advanced)
    boxes, _ = load_player_boxes(data_dir, games, advanced, labels)
    path = _snapshot_path(root, _read_player_manifest(root, season)["asset"]["sha256"], _player_asset(season))
    columns = (*COLUMNS, "steals", "blocks")
    settings = {"autoinstall_known_extensions": "false", "autoload_known_extensions": "false", "threads": "1"}
    with duckdb.connect(":memory:", config=settings) as connection:
        found = connection.execute(f"SELECT {', '.join(columns)} FROM read_parquet(?) WHERE minutes > 0",
                                   [str(path)]).fetchall()
        idle = connection.execute("SELECT game_date, team_id, team_abbreviation, athlete_id, reason FROM read_parquet(?) "
                                  "WHERE coalesce(minutes, 0) = 0 AND athlete_id IS NOT NULL", [str(path)]).fetchall()

    def team_of(number: object, abbreviation: object) -> str | None:
        try:
            return _row_team({"team_id": number, "team_abbreviation": abbreviation})
        except ValueError:
            return None

    raw = {}
    for values in found:
        row = dict(zip(columns, values, strict=True))
        if team := team_of(row["team_id"], row["team_abbreviation"]):
            raw[(str(row["game_date"])[:10], team, str(row["athlete_id"]))] = row
    listed: dict[tuple[str, str], set[str]] = defaultdict(set)
    for day, number, abbreviation, athlete, reason in idle:
        if (team := team_of(number, abbreviation)) and is_available(reason):
            listed[(str(day)[:10], team)].add(str(athlete))
    matches = []
    for game in games:
        valid, day = {}, game.game_date.isoformat()
        for team in (game.home_team_id, game.away_team_id):
            box = boxes.get((game.game_id, team))
            if box is None:
                continue
            players = []
            for line in box.lines:
                if not line.played:
                    continue
                row = raw[(day, team, line.athlete_id)]
                if row["minutes"] != line.minutes or row["points"] != line.points:
                    raise ModelError(f"Statistics of {game.game_id} do not match the validated box")
                numbers = [row[name] for name in columns if name not in COLUMNS[:5]]
                if any(value is None or not np.isfinite(float(value)) for value in numbers):
                    players = []
                    break
                stats = (float(row["points"]), float(row["rebounds"]), float(row["assists"]),
                         float(row["three_point_field_goals_made"]), float(row["steals"]) + float(row["blocks"]))
                possessions = float(row["field_goals_attempted"] + 0.44 * row["free_throws_attempted"]
                                    - row["offensive_rebounds"] + row["turnovers"])
                label = row["athlete_position_abbreviation"]
                players.append(BoxPlayer(line.athlete_id, position_group(label), float(line.minutes), bool(line.starter),
                                         stats, possessions, bool(str(label or "").strip())))
            if not players:
                continue
            valid[team] = TeamBox(team, tuple(players), frozenset(listed[(day, team)]))
        matches.append(Match(game.game_id, game.game_date, season, game.home_team_id, game.away_team_id,
                             game.stage == "regular" and not game.neutral_site, valid))
    return matches


def replay(state: MatchupState, matches: Iterable[Match], before: date | None = None) -> MatchupState:
    """Add finished games in date order, without building any row."""
    ordered = sorted((m for m in matches if before is None or m.day < before), key=lambda m: (m.day, m.game_id))
    for _, group in groupby(ordered, key=lambda m: m.day):
        today = list(group)
        state.open_season(today[0].season)
        state.add_day(today)
    return state


class FinishedSeasons(MatchupState):
    """The state while the model is built: a fit needs no defence by position, and a new season starts without one."""

    def _add_defences(self, match: Match, level: float) -> None:
        pass


def season_rows(state: MatchupState, matches: Iterable[Match]) -> dict[str, np.ndarray] | None:
    """The rows of one finished season as ``matchups_data.build`` makes them, without what a fit does not read."""
    rows: list[dict] = []
    for _, group in groupby(sorted(matches, key=lambda m: (m.day, m.game_id)), key=lambda m: m.day):
        today = list(group)
        state.open_season(today[0].season)
        for match in today:
            for team, box in match.boxes.items() if match.target and match.season >= FIRST_TARGET else ():
                outcome = {p.athlete: p for p in box.players}
                rows += [{key: value for key, value in row.items() if _needed(key)}
                         | {"y": np.asarray(outcome[row["athlete"]].stats), "minutes": outcome[row["athlete"]].minutes}
                         for row in player_rows(state, match, team, box.names, {"known": box.names | box.available})]
        state.add_day(today)
    return stack(rows) if rows else None


# --- The state between two seasons -----------------------------------------------------------------------------


def pack_state(state: MatchupState) -> dict[str, np.ndarray]:
    """Everything a new season takes over, as plain arrays. The season must just have been opened."""
    names = [a for a, p in state.players.items() if p.minutes]
    players = [state.players[a] for a in names]
    teams = sorted({team for p in players for team in p.teams})
    code = {team: i for i, team in enumerate(teams)}

    def joined(values: Callable[[PlayerState], Sequence], dtype) -> np.ndarray:
        return np.asarray([v for p in players for v in values(p)], dtype=dtype)

    prior = state.prior
    return {
        "season": np.asarray(state.season), "first_pace": np.asarray(state.first_pace),
        "athletes": np.asarray(names), "counts": np.asarray([len(p.minutes) for p in players]),
        "minutes": joined(lambda p: p.minutes, float), "stats": joined(lambda p: p.stats, float),
        "starts": joined(lambda p: p.starts, bool), "seasons": joined(lambda p: p.seasons, np.int32),
        "teams": joined(lambda p: [code[t] for t in p.teams], np.int32), "team_names": np.asarray(teams),
        "days": joined(lambda p: [d.toordinal() for d in p.days], np.int64),
        "position": np.asarray([p.position for p in players]), "weight": np.stack([p.weight for p in players]),
        "ew_minutes": np.stack([p.ew_minutes for p in players]), "ew_exposure": np.stack([p.ew_exposure for p in players]),
        "ew_stats": np.stack([p.ew_stats for p in players]), "unlabelled": np.asarray(sorted(state.unlabelled), dtype=str),
        "prior_season": np.asarray(prior.season), "prior_stats": prior.stats,
        "prior_possessions": np.asarray(prior.possessions), "prior_pace": np.asarray(prior.pace),
        "prior_rate": np.stack([prior.rate[p] for p in POSITIONS]),
        "prior_credibility": np.stack([prior.credibility[p] for p in POSITIONS]), "prior_overall": prior.overall,
    }


def unpack_state(found: Mapping[str, np.ndarray], kind: type[MatchupState] = MatchupState) -> MatchupState:
    """The state ``pack_state`` stored. Who played with whom in earlier seasons is left out: no input reads it."""
    state = kind(float(found["first_pace"]))
    state.season = int(found["season"])
    state.prior = Prior(int(found["prior_season"]), found["prior_stats"], float(found["prior_possessions"]),
                        float(found["prior_pace"]), dict(zip(POSITIONS, found["prior_rate"], strict=True)),
                        dict(zip(POSITIONS, found["prior_credibility"], strict=True)), found["prior_overall"])
    state.unlabelled = set(found["unlabelled"].tolist())
    ends = np.cumsum(found["counts"]).tolist()
    minutes, stats, starts = found["minutes"].tolist(), found["stats"].tolist(), found["starts"].tolist()
    seasons, days = found["seasons"].tolist(), [date.fromordinal(d) for d in found["days"].tolist()]
    names = found["team_names"].tolist()
    teams, nobody = [names[i] for i in found["teams"].tolist()], frozenset()
    for i, (athlete, end) in enumerate(zip(found["athletes"].tolist(), ends, strict=True)):
        start = ends[i - 1] if i else 0
        state.players[athlete] = PlayerState(
            minutes[start:end], [tuple(row) for row in stats[start:end]], starts[start:end], seasons[start:end],
            teams[start:end], days[start:end], [nobody] * (end - start), str(found["position"][i]), found["weight"][i],
            found["ew_minutes"][i], found["ew_exposure"][i], found["ew_stats"][i])
        state.members[teams[end - 1]].add(athlete)
    return state


# --- Trees -----------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Trees:
    """The fitted trees of one statistic as arrays. ``predict`` repeats scikit-learn's Poisson prediction."""

    baseline: float
    roots: np.ndarray
    feature: np.ndarray
    threshold: np.ndarray
    left: np.ndarray
    right: np.ndarray
    value: np.ndarray
    leaf: np.ndarray

    @classmethod
    def of(cls, model) -> Trees:
        nodes = [predictor.nodes for (predictor,) in model._predictors]
        roots = np.cumsum([0, *(len(n) for n in nodes[:-1])])
        joined = np.concatenate(nodes)
        shift = np.repeat(roots, [len(n) for n in nodes])
        return cls(float(np.ravel(model._baseline_prediction)[0]), roots, joined["feature_idx"].astype(np.int64),
                   joined["num_threshold"].astype(float), joined["left"].astype(np.int64) + shift,
                   joined["right"].astype(np.int64) + shift, joined["value"].astype(float),
                   joined["is_leaf"].astype(bool))

    def predict(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=float)
        if not np.isfinite(x).all():
            raise ModelError("An input of the player model is missing")
        rows, total = np.arange(len(x)), np.full(len(x), self.baseline)
        for root in self.roots.tolist():
            node = np.full(len(x), root)
            while not self.leaf[node].all():
                go_left = x[rows, self.feature[node]] <= self.threshold[node]
                node = np.where(self.leaf[node], node, np.where(go_left, self.left[node], self.right[node]))
            total += self.value[node]
        return np.exp(total)

    def arrays(self, name: str) -> dict[str, np.ndarray]:
        return {f"{name}.{key}": np.asarray(getattr(self, key)) for key in self.__dataclass_fields__}

    @classmethod
    def read(cls, found: Mapping[str, np.ndarray], name: str) -> Trees:
        values = {key: found[f"{name}.{key}"] for key in cls.__dataclass_fields__}
        return cls(**values | {"baseline": float(values["baseline"])})


# --- The stored model ------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PlayerModel:
    season: int
    gamma: np.ndarray  # How absent teammates move expected minutes (M2 of Stage 8b).
    trees: Mapping[str, Trees]
    shares: Mapping[int, float]  # The league's share of games with at least this final margin, finished seasons.
    fitted_rows: int
    arrays: Mapping[str, np.ndarray]

    def state(self) -> MatchupState:
        """A fresh state at the start of the season."""
        return unpack_state({key[6:]: value for key, value in self.arrays.items() if key.startswith("state.")})


def _signature(season: int) -> str:
    text = json.dumps({"method": METHOD, "settings": SETTINGS, "season": season, "statistics": TARGETS}, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def model_path(data_dir: Path, season: int = SUPPORTED_SEASON) -> Path:
    return data_dir / FOLDER / f"player-model-{season}-{_signature(season)}.npz"


def _parts(data_dir: Path, season: int) -> list[Path]:
    """The stored steps in order: the finished seasons, then the statistics."""
    folder = data_dir / FOLDER / f"building-{season}-{_signature(season)}"
    return [*(folder / f"season-{s}.npz" for s in range(FIRST_SEASON, season)),
            *(folder / f"fit-{target}.npz" for target in TARGETS)]


@dataclass(frozen=True, slots=True)
class Progress:
    done: int
    steps: int

    @property
    def ready(self) -> bool:
        return self.done == self.steps


def progress(data_dir: Path, season: int = SUPPORTED_SEASON) -> Progress:
    parts = _parts(data_dir, season)
    done = len(parts) if model_path(data_dir, season).is_file() else sum(path.is_file() for path in parts)
    return Progress(done, len(parts))


def _write(path: Path, arrays: Mapping[str, np.ndarray]) -> None:
    """Write a whole file or none, with a checksum of its content."""
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(".tmp")
    with pending.open("wb") as stream:
        np.savez(stream, **arrays, checksum=np.asarray(_checksum(arrays)))
    pending.replace(path)


def _checksum(arrays: Mapping[str, np.ndarray]) -> str:
    digest = hashlib.sha256()
    for key in sorted(arrays):
        value = np.ascontiguousarray(arrays[key])
        digest.update(f"{key}:{value.dtype.str}:{value.shape}".encode())
        digest.update(value.tobytes())
    return digest.hexdigest()


def _read(path: Path) -> dict[str, np.ndarray]:
    try:
        with np.load(path, allow_pickle=False) as found:
            arrays = {key: found[key] for key in found.files}
        stored = str(arrays.pop("checksum"))
    except (OSError, ValueError, KeyError, EOFError, BadZipFile, zlib.error) as error:
        raise ModelError(f"{path.name} cannot be read. {error}") from error
    if stored != _checksum(arrays):
        raise ModelError(f"{path.name} is damaged")
    return arrays


def load_model(data_dir: Path, season: int = SUPPORTED_SEASON) -> PlayerModel | None:
    """The stored model of a season, or None while it is not finished."""
    path = model_path(data_dir, season)
    if not path.is_file():
        return None
    found = _read(path)
    return PlayerModel(season, found["gamma"], {t: Trees.read(found, t) for t in TARGETS},
                       dict(zip(LIMITS, found["shares"].tolist(), strict=True)), int(found["fitted_rows"]), found)


# --- Building --------------------------------------------------------------------------------------------------


def _needed(name: str) -> bool:
    return name in _KEPT or name == "position" or not name.startswith(_LEFT_OUT)


def fit_inputs(rows: Mapping[str, np.ndarray], target: str) -> tuple[np.ndarray, np.ndarray]:
    """The inputs of V3 with known absences and its exposure, V1."""
    first = without_opponent(rows, SETTINGS, target) * overall_v1(rows, SETTINGS, target)
    return boosting_inputs(rows, SETTINGS, target, KNOWN), first


class _Building:
    """What several steps of one run share."""

    def __init__(self, data_dir: Path, season: int) -> None:
        self.data_dir, self.season, self.parts = data_dir, season, _parts(data_dir, season)
        self._rows: dict[str, np.ndarray] | None = None
        self._state: tuple[int, MatchupState] | None = None

    def step(self, path: Path) -> None:
        if path.stem.startswith("season-"):
            self._season(path, int(path.stem[7:]))
        else:
            self._fit(path, path.stem[4:])

    def _season(self, path: Path, season: int) -> None:
        games = finished_games(self.data_dir, season)
        matches = season_matches(self.data_dir, games, season)
        if not matches:
            raise ModelError(f"No games of {season - 1}-{season % 100:02d}")
        if season == FIRST_SEASON:
            state = FinishedSeasons(first_pace(matches))
        elif self._state is not None and self._state[0] == season:
            state = self._state[1]
        else:
            before = _read(self.parts[season - FIRST_SEASON - 1])
            state = unpack_state({key[6:]: value for key, value in before.items() if key.startswith("state.")},
                                 FinishedSeasons)
        rows = season_rows(state, matches)
        state.open_season(season + 1)
        self._state = season + 1, state
        margins = [abs(g.home_score - g.away_score) for g in games if g.stage == "regular" and not g.neutral_site]
        _write(path, {**{f"rows.{key}": value for key, value in (rows or {}).items()}, "margins": np.asarray(margins),
                      **{f"state.{key}": value for key, value in pack_state(state).items()}})

    def rows(self) -> dict[str, np.ndarray]:
        if self._rows is None:
            found = [_read(path) for path in self.parts if path.stem.startswith("season-")]
            found = [{k[5:]: v for k, v in part.items() if k.startswith("rows.")} for part in found]
            found = [part for part in found if part]
            self._rows = {key: np.concatenate([part[key] for part in found]) for key in found[0]}
        return self._rows

    def _fit(self, path: Path, target: str) -> None:
        from threadpoolctl import threadpool_limits

        rows, own = self.rows(), SETTINGS["targets"][SLOT[target]]["boosting"][KNOWN]
        x, first = fit_inputs(rows, target)
        with threadpool_limits(limits=1):  # As in the study: one thread keeps the fit identical between runs.
            model = fit_boosting(x, rows["y"][:, TARGETS.index(target)], first, own["leaves"], own["iterations"])
            trees, sample = Trees.of(model), x[:: max(1, len(x) // 2000)]
            if not np.allclose(trees.predict(sample), model.predict(sample), rtol=1e-12, atol=0):
                raise ModelError(f"The stored trees of {target} do not repeat scikit-learn")
        _write(path, trees.arrays(target))

    def finish(self) -> None:
        rows = self.rows()
        minutes = minutes_of(rows, SETTINGS)
        margins = np.concatenate([_read(path)["margins"] for path in self.parts if path.stem.startswith("season-")])
        found = {"gamma": fit_minutes(rows, minutes, np.ones(len(minutes), dtype=bool)),
                 "shares": np.asarray([np.mean(margins >= limit) for limit in LIMITS]),
                 "fitted_rows": np.asarray(len(minutes))}
        for path in self.parts:
            if path.stem.startswith("fit-"):
                found |= _read(path)
        last = _read(self.parts[self.season - FIRST_SEASON - 1])
        _write(model_path(self.data_dir, self.season),
               found | {key: value for key, value in last.items() if key.startswith("state.")})
        for path in self.parts:  # Only the steps this module wrote for this model.
            path.unlink(missing_ok=True)
        try:
            self.parts[0].parent.rmdir()
        except OSError:  # Something else lies there; it stays.
            pass


def prepare(data_dir: Path, *, budget: float = float("inf"), season: int = SUPPORTED_SEASON,
            tell: Callable[[Progress], None] | None = None, clock: Callable[[], float] = time.monotonic) -> Progress:
    """Go on building until the model is ready or another step might not fit into ``budget`` seconds."""
    now = progress(data_dir, season)
    if now.ready and model_path(data_dir, season).is_file():
        return now
    started, longest, building = clock(), 0.0, _Building(data_dir, season)
    for number, path in enumerate(building.parts):
        if path.is_file():
            continue
        # A step that starts late could end long after the budget, so it waits for the next run.
        begun = clock()
        if begun - started + 1.5 * longest > budget:
            return Progress(number, len(building.parts))
        building.step(path)
        longest = max(longest, clock() - begun)
        if tell:
            tell(Progress(number + 1, len(building.parts)))
    building.finish()
    return Progress(len(building.parts), len(building.parts))


def main(argv: Sequence[str] | None = None) -> int:
    """Build the model in one go, instead of over several Daily Updates."""
    from .balldontlie import _locked
    from .daily_forecast import CURRENT_OUTPUT

    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    data_dir = parser.parse_args(argv).data_dir.resolve()
    if not (data_dir / CURRENT_OUTPUT).is_dir():
        print(f"No exports under {data_dir}. Run Daily Update first.", file=sys.stderr)
        return 2
    try:
        with _locked(data_dir / CURRENT_OUTPUT / "update.lock"):  # Never beside a running operation.
            prepare(data_dir, tell=lambda now: print(f"Step {now.done} of {now.steps} done", flush=True))
    except (OSError, ValueError, KeyError) as error:
        print(f"The player model could not be prepared. {error}", file=sys.stderr)
        return 1
    print("The player model is ready. The next Daily Update saves player forecasts.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
