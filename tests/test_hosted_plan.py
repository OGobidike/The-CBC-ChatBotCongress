"""The plan of the hosted chamber says what the records and the code say.

Its figures were counted over the sittings kept on the day it was written, so they are counted
again here over those begun before 2027. Its rules are compared with the code that keeps them.
"""

import json
import re
from collections import Counter
from pathlib import Path

from conftest import blank_record, committed_records

from cbc import agents, cli, hosted, pointers, ruling
from cbc.record import count_checks, paper_sentences

ROOT = Path(__file__).resolve().parents[1]
PLAN = (ROOT / "docs/hosted-plan.md").read_text(encoding="utf-8")
SAID = " ".join(PLAN.split())
DOCKET = ruling.docket_motions((ROOT / "docket/motions.md").read_text(encoding="utf-8"))
TRIAL = "This house would keep a promise that has become unwise."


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
