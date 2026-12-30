"""The lines before the games: what one click asks, takes, leaves out and stores. Every answer is made up."""

import sqlite3
from dataclasses import replace
from datetime import timedelta

import pytest
from pregame_world import (
    DAY,
    FORTUNA,
    GAMES,
    LIST,
    MINUTE,
    NOW,
    PIN,
    STS,
    SUPERBET,
    TIP,
    both,
    evening,
    game,
    listed,
    market,
    offered,
    ready,
    refusal,
    source,
)
from test_odds_source import KEY, no_games

from nba_win_estimator import market_store as store
from nba_win_estimator import market_values as mv
from nba_win_estimator import odds_source, pregame, pregame_store

NAME = store.game_key(GAMES[0])
ODDS = "/v4/odds-by-tournaments"


def run(folder, service, now=NOW, games=GAMES):
    return pregame.fetch(folder, games, DAY.isoformat(), client=service.client, clock=lambda: now)


def offers(folder):
    return pregame.offers(pregame_store.read(store.store_path(folder)))


def paths(service):
    return [path for path, _ in service.asked]


def one(folder, *markets, slug=FORTUNA, **more):
    """What is kept of one game with these markets."""
    ready(folder)
    done = run(folder, source({slug: [offered("BOS", "PHI", slug, markets, **more)], PIN: []}))
    return pregame.newest(offers(folder), slug), done


# --- One click -------------------------------------------------------------------------------------------------


def test_a_click_asks_each_bookmaker_once_and_the_list_of_games_once_for_the_date(tmp_path):
    path = ready(tmp_path, further=SUPERBET)
    service = source({slug: both(slug) for slug in (FORTUNA, PIN, SUPERBET)})
    done = run(tmp_path, service)
    assert paths(service) == ["/v4/account", "/v4/fixtures", ODDS, ODDS, ODDS]
    assert [more["bookmaker"] for name, more in service.asked if name == ODDS] == [FORTUNA, PIN, SUPERBET]
    assert "statusId" not in service.asked[1][1] and service.asked[2][1]["tournamentIds"] == "132"
    assert (done.problem, done.left_out, done.left) == ("", (), 250 - 40 - 4)
    assert done.text == "Fortuna: 2 games, 20:41. Pinnacle: 2 games, 20:41. Superbet: 2 games, 20:41"
    # 206 left, 50 in reserve and 3 for the closing lines of 29 to 31 December: 153 for evenings of 4 requests.
    assert done.evenings == 38 and pregame.known_left(store.read(path), NOW) == 206
    offer = pregame.newest(offers(tmp_path), FORTUNA)
    assert offer.label == "Fortuna, 20:41" and set(offer.games[NAME]) == set(mv.MARKETS)
    quote = offer.main(NAME, "q1_home")
    assert (quote.line, quote.first, quote.second, quote.age) == (28.0, 1.85, 1.95, 5)  # A whole line stays whole.
    later = source({slug: both(slug) for slug in (FORTUNA, PIN, SUPERBET)})
    run(tmp_path, later, NOW + timedelta(hours=1))
    assert paths(later) == ["/v4/account", ODDS, ODDS, ODDS]  # The names are known already.


def test_a_second_click_within_three_minutes_uses_the_stored_answer(tmp_path):
    ready(tmp_path)
    run(tmp_path, source({slug: both(slug) for slug in (FORTUNA, PIN)}))
    again = source({})
    done = run(tmp_path, again, NOW + 2 * MINUTE)
    assert again.asked == [] and "20:41, the stored answer" in done.text and done.left == 207
    after = source({slug: both(slug, total=223.0) for slug in (FORTUNA, PIN)})
    run(tmp_path, after, NOW + 3 * MINUTE)
    assert paths(after).count(ODDS) == 2 and pregame.newest(offers(tmp_path), FORTUNA).main(NAME, "full").line == 223.0


def test_a_second_click_asks_again_only_for_the_bookmaker_that_failed(tmp_path):
    ready(tmp_path)
    done = run(tmp_path, source({FORTUNA: lambda: refusal(404), PIN: both(PIN)}))
    assert "Fortuna: The source answered with error 404" in done.text and "Pinnacle: 2 games" in done.text
    again = source({FORTUNA: both(FORTUNA)})
    run(tmp_path, again, NOW + MINUTE)
    assert [more["bookmaker"] for name, more in again.asked if name == ODDS] == [FORTUNA]


def test_typed_by_hand_brings_only_pinnacle_and_a_name_the_plan_refuses_is_never_asked(tmp_path):
    ready(tmp_path, book="")
    service = source({PIN: both(PIN)})
    run(tmp_path, service)
    assert [more["bookmaker"] for name, more in service.asked if name == ODDS] == [PIN]
    ready(tmp_path / "sts", book=STS, further=STS)
    chosen = pregame.chosen(store.read(store.store_path(tmp_path / "sts")))
    assert chosen.slugs == (PIN,) and chosen.hand == "Betclic"


# --- What is taken ---------------------------------------------------------------------------------------------


def test_the_marked_line_is_the_main_one_and_without_a_mark_the_closest_odds(tmp_path):
    offer, _ = one(tmp_path / "a", market("full", 219.5, 1.72, 2.1, main=False), market("full", 221.5, 1.85, 1.95),
                   market("full", 223.5, 1.9, 1.9, main=False))
    assert offer.main(NAME, "full").line == 221.5 and [quote.line for quote in offer.quotes(NAME, "full")] == [219.5, 221.5, 223.5]
    offer, _ = one(tmp_path / "b", market("full", 219.5, 1.72, 2.1, main=False), market("full", 222.0, 1.88, 1.93, main=False))
    assert offer.main(NAME, "full").line == 222.0
    offer, _ = one(tmp_path / "c", market("full", 219.5, 1.72, 2.1), market("full", 222.0, 1.88, 1.93), market("full", 223, 1.9, 1.9, main=False))
    assert offer.main(NAME, "full").line == 222.0  # Several are marked: the closest of them.


@pytest.mark.parametrize("closed", [
    market("full", 221.5, 1.9, 1.9, on=False), market("full", 221.5, 1.9, 1.9, open=(True, False)), market("full", 221.5, 1.9, None),
    market("full", 221.5, 1.0, 1.9), ("10000", 5), ("999", {}), ("12215", {"marketActive": True, "outcomes": []}),
    ("12215", {"marketActive": True, "outcomes": {"122151": {"players": []}}})])
def test_a_market_that_cannot_be_bet_on_both_sides_is_left_out_alone(tmp_path, closed):
    offer, done = one(tmp_path, closed, market("winner", None, 1.6, 2.4))
    assert set(offer.games[NAME]) == {"winner"} and done.problem == ""
    assert all("closed for the moment: Total" in text for text in done.left_out)  # Said when the marked main line is the closed one.


def test_a_suspended_or_started_game_and_one_without_odds_give_nothing(tmp_path):
    for place, (more, reason) in enumerate((
            ({"suspended": True}, "suspended"), ({"status": 1}, "the game has started or is off"),
            ({"tip": NOW - MINUTE}, "the game has started or is off"), ({"tip": TIP + timedelta(hours=4)}, "its start does not fit"))):
        offer, done = one(tmp_path / str(place), *evening(), **more)
        assert not offer.games and reason in done.left_out[0]
    ready(tmp_path)
    done = run(tmp_path, source({FORTUNA: [offered("BOS", "PHI", FORTUNA, None)], PIN: lambda: no_games()}))
    assert done.text == "Fortuna: no odds yet. Pinnacle: no odds yet".replace("yet", "yet, 20:41") and done.left_out == ()


def test_our_own_tipoff_counts_too(tmp_path):
    ready(tmp_path)
    early = [game("BOS", "PHI", tip=NOW - MINUTE)]
    done = run(tmp_path, source({FORTUNA: [offered("BOS", "PHI", FORTUNA, evening(), tip=NOW + 5 * MINUTE)]},
                                games=[listed("BOS", "PHI", tip=NOW + 5 * MINUTE)]), games=early)
    assert "has started" in done.left_out[0]


def test_two_games_of_the_same_teams_are_in_doubt_and_left_out(tmp_path):
    ready(tmp_path)
    twice = [*LIST, listed("BOS", "PHI", number="id-again")]
    done = run(tmp_path, source({FORTUNA: both(FORTUNA)}, games=twice))
    assert done.left_out == ("PHI @ BOS: the source has no such game, or it is in doubt",)
    assert list(pregame.newest(offers(tmp_path), FORTUNA).games) == [store.game_key(GAMES[1])]
    # On two dates they are two games, and only that of the date asked about is taken.
    ready(tmp_path / "b")
    done = run(tmp_path / "b", source({FORTUNA: both(FORTUNA)}, games=[*LIST, listed("BOS", "PHI", number="next", tip=TIP + timedelta(days=1))]))
    assert done.left_out == ()
    # Two rows of mine for one game of the source.
    ready(tmp_path / "c")
    done = run(tmp_path / "c", source({FORTUNA: both(FORTUNA)}), games=[*GAMES, game("BOS", "PHI", "bdl:copy")])
    assert "one game for two of yours" in done.left_out[0] and list(pregame.newest(offers(tmp_path / "c"), FORTUNA).games) == [
        store.game_key(GAMES[1])]


def test_a_list_that_misses_a_game_is_asked_for_once_more_and_never_again(tmp_path):
    ready(tmp_path)
    asked = []
    for place in range(4):
        service = source({FORTUNA: both(FORTUNA)}, games=LIST[:1])
        run(tmp_path, service, NOW + place * timedelta(minutes=10))
        asked.append(paths(service).count("/v4/fixtures"))
    assert asked == [1, 1, 0, 0]


# --- Failures --------------------------------------------------------------------------------------------------


def test_a_refusal_of_my_bookmaker_costs_only_that_bookmaker(tmp_path):
    ready(tmp_path)
    done = run(tmp_path, source({FORTUNA: lambda: refusal(403, "RESTRICTED_ACCESS"), PIN: both(PIN)}))
    assert "Fortuna: your plan does not allow this bookmaker" in done.text and "Pinnacle: 2 games" in done.text and done.problem == ""
    assert pregame.newest(offers(tmp_path), FORTUNA) is None and done.left == 207


@pytest.mark.parametrize(("answer", "text"), [
    (lambda: refusal(429, "REQUEST_LIMIT_EXCEEDED"), "requests are used up"), (lambda: refusal(429), "slow down"),
    (lambda: refusal(500), "error 500"), (5, "another form"), ([5], "another form"), (b"no json", "could not be read")])
def test_a_failure_is_one_sentence_keeps_what_came_before_and_never_raises(tmp_path, answer, text):
    ready(tmp_path)
    done = run(tmp_path, source({FORTUNA: both(FORTUNA), PIN: answer}))
    said = f"{done.text}. {done.problem}"
    assert text in said and KEY not in said and "http" not in said
    assert pregame.newest(offers(tmp_path), FORTUNA).games and pregame.newest(offers(tmp_path), PIN) is None


def test_a_wrong_list_of_games_and_a_missing_check_ask_for_no_odds(tmp_path):
    ready(tmp_path)
    for games, text in ((5, "another form"), ([], "lists no NBA game"), (lambda _: no_games(), "lists no NBA game")):
        service = source({}, games=games)
        assert text in run(tmp_path, service).problem and ODDS not in paths(service)
    service = source({})
    assert "First run Check Closing Line Source" in run(tmp_path / "new", service).problem and service.asked == []


def test_the_closing_lines_and_the_reserve_go_first(tmp_path):
    ready(tmp_path)
    # 29 December: 3 days are left, so 53 requests stay for the closing lines and the reserve; a click needs 3.
    service = source({}, used=250 - 55)
    done = run(tmp_path, service)
    assert paths(service) == ["/v4/account"] and "50 stay in reserve and 3 for the closing lines" in done.problem
    assert "only 2 are free and this fetch needs 3" in done.problem
    assert run(tmp_path, source({FORTUNA: both(FORTUNA), PIN: both(PIN)}, used=250 - 56)).problem == ""
    assert pregame.free(200, NOW.replace(day=1)) == 200 - 50 - 31


def test_no_key_is_one_sentence_and_no_text_holds_one(tmp_path, monkeypatch):
    path = ready(tmp_path)
    monkeypatch.delenv(odds_source.KEY_ENV, raising=False)
    monkeypatch.setattr("nba_win_estimator.launcher.user_variable", lambda _name: None)
    assert "No key is stored" in pregame.fetch(tmp_path, GAMES, DAY.isoformat(), clock=lambda: NOW).problem
    monkeypatch.setattr("nba_win_estimator.launcher.user_variable", lambda _name: KEY)
    assert pregame.open_client().key == KEY and KEY not in repr(pregame.open_client())
    run(tmp_path, source({FORTUNA: both(FORTUNA), PIN: both(PIN)}))
    assert KEY.encode() not in path.read_bytes()


# --- The file --------------------------------------------------------------------------------------------------


def test_fetched_lines_are_append_only_in_the_backup_and_invisible_to_the_typed_values(tmp_path):
    path = ready(tmp_path)
    before = store.read(path)
    run(tmp_path, source({FORTUNA: both(FORTUNA), PIN: both(PIN)}))
    after = store.read(path)
    assert after[:len(before)] == before and {entry.kind for entry in after[len(before):]} == {store.SOURCE}
    assert mv.read_values(after) == mv.Values()  # Nothing became my line.
    with sqlite3.connect(path) as connection:
        for command in ("UPDATE quotes SET body = '{}'", "DELETE FROM quotes"):
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                connection.execute(command)
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 1  # An older version opens the file.
    connection.close()
    store.backup(path, tmp_path / "backup" / "market.sqlite3")
    assert pregame_store.read(tmp_path / "backup" / "market.sqlite3") == pregame_store.read(path) != ()


# --- My line and the market line -------------------------------------------------------------------------------


def saved(path, name, line, at, offer=None, odds=(1.9, 1.9)):
    entries = store.read(path)
    change = mv.own_change(entries, GAMES[0], name, line, *odds, pregame.origin(offer) if offer else pregame.typed_origin(entries))
    store.save(path, [change] if change else [], now=at)
    return mv.read_values(store.read(path)).own[mv.key(GAMES[0], name)]


def test_a_fetched_line_counts_from_the_time_of_fetching_and_keeps_its_origin(tmp_path):
    path = ready(tmp_path)
    run(tmp_path, source({FORTUNA: both(FORTUNA), PIN: both(PIN)}))
    offer = pregame.newest(offers(tmp_path), FORTUNA)
    mine = saved(path, "full", 221.5, NOW + 25 * MINUTE, offer)
    assert (mine.line_at, mine.source, mine.book) == (NOW, "oddspapi", FORTUNA)
    count = len(store.read(path))
    assert saved(path, "full", 221.5, NOW + 26 * MINUTE).book == FORTUNA and len(store.read(path)) == count  # Saved again unchanged.
    typed = saved(path, "full", 223.5, NOW + 30 * MINUTE)
    assert (typed.line_at, typed.source, typed.book) == (NOW + 30 * MINUTE, "manual", "Betclic")


def test_pinnacle_stands_in_for_the_market_line_only_when_none_was_typed_and_both_are_together(tmp_path):
    path = ready(tmp_path)
    run(tmp_path, source({FORTUNA: both(FORTUNA), PIN: both(PIN, total=224.0)}))
    found = offers(tmp_path)
    saved(path, "full", 221.5, NOW + 5 * MINUTE, pregame.newest(found, FORTUNA))

    def gap(found, before=TIP):
        entries = mv.before(store.read(path), before)
        values = pregame.with_reference(mv.read_values(entries), found, GAMES[0], entries, before)
        name = mv.key(GAMES[0], "full")
        return mv.gap_of(values.own[name], values.other[name])

    first = gap(found)
    assert (first.mine, first.line, first.source, first.together, first.shown) == (221.5, 224.0, "oddspapi", True, True)
    # A later fetch still shows my line as the main one: it is confirmed. When my bookmaker moved, it is not.
    run(tmp_path, source({FORTUNA: both(FORTUNA), PIN: both(PIN, total=224.0)}), NOW + 60 * MINUTE)
    assert gap(offers(tmp_path)).together
    moved = [offered("BOS", "PHI", FORTUNA, [market("full", 223.5, 1.9, 1.9), market("full", 221.5, 1.7, 2.1, main=False)])]
    run(tmp_path, source({FORTUNA: moved, PIN: both(PIN, total=224.0)}), NOW + 120 * MINUTE)
    assert not gap(offers(tmp_path)).together
    assert gap(offers(tmp_path), NOW + 90 * MINUTE).together  # Before that fetch it still was.
    entries = store.read(path)
    store.save(path, [mv.other_change(entries, GAMES[0], "full", 220.0, 9, 221.5, NOW, now=NOW + 121 * MINUTE)], now=NOW + 121 * MINUTE)
    assert (gap(offers(tmp_path)).line, gap(offers(tmp_path)).source) == (220.0, "")  # What I typed wins.


def test_a_gap_of_three_points_needs_my_look_at_exactly_these_two_lines(tmp_path):
    path = ready(tmp_path)
    run(tmp_path, source({FORTUNA: both(FORTUNA), PIN: both(PIN, total=225.0)}))
    saved(path, "full", 221.5, NOW, pregame.newest(offers(tmp_path), FORTUNA))

    def unchecked():
        entries = store.read(path)
        values = pregame.with_reference(mv.read_values(entries), offers(tmp_path), GAMES[0], entries)
        return mv.gap_of(*(kind[mv.key(GAMES[0], "full")] for kind in (values.own, values.other))).unchecked

    assert unchecked()
    store.save(path, [pregame.check_change(store.read(path), GAMES[0], "full", 221.5, 225.0)], now=NOW + MINUTE)
    assert not unchecked()
    run(tmp_path, source({FORTUNA: both(FORTUNA), PIN: both(PIN, total=226.0)}), NOW + 5 * MINUTE)
    assert unchecked()


def test_no_other_line_takes_the_place_of_a_closed_main_line(tmp_path):
    """A bookmaker closes its main line while it moves it. The lines that stay open may stand far away."""
    far = [market("full", 209.5, 1.2, 4.4, main=False), market("full", 215.5, 1.35, 3.1, main=False)]
    offer, done = one(tmp_path / "a", market("full", 221.5, 1.9, 1.9, open=(False, True)), *far, market("winner", None, 1.6, 2.4))
    assert offer.main(NAME, "full") is None and offer.nearest(NAME, "full", 221.5) is None and "closed for the moment: Total" in done.left_out[0]
    assert offer.at_line(NAME, "full", 215.5).first == 1.35 and offer.main(NAME, "winner").first == 1.6  # What was shown is kept.
    game = GAMES[0]
    assert pregame.with_reference(mv.Values(), [replace(offer, bookmaker=PIN)], game, ()).other == {}
    assert set(pregame.fill_of(offer, game, {}, mv.Values(), mv.MARKETS).quotes) == {"winner"}
    open_one, _ = one(tmp_path / "b", market("full", 221.5, 1.9, 1.9, on=False), market("full", 222.5, 1.9, 1.92), *far)
    assert open_one.main(NAME, "full").line == 222.5  # Two are marked and one of them is open.


@pytest.mark.parametrize(("answer", "text"), [(lambda: refusal(500), "error 500"), (5, "another form"), ([5], "another form"),
                                              ({"error": "x"}, "another form")])
def test_a_failure_at_my_bookmaker_costs_only_that_bookmaker(tmp_path, answer, text):
    ready(tmp_path)
    done = run(tmp_path, source({FORTUNA: answer, PIN: both(PIN)}))
    assert text in done.answers[0].problem and done.answers[1].games == 2 and done.problem == ""


def test_a_second_list_that_fails_leaves_the_stored_one_in_use(tmp_path):
    ready(tmp_path)
    run(tmp_path, source({FORTUNA: both(FORTUNA), PIN: both(PIN)}, games=LIST[:1]))
    for minutes, asked in ((5, 1), (10, 0)):  # It counts as the second list of the date, so it is not asked for again.
        service = source({FORTUNA: both(FORTUNA), PIN: both(PIN)}, games=lambda _: refusal(500))
        done = run(tmp_path, service, now=NOW + minutes * MINUTE)
        assert [one.games for one in done.answers] == [1, 1] and done.problem == "" and paths(service).count("/v4/fixtures") == asked


def test_a_line_that_i_saved_after_the_fetch_has_not_moved(tmp_path):
    path = ready(tmp_path)
    run(tmp_path, source({FORTUNA: both(FORTUNA), PIN: both(PIN)}))
    offer = pregame.newest(offers(tmp_path), FORTUNA)
    for minutes, moved in ((90, False), (-30, True)):
        entries = [] if moved else store.read(path)
        change = mv.own_change([], GAMES[0], "full", 225.5, 1.9, 1.9, {"source": "manual", "book": "Betclic"})
        held = [store.Entry(1, change.kind, change.key, 1, NOW + minutes * MINUTE, change.body)]
        fill = pregame.fill_of(offer, GAMES[0], {"full": 225.5}, mv.read_values([*entries, *held]), ["full"])
        assert ("full" in fill.moved) is moved
