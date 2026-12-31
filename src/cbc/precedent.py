"""The Book of Precedent: one short file for every ruling, and what later rulings did to it.

A ruling file says which speaker a judge named, three times over. The Book keeps what that
means for the question: whether the best argued case was the one for the motion or the one
against it. It never says that a motion is true or false, because the judge never does.

A ruling that names the same speaker, on the same side, all three times binds: it stands on
its question until the house overturns it. A later sitting on that question is handed it, and
plain code works out from the later ruling whether the house followed it or overturned it.
The judge is never told of the Book. If it were, its agreeing with the Book would show nothing.

Every case is a file, case-001.json and on, that is only ever added to. Its first version
holds the entry. Each version after that notes one change, and carries the SHA-256 of the
version before it. Nothing in the Book is written by hand, and nothing in it comes from the day
it was written: every entry can be built again from its ruling file and its record, and every
change from the entries. The same rulings, entered in the same order, give the same files.
"""

import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Any

from cbc import chair, chamber, judge, ruling, seats
from cbc.flow import flow
from cbc.printer import on_one_line
from cbc.record import FORMAT_WITH_BOOK, SIDES, verify
from cbc.sentences import split

FORMAT = "cbc-precedent/1"
FOLDER = "book"
PLAN = "docs/book-plan.md"
INSTRUCTIONS = "the words put to the speakers"

# The plan by SHA-256, and every fixed word a speaker is sent because of the Book. They may
# change until the first live ruling enters the Book.
FROZEN = {
    PLAN: "7a437ec66de74ac10f171abce57953a16222f8824a38a079350d91452a7f44be",
    INSTRUCTIONS: "c972c68830bdbf5c9eb9556db11ac4563bcca1158a908673512b1f4764848c55",
}

# What a ruling did when it entered the Book.
FIRST = "first"  # the first ruling to settle its question
FOLLOWS = "follows"  # it had the standing ruling on the table, and went the same way
OVERTURNS = "overturns"  # it had the standing ruling on the table, and went the other way
WITHOUT = "made without it"  # it settled the question with the standing ruling not on the table
NOTHING = "settles nothing"
KINDS = (FIRST, FOLLOWS, OVERTURNS, WITHOUT, NOTHING)
# How a person can say which question a motion asks.
TOLD = ("same", "reversed", "apart")
# What happened to a case after it entered, by what the later ruling did.
CHANGES = {FOLLOWS: "followed", OVERTURNS: "overturned"}

# A motion that shares this many words with one in the Book may be the same question.
SHARED_WORDS = 2
# Words that say nothing of what a motion is about.
COMMON = frozenset(
    "a all an and any are as at be been believe believes but by can cannot do does for from had "
    "has have he her his house how if in is it its least less many may might more most much must "
    "no not of on one ones or our over rather she should so some than that the their they this to "
    "us we what when which who will with would you your".split()
)

# The docket's motions, each with the words it comes back in: in other words, and the other way
# round, which is its denial, so that a ruling against the one is a ruling for the other. They are
# fixed in the plan, which says when they were written, and a test compares the two.
REWORDED = (
    (
        "This house believes a good question teaches more than a good answer.",
        "This house would learn more from being asked well than from being told well.",
        "This house believes a good question teaches no more than a good answer.",
    ),
    (
        "This house believes a story can teach what an argument cannot.",
        "This house holds that some truths reach us through tales and never through reasoning.",
        "This house believes an argument can teach whatever a story can.",
    ),
    (
        "This house believes the student owes more to the critic than to the admirer.",
        "This house believes learners should thank those who find their faults before those who "
        "praise them.",
        "This house believes the student owes no more to the critic than to the admirer.",
    ),
    (
        "This house would rather be remembered for one great work than for many good ones.",
        "This house would choose a single masterpiece over a lifetime of solid pieces as its "
        "legacy.",
        "This house would not rather be remembered for one great work than for many good ones.",
    ),
    (
        "This house believes the rules of a game matter more than its players.",
        "This house believes how a contest is set up counts for more than who takes part in it.",
        "This house believes the rules of a game matter no more than its players.",
    ),
    (
        "This house believes a map should be trusted over a guide.",
        "This house would follow a chart before it would follow someone who knows the way.",
        "This house denies that a map should be trusted over a guide.",
    ),
)

# The past ruling as a speaker reads it, a paragraph to an item. No speaker is named in it, and
# no seat: today's judge sees today's seats by letter, and must not learn who was named before.
# Nor does it say how often the house has followed the ruling, which would weigh more on every
# later sitting than on the one before it.
_PAPER = (
    "The motion before the house that day was: {motion}",
    "The judge found that the best argued case was the one {side} that motion.",
    "The judge was shown a letter in place of each speaker's name. It named the same speaker "
    "again when the letters were changed round, and again when it was asked once more. {margins}",
)
_MARGINS = {
    "one": "The margin was {margins} each time.",
    "more": "The margins were {margins}.",
}
_REASON = {
    "given": "The judge's deciding reason was this, with the side each speaker argued that day in "
    "place of their letter: {reason}",
    "left out": "The judge's deciding reason is left out here, because {why}.",
}
# Why a reason is left out.
MAY_NAME_A_SPEAKER = "a name or a lone letter in it may point to a speaker"
NOTHING_TO_PRINT = "there is nothing in it that can be printed"
_TODAY = {
    "same words": "Today's motion is the same motion, so the ruling stands {side} it.",
    "other words": "Today's motion asks the same question in other words, so the ruling stands "
    "{side} it.",
    "turned round": "Today's motion puts the same question the other way round, so the ruling "
    "stands {side} it.",
}
_LABELS = {"for": "supporter", "against": "opponent", "neither": "undecided speaker"}
_ORDINALS = ("first", "second", "third")


def instructions() -> list[list[Any]]:
    """Every fixed text a speaker is sent because a past ruling is on the table, each named."""
    return [
        ["the words before the documents", chamber._ON_THE_TABLE_WITH_RULING],
        ["the past ruling's title", chamber._RULING_TITLE],
        ["the past ruling's context", chamber._RULING_CONTEXT],
        ["what the Chair adds", chair._ON_THE_RULING],
        ["what the charter adds", seats._WITH_RULING],
        ["the past ruling's words", [list(_PAPER), _MARGINS, _REASON]],
        ["why a reason is left out", [MAY_NAME_A_SPEAKER, NOTHING_TO_PRINT]],
        ["how it stands to today's motion", _TODAY],
        ["the names given to seats", [_LABELS, list(_ORDINALS)]],
    ]


def words_sha256() -> str:
    """The checksum of the fixed words as they are now. A record keeps it, so a paper is only
    ever compared with one written in the same words."""
    return judge.sha256(_canonical(instructions()))


def words_have_changed() -> bool:
    """Whether the fixed words the speakers are sent are no longer the frozen ones."""
    return words_sha256() != FROZEN[INSTRUCTIONS]


def plan_has_changed(plan: bytes) -> bool:
    return judge.sha256(plan) != FROZEN[PLAN]


def _canonical(value: Any) -> bytes:
    """JSON with its keys sorted, no spaces and no escapes, as every checksum here is taken."""
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return text.encode("utf-8")


# --- The words of a motion ------------------------------------------------------------------


_STRAIGHT = str.maketrans("‘’“”‐‑–—", "''\"\"----")


def _plain(motion: str) -> str:
    """A motion as it is compared: letter case, spacing, the shape of its quotation marks and
    dashes, and the stop at its end apart. Any other sign counts: C++ is not C#."""
    text = unicodedata.normalize("NFC", motion).translate(_STRAIGHT).casefold()
    return " ".join(text.split()).rstrip(" .!")


def same_words(one: str, other: str) -> bool:
    """Whether two motions are the same, word for word and sign for sign (_plain)."""
    return _plain(one) == _plain(other)


def _words(text: str) -> list[str]:
    """The words of a text: runs of letters, marks and numbers, with an apostrophe inside."""
    kept = (
        letter if letter == "'" or unicodedata.category(letter)[0] in "LMN" else " "
        for letter in _plain(text)
    )
    return [word for word in (run.strip("'") for run in "".join(kept).split()) if word]


def _stem(word: str) -> str:
    """A word with a common ending off, so that "teaches" meets "teach". A rough cut."""
    for ending, instead in (("ies", "y"), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
        if word.endswith(ending) and len(word) - len(ending) >= 4 - len(instead):
            return word[: -len(ending)] + instead
    return word


def _stems(motion: str) -> dict[str, str]:
    """The words a motion is about, by stem. A motion of common words only ("less is more") is
    about all of them."""
    words = _words(motion)
    return {_stem(word): word for word in words if word not in COMMON} or {
        _stem(word): word for word in words
    }


def touching(cases: list[dict[str, Any]], motion: str) -> list[dict[str, Any]]:
    """The questions a motion may be asking in other words: for each, the case that shares the
    most words with it, and which words. SHARED_WORDS or more must be shared, and one is enough
    when either motion has no more than SHARED_WORDS to share. The most shared comes first.

    It looks at words and not at meaning, so it can miss an old question, and it can stop at a
    new one. A person says which it is."""
    asked = _stems(motion)
    best: dict[str, dict[str, Any]] = {}
    for case in cases:
        entry = entry_of(case)
        about = _stems(entry["motion"])
        shared = sorted(asked[stem] for stem in asked.keys() & about.keys())
        needed = SHARED_WORDS if min(len(asked), len(about)) > SHARED_WORDS else 1
        held = best.get(entry["question"])
        if len(shared) >= needed and (held is None or len(shared) > len(held["shared"])):
            found = {"case": case["case"], "motion": entry["motion"], "shared": shared}
            best[entry["question"]] = found
    return sorted(best.values(), key=lambda found: (-len(found["shared"]), found["case"]))


# --- What one ruling settles ----------------------------------------------------------------


def _three(sheet: dict[str, Any]) -> list[dict[str, str] | None]:
    """The speaker each of the three rulings named, that speaker's side, and the margin."""
    sides = [ruling.opened(made) for made in sheet["rulings"]]
    return [
        side
        and {
            "speaker": side["winner"],
            "side": side["seats"][side["winner"]]["stance"],
            "margin": side["margin"],
        }
        for side in sides
    ]


def settles_nothing(sheet: dict[str, Any]) -> str | None:
    """Why a ruling file settles nothing, or None when it binds. The tests, in order: both
    pairs of rulings can be compared, the named speaker survived the swap and held under the
    same key, the judge read that speaker's side one way throughout, and it was a side."""
    swap, same_key = ruling.compare(sheet, ruling.SWAP), ruling.compare(sheet, ruling.SAME_KEY)
    for found in (swap, same_key):
        if not found["comparable"]:
            return found["why"]
    if not swap["same_winner"]:
        return "the named speaker did not survive the swap"
    if not same_key["same_winner"]:
        return "the named speaker did not hold under the same key"
    sides = [named["side"] for named in _three(sheet)]
    if len(set(sides)) > 1:
        return f"the judge read the named speaker's side as {', then '.join(sides)}"
    if sides[0] not in SIDES:
        return "the named speaker argued neither side"
    return None


# A seat as a judge writes it: "Seat A", "Seats A and C", "Seat **B**", "the Seat C speaker".
_LETTER = r"(?:[*_]{1,3}[ABC][*_]{1,3}|[ABC])(?![A-Za-z0-9])"
_AND = r"(?:, and |, or |, | and | or | & |/)(?:(?i:seat|speaker)[\s-]+)?"
_A_SEAT = re.compile(
    r"(?<![A-Za-z0-9])(?:(?i:the)\s+)?(?i:seats?|speakers?)[\s-]+"
    rf"{_LETTER}(?:{_AND}{_LETTER})*(?:\s+speakers?\b)?"
)
_ROUND_THE_LETTERS = re.compile(r"^(?i:the)\s+|(?i:seats?|speakers?)[\s-]+|\s+speakers?$|[*_]")
# A letter that may still be a seat: a capital A, B or C that stands alone, a small one after
# "seat" or "speaker", or a small one that begins a list after "seats" or "speakers". It may be a
# grade, a vitamin or the article too, and plain code does not guess.
_MAY_BE_A_SEAT = re.compile(
    r"(?<![^\W_])[ABC](?![^\W_])|\b(?i:seat|speaker)[\s-]+[*_]*[abc](?![^\W_])"
    r"|\b(?i:seats|speakers)[\s-]+[*_]*[abc][*_]*\s*(?:[,&/]|(?:and|or)\b)"
)
_OPENS_A_SENTENCE = re.compile(r"(?:^|[.!?:][\"'”’)\]]*\s+)[\"'“‘(\[]*$")


def without_seats(text: str, side: dict[str, Any], key: dict[str, str]) -> str | None:
    """The judge's own words, with every seat it names replaced by the side argued there. None
    when a speaker's name is in them, or a letter is left that may be a seat. Plain code cannot
    tell seat B from vitamin B, nor seat A from the article that opens a sentence, and guessing
    would either point today's judge at a seat or change what the judge said."""
    if judge.hide_names(text, key)[1]:
        return None
    names = sorted(side["seats"])
    labels = {}
    for letter, name in key.items():
        stance = side["seats"][name]["stance"]
        alike = [other for other in names if side["seats"][other]["stance"] == stance]
        ordinal = f"{_ORDINALS[alike.index(name)]} " if len(alike) > 1 else ""
        labels[letter] = f"the {ordinal}{_LABELS[stance]}"

    def named(found: re.Match[str]) -> str:
        letters = _ROUND_THE_LETTERS.sub("", found.group(0))
        said = re.sub(r"\b[ABC]\b", lambda one: labels[one.group(0)], letters)
        opens = _OPENS_A_SENTENCE.search(found.string[: found.start()])
        return said[0].upper() + said[1:] if opens else said

    said = _A_SEAT.sub(named, text)
    return None if _MAY_BE_A_SEAT.search(said) else said


# --- A case, and the versions of its file ---------------------------------------------------


def case_name(number: int) -> str:
    return f"case-{number:03d}"


def entry_of(case: dict[str, Any]) -> dict[str, Any]:
    return case["versions"][0]["entry"]


def version_sha256(version: dict[str, Any]) -> str:
    return judge.sha256(_canonical(version))


def _other(side: str) -> str:
    return SIDES[1 - SIDES.index(side)]


def _side_on_question(entry: dict[str, Any]) -> str | None:
    """The side a case took on its question's first motion, whichever way round its own was."""
    if entry["holds"] is None:
        return None
    return _other(entry["holds"]) if entry["turned"] else entry["holds"]


def _had(entry: dict[str, Any], case: str) -> bool:
    """Whether a case's speakers were handed the past ruling `case`."""
    table = entry["table"]
    return table is not None and table["handed"] and table["case"] == case


def reckon(cases: list[dict[str, Any]]) -> dict[str, Any]:
    """What the entries alone give, in the order they entered: how each case stood when it
    entered ("standing"), what happened to it afterwards ("history"), and the case that stands
    on each question now ("stands").

    A ruling that settles nothing changes nothing. The first to settle a question stands on it.
    A later one that had the standing ruling on its table follows it or overturns it. One that
    settled the question without it does neither: the house cannot overturn what it was not
    shown."""
    standing: dict[str, dict[str, Any]] = {}
    history: dict[str, list[tuple[str, str]]] = {case["case"]: [] for case in cases}
    stands: dict[str, str] = {}
    sides: dict[str, str] = {}
    for case in cases:
        name, entry = case["case"], entry_of(case)
        question, side = entry["question"], _side_on_question(entry)
        old = stands.get(question)
        if side is None:
            standing[name] = {"kind": NOTHING, "case": old, "same_way": None}
            continue
        sides[name] = side
        if old is None:
            standing[name] = {"kind": FIRST, "case": None, "same_way": None}
            stands[question] = name
            continue
        same_way = side == sides[old]
        kind = WITHOUT if not _had(entry, old) else FOLLOWS if same_way else OVERTURNS
        standing[name] = {"kind": kind, "case": old, "same_way": same_way}
        if kind in CHANGES:
            history[old].append((CHANGES[kind], name))
        if kind == OVERTURNS:
            stands[question] = name
    return {"standing": standing, "history": history, "stands": stands}


def _find(cases: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    return next((case for case in cases if case["case"] == name), None)


def _way(old: dict[str, Any], motion: str, turned: bool) -> str:
    """How a motion puts an old case's question: in the same words, other words or turned."""
    if old["turned"] != turned:
        return "turned round"
    return "same words" if same_words(old["motion"], motion) else "other words"


def margins(entry: dict[str, Any]) -> str:
    """The margins of a case's three rulings: one word when they agree, and each when not."""
    named = [one["margin"] for one in entry["rulings"]]
    return named[0] if len(set(named)) == 1 else ", then ".join(named)


def paper(case: dict[str, Any], version: int, motion: str, turned: bool) -> dict[str, Any]:
    """A case as the speakers of a later sitting are handed it, at one of its versions. `motion`
    is today's, and `turned` says whether it puts the question the other way round from the
    question's first motion."""
    entry = entry_of(case)
    way = _way(entry, motion, turned)
    stands = _other(entry["holds"]) if way == "turned round" else entry["holds"]
    how_far = margins(entry)
    parts = [
        part.format(
            motion=on_one_line(entry["motion"]),
            side=entry["holds"],
            margins=_MARGINS["more" if ", then " in how_far else "one"].format(margins=how_far),
        )
        for part in _PAPER
    ]
    if entry["reason"] is None:
        parts.append(_REASON["left out"].format(why=entry["reason_left_out"]))
    else:
        parts.append(_REASON["given"].format(reason=entry["reason"]))
    parts.append(_TODAY[way].format(side=stands))
    text = "\n\n".join(parts)
    return {
        "case": case["case"],
        "version": version,
        "sha256": version_sha256(case["versions"][version - 1]),
        "stands": stands,
        "text": text,
        "sentences": split(text),
    }


# --- Before a sitting -----------------------------------------------------------------------


def known(cases: list[dict[str, Any]], motion: str) -> tuple[str, bool] | None:
    """The question a motion asks, and whether it asks it the other way round from the
    question's first motion, when plain code can tell: a case has this motion word for word, or
    the plan lists the two as one question (REWORDED). None when it cannot."""
    for case in cases:
        entry = entry_of(case)
        if same_words(entry["motion"], motion):
            return entry["question"], entry["turned"]
    for case in cases:
        entry = entry_of(case)
        for row in REWORDED:
            asked = _place(row, motion)
            held = _place(row, entry["motion"])
            if asked is not None and held is not None:
                return entry["question"], entry["turned"] != ((asked == 2) != (held == 2))
    return None


def _place(row: tuple[str, ...], motion: str) -> int | None:
    """Which wording of a docket motion this is: 0 its own, 1 other words, 2 turned round."""
    return next((n for n, words in enumerate(row) if same_words(words, motion)), None)


def case_named(cases: list[dict[str, Any]], given: str) -> dict[str, Any]:
    """The case a person names: case-001, 001 or 1. Raises ValueError if there is none."""
    number = re.fullmatch(r"(?:case-)?0*([1-9][0-9]*)", given.strip())
    case = _find(cases, case_name(int(number.group(1)))) if number else None
    if case is None:
        raise ValueError(f"The Book holds no case {on_one_line(given)}.")
    return case


def before_a_sitting(
    cases: list[dict[str, Any]],
    motion: str,
    *,
    same: str | None = None,
    other_way: str | None = None,
    apart: bool = False,
    unseen: bool = False,
) -> dict[str, Any] | None:
    """What the Book holds on a motion, as the part "book" of a record, or None when it holds
    nothing on it.

    A motion the Book holds word for word, or one the plan lists in other words, is found here
    (known). Any other has to be named, with `same` or `other_way`. A motion that only shares
    words with one in the Book raises ValueError, before anything is spent, unless `apart` says
    that it is another question. The record then keeps what the person said ("told"), because
    nothing but their word says it."""
    found = known(cases, motion)
    told = None
    if found is not None and apart:
        raise ValueError(
            f"The Book knows this motion as the question of {found[0]}, so it cannot be set "
            "apart. To keep the past ruling from the speakers, use --unseen."
        )
    given = same if same is not None else other_way
    if given is not None:
        case = case_named(cases, given)
        entry = entry_of(case)
        question, turned = entry["question"], entry["turned"] != (other_way is not None)
        if found is not None and found != (question, turned):
            raise ValueError(
                f"The Book knows this motion as the question of {found[0]}, and that does not "
                "agree with what you said of it. Leave --same and --reversed out."
            )
        if found is None:
            told = {"flag": "same" if other_way is None else "reversed", "of": case["case"]}
    elif found is not None:
        question, turned = found
    else:
        near = touching(cases, motion)
        if near and not apart:
            raise ValueError(_which_question(near))
        if near:
            told = {"flag": "apart", "of": near[0]["case"]}
        question, turned = None, False
    standing = reckon(cases)["stands"].get(question)
    if unseen and standing is None:
        raise ValueError(
            "No ruling in the Book stands on this motion, so there is none to keep from the "
            "speakers. Leave --unseen out."
        )
    if question is None and told is None:
        return None
    past = None
    if standing is not None:
        case = _find(cases, standing)
        past = paper(case, len(case["versions"]), motion, turned)
    return {
        "question": question,
        # What the question was first asked as: a Book built again could give the name to another.
        "first_motion": None if question is None else entry_of(_find(cases, question))["motion"],
        "turned": turned,
        "told": told,
        "handed": past is not None and not unseen,
        "ruling": past,
        "words": words_sha256(),
    }


def _which_question(near: list[dict[str, Any]]) -> str:
    listed = "\n".join(
        f"  {found['case']}: {on_one_line(found['motion'])} (shares: {', '.join(found['shared'])})"
        for found in near
    )
    first = near[0]["case"]
    return (
        "The Book may hold this question already, in other words:\n"
        f"{listed}\n"
        "Nothing was sent or spent. Say which it is, and run the command again with one of "
        "these:\n"
        f"  --same {first}, if your motion asks the same question the same way round\n"
        f"  --reversed {first}, if it denies that motion, so that one is true exactly when the "
        "other is false\n"
        "  --apart, if it asks another question"
    )


# --- Entering a ruling ----------------------------------------------------------------------


def characters(record: dict[str, Any]) -> dict[str, str]:
    """The checksum of the character file each speaker of a sitting was given. Raises ValueError
    when a record does not name one, which only a record changed by hand can do."""
    try:
        return {seat["name"]: seat["persona_sha256"] for seat in record["seats"]}
    except (KeyError, TypeError) as error:
        raise ValueError("its record does not name each speaker's character file") from error


def leaves_out(record: dict[str, Any]) -> str | None:
    """What a case keeps of a sitting and this record does not give, in plain words, or None.
    `verify` checks the speeches and asks for none of it. Every record is written with it, so
    only one changed by hand can leave it out."""
    settings = record.get("settings")
    if not isinstance(settings, dict) or not settings.get("model"):
        return "its record does not name the model and settings it was held with"
    if not record.get("started"):
        return "its record does not say when it was held"
    try:
        characters(record)
    except ValueError as error:
        return str(error)
    return None


def new_entry(
    cases: list[dict[str, Any]],
    sheet: dict[str, Any],
    ruling_name: str,
    ruling_bytes: bytes,
    record_bytes: bytes,
) -> dict[str, Any]:
    """The entry a ruling file and its record give, on top of the cases already there. Raises
    ValueError, in plain words, when they give none."""
    record = json.loads(record_bytes)
    found = ruling.faults(sheet, record_bytes) or verify(record)
    if found:
        raise ValueError(f"it does not hold: {found[0]}")
    missing = leaves_out(record)
    if missing:
        raise ValueError(missing)
    if ruling.is_unfinished(sheet):
        raise ValueError("it is unfinished")
    name = case_name(len(cases) + 1)
    question, turned, table = _where_it_belongs(cases, record, name)
    why_not = settles_nothing(sheet)
    three = _three(sheet)
    reason = left_out = None
    if why_not is None:
        first = ruling.opened(sheet["rulings"][0])
        said = without_seats(first["deciding_reason"], first, sheet["rulings"][0]["key"])
        reason = on_one_line(said or "") or None
        if reason is None:
            left_out = MAY_NAME_A_SPEAKER if said is None else NOTHING_TO_PRINT
    entry = {
        "motion": record["motion"],
        "question": question,
        "turned": turned,
        "holds": None if why_not else three[0]["side"],
        "settles_nothing_because": why_not,
        "reason": reason,
        "reason_left_out": left_out,
        "rulings": three,
        "told": record["book"]["told"] if "book" in record else None,
        "table": table,
        "judged": sheet["judged"],
        "provenance": sheet["provenance"],
        "judge": {
            "model": sheet["judge"]["model"],
            "effort": sheet["judge"]["effort"],
            "seed": sheet["seed_source"],
        },
        "held_with": record["settings"],
        "characters": characters(record),
        "sitting": sheet["sitting"],
        "record": {part: sheet["record"][part] for part in ("file", "sha256", "speakers")},
        "ruling": {"file": ruling_name, "sha256": judge.sha256(ruling_bytes)},
    }
    on_top = [*cases, {"case": name, "versions": [{"entry": entry}]}]
    return entry | {"standing": reckon(on_top)["standing"][name]}


def _where_it_belongs(
    cases: list[dict[str, Any]], record: dict[str, Any], name: str
) -> tuple[str, bool, dict[str, Any] | None]:
    """The question a sitting was held on, whether it was turned round, and what past ruling
    its record says was there for its speakers. A record that names no question of the Book is
    on an old one only if plain code knows its motion (known).

    A past ruling is compared with the Book's own, word for word, when its record was written in
    the fixed words of today. One written in other words is known by its case, its version and
    their checksum."""
    if record["format"] != FORMAT_WITH_BOOK or record["book"]["question"] is None:
        return *(known(cases, record["motion"]) or (name, False)), None
    book = record["book"]
    question, past = _find(cases, book["question"]), book["ruling"]
    if question is None or entry_of(question)["question"] != book["question"]:
        raise ValueError(f"its record was held on {book['question']}, no question of this Book")
    if entry_of(question)["motion"] != book["first_motion"]:
        raise ValueError(
            f"its record was held on another question than {book['question']} asks in this Book"
        )
    if past is None:
        return book["question"], book["turned"], None
    case = _find(cases, past["case"])
    if (
        case is None
        or entry_of(case)["question"] != book["question"]
        or entry_of(case)["holds"] is None
        or past["version"] > len(case["versions"])
        or not _same_paper(past, case, record["motion"], book)
    ):
        raise ValueError(f"the past ruling in its record is not {past['case']} as this Book has it")
    table = {part: past[part] for part in ("case", "version", "sha256")} | {"words": book["words"]}
    # Whose speeches read a sentence of it back, and how many of them did. None if not handed.
    read_back = flow(record)["past_ruling"]
    return book["question"], book["turned"], table | {"handed": book["handed"], "by": read_back}


def _same_paper(
    past: dict[str, Any], case: dict[str, Any], motion: str, book: dict[str, Any]
) -> bool:
    """Whether the past ruling in a record is this case at that version."""
    now = paper(case, past["version"], motion, book["turned"])
    if book["words"] == words_sha256():
        return past == now
    return all(past[part] == now[part] for part in ("version", "sha256", "stands"))


def new_case(number: int, entry: dict[str, Any]) -> dict[str, Any]:
    """A case with its first version. A version is dated by the ruling that made it, and not by
    the day it was written, so that the same rulings always give the same files."""
    dated = entry["judged"]
    first = {"version": 1, "before": None, "judged": dated, "change": "entered", "entry": entry}
    return {"format": FORMAT, "case": case_name(number), "versions": [first]}


def behind(cases: list[dict[str, Any]]) -> list[tuple[dict[str, Any], str, str]]:
    """The changes the entries give that a case's file does not hold yet, oldest first: what a
    run has still to write, after entering a ruling or after being cut off."""
    history = reckon(cases)["history"]
    return [
        (case, change, by)
        for case in cases
        for change, by in history[case["case"]][len(case["versions"]) - 1 :]
    ]


def with_change(case: dict[str, Any], change: str, by: dict[str, Any]) -> dict[str, Any]:
    """The case with one more version, for what the case `by` did to it, and every version
    before it as it was."""
    last = case["versions"][-1]
    added = {
        "version": last["version"] + 1,
        "before": version_sha256(last),
        "judged": entry_of(by)["judged"],
        "change": change,
        "by": by["case"],
    }
    return case | {"versions": [*case["versions"], added]}


def caught_up(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The cases with every change written that the entries give (behind)."""
    made = {case["case"]: case for case in cases}
    for case, change, by in behind(cases):
        made[case["case"]] = with_change(made[case["case"]], change, made[by])
    return list(made.values())


def out_of_order(cases: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """Each case whose ruling was made before that of a case entered ahead of it, with that
    case. It can change which ruling stands, and the Book built again would number them the
    other way."""
    found, latest = [], None
    for case in cases:
        if latest is not None and entry_of(case)["judged"] < entry_of(latest)["judged"]:
            found.append((case["case"], latest["case"]))
        else:
            latest = case
    return found


# --- Does the Book hold ---------------------------------------------------------------------


def load(folder: str | Path) -> list[tuple[str, Any]]:
    """Every case file in a folder, by name, read but not checked. A folder that is not there
    is an empty Book, and one that cannot be read is not. Raises OSError, or ValueError in plain
    words."""
    folder = Path(folder)
    try:
        names = os.listdir(folder)
    except FileNotFoundError:
        if folder.is_symlink():
            raise ValueError("it is a link to a folder that is not there") from None
        return []
    except NotADirectoryError:
        raise ValueError("it is a file, and the Book is a folder") from None
    read = []
    for name in sorted(names, key=lambda name: (len(name), name)):
        if not name.endswith(".json"):
            continue
        try:
            text = (folder / name).read_text(encoding="utf-8")
            read.append((name.removesuffix(".json"), json.loads(text)))
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
            raise ValueError(f"{name} is not JSON written as UTF-8") from error
    return read


_ENTRY_PARTS = {
    "motion",
    "question",
    "turned",
    "holds",
    "settles_nothing_because",
    "reason",
    "reason_left_out",
    "rulings",
    "told",
    "table",
    "judged",
    "provenance",
    "judge",
    "held_with",
    "characters",
    "sitting",
    "record",
    "ruling",
    "standing",
}


def faults(read: list[tuple[str, Any]]) -> list[str]:
    """Everything wrong with a Book that can be seen from its files alone, in plain words. A
    change that is not written down yet is not a fault: see behind()."""
    found = []
    for number, (stem, case) in enumerate(read, start=1):
        if stem != case_name(number):
            return [*found, f"{stem}.json stands where {case_name(number)}.json should"]
        try:
            fault = _case_fault(stem, case)
        except (AttributeError, IndexError, KeyError, TypeError, ValueError) as error:
            fault = f"it is not shaped like a {FORMAT} file ({type(error).__name__}: {error})"
        if fault:
            found.append(f"{stem}: {fault}")
    if found:
        return found
    try:
        return _faults_across([case for _, case in read])
    except (AttributeError, IndexError, KeyError, TypeError, ValueError) as error:
        return [f"its files do not go together ({type(error).__name__}: {error})"]


def _case_fault(stem: str, case: Any) -> str | None:
    """What is wrong with one case, looked at by itself, or None."""
    if not isinstance(case, dict) or case.get("format") != FORMAT:
        return f"it is not a {FORMAT} file"
    if set(case) != {"format", "case", "versions"} or case["case"] != stem:
        return "it does not name itself as its file does"
    before = None
    for number, version in enumerate(case["versions"], start=1):
        parts = {"version", "before", "judged", "change", "entry" if number == 1 else "by"}
        if set(version) != parts or type(version["version"]) is not int:
            return f"version {number} does not have the parts a version has"
        if version["version"] != number:
            return f"version {number} says it is version {version['version']}"
        if version["before"] != (None if before is None else version_sha256(before)):
            return f"version {number} does not follow from version {number - 1} as it is now"
        if not ruling._is_time(version["judged"]):
            return f"version {number} does not say when its ruling was made"
        if (version["change"] == "entered") != (number == 1):
            return f"version {number} notes the wrong kind of change"
        before = version
    return _entry_fault(entry_of(case))


def _entry_fault(entry: dict[str, Any]) -> str | None:
    if set(entry) != _ENTRY_PARTS:
        return "its entry does not have the parts an entry has"
    if not split(entry["motion"]) or not isinstance(entry["turned"], bool):
        return "its entry has no motion, or does not say which way round it is"
    holds, reason, left_out = entry["holds"], entry["reason"], entry["reason_left_out"]
    if holds is None:
        if not isinstance(entry["settles_nothing_because"], str) or reason or left_out:
            return "it settles nothing, and does not say why, or says more than that"
    elif holds not in SIDES or entry["settles_nothing_because"] is not None:
        return "it does not hold for or against its motion, one or the other"
    elif left_out not in ((MAY_NAME_A_SPEAKER, NOTHING_TO_PRINT) if reason is None else (None,)):
        return "it gives no reason and does not say why, or gives one and says why it does not"
    elif reason is not None and (not reason or reason != on_one_line(reason)):
        return "its reason is empty, or is not on one line"
    named = entry["rulings"]
    if len(named) != ruling.RULINGS or not all(
        one is None
        or (one["side"] in judge.STANCES and one["margin"] in judge.MARGINS and one["speaker"])
        for one in named
    ):
        return "it does not say what each of its three rulings named"
    if holds and any(one is None or one["side"] != holds for one in named):
        return f"it holds {holds} its motion, and its three rulings do not"
    if holds and len({one["speaker"] for one in named}) > 1:
        return "it settles its question, and its three rulings name different speakers"
    table = entry["table"]
    if table is not None and (
        set(table) != {"case", "version", "sha256", "words", "handed", "by"}
        or type(table["version"]) is not int
        or not ruling._is_hex(table["words"])
        or not isinstance(table["handed"], bool)
        or isinstance(table["by"], dict) != table["handed"]
        or not all(type(count) is int and count > 0 for count in (table["by"] or {}).values())
    ):
        return "it does not say what was on the table"
    told = entry["told"]
    if told is not None and (
        set(told) != {"flag", "of"} or told["flag"] not in TOLD or not isinstance(told["of"], str)
    ):
        return "it does not say how its motion was matched with a question"
    if entry["provenance"] not in ruling.PROVENANCES or not ruling._is_time(entry["judged"]):
        return "it does not say whether it is live, or when it was judged"
    prints = (
        entry["sitting"],
        entry["record"]["sha256"],
        entry["ruling"]["sha256"],
        *entry["characters"].values(),
    )
    if not all(ruling._is_hex(one) for one in prints):
        return "a checksum in it is not one"
    if not all(isinstance(entry[part]["file"], str) for part in ("record", "ruling")):
        return "it does not name its ruling file and its record"
    spoke, by = entry["record"]["speakers"], entry["judge"]
    if not spoke or not all(
        isinstance(model, str) for model in [*spoke, by["model"], by["effort"]]
    ):
        return "it does not name the judge and the models that spoke"
    if by["seed"] not in ruling.SEED_SOURCES or not isinstance(entry["held_with"], dict):
        return "it does not say where the judge's seed came from, or what the sitting was held with"
    return None


def _faults_across(cases: list[dict[str, Any]]) -> list[str]:
    """What is wrong between the cases: a question or a past ruling that is not there, two
    entries of one sitting, live and stand-in rulings mixed, or a standing or a change that is
    not what the entries give."""
    found = []
    seen: dict[str, str] = {}
    for number, case in enumerate(cases):
        name, entry, earlier = case["case"], entry_of(case), cases[:number]
        question = case if entry["question"] == name else _find(earlier, entry["question"])
        if question is None or entry_of(question)["question"] != entry["question"]:
            found.append(f"{name}: it is on {entry['question']}, which is no question before it")
        if entry["question"] == name and entry["turned"]:
            found.append(f"{name}: it opens its question, and says it is turned round")
        if entry["sitting"] in seen:
            found.append(f"{name}: its sitting is in the Book already, as {seen[entry['sitting']]}")
        seen.setdefault(entry["sitting"], name)
        if entry["provenance"] != entry_of(cases[0])["provenance"]:
            found.append(f"{name}: live and stand-in rulings are mixed in this Book")
        table = entry["table"]
        if table is not None:
            past = _find(earlier, table["case"])
            if (
                past is None
                or entry_of(past)["question"] != entry["question"]
                or not 1 <= table["version"] <= len(past["versions"])
                or version_sha256(past["versions"][table["version"] - 1]) != table["sha256"]
            ):
                found.append(
                    f"{name}: the past ruling its sitting had is not {table['case']} as it is now"
                )
    if found:
        return found
    given = reckon(cases)
    for case in cases:
        name = case["case"]
        if entry_of(case)["standing"] != given["standing"][name]:
            found.append(f"{name}: how it stands is not what the entries before it give")
        noted = [(version["change"], version["by"]) for version in case["versions"][1:]]
        if noted != given["history"][name][: len(noted)]:
            found.append(f"{name}: its history is not what the later entries give")
        elif case["versions"] != _versions(cases, case, noted):
            found.append(f"{name}: a version of it is not dated by the ruling that made it")
    return found


def _versions(
    cases: list[dict[str, Any]], case: dict[str, Any], noted: list[tuple[str, str]]
) -> list[dict[str, Any]]:
    """The versions a case's file should hold, built again from the entries."""
    again = case | {"versions": [case["versions"][0] | {"judged": entry_of(case)["judged"]}]}
    for change, by in noted:
        again = with_change(again, change, _find(cases, by))
    return again["versions"]


# --- What the Book shows --------------------------------------------------------------------


def returns(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every sitting held on a question while a ruling stood on it: the case it gave, the ruling
    that stood when it was held, whether its speakers were handed that ruling, how the question
    was worded, and whether the house ruled the same way (None when the later ruling settled
    nothing).

    Each is compared with the ruling its own record names, and never with whatever stands when
    it enters. So the figures do not depend on the order the sittings are judged in."""
    found = []
    for case in cases:
        entry = entry_of(case)
        table = entry["table"]
        if table is None:
            continue
        past = entry_of(_find(cases, table["case"]))
        side = _side_on_question(entry)
        found.append(
            {
                "case": case["case"],
                "past": table["case"],
                "handed": table["handed"],
                "way": _way(past, entry["motion"], entry["turned"]),
                "same_way": None if side is None else side == _side_on_question(past),
            }
        )
    return found


def held_before(cases: list[dict[str, Any]]) -> list[str]:
    """The cases that met a standing ruling when they entered, though none stood when their
    sitting was held, or the Book was not there. Nothing was handed to their speakers and
    nothing was kept from them, so they are in no count."""
    standing = reckon(cases)["standing"]
    return [
        case["case"]
        for case in cases
        if entry_of(case)["table"] is None and standing[case["case"]]["case"] is not None
    ]
