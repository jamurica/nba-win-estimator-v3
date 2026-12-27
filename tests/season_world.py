"""A small invented 2026-27 season in front of the real Daily Update.

Only the edges are invented: the clock, the answers of the results provider, the frozen fit, the earlier seasons and
the numbers the ensembles forecast. Snapshots, checksums, the merge, the journal, the gate, the exports and the
operation with its status line are the real code. Nothing reads the network.
"""

import contextlib
import csv
import importlib
import io
import json
import pkgutil
import random
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

import nba_win_estimator
from nba_win_estimator import (
    app_inputs,
    balldontlie,
    control_panel,
    daily_forecast,
    model_registry,
    source_state,
    v40_data,
)
from nba_win_estimator.current_data import SOURCE_TEAMS
from nba_win_estimator.current_model import FrozenV3Model
from nba_win_estimator.features import EloConfig
from nba_win_estimator.forecast_ledger import read_snapshot
from nba_win_estimator.freshness import assess
from nba_win_estimator.members import BASE_MEMBERS
from nba_win_estimator.v40_model import V40Ensemble, V40Forecast, V40Prediction

REAL = datetime
ACTIVE = "v40-ensemble-20261214-0000000000000001"
CANDIDATE = "v40-ensemble-20270105-0000000000000002"


class _Meta(type):
    def __instancecheck__(cls, value):
        return isinstance(value, REAL)


class Clock(REAL, metaclass=_Meta):
    """``datetime`` with a movable now; every reading is a millisecond later, so two runs read the same times."""

    moment = REAL(2026, 10, 20, tzinfo=UTC)

    @classmethod
    def now(cls, tz=None):
        Clock.moment += timedelta(milliseconds=1)
        moment = Clock.moment.astimezone(tz) if tz is not None else Clock.moment.replace(tzinfo=None)
        return REAL.combine(moment.date(), moment.timetz())


def _linear(names, medians, centers, scales, coefficients, intercept):
    return {"input_features": names, "design_terms": [*names, *(name + "_missing" for name in names)],
            "medians": medians, "centers": centers, "scales": scales, "coefficients": coefficients,
            "intercept": intercept}


def frozen_model():
    names = ["elo_diff", "form_margin_diff", "rest_diff"]
    return FrozenV3Model.from_parameters({
        "probability_model": "margin_normal", "sigmoid": None, "selection_sha256": "a" * 64,
        "elo": asdict(EloConfig()), "home_rate": 0.6, "baseline_margin": 2.0, "baseline_total": 215.0,
        "margin_residual_sigma": 12,
        "logistic_elo": _linear(["elo_diff"], [0], [0], [1], [0.01, 0], 0),
        "logistic_full": _linear(names, [0, 0, 0], [0, 0, 0], [1, 1, 1], [0] * 6, 0),
        "ridge_margin": _linear(names, [2, 1, 0], [0, 6, 2], [30, 9, 2], [1, 2, 0.3, 0, 0, 0], 1),
        "ridge_total": _linear(["prior_scoring_total"], [220], [210], [5], [4, 0], 210),
    })


class SeasonWorld:
    """``games`` is the schedule as the provider keeps it: change a game and the next answer shows the change."""

    def __init__(self, path, monkeypatch, *, candidate=True):
        self.path, self.patch = path, monkeypatch
        self.games, self.asked, self.lookup, self.entries = {}, [], {}, []
        self.status = self.message = ""
        for module in pkgutil.walk_packages(nba_win_estimator.__path__, "nba_win_estimator."):
            if ".app" in module.name and module.name != "nba_win_estimator.app_inputs":
                continue
            with contextlib.suppress(ImportError):
                loaded = importlib.import_module(module.name)
                if getattr(loaded, "datetime", None) is REAL:
                    monkeypatch.setattr(loaded, "datetime", Clock)
        self.clock = Clock
        monkeypatch.setenv(balldontlie.API_KEY_ENV, "made-up-key")
        monkeypatch.setattr(balldontlie, "_rate_dir", lambda: path / "rate")
        monkeypatch.setattr(balldontlie, "_page", self._page)
        monkeypatch.setattr(balldontlie, "_game", self._game, raising=False)
        model = frozen_model()
        for module in (daily_forecast, control_panel):
            monkeypatch.setattr(module, "load_frozen_model", lambda data_dir: model)
        monkeypatch.setattr(daily_forecast, "_archive", lambda data_dir: [])
        for module in (daily_forecast, source_state):
            monkeypatch.setattr(module, "CLOSED_SEASONS", ())
        self.odd_rows = []
        self._schedule()
        self._ensembles(candidate)
        app_inputs.write_source(path, now=REAL(2026, 10, 1, tzinfo=UTC))

    # --- The season ------------------------------------------------------------------------------------------------

    def _schedule(self):
        """Two dates in October and November with their games abroad, then every date from 5 to 20 January."""
        days = [date(2026, 10, 20), date(2026, 10, 23), date(2026, 11, 7),
                *(date(2027, 1, 5) + timedelta(days=number) for number in range(16))]
        abroad = {date(2026, 10, 23): ("SAS", "HOU"), date(2026, 11, 7): ("IND", "DEN"),
                  date(2027, 1, 14): ("SAS", "NOP"), date(2027, 1, 17): ("NOP", "SAS")}
        for day in days:
            teams = [team for team in SOURCE_TEAMS if team not in abroad.get(day, ())]
            random.Random(day.isoformat()).shuffle(teams)
            pairs = [*([abroad[day]] if day in abroad else []), *zip(teams[::2], teams[1::2], strict=True)]
            for number, (home, away) in enumerate(pairs[:3 if day == date(2026, 10, 20) else 5]):
                self.add(day, home, away, hour=number % 3)

    def add(self, day, home, away, *, hour=0, number=None):
        number = number or 1000 + len(self.games)
        self.games[number] = SimpleNamespace(
            number=number, day=day, home=home, away=away,
            tip=REAL(day.year, day.month, day.day, tzinfo=UTC) + timedelta(days=1, hours=hour), fields={}, listed=True,
            seed=number)
        return self.games[number]

    def move(self, game, day):
        """A new date for a game, on which its teams have no other. Of the games that nobody has seen yet, one makes room."""
        for other in self.slate(day):
            if other is not game and {other.home, other.away} & {game.home, game.away}:
                del self.games[other.number]
        game.day, game.tip = date.fromisoformat(day), game.tip + (date.fromisoformat(day) - game.day)

    def slate(self, day):
        return [game for game in self.games.values() if game.day == date.fromisoformat(day)]

    def find(self, day, *teams):
        return next(game for game in self.slate(day) if {game.home, game.away} >= set(teams))

    def score(self, game):
        numbers = random.Random(game.seed)
        home, away = ([numbers.randint(18, 38) for _ in range(4)] for _ in range(2))
        home[3] += sum(home) == sum(away)
        return home, away

    def row(self, game):
        """The provider's row at the present time."""
        now, team = Clock.moment, lambda code: {"id": SOURCE_TEAMS.index(code) + 1, "abbreviation": code}
        row = {"id": game.number, "date": game.day.isoformat(), "datetime": game.tip.isoformat().replace("+00:00", "Z"),
               "season": 2026, "postseason": False, "postponed": False, "status_state": "scheduled",
               "home_team_score": 0, "visitor_team_score": 0, "home_team": team(game.home),
               "visitor_team": team(game.away)}
        if now >= game.tip + timedelta(hours=3):
            home, away = self.score(game)
            row.update(status_state="final", home_team_score=sum(home), visitor_team_score=sum(away))
            for side, values in (("home", home), ("visitor", away)):
                row.update({f"{side}_q{number}": value for number, value in enumerate(values, 1)})
        elif now >= game.tip:
            row.update(status_state="in_progress", home_team_score=40, visitor_team_score=41)
        row.update(game.fields)
        return row

    def _page(self, query, cursor, key):
        assert cursor is None and key == "made-up-key"
        rows = [row for game in self.games.values() if game.listed
                and query["start_date"] <= (row := self.row(game))["date"] <= query["end_date"]]
        return balldontlie._games([*rows, *self.odd_rows][:100], key), None

    def _game(self, number, key):
        """The answer to a request for one game, also when the list leaves the game out."""
        self.asked.append(number)
        answer = self.lookup.get(number)
        if isinstance(answer, str):
            raise balldontlie.BallDontLieError(answer)
        game, = balldontlie._games([{**self.row(self.games[number]), **(answer or {})}], key)
        return game

    # --- The ensembles ---------------------------------------------------------------------------------------------

    def _ensembles(self, candidate):
        def load(path, *, expected_sha256):
            version, trained = path.read_text(encoding="utf-8").split("|")
            return SimpleNamespace(
                model_version=version, training_cutoff=date(2026, 12, 13), trained_at_utc=REAL.fromisoformat(trained),
                parameters_sha256="b" * 64, members=BASE_MEMBERS, supports_market_totals=False,
                metadata={"features": list(BASE_MEMBERS), "validation": {}, "training": {
                    "start": "2018-10-16", "end": "2026-04-12", "observations": 9000, "start_season": 2019,
                    "end_season": 2026}})

        self.patch.setattr(V40Ensemble, "load", load)
        self.patch.setattr(v40_data, "download_releases", lambda *args, **kwargs: None)
        self.patch.setattr(daily_forecast, "predict_slate", self._predict)
        for version, moment, gate in ((ACTIVE, REAL(2026, 12, 14, 12, tzinfo=UTC), False),
                                      (CANDIDATE, REAL(2027, 1, 5, 12, tzinfo=UTC), True)):
            if gate and not candidate:
                continue
            source = self.path / f"{version}.txt"
            source.write_text(f"{version}|{moment.isoformat()}", encoding="utf-8")
            model_registry.register_ensemble(self.path, source, reason="test", gate=gate, registered_at=moment)
            source.unlink()

    def _predict(self, slate, data_dir, history, upcoming, day):
        """Forecasts that depend on the history, so an unnoticed change of it would show in them."""
        points = {}
        for game in sorted((game for game in history if game.game_date < day), key=lambda game: game.game_id):
            for team, scored in ((game.home_team_id, game.home_score), (game.away_team_id, game.away_score)):
                points.setdefault(team, [110]).append(scored)
        rows = daily_forecast.build_fixture_features(history, [row.fixture for row in upcoming], EloConfig())
        weights = {target: dict.fromkeys(BASE_MEMBERS, 0.25) for target in ("margin", "total")}
        for number, (model, target) in enumerate(((slate.candidate, slate.forecasts), (slate.gate, slate.gate_forecasts))):
            for row in rows if model is not None else ():
                home, away = (sum(points.get(team, [110])) / len(points.get(team, [110])) + number
                              for team in (row.game.home_team_id, row.game.away_team_id))
                value = V40Prediction(home + 1, away, min(0.9, max(0.1, 0.5 + (home + 1 - away) / 60)), {}, {}, {})
                names = () if row.game.neutral_site else (*BASE_MEMBERS, "ensemble")
                target[row.game.game_id] = (row, V40Forecast(dict.fromkeys(names, value), {}, weights, "equal"))
        slate.freshness = assess(history, {game.game_id for game in history}, day)
        slate.advanced_date = day - timedelta(days=1)

    # --- Running ---------------------------------------------------------------------------------------------------

    def at(self, moment):
        Clock.moment = REAL.fromisoformat(moment + ":00+00:00")
        return self

    def run(self, operation="daily", *arguments):
        """One operation from the start; returns its exit code and keeps its status and message."""
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output), pytest.raises(SystemExit) as end:
            control_panel.main([operation, "--data-dir", str(self.path), *arguments])
        self.output = output.getvalue()
        log = json.loads((self.exports / "operations_log.json").read_bytes())["operations"]
        self.status, self.message = log[0]["status"], log[0]["message"]
        return end.value.code or 0

    def daily(self, day, *, hour=17):
        """The Daily Update at noon Eastern time. It returns the games that got a forecast in it."""
        before = len(self.journal.forecasts) if (self.exports / "forecast_ledger.sqlite3").is_file() else 0
        self.at(f"{day}T{hour:02}:00")
        assert self.run() == 0, self.output
        return {row["fixture_id"] for row in self.journal.forecasts[before:] if row["forecast_role"] == "champion"}

    @property
    def exports(self):
        return self.path / daily_forecast.CURRENT_OUTPUT

    @property
    def journal(self):
        return read_snapshot(self.exports / "forecast_ledger.sqlite3", now=REAL(2027, 7, 1, tzinfo=UTC))

    def table(self, name):
        with (self.exports / name).open(encoding="utf-8-sig", newline="") as stream:
            return list(csv.DictReader(stream))

    def results(self):
        return {row["fixture_id"]: row for row in self.journal.results}

    def ids(self, day, *left_out):
        return {f"bdl:{game.number}" for game in self.slate(day)} - {f"bdl:{game.number}" for game in left_out}
