"""Find a player of the date by a part of his name and set his status, for reading an injury report from top to bottom.

What is set here waits in the browser session until it is saved. Saving sets the statuses of the named players and
leaves everything else of the game as it was saved. A team with a saved status counts as checked, as in the other two
entry modes.
"""

import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime

import streamlit as st

from nba_win_estimator import app_inputs, player_status, roster
from nba_win_estimator.app import input_rows, player_rows, ui
from nba_win_estimator.app.paths import AppPaths
from nba_win_estimator.player_status import SIDES

MOST_SHOWN, SHORTEST = 8, 2
TITLE = "Find a player"


def plain(text: object) -> str:
    """A name without accents and case: "Jokić" is found by "jokic"."""
    parts = unicodedata.normalize("NFKD", str(text or "")).casefold()
    letters = "".join(sign for sign in parts if not unicodedata.combining(sign))
    return " ".join(letters.replace("đ", "d").replace("ł", "l").replace("ø", "o").replace(".", "").replace("'", "").split())


@dataclass(frozen=True, slots=True)
class Found:
    fixture_id: str
    side: str
    team: str
    game: str
    player: Mapping  # With the status shown now.

    @property
    def key(self) -> str:
        return f"{self.fixture_id}|{self.side}|{player_status.player_key(self.player)}"


def people(games: Iterable[Mapping], saved: Mapping[str, Mapping], listed: Mapping, now: datetime, *,
           q1: Iterable[str]) -> list[Found]:
    """Every listed player of the games that can still be changed, with the status each has now."""
    q1, found = set(q1), []
    for game in games:
        identifier = game["fixture_id"]
        if identifier not in q1 or not input_rows.ahead(game, now):
            continue
        for side in SIDES:
            for player in player_rows.with_statuses(listed.get((identifier, side), []), saved.get(identifier) or {}, side):
                found.append(Found(identifier, side, game[f"{side}_team_id"],
                                   f"{game['away_team_id']} @ {game['home_team_id']}", player))
    return found


def search(text: str, rows: Iterable[Found]) -> list[Found]:
    """The players whose name holds every typed part, a match at the start of a name first."""
    wanted = plain(text)
    if len(wanted) < SHORTEST:
        return []
    hits = [row for row in rows if all(part in plain(row.player["athlete_name"]) for part in wanted.split())]
    return sorted(hits, key=lambda row: (not any(part.startswith(wanted) for part in plain(row.player["athlete_name"]).split()),
                                         -player_rows.per_game(row.player), row.player["athlete_name"]))


def unlisted(text: str, season: Iterable[Mapping], rows: Iterable[Found], teams: Iterable[str]) -> list[Mapping]:
    """Players of this season with that name who play tonight but are not listed, or whose team does not play."""
    wanted = plain(text)
    if len(wanted) < SHORTEST:
        return []
    known, teams = {plain(row.player["athlete_name"]) for row in rows}, set(teams)
    hits = [row for row in season if all(part in plain(row["athlete_name"]) for part in wanted.split())
            and plain(row["athlete_name"]) not in known]
    return sorted(hits, key=lambda row: (row["team_id"] not in teams, row["athlete_name"]))


def rows_to_save(games: Mapping[str, Mapping], saved: Mapping[str, Mapping], rows: Sequence[Found], pending: Mapping[str, str],
                 *, every_team: bool) -> list[dict]:
    """The saved rows of the games with the new statuses in them. ``every_team`` marks each listed team as checked."""
    output = []
    for identifier, game in games.items():
        row, changed = {**{name: game.get(name) for name in app_inputs.IDENTITY}, **(saved.get(identifier) or {})}, False
        for side in SIDES:
            members = [one for one in rows if (one.fixture_id, one.side) == (identifier, side)]
            typed = [{**one.player, "status": pending.get(one.key, one.player["status"])} for one in members]
            named = any(one.key in pending for one in members)
            if not members or not (named or every_team and not row.get(f"{side}_checked")):
                continue
            row.update({f"{side}_players": player_status.clean_players(typed, side), f"{side}_checked": True,
                        f"{side}_out": player_status.core_out(typed), f"{side}_missing": None})
            changed = True
        if changed:
            output.append(row)
    return output


# --- The box ---------------------------------------------------------------------------------------------------


def _pending(day: str) -> dict[str, str]:
    return st.session_state.setdefault(f"finder_pending_{day}", {})


def _set(day: str, row: Found, key: str) -> None:
    chosen = st.session_state.get(key)
    if chosen is None or chosen == row.player["status"]:
        _pending(day).pop(row.key, None)
    else:
        _pending(day)[row.key] = chosen


def waiting(day: str) -> bool:
    return bool(st.session_state.get(f"finder_pending_{day}"))


def box(current: AppPaths, state: ui.InputState, day: str, games: Sequence[Mapping], saved: Mapping[str, Mapping], listed: Mapping,
        changes: Sequence[roster.Item], fixtures: app_inputs.Fixtures, now: datetime) -> None:
    """The search box of one date, with what it found and what still has to be saved."""
    rows = people(games, saved, listed, now, q1=fixtures.q1)
    if not rows:
        return
    if st.session_state.pop(f"finder_{day}_clear", None):
        st.session_state[f"finder_{day}"] = ""
    text = st.text_input(TITLE, key=f"finder_{day}", placeholder="Type a part of the name, for example lil", max_chars=60,
                         disabled=not state.writable,
                         help="Read the injury report from top to bottom: type a few letters, press Enter, set the status, type the next "
                              "name. Accents and capital letters do not matter.")
    pending = _pending(day)
    hits = search(text, rows)
    for row in hits[:MOST_SHOWN]:
        key = f"finder_{day}_{row.key}"
        st.session_state[key] = pending.get(row.key, row.player["status"])
        with st.container(horizontal=True, vertical_alignment="center", gap="small"):
            st.markdown(f"**{row.player['athlete_name']}** · {row.team} · {row.game}  \n:small[:gray[{player_rows.label(row.player)}]]",
                        width="stretch")
            st.segmented_control(f"Status of {row.player['athlete_name']}", player_status.STATUSES, key=key, required=True,
                                 label_visibility="collapsed", disabled=not state.writable, on_change=_set, args=(day, row, key))
    if len(hits) > MOST_SHOWN:
        st.caption(f"{len(hits) - MOST_SHOWN} more players match. Type more letters.")
    if text and len(plain(text)) >= SHORTEST:
        table = ui.table("season_players")
        teams = {game[f"{side}_team_id"] for game in games for side in SIDES}
        others = unlisted(text, table.rows if ui.available(table, quiet=True) else [], rows, teams)
        out = [f"{item.athlete_name} ({item.old_team}, {item.text})" for item in changes if item.holds(date.fromisoformat(day))
               and plain(text) in plain(item.athlete_name) and not any(row.player["athlete_name"] == item.athlete_name for row in rows)]
        if others:
            named = [f"{row['athlete_name']} ({row['team_id']}, {float(row['minutes_per_game']):.1f} min per game"
                     + ("" if row["team_id"] in teams else ", no game on this date") + ")" for row in others[:MOST_SHOWN]]
            st.caption(f"Not listed, so no status is needed: {', '.join(named)}.")
        if out:
            st.caption(f"On the Roster changes tab: {', '.join(out)}.")
        if not hits and not others and not out:
            st.caption("Nobody with this name has played this season. Check the spelling.")
    if pending:
        _save_box(current, state, day, games, saved, rows, pending, fixtures, now)


def _save_box(current: AppPaths, state: ui.InputState, day: str, games: Sequence[Mapping], saved: Mapping[str, Mapping],
              rows: Sequence[Found], pending: dict[str, str], fixtures: app_inputs.Fixtures,
              now: datetime) -> None:
    by_key = {row.key: row for row in rows}
    for gone in [key for key in pending if key not in by_key]:
        del pending[gone]
    named = [f"{by_key[key].player['athlete_name']} ({by_key[key].team}) **{status}**" for key, status in pending.items()]
    st.info(", ".join(named), title="Set here, not saved yet", icon=":material/pending:")
    touched = {(by_key[key].fixture_id, by_key[key].side) for key in pending}
    alone = [f"{text}, {row.team}" for row in rows if row.key not in pending
             for text in player_rows.untouched([row.player]) if (row.fixture_id, row.side) in touched
             or not (saved.get(row.fixture_id) or {}).get(f"{row.side}_checked")]
    if alone:
        st.caption(f"Out by the missed games, not touched by you: {'; '.join(alone)}.")
    with st.container(horizontal=True):
        few = st.button("Save these statuses", key=f"finder_save_{day}", type="primary", icon=":material/save:", disabled=not state.writable,
                        help="The teams of these players then count as checked.")
        every = st.button("Save and mark every team as checked", key=f"finder_every_{day}", icon=":material/done_all:",
                          disabled=not state.writable, help="When you have read the report of the whole league: everybody you did not name "
                                                            "keeps the status shown for him.")
        if st.button("Discard", key=f"finder_discard_{day}", type="tertiary"):
            st.session_state[f"finder_pending_{day}"] = {}
            st.rerun()
    if few or every:
        wanted = {game["fixture_id"]: game for game in games}
        new = rows_to_save(wanted, saved, rows, pending, every_team=every)
        try:
            app_inputs.save_games(current.data_dir, day, new, fixtures=fixtures, now=now,
                                  opened={row["fixture_id"]: saved.get(row["fixture_id"]) or {} for row in new})
        except app_inputs.InputError as error:
            ui.errors_box("Nothing was saved", error.errors)
        else:
            st.session_state[f"finder_pending_{day}"] = {}
            st.session_state[f"finder_{day}_clear"] = True
            st.session_state["inputs_notice"] = (f"Saved the statuses of {len(pending)} {'player' if len(pending) == 1 else 'players'}. "
                                                 "Import now records them in the journal.")
            st.rerun()
