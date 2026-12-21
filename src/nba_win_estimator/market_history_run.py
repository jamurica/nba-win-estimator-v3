"""Run the pre-registered market benchmark and write its tables (docs/MARKET_BENCHMARK_PROTOCOL.md).

Cohorts are regular-season games at a home venue, joined to a market line of unknown timing, whose dataset scores
agree with the canonical finals. The 2024-25 season is the ensemble's fit and calibration period: it appears only as
a labelled in-sample reference in the point and encompassing tables.
"""

import json
import math
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from .bias_pricing import Error, Posterior
from .forecast_ledger import write_csv
from .market_history_backtest import (
    ASSUMED_ODDS,
    EDGE_BUCKETS,
    ROBUST,
    SEGMENTS,
    SHIFT,
    RollingBias,
    bias_source,
    edge_bucket,
    in_segment,
    price_line,
    robust_empirical,
    robust_issued,
    robust_normal,
    tier_summary,
)
from .market_history_data import LINE_LABEL, join, q1_check, read_dataset
from .market_history_forecasts import (
    ENSEMBLE_VERSION,
    REFERENCE_SEASON,
    REPORT_SEASON,
    V3_SEASONS,
    margin_season_table,
    prior,
    prior_fields,
    replay,
    team_game_numbers,
    total_prior_rows,
)
from .market_history_metrics import (
    encompassing,
    holm,
    no_push_over_metrics,
    point_comparison,
    probability_difference,
    probability_summary,
    segment_test,
)
from .v40_model import MODEL_NAMES
from .v41_market import market_line

MODELS = (*MODEL_NAMES, "ensemble", "v3")
FIVE = ("v3", *MODEL_NAMES)
TARGETS = ("total", "margin")
ELO_SEASONS = (2019, 2020, 2021, 2022)
SEGMENT_ODDS = 1.91
LEAKAGE_MAE_POINTS = 0.5
LEAKAGE_BETA = 0.5


def _plain(value):
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(item) for item in value]
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and not np.isfinite(value):
        return None
    return value


def _csv(path: Path, rows: Sequence[Mapping]) -> None:
    columns = tuple(dict.fromkeys(key for row in rows for key in row))
    write_csv(path, columns or ("empty",), [{key: _cell(value) for key, value in row.items()} for row in rows])


def _cell(value):
    value = _plain(value)
    return json.dumps(value) if isinstance(value, list | dict) else value


# --- The game frame --------------------------------------------------------------------------------------------


def build_games(replayed, joined: Sequence[Mapping], numbers: Mapping) -> tuple[list[dict], dict]:
    """One record per eligible replayed game with its market lines, forecasts and segment inputs."""
    market = {row["fixture_id"]: row for row in joined}
    games, excluded = [], Counter()
    for position, row in enumerate(replayed.rows):
        game, line = row.game, market.get(row.game.game_id)
        season = game.season_end_year
        if season > REPORT_SEASON:
            continue
        if line is None:
            excluded[(season, "no market row")] += 1
            continue
        if not line["score_agrees"]:
            excluded[(season, "dataset score disagrees")] += 1
            continue
        has_lines = line["spread"] is not None and line["market_total"] is not None
        if not has_lines:
            excluded[(season, "line missing (point cohorts only; moneyline cohorts keep the game)")] += 1
        else:
            try:
                market_line(line["market_total"])
            except ValueError:
                excluded[(season, "total line outside the v4.1 range")] += 1
                continue
        points = {name: replayed.points[name][position] for name in MODELS}
        features = row.features
        rest = [features.get(f"{side}_days_since_last_game") for side in ("home", "away")]
        home_number, home_games = numbers[(game.game_id, game.home_team_id)]
        away_number, away_games = numbers[(game.game_id, game.away_team_id)]
        games.append({
            "position": position, "fixture_id": game.game_id, "date": game.game_date, "season": season,
            "home_team_id": game.home_team_id, "away_team_id": game.away_team_id,
            "actual_margin": float(game.home_score - game.away_score),
            "actual_total": float(game.home_score + game.away_score), "home_win": int(game.home_score > game.away_score),
            "has_lines": has_lines,
            "line_total": float(line["market_total"]) if has_lines else math.nan,
            "line_margin": float(line["market_home_margin"]) if has_lines else math.nan,
            "p_market": line["p_home_devig"],
            **{f"{name}_margin": float(value[0] - value[1]) for name, value in points.items()},
            **{f"{name}_total": float(value[0] + value[1]) for name, value in points.items()},
            **{f"p_{name}": float(replayed.probability[name][position]) for name in ("ensemble", "v3", "elo")},
            "back_to_back": int(any(features.get(f"{side}_back_to_back") == 1 for side in ("home", "away"))),
            "rest_difference": None if None in rest else abs(rest[0] - rest[1]),
            "first_20": int(min(home_number, away_number) <= 20),
            "last_20": int(home_number >= home_games - 19 or away_number >= away_games - 19),
        })
    return games, {f"{season}|{reason}": count for (season, reason), count in sorted(excluded.items())}


def _available(game: Mapping, name: str) -> bool:
    return bool(np.isfinite(game[f"{name}_total"]) and np.isfinite(game[f"{name}_margin"]))


def cohorts(games: Sequence[Mapping]) -> dict[str, list[dict]]:
    priced = [game for game in games if game["has_lines"]]
    report = [game for game in priced if game["season"] == REPORT_SEASON]
    reference = [game for game in priced if game["season"] == REFERENCE_SEASON]
    return {
        "C4": [game for game in report if all(_available(game, name) for name in MODELS)],
        "C4-ref": [game for game in reference if all(_available(game, name) for name in (*MODEL_NAMES, "ensemble"))],
        "C3": [game for game in priced if game["season"] in V3_SEASONS],
        "CML": [game for game in games if game["season"] == V3_SEASONS[0] and game["p_market"] is not None],
        "ELO-ML": [game for game in games if game["season"] in ELO_SEASONS and game["p_market"] is not None],
    }


def _arrays(games: Sequence[Mapping], *keys: str) -> list[np.ndarray]:
    return [np.asarray([game[key] for game in games], dtype=float) for key in keys]


# --- Q1 and Q2 -------------------------------------------------------------------------------------------------


def point_tables(groups: Mapping[str, list[dict]]) -> tuple[list[dict], list[dict]]:
    points, information = [], []
    plan = [("C4", "2025-26", "evidence", MODELS, (REPORT_SEASON,)),
            ("C4-ref", "2024-25", "in-sample reference, not evidence", (*MODEL_NAMES, "ensemble"), (REFERENCE_SEASON,))]
    plan += [("C3", f"{season - 1}-{str(season)[-2:]}", "evidence", ("v3",), (season,)) for season in V3_SEASONS]
    plan.append(("C3", "2022-23 to 2025-26 pooled", "evidence", ("v3",), V3_SEASONS))
    for cohort, period, role, models, seasons in plan:
        chosen = [game for game in groups[cohort] if game["season"] in seasons]
        dates = [game["date"] for game in chosen]
        for target in TARGETS:
            actual, line = _arrays(chosen, f"actual_{target}", f"line_{target}")
            for model in models:
                (forecast,) = _arrays(chosen, f"{model}_{target}")
                label = {"cohort": cohort, "period": period, "role": role, "model": model, "target": target}
                points.append({**label, **point_comparison(dates, actual, forecast, line)})
                information.append({**label, **encompassing(dates, actual, forecast, line)})
    return points, information


# --- Section 4 and A4: win probability against the de-vigged moneyline ----------------------------------------


def moneyline_tables(groups: Mapping[str, list[dict]]) -> tuple[list[dict], list[dict]]:
    summaries, differences = [], []
    plan = [("CML", "2022-23 games with moneylines", "evidence", V3_SEASONS[:1], ("v3", "elo"))]
    plan += [("ELO-ML", f"{season - 1}-{str(season)[-2:]}", "exploratory (A4)", (season,), ("elo",))
             for season in ELO_SEASONS]
    plan.append(("ELO-ML", "2018-19 to 2021-22 pooled", "exploratory (A4)", ELO_SEASONS, ("elo",)))
    for cohort, period, role, seasons, models in plan:
        chosen = [game for game in groups[cohort] if game["season"] in seasons]
        dates = [game["date"] for game in chosen]
        observed, market = _arrays(chosen, "home_win", "p_market")
        label = {"cohort": cohort, "period": period, "role": role}
        for name, values in (("market (de-vigged)", market), *((model, _arrays(chosen, f"p_{model}")[0])
                                                              for model in models)):
            summary = probability_summary(observed, values)
            summaries.append({**label, "probability": name, **{k: v for k, v in summary.items() if k != "reliability"},
                              "reliability": summary["reliability"]})
        for model in models:
            (values,) = _arrays(chosen, f"p_{model}")
            differences.append({**label, "comparison": f"{model} minus market",
                                **probability_difference(dates, observed, values, market)})
    return summaries, differences


# --- Q3 and Q6: the tier backtest ------------------------------------------------------------------------------


def _errors(replayed, start: date, model: str, target: str) -> list[Error]:
    errors = []
    for position, row in enumerate(replayed.rows):
        pair = replayed.points[model][position]
        if row.game.game_date < start or not np.all(np.isfinite(pair)):
            continue
        actual = (row.game.home_score - row.game.away_score if target == "margin"
                  else row.game.home_score + row.game.away_score)
        forecast = pair[0] - pair[1] if target == "margin" else pair[0] + pair[1]
        errors.append(Error(row.game.game_date.isoformat(), row.game.game_id, float(actual - forecast)))
    return errors


def backtest(chosen: Sequence[Mapping], replayed, posteriors: Mapping[str, Mapping[date, Posterior]]) -> list[dict]:
    calibration = replayed.ensemble.calibrations["ensemble"]
    residuals = {"total": calibration.residual_total, "margin": calibration.residual_margin}
    lines = []
    for target in TARGETS:
        for odds in ASSUMED_ODDS:
            for game in chosen:
                values = [game[f"{name}_{target}"] for name in FIVE]
                model_range = max(values) - min(values)
                posterior = posteriors[target][game["date"]]
                forecast, line = game[f"ensemble_{target}"], game[f"line_{target}"]
                priced = price_line(residuals[target], forecast, line, game[f"actual_{target}"], odds, posterior,
                                    model_range, SHIFT if target == "margin" else 0.0)
                base = {"target": target, "market": "total" if target == "total" else "spread (exploratory)",
                        "odds": odds, "fixture_id": game["fixture_id"], "date": game["date"],
                        "month": game["date"].strftime("%Y-%m"), "line": line, "forecast": forecast,
                        "actual": game[f"actual_{target}"], "edge": forecast - line,
                        "edge_bucket": edge_bucket(forecast - line), "model_range": model_range}
                robust = {"bias_source": bias_source(posterior), "b_hat": posterior.b_hat, "bias_sd": posterior.s,
                          "current_games": posterior.evidence.games if posterior.evidence else 0}
                blank = dict.fromkeys(robust)
                for method, values in priced.items():
                    lines.append({**base, "method": method, **(robust if method == ROBUST else blank), **values})
    return lines


def backtest_tables(lines: Sequence[Mapping]) -> dict[str, list[dict]]:
    groups: dict[tuple, list] = defaultdict(list)
    for line in lines:
        groups[(line["target"], line["odds"], line["method"])].append(line)
    tiers, edges, agreement, calibration = [], [], [], []
    for (target, odds, method), items in sorted(groups.items()):
        label = {"target": target, "odds": odds, "odds_note": "assumed price", "method": method}
        for segment in SEGMENTS:
            chosen = [line for line in items if in_segment(line["tier"], segment)]
            tiers.append({**label, "segment": segment, **tier_summary(chosen)})
            settled = [line for line in chosen if line["result"] != "PUSH"]
            over = np.asarray([line["actual"] > line["line"] for line in settled], dtype=float)
            metrics = no_push_over_metrics(np.asarray([line["p_over"] for line in settled]),
                                           np.asarray([line["p_under"] for line in settled]), over)
            calibration.append({**label, "segment": segment, **metrics})
            for agrees, name in ((True, "forecast and side agree"), (False, "side from the bias term only")):
                subset = [line for line in chosen if line["side_agrees_with_forecast"] == agrees]
                agreement.append({**label, "segment": segment, "split": name, **tier_summary(subset)})
        for bucket, _, _ in EDGE_BUCKETS:
            for segment in ("All lines", "A+B"):
                chosen = [line for line in items if line["edge_bucket"] == bucket and in_segment(line["tier"], segment)]
                edges.append({**label, "edge_bucket": bucket, "segment": segment, **tier_summary(chosen)})
    return {"tiers": tiers, "edges": edges, "agreement": agreement, "calibration": calibration}


def bias_usage(lines: Sequence[Mapping], extra: Sequence[Mapping]) -> list[dict]:
    """Per family using b_cur: priced lines or games with b_cur against the prior alone, by month."""
    counts: dict[tuple, Counter] = defaultdict(Counter)
    for line in lines:
        if line["method"] == ROBUST and line["odds"] == ASSUMED_ODDS[0]:
            family = "robust total" if line["target"] == "total" else "robust spread (exploratory)"
            counts[(family, line["month"])][line["bias_source"]] += 1
    for item in extra:
        counts[(item["family"], item["month"])][item["bias_source"]] += 1
    return [{"family": family, "month": month, "with_b_cur": value["b_cur"], "prior_alone": value["prior alone"]}
            for (family, month), value in sorted(counts.items())]


# --- Q7 --------------------------------------------------------------------------------------------------------


def q7(groups: Mapping[str, list[dict]], replayed, posteriors: Mapping[str, Mapping[date, Posterior]],
       v3_posteriors: Mapping[int, Mapping[date, Posterior] | None]) -> dict:
    calibration = replayed.ensemble.calibrations["ensemble"]
    rows, differences, usage = [], [], []
    chosen = groups["C4"]
    dates = [game["date"] for game in chosen]
    observed, margins, issued = _arrays(chosen, "home_win", "ensemble_margin", "p_ensemble")
    robust_sigmoid = np.empty(len(chosen))
    robust_count = np.empty(len(chosen))
    for day in sorted(set(dates)):
        index = np.flatnonzero([item == day for item in dates])
        posterior = posteriors["margin"][day]
        robust_sigmoid[index] = robust_issued(calibration, margins[index], posterior)
        robust_count[index] = robust_empirical(calibration.residual_margin, margins[index], posterior)
        usage += [{"family": "Q7 ensemble margin", "month": day.strftime("%Y-%m"),
                   "bias_source": bias_source(posterior)}] * len(index)
    empirical = calibration.probabilities(margins, method="empirical")
    variants = {"(a) issued sigmoid": issued, "(a') robust sigmoid [primary]": robust_sigmoid,
                "(b) empirical, residuals as they are": empirical, "(c) empirical robust": robust_count}
    label = {"model": "ensemble", "cohort": "C4", "period": "2025-26"}
    for name, values in variants.items():
        rows.append({**label, "method": name, **probability_summary(observed, values)})
    for first, second, role in (("(a') robust sigmoid [primary]", "(a) issued sigmoid", "primary"),
                                ("(c) empirical robust", "(b) empirical, residuals as they are", "secondary"),
                                ("(b) empirical, residuals as they are", "(a) issued sigmoid", "secondary"),
                                ("(c) empirical robust", "(a) issued sigmoid", "secondary")):
        differences.append({**label, "comparison": f"{first} minus {second}", "role": role,
                            **probability_difference(dates, observed, variants[first], variants[second])})
    sigma = replayed.frozen._suite.margin_residual_sigma
    for season in V3_SEASONS:
        games = [game for game in groups["C3"] if game["season"] == season]
        season_dates = [game["date"] for game in games]
        observed, margins, issued = _arrays(games, "home_win", "v3_margin", "p_v3")
        label = {"model": "v3", "cohort": "C3", "period": f"{season - 1}-{str(season)[-2:]}"}
        rows.append({**label, "method": "(a) issued normal", **probability_summary(observed, issued)})
        table = v3_posteriors.get(season)
        if table is None:
            rows.append({**label, "method": "(c) normal robust", "note": "fewer than 2 earlier out-of-sample seasons"})
            continue
        robust = np.empty(len(games))
        for day in sorted(set(season_dates)):
            index = np.flatnonzero([item == day for item in season_dates])
            robust[index] = robust_normal(margins[index], sigma, table[day])
            usage += [{"family": "Q7 v3 margin", "month": day.strftime("%Y-%m"),
                       "bias_source": bias_source(table[day])}] * len(index)
        rows.append({**label, "method": "(c) normal robust [primary for v3]", **probability_summary(observed, robust)})
        differences.append({**label, "comparison": "(c) normal robust minus (a) issued normal", "role": "primary",
                            **probability_difference(season_dates, observed, robust, issued)})
    reliability = [{"model": row["model"], "period": row["period"], "method": row["method"], **item}
                   for row in rows for item in row.get("reliability", [])]
    summary = [{key: value for key, value in row.items() if key != "reliability"} for row in rows]
    return {"summary": summary, "differences": differences, "reliability": reliability, "usage": usage,
            "b_cal": {"margin_bias_mean": calibration.margin_bias,
                      "residual_margin_median": float(np.median(calibration.residual_margin)),
                      "margin_sigma": calibration.margin_sigma, "method": calibration.method,
                      "used": "margin_bias (the mean): the location inside the issued Φ((m + margin_bias) / σ)"}}


# --- Q4 segments -----------------------------------------------------------------------------------------------


def segment_flags(games: Sequence[Mapping], target: str, with_range: bool) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Segment membership and the games each segment analysis uses (rest needs both rest values)."""
    count = len(games)
    every = np.ones(count, dtype=bool)
    totals = np.asarray([game["line_total"] for game in games])
    seasons = np.asarray([game["season"] for game in games])
    top, bottom = np.zeros(count, dtype=bool), np.zeros(count, dtype=bool)
    for season in set(seasons.tolist()):
        mask = seasons == season
        top |= mask & (totals >= np.quantile(totals[mask], 0.8))
        bottom |= mask & (totals <= np.quantile(totals[mask], 0.2))
    rest = np.asarray([game["rest_difference"] if game["rest_difference"] is not None else -1 for game in games])
    flags = {
        "1 back-to-back, either team": (np.asarray([game["back_to_back"] for game in games], dtype=bool), every),
        "2 rest difference 2+ days": (rest >= 2, rest >= 0),
        "3 first 20 games, either team": (np.asarray([game["first_20"] for game in games], dtype=bool), every),
        "4 last 20 games, either team": (np.asarray([game["last_20"] for game in games], dtype=bool), every),
        "5 |spread| 10+": (np.abs([game["line_margin"] for game in games]) >= 10, every),
        "6 total line top quintile": (top, every),
        "7 total line bottom quintile": (bottom, every),
    }
    if with_range:
        values = np.asarray([[game[f"{name}_{target}"] for name in FIVE] for game in games])
        spread = values.max(axis=1) - values.min(axis=1)
        flags["8 five-model range top quartile"] = (spread >= np.quantile(spread, 0.75), every)
    return flags


def segments(groups: Mapping[str, list[dict]], lines: Sequence[Mapping]) -> list[dict]:
    tiers = {(line["target"], line["fixture_id"]): line for line in lines
             if line["method"] == ROBUST and line["odds"] == SEGMENT_ODDS}
    rows = []
    for model, cohort, with_range in (("ensemble", "C4", True), ("v3", "C3", False)):
        games = groups[cohort]
        for target in TARGETS:
            family = []
            for name, (inside, used) in segment_flags(games, target, with_range).items():
                chosen = [game for game, keep in zip(games, used, strict=True) if keep]
                member = inside[used]
                dates = [game["date"] for game in chosen]
                actual, line, forecast = _arrays(chosen, f"actual_{target}", f"line_{target}", f"{model}_{target}")
                deltas = np.abs(actual - forecast) - np.abs(actual - line)
                row = {"model": model, "cohort": cohort, "target": target, "segment": name,
                       "games_used": len(chosen), "games_excluded": int((~used).sum()),
                       "n_segment": int(member.sum()), "n_complement": int((~member).sum()),
                       "mae_difference_segment": float(deltas[member].mean()) if member.any() else None,
                       "mae_difference_complement": float(deltas[~member].mean()) if (~member).any() else None}
                for part, mask in (("segment", member), ("complement", ~member)):
                    picked = np.flatnonzero(mask)
                    fitted = encompassing([dates[i] for i in picked], actual[picked], forecast[picked], line[picked])
                    row[f"beta_{part}"], row[f"beta_{part}_ci"] = fitted["beta"], fitted["beta_ci"]
                row.update(segment_test(dates, member, deltas, actual, forecast, line))
                if model == "ensemble":
                    priced = [tiers[(target, game["fixture_id"])] for game, keep in zip(chosen, member, strict=True)
                              if keep and tiers[(target, game["fixture_id"])]["tier"] in ("A", "B")]
                    summary = tier_summary(priced)
                    row.update({"tier_ab_lines": summary["lines"], "tier_ab_hit_rate": summary["hit_rate"],
                                "tier_ab_hit_ci": [summary["hit_ci_low"], summary["hit_ci_high"]],
                                "tier_note": f"robust rule at {SEGMENT_ODDS} (assumed)"})
                else:
                    row["tier_note"] = "v3 lines are not priced in v4.1"
                family.append(row)
            for statistic in ("mae_gap", "beta_gap"):
                for row, value in zip(family, holm([row[f"{statistic}_p"] for row in family]), strict=True):
                    row[f"{statistic}_p_holm"] = value
            rows += family
    return rows


# --- Orchestration ---------------------------------------------------------------------------------------------


def leakage_flags(points: Sequence[Mapping], information: Sequence[Mapping]) -> list[str]:
    flags = []
    for row in points:
        if row["role"] == "evidence" and row["mae_difference"] < -LEAKAGE_MAE_POINTS:
            flags.append(f"{row['model']} {row['target']} {row['period']}: MAE {row['mae_difference']:+.2f} vs line")
    for row in information:
        if row["role"] == "evidence" and row["beta"] is not None and row["beta"] > LEAKAGE_BETA:
            flags.append(f"{row['model']} {row['target']} {row['period']}: beta {row['beta']:.2f}")
    return flags


def run(data_dir: Path, root: str) -> int:
    from .market_history import canonical_inputs, load_snapshot
    from .v31_experiment import _new_directory, _write_json
    from .v40_features import build_matrix

    started = datetime.now(UTC)
    raw, manifest = load_snapshot(data_dir)
    history, provenance, advanced, labels, _ = canonical_inputs(data_dir)
    joined, join_audit = join(read_dataset(raw), history)
    q1_summary, q1_mismatches = q1_check(joined, labels)
    current = build_matrix(history, advanced.games, _elo_config(data_dir))
    replayed = replay(data_dir, history, current)
    seasons = margin_season_table(current, advanced.games, replayed.ensemble, replayed.frozen)
    games, excluded = build_games(replayed, joined, team_game_numbers(history))
    groups = cohorts(games)
    result_dates = sorted({game.game_date for game in history})

    out_of_sample = date.fromordinal(date.fromisoformat(replayed.ensemble.metadata["training"]["end"]).toordinal() + 1)
    total_rows = total_prior_rows(REPORT_SEASON)
    priors = {"total": prior(total_rows, REPORT_SEASON), "margin": prior(seasons["ensemble"], REPORT_SEASON)}
    rolling = {target: RollingBias(result_dates, _errors(replayed, out_of_sample, "ensemble", target))
               for target in TARGETS}
    report_dates = sorted({game["date"] for game in groups["C4"]})
    posteriors = {target: {day: rolling[target].posterior(priors[target], day) for day in report_dates}
                  for target in TARGETS}
    v3_start = min(game["date"] for game in groups["C3"])
    v3_rolling = RollingBias(result_dates, _errors(replayed, v3_start, "v3", "margin"))
    v3_posteriors = {}
    for season in V3_SEASONS:
        value = prior(seasons["v3"], season)
        days = sorted({game["date"] for game in groups["C3"] if game["season"] == season})
        v3_posteriors[season] = None if value is None else {day: v3_rolling.posterior(value, day) for day in days}

    points, information = point_tables(groups)
    money, money_differences = moneyline_tables(groups)
    lines = backtest(groups["C4"], replayed, posteriors)
    tables = backtest_tables(lines)
    q7_result = q7(groups, replayed, posteriors, v3_posteriors)
    usage = bias_usage(lines, q7_result["usage"])
    segment_rows = segments(groups, lines)
    flags = leakage_flags(points, information)

    destination = data_dir / root / "exports" / f"benchmark-{started.strftime('%Y%m%dT%H%M%SZ')}"
    with _new_directory(destination) as pending:
        _csv(pending / "games.csv", [{k: v for k, v in game.items() if k != "position"} for game in games])
        _csv(pending / "point_accuracy.csv", points)
        _csv(pending / "encompassing.csv", information)
        _csv(pending / "moneyline.csv", money)
        _csv(pending / "moneyline_differences.csv", money_differences)
        _csv(pending / "backtest_lines.csv", lines)
        for name, rows in tables.items():
            _csv(pending / f"backtest_{name}.csv", rows)
        _csv(pending / "bias_usage_by_month.csv", usage)
        _csv(pending / "q7_summary.csv", q7_result["summary"])
        _csv(pending / "q7_differences.csv", q7_result["differences"])
        _csv(pending / "q7_reliability.csv", q7_result["reliability"])
        _csv(pending / "segments.csv", segment_rows)
        _csv(pending / "q1_mismatches.csv", q1_mismatches)
        _write_json(pending / "summary.json", _plain({
            "line_label": LINE_LABEL, "ensemble_version": ENSEMBLE_VERSION, "dataset": manifest,
            "started_utc": started.isoformat(), "canonical_archive_sha256": provenance.get("archive_sha256"),
            "reproduction": replayed.checks, "join": {k: v for k, v in join_audit.items()
                                                      if k in ("per_season", "outside_canonical_coverage", "joined")},
            "cohorts": {name: {"games": len(rows), "by_season": dict(Counter(game["season"] for game in rows))}
                        for name, rows in groups.items()},
            "excluded": excluded,
            "priors": {"total": prior_fields(priors["total"], total_rows, REPORT_SEASON),
                       "margin": prior_fields(priors["margin"], seasons["ensemble"], REPORT_SEASON),
                       "v3_margin": {season: prior_fields(prior(seasons["v3"], season), seasons["v3"], season)
                                     for season in V3_SEASONS},
                       "total_rows_used": total_rows, "margin_season_table": seasons},
            "b_cur": {"window_dates": 30, "minimum_games": 30, "dates": "NBA dates with any completed canonical "
                      "game, all stages, strictly before the priced game's date",
                      "games": "regular-season games at a home venue with a replayed forecast of the family",
                      "ensemble_forecasts_from": out_of_sample, "v3_forecasts_from": v3_start},
            "q1_check": q1_summary, "q7_b_cal": q7_result["b_cal"], "leakage_flags": flags,
        }))
    print(f"Written to {destination}")
    for name, rows in groups.items():
        print(f"{name}: {len(rows)} games")
    if flags:
        print("CHECK before reporting (possible leakage):", *flags, sep="\n  ")
    return 0


def _elo_config(data_dir: Path):
    from .daily_forecast import load_frozen_model

    return load_frozen_model(data_dir).elo_config
