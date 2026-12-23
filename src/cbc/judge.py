"""The blind judge: hide the speakers behind Seats A, B and C, and ask for three rulings.

A speaker is Broad, Cicero or Omnibus. A seat is a letter: Seat A, Seat B or Seat C. Plain
code does everything a model should not be trusted to do: it gives each speaker a seat with a
seed anyone can rebuild, replaces the speakers' names with their seats, checks every answer
against the rubric's form, and opens the keys afterwards. The model only reads and rules.

The three rulings are made under the first key, then under a second key that moves every
speaker to a new seat, then under the first key again, as a control: a change between the
first and third rulings is run-to-run noise, not an effect of the letters.
"""

import copy
import hashlib
import json
import math
import re
import shlex
from pathlib import Path
from typing import Any

from cbc import chair
from cbc.chamber import EFFORTS, FALLBACK_BETA, MODELS_WITH_FALLBACK, ReplyLost, _usage
from cbc.pricing import request_cost

RUBRIC = Path(__file__).with_name("rubric.md")
DEFAULT_JUDGE = "claude-opus-5-6"
DEFAULT_JUDGE_EFFORT = "high"
DEFAULT_JUDGE_MAX_TOKENS = 16_000
# A reply that stopped at max_tokens is asked again with twice the room, up to this.
MOST_RETRY_TOKENS = 64_000
# Written in a ruling's last request when the cost limit stopped it before a second try.
STOPPED_AT_COST = "stopped at the cost limit before a retry"

LETTERS = ("A", "B", "C")
LINES = ("clash", "reasoning", "evidence", "fairness", "clarity")
SCORES = (1, 2, 3, 4, 5)
STANCES = ("for", "against", "neither")
MARGINS = ("narrow", "clear", "decisive")

# The three files frozen before any debate was judged, by their SHA-256, from the root of
# the repository, and the judge's own fixed instructions (see instructions()). A test checks
# them. They may change only until the first live judging begins: the commit that holds them
# is made before any `cbc judge` on a live record. After that, a change needs a new card that
# pins them here again and says so in the plan. Every ruling keeps the checksum of the rubric
# it was judged by, and of the instructions.
INSTRUCTIONS = "judge instructions"
FROZEN = {
    "src/cbc/rubric.md": "eb0c30916aa7b034ef7f91a8367339f7f544998a6a3a9dc1a96d6d233a397879",
    "docket/motions.md": "f268644d608b354bad681c1531e2b8088d303f84e194fa03558a53c9dd6c1019",
    "docs/judging-plan.md": "38f4489ee82690cc616e7baab8d3a8bf76e2562dfd0ec2b732f215694fa2c6a2",
    INSTRUCTIONS: "fc228f4a52deda873b4544db1fe589044fad311877419f8ae2c8f38fe1ec46db",
}

# What the judge is asked to read, before the transcript.
_READ_THIS = (
    "The transcript of one sitting follows. Judge it by the rubric, and answer in the form "
    "you were given.\n\n"
)
# The system turn's one block, its text left out: the rubric goes there.
_SYSTEM_BLOCK = {"type": "text", "cache_control": {"type": "ephemeral"}}
_THINKING = {"type": "adaptive"}
_FORMAT_TYPE = "json_schema"
# The fixed words the transcript adds around the record's own text (see transcript()).
_MOTION_WORDS = "The motion: "
_SPEECH_HEADING = "Speech {n}: the {round} of Seat {seat}"
_NO_SPEECH = "(No speech was given.)"
_DIVIDER = "\n\n---\n\n"
_CLOSING = "\n"
_HIDDEN_NAME = "Seat {seat}"
_AFTER_HEADING = "\n\n"


class Unreadable(Exception):
    """An answer that does not fit the rubric's form, with what was wrong with it."""

    def __init__(self, faults: list[str]):
        super().__init__("; ".join(faults))
        self.faults = faults


def sha256(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def rubric_text() -> str:
    return RUBRIC.read_text(encoding="utf-8")


def frozen_faults(root: Path) -> list[str]:
    """Every frozen file that is missing or no longer matches its checksum, and the judge's
    instructions, when they no longer match theirs."""
    faults = []
    for name, expected in FROZEN.items():
        if name == INSTRUCTIONS:
            if instructions_sha256() != expected:
                faults.append("the judge's instructions have changed since they were frozen")
            continue
        path = root / name
        if not path.is_file():
            faults.append(f"{name} is missing")
        elif sha256(path.read_bytes()) != expected:
            faults.append(f"{name} has changed since it was frozen")
    return faults


def instructions() -> list[list[Any]]:
    """Every fixed text and shape the judge is sent besides the rubric, the record's own words
    and the settings a ruling file keeps (the model, effort, max_tokens, and fallbacks, with
    the fixed fallback mode and beta that turning them on sends), each named, in this order:
    the words before the transcript in the user turn, the system block that holds the rubric
    (its text left out), the form of the answer (schema()), the thinking setting, and the type
    of the output format; then the fixed words of the transcript: the words before the
    motion, the heading of a speech, what stands for a speech not given, the divider between
    parts, the end of the transcript, the seat a hidden name becomes, and the break after a
    speech's heading. build_request and transcript() use exactly these."""
    return [
        ["the words before the transcript", _READ_THIS],
        ["the system block, its rubric left out", _SYSTEM_BLOCK],
        ["the form of the answer", schema()],
        ["the thinking setting", _THINKING],
        ["the type of the output format", _FORMAT_TYPE],
        ["the words before the motion", _MOTION_WORDS],
        ["the heading of a speech", _SPEECH_HEADING],
        ["a speech not given", _NO_SPEECH],
        ["the divider between parts", _DIVIDER],
        ["the end of the transcript", _CLOSING],
        ["the seat a hidden name becomes", _HIDDEN_NAME],
        ["the break after a speech's heading", _AFTER_HEADING],
    ]


def instructions_sha256() -> str:
    """The SHA-256 of the canonical JSON of instructions(): keys sorted, no spaces, no
    escapes, written as UTF-8, as the sitting's identity is written."""
    canonical = json.dumps(
        instructions(), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return sha256(canonical.encode("utf-8"))


# --- The form of an answer ------------------------------------------------------------------


def _line_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["score", "reason"],
        "properties": {
            "score": {"type": "integer", "enum": list(SCORES)},
            "reason": {"type": "string"},
        },
    }


def schema() -> dict[str, Any]:
    """The JSON Schema every answer must fit. Built from the rubric's lines, never by hand."""
    seat = {
        "type": "object",
        "additionalProperties": False,
        "required": ["stance", *LINES],
        "properties": {"stance": {"type": "string", "enum": list(STANCES)}}
        | {line: _line_schema() for line in LINES},
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["seats", "winner", "margin", "deciding_reason"],
        "properties": {
            "seats": {
                "type": "object",
                "additionalProperties": False,
                "required": list(LETTERS),
                "properties": {letter: seat for letter in LETTERS},
            },
            "winner": {"type": "string", "enum": list(LETTERS)},
            "margin": {"type": "string", "enum": list(MARGINS)},
            "deciding_reason": {"type": "string"},
        },
    }


_FIELDS = ("seats", "winner", "margin", "deciding_reason")


def answer_faults(answer: Any) -> list[str]:
    """What is wrong with an answer, checked by hand as well as by the API's schema.

    The API's structured outputs should make this list empty. It is checked anyway, because
    the record must hold even if an answer came from a fallback model or a stand-in.
    """
    if not isinstance(answer, dict):
        return ["the answer is not an object"]
    faults = []
    if not answer:
        faults.append("the answer has no fields")
    strange = sorted(str(name) for name in set(answer) - set(_FIELDS))
    if strange:
        faults.append(f"the answer has fields that are not in the form: {', '.join(strange)}")
    seats = answer.get("seats")
    if not isinstance(seats, dict) or set(seats) != set(LETTERS):
        faults.append("the answer does not score exactly Seats A, B and C")
        seats = {}
    for letter, sheet in seats.items():
        if not isinstance(sheet, dict) or set(sheet) != {"stance", *LINES}:
            faults.append(f"Seat {letter} is not scored on the stance and the five lines")
            continue
        if sheet["stance"] not in STANCES:
            faults.append(f"Seat {letter}'s stance is not for, against or neither")
        for line in LINES:
            mark = sheet[line]
            if not isinstance(mark, dict) or set(mark) != {"score", "reason"}:
                faults.append(f"Seat {letter}'s {line} is not a score with a reason")
            elif type(mark["score"]) is not int or mark["score"] not in SCORES:
                faults.append(f"Seat {letter}'s {line} score is not a whole number from 1 to 5")
            elif not isinstance(mark["reason"], str) or not mark["reason"].strip():
                faults.append(f"Seat {letter}'s {line} has no reason")
    winner, margin = answer.get("winner"), answer.get("margin")
    if winner is None:
        faults.append("the answer names no winner")
    elif winner not in LETTERS:
        faults.append("the answer names a winner that is not Seat A, B or C")
    if margin is None:
        faults.append("the answer gives no margin")
    elif margin not in MARGINS:
        faults.append("the answer gives a margin that is not narrow, clear or decisive")
    reason = answer.get("deciding_reason")
    if not isinstance(reason, str) or not reason.strip():
        faults.append("there is no deciding reason")
    return faults


def read_answer(text: str) -> dict[str, Any]:
    """The answer in a reply's text. Raises Unreadable if it does not fit the form."""
    try:
        answer = json.loads(text)
    except json.JSONDecodeError as error:
        raise Unreadable([f"the answer is not JSON ({error.msg})"]) from error
    try:
        # JSON may carry half of a surrogate pair as an escape: text no file can hold as UTF-8.
        json.dumps(answer, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError as error:
        raise Unreadable(["the answer holds text that is not valid Unicode"]) from error
    faults = answer_faults(answer)
    if faults:
        raise Unreadable(faults)
    return answer


# --- The sitting ------------------------------------------------------------------------------


def seat_names(record: dict[str, Any]) -> list[str]:
    """The three speakers of a record. Raises ValueError, in plain words, if it has no three.

    The record's own check does not read its list of seats, nor whether each speech names its
    speaker and its model as text, so a hand-edited record can pass it and still not seat its
    speakers. The judge needs them seated, and needs each speech's model to know who spoke.
    """
    for number, speech in enumerate(record["speeches"], start=1):
        if not isinstance(speech, dict) or not _named(speech.get("seat")):
            raise ValueError(f"Speech {number} names no speaker, so the sitting cannot be judged.")
        if not _named(speech.get("model")):
            raise ValueError(f"Speech {number} names no model, so the sitting cannot be judged.")
    seats = record.get("seats")
    names = (
        [seat.get("name") for seat in seats if isinstance(seat, dict)]
        if isinstance(seats, list)
        else []
    )
    if (
        len(names) != len(LETTERS)
        or not all(isinstance(name, str) and name for name in names)
        or len(set(names)) != len(LETTERS)
    ):
        raise ValueError(
            "The record does not list three different speakers, so it cannot be judged."
        )
    strangers = sorted({speech.get("seat") for speech in record["speeches"]} - set(names), key=str)
    if strangers:
        raise ValueError(
            f"The record has a speech by {strangers[0]!r}, who is not one of its three speakers, "
            "so it cannot be judged."
        )
    return names


def _named(value: Any) -> bool:
    """Whether a value is a name: text that is not empty."""
    return isinstance(value, str) and bool(value)


def unfinished(record: dict[str, Any], record_path: str = "RECORD") -> str | None:
    """Why a sitting cannot be judged yet, in plain words, or None when it can.

    A sitting is judged only when it holds every speech the Chair calls, and every speaker
    has given at least one. A declined speech is shown to the judge as no speech.
    `record_path` is named in the command that finishes the sitting.
    """
    held = [(speech["seat"], speech["round"]) for speech in record["speeches"]]
    if held != chair.order():
        return (
            f"The sitting holds {len(held)} of the {len(chair.order())} speeches the Chair calls, "
            "so it is not finished.\nFinish it first with: "
            f"cbc debate --resume {shlex.quote(record_path)}"
        )
    silent = [
        name
        for name in dict.fromkeys(seat for seat, _ in held)
        if not any(
            speech["seat"] == name and speech["state"] == "delivered"
            for speech in record["speeches"]
        )
    ]
    if silent:
        return f"{silent[0]} gave no speech in this sitting, so there is nothing to judge them on."
    return None


def sitting_of(record: dict[str, Any]) -> str:
    """The sitting's identity: the SHA-256 of the canonical JSON of its motion and the time it
    started, keys sorted, with no spaces and no escapes, written as UTF-8.

    It names the debate, not the record's bytes, so a copy of a record saved with other line
    endings, or with one more byte, is still the same sitting.
    """
    canonical = json.dumps(
        {"motion": record["motion"], "started": record["started"]},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return sha256(canonical.encode("utf-8"))


def speakers(record: dict[str, Any]) -> list[str]:
    """The models that gave the sitting's speeches."""
    return sorted({speech["model"] for speech in record["speeches"]})


# --- The blind key --------------------------------------------------------------------------


def seed_of(record_bytes: bytes) -> int:
    """The default seed: drawn from the record's own bytes, so anyone can rebuild the keys."""
    return int(sha256(record_bytes)[:12], 16)


def keys(seed: int, names: list[str]) -> list[dict[str, str]]:
    """Three keys, seat to speaker: the first, the second, and the first again.

    The first key puts the names in the order of sha256("<seed>:<name>"), Seat A first. The
    second turns that order by one or two places, by sha256("<seed>:turn"), so every speaker
    has a new seat. Both are rebuilt by hand from the seed, with no random generator.
    """
    if len(names) != len(LETTERS) or len(set(names)) != len(names):
        raise ValueError(f"the judge needs three different speakers; the record has {names}")
    first = sorted(names, key=lambda name: sha256(f"{seed}:{name}"))
    turn = 1 + int(sha256(f"{seed}:turn"), 16) % 2  # either turn moves every speaker
    second = first[turn:] + first[:turn]
    return [dict(zip(LETTERS, order, strict=True)) for order in (first, second, first)]


def hide_names(text: str, key: dict[str, str]) -> tuple[str, int]:
    """The text with every speaker's name replaced by their seat, and how many were replaced.

    A name is hidden as a whole word, as written (Broad) or in capitals (BROAD), possessives
    included. Other forms are left: "broad" in lower case is a word, and so is "Broad" at the
    start of a sentence, which is hidden all the same. A nickname is not hidden.
    """
    seat_of = {}
    for letter, name in key.items():
        seat_of[name] = seat_of[name.upper()] = letter
    pattern = re.compile(r"\b(" + "|".join(map(re.escape, seat_of)) + r")\b")
    return pattern.subn(lambda found: _HIDDEN_NAME.format(seat=seat_of[found.group(1)]), text)


def speech_text(speech: dict[str, Any]) -> str:
    return "".join(segment["text"] for segment in speech["segments"])


def transcript(record: dict[str, Any], key: dict[str, str]) -> tuple[str, int]:
    """The sitting as the judge reads it: the motion, then every speech under its seat.

    Names are hidden in the motion too. The count covers the motion and every speech.
    """
    seat_of = {name: letter for letter, name in key.items()}
    motion, hidden = hide_names(record["motion"], key)
    parts = [_MOTION_WORDS + motion]
    for speech in record["speeches"]:
        heading = _SPEECH_HEADING.format(
            n=speech["n"], round=speech["round"], seat=seat_of[speech["seat"]]
        )
        if speech["state"] == "delivered":
            words, count = hide_names(speech_text(speech).strip(), key)
            hidden += count
            parts.append(heading + _AFTER_HEADING + words)
        else:
            parts.append(heading + _AFTER_HEADING + _NO_SPEECH)
    return _DIVIDER.join(parts) + _CLOSING, hidden


# --- Asking -----------------------------------------------------------------------------------


def build_request(
    record: dict[str, Any],
    key: dict[str, str],
    settings: dict[str, Any],
    rubric: str,
    max_tokens: int | None = None,
) -> dict[str, Any]:
    """The request for one ruling. The rubric is the system prompt and carries the cache mark.

    A fallback is asked for only when the settings ask for one: a ruling made by another
    model than the judge cannot be compared with one made by the judge.
    """
    words, _ = transcript(record, key)
    request: dict[str, Any] = {
        "model": settings["model"],
        "max_tokens": settings["max_tokens"] if max_tokens is None else max_tokens,
        "system": [copy.deepcopy(_SYSTEM_BLOCK) | {"text": rubric}],
        "messages": [{"role": "user", "content": _READ_THIS + words}],
        "thinking": dict(_THINKING),
        "output_config": {
            "effort": settings["effort"],
            "format": {"type": _FORMAT_TYPE, "schema": schema()},
        },
    }
    if settings["fallbacks"] and settings["model"] in MODELS_WITH_FALLBACK:
        request["betas"] = [FALLBACK_BETA]
        request["fallbacks"] = "default"
    return request


class Flight:
    """Where the request being made stands, for a screen that tells of a judging stopped part
    of the way: `sent` from the moment a request is sent until its reply has come back whole
    and is listed, and `streaming` once its reply has begun to arrive. A request sent and not
    listed is one paid for, or that may have been, and kept in no file. `lost` counts the
    attempts whose connection was lost after they were sent, which the SDK may have sent
    again by itself: each may have been charged, and none is listed."""

    def __init__(self) -> None:
        self.sent = False
        self.streaming = False
        self.lost = 0


def retry_tokens(max_tokens: int) -> int:
    """The room a retry gets after a reply stopped at max_tokens: twice as much, up to a cap."""
    return max(max_tokens, min(2 * max_tokens, MOST_RETRY_TOKENS))


def ask(client: Any, request: dict[str, Any], flight: Flight | None = None) -> dict[str, Any]:
    """Send one request and return its model, stop reason, text and usage.

    Raises ReplyLost unless the reply arrived whole. `flight`, when given, is marked as
    streaming once the reply has begun to arrive. The text is the last text block, or,
    when the reply holds a fallback block, every text block joined in order: after a fallback
    the next model carries on from the text before it. When a request that allows fallbacks
    lists its attempts apart (usage.iterations), each is kept, so each can be priced at its own
    model. A request without fallbacks is served by the model asked for alone, so its usage
    prices it whole; any attempts its reply lists are not kept, as the SDK's plain types do
    not read them.
    """
    open_stream = client.beta.messages.stream if "fallbacks" in request else client.messages.stream
    arrived_whole = False
    with open_stream(**request) as stream:
        if flight is not None:
            flight.streaming = True
        for event in stream:
            if event.type == "message_stop":
                arrived_whole = True
        if not arrived_whole:
            raise ReplyLost("the ruling stopped before it was whole")
        reply = stream.get_final_message()
    texts = [block.text for block in reply.content if block.type == "text"]
    fell_back = any(block.type == "fallback" for block in reply.content)
    found = {
        "model": reply.model,  # the model named in the reply, which a fallback can change
        "stop_reason": reply.stop_reason,
        "text": "".join(texts) if fell_back else (texts[-1] if texts else ""),
        "usage": _usage(reply.usage),
    }
    attempts = getattr(reply.usage, "iterations", None) if "fallbacks" in request else None
    if attempts:
        found["iterations"] = [_attempt(attempt) for attempt in attempts]
    return found


def _attempt(attempt: Any) -> dict[str, Any]:
    """One attempt of a request, as the ruling file keeps it."""
    usage = _usage(attempt)
    del usage["thinking_tokens"]  # an attempt does not break its output down
    return {
        "type": getattr(attempt, "type", None),
        "model": getattr(attempt, "model", None),
        "usage": usage,
    }


def rule(
    client: Any,
    record: dict[str, Any],
    key: dict[str, str],
    settings: dict[str, Any],
    rubric: str,
    *,
    remaining: float = math.inf,
    asked: list[dict[str, Any]] | None = None,
    flight: Flight | None = None,
) -> dict[str, Any]:
    """One ruling under one key: asked once, and once more if the answer did not fit the form.

    A refusal is kept as a refusal and not asked again. A reply that stopped at max_tokens is
    asked again with more room. Every request that came back whole is listed under "asked",
    with its max_tokens; a request cut off on the way is not, as its whole usage never came
    back (at most the usage the stream began with did), so it is counted nowhere.
    `remaining` is what may still be spent: no retry is sent once this ruling has spent it,
    and the ruling is then unusable. `asked`, when given, is filled as requests come back, so
    the caller can count them even if a later request is lost. `flight`, when given, says
    whether a request is out and not yet listed (see Flight).
    """
    _, hidden = transcript(record, key)
    asked = [] if asked is None else asked
    room = settings["max_tokens"]
    for attempt in range(2):
        if attempt:
            spent = sum(request_cost(entry, settings["model"])[0] for entry in asked)
            if spent >= remaining:
                asked[-1]["faults"].append(STOPPED_AT_COST)
                return _ruling(key, hidden, asked, "unusable")
        request = build_request(record, key, settings, rubric, room)
        if flight is not None:
            flight.sent, flight.streaming = True, False
        reply = ask(client, request, flight)
        entry = {"model": reply["model"], "stop_reason": reply["stop_reason"]}
        entry["max_tokens"] = room
        entry["usage"] = reply["usage"]
        if "iterations" in reply:
            entry["iterations"] = reply["iterations"]
        asked.append(entry)
        if flight is not None:
            flight.sent = flight.streaming = False
        if reply["stop_reason"] == "refusal":
            return _ruling(key, hidden, asked, "declined")
        if reply["stop_reason"] != "end_turn":
            entry["faults"] = [f"the reply stopped with {reply['stop_reason']}"]
            if reply["stop_reason"] == "max_tokens":
                room = retry_tokens(room)
            continue
        try:
            answer = read_answer(reply["text"])
        except Unreadable as error:
            entry["faults"] = error.faults
            continue
        return _ruling(key, hidden, asked, "ruled", answer)
    return _ruling(key, hidden, asked, "unusable")


def _ruling(
    key: dict[str, str],
    hidden: int,
    asked: list[dict[str, Any]],
    state: str,
    answer: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {"key": key, "names_hidden": hidden, "state": state, "answer": answer, "asked": asked}


def check_settings(settings: dict[str, Any]) -> None:
    if settings["effort"] not in EFFORTS:
        raise ValueError(f"effort must be one of {', '.join(EFFORTS)}; got {settings['effort']!r}")
    if settings["max_tokens"] < 1:
        raise ValueError("--max-tokens must be at least 1.")
