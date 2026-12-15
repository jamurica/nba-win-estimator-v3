"""Read-only check of the BALLDONTLIE quarter fields, cross-checked against the verified ESPN Q1 scores.

It reads one cached BALLDONTLIE Games snapshot (the latest by default) and the cached ESPN schedule snapshots, writes
nothing, and prints a Markdown block for docs/DATA_SOURCES.md. Run it after a Daily Update:

    python -m nba_win_estimator.q1_source_check --data-dir data [--snapshot <sha256 prefix>]
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from .current_data import FINAL, final_periods, normalize_observation, utc_datetime
from .data import DataValidationError
from .q1_data import q1_labels

CACHE = Path("cache") / "balldontlie-nba-v1"
SIDES = ("home", "visitor")
QUARTER_FIELDS = tuple(f"{side}_q{number}" for side in SIDES for number in range(1, 5))
OVERTIME_FIELDS = tuple(f"{side}_ot{number}" for side in SIDES for number in range(1, 4))
LISTED_IDS = 10


def snapshot_manifests(data_dir: Path) -> list[dict]:
    """The distinct cached BALLDONTLIE Games snapshots, oldest extraction first."""
    folder = data_dir / CACHE / "manifests"
    manifests: dict[str, dict] = {}
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            manifest = json.loads(path.read_bytes())
            completed = utc_datetime(manifest["extraction_completed_at_utc"])
            checksum = manifest["sha256"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if isinstance(checksum, str) and len(checksum) == 64:
            known = manifests.get(checksum)
            if known is None or completed > known["_completed"]:
                manifests[checksum] = manifest | {"_completed": completed}
    return sorted(manifests.values(), key=lambda item: (item["_completed"], item["sha256"]))


def select_manifest(manifests: list[dict], prefix: str | None) -> dict:
    if not manifests:
        raise ValueError("No cached BALLDONTLIE Games snapshot. Run Daily Update first.")
    if not prefix:
        return manifests[-1]
    matches = [item for item in manifests if item["sha256"].startswith(prefix.lower())]
    if len(matches) != 1:
        raise ValueError(f"The snapshot prefix {prefix} matches {len(matches)} cached snapshots")
    return matches[0]


def _final(game: dict) -> bool:
    return game.get("status_state") == FINAL


def check(data_dir: Path, prefix: str | None = None) -> dict:
    """Field presence, period sums and the ESPN cross-check for one snapshot. Reads files only."""
    manifest = select_manifest(snapshot_manifests(data_dir), prefix)
    path = data_dir / CACHE / "snapshots" / f"{manifest['sha256']}.json"
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != manifest["sha256"]:
        raise ValueError(f"The cached snapshot {path.name} does not match its SHA-256")
    games = json.loads(content)["data"]
    fields = [field for field in (*QUARTER_FIELDS, *OVERTIME_FIELDS) if any(field in game for game in games)]
    finals = [game for game in games if _final(game)]
    unreconciled = []
    for game in finals:
        sides = [final_periods(game, side, game.get(f"{side}_team_score")) for side in SIDES]
        if None in sides or len(sides[0]) != len(sides[1]):
            unreconciled.append(game.get("id"))
    others = [game for game in games if not _final(game)]
    observed = manifest["_completed"]
    canonical, not_normalised = {}, []
    for game in finals:
        try:
            day = date.fromisoformat(game["date"])
            observation = normalize_observation(game, season=game["season"] + 1, start=day, end=day,
                                                observed_at=observed, snapshot_sha256=manifest["sha256"])
        except (DataValidationError, KeyError, TypeError, ValueError):
            not_normalised.append(game.get("id"))
            continue
        if observation.q1_score is not None:
            canonical[observation.fixture.game_id] = (observation.completed_game(), observation.q1_score)
    # Join by date and teams only: the cross-check must not depend on the player-box identity data.
    labels, report = q1_labels(data_dir, [game for game, _ in canonical.values()], SimpleNamespace(games={}))
    matches, mismatches = [], []
    for game_id, (_, score) in sorted(canonical.items()):
        label = labels.get(game_id)
        if label is None:
            continue
        espn = (label.home_q1, label.away_q1)
        (matches if espn == score else mismatches).append({"fixture_id": game_id, "balldontlie": score, "espn": espn})
    return {
        "sha256": manifest["sha256"], "extracted_at_utc": observed.isoformat(timespec="seconds"),
        "request": manifest.get("request_parameters") or {}, "games": len(games), "fields": fields,
        "missing_fields": [field for field in (*QUARTER_FIELDS, *OVERTIME_FIELDS) if field not in fields],
        "finals": len(finals), "finals_reconciled": len(finals) - len(unreconciled), "unreconciled": unreconciled,
        "non_finals": len(others),
        "non_finals_null_home_q1": sum(game.get("home_q1") is None for game in others),
        "not_normalised": not_normalised, "espn_seasons": sorted(report),
        "overlap": len(matches) + len(mismatches), "matches": matches, "mismatches": mismatches,
        "without_espn": sorted(set(canonical) - set(labels)),
    }


def _ids(values: list) -> str:
    shown = ", ".join(str(value) for value in values[:LISTED_IDS])
    more = len(values) - LISTED_IDS
    return (shown + (f" and {more} more" if more > 0 else "")) or "none"


def markdown(result: dict) -> str:
    request = result["request"]
    window = f"{request.get('start_date', '?')} to {request.get('end_date', '?')}" if request else "unknown"
    lines = [
        "#### BALLDONTLIE quarter-field check",
        "",
        f"- Snapshot: SHA-256 `{result['sha256']}`, extracted {result['extracted_at_utc']}, game dates {window}, "
        f"{result['games']} games.",
        f"- Quarter and overtime fields present: {', '.join(f'`{field}`' for field in result['fields']) or 'none'}.",
        f"- Fields missing: {', '.join(f'`{field}`' for field in result['missing_fields']) or 'none'}.",
        f"- Final games: {result['finals']}. Periods sum to both final scores in {result['finals_reconciled']}; "
        f"not reconciled: {_ids(result['unreconciled'])}.",
        f"- Games not yet final: {result['non_finals']}, of which {result['non_finals_null_home_q1']} have a null "
        "`home_q1`.",
        f"- Finals not normalised to a canonical fixture: {_ids(result['not_normalised'])}.",
        f"- BALLDONTLIE against verified ESPN Q1 on overlapping finals: {result['overlap']} overlapping, "
        f"{len(result['matches'])} match, {len(result['mismatches'])} differ.",
    ]
    for item in result["mismatches"]:
        lines.append(f"  - {item['fixture_id']}: BALLDONTLIE {item['balldontlie'][0]}-{item['balldontlie'][1]}, "
                     f"ESPN {item['espn'][0]}-{item['espn'][1]} (home-away).")
    lines.append(f"- Reconciled finals without a verified ESPN Q1 label yet: {_ids(result['without_espn'])}.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--snapshot", help="SHA-256 prefix of a cached snapshot; the latest by default")
    args = parser.parse_args(argv)
    try:
        print(markdown(check(args.data_dir, args.snapshot)))
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"Q1 source check error. {error}\n")


if __name__ == "__main__":
    main()
