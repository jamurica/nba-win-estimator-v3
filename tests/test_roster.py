"""Roster changes, the notes behind Clean and Check, and the facts from the box scores."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import pytest

from nba_win_estimator import (
    game_notes,
    market_store,
    player_status,
    roster,
    season_players,
)
from nba_win_estimator.current_data import LEAGUE_ZONE
from nba_win_estimator.market_store import ROSTER, Change, Entry, MarketError
from nba_win_estimator.q1_absence import CoreIndex

NOW = datetime(2026, 12, 30, 18, 0, tzinfo=UTC)
DAY = date(2026, 12, 30)
ONE = timedelta(days=1)
GAME = {"fixture_id": "g1", "game_date": "2026-12-30", "away_team_id": "BOS", "home_team_id": "DEN"}


def entry(body, key="r1", at=NOW, revision=1, kind=ROSTER):
    return Entry(1, kind, key, revision, at, body)


def body(action=roster.OUT_SEASON, **more):
    return roster.body_of(action, **{"athlete_id": "7", "athlete_name": "Star Player", "team": "DEN", "start": DAY, **more})


def player(name="Star Player", athlete="7", group="core", status="Available", **more):
    return {"athlete_id": athlete, "athlete_name": name, "player_group": group, "status": status, **more}


def test_an_entry_needs_its_own_fields_only():
    assert body()["until"] is None and body(until=DAY + ONE)["until"] is None  # Fields of another choice are dropped.
    for wrong, text in (({"athlete_name": " "}, "Choose the player"), ({"team": ""}, "choose the team"),
                        ({"action": roster.TRADED}, "choose the new team"), ({"start": None}, "enter the date"),
                        ({"action": roster.TRADED, "other_team": "DEN"}, "the same"),
                        ({"action": roster.OUT_UNTIL}, "until which he is out"),
                        ({"action": roster.OUT_UNTIL, "until": DAY}, "until which he is out")):
        with pytest.raises(MarketError, match=text):
            body(**wrong)


def test_one_trade_holds_for_both_teams_and_adds_nobody():
    items = roster.items([entry(body(roster.TRADED, other_team="BOS", minutes=33.8))])
    marked = roster.mark([player()], items, "DEN", DAY)
    assert marked[0]["roster_status"] == "Out" and marked[0]["roster"] == "traded to BOS"
    assert player_status.default_status(marked[0]) == "Out" and len(marked) == 1
    assert roster.mark([player()], items, "BOS", DAY)[0].get("roster_status") is None
    assert [item.minutes for item in roster.joined(items, "BOS", DAY)] == [33.8] and not roster.joined(items, "DEN", DAY)
    assert roster.mark([player()], items, "DEN", DAY - ONE)[0].get("roster_status") is None


def test_out_until_a_date_ends_as_uncertain():
    item, = roster.items([entry(body(roster.OUT_UNTIL, until=DAY + 3 * ONE))])
    assert [item.status(DAY + number * ONE) for number in (0, 2, 3, 9)] == ["Out", "Out", "Uncertain", "Uncertain"]


def test_a_status_of_one_game_wins_and_an_ended_entry_gives_the_default_back():
    items = roster.items([entry(body())])
    unclicked = player_status.clean_players([player()], "home")
    assert roster.apply(unclicked, items, "DEN", DAY)[0]["status"] == "Out"
    clicked = [player(roster_status="Out", status="Available", clicked=True)]
    assert roster.apply(clicked, items, "DEN", DAY)[0]["status"] == "Available"
    saved = player_status.clean_players(roster.apply(unclicked, items, "DEN", DAY), "home")
    assert not saved[0]["clicked"]
    assert roster.apply(saved, [], "DEN", DAY)[0]["status"] == "Available"


def test_a_saved_row_counts_the_entry_at_once_but_not_after_the_game_began():
    row = {**GAME, "home_checked": True, "home_missing": "0", "home_out": [], "away_checked": False,
           "home_players": player_status.clean_players([player(), player("Other", "8")], "home")}
    entries = [entry(body())]
    seen = roster.seen_row(row, entries, NOW, NOW + ONE)
    assert (seen["home_missing"], seen["home_out"]) == ("1", ["Star Player"]) and row["home_missing"] == "0"
    # The game began before the entry was saved: it keeps what it had.
    assert roster.seen_row(row, entries, NOW + ONE, NOW - timedelta(minutes=1)) == row
    unchecked = {**row, "home_checked": False}
    assert roster.seen_row(unchecked, entries, NOW, None) == unchecked  # The flag still needs one click.


def test_the_import_gets_the_overlay_and_a_damaged_file_stops_nothing(tmp_path):
    rows = [{**GAME, "home_missing": "0", "players": {"home": player_status.clean_players([player()], "home")},
             "typed_at_utc": (NOW - ONE).isoformat()}]
    fixtures = [{"fixture_id": "g1", "tipoff_utc": (NOW + ONE).isoformat()}]
    path = market_store.store_path(tmp_path)
    assert roster.with_entries(tmp_path, rows, fixtures, NOW) == (rows, "")
    market_store.save(path, [Change(ROSTER, "r1", body())], now=NOW)
    (seen,), problem = roster.with_entries(tmp_path, rows, fixtures, NOW)
    assert (seen["home_missing"], problem) == ("1", "") and seen["typed_at_utc"].startswith("2026-12-30T18:00")
    path.write_bytes(b"damaged" * 200)
    same, problem = roster.with_entries(tmp_path, rows, fixtures, NOW)
    assert same == rows and "were not used" in problem


# --- Box scores ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Line:
    athlete_id: str
    name: str
    minutes: float

    @property
    def played(self):
        return self.minutes > 0


@dataclass(frozen=True)
class Box:
    game_id: str
    team_id: str
    game_date: date
    season_end_year: int
    lines: tuple

    def minutes(self):
        return {line.athlete_id: line.minutes for line in self.lines if line.played}


def world(trade_after=6, games=12):
    """DEN and BOS play every day; player 7 moves from DEN to BOS after some games. The last game is the day before DAY."""
    boxes = {}
    for number in range(games):
        day = DAY - (games - number) * ONE
        for team in ("DEN", "BOS"):
            lines = [Line(f"{team}{place}", f"{team} {place}", 30.0 - place) for place in range(8)]
            if (team == "DEN") == (number < trade_after):
                lines[7] = Line("7", "Star Player", 35.0)
            boxes[f"x{number}", team] = Box(f"x{number}", team, day, 2027, tuple(lines))
    return CoreIndex(boxes)


def test_a_move_is_read_from_the_box_scores_and_becomes_a_fact():
    index = world()
    move, = season_players.moves(index, 2027)
    assert (move.old, move.new, move.was_listed, move.day) == ("DEN", "BOS", True, DAY - 6 * ONE)
    facts = season_players.game_facts(index, {**GAME, "season_end_year": 2027}, [move], "2026-12-29")["sides"]
    assert facts["home"]["left"] == ["Star Player"] == facts["away"]["joined"] and facts["home"]["games"] == 12
    # Eleven games ago is no longer one of the last ten.
    old = season_players.moves(world(1), 2027)
    facts = season_players.game_facts(world(1), {**GAME, "season_end_year": 2027}, old, "")["sides"]
    assert facts["home"]["left"] == [] == facts["away"]["joined"]
    row = next(row for row in season_players.player_rows(index, 2027, "x", [move]) if row["athlete_id"] == "7")
    assert (row["team_id"], row["games"], row["minutes_per_game"], row["moved_from"]) == ("BOS", 12, 35.0, "DEN")


def test_a_player_who_played_ends_his_entry_but_not_by_playing_for_the_new_team():
    appearances = season_players.appearances(world(), 2027)
    start = DAY - 9 * ONE
    early = NOW - 20 * ONE
    out = [entry(body(start=start), at=early)]
    changes, told = roster.played_since(out, appearances, {}, DAY)
    assert changes[0].body["ended"] == DAY.isoformat() and "the entry is ended" in told[0]
    traded = [entry(body(roster.TRADED, other_team="BOS", start=DAY - 6 * ONE), at=early)]
    assert roster.played_since(traded, appearances, {}, DAY) == ([], [])
    by_name = [entry(body(athlete_id="", start=start), at=early)]
    assert roster.played_since(by_name, appearances, {"7": "Star Player"}, DAY)[1]
    rows = [{"athlete_id": "7", "athlete_name": "Star Player", "team_id": "BOS", "moved_from": "DEN", "was_listed": "Yes"}]
    assert roster.proposals(rows, []) == rows and roster.proposals(rows, roster.items(traded)) == []


def test_the_game_in_which_he_was_hurt_does_not_end_the_entry():
    night = DAY - ONE
    appearances = {"7": [(night, "DEN")]}
    during = datetime(night.year, night.month, night.day, 23, tzinfo=LEAGUE_ZONE)
    out = [entry(body(start=night), at=during)]
    assert roster.played_since(out, appearances, {}, DAY) == ([], [])
    assert roster.played_since(out, appearances, {}, DAY, {("DEN", night): during - timedelta(hours=2)}) == ([], [])
    assert roster.played_since(out, appearances, {}, DAY, {("DEN", night): during + timedelta(minutes=30)})[1]  # Saved before it.
    assert roster.played_since(out, {"7": [(DAY, "DEN")]}, {}, DAY)[1]


def test_the_note_about_a_new_player_ends_with_his_first_game_and_a_wrong_trade_leaves_no_trace():
    found = roster.items([entry(body(roster.TRADED, other_team="BOS", start=DAY - 6 * ONE))])
    row = {"athlete_id": "7", "athlete_name": "Star Player", "team_id": "BOS"}
    assert roster.joined(found, "BOS", DAY, [{**row, "last_played": (DAY - 9 * ONE).isoformat()}]) == found
    assert roster.joined(found, "BOS", DAY, [{**row, "last_played": (DAY - ONE).isoformat()}]) == []
    assert roster.window_items(found, "BOS", DAY, None)
    wrong = roster.items([entry({**body(roster.TRADED, other_team="BOS"), "ended": DAY.isoformat(), "end_reason": "He played on x"})])
    assert roster.window_items(wrong, "BOS", DAY + ONE, None) == []


# --- Clean or Check --------------------------------------------------------------------------------------------


FACTS = {"sides": {side: {"games": 30, "since": (DAY - 20 * ONE).isoformat(), "joined": [], "left": []}
                   for side in ("home", "away")}}


def sides(home=(), away=(), **more):
    return {"home": game_notes.Side("DEN", more.get("home_checked", True), tuple(home)),
            "away": game_notes.Side("BOS", more.get("away_checked", True), tuple(away))}


def test_a_game_is_clean_only_without_any_reason():
    why = lambda *args: game_notes.reasons(GAME, *args)  # noqa: E731
    assert why(sides([player()], [player("Other", "8", "rotation")]), FACTS, []) == []
    assert game_notes.verdict([]) == "Clean" and game_notes.verdict(["x"]) == "Check"
    assert why(sides([player(status="Uncertain")]), FACTS, []) == ["DEN: Star Player Uncertain, which our full-game forecast does not contain"]
    assert why(sides(away=[player("Six", "9", "rotation", "Out")]), FACTS, []) == ["BOS: Six Out, which our full-game forecast does not contain"]
    assert why(sides(away_checked=False), FACTS, []) == ["BOS: absences not checked"]
    long = player(group="long_absence", status="Uncertain", missed_games=12)
    assert why(sides([long]), FACTS, []) == ["DEN: Star Player may play for the first time after a long absence"]
    assert why(sides([{**long, "status": "Out"}]), FACTS, []) == []
    few = {"sides": {**FACTS["sides"], "home": {**FACTS["sides"]["home"], "games": 9, "joined": ["New Man"]}}}
    assert why(sides(), few, []) == ["DEN: only 9 games this season", "DEN: New Man joined within the last 10 games"]
    assert len(why(sides(), None, [])) == 2 and all("not known" in text for text in why(sides(), None, []))
    trade = [entry(body(roster.TRADED, other_team="BOS"))]
    assert why(sides(), FACTS, trade) == ["BOS: Star Player joined (traded to BOS)", "DEN: Star Player left (traded to BOS)"]


def test_a_mark_counts_only_before_tipoff_and_for_a_team_only_until_its_date():
    tip = NOW + timedelta(hours=5)
    game = game_notes.mark_change([], "new coach", game=GAME, note="since Monday")
    team = game_notes.mark_change([], "illness in the team", team="BOS", start=DAY, until=DAY + ONE)
    entries = [entry(change.body, change.key, NOW, kind=market_store.MARK) for change in (game, team)]
    found = [mark.text for mark in game_notes.marks_of(entries, GAME, tip)]
    assert found == ["marked by you: new coach, since Monday", "marked by you: illness in the team (BOS)"]
    assert game_notes.marks_of(entries, GAME, NOW) == [] and len(game_notes.late_marks(entries, GAME, NOW)) == 2
    assert len(game_notes.marks_of(entries, {**GAME, "fixture_id": "g2", "game_date": "2026-12-31"}, None)) == 1
    assert game_notes.marks_of(entries, {**GAME, "fixture_id": "g2", "game_date": "2027-01-01"}, None) == []
    gone = game_notes.unmark_change(entries, game.key)
    assert not gone.body["active"] and game_notes.unmark_change([], game.key) is None
    with pytest.raises(MarketError, match="reason"):
        game_notes.mark_change([], "bad luck", game=GAME)
