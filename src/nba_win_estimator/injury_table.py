"""Read the table of the injury report by the place of every word on the page. No network, no Streamlit.

The heading gives the left edge of the seven columns, so a word is a name, a status or a reason because of where it stands
and not because of how it looks. A cell of several lines stands evenly above and below the height of its row. That decides
which reason belongs to whom: a reason of two lines has its first line above the player.

Every word has to find its place. A name without a status, a status without a name or a word outside the columns refuses
the whole report. Only a line of a reason may stay without a row: it is left out of the reasons and kept in ``Team.rest``.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import cache

from .injury_report import (
    EMPTY,
    SUBMITTED,
    UNKNOWN,
    WAITING,
    WORDS,
    Game,
    Report,
    ReportError,
    Row,
    Team,
    check_games,
    check_pages,
    clean,
    is_name,
    join_lines,
    not_yet,
    one_line,
    reason_text,
    stamp_of,
    team_code,
    without_frame,
)
from .teams import TEAM_IDS

DAY, TIME, GAME, TEAM, NAME, STATUS, REASON = range(7)
LABELS = ("gamedate", "gametime", "matchup", "team", "playername", "currentstatus", "reason")
EDGE = 3.0  # A cell may begin so far left of its heading.
SAME = 2.0  # Words of one line differ less in height. Two lines of one cell are 14 apart, two lines of two cells 7 or more.
CENTRE = 1.5  # So far the middle of a cell may be from the height of its row.
MOST_LINES = 6


@dataclass(frozen=True, slots=True)
class Word:
    """``y`` grows downwards."""

    x: float
    y: float
    text: str


@dataclass(frozen=True, slots=True)
class Line:
    y: float
    words: tuple[Word, ...]

    @property
    def text(self) -> str:
        return join_words([word.text for word in self.words])


@dataclass(slots=True)
class _Row:
    name: str
    status: str
    reason: str = ""


@dataclass(slots=True)
class _Part:
    rows: list[_Row] = field(default_factory=list)
    waiting: bool = False
    rest: list[str] = field(default_factory=list)


def take(page: object) -> list[Word]:
    """The words of a page of pypdf with their places, in the order in which the file was written."""
    found: list[Word] = []

    def visit(text: str, matrix: Sequence[float], place: Sequence[float], *_: object) -> None:
        text = clean(text).strip()
        if text:
            if "\n" in text:
                raise ReportError(UNKNOWN)  # Only the first of these lines would have a place.
            x, y = float(place[4]), float(place[5])
            found.append(Word(x * matrix[0] + y * matrix[2] + matrix[4], -(x * matrix[1] + y * matrix[3] + matrix[5]), text))
    page.extract_text(visitor_text=visit)
    return found


def as_written(words: Sequence[Word]) -> str:
    """The plain text: the words in the order of the file, with a new line where the height changes."""
    lines: list[list[Word]] = []
    for word in words:
        if lines and abs(word.y - lines[-1][-1].y) <= SAME:
            lines[-1].append(word)
        else:
            lines.append([word])
    return "\n".join(join_words([word.text for word in line]) for line in lines)


def join_words(words: Sequence[str]) -> str:
    """Words of one line. After the hyphen of a compound no space belongs: "Half-", "Time"."""
    joined = ""
    for word in words:
        joined += ("" if not joined or re.search(r"\w-$", joined) else " ") + word
    return one_line(joined)


def _lines(words: Sequence[Word]) -> list[Line]:
    groups: list[list[Word]] = []
    for word in sorted(words, key=lambda one: one.y):
        if groups and word.y - groups[-1][0].y <= SAME:
            groups[-1].append(word)
        else:
            groups.append([word])
    return [Line(group[0].y, tuple(sorted(group, key=lambda one: one.x))) for group in groups]


def _heading(line: Line) -> tuple[float, ...] | None:
    """The left edges of the columns, when this line is the heading of the table."""
    if re.sub(r"\s", "", line.text).casefold() != "".join(LABELS):
        return None
    edges, held = [], ""
    for word in line.words:
        if not held:
            edges.append(word.x)
        held += re.sub(r"\s", "", word.text).casefold()
        if held == LABELS[len(edges) - 1]:
            held = ""
        elif not LABELS[len(edges) - 1].startswith(held):
            raise ReportError(UNKNOWN)
    return tuple(edges) if len(edges) == len(LABELS) and not held else None


def blocks(heights: Sequence[float], rows: Sequence[float]) -> list[tuple[int, int] | None]:
    """For each row the lines of its cell, as a range of ``heights``; None where it is missing or not certain.

    The lines of a cell stand one under the other, evenly around the height of the row, and no other row is between them.
    Of all ways to share the lines out, the one that serves most rows and leaves fewest lines over counts. Where two such
    ways differ, the row has none."""

    def fits(row: int, first: int, end: int) -> bool:
        cell = heights[first:end]
        gaps = [low - high for high, low in zip(cell, cell[1:], strict=False)]
        return (abs((cell[0] + cell[-1]) / 2 - rows[row]) <= CENTRE and (not gaps or max(gaps) - min(gaps) <= CENTRE)
                and not any(cell[0] <= other <= cell[-1] for place, other in enumerate(rows) if place != row))

    @cache
    def best(row: int, start: int) -> tuple[int, int, frozenset]:
        if row == len(rows):
            return 0, len(heights) - start, frozenset([()])
        missing, over, ways = best(row + 1, start)
        found = [(missing + 1, over, frozenset((None, *way) for way in ways))]
        for first in range(start, len(heights)):
            if heights[first] > rows[row] + CENTRE:
                break
            for end in range(first + 1, min(first + MOST_LINES, len(heights)) + 1):
                if fits(row, first, end):
                    missing, over, ways = best(row + 1, end)
                    found.append((missing, over + first - start, frozenset(((first, end), *way) for way in ways)))
        least = min(one[:2] for one in found)
        return *least, frozenset(sorted((way for one in found if one[:2] == least for way in one[2]), key=repr)[:50])

    ways = best(0, 0)[2]
    return [next(iter(seen)) if len(seen := {way[row] for way in ways}) == 1 else None for row in range(len(rows))]


def _teams(lines: Sequence[Line]) -> list[tuple[float, str]]:
    """The names of the teams, each at the height of its first row. A long one may break."""
    found, start = [], 0
    while start < len(lines):
        for end in range(start + 1, min(start + 3, len(lines)) + 1):
            if code := team_code(" ".join(line.text for line in lines[start:end])):
                found.append(((lines[start].y + lines[end - 1].y) / 2, code))
                start = end
                break
        else:
            raise ReportError(UNKNOWN)
    return found


def _date(text: str) -> date:
    try:
        return datetime.strptime(text, "%m/%d/%Y").date()
    except ValueError:
        raise ReportError(UNKNOWN) from None


def _pair(text: str) -> tuple[str, str]:
    found = re.fullmatch(r"([A-Z]{3})\s*@\s*([A-Z]{3})", text)
    if not found or not {*found.groups()} <= TEAM_IDS or found[1] == found[2]:
        raise ReportError(UNKNOWN)
    return found[1], found[2]


class _Table:
    """The table while it is read from top to bottom. A team can go on on the next page without its name."""

    def __init__(self) -> None:
        self.day: date | None = None
        self.pair: tuple[str, str] | None = None
        self.team = ""
        self.parts: dict[tuple[date, str, str], dict[str, _Part]] = {}
        self.last: _Row | None = None  # The row at the very end of the page before, when its reason may go on.

    @property
    def part(self) -> _Part:
        if self.day is None or self.pair is None or not self.team:
            raise ReportError(UNKNOWN)
        return self.parts[(self.day, *self.pair)][self.team]

    def put(self, kind: int, value: object) -> None:
        if kind == DAY:
            self.day, self.pair, self.team = value, None, ""
        elif kind == TIME:
            self.pair, self.team = None, ""
        elif kind == GAME:
            if self.day is None:
                raise ReportError(UNKNOWN)
            self.pair, self.team = value, ""
            self.parts.setdefault((self.day, *value), {})
        elif kind == TEAM:
            if self.day is None or self.pair is None or value not in self.pair:
                raise ReportError(UNKNOWN)
            self.team = value
            self.parts[(self.day, *self.pair)].setdefault(value, _Part())
        elif kind == NAME:
            self.part.rows.append(value)
        else:
            self.part.waiting = True

    def page(self, columns: Sequence[Sequence[Line]]) -> None:
        for line in columns[TIME]:
            if not re.fullmatch(r"\d{1,2}:\d{2}\s*(?:[AP]M\s*)?\(\s*ET\s*\)", line.text):
                raise ReportError(UNKNOWN)
        rows = [_Row("", line.text) for line in columns[STATUS]]
        heights = [line.y for line in columns[STATUS]]
        names = blocks([line.y for line in columns[NAME]], heights)
        if any(row.status not in WORDS for row in rows) or None in names or sum(end - first for first, end in names) != len(columns[NAME]):
            raise ReportError(UNKNOWN)
        for row, (first, end) in zip(rows, names, strict=True):
            row.name = join_lines([line.text for line in columns[NAME][first:end]])
            if not is_name(row.name):
                raise ReportError(UNKNOWN)
        waits = [line for line in columns[REASON] if not_yet(line.text)]
        reasons = [line for line in columns[REASON] if not not_yet(line.text)]
        events = sorted([*((line.y, DAY, _date(line.text)) for line in columns[DAY]), *((line.y, TIME, None) for line in columns[TIME]),
                         *((line.y, GAME, _pair(line.text)) for line in columns[GAME]), *((y, TEAM, code) for y, code in _teams(columns[TEAM])),
                         *((y, NAME, row) for y, row in zip(heights, rows, strict=True)), *((line.y, REASON, None) for line in waits)],
                        key=lambda event: event[0])
        level, place, ordered = float("-inf"), 0, []
        for event in events:  # What stands at one height is read from left to right.
            if event[0] - level > SAME:
                level, place = event[0], place + 1
            ordered.append((place, event[1], event))
        # A reason that goes on from the page before stands over everything else on this one.
        used = blocks([line.y for line in reasons], heights)
        taken = {number for cell in used if cell for number in range(*cell)}
        top = ordered[0][2][0] - SAME if ordered else float("-inf")
        above = [number for number, line in enumerate(reasons) if number not in taken and line.y < top]
        if above and self.last is not None:
            self.last.reason = join_lines([self.last.reason, *(reasons[number].text for number in above)])
            taken.update(above)
        over = [line for number, line in enumerate(reasons) if number not in taken]
        for row, cell in zip(rows, used, strict=True):
            row.reason = join_lines([line.text for line in reasons[slice(*cell)]]) if cell else ""
        for _, kind, (height, _, value) in sorted(ordered, key=lambda one: one[:2]):
            while over and over[0].y < height - SAME:
                self._keep(over.pop(0))
            self.put(kind, value)
        unclear = bool(over) and bool(heights) and over[-1].y > heights[-1]
        while over:
            self._keep(over.pop(0))
        ended = bool(ordered) and ordered[-1][1] == NAME
        self.last = rows[-1] if ended and rows[-1].reason and not unclear else None

    def _keep(self, line: Line) -> None:
        self.part.rest.append(line.text)


def read_table(pages: Sequence[Sequence[Word]]) -> Report:
    """The report behind the words of its pages. ``ReportError`` says in one sentence why it cannot be used."""
    lined = [_lines(words) for words in pages]
    text = "\n".join(line.text for lines in lined for line in lines)
    at, count = stamp_of(text), check_pages(text)
    edges: tuple[float, ...] | None = None
    table = _Table()
    for lines in lined:
        columns: list[list[Line]] = [[] for _ in LABELS]
        for line in lines:
            if not without_frame(line.text):
                continue  # The title and the number of the page.
            if here := _heading(line):
                if edges and any(abs(one - other) > SAME for one, other in zip(edges, here, strict=True)):
                    raise ReportError(UNKNOWN)
                edges = here
                continue
            if edges is None:
                raise ReportError(UNKNOWN)
            cells: dict[int, list[Word]] = {}
            for word in line.words:
                column = sum(word.x >= edge - EDGE for edge in edges) - 1
                if column < 0:
                    raise ReportError(UNKNOWN)
                cells.setdefault(column, []).append(word)
            for column, words in cells.items():
                columns[column].append(Line(line.y, tuple(words)))
        table.page(columns)
    games = tuple(Game(day, away, home, {name: _team(name, part) for name, part in teams.items()}) for (day, away, home), teams in table.parts.items())
    check_games(games)
    return Report(at, count, games)


def _team(name: str, part: _Part) -> Team:
    state = WAITING if part.waiting else SUBMITTED if part.rows else EMPTY
    return Team(name, state, tuple(Row(row.name, row.status, reason_text(row.reason)) for row in part.rows), "\n".join(part.rest))
