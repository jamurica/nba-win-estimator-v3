"""Which NBA dates the pages open on, and which they keep in the archive. This module does not import Streamlit."""

from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta

from ..current_data import LEAGUE_ZONE, utc_datetime
from ..v40_daily_view import WARSAW

ARCHIVE = "Archive"


def _near(moment: datetime) -> dict[str, str]:
    today = moment.astimezone(LEAGUE_ZONE).date()
    return {today.isoformat(): "today", (today + timedelta(days=1)).isoformat(): "tomorrow"}


def _tipoff(row: Mapping) -> datetime | None:
    """The tipoff of an exported game: ``tipoff_utc``, or ``tipoff_pl`` in Poland time where only that is exported."""
    try:
        if row.get("tipoff_utc"):
            return utc_datetime(row["tipoff_utc"])
        return datetime.fromisoformat(row["tipoff_pl"]).replace(tzinfo=WARSAW) if row.get("tipoff_pl") else None
    except ValueError:
        return None


def split_dates(games: Iterable[Mapping], moment: datetime) -> tuple[list[str], list[str]]:
    """The listed NBA dates as ``(current, archive)`` at ``moment``.

    Current are NBA today, NBA tomorrow and every date with a game that has not tipped off. The first one is the
    default: the earliest date with a game that has not tipped off; the others follow in date order. Every other date
    is in the archive, newest first. A row without a tipoff lists its date but does not make it the default.
    """
    rows = [row for row in games if row.get("game_date")]
    listed = {row["game_date"] for row in rows}
    waiting = {row["game_date"] for row in rows if (tipoff := _tipoff(row)) and tipoff > moment}
    current = sorted(waiting | (listed & set(_near(moment))))
    if waiting:
        first = min(waiting)
        current = [first, *(day for day in current if day != first)]
    return current, sorted(listed - set(current), reverse=True)


def date_label(day: str, moment: datetime) -> str:
    """The date, marked when it is NBA today or tomorrow."""
    name = _near(moment).get(day)
    return f"{day} ({name})" if name else day


def newest_first(rows: Iterable[Mapping]) -> list:
    """Rows by NBA date, newest first; rows of one date keep their order."""
    return sorted(rows, key=lambda row: row.get("game_date") or "", reverse=True)
