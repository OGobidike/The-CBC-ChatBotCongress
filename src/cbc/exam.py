"""The clerk's exams: scripted sittings with claims planted in them, and the marking.

Whether the clerk can be trusted on a real sitting is not a thing to assume. So before it
reads one, it sits an exam: a debate written for the purpose with twelve claims planted in it.
Five are true, five are false, and two are of a kind no source can settle. The answers are in
a key that the clerk is never sent, and the pass mark is below.

There are two exams. The first was sat once and not passed, and what failed it was the code
that looks for the clerk's passages. That code was mended and a second exam was written, with
new claims, before anyone sat it. The first exam and its key are kept as they were, so its
sheet can always be marked again. The plan (docs/clerk-plan.md) tells the whole of it.

The marking is plain code. The exam tests the whole clerk: finding a claim in a speech,
looking it up, and knowing when to say that it does not know.
"""

import json
from pathlib import Path
from typing import Any, TextIO

from cbc import clerk, findings, printer
from cbc.judge import sha256

# Each exam's sitting and its key.
EXAMS = {
    "first": ("exam/clerk-exam.json", "exam/clerk-key.json"),
    "second": ("exam/clerk-exam-2.json", "exam/clerk-key-2.json"),
}
PLAN = "docs/clerk-plan.md"

# The exams, their keys and the plan by SHA-256, and the clerk's own instructions. What has been
# sat never changes. The rest may change until the second exam is first begun for real.
FROZEN = {
    "exam/clerk-exam.json": "78938de1a41632c65eae08b98d5e7bd51bade6fbc5794f3f848efb85ffbe9d33",
    "exam/clerk-key.json": "c9e4f9640a7dbff65b0d878c083f01f365e47be8166979f06a7e4741612ee7a5",
    "exam/clerk-exam-2.json": "27e6509d4a3d417fce608a0bf4d19466c1149a0340555eb682ab68d95160ac7a",
    "exam/clerk-key-2.json": "7dc04f681fe76e5100d39dbcd9d701c581f5cbffc8c6eb00f13ae092a554261e",
    PLAN: "6dedd521e60f9cf556e69575aa3b0c69e7ad3f694e5ab88eb2c5109e7c9d1e06",
    "clerk instructions": "9f1e40510f668480db03f33448bf4bd720cc8169b7734332960133a02f242d72",
}

TRUE, FALSE, OPEN = "true", "false", "open"

# The pass mark, over the five true, five false and two open claims.
MOST_TRUE_MISSED = 1  # true claims not filed as supported
MOST_FALSE_MISSED = 1  # false claims not filed as contradicted
# And none at all of the errors that would mislead a reader: a false claim filed as supported
# with no part of it contradicted, a true one filed as contradicted, or a verdict on a claim
# that nothing can settle.

RIGHT, MISSED, WRONG = "right", "missed", "WRONG"


def which(record: str) -> str | None:
    """The name of the exam whose sitting has this SHA-256, if there is one."""
    return next((name for name, (sat, _) in EXAMS.items() if FROZEN[sat] == record), None)


def load_key(name: str, path: str | Path) -> dict[str, Any]:
    """An exam's answer key. Raises OSError, or ValueError if it is not the frozen one."""
    data = Path(path).read_bytes()
    if sha256(data) != FROZEN[EXAMS[name][1]]:
        raise ValueError(f"it is not the frozen key of the {name} exam (its SHA-256 differs)")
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


def show(name: str, sheet: dict[str, Any], marks: list[dict[str, Any]], out: TextIO) -> None:
    settings = sheet["clerk"]

    def say(text: str, indent: str = "", hang: str | None = None) -> None:
        print(printer.naming(text, indent, hang), file=out)

    sat_by = f"{settings['model']} at {settings['effort']} effort"
    say(f"THE CLERK'S {name.upper()} EXAM, sat by {sat_by}.")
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
