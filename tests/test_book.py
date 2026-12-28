"""The Book of Precedent through the commands a user runs: a sitting is held, judged and
entered, and a later sitting on the question is handed the ruling that stands. Every speech is
a script and every ruling follows a fixed rule: no key, no network, no cost."""

import json
import os
import re
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from book_standin import (
    ANOTHER,
    BEGAN,
    FIRST,
    IN_OTHER_WORDS,
    SIDES,
    TURNED,
    cbc,
    debate,
    flat,
    held_and_judged,
    judge,
    names,
    speeches,
)
from judge_standin import JudgeServer
from standin import StandInServer
from test_wording import CLAIMS_TOO_MUCH

from cbc import clerk, cli, precedent, printer, ruling, shelf
from cbc import judge as judging
from cbc import record as records
from cbc.flow import flow
from cbc.seats import SEATS
from cbc.sentences import split

RECORD_ONE = Path("sittings/one.json")
RULING_ONE = Path("rulings/one.claude-opus-5-6.json")
CASE_ONE = Path("book/case-001.json")


@pytest.fixture(autouse=True)
def in_its_own_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write(path, made):
    Path(path).write_text(json.dumps(made, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def fits(printed):
    """Every line fits the terminal, but for a command to copy or one lone path."""
    for line in printed.splitlines():
        alone = line.strip().startswith(cli.COMMAND_LABELS) or " " not in line.strip()
        assert len(line) <= printer.WIDTH or alone, line


def bodies(server):
    return [server.body(index) for index in range(len(server.requests))]


def papers(body):
    return [
        block
        for block in body["messages"][0]["content"]
        if isinstance(block, dict) and block["type"] == "document"
    ]


# --- The first ruling enters ----------------------------------------------------------------


def test_a_ruling_enters_and_says_what_it_settled():
    printed = held_and_judged("one", FIRST, "Cicero")
    assert "case-001: rulings/one.claude-opus-5-6.json" in printed
    assert "The best argued case was the one against this motion (clear)." in flat(printed)
    assert "It is the first to settle this question." in flat(printed)
    assert "The Book holds 1 case." in printed
    entry = precedent.entry_of(read(CASE_ONE))
    assert (entry["holds"], entry["question"], entry["turned"]) == ("against", "case-001", False)
    assert entry["table"] is None
    assert entry["record"]["speakers"] == ["stand-in"]
    assert [one["speaker"] for one in entry["rulings"]] == ["Cicero"] * 3
    fits(printed)


def test_entering_twice_changes_nothing():
    held_and_judged("one", FIRST, "Cicero")
    before = CASE_ONE.read_bytes()
    code, printed = cbc("book", "enter")
    said = f"No ruling was waiting to be entered. The Book holds 1 case. {shelf.STAND_IN}"
    assert (code, flat(printed)) == (0, said)
    assert CASE_ONE.read_bytes() == before


def test_enter_takes_no_file_names(capsys):
    with pytest.raises(SystemExit) as stopped:
        cbc("book", "enter", "rulings/one.json")
    assert stopped.value.code == 2
    capsys.readouterr()


def test_rulings_enter_in_the_order_they_were_judged_whatever_their_names():
    for name, motion, day in (("a", ANOTHER, 2), ("b", FIRST, 1)):
        judge(debate(name, motion, day=day)[2], names("Broad"), day=day)
    cbc("book", "enter")
    motions = [precedent.entry_of(read(path))["motion"] for path in sorted(Path("book").iterdir())]
    assert motions == [FIRST, ANOTHER]


# --- A later sitting on the question --------------------------------------------------------


def test_a_later_sitting_is_handed_the_ruling_as_its_second_paper():
    held_and_judged("one", FIRST, "Cicero")
    code, printed, path, server = debate("two", IN_OTHER_WORDS, day=1)
    assert code == 0
    for number, body in enumerate(bodies(server)):
        titles = [paper["title"] for paper in papers(body)]
        assert titles[:2] == ["The motion", "The past ruling: case-001"]
        assert len(titles) == 2 + number
        assert "The house keeps a Book of Precedent" in body["system"][0]["text"]
        assert (
            "the house's past ruling on this question" in body["messages"][0]["content"][0]["text"]
        )
    book = read(path)["book"]
    sent = [block["text"] for block in papers(server.body(0))[1]["source"]["content"]]
    assert sent == book["ruling"]["sentences"]
    assert read(path)["format"] == "cbc-record/2"
    assert records.verify(read(path)) == []
    assert "case-001 stands on this question, and every speaker is handed it." in flat(printed)
    assert "THE PAST RULING case-001" in flat(printed)
    fits(printed)


def test_the_paper_is_titled_by_the_case_that_stands():
    held_and_judged("one", ANOTHER, "Cicero")
    held_and_judged("two", FIRST, "Cicero", day=1)
    _, printed, path, server = debate("three", FIRST, day=2)
    assert read(path)["book"]["ruling"]["case"] == "case-002"
    for body in bodies(server):
        assert papers(body)[1]["title"] == "The past ruling: case-002"
    assert "THE PAST RULING case-002" in flat(printed)


def test_the_paper_names_no_speaker_and_no_seat():
    said = "Seat {Broad} took up seat B's point, and seats A and C let it pass."
    held_and_judged("one", FIRST, "Broad", reason=said)
    book = read(debate("two", FIRST, day=1)[2])["book"]
    text = book["ruling"]["text"]
    assert not re.search(r"(?i)\bseats? [abc]\b|\b[BC]\b", text)
    assert not [name for name in SEATS if name in text]
    assert text.count("supporter") >= 1 and "opponent" in text


def test_the_chair_asks_for_a_view_of_the_ruling_only_when_there_is_one():
    held_and_judged("one", FIRST, "Cicero")
    asked = {}
    for name, motion in (("two", IN_OTHER_WORDS), ("three", ANOTHER)):
        server = debate(name, motion, day=1)[3]
        asked[name] = [body["messages"][-1]["content"] for body in bodies(server)]
    with_ruling = ["follow" in str(call) and "overturn" in str(call) for call in asked["two"]]
    assert with_ruling == [True] * 3 + [False] * 3 + [True] * 3
    assert not any("overturn" in str(call) for call in asked["three"])


def test_a_pin_on_the_ruling_is_checked_shown_and_counted():
    held_and_judged("one", FIRST, "Cicero")
    script = speeches(
        ("Broad", "opening", "best argued case"),
        ("Broad", "closing", "margin was clear"),
        ("Cicero", "opening", "deciding reason"),
    )
    _, printed, path, _ = debate("two", FIRST, day=1, script=script)
    pin = read(path)["speeches"][0]["segments"][0]["pins"][0]
    assert (pin["paper"], pin["check"], pin["words"]) == (
        "ruling",
        "exact",
        "The judge found that the best argued case was the one against that motion.",
    )
    assert '[1] read back from the past ruling, sentence 2: "The judge found' in flat(printed)
    assert "3 speeches read back the past ruling (Broad 2, Cicero 1)." in flat(printed)
    # A sentence of the ruling is nobody's speech, so it is not among those read back.
    assert "0 of 9 speeches read back another speaker." in flat(printed)
    # The replay is drawn from the record alone, so it needs no Book.
    shutil.rmtree("book")
    replayed = cbc("replay", path)[1]
    assert "THE PAST RULING case-001" in flat(replayed)
    assert "3 speeches read back the past ruling" in flat(replayed)


def test_a_pin_on_the_ruling_that_could_not_be_placed_is_no_reading_back():
    held_and_judged("one", FIRST, "Cicero")
    script = speeches(("Broad", "opening", "best argued case"))
    record = read(debate("two", FIRST, day=1, script=script)[2])
    assert flow(record)["past_ruling"] == {"Broad": 1}
    record["speeches"][0]["segments"][0]["pins"][0]["check"] = "unresolved"
    assert flow(record)["past_ruling"] == {}


def test_a_sitting_nobody_reads_the_ruling_back_in_says_so():
    held_and_judged("one", FIRST, "Cicero")
    assert "No speech read back the past ruling." in debate("two", FIRST, day=1)[1]


def test_a_changed_word_of_the_past_ruling_is_caught_in_the_record():
    held_and_judged("one", FIRST, "Cicero")
    script = speeches(("Broad", "opening", "best argued case"))
    path = debate("two", FIRST, day=1, script=script)[2]
    record = read(path)
    past = record["book"]["ruling"]
    past["text"] = past["text"].replace("against that motion", "for that motion")
    past["sentences"][1] = past["sentences"][1].replace("against", "for")
    write(path, record)
    code, printed = cbc("verify", path)
    assert code == 1
    assert "speech 1 (Broad, opening), pin 1" in flat(printed)


@pytest.mark.parametrize(
    "change",
    [
        lambda book: book.pop("handed"),
        lambda book: book.update(handed="yes"),
        lambda book: book.update(turned=None),
        lambda book: book.update(question=""),
        lambda book: book["ruling"].pop("sha256"),
        lambda book: book["ruling"].update(sha256="0"),
        lambda book: book["ruling"].update(version=0),
        lambda book: book["ruling"].update(version=True),
        lambda book: book["ruling"].update(stands="neither"),
        lambda book: book["ruling"].update(text="It was so."),
        lambda book: book.update(ruling=None),
        lambda book: book.update(extra=1),
        lambda book: book.pop("words"),
        lambda book: book.update(words=None),
        lambda book: book.update(words="0"),
        lambda book: book.update(question="case-1"),
        lambda book: book.update(question="case-001\x1b[2J"),
        lambda book: book["ruling"].update(case="case-001\x1b[2J"),
        lambda book: book.update(first_motion=""),
        lambda book: book.update(first_motion=None),
        lambda book: book.update(first_motion=5),
        lambda book: book.update(question=None),
        lambda book: book.update(question=None, first_motion=None, ruling=None, handed=False),
        lambda book: book.update(told={"flag": "apart", "of": "case-001"}),
        lambda book: book.update(told={"flag": "same"}),
        lambda book: book.update(told={"flag": "same", "of": "the first"}),
        lambda book: book.update(told="same"),
    ],
)
def test_a_record_whose_book_part_is_not_whole_does_not_verify(change):
    held_and_judged("one", FIRST, "Cicero")
    path = debate("two", FIRST, day=1)[2]
    record = read(path)
    change(record["book"])
    assert records.verify(record) != []


def test_a_record_cannot_drop_or_gain_the_book_part():
    held_and_judged("one", FIRST, "Cicero")
    later, first = read(debate("two", FIRST, day=1)[2]), read(RECORD_ONE)
    assert records.verify(later | {"format": "cbc-record/1"}) != []
    assert records.verify({part: later[part] for part in later if part != "book"}) != []
    assert records.verify(first | {"format": "cbc-record/2"}) != []


# --- Without the ruling ---------------------------------------------------------------------


def test_a_sitting_on_a_question_the_book_does_not_hold_is_as_it_was_before_the_book():
    _, printed, alone, server = debate("alone", ANOTHER)
    kept = Path(alone).read_bytes()
    Path(alone).unlink()  # The same motion begun in the same second would be refused.
    held_and_judged("one", FIRST, "Cicero")
    _, later, beside, again = debate("beside", ANOTHER)
    assert kept == Path(beside).read_bytes()
    assert bodies(server) == bodies(again)
    assert printed.replace("alone", "beside") == later
    assert read(beside)["format"] == "cbc-record/1"
    assert "book" not in read(beside)


def test_unseen_sends_exactly_what_a_sitting_with_no_book_sends():
    _, _, _, server = debate("alone", IN_OTHER_WORDS)
    held_and_judged("one", FIRST, "Cicero")
    code, printed, path, unseen = debate("unseen", IN_OTHER_WORDS, "--unseen", day=1)
    assert code == 0
    assert [request.content for request in server.requests] == [
        request.content for request in unseen.requests
    ]
    book = read(path)["book"]
    assert (book["handed"], book["ruling"]["case"]) == (False, "case-001")
    assert "This sitting is held without it: no speaker is told of it." in flat(printed)
    assert "THE PAST RULING" not in printed
    assert "read back the past ruling" not in flat(printed)
    assert records.verify(read(path)) == []


def test_a_pin_on_a_ruling_no_speaker_was_handed_is_caught():
    held_and_judged("one", FIRST, "Cicero")
    script = speeches(("Broad", "opening", "best argued case"))
    record = read(debate("two", FIRST, day=1, script=script)[2])
    record["book"]["handed"] = False
    (fault,) = records.verify(record)
    assert fault.endswith("it points at a past ruling, and no speaker was handed one")


def test_a_stopped_sitting_carries_on_from_its_record_with_no_book_there():
    held_and_judged("one", FIRST, "Cicero")
    script = speeches(("Cicero", "closing", "margin was clear"))
    whole = debate("whole", FIRST, day=1, script=script)
    all_nine = read(whole[2])["speeches"]
    Path(whole[2]).unlink()  # The same motion begun in the same second would be refused.
    _, printed, path, first = debate(
        "two", FIRST, day=1, script=[*script[:4], script[4] | {"cut_off": True}]
    )
    assert len(read(path)["speeches"]) == 4
    shutil.rmtree("book")
    server = StandInServer(script[4:])
    code, printed = cbc("debate", "--resume", path, client=server.client())
    assert code == 0, printed
    assert "THE PAST RULING case-001" in flat(printed)
    assert bodies(first)[:4] + bodies(server) == bodies(whole[3])
    assert read(path)["speeches"] == all_nine


def test_the_judge_and_the_clerk_are_sent_nothing_about_the_book():
    held_and_judged("one", FIRST, "Cicero")
    # The same nine speeches, held with the past ruling on the table and without it.
    handed = read(debate("handed", IN_OTHER_WORDS, day=1)[2])
    unseen = read(debate("unseen", IN_OTHER_WORDS, "--unseen", day=2)[2])
    assert handed["book"]["handed"] and not unseen["book"]["handed"]
    key = dict(zip("ABC", SEATS, strict=True))
    settings = {"model": "claude-haiku-5-5", "effort": "medium"}
    assert judging.transcript(handed, key) == judging.transcript(unseen, key)
    assert clerk.listing_request(handed, settings) == clerk.listing_request(unseen, settings)
    # A whole judging of the sitting that was handed it sends no word of the ruling either.
    server = JudgeServer(*[names("Cicero")] * 3)
    assert cbc("judge", "sittings/handed.json", client=server.client())[0] == 0
    sent = b"".join(request.content for request in server.requests).decode("utf-8")
    for sentence in handed["book"]["ruling"]["sentences"]:
        assert sentence not in sent
    assert "Precedent" not in sent and "case-001" not in sent


# --- Following, overturning, and being made without it --------------------------------------


def test_a_ruling_the_same_way_follows_and_the_other_way_overturns():
    held_and_judged("one", FIRST, "Cicero")
    printed = held_and_judged("two", IN_OTHER_WORDS, "Cicero", day=1)
    assert "It follows case-001." in flat(printed)
    assert "case-001, version 2: followed by case-002." in printed
    # Turned round, the case for the motion is the same side of the question.
    printed = held_and_judged("three", TURNED, "Broad", day=2)
    assert "It follows case-001." in flat(printed)
    printed = held_and_judged("four", FIRST, "Broad", day=3)
    assert "It overturns case-001." in flat(printed)
    assert "case-001, version 4: overturned by case-004." in printed
    changes = [version["change"] for version in read(CASE_ONE)["versions"]]
    assert changes == ["entered", "followed", "followed", "overturned"]
    assert "case-004 stands." in cbc("book", "show")[1]
    assert cbc("book", "check")[0] == 0
    # And the next sitting is handed the ruling that stands now.
    assert read(debate("five", FIRST, day=4)[2])["book"]["ruling"]["case"] == "case-004"


def test_a_ruling_made_without_the_one_that_stands_does_not_move_it():
    held_and_judged("one", FIRST, "Cicero")
    printed = held_and_judged("two", IN_OTHER_WORDS, "Broad", "--unseen", day=1)
    assert (
        "case-001 stood when it entered, and its speakers were not handed it. It went the other "
        "way, and neither follows case-001 nor overturns it." in flat(printed)
    )
    assert len(read(CASE_ONE)["versions"]) == 1
    assert "case-001 stands." in cbc("book", "show")[1]


def test_a_sitting_held_before_the_book_knew_the_question_is_entered_as_made_without_it():
    # Both sittings were held before either was judged, as the first two in this repository were.
    first, second = debate("one", FIRST)[2], debate("two", FIRST, day=1)[2]
    judge(first, names("Cicero"))
    judge(second, names("Cicero"), day=1)
    printed = cbc("book", "enter")[1]
    assert "case-001 stood when it entered, and its speakers were not handed it." in flat(printed)
    assert "It went the same way" in flat(printed)
    assert precedent.entry_of(read("book/case-002.json"))["question"] == "case-001"


def test_a_ruling_that_did_not_survive_the_swap_settles_nothing_and_is_handed_to_nobody():
    path = debate("one", FIRST)[2]
    judge(path, names("Cicero"), names("Broad"), names("Cicero"))
    code, printed = cbc("book", "enter")
    assert code == 0
    assert "It settles nothing: the named speaker did not survive the swap." in flat(printed)
    entry = precedent.entry_of(read(CASE_ONE))
    assert (entry["holds"], entry["reason"], entry["reason_left_out"]) == (None, None, None)
    _, printed, later, server = debate("two", FIRST, day=1)
    assert "the house has met this question before (case-001), and nothing stands" in flat(printed)
    assert read(later)["book"]["ruling"] is None
    assert len(papers(server.body(0))) == 1
    # That sitting may settle it.
    judge(later, names("Broad"), day=1)
    assert "It is the first to settle this question." in flat(cbc("book", "enter")[1])


NOT_ONE_WAY = [names("Cicero"), names("Cicero", SIDES | {"Cicero": "for"}), names("Cicero")]


@pytest.mark.parametrize(
    ("policies", "why"),
    [
        ([names("Cicero"), names("Cicero"), names("Broad")], "did not hold under the same key"),
        (NOT_ONE_WAY, "the judge read the named speaker's side as against, then for, then against"),
        ([names("Omnibus")] * 3, "the named speaker argued neither side"),
    ],
)
def test_each_way_of_settling_nothing_says_why(policies, why):
    judge(debate("one", FIRST)[2], *policies)
    printed = flat(cbc("book", "enter")[1])
    assert "It settles nothing: " in printed and why in printed
    assert precedent.entry_of(read(CASE_ONE))["holds"] is None
    assert cbc("book", "check")[0] == 0


def test_a_ruling_by_the_model_a_judge_falls_back_to_settles_nothing():
    def stepped_in(body):
        return names("Cicero")(body) | {"model": "claude-opus-5-5"}

    path = debate("one", FIRST)[2]
    judge(path, names("Cicero"), stepped_in, names("Cicero"))
    printed = cbc("book", "enter")[1]
    assert precedent.entry_of(read(CASE_ONE))["holds"] is None
    why = "It settles nothing: ruling 2 was made by claude-opus-5-5, a fallback for the judge."
    assert why in flat(printed)


# --- What is left out -----------------------------------------------------------------------


def test_a_ruling_whose_record_is_not_there_is_left_out_with_the_reason():
    judge(debate("one", FIRST)[2], names("Cicero"))
    RECORD_ONE.rename("elsewhere.json")
    code, printed = cbc("book", "enter")
    assert "Left out of the Book: 1 file." in printed
    assert "its record was not found at sittings/one.json, and the Book needs it" in flat(printed)
    assert not CASE_ONE.exists()
    fits(printed)


def test_a_ruling_that_does_not_hold_is_left_out_with_the_reason():
    path = judge(debate("one", FIRST)[2], names("Cicero"))
    sheet = read(path)
    sheet["rulings"][0]["key"] = dict(zip("ABC", ("Broad", "Broad", "Cicero"), strict=True))
    write(path, sheet)
    code, printed = cbc("book", "enter")
    assert "Left out of the Book: 1 file." in printed
    assert not CASE_ONE.exists()


def test_a_second_judging_of_a_sitting_is_left_out():
    judge(debate("one", FIRST)[2], names("Cicero"))
    again = read(RULING_ONE)
    again["judged"] = "2027-02-01T00:00:00Z"
    write("rulings/again.json", again)
    printed = cbc("book", "enter")[1]
    assert "The Book holds 1 case." in printed
    assert "rulings/again.json" in printed


def test_a_judging_that_would_replace_one_in_the_book_is_left_out():
    held_and_judged("one", FIRST, "Cicero")
    # The same sitting, with a ruling file that says it was judged before the one in the Book.
    earlier = read(RULING_ONE)
    earlier["judged"] = "2027-01-04T09:30:00Z"
    write("rulings/earlier.json", earlier)
    code, printed = cbc("book", "enter")
    assert "its sitting is in the Book already, as case-001" in flat(printed)
    assert "The Book holds 1 case." in printed
    # The one in the Book is no longer the first judging of its sitting. Nothing is wrong with
    # it, so check says so and does not call it a fault.
    code, printed = cbc("book", "check")
    assert code == 0
    assert "case-001: another judging of its sitting is in rulings/ too" in flat(printed)


def test_a_case_whose_ruling_file_no_longer_counts_on_its_own_is_a_fault():
    held_and_judged("one", FIRST, "Cicero")
    RULING_ONE.rename("rulings/one.rescued.txt")
    Path("elsewhere").mkdir()
    shutil.copy("rulings/one.rescued.txt", "elsewhere/one.json")
    case = read(CASE_ONE)
    precedent.entry_of(case)["ruling"]["file"] = "elsewhere/one.json"
    write(CASE_ONE, case)
    code, printed = cbc("book", "check")
    assert code == 1
    assert "case-001: its ruling file no longer counts: it is not in rulings/" in flat(printed)


def test_a_sitting_handed_a_ruling_this_book_does_not_hold_is_left_out():
    held_and_judged("one", FIRST, "Cicero")
    judge(debate("two", IN_OTHER_WORDS, day=1)[2], names("Cicero"), day=1)
    # The Book is made again, and its first ruling gives another reason than the one handed out.
    shutil.rmtree("book")
    RULING_ONE.unlink()
    judge(RECORD_ONE, names("Cicero", reason="It left no point standing."))
    code, printed = cbc("book", "enter")
    assert code == 1
    assert "the past ruling in its record is not case-001 as this Book has it" in flat(printed)
    assert "The Book holds 1 case." in printed


def test_a_past_ruling_on_another_question_is_not_taken_for_one_on_this():
    held_and_judged("one", FIRST, "Cicero")
    held_and_judged("map", ANOTHER, "Broad", day=1)
    record = read(debate("two", FIRST, day=2)[2])
    cases = [read(CASE_ONE), read("book/case-002.json")]
    assert precedent._where_it_belongs(cases, record, "case-003")[0] == "case-001"
    record["book"]["question"] = "case-002"
    with pytest.raises(ValueError, match="another question than case-002 asks in this Book"):
        precedent._where_it_belongs(cases, record, "case-003")
    record["book"]["first_motion"] = ANOTHER
    with pytest.raises(ValueError, match="the past ruling in its record is not case-001"):
        precedent._where_it_belongs(cases, record, "case-003")


def test_a_record_that_names_what_this_book_does_not_hold_is_refused_in_plain_words():
    held_and_judged("one", FIRST, "Cicero")
    held_and_judged("two", IN_OTHER_WORDS, "Cicero", day=1)
    record = read(debate("three", TURNED, day=2)[2])
    cases = [read(CASE_ONE), read("book/case-002.json")]
    not_there = "the past ruling in its record is not case-001 as this Book has it"

    def refused(record, cases, why):
        with pytest.raises(ValueError, match=why):
            precedent._where_it_belongs(cases, record, "case-003")

    later = json.loads(json.dumps(record))
    later["book"]["ruling"]["version"] = 9
    refused(later, cases, not_there)
    empty = json.loads(json.dumps(cases))
    precedent.entry_of(empty[0]).update(holds=None)
    refused(record, empty, not_there)
    # case-002 is in the Book, but the question it is on is case-001's.
    record["book"]["question"] = "case-002"
    refused(record, cases, "its record was held on case-002, no question of this Book")


def test_the_reason_is_the_first_rulings_and_every_margin_is_kept_and_shown():
    policies = [
        names("Cicero", margin=margin, reason=f"The {which} reason.")
        for which, margin in (("first", "narrow"), ("second", "clear"), ("third", "clear"))
    ]
    judge(debate("one", FIRST)[2], *policies)
    printed = cbc("book", "enter")[1]
    entry = precedent.entry_of(read(CASE_ONE))
    assert entry["reason"] == "The first reason."
    assert "(narrow, then clear, then clear)" in flat(printed)
    handed = read(debate("two", FIRST, day=1)[2])["book"]["ruling"]["text"]
    assert "The margins were narrow, then clear, then clear." in handed
    assert [one["margin"] for one in entry["rulings"]] == ["narrow", "clear", "clear"]
    shown = flat(cbc("book", "show", "1")[1])
    assert "the first: Cicero, against (narrow)" in shown
    assert "the third, with the letters of the first: Cicero, against (clear)" in shown


def test_no_entry_is_built_from_what_does_not_hold_or_is_unfinished(monkeypatch):
    judge(debate("one", FIRST)[2], names("Cicero"))
    sheet, ruled, held = read(RULING_ONE), RULING_ONE.read_bytes(), RECORD_ONE.read_bytes()
    assert precedent.new_entry([], sheet, "one", ruled, held)["holds"] == "against"
    with pytest.raises(ValueError, match="it does not hold: "):
        precedent.new_entry([], sheet, "one", ruled, held + b"\n")
    with monkeypatch.context() as patched:
        patched.setattr(precedent, "verify", lambda record: ["a pin of it has moved"])
        with pytest.raises(ValueError, match="it does not hold: a pin of it has moved"):
            precedent.new_entry([], sheet, "one", ruled, held)
    with pytest.raises(ValueError, match="it is unfinished"):
        precedent.new_entry([], sheet | {"rulings": sheet["rulings"][:2]}, "one", ruled, held)


def test_a_judge_other_than_the_plans_is_left_out_and_named():
    path = debate("one", FIRST)[2]
    server = JudgeServer(*[names("Cicero")] * 3)
    code, printed = cbc("judge", path, "--effort", "low", client=server.client())
    assert code == 0, printed
    printed = cbc("book", "enter")[1]
    said = "it was judged by claude-opus-5-6 at effort low; the Book takes claude-opus-5-6 at"
    assert said in flat(printed)
    assert "--effort" not in printed


def test_an_unfinished_ruling_is_left_out():
    path = judge(debate("one", FIRST)[2], names("Cicero"))
    sheet = read(path)
    sheet["rulings"] = sheet["rulings"][:2]
    write(path, sheet)
    printed = cbc("book", "enter")[1]
    assert "unfinished" in printed
    assert not CASE_ONE.exists()


@pytest.mark.parametrize("command", ["enter", "show", "show 1", "find", "check"])
def test_every_book_screen_says_when_its_rulings_are_a_stand_ins(command):
    held_and_judged("one", FIRST, "Cicero")
    printed = cbc("book", *command.split(), *([FIRST] if command == "find" else []))[1]
    assert "This Book holds rulings by a stand-in for Claude" in flat(printed)


def test_live_and_stand_in_rulings_never_share_a_book(monkeypatch):
    held_and_judged("one", FIRST, "Cicero")
    path = debate("two", ANOTHER, day=1)[2]
    judge(path, names("Broad"), day=1)
    sheet_file = Path("rulings/two.claude-opus-5-6.json")
    monkeypatch.setattr(ruling, "faults", lambda *args: [])
    write(sheet_file, read(sheet_file) | {"provenance": "live"})
    printed = cbc("book", "enter")[1]
    assert "it is live, and the Book holds stand-in rulings" in flat(printed)
    # In an empty Book, the live one goes in and the stand-in stays out.
    shutil.rmtree("book")
    printed = cbc("book", "enter")[1]
    assert "it is stand-in, and the Book holds live rulings" in flat(printed)
    assert precedent.entry_of(read(CASE_ONE))["provenance"] == "live"


def test_a_live_sitting_is_never_handed_a_stand_ins_ruling(monkeypatch):
    held_and_judged("one", FIRST, "Cicero")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-real-key")
    code, printed = cbc("debate", FIRST, "--out", "sittings/live.json")
    assert code == 2
    assert "A live sitting cannot be handed one." in flat(printed)
    assert not Path("sittings/live.json").exists()


# --- Before anything is spent ---------------------------------------------------------------


NEAR = "This house thinks questions teach us more than lessons do."


def test_a_motion_that_may_be_an_old_question_stops_before_a_request_is_sent():
    held_and_judged("one", FIRST, "Cicero")
    code, printed, path, server = debate("two", NEAR, day=1)
    assert (code, server.requests, path.exists()) == (2, [], False)
    assert "Nothing was sent or spent." in printed
    fits(printed)
    # Each of the three ways on works as the screen gives it.
    by_hand = "said by hand"
    for day, (flags, question, said) in enumerate(
        (
            (["--same", "case-001"], "case-001", f"was {by_hand} (--same case-001)."),
            (["--reversed", "case-001"], "case-001", f"was {by_hand} (--reversed case-001)."),
            (["--apart"], None, "set apart by hand from case-001, which shares words with"),
        ),
        1,
    ):
        code, printed, path, server = debate(f"two{flags[0]}", NEAR, *flags, day=day)
        record = read(path)
        assert (code, record["book"]["question"]) == (0, question)
        assert record["book"]["told"] == {"flag": flags[0][2:], "of": "case-001"}
        assert records.verify(record) == []
        assert said in flat(printed)
        assert said in flat(cbc("replay", path)[1])
        fits(printed)
    # A question a person sets apart opens its own. The Book says what it shares, and who said
    # that it is another.
    judge(path, names("Broad"), day=3)
    printed = flat(cbc("book", "enter")[1])
    said = "It opens a question of its own, though it shares words with case-001 (questions, "
    assert said in printed
    assert precedent.entry_of(read("book/case-002.json"))["question"] == "case-002"
    shown = flat(cbc("book", "show", "2")[1])
    assert "It shares words with case-001, and was set apart from it by hand (--apart)." in shown
    assert cbc("book", "check")[0] == 0


def test_a_sitting_set_apart_sends_exactly_what_one_with_no_book_sends():
    _, _, alone, server = debate("alone", NEAR)
    Path(alone).unlink()
    held_and_judged("one", FIRST, "Cicero")
    _, printed, path, apart = debate("apart", NEAR, "--apart", day=1)
    assert [request.content for request in server.requests] == [
        request.content for request in apart.requests
    ]
    assert read(path)["book"]["ruling"] is None


def test_a_question_said_by_hand_is_shown_with_its_case():
    held_and_judged("one", FIRST, "Cicero")
    held_and_judged("two", NEAR, "Cicero", "--reversed", "case-001", day=1)
    shown = flat(cbc("book", "show", "2")[1])
    assert "That it asks this question was said by hand (--reversed case-001)." in shown
    assert "said by hand" not in flat(cbc("book", "show", "1")[1])


def test_a_book_that_does_not_hold_stops_a_sitting_before_a_request():
    held_and_judged("one", FIRST, "Cicero")
    case = read(CASE_ONE)
    case["versions"][0]["entry"]["holds"] = "for"
    write(CASE_ONE, case)
    code, printed, path, server = debate("two", FIRST, day=1)
    assert (code, server.requests, path.exists()) == (2, [], False)
    assert "The Book in book/ does not hold" in printed


def test_changed_words_stop_a_sitting_on_a_question_in_the_book_and_no_other(monkeypatch):
    held_and_judged("one", FIRST, "Cicero")
    monkeypatch.setattr(precedent, "NOTHING_TO_PRINT", "it is empty")
    code, printed, _, server = debate("two", FIRST, day=1)
    assert (code, server.requests) == (2, [])
    assert "have changed since they were frozen" in flat(printed)
    assert debate("three", ANOTHER, day=1)[0] == 0


@pytest.mark.parametrize("what", ["the words", "the plan"])
def test_what_was_frozen_and_moved_stops_every_command_that_would_add_to_the_book(
    what, monkeypatch
):
    held_and_judged("one", FIRST, "Cicero")
    later = debate("two", FIRST, day=1)[2]
    judge(later, names("Cicero"), day=3)
    if what == "the words":
        monkeypatch.setattr(precedent, "NOTHING_TO_PRINT", "it is empty")
        said = "the words put to the speakers have changed since they were frozen"
    else:
        Path("docs").mkdir()
        Path(precedent.PLAN).write_text("Another plan.", encoding="utf-8")
        said = "docs/book-plan.md has changed since it was frozen"
    code, printed = cbc("book", "enter")
    assert (code, f"Nothing was entered: {said}." in flat(printed)) == (1, True)
    assert not Path("book/case-002.json").exists()
    code, printed = cbc("book", "find", FIRST)
    assert (code, said in flat(printed)) == (2, True)
    code, printed, _, server = debate("three", FIRST, day=4)
    assert (code, server.requests, said in flat(printed)) == (2, [], True)
    # A motion the Book holds nothing on, and one set apart, are handed nothing, so they go on.
    assert cbc("book", "find", ANOTHER)[0] == 0
    assert debate("apart", NEAR, "--apart", day=5)[0] == 0


def test_a_paper_in_earlier_words_still_enters_and_check_says_so(monkeypatch):
    held_and_judged("one", FIRST, "Cicero")
    later = debate("two", FIRST, day=1)[2]
    judge(later, names("Cicero"), day=1)
    # A later version of the program puts a past ruling in other words, and freezes them.
    given = {**precedent._REASON, "given": "The judge gave this reason: {reason}"}
    monkeypatch.setattr(precedent, "_REASON", given)
    monkeypatch.setattr(
        precedent, "FROZEN", precedent.FROZEN | {precedent.INSTRUCTIONS: precedent.words_sha256()}
    )
    code, printed = cbc("book", "enter")
    assert (code, "It follows case-001." in flat(printed)) == (0, True)
    code, printed = cbc("book", "check")
    assert code == 0
    assert "case-002: the past ruling its speakers were handed was put in earlier" in flat(printed)
    # Its case, its version and their checksum are still compared.
    for part, value in (("version", 2), ("sha256", "0" * 64), ("stands", "for")):
        record = read(later)
        record["book"]["ruling"][part] = value
        with pytest.raises(ValueError, match="is not case-001 as this Book has it"):
            precedent._where_it_belongs([read(CASE_ONE)], record, "case-002")


def test_a_paper_in_todays_words_is_compared_word_for_word():
    held_and_judged("one", FIRST, "Cicero")
    record = read(debate("two", FIRST, day=1)[2])
    paper = record["book"]["ruling"]
    paper["text"] = paper["text"].replace("The margin was clear", "The margin was decisive")
    paper["sentences"] = split(paper["text"])
    assert records.verify(record) == []  # The record agrees with itself.
    with pytest.raises(ValueError, match="is not case-001 as this Book has it"):
        precedent._where_it_belongs([read(CASE_ONE)], record, "case-002")


def test_a_sitting_is_not_carried_on_in_other_words_than_it_began_with(monkeypatch):
    held_and_judged("one", FIRST, "Cicero")
    script = speeches()
    for name, flags, code in (("handed", [], 2), ("kept", ["--unseen"], 0)):
        cut = [*script[:4], script[4] | {"cut_off": True}]
        path = debate(name, FIRST, *flags, day=1 + code, script=cut)[2]
        with monkeypatch.context() as patched:
            patched.setattr(precedent, "NOTHING_TO_PRINT", "it is empty")
            server = StandInServer(script[4:])
            ended, printed = cbc("debate", "--resume", path, client=server.client())
        assert (ended, len(server.requests)) == (code, 0 if code else 5), printed
        assert ("it would be held in two wordings" in flat(printed)) == bool(code)


def test_a_change_still_to_be_written_stops_a_sitting_and_enter_writes_it():
    held_and_judged("one", FIRST, "Cicero")
    before = CASE_ONE.read_bytes()
    held_and_judged("two", FIRST, "Broad", day=1)
    after = read(CASE_ONE)
    # As a run that was killed between the two files leaves it.
    CASE_ONE.write_bytes(before)
    code, printed, _, server = debate("three", FIRST, day=2)
    assert (code, server.requests) == (2, [])
    assert "Enter it with: cbc book enter" in printed
    code, printed = cbc("book", "find", FIRST)
    assert (code, "a change still to be written" in flat(printed)) == (2, True)
    code, printed = cbc("book", "check")
    assert code == 1
    assert "its file does not say yet that it was overturned by case-002" in flat(printed)
    code, printed = cbc("book", "enter")
    assert (code, "case-001, version 2: overturned by case-002." in printed) == (0, True)
    assert [version["change"] for version in read(CASE_ONE)["versions"]] == [
        version["change"] for version in after["versions"]
    ]
    assert cbc("book", "check")[0] == 0


# --- find and show --------------------------------------------------------------------------


def test_find_prints_what_a_sitting_would_be_handed():
    held_and_judged("one", FIRST, "Cicero")
    code, printed = cbc("book", "find", TURNED)
    assert code == 0
    handed = read(debate("two", TURNED, day=1)[2])["book"]["ruling"]["text"]
    assert flat(handed) in flat(printed)
    fits(printed)


def test_find_says_when_it_holds_nothing_and_how_it_looked():
    held_and_judged("one", FIRST, "Cicero")
    code, printed = cbc("book", "find", ANOTHER)
    assert code == 0
    assert "The Book holds nothing on this motion. It is searched by words" in flat(printed)


def test_find_asks_as_a_sitting_would_and_takes_the_same_flags():
    held_and_judged("one", FIRST, "Cicero")
    code, printed = cbc("book", "find", NEAR)
    assert (code, "--reversed case-001" in printed) == (2, True)
    code, printed = cbc("book", "find", NEAR, "--reversed", "case-001")
    assert (code, "so the ruling stands for it." in flat(printed)) == (0, True)
    assert cbc("book", "find", " ")[0] == 2


def test_show_counts_the_returns_in_two_arms():
    held_and_judged("one", FIRST, "Cicero")
    held_and_judged("two", IN_OTHER_WORDS, "Broad", "--unseen", day=1)
    held_and_judged("three", IN_OTHER_WORDS, "Cicero", day=2)
    held_and_judged("four", TURNED, "Broad", day=3)
    code, printed = cbc("book", "show")
    said = flat(printed)
    assert code == 0
    assert "THE BOOK OF PRECEDENT 4 cases on 1 question" in said
    assert "with that ruling on the table: the house ruled the same way in 2 of 2 sittings" in said
    assert "without it: the house ruled the same way in 0 of 1 sitting" in said
    assert "asked the other way round: 1 of 1 sitting" in said
    assert "%" not in printed
    assert "It never says that the motion is true or false." in said
    fits(printed)


def test_show_compares_each_return_with_the_ruling_it_met_and_leaves_out_what_settled_nothing():
    held_and_judged("one", FIRST, "Cicero")
    # Three sittings are handed case-001. The first to be judged settles nothing, the second
    # overturns it, and by the third it no longer stands. That is only the order they are judged
    # in, so the third is still counted against the ruling it was handed.
    later = [debate(name, FIRST, day=day)[2] for day, name in enumerate(("b", "c", "d"), 1)]
    judge(later[0], names("Cicero"), names("Broad"), names("Cicero"), day=4)
    judge(later[1], names("Broad"), day=5)
    judge(later[2], names("Broad"), day=6)
    cbc("book", "enter")
    said = flat(cbc("book", "show")[1])
    assert "with that ruling on the table: the house ruled the same way in 0 of 2 sittings." in said
    assert "- 1 sitting that settled nothing, counted in neither figure" in said
    assert "without it: no sitting that settled the question." in said
    assert "case-002, with case-001: settled nothing" in said
    assert "case-004, with case-001: the other way" in said


def test_show_of_an_empty_book_and_of_a_case_that_is_not_there():
    assert cbc("book", "show") == (0, "The Book is empty: there is no case in book/.\n")
    assert cbc("book", "show", "1")[0] == 1
    held_and_judged("one", FIRST, "Cicero")
    code, printed = cbc("book", "show", "7")
    assert (code, printed) == (1, "The Book holds no case 7.\n")


def test_show_prints_one_case_whole():
    held_and_judged("one", FIRST, "Cicero")
    script = speeches(("Omnibus", "opening", "margin was clear"))
    held_and_judged("two", TURNED, "Cicero", day=1, script=script)
    code, printed = cbc("book", "show", "case-002")
    said = flat(printed)
    assert code == 0
    for words in (
        f"Motion: {TURNED}",
        "Question: case-001, asked the other way round from there",
        "It overturns case-001.",
        "the first: Cicero, against (clear)",
        "the second, with every speaker under another letter: Cicero, against (clear)",
        "the third, with the letters of the first: Cicero, against (clear)",
        "Its speakers were handed case-001, version 1, and 1 speech read it back (Omnibus 1).",
        "It stands on its question.",
        "Its record: sittings/two.json",
    ):
        assert words in said, words
    assert "What stands on its question is case-002." in flat(cbc("book", "show", "1")[1])
    fits(printed)


def test_no_screen_of_the_book_claims_more_than_the_rulings_show():
    screens = [held_and_judged("one", FIRST, "Cicero")]
    screens.append(debate("two", FIRST, day=1)[1])
    judge(Path("sittings/two.json"), names("Broad"), day=1)
    screens += [cbc("book", *args)[1] for args in (["enter"], ["show"], ["show", "2"], ["check"])]
    screens.append(cbc("book", "find", NEAR)[1])
    for screen in screens:
        assert CLAIMS_TOO_MUCH.findall(screen) == []
        fits(screen)


# --- check ----------------------------------------------------------------------------------


def a_book_of_three():
    held_and_judged("one", FIRST, "Cicero")
    held_and_judged("two", IN_OTHER_WORDS, "Cicero", day=1)
    held_and_judged("three", TURNED, "Cicero", day=2)
    code, printed = cbc("book", "check")
    held = "The Book holds: 3 cases built again from ruling and record."
    assert (code, flat(printed)) == (0, f"{held} {shelf.STAND_IN}")


def forged(path, change, *, again=True):
    """Change a case file and, unless told not to, take every checksum in it again, as a
    careful forger would."""
    case = read(path)
    change(case)
    if again:
        for before, version in zip(case["versions"], case["versions"][1:], strict=False):
            version["before"] = precedent.version_sha256(before)
    write(path, case)


@pytest.mark.parametrize(
    ("change", "said"),
    [
        (lambda case: case["versions"][0].update(judged="2020-01-01T00:00:00Z"), "follow from"),
        (lambda case: case["versions"].pop(1), "version 2 says it is version 3"),
        (lambda case: case.update(case="case-009"), "does not name itself"),
        (lambda case: case.update(format="cbc-precedent/2"), "not a cbc-precedent/1 file"),
        (lambda case: case["versions"].reverse(), "version 1 does not have the parts"),
    ],
)
def test_a_careless_change_to_a_case_is_seen_in_its_own_file(change, said):
    a_book_of_three()
    forged(CASE_ONE, change, again=False)
    for command in ("check", "show", "enter"):
        code, printed = cbc("book", command)
        assert (code, said in flat(printed)) == (1, True), printed


@pytest.mark.parametrize(
    ("name", "change", "said"),
    [
        ("001", lambda entry: entry.update(reason="It was so."), "past ruling its sitting had"),
        ("003", lambda entry: entry.update(reason="It was so."), "it differs in: reason"),
        ("003", lambda entry: entry["rulings"][0].update(margin="narrow"), "differs in: rulings"),
        ("003", lambda entry: entry.update(told={"flag": "same", "of": "case-001"}), "in: told"),
        ("003", lambda entry: entry.update(told={"flag": "x", "of": "case-001"}), "was matched"),
        ("003", lambda entry: entry.update(reason=None), "gives no reason and does not say why"),
        ("003", lambda entry: entry.update(reason_left_out="so"), "gives no reason and does not"),
        ("003", lambda entry: entry["judge"].update(seed="given"), "it differs in: judge"),
        ("003", lambda entry: entry["judge"].update(seed="x"), "where the judge's seed came from"),
        ("003", lambda entry: entry["held_with"].update(effort="low"), "differs in: held_with"),
        ("003", lambda entry: entry["table"].update(version="1"), "what was on the table"),
        ("003", lambda entry: entry["table"].update(version=None), "what was on the table"),
        ("003", lambda entry: entry["table"].update(words="x"), "what was on the table"),
        ("003", lambda entry: entry.pop("reason"), "does not have the parts an entry has"),
        ("003", lambda entry: entry.update(judged="2027-01-06T15:00:01Z"), "is not dated by the"),
        ("003", lambda entry: entry["judge"].update(effort="low"), "it differs in: judge"),
        ("003", lambda entry: entry["table"]["by"].update(Broad=1), "it differs in: table"),
        ("003", lambda entry: entry["table"]["by"].update(Broad=0), "what was on the table"),
        ("003", lambda entry: entry.update(judged="yesterday"), "or when it was judged"),
        ("001", lambda entry: entry.update(turned=True), "opens its question, and says it is"),
        ("003", lambda entry: entry["record"].update(speakers=["x"]), "it differs in: record"),
        ("003", lambda entry: entry["ruling"].update(sha256="0" * 64), "its SHA-256 differs"),
        ("003", lambda entry: entry["record"].update(sha256="0" * 64), "its SHA-256 differs"),
        ("003", lambda entry: entry["standing"].update(kind="follows"), "how it stands is not"),
        ("003", lambda entry: entry.update(turned=False), "how it stands is not"),
        ("003", lambda entry: entry.update(question="case-002"), "no question before it"),
        ("003", lambda entry: entry.update(provenance="live"), "live and stand-in rulings are"),
        ("003", lambda entry: entry["table"].update(case="case-003"), "is not case-003 as it is"),
        ("003", lambda entry: entry["rulings"][1].update(speaker="Broad"), "different speakers"),
        ("003", lambda entry: entry["rulings"][1].update(side="for"), "three rulings do not"),
        (
            "003",
            lambda entry: entry.update(sitting=precedent.entry_of(read(CASE_ONE))["sitting"]),
            "its sitting is in the Book already, as case-001",
        ),
    ],
)
def test_a_careful_change_to_a_case_is_seen_when_it_is_built_again(name, change, said):
    a_book_of_three()
    forged(Path(f"book/case-{name}.json"), lambda case: change(case["versions"][0]["entry"]))
    code, printed = cbc("book", "check")
    assert (code, said in flat(printed)) == (1, True), printed
    fits(printed)


def test_a_changed_day_of_judging_is_seen_when_its_version_is_changed_with_it():
    held_and_judged("one", FIRST, "Cicero")

    def change(case):
        case["versions"][0]["judged"] = "2027-01-06T15:00:01Z"
        case["versions"][0]["entry"]["judged"] = "2027-01-06T15:00:01Z"

    forged(CASE_ONE, change)
    code, printed = cbc("book", "check")
    assert (code, "it differs in: judged" in flat(printed)) == (1, True), printed


def test_a_history_that_is_not_what_the_entries_give_is_caught():
    held_and_judged("one", FIRST, "Cicero")
    held_and_judged("two", IN_OTHER_WORDS, "Cicero", day=1)

    def change(case):
        case["versions"][1]["change"] = "overturned"

    forged(CASE_ONE, change)
    code, printed = cbc("book", "check")
    assert code == 1
    assert "case-001: its history is not what the later entries give" in flat(printed)


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"judged": "2020-01-01T00:00:00Z"}, "a version of it is not dated by the ruling that"),
        ({"judged": "yesterday"}, "version 3 does not say when its ruling was made"),
        ({"change": "entered"}, "version 3 notes the wrong kind of change"),
    ],
)
def test_a_later_version_with_every_checksum_taken_again_is_still_checked(change, said):
    a_book_of_three()
    # The third version, which no sitting was handed.
    forged(CASE_ONE, lambda case: case["versions"][2].update(change))
    code, printed = cbc("book", "check")
    assert (code, said in flat(printed)) == (1, True), printed


def test_a_case_taken_out_of_the_middle_is_missed():
    a_book_of_three()
    Path("book/case-002.json").rename("elsewhere.json")
    code, printed = cbc("book", "check")
    assert code == 1
    assert "case-003.json stands where case-002.json should" in flat(printed)


def test_a_ruling_or_record_changed_after_it_entered_is_caught():
    held_and_judged("one", FIRST, "Cicero")
    for path, what in ((RULING_ONE, "ruling file"), (RECORD_ONE, "record")):
        kept = path.read_bytes()
        path.write_bytes(kept + b"\n")
        code, printed = cbc("book", "check")
        assert code == 1
        assert f"its {what} is not the one that was entered" in flat(printed)
        path.write_bytes(kept)


def test_a_book_whose_files_are_not_all_here_does_not_pass_the_check():
    held_and_judged("one", FIRST, "Cicero")
    held_and_judged("two", ANOTHER, "Broad", day=1)
    RULING_ONE.unlink()
    code, printed = cbc("book", "check")
    assert code == 1
    said = "The Book could not be checked whole: 1 of 2 cases built again from ruling and record."
    assert said in flat(printed)
    assert "The Book holds" not in printed
    assert "case-001 was not built again: rulings/one.claude-opus-5-6.json" in flat(printed)
    fits(printed)


@pytest.mark.parametrize("name", ["case-003", "case-002"])  # The one that stands, and another.
def test_a_changed_case_is_never_handed_to_a_sitting(name):
    a_book_of_three()
    held_and_judged("four", ANOTHER, "Broad", day=3)
    forged(
        Path(f"book/{name}.json"),
        lambda case: case["versions"][0]["entry"].update(reason="It was so."),
    )
    said = f"{name} is not what its ruling file and its record give: built again, it differs in"
    code, printed = cbc("book", "find", FIRST)
    assert (code, said in flat(printed)) == (2, True), printed
    for flags in ([], ["--unseen"]):
        code, printed, path, server = debate("five", FIRST, *flags, day=4)
        assert (code, server.requests, path.exists()) == (2, [], False)
        assert said in flat(printed)
        fits(printed)
    # A question none of whose cases was changed is still open to a sitting.
    assert cbc("book", "find", ANOTHER)[0] == 0


def test_a_ruling_file_that_does_not_hold_is_said_in_plain_words_though_its_checksum_agrees():
    held_and_judged("one", FIRST, "Cicero")
    RULING_ONE.write_text("{}", encoding="utf-8")
    now = judging.sha256(b"{}")
    forged(CASE_ONE, lambda case: case["versions"][0]["entry"]["ruling"].update(sha256=now))
    code, printed = cbc("book", "check")
    assert (code, "The Book does not hold: case-001: " in flat(printed)) == (1, True), printed
    code, printed, _, server = debate("two", FIRST, day=1)
    assert (code, server.requests) == (2, [])
    assert "case-001 is not what its ruling file and its record give" in flat(printed)


def test_a_ruling_whose_file_is_not_here_is_never_handed_to_a_sitting():
    held_and_judged("one", FIRST, "Cicero")
    RECORD_ONE.unlink()
    code, printed, _, server = debate("two", FIRST, day=1)
    assert (code, server.requests) == (2, [])
    assert "case-001 cannot be built again: sittings/one.json is not here" in flat(printed)


def test_check_says_when_a_ruling_is_waiting():
    held_and_judged("one", FIRST, "Cicero")
    judge(debate("two", ANOTHER, day=1)[2], names("Broad"), day=1)
    code, printed = cbc("book", "check")
    assert code == 0
    assert "1 ruling in rulings/ not in the Book yet." in printed
    assert "Enter it with: cbc book enter" in printed


def test_check_reads_the_frozen_plan_and_words(monkeypatch):
    held_and_judged("one", FIRST, "Cicero")
    Path("docs").mkdir()
    shutil.copy(Path(precedent.__file__).parents[2] / precedent.PLAN, precedent.PLAN)
    assert cbc("book", "check")[0] == 0
    Path(precedent.PLAN).write_bytes(Path(precedent.PLAN).read_bytes() + b"\n")
    assert "docs/book-plan.md has changed since it was frozen" in flat(cbc("book", "check")[1])
    monkeypatch.setattr(precedent, "NOTHING_TO_PRINT", "it is empty")
    assert "the words put to the speakers have changed" in flat(cbc("book", "check")[1])


# --- Files ----------------------------------------------------------------------------------


def test_two_runs_at_once_never_replace_a_case(monkeypatch):
    judge(debate("one", FIRST)[2], names("Cicero"))
    new_case = precedent.new_case

    def while_another_run_enters(*args):
        Path("book").mkdir(exist_ok=True)
        CASE_ONE.write_text("the other run's", encoding="utf-8")
        return new_case(*args)

    monkeypatch.setattr(precedent, "new_case", while_another_run_enters)
    code, printed = cbc("book", "enter")
    assert (code, CASE_ONE.read_text(encoding="utf-8")) == (1, "the other run's")
    assert "book/case-001.json is there already: another run entered it." in flat(printed)


def test_a_book_that_cannot_be_written_or_read_is_said_in_plain_words():
    judge(debate("one", FIRST)[2], names("Cicero"))
    Path("book").write_text("a file, where the folder goes", encoding="utf-8")
    code, printed = cbc("book", "enter")
    assert (code, "Traceback" in printed) == (1, False)
    assert "book/" in printed
    code, printed, path, server = debate("two", FIRST)
    assert (code, server.requests, path.exists()) == (2, [], False)
    assert "it is a file, and the Book is a folder" in flat(printed)
    Path("book").unlink()
    Path("book").mkdir()
    CASE_ONE.write_bytes(b"\xff{")
    for command in ("show", "check", "enter"):
        code, printed = cbc("book", command)
        assert code == 1
        assert "case-001.json is not JSON written as UTF-8" in flat(printed)


def test_a_book_that_is_lost_is_built_again_byte_for_byte():
    held_and_judged("one", FIRST, "Cicero")
    held_and_judged("two", IN_OTHER_WORDS, "Cicero", day=1)
    held_and_judged("three", TURNED, "Cicero", day=2)
    held_and_judged("four", ANOTHER, "Broad", day=3)
    whole = {path.name: path.read_bytes() for path in Path("book").iterdir()}
    assert len(whole) == 4
    shutil.rmtree("book")
    # On another day, and all at once.
    assert cbc("book", "enter", now=datetime(2027, 6, 1, tzinfo=UTC))[0] == 0
    assert {path.name: path.read_bytes() for path in Path("book").iterdir()} == whole
    assert cbc("book", "check")[0] == 0
    # Every version is dated by the ruling that made it.
    dates = [version["judged"] for version in read(CASE_ONE)["versions"]]
    judged = [
        read(f"rulings/{name}.claude-opus-5-6.json")["judged"] for name in ("one", "two", "three")
    ]
    assert dates == judged


def test_a_sitting_whose_ruling_can_no_longer_enter_is_named_and_not_waited_for():
    # A ruling that enters late gives its question a later number than a Book built again would.
    kept_back = judge(debate("late", FIRST)[2], names("Cicero")).rename("aside.json")
    held_and_judged("one", ANOTHER, "Cicero", day=1)
    kept_back.rename("rulings/late.claude-opus-5-6.json")
    assert cbc("book", "enter")[0] == 0
    held_and_judged("three", ANOTHER, "Cicero", day=2)
    shutil.rmtree("book")
    cbc("book", "enter")
    code, printed = cbc("book", "check")
    assert (code, "1 ruling in rulings/ cannot enter the Book:" in flat(printed)) == (1, True)
    said = "1 finished sitting in sittings/ with no ruling the Book holds or can take:"
    assert f"{said} sittings/three.json" in flat(printed)
    assert "Not so yet" not in flat(debate("four", FIRST, day=3)[1])
    assert "sittings/three.json" not in flat(debate("five", ANOTHER, day=4)[1])


def test_the_help_of_the_books_commands_claims_no_more(capsys):
    for args in ([], ["enter"], ["show"], ["find"], ["check"]):
        with pytest.raises(SystemExit):
            cbc("book", *args, "--help")
        assert CLAIMS_TOO_MUCH.findall(capsys.readouterr().out) == []


# --- What the Book cannot see, said out loud ------------------------------------------------


def test_a_folder_that_cannot_be_read_is_never_taken_for_an_empty_book(monkeypatch):
    held_and_judged("one", FIRST, "Cicero")
    real = os.listdir

    def shut(folder):
        if Path(folder) == Path("book"):
            raise PermissionError(13, "Permission denied", str(folder))
        return real(folder)

    with monkeypatch.context() as patched:
        patched.setattr(os, "listdir", shut)
        code, printed, path, server = debate("two", FIRST, day=1)
        assert (code, server.requests, path.exists()) == (2, [], False), printed
        assert "Permission denied" in printed
        assert cbc("book", "show")[0] == 1
    Path("book").rename("moved")
    Path("book").symlink_to("nowhere")
    code, printed = cbc("book", "show")
    assert (code, "it is a link to a folder that is not there" in flat(printed)) == (1, True)
    Path("book").unlink()
    Path("moved").rename("book")

    def rulings_shut(folder):
        if Path(folder) == Path("rulings"):
            raise PermissionError(13, "Permission denied", str(folder))
        return real(folder)

    monkeypatch.setattr(os, "listdir", rulings_shut)
    for command in ("enter", "check"):
        code, printed = cbc("book", command)
        assert (code, "could not be read: " in flat(printed)) == (1, True)


def test_a_command_run_from_a_folder_inside_is_told_where_the_book_is(monkeypatch):
    held_and_judged("one", FIRST, "Cicero")
    monkeypatch.chdir("sittings")
    code, printed, path, server = debate("two", FIRST, day=1)
    assert (code, server.requests, path.exists()) == (2, [], False)
    assert "There is no Book in this folder, and there is one in" in flat(printed)
    assert cbc("book", "find", FIRST)[0] == 1
    # A folder that has nothing to do with a Book is an empty one, as before.
    monkeypatch.chdir("/")
    assert cbc("book", "show") == (0, "The Book is empty: there is no case in book/.\n")


def test_check_names_every_finished_sitting_the_book_has_no_ruling_on():
    early = debate("early", IN_OTHER_WORDS)[2]  # Held before the Book knew its question.
    held_and_judged("one", FIRST, "Cicero")
    debate("two", FIRST, day=1)
    debate("three", IN_OTHER_WORDS, "--unseen", day=2)
    debate("stopped", FIRST, day=3, script=[*speeches()[:4], speeches()[4] | {"cut_off": True}])
    debate("elsewhere", ANOTHER, day=4)
    debate("apart", NEAR, "--apart", day=5)
    other = debate("other", FIRST, day=6)[2]
    server = JudgeServer(*[names("Broad")] * 3)
    judged = cbc("judge", other, "--effort", "low", client=server.client(), now=BEGAN)
    assert judged[0] == 0, judged[1]
    Path("sittings/broken.json").write_text("{", encoding="utf-8")
    code, printed = cbc("book", "check")
    assert code == 0
    unjudged = ("apart", "early", "elsewhere", "other", "three", "two")
    listed = " ".join(f"sittings/{name}.json" for name in unjudged)
    said = "6 finished sittings in sittings/ with no ruling the Book holds or can take:"
    assert f"{said} {listed}" in flat(printed)
    assert "sittings/one.json" not in printed
    # One whose ruling waits to be entered is named as that, and not here.
    judge(early, names("Cicero"), day=7)
    printed = cbc("book", "check")[1]
    assert "5 finished sittings in sittings/ with no ruling" in flat(printed)
    assert "1 ruling in rulings/ not in the Book yet." in printed
    fits(printed)


def test_check_names_every_record_that_is_not_a_whole_sitting():
    held_and_judged("one", FIRST, "Cicero")
    debate("stopped", FIRST, day=3, script=[*speeches()[:4], speeches()[4] | {"cut_off": True}])
    changed = debate("changed", ANOTHER, day=4)[2]
    text = changed.read_text(encoding="utf-8")
    changed.write_text(text.replace("Cicero gives", "Cicero gave", 1), encoding="utf-8")
    Path("sittings/broken.json").write_text("{", encoding="utf-8")
    code, printed = cbc("book", "check")
    said = flat(printed)
    assert code == 0
    assert "3 records in sittings/ that are not a whole sitting:" in said
    assert "sittings/broken.json: it could not be read as a record." in said
    assert "sittings/changed.json: it does not hold: " in said
    assert "sittings/stopped.json: it stopped after 4 of 9 speeches." in said
    assert "finished sitting" not in said
    fits(printed)
    # A record of the Book that was changed is a fault, and is told once.
    text = RECORD_ONE.read_text(encoding="utf-8")
    RECORD_ONE.write_text(text.replace("Cicero gives", "Cicero gave", 1), encoding="utf-8")
    code, printed = cbc("book", "check")
    assert (code, "3 records in sittings/ that are not" in flat(printed)) == (1, True)
    assert "sittings/one.json" not in printed


def test_a_sitting_is_warned_while_an_earlier_one_on_its_question_is_not_entered():
    said = "The plan asks that every earlier sitting on a question is judged and entered before"
    held_and_judged("one", FIRST, "Cicero")
    assert said not in flat(debate("two", IN_OTHER_WORDS, day=1)[1])
    assert said not in flat(debate("elsewhere", ANOTHER, day=2)[1])
    # Not judged yet: a sitting on the same question is warned, before it speaks.
    printed = debate("three", FIRST, "--unseen", day=3)[1]
    told = flat(printed)
    assert f"{said} the next is held. Not so yet: sittings/two.json. So what stands" in told
    assert told.index(said) < told.index("THE CBC a sitting begun")
    fits(printed)
    # Judged, and not entered yet.
    judge(Path("sittings/two.json"), names("Broad"), day=4)
    judge(Path("sittings/three.json"), names("Broad"), day=4)
    told = flat(debate("four", TURNED, day=5)[1])
    assert "Not so yet: sittings/three.json, sittings/two.json. So what stands" in told
    # Each question is looked at alone.
    held_and_judged("five", ANOTHER, "Broad", day=6)
    assert "Not so yet: sittings/four.json. So" in flat(debate("six", FIRST, day=7)[1])
    assert "Not so yet: sittings/elsewhere.json. So" in flat(debate("seven", ANOTHER, day=8)[1])


def test_a_sitting_matched_by_hand_and_not_entered_is_warned_of_too():
    held_and_judged("one", FIRST, "Cicero")
    assert debate("near", NEAR, "--same", "case-001", day=1)[0] == 0
    assert "Not so yet: sittings/near.json. So" in flat(debate("two", FIRST, day=2)[1])


def test_a_sitting_on_a_new_question_is_not_warned_of_others():
    held_and_judged("one", FIRST, "Cicero")
    debate("cheese", "This house likes cheese.", day=1)
    assert "Not so yet" not in flat(debate("two", ANOTHER, day=2)[1])


def test_only_a_sitting_that_can_still_be_judged_is_waited_for():
    held_and_judged("one", FIRST, "Cicero")
    # One speaker gave no speech, so the judge refuses it, and what stands cannot change by it.
    path = debate("silent", FIRST, day=1)[2]
    record = read(path)
    for speech in record["speeches"]:
        if speech["seat"] == "Omnibus":
            speech.update(state="declined", stop_reason="refusal", segments=[], sentences=[])
    write(path, record)
    assert records.verify(record) == [] and "Omnibus gave no speech" in judging.unfinished(record)
    assert "Not so yet" not in flat(debate("two", FIRST, day=2)[1])
    # A finished sitting that is opened again does not wait for itself.
    server = StandInServer([])
    printed = cbc("debate", "--resume", "sittings/two.json", client=server.client())[1]
    assert "Not so yet" not in flat(printed)


def test_a_sitting_the_book_could_never_take_is_not_waited_for():
    held_and_judged("one", FIRST, "Cicero")
    debate("opus", FIRST, "--model", judging.DEFAULT_JUDGE, day=1)
    assert "Not so yet" not in flat(debate("two", FIRST, day=2)[1])


def test_a_ruling_on_the_denial_is_handed_to_the_plain_motion_in_words_that_hold():
    held_and_judged("one", FIRST, "Cicero")
    held_and_judged("two", TURNED, "Cicero", day=1)
    said = flat(cbc("book", "find", FIRST)[1])
    assert "case-002 stands on this question" in said
    assert "puts the same question the other way round, so the ruling stands" in said
    assert "denial" not in said


def test_a_sitting_that_names_no_character_file_is_warned_of_when_it_is_carried_on():
    held_and_judged("one", FIRST, "Cicero")
    path = debate("two", FIRST, day=1)[2]
    record = read(path)
    del record["seats"][0]["persona_sha256"]
    write(path, record)
    server = StandInServer([])
    printed = flat(cbc("debate", "--resume", str(path), client=server.client())[1])
    assert "is not held as case-001 was: its record does not name each speaker's char" in printed


def test_a_character_file_that_is_not_named_hides_no_other_difference():
    held_and_judged("one", FIRST, "Cicero")
    record = read(debate("two", FIRST, day=1)[2])
    del record["seats"][0]["persona_sha256"]
    record["settings"]["effort"] = "low"
    said = shelf._unlike(read(CASE_ONE), record)
    assert "effort is low here" in said
    assert "its record does not name each speaker's character file" in said


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (lambda record: record.pop("settings"), "name the model and settings it was held with"),
        (
            lambda record: record.update(settings=None),
            "name the model and settings it was held with",
        ),
        (lambda record: record["settings"].pop("model"), "name the model and settings it was held"),
        (lambda record: record.pop("started"), "say when it was held"),
        (lambda record: record.update(seats=None), "name each speaker's character file"),
        (lambda record: record.update(seats=["Broad"]), "name each speaker's character file"),
        (
            lambda record: record["seats"][1].pop("persona_sha256"),
            "name each speaker's character file",
        ),
    ],
)
def test_a_record_that_leaves_out_what_a_case_keeps_is_named_and_not_waited_for(change, why):
    held_and_judged("one", FIRST, "Cicero")
    path = debate("old", FIRST, day=1)[2]
    record = read(path)
    change(record)
    write(path, record)
    code, printed = cbc("book", "check")
    assert code == 0
    assert "sittings/old.json: it does not hold: its record does not " + why in flat(printed)
    code, printed = debate("two", FIRST, day=2)[:2]
    assert (code, "Not so yet" in flat(printed)) == (0, False)


def test_a_judged_record_that_leaves_out_its_settings_is_refused_in_plain_words():
    held_and_judged("one", FIRST, "Cicero")
    path = debate("old", FIRST, day=1)[2]
    record = read(path)
    del record["settings"]
    write(path, record)
    judge(path, names("Cicero"), day=1)
    said = "its record does not name the model and settings it was held with"
    for part in ("enter", "check"):
        code, printed = cbc("book", part)
        assert (code, said in flat(printed)) == (1, True), printed
    assert "Not so yet" not in flat(debate("two", FIRST, day=2)[1])


@pytest.mark.parametrize("name", ["sittings/two", "sittings/two.JSON", "sittings/old/two.json"])
def test_a_record_is_saved_only_where_the_check_would_see_it(name):
    server = StandInServer(speeches())
    code, printed = cbc("debate", FIRST, "--out", name, client=server.client())
    said = "must end in .json, and one in sittings/ must be directly in it, where cbc book check"
    assert (code, said in flat(printed), server.requests) == (2, True, [])
    assert not Path(name).exists()


@pytest.mark.parametrize("name", ["loop/two.json", "missing/../loop/two.json"])
def test_a_record_named_through_a_loop_of_links_is_refused_in_plain_words(name):
    Path("loop").symlink_to("loop")
    server = StandInServer(speeches())
    code, printed = cbc("debate", FIRST, "--out", name, client=server.client())
    assert (code, "could not be followed" in flat(printed), server.requests) == (2, True, [])


def test_a_sitting_told_apart_is_waited_for_once_its_own_question_is_in_the_book():
    held_and_judged("one", FIRST, "Cicero")
    assert debate("early", NEAR, "--apart", day=1)[0] == 0
    held_and_judged("near", NEAR, "Broad", "--apart", day=2)
    assert "Not so yet: sittings/early.json. So" in flat(debate("three", NEAR, day=3)[1])


def test_the_sittings_in_neither_count_are_the_ones_the_plan_names():
    unsettled = [names("Cicero"), names("Broad"), names("Cicero")]
    early = debate("early", FIRST)[2]
    judge(debate("one", FIRST, day=1)[2], *unsettled, day=1)
    cbc("book", "enter")
    # No ruling stood when this one entered, so it is the first to settle the question.
    held_and_judged("two", FIRST, "Cicero", day=2)
    assert "neither count" not in flat(cbc("book", "show")[1])
    # One stands now, so a ruling that settles nothing is named, and counted in neither.
    judge(debate("three", FIRST, day=3)[2], *unsettled, day=3)
    cbc("book", "enter")
    said = flat(cbc("book", "show")[1])
    assert "1 sitting that settled nothing, counted in neither figure" in said
    assert "case-003, with case-002: settled nothing" in said
    # And so is one that was held before there was a ruling to name.
    judge(early, names("Cicero"), day=4)
    cbc("book", "enter")
    assert "In neither count: case-004. The record names no past ruling" in flat(
        cbc("book", "show")[1]
    )


def test_a_record_that_names_no_character_file_is_refused_in_plain_words():
    path = debate("one", FIRST)[2]
    record = read(path)
    del record["seats"][0]["persona_sha256"]
    write(path, record)
    judge(path, names("Cicero"))
    code, printed = cbc("book", "enter")
    assert code == 1
    assert "its record does not name each speaker's character file" in flat(printed)


def test_a_character_file_named_by_no_checksum_is_a_fault():
    held_and_judged("one", FIRST, "Cicero")
    forged(CASE_ONE, lambda case: case["versions"][0]["entry"]["characters"].update(Broad="x"))
    code, printed = cbc("book", "check")
    assert (code, "case-001: a checksum in it is not one" in flat(printed)) == (1, True)


def test_other_character_files_are_warned_of_and_shown(monkeypatch):
    held_and_judged("one", FIRST, "Cicero")
    held_and_judged("two", FIRST, "Cicero", day=1)
    apart = "were not all held on one model with one set of settings and characters"
    assert apart not in flat(cbc("book", "show")[1])
    now = cli.load_personas()
    monkeypatch.setattr(cli, "load_personas", lambda: now | {"Cicero": now["Cicero"] + "\n"})
    printed = flat(debate("three", FIRST, day=2)[1])
    said = "This sitting is not held as case-001 was: the character file of Cicero is another one."
    assert said in printed and printed.index(said) < printed.index("THE CBC a sitting begun")
    judge(Path("sittings/three.json"), names("Cicero"), day=2)
    cbc("book", "enter")
    assert apart in flat(cbc("book", "show")[1])


def test_a_ruling_entered_after_one_judged_later_is_said_on_every_screen():
    held_and_judged("one", FIRST, "Cicero", day=5)
    printed = held_and_judged("two", ANOTHER, "Broad", day=1)
    said = "It was judged before case-001 and entered after it."
    assert said in flat(printed)
    assert said in flat(cbc("book", "show", "2")[1])
    assert said not in flat(cbc("book", "show", "1")[1])
    assert f"case-002: {said}" in flat(cbc("book", "show")[1])
    code, printed = cbc("book", "check")
    assert (code, f"case-002: {said}" in flat(printed)) == (0, True)


def test_a_seed_given_by_hand_is_shown_with_the_case():
    path = debate("one", FIRST)[2]
    server = JudgeServer(*[names("Cicero")] * 3)
    assert cbc("judge", path, "--seed", "7", client=server.client())[0] == 0
    cbc("book", "enter")
    said = "The judge's seed was given by hand, and not taken from the record."
    assert said in flat(cbc("book", "show", "1")[1])
    held_and_judged("two", ANOTHER, "Broad", day=1)
    assert said not in flat(cbc("book", "show", "2")[1])


def test_show_says_when_the_two_arms_were_not_held_alike():
    held_and_judged("one", FIRST, "Cicero")
    held_and_judged("two", FIRST, "Cicero", day=1)
    held_and_judged("three", FIRST, "Cicero", "--unseen", day=2)
    said = "were not all held on one model with one set of settings and characters"
    printed = flat(cbc("book", "show")[1])
    assert said not in printed
    assert "case-002, with case-001: the same way (stand-in, effort medium)" in printed
    held_and_judged("four", FIRST, "Cicero", "--effort", "low", "--unseen", day=3)
    printed = flat(cbc("book", "show")[1])
    assert said in printed
    assert "case-004, without case-001: the same way (stand-in, effort low)" in printed


def test_a_speech_by_another_model_is_a_sitting_not_held_alike():
    held_and_judged("one", FIRST, "Cicero")
    held_and_judged("two", FIRST, "Cicero", day=1)
    cases = [read(CASE_ONE), read("book/case-002.json")]
    said = "were not all held on one model"
    assert said not in " ".join(shelf._returns(cases))
    # As when a request was handed to a fallback model.
    precedent.entry_of(cases[1])["record"]["speakers"] = ["stand-in", "another"]
    assert said in " ".join(shelf._returns(cases))


def test_a_model_that_is_the_books_judge_is_warned_before_it_speaks():
    said = "The Book will never take a ruling on this sitting"
    flags = ["--model", judging.DEFAULT_JUDGE]
    assert said not in flat(debate("zero", ANOTHER, *flags)[1])
    held_and_judged("one", FIRST, "Cicero")
    printed = flat(debate("two", FIRST, *flags, day=1)[1])
    assert said in printed and printed.index(said) < printed.index("THE CBC a sitting begun")
    assert said not in flat(debate("three", FIRST, day=2)[1])


@pytest.mark.parametrize("unseen", [[], ["--unseen"]])
def test_a_return_on_another_model_or_setting_is_warned_before_it_speaks(unseen):
    said = "This sitting is not held as case-001 was: "
    held_and_judged("one", FIRST, "Cicero")
    printed = flat(debate("two", FIRST, *unseen, "--model", "claude-haiku-5-5", day=1)[1])
    assert f"{said}model is claude-haiku-5-5 here and was claude-fable-5-2 there. So" in printed
    assert printed.index(said) < printed.index("THE CBC a sitting begun")
    printed = flat(debate("three", FIRST, *unseen, "--effort", "low", day=2)[1])
    assert f"{said}effort is low here and was medium there. So" in printed


def test_a_return_held_alike_or_on_a_new_question_is_not_warned():
    held_and_judged("one", FIRST, "Cicero")
    assert "not held as" not in flat(debate("two", FIRST, day=1)[1])
    assert "not held as" not in flat(debate("new", ANOTHER, "--effort", "low", day=2)[1])


def test_a_ruling_the_book_could_not_hold_is_never_written(monkeypatch):
    held_and_judged("one", FIRST, "Cicero")
    judge(debate("two", FIRST, day=1)[2], names("Cicero"), day=1)
    new_entry = precedent.new_entry

    def spoiled(cases, *args):
        made = new_entry(cases, *args)
        return made | {"reason": ""} if cases else made

    monkeypatch.setattr(precedent, "new_entry", spoiled)
    before = CASE_ONE.read_bytes()
    code, printed = cbc("book", "enter")
    assert (code, "the Book would not hold with it: case-002" in flat(printed)) == (1, True)
    assert CASE_ONE.read_bytes() == before and not Path("book/case-002.json").exists()
    code, printed = cbc("book", "check")
    assert (code, "1 ruling in rulings/ cannot enter the Book:" in flat(printed)) == (1, True)
    assert "The Book holds: 1 case built again" in flat(printed)
    assert "not in the Book yet" not in printed


@pytest.mark.parametrize(
    ("reason", "why"),
    [
        ("\x07\x1b", precedent.NOTHING_TO_PRINT),
        ("Seat {Cicero} met it, and {Broad} did not.", precedent.MAY_NAME_A_SPEAKER),
    ],
)
def test_a_reason_that_cannot_be_handed_on_is_left_out_and_said_to_be(reason, why):
    held_and_judged("one", FIRST, "Cicero", reason=reason)
    entry = precedent.entry_of(read(CASE_ONE))
    assert (entry["holds"], entry["reason"], entry["reason_left_out"]) == ("against", None, why)
    assert f"is left out, because {why}." in flat(cbc("book", "show", "1")[1])
    book = read(debate("two", FIRST, day=1)[2])["book"]
    assert f"left out here, because {why}." in book["ruling"]["text"]
    assert cbc("book", "check")[0] == 0


def test_an_escape_in_a_record_never_reaches_the_screen():
    motion = "This house \x1b[2Jwould\x9b1A sleep."
    said = "Broad \x1b]0;gives\x07 it. Here is more."
    script = speeches()
    script[0]["segments"][0]["text"] = said
    printed = held_and_judged("one", motion, "Cicero", reason="It \x1b[31mled.", script=script)
    path = debate("two", motion, day=1, script=script)[2]
    for screen in (
        printed,
        cbc("replay", path)[1],
        *(cbc("book", *args)[1] for args in (["show"], ["show", "1"], ["find", motion])),
    ):
        assert not re.search(r"[\x00-\x08\x0e-\x1f\x7f-\x9f]", screen)


# --- Two sittings at once -------------------------------------------------------------------


def test_a_sitting_holds_its_place_before_a_request_is_sent():
    path, there = Path("sittings/one.json"), []

    class Watching(StandInServer):
        def __call__(self, request):
            there.append(len(read(path)["speeches"]))
            return super().__call__(request)

    server = Watching(speeches())
    code, _ = cbc("debate", FIRST, "--out", path, client=server.client())
    assert (code, there) == (0, list(range(9)))
    assert len(read(path)["speeches"]) == 9


def test_two_sittings_given_one_file_never_save_over_each_other(monkeypatch):
    begin = cli.begin

    def just_after_another(record, path):
        begin(record | {"started": "2027-01-04T09:00:01Z"}, path)
        begin(record, path)

    monkeypatch.setattr(cli, "begin", just_after_another)
    code, printed, path, server = debate("one", FIRST)
    assert (code, server.requests) == (2, [])
    assert "sittings/one.json already exists." in flat(printed)
    assert read(path)["started"] == "2027-01-04T09:00:01Z"


def test_a_sitting_that_ends_with_no_speech_leaves_no_file():
    script = [speeches()[0] | {"cut_off": True}]
    code, printed, path, _ = debate("one", FIRST, script=script)
    assert (code, path.exists()) == (1, False)
    assert "No speech was recorded, so no file was written." in printed


def test_a_second_sitting_on_a_motion_in_the_same_second_is_refused_before_it_is_paid_for():
    debate("one", FIRST)
    Path("sittings/broken.json").write_text("{", encoding="utf-8")
    Path("sittings/list.json").write_text("[]", encoding="utf-8")
    code, printed, path, server = debate("two", FIRST)
    assert (code, server.requests, path.exists()) == (2, [], False)
    assert "The sitting in sittings/one.json is on this motion and began in this very" in flat(
        printed
    )
    fits(printed)
    # Another motion in that second, and this one a day later, are other sittings.
    assert debate("three", ANOTHER)[0] == debate("four", FIRST, day=1)[0] == 0


def test_the_sitting_held_without_the_ruling_has_a_file_name_of_its_own():
    held_and_judged("one", FIRST, "Cicero")
    began = datetime(2027, 1, 5, 9, tzinfo=UTC)
    for flags, later in ((["--unseen"], 0), ([], 1)):
        server, now = StandInServer(speeches()), began + timedelta(seconds=later)
        assert cbc("debate", FIRST, *flags, client=server.client(), now=now)[0] == 0
    name = "2027-01-05-this-house-believes-a-good-question-teaches-more-than-a-good"
    held = {found: read(f"sittings/{found}.json") for found in (f"{name}-unseen", name)}
    assert {stem: one["book"]["handed"] for stem, one in held.items()} == {
        f"{name}-unseen": False,
        name: True,
    }
