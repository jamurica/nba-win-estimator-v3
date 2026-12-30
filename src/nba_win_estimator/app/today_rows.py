"""The short tables of the Today page: one row per game with its points, the pick, the cautious EV and the grade.

Every value comes from the exports; this module only chooses and formats. It does not import Streamlit.
"""

from collections.abc import Iterable, Mapping, Sequence

from ..freshness import STALE
from ..q1_market import CONFIRMED, MARKETS, RIDGE

GRADES = ("A", "B", "PASS")
MARKET_NAMES = {"total": "Total", "home": "Home", "away": "Away"}
MARKS = {"WIN": "✓ won", "LOSS": "✗ lost", "PUSH": "= refunded"}
OLDER_EV = "EV, older method"
NO_VALUE = "–"
WORST = "worst case"


def number(value: object) -> float | None:
    try:
        return None if value in (None, "") else float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def points(value: object) -> str:
    found = number(value)
    return NO_VALUE if found is None else f"{found:.1f}"


def signed_ev(value: float) -> str:
    return f"{value:+.3f}".replace("-", "\u2212")


def cautious_ev(robust: object, plain: object) -> str:
    """The stored robust EV. A line from before that method shows its stored plain EV, marked as such."""
    if (value := number(robust)) is not None:
        return signed_ev(value)
    return f"{signed_ev(value)} ({OLDER_EV})" if (value := number(plain)) is not None else ""


def grade(tier: object, side: object, result: object, *, late: bool = False) -> str:
    """The grade with the result of a finished game as a small mark."""
    if not tier:
        return ""
    note = "" if side else " (not priced)"
    note = " (late)" if late else note
    return f"{tier}{note}" + (f" {MARKS[str(result)]}" if result in MARKS else "")


def lean(pick: str, tier: object) -> str:
    """The pick as the page names it. A PASS is no bet, so its side is only shown as a lean: "PASS (over)"."""
    return f"PASS ({pick[:1].lower()}{pick[1:]})" if pick and tier == "PASS" else pick


def dimmed(rows: Iterable[Mapping]) -> list[dict]:
    """The same rows with the PASS ones in grey."""
    return [{name: f":gray[{text}]" if text else text for name, text in row.items()}
            if str(row.get("Grade") or "").startswith("PASS") else dict(row) for row in rows]


def total_rows(slate: Iterable[Mapping], prices: Mapping[str, Mapping[str, str]] | None = None) -> list[dict]:
    """One row per game of the slate, with or without a stored line. ``prices`` adds cells for my odds, by fixture."""
    output = []
    for game in slate:
        source = "ensemble" if number(game.get("ensemble_home")) is not None else "champion"
        line, side = number(game.get("market_line")), game.get("market_side")
        output.append({
            "Game": game["matchup"], "Home pts": points(game.get(f"{source}_home")),
            "Away pts": points(game.get(f"{source}_away")), "Line": "" if line is None else f"{line:.1f}",
            "Pick": lean(str(side).capitalize(), game.get("market_tier")) if line is not None and side else "",
            "Grade": "" if line is None else grade(game.get("market_tier"), side, game.get("market_result"),
                                                   late=game.get("market_status") == "Late line"),
            "Cautious EV": "" if line is None else cautious_ev(game.get("market_ev_robust"), game.get("market_ev")),
            **((prices or {}).get(game.get("fixture_id")) or {}),
        })
    return output


def champion_only(slate: Iterable[Mapping]) -> list[str]:
    """The games whose points come from the Champion, because no ensemble forecast was issued."""
    return [game["matchup"] for game in slate if number(game.get("ensemble_home")) is None
            and number(game.get("champion_home")) is not None]


def _moved(line: object, edge: object, now: object) -> str:
    """The points a line was priced with, when they are not the ones shown now; else an empty text. The price of a
    stored line stays, while a later update can issue a new forecast."""
    line, edge, now = number(line), number(edge), number(now)
    if line is None or edge is None or now is None or abs(line + edge - now) < 0.05:
        return ""
    return f"{line + edge:.1f}"


def earlier_priced(slate: Iterable[Mapping]) -> list[str]:
    """The games whose total line was priced on an earlier forecast than the shown one, each with that total."""
    output = []
    for game in slate:
        home, away = number(game.get("ensemble_home")), number(game.get("ensemble_away"))
        now = None if home is None or away is None else home + away
        if then := _moved(game.get("market_line"), game.get("market_edge"), now):
            output.append(f"{game['matchup']} ({then})")
    return output


def q1_points(row: Mapping) -> tuple[object, object]:
    """The Q1 points behind the prices: the promoted Challenger's, else B0 with the offsets of the flags, else B0."""
    names = ["offsets", "b0"]
    if row.get("priced_variant") == RIDGE:
        names.insert(0, "challenger")
    elif row.get("priced_variant") == "b0":
        names = ["b0", "offsets"]
    for name in names:
        if number(row.get(f"{name}_home")) is not None:
            return row.get(f"{name}_home"), row.get(f"{name}_away")
    return None, None


def best_q1(row: Mapping) -> str | None:
    """The best of the three lines: the highest grade, then the highest cautious EV, then the order total, home,
    away. A line without a robust EV comes after those that have one, as on the Summary page."""
    def order(market: str) -> tuple:
        robust, tier = number(row.get(f"{market}_ev_robust")), row.get(f"{market}_tier")
        return (GRADES.index(tier) if tier in GRADES else len(GRADES), robust is None, -(robust or 0.0),
                MARKETS.index(market))

    priced = [market for market in MARKETS if number(row.get(f"{market}_line")) is not None
              and row.get(f"{market}_side")]
    return min(priced, key=order) if priced else None


def q1_note(row: Mapping, market: str | None) -> str:
    """What to know before trusting the pick, in a few words."""
    reason = str(row.get(f"{market}_tier_reason") or "") if market else ""
    uncertain = row.get("uncertain_players")
    home, away = (number(value) for value in q1_points(row))
    now = {"home": home, "away": away, "total": None if home is None or away is None else home + away}
    then = _moved(row.get(f"{market}_line"), row.get(f"{market}_edge"), now[market]) if market else ""
    notes = [
        "Stale data" if row.get("signal_status") == STALE else "",
        "Late input" if row.get("signal_status") == "Late input" else "",
        str(row.get("returning_players") or ""),
        "Flags not confirmed" if str(row.get("flag_status") or "").lower() != CONFIRMED.lower() else "",
        (reason[0].upper() + reason[1:] if reason.startswith("depends on") else f"Uncertain: {uncertain}")
        if uncertain else "",
        f"Priced on an earlier forecast ({then})" if then else "",
    ]
    return "; ".join(filter(None, notes))


def q1_rows(rows: Iterable[Mapping], prices: Mapping[str, Mapping[str, str]] | None = None) -> list[dict]:
    """One row per game with a Q1 forecast and the best of its lines. ``prices`` adds cells for my odds, by fixture."""
    output = []
    for row in sorted(rows, key=lambda row: (row.get("tipoff_pl") or "", row.get("matchup") or "")):
        market = best_q1(row)
        home, away = q1_points(row)
        stored = next((name for name in MARKETS if number(row.get(f"{name}_line")) is not None), None)
        shown = market or stored
        output.append({
            "Game": row.get("matchup"), "Home Q1": points(home), "Away Q1": points(away),
            "Pick": "" if market is None else lean(
                f"{MARKET_NAMES[market]} {str(row[f'{market}_side']).capitalize()} {number(row[f'{market}_line']):.1f}",
                row.get(f"{market}_tier")),
            "Grade": "" if shown is None else grade(row.get(f"{shown}_tier"), market, row.get(f"{shown}_result"),
                                                    late=row.get("signal_status") == "Late input"),
            "Cautious EV": "" if market is None else cautious_ev(row.get(f"{market}_ev_robust"), row.get(f"{market}_ev")),
            **((prices or {}).get(row.get("fixture_id")) or {}),
            "Note": q1_note(row, market),
        })
    return output


def q1_lines(row: Mapping | None) -> list[str]:
    """Every stored Q1 line of a game in words: side, cautious EV, grade and the reason of the grade."""
    output = []
    for market in MARKETS:
        line = number((row or {}).get(f"{market}_line"))
        if row is None or line is None:
            continue
        side = str(row.get(f"{market}_side") or "").capitalize()
        ev = cautious_ev(row.get(f"{market}_ev_robust"), row.get(f"{market}_ev"))
        parts = [f"{MARKET_NAMES[market]} {side + ' ' if side else ''}{line:.1f}",
                 f"cautious EV {ev}" if ev else "",
                 f"**{grade(row.get(f'{market}_tier'), side, row.get(f'{market}_result'))}**",
                 str(row.get(f"{market}_tier_reason") or "")]
        output.append(" · ".join(filter(None, parts)))
    return output


def case_rows(cases: Sequence[Mapping]) -> tuple[list[dict], list[str]]:
    """The possible lineups of one game: who plays, the Q1 points and the robust EV of each stored line in each case.
    The second value names the lines for which another side would be picked in some case."""
    cases = sorted(cases, key=lambda row: number(row.get("case")) or 0)
    stored = [market for market in MARKETS if any(number(row.get(f"{market}_ev_robust")) is not None for row in cases)]
    output = []
    for case in cases:
        flags = f"{case.get('home_missing') or NO_VALUE} / {case.get('away_missing') or NO_VALUE}"
        row = {"Who plays": f"{case.get('who_plays') or NO_VALUE}{' (main case)' if case.get('main') == 'Yes' else ''}",
               "Flags": flags, "Q1 home": points(case.get("home_q1")), "Q1 away": points(case.get("away_q1")),
               "Q1 total": points(case.get("total_q1"))}
        for market in stored:
            value = number(case.get(f"{market}_ev_robust"))
            label = (f"{MARKET_NAMES[market]} {str(case.get(f'{market}_side') or '').capitalize()} "
                     f"{points(case.get(f'{market}_line'))}")
            text = NO_VALUE if value is None else signed_ev(value)
            row[label] = f"**{text}** ({WORST})" if case.get(f"{market}_worst") == "Yes" else text
        output.append(row)
    other = [MARKET_NAMES[market] for market in stored
             if any(case.get(f"{market}_case_side") not in (None, "", case.get(f"{market}_side")) for case in cases)]
    return output, other
