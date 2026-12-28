"""The findings file: what the clerk found, and the check anyone can run on it.

The format is cbc-findings/1. It names the record it was made from by SHA-256, and holds each
claim pinned to the speaker's sentences, with its finding: the verdict, the clerk's report,
the pages it opened and the passages it cited.

The text of a page is somebody else's work, so it does not go in the file. It is kept beside
the file on the machine that ran the clerk, in a folder git leaves alone, under its own
SHA-256. The file keeps the fingerprint, so a page that is still there can be checked again,
and a page that was changed can be told from the one the clerk read.

The file is not signed. The check shows that it agrees with itself, with its record and with
the pages kept beside it, not who made it or that nothing was taken out.
"""

import json
import re
import unicodedata
from collections.abc import Iterator
from pathlib import Path
from typing import Any, TextIO

from cbc import __version__, clerk, printer, reading
from cbc.judge import sha256
from cbc.pricing import dollars, estimate_cost
from cbc.record import PROVENANCES
from cbc.ruling import load, save

__all__ = ["FORMAT", "cost", "count", "faults", "keep_pages", "load", "new_file", "save", "show"]

FORMAT = "cbc-findings/1"
PAGES_FOLDER = "pages"

WHAT_A_FINDING_SHOWS = (
    "A finding shows two things: the speaker's words stand in the record at the sentences "
    "named, and the passage stood, letter for letter, on the page named when the clerk opened "
    "it. The claim is the clerk's own reading of those words, and so is the ruling that the "
    "passage settles it. That the page is right is not checked at all."
)

STAND_IN = (
    "The clerk's replies in this file are a script written for a test. Nothing was looked up."
)


def new_file(
    record: dict[str, Any],
    record_bytes: bytes,
    record_file: str,
    settings: dict[str, Any],
    *,
    provenance: str,
    started: str,
    claims: list[dict[str, Any]],
    asked: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "format": FORMAT,
        "made_with": f"cbc {__version__}",
        "provenance": provenance,
        "started": started,
        "record": {
            "file": record_file,
            "sha256": sha256(record_bytes),
            "motion": record["motion"],
            "started": record["started"],
        },
        "clerk": settings | {"instructions": clerk.instructions_sha256()},
        "listing": asked,
        # Replies that came back whole in a lookup that was then cut off. They were paid for.
        "cut_off": [],
        "claims": claims,
    }


def read(data: bytes) -> dict[str, Any]:
    """A findings file from its bytes. Raises ValueError in plain words."""
    try:
        return json.loads(data.decode("utf-8"))
    except UnicodeDecodeError as error:
        raise ValueError("it is not UTF-8 text") from error


def written(sheet: dict[str, Any]) -> bytes:
    """A findings file byte for byte as save() writes it, so that a file somebody else has
    changed since can be told from it."""
    return (json.dumps(sheet, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def keep_pages(pages: list[clerk.Page], folder: Path) -> None:
    """Keep the text of each opened page under its SHA-256, in a folder beside the file. The
    folder tells git to leave it alone, itself included, wherever the file is saved."""
    for page in pages:
        if page.text is not None:
            folder.mkdir(parents=True, exist_ok=True)
            (folder / ".gitignore").write_text("*\n", encoding="utf-8")
            (folder / f"{sha256(page.text)}.txt").write_bytes(page.text.encode("utf-8"))


def pages_folder(path: str | Path) -> Path:
    return Path(path).parent / PAGES_FOLDER


def unfinished(sheet: dict[str, Any]) -> int:
    """How many claims have not been looked up yet."""
    return sum(claim["finding"] is None for claim in sheet["claims"])


def _asked(sheet: dict[str, Any]) -> list[dict[str, Any]]:
    """Every request whose reply came back whole, wherever the file keeps it."""
    asked = sheet["listing"] + sheet["cut_off"]
    for claim in sheet["claims"]:
        asked += claim["finding"]["asked"] if claim["finding"] else []
    return asked


def cost(sheet: dict[str, Any], asked: list[dict[str, Any]] | None = None) -> float:
    """What the clerk spent, as estimated, on every request or on those in `asked`. Every model
    it may use has a listed price."""
    asked = _asked(sheet) if asked is None else asked
    return sum(estimate_cost(sheet["clerk"]["model"], entry["usage"]) for entry in asked)


def _printed(sheet: dict[str, Any]) -> Iterator[Any]:
    """Everything in a file that is printed as it stands and that no other check looks at."""
    yield sheet["started"]
    for claim in sheet["claims"]:
        if claim["finding"]:
            yield claim["finding"]["report"]
            yield from claim["finding"]["troubles"]
            for page in claim["finding"]["pages"]:
                yield from (page["url"], page["title"])


def count(sheet: dict[str, Any]) -> dict[str, int]:
    """How many claims were filed under each verdict."""
    counts = dict.fromkeys(clerk.VERDICTS, 0)
    for claim in sheet["claims"]:
        if claim["finding"]:
            counts[claim["finding"]["verdict"]] += 1
    return counts


# --- The check ------------------------------------------------------------------------------


def faults(
    sheet: Any, record: dict[str, Any], record_bytes: bytes, folder: Path | None = None
) -> list[str]:
    """Every fault in a findings file, in plain words. An empty list means it holds.

    No key and no network: each claim is rebuilt from the record, each verdict is settled
    again from what the clerk said and cited, and each passage is looked for again on its page
    when `folder` still holds that page.
    """
    try:
        return _faults(sheet, record, record_bytes, folder)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError) as error:
        problem = f"{type(error).__name__}: {error}"
        return [f"this is not shaped like a {FORMAT} file ({problem})"]


def _faults(
    sheet: dict[str, Any], record: dict[str, Any], record_bytes: bytes, folder: Path | None
) -> list[str]:
    if sheet["format"] != FORMAT:
        return [f"the format is {sheet['format']!r}, not {FORMAT!r}"]
    if sheet["record"]["sha256"] != sha256(record_bytes):
        return ["it was made from another record: the SHA-256 differs"]
    found = []
    if sheet["provenance"] not in PROVENANCES:
        found.append(f"the provenance is {sheet['provenance']!r}")
    for name in ("motion", "started"):
        if sheet["record"][name] != record[name]:
            found.append(f"the {name} is not the record's")
    clerk.check_settings(sheet["clerk"])
    cost(sheet)  # every request must be shaped so that it can be priced
    if not sheet["listing"]:
        found.append("it holds no request for the list of claims")
    if not all(isinstance(words, str) for words in _printed(sheet)):
        raise TypeError("something else stands where words belong")
    for number, claim in enumerate(sheet["claims"], start=1):
        found += [f"claim {number}: {fault}" for fault in _claim_faults(claim, number, record)]
        if claim["finding"] is not None:
            for fault in _finding_faults(claim["finding"], folder):
                found.append(f"claim {number}: {fault}")
    return found


def _claim_faults(claim: dict[str, Any], number: int, record: dict[str, Any]) -> list[str]:
    n, first, last = claim["speech"], claim["first"], claim["last"]
    if claim["n"] != number:
        return [f"it is numbered {claim['n']!r}"]
    if not all(type(at) is int for at in (n, first, last)) or not (
        1 <= n <= len(record["speeches"])
        and 0 <= first < last <= len(record["speeches"][n - 1]["sentences"])
    ):
        return ["it points at no sentences of the record"]
    if not isinstance(claim["claim"], str) or not claim["claim"].strip():
        return ["it says nothing"]
    rebuilt = clerk.new_claim(record, n, first, last, claim["claim"])
    wrong = [name for name in ("seat", "round", "words") if claim[name] != rebuilt[name]]
    return [f"its {name} is not the record's" for name in wrong]


def _finding_faults(finding: dict[str, Any], folder: Path | None) -> list[str]:
    if finding["said"] is not None and finding["said"] not in clerk.VERDICTS:
        return ["what the clerk said is no verdict"]
    found = []
    pages = finding["pages"]
    for number, witness in enumerate(finding["witnesses"], start=1):
        fault = _witness_fault(witness, pages, folder)
        if fault:
            found.append(f"passage {number}: {fault}")
    if found:
        return found
    settled = clerk.settle(
        finding["said"], finding["witnesses"], pages, finding["asked"][-1]["stop_reason"]
    )
    if settled != (finding["verdict"], finding["why"]):
        found.append(
            f"it is filed as {shown(str(finding['verdict']))}, but by what the clerk said and "
            f"cited it is {settled[0]}"
        )
    return found


def _witness_fault(
    witness: dict[str, Any], pages: list[dict[str, Any]], folder: Path | None
) -> str | None:
    at, start, end, words = (witness[name] for name in ("page", "start", "end", "words"))
    if at is None:
        return None if witness["check"] == "unresolved" else "it names no page, yet it is counted"
    if witness["check"] not in ("exact", "quoted", "relocated"):
        return f"it names a page, yet it is stored as {witness['check']!r}"
    if type(at) is not int or not 0 <= at < len(pages):
        return "it names a page the clerk did not open"
    page = pages[at]
    if page["characters"] is None:
        return "its page did not come back as text"
    if not re.fullmatch("[0-9a-f]{64}", str(page["sha256"])):
        return "its page has no fingerprint"
    if not (words.strip() and 0 <= start and end <= page["characters"]):
        return "its place is not on the page"
    if end - start != len(words):
        return "its place is not as long as its words"
    return None if folder is None else _kept_fault(page, folder, start, end, words)


def _kept_fault(page: dict[str, Any], folder: Path, start: int, end: int, words: str) -> str | None:
    """What is wrong with a passage by the copy of its page kept here, if there is one."""
    try:
        kept = (folder / f"{page['sha256']}.txt").read_bytes()
    except OSError:
        return None  # no copy here: the page is checked only where the clerk was run
    if sha256(kept) != page["sha256"]:
        return "the copy of its page kept here is not the page the clerk read"
    if not clerk.stands(kept.decode("utf-8"), start, end, words):
        return "its words do not stand at that place on its page"
    return None


def pages_here(sheet: dict[str, Any], folder: Path) -> tuple[int, int]:
    """How many of the cited pages are still kept here, and how many were cited."""
    cited = {
        claim["finding"]["pages"][witness["page"]]["sha256"]
        for claim in sheet["claims"]
        if claim["finding"]
        for witness in claim["finding"]["witnesses"]
        if witness["page"] is not None
    }
    return sum((folder / f"{name}.txt").is_file() for name in cited), len(cited)


# --- Printing -------------------------------------------------------------------------------

MOST_SHOWN = 320  # characters of a passage or a report shown on the screen; the file keeps all


def shown(text: str, most: int | None = None) -> str:
    """Text from outside, safe for a terminal: every control or invisible formatting character
    is left out, and white space is closed up."""
    text = " ".join(text.split())
    text = "".join(letter for letter in text if not unicodedata.category(letter).startswith("C"))
    if most is not None and len(text) > most:
        text = text[:most].rsplit(" ", 1)[0] + " [...]"
    return text


def _place(claim: dict[str, Any]) -> str:
    first, last = claim["first"] + 1, claim["last"]
    where = f"sentence {first}" if first == last else f"sentences {first} to {last}"
    return f"{claim['seat']}, {claim['round']}, {where}"


def show(sheet: dict[str, Any], out: TextIO, *, reports: bool = False) -> None:
    """Print a findings file: each claim, its verdict, and the passage under it."""

    def say(text: str, indent: str = "", hang: str | None = None) -> None:
        print(printer.naming(text, indent, hang), file=out)

    settings = sheet["clerk"]
    say(f'THE CLERK\'S FINDINGS on "{shown(sheet["record"]["motion"])}"')
    say(f"By {settings['model']} at {settings['effort']} effort, {shown(sheet['started'])}.")
    if sheet["provenance"] != "live":
        say(STAND_IN)
    for claim in sheet["claims"]:
        finding = claim["finding"]
        verdict = finding["verdict"].upper() if finding else "NOT LOOKED UP"
        print(file=out)
        say(f"[{claim['n']}] {verdict}: {shown(claim['claim'])}", hang="    ")
        say(f'{_place(claim)}: "{shown(claim["words"], MOST_SHOWN)}"', "    ", "      ")
        if finding:
            _show_finding(finding, say, reports)
    print(file=out)
    _show_counts(sheet, say)


def _show_finding(finding: dict[str, Any], say: Any, reports: bool) -> None:
    if finding["why"]:
        say(f"Why: {finding['why']}.", "    ", "      ")
    if reports and finding["report"]:
        say(f"The clerk's report: {shown(finding['report'])}", "    ", "      ")
    for witness in finding["witnesses"]:
        if not clerk.holds(witness, finding["pages"]):
            continue
        page = finding["pages"][witness["page"]]
        say(f"On the page: {shown(page['title']) or '(no title)'}", "    ", "      ")
        # An address is printed whole on its own line, however long it is.
        say(printer.path(shown(page["url"])), "      ")
        say(f'"{shown(reading.words_of(witness["words"]), MOST_SHOWN)}"', "      ", "      ")
    if reports:
        for trouble in finding["troubles"]:
            say(f"Trouble on the way: {shown(trouble)}", "    ", "      ")


def _show_counts(sheet: dict[str, Any], say: Any) -> None:
    counts = count(sheet)
    listed = printer.counted(len(sheet["claims"]), "claim")
    say(f"{listed} of fact: " + ", ".join(f"{counts[name]} {name}" for name in clerk.VERDICTS))
    left = unfinished(sheet)
    if left:
        say(f"{printer.counted(left, 'claim')} not looked up yet.")
    checks = [
        witness["check"]
        for claim in sheet["claims"]
        if claim["finding"]
        for witness in claim["finding"]["witnesses"]
    ]
    kinds = ", ".join(f"{checks.count(kind)} {kind}" for kind in clerk.CHECKS)
    say(f"Passages cited: {len(checks)} ({kinds}).")
    if "quoted" in checks:
        say(
            "A quoted passage is one the clerk copied out. Plain code found it on a page the "
            "clerk opened, and what is kept here is the page's own words."
        )
    if "relocated" in checks or "unresolved" in checks:
        say(
            "A relocated passage stands on a page the clerk opened, but not at the place the API "
            "named. An unresolved one stands on no page that can be checked here."
        )
    searches = sum(entry["usage"].get("web_searches") or 0 for entry in _asked(sheet))
    counted = printer.counted(searches, "web search", "web searches")
    say(f"Cost: about {dollars(cost(sheet))}, {counted} included.")
    say(WHAT_A_FINDING_SHOWS)
