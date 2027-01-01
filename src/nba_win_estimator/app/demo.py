"""A fictional data directory for the app's Demo mode and its tests.

Every team pairing, forecast, line, score and player name here is invented. The files use the exporters' own column
tuples, so the Demo shows the same layout as private data, and the journal is an empty one created by the normal
migration. Nothing is read from a private data directory.
"""

import json
import math
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from .. import (
    app_inputs,
    bets_store,
    closing_lines,
    drift_warnings,
    ensemble_gate,
    player_status,
    promised,
    q1_comparison,
    q1_live,
    q1_market,
    q1_operational,
    v40_daily_view,
    v40_live,
    v41_market,
)
from ..bias_pricing import METHOD, PREVIOUS_METHOD
from ..daily_forecast import FORECAST_COLUMNS as DAILY_FORECAST_COLUMNS
from ..elo_history import ELO_DAILY_COLUMNS, ELO_GAME_COLUMNS
from ..forecast_ledger import (
    FAIR_ODDS_NOTE,
    QUALITY_COLUMNS,
    LedgerSnapshot,
    fair_odds,
    fixture_key,
    migrate_ledger,
    write_csv,
)
from ..journal_views import (
    CONFLICT_COLUMNS,
    CONTROL_COLUMNS,
    JOURNAL_COLUMNS,
    MANUAL_ISSUE_COLUMNS,
    OPERATION_COLUMNS,
    RESULT_VIEW_COLUMNS,
    SCHEDULE_CHANGE_COLUMNS,
    SCHEDULE_CHANGES_FILE,
    SUMMARY_FILE,
)
from ..learning_monitor import CALIBRATION_COLUMNS as LEARNING_CALIBRATION_COLUMNS
from ..learning_monitor import COMPARISON_COLUMNS as LEARNING_COMPARISON_COLUMNS
from ..learning_monitor import LEARNING_COLUMNS
from ..members import BASE_MEMBERS, KNOWN_MEMBERS
from ..model_registry import (
    PROMOTION_GATE_COLUMNS,
    PROMOTION_GATE_FILE,
    Q1_REGISTRY_COLUMNS,
    REGISTRY_COLUMNS,
)
from ..total_shrink import setting as shrink_setting
from ..total_shrink import shrink_price
from . import (
    demo_bets,
    demo_market,
    demo_matchups,
    demo_players,
    demo_season,
    demo_season_view,
)
from .paths import AppPaths

SLATE_DAY = "2026-01-17"
AS_OF = "2026-01-17T18:00:00+00:00"
ENSEMBLE = "demo-ensemble-v4"
CANDIDATE = "demo-ridge-candidate"
GATE_CANDIDATE = "demo-ensemble-v5"
Q1_B0 = "demo-q1-b0"
Q1_RIDGE = "demo-q1-ridge"
# Fixture, NBA date, away, home, Champion home and away points, model offsets, final score (None while scheduled).
FIXTURES = (
    ("SYNTH-01", "2026-01-15", "NYK", "BOS", 114.2, 108.9, (1.5, -2.0, 0.5, 3.0), (112, 104)),
    ("SYNTH-02", "2026-01-15", "GSW", "LAL", 111.8, 112.6, (-1.0, 0.5, 2.0, -0.5), (109, 117)),
    ("SYNTH-03", SLATE_DAY, "DAL", "DEN", 116.4, 110.1, (0.5, -1.5, 1.0, 0.0), None),
    ("SYNTH-04", SLATE_DAY, "MIA", "CHI", 109.7, 110.3, (6.0, -5.5, 2.5, -1.0), None),
)
STALE_FIXTURE = "SYNTH-01"  # Shows the stale badge on a saved forecast and its unpriced line.
CLOSED_FIXTURE, CLOSING_LINE = "SYNTH-02", 227.5  # A closing line the journal holds; a corrected one is saved.
LINES = {"SYNTH-01": 220.5, "SYNTH-02": 226.5, "SYNTH-03": 224.5, "SYNTH-04": 216.5}
TEAMS = ("BOS", "CHI", "DAL", "DEN", "GSW", "LAL", "MIA", "NYK")
DEPLETED_FIXTURE = "SYNTH-03"  # Stored Q1 flags 2+ (home) and 0 (away): shows the lineup note. A saved 1 waits.
# Tonight's fictional Q1 picks: side and robust EV per market. The label follows from the EV.
Q1_PICKS = {
    "SYNTH-03": {"total": ("UNDER", 0.031), "home": ("OVER", -0.062), "away": ("OVER", 0.066)},
    "SYNTH-04": {"total": ("OVER", 0.058), "home": ("OVER", 0.024), "away": ("UNDER", -0.041)},
}
RECORDED = {"SYNTH-03": "09:40:00"}  # When a line was stored, Poland time; 17:30 for the others.
RESIDUALS = tuple(index / 2 - 30 for index in range(121))  # Fictional ensemble total residuals for the T2 price.


def _flags(fixture: str) -> tuple[str, str]:
    return ("2+", "0") if fixture == DEPLETED_FIXTURE else ("1", "0")


def _utc(poland: str) -> datetime:
    """A Poland time of the Demo's winter dates in UTC."""
    return (datetime.fromisoformat(poland) - timedelta(hours=1)).replace(tzinfo=UTC)


def _probability(margin: float) -> float:
    return round(min(0.97, max(0.03, 0.5 + margin / 28)), 4)


def _tip(day: str) -> tuple[str, str]:
    """Tipoff in UTC and in Poland time: 7:30 pm US Eastern on the NBA date."""
    following = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    return f"{following}T00:30:00+00:00", f"{following}T01:30:00"


def _models(home: float, away: float, offsets: tuple[float, ...]) -> dict[str, dict]:
    models = {"Champion": (home, away)}
    for index, offset in enumerate(offsets, start=1):
        models[f"M{index}"] = (home + offset / 2, away - offset / 2 + index * 0.4)
    members = [models[f"M{index}"] for index in range(1, 5)]
    models["ensemble"] = (sum(pair[0] for pair in members) / 4, sum(pair[1] for pair in members) / 4)
    return {name: {"home": round(h, 2), "away": round(a, 2), "margin": round(h - a, 2), "total": round(h + a, 2),
                   "home_win": _probability(h - a)} for name, (h, a) in models.items()}


def _market(fixture: str, total: float, score: tuple[int, int] | None) -> dict:
    line = LINES[fixture]
    edge = round(total - line, 2)
    p_over = round(min(0.8, max(0.2, 0.5 + edge / 30)), 4)
    side = "OVER" if p_over >= 0.5 else "UNDER"
    p_side = p_over if side == "OVER" else 1 - p_over
    ev = round(p_side * 1.85 - 1, 4)
    tier = "A" if ev >= 0.08 else "B" if ev >= 0.04 else "PASS"
    result = None if score is None else ("WIN" if (sum(score) > line) == (side == "OVER") else "LOSS")
    stale = fixture == STALE_FIXTURE
    return {
        "line": line, "odds": 1.85, "edge": edge, "p_over": p_over, "p_under": round(1 - p_over, 4), "p_push": 0.0,
        "side": None if stale else side, "ev": None if stale else ev, "ev_robust": None if stale else round(ev - 0.02, 4),
        "tier": None if stale else tier, "result": None if stale else result,
        "status": "Stale team box scores" if stale else "Priced", "fair_line": round(total, 1),
    }


def _ensemble_rows() -> tuple[list[dict], list[dict], list[dict]]:
    daily, slate, ladder = [], [{"row_type": "status", "game_date": SLATE_DAY, "state": "ready",
                                 "message": "2 ensemble shadow forecasts. 0 fallback games.",
                                 "advanced_through_nba_date": "2026-01-16"}], []
    for fixture, day, away, home, home_points, away_points, offsets, score in FIXTURES:
        tip_utc, tip_pl = _tip(day)
        models = _models(home_points, away_points, offsets)
        current = day == SLATE_DAY
        row = {"row_type": "game", "game_date": day, "tipoff_pl": tip_pl, "away_team_id": away, "home_team_id": home,
               "state": "Issued" if current else "Issued history", "fixture_id": fixture,
               "box_scores_through": (date.fromisoformat(day) - timedelta(days=1)).isoformat(),
               "issued_pl": f"{day}T19:00:00", "schedule_read_pl": f"{day}T18:55:00", "fusion": "equal",
               "margin_weights": "M1 25.0%, M2 25.0%, M3 25.0%, M4 25.0%",
               "total_weights": "M1 25.0%, M2 25.0%, M3 25.0%, M4 25.0%",
               "message": "Demo forecast" if current else "Saved pregame forecasts"}
        for name, values in models.items():
            version = "v3" if name == "Champion" else ENSEMBLE if name == "ensemble" else f"{ENSEMBLE}-{name.lower()}"
            row.update({f"{name.lower()}_{metric}": value for metric, value in values.items()})
            row[f"{name.lower()}_version"] = version
            if current:
                slate.append({
                    "row_type": "forecast", "game_date": day, "fixture_id": fixture, "matchup": f"{away} @ {home}",
                    "home_team_id": home, "away_team_id": away, "tipoff_utc": tip_utc, "variant": name,
                    "state": "Production" if name == "Champion" else "Shadow", "model_version": version,
                    "generated_at_utc": f"{day}T18:00:00+00:00", "p_selected_home": values["home_win"],
                    "p_selected_away": round(1 - values["home_win"], 4), "projected_home_points": values["home"],
                    "projected_away_points": values["away"], "projected_margin": values["margin"],
                    "projected_total": values["total"], "forecast_id": f"{fixture}:{version}",
                    **({f"{target}_{level}_{bound}": round(values[key] + sign * width, 1)
                        for target, key in (("home_points", "home"), ("away_points", "away"),
                                            ("margin", "margin"), ("total", "total"))
                        for level, width in (("80", 12.0), ("95", 18.5))
                        for bound, sign in (("low", -1), ("high", 1))} if name == "ensemble" else {}),
                })
        for model in ("ensemble", "champion"):
            probability = row[f"{model}_home_win"]
            row[f"{model}_fair_odds_home"] = round(fair_odds(probability), 3)
            row[f"{model}_fair_odds_away"] = round(fair_odds(1 - probability), 3)
        row["fair_odds_note"] = FAIR_ODDS_NOTE
        row.update(v40_daily_view.model_ranges(row))
        row["forecast_data_status"] = "Stale" if fixture == STALE_FIXTURE else "Fresh"
        market = _market(fixture, models["ensemble"]["total"], score)
        row.update({f"market_{name}": value for name, value in market.items() if name != "odds"})
        row.update(market_odds=market["odds"], market_recorded_pl=f"{day}T{RECORDED.get(fixture, '17:30:00')}", market_revision=1,
                   market_method="Robust bias v1", market_tier_reason="Demo reason")
        daily.append(row)
        if current:
            for offset in v41_market.LADDER_OFFSETS:
                line = LINES[fixture] + offset
                p_over = round(min(0.95, max(0.05, market["p_over"] - offset / 25)), 4)
                ladder.append({"fixture_id": fixture, "game_date": day, "away_team_id": away, "home_team_id": home,
                               "offset": offset, "line": line, "p_over": p_over, "p_under": round(1 - p_over, 4),
                               "p_push": 0.0, "min_odds_over": round(1 / p_over, 3),
                               "min_odds_under": round(1 / (1 - p_over), 3), "fair_line": market["fair_line"],
                               "market_line": LINES[fixture], "ensemble_model_version": ENSEMBLE})
    status = {"row_type": "status", "game_date": SLATE_DAY, "state": "ready",
              "message": "2 ensemble shadow forecasts. 0 fallback games.", "box_scores_through": "2026-01-16"}
    return [status, *daily], slate, ladder


def _journal_rows(daily: list[dict]) -> list[dict]:
    rows = []
    for (fixture, day, away, home, *_rest, score), game in zip(FIXTURES, daily[1:], strict=True):
        tip_utc, _ = _tip(day)
        probability = game["champion_home_win"]
        row = {"game_date": day, "home_team_id": home, "away_team_id": away, "p_selected_home": probability,
               "p_selected_away": round(1 - probability, 4), "projected_home_points": game["champion_home"],
               "projected_away_points": game["champion_away"], "projected_margin": game["champion_margin"],
               "projected_total": game["champion_total"], "model_version": "v3", "forecast_role": "champion",
               "generated_at_utc": f"{day}T18:00:00+00:00", "tipoff_utc": tip_utc, "fixture_id": fixture,
               "forecast_id": f"{fixture}:v3", "fair_odds_home": round(fair_odds(probability), 3),
               "fair_odds_away": round(fair_odds(1 - probability), 3), "fair_odds_note": FAIR_ODDS_NOTE,
               "result_status": "scheduled" if score is None else "final", "selected_for_metrics": int(bool(score))}
        if score:
            home_score, away_score = score
            row.update(actual_home_score=home_score, actual_away_score=away_score, actual_total=home_score + away_score,
                       actual_margin=home_score - away_score, result_source="balldontlie",
                       correct_prediction=int((probability >= 0.5) == (home_score > away_score)),
                       margin_absolute_error=round(abs(game["champion_margin"] - (home_score - away_score)), 2),
                       total_absolute_error=round(abs(game["champion_total"] - (home_score + away_score)), 2))
        rows.append(row)
    return rows


def _q1_rows() -> dict[str, list]:
    forecasts = [{"row_type": "status", "game_date": SLATE_DAY, "message": "Demo Q1 slate"}]
    scenarios, ladder, core, listed, statuses, fixtures, revisions = [], [], [], [], [], [], []
    for fixture, day, away, home, home_points, away_points, *_rest in FIXTURES:
        if day != SLATE_DAY:
            continue
        tip_utc, tip_pl = _tip(day)
        base_home, base_away = round(home_points * 0.245, 2), round(away_points * 0.245, 2)
        lines = {"total": round(base_home + base_away) + 0.5, "home": round(base_home) + 0.5,
                 "away": round(base_away) - 0.5}
        game = {"row_type": "game", "game_date": day, "fixture_id": fixture, "matchup": f"{away} @ {home}",
                "away_team_id": away, "home_team_id": home, "tipoff_utc": tip_utc, "tipoff_pl": tip_pl,
                "source": "ensemble", "base_model_version": ENSEMBLE, "q1_model_version": Q1_B0,
                "b0_home": base_home, "b0_away": base_away, "b0_total": round(base_home + base_away, 2),
                "offsets_home": round(base_home - 0.3, 2), "offsets_away": base_away,
                "offsets_total": round(base_home + base_away - 0.3, 2), "home_missing": _flags(fixture)[0],
                "away_missing": _flags(fixture)[1],
                "flag_status": q1_market.CONFIRMED, "input_revision": 1, "priced_variant": "b0_offsets",
                "signal_status": "Priced", "active_q1_model": "B0", "challenger_model_version": Q1_RIDGE}
        forecast = {"total": game["offsets_total"], "home": game["offsets_home"], "away": base_away}
        markets = {market: demo_season.price(line, *Q1_PICKS[fixture][market], forecast=forecast[market])
                   for market, line in lines.items()}
        identity = {"fixture_id": fixture, "game_date": day, "away_team_id": away, "home_team_id": home}
        recorded = _utc(f"{day}T17:45:00")
        typed = {side: demo_players.typed(fixture, side, team) for side, team in (("home", home), ("away", away))}
        named = {side: found for side, rows in typed.items() if (found := player_status.case_players(rows))}
        revision = demo_season.q1_lines(identity, datetime.fromisoformat(tip_utc), recorded, markets,
                                        flags=_flags(fixture), base=ENSEMBLE, model=Q1_B0, players=named)
        for market, priced in revision.signal["markets"].items():
            game.update({f"{market}_{name}": priced[name]
                         for name in ("line", "side", "tier", "p_over", "ev", "ev_robust", "tier_reason")})
        game.update(uncertain_players=player_status.uncertain_names(named) or None,
                    returning_players=player_status.return_text(named) or None)
        forecasts.append(game)
        statuses += demo_players.stored({**identity, "tipoff_utc": tip_utc}, recorded)
        for model, shift in (("B0+offsets", 0.0), ("Challenger", 0.4)):
            for home_missing in ("0", "1", "2+"):
                for away_missing in ("0", "1", "2+"):
                    h = base_home + shift - 0.6 * ("012+".index(home_missing[0]))
                    a = base_away - 0.6 * ("012+".index(away_missing[0]))
                    scenarios.append({"fixture_id": fixture, "game_date": day, "matchup": game["matchup"],
                                      "model": model, "home_missing": home_missing, "away_missing": away_missing,
                                      "home_q1": round(h, 2), "away_q1": round(a, 2), "total_q1": round(h + a, 2),
                                      "entered": int((home_missing, away_missing) == _flags(fixture))})
        for offset in (-2, -1, 0, 1, 2):
            p_over = round(0.47 - offset * 0.09, 4)
            ladder.append({"fixture_id": fixture, "game_date": day, "matchup": game["matchup"], "market": "Q1 total",
                           "offset": offset, "line": lines["total"] + offset, "p_over": p_over,
                           "p_under": round(1 - p_over, 4), "p_push": 0.0, "min_odds_over": round(1 / p_over, 3),
                           "min_odds_under": round(1 / (1 - p_over), 3), "entered_line": lines["total"],
                           "priced_variant": "b0_offsets"})
        for side, team in (("home", home), ("away", away)):
            rows = [{"fixture_id": fixture, "game_date": day, "side": side, "team_id": team, **player,
                     "boxes_through": "2026-01-16"} for player in demo_players.players(team)]
            listed += rows
            core += [{name: row[name] for name in q1_live.CORE_COLUMNS if name in row}
                     for row in rows if row["player_group"] == player_status.CORE]
        fixtures.append({"fixture_id": fixture, "game_date": day, "away_team_id": away, "home_team_id": home,
                         "tipoff_utc": tip_utc, "tipoff_pl": tip_pl, "fixture_state": "scheduled",
                         "stored_home_missing": _flags(fixture)[0], "stored_away_missing": _flags(fixture)[1],
                         "stored_total_line": lines["total"],
                         "revision": 1, "status": "Stored r1",
                         "home_core_players": f"Demo player {home}-1, Demo player {home}-2"})
        revisions.append(revision)
    return {"forecasts": forecasts, "scenarios": scenarios, "ladder": ladder, "core": core, "listed": listed,
            "statuses": statuses, "fixtures": fixtures, "revisions": revisions}


def _total_lines(games: list[dict], journal: list[dict]) -> list[v41_market.Settled]:
    """The stored total lines of the four games on the Today page, as the pipeline settles them."""
    lines = []
    for game, played in zip(games, journal, strict=True):
        stale = game["fixture_id"] == STALE_FIXTURE
        side, robust = game["market_side"], game["market_ev_robust"]
        shadow = None if stale else {"method": PREVIOUS_METHOD, "side": side, "ev": game["market_ev"],
                                     "tier": demo_season.tier(game["market_ev"])}
        signal = {name: game[f"market_{name}"] for name in ("line", "p_over", "p_under", "p_push", "side", "ev", "tier",
                                                            "tier_reason", "status", "fair_line")}
        signal.update(odds=game["market_odds"], ev_robust=robust, ensemble_total=game["ensemble_total"],
                      edge_pts=game["market_edge"], method=None if stale else METHOD, shadow=shadow)
        lines.append(demo_season.total_line(
            {key: game[key] for key in ("fixture_id", "game_date", "away_team_id", "home_team_id")},
            datetime.fromisoformat(_tip(game["game_date"])[0]), _utc(game["market_recorded_pl"]), signal,
            final=played.get("actual_total"), stale=stale, version=ENSEMBLE))
    return lines


def _clv_rows(games: list[dict]) -> tuple[list[dict], list[dict], list[dict]]:
    """The closing listing, CLV lines and CLV evaluation: the demo games plus fictional earlier lines, computed with
    the evaluation code itself."""
    cases, listing = [], []
    for game in games:
        if game["fixture_id"] == STALE_FIXTURE:
            continue  # A stale line has no side, so it gets no CLV.
        tip_utc, _ = _tip(game["game_date"])
        fixture = {key: game[key] for key in ("fixture_id", "game_date", "away_team_id", "home_team_id")}
        fixture["tipoff_utc"] = tip_utc
        tipoff = datetime.fromisoformat(tip_utc)
        closed = game["fixture_id"] == CLOSED_FIXTURE
        closing = ({"line": CLOSING_LINE, "revision": 1,
                    "recorded_at_utc": (tipoff + timedelta(minutes=20)).isoformat()},) if closed else ()
        cases.append(closing_lines.Case(fixture, "total", tipoff, game["market_line"],
                                        (tipoff - timedelta(hours=7)).isoformat(), False,
                                        {closing_lines.AS_RECORDED: (game["market_side"], game["market_tier"])},
                                        closing))
        until = tipoff + closing_lines.WINDOW
        listing.append({**fixture, "tipoff_pl": game["tipoff_pl"], "fixture_state": "final" if closed else "scheduled",
                        "total_line": game["market_line"], "total_side": game["market_side"],
                        "closing_total": CLOSING_LINE if closed else None, "open_until_utc": until.isoformat(),
                        "open_until_pl": (until + timedelta(hours=1)).isoformat()[:19],
                        "status": f"Closing lines stored: Total {CLOSING_LINE:g} (r1)" if closed else
                        "No closing line stored"})
    # Fictional earlier lines on 40 NBA dates, so the evaluation shows an interval over NBA dates.
    for index in range(40):
        day = date(2025, 11, 20) + timedelta(days=index)
        tipoff = datetime(day.year, day.month, day.day, tzinfo=UTC) + timedelta(days=1, minutes=30)
        side, tier = ("UNDER" if index % 3 == 0 else "OVER"), ("A", "B", "PASS", "B")[index % 4]
        line = 218.5 + index % 7
        move = ((index * 7) % 11 - 4) / 2
        fixture = {"fixture_id": f"SYNTH-H{index + 1:02d}", "game_date": day.isoformat(),
                   "away_team_id": TEAMS[index % 8], "home_team_id": TEAMS[(index + 3) % 8],
                   "tipoff_utc": tipoff.isoformat()}
        closing = {"line": line + (move if side == "OVER" else -move), "revision": 1,
                   "recorded_at_utc": (tipoff + timedelta(minutes=15)).isoformat()}
        cases.append(closing_lines.Case(fixture, "total", tipoff, line, (tipoff - timedelta(hours=6)).isoformat(),
                                        index % 10 == 9, {closing_lines.AS_RECORDED: (side, tier)}, (closing,)))
    as_of = datetime.fromisoformat(AS_OF)
    return listing, closing_lines.line_rows(cases), closing_lines.evaluation_rows(cases, as_of=as_of)


def _t2_rows(games: list[dict], journal: list[dict], earlier: list[v41_market.Settled]) -> tuple[list[dict], list[dict], list[dict]]:
    """T2 prices of the demo lines, computed with the production function on fictional residuals."""
    w = shrink_setting().w
    rows, ladder, scored = [], [], []
    for game, played in zip(games, journal, strict=True):
        identity = {key: game[key] for key in ("fixture_id", "game_date", "away_team_id", "home_team_id", "tipoff_pl")}
        line, total, final = game["market_line"], game["ensemble_total"], played.get("actual_total")
        outcome = None if final is None else "PUSH" if final == line else "OVER" if final > line else "UNDER"
        base = {**identity, "revision": 1, "line_id": f"{game['fixture_id']}:r1", "line": line, "shown": "Yes",
                "ensemble_model_version": ENSEMBLE, "forecast_issued_pl": game["issued_pl"], "ensemble_total": total,
                "final_total": final, "outcome": outcome}
        if game["fixture_id"] == STALE_FIXTURE:
            rows.append({**base, "t2_status": game["market_status"]})
            continue
        price = shrink_price(RESIDUALS, total, line, w)
        rows.append({**base, "t2_status": "Priced", **price, "method": "T2 shrink to line", "refit_note": ""})
        if final is not None and outcome != "PUSH":
            scored.append((game["market_p_over"], price["p_over"] / (price["p_over"] + price["p_under"]),
                           outcome == "OVER"))
        if game["game_date"] == SLATE_DAY:
            for offset in v41_market.LADDER_OFFSETS:
                step = shrink_price(RESIDUALS, total, line + offset, w, main_line=line)
                ladder.append({**{key: identity[key] for key in ("fixture_id", "game_date", "away_team_id",
                                                                 "home_team_id")},
                               "offset": offset, "line": line + offset, **step, "main_line": line, "revision": 1,
                               "ensemble_model_version": ENSEMBLE, "forecast_issued_pl": game["issued_pl"],
                               "refit_note": ""})
    for item in earlier:
        if item.used and item.result != "PUSH":
            price = shrink_price(RESIDUALS, item.signal["ensemble_total"], item.line["line"], w)
            scored.append((item.signal["p_over"], price["p_over"] / (price["p_over"] + price["p_under"]),
                           item.final_total > item.line["line"]))
    evaluation = {"data_status": "Fresh", "window": "all", "probability_games": len(scored), "brier_baseline": 0.25,
                  "log_loss_baseline": math.log(2), "sample_note": "Fictional demo lines", "as_of_utc": AS_OF}
    if scored:
        for name, index in (("t0", 0), ("t2", 1)):
            evaluation[f"{name}_brier_over"] = sum((row[index] - row[2]) ** 2 for row in scored) / len(scored)
            evaluation[f"{name}_log_loss_over"] = -sum(math.log(row[index] if row[2] else 1 - row[index])
                                                       for row in scored) / len(scored)
    return rows, ladder, [evaluation]


def _elo() -> list[dict]:
    rows, ratings, start = [], {team: 1500.0 + 12 * index for index, team in enumerate(TEAMS)}, date(2025, 10, 21)
    for offset in range((date.fromisoformat(SLATE_DAY) - start).days):
        day = (start + timedelta(days=offset)).isoformat()
        for index, team in enumerate(TEAMS):
            change = round(((offset * 7 + index * 3) % 11 - 5) * 0.8, 1) if offset % 2 == index % 2 else 0.0
            before = ratings[team]
            ratings[team] = round(before + change, 1)
            rows.append({"game_date": day, "team_id": team, "season_end_year": 2026, "elo_before": before,
                         "elo_after": ratings[team], "elo_change": change, "games_on_date": int(change != 0.0),
                         "games_played_after": offset // 2, "as_of_utc": AS_OF})
    return rows


def write_demo(data_dir: Path) -> AppPaths:
    """Write the fictional Demo data set into ``data_dir`` and return its paths."""
    paths = AppPaths(data_dir, demo=True)
    out = paths.exports
    out.mkdir(parents=True, exist_ok=True)
    paths.holdout.mkdir(parents=True, exist_ok=True)
    daily, slate, ladder = _ensemble_rows()
    games = daily[1:]
    journal = _journal_rows(daily)
    q1 = _q1_rows()
    as_of = datetime.fromisoformat(AS_OF)
    statuses: list[dict] = []
    appearances: list[dict] = []

    def named(season_games: list[dict]) -> dict[str, dict]:
        cases, typed, played = demo_players.season(season_games)
        statuses.extend(typed)
        appearances.extend(played)
        return cases

    season_totals, season_q1 = demo_season.season(TEAMS, version=ENSEMBLE, model=Q1_B0, players=named)
    record = LedgerSnapshot([], [], [], [], player_statuses=[*statuses, *q1["statuses"]],
                            player_appearances=appearances)
    totals = [*season_totals, *_total_lines(games, journal)]
    revisions = [*season_q1, *q1["revisions"]]
    current = [game for game in games if game["game_date"] == SLATE_DAY]

    write_csv(out / v40_daily_view.DAILY_ENSEMBLE_FILE, v40_daily_view.DAILY_ENSEMBLE_COLUMNS, daily)
    write_csv(out / v40_live.SLATE_FILE, v40_live.SLATE_COLUMNS, slate)
    write_csv(out / "daily_forecasts.csv", DAILY_FORECAST_COLUMNS, [
        {"game_date": game["game_date"], "home_team_id": game["home_team_id"],
         "away_team_id": game["away_team_id"], "p_selected_home": game["champion_home_win"],
         "projected_margin": game["champion_margin"], "projected_total": game["champion_total"],
         "model_version": "v3"} for game in current])
    write_csv(out / "forecast_journal.csv", JOURNAL_COLUMNS, journal)
    write_csv(out / SUMMARY_FILE, JOURNAL_COLUMNS, sorted(journal, key=lambda row: row["game_date"], reverse=True))
    write_csv(out / "results_queue.csv", RESULT_VIEW_COLUMNS, [
        {"fixture_id": row["fixture_id"], "game_date": row["game_date"], "home_team_id": row["home_team_id"],
         "away_team_id": row["away_team_id"], "tipoff_utc": row["tipoff_utc"], "fixture_key": fixture_key(row),
         "fixture_state": "final" if row.get("actual_home_score") else "scheduled",
         "result_status": row["result_status"], "can_report": False, "actual_home_score": row.get("actual_home_score"),
         "actual_away_score": row.get("actual_away_score"), "result_source": row.get("result_source")}
        for row in journal])
    write_csv(out / SCHEDULE_CHANGES_FILE, SCHEDULE_CHANGE_COLUMNS, [])
    write_csv(out / "result_conflicts.csv", CONFLICT_COLUMNS, [])
    write_csv(out / "manual_result_issues.csv", MANUAL_ISSUE_COLUMNS, [])
    control = {
        "Last Operation": "Daily Update", "Operation Status": "Success",
        "Message": "2 upcoming, 2 settled, 0 conflicts, 0 input issues. Demo data.", "Active Model": "v3",
        "Last Verified API Update UTC": AS_OF, "Data Completeness": f"Verified through {SLATE_DAY}",
        "Team Box Scores Through NBA Date": "2026-01-16", "Team Box Score Freshness": "Fresh", "Result Conflicts": "0",
        "Active Ensemble": ENSEMBLE, "Ensemble Candidate": "None", "Market Lines Recorded": str(len(totals)),
        "Stale Market Lines": str(sum(item.stale for item in totals)),
    }
    write_csv(out / "control_status.csv", CONTROL_COLUMNS, [{"item": k, "value": v} for k, v in control.items()])
    q1_control = {"Last Q1 Operation": "Import Q1 Inputs", "Operation Status": "Success",
                  "Message": "2 Q1 input revisions recorded, 0 input issues. Demo data.", "Active Q1 Model": "B0",
                  "Q1 Gate Status": "Insufficient games"}
    write_csv(out / "q1_control_status.csv", CONTROL_COLUMNS, [{"item": k, "value": v} for k, v in q1_control.items()])
    operations = [
        {"completed_at_utc": "2026-01-17T18:05:00+00:00", "operation": "Import Q1 Inputs", "status": "Success",
         "message": q1_control["Message"], "api_attempts": 0, "cache_hits": 0, "rate_limited": 0, "elapsed_seconds": 2.1},
        {"completed_at_utc": AS_OF, "operation": "Daily Update", "status": "Success", "message": control["Message"],
         "api_attempts": 1, "cache_hits": 1, "rate_limited": 0, "elapsed_seconds": 14.2},
    ]
    write_csv(out / "operation_log.csv", OPERATION_COLUMNS, operations)
    (out / "operations_log.json").write_text(json.dumps({"operations": operations}, indent=1), encoding="utf-8")
    (out / "learning_status.json").write_text(json.dumps({
        "as_of_utc": AS_OF, "champion_version": "v3", "new_settlements": 2, "review_after": 100, "train_after": 400,
        "review_due": False, "training_due": False, "training_cutoff": "2025-10-20"}, indent=1), encoding="utf-8")
    write_csv(out / "model_registry.csv", REGISTRY_COLUMNS, [
        {"model_version": "v3", "status": "Benchmark", "is_active": 1, "training_start": "2018-10-16",
         "training_end": "2022-04-10", "observations": 4505, "elo_variant": "E0", "reason": "Frozen v3 benchmark"},
        {"model_version": CANDIDATE, "status": "Candidate", "is_active": 0, "trained_at_utc": "2026-01-10T12:00:00+00:00",
         "training_start": "2023-10-24", "training_end": "2026-01-09", "observations": 2900, "elo_variant": "E0",
         "validation_log_loss": 0.6421, "validation_brier": 0.2251, "reason": "Demo candidate"},
        {"model_version": ENSEMBLE, "status": "Active ensemble", "is_active": 0, "reason": "Demo Active ensemble",
         "features": ", ".join(BASE_MEMBERS)},
        {"model_version": GATE_CANDIDATE, "status": "Candidate", "is_active": 0,
         "trained_at_utc": "2025-12-28T09:00:00+00:00", "reason": "Demo ensemble Candidate",
         "features": ", ".join(KNOWN_MEMBERS)},
    ])
    write_csv(out / ensemble_gate.GATE_FILE, ensemble_gate.GATE_COLUMNS, [{
        "active_model_version": ENSEMBLE, "candidate_model_version": GATE_CANDIDATE, "state": "Counting",
        "verdict": ensemble_gate.TOO_EARLY, "common_games": 118, "needed_games": ensemble_gate.SAMPLE_GAMES,
        "nba_dates": 17, "needed_dates": ensemble_gate.MINIMUM_DATES, "dropped_games": 1, "stale_games": 2,
        "pending_games": 6, "first_game_date": "2025-12-29", "last_game_date": "2026-01-16",
        "gate_start_utc": "2025-12-28T09:00:00Z", "log_loss_limit": ensemble_gate.LOG_LOSS_LIMIT,
        "total_mae_limit": ensemble_gate.TOTAL_MAE_LIMIT, "q1_ready": 0, "as_of_utc": AS_OF}])
    write_csv(out / PROMOTION_GATE_FILE, PROMOTION_GATE_COLUMNS, [{
        "model_version": CANDIDATE, "champion_version": "v3", "evaluated_at_utc": AS_OF, "paired_games": 2,
        "minimum_games": 100, "observed_classes": 2, "passed": 0,
        "reasons": "At least 100 common prospective settlements are required", "champion_log_loss": 0.61,
        "candidate_log_loss": 0.6, "elo_log_loss": 0.63}])
    write_csv(out / v40_live.COMPARISON_FILE, v40_live.COMPARISON_COLUMNS, [
        {"cohort": "Demo prospective", "variant": variant, "model_version": version, "phase": "all", "games": 2,
         "coverage": 1.0, "stale_games": 1, "mae_home_points": 4.1 + index * 0.2, "mae_away_points": 5.0,
         "mae_margin": 6.2, "mae_total": 7.4 - index * 0.3, "log_loss": 0.6, "brier_score": 0.21}
        for index, (variant, version) in enumerate((("Champion", "v3"), ("ensemble", ENSEMBLE)))] + [
        {"cohort": "retrospective_2025_26", "variant": variant, "model_version": version, "phase": "all",
         "games": 1230, "coverage": 1.0, "stale_games": 0, "mae_home_points": 9.1 + index * 0.1,
         "mae_away_points": 9.0, "mae_margin": 11.8, "mae_total": 15.2 - index * 0.2, "log_loss": 0.62,
         "brier_score": 0.215}
        for index, (variant, version) in enumerate((("Champion", "v3"), ("ensemble", GATE_CANDIDATE)))])
    bins = [{"cohort": "Prospective common games", "phase": "all", "variant": "ensemble", "model_version": ENSEMBLE,
             "probability": "issued", "row_type": "reliability", "bin_low": low / 10, "bin_high": (low + 1) / 10,
             "count": 14, "mean_prediction": (low + 0.5) / 10,
             "observed_rate": min(1.0, max(0.0, (low + 0.5) / 10 + (0.04 if low < 5 else -0.06)))} for low in range(10)]
    write_csv(out / v40_live.WIN_CALIBRATION_FILE, v40_live.WIN_CALIBRATION_COLUMNS, [
        {"cohort": "Prospective common games", "phase": "all", "variant": "ensemble", "model_version": ENSEMBLE,
         "probability": "issued", "row_type": "summary", "games": 140, "brier_score": 0.2213, "log_loss": 0.6312,
         "ece": 0.041, "mean_probability": 0.56, "home_win_rate": 0.54}, *bins])
    write_csv(out / v40_live.TOTAL_CALIBRATION_VIEW, v40_live.TOTAL_CALIBRATION_COLUMNS, [
        {"cohort": "Demo prospective", "model_version": ENSEMBLE, "games": 2, "bin": index + 1, "share": 0.1,
         "expected_share": 0.1, "coverage_80": 0.5, "coverage_95": 1.0} for index in range(10)])
    write_csv(out / "learning_monitor.csv", LEARNING_COLUMNS, [
        {"model_version": "v3", "window": "all", "settled": 2, "log_loss": 0.61, "brier": 0.21, "accuracy": 0.5,
         "margin_mae": 6.2, "total_mae": 7.4, "as_of_utc": AS_OF}])
    write_csv(out / "learning_calibration.csv", LEARNING_CALIBRATION_COLUMNS, [])
    write_csv(out / "learning_comparison.csv", LEARNING_COMPARISON_COLUMNS, [])
    write_csv(out / "live_quality.csv", QUALITY_COLUMNS, [
        {"cohort": "Live since first update", "season_end_year": 2026, "model_version": "v3", "games": 2,
         "covered_games": 2, "log_loss": 0.61, "brier": 0.21, "accuracy": 0.5, "margin_mae": 6.2, "total_mae": 7.4,
         "as_of_utc": AS_OF}])
    write_csv(out / "elo_daily.csv", ELO_DAILY_COLUMNS, _elo())
    write_csv(out / "elo_games.csv", ELO_GAME_COLUMNS, [])

    total_rows, q1_rows = v41_market.journal_rows(totals), q1_market.journal_rows(revisions)
    write_csv(out / v41_market.JOURNAL_FILE, v41_market.JOURNAL_COLUMNS, total_rows)
    write_csv(out / v41_market.FIXTURES_FILE, v41_market.FIXTURE_COLUMNS, [
        {"fixture_id": game["fixture_id"], "game_date": game["game_date"], "away_team_id": game["away_team_id"],
         "home_team_id": game["home_team_id"], "tipoff_utc": _tip(game["game_date"])[0],
         "tipoff_pl": game["tipoff_pl"], "fixture_state": "scheduled",
         "stored_line": game["market_line"], "revision": 1, "tier": game["market_tier"],
         "status": f"Stored r1: {game['market_tier']}"} for game in current])
    write_csv(out / v41_market.ISSUES_FILE, v41_market.ISSUE_COLUMNS, [])
    write_csv(out / v41_market.LADDER_FILE, v41_market.LADDER_COLUMNS, ladder)
    t2, t2_ladder, t2_evaluation = _t2_rows(games, journal, season_totals)
    write_csv(out / v41_market.T2_FILE, v41_market.T2_COLUMNS, t2)
    write_csv(out / v41_market.LADDER_T2_FILE, v41_market.LADDER_T2_COLUMNS, t2_ladder)
    write_csv(out / v41_market.T2_EVALUATION_FILE, v41_market.T2_EVALUATION_COLUMNS, t2_evaluation)
    write_csv(out / drift_warnings.DRIFT_FILE, drift_warnings.DRIFT_COLUMNS, [
        {"check": drift_warnings.LOG_LOSS, "state": drift_warnings.NOT_ENOUGH, "games": 2, "needed": 100,
         "limit": 0.7213, "model_version": ENSEMBLE, "reference": "0.6260 (fictional demo reference)",
         "explanation": drift_warnings.EXPLAIN[drift_warnings.LOG_LOSS].format(window=100), "as_of_utc": AS_OF},
        {"check": drift_warnings.TOTAL_BIAS, "state": drift_warnings.NOT_ENOUGH, "games": 2, "needed": 30,
         "first_game": "2026-01-15", "last_game": "2026-01-15", "reference": "0 points",
         "explanation": drift_warnings.EXPLAIN[drift_warnings.TOTAL_BIAS], "as_of_utc": AS_OF}])
    write_csv(out / v41_market.EVALUATION_FILE, v41_market.EVALUATION_COLUMNS,
              v41_market.evaluation_rows(totals, as_of=as_of))
    write_csv(out / v41_market.CALIBRATION_FILE, v41_market.CALIBRATION_COLUMNS,
              v41_market.calibration_rows(totals, as_of=as_of))

    write_csv(out / q1_market.FORECAST_FILE, q1_market.FORECAST_COLUMNS, q1["forecasts"])
    write_csv(out / q1_market.FIXTURES_FILE, q1_market.FIXTURE_COLUMNS, q1["fixtures"])
    write_csv(out / q1_market.ISSUES_FILE, q1_market.ISSUE_COLUMNS, [])
    write_csv(out / q1_market.JOURNAL_FILE, q1_market.JOURNAL_COLUMNS, q1_rows)
    write_csv(out / q1_market.SCENARIO_FILE, q1_market.SCENARIO_COLUMNS, q1["scenarios"])
    write_csv(out / q1_market.LADDER_FILE, q1_market.LADDER_COLUMNS, q1["ladder"])
    write_csv(out / q1_live.CORE_FILE, q1_live.CORE_COLUMNS, q1["core"])
    write_csv(out / q1_live.LIST_FILE, q1_live.LIST_COLUMNS, q1["listed"])
    write_csv(out / q1_market.CASE_FILE, q1_market.CASE_COLUMNS, q1_market.case_rows(record, revisions))
    write_csv(out / player_status.RECORD_FILE, player_status.RECORD_COLUMNS, player_status.record_rows(record))
    write_csv(out / player_status.EVALUATION_FILE, player_status.EVALUATION_COLUMNS,
              player_status.evaluation_rows(record, as_of=as_of))
    listing, clv_lines, clv_evaluation = _clv_rows(games)
    write_csv(out / closing_lines.FIXTURES_FILE, closing_lines.FIXTURE_COLUMNS, listing)
    write_csv(out / closing_lines.LINES_FILE, closing_lines.LINE_COLUMNS, clv_lines)
    write_csv(out / closing_lines.EVALUATION_FILE, closing_lines.EVALUATION_COLUMNS, clv_evaluation)
    write_csv(out / promised.PROMISED_FILE, promised.PROMISED_COLUMNS, promised.promised_rows(totals, revisions, as_of=as_of))
    write_csv(out / q1_market.POINT_FILE, q1_market.POINT_COLUMNS, [
        {"data_status": "Fresh", "window": "all", "flag_group": "All", "target": target, "games": len(season_q1), "b0_mae": 3.1,
         "offsets_mae": 3.0, "sample_note": "Fictional demo games", "as_of_utc": AS_OF}
        for target in ("total", "home", "away")])
    write_csv(out / q1_market.MARKET_FILE, q1_market.MARKET_COLUMNS,
              q1_market.market_evaluation_rows(revisions, as_of=as_of))
    write_csv(out / q1_market.RESULTS_FILE, q1_market.RESULT_COLUMNS, [])
    write_csv(out / q1_comparison.COMPARISON_FILE, q1_comparison.COMPARISON_COLUMNS, [])
    write_csv(out / q1_comparison.PROMOTION_FILE, q1_comparison.PROMOTION_COLUMNS, [])
    write_csv(out / q1_comparison.REGISTRY_FILE, Q1_REGISTRY_COLUMNS, [
        {"model_version": Q1_B0, "kind": "B0", "status": "Active", "is_active": 1, "reason": "Demo B0"},
        {"model_version": Q1_RIDGE, "kind": "Challenger", "status": "Challenger", "is_active": 0,
         "reason": "Demo Challenger"}])

    write_csv(paths.holdout / "history_quality.csv", QUALITY_COLUMNS, [
        {"cohort": "Demo holdout", "season_end_year": 2025, "model_version": "v3", "games": 1230, "log_loss": 0.63,
         "brier": 0.22, "accuracy": 0.65, "margin_mae": 11.2, "total_mae": 15.0, "as_of_utc": AS_OF}])
    write_csv(paths.holdout / "history_forecasts.csv", (
        "game_date", "season_end_year", "matchup", "p_selected_home", "projected_margin", "projected_total",
        "observed_home_points", "observed_away_points", "observed_margin", "observed_total", "prior_scoring_total",
        "model_version"), [
        {"game_date": row["game_date"], "season_end_year": 2026, "matchup": f"{row['away_team_id']} @ {row['home_team_id']}",
         "p_selected_home": row["p_selected_home"], "projected_margin": row["projected_margin"],
         "projected_total": row["projected_total"], "observed_home_points": row["actual_home_score"],
         "observed_away_points": row["actual_away_score"], "observed_margin": row["actual_margin"],
         "observed_total": row["actual_total"], "prior_scoring_total": 224.6 if index else None, "model_version": "v3"}
        for index, row in enumerate(journal[:2])])
    _write_inputs(data_dir, journal, current)
    demo_bets.write(bets_store.bets_path(data_dir), total_rows, q1_rows, as_of)
    demo_market.write(data_dir, out, teams=TEAMS, tonight=[{**game, "tipoff_utc": _tip(game["game_date"])[0]} for game in current],
                      finished=[{**item.line, "final_total": item.final_total} for item in season_totals if item.used], now=as_of)
    demo_matchups.write(data_dir, games, {game["fixture_id"]: _tip(game["game_date"])[0] for game in games}, as_of)
    demo_season_view.write(data_dir, as_of)
    migrate_ledger(paths.journal)
    return paths


def _write_inputs(data_dir: Path, journal: list[dict], current: list[dict]) -> None:
    """Fictional saved inputs: the app is the input source, and two saved values are not imported yet."""
    folder = app_inputs.inputs_dir(data_dir)
    app_inputs.write_json(folder / app_inputs.SOURCE_FILE, {
        "format": app_inputs.FORMAT, "input_source": app_inputs.APP, "changed_at_utc": AS_OF,
        "settings_copied_from": {"workbooks": ["Demo_Workbook.xlsx", "Demo_Q1_Workbook.xlsx"]}})
    settings = app_inputs.empty_settings()
    settings["training"].update(window="Expanding", review_after=100, train_after=400, auto_train="Off")
    settings["market"].update(odds=1.85, a_ev=0.05, b_ev=0.02, max_range=15)
    settings["q1"].update(odds=1.85, require_confirmed="On", min_games=300, margin=0.05)
    app_inputs.write_json(folder / app_inputs.SETTINGS_FILE, {"format": app_inputs.FORMAT, "saved_at_utc": AS_OF,
                                                              **settings})
    games = []
    for game in current:
        row = {key: game[key] for key in app_inputs.IDENTITY}
        changed = game["fixture_id"] == "SYNTH-03"
        row.update(line=LINES[game["fixture_id"]] + (1.0 if changed else 0.0), notes="Demo line" if changed else None,
                   home_missing="1", q1_notes=None, saved_at_utc=AS_OF,
                   **{f"{market[3:]}_line": prices[0] for market, prices in demo_market.SAVED[game["fixture_id"]].items()})
        # The home flag of the first game is typed in the table, as before player statuses; the rest are clicked.
        for side in ("away",) if changed else ("home", "away"):
            players = demo_players.typed(game["fixture_id"], side, game[f"{side}_team_id"])
            out = player_status.core_out(players)
            row.update({f"{side}_players": players, f"{side}_checked": True, f"{side}_out": out,
                        f"{side}_missing": q1_operational.BUCKET_LABELS[min(len(out), 2)]})
        games.append(row)
    app_inputs.write_json(folder / app_inputs.GAMES / f"{SLATE_DAY}.json", {
        "format": app_inputs.FORMAT, "game_date": SLATE_DAY, "saved_at_utc": AS_OF, "games": games})
    # A corrected closing line, saved after the stored one and not imported yet.
    closed = next(row for row in journal if row["fixture_id"] == CLOSED_FIXTURE)
    app_inputs.write_json(folder / app_inputs.GAMES / f"{closed['game_date']}.json", {
        "format": app_inputs.FORMAT, "game_date": closed["game_date"], "saved_at_utc": AS_OF, "games": [{
            **{key: closed[key] for key in app_inputs.IDENTITY}, "closing_line": CLOSING_LINE + 0.5,
            "saved_at_utc": AS_OF}]})
    settled = next(row for row in journal if row["fixture_id"] == "SYNTH-01")
    app_inputs.write_json(folder / app_inputs.RESULTS_FILE, {"format": app_inputs.FORMAT, "saved_at_utc": AS_OF, "results": [{
        **{key: settled[key] for key in app_inputs.RESULT_IDENTITY}, "fixture_key": fixture_key(settled),
        "home_score": settled["actual_home_score"], "away_score": settled["actual_away_score"],
        "saved_at_utc": AS_OF}]})
