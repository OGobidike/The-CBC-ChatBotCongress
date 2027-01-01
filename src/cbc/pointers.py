"""The pointers a hosted speaker writes into its speech, and how each one is checked.

On the local road the Claude API makes every pointer itself. A hosted speaker has no such
help: after a passage that meets another speaker's point it writes a mark of its own, the
paper, the sentence and that sentence's first five words:

    My friend has already granted it. [[3.5 "A map is only a"]]

The marks are taken out of the speech before the house sees it, and each becomes a pin of
the same shape as any other, so a hosted record is read and checked like a local one.
"""

import re
from typing import Any, NamedTuple

from cbc.printer import Typist
from cbc.record import MOTION, make_pin, paper_sentences, unplaced_pin

OPENS, CLOSES = "[[", "]]"

_DASH = "-‐‑‒–—―−"
_QUOTE = "\"'“”„‟‘’‚‛″′"
_MARK = re.compile(
    rf"""\s*([0-9]{{1,4}})\s*\.\s*([0-9]{{1,4}})      # the paper and the sentence
    (?:\s*[{_DASH}]\s*(?:([0-9]{{1,4}})\s*\.\s*)?([0-9]{{1,4}}))?  # the last of a run
    (?:\s*[:,])?\s*(.*?)\s*""",
    re.VERBOSE | re.DOTALL,
)
# A number like 3.5, or a run like 3.5-7, that is no part of a longer number, a price or a share.
_LIKE_A_POINTERS = re.compile(
    rf"(?<![\w.$£€])[0-9]\.[0-9]{{1,3}}(?![\w%]|\.[0-9])"
    rf"(?:\s?[{_DASH}]\s?(?:[0-9]\.)?[0-9]{{1,3}}(?![\w%]|\.[0-9]))?"
)
_WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)*")
_APOSTROPHE = str.maketrans(dict.fromkeys("‘’‚‛′`", "'"))

# With fewer words than this a pointer holds only where they are the whole sentence: too many
# sentences of a speech begin with the same one or two.
FEWEST = 3


class Pointer(NamedTuple):
    """A mark as it was written, its sentences counted from 1 and `last` included."""

    paper: int
    first: int
    last: int
    words: str


def read(mark: str) -> Pointer | None:
    """What a mark says, or None when it is in no form the chamber can read."""
    found = _MARK.fullmatch(mark)
    if found is None:
        return None
    paper, first, run_paper, run_last, words = found.groups()
    last = run_last or first
    if int(first) < 1 or int(last) < int(first) or int(run_paper or paper) != int(paper):
        return None
    if len(words) >= 2 and words[0] in _QUOTE and words[-1] in _QUOTE:
        words = words[1:-1].strip()
    return Pointer(int(paper), int(first), int(last), words)


def pin_for(mark: str, record: dict[str, Any], n: int) -> dict[str, Any]:
    """The pin a mark in speech `n` gives, checked against the papers made before it.

    exact: the sentence named begins with the words given. relocated: it does not, but exactly
    one other sentence of the same paper does. unresolved: anything else. A pin that holds
    keeps the record's whole sentences as its words, as a pin made from a citation does, and
    the mark is kept beside it as it was written. Where a run is to end is the speaker's word:
    only that the paper goes as far is checked.
    """
    pointer = read(mark)
    if pointer is None:
        return unplaced_pin(mark)
    paper, words = pointer.paper, pointer.words
    if not _was_handed_out(record, paper, n):
        return unplaced_pin(words)
    sentences = paper_sentences(record, paper)
    first, last = pointer.first - 1, pointer.last
    begins = [index for index, sentence in enumerate(sentences) if _begins(sentence, words)]
    place = first if first in begins else begins[0] if len(begins) == 1 else None
    end = None if place is None else place + last - first
    if end is not None and end <= len(sentences):
        pin = make_pin(sentences, paper, first, last, "".join(sentences[place:end]))
        if (pin["first"], pin["last"]) == (place, end):
            return pin
    pin = make_pin(sentences, paper, first, last, words)
    # The record looks for the words by rules of its own. Where it would place a pointer that
    # these rules do not, the pin names no place, so that the record still checks.
    return pin if pin["check"] == "unresolved" else unplaced_pin(words)


def at_another_speaker(mark: str, record: dict[str, Any], n: int) -> bool:
    """Whether a mark in speech `n` is at words of another speaker, and not at the motion or at
    what the speaker said before. One that cannot be read, or that names no paper made before
    this speech, is taken to be at another's."""
    pointer = read(mark)
    if pointer is None:
        return True
    *before, speech = record["speeches"][:n]
    own = [earlier["n"] for earlier in before if earlier["seat"] == speech["seat"]]
    return pointer.paper not in (MOTION, *own)


def numbers_left(said: str) -> int:
    """How many numbers like a pointer's are left among the words of a speech. Each is most
    likely a pointer written in another form, which was not taken out and not checked."""
    return len(_LIKE_A_POINTERS.findall(said))


def words_of(text: str) -> list[str]:
    """The words of a text and nothing that stands between them: no white space, no punctuation
    and no difference between capital letters and small ones."""
    return _WORD.findall(text.translate(_APOSTROPHE).casefold())


def _was_handed_out(record: dict[str, Any], paper: int, n: int) -> bool:
    if paper == MOTION:
        return True
    return paper < n and record["speeches"][paper - 1]["state"] == "delivered"


def _begins(sentence: str, words: str) -> bool:
    """Whether a sentence begins with these words, and there are enough of them to tell it by."""
    said, given = words_of(sentence), words_of(words)
    if not given or said[: len(given)] != given:
        return False
    return len(given) >= FEWEST or given == said


class Reader:
    """Takes a speech in pieces, as it arrives, and hands back its words and its marks apart.

    Each part is ("words", text) or ("mark", what stood between the brackets). Words are
    handed on as soon as they cannot belong to a mark. White space before a mark goes with
    it, unless the words after the mark would then run into the words before. Brackets that
    never close, that close on another line, or inside which another mark opens, are words.
    """

    def __init__(self) -> None:
        self._space = ""  # white space that may yet turn out to stand before a mark
        self._mark: str | None = None  # a mark so far, from its first bracket
        self._after: str | None = None  # the white space that stood before the last mark

    def take(self, text: str) -> list[tuple[str, str]]:
        parts: list[tuple[str, str]] = []
        for letter in text:
            self._one(letter, parts)
        return parts

    def close(self) -> list[tuple[str, str]]:
        """What is left when the speech has ended."""
        parts: list[tuple[str, str]] = []
        self._not_a_mark(parts)
        if self._space and self._after is None:
            _add(parts, self._space)
        self._space = ""
        return parts

    def _one(self, letter: str, parts: list[tuple[str, str]]) -> None:
        if self._mark is None:
            if letter == OPENS[0]:
                self._mark = letter
            else:
                self._word(letter, parts)
            return
        held = self._mark + letter
        if len(held) == len(OPENS) and held != OPENS or letter == "\n":
            self._not_a_mark(parts)
            self._word(letter, parts)
        elif len(held) > len(OPENS) and held.endswith(CLOSES):
            parts.append(("mark", held[len(OPENS) : -len(CLOSES)].strip()))
            self._after = max(self._space, self._after or "", key=lambda space: space.count("\n"))
            self._mark, self._space = None, ""
        elif len(held) > len(OPENS) and held.endswith(OPENS):
            self._mark = held[: -len(OPENS)]
            self._not_a_mark(parts)
            self._mark = OPENS
        else:
            self._mark = held

    def _not_a_mark(self, parts: list[tuple[str, str]]) -> None:
        held, self._mark = self._mark or "", None
        for letter in held:
            self._word(letter, parts)

    def _word(self, letter: str, parts: list[tuple[str, str]]) -> None:
        if letter.isspace():
            self._space += letter
            return
        if self._after is not None:
            before, self._after = self._after, None
            if before.count("\n") > self._space.count("\n"):
                self._space = before
            elif not self._space and (letter.isalnum() or letter in "“‘(["):
                self._space = before or " "
        _add(parts, self._space + letter)
        self._space = ""


def _add(parts: list[tuple[str, str]], text: str) -> None:
    if parts and parts[-1][0] == "words":
        parts[-1] = ("words", parts[-1][1] + text)
    else:
        parts.append(("words", text))


def show(parts: list[tuple[str, str]], typist: Typist) -> None:
    """Print the parts of a speech as they arrive: its words, and a number for each mark."""
    for kind, text in parts:
        if kind == "mark":
            typist.markers(1)
        else:
            typist.words(text)


def parts_of(text: str) -> list[tuple[str, str]]:
    """A whole speech, its words and its marks apart, in order."""
    reader = Reader()
    return reader.take(text) + reader.close()


def segments(text: str, record: dict[str, Any], n: int) -> tuple[list[dict[str, Any]], list[str]]:
    """Speech `n` as the record keeps it, each passage with the pins that follow it, and the
    marks as they were written, one to a pin and in the same order."""
    passages: list[dict[str, Any]] = [{"text": "", "pins": []}]
    marks = []
    for kind, part in parts_of(text):
        if kind == "mark":
            marks.append(part)
            passages[-1]["pins"].append(pin_for(part, record, n))
            continue
        if passages[-1]["pins"]:
            passages.append({"text": "", "pins": []})
        passages[-1]["text"] += part
    return [passage for passage in passages if passage["text"] or passage["pins"]], marks
