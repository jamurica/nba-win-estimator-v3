"""Made-up injury reports. Every player and every status here is invented; only the names of the teams are real."""

HEAD = "Game Date Game Time Matchup Team Player Name Current Status Reason"
TEAM = {"BOS": "Boston Celtics", "PHI": "Philadelphia 76ers", "DEN": "Denver Nuggets", "UTA": "Utah Jazz", "MIA": "Miami Heat",
        "CHI": "Chicago Bulls", "DAL": "Dallas Mavericks", "LAC": "LA Clippers"}
NOT_YET = "NOT YET SUBMITTED"


def page(number, count, *lines, at="12/29/26 05:30 PM", head=HEAD):
    return "\n".join((f"Injury Report: {at}", f"Page {number} of {count}", head, *lines))


def game(away, home, *, day="12/29/2026", time="07:00 (ET)", **teams):
    """One game in the lines of the report: ``BOS=[("Last, First", "Out", "Reason")]``, or a text, or nothing for a team."""
    lines, first = [], f"{day} {time} {away}@{home}"
    for team in (away, home):
        rows = teams.get(team, NOT_YET)
        if rows is None:
            continue
        rows = [rows] if isinstance(rows, str) else [" ".join(row) for row in rows]
        for place, row in enumerate(rows or [""]):
            lines.append(" ".join(filter(None, (first, TEAM[team] if not place else "", row))))
            first = ""
    return lines


def report(*games, at="12/29/26 05:30 PM"):
    return page(1, 1, *(line for one in games for line in one), at=at)


def pdf(*pages):
    """A small PDF with these pages, each a list of cells ``(left, height, text)``. Nothing but the standard library."""
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    kids = []
    for cells in pages:
        drawn = b"\n".join(b"BT /F1 8 Tf 1 0 0 1 %d %d Tm (%s) Tj ET" % (left, height, text.encode("cp1252").replace(b"\\", b"\\\\").replace(
            b"(", b"\\(").replace(b")", b"\\)")) for left, height, text in cells)
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(drawn), drawn))
        objects.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] /Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>"
                       % len(objects))
        kids.append(b"%d 0 R" % len(objects))
    objects[1] = b"<< /Type /Pages /Count %d /Kids [%s] >>" % (len(kids), b" ".join(kids))
    out, places = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        places.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    table = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1) + b"".join(b"%010d 00000 n \n" % place for place in places)
    return out + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, table)


COLUMNS = {"date": 20, "time": 85, "game": 145, "team": 205, "name": 330, "status": 450, "reason": 520}


def cells(number, count, rows, at="12/29/26 05:30 PM"):
    """A page as cells. A row is a dict by column; a text with a line break is a cell of several lines."""
    found = [(20, 570, f"Injury Report: {at}"), (700, 570, f"Page {number} of {count}")]
    for name, title in zip(COLUMNS.values(), ("Game Date", "Game Time", "Matchup", "Team", "Player Name", "Current Status", "Reason"), strict=True):
        found.append((name, 550, title))
    height = 535
    for row in rows:
        for column, text in row.items():
            for place, line in enumerate(text.split("\n")):
                found.append((COLUMNS[column], height - 10 * place, line))
        height -= 10 * max(text.count("\n") + 1 for text in row.values()) + 6
    return found
