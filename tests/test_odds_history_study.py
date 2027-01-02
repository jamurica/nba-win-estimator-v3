"""Statistics, joins and scoring of the odds history study, on made-up games."""

import json
import math
from datetime import date, timedelta

import numpy as np
import odds_world as world
import pytest
from odds_world import FORTUNA, PINNACLE, START, before, line, rows

from nba_win_estimator import odds_history
from nba_win_estimator import odds_history_study as study
from nba_win_estimator.line_value import load
from nba_win_estimator.odds_history_model import Model, Row, prior

VALUES = load()
TEAM = VALUES["q1_team"]
CUT = START.timestamp()
DAYS = [date(2026, 11, 1) + timedelta(days=place) for place in range(70)]


def even(market, value, odds, *more, since=before(20)):
    return line(market, value, rows((since, odds), *more), rows((since, odds), *more))


def history(tmp_path, mine, theirs, game=None, market="q1_home"):
    lines = {market: sorted({float(key[1:]) / 10 for body in (mine, theirs) for key in body})}
    root = world.write(tmp_path / "download", [game or world.game()], {"g1": {FORTUNA: mine, PINNACLE: theirs}}, lines)
    return odds_history.read_history(root, odds_history.read_games(root)[0], odds_history.read_markets(root))


# --- Statistics ------------------------------------------------------------------------------------------------


def test_an_interval_is_the_wider_of_dates_and_weeks():
    draw = np.random.default_rng(1)
    week = np.repeat(draw.normal(0, 1, 10), 7)  # The same value for a whole week: dates alone would be far too sure.
    found = study.ratio(DAYS, week)
    alone = np.std(week) / math.sqrt(70) * 1.96
    assert found["value"] == pytest.approx(week.mean()) and (found["high"] - found["low"]) / 2 > 1.8 * alone
    assert study.ratio(DAYS[:7], week[:7])["low"] is None  # Fewer than eight units.
    few = study.ratio(DAYS[:30], draw.normal(5, 1, 30))  # Five weeks: only dates.
    assert few["low"] > 4 and few["p"] == pytest.approx(1 / 2000)
    assert study.ratio([], np.asarray([]))["value"] is None


def test_profit_with_refund_tax_and_without_result():
    assert study.profit(30, 28.5, True, 1.9) == pytest.approx(0.9) and study.profit(30, 28.5, False, 1.9) == -1
    assert study.profit(28, 28.0, True, 1.9) == 0 and math.isnan(study.profit(None, 28.0, True, 1.9))
    assert study.profit(30, 28.5, True, 2.0, 0.88) == pytest.approx(0.76) and study.profit(20, 28.5, True, 2.0, 0.88) == -1


def q1_rows(true_w, seed=5, games=6000):
    draw, found = np.random.default_rng(seed), []
    for place in range(games):
        for market, sd in study.spreads().items():
            gap = draw.normal(0, 2)
            found.append({"day": DAYS[place % 70], "market": market, "fair": 28.0, "forecast": 28.0 + gap,
                          "points": 28.0 + true_w * gap + draw.normal(0, sd)})
    return found


@pytest.mark.parametrize("true_w", [0.0, 0.5])
def test_the_weight_is_found(true_w):
    found = study.weight(q1_rows(true_w), study.Q1_MARKETS)
    assert found["value"] == pytest.approx(true_w, abs=0.08) and found["low"] < found["value"] < found["high"]
    assert (found["p"] < 0.05) == (true_w > 0)


def test_a_level_that_is_wrong_for_months_can_be_taken_out_of_the_weight():
    draw = np.random.default_rng(9)
    found = [{"day": DAYS[place % 70], "market": "q1_home", "fair": 28.0, "forecast": 29.0 + (gap := draw.normal(0, 1)),
              "points": 29.0 + 0.3 * gap + draw.normal(0, 2)} for place in range(7000)]
    assert study.weight(found, ("q1_home",))["value"] == pytest.approx(0.65, abs=0.05)
    assert study.weight(found, ("q1_home",), level=False)["value"] == pytest.approx(0.3, abs=0.05)


def test_the_verdicts_follow_the_protocol():
    def part(mean, high, p, tested, w, w_high, w_p):
        return {"h1": {"above_need": {"value": mean, "high": high}, "p": p, "tested": tested},
                "h2": {"regular": {"weights": {"all three": {"forecast": {"value": w, "high": w_high, "p": w_p}}}}}}

    good = part(0.01, 0.02, 0.01, True, 0.5, 0.9, 0.02)
    found = study.verdicts(good, good)
    assert (found["h1"]["answer"], found["h2"]["answer"]) == ("yes", "yes") and found["h1"]["holm"] == pytest.approx(0.02)
    untested = part(None, None, 1.0, False, 0.5, 0.9, 0.03)
    found = study.verdicts(good, untested)
    assert (found["h1"]["answer"], found["h2"]["answer"], found["h2"]["holm"]) == ("not known", "not known", 0.06)
    found = study.verdicts(good, part(-0.02, -0.01, 0.01, True, -0.2, 0.2, 0.4))
    assert (found["h1"]["answer"], found["h2"]["answer"]) == ("no", "no")
    assert study.verdicts(part(-0.01, 0, 0.5, True, -0.1, 0.3, 0.5), good)["h1"]["answer"] == "not known"


# --- Prices of one game ----------------------------------------------------------------------------------------


def test_the_close_of_pinnacle_at_my_line(tmp_path):
    one = history(tmp_path, even("q1_home", 28.5, 1.95), even("q1_home", 27.5, 1.9, (before(1), 1.9))).books[PINNACLE]["q1_home"]
    assert study.chance_at_close(one, CUT, 28.5, TEAM) == pytest.approx(0.5 - 0.067)
    assert study.chance_at_close(one, CUT, 27.5, TEAM) == pytest.approx(0.5)
    assert math.isnan(study.chance_at_close(None, CUT, 27.5, TEAM))


def test_a_bet_is_measured_at_the_close_and_settled_later(tmp_path):
    theirs = {**even("q1_home", 27.5, 1.95, (before(2), 1.95, False)), **even("q1_home", 28.0, 1.95, since=before(2))}
    found = study.variants(history(tmp_path, even("q1_home", 28.5, 1.95), theirs), VALUES)
    today = [row for row in found if row["share"] == "1/3 (today)" and row["large"] == "leave out" and row["way"] == "looks"]
    assert len(today) == 1 and today[0]["look"] == "12 h" and not today[0]["over"]
    assert today[0]["close"] == pytest.approx(0.5 + 0.067 / 2)  # Half of the gap was closed by Pinnacle.
    won, = study.scored(today, {"g1": lambda market: 20.0})
    lost, = study.scored(today, {"g1": lambda market: 40.0})
    open_, = study.scored(today, {})
    assert won["profit"] == pytest.approx(0.95) and lost["profit"] == -1 and math.isnan(open_["profit"])
    table = study.h1(study.scored(found, {}))
    assert table["bets"] == 1 and not table["tested"] and table["p"] == 1 and table["settled"] == 0
    assert table["above_need"]["n"] == 1 and table["above_need"]["value"] is None  # One bet would give its price away.


def test_a_test_needs_thirty_bets_with_a_close_on_enough_dates():
    def rule(days, closes):
        return [{"share": "1/3 (today)", "large": "leave out", "way": "looks", "game": f"g{place}", "day": DAYS[place % days],
                 "book": FORTUNA, "market": "q1_home", "odds": 1.9, "close": 0.56 + place % 5 / 100 if place < closes else math.nan,
                 "p_mine": 0.5, "profit": math.nan, "taxed": math.nan, "after_large": place == 0} for place in range(40)]

    good = study.h1(rule(20, 40))
    assert good["tested"] and good["p"] < 0.01 and good["after_large"] == 1
    for few in (study.h1(rule(20, 29)), study.h1(rule(7, 40))):
        assert few["bets"] == 40 and not few["tested"] and few["p"] == 1


def test_how_long_a_gap_lives(tmp_path):
    theirs = {**even("q1_home", 27.5, 1.95, (before(2.5), 1.95, False)), **even("q1_home", 28.5, 1.95, since=before(2.5))}
    found = {row["look"]: row for row in study.gap_rows(history(tmp_path, even("q1_home", 28.5, 1.95), theirs), VALUES)}
    assert found["3 h"]["lives"] == {0.5: (pytest.approx(1800, abs=1), True), 1.0: (pytest.approx(1800, abs=1), True)}
    assert found["1 h"]["gap"] == pytest.approx(0) and found["1 h"]["lives"] == {}
    stays = study.gap_rows(history(tmp_path / "b", even("q1_home", 28.5, 1.95), even("q1_home", 27.5, 1.95)), VALUES)
    assert stays[-1]["lives"][1.0] == (900.0, False)
    for name, minutes, expected in (("short", 0.2, (10800.0, False)), ("long", 6, (pytest.approx(3600, abs=1), True))):
        mine = even("q1_home", 28.5, 1.95, (before(2), 1.95, False), (before(hours=2, minutes=-minutes), 1.95))
        looks = {row["look"]: row for row in study.gap_rows(history(tmp_path / name, mine, even("q1_home", 27.5, 1.95)), VALUES)}
        assert looks["3 h"]["lives"][1.0] == expected  # A line that closes for some seconds does not end the gap.


def test_who_closes_a_gap(tmp_path):
    """My bookmaker goes a quarter of a gap of two points and Pinnacle half of it."""
    days = [START + timedelta(days=place) for place in range(12)]
    found = []
    for place, start in enumerate(days):
        def at(hours, start=start):
            return before(hours, start=start)
        mine = {**line("q1_home", 28.5, rows((at(20), 1.9), (at(0.1), 1.9, False)), rows((at(20), 1.9), (at(0.1), 1.9, False))),
                **even("q1_home", 28.0, 1.9, since=at(0.1))}
        theirs = {**line("q1_home", 26.5, rows((at(20), 1.9), (at(0.1), 1.9, False)), rows((at(20), 1.9), (at(0.1), 1.9, False))),
                  **even("q1_home", 27.5, 1.9, since=at(0.1))}
        found += study.gap_rows(history(tmp_path / str(place), mine, theirs, world.game(start=start)), VALUES)
    rows_ = study.scored(found, {"g1": lambda market: 27.0})
    closes = study.gaps_table(rows_, VALUES)["closes"][0]
    assert closes["mine"]["value"] == pytest.approx(0.25) and closes["pinnacle"]["value"] == pytest.approx(0.5)
    assert closes["real"]["value"] == pytest.approx(0.75)  # The points fell 1.5 below my line, the gap was 2.


def test_who_follows():
    still = np.full(100, 28.0)
    moved = np.where(np.arange(100) >= 20, 29.0, 28.0)
    assert study.follows(moved, np.where(np.arange(100) >= 27, 28.5, 28.0)) == [(20, 7.0)]
    assert study.follows(moved, np.where(np.arange(100) >= 15, 28.25, 28.0)) == [(20, "already")]
    assert study.follows(moved, still) == [(20, "never")] and study.follows(moved[:60], still[:60]) == [(20, "start")]
    assert study.follows(moved, np.where(np.arange(100) >= 27, 27.5, 28.0)) == [(20, "never")]  # The other way is no following.
    assert study.follows(still, moved) == []
    assert study.follows(moved, np.where(np.arange(100) >= 22, math.nan, 28.0)) == [(20, "closed")]
    assert study.follows(np.where(np.arange(100) >= 20, math.nan, 28.0), still) == []


def test_the_clock_is_polish_and_ends_five_minutes_before_the_start(tmp_path):
    assert study.half_hours(date(2026, 11, 9))[0][0] == "12:00" and study.half_hours(date(2026, 11, 9))[-1][0] == "05:00"
    found = study.clock_rows(history(tmp_path, even("q1_home", 28.5, 1.95), even("q1_home", 27.5, 1.95)), VALUES)
    assert found[0]["time"] == "12:00" and found[-1]["time"] == "01:00"  # The game starts at 01:30 in Poland.
    assert all(row["gap"] == pytest.approx(1) for row in found)
    changed = study.half_hours(date(2026, 10, 24))  # In this night the clock goes back at three.
    assert len({name for name, _ in changed}) == 35 and changed[-1][0] == "05:00" and changed[-1][1] - changed[0][1] == 18 * 3600
    soon = study.clock_rows(history(tmp_path / "b", even("q1_home", 28.5, 1.95), even("q1_home", 27.5, 1.95),
                                    world.game(start=START + timedelta(minutes=5))), VALUES)
    assert soon[-1]["time"] == "01:30" or soon[-1]["time"] == "01:00"


# --- Our model -------------------------------------------------------------------------------------------------


def season(last=75, points=lambda place: (28, 27)):
    """Three regular games a day, each forecast at 28 and 28."""
    flat = {"q1_total": 56.0, "q1_home": 28.0, "q1_away": 28.0}
    return [Row(date(2025, 11, 1) + timedelta(days=place // 3), 2026, f"H{place % 3}", "A", "regular", False,
                {"b0": flat, "b0_offsets": flat}, (110, 108), points(place)) for place in range(3 * last)]


def test_no_result_of_the_day_or_later_enters_a_forecast_or_a_grade():
    calm, wild = season(110), season(110, points=lambda place: (28, 27) if place < 210 else (60, 5))
    first, second = Model(calm), Model(wild)
    day = calm[210]  # The first game of a date. Everything from that date on differs.
    for market in study.Q1_MARKETS:
        assert first.forecast(day, "b0", market) == second.forecast(wild[210], "b0", market)
        assert first.grade(day, "b0", market, 26.5 if market != "q1_total" else 53.5) == second.grade(
            wild[210], "b0", market, 26.5 if market != "q1_total" else 53.5)
        assert len(first.shape(day.day, "b0", market)) == 210
    assert second.forecast(wild[-1], "b0", "q1_home") > first.forecast(calm[-1], "b0", "q1_home")


def test_the_prior_uses_earlier_seasons_only():
    from nba_win_estimator.bias_pricing import read_table

    table = read_table()
    changed = json.loads(json.dumps(table))
    for season_ in changed["families"]["q1/ensemble/b0"]["home"]:
        if season_["season_end_year"] >= 2026:
            season_["median"] = 50.0
    assert prior(2026, "b0", "q1_home", table) == prior(2026, "b0", "q1_home", changed)
    assert prior(2027, "b0", "q1_home", table) != prior(2027, "b0", "q1_home", changed)
    assert prior(2026, "b0", "q1_home").seasons == 5


def test_a_grade_needs_enough_errors_and_points_settle_each_market():
    model, games = Model(season()), season()
    assert model.grade(games[30], "b0", "q1_home", 20.5) == ("", "")
    assert model.grade(games[-1], "b0", "q1_home", 20.5) == ("A", "OVER") and model.grade(games[-1], "b0", "q1_home", 28.5)[0] != ""
    assert [games[0].actual(market) for market in ("full", *study.Q1_MARKETS)] == [218, 55, 28, 27]


# --- A run -----------------------------------------------------------------------------------------------------


def made_up_rows(_data_dir):
    """Stands in for our forecasts: forty dates before the games of the made-up download, and those games."""
    flat = {"q1_total": 56.0, "q1_home": 28.0, "q1_away": 28.0}
    return [Row(date(2026, 10, 1) + timedelta(days=place), 2027, "BOS", "MIA", "regular", False, {"b0": flat, "b0_offsets": flat},
                (110, 100), (30, 25)) for place in range(90)]


def test_a_period_is_scored_once_and_the_output_holds_no_price(tmp_path):
    games, books = [], {}
    for place in range(0, 50, 2):
        start, name = START + timedelta(days=place), f"g{place}"
        games.append(world.game(name, start))
        books[name] = {FORTUNA: even("q1_home", 28.5, 1.9537, since=before(20, start=start)),
                       PINNACLE: even("q1_home", 27.5, 1.9137, since=before(20, start=start))}
    root = world.write(tmp_path / "download", games, books, {"q1_home": [27.5, 28.5]})
    cache, output = tmp_path / "cache", tmp_path / "results"
    odds_history.build_cache(root, cache, workers=1)

    def run(period, where=output):
        return study.run(period, cache, tmp_path, where, 2, made_up_rows)

    with pytest.raises(ValueError, match="first period"):
        run("second")
    found = json.loads(run("first").read_text(encoding="utf-8"))
    assert found["h1_games"] == 11 and found["h1"]["bets"] == 11 and found["h1"]["by"]["efortuna.pl, q1_home"] == 11
    assert found["h1"]["won"] == 0 and found["h1"]["above_need"]["value"] == pytest.approx(0.567 - 1 / 1.9537)
    with pytest.raises(FileExistsError):
        run("first")
    with pytest.raises(ValueError, match="both before"):
        run("all")
    second = run("second").read_text(encoding="utf-8")
    assert json.loads(second)["h1_games"] == 14 and json.loads(second)["verdicts"]["h1"]["tested"] is False
    assert "1.9537" not in second and "1.9137" not in second
    with pytest.raises(ValueError, match="outside"):
        run("first", study.Path(__file__).parent / "never")
