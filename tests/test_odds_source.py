"""The source of the closing lines and the step of Daily Update, against synthetic answers in the documented form."""

import io
import json
import sqlite3
from datetime import UTC, date, datetime, timedelta
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import pytest

from nba_win_estimator import closing_lines as cl
from nba_win_estimator import market_store as store
from nba_win_estimator import market_values as mv
from nba_win_estimator import odds_source as source
from nba_win_estimator import odds_step
from nba_win_estimator.current_data import GameObservation
from nba_win_estimator.features import Fixture
from nba_win_estimator.forecast_ledger import (
    append_closing_records,
    read_snapshot,
    settle_results,
    utc_text,
)

KEY = "made-up-key"
DAY = date(2026, 12, 1)
TIP = datetime(2026, 12, 2, 1, tzinfo=UTC)
LATE = TIP + timedelta(minutes=8)  # When the ball really went up.
NOW = TIP + timedelta(hours=17)
FIXTURE = Fixture("bdl:700", 2027, DAY, "BOS", "PHI")
GAME = {"fixture_id": "bdl:700", "game_date": DAY.isoformat(), "away_team_id": "PHI", "home_team_id": "BOS",
        "tipoff_utc": utc_text(TIP)}


def stamp(minutes):
    return (LATE + timedelta(minutes=minutes)).isoformat()


def history(*rows):
    """Prices as ``(minutes from the real tipoff, price, open)``, newest first as one page of the documentation has it."""
    return {"players": {"0": [{"createdAt": stamp(at), "price": price, "active": active} for at, price, active in reversed(rows)]}}


def catalogue():
    def market(number, kind, period, line, names):
        return {"marketId": number, "sportId": 11, "playerProp": False, "marketType": kind, "period": period, "handicap": line,
                "outcomes": [{"outcomeId": number * 10 + place, "outcomeName": name} for place, name in enumerate(names)]}
    return [market(1, "totals", "result", 221.5, ("Over", "Under")), market(2, "totals", "result", 222.0, ("Under", "Over")),
            market(3, "totals", "p1", 55.5, ("Over", "Under")), market(4, "spreads", "result", -4.5, ("1", "2")),
            market(5, "moneyline", "result", 0, ("1", "2")), market(6, "teamtotals-team2", "p1", 27.5, ("Over", "Under")),
            {**market(7, "totals", "result", 30.5, ("Over", "Under")), "playerProp": True},
            market(8, "moneyline", "result", 0, ("1", "X", "2")), market(9, "totals", "p2", 55.5, ("Over", "Under")),
            {**market(10, "totals", "result", 2.5, ("Over", "Under")), "sportId": 10}]


def book(**markets):
    return {"markets": {number.removeprefix("m"): {"outcomes": {str(int(number[1:]) * 10 + place): rows for place, rows in
                                                                enumerate(sides)}} for number, sides in markets.items()}}


def prices():
    flat = history((-300, 1.90, True))
    return {"bookmakers": {"pinnacle+30": book(
        m1=(history((-300, 1.70, True), (-2, 1.85, True), (5, 1.10, True)), history((-300, 2.10, True), (-2, 2.01, True))),
        m2=(history((-60, 1.95, True)), history((-60, 1.91, True), (3, 5.0, True))),
        m3=(flat, history((-300, 1.94, True))),
        m4=(flat, flat), m5=(history((-50, 1.55, True)), history((-50, 2.60, True))),
        m6=(history((-300, 1.9, True), (-90, 1.9, False)), flat)),
        "sts-pl": book(m1=(history((-9, 1.88, True)), history((-9, 1.88, True))))}}


def fixture(**changes):
    return {"fixtureId": "id1", "tournamentName": "NBA", "statusId": 2, "participant1Name": "Boston Celtics",
            "participant2Name": "Philadelphia 76ers", "startTime": TIP.isoformat(), "trueStartTime": LATE.isoformat(), **changes}


class Service:
    """Answers like the source and keeps what was asked."""

    def __init__(self, **answers):
        self.asked, self.waited, self.time = [], [], 0.0
        self.answers = {"/v4/account": {"subscriptions": [{"request_limit": 250, "request_count": 40}]},
                        "/v4/bookmakers": [{"slug": "pinnacle+30"}, {"slug": "sts-pl"}], "/v4/markets": catalogue(),
                        "/v4/fixtures": [fixture()], "/v4/historical-odds": prices(), **answers}

    def open(self, request, timeout):
        parts = urlsplit(request.full_url)
        assert parse_qs(parts.query)["apiKey"] == [KEY] and timeout == source.TIMEOUT
        self.asked.append((parts.path, {name: value[0] for name, value in parse_qs(parts.query).items() if name != "apiKey"}))
        answer = self.answers[parts.path]
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(answer if isinstance(answer, bytes) else json.dumps(answer).encode())

    def client(self):
        return source.Client(KEY, self.open, self.waited.append, lambda: self.time)


def refusal(status, code="X"):
    return HTTPError(f"https://api.oddspapi.io/v4/account?apiKey={KEY}", status, f"no {KEY}", {},
                     io.BytesIO(json.dumps({"error": {"code": code, "message": f"bad key {KEY}"}}).encode()))


# --- Answers ---------------------------------------------------------------------------------------------------


def test_every_market_of_the_program_is_found_by_type_and_period_whatever_the_order_of_its_outcomes():
    found = source.market_map(catalogue())
    assert {number: row[:2] for number, row in found.items()} == {
        "1": [mv.FULL, 221.5], "2": [mv.FULL, 222.0], "3": ["q1_total", 55.5], "4": [mv.HANDICAP, -4.5], "5": [mv.WINNER, None],
        "6": ["q1_away", 27.5]}
    assert found["1"][2:] == ["10", "11"] and found["2"][2:] == ["21", "20"]  # Over first, whatever the source has first.


def test_the_closing_line_is_the_last_pregame_one_with_the_closest_odds():
    rows = {row.market: row for row in source.closes(prices(), "pinnacle+30", source.market_map(catalogue()), LATE)}
    # 222.0 at 1.91 / 1.95 beats 221.5 at 1.85 / 2.01; its price from after the tipoff is not used.
    assert (rows[mv.FULL].line, rows[mv.FULL].first, rows[mv.FULL].second) == (222.0, 1.91, 1.95)
    assert rows[mv.FULL].price_at == LATE - timedelta(minutes=60)
    assert (rows[mv.WINNER].line, rows[mv.WINNER].first) == (None, 1.55) and rows[mv.HANDICAP].line == -4.5
    assert "q1_away" not in rows  # Taken down 90 minutes before the tipoff: no closing price.
    assert source.closes(prices(), "nobody", source.market_map(catalogue()), LATE) == []
    with pytest.raises(source.OddsError, match="another form"):
        source.closes([], "pinnacle+30", {}, LATE)


def test_a_price_at_the_very_tipoff_is_live_and_one_side_alone_is_no_line():
    markets = source.market_map(catalogue())
    answer = {"bookmakers": {"b": book(m1=(history((-5, 1.9, True), (0, 1.5, True)), history((-5, 1.92, True))),
                                      m3=(history((-5, 1.9, True)), {"players": {}}))}}
    row, = source.closes(answer, "b", markets, LATE)
    assert (row.market, row.first) == (mv.FULL, 1.9)


@pytest.mark.parametrize("changes", [
    {"tournamentName": "NBA Cup Women"}, {"statusId": 1}, {"participant1Name": "Boston"}, {"startTime": "soon"},
    {"participant1Name": "Philadelphia 76ers", "participant2Name": "Boston Celtics"},
    {"startTime": (TIP + timedelta(days=1)).isoformat()}, {"trueStartTime": (TIP + timedelta(hours=4)).isoformat()}])
def test_a_game_is_matched_only_without_doubt(changes):
    assert source.match(GAME, source.nba_games([fixture()])).cut == LATE
    assert source.match(GAME, source.nba_games([fixture(**changes)])) is None
    assert source.match(GAME, source.nba_games([fixture(), fixture(fixtureId="id2")])) is None  # Two of them: a doubt.


def test_without_the_real_tipoff_the_planned_one_counts():
    game, = source.nba_games([fixture(trueStartTime=None)])
    assert game.cut == TIP


def test_the_calls_wait_as_documented():
    service = Service()
    client = service.client()
    client.get("/v4/historical-odds", fixtureId="1")
    client.get("/v4/account")
    client.get("/v4/historical-odds", fixtureId="2")
    assert service.waited == [pytest.approx(3.1)] and client.calls == 3


@pytest.mark.parametrize(("answer", "text"), [
    (refusal(401), "does not accept the key"), (refusal(429, "REQUEST_LIMIT_EXCEEDED"), "requests are used up"),
    (refusal(500), "error 500"), (URLError(f"cannot reach ?apiKey={KEY}"), "could not be reached"),
    (TimeoutError(KEY), "could not be reached"), (b"<html>made-up-key</html>", "could not be read"), ({"a": 1}, "did not say")])
def test_no_failure_ever_shows_the_key_or_the_address(answer, text, tmp_path, monkeypatch):
    client = Service(**{"/v4/account": answer}).client()
    assert KEY not in repr(client)
    with pytest.raises(source.OddsError, match=text) as caught:
        source.quota(client.get("/v4/account"))
    assert KEY not in str(caught.value) and "http" not in str(caught.value) and caught.value.__cause__ is None
    monkeypatch.delenv(source.KEY_ENV, raising=False)
    with pytest.raises(source.OddsError, match="No key is stored"):
        source.key()


# --- The check and the step --------------------------------------------------------------------------------------


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A journal with one finished game, whose total and Q1 total are priced lines without a closing line."""
    output = tmp_path / "exports"
    output.mkdir()
    ledger = output / "forecast_ledger.sqlite3"
    settle_results(ledger, observations=[GameObservation(FIXTURE, "scheduled", TIP, TIP - timedelta(hours=5), "a" * 64, None, None)],
                   now=TIP - timedelta(hours=5))
    settle_results(ledger, observations=[GameObservation(FIXTURE, "final", TIP, NOW, "b" * 64, 110, 104)], now=NOW)

    def cases(snapshot):
        return [cl.Case(dict(GAME), market, TIP, line, utc_text(TIP - timedelta(hours=4)), False,
                        {cl.AS_RECORDED: ("OVER", "A")}, tuple(row for row in snapshot.closing_lines if row["market"] == market))
                for market, line in (("total", 220.5), ("q1_total", 54.5))]

    monkeypatch.setattr(cl, "clv_cases", cases)
    monkeypatch.setattr(cl, "write_clv_views", lambda *args, **more: written.append(more))
    written = []
    return tmp_path, output, ledger, written


def switch(data_dir, on=True, now=NOW, own=""):
    path = store.store_path(data_dir)
    changes = odds_step.switch_changes(store.read(path), on, now)
    store.save(path, [*changes, store.setting_change(store.read(path), odds_step.OWN_BOOK, own)], now=now)
    return store.read(path)


def test_the_step_stays_off_until_the_check_passed_and_the_start_never_moves(world):
    data_dir, output, ledger, _ = world
    service = Service()
    assert odds_step.step(data_dir, output, client=service.client, now=NOW) == {} and service.asked == []
    with pytest.raises(store.MarketError, match="First run the check"):
        odds_step.switch_changes([], True, NOW)
    before = ledger.read_bytes()
    text, failed = odds_step.check(data_dir, output, client=service.client(), now=NOW)
    assert failed == {} and len(service.asked) == 5 and ledger.read_bytes() == before
    assert "You can switch the closing lines on" in text and "Found: closing Total at Pinnacle for PHI @ BOS (222, " in text
    assert "Found: closing Q1 total" in text and "NOT found: closing Q1 home" in text and "Polish bookmakers (STS)" in text
    assert KEY not in text and KEY.encode() not in store.store_path(data_dir).read_bytes()
    assert not odds_step.switched_on(store.read(store.store_path(data_dir)))
    assert odds_step.start_date(switch(data_dir)) == date(2026, 12, 3)  # The NBA date after today's, 2 December.
    switch(data_dir, False, NOW + timedelta(days=5))
    entries = switch(data_dir, True, NOW + timedelta(days=9))
    assert odds_step.start_date(entries) == date(2026, 12, 3) and odds_step.switched_on(entries)


@pytest.mark.parametrize("answers", [
    {"/v4/fixtures": []}, {"/v4/bookmakers": [{"slug": "sts-pl"}]}, {"/v4/historical-odds": {"bookmakers": {}}}, {"/v4/markets": []}])
def test_a_source_without_what_is_needed_does_not_pass(world, answers):
    data_dir, output, *_ = world
    text, failed = odds_step.check(data_dir, output, client=Service(**answers).client(), now=NOW)
    assert failed == {"odds_check_failed": True} and "did not pass" in text
    assert not odds_step.passed(store.read(store.store_path(data_dir)))


def ready(world, own=""):
    data_dir, output, *_ = world
    odds_step.check(data_dir, output, client=Service().client(), now=NOW)
    switch(data_dir, own=own)
    return data_dir, output


def test_the_step_stores_each_missing_line_once_with_source_bookmaker_and_price_time(world):
    data_dir, output = ready(world, "sts-pl")
    service = Service()
    status = odds_step.step(data_dir, output, client=service.client, now=NOW)
    assert status == {"closing_lines_fetched": 2, "odds_message": "2 closing lines fetched, 41 of 250 requests used this month"}
    rows = {row["market"]: row for row in read_snapshot(world[2], now=NOW).closing_lines}
    assert set(rows) == {"total", "q1_total"}
    assert (rows["total"]["line"], rows["total"]["source"], rows["total"]["bookmaker"]) == (222.0, "oddspapi", "pinnacle+30")
    assert rows["total"]["price_at_utc"] == utc_text(LATE - timedelta(minutes=60))
    assert world[3][-1]["start"] == date(2026, 12, 3)
    entries = store.read(store.store_path(data_dir))
    assert mv.closings(entries, GAME, mv.WINNER).first == 1.55 and mv.closings(entries, GAME, mv.HANDICAP).line == -4.5
    own = [entry for entry in entries if entry.kind == store.CLOSE and "|own:" in entry.key]
    assert [(entry.body["bookmaker"], entry.body["line"]) for entry in own] == [("sts-pl", 221.5)]
    assert [path for path, _ in service.asked].count("/v4/historical-odds") == 1  # One question for the whole game.
    again = Service()
    assert odds_step.step(data_dir, output, client=again.client, now=NOW + timedelta(hours=1)) == {} and again.asked == []


def test_a_line_typed_by_hand_is_never_replaced(world):
    data_dir, output = ready(world)
    typed = {"fixture_id": "bdl:700", "game_date": DAY.isoformat(), "away_team_id": "PHI", "home_team_id": "BOS",
             "market": "total", "line": 219.5, "row": 1}
    append_closing_records(world[2], lambda known: cl.plan_closing_import(known, [typed], recorded_at=NOW), now=NOW)
    status = odds_step.step(data_dir, output, client=Service().client, now=NOW)
    rows = {row["market"]: row for row in read_snapshot(world[2], now=NOW).closing_lines}
    assert status["closing_lines_fetched"] == 1 and (rows["total"]["line"], rows["total"]["source"]) == (219.5, "manual")


def test_the_reserve_a_failure_and_three_tries(world):
    data_dir, output = ready(world)
    low = Service(**{"/v4/account": {"subscriptions": [{"request_limit": 250, "request_count": 200}]}})
    status = odds_step.step(data_dir, output, client=low.client, now=NOW)
    assert "only 50 of 250 requests are left" in status["odds_error"] and len(low.asked) == 1
    assert "1 finished game has no closing line yet" in status["odds_error"]
    broken = Service(**{"/v4/historical-odds": refusal(500)})
    assert "error 500" in odds_step.step(data_dir, output, client=broken.client, now=NOW)["odds_error"]
    last = store.latest(store.read(store.store_path(data_dir)), store.STEP)[odds_step.LAST].body
    assert (last["left"], last["days_left"]) == (1, 6) and "error 500" in last["problem"]
    for number in range(3):  # The source has no such game: three questions, then never again.
        none = Service(**{"/v4/fixtures": []})
        odds_step.step(data_dir, output, client=none.client, now=NOW + timedelta(days=number))
        assert len(none.asked) == 2
    none = Service()
    assert odds_step.step(data_dir, output, client=none.client, now=NOW + timedelta(days=4)) == {} and none.asked == []


def test_one_bad_game_stops_no_other_and_uses_up_its_own_tries(monkeypatch):
    games = [odds_step.Wanted({**GAME, "fixture_id": name}, TIP, True, 5) for name in ("a", "b", "c")]
    monkeypatch.setattr(source, "match", lambda game, _known: source.SourceGame(game["fixture_id"], DAY, "BOS", "PHI", TIP, LATE))
    monkeypatch.setattr(source, "closes", lambda answer, *_rest: [] if answer == "fine" else answer["x"])

    class Asked:
        def get(self, path, **params):
            if path != "/v4/historical-odds":
                return []
            if params["fixtureId"] == "a":
                raise source.GameError("The source answered with error 404: it does not have this")
            return "fine" if params["fixtureId"] == "c" else {}

    _, _, seen, problem = odds_step._fetch(Asked(), games, {}, "")
    texts = [seen[store.game_key(one.game)] for one in games]
    assert problem == "" and "404" in texts[0] and "another form" in texts[1] and "no closing price" in texts[2]


def test_updates_of_one_day_are_one_try_and_a_game_given_up_is_named(world):
    data_dir, output = ready(world)
    for hour in range(4):
        text = odds_step.step(data_dir, output, client=Service(**{"/v4/historical-odds": refusal(404)}).client,
                              now=NOW + timedelta(minutes=hour))["odds_message"]
        assert "Not asked for again" not in text
    for day in (1, 2):
        text = odds_step.step(data_dir, output, client=Service(**{"/v4/fixtures": []}).client, now=NOW + timedelta(days=day))["odds_message"]
    assert "Not asked for again: PHI @ BOS (2026-12-01)" in text


def test_a_busy_journal_is_a_warning(world, monkeypatch):
    data_dir, output = ready(world)

    def busy(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(odds_step, "append_closing_records", busy)
    assert "database is locked" in odds_step.step(data_dir, output, client=Service().client, now=NOW)["odds_error"]


def test_an_unreadable_file_never_moves_the_start_of_counting(world, tmp_path):
    ready(world)
    path = store.store_path(tmp_path)
    assert odds_step.counted_start(path) == date(2026, 12, 3) and odds_step.counted_start(tmp_path / "none.sqlite3") is None
    path.write_bytes(b"not a database, but long enough to be read as a damaged one" * 20)
    assert odds_step.counted_start(path) == odds_step.NEVER


def test_the_window_closes_after_seven_days(world):
    data_dir, output = ready(world)
    late = Service()
    assert odds_step.step(data_dir, output, client=late.client, now=TIP + timedelta(days=7, minutes=1)) == {} and not late.asked
