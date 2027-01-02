"""The injury report beside my listed players: what would change, what stays, and what only I can say.

Nothing here draws or saves. ``compare`` gives a ``Preview``; only what stands in it is ever saved, and only for a team that
has submitted its report and has no open question. The rules:

- Out is Out, Doubtful and Questionable are Uncertain, Probable and Available are Available. A listed player whom a
  submitted report does not name is proposed as Available, with a mark when he had another status.
- A name counts when it fits exactly one listed player of that team, without accents, capitals, hyphens and suffixes. Any
  other name that could be a listed player is asked. So is a listed player who is named for another team, or in words
  that could not be read: silence about him proves nothing.
- A status of mine that is later than the report stays, and so does one that I set after the last report when this one
  says the same as before. I can take the report's with one click.
- Long absences and players on the Roster changes tab are compared and never changed.
"""

import difflib
import hashlib
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime

from nba_win_estimator import app_inputs, injury_report, player_status
from nba_win_estimator.app.finder import Found, plain
from nba_win_estimator.current_data import utc_datetime
from nba_win_estimator.injury_report import (
    EMPTY,
    SUBMITTED,
    WAITING,
    Report,
    Row,
    Team,
)
from nba_win_estimator.player_status import (
    AVAILABLE,
    LONG_ABSENCE,
    OUT,
    SIDES,
    STATUSES,
    UNCERTAIN,
)
from nba_win_estimator.report_store import Taken

STATUS_OF = {injury_report.OUT: OUT, injury_report.DOUBTFUL: UNCERTAIN, injury_report.QUESTIONABLE: UNCERTAIN,
             injury_report.PROBABLE: AVAILABLE, injury_report.AVAILABLE: AVAILABLE}
NOT_NAMED = "not named"
ABSENT, NO_GAME, LOOKED, OPEN = "absent", "no_game", "looked", "open"
CHANGE, DECIDE, ASK, SAME, COMPARED = "change", "decide", "ask", "same", "compared"
ORDER = (CHANGE, DECIDE, ASK, COMPARED, SAME)
MINE, THEIRS, NOBODY = "mine", "report", "nobody"
NEAR = 0.86  # From this likeness a name may be a listed player spelled in another way, so it is asked.
SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}


@dataclass(frozen=True, slots=True)
class Question:
    """Something only I can answer. ``default`` is None while the team waits for the answer."""

    key: str
    team: str
    text: str
    options: tuple[tuple[str, str], ...]  # Value and label.
    default: str | None = None


@dataclass(frozen=True, slots=True)
class Line:
    """One listed player."""

    found: Found
    kind: str
    word: str  # What the report says, or ``NOT_NAMED``.
    reason: str
    proposal: str  # The status after the button.
    note: str = ""
    fresh: bool = True  # Not already said by the last report I took over.
    hand: bool = False  # The proposal is a status of mine that differs from the report.

    @property
    def now(self) -> str:
        return self.found.player["status"]


@dataclass(frozen=True, slots=True)
class Side:
    """One team of tonight."""

    fixture_id: str
    side: str
    team: str
    game: str
    state: str
    checked: bool  # Saved as checked before.
    ready: bool = False
    text: str = ""  # Why it is not ready.


@dataclass(frozen=True, slots=True)
class Preview:
    report: Report
    lines: tuple[Line, ...] = ()
    sides: tuple[Side, ...] = ()
    questions: tuple[Question, ...] = ()
    unlisted: tuple[tuple[str, Row], ...] = ()
    body: Mapping = field(default_factory=dict)  # What is stored beside the statuses.
    digest: str = ""  # Changes with everything the button would do.

    @property
    def shown(self) -> tuple[Line, ...]:
        """What changes first, then what waits for me; after the first report only what is new."""
        place = {(one.fixture_id, one.side): number for number, one in enumerate(self.sides)}
        return tuple(sorted((line for line in self.lines if line.fresh or line.kind in (CHANGE, DECIDE, ASK)), key=lambda line: (
            ORDER.index(line.kind), not line.note, place[line.found.fixture_id, line.found.side])))

    @property
    def ready(self) -> tuple[Side, ...]:
        return tuple(one for one in self.sides if one.ready)

    @property
    def pending(self) -> dict[str, str]:
        """The statuses to save, by ``Found.key``: every player of each team that changes or was not checked."""
        ready = {(one.fixture_id, one.side): one for one in self.ready}
        by_side: dict[tuple[str, str], list[Line]] = {}
        for line in self.lines:
            by_side.setdefault((line.found.fixture_id, line.found.side), []).append(line)
        return {line.found.key: line.proposal for name, lines in by_side.items() if name in ready and (
            not ready[name].checked or any(line.proposal != line.now for line in lines)) for line in lines}

    @property
    def changes(self) -> int:
        ready = {(one.fixture_id, one.side) for one in self.ready}
        return sum(line.proposal != line.now for line in self.lines if (line.found.fixture_id, line.found.side) in ready)


# --- Names ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Name:
    first: str
    last: str
    suffix: str

    @property
    def base(self) -> str:
        return self.first + self.last


def _squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", plain(text))


def name_of(text: str) -> Name:
    """A name of either form, "Last, First" or "First Last", in the letters that are compared."""
    last, comma, first = text.partition(",")
    if not comma:
        first, _, last = text.strip().partition(" ")
    words, suffix = plain(f"{last}").split(), ""
    given = plain(first).split()
    for part in (words, given):
        if len(part) > 1 and part[-1] in SUFFIXES:
            suffix = part.pop()
    fused = re.fullmatch(r"(.{3,}?)(jr|sr|iii|ii|iv)\.?", "".join(words)) if comma and len(words) == 1 and re.search(
        r"[a-z](Jr|Sr|II|III|IV)\.?\s*$", last) else None
    if fused:  # "JacksonJr.": the space was lost.
        words, suffix = [fused[1]], fused[2]
    return Name(_squash(" ".join(given)), _squash(" ".join(words)), suffix)


def _fits(row: Name, members: Mapping[str, Name]) -> tuple[list[str], bool]:
    """The listed players with this name, and whether that is clear."""
    same = [key for key, name in members.items() if name.base == row.base]
    exact = [key for key in same if members[key].suffix == row.suffix]
    if len(exact) == 1 and (row.suffix or len(same) == 1):
        return exact, True
    return same, len(same) == 1 and not (row.suffix and members[same[0]].suffix)


def _could_be(row: Name, members: Mapping[str, Name]) -> list[str]:
    """Listed players of that team whom the name may mean all the same: a short first name, another spelling or order."""
    return [key for key, name in members.items() if name.last and (
        name.last == row.last or (row.last.endswith(name.last) or name.last.endswith(row.last)) and min(len(name.last), len(row.last)) > 2
        or sorted(name.base) == sorted(row.base) or difflib.SequenceMatcher(None, name.base, row.base).ratio() >= NEAR)]


@dataclass(slots=True)
class _Matched:
    rows: dict[str, list[Row]] = field(default_factory=dict)  # By player key.
    unlisted: list[Row] = field(default_factory=list)
    questions: list[Question] = field(default_factory=list)
    open: set[str] = field(default_factory=set)  # Players whom an unanswered name may mean.
    names: dict[str, dict] = field(default_factory=dict)  # Answers about names, to be kept.


def _match(part: Team, members: Sequence[Found], answers: Mapping[str, str], remembered: Mapping[str, Mapping]) -> _Matched:
    result = _Matched()
    names = {player_status.player_key(one.player): name_of(one.player["athlete_name"]) for one in members}
    shown = {player_status.player_key(one.player): one.player["athlete_name"] for one in members}
    waiting: list[tuple[Row, list[str]]] = []
    for row in part.rows:
        for text in filter(None, (row.name, row.longer)):
            keys, clear = _fits(name_of(text), names)
            if clear:
                result.rows.setdefault(keys[0], []).append(row)
                break
            if keys:
                waiting.append((row, keys))
                break
        else:
            waiting.append((row, []))
    for row, keys in waiting:
        free = {key: name for key, name in names.items() if key not in result.rows}
        could = keys or list(dict.fromkeys(key for text in filter(None, (row.name, row.longer)) for key in _could_be(name_of(text), free)))
        if not could:
            result.unlisted.append(row)
            continue
        name, before = f"{part.team}|{row.name}", remembered.get(f"{part.team}|{row.name}") or {}
        answer = answers.get(f"name|{name}") or (before.get("is") if sorted(could) == before.get("of") else None)
        if answer not in (*could, NOBODY):
            answer = None
        result.questions.append(Question(f"name|{name}", part.team, f"The report says **{row.name}** ({row.status}). Who is that?",
                                         (*((key, shown[key]) for key in could), (NOBODY, "None of them")), answer))
        if answer is None:
            result.open.update(could)
            continue
        result.names[name] = {"is": answer, "of": sorted(could)}
        if answer == NOBODY:
            result.unlisted.append(row)
        else:
            result.rows.setdefault(answer, []).append(row)
    return result


def _mentioned(name: Name, rest: str) -> bool:
    """Whether words that belong to no row may be about him."""
    letters = re.sub(r"[^a-z0-9,\n]", "", "\n".join(map(plain, rest.split("\n"))))
    return len(name.last) > 1 and (f"{name.last}," in letters or any(
        name.last + part + "," in letters for part in SUFFIXES) or name.base in letters or name.last + name.first in letters)


# --- The comparison ---------------------------------------------------------------------------------------------


def _moment(value: object) -> datetime | None:
    try:
        return utc_datetime(str(value))
    except ValueError:
        return None


def _mine(one: Found, row: Mapping, before: Mapping | None) -> bool:
    """Whether the status now is one that I saved myself, and not one that a report has set. A status I left as it was
    proposed counts too: I had looked at the team, and a saved row does not tell the two apart."""
    if not row.get(f"{one.side}_checked"):
        return False
    held = app_inputs.side_players(row, one.side)
    if held and player_status.same_player(one.player, held) is None:
        return False  # Listed since then.
    return before is None or before["status"] != one.player["status"] or before["hand"]


def _elsewhere(name: Name, team: str, report: Report) -> str:
    """Another team for which the report names him."""
    for game in report.games:
        for other in game.teams.values():
            if other.team != team and any(name_of(text).base == name.base for row in other.rows for text in filter(None, (row.name, row.longer))):
                return other.team
    return ""


def compare(report: Report, day: date, games: Iterable[Mapping], people: Sequence[Found], saved: Mapping[str, Mapping], *,
            before: Sequence[Taken] = (), season: Iterable[Mapping] = (), answers: Mapping[str, str] | None = None) -> Preview:
    """``games`` are those of the date that have not begun, ``people`` their listed players with the status each has now,
    ``before`` every report taken over so far, oldest first."""
    answers = answers or {}
    last = next((one for one in reversed(before) if one.day == day.isoformat()), None)
    remembered = {name: answer for one in before for name, answer in one.body.get("names", {}).items()}
    latest_team = {str(row["athlete_id"]): (str(row["team_id"]), str(row.get("last_played") or "")) for row in season if row.get("athlete_id")}
    lines, sides, questions, unlisted, names, stored_rows = [], [], [], [], {}, []
    for game in games:
        identifier, pair = game["fixture_id"], f"{game['away_team_id']} @ {game['home_team_id']}"
        found = report.game(day, game["away_team_id"], game["home_team_id"])
        row = saved.get(identifier) or {}
        for side in reversed(SIDES):  # The away team first, as in the report.
            team = game[f"{side}_team_id"]
            members = [one for one in people if (one.fixture_id, one.side) == (identifier, side)]
            part = found.teams.get(team) if found else None
            state = NO_GAME if found is None else ABSENT if part is None else part.state
            checked = bool(row.get(f"{side}_checked"))
            if state in (ABSENT, EMPTY) and members and answers.get(f"looked|{identifier}|{side}") == LOOKED:
                part, state = Team(team, SUBMITTED), LOOKED
            if not members or state not in (SUBMITTED, LOOKED):
                sides.append(Side(identifier, side, team, pair, state, checked, text=_why(state, checked, bool(members))))
                if part is not None:
                    stored_rows += [_stored(team, one, "") for one in part.rows]
                continue
            matched = _match(part, members, answers, remembered)
            mine, asked = [], list(matched.questions)
            names |= matched.names
            unlisted += [(team, one) for one in matched.unlisted]
            stored_rows += [_stored(team, one, "") for one in matched.unlisted]
            stored_rows += [_stored(team, one, key) for key, rows in matched.rows.items() for one in rows]
            for one in members:
                line, question = _line(one, row, report, part, matched, last, state, latest_team, answers)
                mine.append(line)
                asked += [question] if question else []
            if row.get(f"{side}_missing") and not checked:
                asked.append(Question(f"flag|{identifier}|{side}", team, f"You typed the flag **{row[f'{side}_missing']}** for {team} without names.",
                                      ((MINE, "Keep my flag"), (THEIRS, "Use the report")), MINE))
            waits = any(question.default is None and answers.get(question.key) not in dict(question.options) for question in asked)
            kept = any(question.key.startswith("flag|") and answers.get(question.key, MINE) != THEIRS for question in asked)
            lines += mine
            questions += asked
            sides.append(Side(identifier, side, team, pair, state, checked, not (waits or kept),
                              "waits for your answer" if waits else "keeps the flag you typed" if kept else ""))
    body = _body(sides, lines, stored_rows, names, last)
    shown = [[line.found.key, line.now, line.proposal, line.kind, line.word, line.reason] for line in lines]
    digest = hashlib.sha256(repr((report.at.isoformat(), shown, [(one.team, one.state, one.ready, one.checked) for one in sides], [
        (game["fixture_id"], sorted((name, repr(value)) for name, value in (saved.get(game["fixture_id"]) or {}).items())) for game in games],
        sorted(answers.items()))).encode()).hexdigest()[:16]
    return Preview(report, tuple(lines), tuple(sides), tuple(questions), tuple(unlisted), body, digest)


def _why(state: str, checked: bool, listed: bool) -> str:
    stays = "Its saved statuses stay." if checked else "It stays not checked."
    if not listed:
        return f"has no list of players here. {stays}"
    return {WAITING: f"has not submitted its report yet. {stays}", NO_GAME: f"is not in this report. {stays}",
            ABSENT: f"is not named in this report. {stays}", EMPTY: f"is there without any player. {stays}"}[state]


def _stored(team: str, row: Row, key: str) -> dict:
    return {"team": team, "name": row.name, "status": row.status, "reason": row.reason, "athlete": key}


def _line(one: Found, row: Mapping, report: Report, part: Team, matched: _Matched, last: Taken | None, state: str,
          latest_team: Mapping[str, tuple[str, str]], answers: Mapping[str, str]) -> tuple[Line, Question | None]:
    player, now, key, name = one.player, one.player["status"], player_status.player_key(one.player), name_of(one.player["athlete_name"])
    rows = matched.rows.get(key, [])
    words = {STATUS_OF[item.status] for item in rows}
    entry = rows[0] if rows else None
    word, reason = (entry.status, entry.reason) if entry else (NOT_NAMED, "")
    said = STATUS_OF[entry.status] if entry else AVAILABLE
    # What the last report said about him, while his team was complete in it.
    known = last is not None and last.body["teams"].get(one.team) in (SUBMITTED, LOOKED)
    old = next(((item["status"], item["reason"]) for item in last.body["rows"] if item["team"] == one.team and item["athlete"] == key),
               (NOT_NAMED, "")) if known else None
    fresh, before = old != (word, reason), last.body["players"].get(one.key) if last else None
    if player.get("roster_status") or player["player_group"] == LONG_ABSENCE:
        return Line(one, COMPARED, word, reason, now, _compared(player, now, said, entry), fresh), None
    if key in matched.open:
        return Line(one, ASK, "?", "", now, "A name in the report may be his: answer below", True), None
    doubt = ""
    if len(words) > 1:
        doubt = f"The report names **{player['athlete_name']}** twice with different statuses."
    elif entry is None and _mentioned(name, part.rest):
        doubt = f"The report names **{player['athlete_name']}** in words this page cannot read."
    elif entry is None and (other := _elsewhere(name, one.team, report)):
        doubt = f"The report names **{player['athlete_name']}** for {other}, and your list has him at {one.team}. A trade belongs on the Roster changes tab."
    elif entry is None and key in latest_team and latest_team[key][0] != one.team:
        doubt = (f"The report does not name **{player['athlete_name']}** for {one.team}. He last played for {latest_team[key][0]}. "
                 "A trade belongs on the Roster changes tab.")
    if doubt:
        question = Question(f"status|{one.key}", one.team, f"{doubt} Which status is right?", tuple((status, status) for status in STATUSES))
        answer = answers.get(question.key)
        answer = answer if answer in STATUSES else None
        return Line(one, ASK if answer is None else CHANGE if answer != now else SAME, "?" if len(words) > 1 or entry is None else word, reason,
                    answer or now, "Needs your answer below" if answer is None else "Your answer", True, answer is not None), question
    if now == said:
        return Line(one, SAME, word, reason, now, "", fresh), None
    note = ""
    if _mine(one, row, before):
        set_at = _moment(row.get("saved_at_utc"))
        later = set_at is None or set_at > report.at
        if not fresh and before is not None and before["hand"] and before["status"] == now:
            return Line(one, SAME, word, reason, now, "Yours, as you decided before", False, True), None
        if later or not fresh:
            question = Question(f"keep|{report.at.isoformat()}|{one.key}", one.team, f"**{player['athlete_name']}**: yours is {now}, the report says "
                                f"{word}{f' ({said})' if word != said else ''}.", ((MINE, f"Keep {now}"), (THEIRS, f"Take {said}")), MINE)
            keep = answers.get(question.key, MINE) != THEIRS
            return Line(one, DECIDE, word, reason, now if keep else said, "Yours is later than this report and stays" if later else
                        "Yours is later than the last report, which said the same", True, keep), question
        note = "Yours is older than this report. "
    if entry is None:
        missed = player_status.missed_last(player)
        note += (f"Out until now after {missed} missed games. " if player_status.preselected(player) and now == OUT else "") + \
            "The report only lists who is not fully available"
    return Line(one, CHANGE, word, reason, said, note.strip().rstrip("."), fresh), None


def _compared(player: Mapping, now: str, said: str, entry: Row | None) -> str:
    """What a long absence or a roster change looks like beside the report. It is changed by hand only."""
    what = str(player.get("roster") or "on the Roster changes tab") if player.get("roster_status") else "long absence"
    if now == said:
        return what[:1].upper() + what[1:]
    if entry is None:
        return f"{what[:1].upper()}{what[1:]}, not changed here. The report does not name him: is he back?"
    return f"{what[:1].upper()}{what[1:]}, not changed here. It differs from the report"


def _body(sides: Sequence[Side], lines: Sequence[Line], rows: Sequence[Mapping], names: Mapping[str, Mapping], last: Taken | None) -> dict:
    ready = {(one.fixture_id, one.side) for one in sides if one.ready}
    players = {line.found.key: {"status": line.proposal, "hand": line.hand} for line in lines if (line.found.fixture_id, line.found.side) in ready}
    return {"teams": {one.team: one.state if one.ready or one.state not in (SUBMITTED, LOOKED) else OPEN for one in sides},
            "rows": list(rows), "players": {**(dict(last.body["players"]) if last else {}), **players}, "names": dict(names)}
