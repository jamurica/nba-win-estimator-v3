"""Fit, verify and select immutable local model artifacts for live forecasts."""

import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from .balldontlie import _locked
from .current_data import LEAGUE_ZONE, utc_datetime
from .current_model import FrozenV3Forecast, FrozenV3Model
from .data import Game, _atomic_write
from .features import EloConfig, FeatureRow, Fixture, build_features
from .forecast_ledger import canonical_json, fingerprint, score_quality, utc_text
from .learning_monitor import PROMOTION_MINIMUM, promotion_evidence
from .modeling import PREDICTOR_NAMES, ModelSuite
from .v31_experiment import HISTORY_STAGES, _eligible, _input_fingerprint

if TYPE_CHECKING:
    from .q1_challenger import Q1Challenger
    from .q1_operational import Q1Model
    from .v40_model import V40Ensemble

REGISTRY_DIR = Path("models/v32")
V3_TRAINING_END = date(2022, 4, 10)
BENCHMARK = FrozenV3Model.model_version
MODEL_FORMAT = 1
FEATURE_VERSION = "v3-four-pregame-predictors"
DEPLOYABLE_ELO = ("E0",)
ENSEMBLE_VERSION = re.compile(r"v40-ensemble-[0-9]{8}-[a-f0-9]{16}")
Q1_VERSION = re.compile(r"q1-b0-[0-9]{8}-[a-f0-9]{16}")
Q1_CHALLENGER_VERSION = re.compile(r"q1-ridge-[0-9]{8}-[a-f0-9]{16}")
Q1_B0 = "B0"  # The default Q1 Champion: the latest registered B0 model for the slate date.
Q1_REGISTRY_COLUMNS = (
    "model_version", "kind", "status", "is_active", "trained_at_utc", "training_start", "training_end",
    "training_cutoff", "games", "residual_games", "features", "alpha", "feature_version", "parameters_sha256",
    "reason",
)
REGISTRY_COLUMNS = (
    "model_version", "status", "is_active", "trained_at_utc", "training_start",
    "training_end", "training_cutoff", "start_season", "end_season", "observations",
    "features", "elo_variant", "validation_log_loss", "validation_brier",
    "parameters_sha256", "reason",
)
PROMOTION_GATE_FILE = "promotion_gate.csv"
GATE_METRICS = ("log_loss", "brier", "ece_10", "margin_mae", "total_mae")
PROMOTION_GATE_COLUMNS = (
    "model_version", "champion_version", "evaluated_at_utc", "paired_games", "minimum_games", "first_game_date",
    "last_game_date", "observed_classes", "passed", "reasons", "elo_log_loss",
    *(f"{role}_{metric}" for role in ("champion", "candidate") for metric in GATE_METRICS),
)


@dataclass(frozen=True, slots=True)
class RefitModel:
    """Four-predictor refit with the same inference schema as frozen v3."""

    model_version: str
    training_cutoff: date
    trained_at_utc: datetime
    _fitted: FrozenV3Model

    @property
    def parameters_sha256(self) -> str:
        return self._fitted.parameters_sha256

    @property
    def selection_sha256(self) -> str:
        return self._fitted.selection_sha256

    @property
    def elo_config(self) -> EloConfig:
        return self._fitted.elo_config

    def predict_many(self, rows: Sequence[FeatureRow | FeatureRow[Fixture]]) -> list[FrozenV3Forecast]:
        if any(row.game.game_date <= self.training_cutoff for row in rows):
            raise ValueError(f"{self.model_version} requires a game date after its training cutoff")
        return self._fitted.predict_many(rows)

    def predict(self, row: FeatureRow | FeatureRow[Fixture]) -> FrozenV3Forecast:
        return self.predict_many([row])[0]


type LiveModel = FrozenV3Model | RefitModel


@dataclass(frozen=True, slots=True)
class ModelSelection:
    champion: LiveModel
    challengers: tuple[LiveModel, ...]
    last_training_cutoff: date | None = None


def model_input_audit(model: LiveModel, predictors: Mapping[str, float | None]) -> dict:
    """Expose the actual training medians applied to missing raw model inputs."""
    frozen = model._fitted if isinstance(model, RefitModel) else model
    imputed = {
        name: float(median)
        for linear in (frozen._suite.margin, frozen._suite.total)
        for name, median in zip(linear.names, linear.transform.medians, strict=True)
        if predictors[name] is None
    }
    return {
        "missing_predictors": list(imputed),
        "imputed_predictors": imputed,
        "model_input_values": {**predictors, **imputed},
    }


def _read_manifest(folder: Path) -> dict:
    path = folder / "registry.json"
    if not path.exists():
        return {"format": MODEL_FORMAT, "artifacts": {}, "decisions": []}
    state = json.loads(path.read_bytes())
    if not (
        isinstance(state, dict) and state.get("format") == MODEL_FORMAT
        and isinstance(state.get("artifacts"), dict) and isinstance(state.get("decisions"), list)
    ):
        raise ValueError("Invalid v3.2 model registry")
    for version, checksum in state["artifacts"].items():
        if not (
            re.fullmatch(r"v32-ridge-[0-9]{8}-[a-f0-9]{16}", version)
            and isinstance(checksum, str) and re.fullmatch(r"[a-f0-9]{64}", checksum)
        ):
            raise ValueError("Invalid model registry artifact entry")
    return state


def _registry_state(manifest: dict) -> tuple[str, set[str]]:
    champion, rejected = BENCHMARK, set()
    versions = {BENCHMARK, *manifest["artifacts"]}
    for decision in manifest["decisions"]:
        action, version = decision["action"], decision["model_version"]
        if decision["previous_champion"] != champion or version not in versions:
            raise ValueError("Inconsistent model registry decision history")
        if action in {"activate", "rollback"} and version != champion and version not in rejected:
            champion = version
        elif action == "reject" and version not in {BENCHMARK, champion} and version not in rejected:
            rejected.add(version)
        else:
            raise ValueError("Invalid model registry decision")
    return champion, rejected


def _artifact_version(body: dict) -> str:
    date_tag = date.fromisoformat(body["training"]["cutoff"]).strftime("%Y%m%d")
    return f"v32-ridge-{date_tag}-{fingerprint(body)[:16]}"


def _read_artifact(folder: Path, manifest: dict, version: str) -> tuple[dict, RefitModel]:
    if version not in manifest["artifacts"]:
        raise ValueError(f"Unknown registered model {version}")
    path = folder / "artifacts" / f"{version}.json"
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != manifest["artifacts"][version]:
        raise ValueError(f"Artifact checksum mismatch for {version}")
    artifact = json.loads(payload)
    body = {key: value for key, value in artifact.items() if key != "model_version"}
    if (
        artifact.get("format") != MODEL_FORMAT or artifact.get("family") != "Ridge"
        or artifact.get("feature_version") != FEATURE_VERSION
        or artifact.get("features") != list(PREDICTOR_NAMES)
        or artifact.get("elo_variant") not in DEPLOYABLE_ELO
        or artifact.get("model_version") != version or _artifact_version(body) != version
    ):
        raise ValueError(f"Invalid model artifact {version}")
    fitted = FrozenV3Model.from_parameters(artifact["parameters"])
    if fitted.parameters_sha256 != artifact.get("parameters_sha256"):
        raise ValueError(f"Parameter checksum mismatch for {version}")
    training = artifact["training"]
    start, end, cutoff = (date.fromisoformat(training[key]) for key in ("start", "end", "cutoff"))
    trained_at = datetime.fromisoformat(artifact["trained_at_utc"])
    if (
        trained_at.utcoffset() is None or not start <= end <= cutoff <= trained_at.astimezone(LEAGUE_ZONE).date()
        or type(training["observations"]) is not int or training["observations"] < 2
    ):
        raise ValueError(f"Invalid training provenance for {version}")
    return artifact, RefitModel(version, cutoff, trained_at, fitted)


def _ensemble_entries(manifest: dict) -> dict:
    entries = manifest.get("ensembles", {})
    if not isinstance(entries, dict) or any(
        not ENSEMBLE_VERSION.fullmatch(version) or not isinstance(item, dict)
        or not re.fullmatch(r"[a-f0-9]{64}", str(item.get("sha256", "")))
        or not isinstance(item.get("reason"), str)
        for version, item in entries.items()
    ):
        raise ValueError("Invalid ensemble registry entries")
    return entries


def _ensemble_rollbacks(manifest: dict, entries: dict) -> dict:
    decisions = manifest.get("ensemble_rollbacks", [])
    if not isinstance(decisions, list):
        raise ValueError("Invalid ensemble rollback history")
    retired = {}
    last = None
    for row in decisions:
        if not (
            isinstance(row, dict) and isinstance(row.get("model_version"), str)
            and row["model_version"] in entries and row["model_version"] not in retired
            and isinstance(row.get("reason"), str) and row["reason"].strip()
            and isinstance(row.get("decided_at_utc"), str)
        ):
            raise ValueError("Invalid ensemble rollback decision")
        decided = utc_datetime(row["decided_at_utc"])
        if last is not None and decided < last:
            raise ValueError("Ensemble rollback decisions must be chronological")
        last = decided
        retired[row["model_version"]] = row
    return retired


def _read_ensemble(folder: Path, version: str, entry: dict) -> "V40Ensemble":
    from .v40_model import V40Ensemble

    candidate = V40Ensemble.load(folder / "artifacts" / f"{version}.json", expected_sha256=entry["sha256"])
    if candidate.model_version != version:
        raise ValueError("Ensemble registry version differs from the verified artifact")
    return candidate


def register_ensemble(data_dir: Path, artifact: Path, *, reason: str) -> "V40Ensemble":
    """Record an immutable shadow candidate in the same registry as the champion."""
    from .v40_model import V40Ensemble

    reason = _reason(reason)
    payload = artifact.read_bytes()
    digest = hashlib.sha256(payload).hexdigest()
    candidate = V40Ensemble.load(artifact, expected_sha256=digest)
    version = candidate.model_version
    if not ENSEMBLE_VERSION.fullmatch(version):
        raise ValueError("Invalid ensemble model version")
    folder = data_dir / REGISTRY_DIR
    with _locked(folder / "registry.lock"):
        manifest = _read_manifest(folder)
        _registry_state(manifest)
        entries = _ensemble_entries(manifest)
        _ensemble_rollbacks(manifest, entries)
        target = folder / "artifacts" / f"{version}.json"
        if target.exists() and target.read_bytes() != payload:
            raise ValueError(f"Immutable model artifact already differs for {version}")
        if not target.exists():
            _atomic_write(target, payload)
        entries.setdefault(version, {"sha256": digest, "reason": reason})
        _read_ensemble(folder, version, entries[version])
        manifest["ensembles"] = entries
        _write_manifest(folder, manifest)
    return candidate


def _eligible_ensembles(folder: Path, manifest: dict, slate_date: date, as_of: datetime) -> list["V40Ensemble"]:
    entries = _ensemble_entries(manifest)
    retired = _ensemble_rollbacks(manifest, entries)
    excluded = {version for version, row in retired.items() if utc_datetime(row["decided_at_utc"]) <= as_of}
    candidates = (_read_ensemble(folder, version, entry) for version, entry in entries.items() if version not in excluded)
    return sorted(
        (model for model in candidates if model.training_cutoff < slate_date and model.trained_at_utc <= as_of),
        key=lambda model: (model.trained_at_utc, model.model_version), reverse=True,
    )


def load_ensemble_candidate(data_dir: Path, slate_date: date, *, as_of: datetime) -> "V40Ensemble | None":
    """Resolve the newest eligible shadow candidate that has not been rolled back."""
    folder = data_dir / REGISTRY_DIR
    return next(iter(_eligible_ensembles(folder, _read_manifest(folder), slate_date, as_of)), None)


def ensemble_versions(data_dir: Path) -> tuple[str, ...]:
    """List every registered ensemble version, including rolled-back ones, without loading artifacts."""
    return tuple(sorted(_ensemble_entries(_read_manifest(data_dir / REGISTRY_DIR))))


def load_ensemble_version(data_dir: Path, version: str) -> "V40Ensemble":
    """Load one registered ensemble artifact with checksum verification, whatever its shadow status."""
    folder = data_dir / REGISTRY_DIR
    entries = _ensemble_entries(_read_manifest(folder))
    if version not in entries:
        raise ValueError(f"Unknown registered ensemble {version}")
    return _read_ensemble(folder, version, entries[version])


def rollback_ensemble(data_dir: Path, slate_date: date, *, approved: bool, reason: str,
                      as_of: datetime | None = None) -> str | None:
    """Retire the current shadow version and return its verified predecessor if available."""
    if approved is not True:
        raise ValueError("Rolling back an ensemble shadow requires explicit confirmation")
    moment = as_of or datetime.now(UTC)
    folder = data_dir / REGISTRY_DIR
    with _locked(folder / "registry.lock"):
        manifest = _read_manifest(folder)
        eligible = _eligible_ensembles(folder, manifest, slate_date, moment)
        if not eligible:
            raise ValueError("There is no eligible ensemble shadow to roll back")
        version = eligible[1].model_version if len(eligible) > 1 else None
        manifest.setdefault("ensemble_rollbacks", []).append({
            "model_version": eligible[0].model_version, "next_version": version,
            "decided_at_utc": utc_text(moment), "reason": _reason(reason),
        })
        _ensemble_rollbacks(manifest, _ensemble_entries(manifest))
        _write_manifest(folder, manifest)
    return version


def _q1_entries(manifest: dict) -> dict:
    entries = manifest.get("q1_models", {})
    if not isinstance(entries, dict) or any(
        not (Q1_VERSION.fullmatch(version) or Q1_CHALLENGER_VERSION.fullmatch(version))
        or not isinstance(item, dict)
        or not re.fullmatch(r"[a-f0-9]{64}", str(item.get("sha256", "")))
        or not isinstance(item.get("reason"), str)
        for version, item in entries.items()
    ):
        raise ValueError("Invalid Q1 model registry entries")
    return entries


def _read_q1(folder: Path, version: str, entry: dict) -> "Q1Model | Q1Challenger":
    if Q1_CHALLENGER_VERSION.fullmatch(version):
        from .q1_challenger import Q1Challenger as kind
    else:
        from .q1_operational import Q1Model as kind
    model = kind.load(folder / "artifacts" / f"{version}.json", expected_sha256=entry["sha256"])
    if model.model_version != version:
        raise ValueError("Q1 registry version differs from the verified artifact")
    return model


def _register_q1(data_dir: Path, payload: bytes, *, reason: str, pattern: re.Pattern, kind):
    reason = _reason(reason)
    digest = hashlib.sha256(payload).hexdigest()
    model = kind.from_bytes(payload, expected_sha256=digest)
    version = model.model_version
    if not pattern.fullmatch(version):
        raise ValueError("Invalid Q1 model version")
    folder = data_dir / REGISTRY_DIR
    with _locked(folder / "registry.lock"):
        manifest = _read_manifest(folder)
        _registry_state(manifest)
        entries = _q1_entries(manifest)
        _q1_state(manifest, entries)
        target = folder / "artifacts" / f"{version}.json"
        if target.exists() and target.read_bytes() != payload:
            raise ValueError(f"Immutable model artifact already differs for {version}")
        if not target.exists():
            _atomic_write(target, payload)
        entries.setdefault(version, {"sha256": digest, "reason": reason})
        _read_q1(folder, version, entries[version])
        manifest["q1_models"] = entries
        _write_manifest(folder, manifest)
    return model


def register_q1_model(data_dir: Path, payload: bytes, *, reason: str) -> "Q1Model":
    """Record an immutable operational B0 artifact in the separate ``q1_models`` family."""
    from .q1_operational import Q1Model

    return _register_q1(data_dir, payload, reason=reason, pattern=Q1_VERSION, kind=Q1Model)


def register_q1_challenger(data_dir: Path, payload: bytes, *, reason: str) -> "Q1Challenger":
    """Record an immutable Ridge Challenger artifact in the ``q1_models`` family, as a shadow model."""
    from .q1_challenger import Q1Challenger

    return _register_q1(data_dir, payload, reason=reason, pattern=Q1_CHALLENGER_VERSION, kind=Q1Challenger)


def _latest_q1(data_dir: Path, pattern: re.Pattern, slate_date: date, as_of: datetime):
    folder = data_dir / REGISTRY_DIR
    entries = _q1_entries(_read_manifest(folder))
    models = (_read_q1(folder, version, entry) for version, entry in entries.items() if pattern.fullmatch(version))
    eligible = [model for model in models if model.training_cutoff < slate_date and model.trained_at_utc <= as_of]
    return max(eligible, key=lambda model: (model.trained_at_utc, model.model_version), default=None)


def load_q1_model(data_dir: Path, slate_date: date, *, as_of: datetime) -> "Q1Model | None":
    """Return the most recently fitted B0 model whose cutoff precedes the slate date."""
    return _latest_q1(data_dir, Q1_VERSION, slate_date, as_of)


def load_q1_challenger(data_dir: Path, slate_date: date, *, as_of: datetime) -> "Q1Challenger | None":
    """Return the most recently fitted Ridge Challenger whose cutoff precedes the slate date."""
    return _latest_q1(data_dir, Q1_CHALLENGER_VERSION, slate_date, as_of)


def load_q1_version(data_dir: Path, version: str) -> "Q1Model | Q1Challenger":
    folder = data_dir / REGISTRY_DIR
    entries = _q1_entries(_read_manifest(folder))
    if version not in entries:
        raise ValueError(f"Unknown registered Q1 model {version}")
    return _read_q1(folder, version, entries[version])


def _q1_state(manifest: dict, entries: dict) -> str:
    """Replay the Q1 Champion decisions: ``B0`` (the latest B0 model) or an activated Challenger version."""
    decisions = manifest.get("q1_decisions", [])
    if not isinstance(decisions, list):
        raise ValueError("Invalid Q1 decision history")
    champion, last = Q1_B0, None
    for row in decisions:
        if not (
            isinstance(row, dict) and row.get("action") in {"activate", "rollback"}
            and row.get("previous_champion") == champion and row.get("model_version") != champion
            and (row.get("model_version") == Q1_B0 or (
                Q1_CHALLENGER_VERSION.fullmatch(str(row.get("model_version"))) and row["model_version"] in entries))
            and isinstance(row.get("reason"), str) and row["reason"].strip()
            and isinstance(row.get("decided_at_utc"), str)
        ):
            raise ValueError("Invalid Q1 decision")
        decided = utc_datetime(row["decided_at_utc"])
        if last is not None and decided < last:
            raise ValueError("Q1 decisions must be chronological")
        if row["action"] == "activate" and not (row.get("evidence") or {}).get("passed"):
            raise ValueError("A Q1 activation without passing evidence is recorded")
        champion, last = row["model_version"], decided
    return champion


def active_q1(data_dir: Path) -> str:
    """The Q1 Champion in force: ``B0`` unless an approved activation of a Challenger is recorded."""
    manifest = _read_manifest(data_dir / REGISTRY_DIR)
    return _q1_state(manifest, _q1_entries(manifest))


def activate_q1_model(data_dir: Path, model_version: str, *, evidence: Mapping, approved: bool, reason: str,
                      as_of: datetime | None = None) -> dict:
    """Make a registered Challenger the Q1 Champion, only with explicit approval and passing gate evidence."""
    if approved is not True:
        raise ValueError("Changing the active Q1 model requires explicit confirmation")
    if not Q1_CHALLENGER_VERSION.fullmatch(model_version):
        raise ValueError("Select a registered Q1 Challenger version to activate")
    if evidence.get("challenger_model_version") != model_version:
        raise ValueError("The Q1 gate evidence belongs to a different model")
    if not evidence.get("passed"):
        raise ValueError("Q1 activation gate failed. " + ". ".join(evidence.get("reasons") or ()))
    folder = data_dir / REGISTRY_DIR
    with _locked(folder / "registry.lock"):
        manifest = _read_manifest(folder)
        entries = _q1_entries(manifest)
        current = _q1_state(manifest, entries)
        if model_version not in entries or model_version == current:
            raise ValueError("Select a registered Q1 Challenger that is not already active")
        _read_q1(folder, model_version, entries[model_version])
        row = _q1_decision(manifest, entries, action="activate", previous=current, version=model_version,
                           reason=reason, as_of=as_of, evidence=dict(evidence))
        _write_manifest(folder, manifest)
    return row


def rollback_q1_model(data_dir: Path, *, approved: bool, reason: str, as_of: datetime | None = None) -> dict:
    """Restore the previous Q1 Champion and append the rollback decision."""
    if approved is not True:
        raise ValueError("Rolling back the active Q1 model requires explicit confirmation")
    folder = data_dir / REGISTRY_DIR
    with _locked(folder / "registry.lock"):
        manifest = _read_manifest(folder)
        entries = _q1_entries(manifest)
        current = _q1_state(manifest, entries)
        decisions = manifest.get("q1_decisions", [])
        if not decisions:
            raise ValueError("No previous Q1 Champion is available for rollback")
        previous = decisions[-1]["previous_champion"]
        if previous != Q1_B0:
            _read_q1(folder, previous, entries[previous])
        row = _q1_decision(manifest, entries, action="rollback", previous=current, version=previous,
                           reason=reason, as_of=as_of)
        _write_manifest(folder, manifest)
    return row


def _q1_decision(manifest: dict, entries: dict, *, action: str, previous: str, version: str, reason: str,
                 as_of: datetime | None, evidence: dict | None = None) -> dict:
    row = {"action": action, "previous_champion": previous, "model_version": version, "reason": _reason(reason),
           "decided_at_utc": utc_text(as_of or datetime.now(UTC))}
    if evidence is not None:
        row["evidence"] = evidence
    manifest.setdefault("q1_decisions", []).append(row)
    _q1_state(manifest, entries)
    return row


def q1_registry_rows(data_dir: Path) -> list[dict]:
    """The Q1 family on its own: B0 models and Ridge Challengers, with the Q1 Champion marked active."""
    folder = data_dir / REGISTRY_DIR
    manifest = _read_manifest(folder)
    try:
        entries = _q1_entries(manifest)
        active = _q1_state(manifest, entries)
    except ValueError:
        entries, active = {}, Q1_B0
    rows = []
    for version, entry in sorted(entries.items()):
        challenger = bool(Q1_CHALLENGER_VERSION.fullmatch(version))
        row = {"model_version": version, "kind": "Ridge Challenger" if challenger else "B0", "status": "Superseded",
               "is_active": 0, "reason": entry["reason"]}
        try:
            model = _read_q1(folder, version, entry)
        except (OSError, ValueError):
            row.update(status="Unavailable", reason="Q1 artifact verification failed")
            rows.append(row)
            continue
        artifact = model.artifact
        row.update(trained_at_utc=utc_text(model.trained_at_utc), training_cutoff=model.training_cutoff.isoformat(),
                   parameters_sha256=model.parameters_sha256)
        if challenger:
            row.update(training_start=artifact["training"]["from"], training_end=artifact["training"]["through"],
                       games=artifact["training"]["games"], residual_games=artifact["residuals"]["games"],
                       features=artifact["feature_set"], alpha=artifact["alpha"],
                       feature_version=artifact["feature_version"])
        else:
            row.update(training_start=artifact["training"]["from"], training_end=artifact["training"]["through"],
                       games=artifact["games"],
                       residual_games=", ".join(f"{name} {item['games']}" for name, item in artifact["residuals"].items()),
                       features="league Q1 share x base points; own and opponent missing-core buckets")
        rows.append(row)
    usable = [row for row in rows if row["status"] != "Unavailable"]
    b0 = [row for row in usable if row["kind"] == "B0"]
    ridge = [row for row in usable if row["kind"] != "B0"]

    def newest(items: list[dict]) -> dict | None:
        return max(items, key=lambda row: (row["trained_at_utc"], row["model_version"]), default=None)

    latest_b0, latest_ridge = newest(b0), newest(ridge)
    if latest_b0 is not None:
        latest_b0["status"] = "Q1 Champion" if active == Q1_B0 else "B0 (not active)"
        latest_b0["is_active"] = int(active == Q1_B0)
    for row in ridge:
        if row["model_version"] == active:
            row.update(status="Q1 Champion", is_active=1)
    if latest_ridge is not None and latest_ridge["model_version"] != active:
        latest_ridge["status"] = "Q1 challenger (shadow)"
    return rows


def load_models(data_dir: Path, frozen_v3: FrozenV3Model, *, slate_date: date | None = None) -> ModelSelection:
    """Resolve the approved champion and latest usable challenger without changing roles."""
    folder = data_dir / REGISTRY_DIR
    manifest = _read_manifest(folder)
    active, rejected = _registry_state(manifest)
    models = {
        version: _read_artifact(folder, manifest, version)[1]
        for version in manifest["artifacts"] if version not in rejected
    }
    champion = frozen_v3 if active == BENCHMARK else models[active]
    if isinstance(champion, RefitModel) and slate_date is not None and champion.training_cutoff >= slate_date:
        raise ValueError("The active model was fitted through the requested slate date")
    eligible = [
        model for version, model in models.items() if version != active
        and (slate_date is None or model.training_cutoff < slate_date)
    ]
    latest = max(eligible, key=lambda model: (model.trained_at_utc, model.model_version), default=None)
    challengers = ([frozen_v3] if active != BENCHMARK else []) + ([latest] if latest is not None else [])
    cutoff = max((model.training_cutoff for model in models.values()), default=V3_TRAINING_END)
    return ModelSelection(champion, tuple(challengers), cutoff)


def _validation(rows: list[FeatureRow]) -> dict:
    days = sorted({row.game.game_date for row in rows})
    result = {
        "status": "insufficient_sample",
        "protocol": "latest fifth of league dates, scored before the full cohort refit",
    }
    if len(days) < 3:
        return result
    validation_start = days[-max(1, len(days) // 5)]
    earlier = [row for row in rows if row.game.game_date < validation_start]
    later = [row for row in rows if row.game.game_date >= validation_start]
    if len({row.game.home_win for row in earlier}) != 2:
        return result
    try:
        forecast = ModelSuite.fit(earlier).predict(later)
    except ValueError as error:
        if "positive population dispersion" in str(error):
            return result
        raise
    predictions = [{
        "p_selected_home": float(probability),
        "projected_margin": float(margin),
        "projected_total": float(total),
    } for probability, margin, total in zip(
        forecast.probabilities["margin_normal"], forecast.projected_margin, forecast.projected_total, strict=True,
    )]
    outcomes = [{"home_score": row.game.home_score, "away_score": row.game.away_score} for row in later]
    return {
        **result,
        "status": "chronological_validation_before_full_refit",
        "training_observations": len(earlier),
        "training_end": earlier[-1].game.game_date.isoformat(),
        "observations": len(later),
        "validation_start": validation_start.isoformat(),
        "validation_end": later[-1].game.game_date.isoformat(),
        **score_quality(predictions, outcomes),
    }


def _cohort(
    games: Iterable[Game], training_cutoff: date, start_season: int | None, end_season: int | None,
    window_seasons: int | None,
) -> tuple[list[Game], list[FeatureRow]]:
    if any(type(value) is not int or value < 1
           for value in (start_season, end_season, window_seasons) if value is not None):
        raise ValueError("Training season limits and rolling length must be positive integers")
    history = sorted(
        (game for game in games if game.game_date <= training_cutoff and game.stage in HISTORY_STAGES),
        key=lambda game: (game.game_date, game.game_id),
    )
    if not history:
        raise ValueError("No completed game history through the requested training date")
    if any(
        type(game.home_score) is not int or type(game.away_score) is not int
        or min(game.home_score, game.away_score) <= 0 or game.home_score == game.away_score
        or game.home_team_id == game.away_team_id
        for game in history
    ):
        raise ValueError("Training requires valid final scores and distinct teams")
    end = end_season if end_season is not None else max(game.season_end_year for game in history)
    start = start_season if start_season is not None else min(game.season_end_year for game in history)
    if window_seasons is not None:
        start = max(start, end - window_seasons + 1)
    rows = [
        row for row in build_features(history)
        if _eligible(row.game) and start <= row.game.season_end_year <= end
    ]
    if not rows:
        raise ValueError("The requested training range contains no eligible regular-season games")
    return history, rows


def _write_manifest(folder: Path, manifest: dict) -> None:
    _atomic_write(folder / "registry.json", (canonical_json(manifest) + "\n").encode())


def _reason(reason: str) -> str:
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("A reason is required for a model registry action")
    return reason.strip()


def train_challenger(
    data_dir: Path, games: Iterable[Game], *, training_cutoff: date, start_season: int | None = None,
    end_season: int | None = None, window_seasons: int | None = None, elo_variant: str = "E0",
    reason: str = "Manual training", provenance: dict | None = None, trained_at: datetime | None = None,
) -> dict:
    """Register a Ridge candidate with date-grouped inputs, without activating it."""
    trained_at = trained_at or datetime.now(UTC)
    timestamp = utc_text(trained_at)
    if type(training_cutoff) is not date or training_cutoff > trained_at.astimezone(LEAGUE_ZONE).date():
        raise ValueError("Training cutoff must be an NBA league date through today")
    if elo_variant not in DEPLOYABLE_ELO:
        raise ValueError("Only verified E0 features are deployable in the v3.2 registry")
    reason = _reason(reason)
    history, rows = _cohort(games, training_cutoff, start_season, end_season, window_seasons)
    training = {
        "cutoff": training_cutoff.isoformat(),
        "start": rows[0].game.game_date.isoformat(),
        "end": rows[-1].game.game_date.isoformat(),
        "start_season": rows[0].game.season_end_year,
        "end_season": rows[-1].game.season_end_year,
        "requested_start_season": start_season,
        "requested_end_season": end_season,
        "window_seasons": window_seasons,
        "observations": len(rows),
        "history_sha256": _input_fingerprint(history),
        "cohort_sha256": _input_fingerprint([row.game for row in rows]),
        "data_kind": "earlier-date reconstruction from accepted final NBA results",
        "source": provenance if provenance is not None else {},
    }
    model = ModelSuite.fit(rows)
    parameters = {
        **model.parameters(),
        "selection_sha256": fingerprint({"training": training, "features": list(PREDICTOR_NAMES)}),
        "probability_model": "margin_normal",
        "sigmoid": None,
        "elo": asdict(EloConfig()),
    }
    fitted = FrozenV3Model.from_parameters(parameters)
    body = {
        "format": MODEL_FORMAT,
        "family": "Ridge",
        "feature_version": FEATURE_VERSION,
        "features": list(PREDICTOR_NAMES),
        "elo_variant": elo_variant,
        "training": training,
        "trained_at_utc": timestamp,
        "validation": _validation(rows),
        "parameters": parameters,
        "parameters_sha256": fitted.parameters_sha256,
        "reason": reason,
    }
    version = _artifact_version(body)
    artifact = {**body, "model_version": version}
    payload = (canonical_json(artifact) + "\n").encode()
    checksum = hashlib.sha256(payload).hexdigest()
    folder = data_dir / REGISTRY_DIR
    with _locked(folder / "registry.lock"):
        state = _read_manifest(folder)
        _registry_state(state)
        resource = folder / "artifacts" / f"{version}.json"
        if resource.exists():
            if hashlib.sha256(resource.read_bytes()).hexdigest() != checksum:
                raise ValueError(f"Immutable model artifact already differs for {version}")
        else:
            _atomic_write(resource, payload)
        state["artifacts"][version] = checksum
        _write_manifest(folder, state)
    return {**artifact, "artifact_sha256": checksum}


def registry_rows(data_dir: Path, *, frozen_v3: FrozenV3Model | None = None) -> list[dict]:
    folder = data_dir / REGISTRY_DIR
    manifest = _read_manifest(folder)
    active, rejected = _registry_state(manifest)
    rows = [{
        "model_version": BENCHMARK, "status": "Benchmark", "is_active": int(active == BENCHMARK),
        "training_start": "2018-10-16", "training_end": V3_TRAINING_END.isoformat(),
        "training_cutoff": V3_TRAINING_END.isoformat(), "start_season": 2019, "end_season": 2022,
        "observations": 4505,
        "features": ", ".join(PREDICTOR_NAMES), "elo_variant": "E0",
        "parameters_sha256": frozen_v3.parameters_sha256 if frozen_v3 is not None else None,
        "reason": "Frozen v3 benchmark",
    }]
    reasons = {action["model_version"]: action["reason"] for action in manifest["decisions"]}
    for version in sorted(manifest["artifacts"]):
        artifact, model = _read_artifact(folder, manifest, version)
        training = artifact["training"]
        validation = artifact["validation"]
        rows.append({
            "model_version": version,
            "status": "Active" if version == active else "Rejected" if version in rejected else "Candidate",
            "is_active": int(version == active),
            "trained_at_utc": artifact["trained_at_utc"],
            "training_start": training["start"],
            "training_end": training["end"],
            "training_cutoff": training["cutoff"],
            "start_season": training["start_season"],
            "end_season": training["end_season"],
            "observations": training["observations"],
            "features": ", ".join(artifact["features"]),
            "elo_variant": artifact["elo_variant"],
            "validation_log_loss": validation.get("log_loss"),
            "validation_brier": validation.get("brier"),
            "parameters_sha256": model.parameters_sha256,
            "reason": reasons.get(version, artifact["reason"]),
        })
    try:
        ensembles = _ensemble_entries(manifest)
        retired = _ensemble_rollbacks(manifest, ensembles)
    except ValueError:
        ensembles, retired = {}, {}
    for version, entry in sorted(ensembles.items()):
        rollback = retired.get(version)
        row = {"model_version": version, "is_active": 0, "status": "Rejected" if rollback else "Candidate",
               "reason": rollback["reason"] if rollback else entry["reason"]}
        try:
            candidate = _read_ensemble(folder, version, entry)
        except (OSError, ValueError):
            row.update(status="Unavailable", reason="Ensemble artifact verification failed")
        else:
            training = candidate.metadata["training"]
            validation = candidate.metadata.get("validation", {})
            row.update(
                trained_at_utc=utc_text(candidate.trained_at_utc),
                training_start=training["start"], training_end=training["end"],
                training_cutoff=candidate.training_cutoff.isoformat(),
                start_season=training.get("start_season"), end_season=training.get("end_season"),
                observations=training["observations"], features=", ".join(candidate.metadata["features"]),
                elo_variant=candidate.metadata.get("elo_variant", "E0"),
                validation_log_loss=validation.get("log_loss"), validation_brier=validation.get("brier_score"),
                parameters_sha256=candidate.parameters_sha256,
            )
        rows.append(row)
    return rows


def promotion_gate_rows(
    data_dir: Path, *, forecasts: Iterable[dict], results: Iterable[dict], as_of: datetime,
) -> list[dict]:
    """The activation gate of each eligible candidate against the active model, as Change Active Model applies it.

    This only reports ``promotion_evidence``; the gate and its limits are unchanged and activation still checks them.
    """
    folder = data_dir / REGISTRY_DIR
    manifest = _read_manifest(folder)
    active, rejected = _registry_state(manifest)
    forecasts, results = list(forecasts), list(results)
    rows = []
    for version in sorted(manifest["artifacts"]):
        if version in {active, BENCHMARK} or version in rejected or ENSEMBLE_VERSION.fullmatch(version):
            continue
        row = {"model_version": version, "champion_version": active, "evaluated_at_utc": utc_text(as_of),
               "minimum_games": PROMOTION_MINIMUM}
        try:
            _, model = _read_artifact(folder, manifest, version)
        except (OSError, ValueError):
            rows.append({**row, "reasons": "The candidate artifact could not be verified"})
            continue
        evidence = promotion_evidence(
            forecasts, results, champion_version=active, challenger_version=version,
            as_of=as_of, training_cutoff=model.training_cutoff, trained_at=model.trained_at_utc,
        )
        models = evidence["models"]
        row.update({
            "paired_games": evidence["paired_games"], "first_game_date": evidence.get("first_game_date"),
            "last_game_date": evidence.get("last_game_date"), "observed_classes": evidence["observed_classes"],
            "passed": int(evidence["passed"]), "reasons": ". ".join(evidence["reasons"]),
            "elo_log_loss": models.get("elo_baseline", {}).get("log_loss"),
        })
        for role, key in (("champion", active), ("candidate", version)):
            for metric in GATE_METRICS:
                row[f"{role}_{metric}"] = models.get(key, {}).get(metric)
        rows.append(row)
    return rows


def _decision(manifest: dict, *, action: str, previous: str, version: str, reason: str,
              as_of: datetime | None, evidence: dict | None = None) -> dict:
    timestamp = utc_text(as_of or datetime.now(UTC))
    if manifest["decisions"] and manifest["decisions"][-1]["decided_at_utc"] > timestamp:
        raise ValueError("Model registry decisions must be chronological")
    row = {
        "action": action, "previous_champion": previous, "model_version": version,
        "reason": _reason(reason), "decided_at_utc": timestamp,
    }
    if evidence is not None:
        row["evidence"] = evidence
    manifest["decisions"].append(row)
    return row


def activate_model(
    data_dir: Path, model_version: str, *, forecasts: Iterable[dict], results: Iterable[dict],
    approved: bool, reason: str, as_of: datetime | None = None,
) -> dict:
    """Promote only an explicitly approved candidate that passes the prospective gate."""
    if approved is not True:
        raise ValueError("Activating a model requires explicit user approval")
    if ENSEMBLE_VERSION.fullmatch(model_version):
        raise ValueError("This ensemble version is registered for shadow evaluation only")
    folder = data_dir / REGISTRY_DIR
    moment = as_of or datetime.now(UTC)
    with _locked(folder / "registry.lock"):
        manifest = _read_manifest(folder)
        active, rejected = _registry_state(manifest)
        if model_version in {BENCHMARK, active} or model_version in rejected:
            raise ValueError("Select an eligible candidate version for activation")
        _, model = _read_artifact(folder, manifest, model_version)
        evidence = promotion_evidence(
            forecasts, results, champion_version=active, challenger_version=model_version,
            as_of=moment, training_cutoff=model.training_cutoff, trained_at=model.trained_at_utc,
        )
        if not evidence["passed"]:
            raise ValueError("Activation gate failed. " + ". ".join(evidence["reasons"]))
        row = _decision(manifest, action="activate", previous=active, version=model_version,
                        reason=reason, as_of=moment, evidence=evidence)
        _write_manifest(folder, manifest)
    return row


def rollback_model(data_dir: Path, *, approved: bool, reason: str, as_of: datetime | None = None) -> dict:
    """Restore the previous verified champion and append the rollback decision."""
    if approved is not True:
        raise ValueError("Rolling back a model requires explicit user approval")
    folder = data_dir / REGISTRY_DIR
    with _locked(folder / "registry.lock"):
        manifest = _read_manifest(folder)
        active, rejected = _registry_state(manifest)
        previous = next((
            decision["previous_champion"] for decision in reversed(manifest["decisions"])
            if decision["action"] in {"activate", "rollback"}
        ), None)
        if previous is None or previous in rejected:
            raise ValueError("No previous approved champion is available for rollback")
        if previous != BENCHMARK:
            _read_artifact(folder, manifest, previous)
        row = _decision(manifest, action="rollback", previous=active, version=previous,
                        reason=reason, as_of=as_of)
        _write_manifest(folder, manifest)
    return row


def reject_model(data_dir: Path, model_version: str, *, reason: str, as_of: datetime | None = None) -> dict:
    """Remove a candidate from shadow selection while preserving its training artifact."""
    folder = data_dir / REGISTRY_DIR
    with _locked(folder / "registry.lock"):
        manifest = _read_manifest(folder)
        active, rejected = _registry_state(manifest)
        ever_active = {row["model_version"] for row in manifest["decisions"]
                       if row["action"] in {"activate", "rollback"}}
        if model_version in {BENCHMARK, active} or model_version in rejected | ever_active:
            raise ValueError("Select a candidate that has never been activated")
        _read_artifact(folder, manifest, model_version)
        row = _decision(manifest, action="reject", previous=active, version=model_version,
                        reason=reason, as_of=as_of)
        _write_manifest(folder, manifest)
    return row
