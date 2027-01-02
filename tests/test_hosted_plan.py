"""The plan of the hosted chamber says what the records and the code say.

Its figures were counted over the sittings kept on the day it was written, so they are counted
again here over those begun before 2027. Its rules are compared with the code that keeps them.
"""

import json
import re
from collections import Counter
from pathlib import Path

from conftest import blank_record, committed_records

from cbc import agents, cli, hosted, judge, pointers, ruling
from cbc.record import count_checks, paper_sentences

ROOT = Path(__file__).resolve().parents[1]
PLAN = (ROOT / "docs/hosted-plan.md").read_text(encoding="utf-8")
SAID = " ".join(PLAN.split())
DOCKET = ruling.docket_motions((ROOT / "docket/motions.md").read_text(encoding="utf-8"))
TRIAL = "This house would keep a promise that has become unwise."

# The plan and the fixed words as they stand after two trials, before any sitting that counts.
FROZEN = {
    "plan": "d0a87a27af87e605a7c60f2f61d1c1fce1d6403dbbf21b762dc25ceef439fff4",
    "words": "11f0c976f45d68339697dc96084dc8b33ddbd4d0dc1f2a7cd7ae10a7a627a58b",
}


def test_the_plan_and_the_fixed_words_are_frozen():
    now = {"plan": judge.sha256(PLAN), "words": agents.words_sha256()}
    assert now == FROZEN, "a change to either now is a new plan, and the plan has to say so"


def committed():
    return [json.loads(path.read_text(encoding="utf-8")) for path in committed_records()]


def kept():
    return [record for record in committed() if record["started"] < "2027"]


def test_every_pin_of_the_local_sittings_is_exact():
    speeches = [speech for record in kept() for speech in record["speeches"]]
    pins = [pin for speech in speeches for part in speech["segments"] for pin in part["pins"]]
    assert {pin["check"] for pin in pins} == {"exact"}
    assert f"All {len(pins)} pins in the {len(kept())} sittings held that way are exact" in SAID


def sharing_their_first(words):
    """How many sentences there are, and how many begin with the same words as another sentence
    of the same speech."""
    every = alike = 0
    for record in kept():
        for speech in record["speeches"]:
            sentences = paper_sentences(record, speech["n"])
            begins = [tuple(pointers.words_of(one)[:words]) for one in sentences]
            first = Counter(begins)
            every += len(sentences)
            alike += sum(first[one] > 1 for one in begins)
    return every, alike


def test_five_words_are_as_telling_as_the_plan_says_and_two_are_not():
    every, alike = sharing_their_first(5)
    assert (
        f"of the {every:,} sentences spoken on the local road, {alike} share their first five"
        in SAID
    )
    _, alike = sharing_their_first(2)
    assert f"since {alike} of those sentences share their first two" in SAID
    assert pointers.FEWEST == 3


def test_a_quote_holds_only_when_its_pointer_is_exact():
    trial = json.loads((ROOT / "sittings/hosted-trial-2-haiku-5-5.json").read_text("utf-8"))
    words = '"Renegotiation needs the promisee\'s agreement"'
    right, moved = (pointers.pin_for(f"{at} {words}", trial, 5) for at in ("4.5", "4.6"))
    assert (right["check"], moved["check"]) == ("exact", "relocated")
    assert "A quote holds when its pointer is exact." in SAID
    bare = pointers.pin_for(f"4.5 {words}".replace("promisee's", "promisees"), trial, 5)
    assert bare["check"] == "unresolved"
    assert "an apostrophe inside a word is part of it" in SAID


def test_what_will_be_said_of_the_six_is_written_before_they_are_held():
    part = PLAN.split("## What I will say")[1].split("\n## ")[0]
    answers = re.findall(r'^- \*\*(.+?):\*\* "(.+)"$', part, re.M)
    assert [when for when, _ in answers] == [
        "Every one exact",
        "Up to 1 in 20 not exact",
        "More than 1 in 20 not exact",
    ]


def test_no_sentence_of_the_local_sittings_holds_a_number_like_a_pointers():
    speeches = [speech for record in kept() for speech in record["speeches"]]
    texts = ["".join(part["text"] for part in speech["segments"]) for speech in speeches]
    assert sum(map(pointers.numbers_left, texts)) == 0
    assert "None of the sentences spoken on the local road holds such a number" in SAID


def test_the_usher_is_told_to_send_what_the_plan_says():
    assert f'send the next speaker one message, "{agents.WORD_PASSED}", and nothing more' in SAID
    assert f"this message and nothing more: {agents.WORD_PASSED}" in agents.FIXED["usher"]


def test_the_mark_the_plan_shows_is_one_the_program_reads():
    [mark] = re.findall(r"\[\[(.+?)\]\]", PLAN)
    assert pointers.read(mark) == pointers.Pointer(3, 5, 5, "A map is only a")
    assert "A map is only a" in agents.FIXED["pointers"]
    assert DOCKET[5] == "This house believes a map should be trusted over a guide."


def test_the_trial_is_held_outside_the_docket():
    assert f"on a motion outside the docket: *{TRIAL}*" in SAID
    assert TRIAL not in DOCKET
    assert len(DOCKET) == 6


def test_the_trial_went_as_the_plan_says():
    trial = json.loads((ROOT / "sittings/hosted-trial-haiku-5-5.json").read_text(encoding="utf-8"))
    speeches, marks = trial["speeches"], trial["hosted"]["marks"]
    assert trial["motion"] == TRIAL
    assert [speech["state"] for speech in speeches] == ["delivered"] * 9
    assert trial["started"].startswith("2027-01-01")
    assert "The first trial was held on January 1, 2027. All nine speeches were made" in SAID
    at_others = [
        pointers.at_another_speaker(mark, trial, n)
        for n, made in enumerate(marks, start=1)
        for mark in made
    ]
    assert all(at_others)
    assert count_checks(trial) == {"exact": len(at_others), "relocated": 0, "unresolved": 0}
    assert f"all {len(at_others)} pointers at another speaker's words were exact" in SAID
    assert f"It cost {trial['hosted']['cost_cents']} cents" in SAID

    texts = ["".join(part["text"] for part in speech["segments"]) for speech in speeches]
    asked, missed = texts[4], texts[5]
    assert (speeches[4]["seat"], speeches[5]["seat"]) == ("Omnibus", "Broad")
    assert "Broad's exception at 1.16" in asked
    assert paper_sentences(trial, 1)[15].startswith("But I would break one")
    assert "I cannot find that sentence in my opening" in missed
    ended = [text.rstrip().endswith("I have spoken.") for text in texts]
    assert sum(ended) == 2 and "Two speeches ended with" in SAID
    left = [one for text in texts for one in re.findall(r"\b[0-9]\.[0-9]+\b", text)]
    assert len(left) == sum(map(pointers.numbers_left, texts))
    assert left == ["1.16"] * 3 and "Three more numbers, each of them 1.16, stood" in SAID
    parts = [part for speech in speeches for part in speech["segments"] if part["pins"]]
    broken = [part["text"] for part in parts if part["text"].endswith(" at")]
    assert len(broken) == 2 and "Two sentences broke when" in SAID
    assert broken[0].endswith("as Omnibus said at") and '"as Omnibus said at"' in SAID
    assert "read whole without the brackets" in agents.FIXED["pointers"]
    misread = next(part for part in speeches[8]["segments"] if part["pins"])
    written = "Broad's strongest point still standing against me is this:"
    named = "The strongest point still against me is Cicero's"
    assert misread["text"] == written and f'"{written}"' in SAID
    assert misread["pins"][0]["words"].startswith(named) and f'"{named}"' in SAID


def test_the_second_trial_went_as_the_plan_says():
    path = ROOT / "sittings/hosted-trial-2-haiku-5-5.json"
    trial = json.loads(path.read_text(encoding="utf-8"))
    speeches, marks = trial["speeches"], trial["hosted"]["marks"]
    assert trial["motion"] == TRIAL
    assert (
        trial["started"].startswith("2027-01-01")
        and "The second trial was held the same day" in SAID
    )
    assert [speech["state"] for speech in speeches] == ["delivered"] * 9
    at_others = sum(
        pointers.at_another_speaker(mark, trial, n)
        for n, made in enumerate(marks, start=1)
        for mark in made
    )
    checks = count_checks(trial)
    assert (checks["relocated"], checks["unresolved"]) == (0, 0)
    told = f"all {at_others} pointers at another speaker's words were exact, for"
    assert f"{told} {trial['hosted']['cost_cents']} cents." in SAID
    ours = Counter(
        "motion" if pin["paper"] == 0 else "own"
        for speech in speeches
        for part in speech["segments"]
        for pin in part["pins"]
        if pin["paper"] == 0 or speeches[pin["paper"] - 1]["seat"] == speech["seat"]
    )
    assert ours == {"motion": 1, "own": 2} and at_others + 3 == checks["exact"]
    assert "So were three more, one at the motion and two at the speaker's own words." in SAID
    assert trial["hosted"]["words"] == agents.words_sha256()
    assert "I changed nothing the speakers are sent after it." in SAID

    texts = ["".join(part["text"] for part in speech["segments"]) for speech in speeches]
    assert "I must correct myself. I said the motion is true in a narrow form" in texts[7]
    own = [pin for part in speeches[7]["segments"] for pin in part["pins"] if pin["paper"] == 6]
    assert [pin["check"] for pin in own] == ["exact"]
    assert (speeches[5]["seat"], speeches[7]["seat"]) == ("Broad", "Broad")
    assert not any("I have spoken" in text or "I am waiting" in text for text in texts)
    assert sum(map(pointers.numbers_left, texts)) == 0

    def after(speech, words):
        """What follows the pointer whose sentence begins so, and what stands before it."""
        parts = speeches[speech - 1]["segments"]
        [at] = [
            n
            for n, one in enumerate(parts)
            if one["pins"] and one["pins"][0]["words"].startswith(words)
        ]
        return parts[at]["text"], parts[at + 1]["text"]

    assert after(9, "Where harm is immediate")[0].endswith(
        "The strongest point still standing is Broad's:"
    )
    assert '"The strongest point still standing is Broad\'s:" and a pointer' in SAID
    assert after(9, "Where harm is immediate")[1].startswith(
        " I accept it in full. Where harm is immediate, waiting for a ruling is no honest price."
    )
    assert "I grant three points." in texts[8] and len(marks[8]) == 1
    assert "granted three points and pointed at none of them" in SAID
    assert after(7, "Take a doctor")[1].split()[:3] == ["The", "doctor", "analogy"]
    assert 'the pointer at Broad\'s doctor stands just before "The doctor analogy"' in SAID


def test_the_cap_and_the_model_are_the_ones_the_program_starts_with():
    assert f"On Claude Haiku 5.5 the cap is **{hosted.DEFAULT_CAP} cents a sitting**." in SAID
    assert hosted.DEFAULT_MODEL == "claude-haiku-5-5"


def test_the_six_local_sittings_are_held_as_the_plan_says():
    # The same model, effort and character files as now, with no past ruling in any of them.
    now = blank_record(cli.load_personas())["seats"]
    six = [
        record
        for record in kept()
        if record["settings"]["model"] == hosted.DEFAULT_MODEL
        and record["motion"] in DOCKET
        and not record.get("book")
    ]
    assert sorted(DOCKET.index(record["motion"]) for record in six) == [0, 1, 2, 3, 4, 5]
    for record in six:
        assert record["settings"]["effort"] == "medium"
        assert record["seats"] == now


def test_setting_up_makes_what_the_plan_says():
    assert "Setting up makes one environment and four agents in my account." in SAID
    assert len((*agents.SEATS, agents.USHER)) == 4
