"""Player statuses typed before tipoff: who is listed, what a status means, and which lineups it leaves open.

Each team lists the eight players with the most minutes over its last ten games, by the core-five rule, and marks the
core five. A status is Available, Uncertain or Out. Only the core five change a price, because the Q1 offsets were
fitted on the number of missing core-five players; the statuses of the others are stored for later research.

An Uncertain core player gives two cases: he plays, or he does not. All combinations reduce to the flags 0, 1 or 2+
of each team, so a game has at most nine cases. In the main case, which is the stored flag, he plays: a convention, not
a measured rate.

A long absence is a player who was in the core five on the date of the first game he missed, has missed at least ten
consecutive games of the team in this season and last played for this team (the returns of docs/AVAILABILITY_PROTOCOL.md).
He is never a missing core player. Before his first game back every Q1 line of the game is graded PASS.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime

from .forecast_ledger import FIXTURE_KEYS, LedgerSnapshot, fingerprint, utc_text
from .q1_absence import CORE_SIZE, CoreIndex
from .q1_operational import BUCKET_LABELS, bucket_value
from .v41_market import counts_for, wilson_interval

LIST_SIZE = 8
RETURN_GAMES = 10
AVAILABLE, UNCERTAIN, OUT = "Available", "Uncertain", "Out"
STATUSES = (AVAILABLE, UNCERTAIN, OUT)
CORE, ROTATION, LONG_ABSENCE = "core", "rotation", "long_absence"
GROUPS = (CORE, ROTATION, LONG_ABSENCE)
GROUP_LABELS = {CORE: "Core five", ROTATION: "Players six to eight", LONG_ABSENCE: "Long absences"}
SIDES = ("home", "away")
MAX_LISTED = 20  # The eight and the long absences of one team; more is not a player list.
NAME_LIMIT = 100


# --- The list of one team -----------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LongAbsence:
    """``returned_on`` is the date of the first game back, or None while the player is still away."""

    athlete_id: str
    name: str
    missed_games: int
    first_missed: date
    returned_on: date | None


def _latest_absence(played: Sequence[bool]) -> tuple[int, int] | None:
    """The first game and the length of the latest run of at least ten missed games."""
    end = len(played)
    while end:
        start = end
        while start and not played[start - 1]:
            start -= 1
        if end - start >= RETURN_GAMES:
            return start, end - start
        end = start - 1 if start else 0
    return None


def long_absences(index: CoreIndex, team: str, season: int, before: date) -> list[LongAbsence]:
    """The long absences of a team for a game on ``before``, from games on earlier dates only.

    Only the latest run of ten or more missed games of a player counts, judged on its own first date. He leaves the
    list for good when the minutes rule puts him among the eight again.
    """
    games = [box for box in index.team_games.get(team, []) if box.season_end_year == season and box.game_date < before]
    if len(games) < RETURN_GAMES:
        return []
    minutes = [box.minutes() for box in games]
    core: dict[date, set[str]] = {}
    listed: dict[date, set[str]] = {}

    def names(cache: dict[date, set[str]], day: date, size: int) -> set[str]:
        if day not in cache:
            cache[day] = {player.athlete_id for player in index.core(team, season, day, size).players}
        return cache[day]

    # Whoever played for the team this season, and the core five of its first game, taken from the season before.
    known = {athlete for box in minutes for athlete in box} | names(core, games[0].game_date, CORE_SIZE)
    found = []
    for athlete in sorted(known):
        run = _latest_absence([athlete in box for box in minutes])
        if run is None:
            continue
        start, missed = run
        if athlete not in names(core, games[start].game_date, CORE_SIZE):
            continue
        back = games[start + missed] if start + missed < len(games) else None
        # He last played for this team, also when he came back.
        if index.latest_team_before(athlete, before) != team or (
                back is not None and index.latest_team_before(athlete, back.game_date) != team):
            continue
        since = [box.game_date for box in games[start + missed + 1:]] if back is not None else []
        if any(athlete in names(listed, day, LIST_SIZE) for day in (*since, before)):
            continue
        found.append(LongAbsence(athlete, index.names.get(athlete, ""), missed, games[start].game_date,
                                 back.game_date if back is not None else None))
    return sorted(found, key=lambda item: (item.returned_on is not None, -item.missed_games, item.name))


def listed_players(index: CoreIndex, team: str, season: int, before: date) -> list[dict]:
    """The eight players by minutes and then the long absences of one team, as the player-list export holds them."""
    eight = index.core(team, season, before, LIST_SIZE)
    shared = {"window_start": eight.window_start.isoformat() if eight.window_start else "",
              "window_end": eight.window_end.isoformat() if eight.window_end else "", "core_source": eight.source}
    rows = [{**shared, "rank": player.rank, "athlete_id": player.athlete_id, "athlete_name": player.name,
             "player_group": CORE if player.rank <= CORE_SIZE else ROTATION,
             "window_minutes": round(player.window_minutes, 1), "window_games": player.window_games}
            for player in eight.players]
    rows += [{**shared, "rank": len(eight.players) + place, "athlete_id": item.athlete_id, "athlete_name": item.name,
              "player_group": LONG_ABSENCE, "missed_games": item.missed_games,
              "first_missed": item.first_missed.isoformat(),
              "returned_on": item.returned_on.isoformat() if item.returned_on else ""}
             for place, item in enumerate(long_absences(index, team, season, before), start=1)]
    return rows


def default_status(player: Mapping) -> str:
    """Out for a long absence until his first game back, Available for everybody else."""
    return OUT if player.get("player_group") == LONG_ABSENCE and not player.get("returned_on") else AVAILABLE


# --- Typed statuses -------------------------------------------------------------------------------------------------


def player_key(player: Mapping) -> str:
    """The athlete ID, or the name when a list without IDs named him."""
    return str(player.get("athlete_id") or player.get("athlete_name") or "")


def _whole(value: object) -> int | None:
    if value in (None, ""):
        return None
    number = float(value)  # type: ignore[arg-type]
    if not number.is_integer() or number < 0:
        raise ValueError("Missed games must be a whole number")
    return int(number)


def clean_players(rows: object, side: str) -> list[dict]:
    """The typed statuses of one team as they are saved: checked, without display columns, in list order."""
    label = f"The {side} player statuses"
    if isinstance(rows, str | bytes | Mapping) or not isinstance(rows, Iterable):
        raise ValueError(f"{label} must be a list of players")
    players = []
    for row in rows:
        if not isinstance(row, Mapping):
            raise ValueError(f"{label} must be a list of players")
        name, group, status = str(row.get("athlete_name") or "").strip(), row.get("player_group"), row.get("status")
        if not name or len(name) > NAME_LIMIT:
            raise ValueError(f"{label} need the name of each player")
        if status not in STATUSES:
            raise ValueError(f"The status of {name} must be Available, Uncertain or Out")
        if group not in GROUPS:
            raise ValueError(f"{name} belongs to no player group")
        player = {"athlete_id": str(row.get("athlete_id") or "") or None, "athlete_name": name, "player_group": group,
                  "status": status}
        if group == LONG_ABSENCE:
            missed = _whole(row.get("missed_games"))
            if missed is None or missed < RETURN_GAMES:
                raise ValueError(f"{name} has no long absence")
            player.update(missed_games=missed, returned_on=str(row.get("returned_on") or "") or None)
        players.append({**player, "clicked": status != default_status(player)})
    if len({player_key(player) for player in players}) != len(players) or len(players) > MAX_LISTED:
        raise ValueError(f"{label} must name each player once")
    if sum(player["player_group"] == CORE for player in players) > CORE_SIZE:
        raise ValueError(f"At most {CORE_SIZE} core players belong to a team")
    return players


def with_status(players: Iterable[Mapping], status: str, group: str = CORE) -> list[Mapping]:
    return [player for player in players if player.get("player_group") == group and player.get("status") == status]


def core_out(players: Iterable[Mapping]) -> list[str]:
    """The core players marked Out. Their number is the flag of the main case."""
    return [str(player["athlete_name"]) for player in with_status(players, OUT)]


def returning(players: Iterable[Mapping]) -> list[Mapping]:
    """Long absences who may play their first game back."""
    return [player for player in players if player.get("player_group") == LONG_ABSENCE and player.get("status") != OUT
            and not player.get("returned_on") and not player.get("over")]


def back_already(players: Iterable[Mapping]) -> list[Mapping]:
    """Long absences who have played again but are not yet among the eight: a note, never a price."""
    return [player for player in players if player.get("player_group") == LONG_ABSENCE and player.get("returned_on")]


def refreshed(players: Iterable[Mapping], listed: Iterable[Mapping] | None) -> list[dict]:
    """Typed statuses with the calendar facts of the newest list: games missed so far, and a first game back that has
    been played since. A long absence that is no longer listed is over."""
    current = None if listed is None else {player_key(row): row for row in listed}
    output = []
    for player in players:
        player = dict(player)
        if player.get("player_group") == LONG_ABSENCE and current is not None:
            row = current.get(player_key(player))
            if row is None or row.get("player_group") != LONG_ABSENCE:
                player["over"] = True
            else:
                player.update(missed_games=_whole(row.get("missed_games")) or player.get("missed_games"),
                              returned_on=row.get("returned_on") or None)
        output.append(player)
    return output


# --- What a price has to know ----------------------------------------------------------------------------------------


def _person(player: Mapping) -> dict:
    return {"athlete_id": player.get("athlete_id"), "athlete_name": player["athlete_name"]}


def case_players(players: Iterable[Mapping]) -> dict:
    """The players of one team that open cases or return: empty when there are none."""
    players = list(players)
    uncertain = [_person(player) for player in with_status(players, UNCERTAIN)]
    back = [{**_person(player), "missed_games": player["missed_games"], "status": player["status"]}
            for player in returning(players)]
    return {**({"uncertain": uncertain, "out": len(core_out(players))} if uncertain else {}),
            **({"returning": back} if back else {})}


def kept_players(stored: Mapping, listed: Iterable[Mapping] | None) -> dict:
    """The stored case players of a team whose flag was left blank, without a player who has come back since."""
    away = returning(refreshed(({"player_group": LONG_ABSENCE, **player} for player in stored.get("returning", ())),
                               listed))
    keys = {player_key(player) for player in away}
    held = [player for player in stored.get("returning", ()) if player_key(player) in keys]
    return {**{key: value for key, value in stored.items() if key != "returning"},
            **({"returning": held} if held else {})}


def case_key(stored: Mapping | None) -> tuple:
    """What makes two inputs price alike, beside the flags and lines. The number of missed games does not."""
    return tuple((side, name, tuple(sorted(player_key(player) for player in (stored or {}).get(side, {}).get(name, ()))))
                 for side in SIDES for name in ("uncertain", "returning"))


def names(players: Iterable[Mapping]) -> str:
    return ", ".join(str(player["athlete_name"]) for player in players)


def uncertain_names(stored: Mapping | None) -> str:
    return names(player for side in SIDES for player in (stored or {}).get(side, {}).get("uncertain", ()))


def return_text(stored: Mapping | None) -> str:
    """"NAME returns after N missed games" for each player back for the first time, or an empty text."""
    return "; ".join(f"{player['athlete_name']} returns after {player['missed_games']} missed games"
                     for side in SIDES for player in (stored or {}).get(side, {}).get("returning", ()))


@dataclass(frozen=True, slots=True)
class LineupCase:
    """One possible pair of flags. ``home`` and ``away`` are None for a team whose absences were not checked."""

    home: str | None
    away: str | None
    main: bool
    who: str  # Who plays, in words.

    @property
    def flags(self) -> tuple[str | None, str | None]:
        return self.home, self.away


def _side_cases(flag: str | None, players: Mapping) -> list[tuple[str | None, str]]:
    """The possible flags of one team, the main one first, each with the words for its uncertain players."""
    uncertain = [str(player["athlete_name"]) for player in players.get("uncertain", ())]
    if not uncertain:
        return [(flag, "")]
    out = int(players.get("out") or 0)
    missing: dict[str, list[int]] = {}
    for count in range(len(uncertain) + 1):
        missing.setdefault(BUCKET_LABELS[min(out + count, 2)], []).append(count)
    everyone = ", ".join(uncertain)
    output: list[tuple[str | None, str]] = []
    for label, counts in missing.items():
        if counts == [0]:
            words = f"{everyone} {'plays' if len(uncertain) == 1 else 'play'}"
        elif counts == [len(uncertain)]:
            words = f"{everyone} out"
        elif len(counts) == len(uncertain) + 1:
            words = f"{everyone} either way"  # Two others are out already: the flag is 2+ whoever plays.
        elif len(counts) == 1:
            words = f"{counts[0]} of {everyone} out"
        else:
            words = f"at least {counts[0]} of {everyone} out"
        output.append((label, words))
    return output


def lineup_cases(home: str | None, away: str | None, stored: Mapping | None) -> list[LineupCase]:
    """Every possible pair of flags, the main case first. Without an uncertain player there is only the main case."""
    stored = stored or {}
    rows = []
    for home_flag, home_words in _side_cases(home, stored.get("home", {})):
        for away_flag, away_words in _side_cases(away, stored.get("away", {})):
            rows.append(LineupCase(home_flag, away_flag, not rows, "; ".join(filter(None, (home_words, away_words)))))
    return rows


def deciding_names(stored: Mapping | None, main: LineupCase, case: LineupCase) -> str:
    """The uncertain players a case turns on: those of the teams whose flag differs from the main case."""
    return names(player for side in SIDES if getattr(case, side) != getattr(main, side)
                 for player in (stored or {}).get(side, {}).get("uncertain", ()))


def shifts(model, case: LineupCase) -> tuple[float, float]:
    return model.shifts(bucket_value(case.home), bucket_value(case.away))


# --- The record -------------------------------------------------------------------------------------------------------

TYPED = "typed"
BOX_SCORE = "player box score"
MIN_PLAYERS = 50  # Below this the evaluation table gives counts only.
RECORD_FILE = "q1_player_statuses.csv"
RECORD_COLUMNS = (
    "fixture_id", "game_date", "away_team_id", "home_team_id", "matchup", "side", "team_id", "athlete_id",
    "athlete_name", "player_group", "status", "clicked", "missed_games", "returned_on", "source", "typed_at_utc",
    "recorded_at_utc", "late", "revisions", "newest_status", "newest_late", "appeared", "minutes",
    "used_in_evaluation",
)
EVALUATION_FILE = "q1_player_evaluation.csv"
EVALUATION_COLUMNS = (
    "row", "players", "waiting", "settled", "played", "did_not_play", "played_share", "share_low95", "share_high95",
    "note", "as_of_utc",
)
EVALUATION_ROWS = (
    ("Core five marked Uncertain", CORE, (UNCERTAIN,)),
    ("Players six to eight marked Uncertain", ROTATION, (UNCERTAIN,)),
    ("First game back after a long absence, marked Available or Uncertain", LONG_ABSENCE, (AVAILABLE, UNCERTAIN)),
)


def _slot(row: Mapping) -> tuple[str, str, str, str]:
    """One player of one team in one game on its date: a status of another date is not a status of this game."""
    return row["fixture_id"], row["game_date"], row["team_id"], player_key(row)


def _latest(rows: Iterable[dict]) -> dict[tuple, dict]:
    latest: dict[tuple, dict] = {}
    for row in rows:  # In the order they were recorded.
        latest[_slot(row)] = row
    return latest


def _said(row: Mapping | None) -> tuple:
    return tuple((row or {}).get(name) for name in ("status", "player_group", "missed_games", "returned_on"))


def status_rows(snapshot: LedgerSnapshot, fixture: Mapping, players: Mapping[str, Iterable[Mapping]], *,
                recorded_at: datetime, typed_at: str | None, late: bool) -> list[dict]:
    """The typed statuses of a game that are new or differ from the last stored ones of the same player."""
    latest = _latest(snapshot.player_statuses)
    output = []
    for side in SIDES:
        for player in players.get(side, ()):
            over = bool(player.get("over"))
            row = {
                **{key: fixture[key] for key in FIXTURE_KEYS}, "side": side, "team_id": fixture[f"{side}_team_id"],
                **_person(player), "player_group": player["player_group"], "status": player["status"],
                "clicked": bool(player.get("clicked")), "missed_games": player.get("missed_games"),
                "returned_on": player.get("returned_on") or ("unknown" if over else None), "source": TYPED,
                "typed_at_utc": typed_at, "recorded_at_utc": utc_text(recorded_at), "late": late,
            }
            held = latest.get(_slot(row))
            if held is not None and _said(held) == _said(row) and (late or not held["late"]):
                continue
            output.append({**row, "status_id": fingerprint(row)})
    return output


def appearance_rows(snapshot: LedgerSnapshot, index: CoreIndex | None, *, now: datetime) -> list[dict]:
    """Whether each player with a stored status appeared, from the player box of that team in that game."""
    if index is None or not snapshot.player_statuses:
        return []
    known = _latest(snapshot.player_appearances)
    output = []
    for slot, status in sorted(_latest(snapshot.player_statuses).items()):
        box = index.boxes.get((status["fixture_id"], status["team_id"]))
        if box is None or box.game_date.isoformat() != status["game_date"]:
            continue
        line = next((line for line in box.lines if player_key(status) in (line.athlete_id, line.name)), None)
        appeared = line is not None and line.played
        held = known.get(slot)
        if held is not None and held["appeared"] == appeared:
            continue
        row = {**{key: status[key] for key in (*FIXTURE_KEYS, "side", "team_id", "athlete_id", "athlete_name")},
               "appeared": appeared, "minutes": float(line.minutes) if line is not None and appeared else None,
               "listed_in_box": line is not None, "source": BOX_SCORE, "recorded_at_utc": utc_text(now)}
        output.append({**row, "appearance_id": fingerprint(row)})
    return output


def _last_before_tipoff(snapshot: LedgerSnapshot) -> list[tuple[dict, dict | None, list[dict]]]:
    """The last status in time of each player and game, whether he appeared, and every status stored for him."""
    fixtures = {row["fixture_id"]: row for row in snapshot.fixtures}
    appeared = _latest(snapshot.player_appearances)
    slots: dict[tuple, list[dict]] = {}
    for row in snapshot.player_statuses:
        slots.setdefault(_slot(row), []).append(row)
    output = []
    for slot, rows in slots.items():
        fixture = fixtures.get(slot[0])
        timely = [row for row in rows if not row["late"] and (fixture is None or counts_for(row, fixture))]
        chosen = timely[-1] if timely else rows[-1]
        output.append(({**chosen, "counts": bool(timely)}, appeared.get(slot), rows))
    return output


def record_rows(snapshot: LedgerSnapshot) -> list[dict]:
    """The status that counts for each player and game, newest game first, with whether he appeared."""
    output = []
    for status, box, stored in _last_before_tipoff(snapshot):
        output.append({
            **status, "matchup": f"{status['away_team_id']} @ {status['home_team_id']}",
            "clicked": "Yes" if status["clicked"] else "", "late": "Yes" if status["late"] else "No",
            "revisions": len(stored), "newest_status": stored[-1]["status"],
            "newest_late": "Yes" if stored[-1]["late"] else "No", "appeared": "" if box is None else "Yes" if box["appeared"] else "No",
            "minutes": box["minutes"] if box else None, "used_in_evaluation": "Yes" if status["counts"] else "No",
        })
    order = {group: place for place, group in enumerate(GROUPS)}
    output.sort(key=lambda row: (row["side"], order[row["player_group"]], row["athlete_name"]))
    return sorted(output, key=lambda row: (row["game_date"], row["fixture_id"]), reverse=True)


def evaluation_rows(snapshot: LedgerSnapshot, *, as_of: datetime) -> list[dict]:
    """How often the players marked Uncertain, and players back from a long absence, really played.

    One player counts once per game, with his last status stored before tipoff. Below 50 settled players the row gives
    counts only.
    """
    statuses = _last_before_tipoff(snapshot)
    output = []
    for title, group, wanted in EVALUATION_ROWS:
        members = [(status, box) for status, box, _ in statuses if status["counts"] and status["status"] in wanted
                   and status["player_group"] == group and not status.get("returned_on")]
        settled = [box for _, box in members if box is not None]
        played = sum(box["appeared"] for box in settled)
        enough = len(settled) >= MIN_PLAYERS
        low, high = wilson_interval(played, len(settled)) if enough else (None, None)
        output.append({
            "row": title, "players": len(members), "waiting": len(members) - len(settled), "settled": len(settled),
            "played": played, "did_not_play": len(settled) - played,
            "played_share": played / len(settled) if enough else None, "share_low95": low, "share_high95": high,
            "note": "" if enough else f"No conclusion below {MIN_PLAYERS} players ({len(settled)} so far)",
            "as_of_utc": utc_text(as_of),
        })
    return output
