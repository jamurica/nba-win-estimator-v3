"""The market strength of today for Season in View, from the handicaps of Pinnacle that the program already stored.

docs/SEASON_PROTOCOL.md, "Stage 24B", chose the mean of two strengths: the shrunk share of wins and that of the closing
handicaps of the last 30 days. Nothing is fetched here. A game counts with the closing handicap of Pinnacle, else with the
main one of the last fetch before tipoff. A handicap that I typed has no known bookmaker and is not used.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from pathlib import Path

from . import market_store, pregame, pregame_store
from .data import Game
from .market_values import HANDICAP
from .odds_source import REFERENCE, SOURCE
from .season_market import (
    LEAST_GAMES,
    WINDOW_DAYS,
    Handicap,
    counts,
    ratings,
    strength,
    window,
)
from .season_simulation import Strengths
from .team_strength import TEAMS

ERROR, WEEKLY = 2.0, 1.0  # Points: the error of a strength and its weekly move, chosen on the tuning seasons.
SIGMA = 12.43  # Spread of real margins around their handicaps in all seasons before 2026-27, by the rule of the study.


def stored_handicaps(data_dir: Path, games: Iterable[Game]) -> list[Handicap]:
    """The handicap of Pinnacle of each played game that has one, as the home margin it implies. Raises ``MarketError``."""
    path = market_store.store_path(data_dir)
    theirs: dict[tuple[str, str, str], float] = {}
    for offer in sorted((one for one in pregame.offers(pregame_store.read(path)) if one.bookmaker == REFERENCE),
                        key=lambda one: one.at):
        for name in offer.games:
            quote = offer.main(name, HANDICAP)  # The last fetch that shows one wins. No fetch is stored after tipoff.
            if quote is not None and quote.line is not None:
                theirs[_teams(name)] = -quote.line
    for entry in market_store.latest(market_store.read(path), market_store.CLOSE).values():
        body = entry.body
        if body["market"] == HANDICAP and body.get("source") == SOURCE and body.get("bookmaker") == REFERENCE \
                and not body.get("withdrawn") and body["line"] is not None:
            theirs[_teams(entry.key)] = -body["line"]
    return [Handicap(game.game_date, game.home_team_id, game.away_team_id, theirs[key], game.neutral_site) for game in games
            if (key := (game.game_date.isoformat(), game.away_team_id, game.home_team_id)) in theirs]


def _teams(name: str) -> tuple[str, str, str]:
    """NBA date, visitor and home team of a key. The number of a game can differ between the sources."""
    return tuple(name.split("|")[1:4])  # type: ignore[return-value]


def market_strength(handicaps: Sequence[Handicap], day: date) -> Strengths | None:
    """None while a team has too few handicaps in the last 30 days."""
    found = ratings(handicaps, day)
    return None if found is None else strength(found, ERROR, WEEKLY, SIGMA)


def coverage(handicaps: Iterable[Handicap], day: date) -> dict:
    """How many handicaps the last 30 days hold, and the teams with too few of them."""
    chosen = window(handicaps, day)
    found = dict(zip(TEAMS, counts(chosen).tolist(), strict=True))
    return {"handicaps": len(chosen), "few": {team: count for team, count in found.items() if count < LEAST_GAMES}}


def why_not(body: Mapping) -> str:
    """Why a saved day used the present strength only, in plain words."""
    if problem := body.get("problem"):
        return f"The stored handicaps could not be used: {problem}"
    few = body["few"]
    return (f"It needs at least {LEAST_GAMES} handicaps of Pinnacle for every team in the last {WINDOW_DAYS} days. "
            f"{len(few)} of {len(TEAMS)} teams had fewer"
            + (f", and {body['handicaps']} games had one at all" if body["handicaps"] else ", because none was stored") + ".")
