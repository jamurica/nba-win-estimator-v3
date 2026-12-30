"""A trial of another line or other odds for a stored price. Nothing is saved.

The price comes from the same functions as the stored one, with everything else as it was stored: the forecast, the
estimate of its bias, the thresholds of the grade and, for a Q1 line, the possible lineups. At the stored line and odds
the answer is therefore the stored price.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from .bias_pricing import CASES_METHOD, METHOD, Posterior, robust_price
from .player_status import lineup_cases
from .q1_market import (
    CONFIRMED,
    MARKETS,
    Q1Settings,
    _over_cases,
    _price_market,
    q1_line,
)
from .total_shrink import setting, shrink_price
from .v41_market import PRICED, MarketSettings, assign_tier, market_line

FULL = "full"
TARGETS = (FULL, *MARKETS)


class TrialError(ValueError):
    """There is nothing to try, or a typed value is wrong; the text says why."""


@dataclass(frozen=True, slots=True)
class Base:
    """One stored price with what is needed to work it out again."""

    market: str  # "full", "total", "home" or "away" (the last three are Q1 lines).
    line: float
    odds_over: float
    odds_under: float
    stored: Mapping  # The stored price.
    signal: Mapping
    entry: Mapping
    residuals: Sequence[float]
    model: object = None

    @property
    def posterior(self) -> Posterior:
        body = self.stored["bias"]
        return Posterior(body["b_hat"], body["s"], body["credible_level"])


def _settings(kind: type, stored: Mapping) -> object:
    names = kind.__dataclass_fields__
    return kind(**{name: value for name, value in stored.items() if name in names})


def try_line(base: Base, line: object, odds: object) -> dict:
    """The chance of the better side, the cautious EV and the grade at another line and other odds of both sides."""
    if not isinstance(odds, (int, float)) or not 1 < odds <= 100:
        raise TrialError("The odds must be decimal odds above 1")
    try:
        value = market_line(line) if base.market == FULL else q1_line(line, base.market)
    except ValueError as error:
        raise TrialError(str(error)) from None
    if value is None:
        raise TrialError("Enter a line")
    return _full(base, value, float(odds)) if base.market == FULL else _q1(base, value, float(odds))


def _full(base: Base, line: float, odds: float) -> dict:
    # The stored price can have two different odds; at the stored line and odds both stay as they were.
    pair = (base.odds_over, base.odds_under) if odds == stored_odds(base) else (odds, odds)
    price = robust_price(base.residuals, base.signal["ensemble_total"], line, *pair, base.posterior)
    tier, reason = assign_tier(price["ev_robust"], base.signal["model_range"],
                               _settings(MarketSettings, base.signal["thresholds"]), late=bool(base.entry["late"]))
    shrunk = shrink_price(base.residuals, float(base.signal["ensemble_total"]), line, setting().w)
    return {**price, "line": line, "odds": odds, "tier": tier, "tier_reason": reason, "t2_p_over": shrunk["p_over"],
            "t2_p_under": shrunk["p_under"]}


def _q1(base: Base, line: float, odds: float) -> dict:
    signal, entry, market = base.signal, base.entry, base.market
    settings, confirmed = _settings(Q1Settings, {**entry, **signal["thresholds"]}), entry["flag_status"] == CONFIRMED
    price = _price_market(line, odds, float(base.stored["forecast"]), base.residuals, late=bool(entry["late"]), confirmed=confirmed,
                          settings=settings, posterior=base.posterior)
    players = entry.get("case_players") or {}
    if players and base.stored.get("cases_method") == CASES_METHOD:
        cases = lineup_cases(entry["home_missing"], entry["away_missing"], players)
        points = [case["points"] for case in signal["cases"]]
        book = SimpleNamespace(posterior=lambda family, target: base.posterior)
        price = _over_cases(price, cases, points, market, stored=players, variant=signal["priced_variant"], source=signal["source"],
                            model=base.model, book=book, settings=settings, late=bool(entry["late"]), confirmed=confirmed)
    return price


def stored_odds(base: Base) -> float:
    """The odds of the stored side."""
    return base.odds_under if base.stored["side"] == "UNDER" else base.odds_over


def side_chance(price: Mapping) -> float:
    return price["p_over"] if price["side"] == "OVER" else price["p_under"]


# --- What is stored -----------------------------------------------------------------------------------------------------


def _pairs(journal: Path, inputs: str, signals: str, key: str, fixture_id: str) -> list[tuple[dict, dict]]:
    if not journal.is_file():
        return []
    with closing(sqlite3.connect(f"{journal.resolve().as_uri()}?mode=ro", uri=True, timeout=10)) as connection:
        rows = connection.execute(f"SELECT i.payload, s.payload FROM {inputs} i JOIN {signals} s ON s.{key} = i.{key} "
                                  "WHERE i.fixture_id = ? ORDER BY i.revision DESC", (fixture_id,))
        return [(json.loads(entry), json.loads(signal)) for entry, signal in rows]


def full_base(journal: Path, fixture_id: str, line: float, load: Callable[[str], object]) -> Base:
    """The newest stored price of the shown total line."""
    for entry, signal in _pairs(journal, "market_lines", "market_signals", "line_id", fixture_id):
        if entry["line"] != line or signal.get("status") != PRICED or signal.get("method") != METHOD:
            continue
        model = load(signal["ensemble_model_version"])
        return Base(FULL, entry["line"], entry["odds_over"], entry["odds_under"], signal, signal, entry,
                    model.calibrations["ensemble"].residual_total)
    raise TrialError("This line has no stored price of the present method to try from")


def q1_bases(journal: Path, fixture_id: str, load: Callable[[str], object]) -> dict[str, Base]:
    """The newest stored Q1 prices of a game, by market."""
    for entry, signal in _pairs(journal, "q1_inputs", "q1_signals", "input_id", fixture_id):
        if signal.get("status") != PRICED or signal.get("method") != METHOD:
            continue
        model = load(signal["q1_model_version"])
        found = {}
        for market in MARKETS:
            if (stored := signal["markets"].get(market)) and stored.get("p_over") is not None:
                residuals = model.distribution(signal["source"], signal["priced_variant"], market)
                found[market] = Base(market, stored["line"], stored["odds"], stored["odds"], stored, signal, entry, residuals, model)
        return found
    return {}
