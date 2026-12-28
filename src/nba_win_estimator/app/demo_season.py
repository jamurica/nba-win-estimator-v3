"""A fictional season of total and Q1 lines for the Demo, in the shape the pipeline settles real lines.

The journals and the Evaluation exports of the Demo are written from these records with the production code, so the
Summary page and the Evaluation page can be checked against each other. Every score is drawn at random and does not
depend on the grade: the Demo shows neither skill nor its absence.
"""

import random
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, timedelta

from ..bias_pricing import CASES_METHOD, METHOD, PREVIOUS_METHOD
from ..freshness import STALE
from ..player_status import deciding_names, lineup_cases, return_text
from ..q1_market import CONFIRMED, MARKETS, Q1Revision
from ..v41_market import PRICED, Settled

ODDS = 1.85
FIRST_DAY, LAST_DAY = date(2025, 10, 28), date(2026, 1, 14)
TIPS = (timedelta(hours=24, minutes=30), timedelta(hours=25), timedelta(hours=27, minutes=30))  # From 00:00 UTC.
SEED = 13
OLDER_METHOD_UNTIL = date(2025, 11, 9)  # Lines up to this date were stored with the previous pricing method.
CASE_POINTS, CASE_EV = 0.6, 0.034  # What one more missing core player takes from his team, fictional.


def tier(robust: float) -> str:
    return "A" if robust >= 0.05 else "B" if robust >= 0.02 else "PASS"


def price(line: float, side: str, robust: float, *, forecast: float) -> dict:
    """A fictional stored price: the chances follow from the EV, so that the numbers agree with each other."""
    ev = max(robust + 0.03, -0.07)
    chance = (1 + ev) / ODDS
    p_over = round(chance if side == "OVER" else 1 - chance, 4)
    return {"line": line, "odds": ODDS, "forecast": forecast, "edge": forecast - line, "edge_pts": forecast - line,
            "ensemble_total": forecast, "p_over": p_over, "p_under": round(1 - p_over, 4), "p_push": 0.0,
            "side": side, "ev": round(ev, 4), "ev_robust": round(robust, 4), "tier": tier(robust),
            "tier_reason": "Demo reason", "fair_line": round(forecast, 1), "min_odds": round(1 / chance, 3),
            "method": METHOD, "status": PRICED, "bias": None,
            "shadow": {"method": PREVIOUS_METHOD, "side": side, "ev": round(ev + 0.02, 4), "tier": tier(ev + 0.02)}}


def older(priced: Mapping) -> dict:
    """The same price as the previous method stored it: a plain EV, no robust EV and no comparison price."""
    return {**priced, "ev_robust": None, "tier": tier(priced["ev"]), "method": None, "shadow": None}


def over_cases(markets: Mapping[str, dict], stored: Mapping, flags: tuple[str, str]) -> tuple[dict, list[dict]]:
    """Fictional prices over the lineups an uncertain player leaves open, or before a first game back."""
    cases = lineup_cases(*flags, stored)
    steps = [[("0", "1", "2+").index(getattr(case, side)) - ("0", "1", "2+").index(flags[place])
              for place, side in enumerate(("home", "away"))] for case in cases]
    output = {}
    for market, priced in markets.items():
        sign = -1 if priced["side"] == "OVER" else 1
        lost = [sum(step) if market == "total" else step[("home", "away").index(market)] for step in steps]
        values = [round(priced["ev_robust"] + sign * CASE_EV * count, 4) for count in lost]
        worst = values.index(min(values))
        main = {name: priced[name] for name in ("ev_robust", "tier", "tier_reason")}
        grade, reason = tier(values[worst]), main["tier_reason"]
        if grade != main["tier"]:
            reason = f"depends on {deciding_names(stored, cases[0], cases[worst])}"
        if returns := return_text(stored):
            grade, reason = "PASS", returns
        output[market] = {**priced, "cases_method": CASES_METHOD, "ev_robust": values[worst], "tier": grade,
                          "tier_reason": reason, "main": main, "worst_case": worst,
                          "cases": [{"side": priced["side"], "ev_robust": value} for value in values]}
    points = [{"home": round(markets["home"]["forecast"] - CASE_POINTS * home, 2),
               "away": round(markets["away"]["forecast"] - CASE_POINTS * away, 2)} for home, away in steps]
    return output, [{"home_missing": case.home, "away_missing": case.away, "main": case.main, "who_plays": case.who,
                     "points": {**point, "total": round(point["home"] + point["away"], 2)}}
                    for case, point in zip(cases, points, strict=True)]


def outcome(actual: float, priced: Mapping) -> dict:
    if actual == priced["line"]:
        return {"kind": "graded", "actual": actual, "result": "PUSH", "profit": 0.0}
    won = (actual > priced["line"]) == (priced["side"] == "OVER")
    return {"kind": "graded", "actual": actual, "result": "WIN" if won else "LOSS",
            "profit": priced["odds"] - 1 if won else -1.0}


def total_line(game: Mapping, tipoff: datetime, recorded: datetime, signal: Mapping, *, final: int | None = None,
               stale: bool = False, version: str = "", line: float | None = None) -> Settled:
    """One stored total line with its price, settled when ``final`` is given."""
    value = signal["line"] if line is None else line
    row = {**game, "tipoff_utc": tipoff.isoformat(), "revision": 1, "recorded_at_utc": recorded.isoformat(),
           "reason": "new", "late": False, "line": value, "odds_over": ODDS, "odds_under": ODDS, "notes": "",
           "line_id": f"{game['fixture_id']}:r1"}
    signal = {**signal, "ensemble_model_version": version,
              "forecast_generated_at_utc": (recorded - timedelta(minutes=30)).isoformat()}
    if not signal.get("side"):
        return Settled(row, signal, "no_side", stale=stale)
    if final is None:
        return Settled(row, signal, "pending", stale=stale)
    graded = outcome(final, signal)
    return Settled(row, signal, "graded", final, graded["result"], graded["profit"], stale=stale)


def q1_lines(game: Mapping, tipoff: datetime, recorded: datetime, markets: Mapping[str, dict], *,
             actual: Mapping[str, int] | None = None, flags: tuple[str, str] = ("0", "0"),
             base: str = "", model: str = "", players: Mapping | None = None) -> Q1Revision:
    """One stored Q1 input with its three priced lines, settled when ``actual`` is given. ``players`` holds the
    uncertain and the returning players of both teams."""
    cases: list[dict] = []
    if players:
        markets, cases = over_cases(markets, players, flags)
    entry = {**game, "tipoff_utc": tipoff.isoformat(), "revision": 1, "recorded_at_utc": recorded.isoformat(),
             "reason": "new", "late": False, "home_missing": flags[0], "away_missing": flags[1],
             "flag_status": CONFIRMED, "odds": ODDS, "notes": "", "input_id": f"{game['fixture_id']}:q1:r1",
             **{f"{market}_line": priced["line"] for market, priced in markets.items()},
             **({"case_players": dict(players)} if players else {})}
    signal = {"status": PRICED, "priced_variant": "b0_offsets", "source": "ensemble", "base_model_version": base,
              "q1_model_version": model, "forecast_generated_at_utc": (recorded - timedelta(minutes=30)).isoformat(),
              "markets": dict(markets), "b0": {"total": markets["total"]["forecast"]},
              "b0_offsets": {"total": markets["total"]["forecast"]}, **({"cases": cases} if cases else {})}
    graded = {market: outcome(actual[market], priced) if actual else {"kind": "pending"}
              for market, priced in markets.items()}
    return Q1Revision(entry, signal, "evaluated" if actual else "pending", graded, dict(actual) if actual else None)


def season(teams: tuple[str, ...], *, version: str, model: str,
           players: Callable[[list[dict]], dict[str, dict]] | None = None) -> tuple[list[Settled], list[Q1Revision]]:
    """Three fictional games on six of every seven dates, each with a total line and three Q1 lines. ``players``
    names the uncertain and the returning players by fixture."""
    draw = random.Random(SEED)
    totals, q1, waiting = [], [], []

    def priced(line: float, spread: float) -> dict:
        share, step = draw.random(), draw.random()
        robust = 0.05 + 0.04 * step if share < 0.16 else 0.02 + 0.029 * step if share < 0.42 else 0.019 - 0.12 * step
        side = "OVER" if draw.random() < 0.5 else "UNDER"
        return price(line, side, robust, forecast=round(line + (spread if side == "OVER" else -spread) *
                                                        draw.uniform(0.02, 0.2), 2))

    number = 0
    for offset in range((LAST_DAY - FIRST_DAY).days + 1):
        if offset % 7 == 3:
            continue
        day = FIRST_DAY + timedelta(days=offset)
        order = draw.sample(teams, len(teams))
        for index, tip in enumerate(TIPS):
            number += 1
            game = {"fixture_id": f"SYNTH-S{number:03d}", "game_date": day.isoformat(),
                    "away_team_id": order[2 * index], "home_team_id": order[2 * index + 1]}
            midnight = datetime(day.year, day.month, day.day, tzinfo=UTC)
            tipoff = midnight + tip
            # Now and then the line of the last game is entered only after the first game of the night has started.
            recorded = midnight + (timedelta(hours=26) if index == 2 and offset % 9 == 0 else
                                   timedelta(hours=16, minutes=10 * index))
            line = 212 + draw.randrange(45) / 2
            home, away = 26 + draw.randrange(11) / 2, 25.5 + draw.randrange(11) / 2
            signal = priced(line, 18)
            if day <= OLDER_METHOD_UNTIL:
                signal = older(signal)
            stale = number % 41 == 0
            if stale:
                signal.update(status=STALE, tier="PASS", tier_reason=STALE, ev_robust=None, ev=None, p_over=None,
                              p_under=None, p_push=None, shadow=None, method=None)
            totals.append(total_line(game, tipoff, recorded, signal, final=round(draw.gauss(line, 18)), stale=stale,
                                     version=version))
            actual = {"home": round(draw.gauss(home, 6)), "away": round(draw.gauss(away, 6))}
            actual["total"] = actual["home"] + actual["away"]
            markets = {"total": priced(home + away, 8), "home": priced(home, 6), "away": priced(away, 6)}
            if day <= OLDER_METHOD_UNTIL:
                markets = {market: older(markets[market]) for market in MARKETS}
            waiting.append((game, tipoff, recorded + timedelta(minutes=5), markets, actual,
                            ("1" if number % 5 == 0 else "0", "0")))
    named = players([{**game, "tipoff_utc": tipoff.isoformat(), "recorded": recorded.isoformat()}
                     for game, tipoff, recorded, *_ in waiting]) if players else {}
    for game, tipoff, recorded, markets, actual, flags in waiting:
        q1.append(q1_lines(game, tipoff, recorded, markets, actual=actual, flags=flags, base=version, model=model,
                           players=None if recorded >= tipoff else named.get(game["fixture_id"])))
    return totals, q1
