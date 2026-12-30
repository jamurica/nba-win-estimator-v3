import csv
import math
from datetime import UTC, date, datetime, timedelta

import pytest

from nba_win_estimator import drift_warnings
from nba_win_estimator.bias_pricing import read_table
from nba_win_estimator.drift_warnings import (
    DRIFT_COLUMNS,
    DRIFT_FILE,
    LOG_LOSS,
    NOT_ENOUGH,
    TOTAL_BIAS,
    WARNING,
    WINDOW,
    WITHIN,
    Z,
    log_loss_check,
    prior_before,
    reference,
    settled_pairs,
    total_bias_check,
    write_drift_warnings,
)
from nba_win_estimator.forecast_ledger import LedgerSnapshot

LIVE, OTHER = "v40-ensemble-live", "v40-ensemble-other"
START = datetime(2026, 10, 21, 23, 30, tzinfo=UTC)
AS_OF = datetime(2027, 2, 1, tzinfo=UTC)


def _game(index, *, home_win=True, total_error=0.0, per_day=4):
    day = date(2026, 10, 21) + timedelta(days=index // per_day)
    tip = datetime.combine(day, START.timetz()) + timedelta(minutes=index % per_day)
    identity = {"fixture_id": f"g{index:04d}", "game_date": day.isoformat(), "home_team_id": f"H{index}",
                "away_team_id": f"A{index}", "tipoff_utc": tip.isoformat()}
    home = 115 if home_win else 105
    final = {**identity, "home_score": home, "away_score": 110}
    return identity, final, float(home + 110) - total_error


def _forecast(identity, total, *, p, version=LIVE, issued=None, fresh=True, variant="ensemble"):
    tip = datetime.fromisoformat(identity["tipoff_utc"])
    moment = issued or tip - timedelta(hours=6)
    return {**identity, "variant": variant, "forecast_kind": "prospective", "ensemble_model_version": version,
            "forecast_id": f"{identity['fixture_id']}-{version}-{moment:%H%M%S}", "generated_at_utc": moment.isoformat(),
            "p_selected_home": p, "projected_total": total, "team_box_fresh": fresh}


def _snapshot(games=WINDOW, *, p=0.5, version=LIVE, extra=(), total_error=0.0):
    forecasts, results = list(extra), []
    for index in range(games):
        identity, final, total = _game(index, total_error=total_error)
        results.append(final)
        forecasts.append(_forecast(identity, total, p=p, version=version))
    return LedgerSnapshot(forecasts, results, [], [])


def test_committed_reference_and_limit():
    body = reference()["log_loss"]
    assert (body["games"], round(body["mean"], 4), round(body["sd"], 4)) == (7214, 0.626, 0.3699)
    assert log_loss_check(_snapshot(0), LIVE, as_of=AS_OF)["limit"] == pytest.approx(
        body["mean"] + Z * body["sd"] / 10)
    # The two numbers of the protocol: a two-sided 99% limit, which for 100 games is a log loss of 0.721.
    assert Z == 2.576 and round(body["mean"] + 2.576 * body["sd"] / 10, 3) == 0.721
    assert drift_warnings.REFERENCE_FILE.name == "drift_reference.json"


def test_log_loss_needs_one_hundred_games_of_the_live_version():
    few = log_loss_check(_snapshot(WINDOW - 1), LIVE, as_of=AS_OF)
    assert (few["state"], few["games"], few["needed"], few.get("value")) == (NOT_ENOUGH, WINDOW - 1, WINDOW, None)
    assert log_loss_check(_snapshot(WINDOW, version=OTHER), LIVE, as_of=AS_OF)["games"] == 0
    assert log_loss_check(_snapshot(WINDOW), None, as_of=AS_OF)["state"] == NOT_ENOUGH


def test_log_loss_states():
    coin = log_loss_check(_snapshot(WINDOW + 20, p=0.5), LIVE, as_of=AS_OF)
    assert coin["state"] == WITHIN and coin["value"] == pytest.approx(math.log(2)) and coin["games"] == WINDOW
    assert coin["first_game"] == "2026-10-26" and coin["model_version"] == LIVE
    wrong = log_loss_check(_snapshot(WINDOW, p=0.3), LIVE, as_of=AS_OF)
    assert wrong["state"] == WARNING and wrong["value"] == pytest.approx(-math.log(0.3))


def test_a_note_comes_before_the_warning_when_the_model_is_worse_than_a_coin_flip():
    def check(p, games=WINDOW):
        return log_loss_check(_snapshot(games, p=p), LIVE, as_of=AS_OF)

    limit = check(0.5)["limit"]
    assert check(0.5)["note"] == "" == check(0.52)["note"]  # Exactly a coin flip, and better.
    worse = check(math.exp(-0.700))
    assert worse["state"] == WITHIN and "0.7000" in worse["note"] and "0.6931" in worse["note"] and "0.721" in worse["note"]
    assert check(math.exp(-(limit - 1e-6)))["note"] and check(math.exp(-(limit - 1e-6)))["state"] == WITHIN
    assert check(math.exp(-(limit + 1e-6)))["state"] == WARNING and check(math.exp(-(limit + 1e-6)))["note"] == ""
    assert not check(0.3, WINDOW - 1).get("note")  # Never from a window that is not full.


def test_the_count_starts_again_when_the_version_changed():
    snapshot = _snapshot(WINDOW)
    since = datetime.fromisoformat(snapshot.forecasts[50]["generated_at_utc"])
    check = log_loss_check(snapshot, LIVE, as_of=AS_OF, since=since)
    assert (check["state"], check["games"]) == (NOT_ENOUGH, WINDOW - 50)


def test_each_game_uses_the_newest_fresh_forecast_before_tipoff():
    identity, final, total = _game(0)
    tip = datetime.fromisoformat(identity["tipoff_utc"])
    rows = [
        _forecast(identity, total, p=0.6, issued=tip - timedelta(hours=8)),
        _forecast(identity, total, p=0.7, issued=tip - timedelta(hours=2)),
        _forecast(identity, total, p=0.1, issued=tip - timedelta(hours=1), fresh=False),  # stale
        _forecast(identity, total, p=0.2, issued=tip + timedelta(minutes=1)),  # after tipoff
        _forecast(identity, total, p=0.3, issued=tip - timedelta(minutes=30), variant="candidate"),
        _forecast(identity, total, p=0.4, issued=tip - timedelta(minutes=20), version=OTHER),
    ]
    (_, chosen), = settled_pairs(LedgerSnapshot(rows, [final], [], []), LIVE)
    assert chosen["p_selected_home"] == 0.7


def test_total_bias_against_zero_with_the_earlier_seasons_spread():
    prior = prior_before(2027)
    rows = [row for row in read_table()["families"]["ensemble"]["total"] if row["season_end_year"] < 2027]
    assert prior.seasons == len(rows) >= 2
    few = total_bias_check(_snapshot(20), as_of=AS_OF)
    assert few["state"] == NOT_ENOUGH and few["games"] == 20 and few["needed"] == 30
    centred = total_bias_check(_snapshot(WINDOW), as_of=AS_OF)
    assert centred["state"] == WITHIN and centred["value"] == pytest.approx(0.0)
    assert centred["limit"] == pytest.approx(Z * math.sqrt(prior.variance))  # Identical errors: SE 0.
    # The limit also allows for the error of the median itself: here a bias between the two limits is no warning.
    noisy = _snapshot(WINDOW)
    for index, forecast in enumerate(noisy.forecasts):
        forecast["projected_total"] += (index % 8 - 3.5) * 12 - 1.05 * centred["limit"]
    wide = total_bias_check(noisy, as_of=AS_OF)
    assert centred["limit"] < wide["value"] < wide["limit"] and wide["state"] == WITHIN
    off = total_bias_check(_snapshot(WINDOW, total_error=25.0), as_of=AS_OF)
    assert off["state"] == WARNING and off["value"] == pytest.approx(25.0)


def test_written_file(tmp_path):
    rows = write_drift_warnings(tmp_path, _snapshot(WINDOW), LIVE, as_of=AS_OF)
    with (tmp_path / DRIFT_FILE).open(encoding="utf-8", newline="") as stream:
        written = list(csv.DictReader(stream))
    assert list(written[0]) == list(DRIFT_COLUMNS)
    assert [row["check"] for row in written] == [row["check"] for row in rows] == [LOG_LOSS, TOTAL_BIAS]
    assert all(row["explanation"] for row in written) and "MAE" not in " ".join(row["check"] for row in written)
