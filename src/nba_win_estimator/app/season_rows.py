"""What the page Season in View shows, from the entries of ``season_store``. No Streamlit here."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from itertools import pairwise

from ..season_live import why_not
from ..season_rules import CONFERENCES, DIVISIONS, GAMES
from ..season_store import day_key
from ..season_view import CHANCES, evaluation

SMALLEST_SWING = 0.01  # Below one point of a percent a difference can be the noise of the simulation.
NAMES = {"playoffs": "Playoffs", "top6": "Top 6", "play_in": "Play-in", "conference": "Conference title", "title": "Title"}
MEASURES = {"wins": "Expected wins", **NAMES}
SIDES = {side: " ".join(DIVISIONS[name] for name in parts).split() for side, parts in CONFERENCES.items()}
STRENGTHS = {"elo": "Elo", "m5b": "the dynamic strength of Stage 11", "baseline": "the share of games won, shrunk toward 50%",
             "market_mean": "the mean of two: the share of games won, shrunk toward 50%, and the strength that Pinnacle's closing "
                            "handicaps of the last 30 days imply"}
MOVES = dict.fromkeys(("elo", "m5b"), " It also moves on from week to week.")
WHY_SIMPLE = (" Two real models of strength, Elo and M5b, were tested against it and neither was better at the final number of wins: in "
              "2022-23 to 2024-25 it missed by 3.7 wins on average, Elo and M5b by 3.8.")
WHY_MARKET = (" In 2022-23 to 2024-25 it missed the final wins by 3.5 on average and the share of games won alone by 3.7; in 2025-26 by 4.0 and "
              "4.1. That is a small gain, and the direction was known before the test, so it is no proof.")
STARS = ("**A handicap is about one evening.** When a star is out, it says something about that game and not about the team. A few such "
         "games can make a team look weaker or stronger than it is for up to 30 days.")


def percent(value: float) -> str:
    """Whole percent. A simulation cannot say never or always."""
    return "below 1%" if value < 0.01 else "over 99%" if value > 0.99 else f"{100 * value:.0f}%"


def record_text(row: Mapping) -> str:
    return f"{row['won']}–{row['lost']}"


def expected_text(row: Mapping) -> str:
    """The expected final record of the games that are known."""
    wins = round(row["wins"])
    return f"{wins}–{row['games'] - wins}"


def place_text(row: Mapping) -> str:
    low, high = row["place_low"], row["place_high"]
    return str(low) if low == high else f"{low} to {high}"


def table(body: Mapping, side: str) -> list[dict]:
    """The conference in the order of the expected wins, best first."""
    rows = sorted(((team, body["teams"][team]) for team in SIDES[side]), key=lambda item: (-item[1]["wins"], item[0]))
    return [{"Team": f"**{team}**", "Now": f"{record_text(row)}, place {row['place_now']}", "Expected": expected_text(row),
             "80% range of wins": f"{row['low']} to {row['high']}", "Place, 80% range": place_text(row),
             **{NAMES[name]: percent(row[name]) for name in ("top6", "play_in", "playoffs", "conference", "title")}}
            for team, row in rows]


def shown(days: Iterable[Mapping], strengths: Mapping[str, Mapping]) -> list[dict]:
    """The saved days as the page shows them: with the strength of the market in them where the handicaps were enough."""
    return [found if (found := strengths.get(day_key(body["season"], body["day"]))) and found["used"] else body for body in days]


def strength_text(body: Mapping, strength: Mapping | None) -> str:
    """Which strength a saved day used, and why it was not the one with the market."""
    if body["method"] == "market_mean":
        return (f"**Strength of this day:** the mean of the share of games won and of the market, from {body['handicaps']} handicaps of "
                "Pinnacle in the last 30 days.")
    if strength is None:
        return "**Strength of this day:** the share of games won alone. The day was saved before the market strength existed (v5.11.0)."
    return f"**Strength of this day:** the share of games won alone. {why_not(strength)}"


def changed(days: Sequence[Mapping]) -> list[str]:
    """The dates from which the strength is another one than on the saved date before."""
    return [now["day"] for before, now in pairwise(days) if before["method"] != now["method"]]


def series(days: Iterable[Mapping], teams: Sequence[str], measure: str) -> list[dict]:
    """The saved values of the chosen teams, one row per date and team. A date without a save has no row."""
    return [{"Date": body["day"], "Team": team, "Value": body["teams"][team][measure]}
            for body in days for team in teams]


@dataclass(frozen=True, slots=True)
class Swing:
    game: str
    measure: str
    home: str
    if_home: float
    if_away: float

    @property
    def size(self) -> float:
        return abs(self.if_home - self.if_away)


def swings(body: Mapping, team: str) -> tuple[str, list[Swing]]:
    """The measure that tonight can move for a team, and its games of tonight with the largest difference first.

    It is the chance of the playoffs, or of the top 6 when tonight moves that one more.
    """
    found = {}
    for name, place in (("playoffs", 0), ("top6", 2)):
        rows = [Swing(f"{game['away']} @ {game['home']}", name, game["home"], *game["teams"][team][place:place + 2])
                for game in body["tonight"]]
        found[name] = sorted((row for row in rows if row.size >= SMALLEST_SWING - 1e-9), key=lambda row: (-row.size, row.game))
    best = max(found, key=lambda name: found[name][0].size if found[name] else 0.0)
    return best, found[best]


def problems(body: Mapping) -> list[str]:
    """What the local schedule does not say, in plain sentences. Nothing is invented for it."""
    lines = []
    if missing := body["missing"]:
        named = ", ".join(f"{team} {count}" for team, count in sorted(missing.items()))
        lines.append(f"The local schedule does not have all {GAMES} games of every team, so the records below are of fewer games. "
                     f"Missing: {named}. No game is invented; the next schedule download can add them.")
    if overdue := body["overdue"]:
        named = ", ".join(f"{game['away']} @ {game['home']} of {_day(game['planned'])}" for game in overdue)
        lines.append(f"Planned for an earlier date and still without a result or a new date here: {named}. They count as games "
                     "to play.")
    if body["tonight_games"] > len(body["tonight"]):
        lines.append(f"Only {len(body['tonight'])} of tonight's {body['tonight_games']} games were worked out in the time Daily "
                     "Update has for it.")
    return lines


def _day(text: str) -> str:
    day = date.fromisoformat(text)
    return f"{day.day} {day:%b}"


def evaluated(days: Iterable[Mapping], outcome: Mapping | None) -> dict | None:
    """The saved chances against the real season, ready for a table; None before the regular season is complete."""
    found = evaluation(days, outcome)
    if found is None:
        return None
    return {**found, "rows": [{
        "Chance": NAMES[name], "Average squared error (Brier)": f"{value['brier']:.3f}",
        "The same chance for all 30 teams": f"{value['same']:.3f}",
    } for name in CHANCES if (value := found["chances"].get(name))]}
