"""My player lines on the Matchups page: typed before tipoff, closed after it, and shown next to the forecast.

There is no grade, no expected value, no chance and no side here. The lines are kept append-only, a correction is a new
revision, so that they can be read once there are enough of them (docs/MATCHUPS_PROTOCOL.md, "Reading my player lines").
"""

from collections.abc import Iterable, Mapping
from datetime import datetime
from pathlib import Path

from . import closing_lines, matchups_store
from .current_data import utc_datetime
from .matchups_data import TARGETS
from .matchups_store import GAME, LINE, RESULT, Change, Entry

HIGHEST_LINE = 100.0
HIGHEST_ODDS = 100.0
FIRST_READING = 100  # Pairs before the closing lines are read for the first time.
WAITING, VOID, MOVED = "Waiting", "Void, did not play", "Game moved"


class LineError(ValueError):
    """The typed values cannot be saved; the text says why."""


def line_key(game: Mapping, athlete_id: str, statistic: str) -> str:
    return f"{matchups_store.game_key(game)}|{athlete_id}|{statistic}"


def _line(value: float | None, name: str) -> float:
    if value is None:
        raise LineError(f"Enter the {name}")
    if not 0 < value <= HIGHEST_LINE or (2 * value) % 1:
        raise LineError(f"The {name} must be a whole or half number above 0")
    return float(value)


def _odds(value: float | None, name: str) -> float | None:
    if value is None:
        return None
    if not 1 < value <= HIGHEST_ODDS:
        raise LineError(f"The {name} odds must be decimal odds above 1")
    return float(value)


def _held(data_dir: Path, key: str) -> Entry | None:
    return matchups_store.latest(matchups_store.read(matchups_store.store_path(data_dir), LINE, [key])).get(key)


def _save(data_dir: Path, key: str, body: Mapping, held: Entry | None, now: datetime) -> None:
    matchups_store.save(matchups_store.store_path(data_dir),
                        [Change(LINE, key, body, held.revision if held else 0)], now=now)


def _tipoff(data_dir: Path, body: Mapping) -> datetime:
    """The tipoff of a line's game as it was last saved: it can move after the line was typed."""
    key = matchups_store.game_key(body)
    game = matchups_store.read_latest(matchups_store.store_path(data_dir), GAME, [key]).get(key)
    return utc_datetime((game.body if game else body)["tipoff_utc"])


def _open(game: Mapping, now: datetime) -> None:
    if now >= utc_datetime(game["tipoff_utc"]):
        raise LineError("The game has started: its lines can no longer be entered or changed")


def enter(data_dir: Path, game: Mapping, player: Mapping, statistic: str, line: float | None, over: float | None,
          under: float | None, *, now: datetime) -> None:
    """Save a line of a game that has not started, or a correction of it."""
    _open(game, now)
    if statistic not in TARGETS or not player.get("athlete_id"):
        raise LineError("Choose a player and a statistic")
    key = line_key(game, player["athlete_id"], statistic)
    body = {**{name: game[name] for name in (*matchups_store.IDENTITY, "tipoff_utc")},
            "athlete_id": player["athlete_id"], "athlete_name": player["athlete_name"], "statistic": statistic,
            "line": _line(line, "line"), "odds_over": _odds(over, "over"), "odds_under": _odds(under, "under"),
            "closing": None, "withdrawn": False}
    _save(data_dir, key, body, _held(data_dir, key), now)


def withdraw(data_dir: Path, key: str, *, now: datetime) -> None:
    """Take back a line before the game starts. Its earlier entries stay in the file."""
    held = _held(data_dir, key)
    if held is None:
        raise LineError("This line is not saved")
    _open({"tipoff_utc": _tipoff(data_dir, held.body).isoformat()}, now)
    _save(data_dir, key, {**held.body, "withdrawn": True}, held, now)


def close(data_dir: Path, key: str, closing: float | None, *, now: datetime) -> None:
    """Save or correct the closing line, in the same window as every other closing line of the app."""
    held = _held(data_dir, key)
    if held is None or held.body["withdrawn"]:
        raise LineError("This line is not saved")
    if error := closing_lines.window_error(_tipoff(data_dir, held.body), now):
        raise LineError(error)
    _save(data_dir, key, {**held.body, "closing": _line(closing, "closing line")}, held, now)


def outcome(body: Mapping, result: Entry | None) -> float | str:
    """What the player did, or why there is nothing to show."""
    if result is None:
        return WAITING
    played = result.body["players"].get(body["athlete_id"])
    return VOID if played is None else float(played[1 + TARGETS.index(body["statistic"])])


def forecast_of(game: Entry | None, body: Mapping) -> dict | None:
    """The forecast of the line's player and statistic in a saved game."""
    for team in game.body["teams"].values() if game else ():
        for player in team["players"]:
            if player.get("athlete_id") == body["athlete_id"] and "forecast" in player:
                return player["forecast"]["statistics"][body["statistic"]]
    return None


def table(lines: Iterable[Entry], games: Iterable[Entry], results: Mapping[str, Entry],
          finished: Iterable[str] = ()) -> list[dict]:
    """The newest state of every line that was not withdrawn, next to the last forecast before tipoff.

    ``finished`` holds the keys of all results: a game that was played on another date than its line says has moved.
    """
    played = {key.split("|")[0] for key in finished}
    lines, games = list(lines), list(games)
    held = matchups_store.latest(lines)
    # When the line in force was typed: adding a closing line does not change that moment.
    typed: dict[str, datetime] = {}
    values: dict[str, tuple] = {}
    for entry in sorted(lines, key=lambda item: item.revision):
        value = entry.body["line"], entry.body["withdrawn"]
        if values.get(entry.key) != value:
            values[entry.key], typed[entry.key] = value, entry.recorded_at
    last = matchups_store.before(games, {entry.key: utc_datetime(entry.body["tipoff_utc"]) for entry in games})
    output = []
    for key, entry in held.items():
        if entry.body["withdrawn"]:
            continue
        game = matchups_store.game_key(entry.body)
        found, real = forecast_of(last.get(game), entry.body), outcome(entry.body, results.get(game))
        if real == WAITING and entry.body["fixture_id"] in played:
            real = MOVED
        earlier = matchups_store.before((g for g in games if g.key == game), {game: typed[key]}).get(game)
        output.append({
            **entry.body, "key": key, "game_key": game, "typed_at": typed[key], "real": real,
            "forecast": found["mean"] if found else None,
            "pair": entry.body["closing"] is not None and isinstance(real, float)
            and forecast_of(earlier, entry.body) is not None})
    return sorted(output, key=lambda row: (row["game_date"], row["fixture_id"], row["athlete_name"], row["statistic"]))


def read_table(data_dir: Path) -> list[dict]:
    """``table`` from the file."""
    path = matchups_store.store_path(data_dir)
    lines = matchups_store.read(path, LINE)
    keys = {matchups_store.game_key(entry.body) for entry in lines}
    return table(lines, matchups_store.read(path, GAME, keys), matchups_store.read_latest(path, RESULT, keys),
                 matchups_store.read_keys(path, RESULT) if lines else ())
