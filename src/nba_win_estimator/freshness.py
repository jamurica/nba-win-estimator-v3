"""Check that the team box scores behind a forecast reach the latest completed NBA date.

The box-score release can lag the verified final scores. A forecast built then misses the newest games in its pace and
efficiency features. The expected date is the latest NBA date before the slate with a completed game in the score
history. The snapshot is fresh when every completed game on that date has a verified team-box match. A stale forecast
is still issued and journaled, but no line is priced with it, and evaluations report it separately.
"""

from bisect import bisect_left
from collections.abc import Container, Iterable, Mapping
from datetime import date
from typing import TYPE_CHECKING

from .current_data import utc_datetime

if TYPE_CHECKING:
    from .data import Game
    from .forecast_ledger import LedgerSnapshot

STALE = "Stale team box scores"
FRESH_DATA, STALE_DATA = "Fresh", "Stale"
FIELDS = ("team_box_fresh", "team_box_expected_date", "team_box_missing_games")
# Only these forecasts read team box scores. The Champion, its benchmark and the Q1 fallback use final scores.
ENSEMBLE_VARIANTS = frozenset({"M1", "M2", "M3", "M4", "ensemble"})
Q1_FALLBACK = "fallback_v3"


def assess(history: Iterable["Game"], matched: Container[str], day: date) -> dict:
    """The freshness fields stored with each forecast of the slate on ``day``."""
    earlier = [game for game in history if game.game_date < day]
    if not earlier:
        return {}
    expected = max(game.game_date for game in earlier)
    missing = sorted(game.game_id for game in earlier if game.game_date == expected and game.game_id not in matched)
    return {"team_box_fresh": not missing, "team_box_expected_date": expected.isoformat(),
            "team_box_missing_games": missing}


def carried(row: Mapping) -> dict:
    """The freshness fields of a stored forecast, for a forecast derived from it."""
    return {name: row[name] for name in FIELDS if name in row}


def warning(fields: Mapping, through: str) -> str:
    """The Daily Update warning of a stale snapshot, or an empty text."""
    if fields.get("team_box_fresh", True):
        return ""
    games = len(fields["team_box_missing_games"])
    return (f"{STALE}: {games} {'game' if games == 1 else 'games'} of {fields['team_box_expected_date']} missing, "
            f"box scores reach {through or 'no date'}. Lines are not priced until a later Daily Update has them")


class FreshnessIndex:
    """Tell stale forecasts apart, including those issued before the freshness fields existed.

    An older forecast is stale when its stored box-score date is before the latest NBA date with a result that
    precedes its slate. An older Q1 forecast takes the answer of the ensemble forecast it was issued with.
    """

    def __init__(self, snapshot: "LedgerSnapshot") -> None:
        self._dates = sorted({row["game_date"] for row in snapshot.results})
        self._by_id: dict[str, dict] = {}
        self._by_fixture: dict[str, list[dict]] = {}
        for row in snapshot.forecasts:
            if row.get("variant") == "ensemble":
                self._by_id[row["forecast_id"]] = row
                self._by_fixture.setdefault(row["fixture_id"], []).append(row)

    def is_stale(self, row: Mapping | None) -> bool:
        if row is None:
            return False
        variant = row.get("variant")
        if variant in ENSEMBLE_VARIANTS:
            return self._ensemble(row)
        if variant == "ridge":
            return not row["team_box_fresh"] if "team_box_fresh" in row else self._ensemble(self._issued_with(row))
        if variant in ("b0", "b0_offsets") and row.get("source") != Q1_FALLBACK:
            return not row["team_box_fresh"] if "team_box_fresh" in row else self._ensemble(
                self._by_id.get(row.get("base_forecast_id") or ""))
        return False

    def is_stale_id(self, forecast_id: str | None) -> bool:
        """The answer for a stored ensemble forecast by its ID."""
        return self._ensemble(self._by_id.get(forecast_id or ""))

    def _ensemble(self, row: Mapping | None) -> bool:
        if row is None:
            return False
        if "team_box_fresh" in row:
            return not row["team_box_fresh"]
        earlier = bisect_left(self._dates, row["game_date"])
        return bool(earlier) and (row.get("advanced_through_nba_date") or "") < self._dates[earlier - 1]

    def _issued_with(self, row: Mapping) -> dict | None:
        stamp = utc_datetime(row["generated_at_utc"])
        rows = [item for item in self._by_fixture.get(row["fixture_id"], ())
                if utc_datetime(item["generated_at_utc"]) <= stamp]
        return max(rows, key=lambda item: utc_datetime(item["generated_at_utc"]), default=None)
