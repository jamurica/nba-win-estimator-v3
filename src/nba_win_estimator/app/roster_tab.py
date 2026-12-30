"""The tab Roster changes of the Inputs page: news that holds for many games, entered once.

The rules are in ``nba_win_estimator.roster``. This module only draws the form and the list and saves what I enter; every
version of an entry stays in the file.
"""

from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta
from uuid import uuid4

import streamlit as st

from nba_win_estimator import market_store, roster
from nba_win_estimator.app import ui
from nba_win_estimator.app.finder import SHORTEST, plain
from nba_win_estimator.app.paths import AppPaths
from nba_win_estimator.current_data import LEAGUE_ZONE
from nba_win_estimator.market_store import DISMISSED, ROSTER, Change, Entry, MarketError
from nba_win_estimator.odds_source import NBA_TEAMS
from nba_win_estimator.roster import ACTIONS, OUT_UNTIL, SIGNED, TRADED, Item

NEW_NAME = "Another player, type the name"
DRAFT, FORM = "roster_draft", "roster_form"
RECENT = timedelta(days=14)  # A move the box scores show is proposed for this long.
MOST_FOUND, MOST_LISTED = 8, 40


def _today(now: datetime) -> date:
    return now.astimezone(LEAGUE_ZONE).date()


def _season() -> list[dict]:
    table = ui.table("season_players")
    return table.rows if ui.available(table, quiet=True) else []


def _players(rows: Sequence[Mapping], team: str) -> dict[str, Mapping]:
    """The players of a team this season, most minutes first."""
    mine = [row for row in rows if row["team_id"] == team]
    return {row["athlete_id"]: row for row in sorted(mine, key=lambda row: -float(row["minutes"] or 0))}


def _name(row: Mapping) -> str:
    return f"{row['athlete_name']} ({float(row['minutes_per_game'] or 0):.1f} min per game, {row['games']} games)"


def _key(name: str) -> str:
    return f"roster_{st.session_state.setdefault(FORM, 0)}_{name}"


def _clear() -> None:
    st.session_state[FORM] = st.session_state.get(FORM, 0) + 1


def _fill(row: Mapping) -> None:
    """The search found him: his team and his name go into the form."""
    text = st.session_state.get(_key("search"))
    _clear()
    st.session_state[_key("team")] = row["team_id"]
    st.session_state[_key(f"player_{row['team_id']}")] = row["athlete_id"]
    st.session_state[_key("search")] = text or ""


def _save(current: AppPaths, changes: Sequence[Change], notice: str, now: datetime) -> bool:
    try:
        market_store.save(market_store.store_path(current.data_dir), changes, now=now)
    except (MarketError, OSError) as error:
        st.error(str(error), title="Nothing was saved")
        return False
    st.session_state["inputs_notice"] = notice
    return True


# --- The form --------------------------------------------------------------------------------------------------


def _form(rows: Sequence[Mapping], today: date, enabled: bool) -> dict | None:
    """The fields of one entry. Returns what they say now; None until a team and an action are chosen."""
    text = st.text_input("Find a player", key=_key("search"), placeholder="Type a part of the name", disabled=not enabled,
                         help="It fills in his team and his name below.")
    if len(plain(text)) >= SHORTEST:
        found = [row for row in rows if all(part in plain(row["athlete_name"]) for part in plain(text).split())]
        with st.container(horizontal=True):
            for row in sorted(found, key=lambda row: -float(row["minutes"] or 0))[:MOST_FOUND]:
                st.button(f"{row['athlete_name']} ({row['team_id']})", key=_key(f"hit_{row['athlete_id']}"), on_click=_fill, args=(row,),
                          disabled=not enabled)
        if not found:
            st.caption("Nobody with this name has played this season. For a new player choose Signed and type his name.")
    left, middle, right = st.columns(3)
    team = left.selectbox("Team", list(NBA_TEAMS), index=None, key=_key("team"), placeholder="Choose the team first", disabled=not enabled)
    if team is None:
        return None
    own = _players(rows, team)
    chosen = middle.selectbox("Player", list(own), index=None, key=_key(f"player_{team}"), format_func=lambda key: _name(own[key]),
                              placeholder="Most minutes first", disabled=not enabled)
    action = right.selectbox("What happened", list(ACTIONS), index=None, key=_key("action"), format_func=ACTIONS.get,
                             placeholder="Choose", disabled=not enabled)
    if action is None:
        return None
    values: dict = {"action": action, "team": team}
    fields = st.columns(3)
    if action == SIGNED:
        values.update(_signed(rows, team, fields[0], enabled))
    else:
        row = own.get(chosen or "") or {}
        values.update(athlete_id=row.get("athlete_id") or "", athlete_name=row.get("athlete_name") or "",
                      minutes=float(row["minutes_per_game"]) if row.get("minutes_per_game") else None)
        if action == TRADED:
            values["other_team"] = fields[0].selectbox("New team", [name for name in NBA_TEAMS if name != team], index=None,
                                                       key=_key("new_team"), placeholder="Choose", disabled=not enabled) or ""
        if action == OUT_UNTIL:
            values["until"] = fields[0].date_input("Out until", value=None, min_value=today + timedelta(days=1), key=_key("until"),
                                                   disabled=not enabled,
                                                   help="From this date on he starts as Uncertain, not as Available.")
    values["start"] = fields[1].date_input("From", value=today, key=_key("start"), disabled=not enabled,
                                           help="The first NBA date it holds for. Games that have started never change.")
    values["note"] = fields[2].text_input("Note (optional)", key=_key("note"), max_chars=roster.NOTE_LIMIT, disabled=not enabled)
    return values


def _signed(rows: Sequence[Mapping], team: str, column, enabled: bool) -> dict:
    """The player of a signing: from another team of this season, or a new name."""
    others = {row["athlete_id"]: row for row in sorted(rows, key=lambda row: plain(row["athlete_name"])) if row["team_id"] != team}
    chosen = column.selectbox("Signed player", [NEW_NAME, *others], index=None, key=_key("signed"), disabled=not enabled,
                              placeholder="Choose him or type a new name",
                              format_func=lambda key: key if key == NEW_NAME else f"{others[key]['athlete_name']} ({others[key]['team_id']})")
    if chosen == NEW_NAME:
        name = column.text_input("Name", key=_key("new_name"), max_chars=roster.NAME_LIMIT, disabled=not enabled)
        return {"athlete_name": name or ""}
    row = others.get(chosen or "") or {}
    return {"athlete_id": row.get("athlete_id") or "", "athlete_name": row.get("athlete_name") or "",
            "other_team": row.get("team_id") or "",
            "minutes": float(row["minutes_per_game"]) if row.get("minutes_per_game") else None}


def _entry(current: AppPaths, rows: Sequence[Mapping], today: date, now: datetime, enabled: bool) -> None:
    draft = st.session_state.setdefault(DRAFT, [])
    with st.container(border=True):
        st.markdown("**New entry**")
        values = _form(rows, today, enabled)
        for number, body in enumerate(draft):
            st.markdown(f"- {_sentence(body)}")
            if number == len(draft) - 1 and st.button("Remove the last row", key="roster_draft_back", type="tertiary"):
                draft.pop()
                st.rerun()
        with st.container(horizontal=True):
            save = st.button("Save" if not draft else "Save all rows", key="roster_save", type="primary", icon=":material/save:",
                             disabled=not enabled or values is None and not draft)
            more = st.button("Add a row", key="roster_more", icon=":material/add:", disabled=not enabled or values is None,
                             help="For a trade of several players: add each of them, then save them together.")
    if not (save or more):
        return
    try:
        body = roster.body_of(**values) if values is not None else None
    except MarketError as error:
        st.error(str(error), title="Nothing was saved")
        return
    if more:
        draft.append(body)
        _clear()
        st.rerun()
    bodies = [*draft, *([body] if body else [])]
    if _save(current, [Change(ROSTER, uuid4().hex, one) for one in bodies],
             f"Saved: {'; '.join(_sentence(one) for one in bodies)}. It counts at once, in every game from its date on. Press "
             "Import now to price the stored Q1 lines again.", now):
        st.session_state[DRAFT] = []
        _clear()
        st.rerun()


def _sentence(body: Mapping) -> str:
    words = {TRADED: f"traded from {body['team']} to {body['other_team']}", OUT_UNTIL: f"{body['team']}, out until {body['until']}",
             SIGNED: f"signed by {body['team']}"}.get(body["action"], f"{body['team']}, {ACTIONS[body['action']].lower()}")
    return f"{body['athlete_name']}: {words}, from {body['start']}"


# --- What is in force ------------------------------------------------------------------------------------------


def _proposals(current: AppPaths, entries: Sequence[Entry], rows: Sequence[Mapping], today: date, now: datetime, enabled: bool) -> None:
    """Listed players who played for another team lately, without an entry for it."""
    gone = market_store.latest(entries, DISMISSED)
    found = [row for row in roster.proposals(rows, roster.items(entries))
             if row["moved_on"] and date.fromisoformat(row["moved_on"]) >= today - RECENT and _proposal_key(row) not in gone]
    for row in found:
        with st.container(horizontal=True, vertical_alignment="center"):
            st.markdown(f"**{row['athlete_name']}** has played for {row['team_id']} since {row['moved_on']}, before for "
                        f"{row['moved_from']}. Traded?", width="stretch")
            if st.button("Confirm", key=f"roster_yes_{row['athlete_id']}", icon=":material/check:", disabled=not enabled):
                body = roster.body_of(TRADED, athlete_id=row["athlete_id"], athlete_name=row["athlete_name"], team=row["moved_from"],
                                      other_team=row["team_id"], start=date.fromisoformat(row["moved_on"]),
                                      minutes=float(row["minutes_per_game"]))
                if _save(current, [Change(ROSTER, uuid4().hex, body)], f"Saved: {_sentence(body)}.", now):
                    st.rerun()
            if st.button("Not needed", key=f"roster_no_{row['athlete_id']}", type="tertiary", disabled=not enabled) and _save(
                    current, [Change(DISMISSED, _proposal_key(row), {"dismissed": True})], "The proposal is gone.", now):
                st.rerun()


def _proposal_key(row: Mapping) -> str:
    return f"move|{row['athlete_id']}|{row['moved_from']}|{row['team_id']}"


def _edit(current: AppPaths, entry: Entry, item: Item, today: date, now: datetime, enabled: bool) -> None:
    with st.popover("Change", key=f"roster_edit_{item.key}_{item.revision}", disabled=not enabled):
        name = f"roster_{item.key}_{item.revision}"
        start = st.date_input("From", value=item.start, key=f"{name}_start")
        until = st.date_input("Out until", value=item.until, key=f"{name}_until") if item.action == OUT_UNTIL else None
        other = st.selectbox("New team", [team for team in NBA_TEAMS if team != item.team], key=f"{name}_team",
                             index=[team for team in NBA_TEAMS if team != item.team].index(item.other_team)) \
            if item.action == TRADED else item.other_team
        note = st.text_input("Note", value=item.note, key=f"{name}_note", max_chars=roster.NOTE_LIMIT)
        ended = st.date_input("Ends on", value=item.ended, key=f"{name}_ended", help="The first date it no longer holds. Empty: it holds.")
        if st.button("Save the correction", key=f"{name}_save", type="primary", disabled=not enabled):
            try:
                body = roster.body_of(item.action, athlete_id=item.athlete_id, athlete_name=item.athlete_name, team=item.team,
                                      other_team=other, start=start, until=until, note=note, minutes=item.minutes)
            except MarketError as error:
                st.error(str(error))
                return
            body.update(ended=ended.isoformat() if ended else None, **({"end_reason": item.end_reason or "Ended by you"} if ended else {}))
            if _save(current, [Change(ROSTER, item.key, body, entry.revision)], f"Corrected: {_sentence(body)}.", now):
                st.rerun()
        if st.button("Delete, it was a mistake", key=f"{name}_delete", type="tertiary", disabled=not enabled, help="Every version stays stored.") and _save(
                current, [Change(ROSTER, item.key, {**entry.body, "removed": True}, entry.revision)], "The entry is gone.", now):
            st.rerun()


def _list(current: AppPaths, entries: Sequence[Entry], today: date, now: datetime, enabled: bool) -> None:
    held, found = market_store.latest(entries, ROSTER), roster.items(entries)
    alive = [item for item in found if item.ended is None or item.ended > today]
    over = [item for item in found if item not in alive]
    st.markdown(f"**In force** · {len(alive)}")
    if not alive:
        st.caption("Nothing yet.")
    for item in alive[:MOST_LISTED]:
        with st.container(horizontal=True, vertical_alignment="center"):
            minutes = f", {item.minutes:.1f} min per game before" if item.minutes and item.new_team else ""
            note = f" · {item.note}" if item.note else ""
            back = " · now Uncertain" if item.action == OUT_UNTIL and item.until and item.until <= today else ""
            st.markdown(f"**{item.athlete_name}** · {item.team} · {item.text}{minutes}{back}  \n:small[:gray[from {item.start}{note}]]",
                        width="stretch")
            if st.button("End today", key=f"roster_end_{item.key}_{item.revision}", type="tertiary", disabled=not enabled) and _save(
                    current, [roster.end_change(held[item.key], today, "Ended by you")],
                    f"Ended: {item.athlete_name}. From today on he starts as the list says.", now):
                st.rerun()
            _edit(current, held[item.key], item, today, now, enabled)
    if over:
        with st.expander(f"Ended · {len(over)}"):
            for item in over[:MOST_LISTED]:
                st.markdown(f"- {item.athlete_name}, {item.team}: {item.text}, {item.start} to {item.ended}. {item.end_reason}")


def render(current: AppPaths, entries: Sequence[Entry], *, enabled: bool, now: datetime) -> None:
    today, rows = _today(now), _season()
    st.caption("For news that holds for many games. The player is Out in every game of his team from the date you enter, with the reason "
               "beside his name, until you end it or he plays. A status you set in one game wins for that game. A traded core player "
               "still counts in the flag until the minutes rule drops him: the Q1 correction was measured that way.")
    if not rows:
        st.info("The players of this season are not listed yet. Daily Update lists them.")
    _proposals(current, entries, rows, today, now, enabled)
    _entry(current, rows, today, now, enabled)
    _list(current, entries, today, now, enabled)
