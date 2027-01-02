"""The odds history study: the gap to Pinnacle and our Q1 model on real price histories (docs/ODDS_HISTORY_PROTOCOL.md).

    python -m nba_win_estimator.odds_history_study --period first --cache <private cache> --data-dir <private copy> --output <folder>

``first`` scores the first periods, ``second`` the confirmation, once: a result that exists is never computed again.
``all`` adds the descriptions over both. The output holds sums over many games and no price. Nothing is fetched, and nothing
of the program is changed.
"""

import argparse
import json
import math
import os
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from datetime import date, datetime, timedelta
from functools import partial
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

from . import odds_history_gap as gap
from .app.proposal import KEEPS, TAX_12
from .app.real_chance import EVEN, GROUP, MIN_GAP
from .line_value import Q1_TEAM, Q1_TOTAL, LineValue
from .line_value import SETTING_FILE as VALUES_FILE
from .line_value import load as load_values
from .market_history_metrics import holm
from .odds_history import (
    GameHistory,
    Ladder,
    cached,
    fair_over,
    in_repository,
    read_cache,
)
from .odds_history_gap import LOOKS, PINNACLE, SMALL

TRIALS, SEED, WEEK, LEAST_UNITS = 2000, 2027, 7, 8
PERIODS = {  # NBA dates of H1 and of H2.
    "first": ((date(2026, 10, 1), date(2026, 11, 30)), (date(2026, 2, 1), date(2026, 6, 30))),
    "second": ((date(2026, 12, 1), date(2026, 12, 31)), (date(2026, 10, 1), date(2026, 12, 31))),
    "all": ((date(2026, 10, 1), date(2026, 12, 31)), (date(2026, 2, 1), date(2026, 12, 31))),
}
LEAST_BETS = 30
LEAST_SHOWN = 10  # Bets. The mean of a few would give away a price.
USELESS = 0.25  # An agreed limit: a weight below this is too small to be of use.
SHARES = {"1/3 (today)": 1 / 3, "1/2": 1 / 2, "2/3": 2 / 3, "1": 1.0}
SIZES = (0.5, 1.0, 1.5)
WARSAW = ZoneInfo("Europe/Warsaw")
Q1_MARKETS = ("q1_total", "q1_home", "q1_away")
MINUTE, WINDOW, LONGEST = 60.0, 10, 60  # Of description 1, the last two in minutes.


# --- Statistics ------------------------------------------------------------------------------------------------


def ratio(days: Sequence[date], top: np.ndarray, bottom: np.ndarray | None = None) -> dict:
    """Sum of ``top`` over sum of ``bottom`` (a mean without it) with the wider of two intervals and the larger p.

    NBA dates and blocks of seven days are resampled as a whole. A unit needs at least eight members.
    """
    top = np.asarray(top, dtype=float)
    bottom = np.ones(len(top)) if bottom is None else np.asarray(bottom, dtype=float)
    found = {"n": len(top), "dates": len(set(days)), "value": None, "low": None, "high": None, "p": None}
    if not len(top) or abs(bottom.sum()) < 1e-12:
        return found
    found["value"] = float(top.sum() / bottom.sum())
    for length in (1, WEEK):
        units, place = np.unique([day.toordinal() // length for day in days], return_inverse=True)
        if len(units) < LEAST_UNITS:
            continue
        tops, bottoms = (np.bincount(place, weights=values, minlength=len(units)) for values in (top, bottom))
        drawn = np.random.default_rng(SEED).integers(len(units), size=(TRIALS, len(units)))
        with np.errstate(divide="ignore", invalid="ignore"):
            values = tops[drawn].sum(axis=1) / bottoms[drawn].sum(axis=1)
        values = values[np.isfinite(values)]
        low, high = np.quantile(values, [0.025, 0.975]).tolist()
        p = float(min(1.0, max(2 * min(np.mean(values <= 0), np.mean(values >= 0)), 1 / len(values))))
        if found["low"] is None or high - low > found["high"] - found["low"]:
            found["low"], found["high"] = low, high
        found["p"] = max(p, found["p"] or 0.0)
    return found


# --- One game: prices only, no result --------------------------------------------------------------------------


def chance_at_close(ladder: Ladder | None, cut: float, line: float, value: LineValue) -> float:
    """The bookmaker's chance of over at ``line`` when it closed; NaN without a close."""
    quotes = ladder and ladder.closing(cut)
    if not quotes:
        return math.nan
    other, first, second = quotes.at(quotes.nearest(np.asarray([line])))
    return float(fair_over(first, second)[0] + value.d * (other[0] - line))


def fair_line(ladder: Ladder, moments: np.ndarray, value: LineValue) -> np.ndarray:
    """The line at which the bookmaker would give both sides one half."""
    quotes = ladder.quotes(moments)
    line, first, second = quotes.at(quotes.main)
    return line + (fair_over(first, second) - EVEN) / value.d


def bet_row(history: GameHistory, bet: gap.Bet, value: LineValue) -> dict:
    """A bet with Pinnacle's chance of its side at the close, without a price."""
    over = chance_at_close(history.books[PINNACLE][bet.market], history.cut, bet.line, value)
    return {"game": bet.game, "day": history.game.day, "book": bet.book, "market": bet.market, "look": bet.look, "over": bet.over,
            "line": bet.line, "odds": bet.odds, "gap": bet.gap, "chance": bet.chance, "p_mine": bet.p_mine,
            "close": over if bet.over else 1 - over, "after_large": bet.after_large}


def variants(history: GameHistory, values: Mapping[str, LineValue]) -> list[dict]:
    """The bets of the rule and of its looser versions."""
    found = []
    for book, market, value in gap.each_market(history, values):
        looks = gap.view_of(history, book, market, value, gap.look_moments(history))
        always = gap.view_all_the_time(history, book, market, value)
        lines = gap.views_of_every_line(history, book, market, value)
        for name, share in SHARES.items():
            for large in (gap.LEAVE_OUT, gap.STAYS):
                ways = {"looks": gap.first_bet(gap.bets_at_looks(looks, large=large, share=share)),
                        "any time": gap.bet_any_time(always, large=large, share=share),
                        "any line": gap.first_bet(gap.bets_on_any_line(lines, large=large, share=share))}
                found += [{"share": name, "large": large, "way": way, **bet_row(history, bet, value)} for way, bet in ways.items() if bet]
    return found


def gap_rows(history: GameHistory, values: Mapping[str, LineValue]) -> list[dict]:
    """My main line beside Pinnacle at every look, where both stand at the close, and how long the gap lives."""
    found = []
    for book, market, value in gap.each_market(history, values):
        mine, pinnacle = history.books[book][market], history.books.get(PINNACLE, {}).get(market)
        if pinnacle is None:
            continue
        seen = gap.compare(mine, pinnacle, market, value, history.cut - np.asarray(list(LOOKS.values())))
        for place, (look, left) in enumerate(LOOKS.items()):
            if not np.isfinite(seen.gap[place]):
                continue
            line, over = float(seen.line[place]), bool(seen.over[place])
            size = abs(float(seen.gap[place]))
            found.append({
                "game": history.game.id, "day": history.game.day, "book": book, "market": market, "look": look, "line": line, "over": over,
                "gap": float(seen.gap[place]), "near": bool(seen.near[place]), "large": bool(seen.large[place]),
                "odds": float(seen.odds[place]), "p_mine": float(seen.p_mine[place]), "p_pinnacle": float(seen.p_other[place]),
                "mine_close": chance_at_close(mine, history.cut, line, value),
                "pinnacle_close": chance_at_close(pinnacle, history.cut, line, value),
                "lives": {size_: life(mine, pinnacle, market, value, history.cut, left, line, over, size_)
                          for size_ in SIZES if size >= size_ - SMALL}})
    return found


def life(mine: Ladder, pinnacle: Ladder, market: str, value: LineValue, cut: float, left: float, line: float, over: bool,
         size: float) -> tuple[float, bool]:
    """Seconds until a gap on this line falls below ``size``, and whether that was before the start.

    A spell in which the line is closed or Pinnacle shows nothing ends the gap only when it lasts five minutes or longer.
    """
    start = cut - left
    moments = np.union1d(mine.moments, pinnacle.moments)
    moments = moments[(moments > start) & (moments < cut)]
    later = gap.compare(mine, pinnacle, market, value, moments, np.full(len(moments), line))
    with np.errstate(invalid="ignore"):
        below = (later.gap if over else -later.gap) < size - SMALL
    known = np.isfinite(later.gap)
    compared = np.append(moments[known], cut)
    shut = ~known & (compared[np.searchsorted(compared, moments)] - moments >= gap.DELAY)  # Until it can be compared again.
    ended = np.flatnonzero(below | shut)
    return (float(moments[ended[0]] - start), True) if len(ended) else (left, False)


def half_hours(day: date) -> list[tuple[str, float]]:
    """Every half hour on a Polish clock, from noon of the NBA date to five in the morning."""
    noon = datetime(day.year, day.month, day.day, 12, tzinfo=WARSAW)
    moments = [noon + timedelta(minutes=30 * step) for step in range(35)]  # Of the clock on the wall, also when it is changed.
    return [(f"{moment:%H:%M}", moment.timestamp()) for moment in moments]


def clock_rows(history: GameHistory, values: Mapping[str, LineValue]) -> list[dict]:
    """The gaps of a game at each half hour of Polish time at which a bet was still possible."""
    times = [(name, moment) for name, moment in half_hours(history.game.day) if moment + gap.DELAY < history.cut]
    found = []
    for book, market, value in gap.each_market(history, values):
        mine, pinnacle = history.books[book][market], history.books.get(PINNACLE, {}).get(market)
        if pinnacle is None or not times:
            continue
        seen = gap.compare(mine, pinnacle, market, value, np.asarray([moment for _, moment in times]))
        whole = seen.pays(1.0)
        found += [{"day": history.game.day, "book": book, "market": market, "time": name, "gap": abs(float(seen.gap[place])),
                   "whole": bool(whole[place])} for place, (name, _) in enumerate(times) if np.isfinite(seen.gap[place])]
    return found


def move_rows(history: GameHistory, values: Mapping[str, LineValue]) -> list[dict]:
    """Who follows whom after a move of half a point within ten minutes."""
    moments = history.cut - np.arange(LOOKS["12 h"], 0, -MINUTE)
    found = []
    for book, market, value in gap.each_market(history, values):
        pinnacle = history.books.get(PINNACLE, {}).get(market)
        if pinnacle is None:
            continue
        lines = {PINNACLE: fair_line(pinnacle, moments, value), book: fair_line(history.books[book][market], moments, value)}
        for leader, follower in ((PINNACLE, book), (book, PINNACLE)):
            found += [{"day": history.game.day, "book": book, "market": market, "pinnacle_leads": leader == PINNACLE,
                       "before": (history.cut - moments[place]) / 3600, "after": after}
                      for place, after in follows(lines[leader], lines[follower])]
    return found


def follows(leader: np.ndarray, follower: np.ndarray) -> list[tuple[int, float | str]]:
    """The minutes at which ``leader`` had moved, and after how many more ``follower`` had gone half of it: a number, or
    "already", "never" within an hour, "closed" when it has no line at the end of that hour, "start" when the game began first."""
    found, last = [], -WINDOW
    for place in range(WINDOW, len(leader)):
        move = leader[place] - leader[place - WINDOW]
        if not abs(move) >= MIN_GAP - SMALL or place - last < WINDOW:
            continue
        last = place
        gone = (follower[place - WINDOW:place + LONGEST + 1] - follower[place - WINDOW]) * np.sign(move)
        if not (np.isfinite(gone[0]) and np.isfinite(gone[WINDOW])):
            continue
        if gone[WINDOW] >= MIN_GAP / 2 - SMALL:
            found.append((place, "already"))
            continue
        with np.errstate(invalid="ignore"):
            reached = np.flatnonzero(gone[WINDOW + 1:] >= abs(move) / 2 - SMALL)
        whole = len(gone) == WINDOW + LONGEST + 1
        found.append((place, float(reached[0] + 1) if len(reached) else "start" if not whole else "never" if np.isfinite(gone[-1]) else "closed"))
    return found


def q1_lines(history: GameHistory, values: Mapping[str, LineValue]) -> dict:
    """Pinnacle's closing Q1 lines and my bookmakers' lines one hour before the start, for our model."""
    pinnacle, found = history.books.get(PINNACLE, {}), {"close": {}, "mine": {}}
    for market in Q1_MARKETS:
        value = values[GROUP[market]]
        quotes = pinnacle[market].closing(history.cut) if market in pinnacle else None
        if quotes:
            line, first, second = (float(one[0]) for one in quotes.at(quotes.main))
            found["close"][market] = {"line": line, "first": first, "second": second,
                                      "fair": line + (float(fair_over(np.float64(first), np.float64(second))) - EVEN) / value.d}
        for book in gap.OWN:
            ladder = history.books.get(book, {}).get(market)
            if ladder is None:
                continue
            quotes = ladder.quotes(np.asarray([history.cut - LOOKS["1 h"]]))
            line, first, second = (float(one[0]) for one in quotes.at(quotes.main))
            if math.isfinite(line):
                found["mine"][book, market] = {"line": line, "first": first, "second": second,
                                               "close": chance_at_close(pinnacle.get(market), history.cut, line, value)}
    return found


def read_game(path: Path, *, gaps: bool) -> dict:
    """Everything of one game that needs its prices, before any result is known here."""
    history, values = read_cache(path), load_values()
    body = {"day": history.game.day, "home": history.game.home, "away": history.game.away, "id": history.game.id,
            "q1": q1_lines(history, values)}
    if gaps:
        body |= {"bets": variants(history, values), "gaps": gap_rows(history, values), "clock": clock_rows(history, values),
                 "moves": move_rows(history, values)}
    return body


# --- With results ----------------------------------------------------------------------------------------------


def profit(points: float | None, line: float, over: bool, odds: float, keeps: float = 1.0) -> float:
    """Of one stake; 0 for a refund, NaN without a result. With tax only ``keeps`` of the stake is played."""
    if points is None:
        return math.nan
    return 0.0 if points == line else odds * keeps - 1 if (points > line) == over else -1.0


def scored(rows: Iterable[dict], actual: Mapping[str, Callable[[str], float | None]]) -> list[dict]:
    """Rows with a bet settled by the points of their game."""
    found = []
    for row in rows:
        points = actual[row["game"]](row["market"]) if row["game"] in actual else None
        found.append({**row, "points": points, "profit": profit(points, row["line"], row["over"], row["odds"]),
                      "taxed": profit(points, row["line"], row["over"], row["odds"], KEEPS[TAX_12])})
    return found


def _column(rows: Sequence[Mapping], value: Callable[[Mapping], float]) -> tuple[list[date], np.ndarray]:
    values = np.asarray([value(row) for row in rows], dtype=float)
    known = np.isfinite(values)
    return [row["day"] for row, keep in zip(rows, known, strict=True) if keep], values[known]


def bets_table(rows: Sequence[Mapping]) -> dict:
    """Bets with the main measure, the gain over my bookmaker's own chance, and the real result. Few bets are only counted."""
    settled = [row for row in rows if math.isfinite(row["profit"])]

    def mean(value: Callable[[Mapping], float]) -> dict:
        days, values = _column(rows, value)
        return ratio(days, values) if len(values) >= LEAST_SHOWN else {**ratio([], values[:0]), "n": len(values), "dates": len(set(days))}

    return {"bets": len(rows), "games": len({row["game"] for row in rows}),
            "above_need": mean(lambda row: row["close"] - 1 / row["odds"]),
            "above_need_taxed": mean(lambda row: row["close"] - 1 / (row["odds"] * KEEPS[TAX_12])),
            "above_mine": mean(lambda row: row["close"] - row["p_mine"]),
            "settled": len(settled), "won": sum(row["profit"] > 0 for row in settled), "refunded": sum(row["profit"] == 0 for row in settled),
            "return": mean(lambda row: row["profit"]), "return_taxed": mean(lambda row: row["taxed"])}


def h1(rows: Sequence[Mapping]) -> dict:
    """The rule of today: both bookmakers and all markets together, each of them apart as a description."""
    rule = [row for row in rows if row["share"] == "1/3 (today)" and row["large"] == gap.LEAVE_OUT and row["way"] == "looks"]
    found = bets_table(rule)
    tested = found["above_need"]["n"] >= LEAST_BETS and found["above_need"]["p"] is not None  # Bets with a close, on enough dates.
    return {**found, "tested": tested, "p": found["above_need"]["p"] if tested else 1.0, "after_large": sum(row["after_large"] for row in rule),
            "by": {f"{book}, {market}": sum((row["book"], row["market"]) == (book, market) for row in rule)
                   for book in gap.OWN for market in GROUP},
            "any_time": sum(row["share"] == "1/3 (today)" and row["large"] == gap.LEAVE_OUT and row["way"] == "any time" for row in rows)}


def exploration(rows: Sequence[Mapping]) -> list[dict]:
    groups = defaultdict(list)
    for row in rows:
        groups[row["share"], row["large"], row["way"]].append(row)
        groups[row["share"], row["large"], row["way"], row["book"]].append(row)
    return [{"share": key[0], "large": key[1], "way": key[2], "book": key[3] if len(key) > 3 else "both", **bets_table(groups[key])}
            for key in sorted(groups, key=lambda key: (key[2], key[1], list(SHARES).index(key[0]), key[3:]))]


def gaps_table(rows: Sequence[Mapping], values: Mapping[str, LineValue]) -> dict:
    """How often a gap exists, how long it lives, and who closes it."""
    often, lives, closes = [], [], []
    for book in gap.OWN:
        for market in GROUP:
            for look in LOOKS:
                mine = [row for row in rows if (row["book"], row["market"], row["look"]) == (book, market, look)]
                often.append({"book": book, "market": market, "look": look, "compared": len(mine),
                              **{f"{size:g}": sum(abs(row["gap"]) >= size - SMALL for row in mine) for size in SIZES}})
    for size in SIZES:
        for look in LOOKS:
            spans = [row["lives"][size] for row in rows if row["look"] == look and size in row["lives"]]
            minutes = sorted(seconds / 60 for seconds, _ in spans)
            lives.append({"size": size, "look": look, "gaps": len(spans), "until_start": sum(not ended for _, ended in spans),
                          "median_minutes": float(np.median(minutes)) if minutes else None,
                          "shorter_than_5": sum(ended and seconds < gap.DELAY for seconds, ended in spans)})

    def shares(name: str, chosen: Sequence[Mapping]) -> dict:
        known = [row for row in chosen if math.isfinite(row["mine_close"]) and math.isfinite(row["pinnacle_close"])]
        days, size = [row["day"] for row in known], np.asarray([row["gap"] for row in known])
        d = np.asarray([values[GROUP[row["market"]]].d for row in known])
        mine = np.asarray([row["mine_close"] - row["p_mine"] for row in known]) / d
        pinnacle = np.asarray([row["p_pinnacle"] - row["pinnacle_close"] for row in known]) / d
        real = [row for row in chosen if row["points"] is not None]
        size_real = np.asarray([row["gap"] for row in real])
        fair = np.asarray([row["line"] + (row["p_mine"] - EVEN) / values[GROUP[row["market"]]].d for row in real])
        points = np.asarray([row["points"] for row in real], dtype=float)
        scale = np.asarray([values[GROUP[row["market"]]].d for row in real])  # A point of a full game says less.
        return {"group": name, "gaps": len(chosen), "mine": ratio(days, size * mine * d ** 2, (size * d) ** 2),
                "pinnacle": ratio(days, size * pinnacle * d ** 2, (size * d) ** 2),
                "real": ratio([row["day"] for row in real], size_real * (points - fair) * scale ** 2, (size_real * scale) ** 2)}

    large = [row for row in rows if abs(row["gap"]) >= MIN_GAP - SMALL and row["near"]]
    closes.append(shares("all looks", large))
    closes += [shares(f"look {look}", [row for row in large if row["look"] == look]) for look in LOOKS]
    closes += [shares(name, [row for row in large if row["book"] == book]) for book, name in gap.OWN.items()]
    closes += [shares(market, [row for row in large if row["market"] == market]) for market in GROUP]
    return {"often": often, "lives": lives, "closes": closes}


def clock_table(rows: Sequence[Mapping]) -> list[dict]:
    """Gaps per evening at each half hour of Polish time."""
    evenings = {book: len({row["day"] for row in rows if row["book"] == book}) for book in gap.OWN}
    found = []
    for book in gap.OWN:
        for name, _ in half_hours(date(2026, 11, 10)):
            mine = [row for row in rows if (row["book"], row["time"]) == (book, name)]
            found.append({"book": book, "time": name, "evenings": evenings[book], "compared": len(mine),
                          **{f"{size:g}": sum(row["gap"] >= size - SMALL for row in mine) for size in SIZES},
                          "whole": sum(row["whole"] for row in mine)})
    return found


def moves_table(rows: Sequence[Mapping]) -> list[dict]:
    bands = {"12 to 6 h": (6, 12), "6 to 3 h": (3, 6), "3 to 1 h": (1, 3), "last hour": (0, 1)}
    groups = {("all", "all", "all"): rows}
    groups |= {(book, "all", "all"): [row for row in rows if row["book"] == book] for book in gap.OWN}
    groups |= {(book, market, "all"): [row for row in rows if (row["book"], row["market"]) == (book, market)]
               for book in gap.OWN for market in GROUP}
    groups |= {(book, "all", name): [row for row in rows if row["book"] == book and low < row["before"] <= high]
               for book in gap.OWN for name, (low, high) in bands.items()}
    found = []
    for (book, market, band), chosen in groups.items():
        for leads in (True, False):
            after = [row["after"] for row in chosen if row["pinnacle_leads"] == leads]
            times = [value for value in after if not isinstance(value, str)]
            found.append({"book": book, "market": market, "before": band, "first": "Pinnacle" if leads else "my bookmaker",
                          "moves": len(after), **{name: after.count(name) for name in ("already", "never", "closed", "start")},
                          **{f"within_{limit}": sum(value <= limit for value in times) for limit in (5, 15, 30, 60)},
                          "median_minutes": float(np.median(times)) if times else None})
    return found


# --- H2 and the grades -----------------------------------------------------------------------------------------


def spreads() -> dict[str, float]:
    """The standard deviation of the points around a line by market, from ``line_value.json``."""
    groups = json.loads(VALUES_FILE.read_text(encoding="utf-8"))["groups"]
    return {market: groups[Q1_TOTAL if market == "q1_total" else Q1_TEAM]["measured"]["sd"] for market in Q1_MARKETS}


def weight(rows: Sequence[Mapping], markets: Sequence[str], name: str = "forecast", *, level: bool = True) -> dict:
    """``w`` in points - line = w x (forecast - line), each market divided by the spread of its errors. A game is in with every market it has.

    Without ``level`` the mean of both sides is taken out of each market, so that a level that was wrong for months says nothing.
    """
    sd, days, tops, bottoms = spreads(), [], [], []
    for market in markets:
        mine = [row for row in rows if row["market"] == market]
        x, y = (np.asarray([row[key] - row["fair"] for row in mine]) / sd[market] for key in (name, "points"))
        if not level and mine:
            x, y = x - x.mean(), y - y.mean()
        days += [row["day"] for row in mine]
        tops.append(x * y)
        bottoms.append(x * x)
    return ratio(days, np.concatenate(tops), np.concatenate(bottoms))


def priced(pool: ProcessPoolExecutor, workers: int, games: Iterable[Mapping], rows: Sequence) -> dict[tuple, dict]:
    """Our forecast and grade for every line of the games by game, market and line, worked out in parallel."""
    from .odds_history_model import price_lines

    places = {(row.day, row.home, row.away): place for place, row in enumerate(rows)}
    jobs = {}
    for game in games:
        place = places.get((game["day"], game["home"], game["away"]))
        if place is not None:
            lines = [*((market, one["line"]) for market, one in game["q1"]["close"].items()),
                     *((market, one["line"]) for (_, market), one in game["q1"]["mine"].items())]
            jobs |= {(game["id"], market, line): (place, market, line) for market, line in lines}
    keys = sorted(jobs, key=lambda key: rows[jobs[key][0]].day)  # A date in one process: its level is found once.
    size = max(1, math.ceil(len(keys) / workers))
    parts = [keys[start:start + size] for start in range(0, len(keys), size)]
    found = [pool.submit(price_lines, rows, [jobs[key] for key in part]) for part in parts]
    return {key: one for part, job in zip(parts, found, strict=True) for key, one in zip(part, job.result(), strict=True)}


def q1_rows(games: Iterable[Mapping], ours: Mapping[tuple, object], prices: Mapping[tuple, Mapping]) -> list[dict]:
    """Our forecast beside Pinnacle's closing fair line, one row per game and market."""
    found = []
    for game in games:
        row = ours.get((game["day"], game["home"], game["away"]))
        for market, close in game["q1"]["close"].items() if row else ():
            points = row.actual(market)
            if points is None:
                continue
            price = prices[game["id"], market, close["line"]]
            found.append({"game": game["id"], "day": game["day"], "market": market, "regular": row.regular, "stage": row.stage,
                          "fair": close["fair"], "points": points, "forecast": price["forecast"]["b0"],
                          "offsets": price["forecast"]["b0_offsets"], "plain": row.points["b0"][market], "grades": price["grade"],
                          "line": close["line"], "first": close["first"], "second": close["second"]})
    return found


def h2(rows: Sequence[Mapping]) -> dict:
    """The test, each market and version apart, and the errors of the forecast and of the line."""
    def part(chosen: Sequence[Mapping]) -> dict:
        names = {"all three": Q1_MARKETS, **{market: (market,) for market in Q1_MARKETS}}
        errors = {}
        for market in Q1_MARKETS:
            mine = [row for row in chosen if row["market"] == market]
            errors[market] = {"games": len(mine), "line": ratio(*_column(mine, lambda row: abs(row["points"] - row["fair"])))["value"],
                              **{name: {"error": ratio(*_column(mine, lambda row, name=name: abs(row["points"] - row[name])))["value"],
                                        "against_line": ratio(*_column(mine, lambda row, name=name: abs(row["points"] - row[name])
                                                                       - abs(row["points"] - row["fair"])))}
                                 for name in ("forecast", "offsets")},
                              "line_bias": ratio(*_column(mine, lambda row: row["points"] - row["fair"])),
                              "bias": ratio(*_column(mine, lambda row: row["points"] - row["forecast"]))}
        return {"weights": {name: {**{label: weight(chosen, markets, label) for label in ("forecast", "offsets", "plain")},
                                   "without_level": weight(chosen, markets, level=False)} for name, markets in names.items()}, "errors": errors}

    regular = [row for row in rows if row["regular"]]
    playoffs = [row for row in rows if row["stage"] in ("play_in", "playoffs")]
    return {"regular": part(regular), "playoffs": part(playoffs) if playoffs else None}


def grades(games: Iterable[Mapping], ours: Mapping[tuple, object], prices: Mapping[tuple, Mapping], closing: Sequence[Mapping]) -> list[dict]:
    """Our grades on Pinnacle's closing lines and on my bookmakers' lines one hour before the start, at the real odds."""
    found: dict[tuple, list[dict]] = defaultdict(list)

    def add(where: str, variant: str, market: str, grade: tuple[str, str], row: Mapping, close: float) -> None:
        tier, side = grade
        if not tier:
            return
        over = side == "OVER"
        odds = row["first"] if over else row["second"]
        entry = {"game": row["game"], "day": row["day"], "odds": odds, "profit": profit(row["points"], row["line"], over, odds),
                 "taxed": profit(row["points"], row["line"], over, odds, KEEPS[TAX_12]), "close": close if over else 1 - close,
                 "p_mine": float(fair_over(np.float64(row["first"]), np.float64(row["second"]))) if over else
                 1 - float(fair_over(np.float64(row["first"]), np.float64(row["second"])))}
        for name in {tier, "A+B" if tier in "AB" else tier}:
            for group in ("all", market):
                found[where, variant, name, group].append(entry)

    for row in closing:
        if row["regular"]:
            for variant, grade in row["grades"].items():
                add("Pinnacle at the close", variant, row["market"], grade, row, math.nan)
    for game in games:
        row = ours.get((game["day"], game["home"], game["away"]))
        for (book, market), line in game["q1"]["mine"].items() if row and row.regular and row.q1 else ():
            entry = {**line, "game": game["id"], "day": game["day"], "points": row.actual(market)}
            for variant, grade in prices[game["id"], market, line["line"]]["grade"].items():
                add(f"{gap.OWN[book]}, 1 h before", variant, market, grade, entry, line["close"])
    return [{"lines_of": key[0], "variant": key[1], "grade": key[2], "market": key[3], **bets_table(rows)}
            for key, rows in sorted(found.items())]


# --- A run -----------------------------------------------------------------------------------------------------


def verdicts(first: Mapping, second: Mapping) -> dict:
    """The two decisions of the protocol, with the p of both corrected together."""
    gaps = [part["h1"] for part in (first, second)]
    weights = [part["h2"]["regular"]["weights"]["all three"]["forecast"] for part in (first, second)]
    p = [gaps[1]["p"], 1.0 if weights[1]["p"] is None else weights[1]["p"]]  # Without an interval nothing is shown.
    corrected = holm(p)

    def say(yes: bool, no: bool) -> str:
        return "yes" if yes else "no" if no else "not known"

    tested, limit = gaps[1]["tested"], weights[1]["high"]
    above, added = (all((part or 0.0) > 0 for part in values) for values in (
        [part["above_need"]["value"] for part in gaps], [part["value"] for part in weights]))
    return {"h1": {"p": p[0], "holm": corrected[0], "tested": tested,
                   "answer": say(tested and above and corrected[0] < 0.05, tested and (gaps[1]["above_need"]["high"] or 0.0) < 0)},
            "h2": {"p": p[1], "holm": corrected[1], "weights": [part["value"] for part in weights],
                   "answer": say(added and corrected[1] < 0.05, limit is not None and limit < USELESS)}}


def run(period: str, cache: Path, data_dir: Path, output: Path, workers: int, load: Callable | None = None) -> Path:
    from .odds_history_model import load_rows

    target = output / f"{period}.json"
    if target.exists():
        raise FileExistsError(f"{target} exists: a period is scored once")
    earlier = {"first": (), "second": ("first",), "all": ("first", "second")}[period]
    if any(not (output / f"{name}.json").exists() for name in earlier):
        raise ValueError("Score the first period before the second, and both before all together")
    if in_repository(output):
        raise ValueError("Write the results outside a repository")
    (h1_from, h1_to), (h2_from, h2_to) = PERIODS[period]
    paths = cached(cache, min(h1_from, h2_from), max(h1_to, h2_to))
    wanted = {path for path in cached(cache, h1_from, h1_to)}
    with ProcessPoolExecutor(workers) as pool:
        ours = pool.submit(load or load_rows, data_dir)
        games = [job.result() for job in [pool.submit(partial(read_game, gaps=path in wanted), path) for path in paths]]
        rows = ours.result()
        later = [game for game in games if h2_from <= game["day"] <= h2_to]
        prices = priced(pool, workers, later, rows)
    by_game = {(row.day, row.home, row.away): row for row in rows}
    actual = {game["id"]: by_game[key].actual for game in games if (key := (game["day"], game["home"], game["away"])) in by_game}
    autumn = [game for game in games if "bets" in game]
    values = load_values()
    bets, gaps = (scored([row for game in autumn for row in game[name]], actual) for name in ("bets", "gaps"))
    closing = q1_rows(later, by_game, prices)
    found = {
        "period": period, "h1_games": len(autumn), "h1_games_with_result": sum(game["id"] in actual for game in autumn),
        "h1": h1(bets), "exploration": exploration(bets), "gaps": gaps_table(gaps, values),
        "clock": clock_table([row for game in autumn for row in game["clock"]]),
        "moves": moves_table([row for game in autumn for row in game["moves"]]),
        "h2_games": len({row["game"] for row in closing if row["regular"]}), "h2_with_line": sum(bool(game["q1"]["close"]) for game in later),
        "h2_without_forecast": sum((game["day"], game["home"], game["away"]) not in by_game for game in later if game["q1"]["close"]),
        "h2": h2(closing), "grades": grades(later, by_game, prices, closing)}
    if period == "second":
        found["verdicts"] = verdicts(json.loads((output / "first.json").read_text(encoding="utf-8")), found)
    output.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8") as file:
        json.dump(found, file, indent=1)
    return target


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--period", choices=tuple(PERIODS), required=True)
    for name in ("--cache", "--data-dir", "--output"):
        parser.add_argument(name, type=Path, required=True)
    parser.add_argument("--workers", type=int, default=min(6, os.cpu_count() or 1))
    args = parser.parse_args(argv)
    print(run(args.period, args.cache, args.data_dir, args.output, args.workers))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
