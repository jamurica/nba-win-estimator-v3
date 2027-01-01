"""The three trial rules and the winner test, as docs/RARE_SITUATIONS_PROTOCOL.md fixes them."""

import csv
import sqlite3
from datetime import UTC, date, datetime, timedelta
from math import log

import pytest

from nba_win_estimator import market_store as store
from nba_win_estimator import market_values as mv
from nba_win_estimator import pregame, rare
from nba_win_estimator.forecast_ledger import LedgerSnapshot, utc_text

FIRST = date(2026, 11, 2)
HOUR = timedelta(hours=1)


def game(number=0, **changes):
    day = FIRST + timedelta(days=number)
    tip = datetime(day.year, day.month, day.day, 23, tzinfo=UTC)
    return {"fixture_id": f"g{number}", "game_date": day.isoformat(), "away_team_id": "PHI", "home_team_id": "BOS",
            "tipoff_utc": utc_text(tip), "fixture_state": "scheduled", **changes}


def tip(row):
    return datetime.fromisoformat(row["tipoff_utc"])


class World:
    """What was typed for some games, with the time of each entry, beside a journal of plain rows."""

    def __init__(self, path):
        self.path = path
        self.rows, self.results, self.forecasts, self.closing, self.steps = [], [], [], [], []

    def add(self, row, *, score=None, chance=None, issued=-6.0, total=None):
        self.rows.append(row)
        if score:
            self.results.append({**row, "home_score": score[0], "away_score": score[1]})
        if chance is not None:
            self.forecasts.append({**row, "variant": "ensemble", "p_selected_home": chance,
                                   "generated_at_utc": utc_text(tip(row) + issued * HOUR)})
        for hours, line, source in total or ():
            self.closing.append({**row, "market": "total", "line": line, "source": source, "revision": len(self.closing) + 1,
                                 "recorded_at_utc": utc_text(tip(row) + hours * HOUR)})
        return row

    def type(self, row, market, line=None, first=None, second=None, *, at=-2.0):
        self.steps.append((tip(row) + at * HOUR, lambda known: mv.own_change(known, row, market, line, first, second)))

    def others(self, row, market, line, mine, *, at=-2.0, checked=False):
        self.steps.append((tip(row) + at * HOUR, lambda known: mv.other_change(known, row, market, line, 9, mine, None,
                                                                             checked=checked)))

    def close(self, row, market, *, line=None, first=None, second=None, at=1.0):
        moment = tip(row) + at * HOUR
        self.steps.append((moment, lambda known: mv.closing_change(known, row, market, line=line, first=first,
                                                                  second=second, now=moment)))

    def known(self, now=datetime(2027, 6, 1, tzinfo=UTC)):
        for at, make in sorted(self.steps, key=lambda step: step[0]):
            change = make(store.read(self.path))
            store.save(self.path, [change] if change else [], now=at)
        self.steps = []
        snapshot = LedgerSnapshot(self.forecasts, self.results, self.rows, [], closing_lines=self.closing)
        return rare.Known(snapshot, store.read(self.path), 1.85, now)


@pytest.fixture
def world(tmp_path):
    return World(tmp_path / "market.sqlite3")


def test_r1_takes_the_favoured_side_at_my_odds_and_settles_it(world):
    row = world.add(game(), score=(120, 110), total=((2, 224.0, "oddspapi"),))
    world.type(row, mv.FULL, 221.5, 1.95, 1.80)
    world.others(row, mv.FULL, 223.0, 221.5)
    case, = rare.cases(world.known())
    assert (case.rule, case.side, case.odds, case.default_odds) == ("R1", "OVER", 1.95, False)
    assert (case.result, case.profit, case.movement, case.closing) == ("WIN", pytest.approx(0.95), 2.5, 224.0)
    exported, = rare.case_rows([case])
    assert exported["gap"] == 1.5 and exported["state"] == "Settled" and exported["closing_source"] == "oddspapi"


def test_without_a_typed_market_line_the_fetched_pinnacle_line_makes_the_case_and_says_so(world):
    """docs/RARE_SITUATIONS_PROTOCOL.md, change of 2026-12-30."""
    typed, fetched, late = (world.add(game(number), score=(120, 110)) for number in (1, 2, 3))
    for row in (typed, fetched, late):
        world.type(row, mv.FULL, 221.5, at=-1)
    world.others(typed, mv.FULL, 223.0, 221.5, at=-1)
    known = world.known()

    def offer(row, at, line):
        return pregame.Offer("pinnacle+30", tip(row) + at * HOUR, row["game_date"], {
            store.game_key(row): {"full": (pregame.Quote(line, 1.9, 1.9, True),)}})

    known.offers = [offer(typed, -1, 219.0), offer(fetched, -1, 223.5), offer(late, 0, 223.5)]
    first, second = rare.cases(known)
    assert [(case.side, case.market_line, case.market_source) for case in (first, second)] == [
        ("OVER", 223.0, "typed"), ("OVER", 223.5, "Pinnacle")]
    assert {row["market_source"] for row in rare.case_rows([first, second])} == {"typed", "Pinnacle"}
    # The last fetch before tipoff counts: there the lines were level again, and it is no case.
    known.offers.append(offer(fetched, -0.9, 221.5))
    assert [case.market_source for case in rare.cases(known)] == ["typed"]


def test_r2_of_the_away_team_and_a_push(world):
    row = world.add(game(), score=(107, 100))
    world.type(row, mv.HANDICAP, -7.0)
    world.others(row, mv.HANDICAP, -5.5, -7.0)
    world.close(row, mv.HANDICAP, line=-4.5)
    case, = rare.cases(world.known())
    assert (case.rule, case.side, case.odds, case.default_odds) == ("R2", "AWAY", 1.85, True)  # +7 instead of +5.5.
    assert (case.result, case.profit, case.movement, case.closing) == ("PUSH", 0.0, 2.5, -4.5)
    row, = [row for row in rare.summary_rows([case], tip(row)) if row["rule"] == "R2"]
    assert (row["cases"], row["push"], row["needed"], row["mean_profit"]) == (1, 1, None, 0.0)


def test_only_what_was_typed_before_the_tipoff_and_together_counts(world):
    apart, late, corrected = world.add(game(1)), world.add(game(2)), world.add(game(3))
    world.type(apart, mv.FULL, 221.5, at=-3)
    world.others(apart, mv.FULL, 224.0, 221.5, at=-2)  # An hour between the two lines.
    world.type(late, mv.FULL, 221.5, at=-1)
    world.others(late, mv.FULL, 224.0, 221.5, at=0.0)  # At the very tipoff is too late.
    world.type(corrected, mv.FULL, 121.5, at=-4)
    world.others(corrected, mv.FULL, 222.0, 121.5, at=-4)
    world.type(corrected, mv.FULL, 221.5, at=-3.9)  # The first line was a slip; the last state counts.
    assert rare.cases(world.known()) == []


def test_three_points_need_a_check_and_are_counted_apart(world):
    unchecked, checked = world.add(game(1), score=(100, 99)), world.add(game(2), score=(100, 99))
    for row, seen in ((unchecked, False), (checked, True)):
        world.type(row, mv.FULL, 221.5)
        world.others(row, mv.FULL, 218.5, 221.5, checked=seen)
    row = rare.summary_rows(rare.cases(world.known()), tip(unchecked))[0]
    assert (row["cases"], row["not_checked"], row["won"]) == (1, 1, 1)
    assert [row["state"] for row in rare.case_rows(rare.cases(world.known()))] == ["Settled", "Not checked"]


def test_moved_postponed_and_later_games_are_no_cases(world):
    moved, called_off, coming = world.add(game(1)), world.add(game(2, fixture_state="postponed")), world.add(game(200))
    for row in (moved, called_off, coming):
        world.type(row, mv.FULL, 221.5)
        world.others(row, mv.FULL, 224.0, 221.5)
    assert [case.game["fixture_id"] for case in rare.cases(world.known())] == ["g1", "g200"]
    moved["game_date"] = "2026-12-24"  # The journal knows the game on its new date.
    assert rare.cases(world.known(now=datetime(2026, 12, 1, tzinfo=UTC))) == []


def test_r3_needs_long_odds_and_our_own_high_chance_of_the_last_forecast_before_tipoff(world):
    rows = [world.add(game(number), chance=chance, score=(90, 100)) for number, chance in
            enumerate((0.70, 0.72, 0.72, 0.29, 0.28))]
    world.add(rows[0], chance=0.80, issued=-1)
    world.add(rows[1], chance=0.50, issued=1)  # Issued after the tipoff: not used.
    for row, odds in zip(rows, ((1.15, 5.5), (1.15, 5.0), (1.15, 4.99), (5.0, 1.15), (5.0, 1.15)), strict=True):
        world.type(row, mv.WINNER, None, *odds)
    found = {case.game["fixture_id"]: case for case in rare.cases(world.known())}
    # g0: 20% of the last forecast is a fair 5.00. g1: 28% is 3.57. g2: 4.99 is too short. g3: 29% is 3.45. g4: 3.57.
    assert set(found) == {"g3"} and found["g3"].side == "HOME" and found["g3"].result == "LOSS"
    assert found["g3"].fair_odds == pytest.approx(1 / 0.29) and found["g3"].profit == -1.0


def test_the_movement_of_r3_is_the_chance_without_margin(world):
    row = world.add(game(), chance=0.30)
    world.type(row, mv.WINNER, None, 5.0, 1.20)
    world.close(row, mv.WINNER, first=4.0, second=1.25)
    case, = rare.cases(world.known())
    before, after = (1 / 5) / (1 / 5 + 1 / 1.2), (1 / 4) / (1 / 4 + 1 / 1.25)
    assert case.movement == pytest.approx(100 * (after - before)) and case.closing == pytest.approx(100 * after)


def many(world, count, move):
    for number in range(count):
        row = world.add(game(number), score=(110, 100), total=((2, 221.5 + move(number), "oddspapi"),))
        world.type(row, mv.FULL, 221.5)
        world.others(row, mv.FULL, 223.5, 221.5)
    return rare.cases(world.known())


def test_a_reading_comes_at_every_fifty_cases_and_stands_between_them(world):
    found = many(world, 105, lambda number: 1.0 + number % 3 / 2 if number < 100 else -30.0)
    assert rare.reading(found[:49]) == {"reading": "Too early", "reading_cases": 0, "next_reading_cases": 50}
    first, hundred, later = rare.reading(found[:50]), rare.reading(found[:100]), rare.reading(found)
    assert first["reading"] == rare.MOVES and first["next_reading_cases"] == 100
    assert later == hundred and later["reading_cases"] == 100  # The five after it change nothing before 150.
    from nba_win_estimator.closing_lines import reading_interval
    values = [case.movement for case in found[:50]]
    days = [date.fromisoformat(case.game["game_date"]) for case in found[:50]]
    ordinary = reading_interval(values, days)
    assert first["reading_low"] < ordinary["low"] and first["reading_high"] > ordinary["high"]  # Three tests: wider.
    same = [rare.Case(**{**{name: getattr(case, name) for name in rare.Case.__slots__}, "game": found[0].game})
            for case in found[:50]]
    assert rare.reading(same)["reading"] == rare.TOO_FEW
    assert rare.reading(many(World(world.path.with_name("b.sqlite3")), 60, lambda number: number % 2 - 0.5))["reading"] == rare.NOT_SHOWN


def test_a_later_correction_of_a_closing_line_does_not_change_a_past_reading(world):
    found = many(world, 50, lambda number: 1.0 + number % 3 / 2)
    before = rare.reading(found)
    world.add(game(3), total=((24 * 60, 150.0, "manual"),))
    world.rows.pop()
    after = rare.cases(world.known())
    assert rare.reading(after) == before and after[3].movement == -71.5


# --- The winner -------------------------------------------------------------------------------------------------


def test_the_winner_test_scores_both_chances_and_keeps_two_paper_rows(world):
    chances, odds, scores = (0.60, 0.45, 0.70), ((1.90, 1.95), (1.50, 2.70), (1.40, 3.10)), ((99, 98), (101, 102), (120, 128))
    for number, (chance, pair, score) in enumerate(zip(chances, odds, scores, strict=True)):
        row = world.add(game(number), chance=chance, score=score)
        world.type(row, mv.WINNER, None, 9.0, 1.01, at=-5)
        world.type(row, mv.WINNER, None, *pair, at=-1)  # The last odds before the tipoff.
    known = world.known()
    found = rare.winner_games(known)
    assert [row.home_odds for row in found] == [1.90, 1.50, 1.40] and {row.verdict for row in found} == {"Check"}
    table = {(row["part"], row["row"], row["version"]): row for row in rare.winner_summary(found, known.now)}
    both = table["chances", "Our chance and the bookmaker's", "All"]
    won = (True, False, False)
    assert both["our_log_loss"] == pytest.approx(-sum(log(p if w else 1 - p) for p, w in zip(chances, won, strict=True)) / 3)
    book = [(1 / one) / (1 / one + 1 / two) for one, two in odds]
    assert both["book_brier"] == pytest.approx(sum((p - w) ** 2 for p, w in zip(book, won, strict=True)) / 3)
    assert both["log_loss_low"] is None and both["note"] == "No conclusion below 300 games (3 so far)"
    # By hand: 0.60 * 1.90 = 1.14; 0.40 * 1.95 < 1. 0.45 * 1.5 < 1; 0.55 * 2.7 = 1.485. 0.70 * 1.4 < 1; 0.30 * 3.1 < 1.
    paper = table["paper", "EV above 0", "All"]
    assert (paper["bets"], paper["won"], paper["profit"]) == (2, 2, pytest.approx(0.90 + 1.70))
    assert paper["our_chance"] == pytest.approx((0.60 + 0.55) / 2) and paper["real_share"] == 1.0
    assert table["paper", "EV of at least 10%", "All"]["bets"] == 2
    assert table["paper", "EV above 0", "Clean"]["games"] == 0 and table["paper", "EV above 0", "Clean"]["profit"] is None


def test_a_case_without_typed_odds_keeps_the_default_of_its_time(world):
    row = world.add(game(), score=(120, 110))
    world.type(row, mv.FULL, 220.5)
    world.others(row, mv.FULL, 223.0, 220.5)
    known = world.known()
    assert rare.cases(known)[0].odds == known.odds
    known.snapshot.market_lines.extend({**row, "revision": number, "odds_over": odds, "recorded_at_utc": utc_text(tip(row) + at * HOUR)}
                                       for number, odds, at in ((1, 1.80, -3), (2, 1.83, -1), (3, 1.99, 1)))
    assert rare.cases(known)[0].odds == 1.83


def test_a_busy_journal_is_a_sentence_too(tmp_path, monkeypatch):
    store.save(store.store_path(tmp_path), [store.setting_change((), "x", 1)], now=datetime(2026, 12, 1, tzinfo=UTC))

    def busy(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(rare, "read_snapshot", busy)
    assert "database is locked" in rare.write_views(tmp_path, tmp_path)["rare_error"]


def test_one_sided_odds_are_no_winner_game(world):
    row = world.add(game(), chance=0.6, score=(1, 0))
    world.type(row, mv.WINNER, None, 1.9, None)
    assert rare.winner_games(world.known()) == []


def test_the_exports_are_written_even_without_a_file_and_a_failure_is_a_sentence(tmp_path):
    output = tmp_path / "exports"
    output.mkdir()
    assert rare.write_views(tmp_path, output) == {"rare_written": True}
    with (output / rare.SUMMARY_FILE).open(encoding="utf-8-sig") as handle:
        assert [row["rule"] for row in csv.DictReader(handle)] == ["R1", "R2", "R3"]
    path = store.store_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"damaged" * 100)
    assert "were not written" in rare.write_views(tmp_path, output)["rare_error"]
