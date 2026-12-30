"""The week in review: Monday to Sunday, stored facts only, and a file that never replaces another one."""

from datetime import UTC, date, datetime, timedelta

import pytest
from bets_world import Bets, World, at

from nba_win_estimator.app import coupons, summary, week
from nba_win_estimator.app.summary import Book, Fixture
from nba_win_estimator.app.week import Sources, week_of
from nba_win_estimator.matchups_lines import MOVED, VOID, WAITING
from nba_win_estimator.team_trends import Played

WEEK = week_of(date(2026, 12, 23))
NOW = datetime(2026, 12, 28, 12, tzinfo=UTC)


def _row(number, day, total, line, final, **more):
    return {"fixture_id": f"G{number}", "game_date": day, "home_team_id": "BOS", "away_team_id": "NYK", "ensemble_total": str(total),
            "line": str(line), "final_total": str(final), "used_in_evaluation": "Yes", **more}


def _review(rows=None, now=NOW, **more):
    return week.review(Sources(more.pop("book", Book()), rows or {}, **more), WEEK, now)


def test_a_week_goes_from_monday_to_sunday_of_nba_dates():
    assert (WEEK.first, WEEK.last) == (date(2026, 12, 21), date(2026, 12, 27))
    assert week_of(WEEK.first) == week_of(WEEK.last) == WEEK and week_of(date(2026, 12, 28)) != WEEK
    assert "2026-12-21" in WEEK and "2026-12-27" in WEEK and "2026-12-20" not in WEEK and "2026-12-28" not in WEEK


def test_a_week_without_games_is_empty_and_can_still_be_written(tmp_path):
    found = _review()
    assert found.empty and found.errors == found.misses == found.coupons == found.todo == ()
    text = week.markdown(found, NOW)
    assert week.WARNING in text and "None." in text and "Nothing." in text


def test_both_errors_are_over_the_same_games_and_only_used_rows_count():
    rows = [_row(1, "2026-12-21", 220, 222, 230), _row(2, "2026-12-27", 230, 226, 220), _row(3, "2026-12-28", 200, 200, 300),
            _row(4, "2026-12-22", 200, 200, 300, used_in_evaluation="No"), _row(5, "2026-12-22", "", 200, 300)]
    error, = _review({"market_journal": rows}).errors
    assert (error.games, error.ours, error.line) == (2, 10, 7)


def test_the_five_largest_misses_carry_stored_facts_and_no_reason():
    rows = [_row(i, "2026-12-22", 220, 221, 220 + 3 * i) for i in range(1, 8)]
    rows[6].update(home_team_id="LAL", away_team_id="MIA")
    tipoff = datetime(2026, 12, 23, 0, 30, tzinfo=UTC)
    queue = [{"fixture_id": "G7", "game_date": "2026-12-22", "home_team_id": "LAL", "tipoff_utc": tipoff.isoformat(),
              "status_first_seen_utc": (tipoff + timedelta(hours=30)).isoformat(), "actual_home_score": "131", "actual_away_score": "110"}]
    played = [Played(date(2026, 12, 22), "LAL", "MIA", 131, 110, 30, 25, 6)]
    out = {("G7", "2026-12-22"): {"MIA": [f"P{i}" for i in range(8)], "LAL": []}}
    found = _review({"market_journal": rows, "results_queue": queue}, played=played, statuses=out)
    assert [miss.size for miss in found.misses] == [21, 18, 15, 12, 9]
    assert found.misses[0].facts == ("2 overtimes", "a blowout: LAL by 21", "MIA without P0, P1, P2, P3, P4, P5 and 2 more",
                                     "the result came 30 hours after tipoff")
    assert found.misses[1].facts == () and week.miss_rows(found)[1]["Stored facts"] == "nothing special is stored"


def test_what_is_still_to_type_says_how_many_days_are_left():
    days = {1: "2026-12-21", 2: "2026-12-26", 3: "2026-12-26", 4: "2026-12-26"}
    book = Book(fixtures={f"G{i}": Fixture(f"G{i}", day, "NYK", "BOS", datetime.fromisoformat(f"{day}T23:00:00+00:00"),
                                           "postponed" if i == 4 else "final") for i, day in days.items()})
    rows = [{"fixture_id": f"G{i}", "game_date": day, "market": market, "line": "220.5", "closing_line": closing}
            for i, day in days.items() for market, closing in (("Total", "221.5" if i == 3 else ""), ("Q1 total", "55.5"))]
    found = _review({"clv_lines": rows}, book=book)
    assert found.closing == (("total", 3, 1), ("Q1 total", 3, 3))
    assert [(one.days, week.days_text(one)) for one in found.todo] == [(0, "last day"), (5, "5 days left")]
    assert "closing total" in found.todo[0].text
    late = "closing line: more than 7 days have passed since tipoff"
    later = _review({"clv_lines": rows}, book=book, now=NOW + timedelta(days=3))
    assert len(later.todo) == 1 and f"1 {late}" in later.gone
    # Weeks later the counts of the week are the same, and nothing can be typed any more.
    old = _review({"clv_lines": rows}, book=book, now=NOW + timedelta(days=40))
    assert old.closing == found.closing and not old.todo and "2 closing lines: more than 7 days have passed since tipoff" in old.gone


def test_only_a_player_line_that_can_have_a_closing_line_is_still_to_type():
    lines = [{"game_date": "2026-12-26", "athlete_name": name, "closing": closing, "real": real, "tipoff_utc": "2026-12-26T23:00:00+00:00"}
             for name, closing, real in (("A", None, 20.0), ("B", None, VOID), ("C", None, MOVED), ("D", 19.5, 20.0), ("E", None, WAITING))]
    assert [one.text[-22:] for one in _review(player_lines=lines).todo] == ["A: closing player line", "E: closing player line"]


def test_a_game_without_my_lines_is_named_before_tipoff_and_counted_after():
    fixtures = {f"G{i}": Fixture(f"G{i}", "2026-12-27", "NYK", "BOS", NOW + timedelta(hours=hours)) for i, hours in ((1, -5), (2, 30))}
    found = _review(book=Book(fixtures=fixtures))
    assert [(one.days, one.text.endswith("a total line and a Q1 line, until tipoff")) for one in found.todo] == [(1, True)]
    assert found.gone == ("1 game without a total line", "1 game without a Q1 line")


def test_my_coupons_of_the_week_are_counted_by_kind():
    world, bets = World(), None
    bets = Bets(world)
    for number, day in ((1, "2026-12-22"), (2, "2026-12-29")):
        world.game(number, day)
        bets.coupon(f"C{number}", [world.leg(number, day)], placed=at(day))
    world.game(1, "2026-12-22", final=(120, 110))
    settled = coupons.settle_all(bets.entries, world.scores)
    found = _review(coupons=settled, now=at("2026-12-30"))
    kind, = found.coupons
    assert (kind.name, kind.count, kind.settled, kind.profit) == (coupons.LINES, 1, 1, 850)
    assert week.coupon_rows(found)[0]["Profit"] == summary.money(8.5)


def test_a_saved_file_is_never_replaced(tmp_path):
    folder = tmp_path / "outputs"
    first, second = (week.save(folder, _review(), NOW + timedelta(minutes=i)) for i in range(2))
    assert (first.name, second.name) == ("week_2026-12-21_to_2026-12-27.md", "week_2026-12-21_to_2026-12-27_2.md")
    assert "12:00" in first.read_text(encoding="utf-8") and "12:01" in second.read_text(encoding="utf-8")


def test_a_cell_never_breaks_the_table_of_the_file():
    rows = {"market_journal": [_row(1, "2026-12-22", 220, 221, 260)]}
    out = {("G1", "2026-12-22"): {"BOS": ["A|B"]}}
    text = week.markdown(_review(rows, statuses=out), NOW)
    line = next(line for line in text.splitlines() if "NYK @ BOS" in line)
    assert "A/B" in line and line.count("|") == 8


@pytest.mark.parametrize("now", [NOW, NOW + timedelta(days=40)])
def test_a_player_line_waits_for_its_closing_line_for_seven_days(now):
    line = {"game_date": "2026-12-26", "tipoff_utc": "2026-12-27T00:00:00+00:00", "athlete_name": "Player A", "closing": None}
    assert len(_review(player_lines=[line], now=now).todo) == (now == NOW)
