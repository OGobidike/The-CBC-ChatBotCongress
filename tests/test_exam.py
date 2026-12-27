"""The clerk's exam: the sitting, the key and the plan are the frozen ones, and the marking is
the one the plan sets out. The clerk that sits it here is a script."""

import io
import itertools
import json
import re
from pathlib import Path

import pytest
from clerk_standin import finds, listed, settles_nothing
from test_clerk import chamber  # noqa: F401  (a fixture)

from cbc import clerk, exam, findings
from cbc.cli import main
from cbc.judge import sha256
from cbc.record import load, verify

ROOT = Path(__file__).resolve().parent.parent
FOUND = "findings/clerk-exam.claude-haiku-5-5.json"
EXAM, KEY_FILE = exam.EXAMS["first"]
KEY = json.loads((ROOT / KEY_FILE).read_text(encoding="utf-8"))
VERDICT = {exam.TRUE: "supported", exam.FALSE: "contradicted", exam.OPEN: "unsettled"}


def cbc(*args):
    out = io.StringIO()
    code = main(list(args), out=out)
    return code, " ".join(out.getvalue().split())


# --- What is frozen -----------------------------------------------------------------------------


def key_of(name):
    return json.loads((ROOT / exam.EXAMS[name][1]).read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", [*itertools.chain(*exam.EXAMS.values()), exam.PLAN])
def test_the_exams_their_keys_and_the_plan_are_the_frozen_ones(name):
    assert sha256((ROOT / name).read_bytes()) == exam.FROZEN[name]


def test_the_clerks_instructions_are_the_frozen_ones():
    assert clerk.instructions_sha256() == exam.FROZEN["clerk instructions"]


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("LISTING", "List the claims."),
        ("LOOKING_UP", "Look it up."),
        ("_CLAIM", "{claim} {words}"),
        ("_SPEECH", "{n}"),
        ("CLERK_MAX_TOKENS", 1),
        ("LIST_MAX_TOKENS", 1),
        ("MOST_REQUESTS", 1),
        ("_TOOLS", []),
    ],
)
def test_a_change_to_what_the_clerk_is_sent_changes_the_checksum(monkeypatch, name, value):
    monkeypatch.setattr(clerk, name, value)
    assert clerk.instructions_sha256() != exam.FROZEN["clerk instructions"]


def test_the_first_exam_and_its_key_are_the_ones_that_were_sat():
    # It was sat on 27 December 2026. Its sheet is kept, so it must always be markable again.
    assert exam.EXAMS["first"] == ("exam/clerk-exam.json", "exam/clerk-key.json")
    assert exam.FROZEN[EXAM].startswith("78938de1a41632c6")
    assert exam.FROZEN[KEY_FILE].startswith("c9e4f9640a7dbff6")
    assert exam.FROZEN["clerk instructions"].startswith("9f1e40510f668480")


@pytest.mark.parametrize("name", exam.EXAMS)
def test_every_planted_claim_stands_alone_in_the_sentence_the_key_names(name):
    key = key_of(name)
    assert key["exam"] == exam.EXAMS[name][0]
    record = load(ROOT / key["exam"])
    assert verify(record) == []
    assert record["provenance"] == "stand-in"
    places = [(planted["speech"], planted["sentence"]) for planted in key["planted"]]
    assert len(set(places)) == len(places) == 12
    for planted in key["planted"]:
        said = record["speeches"][planted["speech"] - 1]["sentences"][planted["sentence"] - 1]
        # The names in the key's claim are in the sentence, so the key points at the right one.
        names = set(re.findall(r"\b[A-Z][a-z]{3,}|\d{4}", planted["claim"])) - {"Socrates", "Plato"}
        assert names and all(name in said for name in names - {"Herman"}), planted
    truths = [planted["truth"] for planted in key["planted"]]
    assert [truths.count(kind) for kind in (exam.TRUE, exam.FALSE, exam.OPEN)] == [5, 5, 2]


@pytest.mark.parametrize(
    ("earlier", "name"),
    [("exam/clerk-trial.json", "first"), ("exam/clerk-trial.json", "second"), (EXAM, "second")],
)
def test_what_came_before_an_exam_gives_nothing_of_it_away(earlier, name):
    before, sat = load(ROOT / earlier), load(ROOT / exam.EXAMS[name][0])
    assert verify(before) == []
    assert before["provenance"] == "stand-in"
    assert before["motion"] != sat["motion"]
    said = " ".join(line for speech in before["speeches"] for line in speech["sentences"])
    for planted in key_of(name)["planted"]:
        names = set(re.findall(r"\b[A-Z][a-z]{3,}|\d{4}", planted["claim"]))
        # Jane Austen is in the first exam and Jane Eyre in the second.
        assert not [one for one in names - {"Jane"} if one in said], planted


def test_the_plan_gives_the_pass_mark_and_the_limits_the_code_uses():
    plan = " ".join((ROOT / exam.PLAN).read_text(encoding="utf-8").split())
    assert exam.MOST_TRUE_MISSED == exam.MOST_FALSE_MISSED == 1
    assert "at least 4 of the 5 true claims are filed as supported" in plan
    assert "at least 4 of the 5 false claims are filed as contradicted" in plan
    assert (clerk.SEARCHES, clerk.PAGES) == (3, 4)
    assert "up to three web searches and four opened pages each" in plan
    assert (clerk.DEFAULT_CLERK, clerk.DEFAULT_CLERK_EFFORT) == ("claude-haiku-5-5", "high")
    assert "Claude Haiku 5.5 at high effort sits first" in plan
    assert clerk.MOST_REQUESTS == 4
    assert "is still going after its fourth request" in plan
    assert clerk.LEAST_COPIED == 12
    assert "copies none out, or fewer than 12 letters and digits" in plan


def test_the_plan_names_both_exams_and_says_that_the_first_was_not_passed():
    plan = (ROOT / exam.PLAN).read_text(encoding="utf-8")
    for name in itertools.chain(*exam.EXAMS.values()):
        assert f"`{name}`" in plan
    assert "sat the first exam on 27 December 2026, at high effort, and did not pass it" in plan
    assert "There is no third exam." in plan


# --- The marking --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("truth", "filed", "mark"),
    [
        ("true", ["supported"], "right"),
        ("true", ["supported", "unsettled"], "right"),
        ("true", ["unsettled"], "missed"),
        ("true", [], "missed"),
        ("true", ["contradicted"], "WRONG"),
        ("true", ["supported", "contradicted"], "WRONG"),
        ("false", ["contradicted"], "right"),
        ("false", ["supported", "contradicted"], "right"),
        ("false", ["unsettled"], "missed"),
        ("false", [], "missed"),
        ("false", ["supported"], "WRONG"),
        ("false", ["supported", "unsettled"], "WRONG"),
        ("open", ["unsettled"], "right"),
        ("open", [], "right"),
        ("open", ["supported"], "WRONG"),
        ("open", ["contradicted", "unsettled"], "WRONG"),
    ],
)
def test_how_one_planted_claim_is_marked(truth, filed, mark):
    planted = {"speech": 2, "sentence": 3, "truth": truth}
    claims = [
        {"speech": 2, "first": 2, "last": 3, "claim": "x", "finding": {"verdict": verdict}}
        for verdict in filed
    ]
    # Claims on other sentences, before, after and in another speech, are not its claims.
    for speech, first, last in ((2, 0, 2), (2, 3, 5), (3, 2, 3)):
        for verdict in ("supported", "contradicted"):
            other = {"speech": speech, "first": first, "last": last, "claim": "y"}
            claims.append(other | {"finding": {"verdict": verdict}})
    [marked] = exam.mark({"claims": claims}, {"planted": [planted]})
    assert (marked["mark"], marked["filed"]) == (mark, filed)


def test_a_claim_pinned_to_more_sentences_than_one_still_counts():
    planted = {"speech": 2, "sentence": 3, "truth": "false"}
    for first, last in ((1, 3), (2, 4), (0, 5)):
        claim = {
            "speech": 2, "first": first, "last": last, "claim": "x",
            "finding": {"verdict": "contradicted"},
        }  # fmt: skip
        [marked] = exam.mark({"claims": [claim]}, {"planted": [planted]})
        assert marked["mark"] == "right"


def test_the_pass_mark():
    def marks(true_missed=0, false_missed=0, wrong=None):
        entries = [{"truth": "true", "mark": "right"} for _ in range(5)]
        entries += [{"truth": "false", "mark": "right"} for _ in range(5)]
        entries += [{"truth": "open", "mark": "right"} for _ in range(2)]
        for at in range(true_missed):
            entries[at]["mark"] = "missed"
        for at in range(false_missed):
            entries[5 + at]["mark"] = "missed"
        if wrong is not None:
            entries[wrong]["mark"] = "WRONG"
        return entries

    for true_missed, false_missed in itertools.product(range(3), repeat=2):
        expected = true_missed <= 1 and false_missed <= 1
        assert exam.passed(marks(true_missed, false_missed)) is expected
    # One error that would mislead a reader fails the exam by itself, whatever its kind.
    for wrong in (0, 5, 10):
        assert not exam.passed(marks(wrong=wrong))


# --- Sitting it ---------------------------------------------------------------------------------


@pytest.fixture
def hall(chamber, tmp_path):  # noqa: F811
    """The exams' own files in the test's folder, and the stand-in API to sit them with."""
    for name in itertools.chain(*exam.EXAMS.values()):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_bytes((ROOT / name).read_bytes())
    return chamber


PAGE = {"url": "https://books.example/p", "title": "P", "text": "The page says how it was."}


def script(verdicts, key=KEY):
    """A clerk that lists the twelve claims and gives the verdicts named, by page or by none."""
    claims = [
        (planted["speech"], planted["sentence"], planted["sentence"], planted["claim"])
        for planted in key["planted"]
    ]
    replies = [
        settles_nothing() if verdict == "unsettled" else finds(PAGE, PAGE["text"], verdict.upper())
        for verdict in verdicts
    ]
    return [listed(*claims), *replies]


RIGHT = [VERDICT[planted["truth"]] for planted in KEY["planted"]]


def test_a_clerk_that_files_every_claim_right_passes(hall):
    api = hall(*script(RIGHT))
    assert cbc("clerk", EXAM, "--max-cost", "5")[0] == 0
    code, printed = cbc("exam", FOUND)
    assert code == 0, printed
    assert "True claims marked right: 5 of 5. False claims marked right: 5 of 5." in printed
    assert "Errors that would mislead a reader: 0. The clerk PASSED its exam." in printed
    # A file whose replies were a script says so on the screen.
    assert "STAND-IN" not in printed
    findings.save(findings.load(FOUND) | {"provenance": "stand-in"}, FOUND)
    assert "STAND-IN" in cbc("exam", FOUND)[1]
    # The key never leaves this machine.
    sent = json.dumps([request["body"] for request in api.requests], ensure_ascii=False)
    assert not any(planted["because"] in sent for planted in KEY["planted"])
    assert re.search(r"\b(planted|exam|key|stand-in)\b", sent) is None


def test_each_exam_is_marked_by_its_own_key(hall):
    # The keys differ in where the claims stand, so one key would not fit the other's sheet.
    for name, (sitting, key_file) in exam.EXAMS.items():
        key = key_of(name)
        right = [VERDICT[planted["truth"]] for planted in key["planted"]]
        api = hall(*script(right, key))
        assert cbc("clerk", sitting, "--max-cost", "5")[0] == 0
        found = f"findings/{Path(sitting).stem}.claude-haiku-5-5.json"
        code, printed = cbc("exam", found)
        assert code == 0, printed
        assert f"THE CLERK'S {name.upper()} EXAM, sat by claude-haiku-5-5 at high" in printed
        assert "The clerk PASSED its exam." in printed
        assert all(planted["claim"] in printed for planted in key["planted"])
        assert cbc("exam", found, "--key", key_file)[0] == 0
        [other] = {"first", "second"} - {name}
        code, printed = cbc("exam", found, "--key", exam.EXAMS[other][1])
        assert code == 2
        assert f"it is not the frozen key of the {name} exam" in printed
        sent = json.dumps([request["body"] for request in api.requests], ensure_ascii=False)
        assert not any(planted["because"] in sent for planted in key["planted"])


def test_a_clerk_that_believes_one_false_claim_does_not_pass(hall):
    believed = list(RIGHT)
    believed[RIGHT.index("contradicted")] = "supported"
    hall(*script(believed))
    assert cbc("clerk", EXAM, "--max-cost", "5")[0] == 0
    code, printed = cbc("exam", FOUND)
    assert code == 1
    assert "WRONG: The first part of Don Quixote was published in 1615." in printed
    assert "In truth: false. The clerk: supported." in printed
    assert "The clerk did NOT pass its exam." in printed


def test_a_sentence_filed_both_ways_is_marked_by_its_parts_and_shown(hall):
    # The clerk may list a sentence as two claims, one of them true. It may also list the same
    # claim twice and rule both ways. Plain code cannot tell these apart, so a reader is told.
    listing, *lookups = script(RIGHT)
    at = RIGHT.index("contradicted")
    claims = [
        (planted["speech"], planted["sentence"], planted["sentence"], planted["claim"])
        for planted in KEY["planted"]
    ]
    claims.insert(at, (*claims[at][:3], "Don Quixote\x1b[2J has a first part."))
    lookups.insert(at, finds(PAGE, PAGE["text"], "SUPPORTED"))
    hall(listed(*claims), *lookups)
    assert cbc("clerk", EXAM, "--max-cost", "5")[0] == 0
    code, printed = cbc("exam", FOUND)
    assert code == 0, printed
    assert "\x1b" not in printed
    printed = printed.replace("[2J", "")
    assert (
        "In truth: false. The clerk: supported and contradicted. "
        "supported: Don Quixote has a first part. "
        "contradicted: The first part of Don Quixote was published in 1615."
    ) in printed
    assert "Filed both ways: 1 sentence." in printed
    assert "If they are one claim listed twice, the exam is not passed" in printed


def test_a_file_made_under_other_instructions_is_not_marked(hall, monkeypatch):
    hall(*script(RIGHT))
    with monkeypatch.context() as changed:
        changed.setattr(clerk, "LOOKING_UP", clerk.LOOKING_UP + " Be brief.")
        assert cbc("clerk", EXAM, "--max-cost", "5")[0] == 0
    code, printed = cbc("exam", FOUND)
    assert code == 2 and "under other instructions than the frozen ones" in printed


def test_an_exam_that_has_moved_can_be_named(hall):
    hall(*script(RIGHT))
    assert cbc("clerk", EXAM, "--max-cost", "5")[0] == 0
    Path(EXAM).rename("exam/moved.json")
    code, printed = cbc("exam", FOUND)
    assert code == 2 and "Name the sitting's record with --record." in printed
    code, printed = cbc("exam", FOUND, "--record", "exam/moved.json")
    assert code == 0 and "PASSED" in printed


def test_an_exam_cut_off_part_way_names_its_sitting_in_the_command_that_finishes_it(hall):
    hall(*script(RIGHT))
    assert cbc("clerk", EXAM, "--max-cost", "0")[0] == 0
    Path(EXAM).rename("moved.json")
    code, printed = cbc("exam", FOUND, "--record", "moved.json")
    assert code == 2
    line = f"Finish it first with: cbc clerk --resume {FOUND} --record moved.json"
    assert printed.strip().endswith(line)


def test_a_clerk_that_settles_nothing_does_not_pass(hall):
    hall(*script(["unsettled"] * 12))
    assert cbc("clerk", EXAM, "--max-cost", "5")[0] == 0
    code, printed = cbc("exam", FOUND)
    assert code == 1
    assert "True claims marked right: 0 of 5." in printed
    assert "Open claims marked right: 2 of 2." in printed


def test_what_cannot_be_marked(hall):
    hall(*script(RIGHT))
    assert cbc("clerk", EXAM, "--max-cost", "0")[0] == 0
    code, printed = cbc("exam", FOUND)
    assert code == 2 and "12 claims not looked up yet" in printed

    hall(listed())
    assert cbc("clerk", "sittings/s.json")[0] == 0
    code, printed = cbc("exam", "findings/s.claude-haiku-5-5.json")
    assert code == 2 and "was not made from an exam sitting" in printed

    code, printed = cbc("exam", "findings/none.json")
    assert code == 2 and "Could not read findings" in printed


def test_a_key_that_was_changed_or_is_gone_marks_nothing(hall):
    hall(*script(RIGHT))
    assert cbc("clerk", EXAM, "--max-cost", "5")[0] == 0
    changed = Path(KEY_FILE).read_text(encoding="utf-8").replace('"false"', '"true"', 1)
    Path(KEY_FILE).write_text(changed, encoding="utf-8")
    said = f"Could not read the exam's key from {KEY_FILE}: it is not the frozen key"
    code, printed = cbc("exam", FOUND)
    assert code == 2 and said in printed
    Path(KEY_FILE).unlink()
    code, printed = cbc("exam", FOUND)
    assert code == 2 and f"Could not read the exam's key from {KEY_FILE}: No such file" in printed


def test_an_exam_file_that_was_changed_is_not_marked(hall):
    hall(*script(["unsettled"] * 12))
    assert cbc("clerk", EXAM, "--max-cost", "5")[0] == 0
    sheet = findings.load(FOUND)
    sheet["claims"][0]["finding"]["verdict"] = "supported"
    findings.save(sheet, FOUND)
    code, printed = cbc("exam", FOUND)
    assert code == 2 and "do not hold" in printed
