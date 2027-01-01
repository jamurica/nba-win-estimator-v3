"""First-quarter forecasts, manual absence flags and Q1 lines: issue, price, settle and evaluate prospectively.

B0 is the league Q1 share times the full-game points of the same issuance. B0+offsets adds the operational
model's bucket offsets for the user's missing-core flags; a blank flag counts as zero and is reported as
unconfirmed. The Challenger is a standalone Ridge issued at the same time: its own forecast with both buckets at
0, plus additive bucket effects for the same flags. Every typed change is stored as an immutable input revision
with the import time, the default odds and the thresholds in force, and re-issues B0+offsets and the Challenger
with the new flags. Its signal prices each entered line with the active Q1 model: for B0 (the default) B0+offsets
when both flags are entered, otherwise B0; for a promoted Challenger its own forecast. The price uses the shape of
the model's residuals and an uncertain bias (see bias_pricing); the previous method is stored beside it for
comparison. Tiers are hypotheses to measure.

An uncertain core player opens other flags for the game (see player_status). The forecast and side stay those of the
main case, where he plays; the robust EV becomes the lowest of that side over the possible cases, and the tier follows
it. A player who may play his first game after a long absence caps every line at PASS and changes no number, unless he
averaged less than 24 minutes before it: then he is only a note.
"""

import math
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .bias_pricing import (
    CASES_METHOD,
    CREDIBLE_LEVEL,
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
    q1_family,
    robust_price,
    robust_value,
    unchanged_reason,
)
from .current_data import INACTIVE_STATES, utc_datetime
from .forecast_ledger import (
    FIXTURE_KEYS,
    LedgerSnapshot,
    Q1Records,
    append_q1_records,
    fingerprint,
    fixture_key,
    latest_q1_results,
    q1_of_another_final,
    q1_outcomes,
    utc_text,
    write_csv,
)
from .freshness import (
    FRESH_DATA,
    STALE,
    STALE_DATA,
    FreshnessIndex,
    carried,
)
from .player_status import (
    EVALUATION_COLUMNS,
    EVALUATION_FILE,
    RECORD_COLUMNS,
    RECORD_FILE,
    LineupCase,
    case_players,
    deciding_names,
    evaluation_rows,
    kept_players,
    lineup_cases,
    recalled,
    record_rows,
    refreshed,
    return_notes,
    return_text,
    same_cases,
    shifts,
    status_rows,
    stored_players,
    uncertain_names,
    withdrawn,
)
from .q1_operational import BUCKET_LABELS, Q1Model, bucket_value

if TYPE_CHECKING:
    from .q1_challenger import Q1Challenger
from .v41_market import (
    AS_RECORDED,
    SMALL_SAMPLE,
    TOLERANCE,
    _errors,
    _poland,
    _round_half,
    bias_fields,
    counts_for,
    input_dates,
    nba_date,
    same_meeting,
    update_first,
    wilson_interval,
)

MARKETS = ("total", "home", "away")
MARKET_LABELS = {"total": "Q1 total", "home": "Home Q1", "away": "Away Q1"}
LINE_LIMITS = {"total": (30.0, 90.0), "home": (10.0, 50.0), "away": (10.0, 50.0)}
CONFIRMED, PARTIAL, UNCONFIRMED = "confirmed", "partial", "unconfirmed"
FLAG_GROUPS = ("All", "0/0", "Any absence", "Unconfirmed")
MARKET_GROUPS = ("All", "Total", "Team")
TIER_SEGMENTS = ("All lines", "A", "B", "A+B", "PASS")
WINDOWS = (None, 30, 100, 300)
POINT_TARGETS = ("total", "team", "home", "away")
LADDER_OFFSETS = (-3, -2, -1, 0, 1, 2, 3)
PRICED = "Priced"
NO_FORECAST = "No eligible Q1 forecast"
MODEL_UNAVAILABLE = "Q1 model unavailable"
LATE = "Recorded at or after tipoff"
MANUAL_SOURCE = "manual"
ACTIVE_B0 = "B0"
RIDGE = "ridge"
STANDALONE = "standalone"
MODEL_LABELS = {"b0_offsets": "B0+offsets", RIDGE: "Challenger"}

BIAS_COLUMNS = ("ev_robust", "fair_edge", "bias", "bias_s")
SHADOW_COLUMNS = ("shadow_side", "shadow_ev", "shadow_tier")
FORECAST_FILE = "q1_forecasts.csv"
FORECAST_COLUMNS = (
    "row_type", "game_date", "fixture_id", "matchup", "away_team_id", "home_team_id", "tipoff_utc", "tipoff_pl",
    "source", "base_model_version", "q1_model_version", "league_q1_share", "b0_home", "b0_away", "b0_total",
    "offsets_home", "offsets_away", "offsets_total", "home_missing", "away_missing", "flag_status",
    "input_revision", "priced_variant", "signal_status",
    *(f"{market}_{name}" for market in MARKETS
      for name in ("line", "edge", "p_over", "p_push", "side", "ev", "min_odds", "fair_line", "tier", "result")),
    "actual_home_q1", "actual_away_q1", "actual_total_q1", "q1_result_status", "forecast_issued_pl",
    "active_q1_model", "challenger_model_version", "challenger_home", "challenger_away", "challenger_total",
    *(f"challenger_{market}_edge" for market in MARKETS), "challenger_flag_status", "challenger_issued_pl", "message",
    *(f"{market}_{name}" for market in MARKETS for name in BIAS_COLUMNS), "bias_note", "pricing_method",
    "uncertain_players", "returning_players", *(f"{market}_tier_reason" for market in MARKETS),
)
FIXTURES_FILE = "q1_fixtures.csv"
FIXTURE_COLUMNS = (
    "fixture_id", "game_date", "away_team_id", "home_team_id", "tipoff_utc", "tipoff_pl", "fixture_state",
    "stored_home_missing", "stored_away_missing", "stored_total_line", "stored_home_line", "stored_away_line",
    "revision", "status", "home_core_players", "away_core_players",
)
ISSUES_FILE = "q1_issues.csv"
ISSUE_COLUMNS = ("fixture_id", "row", "message", "as_of_utc")
JOURNAL_FILE = "q1_journal.csv"
JOURNAL_COLUMNS = (
    "fixture_id", "game_date", "away_team_id", "home_team_id", "tipoff_pl", "revision", "recorded_pl", "reason",
    "late", "home_missing", "away_missing", "flag_status", "odds", "status", "priced_variant", "source",
    "base_model_version", "q1_model_version", "forecast_issued_pl", "b0_total", "offsets_total",
    *(f"{market}_{name}" for market in MARKETS
      for name in ("line", "forecast", "edge", "p_over", "p_under", "p_push", "side", "ev", "min_odds", "fair_line",
                   "tier", "tier_reason", "actual", "result", "profit")),
    "used_in_evaluation", "evaluation_note", "notes", "input_id",
    *(f"{market}_{name}" for market in MARKETS for name in (*BIAS_COLUMNS, *SHADOW_COLUMNS)), "bias_note",
    "pricing_method", "shadow_method", "uncertain_players", "returning_players",
    *(f"{market}_main_{name}" for market in MARKETS for name in ("ev_robust", "tier")),
)
# The possible lineups of each game with an uncertain player, and the robust EV of the stored side in each.
CASE_FILE = "q1_cases.csv"
CASE_COLUMNS = (
    "fixture_id", "game_date", "matchup", "revision", "case", "main", "who_plays", "home_missing", "away_missing",
    "home_q1", "away_q1", "total_q1",
    *(f"{market}_{name}" for market in MARKETS for name in ("line", "side", "ev_robust", "case_side", "worst")),
)
POINT_FILE = "q1_point_evaluation.csv"
POINT_COLUMNS = (
    "data_status", "window", "flag_group", "target", "games", "stale_games", "observations", "b0_mae", "b0_rmse",
    "b0_mse", "b0_mean_error",
    "offsets_mae", "offsets_rmse", "offsets_mse", "offsets_mean_error", "line_observations", "line_mae",
    "line_rmse", "line_mse", "line_mean_error", "b0_mae_line_games", "b0_rmse_line_games", "b0_mse_line_games",
    "offsets_mae_line_games", "offsets_rmse_line_games", "offsets_mse_line_games", "sample_note", "as_of_utc",
)
MARKET_FILE = "q1_market_evaluation.csv"
MARKET_COLUMNS = (
    "data_status", "method", "window", "market", "flag_group", "segment", "lines", "settled", "pending",
    "no_forecast", "late_excluded", "identity_excluded", "stale_excluded", "wins", "losses", "pushes", "hit_rate",
    "hit_rate_low95", "hit_rate_high95", "profit_units", "roi", "mean_odds", "probability_lines", "brier_over", "brier_baseline", "log_loss_over",
    "log_loss_baseline", "sample_note", "as_of_utc",
)
RESULTS_FILE = "q1_results.csv"
OTHER_FINAL = "Not counted: the quarter scores belong to another final score"
RESULT_COLUMNS = (
    "fixture_id", "game_date", "matchup", "tipoff_pl", "balldontlie_home_q1", "balldontlie_away_q1",
    "espn_home_q1", "espn_away_q1", "home_q1", "away_q1", "total_q1", "q1_status", "conflict_id",
)
SCENARIO_FILE = "q1_scenarios.csv"
SCENARIO_COLUMNS = (
    "fixture_id", "game_date", "matchup", "model", "home_missing", "away_missing", "home_q1", "away_q1", "total_q1",
    "entered", "source", "q1_model_version",
)
LADDER_FILE = "q1_ladder.csv"
LADDER_COLUMNS = (
    "fixture_id", "game_date", "matchup", "market", "offset", "line", "p_over", "p_under", "p_push",
    "min_odds_over", "min_odds_under", "fair_line", "entered_line", "priced_variant",
)

type ModelLoader = Callable[[str], "Q1Model | Q1Challenger"]


# --- Settings and typed values ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Q1Settings:
    """Default price, tier thresholds and the confirmed-flag rule frozen with every input revision."""

    odds: float = 1.85
    a_ev: float = 0.05
    b_ev: float = 0.02
    require_confirmed: bool = True
    bias_min_games: int = MIN_GAMES
    credible_level: float = CREDIBLE_LEVEL

    def thresholds(self) -> dict:
        return {"a_ev": self.a_ev, "b_ev": self.b_ev, "require_confirmed": self.require_confirmed,
                "bias_min_games": self.bias_min_games, "credible_level": self.credible_level}


@dataclass(slots=True)
class Q1Import:
    recorded: int = 0
    repaired: int = 0
    repriced: int = 0
    unchanged: int = 0
    statuses: int = 0
    issues: list[dict] = field(default_factory=list)


def _number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise ValueError(f"Enter a number for {label}")
    return float(value)


def q1_settings(controls: Mapping | None) -> Q1Settings:
    """Validate the Control Panel Q1 parameters; blank cells use the defaults."""
    controls = controls or {}
    defaults = Q1Settings()
    values: dict[str, Any] = {}
    for key, label in (("odds", "Q1 default odds"), ("a_ev", "Q1 tier A minimum EV"),
                       ("b_ev", "Q1 tier B minimum EV")):
        raw = controls.get(key)
        values[key] = getattr(defaults, key) if raw in (None, "") else _number(raw, label)
    if not 1.01 <= values["odds"] <= 10:
        raise ValueError("Q1 default odds must be between 1.01 and 10")
    if not 0 <= values["b_ev"] <= values["a_ev"] < 1:
        raise ValueError("Q1 tier EV thresholds must satisfy 0 <= B <= A < 1")
    raw = controls.get("require_confirmed")
    if raw in (None, ""):
        values["require_confirmed"] = defaults.require_confirmed
    elif str(raw).strip().lower() in ("on", "true", "1", "yes"):
        values["require_confirmed"] = True
    elif str(raw).strip().lower() in ("off", "false", "0", "no"):
        values["require_confirmed"] = False
    else:
        raise ValueError("Q1 require confirmed flags must be On or Off")
    values.update(bias_settings(controls, "Q1"))
    return Q1Settings(**values)


def payload_settings(q1: Mapping | None) -> Q1Settings:
    """The validated settings of a Control Panel payload; invalid or missing settings use the defaults."""
    return (q1 or {}).get("settings") or Q1Settings()


def flag_value(value: object) -> str | None:
    """Accept 0, 1 or 2+ (any whole number from 2 counts as 2+); a blank cell is an unconfirmed flag."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise ValueError("Enter 0, 1 or 2+ for missing core players")
    if isinstance(value, int | float):
        if not math.isfinite(value) or value < 0 or not float(value).is_integer():
            raise ValueError("Enter 0, 1 or 2+ for missing core players")
        return BUCKET_LABELS[min(int(value), 2)]
    text = str(value).strip().replace(" ", "")
    if text in BUCKET_LABELS:
        return text
    if text.isdecimal():
        return BUCKET_LABELS[min(int(text), 2)]
    raise ValueError("Enter 0, 1 or 2+ for missing core players")


def flag_status(home: str | None, away: str | None) -> str:
    if home is not None and away is not None:
        return CONFIRMED
    return PARTIAL if home is not None or away is not None else UNCONFIRMED


def q1_line(value: object, market: str) -> float | None:
    """A positive line on a half-point grid inside a plausible range for the market, or None when blank."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    label = f"the {MARKET_LABELS[market]} line"
    line = _number(value, label)
    if line <= 0 or not (2 * line).is_integer():
        raise ValueError(f"The {MARKET_LABELS[market]} line must be a positive multiple of 0.5")
    low, high = LINE_LIMITS[market]
    if not low <= line <= high:
        raise ValueError(f"The {MARKET_LABELS[market]} line must be between {low:.0f} and {high:.0f}")
    return line


def flag_group(home: str | None, away: str | None) -> str:
    if flag_status(home, away) != CONFIRMED:
        return "Unconfirmed"
    return "0/0" if home == away == "0" else "Any absence"


def eligible_fixture(fixture: Mapping) -> bool:
    return fixture.get("stage") == "regular" and not fixture.get("neutral_site")


# --- Forecast rows ---------------------------------------------------------------------------------------------


CARRIED = (
    "row_type", *FIXTURE_KEYS, "season_end_year", "matchup", "schedule_revision_sha256", "source",
    "base_forecast_id", "base_model_version", "base_parameters_sha256", "base_home_points", "base_away_points",
    "league_q1_share", "share_team_games", "share_labels_through", "model_version", "q1_model_sha256",
)


def b0_row(fixture: Mapping, *, base_forecast_id: str, base_version: str, base_sha256: str, home_points: float,
           away_points: float, source: str, share: Mapping, model: Q1Model, issued_at: datetime,
           freshness: Mapping | None = None) -> dict:
    """B0: the league Q1 share times each full-game point forecast of the same issuance.

    ``freshness`` describes the team box scores behind an ensemble base; the fallback base does not read them.
    """
    value = share["league_q1_share"]
    if value is None or not 0 < value < 1:
        raise ValueError("No verified league Q1 share is available")
    revision = {key: fixture[key] for key in FIXTURE_KEYS}
    identity = {
        "schedule_revision_sha256": fingerprint(revision), "variant": "b0", "model_version": model.model_version,
        "q1_model_sha256": model.parameters_sha256, "base_forecast_id": base_forecast_id, "league_q1_share": value,
    }
    home, away = value * home_points, value * away_points
    return {
        "row_type": "q1_forecast", **revision, "season_end_year": fixture["season_end_year"],
        "matchup": f"{fixture['game_date']} {fixture['away_team_id']} @ {fixture['home_team_id']} [{fixture['fixture_id']}]",
        **identity, "source": source, "base_model_version": base_version, "base_parameters_sha256": base_sha256,
        "base_home_points": home_points, "base_away_points": away_points,
        "share_team_games": share.get("season_team_games"), "share_labels_through": share.get("labels_through"),
        "generated_at_utc": utc_text(issued_at), "projected_home_q1": home, "projected_away_q1": away,
        "projected_total_q1": home + away, "forecast_id": fingerprint(identity),
        **(carried(freshness or {}) if source == "ensemble" else {}),
    }


def offsets_row(b0: Mapping, entry: Mapping | None, model: Q1Model, generated_at: datetime) -> dict:
    """B0+offsets from the user's flags; blank flags add nothing, and no intercept is ever added."""
    if model.model_version != b0["model_version"]:
        raise ValueError("The B0 forecast was issued with a different Q1 model")
    home_flag = entry.get("home_missing") if entry else None
    away_flag = entry.get("away_missing") if entry else None
    home_shift, away_shift = model.shifts(bucket_value(home_flag), bucket_value(away_flag))
    identity = {
        "b0_forecast_id": b0["forecast_id"], "variant": "b0_offsets", "model_version": model.model_version,
        "q1_model_sha256": model.parameters_sha256, "input_id": entry["input_id"] if entry else None,
        "home_missing": home_flag, "away_missing": away_flag,
    }
    home = b0["projected_home_q1"] + home_shift
    away = b0["projected_away_q1"] + away_shift
    return {
        **{key: b0[key] for key in CARRIED}, **carried(b0), **identity, "flag_status": flag_status(home_flag, away_flag),
        "input_revision": entry["revision"] if entry else None, "home_offset": home_shift, "away_offset": away_shift,
        "generated_at_utc": utc_text(generated_at), "projected_home_q1": home, "projected_away_q1": away,
        "projected_total_q1": home + away, "forecast_id": fingerprint(identity),
    }


def ridge_row(fixture: Mapping, *, model: "Q1Challenger", base: tuple[float, float], feature_sha256: str,
              entry: Mapping | None, generated_at: datetime, parent_forecast_id: str | None = None,
              freshness: Mapping | None = None) -> dict:
    """The Challenger: its own forecast with both buckets at 0 plus the additive effects of the user's flags.

    ``fixture`` is the stored fixture at issuance, or the Challenger row being re-issued for a new input revision.
    A blank flag counts as bucket 0.
    """
    home_flag = entry.get("home_missing") if entry else None
    away_flag = entry.get("away_missing") if entry else None
    home_shift, away_shift = model.shifts(bucket_value(home_flag), bucket_value(away_flag))
    revision = {key: fixture[key] for key in FIXTURE_KEYS}
    identity = {
        "schedule_revision_sha256": fingerprint(revision), "variant": RIDGE, "model_version": model.model_version,
        "q1_model_sha256": model.parameters_sha256, "feature_sha256": feature_sha256,
        "input_id": entry["input_id"] if entry else None, "home_missing": home_flag, "away_missing": away_flag,
    }
    home, away = float(base[0]) + home_shift, float(base[1]) + away_shift
    return {
        "row_type": "q1_model_forecast", **revision, "season_end_year": fixture["season_end_year"],
        "matchup": f"{fixture['game_date']} {fixture['away_team_id']} @ {fixture['home_team_id']} [{fixture['fixture_id']}]",
        **identity, "source": STANDALONE, "flag_status": flag_status(home_flag, away_flag),
        "input_revision": entry["revision"] if entry else None, "base_home_q1": float(base[0]),
        "base_away_q1": float(base[1]), "home_offset": home_shift, "away_offset": away_shift,
        "parent_forecast_id": parent_forecast_id, "generated_at_utc": utc_text(generated_at),
        "projected_home_q1": home, "projected_away_q1": away, "projected_total_q1": home + away,
        "forecast_id": fingerprint(identity), **carried(freshness or {}),
    }


def reissue_ridge(snapshot: LedgerSnapshot, fixture: Mapping, entry: Mapping, *, load: ModelLoader,
                  recorded_at: datetime) -> list[dict]:
    """Challenger rows for a new input revision: the latest row of each Challenger version with the new flags."""
    rows = [row for row in snapshot.q1_model_forecasts if row["fixture_id"] == fixture["fixture_id"]]
    output = []
    for version in sorted({row["model_version"] for row in rows}):
        parent = latest_forecast([row for row in rows if row["model_version"] == version], fixture, RIDGE,
                                 recorded_at + timedelta(microseconds=1))
        if parent is None:
            continue
        try:
            model = load(version)
        except (OSError, ValueError, KeyError):
            continue
        if model.parameters_sha256 != parent.get("q1_model_sha256"):
            continue
        output.append(ridge_row(parent, model=model, base=(parent["base_home_q1"], parent["base_away_q1"]),
                                feature_sha256=parent["feature_sha256"], entry=entry, generated_at=recorded_at,
                                parent_forecast_id=parent["forecast_id"], freshness=parent))
    return output


def _identity(row: Mapping) -> tuple:
    return row["game_date"], row["home_team_id"], row["away_team_id"], utc_datetime(row["tipoff_utc"])


def latest_forecast(forecasts: Iterable[dict], fixture: Mapping, variant: str, before: datetime) -> dict | None:
    """The newest forecast of a variant issued before ``before`` and before tipoff, for the same identity."""
    identity = _identity(fixture)
    rows = [row for row in forecasts if row["fixture_id"] == fixture["fixture_id"] and row["variant"] == variant
            and _identity(row) == identity and utc_datetime(row["generated_at_utc"]) < min(before, identity[3])]
    return max(rows, key=lambda row: (row["generated_at_utc"], row["forecast_id"]), default=None)


def pricing_b0(forecasts: Iterable[dict], fixture: Mapping, before: datetime, *, base: str | None,
               load: ModelLoader) -> dict | None:
    """The newest B0 forecast that may price a new line.

    ``base`` is the ensemble it must rest on (``model_registry.pricing_base``): its Q1 model was fitted on that
    ensemble, and so were its full-game points, except for a game that uses the fallback. None accepts any.
    """
    def fits(row: Mapping) -> bool:
        if row["source"] == "ensemble" and row["base_model_version"] != base:
            return False
        try:
            return load(row["model_version"]).bases.get("ensemble", (None, ""))[0] == base
        except (OSError, ValueError, KeyError, AttributeError):
            return False

    rows = [row for row in forecasts if row["fixture_id"] == fixture["fixture_id"] and row["variant"] == "b0"]
    return latest_forecast(rows if base is None else filter(fits, rows), fixture, "b0", before)


def shown_b0(forecasts: Iterable[dict], fixture: Mapping, now: datetime, *, base: str | None,
             load: ModelLoader | None) -> dict | None:
    """The B0 forecast the pages show: before a game the one that prices it, when there is one, else the newest."""
    rows, moment = list(forecasts), now + timedelta(microseconds=1)
    if base is not None and load is not None and utc_datetime(fixture["tipoff_utc"]) > now \
            and (found := pricing_b0(rows, fixture, moment, base=base, load=load)) is not None:
        return found
    return latest_forecast(rows, fixture, "b0", moment)


def latest_input(inputs: Iterable[dict], fixture: Mapping, before: datetime) -> dict | None:
    """The newest timely input revision for the present date of a game, recorded at or before ``before``."""
    rows = [row for row in inputs if row["fixture_id"] == fixture["fixture_id"] and not row["late"]
            and same_meeting(row, fixture) and utc_datetime(row["recorded_at_utc"]) <= before]
    return max(rows, key=lambda row: row["revision"], default=None)


# --- Pricing ---------------------------------------------------------------------------------------------------


def assign_q1_tier(ev: float | None, settings: Q1Settings, *, late: bool, confirmed: bool) -> tuple[str, str]:
    """Robust EV thresholds first; with the confirmed-flag rule on, unconfirmed flags cap the tier at PASS."""
    if late:
        return "PASS", "Recorded at or after tipoff"
    if ev is None:
        return "PASS", "Probabilities unavailable"
    tier = "A" if ev >= settings.a_ev - TOLERANCE else "B" if ev >= settings.b_ev - TOLERANCE else "PASS"
    if tier == "PASS":
        return tier, "EV below tier B"
    if settings.require_confirmed and not confirmed:
        return "PASS", f"Tier {tier} EV, but both missing-core flags are not entered"
    return tier, f"EV meets tier {tier}"


def _priced_model(load: ModelLoader, forecast: Mapping) -> tuple[Q1Model | None, str]:
    try:
        model = load(forecast["model_version"])
    except (OSError, ValueError, KeyError):
        return None, MODEL_UNAVAILABLE
    if model.parameters_sha256 != forecast.get("q1_model_sha256"):
        return None, MODEL_UNAVAILABLE
    if not model.matches(forecast["source"], forecast.get("base_model_version")):
        return model, f"Refit the Q1 model for {forecast.get('base_model_version')}"
    return model, PRICED


def _price_market(line: float, odds: float, value: float, residuals, *, late: bool, confirmed: bool,
                  settings: Q1Settings, posterior: Posterior | None = None) -> dict:
    entry = {"line": line, "odds": odds, "forecast": value, "edge": value - line, "p_over": None, "p_under": None,
             "p_push": None, "ev_over": None, "ev_under": None, "side": None, "ev": None, "ev_robust": None,
             "min_odds": None, "fair_line": None, "fair_edge": None}
    if residuals is not None:
        entry.update(robust_price(residuals, value, line, odds, odds, posterior), method=METHOD, bias=posterior.fields())
        shadow = {"method": PREVIOUS_METHOD, **previous_price(residuals, value, line, odds, odds)}
        shadow["tier"], shadow["tier_reason"] = assign_q1_tier(shadow["ev"], settings, late=late, confirmed=confirmed)
        entry["shadow"] = shadow
    entry["tier"], entry["tier_reason"] = assign_q1_tier(entry["ev_robust"], settings, late=late, confirmed=confirmed)
    return entry


def _projection(row: Mapping | None) -> dict | None:
    if row is None:
        return None
    return {"home": row["projected_home_q1"], "away": row["projected_away_q1"], "total": row["projected_total_q1"]}


def _priced_rows(active: str, confirmed: bool, b0: Mapping | None, offsets: Mapping | None,
                 ridges: Sequence[Mapping]) -> tuple[str, Mapping | None]:
    """The variant and forecast the active Q1 model prices with.

    For B0 (the default): B0+offsets with confirmed flags, otherwise B0. For a promoted Challenger: its own
    forecast, or the B0 rule when that Challenger has no forecast for the fixture.
    """
    ridge = next((row for row in ridges if row["model_version"] == active), None)
    if active != ACTIVE_B0 and ridge is not None:
        return RIDGE, ridge
    if confirmed and offsets is not None:
        return "b0_offsets", offsets
    return "b0", b0


def _case_points(case: LineupCase, variant: str, priced: Mapping, b0: Mapping | None, model) -> dict | None:
    """The Q1 points of one possible lineup. The main case is the forecast itself; every other one is the forecast the
    app would price with for those flags. That is plain B0 whatever they are, while a team is not checked."""
    if case.main or variant == "b0":
        return _projection(priced)
    if model is None or (variant != RIDGE and b0 is None):
        return None
    home, away = ((priced["base_home_q1"], priced["base_away_q1"]) if variant == RIDGE
                  else (b0["projected_home_q1"], b0["projected_away_q1"]))
    home_shift, away_shift = shifts(model, case)
    home, away = home + home_shift, away + away_shift
    return {"home": home, "away": away, "total": home + away}


def _over_cases(line: dict, cases: Sequence[LineupCase], points: Sequence[dict], market: str, *, stored: Mapping,
                variant: str, source: str, model, book: BiasBook, settings: Q1Settings, late: bool,
                confirmed: bool) -> dict:
    """Grade a priced line over every possible lineup. The numbers of the main case stay, except the robust EV."""
    main = {name: line[name] for name in ("ev_robust", "tier", "tier_reason")}
    values = [{"side": line["side"], "ev_robust": line["ev_robust"]}]
    if len(cases) > 1:
        residuals = model.distribution(source, variant, market)
        posterior = book.posterior(q1_family(source, variant), market)
        for case_points in points[1:]:
            forecast = float(case_points[market])
            own = robust_price(residuals, forecast, line["line"], line["odds"], line["odds"], posterior)
            values.append({"side": own["side"], "ev_robust": robust_value(
                residuals, forecast, line["line"], line["odds"], posterior, line["side"])})
    worst = min(range(len(values)), key=lambda index: values[index]["ev_robust"])
    tier, _ = assign_q1_tier(values[worst]["ev_robust"], settings, late=late, confirmed=confirmed)
    against = [index for index, value in enumerate(values) if value["side"] != line["side"]]
    deciding = min(against, key=lambda index: values[index]["ev_robust"]) if against else worst
    tier = "PASS" if against else tier
    reason = main["tier_reason"]
    if tier != main["tier"]:
        reason = f"depends on {deciding_names(stored, cases[0], cases[deciding])}"
    if returns := return_text(stored):
        tier, reason = "PASS", returns
    return {**line, "cases_method": CASES_METHOD, "ev_robust": values[worst]["ev_robust"], "tier": tier,
            "tier_reason": reason, "main": main, "cases": values, "worst_case": worst}


def price_input(entry: Mapping, b0: Mapping | None, offsets: Mapping | None, load: ModelLoader,
                settings: Q1Settings, *, ridges: Sequence[Mapping] = (), active: str = ACTIVE_B0,
                book: BiasBook) -> dict:
    """The frozen signal of one input revision, priced with the active Q1 model.

    ``book`` supplies the bias of the priced forecast's family and tells stale forecasts apart.
    Lines paired with a forecast on stale team box scores get no probabilities and stay PASS. Without an uncertain or
    a returning player nothing below differs from a price without player statuses.
    """
    confirmed = entry["flag_status"] == CONFIRMED
    variant, priced = _priced_rows(active, confirmed, b0, offsets, ridges)
    signal: dict[str, Any] = {
        "input_id": entry["input_id"], "fixture_id": entry["fixture_id"], "status": NO_FORECAST,
        "flag_status": entry["flag_status"], "priced_variant": variant if b0 is not None else None,
        "b0_forecast_id": b0["forecast_id"] if b0 else None,
        "offsets_forecast_id": offsets["forecast_id"] if offsets else None,
        "source": b0["source"] if b0 else None, "base_model_version": b0["base_model_version"] if b0 else None,
        "q1_model_version": b0["model_version"] if b0 else None,
        "forecast_generated_at_utc": b0["generated_at_utc"] if b0 else None,
        "b0": _projection(b0), "b0_offsets": _projection(offsets), "markets": dict.fromkeys(MARKETS),
        "thresholds": settings.thresholds(), "computed_at_utc": entry["recorded_at_utc"],
    }
    if active != ACTIVE_B0 or ridges:
        # Challenger fields are stored from schema 4 on; older signals keep their original payload.
        signal.update(active_q1_model=active, ridge={row["model_version"]: _projection(row) for row in ridges},
                      ridge_forecast_ids=[row["forecast_id"] for row in ridges])
    if variant == RIDGE:
        signal.update(priced_variant=RIDGE, source=priced["source"], q1_model_version=priced["model_version"],
                      base_model_version=None, forecast_generated_at_utc=priced["generated_at_utc"])
    model = None
    if entry["late"]:
        signal["status"] = LATE
    elif priced is not None:
        model, signal["status"] = _priced_model(load, priced)
        if book.freshness.is_stale(priced):
            signal["status"] = STALE
    stored = entry.get("case_players") or {}
    cases: list[LineupCase] = []
    points: list[dict | None] = []
    if stored and priced is not None and not entry["late"]:
        cases = lineup_cases(entry["home_missing"], entry["away_missing"], stored)
        points = [_case_points(case, variant, priced, b0, model) for case in cases]
        signal["cases"] = [{"home_missing": case.home, "away_missing": case.away, "main": case.main,
                            "who_plays": case.who, "points": value}
                           for case, value in zip(cases, points, strict=True)]
    for market in MARKETS:
        line = entry.get(f"{market}_line")
        if line is None:
            continue
        if priced is None or entry["late"]:
            signal["markets"][market] = {"line": line, "odds": entry["odds"], "tier": "PASS",
                                         "tier_reason": LATE if entry["late"] else NO_FORECAST, "side": None}
            continue
        residuals = posterior = None
        if signal["status"] == PRICED:
            residuals = model.distribution(priced["source"], variant, market)
            posterior = book.posterior(q1_family(priced["source"], variant), market)
            signal["method"] = METHOD
            if stored:
                signal["cases_method"] = CASES_METHOD
        signal["markets"][market] = result = _price_market(
            line, entry["odds"], float(priced[f"projected_{market}_q1"]), residuals, late=entry["late"],
            confirmed=confirmed, settings=settings, posterior=posterior)
        if stored and residuals is not None:
            signal["markets"][market] = _over_cases(
                result, cases, points, market, stored=stored, variant=variant, source=priced["source"], model=model,
                book=book, settings=settings, late=entry["late"], confirmed=confirmed)
        if signal["status"] == STALE:
            signal["markets"][market]["tier_reason"] = STALE
        if residuals is None and (returns := return_text(stored)):
            result["tier_reason"] = f"{result['tier_reason']}; {returns}"
    return {**signal, "signal_id": fingerprint(signal)}


# --- Input import ----------------------------------------------------------------------------------------------


INPUT_FIELDS = ("home_missing", "away_missing", "total_line", "home_line", "away_line")


def _latest_inputs(inputs: Iterable[dict]) -> dict[str, dict]:
    latest: dict[str, dict] = {}
    for row in inputs:
        if row["fixture_id"] not in latest or row["revision"] > latest[row["fixture_id"]]["revision"]:
            latest[row["fixture_id"]] = row
    return latest


def _typed(entry: Mapping) -> dict:
    values = {"home_missing": flag_value(entry.get("home_missing")),
              "away_missing": flag_value(entry.get("away_missing"))}
    for market in MARKETS:
        values[f"{market}_line"] = q1_line(entry.get(f"{market}_line"), market)
    return values


def _submitted(entry: Mapping) -> bool:
    return bool(entry.get("entry_error")) or any(
        entry.get(name) not in (None, "") and not (isinstance(entry.get(name), str) and not entry[name].strip())
        for name in INPUT_FIELDS)


def _stored_method(signal: Mapping) -> str | None:
    """The method that priced a stored signal. A revision without lines has nothing to price again."""
    if not any((signal.get("markets") or {}).values()):
        return METHOD
    return signal.get("method")


type PlayerLists = Mapping[tuple[str, str, str], Sequence[Mapping]]


def _players(entry: Mapping, fixture: Mapping, listed: PlayerLists | None, snapshot: LedgerSnapshot,
             ) -> dict[str, list[dict]]:
    """The typed statuses per side, with the calendar facts of the newest player list, or of the journal once the game
    has started and is listed no more."""
    output = {}
    for side, rows in (entry.get("players") or {}).items():
        if rows:
            newest = (listed or {}).get((fixture["fixture_id"], fixture["game_date"], side))
            output[side] = (recalled(rows, stored_players(snapshot, fixture, side)) if newest is None
                            else refreshed(rows, newest))
    return output


def _case_players(typed: Mapping, players: Mapping[str, Sequence[Mapping]], kept: Mapping, fixture: Mapping,
                  listed: PlayerLists | None) -> dict:
    """The uncertain and returning players of both teams. A blank flag keeps them with the stored flag, and a flag
    typed without statuses clears them."""
    output = {}
    for side in ("home", "away"):
        rows = (listed or {}).get((fixture["fixture_id"], fixture["game_date"], side))
        found = (case_players(players.get(side, ())) if typed[f"{side}_missing"] is not None
                 else kept_players((kept.get("case_players") or {}).get(side, {}), rows))
        if found:
            output[side] = found
    return output


def plan_q1_import(
    snapshot: LedgerSnapshot, entries: Iterable[Mapping], settings: Q1Settings, *, recorded_at: datetime,
    load: ModelLoader, active: str = ACTIVE_B0, listed: PlayerLists | None = None, base: str | None = None,
    unfitted: str = "",
) -> tuple[Q1Records, Q1Import]:
    """Validate typed flags and lines and return new revisions, their B0+offsets and Challenger forecasts and
    signals.

    ``base`` is the ensemble whose Q1 forecasts may price them (``pricing_b0``). A game for which only another one has
    a Q1 forecast is an issue and nothing of it is stored: the next Daily Update issues the forecast and imports it.

    A blank cell keeps the stored value; enter a new value to change it. A revision recorded at or after tipoff
    is stored as late, priced as PASS and never issues a forecast. ``listed`` holds the newest player lists; they say
    whether a player back from a long absence has played since his status was typed. Every new or changed player status
    is stored, also when the flags and lines stay the same.
    """
    stamp = utc_text(recorded_at)
    submitted = [entry for entry in entries if _submitted(entry)]
    counts = Counter(entry.get("fixture_id") for entry in submitted)
    fixtures = {row["fixture_id"]: row for row in snapshot.fixtures}
    latest = _latest_inputs(snapshot.q1_inputs)
    signals = {row["input_id"]: row for row in snapshot.q1_signals}
    book = BiasBook(snapshot, min_games=settings.bias_min_games, level=settings.credible_level)
    records, report = Q1Records(), Q1Import()
    for entry in submitted:
        identifier = entry.get("fixture_id")
        try:
            if entry.get("entry_error"):
                raise ValueError(str(entry["entry_error"]))
            if counts[identifier] > 1:
                raise ValueError("Multiple Q1 input rows refer to this fixture")
            fixture = fixtures.get(identifier)
            if fixture is None:
                raise ValueError("Fixture ID is not in the schedule")
            if any(str(entry.get(key) or "").strip() != str(fixture[key]) for key in
                   ("game_date", "away_team_id", "home_team_id")):
                raise ValueError("Fixture date or teams differ from the verified schedule")
            if not eligible_fixture(fixture):
                raise ValueError("Q1 forecasts cover regular-season games at a home venue only")
            if not fixture.get("tipoff_utc"):
                raise ValueError("Fixture has no verified tipoff")
            if fixture.get("fixture_state") in INACTIVE_STATES:
                raise ValueError("Fixture is postponed or canceled")
            typed = _typed(entry)
            previous = latest.get(identifier)
            late = recorded_at >= utc_datetime(fixture["tipoff_utc"])
            # The flags and lines of another date do not count for this one, not even for a blank cell.
            kept = previous if previous is not None and same_meeting(previous, fixture) else {}
            values = {name: typed[name] if typed[name] is not None else kept.get(name) for name in INPUT_FIELDS}
            known = bool(kept) and (late or not kept["late"])  # Called late before the tipoff moved back: a new entry.
            players = _players(entry, fixture, listed, snapshot)
            cases = _case_players(typed, players, kept, fixture, listed)
            same = known and all(values[name] == kept.get(name) for name in INPUT_FIELDS) \
                and same_cases(cases, kept.get("case_players"))
            stored = signals.get(previous["input_id"], {}) if same else {}
            reason = ("new" if not known else "changed" if not same
                      else unchanged_reason(stored.get("status"), _stored_method(stored), PRICED))
            row = {
                **{key: fixture[key] for key in FIXTURE_KEYS}, "fixture_key": fixture_key(fixture), **values,
                "flag_status": flag_status(values["home_missing"], values["away_missing"]), "odds": settings.odds,
                **settings.thresholds(), "source": MANUAL_SOURCE,
                "revision": previous["revision"] + 1 if previous else 1, "recorded_at_utc": stamp, "late": late,
                "reason": reason,
                "notes": str(entry.get("notes") or "").strip()[:500],
                **({"case_players": cases} if cases else {}),
            }
            row["input_id"] = fingerprint(row)
            forecasts = snapshot.q1_forecasts
            moment = recorded_at + timedelta(microseconds=1)
            b0 = None if late else pricing_b0(forecasts, fixture, moment, base=base, load=load)
            if b0 is None and not late and not (same and (reason is None or previous["late"])) \
                    and latest_forecast(forecasts, fixture, "b0", moment) is not None:
                raise ValueError(unfitted or update_first(base))
            offsets = None
            if b0 is not None:
                try:
                    offsets = offsets_row(b0, row, load(b0["model_version"]), recorded_at)
                except (OSError, ValueError, KeyError):
                    offsets = None
            ridges = [] if late else reissue_ridge(snapshot, fixture, row, load=load, recorded_at=recorded_at)
            signal = price_input(row, b0, offsets, load, settings, ridges=ridges, active=active, book=book)
            for side in ("home", "away"):
                if typed[f"{side}_missing"] is not None and not players.get(side):
                    players[side] = withdrawn(stored_players(snapshot, fixture, side))
            statuses = status_rows(snapshot, fixture, players, recorded_at=recorded_at,
                                   typed_at=entry.get("typed_at_utc"), late=late)
            records.statuses.extend(statuses)
            report.statuses += len(statuses)
            if same:
                if reason is None or late or previous["late"] or signal["status"] != PRICED:
                    report.unchanged += 1
                    continue
                # The earlier revision keeps its own signal.
                report.repaired += reason == "repaired"
                report.repriced += reason == "repriced"
            records.inputs.append(row)
            records.signals.append(signal)
            if offsets is not None:
                records.forecasts.append(offsets)
            records.model_forecasts.extend(ridges)
            report.recorded += 1
        except (ValueError, KeyError, TypeError) as error:
            report.issues.append({
                "fixture_id": identifier, "row": entry.get("row"),
                "message": str(error) if isinstance(error, ValueError) else "Invalid fixture, flag or line fields",
            })
    return records, report


def import_q1_inputs(
    ledger: Path, entries: Iterable[Mapping], settings: Q1Settings, *, load: ModelLoader,
    now: datetime | None = None, backup_dir: Path | None = None, active: str = ACTIVE_B0,
    listed: PlayerLists | None = None, base: str | None = None, unfitted: str = "",
) -> tuple[LedgerSnapshot, Q1Import]:
    recorded_at = now or datetime.now(UTC)
    entries = list(entries)
    return append_q1_records(
        ledger, lambda snapshot: plan_q1_import(snapshot, entries, settings, recorded_at=recorded_at, load=load,
                                                active=active, listed=listed, base=base, unfitted=unfitted),
        now=recorded_at, backup_dir=backup_dir,
    )


# --- Q1 results ------------------------------------------------------------------------------------------------


def result_rows(snapshot: LedgerSnapshot, reports: Iterable[Mapping], *, now: datetime) -> list[dict]:
    """New Q1 observations for fixtures in the journal; an unchanged report is not stored again."""
    fixtures = {row["fixture_id"]: row for row in snapshot.fixtures}
    latest = latest_q1_results(snapshot)
    rows = []
    for report in reports:
        fixture = fixtures.get(report["fixture_id"])
        if fixture is None or not fixture.get("tipoff_utc"):
            continue
        values = (report["home_q1"], report["away_q1"], report["home_score"], report["away_score"])
        if any(type(value) is not int or value < 0 for value in values) or report["source"] not in (
                "balldontlie", "espn"):
            continue
        old = latest.get((report["fixture_id"], report["source"]))
        if old is not None and (
            (old["home_q1"], old["away_q1"], old["home_score"], old["away_score"]) == values and same_meeting(old, fixture)
            or old["observed_at_utc"] >= report["observed_at_utc"]
        ):
            continue
        row = {
            **{key: fixture[key] for key in FIXTURE_KEYS}, "source": report["source"],
            "home_q1": values[0], "away_q1": values[1], "home_score": values[2], "away_score": values[3],
            "home_periods": list(report.get("home_periods") or ()), "away_periods": list(report.get("away_periods") or ()),
            "observed_at_utc": report["observed_at_utc"], "recorded_at_utc": utc_text(now),
            "evidence": report.get("evidence", {}),
        }
        row["q1_result_id"] = fingerprint(row)
        rows.append(row)
        latest[(row["fixture_id"], row["source"])] = row
    return rows


# --- Settlement ------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Q1Revision:
    """Settlement view of one stored input revision and its markets."""

    entry: dict
    signal: dict
    kind: str  # evaluated, pending, late, identity or superseded
    markets: dict[str, dict]
    outcome: dict | None = None
    superseded_by: int | None = None
    stale: bool = False  # The priced forecast used stale team box scores.
    other_final: bool = False  # The stored quarter scores belong to another final than the accepted one.

    @property
    def used(self) -> bool:
        """Settled and part of the headline metrics."""
        return self.kind == "evaluated" and not self.stale

    @property
    def note(self) -> str:
        if self.kind == "superseded":
            return f"Superseded by revision {self.superseded_by}"
        note = {"evaluated": "Settled", "pending": "Awaiting Q1 result", "late": "Recorded at or after tipoff",
                "identity": "Fixture date, teams or tipoff changed"}[self.kind]
        if self.kind == "pending" and self.other_final:
            note += f". {OTHER_FINAL}"
        return f"{note}. {STALE}: reported separately" if self.stale else note


def _outcome(actual: int, line: float, side: str, odds: float) -> tuple[str, float]:
    if actual == line:
        return "PUSH", 0.0
    won = (actual > line) == (side == "OVER")
    return ("WIN", odds - 1) if won else ("LOSS", -1.0)


def _actual(outcome: Mapping, market: str) -> int:
    return int(outcome[f"{market}_q1"])


def _priced_forecast(signal: Mapping, rows: Mapping[str, dict]) -> dict | None:
    """The stored forecast a signal was priced with. B0+offsets shares the freshness of its B0 forecast."""
    if signal.get("priced_variant") != RIDGE:
        return rows.get(signal.get("b0_forecast_id") or "")
    return next((rows[key] for key in signal.get("ridge_forecast_ids") or ()
                 if key in rows and rows[key]["model_version"] == signal.get("q1_model_version")), None)


def settle_q1(snapshot: LedgerSnapshot, accepted: Mapping[str, dict] | None = None) -> list[Q1Revision]:
    """Grade the latest valid pre-tipoff revision of each fixture against the accepted Q1 score."""
    accepted, conflicts = (accepted, q1_outcomes(snapshot)[1]) if accepted is not None else q1_outcomes(snapshot)
    unusable = q1_of_another_final(snapshot, accepted, conflicts)
    fixtures = {row["fixture_id"]: row for row in snapshot.fixtures}
    signals = {row["input_id"]: row for row in snapshot.q1_signals}
    freshness = FreshnessIndex(snapshot)
    issued = {row["forecast_id"]: row for row in (*snapshot.q1_forecasts, *snapshot.q1_model_forecasts)}
    by_fixture: dict[str, list[dict]] = {}
    for row in snapshot.q1_inputs:
        by_fixture.setdefault(row["fixture_id"], []).append(row)
    settled = []
    for fixture_id, revisions in by_fixture.items():
        revisions.sort(key=lambda row: row["revision"])
        outcome = accepted.get(fixture_id)
        known = outcome or fixtures.get(fixture_id)

        def valid(row: dict, known: dict | None = known) -> bool:
            return not row["late"] and (known is None or counts_for(row, known))

        chosen = next((row for row in reversed(revisions) if valid(row)), None)
        for row in revisions:
            signal = signals.get(row["input_id"], {})
            if row is not chosen:
                if row["late"]:
                    kind, later = "late", None
                elif chosen is not None and chosen["revision"] > row["revision"]:
                    kind, later = "superseded", chosen["revision"]
                else:
                    kind, later = "identity", None
                settled.append(Q1Revision(row, signal, kind, {}, superseded_by=later))
                continue
            markets = {}
            for market, priced in (signal.get("markets") or {}).items():
                if priced is None:
                    continue
                if not priced.get("side"):
                    markets[market] = {"kind": "no_side"}
                elif outcome is None:
                    markets[market] = {"kind": "pending"}
                else:
                    actual = _actual(outcome, market)
                    result, profit = _outcome(actual, priced["line"], priced["side"], priced["odds"])
                    markets[market] = {"kind": "graded", "actual": actual, "result": result, "profit": profit}
            stale = signal.get("status") == STALE or freshness.is_stale(_priced_forecast(signal, issued))
            settled.append(Q1Revision(row, signal, "evaluated" if outcome else "pending", markets, outcome,
                                      stale=stale, other_final=fixture_id in unusable))
    return settled


def _display(settled: Sequence[Q1Revision]) -> dict[str, Q1Revision]:
    shown: dict[str, Q1Revision] = {}
    for item in settled:
        fixture_id = item.entry["fixture_id"]
        current = shown.get(fixture_id)
        rank = (item.kind in ("evaluated", "pending"), item.entry["revision"])
        if current is None or rank > (current.kind in ("evaluated", "pending"), current.entry["revision"]):
            shown[fixture_id] = item
    return shown


def _present(item: Q1Revision | None, fixture: Mapping) -> Q1Revision | None:
    """The shown revision of a game, unless it was typed for another date of it."""
    return item if item is not None and same_meeting(item.entry, fixture) else None


# --- Evaluation ------------------------------------------------------------------------------------------------


def _note(count: int, window: int | None) -> str:
    notes = []
    if count < SMALL_SAMPLE:
        notes.append(f"Small sample: {count}")
    if window is not None and count < window:
        notes.append(f"Window not yet full ({count}/{window})")
    return ". ".join(notes)


@dataclass(frozen=True, slots=True)
class PointCase:
    tipoff: datetime
    group: str
    actual: dict
    b0: dict
    offsets: dict
    lines: dict
    stale: bool = False


def point_cases(snapshot: LedgerSnapshot, accepted: Mapping[str, dict], settled: Sequence[Q1Revision]) -> list[PointCase]:
    """Accepted Q1 scores paired with the latest B0 and B0+offsets forecasts issued before tipoff."""
    chosen = {item.entry["fixture_id"]: item for item in settled if item.kind == "evaluated"}
    freshness = FreshnessIndex(snapshot)
    cases = []
    for fixture_id, outcome in accepted.items():
        rows = [row for row in snapshot.q1_forecasts if row["fixture_id"] == fixture_id]
        before = utc_datetime(outcome["tipoff_utc"])
        b0 = latest_forecast(rows, outcome, "b0", before)
        offsets = latest_forecast(rows, outcome, "b0_offsets", before)
        if b0 is None:
            continue
        offsets = offsets or b0
        item = chosen.get(fixture_id)
        lines = {market: item.entry.get(f"{market}_line") for market in MARKETS} if item else {}
        cases.append(PointCase(before, flag_group(offsets.get("home_missing"), offsets.get("away_missing")),
                               outcome, _projection(b0), _projection(offsets), lines,
                               freshness.is_stale(b0) or freshness.is_stale(offsets)))
    return sorted(cases, key=lambda case: (case.tipoff, case.actual["fixture_id"]))


def _pairs(cases: Sequence[PointCase], target: str, kind: str) -> list[tuple[float, float]]:
    markets = ("home", "away") if target == "team" else (target,)
    output = []
    for case in cases:
        for market in markets:
            if kind == "line":
                if case.lines.get(market) is None:
                    continue
                output.append((case.actual[f"{market}_q1"], case.lines[market]))
            else:
                output.append((case.actual[f"{market}_q1"], getattr(case, kind)[market]))
    return output


def _with_line(cases: Sequence[PointCase], target: str) -> list[PointCase]:
    markets = ("home", "away") if target == "team" else (target,)
    return [PointCase(case.tipoff, case.group, case.actual, case.b0, case.offsets,
                      {market: case.lines.get(market) for market in markets})
            for case in cases if any(case.lines.get(market) is not None for market in markets)]


def point_evaluation_rows(cases: Sequence[PointCase], *, as_of: datetime) -> list[dict]:
    """MAE, RMSE, MSE and mean error (actual minus forecast) of B0, B0+offsets and the typed line.

    The line columns cover the games with a typed line; the ``_line_games`` columns score B0 and B0+offsets on
    exactly those games, so the three can be compared like for like. Rows with data status Fresh are the headline;
    games with stale forecasts are counted beside them and, when there are any, have cumulative rows of their own.
    """
    stale = [case for case in cases if case.stale]
    return [*_point_rows([case for case in cases if not case.stale], stale, FRESH_DATA, WINDOWS, as_of),
            *(_point_rows(stale, stale, STALE_DATA, (None,), as_of) if stale else ())]


def _point_rows(cases: Sequence[PointCase], stale: Sequence[PointCase], status: str, windows: Sequence[int | None],
                as_of: datetime) -> list[dict]:
    stamp = utc_text(as_of)
    output = []
    for group in FLAG_GROUPS:
        members = [case for case in cases if group == "All" or case.group == group]
        left_out = sum(group == "All" or case.group == group for case in stale)
        for window in windows:
            recent = members if window is None else members[-window:]
            for target in POINT_TARGETS:
                row = {"data_status": status, "stale_games": left_out if window is None else None,
                       "window": "all" if window is None else f"last_{window}", "flag_group": group, "target": target, "games": len(recent), "sample_note": _note(len(recent), window),
                       "as_of_utc": stamp}
                for kind in ("b0", "offsets"):
                    errors = [actual - forecast for actual, forecast in _pairs(recent, target, kind)]
                    row["observations"] = len(errors)
                    _set_errors(row, kind, errors)
                lined = _with_line(recent, target)
                line_errors = [actual - line for actual, line in _pairs(lined, target, "line")]
                row["line_observations"] = len(line_errors)
                _set_errors(row, "line", line_errors)
                for kind in ("b0", "offsets"):
                    same = [actual - getattr(case, kind)[market] for case in lined for market in MARKETS
                            if case.lines.get(market) is not None
                            for actual in [case.actual[f"{market}_q1"]]]
                    _set_errors(row, kind, same, suffix="_line_games")
                output.append(row)
    return output


def _set_errors(row: dict, prefix: str, errors: list[float], *, suffix: str = "") -> None:
    mae, rmse, mean = _errors(errors)
    row.update({f"{prefix}_mae{suffix}": mae, f"{prefix}_rmse{suffix}": rmse,
                f"{prefix}_mse{suffix}": None if rmse is None else rmse * rmse})
    if not suffix:
        row[f"{prefix}_mean_error"] = mean


@dataclass(frozen=True, slots=True)
class MarketCase:
    tipoff: datetime
    market: str
    group: str
    tier: str
    kind: str
    priced: dict
    graded: dict
    stale: bool = False


def market_cases(settled: Sequence[Q1Revision]) -> list[MarketCase]:
    cases = []
    for item in settled:
        if item.kind not in ("evaluated", "pending"):
            continue
        group = flag_group(item.entry.get("home_missing"), item.entry.get("away_missing"))
        for market, graded in item.markets.items():
            priced = item.signal["markets"][market]
            cases.append(MarketCase(utc_datetime(item.entry["tipoff_utc"]), market, group,
                                    priced.get("tier") or "PASS", graded["kind"], priced, graded, item.stale))
    return sorted(cases, key=lambda case: (case.tipoff, case.market))


def _market_metrics(rows: Sequence[MarketCase]) -> dict:
    wins = sum(row.graded.get("result") == "WIN" for row in rows)
    losses = sum(row.graded.get("result") == "LOSS" for row in rows)
    decided = wins + losses
    low, high = wilson_interval(wins, decided)
    profit = sum(row.graded["profit"] for row in rows)
    probabilities = [(row.priced["p_over"] / (row.priced["p_over"] + row.priced["p_under"]),
                      row.graded["actual"] > row.priced["line"]) for row in rows
                     if row.priced.get("p_over") is not None and row.graded["result"] != "PUSH"]
    metrics = {
        "settled": len(rows), "wins": wins, "losses": losses, "pushes": len(rows) - decided,
        "hit_rate": wins / decided if decided else None, "hit_rate_low95": low, "hit_rate_high95": high,
        "profit_units": profit, "roi": profit / decided if decided else None,
        "mean_odds": sum(row.priced["odds"] for row in rows) / len(rows) if rows else None,
        "probability_lines": len(probabilities),
    }
    if probabilities:
        clipped = [(min(max(p, 1e-12), 1 - 1e-12), over) for p, over in probabilities]
        metrics.update(
            brier_over=sum((p - over) ** 2 for p, over in clipped) / len(clipped), brier_baseline=0.25,
            log_loss_over=-sum(math.log(p if over else 1 - p) for p, over in clipped) / len(clipped),
            log_loss_baseline=math.log(2),
        )
    return metrics


def _segments(tier: str) -> tuple[str, ...]:
    return ("All lines", tier, *(("A+B",) if tier in ("A", "B") else ()))


def market_evaluation_rows(settled: Sequence[Q1Revision], *, as_of: datetime) -> list[dict]:
    """Hit rate, ROI and P(over) scores per window, market, flag group and tier, with every count shown.

    Rows with data status Fresh are the headline. Lines priced from a stale forecast are counted in
    ``stale_excluded`` and, when there are any, have cumulative rows of their own. Rows with method As recorded grade
    each line with the method it was priced with; the rows of the named methods grade each of them on the same lines,
    over all flag groups. The method with player cases differs from robust bias v1 only on lines with an uncertain or a
    returning player.
    """
    every = market_cases(settled)
    stale = [case for case in every if case.stale]
    evaluated = {item.entry["fixture_id"] for item in settled if item.kind in ("evaluated", "pending")}
    excluded = {item.entry["fixture_id"] for item in settled} - evaluated
    late = {fixture for fixture in excluded
            if all(item.entry["late"] for item in settled if item.entry["fixture_id"] == fixture)}
    fresh = [case for case in every if not case.stale]
    rows = _market_rows(fresh, stale, FRESH_DATA, WINDOWS, as_of)
    rows[0].update(late_excluded=len(late), identity_excluded=len(excluded - late))
    if stale:
        rows += _market_rows(stale, (), STALE_DATA, (None,), as_of)
    both = [case for case in fresh if case.priced.get("shadow")]
    methods = [METHOD, PREVIOUS_METHOD] if both else []
    if any(case.priced.get("cases_method") == CASES_METHOD for case in both):
        methods.append(CASES_METHOD)  # From the first line with an uncertain or a returning player on.
    for method in methods:
        rows += _market_rows([_graded_by(case, method) for case in both], (), FRESH_DATA, (None,), as_of,
                             method=METHOD_LABELS[method], groups=("All",))
    return rows


def _graded_by(case: MarketCase, method: str) -> MarketCase:
    """The same line graded with the side and tier of one of its two stored methods."""
    priced = by_method(case.priced, method)
    graded = case.graded
    if case.kind == "graded":
        result, profit = _outcome(graded["actual"], priced["line"], priced["side"], priced["odds"])
        graded = {**graded, "result": result, "profit": profit}
    return replace(case, priced=priced, tier=priced["tier"], graded=graded)


def _in_row(case: MarketCase, market_group: str, group: str, segment: str) -> bool:
    return ((market_group == "All" or (case.market == "total") == (market_group == "Total"))
            and (group == "All" or case.group == group) and segment in _segments(case.tier))


def _market_rows(cases: Sequence[MarketCase], stale: Sequence[MarketCase], status: str,
                 windows: Sequence[int | None], as_of: datetime, *, method: str = AS_RECORDED,
                 groups: Sequence[str] = FLAG_GROUPS) -> list[dict]:
    stamp = utc_text(as_of)
    output = []
    for market_group in MARKET_GROUPS:
        for group in groups:
            for segment in TIER_SEGMENTS:
                members = [case for case in cases if _in_row(case, market_group, group, segment)]
                graded = [case for case in members if case.kind == "graded"]
                for window in windows:
                    recent = graded if window is None else graded[-window:]
                    row = {"data_status": status, "method": method, "market": market_group, "flag_group": group,
                           "window": "all" if window is None else f"last_{window}", "segment": segment, **_market_metrics(recent),
                           "sample_note": _note(len(recent), window), "as_of_utc": stamp}
                    if window is None:
                        row.update(lines=len(members), pending=sum(case.kind == "pending" for case in members),
                                   no_forecast=sum(case.kind == "no_side" for case in members),
                                   stale_excluded=sum(_in_row(case, market_group, group, segment) for case in stale)
                                   if status == FRESH_DATA and method == AS_RECORDED else None)
                    output.append(row)
    return output


# --- Views -----------------------------------------------------------------------------------------------------


def _market_fields(item: Q1Revision | None) -> dict:
    fields: dict[str, Any] = {}
    for market in MARKETS:
        priced = (item.signal.get("markets") or {}).get(market) if item else None
        graded = item.markets.get(market, {}) if item else {}
        for name in ("line", "edge", "p_over", "p_push", "side", "ev", "min_odds", "fair_line", "tier"):
            fields[f"{market}_{name}"] = priced.get(name) if priced else None
        fields[f"{market}_result"] = graded.get("result")
        fields[f"{market}_tier_reason"] = priced.get("tier_reason") if priced else None
    return {**fields, **_bias_columns(item.signal if item else {}, BIAS_COLUMNS),
            **_player_fields(item.entry if item else {})}


def _player_fields(entry: Mapping) -> dict:
    stored = entry.get("case_players")
    return {"uncertain_players": uncertain_names(stored) or None, "returning_players": return_notes(stored) or None}


def _bias_columns(signal: Mapping, names: Sequence[str]) -> dict:
    """Bias, robust EV and shadow columns of the three markets, with the shared note and methods."""
    details = {market: bias_fields({"status": signal.get("status"), **((signal.get("markets") or {}).get(market) or {})})
               for market in MARKETS}
    priced = [row for row in details.values() if row["ev_robust"] is not None or row["method"]]
    first = priced[0] if priced and any((signal.get("markets") or {}).values()) else {}
    return {**{f"{market}_{name}": row[name] for market, row in details.items() for name in names},
            "bias_note": next((row["bias_note"] for row in priced if row["bias_note"]), None),
            "pricing_method": METHOD_LABELS[signal["cases_method"]] if first and signal.get("cases_method")
            else first.get("method"), "shadow_method": first.get("shadow_method")}


def latest_ridge(snapshot: LedgerSnapshot, fixture: Mapping, before: datetime, version: str | None = None) -> dict | None:
    """The newest Challenger forecast before ``before`` and tipoff, of one version or of any version."""
    rows = [row for row in snapshot.q1_model_forecasts if row["fixture_id"] == fixture["fixture_id"]
            and (version is None or row["model_version"] == version)]
    return latest_forecast(rows, fixture, RIDGE, before)


def _challenger_fields(ridge: Mapping | None, item: Q1Revision | None, active: str) -> dict:
    fields: dict[str, Any] = {"active_q1_model": active}
    if ridge is None:
        return fields
    fields.update(challenger_model_version=ridge["model_version"], challenger_home=ridge["projected_home_q1"],
                  challenger_away=ridge["projected_away_q1"], challenger_total=ridge["projected_total_q1"],
                  challenger_flag_status=ridge["flag_status"], challenger_issued_pl=_poland(ridge["generated_at_utc"]))
    for market in MARKETS:
        line = item.entry.get(f"{market}_line") if item else None
        fields[f"challenger_{market}_edge"] = None if line is None else ridge[f"projected_{market}_q1"] - line
    return fields


def forecast_rows(snapshot: LedgerSnapshot, settled: Sequence[Q1Revision], accepted: Mapping[str, dict], *,
                  now: datetime, message: str = "", active: str = ACTIVE_B0, base: str | None = None,
                  load: ModelLoader | None = None) -> list[dict]:
    """One row per fixture with Q1 forecasts: the latest forecasts before tipoff and the shown input revision."""
    shown = _display(settled)
    fixtures = {row["fixture_id"]: row for row in snapshot.fixtures}
    output = [{"row_type": "status", "message": message, "game_date": now.date().isoformat()}]
    for fixture_id in sorted({row["fixture_id"] for row in snapshot.q1_forecasts}):
        fixture = fixtures.get(fixture_id) or next(row for row in snapshot.q1_forecasts if row["fixture_id"] == fixture_id)
        if not fixture.get("tipoff_utc"):
            continue
        rows = [row for row in snapshot.q1_forecasts if row["fixture_id"] == fixture_id]
        moment = now + timedelta(microseconds=1)
        b0 = shown_b0(rows, fixture, now, base=base, load=load)
        if b0 is None:
            continue
        begun = utc_datetime(fixture["tipoff_utc"]) <= now
        offsets = latest_forecast(rows if base is None or begun else _of_b0(rows, b0), fixture, "b0_offsets", moment)
        item = _present(shown.get(fixture_id), fixture)
        outcome = accepted.get(fixture_id)
        ridge = latest_ridge(snapshot, fixture, moment)
        output.append({
            "row_type": "game", **{key: fixture[key] for key in ("game_date", "fixture_id", "away_team_id",
                                                                   "home_team_id", "tipoff_utc")},
            "matchup": f"{fixture['away_team_id']} @ {fixture['home_team_id']}", "tipoff_pl": _poland(fixture["tipoff_utc"]),
            "source": b0["source"], "base_model_version": b0["base_model_version"],
            "q1_model_version": b0["model_version"], "league_q1_share": b0["league_q1_share"],
            "b0_home": b0["projected_home_q1"], "b0_away": b0["projected_away_q1"], "b0_total": b0["projected_total_q1"],
            "offsets_home": offsets["projected_home_q1"] if offsets else None,
            "offsets_away": offsets["projected_away_q1"] if offsets else None,
            "offsets_total": offsets["projected_total_q1"] if offsets else None,
            "home_missing": offsets.get("home_missing") if offsets else None,
            "away_missing": offsets.get("away_missing") if offsets else None,
            "flag_status": offsets["flag_status"] if offsets else UNCONFIRMED,
            "input_revision": item.entry["revision"] if item else None,
            "priced_variant": item.signal.get("priced_variant") if item else None,
            "signal_status": ("Late input" if item.entry["late"] else item.signal.get("status")) if item else None,
            **_market_fields(item),
            "actual_home_q1": outcome["home_q1"] if outcome else None,
            "actual_away_q1": outcome["away_q1"] if outcome else None,
            "actual_total_q1": outcome["total_q1"] if outcome else None,
            "q1_result_status": outcome["q1_status"] if outcome else None,
            "forecast_issued_pl": _poland(b0["generated_at_utc"]),
            **_challenger_fields(ridge, item, active),
        })
    return output


def journal_rows(settled: Sequence[Q1Revision]) -> list[dict]:
    rows = []
    for item in settled:
        entry, signal = item.entry, item.signal
        row = {
            **{key: entry.get(key) for key in ("fixture_id", "game_date", "away_team_id", "home_team_id", "revision",
                                               "reason", "home_missing", "away_missing", "flag_status", "odds",
                                               "notes", "input_id")},
            "tipoff_pl": _poland(entry["tipoff_utc"]), "recorded_pl": _poland(entry["recorded_at_utc"]),
            "late": "Yes" if entry["late"] else "No", "status": signal.get("status"),
            "priced_variant": signal.get("priced_variant"), "source": signal.get("source"),
            "base_model_version": signal.get("base_model_version"), "q1_model_version": signal.get("q1_model_version"),
            "forecast_issued_pl": _poland(signal.get("forecast_generated_at_utc")),
            "b0_total": (signal.get("b0") or {}).get("total"),
            "offsets_total": (signal.get("b0_offsets") or {}).get("total"),
            "used_in_evaluation": "Yes" if item.used else "No", "evaluation_note": item.note,
        }
        for market in MARKETS:
            priced = (signal.get("markets") or {}).get(market) or {}
            graded = item.markets.get(market, {})
            for name in ("line", "forecast", "edge", "p_over", "p_under", "p_push", "side", "ev", "min_odds",
                         "fair_line", "tier", "tier_reason"):
                row[f"{market}_{name}"] = priced.get(name)
            row.update({f"{market}_actual": graded.get("actual"), f"{market}_result": graded.get("result"),
                        f"{market}_profit": graded.get("profit")})
            row.update({f"{market}_main_{name}": (priced.get("main") or {}).get(name)
                        for name in ("ev_robust", "tier")})
        row.update(_bias_columns(signal, (*BIAS_COLUMNS, *SHADOW_COLUMNS)))
        row.update(_player_fields(entry))
        rows.append(row)
    return sorted(rows, key=lambda row: (row["recorded_pl"], row["fixture_id"], row["revision"]), reverse=True)


def case_rows(snapshot: LedgerSnapshot, settled: Sequence[Q1Revision]) -> list[dict]:
    """The possible lineups of the shown revision of each game, newest date first, with the worst case of each line."""
    fixtures = {row["fixture_id"]: row for row in snapshot.fixtures}
    output = []
    for item in _display(settled).values():
        entry, markets = item.entry, item.signal.get("markets") or {}
        fixture = fixtures.get(entry["fixture_id"])
        if fixture is not None and _present(item, fixture) is None:
            continue
        for number, case in enumerate(item.signal.get("cases") or (), start=1):
            points = case["points"] or {}
            row = {
                "fixture_id": entry["fixture_id"], "game_date": entry["game_date"],
                "matchup": f"{entry['away_team_id']} @ {entry['home_team_id']}", "revision": entry["revision"],
                "case": number, "main": "Yes" if case["main"] else "", "who_plays": case["who_plays"],
                "home_missing": case["home_missing"], "away_missing": case["away_missing"],
                **{f"{market}_q1": points.get(market) for market in MARKETS},
            }
            for market in MARKETS:
                priced = markets.get(market) or {}
                own = (priced.get("cases") or [None] * number)[number - 1] or {}
                row.update({f"{market}_line": priced.get("line"), f"{market}_side": priced.get("side"),
                            f"{market}_ev_robust": own.get("ev_robust"), f"{market}_case_side": own.get("side"),
                            f"{market}_worst": "Yes" if own and priced.get("worst_case") == number - 1 else ""})
            output.append(row)
    output.sort(key=lambda row: (row["fixture_id"], row["case"]))
    return sorted(output, key=lambda row: row["game_date"], reverse=True)


def _names(core: Mapping[tuple[str, str], str], fixture_id: str, side: str) -> str:
    return core.get((fixture_id, side), "")


def fixture_rows(snapshot: LedgerSnapshot, settled: Sequence[Q1Revision], *, now: datetime,
                 core: Mapping[tuple[str, str], str] | None = None) -> list[dict]:
    """Eligible fixtures of the listed NBA dates with stored inputs, used to pre-fill Q1 Inputs."""
    core = core or {}
    shown = _display(settled)
    latest = _latest_inputs(snapshot.q1_inputs)
    candidates = [fixture for fixture in snapshot.fixtures
                  if fixture.get("tipoff_utc") and eligible_fixture(fixture)]
    dates = input_dates(now)
    output = []
    for fixture in candidates:
        if nba_date(fixture) not in dates:
            continue
        tipoff = fixture["tipoff_utc"]
        stored = latest.get(fixture["fixture_id"])
        if stored is not None and not same_meeting(stored, fixture):
            stored = None  # The flags and lines of another date: this one needs its own.
        item = _present(shown.get(fixture["fixture_id"]), fixture)
        if stored is None:
            status = "No Q1 inputs stored"
        elif stored["late"]:
            status = f"Late input stored (r{stored['revision']})"
        else:
            flags = f"flags {stored['home_missing'] or '?'}/{stored['away_missing'] or '?'} {stored['flag_status']}"
            tiers = ", ".join(f"{market} {priced['tier']}" for market, priced in
                              ((item.signal.get("markets") or {}) if item else {}).items() if priced)
            uncertain, returns = uncertain_names(stored.get("case_players")), return_notes(stored.get("case_players"))
            status = f"Stored r{stored['revision']}: {flags}" + "".join(
                f"; {part}" for part in (tiers, f"uncertain: {uncertain}" if uncertain else "", returns) if part)
        output.append({
            **{key: fixture.get(key) for key in ("fixture_id", "game_date", "away_team_id", "home_team_id",
                                                 "tipoff_utc", "fixture_state")},
            "tipoff_pl": _poland(tipoff),
            **{f"stored_{name}": stored.get(name) if stored else None for name in INPUT_FIELDS},
            "revision": stored["revision"] if stored else None, "status": status,
            "home_core_players": _names(core, fixture["fixture_id"], "home"),
            "away_core_players": _names(core, fixture["fixture_id"], "away"),
        })
    return sorted(output, key=lambda row: (row["tipoff_utc"], row["fixture_id"]))


def results_rows(snapshot: LedgerSnapshot, accepted: Mapping[str, dict], conflicts: Sequence[dict]) -> list[dict]:
    latest = latest_q1_results(snapshot)
    fixtures = {row["fixture_id"]: row for row in snapshot.fixtures}
    open_conflicts = {row["fixture_id"]: row for row in conflicts}
    unusable = q1_of_another_final(snapshot, accepted, conflicts)
    output = []
    for fixture_id in sorted({key[0] for key in latest}):
        fixture = fixtures.get(fixture_id)
        if fixture is None:
            continue
        api, espn = latest.get((fixture_id, "balldontlie")), latest.get((fixture_id, "espn"))
        outcome, conflict = accepted.get(fixture_id), open_conflicts.get(fixture_id)
        output.append({
            "fixture_id": fixture_id, "game_date": fixture["game_date"],
            "matchup": f"{fixture['away_team_id']} @ {fixture['home_team_id']}", "tipoff_pl": _poland(fixture.get("tipoff_utc")),
            "balldontlie_home_q1": api["home_q1"] if api else None, "balldontlie_away_q1": api["away_q1"] if api else None,
            "espn_home_q1": espn["home_q1"] if espn else None, "espn_away_q1": espn["away_q1"] if espn else None,
            "home_q1": outcome["home_q1"] if outcome else None, "away_q1": outcome["away_q1"] if outcome else None,
            "total_q1": outcome["total_q1"] if outcome else None,
            "q1_status": outcome["q1_status"] if outcome else "Open conflict" if conflict else (
                OTHER_FINAL if fixture_id in unusable else "Final score pending"),
            "conflict_id": conflict["conflict_id"] if conflict else None,
        })
    return sorted(output, key=lambda row: (row["game_date"], row["fixture_id"]), reverse=True)


def _of_b0(rows: Iterable[dict], b0: Mapping) -> list[dict]:
    """The rows of the Q1 model that issued ``b0``."""
    return [row for row in rows if row["model_version"] == b0["model_version"]]


def _upcoming(snapshot: LedgerSnapshot, now: datetime, base: str | None, load: ModelLoader) -> list[tuple[dict, dict]]:
    pairs = []
    for fixture in snapshot.fixtures:
        tipoff = fixture.get("tipoff_utc")
        if not tipoff or utc_datetime(tipoff) <= now or fixture.get("fixture_state") in INACTIVE_STATES:
            continue
        b0 = pricing_b0(snapshot.q1_forecasts, fixture, now + timedelta(microseconds=1), base=base, load=load)
        if b0 is not None:
            pairs.append((fixture, b0))
    return pairs


def _grid(fixture: Mapping, stored: Mapping | None, model, *, label: str, home_base: float, away_base: float,
          source: str) -> list[dict]:
    rows = []
    for home in BUCKET_LABELS:
        for away in BUCKET_LABELS:
            home_shift, away_shift = model.shifts(bucket_value(home), bucket_value(away))
            entered = bool(stored and not stored["late"] and (stored.get("home_missing"), stored.get("away_missing"))
                           == (home, away))
            rows.append({
                **{key: fixture[key] for key in ("fixture_id", "game_date")},
                "matchup": f"{fixture['away_team_id']} @ {fixture['home_team_id']}", "model": label,
                "home_missing": home, "away_missing": away, "home_q1": home_base + home_shift,
                "away_q1": away_base + away_shift, "total_q1": home_base + home_shift + away_base + away_shift,
                "entered": "Yes" if entered else "", "source": source, "q1_model_version": model.model_version,
            })
    return rows


def scenario_rows(snapshot: LedgerSnapshot, *, now: datetime, load: ModelLoader,
                  base: str | None = None) -> list[dict]:
    """Home bucket x away bucket Q1 forecasts for each upcoming fixture: B0+offsets from its B0 forecast and the
    Challenger from its own forecast with both buckets at 0."""
    latest = _latest_inputs(snapshot.q1_inputs)
    output = []
    for fixture in snapshot.fixtures:
        tipoff = fixture.get("tipoff_utc")
        if not tipoff or utc_datetime(tipoff) <= now or fixture.get("fixture_state") in INACTIVE_STATES:
            continue
        moment = now + timedelta(microseconds=1)
        stored = latest.get(fixture["fixture_id"])
        stored = stored if stored is not None and same_meeting(stored, fixture) else None
        b0 = shown_b0((row for row in snapshot.q1_forecasts if row["fixture_id"] == fixture["fixture_id"]), fixture, now,
                      base=base, load=load)
        ridge = latest_ridge(snapshot, fixture, moment)
        for row, label in ((b0, MODEL_LABELS["b0_offsets"]), (ridge, MODEL_LABELS[RIDGE])):
            if row is None:
                continue
            try:
                model = load(row["model_version"])
            except (OSError, ValueError, KeyError):
                continue
            home_base, away_base = ((row["projected_home_q1"], row["projected_away_q1"]) if row is b0
                                    else (row["base_home_q1"], row["base_away_q1"]))
            output.extend(_grid(fixture, stored, model, label=label, home_base=home_base, away_base=away_base,
                                source=row["source"]))
    return output


def ladder_rows(snapshot: LedgerSnapshot, settled: Sequence[Q1Revision], *, now: datetime,
                load: ModelLoader, active: str = ACTIVE_B0, settings: Q1Settings = Q1Settings(),
                base: str | None = None) -> list[dict]:
    """Alternative lines around the fair line of each entered market, priced with the active Q1 model.
    Display only, never graded."""
    shown = _display(settled)
    book = BiasBook(snapshot, min_games=settings.bias_min_games, level=settings.credible_level)
    output = []
    for fixture, b0 in _upcoming(snapshot, now, base, load):
        item = _present(shown.get(fixture["fixture_id"]), fixture)
        if item is None or item.entry["late"]:
            continue
        rows = [row for row in snapshot.q1_forecasts if row["fixture_id"] == fixture["fixture_id"]]
        moment = now + timedelta(microseconds=1)
        offsets = latest_forecast(rows if base is None else _of_b0(rows, b0), fixture, "b0_offsets", moment)
        ridge = None if active == ACTIVE_B0 else latest_ridge(snapshot, fixture, moment, active)
        variant, priced = _priced_rows(active, item.entry["flag_status"] == CONFIRMED, b0, offsets,
                                       [ridge] if ridge else [])
        model, status = _priced_model(load, priced)
        if status != PRICED or book.freshness.is_stale(priced):
            continue
        for market in MARKETS:
            entered = item.entry.get(f"{market}_line")
            if entered is None:
                continue
            residuals = model.distribution(priced["source"], variant, market)
            value = float(priced[f"projected_{market}_q1"])
            bias = book.posterior(q1_family(priced["source"], variant), market)
            fair = mixture_fair_line(residuals, value, bias)
            for offset in LADDER_OFFSETS:
                line = _round_half(fair) + offset
                if line <= 0:
                    continue
                p_over, p_under, p_push = mixture_probabilities(residuals, value, line, bias)
                output.append({
                    **{key: fixture[key] for key in ("fixture_id", "game_date")},
                    "matchup": f"{fixture['away_team_id']} @ {fixture['home_team_id']}", "market": MARKET_LABELS[market],
                    "offset": offset, "line": line, "p_over": p_over, "p_under": p_under, "p_push": p_push,
                    "min_odds_over": minimum_odds(p_over, p_push), "min_odds_under": minimum_odds(p_under, p_push),
                    "fair_line": fair, "entered_line": entered, "priced_variant": variant,
                })
    return output


def write_q1_views(output: Path, snapshot: LedgerSnapshot, *, now: datetime, load: ModelLoader,
                   core: Mapping[tuple[str, str], str] | None = None, message: str = "",
                   active: str = ACTIVE_B0, settings: Q1Settings = Q1Settings(), base: str | None = None,
                   start: date | None = None) -> dict:
    """Write every Q1 export, with the closing-line views, and return the counts shown on the Control Panel."""
    from .closing_lines import write_clv_views
    from .promised import write_promised

    accepted, conflicts = q1_outcomes(snapshot)
    settled = settle_q1(snapshot, accepted)
    write_csv(output / FORECAST_FILE, FORECAST_COLUMNS, forecast_rows(snapshot, settled, accepted, now=now,
                                                                      message=message, active=active, base=base,
                                                                      load=load))
    write_csv(output / FIXTURES_FILE, FIXTURE_COLUMNS, fixture_rows(snapshot, settled, now=now, core=core))
    write_csv(output / JOURNAL_FILE, JOURNAL_COLUMNS, journal_rows(settled))
    write_csv(output / CASE_FILE, CASE_COLUMNS, case_rows(snapshot, settled))
    write_csv(output / RECORD_FILE, RECORD_COLUMNS, record_rows(snapshot))
    write_csv(output / EVALUATION_FILE, EVALUATION_COLUMNS, evaluation_rows(snapshot, as_of=now))
    write_csv(output / POINT_FILE, POINT_COLUMNS,
              point_evaluation_rows(point_cases(snapshot, accepted, settled), as_of=now))
    write_csv(output / MARKET_FILE, MARKET_COLUMNS, market_evaluation_rows(settled, as_of=now))
    write_csv(output / RESULTS_FILE, RESULT_COLUMNS, results_rows(snapshot, accepted, conflicts))
    write_csv(output / SCENARIO_FILE, SCENARIO_COLUMNS, scenario_rows(snapshot, now=now, load=load, base=base))
    write_csv(output / LADDER_FILE, LADDER_COLUMNS, ladder_rows(snapshot, settled, now=now, load=load,
                                                                active=active, settings=settings, base=base))
    write_clv_views(output, snapshot, now=now, start=start)
    write_promised(output, snapshot, now=now)
    return {
        "q1_inputs_stored": len(snapshot.q1_inputs), "q1_forecasts_stored": len(snapshot.q1_forecasts),
        "q1_challenger_forecasts_stored": len(snapshot.q1_model_forecasts),
        "q1_settled_lines": sum(market["kind"] == "graded" for item in settled for market in item.markets.values()
                                if not item.stale),
        "q1_stale_inputs": sum(item.stale for item in settled),
        "q1_results_accepted": len(accepted), "q1_conflicts": len(conflicts),
    }


def registry_loader(data_dir: Path) -> ModelLoader:
    """Load each registered Q1 model version at most once per run, with checksum verification."""
    from .model_registry import load_q1_version

    cache: dict[str, Any] = {}

    def load(version: str) -> "Q1Model | Q1Challenger":
        if version not in cache:
            try:
                cache[version] = load_q1_version(data_dir, version)
            except (OSError, ValueError) as error:
                cache[version] = error
        if isinstance(cache[version], Exception):
            raise cache[version]
        return cache[version]

    return load
