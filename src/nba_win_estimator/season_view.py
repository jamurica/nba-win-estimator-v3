"""The daily step of Season in View: the rest of the season simulated from what is known this morning.

It runs last in Daily Update, once per NBA date, on its own file (``season_store``). It reads the finished games, the
season schedule of the last download and the fixed settings of docs/SEASON_PROTOCOL.md, and writes nothing that any other
part of the program reads. Whatever goes wrong here becomes one sentence; no forecast depends on it.

No game is invented. A team whose played and scheduled games do not add up to 82 is named with the number that is
missing. Injuries, trades and rest are in none of this.
"""

from __future__ import annotations

import time
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from . import season_store
from .current_data import (
    CALENDARS,
    NEUTRAL_GAMES,
    SCHEDULE_EXCEPTIONS,
    SUPPORTED_SEASON,
    SeasonCalendar,
)
from .data import Game
from .season_market import MEAN, halves
from .season_rules import (
    DIRECT,
    EAST,
    GAMES,
    LAST,
    WEST,
    Known,
    Postseason,
    Table,
    postseason,
    standings,
)
from .season_simulation import (
    BASELINE,
    ELO,
    SIMULATIONS,
    STRENGTH,
    Remaining,
    Season,
    Strengths,
    baseline,
    elo,
    elo_ratings,
    quantile_range,
    record,
    simulate,
    strength,
)
from .season_store import DAY, OUTCOME, SPLIT, STRENGTH_OF_DAY
from .strength_parts import m5b_rows, parts_of
from .team_strength import INDEX, TEAMS, N

# The choice of the study (docs/SEASON_PROTOCOL.md, "Result"): the strength on the page and its settings. Since v5.11.0 the
# page shows the mean of it and of the market strength on the days that have enough handicaps (Stage 24B).
METHOD = BASELINE
SETTINGS: dict[str, tuple[float, ...]] = {BASELINE: (8.0,), ELO: (60.0, 15.0), STRENGTH: (1.0,)}
# The ranges of the study held clearly less often than promised, and by the rule none was widened after that.
RANGE_NOTE = ("The ranges are too narrow: the simulations promised that the real wins are inside in 84% of cases. In 2022-23 to 2024-25 "
              "it was 79%, and in 2025-26 72%.")
MEAN_RANGE_NOTE = ("The simulations promised that the real wins are inside the range in 84% of cases. In 2022-23 to 2024-25 it was 86%, "
                   "but in 2025-26 only 78%.")
# Home wins of 2007-08 to 2017-18, which the study counted too and the local history does not hold (neutral sites left out).
OLD_HOME_WINS, OLD_GAMES = 7862, 13275
TESTED_NOTE = "Tested from 1 December on. Before that a season has too few games, so take the chances with more doubt."
BUDGET = 20.0  # Seconds the step may add to a Daily Update.
SWING_RESERVE = 1.5  # A further game of tonight is worked out only when this much time is left.
SWING_SIMULATIONS = 4_000
SEED = 2027
JOURNAL = Path("exports", "current", "forecast_ledger.sqlite3")


class ScheduleError(ValueError):
    """The rest of the season cannot be read from the local data; the text says why."""


class NoSchedule(ScheduleError):
    """The schedule of this season was never downloaded. That is no failure of the update; the page says it."""


# --- The games that are left -----------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Planned:
    """A scheduled game of the regular season, without a result."""

    game_id: str
    season_end_year: int
    game_date: date
    home_team_id: str
    away_team_id: str
    neutral_site: bool = False
    stage: str = "regular"
    home_score: float = float("nan")
    away_score: float = float("nan")


@dataclass(frozen=True, slots=True)
class Rest:
    """What is left of the regular season, and what the local schedule does not say."""

    games: tuple[Planned, ...]
    overdue: tuple[Planned, ...] = ()  # Their date has passed without a result: no new date is known.
    missing: Mapping[str, int] = None  # Games of a team that are in no local source.


def read_schedule(data_dir: Path, season: int) -> tuple[list[Planned], str]:
    """The regular season of the schedule file of the last download, and when that file was read from its source."""
    from . import v40_data as source

    root = data_dir / "v40"
    if not source._manifest_path(root, season).is_file():
        raise NoSchedule("The season schedule is not in the local data")
    try:
        asset = source._read_manifest(root, season)["assets"]["schedule"]
        source._bytes(root, asset, "schedule", season)
        rows = source._schedules(source._snapshot_path(root, asset["sha256"], source._asset_name("schedule", season)), season)
    except (OSError, ValueError, KeyError) as error:
        raise ScheduleError(f"The season schedule is not in the local data ({error})") from error
    calendar, found = CALENDARS[season], []
    called_off = _postponed(source._snapshot_path(root, asset["sha256"], source._asset_name("schedule", season)))
    for number, row in rows.items():
        home, away, day = (source.ESPN_TEAMS.get(row["home_id"]), source.ESPN_TEAMS.get(row["away_id"]), row["game_date"])
        if home and away and isinstance(day, date) and calendar.opening_day <= day <= calendar.regular_end \
                and day != calendar.cup_final and (day, frozenset((home, away))) not in SCHEDULE_EXCEPTIONS:
            found.append(Planned(number, season, day, home, away, (day, frozenset((home, away))) in NEUTRAL_GAMES))
    found = without_replaced(found, called_off)
    return sorted(found, key=lambda game: (game.game_date, game.game_id)), str(asset.get("extracted_at_utc") or "")


def _postponed(path: Path) -> set[str]:
    """The numbers of the games that the schedule file calls postponed or cancelled."""
    import duckdb

    try:
        with duckdb.connect(":memory:") as connection:
            return {str(number) for number, in connection.execute(
                "SELECT game_id FROM read_parquet(?) WHERE status_type_name IN ('STATUS_POSTPONED', 'STATUS_CANCELED')", [str(path)]).fetchall()}
    except duckdb.Error:  # A file without the column: every row counts as planned.
        return set()


def without_replaced(planned: Iterable[Planned], called_off: Iterable[str]) -> list[Planned]:
    """The schedule without the postponed rows that already have a new game. The source keeps the old row and gives the
    new game another number, so both teams then have one game too many. Without a new date the old row stays."""
    planned, called_off = list(planned), set(called_off)
    count = Counter(team for game in planned for team in (game.home_team_id, game.away_team_id))
    kept = []
    for game in planned:
        pair = (game.home_team_id, game.away_team_id)
        if game.game_id in called_off and all(count[team] > GAMES for team in pair):
            count.subtract(pair)
        else:
            kept.append(game)
    return kept


def rest_of(planned: Iterable[Planned], played: Iterable[Game], day: date) -> Rest:
    """The scheduled games without a result. A played game takes the place of the scheduled one of the same teams that
    is closest in date: the same home team first, because a moved game can also change its place."""
    by_teams: dict[frozenset, list[Planned]] = defaultdict(list)
    for game in planned:
        by_teams[frozenset((game.home_team_id, game.away_team_id))].append(game)
    played, moved = list(played), []

    def take(game: Game, options: Sequence[Planned]) -> bool:
        if options:
            best = min(options, key=lambda one: (one.home_team_id != game.home_team_id,
                                                 abs((one.game_date - game.game_date).days), one.game_id))
            by_teams[frozenset((game.home_team_id, game.away_team_id))].remove(best)
        return bool(options)

    for game in played:  # Every game on its own date first, so that a moved one cannot take its place.
        options = by_teams[frozenset((game.home_team_id, game.away_team_id))]
        if not take(game, [one for one in options if one.game_date == game.game_date]):
            moved.append(game)
    for game in moved:
        take(game, by_teams[frozenset((game.home_team_id, game.away_team_id))])
    count = Counter(team for game in played for team in (game.home_team_id, game.away_team_id))
    ahead = sorted((game for games in by_teams.values() for game in games), key=lambda game: (game.game_date, game.game_id))
    for game in ahead:
        count.update((game.home_team_id, game.away_team_id))
    if over := [team for team in TEAMS if count[team] > GAMES]:
        raise ScheduleError(f"The local schedule and results give more than {GAMES} games to {', '.join(over)}")
    return Rest(tuple(ahead), tuple(game for game in ahead if game.game_date < day),
                {team: GAMES - count[team] for team in TEAMS if count[team] < GAMES})


# --- One date --------------------------------------------------------------------------------------------------------


def strengths_of(history: Sequence[Game], future: Sequence, season: int, day: date, method: str = METHOD) -> Strengths:
    """The strengths on the morning of ``day`` by the chosen method."""
    values = SETTINGS[method]
    if method == ELO:
        return elo(elo_ratings(history, season), *values)
    if method == BASELINE:
        earlier = [game.home_win for game in history if game.season_end_year < season and game.stage == "regular"
                   and not game.neutral_site]
        return baseline(record(history, season), values[0], (OLD_HOME_WINS + sum(earlier)) / (OLD_GAMES + len(earlier)))
    from .strength_member import StrengthMember

    return strength(history, future, season, day, StrengthMember.packaged().season_fit(season), values[0])


def known_postseason(games: Iterable[Game], season: int) -> Known:
    """The play-in and playoff games played so far."""
    known = Known.nothing()
    for game in games:
        if game.season_end_year == season and game.stage in ("play_in", "playoffs"):
            home, away = INDEX[game.home_team_id], INDEX[game.away_team_id]
            pair = (home, away) if game.home_score > game.away_score else (away, home)
            (known.play_in if game.stage == "play_in" else known.playoffs)[pair] += 1
    return known


def point_difference(games: Iterable[Game], season: int) -> np.ndarray:
    points = np.zeros(N)
    for game in games:
        if game.season_end_year == season and game.stage == "regular":
            points[INDEX[game.home_team_id]] += game.home_score - game.away_score
            points[INDEX[game.away_team_id]] -= game.home_score - game.away_score
    return points


def _in(teams: np.ndarray) -> np.ndarray:
    """(simulations, 30) whether a team is among the ones of its row."""
    found = np.zeros((len(teams), N), dtype=bool)
    np.put_along_axis(found, teams.reshape(len(teams), -1), True, axis=1)
    return found


def _playoffs(post: Postseason) -> np.ndarray:
    return _in(np.column_stack([post.seeds["East"], post.seeds["West"]]))


def team_rows(found: Season, wins: np.ndarray, now: Table) -> dict[str, dict]:
    """The numbers of every team. Chances are shares of the simulations, with four decimals."""
    won, place = found.won, found.table.place
    low, high = quantile_range(won)
    first, last = quantile_range(place)
    played = found.wins.sum(axis=2) + found.wins.sum(axis=1)
    chances = {"top6": place <= DIRECT, "play_in": (place > DIRECT) & (place <= LAST), "playoffs": _playoffs(found.post),
               "conference": _in(np.column_stack([found.post.champions["East"], found.post.champions["West"]])),
               "title": _in(found.post.title)}
    return {team: {
        "won": int(wins[i].sum()), "lost": int(wins[:, i].sum()), "place_now": int(now.place[0, i]),
        "games": int(played[0, i]), "wins": round(float(won[:, i].mean()), 2), "low": int(low[i]), "high": int(high[i]),
        "place": round(float(place[:, i].mean()), 2), "place_low": int(first[i]), "place_high": int(last[i]),
        **{name: round(float(value[:, i].mean()), 4) for name, value in chances.items()},
    } for i, team in enumerate(TEAMS)}


def swings(strengths: Strengths, wins: np.ndarray, remaining: Remaining, tonight: Sequence[int], *, seed: Sequence[int],
           deadline: float, simulations: int = SWING_SIMULATIONS) -> list[dict]:
    """For each game of tonight the chances of every team if the home team wins and if it loses.

    Both come from the same simulated seasons with only the result of that game turned, so the difference is that of the
    game and not of luck. Games without time left are not in the answer.
    """
    found = []
    base = None
    for number in tonight:
        if time.monotonic() > deadline - SWING_RESERVE:
            break
        if base is None:
            base = simulate(strengths, wins, remaining, np.random.default_rng(seed), simulations=simulations, places=False)
        home, away = int(remaining.home[number]), int(remaining.away[number])
        chances = []
        for result in (True, False):
            turned = base.home_won[:, number] != result
            total = base.wins.copy()
            total[turned, home, away] += 1 if result else -1
            total[turned, away, home] += -1 if result else 1
            rng = np.random.default_rng([*seed, 1])  # The same draws for ties and the play-in in both.
            table = standings(total, rng)
            post = postseason(table, total, lambda x, y: np.full(len(x), 0.5), rng)
            chances.append((_playoffs(post).mean(axis=0), (table.place <= DIRECT).mean(axis=0)))
        found.append({
            "home": TEAMS[home], "away": TEAMS[away],
            "teams": {team: [round(float(value[i]), 4) for value in (chances[0][0], chances[1][0], chances[0][1], chances[1][1])]
                      for i, team in enumerate(TEAMS)}})
    return found


def day_body(history: Sequence[Game], planned: Sequence[Planned], season: int, day: date, *, read_at: str = "",
             method: str = METHOD, simulations: int = SIMULATIONS, swing_simulations: int = SWING_SIMULATIONS,
             deadline: float = float("inf"), second: Strengths | None = None) -> dict:
    """What is saved for one date. ``history`` may hold later results: everything from ``day`` on is dropped first.

    With a ``second`` strength half of the simulated seasons come from each, so every number is the mean of the two.
    """
    known = [game for game in history if game.game_date < day and game.season_end_year <= season]
    played = [game for game in known if game.season_end_year == season and game.stage == "regular"]
    rest = rest_of(planned, played, day)
    # A game whose date has passed is still to be played. No new date is known, so it takes today's strengths.
    future = sorted((replace(game, game_date=max(game.game_date, day)) for game in rest.games),
                    key=lambda game: (game.game_date, game.game_id))
    strengths, wins = strengths_of(known, future, season, day, method), record(known, season)
    remaining = Remaining.of(future, day)
    points = point_difference(known, season)
    seed = [SEED, season, day.toordinal()]
    both = [strengths] if second is None else [strengths, second]
    found = [simulate(one, wins, remaining, np.random.default_rng(seed), simulations=simulations,
                      known=known_postseason(known, season), points=points) for one in both]
    now = standings(wins[None], np.random.default_rng(seed), points)
    dates = {game.game_id: game.game_date for game in rest.games}
    tonight = [number for number, name in enumerate(remaining.ids) if dates[name] == day]
    return {
        "season": season, "day": day.isoformat(), "method": method, "settings": list(SETTINGS[method]),
        "simulations": simulations, "played": len(played), "remaining": len(future), "schedule_read_at": read_at,
        "missing": dict(rest.missing), "overdue": [
            {"home": game.home_team_id, "away": game.away_team_id, "planned": game.game_date.isoformat()}
            for game in rest.overdue],
        "teams": team_rows(found[0] if second is None else halves(*found), wins, now), "tonight": mean_swings([
            swings(one, wins, remaining, tonight, seed=seed, deadline=deadline, simulations=swing_simulations) for one in both]),
        "tonight_games": len(tonight)}


def mean_swings(found: Sequence[Sequence[Mapping]]) -> list[dict]:
    """The effect of tonight's games as the mean over the strengths, for the games that all of them had the time for."""
    return [{**games[0], "teams": {team: [round(sum(game["teams"][team][place] for game in games) / len(games), 4) for place in range(4)]
                                   for team in games[0]["teams"]}} for games in zip(*found, strict=False)]


def strength_body(data_dir: Path, history: Sequence[Game], planned: Sequence[Planned], season: int, day: date, *,
                  deadline: float = float("inf"), **options) -> dict:
    """The same date with the mean of the present strength and that of the market, or why it was not possible.

    The body of ``day_body`` is saved beside it in any case, so an older version reads what it always did. A failure here
    is a sentence on the page and costs nothing else.
    """
    from . import season_live

    body = {"season": season, "day": day.isoformat(), "used": False, "handicaps": 0, "few": {}}
    try:
        games = [game for game in history if game.season_end_year == season and game.stage == "regular" and game.game_date < day]
        handicaps = season_live.stored_handicaps(data_dir, games)
        body |= season_live.coverage(handicaps, day)
        if (market := season_live.market_strength(handicaps, day)) is not None:
            body |= {**day_body(history, planned, season, day, second=market, deadline=deadline, **options), "used": True, "method": MEAN,
                     "settings": [*SETTINGS[METHOD], season_live.ERROR, season_live.WEEKLY, season_live.SIGMA]}
    except Exception as error:
        body |= {"used": False, "problem": str(error) or type(error).__name__}
    return body


# --- What the season gave ---------------------------------------------------------------------------------------------


def outcome_body(history: Iterable[Game], season: int, calendar: SeasonCalendar | None = None) -> dict | None:
    """The real end of a season as far as it is known; None while the regular season is not complete.

    ``play_in`` means a place from 7 to 10. The playoffs need all sixteen teams, the two titles four wins in the last round.
    """
    own = [game for game in history if game.season_end_year == season]
    wins = record(own, season)
    calendar = calendar or CALENDARS.get(season)
    if any(wins[i].sum() + wins[:, i].sum() < GAMES for i in range(N)):
        return None
    table = standings(wins[None], np.random.default_rng(SEED), point_difference(own, season))
    known = known_postseason(own, season).playoffs
    met = np.flatnonzero((known + known.T).any(axis=1))
    playoffs = set(met.tolist()) if len(met) == 16 else None
    won = known >= 4  # A finished series.
    series = won.sum(axis=1)
    champions = [int(i) for side in (EAST, WEST) for i in side if won[i][side].sum() == 3]
    titles = [int(i) for i in range(N) if series[i] == 4]
    return {"season": season, "teams": {team: {
        "wins": int(wins[i].sum()), "place": int(table.place[0, i]), "top6": bool(table.place[0, i] <= DIRECT),
        "play_in": bool(DIRECT < table.place[0, i] <= LAST), "playoffs": None if playoffs is None else i in playoffs,
        "conference": None if len(champions) < 2 else i in champions, "title": None if not titles else i in titles,
    } for i, team in enumerate(TEAMS)}}


CHANCES = ("playoffs", "top6", "play_in", "conference", "title")


def evaluation(days: Iterable[Mapping], outcome: Mapping | None) -> dict | None:
    """The saved chances of a season against what happened: one row per saved date is one look at the same 30 teams, so
    the number of dates says nothing about how sure this is."""
    days = [body for body in days if body["remaining"]]
    if not outcome or not days:
        return None
    real = outcome["teams"]
    errors, held, scores = [], [], defaultdict(list)
    for body in days:
        for team, row in body["teams"].items():
            errors.append(abs(row["wins"] - real[team]["wins"]))
            held.append(row["low"] <= real[team]["wins"] <= row["high"])
            for name in CHANCES:
                if real[team][name] is not None:
                    scores[name].append((row[name], real[team][name]))
    return {"season": outcome["season"], "dates": len(days), "error": float(np.mean(errors)), "held": float(np.mean(held)),
            "chances": {name: {"brier": float(np.mean([(p - y) ** 2 for p, y in rows])),
                               "same": float(np.mean([y for _, y in rows])) * (1 - float(np.mean([y for _, y in rows])))}
                        for name, rows in scores.items()}}


# --- The step -----------------------------------------------------------------------------------------------------------


def in_season(day: date, season: int = SUPPORTED_SEASON) -> bool:
    calendar = CALENDARS[season]
    return calendar.opening_day < day <= (calendar.last_game or date(season, 7, 1))


def _save_parts(data_dir: Path, history: Sequence[Game], season: int, day: date, now: datetime | None) -> None:
    """Keep the parts of today's stored M5b forecasts for "Why this forecast". Nothing happens without that member."""
    path, rows = season_store.store_path(data_dir), m5b_rows(data_dir / JOURNAL, day)
    rows = [row for row in rows if not season_store.has(path, SPLIT, row["forecast_id"])]
    if rows:
        season_store.save(path, [(SPLIT, key, body) for key, body in parts_of(rows, history, season, day).items()],
                          now=now or datetime.now(UTC))


def season_step(data_dir: Path, history: Sequence[Game], *, day: date, now: datetime | None = None,
                season: int = SUPPORTED_SEASON, budget: float = BUDGET, complete: bool = True) -> dict:
    """Save the chances of ``day`` once, and the real end when it is known. Returns fields for the status; never raises.

    ``complete`` is False while results of earlier games are pending: a date is saved once, so it waits for them.
    """
    started = time.monotonic()
    status: dict = {}
    try:
        now = now or datetime.now(UTC)
        path = season_store.store_path(data_dir)
        changes = []
        if complete and in_season(day, season) and not season_store.has(path, DAY, season_store.day_key(season, day)):
            try:
                planned, read_at = read_schedule(data_dir, season)
            except NoSchedule:
                pass
            else:
                body = day_body(history, planned, season, day, read_at=read_at, deadline=started + budget)
                changes.append((DAY, season_store.day_key(season, day), body))
                changes.append((STRENGTH_OF_DAY, season_store.day_key(season, day), strength_body(
                    data_dir, history, planned, season, day, read_at=read_at, deadline=started + budget)))
        if outcome := outcome_body([game for game in history if game.game_date < day], season):
            changes.append((OUTCOME, str(season), outcome))
        season_store.save(path, changes, now=now)
        if any(kind == DAY for kind, _, _ in changes):
            status["season_view"] = f"Season in View saved for {day}"
    except Exception as error:  # An addition: it must never cost the update.
        status["season_error"] = f"Season in View was not updated. {error}"
    try:
        _save_parts(data_dir, history, season, day, now)
    except Exception as error:
        status.setdefault("season_error", f"The parts of the M5b forecasts were not saved. {error}")
    status["season_view_seconds"] = round(time.monotonic() - started, 1)
    return status


