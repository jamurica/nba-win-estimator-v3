"""Offline market benchmark: our models against market lines of unknown timing (Kaggle dataset A).

``ingest`` copies the dataset into ``data/market_history/raw/`` under its SHA-256, writes the provenance manifest,
validates the documented facts and joins the rows to the canonical fixtures. ``benchmark`` replays the frozen
models without refitting and writes the pre-registered tables (docs/MARKET_BENCHMARK_PROTOCOL.md). Both read local
data only and write only under ``data/market_history/``. No forecast, journal entry, registry entry or workbook is
changed.
"""

import argparse
import json
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path

from .forecast_ledger import write_csv
from .market_history_data import (
    DATASET,
    JOINED_COLUMNS,
    Q1_MISMATCH_COLUMNS,
    join,
    q1_check,
    read_dataset,
    sha256,
    validate,
)
from .v31_experiment import _new_directory, _write_json

ROOT = "market_history"
MANIFEST = "manifests/dataset_a.json"
DOWNLOAD_DATE = "2026-12-15"


def _stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def _json_default(value):
    if hasattr(value, "isoformat"):
        return value.isoformat()
    raise TypeError(f"Not serializable: {type(value)}")


def write_json(path: Path, value: dict) -> None:
    _write_json(path, json.loads(json.dumps(value, default=_json_default)))


def store_snapshot(source: Path, data_dir: Path, download_date: str) -> tuple[Path, dict]:
    """Copy the file under its SHA-256 and record its provenance once; existing files are verified, never replaced."""
    root = data_dir / ROOT
    digest = sha256(source)
    raw = root / "raw" / f"{digest}-{DATASET['file_name']}"
    raw.parent.mkdir(parents=True, exist_ok=True)
    if raw.exists():
        if sha256(raw) != digest:
            raise ValueError(f"{raw} exists with a different checksum")
    else:
        with source.open("rb") as reader, raw.open("xb") as writer:
            shutil.copyfileobj(reader, writer)
        if sha256(raw) != digest:
            raise ValueError("The copied snapshot differs from the source")
    stat = source.stat()
    manifest = {
        **DATASET, "sha256": digest, "bytes": stat.st_size, "download_date": download_date,
        "download_note": "Date of the kagglehub cache of dataset version 4, whose file is byte-identical.",
        "source_path": str(source), "source_modified_utc": datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(),
        "snapshot": raw.relative_to(root).as_posix(), "extracted_at_utc": datetime.now(UTC).isoformat(),
        "unused_columns": ["h2_spread", "h2_total"],
    }
    path = root / MANIFEST
    if path.exists():
        stored = json.loads(path.read_text(encoding="utf-8"))
        if stored["sha256"] != digest:
            raise ValueError(f"{path} describes another file; write a new manifest instead")
        return raw, stored
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(manifest, indent=2) + "\n")
    return raw, manifest


def load_snapshot(data_dir: Path) -> tuple[Path, dict]:
    root = data_dir / ROOT
    manifest = json.loads((root / MANIFEST).read_text(encoding="utf-8"))
    raw = root / manifest["snapshot"]
    if sha256(raw) != manifest["sha256"]:
        raise ValueError("The stored dataset snapshot fails its SHA-256 check")
    return raw, manifest


def canonical_inputs(data_dir: Path):
    """Canonical history, current box scores and verified ESPN Q1 labels, read-only."""
    from .daily_forecast import history_for_learning
    from .q1_data import q1_labels
    from .v40_data import load_advanced

    history, _, provenance = history_for_learning(data_dir)
    history = sorted(history, key=lambda game: (game.game_date, game.game_id))
    advanced = load_advanced(data_dir, history)
    labels, label_report = q1_labels(data_dir, history, advanced)
    return history, provenance, advanced, labels, label_report


def ingest(args: argparse.Namespace) -> int:
    raw, manifest = store_snapshot(args.source, args.data_dir, args.download_date)
    games = read_dataset(raw)
    facts = validate(games)
    history, provenance, _, labels, _ = canonical_inputs(args.data_dir)
    joined, audit = join(games, history)
    q1_summary, mismatches = q1_check(joined, labels)
    destination = args.data_dir / ROOT / "exports" / f"ingest-{_stamp()}"
    with _new_directory(destination) as pending:
        write_csv(pending / "joined_games.csv", JOINED_COLUMNS, joined)
        write_csv(pending / "q1_mismatches.csv", Q1_MISMATCH_COLUMNS, mismatches)
        write_json(pending / "ingest_audit.json", {
            "manifest": manifest, "facts": facts, "join": audit, "q1_check": q1_summary,
            "canonical": {"games": len(history), "archive_sha256": provenance.get("archive_sha256")},
        })
    print(f"Snapshot {manifest['sha256']} rows {facts['checks']['rows']} (expected {facts['checks']['rows_expected']})")
    print("Issues:", facts["issue_counts"])
    for season, item in audit["per_season"].items():
        print(f"{season}: joined {item['joined']}, regular unmatched {item['canonical_regular_unmatched']} "
              f"({item['unmatched_share']:.2%}), neutral {item['neutral_joined']}, "
              f"score conflicts {item['score_disagreements']}, stage conflicts {item['stage_disagreements']}")
    print(f"Dataset rows unmatched {len(audit['dataset_rows_unmatched'])}, swapped only "
          f"{len(audit['dataset_rows_swapped_only'])}; Q1 match rate {q1_summary['match_rate']}")
    print(f"Written to {destination}")
    stop = False
    if audit["stop"]:
        print("STOP: a season has more than 0.5% of its canonical regular-season games unmatched.")
        stop = True
    if facts["checks"]["id_disagreement_stop"]:
        print("STOP: a joined season has more than 0.5% of its rows disagreeing with id_spread or id_total.")
        stop = True
    return 2 if stop else 0


def benchmark(args: argparse.Namespace) -> int:
    from .market_history_run import run

    return run(args.data_dir, ROOT)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    commands = parser.add_subparsers(dest="command", required=True)
    step = commands.add_parser("ingest", help="Store, validate and join Kaggle dataset A")
    step.add_argument("--source", type=Path, required=True)
    step.add_argument("--download-date", default=DOWNLOAD_DATE)
    step.set_defaults(handler=ingest)
    commands.add_parser("benchmark", help="Write the pre-registered benchmark tables").set_defaults(handler=benchmark)
    args = parser.parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    sys.exit(main())
