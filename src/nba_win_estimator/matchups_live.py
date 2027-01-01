"""The daily step of the Matchups page: positions, blowouts and player forecasts of the games ahead, saved before tipoff.

It runs last in Daily Update and after Import Q1 Inputs, on its own file (``matchups_store``) and its own model
(``matchups_player_model``). It reads the exports, the player boxes and the statuses saved on the Inputs page, and writes
nothing that any other part of the program reads. Whatever goes wrong here becomes one sentence; no other forecast
depends on it.

What is shown follows docs/MATCHUPS_PROTOCOL.md: defence by position did not pass, so every position has the change of
the whole team; the player forecast is V3 with known absences; a range and a chance appear only where they held.
"""

from __future__ import annotations

import csv
import time
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from . import (
    app_inputs,
    market_store,
    matchups_store,
    player_status,
    q1_live,
    roster,
    v40_daily_view,
)
from .current_data import SUPPORTED_SEASON, utc_datetime
from .matchups_data import (
    TARGETS,
    MatchupState,
    player_rows,
    stack,
    without_absences,
)
from .matchups_models import (
    blowout_chance,
    minutes_of,
    overall_v1,
    own_pace,
    pace_of,
    ranges_of,
    rate_of,
    spread_of,
)
from .matchups_player_model import (
    METHOD,
    SETTINGS,
    PlayerModel,
    fit_inputs,
    load_model,
    missing_boxes,
    prepare,
    progress,
    replay,
    season_matches,
)
from .matchups_store import EVALUATION, GAME, RESULT, Change, Entry, game_key
from .player_props_data import (
    FORM_GAMES,
    LONG_GAMES,
    MIN_APPEARANCES,
    MIN_EXPECTED,
    POSITIONS,
    SEASON_MIN_GAMES,
    Match,
)
from .player_props_models import redistributed_minutes
from .player_status import AVAILABLE, OUT, SIDES, UNCERTAIN

DAILY_BUDGET = 40.0  # Seconds a Daily Update may spend on building the model.
FORECAST_BUDGET = 25.0  # Later than this the forecasts wait for the next run.
MIN_EVALUATED = 500  # Player-games before Evaluation draws any conclusion.

# The spread of each forecast for 2026-27: a and b of the variance m + a * m^b, fitted on the forecasts of 2020-21 to
# 2025-26 (summary.json of the study's last stage).
SHAPES: dict[str, tuple[float, float]] = {
    "PTS": (5.788990422043703, 0.6562171342705823),
    "REB": (0.1699356728034499, 1.4046440036263452),
    "AST": (0.17367096799858492, 1.180696232128393),
    "3PM": (0.21011149836684098, 0.7502807681204449),
    "STOCKS": (0.13543370106210828, 0.0),
}
RANGES: tuple[str, ...] = ("PTS", "REB", "AST", "3PM", "STOCKS")  # The statistics whose 80% range held in 2025-26.
CHANCES: tuple[int, ...] = (20,)  # The blowout limits whose chance passed; the others show the league's share.

EVALUATION_KEY = "players"
Rows = Mapping[str, np.ndarray]


def _round(value: float, digits: int = 3) -> float:
    return round(float(value), digits) + 0.0


# --- Games ahead and their statuses ------------------------------------------------------------------------------


def games_ahead(output: Path) -> list[dict]:
    """The games of the daily export, with our margin when an ensemble issued one."""
    path = output / v40_daily_view.DAILY_ENSEMBLE_FILE
    if not path.is_file():
        return []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = [row for row in csv.DictReader(stream) if row.get("row_type") == "game"]
    games = []
    for row in rows:
        if row.get("fixture_id"):
            games.append({**{key: row[key] for key in matchups_store.IDENTITY},
                          "margin": _round(float(row["ensemble_margin"])) if row.get("ensemble_margin") else None,
                          "ensemble": row.get("ensemble_version") or None})
    return games


def open_games(games: Iterable[Mapping], fixtures: Mapping[str, Mapping], season: int, now: datetime) -> list[dict]:
    """The regular-season home games that are still to be played on the date and at the time the journal has now.

    The export keeps the tipoff of the day a forecast was issued, so the journal decides: a postponed, moved or started
    game gets no forecast.
    """
    found = []
    for game in games:
        row = fixtures.get(game["fixture_id"])
        if row is None or row.get("fixture_state") != "scheduled" or not row.get("tipoff_utc") or any(
                str(row.get(name)) != str(game[name]) for name in matchups_store.IDENTITY):
            continue
        if row.get("stage") != "regular" or row.get("neutral_site") or row.get("season_end_year") != season:
            continue
        tipoff = utc_datetime(row["tipoff_utc"])
        if tipoff > now:
            found.append({**game, "tipoff_utc": tipoff.isoformat(timespec="seconds")})
    return sorted(found, key=lambda game: (game["tipoff_utc"], game["fixture_id"]))


@dataclass(frozen=True, slots=True)
class Lineup:
    """Who plays for one team. ``typed`` is False when nobody opened the player list on the Inputs page."""

    typed: bool
    players: tuple[dict, ...]  # The listed players with their status, in list order.
    playing: frozenset[str]  # Everybody who plays, uncertain players left out.
    given: tuple[tuple[str, str], ...] = ()  # The statuses exactly as the Inputs page held them.

    def of_status(self, status: str) -> frozenset[str]:
        return frozenset(row["athlete_id"] for row in self.players if row["status"] == status and row.get("athlete_id"))

    @property
    def uncertain(self) -> frozenset[str]:
        return self.of_status(UNCERTAIN)


def lineup(listed: Sequence[Mapping], saved: Sequence[Mapping], recent: Iterable[str]) -> Lineup:
    """The lineup of one team: typed statuses where there are any, and who appeared in the last game for the rest."""
    typed, players = bool(saved), []
    held = player_status.refreshed(saved, listed) if listed else [dict(row) for row in saved]
    # Whoever was typed Out or Uncertain counts even when the newest list no longer holds him.
    gone = [row for row in held if row["status"] != AVAILABLE and not row.get("over")
            and player_status.same_player(row, listed) is None] if listed else []
    for row in (*(listed or held), *gone):
        row = {"athlete_id": row.get("athlete_id") or None, "athlete_name": row["athlete_name"],
               "player_group": row.get("player_group"), "missed_games": None if player_status.unreadable(row) else row.get("missed_games") or None,
               "returned_on": row.get("returned_on") or None, "roster_status": row.get("roster_status")}
        old, forced = player_status.same_player(row, held), row.pop("roster_status")
        # A preselected status counts once its team was saved, and only as it was saved.
        kept = old is not None and (old.get("clicked", True) or player_status.preselected(old))
        status = old["status"] if kept else forced or player_status.base_status(row)
        players.append(row | {"status": status})
    playing = set(recent)
    if typed:
        for row in players:
            if row["athlete_id"]:
                (playing.add if row["status"] == AVAILABLE else playing.discard)(row["athlete_id"])
    # Whoever is marked Out or Uncertain does not play in the lineup without the uncertain players.
    playing -= {row["athlete_id"] for row in players if row["status"] != AVAILABLE}
    return Lineup(typed, tuple(players), frozenset(playing), given(saved))


def given(saved: Iterable[Mapping]) -> tuple[tuple[str, str], ...]:
    """Saved statuses in a form that can be compared, whatever the newest player list says."""
    return tuple(sorted((player_status.player_key(row), str(row["status"])) for row in saved))


def statuses_of(players: Iterable[Mapping]) -> list[list[str]]:
    """The exceptions of one team in a form that can be compared: name and status."""
    return sorted([str(row["athlete_name"]), str(row["status"])] for row in players
                  if row["status"] != player_status.base_status(row))


# --- One game ----------------------------------------------------------------------------------------------------


def _team_view(state: MatchupState, team: str, opponent: str) -> dict[str, np.ndarray]:
    """The pace and opponent inputs of V1 for a team, as one row."""
    own, other = state.team(team), state.team(opponent)
    rate, possessions = state.league_rates()
    return {"league_pace": np.asarray([state.league_pace()]), "own_pace_sum": np.asarray([own.pace_sum]),
            "own_pace_games": np.asarray([own.pace_games]), "other_pace_sum": np.asarray([other.pace_sum]),
            "other_pace_games": np.asarray([other.pace_games]),
            "allowed_games": np.asarray([other.allowed / (rate * possessions)]),
            "faced_games": np.asarray([other.faced / possessions])}


def positions(state: MatchupState, team: str, opponent: str) -> dict:
    """The expected change of a team against its normal game, and what the opponent allowed so far."""
    view, change = _team_view(state, team, opponent), {}
    for target in TARGETS:
        pace = float((pace_of(view, SETTINGS, target) / own_pace(view, SETTINGS, target))[0])
        factor = float(overall_v1(view, SETTINGS, target)[0])
        change[target] = {"change": _round(pace * factor - 1, 4), "pace": _round(pace - 1, 4),
                          "opponent": _round(factor - 1, 4)}
    defence = state.defence(opponent)
    games, every = max(defence.games, 1), max(state.league_games, 1)
    return {"change": change, "games": defence.games, "allowed": {
        group: {t: _round(defence.actual_by[i, j] / games, 2) for j, t in enumerate(TARGETS)}
        for i, group in enumerate(POSITIONS)}, "league": {
        group: {t: _round(state.league_by[i, j] / every, 2) for j, t in enumerate(TARGETS)}
        for i, group in enumerate(POSITIONS)}}


def averages(state: MatchupState, athlete: str | None, season: int) -> dict | None:
    """The season average and the last ten appearances, also of a player without a forecast."""
    player = state.players.get(athlete) if athlete else None
    if player is None or not player.minutes:
        return None
    first = next((i for i, s in enumerate(player.seasons) if s >= season), len(player.seasons))
    games = len(player.seasons) - first

    def mean(start: int) -> dict:
        stats = np.mean(np.asarray(player.stats[start:]), axis=0)
        return {"games": len(player.stats[start:]), "minutes": _round(np.mean(player.minutes[start:]), 2),
                **{t: _round(v, 2) for t, v in zip(TARGETS, stats, strict=True)}}

    return {"position": None if athlete in state.unlabelled else player.position,
            "season": mean(first) if games else None, "last10": mean(-FORM_GAMES),
            "appearances": min(len(player.minutes), LONG_GAMES), "last_game": player.days[-1].isoformat()}


def _reference_minutes(state: MatchupState, athlete: str, season: int) -> float:
    """The mean minutes over the same games as the average a forecast starts from."""
    player = state.players[athlete]
    current = [m for m, s in zip(player.minutes, player.seasons, strict=True) if s == season]
    return float(np.mean(current if len(current) >= SEASON_MIN_GAMES else player.minutes[-LONG_GAMES:]))


def forecast_rows(model: PlayerModel, rows: Rows) -> dict[str, dict[str, np.ndarray]]:
    """V3 with known absences and its parts, per statistic, for rows with a lineup in the place of ``known``."""
    out, minutes, usual = {}, minutes_of(rows, SETTINGS), without_absences(rows)
    for target in TARGETS:
        x, first = fit_inputs(rows, target)
        plain, _ = fit_inputs(usual, target)
        rate, pace = rate_of(rows, SETTINGS, target), pace_of(rows, SETTINGS, target)
        mean, nobody_missing = model.trees[target].predict(x) * first, model.trees[target].predict(plain) * first
        out[target] = {"mean": mean, "average": rows["season_stats"][:, TARGETS.index(target)],
                       "average_minutes": minutes, "rate": rate, "pace": pace, "first": first, "usual": nobody_missing}
    out["minutes"] = {"mean": redistributed_minutes(rows, minutes, model.gamma)}
    return out


def _moved(found: Mapping[str, np.ndarray], i: int, usual_minutes: float) -> dict[str, float]:
    """What moved the forecast away from the season average, in units of the statistic. The parts add up."""
    average, minutes = float(found["average"][i]), float(found["average_minutes"][i])
    scaled, own = average * minutes / usual_minutes, minutes * float(found["rate"][i])
    paced, first = own * float(found["pace"][i]), float(found["first"][i])
    parts = {"minutes": scaled - average, "form": own - scaled, "pace": paced - own, "opponent": first - paced,
             "other": float(found["usual"][i]) - first, "absences": float(found["mean"][i] - found["usual"][i])}
    return {name: _round(value) for name, value in parts.items()}


def _forecast(model: PlayerModel, state: MatchupState, match: Match, team: str, athletes: Collection[str],
              playing: Collection[str]) -> dict[str, dict]:
    """The forecast of each eligible player under one lineup, by player."""
    rows = player_rows(state, match, team, athletes, {"known": playing})
    if not rows:
        return {}
    arrays = stack(rows)
    found, output = forecast_rows(model, arrays), {}
    ranges = {t: ranges_of(found[t]["mean"], *SHAPES[t], t) for t in RANGES}
    for i, row in enumerate(rows):
        usual, values = _reference_minutes(state, row["athlete"], match.season), {}
        for target in TARGETS:
            mean = float(found[target]["mean"][i])
            values[target] = {"mean": _round(mean), "sd": _round(spread_of(mean, *SHAPES[target])),
                              "average": _round(found[target]["average"][i]), "moved": _moved(found[target], i, usual)}
            if target in ranges:
                low, high, chance = ranges[target]
                values[target] |= {"low": int(low[i]), "high": int(high[i]), "chance": _round(chance[i])}
        output[row["athlete"]] = {"minutes": _round(found["minutes"]["mean"][i], 2), "statistics": values}
    return output


def reason_without(player: Mapping, found: Mapping | None) -> str:
    """Why a listed player has no forecast; empty when nothing stands in the way."""
    if player["status"] == OUT:
        return "out"
    if not player.get("athlete_id") or found is None:
        return "unknown"
    if found["appearances"] < MIN_APPEARANCES:
        return "appearances"
    if found["last10"]["minutes"] < MIN_EXPECTED:
        return "minutes"
    return ""


def team_forecast(model: PlayerModel, state: MatchupState, match: Match, team: str, side: Lineup) -> dict:
    """The listed players of one team: averages, and a forecast for each open lineup."""
    everyone = side.playing | side.uncertain
    wanted = [row["athlete_id"] for row in side.players if row["status"] != OUT and row.get("athlete_id")]
    main = _forecast(model, state, match, team, wanted, everyone)
    without: dict[str, dict] = {}
    if side.uncertain:  # The others when no uncertain player plays; an uncertain player when only he does.
        without = _forecast(model, state, match, team, [a for a in wanted if a not in side.uncertain], side.playing)
        if len(side.uncertain) > 1:
            for athlete in sorted(side.uncertain & set(wanted)):
                without |= _forecast(model, state, match, team, [athlete], side.playing | {athlete})
    players = []
    for row in side.players:
        found, athlete = averages(state, row["athlete_id"], match.season), row["athlete_id"]
        why = reason_without(row, found)
        players.append({**{k: v for k, v in row.items() if v is not None}, **({"averages": found} if found else {}),
                        **({"without": why} if why else {"forecast": main[athlete]}),
                        **({"other_case": without[athlete]} if not why and athlete in without else {})})
    return {"typed": side.typed, "statuses": statuses_of(side.players), "given": [list(pair) for pair in side.given],
            "players": players}


def chances(model: PlayerModel, margin: float | None, residuals: np.ndarray | None) -> dict:
    """The chance of a final margin of 15 or more and of 20 or more, or the league's share where ours did not pass."""
    output = {}
    for limit, share in model.shares.items():
        ours = limit in CHANCES and margin is not None and residuals is not None
        value = float(blowout_chance([margin], residuals, limit)[0]) if ours else share
        output[str(limit)] = {"chance": _round(value), "league": _round(share), "ours": ours}
    return output


def game_body(model: PlayerModel, state: MatchupState, game: Mapping, sides: Mapping[str, Lineup],
              residuals: np.ndarray | None, boxes_through: str) -> dict:
    """Everything the page shows of one game, as it is stored."""
    match = Match(game["fixture_id"], date.fromisoformat(game["game_date"]), state.season, game["home_team_id"],
                  game["away_team_id"], True, {})
    body = {**game, "method": METHOD, "boxes_through": boxes_through,
            "chances": chances(model, game["margin"], residuals), "teams": {}}
    for side in SIDES:
        team, opponent = game[f"{side}_team_id"], game[f"{'away' if side == 'home' else 'home'}_team_id"]
        body["teams"][side] = {"team": team, "positions": positions(state, team, opponent),
                               **team_forecast(model, state, match, team, sides[side])}
    return body


# --- After the games ---------------------------------------------------------------------------------------------


def result_body(match: Match) -> dict:
    """What everybody did in a finished game. Who is not in it did not play."""
    return {"game_date": match.day.isoformat(), "players": {
        item.athlete: [item.minutes, *item.stats] for box in match.boxes.values() for item in box.players}}


def settle(path: Path, matches: Iterable[Match]) -> list[Change]:
    """The results of the games with a saved forecast, new or changed since they were stored."""
    finished = {}
    for match in matches:
        if len(match.boxes) == 2:
            finished[game_key({"fixture_id": match.game_id, "game_date": match.day.isoformat(),
                               "home_team_id": match.home, "away_team_id": match.away})] = match
    known = matchups_store.read_keys(path, GAME) & set(finished)
    held = matchups_store.read_latest(path, RESULT, known)
    changes = []
    for key in sorted(known):
        body = result_body(finished[key])
        if key not in held or held[key].body != body:
            changes.append(Change(RESULT, key, body, held[key].revision if key in held else 0))
    return changes


def evaluate(games: Mapping[str, Entry], results: Mapping[str, Entry]) -> dict:
    """Forecast and season average against what players did, over the last forecast of this method before each tipoff.

    A player who did not play is left out. In a game with an uncertain teammate the forecast of the main case counts,
    where every uncertain player plays.
    """
    errors: dict[str, list[tuple[float, float, float]]] = {target: [] for target in TARGETS}
    count, days = 0, set()
    for key, entry in games.items():
        if key not in results or entry.body["method"] != METHOD:
            continue
        played = results[key].body["players"]
        for team in entry.body["teams"].values():
            for player in team["players"]:
                real = played.get(player.get("athlete_id"))
                if real is None or "forecast" not in player:
                    continue
                count, _ = count + 1, days.add(entry.body["game_date"])
                for target, value in zip(TARGETS, real[1:], strict=True):
                    found = player["forecast"]["statistics"][target]
                    errors[target].append((abs(value - found["mean"]), abs(value - found["average"]), value - found["mean"]))
    rows = [{"statistic": target, "forecast_error": _round(np.mean([e[0] for e in found]), 4),
             "average_error": _round(np.mean([e[1] for e in found]), 4), "mean_miss": _round(np.mean([e[2] for e in found]), 4)}
            for target, found in errors.items() if found]
    return {"method": METHOD, "player_games": count, "dates": len(days), "last_date": max(days, default=None),
            "enough": count >= MIN_EVALUATED, "rows": rows}


def _evaluation_change(path: Path) -> list[Change]:
    results = matchups_store.read_latest(path, RESULT, matchups_store.read_keys(path, RESULT))
    if not results:
        return []
    # A forecast is saved only before the tipoff it names, so the newest one is the last one before tipoff.
    body = evaluate(matchups_store.read_latest(path, GAME, results), results)
    held = matchups_store.read_latest(path, EVALUATION, [EVALUATION_KEY]).get(EVALUATION_KEY)
    return [Change(EVALUATION, EVALUATION_KEY, body, held.revision if held else 0)]


# --- The step ----------------------------------------------------------------------------------------------------


def _residuals(data_dir: Path, versions: Iterable[str]) -> dict[str, np.ndarray]:
    """The stored margin errors of each ensemble; one that cannot be read has none, and the league's share is shown."""
    from .model_registry import load_ensemble_version

    found = {}
    for version in sorted(set(versions)):
        try:
            found[version] = np.asarray(load_ensemble_version(data_dir, version).calibrations["ensemble"].residual_margin)
        except (OSError, ValueError, KeyError):
            continue
    return found


def _saved_statuses(data_dir: Path, game: Mapping, changes: Sequence[market_store.Entry] = (),
                    now: datetime | None = None) -> dict[str, list[dict]]:
    """The statuses saved on the Inputs page for exactly this game, with the roster changes in force."""
    row = app_inputs.load_games(data_dir, game["game_date"]).get(game["fixture_id"]) or {}
    if any(str(row.get(name) or "") != str(game[name]) for name in matchups_store.IDENTITY):
        return {side: [] for side in SIDES}
    if now is not None:
        row = roster.seen_row(row, changes, now, utc_datetime(game["tipoff_utc"]))
    return {side: app_inputs.side_players(row, side) for side in SIDES}


def issue(data_dir: Path, output: Path, model: PlayerModel, *, moment: Callable[[], datetime]) -> dict:
    """Settle finished games, then save a forecast for every regular-season game ahead. ``moment`` tells the time."""
    from .forecast_ledger import read_snapshot
    from .player_props_data import current_games

    path = matchups_store.store_path(data_dir)
    matches = season_matches(data_dir, current_games(data_dir), model.season)
    changes, now = settle(path, matches), moment()
    matchups_store.save(path, changes, now=now)
    if changes or not matchups_store.read_keys(path, EVALUATION):
        matchups_store.save(path, _evaluation_change(path), now=now)
    fixtures = {row["fixture_id"]: row for row in read_snapshot(output / "forecast_ledger.sqlite3").fixtures}
    games = open_games(games_ahead(output), fixtures, model.season, now)
    if not games:
        return {"games": 0, "results": len(changes)}
    lists = q1_live.lists_by_side(q1_live.stored_lists(output))
    known = market_store.read_or_empty(market_store.store_path(data_dir))
    news = roster.items(known)
    residuals = _residuals(data_dir, (game["ensemble"] for game in games if game["ensemble"]))
    held = matchups_store.read_latest(path, GAME, map(game_key, games))
    boxes = max((m.day for m in matches if m.boxes), default=None)
    state, reached, new = model.state(), None, []
    for game in sorted(games, key=lambda item: item["game_date"]):
        day = date.fromisoformat(game["game_date"])
        # Only games of earlier dates enter: the state goes on from the previous date of the slate.
        replay(state, [m for m in matches if reached is None or m.day >= reached], day)
        reached = day
        typed = _saved_statuses(data_dir, game, known, now)
        sides = {}
        for side in SIDES:
            recent = state.team(game[f"{side}_team_id"]).recent
            team = game[f"{side}_team_id"]
            listed = roster.mark(lists.get((game["fixture_id"], game["game_date"], side), []), news, team, day)
            found = lineup(listed, typed[side], recent[-1] if recent else ())
            clicked = {row["athlete_id"] for row in typed[side] if row.get("clicked")}  # A status of this game wins.
            away = {item.athlete_id for item in news if item.old_team == team and item.holds(day)} - clicked
            sides[side] = replace(found, playing=found.playing - away)
        body = game_body(model, state, game, sides, residuals.get(game["ensemble"]),
                         boxes.isoformat() if boxes else "")
        key = game_key(game)
        new.append(Change(GAME, key, body, held[key].revision if key in held else 0))
    now = moment()  # A game that tipped off while this ran gets no forecast any more.
    new = [change for change in new if utc_datetime(change.body["tipoff_utc"]) > now]
    return {"games": len(new), "saved": len(matchups_store.save(path, new, now=now)), "results": len(changes)}


def step(data_dir: Path, output: Path, *, build: bool, moment: Callable[[], datetime] | None = None,
         clock: Callable[[], float] = time.monotonic) -> dict:
    """The whole daily step. It never raises: a failure is returned as one sentence under ``matchups_error``."""
    started = clock()
    try:
        if not progress(data_dir).ready and missing_boxes(data_dir):
            return {}  # Nothing failed: this computer does not have what the model needs, and the page says so.
        if build:
            prepare(data_dir, budget=DAILY_BUDGET, clock=clock)
        if not progress(data_dir).ready or clock() - started > FORECAST_BUDGET:
            return {}
        model = load_model(data_dir)
        if model is None or model.season != SUPPORTED_SEASON:
            return {}
        issue(data_dir, output, model, moment=moment or (lambda: datetime.now(UTC)))
    except Exception as error:  # Nothing here may stop an update or change its other results.
        return {"matchups_error": f"The player forecasts of the Matchups page were not saved. {error}"}
    return {}


