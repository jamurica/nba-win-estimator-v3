"""The tables and sentences of the team trends on the page Teams. No Streamlit here.

Plain counts only: no colour, no grade, no expected value, and nothing here is read by a forecast, a price or a strategy.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence

from .. import team_trends
from ..team_trends import AWAY, FULL, HOME, MARKETS, Lined, Miss, Played, Record
from .summary import Book, _final_scores

PLACES = {team_trends.ALL: "All games", HOME: "At home", AWAY: "Away"}
WARNING = (
    "Information, not a tip. In 22,808 games since 2007-08 a team with at least 7 overs in its last 10 went over in 49.8% of its next "
    "games. Betting that such a streak goes on won 49.8% of 12,875 bets, and odds of 1.85 need 54.1%. For first quarters there are no "
    "old lines, so there it is not known."
)
LUCK = "7 or more of 10 on one side happens to about a third of teams at any time, by luck alone."
FORECAST_NOTE = (
    "Real points less the ensemble's last forecast before tipoff. Above 0 the model was too low, below 0 too high. After 10 or 20 games "
    "a few points either way are normal for a single team."
)
PERCENT, TENTHS = "%.0f%%", "%.1f%%"


def percents(rows: Iterable[Mapping], *columns: str) -> list[dict]:
    """The rows with these shares as numbers of percent, so a table shows and sorts them."""
    return [{**row, **{name: None if row[name] is None else 100 * row[name] for name in columns}} for row in rows]


def lines_of(book: Book, closings: Iterable[Mapping], rows: Callable[[str], Iterable[Mapping]], start: str) -> list[Lined]:
    """My settled lines of the season, and a fetched closing line where I have none."""
    mine = [Lined(row.game_date, row.fixture_id, row.home, row.away, row.market, row.line, row.points) for row in book.lines
            if row.settled and row.points is not None]
    found = team_trends.with_reference(mine, closings, _final_scores(rows("results_queue"), rows("q1_results")))
    return [row for row in found if row.game_date >= start]


def _source(found: Record) -> str:
    if not found.reference:
        return "yours"
    return f"{found.mine} yours, {found.reference} closing" if found.mine else "closing"


def _signed(value: float | None) -> float | None:
    return None if value is None else round(value, 1) + 0.0


def all_teams(lines: Sequence[Lined], market: str, teams: Iterable[str]) -> list[dict]:
    """One row per team with a line, for the season and for its last ten lines. Shares only from ten games on."""
    output = []
    for team in teams:
        own = team_trends.of_team(lines, team, market)
        season, last = team_trends.record(own), team_trends.record(own[-team_trends.RECENT:])
        if not season.games:
            continue
        output.append({
            "team": team, "games": season.games, "lines": _source(season), "over": season.over, "under": season.under, "push": season.push,
            "share": season.over_share, "distance": _signed(season.distance) if season.enough else None, "last_over": last.over, "last_under": last.under,
            "last_push": last.push, "last_distance": _signed(last.distance) if last.enough else None, "luck": last.luck})
    return output


def one_team(lines: Sequence[Lined], team: str) -> list[dict]:
    output = []
    for market, name in MARKETS.items():
        own = team_trends.of_team(lines, team, market)
        for title, rows in (("season", own), ("last 10", own[-team_trends.RECENT:])):
            found = team_trends.record(rows)
            output.append({
                "Line": f"**{name}**, {title}", "Games": str(found.games), "Lines": _source(found) if found.games else "–",
                "Over": str(found.over), "Under": str(found.under), "Push": str(found.push),
                "Over share": "–" if found.over_share is None else f"{found.over_share:.0%}",
                "Average distance": signed(found.distance) if found.enough else "–",
                "This or more by luck": "–" if found.luck is None else f"{found.luck:.0%} of teams"})
    return output


def signed(value: float) -> str:
    shown = round(value, 1) + 0.0
    return f"{shown:+.1f}".replace("-", "\u2212") if shown else "0.0"


def recent(lines: Sequence[Lined], team: str, market: str) -> list[dict]:
    """The last ten lines of one team, newest first."""
    return [{"date": row.game_date, "game": f"{row.away} @ {row.home}", "line": row.line, "points": row.points, "distance": row.distance,
             "result": "Push" if not row.distance else "Over" if row.distance > 0 else "Under",
             "source": "yours" if row.source == team_trends.MINE else "closing line, reference bookmaker"}
            for row in reversed(team_trends.of_team(lines, team, market)[-team_trends.RECENT:])]


def points_rows(games: Sequence[Played], teams: Iterable[str], place: str) -> list[dict]:
    """Points per game without any line, the league first."""
    output = []
    for name, team in [("League", None), *((team, team) for team in teams)]:
        found = team_trends.averages(games, team, place)
        if found is None:
            continue
        # A game counts once for each side in the league's averages, but it is one game.
        count = found.games // 2 if team is None and place == team_trends.ALL else found.games
        output.append({"team": name, "games": count, "scored": round(found.scored, 1), "allowed": round(found.allowed, 1),
                       "total": round(found.total, 1), "q1_games": found.q1_games, "q1": _signed(found.q1), "q1_total": _signed(found.q1_total),
                       "q1_share": found.q1_share})
    return output


def miss_rows(found: Mapping[str, Miss]) -> list[dict]:
    """How far our forecast was off in the games of each team; below ten games only their number."""
    return [{"team": team, "games": row.games, "total": round(row.total, 1) if row.enough else None, "own": round(row.own, 1) if row.enough else None,
             "allowed": round(row.allowed, 1) if row.enough else None} for team, row in sorted(found.items())]


__all__ = ["FULL", "LUCK", "MARKETS", "PLACES", "WARNING"]
