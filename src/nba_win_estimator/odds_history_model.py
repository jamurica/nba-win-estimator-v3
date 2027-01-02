"""Our Q1 forecasts for the odds history study, each from earlier NBA dates only, with the result beside it.

B0 is the league's Q1 share times the points of the fixed ensemble, whose parameters end before the first game used here.
The level correction and the grades are those of the program: the posterior of the bias from earlier seasons and the last
30 NBA dates, and the robust price with the errors of earlier games.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np

from .bias_pricing import Error, Posterior, Prior, read_table, robust_price
from .market_history_backtest import RollingBias
from .q1_market import Q1Settings, assign_q1_tier

ENSEMBLE = "v40-ensemble-20250413-462ab9a096eaaffe"
OFFSETS_BEFORE = date(2026, 2, 1)  # The offsets for missing core players are fitted on games before this date.
TARGETS = {"q1_total": "total", "q1_home": "home", "q1_away": "away"}
VARIANTS = ("b0", "b0_offsets")
LEAST_ERRORS = 200  # As the program asks for before it gives a probability.
GRADE_ODDS = 1.85


@dataclass(frozen=True, slots=True)
class Row:
    """One game: our Q1 forecasts by variant and market, and what happened."""

    day: date
    season: int
    home: str
    away: str
    stage: str
    neutral: bool
    points: Mapping[str, Mapping[str, float]]
    final: tuple[int, int]
    q1: tuple[int, int] | None

    @property
    def regular(self) -> bool:
        return self.stage == "regular" and not self.neutral

    def actual(self, market: str) -> float | None:
        """The points that settle a market, overtime included for the full game."""
        if market == "full":
            return float(sum(self.final))
        if self.q1 is None:
            return None
        return float({"q1_total": sum(self.q1), "q1_home": self.q1[0], "q1_away": self.q1[1]}[market])


def load_rows(data_dir: Path) -> list[Row]:
    """Every game since the first out-of-sample date of the ensemble. Reads only."""
    from .model_registry import load_ensemble_version
    from .q1_experiment import prepare, v3_points, v4_out_of_sample_start, v4_points
    from .q1_operational import _buckets, fit_offsets, league_share, team_offsets
    from .v40_model import advanced_ready, eligible

    inputs = prepare(data_dir, development_only=False, download=False)
    ensemble = load_ensemble_version(data_dir, ENSEMBLE)
    shares: dict[tuple[int, date], float] = {}

    def share(game) -> float:
        key = game.season_end_year, game.game_date
        if key not in shares:
            shares[key] = league_share(inputs.history, inputs.labels, game)["league_q1_share"]
        return shares[key]

    before = [row for row in inputs.rows if eligible(row) and row.game.game_id in inputs.labels and row.game.game_date < OFFSETS_BEFORE]
    v3 = v3_points(inputs.frozen, before)
    known = np.isfinite(v3).all(axis=1)
    before = [row for row, keep in zip(before, known, strict=True) if keep]
    labels = np.asarray([(inputs.labels[row.game.game_id].home_q1, inputs.labels[row.game.game_id].away_q1) for row in before], dtype=float)
    offsets = fit_offsets(labels - np.asarray([[share(row.game)] for row in before]) * v3[known], _buckets(before),
                          [row.game.season_end_year for row in before])["values"]
    start = v4_out_of_sample_start(ensemble)
    rows = [row for row in inputs.rows if row.game.game_date >= start and advanced_ready(row)]
    found = []
    for row, full, bucket in zip(rows, v4_points(ensemble, rows, inputs.history), _buckets(rows), strict=True):
        if not np.isfinite(full).all():
            continue
        game, label = row.game, inputs.labels.get(row.game.game_id)
        home, away = (float(value) * share(game) for value in full)
        shift = team_offsets(offsets, *bucket)
        found.append(Row(game.game_date, game.season_end_year, game.home_team_id, game.away_team_id, game.stage, bool(game.neutral_site), {
            "b0": {"q1_total": home + away, "q1_home": home, "q1_away": away},
            "b0_offsets": {"q1_total": home + away + sum(shift), "q1_home": home + shift[0], "q1_away": away + shift[1]}},
            (game.home_score, game.away_score), (label.home_q1, label.away_q1) if label else None))
    return found


def prior(season: int, variant: str, market: str, table: Mapping | None = None) -> Prior:
    """The program's prior of the bias from the seasons before ``season`` only."""
    rows = [row for row in (table or read_table())["families"][f"q1/ensemble/{variant}"][TARGETS[market]]
            if row["season_end_year"] < season]
    return Prior.from_seasons([row["median"] for row in rows], [row["se"] for row in rows])


class Model:
    """Level correction and price of a forecast on a date, from games of earlier dates."""

    def __init__(self, rows: Sequence[Row], table: Mapping | None = None) -> None:
        self.table = table or read_table()
        dates = [row.day for row in rows]  # Every completed game moves the window of 30 dates, as in production.
        counted = [row for row in rows if row.regular and row.q1 is not None]
        self._errors = {(variant, market): [
            (row.day, row.actual(market) - row.points[variant][market]) for row in counted] for variant in VARIANTS for market in TARGETS}
        self._rolling = {key: RollingBias(dates, [Error(day.isoformat(), str(place), value) for place, (day, value) in enumerate(errors)])
                         for key, errors in self._errors.items()}
        self._posteriors: dict[tuple, Posterior] = {}
        self._shapes: dict[tuple, np.ndarray] = {}

    def posterior(self, row: Row, variant: str, market: str) -> Posterior:
        key = variant, market, row.day, row.season
        if key not in self._posteriors:
            self._posteriors[key] = self._rolling[variant, market].posterior(prior(row.season, variant, market, self.table), row.day)
        return self._posteriors[key]

    def forecast(self, row: Row, variant: str, market: str) -> float:
        """Our points with the program's correction of the level."""
        return row.points[variant][market] + self.posterior(row, variant, market).b_hat

    def shape(self, day: date, variant: str, market: str) -> np.ndarray:
        """The errors of earlier dates."""
        key = variant, market, day
        if key not in self._shapes:
            self._shapes[key] = np.asarray([value for when, value in self._errors[variant, market] if when < day])
        return self._shapes[key]

    def grade(self, row: Row, variant: str, market: str, line: float) -> tuple[str, str]:
        """Grade and side of a line at the program's usual odds, as if both flags had been entered."""
        shape = self.shape(row.day, variant, market)
        if len(shape) < LEAST_ERRORS:
            return "", ""
        price = robust_price(shape, row.points[variant][market], line, GRADE_ODDS, GRADE_ODDS, self.posterior(row, variant, market))
        tier, _ = assign_q1_tier(price["ev_robust"], Q1Settings(odds=GRADE_ODDS, require_confirmed=False), late=False, confirmed=True)
        return tier, price["side"]


def price_lines(rows: Sequence[Row], lines: Sequence[tuple[int, str, float]]) -> list[dict[str, dict]]:
    """Forecast, grade and side by variant of lines given as place in ``rows``, market and line. For a process of its own."""
    model = Model(rows)
    return [{"forecast": {variant: model.forecast(rows[place], variant, market) for variant in VARIANTS},
             "grade": {variant: model.grade(rows[place], variant, market, line) for variant in VARIANTS}} for place, market, line in lines]
