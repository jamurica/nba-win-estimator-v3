"""A made-up injury report for the Demo, built from its fictional players."""

from collections.abc import Mapping, Sequence
from datetime import date, datetime

from nba_win_estimator.injury_report import SUBMITTED, WAITING, Game, Report, Row, Team

SAYS = {1: ("Questionable", "Injury/Illness - Right Ankle; Sprain"), 3: ("Out", "Injury/Illness - Lower Back; Soreness"),
        5: ("Out", "Personal Reasons"), 7: ("Probable", "Injury/Illness - Left Knee; Soreness")}


def _name(player: Mapping) -> str:
    first, _, last = player["athlete_name"].rpartition(" ")
    return f"{last}, {first}"


def report(day: str, games: Sequence[Mapping], people: Sequence, now: datetime) -> Report:
    """Two rows or three for each team, a player nobody lists, and the home teams of the first and the last game that have not submitted yet."""
    found = []
    for place, game in enumerate(games):
        teams = {}
        for side in ("away", "home"):
            team = game[f"{side}_team_id"]
            if place in (0, len(games) - 1) and side == "home" and len(games) > 1:
                teams[team] = Team(team, WAITING)
                continue
            members = [one.player for one in people if (one.fixture_id, one.side) == (game["fixture_id"], side)]
            rows = [Row(_name(members[number]), *SAYS[number]) for number in SAYS if number < len(members) and (number + place) % 4 != 3]
            teams[team] = Team(team, SUBMITTED, (*rows, Row(f"Sampleton, {team}", "Out", "G League - Two-Way")))
        found.append(Game(date.fromisoformat(day), game["away_team_id"], game["home_team_id"], teams))
    return Report(now.replace(second=0, microsecond=0), 1, tuple(found))
