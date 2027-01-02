"""Read the NBA's injury report from a PDF that I saved or from its pasted text. No network, no Streamlit.

The report is a table over several pages: game date, game time, matchup, team, player, status, reason. The first three and
the team are printed once for all their rows. A cell can break over two lines, and the spaces between words can be lost
on the way out of a PDF, so nothing here relies on them. A PDF is read by the place of its words (``injury_table``), and
its plain text, in the order in which the file was written, has to say the same. Pasted text has no places: a reason is
then shown only where its player is clear.

A wrong status is worse than none. Whatever does not look as expected is refused with one sentence: another layout, a page
that is missing, two reports in one text. Text that belongs to no row is kept in ``Team.rest``, so that the comparison can
see when it names a listed player.
"""

import io
import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from .current_data import LEAGUE_ZONE
from .teams import TEAM_IDS

OUT, DOUBTFUL, QUESTIONABLE, PROBABLE, AVAILABLE = "Out", "Doubtful", "Questionable", "Probable", "Available"
WORDS = (OUT, DOUBTFUL, QUESTIONABLE, PROBABLE, AVAILABLE)
MOST_BYTES, MOST_PAGES, MOST_LETTERS = 5_000_000, 40, 400_000
AHEAD = timedelta(minutes=5)  # A clock may differ a little; a report of the future is a mistake.
SUBMITTED, WAITING, EMPTY = "submitted", "waiting", "empty"  # EMPTY: the team is there without a player and without a word why.

TEAM_NAMES = {
    "ATL": ("Atlanta Hawks",), "BOS": ("Boston Celtics",), "BKN": ("Brooklyn Nets",), "CHA": ("Charlotte Hornets",),
    "CHI": ("Chicago Bulls",), "CLE": ("Cleveland Cavaliers",), "DAL": ("Dallas Mavericks",), "DEN": ("Denver Nuggets",),
    "DET": ("Detroit Pistons",), "GSW": ("Golden State Warriors",), "HOU": ("Houston Rockets",), "IND": ("Indiana Pacers",),
    "LAC": ("LA Clippers", "Los Angeles Clippers"), "LAL": ("Los Angeles Lakers", "LA Lakers"), "MEM": ("Memphis Grizzlies",),
    "MIA": ("Miami Heat",), "MIL": ("Milwaukee Bucks",), "MIN": ("Minnesota Timberwolves",), "NOP": ("New Orleans Pelicans",),
    "NYK": ("New York Knicks",), "OKC": ("Oklahoma City Thunder",), "ORL": ("Orlando Magic",), "PHI": ("Philadelphia 76ers",),
    "PHX": ("Phoenix Suns",), "POR": ("Portland Trail Blazers",), "SAC": ("Sacramento Kings",), "SAS": ("San Antonio Spurs",),
    "TOR": ("Toronto Raptors",), "UTA": ("Utah Jazz",), "WAS": ("Washington Wizards",),
}


class ReportError(ValueError):
    """The report is not used; the text says why in plain words. Nothing was saved."""


class NoReader(ReportError):
    """The package that reads a PDF is not installed."""


@dataclass(frozen=True, slots=True)
class Row:
    """One player as the report names him: "Last, First". ``longer`` is the same name with the line above it, for a family
    name that broke over two lines. It counts only when it fits a listed player."""

    name: str
    status: str
    reason: str = ""
    longer: str = ""


@dataclass(frozen=True, slots=True)
class Team:
    team: str
    state: str
    rows: tuple[Row, ...] = ()
    rest: str = ""  # Every word of this team that is not a name with a status: the reasons, and what could not be read.


@dataclass(frozen=True, slots=True)
class Game:
    day: date
    away: str
    home: str
    teams: dict[str, Team] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Report:
    at: datetime  # The time printed on the report, in UTC.
    pages: int
    games: tuple[Game, ...]

    @property
    def day(self) -> date:
        """The Eastern date on which it was published."""
        return self.at.astimezone(LEAGUE_ZONE).date()

    def game(self, day: date, away: str, home: str) -> Game | None:
        return next((one for one in self.games if (one.day, one.away, one.home) == (day, away, home)), None)


# --- The words of the page -------------------------------------------------------------------------------------


def _loose(words: str) -> str:
    """A pattern for these words with any space between them, also none and also a line break."""
    return r"\s*".join(map(re.escape, words.split()))


_STAMP = re.compile(r"Injury\s*Report\s*:\s*(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})\s*(\d{1,2}):(\d{2})\s*([AP])\.?\s*M\.?", re.IGNORECASE)
_PAGE = re.compile(r"Page\s*(\d{1,3})\s*of\s*(\d{1,2})(?!\d)", re.IGNORECASE)
_HEADING = re.compile(_loose("Game Date Game Time Matchup Team Player Name Current Status Reason"), re.IGNORECASE)
_NOT_YET = re.compile(r"\s*".join("NOTYETSUBMITTED"), re.IGNORECASE)  # A space can also stand inside a word.
_NEARLY = re.compile(r"NOT\s*YET|SUBMIT", re.IGNORECASE)
_TEAMS = {re.sub(r"\s", "", name).casefold(): code for code, names in TEAM_NAMES.items() for name in names}
_ANCHOR = re.compile(
    r"(?P<date>(?<!\d)\d{1,2}/\d{1,2}/\d{4})|(?P<time>\d{1,2}:\d{2}\s*(?:[AP]M\s*)?\(\s*ET\s*\))"
    r"|(?P<game>(?<![A-Z])[A-Z]{3}\s*@\s*[A-Z]{3})|(?P<team>" + "|".join(
        _loose(name) for names in TEAM_NAMES.values() for name in names) + ")")
# A status is a word of its own, also where the spaces were lost: "JaysonOutInjury/Illness".
_STATUS = re.compile(rf"(?<![A-Z])(?<![A-Za-z]-)({'|'.join(WORDS)})(?![a-z'’])")
# The beginning of a reason. A line that begins like this is neither a name nor a status.
_BEGINS = re.compile(r"(?:Injury\s*/\s*Illness|(?:NBA\s*)?G\s*League|(?:League|Team)\s*Suspension|Not\s*With\s*Team|Personal\s*Reasons?|Rest|"
                     r"Coach['’]?s?\s*Decision|Concussion\s*Protocol|Health\s*and\s*Safety|Return\s*to\s*Competition|Reconditioning|"
                     r"Trade\s*Pending|Ineligible)(?![a-z])", re.IGNORECASE)
_NAME = re.compile(r"[^,:;/()\d]*[^\W\d_][^,:;/()\d]*,[^,:;/()\d]*[^\W\d_][^,:;/()\d]*")
_ONLY_SUFFIX = re.compile(r"\s*(?:Jr|Sr|II|III|IV|V)\.?\s*,", re.IGNORECASE)  # "Jr., Abe": the family name stands on the line above.
_DASHES = str.maketrans(dict.fromkeys("‐‑‒–—−", "-") | dict.fromkeys("\u00a0\u2007\u202f\t", " ") | {"\u200b": "", "\ufeff": "", "\u00ad": ""})
UNKNOWN = "The layout of this report is not the one this page knows, so nothing was read. Set the statuses by hand and say so to the maintainer"


def clean(text: str) -> str:
    text = unicodedata.normalize("NFKC", text.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n")).translate(_DASHES)
    return "\n".join(" ".join(line.split()) for line in text.split("\n"))


def one_line(text: str) -> str:
    return " ".join(text.split())


def is_name(text: str) -> bool:
    """Whether this is a whole name of the report, "Last, First"."""
    return bool(_NAME.fullmatch(text)) and not _ONLY_SUFFIX.match(text)


def not_yet(text: str) -> bool:
    return bool(_NOT_YET.search(text) or _NEARLY.search(text))


def team_code(text: str) -> str | None:
    return _TEAMS.get(re.sub(r"\s", "", text).casefold())


def without_frame(text: str) -> str:
    """The text without the title and the number of a page."""
    return _PAGE.sub("", _STAMP.sub("", text)).strip()


# --- Time and pages ---------------------------------------------------------------------------------------------


def stamp_of(text: str) -> datetime:
    """The printed time in UTC. In the hour that comes twice in autumn the earlier one counts: then a status that I set in
    between is the later one and stays."""
    found = {match.groups() for match in _STAMP.finditer(text)}
    if not found:
        raise ReportError("The line \"Injury Report\" with its date and time is missing. Copy the whole report, from the first line to the last")
    moments = set()
    for month, day, year, hour, minute, half in found:
        try:
            if not 1 <= int(hour) <= 12:
                raise ValueError
            local = datetime(int(year) + (2000 if len(year) == 2 else 0), int(month), int(day),
                             int(hour) % 12 + (12 if half.upper() == "P" else 0), int(minute), tzinfo=LEAGUE_ZONE, fold=0)
        except ValueError:
            raise ReportError("The date or time of the report cannot be read") from None
        moments.add(local.astimezone(UTC))
    if len(moments) > 1:
        raise ReportError("This text holds reports of different times. Use one report only")
    return moments.pop()


def check_pages(text: str) -> int:
    """Every page has to be there once: players of a missing page would look as if nobody had named them."""
    found = [(int(number), int(count)) for number, count in _PAGE.findall(text)]
    order = [number for number, _ in found]
    if not found:
        raise ReportError("The report has no page numbers here (\"Page 1 of 4\"), so nobody can tell whether all of it was read. "
                          "Copy all pages, or use the PDF file")
    counts = {count for _, count in found}
    if len(counts) > 1:
        raise ReportError("This text holds pages of different reports. Use one report only")
    count, numbers = counts.pop(), sorted(number for number, _ in found)
    if missing := sorted(set(range(1, count + 1)) - set(numbers)):
        raise ReportError(f"Page {', '.join(map(str, missing))} of {count} is missing. Copy all pages, or use the PDF file")
    if numbers != list(range(1, count + 1)):
        raise ReportError("A page of the report is there twice. Copy it once, from the first line to the last")
    if order != numbers:  # A team can go on on the next page without its name.
        raise ReportError("The pages of the report are not in their order. Copy them from the first to the last")
    return count


# --- The table --------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class _Entry:
    """A player while the text is read, or without ``name`` the words that stand before the first player of a team."""

    name: str = ""
    status: str = ""
    longer: str = ""
    beside: str = ""  # What follows the status on its line.
    below: list[str] = field(default_factory=list)  # The lines down to the next player. The last may belong to him.
    above: list[str] = field(default_factory=list)
    reason: str = ""


def _rows(text: str) -> list[_Entry]:
    """The players of one team, each with every word down to the next one."""
    found, start = [_Entry()], 0
    for match in _STATUS.finditer(text):
        before = text[start:match.start()]
        lines = before.split("\n")
        name, used = "", 0
        for count in range(1, min(len(lines), 6) + 1):  # A name can stand over its status and break once or twice.
            joined = join_lines(lines[-count:])
            if is_name(joined):
                name, used = joined, count
                break
            if _ONLY_SUFFIX.match(joined) and _NAME.fullmatch(joined):
                continue
            if "," in joined:  # A name and a status, and something between them: no row may be lost in silence.
                raise ReportError(UNKNOWN)
            if count == 4:
                break
        if not name:
            if _ONLY_SUFFIX.match(join_lines(lines)) or not lines[-1].strip() and (
                    len(lines) > 1 or not start or re.match(r"\s*(\n|$)", text[match.end():])):
                raise ReportError(UNKNOWN)  # A status at the start of a line, or alone in it, without a name: the columns have moved.
            continue  # "Out" inside a reason.
        above = lines[:-used]
        longer = join_lines([above[-1], *lines[-used:]]) if above and above[-1].strip() and not _BEGINS.match(above[-1].strip()) else ""
        if len(found) == 1 and "," in "".join(above):  # A name without a status over the first row: the statuses may belong to other players.
            raise ReportError(UNKNOWN)
        _say(found[-1], above)
        found.append(_Entry(name, match.group(1), longer))
        start = match.end()
    _say(found[-1], text[start:].split("\n"))
    return found


def _say(entry: _Entry, lines: list[str]) -> None:
    if entry.name and lines:
        entry.beside, lines = one_line(lines[0]), lines[1:]
    entry.below = [line for line in map(one_line, lines) if line]


def _settle(entries: list[_Entry]) -> None:
    """Give each line between two players to one of them. A reason of two lines stands around its player in some texts, and
    below him in others. A line that may belong to either is left out: a wrong reason is worse than half of one."""
    for place, entry in enumerate(entries):
        after = entries[place + 1] if place + 1 < len(entries) else None
        begins = [number for number, line in enumerate(entry.below) if _BEGINS.match(line)]
        has = not entry.name or bool(entry.beside or entry.above)
        # Whether the next player may have a part of his reason up here.
        waits = after is not None and bool(after.name) and not after.beside and not (after.below and _BEGINS.match(after.below[0]))
        if not has and begins[:1] == [0]:
            end = begins[1] if len(begins) > 1 else len(entry.below)
        elif begins:
            end = begins[0]
        else:
            end = len(entry.below)
            if waits:  # Nothing says where his begins. Two lines around a player are as many above as below.
                end = min(end, len(entry.above))
        mine, others = entry.below[:end], entry.below[end:]
        if waits and others and _BEGINS.match(others[0]) and not any(map(_BEGINS.match, others[1:])):
            after.above = others
        if entry.name:
            entry.reason = join_lines([*entry.above, entry.beside, *mine])


def join_lines(lines: Iterable[str]) -> str:
    """The lines of one broken cell as one. After the hyphen of a compound no space belongs."""
    joined = ""
    for line in filter(None, map(str.strip, lines)):
        joined += ("" if not joined or re.search(r"\w-$", joined) else " ") + line
    return joined


def reason_text(text: str) -> str:
    return text.strip(" -;")[:200]


def read_text(text: str) -> Report:
    """The report behind its text. ``ReportError`` says in one sentence why it cannot be used."""
    if not text.strip():
        raise ReportError("There is no text. Open the report, select all of it, copy it and paste it here")
    if len(text) > MOST_LETTERS:
        raise ReportError("This text is far too long for an injury report")
    text = clean(text)
    at, pages = stamp_of(text), check_pages(text)
    if not _HEADING.search(text):
        raise ReportError(UNKNOWN)
    for pattern in (_STAMP, _PAGE, _HEADING):
        text = pattern.sub("\n", text)
    text = "\n".join(line.strip() for line in text.split("\n") if line.strip())
    anchors = list(_ANCHOR.finditer(text))
    lead = text[:anchors[0].start()].strip() if anchors else ""
    if not anchors or lead and not _only_reason(lead):
        raise ReportError(UNKNOWN)
    day: date | None = None
    pair: tuple[str, str] | None = None
    team, parts = "", {}
    for place, match in enumerate(anchors):
        words, kind = one_line(match.group()), match.lastgroup
        inside = text[match.end():anchors[place + 1].start() if place + 1 < len(anchors) else len(text)].strip()
        if kind == "date":
            try:
                day = datetime.strptime(words, "%m/%d/%Y").date()
            except ValueError:
                raise ReportError(UNKNOWN) from None
            pair, team = None, ""
        elif kind == "time":
            pair, team = None, ""
        elif kind == "game":
            away, home = (code.strip() for code in words.split("@"))
            if day is None or not {away, home} <= TEAM_IDS or away == home:
                raise ReportError(UNKNOWN)
            pair, team = (away, home), ""
            parts.setdefault((day, *pair), {})  # A game can go on at the top of the next page.
        else:
            team = _TEAMS[re.sub(r"\s", "", words).casefold()]
            if day is None or pair is None or team not in pair:
                raise ReportError(UNKNOWN)
            parts[(day, *pair)].setdefault(team, [])
        if inside:
            if not team or kind != "team":
                raise ReportError(UNKNOWN)  # Words between a date, a time or a game and the name of the team.
            parts[(day, *pair)][team].append(inside)
    read = {key: {name: _rows(_NOT_YET.sub("\n", "\n".join(found))) for name, found in teams.items()} for key, teams in parts.items()}
    _settle([_Entry(below=[lead] if lead else []), *(entry for teams in read.values() for entries in teams.values() for entry in entries
                                                     if entry.name or entry.below)])
    games = tuple(Game(key[0], key[1], key[2], {name: _team(name, "\n".join(parts[key][name]), entries) for name, entries in teams.items()})
                  for key, teams in read.items())
    check_games(games)
    return Report(at, pages, games)


def check_games(games: Sequence[Game]) -> None:
    """Refuse a report that says nothing, or that has a team twice on one day: then the date of the second game was lost."""
    held = [(game.day, team) for game in games for team in (game.away, game.home)]
    if len(held) != len(set(held)) or not any(team.state != EMPTY for game in games for team in game.teams.values()):
        raise ReportError(UNKNOWN)


def _only_reason(text: str) -> bool:
    """Whether the words before the first date can only be the first line of a reason: that of the first row, which stands
    above its player. Anything that may be a name or a status is refused."""
    return ("\n" not in text and "," not in text and bool(_BEGINS.match(text)) and not _STATUS.search(text) and not not_yet(text))


def _team(name: str, text: str, entries: list[_Entry]) -> Team:
    rows = tuple(Row(one.name, one.status, reason_text(one.reason), one.longer) for one in entries if one.name)
    rest = "\n".join(filter(None, (one_line(" ".join((one.beside, *one.below))) for one in entries)))
    # "Not yet submitted" beside names: the team is still at it, so nothing of it counts as complete.
    state = WAITING if _NOT_YET.search(text) or _NEARLY.search(rest) else SUBMITTED if rows else EMPTY
    if state == EMPTY and rest:
        raise ReportError(UNKNOWN)
    return Team(name, state, rows, rest)


# --- A PDF file -------------------------------------------------------------------------------------------------


def read_pdf(data: bytes) -> Report:
    """The report in a PDF file. The places of the words say what belongs together, and the plain text, in the order in which
    the file was written, has to give the same players and statuses. Otherwise the file is refused."""
    if len(data) > MOST_BYTES:
        raise ReportError("This file is far too large for an injury report")
    if not data.lstrip()[:5].startswith(b"%PDF"):
        raise ReportError("This file is not a PDF")
    try:
        import pypdf
    except ImportError:
        raise NoReader("Reading a PDF needs the package pypdf, which is not installed yet: close the app and run "
                       "`.venv\\Scripts\\python.exe -m pip install -e \".[app,ensemble]\"` in the project folder. Until then paste the text of the report") from None
    from . import injury_table

    try:
        pages = pypdf.PdfReader(io.BytesIO(data)).pages
        if len(pages) > MOST_PAGES:
            raise ReportError("This file has far too many pages for an injury report")
        taken = [injury_table.take(page) for page in pages]
    except ReportError:
        raise
    except Exception as error:  # A damaged file fails in many ways, and none of them may stop the page.
        raise ReportError(f"This PDF cannot be read ({type(error).__name__}). Paste the text of the report instead") from None
    if not any(taken):
        raise ReportError("This PDF holds no text, only a picture. Save the report itself, not a print or a photo of it")
    report = injury_table.read_table(taken)
    if report.pages != len(taken):
        raise ReportError(f"The file has {len(taken)} pages, but the report says {report.pages}. Save the whole report again")
    if not same_rows(report, read_text("\n".join(map(injury_table.as_written, taken)))):
        raise ReportError(UNKNOWN)
    return report


def squeezed(name: str) -> str:
    """A name without spaces and hyphens, which a PDF can lose or add where a line breaks."""
    return re.sub(r"[\s-]", "", name).casefold()


def same_rows(report: Report, other: Report) -> bool:
    """Whether both hold the same games, teams, players and statuses, in the same order. ``other`` is the plain text, where a
    family name of two words can have lost its first one."""
    if report.at != other.at or [(one.day, one.away, one.home) for one in report.games] != [(one.day, one.away, one.home) for one in other.games]:
        return False
    for game, second in zip(report.games, other.games, strict=True):
        if list(game.teams) != list(second.teams):
            return False
        for team, twin in zip(game.teams.values(), second.teams.values(), strict=True):
            if team.state != twin.state or len(team.rows) != len(twin.rows):
                return False
            for row, same in zip(team.rows, twin.rows, strict=True):
                if row.status != same.status or not squeezed(row.name).endswith(squeezed(same.name)):
                    return False
    return True


# --- Whether it may be used -------------------------------------------------------------------------------------


def check_for(report: Report, day: date, now: datetime, last: datetime | None = None) -> None:
    """Refuse a report that is not about the games of ``day`` as they stand now. ``last`` is the time of the last one used."""
    eastern, printed = now.astimezone(LEAGUE_ZONE).date(), f"{report.at.astimezone(LEAGUE_ZONE):%d %B %Y, %I:%M %p} Eastern"
    if report.at > now + AHEAD:
        raise ReportError(f"The report says {printed}, which is still to come. Look at the date of the file")
    if report.day not in (day, day - timedelta(days=1)) or report.day < min(day, eastern):
        raise ReportError(f"This is the report of {printed}. For the games of {day} open the newest one")
    if not any(game.day == day for game in report.games):
        raise ReportError(f"This report ({printed}) holds no game of {day}")
    if last is not None and report.at < last:
        raise ReportError(f"This report is of {printed} and older than the last one you took over "
                          f"({last.astimezone(LEAGUE_ZONE):%d %B %Y, %I:%M %p} Eastern)")
