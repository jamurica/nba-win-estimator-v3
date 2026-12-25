"""M5b as a member of the ensemble: frozen parameters, and forecasts from the finished games of earlier dates.

The model is the Kalman filter of ``team_strength`` with its schedule effects (docs/TEAM_STRENGTH_PROTOCOL.md). Its
parameters are fitted once and committed in ``team_strength_m5b.json``; a trained artifact carries a copy with its own
checksum. Nothing is fitted during training or a Daily Update.

A game of season *s* uses parameters fitted on seasons before *s*, as in the study. The production fit, on 2018-19 to
2025-26, therefore serves 2026-27 and every later season. The two older fits are needed only where a training window
or a backtest reaches back into 2024-25 or 2025-26.
"""

import argparse
import hashlib
import json
import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import groupby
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

FORMAT = 1
KIND = "team-strength-m5b"
PARAMETERS_FILE = "team_strength_m5b.json"
PARAMETERS_SHA256 = "cff2e3731658ee10e031404404cdcbe6335792316b227ea195ad69b8929d0fc1"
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
    if args.output.exists():
        parser.exit(1, f"{args.output} already exists\n")
    body = fit_parameters(load_closed_history(args.data_dir, offline=True).games, workers=args.workers)
    payload = (json.dumps(json.loads(canonical_json(body)), indent=1, sort_keys=True) + "\n").encode()
    args.output.write_bytes(payload)
    print(f"{args.output}: SHA-256 {hashlib.sha256(payload).hexdigest()}")


if __name__ == "__main__":
    main()
