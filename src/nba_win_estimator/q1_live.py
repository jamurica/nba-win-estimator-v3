"""Daily Q1 issuance, Q1 score observations and core-player lists for the Q1 Inputs sheet.

Every Daily Update that issues full-game forecasts also issues B0, B0+offsets and the Q1 Challenger for each
regular-season fixture at a home venue, at the same issuance time. B0 uses the ensemble's home and away points when
the ensemble row of this update exists and the active Champion's points otherwise (``fallback_v3``). The Challenger
is a standalone Ridge on pregame features; a failure to issue it never blocks B0. Q1 scores are observed from
BALLDONTLIE period fields and from the ESPN schedule linescores, and both are stored for reconciliation.
"""

import csv
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import roster, season_players
from .current_data import (
    FINAL,
    LEAGUE_ZONE,
    SUPPORTED_SEASON,
    GameObservation,
    utc_datetime,
)
from .data import Game
from .forecast_ledger import LedgerSnapshot, Q1Records, append_q1_records, utc_text
from .freshness import assess
from .player_status import appearance_rows, listed_players
from .q1_market import (
    ACTIVE_B0,
    b0_row,
    eligible_fixture,
    latest_input,
    offsets_row,
    result_rows,
    ridge_row,
)
from .q1_operational import Q1Model, league_share
from .v41_market import counted_from

if TYPE_CHECKING:
    from .features import FeatureRow
    from .q1_challenger import Q1Challenger

CORE_FILE = "q1_core_players.csv"
CORE_COLUMNS = (
    "fixture_id", "game_date", "side", "team_id", "rank", "athlete_name", "window_minutes", "window_games",
    "window_start", "window_end", "core_source", "boxes_through",
)
# The eight players of each team by minutes and its long absences. The core lists above stay as they were.
LIST_FILE = "q1_player_list.csv"
LIST_COLUMNS = (
    "fixture_id", "game_date", "side", "team_id", "rank", "athlete_id", "athlete_name", "player_group",
    "missed_games", "first_missed", "returned_on", "window_minutes", "window_games", "window_start", "window_end",
    "core_source", "boxes_through",
    # Appended in v5.7.0: his team's latest games in a row without him, and his minutes before a long absence.
    "missed_last", "minutes_before",
)
CORE_DAYS = 7
NO_MODEL = "No Q1 model is registered for this NBA date. Run 16 Fit Q1 Model."
NO_BASE_MODEL = ("No Q1 B0 model is fitted on the Active ensemble {version}. Q1 has no forecasts and no prices "
                 "until 16 Fit Q1 Model fits one; a B0 of another base is never used.")
NO_CHALLENGER = "No Q1 Challenger is registered for this NBA date. Run 17 Train Q1 Challenger."


@dataclass(slots=True)
class Q1Context:
    """Inputs read once per update: the B0 model, the Challenger, the active Q1 model, verified Q1 labels and
    player boxes."""

    model: Q1Model | None = None
    challenger: "Q1Challenger | None" = None
    active: str = ACTIVE_B0
    base: str | None = None  # The ensemble whose Q1 forecasts may price a new line (model_registry.pricing_base).
    unfitted: str = ""  # Why no Q1 forecast can rest on that ensemble yet: no Q1 model is fitted on it.
    advanced: Any = None
    messages: list[str] = field(default_factory=list)
    labels: dict = field(default_factory=dict)
    label_observed: dict[int, str] = field(default_factory=dict)
    index: Any = None
    boxes_through: str = ""
    freshness: dict = field(default_factory=dict)

    @property
    def message(self) -> str:
        return " ".join(self.messages)


def unfitted(model, base: str | None) -> str:
    """What a new Q1 line waits for when the Active ensemble has no Q1 model of its own, for example after a rollback
    without Q1. A Daily Update alone cannot help there."""
    return "" if model is not None or not base else (
        f"Run 16 Fit Q1 Model and then Daily Update first: no Q1 model is fitted on the Active ensemble {base}. The entry "
        "is not stored and stays on the Inputs page")


def open_q1(data_dir: Path, day, history: Sequence[Game], advanced, *, as_of: datetime, online: bool) -> Q1Context:
    """Load the active Q1 model, the Q1 labels of the current and previous season and the core-player index.

    Each failure is reported and leaves the rest available: issuance needs the model and the labels, the core
    lists need the player boxes.
    """
    from .model_registry import (
        active_q1,
        active_q1_base,
        any_q1_model,
        load_q1_challenger,
        load_q1_model,
        pricing_base,
    )
    from .q1_absence import CoreIndex
    from .q1_data import download_player_boxes, load_player_boxes, q1_labels
    from .v40_data import _read_manifest, load_advanced

    context = Q1Context()
    try:
        base = active_q1_base(data_dir, day, as_of=as_of)
        context.base = pricing_base(data_dir, day, as_of=as_of)
        context.model = load_q1_model(data_dir, day, as_of=as_of)
        context.unfitted = unfitted(context.model, context.base)
        missing = None
        if context.model is None:
            missing = NO_BASE_MODEL.format(version=base) if base and any_q1_model(data_dir, day, as_of=as_of) \
                else NO_MODEL
    except (OSError, ValueError):
        context.messages.append("The registered Q1 model could not be verified.")
    else:
        if missing:
            context.messages.append(missing)
    try:
        context.challenger = load_q1_challenger(data_dir, day, as_of=as_of)
    except (OSError, ValueError):
        context.messages.append("The registered Q1 Challenger could not be verified.")
    else:
        if context.challenger is None:
            context.messages.append(NO_CHALLENGER)
    try:
        context.active = active_q1(data_dir)
    except (OSError, ValueError) as error:
        context.messages.append(f"The active Q1 model could not be read; B0 prices the lines. {error}")
    seasons = {SUPPORTED_SEASON - 1, SUPPORTED_SEASON}
    games = [game for game in history if game.season_end_year in seasons and game.game_date < day]
    try:
        if advanced is None:
            advanced = load_advanced(data_dir, history)
        context.advanced = advanced
        context.freshness = assess(history, getattr(advanced, "games", {}), day)
        context.labels, report = q1_labels(data_dir, games, advanced)
        for year in seasons:
            if str(year) in report and report[str(year)].get("schedule_sha256"):
                context.label_observed[year] = _read_manifest(data_dir / "v40", year)["assets"]["schedule"][
                    "extracted_at_utc"]
    except (OSError, ValueError, KeyError):
        context.messages.append("Verified ESPN Q1 scores are unavailable.")
        return context
    if online:
        try:
            download_player_boxes(data_dir, [SUPPORTED_SEASON], refresh=True)
        except (OSError, ValueError):
            context.messages.append("The ESPN player boxes could not be refreshed. Core lists use the last snapshot.")
    try:
        boxes, report = load_player_boxes(data_dir, games, advanced, context.labels)
        context.index = CoreIndex(boxes)
        context.boxes_through = report["seasons"].get(str(SUPPORTED_SEASON), {}).get("latest_valid_date") or ""
    except (OSError, ValueError, KeyError):
        context.messages.append("Core-player lists are unavailable.")
    return context


# --- Issuance --------------------------------------------------------------------------------------------------


def base_rows(champion_rows: Iterable[dict], ensemble_rows: Iterable[dict]) -> dict[str, tuple[str, dict]]:
    """The full-game forecast each fixture's B0 scales: the ensemble row of this update, else the Champion's."""
    bases: dict[str, tuple[str, dict]] = {}
    for row in champion_rows:
        if row.get("projected_home_points") is not None and row.get("projected_away_points") is not None:
            bases[row["fixture_id"]] = ("fallback_v3", row)
    for row in ensemble_rows:
        if row.get("variant") == "ensemble" and row.get("projected_home_points") is not None \
                and row.get("projected_away_points") is not None:
            bases[row["fixture_id"]] = ("ensemble", row)
    return bases


def _issuable(fixtures: Mapping[str, dict], observation: GameObservation, issued_at: datetime) -> dict | None:
    stored = fixtures.get(observation.fixture.game_id)
    if stored is None or not eligible_fixture(stored) or not stored.get("tipoff_utc") \
            or utc_datetime(stored["tipoff_utc"]) <= issued_at:
        return None
    return stored


def plan_issue(
    snapshot: LedgerSnapshot, *, upcoming: Sequence[GameObservation], bases: Mapping[str, tuple[str, dict]],
    model: Q1Model | None, history: Sequence[Game], labels: Mapping, issued_at: datetime,
    freshness: Mapping | None = None,
) -> tuple[list[dict], list[dict]]:
    """B0 and B0+offsets rows for each eligible upcoming fixture, and the fixtures skipped with a reason."""
    if model is None:
        return [], []
    fixtures = {row["fixture_id"]: row for row in snapshot.fixtures}
    shares: dict[tuple, dict] = {}
    rows, skipped = [], []
    for observation in upcoming:
        fixture = observation.fixture
        stored = _issuable(fixtures, observation, issued_at)
        if stored is None:
            continue
        base = bases.get(fixture.game_id)
        if base is None:
            skipped.append({"fixture_id": fixture.game_id, "message": "No full-game forecast in this update"})
            continue
        key = (fixture.season_end_year, fixture.game_date)
        if key not in shares:
            shares[key] = league_share(history, labels, fixture)
        source, forecast = base
        try:
            b0 = b0_row(stored, base_forecast_id=forecast["forecast_id"], base_version=forecast["model_version"],
                        base_sha256=forecast["model_parameters_sha256"],
                        home_points=float(forecast["projected_home_points"]),
                        away_points=float(forecast["projected_away_points"]), source=source, share=shares[key],
                        model=model, issued_at=issued_at, freshness=freshness)
        except ValueError as error:
            skipped.append({"fixture_id": fixture.game_id, "message": str(error)})
            continue
        entry = latest_input(snapshot.q1_inputs, stored, issued_at)
        rows.extend((b0, offsets_row(b0, entry, model, issued_at)))
    return rows, skipped


def plan_challenger(
    snapshot: LedgerSnapshot, *, upcoming: Sequence[GameObservation], model: "Q1Challenger",
    features: Mapping[str, "FeatureRow"], issued_at: datetime, freshness: Mapping | None = None,
) -> tuple[list[dict], list[dict]]:
    """Challenger rows for each eligible upcoming fixture with pregame features, with the latest typed flags."""
    from .q1_challenger import feature_sha256

    fixtures = {row["fixture_id"]: row for row in snapshot.fixtures}
    rows, skipped = [], []
    for observation in upcoming:
        stored = _issuable(fixtures, observation, issued_at)
        if stored is None:
            continue
        row = features.get(stored["fixture_id"])
        if row is None:
            skipped.append({"fixture_id": stored["fixture_id"], "message": "No Q1 Challenger features in this update"})
            continue
        base = model.base([row])[0]
        entry = latest_input(snapshot.q1_inputs, stored, issued_at)
        rows.append(ridge_row(stored, model=model, base=(float(base[0]), float(base[1])),
                              feature_sha256=feature_sha256(row), entry=entry, generated_at=issued_at,
                              freshness=freshness))
    return rows, skipped


# --- Q1 observations -------------------------------------------------------------------------------------------


def api_reports(observations: Iterable[GameObservation]) -> list[dict]:
    """BALLDONTLIE finals whose period scores sum to the final score."""
    reports = []
    for row in observations:
        score = row.q1_score
        if row.state != FINAL or score is None:
            continue
        reports.append({
            "fixture_id": row.fixture.game_id, "source": "balldontlie", "home_q1": score[0], "away_q1": score[1],
            "home_score": row.home_score, "away_score": row.away_score, "home_periods": row.home_periods,
            "away_periods": row.away_periods, "observed_at_utc": utc_text(row.observed_at),
            "evidence": {"snapshot_sha256": row.snapshot_sha256},
        })
    return reports


def espn_reports(context: Q1Context, games: Iterable[Game]) -> list[dict]:
    """ESPN schedule linescores already verified against the canonical final score."""
    reports = []
    for game in games:
        label = context.labels.get(game.game_id)
        observed = context.label_observed.get(game.season_end_year)
        if label is None or not observed:
            continue
        reports.append({
            "fixture_id": game.game_id, "source": "espn", "home_q1": label.home_q1, "away_q1": label.away_q1,
            "home_score": game.home_score, "away_score": game.away_score, "home_periods": label.home_periods,
            "away_periods": label.away_periods, "observed_at_utc": utc_text(utc_datetime(observed)),
            "evidence": {"schedule_sha256": label.schedule_sha256, "espn_game_id": label.espn_game_id,
                         "join": label.join},
        })
    return reports


def _tracked(snapshot: LedgerSnapshot) -> set[str]:
    return {row["fixture_id"] for row in (*snapshot.q1_forecasts, *snapshot.q1_model_forecasts, *snapshot.q1_inputs)}


def record_q1(
    ledger: Path, *, reports: Sequence[dict], now: datetime, issue: dict | None = None,
    backup_dir: Path | None = None, index: Any = None,
) -> tuple[LedgerSnapshot, dict]:
    """Append new Q1 observations for fixtures with Q1 forecasts or inputs and, with ``issue``, this update's
    Q1 forecasts. ``issue`` holds the keyword arguments of :func:`plan_issue` except the snapshot, and optionally
    ``challenger``: the keyword arguments of :func:`plan_challenger` other than the shared ones. ``index`` holds the
    player boxes that say whether the players with a stored status appeared."""

    def plan(snapshot: LedgerSnapshot) -> tuple[Q1Records, dict]:
        options = dict(issue or {})
        challenger = options.pop("challenger", None)
        forecasts, skipped = plan_issue(snapshot, **options) if options else ([], [])
        ridges, ridge_skipped = plan_challenger(
            snapshot, upcoming=options["upcoming"], issued_at=options["issued_at"], freshness=options.get("freshness"),
            **challenger,
        ) if challenger else ([], [])
        tracked = _tracked(snapshot) | {row["fixture_id"] for row in (*forecasts, *ridges)}
        stamp = utc_text(now)
        observed = [row for row in reports if row["fixture_id"] in tracked and row["observed_at_utc"] <= stamp]
        results = result_rows(snapshot, observed, now=now)
        appearances = appearance_rows(snapshot, index, now=now)
        return Q1Records(forecasts=forecasts, results=results, model_forecasts=ridges, appearances=appearances), {
            "q1_forecasts_issued": sum(row["variant"] == "b0" for row in forecasts),
            "q1_fallback_forecasts": sum(row["variant"] == "b0" and row["source"] == "fallback_v3" for row in forecasts),
            "q1_challenger_issued": len(ridges), "q1_skipped": [*skipped, *ridge_skipped],
            "q1_results_recorded": len(results),
        }

    return append_q1_records(ledger, plan, now=now, backup_dir=backup_dir)


# --- Core-player lists -----------------------------------------------------------------------------------------


def _listed_fixtures(snapshot: LedgerSnapshot, now: datetime) -> list[dict]:
    """The eligible fixtures of the next week."""
    return [fixture for fixture in snapshot.fixtures if fixture.get("tipoff_utc") and eligible_fixture(fixture)
            and now <= utc_datetime(fixture["tipoff_utc"]) <= now + timedelta(days=CORE_DAYS)]


def core_lists(context: Q1Context, snapshot: LedgerSnapshot, *, now: datetime) -> tuple[list[dict], dict]:
    """Core players of each eligible fixture in the next week, from player boxes on earlier NBA dates only."""
    if context.index is None:
        return [], {}
    rows, names = [], {}
    for fixture in _listed_fixtures(snapshot, now):
        day = datetime.fromisoformat(fixture["game_date"]).date()
        for side in ("home", "away"):
            team = fixture[f"{side}_team_id"]
            core = context.index.core(team, fixture["season_end_year"], day)
            names[(fixture["fixture_id"], side)] = ", ".join(player.name or player.athlete_id
                                                             for player in core.players)
            rows.extend({
                "fixture_id": fixture["fixture_id"], "game_date": fixture["game_date"], "side": side, "team_id": team,
                "rank": player.rank, "athlete_name": player.name, "window_minutes": round(player.window_minutes, 1),
                "window_games": player.window_games,
                "window_start": core.window_start.isoformat() if core.window_start else "",
                "window_end": core.window_end.isoformat() if core.window_end else "", "core_source": core.source,
                "boxes_through": context.boxes_through,
            } for player in core.players)
    rows.sort(key=lambda row: (row["game_date"], row["fixture_id"], row["side"] != "away", row["rank"]))
    return rows, names


def player_lists(context: Q1Context, snapshot: LedgerSnapshot, *, now: datetime) -> list[dict]:
    """The eight players and the long absences of both teams of each eligible fixture in the next week."""
    if context.index is None:
        return []
    rows = []
    for fixture in _listed_fixtures(snapshot, now):
        day = datetime.fromisoformat(fixture["game_date"]).date()
        for side in ("home", "away"):
            team = fixture[f"{side}_team_id"]
            rows.extend({"fixture_id": fixture["fixture_id"], "game_date": fixture["game_date"], "side": side,
                         "team_id": team, **player, "boxes_through": context.boxes_through}
                        for player in listed_players(context.index, team, fixture["season_end_year"], day))
    return sorted(rows, key=lambda row: (row["game_date"], row["fixture_id"], row["side"] != "away", row["rank"]))


def lists_by_side(rows: Iterable[Mapping]) -> dict[tuple[str, str, str], list[Mapping]]:
    """The listed players by fixture, NBA date and side."""
    output: dict[tuple[str, str, str], list[Mapping]] = {}
    for row in rows:
        output.setdefault((row["fixture_id"], row["game_date"], row["side"]), []).append(row)
    return output


def stored_lists(output: Path) -> list[dict]:
    """The rows of the last written player list; empty before the first Daily Update that writes one."""
    path = output / LIST_FILE
    if not path.is_file():
        return []
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def stored_core(output: Path) -> dict[tuple[str, str], str]:
    """Core-player names per fixture and side from the last written core lists."""
    path = output / CORE_FILE
    names: dict[tuple[str, str], list[str]] = {}
    if path.is_file():
        with path.open(encoding="utf-8", newline="") as stream:
            for row in csv.DictReader(stream):
                names.setdefault((row["fixture_id"], row["side"]), []).append(row["athlete_name"])
    return {key: ", ".join(value) for key, value in names.items()}


# --- Daily Update steps ----------------------------------------------------------------------------------------


def challenger_features(context: Q1Context, history: Sequence[Game],
                        upcoming: Sequence[GameObservation]) -> dict[str, "FeatureRow"]:
    """Pregame Challenger rows for this update's fixtures: full-game state from strictly earlier finals and Q1
    state from verified labels on earlier NBA dates."""
    from .q1_challenger import live_rows

    if context.challenger is None or not upcoming:
        return {}
    advanced = getattr(context.advanced, "games", None)
    rows = live_rows(history, [row.fixture for row in upcoming], advanced, context.labels, context.challenger.elo_config)
    return {row.game.game_id: row for row in rows}


def issue_q1(
    ledger: Path, context: Q1Context, *, upcoming: Sequence[GameObservation], bases: Mapping[str, tuple[str, dict]],
    history: Sequence[Game], issued_at: datetime, backup_dir: Path | None = None,
) -> dict:
    """Store B0, B0+offsets and the Challenger for this update's fixtures at the full-game issuance time.

    A Challenger that cannot be built is reported and leaves B0 and B0+offsets to be issued as usual.
    """
    empty = {"q1_forecasts_issued": 0, "q1_fallback_forecasts": 0, "q1_challenger_issued": 0, "q1_skipped": []}
    challenger = None
    if context.challenger is not None:
        try:
            challenger = {"model": context.challenger,
                          "features": challenger_features(context, history, upcoming)}
        except (OSError, ValueError, KeyError, TypeError, ArithmeticError) as error:
            context.messages.append(f"Q1 Challenger forecasts were not issued. {error}")
    if context.model is None and challenger is None:
        return empty
    _, status = record_q1(ledger, reports=(), now=issued_at, backup_dir=backup_dir, issue={
        "upcoming": upcoming, "bases": bases, "model": context.model, "history": history, "labels": context.labels,
        "issued_at": issued_at, "freshness": context.freshness, **({"challenger": challenger} if challenger else {}),
    })
    return status


def q1_step(
    data_dir: Path, output: Path, context: Q1Context, *, q1: Mapping | None, observations: Iterable[GameObservation],
    games: Iterable[Game], issued: Mapping | None, now: datetime, backup_dir: Path | None = None,
) -> dict:
    """Record new Q1 scores, import typed Q1 inputs when the sheet exists, and refresh every Q1 export.

    ``q1`` holds ``settings`` and ``entries`` or an ``error`` from validating the Control Panel.
    """
    from .forecast_ledger import read_snapshot, write_csv
    from .q1_comparison import write_comparison
    from .q1_market import (
        ISSUE_COLUMNS,
        ISSUES_FILE,
        Q1Import,
        import_q1_inputs,
        payload_settings,
        registry_loader,
        write_q1_views,
    )

    ledger, notes = output / "forecast_ledger.sqlite3", {}
    load = registry_loader(data_dir)
    reports = [*api_reports(observations), *espn_reports(context, games)]
    snapshot, recorded = record_q1(ledger, reports=reports, now=now, backup_dir=backup_dir, index=context.index)
    if context.index is not None:
        write_csv(output / LIST_FILE, LIST_COLUMNS, player_lists(context, snapshot, now=now))
        notes = season_players.step(data_dir, output, context.index, _listed_fixtures(snapshot, now),
                                    season=SUPPORTED_SEASON, through=context.boxes_through,
                                    today=now.astimezone(LEAGUE_ZONE).date(), now=now, known=[*snapshot.fixtures, *snapshot.results])
    listed = lists_by_side(stored_lists(output))
    report = Q1Import()
    if q1 is not None and q1.get("error"):
        report.issues.append({"fixture_id": "", "row": "", "message": q1["error"]})
    elif q1 is not None:
        entries, problem = roster.with_entries(data_dir, q1.get("entries", ()), snapshot.fixtures, now)
        if problem:
            notes = {**notes, "notes_error": problem}
        _, report = import_q1_inputs(ledger, entries, q1["settings"], load=load, now=now,
                                     backup_dir=backup_dir, active=context.active, listed=listed, base=context.base,
                                     unfitted=context.unfitted)
    skipped = list((issued or {}).get("q1_skipped", ()))
    write_csv(output / ISSUES_FILE, ISSUE_COLUMNS, [
        {**row, "as_of_utc": utc_text(now)} for row in [*report.issues, *skipped]])
    snapshot = read_snapshot(ledger, now=now)
    if context.index is not None:
        rows, names = core_lists(context, snapshot, now=now)
        write_csv(output / CORE_FILE, CORE_COLUMNS, rows)
    else:
        # Without player boxes the last lists stay, with the boxes-through date they were built from.
        names = stored_core(output)
        if not (output / CORE_FILE).is_file():
            write_csv(output / CORE_FILE, CORE_COLUMNS, [])
    counts = write_q1_views(output, snapshot, now=now, load=load, core=names, message=context.message,
                            active=context.active, settings=payload_settings(q1), base=context.base,
                            start=counted_from(data_dir))
    counts.update(write_comparison(output, snapshot, data_dir, now=now, gate=(q1 or {}).get("gate"),
                                   gate_error=(q1 or {}).get("gate_error", "")))
    status = {
        "q1_model": context.model.model_version if context.model else "",
        "q1_challenger": context.challenger.model_version if context.challenger else "",
        "q1_active_model": context.active, "q1_message": context.message,
        "q1_results_recorded": recorded["q1_results_recorded"], "q1_inputs_recorded": report.recorded,
        **({"q1_statuses_recorded": report.statuses} if report.statuses else {}),
        "q1_inputs_repaired": report.repaired, "q1_inputs_repriced": report.repriced, "q1_input_issues": len(report.issues) + len(skipped), **counts,
    }
    status.update(notes)
    if context.index is not None:
        status["q1_core_through"] = context.boxes_through
    if issued is not None:
        # A Q1 import without a Daily Update keeps the slate counts of the last update.
        status.update(q1_forecasts_issued=issued.get("q1_forecasts_issued", 0),
                      q1_fallback_forecasts=issued.get("q1_fallback_forecasts", 0),
                      q1_challenger_issued=issued.get("q1_challenger_issued", 0))
    return status
