"""Fictional odds, market lines, roster changes and trial records for the Demo.

Tonight's two games show the evening with every optional field used: odds of my own, the winner, a market line far from
mine and a player out for the season. The records of the season before are drawn at random from the finished fictional
games; the chances of the bookmaker decide them, so our chance has no skill there, as in the real older seasons.
"""

import random
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from pathlib import Path

from .. import (
    market_store,
    market_values,
    odds_source,
    odds_step,
    pregame,
    pregame_store,
    rare,
    roster,
    season_players,
)
from ..forecast_ledger import utc_text, write_csv
from ..market_store import FACTS, OTHER, OWN, ROSTER, SETTING, SOURCE, Change, Entry
from ..market_values import FULL, HANDICAP, WINNER
from ..pregame_store import FETCH, LINES, Row
from . import demo_players

SEED = 21
STARS = {"MIA": ("MIA-10", "NYK", "2026-01-09")}  # A player who changed his team: name, team before, first game.
SEASON_GAMES = 40
AHEAD = (("2026-01-17", 2), ("2026-01-19", 9), ("2026-01-20", 4))
MARGIN = 1.05  # The sum of the bookmaker's two implied chances.
# Tonight: my odds and lines, then the market line with the number of bookmakers, by fixture and market.
MINE = {
    "SYNTH-03": {FULL: (225.5, 1.87, 1.93), HANDICAP: (-4.5, 1.90, 1.90), WINNER: (None, 1.52, 2.55)},
    "SYNTH-04": {FULL: (216.5, 1.90, 1.90), HANDICAP: (1.5, 1.88, 1.92), WINNER: (None, 2.05, 1.80)},
}
MARKET = {"SYNTH-03": {FULL: (227.5, 9)}, "SYNTH-04": {HANDICAP: (-0.5, 11)}}
# Tonight at the button "Fetch tonight's lines": invented lines and odds of three bookmakers, by market. The first is mine.
BOOKS = ("efortuna.pl", "superbet.pl", odds_source.REFERENCE)
FETCHED = {
    "SYNTH-03": {
        FULL: ((225.5, 1.87, 1.93), (225.5, 1.86, 1.90), (226.5, 1.94, 1.92)),
        "q1_total": ((55.5, 1.86, 1.86), (55.5, 1.84, 1.86), (55.5, 1.90, 1.88)),
        "q1_home": ((30.5, 1.88, 1.84), (30.5, 1.85, 1.83), (30.5, 1.90, 1.90)),
        "q1_away": ((25.5, 2.05, 1.80), (25.5, 2.00, 1.79), (24.5, 1.91, 1.91)),
        HANDICAP: ((-4.5, 1.90, 1.90), (-4.5, 1.88, 1.90), (-4.5, 1.93, 1.93)),
        WINNER: ((None, 1.52, 2.55), (None, 1.50, 2.60), (None, 1.56, 2.58))},
    "SYNTH-04": {
        FULL: ((216.5, 1.90, 1.90), (215.5, 1.86, 1.90), (217.5, 1.93, 1.93)),
        "q1_total": ((54.5, 1.87, 1.87), (54.5, 1.90, 1.82), (54.5, 1.89, 1.91)),
        "q1_home": ((27.5, 1.85, 1.87), (27.5, 1.90, 1.82), (28.5, 1.93, 1.89)),
        "q1_away": ((26.5, 1.88, 1.84), (26.5, 1.86, 1.84), (26.5, 1.92, 1.88)),
        HANDICAP: ((1.5, 1.88, 1.92), (1.5, 1.88, 1.90), (1.5, 1.94, 1.92)),
        WINNER: ((None, 2.05, 1.80), (None, 2.28, 1.64), (None, 2.10, 1.80))},
}
SAVED = {"SYNTH-03": {"q1_total": (55.5, 1.86, 1.86), "q1_home": (29.5, 1.86, 1.86), "q1_away": (26.5, 1.92, 1.86)},
         "SYNTH-04": {"q1_total": (54.5, 1.87, 1.87), "q1_home": (27.5, 1.85, 1.87), "q1_away": (26.5, 1.88, 1.84)}}


def players(teams: Iterable[str], through: str) -> list[dict]:
    """The players of the season as Daily Update lists them, one of them with a new team."""
    rows = []
    for team in teams:
        for place in range(1, 12):
            minutes = 36.0 - 2.5 * place
            rows.append({"athlete_id": f"demo-{team}-{place}", "athlete_name": demo_players.name(team, place), "team_id": team,
                         "games": SEASON_GAMES - place, "minutes": round(minutes * (SEASON_GAMES - place), 1),
                         "minutes_per_game": minutes, "last_played": through, "boxes_through": through})
    for team, (name, before, day) in STARS.items():
        row = next(row for row in rows if row["athlete_id"] == f"demo-{name}")
        row.update(moved_from=before, moved_on=day, was_listed="Yes", minutes_per_game=27.5, minutes=round(27.5 * row["games"], 1))
    return sorted(rows, key=lambda row: (row["team_id"], -row["minutes"]))


def entries(games: Sequence[Mapping], now: datetime) -> list[Entry]:
    """The file of typed and saved values, from the hours before ``now``."""
    found: list[Entry] = []

    def save(change: Change | None, moment: datetime) -> None:
        found.append(Entry(len(found) + 1, change.kind, change.key, change.replaces + 1, moment, change.body))

    save(Change(ROSTER, "demo-out", roster.body_of(
        roster.OUT_SEASON, athlete_id="demo-CHI-2", athlete_name=demo_players.name("CHI", 2), team="CHI",
        start=(now - timedelta(days=5)).date(), note="Fictional injury", minutes=30.0)), now - timedelta(days=5))
    for game in games:
        save(Change(FACTS, market_store.game_key(game), {
            **{name: game[name] for name in market_store.IDENTITY}, "boxes_through": "2026-01-16",
            "sides": {side: {"games": SEASON_GAMES, "since": "2025-12-28", "left": [],
                             "joined": [demo_players.name(*STARS[team][0].split("-"))] if (team := game[f"{side}_team_id"]) in STARS
                             else []} for side in ("home", "away")}}), now - timedelta(minutes=30))
    save(Change(SOURCE, odds_step.CHECKED, {
        "passed": True, "at_utc": utc_text(now - timedelta(days=9)), "lines": ["Fictional check for the Demo"], "markets": {},
        "books": list(BOOKS[:2]), "plan": dict.fromkeys(BOOKS, odds_step.ALLOWED) | {"sts.pl": odds_step.REFUSED}, "calls": 7}),
        now - timedelta(days=9))
    for name, value in ((pregame.BOOK, BOOKS[0]), (pregame.FURTHER, BOOKS[1]), (pregame.TAXED, ["Fortuna", "Superbet"]),
                        (pregame.UNTAXED, ["Betbook"])):
        save(Change(SETTING, name, {"value": value}), now - timedelta(days=9))
    for game in games:
        at = now - timedelta(minutes=50)
        for market, (line, first, second) in SAVED[game["fixture_id"]].items():
            save(market_values.own_change(found, game, market, line, first, second,
                                          {"source": odds_source.SOURCE, "book": BOOKS[0], "at_utc": market_store.text(at)}), at)
    for game in games:
        typed = now - timedelta(minutes=12)
        for market, (line, first, second) in MINE[game["fixture_id"]].items():
            save(market_values.own_change(found, game, market, line, first, second), typed)
        for market, (line, books) in MARKET[game["fixture_id"]].items():
            save(market_values.other_change(found, game, market, line, books, MINE[game["fixture_id"]][market][0], typed,
                                            now=typed + timedelta(minutes=2)), typed + timedelta(minutes=2))
    assert {entry.kind for entry in found} == {ROSTER, FACTS, OWN, OTHER, SOURCE, SETTING}
    return found


def fetched(games: Sequence[Mapping], now: datetime) -> list[Row]:
    """Two fetches of the evening, 50 and 4 minutes ago. At the second one my bookmaker has moved a line of the first game."""
    found = []
    for minutes in (50, 4):
        at = now - timedelta(minutes=minutes)
        for place, book in enumerate(BOOKS):
            for game in games:
                lines = {market: [[*prices[place], 1, 6 + place]] for market, prices in FETCHED[game["fixture_id"]].items()}
                if minutes == 50 and place == 0:
                    lines |= {market: [[*prices, 1, 9]] for market, prices in SAVED[game["fixture_id"]].items()}
                found.append(Row(LINES, str(game["game_date"]), at, book, market_store.game_key(game), lines))
            found.append(Row(FETCH, str(game["game_date"]), at, book, "", {"games": len(games), "problem": ""}))
    return found


def _score(draw: random.Random, total: int, home_wins: bool) -> tuple[int, int]:
    margin = draw.randrange(1, 22)
    margin += (total - margin) % 2
    high, low = (total + margin) // 2, (total - margin) // 2
    return (high, low) if home_wins else (low, high)


def _records(finished: Sequence[Mapping]) -> tuple[list[rare.WinnerGame], list[rare.Case]]:
    """The winner test and the rare situations of the fictional season. ``finished`` holds games with a final total."""
    draw, games, found = random.Random(SEED), [], []
    for number, row in enumerate(finished):
        game, tipoff = {name: row[name] for name in market_store.IDENTITY}, datetime.fromisoformat(row["tipoff_utc"])
        book = min(0.86, max(0.12, draw.gauss(0.56, 0.17)))
        ours = min(0.92, max(0.08, book + draw.gauss(0, 0.06)))
        score = _score(draw, int(row["final_total"]), draw.random() < book)
        odds = (round(1 / book / MARGIN, 2), round(1 / (1 - book) / MARGIN, 2))
        reasons = () if draw.random() < 0.17 else (f"{game['home_team_id']}: absences not checked",)
        games.append(rare.WinnerGame(game, tipoff, *odds, ours, market_values.fair_chances(*odds)[0], reasons, score))
        for rule, market, unit in ((rare.R1, FULL, 1.6), (rare.R2, HANDICAP, 1.2)):
            if number % 11 != (3 if rule == rare.R1 else 7):
                continue
            line = float(row["line"]) if market == FULL else draw.randrange(-12, 13) + 0.5
            gap = draw.choice((-2.5, -2.0, -1.5, 1.5, 2.0, 2.5))
            side = market_values.SIDES[market][0 if (gap > 0) == (market == FULL) else 1]
            moved = round(2 * draw.gauss(0.3, unit)) / 2
            first = side == market_values.SIDES[market][0]
            closing = line + (moved if first == (market == FULL) else -moved)
            found.append(rare.Case(rule, game, tipoff, side, 1.85, True, line, line + gap,
                                   result=market_values.settle(market, side, line, *score),
                                   closings=((tipoff + timedelta(hours=14), moved, "demo"),), closing=closing))
        for home in (True, False):
            chance, implied, price = games[-1].side(home)
            if price >= rare.LONG_ODDS and 1 / chance <= rare.FAIR_ODDS:
                found.append(rare.Case(rare.R3, game, tipoff, "HOME" if home else "AWAY", price, False, fair_odds=1 / chance,
                                       result=market_values.settle(WINNER, "HOME" if home else "AWAY", None, *score),
                                       closings=((tipoff + timedelta(hours=14), round(draw.gauss(0, 2), 2), "demo"),),
                                       closing=100 * implied))
    return games, found


def write(data_dir: Path, output: Path, *, teams: Sequence[str], tonight: Sequence[Mapping], finished: Sequence[Mapping],
          now: datetime) -> None:
    """The Demo's market file and the exports that belong to it. An existing file is never replaced."""
    path = market_store.store_path(data_dir)
    if not path.exists():
        market_store.create(path, entries(tonight, now))
        pregame_store.save(path, fetched(tonight, now))
    write_csv(output / season_players.PLAYERS_FILE, season_players.PLAYERS_COLUMNS, players(teams, "2026-01-16"))
    write_csv(output / season_players.AHEAD_FILE, season_players.AHEAD_COLUMNS, [
        {"game_date": day, "games": count, "as_of_utc": utc_text(now)} for day, count in AHEAD])
    games, found = _records(finished)
    write_csv(output / rare.CASES_FILE, rare.CASES_COLUMNS, rare.case_rows(found))
    write_csv(output / rare.SUMMARY_FILE, rare.SUMMARY_COLUMNS, rare.summary_rows(found, now))
    write_csv(output / rare.WINNER_FILE, rare.WINNER_COLUMNS, rare.winner_rows(games))
    write_csv(output / rare.WINNER_SUMMARY_FILE, rare.WINNER_SUMMARY_COLUMNS, rare.winner_summary(games, now))

