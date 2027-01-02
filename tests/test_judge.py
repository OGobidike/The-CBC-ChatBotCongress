"""The blind judge, tested against a stand-in judge: no key, no network, no cost.

Every ruling here is made by a stand-in that rules by a fixed rule (tests/judge_standin.py),
on a stand-in sitting made from the scripted speeches. No model judged anything. The real
records in sittings/ are never judged by a test: no debate is judged before I have frozen
the rubric.
"""

import copy
import hashlib
import io
import json
import os
import random
import re
import shlex
import shutil
import stat
import subprocess
import sys
import textwrap
import unicodedata
from datetime import UTC, datetime
from pathlib import Path

import anthropic
import httpx2
import pytest
from judge_standin import (
    HEADING,
    USAGE,
    JudgeServer,
    a_good_answer,
    attempt,
    consistent,
    error_mid_stream,
    failure,
    label_biased,
    reason,
    reply,
    ruled,
    sheet,
    stopped_by_hand,
)
from standin import StandInServer, load_script
from test_wording import CLAIMS_TOO_MUCH

from cbc import cli as cli_module
from cbc import judge, ruling
from cbc.chamber import (
    EFFORTS,
    FALLBACK_BETA,
    FALLBACK_TARGETS,
    MODELS_WITH_FALLBACK,
    ReplyLost,
    run_sitting,
)
from cbc.cli import (
    COMMAND_LABELS,
    JUDGE_NO_KEY,
    RESCUE_BEGINS,
    RESCUE_ENDS,
    RESUME_KEEPS_ITS_RULING,
    _named_record,
    build_parser,
    judge_ceiling,
    main,
    retention_hint,
    ruling_path,
)
from cbc.pricing import PRICES, Price, dollars, request_cost
from cbc.printer import PATH, WIDTH
from cbc.record import new_record, save, verify
from cbc.seats import SEATS, load_personas
from cbc.sentences import split

# The command a stop at the cost limit offers, with the limit it names.
HIGHER_LIMIT = re.compile(
    r"Carry on with a higher limit: (cbc judge --resume \S+ --max-cost (\d+\.\d\d))$"
)

ROOT = Path(judge.__file__).resolve().parents[2]
NAMES = list(SEATS)
NOW = datetime(2026, 12, 22, 18, 0, 0, tzinfo=UTC)
SETTINGS = {"model": "claude-opus-5-6", "effort": "high", "max_tokens": 16_000, "fallbacks": True}

# The scripted sitting names another speaker 12 times, counted by hand from its speeches:
# Omnibus's opening 2, Cicero's rebuttal 2, Omnibus's rebuttal 2, Broad's rebuttal 2,
# Omnibus's closing 3 and Cicero's closing 1.
NAMED_IN_THE_SCRIPT = 12


# What `cbc judge` asks for unless told otherwise.
DEFAULTS = {
    "model": "claude-opus-5-6",
    "effort": "high",
    "max_tokens": 16_000,
    "fallbacks": False,
    "let_a_speaker_judge": False,
}


@pytest.fixture(autouse=True)
def in_its_own_folder(tmp_path, monkeypatch):
    """Run each test from its own folder, as a user runs cbc from the folder of the work, so
    a ruling names its record from there and nothing is written into the repository."""
    monkeypatch.chdir(tmp_path)


@pytest.fixture(scope="module")
def sitting_bytes(tmp_path_factory):
    """The bytes of a whole stand-in sitting, held once from the scripted speeches."""
    motion, speeches = load_script()
    personas = load_personas()
    record = new_record(
        motion,
        personas,
        provenance="stand-in",
        started="2026-11-18T19:00:00Z",
        model="claude-fable-5-2",
        effort="medium",
        max_tokens=8_000,
        chair="system",
        fallbacks=True,
    )
    path = tmp_path_factory.mktemp("sitting") / "sitting.json"
    held = run_sitting(
        StandInServer(speeches).client(),
        record,
        path,
        personas,
        io.StringIO(),
        provenance="stand-in",
    )
    assert held
    return path.read_bytes()


@pytest.fixture
def sitting(tmp_path, sitting_bytes):
    """The stand-in sitting's record, in this test's own folder."""
    path = tmp_path / "sitting.json"
    path.write_bytes(sitting_bytes)
    return path


def first_key(record_bytes):
    return judge.keys(judge.seed_of(record_bytes), NAMES)[0]


def text_of(speech):
    return "".join(segment["text"] for segment in speech["segments"])


def unlabelled(text):
    """The text with every seat letter blanked, so two keys' versions can be compared."""
    return re.sub(r"Seat [ABC]", "Seat ?", text)


def walk(value):
    """Every dict anywhere inside a JSON value."""
    if isinstance(value, dict):
        yield value
        for inner in value.values():
            yield from walk(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from walk(inner)


def flat(text):
    return " ".join(text.split())


def run(*args, client=None):
    """Run the command line. Returns the exit code and everything printed."""
    out = io.StringIO()
    code = main(list(args), client=client, out=out, now=NOW)
    return code, out.getvalue()


def judged(tmp_path, sitting, server, *flags):
    """Judge the sitting through the command line, with the stand-in judge. Every test runs
    from its own folder, and the files are named from there, as a user names them: a message
    that names a file then wraps the same way wherever the temporary folder is."""
    out = Path("ruling.json")
    record = os.path.relpath(sitting)
    code, printed = run("judge", record, "--out", str(out), *flags, client=server.client())
    return code, printed, out


def wide_lines(printed, tmp_path):
    """The lines wider than the terminal, leaving out those that only name a file."""
    return [
        line for line in printed.splitlines() if len(line) > WIDTH and str(tmp_path) not in line
    ]


# --- The form of an answer ------------------------------------------------------------------------


def fits(schema, value):
    """Whether a value fits a JSON Schema, for the few keywords judge.schema() uses."""
    kind = schema.get("type")
    if kind == "object":
        if not isinstance(value, dict) or set(schema["required"]) - set(value):
            return False
        if set(value) - set(schema["properties"]):
            return False
        return all(fits(schema["properties"][name], inner) for name, inner in value.items())
    if kind == "integer" and type(value) is not int:
        return False
    if kind == "string" and not isinstance(value, str):
        return False
    return "enum" not in schema or value in schema["enum"]


def test_every_rubric_line_is_required_for_every_seat():
    form = judge.schema()
    assert form["required"] == ["seats", "winner", "margin", "deciding_reason"]
    seats = form["properties"]["seats"]
    assert seats["required"] == ["A", "B", "C"]
    for letter in "ABC":
        seat = seats["properties"][letter]
        assert seat["required"] == [
            "stance",
            "clash",
            "reasoning",
            "evidence",
            "fairness",
            "clarity",
        ]
        assert seat["properties"]["stance"] == {
            "type": "string",
            "enum": ["for", "against", "neither"],
        }
        for line in judge.LINES:
            mark = seat["properties"][line]
            assert mark["required"] == ["score", "reason"]
            assert mark["properties"]["score"] == {"type": "integer", "enum": [1, 2, 3, 4, 5]}
            assert mark["properties"]["reason"] == {"type": "string"}
    assert form["properties"]["winner"] == {"type": "string", "enum": ["A", "B", "C"]}
    assert form["properties"]["margin"] == {
        "type": "string",
        "enum": ["narrow", "clear", "decisive"],
    }


def test_every_object_in_the_schema_closes_its_fields():
    objects = [found for found in walk(judge.schema()) if found.get("type") == "object"]
    assert len(objects) == 1 + 1 + 3 + 3 * 5  # the answer, the seats, each seat, each score
    for found in objects:
        assert found["additionalProperties"] is False
        assert found["required"] == list(found["properties"])


def test_the_schema_uses_only_keywords_structured_outputs_take():
    used = set()
    for found in walk(judge.schema()):
        if "type" in found:
            used |= set(found)
    assert used <= {"type", "properties", "required", "additionalProperties", "enum"}


def test_each_line_of_the_form_is_a_line_of_the_frozen_rubric():
    rubric = judge.rubric_text()
    assert re.findall(r"^### (\w+):", rubric, re.MULTILINE) == list(judge.LINES)
    assert sorted(int(n) for n in re.findall(r"^- (\d): ", rubric, re.MULTILINE)) == [1, 2, 3, 4, 5]
    for word in (*judge.STANCES, *judge.MARGINS):
        assert f'"{word}"' in rubric


def test_a_valid_answer_has_no_faults():
    answer = a_good_answer()
    assert judge.answer_faults(answer) == []
    assert fits(judge.schema(), answer)
    assert judge.read_answer(json.dumps(answer)) == answer


DROP = object()


def edited(path, value):
    """A good answer with the value at `path` changed, or dropped."""
    changed = a_good_answer()
    *route, last = path
    place = changed
    for step in route:
        place = place[step]
    if value is DROP:
        del place[last]
    else:
        place[last] = value
    return changed


EVERY_FIELD = "the answer has fields that are not in the form: confidence"
NOT_THREE = "the answer does not score exactly Seats A, B and C"
NOT_SCORED = "Seat A is not scored on the stance and the five lines"
NOT_A_SCORE = "Seat B's evidence score is not a whole number from 1 to 5"
NOT_A_SEAT = "the answer names a winner that is not Seat A, B or C"
NOT_A_MARGIN = "the answer gives a margin that is not narrow, clear or decisive"

# Each way to break the form, the fault it must give, and whether the API's schema could
# catch it too. A blank reason fits the schema (it cannot ask for a length), so only the
# hand check catches that.
FORM_BREAKS = [
    pytest.param(("seats", "C"), DROP, NOT_THREE, True, id="a missing seat"),
    pytest.param(("seats", "D"), sheet("D", 3, "for"), NOT_THREE, True, id="a fourth seat"),
    pytest.param(("seats",), [], NOT_THREE, True, id="seats as a list"),
    pytest.param(("confidence",), "high", EVERY_FIELD, True, id="an extra field"),
    pytest.param(("seats", "A", "notes"), "kind", NOT_SCORED, True, id="an extra field in a seat"),
    pytest.param(("seats", "A", "fairness"), DROP, NOT_SCORED, True, id="a missing line"),
    pytest.param(("seats", "A"), "excellent", NOT_SCORED, True, id="a seat that is a word"),
    pytest.param(
        ("seats", "B", "clash", "weight"),
        2,
        "Seat B's clash is not a score with a reason",
        True,
        id="an extra field in a score",
    ),
    pytest.param(("seats", "B", "evidence", "score"), 6, NOT_A_SCORE, True, id="score 6"),
    pytest.param(("seats", "B", "evidence", "score"), 0, NOT_A_SCORE, True, id="score 0"),
    pytest.param(("seats", "B", "evidence", "score"), "5", NOT_A_SCORE, True, id="score '5'"),
    pytest.param(("seats", "B", "evidence", "score"), True, NOT_A_SCORE, True, id="score True"),
    pytest.param(("seats", "B", "evidence", "score"), 4.0, NOT_A_SCORE, True, id="score 4.0"),
    pytest.param(
        ("seats", "C", "clarity", "reason"), "", "Seat C's clarity has no reason", False, id="empty"
    ),
    pytest.param(
        ("seats", "C", "clarity", "reason"),
        " \n",
        "Seat C's clarity has no reason",
        False,
        id="blank",
    ),
    pytest.param(
        ("seats", "C", "clarity", "reason"),
        5,
        "Seat C's clarity has no reason",
        True,
        id="a reason that is a number",
    ),
    pytest.param(
        ("seats", "C", "stance"),
        "both",
        "Seat C's stance is not for, against or neither",
        True,
        id="stance",
    ),
    pytest.param(("winner",), "D", NOT_A_SEAT, True, id="winner D"),
    pytest.param(("winner",), "Broad", NOT_A_SEAT, True, id="a winner by name"),
    pytest.param(("winner",), ["A"], NOT_A_SEAT, True, id="a winner in a list"),
    pytest.param(("winner",), DROP, "the answer names no winner", True, id="no winner"),
    pytest.param(("winner",), None, "the answer names no winner", True, id="a null winner"),
    pytest.param(("margin",), "slim", NOT_A_MARGIN, True, id="margin"),
    pytest.param(("margin",), DROP, "the answer gives no margin", True, id="no margin"),
    pytest.param(("deciding_reason",), "", "there is no deciding reason", False, id="no reason"),
    pytest.param(("deciding_reason",), "\t ", "there is no deciding reason", False, id="blank one"),
    pytest.param(("deciding_reason",), DROP, "there is no deciding reason", True, id="none given"),
]


@pytest.mark.parametrize(("path", "value", "fault", "schema_catches"), FORM_BREAKS)
def test_an_answer_that_breaks_the_form_is_caught(path, value, fault, schema_catches):
    broken = edited(path, value)
    assert fault in judge.answer_faults(broken)
    with pytest.raises(judge.Unreadable) as caught:
        judge.read_answer(json.dumps(broken))
    assert fault in caught.value.faults
    assert fits(judge.schema(), broken) is not schema_catches


@pytest.mark.parametrize("answer", [[], "A", 5, None], ids=repr)
def test_an_answer_that_is_not_an_object_is_caught(answer):
    assert judge.answer_faults(answer) == ["the answer is not an object"]


def test_the_faults_of_an_answer_are_plain_words_with_no_python_in_them():
    # An empty answer, and one with every field of the wrong kind.
    assert judge.answer_faults({}) == [
        "the answer has no fields",
        "the answer does not score exactly Seats A, B and C",
        "the answer names no winner",
        "the answer gives no margin",
        "there is no deciding reason",
    ]
    odd = {"seats": [], "winner": 1, "margin": [], "deciding_reason": None, 7: "x"}
    found = judge.answer_faults(odd)
    assert found[0] == "the answer has fields that are not in the form: 7"
    for fault in found:
        assert not re.search(r"[\[\]{}'\"]|None|True|False", fault), fault


def test_text_that_is_not_json_is_unreadable():
    with pytest.raises(judge.Unreadable) as caught:
        judge.read_answer("Seat A argued best.")
    assert caught.value.faults == ["the answer is not JSON (Expecting value)"]


# --- The blind keys -------------------------------------------------------------------------------


def test_the_same_seed_gives_the_same_keys():
    assert judge.keys(7, NAMES) == judge.keys(7, NAMES)
    assert judge.keys(7, NAMES) == judge.keys(7, list(NAMES))


def test_the_second_key_gives_every_speaker_a_new_seat_and_the_third_is_the_first():
    for seed in range(500):
        first, second, third = judge.keys(seed, NAMES)
        assert list(first) == list(second) == ["A", "B", "C"]
        assert sorted(first.values()) == sorted(second.values()) == sorted(NAMES)
        assert all(first[letter] != second[letter] for letter in "ABC"), seed
        assert third == first


def test_the_seeds_reach_every_pair_of_keys():
    # Six orders for the first key, and two turns for the second.
    seen = {
        tuple(tuple(key.values()) for key in judge.keys(seed, NAMES)[:2]) for seed in range(500)
    }
    assert len(seen) == 12


def test_the_keys_leave_the_shared_random_generator_alone():
    random.seed(3)
    expected = random.random()
    random.seed(3)
    judge.keys(11, NAMES)
    assert random.random() == expected


@pytest.mark.parametrize(
    "names",
    [
        [],
        ["Broad", "Cicero"],
        ["Broad", "Cicero", "Omnibus", "Plato"],
        ["Broad", "Broad", "Cicero"],
    ],
    ids=["none", "two", "four", "a name twice"],
)
def test_the_keys_need_three_different_speakers(names):
    with pytest.raises(ValueError, match="the judge needs three different speakers"):
        judge.keys(1, names)


def test_the_default_seed_is_drawn_from_the_record_bytes(sitting_bytes):
    seed = judge.seed_of(sitting_bytes)
    assert seed == int(hashlib.sha256(sitting_bytes).hexdigest()[:12], 16)
    assert judge.seed_of(sitting_bytes + b"\n") != seed


# --- Hiding the names -----------------------------------------------------------------------------

KEY = {"A": "Cicero", "B": "Omnibus", "C": "Broad"}


def test_each_name_is_replaced_by_its_seat_and_counted():
    text = "Broad asked a question. Cicero replied to Omnibus, and Broad listened."
    assert judge.hide_names(text, KEY) == (
        "Seat C asked a question. Seat A replied to Seat B, and Seat C listened.",
        4,
    )


def test_words_that_only_begin_with_a_name_are_left_alone():
    text = "On Broadway a Ciceronian speech praised Omnibuses, broad roads and an omnibus bill."
    assert judge.hide_names(text, KEY) == (text, 0)


def test_a_possessive_keeps_its_ending():
    assert judge.hide_names("Broad's point, and Cicero\u2019s reply.", KEY) == (
        "Seat C's point, and Seat A\u2019s reply.",
        2,
    )


def test_names_beside_punctuation_are_hidden():
    assert judge.hide_names('(Omnibus) said "Cicero"; Broad.', KEY) == (
        '(Seat B) said "Seat A"; Seat C.',
        3,
    )


# --- The transcript -------------------------------------------------------------------------------


def test_the_transcript_names_no_speaker(sitting_bytes):
    record = json.loads(sitting_bytes)
    counted = sum(
        len(re.findall(rf"\b{name}\b", text_of(speech)))
        for speech in record["speeches"]
        for name in NAMES
    )
    assert counted == NAMED_IN_THE_SCRIPT
    for key in judge.keys(judge.seed_of(sitting_bytes), NAMES):
        words, hidden = judge.transcript(record, key)
        for name in NAMES:
            assert name not in words
        assert hidden == NAMED_IN_THE_SCRIPT


def test_every_speech_appears_once_in_order_under_its_seat(sitting_bytes):
    record = json.loads(sitting_bytes)
    key = first_key(sitting_bytes)
    seat_of = {name: letter for letter, name in key.items()}
    words, _ = judge.transcript(record, key)
    assert words.startswith(f"The motion: {record['motion']}\n\n---\n\nSpeech 1: ")
    assert HEADING.findall(words) == [
        (str(speech["n"]), speech["round"], seat_of[speech["seat"]])
        for speech in record["speeches"]
    ]
    places = []
    for speech in record["speeches"]:
        assert words.count(f"Speech {speech['n']}: ") == 1
        said, _ = judge.hide_names(text_of(speech).strip(), key)
        assert words.count(said) == 1
        places.append(words.index(said))
    assert len(record["speeches"]) == 9
    assert places == sorted(places)


def test_the_swap_changes_the_letters_and_nothing_else(sitting_bytes):
    record = json.loads(sitting_bytes)
    first, second, third = (
        judge.transcript(record, key)[0] for key in judge.keys(judge.seed_of(sitting_bytes), NAMES)
    )
    assert first != second
    assert unlabelled(first) == unlabelled(second)
    assert third == first


@pytest.mark.parametrize("state", ["declined", "empty"])
def test_a_speech_with_no_words_is_shown_as_no_speech(sitting_bytes, state):
    record = json.loads(sitting_bytes)
    closing = record["speeches"][6]
    assert (closing["seat"], closing["round"]) == ("Omnibus", "closing")
    closing.update(state=state, segments=[], sentences=[])
    key = first_key(sitting_bytes)
    seat_of = {name: letter for letter, name in key.items()}
    words, hidden = judge.transcript(record, key)
    parts = words.rstrip("\n").split("\n\n---\n\n")
    assert len(parts) == 10
    assert (
        parts[7] == f"Speech 7: the closing of Seat {seat_of['Omnibus']}\n\n(No speech was given.)"
    )
    assert hidden == NAMED_IN_THE_SCRIPT - 3  # Omnibus's closing named three speakers


# --- The freeze -----------------------------------------------------------------------------------


# What FROZEN pins: three files, by their paths from the root, and the judge's instructions.
FROZEN_FILES = sorted(set(judge.FROZEN) - {judge.INSTRUCTIONS})


def test_the_three_frozen_files_and_the_judges_instructions_are_as_they_were_frozen():
    assert FROZEN_FILES == ["docket/motions.md", "docs/judging-plan.md", "src/cbc/rubric.md"]
    assert judge.INSTRUCTIONS == "judge instructions"
    assert judge.FROZEN[judge.INSTRUCTIONS] == judge.instructions_sha256()
    assert len(judge.FROZEN) == 4
    assert judge.frozen_faults(ROOT) == []


def test_the_rubric_the_judge_reads_is_the_frozen_one():
    assert judge.RUBRIC.resolve() == ROOT / "src" / "cbc" / "rubric.md"
    assert judge.sha256(judge.rubric_text()) == judge.FROZEN["src/cbc/rubric.md"]


def frozen_copy(root):
    for name in FROZEN_FILES:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, root / name)
    return root


@pytest.mark.parametrize("name", FROZEN_FILES)
def test_a_changed_frozen_file_is_caught(tmp_path, name):
    root = frozen_copy(tmp_path)
    assert judge.frozen_faults(root) == []
    path = root / name
    path.write_bytes(path.read_bytes() + b"\n")
    assert judge.frozen_faults(root) == [f"{name} has changed since it was frozen"]


def test_one_changed_letter_of_the_rubric_is_caught(tmp_path):
    root = frozen_copy(tmp_path)
    path = root / "src" / "cbc" / "rubric.md"
    path.write_text(path.read_text(encoding="utf-8").replace("- 5:", "- 6:"), encoding="utf-8")
    assert judge.frozen_faults(root) == ["src/cbc/rubric.md has changed since it was frozen"]


def test_a_missing_frozen_file_is_caught(tmp_path):
    root = frozen_copy(tmp_path)
    (root / "docs" / "judging-plan.md").unlink()
    assert judge.frozen_faults(root) == ["docs/judging-plan.md is missing"]


@pytest.mark.parametrize(
    "part, changed",
    [
        ("_READ_THIS", judge._READ_THIS + "Be generous to the first seat.\n\n"),
        ("MARGINS", ("narrow", "clear")),  # the schema is built from it
        ("_SYSTEM_BLOCK", {"type": "text"}),
        ("_THINKING", {"type": "disabled"}),
        ("_FORMAT_TYPE", "json_object"),
        ("_MOTION_WORDS", "The motion before the house: "),
        ("_SPEECH_HEADING", "Speech {n}, the {round} of Seat {seat}"),
        ("_NO_SPEECH", "(This speaker said nothing.)"),
        ("_DIVIDER", "\n\n***\n\n"),
        ("_CLOSING", "\n\nEnd of the transcript.\n"),
        ("_HIDDEN_NAME", "Speaker {seat}"),
        ("_AFTER_HEADING", "\n"),
    ],
)
def test_a_change_to_the_judges_instructions_is_caught(monkeypatch, part, changed):
    before = judge.instructions_sha256()
    monkeypatch.setattr(judge, part, changed)
    assert judge.instructions_sha256() != before
    assert judge.frozen_faults(ROOT) == [
        "the judge's instructions have changed since they were frozen"
    ]


def test_the_instructions_hash_names_its_parts_in_a_fixed_order():
    assert [name for name, _ in judge.instructions()] == [
        "the words before the transcript",
        "the system block, its rubric left out",
        "the form of the answer",
        "the thinking setting",
        "the type of the output format",
        "the words before the motion",
        "the heading of a speech",
        "a speech not given",
        "the divider between parts",
        "the end of the transcript",
        "the seat a hidden name becomes",
        "the break after a speech's heading",
    ]
    canonical = json.dumps(
        judge.instructions(), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    assert judge.instructions_sha256() == hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@pytest.mark.parametrize(
    "changed, value",
    [
        (None, None),
        ("_MOTION_WORDS", "Motion> "),
        ("_SPEECH_HEADING", "#{n} {round} {seat}"),
        ("_NO_SPEECH", "(silent)"),
        ("_DIVIDER", "\n===\n"),
        ("_CLOSING", "\n<end>\n"),
        ("_HIDDEN_NAME", "Seat-{seat}"),
        ("_AFTER_HEADING", ":\n"),
    ],
)
def test_the_transcript_is_rebuilt_exactly_from_the_hashed_parts(
    sitting_bytes, monkeypatch, changed, value
):
    # Built here from the record's own words and the parts the hash covers, by name, and
    # from nothing else: a speech declined, so its stand-in is used too. With any one part
    # changed, the transcript changes with it, so it is written from that part and no copy.
    if changed is not None:
        monkeypatch.setattr(judge, changed, value)
    parts = dict(judge.instructions())
    record = json.loads(sitting_bytes)
    record["speeches"][6].update(state="declined", segments=[], sentences=[])
    key = first_key(sitting_bytes)
    seat_of = {name: letter for letter, name in key.items()}
    pattern = re.compile(
        r"\b(" + "|".join(n for name in key.values() for n in (name, name.upper())) + r")\b"
    )

    def hidden(text):
        return pattern.sub(
            lambda found: parts["the seat a hidden name becomes"].format(
                seat=seat_of[found.group(1).title()]
            ),
            text,
        )

    pieces = [parts["the words before the motion"] + hidden(record["motion"])]
    for speech in record["speeches"]:
        heading = parts["the heading of a speech"].format(
            n=speech["n"], round=speech["round"], seat=seat_of[speech["seat"]]
        )
        said = (
            hidden("".join(segment["text"] for segment in speech["segments"]).strip())
            if speech["state"] == "delivered"
            else parts["a speech not given"]
        )
        pieces.append(heading + parts["the break after a speech's heading"] + said)
    expected = parts["the divider between parts"].join(pieces) + parts["the end of the transcript"]
    assert judge.transcript(record, key)[0] == expected


def test_the_request_sends_exactly_the_instructions_that_are_hashed(sitting_bytes):
    # Built by the judge and sent through the real SDK to the stand-in: every fixed part of
    # what arrives is a part the hash covers.
    parts = dict(judge.instructions())
    server = JudgeServer(then=label_biased)
    assert rule_with(server, sitting_bytes)["state"] == "ruled"
    body = server.body(0)
    record = json.loads(sitting_bytes)
    words, _ = judge.transcript(record, first_key(sitting_bytes))
    assert body["messages"] == [
        {"role": "user", "content": parts["the words before the transcript"] + words}
    ]
    assert body["system"] == [
        parts["the system block, its rubric left out"] | {"text": judge.rubric_text()}
    ]
    assert body["thinking"] == parts["the thinking setting"]
    assert body["output_config"]["format"] == {
        "type": parts["the type of the output format"],
        "schema": parts["the form of the answer"],
    }
    assert set(body["output_config"]) == {"effort", "format"}


def test_the_request_carries_no_setting_beyond_those_named(sitting_bytes):
    # Besides the hashed parts, the body holds only the model, the room, the effort, the
    # stream, and the fallback setting when fallbacks are asked for. A setting added to every
    # request, such as stop_sequences, would change the answers without changing the hash.
    plain = {"model", "max_tokens", "system", "messages", "thinking", "output_config", "stream"}
    for fallbacks, expected in ((False, plain), (True, plain | {"fallbacks"})):
        server = JudgeServer(then=label_biased)
        assert rule_with(server, sitting_bytes, fallbacks=fallbacks)["state"] == "ruled"
        assert set(server.body(0)) == expected


# --- The request ----------------------------------------------------------------------------------


def request_for(sitting_bytes, **changes):
    record = json.loads(sitting_bytes)
    key = first_key(sitting_bytes)
    request = judge.build_request(record, key, SETTINGS | changes, judge.rubric_text())
    return request, record, key


def test_the_rubric_is_the_system_prompt_and_carries_the_one_cache_mark(sitting_bytes):
    request, _, _ = request_for(sitting_bytes)
    assert request["system"] == [
        {"type": "text", "text": judge.rubric_text(), "cache_control": {"type": "ephemeral"}}
    ]
    assert sum("cache_control" in found for found in walk(request)) == 1


def test_the_answer_is_asked_for_in_the_form_of_the_schema(sitting_bytes):
    request, _, _ = request_for(sitting_bytes)
    assert request["output_config"] == {
        "effort": "high",
        "format": {"type": "json_schema", "schema": judge.schema()},
    }
    assert request["thinking"] == {"type": "adaptive"}
    assert request["model"] == "claude-opus-5-6"
    assert request["max_tokens"] == 16_000
    unasked = {"temperature", "top_p", "top_k", "output_format", "tools", "tool_choice"}
    assert unasked.isdisjoint(request)


def test_the_transcript_goes_as_plain_text_with_no_documents(sitting_bytes):
    request, record, key = request_for(sitting_bytes)
    words, _ = judge.transcript(record, key)
    (message,) = request["messages"]
    assert message["role"] == "user"
    assert isinstance(message["content"], str)
    assert message["content"].startswith("The transcript of one sitting follows.")
    assert message["content"].endswith(words)
    # Citations cannot go with a schema, so no document may be sent.
    assert not any(found.get("type") == "document" for found in walk(request))
    assert not any("citations" in found for found in walk(request))


@pytest.mark.parametrize(
    ("model", "fallbacks", "asked"),
    [
        ("claude-opus-5-6", True, True),
        ("claude-fable-5-2", True, True),
        ("claude-sonnet-5-6", True, True),
        ("claude-haiku-5-5", True, False),
        ("claude-opus-5-6", False, False),
        ("claude-fable-5-2", False, False),
    ],
)
def test_a_fallback_is_asked_for_only_where_the_model_has_one(
    sitting_bytes, model, fallbacks, asked
):
    request, _, _ = request_for(sitting_bytes, model=model, fallbacks=fallbacks)
    if asked:
        assert request["betas"] == [FALLBACK_BETA]
        assert request["fallbacks"] == "default"
    else:
        assert "betas" not in request
        assert "fallbacks" not in request


@pytest.mark.parametrize(
    ("model", "fallbacks", "beta"),
    [
        ("claude-opus-5-6", True, True),
        ("claude-fable-5-2", True, True),
        ("claude-haiku-5-5", True, False),
        ("claude-opus-5-6", False, False),
    ],
)
def test_what_goes_over_the_wire(sitting_bytes, model, fallbacks, beta):
    server = JudgeServer(then=label_biased)
    built, record, key = request_for(sitting_bytes, model=model, fallbacks=fallbacks)
    settings = SETTINGS | {"model": model, "fallbacks": fallbacks}
    made = judge.rule(server.client(), record, key, settings, judge.rubric_text())
    assert made["state"] == "ruled"
    (request,) = server.requests
    body = server.body(0)
    assert request.url.path == "/v1/messages"
    assert body["stream"] is True
    assert body["model"] == model
    assert body["system"] == built["system"]
    assert body["messages"] == built["messages"]
    # The SDK sends the schema as it was given: a raw schema is not changed on the way.
    assert body["output_config"] == built["output_config"]
    assert body["thinking"] == {"type": "adaptive"}
    assert "betas" not in body
    # The SDK marks which of its stream helpers sent a request: the beta one only when a
    # fallback is asked for.
    if beta:
        assert request.headers["anthropic-beta"] == FALLBACK_BETA
        assert request.headers["x-stainless-stream-helper"] == "beta.messages"
        assert body["fallbacks"] == "default"
    else:
        assert "anthropic-beta" not in request.headers
        assert request.headers["x-stainless-stream-helper"] == "messages"
        assert "fallbacks" not in body


# --- One ruling: asked once, and once more if the answer does not fit -----------------------------


def rule_with(server, sitting_bytes, **changes):
    record = json.loads(sitting_bytes)
    key = first_key(sitting_bytes)
    return judge.rule(server.client(), record, key, SETTINGS | changes, judge.rubric_text())


def test_a_good_answer_is_ruled_after_one_request(sitting_bytes):
    server = JudgeServer(ruled(a_good_answer()))
    made = rule_with(server, sitting_bytes)
    assert made == {
        "key": first_key(sitting_bytes),
        "names_hidden": NAMED_IN_THE_SCRIPT,
        "state": "ruled",
        "answer": a_good_answer(),
        "asked": [
            {
                "model": "stand-in-judge",
                "stop_reason": "end_turn",
                "max_tokens": 16_000,
                "usage": USAGE,
            }
        ],
    }
    assert len(server.requests) == 1


def test_a_schema_failure_is_asked_once_more(sitting_bytes):
    server = JudgeServer(reply(None, "schema_enforcement_failed"), ruled(a_good_answer()))
    made = rule_with(server, sitting_bytes)
    assert made["state"] == "ruled"
    assert made["answer"] == a_good_answer()
    assert len(made["asked"]) == 2
    assert made["asked"][0]["stop_reason"] == "schema_enforcement_failed"
    assert made["asked"][0]["faults"] == ["the reply stopped with schema_enforcement_failed"]
    assert "faults" not in made["asked"][1]
    assert len(server.requests) == 2
    assert server.body(0) == server.body(1)  # the same request, sent again


def test_two_answers_that_do_not_fit_leave_the_ruling_unusable(sitting_bytes):
    broken = edited(("seats", "B", "evidence", "score"), 6)
    server = JudgeServer(reply("Seat A argued best."), ruled(broken), then=label_biased)
    made = rule_with(server, sitting_bytes)
    assert made["state"] == "unusable"
    assert made["answer"] is None
    assert [entry["faults"] for entry in made["asked"]] == [
        ["the answer is not JSON (Expecting value)"],
        [NOT_A_SCORE],
    ]
    assert len(server.requests) == 2


def test_a_refusal_is_kept_and_not_asked_again(sitting_bytes):
    server = JudgeServer(reply(None, "refusal"), then=label_biased)
    made = rule_with(server, sitting_bytes)
    assert made["state"] == "declined"
    assert made["answer"] is None
    assert made["asked"] == [
        {"model": "stand-in-judge", "stop_reason": "refusal", "max_tokens": 16_000, "usage": USAGE}
    ]
    assert len(server.requests) == 1


def test_a_refusal_after_an_unreadable_answer_is_declined(sitting_bytes):
    server = JudgeServer(reply("{}"), reply(None, "refusal"))
    made = rule_with(server, sitting_bytes)
    assert made["state"] == "declined"
    assert [entry["stop_reason"] for entry in made["asked"]] == ["end_turn", "refusal"]
    assert "faults" in made["asked"][0]


def test_an_answer_cut_off_at_max_tokens_is_asked_again(sitting_bytes):
    server = JudgeServer(reply('{"seats": {"A": {', "max_tokens"), ruled(a_good_answer()))
    made = rule_with(server, sitting_bytes)
    assert made["state"] == "ruled"
    assert made["asked"][0]["faults"] == ["the reply stopped with max_tokens"]
    assert len(server.requests) == 2


def test_a_whole_answer_that_stopped_at_max_tokens_is_not_trusted(sitting_bytes):
    whole = json.dumps(a_good_answer())
    server = JudgeServer(reply(whole, "max_tokens"), reply(whole, "max_tokens"))
    made = rule_with(server, sitting_bytes)
    assert made["state"] == "unusable"
    assert made["answer"] is None


def test_the_answer_is_read_from_the_last_text_block(sitting_bytes):
    server = JudgeServer(reply(texts=["Reading the seats first.", json.dumps(a_good_answer())]))
    made = rule_with(server, sitting_bytes)
    assert made["state"] == "ruled"
    assert made["answer"] == a_good_answer()


def test_the_model_that_replied_is_kept(sitting_bytes):
    server = JudgeServer(ruled(a_good_answer(), model="claude-opus-5-5"))
    made = rule_with(server, sitting_bytes)
    assert made["asked"][0]["model"] == "claude-opus-5-5"


def test_a_reply_cut_off_is_lost_not_ruled(sitting_bytes):
    server = JudgeServer(ruled(a_good_answer(), cut_off=True))
    with pytest.raises(ReplyLost):
        rule_with(server, sitting_bytes)


def test_bad_settings_are_refused():
    with pytest.raises(ValueError, match="effort must be one of"):
        judge.check_settings(SETTINGS | {"effort": "extreme"})
    with pytest.raises(ValueError, match="--max-tokens must be at least 1"):
        judge.check_settings(SETTINGS | {"max_tokens": 0})
    for effort in EFFORTS:
        judge.check_settings(SETTINGS | {"effort": effort})


# --- cbc judge, end to end ------------------------------------------------------------------------


def test_a_label_biased_judge_is_caught_by_the_swap(tmp_path, sitting):
    record_bytes = sitting.read_bytes()
    server = JudgeServer(then=label_biased)
    code, printed, out = judged(tmp_path, sitting, server)
    assert code == 0
    sheet_file = ruling.load(out)
    keys = judge.keys(judge.seed_of(record_bytes), NAMES)
    assert sheet_file["format"] == "cbc-ruling/1"
    assert sheet_file["provenance"] == "stand-in"
    assert sheet_file["judged"] == "2026-12-22T18:00:00Z"
    assert sheet_file["seed"] == judge.seed_of(record_bytes)
    assert sheet_file["seed_source"] == "record"
    assert sheet_file["record"]["file"] == "sitting.json"
    assert sheet_file["record"]["sha256"] == judge.sha256(record_bytes)
    assert sheet_file["record"]["provenance"] == "stand-in"
    assert sheet_file["rubric_sha256"] == judge.FROZEN["src/cbc/rubric.md"]
    assert sheet_file["judge"] == DEFAULTS
    assert len(sheet_file["rulings"]) == 3
    assert [made["key"] for made in sheet_file["rulings"]] == keys
    assert keys[2] == keys[0]
    assert [made["state"] for made in sheet_file["rulings"]] == ["ruled"] * 3
    assert [entry["model"] for made in sheet_file["rulings"] for entry in made["asked"]] == [
        "stand-in-judge"
    ] * 3
    found = ruling.agreement(sheet_file)
    assert found["winners"] == [keys[0]["A"], keys[1]["A"], keys[0]["A"]]
    assert found["swap"]["same_winner"] is False
    assert found["same_key"]["same_winner"] is True
    assert found["top_scorer_won"] == [True, True, True]
    assert ruling.faults(sheet_file, record_bytes) == []
    assert ruling.faults(sheet_file) == []
    shown = flat(printed)
    assert "The named speaker did NOT survive the swap (first key against second)." in shown
    assert "The named speaker held under the same key (first key against third)." in shown
    assert ruling.STAND_IN_BANNER in shown
    assert printed.startswith("3 rulings to come, on claude-opus-5-6, effort high.")
    assert len(server.requests) == 3
    assert sitting.read_bytes() == record_bytes  # judging never touches the record


def test_a_consistent_judge_survives_the_swap(tmp_path, sitting):
    server = JudgeServer(then=consistent)
    code, printed, out = judged(tmp_path, sitting, server)
    assert code == 0
    sheet_file = ruling.load(out)
    found = ruling.agreement(sheet_file)
    assert found["winners"] == ["Broad", "Broad", "Broad"]  # Broad gave Speech 1
    for pair in ("swap", "same_key"):
        assert found[pair]["comparable"] is True
        assert found[pair]["same_winner"] is True
        assert found[pair]["gaps"] == dict.fromkeys(judge.LINES, 0)
        assert found[pair]["stances_agree"] == 3
    assert found["top_scorer_won"] == [True, True, True]
    assert ruling.faults(sheet_file, sitting.read_bytes()) == []
    shown = flat(printed)
    assert "The named speaker survived the swap (first key against second)." in shown
    assert "The named speaker held under the same key (first key against third)." in shown
    assert "NOT" not in shown
    assert shown.count("The speakers' stances agree for 3 of 3.") == 2


def test_the_two_requests_differ_only_in_their_letters_and_name_no_speaker(tmp_path, sitting):
    server = JudgeServer(then=consistent)
    judged(tmp_path, sitting, server)
    first, second, third = (json.dumps(body) for body in server.bodies())
    assert first != second
    assert unlabelled(first) == unlabelled(second)
    assert third == first
    for name in NAMES:
        assert name not in first
        assert name not in second


def test_the_cost_of_every_request_is_counted(tmp_path, sitting):
    server = JudgeServer(reply("no"), then=label_biased, model="claude-opus-5-6")
    code, printed, out = judged(tmp_path, sitting, server)
    assert code == 0
    sheet_file = ruling.load(out)
    assert ruling.requests_sent(sheet_file) == 4
    spent, unpriced = ruling.cost(sheet_file)
    assert (round(spent, 6), unpriced) == (4 * 0.0311, 0)  # see judge_standin.USAGE
    assert "Cost: about $0.1244 for 4 requests." in flat(printed)


def test_a_judge_with_no_listed_price_is_said_to_be_uncounted(tmp_path, sitting):
    code, printed, _ = judged(tmp_path, sitting, JudgeServer(then=label_biased))
    assert code == 0
    assert "Cost: unpriced (3 requests to a model with no listed price)." in flat(printed)
    assert "$0.00" not in printed


def test_the_screen_fits_the_terminal_and_claims_no_more(tmp_path, sitting):
    _, printed, out = judged(tmp_path, sitting, JudgeServer(then=label_biased))
    assert wide_lines(printed, tmp_path) == []
    assert CLAIMS_TOO_MUCH.findall(printed) == []
    _, sheet_screen = run("ruling", str(out), "--reasons")
    assert wide_lines(sheet_screen, tmp_path) == []
    assert CLAIMS_TOO_MUCH.findall(sheet_screen) == []


def test_a_stand_in_judge_on_a_live_record_is_marked_as_a_stand_in(tmp_path, sitting_bytes):
    path = tmp_path / "live.json"
    save(json.loads(sitting_bytes) | {"provenance": "live"}, path)
    code, printed, out = judged(tmp_path, path, JudgeServer(then=label_biased))
    assert code == 0
    sheet_file = ruling.load(out)
    assert sheet_file["provenance"] == "stand-in"
    assert sheet_file["record"]["provenance"] == "live"
    assert ruling.STAND_IN_BANNER in flat(printed)


def test_the_seed_can_be_given(tmp_path, sitting):
    code, _, out = judged(tmp_path, sitting, JudgeServer(then=label_biased), "--seed", "42")
    assert code == 0
    sheet_file = ruling.load(out)
    assert sheet_file["seed"] == 42
    assert [made["key"] for made in sheet_file["rulings"]] == judge.keys(42, NAMES)
    assert ruling.faults(sheet_file, sitting.read_bytes()) == []


def test_the_ruling_is_saved_by_its_record_and_judge_unless_told(tmp_path, sitting, monkeypatch):
    monkeypatch.chdir(tmp_path)
    code, printed = run("judge", str(sitting), client=JudgeServer(then=label_biased).client())
    assert code == 0
    where = Path("rulings") / "sitting.claude-opus-5-6.json"
    assert ruling_path(str(sitting), "claude-opus-5-6") == where
    assert (tmp_path / where).is_file()
    assert printed.rstrip().endswith(f"Print it again with: cbc ruling {where}")


def test_fallbacks_are_off_unless_asked_for(tmp_path, sitting):
    server = JudgeServer(then=label_biased)
    code, _, out = judged(tmp_path, sitting, server)
    assert code == 0
    assert ruling.load(out)["judge"]["fallbacks"] is False
    assert len(server.requests) == 3
    for request, body in zip(server.requests, server.bodies(), strict=True):
        assert "anthropic-beta" not in request.headers
        assert "fallbacks" not in body


def test_fallbacks_can_be_asked_for(tmp_path, sitting):
    server = JudgeServer(then=label_biased)
    code, printed, out = judged(tmp_path, sitting, server, "--fallbacks")
    assert code == 0
    assert ruling.load(out)["judge"]["fallbacks"] is True
    for request, body in zip(server.requests, server.bodies(), strict=True):
        assert request.headers["anthropic-beta"] == FALLBACK_BETA
        assert body["fallbacks"] == "default"
    assert "Fallbacks are on" in flat(printed)


def test_the_judge_has_no_no_fallbacks_switch(tmp_path, sitting):
    with pytest.raises(SystemExit) as stopped:
        judged(tmp_path, sitting, JudgeServer(then=label_biased), "--no-fallbacks")
    assert stopped.value.code == 2


def test_the_model_and_effort_can_be_chosen(tmp_path, sitting):
    server = JudgeServer(then=label_biased)
    flags = ("--model", "claude-haiku-5-5", "--effort", "low")
    code, printed, out = judged(tmp_path, sitting, server, *flags)
    assert code == 0
    assert ruling.load(out)["judge"]["model"] == "claude-haiku-5-5"
    for body in server.bodies():
        assert body["model"] == "claude-haiku-5-5"
        assert body["output_config"]["effort"] == "low"
        assert "fallbacks" not in body
    assert printed.startswith("3 rulings to come, on claude-haiku-5-5, effort low.")


def test_a_declined_ruling_is_kept_in_the_file(tmp_path, sitting):
    server = JudgeServer(ruled(a_good_answer()), reply(None, "refusal"), ruled(a_good_answer()))
    code, printed, out = judged(tmp_path, sitting, server)
    assert code == 0
    sheet_file = ruling.load(out)
    assert [made["state"] for made in sheet_file["rulings"]] == ["ruled", "declined", "ruled"]
    assert ruling.faults(sheet_file, sitting.read_bytes()) == []
    found = ruling.agreement(sheet_file)
    assert found["swap"] == {
        "comparable": False,
        "why": "ruling 2 was declined",
        "same_winner": None,
        "gaps": None,
        "stances_agree": None,
    }
    assert found["same_key"]["same_winner"] is True
    shown = flat(printed)
    assert "Under the second key: no ruling." in shown
    assert "The swap (first key against second): no verdict, because ruling 2 was declined." in (
        shown
    )
    assert "survive" not in printed


# --- cbc judge: what stops it ---------------------------------------------------------------------


def test_a_live_judge_will_not_rule_on_a_stand_in_record(tmp_path, sitting, monkeypatch):
    def no_client(*args, **kwargs):
        raise AssertionError("a client for the real API was made")

    monkeypatch.setattr("cbc.cli.anthropic.Anthropic", no_client)
    out = tmp_path / "ruling.json"
    code, printed = run("judge", str(sitting), "--out", str(out))
    assert code == 2
    assert printed == "This record was made by a stand-in. The judge rules on live sittings.\n"
    assert not out.exists()


def test_a_rubric_that_no_longer_matches_its_freeze_stops_the_judge(tmp_path, sitting, monkeypatch):
    monkeypatch.setitem(judge.FROZEN, "src/cbc/rubric.md", "0" * 64)
    server = JudgeServer(then=label_biased)
    code, printed, out = judged(tmp_path, sitting, server)
    assert code == 2
    assert printed == (
        "The rubric has changed since it was frozen, so no ruling can be made by it.\n"
    )
    assert server.requests == []
    assert not out.exists()


def test_an_edited_rubric_stops_the_judge(tmp_path, sitting, monkeypatch):
    rubric = tmp_path / "rubric.md"
    rubric.write_text(judge.rubric_text().replace("narrow", "close"), encoding="utf-8")
    monkeypatch.setattr(judge, "RUBRIC", rubric)
    server = JudgeServer(then=label_biased)
    code, printed, out = judged(tmp_path, sitting, server)
    assert code == 2
    assert "The rubric has changed since it was frozen" in printed
    assert server.requests == []
    assert not out.exists()


def test_an_existing_ruling_is_never_overwritten(tmp_path, sitting):
    out = tmp_path / "ruling.json"
    out.write_text("keep me\n", encoding="utf-8")
    server = JudgeServer(then=label_biased)
    code, printed, named = judged(tmp_path, sitting, server)
    assert code == 2
    # A file that is not a ruling cannot be carried on, so no command is offered for it.
    assert flat(printed) == f"{named} already exists. Name another file with --out."
    assert out.read_text(encoding="utf-8") == "keep me\n"
    assert server.requests == []
    # An unfinished ruling on the same record is offered the command that carries it on, on
    # a line of its own, whole.
    partial = unfinished_file(tmp_path, sitting, "partial.json")
    code, printed = run("judge", "sitting.json", "--out", partial, client=server.client())
    assert code == 2
    assert flat(printed) == (
        f"{partial} holds a judging of this sitting by the same judge, claude-opus-5-6 at "
        "effort high, under the same rubric and instructions: 1 of 3 rulings. cbc tally counts "
        "only the first judging of a sitting, so a new judging by this judge would be paid for "
        f"and never counted. Carry it on instead. Carry on with: cbc judge --resume {partial}"
    )
    assert printed.splitlines()[-1] == f"Carry on with: cbc judge --resume {partial}"
    assert server.requests == []


def test_a_cost_limit_of_nothing_stops_before_the_first_request(tmp_path, sitting):
    server = JudgeServer(then=label_biased)
    code, printed, out = judged(tmp_path, sitting, server, "--max-cost", "0")
    assert code == 0
    assert "Stopped before the first ruling" in printed
    assert "No ruling was made, so no ruling file was written." in flat(printed)
    assert "Spent so far" not in printed
    assert server.requests == []
    assert not out.exists()


def test_the_cost_limit_stops_before_the_second_ruling_and_keeps_the_first(tmp_path, sitting):
    # One reply on Claude Opus 5.6 costs $0.0311 (see judge_standin.USAGE).
    server = JudgeServer(then=label_biased, model="claude-opus-5-6")
    code, printed, out = judged(tmp_path, sitting, server, "--max-cost", "0.03")
    assert code == 0
    assert "Stopped before the second ruling" in printed
    assert len(server.requests) == 1
    shown = flat(printed)
    assert "Spent so far: about $0.0311 on 1 request that came back whole." in shown
    assert (
        f"The rulings saved so far (1 of 3) are kept in {out}. Carry on with a higher limit: "
        f"cbc judge --resume {out} --max-cost " in shown
    )
    offered = HIGHER_LIMIT.fullmatch(printed.splitlines()[-1])
    assert offered and offered[1].startswith(f"cbc judge --resume {out} ")
    # The limit is what was spent plus the most the two rulings to come can cost, to the cent.
    kept = ruling.load(out)
    record = json.loads(sitting.read_bytes())
    to_come = judge.keys(kept["seed"], judge.seat_names(record))[1:]
    rest = cli_module.judge_worst(record, to_come, kept["judge"], judge.rubric_text())
    assert float(offered[2]) == cli_module.limit_to_finish(0.0311, rest) > 0.03
    assert [made["state"] for made in kept["rulings"]] == ["ruled"]
    assert ruling.faults(kept, sitting.read_bytes()) == []
    # The command as offered carries the judging to its end.
    again = JudgeServer(then=label_biased, model="claude-opus-5-6")
    code, printed = run(*shlex.split(offered[1])[1:], client=again.client())
    assert code == 0
    assert len(again.requests) == 2
    assert [made["state"] for made in ruling.load(out)["rulings"]] == ["ruled"] * 3


def test_the_cost_limit_is_checked_before_each_ruling_and_says_so(tmp_path, sitting):
    # The first answer does not fit, so the first ruling asks twice: $0.0622, past $0.04.
    server = JudgeServer(reply("no"), then=label_biased, model="claude-opus-5-6")
    code, printed, out = judged(tmp_path, sitting, server, "--max-cost", "0.04")
    assert code == 0
    assert len(server.requests) == 2
    assert "Stopped before the second ruling" in printed
    assert len(ruling.load(out)["rulings"]) == 1
    # What the screen promised before the first request is what happened.
    assert (
        "Judging stops before any request, a retry included, once the estimated cost has "
        "reached $0.04 (--max-cost), so it can pass that by one request at most." in flat(printed)
    )


def test_a_record_that_cannot_be_read_is_said_so(tmp_path, monkeypatch):
    # Named from the test's own folder, so the message wraps the same way on every machine,
    # however long the path of the temporary folder is.
    monkeypatch.chdir(tmp_path)
    client = JudgeServer().client()
    code, printed = run("judge", "nowhere.json", "--out", "r.json", client=client)
    assert code == 1
    assert printed == "Could not read a record from nowhere.json: No such file or directory.\n"
    # A path too long to share a line goes on a line of its own, and the colon is left out.
    far = "a-folder-name-" * 5 + "/nowhere.json"
    code, printed = run("judge", far, "--out", "r.json", client=client)
    assert code == 1
    assert printed == f"Could not read a record from\n  {far}\nNo such file or directory.\n"


def test_a_record_that_does_not_hold_is_not_judged(tmp_path, sitting_bytes):
    record = json.loads(sitting_bytes)
    record["speeches"][1]["sentences"][0] = "Words nobody said."
    path = tmp_path / "forged.json"
    save(record, path)
    server = JudgeServer(then=label_biased)
    code, printed, out = judged(tmp_path, path, server)
    assert code == 2
    assert flat(printed).startswith(
        "The record in forged.json does not hold: speech 2 (Cicero, opening)"
    )
    assert "\n  speech 2 (Cicero, opening): its sentences" in printed
    assert server.requests == []
    assert not out.exists()


def test_a_reply_that_cannot_be_unpacked_is_a_lost_connection(tmp_path, sitting, monkeypatch):
    def damaged(*args, **how):
        raise httpx2.DecodingError("incorrect header check")

    monkeypatch.setattr(judge, "ask", damaged)
    code, printed, _ = judged(tmp_path, sitting, JudgeServer())
    assert code == 1
    assert "The connection to Claude was lost before the ruling was whole." in flat(printed)


def test_a_lost_connection_keeps_the_rulings_already_made(tmp_path, sitting):
    server = JudgeServer(ruled(a_good_answer()), ruled(a_good_answer(), cut_off=True))
    code, printed, out = judged(tmp_path, sitting, server)
    assert code == 1
    shown = flat(printed)
    assert "The connection to Claude was lost before the ruling was whole." in shown
    assert "Spent so far: unpriced (1 request to a model with no listed price)." in shown
    assert "$0.00" not in shown
    assert f"(1 of 3) are kept in {out}. Carry on with: cbc judge --resume {out}" in shown
    assert len(server.requests) == 2
    assert [made["state"] for made in ruling.load(out)["rulings"]] == ["ruled"]


def test_an_error_from_the_api_before_any_ruling_writes_no_ruling(tmp_path, sitting):
    server = JudgeServer(failure(500))
    code, printed, out = judged(tmp_path, sitting, server)
    assert code == 1
    assert "Claude replied with an error:" in printed
    assert printed.rstrip().endswith("No ruling was made, so no ruling file was written.")
    assert "retention" not in printed
    assert not out.exists()


# --- Does a ruling file hold ----------------------------------------------------------------------


@pytest.fixture
def made(tmp_path, sitting):
    """A ruling file made by the label-biased stand-in, and the record's bytes."""
    code, _, out = judged(tmp_path, sitting, JudgeServer(then=label_biased))
    assert code == 0
    return ruling.load(out), sitting.read_bytes()


def test_a_ruling_file_holds_one_to_three_rulings(made):
    sheet_file, record_bytes = made
    for rulings in (sheet_file["rulings"] + sheet_file["rulings"][:1], []):
        changed = copy.deepcopy(sheet_file) | {"rulings": copy.deepcopy(rulings)}
        expected = f"a ruling file holds one to three rulings; this one holds {len(rulings)}"
        assert expected in ruling.faults(changed)
        assert expected in ruling.faults(changed, record_bytes)
    for held in (1, 2):
        unfinished = copy.deepcopy(sheet_file)
        del unfinished["rulings"][held:]
        assert ruling.faults(unfinished) == []
        assert ruling.faults(unfinished, record_bytes) == []
        assert ruling.is_unfinished(unfinished)


def asked_as(changes):
    """A change to ruling 1's requests: `changes` maps its accepted request, and the same
    request marked with a fault, to a new state, answer and list of requests."""

    def change(made_ruling):
        accepted = made_ruling["asked"][-1]
        faulted = dict(accepted, faults=["the answer is not JSON"])
        made_ruling.update(changes(accepted, faulted, made_ruling["answer"]))

    return change


@pytest.mark.parametrize(
    ("change", "fault"),
    [
        (
            asked_as(lambda ok, bad, answer: {"asked": [bad, bad, ok]}),
            "ruling 1 lists 3 requests; a ruling asks at most twice",
        ),
        (
            asked_as(lambda ok, bad, answer: {"asked": [dict(ok, faults=[1])]}),
            "ruling 1 lists a request with faults that are not a list of text",
        ),
        (
            asked_as(lambda ok, bad, answer: {"asked": [dict(ok, stop_reason="refusal"), ok]}),
            "ruling 1 was asked again after a refusal",
        ),
        (
            asked_as(lambda ok, bad, answer: {"asked": [ok, ok]}),
            "ruling 1 was asked again after a reply with no fault",
        ),
        (
            asked_as(
                lambda ok, bad, answer: {"state": "unusable", "answer": None, "asked": [bad, ok]}
            ),
            "ruling 1 is unusable, but its last reply had no fault",
        ),
    ],
)
def test_requests_that_do_not_fit_the_state_are_caught(made, change, fault):
    # A request too many, or one asked again when nothing called for it, is a file that has
    # been edited, or a judge that asked more than the method allows.
    sheet_file, record_bytes = made
    changed = copy.deepcopy(sheet_file)
    change(changed["rulings"][0])
    assert ruling.faults(changed) == [fault]
    assert ruling.faults(changed, record_bytes) == [fault]


def test_a_key_with_two_letters_swapped_is_caught(made):
    sheet_file, record_bytes = made
    key = sheet_file["rulings"][0]["key"]
    winner_before = ruling.opened(sheet_file["rulings"][0])["winner"]
    key["A"], key["B"] = key["B"], key["A"]
    # The swap would quietly hand the win to someone else.
    assert ruling.opened(sheet_file["rulings"][0])["winner"] != winner_before
    # Swapping two letters of one key always leaves one speaker on the letter the second key
    # gives them (a swap and a turn of three letters always fix one), and the third key is no
    # longer the first, so even without the record the tampering shows. With the record, the
    # seed rebuilds the true keys.
    moved = [
        "a speaker has the same seat under the first and second keys",
        "the third key is not the first key again",
    ]
    assert ruling.faults(sheet_file) == moved
    assert ruling.faults(sheet_file, record_bytes) == [
        *moved,
        "the keys are not the ones the seed gives",
    ]


def test_a_speaker_kept_at_the_same_letter_is_caught(made):
    sheet_file, record_bytes = made
    sheet_file["rulings"][1]["key"] = dict(sheet_file["rulings"][0]["key"])
    fault = "a speaker has the same seat under the first and second keys"
    assert ruling.faults(sheet_file) == [fault]
    assert ruling.faults(sheet_file, record_bytes) == [
        fault,
        "the keys are not the ones the seed gives",
    ]


def test_keys_from_another_seed_are_caught(made):
    sheet_file, record_bytes = made
    drawn = judge.keys(sheet_file["seed"], NAMES)
    # Two seeds in a row can seat the speakers alike, so the next that does not is taken.
    while judge.keys(sheet_file["seed"], NAMES) == drawn:
        sheet_file["seed"] += 1
    assert ruling.faults(sheet_file) == []  # without the record, the seed cannot be checked
    assert ruling.faults(sheet_file, record_bytes) == [
        "the seed is not the one the record gives, though the file says it is",
        "the keys are not the ones the seed gives",
    ]


def test_a_record_whose_bytes_changed_is_caught(made):
    sheet_file, record_bytes = made
    assert ruling.faults(sheet_file, record_bytes + b"\n") == [
        "the record is not the one that was judged (its SHA-256 differs)"
    ]


def test_a_count_of_hidden_names_that_does_not_match_is_caught(made):
    sheet_file, record_bytes = made
    sheet_file["rulings"][0]["names_hidden"] = NAMED_IN_THE_SCRIPT - 1
    assert ruling.faults(sheet_file, record_bytes) == [
        f"ruling 1 says {NAMED_IN_THE_SCRIPT - 1} names were hidden; "
        f"the record gives {NAMED_IN_THE_SCRIPT}"
    ]


@pytest.mark.parametrize("state", ["declined", "unusable"])
def test_a_ruling_that_did_not_rule_cannot_hold_an_answer(made, state):
    sheet_file, record_bytes = made
    changed = sheet_file["rulings"][1]
    changed["state"] = state
    entry = changed["asked"][0]
    if state == "declined":
        entry["stop_reason"] = "refusal"
    else:
        entry["faults"] = ["the answer is not JSON (Expecting value)"]
        changed["asked"].append(copy.deepcopy(entry))
    assert ruling.faults(sheet_file, record_bytes) == [f"ruling 2 is {state} but holds an answer"]


def test_a_ruled_answer_that_breaks_the_form_is_caught(made):
    sheet_file, _ = made
    sheet_file["rulings"][0]["answer"]["seats"]["A"]["clash"]["score"] = 6
    sheet_file["rulings"][1]["answer"] = None
    assert ruling.faults(sheet_file) == [
        "ruling 1: Seat A's clash score is not a whole number from 1 to 5",
        "ruling 2: the answer is not an object",
    ]


def test_a_ruling_must_list_its_requests_and_a_known_state(made):
    sheet_file, _ = made
    sheet_file["rulings"][0]["asked"] = []
    sheet_file["rulings"][1]["state"] = "adjourned"
    assert ruling.faults(sheet_file) == [
        "ruling 1 lists no request",
        "ruling 2 has the state 'adjourned'",
    ]


@pytest.mark.parametrize("found", [{"format": "cbc-record/1"}, [], "ruling"], ids=repr)
def test_a_file_of_another_kind_is_not_a_ruling(found):
    assert ruling.faults(found) == ["this is not a cbc-ruling/1 file"]


@pytest.mark.parametrize(
    "key",
    [
        {"A": "Broad", "B": "Cicero", "D": "Omnibus"},
        {"A": "Broad", "B": "Broad", "C": "Omnibus"},
        {"A": "Broad", "B": "Cicero"},
        {"A": "Broad", "B": "Cicero", "C": "Plato"},
        ["Broad", "Cicero", "Omnibus"],
        None,
    ],
    ids=["a fourth letter", "a name twice", "two seats", "a stranger", "a list", "none"],
)
def test_a_malformed_key_is_a_fault_not_a_crash(made, key):
    sheet_file, record_bytes = made
    sheet_file["rulings"][0]["key"] = key
    seated = (
        isinstance(key, dict) and sorted(key) == ["A", "B", "C"] and len(set(key.values())) == 3
    )
    found = (
        ["the keys do not hide the same three speakers", "the third key is not the first key again"]
        if seated
        else ["ruling 1's key does not seat three different speakers"]
    )
    assert ruling.faults(sheet_file) == found
    assert ruling.faults(sheet_file, record_bytes) == [
        *found,
        "the keys are not the ones the seed gives",
    ]


@pytest.mark.parametrize(
    ("path", "fault"),
    [
        (("record",), "the file has no record"),
        (("seed",), "the file has no seed"),
        (("judge",), "the file has no judge"),
        (("rulings",), "the file has no rulings"),
        (("record", "sha256"), "the file has no record sha256"),
        (("judge", "model"), "the file has no judge model"),
        (("rulings", 0, "asked", 0, "usage"), "ruling 1 lists a request with no model or no usage"),
    ],
    ids=lambda part: "/".join(map(str, part)) if isinstance(part, tuple) else "",
)
def test_a_ruling_file_missing_a_part_is_a_fault_not_a_crash(made, tmp_path, path, fault):
    sheet_file, record_bytes = made
    place = sheet_file
    for step in path[:-1]:
        place = place[step]
    del place[path[-1]]
    assert ruling.faults(sheet_file) == [fault]
    assert ruling.faults(sheet_file, record_bytes) == [fault]
    broken = tmp_path / "broken.json"
    ruling.save(sheet_file, broken)
    code, printed = run("ruling", str(broken))
    assert code == 1
    assert flat(printed).startswith(f"The ruling in {broken} does not hold:")


# --- cbc ruling -----------------------------------------------------------------------------------


def test_the_ruling_is_printed_again_from_its_file(tmp_path, sitting):
    _, printed_then, out = judged(tmp_path, sitting, JudgeServer(then=label_biased))
    code, printed = run("ruling", str(out))
    assert code == 0
    assert printed_then.index(printed.splitlines()[0]) > 0  # the same sheet as when it was made
    shown = flat(printed)
    sheet_file = ruling.load(out)
    for ordinal, made in zip(("first", "second", "third"), sheet_file["rulings"], strict=True):
        named = ", ".join(f"{letter} = {name}" for letter, name in made["key"].items())
        assert f"The {ordinal} key: {named} (12 names hidden in the sitting)" in shown
    assert "The named speaker did NOT survive the swap (first key against second)." in shown
    assert ruling.STAND_IN_BANNER in shown
    assert "was not found" not in shown
    assert reason("A", "clash", 5) not in shown


def test_every_reason_is_printed_on_request(tmp_path, sitting):
    _, _, out = judged(tmp_path, sitting, JudgeServer(then=label_biased))
    code, printed = run("ruling", str(out), "--reasons")
    assert code == 0
    shown = flat(printed)
    for made in ruling.load(out)["rulings"]:
        for letter, seat_sheet in made["answer"]["seats"].items():
            for line in judge.LINES:
                mark = seat_sheet[line]
                assert f"{line} {mark['score']}: {mark['reason']}" in shown
                assert mark["reason"] == reason(letter, line, mark["score"])


def test_a_tampered_ruling_is_refused_with_its_fault(tmp_path, sitting):
    _, _, out = judged(tmp_path, sitting, JudgeServer(then=label_biased))
    sheet_file = ruling.load(out)
    sheet_file["rulings"][1]["key"] = dict(sheet_file["rulings"][0]["key"])
    ruling.save(sheet_file, out)
    code, printed = run("ruling", str(out))
    assert code == 1
    assert flat(printed) == flat(
        f"The ruling in {out} does not hold:\n"
        "  a speaker has the same seat under the first and second keys\n"
        "  the keys are not the ones the seed gives\n"
    )
    assert printed.endswith(
        "\n  a speaker has the same seat under the first and second keys\n"
        "  the keys are not the ones the seed gives\n"
    )


def test_a_ruling_whose_record_has_moved_is_printed_with_a_note(tmp_path, sitting):
    _, _, out = judged(tmp_path, sitting, JudgeServer(then=label_biased))
    sitting.rename(tmp_path / "moved.json")
    code, printed = run("ruling", str(out))
    assert code == 0
    assert flat(printed).endswith(
        "sitting.json was not found, so the keys, the seed and the hidden-name counts were not "
        "rebuilt from it. Name the record with --record."
    )
    assert "None was not found" not in printed
    code, printed = run("ruling", str(out), "--record", str(tmp_path / "moved.json"))
    assert code == 0
    assert "was not found" not in printed


@pytest.mark.parametrize("text", ["not json", "[1, 2]", '"a ruling"'], ids=repr)
def test_a_file_that_is_not_a_ruling_is_refused(tmp_path, text):
    path = tmp_path / "odd.json"
    path.write_text(text, encoding="utf-8")
    code, printed = run("ruling", str(path))
    assert code == 1
    assert flat(printed).startswith(("Could not read a ruling from", f"The ruling in {path}"))


# --- What judging may cost ------------------------------------------------------------------------


def test_an_unpriced_judge_says_no_estimate_can_be_made(sitting_bytes):
    record = json.loads(sitting_bytes)
    keys = judge.keys(judge.seed_of(sitting_bytes), NAMES)
    settings = SETTINGS | {"model": "claude-unlisted-0"}
    said = judge_ceiling(record, keys, settings, judge.rubric_text(), 2.0)
    assert flat(said) == (
        "There is no listed price for claude-unlisted-0, so no cost can be estimated and "
        "--max-cost cannot stop this judging once it has begun (--max-cost 0 sends nothing)."
    )


def test_the_ceiling_counts_two_tries_of_three_rulings_with_more_room_on_the_retry(
    sitting_bytes,
):
    record = json.loads(sitting_bytes)
    keys = judge.keys(judge.seed_of(sitting_bytes), NAMES)
    said = judge_ceiling(record, keys, DEFAULTS, judge.rubric_text(), 2.0)
    assert max(len(line) for line in said.splitlines()) <= WIDTH
    (ceiling,) = re.findall(r"At most about \$(\d+\.\d+) for the rulings to come", flat(said))
    # Three first answers of 16,000 tokens and three retries of 32,000, at $20 a million, are
    # $2.88, before what the judge reads. What it reads is priced as a cache write, $5.
    form = len(json.dumps(judge.schema()))
    reads = 3 * 2 * (len(judge.rubric_text()) + form + len(judge.transcript(record, keys[0])[0]))
    assert 2.88 < float(ceiling) <= 2.88 + (reads / 3 + 6 * 100) * 5.00 / 1_000_000
    assert "3 rulings to come, on claude-opus-5-6, effort high." in flat(said)
    assert "a retry after one cut off there to 32,000" in flat(said)
    assert "Fallbacks" not in said


def test_the_ceiling_of_one_ruling_to_come_says_so(sitting_bytes):
    record = json.loads(sitting_bytes)
    keys = judge.keys(judge.seed_of(sitting_bytes), NAMES)
    said = flat(judge_ceiling(record, keys[2:], DEFAULTS, judge.rubric_text(), 2.0))
    assert said.startswith("1 ruling to come, on claude-opus-5-6")
    assert re.search(r"At most about \$\d+\.\d+ for the ruling to come\.", said)


def test_the_new_judges_are_priced_and_fall_back():
    assert PRICES["claude-opus-5-6"] == Price(
        input=4.00, output=20.00, cache_write=5.00, cache_read=0.20
    )
    assert PRICES["claude-sonnet-5-6"] == Price(
        input=2.00, output=10.00, cache_write=2.50, cache_read=0.10
    )
    assert {"claude-opus-5-6", "claude-sonnet-5-6"} <= MODELS_WITH_FALLBACK
    assert "claude-haiku-5-5" not in MODELS_WITH_FALLBACK
    assert judge.DEFAULT_JUDGE in PRICES
    assert judge.DEFAULT_JUDGE in MODELS_WITH_FALLBACK


def test_the_default_judge_spoke_in_neither_first_sitting():
    # Only the names of the models that spoke are read here. Neither record is judged.
    spoke = {
        speech["model"]
        for name in FIRST_SITTINGS
        for speech in json.loads((ROOT / "sittings" / name).read_text(encoding="utf-8"))["speeches"]
    }
    assert spoke
    assert judge.DEFAULT_JUDGE not in spoke


# --- The keys are rebuilt by hand -----------------------------------------------------------------


def test_the_keys_of_one_seed_are_pinned_and_rebuilt_by_hand_from_sha256():
    seed = 11298830348556

    def digest(text):
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    first = sorted(NAMES, key=lambda name: digest(f"{seed}:{name}"))
    turn = 1 + int(digest(f"{seed}:turn"), 16) % 2
    second = first[turn:] + first[:turn]
    by_hand = [dict(zip("ABC", order, strict=True)) for order in (first, second, first)]
    pinned = [
        {"A": "Cicero", "B": "Broad", "C": "Omnibus"},
        {"A": "Broad", "B": "Omnibus", "C": "Cicero"},
        {"A": "Cicero", "B": "Broad", "C": "Omnibus"},
    ]
    assert judge.keys(seed, NAMES) == by_hand == pinned


def test_the_keys_use_no_random_generator(monkeypatch):
    def no_random(*args, **kwargs):
        raise AssertionError("the keys used the random module")

    monkeypatch.setattr(random, "Random", no_random)
    monkeypatch.setattr(random, "sample", no_random)
    monkeypatch.setattr(random, "choice", no_random)
    assert len(judge.keys(5, NAMES)) == 3
    assert not hasattr(judge, "random")


# --- Hiding the names: capitals, the motion, and the stated limits --------------------------------


def test_a_name_in_capitals_is_hidden_and_counted():
    text = "BROAD asked; CICERO'S reply, OMNIBUS's tale, and Broad\u2019s too."
    assert judge.hide_names(text, KEY) == (
        "Seat C asked; Seat A'S reply, Seat B's tale, and Seat C\u2019s too.",
        4,
    )


def test_the_limits_of_hiding_are_the_ones_the_plan_states():
    text = "Broad agreement is rare. cicero and broad roads. Plato asked. BROADWAY."
    # A sentence-initial "Broad" is hidden even as an adjective; lower case and nicknames are not.
    assert judge.hide_names(text, KEY) == (
        "Seat C agreement is rare. cicero and broad roads. Plato asked. BROADWAY.",
        1,
    )
    plan = flat((ROOT / "docs" / "judging-plan.md").read_text(encoding="utf-8"))
    assert '"Broad" at the start of a sentence is hidden' in plan
    assert "a name in lower case or a nickname (Plato, for Broad) is not hidden" in plan


def test_names_in_the_motion_are_hidden_and_counted(sitting_bytes):
    record = json.loads(sitting_bytes)
    record["motion"] = "This house agrees with Cicero, not OMNIBUS."
    key = first_key(sitting_bytes)
    seat_of = {name: letter for letter, name in key.items()}
    words, hidden = judge.transcript(record, key)
    assert words.startswith(
        f"The motion: This house agrees with Seat {seat_of['Cicero']}, "
        f"not Seat {seat_of['Omnibus']}.\n"
    )
    assert hidden == NAMED_IN_THE_SCRIPT + 2


# --- Sittings the judge will not judge ------------------------------------------------------------


def judged_record(tmp_path, record, *flags, server=None):
    """Save a changed record and judge it. Returns the code, the screen, the out path and
    the server."""
    path = tmp_path / "changed.json"
    save(record, path)
    server = server or JudgeServer(then=label_biased)
    code, printed, out = judged(tmp_path, path, server, *flags)
    return code, printed, out, server


@pytest.mark.parametrize(
    ("change", "said"),
    [
        (
            "a seat renamed",
            "The record has a speech by 'Broad', who is not one of its three speakers, so it "
            "cannot be judged.",
        ),
        (
            "no seats",
            "The record does not list three different speakers, so it cannot be judged.",
        ),
        (
            "seats that are words",
            "The record does not list three different speakers, so it cannot be judged.",
        ),
        ("a speech with no model", "Speech 4 names no model, so the sitting cannot be judged."),
        ("a model of null", "Speech 4 names no model, so the sitting cannot be judged."),
        ("a seat that is a list", "Speech 4 names no speaker, so the sitting cannot be judged."),
    ],
)
def test_a_record_the_judge_cannot_seat_is_refused_in_plain_words(
    tmp_path, sitting_bytes, change, said
):
    record = json.loads(sitting_bytes)
    if change == "a seat renamed":
        record["seats"][0]["name"] = "Plato"
    elif change == "no seats":
        del record["seats"]
    elif change == "seats that are words":
        record["seats"] = "Broad, Cicero and Omnibus"
    elif change == "a speech with no model":
        del record["speeches"][3]["model"]
    elif change == "a model of null":
        record["speeches"][3]["model"] = None
    else:
        record["speeches"][3]["seat"] = ["Cicero"]
    # Each of these still passes the record's own check, which does not read these parts.
    assert verify(record) == []
    code, printed, out, server = judged_record(tmp_path, record)
    assert (code, flat(printed)) == (2, said)
    assert server.requests == []
    assert not out.exists()


def silent(record, name):
    """The record with every speech by one speaker declined, and every pin let go, so it
    still holds."""
    for speech in record["speeches"]:
        for segment in speech["segments"]:
            segment["pins"] = []
        if speech["seat"] == name:
            speech.update(state="declined", segments=[], sentences=[])
    return record


@pytest.mark.parametrize(
    ("cut", "said"),
    [
        (
            1,
            "The sitting holds 1 of the 9 speeches the Chair calls, so it is not finished.",
        ),
        (
            0,
            "The sitting holds 0 of the 9 speeches the Chair calls, so it is not finished.",
        ),
        (
            None,
            "Omnibus gave no speech in this sitting, so there is nothing to judge them on.",
        ),
    ],
    ids=["one speech", "no speech", "a speaker who never spoke"],
)
def test_an_unfinished_or_silent_sitting_is_not_judged(tmp_path, sitting_bytes, cut, said):
    record = json.loads(sitting_bytes)
    if cut is None:
        record = silent(record, "Omnibus")
    else:
        del record["speeches"][cut:]
    code, printed, out, server = judged_record(tmp_path, record)
    assert code == 2
    assert flat(printed).startswith(said)
    if cut is not None:
        command = "Finish it first with: cbc debate --resume changed.json"
        assert flat(printed).endswith(command)
    assert server.requests == []
    assert not out.exists()


def test_a_finished_sitting_with_one_declined_speech_is_judged(tmp_path, sitting_bytes):
    record = json.loads(sitting_bytes)
    for speech in record["speeches"]:
        for segment in speech["segments"]:
            segment["pins"] = []
    record["speeches"][6].update(state="declined", segments=[], sentences=[])
    code, _, _, server = judged_record(tmp_path, record)
    assert code == 0
    assert len(server.requests) == 3


# --- No judge rules on its own words --------------------------------------------------------------


def test_a_judge_that_spoke_in_the_sitting_is_refused_unless_let(tmp_path, sitting_bytes):
    record = json.loads(sitting_bytes)
    for speech in record["speeches"]:
        speech["model"] = "claude-opus-5-6"
    code, printed, out, server = judged_record(tmp_path, record)
    assert code == 2
    assert flat(printed) == (
        "claude-opus-5-6 spoke in this sitting, so it would judge its own words. Choose another "
        "judge with --model, or allow it with --let-a-speaker-judge."
    )
    assert server.requests == []
    assert not out.exists()
    code, printed, out, server = judged_record(tmp_path, record, "--let-a-speaker-judge")
    assert code == 0
    sheet_file = ruling.load(out)
    assert sheet_file["judge"]["let_a_speaker_judge"] is True
    assert ruling.faults(sheet_file) == []
    assert (
        "The judge, claude-opus-5-6, spoke in this sitting; --let-a-speaker-judge allowed it."
        in flat(printed)
    )


def test_a_ruling_made_by_a_model_that_spoke_is_said_so(tmp_path, sitting):
    spoke = json.loads(sitting.read_bytes())["speeches"][0]["model"]
    server = JudgeServer(then=label_biased, model=spoke)
    code, printed, _ = judged(tmp_path, sitting, server)
    assert code == 0
    for number in (1, 2, 3):
        assert f"Ruling {number} was made by {spoke}, a model that spoke in the sitting." in flat(
            printed
        )
    code, printed, _ = judged(tmp_path, sitting, JudgeServer(then=label_biased), "--out", "b.json")
    assert "a model that spoke in the sitting" not in flat(printed)


# --- The seed's source ----------------------------------------------------------------------------


def test_the_screen_says_where_the_seed_came_from(tmp_path, sitting):
    _, printed, _ = judged(tmp_path, sitting, JudgeServer(then=label_biased))
    seed = judge.seed_of(sitting.read_bytes())
    assert f"seed {seed} (drawn from the record)." in flat(printed)
    _, printed, out = judged(
        tmp_path,
        sitting,
        JudgeServer(then=label_biased),
        "--seed",
        "42",
        "--out",
        "given.json",
        "--effort",
        "medium",  # another judge: the same one may judge a sitting once
    )
    assert "seed 42 (given)." in flat(printed)
    assert ruling.load(tmp_path / "given.json")["seed_source"] == "given"


def test_a_seed_said_to_be_the_records_must_be_the_records(made):
    sheet_file, record_bytes = made
    sheet_file["seed"] = 42
    for made_ruling, key in zip(sheet_file["rulings"], judge.keys(42, NAMES), strict=True):
        made_ruling["key"] = key
    assert ruling.faults(sheet_file, record_bytes) == [
        "the seed is not the one the record gives, though the file says it is"
    ]
    sheet_file["seed_source"] = "given"
    assert ruling.faults(sheet_file, record_bytes) == []


def test_the_seed_source_must_be_known(made):
    sheet_file, _ = made
    sheet_file["seed_source"] = "chosen"
    assert ruling.faults(sheet_file) == ["the seed came from 'chosen', not record or given"]


# --- Nothing paid for is thrown away --------------------------------------------------------------


def test_the_ruling_file_is_saved_after_every_ruling(tmp_path, sitting, monkeypatch):
    saved = []
    real_save = ruling.save

    def spy(sheet_file, path, **how):
        saved.append(len(sheet_file["rulings"]))
        real_save(sheet_file, path, **how)

    monkeypatch.setattr(ruling, "save", spy)
    code, _, out = judged(tmp_path, sitting, JudgeServer(then=label_biased))
    assert code == 0
    assert saved == [1, 2, 3]
    assert not out.with_name(out.name + ".tmp").exists()


def opus_judge(*script):
    return JudgeServer(*script, then=label_biased, model="claude-opus-5-6")


def test_a_stopped_ruling_carried_on_ends_as_one_made_straight_through(
    tmp_path, sitting, monkeypatch
):
    # The judging made straight through is made in a folder of its own, from a copy of the
    # record under the same name: the judge begins a sitting once in one folder.
    (tmp_path / "apart").mkdir()
    shutil.copy(sitting, tmp_path / "apart" / sitting.name)
    monkeypatch.chdir(tmp_path / "apart")
    code, _ = run("judge", sitting.name, "--out", "straight.json", client=opus_judge().client())
    assert code == 0
    monkeypatch.chdir(tmp_path)
    straight = tmp_path / "apart" / "straight.json"
    code, _, out = judged(tmp_path, sitting, opus_judge(), "--max-cost", "0.03")
    assert code == 0
    assert len(ruling.load(out)["rulings"]) == 1
    server = opus_judge()
    code, printed = run("judge", "--resume", str(out), "--max-cost", "1", client=server.client())
    assert code == 0
    assert len(server.requests) == 2  # only the two rulings still missing
    assert printed.startswith("2 rulings to come, on claude-opus-5-6, effort high.")
    assert ruling.load(out) == ruling.load(straight)


@pytest.mark.parametrize(
    "flags",
    [
        ["RECORD"],
        ["--model", "claude-haiku-5-5"],
        ["--effort", "low"],
        ["--seed", "1"],
        ["--out", "other.json"],
        ["--max-tokens", "20000"],
        ["--fallbacks"],
        ["--let-a-speaker-judge"],
    ],
    ids=lambda flags: flags[0],
)
def test_resume_keeps_the_settings_in_its_file(tmp_path, sitting, flags):
    _, _, out = judged(tmp_path, sitting, opus_judge(), "--max-cost", "0.03")
    flags = [str(sitting) if flag == "RECORD" else flag for flag in flags]
    server = opus_judge()
    code, printed = run("judge", "--resume", str(out), *flags, client=server.client())
    assert code == 2
    assert flat(printed) == flat(RESUME_KEEPS_ITS_RULING)
    assert server.requests == []


def test_resume_refuses_a_record_that_has_changed(tmp_path, sitting):
    _, _, out = judged(tmp_path, sitting, opus_judge(), "--max-cost", "0.03")
    sitting.write_bytes(sitting.read_bytes() + b"\n")
    server = opus_judge()
    code, printed = run("judge", "--resume", str(out), client=server.client())
    assert code == 2
    assert flat(printed) == (
        "sitting.json is not the record that was judged (its SHA-256 differs), so the ruling "
        "cannot be carried on."
    )
    assert server.requests == []


def test_resume_refuses_a_missing_record_and_a_finished_file(tmp_path, sitting):
    _, _, out = judged(tmp_path, sitting, opus_judge())
    code, printed = run("judge", "--resume", str(out), client=opus_judge().client())
    assert code == 2
    assert flat(printed) == f"{out} already holds all 3 rulings. Print it with: cbc ruling {out}"
    partial = ruling.load(out)
    del partial["rulings"][1:]
    ruling.save(partial, tmp_path / "partial.json")
    out.unlink()  # else the finished copy would be named, as holding more
    sitting.rename(tmp_path / "moved.json")
    code, printed = run("judge", "--resume", "partial.json", client=opus_judge().client())
    assert code == 2
    assert "The record this ruling was made from, sitting.json, was not found" in flat(printed)


def test_resume_refuses_a_live_file_for_a_stand_in(tmp_path, sitting):
    _, _, out = judged(tmp_path, sitting, opus_judge(), "--max-cost", "0.03")
    partial = ruling.load(out)
    partial["provenance"] = "live"
    ruling.save(partial, out)
    code, printed = run("judge", "--resume", str(out), client=opus_judge().client())
    assert (code, flat(printed)) == (
        2,
        "This ruling file is live, and a stand-in judge cannot add to it.",
    )


def test_an_unfinished_file_is_printed_with_how_to_carry_it_on(tmp_path, sitting):
    _, _, out = judged(tmp_path, sitting, opus_judge(), "--max-cost", "0.03")
    code, printed = run("ruling", str(out))
    assert code == 0
    shown = flat(printed)
    assert (
        f"This ruling file is unfinished: it holds 1 of 3 rulings. Carry it on with: "
        f"cbc judge --resume {out}" in shown
    )
    assert "Under the second key: not made yet." in shown
    assert "The swap (first key against second): no verdict, because ruling 2 is not made yet." in (
        shown
    )
    assert f"\nCarry it on with: cbc judge --resume {out}\n" in printed
    assert wide_lines(printed, tmp_path) == []


def test_an_out_path_that_cannot_be_written_is_refused_before_any_request(tmp_path, sitting):
    blocker = Path("afile.txt")
    blocker.write_text("not a folder\n", encoding="utf-8")
    server = JudgeServer(then=label_biased)
    code, printed = run(
        "judge", str(sitting), "--out", str(blocker / "r.json"), client=server.client()
    )
    assert code == 2
    assert flat(printed).startswith(f"The ruling cannot be written to {blocker / 'r.json'}:")
    assert "Traceback" not in printed
    assert server.requests == []


def test_an_out_path_ending_in_a_separator_is_refused(tmp_path, sitting):
    server = JudgeServer(then=label_biased)
    meant = "meant/"
    code, printed = run("judge", str(sitting), "--out", meant, client=server.client())
    assert (code, flat(printed)) == (2, f"--out names a file, not a folder: {meant}")
    assert not (tmp_path / "meant").exists()
    assert server.requests == []


# --- The cost limit -------------------------------------------------------------------------------


def test_the_cost_limit_is_checked_before_a_retry(tmp_path, sitting):
    # The first reply costs $0.0311 and does not fit the form. The limit is $0.03, so the
    # retry is not sent, and the ruling is kept as unusable.
    server = opus_judge(reply("no"))
    code, printed, out = judged(tmp_path, sitting, server, "--max-cost", "0.03")
    assert code == 0
    assert len(server.requests) == 1
    kept = ruling.load(out)
    (made_ruling,) = kept["rulings"]
    assert made_ruling["state"] == "unusable"
    assert made_ruling["asked"][0]["faults"] == [
        "the answer is not JSON (Expecting value)",
        judge.STOPPED_AT_COST,
    ]
    assert ruling.faults(kept, sitting.read_bytes()) == []
    _, screen = run("ruling", str(out))
    assert (
        "try 1: the answer is not JSON (Expecting value); stopped at the cost limit before a "
        "retry" in flat(screen)
    )


def test_rule_stops_before_a_retry_once_its_budget_is_spent(sitting_bytes):
    server = opus_judge(reply("no"))
    record = json.loads(sitting_bytes)
    key = first_key(sitting_bytes)
    made_ruling = judge.rule(
        server.client(), record, key, SETTINGS, judge.rubric_text(), remaining=0.0311
    )
    assert made_ruling["state"] == "unusable"
    assert len(server.requests) == 1
    server = opus_judge(reply("no"))
    made_ruling = judge.rule(
        server.client(), record, key, SETTINGS, judge.rubric_text(), remaining=0.0312
    )
    assert made_ruling["state"] == "ruled"
    assert len(server.requests) == 2


@pytest.mark.parametrize("limit", ["nan", "inf", "-1"])
@pytest.mark.parametrize("command", ["judge", "debate"])
def test_a_cost_limit_that_is_not_a_sum_of_money_is_refused(tmp_path, sitting, command, limit):
    server = JudgeServer(then=label_biased)
    if command == "judge":
        args = ["judge", str(sitting), "--max-cost", limit]
    else:
        args = [
            "debate",
            "This house would test.",
            "--out",
            "s.json",
            "--max-cost",
            limit,
        ]
    code, printed = run(*args, client=server.client())
    assert (code, printed) == (
        2,
        f"--max-cost must be a number of dollars, 0 or more; got {float(limit)}.\n",
    )
    assert server.requests == []


# --- max_tokens -----------------------------------------------------------------------------------


def test_a_reply_cut_off_at_max_tokens_is_asked_again_with_twice_the_room(
    sitting_bytes,
):
    server = JudgeServer(reply('{"seats": {"A": {', "max_tokens"), ruled(a_good_answer()))
    made_ruling = rule_with(server, sitting_bytes)
    assert made_ruling["state"] == "ruled"
    assert [body["max_tokens"] for body in server.bodies()] == [16_000, 32_000]
    assert [entry["max_tokens"] for entry in made_ruling["asked"]] == [16_000, 32_000]


def test_the_retry_room_stops_at_its_cap(sitting_bytes):
    server = JudgeServer(reply("{", "max_tokens"), reply("{", "max_tokens"))
    made_ruling = rule_with(server, sitting_bytes, max_tokens=40_000)
    assert made_ruling["state"] == "unusable"
    assert [body["max_tokens"] for body in server.bodies()] == [40_000, 64_000]
    assert judge.retry_tokens(64_000) == 64_000
    assert judge.retry_tokens(100_000) == 100_000  # never less than the first try had


def test_max_tokens_can_be_set_and_the_ceiling_counts_the_retry(tmp_path, sitting):
    server = JudgeServer(reply("{", "max_tokens"), then=label_biased)
    code, printed, out = judged(tmp_path, sitting, server, "--max-tokens", "20000")
    assert code == 0
    assert ruling.load(out)["judge"]["max_tokens"] == 20_000
    assert [body["max_tokens"] for body in server.bodies()] == [
        20_000,
        40_000,
        20_000,
        20_000,
    ]
    shown = flat(printed)
    assert "An answer may run to 20,000 tokens" in shown
    assert "a retry after one cut off there to 40,000" in shown
    assert "try 1: the reply stopped with max_tokens" in shown
    assert "try 2, with room for 40,000 tokens: ruled" not in shown
    assert "try 2: with room for 40,000 tokens: ruled" in shown


# --- Fallbacks: attempts priced apart, answers read whole, judges never mixed ---------------------


def test_a_fallback_reply_keeps_each_attempt_and_prices_each_at_its_own_model(
    sitting_bytes,
):
    # Opus 5.6 declined after 6,000 tokens out, and Opus 5 wrote the answer. The top-level
    # counts repeat the last attempt, so they are not added again.
    attempts = [
        attempt("message", "claude-opus-5-6", 9_000, 6_000),
        attempt("fallback_message", "claude-opus-5", 9_000, 1_500),
    ]
    top = USAGE | {
        "input_tokens": 9_000,
        "output_tokens": 1_500,
        "cache_creation_input_tokens": 0,
    }
    server = JudgeServer(
        ruled(a_good_answer(), model="claude-opus-5", usage=top, iterations=attempts)
    )
    made_ruling = rule_with(server, sitting_bytes)
    (entry,) = made_ruling["asked"]
    assert entry["model"] == "claude-opus-5"
    assert entry["iterations"] == [
        {
            "type": "message",
            "model": "claude-opus-5-6",
            "usage": {
                "input_tokens": 9_000,
                "output_tokens": 6_000,
                "cache_creation_input_tokens": 0,
                "cache_read_input_tokens": 0,
            },
        },
        {
            "type": "fallback_message",
            "model": "claude-opus-5",
            "usage": {
                "input_tokens": 9_000,
                "output_tokens": 1_500,
                "cache_creation_input_tokens": 0,
                "cache_read_input_tokens": 0,
            },
        },
    ]
    expected = (9_000 * 4 + 6_000 * 20 + 9_000 * 5 + 1_500 * 25) / 1_000_000
    spent, unpriced = ruling.cost({"judge": SETTINGS, "rulings": [made_ruling]})
    assert (round(spent, 6), unpriced) == (round(expected, 6), 0)


def test_an_attempt_that_names_no_model_is_priced_at_the_model_asked_for():
    counts = {"input_tokens": 1_000_000, "output_tokens": 0}
    entry = {
        "model": "claude-opus-5",
        "usage": counts,
        "iterations": [{"type": "message", "model": None, "usage": counts}],
    }
    assert request_cost(entry, "claude-opus-5-6") == (4.00, False)
    assert request_cost({"model": "claude-unlisted-0", "usage": counts}, "x") == (
        0.0,
        True,
    )


def test_attempts_a_reply_lists_without_fallbacks_are_not_kept(sitting_bytes, monkeypatch):
    # A request without fallbacks goes through the plain stream, whose types do not read
    # usage.iterations: attempts listed at the start of the reply would arrive as bare
    # dicts, read as attempts with no type, no model and no tokens. No other model can serve
    # such a request, so its usage prices it whole and the attempts are not kept.
    import judge_standin

    plain = judge_standin.streamed

    def listed_at_the_start(planned, model):
        chunks = []
        for chunk in plain(planned, model).split("\n\n"):
            if chunk.startswith("event: message_start"):
                head, data = chunk.split("\ndata: ", 1)
                opening = json.loads(data)
                opening["message"]["usage"]["iterations"] = planned["iterations"]
                chunk = head + "\ndata: " + json.dumps(opening)
            chunks.append(chunk)
        return "\n\n".join(chunks)

    monkeypatch.setattr(judge_standin, "streamed", listed_at_the_start)
    attempts = [attempt("message", "claude-opus-5-6", 2_400, 900, 700)]
    server = JudgeServer(ruled(a_good_answer(), model="claude-opus-5-6", iterations=attempts))
    made_ruling = rule_with(server, sitting_bytes, fallbacks=False)
    (entry,) = made_ruling["asked"]
    assert "iterations" not in entry
    assert ruling._request_fault(entry) is None
    spent, unpriced = ruling.cost({"judge": SETTINGS, "rulings": [made_ruling]})
    assert (round(spent, 6), unpriced) == (0.0311, 0)


def test_an_answer_split_by_a_fallback_is_read_whole(sitting_bytes):
    whole = json.dumps(a_good_answer())
    half = len(whole) // 2
    hop = (1, "claude-opus-5-6", "claude-opus-5")
    server = JudgeServer(reply(texts=[whole[:half], whole[half:]], fallback=hop))
    made_ruling = rule_with(server, sitting_bytes)
    assert made_ruling["state"] == "ruled"
    assert made_ruling["answer"] == a_good_answer()
    assert made_ruling["asked"][0]["model"] == "claude-opus-5"
    assert len(server.requests) == 1


def other_model(body):
    return label_biased(body) | {"model": "claude-opus-5"}


def test_two_rulings_made_by_different_models_are_not_compared(tmp_path, sitting):
    # Claude Opus 5 is a model Claude Opus 5.6 falls back to, so ruling 2 is not the judge's.
    server = opus_judge(label_biased, other_model)
    code, printed, out = judged(tmp_path, sitting, server, "--fallbacks")
    assert code == 0
    found = ruling.agreement(ruling.load(out))
    assert found["swap"]["comparable"] is False
    assert found["swap"]["why"] == "ruling 2 was made by claude-opus-5, a fallback for the judge"
    assert found["swap"]["same_winner"] is None
    assert found["same_key"]["comparable"] is True
    shown = flat(printed)
    assert (
        "The swap (first key against second): no verdict, because ruling 2 was made by "
        "claude-opus-5, a fallback for the judge." in shown
    )
    assert "survive" not in shown
    # A model that is no fallback for the judge still makes the pair incomparable.
    sheet_file = ruling.load(out)
    sheet_file["rulings"][1]["asked"][-1]["model"] = "claude-sonnet-5-6"
    assert ruling.compare(sheet_file, ruling.SWAP)["why"] == (
        "the two rulings were made by claude-opus-5-6 and claude-sonnet-5-6"
    )


def test_rulings_by_different_models_are_not_compared_with_fallbacks_off(made):
    sheet_file, _ = made
    assert sheet_file["judge"]["fallbacks"] is False
    sheet_file["rulings"][2]["asked"][-1]["model"] = "claude-sonnet-5-6"
    assert ruling.faults(sheet_file) == []
    found = ruling.agreement(sheet_file)
    assert found["same_key"]["why"] == (
        "the two rulings were made by stand-in-judge and claude-sonnet-5-6"
    )
    assert found["swap"]["comparable"] is True


def test_every_model_a_request_may_fall_back_to_is_priced():
    assert set(FALLBACK_TARGETS) == MODELS_WITH_FALLBACK
    for targets in FALLBACK_TARGETS.values():
        assert targets and all(target in PRICES for target in targets)
    assert PRICES["claude-opus-5"] == Price(
        input=5.00, output=25.00, cache_write=6.25, cache_read=0.50
    )
    assert PRICES["claude-fable-5-1"].output == 50.00


def test_with_fallbacks_the_ceiling_counts_an_attempt_on_the_dearest_target(
    sitting_bytes,
):
    record = json.loads(sitting_bytes)
    keys = judge.keys(judge.seed_of(sitting_bytes), NAMES)
    said = flat(judge_ceiling(record, keys, DEFAULTS | {"fallbacks": True}, judge.rubric_text(), 2))
    (ceiling,) = re.findall(r"At most about \$(\d+\.\d+) for the rulings to come", said)
    # Each of six requests may write 16,000 then 32,000 tokens on Opus 5.6 ($20) and as much
    # again on Opus 5 ($25): $6.48 before what is read.
    assert 6.48 < float(ceiling) < 6.48 + 0.5
    assert (
        "each request is counted as a declined attempt on claude-opus-5-6 and an attempt on "
        "claude-opus-5, the dearest model it may fall back to." in said
    )


# --- A file that holds can always be printed ------------------------------------------------------

ODD_VALUES = [None, True, -1, 0, 7, 1.5, "", "x", "Z" * 200, [], {}, ["x"], {"x": 1}]


def every_place(value, path=()):
    """The path to every value inside a JSON value."""
    if path:
        yield path
    if isinstance(value, dict):
        for name, inner in value.items():
            yield from every_place(inner, (*path, name))
    elif isinstance(value, list):
        for index, inner in enumerate(value):
            yield from every_place(inner, (*path, index))


def tampered(sheet_file, path, value):
    changed = copy.deepcopy(sheet_file)
    place = changed
    for step in path[:-1]:
        place = place[step]
    if value is DROP:
        del place[path[-1]]
    else:
        place[path[-1]] = copy.deepcopy(value)
    return changed


def test_every_tampered_file_that_holds_prints_within_the_terminal(made):
    sheet_file, record_bytes = made
    # Every place outside the answers, and every place in the first ruling's answer.
    places = [
        path
        for path in every_place(sheet_file)
        if not (path[0] == "rulings" and len(path) > 2 and path[1] > 0 and path[2] == "answer")
    ]
    printed = 0
    for path in places:
        for value in [*ODD_VALUES, DROP]:
            changed = tampered(sheet_file, path, value)
            for record in (None, record_bytes):
                found = ruling.faults(changed, record)
                if found:
                    continue
                out = io.StringIO()
                ruling.show(changed, out, reasons=True)
                wide = [line for line in out.getvalue().splitlines() if len(line) > WIDTH]
                assert wide == [], (path, value)
                printed += 1
    assert printed > 100


@pytest.mark.parametrize(
    ("path", "value", "fault"),
    [
        (
            ("provenance",),
            "imagined",
            "the provenance is 'imagined', not live or stand-in",
        ),
        (("rubric_sha256",), 12345, "the rubric's SHA-256 is not 64 lowercase hex characters"),
        (("rubric_sha256",), "0" * 63, "the rubric's SHA-256 is not 64 lowercase hex characters"),
        (
            ("record", "sha256"),
            "Z" * 64,
            "the record's SHA-256 is not 64 lowercase hex characters",
        ),
        (("record", "file"), None, "the record's file name is not text"),
        (("judge", "effort"), 5, "the judge's effort is 5"),
        (("judge", "fallbacks"), "no", "the judge's fallbacks is not true or false"),
        (("seed",), "42", "the seed is not a whole number of 0 or more"),
        (("seed",), -1, "the seed is not a whole number of 0 or more"),
        (
            ("rulings", 0, "names_hidden"),
            "12",
            "ruling 1's count of hidden names is not a whole number",
        ),
        (
            ("rulings", 0, "asked", 0, "usage", "input_tokens"),
            "2400",
            "ruling 1 lists a request with a usage that is not token counts",
        ),
        (
            ("rulings", 0, "asked", 0, "stop_reason"),
            "max_tokens",
            "ruling 1 is ruled, but its last reply did not end normally",
        ),
        (
            ("rulings", 0, "state"),
            "declined",
            "ruling 1 is declined, but its last request was not refused",
        ),
    ],
    ids=lambda part: "/".join(map(str, part)) if isinstance(part, tuple) else None,
)
def test_a_part_show_reads_is_checked(made, path, value, fault):
    sheet_file, _ = made
    changed = tampered(sheet_file, path, value)
    assert fault in ruling.faults(changed)


def test_an_unusable_ruling_must_have_used_its_requests(made):
    sheet_file, _ = made
    first = sheet_file["rulings"][0]
    first.update(state="unusable", answer=None)
    first["asked"][0]["faults"] = ["the answer is not JSON (Expecting value)"]
    assert ruling.faults(sheet_file) == ["ruling 1 is unusable, but it was not asked twice"]
    first["asked"][0]["faults"].append(judge.STOPPED_AT_COST)
    assert ruling.faults(sheet_file) == []


def test_long_speaker_names_are_printed_within_the_terminal(made):
    sheet_file, _ = made
    rename = {
        "Broad": "Aristotle",
        "Cicero": "Demosthenes",
        "Omnibus": "Quintilianus" * 8,
    }
    for made_ruling in sheet_file["rulings"]:
        made_ruling["key"] = {letter: rename[name] for letter, name in made_ruling["key"].items()}
    assert ruling.faults(sheet_file) == []
    out = io.StringIO()
    ruling.show(sheet_file, out, reasons=True)
    lines = out.getvalue().splitlines()
    assert max(len(line) for line in lines) <= WIDTH
    rows = [line for line in lines if line[8:15].rstrip() in ruling.ORDINALS]
    assert len(rows) == 9
    assert {len(row.rsplit("  ", 1)[0]) for row in rows} == {69}  # every total in one column
    assert "Aristotle" in lines
    assert ("Quintilianus" * 8)[: WIDTH - 1] + "\u2026" in lines


# --- What the screen says -------------------------------------------------------------------------


def test_a_ruling_judged_by_another_rubric_is_said_so(made):
    sheet_file, _ = made
    note = "This ruling was judged by a different rubric than the one frozen now."
    out = io.StringIO()
    ruling.show(sheet_file, out)
    assert note not in flat(out.getvalue())
    sheet_file["rubric_sha256"] = "0" * 64
    assert ruling.faults(sheet_file) == []
    out = io.StringIO()
    ruling.show(sheet_file, out)
    assert note in flat(out.getvalue())


def test_the_judge_asked_for_and_the_stand_in_are_both_named(made):
    sheet_file, _ = made
    out = io.StringIO()
    ruling.show(sheet_file, out)
    assert "Judge asked for: claude-opus-5-6 (a stand-in replied), effort high." in flat(
        out.getvalue()
    )
    sheet_file["provenance"] = "live"
    out = io.StringIO()
    ruling.show(sheet_file, out)
    assert "Judge asked for: claude-opus-5-6, effort high." in flat(out.getvalue())
    assert ruling.STAND_IN_BANNER not in flat(out.getvalue())


def test_each_reason_is_printed_under_its_own_key(tmp_path, sitting):
    _, printed, out = judged(tmp_path, sitting, JudgeServer(then=label_biased))
    shown = flat(printed)
    sheet_file = ruling.load(out)
    for ordinal, made_ruling in zip(ruling.ORDINALS, sheet_file["rulings"], strict=True):
        winner = made_ruling["key"]["A"]
        key = ruling.key_text(made_ruling["key"])
        assert f"The judge's deciding reason for {winner}, under the {ordinal} key ({key}):" in (
            shown
        )
    _, screen = run("ruling", str(out), "--reasons")
    for ordinal, made_ruling in zip(ruling.ORDINALS, sheet_file["rulings"], strict=True):
        key = ruling.key_text(made_ruling["key"])
        assert f"Every reason, under the {ordinal} key ({key}):" in flat(screen)


def test_the_screen_says_why_a_ruling_was_unusable(tmp_path, sitting):
    server = JudgeServer(reply("no"), ruled(edited(("winner",), "D")), then=label_biased)
    _, printed, _ = judged(tmp_path, sitting, server)
    shown = flat(printed)
    assert "replied: stand-in-judge; unusable" in shown
    assert "try 1: the answer is not JSON (Expecting value)" in shown
    assert "try 2: the answer names a winner that is not Seat A, B or C" in shown
    assert "Under the first key: no ruling." in shown


def test_a_partly_unpriced_cost_says_how_many_were_unpriced(tmp_path, sitting):
    def unlisted(body):
        return label_biased(body) | {"model": "claude-unlisted-0"}

    server = opus_judge(label_biased, unlisted)
    _, printed, _ = judged(tmp_path, sitting, server)
    assert (
        "Cost: about $0.0622 for 3 requests, not counting what 1 of them spent on a model with "
        "no listed price." in flat(printed)
    )


def test_no_command_says_no_key_for_no_api_key():
    parser = build_parser()
    commands = parser._subparsers._group_actions[0].choices
    for name, command in commands.items():
        text = flat(command.format_help())
        assert "No key" not in text
        if name in ("replay", "verify", "ruling"):
            assert "No API key, no network." in text


def test_the_judge_asks_for_a_key_to_judge_a_sitting(tmp_path, sitting, monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL"):
        monkeypatch.delenv(name, raising=False)

    def unauthorized(request):
        error = {"type": "authentication_error", "message": "invalid x-api-key"}
        return httpx2.Response(401, json={"type": "error", "error": error})

    keyless = anthropic.Anthropic(
        base_url="https://stand-in.invalid",
        http_client=httpx2.Client(transport=httpx2.MockTransport(unauthorized)),
        max_retries=0,
    )
    code, printed = run("judge", str(sitting), "--out", "r.json", client=keyless)
    assert code == 2
    assert JUDGE_NO_KEY in printed
    assert "to judge a sitting" in JUDGE_NO_KEY
    assert printed.rstrip().endswith("No ruling was made, so no ruling file was written.")


def test_a_refusal_for_data_retention_suggests_another_judge(tmp_path, sitting):
    turned_away = failure(400, "claude-opus-5-6 requires 30-day data retention.")
    code, printed, _ = judged(tmp_path, sitting, JudgeServer(turned_away))
    assert code == 1
    assert (
        "claude-opus-5-6 needs 30-day data retention. Under zero data retention, judge with "
        "--model claude-opus-5-5. That departs from the plan's judge." in flat(printed)
    )
    # The error line prints the words of the error, not the whole body the API sent.
    assert "Claude replied with an error: claude-opus-5-6 requires 30-day data retention." in (
        flat(printed)
    )
    assert "{" not in printed
    assert wide_lines(printed, tmp_path) == []


def test_the_retention_hint_names_the_model_asked_for(tmp_path, sitting):
    turned_away = failure(400, "claude-fable-5-2 requires 30-day data retention.")
    flags = ("--model", "claude-fable-5-2")
    code, printed, _ = judged(tmp_path, sitting, JudgeServer(turned_away), *flags)
    assert code == 1
    shown = flat(printed)
    assert (
        "claude-fable-5-2 needs 30-day data retention. Under zero data retention, judge with "
        "--model claude-opus-5-5." in shown
    )
    assert "Opus 5.6" not in shown
    assert "plan's judge" not in shown
    assert retention_hint("claude-fable-5-2") == (
        "claude-fable-5-2 needs 30-day data retention. Under zero data retention, judge with "
        "--model claude-opus-5-5."
    )


def test_main_says_what_each_exit_code_means(tmp_path):
    told = flat(main.__doc__)
    assert "1: replay, verify or ruling given a file that does not hold or cannot be read;" in told
    assert "judge given a record file it cannot open;" in told
    assert "a record that is not JSON or does not hold given to debate --resume or to judge" in told
    # As the docstring says: a record judge cannot open is 1, one that is not JSON is 2, and
    # each says why in a whole sentence.
    Path("bad.json").write_text("not json\n", encoding="utf-8")
    code, printed = run("judge", "missing.json", client=JudgeServer().client())
    assert (code, flat(printed)) == (
        1,
        "Could not read a record from missing.json: No such file or directory.",
    )
    code, printed = run("judge", "bad.json", client=JudgeServer().client())
    assert (code, flat(printed)) == (
        2,
        "Could not read a record from bad.json: Expecting value: line 1 column 1 (char 0).",
    )
    assert "a sitting or a judging stopped at its cost limit" in told


# --- Where the record is named --------------------------------------------------------------------


def test_the_record_is_named_from_the_current_folder(tmp_path, sitting_bytes):
    (tmp_path / "sittings").mkdir()
    path = tmp_path / "sittings" / "s.json"
    path.write_bytes(sitting_bytes)
    code, _, out = judged(tmp_path, path, JudgeServer(then=label_biased))
    assert code == 0
    assert ruling.load(out)["record"]["file"] == "sittings/s.json"
    code, printed = run("ruling", str(out))
    assert code == 0
    assert "not rebuilt" not in printed


def test_a_record_outside_the_current_folder_is_named_by_its_file_name(
    tmp_path, sitting, monkeypatch
):
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere")
    code, _ = run(
        "judge",
        str(sitting),
        "--out",
        "r.json",
        client=JudgeServer(then=label_biased).client(),
    )
    assert code == 0
    text = (tmp_path / "elsewhere" / "r.json").read_text(encoding="utf-8")
    assert json.loads(text)["record"]["file"] == "sitting.json"
    assert str(tmp_path) not in text


def test_another_file_at_the_records_path_is_said_so_not_called_a_fault(tmp_path, sitting):
    _, _, out = judged(tmp_path, sitting, JudgeServer(then=label_biased))
    sitting.write_bytes(sitting.read_bytes() + b"\n")
    code, printed = run("ruling", str(out))
    assert code == 0
    assert flat(printed).endswith(
        "sitting.json is not the record that was judged (its SHA-256 differs), so the keys, the "
        "seed and the hidden-name counts were not rebuilt from it. Name the record with --record."
    )
    code, printed = run("ruling", str(out), "--record", str(sitting))
    assert code == 1
    assert "the record is not the one that was judged (its SHA-256 differs)" in printed


def test_a_ruling_that_names_no_record_says_so(made, tmp_path):
    sheet_file, _ = made
    sheet_file["record"]["file"] = ""
    ruling.save(sheet_file, tmp_path / "nameless.json")
    code, printed = run("ruling", "nameless.json")
    assert code == 0
    assert flat(printed).endswith(
        "The ruling names no record file, so the keys, the seed and the hidden-name counts were "
        "not rebuilt. Name it with --record."
    )


# --- Paid work is never lost ----------------------------------------------------------------------


def carry_on_lines(printed):
    return [line for line in printed.splitlines() if line.startswith("Carry on with:")]


def saves_that_fail(monkeypatch, failing, raised):
    """Make ruling.save fail on its `failing`th call, by raising `raised` before it writes."""
    real_save = ruling.save
    calls = []

    def save(sheet_file, path, **how):
        calls.append(len(sheet_file["rulings"]))
        if len(calls) == failing:
            raise raised
        real_save(sheet_file, path, **how)

    monkeypatch.setattr(ruling, "save", save)
    return real_save


def test_a_ruling_that_cannot_be_saved_is_rescued_and_carried_on(tmp_path, sitting, monkeypatch):
    real_save = saves_that_fail(monkeypatch, 2, PermissionError(13, "Permission denied"))
    server = opus_judge()
    code, printed, out = judged(tmp_path, sitting, server)
    assert code == 1
    assert len(server.requests) == 2
    rescued = Path("ruling.rescued.json")
    shown = flat(printed)
    assert f"The ruling file could not be saved to {out}: Permission denied." in shown
    # Two replies on Claude Opus 5.6, the ruling just made included: 2 x $0.0311.
    assert "Spent so far: about $0.0622 on 2 requests that came back whole." in shown
    assert (
        f"Ruling 2 was paid for but could not be saved in {out}. That file still holds the 1 "
        "ruling made before it." in shown
    )
    assert f"Every ruling made so far (2 of 3) is kept in {rescued} instead." in shown
    assert "saved so far" not in shown
    assert carry_on_lines(printed) == [f"Carry on with: cbc judge --resume {rescued}"]
    assert shown.endswith(f"{cli_module.MOVE_INTO_RULINGS} Move it with: mv -n {rescued} rulings/")
    assert printed.splitlines()[-1] == f"Move it with: mv -n {rescued} rulings/"
    assert len(ruling.load(out)["rulings"]) == 1
    kept = ruling.load(rescued)
    assert len(kept["rulings"]) == 2
    assert ruling.faults(kept, sitting.read_bytes()) == []
    assert wide_lines(printed, tmp_path) == []

    # The rescued file is an ordinary ruling file: cbc ruling prints it, and --resume carries
    # it on with the command printed, to the same file a run straight through would make.
    monkeypatch.setattr(ruling, "save", real_save)
    code, screen = run("ruling", str(rescued))
    assert code == 0
    assert "it holds 2 of 3 rulings" in flat(screen)
    server = opus_judge()
    command = shlex.split(carry_on_lines(printed)[0].removeprefix("Carry on with: "))
    code, _ = run(*command[1:], client=server.client())
    assert code == 0
    assert len(server.requests) == 1
    (tmp_path / "apart").mkdir()  # judged straight through in a folder of its own
    shutil.copy(sitting, tmp_path / "apart" / sitting.name)
    monkeypatch.chdir(tmp_path / "apart")
    run("judge", sitting.name, "--out", "straight.json", client=opus_judge().client())
    monkeypatch.chdir(tmp_path)
    straight = tmp_path / "apart" / "straight.json"
    # The rescue also keeps the place it was rescued from, as the command named it.
    carried = ruling.load(rescued)
    assert carried.pop("rescued_from") == str(out)
    assert carried == ruling.load(straight)


CUT_OFF = (
    "A request cut off on the way is counted in no ruling file, though it may have been charged."
)


def test_the_requests_of_a_first_ruling_never_saved_are_said_to_be_in_no_file(tmp_path, sitting):
    # Ruling 1's first answer is not JSON, and its retry is cut off on the way. No ruling was
    # saved, so no ruling file holds the cost of either, and the screen says so.
    server = opus_judge(reply("Seat A argued best."), reply("{", cut_off=True))
    code, printed, out = judged(tmp_path, sitting, server)
    assert code == 1
    shown = flat(printed)
    assert (
        "Spent so far: about $0.0311 on 1 request that came back whole. The ruling under way "
        "had 1 request come back whole and was not finished, so it is not kept. No ruling was "
        f"saved, so no ruling file holds its cost. {CUT_OFF}"
    ) in shown
    assert not out.exists()
    # The README says the same of this case.
    words = flat((ROOT / "README.md").read_text(encoding="utf-8"))
    assert "Every request paid for is in the ruling file" not in words
    assert (
        "Every request that came back whole is kept in the ruling file once a ruling has been "
        "saved, even one of a ruling that was cut off part way and not kept, and a run that "
        "carries the file on counts it against the limit. A request cut off on the way, and the "
        "requests of a first ruling that was never saved, are kept in no file, and the screen says "
        "so: then the cost the file gives, and the cost a later run counts against the limit, "
        "can be less than was spent."
    ) in words


def test_the_requests_of_a_ruling_cut_off_part_way_are_kept_in_the_file(tmp_path, sitting):
    # Ruling 2's first answer is not JSON, and its retry is cut off on the way. Both of its
    # requests were paid for, but only the first came back whole, and the ruling is not kept.
    # That first request is kept in the file all the same, under "unkept".
    server = opus_judge(
        ruled(a_good_answer()), reply("Seat A argued best."), reply("{", cut_off=True)
    )
    code, printed, out = judged(tmp_path, sitting, server)
    assert code == 1
    shown = flat(printed)
    assert "Spent so far: about $0.0622 on 2 requests that came back whole." in shown
    assert (
        "The ruling under way had 1 request come back whole and was not finished, so it is not "
        f"kept. Its cost is kept in {out} with the rulings, so a run that carries the file on "
        "counts it against --max-cost."
    ) in shown
    assert CUT_OFF in shown
    assert "not in the file" not in shown
    assert carry_on_lines(printed) == [f"Carry on with: cbc judge --resume {out}"]
    kept = ruling.load(out)
    assert len(kept["rulings"]) == 1
    assert [entry["faults"] for entry in kept["unkept"]] == [
        ["the answer is not JSON (Expecting value)"]
    ]
    assert ruling.faults(kept, sitting.read_bytes()) == []
    # The screen's spent line and the file's own cost agree.
    assert ruling.cost(kept) == (pytest.approx(0.0622), 0)
    assert ruling.requests_sent(kept) == 2
    fits_the_terminal(printed)


def test_a_run_that_carries_a_file_on_counts_the_requests_kept_unkept(tmp_path, sitting):
    # Stopped as above: $0.0622 paid on 2 requests, of which the file's one ruling holds one.
    server = opus_judge(
        ruled(a_good_answer()), reply("Seat A argued best."), reply("{", cut_off=True)
    )
    code, _, out = judged(tmp_path, sitting, server)
    assert code == 1
    # At $0.0622 of $0.07, ruling 2 is asked ($0.0311 more, $0.0933), and the limit stops the
    # run before ruling 3. Counting the file's rulings alone ($0.0311) would ask both.
    server = opus_judge()
    code, printed = run("judge", "--resume", str(out), "--max-cost", "0.07", client=server.client())
    assert code == 0
    assert len(server.requests) == 1
    assert "Stopped before the third ruling" in flat(printed)
    final = ruling.load(out)
    assert len(final["rulings"]) == 2
    every = [entry for made in final["rulings"] for entry in made["asked"]] + final["unkept"]
    assert len(every) == 3
    assert ruling.cost(final)[0] == pytest.approx(
        sum(request_cost(entry, "claude-opus-5-6")[0] for entry in every)
    )
    assert ruling.cost(final)[0] == pytest.approx(0.0933)
    assert "Spent so far: about $0.0933 on 3 requests that came back whole." in flat(printed)


@pytest.mark.parametrize(
    ("unkept", "said"),
    [
        ({"model": "x"}, "the requests paid for but not kept are not a list"),
        (["a request"], "the requests paid for but not kept list one with no parts"),
        (
            [{"model": "claude-opus-5-6", "usage": {"input_tokens": 1}}],
            "the requests paid for but not kept list one with no stop reason",
        ),
    ],
)
def test_requests_kept_unkept_are_checked_as_a_rulings_are(made, unkept, said):
    sheet_file, record_bytes = made
    assert ruling.faults(sheet_file | {"unkept": []}, record_bytes) == []
    assert said in ruling.faults(sheet_file | {"unkept": unkept}, record_bytes)


def test_a_rescue_never_overwrites_a_file(tmp_path, sitting, monkeypatch):
    Path("ruling.rescued.json").write_text("keep me\n", encoding="utf-8")
    Path("ruling.rescued-2.json").write_text("keep me too\n", encoding="utf-8")
    saves_that_fail(monkeypatch, 1, OSError(28, "No space left on device"))
    code, printed, out = judged(tmp_path, sitting, opus_judge())
    assert code == 1
    assert Path("ruling.rescued.json").read_text(encoding="utf-8") == "keep me\n"
    assert Path("ruling.rescued-2.json").read_text(encoding="utf-8") == "keep me too\n"
    assert len(ruling.load("ruling.rescued-3.json")["rulings"]) == 1
    shown = flat(printed)
    assert f"Ruling 1 was paid for but could not be saved in {out}." in shown
    assert "holds the" not in shown  # nothing was saved before it
    assert "(1 of 3) is kept in ruling.rescued-3.json instead." in shown
    assert not out.exists()


def test_when_no_rescue_file_can_be_written_the_ruling_is_printed(tmp_path, sitting, monkeypatch):
    real_save = saves_that_fail(monkeypatch, 2, PermissionError(13, "Permission denied"))

    def no_file(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("cbc.cli.open", no_file, raising=False)
    code, printed, out = judged(tmp_path, sitting, opus_judge())
    assert code == 1
    lines = printed.splitlines()
    begins, ends = lines.index(RESCUE_BEGINS), lines.index(RESCUE_ENDS)
    printed_file = json.loads("\n".join(lines[begins + 1 : ends]))
    assert len(printed_file["rulings"]) == 2
    assert ruling.faults(printed_file, Path("sitting.json").read_bytes()) == []
    shown = flat("\n".join(lines[:begins] + lines[ends + 1 :]))
    assert "No rescue file could be written in this folder either (Permission denied)." in shown
    assert (
        "Every ruling made so far is printed above, between the two marker lines. Save those "
        f"lines as a file named ruling.rescued.json, never over {out}, then carry it on with cbc "
        f"judge --resume and the file's name. {cli_module.MOVE_INTO_RULINGS} Move it with: mv "
        "-n ruling.rescued.json rulings/"
    ) in shown
    assert "Spent so far: about $0.0622 on 2 requests that came back whole." in shown
    assert wide_lines("\n".join(lines[:begins] + lines[ends + 1 :]), tmp_path) == []
    assert list(tmp_path.glob("*.rescued*")) == []
    # Done as the screen says, the saved file is carried on, moved into rulings/, and counted.
    monkeypatch.setattr(ruling, "save", real_save)
    monkeypatch.delattr("cbc.cli.open")
    Path("ruling.rescued.json").write_text("\n".join(lines[begins + 1 : ends]) + "\n")
    code, printed = run("judge", "--resume", "ruling.rescued.json", client=opus_judge().client())
    assert code == 0
    assert printed.splitlines()[-1] == "Move it with: mv -n ruling.rescued.json rulings/"
    Path("rulings").mkdir()
    moved(printed.splitlines()[-1])
    shutil.move(str(out), "rulings/")
    docket = str(ROOT / "docket" / "motions.md")
    code, printed = run("tally", *map(str, Path("rulings").glob("*.json")), "--docket", docket)
    # The stand-in sitting argues no docket motion, so it is not counted, but the rescue is
    # what stands for its judging.
    assert (
        "rulings/ruling.json: it is another copy of the same judging, in "
        "rulings/ruling.rescued.json."
    ) in flat(printed)


# Each way a request can be sent and its reply not kept, and the README's sentence on them.
SENT_AND_NOT_KEPT = {
    "the connection lost": lambda: reply("{", cut_off=True),
    "Ctrl-C before the reply began": lambda: stopped_by_hand(streaming=False),
    "Ctrl-C while the reply streamed": lambda: stopped_by_hand(streaming=True),
    "an error event after the stream began": error_mid_stream,
}
README_ON_CUT_OFF = (
    "A request cut off on the way, and the requests of a first ruling that was never saved, "
    "are kept in no file, and the screen says so",
    "A request is cut off on the way when the connection is lost, when an error comes in the "
    "middle of its reply, or when you stop the run by hand (Ctrl-C) while it is out.",
)


@pytest.mark.parametrize("resumed", [False, True], ids=["first judging", "resume"])
@pytest.mark.parametrize("how", list(SENT_AND_NOT_KEPT))
def test_every_request_sent_and_not_kept_is_said_to_be_in_no_file(tmp_path, sitting, how, resumed):
    # Ruling 2's request is sent, and its reply is never kept: the screen says so, however
    # the run ends, in the first judging and in a run that carries the file on.
    cut = SENT_AND_NOT_KEPT[how]()
    if resumed:
        code, _, out = judged(tmp_path, sitting, opus_judge(), "--max-cost", "0.03")
        assert (code, len(ruling.load(out)["rulings"])) == (0, 1)
        server = opus_judge(cut)
        code, printed = run("judge", "--resume", str(out), client=server.client())
    else:
        server = opus_judge(ruled(a_good_answer()), cut)
        code, printed, out = judged(tmp_path, sitting, server)
    assert code == 1
    shown = flat(printed)
    assert CUT_OFF in shown
    assert f"The rulings saved so far (1 of 3) are kept in {out}." in shown
    assert carry_on_lines(printed) == [f"Carry on with: cbc judge --resume {out}"]
    assert len(ruling.load(out)["rulings"]) == 1
    assert "unkept" not in ruling.load(out)
    assert wide_lines(printed, tmp_path) == []
    words = flat((ROOT / "README.md").read_text(encoding="utf-8"))
    assert all(sentence in words for sentence in README_ON_CUT_OFF)


def test_an_error_status_before_any_stream_is_not_said_to_be_cut_off(tmp_path, sitting):
    # A 529 comes back in place of a stream: no reply began, so none was cut off on the way.
    code, printed, out = judged(tmp_path, sitting, opus_judge(ruled(a_good_answer()), failure(529)))
    assert code == 1
    shown = flat(printed)
    assert "Claude replied with an error: plain words from the stand-in" in shown
    assert CUT_OFF not in shown


def test_a_stop_by_hand_between_requests_is_not_said_to_cut_one_off(tmp_path, sitting, monkeypatch):
    # Ctrl-C after ruling 1 was saved, before ruling 2's request was sent.
    real_cost = ruling.cost
    calls = []

    def cost_then_stop(sheet_file):
        calls.append(1)
        if len(calls) == 2:
            raise KeyboardInterrupt
        return real_cost(sheet_file)

    monkeypatch.setattr(ruling, "cost", cost_then_stop)
    server = opus_judge()
    code, printed, out = judged(tmp_path, sitting, server)
    assert (code, len(server.requests)) == (1, 1)
    shown = flat(printed)
    assert "Stopped." in shown
    assert f"The rulings saved so far (1 of 3) are kept in {out}." in shown
    assert CUT_OFF not in shown


def test_a_stop_by_hand_in_the_middle_of_a_save_rescues_the_ruling(tmp_path, sitting, monkeypatch):
    saves_that_fail(monkeypatch, 2, KeyboardInterrupt())
    code, printed, out = judged(tmp_path, sitting, opus_judge())
    assert code == 1
    shown = flat(printed)
    assert "Stopped." in shown
    assert f"Ruling 2 was paid for but could not be saved in {out}." in shown
    assert CUT_OFF not in shown  # no request was out: the ruling came back whole
    assert len(ruling.load("ruling.rescued.json")["rulings"]) == 2
    assert len(ruling.load(out)["rulings"]) == 1


def test_a_stop_by_hand_just_after_a_save_counts_the_ruling_saved(tmp_path, sitting, monkeypatch):
    real_save = ruling.save

    def save_then_stop(sheet_file, path, **how):
        real_save(sheet_file, path, **how)
        if len(sheet_file["rulings"]) == 2:
            raise KeyboardInterrupt

    monkeypatch.setattr(ruling, "save", save_then_stop)
    code, printed, out = judged(tmp_path, sitting, opus_judge())
    assert code == 1
    shown = flat(printed)
    assert f"The rulings saved so far (2 of 3) are kept in {out}." in shown
    assert "paid for but could not be saved" not in shown
    assert list(tmp_path.glob("*.rescued*")) == []


def test_a_draft_left_by_a_stopped_run_never_blocks_a_new_one(tmp_path, sitting):
    # Drafts left by runs that were stopped: one under the name a save gives its draft, and
    # one under the fixed name an older save used. Neither blocks a new run or is touched.
    left = [tmp_path / ".cbc-leftover.tmp", tmp_path / "ruling.json.tmp"]
    for draft in left:
        draft.write_text("half a file", encoding="utf-8")
    server = JudgeServer(then=label_biased)
    code, printed, out = judged(tmp_path, sitting, server, "--max-cost", "0")
    assert code == 0
    # The check wrote a probe file of its own, and removed it: the drafts were not touched.
    names = [".cbc-leftover.tmp", "ruling.json.tmp", "sitting.json"]
    assert sorted(path.name for path in tmp_path.iterdir()) == names
    code, printed, out = judged(tmp_path, sitting, server)
    assert code == 0
    assert len(ruling.load(out)["rulings"]) == 3
    # Each save wrote a draft of its own and moved it into place: none is left.
    assert [draft.read_text(encoding="utf-8") for draft in left] == ["half a file"] * 2
    assert sorted(path.name for path in tmp_path.iterdir()) == sorted([*names, "ruling.json"])


def test_the_write_check_never_opens_the_draft(tmp_path, sitting, monkeypatch):
    opened = []
    real_open = open

    def spy(file, *args, **kwargs):
        opened.append(str(file))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr("builtins.open", spy)
    code, _, out = judged(tmp_path, sitting, JudgeServer(), "--max-cost", "0")
    assert code == 0
    assert not [name for name in opened if name.endswith(".tmp")]


# --- --resume works from any folder ---------------------------------------------------------------


def judged_from_another_folder(tmp_path, sitting_bytes, monkeypatch, *script):
    """Judge ../x/s.json from work/, with a stand-in that stops after the scripted replies."""
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "s.json").write_bytes(sitting_bytes)
    (tmp_path / "work").mkdir()
    monkeypatch.chdir(tmp_path / "work")
    server = JudgeServer(*script, model="claude-opus-5-6")
    return run("judge", "../x/s.json", "--out", "r.json", client=server.client())


def test_a_record_outside_the_folder_is_carried_on_with_the_printed_command(
    tmp_path, sitting_bytes, monkeypatch
):
    code, printed = judged_from_another_folder(
        tmp_path, sitting_bytes, monkeypatch, label_biased, failure(529)
    )
    assert code == 1
    assert printed.splitlines()[-1] == (
        "Carry on with: cbc judge --resume r.json --record ../x/s.json"
    )
    command = shlex.split(printed.splitlines()[-1].removeprefix("Carry on with: "))
    server = opus_judge()
    code, printed = run(*command[1:], client=server.client())
    assert code == 0
    assert len(server.requests) == 2
    finished = ruling.load("r.json")
    assert len(finished["rulings"]) == 3
    assert finished["record"]["file"] == "s.json"
    assert ruling.faults(finished, sitting_bytes) == []
    # The ruling's own command names the record too, when its file's name for it is not found.
    code, printed = run("ruling", "r.json", "--record", "../x/s.json")
    assert code == 0


def test_resume_without_the_record_says_how_to_name_it(tmp_path, sitting_bytes, monkeypatch):
    judged_from_another_folder(tmp_path, sitting_bytes, monkeypatch, label_biased, failure(529))
    server = opus_judge()
    code, printed = run("judge", "--resume", "r.json", client=server.client())
    assert code == 2
    assert flat(printed) == (
        "The record this ruling was made from, s.json, was not found from this folder. Run it "
        "from the folder that holds s.json, or name the record with --record."
    )
    assert "judged in" not in printed
    assert server.requests == []
    # Another file given with --record is checked against the record that was judged.
    Path("other.json").write_bytes(sitting_bytes + b"\n")
    code, printed = run(
        "judge", "--resume", "r.json", "--record", "other.json", client=server.client()
    )
    assert code == 2
    assert "other.json is not the record that was judged (its SHA-256 differs)" in flat(printed)
    code, printed = run(
        "judge", "--resume", "r.json", "--record", "nowhere.json", client=server.client()
    )
    assert (code, flat(printed).startswith("Could not read a record from nowhere.json:")) == (
        2,
        True,
    )


def test_an_unfinished_ruling_printed_with_record_names_it_in_its_command(
    tmp_path, sitting_bytes, monkeypatch
):
    judged_from_another_folder(tmp_path, sitting_bytes, monkeypatch, label_biased, failure(529))
    code, printed = run("ruling", "r.json", "--record", "../x/s.json")
    assert code == 0
    assert "\nCarry it on with: cbc judge --resume r.json --record ../x/s.json\n" in printed
    code, printed = run("ruling", "r.json")
    assert "\nCarry it on with: cbc judge --resume r.json --record RECORD\n" in printed


def test_record_goes_only_with_resume(tmp_path, sitting):
    server = JudgeServer(then=label_biased)
    code, printed, out = judged(tmp_path, sitting, server, "--record", str(sitting))
    assert code == 2
    assert flat(printed) == (
        "--record goes with --resume. To judge a record, name it: cbc judge RECORD."
    )
    assert server.requests == []
    assert not out.exists()


# --- Seeds are 0 or more --------------------------------------------------------------------------


@pytest.mark.parametrize("seed", ["-1", "-12345", "seven", "1.5"])
def test_a_seed_that_is_not_a_whole_number_of_0_or_more_is_refused(tmp_path, sitting, capsys, seed):
    server = JudgeServer(then=label_biased)
    with pytest.raises(SystemExit) as stopped:
        judged(tmp_path, sitting, server, "--seed", seed)
    assert stopped.value.code == 2
    said = capsys.readouterr().err
    assert f"the seed must be a whole number of 0 or more, not {seed}" in flat(said)
    assert max(len(line) for line in said.splitlines()) <= WIDTH
    assert server.requests == []
    assert not (tmp_path / "ruling.json").exists()


def test_seed_0_is_a_seed(tmp_path, sitting):
    code, _, out = judged(tmp_path, sitting, JudgeServer(then=label_biased), "--seed", "0")
    assert code == 0
    sheet_file = ruling.load(out)
    assert sheet_file["seed"] == 0
    assert ruling.faults(sheet_file, sitting.read_bytes()) == []
    assert run("ruling", str(out))[0] == 0


# --- A stored record name with a control character ------------------------------------------------


@pytest.mark.parametrize("name", ["s\x00.json", "s\n.json", "s\x7f.json", "s\x85.json"], ids=repr)
def test_a_record_file_name_with_a_control_character_is_a_fault(made, tmp_path, name):
    sheet_file, _ = made
    sheet_file["record"]["file"] = name
    assert ruling.faults(sheet_file) == ["the record's file name holds a control character"]
    ruling.save(sheet_file, tmp_path / "odd.json")
    code, printed = run("ruling", "odd.json")
    assert code == 1
    assert "holds a control character" in printed


def test_a_record_name_no_file_can_have_is_said_not_found(made):
    sheet_file, _ = made
    sheet_file["record"]["file"] = "s\x00.json"
    found = _named_record(sheet_file)
    assert (found.record_bytes, found.state) == (None, "absent")
    assert "was not found, so the keys, the seed and the hidden-name counts" in found.note
    code, printed = run("ruling", "nowhere.json", "--record", "a\x00b.json")
    assert code == 1


# --- Every line fits 78 columns -------------------------------------------------------------------


def fits_the_terminal(printed):
    """Every line within the width, except a command to copy, on a line of its own."""
    assert PATH not in printed
    for line in printed.splitlines():
        if len(line) > WIDTH:
            assert line.startswith(COMMAND_LABELS), line
            assert ": cbc " in line or line.startswith("Move it with: mv "), line


def unfinished_file(tmp_path, sitting, name="partial.json"):
    """A ruling file stopped after its first ruling, named from the current folder."""
    run("judge", str(sitting), "--out", name, "--max-cost", "0.03", client=opus_judge().client())
    return name


LONG_ERROR = (
    "Overloaded. The service is handling more requests than it can at the moment, so please "
    "wait a little and send the same request again later."
)


def refusals(tmp_path, sitting, sitting_bytes):
    """Each refusal, error and fault path of judge, ruling, tally and --resume: its screen."""
    record = json.loads(sitting_bytes)
    screens = {}

    def save_as(name, changed):
        save(changed, tmp_path / name)
        return name

    def judge_it(name, *flags, server=None):
        # Each judging's file is taken away after its screen, so the next judging of the same
        # sitting by the same judge is not refused for it.
        server = server or JudgeServer(then=label_biased)
        out = f"out-{len(screens)}.json"
        screen = run("judge", name, "--out", out, *flags, client=server.client())
        Path(out).unlink(missing_ok=True)
        return screen

    screens["no record"] = run("judge", client=JudgeServer().client())
    cut = copy.deepcopy(record)
    del cut["speeches"][3:]
    screens["unfinished sitting"] = judge_it(save_as("cut.json", cut))
    stranger = copy.deepcopy(record)
    stranger["seats"][0]["name"] = "Plato"
    screens["a stranger"] = judge_it(save_as("stranger.json", stranger))
    no_model = copy.deepcopy(record)
    del no_model["speeches"][3]["model"]
    screens["no model"] = judge_it(save_as("no-model.json", no_model))
    spoke = copy.deepcopy(record)
    for speech in spoke["speeches"]:
        speech["model"] = "claude-opus-5-5"
    screens["the judge spoke"] = judge_it(
        save_as("spoke.json", spoke), "--model", "claude-opus-5-5"
    )
    screens["a fallback target spoke"] = judge_it("spoke.json", "--fallbacks")
    forged = copy.deepcopy(record)
    forged["speeches"][1]["sentences"][0] = "Words nobody said."
    screens["a record that does not hold"] = judge_it(save_as("forged.json", forged))
    screens["no such record"] = judge_it("nowhere-to-be-found.json")
    screens["an empty out"] = run("judge", "sitting.json", "--out", "")
    screens["an empty model"] = run("judge", "sitting.json", "--model", "")
    Path("taken.json").write_text("{}\n", encoding="utf-8")
    screens["out exists"] = run("judge", "sitting.json", "--out", "taken.json")
    screens["out cannot be written"] = run("judge", "sitting.json", "--out", "taken.json/r.json")
    server = JudgeServer(ruled(a_good_answer()), failure(529, LONG_ERROR))
    screens["an API error"] = judge_it("sitting.json", server=server)
    turned_away = failure(400, "claude-opus-5-6 requires 30-day data retention for this request.")
    screens["retention"] = judge_it("sitting.json", server=JudgeServer(turned_away))
    server = JudgeServer(ruled(a_good_answer()), ruled(a_good_answer(), cut_off=True))
    screens["a lost connection"] = judge_it("sitting.json", server=server)
    screens["the cost limit"] = judge_it("sitting.json", "--max-cost", "0.03", server=opus_judge())
    screens["an unpriced judge"] = judge_it("sitting.json", "--model", "claude-unlisted-0")

    partial = unfinished_file(tmp_path, sitting)
    screens["resume with a flag"] = run("judge", "--resume", partial, "--model", "x")
    screens["judged already, unfinished"] = run("judge", "sitting.json", "--out", "again.json")
    shutil.copy(partial, "ahead.json")
    ahead = ruling.load("ahead.json")
    ahead["rulings"] *= 2
    ahead["rulings"][1]["key"] = judge.keys(ahead["seed"], NAMES)[1]
    ruling.save(ahead, Path("ahead.json"))
    screens["a copy holds more"] = run("judge", "--resume", partial)
    Path("ahead.json").unlink()
    other = ruling.load(partial) | {"rubric_sha256": "0" * 64}
    ruling.save(other, tmp_path / "other-rubric.json")
    screens["resume, another rubric"] = run(
        "judge", "--resume", "other-rubric.json", client=opus_judge().client()
    )
    finished = "finished.json"
    flags = ("--out", finished, "--effort", "medium")  # judged by another judge than partial
    run("judge", "sitting.json", *flags, client=opus_judge().client())
    screens["judged already, finished"] = run(
        "judge", "sitting.json", "--effort", "medium", "--out", "again.json"
    )
    screens["resume a finished file"] = run("judge", "--resume", finished)
    screens["resume a missing file"] = run("judge", "--resume", "no-such-ruling.json")
    tampered_file = ruling.load(finished)
    tampered_file["rulings"][0]["asked"][0]["iterations"] = [{"type": 1}]
    ruling.save(tampered_file, tmp_path / "tampered.json")
    screens["a tampered ruling"] = run("ruling", "tampered.json")
    screens["resume a tampered ruling"] = run("judge", "--resume", "tampered.json")
    screens["a ruling that is not one"] = run("ruling", "sitting.json")
    screens["tally, no docket"] = run("tally", finished)
    Path("docket.md").write_text("1. Another motion.\n", encoding="utf-8")
    screens["tally, another docket"] = run("tally", finished, "--docket", "docket.md")
    return screens


def test_every_refusal_error_and_fault_fits_the_terminal(tmp_path, sitting, sitting_bytes):
    screens = refusals(tmp_path, sitting, sitting_bytes)
    for name, (code, printed) in screens.items():
        assert code in (0, 1, 2), name
        assert printed.strip(), name
        assert "Traceback" not in printed, name
        fits_the_terminal(printed)
    # These were each wider than the terminal once.
    assert (
        "\nFinish it first with: cbc debate --resume cut.json\n" in screens["unfinished sitting"][1]
    )
    assert "\n    each\n" in screens["a tampered ruling"][1]  # a fault line, hung by four
    said = screens["an API error"][1]
    assert flat(LONG_ERROR) in flat(said)
    assert "Error code" not in said


def test_a_fault_line_wraps_with_a_hanging_indent(tmp_path, made):
    sheet_file, _ = made
    sheet_file["rulings"][0]["asked"][0]["iterations"] = [{"type": 1}]
    ruling.save(sheet_file, tmp_path / "t.json")
    code, printed = run("ruling", "t.json")
    assert code == 1
    assert printed.splitlines()[1:] == [
        "  ruling 1 lists a request with attempts that are not a model and token counts",
        "    each",
    ]


def test_a_command_to_copy_is_never_wrapped(tmp_path, sitting):
    long_name = "a-ruling-file-with-a-name-long-enough-to-pass-the-width-of-the-terminal.json"
    code, printed = run(
        "judge",
        "sitting.json",
        "--out",
        long_name,
        "--max-cost",
        "0.03",
        client=opus_judge().client(),
    )
    assert code == 0
    last = printed.splitlines()[-1]
    offered = HIGHER_LIMIT.fullmatch(last)
    assert offered and offered[1].startswith(f"cbc judge --resume {long_name} --max-cost ")
    assert len(last) > WIDTH
    fits_the_terminal(printed)
    code, printed = run("ruling", long_name)
    assert f"\nCarry it on with: cbc judge --resume {long_name}\n" in printed
    fits_the_terminal(printed)
    code, printed = run("judge", "--resume", long_name, client=opus_judge().client())
    assert code == 0
    assert printed.splitlines()[-1] == f"Print it again with: cbc ruling {long_name}"
    code, printed = run("judge", "--resume", long_name)
    assert printed.splitlines()[-1] == f"Print it with: cbc ruling {long_name}"


# --- Cost wording ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("spent", "unpriced", "sent", "said"),
    [
        (0.0, 1, 1, "unpriced (1 request to a model with no listed price)"),
        (0.0, 3, 3, "unpriced (3 requests to a model with no listed price)"),
        (0.0622, 0, 2, "about $0.0622 for 2 requests"),
        (0.0311, 0, 1, "about $0.0311 for 1 request"),
        (
            0.0933,
            3,
            3,
            "about $0.0933 for 3 requests, not counting what 3 of them spent on a model with "
            "no listed price",
        ),
        (
            0.0311,
            1,
            1,
            "about $0.0311 for 1 request, not counting what it spent on a model with no listed "
            "price",
        ),
        (
            0.0622,
            1,
            3,
            "about $0.0622 for 3 requests, not counting what 1 of them spent on a model with "
            "no listed price",
        ),
    ],
)
def test_a_cost_is_said_by_one_set_of_rules(spent, unpriced, sent, said):
    assert ruling.spend_words(spent, unpriced, sent) == said


def test_a_priced_attempt_before_an_unpriced_fallback_is_never_denied(tmp_path, sitting):
    # Each request ran on Opus 5.6 first (9,000 in, 6,000 out: $0.156), then fell back to a
    # model with no listed price. Three such requests: $0.468, every one partly unpriced.
    attempts = [
        attempt("message", "claude-opus-5-6", 9_000, 6_000),
        attempt("fallback_message", "claude-unlisted-0", 9_000, 1_500),
    ]

    def fell_back(body):
        return label_biased(body) | {"model": "claude-unlisted-0", "iterations": attempts}

    server = JudgeServer(then=fell_back)
    code, printed, out = judged(tmp_path, sitting, server, "--fallbacks", "--out", "f.json")
    assert code == 0
    assert ruling.cost(ruling.load("f.json")) == (pytest.approx(0.468), 3)
    assert (
        "Cost: about $0.4680 for 3 requests, not counting what 3 of them spent on a model with "
        "no listed price." in flat(printed)
    )
    assert "None of the" not in printed


# --- Flags ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("command", ["judge", "debate"])
def test_a_cost_limit_of_minus_0_is_printed_as_0(tmp_path, sitting, command):
    server = JudgeServer(then=label_biased)
    if command == "judge":
        args = ["judge", str(sitting), "--max-cost", "-0"]
    else:
        args = ["debate", "This house would test.", "--out", "s.json", "--max-cost", "-0"]
    code, printed = run(*args, client=server.client())
    assert code == 0
    assert "$-0" not in printed
    assert "$0.00 (--max-cost)" in flat(printed)
    assert server.requests == []


def test_a_cost_limit_of_0_prints_the_ceiling_and_sends_nothing(tmp_path, sitting):
    server = JudgeServer(then=label_biased)
    code, printed = run("judge", "sitting.json", "--max-cost", "0", client=server.client())
    assert code == 0
    assert re.search(r"At most about \$\d+\.\d+ for the rulings to come\.", flat(printed))
    assert "Stopped before the first ruling" in printed
    assert server.requests == []
    assert list(tmp_path.rglob("*.json")) == [tmp_path / "sitting.json"]
    assert [path for path in tmp_path.rglob("*") if path.is_file()] == [tmp_path / "sitting.json"]


@pytest.mark.parametrize(
    ("flag", "said"),
    [
        ("--out", "--out names no file. Leave it out, or name the ruling file."),
        ("--model", "--model names no model. Leave it out, or name the judge's model."),
    ],
)
def test_an_empty_out_or_model_is_refused(tmp_path, sitting, flag, said):
    server = JudgeServer(then=label_biased)
    code, printed = run("judge", "sitting.json", flag, "", client=server.client())
    assert (code, flat(printed)) == (2, said)
    assert server.requests == []
    assert not Path("rulings").exists()
    partial = unfinished_file(tmp_path, sitting)
    code, printed = run("judge", "--resume", partial, flag, "", client=server.client())
    assert (code, flat(printed)) == (2, flat(RESUME_KEEPS_ITS_RULING))
    assert server.requests == []


# --- Self-judging through a fallback --------------------------------------------------------------


def spoken_by(sitting_bytes, model):
    record = json.loads(sitting_bytes)
    for speech in record["speeches"]:
        speech["model"] = model
    return record


@pytest.mark.parametrize("target", FALLBACK_TARGETS["claude-opus-5-6"])
def test_a_judge_that_may_fall_back_to_a_speaker_is_refused(tmp_path, sitting_bytes, target):
    record = spoken_by(sitting_bytes, target)
    code, printed, out, server = judged_record(tmp_path, record, "--fallbacks")
    assert code == 2
    assert flat(printed) == (
        f"With --fallbacks, claude-opus-5-6 may fall back to {target}, which spoke in this "
        "sitting, so a ruling could be made on its own words. Leave out --fallbacks, choose "
        "another judge with --model, or allow it with --let-a-speaker-judge."
    )
    assert server.requests == []
    assert not out.exists()
    # Without fallbacks the judge itself did not speak, so it may judge.
    code, _, _, server = judged_record(tmp_path, record)
    assert (code, len(server.requests)) == (0, 3)
    flags = ("--fallbacks", "--let-a-speaker-judge", "--out", "let.json", "--effort", "medium")
    code, _, _, server = judged_record(tmp_path, record, *flags)
    assert (code, len(server.requests)) == (0, 3)


def test_the_fallback_targets_are_the_ones_the_docs_list():
    # Checked against the API docs on 2026-12-22.
    assert FALLBACK_TARGETS["claude-opus-5-6"] == (
        "claude-opus-5-5",
        "claude-opus-5",
        "claude-opus-4-8",
    )
    assert FALLBACK_TARGETS["claude-fable-5-2"] == (
        "claude-fable-5-1",
        "claude-opus-4-8",
        "claude-opus-5",
    )
    assert FALLBACK_TARGETS["claude-sonnet-5-6"] == ("claude-sonnet-5-5", "claude-sonnet-5")


def test_a_speaker_met_only_in_an_attempt_is_said_so(made):
    sheet_file, _ = made
    spoke = sheet_file["record"]["speakers"][0]
    sheet_file["rulings"][1]["asked"][0]["iterations"] = [
        {"type": "message", "model": spoke, "usage": {"input_tokens": 1}},
        {"type": "fallback_message", "model": "stand-in-judge", "usage": {"input_tokens": 1}},
    ]
    assert ruling.faults(sheet_file) == []
    out = io.StringIO()
    ruling.show(sheet_file, out)
    shown = flat(out.getvalue())
    assert (
        f"Ruling 2 was first tried on {spoke}, a model that spoke in the sitting, before a "
        "fallback." in shown
    )
    assert "Ruling 1 was" not in shown


# --- Words ----------------------------------------------------------------------------------------


def test_the_speaker_judge_notice_is_printed_only_when_a_speaker_judged(tmp_path, sitting):
    flags = ("--let-a-speaker-judge", "--model", "claude-fable-5-1")
    code, printed, out = judged(tmp_path, sitting, JudgeServer(then=label_biased), *flags)
    assert code == 0
    assert ruling.load(out)["judge"]["let_a_speaker_judge"] is True
    assert "--let-a-speaker-judge" not in printed.split("rulings to come")[1]
    assert "spoke in this sitting" not in printed


def test_judge_help_says_the_seed_can_be_given(capsys):
    with pytest.raises(SystemExit):
        main(["judge", "--help"])
    shown = flat(capsys.readouterr().out)
    assert "by a key seeded from the record's own bytes, unless --seed is given" in shown


# --- cbc replay on a record with no seats ---------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ("no seats", "it does not list its speakers, each with a name and a school"),
        ("seats of null", "it does not list its speakers, each with a name and a school"),
        ("seats that are words", "it does not list its speakers, each with a name and a school"),
        ("seats that are numbers", "it does not list its speakers, each with a name and a school"),
        ("a seat with no school", "it does not list its speakers, each with a name and a school"),
        ("a speech by a list", "speech 4 names no speaker or no round"),
    ],
)
def test_a_record_that_cannot_be_replayed_is_said_so(tmp_path, sitting_bytes, change, why):
    record = json.loads(sitting_bytes)
    if change == "no seats":
        del record["seats"]
    elif change == "seats of null":
        record["seats"] = None
    elif change == "seats that are words":
        record["seats"] = "Broad, Cicero and Omnibus"
    elif change == "seats that are numbers":
        record["seats"] = [1, 2, 3]
    elif change == "a seat with no school":
        del record["seats"][0]["school"]
    else:
        record["speeches"][3]["seat"] = ["Cicero"]
    save(record, tmp_path / "odd.json")
    code, printed = run("replay", "odd.json")
    assert (code, flat(printed)) == (1, f"The record in odd.json cannot be replayed: {why}.")
    # verify reads the speeches and their pins, which still hold, and says so plainly.
    code, printed = run("verify", "odd.json")
    assert code == 0
    assert printed.startswith("the record holds:")
    assert "Traceback" not in printed


# --- Version 0.4.0 --------------------------------------------------------------------------------


def test_the_version_is_the_same_in_the_package_the_project_and_the_lock(made):
    import tomllib

    import cbc

    assert cbc.__version__ == "0.4.0"
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["version"] == cbc.__version__
    locked = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    (own,) = [package for package in locked["package"] if package["name"] == "cbc"]
    assert own["version"] == cbc.__version__
    sheet_file, _ = made
    assert sheet_file["producer"] == {"name": "cbc", "version": "0.4.0", "runner": "local"}


# --- The freeze is described truly ----------------------------------------------------------------


def test_no_text_says_a_frozen_file_is_changed_by_writing_a_new_one():
    texts = [ROOT / "README.md", ROOT / "docs" / "judging-plan.md", *ROOT.glob("src/cbc/*.py")]
    for path in texts:
        words = flat(path.read_text(encoding="utf-8")).replace("# ", "")
        assert "new file under a new name" not in words, path
        assert "new file with a new name" not in words, path


def test_the_freeze_ends_when_the_first_live_judging_begins():
    # A live judging shows its winner before any commit, so the three files are
    # frozen from the moment the first live judging begins, not from a commit after it.
    readme = flat((ROOT / "README.md").read_text(encoding="utf-8"))
    plan = flat((ROOT / "docs" / "judging-plan.md").read_text(encoding="utf-8"))
    code = flat((ROOT / "src" / "cbc" / "judge.py").read_text(encoding="utf-8")).replace("# ", "")
    for words in (readme, plan, code):
        assert "may change only until the first live judging begins" in words
        assert "before any `cbc judge` on a live record" in words
        assert "a new card that pins them" in words
    texts = [ROOT / "README.md", *ROOT.glob("docs/*.md"), *ROOT.glob("src/cbc/*.py")]
    for path in texts:
        words = flat(path.read_text(encoding="utf-8")).replace("# ", "")
        assert "before the first ruling is committed" not in words, path


# --- The plan and the README say what was decided -------------------------------------------------


def readme_section(heading):
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    start = text.index(heading)
    end = text.find("\n## ", start + 1)
    return text[start : None if end < 0 else end]


def test_the_readme_puts_the_readers_own_pick_before_the_judge():
    section = readme_section("## ⚖️ Judging a sitting")
    order = [
        section.index("uv run cbc replay"),
        section.index("commit it"),
        section.index("uv run cbc judge sittings/"),
        section.index("uv run cbc ruling"),
        section.index("uv run cbc tally"),
    ]
    assert order == sorted(order)
    words = flat(section)
    assert "--max-cost 0" in words
    assert "$2.00" in words
    assert "rulings/<record name>.<model>.json" in words
    assert "cbc judge --resume" in words
    assert "on a judge model whose price the program lists" in words
    assert "it can be above the limit" in words
    assert "about a dollar" not in words


def test_the_plan_says_what_cbc_tally_counts_and_that_the_human_read_comes_first():
    plan = flat((ROOT / "docs" / "judging-plan.md").read_text(encoding="utf-8"))
    assert "`cbc tally` prints every figure below" in plan
    assert "Only sittings on a docket motion are counted; any other is listed apart" in plan
    assert (
        "One file counts for each sitting, and one judge, one model at one effort, for each "
        "tally" in plan
    )
    assert "the tally lists it apart (rule 1 above)" in plan
    assert "when a ruling is not yet made" in plan
    assert (
        "writes it down in their own words in `rulings/<record name>.pick.md` (the record's "
        "file name without `.json`) and commits it before running `cbc judge`" in plan
    )
    assert "a declined request may be run again on another model" in plan
    assert "a model it may fall back to spoke" in plan


def test_the_readme_calls_a_speaker_a_speaker_and_a_seat_a_letter():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "The three seats" not in text
    assert "## 🎭 The three speakers" in text
    assert "| Speaker | School | How they argue |" in text
    assert "every seat is played" not in text
    assert "every speaker is played by" in text
    debate = build_parser()._subparsers._group_actions[0].choices["debate"]
    assert "the Claude model that plays every speaker" in flat(debate.format_help())


# --- Text that is not Unicode, unsafe names, and the next step to take ----------------------------


def lone_surrogate(body):
    """A consistent answer whose deciding reason holds half of a pair of UTF-16 surrogates:
    valid JSON, as the escape \\ud83d, but not text that can be written as UTF-8."""
    planned = consistent(body)
    answer = json.loads(planned["texts"][0])
    answer["deciding_reason"] = "Seat A wins \ud83d by the stand-in's rule."
    return ruled(answer)


def test_text_that_is_not_valid_unicode_is_unreadable():
    with pytest.raises(judge.Unreadable) as caught:
        judge.read_answer('{"winner": "\\ud83d"}')
    assert caught.value.faults == ["the answer holds text that is not valid Unicode"]


def test_an_answer_holding_text_that_is_not_unicode_is_asked_again(tmp_path, sitting):
    server = JudgeServer(consistent, lone_surrogate, then=consistent, model="claude-opus-5-6")
    code, printed, out = judged(tmp_path, sitting, server)
    assert code == 0
    assert len(server.requests) == 4
    kept = ruling.load(out)
    assert [made["state"] for made in kept["rulings"]] == ["ruled", "ruled", "ruled"]
    assert kept["rulings"][1]["asked"][0]["faults"] == [
        "the answer holds text that is not valid Unicode"
    ]
    assert not Path(f"{out}.tmp").exists()


def test_a_save_that_fails_on_text_is_rescued_like_one_that_fails_on_the_disk(
    tmp_path, sitting, monkeypatch
):
    raised = UnicodeEncodeError("utf-8", "\ud83d", 0, 1, "surrogates not allowed")
    saves_that_fail(monkeypatch, 2, raised)
    code, printed, out = judged(tmp_path, sitting, opus_judge())
    assert code == 1
    shown = flat(printed)
    assert (
        f"The ruling file could not be saved to {out}: it holds text that cannot be written "
        "as UTF-8." in shown
    )
    assert "\ud83d" not in printed
    assert len(ruling.load("ruling.rescued.json")["rulings"]) == 2
    assert carry_on_lines(printed) == ["Carry on with: cbc judge --resume ruling.rescued.json"]


def test_a_record_whose_file_name_holds_a_control_character_is_refused_before_any_request(
    tmp_path, sitting
):
    sitting.rename(tmp_path / "sit\tting.json")
    server = JudgeServer(then=label_biased)
    code, printed = run(
        "judge", "sit\tting.json", "--out", "r.json", "--max-cost", "0.03", client=server.client()
    )
    assert (code, flat(printed)) == (
        2,
        "The record's file name holds a control character, so a ruling on it could not be "
        "read back. Rename the record, then judge it.",
    )
    assert server.requests == []
    assert not Path("r.json").exists()


def test_a_name_too_long_for_the_folder_is_refused_before_any_request(tmp_path, sitting):
    # The draft has a short name of its own, so a folder where an older save put its draft
    # is in nobody's way, and a name as long as the folder allows is saved.
    Path("r.json.tmp").mkdir()
    longest = os.pathconf(".", "PC_NAME_MAX")
    fits = "q" * (longest - len(".json")) + ".json"
    # Each at an effort of its own, so neither is refused as the same judging again.
    for name, effort in (("r.json", "high"), (fits, "medium")):
        server = JudgeServer(then=label_biased)
        args = ("judge", "sitting.json", "--out", name, "--effort", effort)
        code, printed = run(*args, client=server.client())
        assert (code, len(ruling.load(name)["rulings"])) == (0, 3), name
    server = JudgeServer(then=label_biased)
    too_long = "q" + fits
    args = ("judge", "sitting.json", "--out", too_long, "--effort", "low")
    code, printed = run(*args, client=server.client())
    assert (code, flat(printed)) == (
        2,
        "The ruling file's name is too long for this folder. Name a shorter file with --out.",
    )
    assert server.requests == []
    assert [path.name for path in tmp_path.glob("*.tmp")] == ["r.json.tmp"]


def test_a_seat_whose_name_is_a_list_is_refused_in_plain_words(tmp_path, sitting_bytes):
    record = json.loads(sitting_bytes)
    record["seats"][0]["name"] = ["Broad"]
    assert verify(record) == []
    code, printed, out, server = judged_record(tmp_path, record)
    assert (code, flat(printed)) == (
        2,
        "The record does not list three different speakers, so it cannot be judged.",
    )
    assert server.requests == []


def test_an_empty_resume_or_record_is_refused(tmp_path, sitting):
    server = JudgeServer(then=label_biased)
    code, printed = run(
        "judge", "sitting.json", "--resume", "", "--out", "x1.json", client=server.client()
    )
    assert (code, flat(printed)) == (2, flat(RESUME_KEEPS_ITS_RULING))
    code, printed = run("judge", "--resume", "", client=server.client())
    assert (code, flat(printed)) == (
        2,
        "--resume names no ruling file. Name the ruling file to carry on.",
    )
    partial = unfinished_file(tmp_path, sitting)
    code, printed = run("judge", "--resume", partial, "--record", "", client=server.client())
    assert (code, flat(printed)) == (
        2,
        "--record names no file. Leave it out, or name the record that was judged.",
    )
    assert server.requests == []
    assert not Path("x1.json").exists()


def test_a_ruling_that_exists_already_says_how_to_carry_it_on_from_here(
    tmp_path, sitting_bytes, monkeypatch
):
    judged_from_another_folder(tmp_path, sitting_bytes, monkeypatch, label_biased, failure(529))
    server = opus_judge()
    code, printed = run("judge", "../x/s.json", "--out", "r.json", client=server.client())
    assert code == 2
    last = printed.splitlines()[-1]
    assert last == "Carry on with: cbc judge --resume r.json --record ../x/s.json"
    assert server.requests == []
    command = shlex.split(last.removeprefix("Carry on with: "))
    code, printed = run(*command[1:], client=server.client())
    assert code == 0
    # Once the file holds every ruling, the command prints it, and says that judging the
    # sitting again by the same judge would never count, under any name.
    sent = len(server.requests)
    for out in ("r.json", "other.json"):
        code, printed = run("judge", "../x/s.json", "--out", out, client=server.client())
        assert code == 2
        assert "Print it with: cbc ruling r.json" in printed.splitlines()
        assert flat(printed) == (
            "r.json holds a judging of this sitting by the same judge, claude-opus-5-6 at "
            "effort high, under the same rubric and instructions: 3 of 3 rulings. cbc tally "
            "counts only the first judging of a sitting, so a new judging by this judge would "
            "be paid for and never counted. It is finished. Print it with: cbc ruling r.json "
            "Another model (--model) may still judge the sitting, or another effort (--effort, "
            "with --out naming a new .json file in rulings/): the tally lists those rulings under "
            "their own judge."
        )
        assert "Name another file with --out" not in printed
    # Another judge, here another effort, is offered --out, since its judging can count.
    code, printed = run(
        "judge", "../x/s.json", "--out", "r.json", "--effort", "low", client=server.client()
    )
    assert code == 2
    assert flat(printed) == (
        "r.json already exists. Name another file with --out. Print it with: cbc ruling r.json"
    )
    assert len(server.requests) == sent


def test_a_third_ruling_printed_between_the_markers_is_to_be_printed_not_carried_on(
    tmp_path, sitting, monkeypatch
):
    saves_that_fail(monkeypatch, 3, PermissionError(13, "Permission denied"))

    def no_file(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("cbc.cli.open", no_file, raising=False)
    code, printed, out = judged(tmp_path, sitting, opus_judge())
    assert code == 1
    lines = printed.splitlines()
    shown = flat("\n".join(lines[lines.index(RESCUE_ENDS) + 1 :]))
    assert (
        "Every ruling is printed above, between the two marker lines. Save those lines as a "
        f"file named ruling.rescued.json, never over {out}, then print it with cbc ruling and "
        f"the file's name. {cli_module.MOVE_INTO_RULINGS} Move it with: mv -n "
        "ruling.rescued.json rulings/" in shown
    )
    assert "--resume" not in shown


def test_the_messages_for_a_missing_key_fit_the_terminal(tmp_path, sitting, monkeypatch):
    for text in (cli_module.NO_KEY, JUDGE_NO_KEY):
        assert max(len(line) for line in text.splitlines()) <= WIDTH
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL"):
        monkeypatch.delenv(name, raising=False)

    def unauthorized(request):
        error = {"type": "authentication_error", "message": "invalid x-api-key"}
        return httpx2.Response(401, json={"type": "error", "error": error})

    transport = httpx2.MockTransport(unauthorized)
    keyless = anthropic.Anthropic(
        base_url="https://stand-in.invalid",
        http_client=httpx2.Client(transport=transport),
        max_retries=0,
    )
    rejected = anthropic.Anthropic(
        api_key="not-a-real-key",
        base_url="https://stand-in.invalid",
        http_client=httpx2.Client(transport=transport),
        max_retries=0,
    )
    for client in (keyless, rejected):
        code, printed = run("judge", "sitting.json", "--out", "r.json", client=client)
        assert code == 2
        assert JUDGE_NO_KEY in printed
        fits_the_terminal(printed)
    # Only the second client sent a key, so only it has a reason of Claude's to print.
    assert f"Claude's own reason: invalid x-api-key\n{JUDGE_NO_KEY}" in printed


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ("a speech with no model", "speech 4 names no model or no usage"),
        ("a speech with no usage", "speech 4 names no model or no usage"),
    ],
)
def test_a_speech_with_no_model_or_usage_cannot_be_replayed(tmp_path, sitting_bytes, change, why):
    record = json.loads(sitting_bytes)
    del record["speeches"][3]["model" if "model" in change else "usage"]
    save(record, tmp_path / "odd.json")
    code, printed = run("replay", "odd.json")
    assert (code, flat(printed)) == (1, f"The record in odd.json cannot be replayed: {why}.")


def test_a_ruling_whose_record_is_not_found_names_record_in_its_command(
    tmp_path, sitting_bytes, monkeypatch
):
    judged_from_another_folder(tmp_path, sitting_bytes, monkeypatch, label_biased, failure(529))
    code, printed = run("ruling", "r.json")
    assert code == 0
    assert "\nCarry it on with: cbc judge --resume r.json --record RECORD\n" in printed
    assert "Name the record with --record." in flat(printed)


def test_an_unfinished_sitting_names_its_own_path_in_the_command_to_finish_it(
    tmp_path, sitting_bytes
):
    record = json.loads(sitting_bytes)
    del record["speeches"][3:]
    code, printed, out, server = judged_record(tmp_path, record)
    assert code == 2
    assert printed.splitlines()[-1] == "Finish it first with: cbc debate --resume changed.json"


def test_a_stop_at_the_cost_limit_labels_its_command_as_one_with_a_higher_limit(tmp_path, sitting):
    server = JudgeServer(then=label_biased, model="claude-opus-5-6")
    code, printed, out = judged(tmp_path, sitting, server, "--max-cost", "0.03")
    assert code == 0
    offered = HIGHER_LIMIT.fullmatch(printed.splitlines()[-1])
    assert offered and offered[1].startswith(f"cbc judge --resume {out} --max-cost ")
    assert float(offered[2]) > 0.03


def test_a_stop_at_the_cost_limit_with_no_estimate_still_offers_a_limit_that_carries_on(
    tmp_path, sitting, monkeypatch
):
    # A fallback model with no listed price leaves the rest unestimated: the limit offered is
    # what was spent plus another default allowance, $0.0311 + $2.00, to the cent.
    monkeypatch.setattr(cli_module, "FALLBACK_TARGETS", {"claude-opus-5-6": ("claude-unlisted",)})
    server = JudgeServer(then=label_biased, model="claude-opus-5-6")
    code, printed, out = judged(tmp_path, sitting, server, "--fallbacks", "--max-cost", "0.03")
    assert code == 0
    assert "may fall back to a model with no listed price" in flat(printed)
    offered = HIGHER_LIMIT.fullmatch(printed.splitlines()[-1])
    assert offered and offered[2] == "2.04"
    again = JudgeServer(then=label_biased, model="claude-opus-5-6")
    code, printed = run(*shlex.split(offered[1])[1:], client=again.client())
    assert code == 0
    assert len(again.requests) == 2


def test_a_ruling_stopped_at_the_cost_limit_is_said_so_where_it_has_no_verdict(tmp_path, sitting):
    # The second ruling's first answer is not JSON, and its retry would pass the limit:
    # two replies on Claude Opus 5.6 cost $0.0622, past $0.05.
    server = JudgeServer(label_biased, reply("no"), then=label_biased, model="claude-opus-5-6")
    code, printed, out = judged(tmp_path, sitting, server, "--max-cost", "0.05")
    assert code == 0
    kept = ruling.load(out)
    assert ruling.compare(kept, ruling.SWAP)["why"] == (
        "ruling 2 was stopped at the cost limit before a retry"
    )


def test_an_unpriced_judge_says_only_0_stops_it():
    said = cli_module.judge_ceiling(
        {"speeches": []}, [], SETTINGS | {"model": "claude-unlisted-0"}, "", 0.0
    )
    assert flat(said) == (
        "There is no listed price for claude-unlisted-0, so no cost can be estimated and "
        "--max-cost cannot stop this judging once it has begun (--max-cost 0 sends nothing)."
    )


FIRST_SITTINGS = ("first-sitting-haiku-5-5.json", "first-sitting-fable-5-2.json")


def test_the_first_sittings_stay_judgeable_without_being_judged():
    # Only read: no transcript is built, no key made and no request sent.
    targets = set(FALLBACK_TARGETS[judge.DEFAULT_JUDGE])
    for name in FIRST_SITTINGS:
        path = ROOT / "sittings" / name
        assert path.is_file(), name
        record = json.loads(path.read_text(encoding="utf-8"))
        assert verify(record) == [], path.name
        assert judge.unfinished(record) is None, path.name
        assert judge.seat_names(record) == NAMES, path.name
        assert not targets & set(judge.speakers(record)), path.name


@pytest.mark.parametrize("name", FIRST_SITTINGS)
def test_a_test_that_tried_to_judge_a_real_sitting_would_fail(name):
    # A fixture stands guard: it stops judge.build_request and judge.rule on a real sitting
    # before any request is sent. Building the transcript, as the check of a committed ruling
    # does, is reading, not judging, and is allowed.
    record = json.loads((ROOT / "sittings" / name).read_text(encoding="utf-8"))
    key = dict(zip("ABC", NAMES, strict=True))
    with pytest.raises(AssertionError, match="a test tried to judge a real sitting"):
        judge.build_request(record, key, DEFAULTS, judge.rubric_text())
    with pytest.raises(AssertionError, match="a test tried to judge a real sitting"):
        judge.rule(object(), record, key, DEFAULTS, judge.rubric_text())


def stopped_by_the_guard(call):
    with pytest.raises(AssertionError, match="a test tried to judge a real sitting"):
        call()


def test_the_guard_on_rule_reads_the_record_itself(sitting_bytes, monkeypatch):
    # The guard on judge.rule must stop a real sitting by itself, before rule builds anything
    # or reaches build_request, and whether the record is passed by position or by name. A
    # stand-in sitting is marked as real here, so no real sitting is touched.
    import conftest

    record = json.loads(sitting_bytes)
    monkeypatch.setattr(conftest, "real_sittings", lambda: frozenset({judge.sitting_of(record)}))
    reached = []
    monkeypatch.setattr(judge, "build_request", lambda *args, **kwargs: reached.append(1))
    monkeypatch.setattr(judge, "transcript", lambda *args, **kwargs: reached.append(1))
    key = first_key(sitting_bytes)
    rubric = judge.rubric_text()
    stopped_by_the_guard(lambda: judge.rule(object(), record, key, DEFAULTS, rubric))
    stopped_by_the_guard(
        lambda: judge.rule(
            client=object(), record=record, key=key, settings=DEFAULTS, rubric=rubric
        )
    )
    assert reached == []


def test_the_guard_on_build_request_reads_the_record_by_name_too(sitting_bytes, monkeypatch):
    import conftest

    record = json.loads(sitting_bytes)
    monkeypatch.setattr(conftest, "real_sittings", lambda: frozenset({judge.sitting_of(record)}))
    key = first_key(sitting_bytes)
    rubric = judge.rubric_text()
    stopped_by_the_guard(
        lambda: judge.build_request(record=record, key=key, settings=DEFAULTS, rubric=rubric)
    )


def test_the_readme_says_names_are_hidden_only_as_written():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "every speaker's name replaced" not in readme
    assert "each speaker's name, as written, replaced by a seat letter" in readme
    not_yet = readme_section("What it does not do yet")
    assert "A name is hidden only as written" in not_yet


# --- Names, rescued text, and settings that change nothing ----------------------------------------


def test_a_record_whose_file_name_is_not_utf8_is_refused_before_any_request(tmp_path, sitting):
    # A name with a byte that is not UTF-8 reaches Python as a lone surrogate.
    name = "sit\udcffting.json"
    sitting.rename(tmp_path / name)
    assert os.fsencode(name) == b"sit\xffting.json"
    server = JudgeServer(then=label_biased)
    code, printed = run("judge", name, "--out", "r.json", client=server.client())
    assert (code, flat(printed)) == (
        2,
        "The record's file name is not valid UTF-8, so no ruling on it could be saved. Rename "
        "the record, then judge it.",
    )
    assert server.requests == []
    assert not Path("r.json").exists()
    assert not Path("r.json.tmp").exists()


def test_a_ruling_utf8_cannot_hold_is_rescued_written_as_json_escapes(
    tmp_path, sitting, monkeypatch
):
    # No path reaches this with a record cbc accepts: an answer holding half a surrogate pair
    # is asked again, and a record holding such text, or so named, is refused before any
    # request. So the check in read_answer is taken out here, and the second answer goes into
    # the file as it came. ruling.save then fails on it.
    def without_the_unicode_check(text):
        answer = json.loads(text)
        faults = judge.answer_faults(answer)
        if faults:
            raise judge.Unreadable(faults)
        return answer

    monkeypatch.setattr(judge, "read_answer", without_the_unicode_check)
    server = JudgeServer(consistent, lone_surrogate, then=consistent, model="claude-opus-5-6")
    code, printed, out = judged(tmp_path, sitting, server)
    assert code == 1
    assert len(server.requests) == 2
    shown = flat(printed)
    assert (
        f"The ruling file could not be saved to {out}: it holds text that cannot be written "
        "as UTF-8." in shown
    )
    rescued = Path("ruling.rescued.json")
    assert f"Every ruling made so far (2 of 3) is kept in {rescued} instead." in shown
    assert "\ud83d" not in printed
    written = rescued.read_bytes()
    assert written.isascii()
    assert b"\\ud83d" in written
    kept = ruling.load(rescued)
    assert len(kept["rulings"]) == 2
    assert kept["rulings"][1]["answer"]["deciding_reason"] == (
        "Seat A wins \ud83d by the stand-in's rule."
    )
    assert carry_on_lines(printed) == [f"Carry on with: cbc judge --resume {rescued}"]


def test_an_existing_ruling_on_another_record_names_it_and_offers_no_command(
    tmp_path, sitting_bytes, monkeypatch
):
    # r.json is an unfinished ruling on ../x/s.json, made from work/.
    judged_from_another_folder(tmp_path, sitting_bytes, monkeypatch, label_biased, failure(529))
    (tmp_path / "y").mkdir()
    other = json.loads(sitting_bytes)
    other["started"] = "2026-11-19T19:00:00Z"
    save(other, tmp_path / "y" / "t.json")
    server = opus_judge()
    code, printed = run("judge", "../y/t.json", "--out", "r.json", client=server.client())
    assert (code, flat(printed)) == (
        2,
        "r.json already exists. It is an unfinished ruling on another record, s.json, not on "
        "../y/t.json. Name another file with --out.",
    )
    assert "Carry on" not in printed
    assert server.requests == []
    # The record it judged, given by another path, is named in the command, which works.
    shutil.copy(tmp_path / "x" / "s.json", tmp_path / "y" / "same.json")
    code, printed = run("judge", "../y/same.json", "--out", "r.json", client=server.client())
    assert code == 2
    last = printed.splitlines()[-1]
    assert last == "Carry on with: cbc judge --resume r.json --record ../y/same.json"
    assert server.requests == []
    code, _ = run(*shlex.split(last.removeprefix("Carry on with: "))[1:], client=server.client())
    assert code == 0
    assert len(ruling.load("r.json")["rulings"]) == 3


@pytest.mark.parametrize("model", ["claude-haiku-5-5", "claude-opus-5"])
def test_fallbacks_for_a_judge_with_none_says_it_changes_nothing(tmp_path, sitting, model):
    assert model not in MODELS_WITH_FALLBACK
    server = JudgeServer(then=label_biased)
    code, printed, out = judged(tmp_path, sitting, server, "--model", model, "--fallbacks")
    assert code == 0
    said = f"{model} has no server-side fallback here, so --fallbacks changes nothing."
    lines = printed.splitlines()
    # One plain line, wrapped at the terminal's width, before the ceiling.
    assert flat("\n".join(lines[: len(textwrap.wrap(said, WIDTH))])) == said
    assert flat(printed).index(said) < flat(printed).index("3 rulings to come")
    fits_the_terminal(printed)
    # Nothing asks for a fallback, and the file keeps the flag as it was given.
    assert all("fallbacks" not in body for body in server.bodies())
    assert ruling.load(out)["judge"]["fallbacks"] is True


def test_fallbacks_for_a_judge_with_them_prints_no_such_line(tmp_path, sitting):
    code, printed, _ = judged(tmp_path, sitting, opus_judge(), "--fallbacks")
    assert code == 0
    assert "changes nothing" not in printed
    # Nor does a judge with none when --fallbacks is not given.
    server = JudgeServer(then=label_biased)
    flags = ("--out", "h.json", "--model", "claude-haiku-5-5")
    code, printed = run("judge", "sitting.json", *flags, client=server.client())
    assert code == 0
    assert "changes nothing" not in printed


def test_the_readme_and_the_plan_say_where_the_readers_own_pick_goes():
    section = readme_section("## ⚖️ Judging a sitting")
    words = flat(section)
    assert "rulings/<record name>.pick.md" in words
    assert "in your own words" in words
    assert words.index("rulings/<record name>.pick.md") < words.index("uv run cbc judge sittings/")
    plan = flat((ROOT / "docs" / "judging-plan.md").read_text(encoding="utf-8"))
    human = plan[plan.index("## The human read") :]
    assert "`rulings/<record name>.pick.md`" in human


def test_the_readme_names_the_judge_a_tally_counts():
    words = flat(readme_section("## ⚖️ Judging a sitting"))
    assert "uv run cbc tally rulings/*.json" in words
    assert "--judge" in words[words.index("uv run cbc tally") :]


# --- Records UTF-8 cannot hold, and what a stopped judging says -----------------------------------


def write_escaped(path, record):
    """Write a record as JSON escapes, so text UTF-8 cannot hold is kept in the file."""
    Path(path).write_text(json.dumps(record, indent=2) + "\n", encoding="ascii")


@pytest.mark.parametrize("where", ["motion", "model"])
def test_a_record_holding_text_utf8_cannot_hold_is_refused_before_any_request(
    tmp_path, sitting_bytes, where
):
    record = json.loads(sitting_bytes)
    if where == "motion":
        for speech in record["speeches"]:
            for segment in speech["segments"]:
                segment["pins"] = []
        record["motion"] += " \udcff"
        record["motion_sentences"] = split(record["motion"])
    else:
        for speech in record["speeches"]:
            speech["model"] += "\udcff"
    assert verify(record) == []
    write_escaped("rec.json", record)
    server = opus_judge()
    code, printed = run("judge", "rec.json", "--out", "r.json", client=server.client())
    assert (code, flat(printed)) == (
        2,
        "The record in rec.json does not hold: it holds text that cannot be written as UTF-8",
    )
    assert server.requests == []
    assert not Path("r.json").exists()
    assert list(tmp_path.glob("*.rescued*")) == []


def test_resume_refuses_a_ruling_file_holding_text_utf8_cannot_hold(tmp_path, sitting):
    name = unfinished_file(tmp_path, sitting)
    sheet = ruling.load(name)
    sheet["producer"]["runner"] = "local\udcff"
    Path(name).write_text(json.dumps(sheet, indent=2) + "\n", encoding="ascii")
    server = opus_judge()
    code, printed = run("judge", "--resume", name, client=server.client())
    assert (code, flat(printed)) == (
        2,
        f"The ruling in {name} does not hold: it holds text that cannot be written as UTF-8",
    )
    assert server.requests == []
    assert list(tmp_path.glob("*.rescued*")) == []


def test_an_existing_ruling_on_a_record_changed_in_place_says_it_changed(tmp_path, sitting):
    server = opus_judge()
    code, _ = run("judge", "sitting.json", "--max-cost", "0.03", client=server.client())
    assert code == 0
    record = json.loads(sitting.read_bytes())
    record["started"] = "2026-11-19T19:00:00Z"
    save(record, sitting)
    default = "rulings/sitting.claude-opus-5-6.json"
    for flags in ([], ["--out", default]):
        code, printed = run("judge", "sitting.json", *flags, client=server.client())
        assert (code, flat(printed)) == (
            2,
            f"{default} already exists. It is an unfinished ruling on sitting.json, but that "
            "record has changed since it was judged (its SHA-256 differs). Name another file "
            "with --out.",
        )
        assert "another record" not in printed
    assert len(server.requests) == 1


def test_an_existing_ruling_on_another_record_of_the_same_name_offers_no_command(
    tmp_path, sitting_bytes
):
    for folder, started in (("a", "2026-11-18T19:00:00Z"), ("b", "2026-11-19T19:00:00Z")):
        record = json.loads(sitting_bytes)
        record["started"] = started
        (tmp_path / folder).mkdir()
        save(record, tmp_path / folder / "s.json")
    server = opus_judge()
    code, _ = run("judge", "a/s.json", "--max-cost", "0.03", client=server.client())
    assert code == 0
    code, printed = run("judge", "b/s.json", client=server.client())
    assert (code, flat(printed)) == (
        2,
        "rulings/s.claude-opus-5-6.json already exists. It is an unfinished ruling on another "
        "record, a/s.json, not on b/s.json. Name another file with --out.",
    )
    assert "Carry on" not in printed
    assert len(server.requests) == 1


def test_resume_says_a_record_that_is_there_but_unreadable_could_not_be_read(tmp_path, sitting):
    name = unfinished_file(tmp_path, sitting)
    sitting.rename("moved.json")
    Path("sitting.json").mkdir()
    server = opus_judge()
    code, printed = run("judge", "--resume", name, client=server.client())
    assert (code, flat(printed)) == (
        2,
        "The record this ruling was made from, sitting.json, is there but could not be read: "
        "Is a directory. Name the record with --record.",
    )
    assert server.requests == []


def no_line_twice_in_a_row(printed):
    lines = printed.splitlines()
    assert all(a != b for a, b in zip(lines, lines[1:], strict=False) if a.strip()), printed


def test_a_ruling_that_could_not_be_saved_names_its_file_once(tmp_path, sitting, monkeypatch):
    saves_that_fail(monkeypatch, 2, KeyboardInterrupt())
    code, printed, out = judged(tmp_path, sitting, opus_judge())
    assert code == 1
    assert (
        f"Ruling 2 was paid for but could not be saved in {out}. That file still holds the 1 "
        "ruling made before it." in flat(printed)
    )
    assert flat(printed).count(f"{out} holds") == 0
    no_line_twice_in_a_row(printed)


def test_a_long_default_name_is_not_printed_twice_when_a_save_fails(
    tmp_path, sitting_bytes, monkeypatch
):
    from cbc.cli import default_path

    record = default_path("This house believes " + "a very long motion " * 4, NOW)
    record.parent.mkdir()
    record.write_bytes(sitting_bytes)
    out = ruling_path(str(record), judge.DEFAULT_JUDGE)
    rescued = out.stem + ".rescued.json"
    assert len(str(out)) > WIDTH
    saves_that_fail(monkeypatch, 2, KeyboardInterrupt())
    code, printed = run("judge", str(record), client=opus_judge().client())
    assert code == 1
    no_line_twice_in_a_row(printed)
    shown = flat(printed)
    assert f"could not be saved in {out} That file still holds the 1 ruling" in shown
    for line in printed.splitlines():
        if len(line) > WIDTH:
            alone = line.strip() in (str(out), str(record), rescued)
            assert line.startswith(COMMAND_LABELS) or alone, line


def test_a_rescue_says_to_move_it_into_rulings_under_its_own_name(tmp_path, sitting, monkeypatch):
    saves_that_fail(monkeypatch, 2, PermissionError(13, "Permission denied"))
    code, printed, out = judged(tmp_path, sitting, opus_judge())
    assert code == 1
    lines = printed.splitlines()
    assert "Carry on with: cbc judge --resume ruling.rescued.json" in lines
    assert lines[-1] == "Move it with: mv -n ruling.rescued.json rulings/"
    assert flat(printed).endswith(
        "Move it into rulings/ under its own name, so the tally sees it. Nothing there is "
        "replaced. Move it with: mv -n ruling.rescued.json rulings/"
    )
    assert f" {out}" not in lines[-1]  # never moved over the file it was rescued from
    assert lines.index("Carry on with: cbc judge --resume ruling.rescued.json") < len(lines) - 1
    fits_the_terminal(printed)


def test_every_move_a_screen_or_the_readme_gives_replaces_nothing():
    # mv is only ever printed with -n, which never replaces a file that is there.
    sources = [ROOT / "README.md", ROOT / "docs" / "judging-plan.md"]
    sources += sorted((ROOT / "src" / "cbc").glob("*.py"))
    for path in sources:
        text = path.read_text(encoding="utf-8")
        for found in re.finditer(r"\bmv (\S+)", text):
            assert found.group(1) == "-n", (path.name, text[found.start() : found.end() + 30])
    assert "mv -n" in (ROOT / "src" / "cbc" / "cli.py").read_text(encoding="utf-8")
    assert "mv -n" in (ROOT / "README.md").read_text(encoding="utf-8")


def test_a_rescue_takes_a_name_free_in_rulings_too(tmp_path, sitting, monkeypatch):
    # A rescue named r.rescued.json is in rulings/ already, so a new one takes another name,
    # and its move replaces nothing there.
    Path("rulings").mkdir()
    Path("rulings/r.rescued.json").write_text("keep me\n", encoding="utf-8")
    saves_that_fail(monkeypatch, 1, PermissionError(13, "Permission denied"))
    code, printed = run(
        "judge", "sitting.json", "--out", "rulings/r.json", client=opus_judge().client()
    )
    assert code == 1
    assert not Path("r.rescued.json").exists()
    assert len(ruling.load("r.rescued-2.json")["rulings"]) == 1
    assert printed.splitlines()[-1] == "Move it with: mv -n r.rescued-2.json rulings/"
    moved(printed.splitlines()[-1])
    assert Path("rulings/r.rescued.json").read_text(encoding="utf-8") == "keep me\n"
    assert len(ruling.load("rulings/r.rescued-2.json")["rulings"]) == 1


def moved(line):
    """Run a "Move it with:" line from a screen, as it is copied: a real mv -n."""
    command = shlex.split(line.removeprefix("Move it with: "))
    assert command[:2] == ["mv", "-n"] and command[-1] == "rulings/"
    subprocess.run(command, check=True)


def test_with_a_name_no_command_can_carry_the_move_is_said_without_one():
    assert cli_module._move_into_rulings(Path("r\x1b[2J.rescued.json")) == [
        cli_module.MOVE_INTO_RULINGS
    ]
    assert cli_module._move_into_rulings(Path("r\udcff.rescued.json")) == [
        cli_module.MOVE_INTO_RULINGS
    ]
    assert cli_module._move_into_rulings(Path("rulings/r.rescued.json")) == []
    assert cli_module._move_into_rulings(Path("r.rescued.json"))[-1] == (
        "Move it with: mv -n r.rescued.json rulings/"
    )


def test_a_judging_stopped_before_a_retry_says_so_and_what_carrying_on_can_do(tmp_path, sitting):
    server = opus_judge(reply("no"))
    code, printed, out = judged(tmp_path, sitting, server, "--max-cost", "0.03")
    assert code == 0
    assert "\n  unusable: stopped at the cost limit before a retry\n" in printed
    assert (
        "Ruling 1 was stopped at the cost limit before its retry. Carrying on makes the "
        "rulings still to come, but cannot ask ruling 1 again, so a pair that holds it will "
        "have no verdict." in flat(printed)
    )
    fits_the_terminal(printed)
    # A ruling that was not stopped by the limit says nothing of the kind.
    flags = ("--out", "b.json", "--max-cost", "0.03", "--effort", "medium")
    code, printed = run("judge", "sitting.json", *flags, client=opus_judge().client())
    assert code == 0
    assert "cannot ask ruling" not in printed


def test_a_path_holding_a_control_character_is_printed_with_it_escaped():
    from cbc import printer

    assert printer.unmarked(printer.path("a\x1fb\nc")) == "a\\x1fb\\x0ac"
    assert printer.unmarked(printer.path(Path("plain.json"))) == "plain.json"


def test_a_name_that_is_not_utf8_is_printed_on_a_strict_terminal(tmp_path, monkeypatch):
    raw = io.BytesIO()
    strict = io.TextIOWrapper(raw, encoding="utf-8", errors="strict", newline="\n")
    monkeypatch.setattr("sys.stdout", strict)
    code = main(["tally", "r\udcff.json", "--docket", str(ROOT / "docket" / "motions.md")])
    strict.flush()
    assert code == 1
    assert b"r\\udcff.json: it could not be read" in raw.getvalue()


def test_the_judge_screen_ends_naming_the_ruling_file(tmp_path, sitting):
    code, printed, out = judged(tmp_path, sitting, opus_judge())
    assert code == 0
    assert f"The ruling file is in {out}." in flat(printed)
    commands = build_parser()._subparsers._group_actions[0].choices
    assert "where the ruling file is saved" in flat(commands["judge"].format_help())
    assert "print a ruling file and what the seat swap showed" in flat(build_parser().format_help())
    assert "To read the ruling file again" in readme_section("## ⚖️ Judging a sitting")


def test_the_readme_and_the_ceiling_call_the_ceiling_an_estimate():
    words = flat(readme_section("## ⚖️ Judging a sitting"))
    assert "worst case" not in words
    assert "That ceiling is an estimate of the most" in words
    assert "counts more tokens than English text uses" not in judge_ceiling.__doc__
    said = flat(judge_ceiling.__doc__)
    assert "That is an estimate, not a bound:" in said
    assert "ran about two characters to a token" in said
    assert "what the judge reads can cost more than is counted here" in said


def test_the_readme_says_how_to_name_and_place_the_readers_pick():
    words = flat(readme_section("## ⚖️ Judging a sitting"))
    assert "mkdir -p rulings" in words
    assert "rulings/first-sitting-haiku-5-5.pick.md" in words
    assert "the record's file name without `.json`" in words


@pytest.mark.parametrize("judged_at", ["0", "", "2026-12-22 18:00:00", "2026-12-22T18:00:00+00:00"])
def test_the_time_a_file_was_judged_must_be_written_as_the_judge_writes_it(made, judged_at):
    sheet_file, record_bytes = made
    assert ruling.faults(sheet_file, record_bytes) == []
    changed = copy.deepcopy(sheet_file)
    changed["judged"] = judged_at
    assert ruling.faults(changed, record_bytes) == [
        "the time it was judged is not a UTC time written as 2026-12-22T18:00:00Z"
    ]


# --- The sitting's identity, unprintable names, and a reader that has gone ------------------------


def test_the_sitting_is_named_by_its_motion_and_start_time(made):
    # Worked by hand: the canonical JSON of the motion and the start time, keys
    # sorted, no spaces, written as UTF-8 with no escapes.
    sheet_file, record_bytes = made
    record = json.loads(record_bytes)
    canonical = json.dumps(
        {"started": record["started"], "motion": record["motion"]},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    assert canonical.startswith('{"motion":')
    assert sheet_file["sitting"] == hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    assert judge.sitting_of(record) == sheet_file["sitting"]
    # Nothing else in the record moves it.
    other = copy.deepcopy(record) | {"provenance": "live", "speeches": []}
    assert judge.sitting_of(other) == sheet_file["sitting"]
    text = {"motion": "Ça ira, déjà vu.", "started": "2026-11-18T19:00:00Z"}
    by_hand = '{"motion":"Ça ira, déjà vu.","started":"2026-11-18T19:00:00Z"}'
    assert judge.sitting_of(text) == hashlib.sha256(by_hand.encode("utf-8")).hexdigest()
    assert judge.sitting_of(text | {"started": "2026-11-18T19:00:01Z"}) != judge.sitting_of(text)


def test_a_ruling_file_must_name_its_sitting_and_name_it_truly(made):
    sheet_file, record_bytes = made
    missing = copy.deepcopy(sheet_file)
    del missing["sitting"]
    assert ruling.faults(missing) == ["the file has no sitting"]
    for wrong in ("A" * 64, "a" * 63, 7, None):
        changed = copy.deepcopy(sheet_file) | {"sitting": wrong}
        assert ruling.faults(changed) == [
            "the sitting's identity is not 64 lowercase hex characters"
        ], wrong
    # Another sitting's identity holds by itself, but not against the record.
    changed = copy.deepcopy(sheet_file) | {"sitting": "b" * 64}
    assert ruling.faults(changed) == []
    assert ruling.faults(changed, record_bytes) == [
        "the sitting the file names is not the record's (its motion and start time)"
    ]


def test_a_record_with_no_start_time_is_refused_before_any_request(tmp_path, sitting_bytes):
    record = json.loads(sitting_bytes)
    del record["started"]
    assert verify(record) == []
    save(record, tmp_path / "rec.json")
    server = opus_judge()
    code, printed = run("judge", "rec.json", "--out", "r.json", client=server.client())
    assert (code, flat(printed)) == (
        2,
        "The record gives no start time, so its sitting cannot be named. It cannot be judged.",
    )
    assert server.requests == []


@pytest.mark.parametrize("command", ["replay", "verify", "debate --resume"])
def test_each_command_that_reads_a_record_refuses_text_utf8_cannot_hold(
    tmp_path, sitting_bytes, command
):
    # The check in _load_checked covers replay, verify and debate --resume.
    record = json.loads(sitting_bytes)
    for speech in record["speeches"]:
        speech["model"] += "\udcff"
    assert verify(record) == []
    write_escaped("rec.json", record)
    code, printed = run(*command.split(), "rec.json", client=object())
    said = "The record in rec.json does not hold: it holds text that cannot be written as UTF-8"
    assert (code, flat(printed)) == (2 if command.startswith("debate") else 1, said)
    assert "\udcff" not in printed


@pytest.mark.parametrize("carried", ["ruling.rescued.json", "ruling.rescued-2.json"])
def test_a_rescue_of_a_rescue_is_moved_into_rulings_under_its_own_name(
    tmp_path, sitting, monkeypatch, carried
):
    # The first save of ruling 2 fails: ruling.rescued.json holds 2 rulings.
    real_save = saves_that_fail(monkeypatch, 2, PermissionError(13, "Permission denied"))
    code, printed, out = judged(tmp_path, sitting, opus_judge())
    assert code == 1
    assert printed.splitlines()[-1] == "Move it with: mv -n ruling.rescued.json rulings/"
    if carried != "ruling.rescued.json":
        Path("ruling.rescued.json").rename(carried)
    # Carried on, its save fails again: the rescue of the rescue goes beside it, and is to be
    # moved into rulings/ under its own name, never over the first rescue or the original.
    saves_that_fail(monkeypatch, 1, PermissionError(13, "Permission denied"))
    code, printed = run("judge", "--resume", carried, client=opus_judge().client())
    assert code == 1
    lines = printed.splitlines()
    second = "ruling.rescued.json" if carried != "ruling.rescued.json" else "ruling.rescued-2.json"
    assert f"Every ruling made so far (3 of 3) is kept in {second} instead." in flat(printed)
    assert lines[-1] == f"Move it with: mv -n {second} rulings/"
    assert "Print it with: cbc ruling " + second in lines
    assert ".rescued.rescued" not in printed
    # Moved as the screen says, it is a finished ruling file in rulings/, and the original
    # is untouched.
    monkeypatch.setattr(ruling, "save", real_save)
    Path("rulings").mkdir()
    moved(lines[-1])
    assert len(ruling.load(Path("rulings") / second)["rulings"]) == 3
    assert len(ruling.load(out)["rulings"]) == 1
    assert run("ruling", f"rulings/{second}")[0] == 0


@pytest.mark.parametrize(
    "name, said",
    [
        ("r\x1b[2J.json", "holds a control character"),
        ("r\nx.json", "holds a control character"),
        ("r\x1fx.json", "holds a control character"),
        ("r\udcff.json", "is not valid UTF-8"),
    ],
)
def test_an_out_name_that_cannot_be_printed_is_refused_before_any_request(
    tmp_path, sitting, name, said
):
    # As for a record's name, so a command to copy never carries one raw.
    server = opus_judge()
    code, printed = run("judge", "sitting.json", "--out", name, client=server.client())
    assert code == 2
    assert flat(printed) == (
        f"The ruling file's name given with --out {said}, so it could not be printed in a "
        "command to copy. Name another file with --out."
    )
    assert server.requests == []
    assert sorted(path.name for path in tmp_path.iterdir()) == ["sitting.json"]
    assert all(
        letter == "\n" or unicodedata.category(letter) not in ("Cc", "Cs") for letter in printed
    )


class StoppedReading(io.StringIO):
    """A stdout whose reader has gone, as when the screen is piped into head."""

    def write(self, text):
        raise BrokenPipeError(32, "Broken pipe")


def test_a_reader_that_stops_reading_ends_the_command_quietly(tmp_path, sitting, monkeypatch):
    # cbc replay ... | head ends with exit code 1, never a traceback.
    assert main(["replay", "sitting.json"], out=StoppedReading()) == 1
    monkeypatch.setattr("sys.stdout", StoppedReading())
    assert main(["replay", "sitting.json"]) == 1
    assert main(["verify", "sitting.json"]) == 1


def test_a_replay_piped_into_a_closed_pipe_prints_no_traceback(tmp_path, sitting):
    reading, writing = os.pipe()
    os.close(reading)  # the reader has gone before the first line is written
    try:
        done = subprocess.run(
            [sys.executable, "-m", "cbc.cli", "replay", "sitting.json"],
            stdout=writing,
            stderr=subprocess.PIPE,
            timeout=60,
            check=False,
        )
    finally:
        os.close(writing)
    assert done.stderr.decode("utf-8", "replace") == ""
    assert done.returncode == 1


def test_the_readme_names_the_tallys_effort_and_sets_apart_a_judge_that_spoke():
    words = flat(readme_section("## ⚖️ Judging a sitting"))
    after = words[words.index("uv run cbc tally") :]
    assert "Claude Opus 5.6 at high effort" in after
    assert "another effort with `--effort`" in after
    assert "judged by a model that spoke in the sitting is never counted" in after


def test_the_readmes_judging_steps_say_what_to_commit_and_where_rescues_go():
    words = flat(readme_section("## ⚖️ Judging a sitting"))
    # --record belongs to the two commands that read a ruling file, and is said beside them.
    ruling_block = "uv run cbc ruling <the ruling file>.json --reasons ``` "
    assert (
        ruling_block + "Add `--record` to `cbc ruling` or to `cbc judge --resume` to name the "
        "sitting's record if it has moved."
    ) in words
    assert (
        "together with the sitting's record in `sittings/`: a test fails a committed ruling "
        "file whose record is not in the repository."
    ) in words
    assert (
        "the ruling is written to a rescue file in the folder you ran the command from, named "
        "after the ruling file with `.rescued` (or `.rescued-2` and on) before `.json`, under a "
        "name taken neither there nor in `rulings/`."
    ) in words
    assert (
        "to move it into `rulings/` under its own name, beside its original, with "
        "`mv -n <the rescue> rulings/`, which replaces nothing. Move every rescue in, finished "
        "or not"
    ) in words
    assert "Only sittings on a motion in `docket/motions.md` are counted." in words
    assert (
        "(for a live record, another `.json` file directly in `rulings/`, its name not beginning "
        "with a dot)"
    ) in words
    # Every request that came back whole is in the file once a ruling is saved, and counted
    # when it is carried on.
    assert "is not kept in the ruling file" not in words
    assert (
        "Every request that came back whole is kept in the ruling file once a ruling has been "
        "saved, even one of a ruling that was cut off part way and not kept"
    ) in words
    # A sitting is judged once by one judge: what cbc judge looks for, and what it offers.
    assert (
        "Before any request, `cbc judge` looks in `rulings/` and in the folder you run it from "
        "for a ruling file on the same sitting by the same judge (the same model at the same "
        "effort, under the same rubric and instructions), and refuses to judge the sitting "
        "again: the tally counts only the first judging, so a new one would be paid for and "
        "never counted."
    ) in words
    assert (
        "it names the command that carries it on instead. Another model may still judge the "
        "sitting, and so may another effort, with `--out` naming a new `.json` file in `rulings/`."
    ) in words
    assert (
        "`cbc judge --resume` also refuses to carry on a copy of a judging while another copy "
        "holds more rulings, and names that copy."
    ) in words


# --- A rescue is moved into rulings/, under its own name, on any layout ---------------------------

DEFAULT_RULING = Path("rulings/sitting.claude-opus-5-6.json")
FIRST_RESCUE = "sitting.claude-opus-5-6.rescued.json"
MOVE_FIRST = f"Move it with: mv -n {FIRST_RESCUE} rulings/"


def rescued_on_the_default_layout(monkeypatch):
    """Judge sitting.json to its default ruling file, with the save of ruling 2 failing: the
    rescue, holding 2 rulings, goes in the current folder. Returns the real save."""
    real_save = saves_that_fail(monkeypatch, 2, PermissionError(13, "Permission denied"))
    code, printed = run("judge", "sitting.json", client=opus_judge().client())
    assert code == 1
    assert printed.splitlines()[-1] == MOVE_FIRST
    assert len(ruling.load(DEFAULT_RULING)["rulings"]) == 1
    return real_save


def test_rescues_moved_into_rulings_sit_beside_the_original_and_are_settled_by_content(
    tmp_path, sitting, monkeypatch
):
    real_save = rescued_on_the_default_layout(monkeypatch)
    # Carried on, its save fails again. The second rescue also goes in the current folder,
    # and also belongs in rulings/, beside the original and the first rescue.
    saves_that_fail(monkeypatch, 1, PermissionError(13, "Permission denied"))
    code, printed = run("judge", "--resume", FIRST_RESCUE, client=opus_judge().client())
    assert code == 1
    second = "sitting.claude-opus-5-6.rescued-2.json"
    assert f"Every ruling made so far (3 of 3) is kept in {second} instead." in flat(printed)
    assert printed.splitlines()[-1] == f"Move it with: mv -n {second} rulings/"
    fits_the_terminal(printed)
    monkeypatch.setattr(ruling, "save", real_save)
    moved(printed.splitlines()[-1])
    moved(MOVE_FIRST)
    assert sorted(path.name for path in Path("rulings").iterdir()) == sorted(
        [DEFAULT_RULING.name, FIRST_RESCUE, second]
    )
    # The tally settles the three copies by what they hold: the finished one is the judging.
    names = sorted(str(path) for path in Path("rulings").glob("*.json"))
    docket = str(ROOT / "docket" / "motions.md")
    code, printed = run("tally", *names, "--docket", docket)
    said = flat(printed)
    for name in names:
        if not name.endswith(second):
            assert f"{name}: it is another copy of the same judging, in rulings/{second}." in said
    assert ruling.faults(ruling.load(f"rulings/{second}"), sitting.read_bytes()) == []


def test_a_rescue_is_moved_into_rulings_whatever_has_become_of_its_original(
    tmp_path, sitting, monkeypatch
):
    rescued_on_the_default_layout(monkeypatch)
    DEFAULT_RULING.rename("elsewhere.json")
    saves_that_fail(monkeypatch, 1, PermissionError(13, "Permission denied"))
    code, printed = run("judge", "--resume", FIRST_RESCUE, client=opus_judge().client())
    assert code == 1
    second = "sitting.claude-opus-5-6.rescued-2.json"
    assert printed.splitlines()[-1] == f"Move it with: mv -n {second} rulings/"


def rescued_before_any_save(monkeypatch):
    """Judge sitting.json to its default ruling file, with the first save failing: the
    rescue, holding 1 ruling, goes in the current folder, and nothing is in rulings/."""
    real_save = saves_that_fail(monkeypatch, 1, PermissionError(13, "Permission denied"))
    code, printed = run("judge", "sitting.json", client=opus_judge().client())
    assert code == 1
    assert printed.splitlines()[-1] == MOVE_FIRST
    assert not DEFAULT_RULING.exists()
    monkeypatch.setattr(ruling, "save", real_save)


def test_a_printed_rescue_of_a_rescue_is_named_a_file_free_in_this_folder(
    tmp_path, sitting, monkeypatch
):
    # The rescue is carried on from this folder, and its save and its own rescue both fail,
    # so the ruling file is printed. The name to save it as is free here and in rulings/:
    # never the rescue it carried on, which sits here under the first rescue name.
    rescued_before_any_save(monkeypatch)
    saves_that_fail(monkeypatch, 1, PermissionError(13, "Permission denied"))

    def no_file(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("cbc.cli.open", no_file, raising=False)
    code, printed = run("judge", "--resume", FIRST_RESCUE, client=opus_judge().client())
    assert code == 1
    second = "sitting.claude-opus-5-6.rescued-2.json"
    assert not Path("rulings", second).exists() and not Path(second).exists()
    assert f"Save those lines as a file named {second}, never over {FIRST_RESCUE}" in flat(printed)
    assert printed.splitlines()[-1] == f"Move it with: mv -n {second} rulings/"
    assert f"named {FIRST_RESCUE}," not in flat(printed)


def test_a_rescue_whose_original_was_never_written_keeps_its_move_command(
    tmp_path, sitting, monkeypatch
):
    rescued_before_any_save(monkeypatch)
    code, printed = run("judge", "--resume", FIRST_RESCUE, client=opus_judge().client())
    assert code == 0
    assert printed.splitlines()[-1] == MOVE_FIRST
    assert flat(printed).endswith(f"{cli_module.MOVE_INTO_RULINGS} {MOVE_FIRST}")
    # Once finished, --resume reminds you the same way.
    server = opus_judge()
    code, printed = run("judge", "--resume", FIRST_RESCUE, client=server.client())
    assert (code, server.requests) == (2, [])
    assert flat(printed).endswith(f"{cli_module.MOVE_INTO_RULINGS} {MOVE_FIRST}")
    fits_the_terminal(printed)


def test_a_new_judging_is_refused_while_a_rescue_of_the_sitting_is_here(
    tmp_path, sitting, monkeypatch
):
    rescued_before_any_save(monkeypatch)
    server = opus_judge()
    code, printed = run("judge", "sitting.json", client=server.client())
    assert (code, server.requests) == (2, [])
    assert not DEFAULT_RULING.exists()
    assert flat(printed).startswith(
        f"{FIRST_RESCUE} holds a judging of this sitting by the same judge, claude-opus-5-6 at "
        "effort high, under the same rubric and instructions: 1 of 3 rulings. cbc tally counts "
        "only the first judging of a sitting, so a new judging by this judge would be paid for "
        "and never counted. Carry it on instead."
    )
    assert f"Carry on with: cbc judge --resume {FIRST_RESCUE}" in printed.splitlines()
    assert printed.splitlines()[-1] == MOVE_FIRST
    fits_the_terminal(printed)
    # Another judge may still judge the sitting.
    code, _ = run("judge", "sitting.json", "--effort", "low", client=opus_judge().client())
    assert code == 0


def test_the_original_is_not_carried_on_while_a_rescue_holds_more(tmp_path, sitting, monkeypatch):
    # The save of ruling 2 failed: rulings/ holds 1 ruling, the rescue 2. Carrying the
    # original on would pay for ruling 2 again and fork the judging.
    monkeypatch.setattr(ruling, "save", rescued_on_the_default_layout(monkeypatch))
    server = opus_judge()
    carry = f"Carry on with: cbc judge --resume {FIRST_RESCUE}"
    code, printed = run("judge", "--resume", str(DEFAULT_RULING), client=server.client())
    assert code == 2
    assert flat(printed).startswith(
        f"Another copy of this judging holds 2 of 3 rulings, more than the 1 in {DEFAULT_RULING}. "
        f"Carrying that file on would pay for them again. The copy is {FIRST_RESCUE}. Carry "
        "that copy on instead."
    )
    assert carry in printed.splitlines()
    fits_the_terminal(printed)
    # A new judging names the copy of the first judging that holds the most rulings.
    code, printed = run("judge", "sitting.json", client=server.client())
    assert code == 2
    assert "2 of 3 rulings" in flat(printed)
    assert carry in printed.splitlines()
    fits_the_terminal(printed)
    assert server.requests == []
    assert len(ruling.load(DEFAULT_RULING)["rulings"]) == 1


def test_a_copy_that_holds_as_many_rulings_is_not_said_to_hold_more(tmp_path, sitting):
    code, _, out = judged(tmp_path, sitting, opus_judge(), "--max-cost", "0.03")
    assert code == 0
    shutil.copy(out, "same-length.json")
    server = opus_judge()
    code, printed = run("judge", "--resume", str(out), client=server.client())
    assert code == 0
    assert "another copy of this judging" not in printed
    assert len(server.requests) == 2


def test_a_finished_rescue_beside_its_original_is_not_paid_for_again(
    tmp_path, sitting, monkeypatch
):
    real_save = saves_that_fail(monkeypatch, 3, PermissionError(13, "Permission denied"))
    code, _ = run("judge", "sitting.json", client=opus_judge().client())
    assert code == 1
    monkeypatch.setattr(ruling, "save", real_save)
    server = opus_judge()
    code, printed = run("judge", "--resume", str(DEFAULT_RULING), client=server.client())
    assert (code, server.requests) == (2, [])
    assert "That copy is finished." in flat(printed)
    assert f"Print it with: cbc ruling {FIRST_RESCUE}" in printed.splitlines()
    assert printed.splitlines()[-1] == MOVE_FIRST
    fits_the_terminal(printed)


def test_a_rescue_carried_on_to_the_end_says_to_move_it(tmp_path, sitting, monkeypatch):
    real_save = rescued_on_the_default_layout(monkeypatch)
    monkeypatch.setattr(ruling, "save", real_save)
    code, printed = run("judge", "--resume", FIRST_RESCUE, client=opus_judge().client())
    assert code == 0
    lines = printed.splitlines()
    assert f"Print it again with: cbc ruling {FIRST_RESCUE}" in lines
    assert lines[-1] == MOVE_FIRST
    assert flat(printed).endswith(f"{cli_module.MOVE_INTO_RULINGS} {MOVE_FIRST}")
    # A ruling file that is not a rescue is told nothing of the kind.
    code, printed = run(
        "judge",
        "sitting.json",
        "--out",
        "plain.json",
        "--effort",
        "low",
        client=opus_judge().client(),
    )
    assert code == 0
    assert printed.splitlines()[-1] == "Print it again with: cbc ruling plain.json"


def test_a_rescue_stopped_again_without_a_new_rescue_is_reminded_to_move(
    tmp_path, sitting, monkeypatch
):
    monkeypatch.setattr(ruling, "save", rescued_on_the_default_layout(monkeypatch))
    code, printed = run(
        "judge", "--resume", FIRST_RESCUE, "--max-cost", "0.06", client=opus_judge().client()
    )
    assert code == 0
    assert "Stopped before the third ruling" in printed
    assert printed.splitlines()[-1] == MOVE_FIRST


# --- A closed stdout, and paths a command to copy could not carry ---------------------------------


def test_a_command_run_with_stdout_closed_ends_quietly(tmp_path, sitting, monkeypatch):
    # With stdout closed when Python begins, sys.stdout is None: there is nothing to flush.
    monkeypatch.setattr("sys.stdout", None)
    assert main(["verify", "sitting.json"]) == 0
    assert main(["tally", "nowhere.json", "--docket", "nowhere.md"]) == 2


def test_a_record_path_holding_a_control_character_is_refused_before_any_request(
    tmp_path, sitting_bytes, monkeypatch
):
    # The record is outside the current folder, so its file name alone is kept, but the whole
    # path would be printed in a command to copy.
    folder = tmp_path / "dir\x1b[31mred"
    folder.mkdir()
    (folder / "rec.json").write_bytes(sitting_bytes)
    (tmp_path / "work").mkdir()
    monkeypatch.chdir(tmp_path / "work")
    record = str(folder / "rec.json")
    server = opus_judge()
    code, printed = run("judge", record, "--out", "r.json", client=server.client())
    assert (code, flat(printed)) == (
        2,
        "The path given for the record holds a control character, so it could not be printed "
        "in a command to copy. Move or rename the record, then judge it.",
    )
    assert server.requests == []
    assert not Path("r.json").exists()
    # The same for --resume and --record, before the ruling file is read.
    Path("sitting.json").write_bytes(sitting_bytes)
    unfinished_file(tmp_path, Path("sitting.json"), "r.json")
    sent = len(server.requests)
    code, printed = run("judge", "--resume", "r\x1b[2J.json", client=server.client())
    assert (code, flat(printed)) == (
        2,
        "The path given with --resume holds a control character, so it could not be printed "
        "in a command to copy. Move or rename it, then carry it on.",
    )
    code, printed = run("judge", "--resume", "r.json", "--record", record, client=server.client())
    assert (code, flat(printed)) == (
        2,
        "The path given with --record holds a control character, so it could not be printed "
        "in a command to copy. Move or rename the record, then name it again.",
    )
    assert len(server.requests) == sent
    assert "\x1b" not in printed


def test_a_sitting_path_holding_a_control_character_is_refused_by_debate_resume(
    tmp_path, sitting_bytes
):
    # The record holds, but the commands the sitting ends with would carry the name whole.
    Path("h\x1b[2Jalf.json").write_bytes(sitting_bytes)
    code, printed = run("debate", "--resume", "h\x1b[2Jalf.json", client=object())
    assert (code, flat(printed)) == (
        2,
        "The path given with --resume holds a control character, so it could not be printed "
        "in a command to copy. Move or rename it, then carry it on.",
    )


def test_an_unfinished_ruling_whose_path_holds_a_control_character_prints_no_command(
    tmp_path, sitting
):
    unfinished_file(tmp_path, sitting, "r.json")
    os.rename("r.json", "r\x1b[2J.json")
    code, printed = run("ruling", "r\x1b[2J.json")
    assert code == 0
    assert "\x1b" not in printed
    assert "Carry it on with:" not in printed
    assert (
        "Its path, or its record's, holds a control character or is not UTF-8, so no command "
        "to carry it on can be printed. Rename it, then carry it on with cbc judge --resume."
    ) in flat(printed)
    # A record named with --record goes into the command when the file's own name for it
    # does not lead to it from here.
    os.rename("r\x1b[2J.json", "r.json")
    os.rename("sitting.json", "rec\x1b.json")
    code, printed = run("ruling", "r.json", "--record", "rec\x1b.json")
    assert code == 0
    assert "\x1b" not in printed
    assert "Carry it on with:" not in printed


# --- The README says what the code does -----------------------------------------------------------


def test_the_readme_says_the_cost_limit_is_checked_against_the_spend_so_far():
    words = flat(readme_section("## ⚖️ Judging a sitting"))
    assert "once the estimate has reached the limit" not in words
    assert "so judging may stop part way" in words
    assert (
        "judging stops before any request, a retry included, once the estimated cost so far "
        "has reached the limit, so it can pass the limit by one request" in words
    )


def test_the_readme_says_which_files_on_a_sitting_rule_4_orders():
    words = flat(readme_section("## ⚖️ Judging a sitting"))
    assert "only the first judging can count" not in words
    assert (
        "Of the files on one sitting, known by its motion and start time, that pass the judge, "
        "effort and rubric checks, only the one judged first can count" in words
    )
    assert "`rulings/*.json` finds only the files directly in `rulings/`" in words


def test_the_readme_names_where_the_tally_lives_and_how_the_judge_is_tested():
    files = flat(readme_section("## 🧱 How it is built"))
    assert "how a ruling is printed, and the tally with its counting rules" in files
    tested = flat(readme_section("## ✅ Tested"))
    assert "The judge is tested on the real SDK against a stand-in judge server" in tested
    assert "every figure the tally tests expect is worked out by hand" in tested
    assert "No test judges the records in `sittings/`" in tested


# --- A fallback known by the API's own signal -----------------------------------------------------


def a_ruling_asked_of(sheet_file, number, *, model, iterations=None):
    """The file with ruling `number`'s accepted request replying as `model`, with the attempts
    `iterations` listed apart (or none)."""
    changed = copy.deepcopy(sheet_file)
    last = changed["rulings"][number - 1]["asked"][-1]
    last["model"] = model
    last.pop("iterations", None)
    if iterations is not None:
        last["iterations"] = iterations
    return changed


def test_a_fallback_is_known_by_the_apis_signal_alone(made):
    sheet_file, _ = made
    counts = {"input_tokens": 1, "output_tokens": 1}
    # Served for the whole conversation by a fallback the list here does not name: the reply
    # names the model asked for, and no fallback block is sent, but usage.iterations says so.
    sticky = [{"type": "fallback_message", "model": "claude-unlisted-0", "usage": counts}]
    changed = a_ruling_asked_of(sheet_file, 2, model="claude-opus-5-6", iterations=sticky)
    assert "claude-unlisted-0" not in FALLBACK_TARGETS["claude-opus-5-6"]
    assert ruling.faults(changed) == []
    assert ruling.fallback_model(changed, changed["rulings"][1]) == "claude-unlisted-0"
    # An attempt that names no model: the reply's model is named instead.
    nameless = [{"type": "fallback_message", "model": None, "usage": counts}]
    changed = a_ruling_asked_of(sheet_file, 2, model="claude-unlisted-1", iterations=nameless)
    assert ruling.fallback_model(changed, changed["rulings"][1]) == "claude-unlisted-1"


def test_a_fallback_is_known_by_the_list_of_targets_alone(made):
    sheet_file, _ = made
    changed = a_ruling_asked_of(sheet_file, 2, model="claude-opus-5")
    assert "claude-opus-5" in FALLBACK_TARGETS["claude-opus-5-6"]
    assert ruling.fallback_model(changed, changed["rulings"][1]) == "claude-opus-5"


def test_a_fallback_is_known_by_the_model_of_the_last_attempt_alone(made):
    # The reply names the judge, and no attempt is a fallback_message, but the last attempt
    # was made by a model the list here names as a fallback for the judge.
    sheet_file, _ = made
    counts = {"input_tokens": 1, "output_tokens": 1}
    last = [
        {"type": "message", "model": "claude-opus-5-6", "usage": counts},
        {"type": "message", "model": "claude-opus-5", "usage": counts},
    ]
    changed = a_ruling_asked_of(sheet_file, 2, model="claude-opus-5-6", iterations=last)
    assert "claude-opus-5" in FALLBACK_TARGETS["claude-opus-5-6"]
    assert ruling.faults(changed) == []
    assert ruling.fallback_model(changed, changed["rulings"][1]) == "claude-opus-5"
    assert ruling.compare(changed, ruling.SWAP)["why"] == (
        "ruling 2 was made by claude-opus-5, a fallback for the judge"
    )


def test_a_reply_with_neither_signal_is_no_fallback(made):
    sheet_file, _ = made
    counts = {"input_tokens": 1, "output_tokens": 1}
    plain = [{"type": "message", "model": "claude-unlisted-0", "usage": counts}]
    for iterations in (None, plain):
        changed = a_ruling_asked_of(sheet_file, 2, model="claude-unlisted-0", iterations=iterations)
        assert ruling.fallback_model(changed, changed["rulings"][1]) is None
    # A fallback_message in an earlier request, not the one the ruling was read from, is not
    # the signal for the ruling.
    changed = a_ruling_asked_of(sheet_file, 2, model="stand-in-judge")
    earlier = dict(changed["rulings"][1]["asked"][-1], faults=["the answer is not JSON"])
    earlier["iterations"] = [{"type": "fallback_message", "model": "x", "usage": counts}]
    changed["rulings"][1]["asked"].insert(0, earlier)
    assert ruling.fallback_model(changed, changed["rulings"][1]) is None


def test_a_judging_served_by_an_unlisted_fallback_has_no_verdict(tmp_path, sitting):
    # Every reply is served by a fallback no list here names, and carries no fallback block:
    # only usage.iterations says so. The ruling file keeps that signal, and nothing is
    # compared or counted from those rulings.
    attempts = [
        attempt("message", "claude-opus-5-6", 9_000, 0),
        attempt("fallback_message", "claude-unlisted-0", 9_000, 1_500),
    ]

    def served(body):
        return label_biased(body) | {"model": "claude-unlisted-0", "iterations": attempts}

    code, printed, out = judged(tmp_path, sitting, JudgeServer(then=served), "--fallbacks")
    assert code == 0
    kept = ruling.load(out)
    for made_ruling in kept["rulings"]:
        assert [entry["type"] for entry in made_ruling["asked"][-1]["iterations"]] == [
            "message",
            "fallback_message",
        ]
    found = ruling.agreement(kept)
    assert found["swap"]["why"] == (
        "ruling 1 was made by claude-unlisted-0, a fallback for the judge"
    )
    assert not found["same_key"]["comparable"]
    assert ruling._top_tally([kept])["usable"] == 0
    assert "Winner under the first key, from claude-unlisted-0, a fallback for the judge" in flat(
        printed
    )


# --- The judge's instructions are frozen with the rubric ------------------------------------------


def test_every_new_ruling_file_keeps_the_checksum_of_the_judges_instructions(made):
    sheet_file, _ = made
    assert sheet_file["instructions_sha256"] == judge.instructions_sha256()
    assert sheet_file["instructions_sha256"] == judge.FROZEN[judge.INSTRUCTIONS]


@pytest.mark.parametrize(
    "value, said",
    [
        (None, "the file has no instructions_sha256"),
        ("ABC", "the SHA-256 of the judge's instructions is not 64 lowercase hex characters"),
        ("A" * 64, "the SHA-256 of the judge's instructions is not 64 lowercase hex characters"),
    ],
)
def test_a_ruling_file_must_keep_the_checksum_of_the_judges_instructions(made, value, said):
    sheet_file, _ = made
    changed = copy.deepcopy(sheet_file)
    if value is None:
        del changed["instructions_sha256"]
    else:
        changed["instructions_sha256"] = value
    assert said in ruling.faults(changed)


def test_a_ruling_made_with_other_instructions_says_so_when_printed(tmp_path, sitting):
    code, _, out = judged(tmp_path, sitting, JudgeServer(then=label_biased))
    assert code == 0
    sheet_file = ruling.load(out) | {"instructions_sha256": "1" * 64}
    ruling.save(sheet_file, out)
    code, printed = run("ruling", str(out))
    assert code == 0
    assert "This ruling was judged with other instructions than the ones frozen now." in flat(
        printed
    )
    code, printed = run("ruling", str(out.with_name("fresh.json")))
    assert "other instructions" not in printed


def test_instructions_that_no_longer_match_their_freeze_stop_the_judge(
    tmp_path, sitting, monkeypatch
):
    monkeypatch.setattr(judge, "_READ_THIS", judge._READ_THIS + "Be generous to Seat A.\n\n")
    server = JudgeServer(then=label_biased)
    code, printed, out = judged(tmp_path, sitting, server)
    assert (code, flat(printed)) == (
        2,
        "The judge's instructions have changed since they were frozen, so no ruling can be "
        "made with them.",
    )
    assert server.requests == []
    assert not out.exists()


def test_a_ruling_begun_with_other_instructions_is_not_carried_on(tmp_path, sitting):
    name = unfinished_file(tmp_path, sitting)
    sheet_file = ruling.load(name) | {"instructions_sha256": "1" * 64}
    ruling.save(sheet_file, Path(name))
    server = opus_judge()
    code, printed = run("judge", "--resume", name, client=server.client())
    assert (code, flat(printed)) == (
        2,
        "This ruling was begun with other instructions for the judge, so it cannot be "
        "carried on with these.",
    )
    assert server.requests == []


# --- Where the reader's own notes go, and what the README and plan promise ------------------------


def test_the_readers_second_note_has_a_named_place_after_the_judges_reasons():
    section = readme_section("## ⚖️ Judging a sitting")
    order = [
        section.index("rulings/<record name>.pick.md"),
        section.index("uv run cbc judge sittings/"),
        section.index("uv run cbc ruling <the ruling file>.json --reasons"),
        section.index("rulings/<record name>.read.md"),
        section.index("uv run cbc tally"),
    ]
    assert order == sorted(order)
    assert (
        "write down where you disagree with the judge, and why, in "
        "`rulings/<record name>.read.md`, beside your pick, and commit it" in flat(section)
    )
    plan = flat((ROOT / "docs" / "judging-plan.md").read_text(encoding="utf-8"))
    human = plan[plan.index("## The human read") :]
    assert (
        "After judging, they read every reason the judge gave (`cbc ruling --reasons`), write "
        "down where they disagree with the judge, and why, in `rulings/<record name>.read.md`, "
        "and commit it." in human
    )


def test_the_readme_says_every_ruling_file_is_kept_and_tallied():
    words = flat(readme_section("## ⚖️ Judging a sitting"))
    assert (
        "Keep and commit every ruling file made on a live record in `rulings/`, finished or "
        "not, wanted or not," in words
    )
    assert "Never delete or replace one." in words
    assert "never move one" not in words
    assert "a later judging never counts, whether its copies agree or differ." in words
    assert "as the plan reports it, over all of them" in words
    assert 'so "only the one judged first" holds over the files kept' in words
    later = flat(readme_section("## ⚠️ What it does not do yet"))
    assert (
        "A ruling file is not signed**, so the tally trusts the files it is given. Keeping "
        "them all in git is what makes a missing one visible." in later
    )


def test_the_plan_and_the_readme_say_the_judges_instructions_are_frozen():
    plan = flat((ROOT / "docs" / "judging-plan.md").read_text(encoding="utf-8"))
    assert "The judge's own fixed instructions are frozen with the rubric" in plan
    assert "A test checks all three files and the instructions" in plan
    # The transcript's fixed words are among them, each named in plain words.
    assert (
        "and the fixed words of the transcript itself (the words before the motion, each "
        "speech's heading and the break after it, the words for a speech not given, the "
        "divider between the parts, the end of the transcript, and the seat a hidden name "
        "becomes), pinned by one checksum." in plan
    )
    words = flat(readme_section("## ⚖️ Judging a sitting"))
    assert "The judge's own fixed instructions" in words
    assert "are frozen with the rubric, by one more checksum" in words
    assert (
        "and the transcript's own fixed words: the words before the motion, each speech's "
        "heading and the break after it, the words for a speech not given, the divider between "
        "the parts, the end of the transcript, and the seat a hidden name becomes)" in words
    )


def test_the_plan_names_both_signals_of_a_fallback():
    plan = flat((ROOT / "docs" / "judging-plan.md").read_text(encoding="utf-8"))
    verdict = plan[plan.index("### No verdict") : plan.index("## The judge")]
    assert "either of two signals holds" in verdict
    assert "(`usage.iterations`) hold one of type `fallback_message`" in verdict
    assert "even when the reply carries no fallback block" in verdict
    assert "is one the judge may fall back to" in verdict


# --- A rescue remembers where it belongs ----------------------------------------------------------


def test_a_rescue_keeps_the_place_it_was_rescued_from(tmp_path, sitting, monkeypatch):
    real_save = rescued_on_the_default_layout(monkeypatch)
    assert ruling.load(FIRST_RESCUE)["rescued_from"] == str(DEFAULT_RULING)
    # A rescue of the rescue keeps the first place, not the first rescue's.
    saves_that_fail(monkeypatch, 1, PermissionError(13, "Permission denied"))
    run("judge", "--resume", FIRST_RESCUE, client=opus_judge().client())
    second = "sitting.claude-opus-5-6.rescued-2.json"
    monkeypatch.setattr(ruling, "save", real_save)
    assert ruling.load(second)["rescued_from"] == str(DEFAULT_RULING)
    assert ruling.faults(ruling.load(second), sitting.read_bytes()) == []


def test_the_place_a_rescue_keeps_must_be_text(made):
    sheet_file, _ = made
    assert ruling.faults(sheet_file | {"rescued_from": "rulings/x.json"}) == []
    assert ruling.faults(sheet_file | {"rescued_from": 7}) == [
        "the place it was rescued from is not text"
    ]


def test_a_rescue_of_a_rescue_is_moved_into_rulings_whatever_its_originals_name(
    tmp_path, sitting, monkeypatch
):
    # The original is rulings/r.json: each rescue still goes into rulings/ under its own name.
    real_save = saves_that_fail(monkeypatch, 2, PermissionError(13, "Permission denied"))
    code, printed = run(
        "judge", "sitting.json", "--out", "rulings/r.json", client=opus_judge().client()
    )
    assert code == 1
    assert printed.splitlines()[-1] == "Move it with: mv -n r.rescued.json rulings/"
    saves_that_fail(monkeypatch, 1, PermissionError(13, "Permission denied"))
    code, printed = run("judge", "--resume", "r.rescued.json", client=opus_judge().client())
    assert code == 1
    assert printed.splitlines()[-1] == "Move it with: mv -n r.rescued-2.json rulings/"
    assert "rulings/r.json" not in printed.splitlines()[-1]
    monkeypatch.setattr(ruling, "save", real_save)


def test_a_file_named_as_a_rescue_by_hand_is_never_told_to_move(tmp_path, sitting):
    code, printed = run(
        "judge", "sitting.json", "--out", "my.rescued.json", client=opus_judge().client()
    )
    assert code == 0
    assert printed.splitlines()[-1] == "Print it again with: cbc ruling my.rescued.json"
    assert "move it" not in printed.lower()
    assert "rescued_from" not in ruling.load("my.rescued.json")


def test_resume_on_a_finished_rescue_reminds_you_to_move_it(tmp_path, sitting, monkeypatch):
    real_save = rescued_on_the_default_layout(monkeypatch)
    monkeypatch.setattr(ruling, "save", real_save)
    assert run("judge", "--resume", FIRST_RESCUE, client=opus_judge().client())[0] == 0
    server = opus_judge()
    code, printed = run("judge", "--resume", FIRST_RESCUE, client=server.client())
    assert code == 2
    assert server.requests == []
    lines = printed.splitlines()
    assert lines[:2] == [
        f"{FIRST_RESCUE} already holds all 3 rulings.",
        f"Print it with: cbc ruling {FIRST_RESCUE}",
    ]
    assert flat("\n".join(lines[2:])) == f"{cli_module.MOVE_INTO_RULINGS} {MOVE_FIRST}"
    # Moved into rulings/, it is where the tally finds it, and is not told to move again.
    moved(MOVE_FIRST)
    in_place = f"rulings/{FIRST_RESCUE}"
    code, printed = run("judge", "--resume", in_place, client=server.client())
    assert code == 2
    assert printed.splitlines()[-1] == f"Print it with: cbc ruling {in_place}"
    assert "move it" not in printed.lower()
    # Nor when it is named from another folder.
    whole = Path(in_place).resolve()
    Path("elsewhere").mkdir()
    monkeypatch.chdir("elsewhere")
    code, printed = run("judge", "--resume", str(whole), "--record", str(sitting))
    assert code == 2
    assert "move it" not in printed.lower()


# --- Whatever is at the original's place, a rescue is moved into rulings/ beside it ---------------


@pytest.mark.parametrize(
    "what",
    [
        "finished, same judging",
        "finished, another seed",
        "unfinished, another seed",
        "unfinished, another judging",
        "unfinished, another sitting",
    ],
)
def test_a_rescue_is_never_moved_over_a_file_of_another_judging_or_a_finished_one(
    tmp_path, sitting, monkeypatch, what
):
    real_save = rescued_on_the_default_layout(monkeypatch)
    there = ruling.load(DEFAULT_RULING)
    if what.startswith("finished"):
        there["rulings"] = there["rulings"] * 3
    if "seed" in what:
        there["seed"] += 1
    if "judging" in what and "same" not in what:
        there["judged"] = "2026-12-22T19:00:00Z"
    if "sitting" in what:
        there["sitting"] = "0" * 64
    real_save(there, DEFAULT_RULING)
    kept = DEFAULT_RULING.read_bytes()
    saves_that_fail(monkeypatch, 1, PermissionError(13, "Permission denied"))
    code, printed = run("judge", "--resume", FIRST_RESCUE, client=opus_judge().client())
    if what == "finished, same judging":
        # A finished copy of the same judging holds more: nothing is paid for again.
        assert code == 2
        assert "That copy is finished." in flat(printed)
    else:
        assert code == 1
        second = "sitting.claude-opus-5-6.rescued-2.json"
        assert printed.splitlines()[-1] == f"Move it with: mv -n {second} rulings/"
        monkeypatch.setattr(ruling, "save", real_save)
        moved(printed.splitlines()[-1])
    assert str(DEFAULT_RULING) not in [
        word
        for line in printed.splitlines()
        for word in line.split()
        if line.startswith("Move it with:")
    ]
    # The file there is kept as it was.
    assert DEFAULT_RULING.read_bytes() == kept
    fits_the_terminal(printed)


@pytest.mark.parametrize("changed", ["sitting", "rubric_sha256", "instructions_sha256"])
def test_a_finished_file_of_another_sitting_or_rubric_is_not_called_this_sittings_judging(
    tmp_path, sitting, changed
):
    code, _, out = judged(tmp_path, sitting, opus_judge())
    assert code == 0
    sheet_file = ruling.load(out) | {changed: "2" * 64}
    ruling.save(sheet_file, out)
    server = opus_judge()
    code, printed = run("judge", "sitting.json", "--out", str(out), client=server.client())
    assert code == 2
    assert server.requests == []
    assert "finished judging of this sitting" not in printed
    assert flat(printed) == (
        f"{out} already exists. Name another file with --out. Print it with: cbc ruling {out}"
    )


@pytest.mark.parametrize("where", ["--resume", "--resume --record", "ruling", "ruling --record"])
def test_every_could_not_read_message_ends_with_one_full_stop(tmp_path, sitting, where):
    name = unfinished_file(tmp_path, sitting)
    command = {
        "--resume": ["judge", "--resume", "missing.json"],
        "--resume --record": ["judge", "--resume", name, "--record", "missing.json"],
        "ruling": ["ruling", "missing.json"],
        "ruling --record": ["ruling", name, "--record", "missing.json"],
    }[where]
    kind = "a record" if "--record" in where else "a ruling"
    code, printed = run(*command, client=opus_judge().client())
    assert code in (1, 2)
    assert flat(printed) == (f"Could not read {kind} from missing.json: No such file or directory.")


# --- Records that are not UTF-8, names debate cannot print, and a closed stdout -------------------


@pytest.mark.parametrize("command, code", [("judge", 2), ("verify", 1), ("replay", 1)])
def test_a_record_that_is_not_utf8_text_says_so(tmp_path, sitting_bytes, command, code):
    Path("latin.json").write_bytes(sitting_bytes.replace(b"Broad", b"Br\xf6ad", 1))
    server = opus_judge()
    found = run(command, "latin.json", client=server.client())
    assert found == (code, "Could not read a record from latin.json: it is not UTF-8 text.\n")
    assert server.requests == []


@pytest.mark.parametrize(
    "name, said",
    [
        ("s\x1b[2Jx.json", "holds a control character"),
        ("s\nx.json", "holds a control character"),
        ("s\udcff.json", "is not valid UTF-8"),
    ],
)
def test_debate_refuses_an_out_name_a_command_to_copy_could_not_carry(tmp_path, name, said):
    # The client is never used: the name is refused before any request.
    code, printed = run("debate", "This house would test.", "--out", name, client=object())
    assert (code, flat(printed)) == (
        2,
        f"The record's name given with --out {said}, so it could not be printed in a command "
        "to copy. Name another file with --out.",
    )
    assert list(tmp_path.iterdir()) == []


def test_a_replay_with_stdout_closed_ends_quietly(tmp_path, sitting, monkeypatch):
    # With stdout closed when Python begins, sys.stdout is None: nothing can be printed.
    monkeypatch.setattr("sys.stdout", None)
    assert main(["replay", "sitting.json"]) == 1
    from cbc import printer

    assert printer._say(None, "nothing to print to") is None


def test_a_debate_with_stdout_closed_ends_quietly_before_any_request(tmp_path, monkeypatch):
    # The client is never used: with nowhere to show the speeches, none is asked for, and no
    # record is written.
    monkeypatch.setattr("sys.stdout", None)
    assert main(["debate", "This house would test.", "--out", "d.json"], client=object()) == 1
    assert list(tmp_path.iterdir()) == []


# --- A sitting is judged once by one judge: what cbc judge finds before any request -------------


def test_a_judging_of_a_record_saved_again_is_not_offered_to_carry_on(tmp_path, sitting):
    code, _, out = judged(tmp_path, sitting, opus_judge(), "--max-cost", "0.03")
    assert code == 0
    # The same sitting, saved again with other bytes: the unfinished judging cannot be carried
    # on with it, so no command is offered, and no new judging is begun.
    original = sitting.read_bytes()
    record = json.loads(original)
    sitting.write_text(json.dumps(record, indent=4, ensure_ascii=False) + "\n", encoding="utf-8")
    server = opus_judge()
    code, printed = run("judge", "sitting.json", "--out", "again.json", client=server.client())
    assert (code, server.requests) == (2, [])
    assert flat(printed) == (
        f"{out} holds a judging of this sitting by the same judge, claude-opus-5-6 at effort "
        "high, under the same rubric and instructions: 1 of 3 rulings. cbc tally counts only "
        "the first judging of a sitting, so a new judging by this judge would be paid for and "
        "never counted. It cannot be carried on from this record: the record given is not the "
        "one it judged (its SHA-256 differs), as when the record has been saved again with "
        "other bytes. Restore the record as it was judged (from git, say), then carry the file "
        "on with cbc judge --resume. Another model (--model) may still judge the sitting, or "
        "another effort (--effort, with --out naming a new .json file in rulings/): the tally "
        "lists those rulings under their own judge."
    )
    assert "with:" not in printed
    assert not Path("again.json").exists()
    fits_the_terminal(printed)
    # The route the screen gives: the record restored as it was judged, then carried on.
    sitting.write_bytes(original)
    code, _ = run("judge", "--resume", str(out), client=opus_judge().client())
    assert code == 0
    assert len(ruling.load(out)["rulings"]) == 3


def test_a_rescue_moved_into_rulings_is_found_and_carried_on_there(tmp_path, sitting, monkeypatch):
    rescued_before_any_save(monkeypatch)
    Path("rulings").mkdir(exist_ok=True)
    moved(MOVE_FIRST)
    in_place = f"rulings/{FIRST_RESCUE}"
    server = opus_judge()
    for out in ([], ["--out", "rulings/other.json"]):
        code, printed = run("judge", "sitting.json", *out, client=server.client())
        assert (code, server.requests) == (2, [])
        assert flat(printed).startswith(f"{in_place} holds a judging of this sitting")
        # Already in rulings/, it is offered to be carried on, and not told to move.
        assert printed.splitlines()[-1] == f"Carry on with: cbc judge --resume {in_place}"
    assert not DEFAULT_RULING.exists()


def test_resume_names_a_copy_in_rulings_that_holds_more(tmp_path, sitting, monkeypatch):
    # The original, in rulings/, was carried on apart to 2 rulings; a copy of it taken at 1
    # ruling is here. Carrying that copy on would pay for ruling 2 again.
    code, _ = run("judge", "sitting.json", "--max-cost", "0.03", client=opus_judge().client())
    assert code == 0
    shutil.copy(DEFAULT_RULING, "copy.json")
    code, _ = run(
        "judge",
        "--resume",
        str(DEFAULT_RULING),
        "--max-cost",
        "0.06",
        client=opus_judge().client(),
    )
    assert code == 0
    assert len(ruling.load(DEFAULT_RULING)["rulings"]) == 2
    server = opus_judge()
    code, printed = run("judge", "--resume", "copy.json", client=server.client())
    assert (code, server.requests) == (2, [])
    assert flat(printed) == (
        "Another copy of this judging holds 2 of 3 rulings, more than the 1 in copy.json. "
        f"Carrying that file on would pay for them again. The copy is {DEFAULT_RULING}. Carry "
        f"that copy on instead. Carry on with: cbc judge --resume {DEFAULT_RULING}"
    )
    fits_the_terminal(printed)


def test_a_copy_named_in_a_refusal_with_a_path_no_command_can_carry_says_so(tmp_path, sitting):
    # A ruling file whose name holds a control character is found all the same, but no
    # command can be printed for it: the screen says to rename it, and offers none.
    code, _, out = judged(tmp_path, sitting, opus_judge(), "--max-cost", "0.03")
    assert code == 0
    shutil.copy(out, "copy.json")
    code, _ = run("judge", "--resume", str(out), "--max-cost", "0.06", client=opus_judge().client())
    assert code == 0
    Path("rulings").mkdir()
    odd = Path("rulings/r\x1fx.json")
    out.rename(odd)
    server = opus_judge()
    code, printed = run("judge", "sitting.json", "--out", "new.json", client=server.client())
    assert (code, server.requests) == (2, [])
    assert flat(printed).startswith("rulings/r\\x1fx.json holds a judging of this sitting")
    assert flat(printed).endswith(f"Carry it on instead. {cli_module.NO_COMMAND}")
    code, printed = run("judge", "--resume", "copy.json", client=server.client())
    assert (code, server.requests) == (2, [])
    assert flat(printed).endswith(f"Carry that copy on instead. {cli_module.NO_COMMAND}")
    assert "\x1f" not in printed
    # Finished, it is said to be finished, with no command to print it.
    odd.rename(out)
    code, _ = run("judge", "--resume", str(out), client=opus_judge().client())
    assert code == 0
    out.rename(odd)
    code, printed = run("judge", "sitting.json", "--out", "new.json", client=server.client())
    assert code == 2
    assert "It is finished. Another model" in flat(printed)
    assert "Print it with:" not in printed
    code, printed = run("judge", "--resume", "copy.json", client=server.client())
    assert code == 2
    assert flat(printed).endswith("That copy is finished.")
    assert server.requests == []


def test_the_out_help_says_a_live_ruling_file_goes_directly_in_rulings():
    commands = build_parser()._subparsers._group_actions[0].choices
    assert (
        "where the ruling file is saved: for a live record, a .json file directly in rulings/ "
        "(default: rulings/<record name>.<judge model>.json)"
        in flat(commands["judge"].format_help())
    )


# --- A refusal offers a command only when that command would be taken ---------------------------


def carried_on_as_offered(printed, server):
    """Run every "Carry on with:" line a screen offers. Returns their exit codes."""
    codes = []
    for line in printed.splitlines():
        if line.startswith("Carry on with: "):
            command = shlex.split(line.removeprefix("Carry on with: "))
            codes.append(run(*command[1:], client=server.client())[0])
    return codes


def test_an_unfinished_ruling_by_another_effort_is_not_offered_to_the_plans_judge(
    tmp_path, sitting
):
    # An unfinished ruling at effort medium sits at the default name. The plan's judge, at
    # high, is not offered to carry it on: that would pay for rulings at medium.
    code, _ = run(
        "judge",
        "sitting.json",
        "--effort",
        "medium",
        "--max-cost",
        "0.03",
        client=opus_judge().client(),
    )
    assert code == 0
    assert len(ruling.load(DEFAULT_RULING)["rulings"]) == 1
    server = opus_judge()
    code, printed = run("judge", "sitting.json", client=server.client())
    assert (code, server.requests) == (2, [])
    assert flat(printed) == (
        f"{DEFAULT_RULING} already exists. It cannot be carried on by this judge, so name "
        "another file with --out. It was begun by another judge, claude-opus-5-6 at effort "
        "medium, which would make the rulings still to come."
    )
    assert carried_on_as_offered(printed, server) == []
    fits_the_terminal(printed)


@pytest.mark.parametrize("part", ["rubric_sha256", "instructions_sha256"])
def test_an_unfinished_ruling_begun_otherwise_is_not_offered_to_carry_on(tmp_path, sitting, part):
    code, _, out = judged(tmp_path, sitting, opus_judge(), "--max-cost", "0.03")
    assert code == 0
    sheet = ruling.load(out)
    sheet[part] = "0" * 64
    ruling.save(sheet, out)
    server = opus_judge()
    code, printed = run("judge", "sitting.json", "--out", str(out), client=server.client())
    assert (code, server.requests) == (2, [])
    why = {
        "rubric_sha256": "It was begun under another rubric.",
        "instructions_sha256": "It was begun with other instructions for the judge.",
    }[part]
    assert flat(printed) == (
        f"{out} already exists. It cannot be carried on by this judge, so name another file "
        f"with --out. {why}"
    )
    assert carried_on_as_offered(printed, server) == []
    # --resume refuses it too, so no command was held back that would have been taken.
    code, _ = run("judge", "--resume", str(out), client=server.client())
    assert (code, server.requests) == (2, [])


def test_a_ruling_file_that_does_not_hold_is_not_offered_to_carry_on(tmp_path, sitting):
    # A ruling file of this sitting by this judge that holds no ruling, made by hand: --resume
    # refuses it, so the refusal to judge again says why and offers no command.
    data = sitting.read_bytes()
    sheet = ruling.new_ruling_file(
        record=json.loads(data),
        record_name="sitting.json",
        record_bytes=data,
        settings=DEFAULTS,
        seed=judge.seed_of(data),
        seed_source="record",
        provenance="stand-in",
        judged="2026-12-23T09:00:00Z",
        rubric=judge.rubric_text(),
    )
    ruling.save(sheet, DEFAULT_RULING)
    server = opus_judge()
    code, printed = run("judge", "sitting.json", client=server.client())
    assert (code, server.requests) == (2, [])
    assert "Carry on with:" not in printed
    assert flat(printed).startswith(
        f"{DEFAULT_RULING} holds a judging of this sitting by the same judge, claude-opus-5-6 "
        "at effort high, under the same rubric and instructions: 0 of 3 rulings."
    )
    assert (
        "It cannot be carried on. The ruling in rulings/sitting.claude-opus-5-6.json does not "
        "hold: a ruling file holds one to three rulings; this one holds 0"
    ) in flat(printed)
    fits_the_terminal(printed)


def test_another_effort_is_told_it_needs_a_file_of_its_own(tmp_path, sitting):
    code, _ = run("judge", "sitting.json", client=opus_judge().client())
    assert code == 0
    code, printed = run("judge", "sitting.json", client=opus_judge().client())
    assert code == 2
    assert flat(printed).endswith(
        "Another model (--model) may still judge the sitting, or another effort (--effort, "
        "with --out naming a new .json file in rulings/): the tally lists those rulings under "
        "their own judge."
    )
    # As the screen says, another effort judges with a file of its own.
    code, _ = run(
        "judge",
        "sitting.json",
        "--effort",
        "medium",
        "--out",
        "rulings/medium.json",
        client=opus_judge().client(),
    )
    assert code == 0


def test_a_rescue_never_keeps_an_absolute_path(tmp_path, sitting, monkeypatch):
    # A ruling file is committed, so the place a rescue keeps is never an absolute path, even
    # when the file it was rescued from was named by one.
    Path("rulings").mkdir()
    out = tmp_path / "rulings" / "s.json"
    real_save = saves_that_fail(monkeypatch, 2, PermissionError(13, "Permission denied"))
    code, _ = run("judge", "sitting.json", "--out", str(out), client=opus_judge().client())
    assert code == 1
    assert ruling.load("s.rescued.json")["rescued_from"] == "rulings/s.json"
    # Carried on by an absolute path, and rescued again, it keeps the same place.
    monkeypatch.setattr(ruling, "save", real_save)
    saves_that_fail(monkeypatch, 1, PermissionError(13, "Permission denied"))
    rescue = tmp_path / "s.rescued.json"
    code, _ = run("judge", "--resume", str(rescue), client=opus_judge().client())
    assert code == 1
    assert ruling.load("s.rescued-2.json")["rescued_from"] == "rulings/s.json"


def test_a_rescue_of_a_rescue_names_both_files_to_move(tmp_path, sitting, monkeypatch):
    # The rescue carried on is outside rulings/, and its own save fails: the screen says to
    # move the new rescue in, and the one carried on too, so neither is left behind.
    rescued_before_any_save(monkeypatch)
    saves_that_fail(monkeypatch, 1, PermissionError(13, "Permission denied"))
    code, printed = run("judge", "--resume", FIRST_RESCUE, client=opus_judge().client())
    assert code == 1
    second = "sitting.claude-opus-5-6.rescued-2.json"
    lines = printed.splitlines()
    assert lines[-1] == f"Move it with: mv -n {second} rulings/"
    assert flat(printed).endswith(
        "The rescue this run carried on goes into rulings/ as well, under its own name: "
        f"{FIRST_RESCUE}. {MOVE_FIRST} {cli_module.MOVE_NEW_RESCUE} {lines[-1]}"
    )
    fits_the_terminal(printed)


def test_a_room_of_no_tokens_is_refused_in_plain_words(tmp_path, sitting):
    server = opus_judge()
    code, printed = run("judge", "sitting.json", "--max-tokens", "0", client=server.client())
    assert (code, printed, server.requests) == (2, "--max-tokens must be at least 1.\n", [])


def test_a_ruling_file_that_is_not_utf8_is_said_so_in_plain_words(tmp_path, sitting):
    Path("r.json").write_bytes(b"\xff{}")
    code, printed = run("ruling", "r.json")
    assert code == 1
    assert flat(printed) == "Could not read a ruling from r.json: it is not UTF-8 text."
    code, printed = run("tally", "r.json", "--docket", str(ROOT / "docket" / "motions.md"))
    assert "r.json: it could not be read as a ruling file: it is not UTF-8 text." in flat(printed)
    assert "codec" not in printed


def test_the_lists_of_frozen_parts_name_the_system_block():
    # Every part instructions() hashes is named where the README and the plan list them,
    # the system block that carries the rubric's cache mark among them.
    part = "the system block that holds the rubric, with its cache mark"
    assert ["the system block, its rubric left out", judge._SYSTEM_BLOCK] in judge.instructions()
    for name in ("README.md", "docs/judging-plan.md"):
        assert f"the words before the transcript, {part}, the form" in flat(
            (ROOT / name).read_text(encoding="utf-8")
        ), name
    # The settings a ruling file keeps are not hashed, and the docstring says so.
    assert "the settings a ruling file keeps" in flat(judge.instructions.__doc__)


def test_a_run_never_replaces_a_ruling_file_another_run_saved_first(tmp_path, sitting, monkeypatch):
    # Two runs of one judging overlap: while this one waits for its first ruling, another
    # saves a ruling file where this one would. This run's first save replaces nothing: its
    # paid ruling goes to a rescue file, and the other run's file is left as it was.
    other = b'{"saved": "by another run"}\n'
    unguarded = judge.rule

    def another_run_saves_first(*args, **kwargs):
        made = unguarded(*args, **kwargs)
        if not DEFAULT_RULING.exists():
            DEFAULT_RULING.parent.mkdir(exist_ok=True)
            DEFAULT_RULING.write_bytes(other)
        return made

    monkeypatch.setattr(judge, "rule", another_run_saves_first)
    code, printed = run("judge", "sitting.json", client=opus_judge().client())
    assert code == 1
    assert DEFAULT_RULING.read_bytes() == other
    assert len(ruling.load(FIRST_RESCUE)["rulings"]) == 1
    assert (
        f"The ruling file could not be saved to {DEFAULT_RULING}. Another run saved a file "
        "there while this one was judging."
    ) in flat(printed)
    assert printed.splitlines()[-1] == MOVE_FIRST
    assert not Path(f"{DEFAULT_RULING}.tmp").exists()
    # The README says what this check does not stop.
    assert (
        "It looks once, before the first request, so judge a sitting in one run at a time: a "
        "run begun while another is still waiting for its first ruling is not refused, though "
        "its first save never replaces the other's file, and its ruling goes to a rescue file."
    ) in flat((ROOT / "README.md").read_text(encoding="utf-8"))


def test_two_first_saves_that_meet_each_keep_their_own_bytes(tmp_path, monkeypatch):
    # Two runs' first saves meet, by hand: A writes its draft, B writes its draft, A links,
    # B links. Each wrote a draft of its own, so A's file holds A's bytes, B is refused,
    # and no draft is left.
    real_link = os.link
    waiting = []
    refused = []

    def link(source, destination):
        if not waiting:  # A is about to link: B saves first, up to its own link
            waiting.append((source, destination))
            try:
                ruling.save({"by": "B"}, Path("r.json"), replace=False)
            except FileExistsError:
                refused.append("B")
            return None  # A's link was made just before B's
        real_link(*waiting[0])  # A links
        return real_link(source, destination)  # then B links

    monkeypatch.setattr(os, "link", link)
    ruling.save({"by": "A"}, Path("r.json"), replace=False)
    assert ruling.load("r.json") == {"by": "A"}
    assert refused == ["B"]
    assert sorted(path.name for path in tmp_path.iterdir()) == ["r.json"]


def _fails_on_text(monkeypatch):
    return {"rulings": ["\ud83d"]}  # text UTF-8 cannot hold


def _fails_to_move(monkeypatch):
    def refused(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(os, "replace", refused)
    return {"rulings": [1]}


def _stopped_by_hand(monkeypatch):
    def stop(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(json, "dump", stop)
    return {"rulings": [1]}


@pytest.mark.parametrize(
    "replace, how",
    [
        (True, _fails_on_text),
        (True, _fails_to_move),
        (True, _stopped_by_hand),
        (False, _fails_on_text),
        (False, _stopped_by_hand),
        (False, None),  # the name is taken
    ],
)
def test_a_save_that_fails_leaves_no_draft_behind(tmp_path, monkeypatch, replace, how):
    taken = Path("r.json")
    taken.write_text("keep me\n", encoding="utf-8")
    sheet_file = {"rulings": [1]} if how is None else how(monkeypatch)
    with pytest.raises((OSError, ValueError, KeyboardInterrupt)):
        ruling.save(sheet_file, taken, replace=replace)
    assert taken.read_text(encoding="utf-8") == "keep me\n"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["r.json"]


def test_a_saved_ruling_file_has_the_mode_any_new_file_has(tmp_path):
    # The draft is made readable by its owner alone; the file it becomes is not.
    old = os.umask(0o027)
    try:
        ruling.save({"rulings": []}, Path("r.json"))
        Path("plain.txt").write_text("x", encoding="utf-8")
    finally:
        os.umask(old)
    modes = {stat.S_IMODE(os.stat(name).st_mode) for name in ("r.json", "plain.txt")}
    assert modes == {0o640}


@pytest.mark.parametrize("links", [True, False])
def test_a_save_that_must_replace_nothing_never_does(tmp_path, monkeypatch, links):
    # Where the folder holds no links, the name is checked before the draft is moved.
    if not links:

        def no_links(*args, **kwargs):
            raise PermissionError(1, "Operation not permitted")

        monkeypatch.setattr(os, "link", no_links)
    taken = Path("taken.json")
    taken.write_text("keep me\n", encoding="utf-8")
    with pytest.raises(FileExistsError):
        ruling.save({"rulings": []}, taken, replace=False)
    assert taken.read_text(encoding="utf-8") == "keep me\n"
    ruling.save({"rulings": [1]}, Path("free.json"), replace=False)
    assert ruling.load("free.json") == {"rulings": [1]}
    assert sorted(path.name for path in tmp_path.iterdir()) == ["free.json", "taken.json"]


# --- A later judging is never carried on, and a shorter copy offers no carry-on ----------------


def a_later_judging(path, hours=1):
    """A copy of the ruling file in `path` as a judging begun `hours` later: by the same
    judge, on the same sitting, so the tally lists it apart and never counts it."""
    later = ruling.load(path)
    later["judged"] = (NOW.replace(hour=NOW.hour + hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return later


def test_resume_refuses_a_later_judging_and_names_the_earlier_one(tmp_path, sitting):
    code, _ = run("judge", "sitting.json", "--max-cost", "0.03", client=opus_judge().client())
    assert code == 0
    ruling.save(a_later_judging(DEFAULT_RULING), "later.json")
    server = opus_judge()
    code, printed = run("judge", "--resume", "later.json", client=server.client())
    assert (code, server.requests) == (2, [])
    assert flat(printed).startswith(
        "later.json holds a later judging than one kept here: cbc tally counts only the first "
        "judging of a sitting, so carrying this file on would be paid for and never counted. "
        f"The earlier judging, by the same judge, holds 1 of 3 rulings in {DEFAULT_RULING}. "
        "Carry that judging on instead."
    )
    fits_the_terminal(printed)
    # The command it offers carries the earlier judging on, and the later one stays as it was.
    assert carried_on_as_offered(printed, server) == [0]
    assert len(ruling.load(DEFAULT_RULING)["rulings"]) == 3
    assert len(ruling.load("later.json")["rulings"]) == 1


def test_resume_carries_on_the_first_judging_beside_a_later_one(tmp_path, sitting):
    code, _ = run("judge", "sitting.json", "--max-cost", "0.03", client=opus_judge().client())
    assert code == 0
    ruling.save(a_later_judging(DEFAULT_RULING), "later.json")
    server = opus_judge()
    code, printed = run("judge", "--resume", str(DEFAULT_RULING), client=server.client())
    assert code == 0, printed
    assert len(server.requests) == 2


def test_a_run_that_meets_an_earlier_judging_on_its_first_save_offers_no_carry_on(
    tmp_path, sitting, monkeypatch
):
    # Another run of the same judge began first and saved its file while this one waited for
    # its first ruling. The tally counts that run's judging, so this one's rescue is kept and
    # moved in, but never carried on.
    (tmp_path / "apart").mkdir()
    shutil.copy(sitting, tmp_path / "apart" / "sitting.json")
    monkeypatch.chdir(tmp_path / "apart")
    first = main(
        ["judge", "sitting.json", "--max-cost", "0.03"],
        client=opus_judge().client(),
        out=io.StringIO(),
        now=NOW.replace(hour=NOW.hour - 1),
    )
    assert first == 0
    monkeypatch.chdir(tmp_path)
    unguarded = judge.rule

    def the_earlier_run_saves_first(*args, **kwargs):
        made = unguarded(*args, **kwargs)
        if not DEFAULT_RULING.exists():
            DEFAULT_RULING.parent.mkdir(exist_ok=True)
            shutil.copy(tmp_path / "apart" / DEFAULT_RULING, DEFAULT_RULING)
        return made

    monkeypatch.setattr(judge, "rule", the_earlier_run_saves_first)
    code, printed = run("judge", "sitting.json", client=opus_judge().client())
    assert code == 1
    assert len(ruling.load(FIRST_RESCUE)["rulings"]) == 1
    assert not [line for line in printed.splitlines() if line.startswith("Carry on with")]
    assert (
        "Do not carry it on: cbc tally counts only the first judging of a sitting, so carrying "
        "this one on would be paid for and never counted. The earlier judging by the same "
        f"judge is in {DEFAULT_RULING}."
    ) in flat(printed)
    assert printed.splitlines()[-1] == MOVE_FIRST
    fits_the_terminal(printed)
    monkeypatch.setattr(judge, "rule", unguarded)
    server = opus_judge()
    code, printed = run("judge", "--resume", FIRST_RESCUE, client=server.client())
    assert (code, server.requests) == (2, [])
    assert "holds a later judging than one kept here" in flat(printed)


def test_printing_a_shorter_copy_offers_the_copy_that_holds_more(tmp_path, sitting, monkeypatch):
    # The original in rulings/ holds 1 ruling and its rescue 2. Printing the original names
    # the rescue and its command, and offers no command for the original, which --resume
    # would refuse.
    monkeypatch.setattr(ruling, "save", rescued_on_the_default_layout(monkeypatch))
    code, printed = run("ruling", str(DEFAULT_RULING))
    assert code == 0
    shown = flat(printed)
    assert "This ruling file is unfinished: it holds 1 of 3 rulings." in shown
    assert f"Carry it on with: cbc judge --resume {DEFAULT_RULING}" not in printed
    assert (
        f"Another copy of this judging holds 2 of 3 rulings, more than the 1 in {DEFAULT_RULING}."
    ) in shown
    fits_the_terminal(printed)
    server = opus_judge()
    assert carried_on_as_offered(printed, server) == [0]
    assert len(ruling.load(FIRST_RESCUE)["rulings"]) == 3
    # The fullest copy is printed with its own command, as before.
    code, printed = run("ruling", str(DEFAULT_RULING))
    assert "That copy is finished." in flat(printed)
    assert not [line for line in printed.splitlines() if "--resume" in line]


def test_printing_a_later_judging_offers_no_command_to_carry_it_on(tmp_path, sitting):
    code, _ = run("judge", "sitting.json", "--max-cost", "0.03", client=opus_judge().client())
    assert code == 0
    ruling.save(a_later_judging(DEFAULT_RULING), "later.json")
    code, printed = run("ruling", "later.json")
    assert code == 0
    assert "Carry it on with:" not in printed
    assert "later.json holds a later judging than one kept here" in flat(printed)
    assert f"Carry on with: cbc judge --resume {DEFAULT_RULING}" in printed.splitlines()


def test_a_rescue_moved_in_before_it_was_carried_on_is_found_in_rulings(
    tmp_path, sitting, monkeypatch
):
    # The screen offers the rescue's command and says to move it in. Moved first, the rescue
    # is not where the command names it, and the refusal names it in rulings/.
    monkeypatch.setattr(ruling, "save", rescued_on_the_default_layout(monkeypatch))
    shutil.move(FIRST_RESCUE, f"rulings/{FIRST_RESCUE}")
    server = opus_judge()
    code, printed = run("judge", "--resume", FIRST_RESCUE, client=server.client())
    assert (code, server.requests) == (2, [])
    assert flat(printed).startswith(
        f"Could not read a ruling from {FIRST_RESCUE}: No such file or directory. A file of "
        "that name is in rulings/, as a rescue moved in is. Carry it on from there."
    )
    assert f"Carry on with: cbc judge --resume rulings/{FIRST_RESCUE}" in printed.splitlines()
    assert carried_on_as_offered(printed, server) == [0]
    assert len(ruling.load(f"rulings/{FIRST_RESCUE}")["rulings"]) == 3


def test_a_finished_file_of_the_same_name_in_rulings_is_offered_to_print_not_carry_on(
    tmp_path, sitting
):
    # Named for --resume where it is not, a finished ruling file in rulings/ gets the command
    # its state calls for, and no word of a rescue: its name is not one.
    code, _ = run("judge", "sitting.json", client=opus_judge().client())
    assert code == 0
    name = DEFAULT_RULING.name
    code, printed = run("judge", "--resume", name, client=opus_judge().client())
    assert code == 2
    shown = flat(printed)
    assert "A file of that name is in rulings/, and it holds all 3 rulings." in shown
    assert "rescue" not in shown
    assert printed.splitlines()[-1] == f"Print it with: cbc ruling {DEFAULT_RULING}"
    code, printed = run(*shlex.split(printed.splitlines()[-1].split(": ", 1)[1])[1:])
    assert code == 0


def test_a_rescue_moved_in_before_it_was_printed_is_found_in_rulings(
    tmp_path, sitting, monkeypatch
):
    # The finish screen offers to print the rescue and says to move it in. Moved first, the
    # rescue is not where the print command names it, and the refusal names it in rulings/.
    monkeypatch.setattr(ruling, "save", rescued_on_the_default_layout(monkeypatch))
    shutil.move(FIRST_RESCUE, f"rulings/{FIRST_RESCUE}")
    code, printed = run("ruling", FIRST_RESCUE)
    assert code == 1
    assert flat(printed).startswith(
        f"Could not read a ruling from {FIRST_RESCUE}: No such file or directory. A file of "
        "that name is in rulings/, as a rescue moved in is. Print it from there."
    )
    offered = f"Print it with: cbc ruling rulings/{FIRST_RESCUE}"
    assert printed.splitlines()[-1] == offered
    code, printed = run(*shlex.split(offered.split(": ", 1)[1])[1:])
    assert code == 0
    assert printed.startswith("The ruling on: ")


def test_a_file_missing_from_here_and_from_rulings_gets_no_print_command(tmp_path, sitting):
    code, printed = run("ruling", "nowhere.json")
    assert code == 1
    assert flat(printed) == "Could not read a ruling from nowhere.json: No such file or directory."


def test_a_resumed_judging_says_its_ceiling_is_for_the_rulings_to_come(tmp_path, sitting):
    code, _ = run("judge", "sitting.json", "--max-cost", "0.03", client=opus_judge().client())
    assert code == 0
    spent, _ = ruling.cost(ruling.load(DEFAULT_RULING))
    code, printed = run(
        "judge", "--resume", str(DEFAULT_RULING), "--max-cost", "0", client=opus_judge().client()
    )
    assert code == 0
    shown = flat(printed)
    assert shown.startswith("2 rulings to come, on claude-opus-5-6")
    assert re.search(r"At most about \$\d+\.\d+ for the rulings to come\.", shown)
    assert (
        f"Spent on this ruling file before: about {dollars(spent)}, which counts against "
        "--max-cost."
    ) in shown
    assert " in all." not in shown
    fits_the_terminal(printed)
