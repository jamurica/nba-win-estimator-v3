"""Drift warnings for the live ensemble (Stage 10, question A5): warnings only, never an automatic action.

Two checks are written to drift_warnings.csv in every Daily Update:

* Log loss: the mean log loss of the live ensemble's home-win probability over its last 100 settled games, against
  the pooled per-game log loss of the issued probability in the 2020-21 to 2025-26 study seasons plus 2.576 standard
  errors of a 100-game mean (drift_reference.json). Only forecasts of the Active version issued while it was Active
  count, so the count starts again after each activation or rollback; each game uses the version's newest fresh
  forecast before tipoff. Candidate forecasts never count.
* Total bias: the median total error of the ensemble over the last 30 NBA dates (the evidence the line pricing uses,
  at least 30 games), against zero, with the season-to-season spread of earlier seasons and the median's own standard
  error: it warns when |b| > 2.576 x sqrt(v0 + SE^2).

The log-loss limit, about 0.721, lies above the 0.693 of a coin flip. Since 2026-12-28 the row carries a note while the
value is worse than 0.693 and not above the limit. The note is information; the pre-registered limit is unchanged.

The total MAE alarm of the study was dropped: it never fired there, so it is too insensitive to be useful.
"""

import json
import math
from collections.abc import Mapping
from datetime import datetime
from functools import cache
from pathlib import Path

from .bias_pricing import ENSEMBLE, BiasBook, Prior, read_table
from .current_data import utc_datetime
from .forecast_ledger import LedgerSnapshot, utc_text, write_csv
from .freshness import FreshnessIndex
from .total_shrink import season_of

REFERENCE_FILE = Path(__file__).with_name("drift_reference.json")
DRIFT_FILE = "drift_warnings.csv"
DRIFT_COLUMNS = (
    "check", "state", "value", "limit", "games", "needed", "first_game", "last_game", "model_version", "reference",
    "explanation", "note", "as_of_utc",
)
Z = 2.576
WINDOW = 100
COIN_FLIP = math.log(2)  # The log loss of saying 50% before every game, about 0.693.
CLIP = 1e-6
WARNING, WITHIN, NOT_ENOUGH = "Warning", "Within limits", "Not enough games"
LOG_LOSS, TOTAL_BIAS = "Log loss (last 100 games)", "Total bias (last 30 NBA dates)"
EXPLAIN = {
    LOG_LOSS: ("Mean log loss of the live ensemble's home-win probability over its last {window} settled games. "
               "A warning means it is clearly worse than in the study seasons: check the inputs and consider "
               "training a new version. It changes nothing by itself."),
    TOTAL_BIAS: ("Median of actual minus forecast total over the last 30 NBA dates. A warning means the totals are "
                 "off by more than ordinary season-to-season drift. The stored line prices already allow for bias; "
                 "nothing changes by itself."),
}

COIN_FLIP_NOTE = ("The mean log loss of the last {window} games is {value:.4f}. That is worse than a coin flip: 50% for every "
                  "game gives {coin:.4f}. This is information, given before the warning at {limit:.3f}, which is unchanged. "
                  "Nothing changes by itself.")


@cache
def reference() -> dict:
    return json.loads(REFERENCE_FILE.read_text(encoding="utf-8"))


def _row(check: str, state: str, *, as_of: datetime, **fields) -> dict:
    return {"check": check, "state": state, "explanation": EXPLAIN[check].format(window=WINDOW),
            "as_of_utc": utc_text(as_of), **fields}


def _identity(row: Mapping) -> tuple:
    return row["game_date"], row["home_team_id"], row["away_team_id"]


def settled_pairs(snapshot: LedgerSnapshot, version: str, since: datetime | None = None) -> list[tuple[dict, dict]]:
    """Settled games with the version's newest fresh prospective forecast before tipoff, in tipoff order."""
    freshness = FreshnessIndex(snapshot)
    finals = {row["fixture_id"]: row for row in snapshot.results
              if row.get("tipoff_utc") and row.get("result_status") != "conflict"}
    newest: dict[str, dict] = {}
    for row in snapshot.forecasts:
        if (row.get("variant") != ENSEMBLE or row.get("forecast_kind", "prospective") != "prospective"
                or row.get("ensemble_model_version") != version):
            continue
        final = finals.get(row["fixture_id"])
        if final is None or _identity(row) != _identity(final):
            continue
        issued = utc_datetime(row["generated_at_utc"])
        if since is not None and issued < since:
            continue
        if issued >= min(utc_datetime(row["tipoff_utc"]), utc_datetime(final["tipoff_utc"])) \
                or freshness.is_stale(row):
            continue
        held = newest.get(row["fixture_id"])
        if held is None or (issued, row["forecast_id"]) > (utc_datetime(held["generated_at_utc"]), held["forecast_id"]):
            newest[row["fixture_id"]] = row
    pairs = [(finals[fixture_id], row) for fixture_id, row in newest.items()]
    return sorted(pairs, key=lambda pair: (utc_datetime(pair[0]["tipoff_utc"]), pair[0]["fixture_id"]))


def _loss(final: Mapping, forecast: Mapping) -> float:
    p = min(max(float(forecast["p_selected_home"]), CLIP), 1 - CLIP)
    return -math.log(p) if final["home_score"] > final["away_score"] else -math.log1p(-p)


def log_loss_check(snapshot: LedgerSnapshot, version: str | None, *, as_of: datetime,
                   since: datetime | None = None) -> dict:
    body = reference()["log_loss"]
    limit = body["mean"] + Z * body["sd"] / math.sqrt(WINDOW)
    label = f"{body['mean']:.4f} (2020-21 to 2025-26, {body['games']:,} games)"
    pairs = settled_pairs(snapshot, version, since) if version else []
    common = {"limit": limit, "needed": WINDOW, "model_version": version, "reference": label}
    if len(pairs) < WINDOW:
        return _row(LOG_LOSS, NOT_ENOUGH, as_of=as_of, games=len(pairs), **common)
    recent = pairs[-WINDOW:]
    value = sum(_loss(final, forecast) for final, forecast in recent) / WINDOW
    note = COIN_FLIP_NOTE.format(window=WINDOW, value=value, coin=COIN_FLIP, limit=limit) \
        if COIN_FLIP + 1e-9 < value <= limit else ""
    return _row(LOG_LOSS, WARNING if value > limit else WITHIN, as_of=as_of, value=value, games=WINDOW, note=note,
                first_game=recent[0][0]["game_date"], last_game=recent[-1][0]["game_date"], **common)


def prior_before(season: int) -> Prior | None:
    rows = [row for row in read_table()["families"]["ensemble"]["total"] if row["season_end_year"] < season]
    if len(rows) < 2:
        return None
    return Prior.from_seasons([row["median"] for row in rows], [row["se"] for row in rows])


def total_bias_check(snapshot: LedgerSnapshot, *, as_of: datetime, book: BiasBook | None = None) -> dict:
    evidence = (book or BiasBook(snapshot)).evidence(ENSEMBLE)
    prior = prior_before(season_of(as_of.date()))
    common = {"games": evidence.games, "needed": evidence.needed, "first_game": evidence.first or None,
              "last_game": evidence.last or None, "reference": "0 points"}
    if evidence.median is None or prior is None:
        return _row(TOTAL_BIAS, NOT_ENOUGH, as_of=as_of, **common)
    limit = Z * math.sqrt(prior.variance + evidence.se ** 2)
    return _row(TOTAL_BIAS, WARNING if abs(evidence.median) > limit else WITHIN, as_of=as_of, value=evidence.median,
                limit=limit, **common)


def drift_rows(snapshot: LedgerSnapshot, version: str | None, *, as_of: datetime,
               since: datetime | None = None) -> list[dict]:
    return [log_loss_check(snapshot, version, as_of=as_of, since=since), total_bias_check(snapshot, as_of=as_of)]


def write_drift_warnings(output: Path, snapshot: LedgerSnapshot, version: str | None, *, as_of: datetime,
                         since: datetime | None = None) -> list[dict]:
    rows = drift_rows(snapshot, version, as_of=as_of, since=since)
    write_csv(output / DRIFT_FILE, DRIFT_COLUMNS, rows)
    return rows
