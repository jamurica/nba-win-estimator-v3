"""The tables and sentences of the Matchups page. Every number was saved by the pipeline; this module only chooses and
formats. It does not import Streamlit."""

from collections.abc import Iterable, Mapping, Sequence

from ..matchups_data import TARGETS
from ..matchups_lines import VOID, WAITING
from ..player_status import LONG_ABSENCE, OUT, UNCERTAIN

LABELS = {"PTS": "Points", "REB": "Rebounds", "AST": "Assists", "3PM": "Threes made", "STOCKS": "Steals + blocks"}
SHORT = {"PTS": "PTS", "REB": "REB", "AST": "AST", "3PM": "3PM", "STOCKS": "STL + BLK"}
GROUPS = {"G": "Guards", "F": "Forwards", "C": "Centres"}
WHOLE = "Whole team"
TABLE_TARGETS = TARGETS[:4]
MOVED = {
    "minutes": "Minutes: more or fewer than usual lately", "form": "Form: his recent rate per minute",
    "pace": "Pace of this game", "opponent": "Opponent's defence", "absences": "Absent teammates",
    "other": "Other inputs of the model (home, rest, role)",
}
WITHOUT = {
    "out": "He is marked Out on the Inputs page, so there is no forecast. His teammates' forecasts count on that.",
    "minutes": "No forecast: he averaged fewer than 20 minutes in his last ten games. The study covers only players above that.",
    "appearances": "No forecast: he has played fewer than 10 games in the player boxes on this computer.",
    "unknown": "No forecast: the player boxes on this computer do not know him yet.",
}
# The numbers of docs/MATCHUPS_PROTOCOL.md, A3: starters in 2020-21 to 2024-25, real less forecast.
BLOWOUT_TEXT = (
    "In games that ended 20 or more points apart, starters played 3.6 minutes less than forecast, with 1.6 fewer points, 0.6 "
    "fewer rebounds and 0.3 fewer assists. When a blowout was only expected, they lost about 1.3 minutes and 0.3 points. "
    "Correcting for that made no forecast better, so the forecasts below do not change."
)
POSITION_TEXT = (
    "The expected change against a normal game of that team: its own usual pace and an average opponent. What a defence allows "
    "to one position did not improve any forecast, so guards, forwards and centres show the number of the whole team. A "
    "stronger colour is a bigger change, up or down. It is never a hint to bet. For assists the real change in 2025-26 was "
    "about 1.5 times the one shown."
)


def percent(value: float | None, digits: int = 0) -> str:
    """A signed change, for example +4%."""
    if value is None:
        return "–"
    shown = round(100 * value, digits) + 0.0
    return f"{shown:+.{digits}f}%".replace("-", "\u2212") if shown else f"{0:.{digits}f}%"


def signed(value: float) -> str:
    shown = round(value, 1) + 0.0
    return f"{shown:+.1f}".replace("-", "\u2212") if shown else "0.0"


def margin_text(game: Mapping) -> str:
    """Our margin in words, from the side of the favourite."""
    margin = game.get("margin")
    if margin is None:
        return "–"
    if not round(abs(margin), 1):
        return "Even"
    return f"{game['home_team_id'] if margin > 0 else game['away_team_id']} by {abs(margin):.1f}"


def league_text(limits: Sequence[str]) -> str:
    """Why some chances are the same for every game."""
    names = " and by ".join(f"{limit} or more" for limit in limits)
    verb = "chances did" if len(limits) > 1 else "chance did"
    return f"Our {verb} not pass the test for a win by {names}, so the league's share is shown. It is the same for every game."


def position_rows(team: Mapping) -> list[dict]:
    """Guards, forwards, centres and the whole team with the expected change of each statistic.

    Defence by position did not pass its test, so each position has the change of the whole team.
    """
    change = team["positions"]["change"]
    return [{"Position": name, **{SHORT[t]: change[t]["change"] for t in TABLE_TARGETS}}
            for name in (*GROUPS.values(), WHOLE)]


def part_rows(team: Mapping) -> list[dict]:
    """Pace and opponent apart, for the whole team."""
    change = team["positions"]["change"]
    return [{"Part": name, **{SHORT[t]: change[t][key] for t in TABLE_TARGETS}}
            for name, key in (("Pace", "pace"), ("Opponent", "opponent"), ("Together", "change"))]


def allowed_rows(team: Mapping) -> list[dict]:
    """What the opponent allowed per game to each position, with the league in brackets."""
    allowed, league = (team["positions"][key] for key in ("allowed", "league"))
    return [{"Position": name, **{SHORT[t]: f"{allowed[group][t]:.1f} ({league[group][t]:.1f})" for t in TABLE_TARGETS}}
            for group, name in GROUPS.items()]


def player_label(player: Mapping) -> str:
    group = " (long absence)" if player.get("player_group") == LONG_ABSENCE else ""
    return f"{player['athlete_name']}{group} · {player['status']}"


def _range(found: Mapping) -> str:
    return f"{found['low']}–{found['high']}" if "low" in found else "–"


def player_rows(player: Mapping, case: str = "forecast") -> list[dict]:
    """The forecast next to the season average and the last ten games, one row per statistic, minutes last."""
    averages, forecast = player.get("averages") or {}, player.get(case)
    season, last = averages.get("season") or {}, averages.get("last10") or {}
    rows = []
    for target in (*TARGETS, "minutes"):
        row = {"Statistic": LABELS.get(target, "Minutes")}
        if forecast:
            found = forecast["statistics"].get(target)
            row |= {"Forecast": found["mean"] if found else forecast["minutes"],
                    "80% range": _range(found) if found else "–"}
        rows.append(row | {"Season average": season.get(target), "Last 10": last.get(target)})
    return rows


def range_text(player: Mapping) -> str:
    """Which statistics have no range, and what a range is."""
    statistics = player["forecast"]["statistics"]
    without = [LABELS[t].lower() for t in TARGETS if "low" not in statistics[t]]
    text = "A player ends inside the 80% range in about 8 of 10 games, so outside it in 2 of 10." if len(without) < len(
        TARGETS) else ""
    if without:
        text += f" No range for {', '.join(without)}: in 2025-26 it did not hold as often as it should."
    return text.strip()


def moved_rows(player: Mapping, case: str = "forecast") -> list[dict]:
    """What moved each forecast, in units of the statistic: the average, the parts and the forecast."""
    statistics = player[case]["statistics"]
    rows = [{"Step": "Average the forecast starts from", **{SHORT[t]: f"{statistics[t]['average']:.1f}" for t in TARGETS}}]
    rows += [{"Step": label, **{SHORT[t]: signed(statistics[t]["moved"][name]) for t in TARGETS}}
             for name, label in MOVED.items()]
    return [*rows, {"Step": "Forecast", **{SHORT[t]: f"{statistics[t]['mean']:.1f}" for t in TARGETS}}]


def case_names(player: Mapping, team: Mapping) -> tuple[str, str]:
    """The names of the two lineups, in words."""
    names = [row["athlete_name"] for row in team["players"] if row["status"] == UNCERTAIN]
    if player["status"] == UNCERTAIN:
        others = [name for name in names if name != player["athlete_name"]]
        return f"He plays, and so {'does' if len(others) == 1 else 'do'} {', '.join(others)}", \
            f"He plays without {', '.join(others)}"
    every = ", ".join(names)
    return (f"{every} plays", f"{every} does not play") if len(names) == 1 else (f"{every} play", f"None of them plays: {every}")


def lineup_text(team: Mapping) -> str:
    """Which statuses the forecasts of a team rest on."""
    if not team["typed"]:
        return (f"{team['team']}: no statuses were saved, so everybody who played in the team's last game is expected "
                "to play.")
    found = {status: [row["athlete_name"] for row in team["players"] if row["status"] == status
                      and (status, row.get("player_group")) != (OUT, LONG_ABSENCE)] for status in (OUT, UNCERTAIN)}
    parts = [f"{', '.join(names)} {status.lower()}" for status, names in found.items() if names]
    return f"{team['team']}: {'; '.join(parts) if parts else 'everybody listed plays'}."


def changed_statuses(stored: Mapping, saved: Iterable[Mapping]) -> bool:
    """Whether the statuses on the Inputs page are no longer the ones a saved forecast used."""
    from ..matchups_live import statuses_of

    saved = list(saved)
    return bool(saved) != bool(stored["typed"]) or bool(saved) and statuses_of(saved) != [list(p) for p in stored["statuses"]]


def returning(player: Mapping) -> str:
    """The warning before or right after a return from a long absence, or an empty text."""
    if player.get("player_group") != LONG_ABSENCE or player["status"] == OUT:
        return ""
    since = f" He has played again since {player['returned_on']}." if player.get("returned_on") else ""
    return (f"{player['athlete_name']} comes back after {float(player.get('missed_games') or 0):.0f} missed games.{since} "
            "Nobody knows how many minutes he will get, so read this forecast with great care.")


def real_text(value: float | str) -> str:
    return value if value in (WAITING, VOID) else f"{value:.0f}"


def line_rows(lines: Sequence[Mapping]) -> list[dict]:
    return [{"game": f"{row['away_team_id']} @ {row['home_team_id']}", "date": row["game_date"],
             "player": row["athlete_name"], "statistic": LABELS[row["statistic"]], "line": row["line"],
             "over": row["odds_over"], "under": row["odds_under"], "forecast": row["forecast"], "closing": row["closing"],
             "real": real_text(row["real"])} for row in lines]


