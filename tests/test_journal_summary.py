"""The one-row-per-fixture journal summary follows the V40 Forecast Journal sheet."""

from nba_win_estimator.journal_views import journal_summary


def _row(fixture, issued, *, day="2026-12-03", role="champion", status="awaiting_result", score=None, forecast=None):
    home, away = score or (None, None)
    return {
        "fixture_id": fixture, "game_date": day, "forecast_role": role, "result_status": status,
        "generated_at_utc": issued, "forecast_id": forecast or f"{fixture}:{issued}",
        "actual_home_score": home, "actual_away_score": away,
    }


def test_settled_forecasts_come_first_then_unrevised_then_the_earliest():
    early, late = "2026-12-03T14:00:00+00:00", "2026-12-03T20:00:00+00:00"
    records = [
        _row("settled", early),
        _row("settled", late, score=(110, 100)),
        _row("revised", early, status="fixture_revised"),
        _row("revised", late),
        _row("open", late),
        _row("open", "2026-12-03T15:00:00+01:00"),  # The same instant as 14:00 UTC; the forecast ID decides.
        _row("open", early, forecast="open:0"),
        _row("open", early, role="component"),
        _row("", early),
    ]
    summary = {row["fixture_id"]: row for row in journal_summary(records)}
    assert set(summary) == {"settled", "revised", "open"}
    assert summary["settled"]["generated_at_utc"] == late
    assert summary["revised"]["generated_at_utc"] == late
    assert summary["open"]["forecast_id"] == "open:0"


def test_rows_are_ordered_by_date_newest_first_then_by_fixture():
    issued = "2026-12-01T14:00:00+00:00"
    records = [_row("b", issued, day="2026-12-02"), _row("c", issued, day="2026-12-01"),
               _row("a", issued, day="2026-12-02"), _row("d", issued, day="2026-12-03", role=None)]
    # A row without a role counts as a Champion row, as in the sheet.
    assert [row["fixture_id"] for row in journal_summary(records)] == ["d", "a", "b", "c"]
