"""News that holds for many games: a trade, a long injury, a waiver, a signing. No Streamlit.

An entry stands above the default status of a player: from its first date he is Out in every game of his old team, with
the reason beside his name, until I end it or the box scores show that he played. A status I set in one game wins for that
game. Nothing here changes who belongs to the core five or the eight: a core player who was traded still counts as missing
until the minutes rule drops him, because the Q1 correction was measured that way.

Every entry and every correction stays in ``market_store``. A game that has started keeps what it had.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from . import market_store
from .current_data import LEAGUE_ZONE, utc_datetime
from .forecast_ledger import utc_text
from .market_store import ROSTER, Change, Entry, MarketError
from .player_status import OUT, SIDES, UNCERTAIN, base_status, core_out

TRADED, OUT_SEASON, OUT_UNTIL, WAIVED, SIGNED = "traded", "out_season", "out_until", "waived", "signed"
ACTIONS = {TRADED: "Traded", OUT_SEASON: "Out for the season", OUT_UNTIL: "Out until a date", WAIVED: "Waived",
           SIGNED: "Signed"}
LEAVES = (TRADED, WAIVED)  # He is no longer a player of the team.
NOTE_LIMIT, NAME_LIMIT = 200, 100
PLAYED = "He played"  # Why the box scores ended an entry.


@dataclass(frozen=True, slots=True)
class Item:
    """One entry in its newest revision."""

    key: str
    revision: int
    action: str
    athlete_id: str
    athlete_name: str
    team: str  # The team he plays for or left; of a signing the new team.
    other_team: str  # Of a trade the new team, of a signing the old one; may be empty.
    start: date
    until: date | None
    note: str
    ended: date | None  # The first date on which it no longer holds.
    end_reason: str
    minutes: float | None  # Minutes per game before, for the note on a new team.
    saved_at: datetime

    @property
    def new_team(self) -> str:
        return {TRADED: self.other_team, SIGNED: self.team}.get(self.action, "")

    @property
    def old_team(self) -> str:
        return self.other_team if self.action == SIGNED else self.team

    @property
    def person(self) -> str:
        return self.athlete_id or self.athlete_name

    def holds(self, day: date) -> bool:
        return self.start <= day and (self.ended is None or day < self.ended)

    @property
    def text(self) -> str:
        words = {TRADED: f"traded to {self.other_team}", OUT_SEASON: "out for the season", WAIVED: "waived",
                 OUT_UNTIL: f"out until {self.until}", SIGNED: f"signed by {self.team}"}[self.action]
        return words

    def status(self, day: date) -> str:
        """His status for the old team on a date. A date that has come is no proof that he plays."""
        return UNCERTAIN if self.action == OUT_UNTIL and self.until is not None and day >= self.until else OUT


def _day(value: object) -> date | None:
    return date.fromisoformat(str(value)) if value else None


def items(entries: Iterable[Entry], moment: datetime | None = None) -> list[Item]:
    """The entries as they are now, or as they were just before ``moment``, newest first. Removed ones are left out."""
    known = [entry for entry in entries if moment is None or entry.recorded_at < moment]
    found = []
    for key, entry in market_store.latest(known, ROSTER).items():
        body = entry.body
        if body.get("removed"):
            continue
        found.append(Item(key, entry.revision, body["action"], body.get("athlete_id") or "", body["athlete_name"],
                          body["team"], body.get("other_team") or "", _day(body["start"]), _day(body.get("until")),
                          body.get("note") or "", _day(body.get("ended")), body.get("end_reason") or "",
                          body.get("minutes"), entry.recorded_at))
    return sorted(found, key=lambda item: (item.start, item.saved_at, item.key), reverse=True)


def body_of(action: str, *, athlete_id: str = "", athlete_name: str = "", team: str = "", other_team: str = "",
            start: date | None = None, until: date | None = None, note: str = "", minutes: float | None = None) -> dict:
    """A checked entry; ``MarketError`` says in plain words what is missing."""
    name = athlete_name.strip()
    if action not in ACTIONS:
        raise MarketError("Choose what happened")
    if not name:
        raise MarketError("Choose the player or type his name")
    if len(name) > NAME_LIMIT:
        raise MarketError(f"A name has at most {NAME_LIMIT} letters")
    if not team:
        raise MarketError(f"{name}: choose the team")
    if start is None:
        raise MarketError(f"{name}: enter the date it starts")
    if action == TRADED and not other_team:
        raise MarketError(f"{name}: choose the new team")
    if action in (TRADED, SIGNED) and team == other_team:
        raise MarketError(f"{name}: the old and the new team are the same")
    if action == OUT_UNTIL and (until is None or until <= start):
        raise MarketError(f"{name}: enter the date until which he is out, after the start")
    return {"action": action, "athlete_id": athlete_id or None, "athlete_name": name, "team": team,
            "other_team": other_team if action in (TRADED, SIGNED) else "", "start": start.isoformat(),
            "until": until.isoformat() if action == OUT_UNTIL else None, "note": note.strip()[:NOTE_LIMIT],
            "minutes": None if minutes is None else round(float(minutes), 1), "ended": None}


def end_change(entry: Entry, day: date, reason: str) -> Change:
    return Change(ROSTER, entry.key, {**entry.body, "ended": day.isoformat(), "end_reason": reason[:NOTE_LIMIT]},
                  entry.revision)


# --- What it does to a game ------------------------------------------------------------------------------------


def _same(item: Item, player: Mapping) -> bool:
    if item.athlete_id and player.get("athlete_id"):
        return item.athlete_id == player["athlete_id"]
    return item.athlete_name.casefold() == str(player.get("athlete_name") or "").casefold()


def of_player(found: Iterable[Item], player: Mapping, team: str, day: date) -> Item | None:
    """The newest entry that keeps this player out of this team on a date."""
    return next((item for item in found if item.old_team == team and item.holds(day) and _same(item, player)), None)


def mark(players: Iterable[Mapping], found: Sequence[Item], team: str, day: date) -> list[dict]:
    """The listed players with what is in force about each: the status it gives and the reason."""
    output = []
    for player in players:
        player = {key: value for key, value in player.items() if key not in ("roster_status", "roster")}
        if (item := of_player(found, player, team, day)) is not None:
            player.update(roster_status=item.status(day), roster=item.text)
        output.append(player)
    return output


def apply(players: Iterable[Mapping], found: Sequence[Item], team: str, day: date) -> list[dict]:
    """The saved statuses of a team with the entries in force. A status I clicked in this game stays."""
    output = []
    for before, player in zip(players := list(players), mark(players, found, team, day), strict=True):
        if not player.get("clicked"):
            if player.get("roster_status"):
                player["status"] = player["roster_status"]
            elif before.get("roster_status"):  # The entry was ended since: back to what the list says.
                player["status"] = base_status(player)
        output.append(player)
    return output


def _flag(players: Iterable[Mapping]) -> str:
    from .q1_market import flag_value

    return flag_value(len(core_out(players)))


def seen_row(saved: Mapping, entries: Sequence[Entry], now: datetime, tipoff: datetime | None) -> dict:
    """A saved row of the Inputs page as the import reads it: with the roster changes in force. A game that has started
    keeps those that were saved before its tipoff."""
    row = dict(saved)
    found = items(entries, tipoff if tipoff is not None and tipoff <= now else None)
    for side in SIDES:
        players = row.get(f"{side}_players") if row.get(f"{side}_checked") else None
        if not players:
            continue
        shown = apply(players, found, row[f"{side}_team_id"], date.fromisoformat(row["game_date"]))
        if shown != list(players):
            row.update({f"{side}_players": shown, f"{side}_out": core_out(shown), f"{side}_missing": _flag(shown)})
    return row


def with_entries(data_dir: Path, rows: Iterable[Mapping], fixtures: Iterable[Mapping], now: datetime,
                 ) -> tuple[list[dict], str]:
    """The Q1 inputs for the import with the roster changes in force, and why they could not be read."""
    rows = [dict(row) for row in rows]
    try:
        entries = market_store.read(market_store.store_path(data_dir))
    except (ValueError, OSError) as error:
        return rows, f"The roster changes were not used. {error}"
    tipoffs = {row["fixture_id"]: utc_datetime(row["tipoff_utc"]) for row in fixtures if row.get("tipoff_utc")}
    for row in rows:
        tipoff = tipoffs.get(row.get("fixture_id"))
        found = items(entries, tipoff if tipoff is not None and tipoff <= now else None)
        for side, players in dict(row.get("players") or {}).items():
            shown = apply(players, found, row[f"{side}_team_id"], date.fromisoformat(str(row["game_date"])))
            if shown == list(players):
                continue
            row["players"] = {**row["players"], side: shown}
            row[f"{side}_missing"] = _flag(shown)
            # The status counts from when the change was saved, when that was later than the team.
            newest = max((item.saved_at for item in found if item.old_team == row[f"{side}_team_id"]), default=None)
            if newest is not None and (not row.get("typed_at_utc") or newest > utc_datetime(row["typed_at_utc"])):
                row["typed_at_utc"] = utc_text(newest)
    return rows, ""


def joined(found: Iterable[Item], team: str, day: date, players: Iterable[Mapping] = ()) -> list[Item]:
    """The players who came to this team and have not played for it yet. ``players`` are those of the season."""
    here = [row for row in players if row["team_id"] == team]
    return [item for item in found if item.new_team == team and item.holds(day) and not any(
        _same(item, row) and str(row.get("last_played") or "") >= item.start.isoformat() for row in here)]


def window_items(found: Iterable[Item], team: str, day: date, since: date | None) -> list[tuple[Item, str]]:
    """The entries by which a player joined or left this team since ``since``, the date of its tenth latest game."""
    output = []
    for item in found:
        if item.action not in (*LEAVES, SIGNED) or item.start > day or since is not None and item.start < since:
            continue
        if item.end_reason.startswith(PLAYED):  # He stayed: the entry was wrong.
            continue
        if item.new_team == team:
            output.append((item, "joined"))
        elif item.old_team == team:
            output.append((item, "left"))
    return output


# --- Against the box scores ------------------------------------------------------------------------------------


def played_since(entries: Iterable[Entry], appearances: Mapping[str, Sequence[tuple[date, str]]],
                 names: Mapping[str, str], today: date, tipoffs: Mapping[tuple[str, date], datetime] | None = None,
                 ) -> tuple[list[Change], list[str]]:
    """The entries to end because the player, marked Out, played for that team after all, and a line for each.

    ``appearances`` holds the dates and teams by athlete ID. A traded player who plays for his new team ends nothing.
    Neither does a game that had begun when the entry was saved: it may be the one in which he was hurt. ``tipoffs`` holds
    the tipoff by team and date; without it only a later date counts.
    """
    ids = {name.casefold(): athlete for athlete, name in names.items()}
    changes, told = [], []
    held = market_store.latest(entries, ROSTER)
    for item in items(entries):
        if item.ended is not None or item.action == SIGNED:
            continue
        athlete = item.athlete_id or ids.get(item.athlete_name.casefold(), "")
        saved = item.saved_at.astimezone(LEAGUE_ZONE).date()
        days = [day for day, team in appearances.get(athlete, ()) if team == item.team and day >= item.start and (
            day > saved or (tipoff := (tipoffs or {}).get((team, day))) is not None and tipoff > item.saved_at)]
        if days:
            changes.append(end_change(held[item.key], today, f"{PLAYED} on {days[0]}"))
            told.append(f"{item.athlete_name} ({item.team}) was {item.text} but played on {days[0]}: the entry is ended")
    return changes, told


def proposals(players: Iterable[Mapping], found: Iterable[Item]) -> list[dict]:
    """Listed players who have appeared for another team since, without an entry that says so."""
    found = list(found)
    return [dict(row) for row in players if row.get("moved_from") and row.get("was_listed") == "Yes"
            and not any(_same(item, row) and item.new_team == row["team_id"] for item in found)]
