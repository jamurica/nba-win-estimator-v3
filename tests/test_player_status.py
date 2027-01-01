"""Player statuses: who is listed, which lineups stay open, what they do to a price, and what the journal keeps."""

import sqlite3
from contextlib import closing
from datetime import date, timedelta
from itertools import product

import pytest
from q1_synthetic import (
    FINAL_SEEN,
    HISTORY,
    ISSUE,
    LABELS,
    MAIN,
    OTHER,
    TIP,
    base_row,
    entry,
    final,
    observation,
    scheduled,
    synthetic_payload,
)

from nba_win_estimator import player_status
from nba_win_estimator.bias_pricing import (
    CASES_METHOD,
    METHOD,
    METHOD_LABELS,
    PREVIOUS_METHOD,
    by_method,
)
from nba_win_estimator.closing_lines import clv_cases
from nba_win_estimator.closing_lines import evaluation_rows as clv_rows
from nba_win_estimator.forecast_ledger import read_snapshot, settle_results
from nba_win_estimator.player_status import (
    AVAILABLE,
    CORE,
    LONG_ABSENCE,
    OUT,
    ROTATION,
    UNCERTAIN,
    clean_players,
    lineup_cases,
    listed_players,
    long_absences,
)
from nba_win_estimator.q1_absence import CoreIndex
from nba_win_estimator.q1_data import PlayerLine, TeamPlayers
from nba_win_estimator.q1_live import (
    Q1Context,
    api_reports,
    base_rows,
    issue_q1,
    lists_by_side,
    record_q1,
)
from nba_win_estimator.q1_market import (
    MARKETS,
    Q1Settings,
    case_rows,
    forecast_rows,
    import_q1_inputs,
    journal_rows,
    market_evaluation_rows,
    plan_q1_import,
    settle_q1,
)
from nba_win_estimator.q1_operational import Q1Model

START = date(2025, 10, 21)
MODEL = Q1Model.from_bytes(synthetic_payload())
RANK = {"PASS": 0, "B": 1, "A": 2}


# --- Lists ----------------------------------------------------------------------------------------------------------


def _box(game, day, team, minutes, season=2026):
    lines = tuple(PlayerLine(name, f"Player {name}", played or None, False, 2 if played else None)
                  for name, played in sorted(minutes.items()))
    return TeamPlayers(game, day, season, team, "home", lines)


ROTATION_MINUTES = {"star": 38.0, "p2": 34.0, "p3": 32.0, "p4": 30.0, "p5": 28.0, "p6": 22.0, "p7": 18.0, "p8": 14.0,
                    "p9": 9.0, "p10": 6.0}


def _day(index):
    return START + timedelta(days=2 * index)


def _season(played, *, team="BOS", season=2026, first=0, prefix="g", minutes=ROTATION_MINUTES):
    """One game every other day. ``played`` says for each game whether the star played."""
    return {(f"{prefix}{index}", team): _box(f"{prefix}{index}", _day(first + index), team,
                                             {name: value for name, value in minutes.items()
                                              if name != "star" or present}, season)
            for index, present in enumerate(played)}


def _absences(played, **options):
    return long_absences(CoreIndex(_season(played, **options)), "BOS", 2026, _day(len(played)))


def test_the_eight_start_with_the_unchanged_core_five_and_short_lists_stay_short():
    index = CoreIndex(_season([True] * 12))
    rows = listed_players(index, "BOS", 2026, _day(12))
    assert [row["athlete_id"] for row in rows] == ["star", "p2", "p3", "p4", "p5", "p6", "p7", "p8"]
    assert [row["player_group"] for row in rows] == [CORE] * 5 + [ROTATION] * 3
    core = index.core("BOS", 2026, _day(12))
    assert [row["athlete_id"] for row in rows[:5]] == [player.athlete_id for player in core.players]
    few = CoreIndex(_season([True] * 12, minutes={"star": 40.0, "p2": 40.0, "p3": 30.0, "p4": 20.0, "p5": 10.0, "p6": 5.0}))
    assert len(listed_players(few, "BOS", 2026, _day(12))) == 6
    assert listed_players(index, "NYK", 2026, _day(12)) == []


def test_a_long_absence_needs_ten_missed_games():
    assert _absences([True] * 6 + [False] * 9) == []
    found, = _absences([True] * 6 + [False] * 10)
    assert (found.athlete_id, found.missed_games, found.first_missed, found.returned_on) == ("star", 10, _day(6), None)
    rows = listed_players(CoreIndex(_season([True] * 6 + [False] * 10)), "BOS", 2026, _day(16))
    assert [row["athlete_id"] for row in rows if row["player_group"] == LONG_ABSENCE] == ["star"]
    assert player_status.default_status(rows[-1]) == OUT and player_status.default_status(rows[0]) == AVAILABLE
    assert "star" not in {row["athlete_id"] for row in rows if row["player_group"] != LONG_ABSENCE}


def test_an_absence_from_the_start_of_the_season_counts_from_the_core_of_the_season_before():
    before = _season([True] * 15, season=2025, first=-120, prefix="old")
    index = CoreIndex(before | _season([False] * 10))
    found, = long_absences(index, "BOS", 2026, _day(10))
    assert (found.missed_games, found.first_missed) == (10, START)
    assert long_absences(CoreIndex(before | _season([False] * 9)), "BOS", 2026, _day(9)) == []
    # Somebody nobody has seen here before was never in the core five.
    assert long_absences(CoreIndex(_season([False] * 10)), "BOS", 2026, _day(10)) == []


def test_after_the_first_game_back_he_stays_listed_until_the_minutes_rule_takes_him():
    away = [True] * 6 + [False] * 12
    found, = _absences([*away, True])
    assert (found.missed_games, found.returned_on) == (12, _day(18))
    counts = [len(_absences([*away, *[True] * games])) for games in range(1, 9)]
    assert counts[0] == 1 and counts[-1] == 0 and counts == sorted(counts, reverse=True)
    # He is among the eight from there on, so a later bad spell does not bring the old absence back.
    index = CoreIndex(_season([*away, *[True] * 8]))
    assert "star" in {row["athlete_id"] for row in listed_players(index, "BOS", 2026, _day(26))}
    assert _absences([*away, *[True] * 8, *[False] * 9]) == []


def test_only_the_latest_long_absence_counts_and_by_its_own_first_date():
    away = [True] * 6 + [False] * 12
    # Back for one game and gone again: after nine missed games the first absence is still the latest long one, and
    # after ten the new one is judged on its own date, when the minutes rule did not have him in the core five.
    assert _absences([*away, True, *[False] * 9])[0].returned_on == _day(18)
    assert _absences([*away, True, *[False] * 10]) == []


def test_a_player_who_last_played_for_another_team_is_not_listed():
    boxes = _season([True] * 6 + [False] * 12)
    moved = {("x", "NYK"): _box("x", _day(10), "NYK", {"star": 30.0})}
    assert long_absences(CoreIndex(boxes | moved), "BOS", 2026, _day(18)) == []
    # Traded back: his first game for the team again is not a return from an absence.
    back = {("g18", "BOS"): _box("g18", _day(18), "BOS", ROTATION_MINUTES)}
    assert long_absences(CoreIndex(boxes | moved | back), "BOS", 2026, _day(19)) == []
    assert len(long_absences(CoreIndex(boxes | back), "BOS", 2026, _day(19))) == 1


def test_only_earlier_dates_decide_the_list():
    boxes = _season([True] * 6 + [False] * 12)
    later = {("late", "BOS"): _box("late", _day(18), "BOS", ROTATION_MINUTES)}
    index, extended = CoreIndex(boxes), CoreIndex(boxes | later)
    assert listed_players(index, "BOS", 2026, _day(18)) == listed_players(extended, "BOS", 2026, _day(18))


# --- Statuses and cases ---------------------------------------------------------------------------------------------


def player(name, status=AVAILABLE, group=CORE, **values):
    default = OUT if group == LONG_ABSENCE else AVAILABLE
    return {"athlete_id": name, "athlete_name": f"Player {name}", "player_group": group, "status": status,
            "clicked": status != default, **values}


def away_star(status=AVAILABLE, missed=14, **values):
    return player("star", status, LONG_ABSENCE, missed_games=missed, **values)


def test_typed_statuses_are_checked():
    good = clean_players([player("a", UNCERTAIN), player("b", OUT, ROTATION), away_star(missed="14")], "home")
    assert [row["status"] for row in good] == [UNCERTAIN, OUT, AVAILABLE] and good[2]["missed_games"] == 14
    for rows, message in (
        ([player("a", "Doubtful")], "Available, Uncertain or Out"), ([player("a"), player("a")], "each player once"),
        ([player("a", group="bench")], "no player group"), ([away_star(missed=9)], "no long absence"),
        ([player(str(number)) for number in range(6)], "At most 5"), ("abc", "list of players"),
        ([{"status": OUT, "player_group": CORE}], "the name of each player"),
    ):
        with pytest.raises(ValueError, match=message):
            clean_players(rows, "home")


def _flags(home_out, home_uncertain, away_out, away_uncertain):
    stored = {}
    for side, out, uncertain in (("home", home_out, home_uncertain), ("away", away_out, away_uncertain)):
        rows = [player(f"{side}{index}", OUT) for index in range(out)]
        rows += [player(f"{side}u{index}", UNCERTAIN) for index in range(uncertain)]
        if found := player_status.case_players(rows):
            stored[side] = found
    return lineup_cases(("0", "1", "2+")[min(home_out, 2)], ("0", "1", "2+")[min(away_out, 2)], stored)


def test_every_combination_reduces_to_at_most_nine_pairs_of_flags():
    labels = ("0", "1", "2+")
    for home_out, away_out in product(range(6), repeat=2):
        for home_uncertain, away_uncertain in product(range(6 - home_out), range(6 - away_out)):
            cases = _flags(home_out, home_uncertain, away_out, away_uncertain)
            # Written out by hand: every subset of the uncertain players may miss the game.
            expected = {(labels[min(home_out + a, 2)], labels[min(away_out + b, 2)])
                        for a in range(home_uncertain + 1) for b in range(away_uncertain + 1)}
            assert {case.flags for case in cases} == expected and len(cases) == len(expected) <= 9
            assert cases[0].main and cases[0].flags == (labels[min(home_out, 2)], labels[min(away_out, 2)])
            assert sum(case.main for case in cases) == 1


def test_the_words_of_the_cases():
    words = [case.who for case in _flags(0, 2, 0, 1)]
    assert words[0] == "Player homeu0, Player homeu1 play; Player awayu0 plays"
    assert "1 of Player homeu0, Player homeu1 out; Player awayu0 out" in words
    assert [case.who for case in _flags(1, 2, 0, 0)] == [
        "Player homeu0, Player homeu1 play", "at least 1 of Player homeu0, Player homeu1 out"]
    assert [case.who for case in _flags(2, 1, 0, 0)] == ["Player homeu0 either way"]


# --- Prices ---------------------------------------------------------------------------------------------------------


def load(version):
    if version != MODEL.model_version:
        raise ValueError("Unknown Q1 model")
    return MODEL


def _issued(tmp_path, name="journal"):
    ledger = tmp_path / f"{name}.sqlite3"
    scheduled(ledger)
    issue_q1(ledger, Q1Context(model=MODEL, labels=LABELS), upcoming=[observation(MAIN), observation(OTHER)],
             bases=base_rows([base_row(MAIN), base_row(OTHER)], [base_row(MAIN, ensemble=True)]), history=HISTORY,
             issued_at=ISSUE)
    return ledger


def _import(ledger, *entries, minutes=5, settings=None, listed=None):
    return import_q1_inputs(ledger, entries, settings or Q1Settings(), load=load, listed=listed,
                            now=ISSUE + timedelta(minutes=minutes))


def _typed(home=(), away=(), **values):
    """An entry with statuses: the flags are the core players marked Out, as the store derives them."""
    flags = {f"{side}_missing": ("0", "1", "2+")[min(len(player_status.core_out(rows)), 2)]
             for side, rows in (("home", home), ("away", away))}
    return entry(MAIN, **{"total_line": 54.5, "home_line": 27.5, "away_line": 27.5, **flags, **values},
                 players={side: list(rows) for side, rows in (("home", home), ("away", away)) if rows},
                 typed_at_utc="2026-12-01T19:00:00+00:00")


def _signal(ledger):
    return read_snapshot(ledger, now=FINAL_SEEN).q1_signals[-1]


def _rows(ledger, table):
    with closing(sqlite3.connect(ledger)) as connection:
        return connection.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()


TABLES = ("q1_forecasts", "q1_model_forecasts", "q1_inputs", "q1_signals", "forecasts", "fixture_observations")


def test_without_an_uncertain_or_returning_player_every_stored_row_is_the_same(tmp_path):
    plain, typed = _issued(tmp_path, "plain"), _issued(tmp_path, "typed")
    _import(plain, _typed(home_missing="1"))
    listed = [player("a", OUT), player("b"), player("c", UNCERTAIN, ROTATION), player("d", OUT, ROTATION), away_star(OUT)]
    _, report = _import(typed, _typed(home=listed, away=[player("x")]))
    for table in TABLES:
        assert _rows(plain, table) == _rows(typed, table), table
    assert "cases_method" not in _signal(typed) and "case_players" not in read_snapshot(typed, now=TIP).q1_inputs[0]
    assert report.statuses == 6 and len(read_snapshot(typed, now=TIP).player_statuses) == 6
    # The plain journal has no new table at all.
    with closing(sqlite3.connect(plain)) as connection:
        names = {name for (name,) in connection.execute("SELECT name FROM sqlite_master")}
    assert not names & {"player_statuses", "player_appearances"}


@pytest.mark.usefixtures("certain_bias")
def test_an_uncertain_player_prices_every_case_with_the_flags_forecast(tmp_path):
    ledger = _issued(tmp_path)
    _import(ledger, _typed(home=[player("a", UNCERTAIN), player("b", OUT)], away=[player("x", UNCERTAIN)]))
    signal = _signal(ledger)
    assert signal["flag_status"] == "confirmed" and signal["b0_offsets"] == pytest.approx(signal["cases"][0]["points"])
    assert [(case["home_missing"], case["away_missing"]) for case in signal["cases"]] == [
        ("1", "0"), ("1", "1"), ("2+", "0"), ("2+", "1")]
    # Each case has the forecast, and the price of the stored side, that the flags alone would get.
    for number, case in enumerate(signal["cases"]):
        alone = _issued(tmp_path, f"alone{number}")
        _import(alone, entry(MAIN, total_line=54.5, home_line=27.5, away_line=27.5, home_missing=case["home_missing"],
                             away_missing=case["away_missing"]))
        other = _signal(alone)
        assert case["points"] == pytest.approx(other["b0_offsets"])
        for market in MARKETS:
            priced, same = signal["markets"][market], other["markets"][market]
            assert priced["cases"][number]["side"] == same["side"]
            if priced["side"] == same["side"]:
                assert priced["cases"][number]["ev_robust"] == same["ev_robust"]
    for market in MARKETS:
        priced = signal["markets"][market]
        assert priced["ev_robust"] == min(case["ev_robust"] for case in priced["cases"])
        # The price itself is the plain method's, under its own name, so that v5.2 still reads the line.
        assert priced["cases_method"] == CASES_METHOD == signal["cases_method"]
        assert priced["method"] == METHOD == signal["method"]
        assert priced["main"]["ev_robust"] == priced["cases"][0]["ev_robust"]
        assert priced["forecast"] == pytest.approx(signal["b0_offsets"][market])


def _grades(ledger):
    return {market: priced["tier"] for market, priced in _signal(ledger)["markets"].items()}


def _planned(snapshot, settings, **rows):
    """The signal an import would store, without writing it."""
    records, report = plan_q1_import(snapshot, [_typed(**rows)], settings, recorded_at=ISSUE + timedelta(minutes=5),
                                     load=load)
    assert not report.issues
    return records.signals[0]


@pytest.mark.usefixtures("certain_bias")
def test_a_lower_grade_names_the_player_it_depends_on(tmp_path):
    settings = Q1Settings(a_ev=0.10, b_ev=0.0)
    snapshot = read_snapshot(_issued(tmp_path), now=TIP)
    found = set()
    for line in (value / 2 for value in range(100, 125)):
        priced = _planned(snapshot, settings, home=[player("a", UNCERTAIN), player("b", UNCERTAIN)],
                          away=[player("x")], total_line=line)["markets"]["total"]
        lowered = priced["tier"] != priced["main"]["tier"]
        assert lowered == (priced["tier_reason"] == "depends on Player a, Player b")
        assert lowered or priced["tier_reason"] == priced["main"]["tier_reason"]
        against = any(case["side"] != priced["side"] for case in priced["cases"])
        assert not against or priced["tier"] == "PASS"
        found.add((lowered, against))
    assert {(True, False), (False, False)} <= found


@pytest.mark.usefixtures("certain_bias")
def test_property_one_more_uncertain_player_never_raises_a_grade(tmp_path):
    """Every core lineup of both teams with up to two uncertain players a side, on lines around the forecast."""
    settings = Q1Settings(a_ev=0.05, b_ev=0.0)
    snapshot = read_snapshot(_issued(tmp_path), now=TIP)
    grades = {}
    for home_out, home_uncertain, away_out, away_uncertain in product(range(3), range(3), range(2), range(3)):
        rows = {side: [player(f"{side}{index}", OUT) for index in range(out)]
                + [player(f"{side}u{index}", UNCERTAIN) for index in range(uncertain)]
                + [player(f"{side}p{index}") for index in range(5 - out - uncertain)]
                for side, out, uncertain in (("home", home_out, home_uncertain), ("away", away_out, away_uncertain))}
        grades[home_out, home_uncertain, away_out, away_uncertain] = {
            shift: {market: (RANK[priced["tier"]], priced["ev_robust"]) for market, priced in _planned(
                snapshot, settings, **rows, total_line=55.5 + shift, home_line=28.5 + shift,
                away_line=27.5 + shift)["markets"].items()} for shift in (-2, 0, 2)}
    compared = lower = 0
    for (home_out, home_uncertain, away_out, away_uncertain), graded in grades.items():
        for more in ((home_out, home_uncertain + 1, away_out, away_uncertain),
                     (home_out, home_uncertain, away_out, away_uncertain + 1)):
            for shift, markets in grades.get(more, {}).items():
                for market, (rank, value) in markets.items():
                    assert rank <= graded[shift][market][0] and value <= graded[shift][market][1]
                    compared, lower = compared + 1, lower + (rank < graded[shift][market][0])
    assert compared > 600 and lower > 10


# --- Returns --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("status", [AVAILABLE, UNCERTAIN])
def test_a_first_game_back_grades_every_line_pass_and_changes_no_number(tmp_path, status):
    ledger, plain = _issued(tmp_path), _issued(tmp_path, "plain")
    _import(ledger, _typed(home=[player("a"), away_star(status)], away=[player("x")]))
    _import(plain, _typed())
    signal, other = _signal(ledger), _signal(plain)
    for market in MARKETS:
        priced, same = signal["markets"][market], other["markets"][market]
        assert priced["tier"] == "PASS" and priced["tier_reason"] == "Player star returns after 14 missed games"
        assert priced["main"] == {name: same[name] for name in ("ev_robust", "tier", "tier_reason")}
        assert {name: priced[name] for name in same if name not in ("tier", "tier_reason")} == {
            name: value for name, value in same.items() if name not in ("tier", "tier_reason")}
    snapshot = read_snapshot(ledger, now=TIP)
    assert (snapshot.q1_inputs[0]["home_missing"], snapshot.q1_inputs[0]["flag_status"]) == ("0", "confirmed")
    row = next(row for row in snapshot.player_statuses if row["player_group"] == LONG_ABSENCE)
    assert (row["missed_games"], row["status"], row["source"], row["clicked"]) == (14, status, "typed", True)


def test_a_return_cancelled_before_tipoff_prices_the_lines_again(tmp_path):
    ledger, plain = _issued(tmp_path), _issued(tmp_path, "plain")
    _import(ledger, _typed(home=[away_star(AVAILABLE)]))
    _import(ledger, _typed(home=[away_star(OUT)]), minutes=60)
    _import(plain, _typed(), minutes=60)
    snapshot = read_snapshot(ledger, now=TIP)
    assert [row["revision"] for row in snapshot.q1_inputs] == [1, 2] and snapshot.q1_inputs[1]["reason"] == "changed"
    assert _signal(ledger)["markets"] == _signal(plain)["markets"]
    assert [row["status"] for row in snapshot.player_statuses] == [AVAILABLE, OUT]


def _listed(**row):
    return lists_by_side([{"fixture_id": MAIN.game_id, "game_date": MAIN.game_date.isoformat(), "side": "home",
                           "athlete_id": "star", "athlete_name": "Player star", "player_group": LONG_ABSENCE,
                           "missed_games": "14", "returned_on": "", **row}])


def test_the_second_game_back_is_only_a_note(tmp_path):
    """Typed for both nights of a back-to-back: once the first night is played, the second one has its grades."""
    typed = _typed(home=[away_star(AVAILABLE)])
    ledger = _issued(tmp_path)
    _import(ledger, typed, listed=_listed(missed_games="15"))
    assert _signal(ledger)["markets"]["total"]["tier_reason"] == "Player star returns after 15 missed games"
    _, report = _import(ledger, typed, minutes=60, listed=_listed(returned_on="2026-11-30"))
    signal = _signal(ledger)
    assert report.recorded == 1 and "cases_method" not in signal and "cases" not in signal
    # The same when the minutes rule already has him, or he left the list for another reason.
    other = _issued(tmp_path, "other")
    _import(other, typed, listed=_listed(player_group=CORE, missed_games=""))
    assert "cases_method" not in _signal(other)
    # Lines saved later with a blank flag do not bring the return back either.
    kept = _issued(tmp_path, "kept")
    _import(kept, typed)
    later = {**entry(MAIN, total_line=55.5)}
    _import(kept, later, minutes=20)
    assert "returns after" in _signal(kept)["markets"]["total"]["tier_reason"]
    _import(kept, {**later, "total_line": 56.5}, minutes=30, listed=_listed(returned_on="2026-11-30"))
    assert "cases_method" not in _signal(kept)


# --- Import, record and evaluation ------------------------------------------------------------------------------------


def test_a_new_status_is_a_new_revision_and_the_same_one_is_not(tmp_path):
    ledger = _issued(tmp_path)
    _, first = _import(ledger, _typed(home=[player("a", UNCERTAIN), player("f", group=ROTATION)]))
    _, again = _import(ledger, _typed(home=[player("a", UNCERTAIN), player("f", group=ROTATION)]), minutes=6)
    assert (first.recorded, first.statuses, again.recorded, again.unchanged, again.statuses) == (1, 2, 0, 1, 0)
    # A status that cannot change a price is stored without a new revision.
    _, bench = _import(ledger, _typed(home=[player("a", UNCERTAIN), player("f", OUT, ROTATION)]), minutes=7)
    assert (bench.recorded, bench.statuses) == (0, 1)
    _, plays = _import(ledger, _typed(home=[player("a"), player("f", OUT, ROTATION)]), minutes=8)
    assert (plays.recorded, plays.statuses) == (1, 1)
    snapshot = read_snapshot(ledger, now=TIP)
    assert [row.get("case_players", {}).get("home", {}).get("uncertain") for row in snapshot.q1_inputs] == [
        [{"athlete_id": "a", "athlete_name": "Player a"}], None]
    assert [[row["status"] for row in snapshot.player_statuses if row["athlete_id"] == name] for name in "af"] == [
        [UNCERTAIN, AVAILABLE], [AVAILABLE, OUT]]
    with closing(sqlite3.connect(ledger)) as connection:
        for action in ("DELETE FROM player_statuses", "UPDATE player_statuses SET payload = '{}'"):
            with pytest.raises(sqlite3.DatabaseError, match="append-only"):
                connection.execute(action)


def test_the_first_status_makes_a_backup_and_keeps_the_journal_version(tmp_path):
    ledger = _issued(tmp_path)
    before = {table: _rows(ledger, table) for table in TABLES}
    _import(ledger, _typed(home=[player("a", UNCERTAIN)]))
    backup, = (ledger.parent / "backups").glob("*pre_statuses*")
    assert {table: _rows(backup, table) for table in TABLES} == before
    with closing(sqlite3.connect(ledger)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (5,)
    _import(ledger, _typed(home=[player("a")]), minutes=9)
    assert len(list((ledger.parent / "backups").glob("*pre_statuses*"))) == 1


def test_a_flag_typed_without_statuses_clears_them_and_a_blank_one_keeps_them(tmp_path):
    ledger = _issued(tmp_path)
    _import(ledger, _typed(home=[player("a", UNCERTAIN)]))
    _import(ledger, entry(MAIN, total_line=56.5), minutes=6)
    kept = read_snapshot(ledger, now=TIP).q1_inputs[-1]
    assert (kept["home_missing"], kept["case_players"]["home"]["uncertain"][0]["athlete_id"]) == ("0", "a")
    _import(ledger, entry(MAIN, home_missing="0"), minutes=7)
    assert "case_players" not in read_snapshot(ledger, now=TIP).q1_inputs[-1]
    assert "cases_method" not in _signal(ledger)


def test_a_status_after_tipoff_is_stored_as_late_and_counts_nowhere(tmp_path):
    ledger = _issued(tmp_path)
    _import(ledger, _typed(home=[player("a", UNCERTAIN)]))
    _import(ledger, _typed(home=[player("a", OUT)]), minutes=6 * 60)
    snapshot = read_snapshot(ledger, now=FINAL_SEEN)
    assert [(row["status"], row["late"]) for row in snapshot.player_statuses] == [(UNCERTAIN, False), (OUT, True)]
    assert _signal(ledger)["status"].startswith("Recorded at or after tipoff") and "cases" not in _signal(ledger)
    record, = player_status.record_rows(snapshot)
    assert (record["status"], record["revisions"], record["used_in_evaluation"]) == (UNCERTAIN, 2, "Yes")
    assert player_status.evaluation_rows(snapshot, as_of=FINAL_SEEN)[0]["players"] == 1


def _boxes(played, team="BOS", day=None):
    return CoreIndex({(MAIN.game_id, team): _box(MAIN.game_id, day or MAIN.game_date, team, played, 2027)})


def test_box_scores_add_whether_each_player_appeared(tmp_path):
    ledger = _issued(tmp_path)
    _import(ledger, _typed(home=[player("a", UNCERTAIN), player("b", UNCERTAIN), player("f", UNCERTAIN, ROTATION),
                                 away_star(UNCERTAIN)], away=[player("x")]))
    settle_results(ledger, observations=[final()], now=FINAL_SEEN)
    # Another date is another game: its box says nothing here.
    record_q1(ledger, reports=(), now=FINAL_SEEN, index=_boxes({"a": 30.0}, day=MAIN.game_date + timedelta(days=1)))
    assert read_snapshot(ledger, now=FINAL_SEEN).player_appearances == []
    record_q1(ledger, reports=(), now=FINAL_SEEN, index=_boxes({"a": 30.0, "f": 12.0, "star": 8.0, "b": 0.0}))
    moment = FINAL_SEEN + timedelta(hours=1)
    record_q1(ledger, reports=(), now=moment, index=_boxes({"a": 30.0, "f": 12.0, "star": 8.0, "b": 0.0}))
    snapshot = read_snapshot(ledger, now=moment)
    assert {row["athlete_id"]: (row["appeared"], row["minutes"]) for row in snapshot.player_appearances} == {
        "a": (True, 30.0), "b": (False, None), "f": (True, 12.0), "star": (True, 8.0)}
    core, bench, back = player_status.evaluation_rows(snapshot, as_of=moment)
    assert [(row["players"], row["settled"], row["played"], row["did_not_play"]) for row in (core, bench, back)] == [
        (2, 2, 1, 1), (1, 1, 1, 0), (1, 1, 1, 0)]
    assert core["played_share"] is None and core["note"] == "No conclusion below 50 players (2 so far)"
    # A corrected box is a new row; the first one stays.
    record_q1(ledger, reports=(), now=moment + timedelta(hours=1), index=_boxes({"a": 30.0, "b": 5.0, "f": 12.0, "star": 8.0}))
    later = read_snapshot(ledger, now=moment + timedelta(hours=1))
    assert len(later.player_appearances) == 5
    assert player_status.evaluation_rows(later, as_of=moment)[0]["played"] == 2


def test_the_share_is_shown_from_fifty_players_on(tmp_path):
    def snapshot(count):
        base = {"fixture_id": "x", "game_date": "2026-12-01", "home_team_id": "BOS", "away_team_id": "PHI",
                "tipoff_utc": TIP.isoformat(), "side": "home", "team_id": "BOS", "player_group": CORE,
                "recorded_at_utc": ISSUE.isoformat(), "late": False, "missed_games": None, "returned_on": None,
                "clicked": True, "status": UNCERTAIN}
        rows = [{**base, "athlete_id": str(number), "athlete_name": str(number)} for number in range(count)]
        view = read_snapshot(tmp_path / "none")
        view.player_statuses.extend(rows)
        view.player_appearances.extend({**row, "appeared": number % 2 == 0, "minutes": 20.0}
                                       for number, row in enumerate(rows))
        return view

    assert player_status.evaluation_rows(snapshot(49), as_of=TIP)[0]["played_share"] is None
    row = player_status.evaluation_rows(snapshot(50), as_of=TIP)[0]
    assert (row["played_share"], row["note"]) == (0.5, "") and row["share_low95"] < 0.5 < row["share_high95"]


def test_views_and_evaluation_keep_the_methods_apart(tmp_path):
    ledger = _issued(tmp_path)
    _import(ledger, _typed(home=[player("a"), away_star()]), entry(OTHER, row=2, total_line=52.5, home_missing="0",
                                                                    away_missing="0"))
    settle_results(ledger, observations=[final(), final(OTHER)], now=FINAL_SEEN)
    record_q1(ledger, reports=api_reports([final(), final(OTHER)]), now=FINAL_SEEN)
    snapshot = read_snapshot(ledger, now=FINAL_SEEN)
    settled = settle_q1(snapshot)
    rows = market_evaluation_rows(settled, as_of=FINAL_SEEN)
    counted = {row["method"]: row["settled"] for row in rows
               if (row["window"], row["market"], row["flag_group"], row["segment"], row["data_status"]) == (
                   "all", "All", "All", "PASS", "Fresh")}
    assert counted[METHOD_LABELS[CASES_METHOD]] == counted["As recorded"] >= counted[METHOD_LABELS[METHOD]]
    journal = {row["fixture_id"]: row for row in journal_rows(settled)}
    row = journal[MAIN.game_id]
    assert row["pricing_method"] == METHOD_LABELS[CASES_METHOD] and row["uncertain_players"] is None
    assert row["returning_players"] == "Player star returns after 14 missed games"
    assert row["total_main_ev_robust"] == row["total_ev_robust"] and row["total_main_tier"] in RANK
    assert journal[OTHER.game_id]["pricing_method"] == METHOD_LABELS[METHOD]
    shown = next(item for item in forecast_rows(snapshot, settled, {}, now=FINAL_SEEN)
                 if item.get("fixture_id") == MAIN.game_id)
    assert shown["total_tier_reason"] == "Player star returns after 14 missed games"
    priced = _signal_of(snapshot, MAIN)["markets"]["total"]
    assert by_method(priced, METHOD)["tier"] == priced["main"]["tier"]
    assert by_method(priced, PREVIOUS_METHOD)["tier"] == priced["shadow"]["tier"]
    cases = clv_cases(snapshot)
    assert all(METHOD_LABELS[CASES_METHOD] in case.sides for case in cases)
    methods = {(row["market"], row["method"]) for row in clv_rows(cases, as_of=FINAL_SEEN)}
    assert ("Q1 total", METHOD_LABELS[CASES_METHOD]) in methods and ("Total", METHOD_LABELS[CASES_METHOD]) not in methods


def _signal_of(snapshot, fixture):
    return next(row for row in snapshot.q1_signals if row["fixture_id"] == fixture.game_id)


def test_the_case_table_marks_the_worst_case_of_each_line(tmp_path):
    ledger = _issued(tmp_path)
    _import(ledger, _typed(home=[player("a", UNCERTAIN)], away=[player("x", UNCERTAIN)], away_line=None))
    snapshot = read_snapshot(ledger, now=TIP - timedelta(minutes=1))
    rows = case_rows(snapshot, settle_q1(snapshot))
    assert len(rows) == 4 and [row["main"] for row in rows] == ["Yes", "", "", ""]
    for market in ("total", "home"):
        worst, = [row for row in rows if row[f"{market}_worst"] == "Yes"]
        assert worst[f"{market}_ev_robust"] == min(row[f"{market}_ev_robust"] for row in rows)
    assert all(row["away_line"] is None and row["away_q1"] is not None and not row["away_worst"] for row in rows)


def test_one_checked_team_prices_the_main_case_as_before(tmp_path):
    """The other team is not checked: the price stays plain B0 and the grade PASS, or the lowest case with the rule off."""
    for name, settings in (("on", Q1Settings()), ("off", Q1Settings(require_confirmed=False, a_ev=0.02, b_ev=-0.5))):
        ledger, plain = _issued(tmp_path, name), _issued(tmp_path, f"plain{name}")
        _import(plain, entry(MAIN, total_line=54.5, home_missing="0"), settings=settings)
        rows = {**_typed(home=[player("a", UNCERTAIN)], home_line=None, away_line=None), "away_missing": None}
        _import(ledger, rows, settings=settings)
        priced, same = _signal(ledger)["markets"]["total"], _signal(plain)["markets"]["total"]
        assert _signal(ledger)["priced_variant"] == "b0" and priced["forecast"] == same["forecast"]
        assert priced["main"]["ev_robust"] == same["ev_robust"] and priced["ev_robust"] <= same["ev_robust"]
        assert RANK[priced["tier"]] <= RANK[same["tier"]]


@pytest.mark.usefixtures("certain_bias")
def test_the_challenger_prices_the_cases_with_its_own_effects(tmp_path):
    from types import SimpleNamespace

    from nba_win_estimator.bias_pricing import BiasBook
    from nba_win_estimator.q1_market import price_input, ridge_row

    ledger = _issued(tmp_path)
    residuals = MODEL.distribution("ensemble", "b0_offsets", "total")
    model = SimpleNamespace(model_version="ridge-1", parameters_sha256="r" * 64, matches=lambda *_: True,
                            distribution=lambda *_: residuals,
                            shifts=lambda home, away: (-1.5 * (home or 0), -0.5 * (away or 0)))
    _import(ledger, _typed(home=[player("a", UNCERTAIN)]))
    snapshot = read_snapshot(ledger, now=TIP - timedelta(minutes=1))
    row = snapshot.q1_inputs[0]
    fixture = next(item for item in snapshot.fixtures if item["fixture_id"] == MAIN.game_id)
    ridge = ridge_row(fixture, model=model, base=(28.0, 27.0), feature_sha256="f" * 64, entry=row, generated_at=ISSUE)
    b0 = next(item for item in snapshot.q1_forecasts if item["fixture_id"] == MAIN.game_id and item["variant"] == "b0")
    signal = price_input(row, b0, None, lambda version: model if version == "ridge-1" else MODEL, Q1Settings(),
                         ridges=[ridge], active="ridge-1", book=BiasBook(snapshot))
    assert signal["priced_variant"] == "ridge"
    assert [case["points"]["home"] for case in signal["cases"]] == [28.0, 26.5]


# --- Found by the independent review ----------------------------------------------------------------------------------


def _unnamed(row):
    return {**row, "athlete_id": None}


def test_a_status_saved_by_name_belongs_to_the_player_the_newer_list_names_by_id(tmp_path):
    """The first import of this version writes the list with IDs after the statuses were saved from one without."""
    ledger, listed = _issued(tmp_path), lists_by_side([
        {"fixture_id": MAIN.game_id, "game_date": MAIN.game_date.isoformat(), "side": "home", "athlete_id": name,
         "athlete_name": f"Player {name}", "player_group": CORE} for name in "ab"])
    saved = [_unnamed(player("a", UNCERTAIN)), _unnamed(player("b", OUT))]
    _import(ledger, _typed(home=saved), listed=listed)
    assert {row["athlete_id"] for row in read_snapshot(ledger, now=TIP).player_statuses} == {"a", "b"}
    _, again = _import(ledger, _typed(home=[player("a", UNCERTAIN), player("b", OUT)]), minutes=9, listed=listed)
    assert (again.recorded, again.statuses) == (0, 0)
    # Stored by name, because no list with IDs existed at all: still one player in the record.
    other = _issued(tmp_path, "other")
    _import(other, _typed(home=saved))
    _import(other, _typed(home=[player("a", UNCERTAIN), player("b", OUT)]), minutes=9, listed=listed)
    snapshot = read_snapshot(other, now=TIP)
    assert len(player_status.record_rows(snapshot)) == 2
    assert player_status.evaluation_rows(snapshot, as_of=TIP)[0]["players"] == 1


@pytest.mark.parametrize("ids_first", [False, True])
def test_a_list_that_starts_or_stops_naming_ids_stores_no_new_revision(tmp_path, ids_first):
    """The day of the upgrade: imported by name, then updated with the list that holds IDs, then after tipoff."""
    ledger, long = _issued(tmp_path), {**away_star(AVAILABLE), "athlete_name": "Player star"}
    by_id = [player("a", UNCERTAIN), player("b", OUT), long]
    by_name = [_unnamed(row) for row in by_id]
    first, second = (by_id, by_name) if ids_first else (by_name, by_id)
    _import(ledger, _typed(home=first))
    for minutes in (9, 6 * 60):
        _, again = _import(ledger, _typed(home=second), minutes=minutes)
        assert (again.recorded, again.statuses) == (0, 0)
    # Another player under the same number of names is a change.
    _, other = _import(_issued(tmp_path, "other"), _typed(home=first))
    ledger = _issued(tmp_path, "changed")
    _import(ledger, _typed(home=first))
    _, changed = _import(ledger, _typed(home=[player("c", UNCERTAIN), *second[1:]]), minutes=9)
    assert (other.recorded, changed.recorded) == (1, 1)


def test_an_update_after_tipoff_stores_nothing_that_nobody_typed(tmp_path):
    """A started game is no longer in the newest list. What the journal knew of the absence stays."""
    typed, ledger = _typed(home=[away_star(AVAILABLE)]), _issued(tmp_path)
    _import(ledger, typed, listed=_listed())
    _import(ledger, typed, minutes=60, listed=_listed(returned_on="2026-11-30"))
    stored = read_snapshot(ledger, now=FINAL_SEEN)
    _, late = _import(ledger, typed, minutes=6 * 60, listed={})
    after = read_snapshot(ledger, now=FINAL_SEEN)
    assert (late.recorded, late.statuses) == (0, 0)
    assert (len(after.q1_inputs), len(after.player_statuses)) == (len(stored.q1_inputs), len(stored.player_statuses))
    # The same for a long absence nobody clicked, whose missed games have been counted on since it was saved.
    other = _issued(tmp_path, "other")
    _import(other, _typed(home=[away_star(OUT)]), listed=_listed(missed_games="15"))
    _, late = _import(other, _typed(home=[away_star(OUT)]), minutes=6 * 60, listed={})
    assert (late.recorded, late.statuses) == (0, 0)


def test_the_reason_counts_the_games_missed_until_this_game(tmp_path):
    ledger, typed = _issued(tmp_path), _typed(home=[away_star(AVAILABLE)])
    _import(ledger, typed, listed=_listed())
    _import(ledger, typed, minutes=60, listed=_listed(missed_games="16"))
    assert _signal(ledger)["markets"]["total"]["tier_reason"] == "Player star returns after 16 missed games"
    _import(ledger, entry(MAIN, total_line=56.5), minutes=90, listed=_listed(missed_games="17"))
    assert _signal(ledger)["markets"]["total"]["tier_reason"] == "Player star returns after 17 missed games"


def test_a_flag_typed_over_statuses_withdraws_them_in_the_record(tmp_path):
    ledger = _issued(tmp_path)
    _import(ledger, _typed(home=[player("a", UNCERTAIN), player("b")], away=[player("x", UNCERTAIN)]))
    typed = {**_typed(away=[player("x", UNCERTAIN)]), "home_missing": "1"}
    _, report = _import(ledger, typed, minutes=9)
    _, again = _import(ledger, typed, minutes=10)
    snapshot = read_snapshot(ledger, now=TIP)
    assert (report.recorded, report.statuses, again.statuses) == (1, 2, 0)
    assert {row["athlete_id"]: (row["status"], row["revisions"]) for row in player_status.record_rows(snapshot)} == {
        "a": (player_status.WITHDRAWN, 2), "b": (player_status.WITHDRAWN, 2), "x": (UNCERTAIN, 1)}
    assert player_status.evaluation_rows(snapshot, as_of=TIP)[0]["players"] == 1
    # Statuses typed again count again, and a withdrawal after tipoff changes nothing.
    _import(ledger, _typed(home=[player("a", UNCERTAIN), player("b")], away=[player("x", UNCERTAIN)]), minutes=20)
    _import(ledger, typed, minutes=6 * 60)
    snapshot = read_snapshot(ledger, now=FINAL_SEEN)
    assert player_status.evaluation_rows(snapshot, as_of=FINAL_SEEN)[0]["players"] == 2


@pytest.mark.usefixtures("certain_bias")
def test_with_one_team_unchecked_every_case_has_the_price_the_flags_alone_would_get(tmp_path):
    settings = Q1Settings(require_confirmed=False)
    ledger = _issued(tmp_path)
    _import(ledger, {**_typed(home=[player("a", UNCERTAIN), player("b", OUT)]), "away_missing": None}, settings=settings)
    signal = _signal(ledger)
    assert [(case["home_missing"], case["away_missing"]) for case in signal["cases"]] == [("1", None), ("2+", None)]
    for number, case in enumerate(signal["cases"]):
        alone = _issued(tmp_path, f"alone{number}")
        _import(alone, entry(MAIN, total_line=54.5, home_line=27.5, away_line=27.5, home_missing=case["home_missing"]),
                settings=settings)
        same = _signal(alone)
        assert case["points"] == same["b0"]
        for market in MARKETS:
            line, plain = signal["markets"][market], same["markets"][market]
            assert line["cases"][number] == {"side": plain["side"], "ev_robust": plain["ev_robust"]}
            assert (line["tier"], line["tier_reason"]) == (plain["tier"], plain["tier_reason"])


# --- Missed games and minutes before an absence (v5.7.0) ------------------------------------------------------------


def _star(played, **options):
    index = CoreIndex(_season(played, **options))
    return next(row for row in listed_players(index, "BOS", 2026, _day(len(played))) if row["athlete_id"] == "star")


@pytest.mark.parametrize(("played", "missed", "status"), [
    ([1] * 12, 0, AVAILABLE), ([1] * 11 + [0], 1, AVAILABLE), ([1] * 10 + [0, 0], 2, OUT), ([1] * 9 + [0, 1, 0], 1, AVAILABLE)])
def test_two_missed_games_in_a_row_start_as_out_and_one_is_only_marked(played, missed, status):
    row = _star(played)
    assert (row["missed_last"], player_status.default_status(row)) == (missed, status)
    assert player_status.preselected(row) == (status == OUT) and player_status.base_status(row) == AVAILABLE


def test_the_order_is_a_roster_change_then_a_long_absence_then_missed_games():
    row = {"player_group": CORE, "missed_last": 5}
    assert player_status.default_status({**row, "roster_status": UNCERTAIN}) == UNCERTAIN
    long = {"player_group": LONG_ABSENCE, "missed_last": 12}
    assert player_status.default_status(long) == OUT and not player_status.preselected(long)
    assert player_status.default_status({**long, "returned_on": "2026-01-02"}) == AVAILABLE


def test_the_minutes_before_an_absence_are_those_of_the_last_ten_appearances():
    row = _star([1] * 12 + [0] * 11)
    assert row["player_group"] == LONG_ABSENCE and row["minutes_before"] == 38.0
    few = {**ROTATION_MINUTES, "star": 23.9}
    index = CoreIndex({**_season([1] * 2, minutes={**ROTATION_MINUTES, "star": 48.0}),
                       **{(f"h{place}", "BOS"): _box(f"h{place}", _day(2 + place), "BOS", few) for place in range(10)}})
    assert player_status.minutes_before(index, "star", _day(12)) == pytest.approx(23.9)  # Twelve appearances, ten count.


@pytest.mark.parametrize(("minutes", "caps"), [(23.9, False), (24.0, True), (None, True)])
def test_a_first_game_back_caps_the_lines_only_from_24_minutes_on(tmp_path, minutes, caps):
    ledger, plain = _issued(tmp_path), _issued(tmp_path, "plain")
    _import(ledger, _typed(home=[{**away_star(AVAILABLE), "minutes_before": minutes}], away=[player("x")]))
    _import(plain, _typed())
    signal, other = _signal(ledger), _signal(plain)
    for market in MARKETS:
        if caps:
            assert signal["markets"][market]["tier_reason"] == "Player star returns after 14 missed games"
        else:
            assert signal["markets"][market]["tier"] == other["markets"][market]["tier"]
            assert signal["markets"][market]["ev_robust"] == other["markets"][market]["ev_robust"]
    row, = journal_rows(settle_q1(read_snapshot(ledger, now=TIP)))
    assert "Player star returns after 14 missed games" in row["returning_players"]


UNREADABLE = ["", "n/a", "nan", "inf", "3.5"]


@pytest.mark.parametrize("text", UNREADABLE)
def test_an_unreadable_number_of_missed_games_keeps_the_cap_whatever_his_minutes(tmp_path, text):
    exported = {**away_star(AVAILABLE, missed=text), "minutes_before": "19.1"}
    saved = clean_players([exported], "home")
    assert player_status.unreadable(exported) and player_status.unreadable(saved[0]) and saved[0]["missed_games"] is None
    assert clean_players(saved, "home") == saved  # Saved and opened again it stays the same.
    found = player_status.case_players(saved)
    assert found == player_status.case_players([exported]) and list(found) == ["returning"]
    ledger, plain = _issued(tmp_path), _issued(tmp_path, "plain")
    _import(ledger, _typed(home=saved, away=[player("x")]))
    _import(plain, _typed())
    for market, other in _signal(plain)["markets"].items():
        price = _signal(ledger)["markets"][market]
        assert (price["tier"], price["ev_robust"]) == ("PASS", other["ev_robust"])
        assert price["tier_reason"] == "Player star returns after a number of missed games that cannot be read"
    row, = journal_rows(settle_q1(read_snapshot(ledger, now=TIP)))
    assert "cannot be read" in row["returning_players"]


@pytest.mark.parametrize("text", ["n/a", "nan", "3.5"])
def test_a_number_that_becomes_unreadable_brings_the_cap_back(tmp_path, text):
    """First a light return that caps nothing; then the newer list no longer says how many games he missed."""
    typed = _typed(home=[{**away_star(AVAILABLE), "minutes_before": 19.1}])
    ledger = _issued(tmp_path)
    _import(ledger, typed)
    assert "returns after" not in str(_signal(ledger)["markets"]["total"]["tier_reason"])
    _import(ledger, {**entry(MAIN, total_line=55.5)}, minutes=20, listed=_listed(missed_games=text, minutes_before="19.1"))
    assert _signal(ledger)["markets"]["total"]["tier"] == "PASS"
    assert "cannot be read" in _signal(ledger)["markets"]["total"]["tier_reason"]


@pytest.mark.parametrize("text", ["n/a", "nan", "1.5", "-"])
def test_a_core_player_with_an_unreadable_number_starts_as_uncertain(text):
    row = {"athlete_id": "a", "athlete_name": "Player a", "player_group": CORE, "missed_last": text}
    assert player_status.unreadable(row) and not player_status.preselected(row)
    assert player_status.default_status(row) == UNCERTAIN and player_status.missed_last(row) == 0
    assert player_status.default_status({**row, "roster_status": OUT}) == OUT  # A roster change in force still decides.
    assert player_status.default_status({**row, "player_group": ROTATION}) == AVAILABLE  # He moves no flag.
    saved, = clean_players([{**row, "status": UNCERTAIN, "clicked": False}], "home")
    assert saved["missed_last"] == "?" and player_status.default_status(saved) == UNCERTAIN
    for known in (None, "", "0", "1", 0):  # Lists from before v5.7.0 have no number: nothing changes for them.
        assert not player_status.unreadable({**row, "missed_last": known})
        assert player_status.default_status({**row, "missed_last": known}) == AVAILABLE


@pytest.mark.parametrize(("text", "minutes"), [("19.1", 19.1), ("24.0", None), ("", None), ("n/a", None), ("nan", None)])
def test_the_case_players_of_an_export_hold_real_numbers(text, minutes):
    """An export gives every value as text. The same player read from it and from a saved file gives the same case."""
    exported = {**away_star(AVAILABLE, missed="31"), "minutes_before": text}
    found = player_status.case_players([exported])
    name = "returning" if minutes is None else "light_returns"
    assert found == {name: [{"athlete_id": exported["athlete_id"], "athlete_name": exported["athlete_name"], "missed_games": 31,
                             "status": AVAILABLE, **({} if minutes is None else {"minutes_before": minutes})}]}
    assert type(found[name][0]["missed_games"]) is int
    assert found == player_status.case_players(clean_players([exported], "home"))
    assert ("19 min per game before, no PASS" in player_status.light_text({"home": found})) is (minutes is not None)
