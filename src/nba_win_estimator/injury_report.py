"""Read the NBA's injury report from a PDF that I saved or from its pasted text. No network, no Streamlit.

The report is a table over several pages: game date, game time, matchup, team, player, status, reason. The first three and
the team are printed once for all their rows. A cell can break over two lines, and the spaces between words can be lost
on the way out of a PDF, so nothing here relies on them.

A wrong status is worse than none. Whatever does not look as expected is refused with one sentence: another layout, a page
that is missing, two reports in one text. Text that belongs to no row is kept in ``Team.rest``, so that the comparison can
see when it names a listed player.
"""

import io
import re
import unicodedata
from dataclasses import dataclass, field, replace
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
_DASHES = str.maketrans(dict.fromkeys("‐‑‒–—−", "-") | dict.fromkeys("\u00a0\u2007\u202f\t", " ") | {"\u200b": "", "\ufeff": "", "\u00ad": ""})
_UNKNOWN = "The layout of this report is not the one this page knows, so nothing was read. Set the statuses by hand and say so to the maintainer"


def _clean(text: str) -> str:
    text = unicodedata.normalize("NFKC", text.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n")).translate(_DASHES)
    return "\n".join(" ".join(line.split()) for line in text.split("\n"))


def _one(text: str) -> str:
    return " ".join(text.split())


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


def _check_pages(text: str) -> int:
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


def _rows(text: str) -> tuple[list[Row], str]:
    """The players of one team, and every other word of its part of the table."""
    found, rest, start = [], [], 0
    for match in _STATUS.finditer(text):
        before = text[start:match.start()]
        lines = before.split("\n")
        name, used = "", 0
        for count in range(1, min(len(lines), 4) + 1):  # A name can stand over its status and break once or twice.
            joined = _join(lines[-count:])
            if re.fullmatch(r"[^,:;/()\d]*[^\W\d_][^,:;/()\d]*,[^,:;/()\d]*[^\W\d_][^,:;/()\d]*", joined):
                name, used = joined, count
                break
            if "," in joined:  # A name and a status, and something between them: no row may be lost in silence.
                raise ReportError(_UNKNOWN)
        if not name:
            if not lines[-1].strip() and (len(lines) > 1 or not start or re.match(r"\s*(\n|$)", text[match.end():])):
                raise ReportError(_UNKNOWN)  # A status at the start of a line, or alone in it, without a name: the columns have moved.
            continue  # "Out" inside a reason.
        above = lines[:-used]
        longer = _join([above[-1], *lines[-used:]]) if above and above[-1].strip() else ""
        if found:
            found[-1]["reason"] = _one(" ".join(above))
        elif _one(" ".join(above)):
            if "," in "".join(above):  # A name without a status over the first row: the statuses may belong to other players.
                raise ReportError(_UNKNOWN)
            rest.append(_one(" ".join(above)))
        found.append({"name": name, "status": match.group(1), "longer": longer})
        start = match.end()
    tail = _one(text[start:])
    if found:
        found[-1]["reason"] = tail
    elif tail:
        rest.append(tail)
    rows = [Row(one["name"], one["status"], _reason(one.get("reason", "")), one["longer"]) for one in found]
    return rows, "\n".join(filter(None, (*rest, *(one.get("reason", "") for one in found))))


def _join(lines: list[str]) -> str:
    """The lines of one broken name as one. After a hyphen no space belongs."""
    joined = ""
    for line in filter(None, map(str.strip, lines)):
        joined += ("" if not joined or joined.endswith("-") else " ") + line
    return joined


def _reason(text: str) -> str:
    return text.strip(" -;")[:200]


def read_text(text: str) -> Report:
    """The report behind its text. ``ReportError`` says in one sentence why it cannot be used."""
    if not text.strip():
        raise ReportError("There is no text. Open the report, select all of it, copy it and paste it here")
    if len(text) > MOST_LETTERS:
        raise ReportError("This text is far too long for an injury report")
    text = _clean(text)
    at, pages = stamp_of(text), _check_pages(text)
    if not _HEADING.search(text):
        raise ReportError(_UNKNOWN)
    for pattern in (_STAMP, _PAGE, _HEADING):
        text = pattern.sub("\n", text)
    text = "\n".join(line.strip() for line in text.split("\n") if line.strip())
    anchors = list(_ANCHOR.finditer(text))
    if not anchors or text[:anchors[0].start()].strip():
        raise ReportError(_UNKNOWN)
    day: date | None = None
    pair: tuple[str, str] | None = None
    team, parts = "", {}
    for place, match in enumerate(anchors):
        words, kind = _one(match.group()), match.lastgroup
        inside = text[match.end():anchors[place + 1].start() if place + 1 < len(anchors) else len(text)].strip()
        if kind == "date":
            try:
                day = datetime.strptime(words, "%m/%d/%Y").date()
            except ValueError:
                raise ReportError(_UNKNOWN) from None
            pair, team = None, ""
        elif kind == "time":
            pair, team = None, ""
        elif kind == "game":
            away, home = (code.strip() for code in words.split("@"))
            if day is None or not {away, home} <= TEAM_IDS or away == home:
                raise ReportError(_UNKNOWN)
            pair, team = (away, home), ""
            parts.setdefault((day, *pair), {})  # A game can go on at the top of the next page.
        else:
            team = _TEAMS[re.sub(r"\s", "", words).casefold()]
            if day is None or pair is None or team not in pair:
                raise ReportError(_UNKNOWN)
            parts[(day, *pair)].setdefault(team, [])
        if inside:
            if not team or kind != "team":
                raise ReportError(_UNKNOWN)  # Words between a date, a time or a game and the name of the team.
            parts[(day, *pair)][team].append(inside)
    games = tuple(Game(key[0], key[1], key[2], {name: _team(name, "\n".join(found)) for name, found in teams.items()})
                  for key, teams in parts.items())
    if not any(team.state != EMPTY for game in games for team in game.teams.values()):
        raise ReportError(_UNKNOWN)
    return Report(at, pages, games)


def _team(name: str, text: str) -> Team:
    rows, rest = _rows(_NOT_YET.sub("\n", text))
    # "Not yet submitted" beside names: the team is still at it, so nothing of it counts as complete.
    state = WAITING if _NOT_YET.search(text) or _NEARLY.search(rest) else SUBMITTED if rows else EMPTY
    if state == EMPTY and rest:
        raise ReportError(_UNKNOWN)
    return Team(name, state, tuple(rows), rest)


# --- A PDF file -------------------------------------------------------------------------------------------------


def read_pdf(data: bytes) -> Report:
    """The report in a PDF file. Its text is taken in the two ways the package offers, and one checks the other."""
    if len(data) > MOST_BYTES:
        raise ReportError("This file is far too large for an injury report")
    if not data.lstrip()[:5].startswith(b"%PDF"):
        raise ReportError("This file is not a PDF")
    try:
        import pypdf
    except ImportError:
        raise NoReader("Reading a PDF needs the package pypdf, which is not installed yet: close the app and run "
                       "`.venv\\Scripts\\python.exe -m pip install -e \".[app,ensemble]\"` in the project folder. Until then paste the text of the report") from None
    found: list[str] = []
    try:
        pages = pypdf.PdfReader(io.BytesIO(data)).pages
        if len(pages) > MOST_PAGES:
            raise ReportError("This file has far too many pages for an injury report")
        count = len(pages)
        for options in ({}, {"extraction_mode": "layout"}):
            found.append("\n".join(page.extract_text(**options) for page in pages))
    except ReportError:
        raise
    except Exception as error:  # A damaged file fails in many ways, and none of them may stop the page.
        if not found:
            raise ReportError(f"This PDF cannot be read ({type(error).__name__}). Paste the text of the report instead") from None
    if not any(text.strip() for text in found):
        raise ReportError("This PDF holds no text, only a picture. Save the report itself, not a print or a photo of it")
    return _agreed(found, count)


def _agreed(texts: list[str], pages: int) -> Report:
    """The report of the first text that can be read. The other one is a check: a name with another status refuses the
    file, and a name that only the other one has goes to ``Team.rest``, where the comparison sees it."""
    reports, errors = [], []
    for text in texts:
        try:
            reports.append(read_text(text))
        except ReportError as error:
            errors.append(error)
    if not reports:
        raise errors[0]
    report, *others = reports
    if report.pages != pages:
        raise ReportError(f"The file has {pages} pages, but the report says {report.pages}. Save the whole report again")
    for other in others:
        report = _checked(report, other)
    return report


def squeezed(name: str) -> str:
    """A name without spaces and hyphens, which a PDF can lose or add where a line breaks."""
    return re.sub(r"[\s-]", "", name).casefold()


def _checked(report: Report, other: Report) -> Report:
    games = []
    for game in report.games:
        second = other.game(game.day, game.away, game.home)
        teams = {}
        for name, team in game.teams.items():
            twin = second.teams.get(name) if second else None
            if twin is None or twin.state != team.state:
                raise ReportError(_UNKNOWN)
            known: dict[str, set[str]] = {}
            for row in team.rows:
                known.setdefault(squeezed(row.name), set()).add(row.status)
            if any(row.status not in known.get(squeezed(row.name), {row.status}) for row in twin.rows):
                raise ReportError(_UNKNOWN)
            more = [f"{row.name} {row.status}" for row in twin.rows if squeezed(row.name) not in known]
            teams[name] = replace(team, rest="\n".join(filter(None, (team.rest, *more))))
        games.append(replace(game, teams=teams))
    return replace(report, games=tuple(games))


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
