"""Fit, store and verify the operational first-quarter model: B0 with optional absence offsets.

B0 multiplies each full-game point forecast by the league Q1 share of game points on earlier NBA dates, the rule
validated in Phase A. B0+offsets adds a fixed shift per own and opponent missing-core bucket (0, 1 or 2+).

The offsets come from a ridge-shrunk regression of team-perspective Q1 residuals of the frozen v3 baseline
(B0-v3) on the four bucket indicators, with unpenalized season intercepts. The intercepts absorb each season's
level error and are stored as diagnostics only: an operational forecast never applies a level correction, so
flags of 0 and 0, or unconfirmed flags, give exactly B0.

Pricing uses the sorted empirical residuals (actual minus forecast) of home, away and total Q1 for each base
forecast source and variant. Research is closed, so the fit uses every eligible labelled game through the
latest completed date. The Phase A holdout results stay the reference evaluation.
"""

import argparse
import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from itertools import groupby
from pathlib import Path

import numpy as np

from .current_data import LEAGUE_ZONE, SUPPORTED_SEASON, utc_datetime
from .data import Game
from .features import FeatureRow, Fixture
from .forecast_ledger import canonical_json, fingerprint, utc_text
from .q1_data import Q1Label
from .q1_features import LEAGUE_PRIOR_TEAM_GAMES, Q1History
from .q1_model import q1_targets, scaled_league

Q1_FORMAT = 1
Q1_KIND = "q1-b0"
OFFSET_PRIOR_SD = 0.5
MIN_RESIDUAL_GAMES = 200
MIN_OFFSET_PERSPECTIVES = 400
BUCKET_LABELS = ("0", "1", "2+")
BUCKET_TERMS = ("own_missing_1", "own_missing_2plus", "opp_missing_1", "opp_missing_2plus")
TARGETS = ("home", "away", "total")
VARIANTS = ("b0", "b0_offsets")
SOURCES = ("ensemble", "fallback_v3")
SHARE_RULE = {
    "name": "league_q1_share",
    "definition": "league Q1 points over league game points from labelled games on earlier NBA dates of the season",
    "previous_season_prior_team_games": LEAGUE_PRIOR_TEAM_GAMES,
    "labels": "verified ESPN linescores",
}
OFFSET_METHOD = ("ridge-shrunk regression of frozen-v3 B0 team-perspective Q1 residuals on own and opponent "
                 "bucket indicators with unpenalized season intercepts; intercepts are never applied")


def bucket_value(label: object) -> int | None:
    """Map a stored flag ('0', '1', '2+') to the bucket index; blank or unknown flags are None."""
    if label is None or label == "":
        return None
    text = str(label).strip()
    if text not in BUCKET_LABELS:
        raise ValueError(f"Unknown missing-core bucket {label!r}")
    return BUCKET_LABELS.index(text)


def team_offsets(offsets: Mapping[str, float], home: int | None, away: int | None) -> tuple[float, float]:
    """Home and away Q1 point shifts. A blank bucket counts as zero and no intercept is ever added."""

    def term(bucket: int | None, level: int) -> float:
        return 1.0 if bucket == level else 0.0

    home_shift = (offsets["own_missing_1"] * term(home, 1) + offsets["own_missing_2plus"] * term(home, 2)
                  + offsets["opp_missing_1"] * term(away, 1) + offsets["opp_missing_2plus"] * term(away, 2))
    away_shift = (offsets["own_missing_1"] * term(away, 1) + offsets["own_missing_2plus"] * term(away, 2)
                  + offsets["opp_missing_1"] * term(home, 1) + offsets["opp_missing_2plus"] * term(home, 2))
    return float(home_shift), float(away_shift)


def _indicators(own: int, opponent: int) -> list[float]:
    return [float(own == 1), float(own == 2), float(opponent == 1), float(opponent == 2)]


def fit_offsets(residuals: np.ndarray, buckets: Sequence[tuple[int | None, int | None]], seasons: Sequence[int],
                *, prior_sd: float = OFFSET_PRIOR_SD) -> dict:
    """Shrunk bucket offsets from home and away residuals of each game.

    Season intercepts are unpenalized, so the bucket terms are a ridge fit on season-demeaned perspectives. The
    penalty is the residual variance over the prior variance of a bucket effect (``prior_sd`` points).
    """
    rows, targets, groups = [], [], []
    for (home_residual, away_residual), (home, away), season in zip(residuals, buckets, seasons, strict=True):
        if home is None or away is None or not np.isfinite(home_residual) or not np.isfinite(away_residual):
            continue
        rows.extend([_indicators(home, away), _indicators(away, home)])
        targets.extend([home_residual, away_residual])
        groups.extend([season, season])
    if len(targets) < MIN_OFFSET_PERSPECTIVES:
        raise ValueError(f"Absence offsets require at least {MIN_OFFSET_PERSPECTIVES} team perspectives")
    design = np.asarray(rows, dtype=np.float64)
    target = np.asarray(targets, dtype=np.float64)
    group = np.asarray(groups)
    centred_design, centred_target = design.copy(), target.copy()
    for value in np.unique(group):
        members = group == value
        centred_design[members] -= design[members].mean(axis=0)
        centred_target[members] -= target[members].mean()
    gram = centred_design.T @ centred_design
    unshrunk = np.linalg.lstsq(centred_design, centred_target, rcond=None)[0]
    freedom = len(target) - len(np.unique(group)) - len(BUCKET_TERMS)
    variance = float(np.sum((centred_target - centred_design @ unshrunk) ** 2) / freedom)
    penalty = variance / prior_sd ** 2
    inverse = np.linalg.inv(gram + penalty * np.eye(len(BUCKET_TERMS)))
    coefficients = inverse @ centred_design.T @ centred_target
    intercepts = {str(value): float(np.mean(target[group == value] - design[group == value] @ coefficients))
                  for value in np.unique(group)}
    return {
        "method": OFFSET_METHOD,
        "values": dict(zip(BUCKET_TERMS, map(float, coefficients), strict=True)),
        "unshrunk": dict(zip(BUCKET_TERMS, map(float, unshrunk), strict=True)),
        "standard_errors": dict(zip(BUCKET_TERMS, map(float, np.sqrt(variance * np.diag(inverse))), strict=True)),
        "standard_error_note": "naive: home and away perspectives of a game are treated as independent",
        "counts": dict(zip(BUCKET_TERMS, map(int, design.sum(axis=0)), strict=True)),
        "prior_sd": prior_sd, "penalty": penalty, "residual_sd": variance ** 0.5,
        "perspectives": len(target), "games": len(target) // 2,
        "season_intercepts_not_applied": intercepts,
    }


def _sorted(values: np.ndarray) -> list[float]:
    return [float(value) for value in np.sort(values)]


def residual_sets(predicted: np.ndarray, actual: np.ndarray) -> dict:
    """Sorted actual-minus-forecast residuals of home, away and total Q1 points."""
    residuals = actual - predicted
    columns = {"home": residuals[:, 0], "away": residuals[:, 1], "total": residuals.sum(axis=1)}
    return {target: _sorted(values) for target, values in columns.items()} | {
        "mean": {target: float(values.mean()) for target, values in columns.items()},
        "sd": {target: float(values.std()) for target, values in columns.items()},
    }


@dataclass(frozen=True, slots=True)
class BasePoints:
    """Full-game home and away points of one base forecast source for each training row (NaN when absent)."""

    source: str
    base_version: str
    base_parameters_sha256: str
    points: np.ndarray
    note: str = ""


def _buckets(rows: Sequence[FeatureRow]) -> list[tuple[int | None, int | None]]:
    return [(row.features.get("home_missing_bucket"), row.features.get("away_missing_bucket")) for row in rows]


def fit_q1_model(
    rows: Sequence[FeatureRow], labels: Mapping[str, Q1Label], *, offset_base: np.ndarray,
    sources: Sequence[BasePoints], cutoff: date, share_reference: dict, provenance: dict,
    trained_at: datetime, prior_sd: float = OFFSET_PRIOR_SD,
) -> dict:
    """Return the artifact for eligible labelled rows through ``cutoff``; nothing after it is read."""
    if any(row.game.game_date > cutoff for row in rows):
        raise ValueError("The Q1 fit received a game after its training cutoff")
    if not rows:
        raise ValueError("The Q1 fit has no eligible labelled games")
    actual = q1_targets(rows, labels)
    buckets = _buckets(rows)
    seasons = [row.game.season_end_year for row in rows]
    base = scaled_league(rows, offset_base)
    offsets = fit_offsets(actual - base, buckets, seasons, prior_sd=prior_sd)
    offset_games = [row for row, value in zip(rows, base, strict=True) if np.all(np.isfinite(value))]
    offsets["window"] = {"from": offset_games[0].game.game_date.isoformat(),
                         "through": offset_games[-1].game.game_date.isoformat()}
    shifts = np.asarray([team_offsets(offsets["values"], home, away) for home, away in buckets])
    residuals, skipped = {}, {}
    for item in sources:
        mask = np.all(np.isfinite(item.points), axis=1)
        if int(mask.sum()) < MIN_RESIDUAL_GAMES:
            skipped[item.source] = f"{int(mask.sum())} games, fewer than {MIN_RESIDUAL_GAMES}"
            continue
        chosen = [row for row, keep in zip(rows, mask, strict=True) if keep]
        b0 = scaled_league(chosen, item.points[mask])
        residuals[item.source] = {
            "base_version": item.base_version, "base_parameters_sha256": item.base_parameters_sha256,
            "games": int(mask.sum()), "from": chosen[0].game.game_date.isoformat(),
            "through": chosen[-1].game.game_date.isoformat(), "note": item.note,
            "b0": residual_sets(b0, actual[mask]), "b0_offsets": residual_sets(b0 + shifts[mask], actual[mask]),
        }
    if not residuals:
        raise ValueError("No base forecast source has enough games for Q1 residuals: "
                         + "; ".join(f"{name} {reason}" for name, reason in skipped.items()))
    body = {
        "format": Q1_FORMAT, "kind": Q1_KIND, "training_cutoff": cutoff.isoformat(),
        "trained_at_utc": utc_text(trained_at), "games": len(rows),
        "training": {"from": rows[0].game.game_date.isoformat(), "through": rows[-1].game.game_date.isoformat(),
                     "population": "regular season, non-neutral, verified ESPN Q1 label"},
        "share_rule": SHARE_RULE, "share_at_cutoff": share_reference, "offsets": offsets,
        "bias_correction": "none: B0 is unchanged and fitted intercepts are diagnostics only",
        "residuals": residuals, "skipped_sources": skipped, "provenance": provenance,
    }
    return {**body, "model_version": artifact_version(body)}


def artifact_version(body: Mapping) -> str:
    stamp = date.fromisoformat(body["training_cutoff"]).strftime("%Y%m%d")
    return f"{Q1_KIND}-{stamp}-{fingerprint(dict(body))[:16]}"


def artifact_bytes(artifact: Mapping) -> bytes:
    return (canonical_json(dict(artifact)) + "\n").encode()


def _finite(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not np.isfinite(value):
        raise ValueError(f"Invalid Q1 artifact value: {label}")
    return float(value)


@dataclass(frozen=True, slots=True)
class Q1Model:
    """A verified operational Q1 artifact."""

    model_version: str
    parameters_sha256: str
    training_cutoff: date
    trained_at_utc: datetime
    offsets: dict[str, float]
    residuals: dict[str, dict[str, dict[str, np.ndarray]]]
    bases: dict[str, tuple[str, str]]
    artifact: dict

    @classmethod
    def from_bytes(cls, payload: bytes, *, expected_sha256: str | None = None) -> "Q1Model":
        digest = hashlib.sha256(payload).hexdigest()
        if expected_sha256 is not None and digest != expected_sha256:
            raise ValueError("Q1 model artifact checksum mismatch")
        try:
            artifact = json.loads(payload)
            body = {key: value for key, value in artifact.items() if key != "model_version"}
            if (artifact.get("format") != Q1_FORMAT or artifact.get("kind") != Q1_KIND
                    or artifact.get("model_version") != artifact_version(body)):
                raise ValueError("Invalid Q1 model artifact identity")
            cutoff = date.fromisoformat(artifact["training_cutoff"])
            trained = utc_datetime(artifact["trained_at_utc"])
            if cutoff > trained.astimezone(LEAGUE_ZONE).date():
                raise ValueError("Q1 model trained before its training cutoff")
            offsets = {name: _finite(artifact["offsets"]["values"][name], name) for name in BUCKET_TERMS}
            residuals, bases = {}, {}
            for source, entry in artifact["residuals"].items():
                if source not in SOURCES or not isinstance(entry.get("base_version"), str):
                    raise ValueError("Invalid Q1 residual source")
                residuals[source] = {}
                for variant in VARIANTS:
                    residuals[source][variant] = {}
                    for target in TARGETS:
                        values = np.asarray([_finite(item, target) for item in entry[variant][target]])
                        if len(values) < MIN_RESIDUAL_GAMES or np.any(np.diff(values) < 0):
                            raise ValueError("Invalid Q1 residual distribution")
                        if abs(float(values.mean()) - _finite(entry[variant]["mean"][target], "mean")) > 1e-6:
                            raise ValueError("Q1 residual mean differs from its distribution")
                        residuals[source][variant][target] = values
                bases[source] = (entry["base_version"], str(entry.get("base_parameters_sha256") or ""))
            if not residuals:
                raise ValueError("The Q1 model has no residual distribution")
        except (KeyError, TypeError, AttributeError, json.JSONDecodeError):
            raise ValueError("Invalid Q1 model artifact") from None
        return cls(artifact["model_version"], digest, cutoff, trained, offsets, residuals, bases, artifact)

    @classmethod
    def load(cls, path: Path, *, expected_sha256: str | None = None) -> "Q1Model":
        return cls.from_bytes(path.read_bytes(), expected_sha256=expected_sha256)

    def shifts(self, home: int | None, away: int | None) -> tuple[float, float]:
        return team_offsets(self.offsets, home, away)

    def distribution(self, source: str, variant: str, target: str) -> np.ndarray | None:
        return self.residuals.get(source, {}).get(variant, {}).get(target)

    def matches(self, source: str, base_version: str | None) -> bool:
        """Residuals price a forecast only when they were measured on the same base model version."""
        return source in self.bases and self.bases[source][0] == base_version


def league_share(history: Sequence[Game], labels: Mapping[str, Q1Label], fixture) -> dict:
    """The Phase A league Q1 share for a fixture, from labelled games on earlier NBA dates only.

    The current season enters as a ratio of sums, blended with up to ``LEAGUE_PRIOR_TEAM_GAMES`` team-games of
    the previous season. Only those two seasons are replayed; earlier seasons cannot affect the value.
    """
    year, day = fixture.season_end_year, fixture.game_date
    games = sorted((game for game in history if game.game_date < day and year - 1 <= game.season_end_year <= year),
                   key=lambda game: (game.game_date, game.game_id))
    state = Q1History()
    for _, group in groupby(games, key=lambda game: game.game_date):
        state.replay_day(list(group), labels)
    values = state.snapshot(fixture)
    labelled = [game.game_date for game in games if game.game_id in labels and game.season_end_year == year]
    current = state.current.league.team_games if state.year == year else 0
    return {
        "league_q1_share": values["league_q1_share"], "season_end_year": year, "season_team_games": current,
        "labels_through": max(labelled).isoformat() if labelled else None,
        "previous_season_weight_team_games": min(LEAGUE_PRIOR_TEAM_GAMES, (
            state.previous if state.year == year else state.current).league.team_games),
    }


# --- Real-data fit --------------------------------------------------------------------------------------------


def _champion_points(champion, rows: Sequence[FeatureRow], cutoff: date) -> np.ndarray:
    points = np.full((len(rows), 2), np.nan)
    chosen = [index for index, row in enumerate(rows) if row.game.game_date > cutoff]
    if chosen:
        forecasts = champion.predict_many([rows[index] for index in chosen])
        for index, forecast in zip(chosen, forecasts, strict=True):
            points[index] = (forecast.projected_home_points, forecast.projected_away_points)
    return points


def fit_from_data(data_dir: Path, *, through: date | None = None, download: bool = True,
                  reason: str = "Operational Q1 fit", now: datetime | None = None, accepted: str = "") -> dict:
    """Fit on every eligible labelled game through the latest completed date and register the artifact.

    Every ensemble is first replayed on the results it was trained on. Results corrected since then need ``accepted``,
    the code of the list this shows (``training_games``). Nothing is registered before every check passed.
    """
    from .model_registry import (
        V3_TRAINING_END,
        active_ensemble,
        gate_candidate,
        load_models,
        register_q1_model,
    )
    from .q1_data import download_player_boxes
    from .q1_experiment import (
        ENSEMBLE_VERSION,
        FIRST_V3_OUT_OF_SAMPLE_YEAR,
        prepare,
        recorded_replay,
        v3_points,
        v4_points,
    )
    from .training_games import (
        check_changes,
        confirm_changes,
        games_to_settle,
        results_of_training,
    )
    from .v40_model import advanced_ready, eligible

    moment = now or datetime.now(UTC)
    today = moment.astimezone(LEAGUE_ZONE).date()
    if download:
        download_player_boxes(data_dir, [SUPPORTED_SEASON], refresh=True)
    inputs = prepare(data_dir, development_only=False, download=download)
    labelled = [row for row in inputs.rows if eligible(row) and row.game.game_id in inputs.labels]
    cutoff = through or max(row.game.game_date for row in labelled)
    if cutoff >= today:
        raise ValueError("The Q1 training cutoff must be a completed NBA date before today")
    rows = [row for row in labelled if row.game.game_date <= cutoff]
    active = active_ensemble(data_dir, today, as_of=moment)
    candidate, roles = gate_candidate(data_dir, today, as_of=moment)

    def check(ensemble) -> tuple[dict, object]:
        """Replay on the results and box scores of the ensemble's own training; the fit uses those of today."""
        if ensemble.elo_config != inputs.frozen.elo_config:
            raise ValueError("The registered ensemble uses a different Elo configuration")
        trained = results_of_training(data_dir, ensemble, inputs.history)
        check_changes(ensemble.model_version, trained.changes,
                      lambda: games_to_settle(data_dir, ensemble.training_cutoff))
        changed = [game for game in inputs.history if game.game_date <= ensemble.training_cutoff] \
            if trained.changes else None
        replay = recorded_replay(data_dir, ensemble, trained.games, inputs.rows, changed)
        if not replay["identical"]:
            rebuilt = f" The results of its training could not be rebuilt: {trained.problem}." if trained.problem else ""
            raise ValueError(f"The replay of {ensemble.model_version} does not reproduce its stored residuals. Q1 fit "
                             f"stopped.{rebuilt}")
        if trained.changes:
            replay["corrected_games"] = list(trained.changes.corrected)
        return replay, trained.changes

    # A passed Candidate needs a B0 on its own base before it can be activated; it is never used before.
    waiting = candidate if candidate is not None and roles.state == "Eligible" else None
    checked = {ensemble.model_version: check(ensemble) for ensemble in (active, waiting) if ensemble is not None}
    confirmed = confirm_changes([(version, changes, replay.get("revision") or {})
                                 for version, (replay, changes) in checked.items()], accepted)

    def fit(ensemble, reason: str, trained_at: datetime) -> dict:
        frozen = inputs.frozen
        sources = []
        replay = None
        if ensemble is not None:
            replay = checked[ensemble.model_version][0]
            points = v4_points(ensemble, rows, inputs.history)
            points[[not advanced_ready(row) for row in rows]] = np.nan
            sources.append(BasePoints("ensemble", ensemble.model_version, ensemble.parameters_sha256, points,
                                      "replayed v4 ensemble from its out-of-sample start, verified team box scores"))
        selection = load_models(data_dir, frozen, slate_date=today)
        champion = selection.champion
        champion_cutoff = getattr(champion, "training_cutoff", V3_TRAINING_END)
        sources.append(BasePoints("fallback_v3", champion.model_version, champion.parameters_sha256,
                                  _champion_points(champion, rows, champion_cutoff),
                                  "active Champion after its training cutoff"))
        v3 = v3_points(frozen, rows)
        history = inputs.history
        next_day = date.fromordinal(cutoff.toordinal() + 1)
        current = max(row.game.season_end_year for row in rows)
        reference = league_share(history, inputs.labels, Fixture("reference", current, next_day, "", ""))
        selection_path = data_dir / "q1" / "exports" / "development" / "selection.json"
        provenance = {
            "history": inputs.audit["history"],
            "q1_labels": {year: {key: report.get(key) for key in ("labelled_games", "schedule_sha256", "schedule_version",
                                                                  "latest_labelled_date")}
                          for year, report in inputs.audit["q1_labels"].items()},
            "player_box_snapshots": {year: {key: asset.get(key) for key in ("sha256", "version", "asset_updated_at_utc")}
                                     for year, asset in inputs.audit["player_box_snapshots"].items()},
            "frozen_v3_parameters_sha256": frozen.parameters_sha256,
            "frozen_v3_out_of_sample_from_season": FIRST_V3_OUT_OF_SAMPLE_YEAR,
            "ensemble": None if ensemble is None else {"model_version": ensemble.model_version,
                                                       "parameters_sha256": ensemble.parameters_sha256,
                                                       "replay": replay},
            "champion": {"model_version": champion.model_version, "parameters_sha256": champion.parameters_sha256,
                         "training_cutoff": champion_cutoff.isoformat()},
            "phase_a": {"ensemble_version": ENSEMBLE_VERSION,
                        "selection_sha256": hashlib.sha256(selection_path.read_bytes()).hexdigest()
                        if selection_path.is_file() else None},
            "reason": reason,
        }
        artifact = fit_q1_model(rows, inputs.labels, offset_base=v3, sources=sources, cutoff=cutoff,
                                share_reference=reference, provenance=provenance, trained_at=trained_at)
        model = register_q1_model(data_dir, artifact_bytes(artifact), reason=reason)
        return {"model_version": model.model_version, "artifact_sha256": model.parameters_sha256,
                "training_cutoff": cutoff.isoformat(), "games": len(rows), "offsets": artifact["offsets"]["values"],
                "residual_sources": {name: entry["games"] for name, entry in artifact["residuals"].items()},
                "skipped_sources": artifact["skipped_sources"], "share_at_cutoff": reference, "replay": replay}

    result = {**fit(active, reason, moment), "confirmed": confirmed}
    if waiting is not None:
        # One second earlier, so the Active base's B0 is unambiguously the newest of the run.
        result["candidate_fit"] = fit(waiting, f"{reason} (Eligible Candidate {waiting.model_version})",
                                      moment - timedelta(seconds=1))
    return result


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("fit",))
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--through", type=date.fromisoformat, help="Last NBA date to fit (default: latest labelled)")
    parser.add_argument("--offline", action="store_true", help="Use only player box snapshots already in data/q1")
    parser.add_argument("--reason", default="Operational Q1 fit")
    parser.add_argument("--accept", default="", help="The code of the corrected games this shows, to confirm them")
    args = parser.parse_args(argv)
    result = fit_from_data(args.data_dir, through=args.through, download=not args.offline, reason=args.reason,
                           accepted=args.accept)
    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()
