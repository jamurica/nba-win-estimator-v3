"""The injury report beside my listed players: one clear match counts, every doubt is asked, and mine stays mine."""

from datetime import UTC, date, datetime, timedelta

import pytest
from report_world import game, report

pytest.importorskip("streamlit")
from nba_win_estimator.app import report_rows as rows  # noqa: E402
from nba_win_estimator.app.finder import Found, rows_to_save  # noqa: E402
from nba_win_estimator.injury_report import read_text  # noqa: E402
from nba_win_estimator.report_store import Taken  # noqa: E402

DAY = date(2026, 12, 29)
AT = datetime(2026, 12, 29, 22, 30, tzinfo=UTC)
GAMES = [{"fixture_id": "G1", "game_date": "2026-12-29", "away_team_id": "BOS", "home_team_id": "PHI"}]
OUT, UNSURE, FREE = "Out", "Uncertain", "Available"
NAMES = ["Arvo Testman", "Bruno Sample", "Cédric D'Exempel Jr.", "Dario Van Muster", "Emil Probe-Fall"]


def member(name, status=FREE, side="away", **more):
    return Found("G1", side, "BOS" if side == "away" else "PHI", "BOS @ PHI",
                 {"athlete_id": f"id-{name}", "athlete_name": name, "player_group": "core", "status": status, **more})


def people(*more, names=NAMES):
    return [*(more or map(member, names)), member("Zeno Heimer", side="home")]


def see(text_rows, members=None, *, saved=None, before=(), answers=None, season=(), at="12/29/26 05:30 PM", phi=(), games=()):
    made = read_text(report(game("BOS", "PHI", BOS=text_rows, PHI=list(phi) or [("Nobody, Listed", "Out", "Rest")]), *games, at=at))
    return rows.compare(made, DAY, GAMES, members or people(), saved or {}, before=before, answers=answers, season=season)


def line(preview, name):
    return next(one for one in preview.lines if one.found.player["athlete_name"] == name)


def proposals(preview):
    return {one.found.player["athlete_name"]: one.proposal for one in preview.lines if one.found.side == "away"}


def taken(preview):
    return Taken(DAY.isoformat(), preview.report.at, AT, preview.body)


def checked(members, when, side="away", **more):
    """The saved row after these statuses were saved by hand or from a report."""
    made, = rows_to_save({"G1": GAMES[0]}, {}, members, {one.key: one.player["status"] for one in members if one.side == side}, every_team=False)
    return {"G1": {**made, "saved_at_utc": when.isoformat(), **more}}


def test_each_word_of_the_report_becomes_one_of_my_three_statuses():
    preview = see([("Testman, Arvo", "Out", "Knee"), ("Sample, Bruno", "Doubtful", "Hip"), ("D'Exempel Jr., Cedric", "Questionable", "Back"),
                   ("Van Muster, Dario", "Probable", "Toe"), ("Probe-Fall, Emil", "Available", "Rest")])
    assert proposals(preview) == dict(zip(NAMES, (OUT, UNSURE, UNSURE, FREE, FREE), strict=True))
    assert not preview.questions and [one.ready for one in preview.sides] == [True, True]


@pytest.mark.parametrize("name", ["D'Exempel Jr., Cédric", "DEXEMPEL III, CEDRIC", "D’Exempel, Cedric", "D'Exempel Jr, Cedric", "d'exempelJr., cedric"])
def test_accents_capitals_and_a_missing_suffix_do_not_matter(name):
    preview = see([(name, "Out", "Back")])
    found = line(preview, "Cédric D'Exempel Jr.")
    assert found.proposal == OUT or preview.questions and not preview.sides[0].ready  # Found, or asked. Never passed over.
    if "’" not in name and "Jr" in name:
        assert found.proposal == OUT and not preview.questions


def test_a_player_whom_a_submitted_report_does_not_name_is_available_with_a_mark():
    members = people(member("Arvo Testman", OUT, missed_last=3), member("Bruno Sample"))
    preview = see([("Other, Man", "Out", "Rest")], members)
    found = line(preview, "Arvo Testman")
    assert (found.kind, found.proposal, found.word) == (rows.CHANGE, FREE, rows.NOT_NAMED)
    assert "Out until now after 3 missed games" in found.note and "only lists who is not fully available" in found.note
    assert [row.name for _, row in preview.unlisted] == ["Other, Man", "Nobody, Listed"]


def test_a_team_that_has_not_submitted_stays_as_it_is():
    preview = see("NOT YET SUBMITTED", people(member("Arvo Testman", OUT, missed_last=3)))
    away = preview.sides[0]
    assert not away.ready and "has not submitted its report yet" in away.text and "not checked" in away.text
    assert not any(name.startswith("G1|away") for name in preview.pending) and preview.body["teams"]["BOS"] == "waiting"


def test_long_absences_and_roster_changes_are_only_compared():
    members = people(member("Arvo Testman", UNSURE, player_group="long_absence"), member("Bruno Sample", OUT, roster_status=OUT))
    preview = see([("Testman, Arvo", "Out", "Knee"), ("Sample, Bruno", "Probable", "Hip")], members)
    assert proposals(preview) == {"Arvo Testman": UNSURE, "Bruno Sample": OUT}
    assert all("It differs from the report" in one.note and one.kind == rows.COMPARED for one in preview.lines if one.found.side == "away")


@pytest.mark.parametrize("name", ["Testman, A", "Testman, Arvid", "Arvo, Testman", "Testmann, Arvo"])
def test_a_name_that_may_be_a_listed_player_is_asked_and_holds_the_team(name):
    preview = see([(name, "Out", "Knee")])
    question, = preview.questions
    assert not preview.sides[0].ready and "waits for your answer" in preview.sides[0].text and question.default is None
    assert line(preview, "Arvo Testman").kind == rows.ASK and not any("away" in key for key in preview.pending)
    yes = see([(name, "Out", "Knee")], answers={question.key: "id-Arvo Testman"})
    assert yes.sides[0].ready and proposals(yes)["Arvo Testman"] == OUT
    no = see([(name, "Out", "Knee")], answers={question.key: rows.NOBODY})
    assert no.sides[0].ready and proposals(no)["Arvo Testman"] == FREE and name in [row.name for _, row in no.unlisted]


def test_an_answer_about_a_name_is_used_again_only_for_the_same_players():
    first = see([("Testman, Arvid", "Out", "Knee")], answers={"name|BOS|Testman, Arvid": "id-Arvo Testman"})
    again = see([("Testman, Arvid", "Doubtful", "Knee")], before=[taken(first)], at="12/29/26 06:30 PM")
    assert again.sides[0].ready and proposals(again)["Arvo Testman"] == UNSURE
    more = people(*map(member, [*NAMES, "Artur Testman"]))
    other = see([("Testman, Arvid", "Doubtful", "Knee")], more, before=[taken(first)], at="12/29/26 06:30 PM")
    assert not other.sides[0].ready


def test_the_same_family_name_twice_in_a_team():
    members = people(member("Arvo Testman"), member("Otto Testman"))
    clear = see([("Testman, Otto", "Out", "Knee")], members)
    assert proposals(clear)["Otto Testman"] == OUT and proposals(clear)["Arvo Testman"] == FREE and not clear.questions
    asked = see([("Testman, O", "Out", "Knee")], members)
    assert len(asked.questions[0].options) == 3 and not asked.sides[0].ready


def test_father_and_son_without_the_suffix_are_asked():
    members = people(member("Arvo Testman"), member("Arvo Testman Jr."))
    assert not see([("Testman, Arvo", "Out", "Knee")], members).sides[0].ready
    clear = see([("Testman Jr., Arvo", "Out", "Knee")], members)
    assert proposals(clear) == {"Arvo Testman": FREE, "Arvo Testman Jr.": OUT} or not clear.sides[0].ready


def test_a_player_named_for_another_team_is_never_taken_for_healthy():
    other = game("MIA", "CHI", MIA=[("Testman, Arvo", "Out", "Trade Pending")], CHI=[("Ruhe, Ulf", "Out", "Rest")])
    preview = see([("Sample, Bruno", "Out", "Hip")], games=[other])
    question, = preview.questions
    assert "for MIA" in question.text and "Roster changes" in question.text and not preview.sides[0].ready
    answered = see([("Sample, Bruno", "Out", "Hip")], games=[other], answers={question.key: OUT})
    assert answered.sides[0].ready and proposals(answered)["Arvo Testman"] == OUT


def test_a_player_who_last_played_for_another_team_is_asked():
    season = [{"athlete_id": "id-Arvo Testman", "team_id": "MIA", "last_played": "2026-12-20"}]
    preview = see([("Sample, Bruno", "Out", "Hip")], season=season)
    assert "last played for MIA" in preview.questions[0].text and not preview.sides[0].ready


def test_two_rows_of_one_player_that_differ_are_asked():
    preview = see([("Testman, Arvo", "Out", "Knee"), ("Testman, Arvo", "Available", "Knee")])
    assert "twice" in preview.questions[0].text and not preview.sides[0].ready


def test_my_later_status_is_kept_and_an_earlier_one_is_replaced():
    members = people(member("Arvo Testman", UNSURE), member("Bruno Sample"))
    text = [("Testman, Arvo", "Out", "Knee")]
    later = see(text, members, saved=checked(members, AT + timedelta(minutes=5)))
    found, question = line(later, "Arvo Testman"), later.questions[0]
    assert (found.kind, found.proposal) == (rows.DECIDE, UNSURE) and later.sides[0].ready and question.default == rows.MINE
    chosen = see(text, members, saved=checked(members, AT + timedelta(minutes=5)), answers={question.key: rows.THEIRS})
    assert proposals(chosen)["Arvo Testman"] == OUT
    earlier = see(text, members, saved=checked(members, AT - timedelta(minutes=5)))
    assert proposals(earlier)["Arvo Testman"] == OUT and "older than this report" in line(earlier, "Arvo Testman").note


def test_a_newer_report_shows_only_what_is_new():
    text = [("Testman, Arvo", "Questionable", "Knee"), ("Sample, Bruno", "Out", "Hip")]
    first = see(text)
    assert {one.found.player["athlete_name"] for one in first.shown} == {*NAMES, "Zeno Heimer"}
    now = [member(name, status) for name, status in proposals(first).items()]
    saved = checked(now, AT + timedelta(minutes=10))
    second = see([("Testman, Arvo", "Out", "Knee"), text[1]], people(*now), saved=saved, before=[taken(first)], at="12/29/26 06:30 PM")
    assert [one.found.player["athlete_name"] for one in second.shown] == ["Arvo Testman"] and proposals(second)["Arvo Testman"] == OUT
    assert not second.questions  # What the last report set is not mine.


@pytest.mark.parametrize("hours", [0, 2])
def test_what_i_changed_after_a_report_survives_the_next_one_that_says_the_same(hours):
    first = see([("Testman, Arvo", "Questionable", "Knee")])
    now = [member(name, OUT if name == "Arvo Testman" else status) for name, status in proposals(first).items()]
    saved = checked(now, AT + timedelta(hours=hours))
    second = see([("Testman, Arvo", "Questionable", "Knee")], people(*now), saved=saved, before=[taken(first)], at="12/29/26 06:30 PM")
    assert line(second, "Arvo Testman").kind == rows.DECIDE and proposals(second)["Arvo Testman"] == OUT
    saved_again = checked(now, AT + timedelta(hours=hours))
    third = see([("Testman, Arvo", "Questionable", "Knee")], people(*now), saved=saved_again, before=[taken(first), taken(second)],
                at="12/29/26 07:30 PM")
    assert line(third, "Arvo Testman").kind == rows.SAME and not third.questions  # Asked once.
    fourth = see([("Testman, Arvo", "Available", "Knee")], people(*now), saved=saved, before=[taken(first), taken(second)], at="12/29/26 09:30 PM")
    assert proposals(fourth)["Arvo Testman"] == FREE and line(fourth, "Arvo Testman").fresh


def test_a_default_that_i_set_again_after_a_report_is_mine_too():
    """Out after missed games is his default, so the saved row does not say that I chose it. What the report had set does."""
    start = people(member("Arvo Testman", OUT, missed_last=4))
    first = see([("Sample, Bruno", "Out", "Hip")], start)
    now = people(member("Arvo Testman", OUT, missed_last=4))
    second = see([("Sample, Bruno", "Out", "Hip")], now, saved=checked(now, AT + timedelta(minutes=5)), before=[taken(first)], at="12/29/26 05:45 PM")
    assert line(second, "Arvo Testman").kind == rows.DECIDE and proposals(second)["Arvo Testman"] == OUT


def test_a_typed_flag_without_names_stays_until_i_say_otherwise():
    saved = {"G1": {"away_missing": "2+", "away_checked": False}}
    preview = see([("Testman, Arvo", "Out", "Knee")], saved=saved)
    assert not preview.sides[0].ready and "flag" in preview.sides[0].text
    assert see([("Testman, Arvo", "Out", "Knee")], saved=saved, answers={preview.questions[0].key: rows.THEIRS}).sides[0].ready


def test_a_back_to_back_uses_only_the_game_of_the_date():
    tomorrow = game("BOS", "MIA", day="12/30/2026", BOS=[("Sample, Bruno", "Out", "Rest")], MIA=[("Ruhe, Ulf", "Out", "Rest")])
    preview = see([("Testman, Arvo", "Out", "Knee")], games=[tomorrow])
    assert proposals(preview)["Bruno Sample"] == FREE and proposals(preview)["Arvo Testman"] == OUT


def test_the_button_changes_with_everything_it_would_do():
    text = [("Testman, Arvo", "Questionable", "Knee")]
    one = see(text)
    assert one.digest == see(text).digest
    assert len({one.digest, see([("Testman, Arvo", "Out", "Knee")]).digest, see(text, saved={"G1": {"line": 220.5}}).digest,
                see(text, people(member("Arvo Testman", OUT))).digest, see(text, at="12/29/26 05:45 PM").digest}) == 5


def test_a_game_that_is_not_in_the_report_is_named():
    made = read_text(report(game("MIA", "CHI", MIA=[("Ruhe, Ulf", "Out", "Rest")], CHI=[("Ruhe, Udo", "Out", "Rest")])))
    preview = rows.compare(made, DAY, GAMES, people(), {})
    assert not preview.ready and not preview.pending and all("is not in this report" in one.text for one in preview.sides)


@pytest.mark.parametrize(("listed", "named"), [
    ("Rui Santos", "Santos Silva, Rui"), ("Emil Probe-Fall", "Probe, Emil"), ("Rui Santos Silva", "Santos, Rui"), ("Emil Probe", "Probe-Fall, Emil"),
    ("Rui Santos", "SantosSilva, Rui"), ("Nene", "Nene, Hilario"), ("Ed Wu", "Rest Wu, Ed"), ("Ed Wu", "RestWu,Ed"), ("Alf Muster", "Mu?ser, Alf")])
def test_half_of_a_family_name_is_asked(listed, named):
    preview = see([(named, "Out", "Hip"), ("Other, Man", "Out", "Rest")], people(names=[listed, "Bruno Sample"]))
    assert preview.questions and not preview.sides[0].ready and line(preview, listed).kind == rows.ASK


def test_the_same_small_word_is_no_sign_of_the_same_family():
    preview = see([("Van Probe, Ulf", "Out", "Hip")], people(names=["Dario Van Muster"]))
    assert not preview.questions and [one.name for _, one in preview.unlisted][:1] == ["Van Probe, Ulf"]


@pytest.mark.parametrize("words", [["Probe- Out Injury/Illness - Left Knee;", "Fall, Emil Sprain"], ["Van Out Rest", "Muster, Dario"],
                                   ["Testman Out Rest", "Jr., Arvo"], ["Testman A Out Rest"], ["Testmann, Arvo OUT Rest"]])
def test_words_that_could_not_be_read_ask_about_the_player_they_may_mean(words):
    preview = see([("Sample, Bruno", "Out", "Hip"), *((one,) for one in words)])
    assert not preview.sides[0].ready and len(preview.questions) == 1 and "cannot read" in preview.questions[0].text


def test_a_second_row_in_another_spelling_is_asked():
    preview = see([("Testman, Arvo", "Available", "Hip"), ("Testman, Arv", "Out", "Hip")])
    question, = preview.questions
    assert not preview.sides[0].ready
    both = see([("Testman, Arvo", "Available", "Hip"), ("Testman, Arv", "Out", "Hip")], answers={question.key: "id-Arvo Testman"})
    assert not both.sides[0].ready and "twice" in both.questions[-1].text
    assert see([("Testman, Arvo", "Out", "Hip"), ("Testman, Arv", "Out", "Hip")]).sides[0].ready  # They say the same.


@pytest.mark.parametrize("name", ["Testman, Arvo", "Testman, A", "Testman, Arv"])
def test_a_player_named_for_the_opponent_is_asked(name):
    preview = see([("Sample, Bruno", "Out", "Rest")], phi=[(name, "Out", "Knee")])
    assert not preview.sides[0].ready and "for PHI" in preview.questions[0].text


def test_an_answer_counts_only_for_the_status_it_was_given_for():
    said = [("Testman, Arvo", "Out", "Knee")]
    later = AT + timedelta(minutes=5)
    unsure = people(member("Arvo Testman", UNSURE), member("Bruno Sample"))
    first = see(said, unsure, saved=checked(unsure, later))
    answers = {first.questions[0].key: rows.THEIRS}
    assert proposals(see(said, unsure, saved=checked(unsure, later), answers=answers))["Arvo Testman"] == OUT
    free = people(member("Arvo Testman", FREE), member("Bruno Sample"))
    assert proposals(see(said, free, saved=checked(free, later + timedelta(minutes=20)), answers=answers))["Arvo Testman"] == FREE


def test_a_name_that_is_new_and_not_listed_is_told_apart():
    first = see([("Other, Man", "Out", "Rest")])
    again = see([("Other, Man", "Out", "Rest"), ("Further, Man", "Out", "Hip")], before=[taken(first)], at="12/29/26 06:30 PM")
    assert [one.name for _, one in again.unlisted_new] == ["Further, Man"] and len(again.unlisted) == 3
