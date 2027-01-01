"""The listed players of a game and their statuses, as both entry modes of the Inputs page show and save them."""

from collections.abc import Iterable, Mapping, Sequence
from datetime import date

import streamlit as st

from nba_win_estimator import app_inputs, player_status, roster
from nba_win_estimator.app import ui
from nba_win_estimator.player_status import CORE, LONG_ABSENCE, SIDES
from nba_win_estimator.q1_absence import CORE_WINDOW

STATUS_HELP = (
    "GTD, Doubtful and Questionable all mean Uncertain. Probable counts as Available. Everybody listed starts as "
    "Available. A long absence, a player who missed the last two games and a player on the Roster changes tab start as "
    "Out. Click only the exceptions."
)
CORE_NOTE = (
    "Only the core five change the Q1 forecast and its price. The statuses of players six to eight are stored for "
    "later research and change nothing."
)
LONG_NOTE = (
    "Core players who missed at least 10 games in a row and may be back. They never count as missing. Marked Available "
    "or Uncertain for their first game back, every Q1 line of the game is graded PASS when they averaged at least 24 "
    "minutes before the absence. Otherwise it is only a note."
)
MISSED = "Missed the last game"
MISSED_NOTE = "one missed game is only a mark, two in a row start as Out"


PLACES = {CORE: "in the core five", player_status.ROTATION: "one of players six to eight",
          LONG_ABSENCE: "a long absence"}


def _number(value: object) -> float:
    try:
        return float(value or 0)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0


def listed(changes: Sequence[roster.Item] = ()) -> dict[tuple[str, str], list[dict]]:
    """The listed players by fixture and side, in list order, with the roster changes in force. Until the first run that
    writes the longer list, and whenever the core lists are newer, these are the core five without IDs."""
    found: dict[tuple[str, str], list[dict]] = {}
    for key in ("q1_core_players", "q1_player_list"):
        table = ui.table(key)
        if not ui.available(table, quiet=True):
            continue
        rows: dict[tuple[str, str], list[dict]] = {}
        for row in table.rows:
            if row.get("fixture_id") and row.get("side") in SIDES and row.get("athlete_name"):
                rows.setdefault((row["fixture_id"], row["side"]), []).append({"player_group": CORE, **row})
        for name, players in rows.items():
            held = found.get(name)
            if held is None or (players[0].get("boxes_through") or "") >= (held[0].get("boxes_through") or ""):
                found[name] = sorted(players, key=lambda row: _number(row.get("rank")))
    if not changes:
        return found
    return {name: roster.mark(players, changes, players[0].get("team_id") or "", date.fromisoformat(players[0]["game_date"]))
            if players[0].get("game_date") else players for name, players in found.items()}


def per_game(player: Mapping) -> float:
    games = _number(player.get("window_games"))
    return _number(player.get("window_minutes")) / games if games else 0.0


def ordered(players: Iterable[Mapping]) -> list[tuple[str, str, list[Mapping]]]:
    """The players as the page shows them: heading, note and players. Those who missed the last game come first, and each
    group goes by minutes per game played. The order says nothing about who belongs to the core five."""
    players = list(players)
    away = [row for row in players if row["player_group"] != LONG_ABSENCE and player_status.missed_last(row)]
    groups = [(MISSED, MISSED_NOTE, away)]
    for group, note in ((CORE, f"minutes per game over the team's last {CORE_WINDOW} games"),
                        (player_status.ROTATION, "stored for later research, no effect on a price"), (LONG_ABSENCE, "")):
        groups.append((player_status.GROUP_LABELS[group], note,
                       [row for row in players if row["player_group"] == group and row not in away]))
    return [(title, note, sorted(rows, key=lambda row: -per_game(row))) for title, note, rows in groups if rows]


def untouched(players: Iterable[Mapping]) -> list[str]:
    """The players who are Out only because they missed the last games, without a click of mine."""
    return [f"{row['athlete_name']} ({player_status.missed_last(row)} missed)" for row in players
            if player_status.preselected(row) and not row.get("roster_status") and row.get("status") == player_status.OUT]


def with_statuses(players: Iterable[Mapping], saved: Mapping, side: str, *, ahead: bool = True) -> list[dict]:
    """The listed players with their saved status, or the default. A status nobody clicked follows the present list:
    a long absence becomes Available once he has played. A game that has started (not ``ahead``) keeps the list it was
    saved with, so that saving a closing line changes no flag; one saved with ticks only has no such list."""
    players, held = list(players), app_inputs.side_players(saved, side)
    if players and not ahead and saved.get(f"{side}_checked"):
        return [{**(player_status.same_player(row, players) or {}), **row} for row in held]
    out = set(saved.get(f"{side}_out") or []) if not held else set()
    output = []
    for player in players:
        old = player_status.same_player(player, held)
        status = (old["status"] if old and old.get("clicked") else
                  player_status.OUT if player["athlete_name"] in out and player["player_group"] == CORE else
                  player_status.default_status(player))
        output.append({**player, "status": status})
    return output


def outdated(players: Iterable[Mapping], saved: Mapping, side: str) -> list[str]:
    """What the present list says differently about the exceptions saved for one team. The import prices the groups as
    they were saved, so these players have to be saved again before the present list counts."""
    players, found = list(players), []
    rows = app_inputs.side_players(saved, side) or [
        {"athlete_name": name, "player_group": CORE, "status": player_status.OUT, "clicked": True}
        for name in (saved.get(f"{side}_out") or [])]
    if not players:
        return found
    for row in rows:
        now = player_status.same_player(row, players)
        label = f"{row['athlete_name']} ({row['status']})"
        if not row.get("clicked"):
            if (now is not None and player_status.unreadable(now) and now["player_group"] == CORE
                    and not now.get("roster_status") and row["status"] != player_status.default_status(now)):
                found.append(f"{label} now starts as Uncertain: {player_status.NOT_READABLE}")
            if (now is not None and not player_status.unreadable(now)
                    and player_status.preselected(now) != player_status.preselected(row)
                    and not now.get("roster_status") and row["status"] != player_status.default_status(now)):
                missed = player_status.missed_last(now)
                found.append(f"{label} " + (f"has missed {missed} games in a row since and now starts as Out" if missed
                                            else "has played since and now starts as Available"))
            continue
        if now is None:
            found.append(f"{label} is no longer listed")
        elif (row["status"] != player_status.AVAILABLE and now["player_group"] != row["player_group"]
              and CORE in (now["player_group"], row["player_group"])):
            found.append(f"{label} is now {PLACES[now['player_group']]}")
    return found


def show_outdated(found: Mapping[str, Iterable[str]], action: str) -> None:
    """Warn about saved statuses the present list no longer fits. ``found`` holds them by game, "" for one game."""
    if lines := [f"- {game + ': ' if game else ''}{text}" for game, texts in found.items() for text in texts]:
        st.warning("\n".join(lines) + f"\n\nThe import still uses what was saved. {action}",
                   title="Saved for an older player list", icon=":material/group_remove:")


def _back(player: Mapping) -> str:
    """``returned_on`` is a word instead of a date when the player left the list before the date was stored. The date
    does not say that he has played since."""
    since = player["returned_on"]
    return "back" if since == player_status.RETURN_UNKNOWN else f"first game back {since}"


def detail(player: Mapping) -> str:
    """The minutes of a listed player, or what is known about his absence."""
    if player["player_group"] == LONG_ABSENCE:
        missed = (player_status.NOT_READABLE if player_status.unreadable(player) else
                  f"{_number(player.get('missed_games')):.0f} games missed")
        minutes = player_status.known_minutes(player)
        before = "" if minutes is None else f", {minutes:.1f} min per game before"
        return f"{_back(player)}, {missed} before" if player.get("returned_on") else missed + before
    parts = []
    if player.get("window_minutes") and player.get("window_games"):
        parts.append(f"{per_game(player):.1f} min per game, {_number(player['window_games']):.0f} of the last {CORE_WINDOW}")
    if missed := player_status.missed_last(player):
        parts.append("missed the last game" if missed == 1 else f"missed the last {missed} games")
    elif player_status.unreadable(player):
        parts.append(player_status.NOT_READABLE)
    return ", ".join(parts)


def label(player: Mapping) -> str:
    """The small text under a name: his place when the heading does not say it, his minutes and what is in force."""
    place = PLACES[player["player_group"]] if player_status.missed_last(player) and player["player_group"] != LONG_ABSENCE else ""
    return " · ".join(filter(None, (str(player.get("roster") or ""), place, detail(player))))


def exceptions(players: Iterable[Mapping]) -> str:
    """The clicked statuses in words, for example "A Out, B Uncertain"."""
    return ", ".join(f"{row['athlete_name']} {row['status']}" for row in players
                     if row.get("status") != player_status.base_status(row))


def _state(flags: Mapping[str, str | None], players: Mapping[str, Iterable[Mapping]]) -> tuple[dict, list]:
    stored = {side: found for side in SIDES if (found := player_status.case_players(players.get(side) or ()))}
    return stored, player_status.lineup_cases(flags.get("home"), flags.get("away"), stored)


def cases_text(flags: Mapping[str, str | None], players: Mapping[str, Iterable[Mapping]]) -> list[str]:
    """One line per open case, the main case first; empty when nobody is uncertain."""
    stored, cases = _state(flags, players)
    if not player_status.uncertain_names(stored):
        return []
    return [f"{case.who}: flags {case.home or '–'} / {case.away or '–'}" + (" (main case, stored)" if case.main else "")
            for case in cases]


def return_note(players: Mapping[str, Iterable[Mapping]]) -> str:
    """Why every Q1 line of the game will be PASS, or an empty text."""
    return player_status.return_text(_state({}, players)[0])


def light_note(players: Mapping[str, Iterable[Mapping]]) -> str:
    """The first games back that cap nothing."""
    return player_status.light_text(_state({}, players)[0])


def back_note(players: Mapping[str, Iterable[Mapping]]) -> str:
    """The players who have played again but are not yet among the eight."""
    when = lambda row: ("has played again" if row["returned_on"] == player_status.RETURN_UNKNOWN else  # noqa: E731
                        f"played his first game back on {row['returned_on']}")
    return "; ".join(f"{row['athlete_name']} {when(row)} after {player_status.missed_text(row)}"
                     for side in SIDES for row in player_status.back_already(players.get(side) or ()))


def show_cases(flags: Mapping[str, str | None], players: Mapping[str, Iterable[Mapping]], game: str = "") -> None:
    """Say at once which lineups are open and whether somebody returns."""
    prefix = f"{game}: " if game else ""
    if cases := cases_text(flags, players):
        st.info("\n".join(f"- {line}" for line in cases) + "\n\nThe Q1 grade uses the worst of these cases.",
                title=f"{prefix}{len(cases)} open {'case' if len(cases) == 1 else 'cases'}",
                icon=":material/alt_route:")
    if text := return_note(players):
        st.warning(f"{text}. Every Q1 line of this game will be graded PASS. The full-game total keeps its grade.",
                   title=f"{prefix}first game back" if game else "First game back", icon=":material/personal_injury:")
    if text := light_note(players):
        st.caption(f"{prefix}{text}. This is only a note: the Q1 lines keep their grades.")
    if text := back_note(players):
        st.caption(f"{prefix}{text}. This is only a note: no model knows about it.")


# --- What the import still has to store -------------------------------------------------------------------------------


def stored_statuses() -> dict[tuple[str, ...], dict[str, list[dict]]]:
    """The stored statuses by game (ID, date and teams), then by side."""
    table = ui.table("q1_player_statuses")
    found: dict[tuple[str, ...], dict[str, list[dict]]] = {}
    if ui.available(table, quiet=True):
        for row in table.rows:
            game = tuple(str(row.get(name) or "") for name in app_inputs.IDENTITY)
            found.setdefault(game, {}).setdefault(row.get("side") or "", []).append(row)
    return found


def game_players(game: Mapping) -> list[dict]:
    """The players of one game with the stored status that counts: the present list, and for an older game the
    stored statuses alone."""
    held = stored_statuses().get(tuple(str(game.get(name) or "") for name in app_inputs.IDENTITY), {})
    lists, rows = listed(), []
    for side in SIDES:
        members = lists.get((game.get("fixture_id") or "", side)) or held.get(side, [])
        for player in members:
            stored = player_status.same_player(player, held.get(side, [])) or {}
            rows.append({
                "team": game.get(f"{side}_team_id"), "player": player["athlete_name"],
                "group": player_status.GROUP_LABELS.get(player["player_group"], ""),
                "status": (stored.get("status") or "") + (" (entered late)" if stored.get("late") == "Yes" else ""),
                "detail": detail(player), "played": stored.get("appeared") or "",
                "through": player.get("boxes_through"),
                "back": player["player_group"] == LONG_ABSENCE and bool(player.get("returned_on")),
            })
    return rows
