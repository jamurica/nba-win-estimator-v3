"""The part Players of the page Summary: my player bets, my player lines and the player forecasts. No Streamlit here.

There is no strategy and no grade: player lines have none, and nothing here is counted with the game lines.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from .matchups_rows import LABELS
from .summary import plural


@dataclass(frozen=True, slots=True)
class Statistic:
    """My finished lines of one statistic: how far the forecast and the line were from what the player did."""

    name: str
    lines: int
    forecast: float | None
    line: float
    closing: float | None
    closed: int


def by_statistic(rows: Sequence[Mapping]) -> list[Statistic]:
    """Average errors over the lines whose player played and had a forecast, so all three are on the same games as far as
    they exist; the closing line over those that have one."""
    found = []
    for name in LABELS:
        done = [row for row in rows if row["statistic"] == name and isinstance(row["real"], float) and row["forecast"] is not None]
        if not done:
            continue
        closed = [row for row in done if row["closing"] is not None]
        found.append(Statistic(name, len(done), _mean(abs(row["real"] - row["forecast"]) for row in done),
                               _mean(abs(row["real"] - row["line"]) for row in done),
                               _mean(abs(row["real"] - row["closing"]) for row in closed), len(closed)))
    return found


def _mean(values) -> float | None:
    values = list(values)
    return sum(values) / len(values) if values else None


def statistic_rows(rows: Sequence[Mapping]) -> list[dict]:
    return [{"Statistic": LABELS[one.name], "Lines": str(one.lines), "Forecast was off by": f"{one.forecast:.1f}",
             "Your line was off by": f"{one.line:.1f}",
             "Closing line was off by": "–" if one.closing is None else f"{one.closing:.1f} ({plural(one.closed, 'line')})"} for one in by_statistic(rows)]


def all_forecasts(body: Mapping | None) -> list[dict]:
    """The stored evaluation of every player forecast, also of players without a line."""
    return [{"Statistic": LABELS[row["statistic"]], "Forecast was off by": f"{row['forecast_error']:.2f}",
             "Season average was off by": f"{row['average_error']:.2f}"} for row in body["rows"]] if body else []
