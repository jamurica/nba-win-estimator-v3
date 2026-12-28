"""Measure how the median forecast error moves between seasons, for the prior of the bias in line pricing.

Each season from 2020-21 is predicted by refits on strictly earlier NBA dates, with frozen settings. The table stores
the median signed error (actual minus forecast) of each season, its standard error and the number of games, per model
family and target. It reads local data only and never trains or registers a model. ``--output`` writes the table;
without it the result is compared with the committed one.

The ensemble refits use M2 and M3 with the settings and the total weights of the fixed-protocol ensemble, which gives
M1 and M4 no weight in the total. The same weights serve both teams' points. The frozen v3 model is out of sample from
2022-23, so its family has fewer seasons. Absence buckets come from target-game minutes, as in the Q1 fits. The
absence offsets come from the registered Q1 model for every season, so for the b0_offsets families they are not older
than the games they are used on.
"""

import argparse
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from .bias_pricing import ENSEMBLE, Prior, median_se, q1_family, read_table

FIRST_SEASON = 2021
ENSEMBLE_SETTINGS = {"M2": 160, "M3": 100}


def _summary(season: int, errors: np.ndarray, last: str) -> dict:
    return {"season_end_year": season, "games": len(errors), "through": last,
            "median": round(float(np.median(errors)), 4), "sd": round(float(errors.std(ddof=1)), 4),
            "se": round(median_se(errors), 4)}


def season_table(data_dir: Path) -> dict:
    """Season medians of every priced family from season-ahead refits."""
    from .model_registry import load_ensemble_version, load_q1_model
    from .q1_challenger import VARIANT, _phase_a
    from .q1_experiment import (
        ENSEMBLE_VERSION,
        FIRST_V3_OUT_OF_SAMPLE_YEAR,
        prepare,
        v3_points,
    )
    from .q1_model import Q1Ridge, q1_targets, scaled_league
    from .q1_operational import _buckets
    from .v40_model import MODEL_NAMES, BaseModel, advanced_ready, eligible

    inputs = prepare(data_dir, development_only=False)
    rows = sorted((row for row in inputs.rows if eligible(row)),
                  key=lambda row: (row.game.game_date, row.game.game_id))
    weights = dict(zip(MODEL_NAMES, load_ensemble_version(data_dir, ENSEMBLE_VERSION).fusion.total, strict=True))
    if abs(sum(weights[name] for name in ENSEMBLE_SETTINGS) - 1) > 1e-6:
        raise ValueError("The fixed-protocol total weights include a model outside the season refits")
    now = datetime.now(UTC)
    model = load_q1_model(data_dir, now.date(), as_of=now)
    if model is None:
        raise ValueError("A registered Q1 model is required for the absence offsets")
    alpha = float(_phase_a(data_dir)["alpha"])
    families: dict[str, dict[str, list[dict]]] = {}

    def add(family: str, season: int, columns: dict[str, np.ndarray], chosen: Sequence) -> None:
        last = chosen[-1].game.game_date.isoformat()
        for target, errors in columns.items():
            families.setdefault(family, {}).setdefault(target, []).append(_summary(season, errors, last))

    def q1_columns(errors: np.ndarray) -> dict[str, np.ndarray]:
        return {"total": errors.sum(axis=1), "home": errors[:, 0], "away": errors[:, 1]}

    def add_b0(source: str, season: int, chosen: Sequence, points: np.ndarray) -> None:
        errors = q1_targets(chosen, inputs.labels) - scaled_league(chosen, points)
        shifts = np.asarray([model.shifts(home, away) for home, away in _buckets(chosen)])
        add(q1_family(source, "b0"), season, q1_columns(errors), chosen)
        add(q1_family(source, "b0_offsets"), season, q1_columns(errors - shifts), chosen)

    for season in range(FIRST_SEASON, rows[-1].game.season_end_year + 1):
        test = [row for row in rows if row.game.season_end_year == season]
        train = [row for row in rows if row.game.game_date < test[0].game.game_date]
        ready = [row for row in test if advanced_ready(row)]
        points = sum(weights[name] * BaseModel.fit(name, train, inputs.advanced.games, tuning).predict(ready)
                     for name, tuning in ENSEMBLE_SETTINGS.items())
        actual = np.asarray([row.game.home_score + row.game.away_score for row in ready], dtype=float)
        add(ENSEMBLE, season, {"total": actual - points.sum(axis=1)}, ready)
        labelled = [index for index, row in enumerate(ready) if row.game.game_id in inputs.labels]
        add_b0("ensemble", season, [ready[index] for index in labelled], points[labelled])
        quarters = [row for row in test if row.game.game_id in inputs.labels]
        fit_rows = [row for row in train if row.game.game_id in inputs.labels]
        ridge = Q1Ridge.fit(fit_rows, inputs.labels, VARIANT, alpha)
        add(q1_family("standalone", "ridge"), season,
            q1_columns(q1_targets(quarters, inputs.labels) - ridge.predict(quarters)), quarters)
        if season >= FIRST_V3_OUT_OF_SAMPLE_YEAR:
            add_b0("fallback_v3", season, quarters, v3_points(inputs.frozen, quarters))
    return {
        "definition": "median of actual minus forecast, season-ahead refits on strictly earlier NBA dates; "
                      "the absence offsets of the b0_offsets families are those of one Q1 model for every season",
        "se": "larger of 1.2533 x sd / sqrt(n) and a bootstrap of the median on independent games",
        "ensemble": {"version": ENSEMBLE_VERSION, "settings": ENSEMBLE_SETTINGS,
                     "total_weights": {name: round(float(weights[name]), 7) for name in ENSEMBLE_SETTINGS}},
        "q1_offsets": model.model_version, "q1_ridge": {"variant": VARIANT, "alpha": alpha},
        "through": rows[-1].game.game_date.isoformat(), "families": families,
    }


def _lines(table: dict) -> list[str]:
    output = []
    for family, targets in table["families"].items():
        for target, seasons in targets.items():
            prior = Prior.from_seasons([row["median"] for row in seasons], [row["se"] for row in seasons])
            medians = " ".join(f"{row['season_end_year']}:{row['median']:+.2f}" for row in seasons)
            output.append(f"{family:24s}{target:6s} mean {prior.mean:+.2f} tau {prior.tau:.2f} "
                          f"SE(mean) {prior.se_mean:.2f} | {medians}")
    return output


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, help="Write the table to this new file")
    args = parser.parse_args(argv)
    table = season_table(args.data_dir)
    print("\n".join(_lines(table)))
    if args.output:
        with args.output.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(table, indent=1, sort_keys=False) + "\n")
        print(f"Written to {args.output}")
        return
    same = table["families"] == read_table()["families"]
    print("The committed table is identical." if same else "The committed table differs from this recomputation.")


if __name__ == "__main__":
    main()
