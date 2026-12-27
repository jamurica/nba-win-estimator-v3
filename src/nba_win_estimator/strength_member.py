"""M5b as a member of the ensemble: frozen parameters, and forecasts from the finished games of earlier dates.

The model is the Kalman filter of ``team_strength`` with its schedule effects (docs/TEAM_STRENGTH_PROTOCOL.md). Its
parameters are fitted once and committed in ``team_strength_m5b.json``; a trained artifact carries a copy with its own
checksum. Nothing is fitted during training or a Daily Update.

A game of season *s* uses parameters fitted on seasons before *s*, as in the study. The production fit, on 2018-19 to
2025-26, therefore serves 2026-27 and every later season. The two older fits are needed only where a training window
or a backtest reaches back into 2024-25 or 2025-26.

``team_strength_m5b_games.json`` holds a short fingerprint of every finished game of the production fit, without its
teams, date or score. Operation 12 compares the finished seasons with it: a few corrected games are allowed and named,
anything more stops the training before it starts.
"""

import argparse
import hashlib
import json
import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import groupby, permutations
from pathlib import Path

import numpy as np

from .data import Game
from .features import FeatureRow, Fixture
from .forecast_ledger import canonical_json, fingerprint
from .members import STRENGTH_MEMBER, StrengthError
from .team_strength import (
    BOUNDS,
    FACTS,
    NAMES,
    Fit,
    fit,
    run_filter,
    schedule_facts,
    slates,
)
from .teams import TEAM_IDS

FORMAT = 1
KIND = "team-strength-m5b"
PARAMETERS_FILE = "team_strength_m5b.json"
PARAMETERS_SHA256 = "cff2e3731658ee10e031404404cdcbe6335792316b227ea195ad69b8929d0fc1"
GAMES_FILE = "team_strength_m5b_games.json"
GAMES_SHA256 = "56e8cfe736c0b0ff238caf7d83f7a5fcff24239b64c232609af24f32f1fd83b3"
MAX_CORRECTED_GAMES = 5  # The maintainer's limit of 2026-12-25 for training on corrected finished games.
FIT_SEASONS = (2025, 2026, 2027)  # Each is fitted on the seasons before it; the last one is the production fit.
FIRST_SEASON = 2019
FACT_KEYS = tuple(name.lower().replace(" ", "_") for name in FACTS)


@dataclass(frozen=True, slots=True)
class StrengthForecast:
    home: float
    away: float
    facts: np.ndarray  # (home or away, fact)


def closed_games_sha256(games: Iterable[Game]) -> str:
    """The identity of the finished seasons the production fit used."""
    rows = sorted([g.game_id, g.game_date.isoformat(), g.season_end_year, g.home_team_id, g.away_team_id, g.home_score,
                   g.away_score, bool(g.neutral_site), g.stage] for g in games if g.season_end_year < FIT_SEASONS[-1])
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def _digest(*parts: object) -> str:
    return hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:8]


def _identity(season: int, day: date, away: str, home: str) -> str:
    return _digest(season, day.isoformat(), away, home)


def _result(game: Game) -> str:
    return _digest(game.season_end_year, game.game_date.isoformat(), game.away_team_id, game.home_team_id,
                   game.away_score, game.home_score, int(game.neutral_site), game.stage)


def _finished(games: Iterable[Game]) -> dict[int, dict[str, Game]]:
    """The games of the seasons the production fit used, by season and identity: date, visitor and home team."""
    seasons: dict[int, dict[str, Game]] = {}
    for game in games:
        if game.season_end_year < FIT_SEASONS[-1]:
            key = _identity(game.season_end_year, game.game_date, game.away_team_id, game.home_team_id)
            if key in seasons.setdefault(game.season_end_year, {}):
                raise ValueError(f"The finished games hold {_named(game)} twice")
            seasons[game.season_end_year][key] = game
    return seasons


def _named(game: Game) -> str:
    return f"{game.game_date} {game.away_team_id} at {game.home_team_id}"


def _missing_names(season: int, identities: set[str]) -> list[str]:
    """The games behind fingerprints, found by trying every date and pair of teams of their season."""
    found, day = {}, date(season - 1, 9, 1)
    while len(found) < len(identities) and day < date(season, 12, 1):  # 2019-20 ended in October.
        for away, home in permutations(sorted(TEAM_IDS), 2):
            key = _identity(season, day, away, home)
            if key in identities:
                found[key] = f"{day} {away} at {home}"
        day += timedelta(days=1)
    unknown = f"an unknown game of {season - 1}-{season % 100:02d}"
    return [found.get(key, unknown) for key in identities]


def game_fingerprints(games: Iterable[Game]) -> dict[str, str]:
    """By season, one string of 16 characters per game: 8 for its date and teams, 8 for these with the result."""
    return {str(season): "".join(sorted(key + _result(game) for key, game in found.items()))
            for season, found in sorted(_finished(games).items())}


def fitted_games() -> dict[int, dict[str, str]]:
    """The committed fingerprints of the production fit's games, checked against their pinned checksum."""
    payload = Path(__file__).with_name(GAMES_FILE).read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(payload).hexdigest() != GAMES_SHA256:
        raise ValueError(f"{GAMES_FILE} differs from its pinned checksum")
    return {int(season): {text[i:i + 8]: text[i + 8:i + 16] for i in range(0, len(text), 16)}
            for season, text in json.loads(payload)["games"].items()}


@dataclass(frozen=True, slots=True)
class GameChanges:
    """How the finished seasons differ from the games M5b was fitted on, as names of games in date order."""

    corrected: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    added: tuple[str, ...] = ()

    @property
    def allowed(self) -> bool:
        return not self.missing and not self.added and len(self.corrected) <= MAX_CORRECTED_GAMES

    def lines(self, limit: int | None = None) -> list[str]:
        """One line for each kind of change, with the names of all its games or of the first ``limit``."""
        return [f"{title} ({len(names)}): {'; '.join(names[:limit])}"
                + (f" and {len(names) - limit} more, all in the run log" if limit and len(names) > limit else "")
                for title, names in (("Corrected since the fit", self.corrected), ("Missing now", self.missing),
                                     ("Added since the fit", self.added)) if names]


def game_changes(games: Iterable[Game]) -> GameChanges:
    """Compare the finished seasons with the games of the production fit.

    A game is its date, visitor and home team. With another score, venue flag or stage it is corrected; with another
    date or team it counts as one game missing and one added.
    """
    now, fitted = _finished(games), fitted_games()
    corrected, missing, added = [], [], []
    for season in sorted(fitted.keys() | now.keys()):
        old, new = fitted.get(season, {}), now.get(season, {})
        missing += _missing_names(season, old.keys() - new.keys())
        added += [_named(new[key]) for key in new.keys() - old.keys()]
        corrected += [f"{_named(game)}, now {game.away_team_id} {game.away_score}, {game.home_team_id} {game.home_score}"
                      for key, game in new.items() if key in old and _result(game) != old[key]]
    return GameChanges(tuple(sorted(corrected)), tuple(sorted(missing)), tuple(sorted(added)))


def _checked_fit(season: int, body: Mapping) -> Fit:
    parameters, effects = dict(body["parameters"]), list(body["effects"])
    seasons = list(body["fit_seasons"])
    values = [*parameters.values(), *effects]
    if set(parameters) != set(NAMES) or len(effects) != 2 * len(FACTS) or any(
        type(value) is not float or not math.isfinite(value) for value in values
    ):
        raise ValueError("Invalid M5b parameters")
    if any(not low * (1 - 1e-9) - 1e-9 <= parameters[name] <= high * (1 + 1e-9) + 1e-9
           for name, (low, high) in BOUNDS.items()):
        raise ValueError("An M5b parameter lies outside its bounds")
    if seasons != list(range(FIRST_SEASON, season)):
        raise ValueError("M5b parameters must be fitted on every season before the one they serve")
    return Fit({name: parameters[name] for name in NAMES}, effects, {"fit_seasons": seasons})


@dataclass(frozen=True, slots=True)
class StrengthMember:
    """M5b with its fits by the first season each of them serves."""

    fits: dict[int, Fit]
    body: dict
    name: str = STRENGTH_MEMBER

    @classmethod
    def restore(cls, body: Mapping) -> "StrengthMember":
        content = {key: value for key, value in body.items() if key != "sha256"}
        if body.get("sha256") != fingerprint(content):
            raise ValueError("The M5b parameters failed their checksum")
        if content.get("format") != FORMAT or content.get("kind") != KIND or content.get("facts") != list(FACTS):
            raise ValueError("Unsupported M5b parameters")
        fits = {int(season): _checked_fit(int(season), item) for season, item in content["fits"].items()}
        if not fits:
            raise ValueError("M5b has no parameters")
        return cls(dict(sorted(fits.items())), dict(body))

    @classmethod
    def packaged(cls) -> "StrengthMember":
        """The committed parameters, checked against the pinned checksum of their file."""
        payload = Path(__file__).with_name(PARAMETERS_FILE).read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha256(payload).hexdigest() != PARAMETERS_SHA256:
            raise ValueError(f"{PARAMETERS_FILE} differs from its pinned checksum")
        return cls.restore(json.loads(payload))

    def parameters(self) -> dict:
        return self.body

    @property
    def sha256(self) -> str:
        return self.body["sha256"]

    def season_fit(self, season: int) -> Fit:
        """The parameters for a game of ``season``: fitted on earlier seasons only."""
        key = min(season, max(self.fits))
        if key not in self.fits:
            raise ValueError(f"M5b has no parameters fitted before season {season - 1}-{season % 100:02d}")
        return self.fits[key]

    def _replay(self, games: Sequence[Game], season: int) -> dict[str, StrengthForecast]:
        """Forecasts of every regular-season game of ``season``, each from the state before its own date."""
        fitted = self.season_fit(season)
        known = [game for game in games if game.season_end_year <= season]
        facts = schedule_facts(known)
        found = run_filter(fitted.parameters, slates(known, facts), np.asarray(fitted.effects), season)[2]
        return {key: StrengthForecast(value.home, value.away, facts[key]) for key, value in found.items()}

    def forecasts(self, history: Iterable[Game], matchups: Iterable[Game | Fixture]) -> dict[str, StrengthForecast]:
        """Pregame forecasts by game ID. A game sees finished games of earlier NBA dates only, never its own date.

        A matchup of ``history`` is forecast during the replay. Any other one is a fixture: only the history before its
        date is replayed, and it enters with missing scores, so a use of its result could only give a missing forecast.
        Postponed and unplayed games are not in the history, so they count neither for the state nor for the schedule.
        """
        history, matchups = list(history), list(matchups)
        played = {game.game_id: game for game in history}
        seasons, fixtures = set(), defaultdict(list)
        for item in matchups:
            if played.get(item.game_id) == item:
                seasons.add(item.season_end_year)
            else:
                fixtures[item.game_date].append(item)
        output: dict[str, StrengthForecast] = {}
        try:
            wanted = {item.game_id for item in matchups}
            for season in sorted(seasons):
                output |= {key: value for key, value in self._replay(history, season).items() if key in wanted}
            for day, slate in sorted(fixtures.items()):
                open_games = [Game(item.game_id, item.season_end_year, day, item.home_team_id, item.away_team_id,
                                   math.nan, math.nan, item.neutral_site, item.stage) for item in slate]
                for season, group in groupby(sorted(open_games, key=lambda g: g.season_end_year),
                                             key=lambda g: g.season_end_year):
                    group = list(group)
                    ids = {game.game_id for game in group}
                    found = self._replay([game for game in history if game.game_date < day
                                          and game.game_id not in ids] + group, season)
                    output |= {key: value for key, value in found.items() if key in ids}
        except (ValueError, LookupError, TypeError, ArithmeticError) as error:
            raise StrengthError(f"M5b could not be computed: {error}.") from error
        return output

    def predict(self, rows: Sequence[FeatureRow], history: Iterable[Game] | None) -> np.ndarray:
        """Home and away points for each row, missing where M5b has no forecast."""
        if history is None:
            raise StrengthError("M5b needs the finished games, and none were given.")
        found = self.forecasts(history, [row.game for row in rows])
        points = np.full((len(rows), 2), np.nan)
        for index, row in enumerate(rows):
            value = found.get(row.game.game_id)
            if value is not None:
                points[index] = (value.home, value.away)
        return points

    @staticmethod
    def audit(value: StrengthForecast) -> dict[str, float]:
        """The schedule facts of a forecast, stored with it."""
        return {f"{side}.{name}": float(value.facts[i, j]) for i, side in enumerate(("home", "away"))
                for j, name in enumerate(FACT_KEYS)}


# --- The one-time fit ---------------------------------------------------------------------------------------------


def _fit_season(games: list[Game], season: int) -> dict:
    from threadpoolctl import threadpool_limits

    with threadpool_limits(limits=1):
        value = fit(slates(games, schedule_facts(games)), season)
    if not value.audit["converged"]:
        raise ValueError(f"The M5b fit for {season} did not converge")
    return {"parameters": value.parameters, "effects": value.effects,
            **{key: value.audit[key] for key in ("fit_seasons", "fit_games", "log_likelihood", "at_bound")}}


def fit_parameters(games: Sequence[Game], *, workers: int = 1) -> dict:
    """Fit on the finished seasons only. The maintainer runs this once per parameter version, not in operation 12."""
    from concurrent.futures import ProcessPoolExecutor

    closed = [game for game in games if game.season_end_year < FIT_SEASONS[-1]]
    if {game.season_end_year for game in closed} != set(range(FIRST_SEASON, FIT_SEASONS[-1])):
        raise ValueError("The M5b fit needs every season from 2018-19 to 2025-26")
    with ProcessPoolExecutor(min(workers, len(FIT_SEASONS))) as pool:
        fits = list(pool.map(_fit_season, [closed] * len(FIT_SEASONS), FIT_SEASONS))
    body = {"format": FORMAT, "kind": KIND, "facts": list(FACTS), "closed_games": len(closed),
            "closed_games_sha256": closed_games_sha256(closed),
            "fits": {str(season): item for season, item in zip(FIT_SEASONS, fits, strict=True)}}
    return {**body, "sha256": fingerprint(body)}


def main(argv: Sequence[str] | None = None) -> None:
    from .daily_forecast import load_closed_history

    parser = argparse.ArgumentParser(description="Fit the M5b parameters on the finished seasons of a data copy.")
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="A new file; compare it before replacing the old one")
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args(argv)
    outputs = args.output, args.output.with_name(f"{args.output.stem}_games.json")
    for path in outputs:
        if path.exists():
            parser.exit(1, f"{path} already exists\n")
    games = load_closed_history(args.data_dir, offline=True).games
    fingerprints = {"format": FORMAT, "kind": f"{KIND}-games", "games": game_fingerprints(games)}
    for path, body in zip(outputs, (fit_parameters(games, workers=args.workers), fingerprints), strict=True):
        payload = (json.dumps(json.loads(canonical_json(body)), indent=1, sort_keys=True) + "\n").encode()
        path.write_bytes(payload)
        print(f"{path}: SHA-256 {hashlib.sha256(payload).hexdigest()}")


if __name__ == "__main__":
    main()
