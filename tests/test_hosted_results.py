"""The six hosted sittings that count: how they were held, and what the README says of them."""

import copy
import re

import pytest
from conftest import committed_records
from hosted_report import (
    DRAWN,
    ROOT,
    SITTINGS,
    answer,
    answers,
    ends_with_its_report,
    how_it_went,
    left_outside,
    missed,
    not_exact,
    report,
    six,
)
from test_hosted_plan import FROZEN

from cbc import chair, drawing, hosted
from cbc.pointers import at_another_speaker, numbers_left, parts_of
from cbc.record import load, pins_of


@pytest.fixture(scope="module")
def sittings():
    return six()


def test_the_six_were_held_as_the_plan_says(sittings):
    docket = (ROOT / "docket/motions.md").read_text(encoding="utf-8")
    assert [one["motion"] for one in sittings] == re.findall(r"^\d\. (.+)$", docket, re.M)
    for one in sittings:
        assert (one["settings"]["model"], one["settings"]["effort"]) == (
            "claude-haiku-5-5",
            "medium",
        )
        assert one["hosted"]["cap_cents"] == hosted.DEFAULT_CAP
        assert one["hosted"]["words"] == FROZEN["words"]
    motions = [one["motion"] for one in sittings]
    for path in committed_records():
        record = load(path)
        if "hosted" in record and record["motion"] in motions:
            if record["settings"]["model"] == "claude-haiku-5-5":
                assert f"sittings/{path.name}" in SITTINGS, "each was held once, and is counted"


def test_the_readme_reports_what_the_records_hold(sittings):
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    told = readme.split("### What the six sittings showed\n\n")[1]
    assert told.startswith(report(sittings))


def test_the_readme_tells_of_the_one_speech_that_is_a_note(sittings):
    note, opening = missed()
    assert sittings[4]["speeches"][0]["sentences"] == [note]
    lengths = sorted(
        len(" ".join(speech["sentences"]).split()) for one in sittings for speech in one["speeches"]
    )
    assert lengths[0] == len(note.split()) == 22 and lengths[1] > 90, "no other is a note"
    assert len(opening.split()) == 287
    assert [kind for kind, _ in parts_of(opening)] == ["words"] and numbers_left(opening) == 0
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    told = readme.split("### One speech my program missed\n\n")[1].split("\n### ")[0]
    assert f'"{note}"' in told and "287 words" in told
    assert "(docs/hosted-5-left-out.md)" in told


def test_the_pictures_in_the_readme_are_drawn_from_the_records(sittings):
    for name, dark in DRAWN.items():
        assert (ROOT / name).read_text(encoding="utf-8") == drawing.draw(sittings, dark=dark)


def test_the_count_chooses_the_sentence():
    every, nearly, fewer = answers()
    assert answer(114, 114) == every
    assert answer(113, 114) == nearly and answer(19, 20) == nearly
    assert answer(18, 20) == fewer and answer(0, 20) == fewer
    assert answer(0, 0) not in answers()


def test_a_pointer_that_is_not_exact_is_listed_as_it_was_written(sittings):
    broken = copy.deepcopy(sittings)
    speech, marks = next(
        (speech, marks)
        for speech, marks in zip(broken[1]["speeches"], broken[1]["hosted"]["marks"], strict=True)
        if speech["n"] > 1 and marks
    )
    before = not_exact(broken)
    at = next(k for k, pin in enumerate(pins_of(speech)) if pin["check"] == "exact")
    pins_of(speech)[at]["check"] = "relocated"
    marks[at] = '1.1 "words that are not there"'
    (new,) = [line for line in not_exact(broken) if line not in before]
    assert '**relocated**: `[[1.1 "words that are not there"]]`' in new and "Sitting 2" in new
    assert new in report(broken)


def test_the_report_gives_each_sitting_its_own_count_as_the_plan_promised(sittings):
    told = report(sittings)
    assert "0 unresolved (sitting by sitting, 2, 2, 4, 0, 0 and 1 exact)." in told
    assert "asked for more than once: Broad's closing in sitting 2." in told
    broken = copy.deepcopy(sittings)
    [at] = [
        pins_of(speech)[k]
        for speech, marks in zip(broken[5]["speeches"], broken[5]["hosted"]["marks"], strict=True)
        for k, mark in enumerate(marks)
        if not at_another_speaker(mark, broken[5], speech["n"])
    ]
    at["check"] = "relocated"
    assert (
        "8 exact, 1 relocated and 0 unresolved (sitting by sitting, 2, 2, 4, 0, 0 and 0 exact; "
        "0, 0, 0, 0, 0 and 1 relocated)."
    ) in report(broken)


def test_the_report_names_each_speech_that_ends_with_its_own_report(sittings):
    told = ends_with_its_report(sittings)
    assert told == (
        ' One speech ends with "I have spoken.", the report that the fixed words say is no part of '
        "a speech: Broad's opening in sitting 3."
    )
    assert told in report(sittings)
    assert ends_with_its_report(sittings[:2]) == ""
    assert ends_with_its_report([sittings[2], sittings[2]]).endswith(
        ": Broad's opening in sitting 1 and Broad's opening in sitting 2."
    )


def test_every_speaker_was_handed_the_note_and_the_readme_says_so(sittings):
    note, _ = missed()
    handed = {
        seat
        for n, (seat, _) in enumerate(chair.order(), start=1)
        if n > 1 and f"1.1 {note}" in hosted.papers_for(sittings[4], n)[0]
    }
    assert handed == {"Broad", "Cicero", "Omnibus"}
    for page in ("README.md", "docs/hosted-5-left-out.md"):
        assert "as its own last speech" in (ROOT / page).read_text(encoding="utf-8")


def test_a_count_of_none_or_one_is_said_in_words():
    assert left_outside(0) == (
        "No number like a pointer's stood outside the brackets, so none went unchecked."
    )
    assert left_outside(1) == (
        "One more number like a pointer's stood outside the brackets and was not checked."
    )
    assert left_outside(3) == (
        "Another 3 numbers like a pointer's stood outside the brackets and were not checked."
    )
    smooth = {"made": 54, "declined": 0, "asked once": 54, "told to wait": 0, "added": 0}
    assert how_it_went(smooth) == (
        "No speech was asked for more than once. No speaker was told to wait, and the usher added "
        "no words of its own."
    )
    assert how_it_went(smooth | {"asked once": 53}, ["Broad's closing in sitting 2"]).startswith(
        "One speech was asked for more than once: Broad's closing in sitting 2. No speaker"
    )
    rough = {"made": 52, "declined": 2, "asked once": 51, "told to wait": 1, "added": 2}
    again = ["Broad's closing in sitting 2", "Cicero's opening in sitting 4", "a third"]
    assert how_it_went(rough, again) == (
        "3 speeches were asked for more than once: Broad's closing in sitting 2, Cicero's opening "
        "in sitting 4 and a third. A speaker was told to wait once, and the usher "
        "added words of its own 2 times."
    )
