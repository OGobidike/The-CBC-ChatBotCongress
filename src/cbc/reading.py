"""A page as a reader sees it.

The API hands over a web page as text with marks in it: the address a link points to, stars
for bold and italics, a tag for a new line. A reader never sees those, so a passage copied out
of the page leaves them out. The first exam showed what that costs: right rulings were filed as
unsettled, because the passage under each stood on the page and was not found there.

So a copied passage is compared with the page as it reads. Every letter read keeps its place
in the page's own text, and what is kept as a passage is that text, marks and all. Three rules
keep a mark that is passed over from changing what the page says. Two numbers with a link, a star
or a note between them are never read as one number, nor two words with a note between them as
one word. A star is passed over only as one of a pair, or beside a word when there are two or
more together, or where a passage was cut and left half of a pair at its edge. And a number in
brackets is a note only when its address says so or it stands close behind a word, a full stop
or a year.
"""

import html
import re
from collections.abc import Iterator
from dataclasses import dataclass

_MOST = "{0,400}"  # letters in the words of a link, so that a stray bracket costs no time
_LABEL = rf"(?:\\.|[^\[\]\\]|\[(?:\\.|[^\[\]\\]){_MOST}\]){_MOST}"
# Only an address makes a link. Words or a year in round brackets are the page's own. What is
# matched here is never given back (*+, ++, ?+), so that a long run of spaces costs no time.
_ADDRESS = r"""
    \(\s*+(?:
        <(?:https?://|/)[^<>\n]*+>
      | (?:https?://|mailto:|\.{0,2}/|\#|\?\w|[\w/-]++\.html?\b|[\w/-]++(?:\.\w++)?\?\w++=)
        (?:[^()\s]|\([^()\s]*+\))*+
    )?+(?:\s++(?:"(?:\\.|[^"\\\n])*+"|'[^'\n]*+'))?+\s*+\)
"""
# What stands behind "![" and "]" is the address of a picture, whatever it looks like.
_PICTURE = r"""(?:
    \(\s*+(?:<[^<>\n]*+>|(?:[^()\s]|\([^()\s]*+\))*+)
        (?:\s++(?:"(?:\\.|[^"\\\n])*+"|'[^'\n]*+'))?+\s*+\)
  | \((?:[^()\n]|\([^()\n]*+\))*+\)
)"""
_WORDS = rf"(?:\\.|[^\[\]\\]|\[(?:\\.|[^\[\]\\]){_MOST}\])*+"  # that describe a picture
# The name of a note: 1, a, ii or "note 2", or "update" after a year. One that casts doubt, such as
# [disputed], is read.
_NAME = r"\d{1,3}|[a-z]|[ivxl]{2,6}|(?:note|nb|n\.)\ ?\d{1,3}|update"
# Words between two "~~" are struck out, and another two may stand straight behind them. One of the
# two may have a space on its inner side, if both stand in one part of the page and the first is not
# straight behind a word. Two with spaces, or a longer row before the words, are there for looks.
_IN_PART = r"(?:[^~\n]|~(?!~)|\n(?![^\S\n]*+\n))*+"
_UNSEEN = "[\u00ad\u200b-\u200d\u2060\ufeff]+"
_MARKS = re.compile(
    rf"""
      (?P<empty>!\[\]{_PICTURE})
    | (?P<picture>!\[{_WORDS}\]{_PICTURE})
    | (?P<link>\[(?P<label>{_LABEL})\](?P<address>{_ADDRESS}))
    | (?P<boxed>\[\[(?P<name>{_NAME})\](?P<to>{_ADDRESS})\])
    | (?P<note>\\?\[(?P<number>\d{{1,3}})\\?\](?!\d))
    | (?P<struck>(?<!~)(?:~~(?=[^\s~])(?:[^~]|~(?!~))*+(?:(?<=\S)~~|~~(?=~~[^\s~])))++
        | (?<!~)~~(?=[^\s~]){_IN_PART}~~(?![~\d])
        | (?<!\S)~~(?=\s){_IN_PART}(?<=\S)~~
        | <(?P<tag>del|s|strike)(?:\s[^<>]*+)?>(?:[^<]|<(?!/?(?P=tag)[\s>]))*+</(?P=tag)>)
    | (?P<stars>(?<!\*)\*{{1,3}}(?!\*))
    | (?P<lines>(?<!_)_{{1,3}}(?!_))
    | (?P<newline><br\ ?/?>)
    | (?P<code>&(?:\#\d{{1,7}}|\#x[0-9a-f]{{1,6}}|[a-z][a-z0-9]{{1,9}});)
      # What opens a line of a quotation, or a heading.
    | (?P<opening>^[ \t]*(?:>(?=[\s>])[ \t]?|\#{{1,6}}[ \t]+)+)
    | (?P<unseen>{_UNSEEN})
    | \\(?P<escaped>[!-/:-@\[-`{{-~])
    """,
    re.VERBOSE | re.MULTILINE | re.IGNORECASE,
)
_NOTE = re.compile(rf"\[({_NAME})\]|\d{{1,3}}", re.IGNORECASE)
# The address of a note, such as #cite_note-1 or #fn5.
_TO_NOTE = re.compile(r"\#[\w.:-]*?(?:note|fn|ftn|edn|cite|(?<![a-z])ref)", re.IGNORECASE)
# What any other note stands close behind: a word, the end of a sentence or a quotation, a year
# or a number in thousands. Anywhere else a number in brackets is the page's own.
_NOTED = re.compile(r"(?:[^\W\d_]|[.,;:!?)\]%\u2019\u201d]|[^\s(\[:][\"']|[\d,]\d{3})\Z")
# Half of a pair of stars or lines, left at the edge of a passage by the cut. One alone with a
# space on both sides is never half of a pair, and beside a number they may mean something, as in
# "2 ** 3", so those stay.
_EDGE = re.compile(r"\A\s*[*_]{2,3}(?=\s(?!\s*\d))|(?<=\s)(?<!\d\s)[*_]{2,3}\s*\Z")
# The second half of a link whose first half was cut off: "ublic](/wiki/Republic)".
_HALF_LINK = re.compile(rf"{_LABEL}\]{_ADDRESS}", re.VERBOSE | re.IGNORECASE)
_NEW_PART = re.compile(r"\n[ \t]*\n")
_PRINTED = {"picture": "[picture]", "struck": "[struck out]", "newline": " "}


@dataclass(frozen=True)
class Reading:
    """The words a reader sees, and where each letter of them stands in the page's own text."""

    text: str
    places: list[tuple[int, int]]

    def place(self, start: int, end: int) -> tuple[int, int]:
        """Where the letters from `start` to `end` stand in the page's own text."""
        return self.places[start][0], self.places[end - 1][1]


def read(text: str, *, notes: bool = False, part: bool = False) -> Reading:
    """A page's text as a reader sees it, with the numbers of its notes or without. `part` says
    that the text was cut out of a page, so that one mark of a pair may be missing."""
    letters: list[str] = []
    places: list[tuple[int, int]] = []
    passed = ""  # what was passed over since the last letter: a "note", or an "end" of a link

    def followed(at: int) -> bool:
        """Whether a digit stands right behind the letter at this place."""
        return text[at + 1 : at + 2].isdigit()

    def see(seen: str, spans: list[tuple[int, int]]) -> None:
        nonlocal passed
        if not seen:
            return
        if passed == "note" and seen[0] in ",.;:!?)" and not followed(spans[0][0]):
            # The space before a note went with it: "in Greek [1], and" reads "in Greek, and".
            while places and text[slice(*places[-1])].isspace():
                letters.pop()
                places.pop()
        if passed and letters:
            last, first, at = letters[-1], seen[0], spans[0][0]
            on = passed == "note" and re.match(r"[.,:/]\d", text[at : at + 2])
            if last.isdigit() and (first.isdigit() or on):
                # Two numbers are not one. What is put between them stands on no page.
                letters.append(" " if part else "_")
                places.append(spans[0])
            elif passed == "note" and first.isalnum() and not last.isspace():
                letters.append(" ")
                places.append(spans[0])
        passed = ""
        letters.extend(seen)
        places.extend(spans)

    marks = list(_marks(text, 0, len(text)))
    unpaired = {}
    for kind in ("stars", "lines"):
        runs = [(start, end) for found, _, start, end in marks if found == kind]
        unpaired |= _unpaired(text, kind, runs, part)
    begun: list[int] = []  # for each link that is open, how many letters were read before it
    at = 0
    for kind, mark, start, end in marks:
        see(text[at:start], [(place, place + 1) for place in range(at, start)])
        at = end
        seen = _PRINTED.get(kind, "")
        if kind == "link":
            begun.append(len(places))
            passed = passed or "end"
        elif kind == "end":
            first = begun.pop()
            if len(places) > first:  # so that a passage takes in a link whole
                places[first] = (mark.start(), places[first][1])
                places[-1] = (places[-1][0], mark.end())
            passed = passed or "end"
        elif kind == "empty":
            passed = "note"
        elif kind == "note":
            is_note = _is_note(mark, "".join(letters[-5:]))
            name = mark["note"] or mark["name"] or mark["label"]
            if is_note and not notes:
                passed = "note"
            elif name.isdigit() and not is_note and not mark["name"]:  # a link like any other
                passed = passed or "end"
                see(name, [(start, end)] * len(name))
                passed = "end"
            else:
                seen = "[" + re.sub(r"[\\\[\]]", "", name) + "]"
        elif kind in ("stars", "lines"):
            seen = mark[kind][: unpaired.get(start, 0)]
        elif kind == "code":
            seen = re.sub(_UNSEEN, "", html.unescape(mark["code"]))
        elif kind == "opening" and _more_than(text, start, end):
            seen = text[start:end]
        elif kind == "escaped":
            seen = mark["escaped"]
        see(seen, [(start, end)] * len(seen))
    see(text[at:], [(place, place + 1) for place in range(at, len(text))])
    return Reading("".join(letters), places)


def _more_than(text: str, start: int, end: int) -> bool:
    """Whether "> " may say that something is more than the number after it. It opens a line of
    a quotation when the line before it, or the line after it, is one too."""
    if ">" not in text[start:end] or not text[end : end + 1].isdigit():
        return False
    before = text.rfind("\n", 0, max(0, start - 1)) + 1
    after = text.find("\n", end) + 1
    beside = [text[before:start]] + ([text[after : after + 9]] if after else [])
    return not any(line.lstrip(" \t").startswith(">") for line in beside)


def _marks(text: str, start: int, end: int) -> Iterator[tuple[str, re.Match[str], int, int]]:
    """Every mark in a text, in order: its kind, its match and where it stands. A link has two
    ends, with the marks in its words between them. One whose words may be a note is a note."""
    for mark in _MARKS.finditer(text, start, end):
        kind = mark.lastgroup or ""
        if kind == "boxed":
            yield "note", mark, *mark.span()
        elif kind != "link":
            yield kind, mark, *mark.span()
        elif _may_be_note(mark):
            yield "note", mark, *mark.span()
        else:
            yield "link", mark, mark.start(), mark.start("label")
            yield from _marks(text, *mark.span("label"))
            yield "end", mark, mark.end("label"), mark.end()


def _may_be_note(link: re.Match[str]) -> bool:
    words = _NOTE.fullmatch(link["label"].replace("\\", ""))
    before = link.string[max(0, link.start() - 1) : link.start()]
    if not words or words[1]:
        return bool(words)
    # A bare number is a note only close behind something, and with the address of one: a note's
    # or a place with the same number, such as #B12. After a colon that may be a verse.
    same = re.search(rf"\#[\w.:-]*?(?<!\d)0*{words[0]}(?!\w)", link["address"])
    return bool(before.strip() and (_TO_NOTE.search(link["address"]) or (same and before != ":")))


def _is_note(mark: re.Match[str], last: str) -> bool:
    """Whether a mark in the form of a note is one, with these letters read before it."""
    if _TO_NOTE.search(mark["address"] or mark["to"] or ""):
        return True
    if mark["number"] and re.fullmatch(r"[^\d,]?\d{4}", last):
        # A year in the old style, such as 1648[9] or 1609[10], is one the page gives twice.
        return not str(int(last[-4:]) + 1).endswith(mark["number"])
    return bool(_NOTED.search(last))


def _unpaired(text: str, kind: str, runs: list[tuple[int, int]], part: bool) -> dict[int, int]:
    """The stars, or the underscores, that a reader sees: where they stand and how many. The
    others are marks for bold or italics. They stand in pairs, the first before a word and the
    second after one, in one part of the page."""
    left: dict[int, int] = {}  # how many at each place are not one of a pair
    waiting: list[int] = []  # the places that wait for their second
    at = 0
    for start, end in runs:
        if _NEW_PART.search(text, at, start):
            waiting = []
        at = end
        left[start] = end - start
        opens, closes = _sides(text, kind, start, end, bool(waiting))
        while closes and waiting and left[start]:
            both = min(left[start], left[waiting[-1]])
            left[start] -= both
            left[waiting[-1]] -= both
            if not left[waiting[-1]]:
                waiting.pop()
        if opens and left[start]:
            waiting.append(start)
    return {
        start: left[start]
        for start, end in runs
        if left[start] and _printed(text, kind, start, end, part)
    }


def _around(text: str, start: int, end: int) -> tuple[str, str]:
    return text[start - 1 : start] if start else "", text[end : end + 1]


def _sides(text: str, kind: str, start: int, end: int, waiting: bool) -> tuple[bool, bool]:
    """Whether stars or underscores can be the first of a pair, and whether the second. The
    rules are those of Markdown, and one more: some pages end bold after a space ("**Note: **")."""
    before, after = _around(text, start, end)
    if before.isdigit() and after.isdigit():
        return False, False
    before_word = bool(after.strip()) and (after.isalnum() or not before.isalnum())
    after_word = bool(before.strip()) and (before.isalnum() or not after.isalnum())
    if kind == "lines":  # an underscore inside a name is part of it
        inside = before.isalnum() and after.isalnum()
        return before_word and not inside, after_word and not inside
    late = waiting and end - start > 1 and not before.strip() and after.isalpha()
    return before_word and not late, after_word or late


def _printed(text: str, kind: str, start: int, end: int, part: bool) -> bool:
    """Whether a reader sees stars or underscores that are not one of a pair. Two or more beside
    a word are bold that a page left open. After a number they may mean something."""
    before, after = _around(text, start, end)
    alone = not before.strip() and not after.strip()
    inside = kind == "lines" and before.isalnum() and after.isalnum()
    numbered = text[max(0, start - 2) : start].rstrip()[-1:].isdigit()
    if part and end - start > 1:  # the other two of the pair were cut off
        return alone or inside
    return alone or inside or numbered or (end - start == 1 and not part)


def words_of(passage: str, *, notes: bool = False) -> str:
    """A passage as a reader sees it. One that begins or ends inside a link holds only half of
    it, so the other half is put back first. At its end that is done where it makes the passage
    read shorter. But a number after a bracket may be the page's own, so nothing is put back
    there."""
    passage = _EDGE.sub("", passage)
    ends = ("",) if re.search(r"\[\d[^\]]*\Z", passage) else ("", "](/)")
    begin = "[" if _HALF_LINK.match(passage) else ""
    whole = (begin + passage + end for end in ends)
    return min((read(each, notes=notes, part=True).text for each in whole), key=len)
