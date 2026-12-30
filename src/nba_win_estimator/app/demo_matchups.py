"""The fictional file behind the Matchups page of the Demo: invented players, forecasts, results and player lines.

The entries have exactly the shape the daily step saves. Nothing here is a real player, line or number.
"""

import random
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from pathlib import Path

from .. import matchups_store
from ..matchups_data import TARGETS
from ..matchups_live import (
    CHANCES,
    EVALUATION_KEY,
    MIN_EVALUATED,
    RANGES,
    given,
    statuses_of,
)
from ..matchups_player_model import METHOD
from ..matchups_store import EVALUATION, GAME, LINE, RESULT, Entry
from ..player_props_data import POSITIONS
from ..player_status import LONG_ABSENCE, OUT, UNCERTAIN
from . import demo_players

SEED = 20
BASE = {"PTS": 0.52, "REB": 0.17, "AST": 0.12, "3PM": 0.055, "STOCKS": 0.05}  # Per minute.
SPREAD = {"PTS": 0.33, "REB": 0.42, "AST": 0.5, "3PM": 0.75, "STOCKS": 0.85}  # Of the forecast.
LEAGUE = {"15": 0.31, "20": 0.184}
BOXES_THROUGH = "2026-01-16"


def _positions(draw: random.Random) -> dict:
    pace, change = draw.uniform(-0.025, 0.025), {}
    for target in TARGETS:
        opponent = draw.uniform(-0.05, 0.05)
        change[target] = {"change": round((1 + pace) * (1 + opponent) - 1, 4), "pace": round(pace, 4),
                          "opponent": round(opponent, 4)}
    league = {group: {t: round(BASE[t] * minutes, 2) for t in TARGETS}
              for group, minutes in zip(POSITIONS, (96, 96, 48), strict=True)}
    return {"change": change, "games": 40, "league": league, "allowed": {
        group: {t: round(value * draw.uniform(0.9, 1.1), 2) for t, value in row.items()} for group, row in league.items()}}


def _forecast(averages: Mapping, change: Mapping, draw: random.Random, more: float) -> dict:
    """An invented forecast whose parts add up. ``more`` is what absent teammates add, as a share."""
    minutes, statistics = averages["minutes"] * (1 + more / 2), {}
    for target in TARGETS:
        average = averages[target]
        moved = {"minutes": average * draw.uniform(-0.03, 0.03), "form": average * draw.uniform(-0.05, 0.05),
                 "pace": average * change[target]["pace"], "opponent": average * change[target]["opponent"],
                 "other": average * draw.uniform(-0.03, 0.03), "absences": average * more}
        mean = average + sum(moved.values())
        sd = max(0.6, mean * SPREAD[target])
        statistics[target] = {"mean": round(mean, 3), "sd": round(sd, 3), "average": average,
                              "moved": {name: round(value, 3) for name, value in moved.items()}}
        if target in RANGES:
            statistics[target] |= {"low": max(0, round(mean - 1.25 * sd)), "high": round(mean + 1.3 * sd), "chance": 0.8}
    return {"minutes": round(minutes, 2), "statistics": statistics}


def _team(team: str, listed: Iterable[Mapping], typed: bool, draw: random.Random) -> dict:
    listed, positions, players = list(listed), _positions(draw), []
    out = 0.05 * sum(row["status"] == OUT and row["player_group"] != LONG_ABSENCE for row in listed)
    uncertain = [row for row in listed if row["status"] == UNCERTAIN]
    for place, row in enumerate(listed, start=1):
        minutes = 35 - 2.2 * place if place < 9 else 31
        season = {"games": 38 if place < 9 else 14, "minutes": round(minutes, 2),
                  **{t: round(BASE[t] * minutes * draw.uniform(0.75, 1.25), 2) for t in TARGETS}}
        last = {"games": 10, "minutes": round(minutes * draw.uniform(0.95, 1.05), 2),
                **{t: round(season[t] * draw.uniform(0.85, 1.15), 2) for t in TARGETS}}
        player = {key: row[key] for key in ("athlete_id", "athlete_name", "player_group", "missed_games", "returned_on",
                                            "status") if row.get(key) is not None}
        player["averages"] = {"position": POSITIONS[place % 3], "season": season, "last10": last, "appearances": 82,
                              "last_game": BOXES_THROUGH}
        why = "out" if row["status"] == OUT else "minutes" if last["minutes"] < 20 else ""
        if why:
            player["without"] = why
        else:
            state = draw.getstate()
            player["forecast"] = _forecast(season, positions["change"], draw, out)
            if [other for other in uncertain if other is not row]:
                draw.setstate(state)  # The same player, with one teammate less.
                player["other_case"] = _forecast(season, positions["change"], draw, out + 0.05)
        players.append(player)
    return {"team": team, "positions": positions, "typed": typed, "statuses": statuses_of(listed),
            "given": [list(pair) for pair in given(listed)] if typed else [], "players": players}


def _game(row: Mapping, tipoff: str, draw: random.Random) -> dict:
    margin = round(float(row["ensemble_margin"]), 3)
    chance = {"15": 0.24 + 0.012 * abs(margin), "20": 0.13 + 0.01 * abs(margin)}
    teams, typed = {}, row["fixture_id"] in demo_players.TYPED
    for side in ("home", "away"):
        team = row[f"{side}_team_id"]
        listed = demo_players.typed(row["fixture_id"], side, team) if typed else [
            {**player, "status": "Available"} for player in demo_players.players(team)[:8]]
        teams[side] = _team(team, listed, typed, draw)
    return {**{name: row[name] for name in matchups_store.IDENTITY}, "tipoff_utc": tipoff, "margin": margin,
            "ensemble": row.get("ensemble_version"), "method": METHOD, "boxes_through": BOXES_THROUGH,
            "chances": {limit: {"chance": round(chance[limit] if int(limit) in CHANCES else share, 3), "league": share,
                                "ours": int(limit) in CHANCES} for limit, share in LEAGUE.items()}, "teams": teams}


def _result(body: Mapping, draw: random.Random) -> dict:
    """What the invented players did. The seventh of each team did not play."""
    played = {}
    for team in body["teams"].values():
        for place, player in enumerate(team["players"], start=1):
            if place != 7:
                season = player["averages"]["season"]
                played[player["athlete_id"]] = [round(season["minutes"] * draw.uniform(0.8, 1.15)), *(
                    float(max(0, round(draw.gauss(season[t], season[t] * SPREAD[t])))) for t in TARGETS)]
    return {"game_date": body["game_date"], "players": played}


def _line(body: Mapping, side: str, place: int, statistic: str, line: float, closing: float | None) -> tuple[str, dict]:
    player = body["teams"][side]["players"][place - 1]
    return "|".join((matchups_store.game_key(body), player["athlete_id"], statistic)), {
        **{name: body[name] for name in (*matchups_store.IDENTITY, "tipoff_utc")}, "athlete_id": player["athlete_id"],
        "athlete_name": player["athlete_name"], "statistic": statistic, "line": line, "odds_over": 1.87,
        "odds_under": 1.87, "closing": closing, "withdrawn": False}


def write(data_dir: Path, games: Iterable[Mapping], tipoffs: Mapping[str, str], as_of: datetime) -> None:
    """The Demo's own file. ``games`` are the rows of the daily export."""
    draw, found = random.Random(SEED), []
    bodies = {row["fixture_id"]: _game(row, tipoffs[row["fixture_id"]], draw) for row in games}

    def add(kind: str, key: str, body: Mapping, moment: datetime, revision: int = 1) -> None:
        found.append((moment, kind, key, revision, body))

    for body in bodies.values():
        tipoff = datetime.fromisoformat(body["tipoff_utc"])
        saved = min(tipoff - timedelta(hours=7), as_of - timedelta(minutes=5))
        add(GAME, matchups_store.game_key(body), body, saved)
        if tipoff < as_of:
            add(RESULT, matchups_store.game_key(body), _result(body, draw), tipoff + timedelta(hours=12))
    for fixture, side, place, statistic, line, closing in (
            ("SYNTH-01", "home", 1, "PTS", 18.5, 19.5), ("SYNTH-01", "away", 7, "REB", 3.5, 3.5),
            ("SYNTH-02", "away", 2, "AST", 3.5, 3.0), ("SYNTH-03", "away", 1, "PTS", 17.5, None),
            ("SYNTH-04", "home", 1, "REB", 5.5, None)):
        body = bodies[fixture]
        key, entry = _line(body, side, place, statistic, line, None)
        tipoff = datetime.fromisoformat(body["tipoff_utc"])
        add(LINE, key, entry, min(tipoff - timedelta(hours=5), as_of - timedelta(minutes=2)))
        if closing is not None:
            add(LINE, key, {**entry, "closing": closing}, tipoff + timedelta(hours=11), 2)
    rows = [{"statistic": target, "forecast_error": error, "average_error": average, "mean_miss": miss}
            for target, error, average, miss in (("PTS", 5.21, 5.33, -0.12), ("REB", 2.04, 2.07, 0.05),
                                                 ("AST", 1.55, 1.58, 0.02), ("3PM", 1.02, 1.03, -0.01),
                                                 ("STOCKS", 1.0, 1.01, 0.03))]
    add(EVALUATION, EVALUATION_KEY, {"method": METHOD, "player_games": 212, "dates": 9, "last_date": BOXES_THROUGH,
                                     "enough": MIN_EVALUATED <= 212, "rows": rows}, as_of - timedelta(minutes=5))
    found.sort(key=lambda item: item[0])
    matchups_store.create(matchups_store.store_path(data_dir), [
        Entry(number, kind, key, revision, moment, body)
        for number, (moment, kind, key, revision, body) in enumerate(found, start=1)])
