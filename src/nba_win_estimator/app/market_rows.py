"""What Today and Summary show beside the stored prices: my own odds, the winner test, the line radar and the reasons.

Every value here is derived when the page is drawn. No stored forecast, price, signal or grade is changed. It does not
import Streamlit.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime

from .. import game_notes, market_values, pregame, rare, roster
from ..game_notes import Side
from ..market_store import IDENTITY, OWN, Entry
from ..market_values import FULL, HANDICAP, SIDES, Gap, Own, Values
from ..odds_source import REFERENCE_NAME
from ..player_status import WITHDRAWN
from .summary import Line, _poland
from .today_rows import NO_VALUE, number, signed_ev

TEAM_SIDES = ("away", "home")
Q1_OF = {"total": "q1_total", "home": "q1_home", "away": "q1_away"}
SMALL = market_values.SMALL


def tipoff_of(game: Mapping) -> datetime | None:
    return _poland(game["tipoff_pl"]) if game.get("tipoff_pl") else None


def identity(game: Mapping) -> dict:
    return {name: game.get(name) for name in IDENTITY}


def values_of(entries: Iterable[Entry], game: Mapping) -> Values:
    """What was typed for a game before its tipoff."""
    prefix = "|".join(str(game.get(name) or "") for name in IDENTITY) + "|"
    return market_values.read_values(market_values.before(
        (entry for entry in entries if entry.key.startswith(prefix)), tipoff_of(game)))


# --- My odds for a priced line ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MyPrice:
    """The odds that count for a pick, and the cautious EV of the stored signal at them."""

    odds: float
    typed: bool
    ev: float | None
    other_line: float | None = None  # The odds in the file were typed for another line than the priced one.

    @property
    def needed(self) -> float:
        return 1 / self.odds


def push_chance(line: float, side: str, p_over: float | None, ev: float | None, odds: float) -> float:
    """The chance of a push behind a stored price. Only a whole line can push; the EV holds it."""
    if p_over is None or ev is None or (2 * line) % 2:
        return 0.0
    push = 1 - (p_over * odds - ev) if side == "OVER" else ((1 - p_over) * odds - 1 - ev) / (odds - 1)
    return min(1.0, max(0.0, push))


def my_price(own: Own | None, line: float, side: str, *, default: float, stored_odds: float | None, p_over: float | None,
             ev: float | None, robust: float | None) -> MyPrice:
    """The stored chance of the pick, at my odds. A price without a cautious EV uses its plain one, as the page shows it."""
    stored, value = stored_odds or default, robust if robust is not None else ev
    fits = own is not None and own.line is not None and abs(own.line - line) < SMALL
    typed = own.odds(side) if fits else None
    odds = typed or stored
    other = own.line if own is not None and not fits and own.line is not None and own.odds(side) else None
    if value is None:
        return MyPrice(odds, typed is not None, None, other)
    push = push_chance(line, side, p_over, ev, stored)
    chance = (value + 1 - push) / stored
    return MyPrice(odds, typed is not None, chance * odds - (1 - push), other)


def price_cells(price: MyPrice | None) -> dict[str, str]:
    """The three cells beside a stored signal."""
    if price is None:
        return {"Your odds": "", "EV at your odds": "", "Wins needed": ""}
    note = "" if price.typed else f" (typed for {price.other_line:.1f})" if price.other_line is not None else " (default)"
    return {"Your odds": f"{price.odds:.2f}{note}", "EV at your odds": NO_VALUE if price.ev is None else signed_ev(price.ev),
            "Wins needed": f"{price.needed:.1%}"}


def odds_for_lines(lines: Iterable[Line], entries: Iterable[Entry]) -> tuple[dict[tuple, float], list[Line]]:
    """For My bets: my odds for the picked side of every line, and the lines with their usual odds.

    The usual odds are those both sides would have if they were equal, from a pair I typed for that very line; without a
    pair the stored default stays. Only odds that were typed before the tipoff count.
    """
    held: dict[str, list[Entry]] = {}
    for entry in entries:
        if entry.kind == OWN:
            held.setdefault("|".join(entry.key.split("|")[:4]), []).append(entry)
    mine, usual, read = {}, [], {}
    for line in lines:
        name = f"{line.fixture_id}|{line.game_date}|{line.away}|{line.home}"
        if name not in held:
            usual.append(line)
            continue
        if name not in read:
            read[name] = market_values.read_values(market_values.before(held[name], line.tipoff)).own
        own = read[name].get(f"{name}|{line.market}")
        if own is None or own.line is None or abs(own.line - line.line) >= SMALL:
            usual.append(line)
            continue
        if odds := own.odds(line.side):
            mine[line.key] = odds
        both = market_values.implied_sum(own.first, own.second)
        usual.append(replace(line, odds=2 / both) if both else line)
    return mine, usual


# --- The reasons -----------------------------------------------------------------------------------------------


def sides_of(game: Mapping, statuses: Mapping[tuple, Mapping[str, Iterable[Mapping]]], inputs: Iterable[Mapping],
             entries: Sequence[Entry]) -> dict[str, Side]:
    """What the journal knows of both teams before tipoff. ``inputs`` are the rows of the Q1 journal export.

    It is the same view as ``rare.journal_sides``, so the page and the paper record never disagree."""
    tipoff, held = tipoff_of(game), statuses.get(tuple(str(game.get(name) or "") for name in IDENTITY), {})
    newest = max((row for row in inputs if all(str(row.get(name)) == str(game.get(name)) for name in IDENTITY)
                  and row.get("late") != "Yes"), key=lambda row: int(row["revision"]), default={})
    changes, day, found = roster.items(entries, tipoff), datetime.fromisoformat(str(game["game_date"])).date(), {}
    for side in TEAM_SIDES:
        team, flag = game[f"{side}_team_id"], newest.get(f"{side}_missing") or None
        players = [row for row in held.get(side, ()) if row.get("status") != WITHDRAWN and row.get("late") != "Yes"]
        found[side] = Side(team, flag is not None, tuple(roster.apply(players, changes, team, day)), flag)
    return found


def reasons_of(game: Mapping, sides: Mapping[str, Side], entries: Sequence[Entry]) -> list[str]:
    tipoff = tipoff_of(game)
    return game_notes.reasons(game, sides, rare.facts_before(entries, game, tipoff), entries, tipoff)


# --- The winner ------------------------------------------------------------------------------------------------


def winner_rows(game: Mapping, own: Own | None, reasons: Sequence[str]) -> list[dict]:
    """One row per team: our chance and fair odds, my bookmaker's odds and chance, the difference and the EV."""
    home = number(game.get("ensemble_home_win"))
    if home is None:
        return []
    fair = market_values.fair_chances(own.first, own.second) if own else None
    rows = []
    for place, side in enumerate(("home", "away")):
        chance = home if side == "home" else 1 - home
        odds = (own.first, own.second)[place] if own else None
        verdict = game_notes.verdict(reasons) if odds else ""
        rows.append({
            "Game": game["matchup"] if place == 0 else "", "Team": game[f"{side}_team_id"], "Our chance": f"{chance:.1%}",
            "Our fair odds": f"{1 / chance:.2f}" if chance > 0 else NO_VALUE, "Your odds": f"{odds:.2f}" if odds else "",
            "Bookmaker's chance": f"{fair[place]:.1%}" if fair else "",
            "Difference": f"{100 * (chance - fair[place]):+.1f} pp".replace("-", "−") if fair else "",
            "EV": signed_ev(market_values.expected(chance, odds)) if odds else "",
            "Our error?": verdict, "Why": "; ".join(reasons) if place == 0 and own and (own.first or own.second) else "",
        })
    return rows


# --- The radar -------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Found:
    """One game on the radar."""

    game: Mapping
    gap: Gap

    @property
    def text(self) -> str:
        gap = self.gap
        books = f" ({gap.books} bookmakers)" if gap.books else f" ({REFERENCE_NAME}, fetched)" if gap.source else ""
        name = f"**{self.game['matchup']}**, {market_values.NAMES[gap.market].lower()}"
        if gap.market == FULL:
            lines, side = f"yours {gap.mine:.1f}, market line {gap.line:.1f}{books}", f"the {gap.side.lower()} {gap.mine:.1f}"
        else:
            home = gap.side == SIDES[HANDICAP][0]
            team, mine = self.game["home_team_id" if home else "away_team_id"], gap.mine if home else -gap.mine
            lines = f"{self.game['home_team_id']} yours {handicap(gap.mine)}, market line {handicap(gap.line)}{books}"
            side = f"{team} {handicap(mine)}"
        text = f"{name}: {lines}. **{abs(gap.size):.1f} points** in favour of **{side}**."
        return f"Check both lines first. {text}" if gap.unchecked else text


def handicap(line: float) -> str:
    return f"{line + 0.0:+.1f}".replace("-", "−")


def radar(games: Iterable[Mapping], entries: Sequence[Entry], now: datetime, offers: Sequence[pregame.Offer] = (),
          ) -> tuple[list[Found], list[str]]:
    """The games ahead whose line is far from the market line, the largest gap first, and those typed too far apart.

    ``offers`` are the fetches of the date: without a typed market line Pinnacle's main line stands in for it.
    """
    found, apart = [], []
    for game in games:
        tipoff = tipoff_of(game)
        if tipoff is None or tipoff <= now:
            continue
        values = pregame.with_reference(values_of(entries, game), offers, game, entries, tipoff)
        for market in (FULL, HANDICAP):
            name = market_values.key(game, market)
            gap = market_values.gap_of(values.own.get(name), values.other.get(name))
            if gap is None:
                continue
            if gap.shown:
                found.append(Found(game, gap))
            elif abs(gap.size) >= market_values.RADAR_GAP - SMALL:
                apart.append(f"{game['matchup']} {market_values.NAMES[market].lower()}")
    return sorted(found, key=lambda row: -abs(row.gap.size)), apart


