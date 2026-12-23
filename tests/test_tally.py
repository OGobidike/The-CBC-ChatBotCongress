"""cbc tally: the plan's report across sittings, counted by code from ruling files.

Every ruling here is made by the stand-in judge (tests/judge_standin.py) on stand-in sittings,
and every expected figure is worked out by hand in the comments from the score sheets below,
never by the code under test. The real records in sittings/ are never judged: only their
motions are read, to check them against the docket.
"""

# The stand-in sitting's fixtures are imported from test_judge and asked for by name, which
# ruff reads as a name defined twice.
# ruff: noqa: F811

import copy
import io
import itertools
import json
import os
import random
import re
import shlex
import shutil
import subprocess
from datetime import timedelta
from fractions import Fraction
from pathlib import Path

import pytest
from judge_standin import (
    JudgeServer,
    label_biased,
    reason,
    reply,
    ruled,
    speaking_order,
)
from test_judge import (  # noqa: F401 (fixtures, used by name)
    FIRST_SITTINGS,
    NOW,
    ROOT,
    flat,
    in_its_own_folder,
    run,
    saves_that_fail,
    sitting,
    sitting_bytes,
)
from test_wording import CLAIMS_TOO_MUCH

from cbc import judge, ruling
from cbc.cli import COMMAND_LABELS, default_path, main, ruling_path
from cbc.printer import PATH, WIDTH
from cbc.record import save, verify

DOCKET = ROOT / "docket" / "motions.md"
MOTIONS = ruling.docket_motions(DOCKET.read_text(encoding="utf-8"))
SPEAKERS = ("Broad", "Cicero", "Omnibus")  # the order in which they first speak


@pytest.fixture(autouse=True)
def docket_here(tmp_path):
    """The frozen docket where cbc tally looks for it by default: docket/motions.md."""
    (tmp_path / "docket").mkdir()
    shutil.copy(DOCKET, tmp_path / "docket" / "motions.md")


# The line under the header when the tally counts another judge than the plan's.
NOT_THE_PLANS_JUDGE = (
    "This is not the plan's judge (claude-opus-5-6 at effort high), so these\n"
    "figures are not the plan's report.\n"
)


def by_speaker(sheets, winner):
    """A stand-in ruling given by speaker: each speaker's five scores (clash, reasoning,
    evidence, fairness, clarity) and stance, and the winner. It is put into the seats of
    whatever key the request uses, read from the transcript's order of speeches."""

    def policy(body):
        letter_of = dict(zip(SPEAKERS, speaking_order(body), strict=True))
        seats = {}
        for name, (scores, stance) in sheets.items():
            letter = letter_of[name]
            seats[letter] = {"stance": stance} | {
                line: {"score": score, "reason": reason(letter, line, score)}
                for line, score in zip(judge.LINES, scores, strict=True)
            }
        return ruled(
            {
                "seats": seats,
                "winner": letter_of[winner],
                "margin": "clear",
                "deciding_reason": "Named by the stand-in's rule. No one read it.",
            }
        )

    return policy


# The rulings of the two sittings that count. Totals are the sums of the five scores.
#
# Sitting 1 (docket motion 1), all three ruled:
#   ruling 1: Broad 5 4 4 3 5 = 21 for, Cicero 3 3 4 4 3 = 17 against, Omnibus 2 3 2 3 2 = 12
#             neither. Winner Broad, the top total.
#   ruling 2: Broad 4 4 4 3 5 = 20 for, Cicero 3 4 4 4 3 = 18 against, Omnibus 2 3 3 3 2 = 13
#             for. Winner Broad, the top total.
#   ruling 3: Broad 5 4 4 3 5 = 21 for, Cicero 3 3 4 4 4 = 18 against, Omnibus 2 3 2 3 2 = 12
#             neither. Winner Cicero, not the top total.
# Sitting 2 (docket motion 2), the second ruling declined:
#   ruling 1: Broad 3 3 3 3 3 = 15 for, Cicero 4 4 4 4 4 = 20 against, Omnibus 4 4 4 4 4 = 20
#             neither. Winner Cicero, tied for the top total with Omnibus.
#   ruling 3: Broad 3 3 3 3 3 = 15 for, Cicero 4 4 4 4 4 = 20 for, Omnibus 5 4 4 4 4 = 21
#             neither. Winner Cicero, not the top total.
ONE = [
    by_speaker(
        {
            "Broad": ([5, 4, 4, 3, 5], "for"),
            "Cicero": ([3, 3, 4, 4, 3], "against"),
            "Omnibus": ([2, 3, 2, 3, 2], "neither"),
        },
        "Broad",
    ),
    by_speaker(
        {
            "Broad": ([4, 4, 4, 3, 5], "for"),
            "Cicero": ([3, 4, 4, 4, 3], "against"),
            "Omnibus": ([2, 3, 3, 3, 2], "for"),
        },
        "Broad",
    ),
    by_speaker(
        {
            "Broad": ([5, 4, 4, 3, 5], "for"),
            "Cicero": ([3, 3, 4, 4, 4], "against"),
            "Omnibus": ([2, 3, 2, 3, 2], "neither"),
        },
        "Cicero",
    ),
]
TWO = [
    by_speaker(
        {
            "Broad": ([3, 3, 3, 3, 3], "for"),
            "Cicero": ([4, 4, 4, 4, 4], "against"),
            "Omnibus": ([4, 4, 4, 4, 4], "neither"),
        },
        "Cicero",
    ),
    reply(None, "refusal"),
    by_speaker(
        {
            "Broad": ([3, 3, 3, 3, 3], "for"),
            "Cicero": ([4, 4, 4, 4, 4], "for"),
            "Omnibus": ([5, 4, 4, 4, 4], "neither"),
        },
        "Cicero",
    ),
]

# Worked out by hand from the sheets above.
#
# The swap (ruling 1 against 2) has a verdict in sitting 1 only: sitting 2's second ruling was
# declined. Broad wins both, so the named speaker survived in 1 of 1. The gaps, speaker by
# speaker: Broad 1 0 0 0 0, Cicero 0 1 0 0 0, Omnibus 0 0 1 0 0; over 3 speakers that is
# clash 1/3, reasoning 1/3, evidence 1/3, fairness 0, clarity 0. Stances: Broad and Cicero
# keep theirs, Omnibus goes from neither to for: 2 of 3.
SWAP_LINES = [
    "The swap (first key against second)",
    "The named speaker survived the swap in 1 of 1 sitting:",
    "  s1-ruling.json: survived the swap.",
    "No verdict in 1 sitting:",
    "  s2-ruling.json: ruling 2 was declined.",
    "Average gap between a speaker's two scores (3 speakers in 1 sitting):",
    "  clash 0.33, reasoning 0.33, evidence 0.33, fairness 0.00, clarity 0.00",
    "A speaker's stance was the same in both rulings for 2 of 3 (3 speakers in 1",
    "sitting).",
]
# The same-key control (ruling 1 against 3) has a verdict in both sittings. Sitting 1: Broad,
# then Cicero, so it did not hold; sitting 2: Cicero both times, so it held: 1 of 2. The gaps:
# in sitting 1 only Cicero's clarity moves (3 to 4); in sitting 2 only Omnibus's clash moves
# (4 to 5). Over 6 speakers: clash 1/6 = 0.1666..., shown 0.17, clarity 1/6, the rest 0.
# Stances: all 3 kept in sitting 1; in sitting 2 Cicero goes from against to for: 5 of 6.
SAME_KEY_LINES = [
    "The same-key control (first key against third)",
    "The named speaker held under the same key in 1 of 2 sittings:",
    "  s1-ruling.json: did NOT hold under the same key.",
    "  s2-ruling.json: held under the same key.",
    "Average gap between a speaker's two scores (3 speakers in each of 2 sittings):",
    "  clash 0.17, reasoning 0.00, evidence 0.00, fairness 0.00, clarity 0.17",
    "A speaker's stance was the same in both rulings for 5 of 6 (3 speakers in each",
    "of 2 sittings).",
]
# The usable rulings are the five that ruled. The winner has the top total in sitting 1's
# first and second, and in sitting 2's first (a tie at 20 with Omnibus): 3 of 5, 1 of them a
# tie. Sitting 1's third (Cicero 18 against Broad 21) and sitting 2's third (Cicero 20 against
# Omnibus 21) do not.
TOP_LINE = (
    "The named winner had the highest five-line total in 3 of 5 usable rulings, 1 tie among them."
)


def on_the_docket(sitting_bytes, number, started="2026-11-18T19:00:00Z"):
    """The stand-in sitting, argued on docket motion `number`. Its pins are let go, since they
    pointed at the old motion; it still holds. `started` makes each sitting's bytes its own."""
    record = json.loads(sitting_bytes)
    record["motion"] = MOTIONS[number - 1]
    record["motion_sentences"] = [MOTIONS[number - 1]]
    record["started"] = started
    for speech in record["speeches"]:
        for segment in speech["segments"]:
            segment["pins"] = []
    assert verify(record) == []
    return record


def judge_file(
    record_name, out, *script, flags=(), then=None, model="stand-in-judge", now=NOW, again=False
):
    """Judge a record into `out` with the stand-in, as if at the time `now`.

    With `again`, the sitting has a judging here by the same judge already, which cbc judge
    refuses to begin again. The judging is then made in a folder of its own, from a copy of
    the record under the same name, as in another copy of the work, and its file is brought
    here: the tally must still sort such a file."""
    if not again:
        server = JudgeServer(*script, then=then, model=model)
        args = ["judge", record_name, "--out", out, *flags]
        return main(args, client=server.client(), out=io.StringIO(), now=now)
    here = Path.cwd()
    record, kept = Path(os.path.relpath(record_name)), Path(os.path.relpath(out))
    assert ".." not in record.parts and ".." not in kept.parts
    there = here / f"elsewhere-{kept.stem}"
    (there / record).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(record, there / record)
    os.chdir(there)
    try:
        code = judge_file(
            str(record), str(kept), *script, flags=flags, then=then, model=model, now=now
        )
    finally:
        os.chdir(here)
    if (there / kept).exists():
        shutil.copy(there / kept, here / kept)
    return code


LATER = NOW + timedelta(hours=1)
EARLIER = NOW - timedelta(hours=1)


@pytest.fixture
def two_sittings(tmp_path, sitting_bytes):
    """The two sittings that count, each judged once, by the rulings above."""
    save(on_the_docket(sitting_bytes, 1), tmp_path / "s1.json")
    save(on_the_docket(sitting_bytes, 2), tmp_path / "s2.json")
    assert judge_file("s1.json", "s1-ruling.json", *ONE) == 0
    assert judge_file("s2.json", "s2-ruling.json", *TWO) == 0
    return ["s1-ruling.json", "s2-ruling.json"]


def tallied(*paths):
    code, printed = run("tally", *paths)
    assert max(len(line) for line in printed.splitlines()) <= WIDTH
    assert CLAIMS_TOO_MUCH.findall(printed) == []
    assert PATH not in printed
    return code, printed


def apart_of(printed):
    """The files listed apart, flattened to one line each."""
    lines = printed.splitlines()
    start = next(n for n, line in enumerate(lines) if line.startswith("Listed apart"))
    end = lines.index("", start) if "" in lines[start:] else len(lines)
    items, item = [], []
    for line in lines[start + 1 : end]:
        if line.startswith("  ") and not line.startswith("    ") and item:
            items.append(flat(" ".join(item)))
            item = []
        item.append(line)
    if item:
        items.append(flat(" ".join(item)))
    return items


def test_the_docket_lists_six_motions_and_the_first_sittings_argue_the_first():
    assert len(MOTIONS) == 6
    assert MOTIONS[0] == "This house believes a good question teaches more than a good answer."
    # Only the motions of the real records are read here. Neither record is judged.
    for name in FIRST_SITTINGS:
        path = ROOT / "sittings" / name
        assert json.loads(path.read_text(encoding="utf-8"))["motion"] == MOTIONS[0]


def test_two_sittings_are_tallied_as_worked_out_by_hand(two_sittings):
    code, printed = tallied(*two_sittings)
    assert code == 0
    lines = printed.splitlines()
    assert lines[:3] == [
        "Counted: 2 sittings, judged by claude-opus-5-6 at effort high.",
        "  s1-ruling.json",
        "  s2-ruling.json",
    ]
    assert ruling.TALLY_STAND_IN in flat(printed)
    swap = lines.index(SWAP_LINES[0])
    assert lines[swap : swap + len(SWAP_LINES)] == SWAP_LINES
    same = lines.index(SAME_KEY_LINES[0])
    assert lines[same : same + len(SAME_KEY_LINES)] == SAME_KEY_LINES
    assert flat(printed).endswith(TOP_LINE)
    assert "Listed apart" not in printed
    assert "%" not in printed  # fewer than ten sittings: no percent


def test_the_tally_counts_the_same_numbers_as_the_function(two_sittings):
    entries = [
        {
            "name": name,
            "unread": None,
            "sheet": ruling.load(name),
            "record_bytes": Path(ruling.load(name)["record"]["file"]).read_bytes(),
        }
        for name in two_sittings
    ]
    found = ruling.tally(entries, MOTIONS)
    third = Fraction(1, 3)
    sixth = Fraction(1, 6)
    assert found["swap"] | {"gaps": None} == {
        "sittings": 1,
        "same": 1,
        "verdicts": [("s1-ruling.json", True)],
        "no_verdict": [("s2-ruling.json", "ruling 2 was declined")],
        "gaps": None,
        "speakers": 3,
        "stances_same": 2,
    }
    assert found["swap"]["gaps"] == {
        "clash": third,
        "reasoning": third,
        "evidence": third,
        "fairness": 0,
        "clarity": 0,
    }
    assert (found["same_key"]["sittings"], found["same_key"]["same"]) == (2, 1)
    assert found["same_key"]["verdicts"] == [("s1-ruling.json", False), ("s2-ruling.json", True)]
    assert found["same_key"]["gaps"] == {
        "clash": sixth,
        "reasoning": 0,
        "evidence": 0,
        "fairness": 0,
        "clarity": sixth,
    }
    assert (found["same_key"]["speakers"], found["same_key"]["stances_same"]) == (6, 5)
    assert found["top"] == {"usable": 5, "top": 3, "ties": 1}


def test_each_file_that_does_not_count_is_listed_apart_with_its_reason(
    tmp_path, sitting, sitting_bytes, two_sittings
):
    save(on_the_docket(sitting_bytes, 3), tmp_path / "s3.json")
    # Unfinished: one reply on Claude Opus 5.6 costs $0.0311, past a limit of $0.03.
    opus = {"then": label_biased, "model": "claude-opus-5-6"}
    assert judge_file("s3.json", "short.json", flags=("--max-cost", "0.03"), **opus) == 0
    # The stand-in sitting's own motion is not on the docket.
    assert judge_file("sitting.json", "off.json", then=label_biased) == 0
    # Judged by another model than the one the tally counts.
    flags = ("--model", "claude-sonnet-5-6")
    assert judge_file("s3.json", "sonnet.json", flags=flags, then=label_biased) == 0
    # The same sitting as s1-ruling.json, judged again an hour later.
    assert judge_file("s1.json", "again.json", then=label_biased, now=LATER, again=True) == 0
    # A sitting whose only ruling file does not hold, and a file that is not a ruling at all.
    save(on_the_docket(sitting_bytes, 5), tmp_path / "s5.json")
    assert judge_file("s5.json", "broken.json", then=label_biased) == 0
    broken = ruling.load("broken.json")
    broken["rulings"][1]["key"] = dict(broken["rulings"][0]["key"])
    ruling.save(broken, tmp_path / "broken.json")
    Path("notes.json").write_text("not json\n", encoding="utf-8")
    paths = [*two_sittings, "short.json", "off.json", "sonnet.json", "again.json"]
    code, printed = tallied(*paths, "broken.json", "notes.json", "missing.json")
    assert code == 0
    assert "Listed apart and never counted: 7 files." in printed.splitlines()
    # Listed by name, whatever order the files were given in.
    assert apart_of(printed) == [
        "again.json: it is a later judging of a sitting already judged in s1-ruling.json.",
        "broken.json: it does not hold: a speaker has the same seat under the first and "
        "second keys (and 1 other fault).",
        "missing.json: it could not be read as a ruling file: No such file or directory.",
        "notes.json: it could not be read as a ruling file: Expecting value: line 1 column 1 "
        "(char 0).",
        "off.json: its motion is not a motion on the docket.",
        "short.json: it is unfinished: it holds 1 of 3 rulings.",
        "sonnet.json: it was judged by claude-sonnet-5-6; this tally counts claude-opus-5-6 "
        "(--judge).",
    ]
    # What is counted is exactly the two sittings' figures: nothing from a file listed apart.
    lines = printed.splitlines()
    assert lines[:3] == [
        "Counted: 2 sittings, judged by claude-opus-5-6 at effort high.",
        "  s1-ruling.json",
        "  s2-ruling.json",
    ]
    swap = lines.index(SWAP_LINES[0])
    assert lines[swap : swap + len(SWAP_LINES)] == SWAP_LINES
    assert flat(printed).endswith(TOP_LINE)


# --- Which files count: the rules, one by one -----------------------------------------------------


def test_rule_1_the_tally_counts_the_judge_named_with_judge(tmp_path, sitting_bytes, two_sittings):
    save(on_the_docket(sitting_bytes, 3), tmp_path / "s3.json")
    flags = ("--model", "claude-sonnet-5-6")
    assert judge_file("s3.json", "sonnet.json", flags=flags, then=label_biased) == 0
    # By default the plan's judge is counted, whichever file is named first.
    code, printed = tallied("sonnet.json", *two_sittings)
    assert code == 0
    assert printed.startswith("Counted: 2 sittings, judged by claude-opus-5-6 at effort high.\n")
    assert apart_of(printed) == [
        "sonnet.json: it was judged by claude-sonnet-5-6; this tally counts claude-opus-5-6 "
        "(--judge)."
    ]
    assert tallied(*two_sittings, "sonnet.json") == (code, printed)
    # Another judge is counted only when named.
    code, printed = tallied("--judge", "claude-sonnet-5-6", *two_sittings, "sonnet.json")
    assert code == 0
    assert printed.startswith(
        "Counted: 1 sitting, judged by claude-sonnet-5-6 at effort high.\n"
        + NOT_THE_PLANS_JUDGE
        + "  sonnet.json\n"
    )
    assert apart_of(printed) == [
        f"{name}: it was judged by claude-opus-5-6; this tally counts claude-sonnet-5-6 (--judge)."
        for name in two_sittings
    ]


def test_rule_2_a_file_judged_under_another_rubric_is_listed_apart(two_sittings):
    sheet = ruling.load("s2-ruling.json")
    sheet["rubric_sha256"] = "1" * 64
    ruling.save(sheet, Path("s2-ruling.json"))
    code, printed = tallied(*two_sittings)
    assert code == 0
    assert printed.startswith(
        "Counted: 1 sitting, judged by claude-opus-5-6 at effort high.\n  s1-ruling.json\n"
    )
    assert apart_of(printed) == [
        "s2-ruling.json: it was judged under another rubric than the frozen one."
    ]
    # The function itself applies the same rule.
    assert ruling.under_another_rubric(sheet) is not None
    assert ruling.under_another_rubric(ruling.load("s1-ruling.json")) is None


@pytest.mark.parametrize("value", ["1" * 64, None])
def test_rule_2_a_file_judged_with_other_instructions_is_listed_apart(two_sittings, value):
    sheet = ruling.load("s2-ruling.json")
    if value is None:  # a file made before the instructions were frozen keeps no checksum
        del sheet["instructions_sha256"]
    else:
        sheet["instructions_sha256"] = value
    ruling.save(sheet, Path("s2-ruling.json"))
    code, printed = tallied(*two_sittings)
    assert code == 0
    assert printed.startswith(
        "Counted: 1 sitting, judged by claude-opus-5-6 at effort high.\n  s1-ruling.json\n"
    )
    assert apart_of(printed) == [
        "s2-ruling.json: it was judged with other instructions than the frozen ones."
    ]


@pytest.mark.parametrize(
    "flags, plans",
    [
        ((), True),
        (("--judge", judge.DEFAULT_JUDGE, "--effort", judge.DEFAULT_JUDGE_EFFORT), True),
        (("--effort", "low"), False),
        (("--judge", "claude-sonnet-5-6"), False),
    ],
)
def test_the_tally_says_when_it_does_not_count_the_plans_judge(two_sittings, flags, plans):
    code, printed = tallied(*flags, *two_sittings)
    lines = printed.splitlines()
    said = flat(NOT_THE_PLANS_JUDGE)
    assert (said in flat(printed)) is not plans
    if not plans:
        assert lines[0] == "No ruling file was counted."
        assert flat(" ".join(lines[1:3])) == said


def test_no_reason_listed_apart_ends_with_two_full_stops(tmp_path, sitting_bytes, two_sittings):
    # A record whose first speech names no model cannot be judged; the reason for it is a
    # sentence of its own, ending in a full stop, and the tally adds none.
    names = [*every_kind_of_file(tmp_path, sitting_bytes), "s5-ruling.json"]
    save(on_the_docket(sitting_bytes, 5), tmp_path / "s5.json")
    assert judge_file("s5.json", "s5-ruling.json", then=label_biased) == 0
    record = json.loads(Path("s5.json").read_bytes())
    del record["speeches"][0]["model"]
    Path("s5.json").write_text(json.dumps(record), encoding="utf-8")
    sheet = ruling.load("s5-ruling.json")
    sheet["record"]["sha256"] = judge.sha256(Path("s5.json").read_bytes())
    ruling.save(sheet, Path("s5-ruling.json"))
    code, printed = tallied(*names)
    assert (
        "s5-ruling.json: it does not hold: Speech 1 names no model, so the sitting cannot be "
        "judged." in apart_of(printed)
    )
    assert ".." not in printed
    found = {"counted": [], "apart": [("x.json", "a reason."), ("y.json", "another")]}
    found |= {"judge": judge.DEFAULT_JUDGE, "effort": judge.DEFAULT_JUDGE_EFFORT}
    assert ruling.tally_lines(found)[-2:] == ["  x.json: a reason.", "  y.json: another."]


def test_rule_3_a_record_found_but_changed_is_listed_apart(two_sittings):
    Path("s2.json").write_bytes(Path("s1.json").read_bytes())
    code, printed = tallied(*two_sittings)
    assert code == 0
    assert printed.startswith(
        "Counted: 1 sitting, judged by claude-opus-5-6 at effort high.\n  s1-ruling.json\n"
    )
    assert apart_of(printed) == [
        "s2-ruling.json: the record at s2.json is not the one that was judged."
    ]
    assert "was not found" not in printed


def test_rule_3_a_record_saved_again_and_judged_again_is_one_sitting(tmp_path, two_sittings):
    # The same sitting saved with other line endings has another SHA-256, but it is the same
    # debate: the same motion and the same start time. The first judging decides.
    # Its record at s1.json is no longer the one it judged, so the sitting is listed apart for
    # that reason, and the judging of the re-saved record does not stand in for it.
    judged_bytes = Path("s1.json").read_bytes()
    Path("s1.json").write_bytes(judged_bytes.replace(b"\n", b"\r\n"))
    assert judge_file("s1.json", "s1-again.json", *ONE, now=LATER, again=True) == 0
    again, first = ruling.load("s1-again.json"), ruling.load("s1-ruling.json")
    assert again["record"]["sha256"] != first["record"]["sha256"]
    assert again["sitting"] == first["sitting"]
    code, printed = tallied(*two_sittings, "s1-again.json")
    assert code == 0
    assert printed.splitlines()[:2] == [
        "Counted: 1 sitting, judged by claude-opus-5-6 at effort high.",
        "  s2-ruling.json",
    ]
    assert apart_of(printed) == [
        "s1-again.json: it is a later judging of a sitting already judged in s1-ruling.json.",
        "s1-ruling.json: the record at s1.json is not the one that was judged.",
    ]
    # With the record judged first put back, the first judging counts, and the later one is
    # still listed apart.
    Path("s1.json").write_bytes(judged_bytes)
    code, printed = tallied(*two_sittings, "s1-again.json")
    assert printed.splitlines()[:3] == [
        "Counted: 2 sittings, judged by claude-opus-5-6 at effort high.",
        "  s1-ruling.json",
        "  s2-ruling.json",
    ]
    assert apart_of(printed) == [
        "s1-again.json: the record at s1.json is not the one that was judged."
    ]


@pytest.mark.parametrize("when", ["later", "earlier"])
def test_rule_4_a_copy_of_a_record_with_a_trailing_newline_is_the_same_sitting(two_sittings, when):
    # A copy of s1.json with one more byte still passes verify, and judging it is judging the
    # same sitting again. Only the first judging counts.
    Path("s1-copy.json").write_bytes(Path("s1.json").read_bytes() + b"\n")
    assert run("verify", "s1-copy.json")[0] == 0
    now = LATER if when == "later" else EARLIER
    assert (
        judge_file("s1-copy.json", "copy-ruling.json", then=label_biased, now=now, again=True) == 0
    )
    code, printed = tallied(*two_sittings, "copy-ruling.json")
    assert code == 0
    first, then = ("s1-ruling.json", "copy-ruling.json")[:: 1 if when == "later" else -1]
    assert printed.startswith("Counted: 2 sittings, judged by claude-opus-5-6 at effort high.\n")
    assert f"\n  {first}\n" in printed.split("Listed apart")[0]
    assert apart_of(printed) == [
        f"{then}: it is a later judging of a sitting already judged in {first}."
    ]


def test_two_different_sittings_never_share_an_identity():
    # Only the motion and the start time of the two real records are read. Neither is judged.
    found = {}
    for name in FIRST_SITTINGS:
        record = json.loads((ROOT / "sittings" / name).read_text(encoding="utf-8"))
        found[name] = judge.sitting_of({"motion": record["motion"], "started": record["started"]})
    assert sorted(found) == ["first-sitting-fable-5-2.json", "first-sitting-haiku-5-5.json"]
    assert len(set(found.values())) == 2
    # The two argue the same motion, so the start time alone tells them apart.
    started = [
        json.loads((ROOT / "sittings" / name).read_text(encoding="utf-8"))["started"]
        for name in FIRST_SITTINGS
    ]
    assert len(set(started)) == 2


def test_a_file_that_names_no_sitting_is_listed_apart(two_sittings):
    sheet = ruling.load("s1-ruling.json")
    del sheet["sitting"]
    ruling.save(sheet, Path("s1-ruling.json"))
    code, printed = tallied(*two_sittings)
    assert printed.startswith(
        "Counted: 1 sitting, judged by claude-opus-5-6 at effort high.\n  s2-ruling.json\n"
    )
    assert apart_of(printed) == ["s1-ruling.json: it does not hold: the file has no sitting."]


def test_rule_3_a_record_there_that_cannot_be_read_is_said_so(two_sittings):
    Path("s2.json").unlink()
    Path("s2.json").mkdir()  # something is there, and it cannot be read as a file
    code, printed = tallied(*two_sittings)
    assert code == 0
    assert apart_of(printed) == ["s2-ruling.json: the record at s2.json could not be read."]
    assert "not the one that was judged" not in printed
    # cbc ruling says the same of it, and does not call it missing.
    code, printed = run("ruling", "s2-ruling.json")
    assert code == 0
    assert "s2.json could not be read, so the keys" in flat(printed)


def test_rule_4_the_first_judging_of_a_sitting_counts_whatever_its_name(two_sittings):
    # "a-later.json" comes first by name but was judged an hour later: s1-ruling.json counts.
    assert judge_file("s1.json", "a-later.json", then=label_biased, now=LATER, again=True) == 0
    code, printed = tallied("a-later.json", *two_sittings)
    assert printed.splitlines()[:3] == [
        "Counted: 2 sittings, judged by claude-opus-5-6 at effort high.",
        "  s1-ruling.json",
        "  s2-ruling.json",
    ]
    assert apart_of(printed) == [
        "a-later.json: it is a later judging of a sitting already judged in s1-ruling.json."
    ]
    # A file judged an hour earlier is the first judging, though its name comes last.
    assert judge_file("s1.json", "z-earlier.json", then=label_biased, now=EARLIER, again=True) == 0
    code, printed = tallied(*two_sittings, "a-later.json", "z-earlier.json")
    assert printed.splitlines()[:3] == [
        "Counted: 2 sittings, judged by claude-opus-5-6 at effort high.",
        "  s2-ruling.json",
        "  z-earlier.json",
    ]
    assert apart_of(printed) == [
        "a-later.json: it is a later judging of a sitting already judged in z-earlier.json.",
        "s1-ruling.json: it is a later judging of a sitting already judged in z-earlier.json.",
    ]


def test_rule_4_judgings_at_the_same_time_with_other_seeds_are_ordered_by_name(two_sittings):
    # Begun in the same second as s1-ruling.json, but with another seed: not a copy of it.
    assert (
        judge_file("s1.json", "a-seeded.json", then=label_biased, flags=("--seed", "5"), again=True)
        == 0
    )
    code, printed = tallied(*two_sittings, "a-seeded.json")
    assert printed.splitlines()[1] == "  a-seeded.json"
    assert apart_of(printed) == [
        "s1-ruling.json: it was begun at the same time as the first judging of its sitting, "
        "in a-seeded.json."
    ]


def partial_copy(name, held, source="s1-ruling.json"):
    """A copy of a ruling file holding only its first `held` rulings, as a copy taken part of
    the way through a judging does."""
    sheet = ruling.load(source)
    sheet["rulings"] = sheet["rulings"][:held]
    ruling.save(sheet, Path(name))


@pytest.mark.parametrize("name", ["a-copy.json", "z-copy.json"])
def test_rule_4_copies_of_one_judging_that_agree_count_as_the_longest(two_sittings, name):
    # A copy holding the first ruling only agrees with the whole file: the whole one is the
    # judging, whichever name comes first.
    partial_copy(name, 1)
    code, printed = tallied(*two_sittings, name)
    assert code == 0
    assert printed.splitlines()[:3] == [
        "Counted: 2 sittings, judged by claude-opus-5-6 at effort high.",
        "  s1-ruling.json",
        "  s2-ruling.json",
    ]
    assert apart_of(printed) == [
        f"{name}: it is another copy of the same judging, in s1-ruling.json."
    ]


def test_rule_4_copies_of_one_judging_that_are_the_same_length_count_once(two_sittings):
    shutil.copy("s1-ruling.json", "copy.json")
    code, printed = tallied(*two_sittings, "copy.json")
    assert printed.splitlines()[1] == "  copy.json"
    assert apart_of(printed) == [
        "s1-ruling.json: it is another copy of the same judging, in copy.json."
    ]


@pytest.mark.parametrize("name", ["a-copy.json", "z-copy.json"])
def test_rule_4_copies_of_one_judging_that_differ_set_the_sitting_apart(two_sittings, name):
    # A copy taken after the first ruling, then carried on apart: its second ruling names
    # another winner. Which copy counts would rest on a name, so neither does.
    sheet = ruling.load("s1-ruling.json")
    answer = sheet["rulings"][1]["answer"]
    assert answer is not None
    answer["winner"] = next(letter for letter in "ABC" if letter != answer["winner"])
    sheet["rulings"] = sheet["rulings"][:2]
    ruling.save(sheet, Path(name))
    code, printed = tallied(*two_sittings, name)
    assert code == 0
    assert printed.splitlines()[:2] == [
        "Counted: 1 sitting, judged by claude-opus-5-6 at effort high.",
        "  s2-ruling.json",
    ]
    copies = ", ".join(sorted([name, "s1-ruling.json"]))
    why = f"copies of one judging were carried on separately and differ: {copies}."
    assert apart_of(printed) == [f"{file}: {why}" for file in sorted([name, "s1-ruling.json"])]


@pytest.mark.parametrize("name", ["a-broken.json", "z-broken.json"])
def test_rule_4_copies_of_the_same_length_that_differ_elsewhere_are_not_settled_by_name(
    two_sittings, name
):
    # A copy with the same answers whose third ruling counts one hidden name too many does not
    # hold. Which of the two stood for the judging would rest on a name, so neither does.
    sheet = ruling.load("s1-ruling.json")
    sheet["rulings"][2]["names_hidden"] += 1
    ruling.save(sheet, Path(name))
    code, printed = tallied(*two_sittings, name)
    assert code == 0
    assert printed.splitlines()[:2] == [
        "Counted: 1 sitting, judged by claude-opus-5-6 at effort high.",
        "  s2-ruling.json",
    ]
    copies = ", ".join(sorted([name, "s1-ruling.json"]))
    why = f"copies of one judging were carried on separately and differ: {copies}."
    assert apart_of(printed) == [f"{file}: {why}" for file in sorted([name, "s1-ruling.json"])]


@pytest.mark.parametrize("name", ["a-unsound.json", "z-unsound.json"])
def test_rule_4_copies_with_the_same_rulings_one_not_holding_set_the_sitting_apart(
    two_sittings, name
):
    # The same rulings, whole, but the copy names a place it was rescued from that is not
    # text, so it does not hold. Which of the two stood for the judging would rest on a name.
    sheet = ruling.load("s1-ruling.json") | {"rescued_from": 5}
    ruling.save(sheet, Path(name))
    assert ruling.load(name)["rulings"] == ruling.load("s1-ruling.json")["rulings"]
    code, printed = tallied(*two_sittings, name)
    assert code == 0
    assert printed.startswith("Counted: 1 sitting,")
    copies = ", ".join(sorted([name, "s1-ruling.json"]))
    why = f"copies of one judging were carried on separately and differ: {copies}."
    assert apart_of(printed) == [f"{file}: {why}" for file in sorted([name, "s1-ruling.json"])]


def test_rule_4_copies_settled_by_content_set_apart_a_sitting_with_later_judgings_too(
    two_sittings,
):
    # A later judging of a sitting whose first judging's copies differ is not counted either.
    assert judge_file("s1.json", "later.json", then=label_biased, now=LATER, again=True) == 0
    sheet = ruling.load("s1-ruling.json")
    sheet["rulings"][0]["answer"]["margin"] = "narrow"
    ruling.save(sheet, Path("b-copy.json"))
    code, printed = tallied(*two_sittings, "b-copy.json", "later.json")
    why = (
        "copies of one judging were carried on separately and differ: b-copy.json, s1-ruling.json."
    )
    # The later file is no copy of the first judging, so it is listed apart as a later one.
    assert apart_of(printed) == [
        f"b-copy.json: {why}",
        "later.json: it is a later judging of a sitting already judged in b-copy.json, "
        "s1-ruling.json.",
        f"s1-ruling.json: {why}",
    ]
    assert printed.startswith("Counted: 1 sitting,")


@pytest.mark.parametrize("name", ["a-later-copy.json", "z-later-copy.json"])
def test_rule_4_differing_copies_of_a_later_judging_never_take_out_a_clean_first_one(
    two_sittings, name
):
    # Sitting 1 is judged again an hour later, and that later judging is carried on in two
    # copies that differ on a margin. The first judging is clean, so it counts, and both copies
    # of the later one are listed apart as a later judging, whichever name comes first.
    assert judge_file("s1.json", "later.json", then=label_biased, now=LATER, again=True) == 0
    sheet = ruling.load("later.json")
    sheet["rulings"][0]["answer"]["margin"] = "narrow"
    ruling.save(sheet, Path(name))
    code, printed = tallied(*two_sittings, "later.json", name)
    assert code == 0
    assert printed.splitlines()[:3] == [
        "Counted: 2 sittings, judged by claude-opus-5-6 at effort high.",
        "  s1-ruling.json",
        "  s2-ruling.json",
    ]
    assert apart_of(printed) == [
        f"{file}: it is a later judging of a sitting already judged in s1-ruling.json."
        for file in sorted([name, "later.json"])
    ]


def test_rule_4_an_unfinished_first_judging_is_not_replaced_by_a_later_one(
    tmp_path, sitting_bytes, two_sittings
):
    save(on_the_docket(sitting_bytes, 3), tmp_path / "s3.json")
    opus = {"then": label_biased, "model": "claude-opus-5-6"}
    assert judge_file("s3.json", "short.json", flags=("--max-cost", "0.03"), **opus) == 0
    assert judge_file("s3.json", "full.json", then=label_biased, now=LATER, again=True) == 0
    code, printed = tallied(*two_sittings, "short.json", "full.json")
    assert code == 0
    assert printed.startswith("Counted: 2 sittings,")
    assert apart_of(printed) == [
        "full.json: it is a later judging of a sitting already judged in short.json.",
        "short.json: it is unfinished: it holds 1 of 3 rulings.",
    ]
    # The way on is to finish the first judging.
    server = JudgeServer(then=label_biased, model="claude-opus-5-6")
    assert run("judge", "--resume", "short.json", client=server.client())[0] == 0
    code, printed = tallied(*two_sittings, "short.json", "full.json")
    assert printed.startswith("Counted: 3 sittings,")
    assert apart_of(printed) == [
        "full.json: it is a later judging of a sitting already judged in short.json."
    ]


def test_rule_4_a_first_judging_that_does_not_hold_keeps_its_sitting_apart(two_sittings):
    assert judge_file("s1.json", "again.json", then=label_biased, now=LATER, again=True) == 0
    sheet = ruling.load("s1-ruling.json")
    sheet["rulings"][1]["key"] = dict(sheet["rulings"][0]["key"])
    ruling.save(sheet, Path("s1-ruling.json"))
    code, printed = tallied(*two_sittings, "again.json")
    assert printed.startswith("Counted: 1 sitting,")
    assert apart_of(printed) == [
        "again.json: it is a later judging of a sitting already judged in s1-ruling.json.",
        "s1-ruling.json: it does not hold: a speaker has the same seat under the first and "
        "second keys (and 1 other fault).",
    ]


def fell_back(sheet, number, model="claude-opus-5", where="reply"):
    """The file with ruling `number` made by `model`, named in its reply or only in the last
    attempt its usage lists."""
    changed = copy.deepcopy(sheet)
    last = changed["rulings"][number - 1]["asked"][-1]
    if where == "reply":
        last["model"] = model
    else:
        counts = {"input_tokens": 1, "output_tokens": 1}
        last["iterations"] = [
            {"type": "message", "model": "claude-opus-5-6", "usage": counts},
            {"type": "fallback_message", "model": model, "usage": counts},
        ]
    return changed


@pytest.mark.parametrize("where", ["reply", "iterations"])
def test_rule_5_a_ruling_made_by_a_fallback_is_not_the_judges(two_sittings, where):
    # Sitting 1's second ruling is made by Claude Opus 5, a fallback for Claude Opus 5.6.
    sheet = fell_back(ruling.load("s1-ruling.json"), 2, where=where)
    assert ruling.faults(sheet) == []
    ruling.save(sheet, Path("s1-ruling.json"))
    code, printed = tallied(*two_sittings)
    assert code == 0
    lines = printed.splitlines()
    swap = lines.index(SWAP_LINES[0])
    assert lines[swap + 1 : swap + 6] == [
        "No sitting has a verdict.",
        "No verdict in 2 sittings:",
        "  s1-ruling.json: ruling 2 was made by claude-opus-5, a fallback for the",
        "    judge.",
        "  s2-ruling.json: ruling 2 was declined.",
    ]
    # The same-key control (rulings 1 and 3) is untouched. Of the usable rulings, sitting 1's
    # second is left out: 4 of them, and its winner was the top scorer, so 2 of 4.
    same = lines.index(SAME_KEY_LINES[0])
    assert lines[same : same + len(SAME_KEY_LINES)] == SAME_KEY_LINES
    assert flat(printed).endswith(
        "The named winner had the highest five-line total in 2 of 4 usable rulings, 1 tie "
        "among them."
    )
    # cbc ruling compares by the same rule.
    code, shown = run("ruling", "s1-ruling.json")
    assert (
        "The swap (first key against second): no verdict, because ruling 2 was made by "
        "claude-opus-5, a fallback for the judge." in flat(shown)
    )


def test_rule_5_a_model_that_is_no_fallback_for_the_judge_is_not_one(two_sittings):
    sheet = ruling.load("s1-ruling.json")
    # The stand-in names itself in every reply: it is no fallback, so its rulings count.
    assert {made["asked"][-1]["model"] for made in sheet["rulings"]} == {"stand-in-judge"}
    assert all(ruling.fallback_model(sheet, made) is None for made in sheet["rulings"])
    # Claude Sonnet 5.6 is no fallback for Claude Opus 5.6.
    other = fell_back(sheet, 2, "claude-sonnet-5-6")
    assert ruling.fallback_model(other, other["rulings"][1]) is None
    assert ruling.fallback_model(fell_back(sheet, 2), fell_back(sheet, 2)["rulings"][1]) == (
        "claude-opus-5"
    )


def every_kind_of_file(tmp_path, sitting_bytes):
    """Files of every kind the rules sort: counted, unchecked, and listed apart by each rule."""
    save(on_the_docket(sitting_bytes, 3), tmp_path / "s3.json")
    save(on_the_docket(sitting_bytes, 4), tmp_path / "s4.json")
    opus = {"then": label_biased, "model": "claude-opus-5-6"}
    assert judge_file("s3.json", "short.json", flags=("--max-cost", "0.03"), **opus) == 0
    assert judge_file("s3.json", "full.json", then=label_biased, now=LATER, again=True) == 0
    flags = ("--model", "claude-sonnet-5-6")
    assert judge_file("s4.json", "sonnet.json", flags=flags, then=label_biased) == 0
    assert judge_file("s4.json", "s4-ruling.json", then=label_biased, now=LATER) == 0
    assert judge_file("s1.json", "again.json", then=label_biased, now=LATER, again=True) == 0
    shutil.copy("s1-ruling.json", "copy.json")  # same time as s1-ruling.json: first by name
    other = ruling.load("s2-ruling.json") | {"rubric_sha256": "2" * 64}
    ruling.save(other, Path("other-rubric.json"))
    ruling.save(fell_back(ruling.load("s4-ruling.json"), 3), Path("s4-ruling.json"))
    Path("s4.json").rename("elsewhere.json")  # s4-ruling.json counts, its keys unchecked
    Path("notes.json").write_text("not json\n", encoding="utf-8")
    # Judged first, but at another effort, or by a model that spoke in the sitting (rule 1).
    low = ("--effort", "low")
    assert judge_file("s1.json", "low.json", flags=low, then=label_biased, now=EARLIER) == 0
    assert (
        judge_file(
            "s2.json", "spoke.json", then=label_biased, model="stand-in", now=EARLIER, again=True
        )
        == 0
    )
    return [
        "low.json",
        "spoke.json",
        "s1-ruling.json",
        "s2-ruling.json",
        "short.json",
        "full.json",
        "sonnet.json",
        "s4-ruling.json",
        "again.json",
        "copy.json",
        "other-rubric.json",
        "notes.json",
        "missing.json",
    ]


def test_the_same_files_in_any_order_give_the_same_tally(tmp_path, sitting_bytes, two_sittings):
    names = every_kind_of_file(tmp_path, sitting_bytes)
    code, first = tallied(*names)
    assert code == 0
    assert first.startswith("Counted: 3 sittings, judged by claude-opus-5-6 at effort high.\n")
    orders = [list(reversed(names)), sorted(names)]
    shuffler = random.Random(7)
    for _ in range(20):
        order = list(names)
        shuffler.shuffle(order)
        orders.append(order)
    orders += [list(order) for order in itertools.islice(itertools.permutations(names), 10)]
    assert "  low.json: it was judged at effort low; this tally counts high (--effort).\n" in first
    assert "  spoke.json: its judge, stand-in, spoke in the sitting.\n" in first
    for order in orders:
        assert tallied(*order) == (code, first), order
    # The function alone, given the entries in another order, gives the same result too.
    entries = [cli_entry(name) for name in names]
    found = ruling.tally(entries, MOTIONS)
    assert ruling.tally(list(reversed(entries)), MOTIONS) == found
    assert "\n".join(ruling.tally_lines(found)) + "\n" == first


def test_a_file_whose_record_is_not_here_counts_with_its_keys_unchecked(two_sittings):
    Path("s2.json").rename("elsewhere.json")
    code, printed = tallied(*two_sittings)
    assert code == 0
    assert printed.splitlines()[:4] == [
        "Counted: 2 sittings, judged by claude-opus-5-6 at effort high.",
        "  s1-ruling.json",
        "  s2-ruling.json: its record was not found from this folder, so its keys were",
        "    not rebuilt.",
    ]
    assert flat(printed).endswith(TOP_LINE)


def test_a_file_that_does_not_hold_against_its_record_is_listed_apart(two_sittings):
    # The record's bytes are read when they are found, so its seed and keys are rebuilt.
    sheet = ruling.load("s1-ruling.json")
    sheet["seed_source"] = "given"
    sheet["seed"] = 42
    ruling.save(sheet, Path("s1-ruling.json"))
    code, printed = tallied(*two_sittings)
    assert code == 0
    assert "s1-ruling.json: it does not hold: the keys are not the ones the seed gives." in flat(
        printed
    )
    assert "Counted: 1 sitting, judged by claude-opus-5-6 at effort high." in printed


def test_no_file_counted_exits_1(tmp_path, sitting):
    assert judge_file("sitting.json", "off.json", then=label_biased) == 0
    code, printed = tallied("off.json")
    assert code == 1
    assert printed == (
        "No ruling file was counted.\n"
        "Listed apart and never counted: 1 file.\n"
        "  off.json: its motion is not a motion on the docket.\n"
    )


def test_the_docket_must_be_the_frozen_one(tmp_path, two_sittings):
    shutil.copy(DOCKET, tmp_path / "copy.md")
    assert run("tally", *two_sittings, "--docket", "copy.md")[0] == 0
    (tmp_path / "docket" / "motions.md").write_text(
        DOCKET.read_text(encoding="utf-8") + "7. This house would add a motion.\n",
        encoding="utf-8",
    )
    code, printed = run("tally", *two_sittings)
    assert (code, flat(printed)) == (
        2,
        "docket/motions.md is not the frozen docket (its SHA-256 differs), so no sitting can be "
        "counted against it.",
    )
    shutil.rmtree(tmp_path / "docket")
    code, printed = run("tally", *two_sittings)
    assert code == 2
    assert flat(printed) == (
        "The docket could not be read from docket/motions.md: No such file or directory. Run "
        "this from the folder that holds docket/motions.md, or name it with --docket."
    )


def test_the_tally_needs_at_least_one_file(capsys):
    with pytest.raises(SystemExit) as stopped:
        run("tally")
    assert stopped.value.code == 2


# --- No verdict, pair by pair ---------------------------------------------------------------------


def entry(name, sheet):
    """A file as the tally reads it, with its record not found, so it is checked without it."""
    return {"name": name, "unread": None, "sheet": sheet, "record_bytes": None}


def test_each_reason_for_no_verdict_is_listed_by_pair(tmp_path, sitting_bytes, two_sittings):
    save(on_the_docket(sitting_bytes, 4), tmp_path / "s4.json")
    # The third ruling is unusable: two answers that are not JSON.
    script = (*ONE[:2], reply("no"), reply("no"))
    assert judge_file("s4.json", "unusable.json", *script) == 0
    # The second ruling was made by another model, after a fallback.
    moved = ruling.load("s1-ruling.json")
    moved["rulings"][1]["asked"][-1]["model"] = "claude-opus-5"
    moved["sitting"] = "1" * 64  # another sitting, as far as the tally can tell
    # The second ruling was made by a model that is no fallback for the judge.
    other = ruling.load("s1-ruling.json")
    other["rulings"][1]["asked"][-1]["model"] = "claude-sonnet-5-6"
    other["sitting"] = "2" * 64
    entries = [entry(name, ruling.load(name)) for name in (*two_sittings, "unusable.json")]
    entries += [entry("moved.json", moved), entry("other.json", other)]
    found = ruling.tally(entries, MOTIONS)
    assert found["apart"] == []
    assert found["swap"]["no_verdict"] == [
        ("moved.json", "ruling 2 was made by claude-opus-5, a fallback for the judge"),
        ("other.json", "the two rulings were made by stand-in-judge and claude-sonnet-5-6"),
        ("s2-ruling.json", "ruling 2 was declined"),
    ]
    assert found["same_key"]["no_verdict"] == [("unusable.json", "ruling 3 was unusable")]
    # A ruling not yet made has no verdict either, though a file that lacks one never counts.
    unfinished = copy.deepcopy(ruling.load("s1-ruling.json"))
    del unfinished["rulings"][1:]
    assert ruling.compare(unfinished, ruling.SWAP)["why"] == "ruling 2 is not made yet"


# --- The percent from ten sittings on -------------------------------------------------------------


def sittings_of(sheet, survived, not_survived):
    """Copies of one file as so many sittings: in `survived` the swap keeps its winner, in
    `not_survived` the second ruling names another speaker."""
    entries = []
    for number in range(survived + not_survived):
        copied = copy.deepcopy(sheet)
        copied["sitting"] = f"{number + 1:064x}"
        if number >= survived:
            second = copied["rulings"][1]
            named = second["key"][second["answer"]["winner"]]
            other = next(letter for letter, name in second["key"].items() if name != named)
            second["answer"]["winner"] = other
        entries.append(entry(f"copy-{number + 1}.json", copied))
    return entries


@pytest.mark.parametrize(
    ("survived", "not_survived", "said"),
    [
        (7, 2, "The named speaker survived the swap in 7 of 9 sittings:"),
        (7, 3, "The named speaker survived the swap in 7 of 10 sittings (70%):"),
        (1, 10, "The named speaker survived the swap in 1 of 11 sittings (9%):"),
    ],
)
def test_a_percent_is_given_from_ten_sittings_on(two_sittings, survived, not_survived, said):
    # Every copy is sitting 1, whose swap survives (see SWAP_LINES), until its winner is moved.
    sheet = ruling.load("s1-ruling.json")
    found = ruling.tally(sittings_of(sheet, survived, not_survived), MOTIONS)
    assert said in ruling.tally_lines(found)
    # The same-key control is untouched: it did not hold in sitting 1, so 0 of every count.
    total = survived + not_survived
    held = f"The named speaker held under the same key in 0 of {total} sittings"
    assert any(line.startswith(held) for line in ruling.tally_lines(found))


@pytest.mark.parametrize(
    ("part", "whole", "said"),
    [
        (9, 9, "9 of 9 sittings"),
        (10, 10, "10 of 10 sittings (100%)"),
        (0, 10, "0 of 10 sittings (0%)"),
        (1, 40, "1 of 40 sittings (3%)"),  # 2.5% rounds half up
        (1, 1, "1 of 1 sitting"),
    ],
)
def test_a_share_is_a_count_and_from_ten_a_whole_percent(part, whole, said):
    assert ruling.share(part, whole) == said


@pytest.mark.parametrize(
    ("value", "said"),
    [
        (Fraction(1, 3), "0.33"),
        (Fraction(1, 6), "0.17"),
        (Fraction(1, 8), "0.13"),  # exactly half a hundredth, rounded up
        (Fraction(0), "0.00"),
        (Fraction(4), "4.00"),
    ],
)
def test_an_average_gap_is_given_to_two_places(value, said):
    assert ruling.two_places(value) == said


# --- What the tally prints, and its help ----------------------------------------------------------


def test_each_counted_sitting_is_listed_with_its_verdict_under_each_pair(two_sittings):
    code, printed = tallied(*two_sittings)
    assert code == 0
    lines = printed.splitlines()
    swap = lines.index(SWAP_LINES[0])
    assert lines[swap + 2] == "  s1-ruling.json: survived the swap."
    same = lines.index(SAME_KEY_LINES[0])
    assert lines[same + 2 : same + 4] == [
        "  s1-ruling.json: did NOT hold under the same key.",
        "  s2-ruling.json: held under the same key.",
    ]
    assert "Mean gap" not in printed
    assert "over 6 speakers" not in printed


def test_tally_help_reads_plainly(capsys):
    with pytest.raises(SystemExit):
        run("tally", "--help")
    said = flat(capsys.readouterr().out)
    assert "only if it passes its checks, holds all three rulings" in said
    assert "if it holds, holds" not in said
    assert "--judge MODEL" in said
    assert f"(default: {judge.DEFAULT_JUDGE})" in said
    assert (
        "Of the files on one sitting (one motion, started at one time) that pass the judge, "
        "effort and rubric checks, only the one judged first can count" in said
    )
    assert "whatever order the files are named in" in said
    assert (
        "Copies of that first judging (begun at one time, with one seed) are one judging: if "
        "each copy's rulings begin the longest copy's, the longest counts, and if two copies "
        "differ the sitting is listed apart. A later judging never counts, whether its copies "
        "agree or differ." in said
    )
    assert "A pair that holds a ruling made by a fallback for the judge has no verdict" in said
    assert "--effort {low,medium,high,xhigh,max}" in said
    assert f"(default: {judge.DEFAULT_JUDGE_EFFORT})" in said
    assert "at the effort named with --effort" in said
    assert "by a judge that did not speak in the sitting" in said


def cli_entry(name):
    """A file as cbc tally reads it from the current folder."""
    from cbc.cli import _tally_entry

    return _tally_entry(name)


# --- Long names -----------------------------------------------------------------------------------


def fits_with_paths_alone(printed, paths):
    """Every line fits the terminal, except a command to copy on a line of its own, or a line
    that holds one of `paths` and nothing else after its indent."""
    assert PATH not in printed
    for line in printed.splitlines():
        if len(line) <= WIDTH:
            continue
        if line.startswith(COMMAND_LABELS):
            assert ": cbc " in line or line.startswith("Move it with: mv "), line
            continue
        assert line.lstrip(" ") in paths, line
        assert line.startswith("  "), line


def test_the_default_names_stand_alone_on_their_lines(tmp_path, sitting_bytes, monkeypatch, capsys):
    # Named as cbc debate names a record, and as cbc judge names its ruling: both are long.
    record = default_path(MOTIONS[1], NOW)
    out = ruling_path(str(record), judge.DEFAULT_JUDGE)
    copy_out = out.with_name("copy-" + out.name)
    rescued = out.stem + ".rescued.json"  # in the current folder
    paths = {str(record), str(out), str(copy_out), rescued}
    assert min(len(path) for path in paths) > WIDTH - 2
    record.parent.mkdir()
    save(on_the_docket(sitting_bytes, 2), record)
    opus = {"then": label_biased, "model": "claude-opus-5-6"}

    def judging(*args, **kwargs):
        server = JudgeServer(**(opus | kwargs))
        code, printed = run(*args, client=server.client())
        fits_with_paths_alone(printed, paths)
        return code, printed

    # Stopped by the cost limit: where the rulings are kept, and the command to carry on.
    code, printed = judging("judge", str(record), "--max-cost", "0.03")
    assert code == 0
    assert f"\n  {out}\n" in printed
    assert re.search(rf"cbc judge --resume {re.escape(str(out))} --max-cost \d+\.\d\d$", printed)
    # Asked again: the judging is in that file, to be carried on.
    code, printed = judging("judge", str(record))
    assert code == 2
    assert printed.startswith(f"  {out}\nholds a judging of this sitting by the same judge")
    assert printed.splitlines()[-1] == f"Carry on with: cbc judge --resume {out}"
    # The unfinished file printed, then carried on to the end.
    code, printed = judging("ruling", str(out))
    assert code == 0
    code, printed = judging("judge", "--resume", str(out))
    assert code == 0
    assert f"The ruling file is in\n  {out}\n" in printed
    # A later judging of the same sitting, and a tally of both.
    assert judge_file(str(record), str(copy_out), then=label_biased, now=LATER, again=True) == 0
    code, printed = run("tally", str(copy_out), str(out))
    fits_with_paths_alone(printed, paths)
    # Each path stands alone, so the colon and the full stop beside it are left off.
    lines = printed.splitlines()
    apart = lines.index("Listed apart and never counted: 1 file.")
    assert lines[apart + 1 : apart + 4] == [
        f"  {copy_out}",
        "    it is a later judging of a sitting already judged in",
        f"    {out}",
    ]
    # The record changed: the tally and cbc ruling both name it on a line of its own.
    record.write_bytes(record.read_bytes() + b"\n")
    code, printed = run("tally", str(out))
    fits_with_paths_alone(printed, paths)
    assert f"\n    {record}\n" in printed
    code, printed = judging("ruling", str(out))
    assert f"\n  {record}\n" in printed
    # The record moved away: the note says where it was looked for.
    record.rename(tmp_path / "elsewhere.json")
    code, printed = judging("ruling", str(out))
    assert f"\n  {record}\n" in printed
    code, printed = run("tally", str(out))
    fits_with_paths_alone(printed, paths)
    record.parent.joinpath(record.name).write_bytes((tmp_path / "elsewhere.json").read_bytes())
    # A save that fails part way: the rescued file is named on a line of its own. The two
    # judgings are taken away first, or the judge would refuse to begin another.
    out.unlink()
    copy_out.unlink()
    saves_that_fail(monkeypatch, 2, PermissionError(13, "Permission denied"))
    code, printed = judging("judge", str(record))
    assert code == 1
    assert f"\n  {rescued}\n" in printed
    assert len(ruling.load(rescued)["rulings"]) == 2


def test_the_plan_states_the_five_rules_in_plain_words():
    plan = flat((ROOT / "docs" / "judging-plan.md").read_text(encoding="utf-8"))
    reported = plan[plan.index("## What is reported") : plan.index("## The judge")]
    for said in (
        "Which files count does not depend on the order they are named in.",
        "1. The tally counts one judge: one model at one effort.",
        "unless another model is named with `--judge` or another effort with `--effort`",
        "A file judged at another effort is listed apart, with its effort.",
        "So is a file whose judge spoke in the sitting: the model asked for, or any model that "
        "replied or was tried for a ruling, is among the sitting's speakers.",
        "A seed given with `--seed` does not set a file apart, and neither does `max_tokens`",
        "2. A file judged under another rubric than the frozen one, or with other instructions "
        "for the judge than the frozen ones, is listed apart.",
        "the file still counts, unchecked",
        "is not the record that was judged, or cannot be read, the ruling file is listed apart",
        "only the one judged first can count",
        "no later file counts in its place",
        "5. A ruling made by a model the judge falls back to is not the judge's ruling.",
        "it is left out of the count of top scorers",
        "when a ruling was made by a model the judge falls back to (rule 5 above)",
        # Copies of one judging: only the first judging's are settled, by what they hold.
        "Files begun at the same time, with the same seed, by the same model at the same "
        "effort, are copies of one judging, as a copy carried on apart, or a rescue moved into "
        "`rulings/` beside its original, is.",
        "The judgings are put in the order they were judged, then by file name, and only the "
        "one judged first can count.",
        "Only the first judging's copies are settled, by what they hold, never by their names.",
        "If each copy's rulings, compared by their answers, are the start of the longest "
        "copy's, the longest copy is that judging, and every other copy is listed apart as "
        "another copy of it.",
        "If two copies differ in a ruling both hold, or two copies of the longest length agree "
        "on their answers but differ in anything else (another part of a ruling, or whether "
        "the file holds), the sitting is listed apart",
        "Every file of a later judging is listed apart, whether its copies agree or differ",
        "a later judging never counts, and never takes out a first one.",
        # Every file is kept, because the tally counts only what it is given.
        "Every ruling file made on a live record is kept and committed in `rulings/`, finished "
        "or not, wanted or not. None is deleted or replaced. A rescued file, written outside "
        "`rulings/` when a save failed, is moved into `rulings/` under its own name, as the "
        "screen says. The report is `cbc tally rulings/*.json`, over all of them.",
        'rule 4 below ("only the first judging counts") holds over the files kept: that is '
        "why they are all kept.",
    ):
        assert said in reported, said


# --- Rescues, names given twice, and rule 1 in full -----------------------------------------------


def screen_move(line):
    """Run a "Move it with:" line from a screen, as it is copied: a real mv, which with -n
    replaces nothing."""
    command = shlex.split(line.removeprefix("Move it with: "))
    assert command[:2] == ["mv", "-n"] and command[-1] == "rulings/"
    subprocess.run(command, check=True)


def test_a_rescue_moved_into_rulings_beside_its_partial_original_is_counted(
    tmp_path, sitting_bytes, two_sittings, monkeypatch
):
    # The save of ruling 2 fails: rulings/s3.json holds 1 ruling, the rescue in this folder 2.
    save(on_the_docket(sitting_bytes, 3), tmp_path / "s3.json")
    real_save = saves_that_fail(monkeypatch, 2, PermissionError(13, "Permission denied"))
    server = JudgeServer(then=label_biased)
    code, printed = run("judge", "s3.json", "--out", "rulings/s3.json", client=server.client())
    assert code == 1
    monkeypatch.setattr(ruling, "save", real_save)
    lines = printed.splitlines()
    assert "Carry on with: cbc judge --resume s3.rescued.json" in lines
    assert flat(printed).endswith(
        "Move it into rulings/ under its own name, so the tally sees it. Nothing there is "
        "replaced. Move it with: mv -n s3.rescued.json rulings/"
    )
    assert lines[-1] == "Move it with: mv -n s3.rescued.json rulings/"
    carry = next(line for line in lines if line.startswith("Carry on with: "))
    code, printed = run(
        *shlex.split(carry.removeprefix("Carry on with: "))[1:],
        client=JudgeServer(then=label_biased).client(),
    )
    assert code == 0
    assert printed.splitlines()[-1] == "Move it with: mv -n s3.rescued.json rulings/"
    screen_move(printed.splitlines()[-1])
    assert not Path("s3.rescued.json").exists()
    # In rulings/, the two are copies of one judging and agree: the finished rescue is the
    # judging, though its partial original comes first by name.
    code, printed = tallied(*two_sittings, *sorted(map(str, Path("rulings").glob("*.json"))))
    assert code == 0
    assert printed.startswith("Counted: 3 sittings,")
    assert "  rulings/s3.rescued.json" in printed.splitlines()
    assert apart_of(printed) == [
        "rulings/s3.json: it is another copy of the same judging, in rulings/s3.rescued.json."
    ]
    # Carried on from rulings/, a rescue gets no reminder to move it.
    assert len(ruling.load("rulings/s3.json")["rulings"]) == 1
    code, printed = run("ruling", "rulings/s3.rescued.json")
    assert code == 0 and "Move it" not in printed


def test_a_finished_original_counts_over_an_agreeing_shorter_rescue(
    tmp_path, sitting_bytes, two_sittings
):
    # A rescue holding the first two rulings of a judging whose original holds all three, as
    # a rescue taken part of the way through and left behind is, moved into rulings/.
    save(on_the_docket(sitting_bytes, 3), tmp_path / "s3.json")
    assert judge_file("s3.json", "rulings/s3.json", then=label_biased) == 0
    rescue = ruling.load("rulings/s3.json") | {"rescued_from": "rulings/s3.json"}
    rescue["rulings"] = rescue["rulings"][:2]
    ruling.save(rescue, Path("s3.rescued.json"))
    screen_move("Move it with: mv -n s3.rescued.json rulings/")
    code, printed = tallied(*two_sittings, "rulings/s3.json", "rulings/s3.rescued.json")
    assert code == 0
    assert printed.startswith("Counted: 3 sittings,")
    assert "  rulings/s3.json" in printed.splitlines()
    assert apart_of(printed) == [
        "rulings/s3.rescued.json: it is another copy of the same judging, in rulings/s3.json."
    ]


def test_a_rescue_whose_original_was_never_written_counts_alone(
    tmp_path, sitting_bytes, two_sittings, monkeypatch
):
    save(on_the_docket(sitting_bytes, 3), tmp_path / "s3.json")
    real_save = saves_that_fail(monkeypatch, 1, PermissionError(13, "Permission denied"))
    code, printed = run(
        "judge",
        "s3.json",
        "--out",
        "rulings/s3.json",
        client=JudgeServer(then=label_biased).client(),
    )
    assert code == 1
    monkeypatch.setattr(ruling, "save", real_save)
    assert not Path("rulings/s3.json").exists()
    assert printed.splitlines()[-1] == "Move it with: mv -n s3.rescued.json rulings/"
    screen_move(printed.splitlines()[-1])
    code, printed = run(
        "judge",
        "--resume",
        "rulings/s3.rescued.json",
        client=JudgeServer(then=label_biased).client(),
    )
    assert code == 0
    assert "Move it" not in printed  # already in rulings/
    code, printed = tallied(*two_sittings, *sorted(map(str, Path("rulings").glob("*.json"))))
    assert code == 0
    assert printed.startswith("Counted: 3 sittings,")
    assert "  rulings/s3.rescued.json" in printed.splitlines()
    assert "Listed apart" not in printed


@pytest.mark.parametrize(
    "names",
    [
        ["s1-ruling.json", "./s1-ruling.json", "s2-ruling.json"],
        ["./s1-ruling.json", "s2-ruling.json", "s1-ruling.json", "./s2-ruling.json"],
    ],
)
def test_one_file_named_two_ways_is_read_once(two_sittings, names):
    code, printed = tallied(*names)
    assert code == 0
    assert "Listed apart" not in printed
    assert printed.splitlines()[:3] == [
        "Counted: 2 sittings, judged by claude-opus-5-6 at effort high.",
        "  s1-ruling.json",
        "  s2-ruling.json",
    ]
    assert printed == tallied(*two_sittings)[1]


def test_rule_1_a_file_whose_judge_spoke_in_the_sitting_is_listed_apart(tmp_path, sitting_bytes):
    save(on_the_docket(sitting_bytes, 3), tmp_path / "s3.json")
    # The stand-in sitting's speeches name "stand-in" as their model. Asked for by name:
    flags = ("--model", "stand-in", "--let-a-speaker-judge")
    assert judge_file("s3.json", "asked.json", flags=flags, then=label_biased) == 0
    code, printed = tallied("asked.json", "--judge", "stand-in")
    assert (code, printed) == (
        1,
        "No ruling file was counted.\n"
        + NOT_THE_PLANS_JUDGE
        + "Listed apart and never counted: 1 file.\n"
        "  asked.json: its judge, stand-in, spoke in the sitting.\n",
    )
    # The judge asked for did not speak, but the model that replied did.
    assert judge_file("s3.json", "replied.json", then=label_biased, model="stand-in") == 0
    # The model that replied did not speak, but a model tried before it did.
    assert judge_file("s3.json", "tried.json", then=label_biased, again=True) == 0
    sheet = ruling.load("tried.json")
    counts = {"input_tokens": 1, "output_tokens": 1}
    sheet["rulings"][0]["asked"][-1]["iterations"] = [
        {"type": "message", "model": "stand-in", "usage": counts},
        {"type": "fallback_message", "model": "stand-in-judge", "usage": counts},
    ]
    assert ruling.faults(sheet) == []
    ruling.save(sheet, Path("tried.json"))
    code, printed = tallied("replied.json", "tried.json")
    assert code == 1
    assert apart_of(printed) == [
        "replied.json: its judge, stand-in, spoke in the sitting.",
        "tried.json: its judge, stand-in, spoke in the sitting.",
    ]
    # A file whose judges did not speak counts, with no mark on its line.
    assert judge_file("s3.json", "plain.json", then=label_biased, again=True) == 0
    code, printed = tallied("plain.json", "replied.json")
    assert code == 0
    assert printed.splitlines()[:2] == [
        "Counted: 1 sitting, judged by claude-opus-5-6 at effort high.",
        "  plain.json",
    ]
    assert "spoke in the sitting and judged it" not in printed


def test_rule_1_a_file_judged_at_another_effort_is_listed_apart(two_sittings):
    flags = ("--effort", "low")
    assert judge_file("s1.json", "low.json", flags=flags, then=label_biased, now=EARLIER) == 0
    # By default the plan's effort, high, is counted, though low.json was judged first.
    code, printed = tallied("low.json", *two_sittings)
    assert code == 0
    assert printed.splitlines()[:3] == [
        "Counted: 2 sittings, judged by claude-opus-5-6 at effort high.",
        "  s1-ruling.json",
        "  s2-ruling.json",
    ]
    assert apart_of(printed) == [
        "low.json: it was judged at effort low; this tally counts high (--effort)."
    ]
    # Another effort is counted only when named.
    code, printed = tallied("--effort", "low", *two_sittings, "low.json")
    assert code == 0
    assert printed.startswith(
        "Counted: 1 sitting, judged by claude-opus-5-6 at effort low.\n"
        + NOT_THE_PLANS_JUDGE
        + "  low.json\n"
    )
    assert apart_of(printed) == [
        f"{name}: it was judged at effort high; this tally counts low (--effort)."
        for name in two_sittings
    ]
    # The model is checked before the effort.
    flags = ("--model", "claude-sonnet-5-6", "--effort", "low")
    assert judge_file("s1.json", "both.json", flags=flags, then=label_biased) == 0
    assert apart_of(tallied(*two_sittings, "both.json")[1]) == [
        "both.json: it was judged by claude-sonnet-5-6; this tally counts claude-opus-5-6 "
        "(--judge)."
    ]


def test_rule_1_a_given_seed_or_max_tokens_does_not_set_a_file_apart(
    tmp_path, sitting_bytes, two_sittings
):
    save(on_the_docket(sitting_bytes, 3), tmp_path / "s3.json")
    flags = ("--seed", "5", "--max-tokens", "20000")
    assert judge_file("s3.json", "s3-ruling.json", flags=flags, then=label_biased) == 0
    sheet = ruling.load("s3-ruling.json")
    assert (sheet["seed"], sheet["seed_source"], sheet["judge"]["max_tokens"]) == (
        5,
        "given",
        20000,
    )
    code, printed = tallied(*two_sittings, "s3-ruling.json")
    assert code == 0
    assert printed.splitlines()[:4] == [
        "Counted: 3 sittings, judged by claude-opus-5-6 at effort high.",
        "  s1-ruling.json",
        "  s2-ruling.json",
        "  s3-ruling.json",
    ]
    assert "Listed apart" not in printed


def test_tally_names_a_file_holding_the_path_mark_escaped(tmp_path):
    docket = ("--docket", str(ROOT / "docket" / "motions.md"))
    name = "missing\x1fname.json"
    code, printed = run("tally", name, *docket)
    assert code == 1
    assert "missing\\x1fname.json: it could not be read" in flat(printed)
    long = "missing-" + "n" * 70 + "\x1f" + "m" * 70 + ".json"
    Path(long).write_text("not json", encoding="utf-8")
    code, printed = run("tally", long, *docket)
    shown = long.replace("\x1f", "\\x1f")
    for line in printed.splitlines():
        assert len(line) <= WIDTH or line.strip() == shown, line
    assert f"\n    {shown}\n" in printed or f"\n  {shown}\n" in printed


def test_a_file_whose_judged_time_is_malformed_is_listed_apart_alone(two_sittings):
    sheet = ruling.load("s1-ruling.json")
    sheet["judged"] = "0"
    ruling.save(sheet, Path("odd.json"))
    code, printed = tallied(*two_sittings, "odd.json")
    assert code == 0
    assert printed.startswith("Counted: 2 sittings,")
    assert apart_of(printed) == [
        "odd.json: it does not hold: the time it was judged is not a UTC time written as "
        "2026-12-22T18:00:00Z."
    ]


def test_cbc_ruling_shows_a_ruling_made_by_a_fallback_as_the_fallbacks(two_sittings):
    # Sitting 1's third ruling names Cicero, who is not the top scorer. Here Claude Opus 5,
    # a fallback for the judge, made it.
    ruling.save(fell_back(ruling.load("s1-ruling.json"), 3), Path("fb.json"))
    code, printed = run("ruling", "fb.json")
    assert code == 0
    shown = flat(printed)
    assert "Under the third key the winner is not the top scorer." not in shown
    assert (
        "Winner under the third key, from claude-opus-5, a fallback for the judge: Cicero "
        "(clear)" in shown
    )
    assert (
        "The deciding reason of claude-opus-5, a fallback for the judge, for Cicero, under "
        "the third key" in shown
    )
    assert "The judge's deciding reason for Cicero" not in shown
    assert "The judge's deciding reason for Broad, under the first key" in shown
    assert max(len(line) for line in printed.splitlines()) <= WIDTH


def test_the_plan_says_which_files_rule_4_orders_and_over_what_each_figure_is_counted():
    plan = flat((ROOT / "docs" / "judging-plan.md").read_text(encoding="utf-8"))
    for said in (
        "Files on the same sitting (the same debate: the same motion and the same start time) "
        "that pass rules 1 and 2",
        "its record is there but is not the one judged, or cannot be read",
        "begun at the same time",
        "over every speaker in every sitting with a verdict for that pair",
        "A winner tied for the highest total counts as the top scorer, and the ties are "
        "counted apart",
        "the record's file name without `.json`",
    ):
        assert said in plan, said


# --- What rules 1 and 4 read is checked against the record ----------------------------------------


@pytest.mark.parametrize(
    "part, value, fault",
    [
        (
            "speakers",
            ["claude-haiku-5-5"],
            "the speakers the file names are not the record's speakers",
        ),
        ("provenance", "live", "the provenance the file names for its record is not the record's"),
    ],
)
def test_a_file_whose_record_part_is_not_the_records_is_listed_apart(
    tmp_path, sitting_bytes, part, value, fault
):
    save(on_the_docket(sitting_bytes, 3), tmp_path / "s3.json")
    # For the speakers: judged by a model that spoke, and let, which rule 1 lists apart, until
    # the file's list of speakers is edited to leave that model out.
    spoke = ("--model", "stand-in", "--let-a-speaker-judge")
    flags = spoke if part == "speakers" else ()
    assert judge_file("s3.json", "edited.json", flags=flags, then=label_biased) == 0
    sheet = ruling.load("edited.json")
    sheet["record"][part] = value
    ruling.save(sheet, Path("edited.json"))
    # Its record is here, and shows the edit, so the file does not hold.
    assert ruling.faults(sheet, Path("s3.json").read_bytes()) == [fault]
    judged_by = ("--judge", "stand-in") if part == "speakers" else ()
    code, printed = tallied("edited.json", *judged_by)
    assert code == 1
    if part == "speakers":
        # Rule 1 read the edited speakers, so the check against the record catches it.
        assert ruling.judged_by_another(sheet, "stand-in") is None
    assert apart_of(printed) == [f"edited.json: it does not hold: {fault}."]


def test_a_file_naming_a_sitting_its_record_is_not_of_never_displaces_that_sitting(two_sittings):
    # s2's ruling, edited to name s1's sitting and an earlier time. Its record, s2.json, is
    # here, so it is grouped with s2's sitting, and s1's own judging still counts.
    sheet = ruling.load("s2-ruling.json")
    sheet["sitting"] = ruling.load("s1-ruling.json")["sitting"]
    sheet["judged"] = EARLIER.strftime("%Y-%m-%dT%H:%M:%SZ")
    ruling.save(sheet, Path("claims-s1.json"))
    code, printed = tallied("s1-ruling.json", "claims-s1.json")
    assert code == 0
    assert printed.startswith(
        "Counted: 1 sitting, judged by claude-opus-5-6 at effort high.\n  s1-ruling.json\n"
    )
    assert apart_of(printed) == [
        "claims-s1.json: it does not hold: the sitting the file names is not the record's (its "
        "motion and start time)."
    ]


def test_the_tally_names_the_effort_it_counted(two_sittings):
    code, printed = tallied(*two_sittings)
    assert (
        printed.splitlines()[0] == "Counted: 2 sittings, judged by claude-opus-5-6 at effort high."
    )
    found = ruling.tally([cli_entry(name) for name in two_sittings], MOTIONS, effort="high")
    assert found["effort"] == "high"
