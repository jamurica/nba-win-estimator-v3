"""Record manual market total lines, price them with the ensemble and evaluate them prospectively.

The user types the bookmaker's main total line. Each changed line is stored as a new immutable revision
with the import time, the default odds and the decision thresholds in force. The signal pairs it with the
latest ensemble forecast issued before the line was recorded and prices it under an uncertain forecast bias
(see bias_pricing); the previous method is stored beside it for comparison. Settlement uses the journal's
accepted finals. Tiers are hypotheses to measure, not a betting system.
"""

import math
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from .bias_pricing import (
    CREDIBLE_LEVEL,
    ENSEMBLE,
    METHOD,
    METHOD_LABELS,
    MIN_GAMES,
    PREVIOUS_METHOD,
    BiasBook,
    Posterior,
    bias_settings,
    by_method,
    minimum_odds,
    mixture_fair_line,
    mixture_probabilities,
    previous_price,
    robust_price,
    unchanged_reason,
)
from .current_data import INACTIVE_STATES, LEAGUE_ZONE, utc_datetime
from .forecast_ledger import (
    LedgerSnapshot,
    append_market_records,
    fingerprint,
    fixture_key,
    utc_text,
    write_csv,
)
from .freshness import FRESH_DATA, STALE, STALE_DATA, FreshnessIndex
from .members import BASE_MEMBERS, KNOWN_MEMBERS
from .total_shrink import ShrinkSetting, season_of, setting, shrink_price

COMPONENTS = KNOWN_MEMBERS  # The members listed beside a price. A version without M5b has no value for it.
# The model range and the agreement count of the tier rule. A five-member ensemble keeps these five models, so the
# rule and its thresholds stay what they were.
FIVE_MODELS = ("Champion", *BASE_MEMBERS)
MANUAL_SOURCE = "manual"
PRICED = "Priced"
NO_FORECAST = "No eligible ensemble forecast"
ARTIFACT_UNAVAILABLE = "Ensemble artifact unavailable"
RETRAIN = "Retrain candidate for O/U"  # Same text as v40_model.MARKET_TOTALS_UNAVAILABLE.
LINE_LIMITS = (100.0, 350.0)
LADDER_OFFSETS = (-6, -4, -2, 0, 2, 4, 6)
ROLLING_WINDOWS = (30, 100, 300)
SMALL_SAMPLE = 30
CALIBRATION_MINIMUM = 100
CALIBRATION_BINS = 10
TOLERANCE = 1e-9
WARSAW_ZONE = "Europe/Warsaw"

MARKET_COLUMNS = (
    "market_line", "market_odds", "market_recorded_pl", "market_edge", "market_p_over", "market_p_under",
    "market_p_push", "market_side", "market_ev", "market_min_odds", "market_fair_line", "market_model_range",
    "market_agree", "market_tier", "market_tier_reason", "market_result", "market_status",
    "market_paired_issued_pl", "market_weighted_components", "market_component_p_over", "market_revision",
    "market_ev_robust", "market_fair_edge", "market_bias", "market_bias_s", "market_bias_note", "market_method",
)
JOURNAL_FILE = "market_journal.csv"
JOURNAL_COLUMNS = (
    "fixture_id", "game_date", "away_team_id", "home_team_id", "tipoff_pl", "revision", "recorded_pl", "reason",
    "late", "line", "odds_over", "odds_under", "status", "forecast_issued_pl", "ensemble_model_version",
    "artifact_schema", "ensemble_total", "edge", "p_over", "p_under", "p_push", "side", "ev", "min_odds",
    "fair_line", "model_range", "agree_count", "tier", "tier_reason", "final_total", "result", "profit",
    "used_in_evaluation", "evaluation_note", "notes", "line_id", "ev_robust", "fair_edge", "bias", "bias_s", "bias_low",
    "bias_high", "bias_tau", "bias_note", "method", "shadow_method", "shadow_side", "shadow_ev", "shadow_tier",
)
EVALUATION_FILE = "market_evaluation.csv"
SEGMENTS = ("All lines", "A", "B", "A+B", "PASS")
EVALUATION_COLUMNS = (
    "data_status", "method", "window", "segment", "lines", "settled", "pending", "no_forecast", "late_excluded",
    "identity_excluded", "stale_excluded",
    "wins", "losses", "pushes", "hit_rate", "hit_rate_low95", "hit_rate_high95", "profit_units", "roi",
    "mean_odds", "point_games", "ensemble_total_mae", "ensemble_total_rmse", "ensemble_mean_error",
    "line_total_mae", "line_total_rmse", "line_mean_error", "probability_games", "brier_over", "brier_baseline",
    "log_loss_over", "log_loss_baseline", "sample_note", "as_of_utc",
)
CALIBRATION_FILE = "market_calibration.csv"
CALIBRATION_COLUMNS = ("bin", "bin_low", "bin_high", "games", "mean_p_over", "observed_over_rate", "as_of_utc")
FIXTURES_FILE = "market_fixtures.csv"
FIXTURE_COLUMNS = (
    "fixture_id", "game_date", "away_team_id", "home_team_id", "tipoff_utc", "tipoff_pl", "fixture_state",
    "stored_line", "revision", "tier", "status",
)
ISSUES_FILE = "market_issues.csv"
ISSUE_COLUMNS = ("fixture_id", "row", "message", "as_of_utc")
LADDER_FILE = "market_ladder.csv"
LADDER_COLUMNS = (
    "fixture_id", "game_date", "away_team_id", "home_team_id", "offset", "line", "p_over", "p_under", "p_push",
    "min_odds_over", "min_odds_under", "fair_line", "market_line", "ensemble_model_version", "forecast_issued_pl",
)
# The displayed price (T2 shrink to line, Stage 10) is written to files of its own, so every export above stays
# exactly as before: the stored price (robust bias v1) remains the fixed method behind the closing-line-value test.
T2_FILE = "market_t2.csv"
T2_COLUMNS = (
    "fixture_id", "game_date", "away_team_id", "home_team_id", "tipoff_pl", "revision", "line_id", "line", "shown",
    "t2_status", "ensemble_model_version", "forecast_issued_pl", "ensemble_total", "p_over", "p_under", "p_push",
    "fair_odds_over", "fair_odds_under", "fair_line", "w", "method", "refit_note", "final_total", "outcome",
)
T2_EVALUATION_FILE = "market_t2_evaluation.csv"
T2_EVALUATION_COLUMNS = (
    "data_status", "window", "probability_games", "t0_brier_over", "t2_brier_over", "brier_baseline",
    "t0_log_loss_over", "t2_log_loss_over", "log_loss_baseline", "sample_note", "as_of_utc",
)
LADDER_T2_FILE = "market_ladder_t2.csv"
LADDER_T2_COLUMNS = (
    "fixture_id", "game_date", "away_team_id", "home_team_id", "offset", "line", "p_over", "p_under", "p_push",
    "fair_odds_over", "fair_odds_under", "main_line", "fair_line", "w", "revision", "ensemble_model_version",
    "forecast_issued_pl", "refit_note",
)

type ModelLoader = Callable[[str], Any]


@dataclass(frozen=True, slots=True)
class MarketSettings:
    """Default price and tier thresholds frozen with every new line revision."""

    odds: float = 1.85
    a_ev: float = 0.05
    b_ev: float = 0.02
    max_range: float = 15.0
    bias_min_games: int = MIN_GAMES
    credible_level: float = CREDIBLE_LEVEL

    def thresholds(self) -> dict:
        return {"a_ev": self.a_ev, "b_ev": self.b_ev, "max_range": self.max_range,
                "bias_min_games": self.bias_min_games, "credible_level": self.credible_level}


@dataclass(slots=True)
class MarketImport:
    recorded: int = 0
    repaired: int = 0
    repriced: int = 0
    unchanged: int = 0
    issues: list[dict] = field(default_factory=list)


def _number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise ValueError(f"Enter a number for {label}")
    return float(value)


def market_settings(controls: Mapping | None) -> MarketSettings:
    """Validate the Control Panel market parameters; blank cells use the defaults."""
    controls = controls or {}
    defaults = MarketSettings()
    values = {}
    for key, label in (("odds", "Default O/U odds"), ("a_ev", "Tier A minimum EV"),
                       ("b_ev", "Tier B minimum EV"), ("max_range", "Tier A maximum model range")):
        raw = controls.get(key)
        values[key] = getattr(defaults, key) if raw in (None, "") else _number(raw, label)
    if not 1.01 <= values["odds"] <= 10:
        raise ValueError("Default O/U odds must be between 1.01 and 10")
    if not 0 <= values["b_ev"] <= values["a_ev"] < 1:
        raise ValueError("Tier EV thresholds must satisfy 0 <= B <= A < 1")
    if not 0 <= values["max_range"] <= 60:
        raise ValueError("Tier A maximum model range must be between 0 and 60 points")
    values.update(bias_settings(controls, "Market"))
    return MarketSettings(**values)


def nba_date(fixture: Mapping) -> str:
    """The US game date of a fixture, so games of one slate stay together whatever the time zone."""
    if fixture.get("game_date"):
        return str(fixture["game_date"])
    return utc_datetime(fixture["tipoff_utc"]).astimezone(LEAGUE_ZONE).date().isoformat()


def input_dates(now: datetime) -> set[str]:
    """The NBA dates an input sheet lists: the current one and tomorrow.

    The journal holds tomorrow's fixtures only after a run for that date, so a normal day lists the current slate.
    """
    today = now.astimezone(LEAGUE_ZONE).date()
    return {today.isoformat(), (today + timedelta(days=1)).isoformat()}


def market_line(value: object) -> float:
    """Accept a positive total line on a half-point grid inside a plausible NBA range."""
    line = _number(value, "the market total line")
    if line <= 0 or not (2 * line).is_integer():
        raise ValueError("A market total line must be a positive multiple of 0.5")
    if not LINE_LIMITS[0] <= line <= LINE_LIMITS[1]:
        raise ValueError(f"A market total line must be between {LINE_LIMITS[0]:.0f} and {LINE_LIMITS[1]:.0f}")
    return line


def assign_tier(ev: float | None, model_range: float | None, settings: MarketSettings, *,
                late: bool = False) -> tuple[str, str]:
    """Apply the thresholds to the robust EV first; the five-model disagreement can only downgrade A to B."""
    if late:
        return "PASS", "Recorded at or after tipoff"
    if ev is None:
        return "PASS", "Probabilities unavailable"
    if ev >= settings.a_ev - TOLERANCE:
        if model_range is not None and model_range <= settings.max_range + TOLERANCE:
            return "A", "EV and model agreement meet tier A"
        if model_range is None:
            return "B", "Tier A EV, but the five-model range is unknown"
        return "B", "Tier A EV, but the five-model range is too wide"
    if ev >= settings.b_ev - TOLERANCE:
        return "B", "EV meets tier B"
    return "PASS", "EV below tier B"


def _poland(timestamp: str | None) -> str:
    from zoneinfo import ZoneInfo

    if not timestamp:
        return ""
    return utc_datetime(timestamp).astimezone(ZoneInfo(WARSAW_ZONE)).replace(tzinfo=None).isoformat(timespec="seconds")


def _moment(row: Mapping, key: str = "generated_at_utc") -> datetime:
    return utc_datetime(row[key])


def _identity(row: Mapping) -> tuple:
    return row["game_date"], row["home_team_id"], row["away_team_id"], utc_datetime(row["tipoff_utc"])


def _prospective(row: Mapping) -> bool:
    return (row.get("row_type", "forecast") == "forecast" and row.get("forecast_kind", "prospective") == "prospective"
            and bool(row.get("tipoff_utc")) and _moment(row) < utc_datetime(row["tipoff_utc"]))


def paired_forecasts(forecasts: Iterable[dict], fixture: Mapping, before: datetime,
                     version: str | None = None) -> dict[str, dict]:
    """Return the latest ensemble forecast issued before ``before`` with its components and champion.

    With ``version`` only the forecasts of that ensemble count (``model_registry.pricing_base``).
    """
    identity = _identity(fixture)
    issued = [row for row in forecasts if row["fixture_id"] == fixture["fixture_id"] and _prospective(row)
              and _identity(row) == identity and _moment(row) < before]
    ensembles = [row for row in issued if row.get("variant") == "ensemble"
                 and (version is None or row.get("ensemble_model_version") == version)]
    if not ensembles:
        return {}
    ensemble = max(ensembles, key=lambda row: (_moment(row), row["forecast_id"]))
    stamp, version = _moment(ensemble), ensemble.get("ensemble_model_version")
    bundle = {"ensemble": ensemble}
    for row in sorted(issued, key=lambda row: (_moment(row), row["forecast_id"])):
        if row.get("variant") in COMPONENTS and row.get("ensemble_model_version") == version and _moment(row) == stamp:
            bundle[row["variant"]] = row
    champions = [row for row in issued if row.get("forecast_role", "champion") == "champion" and _moment(row) <= stamp]
    if champions:
        bundle["Champion"] = max(champions, key=lambda row: (_moment(row), row["forecast_id"]))
    return bundle


def update_first(active: str | None) -> str:
    """Why a typed line is not stored when only an ensemble that is no longer Active has a forecast for its game."""
    if not active:
        return "No ensemble is Active, so no forecast can price this game. The entry is not stored"
    return (f"Run Daily Update first: the Active ensemble {active} has no forecast for this game yet. The entry stays on "
            "the Inputs page, and the update stores and prices it. If you still see this after an update, that update could "
            "not forecast the game with this ensemble: its status says why")


def _priced_model(load: ModelLoader, ensemble: Mapping) -> tuple[Any, str]:
    try:
        model = load(ensemble["ensemble_model_version"])
    except (OSError, ValueError, KeyError):
        return None, ARTIFACT_UNAVAILABLE
    if getattr(model, "parameters_sha256", None) != ensemble.get("model_parameters_sha256"):
        return None, ARTIFACT_UNAVAILABLE
    if not model.supports_market_totals:
        return model, RETRAIN
    return model, PRICED


def price_line(line: Mapping, bundle: Mapping[str, dict], load: ModelLoader, settings: MarketSettings, *,
               posterior: Callable[[], Posterior], stale: bool = False) -> dict:
    """Build the signal for one stored line revision from the forecasts paired with it.

    ``posterior`` supplies the bias estimate and is called only for a line that can be priced. A ``stale`` paired forecast keeps its point edge, but the line gets no probabilities and stays PASS.
    """
    value, late = line["line"], line["late"]
    signal: dict[str, Any] = {
        "line_id": line["line_id"], "fixture_id": line["fixture_id"], "status": NO_FORECAST,
        "forecast_id": None, "ensemble_model_version": None, "artifact_schema": None,
        "forecast_generated_at_utc": None, "ensemble_total": None, "edge_pts": None,
        "p_over": None, "p_under": None, "p_push": None, "ev_over": None, "ev_under": None,
        "side": None, "ev": None, "ev_robust": None, "min_odds": None, "fair_line": None, "fair_edge": None,
        "method": None, "bias": None, "shadow": None, "totals": dict.fromkeys(FIVE_MODELS), "model_range": None, "agree_count": None,
        "weighted_components": [], "component_p_over": dict.fromkeys(BASE_MEMBERS),
        "thresholds": settings.thresholds(), "computed_at_utc": line["recorded_at_utc"],
    }
    ensemble = bundle.get("ensemble")
    if ensemble is not None:
        total = float(ensemble["projected_total"])
        signal.update(
            forecast_id=ensemble["forecast_id"], ensemble_model_version=ensemble.get("ensemble_model_version"),
            forecast_generated_at_utc=ensemble["generated_at_utc"], ensemble_total=total, edge_pts=total - value,
            weighted_components=[name for name in COMPONENTS
                                 if abs(float((ensemble.get("ensemble_weights") or {}).get("total", {}).get(name) or 0))
                                 > TOLERANCE],
        )
        model, status = _priced_model(load, ensemble)
        if stale:
            status = STALE
        signal["status"] = status
        if model is not None:
            signal["artifact_schema"] = getattr(model, "schema", None)
        if status == PRICED:
            bias, residuals = posterior(), model.calibrations["ensemble"].residual_total
            odds = line["odds_over"], line["odds_under"]
            signal.update(robust_price(residuals, total, value, *odds, bias), method=METHOD, bias=bias.fields(),
                          shadow={"method": PREVIOUS_METHOD, **previous_price(residuals, total, value, *odds)})
            for name in COMPONENTS:
                component = bundle.get(name)
                if component is not None and name in model.calibrations:
                    signal["component_p_over"][name] = model.calibrations[name].total_probabilities(
                        float(component["projected_total"]), value)[0]
        else:
            # Without calibrated probabilities the side follows the point edge, for the PASS hypothesis only.
            signal["side"] = "OVER" if total >= value else "UNDER"
        totals = {name: (float(bundle[name]["projected_total"]) if name in bundle else None) for name in FIVE_MODELS}
        signal["totals"] = totals
        available = [item for item in totals.values() if item is not None]
        if len(available) == len(FIVE_MODELS):
            signal["model_range"] = max(available) - min(available)
        side = signal["side"]
        signal["agree_count"] = sum((item > value) if side == "OVER" else (item < value) for item in available)
    signal["tier"], signal["tier_reason"] = assign_tier(
        signal["ev_robust"], signal["model_range"], settings, late=late)
    if signal["shadow"]:
        shadow = signal["shadow"]
        shadow["tier"], shadow["tier_reason"] = assign_tier(shadow["ev"], signal["model_range"], settings, late=late)
    if signal["status"] == STALE and not late:
        signal["tier_reason"] = STALE
    return {**signal, "signal_id": fingerprint(signal)}


def _by_fixture(forecasts: Iterable[dict]) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for row in forecasts:
        grouped.setdefault(row["fixture_id"], []).append(row)
    return grouped


def same_meeting(row: Mapping, fixture: Mapping) -> bool:
    """Whether a stored entry was typed for the date and teams a game has now. A new date is a new entry."""
    return all(row[key] == fixture[key] for key in ("game_date", "home_team_id", "away_team_id"))


def counts_for(row: Mapping, known: Mapping) -> bool:
    """Whether an entry stored in time belongs to the game as ``known`` describes it: a final or the schedule.

    It was stored before both tipoffs, so a line typed after a game had begun does not count, whatever its tipoff was
    thought to be.
    """
    recorded = utc_datetime(row["recorded_at_utc"])
    return same_meeting(row, known) and recorded < min(
        utc_datetime(row["tipoff_utc"]), utc_datetime(known.get("tipoff_utc") or row["tipoff_utc"]))


def _latest_lines(lines: Iterable[dict]) -> dict[str, dict]:
    latest: dict[str, dict] = {}
    for row in lines:
        if row["fixture_id"] not in latest or row["revision"] > latest[row["fixture_id"]]["revision"]:
            latest[row["fixture_id"]] = row
    return latest


def plan_import(
    snapshot: LedgerSnapshot, entries: Iterable[Mapping], settings: MarketSettings, *,
    recorded_at: datetime, load: ModelLoader, active: str | None = None,
) -> tuple[list[dict], list[dict], MarketImport]:
    """Validate typed lines and return new revisions with their signals; existing rows never change.

    ``active`` is the ensemble that may price them (``model_registry.pricing_base``). A line for which only another
    ensemble has a forecast is an issue and is not stored: the next Daily Update issues the forecast and imports it.
    """
    stamp = utc_text(recorded_at)
    submitted = [row for row in entries if row.get("line") not in (None, "") or row.get("entry_error")]
    counts = Counter(row.get("fixture_id") for row in submitted)
    fixtures = {row["fixture_id"]: row for row in snapshot.fixtures}
    latest = _latest_lines(snapshot.market_lines)
    signals = {row["line_id"]: row for row in snapshot.market_signals}
    issued = _by_fixture(snapshot.forecasts)
    freshness = FreshnessIndex(snapshot)
    book = BiasBook(snapshot, min_games=settings.bias_min_games, level=settings.credible_level, freshness=freshness)
    report = MarketImport()
    lines, priced = [], []
    for entry in submitted:
        identifier = entry.get("fixture_id")
        try:
            if entry.get("entry_error"):
                raise ValueError(str(entry["entry_error"]))
            if counts[identifier] > 1:
                raise ValueError("Multiple market lines refer to this fixture")
            fixture = fixtures.get(identifier)
            if fixture is None:
                raise ValueError("Fixture ID is not in the schedule")
            if any(str(entry.get(key) or "").strip() != str(fixture[key]) for key in
                   ("game_date", "away_team_id", "home_team_id")):
                raise ValueError("Fixture date or teams differ from the verified schedule")
            value = market_line(entry["line"])
            if not fixture.get("tipoff_utc"):
                raise ValueError("Fixture has no verified tipoff")
            if fixture.get("fixture_state") in INACTIVE_STATES:
                raise ValueError("Fixture is postponed or canceled")
            tipoff = utc_datetime(fixture["tipoff_utc"])
            previous = latest.get(identifier)
            late = recorded_at >= tipoff
            # A line of another date, or one called late before the tipoff moved back, says nothing about this entry.
            known = previous is not None and same_meeting(previous, fixture) and (late or not previous["late"])
            same = known and previous["line"] == value
            stored = signals.get(previous["line_id"], {}) if same else {}
            reason = ("new" if not known else "changed" if not same
                      else unchanged_reason(stored.get("status"), stored.get("method"), PRICED))
            row = {
                **{key: fixture[key] for key in ("fixture_id", "game_date", "home_team_id", "away_team_id", "tipoff_utc")},
                "fixture_key": fixture_key(fixture), "line": value, "odds_over": settings.odds,
                "odds_under": settings.odds, "source": MANUAL_SOURCE,
                "revision": previous["revision"] + 1 if previous else 1, "recorded_at_utc": stamp, "late": late,
                "reason": reason,
                "notes": str(entry.get("notes") or "").strip()[:500],
            }
            row["line_id"] = fingerprint(row)
            bundle = paired_forecasts(issued.get(identifier, ()), fixture, recorded_at, active)
            if not bundle and not late and not (same and (reason is None or previous["late"])) \
                    and paired_forecasts(issued.get(identifier, ()), fixture, recorded_at):
                raise ValueError(update_first(active))
            signal = price_line(row, bundle, load, settings, posterior=lambda: book.posterior(ENSEMBLE),
                                stale=freshness.is_stale(bundle.get("ensemble")))
            if same:
                if reason is None or late or previous["late"] or signal["status"] != PRICED:
                    report.unchanged += 1
                    continue
                # The earlier revision keeps its own signal.
                report.repaired += reason == "repaired"
                report.repriced += reason == "repriced"
            lines.append(row)
            priced.append(signal)
            report.recorded += 1
        except (ValueError, KeyError, TypeError) as error:
            report.issues.append({
                "fixture_id": identifier, "row": entry.get("row"),
                "message": str(error) if isinstance(error, ValueError) else "Invalid fixture or line fields",
            })
    return lines, priced, report


def import_market_lines(
    ledger: Path, entries: Iterable[Mapping], settings: MarketSettings, *, load: ModelLoader,
    now: datetime | None = None, backup_dir: Path | None = None, active: str | None = None,
) -> tuple[LedgerSnapshot, MarketImport]:
    """Append new line revisions in one transaction, after every forecast already issued."""
    recorded_at = now or datetime.now(UTC)
    entries = list(entries)
    return append_market_records(
        ledger, lambda snapshot: plan_import(snapshot, entries, settings, recorded_at=recorded_at, load=load,
                                             active=active),
        now=recorded_at, backup_dir=backup_dir,
    )


AS_RECORDED = "As recorded"
EVALUATED = ("graded", "pending", "no_side")  # Kinds of the one revision per fixture that enters evaluation.
NOTES = {
    "graded": "Settled", "pending": "Awaiting final", "no_side": "No eligible ensemble forecast",
    "late": "Recorded at or after tipoff", "identity": "Fixture date, teams or tipoff changed",
}


@dataclass(frozen=True, slots=True)
class Settled:
    """Settlement view of one stored revision."""

    line: dict
    signal: dict
    kind: str
    final_total: int | None = None
    result: str | None = None
    profit: float | None = None
    superseded_by: int | None = None
    stale: bool = False  # The paired forecast used stale team box scores.

    @property
    def used(self) -> bool:
        """Graded and part of the headline metrics."""
        return self.kind == "graded" and not self.stale

    @property
    def note(self) -> str:
        if self.kind == "superseded":
            return f"Superseded by revision {self.superseded_by}"
        if self.kind == "no_side" and self.signal.get("status") not in (None, PRICED):
            return self.signal["status"]
        return f"{NOTES[self.kind]}. {STALE}: reported separately" if self.stale else NOTES[self.kind]


def _outcome(total: int, line: float, side: str, odds: float) -> tuple[str, float]:
    if total == line:
        return "PUSH", 0.0
    won = (total > line) == (side == "OVER")
    return ("WIN", odds - 1) if won else ("LOSS", -1.0)


def settle(snapshot: LedgerSnapshot) -> list[Settled]:
    """Grade the latest valid pre-tipoff revision per fixture against the journal's accepted final.

    Before the final the schedule decides which revisions are valid: those of the present date, stored before tipoff.
    """
    finals = {row["fixture_id"]: row for row in snapshot.results if row.get("tipoff_utc")}
    fixtures = {row["fixture_id"]: row for row in snapshot.fixtures}
    signals = {row["line_id"]: row for row in snapshot.market_signals}
    freshness = FreshnessIndex(snapshot)
    by_fixture: dict[str, list[dict]] = {}
    for row in snapshot.market_lines:
        by_fixture.setdefault(row["fixture_id"], []).append(row)
    settled = []
    for fixture_id, revisions in by_fixture.items():
        revisions.sort(key=lambda row: row["revision"])
        final = finals.get(fixture_id)
        known = final or fixtures.get(fixture_id)

        def valid(row: dict, known: dict | None = known) -> bool:
            return not row["late"] and (known is None or counts_for(row, known))

        chosen = next((row for row in reversed(revisions) if valid(row)), None)
        for row in revisions:
            signal = signals.get(row["line_id"], {})
            if row is not chosen:
                if row["late"]:
                    settled.append(Settled(row, signal, "late"))
                elif chosen is not None and chosen["revision"] > row["revision"]:
                    settled.append(Settled(row, signal, "superseded", superseded_by=chosen["revision"]))
                else:
                    settled.append(Settled(row, signal, "identity"))
                continue
            stale = signal.get("status") == STALE or freshness.is_stale_id(signal.get("forecast_id"))
            if not signal.get("side"):
                settled.append(Settled(row, signal, "no_side", stale=stale))
            elif final is None:
                settled.append(Settled(row, signal, "pending", stale=stale))
            else:
                total = int(final["home_score"]) + int(final["away_score"])
                odds = row["odds_over"] if signal["side"] == "OVER" else row["odds_under"]
                result, profit = _outcome(total, row["line"], signal["side"], odds)
                settled.append(Settled(row, signal, "graded", total, result, profit, stale=stale))
    return settled


def _segment(tier: str | None) -> tuple[str, ...]:
    return ("All lines", tier or "PASS", *(("A+B",) if tier in ("A", "B") else ()))


def wilson_interval(successes: int, trials: int, z: float = 1.959963984540054) -> tuple[float | None, float | None]:
    if trials == 0:
        return None, None
    rate = successes / trials
    denominator = 1 + z * z / trials
    center = (rate + z * z / (2 * trials)) / denominator
    half = z * math.sqrt(rate * (1 - rate) / trials + z * z / (4 * trials * trials)) / denominator
    return max(0.0, center - half), min(1.0, center + half)


def _conditional_over(signal: Mapping) -> float | None:
    if signal.get("p_over") is None:
        return None
    return signal["p_over"] / (signal["p_over"] + signal["p_under"])


def _errors(values: list[float]) -> tuple[float | None, float | None, float | None]:
    if not values:
        return None, None, None
    return (sum(abs(item) for item in values) / len(values),
            math.sqrt(sum(item * item for item in values) / len(values)), sum(values) / len(values))


def _metrics(rows: list[Settled]) -> dict:
    wins = sum(row.result == "WIN" for row in rows)
    losses = sum(row.result == "LOSS" for row in rows)
    decided = wins + losses
    low, high = wilson_interval(wins, decided)
    profit = sum(row.profit for row in rows)
    points = [row for row in rows if row.signal.get("ensemble_total") is not None]
    ensemble = _errors([row.final_total - row.signal["ensemble_total"] for row in points])
    market = _errors([row.final_total - row.line["line"] for row in points])
    probabilities = [(_conditional_over(row.signal), row.final_total > row.line["line"]) for row in rows
                     if row.signal.get("p_over") is not None and row.result != "PUSH"]
    metrics = {
        "settled": len(rows), "wins": wins, "losses": losses, "pushes": len(rows) - decided,
        "hit_rate": wins / decided if decided else None, "hit_rate_low95": low, "hit_rate_high95": high,
        "profit_units": profit, "roi": profit / decided if decided else None,
        "mean_odds": sum((row.line["odds_over"] if row.signal["side"] == "OVER" else row.line["odds_under"])
                         for row in rows) / len(rows) if rows else None,
        "point_games": len(points),
        "ensemble_total_mae": ensemble[0], "ensemble_total_rmse": ensemble[1], "ensemble_mean_error": ensemble[2],
        "line_total_mae": market[0], "line_total_rmse": market[1], "line_mean_error": market[2],
        "probability_games": len(probabilities),
    }
    if probabilities:
        clipped = [(min(max(p, 1e-12), 1 - 1e-12), over) for p, over in probabilities]
        metrics.update(
            brier_over=sum((p - over) ** 2 for p, over in clipped) / len(clipped), brier_baseline=0.25,
            log_loss_over=-sum(math.log(p if over else 1 - p) for p, over in clipped) / len(clipped),
            log_loss_baseline=math.log(2),
        )
    return metrics


def _note(settled: int, window: int | None) -> str:
    notes = []
    if settled < SMALL_SAMPLE:
        notes.append(f"Small sample: {settled} settled")
    if settled < CALIBRATION_MINIMUM:
        notes.append(f"Calibration shown from {CALIBRATION_MINIMUM} settled")
    if window is not None and settled < window:
        notes.append(f"Window not yet full ({settled}/{window})")
    return ". ".join(notes)


def evaluation_rows(settled: list[Settled], *, as_of: datetime) -> list[dict]:
    """Cumulative and rolling metrics per tier, with every count shown and small samples marked.

    Rows with method As recorded grade each line with the method it was priced with. The rows of the two named
    methods grade both on the same lines: the fresh ones whose signal stores both.

    Rows with data status Fresh are the headline. Lines paired with a stale forecast are left out of them, counted in
    ``stale_excluded`` and, when there are any, summarized in cumulative rows of their own.
    """
    stamp = utc_text(as_of)
    every = [row for row in settled if row.kind in EVALUATED]
    chosen, stale = [row for row in every if not row.stale], [row for row in every if row.stale]
    evaluated = {row.line["fixture_id"] for row in every}
    excluded = {row.line["fixture_id"] for row in settled} - evaluated
    # A fixture with only late revisions is late; any other fixture without a valid revision changed identity.
    late = {fixture for fixture in excluded
            if all(row.line["late"] for row in settled if row.line["fixture_id"] == fixture)}
    identity = excluded - late
    output = []
    for segment in SEGMENTS:
        base, graded = _cumulative(chosen, segment)
        output.append({
            "data_status": FRESH_DATA, "method": AS_RECORDED, **base, "late_excluded": len(late) if segment == "All lines" else None,
            "identity_excluded": len(identity) if segment == "All lines" else None,
            "stale_excluded": sum(segment in _segment(row.signal.get("tier")) for row in stale), "as_of_utc": stamp,
        })
        for window in ROLLING_WINDOWS:
            recent = graded[-window:]
            output.append({"data_status": FRESH_DATA, "method": AS_RECORDED, "window": f"last_{window}",
                           "segment": segment,
                           **_metrics(recent), "sample_note": _note(len(recent), window), "as_of_utc": stamp})
    if stale:
        output.extend({"data_status": STALE_DATA, "method": AS_RECORDED, **_cumulative(stale, segment)[0], "as_of_utc": stamp}
                      for segment in SEGMENTS)
    both = [row for row in chosen if row.signal.get("shadow")]
    for method in (METHOD, PREVIOUS_METHOD) if both else ():
        rows = [_graded_by(row, method) for row in both]
        output.extend({"data_status": FRESH_DATA, "method": METHOD_LABELS[method], **_cumulative(rows, segment)[0],
                       "as_of_utc": stamp} for segment in SEGMENTS)
    return output


def _graded_by(item: Settled, method: str) -> Settled:
    """The same line graded with the side and tier of one of its two stored methods."""
    signal = by_method(item.signal, method)
    if item.kind != "graded":
        return replace(item, signal=signal)
    odds = item.line["odds_over"] if signal["side"] == "OVER" else item.line["odds_under"]
    result, profit = _outcome(item.final_total, item.line["line"], signal["side"], odds)
    return replace(item, signal=signal, result=result, profit=profit)


def _cumulative(rows: list[Settled], segment: str) -> tuple[dict, list[Settled]]:
    """The all-games row of one segment and its graded lines in tipoff order."""
    members = [row for row in rows if segment in _segment(row.signal.get("tier"))]
    graded = sorted((row for row in members if row.kind == "graded"),
                    key=lambda row: (utc_datetime(row.line["tipoff_utc"]), row.line["fixture_id"]))
    return {"window": "all", "segment": segment, "lines": len(members),
            "pending": sum(row.kind == "pending" for row in members),
            "no_forecast": sum(row.kind == "no_side" for row in members), **_metrics(graded),
            "sample_note": _note(len(graded), None)}, graded


def calibration_rows(settled: list[Settled], *, as_of: datetime) -> list[dict]:
    rows = [row for row in settled if row.used]
    if len(rows) < CALIBRATION_MINIMUM:
        return []
    pairs = [(_conditional_over(row.signal), row.final_total > row.line["line"]) for row in rows
             if row.signal.get("p_over") is not None and row.result != "PUSH"]
    output = []
    for index in range(CALIBRATION_BINS):
        low, high = index / CALIBRATION_BINS, (index + 1) / CALIBRATION_BINS
        members = [(p, over) for p, over in pairs
                   if low <= p < high or (index == CALIBRATION_BINS - 1 and p == 1)]
        output.append({
            "bin": index + 1, "bin_low": low, "bin_high": high, "games": len(members),
            "mean_p_over": sum(p for p, _ in members) / len(members) if members else None,
            "observed_over_rate": sum(over for _, over in members) / len(members) if members else None,
            "as_of_utc": utc_text(as_of),
        })
    return output


def _signal_fields(signal: Mapping) -> dict:
    return {
        "status": signal.get("status"), "forecast_issued_pl": _poland(signal.get("forecast_generated_at_utc")),
        "ensemble_model_version": signal.get("ensemble_model_version"), "artifact_schema": signal.get("artifact_schema"),
        "ensemble_total": signal.get("ensemble_total"), "edge": signal.get("edge_pts"), "p_over": signal.get("p_over"),
        "p_under": signal.get("p_under"), "p_push": signal.get("p_push"), "side": signal.get("side"),
        "ev": signal.get("ev"), "min_odds": signal.get("min_odds"), "fair_line": signal.get("fair_line"),
        "model_range": signal.get("model_range"), "agree_count": signal.get("agree_count"),
        "tier": signal.get("tier"), "tier_reason": signal.get("tier_reason"), **bias_fields(signal),
    }


def bias_fields(signal: Mapping) -> dict:
    """The bias estimate, the robust EV and the shadow result of a signal, for display."""
    bias, shadow = signal.get("bias") or {}, signal.get("shadow") or {}
    method = signal.get("method") or (PREVIOUS_METHOD if signal.get("status") == PRICED else None)
    return {
        "ev_robust": signal.get("ev_robust"), "fair_edge": signal.get("fair_edge"), "bias": bias.get("b_hat"),
        "bias_s": bias.get("s"), "bias_low": bias.get("low"), "bias_high": bias.get("high"), "bias_tau": bias.get("tau"),
        "bias_note": bias.get("note"), "method": METHOD_LABELS.get(method or ""),
        "shadow_method": METHOD_LABELS.get(shadow.get("method") or ""), "shadow_side": shadow.get("side"),
        "shadow_ev": shadow.get("ev"), "shadow_tier": shadow.get("tier"),
    }


def journal_rows(settled: list[Settled]) -> list[dict]:
    """Every stored revision, newest first, with its frozen signal and settlement."""
    rows = []
    for item in settled:
        line = item.line
        rows.append({
            **{key: line[key] for key in ("fixture_id", "game_date", "away_team_id", "home_team_id", "revision",
                                          "reason", "line", "odds_over", "odds_under", "notes", "line_id")},
            "tipoff_pl": _poland(line["tipoff_utc"]), "recorded_pl": _poland(line["recorded_at_utc"]),
            "late": "Yes" if line["late"] else "No",
            **_signal_fields(item.signal), "final_total": item.final_total, "result": item.result,
            "profit": item.profit, "used_in_evaluation": "Yes" if item.used else "No", "evaluation_note": item.note,
        })
    return sorted(rows, key=lambda row: (row["recorded_pl"], row["fixture_id"], row["revision"]), reverse=True)


def _display(settled: list[Settled]) -> dict[str, Settled]:
    """Show the revision that enters evaluation when there is one, otherwise the newest stored revision."""
    shown: dict[str, Settled] = {}
    for item in settled:
        fixture_id = item.line["fixture_id"]
        current = shown.get(fixture_id)
        rank = (item.kind in EVALUATED, item.line["revision"])
        if current is None or rank > (current.kind in EVALUATED, current.line["revision"]):
            shown[fixture_id] = item
    return shown


def daily_market_fields(snapshot: LedgerSnapshot, rows: Mapping[str, Mapping] | None = None) -> dict[str, dict]:
    """Columns appended to the Daily Ensemble Forecasts export, keyed by fixture ID.

    A line is shown beside the date it was typed for: that of the exported row, or of the schedule without ``rows``.
    """
    fields: dict[str, dict] = {}
    if not getattr(snapshot, "market_lines", None):
        return fields
    rows = {row["fixture_id"]: row for row in snapshot.fixtures} if rows is None else rows
    for fixture_id, item in _display(settle(snapshot)).items():
        signal, line = item.signal, item.line
        if fixture_id in rows and not same_meeting(line, rows[fixture_id]):
            continue
        side = signal.get("side")
        components, bias = signal.get("component_p_over") or {}, bias_fields(signal)
        fields[fixture_id] = {
            "market_line": line["line"], "market_recorded_pl": _poland(line["recorded_at_utc"]),
            "market_odds": line["odds_under"] if side == "UNDER" else line["odds_over"],
            "market_edge": signal.get("edge_pts"), "market_p_over": signal.get("p_over"),
            "market_p_under": signal.get("p_under"), "market_p_push": signal.get("p_push"), "market_side": side,
            "market_ev": signal.get("ev"), "market_min_odds": signal.get("min_odds"),
            "market_fair_line": signal.get("fair_line"), "market_model_range": signal.get("model_range"),
            "market_agree": signal.get("agree_count"), "market_tier": signal.get("tier"),
            "market_tier_reason": signal.get("tier_reason"), "market_result": item.result,
            "market_status": "Late line" if line["late"] else signal.get("status"),
            "market_paired_issued_pl": _poland(signal.get("forecast_generated_at_utc")),
            "market_weighted_components": ", ".join(signal.get("weighted_components") or []),
            "market_component_p_over": ", ".join(f"{name} {value:.1%}" for name, value in components.items()
                                                 if value is not None),
            "market_revision": line["revision"],
            **{f"market_{name}": bias[name] for name in ("ev_robust", "fair_edge", "bias", "bias_s", "bias_note",
                                                         "method")},
        }
    return fields


def fixture_rows(snapshot: LedgerSnapshot, *, now: datetime) -> list[dict]:
    """Fixtures of the listed NBA dates with the stored line, used to pre-fill the Market Lines sheet."""
    shown, latest = _display(settle(snapshot)), _latest_lines(snapshot.market_lines)
    candidates = [fixture for fixture in snapshot.fixtures if fixture.get("tipoff_utc")]
    dates = input_dates(now)
    output = []
    for fixture in candidates:
        if nba_date(fixture) not in dates:
            continue
        tipoff = fixture["tipoff_utc"]
        item = shown.get(fixture["fixture_id"])
        if item is not None and not same_meeting(item.line, fixture):
            item = None  # The line of another date: this one needs its own.
        if item is None:
            status = "No line stored"
        elif item.line["late"]:
            status = f"Late line stored (r{item.line['revision']})"
        else:
            status = f"Stored r{item.line['revision']}: {item.signal.get('tier') or 'PASS'}"
            if item.result:
                status += f", {item.result}"
            newest = latest[fixture["fixture_id"]]
            if newest["late"] and same_meeting(newest, fixture):
                status += f"; line {newest['line']:g} came after tipoff (r{newest['revision']}) and does not count"
        output.append({
            **{key: fixture.get(key) for key in ("fixture_id", "game_date", "away_team_id", "home_team_id",
                                                 "tipoff_utc", "fixture_state")},
            "tipoff_pl": _poland(tipoff), "stored_line": item.line["line"] if item else None,
            "revision": item.line["revision"] if item else None, "tier": item.signal.get("tier") if item else None,
            "status": status,
        })
    return sorted(output, key=lambda row: (row["tipoff_utc"], row["fixture_id"]))


def _round_half(value: float) -> float:
    return math.floor(value * 2 + 0.5) / 2


def ladder_rows(snapshot: LedgerSnapshot, *, now: datetime, load: ModelLoader,
                settings: MarketSettings = MarketSettings(), active: str | None = None) -> list[dict]:
    """Alternative lines around the fair line of each upcoming fixture, priced with the forecast that would price a new
    line. Display only, never graded."""
    latest = {fixture_id: item.line for fixture_id, item in _display(settle(snapshot)).items()}
    issued = _by_fixture(snapshot.forecasts)
    freshness = FreshnessIndex(snapshot)
    book = BiasBook(snapshot, min_games=settings.bias_min_games, level=settings.credible_level, freshness=freshness)
    output = []
    for fixture in snapshot.fixtures:
        tipoff = fixture.get("tipoff_utc")
        if not tipoff or utc_datetime(tipoff) <= now or fixture.get("fixture_state") in INACTIVE_STATES:
            continue
        bundle = paired_forecasts(issued.get(fixture["fixture_id"], ()), fixture, now + timedelta(microseconds=1),
                                  active)
        ensemble = bundle.get("ensemble")
        if ensemble is None or freshness.is_stale(ensemble):
            continue
        model, status = _priced_model(load, ensemble)
        if status != PRICED:
            continue
        residuals, bias = model.calibrations["ensemble"].residual_total, book.posterior(ENSEMBLE)
        total = float(ensemble["projected_total"])
        fair = mixture_fair_line(residuals, total, bias)
        center = _round_half(fair)
        stored = latest.get(fixture["fixture_id"])
        entered = stored["line"] if stored is not None and same_meeting(stored, fixture) else None
        for offset in LADDER_OFFSETS:
            line = center + offset
            if line <= 0:
                continue
            p_over, p_under, p_push = mixture_probabilities(residuals, total, line, bias)
            output.append({
                **{key: fixture[key] for key in ("fixture_id", "game_date", "away_team_id", "home_team_id")},
                "offset": offset, "line": line, "p_over": p_over, "p_under": p_under, "p_push": p_push,
                "min_odds_over": minimum_odds(p_over, p_push), "min_odds_under": minimum_odds(p_under, p_push),
                "fair_line": fair, "market_line": entered,
                "ensemble_model_version": ensemble.get("ensemble_model_version"),
                "forecast_issued_pl": _poland(ensemble["generated_at_utc"]),
            })
    return output


class T2Pricer:
    """Price stored lines with T2 at export time, from the stored line, the stored ensemble total and the
    calibration residuals of the ensemble version that priced it. Nothing is written to the journal.

    With ``hashes`` (forecast ID to the stored ``model_parameters_sha256``), an artifact whose parameters differ from
    the paired forecast's is unavailable, as for the stored price."""

    def __init__(self, load: ModelLoader, current: ShrinkSetting | None = None,
                 hashes: Mapping[str, str | None] | None = None) -> None:
        self.load, self.setting, self.hashes = load, current or setting(), hashes
        self._residuals: dict[tuple, Any] = {}

    def residuals(self, version: str | None, expected: str | None = None) -> Any:
        key = version, expected
        if key not in self._residuals:
            try:
                model = self.load(version)
                values = model.calibrations["ensemble"].residual_total
                if self.hashes is not None and getattr(model, "parameters_sha256", None) != expected:
                    values = None
                elif values is not None and len(values) == 0:
                    values = None
                self._residuals[key] = values
            except (OSError, ValueError, KeyError, AttributeError, TypeError):
                self._residuals[key] = None
        return self._residuals[key]

    def price(self, line: Mapping, signal: Mapping, main_line: float | None = None,
              value: float | None = None) -> tuple[str, dict | None]:
        """The T2 status and price of a stored line, or of ``value`` around the stored line as main line.

        Only lines the stored method priced get a T2 price, so both are scored on the same lines.
        """
        if signal.get("status") != PRICED or signal.get("p_over") is None or signal.get("ensemble_total") is None:
            return signal.get("status") or NO_FORECAST, None
        expected = self.hashes.get(signal.get("forecast_id")) if self.hashes is not None else None
        residuals = self.residuals(signal.get("ensemble_model_version"), expected)
        if residuals is None:
            return ARTIFACT_UNAVAILABLE, None
        price = shrink_price(residuals, float(signal["ensemble_total"]), line["line"] if value is None else value,
                             self.setting.w, main_line)
        return PRICED, {**price, "method": self.setting.label,
                        "refit_note": self.setting.refit_note(season_of(line["game_date"]))}


def _over_under(item: Settled) -> str | None:
    if item.final_total is None:
        return None
    line = item.line["line"]
    return "PUSH" if item.final_total == line else "OVER" if item.final_total > line else "UNDER"


def t2_rows(settled: list[Settled], pricer: T2Pricer) -> list[dict]:
    """Every stored revision with its T2 price; ``shown`` marks the revision the app displays for the fixture."""
    shown = {id(item) for item in _display(settled).values()}
    rows = []
    for item in settled:
        line, signal = item.line, item.signal
        status, price = pricer.price(line, signal)
        rows.append({
            **{key: line[key] for key in ("fixture_id", "game_date", "away_team_id", "home_team_id", "revision",
                                          "line_id", "line")},
            "tipoff_pl": _poland(line["tipoff_utc"]), "shown": "Yes" if id(item) in shown else "No",
            "t2_status": status, "ensemble_model_version": signal.get("ensemble_model_version"),
            "forecast_issued_pl": _poland(signal.get("forecast_generated_at_utc")),
            "ensemble_total": signal.get("ensemble_total"), **(price or {}),
            "final_total": item.final_total, "outcome": _over_under(item),
        })
    return sorted(rows, key=lambda row: (row["tipoff_pl"] or "", row["fixture_id"], row["revision"]), reverse=True)


def _scores(pairs: list[tuple[float, bool]]) -> tuple[float, float]:
    clipped = [(min(max(p, 1e-12), 1 - 1e-12), over) for p, over in pairs]
    return (sum((p - over) ** 2 for p, over in clipped) / len(clipped),
            -sum(math.log(p if over else 1 - p) for p, over in clipped) / len(clipped))


def _sample_note(lines: int, window: int | None) -> str:
    notes = [f"Small sample: {lines} lines"] if lines < SMALL_SAMPLE else []
    if window is not None and lines < window:
        notes.append(f"Window not yet full ({lines}/{window})")
    return ". ".join(notes)


def t2_evaluation_rows(settled: list[Settled], pricer: T2Pricer, *, as_of: datetime) -> list[dict]:
    """Brier score and log loss of the stored price and of T2 on the same fresh settled lines, beside a coin flip.

    The lines are those of the As recorded All lines row of the market evaluation that have both prices; pushes are
    left out and P(over) is taken given no push, as there. Descriptive only: no decision follows from it.
    """
    stamp = utc_text(as_of)
    _, graded = _cumulative([row for row in settled if row.kind in EVALUATED and not row.stale], "All lines")
    scored = []
    for item in graded:
        if item.signal.get("p_over") is None or item.result == "PUSH":
            continue
        _, price = pricer.price(item.line, item.signal)
        if price is not None:
            over = item.final_total > item.line["line"]
            scored.append((_conditional_over(item.signal), price["p_over"] / (price["p_over"] + price["p_under"]),
                           over))
    output = []
    for window in (None, *ROLLING_WINDOWS):
        rows = scored if window is None else scored[-window:]
        record = {"data_status": FRESH_DATA, "window": "all" if window is None else f"last_{window}",
                  "probability_games": len(rows), "sample_note": _sample_note(len(rows), window), "as_of_utc": stamp}
        if rows:
            t0, t2 = _scores([(p, over) for p, _, over in rows]), _scores([(p, over) for _, p, over in rows])
            record.update(t0_brier_over=t0[0], t2_brier_over=t2[0], brier_baseline=0.25, t0_log_loss_over=t0[1],
                          t2_log_loss_over=t2[1], log_loss_baseline=math.log(2))
        output.append(record)
    return output


def t2_ladder_rows(snapshot: LedgerSnapshot, settled: list[Settled], pricer: T2Pricer, *,
                   now: datetime) -> list[dict]:
    """T2 alternative lines around the stored main line of each upcoming fixture. Display only, never graded.

    A fixture without a stored line keeps only the model ladder (market_ladder.csv), which the app marks unproven.
    """
    shown = _display(settled)
    output = []
    for fixture in snapshot.fixtures:
        tipoff = fixture.get("tipoff_utc")
        item = shown.get(fixture["fixture_id"])
        if (not tipoff or utc_datetime(tipoff) <= now or fixture.get("fixture_state") in INACTIVE_STATES
                or item is None or item.line["late"] or item.kind == "identity"):
            continue
        main = item.line["line"]
        for offset in LADDER_OFFSETS:
            value = main + offset
            if value <= 0:
                continue
            status, price = pricer.price(item.line, item.signal, main_line=main, value=value)
            if price is None:
                break
            output.append({
                **{key: fixture[key] for key in ("fixture_id", "game_date", "away_team_id", "home_team_id")},
                "offset": offset, "line": value, **{key: price[key] for key in (
                    "p_over", "p_under", "p_push", "fair_odds_over", "fair_odds_under", "fair_line", "w",
                    "refit_note")},
                "main_line": main, "revision": item.line["revision"],
                "ensemble_model_version": item.signal.get("ensemble_model_version"),
                "forecast_issued_pl": _poland(item.signal.get("forecast_generated_at_utc")),
            })
    return output


def write_t2_views(output: Path, snapshot: LedgerSnapshot, settled: list[Settled], *, now: datetime,
                   load: ModelLoader) -> None:
    hashes = {row["forecast_id"]: row.get("model_parameters_sha256") for row in snapshot.forecasts
              if row.get("forecast_id")}
    pricer = T2Pricer(load, hashes=hashes)
    write_csv(output / T2_FILE, T2_COLUMNS, t2_rows(settled, pricer))
    write_csv(output / T2_EVALUATION_FILE, T2_EVALUATION_COLUMNS, t2_evaluation_rows(settled, pricer, as_of=now))
    write_csv(output / LADDER_T2_FILE, LADDER_T2_COLUMNS, t2_ladder_rows(snapshot, settled, pricer, now=now))


def write_market_views(output: Path, snapshot: LedgerSnapshot, *, now: datetime, load: ModelLoader,
                       settings: MarketSettings = MarketSettings(), active: str | None = None,
                       start: date | None = None) -> dict:
    """Write the market exports, with the closing-line views, and return the counts shown on the Control Panel."""
    from .closing_lines import write_clv_views
    from .promised import write_promised

    settled = settle(snapshot)
    write_csv(output / JOURNAL_FILE, JOURNAL_COLUMNS, journal_rows(settled))
    write_csv(output / EVALUATION_FILE, EVALUATION_COLUMNS, evaluation_rows(settled, as_of=now))
    write_csv(output / CALIBRATION_FILE, CALIBRATION_COLUMNS, calibration_rows(settled, as_of=now))
    write_csv(output / FIXTURES_FILE, FIXTURE_COLUMNS, fixture_rows(snapshot, now=now))
    write_csv(output / LADDER_FILE, LADDER_COLUMNS, ladder_rows(snapshot, now=now, load=load, settings=settings,
                                                                active=active))
    clv = write_clv_views(output, snapshot, now=now, start=start)
    write_promised(output, snapshot, now=now)
    try:
        write_t2_views(output, snapshot, settled, now=now, load=load)
    except (ValueError, KeyError, TypeError, ArithmeticError) as error:
        # The T2 price is display only: an error leaves its files empty and never blocks the other exports.
        for name, columns in ((T2_FILE, T2_COLUMNS), (T2_EVALUATION_FILE, T2_EVALUATION_COLUMNS),
                              (LADDER_T2_FILE, LADDER_T2_COLUMNS)):
            write_csv(output / name, columns, [])
        clv = {**clv, "t2_error": f"The T2 prices were not exported. {error}"}
    return {
        **clv, "market_lines_stored": len(snapshot.market_lines),
        "settled_market_lines": sum(item.used for item in settled),
        "stale_market_lines": sum(item.stale for item in settled),
    }


def market_step(data_dir: Path, output: Path, market: Mapping | None, *, now: datetime | None = None,
                backup_dir: Path | None = None) -> dict:
    """Import typed closing lines and, when the saved settings are valid, typed lines; then refresh the exports.

    ``market`` holds either ``settings`` and ``entries`` or an ``error`` from validating the Control Panel, and may
    hold ``closing``: the closing lines typed in the app, imported first and also when the settings are invalid.
    ``None`` means the workbook has no Market Lines sheet: nothing is imported and the issue list of the latest
    import is kept, but the exports derived from the journal are still rewritten, so they never go stale.
    """
    from .closing_lines import ClosingImport, import_closing_lines
    from .forecast_ledger import read_snapshot
    from .model_registry import pricing_base

    moment = now or datetime.now(UTC)
    active = pricing_base(data_dir, moment.astimezone(LEAGUE_ZONE).date(), as_of=moment)
    ledger = output / "forecast_ledger.sqlite3"
    load = registry_loader(data_dir)
    report = MarketImport()
    settings = (market or {}).get("settings") or MarketSettings()
    if market is None:
        counts = write_market_views(output, read_snapshot(ledger, now=moment), now=moment, load=load, active=active,
                                    start=counted_from(data_dir))
        return {"market_lines_recorded": 0, "market_lines_repaired": 0, "market_lines_repriced": 0, **counts}
    closing = ClosingImport()
    if market.get("closing"):
        _, closing = import_closing_lines(ledger, market["closing"], now=moment, backup_dir=backup_dir)
    if market.get("error"):
        report.issues.append({"fixture_id": "", "row": "", "message": market["error"]})
        snapshot = read_snapshot(ledger, now=moment)
    else:
        snapshot, report = import_market_lines(ledger, market.get("entries", ()), market["settings"], load=load,
                                               now=moment, backup_dir=backup_dir, active=active)
    write_csv(output / ISSUES_FILE, ISSUE_COLUMNS,
              [{**row, "as_of_utc": utc_text(moment)} for row in (*report.issues, *closing.issues)])
    counts = write_market_views(output, snapshot, now=moment, load=load, settings=settings, active=active,
                                start=counted_from(data_dir))
    return {"market_lines_recorded": report.recorded, "market_lines_repaired": report.repaired,
            "market_lines_repriced": report.repriced, "market_line_issues": len(report.issues),
            "closing_lines_recorded": closing.recorded, "closing_line_issues": len(closing.issues), **counts}


def counted_from(data_dir: Path) -> date | None:
    """The first NBA date whose closing lines are read, once the automatic step was switched on (docs/METHODOLOGY.md)."""
    from .market_store import read_or_empty, store_path
    from .odds_step import start_date

    return start_date(read_or_empty(store_path(data_dir)))


def registry_loader(data_dir: Path) -> ModelLoader:
    """Load each registered ensemble version at most once per run, with checksum verification."""
    from .model_registry import load_ensemble_version

    cache: dict[str, Any] = {}

    def load(version: str) -> Any:
        if version not in cache:
            try:
                cache[version] = load_ensemble_version(data_dir, version)
            except (OSError, ValueError) as error:
                cache[version] = error
        if isinstance(cache[version], Exception):
            raise cache[version]
        return cache[version]

    return load
