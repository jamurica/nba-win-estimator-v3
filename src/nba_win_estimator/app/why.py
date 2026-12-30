"""The words and tables of "Why this forecast" and "What if" in Game detail. No Streamlit here."""

from collections.abc import Mapping

from .. import forecast_parts, what_if
from ..forecast_parts import (
    DEFENCE,
    FORM,
    GROUPS,
    HOME,
    MERGED_IN_TOTAL,
    OFFENCE,
    OTHER,
    PACE,
    REST,
    STRENGTH,
    Parts,
    rounded,
    shown_total,
)

LABELS = {"ensemble": "Ensemble", "Champion": "Champion"}
TARGETS = {what_if.FULL: "Total line", "total": "Q1 total", "home": "Home team's Q1 line", "away": "Visitor's Q1 line"}
PARTS_TEXT = (
    "Points in the model against an average game: two equal teams at the level the league had that day. This says what the model does with "
    "its inputs, and not why a team is good. Method: Shapley values of input groups. The parts add up to the stored forecast."
)
MERGED_TEXT = "For the total, recent form is in “everything together”, because it could not be separated in a stable way."
TRIAL_TEXT = (
    "**A trial. Nothing is saved.** The stored price stays as it is. Only the line and the odds change here: the forecast, the lineups "
    "and the rules of the grade are those of the stored price."
)


def signed(value: float) -> str:
    return "0.0" if not round(value, 1) else f"{value:+.1f}".replace("-", "\u2212")


def tables(parts: Parts) -> tuple[list[dict], str]:
    """The table of the parts, rounded so that the shown numbers still add up, and one sentence on the largest ones."""
    home, margin = rounded(parts.start[0], parts.margin)
    average, total = rounded(parts.start[1], shown_total(parts))
    rows = [{"Part": "Average game", "Home margin": "0.0", "Total": f"{average:.1f}"},
            {"Part": HOME.capitalize(), "Home margin": signed(home), "Total": "in the average game"}]
    for group in GROUPS:
        if margin[group] or total.get(group):
            rows.append({"Part": group.capitalize(), "Home margin": signed(margin[group]),
                         "Total": signed(total[group]) if group in total else f"in “{OTHER}”"})
    rows.append({"Part": "**Forecast**", "Home margin": f"**{signed(home + sum(margin.values()))}**",
                 "Total": f"**{average + sum(total.values()):.1f}**"})
    return rows, f"In the model, {_most(margin | {HOME: home}, 'the home margin')}, and {_most(total, 'the total')}."


def _most(parts: Mapping[str, float], what: str) -> str:
    name = max(parts, key=lambda key: abs(parts[key]))
    value = parts[name]
    if not value:
        return f"nothing moves {what}"
    return f"{name} {'adds' if value > 0 else 'takes'} {abs(value):.1f} points {'to' if value > 0 else 'off'} {what}"


def notes(parts: Parts) -> list[str]:
    merged = MERGED_TEXT if any(parts.total[name] for name in MERGED_IN_TOTAL) else ""
    return [text for text in (merged, *parts.notes) if text]


def price_row(name: str, price: Mapping, line: float, odds: float) -> dict:
    side = price.get("side")
    chance = None if not side else what_if.side_chance(price)
    robust = price.get("ev_robust")
    return {"": name, "Line": f"{line:.1f}", "Odds": f"{odds:.2f}", "Side": str(side).capitalize() if side else "–",
            "Chance in the model": "–" if chance is None else f"{chance:.1%}",
            "Cautious EV": "–" if robust is None else f"{robust:+.1%}".replace("-", "\u2212"),
            "Grade": price.get("tier") or "–", "Reason": price.get("tier_reason") or ""}


# --- The Demo has no model, so its parts and prices are invented ---------------------------------------------------------


def demo_parts(margin: float, total: float) -> Parts:
    """Invented parts that add up to an invented forecast."""
    left, more = margin - 2.4, total - 226.0
    shares = {STRENGTH: 0.55, FORM: 0.15, PACE: 0.0, OFFENCE: 0.35, DEFENCE: -0.2, REST: 0.05}
    totals = {STRENGTH: 0.0, FORM: 0.3, PACE: 0.6, OFFENCE: 0.45, DEFENCE: -0.35, REST: -0.05}
    first = {name: left * share for name, share in shares.items()}
    second = {name: more * share for name, share in totals.items()}
    return Parts((2.4, 226.0), first | {OTHER: left - sum(first.values())}, second | {OTHER: more - sum(second.values())}, ())


def demo_trial(market: str, stored: Mapping, line: float, odds: float) -> dict:
    """An invented price that moves with the line and is the stored one at the stored line and odds."""
    if line == stored["line"] and odds == stored["odds"]:
        return dict(stored)
    slope, best = (1 / 30, 0.06) if market == what_if.FULL else (0.07, 0.05)
    over = min(0.95, max(0.05, stored["p_over"] + (stored["line"] - line) * slope))
    side = "OVER" if over >= 0.5 else "UNDER"
    if "returns after" in (stored["tier_reason"] or ""):  # As in a real price: a first game back keeps the line at PASS.
        best = float("inf")
    robust = (over if side == "OVER" else 1 - over) * odds - 1 - (stored["ev"] - stored["ev_robust"])
    return {"p_over": over, "p_under": 1 - over, "side": side, "ev_robust": robust, "tier_reason": stored["tier_reason"],
            "tier": "PASS" if robust < 0.02 or best == float("inf") else "A" if robust >= best else "B"}


__all__ = ["LABELS", "TARGETS", "TRIAL_TEXT", "forecast_parts"]
