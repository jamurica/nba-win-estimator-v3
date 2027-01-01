"""Fit, verify and select immutable local model artifacts for live forecasts."""

import hashlib
import json
import math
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
GATE_PROTOCOL = "v1"  # Ensembles registered under docs/ENSEMBLE_GATE_PROTOCOL.md.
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


def registered_files(data_dir: Path) -> dict[str, str]:
    """The registered checksum of every model file, by its path under the data directory."""
    manifest = _read_manifest(data_dir / REGISTRY_DIR)
    checksums = {**manifest["artifacts"], **{
        version: entry["sha256"] for version, entry in (*_ensemble_entries(manifest).items(),
                                                        *_q1_entries(manifest).items())}}
    return {(REGISTRY_DIR / "artifacts" / f"{version}.json").as_posix(): checksum
            for version, checksum in sorted(checksums.items())}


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
    for item in entries.values():
        if "gate" in item and not (item["gate"] == GATE_PROTOCOL and isinstance(item.get("registered_at_utc"), str)):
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


def register_ensemble(data_dir: Path, artifact: Path, *, reason: str, gate: bool = True,
                      registered_at: datetime | None = None) -> "V40Ensemble":
    """Record an immutable ensemble. Under the gate protocol it becomes the Candidate and never goes live by itself.

    ``gate=False`` records an entry under the earlier rule (newest registered is live): only for tests of the legacy
    behaviour and of the upgrade. Production always registers under the gate.
    """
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
        _ensemble_decisions(manifest, entries)
        target = folder / "artifacts" / f"{version}.json"
        if target.exists() and target.read_bytes() != payload:
            raise ValueError(f"Immutable model artifact already differs for {version}")
        if not target.exists():
            _atomic_write(target, payload)
        if version not in entries:
            entry = {"sha256": digest, "reason": reason}
            if gate:
                entry.update(gate=GATE_PROTOCOL, registered_at_utc=utc_text(registered_at or datetime.now(UTC)))
            entries[version] = entry
        _read_ensemble(folder, version, entries[version])
        manifest["ensembles"] = entries
        _write_manifest(folder, manifest)
    return candidate


def _gated(entry: Mapping) -> bool:
    return entry.get("gate") == GATE_PROTOCOL


def _eligible_ensembles(folder: Path, manifest: dict, slate_date: date, as_of: datetime) -> list["V40Ensemble"]:
    """The earlier rule, over the entries registered before the gate protocol only."""
    entries = _ensemble_entries(manifest)
    retired = _ensemble_rollbacks(manifest, entries)
    excluded = {version for version, row in retired.items() if utc_datetime(row["decided_at_utc"]) <= as_of}
    candidates = (_read_ensemble(folder, version, entry) for version, entry in entries.items()
                  if version not in excluded and not _gated(entry))
    return sorted(
        (model for model in candidates if model.training_cutoff < slate_date and model.trained_at_utc <= as_of),
        key=lambda model: (model.trained_at_utc, model.model_version), reverse=True,
    )


def _ensemble_decisions(manifest: dict, entries: Mapping) -> list[dict]:
    """Validate the appended activation and rollback decisions of the gate protocol and replay them."""
    rows = manifest.get("ensemble_decisions", [])
    if not isinstance(rows, list):
        raise ValueError("Invalid ensemble decision history")
    active, stack, last = None, [], None
    for index, row in enumerate(rows):
        if not (
            isinstance(row, dict) and row.get("action") in {"activate", "rollback"}
            and isinstance(row.get("reason"), str) and row["reason"].strip()
            and isinstance(row.get("decided_at_utc"), str)
            and (row.get("model_version") is None or row.get("model_version") in entries)
            and (row.get("previous_version") is None or row.get("previous_version") in entries)
        ):
            raise ValueError("Invalid ensemble decision")
        decided = utc_datetime(row["decided_at_utc"])
        if last is not None and decided < last:
            raise ValueError("Ensemble decisions must be chronological")
        if index == 0:
            active = row["previous_version"]
        if row["previous_version"] != active:
            raise ValueError("Inconsistent ensemble decision history")
        if row["action"] == "activate":
            version = row["model_version"]
            evidence = row.get("evidence") or {}
            if version is None or not _gated(entries[version]) or not evidence.get("passed"):
                raise ValueError("An ensemble activation without a passed gate is recorded")
            if evidence.get("active_model_version") != active:
                raise ValueError("An ensemble activation on a pass measured against another Active is recorded")
            if evidence.get("exception") and not (index == 0 and _never_active(manifest, entries)):
                raise ValueError("A first ensemble is recorded although another one was Active")
            stack.append(active)
            active = version
        else:
            if not stack or row["model_version"] != stack[-1]:
                raise ValueError("An ensemble rollback must restore the previous Active ensemble")
            active = stack.pop()
        last = decided
    return rows


FIRST_ENSEMBLE = "First ensemble"  # The Candidate of a registry in which no ensemble was ever Active.
# ``passed`` is the word that every version reads before it accepts an activation. Nothing was measured here, and the
# other fields say so.
FIRST_EVIDENCE = {"passed": True, "exception": "first-ensemble-v1", "active_model_version": None, "games": 0,
                  "reasons": ["No ensemble was ever Active, so there was nothing to compare this one with. No gate ran"]}


def _never_active(manifest: Mapping, entries: Mapping) -> bool:
    """True while no ensemble was ever Active: none from before the gate protocol, and no decision or rollback."""
    rows = manifest.get("ensemble_decisions") or []
    return (all(_gated(entry) for entry in entries.values()) and not manifest.get("ensemble_rollbacks")
            and all(row.get("previous_version") is None for row in rows[:1]))


def _gate_verdicts(manifest: dict, entries: Mapping) -> dict:
    verdicts = manifest.get("ensemble_gate_verdicts", {})
    if not isinstance(verdicts, dict) or any(
        version not in entries or not _gated(entries[version]) or not isinstance(row, dict)
        or not isinstance(row.get("passed"), bool) or not isinstance(row.get("evaluated_at_utc"), str)
        for version, row in verdicts.items()
    ):
        raise ValueError("Invalid ensemble gate verdicts")
    return verdicts


NO_LONGER_VALID = "No longer valid"
PASS_NO_LONGER_VALID = "Pass no longer valid: the Active ensemble changed. A new Candidate is needed."


@dataclass(frozen=True, slots=True)
class EnsembleRoles:
    """The Active ensemble and the Candidate in force at one moment, by replaying the registry."""

    active: str | None
    candidate: str | None
    state: str  # "Counting", "Eligible", "Failed", "No longer valid" or "First ensemble"; "" without a Candidate
    gate_start: datetime | None  # Common forecasts count from here: the later of registration and the last change
    active_since: datetime | None  # The last change of the Active ensemble; None while the earlier rule holds
    restores: str | None  # What a rollback would restore
    can_roll_back: bool
    verdict: dict | None
    statuses: dict[str, str]
    decided: bool  # True once any gate decision is in force
    q1_by_base: bool = False  # True from the first activation or rollback under the protocol: Q1 follows the base
    unproven: frozenset = frozenset()  # Gated versions never Active: their Q1 models are never used

    @property
    def journals_candidate(self) -> bool:
        return self.candidate is not None and self.state in {"Counting", "Eligible", FIRST_ENSEMBLE}

    @property
    def can_activate(self) -> bool:
        """A passed gate, or the first ensemble of an installation: there is nothing to compare it with."""
        return self.candidate is not None and self.state in {"Eligible", FIRST_ENSEMBLE}


def _replay(manifest: dict, entries: Mapping, as_of: datetime) -> tuple[str | None, list, datetime | None, set]:
    rows = [row for row in _ensemble_decisions(manifest, entries) if utc_datetime(row["decided_at_utc"]) <= as_of]
    if not rows:
        return None, [], None, set()
    active, stack = rows[0]["previous_version"], []
    for row in rows:
        if row["action"] == "activate":
            stack.append(active)
            active = row["model_version"]
        else:
            active = stack.pop()
    return active, stack, utc_datetime(rows[-1]["decided_at_utc"]), {
        row["model_version"] for row in rows if row["action"] == "activate"} | {
        row["previous_version"] for row in rows if row["previous_version"]}


def ensemble_roles(data_dir: Path, slate_date: date, *, as_of: datetime) -> EnsembleRoles:
    """Resolve the Active ensemble and the Candidate as of ``as_of``.

    Before the first gate decision the Active ensemble follows the earlier rule over the entries registered before
    the protocol: the newest whose cutoff precedes the slate date and that was not rolled back. A Candidate is the
    newest entry registered under the protocol that has never been Active; older ones are Superseded.
    """
    folder = data_dir / REGISTRY_DIR
    manifest = _read_manifest(folder)
    entries = _ensemble_entries(manifest)
    retired = _ensemble_rollbacks(manifest, entries)
    verdicts = _gate_verdicts(manifest, entries)
    decided_active, stack, decided_at, ever_active = _replay(manifest, entries, as_of)
    protocol_rollback = any(row.get("gate") == GATE_PROTOCOL and utc_datetime(row["decided_at_utc"]) <= as_of
                            for row in retired.values())
    legacy = _eligible_ensembles(folder, manifest, slate_date, as_of)
    legacy_changes = [utc_datetime(row["decided_at_utc"]) for row in retired.values()
                      if utc_datetime(row["decided_at_utc"]) <= as_of]
    if decided_at is not None:
        active = decided_active
        restores = stack[-1] if stack else None
        can_roll_back = bool(stack)
    else:
        active = legacy[0].model_version if legacy else None
        restores = legacy[1].model_version if len(legacy) > 1 else None
        can_roll_back = bool(legacy)
    changes = [moment for moment in (decided_at, *legacy_changes) if moment is not None]
    active_since = max(changes, default=None)
    gated = sorted(
        ((utc_datetime(entry["registered_at_utc"]), version) for version, entry in entries.items()
         if _gated(entry) and utc_datetime(entry["registered_at_utc"]) <= as_of),
    )
    candidate, state, start, verdict = None, "", None, None
    if gated and gated[-1][1] not in ever_active and gated[-1][1] != active:
        registered, candidate = gated[-1]
        row = verdicts.get(candidate)
        verdict = row if row is not None and utc_datetime(row["evaluated_at_utc"]) <= as_of else None
        if verdict is None:
            first = active is None and not manifest.get("ensemble_decisions") and _never_active(manifest, entries)
            state = FIRST_ENSEMBLE if first else "Counting"
        elif not verdict["passed"]:
            state = "Failed"  # A failed Candidate is never reopened.
        else:
            # A pass counts only against the Active it was measured against, and only while that Active has not
            # changed since: after any change a new Candidate is needed, even if the same version is Active again.
            changed = active_since is not None and active_since > utc_datetime(verdict["evaluated_at_utc"])
            valid = verdict.get("active_model_version") == active and not changed
            state = "Eligible" if valid else NO_LONGER_VALID
        start = max(registered, active_since) if active_since else registered
    statuses = {}
    for version, entry in entries.items():
        if version == active:
            statuses[version] = "Active ensemble"
        elif version == candidate:
            statuses[version] = "Candidate" if state == "Counting" else state
        elif version in retired:
            statuses[version] = "Rejected"  # Removed by the earlier rollback (ROLLBACK SHADOW before any activation)
        elif version in ever_active:
            statuses[version] = "Retired"
        elif _gated(entry):
            statuses[version] = "Superseded"
        else:
            statuses[version] = "Earlier"
    unproven = frozenset(version for version, entry in entries.items()
                         if _gated(entry) and version not in ever_active and version != active)
    return EnsembleRoles(active, candidate, state, start, active_since, restores, can_roll_back, verdict, statuses,
                         decided_at is not None, decided_at is not None or protocol_rollback, unproven)


def active_ensemble(data_dir: Path, slate_date: date, *, as_of: datetime) -> "V40Ensemble | None":
    """The verified Active ensemble: the only ensemble that prices lines, bases Q1 and is the main ensemble."""
    version = ensemble_roles(data_dir, slate_date, as_of=as_of).active
    if version is None:
        return None
    model = load_ensemble_version(data_dir, version)
    if model.training_cutoff >= slate_date:
        raise ValueError("The Active ensemble was fitted through the requested slate date")
    return model


def load_ensemble_candidate(data_dir: Path, slate_date: date, *, as_of: datetime) -> "V40Ensemble | None":
    """The Active ensemble, under its earlier name. A Candidate of the gate protocol is never returned here."""
    return active_ensemble(data_dir, slate_date, as_of=as_of)


def gate_candidate(data_dir: Path, slate_date: date, *, as_of: datetime) -> "tuple[V40Ensemble | None, EnsembleRoles]":
    """The verified Candidate while it is journaled (Counting or Eligible), with the roles it was resolved from."""
    roles = ensemble_roles(data_dir, slate_date, as_of=as_of)
    if not roles.journals_candidate:
        return None, roles
    model = load_ensemble_version(data_dir, roles.candidate)
    if model.training_cutoff >= slate_date:
        return None, roles
    return model, roles


def season_candidates(data_dir: Path, season: int, *, as_of: datetime) -> list[dict]:
    """The gated ensembles registered or judged in one season, oldest first, each with its verdict or None.

    A Candidate that went on counting into the next season gets the verdict of that season. An ensemble that became
    Active as the first one never had a gate, so it does not take the one verdict of its season.
    """
    from .total_shrink import season_of

    def within(moment: datetime) -> bool:
        return moment <= as_of and season_of(moment.astimezone(LEAGUE_ZONE).date()) == season

    manifest = _read_manifest(data_dir / REGISTRY_DIR)
    entries = _ensemble_entries(manifest)
    verdicts = _gate_verdicts(manifest, entries)
    first = {row["model_version"] for row in _ensemble_decisions(manifest, entries)
             if (row.get("evidence") or {}).get("exception")}
    rows = [{"model_version": version, "registered_at_utc": entry["registered_at_utc"],
             "verdict": verdicts.get(version)} for version, entry in entries.items()
            if _gated(entry) and version not in first]
    return sorted((row for row in rows if within(utc_datetime(row["registered_at_utc"])) or (
        row["verdict"] and within(utc_datetime(row["verdict"]["evaluated_at_utc"])))),
        key=lambda row: (row["registered_at_utc"], row["model_version"]))


def ensemble_versions(data_dir: Path) -> tuple[str, ...]:
    """List every registered ensemble version, including rolled-back ones, without loading artifacts."""
    return tuple(sorted(_ensemble_entries(_read_manifest(data_dir / REGISTRY_DIR))))


def load_ensemble_version(data_dir: Path, version: str) -> "V40Ensemble":
    """Load one registered ensemble artifact with checksum verification, whatever its role."""
    folder = data_dir / REGISTRY_DIR
    entries = _ensemble_entries(_read_manifest(folder))
    if version not in entries:
        raise ValueError(f"Unknown registered ensemble {version}")
    return _read_ensemble(folder, version, entries[version])


def rollback_ensemble(data_dir: Path, slate_date: date, *, approved: bool, reason: str,
                      as_of: datetime | None = None, protocol: bool = False) -> str | None:
    """The earlier rollback: retire the newest earlier entry and return its verified predecessor if available."""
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
        row = {"model_version": eligible[0].model_version, "next_version": version,
               "decided_at_utc": utc_text(moment), "reason": _reason(reason)}
        if protocol:
            row["gate"] = GATE_PROTOCOL  # Made under the gate protocol: Q1 follows the base from now on.
        manifest.setdefault("ensemble_rollbacks", []).append(row)
        _ensemble_rollbacks(manifest, _ensemble_entries(manifest))
        _write_manifest(folder, manifest)
    return version


NO_Q1_FOR_BASE = ("No Q1 B0 model was fitted on {version}. Rolling back leaves Q1 without forecasts and without "
                  "prices until operation 16 fits a B0 on that base; no Q1 model of another base is used. "
                  "Enter ROLLBACK SHADOW WITHOUT Q1 to roll back anyway.")


def _b0_bases(folder: Path, manifest: dict) -> dict[str | None, list[str]]:
    """Every verified B0 by the ensemble version its Q1 residuals were fitted on (None: no ensemble base)."""
    bases: dict[str | None, list[str]] = {}
    for version, entry in _q1_entries(manifest).items():
        if not Q1_VERSION.fullmatch(version):
            continue
        try:
            model = _read_q1(folder, version, entry)
        except (OSError, ValueError):
            continue
        bases.setdefault(model.bases.get("ensemble", (None, ""))[0], []).append(version)
    return bases


def has_q1_for_base(data_dir: Path, version: str | None) -> bool:
    folder = data_dir / REGISTRY_DIR
    return bool(_b0_bases(folder, _read_manifest(folder)).get(version))


def record_gate_verdict(data_dir: Path, slate_date: date, version: str, evidence: Mapping, *,
                        as_of: datetime | None = None) -> dict:
    """Freeze the one gate verdict of the Candidate. It is never recomputed or replaced."""
    moment = as_of or datetime.now(UTC)
    folder = data_dir / REGISTRY_DIR
    with _locked(folder / "registry.lock"):
        manifest = _read_manifest(folder)
        entries = _ensemble_entries(manifest)
        verdicts = _gate_verdicts(manifest, entries)
        roles = ensemble_roles(data_dir, slate_date, as_of=moment)
        if roles.candidate != version or version in verdicts:
            raise ValueError("Only the counting Candidate gets one gate verdict")
        if evidence.get("active_model_version", roles.active) != roles.active:
            raise ValueError("The gate evidence was measured against another Active ensemble")
        numbers = [value for value in evidence.values() for value in (value if isinstance(value, list) else [value])
                   if isinstance(value, float)]
        if not all(map(math.isfinite, numbers)):
            raise ValueError("The gate evidence holds a number that is not finite, so no verdict is recorded")
        row = {**dict(evidence), "passed": bool(evidence["passed"]), "active_model_version": roles.active,
               "evaluated_at_utc": utc_text(moment)}
        verdicts[version] = row
        manifest["ensemble_gate_verdicts"] = verdicts
        _gate_verdicts(manifest, entries)
        _write_manifest(folder, manifest)
    return row


def activate_ensemble(data_dir: Path, version: str, slate_date: date, *, approved: bool, reason: str,
                      as_of: datetime | None = None) -> dict:
    """Make the Eligible Candidate the Active ensemble, only with explicit approval and a B0 on its base.

    The first ensemble of an installation needs no gate, because there is nothing to compare it with.
    """
    if approved is not True:
        raise ValueError("Activating an ensemble requires explicit confirmation")
    moment = as_of or datetime.now(UTC)
    folder = data_dir / REGISTRY_DIR
    with _locked(folder / "registry.lock"):
        manifest = _read_manifest(folder)
        entries = _ensemble_entries(manifest)
        roles = ensemble_roles(data_dir, slate_date, as_of=moment)
        if version != roles.candidate:
            raise ValueError("Select the ensemble Candidate to activate")
        if roles.state == NO_LONGER_VALID:
            raise ValueError(PASS_NO_LONGER_VALID)
        if not roles.can_activate:
            raise ValueError(f"The Candidate is {roles.state or 'not eligible'}: only an Eligible Candidate, "
                             "which passed its gate, can be activated")
        if not _b0_bases(folder, manifest).get(version):
            raise ValueError("Fit Q1 Model (16) has not fitted a B0 on the Candidate yet. Activation stopped.")
        _read_ensemble(folder, version, entries[version])
        row = {"action": "activate", "previous_version": roles.active, "model_version": version,
               "reason": _reason(reason), "decided_at_utc": utc_text(moment),
               "evidence": dict(FIRST_EVIDENCE) if roles.state == FIRST_ENSEMBLE else roles.verdict}
        manifest.setdefault("ensemble_decisions", []).append(row)
        _ensemble_decisions(manifest, entries)
        _write_manifest(folder, manifest)
    return row


def rollback_active_ensemble(data_dir: Path, slate_date: date, *, approved: bool, reason: str,
                             as_of: datetime | None = None, without_q1: bool = False) -> str | None:
    """Restore the previous Active ensemble. Its Q1 model is found by base; without one, only when asked."""
    if approved is not True:
        raise ValueError("Rolling back an ensemble shadow requires explicit confirmation")
    moment = as_of or datetime.now(UTC)
    folder = data_dir / REGISTRY_DIR
    roles = ensemble_roles(data_dir, slate_date, as_of=moment)
    if not roles.can_roll_back:
        raise ValueError("There is no previous Active ensemble to restore")
    target = roles.restores
    if target is not None and not without_q1 and not has_q1_for_base(data_dir, target):
        raise ValueError(NO_Q1_FOR_BASE.format(version=target))
    if not roles.decided:
        return rollback_ensemble(data_dir, slate_date, approved=True, reason=reason, as_of=moment, protocol=True)
    with _locked(folder / "registry.lock"):
        manifest = _read_manifest(folder)
        entries = _ensemble_entries(manifest)
        current = ensemble_roles(data_dir, slate_date, as_of=moment)
        if (current.active, current.restores) != (roles.active, roles.restores):
            raise ValueError("The ensemble roles changed during the rollback. Try again.")
        if target is not None:
            _read_ensemble(folder, target, entries[target])
        manifest.setdefault("ensemble_decisions", []).append({
            "action": "rollback", "previous_version": roles.active, "model_version": target,
            "reason": _reason(reason), "decided_at_utc": utc_text(moment),
        })
        _ensemble_decisions(manifest, entries)
        _write_manifest(folder, manifest)
    return target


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


def _latest_q1(data_dir: Path, pattern: re.Pattern, slate_date: date, as_of: datetime, keep=None):
    folder = data_dir / REGISTRY_DIR
    entries = _q1_entries(_read_manifest(folder))
    models = (_read_q1(folder, version, entry) for version, entry in entries.items() if pattern.fullmatch(version))
    eligible = [model for model in models if model.training_cutoff < slate_date and model.trained_at_utc <= as_of
                and (keep is None or keep(model))]
    return max(eligible, key=lambda model: (model.trained_at_utc, model.model_version), default=None)


IN_FORCE = object()  # load_q1_model without a base: the B0 in force, by the rule of active_q1_base.


def _base(model) -> str | None:
    return model.bases.get("ensemble", (None, ""))[0]


def load_q1_model(data_dir: Path, slate_date: date, *, as_of: datetime, base_version=IN_FORCE) -> "Q1Model | None":
    """Return the B0 in force: the most recently fitted one whose cutoff precedes the slate date, by this rule.

    - Until the first activation or rollback of an ensemble under the gate protocol (``base_version`` None): the
      newest B0, as before the protocol, except a B0 fitted on a gate-protocol ensemble that was never Active (a
      Candidate). A Candidate's Q1 model is never used before its activation.
    - From then on (``base_version`` a version): only a B0 fitted on that ensemble, never one of another base; with
      no Active ensemble, none.

    Two B0s fitted in one run carry different times (the Candidate's one second earlier), so the order is unambiguous.
    """
    unproven = None
    if base_version is IN_FORCE:
        by_base, base_version, unproven = _q1_rule(data_dir, slate_date, as_of)
        if by_base and base_version is None:
            return None
    if base_version is not None:
        return _latest_q1(data_dir, Q1_VERSION, slate_date, as_of, keep=lambda model: _base(model) == base_version)
    if unproven is None:
        unproven = _q1_rule(data_dir, slate_date, as_of)[2]
    return _latest_q1(data_dir, Q1_VERSION, slate_date, as_of, keep=lambda model: _base(model) not in unproven)


def _q1_rule(data_dir: Path, slate_date: date, as_of: datetime) -> tuple[bool, str | None, frozenset]:
    """Whether Q1 is selected by base, the base in force (the Active, possibly None) and the bases a B0 must never have.

    Before the first activation or rollback under the protocol only the registry manifest is read, as the earlier
    rule did: every gate-protocol ensemble is then unproven, because none has been Active.
    """
    manifest = _read_manifest(data_dir / REGISTRY_DIR)
    entries = _ensemble_entries(manifest)
    decided_at = _replay(manifest, entries, as_of)[2]
    protocol_rollback = any(row.get("gate") == GATE_PROTOCOL and utc_datetime(row["decided_at_utc"]) <= as_of
                            for row in _ensemble_rollbacks(manifest, entries).values())
    if decided_at is None and not protocol_rollback:
        return False, None, frozenset(version for version, entry in entries.items() if _gated(entry))
    roles = ensemble_roles(data_dir, slate_date, as_of=as_of)
    return True, roles.active, roles.unproven


def active_q1_base(data_dir: Path, slate_date: date, *, as_of: datetime) -> str | None:
    """The base a Q1 model must have: the Active ensemble from the first decision under the protocol, else None."""
    return _q1_rule(data_dir, slate_date, as_of)[1]


def pricing_base(data_dir: Path, slate_date: date, *, as_of: datetime) -> str | None:
    """The ensemble whose forecasts may price a new line, for the total and for Q1.

    None until the first activation or rollback under the protocol: the newest forecast prices, as before. From then
    on only the Active ensemble prices, whatever another version issued later; empty when none is Active.
    """
    by_base, base, _ = _q1_rule(data_dir, slate_date, as_of)
    return (base or "") if by_base else None


def any_q1_model(data_dir: Path, slate_date: date, *, as_of: datetime) -> bool:
    """Whether any B0 of any base is registered for the slate date (to explain a missing Q1 model)."""
    return _latest_q1(data_dir, Q1_VERSION, slate_date, as_of) is not None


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


def _before_activation(decisions: Iterable[Mapping], *, start: str) -> str | None:
    """What a rollback restores: the Champion before the activation still in force, None when there is none. So a
    second rollback never brings back a model that the first one removed. A history that did so stays readable."""
    champion, before = start, []
    for row in decisions:
        if row["action"] == "activate" or not before or row["model_version"] != before[-1]:
            before.append(champion)
        else:
            before.pop()
        champion = row["model_version"]
    return before[-1] if before else None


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
        previous = _before_activation(manifest.get("q1_decisions", []), start=Q1_B0)
        if previous is None:
            raise ValueError("No previous Q1 Champion is available for rollback")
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
    moment = datetime.now(UTC)
    today = moment.astimezone(LEAGUE_ZONE).date()
    try:
        by_base, base, unproven = _q1_rule(data_dir, today, moment)
        known = not (by_base and base is None)  # With no Active ensemble after a decision no B0 is in force.
    except (OSError, ValueError):
        by_base, base, unproven, known = False, None, frozenset(), False  # Unknown rule: no B0 is marked in force.
    try:
        waiting = ensemble_roles(data_dir, today, as_of=moment).candidate
    except (OSError, ValueError):
        waiting = None
    rows, bases = [], {}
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
        if not challenger:
            bases[version] = model.bases.get("ensemble", (None, ""))[0]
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
    # The Q1 Champion B0 follows load_q1_model: by the Active base from the first decision, before that the newest
    # B0 that was not fitted on a never-Active Candidate.
    b0 = [row for row in usable if known and row["kind"] == "B0" and (
        bases.get(row["model_version"]) == base if by_base else bases.get(row["model_version"]) not in unproven)]
    ridge = [row for row in usable if row["kind"] != "B0"]

    def newest(items: list[dict]) -> dict | None:
        return max(items, key=lambda row: (row["trained_at_utc"], row["model_version"]), default=None)

    latest_b0, latest_ridge = newest(b0), newest(ridge)
    prepared = newest([row for row in usable if row["kind"] == "B0" and waiting is not None
                       and bases.get(row["model_version"]) == waiting])
    if prepared is not None and prepared is not latest_b0:
        prepared["status"] = "B0 for the Candidate"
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
        moment = datetime.now(UTC)
        statuses = ensemble_roles(data_dir, moment.astimezone(LEAGUE_ZONE).date(), as_of=moment).statuses
    except (OSError, ValueError):
        ensembles, retired, statuses = {}, {}, {}
    for version, entry in sorted(ensembles.items()):
        rollback = retired.get(version)
        # is_active marks the Champion only; the ensemble roles are in the status.
        row = {"model_version": version, "is_active": 0, "status": statuses.get(version, "Earlier"),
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


def ensemble_names(registry: Iterable[Mapping]) -> dict[str, str]:
    """The Active ensemble and the Candidate with its status in the registry rows, for Data status."""
    versions = {row["status"]: row["model_version"] for row in registry if ENSEMBLE_VERSION.fullmatch(row["model_version"])}
    candidate = next((f"{versions[status]} ({status})" for status in ("Candidate", "Eligible", FIRST_ENSEMBLE, "Failed",
                                                                                    NO_LONGER_VALID)
                      if status in versions), "None")
    return {"active_ensemble": versions.get("Active ensemble", ""), "gate_candidate": candidate}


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
    """Restore the champion before the activation in force; a second rollback goes one further back or is refused."""
    if approved is not True:
        raise ValueError("Rolling back a model requires explicit user approval")
    folder = data_dir / REGISTRY_DIR
    with _locked(folder / "registry.lock"):
        manifest = _read_manifest(folder)
        active, rejected = _registry_state(manifest)
        previous = _before_activation(
            (row for row in manifest["decisions"] if row["action"] in {"activate", "rollback"}), start=BENCHMARK)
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
