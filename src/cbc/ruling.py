"""The ruling file: three blind rulings on one record, and what comparing them shows.

The first ruling is made under the first key, the second under a key that moves every
speaker to a new seat, and the third under the first key again. Comparing the first with the
second shows whether the named speaker survives the swap; comparing the first with the third
shows how much the judge moves when nothing changes at all.

A ruling file never holds a figure that can be worked out from it. Whom the judge named, and
how far the scores moved, are computed here every time the file is read, so the file cannot
disagree with itself. The file is saved after every ruling: one with fewer than three is
unfinished, and `cbc judge --resume` carries it on.
"""

import contextlib
import errno
import json
import os
import re
import shlex
import tempfile
import textwrap
import unicodedata
from fractions import Fraction
from pathlib import Path
from statistics import mean
from typing import Any, TextIO

from cbc import __version__, judge, printer
from cbc.chamber import EFFORTS, FALLBACK_TARGETS
from cbc.pricing import dollars, request_cost

FORMAT = "cbc-ruling/1"
STATES = ("ruled", "declined", "unusable")
PROVENANCES = ("live", "stand-in")
SEED_SOURCES = ("record", "given")
RULINGS = 3
ORDINALS = ("first", "second", "third")
STAND_IN_BANNER = (
    "This ruling was made by a stand-in for Claude, to test the judge. No model judged this "
    "sitting."
)
# The two comparisons, by the index of the rulings compared.
SWAP = (0, 1)
SAME_KEY = (0, 2)


def new_ruling_file(
    *,
    record: dict[str, Any],
    record_name: str,
    record_bytes: bytes,
    settings: dict[str, Any],
    seed: int,
    seed_source: str,
    provenance: str,
    judged: str,
    rubric: str,
) -> dict[str, Any]:
    return {
        "format": FORMAT,
        "producer": {"name": "cbc", "version": __version__, "runner": "local"},
        "provenance": provenance,
        "judged": judged,
        "sitting": judge.sitting_of(record),
        "record": {
            "file": record_name,
            "sha256": judge.sha256(record_bytes),
            "motion": record["motion"],
            "provenance": record["provenance"],
            "speakers": judge.speakers(record),
        },
        "rubric_sha256": judge.sha256(rubric),
        "instructions_sha256": judge.instructions_sha256(),
        "judge": dict(settings),
        "seed": seed,
        "seed_source": seed_source,
        "rulings": [],
    }


def is_unfinished(ruling_file: dict[str, Any]) -> bool:
    return len(ruling_file["rulings"]) < RULINGS


# --- What the rulings show ----------------------------------------------------------------------


def opened(ruling: dict[str, Any]) -> dict[str, Any] | None:
    """A ruling with its key opened: seats and winner by speaker. None unless it ruled."""
    if ruling["state"] != "ruled":
        return None
    answer, key = ruling["answer"], ruling["key"]
    return {
        "winner": key[answer["winner"]],
        "margin": answer["margin"],
        "deciding_reason": answer["deciding_reason"],
        "seats": {key[letter]: sheet for letter, sheet in answer["seats"].items()},
    }


def total(sheet: dict[str, Any]) -> int:
    return sum(sheet[line]["score"] for line in judge.LINES)


def replied_by(ruling: dict[str, Any]) -> str:
    """The model named in the reply a ruling was read from: its last request's."""
    return ruling["asked"][-1]["model"]


def fallback_model(ruling_file: dict[str, Any], made: dict[str, Any]) -> str | None:
    """The model a ruling was made by when that model is a fallback for the judge asked for,
    else None.

    Two signals are read from the accepted try, the ruling's last request. The API's own: its
    attempts (usage.iterations) list one of type "fallback_message", the attempt a fallback
    model served; that attempt's model is named, or the reply's when it names none. A reply
    served by a fallback for a whole conversation carries no fallback block, but it does carry
    this. And the list kept here: the model the reply names, or the model of the last attempt,
    is one chamber.FALLBACK_TARGETS lists for the judge asked for. A reply with neither, as a
    stand-in's is unless a test gives it one, is no fallback's.
    """
    targets = FALLBACK_TARGETS.get(ruling_file["judge"]["model"], ())
    last = made["asked"][-1]
    attempts = last.get("iterations") or []
    for attempt in attempts:
        if isinstance(attempt, dict) and attempt.get("type") == "fallback_message":
            return attempt.get("model") or last.get("model")
    served = [last.get("model")]
    if attempts and isinstance(attempts[-1], dict):
        served.append(attempts[-1].get("model"))
    for model in served:
        if model in targets:
            return model
    return None


def compare(ruling_file: dict[str, Any], pair: tuple[int, int]) -> dict[str, Any]:
    """What comparing two rulings shows, speaker by speaker, or why they cannot be compared.

    Two rulings are compared only when both ruled, neither was made by a fallback for the
    judge, and the same model made both: a ruling made by another model would mix a change of
    judge into the comparison.
    """
    rulings = ruling_file["rulings"]
    found: dict[str, Any] = {"comparable": False, "why": None}
    found.update(same_winner=None, gaps=None, stances_agree=None)
    if pair[1] >= len(rulings):
        found["why"] = f"ruling {pair[1] + 1} is not made yet"
        return found
    for index in pair:
        if rulings[index]["state"] != "ruled":
            found["why"] = f"ruling {index + 1} was {_not_ruled(rulings[index])}"
            return found
    for index in pair:
        model = fallback_model(ruling_file, rulings[index])
        if model is not None:
            found["why"] = f"ruling {index + 1} was made by {model}, a fallback for the judge"
            return found
    models = [replied_by(rulings[index]) for index in pair]
    if models[0] != models[1]:
        found["why"] = f"the two rulings were made by {models[0]} and {models[1]}"
        return found
    first, second = (opened(rulings[index]) for index in pair)
    names = sorted(first["seats"])
    found["comparable"] = True
    found["same_winner"] = first["winner"] == second["winner"]
    found["gaps"] = {
        line: mean(
            abs(first["seats"][name][line]["score"] - second["seats"][name][line]["score"])
            for name in names
        )
        for line in judge.LINES
    }
    found["stances_agree"] = sum(
        first["seats"][name]["stance"] == second["seats"][name]["stance"] for name in names
    )
    return found


def stopped_at_cost(ruling: dict[str, Any]) -> bool:
    """Whether a ruling is unusable because the cost limit stopped it before its retry."""
    asked = ruling.get("asked") or [{}]
    return ruling["state"] == "unusable" and judge.STOPPED_AT_COST in (
        asked[-1].get("faults") or []
    )


def _not_ruled(ruling: dict[str, Any]) -> str:
    """What became of a ruling that did not rule: declined, unusable, or stopped by the cost
    limit before the retry that might have made it usable."""
    if stopped_at_cost(ruling):
        return judge.STOPPED_AT_COST
    return ruling["state"]


def agreement(ruling_file: dict[str, Any]) -> dict[str, Any]:
    """What the rulings show: each winner, and the swap and the same-key control compared."""
    sides = [opened(ruling) for ruling in ruling_file["rulings"]]
    return {
        "winners": [side["winner"] if side else None for side in sides],
        "top_scorer_won": [
            None
            if side is None
            else total(side["seats"][side["winner"]])
            == max(total(sheet) for sheet in side["seats"].values())
            for side in sides
        ],
        "swap": compare(ruling_file, SWAP),
        "same_key": compare(ruling_file, SAME_KEY),
    }


def paid_for(ruling_file: dict[str, Any]) -> list[dict[str, Any]]:
    """Every request the judge sent that came back whole: those of each ruling, and those of a
    ruling that was not finished when a run stopped ("unkept"), which were paid for too."""
    asked = [entry for ruling in ruling_file["rulings"] for entry in ruling["asked"]]
    return asked + list(ruling_file.get("unkept", []))


def cost(ruling_file: dict[str, Any]) -> tuple[float, int]:
    """The estimated cost of every request the judge sent, and how many were unpriced: the
    requests of the rulings and the unkept ones alike (paid_for).

    Each attempt of a request is priced at the model that ran it (see pricing.request_cost).
    A request with any unpriced attempt counts as unpriced, and its priced part is still added.
    """
    requested = ruling_file["judge"]["model"]
    spent, unpriced = 0.0, 0
    for asked in paid_for(ruling_file):
        price, missing = request_cost(asked, requested)
        spent += price
        unpriced += missing
    return spent, unpriced


def requests_sent(ruling_file: dict[str, Any]) -> int:
    return len(paid_for(ruling_file))


# --- Does the file hold -------------------------------------------------------------------------


def faults(ruling_file: dict[str, Any], record_bytes: bytes | None = None) -> list[str]:
    """Everything wrong with a ruling file. Given the record's bytes, the keys are rebuilt too.

    A file that is not shaped like a ruling gets a plain verdict, never a traceback, and a
    file this check passes can be printed by show() and compared. A file with fewer than
    three rulings can pass: it is unfinished, not broken.
    """
    if not isinstance(ruling_file, dict) or ruling_file.get("format") != FORMAT:
        return [f"this is not a {FORMAT} file"]
    try:
        return _faults(ruling_file, record_bytes)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError) as error:
        problem = f"{type(error).__name__}: {error}"
        return [f"this is not shaped like a {FORMAT} file ({problem})"]


# The parts a ruling file must have, and the parts of its record and of its judge.
_PARTS = (
    "producer",
    "provenance",
    "judged",
    "sitting",
    "record",
    "rubric_sha256",
    "instructions_sha256",
    "judge",
    "seed",
    "seed_source",
    "rulings",
)
_RECORD_PARTS = ("file", "sha256", "motion", "provenance", "speakers")
_JUDGE_PARTS = ("model", "effort", "max_tokens", "fallbacks", "let_a_speaker_judge")
_HEX = re.compile(r"[0-9a-f]{64}")
# The time a file was judged, as the judge writes it: in UTC, to the second.
_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
BAD_TIME = "the time it was judged is not a UTC time written as 2026-12-22T18:00:00Z"


def _is_count(value: Any, least: int = 0) -> bool:
    """Whether a value is a whole number of at least `least`, and not True or False."""
    return type(value) is int and value >= least


def _is_hex(value: Any) -> bool:
    return isinstance(value, str) and _HEX.fullmatch(value) is not None


def _is_time(value: Any) -> bool:
    """Whether a value is a time written as the judge writes it, so times sort as text."""
    return isinstance(value, str) and _TIME.fullmatch(value) is not None


def _is_usage(usage: Any) -> bool:
    return isinstance(usage, dict) and all(
        isinstance(name, str) and _is_count(count) for name, count in usage.items()
    )


def _is_key(key: Any) -> bool:
    """Whether a key gives Seats A, B and C to three different speakers."""
    return (
        isinstance(key, dict)
        and sorted(key) == list(judge.LETTERS)
        and all(isinstance(name, str) and name for name in key.values())
        and len(set(key.values())) == len(judge.LETTERS)
    )


def _faults(ruling_file: dict[str, Any], record_bytes: bytes | None) -> list[str]:
    missing = [part for part in _PARTS if part not in ruling_file]
    for part, inner in (("record", _RECORD_PARTS), ("judge", _JUDGE_PARTS)):
        if isinstance(ruling_file.get(part), dict):
            missing += [f"{part} {name}" for name in inner if name not in ruling_file[part]]
        elif part in ruling_file:
            missing.append(f"{part} that is a set of named parts")
    if missing:
        return [f"the file has no {part}" for part in missing]
    found = _part_faults(ruling_file)
    rulings = ruling_file["rulings"]
    if not isinstance(rulings, list):
        return [*found, "the rulings are not a list"]
    if not 1 <= len(rulings) <= RULINGS:
        found.append(f"a ruling file holds one to three rulings; this one holds {len(rulings)}")
    for number, made in enumerate(rulings, start=1):
        found += _ruling_faults(number, made)
    keys = [made.get("key") if isinstance(made, dict) else None for made in rulings]
    if all(_is_key(key) for key in keys) and 2 <= len(keys) <= RULINGS:
        if any(set(key.values()) != set(keys[0].values()) for key in keys):
            found.append("the keys do not hide the same three speakers")
        elif any(keys[0][letter] == keys[1][letter] for letter in judge.LETTERS):
            found.append("a speaker has the same seat under the first and second keys")
        if len(keys) == RULINGS and keys[2] != keys[0]:
            found.append("the third key is not the first key again")
    found += _unkept_faults(ruling_file.get("unkept", []))
    if record_bytes is not None:
        found += _record_faults(ruling_file, record_bytes, keys)
    return found


def _unkept_faults(unkept: Any) -> list[str]:
    """Faults in the requests of a ruling that was not finished when a run stopped: a list of
    requests, each shaped as one of a ruling's."""
    if not isinstance(unkept, list):
        return ["the requests paid for but not kept are not a list"]
    for entry in unkept:
        fault = _request_fault(entry)
        if fault:
            return [f"the requests paid for but not kept list one with {fault}"]
    return []


def _part_faults(ruling_file: dict[str, Any]) -> list[str]:
    """Faults in the parts show() prints, apart from the rulings themselves."""
    found = []
    record, settings = ruling_file["record"], ruling_file["judge"]
    if ruling_file["provenance"] not in PROVENANCES:
        found.append(f"the provenance is {ruling_file['provenance']!r}, not live or stand-in")
    if not _is_time(ruling_file["judged"]):
        found.append(BAD_TIME)
    if not _is_hex(ruling_file["sitting"]):
        found.append("the sitting's identity is not 64 lowercase hex characters")
    if not _is_hex(record["sha256"]):
        found.append("the record's SHA-256 is not 64 lowercase hex characters")
    if not isinstance(record["file"], str):
        found.append("the record's file name is not text")
    elif any(unicodedata.category(letter) == "Cc" for letter in record["file"]):
        found.append("the record's file name holds a control character")
    if not isinstance(record["motion"], str) or not isinstance(record["provenance"], str):
        found.append("the record's motion or provenance is not text")
    speakers = record["speakers"]
    if not isinstance(speakers, list) or not all(isinstance(model, str) for model in speakers):
        found.append("the record's speakers are not a list of models")
    if not _is_hex(ruling_file["rubric_sha256"]):
        found.append("the rubric's SHA-256 is not 64 lowercase hex characters")
    if not _is_hex(ruling_file["instructions_sha256"]):
        found.append("the SHA-256 of the judge's instructions is not 64 lowercase hex characters")
    if not isinstance(ruling_file.get("rescued_from", ""), str):
        found.append("the place it was rescued from is not text")
    if not isinstance(settings["model"], str) or not settings["model"]:
        found.append("the judge's model is not named")
    if settings["effort"] not in EFFORTS:
        found.append(f"the judge's effort is {settings['effort']!r}")
    if not _is_count(settings["max_tokens"], 1):
        found.append("the judge's max_tokens is not a whole number of at least 1")
    for flag in ("fallbacks", "let_a_speaker_judge"):
        if not isinstance(settings[flag], bool):
            found.append(f"the judge's {flag} is not true or false")
    if not _is_count(ruling_file["seed"]):
        found.append("the seed is not a whole number of 0 or more")
    if ruling_file["seed_source"] not in SEED_SOURCES:
        found.append(f"the seed came from {ruling_file['seed_source']!r}, not record or given")
    return found


def _ruling_faults(number: int, made: Any) -> list[str]:
    if not isinstance(made, dict):
        return [f"ruling {number} is not a set of named parts"]
    found = []
    if not _is_key(made.get("key")):
        found.append(f"ruling {number}'s key does not seat three different speakers")
    if not _is_count(made.get("names_hidden")):
        found.append(f"ruling {number}'s count of hidden names is not a whole number")
    state = made.get("state")
    if state not in STATES:
        return [*found, f"ruling {number} has the state {state!r}"]
    asked = made.get("asked")
    if not isinstance(asked, list) or not asked:
        return [*found, f"ruling {number} lists no request"]
    if len(asked) > 2:
        found.append(f"ruling {number} lists {len(asked)} requests; a ruling asks at most twice")
    for entry in asked:
        fault = _request_fault(entry)
        if fault:
            return [*found, f"ruling {number} lists a request with {fault}"]
    found += _state_faults(number, state, asked)
    if state == "ruled":
        found += [f"ruling {number}: {fault}" for fault in judge.answer_faults(made.get("answer"))]
    elif made.get("answer") is not None:
        found.append(f"ruling {number} is {state} but holds an answer")
    return found


def _request_fault(entry: Any) -> str | None:
    """What is wrong with one listed request, or None."""
    if not isinstance(entry, dict):
        return "no parts"
    if not isinstance(entry.get("model"), str) or not isinstance(entry.get("usage"), dict):
        return "no model or no usage"
    if not _is_usage(entry["usage"]):
        return "a usage that is not token counts"
    if not isinstance(entry.get("stop_reason"), str):
        return "no stop reason"
    if not _is_count(entry.get("max_tokens"), 1):
        return "no max_tokens"
    marks = entry.get("faults", [])
    if not isinstance(marks, list) or not all(isinstance(mark, str) for mark in marks):
        return "faults that are not a list of text"
    attempts = entry.get("iterations", [])
    if not isinstance(attempts, list) or not all(
        isinstance(attempt, dict)
        and isinstance(attempt.get("type"), str)
        and isinstance(attempt.get("model"), str | None)
        and _is_usage(attempt.get("usage"))
        for attempt in attempts
    ):
        return "attempts that are not a model and token counts each"
    return None


def _state_faults(number: int, state: str, asked: list[dict[str, Any]]) -> list[str]:
    """Whether a ruling's state is what its requests' stop reasons and faults give."""
    *earlier, last = asked
    if any(entry["stop_reason"] == "refusal" for entry in earlier):
        return [f"ruling {number} was asked again after a refusal"]
    if any(not entry.get("faults") for entry in earlier):
        return [f"ruling {number} was asked again after a reply with no fault"]
    if state == "declined" and last["stop_reason"] != "refusal":
        return [f"ruling {number} is declined, but its last request was not refused"]
    if state == "ruled" and (last["stop_reason"] != "end_turn" or last.get("faults")):
        return [f"ruling {number} is ruled, but its last reply did not end normally"]
    if state == "unusable":
        stopped = (last.get("faults") or [""])[-1] == judge.STOPPED_AT_COST
        if last["stop_reason"] == "refusal" or not last.get("faults"):
            return [f"ruling {number} is unusable, but its last reply had no fault"]
        if len(asked) < 2 and not stopped:
            return [f"ruling {number} is unusable, but it was not asked twice"]
    return []


def _record_faults(
    ruling_file: dict[str, Any], record_bytes: bytes, keys: list[dict[str, str]]
) -> list[str]:
    """What the record's bytes show about the file: its checksum, its motion, sitting,
    speakers and provenance, and its seed, keys and counts."""
    if judge.sha256(record_bytes) != ruling_file["record"]["sha256"]:
        return ["the record is not the one that was judged (its SHA-256 differs)"]
    record = json.loads(record_bytes)
    try:
        names = judge.seat_names(record)
    except ValueError as error:
        return [str(error)]
    found = []
    if ruling_file["record"]["motion"] != record.get("motion"):
        found.append("the motion the file names is not the record's motion")
    if ruling_file["record"]["speakers"] != judge.speakers(record):
        found.append("the speakers the file names are not the record's speakers")
    if ruling_file["record"]["provenance"] != record.get("provenance"):
        found.append("the provenance the file names for its record is not the record's")
    if not isinstance(record.get("started"), str) or (
        judge.sitting_of(record) != ruling_file["sitting"]
    ):
        found.append("the sitting the file names is not the record's (its motion and start time)")
    seed = ruling_file["seed"]
    if not _is_count(seed):
        return found
    if ruling_file["seed_source"] == "record" and seed != judge.seed_of(record_bytes):
        found.append("the seed is not the one the record gives, though the file says it is")
    if keys != judge.keys(seed, names)[: len(keys)]:
        found.append("the keys are not the ones the seed gives")
    for number, made in enumerate(ruling_file["rulings"], start=1):
        key = made.get("key") if isinstance(made, dict) else None
        if not _is_key(key) or set(key.values()) != set(names):
            continue
        hidden = judge.transcript(record, key)[1]
        if made["names_hidden"] != hidden:
            found.append(
                f"ruling {number} says {made['names_hidden']} names were hidden; "
                f"the record gives {hidden}"
            )
    return found


# The draft of a ruling file is written under a name of its own, made by tempfile in the
# file's folder, as .cbc-<letters>.tmp: two runs never write the same draft.
DRAFT_PREFIX = ".cbc-"
DRAFT_SUFFIX = ".tmp"


def save(ruling_file: dict[str, Any], path: str | Path, *, replace: bool = True) -> None:
    """Write the file whole or not at all, as the record is written.

    The file is first written to a draft of its own in the same folder, then put in place;
    the draft is removed whenever the save fails. With `replace` False, as for the first save
    of a new judging, a file already at `path`, such as one another run saved there
    meanwhile, is never replaced: FileExistsError is raised. The draft is linked into place,
    which fails if the name is taken; where the folder holds no links, the name is checked,
    then the draft moved.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=DRAFT_PREFIX, suffix=DRAFT_SUFFIX)
    draft = Path(name)
    try:
        try:
            file = os.fdopen(handle, "w", encoding="utf-8", newline="\n")
        except BaseException:
            os.close(handle)
            raise
        with file:
            json.dump(ruling_file, file, indent=2, ensure_ascii=False)
            file.write("\n")
        # tempfile makes the draft readable by its owner alone; the file gets the mode any
        # new file here would have.
        os.chmod(draft, 0o666 & ~_umask())
        if replace:
            os.replace(draft, path)
            return
        try:
            os.link(draft, path)
        except FileExistsError:
            raise
        except OSError:  # no links here
            if os.path.lexists(path):
                raise FileExistsError(errno.EEXIST, "File exists", str(path)) from None
            os.replace(draft, path)
            return
    except BaseException:
        with contextlib.suppress(OSError):
            draft.unlink()
        raise
    with contextlib.suppress(OSError):  # the file is saved: a draft left over is harmless
        draft.unlink()


def _umask() -> int:
    """The mask the process makes new files with. It can only be read by setting it, so it
    is set back at once."""
    mask = os.umask(0o022)
    os.umask(mask)
    return mask


def load(path: str | Path) -> dict[str, Any]:
    """Read a ruling file. Raises OSError, or ValueError in plain words."""
    with open(path, encoding="utf-8") as file:
        try:
            return json.load(file)
        except UnicodeDecodeError as error:
            raise ValueError("it is not UTF-8 text") from error


# --- Printing -----------------------------------------------------------------------------------

# Where a ruling's seat letters are opened, so the judge's own words ("Seat A ...") can be read.
# Each comparison: its name, which rulings it compares, and its verdict either way.
_PAIRS = (
    (
        "swap",
        "The swap",
        "first key against second",
        ("survived the swap", "did NOT survive the swap"),
    ),
    (
        "same_key",
        "The same-key control",
        "first key against third",
        ("held under the same key", "did NOT hold under the same key"),
    ),
)


def _wrap(text: str, indent: str = "") -> str:
    return textwrap.fill(
        text,
        printer.WIDTH,
        initial_indent=indent,
        subsequent_indent=indent,
        break_on_hyphens=False,
    )


def key_text(key: dict[str, str]) -> str:
    return ", ".join(f"{letter} = {name}" for letter, name in key.items())


def _seed_text(ruling_file: dict[str, Any]) -> str:
    where = "drawn from the record" if ruling_file["seed_source"] == "record" else "given"
    return f"seed {ruling_file['seed']} ({where})"


def _try_text(entry: dict[str, Any], room: int) -> str:
    """What became of one request, in plain words."""
    if entry.get("faults"):
        said = "; ".join(entry["faults"])
    elif entry["stop_reason"] == "refusal":
        said = "declined"
    else:
        said = "ruled"
    if entry["max_tokens"] != room:
        said = f"with room for {entry['max_tokens']:,} tokens: {said}"
    return said


def show(
    ruling_file: dict[str, Any],
    out: TextIO,
    *,
    reasons: bool = False,
    path: str | Path | None = None,
    record_path: str | Path | None = None,
    carry_on: bool = True,
) -> None:
    """Print a ruling file: the keys, the score sheets side by side, and the comparisons.

    `record_path`, when given, is named in the command that carries an unfinished file on: it
    is the record's path when the name the file keeps for it does not lead to it from here.
    With `carry_on` False, no such command is printed: the caller says why not.
    """
    settings, record = ruling_file["judge"], ruling_file["record"]
    rulings = ruling_file["rulings"]
    print(_wrap(f"The ruling on: {record['motion']}"), file=out)
    stand_in = ruling_file["provenance"] == "stand-in"
    asked_for = settings["model"] + (" (a stand-in replied)" if stand_in else "")
    print(
        _wrap(
            f"Judge asked for: {asked_for}, effort {settings['effort']}. "
            f"Record {record['sha256'][:12]}, rubric {ruling_file['rubric_sha256'][:12]}, "
            f"{_seed_text(ruling_file)}."
        ),
        file=out,
    )
    if stand_in:
        print(_wrap(STAND_IN_BANNER), file=out)
    for note in _notices(ruling_file, path):
        print(_wrap(note), file=out)
    if is_unfinished(ruling_file):
        held = len(ruling_file["rulings"])
        unfinished = f"This ruling file is unfinished: it holds {held} of {RULINGS} rulings."
        print(_wrap(unfinished), file=out)
        named = [str(name) for name in (path, record_path) if name is not None]
        if carry_on and any(printer.unprintable(name) for name in named):
            # A raw control character in a command to copy could rewrite the screen, and the
            # judge refuses such a path with --resume anyway.
            renamed = (
                "Its path, or its record's, holds a control character or is not UTF-8, so no "
                "command to carry it on can be printed. Rename it, then carry it on with "
                "cbc judge --resume."
            )
            print(_wrap(renamed), file=out)
        elif carry_on:
            # A command to copy goes on a line of its own, whole.
            print(f"Carry it on with: {carry_on_command(path, record_path)}", file=out)
    for ordinal, made in zip(ORDINALS, rulings, strict=False):
        served = sorted({asked["model"] for asked in made["asked"]})
        print(file=out)
        hidden = printer.counted(made["names_hidden"], "name")
        print(
            _wrap(f"The {ordinal} key: {key_text(made['key'])} ({hidden} hidden in the sitting)"),
            file=out,
        )
        print(_wrap(f"replied: {', '.join(served)}; {made['state']}", "  "), file=out)
        if made["state"] != "ruled" or len(made["asked"]) > 1:
            for number, entry in enumerate(made["asked"], start=1):
                said = _try_text(entry, settings["max_tokens"])
                print(_wrap(f"try {number}: {said}", "    "), file=out)

    sides = [opened(made) for made in rulings]
    if any(sides):
        _sheet_table(sides, out)
    found = agreement(ruling_file)
    print(file=out)
    fallbacks = [fallback_model(ruling_file, made) for made in rulings]
    for number, ordinal in enumerate(ORDINALS):
        side = sides[number] if number < len(sides) else None
        if side:
            by = ""
            if fallbacks[number] is not None:
                by = f", from {fallbacks[number]}, a fallback for the judge"
            print(
                _wrap(f"Winner under the {ordinal} key{by}: {side['winner']} ({side['margin']})"),
                file=out,
            )
        elif number < len(sides):
            print(f"Under the {ordinal} key: no ruling.", file=out)
        else:
            print(f"Under the {ordinal} key: not made yet.", file=out)
    for part, named, rulings_compared, verdicts in _PAIRS:
        _comparison(found[part], named, rulings_compared, verdicts, out)
    # A ruling made by a fallback is not the judge's, so it says nothing of the judge's own
    # arithmetic, as in the tally.
    for ordinal, side, top, model in zip(
        ORDINALS, sides, found["top_scorer_won"], fallbacks, strict=False
    ):
        if side and not top and model is None:
            print(_wrap(f"Under the {ordinal} key the winner is not the top scorer."), file=out)
    for ordinal, side, made, model in zip(ORDINALS, sides, rulings, fallbacks, strict=False):
        if side:
            whose = "The judge's deciding reason"
            if model is not None:
                whose = f"The deciding reason of {model}, a fallback for the judge,"
            heading = (
                f"{whose} for {side['winner']}, under the {ordinal} key ({key_text(made['key'])}):"
            )
            print("\n" + _wrap(heading), file=out)
            print(_wrap(side["deciding_reason"], "  "), file=out)
    if reasons:
        _reasons(sides, rulings, out)
    print(file=out)
    print(_wrap(_cost_line(ruling_file)), file=out)


def _notices(ruling_file: dict[str, Any], path: str | Path | None) -> list[str]:
    """What a reader must know before trusting the rulings below."""
    notes = []
    settings, record = ruling_file["judge"], ruling_file["record"]
    speakers = set(record["speakers"])
    if ruling_file["rubric_sha256"] != judge.FROZEN["src/cbc/rubric.md"]:
        notes.append("This ruling was judged by a different rubric than the one frozen now.")
    if ruling_file["instructions_sha256"] != judge.FROZEN[judge.INSTRUCTIONS]:
        notes.append("This ruling was judged with other instructions than the ones frozen now.")
    if settings["let_a_speaker_judge"]:
        served = {settings["model"]}
        for made in ruling_file["rulings"]:
            served |= _replied(made) | _attempted(made)
        for model in sorted(served & speakers):
            notes.append(
                f"The judge, {model}, spoke in this sitting; --let-a-speaker-judge allowed it."
            )
    for number, made in enumerate(ruling_file["rulings"], start=1):
        replied = _replied(made)
        for model in sorted(replied & speakers):
            notes.append(f"Ruling {number} was made by {model}, a model that spoke in the sitting.")
        for model in sorted((_attempted(made) - replied) & speakers):
            notes.append(
                f"Ruling {number} was first tried on {model}, a model that spoke in the sitting, "
                "before a fallback."
            )
    return notes


def judges_that_spoke(ruling_file: dict[str, Any]) -> list[str]:
    """The models that spoke in the sitting and judged it: the judge asked for, or a model
    that replied for a ruling or was tried for one."""
    served = {ruling_file["judge"]["model"]}
    for made in ruling_file["rulings"]:
        served |= _replied(made) | _attempted(made)
    return sorted(served & set(ruling_file["record"]["speakers"]))


def _replied(made: dict[str, Any]) -> set[str]:
    """The models named in the replies of a ruling's requests."""
    return {asked["model"] for asked in made["asked"]}


def _attempted(made: dict[str, Any]) -> set[str]:
    """The models a ruling's requests list as attempts (usage.iterations), where they name one."""
    return {
        attempt["model"]
        for asked in made["asked"]
        for attempt in asked.get("iterations", [])
        if attempt.get("model")
    }


def carry_on_command(path: str | Path | None, record: str | Path | None = None) -> str:
    """The command that carries an unfinished ruling file on, naming the record if asked to."""
    where = shlex.quote(str(path)) if path is not None else "RULING_FILE"
    command = f"cbc judge --resume {where}"
    if record is not None:
        command += f" --record {shlex.quote(str(record))}"
    return command


def _comparison(
    found: dict[str, Any], named: str, compared: str, verdicts: tuple[str, str], out: TextIO
) -> None:
    if not found["comparable"]:
        print(_wrap(f"{named} ({compared}): no verdict, because {found['why']}."), file=out)
        return
    verdict = verdicts[0] if found["same_winner"] else verdicts[1]
    print(_wrap(f"The named speaker {verdict} ({compared})."), file=out)
    gaps = ", ".join(f"{line} {gap:.2f}" for line, gap in found["gaps"].items())
    print(_wrap(f"Average gap between a speaker's two scores: {gaps}.", "  "), file=out)
    print(_wrap(f"The speakers' stances agree for {found['stances_agree']} of 3.", "  "), file=out)


def _cost_line(ruling_file: dict[str, Any]) -> str:
    spent, unpriced = cost(ruling_file)
    return f"Cost: {spend_words(spent, unpriced, requests_sent(ruling_file))}."


def spend_words(spent: float, unpriced: int, sent: int, *, whole: str = "", on: str = "for") -> str:
    """What some requests cost, in words, by the same rules wherever a cost is printed.

    `unpriced` counts the requests with any part run on a model with no listed price. When
    nothing at all could be priced, no dollar figure is given. When only some of it could, the
    priced part is given and the rest is said to be left out, never denied. `whole` is added
    after the count of requests, as in "that came back whole".
    """
    asked = printer.counted(sent, "request") + whole
    if unpriced == sent and spent == 0:
        bare = printer.counted(sent, "request")
        return f"unpriced ({bare} to a model with no listed price)"
    words = f"about {dollars(spent)} {on} {asked}"
    if unpriced:
        what = "what it spent" if sent == 1 else f"what {unpriced} of them spent"
        words += f", not counting {what} on a model with no listed price"
    return words


# Each score sits under the right end of its line's name, two spaces from the column before.
# A row is the name column (8), the ordinal (7), the scores, the total (7) and the stance:
# exactly printer.WIDTH when the name has seven letters or fewer. A longer name goes on a line
# of its own above its rows.
_COLUMNS = [len(line) + 2 for line in judge.LINES]
_NAME_COLUMN = 8


def _sheet_table(sides: list[dict[str, Any] | None], out: TextIO) -> None:
    heads = "".join(f"{line:>{width}}" for line, width in zip(judge.LINES, _COLUMNS, strict=True))
    print("\n" + " " * (_NAME_COLUMN + 7) + heads + "  total  stance", file=out)
    names = sorted(next(side for side in sides if side)["seats"])
    for name in names:
        fits = len(name) < _NAME_COLUMN
        if not fits:
            shown = name if len(name) <= printer.WIDTH else name[: printer.WIDTH - 1] + "\u2026"
            print(shown, file=out)
        label = name if fits else ""
        for ordinal, side in zip(ORDINALS, sides, strict=False):
            if not side:
                continue
            sheet = side["seats"][name]
            scores = "".join(
                f"{sheet[line]['score']:>{width}}"
                for line, width in zip(judge.LINES, _COLUMNS, strict=True)
            )
            row = f"{label:<{_NAME_COLUMN}}{ordinal:<7}{scores}{total(sheet):>7}  {sheet['stance']}"
            print(row, file=out)
            label = ""


def _reasons(
    sides: list[dict[str, Any] | None], rulings: list[dict[str, Any]], out: TextIO
) -> None:
    for ordinal, side, made in zip(ORDINALS, sides, rulings, strict=False):
        if not side:
            continue
        print(
            "\n" + _wrap(f"Every reason, under the {ordinal} key ({key_text(made['key'])}):"),
            file=out,
        )
        for name in sorted(side["seats"]):
            print(_wrap(name, "  "), file=out)
            for line in judge.LINES:
                mark = side["seats"][name][line]
                print(_wrap(f"{line} {mark['score']}: {mark['reason']}", "    "), file=out)


# --- The tally: what several ruling files show, as the judging plan reports it -----------------

# From this many sittings with a verdict on, a share is also given as a whole percent.
PERCENT_FROM = 10


def docket_motions(text: str) -> list[str]:
    """The motions of a docket: the text of each line written "N. <motion>"."""
    return re.findall(r"^\d+\. (.+?)\s*$", text, re.MULTILINE)


def tally(
    entries: list[dict[str, Any]],
    motions: list[str],
    judge_model: str = judge.DEFAULT_JUDGE,
    effort: str = judge.DEFAULT_JUDGE_EFFORT,
) -> dict[str, Any]:
    """Count what several ruling files show. Each entry is one file as it was read: its "name",
    "unread" (why it could not be read, or None), its "sheet", and the bytes of the record it
    names, read from the current folder ("record_bytes", None when there is no file there).
    "record_state" may say "unreadable" for a record that is there but could not be read, and
    "record_at" is the path it was looked for at, as the user would name it.

    The rules are applied to each file in this order, and a file that fails one is listed
    apart with the reason. Nothing is counted from a file listed apart.

    1. One judge per tally: the file was asked of `judge_model`, at `effort`, and no model
       that judged it spoke in the sitting (judged_by_another). A seed given by hand and the
       room an answer had do not set a file apart: rule 4 stops a sitting being judged again.
    2. One rubric and one set of instructions, the frozen ones (under_another_rubric).
    3. The record, when it is there, is the one judged (record_not_judged). A record that is
       not there leaves the file counted, with its keys not rebuilt.
    4. One sitting, judged once: the files on one sitting (one debate: the same motion and
       start time, by judge.sitting_of, read from the record when it is found and is the one
       judged, else from the file) that pass rules 1 and 2 are put together (first_judgings).
       Their judgings (copies of one judging are files with the same "judged" time, seed,
       model and effort) are put in the order they were judged, then by name, and only the
       first judging's copies are settled, by content (settle_copies). When the rulings of
       each copy, by their answers, begin the longest copy's, the longest stands for the
       judging and every other copy is listed apart; when two copies differ, or two of the
       longest differ in anything that changes the count, the whole sitting is listed apart.
       If the first judging fails rule 3, does not hold, is unfinished or argues a motion that
       is not on the docket, the sitting is listed apart (sitting_fault), and no later file
       stands in for it. Every file of a later judging is listed apart, whether its copies
       agree or differ, so a judging run again never takes out a clean first one; so is one
       begun at the same time with another seed.
    5. A ruling made by a fallback for the judge has no verdict and is not counted among the
       usable rulings (fallback_model, in compare and _top_tally).

    The result depends on the files, never on the order they are given in: every list in it
    is sorted by file name.
    """
    apart: list[tuple[str, str]] = []
    judgings = []
    for entry in entries:
        name = entry["name"]
        if entry.get("unread") is not None:
            apart.append((name, f"it could not be read as a ruling file: {entry['unread']}"))
            continue
        sheet = entry["sheet"]
        if not _sortable(sheet):
            apart.append((name, _not_held(faults(sheet) or [f"this is not a {FORMAT} file"])))
            continue
        why = judged_by_another(sheet, judge_model, effort) or under_another_rubric(sheet)
        if why:
            apart.append((name, why))
            continue
        judgings.append(entry)
    counted = []
    for sitting in first_judgings(judgings):
        first, copies, later, differ = settle_copies(sitting)
        if first is None:
            named = ", ".join(printer.path(name) for name in differ)
            why = f"copies of one judging were carried on separately and differ: {named}"
            apart += [(entry["name"], why) for entry in sitting if entry["name"] in differ]
            judged = next(entry for entry in sitting if entry["name"] in differ)["sheet"]["judged"]
        else:
            named, judged = printer.path(first["name"]), first["sheet"]["judged"]
            for entry, longest in copies:
                again = (
                    f"it is another copy of the same judging, in {printer.path(longest['name'])}"
                )
                apart.append((entry["name"], record_not_judged(entry) or again))
            why = record_not_judged(first) or sitting_fault(first, motions)
            if why:
                apart.append((first["name"], why))
            else:
                counted.append(first)
        for entry in later:
            if entry["sheet"]["judged"] == judged:
                again = "it was begun at the same time as the first judging of its sitting, in "
            else:
                again = "it is a later judging of a sitting already judged in "
            again += named
            apart.append((entry["name"], record_not_judged(entry) or again))
    counted.sort(key=lambda entry: entry["name"])
    apart.sort()
    sheets = [entry["sheet"] for entry in counted]
    return {
        "counted": [
            {"name": entry["name"], "unchecked": record_state(entry) != "checked"}
            for entry in counted
        ],
        "apart": apart,
        "judge": judge_model,
        "effort": effort,
        "stand_in": any(sheet["provenance"] == "stand-in" for sheet in sheets),
        "swap": _pair_tally(counted, SWAP),
        "same_key": _pair_tally(counted, SAME_KEY),
        "top": _top_tally(sheets),
    }


def _sortable(sheet: Any) -> bool:
    """Whether a file has the parts the rules read: its judge and its effort, its rubric, its
    sitting, its record and the time it was judged."""
    if not isinstance(sheet, dict) or sheet.get("format") != FORMAT:
        return False
    record, settings = sheet.get("record"), sheet.get("judge")
    return (
        isinstance(record, dict)
        and _is_hex(record.get("sha256"))
        and isinstance(settings, dict)
        and isinstance(settings.get("model"), str)
        and isinstance(settings.get("effort"), str)
        and isinstance(sheet.get("rubric_sha256"), str)
        and _is_hex(sheet.get("sitting"))
        and _is_time(sheet.get("judged"))
    )


def _not_held(found: list[str]) -> str:
    more = f" (and {printer.counted(len(found) - 1, 'other fault')})" if found[1:] else ""
    return f"it does not hold: {found[0]}{more}"


def judged_by_another(
    sheet: dict[str, Any], judge_model: str, effort: str = judge.DEFAULT_JUDGE_EFFORT
) -> str | None:
    """Rule 1: why a file not judged by the tally's judge is listed apart: it was asked of
    another model, or at another effort, or a model that judged it spoke in the sitting."""
    asked, at = sheet["judge"]["model"], sheet["judge"]["effort"]
    if asked != judge_model:
        return f"it was judged by {asked}; this tally counts {judge_model} (--judge)"
    if at != effort:
        return f"it was judged at effort {at}; this tally counts {effort} (--effort)"
    spoke = _judges_that_spoke_if_read(sheet)
    if spoke:
        whose = "its judge" if len(spoke) == 1 else "its judges"
        return f"{whose}, {' and '.join(spoke)}, spoke in the sitting"
    return None


def _judges_that_spoke_if_read(sheet: dict[str, Any]) -> list[str]:
    """The models that spoke in the sitting and judged it, as far as a file that may not hold
    can be read: in a file whose rulings cannot be read, the judge asked for alone."""
    try:
        return judges_that_spoke(sheet)
    except (AttributeError, KeyError, TypeError):
        speakers = sheet["record"].get("speakers")
        if isinstance(speakers, list) and sheet["judge"]["model"] in speakers:
            return [sheet["judge"]["model"]]
        return []


def under_another_rubric(sheet: dict[str, Any]) -> str | None:
    """Rule 2: why a file judged under another rubric than the frozen one, or with other
    instructions than the frozen ones, is listed apart."""
    if sheet["rubric_sha256"] != judge.FROZEN["src/cbc/rubric.md"]:
        return "it was judged under another rubric than the frozen one"
    if sheet.get("instructions_sha256") != judge.FROZEN[judge.INSTRUCTIONS]:
        return "it was judged with other instructions than the frozen ones"
    return None


def record_state(entry: dict[str, Any]) -> str:
    """What was found of a file's record from here: "checked" (the record judged), "absent",
    "differs" (another file at its path) or "unreadable"."""
    if entry.get("record_state") == "unreadable":
        return "unreadable"
    found = entry.get("record_bytes")
    if found is None:
        return "absent"
    return "checked" if judge.sha256(found) == entry["sheet"]["record"]["sha256"] else "differs"


def record_not_judged(entry: dict[str, Any]) -> str | None:
    """Rule 3: why a file whose record is there, but is not the one judged, is listed apart."""
    state = record_state(entry)
    where = printer.path(entry.get("record_at") or entry["sheet"]["record"].get("file"))
    if state == "differs":
        return f"the record at {where} is not the one that was judged"
    if state == "unreadable":
        return f"the record at {where} could not be read"
    return None


def first_judgings(entries: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Rule 4: the files of each sitting, by the time each was judged and then by name.
    A sitting is known by its debate, not by its record's bytes, so a copy of a record saved
    with other bytes is the same sitting. The debate is the record's own when the record was
    found and is the one judged, and the "sitting" the file keeps otherwise, so a file that
    names a sitting its record is not of never stands among that sitting's judgings."""
    sittings: dict[str, list[dict[str, Any]]] = {}
    for entry in entries:
        sittings.setdefault(_sitting_key(entry), []).append(entry)
    return [
        sorted(files, key=lambda entry: (entry["sheet"]["judged"], entry["name"]))
        for _, files in sorted(sittings.items())
    ]


def settle_copies(
    files: list[dict[str, Any]],
) -> tuple[
    dict[str, Any] | None,
    list[tuple[dict[str, Any], dict[str, Any]]],
    list[dict[str, Any]],
    list[str],
]:
    """Rule 4, first: the files of one sitting, as its judgings. Copies of one judging are
    files with the same "judged" time, seed, model and effort, as a copy carried on apart, or a
    rescue moved in beside its original, is. The judgings are put in the order they were
    judged, then by the first of their files' names.

    Only the first judging's copies are settled, by their content, never by their names: when
    the rulings of each copy, by their answers, begin the longest copy's, the longest stands
    for the judging. Copies of the longest length that agree on their answers but differ in
    anything else (a ruling's other parts, or whether the file holds) differ too, as which of
    them stood for the judging would rest on a name. Only copies alike in all of that are
    settled by name, as then any of them gives the same count.

    Returns the file that stands for the first judging; each other copy of it with that file;
    every file of a later judging, whether its copies agree or differ, by time and then name
    (a later judging never takes out a clean first one); and, when the first judging's copies
    differ, their names, with no file standing for the first judging.
    """
    judgings: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    for entry in files:
        sheet = entry["sheet"]
        same = (sheet["judged"], repr(sheet.get("seed")), *map(repr, _judge_of(sheet)))
        judgings.setdefault(same, []).append(entry)
    first, *others = sorted(
        judgings.values(),
        key=lambda group: (group[0]["sheet"]["judged"], min(entry["name"] for entry in group)),
    )
    later = sorted(
        (entry for group in others for entry in group),
        key=lambda entry: (entry["sheet"]["judged"], entry["name"]),
    )
    longest = min(first, key=lambda entry: (-len(_answers(entry)), entry["name"]))
    whole = _answers(longest)
    alike = [entry for entry in first if len(_answers(entry)) == len(whole)]
    if any(_answers(entry) != whole[: len(_answers(entry))] for entry in first) or any(
        _content(entry) != _content(longest) for entry in alike
    ):
        return None, [], later, sorted(entry["name"] for entry in first)
    copies = [(entry, longest) for entry in first if entry is not longest]
    return longest, copies, later, []


def _content(entry: dict[str, Any]) -> tuple[str, bool]:
    """What two copies of one judging of the same length must share to be settled by name:
    their rulings, whole, and whether the file holds."""
    sheet = entry["sheet"]
    record_bytes = entry["record_bytes"] if record_state(entry) == "checked" else None
    rulings = json.dumps(sheet.get("rulings"), sort_keys=True, ensure_ascii=False)
    return rulings, not faults(sheet, record_bytes)


def _judge_of(sheet: dict[str, Any]) -> tuple[Any, Any]:
    return sheet["judge"]["model"], sheet["judge"]["effort"]


def _answers(entry: dict[str, Any]) -> list[Any]:
    """The answer each ruling of a file holds, in order: what copies of a judging compare."""
    rulings = entry["sheet"].get("rulings")
    if not isinstance(rulings, list):
        return []
    return [made.get("answer") if isinstance(made, dict) else made for made in rulings]


def _sitting_key(entry: dict[str, Any]) -> str:
    """The sitting a file is grouped under: its checked record's, else the one it names."""
    if record_state(entry) == "checked":
        try:
            return judge.sitting_of(json.loads(entry["record_bytes"]))
        except (KeyError, TypeError, ValueError):  # the file's own faults will say why
            pass
    return entry["sheet"]["sitting"]


def sitting_fault(entry: dict[str, Any], motions: list[str]) -> str | None:
    """Rule 4: why the first judging of a sitting does not count, which lists the sitting
    apart: it does not hold (checked with its record's bytes when they were found), it is
    unfinished, or its motion is not on the docket."""
    sheet = entry["sheet"]
    record_bytes = entry["record_bytes"] if record_state(entry) == "checked" else None
    found = faults(sheet, record_bytes)
    if found:
        return _not_held(found)
    held = len(sheet["rulings"])
    if held < RULINGS:
        return f"it is unfinished: it holds {held} of {RULINGS} rulings"
    if sheet["record"]["motion"] not in motions:
        return "its motion is not a motion on the docket"
    return None


def _pair_tally(counted: list[dict[str, Any]], pair: tuple[int, int]) -> dict[str, Any]:
    """One pair of rulings across the counted sittings. The gaps and the stances are pooled
    over every speaker in every sitting with a verdict, so a gap is the sum of the gaps over
    the number of speakers. Fractions keep the sums exact."""
    sittings, same = 0, 0
    verdicts: list[tuple[str, bool]] = []
    no_verdict: list[tuple[str, str]] = []
    gaps = dict.fromkeys(judge.LINES, Fraction(0))
    speakers, stances_same = 0, 0
    for entry in counted:
        sheet = entry["sheet"]
        found = compare(sheet, pair)
        if not found["comparable"]:
            no_verdict.append((entry["name"], found["why"]))
            continue
        sittings += 1
        same += found["same_winner"]
        verdicts.append((entry["name"], found["same_winner"]))
        first, second = (opened(sheet["rulings"][index]) for index in pair)
        for name, marks in first["seats"].items():
            other = second["seats"][name]
            speakers += 1
            stances_same += marks["stance"] == other["stance"]
            for line in judge.LINES:
                gaps[line] += abs(marks[line]["score"] - other[line]["score"])
    return {
        "sittings": sittings,
        "same": same,
        "verdicts": verdicts,
        "no_verdict": no_verdict,
        "gaps": {line: gap / speakers for line, gap in gaps.items()} if speakers else None,
        "speakers": speakers,
        "stances_same": stances_same,
    }


def _top_tally(sheets: list[dict[str, Any]]) -> dict[str, int]:
    """How often the named winner's five-line total is the highest, ties included, over every
    usable ruling, and how many of those were ties. A ruling made by a fallback for the judge
    is not the judge's, so it is not usable here."""
    usable, top, ties = 0, 0, 0
    for sheet in sheets:
        for made in sheet["rulings"]:
            side = opened(made)
            if side is None or fallback_model(sheet, made) is not None:
                continue
            usable += 1
            totals = [total(marks) for marks in side["seats"].values()]
            best = max(totals)
            if total(side["seats"][side["winner"]]) == best:
                top += 1
                ties += totals.count(best) > 1
    return {"usable": usable, "top": top, "ties": ties}


def two_places(value: Fraction) -> str:
    """A share to two decimal places, rounded half up, from its exact value."""
    hundredths = (value * 200 + 1) // 2
    return f"{hundredths // 100}.{hundredths % 100:02d}"


def share(part: int, whole: int) -> str:
    """ "k of n sittings", with a whole percent from PERCENT_FROM sittings on."""
    said = f"{part} of {printer.counted(whole, 'sitting')}"
    if whole >= PERCENT_FROM:
        said += f" ({(200 * part + whole) // (2 * whole)}%)"
    return said


def _listed(text: str) -> str:
    """An item of a list: indented two, with a hanging indent of four, names never broken.
    A file's path marked in it goes on a line of its own when it cannot share one."""
    return printer.naming(text, "  ", "    ", alone="    ")


def _said(text: str) -> str:
    return textwrap.fill(text, printer.WIDTH, break_long_words=False, break_on_hyphens=False)


def tally_lines(found: dict[str, Any]) -> list[str]:
    """The tally as the terminal shows it, every line within printer.WIDTH."""
    lines = []
    counted, apart = found["counted"], found["apart"]
    if counted:
        sittings = printer.counted(len(counted), "sitting")
        judged = f"judged by {found['judge']} at effort {found['effort']}"
        lines.append(_said(f"Counted: {sittings}, {judged}."))
        lines += _not_the_plans_judge(found)
        for entry in counted:
            said = printer.path(entry["name"])
            if entry["unchecked"]:
                said += ": its record was not found from this folder, so its keys were not rebuilt."
            lines.append(_listed(said))
    else:
        lines.append("No ruling file was counted.")
        lines += _not_the_plans_judge(found)
    if apart:
        files = printer.counted(len(apart), "file")
        lines.append(_said(f"Listed apart and never counted: {files}."))
        lines += [_listed(f"{printer.path(name)}: {_ended(why)}") for name, why in apart]
    if not counted:
        return lines
    if found["stand_in"]:
        lines += ["", _said(TALLY_STAND_IN)]
    for part, named, compared, verdicts in _PAIRS:
        lines += ["", f"{named} ({compared})"]
        lines += _pair_lines(found[part], verdicts)
    top = found["top"]
    ties = printer.counted(top["ties"], "tie")
    lines += [
        "",
        _said(
            f"The named winner had the highest five-line total in {top['top']} of "
            f"{printer.counted(top['usable'], 'usable ruling')}, {ties} among them."
        ),
    ]
    return lines


def _not_the_plans_judge(found: dict[str, Any]) -> list[str]:
    """The line said under the header when the tally counts another judge than the plan's."""
    plans = (judge.DEFAULT_JUDGE, judge.DEFAULT_JUDGE_EFFORT)
    if (found["judge"], found["effort"]) == plans:
        return []
    said = (
        f"This is not the plan's judge ({plans[0]} at effort {plans[1]}), so these figures "
        "are not the plan's report."
    )
    return [_said(said)]


def _ended(text: str) -> str:
    """A reason as the end of a sentence: with one full stop, never two."""
    return text if text.endswith(".") else text + "."


TALLY_STAND_IN = (
    "Some files counted here were made by a stand-in for Claude, to test the judge. No model "
    "judged those sittings."
)


def _pair_lines(pair: dict[str, Any], verdicts: tuple[str, str]) -> list[str]:
    """One pair across the counted sittings: the count, each sitting's verdict or why it has
    none, and the gaps and stances pooled over the sittings with a verdict."""
    lines = []
    if pair["sittings"]:
        lines.append(
            _said(f"The named speaker {verdicts[0]} in {share(pair['same'], pair['sittings'])}:")
        )
        lines += [
            _listed(f"{printer.path(name)}: {verdicts[0] if same else verdicts[1]}.")
            for name, same in pair["verdicts"]
        ]
    else:
        lines.append("No sitting has a verdict.")
    if pair["no_verdict"]:
        lines.append(_said(f"No verdict in {printer.counted(len(pair['no_verdict']), 'sitting')}:"))
        lines += [
            _listed(f"{printer.path(name)}: {_ended(why)}") for name, why in pair["no_verdict"]
        ]
    if pair["sittings"]:
        each = pair["speakers"] // pair["sittings"]
        where = (
            f"{each} speakers in 1 sitting"
            if pair["sittings"] == 1
            else f"{each} speakers in each of {pair['sittings']} sittings"
        )
        gaps = ", ".join(f"{line} {two_places(gap)}" for line, gap in pair["gaps"].items())
        lines.append(_said(f"Average gap between a speaker's two scores ({where}):"))
        lines.append(_listed(gaps))
        lines.append(
            _said(
                f"A speaker's stance was the same in both rulings for {pair['stances_same']} "
                f"of {pair['speakers']} ({where})."
            )
        )
    return lines
