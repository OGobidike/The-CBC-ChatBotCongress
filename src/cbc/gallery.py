"""The gallery: a web page on which anyone can watch the recorded debates, with no key.

The page is made from the files in sittings/, rulings/, book/ and findings/, and from nothing
else. Each file is checked first, by the same checks the commands use, and one that does not
hold stops the gallery. So every word and number on the page can be traced to a record, and
none is kept by hand in a second place. The page's own files, its words, its style, its script
and its pictures, are in page/.

The site is made in memory and only then written, so a file that does not hold never leaves half
a page behind.

What a speaker points with is called a pointer. On the road through this machine the Claude API
makes each one and copies the words it points at. A hosted speaker writes its own. So the page
says which it was, and it never calls the gold words a quote where they are the speaker's own.
"""

import html
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from string import Template
from typing import Any

from cbc import findings, precedent, ruling
from cbc.chair import order
from cbc.judge import LINES, sha256
from cbc.pointers import numbers_left, words_of
from cbc.record import count_checks, paper_sentences, ruling_on_the_table, verify

PAGE = Path(__file__).parent / "page"
REPOSITORY = "https://github.com/OGobidike/The-CBC-ChatBotCongress"
ADDRESS = "https://ogobidike.github.io/The-CBC-ChatBotCongress/"

# The folders the page is made from. Written into one of them, it would spoil the next page.
MADE_FROM = ("sittings", "rulings", precedent.FOLDER, "findings", "src")

# The exchange the page opens on: a debate, a speech and its pointer, both counted from 1.
OPENS_ON = ("first-sitting-fable-5-2", 5, 4)

# What a visitor should know of a speech before reading it, by debate and speech number.
NOTES = {
    ("hosted-5-haiku-5-5", 1): {
        "text": "This is a note and not the opening. Broad wrote it first and gave its opening in "
        "a second message. My program took the note for the speech, so nobody in this debate "
        "heard the opening.",
        "link": f"{REPOSITORY}/blob/main/docs/hosted-5-left-out.md",
        "says": "Read the opening nobody heard",
    }
}

# What I found when I read a claim's pages myself, by debate and by the claim's number. The
# note each comes from is in findings/<debate>.read.md.
MY_READING = {
    ("first-sitting-fable-5-2", 1): "I read it with the passages the clerk cited, and I side with "
    "Cicero."
}

# Why a debate settled nothing, as the Book says it and as someone new to the judge would.
_PLAINLY = {
    "the named speaker did not survive the swap": "when every seat moved, the judge named "
    "someone else",
    "the named speaker did not hold under the same key": "asked again with nothing changed, the "
    "judge named someone else",
    "the named speaker argued neither side": "the speaker it named argued neither side",
    "the judge read the named speaker's side as": "the judge was not sure which side its chosen "
    "speaker had argued",
}

_SMALL = "no one two three four five six seven eight nine ten eleven twelve".split()


@dataclass(frozen=True)
class Gallery:
    """A site ready to be written, and what it holds."""

    files: dict[str, bytes]  # by the path each is served at
    left_out: list[str]  # every debate or ruling that is not on the page, with the reason
    debates: int
    pointers: int
    exact: int


@dataclass(frozen=True)
class _Debate:
    name: str
    file: str
    record: dict[str, Any]
    shown: dict[str, Any]  # what the page is given of it
    entry: dict[str, Any] | None  # its case in the Book
    question: str | None  # the question's first case, or None when the Book holds none


# --- One debate ---------------------------------------------------------------------------------


def pieces(
    speech: dict[str, Any], *, hosted: bool = False
) -> tuple[list[list[Any]], list[list[dict[str, Any]]]]:
    """A speech cut where a sentence or a quote begins or ends, and the places its quotes name.

    Each piece is its text, the number of its sentence (-1 between sentences) and the number of
    its quote (-1 outside one). Put together again, the pieces are the speech, letter for
    letter. Each quote is the list of places one passage points at.

    A hosted speaker writes its pointer after the words it goes with, and the record keeps all
    it said since the pointer before. Only the last sentence of that is taken for the passage.
    """
    text = "".join(segment["text"] for segment in speech["segments"])
    sentences = list(_spans(text, speech["sentences"]))
    passages, quotes, at = [], [], 0
    for segment in speech["segments"]:
        end = at + len(segment["text"])
        if segment["pins"]:
            begins = at
            if hosted:
                ends = at + len(segment["text"].rstrip()) - 1
                begins = next((max(at, a) for a, b in sentences if a <= ends < b), at)
            passages.append((begins, end))
            quotes.append([_place(pin) for pin in segment["pins"]])
        at = end
    edges = {0, len(text)}
    for first, last in (*sentences, *passages):
        edges |= {first, last}
    marks = sorted(edges)
    cut = [
        [text[first:last], _inside(sentences, first), _inside(passages, first)]
        for first, last in zip(marks, marks[1:], strict=False)
    ]
    return cut, quotes


def _spans(text: str, sentences: list[str]) -> Iterator[tuple[int, int]]:
    """Where each sentence stands in its speech. They may differ in white space alone."""
    at = 0
    for sentence in sentences:
        words = r"\s+".join(re.escape(word) for word in sentence.split())
        found = re.compile(words).search(text, at)
        if found is None:
            raise ValueError("a sentence of it does not stand in its speech")
        yield found.span()
        at = found.end()


def _inside(spans: list[tuple[int, int]], at: int) -> int:
    return next((n for n, (first, last) in enumerate(spans) if first <= at < last), -1)


def _place(pin: dict[str, Any]) -> dict[str, Any]:
    place = {name: pin[name] for name in ("paper", "first", "last", "check")}
    return place if pin["check"] == "exact" else place | {"words": pin["words"]}


def _mark_own_words(
    record: dict[str, Any], cut: list[list[Any]], quotes: list[list[dict[str, Any]]]
) -> None:
    """Mark the places of each passage that is in the speaker's own words, and holds the words of
    none of them. Capitals and punctuation are not counted."""
    for number, places in enumerate(quotes):
        gold = _only_words("".join(text for text, _, quote in cut if quote == number))
        exact = [place for place in places if place["check"] == "exact"]
        sources = [
            paper_sentences(record, place["paper"])[place["first"] : place["last"]]
            for place in exact
        ]
        held = [_only_words(" ".join(source)) for source in sources]
        if not any(gold in words or words in gold for words in held):
            for place in exact:
                place["own"] = True


def _only_words(text: str) -> str:
    return f" {' '.join(words_of(text))} "


def a_debate(
    name: str,
    record: dict[str, Any],
    *,
    sheet: dict[str, Any] | None = None,
    entry: dict[str, Any] | None = None,
    facts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """One debate as the page is given it: its speeches, its rulings and its facts."""
    hosted = record["producer"]["runner"] == "hosted"
    speeches = []
    for number, speech in enumerate(record["speeches"], start=1):
        cut, quotes = pieces(speech, hosted=hosted)
        _mark_own_words(record, cut, quotes)
        said = {
            "who": speech["seat"],
            "round": speech["round"],
            "state": speech["state"],
            "pieces": cut,
            "quotes": quotes,
        }
        note = NOTES.get((name, number))
        speeches.append(said if note is None else said | {"note": note})
    counts = count_checks(record)
    past = ruling_on_the_table(record)
    return {
        "id": name,
        "motion": record["motion"],
        "motion_sentences": record["motion_sentences"],
        "line": _in_one_line(record, counts),
        "hosted": hosted,
        "counts": {"pointers": sum(counts.values()), "exact": counts["exact"]},
        "speeches": speeches,
        **({} if past is None else {"past": past["sentences"]}),
        "judge": [] if sheet is None else [_a_ruling(one) for one in sheet["rulings"]],
        "judge_model": None if sheet is None else model_name(sheet["judge"]["model"]),
        "house": None if entry is None else _the_house(entry, record),
        "facts": [] if facts is None else _facts_of(name, facts["claims"]),
        "clerk_model": None if facts is None else model_name(facts["clerk"]["model"]),
    }


def _in_one_line(record: dict[str, Any], counts: dict[str, int]) -> str:
    models = dict.fromkeys(speech["model"] for speech in record["speeches"])
    names = [model_name(model) for model in models if model]
    if len(names) == 1:
        who = f"{names[0]} plays all three speakers."
    else:
        who = f"{_listed(names)} play the speakers."
    pointers = sum(counts.values())
    held = f"{len(record['speeches'])} speeches, {pointers} pointers"
    if counts["exact"] == pointers:
        return f"{who} {held}, every one exact.{_left_unchecked(record)}"
    told = [f"{counts['exact']} are exact"]
    if counts["relocated"]:
        stands = "stands" if counts["relocated"] == 1 else "stand"
        told.append(f"{counts['relocated']} {stands} elsewhere in the same paper")
    if counts["unresolved"]:
        was = "was" if counts["unresolved"] == 1 else "were"
        told.append(f"{counts['unresolved']} {was} not found")
    return f"{who} {held}. {_listed(told)}.{_left_unchecked(record)}"


def _left_unchecked(record: dict[str, Any]) -> str:
    """Pointers a hosted speaker most likely meant to write, and wrote in no form that is read."""
    if record["producer"]["runner"] != "hosted":
        return ""
    said = ("".join(part["text"] for part in one["segments"]) for one in record["speeches"])
    left = sum(map(numbers_left, said))
    if not left:
        return ""
    look = "number looks like a pointer" if left == 1 else "numbers look like pointers"
    what = "it" if left == 1 else "them"
    return f" {left} more {look} written in another form, and nothing checked {what}."


def _listed(things: list[str]) -> str:
    return things[0] if len(things) == 1 else f"{', '.join(things[:-1])} and {things[-1]}"


def model_name(model: str) -> str:
    """A model as people write it: claude-haiku-5-5 is Claude Haiku 5.5."""
    words = re.findall(r"[a-z]+", model)
    numbers = [part for part in model.split("-") if part.isdigit() and len(part) < 4]
    return " ".join([*(word.capitalize() for word in words), ".".join(numbers)]).strip()


def _a_ruling(one: dict[str, Any]) -> dict[str, Any]:
    key, answer = one["key"], one["answer"]
    return {
        "key": key,
        "who": key[answer["winner"]],
        "margin": answer["margin"],
        "why": answer["deciding_reason"],
        "scores": {
            key[seat]: [[given[line]["score"], given[line]["reason"]] for line in LINES]
            for seat, given in answer["seats"].items()
        },
    }


def _the_house(entry: dict[str, Any], record: dict[str, Any]) -> dict[str, Any]:
    """What the three rulings settle: the side taken on the debate's own motion, and the side
    that is on the question as it was first worded. In a denial the two are opposite."""
    why = entry["settles_nothing_because"]
    plainly = (said for begins, said in _PLAINLY.items() if why and why.startswith(begins))
    return {
        "holds": entry["holds"],
        "on_question": precedent.side_on_question(entry),
        "question": record["book"]["first_motion"] if entry["turned"] else None,
        "why": next(plainly, why),
    }


def _facts_of(name: str, claims: list[dict[str, Any]]) -> list[dict[str, Any]]:
    facts = []
    for number, one in enumerate(claims, start=1):
        pages = one["finding"]["pages"]
        fact = {
            "speech": one["speech"],
            "claim": one["claim"],
            "verdict": one["finding"]["verdict"],
            # Only a web address may become a link.
            "pages": [
                [page["title"] or page["url"], page["url"]]
                for page in pages
                if re.match(r"https?://", page["url"])
            ],
        }
        mine = MY_READING.get((name, number))
        facts.append(fact if mine is None else fact | {"mine": mine})
    return facts


# --- Every file, checked ------------------------------------------------------------------------


def make(root: str | Path) -> Gallery:
    """The whole site, made from the repository in `root`. Raises ValueError, in plain words
    that name the file, when something it needs is not there or does not hold."""
    root = Path(root)
    debates, left_out = _debates(root)
    pointers = sum(debate.shown["counts"]["pointers"] for debate in debates)
    exact = sum(debate.shown["counts"]["exact"] for debate in debates)
    cases = _book(root)
    files = {
        path.relative_to(PAGE).as_posix(): path.read_bytes()
        for path in sorted(PAGE.rglob("*"))
        if path.is_file() and not path.name.startswith(".")
    }
    words = Template(files["index.html"].decode("utf-8"))
    filled = words.substitute(
        address=ADDRESS,
        repository=REPOSITORY,
        rows=_rows(debates, cases),
        all_exact=_all_exact(pointers, exact, len(debates)),
        read_by_the_clerk=_listed([_named(debate) for debate in debates if debate.shown["facts"]]),
        **_who_pointed(debates),
        **_the_opening(debates),
        **_returns(cases),
    )
    files["index.html"] = filled.encode("utf-8")
    for debate in debates:
        files[f"d/{debate.name}.json"] = _as_json(debate.shown)
    return Gallery(files, left_out, len(debates), pointers, exact)


def _as_json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _read(path: Path, name: str) -> tuple[bytes, Any]:
    try:
        held = path.read_bytes()
        return held, json.loads(held.decode("utf-8"))
    except OSError as error:
        raise ValueError(f"{name} could not be read: {error.strerror or error}.") from error
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError(f"{name} is not JSON written as UTF-8.") from error


def _holds(name: str, faults: list[str]) -> None:
    if faults:
        raise ValueError(f"{name} does not hold: {faults[0].rstrip('.')}.")


def _json_files(root: Path, folder: str) -> list[tuple[str, bytes, Any]]:
    found = []
    for path in sorted((root / folder).rglob("*.json")):
        name = path.relative_to(root).as_posix()
        found.append((name, *_read(path, name)))
    return found


def _book(root: Path) -> list[dict[str, Any]]:
    read = precedent.load(root / precedent.FOLDER)
    _holds("The Book", precedent.faults(read))
    return [case for _, case in read]


def _debates(root: Path) -> tuple[list[_Debate], list[str]]:
    """Every whole debate in sittings/, with its ruling and its facts, and what was left out."""
    records = _json_files(root, "sittings")
    if not records:
        raise ValueError(
            "There is no record in sittings/ here. Run this from the repository's own folder."
        )
    cases = _book(root)
    entries = {entry["record"]["sha256"]: entry for entry in map(precedent.entry_of, cases)}
    sheets = _rulings(root)
    facts, left_out = _facts(root), []
    names = [Path(file).stem for file, _, _ in records]
    debates = []
    for file, held, record in records:
        name = Path(file).stem
        _holds(file, verify(record))
        if names.count(name) > 1:
            raise ValueError(
                f"Two records are called {name}.json, and a debate needs its own name."
            )
        if record["provenance"] != "live":
            raise ValueError(
                f"{file} was made with a stand-in for Claude. Nobody held that debate."
            )
        said, whole = len(record["speeches"]), len(order())
        if said < whole:
            left_out.append(f"{file}: it stopped after {said} of its {whole} speeches")
            continue
        if [(speech["seat"], speech["round"]) for speech in record["speeches"]] != order():
            raise ValueError(f"The speeches of {file} are not the nine of a debate, in order.")
        mark = sha256(held)
        entry, sheet, fact = entries.pop(mark, None), None, facts.pop(mark, None)
        if entry is not None:
            where = entry["ruling"]["file"]
            sheet = sheets.pop(entry["ruling"]["sha256"], (None, None))[1]
            if sheet is None:
                raise ValueError(f"{where} is in the Book and not in rulings/, or has changed.")
            _holds(where, ruling.faults(sheet, held))
        if fact is not None:
            _holds(fact[0], findings.faults(fact[1], record, held))
        shown = a_debate(name, record, sheet=sheet, entry=entry, facts=fact and fact[1])
        debates.append(_Debate(name, file, record, shown, entry, _question(record, entry)))
    for entry in entries.values():
        raise ValueError(
            f"{entry['record']['file']} is in the Book and not in sittings/, or has changed."
        )
    left_out += [f"{file}: it is not in the Book yet" for file, _ in sheets.values()]
    return debates, left_out


def _rulings(root: Path) -> dict[str, tuple[str, Any]]:
    """Every ruling file, by the checksum of its bytes."""
    return {sha256(held): (file, sheet) for file, held, sheet in _json_files(root, "rulings")}


def _facts(root: Path) -> dict[str, tuple[str, Any]]:
    """Every findings file, by the checksum of the record it is on. Those of the clerk's exams
    are on records of their own, in exam/, and so belong to no debate here."""
    found = {}
    for file, _, sheet in _json_files(root, "findings"):
        if not isinstance(sheet, dict) or sheet.get("format") != findings.FORMAT:
            raise ValueError(f"{file} is not a {findings.FORMAT} file.")
        found[sheet["record"]["sha256"]] = (file, sheet)
    return found


def _question(record: dict[str, Any], entry: dict[str, Any] | None) -> str | None:
    if entry is not None:
        return entry["question"]
    return record["book"]["question"] if record.get("book") else None


# --- What the page says of them all -------------------------------------------------------------


def _rows(debates: list[_Debate], cases: list[dict[str, Any]]) -> str:
    """Every question with the debates on it, as links that work without the script."""
    asked: dict[str, list[_Debate]] = {}
    for debate in debates:
        asked.setdefault(debate.question or f"~{debate.record['motion']}", []).append(debate)
    first = {entry["question"]: entry for entry in map(precedent.entry_of, reversed(cases))}
    rows = []
    for question in sorted(asked):
        mine = sorted(asked[question], key=_in_order)
        motion = first[question]["motion"] if question in first else mine[0].record["motion"]
        links = "\n".join(_a_link(debate) for debate in mine)
        rows.append(
            f'<div class="question"><h3>{html.escape(motion)}</h3>\n'
            f'<div class="cells">{links}</div>\n</div>'
        )
    return "\n".join(rows)


def _kind(debate: _Debate) -> tuple[int, str]:
    """Where a debate stands among those on its question, and what it is called."""
    entry, hosted = debate.entry, debate.record["producer"]["runner"] == "hosted"
    if hosted and debate.question is None:
        return 4, "A trial run of the pointer test"
    if hosted:
        return 3, "A test of the pointers"
    table = None if entry is None else entry["table"]
    if table is None:
        return 0, f"First debate, {model_name(debate.record['settings']['model'])}"
    shown = "shown the past ruling" if table["handed"] else "not shown the past ruling"
    if entry["turned"]:
        return 2, f"As a denial, {shown}"
    return 1, f"In other words, {shown}"


def _in_order(debate: _Debate) -> tuple[int, bool, str, str]:
    table = debate.entry["table"] if debate.entry else None
    judged = debate.entry["judged"] if debate.entry else ""
    return _kind(debate)[0], bool(table and table["handed"]), judged, debate.record["started"]


def _a_link(debate: _Debate) -> str:
    house = debate.shown["house"]
    if house is None:
        kind, said = "unjudged", "Not judged"
    elif house["on_question"] is None:
        kind, said = "nothing", "Settled nothing"
    else:
        kind, said = house["on_question"], house["on_question"].capitalize()
    called = html.escape(_kind(debate)[1])
    return f'<a class="cell {kind}" href="#{debate.name}"><b>{said}</b> <span>{called}</span></a>'


def _named(debate: _Debate) -> str:
    called = html.escape(_kind(debate)[1])
    return f'<a href="#{debate.name}">{called[0].lower()}{called[1:]}</a>'


def _all_exact(pointers: int, exact: int, debates: int) -> str:
    held = f"all {pointers:,}" if exact == pointers else f"{exact:,} of the {pointers:,}"
    return f"That is so for {held} pointers in the {debates} debates."


def _who_pointed(debates: list[_Debate]) -> dict[str, str]:
    """In how many debates the API made the pointers, and how many the speakers wrote."""
    hosted = [debate for debate in debates if debate.shown["hosted"]]
    written = sum(debate.shown["counts"]["pointers"] for debate in hosted)
    return {
        "debates_by_the_api": str(len(debates) - len(hosted)),
        "debates_by_speakers": str(len(hosted)),
        "written_by_speakers": f"{written:,}",
    }


def _returns(cases: list[dict[str, Any]]) -> dict[str, str]:
    """How often the house ruled the same way when a question came back."""
    back = precedent.returns(cases)
    told = {}
    for handed, name in ((False, "unseen"), (True, "handed")):
        settled = [row for row in back if row["handed"] is handed and row["same_way"] is not None]
        told[name] = f"{sum(row['same_way'] for row in settled)} of {len(settled)}"
    # Each past ruling that a debate was compared with, and the question it was on. A question
    # goes by the name of its first case.
    past = {
        row["past"]: precedent.entry_of(precedent.case_named(cases, row["past"]))["question"]
        for row in back
    }
    told["questions_back"] = _in_words(len(set(past.values())))
    told["questions_turned"] = _in_words(len({q for case, q in past.items() if case != q}))
    told["settled_nothing"] = _in_words(sum(row["same_way"] is None for row in back)).capitalize()
    return told


def _in_words(number: int) -> str:
    return _SMALL[number] if number < len(_SMALL) else str(number)


def _the_opening(debates: list[_Debate]) -> dict[str, str]:
    """The exchange the page opens on: what one speaker said, and the sentence it quotes."""
    name, number, quote = OPENS_ON
    found = next((debate for debate in debates if debate.name == name), None)
    if found is None:
        raise ValueError(f"The page opens on sittings/{name}.json, and it is not here.")
    speech = found.shown["speeches"][number - 1]
    [place] = speech["quotes"][quote - 1]
    begins = next(at for _, at, q in speech["pieces"] if q == quote - 1)
    said, words, begun = [], "", False
    for text, at, q in speech["pieces"]:
        begun = begun or at == begins
        if at > begins + 2:  # the sentence with the quote and the two after it
            break
        if begun and q == quote - 1:
            words += text
            link = f'<a class="quote" id="try" href="#{name}--{number}--{quote}">'
            said.append(f"{link}{html.escape(text)}</a>")
        elif begun:
            said.append(html.escape(text))
    source = found.record["speeches"][place["paper"] - 1]
    sentence = html.escape(source["sentences"][place["first"]])
    echo = html.escape(words.strip().rstrip("."))
    return {
        "said": " ".join("".join(said).split()),
        "speaker": speech["who"],
        "source": sentence.replace(echo, f"<mark>{echo}</mark>"),
        "source_speaker": source["seat"],
        "source_place": f"{_ordinal(place['first'] + 1)} sentence",
        "source_round": source["round"],
    }


def _ordinal(number: int) -> str:
    ending = {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number}{'th' if number % 100 in (11, 12, 13) else ending}"
