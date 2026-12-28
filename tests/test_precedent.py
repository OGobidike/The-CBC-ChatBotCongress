"""The rules of the Book of Precedent: what one ruling settles, when two motions ask one
question, and what a later ruling does to the one that stands. No key, no network, no cost."""

import copy
import itertools
import re
from pathlib import Path

import pytest
from book_standin import ANOTHER, FIRST, IN_OTHER_WORDS, TURNED

from cbc import chair, chamber, precedent, ruling, seats
from cbc.precedent import FOLLOWS, NOTHING, OVERTURNS, WITHOUT

ROOT = Path(precedent.__file__).resolve().parents[2]
PLAN = ROOT / precedent.PLAN


def entry(holds="for", *, motion=FIRST, question="case-001", turned=False, had=None, handed=True):
    """An entry with what the rules look at. `had` names the past ruling its sitting had."""
    table = None
    if had is not None:
        table = {"case": had, "version": 1, "sha256": "0" * 64, "handed": handed, "by": {}}
    named = {"speaker": "Broad", "side": holds, "margin": "clear"} if holds else None
    return {
        "motion": motion,
        "question": question,
        "turned": turned,
        "holds": holds,
        "reason": "It met every point." if holds else None,
        "reason_left_out": None,
        "rulings": [named] * 3,
        "judged": "2027-01-04T09:00:00Z",
        "table": table,
        "standing": {"kind": precedent.FIRST, "case": None, "same_way": None},
    }


def book(*entries):
    return [precedent.new_case(n, made) for n, made in enumerate(entries, 1)]


def judged(day):
    """A case, "case-002", whose ruling was made on that day."""
    return precedent.new_case(2, entry() | {"judged": f"2027-01-{day:02d}T09:00:00Z"})


def standing(*entries):
    """What each case did as it entered, and what stands on each question at the end."""
    found = precedent.reckon(book(*entries))
    return [found["standing"][name]["kind"] for name in sorted(found["standing"])], found["stands"]


# --- The plan and the words -----------------------------------------------------------------


def test_the_plan_and_the_words_are_as_they_were_frozen():
    assert not precedent.plan_has_changed(PLAN.read_bytes())
    assert not precedent.words_have_changed()


def test_a_plan_with_one_letter_changed_is_caught():
    plan = PLAN.read_bytes()
    assert precedent.plan_has_changed(plan.replace(b"question", b"Question", 1))


@pytest.mark.parametrize(
    ("module", "name"),
    [
        (chamber, "_ON_THE_TABLE_WITH_RULING"),
        (chamber, "_RULING_TITLE"),
        (chamber, "_RULING_CONTEXT"),
        (seats, "_WITH_RULING"),
        (precedent, "MAY_NAME_A_SPEAKER"),
        (precedent, "NOTHING_TO_PRINT"),
    ],
)
def test_a_change_to_any_text_the_speakers_are_sent_is_caught(monkeypatch, module, name):
    monkeypatch.setattr(module, name, getattr(module, name) + " ")
    assert precedent.words_have_changed()


@pytest.mark.parametrize(
    ("module", "name"),
    [(chair, "_ON_THE_RULING"), (precedent, "_TODAY"), (precedent, "_LABELS")],
)
def test_a_change_to_any_one_of_the_texts_kept_together_is_caught(monkeypatch, module, name):
    texts = getattr(module, name)
    for key in texts:
        monkeypatch.setattr(module, name, texts | {key: texts[key] + "."})
        assert precedent.words_have_changed(), key


@pytest.mark.parametrize("name", ["_PAPER", "_ORDINALS"])
def test_a_change_to_the_papers_paragraphs_is_caught(monkeypatch, name):
    texts = list(getattr(precedent, name))
    for place in range(len(texts)):
        changed = [text + "." if n == place else text for n, text in enumerate(texts)]
        monkeypatch.setattr(precedent, name, tuple(changed))
        assert precedent.words_have_changed(), place


def test_the_code_holds_the_docket_and_the_plans_own_rewordings():
    plan = PLAN.read_text(encoding="utf-8")
    docket = ruling.docket_motions((ROOT / "docket" / "motions.md").read_text(encoding="utf-8"))
    other = re.findall(r"^   - In other words: (.+)$", plan, re.MULTILINE)
    turned = re.findall(r"^   - The other way round: (.+)$", plan, re.MULTILINE)
    assert precedent.REWORDED == tuple(zip(docket, other, turned, strict=True))
    assert len(precedent.REWORDED) == 6


# --- When two motions ask one question ------------------------------------------------------


def test_every_wording_in_the_plan_is_known_whichever_came_first():
    for row in precedent.REWORDED:
        for held, first in enumerate(row):
            for asked, motion in enumerate(row):
                cases = book(entry(motion=first))
                turned = (held == 2) != (asked == 2)
                assert precedent.known(cases, motion) == ("case-001", turned)


def test_the_plans_questions_are_told_apart():
    cases = book(entry(motion=FIRST), entry(motion=ANOTHER, question="case-002"))
    for number, row in enumerate(precedent.REWORDED):
        expected = {0: "case-001", 5: "case-002"}.get(number)
        for motion in row:
            found = precedent.known(cases, motion)
            assert (found and found[0]) == expected


def test_a_motion_already_turned_round_keeps_its_own_way_round():
    # The second case put the question the other way round. Asked in its own words again, the
    # motion is still the other way round from the question's first motion.
    cases = book(entry(), entry(motion=TURNED, turned=True))
    assert precedent.known(cases, TURNED) == ("case-001", True)
    assert precedent.known(cases, IN_OTHER_WORDS) == ("case-001", False)
    # The same holds when only the turned case can be matched through the plan's list.
    renamed = book(entry(motion="This house likes cheese."), entry(motion=TURNED, turned=True))
    assert precedent.known(renamed, TURNED) == ("case-001", True)
    assert precedent.known(renamed, FIRST) == ("case-001", False)


def test_letter_case_spacing_and_the_last_stop_do_not_make_a_new_motion():
    asked = "this house believes  a Good question teaches more than a good answer"
    assert precedent.known(book(entry()), asked) == ("case-001", False)
    assert precedent.known(book(entry()), asked.replace("good answer", "bad answer")) is None
    cases = book(entry(motion="This house believes the critic's “no” is well-meant."))
    asked = 'This house believes the critic’s "no" is well\u2011meant'
    assert precedent.known(cases, asked) == ("case-001", False)


def test_an_accent_written_as_one_sign_or_as_two_is_the_same_word():
    cases = book(entry(motion="This house would ban caf\u00e9 music."))
    assert precedent.known(cases, "This house would ban cafe\u0301 music.") == ("case-001", False)


def test_vowel_signs_are_part_of_a_word():
    # Two Hindi motions with the same consonants and other vowels: "day, night" and "gift, way".
    assert precedent.touching(book(entry(motion="दिन रात")), "दान रीत") == []


@pytest.mark.parametrize(
    ("held", "asked"),
    [
        (
            "This house believes C++ is better than C#.",
            "This house believes C# is better than C++.",
        ),
        ("An A- in physics beats a B+ in art.", "An A+ in physics beats a B- in art."),
        ("This house would pay 5% more.", "This house would pay $5 more."),
        ("This house believes -1 is bigger than 1.", "This house believes 1 is bigger than -1."),
        ("यह सदन किताब को चुनता है।", "यह सदन कताब को चुनता है।"),
    ],
)
def test_motions_that_differ_in_a_sign_are_two_motions_and_are_asked_about(held, asked):
    cases = book(entry(motion=held))
    assert precedent.known(cases, asked) is None
    assert [near["case"] for near in precedent.touching(cases, asked)] == ["case-001"]


@pytest.mark.parametrize(
    ("held", "asked", "shared"),
    [
        ("Less is more.", "More is less.", ["is", "less", "more"]),
        ("This house believes zoos are wrong.", "This house believes zoos are right.", ["zoos"]),
        ("This house would ban zoos.", "This house would not ban zoos.", ["ban", "zoos"]),
        ("This house believes zoos are wrong.", "This house believes maps are right.", None),
        # One word in common is no reason to stop when both motions have more to share.
        ("This house would close every city zoo.", "This house would feed each zoo keeper.", None),
    ],
)
def test_a_short_motion_is_asked_about_when_it_shares_one_word(held, asked, shared):
    found = precedent.touching(book(entry(motion=held)), asked)
    assert [near["shared"] for near in found] == ([shared] if shared else [])


@pytest.mark.parametrize(
    ("motion", "shared"),
    [
        ("This house thinks questions teach us more than lessons do.", ["questions", "teach"]),
        ("Good questions make good answers.", ["answers", "good", "questions"]),
        ("This house believes a good breakfast matters more than a good lunch.", None),
        ("This house would teach every child to swim.", None),
    ],
)
def test_a_motion_that_shares_two_words_is_asked_about(motion, shared):
    found = precedent.touching(book(entry()), motion)
    assert [near["shared"] for near in found] == ([shared] if shared else [])


def test_the_question_that_shares_the_most_words_comes_first_and_only_once():
    cases = book(
        entry(motion="This house believes tigers fear water."),
        entry(motion="This house believes old tigers fear deep water.", question="case-002"),
        entry(motion="Old tigers fear water.", question="case-002"),
    )
    found = precedent.touching(cases, "Do old tigers fear deep water?")
    assert [(near["case"], len(near["shared"])) for near in found] == [
        ("case-002", 5),
        ("case-001", 3),
    ]
    # Of two cases on one question that share as many words, the earlier is named.
    cases = book(entry(), entry(motion=IN_OTHER_WORDS), entry(motion=FIRST))
    (found,) = precedent.touching(cases, "Is a good question better than a good answer?")
    assert found["case"] == "case-001"


# --- Before a sitting -----------------------------------------------------------------------


def test_an_empty_book_has_nothing_on_any_motion():
    assert precedent.before_a_sitting([], FIRST) is None
    assert precedent.before_a_sitting([], FIRST, apart=True) is None


def test_the_standing_ruling_is_handed_on_a_known_question():
    held = precedent.before_a_sitting(book(entry("against")), IN_OTHER_WORDS)
    assert (held["question"], held["turned"], held["handed"]) == ("case-001", False, True)
    assert (held["ruling"]["case"], held["ruling"]["stands"]) == ("case-001", "against")


def test_the_side_that_stands_is_turned_round_with_the_motion():
    held = precedent.before_a_sitting(book(entry("against")), TURNED)
    assert (held["turned"], held["ruling"]["stands"]) == (True, "for")
    assert held["ruling"]["text"].endswith(
        "Today's motion puts the same question the other way round, so the ruling stands for it."
    )
    # The past motion is quoted with its own side, whichever way round today's is.
    assert f"was: {FIRST}" in held["ruling"]["text"]
    assert "the one against that motion" in held["ruling"]["text"]


def test_unseen_keeps_the_ruling_in_the_record_and_off_the_table():
    held = precedent.before_a_sitting(book(entry()), FIRST, unseen=True)
    assert held["handed"] is False
    assert held["ruling"] == precedent.before_a_sitting(book(entry()), FIRST)["ruling"]


@pytest.mark.parametrize("cases", [[], book(entry(None))], ids=["empty", "nothing stands"])
def test_unseen_with_nothing_to_keep_is_refused(cases):
    with pytest.raises(ValueError, match="Leave --unseen out"):
        precedent.before_a_sitting(cases, FIRST, unseen=True)


def test_a_question_on_which_nothing_stands_is_still_that_question():
    held = precedent.before_a_sitting(book(entry(None)), FIRST)
    assert held == {
        "question": "case-001",
        "first_motion": FIRST,
        "turned": False,
        "told": None,
        "handed": False,
        "ruling": None,
        "words": precedent.words_sha256(),
    }


NEAR = "This house thinks questions teach us more than lessons do."


def test_a_motion_that_may_be_an_old_question_stops_until_a_person_says():
    with pytest.raises(ValueError) as stopped:
        precedent.before_a_sitting(book(entry()), NEAR)
    said = str(stopped.value)
    assert "Nothing was sent or spent." in said
    for words in ("--same case-001", "--reversed case-001", "--apart", "questions, teach"):
        assert words in said


def test_a_person_can_say_which_question_it_is():
    cases = book(entry("for"))
    same = precedent.before_a_sitting(cases, NEAR, same="case-001")
    assert (same["turned"], same["ruling"]["stands"]) == (False, "for")
    turned = precedent.before_a_sitting(cases, NEAR, other_way="1")
    assert (turned["turned"], turned["ruling"]["stands"]) == (True, "against")
    assert same["told"] == {"flag": "same", "of": "case-001"}
    assert turned["told"] == {"flag": "reversed", "of": "case-001"}
    # Plain code knows this one, so nobody's word is needed, and none is kept.
    assert precedent.before_a_sitting(cases, FIRST, same="1")["told"] is None


def test_a_motion_set_apart_by_hand_leaves_a_trace_and_hands_over_nothing():
    held = precedent.before_a_sitting(book(entry("for")), NEAR, apart=True)
    assert (held["question"], held["handed"], held["ruling"]) == (None, False, None)
    assert held["told"] == {"flag": "apart", "of": "case-001"}
    # Where there is nothing to set it apart from, there is nothing to keep.
    assert precedent.before_a_sitting(book(entry("for")), ANOTHER, apart=True) is None


def test_the_other_way_round_from_a_turned_case_is_the_first_way_again():
    cases = book(entry(), entry(motion="Lessons teach us more.", turned=True))
    held = precedent.before_a_sitting(cases, NEAR, other_way="case-002")
    assert (held["question"], held["turned"]) == ("case-001", False)


def test_what_a_person_says_cannot_go_against_what_the_book_knows():
    cases = book(entry(), entry(motion=ANOTHER, question="case-002"))
    for flags in ({"other_way": "case-001"}, {"same": "case-002"}):
        with pytest.raises(ValueError, match="does not agree with what you said of it"):
            precedent.before_a_sitting(cases, FIRST, **flags)
    with pytest.raises(ValueError, match="cannot be set apart"):
        precedent.before_a_sitting(cases, TURNED, apart=True)
    assert precedent.before_a_sitting(cases, TURNED, other_way="case-001")["turned"] is True


@pytest.mark.parametrize("given", ["case-002", "2", "0", "", "case-", "one", "case-001\x1b[2J"])
def test_a_case_that_is_not_there_is_named_plainly(given):
    with pytest.raises(ValueError, match="The Book holds no case") as stopped:
        precedent.case_named(book(entry()), given)
    assert "\x1b" not in str(stopped.value)


@pytest.mark.parametrize("given", ["case-001", "001", "1", " 1 "])
def test_a_case_can_be_named_by_its_number(given):
    assert precedent.case_named(book(entry()), given)["case"] == "case-001"


# --- What a later ruling does ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("later", "did", "stands"),
    [
        (entry("for", had="case-001"), FOLLOWS, "case-001"),
        (entry("against", had="case-001"), OVERTURNS, "case-002"),
        # The other way round, the side turns too.
        (entry("against", turned=True, had="case-001"), FOLLOWS, "case-001"),
        (entry("for", turned=True, had="case-001"), OVERTURNS, "case-002"),
        # Not on the table: the house was not asked, whichever way it went.
        (entry("for"), WITHOUT, "case-001"),
        (entry("against"), WITHOUT, "case-001"),
        (entry("against", had="case-001", handed=False), WITHOUT, "case-001"),
        (entry(None, had="case-001"), NOTHING, "case-001"),
    ],
)
def test_what_a_ruling_does_to_the_one_that_stands(later, did, stands):
    kinds, on = standing(entry("for"), later)
    assert kinds == [precedent.FIRST, did]
    assert on == {"case-001": stands}


def test_a_ruling_that_settles_nothing_leaves_the_question_open_for_the_next():
    kinds, on = standing(entry(None), entry("against"), entry("against", had="case-002"))
    assert kinds == [NOTHING, precedent.FIRST, FOLLOWS]
    assert on == {"case-001": "case-002"}


def test_questions_do_not_touch_each_other():
    other = {"motion": ANOTHER, "question": "case-002"}
    kinds, on = standing(entry("for"), entry("against", **other), entry("for", had="case-001"))
    assert kinds == [precedent.FIRST, precedent.FIRST, FOLLOWS]
    assert on == {"case-001": "case-001", "case-002": "case-002"}


def test_a_ruling_made_on_an_overturned_one_cannot_overturn_what_stands_now():
    # Both later sittings were handed the first ruling. The first of them overturned it, so the
    # second never had the ruling that stands by the time it enters.
    kinds, on = standing(
        entry("for"), entry("against", had="case-001"), entry("for", had="case-001")
    )
    assert kinds == [precedent.FIRST, OVERTURNS, WITHOUT]
    assert on == {"case-001": "case-002"}


def test_the_history_goes_to_the_ruling_that_was_followed_or_overturned():
    cases = book(
        entry("for"),
        entry("for", had="case-001"),
        entry("against", had="case-001"),
        entry("against", had="case-003"),
        entry("against"),
    )
    assert precedent.reckon(cases)["history"] == {
        "case-001": [("followed", "case-002"), ("overturned", "case-003")],
        "case-002": [],
        "case-003": [("followed", "case-004")],
        "case-004": [],
        "case-005": [],
    }


def test_the_changes_still_to_write_are_those_a_file_does_not_hold():
    cases = book(entry("for"), entry("for", had="case-001"), entry("against", had="case-001"))
    waiting = [(case["case"], change, by) for case, change, by in precedent.behind(cases)]
    assert waiting == [("case-001", "followed", "case-002"), ("case-001", "overturned", "case-003")]
    cases[0] = precedent.with_change(cases[0], "followed", cases[1])
    waiting = [(case["case"], change, by) for case, change, by in precedent.behind(cases)]
    assert waiting == [("case-001", "overturned", "case-003")]
    whole = precedent.caught_up(cases)
    assert precedent.behind(whole) == []
    assert [version["change"] for version in whole[0]["versions"]] == [
        "entered",
        "followed",
        "overturned",
    ]


def test_a_change_adds_a_version_that_follows_from_the_one_before_and_touches_nothing():
    (case,) = book(entry("for"))
    before = copy.deepcopy(case)
    changed = precedent.with_change(case, "followed", judged(5))
    assert case == before
    assert changed["versions"][0] == before["versions"][0]
    assert changed["versions"][1] == {
        "version": 2,
        "before": precedent.version_sha256(before["versions"][0]),
        "judged": "2027-01-05T09:00:00Z",
        "change": "followed",
        "by": "case-002",
    }


def test_a_ruling_entered_after_a_later_one_is_named():
    days = [judged(day) for day in (4, 6, 5, 6, 7, 3)]
    cases = [case | {"case": f"case-{n:03d}"} for n, case in enumerate(days, 1)]
    assert precedent.out_of_order(cases) == [("case-003", "case-002"), ("case-006", "case-005")]
    assert precedent.out_of_order(book(entry(), entry())) == []


# --- The words handed over ------------------------------------------------------------------


def test_the_paper_reads_the_same_however_often_the_ruling_was_followed():
    # A line such as "the house has followed it twice" would push the later sittings of a
    # question harder than the first, so what happened to a ruling is kept out of its paper.
    overturned = entry("for") | {"standing": {"kind": OVERTURNS, "case": "x", "same_way": False}}
    for first in (entry("for"), overturned):
        (case,) = book(first)
        texts = [precedent.paper(case, 1, FIRST, False)["text"]]
        for _ in range(3):
            case = precedent.with_change(case, "followed", judged(5))
            made = precedent.paper(case, len(case["versions"]), FIRST, False)
            assert made["sha256"] == precedent.version_sha256(case["versions"][-1])
            texts.append(made["text"])
        assert len(set(texts)) == 1
        assert "follow" not in texts[0] and "overturn" not in texts[0]


def test_the_paper_gives_every_margin_and_claims_only_that_the_speaker_was_the_same():
    (case,) = book(entry("for"))
    assert "The margin was clear each time." in precedent.paper(case, 1, FIRST, False)["text"]
    named = [
        one | {"margin": margin}
        for one, margin in zip(
            entry("for")["rulings"], ("decisive", "narrow", "narrow"), strict=True
        )
    ]
    (case,) = book(entry("for") | {"rulings": named})
    text = precedent.paper(case, 1, FIRST, False)["text"]
    assert "The margins were decisive, then narrow, then narrow." in text
    said = (
        "The judge was shown a letter in place of each speaker's name. It named the same speaker "
        "again when the letters were changed round, and again when it was asked once more. The "
        "margins were"
    )
    assert said in text


def test_the_speakers_are_told_that_the_sides_stand_in_place_of_the_seats():
    (case,) = book(entry("for"))
    said = (
        "The judge's deciding reason was this, with the side each speaker argued that day in "
        "place of their letter: It met every point."
    )
    assert said in precedent.paper(case, 1, FIRST, False)["text"]


def test_a_version_is_dated_by_the_ruling_that_made_it_though_that_one_is_earlier():
    (case,) = book(entry("for") | {"judged": "2027-01-09T09:00:00Z"})
    case = precedent.with_change(case, "followed", judged(5))
    assert [one["judged"][:10] for one in case["versions"]] == ["2027-01-09", "2027-01-05"]


def test_a_reason_that_cannot_be_handed_over_is_said_to_be_left_out():
    without = {"reason": None, "reason_left_out": precedent.MAY_NAME_A_SPEAKER}
    (case,) = book(entry("for") | without)
    text = precedent.paper(case, 1, FIRST, False)["text"]
    said = "left out here, because a name or a lone letter in it may point to a speaker."
    assert said in text
    assert "None" not in text


SIDE = {
    "seats": {
        "Broad": {"stance": "for"},
        "Cicero": {"stance": "against"},
        "Omnibus": {"stance": "for"},
    }
}
KEY = {"A": "Cicero", "B": "Omnibus", "C": "Broad"}


@pytest.mark.parametrize(
    ("said", "read"),
    [
        ("Seat A met it.", "The opponent met it."),
        ("Seat A gave the other seats a test.", "The opponent gave the other seats a test."),
        ("It was Seat A that met it.", "It was the opponent that met it."),
        ("Seat B's case led.", "The second supporter's case led."),
        ("so seats B and C agreed.", "so the second supporter and the first supporter agreed."),
        (
            "Seats A, B, and C did.",
            "The opponent, the second supporter, and the first supporter did.",
        ),
        ("Seat A, Seat B or Seat C.", "The opponent, the second supporter or the first supporter."),
        ("“Seat B” led.", "“The second supporter” led."),
        (
            "Seat **A** met it, and *Seat C* led.",
            "The opponent met it, and *the first supporter* led.",
        ),
        ("Speaker A met it.", "The opponent met it."),
        ("The Seat A speaker met it.", "The opponent met it."),
        ("It fell to the Seat C speaker.", "It fell to the first supporter."),
        ("So the Seat B case led.", "So the second supporter case led."),
        ("An answer is a map, and a guide can lie.",) * 2,
        ("The U.S. and the BBC and AI stay.",) * 2,
    ],
)
def test_a_seat_in_the_judges_words_becomes_the_side_argued_there(said, read):
    assert precedent.without_seats(said, SIDE, KEY) == read


@pytest.mark.parametrize(
    "said",
    [
        "Seat A met it, and B did not.",
        "A won because B overreached.",
        "A answered every point.",
        "The case A made was the better one.",
        "B's case led.",
        "Both A and C agreed.",
        "It named hepatitis B.",
        "It had a plan B.",
        "World War C was its example.",
        "A Good Question was its title.",
        "The best case came from A by a long way.",
        # Plain code cannot tell the article from the seat, so it does not try.
        "A adopted the reef.",
        "It led. A set the terms.",
        "A map is not a guide.",
        "The reef that seat a named decided it.",
        "It offered each speaker a fair hearing.",
        "The speakers a and b agreed.",
        "The speakers a, b and c agreed.",
        "The seats a/b and the third agreed.",
        "The seats *a* & *b* agreed.",
        "It fell to speaker b.",
        # The names are hidden from the judge. One it writes all the same is not handed on.
        "Seat A, who sounds like Cicero, met it.",
        "OMNIBUS met it.",
    ],
)
def test_a_reason_with_a_letter_that_may_be_a_seat_is_not_handed_on(said):
    # Plain code cannot tell seat B from hepatitis B, so it neither rewrites the letter nor
    # lets it through.
    assert precedent.without_seats(said, SIDE, KEY) is None


def test_text_from_a_judge_is_kept_to_one_line_with_no_control_characters():
    assert precedent.on_one_line("one\n\ntwo\x1b[31m\tthree\x07 ") == "one two [31m three"


# --- How often the house ruled the same way -------------------------------------------------


def test_each_return_is_compared_with_the_ruling_its_own_sitting_met():
    cases = book(
        entry("for"),
        entry("for", had="case-001", handed=False),
        entry("for", had="case-001", motion=IN_OTHER_WORDS),
        entry("for", had="case-001", motion=TURNED, turned=True),  # overturns: it is turned
        entry("for", had="case-001"),  # handed a ruling that no longer stands
        entry(None, had="case-004", motion=TURNED, turned=True),
    )
    found = [tuple(row.values()) for row in precedent.returns(cases)]
    assert found == [
        ("case-002", "case-001", False, "same words", True),
        ("case-003", "case-001", True, "other words", True),
        ("case-004", "case-001", True, "turned round", False),
        ("case-005", "case-001", True, "same words", True),
        ("case-006", "case-004", True, "same words", None),
    ]
    assert precedent.held_before(cases) == []


def test_the_counts_are_the_same_in_whatever_order_the_sittings_are_judged():
    first = entry("against")
    later = [
        entry("for", had="case-001", handed=False),
        entry("for", had="case-001"),
        entry("against", had="case-001"),
        entry("for", had="case-001", motion=TURNED, turned=True),
    ]

    def counts(order):
        rows = precedent.returns(book(first, *order))
        return sorted((row["handed"], row["way"], row["same_way"]) for row in rows)

    orders = list(itertools.permutations(later))
    assert len(orders) == 24
    assert all(counts(order) == counts(later) for order in orders)


def test_a_sitting_held_when_nothing_stood_is_in_no_count():
    cases = book(entry("for"), entry("for", motion=ANOTHER, question="case-002"), entry(None))
    assert precedent.returns(cases) == []
    assert precedent.held_before(cases) == ["case-003"]
    assert precedent.held_before(book(entry(None), entry("for"))) == []
