"""Reading the injury report: what is understood, and everything that is refused instead of half read."""

from datetime import UTC, date, datetime, timedelta

import pytest
from report_world import HEAD, cells, game, page, pdf, report

from nba_win_estimator import injury_report
from nba_win_estimator.injury_report import ReportError, check_for, read_pdf, read_text

DAY = date(2026, 12, 29)
AT = datetime(2026, 12, 29, 22, 30, tzinfo=UTC)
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


def test_a_pdf_that_lacks_a_page_or_is_damaged_is_refused():
    pytest.importorskip("pypdf")
    with pytest.raises(ReportError, match="Page 2 of 2 is missing"):
        read_pdf(pdf(cells(1, 2, FIRST)))
    with pytest.raises(ReportError):
        read_pdf(pdf(cells(1, 1, FIRST))[:300])
    with pytest.raises(ReportError, match="no text"):
        read_pdf(pdf([]))


def test_two_texts_of_one_file_check_each_other():
    """The second way of taking the text may miss a row, but never contradict the first."""
    text = report(TWO)
    assert injury_report._agreed([text, text], 1) == read_text(text)
    assert injury_report._agreed(["nothing", text], 1).at == AT
    more = injury_report._agreed([text.replace("Birch, Jon Questionable Rest", ""), text], 1)
    assert "Birch, Jon Questionable" in more.game(DAY, "PHI", "BOS").teams["PHI"].rest
    for other in (text.replace("Alder, Tom Out", "Alder, Tom Probable"), text.replace("Boston Celtics Cedar Jr., Abe Probable Injury/Illness - Back; Soreness", "Boston Celtics NOT YET SUBMITTED")):
        with pytest.raises(ReportError, match="layout"):
            injury_report._agreed([text, other], 1)
    with pytest.raises(ReportError, match="2 pages"):
        injury_report._agreed([text], 2)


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
