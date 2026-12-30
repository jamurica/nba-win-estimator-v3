"""What moved a stored forecast away from an average game, in points of the margin and of the total.

One fixed method for every model: the Shapley value of each group of inputs against one fixed reference, worked out over
all 2^7 combinations of the groups. For a linear model this is exactly its coefficient times the distance from the
reference; for M3 (pace times efficiency) and M4 (trees) it shares what the groups do together equally. Nothing is
sampled, so the same forecast always has the same parts, and they add up to it.

The reference is an average game of the same season: points, ratings and pace at the level of the league on that day, which
every ensemble forecast stores, and the other inputs at their middle value in the training games, the same for both teams.
What is left of the margin then is home court. The parts say what the model adds for its inputs, never why a team
is good, and nothing here changes a forecast.
"""

from __future__ import annotations

import json
import math
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from .current_model import FrozenV3Model
from .members import BASE_MEMBERS, STRENGTH_MEMBER
from .modeling import predictor_values
from .v40_model import (
    EFFICIENCY_TERMS,
    SCORING_TERMS,
    BaseModel,
    V40Ensemble,
    _pace_inputs,
    _perspectives,
)

METHOD = "Shapley values of input groups"
HOME = "home court"
STRENGTH, FORM, PACE, OFFENCE, DEFENCE, REST, OTHER = (
    "strength", "recent form", "pace", "offence", "defence", "rest", "everything together")
GROUPS = (STRENGTH, FORM, PACE, OFFENCE, DEFENCE, REST, OTHER)
# Groups of the total whose size depends on which average game is taken (docs/METHODOLOGY.md, "Why this forecast").
MERGED_IN_TOTAL = (FORM,)
TOLERANCE = 1e-6  # Between the parts and the stored forecast, in points.
SIDES = ("home_", "away_")
_RATES = ("efg_rate", "turnover_rate", "offensive_rebound_rate", "free_throw_rate")
_PLAIN = {"elo": STRENGTH, "sos_elo": STRENGTH, "days_since_last_game": REST, "back_to_back": REST,
          **{f"{name}_{span}": STRENGTH for name in ("win_pct", "point_margin", "net_rating") for span in ("season", "venue")},
          **{f"{name}_{span}": OFFENCE for name in ("points_for", "off_rating", *_RATES) for span in ("season", "venue")},
          **{f"{name}_{span}": DEFENCE for name in ("points_against", "def_rating") for span in ("season", "venue")}}


class PartsError(ValueError):
    """The stored forecast cannot be explained; the text says why."""


def group_of(name: str) -> str:
    """The group of a pregame input. Every recent average is recent form, except the pace."""
    if name == "elo_diff":
        return STRENGTH
    term = next((name[len(side):] for side in SIDES if name.startswith(side)), "")
    if term.startswith("pace_48"):
        return PACE
    if term.startswith(("rolling_", "ewma_")) or term.endswith(("_last_5", "_recent")):
        return FORM
    return _PLAIN.get(term, OTHER)  # League levels, the number of games and the flags of missing data.


def reference(names: Sequence[str], middle: Sequence[float]) -> dict[str, float]:
    """An average game from the middle values of the training games: both teams alike, so no difference between them."""
    found = dict(zip(names, map(float, middle), strict=True))
    for name in names:
        if name.startswith("home_") and (other := f"away_{name[5:]}") in found:
            found[name] = found[other] = (found[name] + found[other]) / 2
    return found | {"elo_diff": 0.0}


LEVELS = {"points_for": "league_points", "points_against": "league_points", "off_rating": "league_off_rating",
          "def_rating": "league_off_rating", "pace_48": "league_pace_48"}


def on_the_day(average: Mapping[str, float], features: Mapping[str, float | None]) -> dict[str, float]:
    """The average game at the level of the league that the forecast itself knew. Its number of games is that level's own."""
    found = dict(average)
    for name in average:
        term = next((name[len(side):] for side in SIDES if name.startswith(side)), "")
        level = next((level for part, level in LEVELS.items() if part in term), name if name.startswith("league_") else None)
        if level and features.get(level) is not None:
            found[name] = float(features[level])
        elif "point_margin" in term or "net_rating" in term:
            found[name] = 0.0
    return found


def _weights(count: int) -> np.ndarray:
    """``weights[g, c]`` of the value of coalition c in the Shapley value of group g; coalitions are bit masks."""
    out = np.zeros((count, 2 ** count))
    for mask in range(2 ** count):
        size = mask.bit_count()
        for group in range(count):
            if mask >> group & 1:
                out[group, mask] = math.factorial(size - 1) * math.factorial(count - size) / math.factorial(count)
            else:
                out[group, mask] = -math.factorial(size) * math.factorial(count - size - 1) / math.factorial(count)
    return out


WEIGHTS = _weights(len(GROUPS))
MASKS = np.asarray([[mask >> place & 1 for place in range(len(GROUPS))] for mask in range(2 ** len(GROUPS))], dtype=bool)


@dataclass(frozen=True, slots=True)
class Parts:
    """``start`` is the average game; ``margin`` and ``total`` hold the parts by group and add up with it."""

    start: tuple[float, float]
    margin: Mapping[str, float]
    total: Mapping[str, float]
    notes: tuple[str, ...] = field(default=())

    @property
    def sums(self) -> tuple[float, float]:
        return self.start[0] + sum(self.margin.values()), self.start[1] + sum(self.total.values())


def _shapley(values: np.ndarray, start: tuple[float, float] | None = None, notes: Sequence[str] = ()) -> Parts:
    """``values`` (coalitions, 2): the margin and the total of every combination of groups."""
    found = WEIGHTS @ values
    return Parts(tuple(map(float, values[0])) if start is None else start, dict(zip(GROUPS, map(float, found[:, 0]), strict=True)),
                 dict(zip(GROUPS, map(float, found[:, 1]), strict=True)), tuple(notes))


def _coalitions(features: Mapping[str, float | None], average: Mapping[str, float], game: object) -> list[SimpleNamespace]:
    """One row per combination: the real inputs of the groups in it, the average ones of the others."""
    place = {name: GROUPS.index(group_of(name)) for name in features}
    rows = []
    for mask in MASKS:
        rows.append(SimpleNamespace(game=game, features={
            name: value if mask[place[name]] or name not in average else average[name] for name, value in features.items()}))
    return rows


def _game(row: Mapping) -> SimpleNamespace:
    return SimpleNamespace(home_team_id=row["home_team_id"], away_team_id=row["away_team_id"],
                           neutral_site=bool(row["pregame_features"].get("neutral_site")), stage="regular")


def champion_parts(row: Mapping, model: FrozenV3Model, league_points: float | None = None) -> Parts:
    """The Champion is linear in four inputs. ``league_points`` is the level of the league on that day; without it the
    average game has the middle scoring of the training games."""
    suite = model._suite
    names = set(suite.margin.names) | set(suite.total.names)
    middle = {name: float(value) for part in (suite.margin, suite.total)
              for name, value in zip(part.names, part.transform.medians, strict=True)}
    if not names <= {"elo_diff", "form_margin_diff", "rest_diff", "prior_scoring_total"}:
        raise PartsError("This Champion has inputs that this version does not know")
    if not (row.get("raw_predictors") or row.get("pregame_features")):
        raise PartsError("The inputs of this forecast were not stored")
    real = row.get("raw_predictors") or predictor_values(SimpleNamespace(features=row["pregame_features"]))
    average = {"elo_diff": 0.0, "form_margin_diff": 0.0, "rest_diff": 0.0,
               "prior_scoring_total": middle.get("prior_scoring_total", 0.0) if league_points is None else 2 * league_points}
    group = {"elo_diff": STRENGTH, "form_margin_diff": FORM, "rest_diff": REST, "prior_scoring_total": FORM}
    inputs = [{name: value if mask[GROUPS.index(group[name])] else average[name] for name, value in real.items()} for mask in MASKS]
    return _shapley(np.column_stack([suite.margin.predict(inputs), suite.total.predict(inputs)]))


def _member_values(name: str, model: BaseModel, rows: Sequence[SimpleNamespace]) -> np.ndarray:
    """(coalitions, 2) margin and total of one member. The team effects of M2 belong to offence and defence; an average
    team has one thirtieth of every effect."""
    if name != "M2":
        points = _m3(model, rows) if name == "M3" else model.predict(rows)
    else:
        values = _perspectives(rows, SCORING_TERMS, effects=True)
        for number, item in enumerate(values):
            for prefix, group in (("offense_", OFFENCE), ("defense_", DEFENCE)):
                if not MASKS[number // 2, GROUPS.index(group)]:
                    own = [key for key in item if key.startswith(prefix)]
                    item.update(dict.fromkeys(own, 1 / len(own)))
        points = np.maximum(model.terms[0].predict(values).reshape(-1, 2), 0)
    return np.column_stack([points[:, 0] - points[:, 1], points.sum(axis=1)])


def _m3(model: BaseModel, rows: Sequence[SimpleNamespace]) -> np.ndarray:
    """M3 without its check of the inputs, which an average game does not need."""
    possessions = model.terms[0].predict(_pace_inputs(rows))
    efficiency = model.terms[1].predict(_perspectives(rows, EFFICIENCY_TERMS)).reshape(-1, 2)
    return np.maximum(possessions[:, None], 0) * np.maximum(efficiency, 0)


def ensemble_parts(row: Mapping, model: V40Ensemble, strength: Mapping | None = None, points: Mapping | None = None,
                   average: Mapping[str, float] | None = None) -> Parts:
    """The parts of an ensemble forecast: the weighted parts of its members.

    ``points`` are the stored home and away points of M5b, when it is a member, and ``strength`` its parts as the Daily
    Update saved them. Without those its distance from an average game stays in one piece.
    """
    if not row.get("pregame_features"):
        raise PartsError("The inputs of this forecast were not stored")
    features = dict(row["pregame_features"])
    names = model.models["M4"].terms[0].names
    average = average or on_the_day(reference(names, model.models["M4"].terms[0].medians), features)
    rows = _coalitions(features, average, _game(row))
    margin, total = (dict(zip(model.fusion.names, weights, strict=True)) for weights in (model.fusion.margin, model.fusion.total))
    values = np.zeros((len(MASKS), 2))
    for name in BASE_MEMBERS:
        if margin[name] or total[name]:
            values += _member_values(name, model.models[name], rows) * (margin[name], total[name])
    parts = _shapley(values)
    if STRENGTH_MEMBER not in margin or not (margin[STRENGTH_MEMBER] or total[STRENGTH_MEMBER]):
        return parts
    if points is None:
        raise PartsError("The stored forecast of M5b is missing")
    return _with_strength(parts, (margin[STRENGTH_MEMBER], total[STRENGTH_MEMBER]), strength, points)


def _with_strength(parts: Parts, weights: tuple[float, float], split: Mapping | None, points: Mapping) -> Parts:
    stored = points["projected_home_points"] - points["projected_away_points"], points["projected_home_points"] + points["projected_away_points"]
    notes = parts.notes
    if split is None or any(abs(sum(split[side].values()) - value) > TOLERANCE
                            for side, value in zip(("margin", "total"), stored, strict=True)):
        # The model's own average game is not known here, so that of the other members stands in for it.
        rest = 1 - weights[0], 1 - weights[1]
        average = tuple(value / share if share > 1e-9 else 0.0 for value, share in zip(parts.start, rest, strict=True))
        split = {side: {"start": start, OTHER: value - start} for side, start, value in zip(("margin", "total"), average, stored, strict=True)}
        notes = (*notes, "The dynamic strength (M5b) is in “everything together” here, because its parts were not saved for this forecast.")
    found = {}
    for side, weight, own in zip(("margin", "total"), weights, (parts.margin, parts.total), strict=True):
        found[side] = {group: own[group] + weight * split[side].get(group, 0.0) for group in GROUPS}
    start = tuple(value + weight * split[side]["start"] for value, weight, side in zip(parts.start, weights, ("margin", "total"), strict=True))
    return Parts(start, found["margin"], found["total"], notes)


# --- From the journal -------------------------------------------------------------------------------------------------


def journal_rows(journal: Path, fixture_id: str) -> list[dict]:
    """The stored forecasts of one game, oldest first. Only reads."""
    if not journal.is_file():
        return []
    with closing(sqlite3.connect(f"{journal.resolve().as_uri()}?mode=ro", uri=True, timeout=10)) as connection:
        rows = connection.execute("SELECT payload FROM forecasts WHERE fixture_id = ? ORDER BY generated_at", (fixture_id,))
        return [json.loads(row[0]) for row in rows]


def stored(rows: Sequence[Mapping], version: str, margin: float, total: float) -> dict:
    """The newest stored forecast of a version that has the shown margin and total."""
    for row in reversed(rows):
        if row.get("model_version") == version and abs(row["projected_margin"] - margin) < 0.006 \
                and abs(row["projected_total"] - total) < 0.006:
            return dict(row)
    raise PartsError("The journal has no forecast with these numbers")


def checked(parts: Parts, row: Mapping) -> Parts:
    """The parts, only when they add up exactly to the stored forecast."""
    if any(abs(found - row[name]) > TOLERANCE for found, name in zip(parts.sums, ("projected_margin", "projected_total"), strict=True)):
        raise PartsError("The parts do not add up to the stored forecast, so they are not shown")
    return parts


def explain_champion(rows: Sequence[Mapping], version: str, margin: float, total: float, load: Callable[[str], FrozenV3Model]) -> Parts:
    row = stored(rows, version, margin, total)
    model = load(version)
    if model.parameters_sha256 != row["model_parameters_sha256"]:
        raise PartsError("The stored forecast comes from other parameters of this model")
    levels = [one["pregame_features"].get("league_points") for one in rows if one.get("variant") == "ensemble" and one.get("pregame_features")]
    return checked(champion_parts(row, model, levels[-1] if levels else None), row)


def explain_ensemble(rows: Sequence[Mapping], version: str, margin: float, total: float, load: Callable[[str], V40Ensemble],
                     split: Callable[[str], Mapping | None] = lambda forecast_id: None) -> Parts:
    row = stored(rows, version, margin, total)
    points = next((one for one in rows if one.get("variant") == STRENGTH_MEMBER and one["generated_at_utc"] == row["generated_at_utc"]
                   and one["model_version"].startswith(version)), None)
    return checked(ensemble_parts(row, load(version), split(points["forecast_id"]) if points else None, points), row)


def shown_total(parts: Parts) -> dict[str, float]:
    """The parts of the total as they are shown: a group that did not give stable answers joins "everything together"."""
    return {group: value + (sum(parts.total[name] for name in MERGED_IN_TOTAL) if group == OTHER else 0.0)
            for group, value in parts.total.items() if group not in MERGED_IN_TOTAL}


def rounded(start: float, parts: Mapping[str, float], digits: int = 1) -> tuple[float, dict[str, float]]:
    """The same parts with one decimal, still adding up to the rounded sum: the largest remainders are rounded up."""
    names = ["", *parts]
    values = np.asarray([start, *parts.values()]) * 10 ** digits
    floor = np.floor(values + 1e-9)
    left = round(round(float(values.sum()) + 1e-9) - floor.sum())
    for place in np.argsort(-(values - floor), kind="stable")[:left]:
        floor[place] += 1
    found = dict(zip(names, (floor / 10 ** digits).tolist(), strict=True))
    return found.pop(""), found

