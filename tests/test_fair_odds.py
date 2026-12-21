"""Fair odds of the issued win probability and its prospective calibration."""

from datetime import timedelta

import numpy as np
import pytest
from test_v40_live import DAY, ISSUED, TIP, _read, _slate

from nba_win_estimator.current_data import FINAL, GameObservation
from nba_win_estimator.daily_forecast import FORECAST_COLUMNS
from nba_win_estimator.data import Game
from nba_win_estimator.forecast_ledger import (
    FAIR_ODDS_COLUMNS,
    FAIR_ODDS_NOTE,
    fair_odds,
    fair_odds_fields,
    read_snapshot,
    record_update,
    settle_results,
)
from nba_win_estimator.freshness import assess
from nba_win_estimator.journal_views import (
    JOURNAL_COLUMNS,
    SUMMARY_FILE,
    write_journal_views,
)
from nba_win_estimator.v40_daily_view import (
    DAILY_ENSEMBLE_COLUMNS,
    DAILY_ENSEMBLE_FILE,
    write_daily_ensemble_view,
)
from nba_win_estimator.v40_live import (
    RELIABILITY_MINIMUM,
    SLATE_COLUMNS,
    SLATE_FILE,
    WIN_CALIBRATION_FILE,
    _calibration_rows,
    issue_shadow_rows,
    write_comparison_view,
    write_slate_view,
)
from nba_win_estimator.v41_market import MARKET_COLUMNS


def test_fair_odds_are_one_over_the_issued_probability():
    assert fair_odds(0.8) == pytest.approx(1.25)
    assert fair_odds("0.5") == pytest.approx(2.0)
    assert fair_odds(1) == 1
    for invalid in (None, "", 0, -0.1, 1.2, "n/a", True):
        assert fair_odds(invalid) is None
    fields = fair_odds_fields({"p_selected_home": 0.6, "p_selected_away": 0.4})
    assert fields == {"fair_odds_home": pytest.approx(1 / 0.6), "fair_odds_away": pytest.approx(2.5),
                      "fair_odds_note": FAIR_ODDS_NOTE}
    # An older row without the away probability uses its complement; a row without a probability has no note.
    assert fair_odds_fields({"p_selected_home": 0.75})["fair_odds_away"] == pytest.approx(4.0)
    assert fair_odds_fields({}) == dict.fromkeys(FAIR_ODDS_COLUMNS)


def test_new_columns_follow_every_column_the_workbooks_read():
    # The v4 workbooks select their columns by name; the earlier columns keep their order and the new ones are last.
    assert SLATE_COLUMNS[-3:] == JOURNAL_COLUMNS[-3:] == FAIR_ODDS_COLUMNS
    # The v3.1 workbook query requires the exact daily forecast columns, so they do not change.
    assert not set(FAIR_ODDS_COLUMNS) & set(FORECAST_COLUMNS) and FORECAST_COLUMNS[-1] == "prior_scoring_total"
    assert SLATE_COLUMNS[-4] == "forecast_id" and JOURNAL_COLUMNS[-4] == "source_id"
    tail = DAILY_ENSEMBLE_COLUMNS[DAILY_ENSEMBLE_COLUMNS.index(MARKET_COLUMNS[-1]) + 1:]
    assert tail[:5] == ("ensemble_fair_odds_home", "ensemble_fair_odds_away", "champion_fair_odds_home",
                        "champion_fair_odds_away", "fair_odds_note")
    # The v4.5 range and data-status columns follow the fair odds.
    assert tail[5:7] == ("range_min_home", "range_max_home") and tail[-1] == "forecast_data_status"


def test_fair_odds_reach_the_journal_and_every_forecast_export(tmp_path):
    observation, slate, champion = _slate()
    champion = {**champion, "p_selected_away": 0.45}  # Issued before fair odds existed: none stored.
    journal = tmp_path / "forecast_ledger.sqlite3"
    shadows = issue_shadow_rows(slate, [observation], issued_at=ISSUED, input_hash="d" * 64)
    assert all(row["fair_odds_home"] == pytest.approx(1 / 0.6) for row in shadows)
    settle_results(journal, observations=[observation], now=ISSUED)
    persisted, _, _ = record_update(journal, provenance={}, forecasts=[champion], observations=(),
                                    generated_at=ISSUED, model="v3", season=2027, shadow_forecasts=shadows)
    snapshot = read_snapshot(journal, now=ISSUED)
    stored = next(row for row in snapshot.forecasts if row.get("variant") == "ensemble")
    assert stored["fair_odds_away"] == pytest.approx(2.5) and stored["fair_odds_note"] == FAIR_ODDS_NOTE

    write_slate_view(tmp_path, DAY, slate=slate, state="ready", message="", champion_rows=persisted,
                     shadows=shadows, journal=snapshot)
    display = {row["variant"]: row for row in _read(tmp_path / SLATE_FILE)[1:]}
    assert float(display["Champion"]["fair_odds_home"]) == pytest.approx(1 / 0.55)
    assert float(display["ensemble"]["fair_odds_away"]) == pytest.approx(2.5)

    write_daily_ensemble_view(tmp_path, snapshot)
    fixture = next(row for row in _read(tmp_path / DAILY_ENSEMBLE_FILE) if row["row_type"] == "game")
    assert float(fixture["ensemble_fair_odds_home"]) == pytest.approx(1 / 0.6)
    assert float(fixture["champion_fair_odds_away"]) == pytest.approx(1 / 0.45)
    assert fixture["fair_odds_note"] == FAIR_ODDS_NOTE

    write_journal_views(tmp_path, snapshot, ISSUED, [])
    rows = {row["model_version"]: row for row in _read(tmp_path / "forecast_journal.csv")}
    assert float(rows["v3"]["fair_odds_home"]) == pytest.approx(1 / 0.55)
    assert rows["v3"]["fair_odds_note"] == FAIR_ODDS_NOTE
    summary = _read(tmp_path / SUMMARY_FILE)
    assert [row["model_version"] for row in summary] == ["v3"] and summary[0]["forecast_role"] == "champion"


def _settle(tmp_path, *, stale):
    observation, slate, champion = _slate()
    if stale:
        slate.freshness = assess([Game("a", 2027, DAY - timedelta(days=1), "BOS", "PHI", 110, 100)], set(), DAY)
    journal = tmp_path / "forecast_ledger.sqlite3"
    shadows = issue_shadow_rows(slate, [observation], issued_at=ISSUED, input_hash="d" * 64)
    settle_results(journal, observations=[observation], now=ISSUED)
    record_update(journal, provenance={}, forecasts=[champion], observations=(), generated_at=ISSUED, model="v3",
                  season=2027, shadow_forecasts=shadows)
    final = GameObservation(observation.fixture, FINAL, TIP, TIP + timedelta(hours=3), "e" * 64, 120, 110)
    settle_results(journal, observations=[final], now=final.observed_at)
    snapshot = read_snapshot(journal, now=final.observed_at)
    write_comparison_view(tmp_path, snapshot, champion="v3", research=tmp_path / "absent.csv")
    write_daily_ensemble_view(tmp_path, snapshot)
    return {(row["cohort"], row["variant"], row["row_type"]): row for row in _read(tmp_path / WIN_CALIBRATION_FILE)}


@pytest.mark.parametrize("stale", [False, True])
def test_daily_view_shows_the_data_status_of_the_ensemble_forecast(tmp_path, stale):
    _settle(tmp_path, stale=stale)
    fixture = next(row for row in _read(tmp_path / DAILY_ENSEMBLE_FILE) if row["row_type"] == "game")
    assert fixture["forecast_data_status"] == ("Stale" if stale else "Fresh")
    assert fixture["range_inputs"] == "Complete" and fixture["range_wide_total"] == "0"


def test_win_probability_calibration_scores_the_issued_probability_of_prospective_games(tmp_path):
    rows = _settle(tmp_path, stale=False)
    ensemble = rows[("Prospective common games", "ensemble", "summary")]
    assert ensemble["probability"] == "issued" and ensemble["games"] == "1"
    assert float(ensemble["brier_score"]) == pytest.approx(0.16)
    assert float(ensemble["log_loss"]) == pytest.approx(-np.log(0.6))
    assert (float(ensemble["mean_probability"]), float(ensemble["home_win_rate"])) == (0.6, 1.0)
    assert float(rows[("Prospective common games", "Champion", "summary")]["brier_score"]) == pytest.approx(0.2025)
    assert rows[("Prospective common games", "Elo", "summary")]["model_version"] == "E0"
    # Below 100 games there is no ECE and no reliability bin.
    assert ensemble["ece"] == "" and not any(key[2] == "reliability" for key in rows)
    assert not any(key[0] == "Prospective stale games" for key in rows)


def test_stale_forecasts_are_calibrated_apart_from_the_common_games(tmp_path):
    rows = _settle(tmp_path, stale=True)
    assert not any(key[0] == "Prospective common games" for key in rows)
    stale = rows[("Prospective stale games", "ensemble", "summary")]
    assert stale["games"] == "1" and float(stale["brier_score"]) == pytest.approx(0.16)
    assert ("Prospective stale games", "Champion", "summary") in rows


def test_reliability_bins_start_at_one_hundred_games():
    generator = np.random.default_rng(4)
    probability = generator.uniform(0.05, 0.95, RELIABILITY_MINIMUM)
    outcome = generator.uniform(size=RELIABILITY_MINIMUM) < probability
    rows = _calibration_rows({"cohort": "c"}, list(probability), list(outcome))
    summary, bins = rows[0], rows[1:]
    assert summary["row_type"] == "summary" and summary["ece"] is not None
    assert len(bins) == 10 and sum(row["count"] for row in bins) == RELIABILITY_MINIMUM
    assert summary["brier_score"] == pytest.approx(np.mean((probability - outcome) ** 2))
    fewer = _calibration_rows({"cohort": "c"}, list(probability[:-1]), list(outcome[:-1]))
    assert len(fewer) == 1 and fewer[0]["ece"] is None
