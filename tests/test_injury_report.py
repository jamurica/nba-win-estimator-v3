"""Reading the injury report: what is understood, and everything that is refused instead of half read."""

from datetime import UTC, date, datetime, timedelta

import pytest
from report_world import HEAD, NOT_YET, cells, game, page, pdf, report

from nba_win_estimator import injury_report, injury_table
from nba_win_estimator.injury_report import ReportError, check_for, read_pdf, read_text

DAY = date(2026, 12, 29)
AT = datetime(2026, 12, 29, 22, 30, tzinfo=UTC)
ELBOW, SAMPLE = "Injury/Illness - Left Elbow", "G League - Sample Week"
TWO = game("PHI", "BOS", PHI=[("Alder, Tom", "Out", "Injury/Illness - Left Knee; Sprain"), ("Birch, Jon", "Questionable", "Rest")],
           BOS=[("Cedar Jr., Abe", "Probable", "Injury/Illness - Back; Soreness")])


def _said(found, team, pair=("PHI", "BOS"), day=DAY):
    return [(row.name, row.status, row.reason) for row in found.game(day, *pair).teams[team].rows]


def test_a_report_gives_its_time_games_teams_players_and_reasons():
    found = read_text(report(TWO, game("UTA", "DEN", time="09:00 (ET)", UTA=[("Dogwood, Lee", "Doubtful", "Personal Reasons")])))
    assert (found.at, found.pages, found.day) == (AT, 1, DAY)
    assert _said(found, "PHI") == [("Alder, Tom", "Out", "Injury/Illness - Left Knee; Sprain"), ("Birch, Jon", "Questionable", "Rest")]
    assert _said(found, "BOS") == [("Cedar Jr., Abe", "Probable", "Injury/Illness - Back; Soreness")]
    west = found.game(DAY, "UTA", "DEN").teams
    assert (west["UTA"].state, west["DEN"].state) == ("submitted", "waiting")


def test_a_game_goes_on_over_two_pages():
    found = read_text("\n".join((page(1, 2, *TWO), page(2, 2, "Elm, Max Out Rest", *game("UTA", "DEN", DEN=[("Fir, Sam", "Available", "Rest")])))))
    assert [row[0] for row in _said(found, "BOS")] == ["Cedar Jr., Abe", "Elm, Max"] and found.pages == 2
    assert found.game(DAY, "UTA", "DEN").teams["UTA"].state == "waiting"
    again = read_text("\n".join((page(1, 2, *TWO), page(2, 2, "12/29/2026 07:00 (ET) PHI@BOS Boston Celtics Elm, Max Out Rest"))))
    assert [row[0] for row in _said(again, "BOS")] == ["Cedar Jr., Abe", "Elm, Max"]


@pytest.mark.parametrize("broken", [
    "Hazelwood,\nGiannis Out Rest", "Hazelwood, Giannis\nOut\nRest", "Hazelwood,\nGiannis\nOut\nRest", "Hazelwood,Giannis Out Rest",
    "Hazelwood, GiannisOutRest"])
def test_a_name_that_breaks_over_two_lines_or_lost_its_spaces_is_one_name(broken):
    lines = game("PHI", "BOS", PHI=[("Alder, Tom", "Questionable", "Injury/Illness - Left Knee; Injury\nManagement")])
    lines.insert(1, broken)
    rows = _said(read_text(report(lines)), "PHI")
    assert [(name.replace(" ", ""), status) for name, status, _ in rows] == [("Alder,Tom", "Questionable"), ("Hazelwood,Giannis", "Out")]
    assert rows[0][2] == "Injury/Illness - Left Knee; Injury Management"


def test_a_family_name_that_breaks_keeps_both_readings():
    lines = game("PHI", "BOS", PHI=[("Alder, Tom", "Out", "Rest")])
    lines[1:1] = ["Da Silva", "Santos, Rui Out Rest", "Oak-", "Ash, Ned Doubtful Rest"]
    team = read_text(report(lines)).game(DAY, "PHI", "BOS").teams["PHI"]
    assert [(row.name, row.longer) for row in team.rows[1:]] == [("Santos, Rui", "Da Silva Santos, Rui"), ("Ash, Ned", "Oak-Ash, Ned")]


def test_the_spaces_of_a_pdf_may_be_lost():
    text = ("InjuryReport:12/29/2605:30PM\nPage1of1\nGameDateGameTimeMatchupTeamPlayerNameCurrentStatusReason\n"
            "12/29/202607:00(ET)PHI@BOSPhiladelphia76ersAlder,TomOutInjury/Illness-LeftKnee;Sprain\nBirch,JonQuestionableRest\n"
            "BostonCelticsNOTYETSUBMITTED")
    found = read_text(text)
    assert found.at == AT and [row[:2] for row in _said(found, "PHI")] == [("Alder,Tom", "Out"), ("Birch,Jon", "Questionable")]
    assert found.game(DAY, "PHI", "BOS").teams["BOS"].state == "waiting"


def test_two_games_of_one_team_stay_apart():
    found = read_text(report(TWO, game("BOS", "MIA", day="12/30/2026", BOS=[("Cedar Jr., Abe", "Out", "Rest")])))
    assert _said(found, "BOS")[0][1] == "Probable"
    assert _said(found, "BOS", ("BOS", "MIA"), date(2026, 12, 30))[0][1] == "Out"


def test_a_lost_date_does_not_make_tomorrow_today():
    text = report(TWO, game("BOS", "MIA", day="12/30/2026", BOS=[("Cedar Jr., Abe", "Out", "Rest")]))
    with pytest.raises(ReportError, match="layout"):
        read_text(text.replace("12/30/2026 ", ""))


def test_a_team_without_a_player_is_neither_submitted_nor_waiting():
    teams = read_text(report(game("PHI", "BOS", PHI=[("Alder, Tom", "Out", "Rest")], BOS=[]))).game(DAY, "PHI", "BOS").teams
    assert teams["BOS"].state == "empty"
    assert "BOS" not in read_text(report(game("PHI", "BOS", PHI=[("Alder, Tom", "Out", "Rest")], BOS=None))).game(DAY, "PHI", "BOS").teams


@pytest.mark.parametrize("text, words", [
    ("", "no text"),
    ("Just a page about basketball", "first line to the last"),
    (report(TWO).replace("Page 1 of 1", ""), "no page numbers"),
    (page(1, 3, *TWO), "Page 2, 3 of 3 is missing"),
    (page(1, 2, *TWO) + "\n" + page(1, 2, *TWO), "Page 2 of 2 is missing"),
    (page(1, 1, *TWO) + "\n" + page(1, 1, *TWO), "twice"),
    (page(1, 2, *TWO) + "\n" + page(2, 2, at="12/29/26 06:30 PM"), "different times"),
    (page(1, 2, *TWO) + "\n" + page(2, 3), "different reports"),
    (report(TWO, at="13/29/26 05:30 PM"), "cannot be read"),
    (report(TWO, at="12/29/26 15:30 PM"), "cannot be read"),
    (report(TWO).replace(HEAD, "Date Team Player Status"), "layout"),
    (report(TWO).replace("PHI@BOS", "Sixers at Celtics"), "layout"),
    (report(TWO).replace("PHI@BOS", "PHI@XYZ"), "layout"),
    (report(TWO).replace("12/29/2026 ", ""), "layout"),
    (report(TWO).replace("Boston Celtics", "Miami Heat"), "layout"),
    (report(["12/29/2026 07:00 (ET) PHI@BOS Philadelphia 76ers Alder, Tom", "Birch, Jon", "Out", "Questionable"]), "layout"),
    (report(["12/29/2026 07:00 (ET) PHI@BOS Philadelphia 76ers Alder, Out Rest", "Tom"]), "layout"),
    (report(["12/29/2026 07:00 (ET) PHI@BOS Philadelphia 76ers Everybody is well"]), "layout"),
    (report(["12/29/2026 07:00 (ET) PHI@BOS Philadelphia 76ers", "Boston Celtics"]), "layout"),
    ("x" * 500_000, "too long"),
])
def test_what_is_not_understood_is_refused_with_a_plain_sentence(text, words):
    with pytest.raises(ReportError, match=words):
        read_text(text)


def test_a_row_that_cannot_be_read_stays_in_the_rest():
    lines = game("PHI", "BOS", PHI=[("Alder, Tom", "Out", "Rest"), ("Birch, Jon", "Inactive", "Rest")])
    team = read_text(report(lines)).game(DAY, "PHI", "BOS").teams["PHI"]
    assert [row.name for row in team.rows] == ["Alder, Tom"] and "Birch, Jon Inactive" in team.rest


@pytest.mark.parametrize("printed, moment", [
    ("03/13/27 11:30 PM", "2027-03-14T04:30:00+00:00"),  # The evening before the change to summer time.
    ("03/14/27 05:30 PM", "2027-03-14T21:30:00+00:00"), ("12/29/26 12:15 AM", "2026-12-29T05:15:00+00:00"),
    ("12/29/26 12:00 PM", "2026-12-29T17:00:00+00:00"),
    ("11/01/26 01:30 AM", "2026-11-01T05:30:00+00:00"),  # An hour that comes twice: the earlier one.
])
def test_the_printed_time_is_eastern(printed, moment):
    assert read_text(report(TWO, at=printed)).at == datetime.fromisoformat(moment)


def test_only_the_report_of_these_games_that_is_not_older_than_the_last_one_is_used():
    found, now = read_text(report(TWO)), AT + timedelta(minutes=40)
    check_for(found, DAY, now)
    check_for(found, DAY, now, last=AT)  # The same one again shows that nothing is new.
    for day, moment, last, words in (
            (DAY + timedelta(days=1), now, None, "holds no game"), (DAY - timedelta(days=1), now, None, "open the newest"),
            (DAY, now, AT + timedelta(minutes=1), "older than the last one"), (DAY, AT - timedelta(hours=1), None, "still to come")):
        with pytest.raises(ReportError, match=words):
            check_for(found, day, moment, last)
    before = read_text(report(TWO, at="12/28/26 05:30 PM"))
    check_for(before, DAY, AT - timedelta(hours=20))  # The evening before, for the games of tomorrow.
    with pytest.raises(ReportError, match="open the newest"):
        check_for(before, DAY, AT - timedelta(hours=10))  # On the day itself there are newer ones.


# --- PDF files ---------------------------------------------------------------------------------------------------

FIRST = [{"date": "12/29/2026", "time": "07:00 (ET)", "game": "PHI@BOS", "team": "Philadelphia 76ers", "name": "Alder, Tom", "status": "Out",
          "reason": "Injury/Illness - Left Knee;\nSprain"},
         {"name": "Hazelwood,\nGiannis", "status": "Questionable", "reason": "Rest"}]
SECOND = [{"team": "Boston Celtics", "reason": "NOT YET SUBMITTED"}]


def test_what_is_no_pdf_is_refused():
    with pytest.raises(ReportError, match="not a PDF"):
        read_pdf(b"<html>blocked</html>")
    with pytest.raises(ReportError, match="too large"):
        read_pdf(b"%PDF" + b"0" * injury_report.MOST_BYTES)


def test_a_missing_package_is_said(monkeypatch):
    monkeypatch.setitem(__import__("sys").modules, "pypdf", None)
    with pytest.raises(injury_report.NoReader, match="not installed"):
        read_pdf(pdf(cells(1, 1, FIRST)))


def test_a_pdf_of_two_pages_with_a_broken_name():
    pytest.importorskip("pypdf")
    found = read_pdf(pdf(cells(1, 2, FIRST), cells(2, 2, SECOND)))
    assert found.at == AT and [(name.replace(" ", ""), status) for name, status, _ in _said(found, "PHI")] == [
        ("Alder,Tom", "Out"), ("Hazelwood,Giannis", "Questionable")]
    assert found.game(DAY, "PHI", "BOS").teams["BOS"].state == "waiting"


def test_a_pdf_in_the_arrangement_of_the_real_report():
    """Reasons of two and three lines, one that goes on on the next page, suffixes, a family name in a reason, a team without a report."""
    pytest.importorskip("pypdf")
    start = {"date": "12/29/2026", "time": "07:00 (ET)", "game": "PHI@BOS", "team": "Philadelphia 76ers"}
    first = [{**start, "name": "Alder, Tom", "status": "Questionable", "reason": f"{ELBOW} Joint\nStiffness"},
             {"name": "Birch Jr., Jon", "status": "Out", "reason": SAMPLE},
             {"name": "Dogwood, Lee", "status": "Out", "reason": f"{ELBOW}/ Torn Inner-\nOuter and the\nword Out (Elm Fracture)"},
             {"name": "Fir III, Sam", "status": "Doubtful", "reason": f"{ELBOW} Checkup /"}]
    second = [{"reason": "Rinsing"}, {"name": "Da Silva II, Rui", "status": "Available", "reason": "Injury/Illness - Chin Scratch\n/ Lip Cut"},
              {"team": "Boston Celtics", "reason": "NOT YET SUBMITTED"},
              {"time": "09:00 (ET)", "game": "UTA@DEN", "team": "Utah Jazz", "name": "Elm, Max", "status": "Probable", "reason": "Rest"},
              {"team": "Denver Nuggets", "name": "Oak-\nAsh, Ned", "status": "Out", "reason": "Team Suspension"}]
    found = read_pdf(pdf(cells(1, 2, first), cells(2, 2, second)))
    assert _said(found, "PHI") == [
        ("Alder, Tom", "Questionable", f"{ELBOW} Joint Stiffness"), ("Birch Jr., Jon", "Out", SAMPLE),
        ("Dogwood, Lee", "Out", f"{ELBOW}/ Torn Inner-Outer and the word Out (Elm Fracture)"), ("Fir III, Sam", "Doubtful", f"{ELBOW} Checkup / Rinsing"),
        ("Da Silva II, Rui", "Available", "Injury/Illness - Chin Scratch / Lip Cut")]
    assert found.games[0].teams["BOS"].state == "waiting" and found.games[0].teams["PHI"].rest == ""
    assert _said(found, "DEN", ("UTA", "DEN")) == [("Oak-Ash, Ned", "Out", "Team Suspension")]


ROW = {"date": "12/29/2026", "time": "07:00 (ET)", "game": "PHI@BOS", "team": "Philadelphia 76ers", "name": "Alder, Tom", "status": "Out", "reason": "Rest"}
MORE = {"name": "Birch, Jon", "status": "Probable", "reason": SAMPLE}


@pytest.mark.parametrize("rows, moved", [
    ([ROW, {**MORE, "status": ""}], None), ([ROW, {**MORE, "name": ""}], None), ([ROW, {**MORE, "status": "Inactive"}], None),
    ([ROW, {**MORE, "name": "Birch Jon"}], None), ([ROW, {**MORE, "name": "Jr., Jon"}], None), ([ROW, {**MORE, "team": "The Sixers"}], None),
    ([ROW, {**MORE, "team": "Miami Heat"}], None), ([ROW, {**MORE, "date": "Monday"}], None), ([ROW, {**MORE, "time": "soon"}], None),
    ([ROW, {**MORE, "game": "PHI@XYZ"}], None), ([{**ROW, "date": ""}], None), ([{**ROW, "team": ""}], None),
    ([ROW, MORE], {"status": 11}), ([ROW, MORE], {"name": -11}), ([ROW, MORE], {"name": 22})])
def test_a_pdf_with_a_row_that_is_not_whole_is_refused(rows, moved):
    pytest.importorskip("pypdf")
    rows = [{column: text for column, text in row.items() if text} for row in rows]
    with pytest.raises(ReportError, match="layout"):
        read_pdf(pdf(cells(1, 1, [*rows, {"team": "Boston Celtics", "reason": "NOT YET SUBMITTED"}], moved=moved)))


def test_a_reason_at_an_unclear_height_is_left_out_and_the_status_stays():
    pytest.importorskip("pypdf")
    team = read_pdf(pdf(cells(1, 1, [ROW, MORE, {"team": "Boston Celtics", "name": "Cedar, Abe", "status": "Out"}], moved={"reason": 7}))).games[0].teams
    assert [(row.name, row.status, row.reason) for row in team["PHI"].rows] == [("Alder, Tom", "Out", ""), ("Birch, Jon", "Probable", "")]
    assert "Rest" in team["PHI"].rest and SAMPLE in team["PHI"].rest


def test_a_file_whose_plain_text_says_something_else_is_refused(monkeypatch):
    pytest.importorskip("pypdf")
    real = injury_table.as_written
    monkeypatch.setattr(injury_table, "as_written", lambda words: real(words).replace("Probable", "Out"))
    with pytest.raises(ReportError, match="layout"):
        read_pdf(pdf(cells(1, 1, [ROW, MORE, {"team": "Boston Celtics", "reason": "NOT YET SUBMITTED"}])))


@pytest.mark.parametrize("heights, rows, expected", [
    ([10], [10], [(0, 1)]), ([3, 17], [10], [(0, 2)]), ([10, 32, 46, 68], [10, 39, 68], [(0, 1), (1, 3), (3, 4)]),
    ([10, 32, 46, 60], [10, 46], [(0, 1), (1, 4)]),  # Three lines, and not only the one in the middle.
    ([2, 22, 36], [29], [(1, 3)]),  # The first one goes on from the page before.
    ([10, 40], [10, 24, 40], [(0, 1), None, (1, 2)]),  # No reason at all, and no neighbour gives his away.
    ([17, 39], [10, 32], [None, None]), ([], [10], [None])])
def test_the_lines_of_a_cell_stand_evenly_around_its_row(heights, rows, expected):
    assert injury_table.blocks(heights, rows) == expected


def test_a_pdf_that_lacks_a_page_or_is_damaged_is_refused():
    pytest.importorskip("pypdf")
    with pytest.raises(ReportError, match="Page 2 of 2 is missing"):
        read_pdf(pdf(cells(1, 2, FIRST)))
    with pytest.raises(ReportError):
        read_pdf(pdf(cells(1, 1, FIRST))[:300])
    with pytest.raises(ReportError, match="no text"):
        read_pdf(pdf([]))


def test_the_plain_text_checks_the_table():
    """Every player, status, team and state has to be the same. Only the first word of a family name may be missing."""
    text = report(TWO)
    found = read_text(text)
    assert injury_report.same_rows(found, read_text(text))
    whole = read_text(text.replace("Birch, Jon", "Da Birch, Jon"))
    assert injury_report.same_rows(whole, found) and not injury_report.same_rows(found, whole)
    for other in (text.replace("Alder, Tom Out", "Alder, Tom Probable"), text.replace("Birch, Jon Questionable Rest", ""),
                  text.replace("Birch, Jon", "Birch, Jan"), text.replace("PHI@BOS", "BOS@PHI"), text.replace("05:30 PM", "06:30 PM"),
                  text.replace("Boston Celtics Cedar Jr., Abe Probable Injury/Illness - Back; Soreness", "Boston Celtics NOT YET SUBMITTED"),
                  text.replace("Boston Celtics Cedar", "Cedar")):
        assert not injury_report.same_rows(found, read_text(other))


@pytest.mark.parametrize("lines", [
    ["Ruhe, Ulf", "Sample, Bruno", "Out", "Questionable Knee", "Hip"],
    ["Ruhe, Ulf", "Sample, Bruno Out Knee", "Testman, Arvo Questionable Hip", "Probable Toe"],
    ["Out Testman, Arvo Knee", "Questionable Sample, Bruno Hip"]])
def test_columns_that_moved_against_each_other_are_refused(lines):
    with pytest.raises(ReportError, match="layout"):
        read_text(report(game("BOS", "PHI", BOS=[(one,) for one in lines], PHI=[("Heimer, Zeno", "Out", "Rest")])))


def test_pages_in_another_order_are_refused():
    pages = [page(number, 3, *game("BOS", "PHI", BOS=[("Sample, Bruno", "Out", "Hip")])) for number in (1, 3, 2)]
    with pytest.raises(ReportError, match="order"):
        read_text("\n".join(pages))


def test_not_yet_submitted_with_a_space_inside_a_word_is_still_read():
    made = read_text(report(game("BOS", "PHI", BOS=["Sample, Bruno Out Hip", "NOT YET SUBMI TTED"], PHI=[("Heimer, Zeno", "Out", "Rest")])))
    assert made.games[0].teams["BOS"].state == "waiting"


# --- The arrangement of the real report, with invented names -----------------------------------------------------



def _reasons(found, team="PHI"):
    return {row.name: row.reason for row in found.game(DAY, "PHI", "BOS").teams[team].rows}


def test_a_reason_stands_around_its_player_also_before_the_first_date():
    """A viewer that sorts the lines by height: the first line of a broken reason is above the player."""
    found = read_text(report([
        f"{ELBOW} Joint", "12/29/2026 07:00 (ET) PHI@BOS Philadelphia 76ers Alder, Tom Questionable", "Stiffness", f"Birch, Jon Out {SAMPLE}",
        "Injury/Illness - Upper Arm", "Dogwood, Lee Out", "Cramps", "Injury/Illness - Right Wrist Checkup /", "Fir Jr., Sam Doubtful", "Rinsing",
        "Injury/Illness - Right Heel", "Boston Celtics Cedar II, Abe Probable", "Blister", "Elm, Max Out Team Suspension"]))
    assert _reasons(found) == {"Alder, Tom": f"{ELBOW} Joint Stiffness", "Birch, Jon": SAMPLE, "Dogwood, Lee": "Injury/Illness - Upper Arm Cramps",
                               "Fir Jr., Sam": "Injury/Illness - Right Wrist Checkup / Rinsing"}
    assert _reasons(found, "BOS") == {"Cedar II, Abe": "Injury/Illness - Right Heel Blister", "Elm, Max": "Team Suspension"}
    assert [row.status for row in found.games[0].teams["PHI"].rows] == ["Questionable", "Out", "Out", "Doubtful"]


def test_a_reason_stands_below_its_player():
    """A viewer that keeps the order in which the file was written."""
    found = read_text(report([
        "12/29/2026 07:00 (ET) PHI@BOS Philadelphia 76ers Alder, Tom Questionable", f"{ELBOW} Joint", "Stiffness", f"Birch, Jon Out {SAMPLE}",
        "Dogwood, Lee Out", "Injury/Illness - Left Elbow/ Torn Inner-", "Outer", "Fir Jr., Sam Doubtful", "Injury/Illness - Cold",
        "Boston Celtics Cedar, Abe Probable Rest"]))
    assert _reasons(found) == {"Alder, Tom": f"{ELBOW} Joint Stiffness", "Birch, Jon": SAMPLE,
                               "Dogwood, Lee": "Injury/Illness - Left Elbow/ Torn Inner-Outer", "Fir Jr., Sam": "Injury/Illness - Cold"}


def test_a_reason_goes_on_on_the_next_page():
    found = read_text("\n".join((
        page(1, 2, f"12/29/2026 07:00 (ET) PHI@BOS Philadelphia 76ers Alder III, Tom Out {ELBOW} Checkup /"),
        page(2, 2, "Rinsing", "Injury/Illness - Right Thumb Scratch", "Birch, Jon Probable", "/ Nail Crack", "Boston Celtics Cedar, Abe Out Rest"))))
    assert _reasons(found) == {"Alder III, Tom": f"{ELBOW} Checkup / Rinsing", "Birch, Jon": "Injury/Illness - Right Thumb Scratch / Nail Crack"}


def test_a_line_that_may_belong_to_either_player_is_left_out():
    """"Waiting for a visa" is no beginning that this page knows, so it may be the end of the reason above or the begin of the next."""
    found = read_text(report([f"12/29/2026 07:00 (ET) PHI@BOS Philadelphia 76ers Alder, Tom Out {ELBOW}", "Waiting for a visa", "Birch, Jon Out",
                              "and a flight", "Dogwood, Lee Out Rest", "Boston Celtics Cedar, Abe Out Rest"]))
    assert _reasons(found) == {"Alder, Tom": ELBOW, "Birch, Jon": "and a flight", "Dogwood, Lee": "Rest"}
    assert "Waiting for a visa" in found.games[0].teams["PHI"].rest


@pytest.mark.parametrize("before", [
    "Hazelwood, Giannis", "Hazelwood", "Hazelwood, Giannis Out", "Out", "Out Rest", "Injury/Illness - Left Elbow, Twist", "Injury/Illness - Out",
    "NOT YET SUBMITTED", "Rest\nHazelwood", "Injury/Illness - Left\nElbow", "Boston Celtics", "Restrepo", "PHI@BOS", "Something else"])
def test_only_a_reason_may_stand_before_the_first_date(before):
    with pytest.raises(ReportError, match="layout"):
        read_text(report([*before.split("\n"), "12/29/2026 07:00 (ET) PHI@BOS Philadelphia 76ers Alder, Tom Out", "Sprain", "Boston Celtics NOT YET SUBMITTED"]))


def test_a_family_name_on_the_line_above_its_suffix_is_one_name():
    """The plain text of the real file has one word on each line."""
    words = f"Alder, Tom Out {ELBOW} Hazelwood Jr., Giannis Questionable Rest Da Silva III, Rui Out {SAMPLE}".split()
    rows = read_text(report(["12/29/2026", "07:00 (ET)", "PHI@BOS", "Philadelphia", "76ers", *words, "Boston Celtics", NOT_YET])).games[0].teams["PHI"].rows
    assert [(row.name, row.status) for row in rows] == [("Alder, Tom", "Out"), ("Hazelwood Jr., Giannis", "Questionable"), ("Silva III, Rui", "Out")]
    assert rows[2].longer == "Da Silva III, Rui"
    with pytest.raises(ReportError, match="layout"):
        read_text(report(["12/29/2026 07:00 (ET) PHI@BOS Philadelphia 76ers Jr., Giannis Out Rest", "Boston Celtics NOT YET SUBMITTED"]))
