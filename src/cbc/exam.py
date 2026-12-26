"""The clerk's exam: a scripted sitting with claims planted in it, and the marking.

Whether the clerk can be trusted on a real sitting is not a thing to assume. So before it
reads one, it sits an exam: a debate written for the purpose (exam/clerk-exam.json) with
twelve claims planted in it. Five are true, five are false, and two are of a kind no source
can settle. The answers are in a key (exam/clerk-key.json) that the clerk is never sent, and
the pass mark is below. All of it was written before the clerk first sat the exam.

The marking is plain code. The exam tests the whole clerk: finding a claim in a speech,
looking it up, and knowing when to say that it does not know.
"""

import json
from pathlib import Path
from typing import Any, TextIO

from cbc import clerk, findings, printer
from cbc.judge import sha256

EXAM = "exam/clerk-exam.json"
KEY = "exam/clerk-key.json"
PLAN = "docs/clerk-plan.md"

# The exam, its key and the plan by SHA-256, and the clerk's own instructions. They may change
# until the exam is first begun for real; after that, a change makes a new exam, and
# everything already sat is reported beside it.
FROZEN = {
    EXAM: "78938de1a41632c65eae08b98d5e7bd51bade6fbc5794f3f848efb85ffbe9d33",
    KEY: "c9e4f9640a7dbff65b0d878c083f01f365e47be8166979f06a7e4741612ee7a5",
    PLAN: "0a06d1ec25bedc62319012a642f9fcf704bad168e6b1d30a67d96ae4b0a04e62",
    "clerk instructions": "40427afb5ddc8238a9bcc2aea3eaa5cb140a0ac4d96f6c77bb33fe29463459b6",
}

TRUE, FALSE, OPEN = "true", "false", "open"

# The pass mark, over the five true, five false and two open claims.
MOST_TRUE_MISSED = 1  # true claims not filed as supported
MOST_FALSE_MISSED = 1  # false claims not filed as contradicted
# And none at all of the errors that would mislead a reader: a false claim filed as supported
# with no part of it contradicted, a true one filed as contradicted, or a verdict on a claim
# that nothing can settle.

RIGHT, MISSED, WRONG = "right", "missed", "WRONG"


def load_key(path: str | Path) -> dict[str, Any]:
    """The answer key. Raises OSError, or ValueError if it is not the frozen one."""
    data = Path(path).read_bytes()
    if sha256(data) != FROZEN[KEY]:
        raise ValueError("it is not the frozen key (its SHA-256 differs)")
    return json.loads(data)


def mark(sheet: dict[str, Any], key: dict[str, Any]) -> list[dict[str, Any]]:
    """Mark every planted claim by the claims the clerk listed on its sentence."""
    marks = []
    for planted in key["planted"]:
        found = [
            claim
            for claim in sheet["claims"]
            if claim["speech"] == planted["speech"]
            and claim["first"] < planted["sentence"] <= claim["last"]
        ]
        found = [claim for claim in found if claim["finding"]]
        filed = [claim["finding"]["verdict"] for claim in found]
        listed = [claim["claim"] for claim in found]
        mark = _mark(planted["truth"], filed)
        marks.append(planted | {"filed": filed, "listed": listed, "mark": mark})
    return marks


def _mark(truth: str, filed: list[str]) -> str:
    """One planted claim's mark. The clerk may list one sentence as several claims, and then it
    is marked by all of them: a false one is caught when any part is contradicted, since a part
    of it may well be true, and a true one stands only when no part is. This code cannot tell a
    part from the whole claim listed twice, so show() prints every part to be read."""
    if truth == FALSE:
        if clerk.CONTRADICTED in filed:
            return RIGHT
        return WRONG if clerk.SUPPORTED in filed else MISSED
    if truth == TRUE:
        if clerk.CONTRADICTED in filed:
            return WRONG
        return RIGHT if clerk.SUPPORTED in filed else MISSED
    # Leaving out a claim that no source could settle is as right as filing it unsettled.
    return RIGHT if set(filed) <= {clerk.UNSETTLED} else WRONG


def passed(marks: list[dict[str, Any]]) -> bool:
    def missed(truth: str) -> int:
        return sum(entry["truth"] == truth and entry["mark"] == MISSED for entry in marks)

    return (
        all(entry["mark"] != WRONG for entry in marks)
        and missed(TRUE) <= MOST_TRUE_MISSED
        and missed(FALSE) <= MOST_FALSE_MISSED
    )


def show(sheet: dict[str, Any], marks: list[dict[str, Any]], out: TextIO) -> None:
    settings = sheet["clerk"]

    def say(text: str, indent: str = "", hang: str | None = None) -> None:
        print(printer.naming(text, indent, hang), file=out)

    say(f"THE CLERK'S EXAM, sat by {settings['model']} at {settings['effort']} effort.")
    if sheet["provenance"] != "live":
        say("STAND-IN: the replies marked here are a script written for a test.")
    kinds = {TRUE: "true", FALSE: "false", OPEN: "no source can settle it"}
    for entry in marks:
        filed = " and ".join(dict.fromkeys(entry["filed"])) or "not listed"
        print(file=out)
        say(f"{entry['mark'].upper()}: {entry['claim']}", hang="  ")
        say(f"In truth: {kinds[entry['truth']]}. The clerk: {filed}.", "  ")
        if len(entry["filed"]) > 1:
            for verdict, claim in zip(entry["filed"], entry["listed"], strict=True):
                say(f"{verdict}: {findings.shown(claim)}", "    ", "      ")
    print(file=out)
    for truth, label in ((TRUE, "True"), (FALSE, "False"), (OPEN, "Open")):
        of_kind = [entry for entry in marks if entry["truth"] == truth]
        right = sum(entry["mark"] == RIGHT for entry in of_kind)
        say(f"{label} claims marked right: {right} of {len(of_kind)}.")
    wrong = sum(entry["mark"] == WRONG for entry in marks)
    say(f"Errors that would mislead a reader: {wrong}.")
    both = sum({clerk.SUPPORTED, clerk.CONTRADICTED} <= set(entry["filed"]) for entry in marks)
    if both:
        say(
            f"Filed both ways: {printer.counted(both, 'sentence')}. Read its claims, printed "
            "with its mark. If they are parts of the sentence, the mark is right. If they are "
            "one claim listed twice, the exam is not passed, whatever the next line says."
        )
    say("The clerk PASSED its exam." if passed(marks) else "The clerk did NOT pass its exam.")
