"""Sittings and rulings for the tests of the Book of Precedent, made by the commands a user runs.

Every speech is a script and every ruling is made by a fixed rule, so nothing here is the work
of a model, and every file is marked as a stand-in. The records and the ruling files are real
files of their formats, written by `cbc debate` and `cbc judge` into the current folder.
"""

import io
from datetime import UTC, datetime, timedelta
from pathlib import Path

from judge_standin import JudgeServer, answer, ruled, speaking_order
from standin import StandInServer

from cbc.chair import order
from cbc.cli import main

FIRST = "This house believes a good question teaches more than a good answer."
IN_OTHER_WORDS = "This house would learn more from being asked well than from being told well."
TURNED = "This house believes a good question teaches no more than a good answer."
ANOTHER = "This house believes a map should be trusted over a guide."

BEGAN = datetime(2027, 1, 4, 9, 0, 0, tzinfo=UTC)

# The sides the three speakers argue unless a test says otherwise.
SIDES = {"Broad": "for", "Cicero": "against", "Omnibus": "neither"}


def cbc(*args, client=None, now=BEGAN):
    """Run the command line. Returns the exit code and everything printed."""
    out = io.StringIO()
    code = main([str(arg) for arg in args], client=client, out=out, now=now)
    return code, out.getvalue()


def flat(printed):
    return " ".join(printed.split())


def speeches(*citing):
    """Nine scripted speeches. Each of `citing` is (seat, round, words): that speech reads back
    the sentence of the past ruling that holds the words."""
    made = []
    for seat, round_name in order():
        pins = [
            {"paper": "The past ruling: case-001", "anchor": words, "sentences": 1}
            for who, when, words in citing
            if (who, when) == (seat, round_name)
        ]
        text = f"{seat} gives the {round_name}. Here is one more sentence of it."
        made.append({"segments": [{"text": text, "pins": pins}]})
    return made


def debate(name, motion, *flags, day=0, script=None):
    """Hold a sitting and return its record's path, or the exit code and the screen when none
    was held. `day` sets when it began."""
    server = StandInServer(speeches() if script is None else script)
    path = Path("sittings") / f"{name}.json"
    now = BEGAN + timedelta(days=day)
    code, printed = cbc("debate", motion, "--out", path, *flags, client=server.client(), now=now)
    return code, printed, path, server


def names(winner, sides=None, margin="clear", reason=None):
    """A judge that always names this speaker, wherever the key has put them. It knows the
    speakers by the order they first spoke in, which the keys do not change."""
    sides = SIDES if sides is None else sides
    spoke = list(dict.fromkeys(seat for seat, _ in order()))

    def policy(body):
        seat_of = dict(zip(spoke, speaking_order(body), strict=True))
        scores = {seat_of[name]: 5 if name == winner else 3 for name in spoke}
        stances = {seat_of[name]: sides[name] for name in spoke}
        made = answer(scores, stances, seat_of[winner], margin)
        if reason is not None:
            made["deciding_reason"] = reason.format(**seat_of)
        return ruled(made)

    return policy


def judge(record, *policies, day=0):
    """Judge a sitting by one policy, or by one for each of the three rulings."""
    script = list(policies) * 3 if len(policies) == 1 else list(policies)
    now = BEGAN + timedelta(days=day, hours=6)
    code, printed = cbc("judge", record, client=JudgeServer(*script).client(), now=now)
    assert code == 0, printed
    return Path("rulings") / f"{Path(record).stem}.claude-opus-5-6.json"


def held_and_judged(name, motion, winner, *flags, day=0, script=None, **how):
    """A sitting on a motion, judged, and entered in the Book."""
    code, printed, path, _ = debate(name, motion, *flags, day=day, script=script)
    assert code == 0, printed
    judge(path, names(winner, **how), day=day)
    code, printed = cbc("book", "enter", now=BEGAN + timedelta(days=day, hours=12))
    assert code == 0, printed
    return printed
