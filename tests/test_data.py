import csv
import hashlib
import io
import json
import unittest
from contextlib import redirect_stdout
from datetime import date
from email.message import Message
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from nba_win_estimator import data
from nba_win_estimator.teams import TEAM_IDS


def archive_csv(*records: tuple) -> bytes:
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(data.IRW_COLUMNS)
    writer.writerows(records)
    return stream.getvalue().encode()


def game_row(**changes) -> tuple:
    values = dict(zip(data.IRW_COLUMNS, (
        "BRK", "PHO", "2018-10-16", "agent_a", "", "110", "102", "2019", "agent_a",
    ), strict=True))
    values.update(changes)
    return tuple(values.values())


class _Response(io.BytesIO):
    status = 200

    def __init__(self, content: bytes):
        super().__init__(content)
        self.headers = Message()
        self.headers["Content-Type"] = "text/csv"


class DataTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source.csv"

    def read_rows(self, *rows: tuple, seasons=(2019,), require_complete=False):
        self.source.write_bytes(archive_csv(*rows))
        return data.read_games(self.source, seasons, require_complete=require_complete)

    def test_calendar_date_aliases_and_orientation(self):
        epoch = (date(2018, 10, 16) - data.EPOCH).days * data.SECONDS_PER_DAY
        game, = self.read_rows(game_row(date=str(epoch)))
        self.assertEqual(game.game_date, date(2018, 10, 16))
        self.assertEqual(game.game_id, "538:2019:2018-10-16:BKN:PHX")
        self.assertEqual((game.home_score, game.away_score), (110, 102))
        self.assertEqual((game.home_win, game.point_margin), (1, 8))
        self.assertFalse(game.neutral_site)
        self.assertEqual(data._parse_game_date("-731030400"), date(1946, 11, 2))

    def test_stage_and_neutral_metadata(self):
        playoff = game_row(date="2023-04-15", season="2023", playoff="q")
        play_in = game_row(date="2023-04-11", season="2023", playoff="p")
        ambiguous = game_row(date="2023-04-12", season="2023", playoff="something")
        neutral = game_row(date="2020-07-30", season="2020", homefield="")
        games = self.read_rows(playoff, play_in, ambiguous, neutral, seasons=(2020, 2023))
        self.assertEqual(
            [game.stage for game in games], ["regular", "play_in", "unknown", "playoffs"]
        )
        self.assertTrue(games[0].neutral_site)
        self.assertEqual(games[2].source_playoff, "something")

    def test_conflicting_or_malformed_rows_are_rejected(self):
        for changes, expected in (
            ({"agent_a": "Moon"}, "Unknown NBA team"),
            ({"agent_b": "BKN"}, "appears on both sides"),
            ({"date": "2"}, "whole epoch day"),
            ({"date": "2023-10-18"}, "falls outside season"),
            ({"score_a": "102"}, "unequal scores"),
            ({"score_b": "1_02"}, "positive integer scores"),
            ({"score_a": "0"}, "positive, unequal scores"),
            ({"winner": "agent_b"}, "disagrees with final score"),
            ({"homefield": "agent_b"}, "Unexpected homefield"),
            ({"season": "2_19"}, "Invalid season"),
        ):
            with self.subTest(changes=changes):
                with self.assertRaisesRegex(data.DataValidationError, expected):
                    self.read_rows(game_row(**changes))
        with self.assertRaisesRegex(data.DataValidationError, "Repeated matchup"):
            self.read_rows(
                game_row(),
                game_row(agent_a="PHX", agent_b="BKN", winner="agent_b", score_a="102",
                         score_b="110"),
            )
        with self.assertRaisesRegex(data.DataValidationError, "row length"):
            self.read_rows(game_row()[:-1])
        self.source.write_text("<html>redirect</html>", encoding="utf-8")
        with self.assertRaisesRegex(data.DataValidationError, "Unexpected IRW CSV header"):
            data.read_games(self.source)

    def test_requires_requested_seasons_and_full_regular_schedule(self):
        with self.assertRaisesRegex(data.DataValidationError, "Missing selected seasons"):
            self.read_rows(game_row(), seasons=(2019, 2020))
        with self.assertRaisesRegex(data.DataValidationError, "Expected 1230 games across 30 teams"):
            self.read_rows(game_row(), require_complete=True)

    def _short_season_snapshot(self) -> bytes:
        first_day = date(2018, 10, 16)
        last_day = date(2018, 10, 17)
        teams = sorted(TEAM_IDS)
        rows = []
        for away, home in zip(teams[::2], teams[1::2], strict=True):
            rows.append(game_row(agent_a=home, agent_b=away, date=first_day.isoformat()))
            rows.append(game_row(agent_a=away, agent_b=home, date=last_day.isoformat()))
        seasons = patch.object(data, "DEFAULT_SEASONS", (2019,))
        regular = patch.dict(data.REGULAR_SEASONS, {2019: (first_day, last_day, 30)})
        seasons.start()
        self.addCleanup(seasons.stop)
        regular.start()
        self.addCleanup(regular.stop)
        return archive_csv(*rows)

    def test_cli_local_provenance_and_csv(self):
        content = self._short_season_snapshot()
        self.source.write_bytes(content)
        output = self.root / "normal" / "games.csv"
        manifest = output.with_suffix(".json")
        checksum = hashlib.sha256(content).hexdigest()
        stdout = io.StringIO()
        with patch.object(data, "urlopen") as opener, redirect_stdout(stdout):
            data.main([
                "--input", str(self.source), "--sha256", checksum,
                "--output", str(output), "--manifest", str(manifest),
            ])
        opener.assert_not_called()
        report = json.loads(manifest.read_text(encoding="utf-8"))
        self.assertEqual(report, json.loads(stdout.getvalue()))
        self.assertEqual(report["provenance"]["sha256"], checksum)
        self.assertEqual(report["provenance"]["source_version"], "irw_competitions v7.2")
        self.assertEqual(report["summary"]["seasons"]["2019"], {"regular": 30})
        with output.open(encoding="utf-8", newline="") as stream:
            games = list(csv.DictReader(stream))
        self.assertEqual(len(games), 30)
        self.assertEqual(games[0]["point_margin"], "8")

    def test_cache_survives_failed_refresh_and_rejects_tampering(self):
        content = self._short_season_snapshot()
        cache = self.root / "cache"
        with patch.object(data, "urlopen", return_value=_Response(content)) as opener:
            games, metadata = data._fetch_or_reuse(cache, refresh=False)
        opener.assert_called_once_with(data.SOURCE_URL, timeout=30)
        self.assertEqual(len(games), 30)
        manifest = cache / "manifest.json"
        original_manifest = manifest.read_bytes()
        with patch.object(data, "urlopen", return_value=_Response(b"bad csv")):
            with self.assertRaisesRegex(data.DataValidationError, "Unexpected IRW CSV header"):
                data._fetch_or_reuse(cache, refresh=True)
        self.assertEqual(manifest.read_bytes(), original_manifest)
        with patch.object(data, "urlopen") as opener:
            self.assertEqual(data._fetch_or_reuse(cache, refresh=False), (games, metadata))
        opener.assert_not_called()
        snapshot = cache / "snapshots" / f"{metadata['sha256']}.csv"
        snapshot.write_bytes(content + b"\n")
        with self.assertRaisesRegex(data.DataValidationError, "failed checksum"):
            data._fetch_or_reuse(cache, refresh=False)

    def test_atomic_write_leaves_previous_file_on_replace_failure(self):
        self.source.write_bytes(b"old")
        with patch.object(Path, "replace", side_effect=OSError("file locked")):
            with self.assertRaisesRegex(OSError, "file locked"):
                data._atomic_write(self.source, b"new")
        self.assertEqual(self.source.read_bytes(), b"old")
        self.assertEqual(list(self.root.glob("*.tmp")), [])
