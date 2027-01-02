"""The record of a sitting: the file a debate leaves behind, and the check anyone can run.

The format, cbc-record/1, is the contract. Whatever runs a sitting writes this file, and
whatever shows one reads it. A record holds every speech as it was said, cut into sentences,
and every pin: a pointer from a passage of one speech to the sentences of an earlier paper
that the speaker pointed at while saying it. Paper 0 is the motion and paper n is speech n.

A pin names sentences `first` to `last` of its paper, `last` exclusive, and carries the
cited `words` exactly as the API gave them and a `check`: how well the pointer held against
the record. A relocated pin also keeps the API's own numbers, as `stated_first` and
`stated_last`. A pin made from a citation that named no paper the chamber could read has
null for its paper and its place.

A sitting on a question the Book of Precedent knows writes cbc-record/2: the same record with
one part more, "book", which says which question it is and holds the house's past ruling as
the speakers were handed it. That ruling is the paper "ruling". A sitting on anything else
writes cbc-record/1, with no trace of the Book.

A sitting held on Claude Managed Agents writes the same record, with "hosted" for its runner
and one part more, "hosted": the cap, the cost as Anthropic counted it, who had to be asked
again, and every pointer as its speaker wrote it (see hosted.py and pointers.py).

A pin is checked with plain code, and a record can be checked again by anyone with no API
key. What that proves is limited, and WHAT_A_PIN_PROVES says how.
"""

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

from cbc import __version__
from cbc.chair import WORDS
from cbc.seats import SCHOOLS, SEATS
from cbc.sentences import split

FORMAT = "cbc-record/1"
FORMAT_WITH_BOOK = "cbc-record/2"  # the format of a record that has the part "book"
MOTION = 0  # the paper number of the motion; speech n is paper n
RULING = "ruling"  # the paper name of the past ruling on the table, never a number
SIDES = ("for", "against")

# "stand-in" marks a record whose replies are a script written to test the chamber.
PROVENANCES = ("live", "stand-in")

# delivered: the speech has text. declined: Claude declined the request. empty: the reply
# ended with no text at all. Only a delivered speech is a paper that others can point at.
STATES = ("delivered", "declined", "empty")

# exact: the words stand at the stated place, letter for letter. relocated: they stand in
# the same paper, but not letter for letter at that place. unresolved: they were not found.
CHECKS = ("exact", "relocated", "unresolved")

WHAT_A_PIN_PROVES = (
    "A pin proves two things only: the words are in the record at the place named, and the "
    "speaker pointed at them. It does not prove the answer is a good one, or that the "
    "speaker's own sentence beside it states the point fairly."
)


def new_record(
    motion: str,
    personas: dict[str, str],
    *,
    provenance: str,
    started: str,
    model: str,
    effort: str,
    max_tokens: int | None,
    chair: str,
    fallbacks: bool,
    book: dict[str, Any] | None = None,
    hosted: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """An empty record for one sitting: the motion, the settings and the seats, no speeches.

    The settings are what every request of the sitting is sent with, and each seat carries
    the sha256 of its character file, so the record says what the sitting was held with.
    The start time is passed in, so that the same inputs always give the same record.
    `book` is what the Book of Precedent holds on the motion, or None (see precedent.py).
    `hosted` is the part a hosted sitting keeps, or None for a local one (see hosted.py).
    """
    if provenance not in PROVENANCES:
        raise ValueError(f"provenance must be one of {', '.join(PROVENANCES)}; got {provenance!r}")
    if not split(motion):
        raise ValueError("the motion is empty")
    return {
        "format": FORMAT if book is None else FORMAT_WITH_BOOK,
        "producer": {
            "name": "cbc",
            "version": __version__,
            "runner": "local" if hosted is None else "hosted",
        },
        "provenance": provenance,
        "started": started,
        "motion": motion,
        "motion_sentences": split(motion),
        "settings": {
            "model": model,
            "effort": effort,
            "max_tokens": max_tokens,
            "chair": chair,
            # Whether a server-side fallback is asked for, on the models that have one.
            "fallbacks": fallbacks,
            "words": dict(WORDS),
        },
        "seats": seat_entries(personas),
        **({} if book is None else {"book": book}),
        **({} if hosted is None else {"hosted": hosted}),
        "speeches": [],
    }


def seat_entries(personas: dict[str, str]) -> list[dict[str, str]]:
    """Each seat as the record names it: who, which school, and which character file."""
    return [
        {
            "name": seat,
            "school": SCHOOLS[seat],
            "persona_sha256": hashlib.sha256(personas[seat].encode("utf-8")).hexdigest(),
        }
        for seat in SEATS
    ]


def ruling_on_the_table(record: dict[str, Any]) -> dict[str, Any] | None:
    """The past ruling this sitting's speakers were handed, or None when they had none."""
    book = record.get("book")
    return book["ruling"] if book and book["handed"] else None


def paper_sentences(record: dict[str, Any], paper: int | str) -> list[str]:
    """The sentences of one paper: the motion's, the past ruling's, or those of the speech
    with that number."""
    if paper == MOTION:
        return record["motion_sentences"]
    if paper == RULING:
        return record["book"]["ruling"]["sentences"]
    return record["speeches"][paper - 1]["sentences"]


def pins_of(speech: dict[str, Any]) -> list[dict[str, Any]]:
    """Every pin of a speech, in the order its passages were said."""
    return [pin for segment in speech["segments"] for pin in segment["pins"]]


def count_checks(record: dict[str, Any]) -> dict[str, int]:
    """How many pins the record holds, by how well each one checked."""
    counts = dict.fromkeys(CHECKS, 0)
    for speech in record["speeches"]:
        for pin in pins_of(speech):
            counts[pin["check"]] += 1
    return counts


def make_pin(
    sentences: list[str], paper: int | str, first: int, last: int, words: str
) -> dict[str, Any]:
    """Check a pointer against the paper it names, and return the pin with its verdict.

    `words` is what the API said was cited and `first`/`last` are the sentences it named,
    `last` exclusive. The pin is exact when those sentences, joined with nothing between
    them, are the words. Failing that, the paper is searched for a run of sentences that
    says the same once all white space is taken out of both; a pin found that way is
    relocated, and it keeps the API's own numbers beside the place found. Anything else is
    kept as unresolved, to be shown and never counted as checked.
    """
    pin = {"paper": paper, "first": first, "last": last, "words": words, "check": "unresolved"}
    if 0 <= first < last <= len(sentences) and "".join(sentences[first:last]) == words:
        return pin | {"check": "exact"}
    found = _find(sentences, words)
    if found is None:
        return pin
    return pin | {
        "first": found[0],
        "last": found[1],
        "check": "relocated",
        "stated_first": first,
        "stated_last": last,
    }


def unplaced_pin(words: str) -> dict[str, Any]:
    """A pin for a pointer that names no paper the chamber can read. It stays unresolved."""
    return {"paper": None, "first": None, "last": None, "words": words, "check": "unresolved"}


def _find(sentences: list[str], words: str) -> tuple[int, int] | None:
    """The first run of sentences that says `words`, comparing with white space taken out."""
    wanted = "".join(words.split())
    if not wanted:
        return None
    for first in range(len(sentences)):
        run = ""
        for last in range(first + 1, len(sentences) + 1):
            run += "".join(sentences[last - 1].split())
            if run == wanted:
                return first, last
            if not wanted.startswith(run):
                break
    return None


def verify(record: dict[str, Any]) -> list[str]:
    """Every fault in a record, in plain words. An empty list means the record holds.

    It needs no client and no key: the record holds both the sentences and the pins, so
    every pin is checked again here exactly as it was checked when it was made.
    """
    try:
        return _faults(record)
    except (AttributeError, IndexError, KeyError, TypeError) as error:
        # A file that is not a record at all should get a plain verdict, not a traceback.
        problem = f"{type(error).__name__}: {error}"
        shape = FORMAT
        if isinstance(record, dict) and record.get("format") == FORMAT_WITH_BOOK:
            shape = FORMAT_WITH_BOOK
        return [f"this is not shaped like a {shape} record ({problem})"]


def _faults(record: dict[str, Any]) -> list[str]:
    if record.get("format") not in (FORMAT, FORMAT_WITH_BOOK):
        return [f"the format is {record.get('format')!r}, not {FORMAT!r} or {FORMAT_WITH_BOOK!r}"]
    faults = _book_faults(record)
    if faults:
        return faults
    if record["provenance"] not in PROVENANCES:
        faults.append(f"the provenance is {record['provenance']!r}")
    if record["motion_sentences"] != split(record["motion"]):
        faults.append("the motion's sentences are not the motion, cut into sentences")
    speeches = record["speeches"]
    numbers = [speech["n"] for speech in speeches]
    if numbers != list(range(1, len(speeches) + 1)):
        # Pins name papers by number, so nothing past this point could be trusted.
        return [*faults, f"the speeches are numbered {numbers}, not 1 to {len(speeches)}"]
    for speech in speeches:
        faults += _speech_faults(record, speech)
    return faults + _hosted_faults(record)


# The parts of the part "hosted", and those of an entry in its lists.
HOSTED_PARTS = {
    "words",
    "session",
    "cap_cents",
    "cost_cents",
    "active_seconds",
    "usage",
    "asked_again",
    "told_to_wait",
    "usher_added",
    "beside",
    "marks",
}
_NOT_KEPT_AT_FIRST = {"beside"}  # the first hosted records were made without it
_ENTRY = {"speech": int, "who": str, "why": str}
_ADDED = {"speech": int, "to": str, "said": str}
_BESIDE = {"speech": int, "who": str, "said": str}


def _hosted_faults(record: dict[str, Any]) -> list[str]:
    """What is wrong with what a record says of being hosted. Every pointer is read again from
    the mark its speaker wrote, and must give the pin the record holds."""
    from cbc.pointers import pin_for  # it builds on this module

    if (record["producer"]["runner"] == "hosted") != ("hosted" in record):
        return ["a record has the part 'hosted' when its runner is hosted, and only then"]
    if "hosted" not in record:
        return []
    hosted = record["hosted"]
    if set(hosted) | _NOT_KEPT_AT_FIRST != HOSTED_PARTS:
        return ["what it says of being hosted does not have the parts it should have"]
    faults = []
    if not re.fullmatch(r"[0-9a-f]{64}", hosted["words"]):
        faults.append("it does not say in which fixed words it was hosted")
    if not _is_cents(hosted["cap_cents"]) or hosted["cap_cents"] < 1:
        faults.append("its cap is not a number of cents, 1 or more")
    if hosted["cost_cents"] is not None and not _is_cents(hosted["cost_cents"]):
        faults.append("its cost is not a number of cents")
    for name, said in (("asked_again", "asked again"), ("told_to_wait", "told to wait")):
        if not all(_is_an_entry(entry) for entry in hosted[name]):
            faults.append(f"it does not say who was {said}, when and why")
    if not all(_is_an_entry(entry, _ADDED) for entry in hosted["usher_added"]):
        faults.append("it does not say what the usher added, when and to whom")
    if not _is_entries(hosted.get("beside", []), _BESIDE):
        faults.append("it does not say what was written beside a speech, and by whom")
    marks = hosted["marks"]
    written = [len(of_one) for of_one in marks]
    if written != [len(pins_of(speech)) for speech in record["speeches"]]:
        return [*faults, "its marks are not one to each pin"]
    for speech, of_one in zip(record["speeches"], marks, strict=True):
        for number, (mark, pin) in enumerate(zip(of_one, pins_of(speech), strict=True), start=1):
            if pin_for(mark, record, speech["n"]) != pin:
                where = f"speech {speech['n']} ({speech['seat']}, {speech['round']}), pin {number}"
                faults.append(f"{where}: it is not what the speaker's own mark gives")
    return faults


def _is_cents(value: Any) -> bool:
    return type(value) is int and value >= 0


def _is_entries(entries: Any, parts: dict[str, type]) -> bool:
    return isinstance(entries, list) and all(_is_an_entry(entry, parts) for entry in entries)


def _is_an_entry(entry: Any, parts: dict[str, type] = _ENTRY) -> bool:
    return (
        isinstance(entry, dict)
        and set(entry) == set(parts)
        and all(type(entry[name]) is kind for name, kind in parts.items())
    )


def _book_faults(record: dict[str, Any]) -> list[str]:
    """What is wrong with what a record says of the Book. The words of its past ruling are
    checked against the Book itself by `cbc book check`: here, only against themselves."""
    if (record["format"] == FORMAT_WITH_BOOK) != ("book" in record):
        return [
            f"a record has the part 'book' when its format is {FORMAT_WITH_BOOK!r}, and only then"
        ]
    if "book" not in record:
        return []
    book = record["book"]
    if set(book) != {"question", "first_motion", "turned", "told", "handed", "ruling", "words"}:
        return ["what it says of the Book does not have the parts it should have"]
    question, told, ruling = book["question"], book["told"], book["ruling"]
    if question is None:
        if book["first_motion"] is not None or book["turned"] or ruling is not None or not told:
            return ["what it says of the Book names no question, and says more than that"]
    elif not _is_a_case(question) or not split(book["first_motion"]):
        return ["what it says of the Book names no question"]
    if told is not None and (
        set(told) != {"flag", "of"}
        or told["flag"] not in (("apart",) if question is None else ("same", "reversed"))
        or not _is_a_case(told["of"])
    ):
        return ["it does not say how its motion was matched with a question of the Book"]
    if not isinstance(book["turned"], bool) or not isinstance(book["handed"], bool):
        return ["what it says of the Book is not true or false where it must be"]
    if not re.fullmatch(r"[0-9a-f]{64}", book["words"]):
        return ["it does not say in which fixed words the Book spoke"]
    if ruling is None:
        return ["it says a past ruling was handed out, and holds none"] if book["handed"] else []
    if set(ruling) != {"case", "version", "sha256", "stands", "text", "sentences"}:
        return ["its past ruling does not have the parts a past ruling has"]
    if (
        not _is_a_case(ruling["case"])
        or type(ruling["version"]) is not int
        or ruling["version"] < 1
        or not re.fullmatch(r"[0-9a-f]{64}", ruling["sha256"])
        or ruling["stands"] not in SIDES
    ):
        return ["its past ruling does not say which case and version it is, and where it stands"]
    if not ruling["sentences"] or ruling["sentences"] != split(ruling["text"]):
        return ["the past ruling's sentences are not its text, cut into sentences"]
    return []


def _is_a_case(name: Any) -> bool:
    return isinstance(name, str) and re.fullmatch(r"case-[0-9]{3,}", name) is not None


def _speech_faults(record: dict[str, Any], speech: dict[str, Any]) -> list[str]:
    where = f"speech {speech['n']} ({speech['seat']}, {speech['round']})"
    state = speech["state"]
    if state not in STATES:
        return [f"{where}: its state is {state!r}"]
    if state != "delivered":
        if speech["segments"] or speech["sentences"]:
            return [f"{where}: it is {state}, yet it holds text"]
        return []
    faults = []
    text = "".join(segment["text"] for segment in speech["segments"])
    if speech["sentences"] != split(text):
        faults.append(f"{where}: its sentences are not its text, cut into sentences")
    if not speech["sentences"]:
        faults.append(f"{where}: it is delivered, yet it has no text")
    for number, pin in enumerate(pins_of(speech), start=1):
        fault = _pin_fault(record, speech["n"], pin)
        if fault:
            faults.append(f"{where}, pin {number}: {fault}")
    return faults


def _pin_fault(record: dict[str, Any], n: int, pin: dict[str, Any]) -> str | None:
    """What is wrong with one pin of speech `n`, or None when it holds."""
    paper = pin["paper"]
    if paper is None:
        if pin["check"] == "unresolved":
            return None
        return f"it names no paper, yet it is stored as {pin['check']}"
    if paper == RULING and ruling_on_the_table(record) is None:
        return "it points at a past ruling, and no speaker was handed one"
    if paper != RULING and (not isinstance(paper, int) or not 0 <= paper < n):
        return f"it points at paper {paper!r}, which is not an earlier one"
    if paper not in (MOTION, RULING) and record["speeches"][paper - 1]["state"] != "delivered":
        return f"it points at speech {paper}, which is {record['speeches'][paper - 1]['state']}"
    stated = pin.get("stated_first", pin["first"]), pin.get("stated_last", pin["last"])
    now = make_pin(paper_sentences(record, paper), paper, *stated, pin["words"])
    if now["check"] != pin["check"]:
        return f"it is stored as {pin['check']}, but against the record it is {now['check']}"
    if now != pin:
        return "the place it stores is not the place its words are found"
    return None


def begin(record: dict[str, Any], path: str | Path) -> None:
    """Write a record with no speech in it yet, to hold its place before anything is spent.
    Raises FileExistsError when a file is there, so that two sittings held at once under one
    name never save over each other."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "x", encoding="utf-8", newline="\n") as file:
        file.write(_as_text(record))


def _as_text(record: dict[str, Any]) -> str:
    return json.dumps(record, indent=2, ensure_ascii=False) + "\n"


def save(record: dict[str, Any], path: str | Path) -> None:
    """Write the record whole or not at all: to a draft beside it, then into place.

    A sitting saves after every speech, so a crash part of the way through a write must
    never leave half a file where the last good record was.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_name(path.name + ".tmp")
    with open(draft, "w", encoding="utf-8", newline="\n") as file:
        file.write(_as_text(record))
    os.replace(draft, path)


def load(path: str | Path) -> dict[str, Any]:
    """Read a record file. It is not checked here: call verify on what comes back."""
    with open(path, encoding="utf-8") as file:
        return json.load(file)
