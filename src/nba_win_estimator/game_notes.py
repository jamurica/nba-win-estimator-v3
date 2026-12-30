"""Can a large EV be our error? What our forecast does not know about a game, in plain words. No Streamlit.

A game is Clean only when none of the five reasons of docs/RARE_SITUATIONS_PROTOCOL.md holds for either team at tipoff.
Otherwise it is Check. The reasons change no forecast, price or grade.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime

from . import market_store, roster
from .market_store import MARK, Change, Entry, MarketError
from .player_status import AVAILABLE, SIDES, returning

CLEAN, CHECK = "Clean", "Check"
FEW_GAMES, RECENT_GAMES = 10, 10
REASONS = ("sudden trade", "new coach", "resting players", "illness in the team", "nothing left to play for", "other")
GAME, TEAM = "game", "team"
NOTE_LIMIT = 200
UNKNOWN = "not known: the facts about this game were not saved before tipoff"


@dataclass(frozen=True, slots=True)
class Mark:
    """What I said by hand about a game, or about a team until a date."""

    key: str
    revision: int
    scope: str
    team: str
    reason: str
    note: str
    until: date | None
    saved_at: datetime

    @property
    def text(self) -> str:
        return "marked by you: " + self.reason + (f" ({self.team})" if self.team else "") + (f", {self.note}" if self.note else "")


def mark_key(game: Mapping | None = None, team: str = "") -> str:
    return f"{GAME}|{market_store.game_key(game)}" if game is not None else f"{TEAM}|{team}"


def mark_change(entries: Iterable[Entry], reason: str, *, game: Mapping | None = None, team: str = "",
                until: date | None = None, start: date | None = None, note: str = "") -> Change:
    """Mark one game, or one team from ``start`` until a date."""
    if reason not in REASONS:
        raise MarketError("Choose a reason")
    if game is None and not team:
        raise MarketError("Choose the team")
    if game is None and (until is None or start is None or until < start):
        raise MarketError("Enter the date until which the mark holds")
    name = mark_key(game, team)
    entry = market_store.latest(entries, MARK).get(name)
    body = {"scope": TEAM if game is None else GAME, "team": team, "reason": reason, "note": note.strip()[:NOTE_LIMIT],
            "start": start.isoformat() if game is None and start else None,
            "until": until.isoformat() if game is None and until else None, "active": True,
            **({key: game.get(key) for key in market_store.IDENTITY} if game is not None else {})}
    return Change(MARK, name, body, entry.revision if entry else 0)


def unmark_change(entries: Iterable[Entry], key: str) -> Change | None:
    entry = market_store.latest(entries, MARK).get(key)
    return None if entry is None or not entry.body["active"] else Change(MARK, key, {**entry.body, "active": False},
                                                                         entry.revision)


def marks_of(entries: Iterable[Entry], game: Mapping, moment: datetime | None) -> list[Mark]:
    """The marks of a game as they stood just before ``moment``; all of them without one."""
    known = [entry for entry in entries if moment is None or entry.recorded_at < moment]
    names = (mark_key(game), *(mark_key(team=game.get(f"{side}_team_id") or "") for side in SIDES))
    found, held = [], market_store.latest(known, MARK)
    for name in names:
        entry = held.get(name)
        if entry is None or not entry.body["active"]:
            continue
        body = entry.body
        if body["scope"] == TEAM and not body["start"] <= str(game.get("game_date")) <= body["until"]:
            continue
        found.append(Mark(name, entry.revision, body["scope"], body["team"], body["reason"], body["note"],
                          date.fromisoformat(body["until"]) if body["until"] else None, entry.recorded_at))
    return found


def late_marks(entries: Sequence[Entry], game: Mapping, tipoff: datetime) -> list[Mark]:
    """The marks that were entered at or after tipoff. They are kept and change nothing."""
    timely = {mark.key for mark in marks_of(entries, game, tipoff)}
    return [mark for mark in marks_of(entries, game, None) if mark.key not in timely and mark.saved_at >= tipoff]


# --- The reasons -----------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Side:
    """What is known about one team of a game: whether it was checked, and its listed players with their statuses."""

    team: str
    checked: bool
    players: tuple[Mapping, ...] = ()
    flag: str | None = None  # The flag typed without names says only how many core players are missing.


def _names(players: Iterable[Mapping]) -> str:
    return ", ".join(str(player["athlete_name"]) for player in players)


def reasons(game: Mapping, sides: Mapping[str, Side], facts: Mapping | None, entries: Sequence[Entry],
            moment: datetime | None = None) -> list[str]:
    """Every reason why our chance may be wrong here, as known just before ``moment``. An empty list means Clean."""
    found = [mark.text for mark in marks_of(entries, game, moment)]
    changes, day = roster.items(entries, moment), date.fromisoformat(str(game["game_date"]))
    for name in ("away", "home"):
        side = sides.get(name) or Side(str(game.get(f"{name}_team_id") or ""), False)
        missing = [player for player in side.players if player.get("status") not in (None, AVAILABLE)
                   and player.get("player_group") != "long_absence"]
        for status in ("Out", "Uncertain"):
            if some := [player for player in missing if player["status"] == status]:
                found.append(f"{side.team}: {_names(some)} {status}, which our full-game forecast does not contain")
        if side.checked and not side.players and side.flag not in (None, "0"):
            found.append(f"{side.team}: {side.flag} core players missing")
        if not side.checked:
            found.append(f"{side.team}: absences not checked")
        if back := returning(side.players):
            found.append(f"{side.team}: {_names(back)} may play for the first time after a long absence")
        own = ((facts or {}).get("sides") or {}).get(name)
        if own is None:
            found.append(f"{side.team}: {UNKNOWN}")
        else:
            if own["games"] < FEW_GAMES:
                found.append(f"{side.team}: only {own['games']} games this season")
            for word in ("joined", "left"):
                if own.get(word):
                    found.append(f"{side.team}: {', '.join(own[word])} {word} within the last {RECENT_GAMES} games")
        since = date.fromisoformat(own["since"]) if own and own.get("since") else None
        known = {person for word in ("joined", "left") for person in (own or {}).get(word, ())}
        for item, word in roster.window_items(changes, side.team, day, since):
            if item.athlete_name not in known:
                found.append(f"{side.team}: {item.athlete_name} {word} ({item.text})")
    return found


def verdict(found: Sequence[str]) -> str:
    return CHECK if found else CLEAN
