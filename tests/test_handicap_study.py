"""Stage 16 on synthetic games and lines: signs, pushes, joins, no future information, planted and absent effects."""

import csv
import math
from collections import Counter
from dataclasses import replace
from datetime import date, timedelta
from types import SimpleNamespace

import numpy as np
import pytest

from nba_win_estimator import handicap_data as hd
from nba_win_estimator import handicap_model as hm
from nba_win_estimator import handicap_study as hs
from nba_win_estimator.market_history_metrics import block_bootstrap, interval
from nba_win_estimator.teams import TEAM_IDS

TEAMS = sorted(TEAM_IDS)
NUMBER = {code: number for number, code in hd.TEAM_NUMBERS.items()}


def make_games(seasons, per_season=120, seed=1, sd=12.0, effect=None, **changes):
    """Four games a day. ``effect`` adds points to the home margin from (line, day of season)."""
    rng = np.random.default_rng(seed)
    games = []
    for season in seasons:
        start = date(season - 1, 11, 1)
        for n in range(per_season):
            if n % 4 == 0:
                teams = rng.permutation(TEAMS)
            home, away = teams[2 * (n % 4)], teams[2 * (n % 4) + 1]
            line = float(np.round(rng.normal(2, 6) * 2) / 2)
            extra = effect(line, n) if effect else 0.0
            margin = round(line + extra + rng.normal(0, sd)) or 1
            away_score = int(rng.integers(90, 110))
            games.append(hd.Game(season, start + timedelta(days=n // 4), str(home), str(away), away_score + margin,
                                 away_score, True, False, "agrees", line, 200.5, None, None, None))
    return [replace(g, **changes) for g in sorted(games, key=lambda g: g.key)]


def make_lines(market, season, game, book, line, first=None, second=None, win_home=np.nan, win_away=np.nan):
    n = len(line)

    def full(value, default):
        return np.broadcast_to(np.asarray(default if value is None else value, dtype=float), n).copy()

    return hd.Lines(market, np.asarray(season), np.asarray(game), np.asarray(book), np.asarray(line, dtype=float),
                    full(first, 1.91), full(second, 1.91), full(win_home, np.nan), full(win_away, np.nan),
                    np.asarray(game))


# --- Prices ----------------------------------------------------------------------------------------------------


def test_american_prices_become_decimal_odds_and_impossible_ones_are_missing():
    assert hd.decimal([-110, 150, 100, -100, 0, 50])[:4] == pytest.approx([1 + 100 / 110, 2.5, 2.0, 2.0])
    assert np.isnan(hd.decimal([0, 50, -99])).all()


def test_both_ways_of_removing_the_margin_sum_to_one_and_agree_at_even_prices():
    for method in (hd.proportional, hd.power):
        first, second = np.asarray([1.91, 1.2, 5.0]), np.asarray([1.91, 5.0, 1.2])
        p = method(first, second)
        assert p + method(second, first) == pytest.approx([1, 1, 1])
        assert p[0] == pytest.approx(0.5)
        assert p[1] == pytest.approx(1 - p[2])
    # The power method takes more margin from the outsider.
    assert hd.power(np.asarray([1.2]), np.asarray([5.0]))[0] > hd.proportional(np.asarray([1.2]), np.asarray([5.0]))[0]


# --- Reading and joining dataset B -----------------------------------------------------------------------------


def write(path, columns, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(columns)
        writer.writerows(rows)


@pytest.fixture
def dataset_b(tmp_path):
    columns = ("game_id", "game_date", "team_id", "is_home", "pts", "season_year", "season_type")

    def pair(game_id, day, home, away, home_points, away_points, kind="Regular Season"):
        return [(game_id, day, NUMBER[home], "t", home_points, 2009, kind),
                (game_id, day, NUMBER[away], "f", away_points, 2009, kind)]

    write(tmp_path / "nba_games_all.csv", columns,
          pair("1", "2009-11-10", "BOS", "MIA", 100, 90) + pair("2", "2009-11-10", "OKC", "BKN", 95, 99)
          + pair("3", "", "LAL", "LAC", 110, 101) + pair("4", "2010-05-10", "BOS", "CLE", 90, 80, "Playoffs"))
    visitor_home = {"1": ("MIA", "BOS"), "2": ("BKN", "OKC"), "4": ("CLE", "BOS")}
    names = [*hd.BOOKS[:2], hd.CLONE]

    def rows(values):
        return [(g, name, 1, *(NUMBER[t] for t in visitor_home[g]), *v) for g, v in values.items() for name in names]

    head = ("game_id", "book_name", "book_id", "team_id", "a_team_id")
    # Boston gives 7.5 points and pays less; Oklahoma City gets 2 points.
    write(tmp_path / "nba_betting_spread.csv", (*head, "spread1", "spread2", "price1", "price2"),
          rows({"1": (7.5, -7.5, 105, -125), "2": (-2, 2, -110, -110), "4": (3, -3, -110, -110)}))
    write(tmp_path / "nba_betting_totals.csv", (*head, "total1", "total2", "price1", "price2"),
          rows({"1": (190, 190, -120, 100), "2": (201, 202, -110, -110)}))
    write(tmp_path / "nba_betting_money_line.csv", (*head, "price1", "price2"), rows({"1": (300, -360)}))
    return tmp_path


def market_row(day, home, away, home_score, away_score, line, season=2010, row=2):
    return SimpleNamespace(row=row, season_end_year=season, game_date=day, home_team_id=home, away_team_id=away,
                           home_score=home_score, away_score=away_score, regular=True, playoffs=False,
                           market_home_margin=line, total=200.0, moneyline_home=None, moneyline_away=None)


def test_dataset_b_joins_by_date_and_teams_with_the_visitor_first(dataset_b):
    day = date(2009, 11, 10)
    scores, undated, ids = hd.read_scores_b(dataset_b)
    assert scores[(day, "BOS", "MIA")] == (100, 90)
    assert set(ids) == {"1", "2"}  # no playoffs and no game without a date
    games = hd.build_games([market_row(date(2009, 10, 28), "LAL", "LAC", 110, 101, 4.0, row=2),
                            market_row(day, "BOS", "MIA", 100, 90, 7.0, row=3),
                            market_row(day, "OKC", "BKN", 95, 98, -2.0, row=4)], [], scores, undated)
    assert [(g.home, g.score_check) for g in games] == [("LAL", "agrees"), ("BOS", "agrees"), ("OKC", "differs")]
    assert [g.in_cohort for g in games] == [True, True, False]
    handicaps, totals, _ = hd.read_lines(dataset_b, games, ids)
    assert set(handicaps.book.tolist()) == {0, 1}  # the copy of BetOnline is gone
    boston = handicaps.game == 1
    assert set(handicaps.line[boston]) == {7.5}
    assert handicaps.first[boston][0] == pytest.approx(1.8)  # home price
    assert handicaps.second[boston][0] == pytest.approx(2.05)
    assert handicaps.win_home[boston][0] == pytest.approx(1 + 100 / 360)
    assert set(handicaps.line[handicaps.game == 2]) == {-2.0}
    assert totals.first[totals.game == 1][0] == pytest.approx(1 + 100 / 120)  # over
    assert np.isnan(totals.line[totals.game == 2]).all()  # 201 against 202


def test_neutral_games_abroad_leave_the_cohort_whichever_team_is_listed_first():
    day = date(2017, 1, 12)
    rows = [market_row(day, home, away, 100, 90, 1.0, 2017, i) for i, (home, away) in
            enumerate((("DEN", "IND"), ("PHX", "DAL"), ("DEN", "PHX")))]
    assert {(g.home, g.away): g.neutral for g in hd.build_games(rows, [], {})} == {
        ("DEN", "IND"): True, ("PHX", "DAL"): True, ("DEN", "PHX"): False}


# --- Wrong rows and medians ------------------------------------------------------------------------------------


def test_wrong_rows_follow_the_protocol():
    lines = make_lines("handicap", [2010] * 7, [0] * 7, range(7), [6, 6.5, -6, 6, np.nan, 6, 6],
                       first=[1.91, 1.91, 1.91, 1.5, 1.91, 1.91, 1.91],
                       win_home=[1.4, 1.4, 1.4, 1.4, 1.4, 3.0, 5.0], win_away=[3.0, 3.0, 3.0, 3.0, 3.0, 1.4, 5.0])
    assert hd.wrong_rows(lines).tolist() == ["", "", "reversed sign", "impossible prices", "the two sides do not match",
                                             "contradicts the winner's odds", ""]
    assert np.isnan(hd.winner_probability(lines)[6])  # 5.0 against 5.0 is no price pair
    totals = make_lines("total", [2010] * 3, [0] * 3, range(3), [200, 99, 261])
    assert hd.wrong_rows(totals).tolist() == ["", "impossible total", "impossible total"]


def test_the_median_leaves_out_the_own_line_and_unusable_ones():
    lines = make_lines("handicap", [2010] * 6, [0, 0, 0, 0, 1, 1], [0, 1, 2, 3, 0, 1], [1, 2, 4, 50, 7, 8])
    median, count = hd.median_of_others(lines, np.asarray([True, True, True, False, True, True]))
    assert median.tolist() == [3, 2.5, 1.5, 2, 8, 7]
    assert count.tolist() == [2, 2, 2, 3, 1, 1]


def test_the_curve_rises_mirrors_home_and_away_and_uses_earlier_seasons_only():
    rng = np.random.default_rng(3)
    season, p = np.repeat([2008, 2009, 2010], 600), rng.uniform(0.05, 0.95, 1800)
    line = 25 * (p - 0.5) + rng.normal(0, 0.5, 1800)
    book, usable = np.zeros(1800, dtype=int), np.ones(1800, dtype=bool)
    first, used = hd.by_earlier_seasons(season, book, usable, p, line, 0.5)
    assert np.isnan(first[season == 2008]).all() and used == {(2009, 0): 600, (2010, 0): 1200}
    later = line.copy()
    later[season >= 2009] = 0
    changed, _ = hd.by_earlier_seasons(season, book, usable, p, later, 0.5)
    assert np.array_equal(first[season == 2009], changed[season == 2009])
    assert not np.array_equal(first[season == 2010], changed[season == 2010])
    curve = hd.fit_curve(p, line, 0.5)
    grid = np.linspace(0.06, 0.94, 45)
    assert np.all(np.diff(curve.predict(grid)) >= 0)
    assert curve.predict(grid) == pytest.approx(-curve.predict(1 - grid))
    back = hd.fit_curve(line, p, 0.0)
    assert back.predict([0.0])[0] == pytest.approx(0.5, abs=0.02)
    assert back.predict([6.0])[0] == pytest.approx(1 - back.predict([-6.0])[0])


# --- Features --------------------------------------------------------------------------------------------------


def named(row):
    return dict(zip(hm.FEATURES, row, strict=True))


def game_on(day, home, away, margin=5, line=3.0, season=2015, **changes):
    return replace(hd.Game(season, day, home, away, 100 + margin, 100, True, False, "agrees", line, 200.0, None, None,
                           None), **changes)


def test_features_describe_rest_travel_altitude_and_form_from_each_teams_side():
    day = date(2014, 11, 10)
    games = [game_on(day, "BOS", "LAL", margin=10, line=4.0), game_on(day + timedelta(days=1), "DEN", "LAL", line=-2.5),
             game_on(day + timedelta(days=1), "MIA", "BOS", line=0.0), game_on(day + timedelta(days=9), "UTA", "DEN")]
    first, second, third, last = (named(r) for r in hm.features(games))
    assert first["home rest days"] == 4 and first["home back-to-back"] == 0 and first["Elo minus line"] == pytest.approx(
        100 / 28 - 4)
    assert first["home travel"] == 0 and first["visitor travel"] == pytest.approx(4.2, abs=0.1)
    assert second["visitor back-to-back"] == 1 and second["home back-to-back"] == 0
    assert second["visitor games in 7 days"] == 1 and second["visitor at altitude"] == 1
    assert second["visitor time zones"] == 2 and second["home favourite"] == 0 and second["size of the line"] == 2.5
    assert second["visitor form"] == pytest.approx(-0.6)  # Boston beat the line by 6, so the Lakers missed it by 6
    assert third["visitor form"] == pytest.approx(0.6) and third["home favourite"] == 0.5
    assert third["phase"] == pytest.approx(0.5 / 82)
    assert last["visitor at altitude"] == 0 and last["home rest days"] == 4
    assert hm.venue("OKC", 2008) == hm.SEATTLE and hm.venue("OKC", 2009) != hm.SEATTLE


def test_elo_favours_the_home_team_and_rewards_an_upset_more():
    assert hm.elo_update(1500, 1500, 5, False) < hm.elo_update(1500, 1500, 5, True)
    assert hm.elo_update(1400, 1600, 5, True) > hm.elo_update(1600, 1400, 5, True) > 0
    assert hm.elo_update(1500, 1500, -5, True) == pytest.approx(-hm.elo_update(1500, 1500, 5, True))


def test_no_result_of_the_same_or_a_later_date_enters_a_feature():
    games = make_games((2014, 2015), 80)
    day = games[100].day
    changed = [replace(g, home_score=g.home_score + 40) if g.day >= day else g for g in games]
    before, after = hm.features(games), hm.features(changed)
    same = np.asarray([g.day <= day for g in games])
    assert np.array_equal(before[same], after[same])
    assert not np.array_equal(before[~same], after[~same])
    with pytest.raises(ValueError, match="date order"):
        hm.features(games[::-1])


# --- Chance of a cover and corrections -------------------------------------------------------------------------


def test_the_chance_of_a_cover_is_half_at_zero_and_symmetric():
    errors = np.asarray([-20.0, -3, 1, 2, 9, 11])
    found = hm.cover_chance(np.asarray([0.0, 2, -2, 50, -50]), errors)
    assert found[0] == pytest.approx(0.5)
    assert found[1] == pytest.approx(1 - found[2]) and found[1] > 0.5
    assert found[3:].tolist() == [1, 0]
    # A shift of 0.25 moves a quarter of the games decided by less than a point.
    assert hm.cover_chance(np.asarray([0.25]), np.asarray([0.0, 5.0]))[0] == pytest.approx((0.75 + 0.5) / 2)


def test_a_strong_penalty_returns_the_line_and_a_weak_one_finds_the_effect():
    rng = np.random.default_rng(5)
    x = rng.normal(size=(4000, len(hm.FEATURES)))
    y = 2 * x[:, 3] + rng.normal(0, 3, 4000)
    found = hm.ridge_forecasts(x[:3000], y[:3000], x[3000:])
    assert np.corrcoef(found[100.0], x[3000:, 3])[0, 1] > 0.99
    assert found[100_000.0].std() < 0.1 * found[100.0].std()
    trees = hm.boosting_forecasts(x[:3000], y[:3000], x[3000:], 1)
    assert set(trees) == {(1, n) for n in hm.TREES}
    assert np.corrcoef(trees[(1, 300)], x[3000:, 3])[0, 1] > 0.9
    others = np.concatenate([x[3000:3010], 50 + 9 * x[3010:]])  # the other new games must not matter
    assert np.array_equal(found[100.0][:10], hm.ridge_forecasts(x[:3000], y[:3000], others)[100.0][:10])
    nothing = hm.boosting_forecasts(x[:3000], np.zeros(3000), x[3000:], 1)
    assert np.all(nothing[(1, 25)] == 0)  # it starts at the line


def test_settings_forecasts_and_errors_use_earlier_seasons_only():
    rng = np.random.default_rng(6)
    seasons = np.repeat(np.arange(2009, 2016), 100)
    x, y = rng.normal(size=(700, len(hm.FEATURES))), rng.normal(0, 12, 700)

    def study(target):
        found = hm.walk_forward(x, target, seasons, {hm.A1: range(2011, 2016)})
        return hm.corrections(hm.A1, found, target, seasons, (2013, 2014, 2015))

    changed = np.where(seasons >= 2014, y + 30, y)
    (shift, errors, choices), (other, other_errors, other_choices) = study(y), study(changed)
    for season in (2013, 2014):
        assert np.array_equal(shift[season], other[season]) and np.array_equal(errors[season], other_errors[season])
    assert choices[:2] == other_choices[:2]
    assert not np.array_equal(shift[2015], other[2015])
    assert len(errors[2015]) == 400


@pytest.fixture
def ridge_only(monkeypatch):
    monkeypatch.setattr(hm, "VARIANTS", {hm.A1: hm.RIDGE})
    monkeypatch.setattr(hs, "VARIANTS", {hm.A1: hm.RIDGE})


def test_part_a_finds_a_planted_effect_and_then_scores_the_confirmation(ridge_only):
    games = make_games(range(2008, 2027), 200, sd=5, effect=lambda line, n: -3 if line > 0 else 3)
    found = hs.part_a(games, 1)
    assert found["decision"] == {"passes on development": hm.A1, "confirmation scored": True, "adds information": True,
                                 "worth building": True}
    assert [r["period"] for r in found["rows"]] == ["development", "confirmation", "both"]
    assert found["rows"][0]["games"] == 2000 and found["rows"][1]["games"] == 800


def test_part_a_without_an_effect_never_touches_the_confirmation(ridge_only, monkeypatch):
    asked = []
    real = hm.walk_forward
    monkeypatch.setattr(hs, "walk_forward", lambda x, y, s, wanted, workers: (
        asked.append((max(s), wanted)), real(x, y, s, wanted, workers))[1])
    found = hs.part_a(make_games(range(2008, 2027), 200), 1)
    assert found["decision"]["passes on development"] is None and not found["decision"]["adds information"]
    assert len(asked) == 1 and asked[0][0] == 2022
    assert {r["period"] for r in found["rows"]} == {r["period"] for r in found["bets"]} == {"development"}


def test_cover_rates_take_the_side_of_the_home_team_or_the_favourite():
    games = make_games(range(2008, 2023), 200, sd=3, effect=lambda line, n: -4 if abs(line) >= 10 else 0)
    rows = {r["group"]: r for r in hs.cover_rates(games, hm.features(games))}
    assert len(rows) == 8
    # The home side loses 4 points in games with a long line, so big home favourites fail and big home outsiders too:
    # seen from the favourite the effect has the sign of the line.
    long_lines = [g for g in games if abs(g.line) >= 10 and g.margin != g.line]
    expected = np.mean([(g.margin > g.line) == (g.line > 0) for g in long_lines])
    assert rows["favourite by 10 or more"]["cover_rate"] == pytest.approx(expected)
    assert rows["favourite by 0.5 to 3"]["p_holm"] > 0.05


def test_cover_rates_never_read_the_confirmation_seasons_of_part_a():
    games = make_games(range(2008, 2027), 100)
    changed = [replace(g, home_score=g.home_score + 30) if g.season >= 2023 else g for g in games]
    x = hm.features(games)
    assert hs.cover_rates(games, x) == hs.cover_rates(changed, x)


# --- Statistics and bets ---------------------------------------------------------------------------------------


def test_the_bootstrap_of_sums_equals_the_projects_block_bootstrap():
    rng = np.random.default_rng(8)
    days = sorted(date(2015, 1, 1) + timedelta(days=int(d)) for d in rng.integers(0, 300, 400))
    x = rng.normal(size=400)
    y = 0.4 * x + rng.normal(size=400)
    found = hs.estimate(days, [np.ones(400), x, y, x * x, x * y], hs.slope)
    draws = block_bootstrap(days, lambda i: float(np.polyfit(x[i], y[i], 1)[0]))
    assert found["value"] == pytest.approx(np.polyfit(x, y, 1)[0])
    assert found["ci"] == pytest.approx(interval(draws))
    assert found["p5"] == pytest.approx(np.quantile(draws, 0.05))


def test_a_push_returns_the_stake_and_counts_in_the_return_only():
    games = make_games((2015,), 200)
    bets = hs.Bets(np.arange(4), np.asarray([3.0, -1, 0, 0.5]), np.asarray([1.9, 1.9, 1.9, 2.1]), np.full(4, 0.5))
    assert bets.profit == pytest.approx([0.9, -1, 0, 1.1])
    row = hs.bet_table(hs.Cohort.of(games, np.arange(200)), bets)
    assert (row["bets"], row["won"], row["lost"], row["pushes"]) == (4, 2, 1, 1)
    assert row["win_rate"] == pytest.approx(2 / 3) and row["return"] == pytest.approx(25)
    assert row["above_price"] == pytest.approx(2 / 3 - 0.5)
    dearer = hs.bet_table(hs.Cohort.of(games, np.arange(200)), replace(bets, fair=np.full(4, 0.6)))
    assert dearer["win_rate"] == row["win_rate"] and dearer["above_price"] == pytest.approx(2 / 3 - 0.6)


def test_one_bet_per_game_takes_the_highest_score_and_the_first_bookmaker_of_a_tie():
    game, score, book = np.asarray([5, 5, 5, 2, 2]), np.asarray([1.0, 2, 2, 1, 1]), np.asarray([0, 4, 3, 8, 7])
    assert hs.one_per_game(game, score, book).tolist() == [4, 2]


# --- Part B ----------------------------------------------------------------------------------------------------


def winner_lines(games, implied, books=1, offered=None):
    """Lines whose winner's odds imply ``implied`` on one fixed curve, with a margin of 4%."""
    n = len(games)
    game = np.tile(np.arange(n), books)
    p = np.clip(0.5 + np.tile(implied, books) / 40, 0.03, 0.97)
    line = np.tile([g.line for g in games] if offered is None else offered, books)
    return make_lines("handicap", [games[i].season for i in game], game, np.repeat(np.arange(books), n), line,
                      win_home=1 / (1.04 * p), win_away=1 / (1.04 * (1 - p)))


def part_b_sample(share, seed=11):
    """The offered handicap differs from the implied one by up to 2 points; ``share`` of that is real."""
    games = make_games(range(2008, 2019), 600, seed=seed, sd=12)
    rng = np.random.default_rng(seed)
    shift = rng.choice([-2.0, -1, 0, 1, 2], len(games))
    implied = np.asarray([np.clip(g.line, -11, 11) for g in games])
    offered = implied - shift
    margins = np.round(offered + share * shift + rng.normal(0, 6, len(games))).astype(int)
    games = [replace(g, line=float(o), home_score=g.away_score + int(m or 1)) for g, o, m in
             zip(games, offered, margins, strict=True)]
    return games, winner_lines(games, implied, 2, offered)


def test_part_b_finds_a_planted_slope_and_rejects_a_zero_one():
    games, lines = part_b_sample(1.0)
    found = hs.part_b(games, lines, hd.wrong_rows(lines))
    own = {r["period"]: r for r in found["rows"] if r["version"] == hs.PRIMARY_B}
    assert own["development"]["slope"] == pytest.approx(1, abs=0.25)
    assert found["decision"]["adds information"]
    assert next(r for r in found["bets"] if r["period"] == "both")["return"] > 0
    games, lines = part_b_sample(0.0)
    found = hs.part_b(games, lines, hd.wrong_rows(lines))
    assert not any(found["decision"].values())


def test_the_implied_handicap_bets_on_the_right_side_for_home_and_away_favourites():
    games = make_games((2008, 2009), 600, sd=6)
    lines = winner_lines(games, np.asarray([g.line for g in games]))
    pairs = hs.pair_up(lines, np.ones(len(lines.line), dtype=bool))
    d = np.zeros(len(lines.line))
    rows = np.flatnonzero((lines.season == 2009) & pairs.usable)[:4]
    d[rows] = [3, 3, -3, -3]
    result = hs.scored_margin(games)
    for place, line, margin in zip(rows, (-5, 5, -5, 5), (-4, 6, -6, 4), strict=True):
        lines.line[place] = line  # the side d points to covers by one point each time
        result[lines.game[place]] = margin
    pairs = replace(pairs, d=d, usable=pairs.usable | (d != 0))
    bets = hs.handicap_bets(pairs, result, (2009,), {2009: 1.0})
    assert len(bets.game) == 4 and np.all(bets.won_by == 1)
    assert len(hs.handicap_bets(pairs, result, (2009,), {2009: 0.0}).game) == 0


def test_the_handicap_can_correct_the_winners_odds_with_the_right_sign():
    games = make_games((2008, 2009), 600, sd=6)
    lines = winner_lines(games, np.asarray([g.line for g in games]))
    pairs = hs.pair_up(lines, np.ones(len(lines.line), dtype=bool))
    result = hs.scored_margin(games)
    e = np.zeros(len(lines.line))
    place = np.flatnonzero((lines.season == 2009) & pairs.usable)[:2]
    e[place] = [0.1, -0.1]
    result[lines.game[place]] = [2, -2]
    bets = hs.winner_bets(pairs, e, result, (2009,), {2009: 1.0})
    assert bets.won_by.tolist() == [2, 2]
    assert bets.odds == pytest.approx([lines.win_home[place[0]], lines.win_away[place[1]]])


def test_the_weight_comes_from_earlier_seasons_and_stays_between_zero_and_one():
    season, x = np.repeat([2008, 2009, 2010], 50), np.tile(np.linspace(-1, 1, 50), 3)
    y = np.where(season == 2008, 3 * x, np.where(season == 2009, -9 * x, 100 * x))
    found = hs.earlier_slopes(season, x, y, np.ones(150, dtype=bool), (2009, 2010))
    assert found[2009]["raw"] == pytest.approx(3) and found[2009]["used"] == 1
    assert found[2010]["raw"] == pytest.approx(-3) and found[2010]["used"] == 0


def test_the_errors_behind_a_bet_come_from_earlier_seasons_only():
    games = make_games((2008, 2009, 2010), 600, sd=6)
    lines = winner_lines(games, np.asarray([g.line for g in games]))
    pairs = hs.pair_up(lines, np.ones(len(lines.line), dtype=bool))
    pairs = replace(pairs, d=np.where(lines.season == 2010, np.random.default_rng(2).choice([-0.45, 0.45], len(pairs.d)), 0),
                    usable=np.ones(len(pairs.d), dtype=bool))
    result = hs.scored_margin(games)
    season = np.asarray([g.season for g in games] + [0])
    for changed, same in ((2010, True), (2009, False)):
        # A shift of 0.45 only just pays; one season of errors 50 points larger takes all its bets away.
        line = np.asarray([g.line for g in games] + [0])
        other = np.where(season == changed, result + np.where(result >= line, 50, -50), result)
        chosen = [hs.handicap_bets(pairs, r, (2010,), {2010: 1.0}).game.tolist() for r in (result, other)]
        assert len(chosen[0]) == 600 and (chosen[0] == chosen[1]) == same


def test_games_outside_the_cohort_never_enter_part_b():
    games, lines = part_b_sample(0.0)
    games = [replace(g, neutral=True, home_score=g.home_score + 50) if i % 5 == 0 else g for i, g in enumerate(games)]
    result = hs.scored_margin(games)
    assert np.isnan(result[::5]).all() and np.isfinite(result[1::5]).all()
    found = hs.part_b(games, lines, hd.wrong_rows(lines))
    counted = {r["period"]: r["games"] for r in found["rows"] if r["version"] == hs.PRIMARY_B}
    assert counted["development"] == 7 * 480 and counted["confirmation"] == 3 * 480


def test_every_row_that_contradicts_the_winners_odds_returns_in_its_own_version():
    games = make_games(range(2008, 2019), 600)
    implied = np.asarray([np.clip(g.line, -11, 11) for g in games])
    offered = implied.copy()
    last = np.flatnonzero(np.asarray([g.season for g in games]) == 2018)
    wrong_side = last[implied[last] >= 6][:7]
    far = last[(implied[last] >= 0) & (implied[last] <= 3)][:5]
    offered[wrong_side], offered[far] = -0.5, implied[far] + 7
    lines = winner_lines(games, implied, 1, offered)
    reason = hd.wrong_rows(lines)
    assert Counter(reason.tolist()) == {"": 6600 - 7, hd.CONTRADICTS: 7}
    ok, _, table = hs.usable_rows(lines, make_lines("total", [2018], [0], [0], [200]))
    assert np.flatnonzero(~ok).tolist() == sorted([*wrong_side, *far])
    assert {r["reason"]: r["rows"] for r in table if r["market"] == "handicap"} == {
        "usable": 6588, hd.CONTRADICTS: 7, "4 points or more from the winner's odds": 5}
    rows = {(r["version"], r["period"]): r["rows"] for r in hs.part_b(games, lines, reason)["rows"]}
    assert rows[(hs.PRIMARY_B, "confirmation")] == 1800 - 12
    assert rows[("with rows that contradict the winner's odds", "confirmation")] == 1800


def test_a_cheap_side_moves_the_offered_line_towards_it():
    lines = make_lines("handicap", [2010, 2010], [0, 1], [0, 0], [5.0, -5.0], first=[1.8, 2.05], second=[2.05, 1.8],
                       win_home=1.9, win_away=1.9)
    moved = hs.pair_up(lines, np.ones(2, dtype=bool), adjust=True).line - lines.line
    assert moved == pytest.approx([(2.05 / 3.85 - 0.5) / 0.033, -(2.05 / 3.85 - 0.5) / 0.033]) and moved[0] > 0


def test_the_price_adjusted_slope_measures_the_result_from_the_adjusted_line():
    games = make_games(range(2008, 2019), 600)
    rng = np.random.default_rng(13)
    lean = rng.choice([-0.06, 0, 0.06], len(games))  # chance the prices add to the home side: up to 1.8 points
    truth = np.asarray([np.clip(g.line, -11, 11) for g in games]) + lean / hs.PRICE_PER_POINT
    games = [replace(g, home_score=g.away_score + int(round(v) or 1)) for g, v in
             zip(games, truth + rng.normal(0, 2, len(games)), strict=True)]
    lines = winner_lines(games, truth + rng.choice([-1.0, 1.0], len(games)), 1, truth - lean / hs.PRICE_PER_POINT)
    lines = replace(lines, first=1 / (1.04 * (0.5 + lean)), second=1 / (1.04 * (0.5 - lean)))
    rows = {(r["version"], r["period"]): r["slope"] for r in hs.part_b(games, lines, hd.wrong_rows(lines))["rows"]}
    # The offered handicap and its own price hold everything, so the winner's odds add nothing to the two together.
    assert rows[("price-adjusted", "both")] == pytest.approx(0, abs=0.1)
    assert rows[(hs.PRIMARY_B, "both")] > 0.3


def test_part_b_is_decided_two_sided_on_development_and_one_sided_on_confirmation():
    def rows(low, p5):
        return [{"version": hs.PRIMARY_B, "period": "development", "ci": [low, 1.0], "p5": low + 0.1},
                {"version": hs.PRIMARY_B, "period": "confirmation", "ci": [p5 - 0.1, 1.0], "p5": p5}]

    for low, p5, expected in ((0.01, 0.05, True), (-0.01, 0.05, False), (0.01, -0.01, False)):
        assert hs.decide_b(rows(low, p5), [])["adds information"] == expected


# --- Part C ----------------------------------------------------------------------------------------------------


def apart_sample(market, share, seed=21, per_season=300):
    """Five bookmakers; one of them is 1.5 points off in a third of the games. ``share`` of the gap is real."""
    games = make_games(range(2009, 2019), per_season, seed=seed)
    rng = np.random.default_rng(seed)
    centre = np.asarray([g.line if market == "handicap" else g.total for g in games])
    off = rng.choice([-1.5, 0, 0, 0, 0, 1.5], len(games))
    truth = centre + off * (1 - share)
    value = np.round(truth + rng.normal(0, 10, len(games))).astype(int)
    if market == "handicap":
        games = [replace(g, home_score=g.away_score + int(v or 1)) for g, v in zip(games, value, strict=True)]
    else:
        games = [replace(g, home_score=int(v) - g.away_score) for g, v in zip(games, value, strict=True)]
    game = np.repeat(np.arange(len(games)), 5)
    line = np.repeat(centre, 5)
    line[1::5] += off
    return games, make_lines(market, [games[i].season for i in game], game, np.tile(np.arange(5), len(games)), line)


@pytest.mark.parametrize("market", ["handicap", "total"])
def test_part_c_finds_a_planted_gap_and_rejects_an_empty_one(market):
    games, lines = apart_sample(market, 1.0, per_season=900)
    found = hs.part_c(games, {market: (lines, np.ones(len(lines.line), dtype=bool))})
    assert found["decision"][market]["adds information"]
    t = next(r for r in found["t"] if r["case"] == "median of the others, gaps of 1 or more" and r["period"] == "both")
    assert t["slope"] == pytest.approx(1, abs=0.25)
    games, lines = apart_sample(market, 0.0)
    found = hs.part_c(games, {market: (lines, np.ones(len(lines.line), dtype=bool))})
    assert not any(found["decision"][market].values())


def test_the_gap_bets_on_the_side_that_gets_the_better_line():
    line = np.asarray([-4.0, 4.0])  # median -2.5: at -4 the home side gets 1.5 more points; at 4 it gives 1.5 more
    for market in ("handicap", "total"):
        lines = make_lines(market, [2010, 2010], [0, 1], [0, 0], line, first=[1.8, 1.8], second=[2.1, 2.1])
        bets = hs.gap_bets(hs.Gaps(lines, np.asarray([-2.5, 2.5]), np.asarray([-3.0, 3.0])), 1.0)
        assert bets.won_by.tolist() == [1, 1]
        assert bets.odds.tolist() == [1.8, 2.1]  # home or over, then visitor or under
        assert bets.fair == pytest.approx([2.1 / 3.9, 1.8 / 3.9])
    assert len(hs.gap_bets(hs.Gaps(lines, np.asarray([-2.5, 2.5]), np.asarray([0.0, 0])), 1.0, 1.5).game) == 0


def test_a_gap_needs_at_least_three_other_bookmakers():
    games = make_games((2010,), 8)
    game = np.repeat([0, 1], [3, 4])
    lines = make_lines("total", [2010] * 7, game, [0, 1, 2, 0, 1, 2, 3], [200, 202, 202, 200, 202, 202, 203])
    found = hs.gaps_of(games, lines, np.ones(7, dtype=bool))
    assert set(found.lines.game.tolist()) == {1} and found.gap.tolist() == [-2, 0, 0, 1]


def test_part_c_must_pass_every_check_with_and_without_large_gaps():
    kinds = ("all", "without gaps of 3 or more")

    def decided(changes):
        bets = [{"market": "total", "gap": 1.0, "rows": kind, "period": period, "above_price_ci": [0.01, 0.1],
                 "above_price_p": 0.01, "above_price_p5": 0.001, "return": 2.0, "return_ci": [0.5, 4.0],
                 **changes.get((period, kind), {})}
                for period in ("development", "confirmation", "both") for kind in kinds]
        return hs.decide_c(bets, ["total"])["total"]

    assert all(decided({}).values())
    for kind in kinds:
        for period, change in (("development", {"above_price_ci": [-0.01, 0.1]}), ("development", {"above_price_p": 0.06}),
                               ("confirmation", {"above_price_p5": -0.001})):
            found = decided({(period, kind): change})
            assert not found[f"passes on {period}"] and not found["adds information"] and not found["worth building"]


def test_two_interchangeable_bookmakers_give_one_half_whatever_the_results():
    rng = np.random.default_rng(4)
    game, line = np.repeat(np.arange(500), 2), rng.normal(0, 5, 1000)
    first, second = hs.all_pairs(game)
    result = rng.normal(50, 1, 500)[game]
    x, y = line[second] - line[first], result[first] - line[first]
    assert (x @ y) / (x @ x) == pytest.approx(0.5)
    own, other = hs.two_of_each(np.concatenate([game, [900]]), rng)
    assert len(own) == 500 and np.all(own != other) and np.array_equal(game[own], game[other])


def test_the_density_says_what_one_point_changes():
    rng = np.random.default_rng(9)
    line = rng.choice([4.0, 4.5], 200_000)
    distance = np.round(line + rng.normal(0, 12, len(line))) - line
    for width in (5.0, 3.0):
        share = math.erf(width / 12 / math.sqrt(2))  # of a normal curve within the window
        assert hs.density(distance, width).mean() == pytest.approx(share / (2 * width), abs=0.0008)
    assert hs.density(np.asarray([5.0, -4.5, 5.5]), 5.0).tolist() == pytest.approx([0.05, 0.1, 0])


# --- Part D and decisions --------------------------------------------------------------------------------------


def test_the_weight_of_a_forecast_that_knows_more_than_the_line():
    games = [replace(g, fixture_id=str(i)) for i, g in enumerate(make_games(range(2023, 2027), 300, sd=8))]
    truth = {g.fixture_id: g.line + 0.5 * (g.margin - g.line) for g in games}
    line = {g.fixture_id: g.line + (i % 5 - 2) for i, g in enumerate(games)}
    rows = {(r["period"], r["model"]): r for r in hs.part_d(games, line, truth, line)}
    assert rows[("2025-26", "with M5b")]["weight"] == pytest.approx(2)
    assert rows[("2025-26", "with M5b")]["difference"] < 0
    assert rows[("2022-23 to 2024-25", "present ensemble")]["weight_ci"][0] < 0.5


def test_decision_rules_at_their_limits():
    def bets(late, low):
        return [{"period": "confirmation", "return": late}, {"period": "both", "return_ci": [low, 9.0]}]

    assert hs.worth_building(bets(0.1, 0.1))
    assert not hs.worth_building(bets(0.0, 0.1)) and not hs.worth_building(bets(0.1, 0.0))
    rows = [{"variant": v, "ci": [-1, high], "p": p, "log_loss_difference": value} for v, high, p, value in
            (("one", -0.1, 0.03, -0.2), ("two", -0.1, 0.02, -0.1))]
    assert hs.choose_a(rows) == "one"  # Holm: 0.04 and 0.04
    rows[0]["p"] = 0.06
    assert hs.choose_a(rows) == "two"  # 0.04 and 0.06
    rows[1]["ci"] = [-1, 0.0]
    assert hs.choose_a(rows) is None


def test_results_that_are_too_good_are_flagged():
    flags = hs.suspicious({"C": [{"market": "total", "return_ci": [0.1, 2], "bets": 300, "win_rate": 0.56}],
                           "A": [{"variant": "x", "log_loss_difference": -0.0031}],
                           "B": [{"version": hs.REVERSED, "bets": 900, "win_rate": 0.7, "return_ci": [-1, 2]}]})
    assert len(flags) == 3
