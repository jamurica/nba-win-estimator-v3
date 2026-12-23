"""Price a total line by shrinking the ensemble total almost all the way to the line (T2, Stage 10).

The Stage 10 recalibration study (docs/RECALIBRATION_PROTOCOL.md, question A2) found that the best weight on the
ensemble total is about zero: the model total adds nothing measurable to the market line. T2 therefore moves the
forecast only w of the way from the line towards the ensemble total, F' = L + w (F - L), and takes P(over) from the
shape of the calibration-block total residuals, centred on their median. With w = 0.03 the probabilities stay close to
one half. They are shown as the honest price of a line; they carry no side, tier or expected value.

This is display only. The stored price of every line, its method (robust bias v1), side and tier are unchanged and
remain the fixed method behind the closing-line-value test. The weight and its provenance live in total_shrink.json.
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from functools import cache
from pathlib import Path

import numpy as np

from .bias_pricing import minimum_odds
from .v40_model import empirical_line_probabilities

SETTING_FILE = Path(__file__).with_name("total_shrink.json")
REFIT_DUE = "Refit due: w was fitted for {season}. It is still used until the yearly refit."


@dataclass(frozen=True, slots=True)
class ShrinkSetting:
    """The committed weight, the season it was fitted for and where it came from."""

    w: float
    season_end_year: int
    label: str
    method: str

    def season_label(self) -> str:
        return f"{self.season_end_year - 1}-{str(self.season_end_year)[-2:]}"

    def refit_note(self, season_end_year: int | None) -> str:
        """'Refit due' once a line belongs to a later season than the one w was fitted for; never refits."""
        if season_end_year is None or season_end_year <= self.season_end_year:
            return ""
        return REFIT_DUE.format(season=self.season_label())


def read_setting(path: Path = SETTING_FILE) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


@cache
def setting() -> ShrinkSetting:
    body = read_setting()
    w = float(body["w"])
    if not 0.0 <= w <= 1.0:
        raise ValueError("The T2 weight must be between 0 and 1")
    return ShrinkSetting(w, int(body["season_end_year"]), str(body["label"]), str(body["method"]))


def season_of(game_date: str | date) -> int:
    """The NBA season (by end year) of a game date: a season starts in the autumn."""
    day = date.fromisoformat(game_date) if isinstance(game_date, str) else game_date
    return day.year + 1 if day.month >= 8 else day.year


def shrunk_total(forecast: float, main_line: float, w: float) -> float:
    return main_line + w * (forecast - main_line)


def shrink_probabilities(residuals: Sequence[float], forecast: float, line: float, w: float,
                         main_line: float | None = None) -> tuple[float, float, float]:
    """P(over), P(under) and P(push) of ``line`` under T2.

    ``main_line`` is the bookmaker's main line the forecast is shrunk towards; it defaults to ``line``. Alternative
    lines of a ladder keep the main line's centre, so T2 assumes the entered line is the main line.
    """
    shape = np.asarray(residuals, dtype=float)
    shape = shape - np.median(shape)
    centre = shrunk_total(forecast, line if main_line is None else main_line, w)
    return empirical_line_probabilities(shape, centre, line)


def shrink_price(residuals: Sequence[float], forecast: float, line: float, w: float,
                 main_line: float | None = None) -> dict:
    """The T2 price of one line: probabilities, fair odds without margin (a push returns the stake) and fair line."""
    p_over, p_under, p_push = shrink_probabilities(residuals, forecast, line, w, main_line)
    return {"p_over": p_over, "p_under": p_under, "p_push": p_push,
            "fair_odds_over": minimum_odds(p_over, p_push), "fair_odds_under": minimum_odds(p_under, p_push),
            "fair_line": shrunk_total(forecast, line if main_line is None else main_line, w), "w": w}
