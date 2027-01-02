"""The picture of a sitting: an arc from every pin back to the sentence it names."""

import copy
import io
import json
import re
from xml.etree import ElementTree

import pytest
from conftest import committed_records, pin, speech

from cbc import cli, drawing
from cbc.record import count_checks, pins_of

SVG = "{http://www.w3.org/2000/svg}"


def drawn(*records, **how):
    return ElementTree.fromstring(drawing.draw(list(records), **how))


def those(picture, kind):
    """The shapes of one kind, named by their class."""
    return [one for one in picture.iter() if one.get("class") == kind]


def said(picture):
    return [" ".join("".join(one.itertext()).split()) for one in picture.iter(SVG + "text")]


def ends(arc):
    """Where an arc begins and where it comes down."""
    numbers = [float(one) for one in re.findall(r"-?[0-9.]+", arc.get("d"))]
    return numbers[0], numbers[-2]


def span(block):
    left = float(block.get("x"))
    return left, left + float(block.get("width"))


def sentence(picture, paper, number):
    """The block of one sentence, counted from 0. Each says where it stands in its title."""
    [block] = [
        one
        for one in picture.iter(SVG + "rect")
        if (one.get("data-paper"), one.get("data-sentence")) == (str(paper), str(number))
    ]
    return span(block)


def test_every_pin_that_checks_has_an_arc_and_every_other_has_a_mark_of_its_own(fixed_record):
    picture = drawn(fixed_record)
    counts = count_checks(fixed_record)
    assert counts == {"exact": 5, "relocated": 1, "unresolved": 2}
    assert len(those(picture, "exact")) == 5
    assert len(those(picture, "relocated")) == 1
    assert len(those(picture, "unresolved")) == 2


def test_an_arc_runs_from_the_end_of_its_passage_back_to_the_sentence_it_names(fixed_record):
    picture = drawn(fixed_record)
    # Cicero's first pin: made at the end of its first sentence, at Broad's first.
    first = those(picture, "exact")[1]
    begins, lands = ends(first)
    assert begins == pytest.approx(sentence(picture, 2, 0)[1], abs=3)
    left, right = sentence(picture, 1, 0)
    assert left < lands < right
    # A pin over two sentences comes down between them.
    _, lands = ends(those(picture, "exact")[2])
    assert sentence(picture, 2, 2)[0] < lands < sentence(picture, 2, 3)[1]
    # A relocated pin comes down where its words were found, not where it said they were.
    _, lands = ends(*those(picture, "relocated"))
    left, right = sentence(picture, 1, 4)
    assert left < lands < right


def test_an_arc_has_the_colour_of_the_speaker_who_made_the_pin(fixed_record):
    picture = drawn(fixed_record)
    makers = [arc.get("stroke") for arc in those(picture, "exact")]
    colour = drawing.LIGHT
    assert makers == [colour[name] for name in ("Broad", "Cicero", "Omnibus", "Cicero", "Cicero")]


def test_a_relocated_pin_is_told_by_its_line_and_an_unresolved_one_by_its_shape(fixed_record):
    picture = drawn(fixed_record)
    assert all(arc.get("stroke-dasharray") is None for arc in those(picture, "exact"))
    assert all(arc.get("stroke-dasharray") for arc in those(picture, "relocated"))
    assert all("A" not in mark.get("d") for mark in those(picture, "unresolved"))
    assert "dashed: relocated" in " ".join(said(picture))
    assert "no arc: unresolved" in " ".join(said(picture))


def test_the_key_names_only_what_is_there(fixed_record):
    for one in fixed_record["speeches"]:
        for part in one["segments"]:
            part["pins"] = [made for made in part["pins"] if made["check"] == "exact"]
    words = " ".join(said(drawn(fixed_record)))
    assert "relocated" not in words.replace("0 relocated", "")
    assert "unresolved" not in words.replace("0 unresolved", "")


def test_the_heading_counts_the_pins(fixed_record):
    assert "8 pins: 5 exact, 1 relocated, 2 unresolved" in said(drawn(fixed_record))
    several = said(drawn(fixed_record, fixed_record))
    assert "16 pins in 2 sittings: 10 exact, 2 relocated, 4 unresolved" in several


def test_a_motion_is_shown_as_it_was_written(fixed_record):
    fixed_record["motion"] = "This house <b>would</b> ban homework & naps."
    assert fixed_record["motion"] in said(drawn(fixed_record))


def test_a_long_motion_is_broken_into_lines_and_loses_no_word(fixed_record):
    motion = "This house would rather be remembered for one great work than for many good ones."
    other = copy.deepcopy(fixed_record)
    other["motion"] = motion
    picture = drawn(other, fixed_record)
    [title] = [one for one in those(picture, "motion") if "remembered" in "".join(one.itertext())]
    lines = ["".join(line.itertext()) for line in title]
    assert len(lines) == 2
    assert " ".join(lines) == f"1. {motion}"


@pytest.mark.parametrize("words", [16, 60])
def test_no_arc_runs_through_a_long_motion(fixed_record, words):
    """With several sittings in one picture, a row is as tall as its longest motion needs."""
    other = copy.deepcopy(fixed_record)
    other["motion"] = "This house " + "believes " * words
    picture = drawn(fixed_record, other, fixed_record)
    *_, tall = map(float, picture.get("viewBox").split())
    lowest = {}
    for title in those(picture, "motion"):
        down = [float(line.get("dy")) for line in title]
        lowest[float(title.get("y"))] = max(
            float(title.get("y")) + sum(down), lowest.get(float(title.get("y")), 0)
        )
    first, second = sorted(lowest)
    tops = [
        float(numbers[1]) - float(numbers[3])
        for arc in those(picture, "exact")
        if (numbers := re.findall(r"-?[0-9.]+", arc.get("d")))
    ]
    assert all(top > lowest[first] for top in tops)
    assert all(top > lowest[second] for top in tops if top > second)
    assert any(top > second for top in tops)
    bars = [float(one.get("y")) for one in picture.iter(SVG + "rect") if one.get("data-paper")]
    assert min(bars) < second < max(bars) < tall, "a row begins under the one before it"


def test_a_motion_with_a_character_no_picture_can_hold_is_still_drawn(fixed_record):
    fixed_record["motion"] = "This house hears a \x07 bell \ud800."
    assert "This house hears a \ufffd bell \ufffd." in said(drawn(fixed_record))
    family = "This house is for the \U0001f469\u200d\U0001f467."
    fixed_record["motion"] = family
    assert family in said(drawn(fixed_record)), "the sign that joins two emoji is no such one"


def test_a_short_speech_is_as_wide_as_its_words(fixed_record):
    """The sliver in the picture of the six is a note of 22 words, and it is drawn as that."""
    short, long = fixed_record["speeches"][:2]
    for one, words in ((short, 4), (long, 400)):
        text = "word " * (words - 1) + "end."
        one.update(segments=[{"text": text, "pins": []}], sentences=[text])
    del fixed_record["speeches"][2:]
    picture = drawn(fixed_record)
    widths = [right - left for left, right in (sentence(picture, n, 0) for n in (1, 2))]
    assert widths[1] / widths[0] == pytest.approx(100, rel=0.5)


def test_a_declined_speech_is_drawn_empty_and_named(fixed_record):
    fixed_record["speeches"][2] = speech(3, "Omnibus", "opening", [], state="declined")
    fixed_record["speeches"][3]["segments"] = [{"text": "So be it.", "pins": []}]
    picture = drawn(fixed_record)
    [empty] = those(picture, "declined")
    assert empty.get("fill") == "none" and float(empty.get("width")) > 10
    assert "declined" in said(picture)


def test_a_sitting_that_stopped_says_so(fixed_record):
    assert "stopped after 4 of 9 speeches" in " ".join(said(drawn(fixed_record)))


def test_a_stand_in_record_is_never_drawn_as_a_real_one(fixed_record):
    assert fixed_record["provenance"] == "stand-in"
    assert "STAND-IN RECORD: a script, not a debate" in said(drawn(fixed_record))
    real = copy.deepcopy(fixed_record) | {"provenance": "live"}
    assert "STAND-IN" not in " ".join(said(drawn(real)))
    assert "STAND-IN RECORD: a script, not a debate" in said(drawn(real, fixed_record))


def test_a_sitting_with_no_speech_yet_can_be_drawn(fixed_record):
    fixed_record["speeches"] = []
    assert "0 pins: 0 exact, 0 relocated, 0 unresolved" in said(drawn(fixed_record))


def test_a_past_ruling_on_the_table_has_its_own_place(fixed_record):
    fixed_record["book"] = {
        "handed": True,
        "ruling": {"case": "case-009", "sentences": ["It stood for.", "It was narrow."]},
    }
    fixed_record["speeches"][0]["segments"][0]["pins"] = [pin("ruling", 1, 2, "It was narrow.")]
    picture = drawn(fixed_record)
    _, lands = ends(those(picture, "exact")[0])
    left, right = sentence(picture, "ruling", 1)
    assert left < lands < right
    fixed_record["book"]["handed"] = False
    fixed_record["speeches"][0]["segments"][0]["pins"] = []
    assert not [one for one in drawn(fixed_record).iter() if one.get("data-paper") == "ruling"]


def test_every_committed_sitting_can_be_drawn_inside_its_frame():
    for path in committed_records():
        record = json.loads(path.read_text(encoding="utf-8"))
        for dark in (False, True):
            picture = drawn(record, dark=dark)
            _, _, wide, tall = map(float, picture.get("viewBox").split())
            arcs = [one for kind in ("exact", "relocated") for one in those(picture, kind)]
            assert len(arcs) == sum(
                made["check"] != "unresolved" for one in record["speeches"] for made in pins_of(one)
            )
            for arc in arcs:
                begins, lands = ends(arc)
                assert 0 < lands < begins < wide
            for block in picture.iter(SVG + "rect"):
                if block.get("data-paper"):
                    left, right = span(block)
                    assert 0 < left < right < wide
                    assert 0 < float(block.get("y")) < tall


def test_the_same_record_is_drawn_the_same_every_time(fixed_record):
    assert drawing.draw([fixed_record]) == drawing.draw([copy.deepcopy(fixed_record)])
    assert drawing.draw([fixed_record]) != drawing.draw([fixed_record], dark=True)


# --- The command ------------------------------------------------------------------------------


def run(*argv):
    out = io.StringIO()
    return cli.main([str(one) for one in argv], out=out), out.getvalue()


@pytest.fixture
def kept(tmp_path, fixed_record):
    path = tmp_path / "sitting.json"
    path.write_text(json.dumps(fixed_record), encoding="utf-8")
    return path


def test_the_command_writes_the_picture_and_names_it(kept, tmp_path, fixed_record):
    target = tmp_path / "pins.svg"
    code, screen = run("draw", kept, "--out", target)
    assert code == 0 and str(target) in screen
    assert target.read_text(encoding="utf-8") == drawing.draw([fixed_record])
    code, _ = run("draw", kept, kept, "--out", target, "--dark", "--over")
    assert code == 0
    assert target.read_text(encoding="utf-8") == drawing.draw([fixed_record] * 2, dark=True)


def test_the_command_never_writes_over_a_file_unless_it_is_told_to(kept, tmp_path):
    target = tmp_path / "pins.svg"
    target.write_text("something else", encoding="utf-8")
    code, screen = run("draw", kept, "--out", target)
    assert code == 2 and "--over" in screen
    assert target.read_text(encoding="utf-8") == "something else"


def test_the_command_never_writes_over_a_record_it_draws(kept):
    code, screen = run("draw", kept, "--out", kept, "--over")
    assert code == 2 and "one of the records" in " ".join(screen.split())
    assert json.loads(kept.read_text(encoding="utf-8"))["speeches"]


def test_a_record_that_does_not_hold_is_not_drawn(kept, tmp_path, fixed_record):
    fixed_record["speeches"][1]["segments"][0]["pins"][0]["words"] = "What is play for?"
    kept.write_text(json.dumps(fixed_record), encoding="utf-8")
    code, screen = run("draw", kept, "--out", tmp_path / "pins.svg")
    assert code == 1 and "does not hold" in screen
    assert not (tmp_path / "pins.svg").exists()


def test_a_folder_that_is_not_there_is_said_plainly(kept, tmp_path):
    code, screen = run("draw", kept, "--out", tmp_path / "no" / "pins.svg")
    assert code == 1 and "could not be written" in " ".join(screen.split())
