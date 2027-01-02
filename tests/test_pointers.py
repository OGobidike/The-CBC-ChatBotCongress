"""The pointers a hosted speaker writes: how a mark is read, checked and taken out."""

import io

import pytest
from conftest import blank_record, speech

from cbc import pointers, printer
from cbc.record import make_pin, pins_of, unplaced_pin, verify

MAP = [
    "A map is only a promise about the road.",
    "No.",
    'He said—and I quote—"the road is long", and it was.',
    "A map is only a picture, my friend says.",
    "We promised her a house, and a house she shall have.",
    "No.",
    "Roads change.",
]
PLAIN = ["Let us be plain.", "A promise binds."]


@pytest.fixture
def record(personas):
    """Two speeches in, so that the third can point at either, or at the motion."""
    record = blank_record(personas)
    record["speeches"] = [
        speech(1, "Broad", "opening", MAP, (" ".join(MAP),)),
        speech(2, "Cicero", "opening", PLAIN, (" ".join(PLAIN),)),
    ]
    return record


def given(segments):
    """Segments as the helper that makes a speech takes them."""
    return [(segment["text"], *segment["pins"]) for segment in segments]


def pin_of(mark, record):
    return pointers.pin_for(mark, record, 3)


# --- Reading a mark ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("mark", "read"),
    [
        ('3.5 "A map is only a"', (3, 5, 5, "A map is only a")),
        ("3.5 “A map is only a”", (3, 5, 5, "A map is only a")),
        ("3.5 'A map is only a'", (3, 5, 5, "A map is only a")),
        ("3.5 A map is only a", (3, 5, 5, "A map is only a")),
        ('  3 . 5   "A map"  ', (3, 5, 5, "A map")),
        ('3.5-7 "A map"', (3, 5, 7, "A map")),
        ('3.5–3.7 "A map"', (3, 5, 7, "A map")),
        ('3.5: "A map"', (3, 5, 5, "A map")),
        ('0.1 "This house would"', (0, 1, 1, "This house would")),
        ('3.5 ""The map" is only a"', (3, 5, 5, '"The map" is only a')),
        ('3.5"A map"', (3, 5, 5, "A map")),
        ("3.5", (3, 5, 5, "")),
    ],
)
def test_a_mark_is_read_as_paper_sentence_and_words(mark, read):
    assert tuple(pointers.read(mark)) == read


@pytest.mark.parametrize(
    "mark",
    ["", "see above", '3 "A map"', '3.0 "A map"', '3.7-5 "A map"', '3.5-4.7 "A map"', '-3.5 "A"'],
)
def test_a_mark_in_no_such_form_is_not_read(mark):
    assert pointers.read(mark) is None


# --- Checking it ------------------------------------------------------------------------------


def test_the_sentence_named_begins_with_the_words_so_the_pin_is_exact(record):
    assert pin_of('1.1 "A map is only a"', record) == {
        "paper": 1,
        "first": 0,
        "last": 1,
        "words": MAP[0],
        "check": "exact",
    }


def test_the_words_given_may_be_three_or_four_or_more_than_five(record):
    for words in ("A map is", "A map is only", "A map is only a promise about", MAP[0]):
        assert pin_of(f'1.1 "{words}"', record)["check"] == "exact"


def test_one_or_two_words_hold_only_when_they_are_the_whole_sentence(record):
    for words in ("A", "A map"):
        assert pin_of(f'1.1 "{words}"', record)["check"] == "unresolved"
        assert pin_of(f'1.2 "{words}"', record)["check"] == "unresolved", "nor are they relocated"
    for words in ("Roads change.", "Roads change"):
        assert pin_of(f'1.7 "{words}"', record)["check"] == "exact"


def test_half_a_word_is_not_the_word(record):
    assert pin_of('1.1 "A map is on"', record)["check"] == "unresolved"
    assert pin_of('1.1 "A ma"', record)["check"] == "unresolved"


def test_a_comma_after_the_fifth_word_may_be_left_out(record):
    assert pin_of('1.5 "We promised her a house"', record)["check"] == "exact"
    assert pin_of('1.5 "We promised her a house,"', record)["check"] == "exact"


def test_only_the_words_are_compared_and_nothing_between_them(record):
    for words in (
        "He said—and I quote—“the",
        'He  said - and I quote -- "the',
        "He said, and I quote, the",
        "he said and I quote",
        "He said—and",
        "He said—and I quote...",
        "He said—and I quote…",
        "*He said—and I quote*",
    ):
        assert pin_of(f'1.3 "{words}"', record)["check"] == "exact", words
    for words in ("He says and I quote", "He said and we quote", "said and I quote", "He and I"):
        assert pin_of(f'1.3 "{words}"', record)["check"] == "unresolved", words


def test_an_apostrophe_is_part_of_its_word(personas):
    record = blank_record(personas)
    said = ["It's the rule’s own fault.", "Its the rule we want."]
    record["speeches"] = [speech(1, "Broad", "opening", said, (" ".join(said),))]
    assert pointers.pin_for('1.1 "It’s the rule\'s own"', record, 2)["check"] == "exact"
    assert pointers.pin_for('1.1 "Its the rules own"', record, 2)["check"] == "unresolved"
    assert pointers.pin_for('1.1 "It\'s the"', record, 2)["check"] == "unresolved", "two words"
    assert pointers.pin_for('1.1 "Its the rule"', record, 2)["check"] == "relocated"


@pytest.mark.parametrize(
    "words",
    [
        '""Right" is not the same"',
        '"Right" is not the same"',
        "\"'Right' is not the same\"",
        "“‘Right’ is not the same”",
        '"Right is not the same"',
        "Right is not the same",
    ],
)
def test_a_sentence_that_opens_with_a_quotation_is_pointed_at_in_any_marks(personas, words):
    record = blank_record(personas)
    said = ['"Right" is not the same as kind.', "So I say."]
    record["speeches"] = [speech(1, "Broad", "opening", said, (" ".join(said),))]
    assert pointers.pin_for(f"1.1 {words}", record, 2)["check"] == "exact"


def test_words_found_in_one_other_sentence_of_the_paper_are_relocated(record):
    assert pin_of('1.2 "Roads change."', record) == {
        "paper": 1,
        "first": 6,
        "last": 7,
        "words": "Roads change.",
        "check": "relocated",
        "stated_first": 1,
        "stated_last": 2,
    }


def test_a_sentence_number_past_the_end_can_still_be_relocated(record):
    found = pin_of('1.99 "Roads change."', record)
    assert (found["check"], found["first"], found["stated_first"]) == ("relocated", 6, 98)


def test_words_found_in_two_other_sentences_are_unresolved(record):
    found = pin_of('1.3 "A map is only a"', record)
    assert found["check"] == "unresolved"
    assert found["words"] == "A map is only a"


def test_two_sentences_that_say_the_same_leave_the_pointer_unresolved(record):
    # The record's own check would find the first "No." by itself, so this pin names no place.
    assert pin_of('1.1 "No."', record) == unplaced_pin("No.")


def test_words_are_never_looked_for_in_another_paper(record):
    found = pin_of('1.2 "A promise binds."', record)
    assert (found["paper"], found["check"]) == (1, "unresolved")


def test_a_pointer_at_the_motion(record):
    assert pin_of('0.1 "This house would rather be"', record)["check"] == "exact"


@pytest.mark.parametrize("paper", [3, 4, 99])
def test_a_paper_that_was_not_handed_out_is_no_paper(record, paper):
    assert pin_of(f'{paper}.1 "A map is only a"', record) == unplaced_pin("A map is only a")


def test_a_speech_that_was_declined_is_no_paper(record):
    record["speeches"][1] |= {"state": "declined", "segments": [], "sentences": []}
    assert pin_of('2.1 "Let us be plain."', record) == unplaced_pin("Let us be plain.")


def test_a_pointer_with_no_words_is_unresolved_even_at_a_real_sentence(record):
    found = pin_of("1.1", record)
    assert (found["paper"], found["first"], found["check"]) == (1, 0, "unresolved")


@pytest.mark.parametrize("words", ["", "..."])
def test_a_sentence_without_a_word_cannot_be_pointed_at(personas, words):
    record = blank_record(personas)
    record["speeches"] = [speech(1, "Broad", "opening", ["...", "So."], ("... So.",))]
    assert pointers.pin_for(f'1.1 "{words}"', record, 2)["check"] == "unresolved"


def test_a_mark_that_cannot_be_read_is_kept_as_it_was_written(record):
    assert pin_of("see above", record) == unplaced_pin("see above")


def test_a_run_takes_the_words_of_its_first_sentence(record):
    found = pin_of('1.4-6 "A map is only a picture,"', record)
    assert (found["check"], found["first"], found["last"]) == ("exact", 3, 6)
    assert found["words"] == MAP[3] + MAP[4] + MAP[5]


def test_a_relocated_run_keeps_its_length(record):
    found = pin_of('1.1-2 "We promised her a house"', record)
    assert (found["check"], found["first"], found["last"]) == ("relocated", 4, 6)
    assert (found["stated_first"], found["stated_last"]) == (0, 2)


def test_a_run_that_goes_past_the_end_is_unresolved(record):
    assert pin_of('1.7-9 "Roads change."', record)["check"] == "unresolved"
    assert pin_of('1.1-3 "Roads change."', record)["check"] == "unresolved"


def test_every_pin_made_here_passes_the_records_own_check(record):
    marks = [
        f'{paper}.{first}{run} "{words}"'
        for paper in (0, 1, 2, 3)
        for first in (1, 2, 3, 7, 50)
        for run in ("", f"-{first + 1}")
        for words in ("A map is only a", "No.", "Roads change.", "A promise binds.", "Nothing", "")
    ]
    text = "Well. " + " ".join(f"[[{mark}]]" for mark in marks)
    segments, kept = pointers.segments(text, record, 3)
    record["speeches"].append(speech(3, "Omnibus", "opening", ["Well."], *given(segments)))
    assert kept == [mark.strip() for mark in marks]
    assert len(pins_of(record["speeches"][2])) == len(marks)
    assert verify(record) == []


def test_an_exact_pin_is_the_one_the_record_itself_would_make(record):
    assert pin_of('1.7 "Roads change."', record) == make_pin(MAP, 1, 6, 7, "Roads change.")


# --- Taking the marks out ---------------------------------------------------------------------


def parts(*pieces):
    reader = pointers.Reader()
    given = [part for piece in pieces for part in reader.take(piece)] + reader.close()
    joined = []
    for kind, text in given:
        if kind == "words" and joined and joined[-1][0] == "words":
            joined[-1] = ("words", joined[-1][1] + text)
        else:
            joined.append((kind, text))
    return joined


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("No mark at all.\n\nNone. ", [("words", "No mark at all.\n\nNone. ")]),
        (
            "Granted. [[1.1 x]] Next.",
            [("words", "Granted."), ("mark", "1.1 x"), ("words", " Next.")],
        ),
        ("Granted [[1.1 x]].", [("words", "Granted"), ("mark", "1.1 x"), ("words", ".")]),
        ("Granted.[[1.1 x]]Next", [("words", "Granted."), ("mark", "1.1 x"), ("words", " Next")]),
        ("Granted. [[1.1 x]]Next", [("words", "Granted."), ("mark", "1.1 x"), ("words", " Next")]),
        (
            "One. [[1.1 x]] [[1.2 y]] Two.",
            [("words", "One."), ("mark", "1.1 x"), ("mark", "1.2 y"), ("words", " Two.")],
        ),
        ("One.\n\n[[1.1 x]] Two.", [("words", "One."), ("mark", "1.1 x"), ("words", "\n\nTwo.")]),
        ("One. [[1.1 x]]\n\nTwo.", [("words", "One."), ("mark", "1.1 x"), ("words", "\n\nTwo.")]),
        ("One. [[1.1 x]]\n", [("words", "One."), ("mark", "1.1 x")]),
        ("[[1.1 x]] One.", [("mark", "1.1 x"), ("words", " One.")]),
        ("A [single] one, a[0][1].", [("words", "A [single] one, a[0][1].")]),
        ("It breaks off [[1.1 x", [("words", "It breaks off [[1.1 x")]),
        ("It breaks [[1.1\nx]] off", [("words", "It breaks [[1.1\nx]] off")]),
        ("It ends [", [("words", "It ends [")]),
        (
            "Once. [[1.1 x] It is spoken. [[1.2 y]] So.",
            [("words", "Once. [[1.1 x] It is spoken."), ("mark", "1.2 y"), ("words", " So.")],
        ),
    ],
)
def test_the_marks_come_out_and_the_speech_still_reads(text, expected):
    assert parts(text) == expected
    assert parts(*text) == expected, "one letter at a time"


def test_words_are_handed_on_as_soon_as_they_cannot_be_part_of_a_mark():
    reader = pointers.Reader()
    assert reader.take("Granted") == [("words", "Granted")]
    assert reader.take(". ") == [("words", ".")]  # the space may stand before a mark
    assert reader.take("[") == []
    assert reader.take('[1.1 "x"') == []
    assert reader.take("]]") == [("mark", '1.1 "x"')]


def test_a_passage_is_kept_with_the_pins_that_follow_it(record):
    text = 'Granted. [[1.1 "A map is only a"]] [[2.2 "A promise"]] But no further.'
    segments, marks = pointers.segments(text, record, 3)
    assert [segment["text"] for segment in segments] == ["Granted.", " But no further."]
    assert [len(segment["pins"]) for segment in segments] == [2, 0]
    assert marks == ['1.1 "A map is only a"', '2.2 "A promise"']


@pytest.mark.parametrize(
    "text, count",
    [
        ('It is so. [1.1 "A map is only a"]', 1),
        ("It is so. (1.1 “A map is only a”)", 1),
        ('It is so. 1.1 "A map is only a"', 1),
        ('It is so. [[1.1 "A map\nis only a"]]', 1),
        ('It is so. [[1.1 "A map is only a"', 1),
        ("It is so [1.1]. And so (2.3-5).", 2),
        ("It is so [1.1 A map is only a]. And so 2.3: 'A promise binds.'", 2),
        ('It is so. [[1.1 "A map is only a"] And so it stays.', 1),
        ('So (see 1.1), so (Broad, 1.1), so **1.1** "A map", so ["A map" 1.1].', 4),
        ('Sentence 1.1 says so. So does 1.3 — "He said", and 1.4–1.5.', 3),
        ('It is so. [[1.1 "A map is only a"]]', 0),
        (
            "It cost $3.5 and rose by 3.5%, [3] of us saw it, and 12.5 or 1.2.3 is no such number.",
            0,
        ),
    ],
)
def test_a_number_like_a_pointers_is_found_among_the_words(text, count, record):
    said, _ = pointers.segments(text, record, 3)
    assert pointers.numbers_left("".join(part["text"] for part in said)) == count


@pytest.mark.parametrize("mark", ['Paper 1.1 "A map is only a"', '"A map is only a" 1.1'])
def test_what_stands_in_double_brackets_is_taken_out_even_in_another_form(record, mark):
    [passage], marks = pointers.segments(f"So it is. [[{mark}]]", record, 3)
    assert (passage["text"], marks) == ("So it is.", [mark])
    assert [pin["check"] for pin in passage["pins"]] == ["unresolved"]
    record["speeches"].append(speech(3, "Omnibus", "opening", ["x"], ("x",)))
    assert pointers.at_another_speaker(mark, record, 3)


def test_a_pointer_is_at_ones_own_words_only_when_they_were_said_before(record):
    record["speeches"].append(speech(3, "Broad", "rebuttal", ["x"], ("x",)))
    at = [pointers.at_another_speaker(f'{n}.1 "A map"', record, 3) for n in range(5)]
    assert at == [False, False, True, True, True]


def test_two_pointers_in_one_pair_of_brackets_are_one_and_unresolved(record):
    for mark in (
        '1.1 "A map is only a", 2.2 "A promise binds."',
        "1.1, 2.2",
        '1.7 "No." 1.2 "No."',
    ):
        segments, marks = pointers.segments(f"So it is. [[{mark}]]", record, 3)
        assert marks == [mark]
        assert [pin["check"] for pin in segments[0]["pins"]] == ["unresolved"]


def test_a_speech_that_is_all_marks_has_no_words(record):
    segments, marks = pointers.segments('[[1.1 "A map is only a"]]', record, 3)
    assert "".join(segment["text"] for segment in segments) == ""
    assert marks == ['1.1 "A map is only a"']


def test_a_speech_typed_live_reads_as_its_replay(record):
    text = (
        'My friend has granted it. [[1.1 "A map is only a"]] [[9.9 "x"]] '
        "So be it [[see above]].\n\n"
        "Then let the house weigh what is left of the case, line by line, until it is done."
    )
    segments, _ = pointers.segments(text, record, 3)
    said = speech(3, "Omnibus", "opening", ["x"], *given(segments))
    replayed = io.StringIO()
    typist = printer.Typist(replayed)
    for segment in said["segments"]:
        typist.words(segment["text"])
        typist.markers(len(segment["pins"]))
    typist.close()
    for size in (1, 7, 1000):
        live = io.StringIO()
        typist, reader = printer.Typist(live), pointers.Reader()
        for start in range(0, len(text), size):
            pointers.show(reader.take(text[start : start + size]), typist)
        pointers.show(reader.close(), typist)
        typist.close()
        assert live.getvalue() == replayed.getvalue()
    assert "granted it. [1] [2] So be it [3].\n\nThen let" in replayed.getvalue()
