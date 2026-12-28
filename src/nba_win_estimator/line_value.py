"""What one point of line is worth: the gain *d* in the chance to win, and its check against real results.

The My bets page turns closing line value into a chance with 0.5 + d x points. *d* is the share of games that end
within a few points of the line, per point. For the full-game total it is measured on market lines, as Stage 16 did.
No history of Q1 lines exists, so for Q1 it comes from the errors of the Q1 model, which spread wider than those of a
real line and so give a smaller, more cautious *d*.

``line_value.json`` holds the values with their provenance. They are fitted again once a year, by hand:

    python -m nba_win_estimator.line_value --data-dir <private copy with market_history> --output <new file>

The command only prints and writes the new file. Nothing in the app fits anything.
"""

import argparse
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from .handicap_study import density

SETTING_FILE = Path(__file__).with_name("line_value.json")
FULL, Q1_TOTAL, Q1_TEAM = "full", "q1_total", "q1_team"
GROUPS = (FULL, Q1_TOTAL, Q1_TEAM)
# Within this many points of the line the gain per point is measured, and no larger move is ever used.
REACH = {FULL: 5.0, Q1_TOTAL: 3.0, Q1_TEAM: 2.0}
STAGE_16 = 0.022  # Measured in Stage 16; a refit that differs by more than its rounding is reported, not used blindly.
AGREES = 0.0015
SEASONS = 4  # The last seasons with market lines.
TRIALS, SEED = 2000, 2027


@dataclass(frozen=True, slots=True)
class LineValue:
    """The gain in the chance to win per point of line, and the largest move it holds for."""

    d: float
    reach: float

    def gain(self, move: float) -> float:
        """The gain for a move in points. A larger move than the measured one counts only up to it."""
        return self.d * min(max(move, 0.0), self.reach)


def load(path: Path = SETTING_FILE) -> dict[str, LineValue]:
    """The committed values by group."""
    groups = json.loads(path.read_text(encoding="utf-8"))["groups"]
    values = {name: LineValue(float(groups[name]["d"]), float(groups[name]["reach"])) for name in GROUPS}
    if any(not 0 < value.d < 0.2 or not 0 < value.reach <= 10 for value in values.values()):
        raise ValueError(f"{path.name} holds a value that cannot be right")
    return values


# --- Fitting ---------------------------------------------------------------------------------------------------


def interval(values: np.ndarray, days: Sequence[date]) -> list[float]:
    """95% interval of a mean, whole NBA dates resampled together."""
    keys, place = np.unique([day.toordinal() for day in days], return_inverse=True)
    sums, sizes = np.bincount(place, weights=values), np.bincount(place)
    drawn = np.random.default_rng(SEED).integers(len(keys), size=(TRIALS, len(keys)))
    means = sums[drawn].sum(axis=1) / sizes[drawn].sum(axis=1)
    return np.quantile(means, [0.025, 0.975]).tolist()


def real_gains(distance: np.ndarray, reach: float) -> list[dict]:
    """How much more often a bet really won with a line 1, 2, 3... points better, over and under together.

    ``distance`` is points minus line. A push counts half, as a returned stake.
    """
    rows, step = [], 1.0
    while step <= reach + 1e-9:
        over = np.mean((distance > -step) + 0.5 * (distance == -step)) - np.mean((distance > 0) + 0.5 * (distance == 0))
        under = np.mean((distance < step) + 0.5 * (distance == step)) - np.mean((distance < 0) + 0.5 * (distance == 0))
        rows.append({"points": step, "gain": float((over + under) / 2)})
        step += 1.0
    return rows


def measured(distance: np.ndarray, reach: float, days: Sequence[date] | None = None) -> dict:
    """*d* around a line, with its interval, and the real gains at every whole point."""
    values = density(distance, reach)
    d = float(values.mean())
    if days is None:  # Sorted residuals have no dates; one game is one independent row.
        half = 1.96 * float(values.std()) / math.sqrt(len(values))
        ci = [d - half, d + half]
    else:
        ci = interval(values, days)
    return {"d": d, "interval_95": ci, "games": len(distance), "sd": float(distance.std()),
            "real_gains": real_gains(distance, reach)}


def _half(value: float) -> float:
    return math.floor(value * 2 + 0.5) / 2


def fit(data_dir: Path) -> dict:
    """All values and checks from the private data copy, read-only."""
    from .market_history import canonical_inputs, load_snapshot
    from .market_history_data import join, read_dataset
    from .model_registry import Q1_VERSION, REGISTRY_DIR, _q1_entries, _read_manifest

    raw, manifest = load_snapshot(data_dir)
    history, _, _, labels, _ = canonical_inputs(data_dir)
    joined, _ = join(read_dataset(raw), history)
    games = [row for row in joined if row["stage"] == "regular" and not row["neutral_site"] and row["score_agrees"]
             and row["market_total"] is not None]
    last = max(row["season_end_year"] for row in games)
    seasons = list(range(last - SEASONS + 1, last + 1))
    chosen = [row for row in games if row["season_end_year"] in seasons]
    days = [date.fromisoformat(row["game_date"]) for row in chosen]
    points = np.asarray([row["home_score"] + row["away_score"] for row in chosen], dtype=float)
    lines = np.asarray([row["market_total"] for row in chosen], dtype=float)
    full = measured(points - lines, REACH[FULL], days)

    # The Q1 model: the registered B0 model with the most out-of-sample games.
    folder = data_dir / REGISTRY_DIR
    found = []
    for version in _q1_entries(_read_manifest(folder)):
        if Q1_VERSION.fullmatch(version):
            artifact = json.loads((folder / "artifacts" / f"{version}.json").read_text(encoding="utf-8"))
            found += [(entry["games"], version, source, entry) for source, entry in artifact["residuals"].items()]
    count, version, source, entry = max(found, key=lambda row: (row[0], row[1]))
    print(f"Q1 errors: {version}, base {source}, {count} games")

    def centred(target: str) -> np.ndarray:
        values = np.asarray(entry["b0_offsets"][target], dtype=float)
        return values - np.median(values)

    q1 = {Q1_TOTAL: measured(centred("total"), REACH[Q1_TOTAL])}
    team = [measured(centred(side), REACH[Q1_TEAM]) for side in ("home", "away")]
    q1[Q1_TEAM] = {"d": sum(one["d"] for one in team) / 2, "games": count, "sd": sum(one["sd"] for one in team) / 2,
                   "interval_95": [sum(one["interval_95"][place] for one in team) / 2 for place in (0, 1)],
                   "real_gains": [{"points": a["points"], "gain": (a["gain"] + b["gain"]) / 2}
                                  for a, b in zip(team[0]["real_gains"], team[1]["real_gains"], strict=True)]}

    # No real Q1 lines exist, so the check uses Q1 lines made from the market's full-game total and handicap.
    before = [row for row in games if row["season_end_year"] < seasons[0] and row["fixture_id"] in labels]
    share = (sum(labels[row["fixture_id"]].home_q1 + labels[row["fixture_id"]].away_q1 for row in before)
             / sum(row["market_total"] for row in before))
    made: dict[str, list] = {"total": [], "home": [], "away": [], "days": []}
    for row, day in zip(chosen, days, strict=True):
        label, margin = labels.get(row["fixture_id"]), row["market_home_margin"]
        if label is None or margin is None:
            continue
        made["total"].append(label.home_q1 + label.away_q1 - _half(share * row["market_total"]))
        made["home"].append(label.home_q1 - _half(share * (row["market_total"] + margin) / 2))
        made["away"].append(label.away_q1 - _half(share * (row["market_total"] - margin) / 2))
        made["days"].append(day)
    checks = {Q1_TOTAL: measured(np.asarray(made["total"]), REACH[Q1_TOTAL], made["days"]),
              Q1_TEAM: measured(np.concatenate([made["home"], made["away"]]), REACH[Q1_TEAM], made["days"] * 2)}

    def rounded(value: object) -> object:
        if isinstance(value, dict):
            return {key: rounded(item) for key, item in value.items()}
        if isinstance(value, list):
            return [rounded(item) for item in value]
        return round(value, 5) if isinstance(value, float) else value

    def committed(d: float) -> float:
        return math.floor(d * 1000 + 1e-9) / 1000  # Down to three decimals: never more than was measured.

    names = f"{seasons[0] - 1}-{seasons[0] % 100:02d} to {seasons[-1] - 1}-{seasons[-1] % 100:02d}"
    return rounded({
        "method": "line-value-v1",
        "rule": "d = share of games that end within the reach of the line, divided by twice the reach; a game exactly at the "
                "reach counts half. Rounded down to three decimals.",
        "fitted_at": datetime.now(UTC).date().isoformat(),
        "agrees_with_stage_16": abs(full["d"] - STAGE_16) <= AGREES,
        "groups": {
            FULL: {"d": committed(full["d"]), "reach": REACH[FULL],
                   "source": f"{manifest.get('kaggle_slug') or 'Kaggle dataset A'}, market totals, regular season {names}",
                   "snapshot_sha256": manifest["sha256"], "measured": full},
            Q1_TOTAL: {"d": committed(q1[Q1_TOTAL]["d"]), "reach": REACH[Q1_TOTAL],
                       "source": f"errors of the registered Q1 B0 model with the most games, {entry['from']} to {entry['through']}",
                       "measured": q1[Q1_TOTAL]},
            Q1_TEAM: {"d": committed(q1[Q1_TEAM]["d"]), "reach": REACH[Q1_TEAM],
                      "source": "errors of the same Q1 model, home and away pooled", "measured": q1[Q1_TEAM]},
        },
        "check_q1": {"text": "Real first quarters around lines made from the market's full-game total and handicap times the share "
                             "of points in the first quarter of the seasons before", "share": share, "seasons": names, **checks},
    })


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.output.exists():
        raise ValueError(f"{args.output} already exists")
    result: Mapping = fit(args.data_dir.resolve())
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8", newline="\n")
    for name, group in result["groups"].items():
        print(f"{name}: d = {group['d']}, measured {group['measured']['d']} {group['measured']['interval_95']}")
    print(f"Agrees with Stage 16: {result['agrees_with_stage_16']}. Written to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
