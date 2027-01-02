"""My lines beside Pinnacle's: chances instead of bare lines, the share t of its own, and what a proposal makes of it."""

from dataclasses import replace
from datetime import timedelta

import numpy as np
import pytest
from chance_world import NIGHT, NOW, TIP, clv_row, line
from pregame_world import FORTUNA, PIN, SUPERBET
from test_proposal import VALUES, Desk

from nba_win_estimator import (
    arbitrage,
    bets_store,
    market_store,
    market_values,
    pregame,
)
from nba_win_estimator.app import accounts, pinnacle, proposal, real_chance
from nba_win_estimator.app.pinnacle import (
    APART,
    BARE,
    CAUTION,
    CHANGED,
    CHECK,
    FAR,
    GONE,
    MISSING,
    USED,
)
from nba_win_estimator.app.real_chance import Share
from nba_win_estimator.market_store import OWN, Entry
from nba_win_estimator.pregame import Offer, Quote

MINUTE = timedelta(minutes=1)
FLAT = {"full": Share("full"), "q1": Share("q1")}
D = VALUES["q1_team"].d


def game_of(mine):
    return {"fixture_id": mine.fixture_id, "game_date": mine.game_date, "away_team_id": mine.away, "home_team_id": mine.home,
            "tipoff": mine.tipoff}


class Night:
    """What the bookmakers showed and what I saved, in memory."""

    def __init__(self):
        """Settings says that neither bookmaker takes tax; the tax has tests of its own in test_bookmaker_tax.py."""
        self.entries, self.offers = [Entry(1, market_store.SETTING, pregame.UNTAXED, 1, NOW - timedelta(days=30), {"value": ["Fortuna", "Superbet"]})], []

    def show(self, book, mine, *quotes, minutes=0):
        """One fetch of one market, minutes after the line was entered."""
        self.offers.append(Offer(book, mine.entered + minutes * MINUTE, mine.game_date, {
            market_store.game_key(game_of(mine)): {mine.market: tuple(Quote(*quote) for quote in quotes)}}))
        return self

    def own(self, mine, first=None, second=None, *, book=FORTUNA, minutes=0, value=None):
        """My saved line: fetched at ``book``, or typed when the name is no slug of the source."""
        at = mine.entered + minutes * MINUTE
        fetched = book in (FORTUNA, SUPERBET)
        origin = {"source": "oddspapi", "book": book, "at_utc": market_store.text(at)} if fetched else {"source": "manual", "book": book}
        change = market_values.own_change(self.entries, game_of(mine), mine.market, value or mine.line, first, second, origin)
        self.entries.append(Entry(len(self.entries) + 1, change.kind, change.key, change.replaces + 1, at, change.body))
        return self

    def checked(self, mine, other, *, minutes=0):
        change = pregame.check_change(self.entries, game_of(mine), mine.market, mine.line, other)
        self.entries.append(Entry(len(self.entries) + 1, change.kind, change.key, change.replaces + 1, mine.entered + minutes * MINUTE, change.body))
        return self

    def compare(self, mine, *, now=NOW, seconds=(), bets=()):
        return pinnacle.tonight([mine], self.entries, self.offers, seconds, bets, VALUES, now)[mine.key]


def evening(desk, night, *lines, clv=(), now=NOW, choices=None):
    from chance_world import book
    return proposal.evening(book(*lines), clv, desk.entries, desk.world.scores, now, VALUES, choices=choices, offers=night.offers,
                            typed=night.entries)


# --- The gap ---------------------------------------------------------------------------------------------------


def test_the_example_of_the_guide_is_a_gap_of_about_0_5_and_not_of_1():
    mine = line(1, side="UNDER", market="q1_home", value=25.5)
    one = Night().own(mine, 2.05, 1.80).show(PIN, mine, (24.5, 1.91, 1.91)).compare(mine)
    assert one.verdict == USED and one.side == "UNDER"
    assert one.p_mine == pytest.approx(0.4675, abs=1e-4) and one.p_other == pytest.approx(0.433, abs=1e-4)
    assert abs(one.gap) == pytest.approx(0.515, abs=0.001)


def test_nothing_is_counted_twice():
    """The start holds what my own odds say, the gap only the rest: together they never pass Pinnacle's own chance."""
    mine = line(1, side="UNDER", market="q1_home", value=25.5)
    one = Night().own(mine, 2.05, 1.80).show(PIN, mine, (24.5, 1.91, 1.91)).compare(mine)
    # A bare gap of one point at a start of 53.2% would give 0.532 + 0.067 x 1.0 / 2 = 56.6%, close to Pinnacle's 56.7% at half of t.
    assert one.start("UNDER") == 0.5 and one.start("OVER") == one.p_mine
    assert one.chance("UNDER", Share("q1"), VALUES["q1_team"]) == pytest.approx(0.5 + D * CAUTION * 0.5 * 0.515, abs=2e-4)
    # The other way round: my over pays 2.05 and Pinnacle takes both sides as equal at my line. The gap is what my odds lack.
    even = Night().own(mine, 2.05, 1.80).show(PIN, mine, (25.5, 1.91, 1.91)).compare(mine)
    assert even.side == "OVER" and even.p_other == 0.5
    whole = even.start("OVER") + D * even.gap
    assert whole == pytest.approx(0.5)  # Even the whole gap brings the over only to Pinnacle's one half.
    assert even.chance("OVER", Share("q1"), VALUES["q1_team"]) < 0.5


@pytest.mark.parametrize(("mine_odds", "pin_odds", "side"), [((1.80, 2.05), (1.91, 1.91), "UNDER"), ((2.05, 1.80), (1.91, 1.91), "OVER"),
                                                             ((1.9, 1.9), (1.8, 2.04), "OVER"), ((1.9, 1.9), (2.04, 1.8), "UNDER")])
def test_uneven_odds_make_a_gap_at_the_same_line_in_both_directions(mine_odds, pin_odds, side):
    mine = line(1, side="OVER", market="q1_total", value=55.5)
    one = Night().own(mine, *mine_odds).show(PIN, mine, (55.5, *pin_odds)).compare(mine)
    assert one.side == side and 0.4 < abs(one.gap) < 0.8
    assert one.chance("OVER", FLAT["q1"], VALUES["q1_total"]) + one.chance("UNDER", FLAT["q1"], VALUES["q1_total"]) < 1.02


def test_a_line_that_pinnacle_does_not_show_is_taken_from_the_nearest_one():
    mine = line(1, side="OVER", value=221.5)
    one = Night().own(mine, 1.9, 1.9).show(PIN, mine, (219.5, 1.9, 1.9), (223.5, 1.9, 1.9), (224.5, 2.0, 1.8)).compare(mine)
    assert one.other in (219.5, 223.5) and abs(one.gap) == pytest.approx(2.0)
    exact = Night().own(mine, 1.9, 1.9).show(PIN, mine, (221.5, 1.75, 2.1), (223.5, 1.9, 1.9)).compare(mine)
    assert exact.other == 221.5 and exact.gap == pytest.approx((1 / 1.75 / (1 / 1.75 + 1 / 2.1) - 0.5) / 0.022)
    assert Night().own(mine, 1.9, 1.9).show(PIN, mine, (227.5, 1.9, 1.9)).compare(mine).verdict == FAR  # Beyond what d holds for.
    assert Night().own(mine, 1.9, 1.9).show(PIN, mine).compare(mine).verdict == MISSING


def test_missing_odds_are_assumed_and_the_assumption_is_said():
    mine = line(1, side="OVER", market="q1_total", value=55.5)
    none = Night().show(PIN, mine, (56.5, 1.9, 1.9)).compare(mine)
    assert none.p_mine == 0.5 and "both sides are taken as equal" in none.assumed and none.gap == pytest.approx(1)
    over = Night().own(mine, 2.0, None, book="Betclic").show(PIN, mine, (56.5, 1.9, 1.9)).compare(mine)
    assert over.p_mine == pytest.approx(0.5 * mine.odds / 2.0) and "only the odds of over are known" in over.assumed
    under = Night().own(mine, None, 2.0, book="Betclic").show(PIN, mine, (56.5, 1.9, 1.9)).compare(mine)
    assert under.p_mine == pytest.approx(1 - 0.5 * mine.odds / 2.0)
    assert Night().own(mine, 1.9, 1.9).show(PIN, mine, (56.5, 1.9, 1.9)).compare(mine).assumed == ""


# --- The time that counts ---------------------------------------------------------------------------------------


def test_lines_of_one_click_are_together_and_a_typed_one_after_11_minutes_is_not():
    mine = line(1, side="OVER", value=221.5)
    assert Night().own(mine, 1.9, 1.9).show(PIN, mine, (222.5, 1.9, 1.9)).compare(mine).verdict == USED
    typed = lambda minutes: Night().own(mine, 1.9, 1.9, book="Betclic").show(PIN, mine, (222.5, 1.9, 1.9), minutes=minutes)  # noqa: E731
    assert typed(10).compare(mine).verdict == USED
    late = typed(11)
    assert late.compare(mine).verdict == APART and late.compare(mine).gap is None
    # Eleven minutes later I look again and say that my line still stands: now both are of the same minutes.
    look = real_chance.check_change([], mine, mine.entered + 11 * MINUTE)
    seen = [Entry(1, look.kind, look.key, 1, mine.entered + 11 * MINUTE, look.body)]
    assert late.compare(mine, bets=seen).verdict == USED
    assert late.compare(mine, bets=seen, now=mine.entered + 10 * MINUTE).verdict == MISSING  # Nothing of this was known then.


def test_a_later_fetch_confirms_my_fetched_line_with_its_new_odds_and_a_vanished_one_is_not_compared():
    mine = line(1, side="OVER", value=221.5)
    night = Night().own(mine, 1.9, 1.9).show(FORTUNA, mine, (221.5, 1.9, 1.9)).show(PIN, mine, (222.5, 1.9, 1.9))
    night.show(FORTUNA, mine, (221.5, 1.8, 2.0), (222.5, 1.9, 1.9), minutes=30).show(PIN, mine, (222.5, 1.9, 1.9), minutes=30)
    one = night.compare(mine)
    assert one.verdict == USED and one.at == mine.entered + 30 * MINUTE and (one.first, one.second) == (1.8, 2.0)
    night.show(FORTUNA, mine, (223.5, 1.9, 1.9), minutes=50).show(PIN, mine, (223.5, 1.9, 1.9), minutes=50)
    assert night.compare(mine).verdict == GONE
    shown = evening(Desk(), night, mine)
    assert shown.picks[0].decision == proposal.NOT_NOW["gone"] and not shown.bets


def test_a_line_saved_on_inputs_and_not_imported_stops_the_old_one():
    mine = line(1, side="OVER", value=221.5)
    night = Night().own(mine, 1.9, 1.9, minutes=5, value=223.5).show(PIN, mine, (223.5, 1.9, 1.9), minutes=5)
    assert night.compare(mine).verdict == CHANGED
    assert evening(Desk(), night, mine).picks[0].decision == proposal.NOT_NOW["changed"]
    # A line saved by an older version says nothing new: the evening is the one it was.
    old = Night().own(mine, 1.9, 1.9, minutes=5, value=223.5)
    old.entries = [replace(entry, body={name: value for name, value in entry.body.items() if name not in ("source", "book", "at_utc")})
                   for entry in old.entries]
    assert evening(Desk(), old, mine).picks == evening(Desk(), Night(), mine).picks


def test_a_pinnacle_line_that_i_typed_later_wins():
    mine, desk = line(1, side="OVER", value=221.5), Desk()
    night = Night().own(mine, 1.9, 1.9).show(PIN, mine, (221.5, 1.9, 1.9))
    desk.second(mine, 223.5, name="pinnacle", minutes=2)
    seconds = real_chance.read_seconds(desk.entries, NOW)
    one = night.compare(mine, seconds=seconds)
    assert (one.other, one.other_first, one.gap) == (223.5, None, pytest.approx(2.0))
    night.show(FORTUNA, mine, (221.5, 1.9, 1.9), minutes=4).show(PIN, mine, (221.5, 1.9, 1.9), minutes=4)
    assert night.compare(mine, seconds=seconds).other == 221.5  # The newest one of both ways counts.


# --- The proposal ----------------------------------------------------------------------------------------------


def test_the_gap_moves_a_pick_by_a_part_of_t_and_against_it_by_all_of_t():
    mine = line(1, side="OVER", market="q1_home", value=26.5)
    up = Night().own(mine, 1.9, 1.9).show(PIN, mine, (27.5, 1.9, 1.9))
    shown = evening(Desk(), up, mine)
    assert shown.picks[0].chance.p == pytest.approx(0.5 + D * CAUTION * 0.5) and shown.picks[0].chance.from_pinnacle == pytest.approx(1)
    down = Night().own(mine, 1.9, 1.9).show(PIN, mine, (25.5, 1.9, 1.9))
    pick = evening(Desk(), down, mine).picks[0]
    assert pick.chance.p == pytest.approx(0.5 - D * 0.5) and pick.chance.line == 26.5 and not pick.chance.book  # Never "take Pinnacle's line".


def test_the_larger_of_two_moves_counts_and_never_their_sum():
    one = pinnacle.Compared(line(1, side="OVER"), USED, NOW, gap=3.0)
    assert one.points("OVER", FLAT["full"], 0.4, 5) == pytest.approx(CAUTION * 1.5)
    assert one.points("OVER", FLAT["full"], 2.0, 5) == 2.0
    assert one.points("UNDER", FLAT["full"], 2.0, 5) == pytest.approx(2.0 - 1.5)


def test_a_large_gap_waits_for_my_check_but_counts_against_me_at_once():
    mine = line(1, side="OVER", market="q1_home", value=26.5)
    night = Night().own(mine, 1.95, 1.95).show(PIN, mine, (28.5, 1.9, 1.9))
    assert night.compare(mine).verdict == CHECK
    assert evening(Desk(), night, mine).picks[0].chance.p == 0.5
    against = Night().own(mine, 1.9, 1.9).show(PIN, mine, (24.5, 1.9, 1.9))
    assert against.compare(mine).verdict == CHECK and evening(Desk(), against, mine).picks[0].chance.p == pytest.approx(0.5 - D)
    night.checked(mine, 28.5)
    shown = evening(Desk(), night, mine)
    assert night.compare(mine).verdict == USED and shown.picks[0].chance.p == pytest.approx(0.5 + D * CAUTION)
    assert [bet.picks[0].line.key for bet in shown.bets] == [mine.key] and "gap_to_pinnacle" in shown.bets[0].body["legs"][0]["shown"]


def test_with_another_second_bookmaker_the_lower_chance_holds():
    mine, desk = line(1, side="OVER", market="q1_home", value=26.5), Desk()
    night = Night().own(mine, 1.9, 1.9).show(PIN, mine, (27.5, 1.9, 1.9))
    desk.second(mine, 26.5)
    assert evening(desk, night, mine).picks[0].chance.p == 0.5  # The other one has my line, so there is no gap to it.
    desk = Desk()
    desk.second(mine, 27.5)
    assert evening(desk, night, mine).picks[0].chance.p == pytest.approx(0.5 + D * CAUTION * 0.5)


def test_without_a_fetch_every_evening_is_as_before():
    """Nothing new stands in a proposal that Pinnacle had no part in, so an update of the app stores no new revision."""
    mine, other, desk = line(1, side="OVER"), line(2, side="UNDER", market="q1_total", value=55.5), Desk()
    desk.edge(mine, 2.5)
    shown = evening(desk, Night(), mine, other)
    text = bets_store._json(proposal.proposal_body(shown))
    assert "pinnacle" not in text and shown.picks == desk.tonight(mine, other).picks
    assert not pinnacle.table(shown.compared.values(), shown.pinnacle_shares, VALUES, lambda one: 1.0, 1.95)


def test_a_typed_and_a_fetched_line_give_the_same_chance_and_stake():
    mine, desk = line(1, side="OVER", market="q1_home", value=26.5), Desk()
    both = [evening(desk, Night().own(mine, 1.95, 1.89, book=book).show(PIN, mine, (28.5, 1.9, 1.9)).checked(mine, 28.5), mine)
            for book in ("Betclic", FORTUNA)]
    bodies = [proposal.proposal_body(shown) for shown in both]
    assert bodies[0] == bodies[1] and both[0].bets


def test_the_table_puts_the_gap_that_is_worth_most_first_and_knows_what_pays():
    full, team = line(1, side="OVER", value=221.5), line(2, side="OVER", market="q1_home", value=26.5)
    night = Night().own(full, 1.9, 1.9).own(team, 1.9, 1.9)
    night.offers.append(Offer(PIN, full.entered, NIGHT, {
        market_store.game_key(game_of(full)): {"full": (Quote(223.5, 1.9, 1.9),)},
        market_store.game_key(game_of(team)): {"q1_home": (Quote(28.0, 1.9, 1.9),)}}))
    found = pinnacle.tonight([full, team], night.entries, night.offers, (), (), VALUES, NOW)
    rows = pinnacle.table(found.values(), FLAT, VALUES, lambda one: 1.0, 1.95)
    assert [row.compared.key for row in rows] == [team.key, full.key]  # 1.5 points of a team's Q1 line are worth more than 2 of a total.
    assert not rows[1].pays and rows[1].needed == pytest.approx(1 / 1.9)


def test_the_sizes_a_gap_needs_are_those_of_the_task():
    sizes = [pinnacle.needed_gap(1.85, 0.5, VALUES[name]) for name in ("full", "q1_total", "q1_team")]
    assert [round(size, 1) for size in sizes] == [3.7, 1.7, 1.2]
    assert pinnacle.needed_gap(1.85, 0.5 * CAUTION, VALUES["full"]) is None  # More than the page ever compares.


# --- What it learns --------------------------------------------------------------------------------------------


def _season(count, share, *, noise=0.0):
    """Lines of earlier games two points below Pinnacle's, with a closing line that went ``share`` of the way."""
    from datetime import date
    rng, night, lines, rows = np.random.default_rng(5), Night(), [], []
    for number in range(count):
        day = date(2026, 10, 10) + timedelta(days=number)
        row = clv_row(f"p{number}", day, round(2 * 2 * share + rng.normal(0, noise), 2))
        closed = real_chance.read_closed([row], NOW)[0]
        mine = replace(line(1, side="OVER", value=closed.line), fixture_id=closed.fixture_id, game_date=closed.game_date, tipoff=closed.tipoff,
                       entered=closed.tipoff - timedelta(hours=5), stored=closed.tipoff - timedelta(hours=5), result=("Won", "Lost")[number % 2])
        night.own(mine, 1.9, 1.9).show(PIN, mine, (closed.line + 2, 1.9, 1.9)).show(PIN, mine, (closed.line + 0.5, 1.9, 1.9), minutes=280)
        lines.append(mine)
        rows.append(row)
    return night, lines, rows


def test_the_share_of_pinnacle_is_learned_apart_and_can_only_go_down():
    for share, wanted in ((0.05, "low"), (0.5, "start"), (1.0, "start")):
        night, lines, rows = _season(110, share, noise=0.3)
        past = pinnacle.history(lines, night.entries, night.offers, (), VALUES, NOW)
        assert [one.gap for one in past] == pytest.approx([2.0] * 110)  # The moment at which I took the line, not the last fetch.
        found = pinnacle.shares(past, real_chance.read_closed(rows, NOW), VALUES, (), NOW)["full"]
        assert found.pairs == 110 and (found.t < 0.3 if wanted == "low" else found.t == 0.5), share
        change, = real_chance.reading_changes({}, {"full": found}, pinnacle.FAMILY)
        assert change.key == "t:pinnacle_full:100"
        # An older version, and the share of the other bookmakers, never read it.
        entry = Entry(1, change.kind, change.key, 1, NOW, change.body)
        assert real_chance.learn([], [entry], NOW)["full"].read_at == 0


def test_typed_lines_of_pinnacle_leave_the_share_of_the_other_bookmakers():
    mine, desk = line(1, side="OVER", value=221.5), Desk()
    desk.second(mine, 223.5, name="Pinnacle")
    shown = evening(desk, Night(), mine)
    assert shown.shares["full"].pairs == 0 and shown.picks[0].chance.from_pinnacle == pytest.approx(2.0)


def test_the_record_counts_how_the_favoured_sides_ended():
    night, lines, _ = _season(20, 0.5)
    lines[0] = replace(lines[0], side="UNDER", result="Won")  # The gap favoured the over, so its side lost.
    rows = pinnacle.record(pinnacle.history(lines, night.entries, night.offers, (), VALUES, NOW))
    assert [(row.name, row.games, row.won, row.lost) for row in rows] == [("Full game, half a point or more", 20, 9, 11)]


# --- The simulation of Stage 23B, small -------------------------------------------------------------------------


def _shown_and_true(part, mine, pinnacles, *, seed=1, count=800_000):
    """The mean shown and true chance of the sides that qualify, with true lines, two noisy bookmakers and margins. Each
    bookmaker has its usual noise in points and a share of gross errors; the sizes give gaps like those measured on 2026-12-30."""
    from math import erf, pi, sqrt
    rng, d = np.random.default_rng(seed), D
    spread = 1 / (d * sqrt(2 * pi))
    normal = np.vectorize(lambda value: 0.5 * (1 + erf(value / sqrt(2))))
    grid = np.linspace(-4, 4, 4001)
    chance = lambda value: np.interp(value, grid, normal(grid))  # noqa: E731
    true = 28 + rng.random(count)

    def book(errs, margin):
        view = true + rng.normal(0, errs[0], count) + (rng.random(count) < errs[1]) * rng.normal(0, 1.2, count)
        shown = np.floor(view) + 0.5
        over = chance((view - shown) / spread) * (1 + margin)
        return shown, np.round(1 / over, 2), np.round(1 / (1 + margin - over), 2)

    (mine, over, under), (other, first, second) = book(mine, 0.074), book(pinnacles, 0.044)
    p_mine, p_other = under / (over + under), second / (first + second)
    gap = pinnacle.gap_points(p_mine, pinnacle.moved_chance(p_other, other, mine, d), d)
    side = gap > 0
    shown = np.minimum(0.5, np.where(side, p_mine, 1 - p_mine)) + d * np.minimum(part * np.abs(gap), 2)
    real = chance((true - mine) / spread)
    real = np.where(side, real, 1 - real)
    use = shown * np.minimum(np.where(side, over, under), 1.95) > 1
    assert use.sum() > 100
    return shown[use].mean(), real[use].mean()


def test_the_shown_chance_is_not_above_the_true_one_with_the_cautious_part():
    small, large = (0.22, 0.01), (0.44, 0.02)
    assert np.subtract(*_shown_and_true(0.5, small, large)) > 0.015  # Why the caution is there: Pinnacle errs more than my bookmaker.
    for mine, pin in ((large, small), ((0.33, 0.015), (0.33, 0.015)), (small, large)):
        shown, true = _shown_and_true(0.5 * CAUTION, mine, pin)
        assert shown <= true + 0.01


# --- Two accounts ----------------------------------------------------------------------------------------------

TWO = pregame.Chosen(FORTUNA, SUPERBET, untaxed=("Fortuna", "Superbet"))


def test_the_better_price_of_the_other_account_counts_line_odds_and_tax():
    mine = line(1, side="OVER", value=221.5)
    night = Night().own(mine, 1.9, 1.9).show(FORTUNA, mine, (221.5, 1.9, 1.9)).show(PIN, mine, (221.5, 2.5, 1.5))
    night.show(SUPERBET, mine, (221.5, 1.93, 1.87), (220.5, 1.88, 1.92))
    one = night.compare(mine)
    best = accounts.better(one, "OVER", 1.9, night.offers, TWO, VALUES["full"])
    # (0.5 + 0.022) x 1.88 = 0.981 beats 0.5 x 1.93 = 0.965.
    assert (best.book, best.line, best.odds) == ("Superbet", 220.5, 1.88) and best.more == pytest.approx(0.522 * 1.88 - 0.95)
    assert accounts.better(one, "OVER", 1.9, night.offers, replace(TWO, taxed=("Superbet",)), VALUES["full"]) is None
    assert accounts.better(one, "OVER", 1.9, night.offers, replace(TWO, further=""), VALUES["full"]) is None  # Not switched on.
    assert accounts.better(replace(one, at=one.at + 11 * MINUTE), "OVER", 1.9, night.offers, TWO, VALUES["full"]) is None


def test_pairs_are_searched_between_my_accounts_only_and_only_of_the_same_minutes():
    mine = line(1, side="OVER", value=221.5)
    night = Night().show(FORTUNA, mine, (221.5, 2.1, 1.7)).show(SUPERBET, mine, (221.5, 1.7, 2.0)).show(PIN, mine, (221.5, 3.0, 3.0))
    rows = lambda **more: accounts.rows([game_of(mine)], night.entries, night.offers, replace(TWO, **more), NOW)  # noqa: E731
    pair, = accounts.pairs(rows())
    assert (pair.first.bookmaker, pair.second.bookmaker) == ("Fortuna", "Superbet") and pair.margin == pytest.approx(1 / (1 / 2.1 + 0.5) - 1)
    assert not accounts.pairs(rows(taxed=("Fortuna",))) and not rows(further="")
    # What I typed for Betclic takes part, with the time at which I typed it.
    night.own(mine, 1.6, 2.2, book="Betclic", minutes=5)
    assert {(pair.first.bookmaker, pair.second.bookmaker) for pair in accounts.pairs(rows())} == {("Fortuna", "Betclic"), ("Fortuna", "Superbet")}
    night.entries.clear()
    night.own(mine, 1.6, 2.2, book="Betclic", minutes=11)
    assert {pair.second.bookmaker for pair in accounts.pairs(rows())} == {"Superbet"}
    assert accounts.rows([{**game_of(mine), "tipoff": NOW}], night.entries, night.offers, TWO, NOW) == []
    # Only the last fetch of a bookmaker counts: a line that it no longer shows makes no pair.
    night.show(SUPERBET, mine, (222.5, 1.9, 1.9), minutes=3)
    assert not accounts.pairs(rows())
    assert arbitrage.TOGETHER == real_chance.TOGETHER == pregame.OLD


def test_the_names_of_the_sides():
    assert [accounts.side_name("handicap", side, "DEN", "DAL", -4.5) for side in (0, 1)] == ["DEN −4.5", "DAL +4.5"]
    assert accounts.side_name("winner", 1, "DEN", "DAL", None) == "DAL" and accounts.side_name("full", 0, "DEN", "DAL", 221.5) == "Over 221.5"


assert OWN and TIP


def test_closing_line_value_is_described_by_the_bookmaker_of_my_line():
    from datetime import date

    from nba_win_estimator.app import clv_books
    from nba_win_estimator.forecast_ledger import utc_text
    rows = [clv_row(name, date(2027, 1, 5), clv) | {"clv": "" if clv is None else str(clv)} for name, clv in
            (("a", 1.0), ("b", -0.5), ("c", None), ("d", 2.0), ("e", 3.0))]
    tipoff, entries = real_chance.read_closed(rows[:1], NOW)[0].tipoff, []
    for number, (name, book, value, late) in enumerate((("a", FORTUNA, 220.5, False), ("b", FORTUNA, 220.5, False), ("c", FORTUNA, 220.5, False),
                                                        ("d", "Betclic", 220.5, False), ("e", FORTUNA, 222.5, False), ("a", SUPERBET, 220.5, True)), 1):
        at = tipoff + (1 if late else -60) * MINUTE
        entries.append(Entry(number, OWN, f"{name}|2027-01-05|A|B|full", 1 + late, at, {
            "market": "full", "line": value, "first": None, "second": None, "source": "manual", "book": book, "at_utc": utc_text(at)}))
    found = {row.book: row for row in clv_books.by_book(rows, entries)}
    assert (found["Fortuna"].lines, found["Fortuna"].closed, found["Fortuna"].mean, found["Fortuna"].positive) == (3, 2, 0.25, 0.5)
    assert found["Betclic"].mean == 2.0 and found[clv_books.BY_HAND].lines == 1  # The line of "e" is another one than the saved.
    assert list(found)[-1] == clv_books.BY_HAND


# --- What the review of v5.9.0 found -----------------------------------------------------------------------------


def seconds_of(mine, value, *, minutes, book="Pinnacle", checked=False):
    at = mine.entered + minutes * MINUTE
    return real_chance.SecondLine(mine.fixture_id, mine.game_date, mine.market, book, value, at, mine.line, mine.side, mine.entered, mine.tipoff, checked)


def look_at(mine, minutes):
    """I said that my line still stands."""
    at = mine.entered + minutes * MINUTE
    return Entry(1, bets_store.CHECK, "|".join(mine.key), 1, at, {"line": mine.line, "at_utc": bets_store.text(at)})


def later(mine, minutes):
    return mine.entered + minutes * MINUTE


@pytest.mark.parametrize("side", ["OVER", "UNDER"])
def test_a_gap_against_a_side_never_counts_less_when_it_is_larger(side):
    mine = line(1, side=side, market="q1_home", value=28.5)
    sign, chances = (1 if side == "OVER" else -1), []
    for points in (0, 1, 1.5, 2, 2.5, 4, 8):
        one = Night().own(mine, 1.92, 1.92).show(PIN, mine, (28.5 - sign * points, 1.91, 1.91)).compare(mine)
        chances.append(one.chance(side, FLAT["q1"], VALUES["q1_team"], move=2.6))
        far = Night().own(mine, 1.92, 1.92).show(PIN, mine, (28.5 + sign * points, 1.91, 1.91)).compare(mine)
        assert far.chance(side, FLAT["q1"], VALUES["q1_team"]) <= 0.5 + VALUES["q1_team"].d * CAUTION / 2 * 1.5 + 1e-9  # Far in its favour: not believed.
    assert chances == sorted(chances, reverse=True) and one.verdict == FAR and chances[-1] == chances[3]


def test_new_odds_for_the_same_line_have_their_own_time():
    mine = line(1, side="OVER", market="q1_home", value=26.5)
    night = Night().own(mine, 1.64, 2.25, book="Betclic").show(PIN, mine, (27.5, 1.85, 1.97)).own(mine, 1.95, 1.85, book="Betclic", minutes=55)
    one = night.compare(mine, now=later(mine, 56))
    assert one.verdict == APART and one.at == later(mine, 55) and one.first == 1.95
    night.show(PIN, mine, (27.5, 1.85, 1.97), minutes=57)
    assert night.compare(mine, now=later(mine, 58)).verdict == USED


def test_my_look_never_brings_back_older_odds_of_a_fetched_line():
    mine = line(1, side="OVER", market="q1_home", value=26.5)
    night = Night().own(mine, 1.95, 1.93).show(FORTUNA, mine, (26.5, 1.70, 2.12), minutes=50).show(PIN, mine, (26.5, 1.65, 2.25), minutes=50)
    one = night.compare(mine, now=later(mine, 53), bets=[look_at(mine, 52)])
    assert one.first == 1.70 and one.verdict == USED and one.at == later(mine, 52)
    night.show(FORTUNA, mine, (28.5, 1.9, 1.9), minutes=60)
    assert night.compare(mine, now=later(mine, 63), bets=[look_at(mine, 62)]).verdict == GONE


def test_my_look_at_a_large_gap_says_nothing_about_later_odds():
    mine = line(1, side="OVER", market="q1_home", value=26.5)
    night = Night().own(mine, 1.9, 1.9).show(PIN, mine, (28.0, 1.9, 1.9)).checked(mine, 28.0, minutes=1)
    assert night.compare(mine, now=later(mine, 2)).verdict == USED
    night.show(FORTUNA, mine, (26.5, 1.95, 1.85), minutes=55).show(PIN, mine, (28.0, 1.65, 2.30), minutes=55)
    assert night.compare(mine, now=later(mine, 56)).verdict == CHECK
    night.checked(mine, 28.5, minutes=56).checked(mine, 28.0, minutes=57)
    assert night.compare(mine, now=later(mine, 58)).verdict == USED


@pytest.mark.parametrize(("market", "points", "odds"), [("full", 3.0, (1.93, 1.95)), ("q1_total", 1.5, (1.93, 1.95)), ("q1_home", 1.5, (1.98, 1.92))])
@pytest.mark.parametrize("sign", [1, -1])
def test_a_gap_of_exactly_the_limit_asks_for_a_check(market, points, odds, sign):
    value = {"full": 220.5, "q1_total": 55.5, "q1_home": 28.5}[market]
    mine = line(1, side="OVER", market=market, value=value)
    one = Night().own(mine, *odds).show(PIN, mine, (value + sign * points, *odds)).compare(mine)
    assert abs(one.gap) == pytest.approx(points) and one.verdict == CHECK


def test_without_my_odds_a_gap_counts_only_against_a_side():
    for market, value in (("q1_total", 55.5), ("full", 221.5)):
        mine = line(1, side="OVER", market=market, value=value)
        one = Night().show(PIN, mine, (value + 1, 1.9, 1.9)).compare(mine)
        group = VALUES[real_chance.GROUP[market]]
        assert one.verdict == BARE and one.chance("OVER", FLAT["q1"], group) == 0.5 and one.chance("UNDER", FLAT["q1"], group) < 0.5
    row = pinnacle.table([one], FLAT, VALUES, lambda one: 1.0, 1.95)[0]
    assert not row.known and not row.pays


def test_the_odds_of_a_side_follow_from_those_of_the_other_one():
    """Only the under is typed. The over is not priced at the default odds, which stand for two equal sides."""
    mine = line(1, side="OVER", market="q1_home", value=26.5, odds=1.9)
    night = Night().own(mine, None, 2.15, book="Betclic").show(PIN, mine, (26.5, 1.75, 2.1))
    one = night.compare(mine)
    assert 1 / one.likely_odds("OVER") + 1 / 2.15 == pytest.approx(2 / 1.9) and one.likely_odds("UNDER") == 2.15
    pick = evening(Desk(), night, mine).picks[0]
    assert pick.line.odds == pytest.approx(one.likely_odds("OVER")) and pick.chance.p == pytest.approx(one.chance("OVER", FLAT["q1"], VALUES["q1_team"]))
    leg = proposal.Leg(mine.fixture_id, mine.game_date, mine.away, mine.home, mine.market, "OVER", mine.line, mine.tipoff)
    shown = evening(Desk(), night, mine)
    typed = proposal.coupon_chance([leg], shown, VALUES, [mine], {"full": 1.9, "q1": 1.9}, pick.line.odds)
    assert typed == pytest.approx(pick.chance.p, abs=1e-6)  # The form starts at the same chance and does not take it off twice.


def test_a_typed_pinnacle_line_is_not_together_with_odds_of_a_later_fetch():
    mine = line(1, side="OVER", market="q1_home", value=26.5)
    night = Night().own(mine, 1.9, 1.9).show(FORTUNA, mine, (26.5, 1.95, 1.95), minutes=55)
    assert night.compare(mine, now=later(mine, 56), seconds=[seconds_of(mine, 27.5, minutes=2)]).verdict == APART
    assert Night().own(mine, 1.9, 1.9).compare(mine, now=later(mine, 56), seconds=[seconds_of(mine, 27.5, minutes=2)]).verdict == USED


def test_a_new_line_counts_from_its_saving_and_not_from_its_fetching():
    """Fetched before the import of the old line and saved after it."""
    mine = line(1, side="OVER", market="q1_home", value=26.5)
    night = Night()
    change = market_values.own_change((), game_of(mine), mine.market, 28.5, 1.9, 1.9,
                                      {"source": "oddspapi", "book": FORTUNA, "at_utc": market_store.text(later(mine, -3))})
    night.entries.append(Entry(1, change.kind, change.key, 1, later(mine, 2), change.body))
    assert night.compare(mine, now=later(mine, 4)).verdict == CHANGED


def test_the_age_of_a_proposal_includes_the_other_bookmakers_price():
    mine = line(1, side="OVER", value=227.5)
    desk = Desk()
    night = Night().own(mine, 1.9, 1.9).show(FORTUNA, mine, (227.5, 1.9, 1.9), minutes=58).show(PIN, mine, (227.5, 1.9, 1.9), minutes=58)
    shown = evening(desk, night, mine, now=later(mine, 59))
    pick = shown.picks[0]
    second = replace(pick, chance=replace(pick.chance, second=seconds_of(mine, 225.5, minutes=1, book="Betbook"), verdict=real_chance.OTHER))
    assert proposal.seen_at(shown, [pick]) == later(mine, 58) and proposal.seen_at(shown, [second]) == later(mine, 1)


@pytest.mark.parametrize("side", ["OVER", "UNDER"])
def test_the_form_and_the_table_name_the_same_chance_for_a_line_without_a_grade(side):
    mine = line(1, side="OVER", market="q1_home", value=26.5, grade="Pass")
    night = Night().own(mine, 1.85, 1.95).show(PIN, mine, (25.5, 1.91, 1.91))
    shown = evening(Desk(), night, mine)
    one = shown.compared[mine.key]
    leg = proposal.Leg(mine.fixture_id, mine.game_date, mine.away, mine.home, mine.market, side, mine.line, mine.tipoff)
    typed = proposal.coupon_chance([leg], shown, VALUES, [mine], {"full": 1.9, "q1": 1.9}, one.odds(side))
    assert typed == pytest.approx(one.chance(side, FLAT["q1"], VALUES["q1_team"]), abs=1e-6)


def test_the_record_takes_the_odds_at_which_i_took_the_line():
    mine = line(1, side="OVER", market="q1_home", value=26.5)
    night = Night().own(mine, 1.9, 1.9, book="Betclic").show(PIN, mine, (26.5, 1.9, 1.9)).own(mine, 2.3, 1.6, book="Betclic", minutes=70)
    past, = pinnacle.history([mine], night.entries, night.offers, (), VALUES, TIP + timedelta(hours=1))
    assert past.at == mine.entered and past.gap == pytest.approx(0)
    late = Night().own(mine, book="Betclic").own(mine, 1.9, 1.9, book="Betclic", minutes=4).show(PIN, mine, (26.5, 1.9, 1.9))
    assert pinnacle.history([mine], late.entries, late.offers, (), VALUES, TIP + timedelta(hours=1))[0].at == later(mine, 4)
